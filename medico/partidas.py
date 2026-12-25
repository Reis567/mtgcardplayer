"""MEDICO: o que as partidas de verdade contam sobre um deck.

O que o registro da mesa (GameAction) e o estado final das cartas (GameObject) permitem afirmar:

- a carta comprada pelo botao, pelo atalho ou pela compra automatica leva o nome no registro
  (a mesa so esconde o nome na tela). A que vai da biblioteca para a mao depois de uma busca
  ("ver o topo", tutor) fica como "uma carta", sem nome;
- a mao inicial nao e anotada. Carta que sai da mao, ou termina nela, sem ter entrado pelo
  registro, estava na mao inicial (ou na do mulligan); se houve entrada sem nome, pode ter
  vindo dela, e vale a data da ultima entrada sem nome: "ha pelo menos N turnos";
- da mao para o cemiterio pode ser magica usada ou descarte. Instantanea e feitico contam como
  usados; permanente, como descarte;
- jogada desfeita nao conta (o plano do desfazer e o do replay). Se um "desfez" nao acha a
  jogada dele, os tempos daquela partida nao sao usados, so onde cada carta terminou;
- turno so vale onde a mesa passou os turnos: partida com menos de MIN_TURNS turnos do dono do
  assento fica de fora (ha partidas antigas inteiras jogadas no turno 1).

O nome de carta que ficou na mao so e mostrado a quem pilotou aquele assento, como no replay.
Partida em andamento, de teste ou contra a maquina nunca entra.
"""
from collections import Counter

from game import replay_steps
from game.models import GameAction, GameObject, GamePlayer

from . import contas

MIN_TURNS = 4           # turnos do assento para a partida servir de amostra
STUCK_TURNS = 3         # turnos parada na mao, ate o fim, para dizer "ficou presa"
MAX_GAMES = 20          # as partidas mais recentes que a pagina le
FEW_GAMES = 5           # abaixo disso e indicio, nao conclusao
SCREW_TURN = 4          # turno em que se olha se travou de terreno
SCREW_LANDS = 2
DRY_TURNS = 3           # turnos seguidos sem terreno novo
DRY_LANDS = 3           # so conta como travada com ate esse tanto de terrenos

COLUMNS = ('player_id', 'action_type', 'data', 'display_text', 'timestamp')
_seat_cache = {}
CACHE_KEPT = 400


def front(name):
    return (name or '').split(' // ')[0].strip()


def is_land_type(type_line):
    return 'land' in (type_line or '').split(' // ')[0].lower()


def is_spell_type(type_line):
    lowered = (type_line or '').split(' // ')[0].lower()
    return 'instant' in lowered or 'sorcery' in lowered


def undone_rows(rows):
    """(indices das jogadas desfeitas, ha desfazer que nao achou a jogada dele)."""
    items = [{'type': kind, 'data': data if isinstance(data, dict) else {}, 'text': text or '', 'by': who,
              'entry': [None, '', int(at.timestamp() * 1000)]} for who, kind, data, text, at in rows]
    plan = replay_steps.undo_plan(items)
    gone, loose = set(), False
    for index, item in enumerate(items):
        if item['type'] != 'manual' or not item['data'].get('undo'):
            continue
        if index in plan:
            gone.update(range(plan[index], index))
        else:
            loose = True
    return gone, loose


