"""BOT: os quatro niveis. Cada um e uma inteligencia diferente, nao o mesmo bot com mais sorte.

    Noob   joga quase ao acaso entre o que pode pagar, mira qualquer coisa, esquece de atacar,
           bloqueia sem fazer conta, nao guarda nada.
    Medio  usa a mana na curva (a carta mais cara que da para pagar), joga o comandante, usa a
           remocao no maior alvo assim que tem, ataca quando nenhum bloqueador faz uma troca
           ruim, bloqueia so matanca de graca e para nao morrer. A conta de combate dele e a
           simples: poder contra resistencia, e quem voa. Nao poe na conta toque mortifero,
           iniciativa, golpe duplo, atropelar nem indestrutivel.
    Bom    da valor a cada jogada pela mesa (rampa e compra cedo, remocao guardada para o que
           importa, limpeza so quando esta atras), conta de combate completa com palavras-chave
           prevendo os bloqueios do defensor, segura bloqueadores se o contra-ataque mata, mira
           quem esta na frente.
    Hard   tudo do Bom, mais busca: melhor conjunto de jogadas para a mana do turno (rampa que
           se paga entra antes), todos os subconjuntos de atacantes contra cada oponente com a
           melhor resposta simulada, todos os bloqueios possiveis, checagem de letal dos dois
           lados, relogio da corrida (so abre a guarda se mata antes de morrer ou se o dano a
           mais compensa) e ameaca medida por jogador. Nao tem sorteio: nunca joga pior de proposito.

Nenhum nivel olha a mao nem a biblioteca de ninguem (view.py so entrega a propria mao).
"""
import copy
import itertools
import random
import re
from dataclasses import dataclass, field, replace

from . import limits, memory, motors, prints
from .combat import Outcome, can_block, resolve, spoils
from .cards import Filter
from .view import filter_match          # bot-cartas

NEG = -1000.0          # jogada impossivel (sem alvo)
HOLD = -0.5            # jogada possivel, mas melhor guardar
COMMANDER_LETHAL = 21
COMBO_BONUS = 15.0     # peca de um par que acaba com a partida, com a outra a mostra
BAIT_RISK = 0.15       # risco de anulacao a partir do qual vale por uma isca na frente
COUNTER_CARD = 3.0     # quanto vale a propria anulacao: so o que passa disso e ganho


# ---------------------------------------------------------------- valor das coisas
def stats_value(power, toughness, keywords, cmc=0, unread=False, commander=False, token=False):
    value = power * 1.0 + max(toughness, 0) * 0.6
    if 'flying' in keywords:
        value += 0.5 + power * 0.35
    if 'deathtouch' in keywords:
        value += 1.5
    if 'lifelink' in keywords:
        value += power * 0.3
    if 'trample' in keywords:
        value += power * 0.15
    if 'double strike' in keywords:
        value += power * 0.9
    elif 'first strike' in keywords:
        value += 0.6
    if 'vigilance' in keywords:
        value += 0.4
    if 'menace' in keywords:
        value += 0.5
    if 'indestructible' in keywords:
        value += 2.5
    if 'hexproof' in keywords:
        value += 0.8
    value += prints.worth(keywords, power)
    if 'defender' in keywords:
        value -= power * 0.8
    if unread:
        value += min(2.0, 0.3 * cmc)      # texto que o bot nao le: quem montou o deck pos a carta por algum motivo
    if commander:
        value += 2.5
    if token:
        value *= 0.85
    return max(value, 0.3)


def creature_value(perm):
    return stats_value(perm.power, perm.toughness, perm.keywords, perm.info.cmc, bool(perm.info.unread),
                       perm.is_commander, perm.is_token)


def perm_value(perm):
    if perm.is_creature:
        value = creature_value(perm)
    elif perm.is_land:
        value = 1.2
    else:
        info = perm.info
        value = 1.0 + 0.55 * info.cmc
        if info.is_mana_source:
            value += 1.0 + info.mana_amount
    return value + sum(0.3 * extra.info.cmc for extra in perm.attachments)


def life_weight(life):
    """Quanto vale 1 ponto de vida para quem tem `life`."""
    if life <= 5:
        return 1.6
    if life <= 10:
        return 1.0
    if life <= 20:
        return 0.55
    return 0.3


def theirs(view, flt, perm):
    """Filtro "that player controls" / "defending player controls": so as do jogador do acontecimento."""
    if flt.controller != 'them':
        return True
    seat = (view.__dict__.get('event') or {}).get('player')
    return seat is None or perm.seat == seat


def legal_targets(view, flt, me, how=''):
    """Permanentes do campo que o efeito pode mirar, do ponto de vista do assento `me`."""
    found = []
    for perm in view.field:
        mine = perm.seat == me
        if flt.controller in ('opp', 'them') and mine or not theirs(view, flt, perm):
            continue
        if flt.controller == 'you' and not mine:
            continue
        if not mine and (perm.has('hexproof') or perm.has('shroud') or perm.has('ward') or perm.has('protection')):
            continue
        if mine and perm.has('shroud'):
            continue
        types = perm.types   # BONUS
        if flt.types and not (set(flt.types) & types):
            continue
        if any(word in types for word in flt.exclude):
            continue
        if 'token' in flt.exclude and perm.is_token:
            continue
        if flt.combat:
            continue      # o bot joga no proprio turno, fora do combate: ninguem esta atacando ou bloqueando
        if flt.flying and not perm.has('flying'):
            continue
        if flt.power_min is not None and not (perm.is_creature and perm.power >= flt.power_min):
            continue
        if flt.power_max is not None and not (perm.is_creature and perm.power <= flt.power_max):
            continue
        if flt.toughness_max is not None and not (perm.is_creature and perm.toughness <= flt.toughness_max):
            continue
        cmc = 0 if perm.is_token or perm.face_down else perm.info.cmc
        if flt.mv_max is not None and cmc > flt.mv_max:
            continue
        if flt.mv_min is not None and cmc < flt.mv_min:
            continue
        if flt.tapped is not None and perm.tapped != flt.tapped:
            continue
        if flt.not_colors and set(flt.not_colors) & set(perm.colors or ''):
            continue
        if flt.legendary is not None and ('legendary' in types) != flt.legendary:
            continue
        if how == 'destroy' and perm.has('indestructible'):
            continue
        if not filter_match(flt, perm, me):     # bot-cartas: condicoes novas do filtro (cor, subtipo), ver view.filter_match
            continue
        found.append(perm)
    return found


def seat_threat(view, seat, me):
    """Quanto um oponente ameaca: mesa, mana, cartas na mao e a vida que ainda tem."""
    info = view.seats[seat]
    board = sum(creature_value(perm) for perm in view.creatures(seat))
    mana = sum(1 for perm in view.of(seat) if perm.is_land or perm.info.is_mana_source)
    others = sum(0.4 * perm.info.cmc for perm in view.of(seat) if not perm.is_creature and not perm.is_land)
    return board + 0.5 * mana + others + 0.35 * info.hand_count + min(info.life, 40) * 0.08


# ---------------------------------------------------------------- bloqueios
def is_lethal(outcome, life, cmd_taken=None):
    if outcome.player_damage >= life:
        return True
    for commander_id, amount in outcome.commander_damage.items():
        if (cmd_taken or {}).get(commander_id, 0) + amount >= COMMANDER_LETHAL:
            return True
    return False


def prize_of(perm):
    """(marcadores que faltam, valor) de um planeswalker ou de uma batalha; None se nao da para saber."""
    if perm.face_down:
        return None
    info = perm.info
    if 'planeswalker' in perm.types:
        usable = sum(1 for ability in info.abilities if ability.kind == 'loyalty')
        left = perm.loyalty or 0
        return (left, 1.0 + 0.5 * info.cmc + 0.25 * left + 0.6 * usable) if left > 0 else None
    left = perm.counters.get('defense') if 'battle' in perm.types else None
    return (int(left), 1.0 + 0.8 * info.cmc) if str(left or '').isdigit() and int(left) > 0 else None


def aimed(units, goal):
    """As mesmas unidades, atacando `goal` (id, marcadores, valor) ou, sem ele, o jogador."""
    for unit in units:
        unit.aim, unit.prize = (goal[0], goal[1:]) if goal else ('', None)
    return units


def share(units, goal):
    """Quem basta para derrubar `goal` vai nele; o resto ataca o jogador."""
    aimed(units, None)
    if goal:
        enough = [unit for unit in units if unit.power >= goal[1]]
        going, need = [min(enough, key=lambda unit: unit.power)] if enough else [], goal[1]
        for unit in sorted(units, key=lambda unit: -unit.power) if not going else ():
            if need > 0:
                going.append(unit)
                need -= unit.power
        aimed(going, goal)
    return units


def block_score(attackers, assign, life, cmd_taken=None, memo=None):
    """Saldo do bloqueio para quem DEFENDE."""
    outcome = resolve(attackers, assign) if memo is None else clash(attackers, assign, memo)
    if is_lethal(outcome, life, cmd_taken):
        return -1000.0 - outcome.player_damage, outcome
    score = -outcome.player_damage * life_weight(life) - spoils(outcome, attackers)
    for attacker in attackers:
        if attacker.id in outcome.dead:
            score += attacker.value
        score -= 0.25 * outcome.commander_damage.get(attacker.id, 0)
    for group in assign.values():
        for blocker in group:
            if blocker.id in outcome.dead:
                score -= blocker.value
    return score, outcome


def clash(attackers, assign, memo):
    """O mesmo que combat.resolve, somando os duelos: cada atacante so luta com quem o bloqueia. memo guarda os
    duelos de uma conta para a outra (as mesmas criaturas, sem mudar poder nem palavra-chave no meio)."""
    out = Outcome()
    for attacker in attackers:
        group = assign.get(attacker.id) or ()
        key = (attacker.id, attacker.aim, tuple([unit.id for unit in group]))
        found = memo.get(key)
        if found is None:
            found = memo[key] = resolve([attacker], {attacker.id: list(group)} if group else {})
        for target, amount in found.struck.items():
            out.struck[target] = out.struck.get(target, 0) + amount
        out.aimed.update(found.aimed)
        out.player_damage += found.player_damage
        out.commander_damage.update(found.commander_damage)
        out.unblocked.update(found.unblocked)
        out.dead |= found.dead
        out.damage.update(found.damage)
        out.killed_by.update(found.killed_by)
        for seat, amount in found.lifelink.items():
            out.lifelink[seat] = out.lifelink.get(seat, 0) + amount
    return out


def greedy_blocks(attackers, blockers, life, cmd_taken=None, memo=None):
    """Bloqueio bem feito, um atacante por vez (o mais perigoso primeiro), com a conta completa.

    E o bloqueio do nivel Bom e o modelo de "como o defensor responde" de quem planeja ataque.
    memo: resultados de duelos ja calculados (quem planeja ataque repete os mesmos muitas vezes)."""
    memo = {} if memo is None else memo
    assign = {}
    free = [unit for unit in blockers if unit.can_block and not unit.tapped]
    weight = life_weight(life)
    order = sorted(attackers, key=lambda unit: -(unit.power * (1.5 if unit.has('trample') else 1) + unit.value * 0.2))

    def duel(attacker, group):
        key = (attacker.id, attacker.aim, tuple([unit.id for unit in group]))
        found = memo.get(key)
        if found is None:
            found = memo[key] = resolve([attacker], {attacker.id: group} if group else {})
        hurt = spoils(found, [attacker]) if attacker.aim else 0.0
        if not found.dead:
            return found.player_damage, False, 0, hurt
        return found.player_damage, attacker.id in found.dead, sum([unit.value for unit in group if unit.id in found.dead]), hurt

    for attacker in order:
        options = [unit for unit in free if can_block(unit, attacker)]
        if not options:
            continue
        alone, _, _, loss = duel(attacker, [])
        groups = [] if attacker.has('menace') else [[unit] for unit in options]
        if len(options) >= 2:
            short = sorted(options, key=lambda unit: -(unit.power + unit.toughness))[:5]
            groups.extend([list(pair) for pair in itertools.combinations(short, 2)])
        best, best_gain = None, 0.0
        for group in groups:
            damage, attacker_dies, lost, hurt = duel(attacker, group)
            if lost and not attacker_dies and (alone - damage) < 0.25 * life and lost >= loss - hurt:
                continue        # entregar criatura sem matar nada so quando o golpe pesa na vida
            gain = (alone - damage) * weight + loss - hurt - lost
            if attacker_dies:
                gain += attacker.value
            if attacker.is_commander:
                gain += 0.25 * (alone - damage)
            if gain > best_gain + 1e-9:
                best, best_gain = group, gain
        if best:
            assign[attacker.id] = best
            free = [unit for unit in free if all(unit.id != used.id for used in best)]
    return chump_if_lethal(attackers, assign, free, life, cmd_taken, memo)


