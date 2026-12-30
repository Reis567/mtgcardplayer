from datetime import timedelta
from urllib.parse import quote

from django.contrib import messages
from django.db.models import Case, Count, F, IntegerField, Q, Sum, Value, When
from django.http import JsonResponse
from django.shortcuts import render, redirect, get_object_or_404
from django.urls import reverse
from django.utils import timezone
from django.views import View

from accounts.models import PlayerProfile
from accounts.views import get_current_player, parse_uuid
from decks.models import Deck
from engine.bot import LEVEL_NAMES, LEVEL_NOTES, LEVELS
from noite import service as noite_service
from noite.models import Answer
from . import bots
from .models import Lobby, LobbyPlayer
from .state import build_lobby_state


HOME_DECKS = 4        # decks do jogador mostrados na home
HOME_LIVE_GAMES = 4   # partidas em andamento mostradas na home (as outras ficam no perfil)
HOME_SOLO_GAMES = 2   # PAGINAS: partidas contra a maquina na home, com limite proprio (nao gastam as vagas acima)
RANKING_TOP = 3       # posicoes do placar visiveis sem expandir
HOME_GOING = 2        # partidas em aberto a vista; as outras abrem em "Mais em aberto"
LIVE_GAME_DAYS = 3    # partida aberta ha mais tempo que isso nao aparece mais como "em andamento"


# REPLAY: partidas dos outros que estao rolando agora, para assistir a partir do inicio
HOME_WATCH_GAMES = 6  # quantas aparecem no inicio
WATCH_HOURS = 12      # sem jogada ha mais tempo que isso, a partida nao esta "rolando"


def watchable_games(player, now=None):
    """Partidas em andamento em que `player` NAO esta sentado, da jogada mais recente para a mais antiga.

    Quem abre uma delas cai na mesa como espectador (game.views.GameView): ve o que e publico,
    sem mao de ninguem. A partida em que o jogador esta sentado fica de fora: ela ja aparece
    no alto do inicio, com "Voltar para a partida".
    """
    from game.history import DRAFT_KIND, SOLO_KIND   # MESA-LIMITADA: os jogos de um draft se veem pela pagina do torneio
    from game.models import Game
    from game.stats import format_duration, last_plays

    now = now or timezone.now()
    # PAGINAS: partida contra a maquina nao tem plateia: nunca entra nesta lista
    games = list(Game.objects.filter(
        status__in=('active', 'mulligans', 'paused'), created_at__gte=now - timedelta(days=LIVE_GAME_DAYS),
    ).exclude(kind__in=(SOLO_KIND, DRAFT_KIND)).exclude(players__player=player).select_related('lobby').prefetch_related(
        'players__player', 'players__deck__commander').order_by('-created_at')[:40])
    plays = last_plays(games)
    recent = []
    for game in games:
        seats = list(game.players.all())
        last = plays.get(game.id) or game.created_at
        # Partida so de perfis ocultos ou de teste nao aparece para a turma
        if not seats or last < now - timedelta(hours=WATCH_HOURS) or not any(seat.player.listed for seat in seats):
            continue
        game.seats = seats
        game.last_play = last
        game.title = game.table_title
        game.since = format_duration((now - game.created_at).total_seconds())
        game.art = next((seat.deck.commander.image_normal for seat in seats
                         if seat.deck and seat.deck.commander and seat.deck.commander.image_normal), '')
        recent.append(game)
    recent.sort(key=lambda game: game.last_play, reverse=True)
    return recent[:HOME_WATCH_GAMES]