def read_seat(rows, seat, seats, objects):
    """O que aconteceu com as cartas de um assento.

    rows: o registro inteiro, em ordem, nas colunas de COLUMNS. seat e seats: {'id', 'pos', 'name'}.
    objects: [{'name', 'type', 'zone', 'commander'}] das cartas (sem fichas) do dono do assento, no fim.
    """
    types = {item['name']: item['type'] for item in objects}
    leaders = {item['name'] for item in objects if item['commander']}
    gone, loose = undone_rows(rows)
    names = {item['name']: item for item in seats}
    order = sorted(item['pos'] for item in seats)

    turn = 0                    # turnos do dono do assento ja comecados
    start_pos = None
    first_change = None
    for index, (_who, kind, data, text, _at) in enumerate(rows):
        if index in gone:
            continue
        if kind == 'starting_player' and first_change is None and isinstance(data, dict) and data.get('seat') in order:
            start_pos = data['seat']
        elif kind == 'turn_change' and first_change is None:
            active = next((other for name, other in names.items() if (text or '').endswith(f' - {name}')), None)
            first_change = active['pos'] if active else -1
    if start_pos is None and first_change in order:
        # O primeiro turno nao vai para o registro: e de quem senta antes do segundo a jogar
        start_pos = order[order.index(first_change) - 1]
    if start_pos == seat['pos']:
        turn = 1

    hand = {}                   # carta -> turno em que entrou na mao
    nameless = None             # turno da ultima entrada sem nome
    base = 0                    # turno da mao inicial (ou da ultima mao embaralhada)
    seen, table, used, dropped = set(), set(), set(), set()
    waits = {}                  # carta -> turnos na mao antes de sair (a maior espera)
    lands, land_line = 0, {}
    casts, first_cast = 0, None

    def entered(name):
        """Turno em que a carta entrou na mao; (turno, exato)."""
        if name in hand:
            return hand[name], True
        return (nameless, False) if nameless is not None else (base, True)

    def leave(name, target):
        seen.add(name)
        when, _exact = entered(name)
        hand.pop(name, None)
        waits[name] = max(waits.get(name, 0), turn - when)
        if target in ('battlefield', 'stack') or (target in ('graveyard', 'exile') and is_spell_type(types.get(name))):
            used.add(name)
        elif target != 'library':
            dropped.add(name)

    for index, (who, kind, data, text, _at) in enumerate(rows):
        if index in gone:
            continue
        if kind == 'turn_change':
            if (text or '').endswith(f" - {seat['name']}"):
                turn += 1
            land_line[turn] = lands
            continue
        if who != seat['id'] or not isinstance(data, dict):
            continue
        if kind == 'draw':
            name = data.get('card')
            if name in types:
                hand[name] = turn
                seen.add(name)
        elif kind == 'discard':
            for name in data.get('cards') or []:
                if name in types:
                    leave(name, 'discard')
        elif kind == 'shuffle_into' and ('mulligan' in data or data.get('zone') == 'hand'):
            hand.clear()
            nameless, base = None, turn
        elif kind == 'zone_change' and not data.get('is_token'):
            source, target = data.get('from'), data.get('to')
            cards = data['cards'] if isinstance(data.get('cards'), list) else [data.get('card')]
            for name in cards:
                if name not in types:
                    if source == 'library' and target == 'hand':
                        nameless = turn
                    continue
                if source == 'hand' and target != 'hand':
                    leave(name, target)
                elif target == 'hand' and source != 'hand':
                    hand[name] = turn
                    seen.add(name)
                if target == 'battlefield' and source != 'battlefield':
                    table.add(name)
                    if name in leaders and source == 'command':
                        casts += 1
                        if first_cast is None:
                            first_cast = max(turn, 1)
                is_land = data.get('row') == 'lands' if target == 'battlefield' and data.get('row') else False
                if is_land or is_land_type(types[name]):
                    if target == 'battlefield' and source != 'battlefield':
                        lands += 1
                    elif source == 'battlefield' and target != 'battlefield' and is_land_type(types[name]):
                        lands = max(lands - 1, 0)
        land_line[turn] = lands

    # ----- onde cada carta terminou: isto vem do estado da mesa, nao do registro
    held = {}
    cards = {}
    for item in objects:
        name, zone = item['name'], item['zone']
        entry = cards.setdefault(name, {'copies': 0, 'zones': Counter()})
        entry['copies'] += 1
        entry['zones'][zone] += 1
    for name, entry in cards.items():
        zones = entry['zones']
        if zones['hand']:
            seen.add(name)
            when, exact = entered(name)
            held[name] = None if loose else (max(turn - when, 0), exact)
        if zones['battlefield']:
            table.add(name)
        entry.update(
            land=is_land_type(types[name]), leader=name in leaders,
            seen=name in seen or name in used, table=name in table or name in used,
            used=name in used, dropped=name in dropped, final_hand=bool(zones['hand']),
            held=held.get(name), wait=None if loose else waits.get(name),
        )
    return {
        'turns': turn, 'loose': loose, 'cards': cards, 'lands': land_line, 'casts': casts, 'first_cast': first_cast,
        'mulligan': base > 0 or any(kind == 'shuffle_into' and who == seat['id'] and isinstance(data, dict)
                                    and 'mulligan' in data for who, kind, data, _t, _a in rows),
        'draws': sum(1 for index, row in enumerate(rows) if row[1] == 'draw' and row[0] == seat['id'] and index not in gone),
    }


