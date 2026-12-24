"""Construtor de deck: escolhe o comandante, sugere, guia a montagem ou entrega a lista pronta."""
import json

from django.db import transaction
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.views import View

from accounts.views import get_current_player, parse_uuid
from cards import commanders, synergy
from cards.commander_archetypes import ARCHETYPES, BY_ID, GROUP_NAMES
from cards.models import Card
from engine.validators import BASIC_LANDS, validate_commander_deck

from .models import Deck, DeckCard

BUDGETS = [('', 'Sem limite de preço'), ('20', 'Até US$ 20 por carta'), ('5', 'Até US$ 5 por carta'), ('1', 'Até US$ 1 por carta')]

# Erros que impedem salvar (a contagem errada so marca o deck como incompleto)
BLOCKING_ERRORS = {'COMMANDER_NOT_FOUND', 'COLOR_IDENTITY_VIOLATION', 'SINGLETON_VIOLATION', 'CARD_NOT_FOUND', 'CARDS_NOT_FOUND'}


def find_commander(value):
    """Comandante do indice pelo id de qualquer impressao ou pelo nome."""
    value = str(value or '').strip()
    if not value:
        return None
    index = commanders.get_index()
    name = value
    if value.isdigit():
        entry = index['by_id'].get(int(value))
        if entry:
            return entry
        name = Card.objects.filter(id=int(value)).values_list('name', flat=True).first() or ''
    for key in (name.lower(), name.split(' // ')[0].lower()):
        entry = index['by_name'].get(key)
        if entry:
            return entry
    return None


def _options(params):
    """Tema, orcamento e Game Changers pedidos pelo navegador."""
    themes = [t for t in (params.get('themes') or '').split(',') if t in BY_ID]
    try:
        budget = float(params.get('budget') or '')
    except ValueError:
        budget = None
    return themes, budget if budget and budget > 0 else None, params.get('gc') != '0'


def make_scorer(commander, params):
    """Scorer pronto, ou None enquanto o indice de sinergia ainda esta sendo montado."""
    index = synergy.get_index()
    if index is None:
        return None
    themes, budget, allow_gc = _options(params)
    if 'themes' not in params:
        themes = [t['id'] for t in synergy.commander_themes(commander) if t['on']]
    return synergy.Scorer(index, commander, themes, budget, allow_gc)


def commander_payload(entry):
    return {
        'id': entry['id'], 'name': entry['name'], 'img': entry['image'] or '',
        'mc': entry['mana_cost'], 'cmc': entry['cmc'], 'tl': entry['type_line'],
        'identity': entry['identity'], 'colorName': entry['color_name'],
    }


def basics_for(entry):
    """Terrenos basicos da identidade do comandante: [{id, name, label, color, img, ...}]."""
    colors = entry['identity']
    names = [(synergy.BASIC_BY_COLOR[c], c) for c in colors] or [('Wastes', '')]
    result = []
    for name, color in names:
        row = Card.objects.filter(name=name, type_line__startswith='Basic').order_by(
            'digital', 'is_variant', '-released_at', 'id').values('id', 'image_normal', 'type_line').first()
        if not row:
            continue
        result.append({
            'id': row['id'], 'name': name, 'label': synergy.BASIC_LABELS[name], 'color': color,
            'img': row['image_normal'] or '', 'mc': '', 'cmc': 0, 'tl': row['type_line'], 'g': 'land',
            'roles': ['land'], 'syn': 0, 'why': [], 'price': None, 'rank': None, 'gc': False, 'basic': True,
        })
    return result


def _fallback_payload(card):
    """Carta fora do indice de sinergia (banida, por exemplo): so o basico para listar."""
    type_line = (card.type_line or '').split(' // ')[0]
    lowered = type_line.lower()
    group = next((g for g in ('land', 'creature', 'planeswalker', 'instant', 'sorcery', 'artifact', 'enchantment')
                  if g in lowered), 'other')
    return {
        'id': card.id, 'name': card.name, 'img': card.image_normal or '', 'mc': card.mana_cost or '',
        'cmc': int(card.cmc or 0), 'tl': type_line, 'g': group, 'roles': ['land'] if group == 'land' else [],
        'syn': 0, 'why': [], 'price': card.price_usd, 'rank': card.edhrec_rank, 'gc': card.game_changer,
        'basic': 'basic' in lowered,
    }


