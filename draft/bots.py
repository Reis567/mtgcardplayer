"""DRAFT: como o servidor escolhe carta e monta deck (bots, escolha automatica e "montar para mim").

Contas puras sobre Sheet (draft/ratings.py), sem banco. Quem chama so entrega o que aquele lugar
pode ver: a propria pilha, o pacote na mao e os pacotes que ja passaram por ele.
"""
import math
import random
from collections import Counter
from itertools import combinations

from .ratings import COLORS, CREATURE, FIXER, LAND, OTHER, REMOVAL, TRICK

NOISE = {'noob': 14, 'medio': 7, 'bom': 3, 'hard': 1}
PAIRS = [''.join(pair) for pair in combinations(COLORS, 2)]
TRIPLES = [''.join(three) for three in combinations(COLORS, 3)]
DECK_SIZE = 40
SPELLS = 23
SPELLS_NOT_CREATURE = 8        # quantas magicas sem corpo cabem num deck de 40 que ainda ganha batendo


def _pair_odds(pool, seen, progress):
    """Chance de o lugar acabar em cada par de cores: o que ja pegou, mais os sinais do vizinho."""
    signal = dict.fromkeys(COLORS, 0.0)
    for pick_number, sheets in seen:
        if pick_number < 4:
            continue
        # carta boa sobrando tarde = quem passa para mim nao esta nessa cor
        for sheet in sheets:
            if sheet.score > 52 and len(sheet.colors) == 1:
                signal[sheet.colors] += (sheet.score - 52) * min(1.0, pick_number / 8)
    strength = {}
    for pair in PAIRS:
        total = 0.0
        for sheet in pool:
            if sheet.land:
                total += 3 if len([color for color in sheet.makes if color in pair]) == 2 and len(sheet.makes) == 2 else 0
            elif sheet.needs and sheet.castable(pair):
                total += max(0.0, sheet.score - 34)
        strength[pair] = total + 0.35 * sum(signal[color] for color in pair)
    heat = 26 - 18 * progress          # no comeco fica aberto; no fim ja escolheu
    top = max(strength.values())
    odds = {pair: math.exp((value - top) / heat) for pair, value in strength.items()}
    total = sum(odds.values())
    return {pair: value / total for pair, value in odds.items()}


def choose(pool, pack, *, total=45, seen=(), level='', rng=None, for_bot=False):
    """Posicao, em `pack`, da carta que este lugar pega. pool e pack: listas de Sheet."""
    values, _ = _rate(pool, pack, total=total, seen=seen, level=level, rng=rng, for_bot=for_bot)
    return max(range(len(pack)), key=lambda index: (values[index], -index))


COLOR_NAMES = {'W': 'branco', 'U': 'azul', 'B': 'preto', 'R': 'vermelho', 'G': 'verde'}


def color_text(colors):
    names = [COLOR_NAMES[color] for color in COLORS if color in colors]
    return ' e '.join(names) if len(names) < 3 else ', '.join(names[:-1]) + ' e ' + names[-1]


def explain(pool, pack, *, total=45, seen=(), count=3):
    """As `count` melhores do pacote para este lugar: [(posicao, motivo)]. O motivo diz so o que a conta usou."""
    values, look = _rate(pool, pack, total=total, seen=seen)
    order = sorted(range(len(pack)), key=lambda index: (-values[index], index))[:count]
    pair = look['pair']
    settled = look['odds'] >= 0.45 and len(pool) >= 5
    result = []
    for index in order:
        sheet = pack[index]
        why = []
        if sheet.land:
            why.append('terreno que gera as suas duas cores' if settled and sum(color in pair for color in sheet.makes) == 2 else 'terreno, serve a mais de uma cor')
        elif sheet.role == REMOVAL:
            why.append('tira criatura do caminho')
        elif sheet.creature and sheet.score >= 58:
            why.append('criatura forte pelo custo')
        elif sheet.creature and sheet.cmc <= 2 and look['cheap'] < 4 and len(pool) >= 8:
            why.append('criatura barata, e você tem poucas')
        elif sheet.creature and len(pool) >= 15 and look['creatures'] < 15 * len(pool) / total - 1:
            why.append('faltam criaturas na sua pilha')
        elif sheet.creature:
            why.append('criatura com bom corpo' if sheet.score >= 48 else 'criatura para completar o deck')
        elif sheet.score >= 58:
            why.append('carta forte')
        else:
            why.append('a mais útil do que restou' if index == order[0] else 'útil, sem ser essencial')
        if not sheet.land:
            if not sheet.needs:
                why.append('entra em qualquer deck')
            elif settled and sheet.castable(pair):
                why.append(f'combina com {color_text(pair)}, as suas cores mais fortes')
            elif settled:
                why.append('fora das suas cores, mas vale mais que o resto')
        result.append((index, ', '.join(why)))
    return result


