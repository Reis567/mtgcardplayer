"""BOT: cartas de artefato e incolores que ninguem lia (o deck do Marvin e parecidos).

    leitura      grouped(): frases que so fazem sentido juntas -> um Effect daqui
    valor        value() e aplicacao (classe Gadgets, mistura de families.Families)
    mesa         share() e adjust(): habilidades emprestadas pelo Agatha's Soul Cauldron, desconto em habilidade,
                 "as though those creatures had haste"
    copia        copy_ability(): Rings of Brighthearth
    handled()    linhas que outro modulo ja aplica: nao contam como "o bot joga em parte"
"""
import re
from dataclasses import replace

from . import cards as C
from . import phrases as P
from . import view as V

E = C.Effect
F = C.Filter
_ALL = ('W', 'U', 'B', 'R', 'G')

# ---------------------------------------------------------------- contagens
V._NEW_COUNTS['modified'] = lambda view, seat, arg: sum(
    1 for perm in view.creatures(seat) if any(V._count(value) > 0 for value in (perm.counters or {}).values())
    or any('Equipment' in extra.info.subtypes or extra.seat == seat for extra in perm.attachments))


def _spells(view, seat, arg):
    from game.models import GameAction
    return GameAction.objects.filter(game=view.game, player=view.seats[seat].gp, turn_number=view.turn,
                                     action_type='cast_spell', data__autopay=True).count()


V._NEW_COUNTS['spells'] = _spells

# ---------------------------------------------------------------- leitura
_ONE = (
    (re.compile(r"^(exile|destroy) (up to one )?target permanent that's one or more colors$", re.I),
     lambda m: E('remove', amount=1, how=m.group(1).lower(), target=F(colors=_ALL), optional=bool(m.group(2)))),
    (re.compile(r'^search your library for an artifact card with a mana ability or a basic land card, reveal it, put it into your hand, then shuffle$', re.I),
     lambda m: E('tutor', amount=1, to='hand', how='reveal', target=F(alts=(F(types=('artifact',), mana=True), F(types=('land',), needs=('basic',)))))),
    (re.compile(r'^(exile|destroy) target creature with power or toughness (\d+) or less$', re.I),
     lambda m: E('remove', how=m.group(1).lower(), target=F(types=('creature',), alts=(F(power_max=int(m.group(2))), F(toughness_max=int(m.group(2))))))),
    (re.compile(r"^~ can't be blocked this turn except by creatures with haste$", re.I),
     lambda m: E('slip', on='self', riders=[E('boost', on='self', keywords=('unblockable',))])),
    (re.compile(r'^until your next turn, up to one target noncreature artifact becomes an artifact creature with power and toughness each equal to its mana value$', re.I),
     lambda m: E('awaken', optional=True)),
    (re.compile(r'^target noncreature artifact becomes an artifact creature with power and toughness each equal to its mana value until end of turn$', re.I),
     lambda m: E('awaken')),
    (re.compile(r'^put a \+1/\+1 counter on each artifact creature and/or vehicle you control$', re.I),
     lambda m: C.parse_effect('Put a +1/+1 counter on each artifact creature you control')),
    (re.compile(r'^monstrosity (\d+)$', re.I), lambda m: C.parse_effect('Adapt ' + m.group(1))),
    (re.compile(r'^you may reveal an artifact card you own from outside the game or choose a face-up artifact card you own in exile$', re.I), None),
    (re.compile(r'^exile up to (' + C._NUM[1:-1] + r'|\d+) target cards from graveyards$', re.I),
     lambda m: E('purge', amount=C.number(m.group(1))) if C.number(m.group(1)) else None),
)
_PAIRS = (
    (re.compile(r'^create a 1/1 colorless eldrazi scion creature token\. it has "sacrifice this token: add \{c\}\.?"$', re.I),
     lambda: C.parse_effect('Create a 1/1 colorless Eldrazi Scion creature token with "Sacrifice this token: Add {C}."')),
    (re.compile(r"^untap target artifact or creature\. if it's an artifact creature, put a \+1/\+1 counter on it$", re.I), lambda: E('tinker')),
    (re.compile(r'^you may reveal an artifact card you own from outside the game or choose a face-up artifact card you own in exile\. put that card into your hand$', re.I),
     lambda: E('wish')),
    (re.compile(r'^as an additional cost to cast this spell, reveal a colorless creature card from your hand\. '
                r"exile target creature if its power is less than or equal to the revealed card's power$", re.I), lambda: E('presence')),
    (re.compile(r"^each player chooses a color\. (?:then )?exile each permanent unless it's colorless or it's only the color its controller chose$", re.I), lambda: E('obliterate')),
    (re.compile(r'^exile target card from a graveyard\. when a creature card is exiled this way, put a \+1/\+1 counter on target creature you control$', re.I),
     lambda: E('cauldron')),
)


