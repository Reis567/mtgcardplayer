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
