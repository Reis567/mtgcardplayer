from django.urls import path
from .views import (
    CardListView, CardCatalogView, CardDetailView, CardRelatedView,
    CardAutocompleteView, CardTextView, TokenWordView, RandomCardView, CardAssistantView,
    CommanderIdeasView, ArchetypeFinderView, SetListView, SetDetailView
)

urlpatterns = [
    # Catalogo principal (nova pagina com filtros avancados)
    path('', CardCatalogView.as_view(), name='card_catalog'),

    # Assistente de cards similares
    path('assistant/', CardAssistantView.as_view(), name='card_assistant'),

    # Ideias de comandantes
    path('commanders/', CommanderIdeasView.as_view(), name='commander_ideas'),

    # Buscador de arquetipos
    path('archetypes/', ArchetypeFinderView.as_view(), name='archetype_finder'),

    # PAGINAS: colecoes
    path('colecoes/', SetListView.as_view(), name='set_list'),
    path('colecoes/<str:code>/', SetDetailView.as_view(), name='set_detail'),

    # Listagem simples (legado)
    path('list/', CardListView.as_view(), name='card_list'),

    # Detalhes do card
    path('card/<int:card_id>/', CardDetailView.as_view(), name='card_detail'),
    path('card/<int:card_id>/related/', CardRelatedView.as_view(), name='card_related'),
    path('card/name/<str:card_name>/', CardDetailView.as_view(), name='card_detail_by_name'),

    # API endpoints
    path('api/autocomplete/', CardAutocompleteView.as_view(), name='card_autocomplete'),
    path('api/texto/', CardTextView.as_view(), name='card_text'),
    path('api/ficha/', TokenWordView.as_view(), name='token_word'),
    path('random/', RandomCardView.as_view(), name='card_random'),
]
