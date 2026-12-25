"""Analises tiradas do registro de jogadas.

`digest` resume uma partida numa passada pelo registro; perfil, deck e grupo somam os
resumos das partidas que terminaram com vencedor. Nada aqui grava no banco: o resumo de
partida terminada fica guardado na memoria do processo, porque ela nao muda mais.

So entra o que o registro sustenta. A mesa anota quem mexeu na vida, nao quem causou o
dano: por isso "quem eliminou quem" so existe quando a queda veio de dano de comandante.
"""
from collections import Counter

from .models import GameAction, GameObject
from .stats import ACTION_COLUMNS, MIN_SAMPLE, _is_close, _life_change, format_duration

SKIP_TURN = 10        # turno passado em menos que isso (segundos) nao conta como turno jogado
SWING_GAP = 20        # cliques de vida do mesmo jogador ate esse intervalo viram uma variacao so

BASIC_LANDS = frozenset((
    'plains', 'island', 'swamp', 'mountain', 'forest', 'wastes',
    'snow-covered plains', 'snow-covered island', 'snow-covered swamp',
    'snow-covered mountain', 'snow-covered forest',
))
_ONTO_FIELD_FROM = ('hand', 'command', 'graveyard', 'exile', 'library', 'stack')
_ROWS = ACTION_COLUMNS


def _names(data):
    """Nomes de carta citados numa jogada."""
    card = data.get('card')
    if isinstance(card, str) and card and not card.startswith('uma carta'):
        yield card
    cards = data.get('cards')
    if isinstance(cards, list):
        for name in cards:
            if isinstance(name, str) and name and not name.startswith('uma carta'):
                yield name


