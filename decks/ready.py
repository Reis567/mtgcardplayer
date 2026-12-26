"""PRONTOS: os decks que ja vem montados (Commander de loja e os 60 cartas dos campeonatos mundiais).

As listas viajam com o app em decks/data/prontos.json.gz (fonte: MTGJSON, dado publico) e viram decks
de verdade com `manage.py decks_prontos`, que pode rodar quantas vezes quiser. Cada um e um Deck comum
de um perfil de sistema, marcado por uma linha em ReadyDeck: por isso `Deck.visible()` nao o traz (as
listas do grupo, o sorteio dos bots e os numeros seguem so com os decks do grupo) e `Deck.playable()`,
que e quem confere a escolha na mesa, traz.
"""
import gzip
import hashlib
import json
from datetime import date
from pathlib import Path

from django.contrib import messages
from django.db import transaction
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views import View

from accounts.models import PlayerProfile
from accounts.views import get_current_player
from cards.models import Card

from .limited import deck_colors
from .models import Deck, DeckCard, ReadyDeck

FILE = Path(__file__).parent / 'data' / 'prontos.json.gz'
OWNER = {'slug': 'decks-prontos', 'nickname': 'Decks prontos'}


def owner():
    profile = PlayerProfile.objects.filter(slug=OWNER['slug'], is_bot=True).first()
    return profile or PlayerProfile.objects.create(
        **OWNER, is_bot=True, active=False, is_preset=False, avatar_url='/static/img/bot/medio.svg')


def entries():
    return json.loads(gzip.decompress(FILE.read_bytes()))


def sync(rows=None):
    """Cria ou atualiza os decks prontos. Devolve {'made', 'same', 'missing': [slug, ...]}."""
    rows = entries() if rows is None else rows
    done = {'made': 0, 'same': 0, 'missing': []}
    known = {ready.slug: ready for ready in ReadyDeck.objects.select_related('deck')}
    wanted = set()
    rows = [{**row, 'digest': hashlib.sha1(json.dumps(row, sort_keys=True, ensure_ascii=False).encode()).hexdigest()} for row in rows]
    for row in rows:
        if row['slug'] not in known or known[row['slug']].digest != row['digest']:
            wanted.update(row['commanders'], (pk for pk, _ in row['main'] + row['side']))
    wanted, cards = list(wanted), {}
    for start in range(0, len(wanted), 800):
        cards.update((str(card.scryfall_id), card) for card in Card.objects.filter(scryfall_id__in=wanted[start:start + 800]))
    boss = owner()
    for row in rows:
        ready = known.get(row['slug'])
        if ready is not None and ready.digest == row['digest']:
            done['same'] += 1
            continue
        needed = row['commanders'] + [pk for pk, _ in row['main'] + row['side']]
        if any(pk not in cards for pk in needed):
            done['missing'].append(row['slug'])       # deck pela metade nao entra
            continue
        with transaction.atomic():
            _write(boss, ready, row, cards)
        done['made'] += 1
    return done


def _write(boss, ready, row, cards):
    commanders = [cards[pk] for pk in row['commanders']]
    main = [(cards[pk], quantity) for pk, quantity in row['main']]
    side = [(cards[pk], quantity) for pk, quantity in row['side']]
    deck = ready.deck if ready is not None else Deck(owner=boss)
    deck.name = ('%s (%s)' % (row['name'], row['pilot']) if row['pilot'] else row['name'])[:100]
    deck.format = Deck.COMMANDER if commanders else Deck.LIMITED
    deck.commander = commanders[0] if commanders else None
    deck.partner_commander = commanders[1] if len(commanders) > 1 else None
    if commanders:
        found = set(''.join(card.color_identity or '' for card in commanders).upper())
        deck.color_identity = ''.join(color for color in 'WUBRG' if color in found)
    else:
        deck.color_identity = deck_colors(main)
    deck.raw_decklist = '\n'.join('%d %s' % (quantity, card.name) for card, quantity in main)
    deck.is_valid, deck.validation_errors = True, []       # saiu assim de fabrica: joga assim
    deck.save()
    deck.all_cards.all().delete()
    DeckCard.all_boards.bulk_create(
        [DeckCard(deck=deck, card=card, quantity=quantity, board=board)
         for rows, board in ((main, DeckCard.MAIN), (side, DeckCard.SIDEBOARD)) for card, quantity in rows])
    first = commanders[0] if commanders else main[0][0]
    # Arte dos campeoes: a carta de que o deck mais fala (a primeira citada na descricao), senao a de maior custo
    if not commanders:
        spells = [card for card, _ in main if 'Land' not in (card.type_line or '')]
        named = sorted((card.name not in row['name'], row['note'].find(card.name), card.pk, card)
                       for card in spells if card.name in row['note'] or card.name in row['name'])
        first = named[0][3] if named else max(spells, key=lambda card: (card.cmc or 0, card.pk))
    ReadyDeck.objects.update_or_create(slug=row['slug'], defaults={
        'deck': deck, 'kind': row['kind'], 'released': date.fromisoformat(row['date']), 'set_code': row['set'],
        'set_name': first.set_name if first.set_code == row['set'] else (commanders or [first])[0].set_name,
        'pilot': row['pilot'], 'style': row['style'], 'note': row['note'], 'winner': row['winner'],
        'title': row['name'], 'face': first, 'digest': row['digest']})


def listing(kind):
    """Os decks de um tipo, do mais novo para o mais velho."""
    return ReadyDeck.objects.filter(kind=kind).select_related(
        'face', 'deck__commander', 'deck__partner_commander').order_by('-released', '-winner', 'title')


class ReadyListView(View):
    """Pagina dos Commander de loja: escolher, ver a lista, abrir mesa ou jogar contra bots."""

    def get(self, request):
        decks = list(listing(ReadyDeck.PRECON))
        return render(request, 'decks/ready.html', {
            'decks': decks, 'years': sorted({row.released.year for row in decks}, reverse=True), 'active_page': 'ready'})


class ReadyJsonView(View):
    """Os mesmos decks para a escolha dentro da sala e da partida contra bots."""

    def get(self, request):
        return JsonResponse({'decks': [{
            'id': str(row.deck_id), 'name': row.title, 'commander': row.deck.commander.name,
            'partner': row.deck.partner_commander.name if row.deck.partner_commander_id else '',
            'image': row.face.image_normal or '', 'colors': row.deck.color_identity, 'owner': row.label, 'mine': False, 'store': True,
        } for row in listing(ReadyDeck.PRECON)]})


class ReadyCopyView(View):
    """Copia o deck de loja para os decks do jogador, que dali em diante mexe nele a vontade."""

    def post(self, request, deck_id):
        from .service import store_deck
        player = get_current_player(request)
        if not player:
            return redirect('login')
        ready = get_object_or_404(ReadyDeck.objects.select_related('deck__commander', 'deck__partner_commander'),
                                  deck_id=deck_id, kind=ReadyDeck.PRECON)
        deck, _check = store_deck(player, ready.title, ready.deck.commander, ready.deck.partner_commander,
                                  [(row.card, row.quantity) for row in ready.deck.cards.select_related('card')])
        messages.success(request, 'Pronto: o deck agora é seu. Mude o que quiser, o de loja continua igual.')
        return redirect('deck_detail', deck_id=deck.id)
