"""LABORATORIO: em que turno sai. Sorteia milhares de comecos de partida e ve em que turno as cartas escolhidas
ja apareceram, com e sem os tutores do deck.

Regras da conta: uma compra por turno (no Commander todos compram no primeiro), a primeira troca de mao e gratis
(guarda com 2 a 5 terrenos) e um tutor vale a carta que falta a partir do turno igual ao custo dele. Pagar a mana
das cartas nao entra na conta: aqui e so ter na mao.
"""
import random
import re
import zlib

from cards.models import Card

TURNS = 15
TRIALS = 5000
MOST = 4
SEARCH = re.compile(r'search(?:es)? (?:your|their) library(?: and/or graveyard)? for ([^.]*?)(?:\.|, reveal|, put| and put|$)', re.I)
FILLER = {'a', 'an', 'up', 'to', 'one', 'two', 'three', 'x', 'card', 'cards', 'that', 'other', 'different', 'names', 'with', 'and', 'any', 'number', 'of', 'the', ''}
COLORS = {'white': 'W', 'blue': 'U', 'black': 'B', 'red': 'R', 'green': 'G'}
PAID_X = re.compile(r'with mana value x or less', re.I)
LIMIT = re.compile(r'with mana value (\d+)( or less| or greater)?', re.I)


def finds(tutor, card):
    """O texto do tutor alcanca esta carta? Na duvida (palavra que a conta nao conhece), nao."""
    text = tutor.oracle_text or ''
    for match in SEARCH.finditer(text):
        after = text[match.start():match.start() + 260].lower()
        if 'into your graveyard' in after.split('.')[0]:
            continue
        what = match.group(1).lower()
        if 'same mana value as this' in what:
            if card.cmc == tutor.cmc:
                return True
            continue
        if ' named ' in what:
            if (card.name.split(' // ')[0].lower()) in what:
                return True
            continue
        limit = LIMIT.search(what)
        if limit:
            value, way = int(limit.group(1)), (limit.group(2) or '').strip()
            if not (card.cmc <= value if way == 'or less' else card.cmc >= value if way == 'or greater' else card.cmc == value):
                continue
            what = LIMIT.sub('', what)
        what = PAID_X.sub('', what)          # Green Sun's Zenith: alcanca qualquer custo, pagando o X (ver `price`)
        if 'mana value' in what or 'mana cost' in what or 'power' in what or 'toughness' in what:
            continue
        kinds = (card.type_line or '').lower().replace('—', ' ').split()
        for option in re.split(r',| and/or | or ', what):
            words = [word for word in re.split(r'[^a-zà-ú\-]+', option) if word not in FILLER]
            if all((COLORS[word] in (card.colors or '')) if word in COLORS else word in kinds for word in words):
                return True
    return False


def price(tutor, reached):
    """Turno a partir do qual o tutor vale: o custo dele, mais o X quando o X e o custo da carta buscada."""
    x = max(int(card.cmc or 0) for card in reached) if PAID_X.search(tutor.oracle_text or '') else 0
    return max(1, int(tutor.cmc or 0) + x)


def draw(deck, wanted, tutors, rng, extra, turns=TURNS, trials=TRIALS):
    """Fracao das partidas em que tudo o que se quer ja apareceu ate cada turno: [mao inicial, turno 1, ...]."""
    size, need = len(deck), len(wanted)
    order, seen = list(range(size)), min(size, 7 + turns * (1 + extra))
    counts = [0] * (turns + 1)
    lands = [card['land'] for card in deck]
    place = {}
    for index, card in enumerate(deck):
        if card['id'] in wanted and card['id'] not in place.values():
            place[index] = card['id']
    helpers = {index: tutors[card['id']] for index, card in enumerate(deck) if card['id'] in tutors and index not in place}
    for _ in range(trials):
        cards = rng.sample(order, seen)
        if not 2 <= sum(lands[index] for index in cards[:7]) <= 5:
            cards = rng.sample(order, seen)
        have, ready, spot = set(), [], 0
        for turn in range(turns + 1):
            until = min(seen, 7 + turn * (1 + extra))
            while spot < until:
                index = cards[spot]
                if index in place:
                    have.add(place[index])
                elif index in helpers:
                    ready.append(helpers[index])
                spot += 1
            missing = [pk for pk in wanted if pk not in have]
            if not missing or (len(ready) >= len(missing) and _cover(missing, [reach for cost, reach in ready if cost <= turn])):
                for later in range(turn, turns + 1):
                    counts[later] += 1
                break
    return [round(100.0 * count / trials, 1) for count in counts] if need else []


def _cover(missing, reaches):
    """Cada carta que falta com um tutor so dela (sao no maximo 4: tenta tudo)."""
    if not missing:
        return True
    return any(missing[0] in reach and _cover(missing[1:], reaches[:i] + reaches[i + 1:]) for i, reach in enumerate(reaches))


def first_at(line, share):
    return next((turn for turn, pct in enumerate(line) if pct >= share), None)


def study(deck, ids, extra=0):
    """Tudo o que a pagina mostra para estas cartas deste deck."""
    rows = list(deck.cards.select_related('card'))
    names = {row.card_id: row.card for row in rows}
    wanted = [pk for pk in dict.fromkeys(ids) if pk in names][:MOST]
    if not wanted:
        return None
    cards = [names[pk] for pk in wanted]
    copies = [{'id': row.card_id, 'land': 'Land' in (row.card.type_line or '').split(' // ')[0]} for row in rows for _ in range(row.quantity)]
    tutors = {}
    for row in rows:
        reach = {card.id for card in cards if card.id != row.card_id and finds(row.card, card)}
        if reach and row.card_id not in wanted:
            tutors[row.card_id] = (price(row.card, [card for card in cards if card.id in reach]), reach)
    seed = zlib.crc32(repr((str(deck.pk), sorted(wanted), extra)).encode())
    alone = draw(copies, wanted, {}, random.Random(seed), extra)
    line = draw(copies, wanted, tutors, random.Random(seed), extra) if tutors else alone
    # E com mais um tutor de tudo, custo 2, no lugar de uma carta qualquer que nao seja terreno, tutor nem escolhida?
    more, spare = None, next((i for i, card in enumerate(copies) if not card['land'] and card['id'] not in wanted and card['id'] not in tutors), None)
    if spare is not None:
        packed = list(copies)
        packed[spare] = {'id': 0, 'land': False}
        more = draw(packed, wanted, {**tutors, 0: (2, set(wanted))}, random.Random(seed), extra)
    names_of = lambda pks: [names[pk].name.split(' // ')[0] for pk in pks]
    return {'cards': names_of(wanted), 'line': line, 'alone': alone, 'half': first_at(line, 50), 'most': first_at(line, 80),
            'tutors': [{'name': names[pk].name.split(' // ')[0], 'cost': int(names[pk].cmc or 0), 'all': len(tutors[pk][1]) == len(wanted)} for pk in
                       sorted(tutors, key=lambda pk: (names[pk].cmc or 0, names[pk].name))],
            'more': more, 'more_half': first_at(more, 50) if more else None, 'turns': TURNS, 'trials': '{:,}'.format(TRIALS).replace(',', '.')}
