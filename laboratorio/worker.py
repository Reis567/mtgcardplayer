"""LABORATORIO: o trabalhador. Um processo so, fora do Daphne, que executa a fila (jobs.py).

Cada volta: escolhe um trabalho (prioridade, depois a pessoa atendida ha mais tempo), executa UMA
parte dele e grava. Nenhuma transacao no banco principal fica aberta durante a simulacao: ali so
entram gravacoes de poucas linhas, entre uma parte e outra e no sinal de vida.

Queda no meio (falta de memoria, queda de energia, publicacao): o trabalho volta para a fila ao
subir de novo e a parte interrompida e refeita. Parte que derruba o processo varias vezes seguidas
falha de vez, em vez de prender a fila para sempre.
"""
import hashlib
import logging
import os
import sys
import tempfile
import threading
import time
import traceback
from datetime import timedelta

from django.db import OperationalError, connections, transaction
from django.db.models import F, Max
from django.utils import timezone

from . import jobs
from .models import Job, WorkerStatus
from .sandbox import open_sandbox, rows_for

log = logging.getLogger('laboratorio')

MAX_ATTEMPTS = 4          # a mesma parte comecou e nao terminou: desiste
BEAT_SECONDS = 20         # sinal de vida no banco principal
LOOK_SECONDS = 3          # de quanto em quanto tempo olha se cancelaram
KEEP_DAYS = 14            # trabalhos terminados ficam guardados por estes dias
EXIT_RECYCLE = 0          # memoria passou do limite: sai limpo e o systemd sobe outro
EXIT_STUCK = 70           # parte presa num laco sem fim


def rss_mb():
    """Memoria do processo em MB (0 se o sistema nao disser)."""
    try:
        with open('/proc/self/statm') as handle:
            return int(handle.read().split()[1]) * os.sysconf('SC_PAGE_SIZE') // (1024 * 1024)
    except (OSError, AttributeError, ValueError):
        pass
    if sys.platform != 'win32':
        return 0
    import ctypes
    from ctypes import wintypes

    class Counters(ctypes.Structure):
        _fields_ = [('cb', wintypes.DWORD), ('faults', wintypes.DWORD)] + [
            (name, ctypes.c_size_t) for name in ('peak', 'working', 'a', 'b', 'c', 'd', 'page', 'peak_page')]
    counters = Counters()
    counters.cb = ctypes.sizeof(counters)
    kernel = ctypes.windll.kernel32
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    call = ctypes.windll.psapi.GetProcessMemoryInfo
    call.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD]
    call(kernel.GetCurrentProcess(), ctypes.byref(counters), counters.cb)
    return counters.working // (1024 * 1024)


class Again:
    def __init__(self, state, progress, total):
        self.state, self.progress, self.total = state, progress, total


class Lab:
    """O que o handler recebe: banco a parte, sinal de vida e o jeito de continuar depois."""

    def __init__(self, worker, job, seconds):
        self.worker, self.job, self.seconds = worker, job, seconds
        self.attempt = job.attempts          # 1 na primeira vez que esta parte roda
        self.started = time.process_time()   # limite em tempo de processador: a cota do servidor nao encurta a partida
        self.looked = time.monotonic()
        self._box = None

    def sandbox(self, decks=(), profiles=(), rows=None):
        """Bloco `with` em que o banco 'default' e o de memoria, com estes decks dentro."""
        return self._sandbox(rows_for(decks, profiles) if rows is None else rows)

    def _sandbox(self, rows):
        from contextlib import contextmanager

        @contextmanager
        def block():
            with open_sandbox(rows) as box:
                self._box = box
                try:
                    yield box
                finally:
                    self._box = None
        return block()

    def beat(self, *_ignored):
        """Chame a cada passo. Levanta Cancelled, Interrupted ou TimeLimit (todas jobs.JobStop)."""
        if self.worker.stopping:
            raise jobs.Interrupted()
        if time.process_time() - self.started > self.seconds:
            raise jobs.TimeLimit('passou de %d segundos' % self.seconds)
        now = time.monotonic()
        if now - self.looked < LOOK_SECONDS:
            return
        self.looked = now
        if self._box is None:
            self._look()
        else:
            with self._box.outside():
                self._look()

    def _look(self):
        try:
            self.worker.beat(self.job)
            gone = Job.objects.filter(pk=self.job.pk).values_list('cancel_requested', flat=True).first()
        except OperationalError:         # banco ocupado: olha de novo daqui a pouco
            return
        if gone is None or gone:
            raise jobs.Cancelled()

    def again(self, state=None, progress=None, total=None):
        """Ainda falta: grave este estado e me chame de novo."""
        return Again(self.job.state if state is None else state,
                     self.job.progress if progress is None else progress, self.job.total if total is None else total)


