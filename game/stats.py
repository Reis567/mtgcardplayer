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


ACTION_COLUMNS = ('player_id', 'action_type', 'data', 'display_text', 'timestamp', 'turn_number')


def action_rows(game):
    """O registro inteiro da partida, em ordem, nas colunas que as analises leem."""
    return list(GameAction.objects.filter(game=game).order_by('timestamp').values_list(
        *ACTION_COLUMNS).iterator(chunk_size=2000))


def bot_noise(seats):
    """PAGINAS: quais linhas do registro sao a parte mecanica de uma jogada de bot.

    O bot joga pelas acoes de mesa e cada uma escreve a sua linha ("virou", "moveu X de hand
    para battlefield", "Fase: ..."), alem da linha clara da jogada ("jogou o terreno X"), que
    vem marcada com data['bot']. A mesa ja esconde as mecanicas (engine.bot.actions.recent_actions);
    aqui a mesma marca vale para o registro do resumo. Devolve uma funcao
    (player_id, action_type, data) -> bool, ou None quando a partida nao tem bot.
    Nada e apagado: os numeros da partida e o replay continuam lendo todas as linhas.
    """
    bots = {seat.id for seat in seats if seat.player.is_bot}
    if not bots:
        return None
    from engine.bot.actions import MECHANICAL

    def hidden(player_id, action_type, data):
        if player_id not in bots or data.get('bot'):
            return False
        return action_type in MECHANICAL or (action_type == 'cast_spell' and bool(data.get('autopay')))
    return hidden


def build_summary(game, seats, rows=None):
    """Tudo o que a pagina da partida mostra alem dos dados do proprio GamePlayer.

    seats: GamePlayers da partida (com player e deck carregados), em ordem de assento.
    rows: o registro ja lido (action_rows); sem isso, le o registro inteiro uma vez.
    """
    by_id = {seat.id: seat for seat in seats}
    by_name = {seat.player.nickname: seat for seat in seats}
    numbers = {seat.id: {
        'actions': 0, 'draws': 0, 'onto_field': 0, 'commander_casts': 0, 'to_graveyard': 0, 'to_exile': 0,
        'discards': 0, 'tokens': 0, 'dice': 0, 'life_lost': 0, 'life_gained': 0, 'turns': 0, 'turn_seconds': 0,
    } for seat in seats}

    # [assento de quem fez ou None, grupo, turno, horario em ms, texto, assento de quem sofreu ou None]
    log = []
    life = {seat.id: game.starting_life for seat in seats}
    life_events = []         # (turno, id do GamePlayer, vida)
    out = {}                 # id do GamePlayer -> {'at': indice, 'cause': ..., 'commander': ...}
    turn_starts = {}         # turno -> (horario, id de quem joga ou None)
    first_seat = None
    closing = None
    last_play = None
    index = 0

    if rows is None:
        rows = action_rows(game)
    noise = bot_noise(seats)     # PAGINAS: partida com bot mostra uma linha por jogada dele
    for player_id, action_type, data, text, timestamp, turn in rows:
        index += 1
        seat = by_id.get(player_id)
        data = data if isinstance(data, dict) else {}
        entry = [seat.seat_position if seat else None, _GROUP_OF.get(action_type, 'other'), turn,
                 int(timestamp.timestamp() * 1000), text, None]
        listed = not (noise and noise(player_id, action_type, data))
        if listed:
            log.append(entry)    # a linha mecanica do bot conta nos numeros abaixo, mas nao e listada
        if action_type in ('life_change', 'counter_change') and data.get('target') in by_name:
            entry[5] = by_name[data['target']].seat_position  # "Fulano: 40 -> 37" fala do alvo

        if _is_close(action_type, text):
            entry[1] = _GROUP_OF['game_end']
            closing = {'by': data.get('by') or (seat.player.nickname if seat else ''), 'at': timestamp}
            continue
        last_play = timestamp

        if seat:
            mine = numbers[seat.id]
            mine['actions'] += listed    # "jogadas registradas" acompanha o registro que a pagina lista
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

        # BOT: derrota pela regra anotada na partida contra a maquina (21 de dano de um comandante, veneno,
        # biblioteca vazia): o jogador saiu eliminado, com o motivo, e nao por ter concedido
        if data.get('rule_loss') and data.get('loser') is not None:
            fallen = next((s for s in seats if s.seat_position == data.get('loser')), None)
            if fallen is not None:
                out[fallen.id] = {'at': index, 'cause': str(data['rule_loss']), 'commander': data.get('commander')}

        if action_type == 'turn_change':
            active = next((s for name, s in by_name.items() if (text or '').endswith(f' - {name}')), None)
            turn_starts[turn] = (timestamp, active.id if active else None)
            # "Turno 5 - Fulano" e da mesa e fala de quem vai jogar, nao de quem passou a vez
            entry[0], entry[5] = None, active.seat_position if active else None
        elif action_type in ('starting_player', 'game_start') and turn <= 1:   # MESA-LIMITADA: o draft ja nasce com quem comeca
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
    series = {seat.id: [[1, game.starting_life]] for seat in seats}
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
        'commander_owners': {key: obj.owner_id for key, obj in commanders.items()},
        'casts': casts,
        'life_events': len(life_events),
        'life_series': series,
        'last_turn': last_turn,
        'turn_average': (turn_total / turn_count) if turn_count else None,
        'turns_measured': turn_count,
    }


