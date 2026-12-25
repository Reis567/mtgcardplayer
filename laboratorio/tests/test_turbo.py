"""LABORATORIO: o atalho das consultas (turbo.py) nao muda nada, e a mesma semente da sempre a mesma partida."""
import json
import re
from unittest import mock

from django.db import connections
from django.db.models import Count, Q

from engine.bot import sim
from game.models import GameAction, GameObject
from laboratorio import turbo
from laboratorio.lists import sandbox_rows, snapshot
from laboratorio.sandbox import open_sandbox, steady_ids
from decks.models import Deck, DeckCard

from .test_laboratorio import LabBase


class TurboTests(LabBase):
    def play(self, seed):
        """O registro inteiro de uma partida e onde cada carta terminou."""
        rows, ids, _ = sandbox_rows([snapshot(deck) for deck in self.decks[:2]])
        with open_sandbox(rows), steady_ids(seed):
            result = sim.play_game(['bom', 'hard'], [Deck.objects.get(pk=pk) for pk in ids], seed=seed, check=False, keep=True)
            self.assertEqual(result['error'], '')
            # o id de cada combate e so uma etiqueta para a tela: continua ao acaso
            log = [(kind, text, turn, re.sub(r'"[rc][0-9a-f]{10}"', '"-"', json.dumps(data, sort_keys=True))) for kind, text, turn, data in
                   GameAction.objects.order_by('timestamp').values_list('action_type', 'display_text', 'turn_number', 'data')]
            return log, sorted(map(str, GameObject.objects.order_by().values_list('id', 'zone', 'zone_position', 'card_id')))

    def test_mesma_semente_mesma_partida_com_e_sem_atalho(self):
        with mock.patch.object(turbo, 'CHECK', True):          # e cada consulta comparada com a do Django
            fast = self.play(5)
        self.assertGreater(len(fast[0]), 30)
        with mock.patch.object(turbo, 'install', lambda connection: None):
            slow = self.play(5)
        self.assertEqual(fast, slow)
        self.assertEqual(fast, self.play(5))
        self.assertNotEqual(fast[0], self.play(6)[0])

    def test_consultas_de_toda_forma(self):
        """As que o atalho sabe e as que ele deixa passar dao o mesmo que sem ele."""
        deck = self.decks[0]
        asks = [
            lambda: list(DeckCard.objects.filter(deck=deck, quantity__gte=2).values_list('card_id', flat=True)),
            lambda: list(DeckCard.objects.filter(deck=deck, card_id__in=[bear.pk for bear in self.bears[:3]]).order_by('-card_id').values('card_id')),
            lambda: list(DeckCard.objects.filter(deck=deck, card_id__in=[])),
            lambda: list(DeckCard.objects.filter(Q(quantity=1) | Q(card__name='Forest'), deck=deck).exclude(card=self.bears[0]).select_related('card').values_list('card__name')),
            lambda: list(DeckCard.objects.filter(deck__in=Deck.objects.filter(name='Deck 1')).values_list('quantity', flat=True).order_by('id')),
            lambda: list(DeckCard.objects.values('deck_id').annotate(total=Count('id')).order_by('total', 'deck_id').values_list('total')),
            lambda: Deck.objects.filter(is_valid=True, partner_commander=None).count(),
            lambda: [item.card.name for item in DeckCard.objects.filter(deck=deck).select_related('card').order_by('id')[2:5]],
            lambda: DeckCard.objects.filter(deck=deck).exists(),
            lambda: Deck.objects.filter(name__startswith='Deck').first().name,
            lambda: Deck.objects.get(pk=deck.pk).commander.name,
        ]
        rows, ids, _ = sandbox_rows([snapshot(deck)])
        with mock.patch.object(turbo, 'CHECK', True):
            for ask in asks:
                usual = ask()
                box = connections['default']
                kept = box.ops.compiler, box.ops.convert_uuidfield_value
                turbo.install(box)
                try:
                    self.assertEqual([ask(), ask(), ask()], [usual] * 3)
                finally:
                    del box.ops.compiler, box.ops.convert_uuidfield_value
                self.assertEqual((box.ops.compiler, box.ops.convert_uuidfield_value), kept)
