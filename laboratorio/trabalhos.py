"""LABORATORIO: quem executa cada tipo de trabalho. O trabalhador importa este arquivo sozinho."""
import random

from . import jobs

MAX_GAME_STEPS = 6000
LIMITED_MAX_TURNS = 60      # turnos dos dois somados; passou disso, jogo sem vencedor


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
    seed = '%s-%d' % (data.get('seed') or job.pk, len(games) + 1)
    with lab.sandbox(decks=decks):
        games.append(play_limited(data['levels'], [deck.pk for deck in decks], first, best_of, len(games) + 1, seed, lab.beat))
    needed = best_of // 2 + 1
    best = max(sum(1 for game in games if game['winner'] == seat) for seat in (0, 1))
    if best >= needed or len(games) >= best_of + 2:
        return {'games': games}
    return lab.again({'games': games}, progress=len(games), total=max(best_of, len(games) + 1))


def play_limited(levels, deck_ids, first, best_of, number, seed, beat):
    """Um jogo de 40 cartas entre dois bots, dentro do banco a parte."""
    from decks.models import Deck
    from engine.bot import actor, seats, turn
    from game.limited import create_match_game
    from game.models import Game
    rng = random.Random(seed)
    random.seed(seed)
    undo, actor.UNDO = actor.UNDO, False
    ended = 'passos demais'
    try:
        # O mesmo perfil de bot pode estar nos dois lados do torneio: aqui cada lado ganha o seu
        entries = [(seats.bot_profile(level, side), Deck.objects.get(pk=pk)) for side, (level, pk) in enumerate(zip(levels, deck_ids))]
        game = create_match_game(entries, best_of=best_of, game_number=number, first_seat=first, rng=rng, simulated=True)
        idle = 0
        for _ in range(MAX_GAME_STEPS):
            status = turn.step(game.id, rng)
            game = Game.objects.get(id=game.id)
            if status == 'over' or game.status == 'finished':
                ended = 'vitoria'
                break
            if game.turn_number > LIMITED_MAX_TURNS:
                ended = 'limite de turnos'
                break
            idle = 0 if status == 'acted' else idle + 1
            if idle >= 3:
                ended = 'travou'
                break
            try:
                beat()
            except jobs.TimeLimit:
                ended = 'tempo'
                break
        winner = game.winner.seat_position if game.winner_id else None
        return {'winner': winner, 'turns': game.turn_number, 'first': first, 'ended': ended}
    finally:
        actor.UNDO = undo


# ------------------------------------------------------------------ Laboratorio de decks

GAME_SECONDS = 240          # de processador, por partida
MAX_TURNS = {'duel': 60, 'table': 100}      # turnos da mesa toda; passou disso, partida sem vencedor


def experiment_failed(job):
    from django.utils import timezone
    from .models import Experiment
    Experiment.objects.filter(pk=job.payload['experiment'], job=job).update(status=Experiment.FAILED, finished_at=timezone.now())


@jobs.handler('experiment', seconds=GAME_SECONDS, on_fail=experiment_failed)
def experiment(job, lab):
    """Uma partida do Laboratorio por parte. O que falta sai das linhas gravadas, nao do trabalho:
    parar, cair e continuar nunca pula nem repete partida."""
    from django.db import IntegrityError, transaction
    from django.utils import timezone
    from .models import Experiment, ExperimentGame
    from .worker import patient
    row = Experiment.objects.filter(pk=job.payload['experiment']).first()
    if row is None or row.job_id != job.pk or not row.is_open:
        raise jobs.Cancelled()          # apagada, parada, ou assumida por outro trabalho (continuar)
    if row.status == Experiment.QUEUED:
        Experiment.objects.filter(pk=row.pk, status=Experiment.QUEUED).update(status=Experiment.RUNNING)
    done = set(ExperimentGame.objects.filter(experiment=row).values_list('number', flat=True))
    number = next((n for n in range(row.games_total) if n not in done), None)
    if number is not None:
        if lab.attempt >= 3:            # esta partida ja derrubou o trabalhador duas vezes: segue sem ela
            outcome = {'result': ExperimentGame.NONE, 'data': {'end': 'falha', 'foes': []}, 'seconds': 0}
        else:
            outcome = play_experiment_game(row, number, lab)

        def save():
            with transaction.atomic():
                if Experiment.objects.filter(pk=row.pk).exists():
                    ExperimentGame.objects.create(experiment=row, number=number, **outcome)
        try:
            patient(save)
        except IntegrityError:          # ja gravada, ou a experiencia foi apagada no meio
            pass
        done.add(number)
    if len(done) < row.games_total:
        return lab.again(progress=len(done))
    Experiment.objects.filter(pk=row.pk, status=Experiment.RUNNING).update(status=Experiment.DONE, finished_at=timezone.now())
    return {'games': len(done)}


def play_experiment_game(row, number, lab):
    """Joga a partida `number` no banco a parte e devolve os campos de ExperimentGame."""
    import time
    from decks.models import Deck
    from engine.bot import sim
    from game.models import Game
    from .collect import Collector, causes
    from .lists import sandbox_rows, seating
    from .models import ExperimentGame
    started = time.monotonic()
    seat, foes = seating(row, number)
    entries = [row.lists['opponents'][index] for index in foes]
    entries.insert(seat, row.lists['deck'])
    order = list(foes)
    order.insert(seat, None)            # assento -> indice do adversario
    rows, deck_ids, lands = sandbox_rows(entries)
    with lab.sandbox(rows=rows):
        watch = Collector(seat, lands, lab.beat)
        decks = [Deck.objects.get(pk=pk) for pk in deck_ids]
        clock = {}

        def on_step(game):
            clock['game'] = game.id
            watch(game)
        try:
            result = sim.play_game([row.level] * len(decks), decks, max_turns=MAX_TURNS[row.mode], check=False, keep=True,
                                   seed='%d-%d' % (row.seed, number), on_step=on_step)
        except jobs.TimeLimit:
            result = {'ended': 'tempo', 'mulligans': {}}
        if result.get('error'):
            raise RuntimeError(result['error'] + '\n' + result.get('trace', ''))
        data = watch.data(clock['game'], result)
        game = Game.objects.get(id=clock['game'])
        winner = game.winner.seat_position if game.winner_id else None
        fell = causes(game.id)
        nicks = {gp.seat_position: gp.player.nickname for gp in game.players.select_related('player')}
        life = {gp.seat_position: gp.is_alive for gp in game.players.all()}
    how = {place: fell.get(place) or fell.get(nicks[place]) or 'dano' for place in nicks if not life[place]}
    data['foes'] = foes
    data['fell'] = {str(order[place]): cause for place, cause in how.items() if place != seat}
    if seat in how:
        data['how'] = how[seat]
    if winner is not None and winner != seat:
        data['by'] = order[winner]
    won = ExperimentGame.NONE if winner is None else ExperimentGame.WIN if winner == seat else ExperimentGame.LOSS
    if won == ExperimentGame.NONE and seat in how and len(nicks) > 2:
        won = ExperimentGame.LOSS       # a mesa nao terminou, mas o deck ja tinha sido eliminado
    return {'result': won, 'data': data, 'seconds': round(time.monotonic() - started, 1)}
