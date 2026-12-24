"""PAGINAS: sala de teste (interruptor e etiqueta)."""
from django.urls import reverse

from game.models import Game
from game.tests import TableTestCase, make_deck, make_profile

from .models import Lobby, LobbyPlayer
from .start import start_game


class Base(TableTestCase):
    def setUp(self):
        self.ana, self.bia, self.caio = (make_profile(name) for name in ('Ana', 'Bia', 'Caio'))
        self.deck_a = make_deck(self.ana, 'Deck da Ana')
        self.deck_b = make_deck(self.bia, 'Deck da Bia')

    def room(self, name='Sala', kind='normal', seats=()):
        lobby = Lobby.objects.create(name=name, kind=kind)
        for position, (profile, deck) in enumerate(seats):
            LobbyPlayer.objects.create(lobby=lobby, player=profile, deck=deck, seat_position=position)
        return lobby


class TestRoomTests(Base):
    def test_abrir_sala_de_teste_pelo_inicio(self):
        self.login(self.ana)
        response = self.client.get(reverse('lobby_list'))
        self.assertContains(response, 'Partida de teste')
        self.assertContains(response, 'name="kind" value="test"')

        self.client.post(reverse('lobby_create'), {'name': 'Ensaio', 'max_players': '3', 'kind': 'test'})
        lobby = Lobby.objects.get(name='Ensaio')
        self.assertEqual((lobby.kind, lobby.max_players), ('test', 3))
        self.client.post(reverse('lobby_create'), {'name': 'De verdade'})
        self.assertEqual(Lobby.objects.get(name='De verdade').kind, 'normal')
        # Tipo que nao existe (ou o da partida contra a maquina) nao entra por este formulario
        self.client.post(reverse('lobby_create'), {'name': 'Esperta', 'kind': 'solo'})
        self.assertEqual(Lobby.objects.get(name='Esperta').kind, 'normal')

    def test_etiqueta_na_sala_e_na_lista_de_mesas(self):
        lobby = self.room('Ensaio', kind='test', seats=[(self.ana, self.deck_a)])
        self.room('De verdade', seats=[(self.ana, self.deck_a)])
        self.login(self.bia)
        home = self.client.get(reverse('lobby_list'))
        self.assertContains(home, 'chip-kind', count=1)      # so a sala de teste leva etiqueta
        page = self.client.get(reverse('lobby_detail', args=[lobby.id]))
        self.assertEqual(page.context['initial_state']['kind'], 'test')
        self.assertContains(page, 'chip chip-kind')
        self.assertContains(page, 'id="kindSwitch" name="kind" value="test" checked')

    def test_qualquer_um_sentado_liga_e_desliga_ate_comecar(self):
        lobby = self.room(seats=[(self.ana, self.deck_a), (self.bia, self.deck_b)])
        url = reverse('lobby_detail', args=[lobby.id])
        self.login(self.bia)
        response = self.client.post(url, {'action': 'set_kind', 'kind': 'test'}, HTTP_X_REQUESTED_WITH='XMLHttpRequest')
        self.assertEqual(response.json(), {'ok': True, 'kind': 'test', 'error': ''})
        self.assertEqual(Lobby.objects.get(id=lobby.id).kind, 'test')
        # Pelo formulario comum (sem JavaScript): desmarcado volta a ser normal
        response = self.client.post(url, {'action': 'set_kind'})
        self.assertRedirects(response, url, fetch_redirect_response=False)
        self.assertEqual(Lobby.objects.get(id=lobby.id).kind, 'normal')

    def test_quem_nao_esta_sentado_nao_muda(self):
        lobby = self.room(seats=[(self.ana, self.deck_a)])
        self.login(self.caio)
        self.client.post(reverse('lobby_detail', args=[lobby.id]), {'action': 'set_kind', 'kind': 'test'})
        self.assertEqual(Lobby.objects.get(id=lobby.id).kind, 'normal')

    def test_depois_que_a_partida_comeca_nao_muda_mais(self):
        lobby = self.room(kind='test', seats=[(self.ana, self.deck_a), (self.bia, self.deck_b)])
        LobbyPlayer.objects.filter(lobby=lobby).update(is_ready=True)
        result = start_game(lobby.id)
        self.assertTrue(result['success'], result)
        self.assertEqual(Game.objects.get(id=result['game_id']).kind, 'test')
        self.login(self.ana)
        response = self.client.post(reverse('lobby_detail', args=[lobby.id]), {'action': 'set_kind', 'kind': 'normal'},
                                    HTTP_X_REQUESTED_WITH='XMLHttpRequest')
        self.assertEqual(response.status_code, 409)
        self.assertEqual(Lobby.objects.get(id=lobby.id).kind, 'test')
        self.assertEqual(Game.objects.get(id=result['game_id']).kind, 'test')

    def test_sala_contra_a_maquina_nao_vira_teste(self):
        lobby = self.room(kind='solo', seats=[(self.ana, self.deck_a)])
        self.login(self.ana)
        self.client.post(reverse('lobby_detail', args=[lobby.id]), {'action': 'set_kind', 'kind': 'test'})
        self.assertEqual(Lobby.objects.get(id=lobby.id).kind, 'solo')
