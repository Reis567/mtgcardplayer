"""BOT: a janela de resposta. O bot conjura, a mesa pergunta "resolve?" e ele so segue depois da resposta.

Tres perguntas, sempre na vez de um bot:
    cast      ele pagou uma magica (a carta ja esta no campo, sem efeito): resolve, ou alguem responde ou anula?
    ability   ele pagou uma habilidade que mexe com os outros (ou de lealdade)
    end       o turno dele vai acabar: alguem quer jogar alguma coisa antes?

O estado mora em Game.table_state['bot'], como o resto, e por isso sobrevive a um reinicio e volta no desfazer:
    asking    pergunta padrao da partida ('' = nunca pergunta: simulacao, laboratorio, treino)
    asks      {assento: modo} de quem trocou o seu
    skip      {assento: True}: "deixa passar ate a minha vez" (some quando a vez dele chega)
    ask       a pergunta aberta: {id, kind, seat, turn, at, seats, answers, name, image, card_id, targets, spell...}

Modos: 'always' pergunta em toda magica; 'smart' so se a pessoa tem com que responder; 'never'.
No fim do turno do bot a pergunta so sai para quem tem com que responder, nos dois primeiros modos.
"""
import logging
import re
import time
import uuid

from . import seats as S
from .view import bot_state, info_of, read_table, zone_cards

log = logging.getLogger('engine.bot')

MODES = ('always', 'smart', 'never')
MODE_NAMES = {'always': 'em toda mágica', 'smart': 'só quando você pode responder', 'never': 'nunca'}
WAIT_SECONDS = 30        # com mais gente na mesa, quem nao responde deixa passar (quem esta sozinho nunca tem prazo)
AWAY_SECONDS = 20        # quem caiu nao segura os outros
HOLD_SECONDS = 90        # nem quem disse "vou responder" e sumiu
_parked = {}             # id da pergunta -> o que a habilidade ja paga ainda precisa (fotos da mesa, so na memoria)

# Efeitos que so mexem no lado do proprio bot: a habilidade nao vira pergunta
_QUIET = frozenset(['draw', 'gain', 'tokens', 'counters', 'scry', 'surveil', 'pump', 'boost', 'animate', 'fetch', 'ramp', 'mana', 'untap',
                    'mark', 'mill_self', 'recur', 'search', 'tutor', 'loot', 'explore', 'investigate', 'protect', 'attach', 'extra_land'])
_FREE = re.compile(r"rather than pay|without paying its mana cost|\bConvoke\b|\bImprovise\b|\bDelve\b|\bAffinity\b|costs? .{1,60}less to cast|\bevoke\b", re.I)
_FROM_HAND = re.compile(r'^(?:Channel|Bloodrush) |Discard this card: ', re.M)
_ABILITY = re.compile(r'^(?P<cost>(?:[A-Z][a-z]+ \u2014 )?(?:\{[^}]+\}|Sacrifice|Discard|Pay|Tap|Exile|Remove)[^:"\u201c]{0,120}): (?P<text>.+)$', re.M)
_SLOW = re.compile(r'^(?:Add\b|Search your library for (?:a|an|up to \w+) (?:basic )?[^.]*land)|Activate (?:this ability )?only (?:as a sorcery|during your|any time you could cast a sorcery)', re.I)


def current(state):
    ask = state.get('ask')
    return ask if isinstance(ask, dict) and ask.get('id') else None


def mode_of(state, seat):
    """'' = esta partida nao pergunta."""
    base = state.get('asking')
    if base not in MODES:
        return ''
    own = (state.get('asks') or {}).get(str(seat))
    return own if own in MODES else base


# ---------------------------------------------------------------- quem e perguntado
def can_respond(game, gp):
    """A pessoa tem agora alguma coisa que da para jogar na vez de outro? Na duvida, sim."""
    from game.models import GameObject
    from .limits import mana_of
    from .mana import Wallet
    room = Wallet(game, gp).capacity
    for obj in GameObject.objects.filter(game=game, owner=gp, zone='hand').select_related('card'):
        info = info_of(obj)
        text = info.text or ''
        if not info.is_land and (info.instant_speed or re.search(r'\bflash\b', text, re.I)) and (info.cmc <= room or info.has_x or _FREE.search(text)):
            return True
        if room >= 1 and _FROM_HAND.search(text):
            return True
    for obj in GameObject.objects.filter(game=game, controller=gp, zone='battlefield', is_face_down=False).select_related('card'):
        text = re.sub(r'\([^()]*\)', '', obj.token_abilities if obj.is_token else (info_of(obj).text or '')) if obj.is_token or obj.card_id else ''
        for match in _ABILITY.finditer(text or ''):
            cost = match.group('cost')
            if _SLOW.search(match.group('text')) or '{T}' in cost and obj.is_tapped or mana_of(cost.replace('{T}', '').replace('{Q}', '')) > room:
                continue
            return True
    return False


