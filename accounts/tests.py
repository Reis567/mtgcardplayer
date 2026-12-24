from datetime import timedelta

from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from game.models import Game, GameAction, GamePlayer
from game.tests import TableTestCase, make_deck, make_game, make_profile


def finish(game, winner=None):
    """Termina a partida com vencedor (ou sem, como o encerramento manual)."""
    if winner:
        GamePlayer.objects.filter(id=winner.id).update(has_won=True)
        GamePlayer.objects.filter(game=game).exclude(id=winner.id).update(is_alive=False, has_lost=True)
    Game.objects.filter(id=game.id).update(status='finished', winner=winner, finished_at=timezone.now())


def age(game, days, minutes=30):
    """Joga a partida para o passado, com a ultima jogada `minutes` depois do inicio."""
    start = timezone.now() - timedelta(days=days)
    Game.objects.filter(id=game.id).update(created_at=start)
    GameAction.objects.filter(game=game).update(timestamp=start + timedelta(minutes=minutes))


class ProfilePageTests(TableTestCase):
    def setUp(self):
        self.ana = make_profile('Ana')
        self.bia = make_profile('Bia')
        self.caio = make_profile('Caio')
        self.green = make_deck(self.ana, 'Verde', colors='G')
        self.gruul = make_deck(self.ana, 'Gruul', colors='RG')
        self.blue = make_deck(self.bia, 'Azul', colors='U')
        self.black = make_deck(self.caio, 'Preto', colors='B')
        self.url = reverse('profile_detail', args=[self.ana.slug])

    def seed(self):
        """Da mais antiga para a mais nova: vitoria, derrota, sem resultado, vitoria, vitoria, em andamento."""
        two = [(self.ana, self.green), (self.bia, self.blue)]
        three = [(self.ana, self.gruul), (self.bia, self.blue), (self.caio, self.black)]
        game, seats = make_game(two); finish(game, seats[0]); age(game, 6, minutes=60)
        game, seats = make_game(three); finish(game, seats[2]); age(game, 5, minutes=90)
        game, seats = make_game(two); finish(game); age(game, 4, minutes=10)
        game, seats = make_game(three); finish(game, seats[0]); age(game, 3, minutes=30)
        game, seats = make_game(two); finish(game, seats[0]); age(game, 2, minutes=60)
        self.live, _ = make_game(two, lobby_name='Mesa aberta'); age(self.live, 1, minutes=5)

    def test_precisa_do_codigo_da_mesa(self):
        self.assertEqual(self.client.get(self.url).status_code, 302)

    def test_perfil_sem_partidas(self):
        self.login(self.ana)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        totals = response.context['totals']
        self.assertEqual((totals['games'], totals['won'], totals['rate']), (0, 0, None))
        self.assertContains(response, 'Nenhuma partida terminada')
        self.assertNotContains(response, 'Adversários')

    def test_numeros_do_jogador(self):
        self.seed()
        self.login(self.caio)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        history, totals = response.context['history'], response.context['totals']

        self.assertEqual({k: totals[k] for k in ('games', 'won', 'lost', 'none', 'live', 'decided')},
                         {'games': 6, 'won': 3, 'lost': 1, 'none': 1, 'live': 1, 'decided': 4})
        self.assertEqual(totals['rate'], 75)   # sem resultado e em andamento ficam fora da conta
        self.assertEqual((history['streak'], history['streak_kind'], history['best_streak']), (2, 'won', 2))
        self.assertEqual(history['form'], ['won', 'won', 'none', 'lost', 'won'])
        self.assertEqual(history['time_total'], '4 h 15 min')
        self.assertEqual(history['time_average'], '50 min')

        decks = {row['deck'].name: row for row in history['decks']}
        self.assertEqual([row['deck'].name for row in history['decks']], ['Verde', 'Gruul'])
        self.assertEqual((decks['Verde']['games'], decks['Verde']['won'], decks['Verde']['none'],
                          decks['Verde']['live'], decks['Verde']['rate']), (4, 2, 1, 1, 100))
        self.assertEqual((decks['Gruul']['games'], decks['Gruul']['won'], decks['Gruul']['lost'],
                          decks['Gruul']['rate']), (2, 1, 1, 50))

        colors = {row['letter']: row for row in history['colors']}
        self.assertEqual((colors['G']['games'], colors['R']['games']), (6, 2))
        self.assertEqual(colors['G']['share'], 100)

        rivals = {row['player'].nickname: row for row in history['rivals']}
        self.assertEqual((rivals['Bia']['games'], rivals['Bia']['won'], rivals['Bia']['their_wins']), (6, 3, 0))
        self.assertEqual((rivals['Caio']['games'], rivals['Caio']['won'], rivals['Caio']['their_wins']), (2, 1, 1))
        self.assertEqual([(row['size'], row['games'], row['rate']) for row in history['sizes']],
                         [(2, 4, 100), (3, 2, 50)])

        # A partida aberta aparece em "Em andamento", sem botoes para quem nao joga nela
        self.assertEqual([seat.game_id for seat in history['live']], [self.live.id])
        self.assertNotContains(response, reverse('game_close', args=[self.live.id]))
        self.assertContains(response, reverse('game_summary', args=[self.live.id]))

    def test_adversario_inativo_fica_fora_da_lista(self):
        self.seed()
        self.caio.active = False
        self.caio.save()
        self.login(self.bia)
        history = self.client.get(self.url).context['history']
        self.assertEqual([row['player'].nickname for row in history['rivals']], ['Bia'])
        self.assertEqual(history['totals']['games'], 6)

    def test_historico_filtra_e_pagina(self):
        self.seed()
        self.login(self.ana)
        page = self.client.get(self.url).context['page']
        self.assertEqual([seat.result for seat in page.object_list], ['won', 'won', 'none', 'lost', 'won'])
        lost = self.client.get(self.url + '?resultado=lost').context['page']
        self.assertEqual([seat.result for seat in lost.object_list], ['lost'])
        self.assertEqual(self.client.get(self.url + '?resultado=xyz&pagina=99').status_code, 200)

        for _ in range(20):
            game, seats = make_game([(self.ana, self.green), (self.bia, self.blue)])
            finish(game, seats[1])
        response = self.client.get(self.url + '?pagina=2')
        self.assertEqual(response.context['page'].paginator.count, 25)
        self.assertEqual(len(response.context['page'].object_list), 10)
        self.assertContains(response, 'pagina=1#historico')

    def test_consultas_nao_crescem_com_o_historico(self):
        self.seed()
        self.login(self.ana)
        self.client.get(self.url)   # aquece o cache da ultima jogada e os resumos das partidas
        # As 8 de antes e a que confere se as medias do grupo ainda valem
        with self.assertNumQueries(9):
            self.client.get(self.url)
        for _ in range(12):
            game, seats = make_game([(self.ana, self.green), (self.bia, self.blue), (self.caio, self.black)])
            finish(game, seats[0])
        self.client.get(self.url)
        with self.assertNumQueries(9):
            self.client.get(self.url)

    def test_analises_do_jogador(self):
        self.seed()
        self.login(self.ana)
        response = self.client.get(self.url)
        insights = response.context['insights']
        # So as 4 partidas com vencedor entram: 3 vitorias; o esperado e 1 em cada mesa (2, 3, 3 e 2 lugares)
        self.assertEqual((insights['games'], insights['won'], insights['rate'], insights['expected'], insights['solid']),
                         (4, 3, 75, 42, True))
        self.assertEqual([(row['label'], row['games']) for row in insights['places']], [('1º', 3), ('2º', 0), ('3º', 0)])
        # Sem turnos nem saidas no registro, os paineis que dependem deles nao aparecem
        self.assertEqual((insights['orders'], insights['exits']['count'], insights['turn'], insights['trend']), ([], 0, None, []))
        self.assertContains(response, 'Comparado com o grupo')
        self.assertNotContains(response, 'Por ordem de jogada')
        self.assertNotContains(response, 'Tempo por turno')

    def test_amostra_pequena_mostra_contagem_e_nao_porcentagem(self):
        self.seed()
        self.login(self.ana)
        response = self.client.get(reverse('profile_detail', args=[self.caio.slug]))
        totals, insights = response.context['totals'], response.context['insights']
        # Caio: 1 vitoria em 2 partidas com vencedor
        self.assertEqual((totals['decided'], totals['solid'], totals['rate_text']), (2, False, '1 de 2'))
        self.assertEqual((insights['games'], insights['solid'], insights['rate']), (2, False, None))
        self.assertContains(response, 'Vitórias com vencedor')
        self.assertContains(response, 'a partir de 3 partidas')
        self.assertNotContains(response, 'colocação média')

    def test_perfil_so_com_partida_sem_vencedor(self):
        game, _seats = make_game([(self.ana, self.green), (self.bia, self.blue)])
        finish(game)
        self.login(self.ana)
        response = self.client.get(self.url)
        self.assertEqual(response.context['insights'], {'games': 0})
        self.assertContains(response, 'depois da primeira partida que terminar com vencedor')

    def test_evolucao_so_com_cinco_partidas(self):
        for index in range(5):
            game, seats = make_game([(self.ana, self.green), (self.bia, self.blue)])
            finish(game, seats[index % 2]); age(game, 10 - index)
        self.login(self.ana)
        response = self.client.get(self.url)
        # Da mais antiga para a mais nova: V, D, V, D, V
        self.assertEqual(response.context['insights']['trend'], [[1, 100], [2, 50], [3, 67], [4, 50], [5, 60]])
        self.assertContains(response, 'id="insTrend"')


