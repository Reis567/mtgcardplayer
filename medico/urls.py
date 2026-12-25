from django.urls import path

from . import views

urlpatterns = [
    path('', views.PickView.as_view(), name='medico'),
    path('<uuid:deck_id>/', views.DeckDoctorView.as_view(), name='medico_deck'),
    path('<uuid:deck_id>/trocar/', views.SwapView.as_view(), name='medico_trocar'),
    path('<uuid:deck_id>/simular/', views.PreviewView.as_view(), name='medico_simular'),
    path('<uuid:deck_id>/desfazer/', views.UndoView.as_view(), name='medico_desfazer'),
    path('<uuid:deck_id>/copiar/', views.CopyView.as_view(), name='medico_copiar'),
    path('<uuid:deck_id>/pronto/', views.ReadyView.as_view(), name='medico_pronto'),
]
