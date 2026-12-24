"""Ordem dos turnos quando quem esta na vez sai da partida no proprio turno."""
from django.test import TransactionTestCase

from realtime import consumers
from realtime.tests import make_game


class TurnOrderAfterLeavingTests(TransactionTestCase):
    def setUp(self):
        for store in (consumers._presence, consumers._game_conns, consumers._recent_cids, consumers._responses):
            store.clear()
        self.game, self.seats = make_game(players=4, hand=2, library=4)

    def consumer(self, gp):
        consumer = consumers.GameConsumer()
        consumer.game_id = str(gp.game_id)
        consumer.player_id = str(gp.player_id)
        consumer.seat = gp.seat_position
        return consumer

    def act(self, gp, action, data=None):
        run = consumers.GameConsumer.__dict__['execute_game_action'].func
        return run(self.consumer(gp), action, {} if data is None else data, None)

    def active(self):
        self.game.refresh_from_db()
        return self.game.active_player_seat

    def put_turn_on(self, seat):
        self.game.active_player_seat = seat
        self.game.save(update_fields=['active_player_seat'])

    def test_quem_desiste_na_propria_vez_nao_faz_pular_o_proximo(self):
        # assento 0 desiste na vez dele: a vez tem que ir para o 1, nao para o 2
        self.assertTrue(self.act(self.seats[0], 'concede')['success'])
        self.assertTrue(self.act(self.seats[1], 'next_turn')['success'])
        self.assertEqual(self.active(), 1)

    def test_ultimo_assento_fora_e_penultimo_desiste_na_vez_volta_ao_primeiro(self):
        # o caso visto em mesa de 4: assento 3 eliminado, assento 2 desiste no proprio turno
        self.put_turn_on(2)
        self.assertTrue(self.act(self.seats[3], 'concede')['success'])
        self.assertTrue(self.act(self.seats[2], 'concede')['success'])
        self.assertTrue(self.act(self.seats[0], 'next_turn')['success'])
        self.assertEqual(self.active(), 0)
        self.assertTrue(self.act(self.seats[0], 'next_turn')['success'])
        self.assertEqual(self.active(), 1)

    def test_ordem_normal_e_volta_da_mesa_continuam_iguais(self):
        order = []
        for _ in range(5):
            seat = self.active()
            self.assertTrue(self.act(self.seats[seat], 'next_turn')['success'])
            order.append(self.active())
        self.assertEqual(order, [1, 2, 3, 0, 1])

    def test_assento_eliminado_no_meio_e_pulado_uma_vez_so(self):
        self.assertTrue(self.act(self.seats[1], 'concede')['success'])
        order = []
        for _ in range(4):
            seat = self.active()
            self.assertTrue(self.act(self.seats[seat], 'next_turn')['success'])
            order.append(self.active())
        self.assertEqual(order, [2, 3, 0, 2])
