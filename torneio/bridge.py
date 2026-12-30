"""Ligacoes do torneio com as outras partes do app: a mesa limitada, o trabalhador e o draft.

Fica tudo aqui para o servico (torneio/service.py) nao depender de detalhe de ninguem. O
trabalhador e o draft sao opcionais: sem trabalhador as partidas entre bots caem no sorteio,
e um torneio sem draft (teste) simplesmente nao tem quem avisar do fim.
"""
import logging

log = logging.getLogger('torneio')

SIM_KIND = 'limited_match'
WORKER_GONE = 240      # segundos sem sinal: o trabalhador esta parado (um reinicio leva bem menos)
WORKER_STUCK = 1200    # da sinal, mas nao comeca jogo nenhum ha esse tempo (um jogo longo no servidor leva ate uns 10 min)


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

    running / busy = o trabalhador esta de pe e a fila anda (neste confronto / em outro antes dele).
    waiting = o trabalhador esta parado, ou de pe sem avancar: so entao o sorteio pode entrar.
    """
    if not job_id:
        return 'failed', None
    try:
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
    if not _worker_moving(job):
        return 'waiting', None
    # Cada jogo do confronto e uma parte: entre duas partes o pedido volta por um instante para a fila
    return ('running' if status == 'running' or job.progress > 0 else 'busy'), None


def _worker_moving(job):
    from django.db.models import Max
    from django.utils import timezone
    from laboratorio.models import Job, WorkerStatus
    worker = WorkerStatus.objects.filter(pk=1).first()
    now = timezone.now()
    if worker is None or (now - worker.beat_at).total_seconds() > WORKER_GONE:
        return False
    last = Job.objects.aggregate(last=Max('last_run_at'))['last']      # cada jogo e uma parte: comeca, marca a hora
    moved = max(at for at in (last, job.created_at, worker.started_at) if at)
    return (now - moved).total_seconds() < WORKER_STUCK


def sim_game(job_id):
    """Numero do jogo em que o confronto dos bots esta (para a tela)."""
    from laboratorio.models import Job
    return (Job.objects.filter(pk=job_id).values_list('progress', flat=True).first() or 0) + 1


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


def league_event(draft_id):
    """O selado em liga que deu este torneio (cada derrota abre um pacote), ou None."""
    event = draft_event(draft_id)
    return event if event is not None and event.config.get('league') is True else None


def league_pack(event, entrant):
    from draft.service import league_pack as open_pack
    return open_pack(event, entrant.position)


def league_build(event, entrant):
    from draft.service import league_build as build
    return build(event, entrant.position)


def league_packs(event, entrant):
    """(quantos pacotes ganhou, {id das cartas do ultimo})."""
    from draft.models import DraftPick
    from draft.service import LEAGUE_PACK
    rows = list(DraftPick.objects.filter(seat__event=event, seat__position=entrant.position, pack_number__gt=LEAGUE_PACK).values_list('pack_number', 'card_id'))
    last = max((number for number, _ in rows), default=0)
    return len({number for number, _ in rows}), {pk for number, pk in rows if number == last}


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
