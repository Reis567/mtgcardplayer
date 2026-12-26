"""BOT: o que o bot faz com as proprias permanentes alem de conjurar.

    sagas        marcador de conhecimento ao entrar e no comeco da fase principal, o capitulo e o sacrificio no fim
    emprestadas  "~ has all activated abilities of creatures you control ..." (Marvin): vale tambem para o bot
    repetir      habilidade sem virar pode ser usada varias vezes no mesmo turno, enquanto valer a pena
"""
import re
from dataclasses import replace

from engine.assist.counters import saga_chapters

from . import cards as C

# ---------------------------------------------------------------- habilidades que se repetem
MOST_USES = 8
# So o que soma a cada vez. Proteger, dar uma palavra-chave ou virar criatura de novo nao muda nada.
_STACKS = frozenset(['damage', 'draw', 'draws', 'gain', 'gains', 'drain', 'drains', 'hurt', 'tokens', 'swarm', 'counters', 'grow', 'pump', 'boost',
                     'remove', 'tutor', 'regrow', 'recur', 'fetch', 'proliferate', 'amass', 'mark', 'edict', 'strip', 'dig'])


def repeats(ability):
    """Pode ser usada de novo neste turno? So quando cada uso custa alguma coisa que se gasta."""
    if ability.kind == 'loyalty' or ability.tap or ability.sac or ability.exile or 'once' in ability.text.lower():
        return False
    paid = bool(re.search(r'\{[^}0]+\}', ability.mana)) or bool(ability.remove) or bool(ability.costs) or bool(ability.life)
    return paid and any(effect.kind in _STACKS and (effect.kind not in ('pump', 'boost') or effect.power or effect.toughness) for effect in ability.effects)


# ---------------------------------------------------------------- habilidades emprestadas
_BORROWS = re.compile(r"~ has all activated abilities of (?:each |all )?(other )?creatures? (you control|your opponents control|on the battlefield)?"
                      r"( that don't have the same name as (?:~|this creature|it))?", re.I)
_LINES = {}


def _borrows(info):
    key = (info.name, info.text)
    if key not in _LINES:
        if len(_LINES) > 4000:
            _LINES.clear()
        found = None
        if 'all activated abilities of' in (info.text or ''):
            for line in C.clean_text(info.text, info.name):
                found = found or _BORROWS.search(re.sub(r'\bthis creature has\b', '~ has', line, flags=re.I))
        _LINES[key] = found
    return _LINES[key]


def lend(perms):
    """Da a cada carta do tipo Marvin as habilidades das criaturas de que ela copia (view.read_table)."""
    for perm in perms:
        if perm.face_down or 'all activated abilities of' not in (perm.info.text or ''):
            continue
        found = _borrows(perm.info)
        if not found:
            continue
        whose, extra = (found.group(2) or '').lower(), []
        for number, other in enumerate(sorted(perms, key=lambda item: item.id)):
            if other is perm or not other.is_creature or other.face_down or (found.group(3) and other.name == perm.name):
                continue
            if whose == 'you control' and other.seat != perm.seat or whose.startswith('your opp') and other.seat == perm.seat:
                continue
            for ability in other.info.abilities:
                if ability.kind != 'activated' or any(ability.text == mine.text and ability.cost_text == mine.cost_text for mine in extra):
                    continue
                extra.append(replace(ability, index=1000 + 40 * number + ability.index))
        if extra:
            perm.info = replace(perm.info, abilities=tuple(perm.info.abilities) + tuple(extra))


# ---------------------------------------------------------------- sagas
_CHAPTER = re.compile(r'^\s*(?:[IVX]+(?:\s*,\s*)?)+\s*[—-]\s*')


def chapters_of(info):
    return saga_chapters(info.name, info.type_line, info.text or '')


def is_saga(perm):
    return not perm.face_down and 'Saga' in perm.info.type_line and bool(chapters_of(perm.info))


def advance_saga(turn, perm):
    """Mais um marcador de conhecimento e o capitulo dele. Depois do ultimo, a Saga vai para o cemiterio."""
    from .effects import Applier
    chapters = chapters_of(perm.info)
    lore = int(perm.counters.get('lore') or 0) + 1
    turn.actor.ok('bot_tap', {'object_ids': [], 'counter': {'object_id': perm.id, 'type': 'lore', 'value': lore}})
    text = _CHAPTER.sub('', chapters.get(lore, ''))
    applier = Applier(turn.game.id, turn.actor, turn.brain, perm.name)
    applier.self_id = perm.id
    todo = []
    if text:
        found = C.read_text(text, perm.name)
        if found.ok:
            applier.run(found.effects, spell=False)
        else:
            todo = [text]
    told = '%s: %s, capítulo %d' % (turn.actor.nick, perm.name, lore)
    if applier.parts:
        told += ': ' + '; '.join(applier.parts)
    if lore >= max(chapters):
        still = turn.view().perm(perm.id)
        if still is not None and still.seat == turn.seat:
            turn.actor.ok('move_card', {'object_id': perm.id, 'zone': 'graveyard'})
            told += '. Último capítulo: foi para o cemitério'
    data = {'unread': todo} if todo else {}
    turn.say(told, card=perm.name, image=perm.image, card_id=perm.id, marks=applier.marks, todo=applier.todo, **data)


def step_sagas(turn):
    """No comeco da fase principal: um capitulo em cada Saga minha."""
    for perm in list(turn.view().of(turn.seat)):
        if is_saga(perm):
            advance_saga(turn, perm)