def digest(game, seats, commanders, rows):
    """Resumo de uma partida.

    seats: [{'id', 'pos', 'player_id', 'deck_id', 'name', 'commanders': nomes, 'alive'}]
    commanders: {id do GameObject comandante (texto): id do GamePlayer dono}
    rows: jogadas em ordem de horario, nas colunas de _ROWS
    """
    by_id = {seat['id']: seat for seat in seats}
    by_name = {seat['name']: seat for seat in seats}
    by_pos = {seat['pos']: seat for seat in seats}
    owner_of = {}       # nome do comandante -> assento do dono
    for seat in seats:
        for name in seat['commanders']:
            owner_of.setdefault(name, seat['pos'])

    out = {seat['pos']: {
        'player_id': seat['player_id'], 'deck_id': seat['deck_id'],
        'actions': 0, 'draws': 0, 'onto_field': 0, 'lands': 0, 'tokens': 0, 'searches': 0,
        'casts': 0, 'cast_turn': None, 'cast_own_turn': None,
        'life_min': game.starting_life, 'life_max': game.starting_life, 'life_lost': 0, 'life_gained': 0,
        'played': Counter(), 'seen': set(),
        'turns': 0, 'skipped': 0, 'turn_seconds': 0, 'longest': None,
        'place': None, 'exit': None, 'order': None, 'dealt': {},
    } for seat in seats}

    life = {seat['pos']: game.starting_life for seat in seats}
    gone = {}                # assento -> {'at', 'turn', 'cause', 'commander'}
    turn_starts = {}         # turno -> (horario, assento de quem joga ou None)
    own_turns = Counter()    # turnos ja comecados por assento
    turn_actions = Counter()
    open_swings, swings = {}, []
    leads, leader = [], None
    card_uses, card_owner = Counter(), {}
    not_cards = set()        # terrenos e fichas, pelo nome em minusculas
    start_pos = None
    last_play = None
    index = 0

    def close_swing(pos):
        swing = open_swings.pop(pos, None)
        if swing and swing['after'] != swing['before']:
            swings.append(swing)

    def check_leader(turn):
        nonlocal leader
        alive = [pos for pos in life if pos not in gone]
        if not alive:
            return
        best = max(life[pos] for pos in alive)
        top = [pos for pos in alive if life[pos] == best]
        if len(top) == 1 and top[0] != leader:
            leads.append({'turn': turn, 'pos': top[0], 'life': best, 'first': leader is None})
            leader = top[0]

    for player_id, action_type, data, text, timestamp, turn in rows:
        index += 1
        data = data if isinstance(data, dict) else {}
        if _is_close(action_type, text):
            continue
        last_play = timestamp
        seat = by_id.get(player_id)
        pos = seat['pos'] if seat else None

        if action_type == 'turn_change':
            active = next((s for name, s in by_name.items() if (text or '').endswith(f' - {name}')), None)
            check_leader(max(turn - 1, 1))
            turn_starts[turn] = (timestamp, active['pos'] if active else None)
            if active:
                own_turns[active['pos']] += 1
            continue                     # a troca de turno e da mesa, nao e jogada
        if action_type == 'starting_player' or (action_type == 'game_start' and 'seat' in data):   # MESA-LIMITADA
            if turn <= 1 and data.get('seat') in by_pos:
                start_pos = data['seat']
            continue

        if seat:
            mine = out[pos]
            mine['actions'] += 1
            turn_actions[turn] += 1
            for name in _names(data):
                mine['seen'].add(name)
            if action_type == 'draw':
                mine['draws'] += 1
            elif action_type == 'zone_change':
                origin, target = data.get('from'), data.get('to')
                card = data.get('card') if isinstance(data.get('card'), str) else None
                if data.get('is_token'):
                    if card:
                        not_cards.add(card.lower())
                elif origin == 'library' and target == 'hand':
                    mine['draws'] += len(data['cards']) if isinstance(data.get('cards'), list) else 1
                elif target == 'battlefield' and origin in _ONTO_FIELD_FROM and card:
                    mine['onto_field'] += 1
                    is_land = data.get('row') == 'lands' or card.lower() in BASIC_LANDS
                    if is_land:
                        not_cards.add(card.lower())
                        if origin == 'hand':
                            mine['lands'] += 1
                    elif not card.startswith('uma carta'):       # carta escondida nao tem nome
                        mine['played'][card] += 1
                    if origin == 'command' and card in seat['commanders']:
                        mine['casts'] += 1
                        if mine['cast_turn'] is None:
                            mine['cast_turn'] = turn
                            # O turno 1 nao tem troca de turno no registro: e de quem comecou
                            opened = 1 if pos == start_pos and 1 not in turn_starts else 0
                            mine['cast_own_turn'] = max(own_turns[pos] + opened, 1)
            elif action_type == 'create_token':
                try:
                    mine['tokens'] += max(int(data.get('count') or 1), 1)
                except (TypeError, ValueError):
                    mine['tokens'] += 1
                if isinstance(data.get('token_name'), str):
                    not_cards.add(data['token_name'].lower())
            elif action_type == 'look_top' and data.get('full'):
                mine['searches'] += 1
            elif action_type == 'concede':
                gone[pos] = {'at': index, 'turn': turn, 'cause': 'concede', 'commander': None}

            if action_type in ('tap', 'untap', 'zone_change', 'counter_change', 'reveal', 'put_top',
                               'put_bottom', 'shuffle_into'):
                for name in _names({'card': data.get('card')}):   # "uma carta" e carta escondida
                    card_uses[name] += 1
                    card_owner.setdefault(name, pos)

        change = _life_change(action_type, data, text)
        if change and change[0] in by_name:
            target = by_name[change[0]]['pos']
            _name, before, after, commander = change
            mine = out[target]
            if after < before:
                mine['life_lost'] += before - after
            else:
                mine['life_gained'] += after - before
            mine['life_min'] = min(mine['life_min'], after)
            mine['life_max'] = max(mine['life_max'], after)
            life[target] = after

            swing = open_swings.get(target)
            if swing and (swing['turn'] != turn or (timestamp - swing['last']).total_seconds() > SWING_GAP):
                close_swing(target)
                swing = None
            if swing is None:
                swing = open_swings[target] = {
                    'pos': target, 'before': before, 'after': after, 'turn': turn, 'last': timestamp,
                    'at': timestamp, 'commanders': set(), 'by': pos,
                }
            swing['after'], swing['last'] = after, timestamp
            if commander and after < before:
                swing['commanders'].add(commander)

            if after <= 0 < before:
                gone[target] = {'at': index, 'turn': turn, 'cause': 'commander' if commander else 'life',
                                'commander': commander}
            elif before <= 0 < after and gone.get(target, {}).get('cause') != 'concede':
                gone.pop(target, None)       # a vida voltou: eliminacao desfeita

    for pos in list(open_swings):
        close_swing(pos)
    last_turn = max([game.turn_number or 1, 1] + list(turn_starts))
    check_leader(last_turn)

    # ----- turnos: de quem era, quanto durou, quantas jogadas teve
    finished = game.status == 'finished'
    end = last_play or game.created_at
    if 1 not in turn_starts:
        turn_starts[1] = (game.created_at, start_pos)
    elif turn_starts[1][1] is None:
        turn_starts[1] = (turn_starts[1][0], start_pos)
    if start_pos is None:
        start_pos = turn_starts[1][1]
    ordered = sorted(turn_starts.items())
    turns = []
    for position, (turn, (started, pos)) in enumerate(ordered):
        is_last = position + 1 == len(ordered)
        if is_last and not finished:
            break                            # turno ainda em curso
        seconds = max(((end if is_last else ordered[position + 1][1][0]) - started).total_seconds(), 0)
        turns.append((turn, pos, round(seconds), turn_actions.get(turn, 0)))
        if pos in out:
            mine = out[pos]
            if seconds < SKIP_TURN:
                mine['skipped'] += 1
            else:
                mine['turns'] += 1
                mine['turn_seconds'] += seconds
                if mine['longest'] is None or seconds > mine['longest'][0]:
                    mine['longest'] = (round(seconds), turn)

    # ----- ordem de jogada, saida e colocacao
    if start_pos is not None:
        ring = sorted(by_pos)
        first = ring.index(start_pos)
        for offset in range(len(ring)):
            out[ring[(first + offset) % len(ring)]]['order'] = offset
    exits = sorted(((info['at'], pos, info) for pos, info in gone.items() if not by_pos[pos]['alive']),
                   key=lambda item: item[0])
    for order, (_at, pos, info) in enumerate(exits, start=1):
        out[pos]['exit'] = {
            'order': order, 'turn': info['turn'], 'cause': info['cause'], 'commander': info['commander'],
            'by': owner_of.get(info['commander']) if info['commander'] else None,
        }
    winner_pos = next((seat['pos'] for seat in seats if game.winner_id and seat['id'] == game.winner_id), None)
    if finished and winner_pos is not None:
        out[winner_pos]['place'] = 1
        for rank, (_at, pos, _info) in enumerate(reversed(exits), start=2):
            if pos != winner_pos:
                out[pos]['place'] = rank

    # ----- dano de comandante por par (o total que ficou anotado na mesa)
    pairs = []
    stored = (game.table_state or {}).get('cmd_damage') or {}
    for seat in seats:
        for commander_id, amount in (stored.get(str(seat['pos'])) or {}).items():
            try:
                amount = int(amount)
            except (TypeError, ValueError):
                continue
            owner = by_id.get(commanders.get(str(commander_id)))
            if amount > 0 and owner:
                out[owner['pos']]['dealt'][seat['pos']] = out[owner['pos']]['dealt'].get(seat['pos'], 0) + amount
    for attacker, mine in out.items():
        for target, amount in mine['dealt'].items():
            pairs.append((amount, attacker, target))
    pairs.sort(key=lambda item: (-item[0], item[1], item[2]))

    swings.sort(key=lambda swing: (-abs(swing['after'] - swing['before']), swing['at']))
    turn_owner = {turn: pos for turn, (_started, pos) in turn_starts.items()}
    top_swings = [{
        'pos': swing['pos'], 'before': swing['before'], 'after': swing['after'], 'turn': swing['turn'],
        'turn_pos': turn_owner.get(swing['turn']), 'commanders': sorted(swing['commanders']),
        'by': swing['by'], 'ms': int(swing['at'].timestamp() * 1000),
    } for swing in swings[:8]]

    top_cards = [(name, count, card_owner.get(name)) for name, count in card_uses.most_common(40)
                 if name.lower() not in not_cards][:14]
    played = sum(1 for _turn, _pos, seconds, _actions in turns if seconds >= SKIP_TURN)
    return {
        'game_id': game.id, 'created': game.created_at, 'size': len(seats), 'turns': last_turn,
        'seconds': max((end - game.created_at).total_seconds(), 0) if last_play else 0,
        'winner': winner_pos, 'start': start_pos, 'seats': out,
        'turn_list': turns, 'turns_played': played,
        'turn_seconds': sum(seconds for _t, _p, seconds, _a in turns if seconds >= SKIP_TURN),
        'swings': top_swings, 'leads': leads, 'pairs': pairs, 'top_cards': top_cards,
        'actions': sum(mine['actions'] for mine in out.values()),
    }