def _rate(pool, pack, *, total=45, seen=(), level='', rng=None, for_bot=False):
    """(valor de cada carta do pacote para este lugar, o que a conta viu da pilha)."""
    if not pack:
        raise ValueError('pacote vazio')
    done = len(pool)
    progress = min(1.0, done / max(1.0, total * 0.6))
    odds = _pair_odds(pool, seen, progress)
    best_pair = max(odds, key=odds.get)
    spells = [sheet for sheet in pool if not sheet.land and sheet.castable(best_pair)]
    creatures = sum(1 for sheet in spells if sheet.creature)
    cheap = sum(1 for sheet in spells if sheet.creature and sheet.cmc <= 2)
    heavy = sum(1 for sheet in spells if sheet.cmc >= 5)
    tricks = sum(1 for sheet in spells if sheet.role == TRICK)
    others = len(spells) - creatures      # magicas que nao sao criatura, remocao inclusive
    names = Counter(sheet.name for sheet in pool)
    noise = NOISE.get(level, 0)

    def value(sheet):
        fit = sum(chance for pair, chance in odds.items() if sheet.castable(pair))
        worth = sheet.score
        if sheet.basic:
            worth = 1
        elif sheet.land:
            fit = sum(chance for pair, chance in odds.items() if sum(color in pair for color in sheet.makes) == 2)
            worth = sheet.score if len(sheet.makes) < 2 else 30 + 16 * fit * progress
        else:
            worth -= (8 + 38 * progress) * (1 - fit)
            if progress > 0.35:
                expected = 15 * min(1.0, done / total)
                if sheet.creature:
                    worth += max(-3.0, min(13.0, (expected - creatures) * 2.5))
                    if sheet.cmc <= 2 and cheap < 5 * progress:
                        worth += 3
                else:
                    worth -= 3.5 * max(0.0, others - (3 + SPELLS_NOT_CREATURE * min(1.0, done / total)))
                    worth -= 4 * max(0, names[sheet.name] - 1)
                if sheet.cmc >= 5 and heavy >= 4:
                    worth -= 5 * (heavy - 3)
                if sheet.role == TRICK and tricks >= 2:
                    worth -= 4 * (tricks - 1)
        if for_bot and sheet.bot_ok == 0:
            worth -= 30
        elif for_bot and sheet.bot_ok == 1:
            worth -= 2
        if noise:
            worth += (rng or random).gauss(0, noise)
        return worth

    return [value(sheet) for sheet in pack], {'pair': best_pair, 'odds': odds[best_pair], 'creatures': creatures, 'cheap': cheap}


# ------------------------------------------------------------------ montagem do deck
def _fill(cards, count, for_bot=False, start=()):
    """As `count` melhores de `cards`, olhando curva e criaturas: (escolhidas, nota do conjunto).

    Os limites de remocao, copia repetida e custo 4 valem so no deck de gente. Bot contra bot, com a mesma pilha
    de colecao, a montagem com eles nao ganhou mais jogos: o bot monta sem eles (tests: DeckForBotTests).
    `start`: cartas que ja estao no deck (contam em `count`) e so entram na conta de curva e criaturas.
    """
    left = sorted(cards, key=lambda item: -item[1].score)
    taken, fixed = [], list(start)
    total = 0.0
    creatures = cheap = heavy = tricks = others = fixers = small = bodiless = fours = 0
    names = Counter()
    while fixed or (left and len(taken) < count):
        best, best_value = None, None
        for index, (_, sheet) in enumerate(() if fixed else left):
            value = sheet.score - (25 if for_bot and not sheet.bot_ok else 0)
            if sheet.cmc <= 2 and small >= 9:
                value -= 3 * (small - 8)
            if sheet.creature:
                if creatures < 15:
                    value += 7 if for_bot else 8
                elif creatures >= 17 and not for_bot:
                    value -= 3 * (creatures - 16)
                if sheet.cmc <= 2 and cheap < 5:
                    value += 4
            elif not for_bot:
                # remocao e a melhor carta do pacote, mas dezoito delas nao ganham jogo nenhum
                if bodiless >= SPELLS_NOT_CREATURE:
                    value -= 7 * (bodiless - SPELLS_NOT_CREATURE + 1)
                value -= 5 * max(0, names[sheet.name] - 1)
            if sheet.cmc >= 5 and heavy >= 4:
                value -= 7 * (heavy - 3)
            if 4 <= sheet.cmc < 5 and fours >= 5 and not for_bot:
                value -= 4 * (fours - 4)
            if sheet.role == TRICK and tricks >= 2:
                value -= 7 * (tricks - 1)
            if sheet.role == OTHER and others >= 4:
                value -= 6 * (others - 3)
            if sheet.role == FIXER and fixers >= 2:
                value -= 10 * (fixers - 1)
            if best_value is None or value > best_value:
                best, best_value = index, value
        item = fixed.pop(0) if fixed else left.pop(best)
        sheet = item[1]
        taken.append(item)
        total += best_value or 0
        names[sheet.name] += 1
        creatures += sheet.creature
        bodiless += not sheet.creature
        cheap += sheet.creature and sheet.cmc <= 2
        heavy += sheet.cmc >= 5
        fours += 4 <= sheet.cmc < 5
        small += sheet.cmc <= 2
        tricks += sheet.role == TRICK
        others += sheet.role == OTHER
        fixers += sheet.role == FIXER
    total -= 45 * (count - len(taken)) + (6 * max(0, 11 - creatures) if for_bot else 7 * max(0, 14 - creatures))
    return taken, total


