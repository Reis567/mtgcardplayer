"""Numeros tirados das partidas: resultado, duracao e o que o registro de jogadas conta.

Usado pela pagina da partida, pelo perfil do jogador e pela pagina do deck. Nada
aqui grava no banco.
"""
import re

from django.db.models import Max

from .models import GameAction, GameObject

RESULT_LIVE = 'live'    # partida em andamento
RESULT_WON = 'won'
RESULT_LOST = 'lost'
RESULT_NONE = 'none'    # encerrada sem vencedor: nao conta como derrota de ninguem

COUNTER_LABELS = {'red': 'vermelho', 'blue': 'azul', 'green': 'verde', 'yellow': 'amarelo', 'purple': 'roxo'}

# Como o registro e agrupado no filtro da pagina da partida
LOG_GROUPS = [
    ('cards', 'Cartas', ('zone_change', 'draw', 'play_land', 'cast_spell', 'put_top', 'put_bottom',
                         'shuffle_into', 'reveal', 'discard', 'scry', 'look_top')),
    ('life', 'Vida e marcadores', ('life_change', 'counter_change', 'damage')),
    ('turns', 'Turnos e fases', ('turn_change', 'phase_change', 'starting_player', 'game_start', 'game_end',
                                 'concede', 'win', 'lose')),
    ('taps', 'Virar e desvirar', ('tap', 'untap', 'untap_all')),
    ('tokens', 'Fichas e dados', ('create_token', 'dice_roll')),
]
_GROUP_OF = {action_type: key for key, _label, types in LOG_GROUPS for action_type in types}

_CMD_LIFE = re.compile(r', vida (-?\d+) -> (-?\d+)$')
_ONTO_FIELD_FROM = ('hand', 'command', 'graveyard', 'exile', 'library', 'stack')


_CLOSE_TEXT = ' encerrou a partida'


def _is_close(action_type, text):
    """O aviso de encerramento manual: a pagina grava como game_end, a mesa como manual."""
    return action_type == 'game_end' or (action_type == 'manual' and (text or '').endswith(_CLOSE_TEXT))


def seat_result(game, seat):
    """Resultado de um jogador na partida: venceu, perdeu, sem resultado ou em andamento."""
    if game.status != 'finished':
        return RESULT_LIVE
    if seat.has_won or game.winner_id == seat.id:
        return RESULT_WON
    if game.winner_id is None:
        return RESULT_NONE
    return RESULT_LOST


def format_duration(seconds):
    """'2 h 05 min', '37 min', 'menos de 1 min'. None quando nao ha o que medir."""
    if seconds is None:
        return None
    seconds = int(max(seconds, 0))
    minutes = seconds // 60
    if minutes < 1:
        return 'menos de 1 min'
    hours, minutes = divmod(minutes, 60)
    if hours >= 48:
        days, hours = divmod(hours, 24)
        return f'{days} d {hours} h'
    if hours:
        return f'{hours} h {minutes:02d} min'
    return f'{minutes} min'


# Ultima jogada de partidas ja encerradas: nao muda mais, entao e calculada uma vez por
# processo. A chave leva finished_at e o turno para o caso de a partida ser reaberta.
_last_play_cache = {}


def last_plays(games):
    """{id da partida: horario da ultima jogada registrada}, sem contar o aviso de encerramento.

    A duracao da partida vai de created_at ate aqui. finished_at nao serve para isso:
    partida esquecida aberta e encerrada dias depois teria "dias" de duracao, e partida
    que termina com vencedor nem sempre tem finished_at.
    """
    result, missing = {}, {}
    for game in games:
        key = (game.id, game.finished_at, game.turn_number)
        if game.status == 'finished' and key in _last_play_cache:
            result[game.id] = _last_play_cache[key]
        else:
            missing[game.id] = (game, key)
    if missing:
        rows = GameAction.objects.filter(game_id__in=list(missing)).exclude(action_type='game_end').exclude(
            action_type='manual', display_text__endswith=_CLOSE_TEXT,
        ).values('game_id').annotate(last=Max('timestamp'))
        found = {row['game_id']: row['last'] for row in rows}
        for game_id, (game, key) in missing.items():
            last = found.get(game_id) or game.created_at
            result[game_id] = last
            if game.status == 'finished':
                _last_play_cache[key] = last
    return result


def play_seconds(game, last_play):
    """Tempo de jogo em segundos (do inicio ate a ultima jogada)."""
    if not last_play:
        return 0
    return max((last_play - game.created_at).total_seconds(), 0)