# ---------------------------------------------------------------- habilidade de virar no lugar do ataque
def instead_of_attack(brain, view, perm, ability):
    """Criatura que ataca chega virada na segunda fase. Se a habilidade de virar vale mais que o golpe dela, usa ja."""
    if ability.kind != 'activated' or not ability.tap or not perm.is_creature or not perm.can_attack:
        return False
    swing = sum(other.power for other in view.creatures(view.me) if other.can_attack)
    if any(swing >= other.life for other in view.opponents()):
        return False            # da para matar alguem: todo mundo ataca
    from .brains import Play
    return brain.ability_value(view, Play('ability', perm, ability=ability)) > 0.4 + 0.5 * perm.power


# ---------------------------------------------------------------- hideaway (a mesa guarda em game/hideaway.py)
_ABILITY_COST = re.compile(r'^((?:\{[^}]+\}|,|\s)+):\s*')


def _worth_hiding(turn, view, card):
    """Quanto vale jogar esta carta de graca mais tarde."""
    info = card.info
    if info.is_land:
        return 0.2
    if info.x_count or (not info.playable and not info.is_permanent):
        return 0.1 + 0.05 * info.cmc          # X seria 0, ou o bot nao sabe aplicar
    return turn.brain.cast_value(view, info, turn.seat)


def _library_cards(turn, objects):
    from .view import perm_of
    return [perm_of(obj, obj.card, {turn.gp.id: turn.seat}) for obj in objects]


def step_hideaway(turn):
    """Esconde o que falta esconder e joga a escondida quando a condicao se cumpre. True se fez algo."""
    from game import hideaway
    from game.models import GameObject
    view = turn.view()
    sources = [perm for perm in view.of(turn.seat) if not perm.face_down and 'ideaway' in (perm.info.text or '')
               and hideaway.amounts(perm.info.text)]
    done = {key for key in turn.me.get('hid') or ()}
    here = {perm.id for perm in sources}
    if done - here:
        done &= here
        turn.save(hid=sorted(done))
    for perm in sources:
        source = GameObject.objects.select_related('card').get(id=perm.id)
        if perm.id not in done:
            turn.save(hid=sorted(done | {perm.id}))
            for count in hideaway.amounts(perm.info.text):
                top = list(GameObject.objects.select_related('card').filter(
                    game=turn.game, owner=turn.gp, zone='library').order_by('zone_position', 'id')[:count])
                if not top:
                    break
                values = {card.id: _worth_hiding(turn, view, card) for card in _library_cards(turn, top)}
                chosen = max(top, key=lambda obj: values[str(obj.id)])
                hideaway.hide(turn.game, turn.gp, source, chosen, [obj for obj in top if obj is not chosen], rng=turn.rng)
                hideaway.note_hidden(turn.game, turn.gp, source, len(top))
            return True
        if _play_hidden(turn, view, perm, source):
            return True
    return False


def _play_hidden(turn, view, perm, source):
    from game import hideaway
    from .effects import Applier
    from .mana import pay_cost
    text = perm.info.text or ''
    if hideaway.goes_to_hand(text) or ('hide:' + perm.id) in (turn.me.get('skip') or ()):
        return False
    hidden = hideaway.hidden_by(turn.game, perm.id)
    if not hidden or hideaway.condition(turn.game, turn.gp, source, text) is not True:
        return False
    cost = _ABILITY_COST.match(hideaway.play_line(text))
    cards = {card.id: card for card in _library_cards(turn, hidden)}
    obj = max(hidden, key=lambda one: _worth_hiding(turn, view, cards[str(one.id)]))
    card = cards[str(obj.id)]
    info = card.info
    if info.is_land and turn.me.get('land'):
        return False                         # jogar um terreno gasta a vez de jogar terreno
    if not info.is_permanent and (not info.playable or info.x_count or turn.brain.spell_value(view, _effects(turn, view, info)) <= -50):
        return False
    paid = ''
    turn.skip('hide:' + perm.id)
    if cost:
        text_cost = cost.group(1)
        mana = ''.join(part for part in re.findall(r'\{[^}]+\}', text_cost) if part != '{T}')
        if '{T}' in text_cost and perm.tapped:
            return False
        if mana and not pay_cost(turn.actor, turn.game, mana, perm.name, turn.keep_life, exclude=[perm.id]):
            return False
        if '{T}' in text_cost:
            turn.actor.ok('bot_tap', {'object_ids': [perm.id], 'tapped': True})
        paid = ' pagou %s e' % mana if mana else ''
    obj.is_face_down = False
    obj.controller = turn.gp
    obj.save(update_fields=['is_face_down', 'controller'])
    applier = Applier(turn.game.id, turn.actor, turn.brain, info.name)
    applier.self_id = card.id
    if info.is_permanent or info.is_land:
        applier.arrive(card)
        if info.is_land:
            turn.save(land=True)
    else:
        turn.actor.ok('move_card', {'object_id': card.id, 'zone': 'graveyard'})
        applier.run(_effects(turn, view, info))
    hideaway.release(turn.game, perm.id, obj.id)
    told = '%s%s jogou de graça %s, escondida por %s' % (turn.actor.nick, paid, info.name, perm.name)
    turn.say(told + (': ' + '; '.join(applier.parts) if applier.parts else ''), 'cast_spell', card=info.name, image=card.image,
             card_id=card.id, marks=applier.marks, todo=applier.todo)
    return True


def _effects(turn, view, info):
    if not info.modes:
        return info.effects
    return max(info.modes, key=lambda effects: turn.brain.spell_value(view, effects))
