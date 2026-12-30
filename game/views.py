from django.contrib import messages
from django.shortcuts import render, redirect, get_object_or_404
from django.utils import timezone
from django.views import View
from django.http import JsonResponse
from accounts.views import _safe_next, get_current_player, get_tab_id
from .models import Game, GamePlayer, GameObject, GameAction, CommanderDamage
import random
import json


def setup_game(game):
    """Configura o estado inicial do jogo"""
    for game_player in game.players.all():
        # Criar objetos para todas as cartas do deck
        deck = game_player.deck

        # Comandante vai para zona de comando
        GameObject.objects.create(
            game=game,
            card=deck.commander,
            owner=game_player,
            controller=game_player,
            zone='command',
            is_commander=True
        )

        if deck.partner_commander:
            GameObject.objects.create(
                game=game,
                card=deck.partner_commander,
                owner=game_player,
                controller=game_player,
                zone='command',
                is_commander=True
            )

        # Cartas do deck vao para biblioteca (embaralhadas)
        deck_cards = list(deck.cards.select_related('card').all())
        random.shuffle(deck_cards)

        for i, deck_card in enumerate(deck_cards):
            for _ in range(deck_card.quantity):
                GameObject.objects.create(
                    game=game,
                    card=deck_card.card,
                    owner=game_player,
                    controller=game_player,
                    zone='library',
                    zone_position=i
                )

        # Comprar 7 cartas iniciais
        library_cards = GameObject.objects.filter(
            game=game,
            owner=game_player,
            zone='library'
        ).order_by('zone_position')[:7]

        for card in library_cards:
            card.zone = 'hand'
            card.save()

    # Definir jogador ativo (aleatorio)
    player_count = game.players.count()
    game.active_player_seat = random.randint(0, player_count - 1)
    game.turn_number = 1
    game.current_phase = 'main1'
    game.status = 'active'
    game.save()

    # Log de inicio
    GameAction.objects.create(
        game=game,
        action_type='game_start',
        display_text='Partida iniciada!',
        turn_number=1,
        phase='main1'
    )


def game_gone(request):
    """PAGINAS: a mesa, o resumo ou o replay de uma partida que nao existe mais (apagada, ou
    passou do prazo da faxina): uma tela que explica, no lugar do erro 404 seco."""
    return render(request, 'game/game_gone.html', status=404)


# PAGINAS: partida contra a maquina so abre para quem joga nela (mesa, resumo e replay)
SOLO_STRANGER = 'Essa partida contra a máquina é de outro jogador.'


def solo_stranger(request, game, seat):
    """Resposta para quem tenta abrir a partida solo de outro jogador, ou None se pode abrir."""
    from .history import closed_to
    if not closed_to(game, seat):
        return None
    messages.error(request, SOLO_STRANGER)
    return redirect('lobby_list')


def solo_details(game, seats, my_seat):
    """PAGINAS: o que o resumo de uma partida contra a maquina mostra a mais: quem era bot e
    de que nivel, quem era o humano e com que deck, e se foi ele ou um bot que ganhou."""
    from engine.bot import LEVEL_NAMES
    for seat in seats:
        seat.is_bot = seat.player.is_bot
        seat.bot_level = LEVEL_NAMES.get(seat.player.bot_level, '') if seat.is_bot else ''
    bots = sorted((seat for seat in seats if seat.is_bot), key=lambda seat: seat.seat_position)
    human = my_seat or next((seat for seat in seats if not seat.is_bot), None)
    winner = next((seat for seat in seats if seat.id == game.winner_id), None) if game.status == 'finished' else None
    return {
        'bots': bots,
        'human': human,
        'deck_id': human.deck_id if human else None,
        'human_won': bool(winner and not winner.is_bot),
        'bot_won': winner if winner and winner.is_bot else None,
    }


