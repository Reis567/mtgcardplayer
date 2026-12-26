"""DRAFT: a partida unica do draft de Commander. Todos os lugares, cada um com o deck que montou, na mesma mesa.

A partida e do tipo 'pod': 40 de vida e regras de Commander, mas fora do historico e dos numeros do grupo. O draft
termina quando ela termina (sinal de gravacao de Game) e volta a "em andamento" se o golpe final for desfeito.
"""
import logging

from django.db import transaction

from . import surprises

log = logging.getLogger('draft')
KIND = 'pod'


def start(event):
    """Cria a partida e guarda em event.table. Roda na transacao de quem fechou o ultimo deck."""
    from engine.bot import seats as bot_seats
    from engine.bot.setup import opening_hands
    from game.models import Game
    from lobby.start import deal

    seats = list(event.places.select_related('player', 'deck__commander'))
    entries = surprises.decks_for(event, seats)
    for player, deck in entries:
        if deck is None or not deck.is_valid or deck.commander_id is None:
            raise ValueError(f'{player.nickname} está sem deck de Commander.')
    game = deal(entries, kind=KIND, table={'match': {'title': event.name, 'url': f'/draft/{event.pk}/', 'best_of': 1}})
    bots = {}
    for gp in game.players.select_related('player'):
        bot_seats.remember(gp.id, gp.player.is_bot)
        if gp.player.is_bot:
            bots[str(gp.seat_position)] = {'level': gp.player.bot_level or event.bot_level}
    if bots:
        game.table_state = {**game.table_state, 'bot': {
            'seats': bots, 'started': len(bots) == len(entries), 'paused': False, 'speed': 'normal', 'counter': True}}
        game.save(update_fields=['table_state'])
        opening_hands(Game.objects.get(pk=game.pk))
    event.table = game
    event.save(update_fields=['table'])
    return game


def url(event):
    if event.table_id is None:
        return None
    return f'/game/{event.table_id}/' + ('resumo/' if event.status == event.FINISHED else '')


def standings(event):
    """So se sabe quem venceu: os outros perderam a mesma partida."""
    game = event.table
    if game is None or game.status != 'finished' or game.winner_id is None:
        return {}
    won = game.winner.player_id
    return {seat.position: {'place': 1 if seat.player_id == won else 2, 'wins': None, 'losses': None} for seat in event.places.all()}


def follow(event_id):
    """Acerta o draft com a situacao da partida dele."""
    from .models import DraftEvent
    from .service import _touch
    with transaction.atomic():
        event = DraftEvent.objects.select_related('table').filter(pk=event_id).first()
        if event is None or event.status not in (event.PLAYING, event.FINISHED):
            return
        over = event.table is None or event.table.status == 'finished'
        if over and event.status == event.PLAYING:
            from django.utils import timezone
            event.status, event.finished_at = event.FINISHED, timezone.now()
            _touch(event, 'status', 'finished_at')
        elif not over and event.status == event.FINISHED:
            event.status, event.finished_at = event.PLAYING, None
            _touch(event, 'status', 'finished_at')


def settle():
    """Drafts cuja mesa acabou por um caminho que nao passou pelo sinal (partida encerrada pela pagina, apagada)."""
    from django.db.models import Q
    from .models import DraftEvent
    late = DraftEvent.objects.filter(status=DraftEvent.PLAYING, config__commander=True).filter(Q(table__isnull=True) | Q(table__status='finished'))
    for pk in list(late.values_list('pk', flat=True)):
        follow(pk)


def _saved(sender, instance, update_fields=None, raw=False, **kwargs):
    if raw or instance.kind != KIND or (update_fields is not None and 'status' not in update_fields):
        return
    from .models import DraftEvent
    for pk in DraftEvent.objects.filter(table_id=instance.pk).values_list('pk', flat=True):
        try:
            with transaction.atomic():
                follow(pk)
        except Exception:   # noqa: BLE001 - o draft nao pode derrubar a jogada; settle() acerta depois
            log.exception('fim da mesa do draft %s', pk)


def connect():
    from django.db.models.signals import post_save
    from game.models import Game
    post_save.connect(_saved, sender=Game, dispatch_uid='draft_pod')
