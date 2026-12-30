"""NOITE: as regras da noite combinada. Quem muda uma Night ou uma Answer passa por aqui.

Fases de uma noite:
    marcada     ainda falta mais de OPEN_BEFORE para a hora
    hora        ja da para abrir a sala (ate KEEP_AFTER depois do horario)
    aberta      a sala (ou o draft) esta esperando gente
    comecou     a partida (ou o draft) ja esta andando ou ja acabou
    passou      o horario ficou para tras e ninguem abriu
    cancelada
Ninguem que faltou trava a mesa: o lugar de quem confirmou entra como `reserved` (lobby.models.LobbyPlayer),
que nao conta para o "todos prontos" e sai quando a partida comeca.
"""
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from accounts.models import PlayerProfile
from decks.models import Deck

from . import horario
from .models import Answer, Night

OPEN_BEFORE = timedelta(hours=1)
KEEP_AFTER = timedelta(hours=6)
MAX_AHEAD = timedelta(days=365)
ACTIVE = timedelta(days=90)
SHOWN = 12                  # nomes de quem falta responder que cabem na tela e no lembrete
MAX_OPEN = 10               # noites em pe por pessoa
SEATS = {Night.COMMANDER: (2, 6), Night.DRAFT: (2, 8)}
DRAFT_KINDS = ('general', 'pauper', 'cube', 'set')      # ano e tribos pedem a tela propria do draft


class NightError(ValueError):
    """Pedido que nao vale; o texto e para o jogador."""


# ---------------------------------------------------------------- ler
def phase(night, now=None):
    now = now or timezone.now()
    if night.cancelled_at:
        return 'cancelada'
    room = night.lobby
    if room is not None:
        return 'aberta' if room.status in ('waiting', 'ready') and not room.game_id else 'comecou'
    event = night.draft
    if event is not None and event.status != event.CANCELLED:
        return 'aberta' if event.status == event.WAITING else 'comecou'
    if now > night.starts_at + KEEP_AFTER:
        return 'passou'
    return 'hora' if now >= night.starts_at - OPEN_BEFORE else 'marcada'


def fresh(night, answer):
    """A resposta vale para o horario de agora?"""
    return answer is not None and answer.answered_at >= night.asked_at


def group(now=None):
    """Quem e chamado a responder: o grupo e quem jogou com ele ha pouco, sem perfil que nunca sentou ou que sumiu."""
    from django.db.models import Exists, OuterRef, Q
    from game.models import GamePlayer
    played = GamePlayer.objects.counted().filter(
        player=OuterRef('pk'), game__created_at__gte=(now or timezone.now()) - ACTIVE)
    return PlayerProfile.people().filter(Q(is_preset=True) | Exists(played))


def upcoming(now=None):
    """Noites que ainda interessam (nem canceladas, nem comecadas, nem passadas), da mais proxima para a mais distante."""
    now = now or timezone.now()
    nights = Night.objects.filter(cancelled_at=None, starts_at__gte=now - KEEP_AFTER).select_related('host', 'lobby', 'draft')
    return [night for night in nights if phase(night, now) in ('marcada', 'hora', 'aberta')]


def dress(night, player, now=None):
    """Prepara a noite para a tela: quem vai, quem falta responder e o que este jogador pode fazer."""
    now = now or timezone.now()
    answers = [row for row in night.answers.select_related('player', 'deck__commander') if row.player.listed]
    night.phase = phase(night, now)
    night.when = horario.quando(night.starts_at, now)
    night.when_full = horario.quando(night.starts_at)
    night.when_before = horario.quando(night.moved_from) if night.moved_from else ''
    current = [row for row in answers if fresh(night, row)]
    going = [row for row in current if row.choice == Answer.YES]
    night.going, night.queue = going[:night.seats], going[night.seats:]
    night.maybe = [row for row in current if row.choice == Answer.MAYBE]
    night.out = [row for row in current if row.choice == Answer.NO]
    night.stale = [row for row in answers if not fresh(night, row)]        # responderam para o horario antigo
    known = {row.player_id for row in answers}
    night.silent = list(group(now).exclude(id__in=known).order_by('nickname'))
    night.missing = [row.player for row in night.stale] + night.silent
    night.missing_names = _names(night.missing)
    night.free = max(0, night.seats - len(going))
    night.mine = next((row for row in answers if row.player_id == player.id), None)
    night.my_choice = night.mine.choice if fresh(night, night.mine) else ''
    night.must_confirm = night.mine is not None and not night.my_choice
    night.in_queue = any(row.player_id == player.id for row in night.queue)
    my_deck = night.mine.deck if night.mine else None
    night.my_deck = my_deck if my_deck and my_deck.is_valid and not my_deck.is_archived else None
    night.is_host = night.host_id == player.id
    night.can_answer = night.phase in ('marcada', 'hora', 'aberta')
    night.can_open = night.phase == 'hora' and night.my_choice == Answer.YES
    night.label = night.draft_setup.get('label') or ''
    night.opens_in = max(0, int((night.starts_at - OPEN_BEFORE - now).total_seconds()))
    return night


