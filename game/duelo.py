"""Ataque entre pessoas: quem e atacado ve quem vem, escolhe bloqueadores, confere a conta e confirma.

O ataque e o que a mesa ja tinha (acao `declare_attack`: o selo de ataque nas cartas). Aqui ele vira um combate
a espera de cada defensor, no formato que a tela da partida contra a maquina ja desenha (static/js/bot.js), com
a mesma conta de combate (engine/bot/combat.py e fight.py, a mesma do P/R mostrado na carta).

A mesa segue manual. Nada muda sem o toque de quem perde:
  - a vida e o dano de comandante de quem defende so mudam quando ELE confirma;
  - criatura que morreria fica no campo ate o dono manda-la embora (o resultado oferece);
  - "Resolver a mao" larga a conta: o ataque continua marcado e cada um ajusta o que quiser.

table_state['duelo'] = {'turn', 'by_hand': [ids de combate largados], 'lasts': [resultados deste turno], 'n'}
"""
import hashlib
import uuid

from . import gente

KEY = 'duelo'
KEPT = 6          # resultados do turno guardados (seis jogadores: cada defensor tem o seu)


def saved(table, turn):
    now = table.get(KEY)
    return now if isinstance(now, dict) and now.get('turn') == turn else {'turn': turn, 'by_hand': [], 'lasts': [], 'n': 0}


def declared(table, turn):
    """{id da carta: assento atacado} do turno inteiro: passar da fase de combate nao rouba a resposta do defensor."""
    now = table.get('attacks')
    if not isinstance(now, dict) or now.get('turn') != turn or not isinstance(now.get('by'), dict):
        return {}
    return now['by']


def pending(table, turn, seat_of_card, alive):
    """Os ataques sem resposta: [{'id', 'attacker_seat', 'defender_seat', 'ids'}]. seat_of_card: {id em campo: assento}."""
    groups = {}
    for card_id, target in declared(table, turn).items():
        source = seat_of_card.get(card_id)
        if source is None or target is None or source == target or target not in alive or source not in alive:
            continue
        groups.setdefault((source, target), []).append(card_id)
    now = saved(table, turn)
    out = []
    for (source, target), ids in sorted(groups.items()):
        sig = '%s|%s|%s|%s|%s' % (turn, now.get('n') or 0, source, target, ','.join(sorted(ids)))
        combat_id = 'h' + hashlib.sha1(sig.encode()).hexdigest()[:10]
        out.append({'id': combat_id, 'attacker_seat': source, 'defender_seat': target, 'ids': sorted(ids),
                    'by_hand': combat_id in (now.get('by_hand') or [])})
    return out


def _seats(game):
    from .models import GameObject
    return {str(card_id): seat for card_id, seat in GameObject.objects.filter(
        game=game, zone='battlefield').values_list('id', 'controller__seat_position')}


def state(game, table, players):
    """O que entra em gameState.gente: os combates esperando resposta, os resultados do turno e as criaturas."""
    base = {'combats': [], 'lasts': saved(table, game.turn_number).get('lasts') or [], 'units': None, 'idle': {}}
    if game.status == 'finished' or not declared(table, game.turn_number):
        return base
    alive = {player['seat_position'] for player in players if player['is_alive']}
    waits = [one for one in pending(table, game.turn_number, _seats(game), alive) if not one['by_hand']]
    if not waits:
        return base
    from engine.bot import fight
    units, idle = fight.all_units(game)
    names = {player['seat_position']: player['nickname'] for player in players}
    for one in waits:
        # atacante que ainda nao e criatura (veiculo tripulado a mao) tambem ataca
        attackers = [units.get(card_id) or idle.get(card_id) for card_id in one['ids']]
        attackers = [unit for unit in attackers if unit]
        if attackers:
            base['combats'].append({'id': one['id'], 'turn': game.turn_number, 'attacker_seat': one['attacker_seat'],
                                    'attacker_name': names.get(one['attacker_seat'], ''), 'defender_seat': one['defender_seat'],
                                    'attackers': attackers})
    if base['combats']:
        base.update(units=units, idle=idle)
    return base


