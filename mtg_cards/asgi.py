"""
ASGI config for mtg_cards project.
"""

import os
from django.core.asgi import get_asgi_application

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'mtg_cards.settings')

django_asgi_app = get_asgi_application()

from channels.routing import ProtocolTypeRouter, URLRouter
from channels.auth import AuthMiddlewareStack
from channels.sessions import SessionMiddlewareStack
from channels.security.websocket import AllowedHostsOriginValidator

from realtime.routing import websocket_urlpatterns
from draft.routing import websocket_urlpatterns as draft_urlpatterns   # DRAFT

application = ProtocolTypeRouter({
    'http': django_asgi_app,
    # So aceita conexao aberta por uma pagina do proprio site (o navegador manda a origem):
    # outro site nao consegue usar a sessao de um jogador para falar com a mesa.
    'websocket': AllowedHostsOriginValidator(
        SessionMiddlewareStack(
            AuthMiddlewareStack(
                URLRouter(websocket_urlpatterns + draft_urlpatterns)
            )
        )
    ),
})

# TORNEIO: o relogio dos torneios sobe com o servidor (e so com ele)
from torneio import clock as torneio_clock
torneio_clock.start()
