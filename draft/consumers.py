"""DRAFT: WebSocket da mesa de draft. Recebe acoes, devolve a cada jogador SO o estado dele."""
import asyncio
import logging

from channels.db import database_sync_to_async
from channels.generic.websocket import AsyncJsonWebsocketConsumer

from . import clock, live

log = logging.getLogger('draft')


class DraftConsumer(AsyncJsonWebsocketConsumer):
    async def connect(self):
        self.event_id = self.scope['url_route']['kwargs']['event_id']
        self.loop = asyncio.get_running_loop()
        self.dirty = asyncio.Event()
        self.sender = None
        session = self.scope.get('session')
        self.player_id, allowed = await self._who(session)
        await self.accept()
        if not allowed:
            await self.send_json({'type': 'error', 'code': 'login', 'message': 'Sessão expirada. Recarregue a página.'})
            await self.close(code=4401)
            return
        from . import api
        if not await database_sync_to_async(api.exists)(self.event_id):
            await self.send_json({'type': 'error', 'code': 'gone', 'message': 'Este draft não existe mais.'})
            await self.close(code=4404)
            return
        live.enter(self.event_id, self, self.player_id)
        try:
            await database_sync_to_async(api.came_back)(self.event_id, self.player_id)
        except Exception:   # noqa: BLE001
            log.exception('volta ao draft %s', self.event_id)
        self.sender = asyncio.ensure_future(self._send_states())
        live.notify(self.event_id)          # todos veem quem entrou
        clock.ensure(self.event_id)

    async def disconnect(self, code):
        live.exit(self.event_id, self)
        if self.sender:
            self.sender.cancel()
        live.notify(self.event_id)

    @database_sync_to_async
    def _who(self, session):
        """(id do jogador ou None, tem o codigo da mesa). O perfil e sempre o da sessao, nunca o da mensagem."""
        from accounts.models import PlayerProfile
        from accounts.views import ACCESS_SESSION_KEY, PLAYER_SESSION_KEY, parse_uuid
        if session is None or not session.get(ACCESS_SESSION_KEY):
            return None, False
        player_id = parse_uuid(session.get(PLAYER_SESSION_KEY))
        if not player_id or not PlayerProfile.people().filter(id=player_id).exists():
            return None, False
        return str(player_id), True

    def mark_dirty(self):
        self.dirty.set()

    def tell(self, message):
        """Recado que nao e estado (alguem chamou). Roda no laco desta conexao."""
        asyncio.ensure_future(self._tell(message))

    async def _tell(self, message):
        try:
            await self.send_json(message)
        except Exception:   # noqa: BLE001 - a conexao caiu no meio
            log.debug('recado perdido no draft %s', self.event_id)

    async def _send_states(self):
        """Uma tarefa por conexao: varias mudancas seguidas viram um envio so, sempre com o estado mais novo."""
        from . import api
        while True:
            await self.dirty.wait()
            self.dirty.clear()
            try:
                state = await database_sync_to_async(api.state_of)(self.event_id, self.player_id)
                if state is not None:
                    await self.send_json({'type': 'state', 'state': state})
            except asyncio.CancelledError:
                raise
            except Exception:   # noqa: BLE001
                log.exception('estado do draft %s', self.event_id)
            await asyncio.sleep(0.05)

    async def receive(self, text_data=None, bytes_data=None, **kwargs):
        if text_data is None or len(text_data) > 20000:
            await self.send_json({'type': 'error', 'code': 'invalid', 'message': 'Mensagem inválida.'})
            return
        try:
            content = await self.decode_json(text_data)
        except ValueError:
            content = None
        if not isinstance(content, dict):
            await self.send_json({'type': 'error', 'code': 'invalid', 'message': 'Mensagem inválida.'})
            return
        await self.receive_json(content)

    async def receive_json(self, content, **kwargs):
        from . import api
        kind = content.get('type')
        if kind == 'ping':
            await self.send_json({'type': 'pong'})
            return
        result = await database_sync_to_async(api.act)(self.event_id, self.player_id, content)
        if not result['ok']:
            await self.send_json({'type': 'error', 'message': result['error'], 'code': result['code'], 'action': kind})
            self.mark_dirty()              # a tela volta a mostrar o que vale
        elif result.get('data') is not None:
            await self.send_json({'type': 'answer', 'action': kind, 'data': result['data']})
        clock.ensure(self.event_id)
