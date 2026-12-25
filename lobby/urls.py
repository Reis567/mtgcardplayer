from django.urls import path
from . import views
from .solo import SoloDeckView, SoloNewView

urlpatterns = [
    path('', views.LobbyListView.as_view(), name='lobby_list'),
    path('create/', views.LobbyCreateView.as_view(), name='lobby_create'),
    path('solo/', SoloNewView.as_view(), name='solo_new'),  # BOT-TELA: partida contra a maquina
    path('solo/deck/<uuid:deck_id>/', SoloDeckView.as_view(), name='solo_deck'),  # BOT-TELA: lista do deck, na entrada
    path('<uuid:lobby_id>/', views.LobbyDetailView.as_view(), name='lobby_detail'),
]
