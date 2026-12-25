"""PAGINAS: "Levar para a mesa": a pagina do deck abre a sala com o deck ja escolhido."""
from datetime import timedelta

from django.urls import reverse
from django.utils import timezone

from game.tests import make_deck
from lobby.models import Lobby, LobbyPlayer
from lobby.start import start_game
from lobby.tests_paginas import Base
from lobby.views import open_seats_of

from .models import Deck
from .tests import full_deck


class TakeDeckToTableTests(Base):
    def setUp(self):
        super().setUp()
        # A pagina do deck confere as regras de novo ao abrir: aqui os decks tem as 100 cartas
        self.deck_a = full_deck(self.ana, 'Deck da Ana')
        self.deck_b = full_deck(self.bia, 'Deck da Bia')

    def deck_page(self, deck, **params):
        return self.client.get(reverse('deck_detail', args=[deck.id]), params)

    def test_botao_abre_sala_nova_com_o_deck_ja_escolhido(self):
        self.login(self.ana)
        page = self.deck_page(self.deck_a)
        self.assertContains(page, 'id="playForm"')
        self.assertContains(page, 'action="%s"' % reverse('lobby_create'))
        self.assertNotContains(page, 'id="takeModal"')

        response = self.client.post(reverse('lobby_create'), {'deck_id': str(self.deck_a.id)})
        lobby = Lobby.objects.get()
        self.assertRedirects(response, reverse('lobby_detail', args=[lobby.id]), fetch_redirect_response=False)
        seat = LobbyPlayer.objects.get(lobby=lobby)
        self.assertEqual((seat.player, seat.deck, seat.is_ready, seat.seat_position), (self.ana, self.deck_a, False, 0))
        self.assertEqual((lobby.name, lobby.kind, lobby.status), ('Mesa de Ana', 'normal', 'waiting'))
        room = self.client.get(reverse('lobby_detail', args=[lobby.id]))
        state = room.context['initial_state']
        self.assertEqual(state['players'][0]['deck_id'], str(self.deck_a.id))
        self.assertContains(room, 'Copiar convite')

    def test_deck_de_outra_pessoa_segue_a_regra_da_sala(self):
        """Na sala qualquer deck visivel e valido pode ser escolhido, seja de quem for."""
        self.login(self.ana)
        self.assertContains(self.deck_page(self.deck_b), 'id="playForm"')
        self.client.post(reverse('lobby_create'), {'deck_id': str(self.deck_b.id)})
        self.assertEqual(LobbyPlayer.objects.get(player=self.ana).deck, self.deck_b)

    def test_deck_invalido_explica_em_vez_de_criar(self):
        short = make_deck(self.ana, 'Deck curto')      # so o comandante: faltam 99 cartas
        self.login(self.ana)
        self.deck_page(short)                           # abrir a pagina confere as regras e grava o resultado
        self.assertFalse(Deck.objects.get(id=short.id).is_valid)
        response = self.client.post(reverse('lobby_create'), {'deck_id': str(short.id)})
        self.assertRedirects(response, reverse('deck_detail', args=[short.id]) + '?levar=1',
                             fetch_redirect_response=False)
        self.assertEqual(Lobby.objects.count(), 0)
        page = self.deck_page(short, levar='1')
        self.assertNotContains(page, 'id="playForm"')
        self.assertNotContains(page, 'id="playButton"')     # o de criar sala so existe em deck pronto
        self.assertContains(page, 'id="playBlocked"')
        self.assertContains(page, 'Este deck ainda não pode ir para a mesa')
        self.assertContains(page, 'take-modal is-blocked is-open')
        self.assertContains(page, 'Editar o deck')
        self.assertTrue(page.context['take_open'])

    def test_deck_arquivado_ou_inexistente_nao_cria(self):
        Deck.objects.filter(id=self.deck_a.id).update(is_archived=True)
        self.login(self.ana)
        response = self.client.post(reverse('lobby_create'), {'deck_id': str(self.deck_a.id)})
        self.assertRedirects(response, reverse('deck_list'), fetch_redirect_response=False)
        self.client.post(reverse('lobby_create'), {'deck_id': 'lixo'})
        self.assertEqual(Lobby.objects.count(), 0)
        self.assertNotContains(self.deck_page(self.deck_a), 'id="playButton"')

    def test_clique_duplo_cai_na_sala_que_acabou_de_nascer(self):
        """O mesmo pedido duas vezes seguidas: uma sala so, e os dois caem nela (nada de pergunta)."""
        self.login(self.ana)
        first = self.client.post(reverse('lobby_create'), {'deck_id': str(self.deck_a.id)})
        second = self.client.post(reverse('lobby_create'), {'deck_id': str(self.deck_a.id)})
        lobby = Lobby.objects.get()
        self.assertRedirects(first, reverse('lobby_detail', args=[lobby.id]), fetch_redirect_response=False)
        self.assertRedirects(second, reverse('lobby_detail', args=[lobby.id]), fetch_redirect_response=False)
        # Passado um tempo, ou com mais gente na sala, ou com outro deck, volta a perguntar
        Lobby.objects.filter(id=lobby.id).update(created_at=timezone.now() - timedelta(minutes=2))
        later = self.client.post(reverse('lobby_create'), {'deck_id': str(self.deck_a.id)})
        self.assertRedirects(later, reverse('deck_detail', args=[self.deck_a.id]) + '?levar=1',
                             fetch_redirect_response=False)
        self.assertEqual(Lobby.objects.count(), 1)

    def test_ja_esta_numa_sala_aberta_pergunta_antes(self):
        other = make_deck(self.ana, 'Outro deck')
        lobby = self.room('Mesa de sexta', seats=[(self.ana, other), (self.bia, self.deck_b)])
        self.login(self.ana)
        self.assertEqual([seat.lobby_id for seat in open_seats_of(self.ana)], [lobby.id])

        response = self.client.post(reverse('lobby_create'), {'deck_id': str(self.deck_a.id)})
        self.assertRedirects(response, reverse('deck_detail', args=[self.deck_a.id]) + '?levar=1',
                             fetch_redirect_response=False)
        self.assertEqual(Lobby.objects.count(), 1)

        page = self.deck_page(self.deck_a, levar='1')
        self.assertContains(page, 'Você já está em uma sala aberta')
        self.assertContains(page, 'Mesa de sexta')
        self.assertContains(page, '2 de 4 jogadores')
        self.assertContains(page, 'você está com Outro deck')
        self.assertContains(page, 'Levar para esta sala')
        self.assertContains(page, 'Abrir outra sala')
        self.assertContains(page, 'take-modal  is-open')
        # Sem o pedido de levar, a pagina do deck nao consulta as salas nem mostra a pergunta
        self.assertNotContains(self.deck_page(self.deck_a), 'id="takeModal"')

    def test_levar_para_a_sala_em_que_ja_esta(self):
        other = make_deck(self.ana, 'Outro deck')
        lobby = self.room('Mesa de sexta', seats=[(self.ana, other)])
        LobbyPlayer.objects.filter(lobby=lobby).update(is_ready=True)
        self.login(self.ana)
        url = reverse('lobby_detail', args=[lobby.id])
        response = self.client.post(url, {'action': 'select_deck', 'deck_id': str(self.deck_a.id), 'sit': '1'})
        self.assertRedirects(response, url, fetch_redirect_response=False)
        seat = LobbyPlayer.objects.get(lobby=lobby, player=self.ana)
        self.assertEqual((seat.deck, seat.is_ready), (self.deck_a, False))     # trocar de deck tira o "pronto"
        self.assertEqual(Lobby.objects.count(), 1)

    def test_abrir_outra_sala_mesmo_estando_em_uma(self):
        lobby = self.room('Mesa de sexta', seats=[(self.ana, None)])
        self.login(self.ana)
        self.client.post(reverse('lobby_create'), {'deck_id': str(self.deck_a.id), 'where': 'new'})
        self.assertEqual(Lobby.objects.count(), 2)
        new = Lobby.objects.exclude(id=lobby.id).get()
        self.assertEqual(LobbyPlayer.objects.get(lobby=new).deck, self.deck_a)

    def test_perdeu_o_lugar_senta_de_novo_ao_levar_o_deck(self):
        lobby = self.room('Mesa de sexta', seats=[(self.bia, self.deck_b)])
        self.login(self.ana)
        self.client.post(reverse('lobby_detail', args=[lobby.id]),
                         {'action': 'select_deck', 'deck_id': str(self.deck_a.id), 'sit': '1'})
        seat = LobbyPlayer.objects.get(lobby=lobby, player=self.ana)
        self.assertEqual((seat.deck, seat.seat_position), (self.deck_a, 1))

    def test_sala_com_partida_iniciada_ou_de_outro_jogador_nao_entra_na_pergunta(self):
        started = self.room('Ja comecou', seats=[(self.ana, self.deck_a), (self.bia, self.deck_b)])
        LobbyPlayer.objects.filter(lobby=started).update(is_ready=True)
        self.assertTrue(start_game(started.id)['success'])
        self.room('Da Bia', seats=[(self.bia, self.deck_b)])
        self.assertEqual(open_seats_of(self.ana), [])
        self.login(self.ana)
        self.assertNotContains(self.deck_page(self.deck_a), 'id="takeModal"')

    def test_sala_criada_pelo_deck_pode_nascer_de_teste(self):
        self.login(self.ana)
        self.client.post(reverse('lobby_create'), {'deck_id': str(self.deck_a.id), 'kind': 'test'})
        lobby = Lobby.objects.get()
        self.assertEqual((lobby.kind, LobbyPlayer.objects.get(lobby=lobby).deck), ('test', self.deck_a))
