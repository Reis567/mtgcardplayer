"""PAGINAS: Teste de mao. Escolhe um deck e ve maos de 7, mulligan do Commander e as compras
seguintes (na pagina, sem servidor), mais um painel de numeros com muitas maos simuladas aqui.

Nada e gravado: e so leitura do deck. Os numeros saem de uma simulacao com semente fixa por
deck (a mesma lista da sempre os mesmos numeros) e ficam guardados na memoria do processo
ate o deck mudar.
"""
import random
import uuid
import zlib

from django.shortcuts import redirect, render
from django.views import View

from accounts.views import get_current_player
from engine.assist.sources import read_card

from .models import Deck, DeckCard
from .views import is_land_card

HANDS = 10000          # maos simuladas por deck
HAND_SIZE = 7
TURNS = 7              # ate que turno o painel acompanha
KEEP_LANDS = (2, 5)    # mao de 7 "jogavel" para o painel: de 2 a 5 terrenos
CURVE_TOP = 7          # custos de 7 para cima ficam na ultima coluna
COLOR_NAMES = {'W': 'Branco', 'U': 'Azul', 'B': 'Preto', 'R': 'Vermelho', 'G': 'Verde'}

_numbers_cache = {}    # (deck id, updated_at) -> numeros
CACHE_KEPT = 60


def land_colors(card, identity):
    """Cores (dentro da identidade do deck) que o terreno gera, pelo texto da carta.

    Usa o leitor de fontes do Auto-Pay (linha inteira reconhecida). O que ele nao reconhece
    cai numa leitura larga, propria desta estatistica: simbolos de cor escritos numa linha
    de "Add", "any color" e busca de terreno basico contam para as cores da identidade.
    """
    found = read_card(card.name, card.type_line or '', card.oracle_text or '', {'identity': identity})
    colors = {symbol for option in found.options for symbol in option.mana}
    text = card.oracle_text or ''
    for line in found.unknown:
        colors.update(symbol for symbol in 'WUBRG' if '{%s}' % symbol in line)
        if 'any color' in line or 'any type' in line:
            colors.update(identity)
    if not colors & set('WUBRG') and 'basic land card' in text and 'earch your library' in text:
        colors.update(identity)
    return ''.join(color for color in 'WUBRG' if color in colors and color in identity)


def deck_library(deck):
    """As cartas da lista principal, uma entrada por copia, como a pagina e a simulacao usam."""
    identity = ''.join(color for color in 'WUBRG' if color in (deck.color_identity or ''))
    library = []
    for row in deck.all_cards.filter(board=DeckCard.MAIN).select_related('card').order_by('card__name'):
        card = row.card
        land = is_land_card(card)
        entry = {
            'id': card.id,
            'name': card.name,
            'img': card.image_normal or card.image_small or '',
            'type': (card.type_line or '').split(' // ')[0],
            'cmc': int(card.cmc or 0),
            'cost': card.mana_cost or '',
            'land': land,
            'colors': land_colors(card, identity) if land else '',
        }
        library.extend(dict(entry) for _ in range(row.quantity))
    return library


def percent(count, total):
    return round(100.0 * count / total, 1) if total else 0.0


