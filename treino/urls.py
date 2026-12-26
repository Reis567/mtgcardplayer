from django.urls import path

from . import cartas, views

urlpatterns = [
    path('', views.TrainingView.as_view(), name='treino'),
    path('comecar/', views.StartView.as_view(), name='treino_start'),
    path('api/deck/', views.DeckView.as_view(), name='treino_deck'),
    path('situacoes/', views.SaveView.as_view(), name='treino_save'),
    path('situacoes/<uuid:situation_id>/<slug:action>/', views.SituationView.as_view(), name='treino_situation'),
    path('cartas/', cartas.CardsView.as_view(), name='inventions'),
    path('cartas/nova/', cartas.EditorView.as_view(), name='invention_new'),
    path('cartas/<uuid:invention_id>/', cartas.EditorView.as_view(), name='invention'),
    path('cartas/<uuid:invention_id>/apagar/', cartas.DropView.as_view(), name='invention_drop'),
    path('cartas/lista/', cartas.ListView.as_view(), name='invention_list'),
    path('cartas/base/', cartas.BaseView.as_view(), name='invention_base'),
    path('cartas/img/<int:card_id>-<int:stamp>.jpg', cartas.PictureView.as_view(), name='invention_face'),
    path('cartas/arte/<int:card_id>-<int:stamp>.jpg', cartas.PictureView.as_view(part='art'), name='invention_art'),
    path('mesa/<uuid:game_id>/', views.TableView.as_view(), name='treino_table'),
]
