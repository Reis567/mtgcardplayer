"""Testes do WebSocket da partida: quem entra, batimento, quedas e reenvio de jogadas."""
import asyncio
import json
import uuid
from unittest import mock

from asgiref.sync import async_to_sync
from channels.auth import AuthMiddlewareStack
from channels.routing import URLRouter
from channels.sessions import SessionMiddlewareStack
from channels.testing import WebsocketCommunicator
from django.contrib.sessions.backends.db import SessionStore
from django.test import TransactionTestCase

from accounts.models import PlayerProfile
from cards.models import Card
from decks.models import Deck
from game.models import Game, GameAction, GameObject, GamePlayer

from . import consumers
from .routing import websocket_urlpatterns

application = SessionMiddlewareStack(AuthMiddlewareStack(URLRouter(websocket_urlpatterns)))


def make_card(name, type_line='Creature'):
    return Card.objects.create(
        scryfall_id=uuid.uuid4(), name=name, type_line=type_line, set_code='tst', set_name='Teste', rarity='common')


def make_game(players=2, hand=3, library=6):
    game = Game.objects.create(status='active', turn_number=1, current_phase='main1', active_player_seat=0)
    seats = []
    for seat in range(players):
        profile = PlayerProfile.objects.create(nickname='Jogador%d-%s' % (seat, uuid.uuid4().hex[:6]))
        commander = make_card('Comandante %d' % seat, 'Legendary Creature')
        deck = Deck.objects.create(owner=profile, name='Deck %d' % seat, commander=commander, is_valid=True)
        gp = GamePlayer.objects.create(game=game, player=profile, deck=deck, seat_position=seat, life=40)
        seats.append(gp)
        GameObject.objects.create(game=game, card=commander, owner=gp, controller=gp, zone='command', is_commander=True)
        for index in range(hand + library):
            GameObject.objects.create(
                game=game, card=make_card('Carta %d-%d' % (seat, index)), owner=gp, controller=gp,
                zone='hand' if index < hand else 'library', zone_position=index)
    GameAction.objects.create(game=game, action_type='game_start', display_text='Partida iniciada!',
                              turn_number=1, phase='main1')
    return game, seats


class GameSocketTests(TransactionTestCase):
    def setUp(self):
        for store in (consumers._presence, consumers._game_conns, consumers._game_tickers, consumers._game_seen_at,
                      consumers._presence_sent, consumers._recent_cids, consumers._undo):
            store.clear()
        self.game, self.seats = make_game()
        self.key = str(self.game.id)
        self.path = '/ws/game/%s/' % self.game.id
        self.comms = []
        # As sessoes sao criadas aqui: dentro do trecho assincrono nao se fala com o banco direto
        self.cookies = {gp.id: self.cookie(gp) for gp in self.seats}

    def cookie(self, gp=None, access=True):
        session = SessionStore()
        if access:
            session['table_access'] = True
        if gp is not None:
            session['player_id'] = str(gp.player_id)
        session.create()
        return session.session_key

    def socket(self, cookie=None):
        headers = [(b'host', b'testserver')]
        if cookie:
            headers.append((b'cookie', b'sessionid=' + cookie.encode()))
        comm = WebsocketCommunicator(application, self.path, headers=headers)
        self.comms.append(comm)
        return comm

    async def read_until(self, comm, kind, where=None, limit=40):
        for _ in range(limit):
            message = json.loads(await comm.receive_from(timeout=3))
            if message.get('type') == kind and (where is None or where(message)):
                return message
        raise AssertionError('mensagem %s nao chegou' % kind)

    async def enter(self, gp):
        comm = self.socket(self.cookies[gp.id])
        connected, _ = await comm.connect()
        self.assertTrue(connected)
        await self.read_until(comm, 'game_state')
        return comm

    def run_async(self, body):
        async def wrapped():
            try:
                await body()
            finally:
                for comm in self.comms:
                    try:
                        await comm.disconnect()
                    except BaseException:
                        pass
                for task in list(consumers._game_tickers.values()):
                    task.cancel()
                await asyncio.sleep(0)
        async_to_sync(wrapped)()

    def hand_size(self, gp):
        return GameObject.objects.filter(game=self.game, owner=gp, zone='hand').count()

    def test_sem_sessao_ou_fora_da_partida_recebe_o_motivo_e_nao_o_estado(self):
        _, other_seats = make_game()
        # PENDENCIAS: perfil ativo que nao esta sentado agora assiste (ver SpectatorTests);
        # sem acesso, sem perfil ou com perfil desativado continua barrado
        PlayerProfile.objects.filter(id=other_seats[0].player_id).update(active=False)
        cases = (
            (None, 'auth'),
            (self.cookie(None), 'auth'),
            (self.cookie(self.seats[0], access=False), 'auth'),
            (self.cookie(other_seats[1], access=False), 'auth'),
            (self.cookie(other_seats[0]), 'not_player'),
        )

        async def body():
            for cookie, code in cases:
                comm = self.socket(cookie)
                connected, _ = await comm.connect()
                self.assertTrue(connected)
                first = json.loads(await comm.receive_from(timeout=3))
                self.assertEqual((first['type'], first['code']), ('fatal', code))
                closed = await comm.receive_output(timeout=3)
                self.assertEqual(closed['type'], 'websocket.close')
            self.assertFalse(consumers._game_conns.get(self.key))
        self.run_async(body)

    def test_partida_que_nao_existe_avisa_e_fecha(self):
        cookie = self.cookie(self.seats[0])
        self.path = '/ws/game/%s/' % uuid.uuid4()

        async def body():
            comm = self.socket(cookie)
            await comm.connect()
            first = json.loads(await comm.receive_from(timeout=3))
            self.assertEqual((first['type'], first['code']), ('fatal', 'not_found'))
        self.run_async(body)

    def test_batimento_responde_e_a_latencia_aparece_na_presenca(self):
        async def body():
            a = await self.enter(self.seats[0])
            await a.send_json_to({'action': 'ping', 't': 123.5, 'rtt': 42})
            pong = await self.read_until(a, 'pong')
            self.assertEqual(pong['t'], 123.5)
            b = await self.enter(self.seats[1])
            presence = await self.read_until(b, 'presence', lambda m: '0' in m['seats'])
            self.assertTrue(presence['seats']['0']['online'])
            self.assertEqual(presence['seats']['0']['rtt'], 42)
            self.assertEqual(presence['pass_after'], consumers.ABSENT_PASS_SECONDS)
        self.run_async(body)

    def test_jogada_reenviada_com_o_mesmo_id_vale_uma_vez(self):
        gp = self.seats[0]
        before = self.hand_size(gp)

        async def body():
            a = await self.enter(gp)
            await a.send_json_to({'action': 'draw_card', 'data': {}, 'cid': 'abc123-1'})
            first = await self.read_until(a, 'action_result')
            self.assertTrue(first['result']['success'])
            self.assertEqual(first['cid'], 'abc123-1')
            self.assertNotIn('duplicate', first['result'])
            # A conexao caiu antes da resposta: a tela reconecta e manda de novo
            await a.disconnect()
            again = await self.enter(gp)
            await again.send_json_to({'action': 'draw_card', 'data': {}, 'cid': 'abc123-1'})
            second = await self.read_until(again, 'action_result')
            self.assertTrue(second['result']['success'])
            self.assertTrue(second['result']['duplicate'])
            # Outro id e outra jogada
            await again.send_json_to({'action': 'draw_card', 'data': {}, 'cid': 'abc123-2'})
            third = await self.read_until(again, 'action_result')
            self.assertNotIn('duplicate', third['result'])
        self.run_async(body)
        self.assertEqual(self.hand_size(gp), before + 2)

    def test_quem_saiu_aparece_ausente_e_o_turno_dele_pode_ser_passado_depois_do_prazo(self):
        a_gp, b_gp = self.seats

        async def body():
            a = await self.enter(a_gp)
            b = await self.enter(b_gp)

            # Quem esta na vez esta conectado: ninguem passa por ele
            await b.send_json_to({'action': 'next_turn', 'data': {'absent': True}, 'cid': 'pass00-1'})
            refused = await self.read_until(b, 'action_result')
            self.assertFalse(refused['result']['success'])

            await a.disconnect()
            gone = await self.read_until(b, 'presence', lambda m: not m['seats']['0']['online'])
            self.assertEqual(gone['seats']['0']['n'], 0)

            # Caiu agora: ainda pode voltar
            await b.send_json_to({'action': 'next_turn', 'data': {'absent': True}, 'cid': 'pass00-2'})
            early = await self.read_until(b, 'action_result')
            self.assertFalse(early['result']['success'])
            self.assertIn('passar a vez em', early['result']['error'])

            # Passou do prazo
            consumers._presence[self.key][0]['left_at'] -= consumers.ABSENT_PASS_SECONDS + 1
            await b.send_json_to({'action': 'next_turn', 'data': {'absent': True}, 'cid': 'pass00-3'})
            done = await self.read_until(b, 'action_result')
            self.assertTrue(done['result']['success'])
        self.run_async(body)

        self.game.refresh_from_db()
        self.assertEqual(self.game.active_player_seat, 1)
        self.assertEqual(self.game.turn_number, 2)
        texts = list(GameAction.objects.filter(game=self.game).values_list('display_text', flat=True))
        self.assertTrue(any('passou o turno de' in text and 'sem conexão' in text for text in texts), texts)
        # Ninguem foi tirado da partida por ter caido
        self.assertEqual(GamePlayer.objects.filter(game=self.game, is_alive=True).count(), 2)

    def test_mensagens_malformadas_gigantes_e_em_rajada_nao_derrubam_a_mesa(self):
        gp = self.seats[0]

        async def body():
            a = await self.enter(gp)
            b = await self.enter(self.seats[1])
            for raw in ('isto nao e json', '[1,2,3]', '"texto"', 'null', '{"action": {"x": 1}}',
                        '{"action": "move_card", "data": "x"}', '{"action": "chat", "message": {"a": 1}}',
                        '{"action": "create_arrows", "data": []}', '{"action": "create_arrows", "data": {"arrows": [1, "x", {"a": 1}]}}',
                        '{"action": "remove_arrow", "data": {"arrow": "x"}}', '{"action": "sync_stacks", "data": 5}',
                        '{"action": "presence", "data": [1]}', '{"action": "send_emote", "data": "x"}',
                        '{"action": "next_turn", "data": {"absent": {"x": 1}}, "cid": {"a": 1}}'):
                await a.send_to(text_data=raw)
            # A conexao continua de pe e a jogada seguinte vale
            await a.send_json_to({'action': 'draw_card', 'data': {}, 'cid': 'cid-000002'})
            for _ in range(20):
                ack = await self.read_until(a, 'action_result')
                if ack.get('cid') == 'cid-000002':
                    break
            self.assertTrue(ack['result']['success'])

            # Seta com campos estranhos: os outros recebem so os campos conhecidos
            await a.send_json_to({'action': 'create_arrows', 'data': {'arrows': [
                {'sourceCardId': 'abc', 'targetType': 'player', 'targetId': 1, 'creatorSeat': 99,
                 'html': '<img onerror=x>', 'targetX': 'NaN'}]}})
            update = await self.read_until(b, 'arrows_update')
            self.assertEqual(update['arrows'], [{'sourceCardId': 'abc', 'targetType': 'player', 'targetId': 1, 'creatorSeat': 0}])

            # Rajada: toda jogada tem resposta, aceita ou recusada, e a maior parte e recusada
            # (reposicao quase parada: sem isto, numa maquina lenta a cota volta antes de a jogada seguinte ser lida)
            slow = mock.patch.object(consumers, 'RATE_PER_SECOND', 0.5)
            slow.start()
            self.addCleanup(slow.stop)
            total = consumers.RATE_CAPACITY + 250
            for _ in range(total):
                await a.send_json_to({'action': 'change_life', 'data': {'target_seat': 0, 'delta': -1}})
            refused = applied = 0
            while refused + applied < total:
                message = json.loads(await a.receive_from(timeout=5))
                if message.get('type') == 'action_result':
                    if message['result'].get('code') == 'rate':
                        refused += 1
                    else:
                        applied += 1
            self.assertGreater(refused, 100)
            self.assertLess(applied, consumers.RATE_CAPACITY + 100)
            slow.stop()

            await a.send_to(text_data=json.dumps({'action': 'chat', 'message': 'x', 'pad': 'y' * (consumers.MAX_MESSAGE_CHARS + 10)}))
            error = await self.read_until(a, 'error')
            self.assertEqual(error['code'], 'too_big')
            # O outro jogador segue na mesa
            await b.send_json_to({'action': 'ping', 't': 5})
            # (antes do pong ha ate um aviso por jogada aceita na fila dele)
            self.assertEqual((await self.read_until(b, 'pong', limit=2 * total))['t'], 5)
        self.run_async(body)

    def test_conexao_muda_e_derrubada_e_os_outros_ficam_sabendo(self):
        a_gp, b_gp = self.seats
        old = (consumers.HEARTBEAT_SECONDS, consumers.HEARTBEAT_TIMEOUT)
        consumers.HEARTBEAT_SECONDS, consumers.HEARTBEAT_TIMEOUT = 0.05, 0.25

        async def body():
            try:
                # B e uma pagina antiga: nunca responde ao batimento e nao pode ser derrubada por isso
                b = await self.enter(b_gp)
                a = await self.enter(a_gp)
                await a.send_json_to({'action': 'ping', 't': 1})   # A responde ao batimento... e depois some
                gone = await self.read_until(b, 'presence', lambda m: '0' in m['seats'] and not m['seats']['0']['online'], limit=200)
                self.assertFalse(gone['seats']['0']['online'])
                self.assertTrue(gone['seats']['1']['online'])
                self.assertEqual(len(consumers._game_conns[self.key]), 1)
                # B continua na mesa e joga
                await b.send_json_to({'action': 'change_life', 'data': {'target_seat': 1, 'delta': -1}})
                result = await self.read_until(b, 'action_result', limit=200)
                self.assertTrue(result['result']['success'])
            finally:
                consumers.HEARTBEAT_SECONDS, consumers.HEARTBEAT_TIMEOUT = old
        self.run_async(body)