def chump_if_lethal(attackers, assign, free, life, cmd_taken=None, memo=None):
    """Se o que passa mata, poe os bloqueadores mais baratos na frente dos maiores atacantes."""
    memo = {} if memo is None else memo
    outcome = clash(attackers, assign, memo)
    if not is_lethal(outcome, life, cmd_taken):
        return assign
    free = list(free)
    loose = sorted((unit for unit in attackers if unit.id not in assign),
                   key=lambda unit: -(outcome.unblocked.get(unit.id, 0) + (100 if unit.is_commander else 0)))
    for attacker in loose:
        options = sorted((unit for unit in free if can_block(unit, attacker)), key=lambda unit: unit.value)
        need = prints.limits_of(attacker)[0]
        if len(options) < need:
            continue
        chosen = options[:need]
        assign[attacker.id] = chosen
        free = [unit for unit in free if all(unit.id != used.id for used in chosen)]
        if not is_lethal(clash(attackers, assign, memo), life, cmd_taken):
            break
    return assign


def search_blocks(attackers, blockers, life, cmd_taken=None, limit=4000, memo=None):
    """Todos os bloqueios possiveis (cada bloqueador escolhe um atacante ou nenhum); devolve o melhor.

    Passou do limite de combinacoes, fica o bloqueio guloso (que tambem entra na comparacao)."""
    usable = [unit for unit in blockers if unit.can_block and not unit.tapped]
    memo = {} if memo is None else memo
    best = greedy_blocks(attackers, usable, life, cmd_taken, memo)
    best_score = block_score(attackers, best, life, cmd_taken, memo)[0]
    choices = []
    for unit in usable:
        options = [None] + [attacker for attacker in attackers if can_block(unit, attacker)]
        choices.append(options)
    total = 1
    for options in choices:
        total *= len(options)
        if total > limit:
            return best
    for combo in itertools.product(*choices):
        assign = {}
        for unit, attacker in zip(usable, combo):
            if attacker is not None:
                assign.setdefault(attacker.id, []).append(unit)
        if any(len(group) == 1 and attacker.has('menace') for attacker in attackers
               for group in [assign.get(attacker.id) or []]):
            continue
        score = block_score(attackers, assign, life, cmd_taken, memo)[0]
        if score > best_score + 1e-9:
            best, best_score = assign, score
    return best


# ---------------------------------------------------------------- jogadas
@dataclass
class Play:
    kind: str                 # 'cast' | 'equip'
    perm: object              # carta da mao / zona de comando, ou o equipamento no campo
    cost: int = 0             # mana que o plano de pagamento usa
    taps: tuple = ()          # fontes que o plano vira
    value: float = 0.0
    target: object = None     # criatura que recebe o equipamento
    mode: int = None          # modo escolhido de uma magica modal
    prep: tuple = ()          # mana que o bot ativa a mao antes de pagar (mana.Wallet.with_extras)
    x: int = 0                # X escolhido para o custo
    ability: object = None    # kind 'ability': a cards.BotAbility
    mark: str = ''            # kind 'ability': marca de "ja usei neste turno"
    way: dict = None          # custo alternativo escolhido no Auto-Pay ({'overload': 1})
    reached: object = None    # repeats.Reached: a carta vem do cemiterio ou do topo da biblioteca

    @property
    def key(self):
        return (self.kind, self.perm.id)


@dataclass
class Context:
    view: object
    plays: list
    capacity: int = 0                          # mana disponivel agora
    replan: object = None                      # fn(fontes ja usadas) -> jogadas ainda pagaveis
    notes: dict = field(default_factory=dict)


# ---------------------------------------------------------------- a mao inicial
def hand_colors(hand):
    """Cores que os terrenos da mao geram ('*' = algum gera qualquer cor)."""
    colors = set()
    for card in hand:
        if card.info.is_land:
            colors |= card.info.land_colors
            if card.info.land_any:
                colors.add('*')
    return colors


def color_ok(card, colors):
    """Da para pagar as cores desta carta com os terrenos da mao?"""
    if '*' in colors:
        return True
    for symbol in re.findall(r'\{([^}]+)\}', card.info.mana_cost or ''):
        wanted = set(symbol) & set('WUBRG')
        if wanted and not (wanted & colors) and 'P' not in symbol and '2' not in symbol:
            return False
    return True


def hand_score(hand):
    """Nota da mao inicial: terrenos, cores que os terrenos pagam e curva. Quanto maior, melhor."""
    lands = sum(1 for card in hand if card.info.is_land)
    size = len(hand)
    colors = hand_colors(hand)
    spells = [card for card in hand if not card.info.is_land and card.info.playable]
    paid = [card for card in spells if color_ok(card, colors)]
    early = [card for card in paid if card.info.cmc <= lands + 1]
    ramp = [card for card in paid if 'ramp' in card.info.roles and card.info.cmc <= 3]
    if lands == 0 or lands == size:
        return -5.0
    share = lands / float(size)
    score = 3.0 if 0.36 <= share <= 0.6 else (1.5 if 0.28 <= share <= 0.72 else -2.0)
    if spells:
        score += 2.0 * len(paid) / len(spells)
    score += 0.75 * min(2, len(early))
    score += 0.75 * min(1, len(ramp))
    if lands <= 2 and not early:
        score -= 1.0
    return score


