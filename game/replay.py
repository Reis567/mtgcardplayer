"""REPLAY: retratos publicos da mesa, um por turno, e os dados da pagina de replay.

O registro de jogadas (GameAction) e texto para gente ler: nao guarda qual carta virou,
onde cada uma estava nem os marcadores, entao nao da para remontar a mesa a partir dele.
Por isso a mesa e fotografada em pontos fixos: quando um turno termina (no passar de
turno, antes de qualquer coisa mudar) e quando a partida termina.

O retrato so tem o que qualquer pessoa assistindo ve. Da mao e da biblioteca entra apenas
a quantidade; carta virada para baixo no campo entra sem dizer qual e.
"""
import json
import logging
import re
import time
import zlib
from datetime import timedelta

from django.db import transaction
from django.db.models import Count, Max
from django.utils import timezone

from .models import Game, GameObject, GamePlayer, GameReplayFrame

log = logging.getLogger('game.replay')

FRAME_VERSION = 1
MAX_FRAMES = 400              # turnos gravados por partida; passou disso, para de gravar
ABANDONED_DAYS = 30           # partida aberta e parada ha mais tempo que isso perde os retratos
PURGE_EVERY_SECONDS = 6 * 3600
NOTE_MAX = 120
PUBLIC_ZONES = ('battlefield', 'graveyard', 'exile', 'command')
ROW_CODES = {'creatures': 'c', 'enchantments': 'e', 'lands': 'l'}
ROW_NAMES = {code: name for name, code in ROW_CODES.items()}
_FIELDS = (
    'id', 'card_id', 'is_token', 'token_name', 'token_type', 'token_power', 'token_toughness',
    'token_colors', 'owner_id', 'controller_id', 'zone', 'battlefield_row', 'is_tapped',
    'is_face_down', 'is_transformed', 'counters', 'is_commander', 'commander_cast_count',
)
_purged_at = [0.0]


def pack(frame):
    return zlib.compress(json.dumps(frame, separators=(',', ':'), ensure_ascii=False).encode('utf-8'), 6)


def unpack(blob):
    return json.loads(zlib.decompress(bytes(blob)).decode('utf-8'))


def short_id(object_id):
    """Identificador curto de uma carta dentro do retrato (liga anexos e anotacoes)."""
    return str(object_id).replace('-', '')[:12]


def _positive(mapping):
    """So as contagens maiores que zero de um dicionario de marcadores."""
    found = {}
    for key, value in (mapping or {}).items() if isinstance(mapping, dict) else ():
        try:
            number = int(value)
        except (TypeError, ValueError):
            continue
        if number > 0:
            found[str(key)[:40]] = number
    return found


def _art_url(table, object_id):
    """Arte de ficha oficial guardada na mesa (so endereco https de imagem)."""
    art = ((table.get('token_art') or {}).get(str(object_id)) or {}) if isinstance(table.get('token_art'), dict) else {}
    url = art.get('n') if isinstance(art, dict) else None
    return url if isinstance(url, str) and url.startswith('https://') and len(url) <= 300 else ''