def split_basics(sheets, count, nonbasic=(), minimum=6, main=''):
    """Reparte `count` terrenos basicos pelas cores do deck, contando os que a pilha ja traz."""
    weight = dict.fromkeys(COLORS, 0.0)
    cards = dict.fromkeys(COLORS, 0)
    for sheet in sheets:
        seen = set()
        for need in sheet.needs:
            # hibrido: so conta para as cores principais do deck, meio a meio
            need = ''.join(color for color in need if color in main) or need
            for color in need:
                weight[color] += 1 / len(need)
                seen.add(color)
        for color in seen:
            cards[color] += 1
    used = [color for color in COLORS if cards[color]]
    pure = {need for sheet in sheets for need in sheet.needs if len(need) == 1}
    used = [color for color in used if color in pure] or used[:1] or ['G']
    have = {color: sum(1 for land in nonbasic if color in land.makes) for color in used}
    total = sum(weight[color] for color in used) or 1
    lands = count + len(nonbasic)
    least = {color: minimum if cards[color] >= 5 else (2, 2, 3, 4, 5)[cards[color]] for color in used}
    want = {color: max(least[color], lands * weight[color] / total) for color in used}
    basics = dict.fromkeys(COLORS, 0)
    for _ in range(max(0, count)):
        # primeiro o minimo de cada cor, depois a proporcao dos simbolos
        color = max(used, key=lambda item: (have[item] + basics[item] < least[item], want[item] - have[item] - basics[item], weight[item]))
        basics[color] += 1
    return basics


def best_colors(pool, count=4):
    """Os pares de cores que rendem os melhores decks desta pilha: o mesmo criterio de "Montar para mim"."""
    spells = [item for item in pool if not item[1].land and not item[1].basic]
    rows = []
    for colors in PAIRS:
        cards = [item for item in spells if item[1].castable(colors)]
        taken, value = _fill(cards, SPELLS)
        sheets = [sheet for _, sheet in taken]
        strongest = {}            # sem repetir: duas copias da mesma carta nao dizem nada de novo
        for token, sheet in sorted(taken, key=lambda item: -item[1].score):
            strongest.setdefault(sheet.name, token)
        rows.append((value, {
            'colors': colors, 'playables': len(cards), 'creatures': sum(sheet.creature for sheet in sheets),
            'removal': sum(sheet.role == REMOVAL for sheet in sheets), 'missing': max(0, SPELLS - len(taken)),
            'best': list(strongest.values())[:3]}))
    rows.sort(key=lambda row: -row[0])
    return [dict(row, first=index == 0) for index, (_, row) in enumerate(rows[:count])]


