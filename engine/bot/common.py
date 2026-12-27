"""BOT: regras que se repetem em muitas cartas e nao cabiam nos outros modulos.

    historico     o que ja aconteceu no turno ("if a creature died this turn", "if no spells were cast last turn")
    manutencao    echo, manutencao cumulativa, desvanecer, "sacrifice ~ unless you pay {2}"
    a mais        kicker, offspring, squad e buyback: pagos com a mana que sobrou depois de conjurar
    outro custo   overload ("each" no lugar de "target")
    uma vez so    renown
    mesa          turno extra, neblina, "doesn't untap during its controller's next untap step", tomar pela aura,
                  "when you control no Islands, sacrifice ~", "skip your draw step", "opponents can't cast spells during your turn"

O historico vive na memoria do processo: a partida toda roda num processo so, e perde-lo num reinicio so faz um gatilho
condicional nao acontecer naquele turno.
"""
import logging
import re
from collections import Counter
from dataclasses import replace
from functools import lru_cache

from . import cards as C
from . import phrases as P
from . import seats as S
from . import view as V

log = logging.getLogger('engine.bot')
E = C.Effect
F = C.Filter

# ==================================================================== o que ja aconteceu no turno
_LOG = {}               # partida -> {turno: Counter((o que, assento ou None))}
_KICKED = {}            # partida -> cartas conjuradas com o custo a mais
_PERMANENT = ('creature', 'artifact', 'enchantment', 'planeswalker', 'land', 'battle')


def _types(event):
    return [str(item).lower() for item in (event.get('thing') or {}).get('types') or ()]


def note(game_id, turn, events):
    """Guarda no historico os acontecimentos que as condicoes das cartas perguntam."""
    if not events or turn is None:
        return
    if len(_LOG) > 200:
        _LOG.clear()
    turns = _LOG.setdefault(str(game_id), {})
    book = turns.setdefault(int(turn), Counter())
    for old in [key for key in turns if key < int(turn) - 1]:
        turns.pop(old)
    for event in events:
        kind, seat = event.get('kind'), event.get('seat')
        many = [(kind, 1)]
        if kind in ('gain_life', 'lose_life'):
            many = [(kind, int(event.get('amount') or 0))]
        elif kind == 'draw':
            many = [(kind, int(event.get('count') or 1))]
        elif kind == 'cast':
            types = _types(event)
            many.append(('cast noncreature', int('creature' not in types)))
            many.append(('cast spell', int('instant' in types or 'sorcery' in types)))
            many.append(('cast artifact', int('artifact' in types)))
        elif kind == 'leaves':
            many.append(('sacrificed', int(event.get('by') is not None and event.get('by') == seat)))
            many.append(('descended', int(event.get('to') == 'graveyard' and not (event.get('thing') or {}).get('is_token'))))
        elif kind == 'discard':
            many.append(('descended', int(bool(set(_types(event)) & set(_PERMANENT)))))
        elif kind == 'enters':
            many.append(('entered land', int('land' in _types(event))))
            many.append(('entered artifact', int('artifact' in _types(event))))
            many.append(('entered creature', int('creature' in _types(event))))
        for what, amount in many:
            if amount:
                book[(what, seat)] += amount
                book[(what, None)] += amount


def happened(game_id, turn, what, seat=None):
    return ((_LOG.get(str(game_id)) or {}).get(int(turn)) or {}).get((what, seat), 0)


def _logged(view, seat, arg):
    """arg = (o que, 'you' | 'any' | 'opp' | 'one', 'now' | 'last')."""
    what, whose, when = arg
    turn = view.turn - (when == 'last')
    if whose == 'you':
        return happened(view.game.id, turn, what, seat)
    if whose == 'any':
        return happened(view.game.id, turn, what)
    amounts = [happened(view.game.id, turn, what, other) for other in view.seats if whose == 'one' or other != seat]
    return max(amounts, default=0)


def mark_kicked(game_id, object_id, times=1):
    if len(_KICKED) > 200:
        _KICKED.clear()
    _KICKED.setdefault(str(game_id), {})[str(object_id)] = times


def _own(view):
    return str(getattr(view, 'own_id', '') or view.source_id or '')


def _was_cast(view, seat, arg):
    from .motors import was_cast
    return int(was_cast(view.game.id, view.turn, _own(view)))


