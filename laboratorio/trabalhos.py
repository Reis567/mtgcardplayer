"""LABORATORIO: quem executa cada tipo de trabalho. O trabalhador importa este arquivo sozinho."""
from . import jobs


@jobs.handler('limited_match', seconds=240)
def limited_match(job, lab):
    """Confronto do torneio entre dois bots: um jogo por parte, ate alguem ter as vitorias.

    payload   {'best_of': 1|3, 'first': 0|1, 'decks': [uuid, uuid], 'levels': [nivel, nivel], 'seed': int, ...}
    result    {'games': [{'winner': 0|1|None, 'turns': n, 'first': 0|1, 'ended': texto}]}
    """
    from decks.models import Deck
    data = job.payload
    best_of = 3 if int(data.get('best_of') or 1) >= 3 else 1
    games = list(job.state.get('games') or [])
    first = int(data.get('first') or 0) % 2
    for game in games:                       # quem perdeu comeca; jogo sem vencedor nao troca
        first = first if game['winner'] is None else 1 - game['winner']
    found = {str(deck.pk): deck for deck in Deck.objects.filter(pk__in=data['decks'])}
    decks = [found.get(str(pk)) for pk in data['decks']]
    if len(decks) != 2 or None in decks:
        raise ValueError('o deck de um dos lados não existe mais')
    number = len(games) + 1
    seed = int(data['seed']) + number if str(data.get('seed') or '').isdecimal() else '%s-%d' % (job.pk, number)
    with lab.sandbox(decks=decks):
        from engine.bot import sim
        try:
            played = sim.play_limited(data['levels'], [Deck.objects.get(pk=deck.pk) for deck in decks], first=first, game_number=number,
                                      best_of=best_of, seed=seed, check=False, on_step=lab.beat)
        except jobs.TimeLimit:
            played = {'winner': None, 'turns': 0, 'ended': 'tempo', 'error': ''}
    if played['error']:
        raise RuntimeError(played['error'])
    games.append({'winner': played['winner'], 'turns': played['turns'], 'first': first, 'ended': played['ended']})
    needed = best_of // 2 + 1
    best = max(sum(1 for game in games if game['winner'] == seat) for seat in (0, 1))
    if best >= needed or len(games) >= best_of + 2:
        return {'games': games}
    return lab.again({'games': games}, progress=len(games), total=max(best_of, len(games) + 1))


# ------------------------------------------------------------------ Laboratorio de decks

GAME_SECONDS = 240          # de processador, por partida
MAX_TURNS = {'duel': 60, 'trio': 80, 'table': 100}      # turnos da mesa toda; passou disso, partida sem vencedor
BROKEN = ('falha', 'tempo')                 # a partida nao chegou ao fim por nossa causa: nao vale como derrota


def experiment_failed(job):
    from django.utils import timezone
    from .models import Experiment
    Experiment.objects.filter(pk=job.payload['experiment'], job=job).update(status=Experiment.FAILED, finished_at=timezone.now())


def played(row):
    """[(arm, block, resultado, valeu, quem venceu)] do que ja foi jogado, na ordem."""
    return [(arm, block, result, end not in BROKEN, by) for arm, block, result, end, by in
            row.games.order_by('number').values_list('arm', 'block', 'result', 'data__end', 'data__by')]


@jobs.handler('experiment', seconds=GAME_SECONDS, on_fail=experiment_failed)
def experiment(job, lab):
    """Uma partida do Laboratorio por parte. O que falta sai das linhas gravadas (planos.py), nao do trabalho:
    parar, cair e continuar nunca pula nem repete partida."""
    from django.db import IntegrityError, transaction
    from django.db.models import Max
    from django.utils import timezone
    from .models import Experiment, ExperimentGame
    from .narrar import prune
    from .planos import plan_for
    from .worker import patient
    row = Experiment.objects.filter(pk=job.payload['experiment']).first()
    if row is None or row.job_id != job.pk or not row.is_open:
        raise jobs.Cancelled()          # apagada, parada, ou assumida por outro trabalho (continuar)
    if row.status == Experiment.QUEUED:
        Experiment.objects.filter(pk=row.pk, status=Experiment.QUEUED).update(status=Experiment.RUNNING)
    done = played(row)
    unit = plan_for(row, done).next()
    if unit is not None:
        arm, block = unit
        if lab.attempt >= 3:            # esta partida ja derrubou o trabalhador duas vezes: segue sem ela
            outcome = {'result': ExperimentGame.NONE, 'data': {'end': 'falha', 'foes': []}, 'seconds': 0}
        else:
            outcome = copy_of(row, arm, block) or play_experiment_game(row, arm, block, lab)

        def save():
            with transaction.atomic():
                if Experiment.objects.filter(pk=row.pk).exists():
                    last = row.games.aggregate(last=Max('number'))['last']
                    ExperimentGame.objects.create(experiment=row, number=0 if last is None else last + 1, arm=arm, block=block, **outcome)
                    prune(row)
        try:
            patient(save)
        except IntegrityError:          # ja gravada, ou a experiencia foi apagada no meio
            pass
        done.append((arm, block, outcome['result'], outcome['data'].get('end') not in BROKEN, outcome['data'].get('by')))
        now = Experiment.objects.filter(pk=row.pk).values('plan', 'games_total').first()
        if now:                         # pediram "jogar todas" enquanto a partida corria
            row.plan, row.games_total = now['plan'], now['games_total']
        if plan_for(row, done).next() is not None:
            return lab.again(progress=len(done))
    Experiment.objects.filter(pk=row.pk, status=Experiment.RUNNING).update(status=Experiment.DONE, finished_at=timezone.now())
    return {'games': len(done)}


