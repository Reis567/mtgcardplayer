"""LABORATORIO: as contas das comparacoes, conferidas com partidas inventadas de chance conhecida."""
import random
from unittest import TestCase

from laboratorio import pares as P


def blocks(rng, count, both=0.35, new=0.1, old=0.1):
    """Blocos em que as duas ganham, so a nova, so a outra, ou nenhuma."""
    out = []
    for _ in range(count):
        draw = rng.random()
        out.append((draw < both + new, draw < both or both + new <= draw < both + new + old))
    return out


class ParesTests(TestCase):
    def test_o_erro_total_fecha_em_cinco_por_cento(self):
        self.assertAlmostEqual(sum(alpha for _, alpha in P.LADDER), 0.05)
        self.assertEqual([size for size, _ in P.looks(80)], [40, 60, 80, 160, 320])

    def test_listas_iguais_quase_nunca_concluem_mesmo_olhando_todas_as_vezes(self):
        rng = random.Random(1)
        for compared in (1, 3):
            wrong = 0
            for _ in range(600):
                wrong += any(P.judge(blocks(rng, 320, both=0.4, new=0.12, old=0.12), 80, compared)['verdict'] for _ in range(compared))
            self.assertLess(wrong / 600, 0.05)

    def test_a_faixa_contem_a_verdade(self):
        rng = random.Random(2)
        for new, old in ((0.1, 0.1), (0.25, 0.1), (0.02, 0.06)):
            missed = 0
            for _ in range(500):
                out = P.judge(blocks(rng, 160, new=new, old=old), 80)
                missed += not out['low'] <= new - old <= out['high']
            self.assertLess(missed / 500, 0.05)

    def test_diferenca_grande_aparece_e_para_cedo(self):
        rng = random.Random(3)
        found = [P.judge(blocks(rng, 160, both=0.2, new=0.35, old=0.1), 160) for _ in range(200)]
        self.assertGreater(sum(out['verdict'] == 'above' for out in found) / 200, 0.9)
        self.assertGreater(sum(out['look'] == 1 for out in found) / 200, 0.5)

    def test_so_decide_nos_momentos_marcados(self):
        better = [(True, False)] * 39
        self.assertEqual((P.judge(better, 80)['verdict'], P.judge(better, 80)['look']), ('', 0))
        out = P.judge(better + [(True, False)], 80)
        self.assertEqual((out['verdict'], out['look'], out['blocks']), ('above', 1, 40))
        # depois de concluir, o que vier nao muda a conclusao
        self.assertEqual(P.judge(better + [(True, False)] + [(False, True)] * 30, 80), out)
        even = [(True, False), (False, True)] * 25
        self.assertEqual((P.judge(even, 80)['verdict'], P.judge(even, 80)['look'], P.judge(even, 80)['blocks']), ('', 1, 50))

    def test_veredito_e_teste_do_sinal_sao_a_mesma_coisa(self):
        for plus in range(0, 30):
            for minus in range(0, 30):
                found = P.contrast(plus, minus, 90, 0.024)['verdict']
                self.assertEqual(bool(found), P.sign_p(plus, minus) < 0.024, (plus, minus))

    def test_nada_mudou(self):
        out = P.judge([(True, True), (False, False)] * 40, 80)
        self.assertEqual((out['delta'], out['verdict']), (0.0, ''))
        self.assertLess(out['high'], 0.1)

    def test_media_por_bloco(self):
        rng = random.Random(4)
        wrong = missed = 0
        for _ in range(600):
            values = [int(rng.random() < .5) - int(rng.random() < .45) - int(rng.random() < .45) + int(rng.random() < .4) for _ in range(160)]
            wrong += bool(P.judge_average(values, 40)['verdict'])
            strong = [value + (rng.random() < 0.3) for value in values]
            missed += not P.judge_average(strong, 40)['low'] <= 0.3 <= P.judge_average(strong, 40)['high']
        self.assertLess(wrong / 600, 0.06)
        self.assertLess(missed / 600, 0.06)

    def test_chance_de_a_troca_aparecer(self):
        self.assertAlmostEqual(P.seen_share(1, 99, 20), 20 / 99)
        self.assertAlmostEqual(P.seen_share(2, 99, 20), 1 - (79 * 78) / (99 * 98))
        self.assertEqual((P.seen_share(0, 99, 20), P.seen_share(90, 99, 20)), (0.0, 1.0))


class DisputaTests(TestCase):
    def play(self, chances, wanted, budget, rng):
        wins, played = {card: [] for card in range(len(chances))}, 0
        while True:
            state = P.race(len(chances), wanted, wins, budget)
            if state['need'] is None:
                return state, played
            for card in state['open']:
                while len(wins[card]) < state['need']:
                    wins[card].append(rng.random() < chances[card])
                    played += 1

    def test_cabe_no_combinado_e_escolhe_quantas_pediram(self):
        rng = random.Random(5)
        for count, wanted, budget in ((2, 1, 40), (5, 2, 100), (8, 3, 240), (12, 6, 480), (4, 4, 40)):
            state, played = self.play([0.5] * count, wanted, budget, rng)
            self.assertEqual((len(state['in']), len(state['in']) + len(state['out'])), (wanted, count))
            self.assertLessEqual(played, budget + count)

    def test_acha_as_melhores_e_gasta_mais_com_as_parecidas(self):
        rng = random.Random(6)
        chances = [0.45, 0.2, 0.75, 0.25, 0.8, 0.4]
        good, spent = 0, [0] * 6
        for _ in range(200):
            wins = {card: [] for card in range(6)}
            while True:
                state = P.race(6, 2, wins, 240)
                if state['need'] is None:
                    break
                for card in state['open']:
                    while len(wins[card]) < state['need']:
                        wins[card].append(rng.random() < chances[card])
            good += set(state['in']) == {2, 4}
            for card in range(6):
                spent[card] += len(wins[card])
        self.assertGreater(good / 200, 0.9)
        self.assertGreater(spent[0], spent[1])

    def test_empate_fica_com_o_que_ja_esta_no_deck(self):
        wins = {card: [1, 0] * 100 for card in range(5)}
        self.assertEqual(sorted(P.race(5, 2, wins, 60)['in']), [0, 1])
