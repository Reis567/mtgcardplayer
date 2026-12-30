"""LABORATORIO: Troca, Dupla, Quantidade, Combinacoes, Todos contra todos: o que cada um joga, quando para e o que diz."""
import random
import shutil
import subprocess
import json
import math
from pathlib import Path
from unittest import mock, skipUnless

from django.conf import settings
from django.urls import reverse

from decks.models import Deck
from laboratorio import comparar, jobs, narrar, report, rever, service, trabalhos, worker as W
from laboratorio.models import Experiment, ExperimentGame, Job
from laboratorio.planos import FINAL, FINAL_BLOCKS, plan_for

from .test_fila import make_card
from .test_laboratorio import LabBase


class TiposBase(LabBase):
    def setUp(self):
        super().setUp()
        self.new = [make_card('Nova %02d' % n, cmc=2, cost='{1}{G}', power='3', toughness='3') for n in range(6)]
        self.common = (self.ana, self.decks[0], self.decks[1:4], 'duel', 'medio', 'any')

    def swap(self, blocks=60, out=1, options=1, **kwargs):
        return service.create_swap(*self.common, blocks, [bear.pk for bear in self.bears[:out]],
                                   [[self.new[n + place].pk for place in range(out)] for n in range(options)], **kwargs)

    def run_with(self, made, wins, limit=3000):
        """Roda a fila com resultado combinado: wins(arm, block) -> venceu? Devolve o teste relido."""
        def play(row, arm, block, lab):
            return {'result': 'win' if wins(arm, block) else 'loss', 'seconds': 1,
                    'data': {'turn': 7, 'end': 'vitoria', 'foes': [0], 'cards': {}, 'lands': [1, 2, 3, 4]}}
        with mock.patch.object(trabalhos, 'play_experiment_game', side_effect=play):
            self.drain(limit)
        made.refresh_from_db()
        self.assertEqual(made.status, 'done')
        return made


