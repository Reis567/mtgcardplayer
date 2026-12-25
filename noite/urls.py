from django.urls import path

from . import views

urlpatterns = [
    path('', views.NightsView.as_view(), name='nights'),
    path('cartao/', views.CardView.as_view(), name='night_card'),
    path('<uuid:night_id>/', views.NightView.as_view(), name='night'),
    path('<uuid:night_id>/responder/', views.AnswerView.as_view(), name='night_answer'),
    path('<uuid:night_id>/abrir/', views.EnterView.as_view(), name='night_enter'),
    path('<uuid:night_id>/mudar/', views.UpdateView.as_view(), name='night_update'),
    path('<uuid:night_id>/cancelar/', views.CancelView.as_view(), name='night_cancel'),
    path('<uuid:night_id>/entendi/', views.SeenView.as_view(), name='night_seen'),
    path('<uuid:night_id>/calendario.ics', views.CalendarView.as_view(), name='night_calendar'),
]