def _tapped(view, seat, arg):
    perm = view.perm(_own(view))
    return int(perm is not None and bool(perm.tapped))


V._NEW_COUNTS.update({
    'log': _logged,
    'kicked': lambda view, seat, arg: (_KICKED.get(str(view.game.id)) or {}).get(_own(view), 0),
    'was cast': _was_cast,
    'i am tapped': _tapped,
})

_HOW_MANY = r'(?:an?|another|one or more|(?P<n>two|three|four|five|six|seven|\d+) or more)'
_HISTORY = (
    (r'(?:a|another) creature died this turn', ('died', 'any', 'now'), 1),
    (_HOW_MANY + r' creatures? died this turn', ('died', 'any', 'now'), None),
    (r'a creature (?:you controlled died|died under your control) this turn', ('died', 'you', 'now'), 1),
    (r'you gained life this turn', ('gain_life', 'you', 'now'), 1),
    (r'you(?:\'ve)? gained (?P<n>\d+) or more life this turn', ('gain_life', 'you', 'now'), None),
    (r'you lost life this turn', ('lose_life', 'you', 'now'), 1),
    (r'an opponent (?:lost life|was dealt damage) this turn', ('lose_life', 'opp', 'now'), 1),
    (r'an opponent lost (?P<n>\d+) or more life this turn', ('lose_life', 'opp', 'now'), None),
    (r'you attacked(?: with a creature)? this turn', ('attacks', 'you', 'now'), 1),
    (r'you attacked with ' + _HOW_MANY + r' creatures this turn', ('attacks', 'you', 'now'), None),
    (r"you(?:'ve)? cast a noncreature spell this turn", ('cast noncreature', 'you', 'now'), 1),
    (r"you(?:'ve)? cast an instant or sorcery spell this turn", ('cast spell', 'you', 'now'), 1),
    (r"you(?:'ve)? cast (?P<n>two|three|four) or more (?:instant and/or sorcery|instant and sorcery) spells this turn", ('cast spell', 'you', 'now'), None),
    (r"you(?:'ve)? cast (?P<n>two|three|four) or more spells this turn", ('cast', 'you', 'now'), None),
    (r"you(?:'ve)? cast another spell this turn", ('cast', 'you', 'now'), 2),
    (r'(?:a player|an opponent|you) cast two or more spells last turn', ('cast', 'one', 'last'), 2),
    (r'(?:a permanent (?:you controlled )?left the battlefield(?: under your control)?|a permanent left the battlefield under your control) this turn', ('leaves', 'you', 'now'), 1),
    (r'you descended this turn', ('descended', 'you', 'now'), 1),
    (r"you(?:'ve)? discarded a card this turn", ('discard', 'you', 'now'), 1),
    (r"you(?:'ve)? sacrificed (?:a|another) permanent this turn", ('sacrificed', 'you', 'now'), 1),
    (r"you(?:'ve)? drawn (?P<n>two|three|four) or more cards this turn", ('draw', 'you', 'now'), None),
    (r'(?:you had an?(?:other)? (?P<what>land|artifact|creature) enter(?: the battlefield under your control)?|an? (?P<what2>land|artifact|creature) entered(?: the battlefield)? under your control) this turn',
     None, 1),
)
_HISTORY = tuple((re.compile('^' + pattern + '$', re.I), arg, least) for pattern, arg, least in _HISTORY)


def need(text):
    """Condicao sobre o que ja aconteceu (ou sobre a propria carta) -> o mesmo formato de phrases.need, ou None."""
    text = text.strip()
    low = text.lower()
    if low == 'no spells were cast last turn':
        return ('at most', ('log', ('cast', 'any', 'last'), 0), 0)
    if low in ("you have the city's blessing", 'you control ten or more permanents'):
        return ('at least', ('perms', F(controller='you'), 0), 10)
    if low in ('it was kicked', '~ was kicked', 'he was kicked', 'she was kicked', 'they were kicked'):
        return ('at least', ('kicked', '', 0), 1)
    if low in ('you cast it', 'you cast it from your hand', 'you cast ~'):
        return ('at least', ('was cast', '', 0), 1)
    if low in ('~ is tapped', 'it is tapped', "it's tapped"):
        return ('at least', ('i am tapped', '', 0), 1)
    if low in ('~ is untapped', 'it is untapped', "it's untapped"):
        return ('at most', ('i am tapped', '', 0), 0)
    for pattern, arg, least in _HISTORY:
        match = pattern.match(text)
        if match:
            groups = match.groupdict()
            if arg is None:
                arg = ('entered ' + (groups['what'] or groups['what2']).lower(), 'you', 'now')
            return ('at least', ('log', arg, 0), least or C.number(groups.get('n')) or 1)
    return None