def _online(game_id, seat):
    from realtime.consumers import seat_away_seconds
    return seat_away_seconds(game_id, seat) <= AWAY_SECONDS


def listeners(game, state, kind):
    """Os assentos de gente a quem esta pergunta e feita."""
    bots, skip, found = state.get('seats') or {}, state.get('skip') or {}, []
    for gp in game.players.select_related('player').order_by('seat_position'):
        seat = gp.seat_position
        mode = mode_of(state, seat)
        if str(seat) in bots or not gp.is_alive or mode in ('', 'never') or skip.get(str(seat)):
            continue
        if (kind == 'end' or mode == 'smart') and not can_respond(game, gp):
            continue
        found.append(seat)
    here = [seat for seat in found if _online(game.id, seat)]
    return here or found          # ninguem conectado: a pergunta espera alguem voltar


# ---------------------------------------------------------------- abrir e conferir
def open_window(turn, kind, **entry):
    """Abre a pergunta. False se nao ha a quem perguntar (o bot segue na hora)."""
    from game.models import Game
    try:
        game = Game.objects.get(id=turn.game.id)
        state = bot_state(game.table_state)
        if game.status == 'finished' or not mode_of(state, -1):
            return False
        seats = listeners(game, state, kind)
        if not seats:
            return False
        ask = {'id': 'a' + uuid.uuid4().hex[:10], 'kind': kind, 'seat': turn.seat, 'turn': game.turn_number, 'at': time.time(),
               'seats': seats, 'answers': {}, 'said': {}, **entry}
        S.change(game.id, lambda saved: saved.update(ask=ask))
        return ask['id']
    except Exception:
        log.exception('bot da partida %s: a pergunta "%s" nao abriu', turn.game.id, kind)
        return False


def park(ask_id, value):
    while len(_parked) > 300:
        _parked.pop(next(iter(_parked)))
    _parked[ask_id] = value


def parked(ask_id):
    return _parked.get(ask_id)          # fica guardado: o desfazer pode trazer a pergunta de volta


def verdict(game, state, ask):
    """'wait' | 'go' | 'stale' (a vez mudou por baixo da pergunta)."""
    from realtime.consumers import seat_away_seconds
    if ask.get('turn') != game.turn_number or ask.get('seat') != game.active_player_seat:
        return 'stale'
    if ask['kind'] == 'cast':
        from game.models import GameObject
        if not GameObject.objects.filter(game=game, id=ask.get('card_id'), zone='battlefield').exists():
            return 'go'                 # alguem ja tirou a carta da mesa a mao
    alive = [gp.seat_position for gp in game.players.all() if gp.is_alive and str(gp.seat_position) not in (state.get('seats') or {})]
    online = [seat for seat in alive if _online(game.id, seat)]
    late = time.time() - float(ask.get('at') or 0) > WAIT_SECONDS
    for seat in ask.get('seats') or ():
        answer = (ask.get('answers') or {}).get(str(seat))
        if answer == 'ok' or seat not in alive or mode_of(state, seat) == 'never' or answer != 'hold' and (state.get('skip') or {}).get(str(seat)):
            continue
        if any(other != seat for other in online):
            away = seat_away_seconds(game.id, seat)
            if away > (HOLD_SECONDS if answer == 'hold' else AWAY_SECONDS) or answer != 'hold' and late:
                continue
        return 'wait'
    return 'go'


def drop(game_id):
    """A pergunta caduca (forcaram o bot a passar, erro): magica que nao e permanente nao pode ficar no campo."""
    from game.models import Game, GameObject
    from .actor import actor_for_seat
    game = Game.objects.filter(id=game_id).first()
    ask = current(bot_state(game.table_state)) if game is not None else None
    if ask is None:
        return
    S.change(game_id, lambda saved: saved.pop('ask', None))
    if ask['kind'] != 'cast':
        return
    obj = GameObject.objects.select_related('card').filter(game=game, id=ask.get('card_id'), zone='battlefield').first()
    actor = actor_for_seat(game, ask['seat'])
    if obj is not None and actor is not None and not info_of(obj).is_permanent:
        actor.inner('move_card', {'object_id': str(obj.id), 'zone': 'command' if obj.is_commander else 'graveyard'})


def waiting_card(table_state):
    """O id da carta conjurada que ainda espera resposta: esta no campo, mas ainda nao entrou de verdade."""
    ask = current(bot_state(table_state))
    return str(ask.get('card_id') or '') if ask and ask['kind'] == 'cast' else ''