_TWO_COUNTERS = re.compile(r'^put a \+1/\+1 counter on ~ and (a \+1/\+1 counter on up to one target .+)$', re.I)


def grouped(sentences, position):
    """([Effect], quantas frases usou), ou (None, 0)."""
    if position + 1 < len(sentences):
        joined = '. '.join(sentences[position:position + 2])
        for pattern, made in _PAIRS:
            if pattern.match(joined):
                return [made()], 2
    match = _TWO_COUNTERS.match(sentences[position])
    second = match and C.parse_effect('Put %s' % match.group(1))
    if second is not None and second:
        return [E('counters', amount=1, on='self'), second], 1
    for pattern, made in _ONE:
        match = made and pattern.match(sentences[position])
        effect = match and made(match)
        if effect:
            return [effect], 1
    return None, 0


_LESS = re.compile(r'^this ability costs \{(\d+)\} less to activate for each (.+)$', re.I)


def discount(sentence):
    """"This ability costs {1} less to activate for each modified creature you control" -> (1, contagem), ou None."""
    match = _LESS.match(sentence)
    if not match:
        return None
    what = match.group(2).strip()
    count = ('modified', '', 0) if what.lower() == 'modified creature you control' else P.each(what)
    return (int(match.group(1)), count) if count else None


# ---------------------------------------------------------------- linhas que outro modulo aplica
_ELSEWHERE = (
    re.compile(r'^you may activate abilities of creatures you control as though those creatures had haste$', re.I),
    re.compile(r"^whenever you activate an ability, if it isn't a mana ability, you may pay \{2\}\. if you do, copy that ability\. you may choose new targets for the copy$", re.I),
    re.compile(r"^activated abilities of creatures cost \{1\} less to activate\. this effect can't reduce the mana in that cost to less than one mana$", re.I),
    re.compile(r"^untap (?:all artifacts you control|~) during each other player's untap step$", re.I),
    re.compile(r'^creatures you control with \+1/\+1 counters on them have all activated abilities of all creature cards exiled with ~$', re.I),
)


def handled(line):
    from . import common, extras, limits, motors, offhand, plunder, repeats, wider
    if common.handled(line) or wider.handled(line) or offhand.reads(line):
        return True
    bare = (line or '').strip().rstrip('.')
    return motors.handled(line) or plunder.handled(line) or repeats.handled(line) or any(pattern.match(bare) for pattern in _ELSEWHERE) or bool(extras._BORROWS.match(bare)) or bool(limits.rules_of('', line))


# ---------------------------------------------------------------- a mesa
def _has(perm, words):
    return not perm.face_down and words in (perm.info.text or '')


def share(perms, state, cards):
    """Agatha's Soul Cauldron: as criaturas com marcador +1/+1 ganham as habilidades das criaturas exiladas com ele."""
    kept = (state or {}).get('cauldron')
    if not kept:
        return
    from realtime.consumers import cached_cards
    for pot in perms:
        ids = kept.get(pot.id)
        if not ids or pot.face_down:
            continue
        known = cached_cards(ids)
        extra = []
        for number, card_id in enumerate(ids):
            card = known.get(card_id)
            for ability in C.read_card(card).abilities if card is not None else ():
                if ability.kind == 'activated':
                    extra.append(replace(ability, index=5000 + 40 * number + ability.index))
        if extra:
            for perm in perms:
                if perm.seat == pot.seat and perm.is_creature and not perm.face_down and V._count((perm.counters or {}).get('+1/+1')) > 0:
                    perm.info = replace(perm.info, abilities=tuple(perm.info.abilities) + tuple(extra))


