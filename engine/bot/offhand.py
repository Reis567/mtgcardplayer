"""BOT: habilidades que se usam com a carta na mao ou no cemiterio.

    da mao         Cycling, Basic landcycling, Swampcycling... (com o "when you cycle this card" da propria carta)
    do cemiterio   "{2}{B}: Return this card from your graveyard to the battlefield tapped", Unearth, Embalm, Eternalize,
                   "{3}, Exile this card from your graveyard: ..."

So com a mana que sobrou: quem chama e turn.main, depois que nao ha mais magica nem habilidade de permanente para usar.
"""
import logging
import re
from dataclasses import dataclass
from functools import lru_cache

from . import cards as C
from . import phrases as P

log = logging.getLogger('engine.bot')
E = C.Effect

_MANA = r'(?:\{[^}]+\})+'
_CYCLE = re.compile(r'^(?P<kind>Cycling|(?P<basic>Basic landcycling)|(?P<type>[A-Z][a-z]+)cycling) (?P<cost>%s)$' % _MANA)
_ON_CYCLE = re.compile(r'^When you cycle this card(?: or .+?)?, (?P<rest>.+)$')
_BACK = re.compile(r'^Return this card from your graveyard to (?P<where>your hand|the battlefield)(?P<tap> tapped)?(?: with (?P<n>an?|two|three) \+1/\+1 counters? on it)?$')
_WORDS = re.compile(r'^(?P<word>Unearth|Embalm|Eternalize) (?P<cost>%s)$' % _MANA)
_TIMING = re.compile(r'^(?:Activate only as a sorcery|Activate only during your turn|Activate only during your upkeep)$')


@dataclass(frozen=True)
class Move:
    """Uma habilidade usada de fora do campo."""
    zone: str                # 'hand' | 'graveyard'
    kind: str                # 'cycle' | 'back' | 'unearth' | 'embalm' | 'use'
    mana: str
    line: str
    to: str = ''             # 'hand' | 'battlefield'
    tapped: bool = False
    counters: int = 0
    costs: tuple = ()        # o que o custo pede alem da mana (Effects com cost=True)
    effects: tuple = ()
    need: tuple = None


def _simple(cost):
    return '{X}' not in cost and '{E}' not in cost and '{S}' not in cost


def _cost(text):
    """"{2}{B}, Discard a card, Exile this card from your graveyard" -> (mana, [Effect], exila esta?), ou None."""
    mana, costs, away = '', [], False
    for part in re.split(r', (?=[A-Z{])', text):
        if re.match('^%s$' % _MANA, part) and '{T}' not in part and '{Q}' not in part:
            if mana or not _simple(part):
                return None
            mana = part
        elif re.match(r'^Exile (?:this card|~) from your graveyard$', part):
            away = True
        else:
            found = C._ability_cost(part)
            life = re.match(r'^Pay (\d+) life$', part)
            if life:
                found = E('lose', amount=int(life.group(1)), cost=True)
            if found is None or found.kind == 'tap_own':
                return None
            costs.append(found)
    return (mana, costs, away) if len(costs) <= 1 else None


def _read_line(line):
    match = _CYCLE.match(line)
    if match and _simple(match.group('cost')):
        if match.group('kind') == 'Cycling':
            effects = [E('draw', amount=1)]
        else:
            what = 'basic land' if match.group('basic') else match.group('type')
            found = C.parse_effect('Search your library for a %s card, reveal it, put it into your hand, then shuffle' % what)
            if found is None:
                return None
            effects = [found]
        return Move('hand', 'cycle', match.group('cost'), line, effects=tuple(effects))
    match = _WORDS.match(line)
    if match and _simple(match.group('cost')):
        return Move('graveyard', 'unearth' if match.group('word') == 'Unearth' else 'embalm', match.group('cost'), line, to='battlefield',
                    counters=int(match.group('word') == 'Eternalize'))
    head, colon, tail = line.partition(': ')
    if not colon or 'raveyard' not in line or '"' in line:
        return None
    paid = _cost(head)
    if paid is None:
        return None
    sentences, need = [], None
    for sentence in C._sentences(tail):
        if _TIMING.match(sentence):
            continue
        only = C._ONLY_IF.match(sentence)
        if only:
            need = C.read_need(only.group(1))
            if need is None:
                return None
            continue
        sentences.append(sentence)
    mana, costs, away = paid
    if len(sentences) == 1 and not away:
        back = _BACK.match(sentences[0].replace('~', 'this card'))
        if back:
            return Move('graveyard', 'back', mana, line, to='hand' if 'hand' in back.group('where') else 'battlefield', tapped=bool(back.group('tap')),
                        counters=C.number(back.group('n')) if back.group('n') else 0, costs=tuple(costs), need=need)
    if away:
        effects, unread = C.parse_sentences(sentences)
        if effects and not unread and not any(C.touches_self(effect) for effect in effects):
            return Move('graveyard', 'use', mana, line, costs=tuple(costs), effects=tuple(effects), need=need)
    return None