def build_frame(game):
    """O retrato publico da mesa agora, lido do banco."""
    table = Game.objects.filter(id=game.id).values_list('table_state', flat=True).first() or {}
    if not isinstance(table, dict):
        table = {}
    seats = list(GamePlayer.objects.filter(game_id=game.id).order_by('seat_position').values(
        'id', 'seat_position', 'life', 'poison_counters', 'is_alive', 'counters'))
    seat_of = {seat['id']: seat['seat_position'] for seat in seats}
    named = table.get('named') if isinstance(table.get('named'), dict) else {}

    players = {}
    for seat in seats:
        entry = {
            's': seat['seat_position'], 'life': seat['life'], 'poison': seat['poison_counters'],
            'alive': bool(seat['is_alive']), 'hand': 0, 'lib': 0,
            'bf': [], 'gy': [], 'ex': [], 'cmd': [],
        }
        marks = _positive(seat['counters'])
        if marks:
            entry['marks'] = marks
        saved = named.get(str(seat['seat_position'])) if isinstance(named.get(str(seat['seat_position'])), dict) else {}
        extra = _positive({key: value for key, value in saved.items() if key != 'other_name'})
        if extra:
            entry['named'] = extra
            if extra.get('other') and saved.get('other_name'):
                entry['other_name'] = str(saved['other_name'])[:16]
        players[seat['seat_position']] = entry

    # Mao e biblioteca: so a quantidade. As cartas delas nem sao lidas do banco.
    hidden = GameObject.objects.filter(game_id=game.id, zone__in=('hand', 'library')).values(
        'controller_id', 'zone').annotate(total=Count('id')).order_by()
    for row in hidden:
        seat = seat_of.get(row['controller_id'])
        if seat is not None:
            players[seat]['hand' if row['zone'] == 'hand' else 'lib'] = row['total']

    on_field, away = {}, {}
    commanders = {}
    rows = list(GameObject.objects.filter(game_id=game.id, zone__in=PUBLIC_ZONES + ('phased',)).order_by(
        'zone', 'zone_position', 'id').values(*_FIELDS))
    for row in rows:
        if row['is_commander']:
            commanders[str(row['id'])] = row
    for row in rows:
        seat = seat_of.get(row['controller_id'])
        if seat is None:
            continue
        zone = row['zone']
        if zone in ('battlefield', 'phased'):      # MESA: fora de fase, continua desenhada, com a anotacao
            key = short_id(row['id'])
            card = {'i': key, 'r': ROW_CODES.get(row['battlefield_row'], '')}
            if row['is_tapped']:
                card['t'] = 1
            marks = _positive(row['counters'])
            if marks:
                card['n'] = marks
            if row['is_face_down']:
                # Virada para baixo: a mesa inteira so ve o verso. Nada que diga qual e.
                card['fd'] = 1
            else:
                _describe(card, row, table)
                if row['is_commander']:
                    card['m'] = 1
                owner = seat_of.get(row['owner_id'])
                if owner is not None and owner != seat:
                    card['o'] = owner
            players[seat]['bf'].append(card)
            on_field[str(row['id'])] = key
            if zone == 'phased':
                away[key] = 'Fora de fase'
        else:
            # HIDEAWAY: escondida no exilio, a mesa so ve o verso
            card = {'fd': 1} if zone == 'exile' and row['is_face_down'] else _describe({}, row, table)
            if zone == 'command' and row['is_commander'] and row['commander_cast_count']:
                card['cc'] = row['commander_cast_count']
            players[seat]['gy' if zone == 'graveyard' else 'ex' if zone == 'exile' else 'cmd'].append(card)

    frame = {
        'v': FRAME_VERSION, 'turn': game.turn_number, 'phase': game.current_phase,
        'active': game.active_player_seat, 'at': int(time.time()),
        'players': [players[seat['seat_position']] for seat in seats],
    }
    links = table.get('attach') if isinstance(table.get('attach'), dict) else {}
    attach = {on_field[child]: on_field[host] for child, host in links.items()
              if child in on_field and host in on_field}
    if attach:
        frame['attach'] = attach
    saved_notes = table.get('notes') if isinstance(table.get('notes'), dict) else {}
    notes = {on_field[card_id]: str(text)[:NOTE_MAX] for card_id, text in saved_notes.items()
             if card_id in on_field and text}
    notes.update(away)
    if notes:
        frame['notes'] = notes
    titles = table.get('titles') if isinstance(table.get('titles'), dict) else {}
    titles = {name: titles[name] for name in ('monarch', 'initiative') if isinstance(titles.get(name), int)}
    if titles:
        frame['titles'] = titles
    if table.get('daynight') in ('day', 'night'):
        frame['daynight'] = table['daynight']
    # Dano de comandante: [assento que levou, assento do dono, carta do comandante, quanto]
    damage = []
    stored = table.get('cmd_damage') if isinstance(table.get('cmd_damage'), dict) else {}
    for target, taken in stored.items():
        for commander_id, amount in (taken or {}).items() if isinstance(taken, dict) else ():
            commander = commanders.get(str(commander_id)) or GameObject.objects.filter(
                game_id=game.id, id=commander_id, is_commander=True).values('owner_id', 'card_id').first()
            try:
                amount, target_seat = int(amount), int(target)
            except (TypeError, ValueError):
                continue
            if commander and amount > 0:
                damage.append([target_seat, seat_of.get(commander['owner_id']), commander['card_id'], amount])
    if damage:
        frame['cmd'] = sorted(damage, key=lambda item: (item[0], -item[3]))
    return frame


def _describe(card, row, table):
    """Poe em card qual e a carta (ou a ficha) de uma linha de GameObject que todos podem ver."""
    if row['card_id']:
        card['c'] = row['card_id']
        if row['is_token']:
            card['k'] = 1          # ficha que e copia de uma carta
        if row['is_transformed']:
            card['x'] = 1
    else:
        card['tk'] = [row['token_name'] or 'Ficha', row['token_type'] or '', row['token_power'] or '',
                      row['token_toughness'] or '', row['token_colors'] or '']
        art = _art_url(table, row['id'])
        if art:
            card['a'] = art
    return card