def adjust(table):
    """Depois de montada a mesa: quem pode usar habilidade sem esperar, e o custo de verdade das que tem desconto."""
    eager = {perm.seat for perm in table.field if _has(perm, 'activate abilities of creatures you control as though those creatures had haste')}
    hearts = sum(1 for perm in table.field if _has(perm, 'Activated abilities of creatures cost {1} less to activate'))
    for perm in table.field:
        if perm.seat in eager and perm.is_creature:
            perm.quick = True
        stone = hearts if perm.is_creature else 0
        if not stone and not any(ability.less for ability in perm.info.abilities):
            continue
        made = []
        for ability in perm.info.abilities:
            if ability.less:
                off = ability.less[0] * max(0, V.count_value(table, perm.seat, ability.less[1]))
                mana = cheaper(ability.mana, off)
                ability = replace(ability, mana=mana, cost_text=ability.cost_text.replace(ability.mana, mana or '{0}', 1) if ability.mana else ability.cost_text)
            if stone and ability.kind == 'activated' and ability.mana:
                # Heartstone: nunca deixa por menos de um de mana
                colored = bool(re.search(r'\{[^}\d]', ability.mana))
                generic = re.search(r'\{(\d+)\}', ability.mana)
                off = min(stone, int(generic.group(1)) - (0 if colored else 1)) if generic else 0
                if off > 0:
                    mana = cheaper(ability.mana, off)
                    ability = replace(ability, mana=mana, cost_text=ability.cost_text.replace(ability.mana, mana, 1))
            made.append(ability)
        perm.info = replace(perm.info, abilities=tuple(made))


def untap_for_others(turn):
    """Unwinding Clock, Endbringer: desviram na etapa de desvirar do proximo jogador, a tempo de bloquear."""
    view = turn.view()
    mine = view.of(turn.seat)
    clock = any(_has(perm, "Untap all artifacts you control during each other player's untap step") for perm in mine)
    ids = [perm.id for perm in mine if perm.tapped and not perm.face_down and (
        clock and 'artifact' in perm.types or re.search(r"Untap (?:~|this creature|" + re.escape(perm.name) + r") during each other player's untap step", perm.info.text or ''))]
    if ids:
        turn.actor.ok('bot_tap', {'object_ids': ids, 'tapped': False})


def cheaper(cost, off):
    """'{4}' com 3 de desconto -> '{1}'; o desconto so tira mana generica."""
    match = re.search(r'\{(\d+)\}', cost or '')
    if not match or off <= 0:
        return cost
    left = max(0, int(match.group(1)) - off)
    return cost[:match.start()] + ('{%d}' % left if left else '') + cost[match.end():]


def copy_ability(turn, ability, applier):
    """Rings of Brighthearth: paga {2} e a habilidade acontece de novo, se ainda valer a pena."""
    from .mana import pay_cost
    if all(effect.kind == 'mana' for effect in ability.effects):
        return
    rings = [perm for perm in turn.view().of(turn.seat) if _has(perm, 'you may pay {2}. If you do, copy that ability')]
    for ring in rings:
        view = turn.view()
        view.source_id = applier.self_id
        try:
            worth = turn.brain.spell_value(view, list(ability.effects))
        finally:
            view.source_id = ''
        if not 1.0 < worth < 900 or not pay_cost(turn.actor, turn.game, '{2}', ring.name, turn.keep_life, exclude=list(turn.me.get('reserved') or ())):
            return
        applier.parts.append('pagou {2} e copiou com %s' % ring.name)
        applier.run(ability.effects)


# ---------------------------------------------------------------- escolhas
def _awaken_choice(view):
    """O artefato que vira criatura: meu, desvirado, de antes deste turno, que nao seja so mana, e com caminho aberto."""
    options = [perm for perm in view.of(view.me) if 'artifact' in perm.types and not perm.is_creature and 'land' not in perm.types
               and not perm.face_down and not perm.tapped and not perm.fresh and not perm.is_token and perm.info.cmc >= 2 and not perm.info.is_mana_source
               and not perm.info.equip_cost]
    options.sort(key=lambda perm: -perm.info.cmc)
    if view.active_seat != view.me:
        return None
    for perm in options:
        size = perm.info.cmc
        for other in view.opponents():
            if not any(guard.can_block and (guard.power >= size or guard.toughness >= size) for guard in view.creatures(other.seat)):
                return perm
    return None