def draft_rows(player, in_game=False):
    """(meus drafts em andamento, drafts dos outros esperando gente). Um problema no draft nao derruba o inicio."""
    try:
        from draft.models import DraftEvent
        from draft import pod
        from draft.views import _items
        going = DraftEvent.objects.filter(status__in=DraftEvent.OPEN)
        pod.settle()
        seated = going.filter(places__player=player, places__left=False)
        if in_game:      # o jogo do torneio ja esta na lista: o draft dele seria a mesma coisa duas vezes
            seated = seated.exclude(status=DraftEvent.PLAYING)
        mine = list(seated.values_list('id', flat=True))
        waiting = going.filter(status=DraftEvent.WAITING, test=False).exclude(id__in=mine)
        return _items(going.filter(id__in=mine), player), _items(waiting, player)
    except Exception as error:
        print(f'[inicio] drafts: {error}')
        return [], []


def open_seats_of(player):
    """PAGINAS: salas ainda abertas (sem partida) em que o jogador esta sentado, da mais nova para a mais antiga."""
    seats = list(LobbyPlayer.objects.filter(
        player=player, lobby__status__in=('waiting', 'ready'), lobby__game__isnull=True,
    ).select_related('lobby', 'deck').annotate(total=Count('lobby__players')).order_by('-joined_at')[:3])
    for seat in seats:
        seat.lobby.total = seat.total
    return seats


def broadcast_lobby(lobby):
    """PAGINAS: avisa quem esta na sala que ela mudou por fora do WebSocket (formulario da pagina)."""
    try:
        from asgiref.sync import async_to_sync
        from channels.layers import get_channel_layer
        from realtime import consumers
        state = build_lobby_state(lobby)
        for seated in state['players']:
            seated['online'] = seated['is_bot'] or consumers._lobby_online.get(consumers._lobby_key(lobby.id, seated['id']), 0) > 0
        async_to_sync(get_channel_layer().group_send)(f'lobby_{lobby.id}', {'type': 'lobby_update', 'data': state})
    except Exception as error:  # o aviso nao pode derrubar a mudanca
        print(f'[lobby] Aviso da sala falhou: {error}')


def decks_for(player):
    """Todos os decks validos (a mesa compartilha), com os do jogador primeiro."""
    return Deck.visible().filter(is_valid=True).select_related('commander', 'owner').annotate(
        mine=Case(When(owner=player, then=Value(0)), default=Value(1), output_field=IntegerField()),
    ).order_by('mine', 'name')