INTERNAL_TEXT = ('Traceback', 'object has no attribute', 'invalid literal', 'is not a valid UUID', 'matching query',
                 'unhashable', 'not subscriptable', 'unsupported operand', 'must be', 'Field ', 'expected ')


class ActionSafetyTests(TransactionTestCase):
    """Regras que valem no servidor, seja qual for a pagina que mandou o pedido."""

    def setUp(self):
        for store in (consumers._presence, consumers._game_conns, consumers._recent_cids, consumers._undo):
            store.clear()
        self.game, self.seats = make_game()
        self.a, self.b = self.seats

    def act(self, gp, action, data=None, game=None):
        consumer = consumers.GameConsumer()
        consumer.game_id = str((game or self.game).id)
        consumer.player_id = str(gp.player_id)
        consumer.seat = gp.seat_position
        run = consumers.GameConsumer.__dict__['execute_game_action'].func
        return run(consumer, action, {} if data is None else data)

    def objects_of(self, gp, zone):
        return list(GameObject.objects.filter(game=gp.game, owner=gp, zone=zone).order_by('zone_position'))

    def log_texts(self):
        return list(GameAction.objects.filter(game=self.game).values_list('display_text', flat=True))

    def test_registro_nao_diz_o_nome_de_carta_entre_mao_e_biblioteca(self):
        card = self.objects_of(self.a, 'hand')[0]
        self.assertTrue(self.act(self.a, 'put_top', {'object_id': str(card.id)})['success'])
        self.assertTrue(self.act(self.a, 'draw_card')['success'])
        self.assertTrue(self.act(self.a, 'shuffle_into', {'object_id': str(card.id)})['success'])
        tutored = self.objects_of(self.a, 'library')[0]
        self.assertTrue(self.act(self.a, 'move_card', {'object_id': str(tutored.id), 'zone': 'hand'})['success'])
        other = self.objects_of(self.a, 'hand')[0]
        self.assertTrue(self.act(self.a, 'put_bottom', {'object_id': str(other.id)})['success'])
        for text in self.log_texts():
            for hidden in (card, tutored, other):
                self.assertNotIn(hidden.card.name, text)

    def test_registro_diz_o_nome_quando_a_carta_e_publica(self):
        card = self.objects_of(self.a, 'hand')[0]
        self.assertTrue(self.act(self.a, 'move_card', {'object_id': str(card.id), 'zone': 'battlefield'})['success'])
        self.assertTrue(any(card.card.name in text for text in self.log_texts()))

    def test_carta_de_outra_partida_nao_existe_para_esta(self):
        other_game, other_seats = make_game()
        foreign = GameObject.objects.filter(game=other_game, owner=other_seats[0], zone='hand').first()
        for action, data in (('move_card', {'zone': 'battlefield'}), ('tap_card', {}), ('add_counter', {'counter_type': 'x'}),
                             ('put_top', {}), ('reveal_card', {}), ('copy_object', {}), ('flip_card', {})):
            result = self.act(self.a, action, {'object_id': str(foreign.id), **data})
            self.assertFalse(result['success'], action)
            self.assertNotIn('revealed_card', result)
        foreign.refresh_from_db()
        self.assertEqual(foreign.zone, 'hand')

    def test_quem_nao_esta_na_partida_nao_age(self):
        _, other_seats = make_game()
        result = self.act(other_seats[0], 'change_life', {'target_seat': 0, 'delta': -5})
        self.assertFalse(result['success'])
        self.a.refresh_from_db()
        self.assertEqual(self.a.life, 40)

    def test_mao_biblioteca_e_comando_alheios_nao_sao_mexidos(self):
        for zone in ('hand', 'library', 'command'):
            target = self.objects_of(self.b, zone)[0] if zone != 'command' else GameObject.objects.get(game=self.game, owner=self.b, zone='command')
            for action, data in (('move_card', {'zone': 'battlefield', 'target_seat': 0}), ('reveal_card', {}),
                                 ('put_top', {}), ('put_bottom', {}), ('shuffle_into', {})):
                result = self.act(self.a, action, {'object_id': str(target.id), **data})
                self.assertFalse(result['success'], (zone, action))
                self.assertNotIn('revealed_card', result)
            target.refresh_from_db()
            self.assertEqual((target.zone, target.controller_id), (zone, self.b.id))

    def test_carta_emprestada_que_sai_do_campo_volta_para_o_dono(self):
        card = self.objects_of(self.b, 'hand')[0]
        self.act(self.b, 'move_card', {'object_id': str(card.id), 'zone': 'battlefield'})
        self.assertFalse(self.act(self.a, 'move_card', {'object_id': str(card.id), 'zone': 'battlefield', 'target_seat': 0})['success'])
        self.assertTrue(self.act(self.b, 'move_card', {'object_id': str(card.id), 'zone': 'battlefield', 'target_seat': 0})['success'])
        card.refresh_from_db()
        self.assertEqual(card.controller_id, self.a.id)
        self.act(self.a, 'move_card', {'object_id': str(card.id), 'zone': 'hand'})
        card.refresh_from_db()
        self.assertEqual((card.zone, card.controller_id), ('hand', self.b.id))

    def test_entradas_malformadas_viram_erro_comum(self):
        cases = [
            ('move_card', {'object_id': {'a': 1}, 'zone': ['hand']}), ('move_card', {'object_id': 'nao-e-uuid', 'zone': 'hand'}),
            ('move_card', {'object_id': None, 'zone': 'battlefield', 'target_seat': {'x': 1}, 'row': 5}),
            ('change_life', {'target_seat': {'$gt': 0}, 'delta': 'abc'}), ('change_life', {'target_seat': 99, 'delta': 10 ** 30}),
            ('tap_card', {'object_id': 'nao-e-uuid'}), ('tap_card', {'object_id': ['a']}),
            ('reorder_scry', {'order': [1, 'a', None, {'id': 5}]}), ('reorder_scry', {'order': 'abc'}),
            ('create_token', {'token_name': {'x': 1}, 'count': 'muitos'}), ('create_token', {'count': 10 ** 9}),
            ('add_counter', {'object_id': None, 'counter_type': ['x']}), ('remove_counter', {'object_id': 5}),
            ('commander_damage', {'target_seat': 'a', 'commander_id': [], 'delta': {}}), ('poison', {'target_seat': [], 'delta': None}),
            ('player_counter', {'target_seat': 'x', 'color': {}, 'delta': 'y'}), ('set_title', {'title': [], 'seat': {}}),
            ('go_to_phase', {'phase': {'x': 1}}), ('scry', {'count': 'x'}), ('look_top', {'count': -5}), ('mill', {'count': []}),
            ('attach', {'object_id': {}, 'target_id': []}), ('card_note', {'object_id': 1, 'text': {'a': 1}}),
            ('set_daynight', {'value': ['day']}), ('copy_object', {'object_id': 'x', 'count': 'y'}),
            ('zone_to_library', {'zone': {}, 'mode': []}), ('set_battlefield_row', {'object_id': [], 'row': {}}),
            ('set_starting_player', {'seat': 'x', 'roll': []}), ('roll_dice', {'sides': 'x'}), ('face_down', {'object_id': {}}),
            ('acao_que_nao_existe', {}),
        ]
        for action, data in cases:
            with self.assertLogs('realtime.game', level='INFO'):   # o detalhe do erro fica no registro
                consumers.log.info('caso %s', action)
                result = self.act(self.a, action, data)
            self.assertIsInstance(result, dict, (action, data))
            self.assertIn('success', result, (action, data))
            text = json.dumps(result, default=str)
            for leak in INTERNAL_TEXT:
                self.assertNotIn(leak, text, (action, data))
        self.a.refresh_from_db()
        self.assertEqual(self.a.life, 40)

    def test_texto_de_jogador_nao_carrega_html(self):
        self.act(self.a, 'create_token', {'token_name': '<img src=x onerror=alert(1)>', 'token_abilities': '"><script>x</script>'})
        token = GameObject.objects.get(game=self.game, is_token=True)
        card = self.objects_of(self.a, 'hand')[0]
        self.act(self.a, 'move_card', {'object_id': str(card.id), 'zone': 'battlefield'})
        self.act(self.a, 'card_note', {'object_id': str(card.id), 'text': '<b onmouseover=x>oi</b>'})
        self.act(self.a, 'add_counter', {'object_id': str(card.id), 'counter_type': '<i>x</i>'})
        self.game.refresh_from_db()
        values = [token.token_name, token.token_abilities, *self.log_texts(), json.dumps(self.game.table_state)]
        card.refresh_from_db()
        values.append(json.dumps(card.counters))
        for value in values:
            self.assertNotRegex(value or '', r'[<>]')

    def test_sorteio_de_quem_comeca_so_no_primeiro_turno(self):
        self.assertTrue(self.act(self.b, 'set_starting_player', {'seat': 1, 'roll': 20})['success'])
        self.act(self.b, 'next_turn')
        self.assertFalse(self.act(self.a, 'set_starting_player', {'seat': 0, 'roll': 20})['success'])