class GroupPageTests(TableTestCase):
    def setUp(self):
        self.ana = make_profile('Ana')
        self.bia = make_profile('Bia')
        self.caio = make_profile('Caio')
        self.green = make_deck(self.ana, 'Verde', colors='G')
        self.blue = make_deck(self.bia, 'Azul', colors='U')
        self.black = make_deck(self.caio, 'Preto', colors='BG')
        self.url = reverse('group_stats')

    def seed(self):
        two = [(self.ana, self.green), (self.bia, self.blue)]
        three = [(self.ana, self.green), (self.bia, self.blue), (self.caio, self.black)]
        game, seats = make_game(two); finish(game, seats[0]); age(game, 6, minutes=60)
        game, seats = make_game(three); finish(game, seats[2]); age(game, 5, minutes=90)
        game, seats = make_game(two); finish(game); age(game, 4, minutes=10)
        game, seats = make_game(three); finish(game, seats[0]); age(game, 3, minutes=30)
        game, seats = make_game(two); finish(game, seats[0]); age(game, 2, minutes=60)
        make_game(two)

    def test_precisa_do_codigo_da_mesa(self):
        self.assertEqual(self.client.get(self.url).status_code, 302)

    def test_grupo_sem_partidas(self):
        self.login(self.ana)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Ainda sem partidas com vencedor')
        self.assertNotContains(response, 'id="ranking"')

    def test_ranking_comandantes_e_cores(self):
        self.seed()
        self.login(self.ana)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        overview = response.context['overview']
        self.assertEqual(overview['counts'], {'done': 4, 'none': 1, 'live': 1})
        ranking = [(row['player'].nickname, row['won'], row['games'], row['record']['rate']) for row in overview['ranking']]
        # Caio tem 2 partidas: aparece a contagem, sem porcentagem
        self.assertEqual(ranking, [('Ana', 3, 4, 75), ('Caio', 1, 2, None), ('Bia', 0, 4, 0)])
        self.assertEqual([(row['commander'].name, row['games'], row['won']) for row in overview['commanders']],
                         [('Comandante de Verde', 4, 3), ('Comandante de Azul', 4, 0), ('Comandante de Preto', 2, 1)])
        self.assertEqual({row['letter']: row['decks'] for row in overview['colors']}, {'G': 6, 'U': 4, 'B': 2})
        self.assertEqual((overview['time_total'], overview['time_average']), ('4 h 00 min', '1 h 00 min'))
        self.assertEqual([row['label'] for row in response.context['records']], ['Partida mais longa', 'Mais turnos'])
        self.assertContains(response, 'href="/grupo/"')

    def test_perfil_inativo_fica_fora_do_ranking(self):
        self.seed()
        self.caio.active = False
        self.caio.save()
        self.login(self.ana)
        overview = self.client.get(self.url).context['overview']
        self.assertEqual([row['player'].nickname for row in overview['ranking']], ['Ana', 'Bia'])

    def test_consultas_nao_crescem_com_as_partidas(self):
        self.seed()
        self.login(self.ana)
        self.client.get(self.url)
        with CaptureQueriesContext(connection) as few:
            self.client.get(self.url)
        for _ in range(12):
            game, seats = make_game([(self.ana, self.green), (self.bia, self.blue), (self.caio, self.black)])
            finish(game, seats[0])
        self.client.get(self.url)
        with CaptureQueriesContext(connection) as many:
            self.client.get(self.url)
        self.assertEqual(len(many), len(few))
        self.assertLessEqual(len(many), 9)

    def test_resumos_frios_nao_consultam_por_partida(self):
        """Depois de reiniciar o servidor os resumos sao refeitos: o custo e por lote, nao por partida."""
        from game import insights
        self.seed()
        self.login(self.ana)

        def cold():
            insights._digest_cache.clear()
            insights._group_cache.clear()
            with CaptureQueriesContext(connection) as queries:
                self.assertEqual(self.client.get(self.url).status_code, 200)
            return len(queries)

        self.client.get(self.url)
        few = cold()
        for _ in range(12):
            game, seats = make_game([(self.ana, self.green), (self.bia, self.blue), (self.caio, self.black)])
            finish(game, seats[0])
        self.assertEqual(cold(), few)

    def test_uma_partida_so_nao_vira_recorde(self):
        game, seats = make_game([(self.ana, self.green), (self.bia, self.blue)], lobby_name='Mesa única')
        finish(game, seats[0]); age(game, 1, minutes=45)
        self.login(self.ana)
        response = self.client.get(self.url)
        self.assertEqual(response.context['overview']['counts']['done'], 1)
        # "Mais longa" e "mais turnos" nao fazem sentido com uma partida; a duracao ja esta no topo
        self.assertEqual(response.context['records'], [])
        self.assertContains(response, 'Duração da partida')
        self.assertNotContains(response, 'id="recordes"')
        row = response.context['overview']['ranking'][0]
        self.assertEqual((row['player'].nickname, row['record']['text'], row['record']['rate'], row['place_text']),
                         ('Ana', '1 de 1', None, '1º'))
