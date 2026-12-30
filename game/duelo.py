"""Ataque entre pessoas: quem e atacado escolhe bloqueadores, os dois conferem a conta e so entao ela vale.

O ataque e o que a mesa ja tinha (acao `declare_attack`: o selo de ataque nas cartas), agora tambem num planeswalker
ou numa batalha. Aqui ele vira um combate a espera de cada defensor, no formato que a tela da partida contra a maquina
ja desenha (static/js/bot.js e duelo.js), com a mesma conta (engine/bot/combat.py e fight.py). Vale tambem na mesa que
tem bots: so entre pessoas; ataque de bot e ataque em bot seguem em engine/bot/fight.py.

    1. o defensor propoe os bloqueios (`duel_block`) ........ nada muda na mesa
    2. ha espaco para truques: a conta e refeita a cada jogada, e quem ja tinha confirmado confirma de novo se o
       resultado mudou (`sig`)
    3. os dois confirmaram a MESMA conta (`duel_ok`) ........ vida, dano de comandante, veneno, lealdade e dano marcado

A mesa segue manual:
  - criatura que morreria fica no campo ate o dono manda-la embora (o resultado oferece);
  - "Resolver a mao" (qualquer um dos dois) larga a conta: o ataque continua marcado e cada um ajusta o que quiser;
  - a pessoa pode deixar guardado: perguntar, aplicar direto (nao me espere) ou sempre a mao;
  - quem ataca some: depois de WAIT segundos o defensor, que e quem perde, aplica sozinho.

table_state['duelo'] = {'turn', 'by_hand': [ids largados], 'hands': [[par, ids]], 'lasts': [resultados do turno], 'n',
                        'offers': {'0>1': {'ids', 'blocks', 'pt', 'warn', 'ok': {assento: sig}, 'at', 'back'}}}
table_state['prefs'][assento]['duel'] = ask | quick | hand       (o desfazer nao mexe nas preferencias)
table_state['goad'] = {id da criatura: {assento de quem incitou: turno}}      (some no proximo turno de quem incitou)
"""
import hashlib
import json
import time
import uuid

from . import gente

KEY = 'duelo'
KEPT = 6          # resultados do turno guardados (seis jogadores: cada defensor tem o seu)
WAIT = 30         # segundos ate o defensor poder aplicar sem a resposta de quem atacou
WAYS = ('ask', 'quick', 'hand')
ACTIONS = frozenset(['duel_block', 'duel_ok', 'duel_back', 'duel_adjust', 'duel_hand', 'duel_way', 'duel_goad'])
UNDO = {'duel_block': 'combate', 'duel_ok': 'combate', 'duel_hand': 'resposta ao ataque', 'duel_goad': 'marca de incitar'}


def is_mine(combat_id):
    """Os combates entre pessoas tem id proprio ('h...'; os do bot comecam com 'c')."""
    return isinstance(combat_id, str) and combat_id.startswith('h')


def saved(table, turn):
    now = table.get(KEY)
    return now if isinstance(now, dict) and now.get('turn') == turn else {'turn': turn, 'by_hand': [], 'lasts': [], 'n': 0}


def way_of(table, seat):
    mine = ((table or {}).get('prefs') or {}).get(str(seat))
    way = mine.get('duel') if isinstance(mine, dict) else ''
    return way if way in WAYS else 'ask'


def bot_seats(table):
    bot = (table or {}).get('bot')
    return {int(seat) for seat in ((bot.get('seats') if isinstance(bot, dict) else None) or {}) if str(seat).isdigit()}


def declared(table, turn):
    """{id da carta: assento atacado} do turno inteiro: passar da fase de combate nao rouba a resposta do defensor."""
    now = table.get('attacks')
    if not isinstance(now, dict) or now.get('turn') != turn or not isinstance(now.get('by'), dict):
        return {}
    return now['by']


def aims(table, turn):
    """{id do atacante: id do planeswalker ou da batalha atacada}."""
    now = table.get('attacks')
    return dict(now['at']) if isinstance(now, dict) and now.get('turn') == turn and isinstance(now.get('at'), dict) else {}


