"""SORTEIO: o sorteio de quem comeca vale uma vez; so o dono da mesa refaz, e so no turno 1."""
import json
import random
import uuid
from datetime import timedelta

from django.test import TransactionTestCase
from django.utils import timezone

from accounts.models import PlayerProfile
from game.models import Game, GameAction, GamePlayer
from lobby.models import Lobby, LobbyPlayer

from . import consumers
from . import tests as base

make_game = base.make_game


class StartRollTests(TransactionTestCase):
    def setUp(self):
        for store in (consumers._recent_cids, consumers._undo, consumers._table_owners):
            store.clear()
        self.game, self.seats = make_game(players=4)
        self.a, self.b, self.c, self.d = self.seats

    def consumer(self, gp=None, profile=None):
        consumer = consumers.GameConsumer()
        consumer.game_id = str(self.game.id)
        consumer.player_id = str(profile.id if profile else gp.player_id)
        consumer.seat = None if profile else gp.seat_position
        return consumer

    def act(self, gp, action, data=None, profile=None):
        run = consumers.GameConsumer.__dict__['execute_game_action'].func
        return run(self.consumer(gp, profile), action, {} if data is None else data)

    def state(self, gp=None):
        return consumers.GameConsumer.__dict__['get_game_state'].func(self.consumer(gp or self.a))

    def saved(self):
        return Game.objects.get(id=self.game.id).table_state.get('start')

    def rolls_logged(self):
        return list(GameAction.objects.filter(game=self.game, action_type='starting_player').order_by('timestamp', 'id'))

    def with_lobby(self, owner):
        """Sala da partida: o dono e quem entrou primeiro nela (nao precisa ser o assento 0)."""
        lobby = Lobby.objects.create(name='Mesa', status='in_game', game=self.game)
        base = timezone.now()
        for gp in self.seats:
            lp = LobbyPlayer.objects.create(lobby=lobby, player=gp.player, deck=gp.deck, seat_position=gp.seat_position)
            delay = 0 if gp.id == owner.id else 30 + gp.seat_position
            LobbyPlayer.objects.filter(id=lp.id).update(joined_at=base + timedelta(seconds=delay))
        consumers._table_owners.clear()
        return lobby

    # ------------------------------------------------------------ o primeiro sorteio
    def test_primeiro_sorteio_vale_e_e_do_servidor(self):
        start = self.state()['start']
        self.assertEqual((start['done'], start['can_roll'], start['can_redo']), (False, True, False))
        # o assento e o numero que a tela antiga mandava nao decidem nada
        result = self.act(self.b, 'set_starting_player', {'seat': 3, 'roll': 999})
        self.assertTrue(result['success'])
        saved = self.saved()
        rolls = {int(seat): value for seat, value in saved['rolls'].items()}
        self.assertEqual(sorted(rolls), [0, 1, 2, 3])
        self.assertTrue(all(1 <= value <= 20 for value in rolls.values()))
        best = max(rolls.values())
        self.assertEqual([seat for seat, value in rolls.items() if value == best], [saved['seat']])   # sem empate
        self.assertEqual((saved['roll'], saved['by'], saved['count']), (best, self.b.player.nickname, 1))
        self.game.refresh_from_db()
        self.assertEqual(self.game.active_player_seat, saved['seat'])
        self.assertEqual((result['seat'], result['roll']), (saved['seat'], best))
        # o registro diz quem sorteou e quem comeca
        entry = self.rolls_logged()[-1]
        winner = self.seats[saved['seat']].player.nickname
        self.assertIn(f'{self.b.player.nickname} sorteou quem começa: {winner}', entry.display_text)
        self.assertEqual((entry.data['seat'], entry.data['by'], entry.data['redo']), (saved['seat'], self.b.player.nickname, False))
        start = self.state()['start']
        self.assertEqual((start['done'], start['seat'], start['can_roll'], start['can_redo']), (True, saved['seat'], False, True))

    def test_segundo_sorteio_e_recusado_para_todos(self):
        self.assertTrue(self.act(self.b, 'set_starting_player')['success'])
        first = self.saved()
        for gp in self.seats:      # nem quem sorteou, nem o dono da mesa (sem pedir para refazer)
            again = self.act(gp, 'set_starting_player', {'seat': gp.seat_position, 'roll': 20})
            self.assertFalse(again['success'], gp.seat_position)
            self.assertIn('O sorteio já foi feito', again['error'])
            self.assertIn(self.seats[first['seat']].player.nickname, again['error'])
        self.assertEqual(self.saved(), first)
        self.assertEqual(len(self.rolls_logged()), 1)
        self.game.refresh_from_db()
        self.assertEqual(self.game.active_player_seat, first['seat'])

    def test_muitos_pedidos_seguidos_nao_mudam_quem_comeca(self):
        """O abuso que motivou a regra: dezenas de sorteios trocando a vez de todo mundo."""
        self.act(self.c, 'set_starting_player')
        first = self.saved()
        for index in range(40):
            self.act(self.seats[index % 4], 'set_starting_player', {'seat': index % 4})
        self.assertEqual(self.saved(), first)
        self.assertEqual(len(self.rolls_logged()), 1)

    def test_empate_no_maior_numero_rola_de_novo(self):
        class Fixed:
            def __init__(self, values):
                self.values = list(values)

            def randint(self, low, high):
                return self.values.pop(0)

            def choice(self, items):
                return items[0]

        winner, rolls = consumers.roll_for_start([0, 1, 2], Fixed([20, 20, 3, 7, 15, 15, 4, 18, 9]))
        self.assertEqual((winner, rolls), (1, {0: 4, 1: 18, 2: 9}))
        for seed in range(200):
            winner, rolls = consumers.roll_for_start([0, 1, 2, 3], random.Random(seed))
            self.assertEqual([seat for seat, value in rolls.items() if value == max(rolls.values())], [winner])

    def test_eliminado_nao_entra_no_sorteio(self):
        GamePlayer.objects.filter(id=self.d.id).update(is_alive=False)
        self.assertTrue(self.act(self.a, 'set_starting_player')['success'])
        self.assertEqual(sorted(self.saved()['rolls']), ['0', '1', '2'])

    # ------------------------------------------------------------ refazer
    def test_dono_da_mesa_refaz_no_turno_1(self):
        self.with_lobby(owner=self.c)
        self.assertEqual(self.state()['start']['owner_seat'], self.c.seat_position)
        self.assertTrue(self.act(self.a, 'set_starting_player')['success'])
        result = self.act(self.c, 'set_starting_player', {'redo': True})
        self.assertTrue(result['success'])
        saved = self.saved()
        self.assertEqual((saved['count'], saved['by']), (2, self.c.player.nickname))
        self.game.refresh_from_db()
        self.assertEqual(self.game.active_player_seat, saved['seat'])
        entries = self.rolls_logged()
        self.assertEqual(len(entries), 2)
        self.assertIn(f'{self.c.player.nickname} (dono da mesa) refez o sorteio', entries[-1].display_text)
        self.assertTrue(entries[-1].data['redo'])
        # e pode refazer de novo enquanto for o turno 1
        self.assertTrue(self.act(self.c, 'set_starting_player', {'redo': True})['success'])
        self.assertEqual(self.saved()['count'], 3)

    def test_sem_sala_o_dono_e_o_menor_assento(self):
        self.assertEqual(self.state()['start']['owner_seat'], 0)
        self.act(self.b, 'set_starting_player')
        self.assertFalse(self.act(self.b, 'set_starting_player', {'redo': True})['success'])
        self.assertTrue(self.act(self.a, 'set_starting_player', {'redo': True})['success'])

    def test_refazer_e_recusado_para_quem_nao_e_dono(self):
        self.with_lobby(owner=self.c)
        self.act(self.a, 'set_starting_player')
        first = self.saved()
        for gp in (self.a, self.b, self.d):      # inclusive quem fez o primeiro sorteio
            refused = self.act(gp, 'set_starting_player', {'redo': True})
            self.assertFalse(refused['success'])
            self.assertIn(self.c.player.nickname, refused['error'])
            self.assertIn('abriu a mesa', refused['error'])
        self.assertEqual(self.saved(), first)
        self.assertEqual(len(self.rolls_logged()), 1)

    def test_refazer_e_recusado_depois_de_passar_o_turno(self):
        self.act(self.b, 'set_starting_player')
        first = self.saved()
        self.assertTrue(self.act(self.a, 'next_turn')['success'])
        self.game.refresh_from_db()
        active = self.game.active_player_seat
        for data in ({'redo': True}, {}):
            refused = self.act(self.a, 'set_starting_player', data)     # self.a e o dono (menor assento)
            self.assertFalse(refused['success'])
            self.assertIn('já andou', refused['error'])
        self.assertEqual(self.saved(), first)
        self.game.refresh_from_db()
        self.assertEqual((self.game.active_player_seat, self.game.turn_number), (active, 2))
        start = self.state()['start']
        self.assertEqual((start['can_roll'], start['can_redo']), (False, False))

    def test_sem_sorteio_feito_tambem_nao_ha_sorteio_depois_do_turno_1(self):
        self.act(self.a, 'next_turn')
        for gp in self.seats:
            self.assertFalse(self.act(gp, 'set_starting_player')['success'])
        self.assertIsNone(self.saved())
        start = self.state()['start']
        self.assertEqual((start['done'], start['can_roll'], start['can_redo']), (False, False, False))

    def test_partida_encerrada_nao_sorteia(self):
        Game.objects.filter(id=self.game.id).update(status='finished', winner=self.a)
        self.assertFalse(self.act(self.a, 'set_starting_player')['success'])
        self.assertIsNone(self.saved())

    def test_quem_nao_esta_sentado_e_recusado(self):
        outsider = PlayerProfile.objects.create(nickname='Fora-%s' % uuid.uuid4().hex[:6])
        for data in ({}, {'redo': True}):
            refused = self.act(None, 'set_starting_player', data, profile=outsider)
            self.assertFalse(refused['success'])
        self.assertIsNone(self.saved())
        self.assertEqual(self.rolls_logged(), [])

    def test_desfazer_nao_volta_para_antes_do_sorteio(self):
        self.act(self.a, 'draw_card')
        self.act(self.b, 'set_starting_player')
        first = self.saved()
        self.assertFalse(self.act(self.a, 'undo')['success'])     # o sorteio e uma barreira do desfazer
        # passar o turno e desfazer volta ao turno 1 com o mesmo sorteio guardado
        self.act(self.a, 'next_turn')
        self.assertTrue(self.act(self.a, 'undo')['success'])
        self.game.refresh_from_db()
        self.assertEqual(self.game.turn_number, 1)
        self.assertEqual(self.saved(), first)
        self.assertFalse(self.act(self.b, 'set_starting_player')['success'])


