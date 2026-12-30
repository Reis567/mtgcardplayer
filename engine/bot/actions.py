"""BOT: as acoes de mesa que existem por causa dos bots, e o que vai para a tela.

Do bot (so aceitas quando quem age e o proprio servidor, por Actor):
    bot_say      linha do registro escrita pelo bot
    bot_tap      vira ou desvira varias cartas de uma vez, sem uma linha de registro por carta
                 (e, com `counter`, acerta um marcador de uma carta de uma vez: lealdade, X marcadores)

Do humano sentado numa partida com bot:
    bot_control  comecar, pausar, continuar, forcar o bot a passar, ritmo
    bot_block    resposta ao ataque de um bot (bloqueadores por atacante)
    bot_attack   declarar ataque contra um bot (o bot bloqueia conforme o nivel)
    bot_preview  a conta de um bloqueio ou de um ataque, sem mexer na mesa
    bot_bury     mover de uma vez as criaturas do humano que morreram no combate
"""
from . import LEVEL_NAMES, LIMITS, level_name
from . import seats as S
from .view import bot_state

BOT_ONLY = frozenset(['bot_say', 'bot_tap'])
HUMAN = frozenset(['bot_control', 'bot_block', 'bot_attack', 'bot_preview', 'bot_bury'])
ACTIONS = BOT_ONLY | HUMAN
LOG_KINDS = frozenset(['manual', 'cast_spell', 'attack', 'block', 'damage', 'concede'])
FEED_SIZE = 40          # pedido da bot-tela: quem recarrega no meio da rodada ve a rodada inteira


def refuse(error, code='bot'):
    return {'success': False, 'private': True, 'code': code, 'error': error}


def handle(consumer, action, data, game, game_player):
    from game.models import GameAction, GameObject
    is_bot = bool(getattr(consumer, 'is_bot_actor', False))
    state = bot_state(game.table_state)
    if not state.get('seats'):
        return {'success': False, 'error': 'Esta partida não tem bot.'}

    if action in BOT_ONLY:
        if not is_bot:
            return {'success': False, 'error': 'Unknown action'}
        if action == 'bot_say':
            kind = data.get('kind') if data.get('kind') in LOG_KINDS else 'manual'
            extra = data.get('data') if isinstance(data.get('data'), dict) else {}
            GameAction.objects.create(
                game=game, action_type=kind, player=game_player, data={**extra, 'bot': True},
                display_text=str(data.get('text') or '')[:600], turn_number=game.turn_number, phase=game.current_phase)
            return {'success': True}
        ids = [str(item) for item in (data.get('object_ids') or [])][:200]
        if ids:
            GameObject.objects.filter(game=game, id__in=ids, zone='battlefield').update(is_tapped=bool(data.get('tapped')))
        if data.get('lose') is not None:
            # 21 de dano de um mesmo comandante: o jogador sai da partida (a mesma regra vale para o bot)
            from game.models import GamePlayer
            loser = GamePlayer.objects.filter(game=game, seat_position=data.get('lose'), is_alive=True).first()
            if loser is not None:
                loser.is_alive = False
                loser.has_lost = True
                loser.save(update_fields=['is_alive', 'has_lost'])
                consumer._check_winner(game)
        counter = data.get('counter')
        if isinstance(counter, dict):
            # Marcador posto de uma vez so (lealdade de planeswalker, X marcadores ao entrar)
            obj = GameObject.objects.filter(game=game, id=str(counter.get('object_id') or ''), zone='battlefield').first()
            kind = str(counter.get('type') or '')[:30]
            if obj is not None and kind:
                counters = dict(obj.counters or {})
                counters[kind] = max(0, min(999, int(counter.get('value') or 0)))
                obj.counters = counters
                obj.save(update_fields=['counters'])
        return {'success': True}

    if is_bot or str(game_player.seat_position) in state['seats']:
        return {'success': False, 'error': 'Unknown action'}
    if action == 'bot_control':
        return control(consumer, data, game, game_player, state)
    from . import fight
    if not game_player.is_alive:
        return refuse('Você já saiu desta partida.')
    if game.status == 'finished':
        return refuse('Esta partida já terminou.')
    if action == 'bot_block':
        return fight.human_blocks(consumer, game, game_player, data)
    if action == 'bot_preview':
        return fight.preview(game, game_player, data)
    if action == 'bot_bury':
        return fight.bury(consumer, game, game_player, data)
    return fight.human_attacks(consumer, game, game_player, data)