# PENDENCIAS: setas guardadas na partida
class ArrowMemoryTests(TransactionTestCase):
    """As setas desenhadas ficam na partida: quem recarrega ou entra depois ve as mesmas."""

    setUp = GameSocketTests.setUp
    cookie = GameSocketTests.cookie
    socket = GameSocketTests.socket
    read_until = GameSocketTests.read_until
    enter = GameSocketTests.enter
    run_async = GameSocketTests.run_async

    def field_card(self, gp):
        obj = GameObject.objects.filter(game=self.game, owner=gp, zone='hand').first()
        obj.zone = 'battlefield'
        obj.battlefield_row = 'creatures'
        obj.save()
        return str(obj.id)

    async def first_state(self, gp):
        comm = self.socket(self.cookies[gp.id])
        await comm.connect()
        return comm, (await self.read_until(comm, 'game_state'))['state']

    def test_seta_chega_no_estado_de_quem_recarrega_e_some_quando_e_tirada(self):
        a_gp, b_gp = self.seats
        source = self.field_card(a_gp)

        async def body():
            a = await self.enter(a_gp)
            b = await self.enter(b_gp)
            await a.send_json_to({'action': 'create_arrows', 'data': {'arrows': [
                {'sourceCardId': source, 'targetType': 'player', 'targetId': 1, 'html': '<b>x</b>'},
                {'sourceCardId': 'carta-que-nao-esta-no-campo', 'targetType': 'player', 'targetId': 1}]}})
            await self.read_until(b, 'arrows_update')
            # B recarrega a pagina: o estado inicial ja traz a seta, so com os campos conhecidos
            await b.disconnect()
            b, state = await self.first_state(b_gp)
            self.assertEqual(state['arrows'], [{'sourceCardId': source, 'targetType': 'player', 'targetId': 1, 'creatorSeat': 0}])
            # Quem desenhou tambem recebe de volta ao recarregar
            await a.disconnect()
            a, state = await self.first_state(a_gp)
            self.assertEqual(len(state['arrows']), 1)
            # Tirar a seta apaga do que e guardado
            await a.send_json_to({'action': 'remove_arrow', 'data': {'arrow': state['arrows'][0]}})
            await self.read_until(b, 'arrows_update', lambda m: m['action'] == 'remove_arrow')
            _, state = await self.first_state(b_gp)
            self.assertEqual(state['arrows'], [])
        self.run_async(body)

    def test_passar_o_turno_limpa_as_setas_e_ha_limite(self):
        a_gp, b_gp = self.seats
        source = self.field_card(a_gp)

        async def body():
            a = await self.enter(a_gp)
            for start in (0, 40, 80):
                await a.send_json_to({'action': 'create_arrows', 'data': {'arrows': [
                    {'sourceCardId': source, 'targetType': 'position', 'targetSeat': 1,
                     'targetXPercent': start + index, 'targetYPercent': 10} for index in range(40)]}})
            await a.send_json_to({'action': 'ping', 't': 1})
            await self.read_until(a, 'pong')
            _, state = await self.first_state(b_gp)
            self.assertEqual(len(state['arrows']), consumers.ARROWS_KEPT)
            self.assertEqual(state['arrows'][-1]['targetXPercent'], 119)
            await a.send_json_to({'action': 'next_turn', 'data': {}, 'cid': 'turno0-1'})
            done = await self.read_until(a, 'action_result')
            self.assertTrue(done['result']['success'])
            _, state = await self.first_state(b_gp)
            self.assertEqual(state['arrows'], [])
        self.run_async(body)
        self.game.refresh_from_db()
        self.assertEqual(self.game.table_state.get('arrows'), [])

    def test_apagar_todas_e_apagar_as_de_uma_carta(self):
        a_gp, b_gp = self.seats
        first, second = self.field_card(a_gp), self.field_card(a_gp)

        async def body():
            a = await self.enter(a_gp)
            await a.send_json_to({'action': 'create_arrows', 'data': {'arrows': [
                {'sourceCardId': first, 'targetType': 'player', 'targetId': 1},
                {'sourceCardId': second, 'targetType': 'card', 'targetId': first}]}})
            await a.send_json_to({'action': 'remove_arrows', 'data': {'sourceCardId': first}})
            await a.send_json_to({'action': 'ping', 't': 1})
            await self.read_until(a, 'pong')
            _, state = await self.first_state(b_gp)
            self.assertEqual([arrow['sourceCardId'] for arrow in state['arrows']], [second])
            await a.send_json_to({'action': 'clear_arrows'})
            await a.send_json_to({'action': 'ping', 't': 2})
            await self.read_until(a, 'pong', lambda m: m['t'] == 2)
            _, state = await self.first_state(b_gp)
            self.assertEqual(state['arrows'], [])
        self.run_async(body)