@lru_cache(maxsize=8192)
def moves(name, text):
    """As habilidades desta carta que o bot usa da mao ou do cemiterio."""
    if 'raveyard' not in (text or '') and 'cycl' not in (text or '').lower() and 'earth' not in text and 'mbalm' not in text and 'ternalize' not in text:
        return ()
    found, after = [], []
    for line in C.clean_text(text, name):
        bare = P.plain_line(line).rstrip('.')
        told = _ON_CYCLE.match(bare)
        if told:
            after.append(told.group('rest'))
            continue
        move = _read_line(bare)
        if move is not None:
            found.append(move)
    if after and any(move.kind == 'cycle' for move in found):
        extra = _after(after)
        found = [move if move.kind != 'cycle' or not extra else Move(**{**move.__dict__, 'effects': tuple(extra) + move.effects}) for move in found]
    return tuple(found)


def _after(rests):
    effects = []
    for rest in rests:
        told = P.tell(rest)
        if not told.effects:
            return None
        effects.extend(told.effects)
    return effects


@lru_cache(maxsize=8192)
def reads(line):
    """Esta linha e uma habilidade daqui?"""
    bare = P.plain_line((line or '').strip()).rstrip('.')
    told = _ON_CYCLE.match(bare)
    if told:
        return bool(_after([told.group('rest')]))
    return _read_line(bare) is not None


# ==================================================================== escolher e usar
def _mana_of(cost):
    return sum(int(symbol) if symbol.isdigit() else 1 for symbol in re.findall(r'\{([^}]+)\}', cost))


def _worth(turn, view, card, move, late):
    """Quanto vale usar agora, ja sem o custo; 0 ou menos: nao usa."""
    from .effects import card_wish, value_of
    from .brains import HOLD
    brain, lands = turn.brain, len(view.lands(turn.seat))
    if move.kind == 'cycle':
        if not late:
            return 0.0
        info = card.info
        idle = (info.is_land and (lands >= 7 or sum(1 for other in view.hand if other.info.is_land) >= 4)
                or not info.is_land and (not info.playable or info.cmc > lands + 2 or info.cmc <= 0))
        land_short = lands < 4 and not any(other.info.is_land for other in view.hand) and not info.is_land
        if info.instant_speed and info.playable and not land_short:
            return 0.0
        return 1.2 if (idle or land_short) and view.my.library_count > 3 else 0.0
    price = 0.0
    if move.costs:
        from .effects import cost_value
        price = cost_value(brain, view, move.costs[0])
        if price is None:
            return 0.0
    if move.kind == 'use':
        total = 0.0
        for effect in move.effects:
            gain = value_of(brain, view, effect, False)
            total += 0.0 if gain == HOLD else gain
        return total - price - 0.3
    gain = card_wish(view, card, 'hand' if move.to == 'hand' else 'battlefield')
    if move.kind == 'unearth':
        ready = view.phase == 'main1' and card.info.is_creature
        gain = 0.45 * max(0, card.info.power or 0) + sum(1.0 for _ in card.info.etb) if ready or card.info.etb else 0.0
    if move.to == 'hand':
        gain *= 0.6
    return gain - price - 0.15 * _mana_of(move.mana)


def step(turn, late):
    """Usa a melhor habilidade de fora do campo com a mana que sobrou. True se usou. late: ja e a segunda fase principal."""
    try:
        return _step(turn, late)
    except Exception:
        log.exception('bot da partida %s, assento %s: erro numa habilidade da mao ou do cemiterio', turn.game.id, turn.seat)
        return False