def pending(table, turn, seat_of_card, alive):
    """Os ataques sem resposta: [{'id', 'key', 'attacker_seat', 'defender_seat', 'ids', 'by_hand'}]. seat_of_card: {id em campo: assento}."""
    groups, bots = {}, bot_seats(table)
    for card_id, target in declared(table, turn).items():
        source = seat_of_card.get(card_id)
        if source is None or target is None or source == target or target not in alive or source not in alive:
            continue
        if source in bots or target in bots:
            continue
        groups.setdefault((source, target), []).append(card_id)
    now = saved(table, turn)
    out = []
    for (source, target), ids in sorted(groups.items()):
        sig = '%s|%s|%s|%s|%s' % (turn, now.get('n') or 0, source, target, ','.join(sorted(ids)))
        combat_id, key = 'h' + hashlib.sha1(sig.encode()).hexdigest()[:10], '%d>%d' % (source, target)
        # largado a mao: vale enquanto nao entrar atacante novo (o que saiu do campo nao reabre a pergunta)
        left = any(pair == key and set(ids) <= set(old) for pair, old in now.get('hands') or [])
        out.append({'id': combat_id, 'key': key, 'attacker_seat': source, 'defender_seat': target, 'ids': sorted(ids),
                    'by_hand': left or combat_id in (now.get('by_hand') or []) or way_of(table, target) == 'hand'})
    return out


def offer_of(table, turn, combat):
    """Os bloqueios propostos para este ataque; entrou atacante novo, a proposta nao vale mais."""
    offer = (saved(table, turn).get('offers') or {}).get(combat['key'])
    return offer if isinstance(offer, dict) and set(combat['ids']) <= set(offer.get('ids') or []) else None


def _seats(game):
    from .models import GameObject
    return {str(card_id): seat for card_id, seat in GameObject.objects.filter(
        game=game, zone='battlefield').values_list('id', 'controller__seat_position')}


def deal(game, table, view, combat, offer):
    """A conta de agora com os bloqueios propostos: {'attackers', 'assign', 'held', 'outcome', 'summary', 'sig', 'adjusted'}.

    Le a mesa na hora: truque, remocao e ajuste no lapis ja entram. Bloqueador que saiu do campo nao desfaz o bloqueio."""
    from engine.bot import fight
    from engine.bot.combat import resolve
    pt = fight.clean_pt(offer.get('pt'))
    perms = {perm.id: perm for perm in view.field}
    attackers = [fight.unit_of(perms[card_id], pt) for card_id in combat['ids'] if card_id in perms]
    assign, held = {}, set()
    for attacker in attackers:
        ids = (offer.get('blocks') or {}).get(attacker.id) or []
        group = [fight.unit_of(perms[one], pt) for one in ids
                 if one in perms and perms[one].seat == combat['defender_seat'] and perms[one].is_creature]
        if group:
            assign[attacker.id] = group
        if ids:
            held.add(attacker.id)
    prepare(game, table, view, combat, attackers, assign)
    outcome = resolve(attackers, assign, held=held)
    summary = full_summary(view, combat, attackers, assign, outcome, offer.get('warn') or {})
    for row in summary['rows']:
        row['held'] = row['id'] in held and not row['blockers']
    facts = [[(row['id'], row['power'], row['toughness'], row['died'], row['to_player'], row['to_aim'], row['held'],
               [(one['id'], one['power'], one['toughness']) for one in row['blockers']], sorted(row['blockers_died']))
              for row in summary['rows']], summary['player_damage'], summary['poison'], summary['drained'], summary['lifelink'],
             summary['lethal'], [(one['id'], one['amount'], one['left']) for one in summary['struck']]]
    everyone = attackers + [one for group in assign.values() for one in group]
    return {'attackers': attackers, 'assign': assign, 'held': held, 'outcome': outcome, 'summary': summary,
            'sig': hashlib.sha1(json.dumps(facts, sort_keys=True).encode()).hexdigest()[:12],
            'adjusted': any(getattr(unit, 'adjusted', False) for unit in everyone)}


def prepare(game, table, view, combat, attackers, assign):
    """O alvo de cada atacante e o dano que ja estava marcado neste turno."""
    from engine.assist import board
    from engine.bot import fight
    fight.aim_at(view, attackers, aims(table, game.turn_number), combat['attacker_seat'], combat['defender_seat'])
    marked = board.end_of_turn(table, game.turn_number)
    for unit in attackers + [one for group in assign.values() for one in group]:
        unit.hurt = int((marked.get(unit.id) or {}).get('dmg') or 0)


