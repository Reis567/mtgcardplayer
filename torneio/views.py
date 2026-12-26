import json

from django.db.models import Prefetch
from django.http import JsonResponse
from django.shortcuts import render
from django.views.decorators.http import require_GET, require_POST

from accounts.views import get_current_player

from . import service
from .models import Entrant, Tournament
from .state import state_for


def _find(tournament_id):
    return Tournament.objects.select_related('host').filter(id=tournament_id).first()


@require_GET
def tournament_list(request):
    player = get_current_player(request)
    from draft.models import DraftEvent
    # Torneio de draft de teste: so para quem joga nele, e so enquanto dura
    tests = Tournament.objects.filter(draft_id__in=DraftEvent.objects.filter(test=True).values('id'))
    hidden = tests.exclude(status='active', entrants__player=player)
    rows = list(Tournament.objects.exclude(id__in=hidden.values('id')).filter(duel__isnull=True).select_related('host').prefetch_related(
        Prefetch('entrants', Entrant.objects.select_related('player')))[:60])
    for t in rows:
        t.people = list(t.entrants.all())
        t.champions = [e for e in t.people if e.final_rank == 1]
        t.mine = next((e for e in t.people if e.player_id == player.id), None)
    return render(request, 'torneio/list.html', {
        'live': [t for t in rows if t.status == 'active'], 'done': [t for t in rows if t.status == 'finished'],
        'active_page': 'tournaments'})


@require_GET
def tournament_page(request, tournament_id):
    t = _find(tournament_id)
    if t is None:
        return render(request, 'torneio/gone.html', {'active_page': 'tournaments'}, status=404)
    if t.status == 'active':
        service.sync(t.id)       # quem abre a pagina ja encontra tudo em dia, mesmo com o relogio parado
        t = _find(tournament_id)
    return render(request, 'torneio/page.html', {
        'tournament': t, 'state': state_for(t, get_current_player(request)), 'active_page': 'tournaments'})


@require_GET
def api_state(request, tournament_id):
    t = _find(tournament_id)
    if t is None:
        return JsonResponse({'error': 'Este torneio não existe.'}, status=404)
    return JsonResponse({'state': state_for(t, get_current_player(request))})


@require_POST
def api_act(request, tournament_id):
    """O mesmo que o WebSocket faz, para quem esta sem ele."""
    player = get_current_player(request)
    try:
        body = json.loads(request.body[:20000] or b'{}')
    except ValueError:
        body = None
    if not isinstance(body, dict):
        return JsonResponse({'ok': False, 'error': 'Pedido inválido.'}, status=400)
    result = service.act(tournament_id, player, body.get('action'), body.get('data'))
    t = _find(tournament_id)
    if t is not None:
        result['state'] = state_for(t, player)
    return JsonResponse(result)


@require_GET
def api_sideboard(request, tournament_id):
    """As cartas de quem pede (e so dele), entre um jogo e outro."""
    t = _find(tournament_id)
    lists = service.sideboard_for(t, get_current_player(request)) if t else None
    if lists is None:
        return JsonResponse({'error': 'Não há troca aberta para você agora.'}, status=404)
    return JsonResponse(lists)