def _step(turn, late):
    from .effects import need_met
    from .mana import Wallet
    view = turn.view()
    skipped = set(turn.me.get('skip') or ())
    options, wallet = [], None
    for zone, cards in (('hand', view.hand), ('graveyard', view.graveyard)):
        for card in cards:
            for index, move in enumerate(moves(card.info.name, card.info.text)):
                key = 'off:%s:%d' % (card.id, index)
                if move.zone != zone or key in skipped or move.need and not need_met(view, move.need):
                    continue
                if move.kind in ('back', 'unearth', 'embalm') and not card.info.is_permanent and move.to == 'battlefield':
                    continue
                gain = _worth(turn, view, card, move, late)
                if gain <= 0 or turn.level == 'noob' and turn.rng.random() < 0.5:
                    continue
                if move.mana:
                    wallet = wallet or Wallet(turn.game, turn.gp, used=frozenset(turn.me.get('reserved') or ()))
                    if wallet.payable_cost(move.mana, card.name, keep_life=turn.keep_life) is None:
                        continue
                options.append((gain, key, card, move))
    if not options:
        return False
    _, key, card, move = max(options, key=lambda item: item[0])
    turn.skip(key)
    return _use(turn, view, card, move)


def _use(turn, view, card, move):
    from game.models import GameObject
    from . import seats as S
    from . import triggers
    from .effects import Applier, pump_perm
    from .mana import pay_cost
    applier = Applier(turn.game.id, turn.actor, turn.brain, card.name)
    applier.self_id = card.id
    if move.mana and not pay_cost(turn.actor, turn.game, move.mana, card.name, turn.keep_life, exclude=turn.me.get('reserved') or ()):
        return False
    for cost in move.costs:
        if not applier.pay(cost, False):
            return False
    if move.kind == 'cycle':
        triggers.discarded(turn.game.id, turn.seat, card)
        triggers.shout(turn.game.id, 'cycle', turn.seat, card.id)
        turn.actor.ok('move_card', {'object_id': card.id, 'zone': 'graveyard'})
        applier.run(move.effects, spell=False)
        verb = 'reciclou %s' % card.name
    elif move.kind == 'use':
        turn.actor.ok('move_card', {'object_id': card.id, 'zone': 'exile'})
        applier.self_id = ''
        applier.run(move.effects, spell=False)
        verb = 'usou %s do cemitério (foi para o exílio)' % card.name
    elif move.kind == 'embalm':
        ids = applier.make_tokens({'count': 1, 'name': card.name, 'type': card.info.type_line, 'power': '4' if move.counters else str(card.info.power or 0),
                                   'toughness': '4' if move.counters else str(card.info.toughness or 0), 'keywords': (), 'abilities': card.info.text or '', 'colors': 'B' if move.counters else 'W'})
        turn.actor.ok('move_card', {'object_id': card.id, 'zone': 'exile'})
        S.mark_fresh(turn.game.id, turn.seat, ids)
        verb = 'exilou %s do cemitério e criou uma ficha cópia dele' % card.name
    elif move.to == 'hand':
        turn.actor.ok('move_card', {'object_id': card.id, 'zone': 'hand'})
        verb = 'voltou %s do cemitério para a mão' % card.name
    else:
        applier.arrive(card, tapped=move.tapped)
        for _ in range(move.counters):
            turn.actor.ok('add_counter', {'object_id': card.id, 'counter_type': '+1/+1'})
        if move.kind == 'unearth':
            pump_perm(turn.game.id, card.id, view.turn, 0, 0, ('haste',))
            applier.schedule({'when': 'end', 'what': 'exile_self', 'ids': [card.id], 'amount': 0, 'strict': True})
        verb = 'voltou %s do cemitério ao campo' % card.name
    applier.show(card)
    parts = [part for part in applier.parts]
    turn.say('%s %s%s%s' % (turn.actor.nick, verb, ' (%s)' % move.mana if move.mana else '', ': ' + '; '.join(parts) if parts else ''), 'cast_spell',
             card=card.name, image=card.image, card_id=card.id, marks=applier.marks, todo=applier.todo)
    return True
