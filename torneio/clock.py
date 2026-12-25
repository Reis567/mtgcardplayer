"""O relogio do torneio: um fio que confere os torneios em andamento.

Quem faz o torneio andar e service.sync, chamado na hora por cada clique e por cada fim de
partida. O relogio cuida do que depende do tempo passar (contagem da proxima rodada, prazo
de ausencia, resposta do trabalhador) e do que ficou para tras num reinicio do servico.
Comeca junto com o servidor (mtg_cards/asgi.py); comandos do manage.py nao o ligam.
"""
import logging
import os
import threading
import time

log = logging.getLogger('torneio')

TICK = 2          # segundos entre olhadas quando ha torneio em andamento
IDLE = 15         # sem torneio nenhum
FULL = 20         # conferencia completa de cada torneio, mesmo sem nada visivel ter mudado

_thread = None
_guard = threading.Lock()
_wake = threading.Event()


def start():
    global _thread
    if os.environ.get('TORNEIO_CLOCK') == '0':
        return
    with _guard:
        if _thread is None or not _thread.is_alive():
            _thread = threading.Thread(target=_run, name='relogio-torneio', daemon=True)
            _thread.start()


def poke():
    """Um torneio acabou de nascer: nao espera a proxima olhada."""
    _wake.set()


def look(memory):
    """Uma olhada em todos os torneios em andamento. Devolve quantos ha."""
    from . import service
    from .models import Tournament
    from game.limited import settle_due
    active = list(Tournament.objects.filter(status='active').values_list('id', flat=True))
    if active:
        settle_due()
    for tid in active:
        try:
            print_now = service.fingerprint(tid)
            seen, at = memory.get(tid, (None, 0))
            if print_now != seen or time.monotonic() - at > FULL or service.overdue(tid):
                service.sync(tid)
                memory[tid] = (service.fingerprint(tid), time.monotonic())
        except Exception:
            log.exception('o torneio %s nao andou nesta olhada', tid)
    for tid in Tournament.objects.filter(status='finished', draft_told=False).values_list('id', flat=True):
        service.tell_draft(tid)
    for tid in set(memory) - set(active):
        memory.pop(tid)
    return len(active)


def _run():
    from django.db import close_old_connections
    memory = {}
    time.sleep(3)      # o servidor termina de subir primeiro
    while True:
        active = 0
        try:
            close_old_connections()
            active = look(memory)
        except Exception:
            log.exception('relogio do torneio')
        _wake.wait(TICK if active else IDLE)
        _wake.clear()
