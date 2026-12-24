"""Testes do WebSocket da partida: quem entra, batimento, quedas e reenvio de jogadas."""
import asyncio
import json
import uuid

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
        cases = (
            (None, 'auth'),
            (self.cookie(None), 'auth'),
            (self.cookie(self.seats[0], access=False), 'auth'),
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

            await a.send_to(text_data=json.dumps({'action': 'chat', 'message': 'x', 'pad': 'y' * (consumers.MAX_MESSAGE_CHARS + 10)}))
            error = await self.read_until(a, 'error')
            self.assertEqual(error['code'], 'too_big')
            # O outro jogador segue na mesa
            await b.send_json_to({'action': 'ping', 't': 5})
            self.assertEqual((await self.read_until(b, 'pong'))['t'], 5)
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