class LobbyListView(View):
    """Home: abrir ou entrar em uma mesa, decks do jogador, atalhos e placar."""

    def get(self, request):
        from game.history import SOLO_KIND, counted_q, delete_mode, purge_finished_tests
        from game.insights import standing_key
        from game.models import Game, GamePlayer

        player = get_current_player(request)
        if not player:
            return redirect('login')

        # PAGINAS: partida de teste nao fica guardada: as encerradas ha mais de 24 h somem aqui
        try:
            purge_finished_tests()
        except Exception as error:  # a faxina nao pode derrubar a home
            print(f'[faxina] {error}')

        # Mesa nao some porque alguem saiu da pagina ou a conexao caiu: o link de convite
        # tem de continuar valendo. So as esquecidas sao apagadas (vazias ha mais de 2 h,
        # ou paradas na espera ha mais de 12 h).
        now = timezone.now()
        waiting = Lobby.objects.filter(status='waiting')
        waiting.filter(created_at__lt=now - timedelta(hours=12)).delete()
        waiting.annotate(total=Count('players')).filter(total=0, created_at__lt=now - timedelta(hours=2)).delete()

        lobbies = list(Lobby.objects.filter(status__in=['waiting', 'ready']).annotate(
            total=Count('players')).filter(Q(total__gt=0) | Q(created_at__gte=now - timedelta(minutes=30))
        ).prefetch_related('players__player', 'players__deck__commander'))
        for lobby in lobbies:
            seats = list(lobby.players.all())
            lobby.seats = seats
            lobby.free = max(lobby.max_players - len(seats), 0)
            lobby.empty_seats = range(lobby.free)
            lobby.bots = sum(seat.player.is_bot for seat in seats)
            lobby.is_full = lobby.free == 0 and not lobby.bots      # SALA: bot cede o lugar para quem chega
            lobby.mine = any(seat.player_id == player.id for seat in seats)   # NOITE: cheia, mas com o meu lugar
            lobby.art = next((s.deck.commander.image_normal for s in seats
                              if s.deck and s.deck.commander and s.deck.commander.image_normal), '')
        # Mesas com lugar primeiro
        lobbies.sort(key=lambda lobby: (lobby.is_full, -len(lobby.seats)))

        # Partidas recentes que este jogador deixou em andamento
        since = timezone.now() - timedelta(days=LIVE_GAME_DAYS)
        live = GamePlayer.objects.filter(player=player, game__created_at__gte=since).exclude(
            game__status='finished')
        live = live.select_related('game__lobby', 'deck__commander').prefetch_related(
            'game__players__player').order_by('-game__created_at')
        # PAGINAS: as mesas de gente e as partidas contra a maquina tem cada uma o seu limite:
        # a solo aberta nao tira mesa nenhuma da lista (e vice-versa)
        table_seats = list(live.exclude(game__kind=SOLO_KIND)[:HOME_LIVE_GAMES + 1])
        # Clique duplo ou mesa esquecida deixam partidas abertas: todas precisam ter como encerrar
        more_live = len(table_seats) > HOME_LIVE_GAMES
        table_seats = table_seats[:HOME_LIVE_GAMES]
        # As contra a maquina vem a parte, como "Continuar contra a maquina", com os bots no
        # lugar do nome da mesa. So as do proprio jogador chegam aqui (consulta por player).
        solo_seats = list(live.filter(game__kind=SOLO_KIND)[:HOME_SOLO_GAMES + 1])
        more_solo = len(solo_seats) > HOME_SOLO_GAMES
        solo_seats = solo_seats[:HOME_SOLO_GAMES]
        for seat in solo_seats:
            seat.bots = [gp.player for gp in seat.game.players.all() if gp.player.is_bot]
        my_seats = table_seats + solo_seats
        for seat in my_seats:   # PAGINAS: o que "Apagar partida" faz nesta partida (some na hora ou da um dia)
            seat.delete_mode = delete_mode(seat.game, seat)
        watch_games = watchable_games(player, now)   # REPLAY: partidas dos outros, para assistir

        own = Deck.visible().filter(owner=player)
        my_decks = list(own.select_related('commander', 'partner_commander').annotate(
            total_cards=Sum('all_cards__quantity', filter=Q(all_cards__board='main'))).order_by('-updated_at')[:HOME_DECKS])
        for deck in my_decks:
            deck.size = (deck.total_cards or 0) + 1 + (1 if deck.partner_commander_id else 0)
        my_deck_total = own.count() if len(my_decks) == HOME_DECKS else len(my_decks)
        shared_decks = Deck.visible().filter(is_valid=True).exclude(owner=player).count()
        has_decks = shared_decks > 0 or any(deck.is_valid for deck in my_decks) or Deck.playable().exists()

        # Placar: so quem ja terminou alguma partida (perfis ocultos e de teste ficam de fora).
        # Partida encerrada a mao, sem vencedor, nao entra: nao e derrota de ninguem.
        # So partidas que contam (game/history.py): teste e contra a maquina nao entram no placar
        decided = Q(gameplayer__game__status='finished', gameplayer__game__winner__isnull=False) & counted_q(
            'gameplayer__game__')
        ranking = list(PlayerProfile.people().annotate(
            played=Count('gameplayer', filter=decided),
            won=Count('gameplayer', filter=decided & Q(gameplayer__has_won=True)),
        ).filter(played__gt=0))
        ranking.sort(key=lambda row: standing_key(row.won, row.played, row.nickname))   # a mesma regra do Grupo
        me = next((row for row in ranking if row.id == player.id), None)

        recent_games = list(Game.objects.counted().filter(
            status='finished', winner__player__active=True, winner__player__is_bot=False).select_related(
            'winner__player', 'winner__deck__commander').prefetch_related('players__player').order_by(
            F('finished_at').desc(nulls_last=True), '-created_at')[:3])
        for game in recent_games:
            game.when = game.finished_at or game.created_at
            game.others = [gp.player for gp in game.players.all() if gp.id != game.winner_id and gp.player.listed]

        # Drafts: os meus em andamento vao para "Continuar"; os que esperam gente, para "Acontecendo agora"
        my_drafts, open_drafts = draft_rows(player, in_game=any(seat.game.kind in ('draft', 'pod') for seat in table_seats))
        going = [{'draft': item} for item in my_drafts] + [{'seat': seat, 'solo': seat in solo_seats} for seat in my_seats]

        from torneio.campeoes import open_duels as duels   # PRONTOS: convites de duelo esperando alguem
        open_duels = list(duels()[:4])

        from .solo import quick_deck   # NOITE: o deck do "Jogar agora", dito na propria tela
        quick = quick_deck(player) if has_decks else None

        return render(request, 'lobby/lobby_list.html', {
            'lobbies': lobbies,
            'open_seats': sum(lobby.free for lobby in lobbies),
            'player': player,
            'has_decks': has_decks,
            'noite': noite_service.home(player, now),   # NOITE
            'answers': Answer.CHOICES,
            'quick': quick,
            'my_seats': my_seats,
            'table_seats': table_seats,
            'solo_seats': solo_seats,
            'more_solo': more_solo,
            'more_live': more_live,
            'watch_games': watch_games,   # REPLAY
            'my_decks': my_decks,
            'my_deck_total': my_deck_total,
            'shared_decks': shared_decks,
            'ranking': ranking[:RANKING_TOP],
            'ranking_rest': ranking[RANKING_TOP:],
            'ranking_total': len(ranking),
            'ranking_shown': min(len(ranking), RANKING_TOP),
            'me': me,
            'recent_games': recent_games,
            'open_drafts': open_drafts,
            'open_duels': open_duels,
            'going': going[:HOME_GOING],
            'going_rest': going[HOME_GOING:],
            'quiet': not (lobbies or watch_games or open_drafts or open_duels),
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
        # PAGINAS: partida de teste (nao entra em historico nem estatistica)
        kind = 'test' if request.POST.get('kind') == 'test' else 'normal'

        # PAGINAS: "Levar para a mesa" na pagina do deck: a sala ja nasce com o deck escolhido.
        # Vale a mesma regra de escolher deck dentro da sala: qualquer deck visivel e valido,
        # seja de quem for.
        deck = None
        if request.POST.get('deck_id'):
            deck = Deck.commanders().filter(is_archived=False, id=parse_uuid(request.POST.get('deck_id'))).first()
            if deck is None:
                messages.error(request, 'Esse deck não está mais disponível.')
                return redirect('deck_list')
            ask = reverse('deck_detail', args=[deck.id]) + '?levar=1'
            if not deck.is_valid:
                return redirect(ask)        # a pagina do deck explica o que falta
            seats = open_seats_of(player) if request.POST.get('where') != 'new' else []
            if seats:
                newest = seats[0]
                age = (timezone.now() - newest.lobby.created_at).total_seconds()
                if newest.deck_id == deck.id and newest.lobby.total == 1 and age < 15:
                    # O mesmo pedido chegou duas vezes (clique duplo): e a sala que acabou de nascer
                    return redirect('lobby_detail', lobby_id=newest.lobby_id)
                return redirect(ask)        # ja esta numa sala aberta: a pagina pergunta para onde levar

        lobby = Lobby.objects.create(name=name, max_players=max_players, kind=kind)
        LobbyPlayer.objects.create(lobby=lobby, player=player, seat_position=0, deck=deck)
        if request.POST.get('bots') == '1':        # SALA: os lugares vagos ja nascem com bots
            bots.fill(lobby)
        return redirect('lobby_detail', lobby_id=lobby.id)


class LobbyDetailView(View):
    """Sala de espera da mesa."""

    def get(self, request, lobby_id):
        player = get_current_player(request)
        if not player:
            return redirect('/perfis/?next=' + quote(request.get_full_path()))

        lobby = Lobby.objects.filter(id=lobby_id).first()
        if lobby is None:
            messages.error(request, 'Essa mesa não existe mais. Abra outra ou entre em uma das abertas.')
            return redirect('lobby_list')
        if lobby.game:
            if lobby.game.status == 'finished':
                # Mesa de partida encerrada nao leva ninguem de volta para ela
                if lobby.status != 'finished':
                    Lobby.objects.filter(id=lobby.id).update(status='finished')
                messages.info(request, 'A partida dessa mesa já foi encerrada. Abra outra mesa para jogar de novo.')
                return redirect('game_summary', game_id=lobby.game.id)
            return redirect('game_play', game_id=lobby.game.id)

        lobby_player = LobbyPlayer.objects.filter(lobby=lobby, player=player).first()
        if not lobby_player:
            if lobby.status != 'waiting':
                messages.error(request, 'Essa mesa já fechou as inscrições.')
                return redirect('lobby_list')
            if not bots.make_room(lobby):
                messages.error(request, 'Essa mesa está cheia.')
                return redirect('lobby_list')

            taken = set(lobby.players.values_list('seat_position', flat=True))
            seat = 0
            while seat in taken:
                seat += 1
            # NOITE: respondeu depois que a sala abriu: vem com o deck escolhido
            lobby_player = LobbyPlayer.objects.create(
                lobby=lobby, player=player, seat_position=seat, deck=noite_service.deck_for_lobby(lobby, player))
            broadcast_lobby(lobby)
        elif lobby_player.reserved:
            # NOITE: chegou: o lugar guardado passa a ser dele e conta para o "todos prontos"
            lobby_player.reserved = False
            lobby_player.save(update_fields=['reserved'])
            broadcast_lobby(lobby)

        return render(request, 'lobby/lobby_detail.html', {
            'lobby': lobby,
            'lobby_player': lobby_player,
            'player': player,
            'decks': decks_for(player),
            'bot_setup': {'default': bots.DEFAULT_LEVEL, 'levels': [
                {'key': key, 'name': LEVEL_NAMES[key], 'note': LEVEL_NOTES[key]} for key in LEVELS]},   # SALA
            'picked_ready': bool(lobby_player.deck_id and getattr(lobby_player.deck, 'ready', None)),   # PRONTOS
            'initial_state': build_lobby_state(lobby),
            'active_page': 'lobby',
        })

    def post(self, request, lobby_id):
        """Caminho sem WebSocket (a pagina usa o socket quando esta conectada)."""
        player = get_current_player(request)
        if not player:
            return redirect('login')

        lobby = Lobby.objects.filter(id=lobby_id).first()
        if lobby is None:
            messages.error(request, 'Essa mesa não existe mais. Abra outra ou entre em uma das abertas.')
            return redirect('lobby_list')
        lobby_player = LobbyPlayer.objects.filter(lobby=lobby, player=player).first()
        if (lobby_player is None and request.POST.get('sit') == '1' and lobby.status == 'waiting'
                and not lobby.game_id and bots.make_room(lobby)):
            # PAGINAS: "levar o deck para esta sala" depois de perder o lugar: senta de novo antes
            taken = set(lobby.players.values_list('seat_position', flat=True))
            seat = 0
            while seat in taken:
                seat += 1
            lobby_player = LobbyPlayer.objects.create(lobby=lobby, player=player, seat_position=seat)
        if lobby_player is None:
            # Perdeu o lugar (ficou fora tempo demais): a pagina da mesa senta de novo
            return redirect('lobby_detail', lobby_id=lobby.id)
        action = request.POST.get('action')

        if action == 'select_deck':
            deck = Deck.playable().filter(id=parse_uuid(request.POST.get('deck_id'))).first()
            if deck:
                lobby_player.deck = deck
                lobby_player.is_ready = False
                lobby_player.save()

        elif action == 'toggle_ready':
            if lobby_player.deck:
                lobby_player.is_ready = not lobby_player.is_ready
                lobby_player.save()

        elif action == 'leave':
            lobby_player.delete()  # a mesa fica: o link de convite continua valendo
            bots.tidy(lobby)
            return redirect('lobby_list')

        elif action == 'free_seat':
            # NOITE: libera o lugar guardado de quem nao chegou (o de quem ja esta na sala, nunca)
            freed, _ = lobby.players.filter(
                player_id=parse_uuid(request.POST.get('player_id')), reserved=True, lobby__status='waiting').delete()
            broadcast_lobby(lobby)
            if request.headers.get('x-requested-with') == 'XMLHttpRequest':
                return JsonResponse({'ok': bool(freed), 'state': build_lobby_state(lobby),
                                     'error': '' if freed else 'Esse lugar já foi ocupado ou liberado.'})

        elif action in ('add_bot', 'change_bot', 'remove_bot'):
            # SALA: qualquer um sentado poe, troca e tira bot dos lugares vagos ate a partida comecar
            from .start import _lock_for
            error, bot = '', str(request.POST.get('player_id') or '')
            level, deck_id = request.POST.get('level') or bots.DEFAULT_LEVEL, request.POST.get('deck_id') or ''
            try:
                with _lock_for(lobby.id):
                    if deck_id and not parse_uuid(deck_id):
                        raise bots.RoomError('Esse deck não está mais disponível. Escolha outro ou deixe sorteado.')
                    if action == 'add_bot':
                        bots.add(lobby, level, deck_id)
                    elif action == 'change_bot':
                        bots.change(lobby, parse_uuid(bot), level, deck_id)
                    else:
                        bots.remove(lobby, parse_uuid(bot))
            except bots.RoomError as problem:
                error = str(problem)
            broadcast_lobby(lobby)
            if request.headers.get('x-requested-with') == 'XMLHttpRequest':
                return JsonResponse({'ok': not error, 'error': error, 'state': build_lobby_state(lobby)}, status=409 if error else 200)
            if error:
                messages.error(request, error)

        elif action == 'set_kind':
            # PAGINAS: qualquer um sentado liga ou desliga "partida de teste" ate a partida comecar
            kind = 'test' if request.POST.get('kind') == 'test' else 'normal'
            changed = Lobby.objects.filter(
                id=lobby.id, status='waiting', game__isnull=True, kind__in=('normal', 'test')).update(kind=kind)
            if changed:
                lobby.kind = kind
                broadcast_lobby(lobby)
            if request.headers.get('x-requested-with') == 'XMLHttpRequest':
                lobby.refresh_from_db(fields=['kind'])
                return JsonResponse({'ok': bool(changed), 'kind': lobby.kind,
                                     'error': '' if changed else 'A partida desta mesa já começou.'},
                                    status=200 if changed else 409)
            if not changed:
                messages.error(request, 'A partida desta mesa já começou.')

        elif action == 'start_game':
            from lobby.start import start_game
            result = start_game(lobby.id)
            if result['success']:
                return redirect('game_play', game_id=result['game_id'])
            messages.error(request, result['error'])

        return redirect('lobby_detail', lobby_id=lobby_id)


class LobbyBalanceView(View):
    """NOITE: numeros dos decks escolhidos na sala, so para quem esta sentado. ?perto=1: um deck meu mais perto dos outros."""

    def get(self, request, lobby_id):
        from . import balance
        player = get_current_player(request)
        lobby = Lobby.objects.filter(id=lobby_id).first()
        if lobby is None or player is None or not lobby.players.filter(player=player).exists():
            return JsonResponse({'error': 'Só quem está na sala vê isto.'}, status=403)
        if request.GET.get('perto'):
            try:
                return JsonResponse(balance.nearest(lobby, player))
            except ValueError as problem:
                return JsonResponse({'error': str(problem)}, status=409)
        return JsonResponse({'table': balance.table(lobby)})