class SoloAgainView(View):
    """PAGINAS: "Jogar de novo" do resumo da partida contra a maquina.

    Cria outra partida com o mesmo deck do jogador e os mesmos oponentes (nivel e deck de
    cada bot, na mesma ordem, no mesmo ritmo) e abre a mesa. A partida antiga nao muda.
    """
    DOUBLE_CLICK = 15     # segundos: um segundo envio nesse tempo cai na partida que acabou de nascer
    ORIGIN = 'again_of'   # chave em Game.table_state da partida nova: id da partida de onde veio o "de novo"

    def get(self, request, game_id):
        return redirect('game_summary', game_id=game_id)

    def post(self, request, game_id):
        from datetime import timedelta
        from django.db import transaction
        from django.urls import reverse
        from realtime.consumers import update_table
        from decks.models import Deck
        from engine.bot import LEVELS
        from engine.bot.setup import ASKING, SoloError, create_solo_game, opening_hands
        from engine.bot.view import BOT_KEY
        from .history import SOLO_KIND

        player = get_current_player(request)
        if not player:
            return redirect('login')
        game = get_object_or_404(Game, id=game_id, kind=SOLO_KIND)
        seats = list(game.players.select_related('player', 'deck').order_by('seat_position'))
        mine = next((seat for seat in seats if seat.player_id == player.id), None)
        refused = solo_stranger(request, game, mine)
        if refused:
            return refused
        if hasattr(game, 'treino'):   # TREINO: de novo com a mesma montagem
            from treino.build import create
            from treino.tables import TrainingError
            try:
                return redirect('game_play', game_id=create(player, game.treino.setup).id)
            except TrainingError as problem:
                messages.error(request, str(problem))
                return redirect('treino')

        valid = {deck.id: deck for deck in Deck.playable().filter(id__in=[seat.deck_id for seat in seats])}
        choose = reverse('solo_new')
        if mine.deck_id not in valid:
            messages.error(request, 'O deck dessa partida não está mais disponível. Escolha outro para jogar.')
            return redirect(choose)
        bots, drawn = [], 0
        for seat in seats:
            if not seat.player.is_bot or seat.player.bot_level not in LEVELS:
                continue
            deck = valid.get(seat.deck_id)
            drawn += deck is None
            bots.append({'level': seat.player.bot_level, 'deck': deck})   # deck None = sorteado
        speed = ((game.table_state or {}).get(BOT_KEY) or {}).get('speed') or 'normal'
        origin = str(game.id)
        try:
            # Conferir, criar e anotar a origem numa transacao so: dois envios ao mesmo tempo
            # entram um de cada vez (o banco abre a transacao ja com a vez de gravar)
            with transaction.atomic():
                # Clique duplo: vale a repeticao DESTA partida que este jogador acabou de abrir.
                # Outra partida recente do mesmo deck (aberta pela entrada, ou o "de novo" de
                # outra partida) nao serve: os oponentes dela sao outros.
                fresh = Game.objects.filter(
                    kind=SOLO_KIND, created_at__gte=timezone.now() - timedelta(seconds=self.DOUBLE_CLICK),
                    players__player=player, **{'table_state__' + self.ORIGIN: origin},
                ).exclude(status='finished').order_by('-created_at').first()
                if fresh:
                    return redirect('game_play', game_id=fresh.id)
                again = create_solo_game(player, valid[mine.deck_id], bots, speed=speed, asking=ASKING)
                update_table(again.id, lambda table: table.__setitem__(self.ORIGIN, origin))
        except SoloError as problem:
            messages.error(request, str(problem))
            return redirect('%s?deck=%s' % (choose, mine.deck_id))
        opening_hands(again)
        if drawn:
            messages.success(request, 'Um deck de bot da partida anterior não está mais disponível: foi sorteado outro.')
        return redirect('game_play', game_id=again.id)


