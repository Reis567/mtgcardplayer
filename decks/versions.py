"""VERSOES: as listas antigas de um deck. Cada edicao guarda sozinha a lista de antes; o dono pode guardar
uma com nome, voltar a qualquer uma e comparar duas no Laboratorio.

lista = {'commander': id, 'partner': id|None, 'cards': [[id, quantidade]], 'side': [[id, quantidade, lista]]}
"""
from datetime import timedelta

from django.contrib import messages
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views import View

from accounts.views import get_current_player
from cards.models import Card

from .models import Deck, DeckCard, DeckVersion

KEEP_AUTO = 20
KEEP_NAMED = 30
SAME_SITTING = timedelta(minutes=30)     # mexer varias vezes seguidas guarda so a lista de antes da primeira


def entry_of(deck):
    side = [[row.card_id, row.quantity, row.board] for row in deck.all_cards.exclude(board=DeckCard.MAIN).order_by('board', 'card_id')]
    return {'commander': deck.commander_id, 'partner': deck.partner_commander_id, 'side': side,
            'cards': [[row.card_id, row.quantity] for row in deck.cards.order_by('card_id')]}


def main_part(entry):
    return entry['commander'], entry['partner'], sorted(map(tuple, entry['cards']))


def keep_before(deck):
    """Chamado antes de trocar as cartas do deck: guarda a lista que esta gravada."""
    saved = Deck.objects.filter(pk=deck.pk).first()
    if saved is None or saved.commander_id is None or saved.format != Deck.COMMANDER:
        return None
    entry = entry_of(saved)
    last = saved.versions.first()
    if not entry['cards'] or (last is not None and main_part(last.entry) == main_part(entry)):
        return None
    recent = saved.versions.filter(auto=True).first()
    if recent is not None and recent.created_at > timezone.now() - SAME_SITTING:
        return None
    made = DeckVersion.objects.create(deck=saved, entry=entry, auto=True)
    old = saved.versions.filter(auto=True).values_list('id', flat=True)[KEEP_AUTO:]
    DeckVersion.objects.filter(id__in=list(old)).delete()
    return made


def lab_entry(version):
    """A lista no formato do Laboratorio (laboratorio.lists.snapshot)."""
    from laboratorio.lists import coverage
    entry, deck = version.entry, version.deck
    cards = Card.objects.in_bulk([pk for pk, _ in entry['cards']] + [pk for pk in (entry['commander'], entry['partner']) if pk])
    heads = [cards[pk] for pk in (entry['commander'], entry['partner']) if pk in cards]
    return {'deck': str(deck.pk), 'name': deck.name, 'owner': deck.owner.nickname, 'commander': entry['commander'], 'partner': entry['partner'],
            'commander_name': ' + '.join(card.name for card in heads), 'identity': deck.color_identity,
            'cards': [row for row in entry['cards'] if row[0] in cards],
            'bot': coverage([(cards[pk], quantity) for pk, quantity in entry['cards'] if pk in cards] + [(card, 1) for card in heads])}


class DeckVersionsView(View):
    def get(self, request, deck_id):
        from laboratorio.lists import changes
        player = get_current_player(request)
        if not player:
            return redirect('login')
        deck = get_object_or_404(Deck.commanders().filter(is_archived=False, commander__isnull=False, ready__isnull=True)
                                 .select_related('owner', 'commander'), pk=deck_id)
        now, rows = entry_of(deck), []
        for version in deck.versions.all():
            came, left = changes(version.entry, now)      # o que entrou e saiu dela ate a de agora
            short = lambda items: [(name.split(' // ')[0], quantity) for name, quantity in items]
            rows.append({'v': version, 'came': short(came), 'left': short(left), 'total': sum(q for _, q in version.entry['cards']) + 1 + bool(version.entry['partner'])})
        return render(request, 'decks/versions.html', {'player': player, 'deck': deck, 'rows': rows, 'is_owner': deck.owner_id == player.id})

    def post(self, request, deck_id):
        player = get_current_player(request)
        if not player:
            return redirect('login')
        deck = get_object_or_404(Deck.commanders(), pk=deck_id, owner=player, is_archived=False, commander__isnull=False, ready__isnull=True)
        action = request.POST.get('action')
        if action == 'save':
            name = ' '.join((request.POST.get('name') or '').split())[:60]
            if not name:
                messages.error(request, 'Dê um nome para a versão.')
            elif deck.versions.filter(auto=False).count() >= KEEP_NAMED:
                messages.error(request, 'Este deck já tem %d versões com nome. Apague alguma antes.' % KEEP_NAMED)
            else:
                DeckVersion.objects.create(deck=deck, name=name, entry=entry_of(deck))
                messages.success(request, 'Versão guardada.')
            return redirect('deck_versions', deck_id=deck.pk)
        version = deck.versions.filter(pk=request.POST.get('version') if str(request.POST.get('version')).isdecimal() else 0).first()
        if version is None:
            messages.error(request, 'Essa versão não existe mais.')
        elif action == 'delete':
            version.delete()
            messages.success(request, 'Versão apagada. O deck não mudou.')
        elif action == 'restore':
            messages.success(request, restore(deck, version))
        return redirect('deck_versions', deck_id=deck.pk)


def restore(deck, version):
    from .service import store_deck
    entry = version.entry
    cards = Card.objects.in_bulk([row[0] for row in entry['cards'] + entry['side']] + [pk for pk in (entry['commander'], entry['partner']) if pk])
    if entry['commander'] not in cards:
        return 'O comandante dessa versão não existe mais no catálogo.'
    lost = sum(1 for row in entry['cards'] if row[0] not in cards)
    with transaction.atomic():
        now = entry_of(deck)
        last = deck.versions.first()
        if main_part(now) != main_part(entry) and (last is None or main_part(last.entry) != main_part(now)):
            DeckVersion.objects.create(deck=deck, entry=now, auto=True)      # da para voltar atras
        store_deck(deck.owner, deck.name, cards[entry['commander']], cards.get(entry['partner']),
                   [(cards[pk], quantity) for pk, quantity in entry['cards'] if pk in cards], deck=deck,
                   side=[(cards[pk], quantity, board) for pk, quantity, board in entry['side'] if pk in cards])
    return 'O deck voltou para essa versão. A lista de antes também ficou guardada.' + (
        ' %d carta(s) não existem mais no catálogo e ficaram de fora.' % lost if lost else '')