# --------------------------------------------------------------------------------------
# Resumos de varias partidas, guardados enquanto o processo vive
# --------------------------------------------------------------------------------------

_digest_cache = {}


def _stamp(game):
    return (game.status, game.winner_id, game.finished_at, game.turn_number)


def _seat_dicts(seats, deck_commanders):
    return [{
        'id': seat.id, 'pos': seat.seat_position, 'player_id': seat.player_id, 'deck_id': seat.deck_id,
        'name': seat.player.nickname, 'commanders': deck_commanders.get(seat.deck_id, ()),
        'alive': seat.is_alive,
    } for seat in seats]


def seat_dicts_for(seats):
    """Assentos de uma partida no formato do digest, com os decks ja carregados."""
    return _seat_dicts(seats, {
        seat.deck_id: tuple(card.name for card in (seat.deck.commander, seat.deck.partner_commander) if card)
        for seat in seats
    })


def digests(games, table):
    """{id da partida: digest} das partidas dadas (so as terminadas com vencedor).

    table: {id da partida: [GamePlayer com player carregado]} com todos os assentos.
    Partida ja resumida sai da memoria; as outras custam tres consultas no total (quatro
    se as partidas vieram sem table_state, que guarda o dano de comandante).
    """
    from decks.models import Deck
    from .models import Game

    result, missing = {}, []
    for game in games:
        # Partida de teste ou contra a maquina nao entra em soma nenhuma (game/history.py)
        if game.status != 'finished' or not game.winner_id or not game.counts_for_history:
            continue
        cached = _digest_cache.get(game.id)
        if cached and cached[0] == _stamp(game):
            result[game.id] = cached[1]
        else:
            missing.append(game)
    if not missing:
        return result

    ids = [game.id for game in missing]
    bare = [game.id for game in missing if 'table_state' in game.get_deferred_fields()]
    if bare:        # uma consulta para todas, em vez de uma por partida
        states = dict(Game.objects.filter(id__in=bare).values_list('id', 'table_state'))
        for game in missing:
            if game.id in states:
                game.table_state = states[game.id]
    deck_ids = {seat.deck_id for game in missing for seat in table.get(game.id, ())}
    deck_commanders = {
        deck_id: tuple(name for name in names if name)
        for deck_id, *names in Deck.objects.filter(id__in=deck_ids).values_list(
            'id', 'commander__name', 'partner_commander__name')
    }
    commanders = {}
    for object_id, game_id, owner_id in GameObject.objects.filter(
            game_id__in=ids, is_commander=True).values_list('id', 'game_id', 'owner_id'):
        commanders.setdefault(game_id, {})[str(object_id)] = owner_id
    rows = {}
    for game_id, *row in GameAction.objects.filter(game_id__in=ids).order_by('timestamp').values_list(
            'game_id', *_ROWS).iterator(chunk_size=5000):
        rows.setdefault(game_id, []).append(row)

    for game in missing:
        seats = _seat_dicts(table.get(game.id, ()), deck_commanders)
        value = digest(game, seats, commanders.get(game.id, {}), rows.get(game.id, ()))
        _digest_cache[game.id] = (_stamp(game), value)
        result[game.id] = value
    return result