class GameView(View):
    """View principal do jogo"""

    def get(self, request, game_id):
        tab_id = get_tab_id(request)
        player = get_current_player(request)
        if not player:
            return redirect('login')

        game = Game.objects.filter(id=game_id).first()
        if game is None:   # PAGINAS: partida apagada
            return game_gone(request)
        game_player = GamePlayer.objects.filter(game=game, player=player).first()

        refused = solo_stranger(request, game, game_player)   # PAGINAS: solo nao tem plateia
        if refused:
            return refused

        if not game_player:
            # PENDENCIAS: quem nao esta sentado assiste. A pagina vai sem carta nenhuma: o que
            # ele ve chega pelo WebSocket, ja sem mao, biblioteca e carta virada para baixo.
            if game.status == 'finished' and not game.winner_id:
                return redirect('game_summary', game_id=game.id)
            return render(request, 'game/game.html', {
                'game': game, 'game_player': None, 'player': player, 'tab_id': tab_id,
                'is_spectator': True,
            })

        # Encerrada a mao, sem vencedor: nao ha mesa para onde voltar, so o resumo
        if game.status == 'finished' and not game.winner_id:
            return redirect('game_summary', game_id=game.id)

        # Buscar dados do jogo
        players = game.players.select_related('player', 'deck__commander').all()

        # Organizar objetos por zona e jogador
        all_objects = GameObject.objects.filter(game=game).select_related('card', 'owner', 'controller')

        zones_data = {}
        for gp in players:
            zones_data[gp.seat_position] = {
                'hand': [],
                'battlefield': [],
                'graveyard': [],
                'exile': [],
                'command': [],
                'library_count': 0
            }

        for obj in all_objects:
            seat = obj.controller.seat_position
            if obj.zone == 'library':
                zones_data[seat]['library_count'] += 1
            elif obj.zone in zones_data[seat]:
                zones_data[seat][obj.zone].append(obj)

        # Logs recentes
        recent_actions = GameAction.objects.filter(game=game).order_by('-timestamp')[:50]

        # Commander damage
        cmd_damage = {}
        for cd in CommanderDamage.objects.filter(game=game):
            key = (cd.target_player.seat_position, cd.source_player.seat_position)
            cmd_damage[key] = cd.damage

        return render(request, 'game/game.html', {
            'game': game,
            'game_player': game_player,
            'players': players,
            'zones_data': zones_data,
            'recent_actions': recent_actions,
            'cmd_damage': cmd_damage,
            'player': player,
            'tab_id': tab_id
        })

    def post(self, request, game_id):
        player = get_current_player(request)
        if not player:
            return JsonResponse({'error': 'Not authenticated'}, status=401)

        game = get_object_or_404(Game, id=game_id)
        game_player = GamePlayer.objects.filter(game=game, player=player).first()

        if not game_player:
            return JsonResponse({'error': 'Not in game'}, status=403)
        if game.is_limited:   # MESA-LIMITADA: jogo de torneio so muda pela mesa (WebSocket)
            return JsonResponse({'error': 'Recarregue a página para jogar.'}, status=409)

        data = json.loads(request.body)
        action = data.get('action')

        # REPLAY: este caminho antigo muda a partida sem passar pela mesa nem pela pilha de
        # desfazer. O que ele fizer nao pode ser atropelado por um desfazer de antes dele.
        if action in ('move_card', 'tap_card', 'change_life', 'add_counter', 'remove_counter',
                      'next_phase', 'next_turn', 'draw_card', 'shuffle_library', 'concede'):
            from realtime.consumers import undo_clear
            undo_clear(game.id)

        if action == 'move_card':
            return self.handle_move_card(game, game_player, data)
        elif action == 'tap_card':
            return self.handle_tap_card(game, game_player, data)
        elif action == 'change_life':
            return self.handle_change_life(game, game_player, data)
        elif action == 'add_counter':
            return self.handle_counter(game, game_player, data, add=True)
        elif action == 'remove_counter':
            return self.handle_counter(game, game_player, data, add=False)
        elif action == 'next_phase':
            return self.handle_next_phase(game, game_player)
        elif action == 'next_turn':
            return self.handle_next_turn(game, game_player)
        elif action == 'draw_card':
            return self.handle_draw_card(game, game_player)
        elif action == 'shuffle_library':
            return self.handle_shuffle(game, game_player)
        elif action == 'concede':
            return self.handle_concede(game, game_player)

        return JsonResponse({'error': 'Unknown action'}, status=400)

    def handle_move_card(self, game, game_player, data):
        obj_id = data.get('object_id')
        new_zone = data.get('zone')

        obj = GameObject.objects.filter(id=obj_id, game=game).first()
        if not obj:
            return JsonResponse({'error': 'Object not found'}, status=404)

        old_zone = obj.zone
        obj.zone = new_zone
        obj.is_tapped = False
        obj.save()

        GameAction.objects.create(
            game=game,
            action_type='zone_change',
            player=game_player,
            data={'card': obj.card.name, 'from': old_zone, 'to': new_zone},
            display_text=f"{game_player.player.nickname} moveu {obj.card.name} de {old_zone} para {new_zone}",
            turn_number=game.turn_number,
            phase=game.current_phase
        )

        return JsonResponse({'success': True})

    def handle_tap_card(self, game, game_player, data):
        obj_id = data.get('object_id')

        obj = GameObject.objects.filter(id=obj_id, game=game, zone='battlefield').first()
        if not obj:
            return JsonResponse({'error': 'Object not found'}, status=404)

        obj.is_tapped = not obj.is_tapped
        obj.save()

        action = 'virou' if obj.is_tapped else 'desvirou'
        GameAction.objects.create(
            game=game,
            action_type='tap' if obj.is_tapped else 'untap',
            player=game_player,
            data={'card': obj.card.name},
            display_text=f"{game_player.player.nickname} {action} {obj.card.name}",
            turn_number=game.turn_number,
            phase=game.current_phase
        )

        return JsonResponse({'success': True, 'is_tapped': obj.is_tapped})

    def handle_change_life(self, game, game_player, data):
        target_seat = data.get('target_seat')
        delta = data.get('delta', 0)

        target = GamePlayer.objects.filter(game=game, seat_position=target_seat).first()
        if not target:
            return JsonResponse({'error': 'Player not found'}, status=404)

        old_life = target.life
        target.life += delta
        target.save()

        # Verificar derrota
        if target.life <= 0:
            target.is_alive = False
            target.has_lost = True
            target.save()

        GameAction.objects.create(
            game=game,
            action_type='life_change',
            player=game_player,
            data={'target': target.player.nickname, 'old': old_life, 'new': target.life},
            display_text=f"{target.player.nickname}: {old_life} -> {target.life}",
            turn_number=game.turn_number,
            phase=game.current_phase
        )

        return JsonResponse({'success': True, 'new_life': target.life})

    def handle_counter(self, game, game_player, data, add=True):
        obj_id = data.get('object_id')
        counter_type = data.get('counter_type', '+1/+1')

        obj = GameObject.objects.filter(id=obj_id, game=game).first()
        if not obj:
            return JsonResponse({'error': 'Object not found'}, status=404)

        counters = obj.counters or {}
        current = counters.get(counter_type, 0)

        if add:
            counters[counter_type] = current + 1
        else:
            counters[counter_type] = max(0, current - 1)

        obj.counters = counters
        obj.save()

        action = 'adicionou' if add else 'removeu'
        GameAction.objects.create(
            game=game,
            action_type='counter_change',
            player=game_player,
            data={'card': obj.card.name, 'counter': counter_type, 'add': add},
            display_text=f"{game_player.player.nickname} {action} marcador {counter_type} em {obj.card.name}",
            turn_number=game.turn_number,
            phase=game.current_phase
        )

        return JsonResponse({'success': True, 'counters': counters})

    def handle_next_phase(self, game, game_player):
        phases = ['untap', 'upkeep', 'draw', 'main1', 'combat_begin', 'combat_attackers',
                  'combat_blockers', 'combat_damage', 'combat_end', 'main2', 'end', 'cleanup']

        current_idx = phases.index(game.current_phase)
        next_idx = (current_idx + 1) % len(phases)
        game.current_phase = phases[next_idx]
        game.save()

        GameAction.objects.create(
            game=game,
            action_type='phase_change',
            player=game_player,
            display_text=f"Fase: {game.get_current_phase_display()}",
            turn_number=game.turn_number,
            phase=game.current_phase
        )

        return JsonResponse({'success': True, 'phase': game.current_phase})

    def handle_next_turn(self, game, game_player):
        player_count = game.players.filter(is_alive=True).count()
        alive_players = list(game.players.filter(is_alive=True).order_by('seat_position'))

        current_idx = next(
            (i for i, p in enumerate(alive_players) if p.seat_position == game.active_player_seat),
            0
        )
        next_idx = (current_idx + 1) % len(alive_players)

        game.active_player_seat = alive_players[next_idx].seat_position
        game.turn_number += 1
        game.current_phase = 'untap'
        game.save()

        # Reset lands played
        for gp in game.players.all():
            gp.lands_played_this_turn = 0
            gp.save()

        # Desvirar permanentes do jogador ativo
        active = game.get_active_player()
        GameObject.objects.filter(
            game=game,
            controller=active,
            zone='battlefield',
            is_tapped=True
        ).update(is_tapped=False)

        GameAction.objects.create(
            game=game,
            action_type='turn_change',
            player=game_player,
            display_text=f"Turno {game.turn_number} - {active.player.nickname}",
            turn_number=game.turn_number,
            phase=game.current_phase
        )

        return JsonResponse({'success': True, 'turn': game.turn_number, 'active_seat': game.active_player_seat})

    def handle_draw_card(self, game, game_player):
        library = GameObject.objects.filter(
            game=game,
            owner=game_player,
            zone='library'
        ).order_by('zone_position').first()

        if not library:
            # Deck vazio = derrota
            game_player.is_alive = False
            game_player.has_lost = True
            game_player.save()
            return JsonResponse({'error': 'No cards in library', 'lost': True}, status=400)

        library.zone = 'hand'
        library.save()

        GameAction.objects.create(
            game=game,
            action_type='draw',
            player=game_player,
            data={'card': library.card.name},
            display_text=f"{game_player.player.nickname} comprou uma carta",
            turn_number=game.turn_number,
            phase=game.current_phase
        )

        return JsonResponse({'success': True, 'card_id': str(library.id)})

    def handle_shuffle(self, game, game_player):
        library_cards = list(GameObject.objects.filter(
            game=game,
            owner=game_player,
            zone='library'
        ))

        random.shuffle(library_cards)

        for i, card in enumerate(library_cards):
            card.zone_position = i
            card.save()

        GameAction.objects.create(
            game=game,
            action_type='manual',
            player=game_player,
            display_text=f"{game_player.player.nickname} embaralhou a biblioteca",
            turn_number=game.turn_number,
            phase=game.current_phase
        )

        return JsonResponse({'success': True})

    def handle_concede(self, game, game_player):
        game_player.is_alive = False
        game_player.has_lost = True
        game_player.save()

        GameAction.objects.create(
            game=game,
            action_type='concede',
            player=game_player,
            display_text=f"{game_player.player.nickname} concedeu",
            turn_number=game.turn_number,
            phase=game.current_phase
        )

        # Verificar se ha vencedor
        alive = game.players.filter(is_alive=True)
        if alive.count() == 1:
            winner = alive.first()
            winner.has_won = True
            winner.save()
            game.winner = winner
            game.status = 'finished'
            game.save()

        return JsonResponse({'success': True})