class TrocaTests(TiposBase):
    def test_mesmas_sementes_e_so_a_carta_muda(self):
        made = self.swap(out=2, options=2)
        plan = plan_for(made)
        for block in range(6):
            tables = [plan.table(arm, block) for arm in range(3)]
            slots, top, every = tables[0]['watch']
            self.assertEqual({table['seat'] for table in tables}, {tables[0]['seat']})
            seat = tables[0]['seat']
            for table in tables[1:]:
                self.assertEqual(table['orders'][1 - seat], tables[0]['orders'][1 - seat])       # o adversario tem o mesmo grimorio
                changed = [slot for slot, one, two in zip(table['slots'], tables[0]['orders'][seat], table['orders'][seat]) if one != two]
                self.assertEqual(sorted(changed), slots)
            self.assertTrue(set(tables[0]['slots'][:top]) & set(slots))

    def test_diferenca_grande_para_cedo_e_conclui(self):
        made = self.run_with(self.swap(120), lambda arm, block: arm == 1 or block % 3 == 0)
        out = report.build(made)
        self.assertEqual((out['say']['kind'], out['versus'][0]['verdict'], out['stop']['why']), ('good', 'above', 'certo'))
        self.assertEqual(made.games.count(), 60)                   # um quarto dos 120 blocos, com as duas listas
        self.assertFalse(service.can_extend(made, False))

    def test_listas_iguais_nao_concluem_e_da_para_aumentar(self):
        rng = random.Random(3)
        luck = [rng.random() < .5 for _ in range(400)]
        made = self.run_with(self.swap(60, every=True), lambda arm, block: luck[block] if block % 4 else luck[block + arm])
        self.assertEqual((report.build(made)['say']['kind'], made.games.count()), ('flat', 120))
        service.extend(made)
        made = self.run_with(made, lambda arm, block: luck[block])
        self.assertEqual((made.games.count(), made.games_total), (240, 240))
        service.extend(made)
        made = self.run_with(made, lambda arm, block: luck[block])
        self.assertEqual(made.games.count(), 480)
        with self.assertRaisesMessage(service.LabError, 'máximo de vezes'):
            service.extend(made)

    def test_opcao_perdedora_para_de_jogar(self):
        made = self.run_with(self.swap(60, options=2), lambda arm, block: arm != 1 and (block % 2 or arm == 0 and block % 4 == 0 or arm == 2 and block % 4 == 2))
        counts = [made.games.filter(arm=arm).count() for arm in range(3)]
        self.assertEqual(counts[0], counts[2])
        self.assertLess(counts[1], counts[0])

    def test_partida_quebrada_e_reposta_e_nao_vira_derrota(self):
        made = self.swap(60, every=True)

        def play(row, arm, block, lab):
            broke = block == 5 and arm == 1
            return {'result': 'none' if broke else 'win', 'seconds': 1, 'data': {'turn': 7, 'end': 'tempo' if broke else 'vitoria', 'foes': [0]}}
        with mock.patch.object(trabalhos, 'play_experiment_game', side_effect=play):
            self.drain(400)
        made.refresh_from_db()
        out = report.build(made)
        self.assertEqual((made.status, out['blocks'], out['broken'], out['versus'][0]['minus']), ('done', 60, 1, 0))

    def test_copia_a_partida_em_que_nada_mudaria(self):
        made = self.swap(60, every=True)
        calls = []

        def play(row, arm, block, lab):
            calls.append((arm, block))
            return {'result': 'win', 'seconds': 2, 'data': {'turn': 7, 'end': 'vitoria', 'foes': [0], 'same': block % 2 == 0}}
        with mock.patch.object(trabalhos, 'play_experiment_game', side_effect=play):
            self.drain(400)
        self.assertFalse([block for arm, block in calls if arm == 1 and block % 2 == 0])
        self.assertEqual(report.build(Experiment.objects.get(pk=made.pk))['copied'], 30)

    def test_carta_que_o_bot_nao_joga_anula_a_conclusao(self):
        made = service.create_swap(*self.common, 60, [self.bears[0].pk], [[self.odd.pk]])
        made = self.run_with(made, lambda arm, block: arm == 0)
        self.assertIn('não vale como resposta', report.build(made)['say']['text'])

    def test_pedidos_errados(self):
        blue = make_card('Azul', cost='{U}', identity='U')
        for out, options, text in (([], [[self.new[0].pk]], 'pelo menos uma'), ([self.bears[0].pk], [[blue.pk]], 'cores'),
                                   ([self.bears[0].pk], [[self.bears[1].pk]], 'já está no deck'), ([self.new[0].pk], [[]], 'não está mais no deck'),
                                   ([self.bears[0].pk, self.bears[1].pk], [[self.new[0].pk]], 'Saem 2 e entram 1'),
                                   ([self.bears[0].pk], [[], []], 'iguais')):
            with self.assertRaisesMessage(service.LabError, text):
                service.create_swap(*self.common, 60, out, options)

    def test_versao_antiga(self):
        old = self.ask()
        self.decks[0].all_cards.filter(card=self.bears[0]).update(card=self.new[0])
        made = service.create_version(self.ana, self.decks[0], *[service.before_of(old)[0]], self.decks[1:4], 'duel', 'medio', 'any', 60, 'Antiga')
        self.assertEqual(list(made.plan['arms'][1]['swap'].values()), [self.bears[0].pk])
        made = self.run_with(made, lambda arm, block: arm == 0)
        self.assertIn('A lista de agora é melhor', report.build(made)['say']['text'])
        with self.assertRaisesMessage(service.LabError, 'iguais'):
            service.create_version(self.ana, self.decks[0], service.snapshot(self.decks[0]), self.decks[1:4], 'duel', 'medio', 'any', 60)


