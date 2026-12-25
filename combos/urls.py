from django.urls import path

from . import views

urlpatterns = [
    path('', views.ComboListView.as_view(), name='combo_list'),
    path('deck/', views.DeckCombosView.as_view(), name='combo_deck'),
]