def land_trouble(exam):
    """Travou de terreno: {'turn', 'lands', 'dry'} ou None; 'unknown' se a mesa nao anotou terreno nenhum."""
    line, turns = exam['lands'], exam['turns']
    values = {}
    last = 0
    for number in range(1, turns + 1):
        last = line.get(number, last)
        values[number] = last
    if not values or not max(values.values()):
        return 'unknown'
    if values.get(SCREW_TURN, 99) <= SCREW_LANDS:
        return {'turn': SCREW_TURN, 'lands': values[SCREW_TURN], 'dry': 0}
    for number in range(DRY_TURNS + 1, turns + 1):
        if values[number] <= DRY_LANDS and values[number] == values[number - DRY_TURNS]:
            return {'turn': number, 'lands': values[number], 'dry': DRY_TURNS}
    return None


def _stamp(game):
    return (game.status, game.finished_at, game.turn_number)


def seat_exams(deck):
    """[(GamePlayer, exame)] das partidas encerradas que contam, da mais nova para a mais antiga."""
    # So partida que conta (game/history.py) e encerrada: a mao de quem esta jogando agora nunca e lida
    seats = list(GamePlayer.objects.counted().filter(deck=deck, game__status='finished').select_related(
        'game', 'player').defer('game__table_state', 'counters', 'recent_action_ids').order_by(
        '-game__created_at')[:MAX_GAMES])
    missing = [seat for seat in seats if _seat_cache.get(seat.id, (None,))[0] != _stamp(seat.game)]
    if missing:
        ids = {seat.game_id for seat in missing}
        tables, rows, objects = {}, {}, {}
        for pk, game_id, position, nickname in GamePlayer.objects.filter(game_id__in=ids).values_list(
                'id', 'game_id', 'seat_position', 'player__nickname'):
            tables.setdefault(game_id, []).append({'id': pk, 'pos': position, 'name': nickname})
        for game_id, *row in GameAction.objects.filter(game_id__in=ids).order_by('timestamp').values_list(
                'game_id', *COLUMNS).iterator(chunk_size=5000):
            rows.setdefault(game_id, []).append(row)
        for owner, name, type_line, zone, leader in GameObject.objects.filter(
                owner_id__in=[seat.id for seat in missing], is_token=False, card__isnull=False).values_list(
                'owner_id', 'card__name', 'card__type_line', 'zone', 'is_commander'):
            objects.setdefault(owner, []).append({'name': name, 'type': type_line, 'zone': zone, 'commander': leader})
        if len(_seat_cache) > CACHE_KEPT:
            _seat_cache.clear()
        for seat in missing:
            table = tables.get(seat.game_id, [])
            mine = next(item for item in table if item['id'] == seat.id)
            _seat_cache[seat.id] = (_stamp(seat.game), read_seat(
                rows.get(seat.game_id, []), mine, table, objects.get(seat.id, [])))
    return [(seat, _seat_cache[seat.id][1]) for seat in seats]


def average(values):
    values = list(values)
    return sum(values) / len(values) if values else None


