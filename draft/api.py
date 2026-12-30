"""DRAFT: as acoes da mesa, iguais por WebSocket e por HTTP. Quem age e sempre o perfil da sessao."""
import json
import logging

from django.db import OperationalError
from django.http import JsonResponse
from django.views.decorators.http import require_GET, require_POST

from accounts.models import PlayerProfile
from accounts.views import get_current_player

from . import boosters, live, service
from .models import DraftEvent

log = logging.getLogger('draft')


def exists(event_id):
    return DraftEvent.objects.filter(pk=event_id).exists()


def _player(player_id):
    return PlayerProfile.people().filter(pk=player_id).first() if player_id else None


def came_back(event_id, player_id):
    player = _player(player_id)
    if player:
        service.reconnected(event_id, player)


def state_of(event_id, player_id):
    try:
        return service.state_for(event_id, _player(player_id))
    except DraftEvent.DoesNotExist:
        return None


def _number(value):
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _seat(event, player):
    seat = service.seat_of(event, player)
    if seat is None:
        raise service.DraftError('Você não está neste draft.', 'forbidden')
    return seat


ACTIONS = {
    'start': lambda event, player, data: service.start(event, player),
    'join': lambda event, player, data: service.join(event, player),
    'leave': lambda event, player, data: service.leave(event, player),
    'cancel': lambda event, player, data: service.cancel(event, player),
    'fill_bots': lambda event, player, data: service.set_fill_bots(event, player, data.get('value')),
    'configure': lambda event, player, data: service.configure(event, player, data),
    'select': lambda event, player, data: service.select(_seat(event, player), data.get('token')),
    'pick': lambda event, player, data: service.pick(_seat(event, player), data.get('token'), _number(data.get('pack')), _number(data.get('pick'))),
    'take': lambda event, player, data: service.take_pile(_seat(event, player), _number(data.get('pile')), _number(data.get('number'))),
    'wake': lambda event, player, data: service.wake(_seat(event, player)),
    'build': lambda event, player, data: service.save_build(_seat(event, player), data.get('main'), data.get('basics'), data.get('rev'), data.get('commander')),
    'auto_build': lambda event, player, data: service.auto_build(_seat(event, player), data.get('colors'), data.get('commander') or ''),
    'complete': lambda event, player, data: service.complete_build(_seat(event, player)),
    'pause': lambda event, player, data: service.pause(event, player, data.get('value', True) is not False),
    'nudge': lambda event, player, data: service.nudge(event, player, _number(data.get('position'))),
    'push': lambda event, player, data: service.push_seat(event, player, _number(data.get('position'))),
    'again': lambda event, player, data: service.again(event, player),
    'hint': lambda event, player, data: service.hint(_seat(event, player)),
    'gift': lambda event, player, data: service.give(_seat(event, player), data.get('token')),
    'swap_seen': lambda event, player, data: service.swap_seen(_seat(event, player)),
    'advice': lambda event, player, data: service.advice(_seat(event, player)),
    'halves': lambda event, player, data: service.choose_halves(_seat(event, player), data.get('chosen')),
    'ready': lambda event, player, data: service.set_ready(_seat(event, player), data.get('ready', True) is not False),
}


def act(event_id, player_id, data):
    """{'ok', 'error', 'code'}. Nunca levanta: pedido ruim vira aviso."""
    action = ACTIONS.get(data.get('type') if isinstance(data.get('type'), str) else None)
    if action is None:
        return {'ok': False, 'error': 'Ação desconhecida.', 'code': 'invalid'}
    try:
        event = DraftEvent.objects.filter(pk=event_id).first()
        player = _player(player_id)
        if event is None:
            raise service.DraftError('Este draft não existe mais.', 'gone')
        if player is None:
            raise service.DraftError('Sessão expirada. Recarregue a página.', 'login')
        answer = action(event, player, data)
    except service.DraftError as problem:
        return {'ok': False, 'error': str(problem), 'code': problem.code}
    except OperationalError:
        log.exception('banco ocupado no draft %s', event_id)
        return {'ok': False, 'error': 'O servidor está ocupado. Tente de novo.', 'code': 'busy'}
    except Exception:   # noqa: BLE001
        log.exception('acao %s no draft %s', data.get('type'), event_id)
        return {'ok': False, 'error': 'Não deu certo. Recarregue a página e tente de novo.', 'code': 'server'}
    return {'ok': True, 'error': '', 'code': '', 'data': answer if isinstance(answer, dict) else None}


@require_GET
def options_view(request):
    return JsonResponse(boosters.options())


@require_GET
def state_view(request, event_id):
    player = get_current_player(request)
    # So conta como presenca (e so move o relogio) o pedido de uma tela sem canal ao vivo
    if player and request.GET.get('vivo') == '1':
        live.seen(event_id, player.pk)
        if not live.has_clock(event_id):
            try:
                service.tick(event_id)
            except (service.DraftError, OperationalError):
                log.warning('relogio por HTTP do draft %s', event_id)
    state = state_of(event_id, player.pk if player else None)
    if state is None:
        return JsonResponse({'error': 'Este draft não existe mais.'}, status=404)
    return JsonResponse(state)


@require_POST
def action_view(request, event_id):
    try:
        data = json.loads(request.body or b'{}')
    except ValueError:
        data = None
    if not isinstance(data, dict):
        return JsonResponse({'ok': False, 'error': 'Pedido inválido.', 'code': 'invalid'}, status=400)
    player = get_current_player(request)
    player_id = player.pk if player else None
    result = act(event_id, player_id, data)
    result['state'] = state_of(event_id, player_id)
    return JsonResponse(result, status=200 if result['ok'] else 404 if result['code'] == 'gone' else 409)
