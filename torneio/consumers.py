"""WebSocket do torneio: cada pessoa recebe o proprio estado a cada mudanca."""
import asyncio
import logging

from channels.db import database_sync_to_async
from channels.generic.websocket import AsyncJsonWebsocketConsumer

from . import live, presence

log = logging.getLogger('torneio')


class TournamentConsumer(AsyncJsonWebsocketConsumer):
    async def connect(self):
        self.tournament_id = str(self.scope['url_route']['kwargs']['tournament_id'])
        self.joined = False
        self.again = None
        self.player = await self._load_player()
        await self.accept()
        if self.player is None:
            await self.send_json({'type': 'gone', 'message': 'Sua sessão expirou. Entre de novo.'})
            await self.close(code=4401)
            return
        live.remember_loop()
        await self.channel_layer.group_add(live.group(self.tournament_id), self.channel_name)
        presence.join(self.channel_name, self.tournament_id, self.player.id)
        self.joined = True
        await self._seen()
        if not await self._send_state():
            await self.send_json({'type': 'gone', 'message': 'Este torneio não existe.'})
            await self.close(code=4404)
            return
        await self._tell_all()

    async def disconnect(self, code):
        if not self.joined:
            return
        if self.again:
            self.again.cancel()
        await self.channel_layer.group_discard(live.group(self.tournament_id), self.channel_name)
        await self._seen()
        presence.leave(self.channel_name)
        await self._tell_all()

    @classmethod
    async def decode_json(cls, text_data):
        try:
            return await super().decode_json(text_data)
        except ValueError:
            return None

    async def receive(self, text_data=None, bytes_data=None, **kwargs):
        if text_data and len(text_data) <= 20000:      # binario e pacote gigante sao ignorados
            await super().receive(text_data=text_data, **kwargs)

    async def receive_json(self, content, **kwargs):
        if not self.joined or not isinstance(content, dict):
            return
        presence.beat(self.channel_name)
        kind = content.get('type')
        if kind == 'ping':
            await self.send_json({'type': 'pong'})
        elif kind == 'state':
            await self._send_state()
        elif kind == 'act':
            result = await self._act(content.get('action'), content.get('data'))
            await self.send_json({'type': 'result', 'id': content.get('id'), 'action': content.get('action'), **result})

    async def _tell_all(self):
        await self.channel_layer.group_send(live.group(self.tournament_id), {'type': 'tournament_changed'})

    async def tournament_changed(self, event):
        # Varias mudancas juntas viram um envio so, com o estado mais novo
        if self.again is None or self.again.done():
            self.again = asyncio.ensure_future(self._send_soon())

    async def _send_soon(self):
        await asyncio.sleep(.12)
        self.again = None
        try:
            await self._send_state()
        except Exception:
            log.debug('conexao do torneio fechou no meio do envio', exc_info=True)

    async def _send_state(self):
        state = await self._state()
        if state is None:
            return False
        await self.send_json({'type': 'state', 'state': state})
        return True

    @database_sync_to_async
    def _load_player(self):
        from accounts.models import PlayerProfile
        from accounts.views import ACCESS_SESSION_KEY, PLAYER_SESSION_KEY, parse_uuid
        session = self.scope.get('session')
        if session is None or not session.get(ACCESS_SESSION_KEY):
            return None
        pk = parse_uuid(session.get(PLAYER_SESSION_KEY))
        return PlayerProfile.people().filter(pk=pk).first() if pk else None

    @database_sync_to_async
    def _state(self):
        from .models import Tournament
        from .state import state_for
        t = Tournament.objects.select_related('host').filter(id=self.tournament_id).first()
        return state_for(t, self.player) if t else None

    @database_sync_to_async
    def _act(self, action, data):
        from .service import act
        try:
            return act(self.tournament_id, self.player, action, data)
        except Exception:
            log.exception('acao %r no torneio %s', action, self.tournament_id)
            return {'ok': False, 'error': 'Não deu certo. Tente de novo.'}

    @database_sync_to_async
    def _seen(self):
        from django.utils import timezone
        from .models import Entrant
        Entrant.objects.filter(tournament_id=self.tournament_id, player=self.player).update(last_seen=timezone.now())