# PENDENCIAS: quem assiste a partida
class SpectatorTests(TransactionTestCase):
    """Quem tem o acesso da mesa e nao esta sentado assiste: nao recebe nada privado e nao joga."""

    cookie = GameSocketTests.cookie
    socket = GameSocketTests.socket
    read_until = GameSocketTests.read_until
    enter = GameSocketTests.enter
    run_async = GameSocketTests.run_async

    def setUp(self):
        GameSocketTests.setUp(self)
        self.watcher = PlayerProfile.objects.create(nickname='Plateia-%s' % uuid.uuid4().hex[:6])
        self.watcher_cookie = self.cookie_for(self.watcher)

    def cookie_for(self, profile):
        session = SessionStore()
        session['table_access'] = True
        session['player_id'] = str(profile.id)
        session.create()
        return session.session_key

    async def watch(self, cookie=None):
        comm = self.socket(cookie or self.watcher_cookie)
        connected, _ = await comm.connect()
        self.assertTrue(connected)
        first = json.loads(await comm.receive_from(timeout=3))
        while first['type'] == 'ping':   # a pergunta do batimento pode chegar antes
            first = json.loads(await comm.receive_from(timeout=3))
        self.assertEqual(first['type'], 'game_state')
        return comm, first

    async def drain(self, comm, mark):
        """Tudo o que chegou ate a resposta do batimento `mark` (o texto cru de cada mensagem)."""
        await comm.send_json_to({'action': 'ping', 't': mark})
        seen = []
        for _ in range(400):
            raw = await comm.receive_from(timeout=3)
            seen.append(raw)
            message = json.loads(raw)
            if message.get('type') == 'pong' and message.get('t') == mark:
                return seen
        raise AssertionError('o batimento %s nao voltou' % mark)

    def names(self, **filters):
        return set(GameObject.objects.filter(game=self.game, **filters).values_list('card__name', flat=True))

    def assert_state_is_public(self, state):
        for zones in state['zones_data'].values():
            self.assertTrue(all(card['hidden'] and not card['name'] and not card['image_small'] and card['card_id'] is None
                                for card in zones['hand']))
            self.assertNotIn('library', zones)
            for card in zones['battlefield']:
                if card['is_face_down']:
                    self.assertEqual((card['name'], card['card_id'], card['oracle_text']), (consumers.FACE_DOWN_NAME, None, ''))

    def test_quem_assiste_nao_recebe_mao_biblioteca_nem_carta_virada_para_baixo(self):
        a_gp, b_gp = self.seats
        hand_a = list(GameObject.objects.filter(game=self.game, owner=a_gp, zone='hand').select_related('card'))
        face_down, played = hand_a[0], hand_a[1]
        hand_b = GameObject.objects.filter(game=self.game, owner=b_gp, zone='hand').first()

        async def body():
            a = await self.enter(a_gp)
            b = await self.enter(b_gp)
            w, first = await self.watch()
            self.assert_state_is_public(first['state'])
            received = [json.dumps(first)]

            steps = [
                (a, 'move_card', {'object_id': str(face_down.id), 'zone': 'battlefield', 'face_down': True}),
                (a, 'move_card', {'object_id': str(played.id), 'zone': 'battlefield'}),
                (a, 'scry', {'count': 3}), (a, 'look_top', {'count': 4}), (a, 'view_library', {}),
                (a, 'draw_card', {}), (a, 'reveal_hand', {}), (a, 'shuffle_library', {}),
                (b, 'scry', {'count': 2}), (b, 'view_library', {}), (b, 'draw_card', {}),
                (b, 'put_top', {'object_id': str(hand_b.id)}),
                (b, 'reveal_hand', {}), (a, 'tap_card', {'object_id': str(face_down.id)}),
                (a, 'add_counter', {'object_id': str(face_down.id), 'counter_type': '+1/+1'}),
                (a, 'copy_object', {'object_id': str(played.id)}), (a, 'next_turn', {}),
            ]
            own = {a: [], b: []}
            for index, (comm, action, data) in enumerate(steps):
                await comm.send_json_to({'action': action, 'data': data, 'cid': 'passo-%03d' % index})
                for _ in range(60):
                    raw = await comm.receive_from(timeout=3)
                    own[comm].append(raw)
                    message = json.loads(raw)
                    if message.get('type') == 'action_result' and message.get('cid') == 'passo-%03d' % index:
                        self.assertTrue(message['result']['success'], (action, message))
                        break
            await asyncio.sleep(0.4)   # o estado sai em lote, um instante depois da ultima jogada
            received += await self.drain(w, 77)
            # Entrou depois de tudo: o estado inicial tambem vem sem nada privado
            late, late_first = await self.watch()
            self.assert_state_is_public(late_first['state'])
            received.append(json.dumps(late_first))
            # E pedir o estado de novo devolve o mesmo estado de quem assiste
            await w.send_json_to({'action': 'get_state'})
            again = await self.read_until(w, 'game_state')
            self.assert_state_is_public(again['state'])
            received.append(json.dumps(again))
            return received, own[a] + await self.drain(a, 78)

        result = {}

        async def wrapped():
            result['watcher'], result['player'] = await body()
        self.run_async(wrapped)

        hidden = self.names(zone__in=('hand', 'library')) | {face_down.card.name}
        self.assertGreater(len(hidden), 10)
        text = '\n'.join(result['watcher'])
        for name in hidden:
            self.assertNotIn(name, text)
        kinds = {json.loads(raw).get('type') for raw in result['watcher']}
        self.assertFalse(kinds & {'private_action', 'hand_revealed', 'action_result'}, kinds)
        self.assertIn('game_state', kinds)
        # O que e publico chega: a carta jogada de frente e o registro
        self.assertIn(played.card.name, text)
        self.assertIn('fez videncia', text)
        # A verificacao enxerga: o dono recebe a propria mao e a carta que virou para baixo
        own_text = '\n'.join(result['player'])
        self.assertIn(face_down.card.name, own_text)
        self.assertIn('private_action', own_text)

    def test_tudo_o_que_quem_assiste_envia_e_recusado(self):
        a_gp, b_gp = self.seats
        card = GameObject.objects.filter(game=self.game, owner=a_gp, zone='hand').first()
        card.zone = 'battlefield'
        card.save()

        def picture():
            self.game.refresh_from_db()
            return (
                list(GameObject.objects.filter(game=self.game).order_by('id').values_list(
                    'id', 'zone', 'zone_position', 'is_tapped', 'is_face_down', 'controller_id', 'counters')),
                list(GamePlayer.objects.filter(game=self.game).order_by('id').values_list(
                    'life', 'poison_counters', 'is_alive', 'counters')),
                (self.game.status, self.game.turn_number, self.game.active_player_seat, self.game.current_phase,
                 json.dumps(self.game.table_state, sort_keys=True)),
                GameAction.objects.filter(game=self.game).count(),
            )
        before = picture()
        target = {'object_id': str(card.id), 'zone': 'graveyard', 'target_seat': 0, 'delta': -5, 'count': 3, 'seat': 1,
                  'counter_type': 'x', 'token_name': 'Intruso', 'phase': 'end', 'sides': 6, 'title': 'monarch',
                  'color': 'red', 'text': 'oi', 'value': 'day', 'commander_id': str(card.id), 'absent': True}

        async def body():
            a = await self.enter(a_gp)
            w, _ = await self.watch()
            await self.read_until(a, 'presence', lambda m: m['watchers'])
            await self.drain(a, 1)
            for index, action in enumerate(sorted(consumers.GAME_ACTIONS)):
                await w.send_json_to({'action': action, 'data': target, 'cid': 'intruso-%03d' % index})
                reply = await self.read_until(w, 'action_result')
                self.assertEqual((reply['action'], reply['cid']), (action, 'intruso-%03d' % index))
                self.assertFalse(reply['result']['success'], action)
                self.assertEqual(reply['result']['code'], 'spectator', action)
                self.assertEqual(set(reply['result']), {'success', 'code', 'error'}, action)
            for message in (
                {'action': 'chat', 'message': 'oi da plateia'},
                {'action': 'send_emote', 'data': {'emote': 'Eita', 'kind': 'eita'}},
                {'action': 'create_arrows', 'data': {'arrows': [{'sourceCardId': str(card.id), 'targetType': 'player', 'targetId': 1}]}},
                {'action': 'remove_arrow', 'data': {'arrow': {'sourceCardId': str(card.id), 'targetType': 'player', 'targetId': 1}}},
                {'action': 'remove_arrows', 'data': {'sourceCardId': str(card.id)}},
                {'action': 'clear_arrows'},
                {'action': 'sync_stacks', 'data': {'stacks': [{'id': 1, 'cards': [str(card.id), str(card.id)]}]}},
                {'action': 'presence', 'data': {'hover': str(card.id), 'emotes_off': True, 'viewing': {'zone': 'graveyard', 'seat': 0}}},
                {'action': 'acao_inventada', 'data': {}},
            ):
                await w.send_json_to(message)
            # O batimento continua valendo para quem assiste
            await w.send_json_to({'action': 'ping', 't': 9})
            self.assertEqual((await self.read_until(w, 'pong'))['t'], 9)
            # Nada disso chegou ao jogador
            seen = [json.loads(raw) for raw in await self.drain(a, 2)]
            self.assertEqual([m['type'] for m in seen], ['pong'], seen)
        self.run_async(body)
        self.assertEqual(picture(), before)
        self.assertNotIn(str(self.game.id), consumers._undo)
        self.assertEqual(consumers._presence[self.key].keys(), {0})

    def test_quem_assiste_aparece_para_os_jogadores_e_some_ao_sair(self):
        a_gp, _ = self.seats
        other = PlayerProfile.objects.create(nickname='Amiga-%s' % uuid.uuid4().hex[:6])
        other_cookie = self.cookie_for(other)

        async def body():
            a = await self.enter(a_gp)
            w, _ = await self.watch()
            seen = await self.read_until(a, 'presence', lambda m: m['watchers'])
            self.assertEqual(seen['watchers'], [self.watcher.nickname])
            self.assertEqual(set(seen['seats']), {'0'})          # quem assiste nao ocupa assento
            # Segunda aba do mesmo perfil nao conta duas vezes; outro perfil conta
            w2, _ = await self.watch()
            w3, _ = await self.watch(other_cookie)
            seen = await self.read_until(a, 'presence', lambda m: len(m['watchers']) == 2)
            self.assertEqual(sorted(seen['watchers']), sorted([self.watcher.nickname, other.nickname]))
            # Quem assiste tambem recebe a lista
            mine = await self.read_until(w, 'presence', lambda m: len(m['watchers']) == 2)
            self.assertTrue(mine['seats']['0']['online'])
            await w.disconnect()
            await w2.disconnect()
            await w3.disconnect()
            gone = await self.read_until(a, 'presence', lambda m: not m['watchers'])
            self.assertTrue(gone['seats']['0']['online'])
        self.run_async(body)

    def test_quem_assiste_e_derrubado_pelo_batimento_como_qualquer_conexao(self):
        a_gp, _ = self.seats
        old = (consumers.HEARTBEAT_SECONDS, consumers.HEARTBEAT_TIMEOUT)
        consumers.HEARTBEAT_SECONDS, consumers.HEARTBEAT_TIMEOUT = 0.05, 0.25

        async def body():
            try:
                a = await self.enter(a_gp)
                w, _ = await self.watch()
                await w.send_json_to({'action': 'ping', 't': 1})   # respondeu uma vez... e sumiu
                await self.read_until(a, 'presence', lambda m: m['watchers'], limit=200)
                gone = await self.read_until(a, 'presence', lambda m: not m['watchers'], limit=400)
                self.assertTrue(gone['seats']['0']['online'])
            finally:
                consumers.HEARTBEAT_SECONDS, consumers.HEARTBEAT_TIMEOUT = old
        self.run_async(body)


# PENDENCIAS: ficha virada para baixo
class TokenFaceDownTests(TransactionTestCase):
    setUp = ActionSafetyTests.setUp
    act = ActionSafetyTests.act
    log_texts = ActionSafetyTests.log_texts

    def state_for(self, seat):
        consumer = consumers.GameConsumer()
        consumer.game_id = str(self.game.id)
        state = consumers.GameConsumer.__dict__['get_game_state'].func(consumer)
        return consumers.state_for_seat(state, seat)

    def test_ficha_vira_para_baixo_e_so_quem_controla_continua_vendo(self):
        created = self.act(self.a, 'create_token', {
            'token_name': 'Espiao Secreto', 'token_type': 'Creature Token', 'token_power': '2', 'token_toughness': '2',
            'token_colors': 'U', 'token_abilities': 'Texto que ninguem deve ler'})
        token_id = created['token_ids'][0]
        self.assertTrue(self.act(self.b, 'face_down', {'object_id': token_id}) is consumers.NOT_YOURS)
        result = self.act(self.a, 'face_down', {'object_id': token_id})
        self.assertEqual((result['success'], result['is_face_down']), (True, True))
        self.act(self.a, 'tap_card', {'object_id': token_id})
        self.act(self.a, 'add_counter', {'object_id': token_id, 'counter_type': '+1/+1'})

        mine = next(c for c in self.state_for(0)['zones_data'][0]['battlefield'] if c['id'] == token_id)
        self.assertEqual((mine['name'], mine['is_token'], mine['is_face_down']), ('Espiao Secreto', True, True))
        for seat in (1, None):   # o outro jogador e quem assiste
            text = json.dumps(self.state_for(seat)['zones_data'])   # o registro diz que a ficha foi criada, e so
            self.assertNotIn('Espiao Secreto', text)
            self.assertNotIn('ninguem deve ler', json.dumps(self.state_for(seat)))
            theirs = next(c for c in self.state_for(seat)['zones_data'][0]['battlefield'] if c['id'] == token_id)
            self.assertEqual((theirs['name'], theirs['is_token'], theirs['token_colors'], theirs['power']),
                             (consumers.FACE_DOWN_NAME, False, '', None))
            self.assertEqual(theirs['image_small'], consumers.CARD_BACK)
        # O outro jogador nao copia o que nao ve
        self.assertFalse(self.act(self.b, 'copy_object', {'object_id': token_id})['success'])
        # Virar para cima mostra de novo e o registro diz qual era
        result = self.act(self.a, 'face_down', {'object_id': token_id})
        self.assertFalse(result['is_face_down'])
        self.assertIn('Espiao Secreto', json.dumps(self.state_for(1)['zones_data']))
        self.assertTrue(any('mostrou a face de Espiao Secreto' in text for text in self.log_texts()))


