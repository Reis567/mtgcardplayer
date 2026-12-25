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