class Brain:
    level = 'medio'
    hold_value = 0.0          # alvo de remocao precisa valer pelo menos isto
    wipe_margin = 0.5

    def __init__(self, rng=None):
        self.rng = rng or random.Random()

    # ------------------------------------------------------------ mulligan
    def wants_mulligan(self, hand, done, free=False):
        """hand: lista de Perm (a propria mao). done: mulligans ja feitos. free: este nao custa carta."""
        lands = sum(1 for card in hand if card.info.is_land)
        if done >= 2:
            return False
        return not (2 <= lands <= 5)

    def bottom(self, hand, count):
        """Cartas que vao para o fundo depois do mulligan."""
        return sorted(hand, key=lambda card: (not card.info.is_land, card.info.cmc), reverse=True)[:count]

    # ------------------------------------------------------------ terreno
    def choose_land(self, view, lands):
        return lands[0] if lands else None

    # ------------------------------------------------------------ valor das jogadas
    def ramp_value(self, view):
        return 3.0

    def escapes(self, view, perm, how):
        """Esta permanente de oponente escaparia da minha limpa-mesa? (Bom e Hard: ele mostrou uma protecao)"""
        return False

    def target_value(self, view, perm):
        return perm_value(perm)

    def removal_candidates(self, view, effect):
        how = effect.how if effect.kind in ('remove', 'wipe') else ''
        return [perm for perm in legal_targets(view, effect.target, view.me, how) if perm.seat != view.me]

    def face_value(self, view, amount, seat=None):
        """Valor de causar `amount` de dano num oponente (o melhor, se seat nao vier)."""
        best = NEG
        for other in view.opponents():
            if seat is not None and other.seat != seat:
                continue
            value = 1000.0 if amount >= other.life else amount * (0.25 + 0.35 * life_weight(other.life))
            best = max(best, value)
        return best

    def effect_value(self, view, effect, spell=True):
        me = view.me
        kind = effect.kind
        if kind == 'remove':
            options = self.removal_candidates(view, effect)
            if not options:
                if not spell and not effect.optional:
                    own = self.own_removal_target(view, effect)
                    return -self.own_loss(effect, own) if own is not None else 0.0
                return NEG if spell else 0.0
            best = max(self.target_value(view, perm) for perm in options)
            if best < self.hold_value and spell:
                return HOLD
            value = best * (0.45 if effect.how == 'bounce' else 1.0) + 0.5
            for rider in effect.riders:
                if rider.kind == 'tokens':
                    value -= stats_value(int(rider.token['power'] or 0), int(rider.token['toughness'] or 0), ()) * 0.7
                elif rider.kind == 'fetch':
                    value -= 0.8
                elif rider.kind == 'gain':
                    value -= 0.2
            return value
        if kind == 'wipe':
            return self.wipe_value(view, effect.target, effect.how, None)
        if kind == 'damage':
            if effect.to in ('each_creature', 'each_opp_creature', 'each_creature_player'):
                value = self.wipe_value(view, None, 'damage', effect.amount, only_opp=effect.to == 'each_opp_creature')
                if effect.to == 'each_creature_player':
                    value += self.face_value(view, effect.amount) * 0.5 - effect.amount * life_weight(view.my.life) * 0.5
                    if effect.amount >= view.my.life:
                        return NEG
                return value
            if effect.to == 'each_opp':
                return sum(self.face_value(view, effect.amount, other.seat) for other in view.opponents())
            if effect.to == 'each_player':
                if effect.amount >= view.my.life:
                    return NEG
                return sum(self.face_value(view, effect.amount, other.seat) for other in view.opponents()) \
                    - effect.amount * life_weight(view.my.life)
            face = self.face_value(view, effect.amount) if effect.to in ('any', 'player') else NEG
            creature = NEG
            if effect.to in ('any', 'creature'):
                kills = self.burn_candidates(view, effect)
                if kills:
                    best = max(self.target_value(view, perm) for perm in kills)
                    creature = best + 0.5 if best >= self.hold_value else HOLD
            best = max(face, creature)
            if best == NEG and not spell:
                return 0.0
            return best + (effect.gain * 0.15 if effect.gain else 0)
        if kind == 'draw':
            value = 1.6 * effect.amount + (1.5 if len(view.hand) <= 2 else 0)
            if view.my.library_count <= effect.amount + 1:
                return NEG       # compraria da biblioteca vazia
            for rider in effect.riders:
                if rider.kind == 'lose':
                    value -= rider.amount * life_weight(view.my.life) * 0.6
                    if rider.amount >= view.my.life:
                        return NEG
                elif rider.kind == 'discard':
                    value -= 0.9 * rider.amount
            return value
        if kind == 'gain':
            return effect.amount * (0.35 if view.my.life <= 10 else 0.12)
        if kind == 'lose':
            return NEG if effect.amount >= view.my.life else -effect.amount * life_weight(view.my.life) * 0.6
        if kind == 'drain':
            return sum(self.face_value(view, effect.amount, other.seat) for other in view.opponents()) + effect.gain * 0.15
        if kind == 'tokens':
            token = effect.token
            if token.get('power') in ('', None):
                return 0.6 * effect.amount
            return effect.amount * stats_value(int(token['power']), int(token['toughness']), token.get('keywords') or (), token=True)
        if kind == 'fetch':
            return self.ramp_value(view) * (effect.amount if effect.to == 'battlefield' else 0.5 * effect.amount if effect.to == 'hand' else 1.4)
        if kind == 'recur':
            options = sorted((creature_value_of_card(card) for card in view.graveyard if card.info.is_creature), reverse=True)
            if not options:
                return NEG if spell else 0.0
            return sum(options[:effect.amount]) * (1.0 if effect.to == 'battlefield' else 0.6)
        if kind == 'pump':
            mine = view.creatures(me)
            if not mine:
                return NEG if spell else 0.0
            ready = [perm for perm in mine if perm.can_attack]
            if view.active_seat != me or view.phase != 'main1' or not ready:
                return HOLD if spell else 0.0     # bonus ate o fim do turno so serve antes do combate
            if effect.on == 'team':
                if len(ready) < 2:
                    return HOLD
                reach = sum(perm.power + effect.power for perm in ready)
                for other in view.opponents():
                    walls = sum(1 for perm in view.creatures(other.seat) if perm.can_block)
                    if walls == 0 and reach >= other.life:
                        return 500.0                  # ninguem bloqueia e o ataque mata
                return 0.45 * effect.power * len(ready) + 0.3 * len(effect.keywords)
            return self.trick_value(view, effect, ready)
        if kind == 'counters':
            mine = view.creatures(me)
            if effect.on == 'self':
                return 1.2 * effect.amount
            if not mine:
                return NEG if spell else 0.0
            return 1.2 * effect.amount * (len(mine) if effect.on == 'each' else 1)
        from .effects import base_value     # bot-cartas: valor padrao dos tipos de efeito que o cerebro nao trata
        return base_value(self, view, effect, spell)

    # ------------------------------------------------------------ custo com X
    def choose_x(self, view, card, most):
        """O X de uma carta de custo {X}: o maior que a mana paga, sem pagar a mais do que o efeito usa."""
        most = min(int(most), 30)
        if most < 1:
            return 0
        info = card.info
        effects = list(info.effects) + list(info.etb) + [effect for mode in info.modes for effect in mode]
        from .cards import X_MARK
        cap = most
        for effect in effects:
            if effect.kind == 'damage' and effect.amount == X_MARK:
                if effect.to == 'creature':
                    # so criatura: o X que mata a melhor que da para matar
                    targets = [perm for perm in view.field if perm.is_creature and perm.seat != view.me
                               and perm.dies_to(most) and not perm.has('indestructible')]
                    if not targets:
                        return 0
                    cap = min(cap, max(targets, key=lambda perm: self.target_value(view, perm)).toughness)
                elif effect.to in ('each_creature', 'each_opp_creature'):
                    cap = min(cap, self.best_sweep(view, most, effect.to == 'each_opp_creature'))
            elif effect.kind == 'draw' and effect.amount == X_MARK:
                cap = min(cap, max(1, view.my.library_count - 3))
        return max(0, cap)

    def best_sweep(self, view, most, only_opp):
        """O dano em massa (ate `most`) com o melhor saldo entre o que morre deles e o que morre meu."""
        best, best_net = 0, 0.0
        for amount in range(1, most + 1):
            mine = theirs = 0.0
            for perm in view.field:
                if perm.is_creature and perm.dies_to(amount):
                    if perm.seat == view.me:
                        mine += 0.0 if only_opp else perm_value(perm)
                    else:
                        theirs += perm_value(perm)
            if theirs - mine > best_net:
                best, best_net = amount, theirs - mine
        return best

    # ------------------------------------------------------------ habilidades ativadas
    def ability_value(self, view, play):
        ability, perm = play.ability, play.perm
        from .effects import ability_cost_value      # bot-cartas: marcadores, exilio, sacrificar outra, descartar
        view.source_id = perm.id
        view.source_cost = int(sum(int(part) if part.isdigit() else 1 for part in re.findall(r'\{([^}]+)\}', ability.mana)))
        try:
            value = self.spell_value(view, list(ability.effects))
            extra = ability_cost_value(self, view, ability, perm)
        finally:
            view.source_id, view.source_cost = '', 0
        if extra is None:
            return NEG
        if value <= NEG / 2 or value == HOLD:
            return NEG
        if ability.kind == 'loyalty':
            return value + 0.5 * ability.loyalty + 1.0
        if ability.sac:
            value -= perm_value(perm)
        if ability.life:
            value -= ability.life * life_weight(view.my.life) * 0.6
        return value - extra - 0.3

    def pick_ability(self, view, plays):
        best, best_value = None, 0.0
        for play in plays:
            value = self.ability_value(view, play)
            if value > best_value:
                best, best_value = play, value
        return best

    # ------------------------------------------------------------ bonus e jogadas fora da vez
    def trick_value(self, view, effect, ready):
        """Medio: usa o truque antes do combate, na criatura que vai atacar."""
        return 0.5 + 0.4 * effect.power + 0.3 * len(effect.keywords)

    def pump_target(self, view, effect):
        mine = view.creatures(view.me)
        ready = [perm for perm in mine if perm.can_attack]
        return max(ready or mine, key=creature_value) if mine else None

    def defers(self, view, card):
        """Esta instantanea fica para fora da vez (resposta a ataque, fim do turno do oponente)? O Noob nunca espera."""
        return False

    # ------------------------------------------------------------ gatilhos das proprias permanentes
    def wants_may(self, view, effects):
        """Gatilho com "you may": aplica? Sim quando a soma dos efeitos vale alguma coisa agora
        (comprar com a biblioteca no fim, remocao so com alvo proprio e vida que mataria ficam de fora)."""
        total = 0.0
        for effect in effects:
            value = self.effect_value(view, effect, spell=False)
            if value <= NEG / 2:
                return False
            total += 0.0 if value == HOLD else value
        return total > 0

    # ------------------------------------------------------------ anulacao (instant.respond_to_cast)
    def cast_value(self, view, info, caster, commander=False):
        """Quanto pesa, para quem olha, a magica que `caster` esta conjurando (na moeda de perm_value)."""
        if info.is_creature:
            value = stats_value(info.power + info.etb_counters, info.toughness + info.etb_counters, info.keywords,
                                info.cmc, bool(info.unread), commander)
            if info.is_mana_source:
                value += 1.5
        elif info.is_permanent:
            value = 1.5 + 1.1 * info.cmc + (2.5 if commander else 0.0)
            if info.unread:
                value += min(2.0, 0.3 * info.cmc)
            if info.is_mana_source:
                value += info.mana_amount
        else:
            value = 1.0 + 1.0 * info.cmc
            rivals = max(1, len([seat for seat in view.seats.values() if seat.alive and seat.seat != caster]))
            mine = [perm for perm in view.of(view.me) if not perm.is_land]
            if 'wipe' in info.roles:
                lost = sum(creature_value(perm) for perm in mine if perm.is_creature)
                theirs = sum(creature_value(perm) for perm in view.creatures(caster))
                value = max(value, lost - 0.5 * theirs)
            elif info.roles & {'removal', 'burn'} and mine:
                value = max(value, 0.8 * max(perm_value(perm) for perm in mine) / rivals)
        return value + 0.6 * len(info.etb)

    def wants_counter(self, view, info, caster, commander, options):
        """Anula esta magica? Devolve a opcao escolhida (instant.Option) ou None. Noob e Medio nao anulam."""
        return None

    def holds_counter(self, view, counter, cost, capacity):
        """Na propria vez: deixa de pe a mana da anulacao que tem na mao?"""
        return False

    @staticmethod
    def keeps_counter(card):
        """Carta da mao que e uma anulacao que o bot sabe usar (nao e 'jogavel' na vez dele, mas nao e peso morto)."""
        if 'counter' not in card.info.roles:
            return False
        from .instant import holds_counter
        return holds_counter(card)

    def burn_candidates(self, view, effect):
        flt = effect.target
        if flt is None:
            from .cards import Filter
            flt = Filter(types=('creature',))
        return [perm for perm in legal_targets(view, flt, view.me) if perm.seat != view.me and perm.is_creature
                and perm.dies_to(effect.amount) and not perm.has('indestructible')]

    def wipe_value(self, view, flt, how, damage, only_opp=False):
        mine, theirs = 0.0, 0.0
        for perm in view.field:
            if damage is not None:
                hit = perm.is_creature and perm.dies_to(damage) and not perm.has('indestructible')
            else:
                hit = perm in legal_targets_all(view, flt, how)
            if not hit or (perm.seat != view.me and self.escapes(view, perm, 'damage' if damage is not None else how)):
                continue
            if perm.seat == view.me:
                if not only_opp:
                    mine += perm_value(perm)
            else:
                theirs += perm_value(perm)
        net = theirs - mine - 1.5
        return net if net >= self.wipe_margin else (HOLD if theirs > 0 else NEG)

    def spell_value(self, view, effects):
        total = 0.0
        for effect in effects:
            value = self.effect_value(view, effect, spell=True)
            if value <= NEG / 2:
                return NEG
            if value == HOLD:
                return HOLD
            total += value
        return total

    def play_value(self, ctx, play):
        view = ctx.view
        info = play.perm.info
        if play.kind == 'equip':
            return self.equip_value(view, play)
        if not info.is_permanent:
            if info.modes:
                best = NEG
                for index, effects in enumerate(info.modes):
                    value = self.spell_value(view, effects)
                    if value > best:
                        best, play.mode = value, index
                return best
            value = self.spell_value(view, info.effects)
            if value > 0:
                from . import repeats
                value *= 1 + len(repeats.fan(view, view.me, info.effects)[1])      # Zada: uma copia por criatura
            return value
        if info.is_creature:
            keywords = info.keywords
            value = stats_value(info.power + info.etb_counters, info.toughness + info.etb_counters, keywords, info.cmc,
                                bool(info.unread), play.perm.is_commander)
            if info.is_mana_source:
                value += self.ramp_value(view) * 0.8
        elif info.is_mana_source:
            value = self.ramp_value(view) + info.mana_amount
        elif 'planeswalker' in info.types:
            usable = sum(1 for ability in info.abilities if ability.kind == 'loyalty')
            value = 1.0 + 0.5 * info.cmc + 0.25 * info.loyalty + 1.2 * usable
        elif info.enchants:        # bot-cartas: aura de terreno que da mana
            value = self.ramp_value(view) + 1.0 if view.lands(view.me) else NEG
        elif info.aura:
            mine = view.creatures(view.me)
            if info.attach_goad:
                target = self.goad_target(view)
                return self.goad_value(view, target, info.attach_power) if target is not None else NEG
            if info.attach_lock or info.attach_steal:
                from .cards import Filter
                options = [perm for perm in legal_targets(view, Filter(types=('creature',)), view.me) if perm.seat != view.me]
                if not options:
                    return NEG
                best = max(self.target_value(view, perm) for perm in options)
                return HOLD if best < self.hold_value else best * 0.8
            if not mine or info.attach_power + info.attach_toughness < 0:
                return NEG
            value = 0.4 + max(self.attach_bonus(info), 1.0 if info.attach_lean else 0.0)
            if info.attach_each:
                from .view import count_of
                value += 0.45 * (info.attach_each[0] + info.attach_each[1]) * count_of(view.field, view.me, info.attach_each[2])
            if info.attach_return:
                value += 0.5 * max(creature_value(perm) for perm in mine)
        elif info.equip_cost:
            value = 0.8 + (0.5 * self.attach_bonus(info) if view.creatures(view.me) else 0.0)
        else:
            value = 0.8 + 0.6 * info.cmc
        for effect in info.etb:
            worth = self.effect_value(view, effect, spell=False)
            forced = self.forced_worth(view, effect, play.perm)
            value += max(0.0, worth) if forced is None else forced
        return value

    def forced_worth(self, view, effect, card):
        """Efeito obrigatorio de entrada que sobra para o meu lado (Man-o'-War com a mesa dele vazia): quanto custa,
        contando a propria carta que entra. None: nao e o caso, vale a nota de sempre."""
        if effect.optional or effect.need:
            return None
        info = card.info
        newcomer = replace(card, seat=view.me, zone='battlefield', power=info.power + info.etb_counters,
                           toughness=info.toughness + info.etb_counters, keywords=frozenset(info.keywords))
        if effect.kind == 'edict' and effect.who == 'each_player':
            total = 0.0
            for seat in view.seats.values():
                if seat.alive:
                    pool = [perm for perm in view.of(seat.seat) if filter_match(effect.target, perm, None)]
                    if seat.seat == view.me and filter_match(effect.target, newcomer, None):
                        pool.append(newcomer)
                    lost = sum(sorted(perm_value(perm) for perm in pool)[:effect.amount])
                    total += -lost if seat.seat == view.me else lost
            return total - 0.1
        if effect.kind == 'remove' and effect.target is not None and effect.on != 'group':
            if self.removal_candidates(view, effect):
                return None
        elif not (effect.kind == 'damage' and effect.to == 'creature') or self.creature_foes(view, effect):
            return None
        own = self.own_targets(view, effect)
        if filter_match(effect.target, newcomer, view.me) and not (effect.target is not None and effect.target.others) \
                and not newcomer.has('shroud'):
            own.append(newcomer)
        if not own:
            return None
        def loss(perm):
            cost = self.own_loss(effect, perm)
            # A propria carta indo embora: tudo o que ela valia, mais a mana do turno
            return max(cost, perm_value(perm)) + 0.5 if perm is newcomer and cost > 0 else cost
        return -min(loss(perm) for perm in own)

    def creature_foes(self, view, effect):
        """Criaturas dos outros que o dano pode mirar, morrendo ou nao."""
        return [perm for perm in legal_targets(view, effect.target or Filter(types=('creature',)), view.me)
                if perm.seat != view.me and perm.is_creature]

    def own_targets(self, view, effect):
        """As minhas permanentes que um efeito obrigatorio pode mirar (a indestrutivel tambem: nada acontece com ela)."""
        flt = effect.target or Filter(types=('creature',))
        return [perm for perm in legal_targets(view, flt, view.me) if perm.seat == view.me
                and not (flt.others and perm.id == (view.own_id or view.source_id))]

    @staticmethod
    def own_loss(effect, perm):
        """Quanto perco se um efeito obrigatorio cair nesta permanente minha."""
        if effect.kind == 'damage':
            if not perm.dies_to(effect.amount) or (perm.has('indestructible') and effect.how != 'shrink'):
                return 0.0
        elif effect.how == 'destroy' and perm.has('indestructible'):
            return 0.0
        elif effect.how == 'bounce' and not perm.is_token:
            return 0.3 + 0.8 * (perm.info.cmc or 0) + sum(0.3 * extra.info.cmc for extra in perm.attachments)     # jogar de novo
        return perm_value(perm)

    @staticmethod
    def attach_bonus(info):
        from engine.bonus import counted_boost   # BONUS: All That Glitters, Blackblade, Cranial Plating...
        counted = 2.0 if (info.equip_cost or not info.attach_each) and counted_boost(info.name, info.type_line, info.text) else 0.0
        from .cards import gifts
        return max(0.0, counted + gifts(info) + info.attach_power * 1.0 + info.attach_toughness * 0.6 + 0.9 * len(info.attach_keywords))

    def equip_target(self, view, equipment):
        info = equipment.info
        options = [perm for perm in view.creatures(view.me)
                   if perm.toughness + info.attach_toughness > 0 and not any(e.id == equipment.id for e in perm.attachments)]
        if not options:
            return None
        return max(options, key=lambda perm: (creature_value(perm), not perm.fresh))

    def equip_value(self, view, play):
        equipment = play.perm
        bonus = self.attach_bonus(equipment.info)
        if bonus <= 0:
            return NEG
        target = self.equip_target(view, equipment)
        if target is None:
            return NEG
        play.target = target
        if equipment.attached_to:
            # Ja esta em alguem: so muda para quem ataca agora e vale mais do que quem segura
            holder = view.perm(equipment.attached_to)
            if holder is not None and holder.seat == view.me and (not target.can_attack or holder.can_attack
                                                                  and creature_value(target) < creature_value(holder) - 0.6 * bonus + 1.5):
                return NEG
            return 0.4 * bonus
        return 0.6 * bonus

    def pick_play(self, ctx):
        """Medio: a mais cara que da para pagar (o comandante na frente), desde que sirva para algo."""
        good = []
        for play in ctx.plays:
            play.value = self.play_value(ctx, play)
            if play.value > 0:
                good.append(play)
        if not good:
            return None
        return max(good, key=lambda play: (play.perm.is_commander and play.kind == 'cast', play.cost, play.value))

    # ------------------------------------------------------------ alvos
    def removal_target(self, view, effect):
        options = self.removal_candidates(view, effect)
        if not options:
            return None
        return max(options, key=lambda perm: self.target_value(view, perm))

    def own_removal_target(self, view, effect):
        """Efeito obrigatorio sem alvo de oponente: o proprio alvo que menos doi."""
        own = self.own_targets(view, effect)
        return min(own, key=lambda perm: self.own_loss(effect, perm)) if own else None

    def burn_target(self, view, effect):
        """('player', assento) ou ('creature', Perm) ou None."""
        face_seat = self.player_target(view, effect.amount) if effect.to in ('any', 'player') else None
        face = self.face_value(view, effect.amount, face_seat) if face_seat is not None else NEG
        best_creature, creature = None, NEG
        if effect.to in ('any', 'creature'):
            kills = self.burn_candidates(view, effect)
            if kills:
                best_creature = max(kills, key=lambda perm: self.target_value(view, perm))
                creature = self.target_value(view, best_creature) + 0.5
        if best_creature is not None and creature >= face:
            return ('creature', best_creature)
        if face_seat is not None:
            return ('player', face_seat)
        return None

    def player_target(self, view, amount=0):
        """Que oponente recebe dano direto: quem morre com ele, senao o de menos vida."""
        others = view.opponents()
        if not others:
            return None
        dying = [other for other in others if amount and amount >= other.life]
        if dying:
            return max(dying, key=lambda other: seat_threat(view, other.seat, view.me)).seat
        return min(others, key=lambda other: other.life).seat

    def buff_target(self, view):
        mine = view.creatures(view.me)
        return max(mine, key=creature_value) if mine else None

    def lock_target(self, view):
        from .cards import Filter
        options = [perm for perm in legal_targets(view, Filter(types=('creature',)), view.me) if perm.seat != view.me]
        return max(options, key=lambda perm: self.target_value(view, perm)) if options else None

    def goad_target(self, view, options=None):
        """Que criatura incitar: a que mais bate, de quem tem outro jogador para atacar. Em mesa de dois ela viria em mim."""
        if len(view.opponents()) < 2:
            return None
        if options is None:
            options = legal_targets(view, Filter(types=('creature',)), view.me)
        rules = [(perm, limits.war(view, perm.seat)) for perm in options
                 if perm.seat != view.me and perm.power > 0 and not perm.locked and not perm.has('defender')]
        free = [perm for perm, war in rules if view.me not in war.goaders(perm)]
        return max(free, key=lambda perm: (perm.power, creature_value(perm))) if free else None

    def goad_value(self, view, perm, extra=0):
        """Uma criatura a menos contra mim e mais dano nos outros."""
        return 0.6 + 0.4 * (perm.power + extra)

    def recur_choice(self, view, amount):
        options = sorted((card for card in view.graveyard if card.info.is_creature), key=creature_value_of_card, reverse=True)
        return options[:amount]

    # ------------------------------------------------------------ combate
    aims = {}            # {atacante: planeswalker ou batalha} do ultimo choose_attacks; quem nao esta aqui ataca o jogador

    def units(self, perms):
        return [perm.unit(creature_value(perm)) for perm in perms]

    def prey(self, view, seat):
        """O que ha para atacar alem do jogador `seat`: os planeswalkers dele e a batalha minha que ele protege."""
        found = [(perm.id, *prize_of(perm)) for perm in view.of(seat) if prize_of(perm) and 'planeswalker' in perm.types]
        guards = ((view.state.get('seats') or {}).get(str(view.me)) or {}).get('guards') or {}
        found += [(perm.id, *prize_of(perm)) for perm in view.of(view.me)
                  if 'battle' in perm.types and prize_of(perm) and guards.get(perm.id, seat) == seat]
        return sorted(found, key=lambda goal: -goal[2])[:2]

    def simple_aims(self, view, choice):
        """Medio: se o golpe nao mata o jogador, os menores atacantes que bastam vao no planeswalker mais valioso."""
        self.aims = {}
        if not choice:
            return choice
        seat, chosen = choice
        goals = self.prey(view, seat)
        if goals and sum(perm.power for perm in chosen) < view.seats[seat].life:
            going, need = [], goals[0][1]
            for perm in sorted(chosen, key=lambda perm: perm.power):
                if need <= 0:
                    break
                going.append(perm.id)
                need -= perm.power
            self.aims = {ident: goals[0][0] for ident in going}
        return choice

    def choose_attacks(self, view):
        """Devolve (assento atacado, [Perm atacantes]) ou None."""
        attackers = [perm for perm in view.creatures(view.me) if perm.can_attack]
        rules = limits.war(view)
        others = rules.prey(attackers, view.opponents())
        if not attackers or not others:
            return None
        best = None
        for other in others:
            blockers = [plain(unit) for unit in self.units(perm for perm in view.creatures(other.seat) if perm.can_block)]
            chosen = []
            for perm in attackers:
                unit = plain(perm.unit(creature_value(perm)))
                bad = False
                for blocker in blockers:
                    if not can_block(blocker, unit) or unit.has('menace'):
                        continue
                    outcome = resolve([unit], {unit.id: [blocker]})
                    if unit.id in outcome.dead and (blocker.id not in outcome.dead or blocker.value < unit.value):
                        bad = True
                        break
                if not bad:
                    chosen.append(perm)
            chosen = rules.trim(other.seat, chosen, creature_value)
            if chosen and (best is None or len(chosen) > len(best[1])
                           or (len(chosen) == len(best[1]) and other.life < view.seats[best[0]].life)):
                best = (other.seat, chosen)
        return self.simple_aims(view, rules.settle(best, attackers, others, creature_value))

    def choose_blocks(self, attackers, blockers, life, cmd_taken=None):
        """Medio: mata de graca quando da (pela conta simples dele) e bloqueia o resto so para nao morrer."""
        assign = {}
        free = [unit for unit in blockers if unit.can_block and not unit.tapped]
        for attacker in sorted(attackers, key=lambda unit: -unit.power):
            if attacker.has('menace'):
                continue
            for blocker in sorted(free, key=lambda unit: unit.value):
                if not can_block(blocker, attacker):
                    continue
                outcome = resolve([plain(attacker)], {attacker.id: [plain(blocker)]})
                if attacker.id in outcome.dead and blocker.id not in outcome.dead:
                    assign[attacker.id] = [blocker]
                    free = [unit for unit in free if unit.id != blocker.id]
                    break
        return chump_if_lethal(attackers, assign, free, life, cmd_taken)

    # ------------------------------------------------------------ fim do turno
    def discards(self, view, count):
        hand = sorted(view.hand, key=lambda card: (card.info.playable, not card.info.is_land or len(view.lands(view.me)) < 6,
                                                    -card.info.cmc))
        return hand[:count]