# --------------------------------------------------------------------------------------
# Contas pequenas usadas por todas as paginas
# --------------------------------------------------------------------------------------

def average(values, digits=1):
    values = [value for value in values if value is not None]
    return round(sum(values) / len(values), digits) if values else None


def decimal(value, digits=1):
    """'2,5' (virgula decimal); None continua None."""
    return None if value is None else f'{value:.{digits}f}'.replace('.', ',')


def ordinal(position):
    return f'{position}º'


def standing_key(won, games, name):
    """A ordem do placar, a mesma no inicio e na pagina do Grupo: mais vitorias; empate, melhor aproveitamento;
    ainda empate, quem jogou mais."""
    return (-won, -(won / games) if games else 0, -games, name.lower())


def record(won, decided):
    """Vitorias em partidas com vencedor: porcentagem so quando a amostra aguenta."""
    return {
        'won': won, 'decided': decided,
        'rate': round(100 * won / decided) if decided >= MIN_SAMPLE else None,
        'text': f'{won} de {decided}' if decided else None,
    }


def is_land(type_line):
    """Terreno pela face da frente (uma carta dupla com terreno no verso conta como magica)."""
    return 'Land' in (type_line or '').split('//')[0]


def clock(seconds):
    """'3 min 20 s', '45 s', '1 h 02 min': tempo de turno, mais fino que format_duration."""
    if seconds is None:
        return None
    seconds = int(round(max(seconds, 0)))
    if seconds >= 3600:
        return format_duration(seconds)
    minutes, rest = divmod(seconds, 60)
    if not minutes:
        return f'{rest} s'
    return f'{minutes} min {rest:02d} s' if rest else f'{minutes} min'


# --------------------------------------------------------------------------------------
# Pagina da partida
# --------------------------------------------------------------------------------------

EXIT_LABELS = {'concede': 'concedeu', 'life': 'vida zerada', 'commander': 'dano de comandante'}