def arrange(game, table, seed):
    """Devolve {posicao na lista: id da carta na mesa} do deck testado. Poe cada grimorio na ordem que o plano mandou e escolhe quem comeca. Dai em diante o sorteio geral
    segue a semente do BLOCO: as listas comparadas passam pelos mesmos dados."""
    import random
    from game.models import GameObject
    places = {}
    for gp in game.players.all():
        order = table['orders'][gp.seat_position]
        objects = list(GameObject.objects.filter(game=game, owner=gp, is_commander=False).order_by('zone_position'))
        if len(objects) != len(order):
            raise ValueError('o grimório montado não bate com a lista')
        for obj, card in zip(objects, order):
            obj.card_id = card
        GameObject.objects.bulk_update(objects, ['card'])
        if gp.seat_position == table['seat']:
            places = {slot: obj.pk for slot, obj in zip(table['slots'], objects)}
    game.active_player_seat = table['starter']
    game.save(update_fields=['active_player_seat'])
    random.seed('%s-mesa' % seed)
    return places


def bring_up(game, table, places, seed):
    """Depois do mulligan o grimorio foi embaralhado de novo: a carta em teste volta para perto do topo, no
    mesmo lugar em todas as listas. A que o bot mandou de proposito para o fundo fica la."""
    import random
    from game.models import GameObject
    slots, top, every = table['watch']
    rng = random.Random('%s-mulligan' % seed)
    draws = {slot: rng.random() for slot in slots}          # sorteadas antes de olhar: iguais em todas as listas
    mine = GameObject.objects.filter(game=game, owner__seat_position=table['seat'], is_commander=False)
    hand = set(mine.filter(zone='hand').values_list('pk', flat=True))
    library = list(mine.filter(zone='library').order_by('zone_position'))
    window = max(1, top - len(hand))
    sunk = {obj.pk for obj in library[len(library) - max(0, 7 - len(hand)):]}
    at = {obj.pk: place for place, obj in enumerate(library)}
    deep = [slot for slot in slots if slot in places and places[slot] in at and places[slot] not in sunk and at[places[slot]] >= window]
    near = [slot for slot in slots if slot in places and (places[slot] in hand or at.get(places[slot], window) < window)]
    if not every:
        deep = [] if near else sorted(deep, key=draws.get)[:1]
    taken = {at[places[slot]] for slot in near if places[slot] in at}
    for slot in deep:
        free = [place for place in range(min(window, len(library))) if place not in taken]
        if not free:
            break
        place = free[int(draws[slot] * len(free))]
        taken.add(place)
        one, other = library[at[places[slot]]], library[place]
        one.zone_position, other.zone_position = other.zone_position, one.zone_position
        GameObject.objects.bulk_update([one, other], ['zone_position'])


class LibraryWatch:
    """O bot do deck testado olhou o proprio grimorio (buscou, viu o topo)? Enquanto nao olhar, uma carta que
    nunca saiu de la nao pode ter influido em nada, e a partida com outra carta no lugar seria a mesma."""

    def __init__(self):
        self.owner = None            # so comeca a valer depois do mulligan
        self.looked = False

    def __call__(self, execute, sql, params, many, context):
        if (self.owner and not self.looked and params and not many and 'game_gameobject' in sql and sql.startswith('SELECT')
                and 'library' in params and self.owner in params and 'COUNT(' not in sql and not sql.endswith('LIMIT 1')):
            self.looked = True
        elif not self.looked and self.owner and 'decks_deckcard' in sql:
            self.looked = True
        return execute(sql, params, many, context)


