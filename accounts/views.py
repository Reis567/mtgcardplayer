import hmac
import re
import time
import uuid

from django.conf import settings
from django.db.models import Count
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.http import url_has_allowed_host_and_scheme
from django.views import View

from .models import PlayerProfile
from .photos import MAX_UPLOAD_BYTES, process_photo

ACCESS_SESSION_KEY = 'table_access'
PLAYER_SESSION_KEY = 'player_id'
# Perfis com senha ja destravados neste aparelho (nao pede de novo a cada troca)
UNLOCKED_SESSION_KEY = 'pin_ok'

# Senha do perfil: curta de proposito (e uma mesa de amigos), por isso o limite de tentativas.
_PIN = re.compile(r'[0-9]{4,8}')
PIN_MAX_TRIES = 5
PIN_LOCK_SECONDS = 300
# perfil -> [tentativas erradas seguidas, travado ate]. Processo unico: memoria basta.
_pin_tries = {}


def pin_locked_for(profile_id):
    """Segundos que faltam para aceitar nova tentativa de senha neste perfil (0 = liberado)."""
    entry = _pin_tries.get(str(profile_id))
    if not entry:
        return 0
    left = int(entry[1] - time.time())
    if left <= 0 and entry[0] >= PIN_MAX_TRIES:
        _pin_tries.pop(str(profile_id), None)
        return 0
    return max(0, left)


def pin_failed(profile_id):
    entry = _pin_tries.setdefault(str(profile_id), [0, 0])
    entry[0] += 1
    if entry[0] >= PIN_MAX_TRIES:
        entry[1] = time.time() + PIN_LOCK_SECONDS
    return max(0, PIN_MAX_TRIES - entry[0])


def is_unlocked(request, profile):
    return not profile.has_pin or str(profile.id) in (request.session.get(UNLOCKED_SESSION_KEY) or [])


def mark_unlocked(request, profile):
    unlocked = [x for x in (request.session.get(UNLOCKED_SESSION_KEY) or []) if x != str(profile.id)]
    request.session[UNLOCKED_SESSION_KEY] = (unlocked + [str(profile.id)])[-20:]

# O nome aparece na tela dos outros jogadores: sem caracteres de HTML/JS
_NAME_UNSAFE = re.compile(r'[<>&"\'`\\\x00-\x1f\x7f]')
_COLOR = re.compile(r'#[0-9a-fA-F]{6}')

PROFILE_COLORS = [
    '#f59e0b', '#ef4444', '#ec4899', '#8b5cf6', '#6366f1',
    '#3b82f6', '#14b8a6', '#22c55e', '#84cc16', '#c9a24b',
]


def parse_uuid(value):
    """UUID vindo do navegador, ou None se nao for um UUID."""
    try:
        return uuid.UUID(str(value))
    except (ValueError, AttributeError, TypeError):
        return None


def has_table_access(request):
    return bool(request.session.get(ACCESS_SESSION_KEY))


def get_current_player(request):
    """Perfil escolhido nesta sessao, ou None."""
    player_id = parse_uuid(request.session.get(PLAYER_SESSION_KEY))
    if not player_id:
        return None
    return PlayerProfile.people().filter(id=player_id).first()


def get_tab_id(request):
    """Antes havia um jogador por aba (?tab=). Hoje o perfil e o da sessao."""
    return None


def _safe_next(request, fallback):
    target = request.POST.get('next') or request.GET.get('next') or ''
    if target and url_has_allowed_host_and_scheme(target, allowed_hosts={request.get_host()},
                                                  require_https=request.is_secure()):
        return target
    return fallback


def _select_profile(request, profile):
    # Remove chaves do esquema antigo (auth_<aba>, player_<aba>)
    for key in [k for k in request.session.keys() if k.startswith(('auth_', 'player_'))]:
        del request.session[key]
    request.session[PLAYER_SESSION_KEY] = str(profile.id)
    profile.is_online = True
    profile.save(update_fields=['is_online', 'last_seen'])


class HomeView(View):
    """A raiz leva para onde o jogador precisa estar."""

    def get(self, request):
        if not has_table_access(request):
            return redirect('login')
        if not get_current_player(request):
            return redirect('profiles')
        return redirect('lobby_list')


