from django.urls import path

from . import campeoes, views

urlpatterns = [
    path('', views.tournament_list, name='torneio_list'),
    path('campeoes/', campeoes.ChampionsView.as_view(), name='champions'),   # PRONTOS
    path('campeoes/lista/<uuid:deck_id>/', campeoes.ChampionListView.as_view(), name='champion_list'),
    path('campeoes/<uuid:duel_id>/', campeoes.ChampionDuelView.as_view(), name='champion_duel'),
    path('<uuid:tournament_id>/', views.tournament_page, name='torneio_page'),
    path('api/<uuid:tournament_id>/state/', views.api_state, name='torneio_api_state'),
    path('api/<uuid:tournament_id>/act/', views.api_act, name='torneio_api_act'),
    path('api/<uuid:tournament_id>/sideboard/', views.api_sideboard, name='torneio_api_sideboard'),
]