SIMPLE_KEYWORDS = frozenset(['flying', 'reach', 'menace', 'unblockable', 'cant_block', 'defender'])


def plain(unit):
    """A criatura como o Medio a enxerga: poder, resistencia e quem pode bloquear quem. Ele nao poe na
    conta toque mortifero, iniciativa, golpe duplo, atropelar nem indestrutivel (isso e do Bom para cima)."""
    if unit.keywords <= SIMPLE_KEYWORDS:
        return unit
    return replace(unit, keywords=unit.keywords & SIMPLE_KEYWORDS)


def creature_value_of_card(card):
    info = card.info
    return stats_value(info.power, info.toughness, info.keywords, info.cmc, bool(info.unread))


def legal_targets_all(view, flt, how):
    """Quem um efeito de 'todos' pega (nao mira: resistencia a magia nao salva)."""
    found = []
    for perm in view.field:
        types = perm.types   # BONUS
        if flt is None:
            if not perm.is_token:
                continue
        else:
            if flt.types and not (set(flt.types) & types):
                continue
            if any(word in types for word in flt.exclude):
                continue
            if 'token' in flt.exclude and perm.is_token:
                continue
            if flt.controller in ('opp', 'them') and perm.seat == view.me or not theirs(view, flt, perm):
                continue
            if not filter_match(flt, perm, view.me):     # bot-cartas: "todos ... com poder 4 ou mais", ver view.filter_match
                continue
        if how == 'destroy' and perm.has('indestructible'):
            continue
        found.append(perm)
    return found


# ---------------------------------------------------------------- Noob
class Noob(Brain):
    level = 'noob'

    def wants_mulligan(self, hand, done, free=False):
        lands = sum(1 for card in hand if card.info.is_land)
        return done == 0 and lands == 0 and self.rng.random() < 0.5

    def bottom(self, hand, count):
        return self.rng.sample(list(hand), min(count, len(hand)))

    def choose_land(self, view, lands):
        return self.rng.choice(lands) if lands else None

    def choose_x(self, view, card, most):
        most = min(int(most), 30)
        return self.rng.randint(1, most) if most >= 1 else 0

    def trick_value(self, view, effect, ready):
        return 1.0

    def pump_target(self, view, effect):
        mine = view.creatures(view.me)
        return self.rng.choice(mine) if mine else None

    def wants_may(self, view, effects):
        # Nao faz conta: aceita quase sempre, a nao ser que o efeito nao tenha como acontecer
        if any(Brain.effect_value(self, view, effect, spell=False) <= NEG / 2 for effect in effects):
            return False
        return self.rng.random() < 0.8

    def pick_ability(self, view, plays):
        # Usa habilidade sem fazer conta, mas nem sempre lembra que tem
        plays = [play for play in plays if not (play.ability.sac or play.ability.exile or play.ability.costs or play.ability.remove)
                 and self.ability_value(view, play) > NEG / 2]      # bot-cartas: nada de custo que doi nem de efeito impossivel
        if not plays or self.rng.random() < 0.5:
            return None
        return self.rng.choice(plays)

    @staticmethod
    def blank_turn(view):
        """O turno ainda esta em branco (nem terreno, nem magica, nem ataque)? O Noob erra, mas nao fica parado."""
        return not view.seat_state().get('did')

    def pick_play(self, ctx):
        # Quase ao acaso entre o que da para pagar; as vezes para antes de gastar tudo
        plays = [play for play in ctx.plays if self.play_value(ctx, play) > NEG / 2]
        if not plays:
            return None
        last_chance = ctx.view.phase == 'main2' and self.blank_turn(ctx.view)
        if not last_chance and self.rng.random() < 0.25:
            return None
        return self.rng.choice(plays)

    def play_value(self, ctx, play):
        value = super().play_value(ctx, play)
        return 1.0 if value > NEG / 2 else NEG      # nao compara nada: so sabe se da para jogar

    def spell_value(self, view, effects):
        for effect in effects:
            if self.effect_value(view, effect, spell=True) <= NEG / 2:
                return NEG
        return 1.0

    def wipe_value(self, view, flt, how, damage, only_opp=False):
        return 1.0 if any(perm.is_creature for perm in view.field) else NEG

    def removal_target(self, view, effect):
        options = self.removal_candidates(view, effect)
        return self.rng.choice(options) if options else None

    def burn_target(self, view, effect):
        options = []
        if effect.to in ('any', 'player'):
            options.extend(('player', other.seat) for other in view.opponents())
        if effect.to in ('any', 'creature'):
            from .cards import Filter
            flt = effect.target or Filter(types=('creature',))
            options.extend(('creature', perm) for perm in legal_targets(view, flt, view.me) if perm.seat != view.me)
        return self.rng.choice(options) if options else None

    def player_target(self, view, amount=0):
        others = view.opponents()
        return self.rng.choice(others).seat if others else None

    def buff_target(self, view):
        mine = view.creatures(view.me)
        return self.rng.choice(mine) if mine else None

    def equip_target(self, view, equipment):
        mine = [perm for perm in view.creatures(view.me) if not any(e.id == equipment.id for e in perm.attachments)]
        return self.rng.choice(mine) if mine else None

    def lock_target(self, view):
        from .cards import Filter
        options = [perm for perm in legal_targets(view, Filter(types=('creature',)), view.me) if perm.seat != view.me]
        return self.rng.choice(options) if options else None

    def choose_attacks(self, view):
        attackers = [perm for perm in view.creatures(view.me) if perm.can_attack]
        rules = limits.war(view)
        others = rules.prey(attackers, view.opponents())
        if not attackers or not others:
            return None
        # Esquece de atacar, a nao ser que o turno ainda esteja em branco (ai pelo menos uma criatura vai)
        blank = self.blank_turn(view)
        if not blank and self.rng.random() < 0.35:
            return rules.settle(None, attackers, others, creature_value)
        chosen = [perm for perm in attackers if self.rng.random() < 0.6]
        if not chosen:
            if not blank:
                return rules.settle(None, attackers, others, creature_value)
            chosen = [self.rng.choice(attackers)]
        seat = self.rng.choice(others).seat
        return rules.settle((seat, rules.trim(seat, chosen, creature_value)), attackers, others, creature_value)

    def choose_blocks(self, attackers, blockers, life, cmd_taken=None):
        assign = {}
        free = [unit for unit in blockers if unit.can_block and not unit.tapped]
        for attacker in attackers:
            options = [unit for unit in free if can_block(unit, attacker)]
            if not options or attacker.has('menace') or self.rng.random() < 0.6:
                continue
            blocker = self.rng.choice(options)
            assign[attacker.id] = [blocker]
            free = [unit for unit in free if unit.id != blocker.id]
        return assign

    def discards(self, view, count):
        return self.rng.sample(list(view.hand), min(count, len(view.hand)))


