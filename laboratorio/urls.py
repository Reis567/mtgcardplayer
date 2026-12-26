from django.urls import path

from . import views

urlpatterns = [
    path('', views.LabView.as_view(), name='lab'),
    path('novo/<slug:slug>/', views.NewView.as_view(), name='lab_new'),
    path('comparar/', views.CompareView.as_view(), name='lab_compare'),
    path('ritmo/', views.RhythmView.as_view(), name='lab_rhythm'),
    path('em-que-turno/', views.TogetherView.as_view(), name='lab_when'),
    path('api/juntas/', views.TogetherApiView.as_view(), name='lab_together'),
    path('api/deck/', views.DeckCardsView.as_view(), name='lab_deck'),
    path('api/cartas/', views.CardsView.as_view(), name='lab_cards'),
    path('api/<uuid:experiment_id>/', views.ExperimentLiveView.as_view(), name='lab_live'),
    path('<uuid:experiment_id>/', views.ExperimentView.as_view(), name='lab_experiment'),
    path('<uuid:experiment_id>/rever/<int:number>/', views.ReviewView.as_view(), name='lab_review'),
    path('<uuid:experiment_id>/<slug:action>/', views.ExperimentActionView.as_view(), name='lab_action'),
]
