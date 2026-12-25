"""MESA-LIMITADA: a mesa 1x1 do draft pelo servidor: todos os caminhos do fim, uma entrega so."""
import json
from datetime import timedelta
from unittest import mock

from django.test import Client
from django.utils import timezone

from decks.models import Deck
from engine.bot.seats import bot_profile
from game import limited
from game.history import delete_mode
from game.models import Game, GameFinish, GameObject, GamePlayer
from game.tests_limited import LimitedBase, limited_deck

from . import consumers
from . import tests as base
from . import tests_autopay as autopay


class LimitedTableBase(LimitedBase):
    def setUp(self):
        super().setUp()
        for store in (consumers._recent_cids, consumers._undo, consumers._table_owners, consumers._limited_tasks):
            store.clear()
        self.table = self.game(source={'title': 'Sexta', 'tournament': '5f1c', 'round': 2, 'score': [1, 0]})
        self.a, self.b = self.table.players.select_related('player').order_by('seat_position')

    def consumer(self, gp):
        consumer = consumers.GameConsumer()
        consumer.game_id = str(gp.game_id)
        consumer.player_id = str(gp.player_id)
        consumer.seat = gp.seat_position
        return consumer

    def act(self, gp, action, data=None):
        return consumers.GameConsumer.__dict__['execute_game_action'].func(self.consumer(gp), action, data or {})

    def state(self, gp=None):
        return consumers.GameConsumer.__dict__['get_game_state'].func(self.consumer(gp or self.a))

    def life(self, target, value, by=None):
        return self.act(by or self.a, 'change_life', {'target_seat': target.seat_position, 'value': value})

    def expire(self):
        GameFinish.objects.filter(delivered_at__isnull=True).update(due_at=timezone.now() - timedelta(seconds=1))

    def assertEnd(self, winner):
        """Entregue exatamente uma vez, por mais que se insista."""
        self.expire()
        limited.settle_due(), limited.deliver(self.table.id), limited.settle_due()
        self.assertEqual(self.calls, [(self.table.id, winner)])


class LimitedStateTests(LimitedTableBase):
    def test_estado_leva_formato_vida_e_partida(self):
        state = self.state()
        self.assertEqual((state['format'], state['starting_life'], state['commanders']), ('limited', 20, []))
        match = state['match']
        self.assertEqual((match['title'], match['round'], match['game_number'], match['best_of'], match['score'], match['url']),
                         ('Sexta', 2, 1, 3, [1, 0], '/torneios/5f1c/'))
        self.assertEqual((match['final'], match['draw_by']), (False, None))
        self.assertFalse(state['start']['can_roll'] or state['start']['can_redo'])
        json.dumps(state)

    def test_commander_nao_muda(self):
        game, seats = base.make_game()
        state = self.state(seats[0])
        self.assertEqual((state['format'], state['starting_life'], state['match']), ('commander', 40, None))
        self.assertEqual(len(state['commanders']), 2)
        GameObject.objects.filter(owner=seats[0], zone='library').delete()
        empty = self.act(seats[0], 'draw_card')
        self.assertEqual((empty['success'], empty['error'], empty.get('code')), (False, 'Sua biblioteca esta vazia', None))
        self.act(seats[0], 'poison', {'target_seat': 1, 'delta': 12})
        game.refresh_from_db()
        self.assertEqual(game.status, 'active')
        self.assertFalse(self.act(seats[0], 'match_draw', {'op': 'offer'})['success'])
        self.assertTrue(self.act(seats[0], 'close_game')['success'])
        self.assertFalse(GameFinish.objects.exists())