# PENDENCIAS: fichas oficiais com arte
class TokenArtTests(TransactionTestCase):
    setUp = ActionSafetyTests.setUp
    act = ActionSafetyTests.act
    state_for = TokenFaceDownTests.state_for

    GOOD = 'https://cards.scryfall.io/normal/front/6/1/6139a45d-ebc7-4bca-8c13-73c85ea5fe0d.jpg?1783904325'
    SMALL = 'https://cards.scryfall.io/small/front/6/1/6139a45d-ebc7-4bca-8c13-73c85ea5fe0d.jpg?1783904325'

    def field(self, seat=0, viewer=0):
        return self.state_for(viewer)['zones_data'][seat]['battlefield']

    def test_so_imagem_do_scryfall_entra(self):
        for bad in ('http://cards.scryfall.io/normal/front/a/b/x.jpg', 'https://evil.example/normal/x.jpg',
                    'https://cards.scryfall.io.evil.example/x.jpg', 'https://evilscryfall.io/x.jpg',
                    'https://cards.scryfall.io@evil.example/x.jpg', 'https://cards.scryfall.io/x.jpg" onerror="alert(1)',
                    'https://cards.scryfall.io/x.svg', 'https://cards.scryfall.io/a/../b.jpg', 'javascript:alert(1)',
                    'data:image/png;base64,AAAA', '//cards.scryfall.io/x.jpg', 'https://cards.scryfall.io/x.jpg?a=<b>',
                    'https://user:pw@cards.scryfall.io/x.jpg', 'https://cards.scryfall.io:8443/x.jpg', {'a': 1}, 5, None,
                    'https://cards.scryfall.io/' + 'a' * 400 + '.jpg'):
            self.assertEqual(consumers.clean_token_image(bad), '', bad)
        for good in (self.GOOD, self.SMALL, 'https://cards.scryfall.io/png/front/a/b/c.png', 'https://c1.scryfall.com/file/x.jpg?1'):
            self.assertEqual(consumers.clean_token_image(good), good)

    def test_ficha_oficial_leva_a_arte_e_a_copia_tambem(self):
        made = self.act(self.a, 'create_token', {
            'token_name': 'Goblin', 'token_type': 'Token Creature — Goblin', 'token_power': '1', 'token_toughness': '1',
            'token_colors': 'R', 'token_abilities': 'Haste', 'count': 2, 'token_image': self.GOOD, 'token_image_small': self.SMALL})
        self.assertTrue(made['success'])
        for viewer in (0, 1, None):
            cards = self.field(viewer=viewer)
            self.assertEqual(len(cards), 2)
            for card in cards:
                self.assertEqual((card['image_normal'], card['image_small']), (self.GOOD, self.SMALL))
                self.assertEqual((card['is_token'], card['is_copy'], card['is_art_token'], card['card_id']), (True, True, True, None))
                self.assertEqual((card['name'], card['power'], card['oracle_text']), ('Goblin', '1', 'Haste'))
        # O outro jogador copia a ficha: a copia tem a mesma arte
        self.assertTrue(self.act(self.b, 'copy_object', {'object_id': made['token_ids'][0]})['success'])
        copy = self.field(seat=1)[0]
        self.assertEqual((copy['image_normal'], copy['is_art_token'], copy['name']), (self.GOOD, True, 'Goblin'))
        # A ficha sai do campo e deixa de existir: a arte guardada sai junto
        for token_id in made['token_ids']:
            self.act(self.a, 'move_card', {'object_id': token_id, 'zone': 'graveyard'})
        self.state_for(0)
        self.game.refresh_from_db()
        self.assertEqual(len(self.game.table_state['token_art']), 1)

    def test_imagem_de_fora_e_ignorada_e_a_ficha_sai_sem_arte(self):
        made = self.act(self.a, 'create_token', {
            'token_name': 'Goblin', 'token_image': 'https://evil.example/x.jpg', 'token_image_small': '"><script>x</script>'})
        self.assertTrue(made['success'])
        card = self.field()[0]
        self.assertEqual((card['image_normal'], card['image_small'], card['is_token']), ('', '', True))
        self.assertNotIn('is_copy', card)
        self.game.refresh_from_db()
        self.assertNotIn('evil', json.dumps(self.game.table_state))
        # Imagem boa com a pequena ruim: a pequena cai para a normal
        self.act(self.a, 'create_token', {'token_name': 'Elf', 'token_image': self.GOOD, 'token_image_small': 'https://evil.example/s.jpg'})
        elf = next(c for c in self.field() if c['name'] == 'Elf')
        self.assertEqual((elf['image_normal'], elf['image_small']), (self.GOOD, self.GOOD))

    def test_desfazer_a_criacao_tira_a_ficha_e_a_arte(self):
        self.act(self.a, 'create_token', {'token_name': 'Goblin', 'token_image': self.GOOD})
        self.assertTrue(self.act(self.a, 'undo')['success'])
        self.assertEqual(self.field(), [])
        self.game.refresh_from_db()
        self.assertFalse(self.game.table_state.get('token_art'))


class CardArtTests(TransactionTestCase):
    """Imagem que nao carregou: a mesa oferece outra impressao da mesma carta e o texto dela."""

    cookie = GameSocketTests.cookie
    socket = GameSocketTests.socket
    read_until = GameSocketTests.read_until
    enter = GameSocketTests.enter
    run_async = GameSocketTests.run_async
    cookie_for = SpectatorTests.cookie_for
    watch = SpectatorTests.watch

    def setUp(self):
        import datetime
        GameSocketTests.setUp(self)
        self.oracle = uuid.uuid4()

        def printing(set_code, released, variant=False, **more):
            sid = uuid.uuid4()
            card = Card.objects.create(
                scryfall_id=sid, name='Avo Teste', type_line='Legendary Creature — Human Peasant', set_code=set_code,
                set_name='Teste', rarity='common', oracle_id=self.oracle, released_at=released, is_variant=variant,
                mana_cost='{1}{U}', oracle_text='Vigilance\nWhenever <b>this</b> attacks, draw a card.', power='1', toughness='2',
                **{'image_' + size: self.url(sid, size) for size in ('small', 'normal', 'large')}, **more)
            return card
        self.broken = printing('pw25', datetime.date(2025, 11, 1), variant=True)
        self.old = printing('aaa', datetime.date(2020, 1, 1))
        self.new = printing('bbb', datetime.date(2025, 11, 21))
        self.other_card = make_card('Outra Carta')

    @staticmethod
    def url(sid, size='small', side='front'):
        return 'https://cards.scryfall.io/%s/%s/%s/%s/%s.jpg?1783904325' % (size, side, str(sid)[0], str(sid)[1], sid)

    def test_outra_impressao_da_mesma_carta_e_o_texto(self):
        reply = consumers.card_art_options(self.url(self.broken.scryfall_id, 'normal'))
        self.assertEqual(reply['url'], self.url(self.broken.scryfall_id, 'normal'))
        # A impressao comum mais nova vem primeiro; a propria imagem que falhou nao volta
        self.assertEqual([o['normal'] for o in reply['options']],
                         [self.url(self.new.scryfall_id, 'normal'), self.url(self.old.scryfall_id, 'normal')])
        self.assertEqual(reply['options'][0]['small'], self.url(self.new.scryfall_id, 'small'))
        self.assertEqual(reply['card'], {
            'name': 'Avo Teste', 'mana_cost': '{1}{U}', 'type_line': 'Legendary Creature — Human Peasant',
            'oracle_text': 'Vigilance\nWhenever <b>this</b> attacks, draw a card.', 'power': '1', 'toughness': '2', 'loyalty': ''})
        # Variante por ultimo, e no maximo CARD_ART_SHOWN
        self.assertEqual(consumers.card_art_options(self.url(self.new.scryfall_id))['options'][-1]['small'],
                         self.url(self.broken.scryfall_id))
        for _ in range(consumers.CARD_ART_SHOWN + 3):
            sid = uuid.uuid4()
            Card.objects.create(scryfall_id=sid, name='Avo Teste', type_line='Creature', set_code='ccc', set_name='T',
                                rarity='common', oracle_id=self.oracle, image_small=self.url(sid))
        self.assertEqual(len(consumers.card_art_options(self.url(self.broken.scryfall_id))['options']), consumers.CARD_ART_SHOWN)

    def test_verso_da_carta_dupla_e_carta_sem_outra_impressao(self):
        sid, sid2 = uuid.uuid4(), uuid.uuid4()
        oracle = uuid.uuid4()
        for one, code in ((sid, 'aaa'), (sid2, 'bbb')):
            Card.objects.create(
                scryfall_id=one, name='Frente // Verso', type_line='Creature', set_code=code, set_name='T', rarity='common',
                oracle_id=oracle, oracle_text='Texto da frente', image_small=self.url(one), image_normal=self.url(one, 'normal'),
                back_face_name='Verso', back_face_type_line='Creature — Werewolf', back_face_oracle_text='Texto do verso',
                back_face_power='5', back_face_toughness='5',
                back_face_image_small=self.url(one, 'small', 'back'), back_face_image_normal=self.url(one, 'normal', 'back'))
        reply = consumers.card_art_options(self.url(sid, 'small', 'back'))
        self.assertEqual((reply['card']['name'], reply['card']['oracle_text'], reply['card']['power']), ('Verso', 'Texto do verso', '5'))
        self.assertEqual(reply['options'], [{'small': self.url(sid2, 'small', 'back'), 'normal': self.url(sid2, 'normal', 'back'),
                                            'large': self.url(sid2, 'normal', 'back')}])
        alone = consumers.card_art_options(self.url(self.other_card.scryfall_id))
        self.assertEqual((alone['card']['name'], alone['options']), ('Outra Carta', []))

    def test_endereco_que_nao_e_de_carta_do_banco_volta_vazio(self):
        for bad in (None, 5, {'a': 1}, '', 'x' * 5000, 'https://cards.scryfall.io/small/front/a/b/nada.jpg',
                    self.url(uuid.uuid4()), "https://cards.scryfall.io/small/front/a/b/' OR 1=1 --.jpg",
                    'https://evil.example/?q=' + str(self.broken.scryfall_id), str(self.broken.scryfall_id)):
            reply = consumers.card_art_options(bad)
            self.assertEqual((reply['card'], reply['options']), (None, []), bad)
            self.assertLessEqual(len(reply['url']), 400)

    def test_jogador_e_espectador_recebem_a_resposta_e_ha_teto_por_conexao(self):
        a_gp, _ = self.seats
        watcher = PlayerProfile.objects.create(nickname='Plateia-%s' % uuid.uuid4().hex[:6])
        watcher_cookie = self.cookie_for(watcher)
        asked = self.url(self.broken.scryfall_id)

        async def body():
            a = await self.enter(a_gp)
            w, _ = await self.watch(watcher_cookie)
            for comm in (a, w):
                await comm.send_json_to({'action': 'card_art', 'url': asked})
                reply = await self.read_until(comm, 'card_art')
                self.assertEqual((reply['url'], reply['card']['name'], len(reply['options'])), (asked, 'Avo Teste', 2))
            # Rajada: responde ate o teto e ignora o resto, sem derrubar a conexao
            for _ in range(consumers.CARD_ART_PER_MINUTE + 25):
                await w.send_json_to({'action': 'card_art', 'url': asked})
            await w.send_json_to({'action': 'ping', 't': 77})
            answers = 0
            while True:
                message = json.loads(await w.receive_from(timeout=5))
                if message['type'] == 'card_art':
                    answers += 1
                elif message['type'] == 'pong' and message.get('t') == 77:
                    break
            self.assertEqual(answers, consumers.CARD_ART_PER_MINUTE - 1)
            # O jogador nao recebeu nada do que a plateia pediu
            await a.send_json_to({'action': 'ping', 't': 78})
            while True:
                message = json.loads(await a.receive_from(timeout=5))
                self.assertNotEqual(message['type'], 'card_art')
                if message['type'] == 'pong' and message.get('t') == 78:
                    break
        self.run_async(body)