class OutrosTests(TiposBase):
    def test_dupla_que_so_rende_junta(self):
        made = service.create_pair(*self.common, 80, [self.bears[0].pk, self.new[0].pk], [self.bears[1].pk])
        table = plan_for(made).table(3, 0)
        near = table['orders'][table['seat']][:14]
        self.assertIn(self.bears[0].pk, near)
        self.assertIn(self.new[0].pk, near)
        made = self.run_with(made, lambda arm, block: block % 5 == 0 or arm == 3)
        out = report.build(made)
        self.assertEqual((out['say']['kind'], out['synergy']['verdict']), ('good', 'above'))

    def test_quantidade_acha_o_ponto(self):
        made = service.create_amount(*self.common, 80, 'lands', '2')
        self.assertEqual((made.plan['now'], made.plan['steps']), (16, [0, -4, -2, 2, 4]))
        plan = plan_for(made)
        lands = []
        for arm in range(5):
            table = plan.table(arm, 3)
            deck = table['orders'][table['seat']]
            lands.append(deck.count(self.forest.pk))
            self.assertEqual(len(deck), 40)
        self.assertEqual(lands, [16, 12, 14, 18, 20])
        made = self.run_with(made, lambda arm, block: arm in (3, 4) or block % 3 == 0)
        out = report.build(made)
        self.assertEqual([row['name'] for row in out['rows'] if row['verdict'] == 'above'], [18, 20])
        self.assertIn('Mude a quantidade', out['say']['text'])

    def test_combinacoes_acha_a_boa_e_confirma_em_partidas_novas(self):
        made = service.create_combo(*self.common, 240, [bear.pk for bear in self.bears[:2]], [card.pk for card in self.new[:4]])
        rng, good = random.Random(8), {3, 5}
        chance = {arm: .75 if arm in good else .35 for arm in range(6)}
        luck = {(arm, block): rng.random() for arm in range(6) for block in range(300)}
        base = [rng.random() for _ in range(300)]
        made = self.run_with(made, lambda arm, block: luck[arm, block] < chance[arm] if arm < FINAL else base[block - FINAL_BLOCKS] < (.75 if arm > FINAL else .35))
        out = report.build(made)
        self.assertEqual((sorted(out['enter']), sorted(out['leave'])), (['Nova 01', 'Nova 03'], ['Urso 00', 'Urso 01']))
        self.assertEqual((out['say']['kind'], out['options']), ('good', 15))
        self.assertLessEqual(made.games.filter(arm__lt=FINAL).count(), 246)
        self.assertTrue(set(made.games.filter(arm__gte=FINAL).values_list('block', flat=True)).isdisjoint(
            made.games.filter(arm__lt=FINAL).values_list('block', flat=True)))

    def test_combinacoes_sem_candidata_boa_nao_troca(self):
        made = service.create_combo(*self.common, 120, [self.bears[0].pk], [card.pk for card in self.new[:3]])
        made = self.run_with(made, lambda arm, block: arm == 0)
        self.assertIn('nenhuma candidata se mostrou melhor', report.build(made)['say']['text'])
        self.assertFalse(made.games.filter(arm__gte=FINAL).exists())

    def test_todos_contra_todos(self):
        made = service.create_matrix(self.ana, self.decks[:4], 'medio', 20)
        self.assertEqual(made.games_total, 120)
        made = self.run_with(made, lambda arm, block: arm < 3 or block % 2)       # o primeiro deck ganha as tres duplas dele
        out = report.build(made)
        self.assertEqual((out['ranked'][0]['name'], out['ranked'][0]['verdict'], out['ranked'][0]['wins']), ('Deck 0', 'above', 60))
        self.assertEqual(out['table'][1]['cells'][0]['wins'], 0)
        self.assertFalse(service.can_extend(made))

    def test_torneio_passa_na_frente(self):
        self.swap()
        order = []

        def play(row, arm, block, lab):
            order.append('lab')
            if len(order) == 2:
                jobs.enqueue('torneio-teste', priority=10)
            return {'result': 'win', 'seconds': 1, 'data': {'foes': [0], 'end': 'vitoria'}}

        @jobs.handler('torneio-teste')
        def cup(job, lab):
            order.append('torneio')
            return {}
        with mock.patch.object(trabalhos, 'play_experiment_game', side_effect=play):
            worker = W.Worker()
            for _ in range(5):
                worker.run_one()
        self.assertEqual(order, ['lab', 'lab', 'torneio', 'lab', 'lab'])


