"""LABORATORIO: o mesao das versoes, os degraus de mudancas, as listas que se leva e a leitura das derrotas."""
from collections import Counter

from laboratorio import comparar, forma, service
from laboratorio.models import Experiment
from laboratorio.planos import plan_for, slots

from .test_tipos import TiposBase


class VersoesTests(TiposBase):
    def changes(self, count=6):
        return [(self.bears[n].pk, self.new[n].pk) for n in range(count)]

    def steps(self, sizes=(2, 4, 6), games=40, **kwargs):
        return service.create_steps(self.ana, self.decks[0], self.changes(), sizes, 'medio', games, **kwargs)

    def test_mesao_senta_as_quatro_listas_e_todas_passam_por_todos_os_lugares(self):
        made = self.steps()
        self.assertEqual((made.kind, made.mode, made.games_total), ('versions', 'table', 40))
        self.assertEqual([entry['name'] for entry in made.lists['versions']], ['Lista de agora', 'Com 2 mudanças', 'Com 4 mudanças', 'Com 6 mudanças'])
        for size, entry in zip((0, 2, 4, 6), made.lists['versions']):
            cards = slots(entry)
            self.assertEqual(len(cards), 40)
            self.assertEqual(sum(card.pk in cards for card in self.new), size)
        plan, places = plan_for(made), Counter()
        for block in range(8):
            table = plan.table(0, block)
            around = list(table['foes'])
            around.insert(table['seat'], 0)
            self.assertEqual(sorted(around), [0, 1, 2, 3])
            places.update((number, place) for place, number in enumerate(around))
            for number, order in zip(around, table['orders']):
                self.assertCountEqual(order, slots(made.lists['versions'][number]))
        self.assertEqual(set(places.values()), {2})

    def test_partida_de_verdade_conta_a_vitoria_da_lista_certa(self):
        made = self.steps(sizes=(6,))
        self.assertEqual(made.mode, 'duel')
        Experiment.objects.filter(pk=made.pk).update(games_total=4)
        self.drain()
        made.refresh_from_db()
        self.assertEqual(made.status, 'done')
        result = comparar.build(made)
        self.assertEqual(sum(row['wins'] for row in result['arms']), result['decided'])
        self.assertTrue(self.client_page(made))
        self.assertTrue(made.games.exclude(story='').exists())

    def client_page(self, made):
        session = self.client.session
        session.update({'table_access': True, 'player_id': str(self.ana.id), 'pin_ok': str(self.ana.id)})
        session.save()
        page = self.client.get('/laboratorio/%s/' % made.pk)
        self.assertEqual(page.status_code, 200)
        return page

    def test_placar_e_o_que_se_leva(self):
        made = self.steps()
        self.fake(made, ['win'] * 4 + ['loss'] * 36, by=2)
        Experiment.objects.filter(pk=made.pk).update(status='done')
        made.refresh_from_db()
        result = comparar.build(made)
        self.assertEqual([row['wins'] for row in result['arms']], [4, 0, 36, 0])
        self.assertEqual(result['say']['kind'], 'good')
        self.assertIn('Com 4 mudanças', result['say']['text'])
        self.assertEqual([(number, name) for number, name, _ in service.variants(made)], [(1, 'Com 2 mudanças'), (2, 'Com 4 mudanças'), (3, 'Com 6 mudanças')])
        page = self.client_page(made)
        self.assertContains(page, 'id="labTake"')
        self.assertContains(page, 'Ganhou mais no teste')

    def test_contra_o_grupo_vira_troca_com_as_mesmas_partidas(self):
        made = self.steps(sizes=(2, 6), games=60, opponents=self.decks[1:3])
        self.assertEqual((made.kind, len(made.plan['arms'])), ('swap', 3))
        done = self.run_with(made, lambda arm, block: arm == 2 or block % 2 == 0)
        lists = service.variants(done)
        self.assertEqual([number for number, _, _ in lists], [1, 2])
        self.assertEqual(sum(card.pk in slots(lists[1][2]) for card in self.new), 6)
        self.assertContains(self.client_page(done), 'id="labTake"')

    def test_pedido_torto(self):
        for sizes, games in (((), 40), ((1, 2, 3, 4), 40), ((2,), 41)):
            with self.assertRaises(service.LabError):
                self.steps(sizes=sizes, games=games)

    def test_porque_perde_so_conta_o_que_e_mais_comum_na_derrota(self):
        made = self.ask()
        stuck = {str(bear.pk): [1, 0, 1] for bear in self.bears[:3]}
        self.fake(made, ['win'] * 10, turn=10, cmd=4, cards={str(bear.pk): [1, 1, 0] for bear in self.bears[5:9]})
        self.fake(made, ['loss'] * 10, start=10, turn=6, cmd=None, cards=stuck)
        out = forma.read(self.decks[0])
        self.assertEqual((out['games'], out['wins'], out['losses'], out['enough']), (20, 10, 10, True))
        self.assertEqual({row['id'] for row in out['reasons']}, {'cedo', 'criaturas', 'comandante', 'presas'})
        self.assertIn('Urso 05', [row['name'] for row in out['carry']])
        self.assertEqual({row['name'] for row in out['stuck']}, {'Urso 00', 'Urso 01', 'Urso 02'})

    def test_sem_partida_nao_quebra(self):
        self.assertEqual(forma.read(self.decks[0])['games'], 0)
