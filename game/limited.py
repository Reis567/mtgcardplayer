"""MESA-LIMITADA: partida de draft (1 contra 1, 20 de vida, deck de 40, sem comandante) e o fim dela.

    create_match_game(entries, best_of=3, game_number=1, first_seat=None, source=...) -> Game
    on_finished(callback)        callback(game) uma vez por partida, quando ela termina
    finish(game, winner, ...)    encerra por fora da mesa (prazo vencido, desistencia do torneio)
    settle_due()                 entrega o que ficou para tras (reinicio no meio)

O fim e confiavel porque a verdade mora no banco: toda partida `kind='draft'` encerrada sem
GameFinish entregue ainda deve um aviso, seja qual for o caminho por onde ela terminou.

O golpe final pode ser desfeito (clique errado na vida) por GRACE_SECONDS. So depois disso, ou
quando quem perdeu confirma, o resultado e entregue; dali em diante a partida nao reabre mais.
Desistencia, empate combinado e encerramento por fora nao tem o que desfazer: valem na hora.

O aviso roda na mesma transacao que o marca como entregue: se o callback falhar, nada fica pela
metade e ele e chamado de novo mais tarde; se der certo, nunca mais.
"""
import logging
import random
import re
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

log = logging.getLogger('game.limited')

DRAFT_KIND = 'draft'
LIMITED = 'limited'
START_LIFE = 20
HAND = 7
MATCH_KEY = 'match'        # chave em Game.table_state
GRACE_SECONDS = 15         # tempo para desfazer o golpe final antes de o resultado valer
RETRY_SECONDS = 30         # callback que falhou: nova tentativa depois disso

_callbacks = []


class LimitedError(ValueError):
    """A partida nao pode ser criada; a mensagem e para o jogador."""


# --------------------------------------------------------------------------------------
# Criar
# --------------------------------------------------------------------------------------

def create_match_game(entries, *, best_of, game_number, first_seat=None, source=None, rng=None, simulated=False):
    """Cria e inicia um jogo de uma partida do torneio. Devolve o Game ja em andamento.

    entries     [(PlayerProfile, Deck)] x2, na ordem dos assentos 0 e 1
    first_seat  quem comeca (0 ou 1); None = sorteado pelo servidor
    source      dict guardado em Game.table_state['match'], somado a {'best_of', 'game_number'}.
                A mesa mostra, se vierem: 'title', 'round', 'score' ([vitorias do 0, do 1]) e 'url'
    simulated   partida so de bots do trabalhador: ninguem e avisado do fim
    """
    from decks.models import Deck
    from .models import Game, GameAction, GameObject, GamePlayer

    entries = list(entries)
    if len(entries) != 2:
        raise LimitedError('A partida de draft é de um contra um.')
    if entries[0][0].pk == entries[1][0].pk:
        raise LimitedError('Um jogador não pode enfrentar a si mesmo.')
    if first_seat not in (None, 0, 1):
        raise LimitedError('Assento inicial inválido.')
    for profile, deck in entries:
        if deck is None or deck.format != Deck.LIMITED:
            raise LimitedError('%s está sem deck de draft.' % profile.nickname)
        if not deck.is_valid:
            raise LimitedError('O deck de %s não está pronto: %s' % (
                profile.nickname, ' '.join(str(item) for item in deck.validation_errors) or 'menos de 40 cartas.'))
    rng = rng or random.SystemRandom()
    drawn = first_seat is None
    first = rng.randrange(2) if drawn else first_seat

    match = {**(source or {}), 'best_of': int(best_of), 'game_number': int(game_number)}
    if simulated:
        match['simulated'] = True
    table = {
        MATCH_KEY: match,
        # Quem comeca ja vem decidido (sorteio do servidor ou escolha de quem perdeu): a mesa nao sorteia de novo
        'start': {'seat': first, 'roll': None, 'rolls': {}, 'by': None, 'count': 0},
        # Ninguem controlava nada antes do primeiro turno (enjoo de invocacao: engine/bot/view.newcomers)
        'steady': {'turn': 1, 'ids': []},
    }
    bots = {str(seat): {'level': profile.bot_level or 'medio'}
            for seat, (profile, _deck) in enumerate(entries) if profile.is_bot}
    if bots:
        table['bot'] = {'seats': bots, 'started': len(bots) == 2, 'paused': False, 'speed': 'normal', 'counter': True, 'asking': '' if len(bots) == 2 else 'always'}

    with transaction.atomic():
        game = Game.objects.create(
            status='active', kind=DRAFT_KIND, format=LIMITED, turn_number=1, current_phase='main1',
            active_player_seat=first, table_state=table)
        objects = []
        for seat, (profile, deck) in enumerate(entries):
            gp = GamePlayer.objects.create(game=game, player=profile, deck=deck, seat_position=seat, life=START_LIFE)
            copies = [row.card_id for row in deck.cards.order_by('id') for _ in range(row.quantity)]
            rng.shuffle(copies)
            objects += [GameObject(game=game, card_id=card_id, owner=gp, controller=gp, zone_position=position,
                                   zone='hand' if position < HAND else 'library')
                        for position, card_id in enumerate(copies)]
        GameObject.objects.bulk_create(objects)
        opener = entries[first][0].nickname
        GameAction.objects.create(
            game=game, action_type='game_start', turn_number=1, phase='main1',
            data={'seat': first, 'drawn': drawn, 'game_number': int(game_number)},
            display_text='Jogo %d: %s começa%s e não compra no primeiro turno' % (
                int(game_number), opener, ' (sorteio)' if drawn else ''))
        if bots:
            from engine.bot import runner, seats
            for gp in game.players.select_related('player'):
                seats.remember(gp.id, gp.player.is_bot)
            runner.forget(game.id)
            from engine.bot.setup import opening_hands
            opening_hands(game, rng if simulated else None)
    return Game.objects.get(pk=game.pk)