def auto_build(pool, for_bot=False, colors=''):
    """Melhor deck de 40 com a pilha (nas cores pedidas, se houver). pool: [(token, Sheet)].

    Devolve {'main': [tokens], 'basics': {cor: n}, 'colors'}.
    """
    spells = [item for item in pool if not item[1].land and not item[1].basic]
    best, asked = None, colors
    for colors in [colors] if colors else list(COLORS) + PAIRS:
        cards = [item for item in spells if item[1].castable(colors)]
        taken, value = _fill(cards, SPELLS, for_bot)
        if len(colors) == 1:
            value += 12          # uma cor so nunca trava na mana
        if best is None or value > best[1]:
            best = (taken, value, colors)
    taken, value, colors = best
    if len(taken) < SPELLS:       # pilha rala: abre a terceira cor, que e melhor que faltar carta
        for three in TRIPLES:
            cards = [item for item in spells if item[1].castable(three)]
            found, worth = _fill(cards, SPELLS, for_bot)
            if len(found) > len(taken) or (len(found) == len(taken) and worth > value and len(colors) == 3):
                taken, value, colors = found, worth, three
    if len(taken) < SPELLS:
        chosen = {token for token, _ in taken}
        rest = sorted((item for item in spells if item[0] not in chosen and len(set(''.join(item[1].needs)) - set(colors)) <= 1
                       and len(taken) < 20), key=lambda item: -item[1].score)
        taken = taken + rest[:max(0, 20 - len(taken))]
    pool_lands = [item for item in pool if item[1].land and not item[1].basic]
    # quem pediu as cores recebe essas cores: nada de terceira por conta propria
    taken, splash = (taken, '') if asked else _splash(taken, spells, pool_lands, colors)
    deck_colors = colors + splash

    def useful(sheet):
        return sum(color in deck_colors for color in sheet.makes)
    lands = sorted((item for item in pool_lands if useful(item[1]) >= 2 or (splash and splash in item[1].makes)
                    or (item[1].score >= 36 and useful(item[1]) >= 1)), key=lambda item: (-useful(item[1]), -item[1].score))[:6]
    average = sum(item[1].cmc for item in taken) / max(1, len(taken))
    fixers = sum(1 for item in taken if item[1].role == FIXER and item[1].cmc <= 2)
    want = DECK_SIZE - len(taken)
    if want == 17 and average < 2.6 and fixers >= 1:
        extra = [item for item in spells if item not in taken and item[1].castable(deck_colors)]
        if extra:
            taken = taken + [max(extra, key=lambda item: item[1].score)]
            want = 16
    basics = split_basics([item[1] for item in taken], want - len(lands), [item[1] for item in lands],
                          main='' if for_bot else colors)
    return {'main': [token for token, _ in taken] + [token for token, _ in lands], 'basics': basics, 'colors': deck_colors}


def _splash(taken, spells, lands, colors):
    """Troca ate duas cartas fracas por fortes de uma terceira cor, so quando a pilha traz fonte dessa cor."""
    if len(colors) != 2 or len(taken) < SPELLS:
        return taken, ''
    chosen = {token for token, _ in taken}
    best = None
    for color in COLORS:
        if color in colors:
            continue
        sources = sum(1 for _, sheet in lands if color in sheet.makes and (len(sheet.makes) >= 2)) \
            + sum(1 for _, sheet in taken if color in sheet.makes and sheet.castable(colors))
        if sources < 1:
            continue
        options = []
        for item in spells:
            sheet = item[1]
            outside = [need for need in sheet.needs if not any(part in colors for part in need)]
            if item[0] in chosen or len(outside) != 1 or outside[0] != color or sheet.cmc < 3:
                continue
            options.append(item)
        options.sort(key=lambda item: -item[1].score)
        weak = sorted((item for item in taken if item[1].role != REMOVAL and color not in item[1].makes), key=lambda item: item[1].score)
        swaps = [(new, old) for new, old in zip(options[:2], weak) if new[1].score >= old[1].score + (18 if sources == 1 else 13)]
        gain = sum(new[1].score - old[1].score for new, old in swaps)
        if swaps and (best is None or gain > best[0]):
            best = (gain, color, swaps)
    if best is None:
        return taken, ''
    out = {old[0] for _, old in best[2]}
    return [item for item in taken if item[0] not in out] + [new for new, _ in best[2]], best[1]


def complete_build(main, pool):
    """Fecha o deck mantendo tudo o que a pessoa ja separou: completa nas cores que mais aproveitam essas cartas."""
    by_token = dict(pool)
    chosen = [(token, by_token[token]) for token in main if token in by_token]
    spells = [item for item in chosen if not item[1].land]
    lands = [item for item in chosen if item[1].land]
    if len(spells) < SPELLS:
        inside = {token for token, _ in chosen}
        rest = [item for item in pool if item[0] not in inside and not item[1].land and not item[1].basic]
        best = None
        for colors in PAIRS:
            taken, value = _fill([item for item in rest if item[1].castable(colors)], SPELLS, start=spells)
            key = (sum(item[1].castable(colors) for item in spells), value)
            if best is None or key > best[0]:
                best = (key, taken)
        spells = best[1]
    count = max(0, DECK_SIZE - len(spells) - len(lands))
    return {'main': [token for token, _ in spells] + [token for token, _ in lands],
            'basics': split_basics([item[1] for item in spells], count, [item[1] for item in lands])}


def finish_build(main, pool, for_bot=False):
    """Deck que o jogador deixou pela metade quando o tempo acabou: aproveita o que ele separou."""
    by_token = dict(pool)
    chosen = [(token, by_token[token]) for token in main if token in by_token]
    spells = [item for item in chosen if not item[1].land]
    lands = [item for item in chosen if item[1].land]
    if 20 <= len(spells) <= 26:
        count = max(0, DECK_SIZE - len(spells) - len(lands))
        return {'main': [token for token, _ in chosen],
                'basics': split_basics([item[1] for item in spells], count, [item[1] for item in lands])}
    return auto_build(pool, for_bot)