def match_story(game, seats, rows, commanders):
    """O que a pagina da partida conta alem dos numeros: tempo, ritmo, viradas e golpes.

    seats: GamePlayers com player e deck carregados. rows: o registro inteiro, em ordem.
    commanders: {id do GameObject comandante (texto): id do GamePlayer dono}
    """
    # Partida com vencedor nao muda mais: o resumo dela e o mesmo que perfil, deck e grupo usam
    cached = _digest_cache.get(game.id)
    settled = game.status == 'finished' and bool(game.winner_id)
    if settled and cached and cached[0] == _stamp(game):
        data = cached[1]
    else:
        data = digest(game, seat_dicts_for(seats), commanders, rows)
        if settled:
            _digest_cache[game.id] = (_stamp(game), data)
    by_pos = {seat.seat_position: seat for seat in seats}
    name = lambda pos: by_pos[pos].player.nickname if pos in by_pos else 'a mesa'      # noqa: E731

    # ----- tempo de cada jogador (turnos passados em segundos nao entram na media)
    total_seconds = sum(mine['turn_seconds'] for mine in data['seats'].values())
    time_rows = []
    for seat in seats:
        mine = data['seats'][seat.seat_position]
        time_rows.append({
            'seat': seat, 'turns': mine['turns'], 'skipped': mine['skipped'],
            'total': clock(mine['turn_seconds']) if mine['turns'] else None,
            'average': clock(mine['turn_seconds'] / mine['turns']) if mine['turns'] else None,
            'longest': clock(mine['longest'][0]) if mine['longest'] else None,
            'longest_turn': mine['longest'][1] if mine['longest'] else None,
            'share': round(100 * mine['turn_seconds'] / total_seconds) if total_seconds else 0,
        })
    longest = max((row for row in data['turn_list'] if row[1] in by_pos), key=lambda row: row[2], default=None)
    if longest and longest[2] < SKIP_TURN:
        longest = None

    # ----- maiores variacoes de vida
    swings = []
    for swing in data['swings'][:5]:
        delta = swing['after'] - swing['before']
        if abs(delta) < 3:
            continue
        swings.append({
            'seat': by_pos[swing['pos']], 'before': swing['before'], 'after': swing['after'],
            'delta': delta, 'turn': swing['turn'],
            'turn_seat': by_pos.get(swing['turn_pos']) if swing['turn_pos'] != swing['pos'] else None,
            'own_turn': swing['turn_pos'] == swing['pos'],
            'commanders': swing['commanders'],
            'by': by_pos.get(swing['by']) if swing['by'] != swing['pos'] else None,
        })

    # ----- momentos da partida, em ordem
    moments = []

    def moment(turn, order, icon, title, text='', seat=None, tone=''):
        moments.append({'turn': turn, 'order': order, 'icon': icon, 'title': title, 'text': text,
                        'seat': seat, 'tone': tone})

    if data['start'] in by_pos:
        moment(1, 0, 'play', f'{name(data["start"])} começa a partida', seat=by_pos[data['start']])
    for seat in seats:
        mine = data['seats'][seat.seat_position]
        if mine['cast_turn'] is not None:
            cards = [card.name for card in (seat.deck.commander, seat.deck.partner_commander) if card]
            what = cards[0] if len(cards) == 1 else 'um dos comandantes'
            moment(mine['cast_turn'], 1, 'crown', f'{seat.player.nickname} põe {what} no campo pela primeira vez',
                   seat=seat)
    for lead in data['leads']:
        moment(lead['turn'], 2, 'trend-up',
               f'{name(lead["pos"])} {"fica sozinho na frente" if lead["first"] else "passa à frente"} em vida',
               f'{lead["life"]} de vida ao fim do turno', seat=by_pos.get(lead['pos']))
    drops = [swing for swing in swings if swing['delta'] < 0]
    if drops:
        hit = drops[0]
        where = 'no próprio turno' if hit['own_turn'] else (
            f'no turno de {hit["turn_seat"].player.nickname}' if hit['turn_seat'] else '')
        cause = f', dano de comandante de {" e ".join(hit["commanders"])}' if hit['commanders'] else ''
        moment(hit['turn'], 3, 'heart-break', f'Maior queda de vida: {hit["seat"].player.nickname} perde {-hit["delta"]}',
               f'de {hit["before"]} para {hit["after"]} {where}{cause}'.strip(), seat=hit['seat'], tone='blood')
    for seat in seats:
        leaving = data['seats'][seat.seat_position]['exit']
        if leaving:
            cause = EXIT_LABELS[leaving['cause']]
            if leaving['cause'] == 'commander' and leaving['commander']:
                cause = f'dano de comandante de {leaving["commander"]}'
            moment(leaving['turn'], 4, 'flag' if leaving['cause'] == 'concede' else 'skull',
                   f'{seat.player.nickname} sai da partida', cause, seat=seat, tone='blood')
    if data['winner'] in by_pos:
        moment(data['turns'], 5, 'trophy', f'{name(data["winner"])} vence', seat=by_pos[data['winner']], tone='brass')
    moments.sort(key=lambda item: (item['turn'], item['order']))

    return {
        'digest': data,
        'time_rows': time_rows if any(row['turns'] for row in time_rows) else [],
        'skipped': sum(row['skipped'] for row in time_rows),
        'longest': {'seat': by_pos[longest[1]], 'turn': longest[0], 'text': clock(longest[2]),
                    'actions': longest[3]} if longest else None,
        'pace': [list(row) for row in data['turn_list']],
        'swings': swings,
        'moments': moments,
        'lead_changes': sum(1 for lead in data['leads'] if not lead['first']),
        'top_cards': [{'name': card, 'uses': uses, 'seat': by_pos.get(pos)} for card, uses, pos in data['top_cards']],
    }


# --------------------------------------------------------------------------------------
# Somas por jogador, por deck e do grupo (so partidas que terminaram com vencedor)
# --------------------------------------------------------------------------------------

def _concluded(seats):
    return [seat for seat in seats if seat.game.status == 'finished' and seat.game.winner_id]


def _place_rows(places, biggest):
    """Barras de colocacao: quantas partidas em cada lugar."""
    top = max(places.values(), default=0)
    return [{'place': place, 'label': ordinal(place), 'games': places.get(place, 0),
             'share': round(100 * places.get(place, 0) / top) if top else 0}
            for place in range(1, biggest + 1)]


