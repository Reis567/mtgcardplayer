"""MESA-LIMITADA: deck de draft (Deck.format 'limited'), sem comandante.

Guardado na mesma tabela dos decks de Commander, mas fora de tudo o que e do Commander:
`Deck.visible()` e `Deck.commanders()` nunca o trazem. As cartas do sideboard ficam na lista
lateral 'sideboard' do deck.
"""
from django.db import transaction

from .models import Deck, DeckCard

MINIMUM = 40           # cartas no deck principal
MAX_COPIES = 250       # so contra numero absurdo; no draft nao ha limite de copias


class LimitedDeckError(ValueError):
    """O deck nao pode ser gravado; a mensagem e para o jogador."""


def merge(rows):
    """[(Card, quantidade)] com as linhas da mesma carta somadas, na ordem em que vieram."""
    total, cards = {}, {}
    for card, quantity in rows or ():
        quantity = int(quantity)
        if quantity <= 0:
            continue
        cards.setdefault(card.pk, card)
        total[card.pk] = total.get(card.pk, 0) + quantity
    return [(cards[pk], quantity) for pk, quantity in total.items()]


def check_limited(main):
    """Problemas do deck principal, em frases para o jogador ([] = pode jogar).

    main: [(Card, quantidade)]. A regra e uma so: 40 cartas no minimo, sem limite de copias.
    """
    count = sum(quantity for _card, quantity in merge(main))
    if count < MINIMUM:
        missing = MINIMUM - count
        return ['O deck tem %d de %d cartas: %s %d.' % (count, MINIMUM, 'falta' if missing == 1 else 'faltam', missing)]
    return []


def deck_colors(rows):
    """Cores do deck ('WU'): as das cartas que nao sao terreno."""
    found = set()
    for card, _quantity in rows:
        if 'Land' not in (card.type_line or '').split(' // ')[0]:
            found.update(letter for letter in (card.color_identity or '').upper() if letter in 'WUBRG')
    return ''.join(color for color in 'WUBRG' if color in found)


def save_limited_deck(player, name, main, sideboard, deck=None):
    """Grava o deck de draft inteiro (ou nada) e o devolve.

    main, sideboard: [(Card, quantidade)]. Com `deck`, troca o conteudo dele (o mesmo deck serve
    o torneio inteiro: cada troca com o sideboard regrava as duas listas). Deck com menos de 40
    cartas e gravado como pendente (is_valid False, motivos em validation_errors).
    """
    main, sideboard = merge(main), merge(sideboard)
    if any(quantity > MAX_COPIES for _card, quantity in main + sideboard):
        raise LimitedDeckError('Quantidade de cópias inválida.')
    if deck is not None and (not deck.is_limited or deck.owner_id != player.pk):
        raise LimitedDeckError('Este deck não é um deck de draft deste jogador.')
    problems = check_limited(main)
    with transaction.atomic():
        if deck is None:
            deck = Deck(owner=player, format=Deck.LIMITED)
        else:
            deck.all_cards.all().delete()
        deck.name = (name or '').strip()[:100] or 'Deck de draft'
        deck.commander = deck.partner_commander = None
        deck.color_identity = deck_colors(main)
        deck.raw_decklist = '\n'.join('%d %s' % (quantity, card.name) for card, quantity in main)
        deck.is_valid = not problems
        deck.validation_errors = problems
        deck.save()
        DeckCard.all_boards.bulk_create(
            [DeckCard(deck=deck, card=card, quantity=quantity, board=board)
             for rows, board in ((main, DeckCard.MAIN), (sideboard, DeckCard.SIDEBOARD)) for card, quantity in rows])
    return deck


__all__ = ['MINIMUM', 'LimitedDeckError', 'check_limited', 'deck_colors', 'merge', 'save_limited_deck']