def deck_payload(deck, scorer):
    """Cartas de um deck salvo, no formato que o construtor usa."""
    rows = list(deck.cards.select_related('card'))
    records = synergy.lookup(scorer.index, [dc.card.name for dc in rows]) if scorer else {}
    cards = []
    for deck_card in rows:
        card = deck_card.card
        record = records.get(card.name.lower()) or records.get(card.name.split(' // ')[0].lower())
        if record:
            strength, why = scorer.synergy(record)
            payload = synergy.card_payload(record, {
                'image_normal': card.image_normal, 'mana_cost': card.mana_cost, 'type_line': card.type_line,
            }, strength, why)
            payload['id'] = card.id  # mantem a impressao que o jogador ja tinha
        else:
            payload = _fallback_payload(card)
        payload['qty'] = deck_card.quantity
        cards.append(payload)
    return cards


class DeckBuilderView(View):
    """Pagina do construtor. ?commander=<id ou nome> abre direto no comandante; ?deck=<id> edita um deck."""

    def get(self, request):
        player = get_current_player(request)
        if not player:
            return redirect('login')

        context = {'player': player, 'budgets': BUDGETS}
        deck = None
        deck_id = parse_uuid(request.GET.get('deck'))
        if deck_id:
            deck = Deck.objects.filter(id=deck_id, owner=player, is_archived=False).select_related(
                'commander', 'partner_commander').first()
            if deck is None:
                context['error'] = 'Esse deck não existe ou não é seu.'
            elif deck.partner_commander_id:
                context['error'] = 'Decks com dois comandantes ainda não podem ser editados no construtor.'
                deck = None

        wanted = deck.commander_id if deck else request.GET.get('commander', '')
        entry = find_commander(wanted)
        if wanted and entry is None and 'error' not in context:
            context['error'] = 'Não achei esse comandante. Procure pelo nome abaixo.'
            deck = None

        if entry is None:
            index = commanders.get_index()
            popular = sorted((e for e in index['entries'] if e['position'] and e['image']),
                             key=lambda e: e['position'])[:12]
            context['popular'] = popular
            return render(request, 'decks/deck_builder.html', context)

        themes = synergy.commander_themes(entry)
        scorer = make_scorer(entry, {})
        config = {
            'commander': commander_payload(entry),
            'themes': themes,
            'allThemes': [{'id': a['id'], 'name': a['name'], 'icon': a['icon'], 'desc': a['desc'],
                           'group': GROUP_NAMES.get(a['group'], '')} for a in ARCHETYPES],
            'categories': synergy.CATEGORIES,
            'typeGroups': synergy.TYPE_GROUPS,
            'basics': basics_for(entry),
            'nonbasicLands': synergy.NONBASIC_LANDS.get(len(entry['identity']), 16),
            'deck': None,
            'urls': {
                'suggest': '/decks/builder/api/suggest/', 'auto': '/decks/builder/api/auto/',
                'search': '/decks/builder/api/search/', 'save': '/decks/builder/api/save/',
            },
        }
        if deck:
            config['deck'] = {'id': str(deck.id), 'name': deck.name, 'cards': deck_payload(deck, scorer)}

        context.update({
            'commander': entry,
            'commander_card': Card.objects.filter(id=entry['id']).first(),
            'themes': themes,
            'editing': deck,
            'config': config,
        })
        return render(request, 'decks/deck_builder.html', context)


class BuilderApiView(View):
    """Base das respostas JSON: resolve o comandante e o scorer."""

    def prepare(self, request):
        entry = find_commander(request.GET.get('commander'))
        if entry is None:
            return None, None, JsonResponse({'error': 'Comandante não encontrado.'}, status=404)
        scorer = make_scorer(entry, request.GET)
        if scorer is None:
            return entry, None, JsonResponse({'building': True})
        return entry, scorer, None


class BuilderSuggestView(BuilderApiView):
    def get(self, request):
        entry, scorer, early = self.prepare(request)
        if early:
            return early
        return JsonResponse({'sections': synergy.suggestions(scorer), 'themes': list(scorer.weights)})


class BuilderAutoView(BuilderApiView):
    def get(self, request):
        entry, scorer, early = self.prepare(request)
        if early:
            return early
        picks = synergy.autobuild(scorer, entry['mana_cost'])
        cards = synergy.present(picks)
        quantities = {record[synergy.R_ID]: quantity for record, _, _, quantity in picks}
        for card in cards:
            card['qty'] = quantities.get(card['id'], 1)
        return JsonResponse({'cards': cards})


class BuilderSearchView(BuilderApiView):
    def get(self, request):
        entry, scorer, early = self.prepare(request)
        if early:
            return early
        query = request.GET.get('q', '').strip()
        if len(query) < 2:
            return JsonResponse({'results': []})
        return JsonResponse({'results': synergy.search_cards(scorer, query)})