# ---------------------------------------------------------------- Medio
# O que tanto faz conjurar agora ou no fim do turno do oponente: melhor depois, com a mesa ja vista
CALM = frozenset(['draw', 'gain', 'tokens', 'scry', 'surveil', 'investigate', 'counted', 'dig', 'topdeck', 'shuffle_self'])
LATE = CALM | frozenset(['remove', 'damage', 'pump', 'counters', 'fetch', 'fog', 'protect', 'untap', 'exile_grave', 'mark'])       # instant.deploy


def no_hurry(self, view, info):
    """Compra, fichas, vida e magica modal: esperam, se esperar nao custa nada."""
    if len(view.hand) >= 7:
        return False
    for effects in info.modes or [info.effects]:
        for effect in effects:
            if effect.kind not in LATE:
                return False                     # nesta ele nao mexe no meio do turno de outro: que saia agora
            if effect.kind == 'tokens' and view.my.life <= 20:
                return False                     # as fichas bloqueiam ja nesta volta
            if effect.kind in ('draw', 'dig', 'topdeck') and not any(other.info.is_land for other in view.hand) and len(view.lands(view.me)) < 5:
                return False                     # pode achar o terreno desta vez
            if effect.kind == 'remove':
                options = self.removal_candidates(view, effect)
            elif effect.kind == 'damage':
                options = self.burn_candidates(view, effect) if effect.to in ('creature', 'any') else []
                if effect.to in ('any', 'player') and self.face_value(view, effect.amount) >= 1000.0:
                    return False
            else:
                continue
            if any(self.target_value(view, perm) >= self.urgent for perm in options):
                return False
    return True


def waits_for_later(self, view, card):
    """Instantanea que nao e urgente, e criatura com lampejo, ficam na mao com a mana guardada: saem em resposta a um
    ataque ou no fim do turno de quem joga antes. Urgente (sai ja, na vez dele): alvo que vale muito, criatura que
    sozinha o mata, ou bloqueador no caminho do ataque dele."""
    info = card.info
    if card.zone == 'hand' and info.is_creature and 'flash' in info.keywords:
        return 'haste' not in info.keywords and not info.is_mana_source      # aparece no fim do turno do oponente, ou para bloquear
    if info.is_permanent or 'instant' not in info.types or not (info.effects or info.modes):
        return False
    if info.modes or all(effect.kind in CALM for effect in info.effects):
        return no_hurry(self, view, info)
    from . import repeats
    if repeats.fan(view, view.me, info.effects)[1]:
        return False
    first = info.effects[0]
    if first.kind == 'pump':
        return first.on == 'target'
    if first.kind == 'protect':
        return True
    if any(effect.kind not in LATE for effect in info.effects):
        return False
    if first.kind == 'remove':
        options = self.removal_candidates(view, first)
    elif first.kind == 'damage' and first.to in ('creature', 'any'):
        options = self.burn_candidates(view, first)
        if first.to == 'any' and self.face_value(view, first.amount) >= 1000.0:
            return False                         # o dano mata um oponente agora
    else:
        return False
    if not options:
        return True
    if first.kind == 'remove' and first.amount > 1 and len(options) > 1:
        return False                             # leva mais de um alvo de uma vez: ja vale a carta
    best = max(options, key=lambda perm: self.target_value(view, perm))
    if self.target_value(view, best) >= self.urgent:
        return False
    if best.is_creature and best.power >= view.my.life:
        return False
    if view.phase == 'main1' and best.is_creature and not best.tapped \
            and any(perm.can_attack for perm in view.creatures(view.me)):
        return False
    return True


class Medio(Brain):
    level = 'medio'
    urgent = 8.0              # alvo que vale isto ele tira ja, na vez dele
    late_value = 3.5          # e isto no fim do turno do oponente

    def defers(self, view, card):
        return waits_for_later(self, view, card)


