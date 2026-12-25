"""Base de mana calculada: quantos terrenos, quais cores e a chance de ter a cor na hora.

Quantos terrenos: a media dos decks do comandante. `reference_lands` e so uma conta de apoio para
comparar na tela; ela nao muda a lista.

Que cores: para cada magica, a chance de os terrenos que pagam o custo dela trazerem tambem a
cor (hipergeometrica: K simbolos entre os T terrenos em jogo, de L terrenos com S fontes). Os
basicos entram um a um na cor que mais aumenta a soma dessas chances.
"""
import re
from functools import lru_cache
from math import comb

COLORS = 'WUBRG'
_SYMBOL = re.compile(r'\{([^}]+)\}')
_TAPPED = re.compile(r'enters?(?: the battlefield)? tapped', re.I)
_TAPPED_MAYBE = re.compile(r'\bunless\b|\bif you (?:control|don\'t|do not)|you may (?:pay|reveal)|opponents? controls?', re.I)


def pips(cost):
    """{cor: simbolos} de um custo. Hibrido {W/U} ou fireccia {W/P} nao trava ninguem: fica de fora."""
    found = {}
    for symbol in _SYMBOL.findall((cost or '').split(' // ')[0]):
        if symbol in COLORS:
            found[symbol] = found.get(symbol, 0) + 1
    return found


def loose_pips(cost):
    """Simbolos contando os hibridos nas duas cores: para saber de que cor o deck gosta."""
    found = {}
    for symbol in _SYMBOL.findall((cost or '').split(' // ')[0]):
        for color in COLORS:
            if color in symbol.split('/'):
                found[color] = found.get(color, 0) + 1
    return found


def always_tapped(text):
    return bool(_TAPPED.search(text or '')) and not _TAPPED_MAYBE.search(text or '')


@lru_cache(maxsize=60000)
def chance(lands, sources, seen, wanted):
    """Chance de `wanted` fontes ou mais entre `seen` terrenos tirados de `lands`, com `sources` da cor."""
    if wanted <= 0:
        return 1.0
    lands = max(lands, 1)
    sources, seen = min(sources, lands), min(max(seen, wanted), lands)
    miss = sum(comb(sources, got) * comb(lands - sources, seen - got)
               for got in range(min(wanted, sources + 1)) if seen - got <= lands - sources)
    return 1 - miss / comb(lands, seen)


def reference_lands(average, cheap, size=99):
    """31,42 + 3,13 x custo medio - 0,28 x (rampas e compras de custo ate 2), para 99 cartas.

    Conta atribuida a Frank Karsten em guias de terceiros (scrollvault.net); o artigo original nao foi
    conferido. Vale como comparacao, nao como regra.
    """
    return (31.42 + 3.13 * average - 0.28 * cheap) * size / 99


# ------------------------------------------------------------- cores de um terreno
_BASIC_TYPE_COLOR = {'Plains': 'W', 'Island': 'U', 'Swamp': 'B', 'Mountain': 'R', 'Forest': 'G'}
_ADD_SENTENCE = re.compile(r'[Aa]dds?\b[^.\n]*')
_ANY_COLOR = re.compile(r'any (?:one )?color|any type|any combination of colors|mana of any', re.I)
_COLOR_SYMBOL = re.compile(r'\{(?:[^{}]*?/)?([WUBRG])(?:/[^{}]*)?\}')
_LAND_SEARCH = re.compile(r'[Ss]earch your library for (?:up to (?:one|two|three) |an? )?([^.]*?) cards?\b')
_MAKES_TYPE = re.compile(r'(?:[Ee]ach|[Aa]ll) lands? (?:is|are) (?:an? )?([A-Z][a-z]+?)s? in addition')


