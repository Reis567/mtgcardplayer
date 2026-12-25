"""Aviso de mudanca para as telas abertas, a partir de qualquer fio do processo."""
import asyncio
import logging

from channels.layers import get_channel_layer

log = logging.getLogger('torneio')
_loop = None      # laco de eventos que atende os navegadores (guardado na primeira conexao)


def group(tournament_id):
    return 'torneio_%s' % tournament_id


def remember_loop():
    global _loop
    _loop = asyncio.get_running_loop()


def changed(tournament_id):
    """Cada tela aberta monta e recebe o proprio estado. Sem ninguem conectado, nao faz nada."""
    if _loop is None or _loop.is_closed():
        return
    try:
        asyncio.run_coroutine_threadsafe(
            get_channel_layer().group_send(group(tournament_id), {'type': 'tournament_changed'}), _loop)
    except Exception:
        log.exception('aviso do torneio %s falhou', tournament_id)
