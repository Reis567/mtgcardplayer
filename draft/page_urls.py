"""DRAFT-TELA: so as paginas; draft/urls.py inclui estas rotas junto com as da API."""
from django.urls import path

from . import cube_views, views

urlpatterns = [
    path('', views.DraftHomeView.as_view(), name='draft_home'),
    path('criar/', views.DraftCreateView.as_view(), name='draft_create'),
    path('decks/', views.DraftDecksView.as_view(), name='draft_decks'),
    path('decks/jogar/', views.DraftDeckPlayView.as_view(), name='draft_deck_play'),
    path('cubos/conferir/', cube_views.CubeCheckView.as_view(), name='cube_check'),
    path('cubos/buscar/', cube_views.CubeFetchView.as_view(), name='cube_fetch'),
    path('cubos/salvar/', cube_views.CubeSaveView.as_view(), name='cube_save'),
    path('cubos/<str:key>/', cube_views.CubeDetailView.as_view(), name='cube_detail'),
    path('cubos/<uuid:key>/apagar/', cube_views.CubeRemoveView.as_view(), name='cube_remove'),
    path('<uuid:event_id>/', views.DraftRoomView.as_view(), name='draft_room'),
    path('<uuid:event_id>/historico/', views.DraftRecordView.as_view(), name='draft_record'),
    path('<uuid:event_id>/apagar/', views.DraftEraseView.as_view(), name='draft_erase'),
]
