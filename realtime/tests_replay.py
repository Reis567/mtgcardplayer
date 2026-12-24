"""REPLAY: testes do desfazer que sobrevive ao reinicio do servico."""
import json
import time
from datetime import timedelta

from django.db import transaction
from django.test import TransactionTestCase
from django.utils import timezone

from accounts.views import ACCESS_SESSION_KEY, PLAYER_SESSION_KEY
from game.models import Game, GameAction, GameObject, GamePlayer, GameUndoEntry, GameUndoMark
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
        consumers._recent_cids.clear()

    def act(self, gp, action, data=None, game=None, cid=None):
        consumer = consumers.GameConsumer()
        consumer.game_id = str((game or self.game).id)
        consumer.player_id = str(gp.player_id)
        consumer.seat = gp.seat_position
        run = consumers.GameConsumer.__dict__['execute_game_action'].func
        return run(consumer, action, {} if data is None else data, cid)

    def played_elsewhere(self):
        """Uma jogada que a pilha nao viu: a versao anterior do servico no ar, ou outro caminho."""
        card = self.hand(self.b)[0]
        GameObject.objects.filter(id=card.id).update(zone='battlefield')
        GamePlayer.objects.filter(id=self.a.id).update(life=20)
        Game.objects.filter(id=self.game.id).update(turn_number=2)
        GameAction.objects.create(game=self.game, action_type='turn_change', display_text='Turno 2',
                                  turn_number=2, phase='main1')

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
        with self.assertLogs('realtime.game', level='WARNING'):
            self.assertIsNone(consumers.undo_info(self.game.id))
        self.assertEqual(self.rows(), [])
        self.assertFalse(self.act(self.a, 'undo')['success'])
        self.assertEqual(GamePlayer.objects.get(id=self.a.id).life, 39)
        # Dali em diante a pilha recomeca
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

    def test_gravacao_que_falha_seguida_de_reinicio_nao_deixa_pilha_atrasada(self):
        """A gravacao da pilha falha numa jogada (a jogada vale) e o processo reinicia antes da
        seguinte: o banco ficou com a pilha de antes dela, que nao pode mais ser oferecida."""
        self.act(self.a, 'change_life', {'target_seat': 0, 'delta': -1})
        self.act(self.b, 'poison', {'target_seat': 1, 'delta': 1})
        original = undo_store.pack
        undo_store.pack = lambda snap: (_ for _ in ()).throw(RuntimeError('disco cheio'))
        try:
            with self.assertLogs('realtime.game', level='ERROR'):
                self.assertTrue(self.act(self.a, 'change_life', {'target_seat': 0, 'delta': -10})['success'])
        finally:
            undo_store.pack = original
        self.assertEqual(GamePlayer.objects.get(id=self.a.id).life, 29)
        self.restart()
        with self.assertLogs('realtime.game', level='WARNING'):
            self.assertIsNone(consumers.undo_info(self.game.id))
        self.assertFalse(self.act(self.b, 'undo')['success'])
        self.assertFalse(self.act(self.a, 'undo')['success'])
        self.assertEqual(GamePlayer.objects.get(id=self.a.id).life, 29)
        self.assertEqual(GamePlayer.objects.get(id=self.b.id).poison_counters, 1)
        self.assertEqual(self.rows(), [])

    def test_gravacao_que_falha_numa_jogada_sem_registro_tambem_anula_a_pilha_gravada(self):
        """Mudar a fileira de uma carta nao entra no registro da partida: a marca e anulada na hora."""
        card = self.hand(self.a)[0]
        self.act(self.a, 'move_card', {'object_id': str(card.id), 'zone': 'battlefield'})
        original = undo_store.pack
        undo_store.pack = lambda snap: (_ for _ in ()).throw(RuntimeError('disco cheio'))
        try:
            with self.assertLogs('realtime.game', level='ERROR'):
                self.assertTrue(self.act(self.a, 'set_battlefield_row', {'object_id': str(card.id), 'row': 'lands'})['success'])
        finally:
            undo_store.pack = original
        self.assertEqual(GameUndoMark.objects.get(game=self.game).last_action, -1)
        self.restart()
        with self.assertLogs('realtime.game', level='WARNING'):
            self.assertIsNone(consumers.undo_info(self.game.id))

    def test_transacao_da_jogada_que_nao_fecha_nao_estraga_pilha_nenhuma(self):
        """Falha no fim da transacao, depois de a pilha ja ter sido gravada: a jogada e a linha
        somem do banco juntas. A memoria nao pode continuar confiando naquela linha."""
        other, other_seats = make_game()
        self.act(self.a, 'change_life', {'target_seat': 0, 'delta': -1})
        real = consumers.undo_persist

        def persist_then_fail(game_id, undo_cid=None):
            real(game_id, undo_cid)
            raise RuntimeError('o banco nao fechou a transacao')
        consumers.undo_persist = persist_then_fail
        try:
            with self.assertRaises(RuntimeError):
                self.act(self.a, 'poison', {'target_seat': 0, 'delta': 1})
        finally:
            consumers.undo_persist = real
        self.assertEqual(GamePlayer.objects.get(id=self.a.id).poison_counters, 0)
        self.assertEqual([row.action for row in self.rows()], ['change_life'])
        lost = consumers._undo[self.key][-1]['sid']

        # A outra partida grava a jogada dela e fica com o numero da linha que se perdeu (SQLite)
        self.act(other_seats[0], 'change_life', {'target_seat': 0, 'delta': -5}, game=other)
        other_ids = [row.id for row in self.rows(other)]
        self.assertIn(lost, other_ids)

        # A primeira partida segue jogando: a pilha dela e conferida e regravada, a da outra fica
        self.assertTrue(self.act(self.a, 'named_counter', {'kind': 'energy', 'delta': 2})['success'])
        self.assertEqual([row.id for row in self.rows(other)], other_ids)
        self.assertEqual([row.action for row in self.rows()],
                         [entry['action'] for entry in consumers._undo[self.key]])
        self.assertEqual(len({row.id for row in self.rows()} & set(other_ids)), 0)
        for _ in range(consumers.UNDO_DEPTH + 1):      # a pilha gira ate a jogada perdida sair dela
            self.act(self.a, 'change_life', {'target_seat': 0, 'delta': -1})
            self.act(self.a, 'poison', {'target_seat': 0, 'delta': 1})
        self.assertEqual([row.id for row in self.rows(other)], other_ids)
        self.assertEqual(len(self.rows()), consumers.UNDO_DEPTH)

        self.restart()
        self.assertTrue(self.act(other_seats[0], 'undo', game=other)['success'])
        self.assertEqual(GamePlayer.objects.get(id=other_seats[0].id).life, 40)
        poison = GamePlayer.objects.get(id=self.a.id).poison_counters
        self.assertTrue(self.act(self.a, 'undo')['success'])
        self.assertEqual(GamePlayer.objects.get(id=self.a.id).poison_counters, poison - 1)

    def test_encerramento_pelas_paginas_que_nao_vale_nao_deixa_linha_velha_na_pilha(self):
        self.act(self.a, 'change_life', {'target_seat': 0, 'delta': -1})
        with self.assertRaises(RuntimeError):
            with transaction.atomic():
                close_game(Game.objects.get(id=self.game.id),
                           GamePlayer.objects.select_related('player').get(id=self.a.id))
                raise RuntimeError('a pagina falhou depois de encerrar')
        # O encerramento nao valeu: a partida segue, e a linha antiga voltou ao banco com ele
        self.assertEqual(Game.objects.get(id=self.game.id).status, 'active')
        self.assertEqual(len(self.rows()), 1)
        self.assertIsNone(consumers.undo_info(self.game.id))
        self.assertTrue(self.act(self.a, 'poison', {'target_seat': 0, 'delta': 1})['success'])
        self.assertEqual([row.action for row in self.rows()], ['poison'])
        self.restart()
        self.assertTrue(self.act(self.a, 'undo')['success'])
        self.assertFalse(self.act(self.a, 'undo')['success'])
        self.assertEqual(GamePlayer.objects.get(id=self.a.id).life, 39)

    # ---- a pilha gravada so vale para a partida como a ultima jogada vista por ela a deixou

    def test_partida_que_andou_sem_a_pilha_ver_descarta_a_pilha_gravada(self):
        """Publicacao revertida so no codigo: a versao anterior joga sobre o mesmo banco sem
        saber da pilha. Quando a versao nova volta, a pilha de antes nao pode valer."""
        self.act(self.a, 'change_life', {'target_seat': 0, 'delta': -5})
        self.act(self.b, 'poison', {'target_seat': 1, 'delta': 1})
        self.assertEqual(len(self.rows()), 2)
        self.restart()
        self.played_elsewhere()
        after = self.picture()

        with self.assertLogs('realtime.game', level='WARNING'):
            self.assertIsNone(consumers.undo_info(self.game.id))
        self.assertEqual(self.rows(), [])
        self.assertFalse(self.act(self.b, 'undo')['success'])
        self.assertFalse(self.act(self.a, 'undo')['success'])
        self.assertEqual(self.picture(), after)
        # Dali em diante a pilha recomeca, so com o que ela ve
        self.assertTrue(self.act(self.a, 'poison', {'target_seat': 0, 'delta': 1})['success'])
        self.restart()
        self.assertTrue(self.act(self.a, 'undo')['success'])
        self.assertEqual(self.picture(), after)
        self.assertFalse(self.act(self.a, 'undo')['success'])

    def test_o_desfazer_pedido_logo_depois_do_reinicio_tambem_confere_a_partida(self):
        self.act(self.a, 'change_life', {'target_seat': 0, 'delta': -5})
        self.restart()
        self.played_elsewhere()
        after = self.picture()
        with self.assertLogs('realtime.game', level='WARNING'):
            self.assertFalse(self.act(self.a, 'undo')['success'])
        self.assertEqual(self.picture(), after)
        self.assertEqual(self.rows(), [])

    def test_jogada_que_nao_entra_na_pilha_nao_a_invalida(self):
        """Rolar dado entra no registro mas nao na pilha: a marca acompanha e a pilha continua valendo."""
        self.act(self.a, 'change_life', {'target_seat': 0, 'delta': -5})
        self.assertTrue(self.act(self.b, 'roll_dice', {'sides': 6})['success'])
        self.assertTrue(self.act(self.a, 'roll_dice', {'sides': 20})['success'])
        mark = GameUndoMark.objects.get(game=self.game)
        self.assertEqual(mark.last_action, undo_store._last_action(self.key))
        self.assertGreater(mark.last_action, 0)
        self.restart()
        self.assertEqual(consumers.undo_info(self.game.id), {'seat': 0, 'label': 'mudar a vida'})
        self.assertTrue(self.act(self.a, 'undo')['success'])
        self.assertEqual(GamePlayer.objects.get(id=self.a.id).life, 40)

    def test_em_banco_sem_rowid_a_marca_conta_os_registros_da_partida(self):
        undo_store.USE_ROWID = False
        try:
            self.act(self.a, 'change_life', {'target_seat': 0, 'delta': -5})
            self.act(self.b, 'roll_dice', {'sides': 6})
            self.assertEqual(GameUndoMark.objects.get(game=self.game).last_action,
                             GameAction.objects.filter(game=self.game).count())
            self.restart()
            self.assertEqual(consumers.undo_info(self.game.id), {'seat': 0, 'label': 'mudar a vida'})
            self.restart()
            self.played_elsewhere()
            with self.assertLogs('realtime.game', level='WARNING'):
                self.assertIsNone(consumers.undo_info(self.game.id))
        finally:
            undo_store.USE_ROWID = None

    def test_pilha_gravada_sem_marca_e_descartada(self):
        self.act(self.a, 'change_life', {'target_seat': 0, 'delta': -5})
        GameUndoMark.objects.filter(game=self.game).delete()
        self.restart()
        with self.assertLogs('realtime.game', level='WARNING'):
            self.assertIsNone(consumers.undo_info(self.game.id))
        self.assertEqual(self.rows(), [])

    def test_caminho_antigo_por_http_apaga_a_pilha(self):
        """POST /game/<id>/ muda a partida sem passar pela mesa: o desfazer de antes nao vale mais."""
        self.act(self.a, 'change_life', {'target_seat': 0, 'delta': -1})
        self.act(self.a, 'poison', {'target_seat': 0, 'delta': 1})
        session = self.client.session
        session[ACCESS_SESSION_KEY] = True
        session[PLAYER_SESSION_KEY] = str(self.a.player_id)
        session.save()
        before = [obj.id for obj in GameObject.objects.filter(game=self.game, owner=self.a, zone='library')]
        response = self.client.post('/game/%s/' % self.game.id, data=json.dumps({'action': 'shuffle_library'}),
                                    content_type='application/json')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.rows(), [])
        self.assertIsNone(consumers.undo_info(self.game.id))
        self.assertFalse(self.act(self.a, 'undo')['success'])
        self.assertEqual(sorted(before), sorted(
            obj.id for obj in GameObject.objects.filter(game=self.game, owner=self.a, zone='library')))
        self.assertEqual(GamePlayer.objects.get(id=self.a.id).poison_counters, 1)

    # ---- reenvio do mesmo pedido de desfazer

    def test_reenvio_do_desfazer_depois_do_reinicio_nao_desfaz_outra_jogada(self):
        """A resposta do desfazer se perde, o servico reinicia e a tela reenvia o mesmo pedido."""
        self.act(self.a, 'change_life', {'target_seat': 0, 'delta': -1})
        self.act(self.a, 'poison', {'target_seat': 0, 'delta': 1})
        self.assertTrue(self.act(self.a, 'undo', cid='pedido-um-0001')['success'])
        middle = self.picture()
        self.restart()
        again = self.act(self.a, 'undo', cid='pedido-um-0001')
        self.assertTrue(again['success'])
        self.assertTrue(again.get('duplicate'))
        self.assertEqual(self.picture(), middle)
        self.assertEqual([row.action for row in self.rows()], ['change_life'])
        # Um pedido novo (outro clique) desfaz normalmente
        self.assertTrue(self.act(self.a, 'undo', cid='pedido-dois-0002')['success'])
        self.assertEqual(GamePlayer.objects.get(id=self.a.id).life, 40)

    def test_dois_desfazeres_reenviados_depois_do_reinicio_nao_valem_de_novo(self):
        for delta in (-1, -2, -3):
            self.act(self.a, 'change_life', {'target_seat': 0, 'delta': delta})
            self.act(self.a, 'poison', {'target_seat': 0, 'delta': 1})
        self.assertTrue(self.act(self.a, 'undo', cid='clique-aaaa-1')['success'])
        self.assertTrue(self.act(self.a, 'undo', cid='clique-aaaa-2')['success'])
        middle = self.picture()
        self.restart()
        self.assertTrue(self.act(self.a, 'undo', cid='clique-aaaa-1').get('duplicate'))
        self.assertTrue(self.act(self.a, 'undo', cid='clique-aaaa-2').get('duplicate'))
        self.assertEqual(self.picture(), middle)
        # O id e de cada assento: o mesmo texto vindo de outro jogador nao e reenvio
        self.assertFalse(self.act(self.b, 'undo', cid='clique-aaaa-2').get('duplicate'))

    def test_reenvio_do_ultimo_desfazer_com_a_pilha_ja_vazia(self):
        self.act(self.a, 'change_life', {'target_seat': 0, 'delta': -1})
        self.assertTrue(self.act(self.a, 'undo', cid='ultimo-clique-1')['success'])
        self.assertEqual(self.rows(), [])
        self.restart()
        again = self.act(self.a, 'undo', cid='ultimo-clique-1')
        self.assertTrue(again['success'] and again.get('duplicate'))
        self.assertEqual(GamePlayer.objects.get(id=self.a.id).life, 40)

    # ---- partida encerrada

    def test_partida_encerrada_a_mao_nao_aceita_desfazer_mesmo_com_pilha(self):
        """Entre a partida ser marcada como encerrada e a pilha ser apagada, um desfazer nao reabre."""
        self.act(self.a, 'change_life', {'target_seat': 0, 'delta': -1})
        Game.objects.filter(id=self.game.id).update(status='finished', finished_at=timezone.now())
        result = self.act(self.a, 'undo')
        self.assertFalse(result['success'])
        self.assertEqual(result['error'], 'Esta partida foi encerrada.')
        self.assertEqual(Game.objects.get(id=self.game.id).status, 'finished')
        self.assertEqual(GamePlayer.objects.get(id=self.a.id).life, 39)

    def test_golpe_final_so_fica_guardado_por_um_tempo(self):
        """Partida terminada com vencedor: o golpe final ainda volta por FINISHED_KEEP_MINUTES
        (clique errado). Depois disso a pilha gravada some e nao volta num reinicio."""
        self.act(self.a, 'change_life', {'target_seat': 1, 'delta': -40})
        self.assertEqual(Game.objects.get(id=self.game.id).status, 'finished')
        self.assertEqual(len(self.rows()), 1)
        Game.objects.filter(id=self.game.id).update(
            finished_at=timezone.now() - timedelta(minutes=undo_store.FINISHED_KEEP_MINUTES + 1))
        self.restart()
        with self.assertLogs('realtime.game', level='WARNING'):
            self.assertIsNone(consumers.undo_info(self.game.id))
        self.assertEqual(self.rows(), [])
        self.assertFalse(self.act(self.a, 'undo')['success'])
        self.assertEqual(Game.objects.get(id=self.game.id).status, 'finished')

    def state(self, gp):
        consumer = consumers.GameConsumer()
        consumer.game_id, consumer.player_id, consumer.seat = self.key, str(gp.player_id), gp.seat_position
        return consumers.GameConsumer.__dict__['get_game_state'].func(consumer)

    def test_prazo_do_golpe_final_vale_tambem_sem_reinicio(self):
        """A tela de fim oferece o desfazer a quem deu o golpe. A pilha que ficou na memoria do
        processo nao pode reabrir, dias depois, uma partida que terminou: vale o mesmo prazo."""
        self.act(self.a, 'change_life', {'target_seat': 1, 'delta': -40})
        self.assertEqual(Game.objects.get(id=self.game.id).status, 'finished')
        self.assertEqual(self.state(self.a)['undo'], {'seat': 0, 'label': 'mudar a vida'})
        Game.objects.filter(id=self.game.id).update(
            finished_at=timezone.now() - timedelta(minutes=undo_store.FINISHED_KEEP_MINUTES + 1))
        self.assertIsNone(self.state(self.a)['undo'])
        result = self.act(self.a, 'undo')
        self.assertFalse(result['success'])
        self.assertIn('terminou', result['error'])
        game = Game.objects.get(id=self.game.id)
        self.assertEqual((game.status, game.winner_id), ('finished', self.a.id))
        self.assertEqual(GamePlayer.objects.get(id=self.b.id).life, 0)

    def test_dentro_do_prazo_o_golpe_final_se_desfaz_sem_reinicio(self):
        self.act(self.a, 'change_life', {'target_seat': 1, 'delta': -40})
        Game.objects.filter(id=self.game.id).update(
            finished_at=timezone.now() - timedelta(minutes=undo_store.FINISHED_KEEP_MINUTES - 5))
        self.assertEqual(self.state(self.a)['undo'], {'seat': 0, 'label': 'mudar a vida'})
        self.assertTrue(self.act(self.a, 'undo')['success'])
        game = Game.objects.get(id=self.game.id)
        self.assertEqual((game.status, game.winner_id, game.finished_at), ('active', None, None))
        self.assertIsNone(self.state(self.a)['undo'])

    def test_limpeza_apaga_a_pilha_de_partida_terminada_ha_mais_de_uma_hora(self):
        other, other_seats = make_game()
        self.act(other_seats[0], 'change_life', {'target_seat': 1, 'delta': -40}, game=other)
        self.assertEqual(len(self.rows(other)), 1)
        Game.objects.filter(id=other.id).update(
            finished_at=timezone.now() - timedelta(minutes=undo_store.FINISHED_KEEP_MINUTES + 1))
        undo_store._purged_at[0] = time.monotonic() - undo_store.PURGE_EVERY_SECONDS - 1
        self.act(self.a, 'change_life', {'target_seat': 0, 'delta': -1})
        self.assertEqual(self.rows(other), [])
        self.assertEqual(len(self.rows()), 1)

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