def record_frame(game, kind='turn'):
    """Grava o retrato do turno atual da partida. Nunca atrapalha a jogada que o pediu."""
    try:
        with transaction.atomic():
            if game.turn_number > MAX_FRAMES:
                return False
            data = pack(build_frame(game))
            GameReplayFrame.objects.update_or_create(
                game_id=game.id, turn=game.turn_number, defaults={'kind': kind, 'data': data})
    except Exception:
        log.exception('falha ao gravar o retrato do turno %s da partida %s', game.turn_number, game.id)
        return False
    _purge_abandoned()
    return True


def _purge_abandoned():
    """De tempos em tempos, apaga os retratos de partidas abertas em que ninguem joga ha semanas."""
    now = time.monotonic()
    if _purged_at[0] and now - _purged_at[0] < PURGE_EVERY_SECONDS:
        return
    _purged_at[0] = now
    try:
        limit = timezone.now() - timedelta(days=ABANDONED_DAYS)
        stale = [row['game_id'] for row in GameReplayFrame.objects.exclude(game__status='finished').order_by().values(
            'game_id').annotate(last=Max('saved_at')).filter(last__lt=limit)]
        if stale:
            with transaction.atomic():
                GameReplayFrame.objects.filter(game_id__in=stale).delete()
    except Exception:
        log.exception('falha ao limpar retratos de partidas abandonadas')


# --------------------------------------------------------------------------------------
# Pagina de replay
# --------------------------------------------------------------------------------------

def visible_frames(game):
    """{turno: (tipo, retrato)} dos turnos ja encerrados.

    Com a partida em andamento o turno atual ainda nao terminou: um retrato com o numero
    dele (ou maior) e de um passar de turno que foi desfeito, ou de um fim de partida que
    foi revertido, e nao vale.
    """
    frames = {}
    finished = game.status == 'finished'
    for turn, kind, data in GameReplayFrame.objects.filter(game_id=game.id).order_by('turn').values_list(
            'turn', 'kind', 'data'):
        if turn > game.turn_number or (not finished and turn >= game.turn_number):
            continue
        try:
            frame = unpack(data)
        except Exception:
            log.exception('retrato ilegivel: partida %s, turno %s', game.id, turn)
            continue
        if isinstance(frame, dict) and frame.get('v') == FRAME_VERSION:
            frames[turn] = ('end' if finished and turn == game.turn_number else 'turn', frame)
    return frames


def _row_of(type_line):
    text = (type_line or '').split(' // ')[0].lower()
    if 'creature' in text:
        return 'creatures'
    if 'land' in text:
        return 'lands'
    return 'enchantments'


# O registro da mesa escreve as zonas com o nome interno ("moveu Forest de hand para
# battlefield"). No replay a lista de jogadas e o que se le: as zonas vao em portugues.
_ZONE_FROM = {
    'hand': 'da mão', 'battlefield': 'do campo', 'graveyard': 'do cemitério', 'exile': 'do exílio',
    'library': 'da biblioteca', 'command': 'da zona de comando', 'stack': 'da pilha',
}
_ZONE_TO = {
    'hand': 'a mão', 'battlefield': 'o campo', 'graveyard': 'o cemitério', 'exile': 'o exílio',
    'library': 'a biblioteca', 'command': 'a zona de comando', 'stack': 'a pilha',
}
_MOVE_TEXT = re.compile(r'^(.* moveu .*) de (%s) para (%s)$' % ('|'.join(_ZONE_FROM), '|'.join(_ZONE_TO)), re.S)


def play_text(text):
    """Texto de uma jogada como a pagina de replay mostra."""
    text = text or ''
    move = _MOVE_TEXT.match(text)
    if move:
        return f'{move.group(1)} {_ZONE_FROM[move.group(2)]} para {_ZONE_TO[move.group(3)]}'
    return text


# O registro guarda tudo o que foi feito, inclusive o que depois foi desfeito, e cada linha
# leva o turno em que foi escrita. Para o replay, uma linha "desfez a ultima jogada" muda o
# que as linhas de antes dela querem dizer:
#   - a mesa voltou para um turno anterior: o turno de depois nao existiu, e o que foi
#     escrito nele passa para a lista do turno em que a mesa voltou;
#   - a mudanca de vida desfeita deixa de marcar a eliminacao (ou a volta) que tinha marcado.
# As linhas continuam na lista, como qualquer jogada desfeita: so perdem o destaque.
_LIFE_ACTIONS = ('change_life', 'commander_damage')
_MERGE_GAP_MS = 2500   # jogadas iguais juntadas num desfazer so (a mesa junta com ate 1,5 s entre elas)


