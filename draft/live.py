"""DRAFT: quem esta conectado e o aviso "mudou" para as telas abertas.

Isto e so presenca (memoria do processo unico): perder num reinicio nao perde nada do draft.
Os avisos vao direto para o laco de cada conexao, entao servem de qualquer thread (pagina HTTP,
servico do torneio, relogio).
"""
import threading
import time

_guard = threading.Lock()
_rooms = {}        # {id do evento: {conexao: id do jogador ou None}}
_gone = {}         # {(evento, jogador): quando caiu}
STARTED = time.time()


def enter(event_id, consumer, player_id):
    with _guard:
        _rooms.setdefault(str(event_id), {})[consumer] = str(player_id) if player_id else None
        _gone.pop((str(event_id), str(player_id)), None)


def exit(event_id, consumer):
    with _guard:
        room = _rooms.get(str(event_id), {})
        player = room.pop(consumer, None)
        if player and player not in room.values():
            _gone[(str(event_id), player)] = time.time()
        if not room:
            _rooms.pop(str(event_id), None)
        if len(_gone) > 5000:
            _gone.clear()


def online(event_id):
    with _guard:
        return {player for player in _rooms.get(str(event_id), {}).values() if player}


def away_seconds(event_id, player_id):
    """Ha quanto tempo este jogador esta sem conexao (0 se conectado). Depois de um reinicio conta do reinicio."""
    with _guard:
        if str(player_id) in _rooms.get(str(event_id), {}).values():
            return 0
        return time.time() - _gone.get((str(event_id), str(player_id)), STARTED)


def notify(event_id):
    """Pede a cada tela aberta deste draft que busque o proprio estado de novo."""
    with _guard:
        consumers = list(_rooms.get(str(event_id), {}))
    for consumer in consumers:
        try:
            consumer.loop.call_soon_threadsafe(consumer.mark_dirty)
        except RuntimeError:      # laco ja fechado
            pass
