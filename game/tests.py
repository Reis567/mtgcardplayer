import uuid

from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer
from django.test import TestCase
from django.urls import reverse

from accounts.models import PlayerProfile
from accounts.views import ACCESS_SESSION_KEY, PLAYER_SESSION_KEY
from cards.models import Card
from decks.models import Deck
from lobby.models import Lobby, LobbyPlayer
from lobby.start import start_game

from .models import Game, GameAction, GamePlayer


def make_card(name, type_line='Legendary Creature', **extra):
    return Card.objects.create(
        scryfall_id=uuid.uuid4(), name=name, type_line=type_line,
        set_code='tst', set_name='Teste', rarity='rare', **extra)


def make_profile(name):
    return PlayerProfile.objects.create(nickname=name)


def make_deck(owner, name, commander=None, colors='G'):
    return Deck.objects.create(
        owner=owner, name=name, commander=commander or make_card(f'Comandante de {name}'),
        color_identity=colors, is_valid=True)


def make_game(seats, lobby_name=None, **fields):
    """Partida ja em andamento. seats: lista de (perfil, deck)."""
    game = Game.objects.create(status='active', turn_number=1, **fields)
    players = [
        GamePlayer.objects.create(game=game, player=profile, deck=deck, seat_position=position)
        for position, (profile, deck) in enumerate(seats)
    ]
    GameAction.objects.create(game=game, action_type='game_start', display_text='Partida iniciada!',
                              turn_number=1, phase='main1')
    if lobby_name:
        lobby = Lobby.objects.create(name=lobby_name, status='in_game', game=game)
        for position, (profile, deck) in enumerate(seats):
            LobbyPlayer.objects.create(lobby=lobby, player=profile, deck=deck, is_ready=True, seat_position=position)
    return game, players


class TableTestCase(TestCase):
    def login(self, profile):
        session = self.client.session
        session[ACCESS_SESSION_KEY] = True
        session[PLAYER_SESSION_KEY] = str(profile.id)
        session.save()