def close_game(game, game_player):
    """Encerra a partida a pedido de um jogador, sem vencedor.

    Retorna True se encerrou agora e False se ela ja estava encerrada. A gravacao
    nao toca em table_state (pilhas, dano de comandante), que tem trava propria.
    """
    from lobby.models import Lobby

    now = timezone.now()
    closed = Game.objects.filter(id=game.id).exclude(status='finished').update(
        status='finished', finished_at=now)
    # A mesa de onde a partida saiu deixa de estar "em jogo", tenha sido agora ou antes
    Lobby.objects.filter(game_id=game.id).exclude(status='finished').update(status='finished')
    if not closed:
        return False

    game.status = 'finished'
    game.finished_at = now
    # REPLAY: partida encerrada nao guarda jogada para desfazer (nem na memoria, nem no banco)
    from realtime.consumers import undo_clear
    undo_clear(game.id)
    from .replay import record_frame
    record_frame(game, 'end')   # REPLAY: a mesa como ficou
    nickname = game_player.player.nickname
    GameAction.objects.create(
        game=game,
        action_type='game_end',
        player=game_player,
        data={'manual': True, 'by': nickname},
        display_text=f'{nickname} encerrou a partida',
        turn_number=game.turn_number,
        phase=game.current_phase,
    )

    # Quem esta com a mesa aberta fica sabendo na hora
    try:
        from asgiref.sync import async_to_sync
        from channels.layers import get_channel_layer
        async_to_sync(get_channel_layer().group_send)(
            f'game_{game.id}', {'type': 'game_closed', 'by': nickname})
    except Exception as error:  # o aviso nao pode derrubar o encerramento
        print(f'[game_close] Aviso aos jogadores falhou: {error}')
    return True