def match_of(game):
    """O que o torneio guardou sobre este jogo (dict vazio se nao for partida de draft)."""
    value = (game.table_state or {}).get(MATCH_KEY)
    return value if isinstance(value, dict) else {}


def match_label(game):
    """'Sexta do draft, rodada 2, jogo 1': o nome da partida nas paginas e na mesa."""
    match = match_of(game)
    parts = [str(match.get('title') or 'Um contra um')]
    if match.get('round'):
        parts.append('rodada %s' % match['round'])
    if match.get('game_number') and match.get('best_of') != 1:
        parts.append('jogo %s' % match['game_number'])
    return ', '.join(parts)


def match_url(game):
    """Endereco do torneio desta partida ('' se nao houver)."""
    match = match_of(game)
    url = match.get('url')
    if isinstance(url, str) and re.match(r'^/(?!/)', url):
        return url
    return '/torneios/%s/' % match['tournament'] if match.get('tournament') else ''


# --------------------------------------------------------------------------------------
# Fim
# --------------------------------------------------------------------------------------

def on_finished(callback):
    """Registra callback(game), chamado uma vez quando uma partida de draft termina.

    game.winner e o GamePlayer que venceu, ou None no empate. Roda dentro de uma transacao: gravar
    no banco e seguro; aviso para telas (channel layer) vai em transaction.on_commit. Registre no
    AppConfig.ready(). Serve de decorador.
    """
    if callback not in _callbacks:
        _callbacks.append(callback)
    return callback


def tracked(game):
    """Esta partida deve um aviso quando terminar?"""
    return game.kind == DRAFT_KIND and not match_of(game).get('simulated')


def note_finish(game, reason=''):
    """A partida terminou (ou reabriu): anota no banco o que falta entregar.

    Chamado pelo sinal de gravacao de Game e pelos caminhos que gravam por fora dele (o desfazer).
    Repetir nao muda nada. reason: fim que nao se desfaz ('concede', 'draw'...), vale na hora; quem
    encerra pode deixa-lo em game.finish_reason antes de gravar.
    """
    from .models import GameFinish
    if not tracked(game):
        return
    pending = GameFinish.objects.filter(game_id=game.id).first()
    if game.status != 'finished':
        if pending is not None and pending.delivered_at is None:
            pending.delete()        # o golpe final foi desfeito: a partida segue
        return
    if pending is not None:
        return
    now = timezone.now()
    reason = reason or getattr(game, 'finish_reason', '')
    due = now
    if not reason and game.players.filter(player__is_bot=False).exists():
        due = (game.finished_at or now) + timedelta(seconds=GRACE_SECONDS)
    GameFinish.objects.create(game_id=game.id, due_at=due, reason=reason[:20])
    if due <= now:
        transaction.on_commit(lambda: deliver(game.id))


def sealed(game):
    """O resultado ja valeu (foi entregue ou o prazo do desfazer passou)? Dali nada reabre a partida."""
    if game.kind != DRAFT_KIND or game.status != 'finished':
        return False
    from .models import GameFinish
    row = GameFinish.objects.filter(game_id=game.id).first()
    return bool(row and (row.delivered_at or row.due_at <= timezone.now()))


def seconds_left(game_id):
    """Quanto falta para o resultado valer (0 = ja pode entregar); None se nao ha o que entregar."""
    from .models import GameFinish
    due = GameFinish.objects.filter(game_id=game_id, delivered_at__isnull=True).values_list('due_at', flat=True).first()
    if due is None or not _callbacks:
        return None
    return max(0.0, (due - timezone.now()).total_seconds())


