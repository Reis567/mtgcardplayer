"""PASTAS: o que o jogador marcou para rever, para a pagina do deck e o fim da partida."""
from django import template

from pastas import service

register = template.Library()


@register.simple_tag
def review_of(player, deck):
    """Pasta "Rever" deste jogador para o deck, com as cartas em `items`; None se nao marcou nada."""
    folder = service.review_folder(player, deck)
    if folder is None:
        return None
    folder.items = [row.card for row in folder.rows.select_related('card')]
    return folder if folder.items else None
