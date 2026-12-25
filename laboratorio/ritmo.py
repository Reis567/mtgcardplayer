"""LABORATORIO: Mao e ritmo. O deck joga sozinho, sem oponente, milhares de vezes, no navegador (static/js/laboratorio-ritmo.js).

Daqui sai so a lista pronta para a conta. Cada carta e uma destas:
    land    terreno: gera uma mana das cores em `m`
    source  artefato ou criatura que gera mana (Sol Ring, Llanowar Elves)
    fetch   magica que poe terreno em campo (`f` em campo, `h` na mao)
    spell   o resto: so gasta mana
Cores em bits: W1 U2 B4 R8 G16. `p` traz um numero por simbolo colorido do custo (hibrido tem dois bits).
"""
import re

from decks.hand import land_colors
from engine.assist.sources import read_card

BITS = {'W': 1, 'U': 2, 'B': 4, 'R': 8, 'G': 16}
_SYMBOL = re.compile(r'\{([^}]+)\}')
_SEARCH = re.compile(r'search your library for (up to two|two|up to three|three)?[^.]*\b(?:land|forest|plains|island|swamp|mountain)\b[^.]*onto the battlefield', re.I)
_SIGNET = re.compile(r'\{1\}, \{T\}: Add (\{[WUBRG]\}\{[WUBRG]\})\.')


def mask(colors):
    return sum(BITS[color] for color in set(colors) if color in BITS)


def pips(cost):
    """'{2}{G/W}{W}' -> [17, 1]. Phyrexiano da para pagar com vida: nao exige cor."""
    out = []
    for symbol in _SYMBOL.findall((cost or '').split(' // ')[0]):
        parts = symbol.split('/')
        if 'P' not in parts and '2' not in parts and mask(parts):
            out.append(mask(parts))
    return out


def read(card, identity):
    kinds = (card.type_line or '').split(' // ')[0]
    text = (card.oracle_text or '').split(' // ')[0]
    out = {'k': 'spell', 'n': card.name.split(' // ')[0], 'c': int(card.cmc or 0), 'p': pips(card.mana_cost), 'img': card.image_normal or card.image_small or ''}
    found = read_card(card.name, card.type_line or '', card.oracle_text or '', {'identity': identity})
    options = [option for option in found.options if option.mana]
    colors = {symbol for option in options for symbol in option.mana}
    whole = mask(identity)
    if 'Land' in kinds:
        colors = land_colors(card, identity)             # a mesma leitura do Teste de mao (filtros, terrenos basicos)
        if not colors and 'earch your library' in text:
            colors = identity
        tapped = bool(re.search(r'enters(?: the battlefield)? tapped(?! unless)', text)) and ' you may pay ' not in text
        out.update(k='land', m=mask(colors) & whole if whole else 0, a=max((len(option.mana) for option in options), default=1), t=int(tapped))
        return out
    aura = re.search(r'enchanted (?:land|forest) is tapped for mana, [^.]*\badds? an additional (.*)', text, re.I)
    if aura:                                             # Wild Growth, Utopia Sprawl
        out.update(k='source', m=mask(_SYMBOL.findall(aura.group(1))) & whole or whole, a=1, t=0)
        return out
    signet = _SIGNET.search(text)
    if options and ('Artifact' in kinds or 'Creature' in kinds or 'Enchantment' in kinds):
        slow = 'Creature' in kinds or bool(re.search(r'enters(?: the battlefield)? tapped', text))
        out.update(k='source', m=mask(colors) & whole, a=max(len(option.mana) for option in options), t=int(slow))
        return out
    if signet:
        out.update(k='source', m=mask(signet.group(1)) & whole, a=1, t=0)
        return out
    for line in text.split('\n'):
        hit = _SEARCH.search(line)
        # Habilidade com custo (Burnished Hart) ou condicao fica como magica comum; so sacrificar vale (Sakura-Tribe Elder)
        if hit and (':' not in line[:hit.start()] or line.startswith('Sacrifice')) and ', if ' not in line[:hit.start()]:
            many = {'up to two': 2, 'two': 2, 'up to three': 3, 'three': 3}.get((hit.group(1) or '').lower(), 1)
            split = 'into your hand' in line
            out.update(k='fetch', f=1 if split else many, h=many - 1 if split else 0, m=whole, t=int('tapped' in line))
            break
    return out


def deck_data(deck):
    identity = deck.color_identity or ''
    cards = []
    for row in deck.cards.select_related('card').order_by('card__name'):
        cards.append({**read(row.card, identity), 'q': row.quantity})
    basics = [{'k': 'land', 'n': 'Terreno básico', 'c': 0, 'p': [], 'm': BITS[color], 'a': 1, 't': 0} for color in 'WUBRG' if color in identity]
    return {'name': deck.name, 'cards': cards, 'commanders': [read(card, identity) for card in (deck.commander, deck.partner_commander) if card],
            'basics': basics or [{'k': 'land', 'n': 'Terreno básico', 'c': 0, 'p': [], 'm': 0, 'a': 1, 't': 0}], 'identity': identity, 'lands': sum(card['q'] for card in cards if card['k'] == 'land'),
            'ramp': sum(card['q'] for card in cards if card['k'] in ('source', 'fetch')), 'size': sum(card['q'] for card in cards)}
