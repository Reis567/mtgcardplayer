"""DRAFT-TELA: paginas do draft (entrada, sala e pagina guardada).

Aqui so se monta pagina: regra, sorteio e segredo de carta sao de draft.service. O estado que vai no
HTML da sala e o mesmo que vai pelo WebSocket, feito para quem esta pedindo.
"""
import json
import logging
import uuid

from django.contrib import messages
from django.db.models import Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views import View

from accounts.views import get_current_player

from . import boosters, bridge, meus, pod, service
from .models import DraftEvent, DraftSeat

log = logging.getLogger(__name__)

KIND_ICONS = {
    'set': 'archive', 'year': 'calendar', 'general': 'globe', 'tribal': 'paw-print', 'cube': 'cube',
    'pauper': 'coins', 'theme': 'sparkle', 'colors': 'palette', 'chaos': 'shuffle',
}
SEAT_CHOICES = (2, 3, 4, 5, 6, 7, 8)
PACK_CHOICES = (3, 4, 5)
WIDE_CHOICES = tuple(range(3, service.WIDE_PACKS + 1))      # grade e carta queimada gastam mais pacotes
TIME_CHOICES = (
    {'value': 120, 'label': 'Calmo', 'hint': 'Até 2 minutos na primeira carta de cada pacote, e menos conforme ele esvazia.'},
    {'value': 60, 'label': 'Normal', 'hint': 'Até 60 segundos na primeira carta de cada pacote, e menos conforme ele esvazia.'},
    {'value': 30, 'label': 'Rápido', 'hint': 'Até 30 segundos na primeira carta de cada pacote, e menos conforme ele esvazia.'},
    {'value': 0, 'label': 'Livre', 'hint': 'Sem limite. O próximo pacote só chega quando o vizinho escolher.'},
)
LIST_LIMIT = 12


def _face(event):
    """Como o draft aparece (tipo, rotulo, arte), sempre pelo servico para a tela falar uma lingua so."""
    return service.event_face(event)


def _line(event, face):
    """'Tribal: Elfos e Zumbis', sem dizer duas vezes a mesma coisa (igual a kindLine em draft-common.js)."""
    kind, label = face.get('kind_label') or 'Draft', face.get('label') or ''
    if event.kind == DraftEvent.PAUPER:          # 'Selado, Comuns de 2003 a 2026'
        return label if ',' not in kind else f"{kind.split(',')[0]}: {label}"
    return kind if not label else label if label.startswith(kind) else f'{kind}: {label}'


def _winner(event):
    """Quem ganhou o torneio deste draft, para a lista dos que ja acabaram."""
    places = bridge.standings(event)
    first = next((position for position, row in places.items() if row['place'] == 1), None)
    seat = next((seat for seat in event.places.all() if seat.position == first), None)
    return seat.player.nickname if seat else ''


def _items(queryset, player):
    items = []
    for event in queryset.prefetch_related('places__player')[:LIST_LIMIT]:
        seats = list(event.places.all())
        face = _face(event)
        mine = any(seat.player_id == player.id for seat in seats)
        room = event.seats - len(seats)
        when = timezone.localtime(event.finished_at or event.created_at)
        today = timezone.localdate()
        day = 'hoje' if when.date() == today else 'ontem' if (today - when.date()).days == 1 else when.strftime('%d/%m' if when.year == today.year else '%d/%m/%Y')
        winner = _winner(event) if event.status == DraftEvent.FINISHED else ''
        if event.status == DraftEvent.WAITING:
            line = 'Você está na mesa' if mine else 'Sentar' if room > 0 else 'Mesa cheia'
        elif event.status == DraftEvent.FINISHED:
            line = 'Ver escolhas'
        elif mine:
            line = 'Voltar'
        else:
            line = {'drafting': 'Escolhendo', 'building': 'Montando'}.get(event.status, 'Na mesa' if event.config.get('commander') else 'Torneio')
        url = reverse('draft_record' if event.status == DraftEvent.FINISHED else 'draft_room', args=[event.id])
        items.append({
            'url': url, 'name': event.name, 'seats': seats, 'line': line, 'icon': KIND_ICONS.get(event.kind, 'cards-three'),
            'art': face.get('art') or '', 'kind_line': _line(event, face), 'mine': mine,
            'when': f'{day}, {when:%H:%M}' if day in ('hoje', 'ontem') else day,
            'test': event.test, 'people': f'{len(seats)} de {event.seats} na mesa' if event.status == DraftEvent.WAITING else '', 'winner': winner,
        })
    return items


class DraftHomeView(View):
    def get(self, request):
        player = get_current_player(request)
        service.purge_tests()
        pod.settle()
        events = DraftEvent.objects.all()
        shown = events.filter(test=False)          # o de teste so aparece para quem esta nele, enquanto dura
        seated = Q(places__player=player)
        going = events.filter(status__in=DraftEvent.OPEN)
        mine_ids = list(going.filter(seated).values_list('id', flat=True))
        options = boosters.options(player)
        kinds = [dict(kind, icon=KIND_ICONS.get(kind['kind'], 'cards-three')) for kind in options.get('kinds', [])]
        names = [kind['kind'] for kind in kinds]
        return render(request, 'draft/home.html', {
            'active_page': 'draft', 'cube_open': request.GET.get('tipo') == 'cube', 'options': options, 'kinds': kinds,
            'first_kind': 'cube' if request.GET.get('tipo') == 'cube' and 'cube' in names else 'general' if 'general' in names else names[0] if names else '',
            'seat_choices': SEAT_CHOICES, 'pack_choices': PACK_CHOICES, 'sealed_choices': service.SEALED_CHOICES, 'time_choices': TIME_CHOICES,
            'decks_count': DraftSeat.objects.filter(player=player, deck__isnull=False, event__test=False).count(),
            'invites': _items(events.filter(status=DraftEvent.WAITING, previous__places__player=player).exclude(id__in=mine_ids).distinct(), player),
            'mine': _items(going.filter(id__in=mine_ids), player),
            'open_drafts': _items(shown.filter(status=DraftEvent.WAITING).exclude(id__in=mine_ids), player),
            'running': _items(going.filter(test=False).exclude(status=DraftEvent.WAITING).exclude(id__in=mine_ids), player),
            'finished': _items(shown.filter(status=DraftEvent.FINISHED).order_by('-finished_at'), player),
        })


