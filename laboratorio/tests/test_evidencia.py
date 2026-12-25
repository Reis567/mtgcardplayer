"""LABORATORIO: o que as partidas simuladas contam para o Medico do deck (laboratorio/evidence.py)."""
from decks.models import DeckCard
from laboratorio.evidence import for_deck
from laboratorio.models import Experiment

from .test_laboratorio import LabBase


class EvidenciaTests(LabBase):
    def test_sem_teste_nenhum(self):
        out = for_deck(self.decks[0])
        self.assertEqual((out['games'], out['enough'], out['cards'], out['current']['games']), (0, False, {}, 0))
        self.ask()                                             # pedido, ainda sem partida
        self.assertEqual(for_deck(self.decks[0])['games'], 0)

    def test_conta_vista_e_nao_vista(self):
        one, two = (str(bear.pk) for bear in self.bears[:2])
        made = self.ask()
        self.fake(made, ['win'] * 12 + ['loss'] * 2, cards={one: [1, 1, 0]})
        self.fake(made, ['loss'] * 13 + ['win'], start=14, cards={two: [1, 0, 1]})
        self.fake(made, ['none'] * 2, start=28, cards={one: [1, 0, 1]})
        out = for_deck(self.decks[0])
        self.assertEqual((out['games'], out['decided'], out['wins'], out['tests'], out['enough'], out['expected']), (30, 28, 13, 1, True, 14.0))
        first = out['cards']['Urso 00']
        self.assertEqual((first['seen'], first['wins'], first['missed'], first['wins_missed'], first['played'], first['stuck'], first['verdict']),
                         (14, 12, 14, 1, 14, 2, 'above'))
        self.assertEqual(out['cards']['Urso 01']['verdict'], 'below')
        never = out['cards']['Urso 05']                        # estava no deck e nunca veio
        self.assertEqual((never['seen'], never['missed'], never['verdict'], never['p']), (0, 28, '', 1.0))
        self.assertEqual(out['current']['decided'], 28)

    def test_carta_que_saiu_some_e_a_que_entrou_nao_herda_partidas(self):
        made = self.ask()
        self.fake(made, ['win'] * 20)
        self.decks[0].all_cards.filter(card=self.bears[0]).delete()
        DeckCard.objects.create(deck=self.decks[0], card=self.odd)
        out = for_deck(self.decks[0])
        self.assertNotIn('Urso 00', out['cards'])
        self.assertNotIn('Carta Estranha', out['cards'])
        self.assertEqual((out['games'], out['current']['games']), (20, 0))
        second = self.ask()
        self.fake(second, ['loss'] * 3, cards={str(self.odd.pk): [1, 0, 1]})
        out = for_deck(self.decks[0])
        self.assertEqual((out['cards']['Carta Estranha']['seen'], out['cards']['Carta Estranha']['bot'], out['tests']), (3, 'none', 2))
        self.assertEqual((out['cards']['Urso 05']['missed'], out['current']['decided']), (23, 3))

    def test_so_o_proprio_deck(self):
        made = self.ask()
        self.fake(made, ['win'] * 20)
        self.assertEqual(for_deck(self.decks[1])['games'], 0)
        Experiment.objects.filter(pk=made.pk).update(mode='table')
        self.assertEqual(for_deck(self.decks[0])['expected'], 5.0)