class AccessView(View):
    """Codigo da mesa: pedido uma vez por dispositivo."""

    def get(self, request):
        if has_table_access(request):
            return redirect('profiles')
        return render(request, 'accounts/access.html', {'next': request.GET.get('next', '')})

    def post(self, request):
        code = request.POST.get('code', '').strip()
        if hmac.compare_digest(code.encode(), settings.MTG_ACCESS_CODE.encode()):
            request.session[ACCESS_SESSION_KEY] = True
            return redirect(_safe_next(request, '/perfis/'))
        return render(request, 'accounts/access.html', {
            'error': 'Código incorreto',
            'next': request.POST.get('next', ''),
        })


class ProfilePickerView(View):
    """Quem vai jogar? Escolha pelo rosto, sem digitar nada."""

    def get(self, request):
        if not has_table_access(request):
            return redirect('login')
        profiles = PlayerProfile.people().annotate(deck_count=Count('decks'))
        return render(request, 'accounts/profiles.html', {
            'profiles': profiles,
            'current': get_current_player(request),
            'next': request.GET.get('next', ''),
        })

    def post(self, request):
        if not has_table_access(request):
            return redirect('login')
        profile = get_object_or_404(PlayerProfile.people(), id=parse_uuid(request.POST.get('profile_id')))
        if not is_unlocked(request, profile):
            error = None
            wait = pin_locked_for(profile.id)
            pin = request.POST.get('pin')
            if wait:
                error = 'Muitas tentativas. Espere %d min para tentar de novo.' % max(1, round(wait / 60))
            elif pin is not None:
                if profile.check_pin(pin.strip()):
                    _pin_tries.pop(str(profile.id), None)
                    mark_unlocked(request, profile)
                else:
                    left = pin_failed(profile.id)
                    error = ('Senha incorreta. Mais %d tentativa%s.' % (left, '' if left == 1 else 's')) if left \
                        else 'Muitas tentativas. Espere %d min para tentar de novo.' % (PIN_LOCK_SECONDS // 60)
            if not is_unlocked(request, profile):
                return render(request, 'accounts/pin.html', {
                    'profile': profile, 'error': error, 'locked': bool(pin_locked_for(profile.id)),
                    'next': request.POST.get('next', ''),
                }, status=403 if error else 200)
        _select_profile(request, profile)
        return redirect(_safe_next(request, '/lobby/'))


class ProfileFormView(View):
    """Criar um perfil novo ou editar o perfil em uso."""
    editing = False

    def _context(self, request, profile, error=None, values=None):
        values = values or {}
        return {
            'editing': self.editing,
            'profile': profile,
            'colors': PROFILE_COLORS,
            'name': values.get('name', profile.nickname if profile else ''),
            'color': values.get('color', profile.avatar_color if profile else PROFILE_COLORS[0]),
            'error': error,
            'has_pin': bool(profile and profile.has_pin),
        }

    def _target(self, request):
        if not has_table_access(request):
            return None, redirect('login')
        if not self.editing:
            return None, None
        profile = get_current_player(request)
        if not profile:
            return None, redirect('profiles')
        return profile, None

    def get(self, request):
        profile, response = self._target(request)
        if response:
            return response
        return render(request, 'accounts/profile_form.html', self._context(request, profile))

    def post(self, request):
        profile, response = self._target(request)
        if response:
            return response

        name = _NAME_UNSAFE.sub('', request.POST.get('name', '')).strip()[:30]
        color = request.POST.get('color', '')
        if not _COLOR.fullmatch(color):
            color = PROFILE_COLORS[0]
        values = {'name': name, 'color': color}

        if not name:
            return render(request, 'accounts/profile_form.html',
                          self._context(request, profile, 'Digite um nome', values))

        same_name = PlayerProfile.objects.filter(nickname__iexact=name)
        if profile:
            same_name = same_name.exclude(pk=profile.pk)
        if same_name.exists():
            return render(request, 'accounts/profile_form.html',
                          self._context(request, profile, 'Já existe um perfil com esse nome', values))

        # Senha do perfil: em branco mantem como esta; "remover" abre o perfil de novo
        new_pin = request.POST.get('pin', '').strip()
        if new_pin and not _PIN.fullmatch(new_pin):
            return render(request, 'accounts/profile_form.html',
                          self._context(request, profile, 'A senha do perfil tem de 4 a 8 números', values))

        photo = request.FILES.get('photo')
        processed = None
        if photo:
            if photo.size > MAX_UPLOAD_BYTES:
                return render(request, 'accounts/profile_form.html',
                              self._context(request, profile, 'A foto passa de 8 MB', values))
            try:
                processed = process_photo(photo)
            except ValueError:
                return render(request, 'accounts/profile_form.html',
                              self._context(request, profile, 'Não consegui ler essa imagem', values))

        if profile is None:
            profile = PlayerProfile()
        profile.nickname = name
        profile.avatar_color = color
        if not profile.slug:
            profile.slug = PlayerProfile.unique_slug(name, exclude_pk=profile.pk)
        if processed:
            if profile.photo:
                profile.photo.delete(save=False)
            profile.photo.save(f'{profile.slug}.jpg', processed, save=False)
        elif request.POST.get('remove_photo') == '1' and profile.photo:
            profile.photo.delete(save=False)
        if new_pin:
            profile.set_pin(new_pin)
        elif request.POST.get('remove_pin') == '1':
            profile.set_pin('')
        profile.save()
        if profile.has_pin:
            mark_unlocked(request, profile)

        if not self.editing:
            _select_profile(request, profile)
            return redirect('lobby_list')
        return redirect('profile_detail', slug=profile.slug)


class ProfileCreateView(ProfileFormView):
    editing = False


class ProfileEditView(ProfileFormView):
    editing = True


HISTORY_PAGE = 15
HISTORY_FILTERS = [('', 'Todas'), ('won', 'Vitórias'), ('lost', 'Derrotas'), ('none', 'Sem resultado')]


class ProfileDetailView(View):
    """Pagina do jogador: numeros, decks, adversarios e historico de partidas."""

    def get(self, request, slug):
        if not has_table_access(request):
            return redirect('login')
        from django.core.paginator import Paginator
        from decks.models import Deck
        from game.insights import player_insights
        from game.stats import player_history

        profile = get_object_or_404(PlayerProfile, slug=slug)
        current = get_current_player(request)
        if profile.is_bot:
            # PAGINAS: bot nao e jogador: nada de historico, decks ou numeros. Uma pagina curta
            # dizendo o que ele e, para o endereco (digitado ou vindo de um link) nao dar erro.
            from engine.bot import LEVEL_NAMES, LEVEL_NOTES
            return render(request, 'accounts/profile_bot.html', {
                'profile': profile,
                'level_name': LEVEL_NAMES.get(profile.bot_level, ''),
                'level_note': LEVEL_NOTES.get(profile.bot_level, ''),
                'can_play': bool(current),
                'active_page': 'lobby',
            })
        history = player_history(profile)
        # PAGINAS: partida contra a maquina em aberto so aparece no perfil de quem joga nela, e
        # num grupo a parte: nao entra na lista nem no numero de "em andamento" das mesas
        solo_live = [seat for seat in history['live'] if seat.game.kind == 'solo']
        history['live'] = [seat for seat in history['live'] if seat.game.kind != 'solo']
        history['solo_live'] = solo_live if current and current.pk == profile.pk else []
        insights = player_insights(profile, history)
        self._card_links(insights.get('cards') or [], history['seats'])
        trend = insights.get('trend') or []
        if trend:
            # Grafico de 300 x 80: x pela ordem das partidas, y pelo aproveitamento acumulado
            step = 300 / max(len(trend) - 1, 1)
            insights['trend_path'] = ' '.join(
                f'{"M" if index == 0 else "L"}{index * step:.1f} {80 - rate * .8:.1f}'
                for index, (_game, rate) in enumerate(trend))
            insights['trend_last'] = trend[-1][1]
            insights['trend_expected'] = f'{80 - insights["expected"] * .8:.1f}'
            insights['trend_end'] = f'{80 - trend[-1][1] * .8:.1f}'

        # Encerrar e voltar so aparecem para quem esta na partida
        for seat in history['live']:
            seat.can_close = bool(current) and (
                current.pk == profile.pk or any(other.pk == current.pk for other in seat.others))

        result = request.GET.get('resultado', '')
        if result not in ('won', 'lost', 'none'):
            result = ''
        past = [seat for seat in history['seats'] if seat.result != 'live' and (not result or seat.result == result)]
        page = Paginator(past, HISTORY_PAGE).get_page(request.GET.get('pagina'))

        # PAGINAS: "Tirar do historico" so para quem jogou aquela partida; no proprio perfil,
        # as partidas ja tiradas (ainda nao apagadas) e o aviso com "Desfazer" da que acabou de sair
        from game.history import KEEP_HOURS, removed_games
        from game.views import pop_history_notice
        for seat in page.object_list:
            seat.can_remove = bool(current) and (
                current.pk == profile.pk or any(other.pk == current.pk for other in seat.others))
        is_me = bool(current and current.pk == profile.pk)
        history_notice = pop_history_notice(request, current) if is_me else None
        # So consulta as tiradas quando ha partida de teste encerrada deste jogador (raro)
        removed = removed_games(profile) if is_me and history['off_record'] else []

        decks = Deck.visible().filter(owner=profile).select_related('commander', 'partner_commander')
        totals = history['totals']
        return render(request, 'accounts/profile_detail.html', {
            'profile': profile,
            'history': history,
            'insights': insights,
            'totals': totals,
            'finished_total': totals['games'] - totals['live'],
            'decks': decks,
            'page': page,
            'result': result,
            'filters': [(key, label, totals[key] if key else totals['games'] - totals['live'])
                        for key, label in HISTORY_FILTERS],
            'is_me': is_me,
            'history_notice': history_notice,
            'removed': removed,
            'keep_hours': KEEP_HOURS,
            'active_page': 'profile',
        })


    @staticmethod
    def _card_links(cards, seats):
        """Imagem e pagina das cartas mais jogadas, tiradas das listas dos decks usados."""
        if not cards:
            return
        from decks.models import DeckCard
        from game.insights import is_land
        found, lands = {}, set()
        for seat in seats:
            for card in (seat.deck.commander, seat.deck.partner_commander):
                if card:
                    found.setdefault(card.name, (card.id, card.image_normal))
        for name, card_id, image, type_line in DeckCard.objects.filter(
                deck_id__in={seat.deck_id for seat in seats}, card__name__in=[card['name'] for card in cards],
        ).values_list('card__name', 'card_id', 'card__image_normal', 'card__type_line'):
            if is_land(type_line):
                lands.add(name)
            found.setdefault(name, (card_id, image))
        # Terreno que entrou por outra fileira da mesa nao e "carta jogada"
        cards[:] = [card for card in cards if card['name'] not in lands][:8]
        for card in cards:
            card['id'], card['image'] = found.get(card['name'], (None, ''))


class GroupView(View):
    """Visao do grupo: ranking, comandantes e cores mais jogados e recordes."""

    def get(self, request):
        if not has_table_access(request):
            return redirect('login')
        from game.insights import clock, group_overview
        from game.stats import format_duration
        from lobby.models import Lobby

        overview = group_overview()
        records = overview['records']
        names = dict(Lobby.objects.filter(game_id__in={entry['game'].id for entry in records.values()})
                     .values_list('game_id', 'name'))

        def line(key, icon, label, value, detail=''):
            entry = records.get(key)
            if not entry:
                return None
            seat = entry.get('seat')
            return {'icon': icon, 'label': label, 'value': value(entry), 'detail': detail(entry) if detail else '',
                    'player': seat.player if seat else None, 'game': entry['game'],
                    'table': names.get(entry['game'].id) or 'Partida'}

        # Com uma partida so, "mais longa" e "mais turnos" repetem o que ja esta no topo da pagina
        several = overview['counts']['done'] > 1
        record_rows = [row for row in (
            several and line('long', 'hourglass', 'Partida mais longa', lambda e: format_duration(e['amount']),
                             lambda e: f'{e["game"].turn_number} turnos'),
            several and line('turns', 'arrows-clockwise', 'Mais turnos', lambda e: f'{e["amount"]} turnos'),
            line('turn', 'timer', 'Turno mais demorado', lambda e: clock(e['amount']), lambda e: f'turno {e["turn"]}'),
            line('life', 'heart', 'Maior vida', lambda e: f'{e["amount"]} de vida'),
            line('drop', 'heart-break', 'Maior queda de vida de uma vez', lambda e: f'{e["amount"]} de vida',
                 lambda e: f'de {e["swing"]["before"]} para {e["swing"]["after"]}, no turno {e["swing"]["turn"]}'),
            line('field', 'cards', 'Mais cartas postas no campo', lambda e: f'{e["amount"]} cartas'),
            line('tokens', 'circles-three', 'Mais fichas criadas', lambda e: f'{e["amount"]} fichas'),
        ) if row]

        return render(request, 'accounts/group.html', {
            'overview': overview,
            'records': record_rows,
            'me': get_current_player(request),
            'active_page': 'group',
        })


class LogoutView(View):
    """Trocar de jogador (mantem o acesso a mesa) ou sair de vez (?all=1)."""

    def get(self, request):
        player = get_current_player(request)
        if player:
            player.is_online = False
            player.save(update_fields=['is_online', 'last_seen'])

        if request.GET.get('all') == '1':
            request.session.flush()
            return redirect('login')

        request.session.pop(PLAYER_SESSION_KEY, None)
        return redirect('profiles')


class LegacyProfileView(View):
    """/profile/ era a tela de digitar apelido."""

    def get(self, request):
        return redirect('profiles')
