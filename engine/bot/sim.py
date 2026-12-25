"""BOT: partidas bot contra bot, sem navegador.

O mesmo codigo do bot ao vivo (turn.step) rodando em laco, sem pausas. A cada passo confere
se a mesa continua coerente:

    cartas      cada jogador tem sempre as mesmas cartas de verdade (nenhuma some, nenhuma duplica);
                fichas podem nascer e morrer
    zonas       toda carta esta numa zona que existe; fora do campo ela e do dono
    vida        ninguem fica na partida com vida zero ou negativa, e quem saiu nao joga
    mana        nenhum pagamento vira mais fontes do que o custo pede, nem reusa fonte ja virada
    andamento   o bot da vez sempre faz alguma coisa (nunca trava)

Usado pelo comando `manage.py bot_sim` e pelos testes.
"""
import random
import re
import time

from . import actor as actor_module
from . import setup, turn
from .view import BOT_KEY

ZONES = {'library', 'hand', 'battlefield', 'graveyard', 'exile', 'command', 'stack'}
_SYMBOL = re.compile(r'\{([^}]+)\}')


def mana_value(cost):
    """Quantas manas um custo escrito pede ('{2}{W}{W}' -> 4). Hibrido e phyrexiano contam 1 (2 no {2/W})."""
    total = 0
    for symbol in _SYMBOL.findall(cost or ''):
        if symbol.isdigit():
            total += int(symbol)
        elif symbol in ('X', 'Y', 'Z'):
            continue
        elif symbol.startswith('2/'):
            total += 2
        else:
            total += 1
    return total


def census(game_id):
    """{dono: quantas cartas de verdade ele tem na partida}"""
    from django.db.models import Count
    from game.models import GameObject
    return {row['owner_id']: row['total'] for row in GameObject.objects.filter(
        game_id=game_id, is_token=False).values('owner_id').annotate(total=Count('id'))}


class Checker:
    def __init__(self, game):
        self.game_id = game.id
        self.cards = census(game.id)
        self.problems = []
        self.seen_action = None
        self.payments = 0
        self.casts = 0

    def problem(self, text):
        if len(self.problems) < 20:
            self.problems.append(text)

    def check(self, where=''):
        from game.models import Game, GameAction, GameObject
        game = Game.objects.get(id=self.game_id)
        now = census(self.game_id)
        if now != self.cards:
            self.problem('%s: contagem de cartas mudou: %s -> %s' % (where, sorted(self.cards.values()), sorted(now.values())))
            self.cards = now
        bad_zone = GameObject.objects.filter(game=game).exclude(zone__in=ZONES).count()
        if bad_zone:
            self.problem('%s: %d carta(s) em zona desconhecida' % (where, bad_zone))
        from django.db.models import F
        strays = GameObject.objects.filter(game=game).exclude(zone='battlefield').exclude(controller=F('owner')).count()
        if strays:
            self.problem('%s: %d carta(s) fora do campo com outro controlador' % (where, strays))
        for gp in game.players.all():
            if gp.is_alive and gp.life <= 0:
                self.problem('%s: assento %d vivo com vida %d' % (where, gp.seat_position, gp.life))
        active = game.players.filter(seat_position=game.active_player_seat).first()
        if game.status != 'finished' and active is None:
            self.problem('%s: vez de um assento que nao existe' % where)
        # pagamentos novos
        rows = GameAction.objects.filter(game=game, data__autopay=True).order_by('timestamp')
        if self.seen_action is not None:
            rows = rows.filter(timestamp__gt=self.seen_action)
        for row in rows:
            self.seen_action = row.timestamp
            self.payments += 1
            data = row.data or {}
            cost = mana_value(data.get('cost'))
            sources = data.get('sources') or []
            pool_used = sum((data.get('pool_used') or {}).values())
            if len(sources) + pool_used > cost and cost > 0:
                self.problem('%s: pagou a mais: %s com %d fontes e %d da reserva (%s)' % (
                    where, data.get('cost'), len(sources), pool_used, data.get('card')))
            if cost == 0 and sources:
                self.problem('%s: virou fonte para custo zero (%s)' % (where, data.get('card')))
        return game