# ==================================================================== leitura
_MANA = r'((?:\{[^}]+\})+)'
_KEEP = re.compile(r'^sacrifice ~ unless you (?P<what>.+)$', re.I)
_FREEZE = re.compile(r"^(?:(?:then )?(?:that|those) (?:creatures?|permanents?|artifacts?|lands?)|it|they|each of them) (?:doesn't|don't) untap during (?:its controller's|their controller's|their controllers'|its controllers') "
                     r"next untap steps?$", re.I)
_STUN = re.compile(r'^put (?:a|two|three) stun counters? on (?:it|that creature|that permanent|each of them|each of those creatures|them)$', re.I)
_AGAIN = re.compile(r'^(?:take an extra turn after this one|target player takes an extra turn after this one|you take an extra turn after this one)$', re.I)
_FOG = re.compile(r'^prevent all combat damage that would be dealt (?:this turn|to you this turn|to you and creatures you control this turn|this turn by creatures)$', re.I)
_FOG_BY = re.compile(r'^prevent all combat damage that would be dealt this turn by (?:creatures your opponents control|attacking creatures)$', re.I)


def parse(text):
    """Uma frase daqui -> Effect, ou None."""
    text = text.strip()
    match = re.match(r'^echo ' + _MANA + '$', text, re.I)
    if match:
        return E('keep', how=match.group(1), to='once', on='self')
    match = re.match(r'^age ' + _MANA + '$', text, re.I)
    if match:
        return E('keep', how=match.group(1), to='age', on='self')
    match = _KEEP.match(text)
    if match:
        what = match.group('what')
        paid = re.match('^pay ' + _MANA + '$', what)
        if paid and not re.search(r'\{(?:X|E|S)\}', paid.group(1)):
            return E('keep', how=paid.group(1), on='self')
        cost = C._cost_option(what)
        if cost is None or cost.kind == 'pay':
            return None
        cost.cost = True
        return E('keep', on='self', riders=[cost])
    if text.lower() == 'fade':
        return E('fade', on='self')
    match = re.match(r'^renown (\d+)$', text, re.I)
    if match:
        return E('renown', amount=int(match.group(1)), on='self')
    if _AGAIN.match(text):
        return E('again', amount=1)
    if _FOG.match(text) or _FOG_BY.match(text):
        return E('fog')
    match = re.match(r'^each player discards ' + C._NUM + r' cards?$', text, re.I)
    if match and C.number(match.group(1)):
        n = C.number(match.group(1))
        return E('group', riders=[E('discard', amount=n), E('strip', amount=n, who='each_opp')])
    match = re.match(r'^manifest the top card of your library$', text, re.I)
    if match:
        return E('disguise', amount=1)
    match = re.match(r'^double (?:~\'s|its|target creature you control\'s) power until end of turn$', text, re.I)
    if match:
        return E('bulk', on='target' if 'target' in text.lower() else 'self')
    return None


def follow(sentence, effects):
    """"That creature doesn't untap during its controller's next untap step", depois de um efeito que virou alguem. True se foi lida."""
    if effects and effects[-1].kind == 'tap' and effects[-1].on != 'self' and not effects[-1].cost and (_FREEZE.match(sentence) or _STUN.match(sentence)):
        effects.append(E('freeze', about='last'))
        return True
    return False


_SPLIT_STUN = re.compile(r'\b(tap (?:up to (?:one|two|three) )?(?:other )?(?:another )?target [^.\n]+?) and put a stun counter on (it|each of them|them)\b', re.I)


# Palavras-chave que valem pelo texto do lembrete (phrases.spell_out)
def _many(n, thing):
    return 'a %s' % thing if n == 1 else '%d %ss' % (n, thing)


