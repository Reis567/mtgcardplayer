"""BOT: jogadas fora da propria vez. So os niveis Bom e Hard.

Tres momentos, e so eles (a mesa nao tem pilha: ninguem responde a uma magica, por isso o bot
nao anula nada):

    answer_attack   o bot esta sendo atacado: antes de bloquear, remove um atacante com uma
                    instantanea se a conta do combate melhora mais do que a carta vale
    combat_trick    depois dos bloqueios: um bonus instantaneo ("+3/+3 ate o fim do turno") numa
                    criatura dele em combate, se muda a conta (mata, salva, vira letal, evita letal)
    end_of_turn     no fim do turno de quem joga ANTES dele: remocao instantanea com a mana que
                    sobrou (ela desvira em seguida), no melhor alvo, se o alvo vale a carta

A mana para isso existe porque, na vez dele, o Bom e o Hard deixam a instantanea para depois
quando ela nao e urgente e guardam as fontes dela (turn.Turn.pick, brains.Bom.defers).
"""
import logging
from dataclasses import replace

from .actor import Actor
from .brains import block_score, brain_for, creature_value
from .effects import Applier
from .mana import Wallet, cast
from .view import bot_state, read_table

log = logging.getLogger('engine.bot')

LEVELS = ('bom', 'hard')
CARD_COST = 1.5            # quanto vale a carta gasta, na mesma moeda da conta de combate
ANSWER_GAIN = {'bom': 1.5, 'hard': 0.75}
TRICK_GAIN = {'bom': 1.5, 'hard': 0.75}
KEEP_LIFE = 8


class Aimed:
    """O cerebro do nivel, com o alvo ja decidido (a resposta e para AQUELE atacante)."""

    def __init__(self, brain, target_id):
        self.brain = brain
        self.target_id = str(target_id)

    def __getattr__(self, name):
        return getattr(self.brain, name)

    def removal_target(self, view, effect):
        return next((perm for perm in self.brain.removal_candidates(view, effect) if perm.id == self.target_id), None)

    def burn_target(self, view, effect):
        perm = view.perm(self.target_id)
        return ('creature', perm) if perm is not None else None

    def pump_target(self, view, effect):
        return view.perm(self.target_id)


def seat_level(game, seat):
    """Nivel do bot sentado ali, ou '' se nao e bot, a partida esta pausada ou o nivel nao joga fora da vez."""
    state = bot_state(game.table_state)
    if state.get('paused'):
        return ''
    saved = (state.get('seats') or {}).get(str(seat))
    level = (saved or {}).get('level') or ''
    return level if level in LEVELS else ''


def safe(effect):
    """Efeito que pode sair no meio da jogada de outro jogador sem risco de acabar a partida ali:
    nada que tire vida de jogador (a remocao e o dano vao sempre numa criatura ou permanente escolhida)."""
    if effect.kind == 'damage':
        return effect.to in ('creature', 'any')
    return effect.kind in ('remove', 'pump', 'draw', 'gain', 'tokens', 'counters', 'fetch')


def instants(game, gp, view, wallet):
    """[(carta da mao, plano de pagamento)] das instantaneas que o bot entende e paga agora."""
    from game.models import GameObject
    found = []
    objects = None
    for card in view.hand:
        info = card.info
        if info.is_land or info.is_permanent or not info.playable or not info.instant_speed:
            continue
        if info.x_count or info.modes or not info.effects or not all(safe(effect) for effect in info.effects):
            continue
        if objects is None:
            objects = {str(obj.id): obj for obj in GameObject.objects.filter(
                game=game, owner=gp, zone='hand').select_related('card')}
        if card.id not in objects:
            continue
        preview = wallet.payable(objects[card.id], KEEP_LIFE)
        if preview is not None:
            found.append((card, preview))
    return found


