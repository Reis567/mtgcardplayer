"""Quem esta com o torneio (ou com a mesa dele) aberto agora.

Vive na memoria do processo que atende os navegadores. Depois de um reinicio ninguem conta
como ausente ate dar tempo de voltar: o relogio da ausencia comeca quando o processo subiu.
"""
import threading
import time

from django.utils import timezone

BOOT = timezone.now()
SILENCE_SECONDS = 100     # conexao que nao da sinal por esse tempo conta como caida (aba no fundo avisa 1 vez por minuto)

_guard = threading.Lock()
_conns = {}               # conexao -> [torneio, perfil, ultimo sinal]


def join(conn, tournament_id, player_id):
    with _guard:
        _conns[conn] = [str(tournament_id), str(player_id), time.monotonic()]


def beat(conn):
    with _guard:
        if conn in _conns:
            _conns[conn][2] = time.monotonic()


def leave(conn):
    with _guard:
        _conns.pop(conn, None)


def online(tournament_id):
    """Perfis (str) com o torneio aberto."""
    limit = time.monotonic() - SILENCE_SECONDS
    key = str(tournament_id)
    with _guard:
        return {player for tid, player, last in _conns.values() if tid == key and last >= limit}


def at_table(game_id, seat):
    """Esta conectado na mesa de jogo?"""
    if not game_id:
        return False
    from realtime.consumers import _presence, _presence_guard
    with _presence_guard:
        entry = _presence.get(str(game_id), {}).get(int(seat))
        return bool(entry and entry['conns'] > 0)


def away_since(entrant):
    """Desde quando o participante esta sumido, pelo que ficou gravado (nunca antes de o processo subir)."""
    return max(entrant.last_seen or BOOT, BOOT)