SPELLED = (
    (re.compile(r'^Echo ((?:\{[^}]+\})+)$', re.I), lambda cost: 'At the beginning of your upkeep, echo %s.' % cost),
    (re.compile(r'^Cumulative upkeep ((?:\{[^}]+\})+)$', re.I), lambda cost: 'At the beginning of your upkeep, age %s.' % cost),
    (re.compile(r'^Fading (\d+)$', re.I), lambda n: '~ enters with %s on it.\nAt the beginning of your upkeep, fade.' % _many(int(n), 'fade counter')),
    (re.compile(r'^Bloodthirst (\d+)$', re.I), lambda n: '~ enters with %s on it if an opponent was dealt damage this turn.' % _many(int(n), '+1/+1 counter')),
    (re.compile(r'^Renown (\d+)$', re.I), lambda n: 'Whenever ~ deals combat damage to a player, renown %s.' % n),
    (re.compile(r'^Soulshift (\d+)$', re.I), lambda n: 'When ~ dies, you may return target Spirit card with mana value %s or less from your graveyard to your hand.' % n),
    (re.compile(r'^Backup (\d+)$', re.I), lambda n: 'When ~ enters, put %s on ~.' % _many(int(n), '+1/+1 counter')),      # ela mesma e sempre um alvo permitido
    (re.compile(r'^Graft (\d+)$', re.I), lambda n: '~ enters with %s on it.' % _many(int(n), '+1/+1 counter')),              # passar os marcadores e opcional
    (re.compile(r'^Mobilize (\d+)$', re.I), lambda n: 'Whenever ~ attacks, create %s that %s tapped and attacking. Sacrifice %s at the beginning of the next end step.' % (
        _many(int(n), '1/1 red Warrior creature token'), 'is' if n == '1' else 'are', 'it' if n == '1' else 'them')),
    (re.compile(r'^(?:Daybound)$', re.I), lambda: 'At the beginning of each upkeep, if no spells were cast last turn, transform ~.'),
    (re.compile(r'^(?:Nightbound)$', re.I), lambda: 'At the beginning of each upkeep, if a player cast two or more spells last turn, transform ~.'),
)
WORTH_SPELLING = r'echo|cumulative upkeep|fading|bloodthirst|renown|soulshift|backup|graft|mobilize|daybound|nightbound'

_BROAD = re.compile(r'^Enchant (?:permanent|nonland permanent|artifact or creature|creature or artifact|creature or Vehicle|creature or planeswalker|creature or land'
                    r'|artifact, creature, or planeswalker|creature, planeswalker, or Vehicle|creature or enchantment)(?P<you> you control)?$', re.M)
REWRITE = (
    # A aura que pode ir em mais de um tipo o bot poe sempre numa criatura
    (re.compile(r'^Enchant (?:permanent|nonland permanent)(?P<you> you control)?$(?P<rest>[\s\S]+)', re.M),
     lambda m: 'Enchant creature%s%s' % (m['you'] or '', m['rest'].replace('nchanted permanent', 'nchanted creature'))),
    (_BROAD, lambda m: 'Enchant creature' + (m['you'] or '')),
    # "It has "Sacrifice this token: Add {C}."" depois da ficha: a mesma ficha, com o texto junto
    (re.compile(r'(creature tokens?)\. (?:It has|They have) "([^"\n]+)"'), r'\1 with "\2"'),
    (re.compile(r'^If (?P<who>[^\n,.]+?) was kicked, (?:it|he|she|they) enters? with (?P<what>[^\n.]+? counters?) on (?:it|him|her|them)\.', re.M),
     r'\g<who> enters with \g<what> on it if it was kicked.'),
    (_SPLIT_STUN, lambda m: "%s. %s untap during %s next untap step" % (m[1], "It doesn't" if m[2] == 'it' else "Those creatures don't",
                                                                       "its controller's" if m[2] == 'it' else "their controllers'")),
)
WORTH = r'|^Enchant (?:nonland )?permanent|^Enchant [a-z, ]+ or [A-Za-z]+(?: you control)?$|creature tokens?\. (?:It has|They have) "|was kicked, (?:it|he|she|they) enters?|and put a stun counter on'


_COLOR = r'(?:white|blue|black|red|green)'
_TWO_COLORS = re.compile(r'\b(%s) or (%s) (?=(?:[a-z]+ )?(?:creatures?|permanents?|artifacts?|enchantments?|planeswalkers?|spells?)\b)' % (_COLOR, _COLOR))


def join_colors(text):
    """"white or blue creature" -> "white/blue creature": uma palavra so para phrases._piece."""
    return _TWO_COLORS.sub(r'\1/\2 ', text)


