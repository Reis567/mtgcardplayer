from django.urls import path

from . import views

urlpatterns = [
    path('', views.GuideView.as_view(), name='help_guide'),
]
