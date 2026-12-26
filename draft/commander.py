"""DRAFT: o draft de Commander. Pacotes de 20 com lendas e mana, deck de 60 com o comandante, e no fim uma mesa so.

O que muda para o draft comum: cada pacote ganha tres criaturas lendarias e duas cartas de mana, leva-se duas
cartas por vez, o deck obedece a identidade de cor do comandante e todos jogam a mesma partida (draft/pod.py).
"""
from django.db.models import Q

from cards.models import Card

from .bots import WIDE, _fill, split_basics
from .models import DraftCard
from .ratings import COLORS

DECK = 60                  # com o comandante
SPELLS = 35
LANDS_FROM_POOL = 10
LEGENDS, MANA = 3, 2       # a mais em cada pacote
MAX_SEATS = 6              # o que a mesa de Commander comporta
GIFT_PACK = 91             # numero de pacote da lenda dada a quem nao pegou nenhuma


def on(event):
    return event.config.get('commander') is True


def _legends():
    """Criaturas lendarias que valem como comandante. As sem cor ficam de fora: nao ha terreno basico para elas."""
    return DraftCard.objects.filter(usable=True, card__type_line__startswith='Legendary', card__type_line__regex=r'^Legendary [^/]*Creature',
                                    card__commander_legal='legal').exclude(identity='')


def _about(query, event):
    """Do mesmo assunto do draft: epoca, cores, tribos ou colecao."""
    kind, config = event.kind, event.config
    if config.get('from'):
        query = query.filter(year__gte=config['from'], year__lte=config['to'])
    if kind == 'colors':
        for color in COLORS:
            if color not in config['colors']:
                query = query.exclude(identity__contains=color)
    elif kind == 'tribal':
        about = Q()
        for name in config['tribes']:
            about |= Q(tribes__contains=f'|{name}|') | Q(cares__contains=f'|{name}|')
        query = query.filter(about)
    return query


def _of_sets(codes):
    """As lendas das proprias colecoes, na impressao delas."""
    return Card.objects.filter(set_code__in=codes, type_line__startswith='Legendary', type_line__regex=r'^Legendary [^/]*Creature',
                               commander_legal='legal', is_variant=False, digital=False).exclude(color_identity='')


def _sample(query, wanted, event, rng, first=None):
    """`wanted` cartas sem repetir: primeiro as do assunto do draft, depois as da mesma cor ou epoca, depois quaisquer."""
    chosen = []
    near = _about(query, event)
    steps = [near]
    if event.kind == 'colors':          # cor fora do combinado nao entra nem para completar
        pass
    else:
        if event.config.get('from'):
            steps.append(query.filter(year__gte=event.config['from'], year__lte=event.config['to']))
        steps.append(query)
    ids = [step.order_by('id').values_list('card_id', flat=True) for step in steps]
    for found in ([first.order_by('id').values_list('id', flat=True)] if first is not None else []) + ids:
        ids = [pk for pk in found if pk not in chosen]
        chosen += rng.sample(ids, min(len(ids), wanted - len(chosen)))
        if len(chosen) >= wanted:
            break
    while chosen and len(chosen) < wanted:       # catalogo pequeno: repete
        chosen.append(rng.choice(chosen))
    rng.shuffle(chosen)
    return chosen


def extras(event, packs, rng):
    """[[id, ...] x packs]: as cinco cartas a mais de cada pacote. [] se nao ha lenda no catalogo."""
    legends = _sample(_legends(), packs * LEGENDS, event, rng, _of_sets(event.config['sets']) if event.kind == 'set' else None)
    if not legends:
        return []
    mana = _sample(DraftCard.objects.filter(usable=True, card__commander_legal='legal').filter(
        Q(role='fixer', colors='') | Q(role='land', score__gte=43)), packs * MANA, event, rng)
    return [legends[index * LEGENDS:(index + 1) * LEGENDS] + mana[index * MANA:(index + 1) * MANA] for index in range(packs)]


def one_legend(event, rng):
    found = _sample(_legends(), 1, event, rng)
    return found[0] if found else None


def leaders(pool):
    return [item for item in pool if item[1].leader]


def inside(sheet, colors):
    """A carta cabe na identidade de cor do comandante?"""
    return set(sheet.identity) <= set(colors)


def build(pool, for_bot=False, leader='', keep=()):
    """Melhor deck de 60 da pilha: {'commander', 'main': [tokens], 'basics', 'colors'}.

    leader: so com este comandante. keep: o que a pessoa separou e fica (o que nao cabe nas cores sai).
    """
    options = [item for item in leaders(pool) if not leader or item[0] == leader]
    best = None
    for token, sheet in options:
        colors = sheet.identity
        fits = [item for item in pool if item[0] != token and not item[1].basic and inside(item[1], colors)]
        spells = [item for item in fits if not item[1].land]
        start = [item for item in spells if item[0] in keep]
        taken, value = _fill([item for item in spells if item[0] not in keep], max(SPELLS, len(start)), for_bot, start, scale=SPELLS / 23)
        value += 0.8 * sheet.score - WIDE.get(len(colors), 0) + 4 * sum(item[0] in keep for item in fits)
        if best is None or value > best[0]:
            best = (value, token, colors, taken, [item for item in fits if item[1].land])
    if best is None:
        return {'commander': '', 'main': [], 'basics': dict.fromkeys(COLORS, 0), 'colors': ''}
    _, token, colors, taken, lands = best

    def useful(sheet):
        return sum(color in colors for color in sheet.makes)
    mine = [item for item in lands if item[0] in keep]
    lands = mine + sorted((item for item in lands if item not in mine and useful(item[1]) >= min(2, len(colors))),
                          key=lambda item: (-useful(item[1]), -item[1].score))[:max(0, LANDS_FROM_POOL - len(mine))]
    split = split_basics([item[1] for item in taken], max(0, DECK - 1 - len(taken) - len(lands)), [item[1] for item in lands], main=colors)
    basics = {color: amount if color in colors else 0 for color, amount in split.items()}
    basics[colors[0]] += sum(split.values()) - sum(basics.values())          # basico fora da identidade nao vale
    return {'commander': token, 'main': [item[0] for item in taken + lands], 'basics': basics, 'colors': colors}


def finish(built, pool, for_bot=False):
    """O deck que ficou pela metade: fica o comandante escolhido e o que ja estava separado."""
    chosen = built.get('commander') or ''
    main = [token for token in built.get('main', []) if token != chosen]
    return build(pool, for_bot, chosen, main if len(main) <= SPELLS + LANDS_FROM_POOL else main[:SPELLS])


def problems(built, pool):
    """O que falta para o deck valer, em frases."""
    sheets = dict(pool)
    leader = sheets.get(built.get('commander') or '')
    if leader is None:
        return ['Escolha o comandante: uma criatura lendária da sua pilha.']
    out = []
    wrong = [sheets[token].name.split(' // ')[0] for token in built.get('main', []) if token in sheets and not inside(sheets[token], leader.identity)]
    if wrong:
        out.append(f'Fora das cores do comandante: {", ".join(wrong[:4])}{" e outras" if len(wrong) > 4 else ""}.')
    if any(amount and color not in leader.identity for color, amount in built.get('basics', {}).items()):
        out.append('Há terreno básico fora das cores do comandante.')
    missing = DECK - 1 - len(built.get('main', [])) - sum(built.get('basics', {}).values())
    if missing > 0:
        out.append(f'{"Falta 1 carta" if missing == 1 else f"Faltam {missing} cartas"}: o deck precisa de {DECK}, contando o comandante.')
    return out
