"""MEDICO: a lista em numeros, para a simulacao sem oponente que roda no navegador (static/js/medico-sim.js).

A simulacao nao conhece texto de carta: cada uma vira um registro com o que muda o ritmo do deck. O que
ela nao sabe jogar (gatilhos, custos alternativos, rituais, redutores) fica de fora e a pagina diz isso.
"""
import zlib

from cards import leitura

from . import contas

LAND, ROCK, DORK, FETCH, OTHER = 'l', 'r', 'd', 'f', 'o'
VERSION = 1


def slots(cost, identity):
    """Simbolos de cor como mascaras; a cor fora da identidade nao trava (nao ha como pagar de outro jeito)."""
    return [contas.mask_of(color for color in slot if color in identity or color == 'C') for slot in cost.slots]


def entry(item, identity):
    card, cost = item.card, item.cost
    if item.land:
        colors = contas.mask_of(item.colors)
        fetch = 'search your library' in item.whole and 'add' not in item.whole
        makes = leitura.makes(card, identity)[0]
        return {'n': item.short, 'k': LAND, 'm': colors, 'a': 1 if item.basic or fetch else max(1, min(makes, 3)),
                't': 1 if (fetch and 'battlefield tapped' in item.whole) or (not fetch and item.tapped == 'sempre') else 0,
                'x': 1 if fetch else 0, 'u': 1 if item.basic else 0}
    data = {'n': item.short, 'k': OTHER, 'g': cost.generic + (2 if cost.x else 0), 's': slots(cost, identity)}
    amount, colors = leitura.makes(card, identity)
    found = leitura.fetched(item.whole) if 'ramp' in item.roles else 0
    if amount and 'Creature' in item.type_line:
        data.update(k=DORK, a=amount, m=contas.mask_of(colors))
    elif amount:
        data.update(k=ROCK, a=amount, m=contas.mask_of(colors), t=1 if item.whole.count('enters tapped') else 0)
    elif found:
        data.update(k=FETCH, a=found)
    now, steady = leitura.draws(card, item.whole)
    if now:
        data['d'] = now
    if steady:
        data['e'] = steady
    # Resposta espera o alvo: nao entra na curva, so conta como mana bem guardada
    if data['k'] == OTHER and ({'removal', 'wipe', 'protection'} & set(item.roles)) and not (
            'Creature' in item.type_line or 'Planeswalker' in item.type_line) or 'counter target' in item.whole and 'Instant' in item.type_line:
        data['w'] = 1
        data.pop('d', None)
    if item.back_land:
        data['b'] = contas.mask_of(leitura_back(card, identity))
    return data


def leitura_back(card, identity):
    from decks.builder import land_colors
    return land_colors(card.back_face_type_line or 'Land', card.back_face_oracle_text or '', identity)


def build(lista, seed=None):
    """{'cards': [[registro, quantas], ...], 'commanders': [...], 'seed'}: o que a simulacao recebe."""
    cards = [[entry(item, lista.identity), item.qty, item.card.id] for item in lista.items]
    leaders = []
    for card in lista.leaders:
        cost = leitura.cost_of(card)
        leaders.append({'n': card.name.split(' // ')[0].split(',')[0], 'g': cost.generic + (2 if cost.x else 0), 's': slots(cost, lista.identity)})
    return {'v': VERSION, 'cards': cards, 'commanders': leaders,
            'seed': zlib.crc32(str(lista.deck.id).encode()) if seed is None else seed}