def _tinker_choice(view):
    from .brains import creature_value
    mine = view.of(view.me)
    both = [perm for perm in mine if perm.is_creature and 'artifact' in perm.types]
    if both:
        return max(both, key=lambda perm: (perm.tapped, creature_value(perm)))
    return max((perm for perm in mine if perm.tapped and (perm.is_creature or 'artifact' in perm.types)), key=lambda perm: perm.info.mana_amount, default=None)


def _presence_choice(brain, view):
    shown = [card for card in view.hand if card.info.is_creature and not card.info.colors and not card.info.variable_pt]
    if not shown:
        return None, None
    best = max(shown, key=lambda card: card.info.power)
    options = brain.removal_candidates(view, E('remove', how='exile', target=F(types=('creature',), power_max=best.info.power)))
    return (max(options, key=lambda perm: brain.target_value(view, perm)), best) if options else (None, best)


def _obliterate_plan(view):
    """{assento: (cor que ele guarda, [o que ele perde])}: cada um guarda a cor que salva mais."""
    from .brains import perm_value
    plan = {}
    for seat in view.seats.values():
        if not seat.alive:
            continue
        colored = [perm for perm in view.of(seat.seat) if perm.colors and not perm.face_down]
        color = max(_ALL, key=lambda one: sum(perm_value(perm) for perm in colored if set(perm.colors) == {one}))
        plan[seat.seat] = (color, [perm for perm in colored if set(perm.colors) != {color}])
    return plan


def _graves(view):
    """As cartas de todos os cemiterios: [(assento, carta)]."""
    from game.models import GameObject
    out = []
    for seat in view.seats.values():
        rows = list(GameObject.objects.filter(game=view.game, owner=seat.gp, zone='graveyard'))
        out += [(seat.seat, card) for card in V.zone_cards(view, rows, seat.seat)]
    return out


def _cauldron_choice(view):
    """(valor, carta): criatura com habilidade ativada vale mais (as minhas com marcador passam a te-la)."""
    best = (0.0, None)
    for seat, card in _graves(view):
        if card.info.is_creature:
            useful = sum(1 for ability in card.info.abilities if ability.kind == 'activated')
            worth = 1.2 + 0.8 * useful + (0.08 * card.info.cmc if seat != view.me else -0.3)
        else:
            worth = 0.35 if seat != view.me else 0.0
        if worth > best[0]:
            best = (worth, card)
    return best


def _exiled_artifacts(view):
    from game.models import GameObject
    from .effects import card_wish
    cards = V.zone_cards(view, list(GameObject.objects.filter(game=view.game, owner=view.seats[view.me].gp, zone='exile', is_face_down=False)))
    return sorted((card for card in cards if 'artifact' in card.info.types), key=lambda card: -card_wish(view, card))


def value(brain, view, effect, spell=True):
    """Valor de um tipo daqui, ou None."""
    from .brains import HOLD, NEG
    from .effects import card_wish, value_of
    kind = effect.kind
    nothing = NEG if spell and not effect.optional else 0.0
    if kind == 'slip':
        if any(perm.can_block and perm.has('haste') for other in view.opponents() for perm in view.creatures(other.seat)):
            return NEG
        return value_of(brain, view, effect.riders[0], spell)
    if kind == 'awaken':
        perm = _awaken_choice(view)
        return 0.45 * perm.info.cmc if perm is not None else nothing
    if kind == 'wish':
        found = _exiled_artifacts(view)
        return card_wish(view, found[0]) if found else NEG
    if kind == 'tinker':
        perm = _tinker_choice(view)
        return nothing if perm is None else 1.3 if perm.is_creature and 'artifact' in perm.types else 0.5
    if kind == 'purge':
        return 0.15 * min(effect.amount, sum(1 for seat, _ in _graves(view) if seat != view.me), 6)
    if kind == 'cauldron':
        worth, card = _cauldron_choice(view)
        return worth if card is not None and worth > 0 else nothing
    if kind == 'presence':
        perm, _ = _presence_choice(brain, view)
        if perm is None:
            return NEG
        worth = brain.target_value(view, perm)
        return HOLD if worth < brain.hold_value and spell else worth + 0.5
    if kind == 'obliterate':
        from .brains import perm_value
        plan = _obliterate_plan(view)
        mine = sum(perm_value(perm) for perm in plan[view.me][1])
        theirs = sum(perm_value(perm) for seat, (_, lost) in plan.items() if seat != view.me for perm in lost)
        net = theirs - 1.2 * mine
        return net if net > 4 else HOLD
    return None


