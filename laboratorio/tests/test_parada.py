"""LABORATORIO: o teste que para sozinho (parada.py): o erro que a regra permite, quando para e o que a pagina diz."""
import math
import random

from django.test import SimpleTestCase
from django.urls import reverse

from laboratorio import comparar, evidence, parada, pares, report, service
from laboratorio.models import Experiment
from laboratorio.numbers import _binom_cdf
from laboratorio.planos import plan_for

from .test_tipos import TiposBase


def limits(size, base, alpha):
    """(vitorias ate onde e 'abaixo', a partir de onde e 'acima')"""
    low, high = -1, size + 1
    while _binom_cdf(low + 1, size, base) <= alpha / 2:
        low += 1
    while 1 - _binom_cdf(high - 2, size, base) <= alpha / 2:
        high -= 1
    return low, high


def odds(total, base, true, stop=True, extended=False):
    """Conta exata: (chance de concluir, chance de desistir, partidas em media) quando a chance real e `true`."""
    ladder = parada.steps(total)
    if not extended:
        ladder = [step for step in ladder if step[0] <= total]
    here, at, said, quit_, games = {0: 1.0}, 0, 0.0, 0.0, 0.0
    for size, alpha in ladder:
        for _ in range(size - at):
            after = {}
            for wins, chance in here.items():
                after[wins] = after.get(wins, 0) + chance * (1 - true)
                after[wins + 1] = after.get(wins + 1, 0) + chance * true
            here = after
        at, (low, high), kept = size, limits(size, base, alpha), {}
        for wins, chance in here.items():
            if wins <= low or wins >= high:
                said, games = said + chance, games + chance * size
            elif stop and parada.far((wins - size * base) / math.sqrt(size * base * (1 - base)), size, total, dict(ladder)[total]):
                quit_, games = quit_ + chance, games + chance * size
            else:
                kept[wins] = chance
        here = kept
    return said, quit_, games + sum(here.values()) * at


class ContaTests(SimpleTestCase):
    def test_sem_diferenca_o_erro_somado_fica_abaixo_de_cinco_por_cento(self):
        for base in (1 / 2, 1 / 3, 1 / 4):
            for total in (20, 40, 80, 160):
                # como se ninguem respeitasse a parada por desistencia e ainda dobrasse as partidas duas vezes
                self.assertLess(odds(total, base, base, stop=False, extended=True)[0], 0.05, (base, total))

    def test_poupa_partidas_sem_perder_o_que_o_teste_enxergava(self):
        for base, true in ((0.25, 0.25), (0.25, 0.4), (0.5, 0.65), (0.5, 0.5)):
            said, _, games = odds(160, base, true)
            low, high = limits(160, base, 0.024)                                       # a regra antiga: tudo, e uma conferida no fim
            before = _binom_cdf(low, 160, true) + 1 - _binom_cdf(high - 1, 160, true)
            self.assertGreater(said, before - 0.02)
            self.assertLess(games, 125)

    def test_duas_listas_iguais(self):
        rng, wrong, saved = random.Random(4), 0, 0
        for _ in range(1500):
            draws = [rng.random() for _ in range(240)]
            outcomes = [(draw < .3 or draw < .4, draw < .3 or .4 <= draw < .5) for draw in draws]
            ladder = parada.steps(60)
            wrong += bool(pares.judge(outcomes, 60, 1, ladder)['verdict'])
            saved += any(pares.judge(outcomes[:size], 60, 1, ladder)['far'] for size, _ in ladder[:3])
        self.assertLess(wrong / 1500, 0.05)
        self.assertGreater(saved / 1500, 0.5)

    def test_conferidas_so_em_volta_completa(self):
        self.assertEqual([size for size, _ in parada.steps(160)], [40, 80, 120, 160, 320, 640])
        self.assertEqual([size for size, _ in parada.steps(20)], [16, 20, 40, 80])
        self.assertTrue(all(size % 6 == 0 for size, _ in parada.steps(160, 6)[:3]))

    def test_so_olha_nas_conferidas(self):
        ladder = parada.steps(80)
        self.assertEqual(parada.rate([True] * 19, .5, 80, ladder)['verdict'], '')
        self.assertEqual(parada.rate([True] * 20, .5, 80, ladder)['verdict'], 'above')
        self.assertEqual(parada.rate([None] * 12 + [True] * 8, .5, 80, ladder, least=15)['verdict'], '')
        # uma conclusao que as partidas seguintes desmentem nao fica
        self.assertEqual(parada.rate([True] * 20 + [False] * 40, .5, 80, ladder)['verdict'], '')


