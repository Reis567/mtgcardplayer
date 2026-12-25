"""O suico puro: exemplos conferidos a mao e milhares de torneios sorteados."""
import random
from fractions import Fraction

from django.test import SimpleTestCase

from .suico import FLOOR, circle, full_rounds, pairings, rounds_for, standings


def m(a, b, a_wins, b_wins, draws=0, winner=None):
    if winner is None:
        winner = 'a' if a_wins > b_wins else 'b' if b_wins > a_wins else 'draw'
    return {'a': a, 'b': b, 'a_wins': a_wins, 'b_wins': b_wins, 'draws': draws, 'winner': winner}


def pair_set(pairs):
    return {frozenset(p) for p in pairs if p[1] is not None}


class StandingsTests(SimpleTestCase):
    def test_quatro_jogadores_conta_feita_a_mao(self):
        rows = {r['id']: r for r in standings('ABCD', [
            m('A', 'B', 2, 0), m('C', 'D', 2, 1), m('A', 'C', 2, 1), m('B', 'D', 2, 0), m('A', 'D', 1, 1, 1), m('B', 'C', 2, 0)])}
        self.assertEqual({k: r['points'] for k, r in rows.items()}, {'A': 7, 'B': 6, 'C': 3, 'D': 1})
        self.assertEqual([rows[k]['rank'] for k in 'ABCD'], [1, 2, 3, 4])
        # Jogos: A 5-2-1 = 16/24; B 4-2 = 12/18; C 3-5 = 9/24; D 2-5-1 = 7/24, que vira o piso
        self.assertEqual([rows[k]['gw'] for k in 'ABCD'], [Fraction(2, 3), Fraction(2, 3), Fraction(3, 8), FLOOR])
        # A enfrentou B (6/9), C (3/9) e D (1/9 -> 33%): media 44,3%
        self.assertEqual(round(float(rows['A']['omw']), 4), .4433)
        self.assertEqual(round(float(rows['B']['omw']), 4), .4804)
        self.assertEqual(round(float(rows['C']['omw']), 4), .5915)
        self.assertEqual(round(float(rows['D']['omw']), 4), .5926)
        self.assertEqual(rows['A']['ogw'], (Fraction(2, 3) + Fraction(3, 8) + FLOOR) / 3)

    def test_folga_conta_pontos_mas_nao_conta_como_adversario(self):
        rows = {r['id']: r for r in standings('ABC', [
            m('A', 'B', 2, 0), m('C', None, 2, 0), m('B', 'C', 2, 1), m('A', None, 2, 0), m('A', 'C', 2, 0), m('B', None, 2, 0)])}
        self.assertEqual([(rows[k]['points'], rows[k]['byes']) for k in 'ABC'], [(9, 1), (6, 1), (3, 1)])
        self.assertEqual([rows[k]['omw'] for k in 'ABC'], [Fraction(1, 2), Fraction(2, 3), Fraction(5, 6)])
        self.assertEqual([rows[k]['gw'] for k in 'ABC'], [1, Fraction(4, 7), Fraction(3, 7)])
        self.assertEqual(rows['A']['ogw'], Fraction(1, 2))

    def test_desempate_na_ordem_oficial(self):
        # B e C com 3 pontos: B perdeu do lider (OMW 100%), C perdeu de quem zerou o resto... B fica na frente
        rows = standings('ABCD', [m('A', 'B', 2, 0), m('C', 'D', 2, 0), m('A', 'C', 2, 0), m('B', 'D', 2, 0)])
        self.assertEqual(rows[0]['id'], 'A')
        self.assertEqual({rows[1]['id'], rows[2]['id']}, {'B', 'C'})
        self.assertTrue(rows[1]['tied'] and rows[2]['tied'])       # campanhas iguais: dividem a posicao
        self.assertEqual([r['rank'] for r in rows], [1, 2, 2, 4])
        # Um jogo perdido a mais de C decide pelo GW%
        rows = standings('ABCD', [m('A', 'B', 2, 0), m('C', 'D', 2, 1), m('A', 'C', 2, 0), m('B', 'D', 2, 0)])
        self.assertEqual([r['id'] for r in rows][:3], ['A', 'B', 'C'])

    def test_derrota_dupla_e_anulado(self):
        rows = {r['id']: r for r in standings('AB', [m('A', 'B', 0, 0, winner='none')])}
        self.assertEqual((rows['A']['points'], rows['A']['losses'], rows['B']['losses']), (0, 1, 1))
        rows = standings('AB', [m('A', 'B', 0, 0, winner='void')])
        self.assertEqual([r['rounds'] for r in rows], [0, 0])