class QuietBadgeTests(TransactionTestCase):
    """O aviso "silenciou as reacoes" chega na hora, para quem ja esta e para quem entra depois."""

    setUp = GameSocketTests.setUp
    cookie = GameSocketTests.cookie
    socket = GameSocketTests.socket
    read_until = GameSocketTests.read_until
    enter = GameSocketTests.enter
    run_async = GameSocketTests.run_async
    cookie_for = SpectatorTests.cookie_for
    watch = SpectatorTests.watch

    async def say(self, comm, **prefs):
        await comm.send_json_to({'action': 'presence', 'data': prefs})

    async def seen(self, comm, emotes_off, voice_off=None, seat='0'):
        """A proxima presenca em que o assento aparece com esse estado."""
        def right(message):
            info = message['seats'].get(seat) or {}
            return info.get('emotes_off') is emotes_off and (voice_off is None or info.get('voice_off') is voice_off)
        return await self.read_until(comm, 'presence', right)

    def test_silenciar_e_voltar_aparecem_na_hora_e_para_quem_entra_depois(self):
        a_gp, b_gp = self.seats
        watcher = PlayerProfile.objects.create(nickname='Plateia-%s' % uuid.uuid4().hex[:6])
        watcher_cookie = self.cookie_for(watcher)

        async def body():
            a = await self.enter(a_gp)
            b = await self.enter(b_gp)
            await self.say(a, emotes_off=False, voice_off=False)   # o que a pagina manda ao conectar
            await self.say(a, emotes_off=True, voice_off=False)    # marcou "silenciar reacoes"
            await self.seen(b, True)
            await self.seen(a, True)
            # Quem entra depois (outra aba do outro jogador e alguem assistindo) ja recebe o aviso
            late = await self.enter(b_gp)
            await self.seen(late, True)
            w, _ = await self.watch(watcher_cookie)
            await self.seen(w, True)
            # Desmarcou: some na hora para todos
            await self.say(a, emotes_off=False, voice_off=False)
            for comm in (b, late, w):
                await self.seen(comm, False, False)
            # So a voz desligada tambem chega
            await self.say(a, voice_off=True)
            await self.seen(b, False, True)
        self.run_async(body)

    def test_duas_abas_do_mesmo_jogador_nao_apagam_o_aviso_uma_da_outra(self):
        a_gp, b_gp = self.seats

        async def body():
            b = await self.enter(b_gp)
            a1 = await self.enter(a_gp)
            await self.say(a1, emotes_off=True, voice_off=False)
            await self.seen(b, True)
            # Outra aba do mesmo jogador entra e ainda nao disse nada: o aviso continua
            a2 = await self.enter(a_gp)
            joined = await self.read_until(b, 'presence', lambda m: m['seats']['0']['n'] == 2)
            self.assertTrue(joined['seats']['0']['emotes_off'])
            # Essa aba mostra as reacoes: o jogador ve, entao o aviso sai...
            await self.say(a2, emotes_off=False, voice_off=True)
            await self.seen(b, False, True)
            # ...a primeira repete o que ja tinha dito (reconexao): nada muda
            await self.say(a1, emotes_off=True, voice_off=False)
            await self.say(b, hover=None)
            self.assertEqual(consumers.seat_quiet(self.game.id, 0), (False, True))
            # A segunda tambem silencia: agora ninguem ve
            await self.say(a2, emotes_off=True)
            await self.seen(b, True)
            # A segunda volta a mostrar e depois fecha: sobra so a aba silenciada, o aviso volta
            await self.say(a2, emotes_off=False)
            await self.seen(b, False)
            await a2.disconnect()
            gone = await self.read_until(b, 'presence', lambda m: m['seats']['0']['n'] == 1)
            self.assertTrue(gone['seats']['0']['emotes_off'])
            # O outro assento nunca foi tocado
            self.assertFalse(gone['seats']['1']['emotes_off'])
        self.run_async(body)

    def test_valores_estranhos_nao_quebram_e_quem_assiste_nao_silencia_ninguem(self):
        a_gp, b_gp = self.seats
        watcher = PlayerProfile.objects.create(nickname='Plateia-%s' % uuid.uuid4().hex[:6])
        watcher_cookie = self.cookie_for(watcher)

        async def body():
            a = await self.enter(a_gp)
            b = await self.enter(b_gp)
            w, _ = await self.watch(watcher_cookie)
            for odd in ({'emotes_off': 'sim'}, {'emotes_off': None}, {'emotes_off': [1], 'voice_off': {'a': 1}},
                        {'voice_off': 0}, {'emotes_off': 0}):
                await self.say(a, **odd)
            await self.say(w, emotes_off=True, voice_off=True)
            await a.send_json_to({'action': 'ping', 't': 5})
            await self.read_until(a, 'pong')
            await w.send_json_to({'action': 'ping', 't': 6})
            await self.read_until(w, 'pong')
            self.assertEqual(consumers.seat_quiet(self.game.id, 0), (False, False))
            self.assertIsNone(consumers.seat_quiet(self.game.id, 1))
            snapshot = consumers.presence_snapshot(self.game.id)
            self.assertEqual({seat: (info['emotes_off'], info['voice_off']) for seat, info in snapshot.items()},
                             {'0': (False, False), '1': (False, False)})
        self.run_async(body)