def copy_of(row, arm, block):
    """A partida do mesmo bloco com a lista de agora, quando ela serve para esta lista tambem (nada mudaria)."""
    control = 100 if row.kind == 'combo' and arm > 100 else 0
    if row.kind not in ('swap', 'amount', 'combo') or arm == control or (row.kind == 'combo' and arm < 100):
        return None
    first = row.games.filter(arm=control, block=block).values('result', 'data').first()
    if first is None or not first['data'].get('same'):
        return None
    return {'result': first['result'], 'data': {**first['data'], 'copied': True}, 'seconds': 0}


def combos_closed(game_id):
    """Os assentos que fecharam um combo nesta partida (engine/bot/loops.py)."""
    from game.models import GameAction
    rows = GameAction.objects.filter(game_id=game_id, action_type='manual', data__combo__isnull=False)
    return set(rows.values_list('data__seat', flat=True)) - {None}


def play_experiment_game(row, arm, block, lab):
    """Joga a partida (arm, block) no banco a parte e devolve os campos de ExperimentGame."""
    import time
    from django.db import connections
    from decks.models import Deck
    from engine.bot import setup, sim
    from game.models import Game, GameObject
    from .collect import Collector, causes
    from .lists import sandbox_rows
    from .models import ExperimentGame
    from .narrar import tell
    from .planos import plan_for
    from .sandbox import steady_ids
    started = time.monotonic()
    done = played(row) if row.kind == 'combo' else ()       # a lista que se confirma depende da triagem
    table = plan_for(row, done).table(arm, block)
    seat, foes, seed = table['seat'], table['foes'], '%d-%d' % (row.seed, block)
    order = list(foes)
    order.insert(seat, None)            # assento -> indice do adversario
    rows, deck_ids, lands = sandbox_rows(table['entries'], table['orders'])
    with lab.sandbox(rows=rows), steady_ids(seed):
        watch, library = Collector(seat, lands, lab.beat), LibraryWatch()
        decks = [Deck.objects.get(pk=pk) for pk in deck_ids]
        clock = {}

        def create(rng):
            game = setup.create_solo_game(None, None, [{'level': row.level, 'deck': deck} for deck in decks], rng=rng)
            clock['game'] = game.id
            places = arrange(game, table, seed)
            clock['mulligans'] = setup.opening_hands(game, rng)
            if table['watch'] and clock['mulligans'].get(seat):
                bring_up(game, table, places, seed)
            clock['tested'] = {places[slot] for slot in (table['watch'] or ((),))[0] if slot in places}
            library.owner = game.players.get(seat_position=seat).pk.hex
            return game
        try:
            with connections['default'].execute_wrapper(library):
                result = sim.play_game([row.level] * len(decks), decks, max_turns=MAX_TURNS[row.mode], check=False, keep=True,
                                       seed=seed, create=create, on_step=watch)
        except jobs.TimeLimit:
            result = {'ended': 'tempo'}
        if result.get('error'):
            raise RuntimeError(result['error'] + '\n' + result.get('trace', ''))
        if 'game' not in clock:                 # o tempo acabou antes de a mesa existir
            return {'result': ExperimentGame.NONE, 'data': {'end': 'tempo', 'foes': foes}, 'seconds': round(time.monotonic() - started, 1)}
        data = watch.data(clock['game'], {**result, 'mulligans': clock.get('mulligans')})
        game = Game.objects.get(id=clock['game'])
        winner = game.winner.seat_position if game.winner_id else None
        fell = causes(game.id)
        players = list(game.players.select_related('player'))
        nicks = {gp.seat_position: gp.player.nickname for gp in players}
        life = {gp.seat_position: gp.is_alive for gp in players}
        story = tell(game.id, nicks, seat)
        closed = combos_closed(game.id)
        if table['watch'] and not library.looked and not clock['tested'] & set(watch.objects) and not GameObject.objects.filter(
                pk__in=clock['tested']).exclude(zone='library').exists():
            data['same'] = True             # nenhuma carta em teste foi vista: com outra no lugar dela, a mesma partida
    how = {place: fell.get(place) or fell.get(nicks[place]) or 'dano' for place in nicks if not life[place]}
    data['foes'] = foes
    if closed:
        data['combo'] = [seat in closed, sum(place != seat for place in closed)]        # [o deck fechou?, quantos adversarios fecharam]
    data['fell'] = {str(order[place]): cause for place, cause in how.items() if place != seat}
    if seat in how:
        data['how'] = how[seat]
    if winner is not None and winner != seat:
        data['by'] = order[winner]
    won = ExperimentGame.NONE if winner is None else ExperimentGame.WIN if winner == seat else ExperimentGame.LOSS
    if won == ExperimentGame.NONE and seat in how and len(nicks) > 2:
        won = ExperimentGame.LOSS       # a mesa nao terminou, mas o deck ja tinha sido eliminado
    return {'result': won, 'data': data, 'seconds': round(time.monotonic() - started, 1), 'story': story}