# ---------------------------------------------------------------- Bom
class Bom(Brain):
    level = 'bom'
    hold_value = 3.8
    urgent = 6.8
    wipe_margin = 3.0
    reads = True              # usa a memoria do que e publico (memory.py) e a mana aberta dos outros
    suspects = 0.5            # peso da suspeita (mana aberta sem carta conhecida); o certo sempre pesa inteiro
    hold_rate = 1.0           # quanto da jogada que atrasa a anulacao guardada precisa compensar

    BONUS_CARD = 2.0          # o ataque precisa melhorar isto para valer a carta de bonus

    # ---- o que muda no ataque deste turno
    def outlook(self, view, change=None, spent=(), extra=()):
        """A nota do melhor ataque que da para fazer agora. change(perm): a criatura como ficaria (uma copia).
        spent: ids que o pagamento vira. extra: criatura que entraria podendo atacar."""
        view = copy.copy(view)
        view.__dict__.pop('_wary', None)            # os duelos guardados sao das criaturas como estao
        mine = [change(perm) if change else perm for perm in list(view.creatures(view.me)) + list(extra)]
        ready = [perm for perm in mine if perm.can_attack and perm.id not in spent]
        if not ready:
            return 0.0
        return max((self.plan_against(view, other, ready)[1] for other in view.opponents()), default=0.0)

    def base_outlook(self, view):
        if '_outlook' not in view.__dict__:
            view.__dict__['_outlook'] = self.outlook(view)
        return view.__dict__['_outlook']

    @staticmethod
    def bumped(perm, power=0, toughness=0, keywords=()):
        made = copy.copy(perm)
        made.power, made.toughness = perm.power + power, perm.toughness + toughness
        made.keywords = frozenset(perm.keywords) | frozenset(keywords)
        return made

    def bonus_value(self, view, effect, spell, ids=None):
        """Bonus ate o fim do turno: vale o que o ataque melhora, com as criaturas que o pagamento deixa de pe."""
        idle = HOLD if spell else 0.0
        if view.active_seat != view.me or view.phase != 'main1':
            return idle
        spent, extra = view.__dict__.get('_spending') or ((), ())
        gain = self.outlook(view, lambda perm: self.bumped(perm, effect.power, effect.toughness, effect.keywords)
                            if ids is None or perm.id in ids else perm, spent, extra) - self.base_outlook(view)
        bar = self.BONUS_CARD if spell and not view.source_id else 0.0     # a habilidade ja desconta 0,3 em ability_value
        return gain - bar if gain > bar else idle

    # ---- o que os outros mostraram
    def escapes(self, view, perm, how):
        return self.reads and memory.shielded(view, perm.seat, every=True, how=how)

    def shown_value(self, view, perm, value):
        """Peca de um par que acaba com a partida, com a outra a mostra: sai antes. Alvo de quem mostrou uma
        protecao e tem mana para ela: a remocao iria a toa."""
        if not self.reads or perm.seat == view.me:
            return value
        if memory.combo_piece(view, perm.name, perm.seat, perm.id):
            value += COMBO_BONUS
        if memory.shielded(view, perm.seat):
            value *= 0.3
        return value

    def cast_weight(self, view, info, caster, commander):
        value = self.cast_value(view, info, caster, commander)
        if self.reads and memory.combo_piece(view, info.name, caster):
            value += COMBO_BONUS
        return value

    def play_value(self, ctx, play):
        """Alguem mostrou uma limpa-mesa que paga no proximo turno, e a minha mesa ja esta na frente: a proxima
        criatura fica na mao."""
        info = play.perm.info
        # O que o pagamento vira nao ataca; quem entra com impeto ataca junto
        joins = (replace(play.perm, seat=ctx.view.me, tapped=False, fresh=False),) if (
            play.kind == 'cast' and info.is_creature and 'haste' in info.keywords and not info.enters_tapped) else ()
        ctx.view.__dict__['_spending'] = (frozenset(play.taps), joins)
        value = super().play_value(ctx, play)
        ctx.view.__dict__['_spending'] = None
        if value <= 0 or not self.reads or play.kind != 'cast' or not info.is_creature or play.perm.is_commander \
                or info.is_mana_source or 'haste' in info.keywords:
            return value
        view = ctx.view
        mine = view.creatures(view.me)
        if len(mine) < 2 or not memory.shown_wipe(view):
            return value
        worst = max((sum(creature_value(perm) for perm in view.creatures(other.seat)) for other in view.opponents()),
                    default=0.0)
        return HOLD if sum(creature_value(perm) for perm in mine) >= worst else value

    def bait(self, ctx, best, pool):
        """A melhor jogada pode ser anulada: se a mana paga as duas, sai antes outra que tambem merece a anulacao."""
        if not self.reads or best is None or best.kind != 'cast':
            return best

        def risk(play):
            card = play.perm
            sure, guess = memory.counter_risk(ctx.view, card.info, card.colors, card.zone, play.x or None)
            return 1.0 if sure else guess * self.suspects
        if risk(best) < BAIT_RISK:
            return best
        options = [play for play in pool if play.kind == 'cast' and play.perm.id != best.perm.id
                   and play.cost + best.cost <= ctx.capacity and 0.35 * best.value <= play.value < best.value
                   and risk(play) >= BAIT_RISK]
        return max(options, key=lambda play: play.value) if options else best

    def for_later(self, view, option, value):
        """A unica anulacao da mao espera a ameaca conhecida que pesa bem mais do que esta magica."""
        if option is None or not self.reads or option.counter.tax:
            return option
        if sum(1 for card in view.hand if 'counter' in card.info.roles and 'instant' in card.info.types) >= 2:
            return option
        for card, seat, commander, sure in memory.coming(view):
            if not self.stops(option.counter, card):
                continue
            weight = self.cast_weight(view, card.info, seat, commander)
            if weight >= value + (2.5 if sure >= 0.8 else 5.0):
                return None
        return option

    @staticmethod
    def stops(counter, card):
        from .instant import fits
        return not re.search(r"can't be countered", card.info.text or '', re.I) and fits(
            counter, card.info, card.colors, card.zone)

    def develop(self, view, capacity):
        """O valor do que da para jogar da mao com `capacity` de mana (mochila; as cores ficam por alto)."""
        best = [0.0] * (max(0, capacity) + 1)
        ctx = Context(view=view, plays=[], capacity=capacity)
        for card in view.hand + [card for card in view.command if card.is_commander]:
            info = card.info
            cost = info.cmc + (card.tax if card.zone == 'command' else 0)
            if info.is_land or not info.playable or cost > capacity:
                continue
            value = self.play_value(ctx, Play('cast', card, cost=cost)) if not info.x_count else 1.0
            if value <= 0:
                continue
            for room in range(capacity, cost - 1, -1):
                best[room] = max(best[room], best[room - cost] + value)
        return max(best)

    def expects(self, view, counter):
        """Quanto a anulacao guardada deve render ate o meu proximo turno: a melhor ameaca que se sabe que vem."""
        gain = 0.0
        for card, seat, commander, sure in memory.coming(view):
            if self.stops(counter, card):
                gain = max(gain, sure * (self.cast_weight(view, card.info, seat, commander) - COUNTER_CARD))
        return gain

    def holds_counter(self, view, counter, cost, capacity):
        """Na propria vez: desenvolver com toda a mana, ou deixar a da anulacao de pe para a ameaca que se espera?"""
        if not self.reads or (counter.tax and cost > 1):
            return False
        gain = self.expects(view, counter)
        if gain <= 0:
            return False
        waited = int(view.seat_state().get('waited') or 0)      # turnos seguidos guardando sem usar
        gain *= 0.5 ** max(0, waited - 1)
        return gain > self.hold_rate * (self.develop(view, capacity) - self.develop(view, max(0, capacity - cost)))

    def wary(self, view, units, blockers, other, score, guessing=True):
        """A nota do ataque contando com o truque ou a criatura de lampejo que o defensor mostrou (inteira) e com
        o que a mana aberta dele deixa suspeitar (em parte; guessing=False deixa a suspeita de fora)."""
        if not self.reads:
            return score
        cache = view.__dict__.setdefault('_wary', {})
        if other.seat not in cache:
            flash = [perm.unit(creature_value(perm)) for perm in memory.ambushers(view, other.seat)]
            for unit in flash:
                unit.can_block, unit.seat = True, other.seat
            cache[other.seat] = (memory.tricks(view, other.seat), flash, self.suspects * memory.trick_guess(view, other.seat), {})
        known, flash, guess, memos = cache[other.seat]
        guess = guess if guessing else 0.0
        if not known and not flash and guess < 0.05:
            return score

        def played(walls, key):       # os duelos se repetem de um ataque para o outro: guardados por truque e bloqueador
            memo = memos.setdefault(key, {})
            blocks = greedy_blocks(units, walls, other.life, other.commander_damage, memo)
            return self.attack_score(units, blocks, clash(units, blocks, memo), other) + 1.0     # ele gastou uma carta

        def with_trick(trick):
            power, toughness, keywords = trick
            found = score
            for unit in sorted(blockers, key=lambda unit: -(unit.power + unit.toughness))[:4]:
                bigger = replace(unit, power=unit.power + power, toughness=unit.toughness + toughness,
                                 keywords=frozenset(unit.keywords) | keywords)
                found = min(found, played([bigger if wall.id == unit.id else wall for wall in blockers], (trick, unit.id)))
            return found
        worst = score
        for trick in known:
            worst = min(worst, with_trick(trick))
        for unit in flash:
            worst = min(worst, played(list(blockers) + [unit], unit.id))
        if guess >= 0.05:
            worst = (1.0 - guess) * worst + guess * min(worst, with_trick((3, 3, frozenset())))
        return worst

    def trick_value(self, view, effect, ready):
        return HOLD                 # truque de combate fica para o combate (instant.combat_trick)

    def defers(self, view, card):
        return waits_for_later(self, view, card)

    def wants_mulligan(self, hand, done, free=False):
        # Conta terrenos, jogadas baratas e se os terrenos da mao pagam as cores dessas jogadas
        lands = sum(1 for card in hand if card.info.is_land)
        size = len(hand)
        colors = hand_colors(hand)
        spells = [card for card in hand if not card.info.is_land and card.info.playable]
        cheap = [card for card in spells if card.info.cmc <= 3 and color_ok(card, colors)]
        ramp = [card for card in cheap if 'ramp' in card.info.roles]
        if done >= 2:
            return lands == 0 or lands == size
        if lands < 2 or lands > 5:
            return True
        if lands == 2:
            if free and not ramp:             # de graca: dois terrenos so com o que se joga com dois terrenos
                return sum(1 for card in cheap if card.info.cmc <= 2) < 2
            return not (cheap and (ramp or len(cheap) >= 2))
        if lands == 5:
            return not spells
        return not (cheap or ramp)

    def bottom(self, hand, count):
        lands = [card for card in hand if card.info.is_land]

        def badness(card):
            info = card.info
            if info.is_land:
                return 3.0 if len(lands) > 4 else -5.0
            if not info.playable:
                return 1.0 if self.keeps_counter(card) else 6.0
            return info.cmc - (2.0 if 'ramp' in info.roles else 0)
        chosen = []
        pool = list(hand)
        for _ in range(min(count, len(pool))):
            worst = max(pool, key=badness)
            pool.remove(worst)
            if worst.info.is_land:
                lands.remove(worst)
            chosen.append(worst)
        return chosen

    def choose_land(self, view, lands):
        if not lands:
            return None
        have = set()
        for perm in view.lands(view.me):
            have.update(perm.info.subtypes)

        short = self.short_colors(view)

        def score(card):
            info = card.info
            if short:
                gives = sum(short.values()) if info.land_any else sum(short.get(color, 0) for color in info.land_colors)
                return (gives, -int(info.enters_tapped) if view.hand_has_play else int(info.enters_tapped),
                        len(set(info.subtypes) - have), -len(info.unread))
            new_types = len(set(info.subtypes) - have)
            # terreno que entra virado primeiro quando a mana do turno nao faria falta
            return (new_types, -int(info.enters_tapped) if view.hand_has_play else int(info.enters_tapped), -len(info.unread))
        return max(lands, key=score)

    @staticmethod
    def short_colors(view):
        """{cor: peso} do que as cartas da mao e o comandante pedem e os meus terrenos ainda nao geram."""
        have = {}
        for perm in view.lands(view.me):
            for color in ('WUBRG' if perm.info.land_any else perm.info.land_colors):
                have[color] = have.get(color, 0) + 1
        short = {}
        for card in view.hand + [card for card in view.command if card.is_commander]:
            if card.info.is_land or not card.info.playable:
                continue
            need = {}
            for symbol in re.findall(r'\{([^}]+)\}', (card.info.mana_cost or '').split(' // ')[0]):
                if symbol in 'WUBRG':
                    need[symbol] = need.get(symbol, 0) + 1
            for color, amount in need.items():
                if amount > have.get(color, 0):
                    short[color] = short.get(color, 0) + (2.0 if not have.get(color) else 1.0) / max(1, card.info.cmc)
        return short

    def ramp_value(self, view):
        lands = len(view.lands(view.me))
        if lands <= 3:
            return 5.5
        if lands <= 5:
            return 4.0
        if lands <= 7:
            return 2.5
        return 1.2

    def top_threat(self, view):
        others = view.opponents()
        if not others:
            return None
        return max(others, key=lambda other: seat_threat(view, other.seat, view.me)).seat

    def target_value(self, view, perm):
        value = perm_value(perm)
        if perm.seat == self.top_threat(view) and len(view.opponents()) > 1:
            value *= 1.15
        return self.shown_value(view, perm, value)

    def effect_value(self, view, effect, spell=True):
        if effect.kind == 'pump' and effect.on == 'team':
            return self.bonus_value(view, effect, spell)
        if effect.kind == 'boost' and view.source_id and not effect.count and 'unblockable' not in effect.keywords:
            from .effects import boost_targets
            targets = boost_targets(self, view, effect, view.source_id)
            if targets:
                return self.bonus_value(view, effect, spell, {perm.id for perm in targets})
        if effect.kind == 'remove' and spell:
            options = self.removal_candidates(view, effect)
            if options:
                best = max(options, key=lambda perm: self.target_value(view, perm))
                # Guarda a remocao, a nao ser que o alvo seja o que importa: vale muito, e comandante,
                # ou a mao ja esta cheia de respostas
                needed = self.hold_value - (1.2 if len(view.hand) >= 6 else 0)
                if best.is_commander or self.target_value(view, best) >= needed:
                    value = self.target_value(view, best) * (0.45 if effect.how == 'bounce' else 1.0) + 0.5
                    return value
                return HOLD
        if effect.kind == 'draw':
            value = super().effect_value(view, effect, spell)
            return value + (1.0 if value > 0 and view.turn_of_mine <= 6 else 0.0)
        return super().effect_value(view, effect, spell)

    # ---- anulacao
    counter_bar = 6.0          # a magica precisa pesar isto para valer a anulacao

    def wants_counter(self, view, info, caster, commander, options):
        """Bom: anula a primeira coisa que pesa o bastante, com a anulacao mais barata que serve."""
        value = self.cast_weight(view, info, caster, commander)
        option = min(options, key=lambda item: (not (item.counter.tax or item.counter.each), item.cost))
        bar = self.counter_bar - (2.0 if (option.counter.tax or option.counter.each) else 0.0)
        for kind, what in option.counter.gifts:
            if kind == 'tokens':
                bar += 0.6 * int(what.get('count') or 1)
            elif kind == 'draw':
                bar += 0.8 * what
        return self.for_later(view, option if value >= bar else None, value)

    def pick_play(self, ctx):
        """A jogada de maior valor agora; nada que valha zero ou menos (guardar)."""
        best = None
        for play in ctx.plays:
            play.value = self.play_value(ctx, play)
            if play.value > 0 and (best is None or play.value > best.value):
                best = play
        return self.bait(ctx, best, ctx.plays)

    # ---- combate
    TOLL = 0.35          # quanto pesa cada mana de taxa por atacante (Ghostly Prison)

    def off_weight(self, life):
        if life <= 10:
            return 1.0
        if life <= 20:
            return 0.6
        return 0.38

    def attack_score(self, attackers, blocks, outcome, target):
        if is_lethal(outcome, target.life, target.commander_damage):
            return 1000.0 + outcome.player_damage
        score = outcome.player_damage * self.off_weight(target.life) + spoils(outcome, attackers)
        score += sum(0.3 * amount for amount in outcome.commander_damage.values())
        score += sum(0.25 * amount for seat, amount in outcome.lifelink.items() if attackers and seat == attackers[0].seat)
        for unit in attackers:
            score += unit.spark + (unit.bite if unit.id in outcome.unblocked else 0.0)      # motors.sparks
            if unit.id in outcome.dead:
                score -= unit.value
        for group in blocks.values():
            for unit in group:
                if unit.id in outcome.dead:
                    score += unit.value
        return score

    def crack_back_lethal(self, view, tapped_ids):
        """Com estes atacantes virados, algum oponente me mata no ataque dele?"""
        home = [perm.unit(creature_value(perm)) for perm in view.creatures(view.me)
                if perm.id not in tapped_ids and not perm.tapped and not perm.locked]
        mine = view.my
        for other in view.opponents():
            enemy = [perm for perm in view.creatures(other.seat) if not perm.locked and perm.power > 0 and not perm.has('defender')]
            haste, pump = memory.burst(view, other.seat) if self.reads else ((), 0)
            if not enemy and not haste:
                continue
            units = [unit_ready(perm) for perm in enemy + list(haste)]
            blocks = greedy_blocks(units, home, mine.life, mine.commander_damage)
            outcome = resolve(units, blocks)
            if is_lethal(outcome, mine.life, mine.commander_damage):
                return True
            if pump and outcome.unblocked and outcome.player_damage + pump >= mine.life:
                return True
        return False

    def plan_against(self, view, other, candidates, goal=None):
        """Guloso: entra o atacante que melhora o saldo, prevendo o bloqueio do defensor."""
        blockers = self.units(perm for perm in view.creatures(other.seat) if perm.can_block)
        chosen, best = [], 0.0
        rules = limits.war(view)
        room, toll = rules.most(other.seat), self.TOLL * rules.price(other.seat)
        candidates = [perm for perm in candidates if rules.free(perm, other.seat)]
        order = sorted(candidates, key=lambda perm: (-(perm.has('flying') or perm.has('unblockable')), -perm.power))
        memo = {}
        going = set()
        for perm in order:
            if len(chosen) >= room:
                break
            trial, found = chosen + [perm], None
            for target in (goal, None) if goal else (None,):
                there = going | {perm.id} if target else going
                units = self.units(trial)
                if there:
                    aimed([unit for unit in units if unit.id in there], goal)
                blocks = greedy_blocks(units, blockers, other.life, other.commander_damage, memo)
                score = self.wary(view, units, blockers, other, self.attack_score(units, blocks, clash(units, blocks, memo), other),
                                  guessing=False) - toll * len(trial)
                if score > best + 0.05 and (found is None or score > found[0]):
                    found = (score, there)
            if found:
                chosen, best, going = trial, found[0], found[1]
        return chosen, best

    def split(self, view, other, chosen, goals, goal):
        """Quem ataca o que: parte de `share` e troca o alvo de um atacante por vez enquanto a conta melhora."""
        if not goals:
            return {}
        blockers = self.units(perm for perm in view.creatures(other.seat) if perm.can_block)
        units, memo = share(self.units(chosen), goal), {}

        def worth():
            blocks = greedy_blocks(units, blockers, other.life, other.commander_damage, memo)
            return self.attack_score(units, blocks, clash(units, blocks, memo), other)
        best = worth()
        for unit in units:
            for option in [None] + goals:
                kept = unit.aim, unit.prize
                aimed([unit], option)
                if unit.aim == kept[0]:
                    continue
                score = worth()
                if score > best + 1e-6:
                    best = score
                else:
                    unit.aim, unit.prize = kept
        return {unit.id: unit.aim for unit in units if unit.aim}

    def choose_attacks(self, view):
        self.aims = {}
        candidates = [perm for perm in view.creatures(view.me) if perm.can_attack]
        rules = limits.war(view)
        others = rules.prey(candidates, view.opponents())
        if not candidates or not others:
            return None
        motors.sparks(self, view)
        top = self.top_threat(view)
        best = None
        for other in others:
            goals = self.prey(view, other.seat)
            for goal in [None] + goals:
                chosen, score = self.plan_against(view, other, candidates, goal)
                if not chosen:
                    continue
                if other.seat == top and len(others) > 1:
                    score += 0.6
                if best is None or score > best[2]:
                    best = (other.seat, chosen, score, goals, goal)
        if best is None:
            return rules.settle(None, candidates, others, creature_value)
        seat, chosen, score, goals, goal = best
        if score < 900:
            # Segura bloqueadores se o contra-ataque mata (tira primeiro quem menos contribui)
            chosen = list(chosen)
            while chosen and self.crack_back_lethal(view, {perm.id for perm in chosen if not perm.has('vigilance')}):
                if self.crack_back_lethal(view, set()):
                    break          # morre de qualquer jeito: melhor correr
                chosen.remove(max(chosen, key=lambda perm: (not perm.has('vigilance'), perm.toughness, -perm.power)))
        self.aims = self.split(view, view.seats[seat], chosen, goals, goal)
        return rules.settle((seat, chosen), candidates, others, creature_value)

    def choose_blocks(self, attackers, blockers, life, cmd_taken=None):
        return greedy_blocks(attackers, blockers, life, cmd_taken)

    def discards(self, view, count):
        lands_out = len(view.lands(view.me))

        def keep(card):
            info = card.info
            if not info.playable:
                return 3.5 if self.keeps_counter(card) else -5.0
            if info.is_land:
                return 4.0 if lands_out < 6 else 0.5
            return 3.0 - abs(info.cmc - min(lands_out, 6)) * 0.5 + (1.0 if info.roles & {'removal', 'wipe', 'draw'} else 0)
        return sorted(view.hand, key=keep)[:count]