# ---------------------------------------------------------------- CONFORTO
# CONFORTO: testes do pacote "conforto de jogo" (vida digitada, marcadores com nome,
# compra automatica, mulligan London, respondo / sem resposta, atacantes e turno alheio).
class ConfortoTests(TransactionTestCase):
    def setUp(self):
        for store in (consumers._presence, consumers._game_conns, consumers._recent_cids, consumers._undo,
                      consumers._responses):
            store.clear()
        self.game, self.seats = make_game(players=3, hand=7, library=20)
        self.a, self.b, self.c = self.seats

    def act(self, gp, action, data=None, cid=None, consumer=None):
        consumer = consumer or self.consumer(gp)
        run = consumers.GameConsumer.__dict__['execute_game_action'].func
        return run(consumer, action, {} if data is None else data, cid)

    def consumer(self, gp):
        consumer = consumers.GameConsumer()
        consumer.game_id = str(gp.game_id)
        consumer.player_id = str(gp.player_id)
        consumer.seat = gp.seat_position
        return consumer

    def state(self, gp=None):
        gp = gp or self.a
        return consumers.GameConsumer.__dict__['get_game_state'].func(self.consumer(gp))

    def table(self, game=None):
        return Game.objects.get(id=(game or self.game).id).table_state

    def zone(self, gp, zone):
        return list(GameObject.objects.filter(game=gp.game, owner=gp, zone=zone).order_by('zone_position'))

    def log_texts(self, game=None):
        return list(GameAction.objects.filter(game=game or self.game).values_list('display_text', flat=True))

    def to_field(self, gp, count=1):
        cards = self.zone(gp, 'hand')[:count]
        for card in cards:
            self.assertTrue(self.act(gp, 'move_card', {'object_id': str(card.id), 'zone': 'battlefield'})['success'])
        return cards

    # ----- vida
    def test_vida_digitada_vale_como_uma_mudanca_so(self):
        before = GameAction.objects.filter(game=self.game, action_type='life_change').count()
        result = self.act(self.a, 'change_life', {'target_seat': 1, 'value': 33})
        self.assertEqual((result['success'], result['new_life']), (True, 33))
        self.assertEqual(GameAction.objects.filter(game=self.game, action_type='life_change').count(), before + 1)
        self.assertIn(f"{self.b.player.nickname}: 40 -> 33", self.log_texts())
        # Diferenca (o -7 digitado) continua valendo, e valor estranho nao mexe em nada
        self.assertEqual(self.act(self.a, 'change_life', {'target_seat': 1, 'delta': -7})['new_life'], 26)
        self.assertEqual(self.act(self.a, 'change_life', {'target_seat': 1, 'value': {'x': 1}})['new_life'], 26)
        self.assertEqual(self.act(self.a, 'change_life', {'target_seat': 1, 'value': 10 ** 12})['new_life'], 9999)

    # ----- marcadores com nome
    def test_marcador_com_nome_e_do_proprio_jogador_e_todos_veem(self):
        for _ in range(3):
            self.assertTrue(self.act(self.a, 'named_counter', {'kind': 'rad', 'delta': 1})['success'])
        self.assertEqual(self.act(self.a, 'named_counter', {'kind': 'rad', 'delta': -1})['value'], 2)
        self.assertEqual(self.act(self.a, 'named_counter', {'kind': 'energy', 'delta': -5})['value'], 0)   # nao fica negativo
        # Nao existe "marcar no outro": o pedido vale sempre para quem pediu, venha o que vier
        self.act(self.b, 'named_counter', {'kind': 'storm', 'delta': 4, 'target_seat': 0, 'seat': 0})
        for viewer in (self.a, self.b, self.c):
            named = self.state(viewer)['named_counters']
            self.assertEqual((named['0']['rad'], named['0']['energy'], named['0']['storm']), (2, 0, 0))
            self.assertEqual(named['1']['storm'], 4)
            self.assertEqual(named['2'], {'energy': 0, 'experience': 0, 'rad': 0, 'storm': 0, 'tickets': 0, 'other': 0, 'other_name': ''})
        self.assertIn(f"{self.a.player.nickname}: radiação 2 -> 3", self.log_texts())
        self.assertFalse(self.act(self.a, 'named_counter', {'kind': 'veneno', 'delta': 1})['success'])

    def test_marcador_livre_tem_nome_sem_html(self):
        result = self.act(self.a, 'named_counter', {'kind': 'other', 'delta': 2, 'name': '<b>Sorte</b> de principiante e mais'})
        self.assertEqual(result['value'], 2)
        mine = self.state()['named_counters']['0']
        self.assertEqual(mine['other'], 2)
        self.assertNotRegex(mine['other_name'], r'[<>]')
        self.assertLessEqual(len(mine['other_name']), consumers.NAMED_OTHER_MAX)
        self.assertNotRegex(json.dumps(self.table()), r'[<>]')
        self.assertNotRegex(''.join(self.log_texts()), r'<|/b>')   # a seta "0 -> 2" do registro tem ">"
        # Somar sem mandar nome nao apaga o nome
        self.act(self.a, 'named_counter', {'kind': 'other', 'delta': 1})
        self.assertEqual(self.state()['named_counters']['0']['other_name'], mine['other_name'])

    def test_marcador_com_nome_volta_com_o_desfazer(self):
        self.act(self.a, 'named_counter', {'kind': 'tickets', 'delta': 1})
        self.assertTrue(self.act(self.a, 'undo')['success'])
        self.assertEqual(self.state()['named_counters']['0']['tickets'], 0)

    # ----- desvirar e comprar automaticos
    def test_compra_automatica_e_desligada_por_padrao(self):
        self.assertFalse(self.state()['prefs']['1']['auto_draw'])
        hand = len(self.zone(self.b, 'hand'))
        self.assertTrue(self.act(self.a, 'next_turn')['success'])
        self.assertEqual(len(self.zone(self.b, 'hand')), hand)

    def test_compra_automatica_desvira_e_compra_uma_so_vez(self):
        card = self.to_field(self.b)[0]
        self.act(self.b, 'tap_card', {'object_id': str(card.id)})
        self.assertTrue(self.act(self.b, 'set_pref', {'pref': 'auto_draw', 'value': True})['success'])
        self.assertTrue(self.state(self.c)['prefs']['1']['auto_draw'])
        hand, top = len(self.zone(self.b, 'hand')), self.zone(self.b, 'library')[0]
        first = self.act(self.a, 'next_turn', cid='turno-0001')
        # A mesma jogada reenviada (queda de conexao, segunda aba) nao passa nem compra de novo
        again = self.act(self.a, 'next_turn', cid='turno-0001')
        self.assertTrue(first['success'])
        self.assertTrue(again['duplicate'])
        self.game.refresh_from_db()
        self.assertEqual((self.game.turn_number, self.game.active_player_seat), (2, 1))
        self.assertEqual(len(self.zone(self.b, 'hand')), hand + 1)
        top.refresh_from_db()
        card.refresh_from_db()
        self.assertEqual((top.zone, card.is_tapped), ('hand', False))
        texts = self.log_texts()
        self.assertIn(f"{self.b.player.nickname} comprou a carta do turno (automático)", texts)
        self.assertFalse(any(top.card.name in text for text in texts))
        # Quem nao ligou nao compra
        hand_c = len(self.zone(self.c, 'hand'))
        self.act(self.b, 'next_turn')
        self.assertEqual(len(self.zone(self.c, 'hand')), hand_c)

    def test_preferencia_e_de_cada_um_e_sobrevive_ao_desfazer(self):
        self.act(self.a, 'change_life', {'target_seat': 0, 'delta': -1})
        self.act(self.b, 'set_pref', {'pref': 'auto_draw', 'value': True, 'seat': 0})
        self.assertTrue(self.act(self.a, 'undo')['success'])
        prefs = self.state()['prefs']
        self.assertEqual((prefs['0']['auto_draw'], prefs['1']['auto_draw']), (False, True))
        self.assertFalse(self.act(self.a, 'set_pref', {'pref': 'ver_a_mao_dos_outros', 'value': True})['success'])
        # So o valor "verdadeiro" de verdade liga
        self.act(self.b, 'set_pref', {'pref': 'auto_draw', 'value': 'sim'})
        self.assertFalse(self.state()['prefs']['1']['auto_draw'])

    def test_passar_e_desfazer_devolve_a_carta_comprada(self):
        self.act(self.b, 'set_pref', {'pref': 'auto_draw', 'value': True})
        hand = len(self.zone(self.b, 'hand'))
        self.act(self.a, 'next_turn')
        self.assertEqual(len(self.zone(self.b, 'hand')), hand + 1)
        self.assertTrue(self.act(self.a, 'undo')['success'])
        self.assertEqual(len(self.zone(self.b, 'hand')), hand)

    def test_biblioteca_vazia_nao_elimina_na_compra_automatica(self):
        self.act(self.b, 'set_pref', {'pref': 'auto_draw', 'value': True})
        GameObject.objects.filter(game=self.game, owner=self.b, zone='library').update(zone='exile')
        self.assertTrue(self.act(self.a, 'next_turn')['success'])
        self.b.refresh_from_db()
        self.assertTrue(self.b.is_alive)

    # ----- mulligan London
    def test_mulligan_e_uma_jogada_so_e_o_primeiro_e_gratis_com_tres_jogadores(self):
        names = {obj.card.name for obj in self.zone(self.a, 'hand')}
        actions = GameAction.objects.filter(game=self.game).count()
        result = self.act(self.a, 'mulligan')
        self.assertEqual((result['success'], result['count'], result['owed'], result['drawn']), (True, 1, 0, 7))
        self.assertEqual((len(self.zone(self.a, 'hand')), len(self.zone(self.a, 'library'))), (7, 20))
        self.assertEqual(GameAction.objects.filter(game=self.game).count(), actions + 1)
        self.assertEqual(self.state()['mulligans']['0'], {'count': 1, 'owed': 0})
        self.assertEqual(self.state()['mulligan_free'], 1)
        # Gratis: nao ha o que devolver
        self.assertFalse(self.act(self.a, 'mulligan_keep', {'object_ids': []})['success'])
        # O segundo custa uma carta, o terceiro duas (a contagem esta no banco: sobrevive a F5)
        self.assertEqual(self.act(self.a, 'mulligan')['owed'], 1)
        self.assertEqual(self.act(self.a, 'mulligan')['owed'], 2)
        self.assertEqual(self.table()['mull']['0'], {'count': 3, 'kept': False})
        self.assertEqual(self.state(self.b)['mulligans']['0'], {'count': 3, 'owed': 2})
        names |= {obj.card.name for obj in self.zone(self.a, 'hand')}
        for text in self.log_texts():
            for name in names:
                self.assertNotIn(name, text)
        # As posicoes da biblioteca continuam sem repetir
        positions = [obj.zone_position for obj in self.zone(self.a, 'library')]
        self.assertEqual(len(positions), len(set(positions)))

    def test_mulligan_devolve_ao_fundo_na_ordem_e_so_a_quantidade_certa(self):
        self.act(self.a, 'mulligan')
        self.act(self.a, 'mulligan')
        self.act(self.a, 'mulligan')
        hand = self.zone(self.a, 'hand')
        library_before = [obj.id for obj in self.zone(self.a, 'library')]
        chosen = [str(hand[4].id), str(hand[1].id)]
        foreign = str(self.zone(self.b, 'hand')[0].id)
        for wrong in ([], chosen[:1], chosen + [str(hand[0].id)], [chosen[0], chosen[0]], [chosen[0], foreign],
                      [chosen[0], str(library_before[0])], 'abc', [{'id': 1}, None]):
            self.assertFalse(self.act(self.a, 'mulligan_keep', {'object_ids': wrong})['success'], wrong)
        self.assertEqual(len(self.zone(self.a, 'hand')), 7)
        self.assertTrue(self.act(self.a, 'mulligan_keep', {'object_ids': chosen})['success'])
        self.assertEqual(len(self.zone(self.a, 'hand')), 5)
        library = [str(obj.id) for obj in self.zone(self.a, 'library')]
        self.assertEqual(library[:-2], [str(pk) for pk in library_before])   # o topo nao mudou
        self.assertEqual(library[-2:], chosen)                               # fundo, na ordem escolhida
        self.assertEqual(self.state()['mulligans']['0'], {'count': 3, 'owed': 0})
        self.assertFalse(self.act(self.a, 'mulligan_keep', {'object_ids': chosen})['success'])
        texts = self.log_texts()
        self.assertTrue(any('devolveu 2 cartas ao fundo' in text for text in texts), texts)
        for text in texts:
            for obj in hand:
                self.assertNotIn(obj.card.name, text)
        # A mao do vizinho nao foi tocada
        self.assertEqual(len(self.zone(self.b, 'hand')), 7)

    def test_mulligan_em_dois_jogadores_custa_desde_o_primeiro(self):
        game, (a, _b) = make_game(players=2, hand=7, library=10)
        self.assertEqual(self.act(a, 'mulligan')['owed'], 1)
        state = self.state(a)
        self.assertEqual((state['mulligan_free'], state['mulligans']['0']), (0, {'count': 1, 'owed': 1}))
        bottom = str(self.zone(a, 'hand')[0].id)
        self.assertTrue(self.act(a, 'mulligan_keep', {'object_ids': [bottom]})['success'])
        self.assertEqual(str(self.zone(a, 'library')[-1].id), bottom)

    def test_mulligan_nao_volta_com_o_desfazer_de_outra_jogada(self):
        self.act(self.b, 'change_life', {'target_seat': 1, 'delta': -1})
        self.act(self.a, 'mulligan')
        self.assertFalse(self.act(self.b, 'undo')['success'])
        self.assertEqual(self.state()['mulligans']['0']['count'], 1)

    # ----- respondo / sem resposta
    def test_respostas_valem_so_para_a_fase_atual(self):
        first = self.act(self.b, 'respond', {'kind': 'respond'})
        self.assertEqual(first['conforto_notice'], {'kind': 'respond', 'seat': 1, 'nickname': self.b.player.nickname})
        self.assertNotIn('conforto_notice', self.act(self.c, 'respond', {'kind': 'pass'}))
        self.assertEqual(self.state()['responses'], {'1': 'respond', '2': 'pass'})
        self.assertIn(f"{self.b.player.nickname}: respondo!", self.log_texts())
        # Trocar de ideia e tirar a marca
        self.act(self.b, 'respond', {'kind': 'pass'})
        self.act(self.c, 'respond', {'kind': ''})
        self.assertEqual(self.state()['responses'], {'1': 'pass'})
        # Mudou a fase: some
        self.assertTrue(self.act(self.a, 'next_phase')['success'])
        self.assertEqual(self.state()['responses'], {})
        self.act(self.c, 'respond', {'kind': 'pass'})
        self.assertEqual(self.state()['responses'], {'2': 'pass'})
        # Mudou o turno: some
        self.act(self.a, 'next_turn')
        self.assertEqual(self.state()['responses'], {})
        # Nao e jogada: nada disso trava a mesa nem vai para o banco
        self.assertNotIn('responses', self.table())

    def test_respondo_nao_vira_metralhadora_e_recusa_o_que_nao_conhece(self):
        consumer = self.consumer(self.b)
        self.assertIn('conforto_notice', self.act(self.b, 'respond', {'kind': 'respond'}, consumer=consumer))
        self.act(self.b, 'respond', {'kind': ''}, consumer=consumer)
        self.assertNotIn('conforto_notice', self.act(self.b, 'respond', {'kind': 'respond'}, consumer=consumer))
        self.assertFalse(self.act(self.b, 'respond', {'kind': 'grito'})['success'])
        self.assertFalse(self.act(self.b, 'respond', {'kind': {'x': 1}})['success'])
        self.act(self.c, 'concede')
        self.assertFalse(self.act(self.c, 'respond', {'kind': 'respond'})['success'])

    # ----- atacantes
    def test_atacantes_ficam_marcados_e_a_marca_sai_com_o_combate(self):
        cards = self.to_field(self.a, 2)
        ids = [str(card.id) for card in cards]
        result = self.act(self.a, 'declare_attack', {'object_ids': ids, 'target_seat': 2})
        self.assertEqual((result['success'], result['attacking']), (True, 2))
        self.game.refresh_from_db()
        self.assertEqual(self.game.current_phase, 'combat_attackers')
        for viewer in (self.a, self.b, self.c):
            self.assertEqual(self.state(viewer)['attacks'], {ids[0]: 2, ids[1]: 2})
        self.assertTrue(any(text.startswith(f"{self.a.player.nickname} atacou {self.c.player.nickname} com ")
                            for text in self.log_texts()))
        # Trocar o alvo de uma, tirar a outra do ataque
        self.act(self.a, 'declare_attack', {'object_ids': ids[:1], 'target_seat': 1})
        self.act(self.a, 'declare_attack', {'object_ids': ids[1:], 'target_seat': None})
        self.assertEqual(self.state()['attacks'], {ids[0]: 1})
        # Atravessa o combate e some quando ele acaba
        for phase in ('combat_blockers', 'combat_damage', 'combat_end'):
            self.act(self.a, 'go_to_phase', {'phase': phase})
            self.assertEqual(self.state()['attacks'], {ids[0]: 1}, phase)
        self.act(self.a, 'go_to_phase', {'phase': 'main2'})
        self.assertEqual(self.state()['attacks'], {})

    def test_marca_de_ataque_sai_ao_passar_o_turno_e_quando_a_carta_sai_do_campo(self):
        cards = self.to_field(self.a, 2)
        ids = [str(card.id) for card in cards]
        self.act(self.a, 'declare_attack', {'object_ids': ids, 'target_seat': 1})
        self.act(self.a, 'move_card', {'object_id': ids[0], 'zone': 'graveyard'})
        self.assertEqual(self.state()['attacks'], {ids[1]: 1})
        self.act(self.a, 'next_turn')
        self.assertEqual(self.state()['attacks'], {})
        # No turno seguinte o combate comeca limpo, mesmo voltando a fase de atacantes
        self.act(self.b, 'go_to_phase', {'phase': 'combat_attackers'})
        self.assertEqual(self.state()['attacks'], {})

    def test_so_se_ataca_com_o_que_e_seu_e_um_oponente_vivo(self):
        mine = str(self.to_field(self.a)[0].id)
        theirs = str(self.to_field(self.b)[0].id)
        in_hand = str(self.zone(self.a, 'hand')[0].id)
        self.act(self.c, 'concede')
        for data in ({'object_ids': [theirs], 'target_seat': 2}, {'object_ids': [mine, theirs], 'target_seat': 1},
                     {'object_ids': [in_hand], 'target_seat': 1}, {'object_ids': [mine], 'target_seat': 0},
                     {'object_ids': [mine], 'target_seat': 9}, {'object_ids': [mine], 'target_seat': 2},
                     {'object_ids': [], 'target_seat': 1}, {'object_ids': 'x', 'target_seat': 1}):
            self.assertFalse(self.act(self.a, 'declare_attack', data)['success'], data)
        self.assertEqual(self.state()['attacks'], {})
        # Fora da propria vez a fase nao muda
        self.assertTrue(self.act(self.b, 'declare_attack', {'object_ids': [theirs], 'target_seat': 0})['success'])
        self.game.refresh_from_db()
        self.assertEqual(self.game.current_phase, 'main1')
        self.assertEqual(self.state()['attacks'], {theirs: 0})

    # ----- passar o turno de outro jogador
    def test_passar_o_turno_de_outro_fica_no_registro(self):
        self.assertTrue(self.act(self.b, 'next_turn')['success'])
        self.game.refresh_from_db()
        self.assertEqual((self.game.active_player_seat, self.game.turn_number), (1, 2))
        texts = self.log_texts()
        self.assertIn(f"{self.b.player.nickname} passou o turno de {self.a.player.nickname}", texts)
        # Passar o proprio turno nao ganha essa linha
        self.assertTrue(self.act(self.b, 'next_turn')['success'])
        self.assertEqual(sum('passou o turno de' in text for text in self.log_texts()), 1)

    # ----- entradas ruins
    def test_entradas_malformadas_do_pacote_viram_erro_comum(self):
        cases = [
            ('named_counter', {'kind': {'x': 1}, 'delta': 'abc'}), ('named_counter', {'kind': 'rad', 'delta': 10 ** 30}),
            ('named_counter', {'kind': 'other', 'delta': [], 'name': {'a': ['b']}}), ('named_counter', {}),
            ('set_pref', {'pref': [], 'value': {}}), ('set_pref', {}),
            ('mulligan', {'x': {'y': 1}}), ('mulligan_keep', {'object_ids': {'a': 1}}), ('mulligan_keep', {}),
            ('respond', {'kind': []}), ('respond', {}),
            ('declare_attack', {'object_ids': [1, None, {'a': 1}, 'nao-e-uuid'], 'target_seat': {'x': 1}}),
            ('declare_attack', {'object_ids': None, 'target_seat': 'abc'}), ('declare_attack', {}),
            ('change_life', {'target_seat': 0, 'value': [1, 2]}),
        ]
        for action, data in cases:
            with self.assertLogs('realtime.game', level='INFO'):
                consumers.log.info('caso %s', action)
                result = self.act(self.a, action, data)
            self.assertIsInstance(result, dict, (action, data))
            self.assertIn('success', result, (action, data))
            text = json.dumps(result, default=str)
            for leak in INTERNAL_TEXT:
                self.assertNotIn(leak, text, (action, data))
        self.a.refresh_from_db()
        self.assertEqual(self.a.life, 40)

    def test_quem_nao_esta_na_partida_nao_usa_o_pacote(self):
        _, other_seats = make_game()
        outsider = other_seats[0]
        consumer = self.consumer(outsider)
        consumer.game_id = str(self.game.id)
        for action, data in (('named_counter', {'kind': 'rad', 'delta': 1}), ('set_pref', {'pref': 'auto_draw', 'value': True}),
                             ('mulligan', {}), ('respond', {'kind': 'respond'})):
            self.assertFalse(self.act(outsider, action, data, consumer=consumer)['success'], action)
        self.assertEqual(self.table().get('named'), None)
        self.assertEqual(len(self.zone(self.a, 'hand')), 7)


