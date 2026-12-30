"""DRAFT: os drafts de mesa aberta, um por vez. Nada passa de mao em mao: as cartas ficam no meio e cada um tem a sua vez.

    piles    Draft para dois: tres pilhas abertas. Leva uma inteira; cada uma das tres ganha uma carta do monte.
    winston  Winston, para dois: tres pilhas VIRADAS. Olha uma; leva, ou deixa (ela cresce) e olha a seguinte.
             Deixou as tres: leva a carta de cima do monte, sem ver.
    grid     Grade: nove cartas em tres por tres. Leva uma linha ou uma coluna; o segundo leva outra e a grade troca.
    open     Mesa aberta: um pacote por vez aberto para todos. Uma carta cada, em ida e volta.

DraftEvent.piles guarda tudo. Sempre: 'turn' (lugar da vez), 'number' (vez), 'last' ({'seat', ...} da ultima jogada),
'done' ({'seat', 'number'} do ultimo clique de gente, para o pedido repetido). O resto e de cada jeito. SEGREDO: 'stack',
'packs' e, no winston, 'piles' nunca saem do servidor inteiros; o que cada um ve vem de `view`.
As classes tem a mesma cara de service.Table, para o relogio, a pausa e as saidas funcionarem iguais.
"""
import random
from datetime import timedelta

from . import bots, ratings
from .models import DraftPick, DraftSeat

PILES = 3
GRID = 9
TAKE, PASS = 0, 1                                        # winston
LINES = [[row * 3 + spot for spot in range(3)] for row in range(3)] + [[column + 3 * spot for spot in range(3)] for column in range(3)]
# Quem escolhe em cada grade (duas vezes por grade): todos abrem a grade o mesmo tanto de vezes
GRID_TURNS = {2: (0, 1, 1, 0), 3: (0, 1, 2, 0, 1, 2), 4: (0, 1, 2, 3, 1, 0, 3, 2)}


class Shared:
    """O que os quatro tem em comum: a vez, o prazo, quem joga sozinho e a gravacao."""
    seats_range = (2, 2)

    def __init__(self, event):
        self.event = event
        self.data = event.piles
        self.seats = {seat.position: seat for seat in event.places.select_related('player')}
        self.count = len(self.seats)
        self.dirty_seats = set()
        self.picks = []
        self.touched = False

    @staticmethod
    def instant(seat):
        return seat.player.is_bot or seat.left

    def current(self):
        return self.seats[self.data['turn']]

    # ----- de cada jeito
    @property
    def over(self):
        raise NotImplementedError

    def options(self):
        """Os numeros que valem agora."""
        raise NotImplementedError

    def play(self, seat, index, auto):
        raise NotImplementedError

    def suggest(self, seat):
        raise NotImplementedError

    def forced(self):
        """So resta uma jogada e ela nao muda nada: vai sozinha."""
        return False

    def view(self, position):
        """(o que este lugar ve, ids das cartas citadas)."""
        raise NotImplementedError

    # ----- comum
    def take(self, seat, index, auto):
        number = self.data['number']
        self.play(seat, index, auto)
        if not auto and not seat.player.is_bot:
            self.data['done'] = {'seat': seat.position, 'number': number}
        self.data['number'] = number + 1
        self.touched = True
        seat.pick_deadline, seat.selected = None, ''
        self.dirty_seats.add(seat)

    def keep(self, seat, cards, seen, auto):
        self.picks += [DraftPick(seat=seat, card_id=pk, pack_number=self.data['number'], pick_number=spot, auto=auto, token=tok, seen=seen)
                       for spot, (tok, pk) in enumerate(cards, 1)]

    def rate(self, seat, cards):
        """Quanto cada carta vale para este lugar, com o que ele ja tem."""
        have = list(DraftPick.objects.filter(seat=seat).values_list('card_id', flat=True)) + [row.card_id for row in self.picks if row.seat is seat]
        sheets = ratings.sheets({*have, *cards})
        bot = seat.player.is_bot
        return bots.values([sheets[pk] for pk in have], [sheets[pk] for pk in cards], total=45, level=seat.player.bot_level if bot else '', for_bot=bot)

    def expire(self, now, grace=1.5):
        seat = self.current()
        if self.over or self.instant(seat) or not seat.pick_deadline or seat.pick_deadline + timedelta(seconds=grace) > now:
            return False
        self.take(seat, self.suggest(seat), auto=True)
        seat.missed = min(99, seat.missed + 1)
        if seat.missed >= 3:
            seat.auto = True
        return True

    def settle(self, now):
        from . import service
        while not self.over:
            seat, last = self.current(), self.forced()
            if not (self.instant(seat) or last):
                break
            self.take(seat, self.suggest(seat), auto=seat.left and not last)
        if self.over:
            self.save()
            service._begin_building(self.event, now)
            return
        for seat in self.seats.values():
            if seat is not self.current():
                if seat.pick_deadline:
                    seat.pick_deadline = None
                    self.dirty_seats.add(seat)
            elif seat.pick_deadline is None and self.event.pick_seconds:
                limit = min(self.event.pick_seconds, service.AUTO_SECONDS) if seat.auto else self.event.pick_seconds
                seat.pick_deadline = now + timedelta(seconds=limit)
                self.dirty_seats.add(seat)

    def save(self):
        if self.picks:
            DraftPick.objects.bulk_create(self.picks)
        if self.dirty_seats:
            DraftSeat.objects.bulk_update(self.dirty_seats, ['pick_deadline', 'selected', 'missed', 'auto', 'left', 'notice'])
        if self.touched:
            self.event.save(update_fields=['piles'])
        self.picks, self.dirty_seats, self.touched = [], set(), False


