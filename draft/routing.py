from django.urls import path

from .consumers import DraftConsumer

websocket_urlpatterns = [path('ws/draft/<uuid:event_id>/', DraftConsumer.as_asgi())]