def _life_change(action_type, data, text):
    """(apelido do alvo, vida antes, vida depois, comandante ou None) de uma mudanca de vida."""
    if action_type != 'life_change' or not isinstance(data, dict) or 'target' not in data:
        return None
    if 'commander' in data:
        match = _CMD_LIFE.search(text or '')
        if not match:
            return None  # dano de comandante anotado sem mexer na vida
        return data['target'], int(match.group(1)), int(match.group(2)), data['commander']
    try:
        return data['target'], int(data['old']), int(data['new']), None
    except (KeyError, TypeError, ValueError):
        return None


def build_summary(game, seats):
    """Tudo o que a pagina da partida mostra alem dos dados do proprio GamePlayer.

    seats: GamePlayers da partida (com player e deck carregados), em ordem de assento.
    Le o registro inteiro uma vez so.
    """
    by_id = {seat.id: seat for seat in seats}
    by_name = {seat.player.nickname: seat for seat in seats}
    numbers = {seat.id: {
        'actions': 0, 'draws': 0, 'onto_field': 0, 'commander_casts': 0, 'to_graveyard': 0, 'to_exile': 0,
        'discards': 0, 'tokens': 0, 'dice': 0, 'life_lost': 0, 'life_gained': 0, 'turns': 0, 'turn_seconds': 0,
    } for seat in seats}

    # [assento de quem fez ou None, grupo, turno, horario em ms, texto, assento de quem sofreu ou None]
    log = []
    life = {seat.id: 40 for seat in seats}
    life_events = []         # (turno, id do GamePlayer, vida)
    out = {}                 # id do GamePlayer -> {'at': indice, 'cause': ..., 'commander': ...}
    turn_starts = {}         # turno -> (horario, id de quem joga ou None)
    first_seat = None
    closing = None
    last_play = None
    index = 0

    rows = GameAction.objects.filter(game=game).order_by('timestamp').values_list(
        'player_id', 'action_type', 'data', 'display_text', 'timestamp', 'turn_number')
    for player_id, action_type, data, text, timestamp, turn in rows.iterator(chunk_size=2000):
        index += 1
        seat = by_id.get(player_id)
        data = data if isinstance(data, dict) else {}
        entry = [seat.seat_position if seat else None, _GROUP_OF.get(action_type, 'other'), turn,
                 int(timestamp.timestamp() * 1000), text, None]
        log.append(entry)
        if action_type in ('life_change', 'counter_change') and data.get('target') in by_name:
            entry[5] = by_name[data['target']].seat_position  # "Fulano: 40 -> 37" fala do alvo

        if _is_close(action_type, text):
            entry[1] = _GROUP_OF['game_end']
            closing = {'by': data.get('by') or (seat.player.nickname if seat else ''), 'at': timestamp}
            continue
        last_play = timestamp

        if seat:
            mine = numbers[seat.id]
            mine['actions'] += 1
            if action_type == 'draw':
                mine['draws'] += 1
            elif action_type == 'zone_change' and not data.get('is_token'):
                origin, target = data.get('from'), data.get('to')
                amount = len(data['cards']) if isinstance(data.get('cards'), list) else 1
                if origin == 'library' and target == 'hand':
                    mine['draws'] += amount
                elif target == 'battlefield' and origin in _ONTO_FIELD_FROM:
                    mine['onto_field'] += amount
                    if origin == 'command':
                        mine['commander_casts'] += amount
                elif target == 'graveyard' and origin != 'graveyard':
                    mine['to_graveyard'] += amount
                elif target == 'exile' and origin != 'exile':
                    mine['to_exile'] += amount
            elif action_type == 'discard':
                mine['discards'] += len(data['cards']) if isinstance(data.get('cards'), list) else 1
            elif action_type == 'create_token':
                try:
                    mine['tokens'] += max(int(data.get('count') or 1), 1)
                except (TypeError, ValueError):
                    mine['tokens'] += 1
            elif action_type == 'dice_roll':
                mine['dice'] += 1
            elif action_type == 'concede':
                out[seat.id] = {'at': index, 'cause': 'concede', 'commander': None}

        if action_type == 'turn_change':
            active = next((s for name, s in by_name.items() if (text or '').endswith(f' - {name}')), None)
            turn_starts[turn] = (timestamp, active.id if active else None)
            # "Turno 5 - Fulano" e da mesa e fala de quem vai jogar, nao de quem passou a vez
            entry[0], entry[5] = None, active.seat_position if active else None
        elif action_type == 'starting_player' and turn <= 1:
            first_seat = next((s for s in seats if s.seat_position == data.get('seat')), first_seat)

        change = _life_change(action_type, data, text)
        if change:
            target = by_name.get(change[0])
            if target:
                _name, before, after, commander = change
                if after < before:
                    numbers[target.id]['life_lost'] += before - after
                else:
                    numbers[target.id]['life_gained'] += after - before
                life[target.id] = after
                life_events.append((turn, target.id, after))
                if after <= 0 < before:
                    out[target.id] = {'at': index, 'cause': 'commander' if commander else 'life',
                                      'commander': commander}
                elif before <= 0 < after and out.get(target.id, {}).get('cause') != 'concede':
                    out.pop(target.id, None)  # a vida voltou: eliminacao desfeita

    # ----- turnos: quanto durou cada um e de quem era
    end = last_play or game.created_at
    if 1 not in turn_starts and game.turn_number >= 1:
        turn_starts[1] = (game.created_at, first_seat.id if first_seat else None)
    ordered = sorted(turn_starts.items())
    turn_total, turn_count = 0, 0
    for position, (turn, (started, active_id)) in enumerate(ordered):
        finished = ordered[position + 1][1][0] if position + 1 < len(ordered) else end
        if position + 1 == len(ordered) and game.status != 'finished':
            continue  # turno ainda em curso
        seconds = max((finished - started).total_seconds(), 0)
        turn_total += seconds
        turn_count += 1
        if active_id in numbers:
            numbers[active_id]['turns'] += 1
            numbers[active_id]['turn_seconds'] += seconds

    # ----- quem saiu, e em que ordem
    eliminated = sorted(
        ((info['at'], seat_id, info) for seat_id, info in out.items() if not by_id[seat_id].is_alive),
        key=lambda item: item[0])
    exits = {}
    for order, (_at, seat_id, info) in enumerate(eliminated, start=1):
        exits[seat_id] = {'order': order, 'cause': info['cause'], 'commander': info['commander']}

    # ----- dano de comandante: {assento do alvo: {id do comandante: dano}}
    commanders = {
        str(obj.id): obj for obj in
        GameObject.objects.filter(game=game, is_commander=True).select_related('card')
    }
    damage_taken = {seat.id: [] for seat in seats}
    stored = (game.table_state or {}).get('cmd_damage') or {}
    for seat in seats:
        for commander_id, amount in (stored.get(str(seat.seat_position)) or {}).items():
            try:
                amount = int(amount)
            except (TypeError, ValueError):
                continue
            commander = commanders.get(str(commander_id))
            if amount <= 0 or not commander:
                continue
            damage_taken[seat.id].append({
                'name': commander.card.name if commander.card else 'Comandante',
                'owner': by_id.get(commander.owner_id),
                'amount': amount,
                'lethal': amount >= 21,
            })
        damage_taken[seat.id].sort(key=lambda item: -item['amount'])
    casts = {}
    for commander in commanders.values():
        casts.setdefault(commander.owner_id, []).append({
            'name': commander.card.name if commander.card else 'Comandante',
            'image': (commander.card.image_normal or '') if commander.card else '',
            'casts': commander.commander_cast_count,
        })

    # ----- vida ao longo da partida, com o turno como eixo
    per_turn = {}
    for turn, _seat_id, _value in life_events:
        per_turn[turn] = per_turn.get(turn, 0) + 1
    seen = {}
    series = {seat.id: [[1, 40]] for seat in seats}
    for turn, seat_id, value in life_events:
        seen[turn] = seen.get(turn, 0) + 1
        x = max(turn, 1) + seen[turn] / (per_turn[turn] + 1)
        series[seat_id].append([round(x, 3), value])
    last_turn = max([game.turn_number, 1] + [turn for turn, _s, _v in life_events])
    for seat in seats:
        series[seat.id].append([last_turn + 1, series[seat.id][-1][1]])

    return {
        'numbers': numbers,
        'log': log,
        'log_total': len(log),
        'plays': len(log) - (1 if closing else 0),
        'closing': closing,
        'last_play': last_play,
        'seconds': play_seconds(game, last_play),
        'exits': exits,
        'damage_taken': damage_taken,
        'casts': casts,
        'life_events': len(life_events),
        'life_series': series,
        'last_turn': last_turn,
        'turn_average': (turn_total / turn_count) if turn_count else None,
        'turns_measured': turn_count,
    }
