from django.urls import path

from . import views

urlpatterns = [
    path('', views.tournament_list, name='torneio_list'),
    path('<uuid:tournament_id>/', views.tournament_page, name='torneio_page'),
    path('api/<uuid:tournament_id>/state/', views.api_state, name='torneio_api_state'),
    path('api/<uuid:tournament_id>/act/', views.api_act, name='torneio_api_act'),
    path('api/<uuid:tournament_id>/sideboard/', views.api_sideboard, name='torneio_api_sideboard'),
]