class CloseGameTests(TableTestCase):
    def setUp(self):
        self.ana = make_profile('Ana')
        self.bia = make_profile('Bia')
        self.caio = make_profile('Caio')
        self.game, _ = make_game(
            [(self.ana, make_deck(self.ana, 'Deck A')), (self.bia, make_deck(self.bia, 'Deck B'))],
            lobby_name='Mesa de teste')
        self.url = reverse('game_close', args=[self.game.id])

    def test_participante_encerra(self):
        self.login(self.ana)
        response = self.client.post(self.url, {'next': '/perfis/ana/'})
        self.assertRedirects(response, '/perfis/ana/', fetch_redirect_response=False)

        self.game.refresh_from_db()
        self.assertEqual(self.game.status, 'finished')
        self.assertIsNotNone(self.game.finished_at)
        self.assertIsNone(self.game.winner)
        self.assertFalse(self.game.players.filter(has_won=True).exists())

        action = GameAction.objects.get(game=self.game, action_type='game_end')
        self.assertEqual(action.display_text, 'Ana encerrou a partida')
        self.assertEqual(action.player.player, self.ana)
        self.assertEqual(Lobby.objects.get(game=self.game).status, 'finished')

    def test_quem_nao_joga_nao_encerra(self):
        self.login(self.caio)
        response = self.client.post(self.url, HTTP_ACCEPT='application/json')
        self.assertEqual(response.status_code, 403)
        self.assertFalse(response.json()['ok'])
        response = self.client.post(self.url)
        self.assertEqual(response.status_code, 302)

        self.game.refresh_from_db()
        self.assertEqual(self.game.status, 'active')
        self.assertIsNone(self.game.finished_at)
        self.assertFalse(GameAction.objects.filter(game=self.game, action_type='game_end').exists())
        self.assertEqual(Lobby.objects.get(game=self.game).status, 'in_game')

    def test_sem_perfil_nao_encerra(self):
        response = self.client.post(self.url)
        self.assertEqual(response.status_code, 302)
        self.game.refresh_from_db()
        self.assertEqual(self.game.status, 'active')

    def test_encerrar_duas_vezes_nao_da_erro(self):
        self.login(self.ana)
        first = self.client.post(self.url, HTTP_ACCEPT='application/json')
        self.assertEqual(first.json(), {'ok': True, 'closed_now': True})
        self.game.refresh_from_db()
        finished_at = self.game.finished_at

        self.login(self.bia)
        second = self.client.post(self.url, HTTP_ACCEPT='application/json')
        self.assertEqual(second.status_code, 200)
        self.assertEqual(second.json(), {'ok': True, 'closed_now': False})
        self.game.refresh_from_db()
        self.assertEqual(self.game.finished_at, finished_at)
        self.assertEqual(GameAction.objects.filter(game=self.game, action_type='game_end').count(), 1)

    def test_partida_com_vencedor_continua_com_vencedor(self):
        winner = self.game.players.get(player=self.bia)
        winner.has_won = True
        winner.save()
        self.game.status = 'finished'
        self.game.winner = winner
        self.game.save()

        self.login(self.ana)
        response = self.client.post(self.url, HTTP_ACCEPT='application/json')
        self.assertEqual(response.json(), {'ok': True, 'closed_now': False})
        self.game.refresh_from_db()
        self.assertEqual(self.game.winner, winner)
        # A mesa que ainda apontava para ela como "em jogo" e acertada
        self.assertEqual(Lobby.objects.get(game=self.game).status, 'finished')

    def test_so_aceita_post(self):
        self.login(self.ana)
        self.assertEqual(self.client.get(self.url).status_code, 405)

    def test_partida_inexistente(self):
        self.login(self.ana)
        self.assertEqual(self.client.post(reverse('game_close', args=[uuid.uuid4()])).status_code, 404)

    def test_avisa_quem_esta_na_mesa(self):
        layer = get_channel_layer()
        channel = async_to_sync(layer.new_channel)()
        async_to_sync(layer.group_add)(f'game_{self.game.id}', channel)

        self.login(self.ana)
        self.client.post(self.url)
        self.assertEqual(async_to_sync(layer.receive)(channel), {'type': 'game_closed', 'by': 'Ana'})

    def test_nao_mexe_em_table_state(self):
        Game.objects.filter(id=self.game.id).update(table_state={'cmd_damage': {'0': {'x': 3}}})
        self.login(self.ana)
        self.client.post(self.url)
        self.game.refresh_from_db()
        self.assertEqual(self.game.table_state, {'cmd_damage': {'0': {'x': 3}}})

    def test_some_das_partidas_em_andamento(self):
        self.login(self.ana)
        home = self.client.get('/lobby/')
        self.assertEqual([seat.game_id for seat in home.context['my_seats']], [self.game.id])
        self.assertContains(home, self.url)

        self.client.post(self.url)
        home = self.client.get('/lobby/')
        self.assertEqual(home.context['my_seats'], [])
        self.assertNotContains(home, self.url)

    def test_placar_da_home_ignora_partida_sem_vencedor(self):
        self.login(self.ana)
        self.client.post(self.url)
        home = self.client.get('/lobby/')
        self.assertEqual(home.context['ranking'], [])
        self.assertIsNone(home.context['me'])

    def test_mesa_nao_leva_para_partida_encerrada(self):
        lobby = Lobby.objects.get(game=self.game)
        self.login(self.ana)
        response = self.client.get(reverse('lobby_detail', args=[lobby.id]))
        self.assertRedirects(response, reverse('game_play', args=[self.game.id]), fetch_redirect_response=False)

        self.client.post(self.url)
        response = self.client.get(reverse('lobby_detail', args=[lobby.id]))
        self.assertRedirects(response, reverse('lobby_list'), fetch_redirect_response=False)
        # Quem ficou com a sala de espera aberta nao e mandado para a partida morta
        result = start_game(lobby.id)
        self.assertFalse(result['success'])

    def test_mesa_ao_vivo_de_partida_encerrada_nao_abre(self):
        self.login(self.ana)
        self.client.post(self.url)
        response = self.client.get(reverse('game_play', args=[self.game.id]))
        self.assertEqual(response.status_code, 302)
        self.assertNotEqual(response['Location'], reverse('game_play', args=[self.game.id]))

    def test_perfil_lista_em_andamento_com_botao(self):
        self.login(self.ana)
        page = self.client.get('/perfis/ana/')
        self.assertContains(page, self.url)
        # No perfil de quem joga com ela o botao tambem aparece (Ana esta na partida)
        self.assertContains(self.client.get('/perfis/bia/'), self.url)
        # Quem nao esta na partida ve a lista sem o botao
        self.login(self.caio)
        self.assertNotContains(self.client.get('/perfis/ana/'), self.url)
