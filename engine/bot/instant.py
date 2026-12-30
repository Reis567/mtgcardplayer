"""BOT: jogadas fora da propria vez. Medio, Bom e Hard (anular: so o Bom e o Hard).

Cinco momentos, e so eles:

    answer_attack   o bot esta sendo atacado: antes de bloquear, remove um atacante com uma
                    instantanea se a conta do combate melhora mais do que a carta vale
    combat_trick    depois dos bloqueios: um bonus instantaneo ("+3/+3 ate o fim do turno") numa
                    criatura dele em combate, se muda a conta (mata, salva, vira letal, evita letal)
    end_of_turn     no fim do turno de quem joga ANTES dele: remocao instantanea com a mana que
                    sobrou (ela desvira em seguida), no melhor alvo, se o alvo vale a carta; sem
                    alvo que valha, compra, vida, fichas, magica modal ou criatura com lampejo (deploy)
    save_perm       alguem usa a mesa para destruir, exilar ou devolver uma criatura boa dele: ele
                    responde com uma protecao da mao
    respond_to_cast alguem conjurou uma carta (um humano pos a carta da mao ou da zona de comando
                    no campo, ou outro bot pagou a dele): o bot com uma anulacao que ele le inteira
                    e mana aberta decide se anula. A mesa nao tem pilha: a carta anulada sai do
                    campo na hora (cemiterio do dono, ou o que a anulacao mandar) e a linha do
                    registro diz quem anulou o que e com que carta.

A mana para isso existe porque, na vez dele, o Bom e o Hard deixam a instantanea para depois
quando ela nao e urgente e guardam as fontes dela (turn.Turn.pick, brains.Bom.defers), e o Hard
deixa de pe a mana da anulacao que tem na mao (reserve_counter).

A anulacao e uma opcao da partida (table_state['bot']['counter'], ligada se ninguem desligar) e
so existe em partida com bot: os desvios da mesa (human_before / human_after) nao fazem nada sem
assento de bot, e bot pausado nao anula.
"""
import logging
import re
from dataclasses import dataclass, replace
from functools import lru_cache

from . import cards as C
from . import common
from . import memory
from . import phrases
from . import triggers
from .actor import Actor
from .brains import LATE, block_score, brain_for, creature_value
from .effects import Applier, change_life, token_text
from .cards import with_x
from .mana import Wallet, cast, plan_cost, plan_taps
from .view import bot_state, info_of, read_table

log = logging.getLogger('engine.bot')

LEVELS = ('bom', 'hard')              # quem anula
OFF_TURN = ('medio', 'bom', 'hard')    # quem joga na vez dos outros
CARD_COST = 1.5            # quanto vale a carta gasta, na mesma moeda da conta de combate
ANSWER_GAIN = {'medio': 2.0, 'bom': 1.5, 'hard': 0.75}
TRICK_GAIN = {'medio': 2.0, 'bom': 1.5, 'hard': 0.75}
KEEP_LIFE = 8
VALUE_KINDS = frozenset(['draw', 'gain', 'tokens'])     # instantanea sem alvo que vale por si no fim do turno alheio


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
    return level if level in OFF_TURN else ''


def safe(effect):
    """Efeito que pode sair no meio da jogada de outro jogador sem risco de acabar a partida ali:
    nada que tire vida de jogador (a remocao e o dano vao sempre numa criatura ou permanente escolhida)."""
    if effect.kind == 'damage':
        return effect.to in ('creature', 'any')
    return effect.kind in ('remove', 'pump', 'draw', 'gain', 'tokens', 'counters', 'fetch', 'fog')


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
    done = Applier(game_id, actor, brain, info.name, inner=inner)
    done.self_id = card.id                # "Exile ~" no fim da magica
    done.run(info.effects)
    text = '%s%s conjurou %s%s' % (lead, actor.nick, info.name, paid_text(paid))
    if done.parts:
        text += ': ' + '; '.join(done.parts)
    actor.say(text, 'cast_spell', {
        'bot': True, 'seat': actor.seat, 'card': info.name, 'image': card.image, 'card_id': card.id,
        'paid': paid['cost'], 'sources': paid['taps'], 'marks': done.marks, 'todo': done.todo, 'instant': True,
    }, inner=inner)
    return True


def _setup(game_id, seat, empty=False):
    """empty: serve mesmo sem instantanea na mao (o lampejo e olhado a parte)."""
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
    if not view.hand or common.silenced(view, view.active_seat) and view.active_seat != seat:
        return None
    options = instants(game, gp, view, Wallet(game, gp))
    if not options and not empty:
        return None
    return game, level, gp, view, options


# ---------------------------------------------------------------- qualquer carta fora da vez, pelo caminho da vez
class Quiet(Actor):
    """As maos do bot dentro da jogada de outro: nada abre entrada propria no desfazer."""

    def act(self, action, data=None):
        return self.inner(action, data)


def off_turn(game, gp, inner, lead):
    """Um Turn do bot na vez de outro: paga, conjura e resolve como na vez dele, sem perguntar a mesa."""
    from .turn import Turn
    turn = Turn(game, gp, (Quiet if inner else Actor)(game.id, gp), bot_state(game.table_state))
    turn.away, turn.lead = True, lead
    return turn


