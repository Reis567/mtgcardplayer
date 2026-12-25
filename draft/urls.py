from django.urls import path

from . import api

try:
    from .page_urls import urlpatterns as pages      # paginas: frente draft-tela
except ModuleNotFoundError:
    pages = []

urlpatterns = pages + [
    path('api/options/', api.options_view, name='draft_api_options'),
    path('api/<uuid:event_id>/state/', api.state_view, name='draft_api_state'),
    path('api/<uuid:event_id>/action/', api.action_view, name='draft_api_action'),
]
