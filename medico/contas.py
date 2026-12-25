"""MEDICO: as contas de probabilidade, exatas (hipergeometrica), sem simulacao e sem sorteio.

Tudo aqui vale para um baralho embaralhado, sem mulligan e sem compra extra: 7 cartas na mao e uma
compra por turno, inclusive no primeiro (no Commander todos compram). Ate o turno T, 7 + T cartas.
"""
from collections import Counter
from functools import lru_cache
from math import comb

HAND = 7
SURE = 0.9                  # "em 9 de cada 10 vezes": a meta usada para dizer quantas fontes uma carta pede
BITS = {'W': 1, 'U': 2, 'B': 4, 'R': 8, 'G': 16, 'C': 32}


def seen(turn):
    return HAND + turn


def chance(sources, draws, wanted=1, size=99):
    """Chance de ver `wanted` cartas ou mais, de um grupo de `sources`, em `draws` cartas de um baralho de `size`."""
    if size <= 0:
        return 0.0
    sources, draws = max(0, min(sources, size)), min(draws, size)
    miss = sum(comb(sources, got) * comb(size - sources, draws - got) for got in range(min(wanted, draws + 1))
               if draws - got <= size - sources)
    return 1 - miss / comb(size, draws)


def by_turn(sources, turn, wanted=1, size=99):
    return chance(sources, seen(turn), wanted, size)


def mask_of(colors):
    return sum(BITS[color] for color in set(colors))


@lru_cache(maxsize=4096)
def _color_odds(classes, spells, slots, need, draws):
    """(chance de ter `need` terrenos ou mais, chance de ter isso E as cores).

    classes: ((mascara, quantos terrenos), ...); spells: cartas que nao sao terreno; slots: ((mascara, quantos), ...).
    As cores fecham quando, para todo conjunto U de cores, ha terrenos que fazem alguma cor de U em numero
    igual ou maior que o de simbolos que so U paga (teorema de Hall): terreno de duas cores nao conta duas vezes.
    """
    used = 0
    for mask, _count in slots:
        used |= mask
    demands = []
    part = used
    while part:
        wanted = sum(count for mask, count in slots if mask & part == mask)
        if wanted:
            demands.append((part, wanted))
        part = (part - 1) & used
    # So as cores pedidas distinguem os terrenos
    groups = Counter()
    for mask, count in classes:
        groups[mask & used] += count
    size = spells + sum(groups.values())
    draws = min(draws, size)
    # O terreno que faz mais cores primeiro: as exigencias saturam cedo e os estados se juntam. O que nao faz
    # nenhuma das cores entra no fim, so na contagem.
    blank = groups.pop(0, 0)
    states = {(0, (0,) * len(demands)): 1}
    for mask, count in sorted(groups.items(), key=lambda row: -bin(row[0]).count('1')):
        after = {}
        hits = [index for index, (part, _wanted) in enumerate(demands) if mask & part]
        most = max(demands[index][1] for index in hits)
        ways_of = [comb(count, got) for got in range(min(count, draws) + 1)]
        for (lands, have), ways in states.items():
            for got in range(min(count, draws - lands) + 1):
                if got <= most:             # daqui para cima nada mais muda nas exigencias
                    values = list(have)
                    for index in hits:
                        values[index] = min(have[index] + got, demands[index][1])
                    values = tuple(values)
                key = (lands + got, values)
                after[key] = after.get(key, 0) + ways * ways_of[got]
        states = after
    full = tuple(wanted for _part, wanted in demands)
    enough = good = 0
    # Resto da mao: terrenos que nao fazem essas cores e magicas, com terrenos o bastante no total
    rest = {lands: sum(comb(blank, got) * comb(spells, draws - lands - got) for got in range(max(need - lands, 0), min(blank, draws - lands) + 1)
                       if draws - lands - got <= spells) for lands in {lands for lands, _have in states}}
    for (lands, have), ways in states.items():
        ways *= rest[lands]
        enough += ways
        if have == full:
            good += ways
    total = comb(size, draws)
    return enough / total, good / total


def color_odds(classes, spells, slots, need, turn):
    """Chance de as cores fecharem no turno, NAS partidas em que ja ha `need` terrenos. None sem partida assim."""
    if not slots:
        return 1.0
    enough, good = _color_odds(tuple(sorted(classes.items())), spells, tuple(sorted(slots.items())), need, seen(turn))
    return good / enough if enough else None


@lru_cache(maxsize=2048)
def sources_needed(lands, spells, pips, need, turn, sure=SURE):
    """Quantos dos `lands` terrenos precisam fazer a cor para `pips` simbolos dela fecharem no turno, `sure` das vezes."""
    for sources in range(pips, lands + 1):
        odds = color_odds({1: sources, 0: lands - sources}, spells, {1: pips}, need, turn)
        if odds is not None and odds >= sure:
            return sources
    return lands


def wilson(hits, total, z=1.96):
    """Faixa de 95% de uma proporcao pequena: (minimo, maximo)."""
    if not total:
        return 0.0, 1.0
    rate = hits / total
    base = 1 + z * z / total
    middle = (rate + z * z / (2 * total)) / base
    half = z * ((rate * (1 - rate) + z * z / (4 * total)) / total) ** 0.5 / base
    return max(0.0, middle - half), min(1.0, middle + half)


def fisher(a, b, c, d):
    """Teste exato de Fisher, dos dois lados, para a tabela [[a, b], [c, d]]: a chance de a diferenca ser so sorte."""
    rows, cols, total = a + b, a + c, a + b + c + d
    if not total:
        return 1.0

    def ways(value):
        return comb(cols, value) * comb(total - cols, rows - value)
    mine = ways(a)
    low, high = max(0, rows - (total - cols)), min(rows, cols)
    return sum(ways(value) for value in range(low, high + 1) if ways(value) <= mine) / comb(total, rows)