class GameCloseView(View):
    """Encerrar a partida manualmente (so quem joga nela). Nao define vencedor."""

    def post(self, request, game_id):
        wants_json = ('application/json' in request.headers.get('Accept', '')
                      or request.headers.get('x-requested-with') == 'XMLHttpRequest')
        player = get_current_player(request)
        if not player:
            if wants_json:
                return JsonResponse({'ok': False, 'error': 'Escolha um perfil para continuar.'}, status=401)
            return redirect('login')

        game = get_object_or_404(Game, id=game_id)
        game_player = GamePlayer.objects.filter(game=game, player=player).select_related('player').first()
        if not game_player:
            error = 'Só quem está na partida pode encerrá-la.'
            if wants_json:
                return JsonResponse({'ok': False, 'error': error}, status=403)
            messages.error(request, error)
            return redirect(_safe_next(request, '/lobby/'))

        if game.kind == 'draft':   # MESA-LIMITADA: jogo de torneio nao se encerra sem resultado
            from realtime.consumers import LIMITED_NO_CLOSE
            if wants_json:
                return JsonResponse({'ok': False, 'error': LIMITED_NO_CLOSE}, status=409)
            messages.error(request, LIMITED_NO_CLOSE)
            return redirect(_safe_next(request, '/lobby/'))

        closed_now = close_game(game, game_player)
        if wants_json:
            return JsonResponse({'ok': True, 'closed_now': closed_now})
        messages.success(request, 'Partida encerrada.' if closed_now else 'Essa partida já estava encerrada.')
        return redirect(_safe_next(request, '/lobby/'))


class GameDeleteView(View):
    """PAGINAS: "Apagar partida" de uma partida em andamento (so quem esta sentado nela).

    O que acontece depende de haver mais gente na partida (game/history.py, delete_mode):
    sozinho, de teste ou contra a maquina, ela some na hora; partida que conta com outras
    pessoas e encerrada e sai do historico de todos, com um dia para quem jogou devolver.
    """

    def post(self, request, game_id):
        from .history import (DELETE_DAY, KEEP_HOURS, delete_mode, delete_now, purge_time,
                              remove_from_history)

        player = get_current_player(request)
        if not player:
            return redirect('login')
        back = _safe_next(request, '/lobby/')
        game = Game.objects.filter(id=game_id).first()
        if game is None:
            messages.info(request, 'Essa partida já tinha sido apagada.')
            return redirect(back)
        seat = GamePlayer.objects.filter(game=game, player=player).select_related('player').first()
        if not seat:
            messages.error(request, 'Só quem está na partida pode apagá-la.')
            return redirect(back)
        mode = delete_mode(game, seat)
        if not mode and game.kind == 'draft':   # MESA-LIMITADA
            messages.error(request, 'Jogo de torneio não pode ser apagado: ele faz parte do resultado do draft.')
            return redirect(back)
        if not mode:
            messages.error(request, 'Essa partida já foi encerrada. Para tirá-la do histórico, abra o resumo dela.')
            return redirect(back)

        if mode == DELETE_DAY:
            close_game(game, seat)
            ok, error = remove_from_history(game, player)
            if not ok:
                messages.error(request, error)
                return redirect(back)
            request.session[HISTORY_NOTICE_KEY] = str(game.id)
            due = purge_time(game)
            until = timezone.localtime(due).strftime('%d/%m às %H:%M') if due else f'daqui a {KEEP_HOURS} horas'
            messages.success(request, 'Partida apagada: encerrada e fora do histórico de todos. '
                             f'Quem jogou pode devolvê-la pelo perfil até {until}; depois ela some de vez.')
            return redirect(back)

        if delete_now(game, player.nickname):
            messages.success(request, 'Partida apagada de vez.')
        else:
            messages.info(request, 'Essa partida já tinha sido encerrada ou apagada.')
        return redirect(back)


