"""LABORATORIO: as contas, conferidas contra dados de probabilidade conhecida."""
import math
import random

from django.test import SimpleTestCase

from laboratorio import numbers as N


def chance(k, n, p):
    return math.comb(n, k) * p ** k * (1 - p) ** (n - k)


class IntervaloTests(SimpleTestCase):
    def test_valores_de_referencia(self):
        # Clopper-Pearson de tabela: 5 em 10 -> 18,7% a 81,3%; 0 em 10 -> 0 a 30,8%; 20 em 20 -> 83,2% a 100%
        for (wins, games), (low, high) in {(5, 10): (.1871, .8129), (0, 10): (0, .3085), (20, 20): (.8316, 1)}.items():
            got = N.interval(wins, games)
            self.assertAlmostEqual(got[0], low, places=3)
            self.assertAlmostEqual(got[1], high, places=3)
        self.assertEqual(N.interval(0, 0), (0.0, 1.0))

    def test_nunca_cobre_menos_que_o_prometido(self):
        """Conta exata, sem sorteio: para toda chance real, a faixa a contem em pelo menos 95% das vezes."""
        for games in (5, 12, 20, 40, 80, 160):
            bands = [N.interval(wins, games) for wins in range(games + 1)]
            for step in range(1, 40):
                p = step / 40
                covered = sum(chance(wins, games, p) for wins, (low, high) in enumerate(bands) if low <= p <= high)
                self.assertGreaterEqual(covered, .95 - 1e-6, (games, p))

    def test_varios_adversarios_equilibrados_quase_nunca_viram_conclusao(self):
        """8 adversarios, todos 50%: a chance de ALGUM parecer vantagem ou desvantagem fica abaixo de 5%."""
        for each in (10, 20):
            for foes in (4, 8, 12):
                wrong = sum(chance(wins, each, .5) for wins in range(each + 1) if N.verdict(*N.interval(wins, each, foes), .5))
                self.assertLess(1 - (1 - wrong) ** foes, .05)

    def test_mesa_de_quatro_compara_com_um_quarto(self):
        for games in (20, 80):
            wrong = sum(chance(wins, games, .25) for wins in range(games + 1) if N.verdict(*N.interval(wins, games), .25))
            self.assertLessEqual(wrong, .05)

    def test_diferenca_grande_aparece(self):
        rng = random.Random(1)
        found = 0
        for _ in range(300):
            wins = sum(rng.random() < .75 for _ in range(80))
            found += N.verdict(*N.interval(wins, 80), .5) == 'above'
        self.assertGreater(found / 300, .95)


class DiferencaTests(SimpleTestCase):
    def test_duas_versoes_iguais_nao_viram_conclusao(self):
        """Conta exata: mesmas chances dos dois lados, a conclusao errada sai em no maximo 5% das vezes."""
        for games in (20, 40, 80):
            for p in (.1, .25, .4, .5, .7, .9):
                wrong = sum(chance(a, games, p) * chance(b, games, p) for a in range(games + 1) for b in range(games + 1)
                            if N.verdict(*N.difference(a, games, b, games)[1:], 0))
                self.assertLessEqual(wrong, .05, (games, p))

    def test_faixa_contem_a_diferenca_real(self):
        rng = random.Random(2)
        for pa, pb in ((.3, .5), (.5, .8), (.2, .25)):
            inside = 0
            for _ in range(1500):
                a = sum(rng.random() < pa for _ in range(40))
                b = sum(rng.random() < pb for _ in range(40))
                _, low, high = N.difference(a, 40, b, 40)
                inside += low <= pb - pa <= high
            self.assertGreaterEqual(inside / 1500, .94)

    def test_sem_partidas(self):
        self.assertEqual(N.difference(0, 0, 3, 5), (0.0, -1.0, 1.0))


def fake_games(rng, games, cards=60, effect=None, chance_by_length=None):
    """Partidas de mentira: a quantidade de cartas vistas varia, e a chance de vencer pode depender dela
    (partida longa) e de uma carta so."""
    out = []
    for _ in range(games):
        depth = rng.randint(10, 32)
        seen = {'carta %02d' % index for index in rng.sample(range(cards), min(cards, depth * 6 // 10))}
        p = chance_by_length(depth) if chance_by_length else .5
        if effect and effect[0] in seen:
            p = min(1, max(0, p + effect[1]))
        out.append({'won': rng.random() < p, 'seen': seen, 'depth': depth})
    return out


class CartasTests(SimpleTestCase):
    def rate_of_false_alarms(self, rounds, **kwargs):
        rng = random.Random(3)
        return sum(any(row['verdict'] for row in N.card_effects(fake_games(rng, **kwargs))[0]) for _ in range(rounds)) / rounds

    def test_carta_nenhuma_importa_e_nenhuma_e_acusada(self):
        self.assertLessEqual(self.rate_of_false_alarms(150, games=80), .06)

    def test_partida_longa_nao_faz_a_carta_parecer_boa(self):
        """O deck ganha 5% das curtas e 95% das longas: nenhuma carta tem culpa disso."""
        slope = lambda depth: .05 + .9 * (depth - 10) / 22
        self.assertLessEqual(self.rate_of_false_alarms(150, games=160, chance_by_length=slope), .06)
        # e a comparacao ingenua (sem separar por duracao) erraria: a mesma conta com um grupo so
        rng, naive = random.Random(4), 0
        for _ in range(40):
            games = fake_games(rng, 160, chance_by_length=slope)
            names = sorted(set().union(*(game['seen'] for game in games)))
            ps = [N.stratified_p([(0, name in game['seen'], game['won']) for game in games]) for name in names]
            naive += min(N.holm(ps)) < .05
        self.assertGreater(naive / 40, .2)

    def test_carta_que_muda_muito_o_jogo_e_achada_do_lado_certo(self):
        rng = random.Random(5)
        for size, side in ((.45, 'above'), (-.45, 'below')):
            found = wrong = 0
            for _ in range(40):
                rows, _few = N.card_effects(fake_games(rng, 160, effect=('carta 07', size), chance_by_length=lambda depth: .5))
                got = {row['card']: row['verdict'] for row in rows if row['verdict']}
                found += got.get('carta 07') == side
                wrong += bool(set(got) - {'carta 07'})
            self.assertGreater(found / 40, .8)
            self.assertLess(wrong / 40, .15)

    def test_carta_rara_fica_de_fora(self):
        games = [{'won': index % 2 == 0, 'seen': {'sempre'} | ({'rara'} if index < 3 else set()), 'depth': 12} for index in range(40)]
        self.assertEqual(N.card_effects(games), ([], 2))
        self.assertEqual(N.card_effects([]), ([], 0))

    def test_teste_exato_igual_ao_de_fisher(self):
        # Tabela do cha da senhora: 3 e 1 contra 1 e 3 -> p = 0,4857
        rows = [(0, True, True)] * 3 + [(0, True, False)] + [(0, False, True)] + [(0, False, False)] * 3
        self.assertAlmostEqual(N.stratified_p(rows), .4857, places=3)

    def test_holm(self):
        got = N.holm([.01, .04, .03])
        for value, wanted in zip(got, (.03, .06, .06)):
            self.assertAlmostEqual(value, wanted)