class PairingTests(SimpleTestCase):
    def test_rodadas(self):
        self.assertEqual([rounds_for(n) for n in range(1, 9)], [0, 1, 3, 3, 3, 3, 3, 3])

    def test_tres_e_quatro_viram_todos_contra_todos(self):
        for seed in range(200):
            for players in ('ABC', 'ABCD'):
                history = self.play(players, random.Random(seed))[0]
                met = pair_set((h['a'], h['b']) for h in history)
                self.assertEqual(len(met), len(players) * (len(players) - 1) // 2)
                if len(players) == 3:
                    self.assertEqual(sorted(h['a'] for h in history if h['b'] is None), ['A', 'B', 'C'])

    def test_lideres_se_enfrentam(self):
        history = [m('A', 'B', 2, 0), m('C', 'D', 2, 0), m('E', 'F', 2, 0), m('G', 'H', 2, 0)]
        for seed in range(50):
            pairs = pairings('ABCDEFGH', history, random.Random(seed))
            self.assertEqual({frozenset(p) & set('ACEG') and frozenset(p) <= set('ACEG') for p in pairs[:2]}, {True})
            self.assertTrue(set(pairs[2]) | set(pairs[3]) == set('BDFH'))

    def test_folga_para_o_ultimo_e_nunca_de_novo(self):
        history = [m('A', 'B', 2, 0), m('C', 'D', 2, 0), m('E', None, 2, 0)]
        for seed in range(50):
            self.assertIn(pairings('ABCDE', history, random.Random(seed))[-1][0], 'BD')

    def test_beco_sem_saida_de_quem_emparelha_de_cima_para_baixo(self):
        # A-B lideram e nao se enfrentaram, mas junta-los obrigaria C-D a repetir: a busca separa os dois
        history = [m('A', 'E', 2, 0), m('B', 'F', 2, 0), m('C', 'D', 2, 0)]
        pairs = pairings('ABCD', history, random.Random(1))
        self.assertNotIn(frozenset('CD'), pair_set(pairs))
        self.assertNotIn(frozenset('AB'), pair_set(pairs))

    def test_sem_saida_repete_o_minimo(self):
        self.assertEqual(pair_set(pairings('AB', [m('A', 'B', 2, 0)], random.Random(1))), {frozenset('AB')})

    def test_primeira_rodada_e_sorteada_por_igual(self):
        count = {}
        for seed in range(3000):
            for pair in pair_set(pairings('ABCD', [], random.Random(seed))):
                count[pair] = count.get(pair, 0) + 1
        self.assertEqual(len(count), 6)
        self.assertTrue(all(850 < n < 1150 for n in count.values()), count)

    def test_entradas_invalidas(self):
        with self.assertRaises(ValueError):
            pairings('AAB', [], random.Random(1))
        self.assertEqual(pairings('A', [], random.Random(1)), [('A', None)])

    def play(self, players, rng, drop=0.0):
        """Joga um torneio inteiro com resultados sorteados. Devolve (historico, repeticoes)."""
        active, history, repeats = list(players), [], 0
        for _ in range(rounds_for(len(players))):
            if len(active) < 2:
                break
            pairs = pairings(active, history, rng)
            self.assertEqual(sorted(p for pair in pairs for p in pair if p is not None), sorted(active))
            met = pair_set((h['a'], h['b']) for h in history)
            repeats += len(pair_set(pairs) & met)
            byes = [h['a'] for h in history if h['b'] is None]
            for a, b in pairs:
                if b is None:
                    self.assertNotIn(a, byes)
                    history.append(m(a, None, 2, 0))
                else:
                    history.append(m(a, b, *rng.choice([(2, 0), (2, 1), (1, 2), (0, 2), (1, 1, 1)])))
            for p in list(active):
                if rng.random() < drop:
                    active.remove(p)
        return history, repeats

    def test_milhares_de_torneios_sem_repetir_e_com_a_tabela_coerente(self):
        rng = random.Random(20261225)
        for _ in range(4000):
            players = 'ABCDEFGH'[:rng.randrange(2, 9)]
            history, repeats = self.play(players, rng)
            self.assertEqual(repeats, 0)
            rows = standings(players, history)
            given = sum(6 if h['b'] and h['winner'] == 'draw' else 0 for h in history)   # 1+1 por empate, vezes 3
            wins = sum(h['winner'] != 'draw' for h in history)
            self.assertEqual(sum(r['points'] for r in rows), 3 * wins + given // 3)
            keys = [(r['points'], r['omw'], r['gw'], r['ogw']) for r in rows]
            self.assertEqual(keys, sorted(keys, reverse=True))
            self.assertTrue(all(FLOOR <= r[k] <= 1 for r in rows for k in ('omw', 'gw', 'ogw')))

    def test_com_desistencias_so_repete_quando_nao_ha_outro_jeito(self):
        rng = random.Random(7)
        for _ in range(3000):
            players = 'ABCDEFGH'[:rng.randrange(3, 9)]
            active, history = list(players), []
            for _round in range(3):
                if len(active) < 2:
                    break
                pairs = pairings(active, history, rng)
                met = pair_set((h['a'], h['b']) for h in history)
                byes = {h['a'] for h in history if h['b'] is None}
                if pair_set(pairs) & met:
                    self.assertFalse(self.solvable(active, met, byes), (active, history))
                history += [m(a, b, 2, 0) for a, b in pairs]
                active = [p for p in active if rng.random() > .2]

    def solvable(self, active, met, byes):
        """Conferencia independente, por forca bruta: existe rodada sem repetir ninguem?"""
        if not active:
            return True
        first, rest = active[0], active[1:]
        if len(active) % 2 and first not in byes and self.solvable(rest, met, byes):
            return True
        return any(frozenset((first, other)) not in met and self.solvable([p for p in rest if p != other], met, byes)
                   for other in rest)


class CircleTests(SimpleTestCase):
    def test_todos_contra_todos_uma_vez(self):
        for count in range(2, 9):
            players, met, free = list(range(count)), [], []
            for number in range(1, full_rounds(count) + 1):
                pairs = circle(players, number, random.Random(7))
                self.assertEqual(sorted(p for pair in pairs for p in pair if p is not None), players)
                met += [frozenset(pair) for pair in pairs if pair[1] is not None]
                free += [pair[0] for pair in pairs if pair[1] is None]
            self.assertEqual((len(met), len(set(met))), (count * (count - 1) // 2,) * 2)
            self.assertEqual(sorted(free), players if count % 2 else [])

    def test_quem_enfrentaria_o_desistente_folga(self):
        pairs = circle([1, 2, 3, 4, 5, 6], 2, random.Random(1), playing={1, 2, 3, 4, 5})
        self.assertEqual(sorted(p for pair in pairs for p in pair if p), [1, 2, 3, 4, 5])
        self.assertEqual(sum(pair[1] is None for pair in pairs), 1)