def refuse(error, code='combat'):
    return {'success': False, 'private': True, 'code': code, 'error': error}


def _read(game, seat, data):
    """(recusa, None) ou (None, (combate, view, atacantes, bloqueios, ajustes)): a leitura e a do combate contra o bot."""
    from engine.bot import fight
    table = game.table_state or {}
    alive = set(game.players.filter(is_alive=True).values_list('seat_position', flat=True))
    combat = next((one for one in pending(table, game.turn_number, _seats(game), alive)
                   if one['id'] == data.get('combat_id') and one['defender_seat'] == seat), None)
    if combat is None:
        return refuse('Esse ataque mudou ou já foi resolvido.', 'gone'), None
    shaped = {'id': combat['id'], 'turn': game.turn_number, 'attacker_seat': combat['attacker_seat'], 'defender_seat': seat,
              'attackers': [{'id': card_id} for card_id in combat['ids']]}
    return fight.read_blocks(game, None, data, combat=shaped, seat=seat)


def handle(consumer, action, data, game, game_player):
    """As acoes bot_preview, bot_block e bot_bury numa mesa sem bots."""
    from engine.bot import fight
    from engine.bot.combat import resolve
    if action not in ('bot_preview', 'bot_block', 'bot_bury'):
        return {'success': False, 'error': 'Esta partida não tem bot.'}
    if game.status == 'finished':
        return refuse('Esta partida já terminou.')
    if action == 'bot_bury':
        return fight.bury(consumer, game, game_player, data)
    if not game_player.is_alive:
        return refuse('Você já saiu desta partida.')
    refused, found = _read(game, game_player.seat_position, data)
    if action == 'bot_preview':
        if refused:
            if refused.get('code') == 'illegal':
                return {'success': True, 'private': True, 'preview': {'rows': [], 'problem': refused['error']}}
            return refused
        combat, view, attackers, assign, flags = found
        summary = fight.summarize(view, combat['attacker_seat'], combat['defender_seat'], attackers, assign, resolve(attackers, assign))
        return {'success': True, 'private': True, 'preview': {**summary, 'problem': '', 'adjusted': bool(flags), 'forced': bool(flags.forced)}}
    if refused:
        return refused
    if data.get('manual') is True:
        return by_hand(consumer, game, game_player, found[0])
    return settle(consumer, game, game_player, found)


def by_hand(consumer, game, game_player, combat):
    from realtime.consumers import update_table
    from .models import GameAction

    def change(table):
        now = dict(saved(table, game.turn_number))
        now['by_hand'] = (now.get('by_hand') or [])[-20:] + [combat['id']]
        table[KEY] = now
    update_table(game.id, change)
    attacker = game.players.select_related('player').get(seat_position=combat['attacker_seat'])
    GameAction.objects.create(
        game=game, action_type='manual', player=game_player, data={'by_hand': True},
        display_text=f'{game_player.player.nickname} vai resolver à mão o ataque de {attacker.player.nickname}',
        turn_number=game.turn_number, phase=game.current_phase)
    return {'success': True, 'combat': None, 'undo_label': 'resposta ao ataque'}