# PAGINAS: aviso com "Desfazer" que aparece logo depois de tirar uma partida do historico.
# Fica na sessao ate a proxima pagina que sabe mostra-lo (perfil, resumo da partida, inicio).
HISTORY_NOTICE_KEY = 'history_removed'


def pop_history_notice(request, profile):
    """A partida que este jogador acabou de tirar do historico, se ainda da para desfazer.

    Devolve a partida (com .title e .purge_at) ou None; o aviso aparece uma vez so.
    """
    from .history import TEST_KIND, purge_time, removal_of

    game_id = request.session.pop(HISTORY_NOTICE_KEY, None)
    if not game_id or not profile:
        return None
    game = Game.objects.filter(id=game_id, kind=TEST_KIND).first()
    mark = removal_of(game) if game else None
    if not mark or mark.get('by') != str(profile.id):
        return None
    game.title = game.table_title
    game.purge_at = purge_time(game)
    return game


class GameHistoryView(View):
    """PAGINAS: tirar uma partida encerrada do historico (ou devolver). So quem jogou nela.

    Tirar = a partida vira 'test': sai do historico e das estatisticas de todos e e apagada
    de vez um dia depois (game/history.py). Ate la, quem jogou nela pode devolver.
    """

    def post(self, request, game_id):
        from .history import remove_from_history, restore_to_history

        wants_json = ('application/json' in request.headers.get('Accept', '')
                      or request.headers.get('x-requested-with') == 'XMLHttpRequest')
        player = get_current_player(request)
        if not player:
            if wants_json:
                return JsonResponse({'ok': False, 'error': 'Escolha um perfil para continuar.'}, status=401)
            return redirect('login')

        game = get_object_or_404(Game, id=game_id)
        action = request.POST.get('action')
        if action == 'restore':
            ok, error = restore_to_history(game, player)
            done = 'Partida de volta ao histórico e às estatísticas.'
        elif action == 'remove':
            ok, error = remove_from_history(game, player)
            done = 'Partida fora do histórico e das estatísticas de todos.'
        else:
            ok, error, done = False, 'Pedido desconhecido.', ''

        is_member = GamePlayer.objects.filter(game=game, player=player).exists()
        if wants_json:
            return JsonResponse({'ok': ok, 'error': error or '', 'kind': game.kind},
                                status=200 if ok else (409 if is_member else 403))
        if ok:
            if action == 'remove':
                request.session[HISTORY_NOTICE_KEY] = str(game.id)
            else:
                request.session.pop(HISTORY_NOTICE_KEY, None)
            messages.success(request, done)
        else:
            messages.error(request, error)
        return redirect(_safe_next(request, f'/game/{game.id}/resumo/'))


EXIT_CAUSES = {'concede': 'Concedeu', 'life': 'Vida zerada', 'commander': 'Dano de comandante'}
EXIT_CAUSES.update({'poison': '10 marcadores de veneno', 'library': 'Biblioteca vazia'})   # BOT: derrotas pela regra

# (chave em stats.build_summary, rotulo, explicacao)
NUMBER_ROWS = [
    ('actions', 'Jogadas registradas', 'Tudo o que o jogador fez e a mesa anotou'),
    ('draws', 'Cartas compradas', 'Sem contar a mão inicial'),
    ('onto_field', 'Cartas postas no campo', 'Da mão, do comando, do cemitério ou do exílio'),
    ('commander_casts', 'Comandante no campo', 'Vezes que saiu da zona de comando'),
    ('to_graveyard', 'Cartas para o cemitério', 'Inclui as trituradas'),
    ('to_exile', 'Cartas exiladas', ''),
    ('discards', 'Descartes ao acaso', ''),
    ('tokens', 'Fichas criadas', ''),
    ('life_lost', 'Vida perdida', 'Soma de todas as quedas de vida'),
    ('life_gained', 'Vida ganha', ''),
    ('dice', 'Dados e moedas', ''),
    ('lands', 'Terrenos baixados', 'Da mão para o campo'),
    ('searches', 'Buscas na biblioteca', 'Vezes que abriu a biblioteca inteira'),
    ('turns', 'Turnos jogados', 'Turnos já terminados em que era a vez do jogador'),
]


