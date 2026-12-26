"""BOT: o que faz uma carta valer mais de uma vez.

  dobradores     "triggers an additional time" (Isshin, Panharmonicon, Teysa, Veyran, Delney): quantas vezes a mais
  multiplicador  fichas e marcadores a mais (Doubling Season, Mondrak, Hardened Scales), lidos por engine.assist.counters
  enesima vez    "the second time this ability has resolved this turn" (Omnath, Sephiroth)
  mais combate   "there is an additional combat phase" (Aurelia, Karlach, Aggravated Assault)
  outros lugares jogar do cemiterio (Muldrotha, Karador, Crucible) e do topo da biblioteca (Mystic Forge, Courser), Flashback

So entra a frase inteira conhecida; o que sobra continua em `unread`, para a pessoa.
"""
import re
from dataclasses import dataclass, replace
from functools import lru_cache

from . import cards as C

MOST_COMBATS = 5        # combates a mais por turno (trava)
MOST_TIMES = 8          # um gatilho dobrado vale no maximo isto


# ==================================================================== quem dobra gatilho
@dataclass(frozen=True)
class Echo:
    """Uma linha "triggers an additional time". kinds: o acontecimento; what: a carta dele; who: a permanente dona do gatilho."""
    kinds: tuple = ()
    what: tuple = ()         # alternativas (Filter)
    who: object = None       # Filter da permanente dona do gatilho
    another: bool = False    # quem dobra nao dobra a si mesmo
    chosen: bool = False     # do tipo escolhido
    host: bool = False       # a criatura equipada com esta carta
    self_or_gear: bool = False
    yours: bool = False      # a carta do acontecimento e do dono


_AGAIN = r'(?:that ability|it) triggers an additional time$'
_CAUSED = re.compile(r'^If (.+?) causes a triggered ability of a permanent you control to trigger, ' + _AGAIN, re.I)
_OWNED = re.compile(r'^If a triggered ability of (.+?) triggers, ' + _AGAIN, re.I)
_MOMENTS = (
    (re.compile(r'^(.+?) entering or leaving(?: the battlefield)?$', re.I), ('enters', 'leaves', 'dies')),
    (re.compile(r'^(.+?) entering(?: the battlefield)?$', re.I), ('enters',)),
    (re.compile(r'^(.+?) dying$', re.I), ('dies',)),
    (re.compile(r'^(.+?) attacking$', re.I), ('attacks',)),
    (re.compile(r'^(.+?) dealing combat damage to a player$', re.I), ('hit', 'combat_damage')),
)


_COLORLESS = C.Filter(not_colors=tuple('WUBRG'))


def _group(text):
    """'an artifact or creature', 'a legendary permanent or an artifact', 'a land or Bird' -> (Filters, e meu?)."""
    text = re.sub(r'^(?:an?|another) ', '', text.strip())
    yours = text.endswith(' you control')
    text = re.sub(r' you control$', '', text)
    found = []
    for part in re.split(r' or (?:an? |another )?', text):
        flt = (C.Filter() if part == 'permanent' else _COLORLESS if part == 'colorless permanent'
               else C.card_filter(re.sub(r' permanent$', '', part)))
        if flt is None:
            return (), yours
        found.append(flt)
    return tuple(found), yours


@lru_cache(maxsize=4096)
def echo_of(line):
    """A linha dobra gatilhos? -> Echo ou None."""
    line = C_plain(line)
    match = _CAUSED.match(line)
    if match:
        cause = match.group(1)
        if re.match(r'^you casting or copying an instant or sorcery spell$', cause, re.I):
            return Echo(('cast',), (C.Filter(types=('instant', 'sorcery')),), yours=True)
        if re.match(r'^a player drawing a card$', cause, re.I):
            return Echo(('draw',))
        for pattern, kinds in _MOMENTS:
            found = pattern.match(cause)
            if found:
                what, yours = _group(found.group(1))
                return Echo(kinds, what, yours=yours) if what else None
        return None
    match = _OWNED.match(line)
    if not match:
        return None
    who = re.sub(r'^a colorless spell you control or ', '', match.group(1))
    if who == 'equipped creature':
        return Echo(host=True)
    if re.match(r'^~ or an Equipment attached to it$', who):
        return Echo(self_or_gear=True)
    if not who.endswith(' you control') and ' you control ' not in who:
        return None
    another = who.startswith('another ') or ' another ' in who
    chosen = who.endswith(' you control of the chosen type')
    who = re.sub(r' of the chosen type$', '', who)
    small = re.match(r'^(.+ you control) with power (\d+) or less$', who)
    if small:
        who = small.group(1)
    what, _ = _group(who)
    if not what:
        return None
    if small:
        what = tuple(replace(flt, power_max=int(small.group(2))) for flt in what)
    return Echo(who=what, another=another, chosen=chosen)