def play_game(levels, decks=None, max_turns=30, seed=None, check=True, keep=False, max_steps=6000,
              create=None, on_step=None):
    """Uma partida so de bots. levels: ['hard', 'noob', ...] (2 a 4). decks: lista paralela (None = sorteado).

    create: MESA-LIMITADA: funcao(rng) -> Game ja com as maos prontas, no lugar da partida solo de Commander.
    LABORATORIO: on_step(game), se vier, e chamado com as maos ja mantidas e depois de cada passo, fora de
    transacao (quem mede de fora olha a mesa aqui; uma jobs.JobStop levantada ali encerra a simulacao).

    Devolve um dicionario com o resultado, os problemas encontrados e alguns numeros."""
    from game.models import Game, GameAction
    from django.db import connection, transaction
    rng = random.Random(seed)
    if seed is not None:
        random.seed(seed)        # o embaralhamento do inicio da partida usa o gerador geral
    if connection.vendor == 'sqlite':
        with connection.cursor() as cursor:
            cursor.execute('PRAGMA synchronous=OFF')     # simulacao: nao precisa esperar o disco
    decks = list(decks or [None] * len(levels))
    started = time.perf_counter()
    undo_before = actor_module.UNDO
    actor_module.UNDO = False
    game = None
    result = {'levels': list(levels), 'seed': seed, 'problems': [], 'winner_seat': None, 'winner_level': None,
              'turns': 0, 'steps': 0, 'ended': '', 'error': ''}
    try:
        if create is not None:
            game = create(rng)
        else:
            game = setup.create_solo_game(None, None, [{'level': level, 'deck': deck} for level, deck in zip(levels, decks)], rng=rng)
        result['decks'] = [gp.deck.name for gp in game.players.select_related('deck').all()]
        if create is None:
            result['mulligans'] = setup.opening_hands(game, rng)
        checker = Checker(game) if check else None
        if on_step is not None:          # LABORATORIO
            on_step(Game.objects.get(id=game.id))
        idle = 0
        slowest, slow = 0.0, 0          # CEREBRO: tempo por passo (a decisao mais lenta e quantas passaram de 1 s)
        while result['steps'] < max_steps:
            tick = time.perf_counter()
            with transaction.atomic():
                status = turn.step(game.id, rng)
            tick = time.perf_counter() - tick
            slowest = max(slowest, tick)
            if tick > 1.0:
                slow += 1
            result['steps'] += 1
            if checker is not None:
                current = checker.check('passo %d' % result['steps'])
            else:
                current = Game.objects.get(id=game.id)
            if on_step is not None:      # LABORATORIO
                on_step(current)
            if status == 'over' or current.status == 'finished':
                result['ended'] = 'vitoria'
                break
            if current.turn_number > max_turns:
                result['ended'] = 'limite de turnos'
                break
            if status == 'idle' or status == 'wait':
                idle += 1
                if idle >= 3:
                    result['ended'] = 'travou'
                    result['problems'].append('o bot da vez nao fez nada (status %s) no turno %d' % (status, current.turn_number))
                    break
            else:
                idle = 0
        else:
            result['ended'] = 'passos demais'
            result['problems'].append('mais de %d passos' % max_steps)
        game = Game.objects.get(id=game.id)
        result['turns'] = game.turn_number
        players = list(game.players.select_related('player').all())
        result['life'] = [gp.life for gp in players]
        result['alive'] = [gp.is_alive for gp in players]
        if game.winner_id:
            winner = next(gp for gp in players if gp.id == game.winner_id)
            result['winner_seat'] = winner.seat_position
            result['winner_level'] = winner.player.bot_level
        problems_logged = GameAction.objects.filter(game=game, data__problem=True).count()
        result['bot_errors'] = problems_logged
        if problems_logged:
            texts = list(GameAction.objects.filter(game=game, data__problem=True).values_list('display_text', flat=True)[:3])
            result['problems'].append('o bot passou o turno por erro %d vez(es): %s' % (problems_logged, ' | '.join(texts)))
        if checker is not None:
            result['problems'].extend(checker.problems)
            result['payments'] = checker.payments
        result['casts'] = GameAction.objects.filter(game=game, action_type='cast_spell', data__bot=True).count()
        result['attacks'] = GameAction.objects.filter(game=game, action_type='attack').count()
        # CEREBRO: gatilhos aplicados, deixados para o humano e cortados pelo limite; anulacoes; tempo por passo
        result['triggers'] = GameAction.objects.filter(game=game, data__trigger__applied=True).count()
        result['triggers_capped'] = GameAction.objects.filter(game=game, data__trigger__capped=True).count()
        result['counters'] = GameAction.objects.filter(game=game, data__counter__isnull=False).count()
        result['step_max'] = round(slowest, 3)
        result['steps_slow'] = slow
    except Exception as error:      # a simulacao relata, nao esconde
        import traceback
        result['error'] = '%s: %s' % (type(error).__name__, error)
        result['trace'] = traceback.format_exc()[-1500:]
        result['ended'] = 'excecao'
    finally:
        actor_module.UNDO = undo_before
        if game is not None and not keep:
            discard(game.id)
        elif game is not None:
            result['game_id'] = str(game.id)
    result['seconds'] = round(time.perf_counter() - started, 2)
    return result


