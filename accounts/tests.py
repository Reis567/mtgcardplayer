from datetime import timedelta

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
        self.client.get(self.url)   # aquece o cache da ultima jogada
        with self.assertNumQueries(8):
            self.client.get(self.url)
        for _ in range(12):
            game, seats = make_game([(self.ana, self.green), (self.bia, self.blue), (self.caio, self.black)])
            finish(game, seats[0])
        self.client.get(self.url)
        with self.assertNumQueries(8):
            self.client.get(self.url)