def full_summary(view, combat, attackers, assign, outcome, warn=None):
    """O resumo do combate com o bot mais o que so a mesa de pessoas mostra: veneno, dano marcado, planeswalkers."""
    from engine.bot import fight
    seat = combat['defender_seat']
    summary = fight.summarize(view, combat['attacker_seat'], seat, attackers, assign, outcome)
    if warn is not None:      # o aviso e o de quando o bloqueio foi escolhido: virar o bloqueador depois nao o invalida
        for row in summary['rows']:
            row['warning'] = warn.get(row['id'], '') if row['blockers'] else ''
    poison = int(getattr(view.seats[seat].gp, 'poison_counters', 0) or 0)
    after = summary['life_before'] - outcome.player_damage - outcome.drained + int(summary['lifelink'].get(str(seat)) or 0)
    summary.update(life_after=after, poison=outcome.poison, poison_total=poison + outcome.poison, drained=outcome.drained,
                   marked={key: amount for key, amount in outcome.damage.items() if amount > 0 and key not in outcome.dead},
                   shrunk={key: amount for key, amount in outcome.shrunk.items() if key not in outcome.dead})
    if summary['lethal_by'] != 'commander':
        by = 'life' if after <= 0 else 'poison' if outcome.poison and poison + outcome.poison >= 10 else ''
        if not by and summary['lethal_commander']:
            by = 'commander'
        summary.update(lethal=bool(by), lethal_by=by)
    return summary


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
    from engine.bot.view import read_table
    units, idle = fight.all_units(game)
    names = {player['seat_position']: player['nickname'] for player in players}
    aimed, view = aims(table, game.turn_number), None
    shown = _shown_targets(game, aimed)
    for one in waits:
        # atacante que ainda nao e criatura (veiculo tripulado a mao) tambem ataca
        attackers = [units.get(card_id) or idle.get(card_id) for card_id in one['ids']]
        attackers = [{**unit, 'aim': shown[aimed[unit['id']]]} if aimed.get(unit['id']) in shown else unit for unit in attackers if unit]
        if not attackers:
            continue
        combat = {'id': one['id'], 'key': one['key'], 'turn': game.turn_number, 'attacker_seat': one['attacker_seat'],
                  'attacker_name': names.get(one['attacker_seat'], ''), 'defender_seat': one['defender_seat'],
                  'defender_name': names.get(one['defender_seat'], ''), 'attackers': attackers, 'deal': None}
        offer = offer_of(table, game.turn_number, one)
        if offer and offer.get('back'):
            combat['draft'] = {'blocks': offer.get('blocks') or {}, 'pt': offer.get('pt') or {}}
        elif offer:
            view = view or read_table(game)
            now = deal(game, table, view, one, offer)
            combat['deal'] = {**now['summary'], 'sig': now['sig'], 'ok': agreed(table, one, offer, now['sig']), 'at': offer.get('at') or 0,
                              'was_ok': [int(seat) for seat in offer.get('ok') or {}],
                              'pt': offer.get('pt') or {}, 'adjusted': now['adjusted'], 'wait': WAIT}
        base['combats'].append(combat)
    if base['combats']:
        base.update(units=units, idle=idle)
    return base


def _shown_targets(game, aimed):
    from .models import GameObject
    from engine.assist import board
    out = {}
    for obj in GameObject.objects.select_related('card').filter(game=game, id__in=set(aimed.values()), zone='battlefield') if aimed else ():
        info = board.face(obj)
        out[str(obj.id)] = {'id': str(obj.id), 'name': info['name'], 'kind': 'defense' if 'Battle' in (info['type_line'] or '') else 'loyalty'}
    return out


def agreed(table, combat, offer, sig):
    """Os assentos que ja estao de acordo com ESTA conta. Quem escolheu "aplicar direto" (ou ataca e resolve a mao) nao e esperado."""
    out = [seat for seat in (combat['attacker_seat'], combat['defender_seat'])
           if (offer.get('ok') or {}).get(str(seat)) == sig or way_of(table, seat) != 'ask']
    return sorted(set(out))


