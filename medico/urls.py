from django.urls import path

from . import oficina_views as oficina
from . import views

urlpatterns = [
    path('', views.PickView.as_view(), name='medico'),
    path('<uuid:deck_id>/', views.DeckDoctorView.as_view(), name='medico_deck'),
    path('oficina/levar/<uuid:experiment_id>/<int:number>/', oficina.TakeView.as_view(), name='medico_oficina_levar'),
    path('<uuid:deck_id>/oficina/', oficina.WorkshopView.as_view(), name='medico_oficina'),
    path('<uuid:deck_id>/oficina/testar/', oficina.TestView.as_view(), name='medico_oficina_testar'),
    path('<uuid:deck_id>/oficina/copiar/', oficina.CopyView.as_view(), name='medico_oficina_copiar'),
    path('<uuid:deck_id>/oficina/travar/', oficina.LockView.as_view(), name='medico_oficina_travar'),
    path('<uuid:deck_id>/trocar/', views.SwapView.as_view(), name='medico_trocar'),
    path('<uuid:deck_id>/simular/', views.PreviewView.as_view(), name='medico_simular'),
    path('<uuid:deck_id>/desfazer/', views.UndoView.as_view(), name='medico_desfazer'),
    path('<uuid:deck_id>/copiar/', views.CopyView.as_view(), name='medico_copiar'),
    path('<uuid:deck_id>/pronto/', views.ReadyView.as_view(), name='medico_pronto'),
]
