from django.urls import path

from . import views

urlpatterns = [
    path('', views.LabView.as_view(), name='lab'),
    path('<uuid:experiment_id>/', views.ExperimentView.as_view(), name='lab_experiment'),
    path('api/<uuid:experiment_id>/', views.ExperimentLiveView.as_view(), name='lab_live'),
    path('<uuid:experiment_id>/<slug:action>/', views.ExperimentActionView.as_view(), name='lab_action'),
]
