"""BOT: o motor de alguns comandantes, que so funciona no combate ou com a carta certa em campo.

  da mao, atacando    "put a Dragon creature card from your hand onto the battlefield tapped and attacking" (Kaalia, Ilharg)
  ninjutsu            troca um atacante sem bloqueio por um ninja da mao (ou da zona de comando)
  revela e bate       "reveal the top card ... Each opponent loses life equal to that card's mana value" (Yuriko, Dark Confidant)
  virar               "whenever a Dwarf you control becomes tapped" (Magda)
  busca aura          "search your library for an Aura card with mana value less than or equal to that Aura" (Light-Paws)
  sacrifica outra     "sacrifice another permanent" obrigatorio (Korvold)

E o peso do ataque: o gatilho que o ataque ou o golpe dispara entra na conta de atacar (sparks).
"""
import logging
import re
from functools import lru_cache

from . import cards as C

log = logging.getLogger('engine.bot')

E = C.Effect
MOST_NINJAS = 3
PAYOFF = 2.5            # sacrificar com quem premia sacrificio em campo
SPARK_MAX = 4.0         # um gatilho so nao justifica entregar a criatura
_CAST = {}              # partida -> (turno, {cartas que os bots conjuraram})


# ==================================================================== leitura
_CHARGE = re.compile(r"^put an? (?P<what>.+? )?card from your hand onto the battlefield tapped and attacking"
                     r"(?: (?:that (?:player|opponent)|it|them)(?: or a planeswalker they control)?)?$", re.I)
_DRESS = re.compile(r'^search your library for an aura card with mana value less than or equal to that aura and with a different name than each aura you control, '
                    r'put that card onto the battlefield attached to ~, then shuffle$', re.I)
IF_CAST = re.compile(r'^if you cast it, (?=you may search your library for an aura card)', re.I)      # quem confere e do_dress
_OTHER = re.compile(r'^sacrifice another [a-z]+(?: or [a-z]+)?$', re.I)
_EXPOSE = re.compile(r'^reveal the top card of your library and put (?:that card|it) into your hand$', re.I)
_PRICE = re.compile(r"^(?P<who>each opponent loses|you lose) life equal to (?:that card's|its) mana value$", re.I)


def parse(text):
    """Uma frase daqui -> Effect, ou None."""
    match = _CHARGE.match(text)
    if match:
        flt = C.card_filter(match.group('what'))
        if flt is None and match.group('what'):
            words = re.split(r',? or |, ', re.sub(r' creature $', '', match.group('what')))       # "Angel, Demon, or Dragon creature"
            if all(re.match(r'^[A-Z][a-z]+$', word) for word in words):
                flt = C.Filter(types=('creature',), subtypes=tuple(words))
        return E('charge', amount=1, target=flt) if flt is not None else None
    if _DRESS.match(text):
        return E('dress', on='self')
    if _OTHER.match(text):
        return C._cost_option(text)
    return None


def grouped(sentences, position):
    """"Reveal the top card ... . Each opponent loses life equal to that card's mana value" -> ([Effect], 2), ou (None, 0)."""
    if position + 1 < len(sentences) and _EXPOSE.match(sentences[position]):
        match = _PRICE.match(sentences[position + 1])
        if match:
            return [E('expose', who='you' if match.group('who').lower().startswith('you') else 'each_opp')], 2
    return None, 0


_NINJUTSU = re.compile(r'^(?P<commander>Commander )?Ninjutsu (?P<cost>(?:\{[^}]+\})+)', re.M | re.I)


def ninjutsu_of(card):
    """O custo de ninjutsu desta carta, de onde ela esta; '' se nao tem (da zona de comando so vale Commander ninjutsu)."""
    match = _NINJUTSU.search(card.info.text or '')
    if not match or '{X}' in match.group('cost') or card.zone == 'command' and not match.group('commander'):
        return ''
    return match.group('cost')


def handled(line):
    return bool(_NINJUTSU.match((line or '').strip()))


_TAPPED = re.compile(r'^Whenever an? (.+?) you control becomes tapped, ')


@lru_cache(maxsize=1024)
def _who_taps(text):
    from . import phrases
    match = _TAPPED.match(text)
    return phrases.group(match.group(1)) if match else None


def tap_passes(trigger, event):
    """A permanente que virou e das que "whenever a Dwarf you control becomes tapped" fala?"""
    from .repeats import _thing_passes
    flt = _who_taps(trigger.text)
    return flt is not None and _thing_passes(flt, event.get('thing'))


# ==================================================================== quem foi conjurada ("if you cast it")
def note_cast(game_id, turn, card_id):
    key = str(game_id)
    if len(_CAST) > 200:
        _CAST.clear()
    saved = _CAST.get(key)
    if saved is None or saved[0] != turn:
        saved = _CAST[key] = (turn, set())
    saved[1].add(str(card_id))