def diagnose(deck, viewer, names):
    """O diagnostico das partidas do deck, do jeito que `viewer` pode ver.

    names: {nome da carta: tipo} da lista principal de hoje; so elas aparecem no resultado.
    """
    every = seat_exams(deck)
    good = [(seat, exam) for seat, exam in every if exam['turns'] >= MIN_TURNS]
    mine = [(seat, exam) for seat, exam in good if seat.player_id == viewer.id]
    result = {
        'total': len(every), 'games': len(good), 'short': len(every) - len(good),
        'mine': len(mine), 'others': len(good) - len(mine), 'few': len(good) < FEW_GAMES,
        'capped': len(every) == MAX_GAMES, 'min_turns': MIN_TURNS, 'stuck_turns': STUCK_TURNS,
        'stuck': [], 'idle': [], 'unseen': 0, 'evidence': {}, 'commander': None, 'lands': None, 'wins': None,
    }
    if not good:
        return result

    # ----- cartas da lista de hoje, uma a uma
    unseen = 0
    for name, type_line in names.items():
        if is_land_type(type_line):
            continue
        rows = [exam['cards'][name] for _seat, exam in good if name in exam['cards']]
        own = [exam['cards'][name] for _seat, exam in mine if name in exam['cards']]
        if not rows:
            continue
        table = sum(row['table'] for row in rows)
        seen = sum(row['seen'] for row in own)
        parked = [row['held'] for row in own if row['final_hand'] and row['held'] and row['held'][0] >= STUCK_TURNS]
        waits = [row['wait'] for row in own if row['wait'] is not None and row['used']]
        fact = {'name': name, 'games': len(rows), 'table': table, 'own': len(own), 'seen': seen,
                'stuck': len(parked), 'held': max((turns for turns, _exact in parked), default=0),
                'exact': all(exact for _turns, exact in parked),
                'wait': average(waits), 'dropped': sum(row['dropped'] for row in own),
                'reply': is_spell_type(type_line)}
        result['evidence'][name] = fact
        if parked:
            result['stuck'].append(fact)
        if len(rows) >= 2 and not table:
            fact['never_drawn'] = bool(own) and len(own) == len(rows) and not seen
            result['idle'].append(fact)
        if len(rows) == 1 and not table:
            unseen += 1
    result['stuck'].sort(key=lambda fact: (-fact['stuck'], -fact['held'], fact['name']))
    result['idle'].sort(key=lambda fact: (-fact['seen'], -fact['games'], fact['name']))
    result['unseen'] = unseen

    result['wins'] = victories(good, names)

    # ----- comandante: turno do dono do assento em que desceu pela primeira vez
    casts = [exam['first_cast'] for _seat, exam in good if exam['first_cast']]
    result['commander'] = {'cast': len(casts), 'games': len(good), 'average': average(casts),
                           'turns': sorted(casts), 'missed': len(good) - len(casts),
                           'recasts': average(exam['casts'] for _seat, exam in good if exam['casts'])}

    # ----- terrenos na mesa por turno
    judged, stalled, by_turn = 0, [], {}
    for seat, exam in good:
        trouble = land_trouble(exam)
        if trouble == 'unknown':
            continue
        judged += 1
        if trouble:
            stalled.append(dict(trouble, seat=seat))
        last = 0
        for number in range(1, min(exam['turns'], 8) + 1):
            last = exam['lands'].get(number, last)
            by_turn.setdefault(number, []).append(last)
    if judged:
        result['lands'] = {
            'games': judged, 'stalled': len(stalled), 'cases': stalled,
            'by_turn': [{'turn': number, 'average': average(values), 'games': len(values)}
                        for number, values in sorted(by_turn.items())]}
    return result


def victories(good, names):
    """Vitorias do deck, com a faixa de erro, e as cartas que passaram pela mesa nelas. None sem partida decidida."""
    ids = [seat.game_id for seat, _exam in good]
    table, decided = {}, set()
    for game_id, won in GamePlayer.objects.filter(game_id__in=ids).values_list('game_id', 'has_won'):
        table[game_id] = table.get(game_id, 0) + 1
        if won:
            decided.add(game_id)
    rows = [(seat, exam) for seat, exam in good if seat.game_id in decided]
    if not rows:
        return None
    won = sum(seat.has_won for seat, _exam in rows)
    low, high = contas.wilson(won, len(rows))
    fair = sum(1 / table[seat.game_id] for seat, _exam in rows) / len(rows)
    cards = []
    for name, type_line in names.items():
        if is_land_type(type_line):
            continue
        # [vitorias, derrotas] com a carta na mesa e sem ela, nas partidas em que ela estava no deck
        used, missed = [0, 0], [0, 0]
        for seat, exam in rows:
            if name in exam['cards']:
                (used if exam['cards'][name]['table'] else missed)[0 if seat.has_won else 1] += 1
        if used[0]:
            cards.append({'name': name, 'wins': used[0], 'games': sum(used), 'missed_wins': missed[0], 'missed': sum(missed),
                          'luck': contas.fisher(used[0], used[1], missed[0], missed[1])})
    cards.sort(key=lambda row: (-row['wins'], row['games'], row['name']))
    # Com muitas cartas testadas ao mesmo tempo, alguma sempre parece boa por sorte: o corte e dividido por elas
    for row in cards:
        row['sure'] = row['luck'] < 0.05 / len(cards) and row['wins'] * max(row['missed'], 1) > row['missed_wins'] * row['games']
    return {'won': won, 'games': len(rows), 'low': round(100 * low), 'high': round(100 * high), 'fair': round(100 * fair),
            'verdict': 'acima' if low > fair else 'abaixo' if high < fair else '', 'cards': cards[:6], 'sure': [row for row in cards if row['sure']]}
