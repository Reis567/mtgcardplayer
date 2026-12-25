from django.urls import path
from lobby.revanche import RematchView
from . import views

urlpatterns = [
    path('<uuid:game_id>/', views.GameView.as_view(), name='game_play'),
    path('<uuid:game_id>/encerrar/', views.GameCloseView.as_view(), name='game_close'),
    path('<uuid:game_id>/resumo/', views.GameSummaryView.as_view(), name='game_summary'),
    path('<uuid:game_id>/replay/', views.GameReplayView.as_view(), name='game_replay'),   # REPLAY
    path('<uuid:game_id>/historico/', views.GameHistoryView.as_view(), name='game_history'),   # PAGINAS
    path('<uuid:game_id>/apagar/', views.GameDeleteView.as_view(), name='game_delete'),   # PAGINAS
    path('<uuid:game_id>/revanche/', RematchView.as_view(), name='game_rematch'),   # FIM
    path('<uuid:game_id>/de-novo/', views.SoloAgainView.as_view(), name='game_solo_again'),   # PAGINAS
]