# ---------------------------------------------------------------- os alvos
class Locked:
    """O cerebro do bot com o alvo anunciado: na hora de resolver ele nao pode trocar."""

    def __init__(self, brain, aim):
        self.brain, self.aim = brain, aim

    def __getattr__(self, name):
        return getattr(self.brain, name)

    def _same(self, options):
        return next((perm for perm in options if perm.id == self.aim['id']), None)

    def removal_target(self, view, effect):
        return self._same(self.brain.removal_candidates(view, effect))

    def own_removal_target(self, view, effect):
        return self._same(self.brain.own_targets(view, effect))

    def burn_target(self, view, effect):
        if 'player' in self.aim:
            return ('player', self.aim['player'])
        perm = view.perm(self.aim['id'])
        return ('creature', perm) if perm is not None else None

    def pump_target(self, view, effect):
        return view.perm(self.aim['id'])


def aims(brain, view, effects):
    """[{'how', 'id' | 'player', 'name', 'image', 'seat'}]: em quem o bot vai mirar, para a mesa saber antes."""
    found, dice = [], brain.rng.getstate()
    try:
        for effect in effects:
            perm = None
            if effect.need or effect.cost:
                continue
            if effect.kind == 'remove':
                perm = brain.removal_target(view, effect)
            elif effect.kind == 'damage' and effect.to in ('any', 'creature', 'player'):
                choice = brain.burn_target(view, effect)
                if choice is not None and choice[0] == 'player':
                    found.append({'how': 'damage', 'player': choice[1], 'name': view.seats[choice[1]].nickname, 'image': '', 'seat': choice[1]})
                    continue
                perm = choice[1] if choice is not None else None
            elif effect.kind == 'pump' and effect.on == 'target':
                perm = brain.pump_target(view, effect)
            if perm is not None:
                found.append({'how': effect.kind, 'id': perm.id, 'name': perm.name, 'image': perm.image, 'seat': perm.seat})
    except Exception:
        log.exception('bot: falha ao prever os alvos')
        return []
    finally:
        brain.rng.setstate(dice)
    return found


def lost_aim(view, brain, effects, targets):
    """A magica de um alvo so perdeu o alvo (saiu do campo ou ficou protegido)? Entao ela nao faz nada."""
    if len(targets) != 1 or 'id' not in targets[0]:
        return False
    aim = targets[0]
    if view.perm(aim['id']) is None:
        return True
    if aim['how'] == 'remove':
        effect = next((effect for effect in effects if effect.kind == 'remove'), None)
        return effect is not None and all(perm.id != aim['id'] for perm in brain.removal_candidates(view, effect))
    return False


def loud(ability):
    """Esta habilidade merece pergunta?"""
    return ability.kind == 'loyalty' or any(effect.kind not in _QUIET for effect in ability.effects)


# ---------------------------------------------------------------- a resposta de uma pessoa
def answer(consumer, data, game, game_player, state, log_line, refuse):
    """bot_control {op: 'answer', id, value}: 'ok' | 'hold' | 'until' | 'countered'."""
    ask, seat, value = current(state), str(game_player.seat_position), data.get('value')
    if value == 'mode':
        mode = data.get('mode')
        if mode not in MODES or not mode_of(state, seat):
            return refuse('Opção desconhecida.')

        def change(saved):
            saved['asks'] = {**(saved.get('asks') or {}), seat: mode}
            (saved.get('skip') or {}).pop(seat, None)
        S.change(game.id, change)
        return {'success': True}
    if value == 'listen':
        S.change(game.id, lambda saved: saved.update(skip={key: on for key, on in (saved.get('skip') or {}).items() if key != seat}))
        return {'success': True}
    if ask is None or ask['id'] != data.get('id'):
        return refuse('O bot já seguiu.', 'gone')
    if not game_player.is_alive:
        return refuse('Você já saiu desta partida.')
    if value == 'countered':
        if ask['kind'] == 'end':
            return refuse('Não há mágica para anular.')
        stop(game, ask, game_player, inner=True)
        return {'success': True}
    if value not in ('ok', 'hold', 'until'):
        return refuse('Resposta desconhecida.')

    def change(saved):
        now = current(saved)
        if now is not None and now['id'] == ask['id']:
            now['answers'] = {**(now.get('answers') or {}), seat: 'hold' if value == 'hold' else 'ok'}
        if value == 'until':
            saved['skip'] = {**(saved.get('skip') or {}), seat: True}
    S.change(game.id, change)
    if value == 'hold' and (ask.get('answers') or {}).get(seat) != 'hold':
        log_line('%s vai responder a %s' % (game_player.player.nickname, ask.get('name') or 'fim do turno'))
    return {'success': True}