# ==================================================================== linhas que este modulo aplica, ou que o bot pode deixar de usar
_NO_LAND = re.compile(r'^When you control no (?P<what>.+?), sacrifice ~$', re.I)
_SKIP_DRAW = re.compile(r'^Skip your draw step$', re.I)
_SILENCE = re.compile(r"^(?:Your opponents can't cast spells during your turn|During your turn, your opponents can't cast spells(?: or activate abilities of artifacts, creatures, or enchantments)?)$", re.I)
_LEAVE_OUT = re.compile(
    r"^(?:Warp|Sneak|Mayhem|Web-slinging|Impending|Craft|Enlist|Amplify|Dredge|Recover|Prowl|Devour|Teamwork|Provoke|Splice onto|Boast|Harmonize|Escape|Foretell|Disturb)\b[^:]*$"
    r"|^Equip [A-Z][a-z]+(?: creature)? (?:\{[^}]+\})+$|^~ escapes with .+$|^When ~ is turned face up, .+$|^~ can block (?:an additional creature|any number of creatures)(?: each combat)?$"
    r"|^(?:You may pay|If .+, you may pay) [^.]+ rather than pay (?:this spell's|~'s) mana cost$|^You may .+ rather than pay this spell's mana cost$"
    r"|^You may cast this spell as though it had flash\b.*$|^You may exert ~ as it attacks$|^Ascend$|^You may choose to block .+$", re.I)
_OPTIONAL_COST = re.compile(r'^(?:Kicker|Offspring|Squad|Buyback|Overload)\b')


def handled(line):
    bare = (line or '').strip().rstrip('.')
    if _LEAVE_OUT.match(bare) or _OPTIONAL_COST.match(bare) or _SKIP_DRAW.match(bare) or _SILENCE.match(bare):
        return True
    match = _NO_LAND.match(bare)
    if match:
        return P.group(match.group('what')) is not None
    if bare == 'You control enchanted creature':
        return True
    return _elsewhere(bare + '.')


@lru_cache(maxsize=8192)
def _elsewhere(line):
    """Linhas que o Auto-Pay ou engine/bonus.py ja aplicam sozinhos."""
    from engine import bonus
    from engine.assist import sources
    return sources.read_mana_bonus(line) is not None or bool(sources._GRANT_LANDS_ANY.match(line)) or bool(bonus._DEVOTION_GOD.match(line.rstrip('.')))


def dawn(turn, view):
    """O que se confere a cada passo da vez do bot: "When you control no Islands, sacrifice ~". True se mexeu."""
    for perm in view.of(turn.seat):
        if perm.face_down or 'When you control no ' not in (perm.info.text or ''):
            continue
        for line in C.clean_text(perm.info.text, perm.info.name):
            match = _NO_LAND.match(line.rstrip('.'))
            flt = P.group(match.group('what')) if match else None
            if flt is None or any(V.filter_match(replace(flt, controller='you'), other, turn.seat) for other in view.of(turn.seat)):
                continue
            from . import triggers
            triggers.sacrificed(turn.game.id, perm.id)
            turn.actor.ok('move_card', {'object_id': perm.id, 'zone': 'command' if perm.is_commander else 'graveyard'})
            turn.say('%s sacrificou %s: não controla mais %s' % (turn.actor.nick, perm.name, match.group('what')), card=perm.name, image=perm.image)
            return True
    return False


def skips_draw(view, seat):
    return any(not perm.face_down and re.search(r'^Skip your draw step\.', perm.info.text or '', re.M) for perm in view.of(seat))


def silenced(view, seat):
    """E a vez de `seat` e uma permanente dele nao deixa os outros conjurarem?"""
    return view.active_seat == seat and any(
        not perm.face_down and any(_SILENCE.match(line.strip().rstrip('.')) for line in (perm.info.text or '').split('\n') if "can't cast" in line)
        for perm in view.of(seat))


# ==================================================================== custos a mais (com a mana que sobrou)
_EXTRA = re.compile(r'^(?P<word>Kicker|Offspring|Squad|Buyback|Overload) (?P<cost>(?:\{[^}]+\})+)$', re.M)


