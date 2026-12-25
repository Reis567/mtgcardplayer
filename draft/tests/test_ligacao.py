"""Draft ligado ao deck limitado e ao torneio de verdade (pulados se a outra app nao estiver instalada)."""
import random
from collections import Counter
from unittest import skipUnless

from django.apps import apps

from draft import bridge, service
from draft.models import DraftSeat

from .test_service import Base
from .base import table

READY = apps.is_installed('torneio') and bridge._module('decks.limited') is not None


@skipUnless(READY, 'torneio ou deck limitado fora desta arvore')
class LinkTests(Base):
    def setUp(self):
        self.event, self.people = table()
        self.run_draft(self.event, self.people, random.Random(3))
        self.event.refresh_from_db()

    def finish(self):
        for person in self.people:
            service.auto_build(self.seat(self.event, person))
            service.set_ready(self.seat(self.event, person))
        self.event.refresh_from_db()

    def test_decks_e_torneio(self):
        from decks.models import Deck
        from torneio.models import Tournament
        self.assertEqual(self.event.places.exclude(deck=None).count(), 6)
        self.finish()
        self.assertEqual(self.event.status, 'playing')
        tournament = Tournament.objects.get(draft_id=self.event.pk)
        self.assertEqual(self.state(self.event, self.people[0])['event']['tournament_url'], tournament.get_absolute_url())
        for seat in self.event.places.select_related('deck'):
            main = Counter()
            for row in seat.deck.cards.select_related('card'):
                main[row.card.type_line.startswith('Basic')] += row.quantity
            side = sum(row.quantity for row in seat.deck.side_cards)
            self.assertGreaterEqual(sum(main.values()), 40)
            self.assertEqual(main[False] + side, 42)
            self.assertEqual((seat.deck.format, seat.deck.is_valid, seat.deck.owner_id), ('limited', True, seat.player_id))
        self.assertFalse(Deck.visible().exists())

    def test_refazer_o_deck_usa_o_mesmo_registro(self):
        seat = self.seat(self.event, self.people[0])
        service.auto_build(seat)
        service.set_ready(seat)
        first = DraftSeat.objects.get(pk=seat.pk).deck_id
        service.set_ready(seat, False)
        service.set_ready(seat)
        self.assertEqual(DraftSeat.objects.get(pk=seat.pk).deck_id, first)

    def test_colocacao_na_pagina_guardada(self):
        self.finish()
        service.tournament_finished(self.event)
        record = service.record_for(self.event, None)
        self.assertEqual(sorted(seat['place'] for seat in record['seats']), sorted(seat['place'] for seat in record['seats'] if seat['place']))
