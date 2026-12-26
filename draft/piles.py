"""DRAFT: o draft para dois. Tres pilhas abertas na mesa em vez de pacotes.

Na sua vez voce leva UMA pilha inteira. Depois cada uma das tres ganha uma carta do monte: a que voce levou
recomeca com uma, as outras crescem para o outro. Quando o monte acaba, as pilhas que sobraram ainda saem, uma
por vez. Tudo e aberto: os dois veem as pilhas e o que o outro levou; so o monte e segredo.

DraftEvent.piles = {'stack': [[token, id], ...], 'piles': [[...], [...], [...]], 'turn': lugar, 'number': vez,
                    'last': {'seat', 'pile', 'cards': [nomes]}}
A classe tem a mesma cara de service.Table, para o relogio, a pausa e as saidas funcionarem iguais.
"""
import random
from datetime import timedelta

from . import bots, ratings
from .models import DraftPick, DraftSeat

PILES = 3


def deal(cards, token):
    """Estado inicial com as cartas (ids ja embaralhados)."""
    stack = [[token(), pk] for pk in cards]
    return {'piles': [[stack.pop()] for _ in range(PILES)], 'stack': stack, 'turn': 0, 'number': 1, 'last': None}


class Piles:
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

    @property
    def over(self):
        return not any(self.data['piles'])

    def current(self):
        return self.seats[self.data['turn']]

    def take(self, seat, index, auto):
        data, cards = self.data, self.data['piles'][index]
        seen = [pk for pile in data['piles'] for _, pk in pile]
        self.picks += [DraftPick(seat=seat, card_id=pk, pack_number=data['number'], pick_number=spot, auto=auto, token=tok, seen=seen)
                       for spot, (tok, pk) in enumerate(cards, 1)]
        data['last'] = {'seat': seat.position, 'pile': index, 'ids': [pk for _, pk in cards], 'auto': auto}
        data['piles'][index] = []
        for pile in data['piles']:
            if data['stack']:
                pile.append(data['stack'].pop())
        data['turn'] = (data['turn'] + 1) % self.count
        data['number'] += 1
        self.touched = True
        seat.pick_deadline, seat.selected = None, ''
        self.dirty_seats.add(seat)

    def suggest(self, seat):
        """A pilha que o servidor levaria: so com o que esta aberto e as cartas que este lugar ja tem."""
        piles = self.data['piles']
        options = [index for index, pile in enumerate(piles) if pile]
        if len(options) == 1:
            return options[0]
        have = list(DraftPick.objects.filter(seat=seat).values_list('card_id', flat=True)) + [row.card_id for row in self.picks if row.seat is seat]
        sheets = ratings.sheets({*have, *(pk for pile in piles for _, pk in pile)})
        bot = seat.player.is_bot
        return bots.choose_pile([sheets[pk] for pk in have], [[sheets[pk] for _, pk in pile] for pile in piles],
                                total=self.event.packs * 15, level=seat.player.bot_level if bot else '', for_bot=bot)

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
            seat = self.current()
            last = not self.data['stack'] and sum(bool(pile) for pile in self.data['piles']) == 1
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


def shuffled(rounds, rng=None):
    """Todas as cartas abertas, num monte so."""
    cards = [pk for opened in rounds for pack in opened for pk in pack]
    (rng or random.SystemRandom()).shuffle(cards)
    return cards