class LanceALanceTests(TiposBase):
    def test_custo_de_mana_nao_vira_nome(self):
        """{1} e custo, nao o jogador do assento 1; vale tambem para as partidas guardadas com o marcador antigo."""
        names = {0: 'Azul', 1: 'Verde'}
        for text, want in (
                ('«0» conjurou Urso por {1}{G}', 'Azul conjurou Urso por {1}{G}'), ('«1» conjurou Anel por {1}', 'Verde conjurou Anel por {1}'),
                ('{0} conjurou Urso por {1}{G}: {1} sacrificou Lobo', 'Azul conjurou Urso por {1}{G}: Verde sacrificou Lobo'),
                ('{0} ativou Urso ({1}, Sacrifice Urso): destruiu Lobo (de {1})', 'Azul ativou Urso ({1}, Sacrifice Urso): destruiu Lobo (de Verde)'),
                ('{1}: gatilho de Lobo ({0} conjurou Urso): comprou 1 carta', 'Verde: gatilho de Lobo (Azul conjurou Urso): comprou 1 carta')):
            self.assertEqual(narrar.named(text, names), want)
        line = rever.turns([[1, 0, '«0» conjurou <b> por {1}{G}']], {0: ('Azul', True), 1: ('Verde', False)})[0]['lines'][0]
        self.assertIn('card-symbols/1.svg', line[0])
        self.assertIn('&lt;b&gt;', line[0])
        self.assertTrue(line[1])


class DeVerdadeTests(TiposBase):
    def test_troca_jogada_pelos_bots(self):
        """Partidas de verdade: as listas comparadas passam pelo mesmo comeco e a historia fica guardada."""
        made = self.swap(60)
        Experiment.objects.filter(pk=made.pk).update(plan={**made.plan, 'blocks': 1})
        self.drain()
        made.refresh_from_db()
        self.assertEqual((made.status, made.games.count()), ('done', 2))
        one, two = made.games.order_by('arm')
        self.assertEqual((one.data['foes'], one.data['began'], one.data['mull']), (two.data['foes'], two.data['began'], two.data['mull']))
        page = rever.page(made, one.number)
        if page is not None:
            # Carta em teste que nao apareceu: a segunda e copia da primeira, sem historia propria
            self.assertEqual(len(page['columns']), 1 if two.data.get('copied') else 2)

    def test_atalho_de_copia_e_igual_a_jogar(self):
        """Quando a partida diz que a troca nao mudaria nada, joga a outra mesmo assim e confere que e identica."""
        class Lab(W.Lab):
            def beat(self, *args):
                pass
        made = self.swap(60)
        service.stop(made)
        lab, proved = Lab.__new__(Lab), 0
        with mock.patch('laboratorio.planos.TOP', 40), mock.patch('laboratorio.planos.Arms.top', 40):       # longe do topo: quase nunca aparece
            for block in range(12):
                first = trabalhos.play_experiment_game(made, 0, block, lab)
                if first['data'].get('same'):
                    other = trabalhos.play_experiment_game(made, 1, block, lab)
                    self.assertEqual((first['result'], first['story'], first['data']), (other['result'], other['story'], other['data']))
                    proved += 1
                    if proved == 2:
                        break
        self.assertTrue(proved)


