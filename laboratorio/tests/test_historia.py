"""LABORATORIO: o que as partidas de todas as versoes do deck contam de cada carta (evidence.history, forma.read)."""
from decks.models import Deck
from laboratorio import forma
from laboratorio.evidence import history

from .test_laboratorio import LabBase


class HistoriaTests(LabBase):
    def test_parada_boa_e_ruim(self):
        idle, good, bad, usual = (str(bear.pk) for bear in self.bears[:4])
        made = self.ask()
        self.fake(made, ['win'] * 25 + ['loss'] * 5, cards={good: [1, 1, 0], usual: [1, 1, 0], idle: [1, 0, 1]})
        self.fake(made, ['win'] * 20 + ['loss'] * 10, start=30, cards={good: [1, 1, 0], usual: [1, 1, 0]})
        self.fake(made, ['loss'] * 50 + ['win'] * 10, start=60, cards={bad: [1, 1, 0], usual: [1, 1, 0]})
        out = history(self.decks[0])
        self.assertEqual(out['games'], 120)
        signs = {name: fact['sign'] for name, fact in out['cards'].items()}
        self.assertEqual(signs, {'Urso 00': 'parada', 'Urso 01': 'boa', 'Urso 02': 'ruim', 'Urso 03': ''})
        self.assertEqual((out['cards']['Urso 00']['came'], out['cards']['Urso 00']['played']), (30, 0.0))
        self.assertEqual(history(self.decks[1]), {'games': 0, 'played': 0.0, 'cards': {}})

    def test_poucas_partidas_nao_dizem_nada(self):
        self.fake(self.ask(), ['loss'] * 15, cards={str(self.bears[0].pk): [1, 0, 1], str(self.bears[1].pk): [1, 1, 0]})
        self.assertEqual({fact['sign'] for fact in history(self.decks[0])['cards'].values()}, {''})

    def test_a_copia_nova_aprende_com_o_deck_de_onde_saiu(self):
        first = self.decks[0]
        self.fake(self.ask(), ['loss'] * 20 + ['win'] * 4, cards={str(self.bears[0].pk): [1, 0, 1]})
        copy = Deck.objects.create(owner=first.owner, name='Copia', commander=first.commander, format=first.format, is_valid=True)
        self.assertEqual(history(copy)['games'], 24)
        out = forma.read(copy)
        self.assertEqual((out['family'], out['games'], out['losses']), (True, 24, 20))
        self.assertFalse(forma.read(first)['family'])