def _take_back(played, undo, action, text, active_of, out):
    turn = undo['turn']
    for item in played:
        if item['turn'] > turn:
            item['turn'] = turn
            if item['entry'][3] == 'turn':
                item['entry'][3], item['entry'][4] = '', None
    for later in [number for number in active_of if number > turn]:
        del active_of[later]
    if action not in _LIFE_ACTIONS:
        return
    many = (text or '').endswith('(várias))')
    newer = None
    for item in reversed(played):
        if item['by'] != undo['by'] or item['kind'] != action or item['gone']:
            continue
        if newer is not None and newer - item['entry'][2] > _MERGE_GAP_MS:
            break
        item['gone'] = True
        entry = item['entry']
        if entry[3] == 'out':
            entry[3] = ''
            out.discard(item['target'])
        elif entry[3] == 'back':
            entry[3] = ''
            out.add(item['target'])
        if not many:
            break
        newer = entry[2]


def replay_data(game, seats, rows):
    """Tudo o que a pagina de replay desenha, pronto para virar JSON.

    seats: GamePlayers da partida (com player e deck), em ordem de assento.
    rows: o registro da partida (stats.action_rows).
    """
    from cards.models import Card
    from . import replay_steps as steps
    from .stats import _is_close, _life_change

    by_id = {seat.id: seat for seat in seats}
    by_name = {seat.player.nickname: seat for seat in seats}
    frames = visible_frames(game)

    # ----- jogadas de cada turno: [assento de quem fez, texto, horario em ms, destaque, assento de quem sofreu,
    #        ops que a jogada faz na mesa (replay_steps), tipo da jogada]
    played = []   # as jogadas na ordem em que aconteceram, com o que o desfazer precisa saber delas
    active_of = {}
    out = set()
    for player_id, action_type, data, text, timestamp, turn in rows:
        seat = by_id.get(player_id)
        data = data if isinstance(data, dict) else {}
        turn = max(int(turn or 1), 1)
        entry = [seat.seat_position if seat else None, play_text(text), int(timestamp.timestamp() * 1000), '', None,
                 [], steps.kind_of(action_type, data, text)]
        item = {'turn': turn, 'entry': entry, 'by': player_id, 'kind': None, 'target': None, 'gone': False,
                'type': action_type, 'data': data, 'text': text or ''}
        if action_type == 'life_change':
            item['kind'] = 'commander_damage' if 'commander' in data else 'change_life'
        if action_type == 'manual' and data.get('undo'):
            _take_back(played, item, data['undo'], text, active_of, out)
        if action_type == 'turn_change':
            active = next((s for name, s in by_name.items() if (text or '').endswith(f' - {name}')), None)
            if active:
                active_of[turn] = active.seat_position
            entry[0], entry[3], entry[4] = None, 'turn', active.seat_position if active else None
        elif action_type == 'starting_player' and turn <= 1 and isinstance(data.get('seat'), int):
            # O dono da mesa pode refazer o sorteio no turno 1: quem comeca e o do ultimo sorteio
            active_of[1] = data['seat']
        elif action_type == 'concede' and seat:
            entry[3], entry[4] = 'out', seat.seat_position
            out.add(seat.id)
        elif _is_close(action_type, text):
            entry[3] = 'end'
        elif action_type == 'game_start':
            entry[3] = 'start'
            if isinstance(data.get('seat'), int):    # MESA-LIMITADA: o draft ja nasce com quem comeca
                active_of[1] = data['seat']
        change = _life_change(action_type, data, text)
        if change and change[0] in by_name:
            target = by_name[change[0]]
            entry[4] = target.seat_position
            item['target'] = target.id
            if change[2] <= 0 < change[1]:
                entry[3] = 'out'
                out.add(target.id)
            elif change[1] <= 0 < change[2] and target.id in out:
                entry[3] = 'back'
                out.discard(target.id)
        played.append(item)

    plays, items_by_turn = {}, {}
    played.sort(key=lambda item: item['turn'])      # estavel: dentro do turno, a ordem em que aconteceram
    for item in played:
        plays.setdefault(item['turn'], []).append(item['entry'])
        items_by_turn.setdefault(item['turn'], []).append(item)

    last_turn = max([game.turn_number, 1] + list(plays) + list(frames))
    winner = by_id.get(game.winner_id) if game.status == 'finished' and game.winner_id else None
    if winner:
        when = plays[last_turn][-1][2] if plays.get(last_turn) else int(game.created_at.timestamp() * 1000)
        plays.setdefault(last_turn, []).append(
            [winner.seat_position, f'{winner.player.nickname} venceu a partida', when, 'win', winner.seat_position,
             [], 'win'])

    # ----- cartas citadas nos retratos, e as que o registro mostrou a mesa inteira pelo nome
    # (para a jogada ter imagem mesmo quando a carta nao chega ao fim do turno em zona nenhuma)
    card_ids = set()
    for _kind, frame in frames.values():
        for player in frame.get('players') or []:
            for zone in ('bf', 'gy', 'ex', 'cmd'):
                card_ids.update(card['c'] for card in player.get(zone) or [] if card.get('c'))
        card_ids.update(item[2] for item in frame.get('cmd') or [] if item[2])
    by_name, commanders = {}, set()
    if frames:
        seat_of = {seat.id: seat.seat_position for seat in seats}
        names = sorted(steps.public_names(played))
        for start in range(0, len(names), 400):
            for name, card_id, owner_id in GameObject.objects.filter(
                    game_id=game.id, card__name__in=names[start:start + 400]).order_by('card_id').values_list(
                    'card__name', 'card_id', 'owner_id').distinct():
                by_name.setdefault(name, {}).setdefault(seat_of.get(owner_id), card_id)
                card_ids.add(card_id)
        for owner_id, card_id in GameObject.objects.filter(
                game_id=game.id, is_commander=True, card__isnull=False).values_list('owner_id', 'card_id'):
            if owner_id in seat_of:
                commanders.add((seat_of[owner_id], card_id))
                card_ids.add(card_id)
    cards, card_names, card_rows = {}, {}, {}
    card_ids = sorted(card_ids)
    for start in range(0, len(card_ids), 400):
        for card in Card.every.filter(id__in=card_ids[start:start + 400]).values(
                'id', 'name', 'type_line', 'image_small', 'image_normal',
                'back_face_name', 'back_face_image_small', 'back_face_image_normal'):
            entry = [card['name'], card['image_small'] or card['image_normal'] or '',
                     card['image_normal'] or card['image_small'] or '', ROW_CODES[_row_of(card['type_line'])]]
            if card['back_face_name'] and (card['back_face_image_small'] or card['back_face_image_normal']):
                entry += [card['back_face_name'], card['back_face_image_small'] or card['back_face_image_normal'],
                          card['back_face_image_normal'] or card['back_face_image_small']]
            cards[card['id']] = entry
            card_names[card['id']] = tuple(name for name in (
                card['name'], card['name'].split(' // ')[0], card['back_face_name']) if name)
            card_rows[card['id']] = entry[3]

    turns = []
    for number in range(1, last_turn + 1):
        kind, frame = frames.get(number, (None, None))
        active = active_of.get(number)
        if active is None and frame:
            active = frame.get('active')
        turns.append({
            'n': number, 'active': active, 'plays': plays.get(number, []),
            'kind': kind, 'frame': frame,
            'live': game.status != 'finished' and number == game.turn_number,
        })

    # ----- as jogadas viram passos sobre a mesa, e a partida ganha momentos, vida por turno e resumo
    ctx = steps.Context(seats, card_names, card_rows, by_name, commanders, life=game.starting_life)
    plan = steps.undo_plan(played)
    checked = steps.build_steps(ctx, seats, turns, plan, items_by_turn) if frames else []
    moments, life, summary = steps.storyline(ctx, turns, items_by_turn, plan, _life_change)
    shown = steps.card_ids_in(turns)
    cards = {card_id: entry for card_id, entry in cards.items() if card_id in shown}

    return {
        'players': [{
            'seat': seat.seat_position, 'nickname': seat.player.nickname, 'slug': seat.player.slug,
            'photo_url': seat.player.photo_url, 'avatar_color': seat.player.avatar_color or '#c9a24b',
            'deck': seat.deck.name if seat.deck else '',
            'commander': seat.deck.commander.name if seat.deck and seat.deck.commander else '',
        } for seat in seats],
        'cards': cards,
        'turns': turns,
        'frames': len(frames),
        'finished': game.status == 'finished',
        'winner': winner.seat_position if winner else None,
        'moments': moments,
        'life': life,
        'summary': summary,
        'checked': checked,
    }