def patient(run, *args, tries=8, **kwargs):
    """Gravacao curta no banco principal; se ele estiver ocupado, espera e tenta de novo."""
    for left in range(tries - 1, -1, -1):
        try:
            return run(*args, **kwargs)
        except OperationalError:
            if not left:
                raise
            time.sleep(1.5)


class Worker:
    def __init__(self, max_rss=0, rest=0.0):
        self.stopping = False
        self.max_rss = max_rss
        self.rest = rest
        self.units = 0
        self.beaten = 0.0
        self.swept = 0.0
        self.deadline = None

    # ---- sinal de vida
    def beat(self, job=None, force=False):
        now = time.monotonic()
        if not force and self.beaten and now - self.beaten < BEAT_SECONDS:
            return
        self.beaten = now
        values = {'beat_at': timezone.now(), 'pid': os.getpid(), 'rss_mb': rss_mb(), 'job': job.pk if job else None,
                  'units_done': self.units}
        if not WorkerStatus.objects.filter(pk=1).update(**values):
            WorkerStatus.objects.create(pk=1, started_at=timezone.now(), **values)

    def start(self):
        """Ao subir: o que estava rodando quando o processo anterior caiu volta para a fila."""
        with transaction.atomic():
            WorkerStatus.objects.filter(pk=1).delete()
            back = Job.objects.filter(status=Job.RUNNING).update(status=Job.QUEUED)
        self.beat(force=True)
        if back:
            log.info('%d trabalho(s) interrompido(s) voltaram para a fila', back)
        return back

    # ---- a fila
    def pick(self):
        """Maior prioridade; empate: a pessoa atendida ha mais tempo; depois o pedido mais antigo dela."""
        now = timezone.now()
        open_jobs = [job for job in Job.objects.filter(status=Job.QUEUED).only(
            'id', 'priority', 'owner_id', 'created_at', 'not_before').order_by('-priority', 'created_at')[:300]
            if job.not_before is None or job.not_before <= now]
        if not open_jobs:
            return None
        top = [job for job in open_jobs if job.priority == open_jobs[0].priority]
        served = dict(Job.objects.filter(owner_id__in={job.owner_id for job in top}).values_list('owner_id').annotate(
            last=Max('last_run_at')).order_by())
        if any(job.owner_id is None for job in top):
            served[None] = Job.objects.filter(owner=None).aggregate(last=Max('last_run_at'))['last']
        chosen = min(top, key=lambda job: (served.get(job.owner_id) is not None,
                                           served.get(job.owner_id) or job.created_at, job.created_at))
        claimed = Job.objects.filter(pk=chosen.pk, status=Job.QUEUED).update(
            status=Job.RUNNING, attempts=F('attempts') + 1, last_run_at=now)
        return Job.objects.get(pk=chosen.pk) if claimed else None

    def run_one(self):
        """Executa uma parte de um trabalho. False se nao havia nada para fazer."""
        job = patient(self.pick)
        if job is None:
            return False
        patient(self.beat, job)
        entry = jobs.handler_for(job.kind)
        if entry is None:
            self.fail(job, None, 'ninguém sabe executar o tipo "%s"' % job.kind)
            return True
        if job.attempts > MAX_ATTEMPTS:
            self.fail(job, entry, job.error or 'interrompido %d vezes seguidas na mesma parte' % MAX_ATTEMPTS)
            return True
        lab = Lab(self, job, entry.seconds)
        # Laco sem fim dentro de um passo nao chega ao lab.beat(): o vigia derruba o processo
        self.deadline = (time.process_time() + entry.seconds * 1.5 + 30, time.monotonic() + entry.seconds * 10 + 300)
        try:
            result = entry.run(job, lab)
        except jobs.Cancelled:
            patient(self.finish, job, Job.CANCELLED)
        except jobs.Interrupted:
            patient(Job.objects.filter(pk=job.pk).update, status=Job.QUEUED, attempts=max(0, job.attempts - 1))
        except (Exception, jobs.TimeLimit) as error:
            text = '%s: %s' % (type(error).__name__, error)
            log.exception('trabalho %s (%s), tentativa %d', job.pk, job.kind, job.attempts)
            if job.attempts >= MAX_ATTEMPTS:
                self.fail(job, entry, text)
            else:
                patient(Job.objects.filter(pk=job.pk).update, status=Job.QUEUED,
                        error=(text + '\n' + traceback.format_exc()[-1500:]),
                        not_before=timezone.now() + timedelta(seconds=5 * 3 ** (job.attempts - 1)))
        else:
            self.units += 1
            if isinstance(result, Again):
                patient(Job.objects.filter(pk=job.pk).update, status=Job.QUEUED, attempts=0, error='', not_before=None,
                        state=result.state, progress=result.progress, total=result.total)
            else:
                patient(self.finish, job, Job.DONE, result=result or {}, progress=F('total'), error='')
        finally:
            self.deadline = None
        # Cancelado entre o ultimo sinal de vida e o fim da parte: nao volta para a fila
        patient(Job.objects.filter(pk=job.pk, status=Job.QUEUED, cancel_requested=True).update,
                status=Job.CANCELLED, finished_at=timezone.now())
        return True

    def finish(self, job, status, **values):
        Job.objects.filter(pk=job.pk).update(status=status, finished_at=timezone.now(), **values)

    def fail(self, job, entry, text):
        log.error('trabalho %s (%s) falhou de vez: %s', job.pk, job.kind, text)
        patient(self.finish, job, Job.FAILED, error=text[:3000])
        if entry is not None and entry.on_fail is not None:
            job.refresh_from_db()
            try:
                entry.on_fail(job)
            except Exception:
                log.exception('aviso de falha do trabalho %s', job.pk)

    # ---- faxina
    def sweep(self):
        now = time.monotonic()
        if self.swept and now - self.swept < 3600:
            return
        self.swept = now
        old = timezone.now() - timedelta(days=KEEP_DAYS)
        Job.objects.filter(status__in=(Job.DONE, Job.FAILED, Job.CANCELLED), finished_at__lt=old).delete()

    # ---- laco principal
    def loop(self, poll=3.0, once=False):
        """once: esvazia a fila e sai (testes e uso a mao)."""
        while not self.stopping:
            worked = False
            try:
                worked = self.run_one()
                if not worked:
                    self.beat()
                    self.sweep()
            except OperationalError as error:       # banco ocupado, ou migracao ainda por rodar
                log.warning('banco indisponivel: %s', error)
                connections['default'].close()
            if self.max_rss and rss_mb() > self.max_rss:
                log.warning('memoria em %d MB (limite %d): reiniciando o processo', rss_mb(), self.max_rss)
                return EXIT_RECYCLE
            if worked:
                if self.rest:
                    time.sleep(self.rest)
                continue
            if once:
                return 0
            for _ in range(max(1, int(poll * 4))):
                if self.stopping:
                    break
                time.sleep(0.25)
        return 0

    def watch(self):
        """Vigia: parte presa muito alem do limite derruba o processo (o systemd sobe outro)."""
        def run():
            while True:
                time.sleep(5)
                deadline = self.deadline
                if deadline is not None and (time.process_time() > deadline[0] or time.monotonic() > deadline[1]):
                    log.critical('parte presa alem do limite: encerrando o processo')
                    os._exit(EXIT_STUCK)
        threading.Thread(target=run, daemon=True, name='vigia').start()


def single_instance(db_name):
    """Trava de arquivo do sistema: um trabalhador por banco. Some sozinha se o processo morrer."""
    mark = hashlib.sha1(os.path.abspath(str(db_name)).encode()).hexdigest()[:12]
    try:
        handle = open(os.path.join(tempfile.gettempdir(), 'newxmage-trabalhador-%s.lock' % mark), 'a+')
    except OSError:                      # o arquivo e de outro usuario: o servico esta (ou esteve) de pe
        return None
    try:
        if sys.platform == 'win32':
            import msvcrt
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        handle.close()
        return None
    return handle