def settle(consumer, game, game_player, found):
    """O defensor confirmou: a vida dele, o dano de comandante e o vinculo com a vida entram; os mortos esperam o dono."""
    from engine.bot import fight
    from engine.bot.combat import resolve
    from realtime.consumers import update_table
    from .models import GameAction, GamePlayer
    combat, view, attackers, assign, flags = found
    source, seat = combat['attacker_seat'], game_player.seat_position
    outcome = resolve(attackers, assign)
    summary = fight.summarize(view, source, seat, attackers, assign, outcome)

    lines = []      # linhas de vida escritas antes da do combate: o replay as desfaz juntas

    def do(action, data):
        lines.append(action)
        result = consumer._execute_game_action(action, data)
        if not (isinstance(result, dict) and result.get('success')):
            raise ValueError(f'combate entre pessoas: {action} recusada: {result}')
    # o vinculo com a vida e o dano sao ao mesmo tempo: a vida ganha entra antes, para nao eliminar quem sobrevive
    for one, amount in outcome.lifelink.items():
        if amount > 0 and one in view.seats and view.seats[one].alive:
            do('change_life', {'target_seat': one, 'delta': amount})
    rest = outcome.player_damage
    for commander_id, amount in outcome.commander_damage.items():
        do('commander_damage', {'target_seat': seat, 'commander_id': commander_id, 'delta': amount})
        rest -= amount
    if rest > 0:
        do('change_life', {'target_seat': seat, 'delta': -rest})

    units = {unit.id: unit for unit in attackers}
    units.update({blocker.id: blocker for group in assign.values() for blocker in group})
    dead = [{'id': unit.id, 'name': unit.name, 'image': unit.image, 'seat': unit.seat, 'is_commander': unit.is_commander,
             'by': outcome.killed_by.get(unit.id, '')} for unit in units.values() if unit.id in outcome.dead]
    summary.update(id='r' + uuid.uuid4().hex[:10], turn=game.turn_number, dead_bot=[], dead_human=dead,
                   adjusted=bool(flags), forced=bool(flags.forced))
    lost = fight.commander_loss(game.id, seat) if outcome.commander_damage else None
    summary['commander_loss'] = bool(lost)

    names = view.seats
    parts = ['%s bloqueada por %s' % (row['name'], ' e '.join(blocker['name'] for blocker in row['blockers']))
             for row in summary['rows'] if row['blockers']]
    free = [row['name'] for row in summary['rows'] if not row['blockers']]
    if free:
        parts.append('sem bloqueio: ' + fight.short_list(free, 6))
    detail = '; '.join(parts[:7])
    text = 'Combate: %s atacou %s. %s.' % (names[source].nickname, names[seat].nickname, detail[:1].upper() + detail[1:])
    if outcome.player_damage:
        text += ' %s levou %d de dano (%d -> %d)' % (names[seat].nickname, outcome.player_damage, summary['life_before'], summary['life_after'])
        text += ', %d de comandante.' % summary['commander_damage'] if summary['commander_damage'] else '.'
    else:
        text += ' Nenhum dano em %s.' % names[seat].nickname
    if dead:
        text += ' Morrem: %s.' % fight.short_list(['%s (de %s)' % (one['name'], names[one['seat']].nickname) for one in dead], 8)
    if flags:
        text += ' (poder/resistência ajustados à mão)'
    marks = [{'id': row['id'], 'name': row['name'], 'image': row['image'], 'seat': row['seat']} for row in summary['rows']]
    GameAction.objects.create(
        game=game, action_type='damage', player=game_player, turn_number=game.turn_number, phase=game.current_phase,
        display_text=text[:600], data={'attacker': source, 'lines': len(lines), 'combat': summary['id'], **gente.play('combat', marks=marks[:gente.MARKS_MAX])})

    def change(table):
        now = dict(saved(table, game.turn_number))
        now['lasts'] = [one for one in now.get('lasts') or [] if one.get('turn') == game.turn_number][-(KEPT - 1):] + [summary]
        now['n'] = int(now.get('n') or 0) + 1
        table[KEY] = now
        attacks = table.get('attacks')
        if isinstance(attacks, dict):     # este ataque acabou: o selo sai (num combate extra da para atacar de novo)
            gone = set(combat_ids)
            table['attacks'] = {**attacks, 'by': {key: value for key, value in (attacks.get('by') or {}).items() if key not in gone}}
    combat_ids = [item['id'] for item in combat['attackers']]
    update_table(game.id, change)
    if lost:
        loser = GamePlayer.objects.filter(game=game, seat_position=seat, is_alive=True).first()
        if loser is not None:
            GameAction.objects.create(
                game=game, action_type='manual', player=game_player, turn_number=game.turn_number, phase=game.current_phase,
                data={'loser': seat, 'rule_loss': 'commander', 'commander': lost[0]},
                display_text='%s %s e perdeu' % (names[seat].nickname, fight.RULE_LOSS['commander']))
            loser.is_alive, loser.has_lost = False, True
            loser.save(update_fields=['is_alive', 'has_lost'])
            game.refresh_from_db()
            consumer._check_winner(game)
    return {'success': True, 'combat': summary['id'], 'undo_label': 'resposta ao ataque'}