def stop(game, ask, by, inner=True, zone='graveyard', source=''):
    """A magica (ou habilidade) do bot foi anulada: a carta sai do campo e o efeito nao acontece."""
    from game.models import GameObject
    from .actor import actor_for_seat
    from .instant import ZONE_TEXT
    actor = actor_for_seat(game, ask['seat'])
    S.change(game.id, lambda saved: saved.pop('ask', None))
    where = ''
    if ask['kind'] == 'cast':
        obj = GameObject.objects.filter(game=game, id=ask.get('card_id'), zone='battlefield').first()
        if obj is not None:
            zone = 'command' if obj.is_commander else zone
            if zone in ('top', 'bottom'):
                actor.ok('put_top' if zone == 'top' else 'put_bottom', {'object_id': str(obj.id)}, inner=inner)
            else:
                actor.ok('move_card', {'object_id': str(obj.id), 'zone': zone}, inner=inner)
            where = ': a carta foi para %s' % ZONE_TEXT[zone]
    actor.say('%s anulou %s (de %s)%s%s' % (by.player.nickname, ask.get('name') or 'a jogada', actor.nick, ' com ' + source if source else '', where), 'manual', {
        'bot': True, 'seat': actor.seat, 'card': ask.get('name') or '', 'image': ask.get('image') or '', 'card_id': ask.get('card_id') or '',
        'countered': True}, inner=inner)


def played(game_id, seat, obj, x=None):
    """Alguem jogou uma carta com a pergunta aberta: ele esta respondendo. Se for uma anulacao que a mesa entende, ela ja vale."""
    from game.models import Game, GameObject
    from engine.assist import board
    from . import instant
    from .actor import Actor
    from .mana import pay_cost
    game = Game.objects.get(id=game_id)
    state = bot_state(game.table_state)
    ask = current(state)
    if ask is None:
        return

    def note(saved):
        now = current(saved)
        now['answers'] = {**(now.get('answers') or {}), str(seat): 'hold'}
        now['said'] = {**(now.get('said') or {}), str(seat): board.face(obj)['name']}
        if seat not in now['seats']:
            now['seats'] = [*now['seats'], seat]
    S.change(game_id, note)
    counter = instant.counter_of(obj.card)
    if counter is None or ask['kind'] != 'cast':
        return
    spell = GameObject.objects.select_related('card').filter(game=game, id=ask['card_id'], zone='battlefield').first()
    if spell is None:
        return
    saved = ask.get('spell') or {}
    caster = game.players.select_related('player', 'deck__commander', 'deck__partner_commander').filter(seat_position=ask['seat']).first()
    if not instant.fits(counter, info_of(spell), spell.card.colors or '', saved.get('zone') or 'hand', x=saved.get('x') or None):
        return
    theirs = Actor(game_id, caster)
    name = board.face(obj)['name']
    data = {'bot': True, 'seat': ask['seat'], 'card': ask['name'], 'image': ask.get('image') or '', 'card_id': ask['card_id']}
    if instant.protected(game, spell, board.face(spell)):
        theirs.say('%s não pode ser anulada: %s não faz efeito' % (ask['name'], name), data=data, inner=True)
        return
    price = counter.price(read_table(game, me=seat))
    if price and pay_cost(theirs, game, '{%d}' % price, name, 8, inner=True):
        theirs.say('%s pagou {%d} e %s não foi anulada por %s' % (theirs.nick, price, ask['name'], name), data=data, inner=True)
        return
    by = game.players.select_related('player').get(seat_position=seat)
    stop(Game.objects.get(id=game_id), ask, by, zone=counter.to, source=name)
    instant.pay_gifts(game_id, theirs, counter, caster, spell)


# ---------------------------------------------------------------- a tela
def public(game, state, players):
    """O que a tela recebe. Nada do que o bot ainda vai fazer alem do que ele anunciou."""
    if not mode_of(state, -1):
        return {'ask': None, 'asks': None}
    ask = current(state)
    names = {player['seat_position']: player['nickname'] for player in players}
    people = [player['seat_position'] for player in players if player.get('is_alive') and str(player['seat_position']) not in (state.get('seats') or {})]
    shown = None
    if ask and ask.get('turn') == game.turn_number and ask.get('seat') == game.active_player_seat and game.status != 'finished':
        shown = {key: ask.get(key) for key in ('id', 'kind', 'seat', 'name', 'image', 'card_id', 'cost', 'text', 'targets', 'seats', 'answers', 'said')}
        shown['nick'] = names.get(ask['seat'], '')
        left = WAIT_SECONDS - (time.time() - float(ask.get('at') or 0))
        shown['left'] = max(0, int(left)) if len(people) > 1 else None
    return {'ask': shown, 'asks': {'modes': {str(seat): mode_of(state, seat) for seat in people}, 'skip': [int(seat) for seat in state.get('skip') or {}]}}
