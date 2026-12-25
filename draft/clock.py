"""DRAFT: o relogio ao vivo. Uma tarefa por draft, viva so enquanto ha alguem conectado.

Nada de importante mora aqui: os prazos estao no banco. Se o servidor cair, a primeira tela que
reconectar liga o relogio de novo e service.resume devolve o tempo parado.
"""
import asyncio
import logging

from channels.db import database_sync_to_async

from . import live

log = logging.getLogger('draft')
BEAT = 1.0
_tasks = {}


def ensure(event_id):
    """Liga o relogio deste draft se ele nao estiver ligado neste laco."""
    key = str(event_id)
    loop = asyncio.get_running_loop()
    task = _tasks.get(key)
    if task and not task.done() and task.get_loop() is loop:
        return
    _tasks[key] = loop.create_task(_run(key))


async def _run(event_id):
    from . import service
    paused = True          # o primeiro giro confere quanto tempo o relogio ficou parado
    empty = 0
    try:
        while True:
            if live.online(event_id):
                empty = 0
                try:
                    if paused:
                        await database_sync_to_async(service.resume)(event_id)
                        paused = False
                    await database_sync_to_async(service.tick)(event_id)
                    if not await database_sync_to_async(_running)(event_id):
                        return
                except service.DraftError:
                    return
                except Exception:   # noqa: BLE001 - banco ocupado ou carta estranha: tenta na proxima batida
                    log.exception('relogio do draft %s', event_id)
            else:
                paused = True
                empty += 1
                if empty >= 10:
                    return
            await asyncio.sleep(BEAT)
    finally:
        if _tasks.get(event_id) is asyncio.current_task():
            _tasks.pop(event_id, None)


def _running(event_id):
    from .models import DraftEvent
    return DraftEvent.objects.filter(
        pk=event_id, status__in=(DraftEvent.WAITING, DraftEvent.DRAFTING, DraftEvent.BUILDING)).exists()