def C_plain(line):
    from . import phrases
    line = phrases.plain_line((line or '').strip()).rstrip('.')
    return line


_WHILE_WORN = re.compile(r'^As long as ~ is equipped, (?=if a triggered ability of ~)', re.I)


@lru_cache(maxsize=4096)
def echoes_of(name, text):
    """((Echo, so equipada?), ...) da carta."""
    if 'additional time' not in (text or ''):
        return ()
    found = []
    for line in C.clean_text(text, name):
        worn = bool(_WHILE_WORN.match(line))
        if worn:
            line = _WHILE_WORN.sub('', line)
            line = line[:1].upper() + line[1:]
        echo = echo_of(line)
        if echo is not None:
            found.append((echo, worn))
    return tuple(found)


def _thing_passes(flt, thing):
    """Um Filter contra describe_thing(...) (so tipo, subtipo e cor)."""
    if not thing:
        return not (flt.types or flt.subtypes)
    types = {word.lower() for word in thing.get('types') or ()}
    if flt.types and not set(flt.types) & types:
        return False
    if any(word in types for word in flt.exclude):
        return False
    return not flt.subtypes or bool(set(flt.subtypes) & set(thing.get('subtypes') or ()))


def _wide(flt, perm):
    """A permanente passa? Com o poder e os tipos de agora."""
    if not C.card_matches(replace(flt, power_max=None), perm.info):
        return False
    return flt.power_max is None or (perm.is_creature and 'power' not in perm.unknown and perm.power <= flt.power_max)


def times(view, seat, source_id, event=None):
    """Quantas vezes o gatilho da permanente `source_id` (de `seat`) dispara com este acontecimento: 1 ou mais."""
    total = 1
    source = view.perm(source_id)
    chosen = None
    for perm in view.of(seat):
        if perm.face_down or 'additional time' not in (perm.info.text or ''):
            continue
        for echo, worn in echoes_of(perm.info.name, perm.info.text):
            gear = [item for item in view.of(seat) if 'Equipment' in item.info.subtypes and str(getattr(item, 'attached_to', None) or '') == perm.id]
            if worn and not gear:
                continue
            if echo.kinds:
                if not event or event.get('kind') not in echo.kinds:
                    continue
                if echo.yours and event.get('seat') != seat:
                    continue
                if echo.what and not any(_event_passes(view, flt, event) for flt in echo.what):
                    continue
            elif echo.host:
                if str(getattr(perm, 'attached_to', None) or '') != str(source_id):
                    continue
            elif echo.self_or_gear:
                if str(source_id) != perm.id and not any(item.id == str(source_id) for item in gear):
                    continue
            else:
                if source is None or echo.another and source.id == perm.id or not any(_wide(flt, source) for flt in echo.who):
                    continue
                if echo.chosen:
                    if chosen is None:
                        saved = ((view.state.get('seats') or {}).get(str(seat)) or {}).get('chosen')
                        chosen = saved if isinstance(saved, dict) else {}
                    word = chosen.get(perm.id)
                    if not word or str(word).lower() not in [item.lower() for item in source.info.subtypes]:
                        continue
            total += 1
    return min(total, MOST_TIMES)


def _event_passes(view, flt, event):
    if flt == C.Filter():
        return True
    if flt.legendary is not None:
        perm = view.perm(event.get('id'))
        return perm is not None and _wide(flt, perm)
    return _thing_passes(flt, event.get('thing'))