class ConfortoSocketTests(TransactionTestCase):
    """CONFORTO: o aviso de "respondo" chega a mesa inteira pelo WebSocket."""
    setUp = GameSocketTests.setUp
    cookie = GameSocketTests.cookie
    socket = GameSocketTests.socket
    read_until = GameSocketTests.read_until
    enter = GameSocketTests.enter
    run_async = GameSocketTests.run_async

    def test_respondo_avisa_todos_e_o_estado_leva_quem_respondeu(self):
        a_gp, b_gp = self.seats
        consumers._responses.clear()

        async def body():
            a = await self.enter(a_gp)
            b = await self.enter(b_gp)
            await b.send_json_to({'action': 'respond', 'data': {'kind': 'respond'}, 'cid': 'resp00-1'})
            for comm in (a, b):
                notice = await self.read_until(comm, 'conforto_notice')
                self.assertEqual((notice['kind'], notice['seat'], notice['nickname']), ('respond', 1, b_gp.player.nickname))
            state = await self.read_until(a, 'game_state', lambda m: m['state']['responses'])
            self.assertEqual(state['state']['responses'], {'1': 'respond'})
            # O estado de todo mundo traz o que o pacote acrescenta
            for key in ('named_counters', 'prefs', 'mulligans', 'attacks'):
                self.assertIn(key, state['state'])
        self.run_async(body)