def table_state(game, table, players):
    """gameState.duelo, em toda mesa: a preferencia de cada um, quem esta incitado, quem ataca planeswalker ou batalha e,
    na mesa que tem bots, os combates entre as pessoas (na mesa so de pessoas eles vao em `gente`)."""
    from engine.bot import limits
    goads = {}
    if (table or {}).get('goad') or ((table or {}).get('bot') or {}).get('goad'):
        goads = {card: sorted(int(seat) for seat in seats if str(seat).isdigit()) for card, seats in limits.goads_of(table).items() if seats}
    out = {'ways': {str(player['seat_position']): way_of(table, player['seat_position']) for player in players},
           'goad': goads, 'at': _shown_aims(game, table), 'combats': []}
    if gente.has_bots(table):
        try:
            out['combats'] = state(game, table, players)['combats']
        except Exception:     # o combate entre pessoas nao pode derrubar a mesa
            import logging
            logging.getLogger('realtime').exception('duelo: falha ao montar os combates da partida %s', game.id)
    return {'duelo': out}


def _shown_aims(game, table):
    now = aims(table, game.turn_number) if table else {}
    shown = _shown_targets(game, now)
    return {card: shown[target] for card, target in now.items() if target in shown}


def refuse(error, code='combat'):
    return {'success': False, 'private': True, 'code': code, 'error': error}


def _find(game, table, wanted):
    """O combate pendente com este id ou este par ('0>1')."""
    alive = set(game.players.filter(is_alive=True).values_list('seat_position', flat=True))
    return next((one for one in pending(table, game.turn_number, _seats(game), alive) if wanted and wanted in (one['id'], one['key'])), None)


def _read(game, seat, data):
    """(recusa, None) ou (None, (combate, view, atacantes, bloqueios, ajustes)): a leitura e a do combate contra o bot."""
    from engine.bot import fight
    table = game.table_state or {}
    combat = _find(game, table, data.get('combat_id'))
    if combat is None or combat['defender_seat'] != seat:
        return refuse('Esse ataque mudou ou já foi resolvido.', 'gone'), None
    shaped = {'id': data.get('combat_id'), 'turn': game.turn_number, 'attacker_seat': combat['attacker_seat'], 'defender_seat': seat,
              'attackers': [{'id': card_id} for card_id in combat['ids']]}
    refused, found = fight.read_blocks(game, None, data, combat=shaped, seat=seat)
    if refused:
        return refused, None
    _, view, attackers, assign, flags = found
    prepare(game, table, view, combat, attackers, assign)
    return None, (combat, view, attackers, assign, flags)


def handle(consumer, action, data, game, game_player):
    """As acoes bot_preview, bot_block e bot_bury entre pessoas."""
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
        summary = full_summary(view, combat, attackers, assign, resolve(attackers, assign))
        return {'success': True, 'private': True, 'preview': {**summary, 'problem': '', 'adjusted': bool(flags), 'forced': bool(flags.forced)}}
    if refused:
        return refused
    combat, view, attackers, assign, flags = found
    if data.get('manual') is True:
        return by_hand(game, game_player, combat)
    # a tela antiga confirma e aplica de uma vez: quem perde e quem confirma
    return settle(consumer, game, game_player, combat, view, attackers, assign, resolve(attackers, assign), bool(flags), list(flags.forced))


# ---------------------------------------------------------------- as acoes novas
def act(consumer, action, data, game, game_player):
    if action == 'duel_way':
        return set_way(game, game_player, data)
    if game.status == 'finished':
        return refuse('Esta partida já terminou.')
    if not game_player.is_alive:
        return refuse('Você já saiu desta partida.')
    if action == 'duel_goad':
        return goad(game, game_player, data)
    if action == 'duel_block':
        return propose(consumer, game, game_player, data)
    table, seat = game.table_state or {}, game_player.seat_position
    combat = _find(game, table, data.get('combat_id'))
    if combat is None or seat not in (combat['attacker_seat'], combat['defender_seat']):
        return refuse('Esse ataque mudou ou já foi resolvido.', 'gone')
    if action == 'duel_hand':
        return by_hand(game, game_player, combat)
    offer = offer_of(table, game.turn_number, combat)
    if offer is None or offer.get('back'):
        return refuse('Os bloqueios ainda estão sendo escolhidos.', 'gone')
    if action == 'duel_back':
        if seat != combat['defender_seat']:
            return refuse('Só quem defende muda os bloqueios.')
        put_offer(game, combat, {**offer, 'back': True, 'ok': {}})
        return {'success': True, 'no_undo': True}
    if action == 'duel_adjust':
        return adjust(game, combat, offer, data)
    return agree(consumer, game, game_player, combat, offer, data)