class GameSummaryView(View):
    """Pagina da partida: quem jogou, como terminou, numeros e o registro inteiro."""

    def get(self, request, game_id):
        from .insights import is_land, match_story
        from .limited import match_url
        from .stats import (COUNTER_LABELS, LOG_GROUPS, RESULT_LIVE, RESULT_NONE, RESULT_WON,
                            action_rows, build_summary, format_duration, seat_result)

        player = get_current_player(request)
        if not player:
            return redirect('login')

        game = Game.objects.select_related('winner__player').filter(id=game_id).first()
        if game is None:   # PAGINAS: partida apagada
            return game_gone(request)
        seats = list(game.players.select_related(
            'player', 'deck__commander', 'deck__partner_commander', 'deck__owner'))
        refused = solo_stranger(request, game, next((seat for seat in seats if seat.player_id == player.id), None))
        if refused:   # PAGINAS: resumo de partida contra a maquina so para quem jogou
            return refused
        rows = action_rows(game)
        summary = build_summary(game, seats, rows)
        story = match_story(game, seats, rows, summary['commander_owners'])
        my_seat = next((seat for seat in seats if seat.player_id == player.id), None)
        finished = game.status == 'finished'
        titles = (game.table_state or {}).get('titles') or {}

        for seat in seats:
            seat.result = seat_result(game, seat)
            seat.exit = summary['exits'].get(seat.id)
            seat.numbers = summary['numbers'][seat.id]
            seat.numbers.update({key: story['digest']['seats'][seat.seat_position][key] for key in ('lands', 'searches')})
            seat.damage = summary['damage_taken'][seat.id]
            seat.marks = [
                {'color': color, 'label': label, 'amount': int((seat.counters or {}).get(color) or 0)}
                for color, label in COUNTER_LABELS.items() if int((seat.counters or {}).get(color) or 0) > 0
            ]
            seat.commanders = summary['casts'].get(seat.id) or [
                {'name': card.name, 'image': card.image_normal or '', 'casts': 0}
                for card in (seat.deck.commander, seat.deck.partner_commander) if card
            ]
            seat.is_monarch = titles.get('monarch') == seat.seat_position
            seat.has_initiative = titles.get('initiative') == seat.seat_position
            seat.is_active = not finished and seat.seat_position == game.active_player_seat
            turns = seat.numbers['turns']
            seat.turn_average = format_duration(seat.numbers['turn_seconds'] / turns) if turns else None

            if seat.result == RESULT_WON:
                seat.state = ('Venceu', 'chip-brass', 'trophy')
            elif seat.exit:
                seat.state = (EXIT_CAUSES[seat.exit['cause']], 'chip-blood',
                              'flag' if seat.exit['cause'] == 'concede' else 'skull')
            elif not seat.is_alive:
                seat.state = ('Eliminado', 'chip-blood', 'skull')
            elif seat.result == RESULT_LIVE:
                seat.state = ('Em jogo', 'chip-moss', 'play')
            elif seat.result == RESULT_NONE:
                seat.state = ('Sem resultado', '', 'minus-circle')
            else:
                seat.state = ('Derrotado', 'chip-blood', 'skull')

        # Vencedor primeiro, depois quem ficou de pe, depois quem saiu (o ultimo a sair antes)
        exits_total = len(summary['exits'])

        def place(seat):
            if seat.result == RESULT_WON:
                return (0, 0)
            if seat.is_alive:
                return (1, seat.seat_position)
            if seat.exit:
                return (2, exits_total - seat.exit['order'])
            return (3, seat.seat_position)
        ranked = sorted(seats, key=place)

        number_rows = [
            {'label': label, 'hint': hint, 'cells': [seat.numbers[key] for seat in seats]}
            for key, label, hint in NUMBER_ROWS if any(seat.numbers[key] for seat in seats)
        ]
        if any(seat.turn_average for seat in seats):
            number_rows.append({'label': 'Tempo médio por turno', 'hint': 'Do começo do turno até passar a vez',
                                'cells': [seat.turn_average or '–' for seat in seats]})

        # Dano de comandante por par: quem bateu em quem, do maior para o menor
        pairs = sorted(
            ({'attacker': hit['owner'], 'target': seat, 'name': hit['name'], 'amount': hit['amount'],
              'lethal': hit['lethal'], 'share': min(round(100 * hit['amount'] / 21), 100)}
             for seat in seats for hit in seat.damage if hit['owner']),
            key=lambda pair: -pair['amount'])

        # Cartas mais mexidas: a imagem vem das listas dos decks da partida
        top_cards = story['top_cards']
        if top_cards:
            from decks.models import DeckCard
            found = {card.name: card for seat in seats
                     for card in (seat.deck.commander, seat.deck.partner_commander) if card}
            lands = set()
            for name, card_id, image, type_line in DeckCard.objects.filter(
                    deck_id__in={seat.deck_id for seat in seats}, card__name__in=[c['name'] for c in top_cards],
            ).values_list('card__name', 'card_id', 'card__image_normal', 'card__type_line'):
                if is_land(type_line):
                    lands.add(name)
                found.setdefault(name, {'id': card_id, 'image_normal': image})
            # Terreno baixado em outra fileira da mesa nao entra nas cartas mais mexidas
            top_cards = [card for card in top_cards if card['name'] not in lands][:8]
            for card in top_cards:
                match = found.get(card['name'])
                card['id'] = (match['id'] if isinstance(match, dict) else match.id) if match else None
                card['image'] = ((match['image_normal'] if isinstance(match, dict) else match.image_normal) or '') if match else ''

        winner = game.winner if finished and game.winner_id else None
        hero_seat = next((seat for seat in seats if winner and seat.id == winner.id), ranked[0] if ranked else None)
        closing = summary['closing']

        # PAGINAS: o tipo da partida, quem a tirou do historico e o que este jogador pode fazer
        from .history import KEEP_HOURS, PURGE_KINDS, SOLO_KEEP_DAYS, can_remove, purge_time, removal_of, removed_at
        removal = removal_of(game)
        solo = solo_details(game, seats, my_seat) if game.kind == 'solo' else None
        if request.session.get(HISTORY_NOTICE_KEY) == str(game.id):
            request.session.pop(HISTORY_NOTICE_KEY, None)    # o aviso desta pagina e o bloco fixo dela
        return render(request, 'game/game_summary.html', {
            'game': game,
            'solo': solo,
            'tournament_url': match_url(game),   # MESA-LIMITADA
            'can_remove': can_remove(game, my_seat),
            'removal': removal,
            'removal_at': removed_at(game) if removal else None,
            'can_restore': bool(removal and my_seat and game.kind == 'test'),
            'purge_at': purge_time(game, summary['last_play']) if finished and game.kind in PURGE_KINDS else None,
            'keep_hours': KEEP_HOURS,
            'solo_keep_days': SOLO_KEEP_DAYS,
            'title': game.table_title,
            'seats': seats,
            'ranked': ranked,
            'my_seat': my_seat,
            'finished': finished,
            'winner_seat': hero_seat if winner else None,
            'no_result': finished and not winner,
            'closing': closing,
            'active_seat': next((seat for seat in seats if seat.is_active), None),
            'hero_art': next((c['image'] for c in (hero_seat.commanders if hero_seat else []) if c['image']), ''),
            'duration': format_duration(summary['seconds']) if summary['plays'] > 1 else None,
            'last_play': summary['last_play'],
            'turn_average': format_duration(summary['turn_average']) if summary['turns_measured'] else None,
            'log_total': summary['log_total'],
            'number_rows': number_rows,
            'has_damage': any(seat.damage for seat in seats),
            'show_life_chart': summary['life_events'] >= 2,
            'story': story,
            'pairs': pairs,
            'top_cards': top_cards,
            'show_pace': len(story['pace']) >= 3,
            'page_data': {
                'players': [{
                    'seat': seat.seat_position, 'nickname': seat.player.nickname,
                    'photo_url': seat.player.photo_url, 'avatar_color': seat.player.avatar_color or '#c9a24b',
                    'life': seat.life,
                } for seat in seats],
                'life': {seat.seat_position: summary['life_series'][seat.id] for seat in seats},
                'last_turn': summary['last_turn'],
                'pace': story['pace'],
                'groups': [[key, label] for key, label, _types in LOG_GROUPS] + [['other', 'Outras']],
                'log': summary['log'],
            },
            'active_page': 'lobby',
        })