def deliver(game_id):
    """Entrega o resultado, se ja estiver na hora. Devolve True se entregou agora."""
    from .models import Game, GameFinish
    if not _callbacks:
        return False
    try:
        with transaction.atomic():
            now = timezone.now()
            if not GameFinish.objects.filter(
                    game_id=game_id, delivered_at__isnull=True, due_at__lte=now).update(delivered_at=now):
                return False
            game = Game.objects.select_related('winner__player').get(pk=game_id)
            if game.status != 'finished':
                GameFinish.objects.filter(game_id=game_id).delete()
                return False
            for callback in list(_callbacks):
                callback(game)
        return True
    except Exception:
        log.exception('aviso do fim da partida %s falhou; vai ser repetido', game_id)
        from django.db.models import F
        GameFinish.objects.filter(game_id=game_id, delivered_at__isnull=True).update(
            attempts=F('attempts') + 1, due_at=timezone.now() + timedelta(seconds=RETRY_SECONDS))
        return False


def settle_due():
    """Entrega tudo o que esta vencido, inclusive partida que terminou sem deixar anotacao.

    Barato (duas consultas por indice quando nao ha nada). Quem precisa do resultado na hora chama
    antes de ler: a pagina do torneio, por exemplo. Devolve quantos entregou.
    """
    from .models import Game, GameFinish
    total = 0
    for game in Game.objects.filter(kind=DRAFT_KIND, status='finished', finish__isnull=True):
        note_finish(game)
        total += GameFinish.objects.filter(game_id=game.id, delivered_at__isnull=False).exists()
    due = GameFinish.objects.filter(delivered_at__isnull=True, due_at__lte=timezone.now()).order_by('due_at')
    return total + sum(1 for game_id in list(due.values_list('game_id', flat=True)) if deliver(game_id))


def confirm(game):
    """Quem perdeu confirma o resultado: nao espera o prazo do desfazer."""
    from .models import GameFinish
    if GameFinish.objects.filter(game_id=game.id, delivered_at__isnull=True).update(due_at=timezone.now()):
        transaction.on_commit(lambda: deliver(game.id))
        return True
    return False


def finish(game, winner=None, *, reason='closed', text=''):
    """Encerra a partida por fora da mesa. Devolve False se ela ja tinha terminado.

    winner: GamePlayer, PlayerProfile ou assento (0/1); None = empate. Vale na hora, sem desfazer.
    """
    from .models import Game, GameAction
    with transaction.atomic():
        game = Game.objects.filter(pk=game.pk if hasattr(game, 'pk') else game, kind=DRAFT_KIND).first()
        if game is None or game.status == 'finished':
            return False
        seats = list(game.players.select_related('player'))
        won = None
        if winner is not None:
            won = next((gp for gp in seats if winner in (gp, gp.player) or
                        (type(winner) is int and gp.seat_position == winner)), None)
            if won is None:
                raise LimitedError('O vencedor não está nesta partida.')
        for gp in seats:
            gp.has_won = won is not None and gp.pk == won.pk
            gp.has_lost = won is not None and not gp.has_won
            gp.is_alive = won is None or gp.has_won
            gp.save(update_fields=['has_won', 'has_lost', 'is_alive'])
        from realtime.consumers import undo_clear
        undo_clear(game.id)
        GameAction.objects.create(
            game=game, action_type='game_end', data={'manual': True, 'reason': reason},
            display_text=(text or ('%s venceu: partida encerrada pelo torneio' % won.player.nickname if won
                                   else 'Partida encerrada em empate'))[:250],
            turn_number=game.turn_number, phase=game.current_phase)
        game.winner = won
        game.status = 'finished'
        game.finished_at = timezone.now()
        game.finish_reason = reason
        game.save(update_fields=['winner', 'status', 'finished_at'])
        from .replay import record_frame
        record_frame(game, 'end')
        transaction.on_commit(lambda: _tell_table(game.id))
    return True


def _tell_table(game_id):
    """Quem esta com a mesa aberta ve o fim na hora."""
    try:
        from asgiref.sync import async_to_sync
        from channels.layers import get_channel_layer
        async_to_sync(get_channel_layer().group_send)(f'game_{game_id}', {'type': 'limited_refresh'})
    except Exception:
        log.exception('aviso de fim da partida %s nao chegou a mesa', game_id)


def _game_saved(sender, instance, update_fields=None, raw=False, **kwargs):
    if raw or instance.kind != DRAFT_KIND or (update_fields is not None and 'status' not in update_fields):
        return
    note_finish(instance)


def connect():
    """Liga o sinal de gravacao (GameConfig.ready)."""
    from django.db.models.signals import post_save
    from .models import Game
    post_save.connect(_game_saved, sender=Game, dispatch_uid='limited_finish')