def land_colors(type_line, oracle_text, identity, back_text=''):
    """Cores da identidade que um terreno fornece, fazendo a mana ou buscando o terreno certo.

    "WU" para Hallowed Fountain, todas as cores do deck para Command Tower e para quem
    busca basico, "B" para Urborg (vira Pantano), "" para terreno que so faz incolor.
    `back_text`: o verso de um terreno de duas faces (o jogador escolhe o lado).
    """
    faces = (type_line or '').split(' // ')
    text = oracle_text or ''
    if back_text and len(faces) > 1 and 'Land' in faces[1]:
        text += '\n' + back_text
    colors = {color for name, color in _BASIC_TYPE_COLOR.items() if name in faces[0]}
    for sentence in _ADD_SENTENCE.findall(text):
        colors.update(_COLOR_SYMBOL.findall(sentence))
        if _ANY_COLOR.search(sentence):
            colors.update(identity)
    for wanted in _LAND_SEARCH.findall(text):
        named = {color for name, color in _BASIC_TYPE_COLOR.items() if name in wanted}
        if named:
            colors.update(named)
        elif 'land' in wanted:
            colors.update(identity)
    for named in _MAKES_TYPE.findall(text):
        colors.update(color for name, color in _BASIC_TYPE_COLOR.items() if name.rstrip('s') == named.rstrip('s'))
    return ''.join(color for color in 'WUBRG' if color in colors and color in identity)


def spell_needs(rows):
    """[(custo, {cor: simbolos}, peso)] das magicas; as baratas pesam mais, porque precisam da cor cedo."""
    needs = []
    for cost, cmc, weight in rows:
        colors = pips(cost)
        if colors:
            needs.append((max(int(cmc), sum(colors.values()), 1), colors, weight * (1.5 if cmc <= 2 else 1.2 if cmc == 3 else 1.0)))
    return needs


def castable(needs, lands, sources):
    """Media ponderada da chance de cor de todas as magicas (0 a 1)."""
    total = worth = 0.0
    for turn, colors, weight in needs:
        value = 1.0
        for color, amount in colors.items():
            value *= chance(lands, sources.get(color, 0), turn, amount)
        total += weight
        worth += weight * value
    return worth / total if total else 1.0


def split(needs, identity, lands, sources, amount, wants=None):
    """Quantos basicos de cada cor: {cor: quantidade}. `sources`: o que os outros terrenos ja dao."""
    counts = {color: 0 for color in identity}
    have = {color: sources.get(color, 0) for color in identity}
    if not identity or amount <= 0:
        return counts
    used = [color for color in identity if (wants or {}).get(color)] or list(identity)
    # Um de cada cor usada primeiro: buscar terreno basico so funciona se ele existir
    for color in used:
        if amount > 0 and amount >= len(used) - used.index(color):
            counts[color] += 1
            have[color] += 1
            amount -= 1
    while amount > 0:
        best, best_value = used[0], -1.0
        for color in used:
            have[color] += 1
            # Empate (cor sem magica travada): a cor com mais simbolos por fonte
            value = castable(needs, lands, have) + 1e-6 * (wants or {}).get(color, 0) / have[color]
            have[color] -= 1
            if value > best_value:
                best, best_value = color, value
        counts[best] += 1
        have[best] += 1
        amount -= 1
    return counts


def report(needs, identity, lands, sources):
    """Por cor: fontes, a magica mais exigente e a chance de ter a cor na hora dela."""
    rows = []
    for color in identity:
        asking = [(turn, colors[color]) for turn, colors, _ in needs if color in colors]
        if not asking:
            rows.append({'color': color, 'sources': sources.get(color, 0), 'spells': 0, 'chance': None})
            continue
        values = [chance(lands, sources.get(color, 0), turn, amount) for turn, amount in asking]
        hard = min(asking, key=lambda ask: chance(lands, sources.get(color, 0), ask[0], ask[1]))
        rows.append({
            'color': color, 'sources': sources.get(color, 0), 'spells': len(asking),
            'chance': round(100 * sum(values) / len(values)),
            'hard': {'turn': hard[0], 'pips': hard[1], 'chance': round(100 * min(values))},
        })
    return rows