def put_offer(game, combat, offer):
    from realtime.consumers import update_table

    def change(table):
        now = dict(saved(table, game.turn_number))
        offers = dict(now.get('offers') or {})
        if offer is None:
            offers.pop(combat['key'], None)
        else:
            offers[combat['key']] = offer
        now['offers'] = offers
        table[KEY] = now
    update_table(game.id, change)


def propose(consumer, game, game_player, data):
    """O defensor escolheu os bloqueios. Sem quem esperar, a conta ja vale."""
    from engine.bot import fight
    refused, found = _read(game, game_player.seat_position, data)
    if refused:
        return refused
    combat, view, attackers, assign, flags = found
    if combat['by_hand']:
        return refuse('Este ataque está sendo resolvido à mão.', 'gone')
    from engine.bot.combat import block_problem
    by_id = {unit.id: unit for unit in attackers}
    inside = set(by_id) | {one.id for group in assign.values() for one in group}
    offer = {'ids': combat['ids'], 'blocks': {key: [one.id for one in group] for key, group in assign.items()},
             'pt': {key: list(value) for key, value in fight.clean_pt(data.get('pt')).items() if key in inside},
             'warn': {key: said for key, said in ((key, block_problem(by_id[key], group)) for key, group in assign.items()) if said},
             'ok': {}, 'at': time.time()}
    table = game.table_state or {}
    now = deal(game, table, view, combat, offer)
    offer['ok'][str(game_player.seat_position)] = now['sig']
    if len(agreed(table, combat, offer, now['sig'])) == 2:
        return finish(consumer, game, game_player, combat, view, now, offer)
    put_offer(game, combat, offer)
    names = [view.perm(card_id).name for group in offer['blocks'].values() for card_id in group]
    gente_line(game, game_player, '%s %s' % (game_player.player.nickname, 'bloqueia %s com %s' % (
        view.seats[combat['attacker_seat']].nickname, fight.short_list(names, 6)) if names else
        'não bloqueia o ataque de %s' % view.seats[combat['attacker_seat']].nickname), {'blocks': combat['id']})
    return {'success': True, 'no_undo': True, 'waiting': combat['attacker_seat']}


def adjust(game, combat, offer, data):
    """O lapis: poder e resistencia que a mesa nao sabe. Qualquer um dos dois mexe; os dois confirmam a conta nova."""
    from engine.bot import fight
    inside = set(combat['ids']) | {one for group in (offer.get('blocks') or {}).values() for one in group}
    pt = dict(offer.get('pt') or {})
    if data.get('reset') in inside:
        pt.pop(data['reset'], None)
    pt.update({key: list(value) for key, value in fight.clean_pt(data.get('pt')).items() if key in inside})
    put_offer(game, combat, {**offer, 'pt': pt, 'at': time.time()})
    return {'success': True, 'no_undo': True}


def agree(consumer, game, game_player, combat, offer, data):
    """Conferi: vale esta conta. Quando os dois confirmam a mesma, ela entra na mesa."""
    from engine.bot.view import read_table
    table, seat, view = game.table_state or {}, game_player.seat_position, read_table(game)
    now = deal(game, table, view, combat, offer)
    if data.get('sig') != now['sig']:
        return refuse('A conta mudou enquanto você conferia. Olhe de novo antes de aplicar.', 'changed')
    offer = {**offer, 'ok': {**(offer.get('ok') or {}), str(seat): now['sig']}}
    done = agreed(table, combat, offer, now['sig'])
    if data.get('alone') is True and seat == combat['defender_seat']:
        left = WAIT - (time.time() - float(offer.get('at') or 0))
        if left > 0:
            return refuse('Espere mais %d segundos pela resposta de quem atacou.' % (int(left) + 1))
        done = [combat['attacker_seat'], seat]
    if len(done) == 2:
        return finish(consumer, game, game_player, combat, view, now, offer)
    put_offer(game, combat, offer)
    return {'success': True, 'no_undo': True, 'waiting': next(one for one in (combat['attacker_seat'], combat['defender_seat']) if one not in done)}


def finish(consumer, game, game_player, combat, view, now, offer):
    return settle(consumer, game, game_player, combat, view, now['attackers'], now['assign'], now['outcome'], now['adjusted'],
                  list((offer.get('warn') or {}).values()), warn=offer.get('warn') or {}, held=now['held'])