# ---------------------------------------------------------------- MESA-LIMITADA
MATCH_MAX_TURNS = 90      # 1x1 com 40 cartas: ate o turno 68 alguem fica sem grimorio, entao sempre ha vencedor


def play_limited(levels, decks, *, first, game_number=1, best_of=1, seed=None, **options):
    """Um jogo de draft bot contra bot (20 de vida, sem comandante). O mesmo dicionario de play_game,
    mais 'first' e 'winner' (0, 1 ou None = empate)."""
    from game.limited import create_match_game
    from . import seats as S
    # Dois perfis diferentes mesmo quando o nivel e o mesmo
    profiles = [S.bot_profile(level, index if levels[0] == levels[1] else 0) for index, level in enumerate(levels)]
    result = play_game(levels, decks, seed=seed, max_turns=options.pop('max_turns', MATCH_MAX_TURNS), create=lambda rng: create_match_game(
        list(zip(profiles, decks)), best_of=best_of, game_number=game_number, first_seat=first, rng=rng, simulated=True), **options)
    result['first'] = first
    # Acabou de verdade: so vale o vencedor da mesa. Parou no limite de turnos: empate, como no relogio da rodada
    result['winner'] = result['winner_seat']
    return result


def next_first(first, winner):
    """Quem perdeu comeca o jogo seguinte; no empate, o mesmo de antes."""
    return first if winner is None else 1 - winner


def play_match(decks, levels, *, best_of=3, first=0, seed=None, **options):
    """A partida inteira, ate alguem ter as vitorias necessarias. Empate conta como jogo sem vencedor; no
    maximo best_of + 2 jogos. Devolve {'games': [{'winner': 0|1|None, 'turns': n, 'first': 0|1}, ...]}.
    Um jogo que quebrou (excecao) levanta RuntimeError: quem chama decide se tenta de novo."""
    games, need = [], best_of // 2 + 1
    while len(games) < best_of + 2 and max(sum(1 for g in games if g['winner'] == seat) for seat in (0, 1)) < need:
        played = play_limited(levels, decks, first=first, game_number=len(games) + 1, best_of=best_of,
                              seed=None if seed is None else seed + len(games), **options)
        if played['error']:
            raise RuntimeError('o jogo %d parou: %s' % (len(games) + 1, played['error']))
        games.append({'winner': played['winner'], 'turns': played['turns'], 'first': first})
        first = next_first(first, played['winner'])
    return {'games': games}


def discard(game_id):
    """Apaga a partida de simulacao (e a mesa dela)."""
    from game.models import Game
    from lobby.models import Lobby
    Lobby.objects.filter(game_id=game_id).delete()
    Game.objects.filter(id=game_id).delete()


def leader(result):
    """Quem venceu; sem vencedor, quem esta vivo com mais vida (None se empatou)."""
    if result.get('winner_seat') is not None:
        return result['winner_seat']
    life = [(amount if alive else -999) for amount, alive in zip(result.get('life') or [], result.get('alive') or [])]
    if not life:
        return None
    best = max(life)
    return life.index(best) if life.count(best) == 1 else None


__all__ = ['play_game', 'play_limited', 'play_match', 'next_first', 'Checker', 'census', 'mana_value', 'discard', 'leader', 'BOT_KEY']