class Piles(Shared):
    @staticmethod
    def deal(rounds, seats, token, rng):
        stack = [[token(), pk] for pk in shuffled(rounds, rng)]
        return {'piles': [[stack.pop()] for _ in range(PILES)], 'stack': stack, 'turn': 0, 'number': 1, 'last': None}

    @property
    def over(self):
        return not any(self.data['piles'])

    def options(self):
        return [index for index, pile in enumerate(self.data['piles']) if pile]

    def forced(self):
        return not self.data['stack'] and len(self.options()) == 1

    def play(self, seat, index, auto):
        data, cards = self.data, self.data['piles'][index]
        self.keep(seat, cards, [pk for pile in data['piles'] for _, pk in pile], auto)
        data['last'] = {'seat': seat.position, 'pile': index, 'ids': [pk for _, pk in cards], 'auto': auto}
        data['piles'][index] = []
        for pile in data['piles']:
            if data['stack']:
                pile.append(data['stack'].pop())
        data['turn'] = (data['turn'] + 1) % self.count

    def suggest(self, seat):
        """A pilha que o servidor levaria: so com o que esta aberto e as cartas que este lugar ja tem."""
        piles, options = self.data['piles'], self.options()
        if len(options) == 1:
            return options[0]
        values = iter(self.rate(seat, [pk for pile in piles for _, pk in pile]))
        worth = [sum(max(0.0, next(values) - 34) for _ in pile) for pile in piles]
        return max(options, key=lambda index: worth[index])

    def view(self, position):
        return {'piles': [list(pile) for pile in self.data['piles']], 'left': len(self.data['stack'])}


class Winston(Shared):
    """`look`: a pilha que esta na mao de quem tem a vez."""
    WORTH = (24, 24, 15)          # por quanto vale a pena levar a primeira, a segunda e a terceira pilha

    @staticmethod
    def deal(rounds, seats, token, rng):
        return {**Piles.deal(rounds, seats, token, rng), 'look': 0}

    @property
    def over(self):
        return not any(self.data['piles']) and not self.data['stack']

    def _next(self, start):
        return next((index for index in range(start, PILES) if self.data['piles'][index]), None)

    def options(self):
        data = self.data
        return [TAKE, PASS] if data['stack'] or self._next(data['look'] + 1) is not None else [TAKE]

    def forced(self):
        return not self.data['stack'] and sum(bool(pile) for pile in self.data['piles']) == 1

    def play(self, seat, index, auto):
        data, look = self.data, self.data['look']
        pile = data['piles'][look]
        if index == TAKE:
            self.keep(seat, pile, [pk for _, pk in pile], auto)
            data['last'] = {'seat': seat.position, 'pile': look, 'count': len(pile), 'auto': auto}
            data['piles'][look] = [data['stack'].pop()] if data['stack'] else []
        else:
            if data['stack']:
                pile.append(data['stack'].pop())
            data['look'] = self._next(look + 1)
            if data['look'] is not None:
                data['last'] = {'seat': seat.position, 'left': look, 'auto': auto}
                return                                  # a vez continua dele, na pilha seguinte
            if data['stack']:                           # deixou as tres: a de cima do monte, sem ver
                self.keep(seat, [data['stack'].pop()], [], auto)
            data['last'] = {'seat': seat.position, 'pile': -1, 'count': 1, 'auto': auto}
        data['turn'] = (data['turn'] + 1) % self.count
        data['look'] = self._next(0) or 0
        if not data['piles'][data['look']] and data['stack']:
            data['piles'][data['look']] = [data['stack'].pop()]

    def suggest(self, seat):
        if PASS not in self.options():
            return TAKE
        look = self.data['look']
        worth = sum(max(0.0, value - 34) for value in self.rate(seat, [pk for _, pk in self.data['piles'][look]]))
        if not self.data['stack']:                       # nada mais cresce: so vale deixar uma pilha fraca por outra
            return TAKE if worth >= self.WORTH[2] else PASS
        return TAKE if worth >= self.WORTH[look] else PASS

    def view(self, position):
        data = self.data
        mine = position is not None and position == data['turn']
        return {'sizes': [len(pile) for pile in data['piles']], 'look': data['look'], 'left': len(data['stack']),
                'cards': list(data['piles'][data['look']]) if mine else [], 'can_pass': PASS in self.options(),
                'blind': self._next(data['look'] + 1) is None and bool(data['stack'])}