class PararTests(TiposBase):
    def page(self, made):
        session = self.client.session
        session.update({'table_access': True, 'player_id': str(self.ana.id), 'pin_ok': [str(self.ana.id)]})
        session.save()
        return self.client.get(reverse('lab_experiment', args=[made.pk]))

    def test_confronto_para_quando_fica_claro_e_continua_se_pedirem(self):
        made = self.run_with(self.ask(80), lambda arm, block: block % 10 != 0)
        out = report.build(made)
        self.assertEqual((made.games.count(), out['overall']['verdict'], out['stop']['why'], out['stop']['saved']), (24, 'above', 'certo', 56))
        page = self.page(made)
        self.assertContains(page, 'Parou sozinho com 24 de 80 partidas')
        self.assertContains(page, 'id="labFinish"')
        self.assertFalse(service.can_extend(made))
        self.client.post(reverse('lab_action', args=[made.pk, 'todas']))
        made = self.run_with(made, lambda arm, block: block % 10 != 0)
        self.assertEqual((made.games.count(), made.games_total, report.build(made)['stop']), (80, 80, None))
        self.assertEqual(report.build(made)['overall']['verdict'], 'above')
        with self.assertRaisesMessage(service.LabError, 'já jogou todas'):
            service.play_all(made)

    def test_confronto_equilibrado_desiste_sem_concluir(self):
        made = self.run_with(self.ask(160), lambda arm, block: block % 2 == 0)
        out = report.build(made)
        self.assertLess(made.games.count(), 160)
        self.assertEqual((out['overall']['verdict'], out['stop']['why']), ('', 'longe'))
        self.assertContains(self.page(made), 'dificilmente dariam uma conclusão')

    def test_jogar_todas(self):
        made = self.run_with(service.create(self.ana, self.decks[0], self.decks[1:4], 'duel', 'medio', 40, every=True), lambda arm, block: True)
        self.assertEqual((made.games.count(), report.build(made)['overall']['verdict']), (40, 'above'))

    def test_pedir_todas_com_o_teste_andando(self):
        made = self.ask(40)

        def wins(arm, block):
            if block == 17:                  # na partida que seria a ultima
                service.play_all(Experiment.objects.get(pk=made.pk))
            return True
        self.assertEqual(self.run_with(made, wins).games.count(), 40)

    def test_confronto_antigo_joga_tudo_como_antes(self):
        made = self.ask(40)
        Experiment.objects.filter(pk=made.pk).update(plan={})
        made = self.run_with(made, lambda arm, block: True)
        self.assertEqual((made.games.count(), report.build(made)['stop']), (40, None))

    def test_troca_antiga_segue_a_escada_dela_e_pode_ir_ate_o_fim(self):
        made = self.swap(60)
        plan = {key: value for key, value in made.plan.items() if key != 'rule'}
        Experiment.objects.filter(pk=made.pk).update(plan=plan)
        made = self.run_with(made, lambda arm, block: arm == 1)
        self.assertEqual((made.games.count(), report.build(made)['stop']['why']), (60, 'certo'))
        service.play_all(made)
        self.assertEqual(self.run_with(made, lambda arm, block: arm == 1).games.count(), 120)

    def test_troca_igual_desiste_no_meio_e_nunca_num_bloco_pela_metade(self):
        made = self.run_with(self.swap(120, options=2), lambda arm, block: block % 2 == 0)
        out, counts = report.build(made), {made.games.filter(arm=arm).count() for arm in range(3)}
        self.assertEqual((len(counts), out['say']['kind'], out['stop']['why']), (1, 'flat', 'longe'))
        self.assertLess(counts.pop(), 120)
        self.assertEqual([row['delta'] for row in out['versus']], [0, 0])

    def test_dupla_quantidade_e_combinacoes(self):
        pair = service.create_pair(*self.common, 80, [bear.pk for bear in self.bears[:2]])
        amount = service.create_amount(*self.common, 80, 'lands', '2')
        for made in (pair, amount):
            made = self.run_with(made, lambda arm, block: block % 3 == 0)
            self.assertLess(made.games.count(), made.games_total)
            self.assertEqual(report.build(made)['stop']['why'], 'longe')
            self.assertEqual(self.page(made).status_code, 200)

    def test_mesao_para_quando_todas_tem_resposta(self):
        made = service.create_steps(self.ana, self.decks[0], [(self.bears[n].pk, self.new[n].pk) for n in range(6)], (2, 4, 6), 'medio', 160)
        self.fake(made, ['win'] * 40)
        made = self.run_with(made, lambda arm, block: True)
        out = comparar.build(made)
        self.assertEqual((made.games.count(), out['say']['kind'], out['stop']['why']), (40, 'bad', 'certo'))

    def test_todos_contra_todos_para_em_volta_completa(self):
        made = service.create_matrix(self.ana, self.decks[:3], 'medio', 20)
        made = self.run_with(made, lambda arm, block: (arm + block) % 2 == 0)
        plan = plan_for(made)
        self.assertEqual(made.games.count() % (2 * len(plan.pairs)), 0)
        self.assertLess(made.games.count(), 60)
        out = report.build(made)
        self.assertEqual((out['stop']['why'], out['say']['kind']), ('longe', 'flat'))
        self.assertEqual(out['each'], made.games.count() // 3)

    def test_previa_desde_o_comeco(self):
        made = self.swap(60)
        for arm in (0, 1):
            self.fake_arm(made, arm, ['win'] * 3 + ['loss'] * 5 if arm else ['win', 'loss'] * 4)
        out = report.build(made)
        self.assertEqual(out['say']['kind'], 'wait')
        self.assertIn('Por enquanto, em 8 mesas: Lista de agora 4 e Nova 00 3.', out['say']['text'])
        self.assertContains(self.page(made), 'Para sozinho quando o resultado ficar claro')

    def test_troca_que_parou_cedo_vale_como_testada(self):
        made = self.run_with(self.swap(60), lambda arm, block: arm == 1)
        row, = evidence.results_of(made)
        self.assertEqual((row['tables'], row['better']), (18, True))
        lost = self.run_with(self.swap(60), lambda arm, block: arm == 0)
        self.assertFalse(evidence.results_of(lost)[0]['better'])

    def fake_arm(self, made, arm, results):
        from laboratorio.models import ExperimentGame
        ExperimentGame.objects.bulk_create([ExperimentGame(experiment=made, number=100 * arm + n, arm=arm, block=n, result=result, seconds=5,
                                                           data={'turn': 8, 'end': 'vitoria', 'foes': [0]}) for n, result in enumerate(results)])