@lru_cache(maxsize=4096)
def extra_cost(text, word):
    """O custo a mais desta palavra-chave (so de mana, sem X), ou ''."""
    if word not in (text or ''):
        return ''
    for match in _EXTRA.finditer(re.sub(r'\s*\([^()]*\)', '', text)):
        if match.group('word') == word and '{X}' not in match.group('cost'):
            return match.group('cost')
    return ''


_IF_KICKED = re.compile(r'^(?:then )?if (?:this spell|~|it) was kicked, (?P<rest>.+)$', re.I)


@lru_cache(maxsize=2048)
def _kicked_effects(name, type_line, text):
    """Os efeitos de uma magica com o reforco pago, ou None se o texto reforcado nao e lido inteiro."""
    from . import families
    sentences = []
    for line in C.clean_text(text, name):
        if C._OPTIONAL_LINE.match(line):
            continue
        for sentence in C._sentences(P.plain_line(line)):
            match = _IF_KICKED.match(sentence)
            if not match:
                sentences.append(sentence)
                continue
            rest = match.group('rest')
            instead = re.sub(r'^instead |,? instead$|\binstead ', '', rest)
            if instead != rest:
                if not sentences:
                    return None
                sentences.pop()
            sentences.append(re.sub(r'^it deals', '~ deals', instead)[:1].upper() + re.sub(r'^it deals', '~ deals', instead)[1:])
    if any('kicked' in sentence for sentence in sentences):
        return None
    effects, unread = families.settle(sentences)
    return tuple(effects) if effects and not unread and not any(effect.kind == 'left' for effect in effects) else None


def kicked(info):
    """(custo, efeitos) da magica reforcada, ou None."""
    price = extra_cost(info.text, 'Kicker')
    if not price or info.is_permanent or info.modes or info.x_count or 'kicked' not in info.text:
        return None
    effects = _kicked_effects(info.name, info.type_line, info.text)
    return (price, list(effects)) if effects else None


def pay_extra(turn, card, price):
    from .mana import pay_cost
    return pay_cost(turn.actor, turn.game, price, card.name, turn.keep_life, exclude=[card.id, *(turn.me.get('reserved') or ())])


def boost_spell(turn, view, card, effects):
    """Na hora de resolver: paga o reforco se ele vale e a mana sobrou. Devolve (efeitos, nota)."""
    found = kicked(card.info)
    if found is None or turn.brain.spell_value(view, found[1]) <= turn.brain.spell_value(view, effects) or not pay_extra(turn, card, found[0]):
        return effects, ''
    return found[1], ' com reforço (%s)' % found[0]


def buy_back(turn, card):
    """Buyback pago: a carta volta para a mao em vez do cemiterio."""
    price = extra_cost(card.info.text, 'Buyback')
    return bool(price) and pay_extra(turn, card, price)


def kick_permanent(turn, card, parts):
    """Kicker de permanente: pago antes do "ao entrar" (a condicao "if it was kicked" confere depois)."""
    price = extra_cost(card.info.text, 'Kicker')
    if price and 'kicked' in (card.info.text or '') and not card.info.multikick and pay_extra(turn, card, price):
        mark_kicked(turn.game.id, card.id)
        parts.append('pagou o reforço %s' % price)


def breed(turn, card, parts):
    """Offspring (uma copia 1/1) e Squad (uma copia por vez que pagou), depois de a criatura entrar."""
    for word, most in (('Offspring', 1), ('Squad', 5)):
        price = extra_cost(card.info.text, word)
        times = 0
        while price and times < most and pay_extra(turn, card, price):
            times += 1
        if not times:
            continue
        result = turn.actor.ok('copy_object', {'object_id': card.id, 'count': times})
        ids = [str(item) for item in result.get('token_ids') or result.get('created') or ()]
        S.mark_fresh(turn.game.id, turn.seat, ids)
        if word == 'Offspring' and ids:
            from game.models import GameObject
            GameObject.objects.filter(game=turn.game, id__in=ids).update(token_power='1', token_toughness='1')
        parts.append('pagou %s %s: %d cópia%s' % (word, price, times, '' if times == 1 else 's'))


