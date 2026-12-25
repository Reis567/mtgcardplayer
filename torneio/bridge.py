"""Ligacoes do torneio com as outras partes do app: a mesa limitada, o trabalhador e o draft.

Fica tudo aqui para o servico (torneio/service.py) nao depender de detalhe de ninguem. O
trabalhador e o draft sao opcionais: sem trabalhador as partidas entre bots caem no sorteio,
e um torneio sem draft (teste) simplesmente nao tem quem avisar do fim.
"""
import logging

log = logging.getLogger('torneio')

SIM_KIND = 'limited_match'


# ---------- Mesa limitada ----------

def listen_games():
    """Fim de partida: game.limited chama de volta uma vez por partida, dentro da transacao dele."""
    from game.limited import on_finished

    @on_finished
    def finished(game):
        from .models import MatchGame
        from . import service
        found = MatchGame.objects.filter(game=game).values_list('match__round__tournament_id', flat=True).first()
        if found:
            service.sync(found)


def open_game(entries, *, best_of, number, first, source):
    from game.limited import create_match_game
    return create_match_game(entries, best_of=best_of, game_number=number, first_seat=first, source=source)


def close_game(game, winner_seat, reason, text):
    """Encerra por fora a partida em curso (desistencia, ausencia, correcao)."""
    from game.limited import finish
    return finish(game, winner=winner_seat, reason=reason, text=text)


def save_deck_copy(player, name, main, side):
    from decks.limited import save_limited_deck
    return save_limited_deck(player, name[:100], main, side)


# ---------- Trabalhador (partidas entre bots) ----------

def enqueue_sim(payload):
    """Pede a simulacao ao trabalhador. Devolve o id do pedido ou '' (sem trabalhador neste servidor)."""
    try:
        from laboratorio.jobs import enqueue
    except ImportError:
        return ''
    try:
        from django.db import transaction
        with transaction.atomic():
            return str(enqueue(SIM_KIND, payload, priority=10, key='match:%s' % payload['match']).pk)
    except Exception:
        log.exception('nao consegui por a partida entre bots na fila')
        return ''


def read_sim(job_id):
    """('waiting' | 'busy' | 'running' | 'done' | 'failed', resultado ou None)

    busy = ainda na fila, mas o trabalhador esta de pe (jogando outro confronto): vale esperar mais.
    waiting = ninguem de pe para jogar.
    """
    if not job_id:
        return 'failed', None
    try:
        from laboratorio.jobs import worker_alive
        from laboratorio.models import Job
        job = Job.objects.filter(pk=job_id).first()
    except ImportError:
        return 'failed', None
    if job is None:
        return 'failed', None
    status = str(job.status)
    if status == 'done':
        return 'done', job.result
    if status in ('failed', 'error', 'cancelled', 'canceled'):
        return 'failed', None
    if not worker_alive():
        return 'waiting', None
    # Cada jogo do confronto e uma parte: entre duas partes o pedido volta por um instante para a fila
    return ('running' if status == 'running' or job.progress > 0 else 'busy'), None


def cancel_sim(job_id):
    """O resultado ja foi decidido de outro jeito: o trabalhador nao precisa mais jogar."""
    try:
        from laboratorio.jobs import cancel
        from laboratorio.models import Job
    except ImportError:
        return
    job = Job.objects.filter(pk=job_id).first()
    if job is not None:
        cancel(job)


# ---------- Draft ----------

def draft_event(draft_id):
    if not draft_id:
        return None
    try:
        from draft.models import DraftEvent
    except ImportError:
        return None
    return DraftEvent.objects.filter(pk=draft_id).first()


def tell_draft(draft_id):
    """Avisa o draft que o torneio dele acabou. True = avisado (ou nao ha a quem avisar)."""
    event = draft_event(draft_id)
    if event is None:
        return True
    try:
        from draft.service import tournament_finished
        tournament_finished(event)
        return True
    except Exception:
        log.exception('o draft %s nao recebeu o aviso do fim do torneio', draft_id)
        return False
