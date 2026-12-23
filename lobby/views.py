from django.db.models import Case, Count, IntegerField, Q, Value, When
from django.shortcuts import render, redirect, get_object_or_404
from django.utils import timezone
from django.views import View

from accounts.models import PlayerProfile
from accounts.views import get_current_player, parse_uuid
from decks.models import Deck
from .models import Lobby, LobbyPlayer
from .state import build_lobby_state


def decks_for(player):
    """Todos os decks validos (a mesa compartilha), com os do jogador primeiro."""
    return Deck.visible().filter(is_valid=True).select_related('commander', 'owner').annotate(
        mine=Case(When(owner=player, then=Value(0)), default=Value(1), output_field=IntegerField()),
    ).order_by('mine', 'name')


class LobbyListView(View):
    """Mesas abertas, partidas em andamento e o placar da mesa."""

    def get(self, request):
        from cards.models import Card
        from game.models import Game, GamePlayer

        player = get_current_player(request)
        if not player:
            return redirect('login')

        # Voltar para a lista tira o jogador de qualquer sala de espera
        LobbyPlayer.objects.filter(player=player).delete()
        Lobby.objects.filter(status='waiting').annotate(total=Count('players')).filter(total=0).delete()

        lobbies = list(Lobby.objects.filter(status__in=['waiting', 'ready']).prefetch_related(
            'players__player', 'players__deck__commander'))
        for lobby in lobbies:
            seats = list(lobby.players.all())
            lobby.seats = seats
            lobby.empty_seats = range(max(lobby.max_players - len(seats), 0))
            lobby.is_full = len(seats) >= lobby.max_players
            lobby.art = next((s.deck.commander.image_normal for s in seats
                              if s.deck and s.deck.commander and s.deck.commander.image_normal), '')

        # Partidas que este jogador deixou em andamento
        my_seats = GamePlayer.objects.filter(player=player).exclude(game__status='finished').select_related(
            'game', 'deck__commander').prefetch_related('game__players__player').order_by('-game__created_at')[:3]

        ranking = PlayerProfile.objects.filter(active=True).annotate(
            played=Count('gameplayer', filter=Q(gameplayer__game__status='finished')),
            won=Count('gameplayer', filter=Q(gameplayer__game__status='finished', gameplayer__has_won=True)),
        ).order_by('-won', '-played', 'nickname')

        recent_games = Game.objects.filter(status='finished').select_related(
            'winner__player', 'winner__deck__commander').order_by('-finished_at')[:5]

        top_commanders = Card.objects.filter(decks_as_commander__isnull=False).annotate(
            usage_count=Count('decks_as_commander')).order_by('-usage_count', 'name')[:5]

        return render(request, 'lobby/lobby_list.html', {
            'lobbies': lobbies,
            'player': player,
            'has_decks': Deck.visible().filter(is_valid=True).exists(),
            'my_seats': my_seats,
            'ranking': ranking,
            'recent_games': recent_games,
            'top_commanders': top_commanders,
            'active_page': 'lobby',
        })


class LobbyCreateView(View):
    """Abrir uma mesa nova."""

    def post(self, request):
        player = get_current_player(request)
        if not player:
            return redirect('login')

        name = request.POST.get('name', '').strip()[:100] or f'Mesa de {player.nickname}'
        try:
            max_players = int(request.POST.get('max_players', 4))
        except (TypeError, ValueError):
            max_players = 4
        max_players = min(max(max_players, 2), 6)

        lobby = Lobby.objects.create(name=name, max_players=max_players)
        LobbyPlayer.objects.create(lobby=lobby, player=player, seat_position=0)
        return redirect('lobby_detail', lobby_id=lobby.id)


class LobbyDetailView(View):
    """Sala de espera da mesa."""

    def get(self, request, lobby_id):
        player = get_current_player(request)
        if not player:
            return redirect('login')

        lobby = get_object_or_404(Lobby, id=lobby_id)
        if lobby.game:
            return redirect('game_play', game_id=lobby.game.id)

        lobby_player = LobbyPlayer.objects.filter(lobby=lobby, player=player).first()
        if not lobby_player:
            if lobby.status != 'waiting' or lobby.player_count() >= lobby.max_players:
                return redirect('lobby_list')

            taken = set(lobby.players.values_list('seat_position', flat=True))
            seat = 0
            while seat in taken:
                seat += 1
            lobby_player = LobbyPlayer.objects.create(lobby=lobby, player=player, seat_position=seat)

        return render(request, 'lobby/lobby_detail.html', {
            'lobby': lobby,
            'lobby_player': lobby_player,
            'player': player,
            'decks': decks_for(player),
            'initial_state': build_lobby_state(lobby),
            'active_page': 'lobby',
        })

    def post(self, request, lobby_id):
        """Caminho sem WebSocket (a pagina usa o socket quando esta conectada)."""
        player = get_current_player(request)
        if not player:
            return redirect('login')

        lobby = get_object_or_404(Lobby, id=lobby_id)
        lobby_player = get_object_or_404(LobbyPlayer, lobby=lobby, player=player)
        action = request.POST.get('action')

        if action == 'select_deck':
            deck = Deck.visible().filter(id=parse_uuid(request.POST.get('deck_id')), is_valid=True).first()
            if deck:
                lobby_player.deck = deck
                lobby_player.is_ready = False
                lobby_player.save()

        elif action == 'toggle_ready':
            if lobby_player.deck:
                lobby_player.is_ready = not lobby_player.is_ready
                lobby_player.save()

        elif action == 'leave':
            lobby_player.delete()
            if lobby.player_count() == 0:
                lobby.delete()
            return redirect('lobby_list')

        elif action == 'start_game':
            if lobby.can_start():
                from game.models import Game, GamePlayer
                from game.views import setup_game

                game = Game.objects.create()
                lobby.game = game
                lobby.status = 'in_game'
                lobby.started_at = timezone.now()
                lobby.save()

                for lp in lobby.players.all():
                    GamePlayer.objects.create(game=game, player=lp.player, deck=lp.deck, seat_position=lp.seat_position)

                setup_game(game)
                return redirect('game_play', game_id=game.id)

        return redirect('lobby_detail', lobby_id=lobby_id)