# ==================================================================== fichas e marcadores a mais
def token_times(view, seat, token):
    """Por quanto multiplicar as fichas que `seat` vai criar."""
    from engine.assist.counters import read_token_boosts
    total = 1
    words = ('%s %s' % (token.get('name') or '', token.get('type') or '')).lower()
    for perm in view.field:
        if perm.face_down or 'token' not in (perm.info.text or ''):
            continue
        for boost in read_token_boosts(perm.info.name, perm.info.type_line, perm.info.text):
            if boost.times and (boost.who == 'any' or boost.who == 'you' and perm.seat == seat or boost.who == 'opponents' and perm.seat != seat) \
                    and (not boost.kinds or any(word in words for word in boost.kinds)):
                total *= boost.times
    return min(total, 64)


def counter_amount(view, seat, target, kind, amount):
    """Quantos marcadores entram de verdade quando `seat` poe `amount` em `target`."""
    from engine.assist.counters import boosted, read_boosts
    if amount <= 0 or target is None:
        return amount
    hows = []
    for perm in view.field:
        if perm.face_down or 'counters' not in (perm.info.text or ''):
            continue
        for boost in read_boosts(perm.info.name, perm.info.type_line, perm.info.text):
            if not boost.aim or boost.counter and boost.counter != kind:
                continue
            if boost.by == 'you' and perm.seat != seat or boost.by == 'opponent' and perm.seat == seat:
                continue
            if _aimed(boost.aim, perm, target):
                hows.append(boost.how)
    if not hows:
        return amount
    found = boosted(amount, tuple(hows), bad=kind == '-1/-1')
    return amount if found is None else found


def _aimed(aim, perm, target):
    if aim.startswith('another ') and target.id == perm.id:
        return False
    text = re.sub(r'^(?:another )?target ', '', aim)
    if text.endswith(' you control'):
        if target.seat != perm.seat:
            return False
        text = text[:-len(' you control')]
    if text == 'permanent':
        return True
    return any(word.lower() in target.types or word in target.info.subtypes for word in re.split(r', or |, | or ', text))


def multiplies(line):
    """A linha e um multiplicador que o bot aplica? (para nao pedir a pessoa)"""
    from engine.assist.counters import read_boosts, read_token_boosts
    text = C_plain(line) + '.'
    return bool([boost for boost in read_token_boosts('~', 'Enchantment', text) if boost.times] or
                [boost for boost in read_boosts('~', 'Enchantment', text) if boost.aim])


# ==================================================================== "the second time this ability has resolved"
_ORDINALS = {'first': 1, 'second': 2, 'third': 3, 'fourth': 4, 'fifth': 5}
_IF_NTH = re.compile(r"^(?:Then )?if (?:this is|it's) the (first|second|third|fourth|fifth) time(?: this ability has resolved this turn)?, (.+?)( instead)?$", re.I)
_NTH_AFTER = re.compile(r'^(.+?) if this is the (first|second)(?: or (second|third))? time this ability has resolved this turn$', re.I)


def resolved_times(sentences):
    """Frases com "the Nth time this ability has resolved this turn" -> [(vezes, frases)], ou None.

    vezes: () = sempre; (2,) = so na segunda; (-2,) = em todas menos na segunda; (-1, -2) = nem na 1a nem na 2a."""
    if not any('time this ability has resolved this turn' in sentence for sentence in sentences):
        return None
    parts, seen = [], []
    for sentence in sentences:
        after = _NTH_AFTER.match(sentence)
        if after:
            when = tuple(_ORDINALS[word.lower()] for word in after.groups()[1:] if word)
            parts.append((when, [after.group(1)]))
            seen.extend(when)
            continue
        found = _IF_NTH.match(sentence)
        if found:
            when = _ORDINALS[found.group(1).lower()]
            if found.group(3):
                if len(parts) != 1 or parts[0][0]:
                    return None
                parts[0] = ((-when,), parts[0][1])
            parts.append(((when,), [found.group(2)]))
            seen.append(when)
            continue
        if sentence.lower().startswith('otherwise, ') and seen:
            parts.append((tuple(-one for one in seen), [sentence[len('otherwise, '):]]))
            continue
        if parts and parts[-1][0]:
            return None            # frase solta depois da condicional: nao da para saber de quem e
        if parts:
            parts[-1][1].append(sentence)
        else:
            parts.append(((), [sentence]))
    return parts


