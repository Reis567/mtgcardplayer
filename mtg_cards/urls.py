from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import path, include

urlpatterns = [
    path('admin/', admin.site.urls),
    path('cards/', include('cards.urls')),
    path('lobby/', include('lobby.urls')),
    path('decks/', include('decks.urls')),
    path('game/', include('game.urls')),
    path('ajuda/', include('ajuda.urls')),   # PAGINAS
    path('combos/', include('combos.urls')),   # PAGINAS
    path('medico/', include('medico.urls')),   # MEDICO
    path('torneios/', include('torneio.urls')),   # TORNEIO
    path('draft/', include('draft.urls')),   # DRAFT
    path('noite/', include('noite.urls')),   # NOITE
    path('treino/', include('treino.urls')),   # TREINO
    path('laboratorio/', include('laboratorio.urls')),   # LABORATORIO
    path('pastas/', include('pastas.urls')),   # PASTAS
    path('', include('accounts.urls')),
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
