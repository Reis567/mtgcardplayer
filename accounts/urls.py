from django.urls import path
from . import views

urlpatterns = [
    path('', views.HomeView.as_view(), name='home'),
    path('login/', views.AccessView.as_view(), name='login'),
    path('perfis/', views.ProfilePickerView.as_view(), name='profiles'),
    path('perfis/novo/', views.ProfileCreateView.as_view(), name='profile_create'),
    path('perfis/editar/', views.ProfileEditView.as_view(), name='profile_edit'),
    path('perfis/<slug:slug>/', views.ProfileDetailView.as_view(), name='profile_detail'),
    path('grupo/', views.GroupView.as_view(), name='group_stats'),
    path('profile/', views.LegacyProfileView.as_view(), name='profile'),
    path('logout/', views.LogoutView.as_view(), name='logout'),
]