class DraftCreateView(View):
    def get(self, request):
        return redirect('draft_home')

    def post(self, request):
        player = get_current_player(request)
        try:
            data = json.loads(request.body or b'{}')
            if not isinstance(data, dict):
                raise ValueError
            numbers = {key: int(data.get(key, default)) for key, default in
                       (('seats', 4), ('packs', 3), ('pick_seconds', 60), ('best_of', 3))}
        except (ValueError, TypeError):
            return JsonResponse({'error': 'Não entendi as opções do draft. Recarregue a página.'}, status=400)
        if data.get('mode') == 'sealed':          # o selado tem as proprias quantidades
            sealed_packs = numbers['packs'] if numbers['packs'] in service.SEALED_CHOICES else service.SEALED_PACKS
            numbers['packs'] = PACK_CHOICES[0]
        if numbers['seats'] not in SEAT_CHOICES or numbers['packs'] not in WIDE_CHOICES or numbers['best_of'] not in (1, 3) \
                or numbers['pick_seconds'] not in [choice['value'] for choice in TIME_CHOICES]:
            return JsonResponse({'error': 'Alguma opção do draft não vale. Recarregue a página.'}, status=400)
        if data.get('mode') == 'sealed':
            numbers['packs'] = sealed_packs
        config = data.get('config')
        name = ' '.join(str(data.get('name') or '').split())[:60] or f'Draft de {player.nickname}'
        try:
            event = service.create_event(
                player, name=name, kind=str(data.get('kind') or ''), config=config if isinstance(config, dict) else {},
                fill_bots=data.get('fill_bots', True) is not False, bot_level=str(data.get('bot_level') or 'bom'),
                mode=str(data.get('mode') or 'draft'), test=data.get('test') is True, **numbers)
        except ValueError as error:
            return JsonResponse({'error': str(error)}, status=400)
        return JsonResponse({'url': reverse('draft_room', args=[event.id])})


class DraftRoomView(View):
    def get(self, request, event_id):
        event = get_object_or_404(DraftEvent, id=event_id)
        player = get_current_player(request)
        response = render(request, 'draft/room.html', {
            'active_page': 'draft', 'event': event,
            'boot': {'id': str(event.id), 'player': str(player.id), 'state': service.state_for(event, player)},
        })
        # Voltar pelo navegador tem de pedir o estado de agora, nao mostrar um pacote que ja passou
        response['Cache-Control'] = 'no-store'
        return response


class DraftRecordView(View):
    """Pagina guardada. record_for so abre as escolhas dos outros depois que o torneio acaba."""

    def get(self, request, event_id):
        event = get_object_or_404(DraftEvent, id=event_id)
        if event.status in (DraftEvent.WAITING, DraftEvent.CANCELLED):
            return redirect('draft_room', event_id=event.id)
        player = get_current_player(request)
        record = service.record_for(event, player)
        record['mine'] = next((seat['position'] for seat in record['seats'] if str(seat['player_id']) == str(player.id)), None)
        response = render(request, 'draft/record.html', {
            'active_page': 'draft', 'event': event, 'record': record, 'head': record['event'], 'kind_line': _line(event, record['event']),
            'icon_name': KIND_ICONS.get(event.kind, 'cards-three'), 'can_erase': service.can_erase(event, player), 'test_hours': service.TEST_HOURS,
        })
        response['Cache-Control'] = 'no-store'
        return response


class DraftEraseView(View):
    def post(self, request, event_id):
        event = DraftEvent.objects.filter(id=event_id).first()
        if event is not None:             # segundo toque: ja apagou, so volta para a lista
            try:
                service.erase(event, get_current_player(request))
                messages.success(request, 'Draft apagado.')
            except service.DraftError as problem:
                messages.error(request, str(problem))
                return redirect('draft_record', event_id=event_id)
        return redirect('draft_home')


class DraftDecksView(View):
    """Os decks que ficaram dos drafts desta pessoa."""

    def get(self, request):
        player = get_current_player(request)
        return render(request, 'draft/decks.html', {
            'active_page': 'draft_decks', 'decks': meus.decks_of(player), 'friendly': meus.open_friendly(player)})


class DraftDeckPlayView(View):
    """Abre (ou encerra) um amistoso com um deck de draft."""

    def post(self, request):
        player = get_current_player(request)
        try:
            data = json.loads(request.body or b'{}')
            if not isinstance(data, dict):
                raise ValueError
            if data.get('close'):
                meus.close_friendly(player)
                return JsonResponse({'url': reverse('draft_decks')})
            deck = uuid.UUID(str(data.get('deck')))
        except (ValueError, TypeError):
            return JsonResponse({'error': 'Não entendi qual deck. Recarregue a página.'}, status=400)
        try:
            return JsonResponse({'url': meus.play_bot(player, deck)})
        except service.DraftError as problem:
            return JsonResponse({'error': str(problem)}, status=400)