def unit_ready(perm):
    """A criatura como estara no ataque do dono: desvirada."""
    unit = perm.unit(creature_value(perm))
    unit.tapped = False
    return unit


# ---------------------------------------------------------------- Hard
class Hard(Bom):
    level = 'hard'
    hold_value = 3.8
    wipe_margin = 3.0
    MAX_SUBSET = 7          # atacantes na busca completa (2^7 conjuntos por oponente)
    suspects = 1.0
    hold_rate = 0.6         # a jogada que fica para depois nao se perde, so atrasa
    NEXT_TURN = 0.5         # quanto vale, hoje, o que a jogada de agora deixa pagar no turno seguinte
    SETUP_BONUS = 4.0       # ataque que deixa o oponente morto no ataque seguinte

    # ---- leitura da mesa: quem esta na frente e quem pode me matar
    def memo(self, view):
        return view.__dict__.setdefault('_hard_memo', {})

    def reach(self, view, seat):
        """Dano que este oponente passa em mim num ataque com tudo, a minha defesa inteira de pe (999: mata)."""
        cache = self.memo(view)
        key = ('reach', seat)
        if key not in cache:
            mine = view.my
            home = []
            for perm in view.creatures(view.me):
                if perm.locked or perm.has('cant_block'):
                    continue
                unit = unit_ready(perm)
                unit.can_block = True
                home.append(unit)
            enemy = [unit_ready(perm) for perm in view.creatures(seat)
                     if not perm.locked and perm.power > 0 and not perm.has('defender')]
            damage = 0
            if enemy:
                outcome = resolve(enemy, greedy_blocks(enemy, home, mine.life, mine.commander_damage))
                damage = 999 if is_lethal(outcome, mine.life, mine.commander_damage) else outcome.player_damage
            cache[key] = damage
        return cache[key]

    def pressure(self, view, seat=None):
        """De 0 a 1: que parte da minha vida o ataque deste oponente (ou do pior deles) leva."""
        seats = [seat] if seat is not None else [other.seat for other in view.opponents()]
        worst = max((self.reach(view, each) for each in seats), default=0)
        return min(1.0, worst / max(1, view.my.life))

    def danger(self, view, seat):
        """Ameaca deste oponente PARA MIM: a posicao dele na mesa, mais o que ele ja consegue me causar
        (ataque que passa, dano de comandante acumulado)."""
        cache = self.memo(view)
        key = ('danger', seat)
        if key not in cache:
            value = seat_threat(view, seat, view.me) + 6.0 * self.pressure(view, seat)
            for commander_id, amount in view.my.commander_damage.items():
                source = view.perm(commander_id)
                if source is not None and source.seat == seat and amount >= 10:
                    value += 3.0 * amount / COMMANDER_LETHAL
            cache[key] = value
        return cache[key]

    def dangers(self, view):
        return {other.seat: self.danger(view, other.seat) for other in view.opponents()}

    def top_threat(self, view):
        ranks = self.dangers(view)
        return max(ranks, key=ranks.get) if ranks else None

    def player_target(self, view, amount=0):
        """Dano direto: em quem morre com ele; senao, em mesa cheia, em quem mais ameaca (nao no de menos vida)."""
        others = view.opponents()
        if not others:
            return None
        ranks = self.dangers(view)
        dying = [other for other in others if amount and amount >= other.life]
        if dying or len(others) > 1:
            return max(dying or others, key=lambda other: ranks[other.seat]).seat
        return others[0].seat

    # ---- anulacao
    def wants_counter(self, view, info, caster, commander, options):
        """Hard: a anulacao e contada. Com uma so na mao ela espera o que decide a partida (comandante, bomba,
        limpa-mesa que o pega na frente); com duas ou mais a barra desce. Em mesa cheia, o que vem de quem nao
        e a maior ameaca pesa menos. A anulacao de imposto (so serve com o dono sem mana) sai antes da dura."""
        value = self.cast_weight(view, info, caster, commander)
        if len(view.opponents()) > 1 and caster != self.top_threat(view) and 'wipe' not in info.roles:
            value *= 0.75
        soft = [item for item in options if item.counter.tax or item.counter.each]
        hard = [item for item in options if not (item.counter.tax or item.counter.each)]
        if soft:
            option = min(soft, key=lambda item: item.cost)
            if value >= 3.5:
                return option
        if not hard:
            return None
        option = min(hard, key=lambda item: (item.counter.to in ('hand', 'top'), item.cost))
        bar = 6.5 if len(hard) == 1 else 5.0
        if commander:
            bar -= 1.0
        if option.counter.to in ('hand', 'top'):
            bar += 1.0                    # Remand: a carta volta, vale so o tempo
        for kind, what in option.counter.gifts:
            if kind == 'tokens':
                bar += 0.6 * int(what.get('count') or 1)
            elif kind == 'draw':
                bar += 0.8 * what
        return self.for_later(view, option if value >= bar else None, value)

    def expects(self, view, counter):
        """O que se sabe que vem e, com menos peso, o que as cartas que ninguem viu podem ser."""
        gain = super().expects(view, counter)
        if counter.types or counter.colors:
            return gain                   # anulacao que nao serve para tudo: so conta com o que ja viu
        for foe in memory.foes(view).values():
            if foe.full >= 4 and foe.unknown:
                gain = max(gain, min(0.45, 0.1 * foe.unknown) * (min(8.0, 3.0 + 0.5 * foe.full) - COUNTER_CARD))
        return gain

    def holds_counter(self, view, counter, cost, capacity):
        """Deixa a mana da anulacao de pe quando isso nao trava o proprio jogo: sobra mana para pelo menos
        mais uma jogada do tamanho da mesa, ou nao ha o que jogar com ela."""
        if not any(other.hand_count or view.creatures(other.seat) for other in view.opponents()):
            return False
        if counter.tax and cost > 1:
            return False
        spare = capacity - cost
        plays = [card.info.cmc for card in view.hand + view.command if not card.info.is_land and card.info.playable]
        if not plays:
            return True
        if spare >= 3 and spare >= min(max(plays), 5):
            return True
        return super().holds_counter(view, counter, cost, capacity)

    # ---- remocao: guardar para o alvo certo
    def removal_bar(self, view, best):
        """Quanto o alvo precisa valer para a remocao sair agora."""
        bar = self.hold_value
        answers = sum(1 for card in view.hand if card.info.roles & {'removal', 'wipe'})
        if answers >= 2:
            bar -= 0.8 * min(answers - 1, 2)          # mao cheia de respostas: pode gastar
        if len(view.hand) >= 6:
            bar -= 0.6
        if best.is_commander:
            bar -= 1.0
        if best.is_creature:
            if best.power * 2 >= view.my.life:
                bar -= 2.0                             # duas pancadas dela me matam
            elif best.power >= 4 and self.pressure(view, best.seat) >= 0.5:
                bar -= 1.0                             # e o grosso do ataque de quem pode me matar
        if answers <= 1 and not best.is_commander:
            # Resposta unica: se o comandante de alguem ainda vai voltar para a mesa, ela espera por ele
            for other in view.opponents():
                if len(view.lands(other.seat)) >= 3 and not any(perm.is_commander for perm in view.of(other.seat)):
                    bar += 1.2
                    break
        return max(1.5, bar)

    def effect_value(self, view, effect, spell=True):
        if effect.kind == 'remove' and spell:
            options = self.removal_candidates(view, effect)
            if options:
                best = max(options, key=lambda perm: self.target_value(view, perm))
                if self.target_value(view, best) < self.removal_bar(view, best):
                    return HOLD
                saved = self.hold_value
                self.hold_value = 0.0                  # a barra ja foi conferida acima
                try:
                    return Brain.effect_value(self, view, effect, spell)
                finally:
                    self.hold_value = saved
        return super().effect_value(view, effect, spell)

    # ---- limpa-mesa: segura na frente, solta atras
    def wipe_value(self, view, flt, how, damage, only_opp=False):
        mine, theirs = 0.0, 0.0
        for perm in view.field:
            if damage is not None:
                hit = perm.is_creature and perm.dies_to(damage) and not perm.has('indestructible')
            else:
                hit = perm in legal_targets_all(view, flt, how)
            if not hit or (perm.seat != view.me and self.escapes(view, perm, 'damage' if damage is not None else how)):
                continue
            if perm.seat == view.me:
                if not only_opp:
                    mine += perm_value(perm)
            else:
                theirs += perm_value(perm)
        if theirs <= 0:
            return NEG
        net = theirs - mine - 1.5
        if only_opp or mine <= 1.0:
            return net if net >= self.wipe_margin else HOLD      # nao me custa a mesa: so precisa valer a carta
        my_board = sum(creature_value(perm) for perm in view.creatures(view.me))
        top_board = max((sum(creature_value(perm) for perm in view.creatures(other.seat)) for other in view.opponents()),
                        default=0.0)
        pressure = self.pressure(view)
        if pressure >= 1.0:
            return max(net, 1.0) + 5.0                # o proximo ataque me mata: solta, mesmo perdendo a mesa
        if my_board >= top_board * 1.15 and pressure < 0.5:
            return HOLD                               # estou na frente: a limpa-mesa fica para quando a mesa virar
        if top_board >= my_board * 1.5 + 2.0 or pressure >= 0.5:
            return net + 1.5 if net >= 1.0 else HOLD  # estou atras: solta com menos saldo
        return net if net >= self.wipe_margin else HOLD

    def wants_mulligan(self, hand, done, free=False):
        """Nota da mao (terrenos, cores, curva) contra o preco do mulligan: de graca ele exige mais,
        e cada carta a menos faz aceitar uma mao pior."""
        lands = sum(1 for card in hand if card.info.is_land)
        if lands == 0 or lands == len(hand):
            return done < 3
        if done >= 2:
            return False
        need = 5.0 if free else (4.0 if done == 0 else 3.0)
        return hand_score(hand) < need

    def target_value(self, view, perm):
        """Valor do alvo pesado pela ameaca do dono (em mesa de 3 ou mais)."""
        value = perm_value(perm)
        others = view.opponents()
        if len(others) > 1:
            threats = self.dangers(view)
            top = max(threats.values()) or 1.0
            value *= 0.8 + 0.5 * (threats.get(perm.seat, 0.0) / top)
        if perm.is_creature and perm.seat != view.me:
            if perm.power >= view.my.life:
                value += 4.0                   # essa criatura sozinha me mata
            elif perm.power * 2 >= view.my.life:
                value += 1.5                   # em dois ataques tambem
        return self.shown_value(view, perm, value)

    def net_cost(self, play):
        """Mana que a jogada custa de verdade neste turno (rampa que entra desvirada devolve mana)."""
        info = play.perm.info
        back = 0
        if play.kind == 'cast' and info.is_permanent and info.is_mana_source and not info.enters_tapped and not info.is_creature:
            back = info.mana_amount
        for effect in info.effects:
            if effect.kind == 'fetch' and effect.to == 'battlefield' and not effect.tapped:
                back += effect.amount
        return max(0, play.cost - back)

    def pick_play(self, ctx):
        """Melhor CONJUNTO de jogadas para a mana do turno; devolve a primeira da ordem certa."""
        plays = []
        for play in ctx.plays:
            play.value = self.play_value(ctx, play)
            if play.value > 0:
                plays.append(play)
        if not plays:
            return None
        plays.sort(key=lambda play: -play.value)
        plays = plays[:10]
        # Dois turnos: o que sobra na mao (e o que a mana de agora nao paga) entra pela metade do valor,
        # se a mana do turno seguinte pagar. Assim a rampa vale pelo que ela destrava, nao por tabela.
        later = []
        for play in ctx.notes.get('later') or ():
            play.value = self.play_value(ctx, play)
            if play.value > 0:
                later.append(play)
        next_base = self.next_capacity(ctx)
        best_set, best_value = None, 0.0
        for size in range(1, min(len(plays), 5) + 1):
            for combo in itertools.combinations(plays, size):
                if len({play.perm.id for play in combo}) < size:
                    continue
                cost = sum(self.net_cost(play) for play in combo)
                if cost > ctx.capacity or max(play.cost for play in combo) > ctx.capacity:
                    continue
                value = sum(play.value for play in combo) - 0.05 * (ctx.capacity - cost)
                value += self.NEXT_TURN * self.next_turn_value(combo, plays, later, next_base + self.mana_gain(combo))
                if value > best_value + 1e-9:
                    best_set, best_value = combo, value
        if not best_set:
            return max(plays, key=lambda play: play.value)

        def order(play):
            info = play.perm.info
            gives = play.cost - self.net_cost(play)
            return (-gives, 'draw' not in info.roles, -play.value)
        first = sorted(best_set, key=order)[0]
        # A isca so quando a primeira da ordem e a melhor do conjunto (rampa e compra ja saem antes dela)
        return self.bait(ctx, first, best_set) if first.value >= max(play.value for play in best_set) else first

    @staticmethod
    def mana_gain(combo):
        """Mana a mais, de forma permanente, que este conjunto de jogadas deixa para os turnos seguintes."""
        gain = 0
        for play in combo:
            info = play.perm.info
            if play.kind == 'cast' and info.is_permanent and info.is_mana_source:
                gain += max(1, info.mana_amount)
            for effect in list(info.effects) + list(info.etb):
                if effect.kind == 'fetch' and effect.to == 'battlefield':
                    gain += effect.amount
        return gain

    def next_capacity(self, ctx):
        """Mana do meu proximo turno sem contar o que eu jogar agora: as fontes de hoje e a descida de terreno."""
        view = ctx.view
        total = 0
        for perm in view.of(view.me):
            if perm.info.is_mana_source:
                total += max(1, perm.info.mana_amount)
            elif perm.is_land:
                total += 1
        return max(total, ctx.capacity) + (1 if ctx.notes.get('land_next') else 0)

    @staticmethod
    def next_turn_value(combo, plays, later, capacity):
        """Valor do que da para jogar no turno seguinte com `capacity` de mana, entre o que nao sai agora."""
        used = {play.perm.id for play in combo}
        rest = {}
        for play in list(plays) + list(later):
            if play.kind != 'cast' or play.perm.id in used:
                continue
            if play.perm.id not in rest or play.value > rest[play.perm.id].value:
                rest[play.perm.id] = play
        total = 0.0
        for play in sorted(rest.values(), key=lambda play: -play.value):
            if play.cost <= capacity:
                total += play.value
                capacity -= play.cost
        return total

    def sets_up_lethal(self, view, seat, outcome):
        """Depois deste ataque, o meu ataque do turno seguinte (com tudo que sobrar de pe) mata este oponente?
        So conta quando e este ataque que deixa o oponente ao alcance (sem ele o proximo nao mataria)."""
        other = view.seats[seat]

        def kills(life, taken, dead):
            mine = []
            for perm in view.creatures(view.me):
                if perm.id in dead or perm.locked or perm.power <= 0 or perm.has('defender'):
                    continue
                unit = unit_ready(perm)
                unit.can_attack = True
                mine.append(unit)
            if not mine:
                return False
            walls = []
            for perm in view.creatures(seat):
                if perm.id in dead or perm.locked or perm.has('cant_block'):
                    continue
                unit = unit_ready(perm)
                unit.can_block = True
                walls.append(unit)
            return is_lethal(resolve(mine, greedy_blocks(mine, walls, life, taken)), life, taken)

        cache = self.memo(view)
        key = ('free_lethal', seat)
        if key not in cache:
            cache[key] = kills(other.life, other.commander_damage, set())
        if cache[key] or outcome.player_damage <= 0:
            return False
        taken = dict(other.commander_damage)
        for commander_id, amount in outcome.commander_damage.items():
            taken[commander_id] = taken.get(commander_id, 0) + amount
        return kills(other.life - outcome.player_damage, taken, outcome.dead)

    def choose_attacks(self, view):
        self.aims = {}
        candidates = [perm for perm in view.creatures(view.me) if perm.can_attack]
        rules = limits.war(view)
        others = rules.prey(candidates, view.opponents())
        if not candidates or not others:
            return None
        motors.sparks(self, view)
        return rules.settle(self.best_attack(view, candidates, others, rules), candidates, others, creature_value)

    def best_attack(self, view, candidates, others, rules):
        """Todos os conjuntos de atacantes contra cada oponente, com a resposta do defensor simulada."""
        threats = self.dangers(view)
        top = max(threats.values()) or 1.0
        ranked = []
        for other in others:
            blockers = self.units(perm for perm in view.creatures(other.seat) if perm.can_block)
            able = [perm for perm in candidates if rules.free(perm, other.seat)]
            room, toll = rules.most(other.seat), self.TOLL * rules.price(other.seat)
            pool = sorted(able, key=lambda perm: -creature_value(perm))[:self.MAX_SUBSET]
            options = []
            if len(able) > len(pool) and len(able) <= room:
                options.append(tuple(able))         # mesa larga: o ataque total tambem e avaliado
            for size in range(1, min(len(pool), room) + 1):
                options.extend(itertools.combinations(pool, size))
            bias = 1.2 * threats[other.seat] / top if len(others) > 1 else 0.0
            memo = {}
            small = len(blockers) <= 4
            goals = self.prey(view, other.seat)
            unit_of = {unit.id: unit for unit in self.units(candidates)}
            for goal in [None] + goals:
                base, _ = self.plan_against(view, other, candidates, goal)
                for combo in ([tuple(base)] if base else []) + options:
                    units = share([unit_of[perm.id] for perm in combo], goal) if goals else [unit_of[perm.id] for perm in combo]
                    if small and len(units) <= 4:
                        blocks = search_blocks(units, blockers, other.life, other.commander_damage, limit=400, memo=memo)
                    else:
                        blocks = greedy_blocks(units, blockers, other.life, other.commander_damage, memo)
                    outcome = clash(units, blocks, memo)
                    score = self.attack_score(units, blocks, outcome, other) + bias - toll * len(units)
                    ranked.append((score, other.seat, combo, outcome, goal))
        ranked.sort(key=lambda item: -item[0])
        if self.reads and ranked:
            # So entre os melhores: o truque que o defensor mostrou, ou que a mana aberta dele deixa suspeitar
            walls = {other.seat: self.units(perm for perm in view.creatures(other.seat) if perm.can_block) for other in others}
            again = [(self.wary(view, share(self.units(combo), goal), walls[seat], view.seats[seat], score), seat, combo, outcome, goal)
                     for score, seat, combo, outcome, goal in ranked[:8]]
            if any(new[0] != old[0] for new, old in zip(again, ranked)):
                ranked = sorted(again + ranked[8:24], key=lambda item: -item[0])
        if not ranked or ranked[0][0] <= 0.05:
            return None
        # Checagem de letal do outro lado e relogio da corrida: so entre os melhores (cada uma simula
        # o ataque de cada oponente). Entram tambem os melhores ataques pequenos, que abrem menos a guarda.
        doomed = self.crack_back_lethal(view, set())
        quiet = 0 if doomed else self.crack_back_damage(view, set(), set())     # o que eu levo sem atacar
        shortlist = ranked[:8] + [item for item in ranked[8:] if len(item[2]) <= 2][:4]
        best = None
        for score, seat, combo, outcome, goal in shortlist:
            wins_now = score >= 900 and len(others) == 1
            if not wins_now and not doomed:
                tapped = {perm.id for perm in combo if not perm.has('vigilance') or perm.id in outcome.dead}
                if self.crack_back_lethal(view, tapped):
                    score -= 300.0
                elif score < 900:
                    cost = self.race_cost(view, seat, outcome, tapped, quiet)
                    if self.sets_up_lethal(view, seat, outcome):
                        # Letal em dois ataques: este deixa o oponente ao alcance do proximo
                        score += self.SETUP_BONUS * (1.0 if len(others) == 1 else 0.5 + 0.5 * threats[seat] / top)
                        cost *= 0.5
                    score -= cost
            if best is None or score > best[0] + 1e-9:
                best = (score, seat, combo, goal)
        if best is None or best[0] <= 0.05:
            return None
        self.aims = self.split(view, view.seats[best[1]], best[2], self.prey(view, best[1]), best[3])
        return best[1], list(best[2])

    def crack_back_damage(self, view, tapped_ids, dead_ids):
        """Dano que passa no pior contra-ataque, com estes atacantes meus virados e estes mortos fora da mesa."""
        home = [perm.unit(creature_value(perm)) for perm in view.creatures(view.me)
                if perm.id not in tapped_ids and perm.id not in dead_ids and not perm.tapped and not perm.locked]
        mine = view.my
        worst = 0
        for other in view.opponents():
            enemy = [perm for perm in view.creatures(other.seat) if perm.id not in dead_ids and not perm.locked
                     and perm.power > 0 and not perm.has('defender')]
            if not enemy:
                continue
            units = [unit_ready(perm) for perm in enemy]
            blocks = greedy_blocks(units, home, mine.life, mine.commander_damage)
            worst = max(worst, resolve(units, blocks).player_damage)
        return worst

    def race_cost(self, view, seat, outcome, tapped_ids, quiet):
        """Relogio de vida: quanto custa abrir a guarda com este ataque.

        Em mesa de dois, nada, se no ritmo deste ataque eu mato antes de morrer (eu bato primeiro).
        Senao, cada ponto de dano a mais que o contra-ataque passa a causar pesa pela vida que me resta."""
        taken = self.crack_back_damage(view, tapped_ids, outcome.dead)
        extra = taken - quiet
        if extra <= 0:
            return 0.0
        mine = view.my
        others = view.opponents()
        if len(others) == 1:
            dealt = outcome.player_damage
            my_clock = -(-view.seats[seat].life // dealt) if dealt > 0 else 999
            their_clock = -(-mine.life // taken) if taken > 0 else 999
            if my_clock <= their_clock:
                return 0.0
            return extra * life_weight(mine.life)
        return extra * life_weight(mine.life) * 0.6

    def choose_blocks(self, attackers, blockers, life, cmd_taken=None):
        return search_blocks(attackers, blockers, life, cmd_taken)


BRAINS = {'noob': Noob, 'medio': Medio, 'bom': Bom, 'hard': Hard}


def brain_for(level, rng=None):
    return BRAINS.get(level, Medio)(rng)