def home(player, now=None):
    """O que o inicio mostra: {'night': a proxima ou None, 'more': quantas outras, 'cancelled': [avisos]}."""
    now = now or timezone.now()
    nights = upcoming(now)
    gone = Answer.objects.filter(
        player=player, saw_cancel=False, choice__in=(Answer.YES, Answer.MAYBE), night__cancelled_at__isnull=False,
        night__starts_at__gte=now).exclude(night__host=player).select_related('night__host').order_by('night__starts_at')
    cancelled = [row.night for row in gone[:3]]
    for night in cancelled:
        night.when = horario.quando(night.starts_at, now)
    return {'night': dress(nights[0], player, now) if nights else None, 'more': len(nights) - 1, 'cancelled': cancelled}


# ---------------------------------------------------------------- textos para mandar no grupo
def _names(people):
    names = [person.nickname for person in people]
    if len(names) > SHOWN:
        names = names[:SHOWN] + ['mais %d' % (len(names) - SHOWN)]
    return ' e '.join([', '.join(names[:-1]), names[-1]]) if len(names) > 1 else ''.join(names)


def invite_text(night, link):
    """O texto para colar na conversa. `night` ja passou por dress()."""
    if night.phase == 'cancelada':
        return '%s cancelada: era %s.' % (night.title, _low(night.when_full))
    lines = ['%s: %s (horário de Brasília)' % (night.title, _low(night.when_full))]
    if night.moved_from:
        lines.append('Mudou o horário. Antes era %s.' % _low(night.when_before))
    if night.label:
        lines.append(night.label)
    if night.note:
        lines.append(night.note)
    going = [row.player for row in night.going + night.queue]
    if going:
        lines.append('%s: %s' % ('Vão' if len(going) > 1 else 'Vai', _names(going)))
    lines.append(('Responda se vai%s: ' % ('' if night.kind == Night.DRAFT else ' e já escolha o deck')) + link)
    return '\n'.join(lines)


def reminder_text(night, link):
    """So com quem ainda nao respondeu para o horario de agora. '' se todos responderam."""
    if not night.missing or not night.can_answer:
        return ''
    verb = 'falta a sua resposta' if len(night.missing) == 1 else 'faltam as respostas de vocês'
    return '%s, %s: %s, %s (horário de Brasília).\n%s' % (
        _names(night.missing), verb, night.title, _low(night.when_full), link)


def _low(text):
    return text[:1].lower() + text[1:]


# ---------------------------------------------------------------- marcar, mudar, cancelar
def _clean(kind, starts_at, seats, now):
    if kind not in SEATS:
        raise NightError('Escolha Commander ou draft.')
    if starts_at is None:
        raise NightError('Escolha o dia e a hora.')
    if starts_at <= now:
        raise NightError('Esse horário já passou. Escolha outro.')
    if starts_at > now + MAX_AHEAD:
        raise NightError('Escolha um dia dentro de um ano.')
    low, high = SEATS[kind]
    try:
        seats = int(seats)
    except (TypeError, ValueError):
        raise NightError('Escolha quantos lugares.') from None
    if not low <= seats <= high:
        raise NightError('Lugares: escolha de %d a %d.' % (low, high))
    return seats


def _clean_draft(kind, set_code, seats):
    from draft import boosters
    if kind not in DRAFT_KINDS:
        raise NightError('Escolha o tipo de draft.')
    try:
        config = boosters.check_config(kind, {'sets': [set_code]} if kind == 'set' else {}, seats=seats, packs=3)
    except ValueError as problem:
        raise NightError(str(problem)) from None
    return {'kind': kind, 'config': {'sets': config['sets']} if kind == 'set' else {}, 'label': 'Draft: %s' % config['label']}