def by_hand(game, game_player, combat):
    from realtime.consumers import update_table

    def change(table):
        now = dict(saved(table, game.turn_number))
        now['by_hand'] = (now.get('by_hand') or [])[-20:] + [combat['id']]
        now['hands'] = (now.get('hands') or [])[-20:] + [[combat['key'], combat['ids']]]
        now['offers'] = {key: value for key, value in (now.get('offers') or {}).items() if key != combat['key']}
        table[KEY] = now
    update_table(game.id, change)
    seat = game_player.seat_position
    other = game.players.select_related('player').get(
        seat_position=combat['attacker_seat'] if seat == combat['defender_seat'] else combat['defender_seat'])
    said = 'o ataque de' if seat == combat['defender_seat'] else 'o ataque em'
    gente_line(game, game_player, f'{game_player.player.nickname} vai resolver à mão {said} {other.player.nickname}', {'by_hand': True})
    return {'success': True, 'combat': None, 'undo_label': 'resposta ao ataque'}


def gente_line(game, game_player, text, data):
    from .models import GameAction
    GameAction.objects.create(game=game, action_type='manual', player=game_player, data=data, display_text=text[:250],
                              turn_number=game.turn_number, phase=game.current_phase)


def set_way(game, game_player, data):
    """Como a pessoa quer os combates: perguntar, aplicar direto (nao me espere) ou sempre a mao."""
    from realtime.consumers import update_table
    way = data.get('way')
    if way not in WAYS:
        return {'success': False, 'error': 'Escolha desconhecida'}
    key = str(game_player.seat_position)

    def change(table):
        everyone = dict(table.get('prefs') or {})
        everyone[key] = {**(everyone.get(key) or {}), 'duel': way}
        table['prefs'] = everyone
    if way_of(game.table_state, game_player.seat_position) != way:
        update_table(game.id, change)
    return {'success': True, 'way': way}


def goad(game, game_player, data):
    """Marca (ou desmarca) uma criatura de outro jogador como incitada por mim. E so a marca: a carta continua do dono."""
    from realtime.consumers import _ID_RE, public_name, update_table
    from .models import GameObject
    card_id, on = str(data.get('object_id') or ''), data.get('on') is not False
    obj = GameObject.objects.select_related('card', 'controller__player').filter(
        id=card_id, game=game, zone='battlefield').first() if _ID_RE.fullmatch(card_id) else None
    if obj is None:
        return {'success': False, 'error': 'Essa carta já saiu do campo.'}
    if obj.controller_id == game_player.id and on:
        return {'success': False, 'error': 'Incite uma criatura de outro jogador.'}
    seat = str(game_player.seat_position)

    def change(table):
        marks = {key: dict(value) for key, value in (table.get('goad') or {}).items() if isinstance(value, dict)}
        if on:
            marks.setdefault(card_id, {})[seat] = game.turn_number
        elif obj.controller_id == game_player.id:
            marks.pop(card_id, None)       # quem controla tira a marca da propria criatura
        else:
            marks.get(card_id, {}).pop(seat, None)
        table['goad'] = {key: value for key, value in marks.items() if value}
    update_table(game.id, change)
    nick, name, owner = game_player.player.nickname, public_name(obj), obj.controller.player.nickname
    gente_line(game, game_player, f'{nick} incitou {name} (de {owner}): tem de atacar no próximo turno, e outro jogador se puder' if on
               else f'{nick} tirou a marca de incitada de {name}', {'goad': card_id, 'on': on})
    return {'success': True}


# ---------------------------------------------------------------- declarar o ataque (chamado por declare_attack)
def prey_of(game, seat, target, object_id):
    """(permanente atacada ou None, erro)."""
    if not object_id or target is None:
        return None, ''
    from engine.bot import fight
    from engine.bot.view import read_table
    perm = read_table(game).perm(object_id)
    kind = fight.target_kind(perm)
    if not kind:
        return None, 'Só dá para atacar jogador, planeswalker ou batalha.'
    if kind == 'loyalty' and perm.seat != target.seat_position:
        return None, 'Esse planeswalker não é de quem você escolheu atacar.'
    return perm, ''


def prey_name(perm, target):
    return '%s (de %s)' % (perm.name, target.player.nickname) if perm else target.player.nickname