def play(game_id, actor, brain, card, preview, lead, inner):
    """Conjura a instantanea: paga, aplica e escreve UMA linha no registro. True se saiu."""
    from .turn import paid_text
    info = card.info
    paid = cast(actor, card.id, KEEP_LIFE, prep=preview.get('bot_prep'), inner=inner)
    if paid is None:
        return False
    actor.ok('move_card', {'object_id': card.id, 'zone': 'graveyard'}, inner=inner)
    done = Applier(game_id, actor, brain, info.name, inner=inner).run(info.effects)
    text = '%s%s conjurou %s%s' % (lead, actor.nick, info.name, paid_text(paid))
    if done.parts:
        text += ': ' + '; '.join(done.parts)
    actor.say(text, 'cast_spell', {
        'bot': True, 'seat': actor.seat, 'card': info.name, 'image': card.image, 'card_id': card.id,
        'paid': paid['cost'], 'sources': paid['taps'], 'marks': done.marks, 'todo': done.todo, 'instant': True,
    }, inner=inner)
    return True


def _setup(game_id, seat):
    from game.models import Game
    game = Game.objects.get(id=game_id)
    level = seat_level(game, seat)
    if not level:
        return None
    gp = game.players.select_related('player', 'deck__commander', 'deck__partner_commander').filter(
        seat_position=seat, is_alive=True).first()
    if gp is None:
        return None
    view = read_table(game, me=seat)
    if not view.hand:
        return None
    options = instants(game, gp, view, Wallet(game, gp))
    if not options:
        return None
    return game, level, gp, view, options


# ---------------------------------------------------------------- em resposta a um ataque
def answer_attack(game_id, seat, units, inner=False):
    """O bot do assento `seat` esta sendo atacado por `units`. Devolve os ids dos atacantes que ele tirou."""
    try:
        return _answer_attack(game_id, seat, units, inner)
    except Exception:
        log.exception('bot da partida %s, assento %s: erro ao responder a um ataque', game_id, seat)
        return set()


def _answer_attack(game_id, seat, units, inner):
    from .fight import legal
    found = _setup(game_id, seat)
    if found is None or not units:
        return set()
    game, level, gp, view, options = found
    brain = brain_for(level)
    me = view.seats[seat]
    life, taken = me.life, me.commander_damage
    blockers = [perm.unit(creature_value(perm)) for perm in view.creatures(seat) if perm.can_block]

    def score(attackers):
        if not attackers:
            return 0.0
        assign = legal(brain.choose_blocks(attackers, blockers, life, taken), attackers)
        return block_score(attackers, assign, life, taken)[0]

    base = score(units)
    best = None
    for card, preview in options:
        effect = card.info.effects[0]
        if effect.kind == 'remove':
            hit = {perm.id for perm in brain.removal_candidates(view, effect)}
            weight = 0.45 if effect.how == 'bounce' else 1.0
        elif effect.kind == 'damage' and effect.to in ('creature', 'any'):
            hit = {perm.id for perm in brain.burn_candidates(view, effect)}
            weight = 1.0
        else:
            continue
        for unit in units:
            if unit.id not in hit:
                continue
            gain = score([other for other in units if other.id != unit.id]) - base + unit.value * weight - CARD_COST
            if best is None or gain > best[0]:
                best = (gain, card, preview, unit)
    if best is None or best[0] < ANSWER_GAIN[level]:
        return set()
    _, card, preview, unit = best
    actor = Actor(game_id, gp)
    if not play(game_id, actor, Aimed(brain, unit.id), card, preview, 'Em resposta ao ataque, ', inner):
        return set()
    from game.models import GameObject
    still = GameObject.objects.filter(game_id=game_id, id=unit.id, zone='battlefield').exists()
    return set() if still else {unit.id}


# ---------------------------------------------------------------- truque de combate
def _swap(attackers, assign, old, new):
    return ([new if unit.id == old.id else unit for unit in attackers],
            {key: [new if unit.id == old.id else unit for unit in group] for key, group in assign.items()})