def was_cast(game_id, turn, card_id):
    saved = _CAST.get(str(game_id))
    return bool(saved) and saved[0] == turn and str(card_id) in saved[1]


# ==================================================================== aplicar
def aura_options(view, limit):
    from .view import library_cards
    names = {perm.name for perm in view.of(view.me) if perm.info.aura}
    return [card for card in library_cards(view) if card.info.aura and not card.info.enchants and not card.info.attach_lock and not card.info.attach_goad
            and card.info.cmc <= limit and card.name not in names]


class Motors:
    """Aplicadores (mistura de families.Families)."""
    def do_charge(self, effect, spell):
        from . import triggers
        from .effects import card_wish, cheat_options
        view = self.view()
        options = cheat_options(view, effect)
        best = max(options, key=lambda card: card_wish(view, card, 'battlefield'), default=None)
        if best is None:
            return
        self.arrive(best, tapped=True)
        self.last = [best.id]
        self.show(best)
        triggers.joined_attack([best.id])
        self.parts.append('pôs %s da mão em campo, já atacando' % best.name)

    def do_expose(self, effect, spell):
        from .view import library_cards
        view = self.view()
        top = library_cards(view)[:1]
        if not top:
            return
        card, price = top[0], top[0].info.cmc
        self.show(card)
        self.ok('move_card', {'object_id': card.id, 'zone': 'hand'})
        text = 'revelou %s e pôs na mão' % card.name
        if price:
            for seat in [self.seat] if effect.who == 'you' else [other.seat for other in view.opponents()]:
                self.life(seat, -price)
            text += ': %s %d de vida' % ('perdeu' if effect.who == 'you' else 'cada oponente perde', price)
        self.parts.append(text)

    def do_dress(self, effect, spell):
        view = self.view()
        worn = view.perm((self.event or {}).get('card'))
        mine = view.perm(self.self_id)
        if worn is None or mine is None or not was_cast(self.game_id, view.turn, worn.id):
            return
        options = aura_options(view, worn.info.cmc)
        if not options:
            return
        best = max(options, key=lambda card: (dress_value(card.info), card.info.cmc))
        self.ok('move_card', {'object_id': best.id, 'zone': 'battlefield'})
        self.ok('attach', {'object_id': best.id, 'target_id': mine.id})
        self.shuffle()
        self.show(best)
        self.parts.append('buscou %s e prendeu em %s' % (best.name, mine.name))


def dress_value(info):
    """Quanto a aura faz por quem a veste."""
    return 0.5 * info.cmc + 0.8 * max(0, info.attach_power or 0) + 0.4 * max(0, info.attach_toughness or 0) + 1.2 * len(info.attach_keywords or ())


def value(brain, view, effect):
    from .effects import card_wish, cheat_options
    if effect.kind == 'charge':
        return 0.8 * max((card_wish(view, card, 'battlefield') for card in cheat_options(view, effect)), default=0.0)
    if effect.kind == 'expose':
        if view.my.library_count < 2:
            return -5.0
        return 1.7 - 0.9 if effect.who == 'you' else 1.7 + 0.5 * len(view.opponents())
    if effect.kind == 'dress':
        return 2.5
    return None


# ==================================================================== o peso do gatilho na hora de atacar
@lru_cache(maxsize=4096)
def _fires(name, type_line, text):
    """(efeitos de "whenever ~ attacks", efeitos de quando causa dano a um jogador, [(filtro, efeitos)] de "a Ninja you control deals ...")."""
    from . import triggers as X
    swing, bite, others = [], [], []
    for ready in X.read(name, type_line, text):
        if not ready.effects or ready.qualifier:
            continue
        event = ready.trigger.event
        if event == X.T.ATTACKS_SELF:
            swing.extend(ready.effects)
        elif event in (X.T.HIT_SELF, X.COMBAT_DAMAGE):
            bite.extend(ready.effects)
        elif event in (X.T.HIT, X.COMBAT_DAMAGE_ANY) and not ready.trigger.once:
            others.append((ready.trigger, tuple(ready.effects)))
    return tuple(swing), tuple(bite), tuple(others)


def _worth(brain, view, effects):
    from .effects import value_of
    from .brains import HOLD
    total = 0.0
    for effect in effects:
        gain = value_of(brain, view, effect, False)
        if effect.kind == 'sacrifice' and any('henever you sacrifice' in (perm.info.text or '') for perm in view.of(view.me)):
            gain += PAYOFF
        total += 0.0 if gain == HOLD else gain
    return max(-SPARK_MAX, min(SPARK_MAX, total))