def warnings(game_id, seat, target_seat, ids):
    """O que a mesa sabe ler e que atrapalha este ataque. So avisa: quem joga pode ter um efeito que ela nao conhece."""
    from engine.bot import limits
    from engine.bot.view import read_table
    from .models import Game
    try:
        game = Game.objects.get(id=game_id)
        view, by = read_table(game), declared(game.table_state or {}, game.turn_number)
        perms = [perm for perm in view.creatures(seat) if by.get(perm.id) == target_seat]
        said = []
        for perm in perms:
            why = perm.why_not if perm.id in ids else ''
            if why and why != 'virada':        # virar antes de declarar e costume da mesa
                said.append('%s não deveria atacar: %s' % (perm.name, why))
        return (said + limits.notices(view, seat, target_seat, perms, declared=by))[:5]
    except Exception:
        import logging
        logging.getLogger('realtime').exception('duelo: falha ao conferir o ataque na partida %s', game_id)
        return []


def after_undo(game, current):
    """O desfazer voltou a mesa: os bloqueios que ja estavam propostos para o MESMO ataque continuam propostos."""
    table = game.table_state or {}
    now = saved(current, game.turn_number).get('offers') or {}
    old = saved(table, game.turn_number)
    same = {key: offer for key, offer in now.items() if key not in (old.get('offers') or {})}
    if not same or declared(table, game.turn_number) != declared(current, game.turn_number) or old.get('n') != saved(current, game.turn_number).get('n'):
        return
    game.table_state = {**table, KEY: {**old, 'offers': {**(old.get('offers') or {}), **same}}}
    game.save(update_fields=['table_state'])