def right_time(when, count):
    if not when:
        return True
    return count in when if when[0] > 0 else -count not in when


# ==================================================================== mais combate
_MORE_COMBAT = (
    re.compile(r'^(?:and )?after this(?: main| combat)? phase, there (?:is|are) (an|two|three) additional combat phases?(?:,? followed by an additional main phase)?$', re.I),
    re.compile(r"^there(?:'s| is| are) (an|two|three) additional combat phases? after this(?: main| combat)? phase(?:,? followed by an additional main phase)?$", re.I),
)
_AT_THAT_COMBAT = re.compile(r'^at the beginning of (?:that|each) combat(?: this turn)?, untap all creatures (?:you control|that attacked this turn)$', re.I)
_FIGHTERS = re.compile(r'^untap (?:all|each) (?:attacking creatures?|creatures?(?: you control)? that attacked this turn)$', re.I)
_IN_ONE = re.compile(r'^(untap .+?),? and (after this(?: main| combat)? phase, there is .+)$', re.I)


def parse(text):
    """Uma frase de combate a mais -> Effect, ou None."""
    for pattern in _MORE_COMBAT:
        match = pattern.match(text)
        if match:
            return C.Effect('more_combat', amount={'an': 1, 'two': 2, 'three': 3}[match.group(1).lower()])
    if _AT_THAT_COMBAT.match(text):
        return C.Effect('more_combat', how='untap')
    if _FIGHTERS.match(text):
        return C.Effect('refresh')
    match = _IN_ONE.match(text)
    if match:
        second = parse(match.group(2))
        first = parse(match.group(1)) or C.parse_effect(match.group(1))
        if first is not None and second is not None:
            return C.Effect('extra', riders=[first, second])
    return None


_THEY_GAIN = re.compile(r'^(?:they|those creatures) gain (.+) until end of turn$', re.I)


def follow(sentence, last):
    """"They gain first strike until end of turn" depois de desvirar os atacantes. True se foi lida."""
    match = _THEY_GAIN.match(sentence)
    words = [word.strip() for word in re.split(r',? and |, ', match.group(1).lower())] if match else []
    if not words or not all(word in C.KEYWORD_NAMES for word in words):
        return False
    last.keywords = tuple(words)
    return True


# "a primeira vez no turno": o texto sem a condicao; triggers.Ready.first cuida dela
_FIRST_TIME = (
    re.compile(r"^(?:if it's the first combat phase of (?:the|your) turn), ", re.I),
    re.compile(r"^for the first time each turn, ", re.I),
)
_MAIN_ONLY = re.compile(r"^if it's your main phase, ", re.I)


def first_time(trigger):
    """(e so na primeira vez do turno?, o texto do efeito sem a condicao)."""
    text = trigger.effect_text
    first = bool(re.search(r' for the first time each turn,', trigger.text))
    for pattern in _FIRST_TIME:
        changed = pattern.sub('', text)
        if changed != text:
            first, text = True, changed
    text = _MAIN_ONLY.sub('', text)
    return first, text[:1].upper() + text[1:]


def next_combat(turn):
    """No comeco da segunda fase principal: se ha combate a mais, volta para ele. True se voltou."""
    left = int(turn.me.get('more_combat') or 0)
    done = int(turn.me.get('combats') or 0)
    if left < 1 or done >= MOST_COMBATS:
        return False
    if turn.me.get('wake_all'):
        tired = [perm.id for perm in turn.view().creatures(turn.seat) if perm.tapped]
        if tired:
            turn.actor.ok('bot_tap', {'object_ids': tired, 'tapped': False})
    phases = turn.me.get('phases') if isinstance(turn.me.get('phases'), dict) else {}
    turn.save(more_combat=left - 1, combats=done + 1, stage='combat',
              phases={**phases, 'done': [name for name in phases.get('done') or () if name != 'combat_begin']})
    turn.say('%s tem mais uma fase de combate' % turn.actor.nick)
    return True


