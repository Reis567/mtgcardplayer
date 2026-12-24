"""A conexao da mesa so aceita pagina do proprio site (cabecalho Origin conferido no asgi)."""
from channels.auth import AuthMiddlewareStack
from channels.routing import URLRouter
from channels.security.websocket import AllowedHostsOriginValidator, OriginValidator
from channels.sessions import SessionMiddlewareStack
from channels.testing import WebsocketCommunicator
from django.contrib.sessions.backends.db import SessionStore
from django.test import TransactionTestCase, override_settings

from mtg_cards.asgi import application

from . import consumers
from .routing import websocket_urlpatterns
from .tests import make_game


@override_settings(ALLOWED_HOSTS=['mesa.exemplo.com', 'testserver'])
class OriginTests(TransactionTestCase):
    def setUp(self):
        for store in (consumers._presence, consumers._game_conns, consumers._game_tickers, consumers._game_seen_at,
                      consumers._presence_sent, consumers._recent_cids, consumers._undo):
            store.clear()
        self.game, seats = make_game()
        session = SessionStore()
        session['table_access'] = True
        session['player_id'] = str(seats[0].player_id)
        session.create()
        self.cookie = session.session_key

    def connect(self, origin):
        from asgiref.sync import async_to_sync

        async def body():
            headers = [(b'host', b'mesa.exemplo.com:8443'), (b'cookie', b'sessionid=' + self.cookie.encode())]
            if origin:
                headers.append((b'origin', origin.encode()))
            # O validador le os enderecos aceitos quando e montado: monta aqui, com os do teste
            app = AllowedHostsOriginValidator(
                SessionMiddlewareStack(AuthMiddlewareStack(URLRouter(websocket_urlpatterns))))
            comm = WebsocketCommunicator(app, '/ws/game/%s/' % self.game.id, headers=headers)
            try:
                connected, _ = await comm.connect()
                return connected
            finally:
                try:
                    await comm.disconnect()
                except BaseException:
                    pass
        return async_to_sync(body)()

    def test_pagina_do_proprio_site_conecta_mesmo_em_outra_porta(self):
        self.assertTrue(self.connect('https://mesa.exemplo.com:8443'))

    def test_outro_site_com_a_sessao_do_jogador_e_recusado(self):
        self.assertFalse(self.connect('https://site-malicioso.exemplo.net'))

    def test_sem_origem_e_recusado(self):
        self.assertFalse(self.connect(None))

    def test_o_site_de_verdade_passa_pela_conferencia(self):
        self.assertIsInstance(application.application_mapping['websocket'], OriginValidator)
