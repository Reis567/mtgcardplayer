"""LABORATORIO: a fila de trabalho pesado (contrato da rodada 5).

Pedir:      from laboratorio import jobs
            job = jobs.enqueue('limited_match', {'match': 12}, priority=10, key='match:12:1')

Executar:   num arquivo `trabalhos.py` do seu app (o trabalhador importa todos sozinho):

            @jobs.handler('limited_match', on_fail=avisar)
            def limited_match(job, lab):
                match = Match.objects.get(id=job.payload['match'])      # aqui: banco principal
                with lab.sandbox(decks=[match.deck_a, match.deck_b]):   # aqui dentro: banco a parte, em memoria
                    game = ...cria a partida...                         # mesmos ids de carta, deck e perfil
                    while ...:
                        turn.step(game.id, rng)
                        lab.beat()                                      # sinal de vida, cancelamento e limite de tempo
                    winner = ...
                match.save_result(winner)                               # de volta ao principal: transacao curta
                return {'winner': winner}                               # fim: vira job.result

Trabalho comprido: faca UMA parte e devolva `lab.again(state, progress=7, total=40)`; a funcao e
chamada de novo com esse estado em job.state. Entre as partes a fila reveza com os outros.

O handler pode rodar mais de uma vez para a mesma parte (o processo pode cair no meio): grave o
resultado de um jeito que repetir nao estrague (update_or_create, "se ainda nao tem resultado").
"""
from django.db import IntegrityError, transaction
from django.utils import timezone

from .models import Job, WorkerStatus

ALIVE_SECONDS = 75       # sem sinal ha mais que isto, a tela diz que o trabalhador esta parado
_handlers = {}


class Handler:
    def __init__(self, run, seconds, on_fail):
        self.run, self.seconds, self.on_fail = run, seconds, on_fail


def handler(kind, seconds=180, on_fail=None):
    """Registra quem executa este tipo de trabalho.

    seconds   limite de cada parte, em segundos de processador; lab.beat() levanta jobs.TimeLimit quando passa
    on_fail   on_fail(job), no banco principal, quando o trabalho falha de vez
    """
    def register(run):
        _handlers[kind] = Handler(run, seconds, on_fail)
        return run
    return register


def handler_for(kind):
    return _handlers.get(kind)


class JobStop(BaseException):
    """Base das paradas pedidas por lab.beat(). BaseException de proposito: o codigo do bot tem varios
    `except Exception` e nenhum deles pode engolir um cancelamento."""


class Cancelled(JobStop):
    """Alguem cancelou o trabalho."""


class Interrupted(JobStop):
    """O trabalhador esta sendo desligado: a parte atual sera refeita depois."""


class TimeLimit(JobStop):
    """A parte atual passou do limite de tempo."""


def enqueue(kind, payload=None, *, owner=None, priority=0, key='', total=1, state=None, not_before=None):
    """Poe um trabalho na fila e volta na hora. Com `key`, pedir de novo devolve o mesmo trabalho."""
    values = {'kind': kind, 'payload': payload or {}, 'owner': owner, 'priority': priority, 'total': max(1, total),
              'state': state or {}, 'not_before': not_before}
    if not key:
        return Job.objects.create(**values)
    try:
        with transaction.atomic():
            job, _ = Job.objects.get_or_create(key=key[:120], defaults=values)
    except IntegrityError:
        job = Job.objects.get(key=key[:120])
    return job


def cancel(job):
    """Cancela: na fila sai ja; rodando, para no proximo sinal de vida. Devolve False se ja tinha acabado."""
    now = timezone.now()
    if Job.objects.filter(pk=job.pk, status=Job.QUEUED).update(
            status=Job.CANCELLED, cancel_requested=True, finished_at=now):
        return True
    return bool(Job.objects.filter(pk=job.pk, status=Job.RUNNING).update(cancel_requested=True))


def retry(job):
    """Trabalho que falhou ou foi cancelado volta para a fila, do ponto em que parou."""
    return bool(Job.objects.filter(pk=job.pk, status__in=(Job.FAILED, Job.CANCELLED)).update(
        status=Job.QUEUED, attempts=0, error='', cancel_requested=False, finished_at=None, not_before=None))


def worker_alive():
    row = WorkerStatus.objects.filter(pk=1).first()
    return row is not None and (timezone.now() - row.beat_at).total_seconds() < ALIVE_SECONDS


def ahead_of(job):
    """Quantos trabalhos abertos passam antes deste (estimativa: a fila reveza entre pessoas)."""
    if job.status != Job.QUEUED:
        return 0
    from django.db.models import Q
    return Job.objects.filter(status__in=Job.OPEN).exclude(pk=job.pk).filter(
        Q(priority__gt=job.priority) | Q(priority=job.priority, created_at__lt=job.created_at)).count()