class Repeats:
    """Aplicadores (mistura de families.Families)."""
    def do_more_combat(self, effect, spell):
        from . import seats as S
        view = self.view()
        if view.active_seat != self.seat:
            return

        def note(mine):
            if effect.how == 'untap':
                mine['wake_all'] = True
            else:
                mine['more_combat'] = min(MOST_COMBATS, int(mine.get('more_combat') or 0) + max(1, effect.amount))
        S.change_seat(self.game_id, self.seat, note)
        if effect.how != 'untap':
            self.parts.append('ganhou %s a mais' % ('uma fase de combate' if effect.amount < 2 else '%d fases de combate' % effect.amount))

    def do_refresh(self, effect, spell):
        view = self.view()
        ids = set((self.event or {}).get('attackers') or ()) | set(_mine(view).get('fought') or ())
        tired = [perm for perm in view.creatures(self.seat) if perm.tapped and perm.id in ids]
        self.last = [perm.id for perm in view.creatures(self.seat) if perm.id in ids]
        if tired:
            self.ok('bot_tap', {'object_ids': [perm.id for perm in tired], 'tapped': False})
            self.parts.append('desvirou %d atacante%s' % (len(tired), '' if len(tired) == 1 else 's'))
        if effect.keywords and self.last:
            from .effects import pump_many
            pump_many(self.game_id, self.last, view.turn, 0, 0, effect.keywords)
            self.parts.append('eles ganham %s até o fim do turno' % ' e '.join(C.KEYWORD_NAMES[word] for word in effect.keywords))

    def do_exert(self, effect, spell):
        from . import seats as S
        mine_id = str(self.self_id)
        S.change_seat(self.game_id, self.seat, lambda mine: mine.update(worn=sorted(set(mine.get('worn') or ()) | {mine_id})))
        self.parts.append('forçou o ataque (não desvira no próximo turno)')

    def do_nth(self, effect, spell):
        if right_time(effect.count, int((self.event or {}).get('resolved') or 1)):
            for part in effect.riders:
                self.one(part, False)


def _mine(view):
    return (view.state.get('seats') or {}).get(str(view.me)) or {}


def value(brain, view, effect):
    """Valor dos tipos daqui, ou None."""
    from .effects import value_of
    if effect.kind == 'more_combat':
        ready = set(_mine(view).get('fought') or ()) | set((view.__dict__.get('event') or {}).get('attackers') or ())
        return 0.45 * sum(max(0, perm.power) for perm in view.creatures(view.me) if perm.id in ready)
    if effect.kind == 'refresh':
        return 0.2
    if effect.kind == 'exert':
        return -0.8
    if effect.kind == 'nth':
        return 0.6 * max(0.0, sum(value_of(brain, view, part, False) for part in effect.riders))
    return None


# ==================================================================== magica copiada
_COPY_EACH = re.compile(r'^Whenever you cast an instant or sorcery spell that targets only ~, copy that spell for each other creature you control '
                        r'that the spell could target\. Each copy targets a different one of those creatures$', re.I)
_COPY_ONE = re.compile(r'^Whenever you cast (?P<first>your first |an )instant or sorcery spell(?P<each> each turn)?, copy (?:it|that spell)\.'
                       r'(?: You may choose new targets for the copy\.?)?(?P<once> This ability triggers only once each turn\.?)?$', re.I)
_ON_ONE_CREATURE = frozenset(['boost', 'pump', 'protect', 'grow', 'counters'])
_NO_TARGET = frozenset(['draw', 'scry', 'gain', 'tokens', 'exile_self'])


def fan(view, seat, effects):
    """(id de quem recebe a original, [ids das outras]) quando Zada copia esta magica para cada criatura; ('', []) se nao."""
    aimed = [effect for effect in effects if effect.kind in _ON_ONE_CREATURE and effect.on == 'target']
    if len(aimed) != 1 or aimed[0].take > 1 or any(effect.cost or effect.kind not in _NO_TARGET for effect in effects if effect is not aimed[0]):
        return '', []
    for perm in view.creatures(seat):
        if not perm.face_down and 'copy that spell for each other' in (perm.info.text or '') \
                and any(_COPY_EACH.match(C_plain(line)) for line in C.clean_text(perm.info.text, perm.info.name)):
            return perm.id, [other.id for other in view.creatures(seat) if other.id != perm.id]
    return '', []