class LimitedEndTests(LimitedTableBase):
    def test_vida_a_zero_espera_o_prazo(self):
        self.life(self.b, 0)
        state = self.state()
        self.assertEqual((state['status'], state['match']['final']), ('finished', False))
        self.assertGreater(state['match']['undo_left'], 5)
        self.assertEqual(self.calls, [])
        self.assertEnd(0)
        self.assertTrue(self.state()['match']['final'])
        self.assertIsNone(self.state()['undo'])

    def test_desfazer_o_golpe_reabre_e_depois_de_valer_nao(self):
        self.life(self.b, -3)
        self.assertTrue(self.act(self.a, 'undo')['success'])
        self.table.refresh_from_db()
        self.assertEqual((self.table.status, GameFinish.objects.count(), self.calls), ('active', 0, []))
        self.b.refresh_from_db()
        self.assertEqual((self.b.life, self.b.is_alive), (20, True))
        self.life(self.b, 0)
        self.assertEnd(0)
        self.assertEqual(self.act(self.a, 'undo')['error'], consumers.LIMITED_OVER)
        self.assertEqual(self.life(self.b, 5)['error'], consumers.LIMITED_OVER)
        self.table.refresh_from_db()
        self.assertEqual(self.table.status, 'finished')

    def test_corrigir_a_vida_na_mao_tambem_reabre(self):
        self.life(self.b, 0)
        self.life(self.b, 2)
        self.table.refresh_from_db()
        self.assertEqual((self.table.status, GameFinish.objects.count()), ('active', 0))
        self.life(self.a, 0, by=self.b)
        self.assertEnd(1)

    def test_quem_perdeu_confirma_e_vale_na_hora(self):
        self.assertFalse(self.act(self.b, 'match_confirm')['success'])
        self.life(self.b, 0)
        self.assertFalse(self.act(self.a, 'match_confirm')['success'])
        self.assertEqual(self.calls, [])
        self.assertTrue(self.act(self.b, 'match_confirm')['success'])
        self.assertEnd(0)

    def test_veneno(self):
        self.act(self.a, 'poison', {'target_seat': 1, 'delta': 10})
        self.table.refresh_from_db()
        self.assertEqual(self.table.winner_id, self.a.id)
        self.act(self.a, 'poison', {'target_seat': 1, 'delta': -1})
        self.table.refresh_from_db()
        self.assertEqual(self.table.status, 'active')
        self.act(self.a, 'poison', {'target_seat': 1, 'delta': 1})
        self.assertEnd(0)

    def test_biblioteca_vazia_so_perde_quando_a_pessoa_confirma(self):
        GameObject.objects.filter(owner=self.a, zone='library').delete()
        first = self.act(self.a, 'draw_card')
        self.assertEqual((first['success'], first['code']), (False, 'library_empty'))
        self.table.refresh_from_db()
        self.assertEqual(self.table.status, 'active')
        self.assertTrue(self.act(self.a, 'draw_card', {'lose': True})['success'])
        self.assertEnd(1)

    def test_desistir_vale_na_hora_e_uma_vez(self):
        self.assertTrue(self.act(self.a, 'concede')['success'])
        self.assertEqual(self.calls, [(self.table.id, 1)])
        self.assertFalse(self.act(self.a, 'concede')['success'])
        self.assertFalse(self.act(self.b, 'concede')['success'])
        self.assertEnd(1)

    def test_vencedor_nao_desiste_no_prazo(self):
        self.life(self.b, 0)
        self.assertFalse(self.act(self.a, 'concede')['success'])
        self.assertEnd(0)

    def test_empate_combinado(self):
        self.assertTrue(self.act(self.a, 'match_draw', {'op': 'offer'})['success'])
        self.assertFalse(self.act(self.a, 'match_draw', {'op': 'accept'})['success'])
        self.assertEqual(self.state()['match']['draw_by'], 0)
        self.act(self.b, 'match_draw', {'op': 'refuse'})
        self.assertIsNone(self.state()['match']['draw_by'])
        self.assertFalse(self.act(self.b, 'match_draw', {'op': 'accept'})['success'])
        self.act(self.b, 'match_draw', {'op': 'offer'})
        self.assertTrue(self.act(self.a, 'match_draw', {'op': 'accept'})['success'])
        self.assertEnd(None)

    def test_proposta_de_empate_vence_quando_o_turno_passa(self):
        self.act(self.a, 'match_draw', {'op': 'offer'})
        Game.objects.filter(id=self.table.id).update(turn_number=2)
        self.assertIsNone(self.state()['match']['draw_by'])
        self.assertFalse(self.act(self.b, 'match_draw', {'op': 'accept'})['success'])

    def test_morte_dupla_e_empate_e_pode_voltar(self):
        with mock.patch.object(consumers, 'UNDO_MERGE_SECONDS', -1):
            self.life(self.b, 0)
            self.life(self.a, 0)
            self.table.refresh_from_db()
            self.assertEqual((self.table.status, self.table.winner_id), ('finished', None))
            self.assertTrue(self.act(self.a, 'undo')['success'])
            self.table.refresh_from_db()
            self.assertEqual((self.table.status, self.table.winner_id), ('finished', self.a.id))
            self.life(self.a, 0)
        self.assertEnd(None)

    def test_carta_nao_vai_para_a_zona_de_comando(self):
        card = GameObject.objects.filter(owner=self.a, zone='hand').first()
        self.assertFalse(self.act(self.a, 'move_card', {'object_id': str(card.id), 'zone': 'command'})['success'])
        card.refresh_from_db()
        self.assertEqual(card.zone, 'hand')

    def test_ficar_com_a_mao_inicial_fica_gravado(self):
        self.assertEqual(self.state()['match']['kept'], [])
        self.assertTrue(self.act(self.a, 'mulligan_keep', {'object_ids': []})['success'])
        self.assertFalse(self.act(self.a, 'mulligan_keep', {'object_ids': []})['success'])
        self.assertTrue(self.act(self.b, 'mulligan')['success'])
        self.assertEqual(self.state()['match']['kept'], [0])
        # 1x1: o primeiro mulligan ja custa uma carta
        self.assertEqual(self.state(self.b)['mulligans'][1 if 1 in self.state(self.b)['mulligans'] else '1'], {'count': 1, 'owed': 1})
        card = GameObject.objects.filter(owner=self.b, zone='hand').first()
        self.assertTrue(self.act(self.b, 'mulligan_keep', {'object_ids': [str(card.id)]})['success'])
        self.assertEqual(self.state()['match']['kept'], [0, 1])
        self.assertEqual(GameObject.objects.filter(owner=self.b, zone='hand').count(), 6)

    def test_encerrar_e_sortear_nao_valem(self):
        self.assertEqual(self.act(self.a, 'close_game')['error'], consumers.LIMITED_NO_CLOSE)
        self.assertFalse(self.act(self.a, 'set_starting_player')['success'])
        self.assertEqual(self.calls, [])

    def test_expirou_por_fora_da_mesa(self):
        limited.finish(self.table, 1, reason='expired', text='Prazo vencido')
        self.assertEqual(self.act(self.a, 'draw_card')['error'], consumers.LIMITED_OVER)
        self.assertEnd(1)

    def test_partida_contra_bot(self):
        bot = bot_profile('medio', 0)
        game = limited.create_match_game([(self.ana, self.deck_a), (bot, limited_deck(bot))], best_of=3, game_number=1, first_seat=0)
        me = game.players.get(seat_position=0)
        self.assertFalse(self.act(me, 'match_draw', {'op': 'offer'})['success'])
        self.assertTrue(self.act(me, 'concede')['success'])
        self.assertEqual(self.calls, [(game.id, 1)])
        # venceu o bot: quem confirma e a propria pessoa
        game = limited.create_match_game([(self.ana, self.deck_a), (bot, limited_deck(bot))], best_of=3, game_number=2, first_seat=0)
        me = game.players.get(seat_position=0)
        self.act(me, 'change_life', {'target_seat': 1, 'value': 0})
        self.assertTrue(self.act(me, 'match_confirm')['success'])
        self.assertEqual(self.calls[1:], [(game.id, 0)])


