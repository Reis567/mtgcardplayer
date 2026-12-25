from django.urls import path

from . import views

urlpatterns = [
    path('', views.GuideView.as_view(), name='help_guide'),
    path('regras/', views.RulesView.as_view(), name='help_rules'),
    path('novidades/', views.NewsView.as_view(), name='help_news'),
]