class GameReplayView(View):
    """REPLAY: a partida turno a turno (mesa gravada no fim de cada turno + jogadas do registro).

    So leitura. Ve quem pode ver a pagina da partida (qualquer perfil com o acesso da mesa).
    Com a partida em andamento, vai ate o ultimo turno ja terminado: o retrato so tem o que
    quem assiste ve, entao nao mostra mao nem biblioteca de ninguem.
    """

    def get(self, request, game_id):
        from .replay import replay_data
        from .stats import action_rows

        player = get_current_player(request)
        if not player:
            return redirect('login')

        game = Game.objects.select_related('winner__player').filter(id=game_id).first()
        if game is None:   # PAGINAS: partida apagada
            return game_gone(request)
        seats = list(game.players.select_related('player', 'deck__commander'))
        refused = solo_stranger(request, game, next((seat for seat in seats if seat.player_id == player.id), None))
        if refused:   # PAGINAS: replay de partida contra a maquina so para quem jogou
            return refused
        data = replay_data(game, seats, action_rows(game))
        finished = game.status == 'finished'
        winner = game.winner if finished and game.winner_id else None
        return render(request, 'game/game_replay.html', {
            'game': game,
            'title': game.table_title,
            'seats': seats,
            'my_seat': next((seat for seat in seats if seat.player_id == player.id), None),
            'finished': finished,
            'winner': winner,
            'no_result': finished and not winner,
            'has_frames': data['frames'] > 0,
            'page_data': data,
            'active_page': 'lobby',
        })