@lru_cache(maxsize=2048)
def overloaded(name, type_line, text):
    """A carta com Overload pago: (custo, CardInfo com "each" no lugar de "target"), ou None."""
    price = extra_cost(text, 'Overload')
    if not price:
        return None
    lines = [line for line in re.sub(r'\s*\([^()]*\)', '', text).split('\n') if not line.startswith('Overload')]
    wide = re.sub(r'\btarget\b', 'each', '\n'.join(lines))
    # "Return each nonland permanent you don't control to its owner's hand" -> "all ... permanents ... their owners' hands"
    wide = re.sub(r"\bReturn each ([^.\n]+?)(permanent|creature|artifact|enchantment)\b([^.\n]*?) to its owner's hand", r"Return all \1\2s\3 to their owners' hands", wide)
    info = C.read(name, type_line, wide)
    return (price, tuple(info.effects)) if info.effects and not info.unread else None


# ==================================================================== turno extra, neblina, congelar, tomar pela aura
def again(game_id, seat):
    from realtime.consumers import update_table

    def change(table):
        table['extra_turns'] = (list(table.get('extra_turns') or []) + [seat])[-10:]
    update_table(game_id, change)


def next_seat(game, alive):
    """Na passagem de turno: o assento que tem um turno a mais guardado (tirado da lista), ou None."""
    waiting = (game.table_state or {}).get('extra_turns')
    if not waiting:
        return None
    from realtime.consumers import update_table
    seat = waiting[-1]

    def change(table):
        table['extra_turns'] = list(table.get('extra_turns') or [])[:-1]
    update_table(game.id, change)
    return seat if seat in alive else None


def take_by_aura(turn, aura_id, target):
    """"You control enchanted creature": muda de dono enquanto a aura durar."""
    turn.actor.ok('move_card', {'object_id': target.id, 'zone': 'battlefield', 'target_seat': turn.seat})
    turn.actor.ok('attach', {'object_id': aura_id, 'target_id': target.id})
    S.mark_fresh(turn.game.id, turn.seat, [target.id])
    S.change_seat(turn.game.id, turn.seat, lambda mine: mine.update(taken={**(mine.get('taken') or {}), str(aura_id): [str(target.id), target.seat]}))


def give_back(game, state):
    """A aura que tomava a criatura saiu do campo: a criatura volta para quem a controlava."""
    from game.models import GameObject
    from .actor import actor_for_seat
    for seat, saved in (state.get('seats') or {}).items():
        taken = saved.get('taken') if isinstance(saved, dict) else None
        if not taken:
            continue
        there = {str(item) for item in GameObject.objects.filter(game=game, id__in=list(taken), zone='battlefield').values_list('id', flat=True)}
        gone = {aura: item for aura, item in taken.items() if aura not in there}
        if not gone:
            continue
        actor = actor_for_seat(game, int(seat))
        S.change_seat(game.id, int(seat), lambda mine: mine.update(taken={aura: item for aura, item in (mine.get('taken') or {}).items() if aura not in gone}))
        for perm_id, owner in gone.values():
            obj = GameObject.objects.filter(game=game, id=perm_id, zone='battlefield', controller__seat_position=int(seat)).select_related('card').first()
            if obj is None or actor is None:
                continue
            actor.ok('move_card', {'object_id': perm_id, 'zone': 'battlefield', 'target_seat': owner}, inner=True)
            actor.say('%s voltou para o dono: a aura que a tomava saiu' % (obj.card.name if obj.card else obj.token_name), 'manual', {'bot': True, 'seat': int(seat)}, inner=True)


