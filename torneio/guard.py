"""Partida que vale pelo torneio nao some nem termina sem resultado por um botao da mesa."""
from .models import MatchGame

REASON = 'Esta partida vale pelo torneio: para sair dela, desista do jogo na mesa ou abandone o torneio na página dele.'


def block_reason(game):
    """Texto do motivo, ou '' se a partida nao e de um torneio em andamento."""
    if game is None or game.kind != 'draft':
        return ''
    live = MatchGame.objects.filter(game=game, match__round__tournament__status='active').exclude(match__status='done')
    return REASON if live.exists() else ''