# ---------------------------------------------------------------- a conta entra na mesa
def settle(consumer, game, game_player, combat, view, attackers, assign, outcome, adjusted, forced, warn=None, held=()):
    """Vida, dano de comandante, veneno, lealdade, marcadores e dano marcado. Os mortos esperam o dono."""
    from engine.assist import board
    from engine.bot import fight
    from realtime.consumers import update_table
    from .models import GameAction
    source, seat = combat['attacker_seat'], combat['defender_seat']
    summary = full_summary(view, combat, attackers, assign, outcome, warn)
    for row in summary['rows']:
        row['held'] = row['id'] in held and not row['blockers']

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
    rest = outcome.player_damage + outcome.drained
    for commander_id, amount in outcome.commander_damage.items():
        do('commander_damage', {'target_seat': seat, 'commander_id': commander_id, 'delta': amount})
        rest -= amount
    if rest > 0:
        do('change_life', {'target_seat': seat, 'delta': -rest})
    if outcome.poison:
        do('poison', {'target_seat': seat, 'delta': outcome.poison})
    hits = fight.strike(game.id, summary['struck'])
    from .models import GameObject
    for card_id, amount in summary['shrunk'].items():       # definhar e infectar: marcadores -1/-1 em quem ficou
        obj = GameObject.objects.filter(id=card_id, game=game, zone='battlefield').first()
        if obj is not None:
            obj.counters = {**(obj.counters or {}), '-1/-1': int((obj.counters or {}).get('-1/-1') or 0) + amount}
            obj.save(update_fields=['counters'])

    units = {unit.id: unit for unit in attackers}
    units.update({blocker.id: blocker for group in assign.values() for blocker in group})
    dead = [{'id': unit.id, 'name': unit.name, 'image': unit.image, 'seat': unit.seat, 'is_commander': unit.is_commander,
             'by': outcome.killed_by.get(unit.id, '')} for unit in units.values() if unit.id in outcome.dead]
    dead += [{'id': one['id'], 'name': one['name'], 'image': one['image'], 'seat': one['seat'], 'is_commander': one['is_commander'],
              'by': '', 'why': 'ficou sem lealdade'} for one in summary['struck'] if one['kind'] == 'loyalty' and one['left'] == 0]
    summary.update(id='r' + uuid.uuid4().hex[:10], turn=game.turn_number, dead_bot=[], dead_human=dead,
                   adjusted=bool(adjusted), forced=bool(forced))
    lost = fight.commander_loss(game.id, seat) if outcome.commander_damage else None
    summary['commander_loss'] = bool(lost)

    names = view.seats
    parts = ['%s bloqueada por %s' % (row['name'], ' e '.join(blocker['name'] for blocker in row['blockers']))
             for row in summary['rows'] if row['blockers']]
    parts += ['%s bloqueada (o bloqueador saiu)' % row['name'] for row in summary['rows'] if row['held']]
    free = [row['name'] for row in summary['rows'] if not row['blockers'] and not row['held']]
    if free:
        parts.append('sem bloqueio: ' + fight.short_list(free, 6))
    detail = '; '.join(parts[:7])
    text = 'Combate: %s atacou %s. %s.' % (names[source].nickname, names[seat].nickname, detail[:1].upper() + detail[1:])
    if outcome.player_damage:
        text += ' %s levou %d de dano (%d -> %d)' % (names[seat].nickname, outcome.player_damage, summary['life_before'], summary['life_after'])
        text += ', %d de comandante.' % summary['commander_damage'] if summary['commander_damage'] else '.'
    elif not (outcome.poison or hits):
        text += ' Nenhum dano em %s.' % names[seat].nickname
    if outcome.poison:
        text += ' %s recebeu %d de veneno.' % (names[seat].nickname, outcome.poison)
    if outcome.drained:
        text += ' %s perdeu %d de vida.' % (names[seat].nickname, outcome.drained)
    if hits:
        text += ' %s.' % '; '.join(hits)
    if dead:
        text += ' Morrem: %s.' % fight.short_list(['%s (de %s)' % (one['name'], names[one['seat']].nickname) for one in dead], 8)
    if adjusted:
        text += ' (poder/resistência ajustados à mão)'
    if forced:
        text += ' (bloqueio confirmado fora da regra: %s)' % '; '.join(forced[:3])
    marks = [{'id': row['id'], 'name': row['name'], 'image': row['image'], 'seat': row['seat']} for row in summary['rows']]
    GameAction.objects.create(
        game=game, action_type='damage', player=game_player, turn_number=game.turn_number, phase=game.current_phase,
        display_text=text[:600], data={'attacker': source, 'lines': len(lines), 'combat': summary['id'], **gente.play('combat', marks=marks[:gente.MARKS_MAX])})

    gone = set(combat['ids'])

    def change(table):
        now = dict(saved(table, game.turn_number))
        now['lasts'] = [one for one in now.get('lasts') or [] if one.get('turn') == game.turn_number][-(KEPT - 1):] + [summary]
        now['n'] = int(now.get('n') or 0) + 1
        now['offers'] = {key: value for key, value in (now.get('offers') or {}).items() if key != combat['key']}
        table[KEY] = now
        attacks = table.get('attacks')
        if isinstance(attacks, dict):     # este ataque acabou: o selo sai (num combate extra da para atacar de novo)
            table['attacks'] = {**attacks, **{part: {key: value for key, value in (attacks.get(part) or {}).items() if key not in gone}
                                              for part in ('by', 'at') if part in attacks}}
        for card_id, amount in summary['marked'].items():
            if card_id not in summary['shrunk']:
                board.add_end_of_turn(table, game.turn_number, card_id, damage=amount)
        if gente.has_bots(table):         # na mesa com bots o resumo aparece por onde o combate com o bot ja aparece
            table['bot'] = {**table['bot'], 'last': summary}
    update_table(game.id, change)
    if lost:
        eliminate(consumer, game, game_player, seat, 'commander', names[seat].nickname, commander=lost[0])
    elif outcome.poison and summary['poison_total'] >= 10:
        eliminate(consumer, game, game_player, seat, 'poison', names[seat].nickname)
    return {'success': True, 'combat': summary['id'], 'undo_label': 'combate'}


def eliminate(consumer, game, game_player, seat, kind, nickname, commander=''):
    from engine.bot import fight
    from .models import GameAction, GamePlayer
    loser = GamePlayer.objects.filter(game=game, seat_position=seat, is_alive=True).first()
    if loser is None:
        return
    GameAction.objects.create(
        game=game, action_type='manual', player=game_player, turn_number=game.turn_number, phase=game.current_phase,
        data={'loser': seat, 'rule_loss': kind, **({'commander': commander} if commander else {})},
        display_text='%s %s e perdeu' % (nickname, fight.RULE_LOSS[kind]))
    loser.is_alive, loser.has_lost = False, True
    loser.save(update_fields=['is_alive', 'has_lost'])
    game.refresh_from_db()
    consumer._check_winner(game)