# --------------------------------------------------------------------------------------
# Historico de um jogador
# --------------------------------------------------------------------------------------

COLOR_NAMES = {'W': 'Branco', 'U': 'Azul', 'B': 'Preto', 'R': 'Vermelho', 'G': 'Verde', 'C': 'Incolor'}


def _rate(won, decided):
    return round(100 * won / decided) if decided else None


def _tally():
    return {'games': 0, 'won': 0, 'lost': 0, 'none': 0, 'live': 0}


def _count(tally, result):
    tally['games'] += 1
    tally[result] += 1


MIN_SAMPLE = 3     # com menos partidas decididas que isso, porcentagem engana: vira "1 de 1"


def _finish(tally):
    tally['decided'] = tally['won'] + tally['lost']
    tally['rate'] = _rate(tally['won'], tally['decided'])
    tally['solid'] = tally['decided'] >= MIN_SAMPLE
    if tally['solid']:
        tally['rate_text'] = f"{tally['rate']}%"
    else:
        tally['rate_text'] = f"{tally['won']} de {tally['decided']}" if tally['decided'] else None
    return tally


# Campos que estas paginas nao leem e custam caro para montar em centenas de linhas
_HEAVY = ('counters', 'recent_action_ids')


def player_history(profile):
    """Tudo o que o perfil mostra sobre as partidas de um jogador, em tres consultas.

    Vitoria e derrota so existem em partida que terminou com vencedor. Partida encerrada
    a mao fica como "sem resultado" e partida aberta como "em andamento"; nenhuma das
    duas entra no aproveitamento.
    """
    from django.db.models import Q
    from .history import TEST_KIND, counted_q
    from .models import GamePlayer

    mine = GamePlayer.objects.filter(player=profile).select_related(
        'game__winner__player', 'game__lobby', 'deck__commander', 'deck__partner_commander',
    ).defer(*_HEAVY, 'game__table_state', 'game__winner__counters', 'game__winner__recent_action_ids',
            'deck__raw_decklist', 'deck__validation_errors').order_by('-game__created_at')
    # So partidas que contam (game/history.py): teste e contra a maquina ficam fora de tudo aqui.
    # Na mesma consulta vem o pouco que o perfil mostra das outras: as que estao em andamento
    # (com etiqueta, para voltar ou encerrar) e as de teste ja encerradas, que so servem para o
    # dono do perfil saber se ha partida tirada do historico esperando a faxina.
    every = list(mine.filter(counted_q('game__') | ~Q(game__status='finished') | Q(game__kind=TEST_KIND)))
    seats = [seat for seat in every if seat.game.counts_for_history]
    side_live = [seat for seat in every if not seat.game.counts_for_history and seat.game.status != 'finished']
    table = {}
    for other in GamePlayer.objects.counted().filter(game__players__player=profile).select_related(
            'player').defer(*_HEAVY):
        table.setdefault(other.game_id, []).append(other)
    ends = last_plays([seat.game for seat in seats])

    # As em andamento que nao contam nao entram em numero nenhum: so na lista "em andamento"
    if side_live:
        side_table = {}
        for other in GamePlayer.objects.filter(game_id__in=[seat.game_id for seat in side_live]).select_related(
                'player').defer(*_HEAVY):
            side_table.setdefault(other.game_id, []).append(other)
        for seat in side_live:
            everyone = side_table.get(seat.game_id, [seat])
            seat.result = RESULT_LIVE
            seat.others = [other.player for other in everyone if other.player_id != profile.id]
            seat.table_size = len(everyone)
            seat.when = seat.game.created_at

    totals = _tally()
    decks, colors, rivals, sizes = {}, {}, {}, {}
    seconds_total, timed = 0, []
    for seat in seats:
        game = seat.game
        result = seat_result(game, seat)
        everyone = table.get(game.id, [seat])
        seat.result = result
        seat.others = [other.player for other in everyone if other.player_id != profile.id]
        seat.table_size = len(everyone)
        seat.seconds = play_seconds(game, ends.get(game.id))
        seat.duration = format_duration(seat.seconds) if seat.seconds >= 60 else None
        seat.when = game.created_at
        _count(totals, result)

        seconds_total += seat.seconds
        if game.status == 'finished' and seat.seconds >= 60:
            timed.append(seat.seconds)

        entry = decks.setdefault(seat.deck_id, dict(_tally(), deck=seat.deck, last=game.created_at))
        _count(entry, result)
        for letter in ([c for c in 'WUBRG' if c in (seat.deck.color_identity or '').upper()] or ['C']):
            _count(colors.setdefault(letter, dict(_tally(), letter=letter, name=COLOR_NAMES[letter])), result)
        _count(sizes.setdefault(seat.table_size, dict(_tally(), size=seat.table_size)), result)
        for other in everyone:
            if other.player_id == profile.id:
                continue
            rival = rivals.setdefault(other.player_id, dict(_tally(), player=other.player, their_wins=0))
            _count(rival, result)
            if game.status == 'finished' and (other.has_won or game.winner_id == other.id):
                rival['their_wins'] += 1

    _finish(totals)

    # Sequencias so olham partidas com vencedor, da mais nova para a mais antiga
    decided = [seat.result for seat in seats if seat.result in (RESULT_WON, RESULT_LOST)]
    streak_kind, streak = (decided[0], 0) if decided else (None, 0)
    for result in decided:
        if result != streak_kind:
            break
        streak += 1
    best, run = 0, 0
    for result in decided:
        run = run + 1 if result == RESULT_WON else 0
        best = max(best, run)

    deck_rows = sorted((_finish(entry) for entry in decks.values()),
                       key=lambda entry: (-entry['games'], -entry['won'], entry['deck'].name.lower()))
    color_rows = sorted((_finish(entry) for entry in colors.values()),
                        key=lambda entry: (-entry['games'], 'WUBRGC'.index(entry['letter'])))
    for entry in color_rows:
        entry['share'] = round(100 * entry['games'] / totals['games']) if totals['games'] else 0
    rival_rows = sorted((_finish(entry) for entry in rivals.values() if entry['player'].listed),
                        key=lambda entry: (-entry['games'], entry['player'].nickname.lower()))
    size_rows = [_finish(sizes[size]) for size in sorted(sizes)]

    return {
        'seats': seats,
        'live': sorted([seat for seat in seats if seat.result == RESULT_LIVE] + side_live,
                       key=lambda seat: seat.game.created_at, reverse=True),
        'off_record': len(every) - len(seats) - len(side_live),   # de teste ja encerradas (nao listadas)
        'totals': totals,
        'streak': streak,
        'streak_kind': streak_kind,
        'best_streak': best,
        'form': [seat.result for seat in seats if seat.result != RESULT_LIVE][:10],
        'time_total': format_duration(seconds_total) if seconds_total >= 60 else None,
        'time_average': format_duration(sum(timed) / len(timed)) if timed else None,
        'timed': len(timed),
        'first_game': seats[-1].game.created_at if seats else None,
        'decks': deck_rows,
        'colors': color_rows,
        'rivals': rival_rows,
        'sizes': size_rows,
        'table': table,
    }