class LimitedSocketTests(LimitedTableBase):
    """A tarefa que espera o prazo entrega e avisa as telas, sem ninguem clicar."""
    cookie = base.GameSocketTests.cookie
    socket = base.GameSocketTests.socket
    read_until = base.GameSocketTests.read_until
    enter = base.GameSocketTests.enter
    run_async = base.GameSocketTests.run_async

    def setUp(self):
        super().setUp()
        for store in (consumers._presence, consumers._game_conns, consumers._game_tickers, consumers._game_seen_at, consumers._presence_sent):
            store.clear()
        self.path = '/ws/game/%s/' % self.table.id
        self.comms = []
        self.cookies = {gp.id: self.cookie(gp) for gp in (self.a, self.b)}

    def test_prazo_vence_e_as_duas_telas_recebem_o_fim(self):
        async def body():
            one, two = await self.enter(self.a), await self.enter(self.b)
            await one.send_json_to({'action': 'change_life', 'data': {'target_seat': 1, 'value': 0}})
            for comm in (one, two):
                await self.read_until(comm, 'game_state', lambda m: m['state']['status'] == 'finished' and not m['state']['match']['final'])
                await self.read_until(comm, 'game_state', lambda m: m['state']['match']['final'])
        with mock.patch.object(limited, 'GRACE_SECONDS', 1):
            self.run_async(body)
        self.assertEqual(self.calls, [(self.table.id, 0)])

    def test_reinicio_no_prazo_a_primeira_conexao_entrega(self):
        self.life(self.b, 0)
        self.expire()
        consumers._limited_tasks.clear()

        async def body():
            comm = self.socket(self.cookies[self.b.id])
            await comm.connect()
            for _ in range(60):
                import asyncio
                if self.calls:
                    break
                await asyncio.sleep(0.05)
        self.run_async(body)
        self.assertEqual(self.calls, [(self.table.id, 0)])