class BuilderSaveView(View):
    """Grava a lista como um deck do jogador (novo ou, com `deck`, por cima de um dele)."""

    def post(self, request):
        player = get_current_player(request)
        if not player:
            return JsonResponse({'error': 'Escolha um perfil para continuar.'}, status=401)
        try:
            data = json.loads(request.body or b'{}')
        except ValueError:
            return JsonResponse({'error': 'Pedido inválido.'}, status=400)

        entry = find_commander(data.get('commander'))
        if entry is None:
            return JsonResponse({'error': 'Comandante não encontrado.'}, status=400)
        commander = Card.objects.filter(id=entry['id']).first()
        if commander is None:
            return JsonResponse({'error': 'Comandante não encontrado.'}, status=400)

        quantities = {}
        for item in (data.get('cards') or [])[:400]:
            try:
                card_id, quantity = int(item.get('id')), int(item.get('qty', 1))
            except (TypeError, ValueError, AttributeError):
                return JsonResponse({'error': 'Lista de cartas inválida.'}, status=400)
            if quantity > 0:
                quantities[card_id] = min(quantities.get(card_id, 0) + quantity, 99)
        if not quantities:
            return JsonResponse({'error': 'A lista está vazia. Adicione pelo menos uma carta.'}, status=400)

        cards = {card.id: card for card in Card.objects.filter(id__in=quantities)}
        if len(cards) != len(quantities):
            return JsonResponse({'error': 'Alguma carta da lista não existe mais no catálogo. Recarregue a página.'}, status=400)

        banned = [card.name for card in cards.values() if card.commander_legal == 'banned']
        if banned:
            return JsonResponse({'error': 'Carta banida no Commander: %s.' % ', '.join(banned[:5])}, status=400)

        identity = set(entry['identity'])
        outside = [card.name for card in cards.values()
                   if set(c for c in (card.color_identity or '') if c in 'WUBRG') - identity]
        if outside:
            return JsonResponse({'error': 'Fora da identidade de cor do comandante: %s.' % ', '.join(sorted(outside)[:6])}, status=400)

        by_name = {card.name.lower(): card for card in cards.values()}
        by_name[commander.name.lower()] = commander

        def card_lookup(name):
            card = by_name.get(name.lower())
            if not card:
                return None
            return {
                'name': card.name, 'type_line': card.type_line, 'oracle_text': card.oracle_text,
                'color_identity': card.color_identity, 'colors': card.colors,
                'power': card.power, 'oracle_id': card.oracle_id,
            }

        parsed = [(quantity, cards[card_id].name) for card_id, quantity in quantities.items()]
        result = validate_commander_deck(parsed, commander.name, card_lookup)
        # O indice de comandantes ja garante que ele pode comandar (veiculos lendarios, por exemplo)
        errors = [e for e in result.errors if e.code != 'INVALID_COMMANDER']
        blocking = [e.message for e in errors if e.code in BLOCKING_ERRORS]
        if blocking:
            return JsonResponse({'error': ' '.join(blocking[:4])}, status=400)

        name = (str(data.get('name') or '').strip() or commander.name.split(' // ')[0])[:100]
        ordered = sorted(parsed, key=lambda item: (item[1] in BASIC_LANDS, item[1]))
        raw_decklist = '\n'.join('%d %s' % (quantity, card_name) for quantity, card_name in ordered)
        is_valid = not errors

        with transaction.atomic():
            deck = None
            deck_id = parse_uuid(data.get('deck'))
            if deck_id:
                deck = Deck.objects.filter(id=deck_id, owner=player, is_archived=False).first()
                if deck is None:
                    return JsonResponse({'error': 'Esse deck não existe ou não é seu.'}, status=404)
                if deck.commander_id != commander.id and deck.commander.name != commander.name:
                    return JsonResponse({'error': 'O comandante do deck não pode ser trocado aqui.'}, status=400)
                deck.name = name
                deck.partner_commander = None
                deck.color_identity = result.color_identity
                deck.raw_decklist = raw_decklist
                deck.is_valid = is_valid
                deck.validation_errors = [e.message for e in errors]
                deck.save()
                deck.cards.all().delete()
            else:
                deck = Deck.objects.create(
                    owner=player, name=name, commander=commander, color_identity=result.color_identity,
                    raw_decklist=raw_decklist, is_valid=is_valid,
                    validation_errors=[e.message for e in errors],
                )
            DeckCard.objects.bulk_create([
                DeckCard(deck=deck, card_id=card_id, quantity=quantity) for card_id, quantity in quantities.items()
            ])

        return JsonResponse({'url': '/decks/%s/' % deck.id, 'valid': is_valid, 'count': result.card_count})