class Grid(Shared):
    seats_range = (2, 4)

    @staticmethod
    def deal(rounds, seats, token, rng):
        cards = [[token(), pk] for pk in shuffled(rounds, rng)]
        most = max(seats, len(cards) // GRID // seats * seats)           # todos abrem o mesmo tanto de grades
        cards = cards[:most * GRID]
        return {'grid': [cards.pop() for _ in range(GRID)], 'stack': cards, 'grids': most, 'turn': GRID_TURNS[seats][0], 'number': 1, 'last': None}

    @property
    def over(self):
        return self.data['grid'] is None

    def options(self):
        return [index for index, line in enumerate(LINES) if any(self.data['grid'][spot] for spot in line)]

    def play(self, seat, index, auto):
        data = self.data
        cards = [data['grid'][spot] for spot in LINES[index] if data['grid'][spot]]
        self.keep(seat, cards, [cell[1] for cell in data['grid'] if cell], auto)
        data['last'] = {'seat': seat.position, 'line': index, 'ids': [pk for _, pk in cards], 'auto': auto}
        for spot in LINES[index]:
            data['grid'][spot] = None
        if data['number'] % 2 == 0:                      # o segundo ja levou: o que sobrou sai do jogo
            data['grid'] = [data['stack'].pop() for _ in range(GRID)] if len(data['stack']) >= GRID else None
        turns = GRID_TURNS[self.count]
        data['turn'] = turns[data['number'] % len(turns)]

    def suggest(self, seat):
        grid = self.data['grid']
        spots = [spot for spot in range(GRID) if grid[spot]]
        value = dict(zip(spots, self.rate(seat, [grid[spot][1] for spot in spots])))
        return max(self.options(), key=lambda index: sum(max(0.0, value.get(spot, 34) - 34) for spot in LINES[index]))

    def view(self, position):
        data = self.data
        return {'cells': list(data['grid'] or []), 'grid': (data['number'] + 1) // 2, 'grids': data['grids'], 'first': data['number'] % 2 == 1,
                'options': self.options() if data['grid'] else [], 'left': len(data['stack']) // GRID}


class Open(Shared):
    seats_range = (2, 4)

    @staticmethod
    def deal(rounds, seats, token, rng):
        packs = [[[token(), pk] for pk in cards] for opened in rounds for cards in opened]
        return {'open': packs.pop(0), 'packs': packs, 'opened': 1, 'total': len(packs) + 1, 'spot': 0, 'turn': 0, 'number': 1, 'last': None}

    @property
    def over(self):
        return not self.data['open']

    def options(self):
        return list(range(len(self.data['open'])))

    def forced(self):
        return len(self.data['open']) == 1

    def seat_at(self, spot):
        """Ida e volta, comecando cada pacote por outra pessoa."""
        lap, at = divmod(spot, self.count)
        return (self.data['opened'] - 1 + (at if lap % 2 == 0 else self.count - 1 - at)) % self.count

    def play(self, seat, index, auto):
        data = self.data
        seen = [pk for _, pk in data['open']]
        card = data['open'].pop(index)
        self.keep(seat, [card], seen, auto)
        data['last'] = {'seat': seat.position, 'ids': [card[1]], 'auto': auto}
        data['spot'] += 1
        if not data['open'] and data['packs']:
            data.update(open=data['packs'].pop(0), opened=data['opened'] + 1, spot=0)
        data['turn'] = self.seat_at(data['spot'])

    def suggest(self, seat):
        values = self.rate(seat, [pk for _, pk in self.data['open']])
        return max(self.options(), key=lambda index: values[index])

    def view(self, position):
        data = self.data
        return {'cards': list(data['open']), 'pack': data['opened'], 'packs': data['total'],
                'next': [self.seat_at(spot) for spot in range(data['spot'], min(data['spot'] + 8, data['spot'] + len(data['open'])))]}


WAYS = {'piles': Piles, 'winston': Winston, 'grid': Grid, 'open': Open}
LABELS = {'piles': 'Draft para dois', 'winston': 'Winston', 'grid': 'Grade', 'open': 'Mesa aberta'}
OPEN_HANDS = ('piles', 'grid', 'open')                   # todos veem o que cada um levou


def on(event):
    return event.mode in WAYS


def table(event):
    return WAYS[event.mode](event)


def shuffled(rounds, rng=None):
    """Todas as cartas abertas, num monte so."""
    cards = [pk for opened in rounds for pack in opened for pk in pack]
    (rng or random.SystemRandom()).shuffle(cards)
    return cards
