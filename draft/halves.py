"""DRAFT: selado de duas metades. Cada um recebe quatro meios decks prontos, de cores e temas diferentes, e junta dois.

Meio deck: 12 cartas de uma cor so, com curva, criaturas e remocao na medida. Dois deles e 16 terrenos dao 40 cartas:
quem nao quer montar nada escolhe e ja joga. Cada metade vira um "pacote" do lugar (DraftPick.pack_number de 1 a 4);
os nomes ficam em DraftEvent.piles['halves'][lugar].
"""
from collections import Counter

from . import boosters, themes
from .models import DraftCard
from .ratings import COLORS

OFFER = 4
SPELLS = 12
LANDS = 16
NAMES = {
    'flying': 'Guerra no ar', 'small': 'Exército miúdo', 'giants': 'Pesos pesados', 'artifacts': 'Oficina', 'graveyard': 'Cemitério',
    'tokens': 'Fichas em massa', 'counters': 'Crescer sem parar', 'life': 'Ganhar vida', 'enchantments': 'Encantos', 'legends': 'Lendas',
    'spells': 'Feitiçaria',
}
# (papel, custo minimo, custo maximo): a ordem em que a metade e preenchida
PLAN = (('removal', 0, 9), ('creature', 0, 2), ('creature', 0, 2), ('creature', 3, 3), ('creature', 3, 3), ('creature', 4, 4), ('creature', 5, 7),
        ('removal', 0, 9), ('creature', 0, 3), ('', 0, 3), ('', 0, 4), ('', 0, 5))
RARITY = {'common': 1.0, 'uncommon': 0.7, 'rare': 0.35, 'mythic': 0.2}
MOST_RARES = 2
ENOUGH = 10                # cartas do tema nesta cor para a metade levar o nome dele


def on(event):
    return event.mode == 'sealed' and event.config.get('halves') is True


def _shelves(event, rng):
    """{cor: {tema: chaves}}, {cor: linhas}: a base de onde saem todas as metades da mesa."""
    query = boosters.pool_of('general', event.config).filter(colors__in=list(COLORS)).exclude(role='land')
    rows = boosters.read_mixed(boosters.sampled(query, rng, boosters.ALL_RARITIES))
    by_color = {color: [row for row in rows if row.bucket == color] for color in COLORS}
    color_of = {row.key: row.bucket for row in rows}
    shelf = DraftCard.objects.filter(oracle_id__in=list(color_of))
    found = {color: {} for color in COLORS}
    for theme in NAMES:
        for key in map(str, shelf.filter(themes.query(theme)).values_list('oracle_id', flat=True)):
            found[color_of[key]].setdefault(theme, set()).add(key)
    good = {color: {theme: keys for theme, keys in groups.items() if len(keys) >= ENOUGH} for color, groups in found.items()}
    return good, by_color


def half(rows, inside, out, rng):
    """Doze cartas desta cor, puxando para o tema. `out`: copias que ja sairam na mesa."""
    taken, used = [], set()
    for role, low, high in PLAN:
        rares = sum(row.rarity in ('rare', 'mythic') for row in taken)
        fits = [row for row in rows if row.key not in used and (rares < MOST_RARES or row.rarity in ('common', 'uncommon'))]
        options = [row for row in fits if (not role or row.role == role) and low <= row.cmc <= high] \
            or [row for row in fits if row.role == 'creature' and row.cmc <= 5] or fits
        if not options:
            return []
        row = rng.choices(options, [RARITY.get(row.rarity, 1) * row.weight * (6 if row.key in inside else 1) * 0.3 ** out[row.key] for row in options])[0]
        used.add(row.key)
        out[row.key] += 1
        taken.append(row)
    return sorted(taken, key=lambda row: (row.rarity not in ('rare', 'mythic'), row.cmc))


def deal(event, count, rng):
    """[[{'label', 'color', 'theme', 'cards': [ids]} x 4] x count]. NotReady se os filtros deixaram pouca carta."""
    groups, rows = _shelves(event, rng)
    colors = [color for color in COLORS if groups[color] and len(rows[color]) >= SPELLS * 2]
    if len(colors) < OFFER:
        raise boosters.NotReady('Há poucas cartas com esses filtros para montar as metades. Aumente a época ou troque a raridade.')
    out, hands = Counter(), []
    for _ in range(count):
        hand, seen = [], set()
        for color in rng.sample(colors, OFFER):
            names = [theme for theme in groups[color] if theme not in seen] or list(groups[color])
            theme = rng.choice(names)
            seen.add(theme)
            cards = half(rows[color], groups[color][theme], out, rng)
            if len(cards) < SPELLS:
                raise boosters.NotReady('Há poucas cartas com esses filtros para montar as metades. Aumente a época ou troque a raridade.')
            hand.append({'label': NAMES[theme], 'color': color, 'theme': theme, 'cards': [row.id for row in cards]})
        hands.append(hand)
    return hands


def offers(event, position):
    return (event.piles.get('halves') or {}).get(str(position)) or []


def join(event, position, rows, chosen):
    """O deck das metades escolhidas. rows: [(token, numero da metade)]."""
    colors = [offers(event, position)[number - 1]['color'] for number in chosen]
    basics = dict.fromkeys(COLORS, 0)
    for color in colors:
        basics[color] += LANDS // 2
    return {'main': [token for token, number in rows if number in chosen], 'basics': basics, 'halves': list(chosen)}


def best(rows, sheets):
    """As duas metades mais fortes, pela nota das cartas. rows: [(token, numero, id da carta)]."""
    worth = Counter()
    for _, number, pk in rows:
        worth[number] += sheets[pk].score
    return sorted(number for number, _ in worth.most_common(2))