def sparks(brain, view):
    """Anota em cada criatura minha o que o ataque dela (spark) e o golpe dela no jogador (bite) disparam."""
    try:
        mine = [perm for perm in view.of(view.me) if not perm.face_down]
        wide = []
        for perm in mine:
            wide.extend((trigger, _worth(brain, view, effects)) for trigger, effects in _fires(perm.info.name, perm.info.type_line, perm.info.text)[2])
        for perm in view.creatures(view.me):
            if perm.face_down or not perm.can_attack:
                continue
            swing, bite, _ = _fires(perm.info.name, perm.info.type_line, perm.info.text)
            perm.spark = _worth(brain, view, swing) if swing else 0.0
            perm.bite = _worth(brain, view, bite) if bite else 0.0
            if wide:
                from .triggers import thing_of
                thing = thing_of(perm)
                perm.bite += sum(worth for trigger, worth in wide if trigger.filter.allows(thing))
    except Exception:
        log.exception('bot da partida %s: erro ao pesar os gatilhos do ataque', view.game.id)


# ==================================================================== ninjutsu
def saves_for_combat(view, card):
    """Na primeira fase principal: este ninja espera o combate (ha quem ataque e volte para a mao barato)?"""
    return bool(ninjutsu_of(card)) and any(perm.can_attack and not perm.is_token and not perm.is_commander and perm.info.cmc <= 3
                                           and not ninjutsu_of(perm) for perm in view.creatures(view.me))


def ninjutsu(game_id, seat, units, assign, brain, inner=False):
    """Depois dos bloqueios: atacante sem bloqueio volta para a mao e o ninja entra atacando. Mexe em `units` (lista)."""
    try:
        return sum(1 for _ in range(MOST_NINJAS) if _swap(game_id, seat, units, assign, brain, inner))
    except Exception:
        log.exception('bot da partida %s, assento %s: erro no ninjutsu', game_id, seat)
        return 0


def _swap(game_id, seat, units, assign, brain, inner):
    from game.models import Game, GamePlayer
    from . import seats as S
    from .actor import Actor
    from .brains import creature_value
    from .effects import Applier
    from .fight import unit_of
    from .mana import pay_cost
    from .view import read_table
    game = Game.objects.get(id=game_id)
    view = read_table(game, me=seat)
    ninjas = [card for card in view.hand + view.command if (card.zone != 'command' or card.is_commander) and ninjutsu_of(card)]
    if not ninjas:
        return False
    free = [(unit, view.perm(unit.id)) for unit in units if not assign.get(unit.id)]
    free = [(unit, perm) for unit, perm in free if perm is not None and perm.owner_seat == seat and not perm.is_token and not perm.is_commander]
    sparks_of = {}

    def bite(card):
        if card.id not in sparks_of:
            hits = _fires(card.info.name, card.info.type_line, card.info.text)
            sparks_of[card.id] = max(0.0, _worth(brain, view, hits[1]) + sum(_worth(brain, view, effects) for _, effects in hits[2]))
        return sparks_of[card.id]

    best = None
    for unit, perm in free:
        for card in ninjas:
            gain = 0.35 * (max(card.power, card.info.power) - perm.power) + bite(card) - bite(perm) + 0.6 * (creature_value(card) - creature_value(perm)) - 0.3 * perm.info.cmc
            gain += 0.8 if perm.info.etb else 0.0          # a criatura volta e entra de novo
            if gain > 0.8 and (best is None or gain > best[0]):
                best = (gain, unit, perm, card)
    if best is None:
        return False
    _, unit, perm, card = best
    actor = Actor(game_id, GamePlayer.objects.select_related('player').get(game_id=game_id, seat_position=seat))
    cost = ninjutsu_of(card)
    if not pay_cost(actor, game, cost, card.name, inner=inner):
        return False
    actor.ok('move_card', {'object_id': perm.id, 'zone': 'hand'}, inner=inner)
    applier = Applier(game_id, actor, brain, card.name, inner=inner)
    applier.arrive(card, tapped=True)
    S.mark_fresh(game_id, seat, [card.id])
    actor.say('%s usou ninjutsu (%s): %s voltou para a mão e %s entrou atacando%s' % (
        actor.nick, cost, perm.name, card.name, ': ' + '; '.join(applier.parts) if applier.parts else ''), 'cast_spell',
        {'bot': True, 'seat': seat, 'card': card.name, 'image': card.image, 'card_id': card.id, 'marks': applier.marks, 'todo': applier.todo}, inner=inner)
    entered = read_table(Game.objects.get(id=game_id), me=seat).perm(card.id)
    units.remove(unit)
    if entered is not None:
        ninja = unit_of(entered)
        ninja.aim, ninja.prize = unit.aim, unit.prize        # entra atacando o mesmo alvo
        units.append(ninja)
    return True
