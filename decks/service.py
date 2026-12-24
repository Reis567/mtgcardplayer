"""Regras de deck usadas pela importação, pelo editor, pelo construtor e pela página do deck."""
from cards.models import Card
from engine.validators import validate_commander_deck

from .models import Deck

# Rótulo curto que aparece ao lado da carta com problema
MARKS = {
    'BANNED_CARD': 'Banida',
    'NOT_LEGAL_CARD': 'Não vale no Commander',
    'COLOR_IDENTITY_VIOLATION': 'Fora da cor',
    'SINGLETON_VIOLATION': 'Cópias demais',
    'INVALID_COMMANDER': 'Não pode comandar',
    'INVALID_PARTNER_COMMANDER': 'Não pode comandar',
}
# Erros que não são falta de carta: o deck está fora das regras, não só incompleto
COUNT_ERRORS = {'INVALID_CARD_COUNT'}


def legal_status(cards):
    """{id da carta: 'legal' | 'banned' | 'not_legal' | ''} no Commander.

    Vale a carta, não a impressão: uma tiragem de colecionador (borda dourada,
    por exemplo) vem como not_legal do Scryfall, mas a carta em si é válida.
    """
    cards = [card for card in cards if card]
    seen = {}
    oracle_ids = {card.oracle_id for card in cards if card.oracle_id}
    names = {card.name for card in cards if not card.oracle_id}
    if oracle_ids:
        rows = Card.objects.filter(oracle_id__in=oracle_ids).order_by().values_list('oracle_id', 'commander_legal').distinct()
        for key, status in rows:
            seen.setdefault(key, set()).add(status)
    if names:
        rows = Card.objects.filter(name__in=names, oracle_id__isnull=True).order_by().values_list('name', 'commander_legal').distinct()
        for key, status in rows:
            seen.setdefault(key, set()).add(status)

    def pick(statuses):
        return next((status for status in ('banned', 'legal', 'not_legal') if status in statuses), '')

    return {card.id: pick(seen.get(card.oracle_id or card.name, ())) for card in cards}


def card_info(card, status=''):
    """Carta no formato que o validador entende."""
    return {
        'name': card.name, 'type_line': card.type_line, 'oracle_text': card.oracle_text,
        'color_identity': card.color_identity, 'colors': card.colors, 'power': card.power,
        'oracle_id': card.oracle_id, 'commander_legal': status,
    }


class Check:
    """Resultado da validação de um deck já com as cartas do catálogo."""

    def __init__(self, result, status):
        self.result = result
        self.status = status                    # id da carta -> legalidade
        self.is_valid = result.is_valid
        self.errors = result.errors
        self.messages = [error.message for error in result.errors]
        self.count = result.card_count
        self.color_identity = result.color_identity
        self.marks = {}                         # nome da carta -> [rótulos]
        for error in result.errors:
            label = MARKS.get(error.code)
            if label and error.card_name:
                labels = self.marks.setdefault(error.card_name, [])
                if label not in labels:
                    labels.append(label)

    @property
    def only_count(self):
        """O único problema é a quantidade de cartas."""
        return bool(self.errors) and all(error.code in COUNT_ERRORS for error in self.errors)


def check_cards(commander, partner, rows):
    """Valida comandante(s) e cartas. rows: [(Card, quantidade)]."""
    cards = [commander, partner] + [card for card, _quantity in rows]
    status = legal_status(cards)
    by_name = {card.name: card_info(card, status.get(card.id, '')) for card in cards if card}
    result = validate_commander_deck(
        [(quantity, card.name) for card, quantity in rows],
        commander.name, by_name.get, partner.name if partner else None,
    )
    return Check(result, status)


def revalidate(deck, deck_cards=None, save=True):
    """Confere o deck de novo com as regras e a lista de banidas de hoje.

    Guarda o resultado quando ele mudou (uma carta que foi banida depois de o
    deck ser salvo, por exemplo). Deck arquivado fica como estava.
    """
    if deck_cards is None:
        deck_cards = list(deck.cards.select_related('card'))
    check = check_cards(deck.commander, deck.partner_commander, [(dc.card, dc.quantity) for dc in deck_cards])
    changed = deck.is_valid != check.is_valid or list(deck.validation_errors or []) != check.messages
    if save and changed and not deck.is_archived:
        # update() para não mexer em updated_at: o deck não foi editado
        Deck.objects.filter(pk=deck.pk).update(is_valid=check.is_valid, validation_errors=check.messages)
        deck.is_valid, deck.validation_errors = check.is_valid, check.messages
    check.changed = changed
    return check