def _exit_summary(exits):
    """Como o jogador ou deck sai das partidas: causas e turno medio."""
    causes = Counter()
    for leaving in exits:
        if leaving['cause'] == 'commander' and leaving['commander']:
            causes[f'Dano de comandante de {leaving["commander"]}'] += 1
        else:
            causes[{'concede': 'Concedeu', 'life': 'Vida zerada', 'commander': 'Dano de comandante'}[leaving['cause']]] += 1
    top = max(causes.values(), default=0)
    return {
        'count': len(exits),
        'solid': len(exits) >= MIN_SAMPLE,
        'turn': round(sum(leaving['turn'] for leaving in exits) / len(exits)) if exits else None,
        'turns': sorted(leaving['turn'] for leaving in exits),
        'causes': [{'label': label, 'games': games, 'share': round(100 * games / top)}
                   for label, games in causes.most_common()],
    }


def _places_text(places):
    """Colocacao contra um comandante: media so com 3 partidas ou mais; antes disso, as colocacoes."""
    if not places:
        return ''
    if len(places) >= MIN_SAMPLE:
        return f'colocação média deste deck {decimal(average(places))}'
    if len(set(places)) == 1:
        return f'este deck ficou em {ordinal(places[0])}' + (' nas duas' if len(places) == 2 else '')
    return 'este deck ficou em ' + ' e '.join(ordinal(place) for place in sorted(places))


def _played_rows(played, games_with, limit, allowed=None):
    rows = [{'name': name, 'times': times, 'games': games_with[name]}
            for name, times in played.items() if allowed is None or name in allowed]
    rows.sort(key=lambda row: (-row['games'], -row['times'], row['name']))
    return rows[:limit]


_group_cache = {}


def group_averages():
    """Medias de todas as partidas concluidas, para comparar um jogador com o grupo.

    Uma consulta leve diz se algo mudou; so entao as partidas sao relidas.
    """
    from django.db.models import Count, Max, Q
    from .models import Game, GamePlayer

    done = Q(status='finished', winner__isnull=False)
    counted = Game.objects.counted()     # so partidas que contam (game/history.py)
    mark = counted.aggregate(total=Count('id', filter=done), last=Max('created_at', filter=done),
                             ended=Max('finished_at', filter=done), turns=Max('turn_number', filter=done))
    key = tuple(mark.values())
    if _group_cache.get('key') == key:
        return _group_cache['value']

    games = list(counted.filter(done).defer('table_state'))
    table = {}
    for seat in GamePlayer.objects.counted().filter(game__in=games).select_related('player').defer(
            'counters', 'recent_action_ids'):
        table.setdefault(seat.game_id, []).append(seat)
    data = digests(games, table)

    turn_seconds = sum(mine['turn_seconds'] for value in data.values() for mine in value['seats'].values())
    turns = sum(mine['turns'] for value in data.values() for mine in value['seats'].values())
    value = {
        'games': len(data),
        'turn_seconds': turn_seconds / turns if turns else None,
        'turns': turns,
        'seconds': average([value['seconds'] for value in data.values() if value['seconds'] >= 60], 0),
        'game_turns': average([value['turns'] for value in data.values()], 0),
    }
    _group_cache.update(key=key, value=value)
    return value


def player_insights(profile, history):
    """Analises do perfil. history: o que stats.player_history devolveu."""
    seats = _concluded(history['seats'])
    data = digests([seat.game for seat in seats], history['table'])
    seats = [seat for seat in seats if seat.game_id in data]
    if not seats:
        return {'games': 0}

    places, orders, exits = Counter(), {}, []
    played, games_with = Counter(), Counter()
    turn_seconds = turns = 0
    longest = None
    killers, victims = Counter(), Counter()
    expected, middle = 0, []
    won = 0
    for seat in seats:
        value = data[seat.game_id]
        mine = value['seats'][seat.seat_position]
        is_winner = value['winner'] == seat.seat_position
        won += is_winner
        expected += 1 / value['size']
        if mine['place']:
            places[mine['place']] += 1
            middle.append((value['size'] + 1) / 2)
        if mine['order'] is not None:
            entry = orders.setdefault(mine['order'], {'order': mine['order'], 'games': 0, 'won': 0})
            entry['games'] += 1
            entry['won'] += is_winner
        if mine['exit']:
            exits.append(mine['exit'])
        for name, times in mine['played'].items():
            played[name] += times
            games_with[name] += 1
        turn_seconds += mine['turn_seconds']
        turns += mine['turns']
        if mine['longest'] and (longest is None or mine['longest'][0] > longest['seconds']):
            longest = {'seconds': mine['longest'][0], 'turn': mine['longest'][1], 'game_id': seat.game_id}

        # Eliminacao com autor: so quando o registro diz que foi dano de comandante
        people = {other.seat_position: other.player for other in history['table'].get(seat.game_id, ())}
        if mine['exit'] and mine['exit']['by'] in people and mine['exit']['by'] != seat.seat_position:
            killers[people[mine['exit']['by']]] += 1
        for pos, other in value['seats'].items():
            if pos != seat.seat_position and other['exit'] and other['exit']['by'] == seat.seat_position and pos in people:
                victims[people[pos]] += 1

    games = len(seats)
    placed = sum(places.values())
    group = group_averages()
    mine_turn = turn_seconds / turns if turns else None
    order_rows = []
    for entry in sorted(orders.values(), key=lambda entry: entry['order']):
        order_rows.append({'label': f'{ordinal(entry["order"] + 1)} a jogar', 'games': entry['games'],
                           'won': entry['won']})
    top_order = max((row['games'] for row in order_rows), default=0)
    for row in order_rows:
        row['share'] = round(100 * row['games'] / top_order) if top_order else 0

    # Evolucao: aproveitamento acumulado, da partida mais antiga para a mais nova
    trend = []
    if games >= 5:
        running = 0
        for index, seat in enumerate(reversed(seats), start=1):
            running += data[seat.game_id]['winner'] == seat.seat_position
            trend.append([index, round(100 * running / index)])

    if longest:
        longest['text'] = clock(longest['seconds'])
    return {
        'games': games,
        'solid': games >= MIN_SAMPLE,
        'won': won,
        'expected': round(100 * expected / games),
        'rate': round(100 * won / games) if games >= MIN_SAMPLE else None,
        'place': decimal(average([place for place, count in places.items() for _ in range(count)])),
        'place_middle': decimal(average(middle)),
        'placed': placed,
        'places': _place_rows(places, max([data[seat.game_id]['size'] for seat in seats])) if placed else [],
        'exits': _exit_summary(exits),
        'orders': order_rows,
        'turn': clock(mine_turn),
        'turns': turns,
        'group_turn': clock(group['turn_seconds']) if group['games'] > games or group['turns'] > turns else None,
        'faster': (mine_turn < group['turn_seconds']) if mine_turn and group['turn_seconds'] else None,
        'longest': longest,
        'cards': _played_rows(played, games_with, 14),
        'killers': killers.most_common(4),
        'victims': victims.most_common(4),
        'trend': trend,
    }