class Common:
    """Aplicadores (mistura de families.Families)."""
    def do_keep(self, effect, spell):
        view = self.view()
        me = view.perm(self.self_id)
        if me is None:
            return
        price = effect.how
        if effect.to == 'once':
            if str(me.id) in (view.seat_state().get('echoed') or ()):
                return
            S.change_seat(self.game_id, self.seat, lambda mine: mine.update(echoed=(list(mine.get('echoed') or []) + [str(me.id)])[-60:]))
        elif effect.to == 'age':
            self.ok('add_counter', {'object_id': me.id, 'counter_type': 'age'})
            price = effect.how * (V._count(me.counters.get('age')) + 1)
        from .brains import perm_value
        paid = False
        if price:
            from .mana import pay_cost
            mana = sum(int(symbol) if symbol.isdigit() else 1 for symbol in re.findall(r'\{([^}]+)\}', price))
            if mana <= 1.2 * perm_value(me) + 1:           # mais do que isso, a mana do turno vale mais do que a carta
                paid = pay_cost(self.actor, view.game, price, me.name, inner=self.inner)
                if paid:
                    self.parts.append('pagou %s para manter %s' % (price, me.name))
        elif effect.riders:
            from .effects import cost_value
            weight = cost_value(self.brain, view, effect.riders[0], self.self_id)
            paid = weight is not None and weight < perm_value(me) and self.pay(effect.riders[0], spell)
        if not paid and self.do_sac_self(E('sac_self'), spell) is not False:
            self.parts.append('não pagou a manutenção')

    def do_fade(self, effect, spell):
        me = self.view().perm(self.self_id)
        if me is None:
            return
        have = V._count(me.counters.get('fade'))
        if have > 0:
            self.ok('remove_counter', {'object_id': me.id, 'counter_type': 'fade'})
            self.parts.append('tirou um marcador (sobram %d)' % (have - 1))
        elif self.do_sac_self(E('sac_self'), spell) is not False:
            self.parts.append('não havia mais marcador')

    def do_renown(self, effect, spell):
        view = self.view()
        me = view.perm(self.self_id)
        if me is None or str(me.id) in (view.seat_state().get('famous') or ()):
            return
        S.change_seat(self.game_id, self.seat, lambda mine: mine.update(famous=(list(mine.get('famous') or []) + [str(me.id)])[-60:]))
        self.stack(me, '+1/+1', effect.amount)
        self.last = [me.id]
        self.parts.append('%s ficou renomada: %d marcador%s +1/+1' % (me.name, effect.amount, '' if effect.amount == 1 else 'es'))

    def do_again(self, effect, spell):
        again(self.game_id, self.seat)
        self.parts.append('joga um turno a mais depois deste')

    def do_fog(self, effect, spell):
        self.parts.append('nenhum dano de combate neste turno')

    def do_freeze(self, effect, spell):
        view = self.view()
        perm = view.perm(self.self_id)
        if perm is None or not perm.tapped:
            return
        if view.seats[perm.seat].is_bot:
            S.change_seat(self.game_id, perm.seat, lambda mine: mine.update(worn=(list(mine.get('worn') or []) + [str(perm.id)])[-60:]))
        else:
            self.ok('add_counter', {'object_id': perm.id, 'counter_type': 'stun'})
            self.todo.append('%s não desvira na próxima etapa de desvirar' % perm.name)
        self.parts.append('%s não desvira na próxima vez' % perm.name)

    def do_disguise(self, effect, spell):
        card = self.top_of(self.view(), self.seat)
        if card is None:
            return
        self.ok('move_card', {'object_id': card.id, 'zone': 'battlefield', 'face_down': True})
        S.mark_fresh(self.game_id, self.seat, [card.id])
        self.last = [card.id]
        self.parts.append('manifestou a carta do topo (2/2 virada para baixo)')

    def do_bulk(self, effect, spell):
        view = self.view()
        perm = view.perm(self.self_id) if effect.on == 'self' else self.brain.buff_target(view)
        if perm is None or perm.power <= 0:
            return
        self.do_boost(E('boost', on='self', power=perm.power), spell) if effect.on == 'self' else self._pump_one(view, perm)

    def _pump_one(self, view, perm):
        from .effects import pump_perm
        pump_perm(self.game_id, perm.id, view.turn, perm.power, 0)
        self.last = [perm.id]
        self.show(perm)
        self.parts.append('%s dobra o poder até o fim do turno (+%d)' % (perm.name, perm.power))


def value(brain, view, effect, spell=True):
    from .brains import HOLD, NEG
    kind = effect.kind
    if kind == 'keep' or kind == 'fade':
        return 0.0
    if kind == 'renown':
        return 1.2 * effect.amount
    if kind == 'again':
        return 6.0 + 0.5 * len(view.creatures(view.me)) if view.active_seat == view.me else HOLD
    if kind == 'fog':
        return HOLD if spell else 0.0
    if kind == 'freeze':
        return 0.8
    if kind == 'disguise':
        return 1.8 if view.my.library_count > 3 else NEG
    if kind == 'bulk':
        mine = [perm for perm in view.creatures(view.me) if perm.can_attack]
        if effect.on == 'self':
            perm = view.perm(_own(view))
            mine = [perm] if perm is not None and perm.can_attack else []
        return 0.35 * max(perm.power for perm in mine) if mine and view.active_seat == view.me and view.phase == 'main1' else (HOLD if spell else 0.0)
    return None