@lru_cache(maxsize=4096)
def _copies_of(name, text):
    """(quantas linhas copiam sempre, quantas so a primeira do turno)."""
    always = first = 0
    if 'copy' in (text or ''):
        for line in C.clean_text(text, name):
            match = _COPY_ONE.match(C_plain(line))
            if match and bool(match.group('each')) == (match.group('first').strip().lower() == 'your first'):
                if match.group('each') or match.group('once'):
                    first += 1
                else:
                    always += 1
    return always, first


def copies(turn, view):
    """Quantas copias a instantanea ou o feitico que o bot conjura agora ganha das permanentes dele."""
    total, fresh_ones = 0, []
    spent = set(turn.me.get('copied') or ())
    for perm in view.of(turn.seat):
        if perm.face_down:
            continue
        always, first = _copies_of(perm.info.name, perm.info.text)
        total += always
        if first and perm.id not in spent:
            total += first
            fresh_ones.append(perm.id)
    if fresh_ones:
        turn.save(copied=sorted(spent | set(fresh_ones)))
    return min(total, 4)


def apply_spell(turn, view, card, effects):
    """Resolve a magica e as copias dela. Devolve o Applier, com o que tudo fez."""
    from .effects import Applier

    def one(focus=''):
        applier = Applier(turn.game.id, turn.actor, turn.brain, card.info.name)
        applier.self_id = card.id          # bot-cartas: "Exile ~" / "Shuffle ~ into its owner's library"
        applier.focus = focus
        return applier.run(effects)
    host, others = fan(view, turn.seat, effects)
    done = one(host)
    if done.failed:
        return done
    for focus in others[:20]:
        more = one(focus)
        done.marks.extend(more.marks)
    if others:
        done.parts.append('copiada para %s criatura%s' % ('mais %d' % len(others), '' if len(others) == 1 else 's'))
    free = [effect for effect in effects if not effect.cost]
    for _ in range(copies(turn, view) if not any(effect.kind == 'counter' for effect in free) else 0):
        more = Applier(turn.game.id, turn.actor, turn.brain, card.info.name)
        more.self_id = ''
        more.run([effect for effect in free if effect.kind not in ('exile_self', 'shuffle_self')])
        done.parts.append('cópia: %s' % ('; '.join(more.parts) or 'sem efeito'))
        done.marks.extend(more.marks)
        done.todo.extend(more.todo)
    return done


# ==================================================================== jogar de outros lugares
@dataclass(frozen=True)
class Leave:
    """Uma permissao de jogar do cemiterio ou do topo."""
    where: str                  # 'graveyard' | 'library'
    land: bool = False
    spells: tuple = ()          # Filters; vazio = nao conjura
    chosen: bool = False        # so do tipo escolhido
    once: str = ''              # '' sem limite | 'turn' uma vez por turno (terreno e magica a parte) | 'types' uma de cada tipo


_PLACES = {'your graveyard': 'graveyard', 'the top of your library': 'library'}
_PLAY = re.compile(
    r'^(?P<when>Once during each of your turns, |Once each turn, |During each of your turns, )?you may (?P<what>(?:play|cast) .+?) '
    r'from (?P<from>your graveyard|the top of your library)(?: this turn)?$', re.I)
_LOOK = re.compile(r'^You may look at the top card of your library any time$|^Play with the top card of your library revealed$', re.I)
_SELF_CAST = re.compile(r'^You may cast ~ from your graveyard(?: as long as (.+))?$', re.I)
_THIS_CARD = re.compile(r'\bthis card\b', re.I)