class PaginasTiposTests(TiposBase):
    def setUp(self):
        super().setUp()
        session = self.client.session
        session.update({'table_access': True, 'player_id': str(self.ana.pk), 'pin_ok': str(self.ana.pk)})
        session.save()

    def test_todos_os_formularios_abrem(self):
        for slug in ('confronto', 'troca', 'combinacoes', 'dupla', 'quantidade', 'versao', 'todos'):
            page = self.client.get(reverse('lab_new', args=[slug]), {'deck': str(self.decks[0].pk), 'out': str(self.bears[0].pk)})
            self.assertContains(page, 'Começar o teste')
        self.assertEqual(self.client.get(reverse('lab_new', args=['nada'])).status_code, 404)

    def test_pedir_cada_tipo_pela_pagina(self):
        base = {'deck': str(self.decks[0].pk), 'foes': [str(deck.pk) for deck in self.decks[1:4]], 'mode': 'duel', 'level': 'bom', 'first': 'any'}
        bears, new = [str(card.pk) for card in self.bears], [str(card.pk) for card in self.new]
        old = self.finished(['win'] * 20)
        self.decks[0].all_cards.filter(card=self.bears[9]).update(card=self.new[5])
        for slug, extra, kind in (('troca', {'out': bears[0], 'option': [new[0], ''], 'games': 60}, 'swap'),
                                  ('combinacoes', {'out': bears[0], 'into': ','.join(new[:3]), 'games': 120}, 'combo'),
                                  ('dupla', {'pair': bears[0] + ',' + new[0], 'out': bears[1], 'games': 40}, 'pair'),
                                  ('quantidade', {'what': 'lands', 'spread': '2', 'games': 40}, 'amount'),
                                  ('versao', {'before': str(old.pk), 'games': 60}, 'swap'), ('todos', {'games': 4}, 'matrix')):
            answer = self.client.post(reverse('lab_new', args=[slug]), {**base, **extra}, headers={'X-Requested-With': 'XMLHttpRequest'})
            self.assertEqual(answer.status_code, 200, answer.content)
            made = Experiment.objects.first()
            self.assertEqual(made.kind, kind)
            self.assertContains(self.client.get(answer.json()['url']), 'id="labStatus"')
            made = self.run_with(made, lambda arm, block: (arm + block) % 3 == 0)
            page = self.client.get(reverse('lab_experiment', args=[made.pk]))
            self.assertContains(page, 'id="labSay"')
            self.assertEqual(self.client.get(reverse('lab_live', args=[made.pk])).status_code, 200)
        self.assertContains(self.client.get(reverse('lab')), 'O que você quer descobrir')

    def test_erro_volta_em_json(self):
        answer = self.client.post(reverse('lab_new', args=['troca']), {'deck': str(self.decks[0].pk)}, headers={'X-Requested-With': 'XMLHttpRequest'})
        self.assertEqual((answer.status_code, 'adversário' in answer.json()['error']), (400, True))

    def test_cartas_do_deck_e_conferencia(self):
        made = self.client.get(reverse('lab_deck'), {'deck': str(self.decks[0].pk)}).json()
        self.assertEqual((made['counts']['lands'], len(made['cards'])), (16, 25))
        blue = make_card('Azul', cost='{U}', identity='U')
        rows = self.client.get(reverse('lab_cards'), {'deck': str(self.decks[0].pk), 'ids': '%d,%d,%d' % (blue.pk, self.bears[0].pk, self.odd.pk)}).json()['cards']
        self.assertIn('cores', rows[0]['problem'])
        self.assertEqual((rows[1]['here'], rows[2]['bot']), (True, 'none'))

    def test_ritmo_abre(self):
        self.assertContains(self.client.get(reverse('lab_rhythm'), {'deck': str(self.decks[0].pk)}), 'labRhythmData')


@skipUnless(shutil.which('node'), 'sem node')
class RitmoTests(LabBase):
    def run_node(self, code, deck):
        source = Path(settings.BASE_DIR, 'static', 'js', 'laboratorio-ritmo.js').as_posix()
        out = subprocess.run(['node', '-e', 'const e=require(%s),deck=JSON.parse(require("fs").readFileSync(0));console.log(JSON.stringify((()=>{%s})()))'
                              % (json.dumps(source), code)], input=json.dumps(deck), capture_output=True, text=True, encoding='utf-8', timeout=120)
        self.assertEqual(out.returncode, 0, out.stderr[-600:])
        return json.loads(out.stdout)

    def test_mao_inicial_bate_com_a_conta_exata(self):
        from laboratorio.ritmo import deck_data
        deck = deck_data(self.decks[0])
        self.assertEqual((deck['lands'], deck['size']), (16, 40))
        made = self.run_node('return e.simulate(deck,{games:20000,seed:3})', deck)
        for lands in range(8):
            exact = math.comb(16, lands) * math.comb(24, 7 - lands) / math.comb(40, 7)
            self.assertAlmostEqual(made['first'][lands] / 20000, exact, delta=4 * math.sqrt(exact * (1 - exact) / 20000) + 1e-9)

    def test_pagar_bate_com_a_forca_bruta(self):
        """payable() e pay() contra tentar todas as distribuicoes."""
        wrong = self.run_node('''
            const r=e.rng(5),pick=n=>Math.floor(r()*n);let wrong=0,yes=0;
            const brute=(p,s,used=0)=>!p.length||s.some((x,i)=>!(used>>i&1)&&(x.m&p[0])&&brute(p.slice(1),s,used|1<<i));
            for(let t=0;t<4000;t++){const s=Array.from({length:pick(6)},()=>({m:pick(32),a:1})),p=Array.from({length:pick(4)},()=>1+pick(31)),c={c:p.length+pick(3),p};
            const want=c.c<=s.length&&brute(p,s);yes+=want;if(e.payable(c,s,s.length)!==want||!!e.pay(c,s)!==want)wrong++}
            return [wrong,yes]''', {})
        self.assertEqual(wrong[0], 0)
        self.assertGreater(wrong[1], 400)
