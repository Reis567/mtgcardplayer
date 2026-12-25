"""O relogio do torneio: um fio que confere os torneios em andamento.

Quem faz o torneio andar e service.sync, chamado na hora por cada clique e por cada fim de
partida. O relogio cuida do que depende do tempo passar (contagem da proxima rodada, prazo
de ausencia, resposta do trabalhador) e do que ficou para tras num reinicio do servico.
Comeca junto com o servidor (mtg_cards/asgi.py); comandos do manage.py nao o ligam.
"""
import logging
import os
import sys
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
    # Nos testes o fio leria e travaria o banco de quem esta sendo testado (realtime/test_origem importa o asgi)
    if os.environ.get('TORNEIO_CLOCK') == '0' or 'test' in sys.argv[1:2]:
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
    from . import live, service
    from .models import Tournament
    from game.limited import settle_due
    active = dict(Tournament.objects.filter(status='active').values_list('id', 'version'))
    if active:
        settle_due()
    for tid, version in active.items():
        try:
            seen, at, told = memory.get(tid, (None, 0, version))
            if version != told:
                live.changed(tid)       # mudou por outro processo (comando do servidor): as telas ainda nao sabem
            if service.fingerprint(tid) != seen or time.monotonic() - at > FULL or service.overdue(tid):
                service.sync(tid)
                seen, at = service.fingerprint(tid), time.monotonic()
            memory[tid] = (seen, at, Tournament.objects.values_list('version', flat=True).get(pk=tid))
        except Exception:
            log.exception('o torneio %s nao andou nesta olhada', tid)
    for tid in Tournament.objects.filter(status='finished', draft_told=False).values_list('id', flat=True):
        service.tell_draft(tid)
    for tid in set(memory) - set(active):
        memory.pop(tid)
        live.changed(tid)               # acabou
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