def _note(text):
    return ' '.join(str(text or '').split())[:160]


def create(host, kind, starts_at, seats, note='', draft_kind='general', draft_set='', now=None):
    now = now or timezone.now()
    if host is None or not host.listed:
        raise NightError('Entre com o seu perfil para marcar uma noite.')
    seats = _clean(kind, starts_at, seats, now)
    setup = _clean_draft(draft_kind, draft_set, seats) if kind == Night.DRAFT else {}
    with transaction.atomic():
        # Toque duplo: a mesma noite, nao outra igual
        twin = Night.objects.filter(host=host, kind=kind, starts_at=starts_at, cancelled_at=None).first()
        if twin:
            return twin
        if Night.objects.filter(host=host, cancelled_at=None, starts_at__gte=now).count() >= MAX_OPEN:
            raise NightError('Você já tem %d noites marcadas. Cancele alguma antes.' % MAX_OPEN)
        night = Night.objects.create(host=host, kind=kind, starts_at=starts_at, seats=seats, note=_note(note),
                                     draft_setup=setup, asked_at=now)
        Answer.objects.create(night=night, player=host, choice=Answer.YES, answered_at=now)
    return night


def _locked(night_id):
    night = Night.objects.select_related('host', 'lobby', 'draft').filter(pk=night_id).first()
    if night is None:
        raise NightError('Essa noite não existe mais.')
    return night


def _host_only(night, player):
    if player is None or night.host_id != player.id:
        raise NightError('Só quem marcou a noite pode mudar isso.')


def _close_empty_room(night):
    """Mudar ou cancelar com a sala aberta: so se ninguem chegou nela ainda. A sala vazia some."""
    if night.lobby is not None:
        if night.lobby.players.filter(reserved=False, player__is_bot=False).exists():
            raise NightError('Já tem gente na sala. Saiam dela antes de mudar a noite.')
        night.lobby.delete()
        night.lobby = None
    elif night.draft is not None and night.draft.status == night.draft.WAITING:
        raise NightError('Já tem gente no draft. Saiam dele antes de mudar a noite.')


def update(night_id, player, starts_at, seats, note='', now=None):
    """Muda dia, hora, lugares e recado. Horario novo pede a resposta de novo; o resto nao."""
    now = now or timezone.now()
    with transaction.atomic():
        night = _locked(night_id)
        _host_only(night, player)
        state = phase(night, now)
        if state in ('cancelada', 'comecou'):
            raise NightError('Essa noite já %s.' % ('foi cancelada' if state == 'cancelada' else 'começou'))
        moved = starts_at != night.starts_at
        if moved:
            seats = _clean(night.kind, starts_at, seats, now)
        else:           # so os lugares ou o recado: vale mesmo com a hora em cima
            seats = _clean(night.kind, now + timedelta(hours=1), seats, now)
        if night.kind == Night.DRAFT and seats != night.seats:
            setup = night.draft_setup
            _clean_draft(setup.get('kind'), (setup.get('config', {}).get('sets') or [''])[0], seats)
        if moved:
            _close_empty_room(night)
            night.moved_from, night.starts_at, night.asked_at = night.starts_at, starts_at, now
            # Quem mudou o horario obviamente sabe do novo
            night.answers.filter(player=night.host, choice=Answer.YES).update(answered_at=now)
        night.seats, night.note = seats, _note(note)
        night.revision += 1
        night.save()
        if not moved and night.lobby is not None and phase(night, now) == 'aberta':
            night.lobby.max_players = max(seats, night.lobby.players.count())
            night.lobby.save(update_fields=['max_players'])
    return night, moved


def cancel(night_id, player, now=None):
    now = now or timezone.now()
    with transaction.atomic():
        night = _locked(night_id)
        _host_only(night, player)
        if night.cancelled_at:
            return night
        if phase(night, now) == 'comecou':
            raise NightError('A partida dessa noite já começou.')
        _close_empty_room(night)
        night.cancelled_at = now
        night.revision += 1
        night.save()
    return night


