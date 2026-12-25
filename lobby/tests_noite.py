"""NOITE: "Jogar agora", lugar guardado e mesa equilibrada."""
from django.urls import reverse

from engine.bot.tests import make_deck
from game.models import Game
from game.tests import TableTestCase, make_game, make_profile

from .solo import quick_deck


class QuickPlayTests(TableTestCase):
    def setUp(self):
        self.ana, self.bia, self.novo = (make_profile(name) for name in ('Ana', 'Bia', 'Novo'))
        self.url = reverse('quick_play')

    def test_perfil_sem_deck_cai_na_mesa_com_o_deck_mais_jogado_do_grupo(self):
        deck = make_deck(self.ana, 'Deck da Ana')
        make_deck(self.bia, 'Deck da Bia')
        game, _ = make_game([(self.ana, deck)])
        Game.objects.filter(id=game.id).update(status='finished')
        self.login(self.novo)
        self.assertContains(self.client.get(reverse('lobby_list')), 'Você com Deck da Ana, de Ana, contra um bot Médio')
        response = self.client.post(self.url)
        game = Game.objects.get(kind='solo')
        self.assertRedirects(response, reverse('game_play', args=[game.id]), fetch_redirect_response=False)
        seats = list(game.players.select_related('player', 'deck').order_by('seat_position'))
        self.assertEqual([seat.player.bot_level for seat in seats], ['', 'medio'])
        self.assertEqual((seats[0].player, seats[0].deck), (self.novo, deck))
        self.assertEqual(game.status, 'active')
        self.assertEqual(Game.objects.counted().filter(players__player=self.novo).count(), 0)

    def test_quem_tem_deck_joga_com_o_seu(self):
        make_deck(self.bia, 'Deck da Bia')
        mine = make_deck(self.ana, 'Deck da Ana')
        self.assertEqual(quick_deck(self.ana), mine)

    def test_toque_duplo_nao_abre_duas_partidas(self):
        make_deck(self.ana, 'Deck da Ana')
        self.login(self.ana)
        first, second = self.client.post(self.url), self.client.post(self.url)
        self.assertEqual(first['Location'], second['Location'])
        self.assertEqual(Game.objects.filter(kind='solo').count(), 1)

    def test_sem_deck_nenhum_o_inicio_nao_oferece_e_o_pedido_volta(self):
        self.login(self.novo)
        self.assertNotContains(self.client.get(reverse('lobby_list')), 'Jogar agora')
        self.assertRedirects(self.client.post(self.url), reverse('lobby_list'))
        self.assertFalse(Game.objects.exists())

    def test_abrir_o_endereco_nao_cria_partida(self):
        make_deck(self.ana, 'Deck da Ana')
        self.login(self.ana)
        self.assertRedirects(self.client.get(self.url), reverse('lobby_list'))
        self.assertFalse(Game.objects.exists())