# --------------------------------------------------------------------------------------
# Historico de um deck
# --------------------------------------------------------------------------------------

def deck_history(deck):
    """Partidas em que o deck foi usado, por quem, e contra quais comandantes.

    A mesa compartilha os decks: quem pilota nem sempre e o dono, e o mesmo deck pode
    estar em dois assentos da mesma partida (cada assento conta como uma partida dele).
    """
    from .models import GamePlayer

    # So partidas que contam (game/history.py)
    seats = list(GamePlayer.objects.counted().filter(deck=deck).select_related(
        'game__winner__player', 'game__lobby', 'player',
    ).defer(*_HEAVY, 'game__table_state', 'game__winner__counters', 'game__winner__recent_action_ids',
            ).order_by('-game__created_at'))
    table = {}
    for other in GamePlayer.objects.counted().filter(game__players__deck=deck).select_related(
            'player', 'deck__commander',
    ).defer(*_HEAVY, 'deck__raw_decklist', 'deck__validation_errors',
            'deck__commander__oracle_text', 'deck__commander__back_face_oracle_text').distinct():
        table.setdefault(other.game_id, []).append(other)
    ends = last_plays([seat.game for seat in seats])

    totals = _tally()
    pilots, versus = {}, {}
    timed, turns = [], []
    for seat in seats:
        game = seat.game
        result = seat_result(game, seat)
        everyone = table.get(game.id, [seat])
        seat.result = result
        seat.rivals = [other for other in everyone if other.id != seat.id]
        seat.table_size = len(everyone)
        seat.seconds = play_seconds(game, ends.get(game.id))
        seat.duration = format_duration(seat.seconds) if seat.seconds >= 60 else None
        seat.when = game.created_at
        _count(totals, result)
        _count(pilots.setdefault(seat.player_id, dict(_tally(), player=seat.player)), result)
        if game.status == 'finished':
            turns.append(game.turn_number)
            if seat.seconds >= 60:
                timed.append(seat.seconds)

        for other in seat.rivals:
            commander = other.deck.commander
            if commander is None:
                continue
            entry = versus.setdefault(commander.id, dict(_tally(), commander=commander, their_wins=0))
            _count(entry, result)
            if game.status == 'finished' and (other.has_won or game.winner_id == other.id):
                entry['their_wins'] += 1

    _finish(totals)
    return {
        'seats': seats,
        'totals': totals,
        'pilots': sorted((_finish(entry) for entry in pilots.values()),
                         key=lambda entry: (-entry['games'], entry['player'].nickname.lower())),
        'versus': sorted((_finish(entry) for entry in versus.values()),
                         key=lambda entry: (-entry['games'], entry['commander'].name.lower())),
        'form': [seat.result for seat in seats if seat.result != RESULT_LIVE][:10],
        'time_average': format_duration(sum(timed) / len(timed)) if timed else None,
        'timed': len(timed),
        'turn_average': round(sum(turns) / len(turns)) if turns else None,
        'turn_games': len(turns),
        'last_played': seats[0].game.created_at if seats else None,
        'table': table,
    }
