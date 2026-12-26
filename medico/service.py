"""MEDICO: aplicar a receita no deck. So o dono, uma troca ou as marcadas juntas, e com desfazer.

Nada aqui decide troca: quem manda e a pessoa. A lista das trocas feitas fica na sessao dela
(sem tabela nova), so para o desfazer; trocar de aparelho nao mexe no deck, so perde o botao.
"""
import uuid

from django.db import transaction
from django.utils import timezone

from cards.models import Card
from decks.models import Deck, DeckCard
from decks.service import DeckError, card_info, check_cards, copy_limit, fold, legal_status, store_deck
from decks.versions import keep_before

SESSION = 'medico'
KEEP_DECKS = 6          # decks com desfazer guardado na sessao
KEEP_SWAPS = 40         # trocas por deck
MOST = 40               # trocas num pedido so


class Conflict(DeckError):
    """O deck mudou desde que a pagina abriu."""


def key_of(card):
    return card.oracle_id or fold(card.name)


def short(card):
    return card.name.split(' // ')[0]


def main_count(deck):
    return sum(deck.cards.values_list('quantity', flat=True))


def _locked(deck_id, player):
    """O deck, ja com a trava de escrita do banco tomada (dois cliques nao se cruzam)."""
    if not Deck.visible().filter(id=deck_id, owner=player).update(updated_at=timezone.now()):
        raise DeckError('Só o dono pode trocar cartas deste deck.')
    return Deck.objects.select_related('commander', 'partner_commander').get(id=deck_id)


def _take(deck, card_id, quantity):
    row = deck.cards.select_related('card').filter(card_id=card_id).first()
    if row is None or row.quantity < quantity:
        raise Conflict('Essa carta não está mais no deck. Recarregue a página.')
    card = row.card
    if row.quantity == quantity:
        row.delete()
    else:
        row.quantity -= quantity
        row.save(update_fields=['quantity'])
    return card


def _put(deck, card, quantity):
    rows = [row for row in deck.cards.select_related('card') if key_of(row.card) == key_of(card)]
    limit = copy_limit(card_info(card))
    if limit is not None and sum(row.quantity for row in rows) + quantity > limit:
        raise Conflict(f'{short(card)} já está no deck. Recarregue a página.')
    # A mesma impressao soma; outra impressao de terreno basico tambem
    row = next((row for row in rows if row.card_id == card.id), rows[0] if rows else None)
    if row is None:
        DeckCard.objects.create(deck=deck, card=card, quantity=quantity)
    else:
        row.quantity += quantity
        row.save(update_fields=['quantity'])
    return row.card if row else card


def _check_new(deck, card):
    """A carta que entra precisa valer neste deck."""
    leaders = [leader for leader in (deck.commander, deck.partner_commander) if leader]
    if key_of(card) in {key_of(leader) for leader in leaders}:
        raise DeckError(f'{short(card)} já é comandante deste deck.')
    if legal_status([card]).get(card.id) in ('banned', 'not_legal'):
        raise DeckError(f'{short(card)} não vale no Commander.')
    identity = set(''.join(leader.color_identity or '' for leader in leaders))
    if {color for color in card.color_identity or '' if color in 'WUBRG'} - identity:
        raise DeckError(f'{short(card)} está fora da identidade de cor do comandante.')


def _save(deck):
    """Confere e grava, como na pagina do deck."""
    rows = list(deck.cards.select_related('card').order_by('card__name'))
    check = check_cards(deck.commander, deck.partner_commander, [(row.card, row.quantity) for row in rows])
    deck.raw_decklist = '\n'.join(f'{row.quantity} {row.card.name}' for row in rows)
    deck.is_valid, deck.validation_errors = check.is_valid, check.messages
    if not check.is_valid:
        from lobby.models import LobbyPlayer
        LobbyPlayer.objects.filter(deck=deck, lobby__status='waiting').update(deck=None, is_ready=False)
    deck.save()
    return check


def swap(deck_id, player, out_id, in_id, quantity=1, count=None):
    """Tira uma carta e poe outra (uma das duas pode faltar). Retorna (registro para o desfazer, Check)."""
    entries, check = swap_many(deck_id, player, [(out_id, in_id, quantity)], count)
    return entries[0], check


def swap_many(deck_id, player, changes, count=None):
    """Aplica [(sai, entra, quantas)] de uma vez: ou entram todas, ou nenhuma. Retorna (registros, Check).

    count: cartas na lista principal quando a pagina abriu; se mudou, a receita ja nao vale.
    """
    if not changes or len(changes) > MOST or not all(out_id or in_id for out_id, in_id, _quantity in changes):
        raise DeckError('Escolha uma troca.')
    if not all(1 <= quantity <= 99 for _out, _in, quantity in changes):
        raise DeckError('Quantidade inválida.')
    entries = []
    with transaction.atomic():
        deck = _locked(deck_id, player)
        if count is not None and main_count(deck) != count:
            raise Conflict('O deck mudou desde que esta página abriu. Recarregue para refazer a receita.')
        keep_before(deck)          # a lista de antes fica em Versoes do deck
        for out_id, in_id, quantity in changes:
            gone = new = None
            if in_id:
                new = Card.objects.filter(id=in_id).first()
                if new is None:
                    raise DeckError('Carta não encontrada.')
                _check_new(deck, new)
            if out_id:
                gone = _take(deck, out_id, quantity)
            if new:
                new = _put(deck, new, quantity)
            entries.append({'id': uuid.uuid4().hex[:12], 'qty': quantity,
                            'out': [str(gone.id), short(gone)] if gone else None, 'in': [str(new.id), short(new)] if new else None})
        check = _save(deck)
    return entries, check


def undo(deck_id, player, entry):
    """Desfaz uma troca. A carta volta mesmo se nao valer hoje: o deck fica como estava."""
    return undo_many(deck_id, player, [entry])


def undo_many(deck_id, player, entries):
    """Desfaz varias, da mais nova para a mais antiga: ou voltam todas, ou nenhuma."""
    with transaction.atomic():
        deck = _locked(deck_id, player)
        for entry in reversed(entries):
            if entry['in']:
                _take(deck, entry['in'][0], entry['qty'])
            if entry['out']:
                card = Card.objects.filter(id=entry['out'][0]).first()
                if card is None:
                    raise Conflict('A carta que saiu não está mais no catálogo.')
                _put(deck, card, entry['qty'])
        return _save(deck)


def copy_deck(deck, player):
    """Uma copia do deck, com as listas laterais, para testar a receita sem mexer no original."""
    base = deck.name[:84]
    names = set(Deck.visible().filter(owner=player).values_list('name', flat=True))
    name, number = f'{base} (médico)', 2
    while name in names:
        name, number = f'{base} (médico {number})', number + 1
    rows = [(row.card, row.quantity) for row in deck.cards.select_related('card')]
    side = [(row.card, row.quantity, row.board) for row in deck.side_cards.select_related('card')]
    copy, _check = store_deck(player, name, deck.commander, deck.partner_commander, rows, side=side)
    return copy


# ---------------------------------------------------------------- a lista do desfazer, na sessao
def done(session, deck_id):
    return list((session.get(SESSION) or {}).get(str(deck_id)) or [])


def remember(session, deck_id, rows):
    kept = dict(session.get(SESSION) or {})
    kept.pop(str(deck_id), None)
    if rows:
        kept[str(deck_id)] = rows[-KEEP_SWAPS:]
    while len(kept) > KEEP_DECKS:
        kept.pop(next(iter(kept)))
    session[SESSION] = kept
