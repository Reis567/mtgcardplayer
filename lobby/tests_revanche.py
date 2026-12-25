"""Jogar de novo com a turma (lobby/revanche.py)."""
import threading

from django.db import connection
from django.test import TransactionTestCase
from django.urls import reverse

from game.models import Game
from game.tests import TableTestCase, make_deck, make_game, make_profile
from .models import Lobby
from .revanche import join, state


def finish(game, seat):
    Game.objects.filter(id=game.id).update(status='finished', winner=seat)
    Lobby.objects.filter(game=game).update(status='finished')
    game.refresh_from_db()


class RematchTests(TableTestCase):
    def setUp(self):
        self.people = [make_profile(name) for name in ('Ana', 'Bia', 'Caio')]
        self.decks = [make_deck(one, 'Deck de ' + one.nickname) for one in self.people]
        self.game, self.seats = make_game(list(zip(self.people, self.decks)), lobby_name='Sexta')
        self.url = reverse('game_rematch', args=[self.game.id])

    def test_cada_um_entra_na_mesma_sala_com_o_seu_deck(self):
        finish(self.game, self.seats[0])
        for one in self.people[:2]:
            self.login(one)
            response = self.client.post(self.url)
        lobby = Lobby.objects.exclude(game=self.game).get()
        self.assertRedirects(response, reverse('lobby_detail', args=[lobby.id]), fetch_redirect_response=False)
        self.assertEqual([(seat.player.nickname, seat.deck_id, seat.is_ready) for seat in lobby.players.all()],
                         [('Ana', self.decks[0].id, False), ('Bia', self.decks[1].id, False)])
        self.assertEqual((lobby.name, lobby.kind), ('Sexta', self.game.kind))
        self.game.refresh_from_db()
        self.assertEqual(state(self.game), {'lobby': str(lobby.id), 'names': ['Ana', 'Bia'], 'started': False})
        self.client.post(self.url)                                  # de novo: o mesmo lugar
        self.assertEqual(lobby.players.count(), 2)

    def test_nao_oferece_em_curso_no_draft_nem_para_quem_nao_jogou(self):
        self.login(self.people[0])
        self.assertIsNone(state(self.game))
        self.client.post(self.url)
        finish(self.game, self.seats[0])
        Game.objects.filter(id=self.game.id).update(kind='draft')
        self.client.post(self.url)
        Game.objects.filter(id=self.game.id).update(kind='normal')
        self.login(make_profile('Zeca'))
        self.client.post(self.url)
        self.client.get(self.url)
        self.assertEqual(Lobby.objects.exclude(game=self.game).count(), 0)

    def test_revanche_ja_comecada_avisa(self):
        finish(self.game, self.seats[0])
        lobby, _ = join(self.game, self.people[0])
        other, _ = make_game(list(zip(self.people[:2], self.decks)), lobby_name='x')
        Lobby.objects.filter(game=other).delete()
        Lobby.objects.filter(id=lobby.id).update(game=other, status='in_game')
        self.assertIsNone(join(self.game, self.people[2])[0])
        self.assertEqual(join(self.game, self.people[0])[0].id, lobby.id)


class RematchRaceTests(TransactionTestCase):
    def test_toques_simultaneos_abrem_uma_sala_so(self):
        people = [make_profile(name) for name in ('Ana', 'Bia', 'Caio', 'Duda')]
        game, seats = make_game([(one, make_deck(one, 'D' + one.nickname)) for one in people], lobby_name='Sexta')
        finish(game, seats[0])
        gate, got = threading.Barrier(len(people)), []

        def tap(one):
            try:
                gate.wait()
                got.append(join(Game.objects.get(id=game.id), one)[0].id)
            finally:
                connection.close()
        threads = [threading.Thread(target=tap, args=(one,)) for one in people]
        [one.start() for one in threads]
        [one.join() for one in threads]
        self.assertEqual((len(got), len(set(got))), (4, 1))
        self.assertEqual(Lobby.objects.get(id=got[0]).players.count(), 4)
