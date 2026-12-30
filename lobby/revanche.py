"""Jogar de novo com a turma: do fim da partida entre pessoas para uma sala nova, com quem quiser ir.

Cada um entra pelo proprio toque, ja com o deck que usou (da para trocar na sala). Uma partida tem uma
sala de revanche so: dois toques ao mesmo tempo caem na mesma. Torneio, draft e partida contra a maquina
nao passam por aqui (o torneio segue pela chave; a solo tem o "Jogar de novo" dela).
"""
from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect
from django.views import View

from accounts.views import get_current_player, parse_uuid
from decks.models import Deck
from . import bots
from .models import Lobby, LobbyPlayer
from .start import _lock_for

KEY = 'revanche'      # em Game.table_state da partida que acabou: id da sala


def offered(game):
    """A partida oferece revanche: acabou, e era uma mesa comum de duas pessoas ou mais."""
    return game.status == 'finished' and game.kind in ('normal', 'test', 'bots') and not game.is_limited


def lobby_of(game):
    lobby_id = parse_uuid(str((game.table_state or {}).get(KEY) or ''))
    return Lobby.objects.filter(id=lobby_id).first() if lobby_id else None


def state(game):
    """O que a tela de fim mostra: None (nao oferece) ou {'lobby', 'names', 'started'}."""
    if not offered(game):
        return None
    lobby = lobby_of(game)
    if lobby is None:
        return {'lobby': None, 'names': [], 'started': False}
    return {'lobby': str(lobby.id), 'started': bool(lobby.game_id),
            'names': [seat.player.nickname for seat in lobby.players.filter(player__is_bot=False).select_related('player')]}


def free_seat(lobby):
    taken = set(lobby.players.values_list('seat_position', flat=True))
    return next(seat for seat in range(99) if seat not in taken)


def join(game, player):
    """(sala, frase de erro). Abre a sala da revanche ou senta nela."""
    from realtime.consumers import update_table
    with _lock_for(f'revanche-{game.id}'):
        game.refresh_from_db()
        lobby = lobby_of(game)
        if lobby is None:
            old = Lobby.objects.filter(game=game).first()
            total = game.players.count()
            lobby = Lobby.objects.create(name=(old.name if old else f'Mesa de {player.nickname}')[:100],
                                         kind='normal' if game.kind == 'bots' else game.kind,
                                         max_players=max(total, old.max_players if old else 0, 2))
            for foe in game.players.filter(player__is_bot=True).select_related('player').order_by('seat_position'):
                deck = Deck.playable().filter(id=foe.deck_id).first()        # SALA: os mesmos bots; sem o deck, sorteado
                bots.add(lobby, foe.player.bot_level or bots.DEFAULT_LEVEL, deck and deck.id)
            update_table(game.id, lambda table: table.__setitem__(KEY, str(lobby.id)))
        if lobby.players.filter(player=player).exists():
            return lobby, ''
        if lobby.game_id or lobby.status != 'waiting':
            return None, 'A turma já começou a outra partida. Dá para assistir por aqui ou abrir uma mesa nova.'
        if not bots.make_room(lobby):
            return None, 'A mesa da revanche encheu. Abra outra ou entre em uma das abertas.'
        used = game.players.filter(player=player).values_list('deck_id', flat=True).first()
        deck = Deck.playable().filter(id=used).first()
        LobbyPlayer.objects.create(lobby=lobby, player=player, seat_position=free_seat(lobby), deck=deck)
        return lobby, ''


class RematchView(View):
    def get(self, request, game_id):
        return redirect('game_summary', game_id=game_id)

    def post(self, request, game_id):
        from game.models import Game
        from .views import broadcast_lobby
        player = get_current_player(request)
        if not player:
            return redirect('login')
        game = get_object_or_404(Game, id=game_id)
        if not offered(game) or not game.players.filter(player=player).exists():
            messages.error(request, 'Só quem jogou uma partida entre pessoas, já terminada, abre a revanche dela.')
            return redirect('lobby_list')
        lobby, problem = join(game, player)
        if problem:
            messages.info(request, problem)
            return redirect('lobby_list')
        broadcast_lobby(lobby)
        tell_table(game.id)
        return redirect('lobby_detail', lobby_id=lobby.id)


def tell_table(game_id):
    """Quem ainda esta na tela de fim ve quem ja foi para a sala nova."""
    try:
        from asgiref.sync import async_to_sync
        from channels.layers import get_channel_layer
        async_to_sync(get_channel_layer().group_send)(f'game_{game_id}', {'type': 'limited_refresh'})
    except Exception as error:   # o aviso nao pode impedir a revanche
        print(f'[revanche] Aviso da mesa falhou: {error}')
