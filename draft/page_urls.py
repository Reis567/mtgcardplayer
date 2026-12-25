"""DRAFT-TELA: so as paginas; draft/urls.py inclui estas rotas junto com as da API."""
from django.urls import path

from . import views

urlpatterns = [
    path('', views.DraftHomeView.as_view(), name='draft_home'),
    path('criar/', views.DraftCreateView.as_view(), name='draft_create'),
    path('decks/', views.DraftDecksView.as_view(), name='draft_decks'),
    path('decks/jogar/', views.DraftDeckPlayView.as_view(), name='draft_deck_play'),
    path('<uuid:event_id>/', views.DraftRoomView.as_view(), name='draft_room'),
    path('<uuid:event_id>/historico/', views.DraftRecordView.as_view(), name='draft_record'),
    path('<uuid:event_id>/apagar/', views.DraftEraseView.as_view(), name='draft_erase'),
]