class StartRollSocketTests(TransactionTestCase):
    """Pelo WebSocket: quem assiste e recusado, e a mesa toda recebe os numeros do sorteio."""

    cookie = base.GameSocketTests.cookie
    socket = base.GameSocketTests.socket
    read_until = base.GameSocketTests.read_until
    enter = base.GameSocketTests.enter
    run_async = base.GameSocketTests.run_async
    cookie_for = base.SpectatorTests.cookie_for
    watch = base.SpectatorTests.watch

    def setUp(self):
        consumers._table_owners.clear()
        base.SpectatorTests.setUp(self)

    def test_espectador_e_recusado(self):
        async def body():
            comm, first = await self.watch()
            self.assertIn('start', first['state'])
            for index, data in enumerate(({}, {'redo': True}, {'seat': 1, 'roll': 20})):
                cid = 'sorteio-espectador-%d' % index
                await comm.send_json_to({'action': 'set_starting_player', 'data': data, 'cid': cid})
                reply = await self.read_until(comm, 'action_result', lambda m: m.get('cid') == cid)
                self.assertFalse(reply['result']['success'])
                self.assertEqual(reply['result']['code'], 'spectator')
        self.run_async(body)
        self.assertIsNone(Game.objects.get(id=self.game.id).table_state.get('start'))
        self.assertFalse(GameAction.objects.filter(game=self.game, action_type='starting_player').exists())

    def test_a_mesa_recebe_os_numeros_e_o_segundo_pedido_volta_com_o_motivo(self):
        a_gp, b_gp = self.seats

        async def body():
            a = await self.enter(a_gp)
            b = await self.enter(b_gp)
            await b.send_json_to({'action': 'set_starting_player', 'data': {}, 'cid': 'sorteio-1'})
            for comm in (a, b):
                told = await self.read_until(comm, 'starting_player_set')
                self.assertEqual(sorted(told['rolls']), ['0', '1'])
                self.assertEqual((told['by'], told['by_seat'], told['redo']), (b_gp.player.nickname, 1, False))
                self.assertEqual(told['roll'], told['rolls'][str(told['seat'])])
            state = await self.read_until(a, 'game_state', lambda m: m['state']['start']['done'])
            self.assertEqual(state['state']['active_player_seat'], state['state']['start']['seat'])
            await b.send_json_to({'action': 'set_starting_player', 'data': {}, 'cid': 'sorteio-2'})
            reply = await self.read_until(b, 'action_result', lambda m: m.get('cid') == 'sorteio-2')
            self.assertFalse(reply['result']['success'])
            self.assertIn('O sorteio já foi feito', reply['result']['error'])
        self.run_async(body)
        self.assertEqual(GameAction.objects.filter(game=self.game, action_type='starting_player').count(), 1)
        self.assertEqual(json.dumps(Game.objects.get(id=self.game.id).table_state['start']['rolls']).count(':'), 2)