# ---------------------------------------------------------------- aplicacao
class Gadgets:
    def do_slip(self, effect, spell):
        self.one(effect.riders[0], spell)

    def do_awaken(self, effect, spell):
        from engine.assist.board import add_end_of_turn
        from realtime.consumers import update_table
        view = self.view()
        perm = _awaken_choice(view)
        if perm is None:
            self.parts.append('nenhum artefato para animar')
            return
        size = perm.info.cmc
        update_table(self.game_id, lambda table: add_end_of_turn(table, view.turn, perm.id, power=size, toughness=size, keywords=('creature',)) and None)
        self.last = [perm.id]
        self.show(perm)
        self.parts.append('%s virou criatura %d/%d' % (perm.name, size, size))

    def do_wish(self, effect, spell):
        found = _exiled_artifacts(self.view())
        if found:
            self.ok('move_card', {'object_id': found[0].id, 'zone': 'hand'})
            self.parts.append('devolveu %s do exílio para a mão' % found[0].name)

    def do_tinker(self, effect, spell):
        perm = _tinker_choice(self.view())
        if perm is None:
            return
        self.last = [perm.id]
        self.show(perm)
        if perm.tapped:
            self.ok('bot_tap', {'object_ids': [perm.id], 'tapped': False})
            self.parts.append('desvirou %s' % perm.name)
        if perm.is_creature and 'artifact' in perm.types:
            self.ok('add_counter', {'object_id': perm.id, 'counter_type': '+1/+1'})
            self.parts.append('pôs 1 marcador +1/+1 em %s' % perm.name)

    def do_purge(self, effect, spell):
        view = self.view()
        cards = sorted((card for seat, card in _graves(view) if seat != view.me), key=lambda card: (not card.info.is_creature, -card.info.cmc))[:effect.amount]
        for card in cards:
            self.ok('move_card', {'object_id': card.id, 'zone': 'exile'})
        self.parts.append('exilou dos cemitérios: %s' % ', '.join(card.name for card in cards) if cards else 'não havia carta para exilar')

    def do_cauldron(self, effect, spell):
        from . import seats as S
        view = self.view()
        _, card = _cauldron_choice(view)
        if card is None:
            return
        self.ok('move_card', {'object_id': card.id, 'zone': 'exile'})
        self.show(card)
        self.parts.append('exilou %s do cemitério de %s' % (card.name, view.seats[card.seat].nickname))
        if not card.info.is_creature:
            return
        pot = str(self.self_id or '')
        if pot and card.card_id:
            def keep(saved):
                mine = dict(saved.get('cauldron') or {})
                mine[pot] = list(mine.get(pot) or ())[-19:] + [card.card_id]
                saved['cauldron'] = mine
            S.change(self.game_id, keep)
        target = self.brain.buff_target(view)
        if target is not None:
            self.ok('add_counter', {'object_id': target.id, 'counter_type': '+1/+1'})
            self.parts.append('pôs 1 marcador +1/+1 em %s' % target.name)

    def do_presence(self, effect, spell):
        from .effects import remove_perm
        perm, shown = _presence_choice(self.brain, self.view())
        if perm is None:
            self.parts.append('não havia alvo')
            return
        self.show(perm)
        remove_perm(self.actor, perm, 'exile', self.inner)
        self.parts.append('revelou %s e exilou %s' % (shown.name, perm.name))

    def do_obliterate(self, effect, spell):
        from .effects import remove_perm
        view = self.view()
        names = dict(zip(_ALL, ('branco', 'azul', 'preto', 'vermelho', 'verde')))
        for seat, (color, lost) in _obliterate_plan(view).items():
            nick = view.seats[seat].nickname
            if not view.seats[seat].is_bot:
                self.todo.append('%s escolhe uma cor e exila as permanentes coloridas que não são só dessa cor' % nick)
                continue
            for perm in lost:
                remove_perm(self.actor, perm, 'exile', self.inner)
            if lost:
                self.parts.append('%s guardou %s e perdeu %d' % (nick, names[color], len(lost)))
