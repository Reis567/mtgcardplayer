from django.urls import path
from . import builder, hand, ready, views

from .versions import DeckVersionsView

urlpatterns = [
    path('', views.DeckListView.as_view(), name='deck_list'),
    path('prontos/', ready.ReadyListView.as_view(), name='ready_decks'),   # PRONTOS
    path('prontos/lista/', ready.ReadyJsonView.as_view(), name='ready_json'),
    path('prontos/<uuid:deck_id>/copiar/', ready.ReadyCopyView.as_view(), name='ready_copy'),
    path('import/', views.DeckImportView.as_view(), name='deck_import'),
    path('parse/', views.ParseDecklistView.as_view(), name='deck_parse'),
    path('api/cards/', views.DeckCardSearchView.as_view(), name='deck_card_search'),
    path('api/check/', views.DeckCheckView.as_view(), name='deck_check'),
    path('api/printings/', views.DeckPrintingsView.as_view(), name='deck_printings'),
    path('<uuid:deck_id>/exportar/', views.DeckExportView.as_view(), name='deck_export'),
    path('builder/', builder.DeckBuilderView.as_view(), name='deck_builder'),
    path('builder/api/suggest/', builder.BuilderSuggestView.as_view(), name='deck_builder_suggest'),
    path('builder/api/auto/', builder.BuilderAutoView.as_view(), name='deck_builder_auto'),
    path('builder/api/search/', builder.BuilderSearchView.as_view(), name='deck_builder_search'),
    path('builder/api/save/', builder.BuilderSaveView.as_view(), name='deck_builder_save'),
    path('builder/api/plans/', builder.BuilderPlansView.as_view(), name='deck_builder_plans'),
    path('builder/api/check/', builder.BuilderCheckView.as_view(), name='deck_builder_check'),
    path('builder/api/swap/', builder.BuilderSwapView.as_view(), name='deck_builder_swap'),
    path('builder/api/partners/', builder.BuilderPartnersView.as_view(), name='deck_builder_partners'),
    path('analyzer/<uuid:deck_id>/', views.DeckAnalyzerView.as_view(), name='deck_analyzer'),
    path('teste-de-mao/', hand.HandTestView.as_view(), name='hand_test'),   # PAGINAS
    path('mana-base/', views.ManaBaseGeneratorView.as_view(), name='mana_base_generator'),
    path('compare/', views.CardComparatorView.as_view(), name='card_comparator'),
    path('<uuid:deck_id>/', views.DeckDetailView.as_view(), name='deck_detail'),
    path('<uuid:deck_id>/versoes/', DeckVersionsView.as_view(), name='deck_versions'),   # VERSOES
    path('<uuid:deck_id>/editar/', views.DeckEditView.as_view(), name='deck_edit'),
    path('<uuid:deck_id>/mover/', views.DeckMoveView.as_view(), name='deck_move'),
]
