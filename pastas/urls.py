from django.urls import path

from . import views

urlpatterns = [
    path('', views.FolderListView.as_view(), name='pastas'),
    path('api/estado/', views.StateView.as_view(), name='pastas_estado'),
    path('api/guardar/', views.SaveView.as_view(), name='pastas_guardar'),
    path('api/tirar/', views.DropView.as_view(), name='pastas_tirar'),
    path('api/rever/', views.ReviewView.as_view(), name='pastas_rever'),
    path('api/criar/', views.CreateView.as_view(), name='pastas_criar'),
    path('api/<uuid:folder_id>/restaurar/', views.RestoreView.as_view(), name='pasta_restaurar'),
    path('api/<uuid:folder_id>/deck/<uuid:deck_id>/', views.DeckView.as_view(), name='pasta_deck'),
    path('api/<uuid:folder_id>/<slug:action>/', views.FolderActionView.as_view(), name='pasta_acao'),
    path('<uuid:folder_id>/', views.FolderView.as_view(), name='pasta'),
    path('<uuid:folder_id>/exportar/', views.ExportView.as_view(), name='pasta_exportar'),
]