def deck_insights(deck, history, card_names, lands=()):
    """Analises da pagina do deck. history: o que stats.deck_history devolveu.

    card_names: nomes das cartas da lista (com os comandantes), para separar o que e
    do deck do que so passou pelo campo dele. lands: nomes dos terrenos da lista, que
    ficam fora das cartas que mais entram em campo.
    """
    seats = _concluded(history['seats'])
    data = digests([seat.game for seat in seats], history['table'])
    seats = [seat for seat in seats if seat.game_id in data]
    if not seats:
        return {'games': 0}

    commander_names = {card.name for card in (deck.commander, deck.partner_commander) if card}
    places, sizes, exits = Counter(), {}, []
    played, games_with, seen = Counter(), Counter(), set()
    casts, cast_turns, never_cast = [], [], 0
    versus = {}
    for seat in seats:
        value = data[seat.game_id]
        mine = value['seats'][seat.seat_position]
        is_winner = value['winner'] == seat.seat_position
        if mine['place']:
            places[mine['place']] += 1
        entry = sizes.setdefault(value['size'], {'size': value['size'], 'games': 0, 'won': 0})
        entry['games'] += 1
        entry['won'] += is_winner
        if mine['exit']:
            exits.append(mine['exit'])
        for name, times in mine['played'].items():
            played[name] += times
            games_with[name] += 1
        seen.update(mine['seen'])
        casts.append(mine['casts'])
        if mine['cast_own_turn'] is None:
            never_cast += 1
        else:
            cast_turns.append(mine['cast_own_turn'])

        for other in history['table'].get(seat.game_id, ()):
            if other.id == seat.id:
                continue
            their = value['seats'].get(other.seat_position)
            against = versus.setdefault(other.deck.commander_id, {'places': [], 'kills': 0})
            if mine['place']:
                against['places'].append(mine['place'])
            if mine['exit'] and mine['exit']['by'] == other.seat_position and their:
                against['kills'] += 1

    games = len(seats)
    listed = {name for name in card_names if name.lower() not in BASIC_LANDS}
    appeared = {name for name in listed if name in seen or name in played}
    top_size = max((entry['games'] for entry in sizes.values()), default=0)
    size_rows = [dict(entry, share=round(100 * entry['games'] / top_size)) for _size, entry in sorted(sizes.items())]
    return {
        'games': games,
        'solid': games >= MIN_SAMPLE,
        'place': decimal(average([place for place, count in places.items() for _ in range(count)])),
        'placed': sum(places.values()),
        'places': _place_rows(places, max(value['size'] for value in data.values())) if places else [],
        'sizes': size_rows,
        'exits': _exit_summary(exits),
        'commander': {
            'names': sorted(commander_names),
            'casts': decimal(average(casts)),
            'cast_total': sum(casts),
            'turn': decimal(average(cast_turns)),
            'turn_list': sorted(cast_turns),
            'turn_games': len(cast_turns),
            'turn_solid': len(cast_turns) >= MIN_SAMPLE,
            'never': never_cast,
        },
        'cards': _played_rows(played, games_with, 10, allowed=listed - commander_names - set(lands)),
        'appeared': len(appeared),
        'listed': len(listed),
        'unseen': sorted(listed - appeared) if games >= MIN_SAMPLE else [],
        'versus': {commander_id: {'place': decimal(average(entry['places'])), 'placed': len(entry['places']),
                                  'place_text': _places_text(entry['places']),
                                  'kills': entry['kills']} for commander_id, entry in versus.items()},
    }