def _spells(text):
    """'artifact spells and colorless spells', 'a creature spell', 'Angel spells and Human spells' -> Filters, ou None."""
    text = re.sub(r'^cast ', '', text.strip(), flags=re.I)
    if text in ('spells', 'a spell'):
        return (C.Filter(),)
    limit = re.match(r'^(.+?) with (power|mana value) (\d+) or (greater|less)$', text)
    if limit:
        text = limit.group(1)
    found = []
    for part in re.split(r' and ', text):
        part = re.sub(r'^an? ', '', part)
        part = re.sub(r' spells?$', '', part)
        if part in ('permanent', 'spells', 'spell'):
            found.append(C.Filter(exclude=('instant', 'sorcery')) if part == 'permanent' else C.Filter())
            continue
        if part == 'colorless':
            found.append(_COLORLESS)
            continue
        if part == 'historic':
            found.extend([C.Filter(types=('artifact',)), C.Filter(legendary=True), C.Filter(subtypes=('Saga',))])
            continue
        flt = C.card_filter(part)
        if flt is None:
            return None
        found.append(flt)
    if limit:
        number, most = int(limit.group(3)), limit.group(4) == 'less'
        if limit.group(2) == 'mana value':
            found = [replace(flt, mv_max=number) if most else replace(flt, mv_min=number) for flt in found]
        elif most:
            found = [replace(flt, power_max=number) for flt in found]
        else:
            return None
    return tuple(found)


@lru_cache(maxsize=4096)
def leave_of(line):
    """A linha deixa jogar de outro lugar? -> Leave ou None."""
    match = _PLAY.match(C_plain(line))
    if not match:
        return None
    what, where = match.group('what'), _PLACES[match.group('from').lower()]
    when = (match.group('when') or '').lower()
    once = 'turn' if when else ''
    if re.match(r'^play a land and cast a permanent spell of each permanent type$', what, re.I):
        return Leave(where, True, (C.Filter(exclude=('instant', 'sorcery')),), once='types')
    if re.match(r'^play lands and cast spells$', what, re.I):
        return Leave(where, True, (C.Filter(),), once=once)
    if re.match(r'^play cards$', what, re.I):
        return Leave(where, True, (C.Filter(),), once=once)
    match = re.match(r'^play (?:a land|lands|historic lands)(?: (?:and|or) (cast .+))?$', what, re.I)
    if match:
        if 'historic lands' in what.lower():
            return None
        if not match.group(1):
            return Leave(where, True, once=once)
        spells = _spells(match.group(1))
        return Leave(where, True, spells, once=once) if spells else None
    if not what.lower().startswith('cast '):
        return None
    chosen = what.endswith(' of the chosen type')
    if chosen:
        what = what[:-len(' of the chosen type')]
    spells = _spells(what)
    return Leave(where, False, spells, chosen=chosen, once=once) if spells else None


@lru_cache(maxsize=4096)
def leaves_of(name, text):
    if 'from your graveyard' not in (text or '') and 'top of your library' not in (text or ''):
        return ()
    lines = C.clean_text(text, name)
    found = []
    for index, line in enumerate(lines):
        leave = leave_of(line)
        if leave is not None:
            found.append((index, leave))
    return tuple(found)


@lru_cache(maxsize=4096)
def comes_back(name, text):
    """'' nao volta sozinha; True = sempre; senao a condicao lida (Gravecrawler)."""
    if 'from your graveyard' not in (text or ''):
        return ''
    for line in C.clean_text(text, name):
        match = _SELF_CAST.match(_THIS_CARD.sub('~', C_plain(line)))
        if match:
            return True if not match.group(1) else C.read_need(match.group(1)) or ''
    return ''


_FLASHBACK = re.compile(r'^Flashback (?P<cost>(?:\{[^}]+\})+)$', re.M)


def flashback(info):
    """O custo de Flashback so de mana (sem X), ou ''."""
    match = _FLASHBACK.search(re.sub(r'\s*\([^()]*\)', '', info.text or ''))
    return match.group('cost') if match and '{X}' not in match.group('cost') else ''


def _used(turn):
    saved = turn.me.get('reach')
    return dict(saved.get('by') or {}) if isinstance(saved, dict) and saved.get('turn') == turn.game.turn_number else {}


PERMANENT_TYPES = ('creature', 'artifact', 'enchantment', 'planeswalker', 'battle', 'land')


def _slot(leave, card, used):
    """Que marca gastar para jogar esta carta por esta permissao; None se ja foi usada; '' se nao gasta."""
    if not leave.once:
        return ''
    if leave.once == 'types':
        return next((word for word in PERMANENT_TYPES if word in card.info.types and word not in used), None)
    key = 'any'
    return key if key not in used else None