def ready_now(turn, view, wanted):
    """[Play] das cartas da mao que `wanted(info)` aceita e que ele paga agora."""
    from game.models import GameObject
    from .brains import Play
    wallet, found = Wallet(turn.game, turn.gp), []
    objects = {str(obj.id): obj for obj in GameObject.objects.filter(game=turn.game, owner=turn.gp, zone='hand').select_related('card')}
    for card in view.hand:
        info = card.info
        if info.is_land or not info.playable or not info.instant_speed or info.multikick or 'counter' in info.roles \
                or card.id not in objects or not wanted(info):
            continue
        x = turn.brain.choose_x(view, card, (wallet.capacity - info.cmc) // info.x_count) if info.x_count else 0
        preview = wallet.payable(objects[card.id], KEEP_LIFE, x=x) if x >= 1 else None if info.x_count else wallet.payable(objects[card.id], KEEP_LIFE)
        if preview is not None:
            if x:
                card = replace(card, info=with_x(info, x))
            found.append(Play('cast', card, cost=plan_cost(preview), taps=plan_taps(preview), x=x, prep=tuple(preview.get('bot_prep') or ())))
    return found


def carry_out(turn, view, play):
    """Conjura e resolve os gatilhos que isso dispara. True se saiu."""
    watch = triggers.open_watch(turn.game.id)
    try:
        done = turn.execute(view, play)
        turn.flush()
        notes = turn.__dict__.pop('_trigger_notes', None) or {'events': [], 'cast': []}
        triggers.flush(turn.game.id, notes['events'], inner=turn.away and isinstance(turn.actor, Quiet), cast_ids=notes['cast'])
        return bool(done)
    finally:
        triggers.close_watch(watch)


def surprise(game, gp, brain, view, units, score, base, level, inner):
    """Atacado: uma criatura com lampejo entra para bloquear, se a conta do combate melhora bastante."""
    turn = off_turn(game, gp, inner, 'Em resposta ao ataque, ')
    best = None
    for play in ready_now(turn, view, lambda info: info.is_creature):
        unit = play.perm.unit(creature_value(play.perm))
        unit.can_block, unit.seat, unit.tapped = True, gp.seat_position, False
        gain = score(units, [unit]) - base
        if best is None or gain > best[0]:
            best = (gain, play)
    return best is not None and best[0] >= ANSWER_GAIN[level] and carry_out(turn, view, best[1])


def late(view, effect):
    """Pode sair no fim do turno de outro? Nada que acabe a partida no meio da jogada alheia."""
    if effect.kind == 'damage':
        return effect.to in ('creature', 'any', 'player') and all(effect.amount < other.life for other in view.opponents())
    return effect.kind in LATE and effect.kind not in ('pump', 'fog', 'protect')


def late_bar(brain, view):
    """Quanto o alvo de uma remocao precisa valer no fim do turno do oponente."""
    return max(getattr(brain, 'late_value', 0.0), brain.hold_value) - (1.5 if len(view.hand) >= 5 else 0.0)


def worth_it(brain, view, info):
    """Remocao simples so sai com alvo que valha (modal e permanente sao pesados pelo valor da jogada)."""
    first = info.effects[0] if info.effects and not info.is_permanent and not info.modes else None
    if first is None or first.kind not in ('remove', 'damage'):
        return True
    options = brain.removal_candidates(view, first) if first.kind == 'remove' else brain.burn_candidates(view, first) if first.to in ('creature', 'any') else []
    return first.amount > 1 and first.kind == 'remove' and len(options) > 1 or any(brain.target_value(view, perm) >= late_bar(brain, view) for perm in options)


def deploy(game_id, seat, lead, inner):
    """Fim do turno de quem joga antes: criaturas com lampejo, magicas modais e o que mais a mana que sobrou pagar."""
    from .brains import Context
    done = 0
    for _ in range(4):
        found = _setup(game_id, seat, empty=True)
        if found is None:
            break
        game, level, gp, view, _ = found
        turn = off_turn(game, gp, inner, lead)
        plays = ready_now(turn, view, lambda info: info.is_permanent or bool(info.modes) or all(effect.kind in LATE for effect in info.effects) and worth_it(turn.brain, view, info))
        best = None
        for play in plays:
            play.value = turn.brain.play_value(Context(view=view, plays=plays, capacity=play.cost), play)
            info = play.perm.info
            effects = () if info.is_permanent else info.modes[play.mode] if info.modes and play.mode is not None else info.effects
            if play.value > 0.3 and all(late(view, effect) for effect in effects) and (best is None or play.value > best.value):
                best = play
        if best is None or not carry_out(turn, view, best):
            break
        done += 1
    return done


# ---------------------------------------------------------------- salvar uma permanente do bot
_HARD = re.compile(r'\b(?:hexproof|shroud|protection from)\b', re.I)


def save_perm(game_id, seat, object_id, how):
    """Vao destruir, exilar ou devolver esta permanente do bot: ele responde com uma protecao da mao? O nome da carta, ou ''."""
    from django.db import transaction
    try:
        with transaction.atomic():
            return _save_perm(game_id, seat, str(object_id), how)
    except Exception:
        log.exception('bot da partida %s, assento %s: erro ao proteger uma permanente', game_id, seat)
        return ''


def _save_perm(game_id, seat, object_id, how):
    found = _setup(game_id, seat, empty=True)
    if found is None:
        return ''
    game, level, gp, view, _ = found
    perm = view.perm(object_id)
    if perm is None or not (perm.is_commander or perm.is_creature and creature_value(perm) >= 4.0):
        return ''
    turn = off_turn(game, gp, True, 'Em resposta, ')

    def helps(info):
        first = info.effects[0] if info.effects and not info.is_permanent and not info.modes else None
        if first is None or first.kind not in ('protect', 'pump') or first.on not in ('target', 'team'):
            return False
        words = ' '.join(first.keywords)
        return bool(_HARD.search(words)) or how == 'destroy' and 'indestructible' in words
    plays = ready_now(turn, view, helps)
    if not plays:
        return ''
    play = min(plays, key=lambda item: item.cost)
    from .windows import Locked
    turn.brain = Locked(turn.brain, {'id': perm.id})
    return play.perm.name if carry_out(turn, view, play) else ''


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
    found = _setup(game_id, seat, empty=True)
    if found is None or not units:
        return set()
    game, level, gp, view, options = found
    brain = brain_for(level)
    me = view.seats[seat]
    life, taken = me.life, me.commander_damage
    blockers = [perm.unit(creature_value(perm)) for perm in view.creatures(seat) if perm.can_block]

    def score(attackers, more=()):
        if not attackers:
            return 0.0
        assign = legal(brain.choose_blocks(attackers, blockers + list(more), life, taken), attackers)
        return block_score(attackers, assign, life, taken)[0]

    base = score(units)
    best = None
    foggy = [(card, preview) for card, preview in options if any(effect.kind == 'fog' for effect in card.info.effects)]
    if foggy:
        from .combat import resolve
        from .fight import commander_would_kill
        out = resolve(units, legal(brain.choose_blocks(units, blockers, life, taken), units, blockers))
        # Neblina so quando o golpe mata, ou leva quase metade da vida
        if out.player_damage >= life or commander_would_kill(out, taken) or me.life - out.player_damage < 12 and out.player_damage >= 0.45 * life:
            card, preview = min(foggy, key=lambda item: plan_cost(item[1]))
            if play(game_id, Actor(game_id, gp), brain, card, preview, 'Em resposta ao ataque, ', inner):
                return {unit.id for unit in units}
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
        surprise(game, gp, brain, view, units, score, base, level, inner)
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
    if str(ending_seat) not in (bot_state(game.table_state).get('seats') or {}):
        # A etapa final de um humano: "at the beginning of each end step" das permanentes dos bots
        done += triggers.human_phase(game_id, 'end', ending_seat, inner=inner)
    for _ in range(2):
        found = _setup(game_id, following)
        if found is None:
            break
        game, level, gp, view, options = found
        brain = brain_for(level)
        best = None
        # com a mao cheia ele aceita alvo menor: carta parada na mao nao ajuda
        bar = late_bar(brain, view)
        for card, preview in options:
            effect = card.info.effects[0]
            if effect.kind == 'remove':
                targets = brain.removal_candidates(view, effect)
                weight = 0.45 if effect.how == 'bounce' else 1.0
            elif effect.kind == 'damage':
                targets = brain.burn_candidates(view, effect)
                weight = 1.0
            else:
                # Compra, vida ou fichas: a mana que ficou de pe (a da anulacao que nao foi usada) nao se perde
                if all(other.kind in VALUE_KINDS for other in card.info.effects):
                    value = brain.spell_value(view, card.info.effects)
                    if value > 0 and (best is None or value * 0.5 > best[0]):
                        best = (value * 0.5, card, preview, None)
                continue
            for perm in targets:
                value = brain.target_value(view, perm)
                if value >= bar and (best is None or value * weight > best[0]):
                    best = (value * weight, card, preview, perm)
        if best is None:
            break
        aimed = brain if best[3] is None else Aimed(brain, best[3].id)
        if not play(game_id, Actor(game_id, gp), aimed, best[1], best[2], lead, inner):
            break
        done += 1
    return done + deploy(game_id, following, lead, inner)


# ================================================================ anulacao
# A leitura e estrita: a carta so e usada quando TODAS as frases dela sao entendidas. O que sobra
# (Mana Drain, Arcane Denial, modais, custo com X...) continua na mao, como antes.
COUNTER_KEY = 'counter'          # table_state['bot']['counter']: False desliga a anulacao na partida
ZONE_TEXT = {'graveyard': 'o cemitério', 'exile': 'o exílio', 'hand': 'a mão do dono', 'command': 'a zona de comando',
             'top': 'o topo do deck do dono', 'bottom': 'o fundo do deck do dono'}
_SPELL_TYPES = frozenset(['legendary', 'creature', 'artifact', 'enchantment', 'planeswalker', 'instant', 'sorcery', 'battle'])
_COUNTER_RE = re.compile(
    r"^Counter target (?:(?:activated(?: ability)?(?:,| or) )?triggered ability,? or )?(?:(?P<spec>[a-z][a-z, -]*?) )?spell(?P<wide>, activated ability, or triggered ability| or ability)?(?: you don't control)?"
    r"(?: with mana value (?P<mv>\d+)(?: or (?P<cmp>less|greater))?)?"
    r"(?P<hand> \[that wasn't cast from its owner's hand\])?"
    r"(?: unless its controller pays \{(?P<tax>\d+)\}(?: (?P<plus>plus an additional \{1\} )?for each (?P<each>.+))?)?$")
_C_TOP = re.compile(r"^If that spell is countered this way, put it on (?P<w>top|the bottom) of its owner's library instead of into that player's graveyard$", re.I)
_C_EITHER_END = re.compile(r"^If that spell is countered this way, put that card on your choice of the top or bottom of its owner's library instead of into that player's graveyard$", re.I)
_C_DRAWS = re.compile(r"^Its controller (?:may )?draws? (?:up to )?" + C._NUM + r" cards?(?: at the beginning of the next turn's upkeep)?$", re.I)
_C_LIFE = re.compile(r'^As an additional cost to cast this spell, pay (\d+) life$', re.I)
# O que o bot perde ao usar a anulacao sem isto: so vantagem dele (a conta de leitura marca a carta como lida em parte)
_C_SPARE = (
    re.compile(r"^At the beginning of your next (?:first )?main phase, (?:you may )?add ", re.I),
    re.compile(r"^(?:Its controller|Your opponents) can't cast (?:noncreature )?spells this turn$", re.I),
    re.compile(r"^If [^.]+, (?:instead )?counter that spell(?: unless its controller pays \{\d+\})?(?: instead)?(?:, .+)?$", re.I),
    re.compile(r"^Counter that spell instead if .+$", re.I),
    re.compile(r"^If (?:that spell's|the amount of mana|it was|that spell targets) .+$", re.I),
    re.compile(r"^You get an amount of \{E\} ", re.I),
    re.compile(r"^(?:Storm|Cascade|Teamwork \d+)$"),
    re.compile(r"^You may (?:cast|shuffle|return) .+$", re.I),
    re.compile(r"^Its controller (?:loses life equal|discards a card)", re.I),
)
_C_EXILE = re.compile(r"^If that spell is countered this way, exile it instead of putting it into its owner's graveyard$", re.I)
_C_HAND = re.compile(r"^If that spell is countered this way, put it into its owner's hand instead of into that player's "
                     r"graveyard$", re.I)
_C_LOSE = re.compile(r'^Its controller loses ' + C._NUM + r' life$', re.I)
# Frases que nao mudam o que a anulacao faz: o bot paga sempre o custo de mana impresso
_C_IGNORE = (
    re.compile(r"^(?:This spell|~) can't be countered$", re.I),
    re.compile(r'^This spell costs .+ less to cast.*$', re.I),
    re.compile(r"^(?:If [^,]+, )?you may .+ rather than pay (?:this spell's|~'s) mana cost$", re.I),
    re.compile(r'^If you control a commander, you may cast this spell without paying its mana cost$', re.I),
    re.compile(r'^Cleave (?:\{[^}]+\})+$'),
    C._OPTIONAL_LINE,
    re.compile(r'^Devoid$|^~ gains? devoid$', re.I),
    re.compile(r'^When you cycle this card, you may ', re.I),
    re.compile(r'^As an additional cost to cast this spell, you may ', re.I),
    re.compile(r'^If they do, (?:you |surveil|scry|draw|create)', re.I),       # so vale quando o dono paga, e ai o bot nem usa
)
# Tibalt's Trickery: quem perdeu a magica ganha outra, do proprio deck
_C_TRICK = re.compile(r"^Choose 1, 2, or 3 at random\. Its controller mills that many cards, then exiles cards from the top of their library until they exile a nonland card with a different name "
                      r"than that spell\. They may cast that card without paying its mana cost\. (?:Then )?they put the exiled cards on the bottom of their library in a random order$", re.I)
_CANT_BE_COUNTERED = re.compile(r"can't be countered", re.I)
_OWN_CANT = r"(?:this spell|~) can't be countered[^.\n]*"


@dataclass(frozen=True)
class Counter:
    """Uma anulacao lida inteira."""
    types: frozenset = frozenset()     # a magica precisa ter um destes tipos (vazio: qualquer)
    non: frozenset = frozenset()       # e nenhum destes ("noncreature")
    colors: frozenset = frozenset()    # e uma destas cores (vazio: qualquer)
    mv_max: int = None
    mv_min: int = None
    not_from_hand: bool = False        # Wash Away pelo custo normal: so magica que nao veio da mao
    tax: int = 0                       # "unless its controller pays {N}": so e usada se o dono nao tem como pagar
    each: tuple = ()                   # ... mais {N} por esta contagem (phrases.count): Counter.price
    step: int = 1                      # quanto cada um soma na taxa
    life: int = 0                      # custo a mais em vida
    left: tuple = ()                   # frases que o bot perde (nenhuma e custo nem ajuda quem perdeu a magica)
    to: str = 'graveyard'              # para onde vai a carta anulada: graveyard | exile | hand | top | bottom
    gifts: tuple = ()                  # o que acontece com quem conjurou: ('tokens', ficha) | ('lose', N)
    after: tuple = ()                  # o que o bot faz em seguida (efeitos de cards.py: comprar, ganhar vida)

    def price(self, view):
        """A taxa agora."""
        if not self.each:
            return self.tax
        from .view import count_value
        return self.tax + self.step * count_value(view, view.me, self.each)


@dataclass
class Option:
    card: object          # a anulacao, na mao do bot (view.Perm)
    counter: Counter
    preview: dict         # plano de pagamento
    cost: int


def _spec(text):
    types, non, colors = set(), set(), set()
    for word in re.split(r'[,\s]+', (text or '').strip()):
        if not word or word == 'or':
            continue
        if word in _SPELL_TYPES:
            types.add(word)
        elif word.startswith('non') and word[3:] in _SPELL_TYPES:
            non.add(word[3:])
        elif word in C._COLOR_WORDS:
            colors.add(C._COLOR_WORDS[word])
        else:
            return None
    if types and non or 'legendary' in types and ' or ' not in (text or ''):
        return None
    return frozenset(types), frozenset(non), frozenset(colors)


@lru_cache(maxsize=2048)
def read_counter(name, type_line, oracle_text):
    """Counter se a carta e uma instantanea de anulacao que o bot entende por inteiro; senao None."""
    types = {word.lower() for word in (type_line or '').split('—')[0].split()}
    if 'instant' not in types:
        return None
    sentences, spare, life = [], [], 0
    lines = [phrases.plain_line(line) for line in C.clean_text(phrases.spell_out(oracle_text), name)]
    choose = next((place for place, line in enumerate(lines) if re.match(r'^Choose (?:one|one or both|one or more) \u2014$', line)), None)
    if choose is not None:              # escolher so o modo da anulacao e sempre permitido
        modes = [line for line in lines[choose + 1:] if line.startswith('\u2022')]
        ours = [line for line in modes if re.match(r'^\u2022 Counter target ', line)]
        if len(ours) != 1 or len(lines) != choose + 1 + len(modes):
            return None
        lines = lines[:choose] + [phrases.plain_mode(ours[0])]
        spare = [line for line in modes if line not in ours]
    for line in lines:
        sentences.extend(C._sentences(line))
    main, rest = None, []
    for sentence in sentences:
        match = re.match(r'^(Counter target .+?), then (.+)$', sentence)
        if match and main is None:
            sentence, more = match.groups()
            rest.append(more[:1].upper() + more[1:])
        match = _C_LIFE.match(sentence)
        if match:
            life = int(match.group(1))
            continue
        if any(rule.match(sentence) for rule in _C_IGNORE):
            continue
        if main is None:
            main = _COUNTER_RE.match(sentence)
            if main is None:
                return None
            continue
        rest.append(sentence)
    if main is None:
        return None
    spec = _spec(main.group('spec'))
    if spec is None:
        return None
    fields = {'types': spec[0], 'non': spec[1], 'colors': spec[2], 'not_from_hand': bool(main.group('hand')),
              'tax': int(main.group('tax') or 0)}
    if main.group('each'):
        count = phrases.count('the number of ' + _many(main.group('each'))) or phrases.count(main.group('each'))
        if count is None:
            return None
        fields['each'] = count
        if not main.group('plus'):
            fields['tax'], fields['step'] = 0, int(main.group('tax'))
    if main.group('mv') and not main.group('cmp'):
        fields['mv_max'] = fields['mv_min'] = int(main.group('mv'))
    elif main.group('mv'):
        fields['mv_max' if main.group('cmp') == 'less' else 'mv_min'] = int(main.group('mv'))
    gifts, own = [], []
    if _C_TRICK.match('. '.join(rest)):
        gifts, rest = [('trick', 0)], []
    for sentence in rest:
        if _C_EXILE.match(sentence):
            fields['to'] = 'exile'
            continue
        if _C_HAND.match(sentence):
            fields['to'] = 'hand'
            continue
        match = C._RIDER_TOKEN.match(sentence)
        if match:
            token = C.parse_token(re.sub(r'^creates ', 'create ', match.group(1), flags=re.I))
            if token is None:
                return None
            gifts.append(('tokens', token))
            continue
        match = _C_LOSE.match(sentence)
        if match and C.number(match.group(1)):
            gifts.append(('lose', C.number(match.group(1))))
            continue
        match = _C_TOP.match(sentence)
        if match or _C_EITHER_END.match(sentence):
            fields['to'] = 'top' if match and match['w'] == 'top' else 'bottom'
            continue
        match = _C_DRAWS.match(sentence)
        if match and C.number(match.group(1)):
            gifts.append(('draw', C.number(match.group(1))))
            continue
        if any(rule.match(sentence) for rule in _C_SPARE):
            spare.append(sentence)
            continue
        own.append(sentence)
    with phrases.context(spell=True, controller=True):
        after, unread = C.parse_sentences(own) if own else ([], [])
    if unread or any(effect.kind not in _C_AFTER for effect in _every(after)):
        return None
    return Counter(gifts=tuple(gifts), after=tuple(after), left=tuple(spare), life=life, **fields)


# O que pode vir depois da anulacao, no meio da jogada de outra pessoa: nada que mate um jogador ali nem peca um alvo que mude a mesa
_C_AFTER = frozenset(['draw', 'gain', 'later', 'counted', 'tokens', 'mill', 'untap', 'scry', 'surveil', 'amass', 'proliferate', 'mark', 'counters', 'venture', 'hurt', 'ring',
                      'extra_land', 'discard', 'named', 'connive'])


def _every(effects):
    for effect in effects:
        yield effect
        yield from _every(effect.riders)


def _many(text):
    """'Faerie you control' -> 'Faeries you control' (as contagens sao lidas no plural)."""
    head, _, tail = text.partition(' ')
    if head.lower() in ('card', 'creature', 'artifact', 'land', 'enchantment') or head[:1].isupper():
        head += '' if head.endswith('s') else 's'
        return (head + ' ' + tail).strip()
    return text


def counter_of(card):
    """Counter de uma carta do banco (cards.models.Card), ou None. Carta de duas faces fica de fora."""
    if card is None or (getattr(card, 'layout', '') or 'normal') not in ('normal', 'modal_dfc'):
        return None
    return read_counter(card.name, card.type_line or '', card.oracle_text or '')


def holds_counter(perm):
    """Esta carta da mao (view.Perm) e uma anulacao que o bot sabe usar? (para o mulligan e o descarte)"""
    info = perm.info
    if 'counter' not in info.roles or 'instant' not in info.types or not perm.card_id:
        return False
    from realtime.consumers import cached_cards
    return counter_of(cached_cards([perm.card_id]).get(perm.card_id)) is not None


def fits(counter, info, colors, from_zone, x=None):
    """A anulacao pode mirar esta magica?"""
    types = set(info.types)
    if counter.types and not (counter.types & types):
        return False
    if counter.non & types:
        return False
    if counter.colors and not (counter.colors & set(colors or '')):
        return False
    if counter.not_from_hand and from_zone == 'hand':
        return False
    if counter.mv_min is not None and info.cmc < counter.mv_min:
        return False                      # com X no custo o valor so aumenta: o impresso ja decide
    if counter.mv_max is not None:
        if info.has_x and x is None:
            return False                  # nao se sabe o X que o humano pagou
        if info.cmc + (int(x or 0) if info.has_x and info.x_value is None else 0) > counter.mv_max:
            return False
    return True


def counters_on(state):
    return bool(state.get('seats')) and not state.get('paused') and state.get(COUNTER_KEY) is not False


def protected(game, spell, face):
    """A magica nao pode ser anulada: pelo texto dela ou por uma permanente do campo que diga isso de outras
    magicas (Cavern of Souls, Allosaurus Shepherd...). Na duvida a resposta e sim: o bot nao anula."""
    from game.models import GameObject
    from engine.assist import board
    if _CANT_BE_COUNTERED.search(face['text'] or ''):
        return True
    for other in GameObject.objects.filter(game=game, zone='battlefield', is_face_down=False).exclude(
            id=spell.id).select_related('card'):
        other_face = board.face(other)
        text = other_face['text'] or ''
        if not _CANT_BE_COUNTERED.search(text):
            continue
        # O "This spell can't be countered" de quem ja esta no campo nao protege mais ninguem
        short = (other_face['name'] or '').split(',')[0]
        own = _OWN_CANT.replace('~', '~|' + re.escape(other_face['name']) + ('|' + re.escape(short) if short else ''))
        if _CANT_BE_COUNTERED.search(re.sub(own, '', text, flags=re.I)):
            return True
    return False


def counter_options(game, gp, view, info, colors, from_zone, x, caster):
    """[Option] das anulacoes da mao do bot que miram esta magica e que ele paga agora."""
    from game.models import GameObject
    found = []
    objects = wallet = room = None
    for card in view.hand:
        if 'counter' not in card.info.roles or 'instant' not in card.info.types:
            continue
        if objects is None:
            objects = {str(obj.id): obj for obj in GameObject.objects.filter(
                game=game, owner=gp, zone='hand').select_related('card')}
        obj = objects.get(card.id)
        counter = counter_of(obj.card) if obj is not None else None
        if counter is None or not fits(counter, info, colors, from_zone, x):
            continue
        if counter.tax or counter.each:
            if room is None:
                room = Wallet(game, caster).capacity
            if room >= counter.price(view):
                continue                  # o dono pagaria: a carta seria gasta a toa
        if counter.life and view.my.life < counter.life + KEEP_LIFE:
            continue
        if any(effect.kind == 'hurt' and effect.amount >= caster.life for effect in _every(counter.after)):
            continue
        if any(kind == 'lose' and amount >= caster.life for kind, amount in counter.gifts):
            continue                      # nada que acabe com um jogador no meio da jogada dele
        if wallet is None:
            wallet = Wallet(game, gp)
        preview = wallet.payable(obj, KEEP_LIFE)
        if preview is not None:
            found.append(Option(card, counter, preview, plan_cost(preview)))
    return found


def respond_to_cast(game_id, caster_seat, object_id, from_zone='hand', x=None, inner=False, rng=None):
    """Alguem conjurou a carta `object_id` (ela esta no campo): algum bot anula?

    Devolve {'by', 'nick', 'with', 'to'} se foi anulada (a carta ja saiu do campo), ou None. Nunca levanta
    erro: se a anulacao falha no meio, o que ela fez e desfeito e a magica segue."""
    try:
        return _respond_to_cast(game_id, caster_seat, object_id, from_zone, x, inner, rng)
    except Exception:
        log.exception('bot da partida %s: erro ao responder a uma magica do assento %s', game_id, caster_seat)
        return None


def _respond_to_cast(game_id, caster_seat, object_id, from_zone, x, inner, rng):
    from django.db import transaction
    from game.models import Game, GameObject
    from engine.assist import board
    game = Game.objects.get(id=game_id)
    state = bot_state(game.table_state)
    if game.status == 'finished' or not counters_on(state):
        return None
    levels = {int(seat): saved.get('level') for seat, saved in (state.get('seats') or {}).items()
              if isinstance(saved, dict) and saved.get('level') in LEVELS and int(seat) != caster_seat}
    if not levels:
        return None
    spell = GameObject.objects.select_related('card').filter(
        game=game, id=object_id, zone='battlefield', is_token=False, is_face_down=False).first()
    if spell is None or spell.card_id is None:
        return None
    info = info_of(spell)
    if info.is_land:
        return None
    players = {gp.seat_position: gp for gp in game.players.select_related(
        'player', 'deck__commander', 'deck__partner_commander').all()}
    caster = players.get(caster_seat)
    if caster is None:
        return None
    face = board.face(spell)
    safe_to_counter = None
    # Na ordem da mesa, a partir de quem conjurou
    for seat in sorted(levels, key=lambda number: ((number - caster_seat) % 64, number)):
        gp = players.get(seat)
        if gp is None or not gp.is_alive:
            continue
        view = read_table(game, me=seat)
        if not view.hand or common.silenced(view, caster_seat):
            continue
        options = counter_options(game, gp, view, info, spell.card.colors or '', from_zone, x, caster)
        if not options:
            continue
        if safe_to_counter is None:
            safe_to_counter = not protected(game, spell, face)
        if not safe_to_counter:
            return None
        brain = brain_for(levels[seat], rng)
        option = brain.wants_counter(view, info, caster_seat, bool(spell.is_commander), options)
        if option is None:
            continue
        try:
            with transaction.atomic():
                return _counter(game_id, gp, brain, option, spell, face, caster, inner)
        except Exception:
            log.exception('bot da partida %s, assento %s: a anulacao falhou e foi desfeita', game_id, seat)
            return None
    return None


def _trick(game_id, caster, spell, brain):
    """Tibalt's Trickery: tritura de 1 a 3, exila ate achar outra magica, e quem perdeu a dele pode conjura-la sem pagar."""
    from game.models import GameObject
    from .families import free_ok, free_worth
    from .view import zone_cards
    theirs, seat = Actor(game_id, caster), caster.seat_position
    view = read_table(caster.game, me=seat)
    library = zone_cards(view, list(GameObject.objects.filter(game_id=game_id, owner=caster, zone='library').order_by('zone_position')), seat)
    many = brain.rng.randint(1, 3)
    for card in library[:many]:
        theirs.ok('move_card', {'object_id': card.id, 'zone': 'graveyard'}, inner=True)
    away, found = [], None
    for card in library[many:]:
        away.append(card)
        if not card.info.is_land and card.name != spell.card.name:
            found = card
            break
    for card in away:
        theirs.ok('move_card', {'object_id': card.id, 'zone': 'exile'}, inner=True)
    parts = ['%s triturou %d' % (caster.player.nickname, many)]
    if found is not None and not caster.player.is_bot:
        for card in away[:-1]:
            theirs.ok('put_bottom', {'object_id': card.id}, inner=True)
        return parts + ['%s está no exílio: %s pode conjurar sem pagar, ou pôr no fundo do deck' % (found.name, caster.player.nickname)]
    if found is not None and free_ok(found.info) and free_worth(brain, view, found) > 0:
        other = Applier(game_id, theirs, brain, found.name, inner=True)
        other.cast_free(found, 'conjurou %s sem pagar' % found.name)
        parts.append('%s %s' % (caster.player.nickname, '; '.join(other.parts)))
        away.remove(found)
    brain.rng.shuffle(away)
    for card in away:
        theirs.ok('put_bottom', {'object_id': card.id}, inner=True)
    return parts


def _counter(game_id, gp, brain, option, spell, face, caster, inner):
    from .turn import paid_text
    actor = Actor(game_id, gp)
    card, counter = option.card, option.counter
    paid = cast(actor, card.id, KEEP_LIFE, prep=option.preview.get('bot_prep'), inner=True)
    if paid is None:
        raise RuntimeError('pagamento recusado')
    actor.ok('move_card', {'object_id': card.id, 'zone': 'graveyard'}, inner=True)
    zone = counter.to
    if spell.is_commander and zone in ('graveyard', 'exile', 'top', 'bottom'):
        zone = 'command'
    applier = Applier(game_id, actor, brain, card.name, inner=True)
    applier.event = {'player': caster.seat_position, 'amount': 0, 'subject': '', 'card': str(spell.id), 'who': caster.seat_position,
                     'mv': int(getattr(spell.card, 'cmc', 0) or 0)}
    if zone in ('top', 'bottom'):
        Actor(game_id, caster).ok('put_top' if zone == 'top' else 'put_bottom', {'object_id': str(spell.id)}, inner=True)
    else:
        actor.ok('move_card', {'object_id': str(spell.id), 'zone': zone}, inner=True)
    if counter.life:
        change_life(actor, gp.seat_position, -counter.life, inner=True)
    from . import seats as S
    S.change_seat(game_id, gp.seat_position, lambda mine: mine.update(waited=0))      # a espera rendeu
    caster_seat, caster_nick = caster.seat_position, caster.player.nickname
    caster_actor = Actor(game_id, caster)
    parts = ['a carta foi para %s' % ZONE_TEXT[zone]]
    for kind, what in counter.gifts:
        if kind == 'tokens':
            ids = applier.make_tokens(what, for_seat=caster_seat)
            if caster.player.is_bot:
                S.mark_fresh(game_id, caster_seat, ids)
            parts.append('%s criou %s' % (caster_nick, token_text(what)))
        elif kind == 'trick':
            parts.extend(_trick(game_id, caster, spell, brain))
        elif kind == 'draw':
            for _ in range(what):
                (caster_actor.inner)('draw_card', {})
            parts.append('%s comprou %d' % (caster_nick, what))
        elif kind == 'lose':
            change_life(actor, caster_seat, -what, inner=True)
            parts.append('%s perdeu %d de vida' % (caster_nick, what))
    applier.run(counter.after)
    parts.extend(applier.parts)
    name = face['name'] or spell.card.name
    text = '%s anulou %s (de %s) com %s%s: %s' % (actor.nick, name, caster_nick, card.name, paid_text(paid),
                                                   '; '.join(parts))
    marks = [{'id': str(spell.id), 'name': name, 'image': face['image'], 'seat': caster_seat}] + list(applier.marks)
    actor.say(text, 'cast_spell', {
        'bot': True, 'seat': actor.seat, 'card': card.name, 'image': card.image, 'card_id': card.id,
        'paid': paid['cost'], 'sources': paid['taps'], 'marks': marks, 'todo': applier.todo, 'instant': True,
        'counter': {'by': actor.seat, 'with': card.name, 'spell': name, 'spell_id': str(spell.id),
                    'spell_image': face['image'], 'spell_seat': caster_seat, 'to': zone},
    }, inner=True)
    return {'by': actor.seat, 'nick': actor.nick, 'with': card.name, 'to': zone}


def pay_gifts(game_id, actor, counter, caster, spell):
    """Uma pessoa anulou a magica do bot: o que a anulacao da a quem perdeu (Swan Song: um passaro). O resto da carta e com quem a jogou."""
    from . import seats as S
    applier = Applier(game_id, actor, brain_for((actor.gp.player.bot_level or 'medio')), spell.card.name, inner=True)
    parts = []
    for kind, what in counter.gifts:
        if kind == 'tokens':
            S.mark_fresh(game_id, caster.seat_position, applier.make_tokens(what, for_seat=caster.seat_position))
            parts.append('criou %s' % token_text(what))
        elif kind == 'draw':
            for _ in range(what):
                actor.inner('draw_card', {})
            parts.append('comprou %d' % what)
        elif kind == 'lose':
            change_life(actor, caster.seat_position, -what, inner=True)
            parts.append('perdeu %d de vida' % what)
    if parts:
        actor.say('%s %s' % (actor.nick, '; '.join(parts)), data={'bot': True, 'seat': actor.seat}, inner=True)


def reserve_counter(turn, view, reserved):
    """Na vez do bot (turn.Turn.pick): as fontes que ficam de pe para a anulacao que ele tem na mao.

    Decide antes da primeira jogada do turno e de novo quando a mesa muda por fora do plano (turn.Turn.replan);
    devolve o conjunto de fontes guardadas."""
    try:
        if turn.level not in LEVELS or not counters_on(view.state) or turn.me.get('guard') == turn.game.turn_number:
            return reserved
        turn.save(guard=turn.game.turn_number)
        first = turn.me.get('waited_turn') != turn.game.turn_number
        waited = int(turn.me.get('waited') or 0)
        from game.models import GameObject
        wallet = Wallet(turn.game, turn.gp, used=reserved)
        best = None
        for card in view.hand:
            if 'counter' not in card.info.roles or 'instant' not in card.info.types:
                continue
            obj = GameObject.objects.filter(game=turn.game, id=card.id, zone='hand').select_related('card').first()
            counter = counter_of(obj.card) if obj is not None else None
            if counter is None:
                continue
            preview = wallet.payable(obj, KEEP_LIFE)
            if preview is not None and (best is None or plan_cost(preview) < best[0]):
                best = (plan_cost(preview), counter, plan_taps(preview))
        if best is None or not turn.brain.holds_counter(view, best[1], best[0], wallet.capacity):
            if first:
                turn.save(waited=0)
            return reserved
        reserved = frozenset(reserved) | frozenset(best[2])
        turn.save(reserved=sorted(reserved))
        if first:
            turn.save(waited=waited + 1, waited_turn=turn.game.turn_number)     # turnos seguidos guardando a mana
        return reserved
    except Exception:
        log.exception('bot da partida %s, assento %s: erro ao guardar mana para anular', turn.game.id, turn.seat)
        return reserved


# ---------------------------------------------------------------- a jogada de um humano
# Desvios chamados por realtime.consumers em volta de cada jogada de humano numa partida com bots:
# antes, o retrato da mesa (triggers.Watch) e de onde a carta sai; depois, a anulacao e os gatilhos
# das permanentes dos bots. Tudo por dentro da jogada do humano: o desfazer dele volta tudo junto.
HUMAN_WATCHED = frozenset(['move_card', 'autopay_confirm', 'create_token', 'copy_object', 'draw_card', 'change_life',
                           'mill'])


def human_before(game_id, seat, action, data):
    from game.models import Game, GameObject
    table = Game.objects.filter(id=game_id).values_list('table_state', flat=True).first()
    state = bot_state(table)
    seats = state.get('seats') or {}
    if not seats or str(seat) in seats:
        return None
    watched = action in HUMAN_WATCHED and not state.get('paused')      # pausado nao age, mas ve o que se mostra
    held = {'game_id': str(game_id), 'seat': seat, 'cast': None, 'x': None, 'watch': None, 'watched': watched,
            'memory': memory.before(game_id, action, data)}
    if not watched:
        return held                       # so ensina (ou esconde) alguma coisa: mao mostrada, topo, embaralhar
    if action in ('move_card', 'autopay_confirm') and isinstance(data, dict):
        object_id = data.get('object_id')
        if isinstance(object_id, str) and object_id != 'library_top':
            try:
                row = GameObject.objects.filter(game_id=game_id, id=object_id).values_list(
                    'zone', 'owner__seat_position', 'is_token').first()
            except Exception:
                row = None
            away = data.get('cast') is True and bool(row) and row[0] in ('exile', 'library', 'graveyard')      # realtime/exilio.play_it
            if row and not row[2] and (away or row[0] in ('hand', 'command') and row[1] == seat):
                held['cast'] = (object_id, row[0])
                if action == 'autopay_confirm' and isinstance(data.get('x'), int):
                    held['x'] = data['x']
    held['watch'] = triggers.open_watch(game_id)
    return held


def human_after(held, result):
    """Depois da jogada do humano que deu certo. Devolve o que respond_to_cast devolveu (ou None)."""
    if held is None or not (isinstance(result, dict) and result.get('success')):
        return None
    memory.after(held['memory'], held['seat'], result)      # antes da anulacao: a carta conjurada ja saiu da mao
    if not held['watched']:
        return None
    countered = None
    try:
        if held['cast']:
            from game.models import GameObject
            from engine.assist import board
            object_id, from_zone = held['cast']
            obj = GameObject.objects.select_related('card').filter(
                game_id=held['game_id'], id=object_id, zone='battlefield', is_face_down=False).first()
            if obj is not None:
                face = board.face(obj)
                thing = board.thing(obj, face)
                if 'land' not in [item.lower() for item in thing['types']]:
                    # A mesma convencao dos lembretes: carta propria, nao terreno, da mao ou da zona de comando
                    # para o campo e uma magica conjurada (da mao para o cemiterio a mesa chama de descartar)
                    # O "whenever an opponent casts" resolve antes da anulacao, que assim e a ultima linha do
                    # registro: na tela o aviso mais novo e o que fica
                    triggers.cast_now(held['game_id'], {'kind': 'cast', 'seat': held['seat'], 'id': object_id,
                                                        'name': face['name'], 'thing': thing})
                    countered = respond_to_cast(held['game_id'], held['seat'], object_id, from_zone, x=held['x'],
                                                inner=True)
                    if not countered:
                        from . import windows
                        windows.played(held['game_id'], held['seat'], obj)
    except Exception:
        log.exception('bot da partida %s: erro ao olhar a jogada do assento %s', held['game_id'], held['seat'])
    triggers.flush(held['game_id'], inner=True)
    return countered


def human_close(held):
    if held is not None and held['watch'] is not None:
        triggers.close_watch(held['watch'])
