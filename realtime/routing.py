from django.urls import re_path
from . import consumers
from torneio.consumers import TournamentConsumer   # TORNEIO

websocket_urlpatterns = [
    re_path(r'ws/lobby/(?P<lobby_id>[0-9a-f-]+)/$', consumers.LobbyConsumer.as_asgi()),
    re_path(r'ws/game/(?P<game_id>[0-9a-f-]+)/$', consumers.GameConsumer.as_asgi()),
    re_path(r'ws/torneio/(?P<tournament_id>[0-9a-f-]{36})/$', TournamentConsumer.as_asgi()),   # TORNEIO
]