def elsewhere(turn, view, lands):
    """[(carta, de onde, nome de quem deixa, marca, custo de flashback)] que o bot pode jogar de fora da mao agora.

    lands: True so os terrenos; False so as magicas."""
    from .effects import need_met
    from .view import library_cards
    used = _used(turn)
    found, taken = [], set()
    chosen = turn.me.get('chosen') or {}
    for perm in view.of(turn.seat):
        if perm.face_down:
            continue
        for index, leave in leaves_of(perm.info.name, perm.info.text):
            if lands and not leave.land or not lands and not leave.spells:
                continue
            pool = view.graveyard if leave.where == 'graveyard' else library_cards(view)[:1]
            gone = used.get('%s:%d' % (perm.id, index)) or ()
            for card in pool:
                if card.id in taken or card.info.is_land != lands:
                    continue
                if not lands:
                    if not any(C.card_matches(flt, card.info) for flt in leave.spells):
                        continue
                    if leave.chosen and str(chosen.get(perm.id) or '-').lower() not in [word.lower() for word in card.info.subtypes]:
                        continue
                slot = _slot(leave, card, gone)
                if slot is None:
                    continue
                taken.add(card.id)
                found.append(Reached(card, leave.where, perm.name, '%s:%d' % (perm.id, index) if slot else '', slot))
    if not lands:
        for card in view.graveyard:
            if card.id in taken:
                continue
            need = comes_back(card.info.name, card.info.text)
            if need and (need is True or need_met(view, need)):
                found.append(Reached(card, 'graveyard', card.name))
            elif not card.info.is_permanent and flashback(card.info):
                found.append(Reached(card, 'graveyard', 'Flashback', cost=flashback(card.info)))
    return found


@dataclass(frozen=True)
class Reached:
    card: object
    where: str
    by: str
    key: str = ''
    slot: str = ''
    cost: str = ''

    @property
    def note(self):
        place = 'do cemitério' if self.where == 'graveyard' else 'do topo da biblioteca'
        return ' %s (%s)' % (place, self.by) if self.by != self.card.name else ' ' + place


def spend(turn, reached):
    """Anota que a permissao foi usada neste turno."""
    if reached.key:
        by = _used(turn)
        by[reached.key] = list(by.get(reached.key) or ()) + [reached.slot]
        turn.save(reach={'turn': turn.game.turn_number, 'by': by})


def take(turn, reached):
    """A carta passa pela mao sem registro, para o Auto-Pay e as acoes da mesa a jogarem como sempre. Devolve como desfazer."""
    from game.models import GameObject
    rows = GameObject.objects.filter(game=turn.game, id=reached.card.id)
    before = rows.values('zone', 'zone_position').first()
    rows.update(zone='hand')
    return lambda: rows.filter(zone='hand').update(**before)


def _taxed(text):
    from realtime import pedidos          # antes do imposto: um importa o outro
    from realtime.imposto import is_tax_text
    return is_tax_text(text)


def handled(line):
    """As linhas que este modulo aplica (nao viram pedido para a pessoa)."""
    bare = (line or '').strip()
    if re.match(r'^Whenever (?:an opponent|a player|another player) (?:casts|draws) ', C_plain(bare)) and _taxed(bare):
        return True            # Rhystic Study, Smothering Tithe: a propria mesa pergunta (ou o bot paga)
    if _LOOK.match(bare.rstrip('.')) or _SELF_CAST.match(_THIS_CARD.sub('~', bare.rstrip('.'))):
        found = _SELF_CAST.match(_THIS_CARD.sub('~', bare.rstrip('.')))
        return not found or not found.group(1) or C.read_need(found.group(1)) is not None
    if 'additional time' in bare:
        worn = _WHILE_WORN.sub('', bare)
        return echo_of(worn[:1].upper() + worn[1:]) is not None
    if 'copy' in bare:
        text = C_plain(bare)
        return bool(_COPY_EACH.match(text)) or _copies_of('~', text) != (0, 0)
    if 'instead' in bare:
        return multiplies(bare)
    return leave_of(bare) is not None