class LimitedAssistTests(autopay.AutopayBase):
    """Auto-Pay e Assistente com deck sem comandante: as contas sao as mesmas, com 20 de vida."""
    def setUp(self):
        super().setUp()
        for gp in self.seats:
            Deck.objects.filter(id=gp.deck_id).update(format=Deck.LIMITED, commander=None)
        GameObject.objects.filter(is_commander=True).delete()
        self.game.format = 'limited'
        self.game.kind = 'draft'
        self.game.save()
        GamePlayer.objects.filter(game=self.game).update(life=20)
        self.a, self.b = GamePlayer.objects.filter(game=self.game).select_related('player', 'deck').order_by('seat_position')

    def test_paga_com_basico_e_com_mana_de_qualquer_cor(self):
        forest, city = self.permanent(self.a, 'Forest'), self.permanent(self.a, 'City of Brass')
        spell = self.in_hand(self.a, 'Magica dourada', '{G}{W}', colors='G,W')
        preview = self.pay(self.a, spell)
        self.assertEqual({tap['id']: tap['mana'] for tap in preview['plan']['taps']}, {str(forest.id): ['G'], str(city.id): ['W']})
        self.assertEqual((preview['plan']['life_after'], self.life()), (19, 19))

    def test_command_tower_nao_gera_nada_e_nao_quebra(self):
        self.permanent(self.a, 'Command Tower')
        self.permanent(self.a, 'Forest')
        spell = self.in_hand(self.a, 'Magica verde', '{1}{G}', colors='G')
        self.assertFalse(self.preview(self.a, spell)['plan']['payable'])
        self.permanent(self.a, 'Forest')
        self.pay(self.a, spell)
        self.assertEqual(self.fresh(spell).zone, 'battlefield')

    def test_painel_de_habilidades_e_estado(self):
        self.permanent(self.a, 'Llanowar Elves')
        self.permanent(self.a, 'Arcane Signet')
        json.dumps(self.state())


class LimitedPagesTests(LimitedTableBase):
    """Nada do draft conta no Commander, e nenhuma pagina quebra."""
    def setUp(self):
        super().setUp()
        self.client = Client()
        session = self.client.session
        session['table_access'], session['player_id'], session['pin_ok'] = True, str(self.ana.id), str(self.ana.id)
        session.save()

    def get(self, url, code=200):
        response = self.client.get(url, follow=True)
        self.assertEqual(response.status_code, code, url)
        return response.content.decode()

    def play(self):
        self.act(self.a, 'change_phase', {'phase': 'main2'})
        self.life(self.b, 12)
        self.life(self.b, 0)
        self.assertEnd(0)

    def test_mesa_abre_sem_comandante(self):
        html = self.get('/game/%s/' % self.table.id)
        self.assertIn('is-limited', html)

    def test_resumo_e_replay(self):
        self.play()
        text = self.get('/game/%s/resumo/' % self.table.id)
        self.assertIn('Sexta', text)
        self.assertIn('/torneios/5f1c/', text)
        self.assertNotIn('Partida de Commander', text)
        self.assertIn('Sexta', self.get('/game/%s/replay/' % self.table.id))

    def test_paginas_nao_mostram_o_deck_nem_contam(self):
        self.play()
        for url in ('/', '/lobby/', '/decks/', '/grupo/', '/profile/', '/perfis/%s/' % self.ana.slug):
            response = self.client.get(url, follow=True)
            self.assertLess(response.status_code, 500, url)
            self.assertNotIn(str(self.deck_a.id), response.content.decode(), url)
        self.assertFalse(Game.objects.counted().exists())
        self.assertFalse(Deck.visible().exists())

    def test_apagar_e_encerrar_recusados(self):
        for path in ('encerrar', 'apagar'):
            self.client.post('/game/%s/%s/' % (self.table.id, path))
        self.table.refresh_from_db()
        self.assertEqual(self.table.status, 'active')
        self.play()
        self.assertIsNone(delete_mode(Game.objects.get(id=self.table.id), self.a))
        self.client.post('/game/%s/apagar/' % self.table.id)
        self.assertTrue(Game.objects.filter(id=self.table.id).exists())
