from datetime import timedelta
from urllib.parse import urlsplit

from django.conf import settings
from django.contrib import messages
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views import View

from accounts.views import get_current_player, parse_uuid

from . import calendario, horario, service
from .models import Answer, Night


def link_to(request, night):
    """Endereco inteiro da noite. Atras do proxy a porta pode sumir do Host: vale a origem publicada nas configuracoes."""
    path = reverse('night', args=[night.pk])
    host = request.get_host().split(':')[0]
    for origin in settings.CSRF_TRUSTED_ORIGINS:
        if urlsplit(origin).hostname == host:
            return origin.rstrip('/') + path
    return request.build_absolute_uri(path)


def draft_choices():
    """Tipos de draft que cabem no formulario da noite, e as colecoes. Catalogo ainda por montar: nada."""
    from draft import boosters
    options = boosters.options()
    if not options['ready']:
        return [], []
    names = {row['kind']: row['label'] for row in options['kinds']}
    return [(kind, names[kind]) for kind in service.DRAFT_KINDS if kind in names], options['sets']


class NightsView(View):
    """Marcar uma noite, com as que ja estao marcadas embaixo."""

    def _page(self, request, player, form=None, error='', status=200):
        now = timezone.now()
        tomorrow = horario.local(now + timedelta(days=1)).date().isoformat()
        kinds, sets = draft_choices()
        return render(request, 'noite/nights.html', {
            'nights': [service.dress(night, player, now) for night in service.upcoming(now)],
            'form': form or {'kind': 'commander', 'day': tomorrow, 'hour': '21:00', 'seats': '4', 'draft_kind': 'general'},
            'today': horario.local(now).date().isoformat(), 'draft_kinds': kinds, 'draft_sets': sets, 'error': error,
            'answers': Answer.CHOICES, 'active_page': 'lobby',
        }, status=status)

    def get(self, request):
        return self._page(request, get_current_player(request))

    def post(self, request):
        player = get_current_player(request)
        form = {key: request.POST.get(key, '') for key in ('kind', 'day', 'hour', 'seats', 'note', 'draft_kind', 'draft_set')}
        try:
            night = service.create(player, form['kind'], horario.ler(form['day'], form['hour']), form['seats'], note=form['note'],
                                   draft_kind=form['draft_kind'], draft_set=form['draft_set'])
        except service.NightError as problem:
            return self._page(request, player, form, str(problem), status=400)
        return redirect('night', night_id=night.pk)


class NightView(View):
    """A noite: quem vai, a minha resposta e o deck, e o que quem marcou pode fazer."""

    def get(self, request, night_id):
        player = get_current_player(request)
        night = get_object_or_404(Night.objects.select_related('host', 'lobby', 'draft'), pk=night_id)
        service.dress(night, player)
        link = link_to(request, night)
        decks = []
        if night.kind == Night.COMMANDER and night.can_answer:
            from lobby.views import decks_for
            decks = list(decks_for(player))
        here = horario.local(night.starts_at)
        return render(request, 'noite/night.html', {
            'night': night, 'link': link, 'invite': service.invite_text(night, link), 'reminder': service.reminder_text(night, link),
            'my_decks': [deck for deck in decks if deck.owner_id == player.id],
            'group_decks': [deck for deck in decks if deck.owner_id != player.id],
            'day': here.date().isoformat(), 'hour': here.strftime('%H:%M'),
            'today': horario.local(timezone.now()).date().isoformat(),
            'seat_choices': range(service.SEATS[night.kind][0], service.SEATS[night.kind][1] + 1),
            'answers': Answer.CHOICES, 'active_page': 'lobby',
        })


class CardView(View):
    """So o cartao do inicio, para a pagina se atualizar sozinha quando alguem responde ou a hora chega."""

    def get(self, request):
        player = get_current_player(request)
        response = render(request, 'noite/_home.html', {'noite': service.home(player), 'answers': Answer.CHOICES, 'player': player})
        response['Cache-Control'] = 'no-store'
        return response


class _Action(View):
    """Pedido por formulario: faz, avisa o que nao valeu e volta para de onde veio."""

    def get(self, request, night_id):
        return redirect('night', night_id=night_id)

    def back(self, request, night_id):
        return redirect('lobby_list') if request.POST.get('from') == 'home' else redirect('night', night_id=night_id)

    def post(self, request, night_id):
        try:
            return self.act(request, night_id, get_current_player(request)) or self.back(request, night_id)
        except service.NightError as problem:
            messages.error(request, str(problem))
            return self.back(request, night_id)


class AnswerView(_Action):
    def act(self, request, night_id, player):
        deck_id = request.POST.get('deck_id')
        if deck_id:
            deck_id = parse_uuid(deck_id)
            if deck_id is None:
                raise service.NightError('Esse deck não está mais disponível. Escolha outro.')
        row = service.answer(night_id, player, request.POST.get('choice'), deck_id)
        if row.choice == Answer.YES and row.night.kind == Night.COMMANDER and not service.usable_deck(row):
            return redirect(reverse('night', args=[night_id]) + '#deck')      # falta so o deck
        return None


class EnterView(_Action):
    def act(self, request, night_id, player):
        where, room_id = service.enter(night_id, player)
        return redirect('lobby_detail', lobby_id=room_id) if where == 'lobby' else redirect('draft_room', event_id=room_id)


class UpdateView(_Action):
    def act(self, request, night_id, player):
        _, moved = service.update(night_id, player, horario.ler(request.POST.get('day'), request.POST.get('hour')),
                                  request.POST.get('seats'), request.POST.get('note'))
        messages.success(request, 'Horário mudado. Copie o convite e avise o grupo.' if moved else 'Noite atualizada.')


class CancelView(_Action):
    def act(self, request, night_id, player):
        service.cancel(night_id, player)
        messages.success(request, 'Noite cancelada.')


class SeenView(_Action):
    def act(self, request, night_id, player):
        Answer.objects.filter(night_id=night_id, player=player, night__cancelled_at__isnull=False).update(saw_cancel=True)


class CalendarView(View):
    def get(self, request, night_id):
        night = get_object_or_404(Night, pk=night_id)
        response = HttpResponse(calendario.arquivo(night, link_to(request, night), timezone.now()),
                                content_type='text/calendar; charset=utf-8')
        response['Content-Disposition'] = 'attachment; filename="noite-%s.ics"' % horario.local(night.starts_at).strftime('%d-%m')
        return response
