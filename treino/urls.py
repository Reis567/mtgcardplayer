from django.urls import path

from . import views

urlpatterns = [
    path('', views.TrainingView.as_view(), name='treino'),
    path('comecar/', views.StartView.as_view(), name='treino_start'),
    path('api/deck/', views.DeckView.as_view(), name='treino_deck'),
    path('situacoes/', views.SaveView.as_view(), name='treino_save'),
    path('situacoes/<uuid:situation_id>/<slug:action>/', views.SituationView.as_view(), name='treino_situation'),
    path('mesa/<uuid:game_id>/', views.TableView.as_view(), name='treino_table'),
]