# ---------------------------------------------------------------- responder
def answer(night_id, player, choice, deck_id=None, now=None):
    """Grava a resposta. deck_id: None nao mexe no deck, '' tira, um id escolhe (qualquer deck valido da mesa)."""
    now = now or timezone.now()
    if player is None or not player.listed:
        raise NightError('Entre com o seu perfil para responder.')
    if choice not in dict(Answer.CHOICES):
        raise NightError('Escolha Vou, Talvez ou Não vou.')
    deck = None
    if deck_id:
        deck = Deck.visible().filter(id=deck_id, is_valid=True).first()
        if deck is None:
            raise NightError('Esse deck não está mais disponível. Escolha outro.')
    with transaction.atomic():
        night = _locked(night_id)
        if phase(night, now) not in ('marcada', 'hora', 'aberta'):
            raise NightError('Essa noite não aceita mais respostas.')
        row = night.answers.filter(player=player).first() or Answer(night=night, player=player, answered_at=now)
        if not (row.pk and row.choice == choice and fresh(night, row)):
            row.answered_at = now
        row.choice = choice
        if deck_id is not None:
            row.deck = deck
        row.save()
        _follow_room(night, row)
    return row


def _follow_room(night, row):
    """Com a sala ja aberta, o lugar guardado acompanha a resposta. Quem ja chegou manda no proprio lugar."""
    if night.lobby is None or night.lobby.status != 'waiting' or night.lobby.game_id:
        return
    from lobby.views import broadcast_lobby
    seat = night.lobby.players.filter(player=row.player, reserved=True).first()
    if seat is None:
        return
    if row.choice == Answer.YES:
        seat.deck = row.deck
        seat.save(update_fields=['deck'])
    else:
        seat.delete()
    transaction.on_commit(lambda: broadcast_lobby(night.lobby))


def usable_deck(row):
    deck = row.deck if row else None
    return deck if deck and deck.is_valid and not deck.is_archived and not deck.is_limited else None


def deck_for_lobby(lobby, player):
    """O deck que este jogador deixou escolhido para a noite desta sala (quem respondeu depois que ela abriu)."""
    row = Answer.objects.filter(night__lobby=lobby, player=player).select_related('deck').first()
    return usable_deck(row)


# ---------------------------------------------------------------- abrir a sala
def enter(night_id, player, now=None):
    """Um toque: abre a sala (se ainda nao abriu) e devolve ('lobby' | 'draft', id). Dois toques juntos: a mesma sala."""
    now = now or timezone.now()
    with transaction.atomic():
        night = _locked(night_id)
        state = phase(night, now)
        if state == 'marcada':
            raise NightError('A sala abre uma hora antes: %s.' % _low(horario.quando(night.starts_at - OPEN_BEFORE, now)))
        if state not in ('hora', 'aberta', 'comecou'):
            raise NightError('Essa noite %s.' % ('foi cancelada' if state == 'cancelada' else 'já passou'))
        if state == 'hora':
            mine = night.answers.filter(player=player).first()
            if mine is None or mine.choice != Answer.YES or not fresh(night, mine):
                raise NightError('Toque em Vou antes de abrir a sala.')
            _open(night, player)
        elif state == 'aberta' and night.draft is not None:
            _sit_draft(night.draft, player)
    return ('lobby', night.lobby_id) if night.lobby_id else ('draft', night.draft_id)


def _open(night, player):
    if night.kind == Night.DRAFT:
        from draft import service as drafts
        setup = night.draft_setup
        try:
            night.draft = drafts.create_event(player, name=night.title, kind=setup.get('kind', 'general'),
                                              config=setup.get('config') or {}, seats=night.seats)
        except ValueError as problem:
            raise NightError(str(problem)) from None
        night.save(update_fields=['draft'])
        return
    from lobby.models import Lobby, LobbyPlayer
    rows = [row for row in night.answers.select_related('player', 'deck')
            if row.choice == Answer.YES and fresh(night, row) and row.player.listed]
    # Quem abre senta primeiro; os outros, na ordem em que confirmaram, ate encher
    rows.sort(key=lambda row: row.player_id != player.id)
    lobby = Lobby.objects.create(name='%s, %s' % (night.title, horario.dia(night.starts_at).split(',')[0].lower()),
                                 max_players=night.seats)
    for position, row in enumerate(rows[:night.seats]):
        LobbyPlayer.objects.create(lobby=lobby, player=row.player, deck=usable_deck(row), seat_position=position,
                                   reserved=row.player_id != player.id)
    night.lobby = lobby
    night.save(update_fields=['lobby'])


def _sit_draft(event, player):
    """No draft cada um senta quando chega: lugar de quem faltou viraria escolha no automatico."""
    from draft import service as drafts
    try:
        drafts.join(event, player)
    except ValueError as problem:
        raise NightError(str(problem)) from None