def simulate(library, identity, hands=HANDS, seed=0):
    """Muitas maos de um deck -> os numeros do painel.

    Cada rodada embaralha a biblioteca e olha as primeiras 7 + TURNS cartas: a mao inicial
    e uma compra por turno (no Commander todos compram no primeiro turno). Sem mulligan,
    fora o numero que diz quanto o mulligan gratis ajuda.
    """
    size = len(library)
    seen = min(size, HAND_SIZE + TURNS)
    lands = [card['land'] for card in library]
    colors = [card['colors'] for card in library]
    rng = random.Random(seed)
    order = list(range(size))

    opening = [0] * (HAND_SIZE + 1)
    on_curve = [0] * (TURNS + 1)            # [n] = rodadas com n terrenos ou mais ate o turno n
    keepable = keep_after_free = 0
    color_open = dict.fromkeys(identity, 0)
    color_turn3 = dict.fromkeys(identity, 0)
    all_colors = [0] * (TURNS + 1)          # [n] = rodadas com todas as cores ate o turno n
    low, high = KEEP_LANDS

    for _ in range(hands):
        draw = rng.sample(order, seen)
        hand_lands = sum(lands[index] for index in draw[:HAND_SIZE])
        opening[hand_lands] += 1
        good = low <= hand_lands <= high
        keepable += good
        if good:
            keep_after_free += 1
        else:
            again = rng.sample(order, min(size, HAND_SIZE))   # mulligan gratis: outra mao de 7
            keep_after_free += low <= sum(lands[index] for index in again) <= high

        count = hand_lands
        have = set()
        for index in draw[:HAND_SIZE]:
            have.update(colors[index])
        for color in have:
            color_open[color] += 1
        for turn in range(1, TURNS + 1):
            position = HAND_SIZE + turn - 1
            if position < seen:
                index = draw[position]
                count += lands[index]
                have.update(colors[index])
            if count >= turn:
                on_curve[turn] += 1
            if identity and len(have) == len(identity):
                all_colors[turn] += 1
            if turn == 3:
                for color in have:
                    color_turn3[color] += 1

    peak = max(opening) or 1
    return {
        'hands': hands,
        'hands_label': '{:,}'.format(hands).replace(',', '.'),   # 10.000
        'opening': [{'lands': n, 'pct': percent(count, hands), 'bar': round(100.0 * count / peak, 1),
                     'keep': low <= n <= high} for n, count in enumerate(opening)],
        'average_lands': round(sum(n * count for n, count in enumerate(opening)) / hands, 2) if hands else 0,
        'keepable': percent(keepable, hands),
        'keep_after_free': percent(keep_after_free, hands),
        'on_curve': [{'turn': turn, 'pct': percent(on_curve[turn], hands)} for turn in range(1, TURNS + 1)],
        'colors': [{'color': color, 'name': COLOR_NAMES[color], 'sources': sum(1 for entry in colors if color in entry),
                    'opening': percent(color_open[color], hands), 'turn3': percent(color_turn3[color], hands)}
                   for color in identity],
        'all_colors': [{'turn': turn, 'pct': percent(all_colors[turn], hands)} for turn in (2, 3, 4, 5)]
        if len(identity) > 1 else [],
    }


def curve(library):
    """Curva de mana das cartas que nao sao terreno (estatica: vem da lista, nao da simulacao)."""
    spells = [card for card in library if not card['land']]
    buckets = [0] * (CURVE_TOP + 1)
    for card in spells:
        buckets[min(card['cmc'], CURVE_TOP)] += 1
    peak = max(buckets) or 1
    return {
        'bars': [{'cmc': ('%d+' % cost) if cost == CURVE_TOP else str(cost), 'count': count,
                  'bar': round(100.0 * count / peak, 1)} for cost, count in enumerate(buckets)],
        'average': round(sum(card['cmc'] for card in spells) / len(spells), 2) if spells else 0,
        'spells': len(spells),
        'lands': len(library) - len(spells),
    }


def hand_numbers(deck, library):
    """Os numeros do painel para o deck, da memoria se a lista nao mudou."""
    key = (deck.id, deck.updated_at)
    if key in _numbers_cache:
        return _numbers_cache[key]
    identity = ''.join(color for color in 'WUBRG' if color in (deck.color_identity or ''))
    numbers = simulate(library, identity, seed=zlib.crc32(str(deck.id).encode()))
    numbers['curve'] = curve(library)
    if len(_numbers_cache) >= CACHE_KEPT:
        _numbers_cache.clear()
    _numbers_cache[key] = numbers
    return numbers


class HandTestView(View):
    """Ferramentas > Teste de mao."""

    def get(self, request):
        player = get_current_player(request)
        if not player:
            return redirect('login')

        decks = list(Deck.visible().select_related('owner', 'commander').order_by('name'))
        mine = [deck for deck in decks if deck.owner_id == player.id]
        others = [deck for deck in decks if deck.owner_id != player.id and not deck.owner.is_bot]
        context = {'player': player, 'my_decks': mine, 'group_decks': others, 'hand_size': HAND_SIZE,
                   'keep_low': KEEP_LANDS[0], 'keep_high': KEEP_LANDS[1], 'turns': TURNS}

        wanted = (request.GET.get('deck') or '').strip()
        if not wanted:
            return render(request, 'decks/hand_test.html', context)
        try:
            deck = Deck.visible().select_related('owner', 'commander', 'partner_commander').filter(
                id=uuid.UUID(wanted)).first()
        except ValueError:   # endereco com um id que nao e de deck
            deck = None
        if deck is None:
            context['deck_missing'] = True
            return render(request, 'decks/hand_test.html', context)

        library = deck_library(deck)
        context.update({
            'deck': deck,
            'commanders': [card for card in (deck.commander, deck.partner_commander) if card],
            'library_size': len(library),
            'too_small': len(library) < HAND_SIZE,
        })
        if not context['too_small']:
            context['numbers'] = hand_numbers(deck, library)
            context['hand_data'] = {
                'cards': library,
                'hand': HAND_SIZE,
                'commanders': [{'name': card.name, 'img': card.image_normal or card.image_small or ''}
                               for card in context['commanders']],
            }
        return render(request, 'decks/hand_test.html', context)