def control(consumer, data, game, game_player, state):
    from game.models import GameAction
    op = data.get('op')
    nick = game_player.player.nickname

    def log(text, **extra):
        GameAction.objects.create(
            game=game, action_type='manual', player=game_player, data={'bot': True, 'control': op, **extra},
            display_text=text[:250], turn_number=game.turn_number, phase=game.current_phase)

    if op == 'start':
        if state.get('started'):
            return {'success': True}
        # SALA: com mais de uma pessoa, os bots so comecam quando todas ficaram com a mao (ou quando quem ja ficou
        # manda comecar sem esperar: `now`)
        people = {gp.seat_position: gp.player.nickname for gp in game.players.select_related('player').filter(is_alive=True)
                  if str(gp.seat_position) not in state['seats']}

        def ready(saved):
            done = set(saved.get('ready') or ()) | {game_player.seat_position}
            waiting = [] if data.get('now') and game_player.seat_position in (saved.get('ready') or ()) else sorted(set(people) - done)
            saved['ready'] = sorted(done)
            if not waiting:
                saved['started'] = True
            return waiting
        waiting = S.change(game.id, ready)
        if len(people) > 1 and game_player.seat_position not in (state.get('ready') or ()):
            log('%s ficou com a mão inicial' % nick)
        if not waiting:
            log('Todos com a mão escolhida: a partida começou' if len(people) > 1 and not data.get('now')
                else '%s começou a partida%s' % (nick, ' sem esperar os outros' if len(people) > 1 else ' contra a máquina'))
        return {'success': True}
    if op in ('pause', 'resume'):
        paused = op == 'pause'
        # bot-tela, passo a passo: `one` = solta so uma jogada ('play') ou ate o fim do turno ('turn'); runner._after para
        one = data.get('one') if op == 'resume' and data.get('one') in ('play', 'turn') else None
        if bool(state.get('paused')) != paused or one or state.get('one'):
            def change(saved):
                saved['paused'] = paused
                saved.pop('one', None)
                if one:
                    saved['one'] = {'what': one, 'key': '%s:%s' % (game.turn_number, game.active_player_seat)}
            S.change(game.id, change)
            # bot-tela: o "passo a passo" da tela pausa e solta a cada jogada do bot; com `quiet` nao escreve no registro
            if not data.get('quiet'):
                log('%s %s' % (nick, 'pausou os bots' if paused else 'soltou os bots'))
        return {'success': True}
    if op == 'speed':
        speed = data.get('speed')
        if speed not in S.SPEEDS:
            return refuse('Ritmo desconhecido.')
        S.change(game.id, lambda saved: saved.update(speed=speed))
        return {'success': True}
    if op == 'counter':
        # CEREBRO: liga ou desliga a anulacao dos bots no meio da partida (nao volta com o desfazer)
        allowed = bool(data.get('on'))
        if (state.get('counter') is not False) != allowed:
            S.change(game.id, lambda saved: saved.update(counter=allowed))
            log('%s %s' % (nick, 'deixou os bots anularem mágicas' if allowed else 'proibiu os bots de anular mágicas'))
        return {'success': True}
    if op == 'answer':
        from . import windows
        return windows.answer(consumer, data, game, game_player, state, log, refuse)
    if op == 'pass':
        # Forcar o bot da vez a passar: larga o que estiver fazendo (ate um ataque esperando bloqueio)
        seat = game.active_player_seat
        if str(seat) not in state['seats']:
            return refuse('Não é a vez de um bot.')
        owner = game.players.select_related('player').filter(seat_position=seat).first()
        S.change(game.id, lambda saved: saved.pop('combat', None))
        from . import windows
        windows.drop(game.id)
        log('%s forçou %s a passar o turno' % (nick, owner.player.nickname if owner else 'o bot'))
        game.refresh_from_db()
        return consumer._advance_turn(game, game_player)
    return refuse('Comando desconhecido.')


# ---------------------------------------------------------------- registro da mesa
LOG_SIZE = 50            # o mesmo tamanho do registro de uma partida sem bot
LOG_SCAN = 400           # quantas linhas olhar para achar as 50 que ficam
MECHANICAL = frozenset(['tap', 'untap', 'zone_change', 'phase_change', 'manual'])


def recent_actions(game, table, rows):
    """O registro que vai para a tela numa partida com bot.

    O bot joga pelas acoes de mesa, e cada uma escreve a sua linha: uma magica de tres manas vira
    seis linhas (tres "virou", o pagamento, o "moveu de hand para battlefield" e a jogada). Aqui as
    linhas mecanicas DELE saem da lista da tela e fica a linha clara de cada jogada ("jogou o
    terreno", "conjurou X por {custo}: efeito", "Combate: ..."). Nada e apagado: desfazer, replay e
    historico continuam com todas. As linhas dos humanos nao mudam."""
    seats = bot_state(table).get('seats') or {}
    if not seats:
        return rows
    from game.models import GameAction
    bots = set(game.players.filter(seat_position__in=[int(seat) for seat in seats if str(seat).isdigit()])
               .values_list('id', flat=True))
    kept = []
    for action in GameAction.objects.filter(game=game).order_by('-timestamp')[:LOG_SCAN]:
        data = action.data if isinstance(action.data, dict) else {}
        if action.player_id in bots and not data.get('bot'):
            if action.action_type in MECHANICAL or (action.action_type == 'cast_spell' and data.get('autopay')):
                continue
        kept.append({
            'id': str(action.id), 'action_type': action.action_type, 'display_text': action.display_text,
            'turn_number': action.turn_number, 'phase': action.phase, 'timestamp': action.timestamp.isoformat(),
        })
        if len(kept) >= LOG_SIZE:
            break
    return kept


