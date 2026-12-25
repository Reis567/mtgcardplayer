"""PAGINAS: Descobrir > Combos (todos) e os combos de um deck. So leitura."""
import uuid

from django.core.paginator import Paginator
from django.shortcuts import redirect, render
from django.views import View

from accounts.views import get_current_player
from cards import typo
from decks.models import Deck

from . import data

PER_PAGE = 20


class ComboListView(View):
    """Combos conhecidos, os mais jogados primeiro, com busca por carta, cores e tamanho."""

    def get(self, request):
        player = get_current_player(request)
        if not player:
            return redirect('login')
        q = request.GET.get('q', '').strip()[:200]
        colors = [c for c in 'WUBRG' if c in request.GET.getlist('cor')]
        size = request.GET.get('cartas', '')
        size = size if size in ('2', '3', '4') else ''
        page = Paginator(data.search(q, colors, size).order_by('-popularity', 'id'), PER_PAGE).get_page(request.GET.get('page'))
        params = request.GET.copy()
        params.pop('page', None)
        return render(request, 'combos/list.html', {
            'player': player, 'maybe': typo.links(request, 'q') if q and not page.paginator.count else [],
            'page_obj': page, 'combos': data.dress(page.object_list), 'q': q, 'colors': colors, 'size': size,
            'filtered': bool(q or colors or size), 'current_params': params, 'source_name': data.SOURCE_NAME, 'source_url': data.SOURCE_URL,
        })


class DeckCombosView(View):
    """Os combos que um deck ja tem e os que ficam completos com mais uma carta."""

    def get(self, request):
        player = get_current_player(request)
        if not player:
            return redirect('login')
        decks = list(Deck.visible().select_related('owner').order_by('name'))
        context = {
            'player': player, 'my_decks': [deck for deck in decks if deck.owner_id == player.id],
            'group_decks': [deck for deck in decks if deck.owner_id != player.id and not deck.owner.is_bot],
            'source_name': data.SOURCE_NAME, 'source_url': data.SOURCE_URL,
        }
        wanted = (request.GET.get('deck') or '').strip()
        if wanted:
            try:
                deck = Deck.visible().select_related('owner', 'commander', 'partner_commander').filter(id=uuid.UUID(wanted)).first()
            except ValueError:
                deck = None
            context['deck_missing'] = deck is None
            if deck:
                whole, single = data.deck_combos(deck)
                missing = data.pick(single)
                for combo in missing:
                    combo.missing = single[combo.id]
                    for piece in combo.pieces:
                        piece.is_missing = piece.id == combo.missing.id
                context.update({'deck': deck, 'whole': data.pick(whole), 'whole_total': len(whole), 'missing': missing,
                                'missing_total': len(single), 'limit': data.LIMIT})
        return render(request, 'combos/deck.html', context)
