from django.urls import path
from . import views

urlpatterns = [
    path('<uuid:game_id>/', views.GameView.as_view(), name='game_play'),
    path('<uuid:game_id>/encerrar/', views.GameCloseView.as_view(), name='game_close'),
]