# ---------------------------------------------------------------- estado para a tela
def public_state(game, table, players):
    """O que entra no estado da mesa (get_game_state): {'bot': None} quando a partida nao tem bot."""
    state = bot_state(table)
    saved_seats = state.get('seats') or {}
    if not saved_seats:
        return {'bot': None}
    from game.models import GameAction
    seats = {}
    humans_alive = False
    combat = state.get('combat')
    if not (isinstance(combat, dict) and combat.get('turn') == game.turn_number):
        combat = None
    started = bool(state.get('started')) or game.turn_number > 1
    for player in players:
        key = str(player['seat_position'])
        if not isinstance(saved_seats.get(key), dict):
            humans_alive = humans_alive or bool(player.get('is_alive'))
    for player in players:
        key = str(player['seat_position'])
        saved = saved_seats.get(key)
        if not isinstance(saved, dict):
            continue
        level = saved.get('level') or ''
        mine = game.active_player_seat == player['seat_position'] and game.status != 'finished'
        seats[key] = {
            'level': level, 'level_name': 'Boneco' if saved.get('dummy') else level_name(level), 'dummy': bool(saved.get('dummy')),
            # start, main1, combat, blocks (esperando os bloqueios do humano), main2, end; '' fora da vez dele
            # (a vez acabou de chegar e ele ainda nao deu o primeiro passo: ja e 'start')
            'stage': '' if not mine else (saved.get('stage') or 'start') if saved.get('turn') == game.turn_number else 'start',
            'thinking': bool(mine and started and humans_alive and not state.get('paused') and combat is None and not state.get('ask')
                             and player.get('is_alive')),
        }
    try:
        from .fight import all_units
        units, idle = all_units(game)
    except Exception:
        import logging
        logging.getLogger('engine.bot').exception('falha ao montar as criaturas da partida %s', game.id)
        units, idle = {}, {}
    feed = []
    rows = GameAction.objects.filter(game=game, data__bot=True).order_by('-timestamp')[:FEED_SIZE + 20]
    rows = [row for row in rows if not (isinstance(row.data, dict) and row.data.get('undone'))][:FEED_SIZE]     # CEREBRO
    for row in rows:
        data = row.data if isinstance(row.data, dict) else {}
        feed.append({
            'id': str(row.id), 'text': row.display_text, 'turn': row.turn_number, 'seat': data.get('seat'),
            'card': data.get('card') or '', 'image': data.get('image') or '', 'card_id': data.get('card_id') or '',
            'marks': data.get('marks') or [], 'todo': data.get('todo') or [], 'unread': data.get('unread') or [],
            'problem': bool(data.get('problem')), 'control': data.get('control') or '',
            # CEREBRO: anulacao ({by, with, spell, spell_id, spell_image, spell_seat, to}), gatilho de permanente
            # ({applied, event, text} ou {applied: False[, capped]}) e magica do bot que outro bot anulou
            'counter': data.get('counter') if isinstance(data.get('counter'), dict) else None,
            'trigger': data.get('trigger') if isinstance(data.get('trigger'), dict) else None,
            'countered': bool(data.get('countered')),
        })
    last = state.get('last') if isinstance(state.get('last'), dict) else None
    from . import windows
    asked = windows.public(game, state, players)
    return {'bot': {
        **asked,               # a pergunta "resolve?" aberta e o que cada pessoa escolheu ser perguntada
        'seats': seats,
        'started': started,
        'ready': [] if started else list(state.get('ready') or ()),      # SALA: pessoas que ja ficaram com a mao
        'paused': bool(state.get('paused')),
        'counter': state.get('counter') is not False,      # CEREBRO: os bots (Bom e Hard) podem anular
        'speed': state.get('speed') if state.get('speed') in S.SPEEDS else 'normal',
        'combat': combat,
        'last': last,
        'feed': feed,
        'units': units,
        'idle': idle,        # bot-tela: ainda nao sao criatura (com o motivo em `why`)
        'stopped': not humans_alive,
        'levels': LEVEL_NAMES,
        'limits': list(LIMITS),
    }}