def group_overview():
    """Visao do grupo: ranking, comandantes, cores e recordes."""
    from .models import Game, GamePlayer
    from .stats import COLOR_NAMES

    counts = Counter()
    counted = Game.objects.counted()     # so partidas que contam (game/history.py)
    for status, has_winner in counted.values_list('status', 'winner_id'):
        counts['live' if status != 'finished' else ('done' if has_winner else 'none')] += 1
    games = list(counted.filter(status='finished', winner__isnull=False).order_by('-created_at'))
    table = {}
    for seat in GamePlayer.objects.counted().filter(game__in=games).select_related(
            'player', 'deck__commander').defer('counters', 'recent_action_ids', 'deck__raw_decklist',
                                               'deck__validation_errors', 'deck__commander__oracle_text'):
        table.setdefault(seat.game_id, []).append(seat)
    data = digests(games, table)
    games = [game for game in games if game.id in data]

    players, commanders, colors = {}, {}, Counter()
    records = {}

    def best(key, amount, **details):
        if amount is not None and (key not in records or amount > records[key]['amount']):
            records[key] = dict(details, amount=amount)

    for game in games:
        value = data[game.id]
        best('long', value['seconds'] if value['seconds'] >= 60 else None, game=game)
        best('turns', value['turns'], game=game)
        for swing in value['swings']:
            if swing['after'] < swing['before']:
                seat = next((s for s in table[game.id] if s.seat_position == swing['pos']), None)
                best('drop', swing['before'] - swing['after'], game=game, seat=seat, swing=swing)
        for seat in table.get(game.id, ()):
            mine = value['seats'][seat.seat_position]
            is_winner = value['winner'] == seat.seat_position
            person = players.setdefault(seat.player_id, {
                'player': seat.player, 'games': 0, 'won': 0, 'places': [], 'turn_seconds': 0, 'turns': 0})
            person['games'] += 1
            person['won'] += is_winner
            if mine['place']:
                person['places'].append(mine['place'])
            person['turn_seconds'] += mine['turn_seconds']
            person['turns'] += mine['turns']

            commander = seat.deck.commander
            entry = commanders.setdefault(commander.id, {'commander': commander, 'games': 0, 'won': 0, 'players': set()})
            entry['games'] += 1
            entry['won'] += is_winner
            entry['players'].add(seat.player.nickname)
            for letter in ([c for c in 'WUBRG' if c in (seat.deck.color_identity or '').upper()] or ['C']):
                colors[letter] += 1

            best('life', mine['life_max'] if mine['life_max'] > 40 else None, game=game, seat=seat)
            best('turn', mine['longest'][0] if mine['longest'] else None, game=game, seat=seat,
                 turn=mine['longest'][1] if mine['longest'] else None)
            best('tokens', mine['tokens'] or None, game=game, seat=seat)
            best('field', mine['onto_field'] or None, game=game, seat=seat)

    ranking = []
    for person in players.values():
        if not person['player'].listed:
            continue
        person['record'] = record(person['won'], person['games'])
        person['place'] = decimal(average(person['places']))
        person['placed'] = len(person['places'])
        person['place_text'] = ' e '.join(ordinal(place) for place in sorted(person['places']))
        person['turn'] = clock(person['turn_seconds'] / person['turns']) if person['turns'] else None
        ranking.append(person)
    ranking.sort(key=lambda person: standing_key(person['won'], person['games'], person['player'].nickname))

    commander_rows = sorted(commanders.values(), key=lambda entry: (-entry['games'], -entry['won'], entry['commander'].name))
    top_commander = commander_rows[0]['games'] if commander_rows else 0
    for entry in commander_rows:
        entry['share'] = round(100 * entry['games'] / top_commander)
        entry['players'] = sorted(entry['players'])
    seat_total = sum(len(table.get(game.id, ())) for game in games)
    color_rows = [{'letter': letter, 'name': COLOR_NAMES[letter], 'decks': amount,
                   'share': round(100 * amount / seat_total)} for letter, amount in colors.most_common()]

    durations = [data[game.id]['seconds'] for game in games if data[game.id]['seconds'] >= 60]
    return {
        'counts': {'done': len(games), 'none': counts['none'], 'live': counts['live']},
        'games': games,
        'solid': len(games) >= MIN_SAMPLE,
        'time_total': format_duration(sum(durations)) if durations else None,
        'time_average': format_duration(sum(durations) / len(durations)) if durations else None,
        'turn_average': round(sum(data[game.id]['turns'] for game in games) / len(games)) if games else None,
        'ranking': ranking,
        'commanders': commander_rows[:8],
        'commander_total': len(commander_rows),
        'colors': color_rows,
        'records': records,
    }
