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
_polling = {}      # {(evento, jogador): ultimo pedido} de quem esta sem canal ao vivo e busca o estado por HTTP
POLL_ALIVE = 12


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


def seen(event_id, player_id):
    """A tela sem canal ao vivo pediu o estado: a pessoa esta aqui, so que por outro caminho."""
    key = (str(event_id), str(player_id))
    now = time.time()
    with _guard:
        _polling[key] = now
        _gone.pop(key, None)
        if len(_polling) > 500:
            for old in [item for item, moment in _polling.items() if now - moment > POLL_ALIVE]:
                del _polling[old]


def _present(event_id, player_id):
    return player_id in _rooms.get(event_id, {}).values() or time.time() - _polling.get((event_id, player_id), 0) < POLL_ALIVE


def online(event_id):
    event_id, now = str(event_id), time.time()
    with _guard:
        found = {player for player in _rooms.get(event_id, {}).values() if player}
        return found | {player for (event, player), moment in _polling.items() if event == event_id and now - moment < POLL_ALIVE}


def has_clock(event_id):
    """Ha canal ao vivo aberto? Sem nenhum, quem anda o relogio e o proprio pedido por HTTP."""
    with _guard:
        return bool(_rooms.get(str(event_id)))


def away_seconds(event_id, player_id):
    """Ha quanto tempo este jogador esta sem conexao (0 se conectado).

    Quem este processo nunca viu conta da primeira vez que perguntam por ele: um servidor que esta no ar ha
    dias nao pode concluir que alguem que ainda nao abriu a tela esta fora ha dias.
    """
    event_id, player_id = str(event_id), str(player_id)
    with _guard:
        if _present(event_id, player_id):
            return 0
        now = time.time()
        return now - _gone.setdefault((event_id, player_id), now)


def _consumers(event_id, player_id=None):
    with _guard:
        room = _rooms.get(str(event_id), {})
        return [consumer for consumer, player in room.items() if player_id is None or player == str(player_id)]


def notify(event_id, player_id=None):
    """Pede a cada tela aberta deste draft (ou so as de um jogador) que busque o proprio estado de novo."""
    for consumer in _consumers(event_id, player_id):
        try:
            consumer.loop.call_soon_threadsafe(consumer.mark_dirty)
        except RuntimeError:      # laco ja fechado
            pass


def whisper(event_id, player_id, message):
    """Manda um recado direto para as telas de um jogador. Devolve se havia alguma aberta."""
    consumers = _consumers(event_id, player_id)
    for consumer in consumers:
        try:
            consumer.loop.call_soon_threadsafe(consumer.tell, message)
        except RuntimeError:
            pass
    return bool(consumers)
