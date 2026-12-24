"""REPLAY: testes do desfazer que sobrevive ao reinicio do servico."""
import time
from datetime import timedelta

from django.test import TransactionTestCase
from django.utils import timezone

from game.models import Game, GameObject, GamePlayer, GameUndoEntry
from game.views import close_game

from . import consumers, undo_store
from .tests import make_game


class UndoDuravelTests(TransactionTestCase):
    """A pilha de desfazer fica no banco: reiniciar o processo nao a apaga."""

    def setUp(self):
        for store in (consumers._presence, consumers._game_conns, consumers._recent_cids):
            store.clear()
        undo_store.forget_memory(consumers._undo)
        self.game, self.seats = make_game()
        self.a, self.b = self.seats
        self.key = str(self.game.id)

    def restart(self):
        """O que sobra depois de o servico reiniciar: so o que esta no banco."""
        undo_store.forget_memory(consumers._undo)

    def act(self, gp, action, data=None, game=None):
        consumer = consumers.GameConsumer()
        consumer.game_id = str((game or self.game).id)
        consumer.player_id = str(gp.player_id)
        consumer.seat = gp.seat_position
        run = consumers.GameConsumer.__dict__['execute_game_action'].func
        return run(consumer, action, {} if data is None else data)

    def hand(self, gp):
        return list(GameObject.objects.filter(game=self.game, owner=gp, zone='hand').order_by('zone_position'))

    def picture(self):
        """Tudo o que o desfazer devolve: partida, jogadores e cartas."""
        game = Game.objects.filter(id=self.game.id).values('status', 'turn_number', 'current_phase', 'active_player_seat').get()
        players = list(GamePlayer.objects.filter(game=self.game).order_by('seat_position').values(
            'seat_position', 'life', 'poison_counters', 'is_alive', 'counters'))
        objects = list(GameObject.objects.filter(game=self.game).order_by('id').values(
            'id', 'zone', 'zone_position', 'is_tapped', 'counters', 'controller_id', 'battlefield_row'))
        return game, players, objects

    def rows(self, game=None):
        return list(GameUndoEntry.objects.filter(game=game or self.game).order_by('id'))

    def test_jogada_feita_processo_reiniciado_desfazer_devolve_o_estado(self):
        before = self.picture()
        card = self.hand(self.a)[0]
        self.assertTrue(self.act(self.a, 'move_card', {'object_id': str(card.id), 'zone': 'battlefield'})['success'])
        middle = self.picture()
        self.assertTrue(self.act(self.a, 'change_life', {'target_seat': self.b.seat_position, 'delta': -7})['success'])
        self.assertNotEqual(self.picture(), middle)
        self.assertEqual([(row.seat, row.action) for row in self.rows()],
                         [(0, 'move_card'), (0, 'change_life')])

        self.restart()
        self.assertEqual(consumers._undo, {})
        # A mesa volta a oferecer o desfazer, para o mesmo autor e com o mesmo nome
        self.assertEqual(consumers.undo_info(self.game.id), {'seat': 0, 'label': 'mudar a vida'})
        # Continua valendo: so quem fez a ultima jogada desfaz
        self.assertFalse(self.act(self.b, 'undo')['success'])
        self.assertTrue(self.act(self.a, 'undo')['success'])
        self.assertEqual(self.picture(), middle)
        self.assertEqual(len(self.rows()), 1)

        self.restart()
        self.assertTrue(self.act(self.a, 'undo')['success'])
        self.assertEqual(self.picture(), before)
        self.assertEqual(self.rows(), [])
        self.assertIsNone(consumers.undo_info(self.game.id))
        self.assertFalse(self.act(self.a, 'undo')['success'])

    def test_reinicio_sem_ninguem_ter_pedido_o_estado_tambem_desfaz(self):
        card = self.hand(self.a)[0]
        before = self.picture()
        self.act(self.a, 'move_card', {'object_id': str(card.id), 'zone': 'battlefield'})
        self.restart()
        # A primeira coisa que chega depois do reinicio e o proprio desfazer
        self.assertTrue(self.act(self.a, 'undo')['success'])
        self.assertEqual(self.picture(), before)

    def test_profundidade_continua_oito_no_banco_e_depois_do_reinicio(self):
        actions = ['change_life', 'poison']
        for step in range(consumers.UNDO_DEPTH + 3):
            action = actions[step % 2]   # alternadas: nao se juntam
            data = {'target_seat': 0, 'delta': 1}
            self.assertTrue(self.act(self.a, action, data)['success'], action)
        self.assertEqual(len(self.rows()), consumers.UNDO_DEPTH)
        self.restart()
        done = 0
        while self.act(self.a, 'undo')['success']:
            done += 1
        self.assertEqual(done, consumers.UNDO_DEPTH)
        self.assertEqual(self.rows(), [])
        # 11 jogadas de +1 (6 de vida, 5 de veneno); voltaram as 8 ultimas
        self.a.refresh_from_db()
        self.assertEqual((self.a.life, self.a.poison_counters), (42, 1))

    def test_jogadas_iguais_em_sequencia_continuam_juntas(self):
        first, second = self.hand(self.a)[:2]
        for card in (first, second):
            self.act(self.a, 'move_card', {'object_id': str(card.id), 'zone': 'battlefield'})
        rows = self.rows()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].label, 'mover carta (várias)')
        self.restart()
        self.assertEqual(consumers.undo_info(self.game.id)['label'], 'mover carta (várias)')
        self.assertTrue(self.act(self.a, 'undo')['success'])
        self.assertEqual(len(self.hand(self.a)), 3)
        # Jogada igual feita depois do reinicio nao se junta com a de antes dele
        self.act(self.a, 'move_card', {'object_id': str(first.id), 'zone': 'battlefield'})
        self.restart()
        self.act(self.a, 'move_card', {'object_id': str(second.id), 'zone': 'battlefield'})
        self.assertEqual([row.label for row in self.rows()], ['mover carta', 'mover carta'])

    def test_barreira_apaga_a_pilha_do_banco(self):
        self.act(self.a, 'change_life', {'target_seat': 0, 'delta': -1})
        self.assertEqual(len(self.rows()), 1)
        self.assertTrue(self.act(self.a, 'shuffle_library')['success'])
        self.assertEqual(self.rows(), [])
        self.restart()
        self.assertFalse(self.act(self.a, 'undo')['success'])

    def test_pilha_some_quando_a_partida_e_encerrada_pela_mesa(self):
        self.act(self.a, 'change_life', {'target_seat': 0, 'delta': -1})
        self.assertEqual(len(self.rows()), 1)
        self.assertTrue(self.act(self.a, 'close_game')['success'])
        self.assertEqual(self.rows(), [])
        self.assertNotIn(self.key, consumers._undo)
        self.restart()
        self.assertIsNone(consumers.undo_info(self.game.id))

    def test_pilha_some_quando_a_partida_e_encerrada_pelas_paginas(self):
        self.act(self.a, 'change_life', {'target_seat': 0, 'delta': -1})
        self.assertEqual(len(self.rows()), 1)
        gp = GamePlayer.objects.select_related('player').get(id=self.b.id)
        self.assertTrue(close_game(Game.objects.get(id=self.game.id), gp))
        self.assertEqual(self.rows(), [])
        self.assertNotIn(self.key, consumers._undo)

    def test_pilha_some_quando_a_partida_termina_por_desistencia(self):
        self.act(self.a, 'change_life', {'target_seat': 0, 'delta': -1})
        self.assertTrue(self.act(self.b, 'concede')['success'])
        self.assertEqual(Game.objects.get(id=self.game.id).status, 'finished')
        self.assertEqual(self.rows(), [])

    def test_golpe_final_continua_podendo_ser_desfeito_depois_do_reinicio(self):
        # Vida a zero encerra a partida, mas e jogada que se desfaz (clique errado): a pilha fica
        self.assertTrue(self.act(self.a, 'change_life', {'target_seat': 1, 'delta': -40})['success'])
        self.assertEqual(Game.objects.get(id=self.game.id).status, 'finished')
        self.restart()
        self.assertTrue(self.act(self.a, 'undo')['success'])
        game = Game.objects.get(id=self.game.id)
        self.assertEqual((game.status, game.winner_id), ('active', None))
        self.assertEqual(GamePlayer.objects.get(id=self.b.id).life, 40)

    def test_cada_partida_tem_a_sua_pilha(self):
        other, other_seats = make_game()
        self.act(self.a, 'change_life', {'target_seat': 0, 'delta': -1})
        self.act(other_seats[0], 'change_life', {'target_seat': 0, 'delta': -5}, game=other)
        self.restart()
        self.assertTrue(self.act(self.a, 'undo')['success'])
        self.assertEqual(len(self.rows(other)), 1)
        self.assertEqual(GamePlayer.objects.get(id=other_seats[0].id).life, 35)

    def test_retrato_de_antes_de_uma_mudanca_de_colunas_e_descartado(self):
        self.act(self.a, 'change_life', {'target_seat': 0, 'delta': -1})
        row = self.rows()[0]
        snap = undo_store.unpack(row.snap)
        snap['objects'][0] = [column for column in snap['objects'][0] if column != 'is_tapped']
        GameUndoEntry.objects.filter(id=row.id).update(snap=undo_store.pack(snap))
        self.restart()
        self.assertIsNone(consumers.undo_info(self.game.id))
        self.assertFalse(self.act(self.a, 'undo')['success'])
        self.assertEqual(GamePlayer.objects.get(id=self.a.id).life, 39)
        # A linha que nao serve mais sai do banco na jogada seguinte
        self.act(self.a, 'poison', {'target_seat': 0, 'delta': 1})
        self.assertEqual([entry.action for entry in self.rows()], ['poison'])

    def test_linha_ilegivel_no_banco_nao_derruba_a_mesa(self):
        self.act(self.a, 'change_life', {'target_seat': 0, 'delta': -1})
        GameUndoEntry.objects.filter(game=self.game).update(snap=b'lixo')
        self.restart()
        with self.assertLogs('realtime.game', level='ERROR'):
            self.assertIsNone(consumers.undo_info(self.game.id))
        self.assertTrue(self.act(self.a, 'poison', {'target_seat': 0, 'delta': 1})['success'])
        self.assertEqual([entry.action for entry in self.rows()], ['poison'])
        self.assertTrue(self.act(self.a, 'undo')['success'])

    def test_falha_ao_gravar_nao_perde_a_jogada_e_a_pilha_e_regravada_depois(self):
        original = undo_store.pack
        undo_store.pack = lambda snap: (_ for _ in ()).throw(RuntimeError('disco cheio'))
        try:
            with self.assertLogs('realtime.game', level='ERROR'):
                self.assertTrue(self.act(self.a, 'change_life', {'target_seat': 0, 'delta': -1})['success'])
        finally:
            undo_store.pack = original
        self.assertEqual(GamePlayer.objects.get(id=self.a.id).life, 39)
        self.assertEqual(self.rows(), [])
        self.assertTrue(self.act(self.a, 'poison', {'target_seat': 0, 'delta': 1})['success'])
        self.assertEqual([entry.action for entry in self.rows()], ['change_life', 'poison'])

    def test_pilhas_de_partidas_abandonadas_sao_apagadas(self):
        other, other_seats = make_game()
        self.act(other_seats[0], 'change_life', {'target_seat': 0, 'delta': -5}, game=other)
        GameUndoEntry.objects.filter(game=other).update(
            created_at=timezone.now() - timedelta(days=undo_store.STALE_DAYS, hours=1))
        undo_store._purged_at[0] = time.monotonic() - undo_store.PURGE_EVERY_SECONDS - 1
        self.act(self.a, 'change_life', {'target_seat': 0, 'delta': -1})
        self.assertEqual(self.rows(other), [])
        self.assertEqual(len(self.rows()), 1)

    def test_quem_assiste_nao_registra_nem_desfaz(self):
        self.act(self.a, 'change_life', {'target_seat': 0, 'delta': -1})
        watcher = consumers.GameConsumer()
        watcher.game_id, watcher.player_id, watcher.seat = self.key, None, None
        run = consumers.GameConsumer.__dict__['execute_game_action'].func
        self.assertFalse(run(watcher, 'undo', {})['success'])
        self.assertEqual(len(self.rows()), 1)