def combat_trick(game_id, seat, attackers, assign, attacking, defender_life, defender_taken, inner=False):
    """Depois dos bloqueios: um bonus instantaneo numa criatura do bot `seat` em combate, se muda a conta.

    Mexe nas unidades de `attackers` / `assign` (a conta que vem depois ja sai com o bonus). True se usou."""
    try:
        return _combat_trick(game_id, seat, attackers, assign, attacking, defender_life, defender_taken, inner)
    except Exception:
        log.exception('bot da partida %s, assento %s: erro num truque de combate', game_id, seat)
        return False


def _combat_trick(game_id, seat, attackers, assign, attacking, life, taken, inner):
    mine = list(attackers) if attacking else [unit for group in assign.values() for unit in group]
    if not mine:
        return False
    found = _setup(game_id, seat)
    if found is None:
        return False
    game, level, gp, view, options = found
    brain = brain_for(level)
    sign = -1.0 if attacking else 1.0        # block_score e o saldo de quem defende
    base = sign * block_score(attackers, assign, life, taken)[0]
    best = None
    for card, preview in options:
        effects = card.info.effects
        effect = effects[0]
        if effect.kind != 'pump' or effect.on != 'target' or len(effects) != 1:
            continue
        for unit in mine:
            bumped = replace(unit, power=unit.power + effect.power, toughness=unit.toughness + effect.toughness,
                             keywords=frozenset(unit.keywords) | frozenset(effect.keywords))
            new_attackers, new_assign = _swap(attackers, assign, unit, bumped)
            gain = sign * block_score(new_attackers, new_assign, life, taken)[0] - base - CARD_COST
            if best is None or gain > best[0]:
                best = (gain, card, preview, unit, effect)
    if best is None or best[0] < TRICK_GAIN[level]:
        return False
    _, card, preview, unit, effect = best
    actor = Actor(game_id, gp)
    if not play(game_id, actor, Aimed(brain, unit.id), card, preview, 'No combate, ', inner):
        return False
    unit.power += effect.power
    unit.toughness += effect.toughness
    unit.keywords = frozenset(unit.keywords) | frozenset(effect.keywords)
    return True


# ---------------------------------------------------------------- no fim do turno de quem joga antes
def end_of_turn(game_id, ending_seat, inner=False):
    """O turno de `ending_seat` vai acabar: o bot que joga em seguida usa remocao instantanea com a mana que sobrou."""
    try:
        return _end_of_turn(game_id, ending_seat, inner)
    except Exception:
        log.exception('bot da partida %s: erro no fim do turno do assento %s', game_id, ending_seat)
        return 0


def _end_of_turn(game_id, ending_seat, inner):
    from game.models import Game
    game = Game.objects.get(id=game_id)
    if game.status == 'finished' or not bot_state(game.table_state).get('seats'):
        return 0
    alive = sorted(gp.seat_position for gp in game.players.all() if gp.is_alive)
    later = [seat for seat in alive if seat > ending_seat]
    following = later[0] if later else (alive[0] if alive else None)
    if following is None or following == ending_seat:
        return 0
    ender = game.players.select_related('player').filter(seat_position=ending_seat).first()
    lead = 'No fim do turno de %s, ' % (ender.player.nickname if ender is not None else 'quem jogava')
    done = 0
    for _ in range(2):
        found = _setup(game_id, following)
        if found is None:
            break
        game, level, gp, view, options = found
        brain = brain_for(level)
        best = None
        for card, preview in options:
            effect = card.info.effects[0]
            if effect.kind == 'remove':
                targets = brain.removal_candidates(view, effect)
                weight = 0.45 if effect.how == 'bounce' else 1.0
            elif effect.kind == 'damage':
                targets = brain.burn_candidates(view, effect)
                weight = 1.0
            else:
                continue
            for perm in targets:
                value = brain.target_value(view, perm)
                if value >= brain.hold_value and (best is None or value * weight > best[0]):
                    best = (value * weight, card, preview, perm)
        if best is None:
            break
        if not play(game_id, Actor(game_id, gp), Aimed(brain, best[3].id), best[1], best[2], lead, inner):
            break
        done += 1
    return done
