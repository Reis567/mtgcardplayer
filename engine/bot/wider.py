"""BOT: o que ainda faltava e se repete em muitas cartas (depois de common.py).

    acontecimentos  ser alvo, cometer crime, reciclar, videncia, sair do cemiterio, atacar sem bloqueio, ficar monstruosa
                    (triggers.shout avisa; triggers._OWN_RULES le)
    do cemiterio    "At the beginning of your upkeep, you may return this card from your graveyard to your hand"
    niveis          Classe: subir de nivel e so valer o texto dos niveis ja alcancados
    titulos         o Anel, a iniciativa e as masmorras (Undercity e Lost Mine of Phandelver)
    vida            "If you would gain life, you gain twice that much life instead", "Players can't gain life"
    frases          smooth(): formas de escrever que dizem o mesmo que outra que os leitores ja sabem. So e tentada quando a
                    frase original nao foi lida (cards.parse_sentences)
"""
import logging
import re
from dataclasses import replace
from functools import lru_cache

from . import cards as C
from . import phrases as P
from . import seats as S
from . import view as V

log = logging.getLogger('engine.bot')
E = C.Effect
F = C.Filter

# ==================================================================== contagens
def _charging(view, seat, arg):
    """Atacantes deste ataque que passam no filtro (arg = (filtro, menos a propria carta?))."""
    flt, others = arg
    ids = {str(item) for item in (view.__dict__.get('event') or {}).get('attackers') or ()}
    own = str(view.own_id or view.source_id or '')
    return sum(1 for perm in view.field if perm.id in ids and not (others and perm.id == own) and V.filter_match(flt, perm, seat))


def _last_known(view, seat, stat):
    """Poder ou resistencia da propria carta; se ela ja saiu do campo, como estava ao sair."""
    perm = V._own(view)
    if perm is not None:
        return V._stat(perm, stat)
    return int(((view.__dict__.get('event') or {}).get('lki') or {}).get(stat) or 0)


V._NEW_COUNTS['charging'] = _charging
V._NEW_COUNTS['me'] = _last_known
V._NEW_COUNTS['class level'] = lambda view, seat, arg: level_of(V._own(view))


def last_known(gone, counters):
    """Os numeros de uma criatura que saiu: o impresso mais os marcadores (bonus de outras cartas nao entram)."""
    info = gone.get('info') or {}
    read = C.read(info.get('name') or '', info.get('type_line') or '', info.get('text') or '', power=info.get('power'), toughness=info.get('toughness'))
    grown = V._count((counters or {}).get('+1/+1')) - V._count((counters or {}).get('-1/-1'))
    return {'power': max(0, (read.power or 0) + grown), 'toughness': max(0, (read.toughness or 0) + grown), 'mv': V._count(info.get('cmc'))}


# ==================================================================== frases que dizem o mesmo
_THEM = re.compile(r'\b(?:defending player controls|that player controls|that opponent controls)\b')
_VERBS = {'get': 'gets', 'gain': 'gains', 'deal': 'deals', 'lose': 'loses', 'discard': 'discards', 'fight': 'fights', 'draw': 'draws', 'mill': 'mills',
          'sacrifice': 'sacrifices', 'become': 'becomes'}
_HAVE = re.compile(r'^(?P<may>you may )?have (?P<who>~|it|target [^.]+?|that (?:player|creature)|enchanted creature|equipped creature|each opponent) (?P<verb>%s) (?P<rest>.+)$' % '|'.join(_VERBS), re.I)
_PRONOUN = re.compile(r'^(?P<then>then )?(?:it|he|she) (?P<verb>gains|gets|deals|fights|has|can\'t be blocked)\b(?P<rest>.*)$', re.I)
_ON_SELF = re.compile(r'(?:\bon ~$|^~ (?:gets|gains|deals)\b|^untap ~$|\bon it$)', re.I)
_ONE = (
    (re.compile(r'\b(on|to|of|with) (?:him|her)\b'), r'\1 it'),
    (re.compile(r'^When you do, '), 'If you do, '),
    (re.compile(r'\bdraw an additional card\b', re.I), 'draw a card'),
    (re.compile(r'\bdraw (two|three|four) additional cards\b', re.I), r'draw \1 cards'),
    (re.compile(r'\btarget player or planeswalker\b'), 'target player'),
    (re.compile(r'\btarget opponent or planeswalker\b'), 'target opponent'),
    (re.compile(r'\bany target that isn\'t an? [A-Z][a-z]+\b'), 'any target'),
    (re.compile(r'\bany other target\b'), 'any target'),
    (re.compile(r'\bacross\b'), 'across'),
    (re.compile(r'^you draw a card$', re.I), 'draw a card'),
    (re.compile(r'^(?P<a>.+?) for each opponent you have$'), r'\g<a> for each opponent'),
    (re.compile(r'^you may tap or untap (?P<w>(?:another )?target .+)$', re.I), r'tap \g<w>'),
    (re.compile(r'^tap or untap (?P<w>(?:another )?target .+)$', re.I), r'tap \g<w>'),
    (re.compile(r'^it becomes (?:a|an) .+ in addition to its other (?:creature )?types$', re.I), ''),
    (re.compile(r', where X is the number of (?P<w>.+?) defending player controls$'), r', where X is the number of \g<w> your opponents control'),
)
_SPLITS = (
    # "~ gets +1/+0 until end of turn and can't be blocked this turn"
    (re.compile(r"^(?P<a>~ gets [+-]\S+/[+-]\S+(?: and gains [a-z ,]+?)? until end of turn),? and (?P<b>can't be blocked this turn|deals .+|can attack this turn as though it didn't have defender)$", re.I),
     lambda m: [m['a']] + ([] if m['b'].startswith('can attack') else ['~ ' + m['b']])),
    (re.compile(r"^(?P<a>put [^.]+? counters? on (?P<who>~|it)),? (?:and|then) (?P<b>(?:it|he|she) (?:gains|gets) .+|(?:gains|gets) .+)$", re.I),
     lambda m: [m['a'], m['who'] + ' ' + re.sub(r'^(?:it|he|she) ', '', m['b'])]),
    (re.compile(r"^(?P<a>put [^.]+? counters? on ~),? (?:and|then) (?P<b>(?:put |tap |draw |scry |surveil |proliferate|you |each |create |destroy |exile |~ |untap )?.+)$", re.I),
     lambda m: [m['a'], m['b'] if not re.match(r'^an? \S+ counters? on ', m['b']) else 'put ' + m['b']]),
    (re.compile(r'^(?P<a>~ deals \d+ damage to any target|~ deals \d+ damage to target [a-z ]+?) and (?P<n>\d+) damage to you$', re.I), lambda m: [m['a'], 'you lose %s life' % m['n']]),
    (re.compile(r'^(?P<a>(?:~|it) deals \d+ damage to each opponent) and (?P<n>\d+) damage to each creature your opponents control$', re.I),
     lambda m: [m['a'], '~ deals %s damage to each creature your opponents control' % m['n']]),
    (re.compile(r"^(?P<a>destroy|exile) (?P<b>up to one target [^,]+?|target [^,]+?) and (?P<c>up to one target .+|target .+)$", re.I), lambda m: ['%s %s' % (m['a'], m['b']), '%s %s' % (m['a'], m['c'])]),
    (re.compile(r'^you gain (?P<n>\d+|X) life and draw (?P<c>a|two|three|X) cards?(?P<x>, where X is .+)?$', re.I),
     lambda m: ['you gain %s life%s' % (m['n'], m['x'] or ''), 'draw %s card%s%s' % (m['c'], '' if m['c'] == 'a' else 's', m['x'] or '')]),
    (re.compile(r'^you gain life and draw cards equal to its power$', re.I),
     lambda m: ['you gain X life, where X is its power', 'draw X cards, where X is its power']),
    (re.compile(r'^(?P<a>tap (?:up to (?:one|two|three) )?target .+?) and it doesn\'t untap (?P<b>during .+)$', re.I), lambda m: [m['a'], "It doesn't untap " + m['b']]),
    (re.compile(r'^(?P<a>.+?), then proliferate$', re.I), lambda m: [m['a'], 'proliferate']),
    (re.compile(r'^(?P<a>.+?),? (?:and|then) (?P<b>scry \d+|surveil \d+|investigate|the Ring tempts you|venture into the dungeon|you become the monarch)$', re.I), lambda m: [m['a'], m['b']]),
    (re.compile(r"^(?P<a>put a \+1/\+1 counter on each creature you control) and a loyalty counter on each (?:other )?planeswalker you control$", re.I),
     lambda m: [m['a'], 'put a loyalty counter on each planeswalker you control']),
)
_AT = r"(?:target (?:[a-z]+ )*?(?:creature|permanent|planeswalker|creature or planeswalker)(?: (?:you don't control|an opponent controls|with flying))?)"
_SPLITS += (
    # "3 damage to target creature and 2 damage to that creature's controller": um dano e uma perda de vida de quem a controla
    (re.compile(r"^(?P<a>~ deals (?:\d+|X) damage to " + _AT + r") and (?P<n>\d+) damage to (?:that (?:creature|permanent|planeswalker)'s|its) controller$", re.I),
     lambda m: [m['a'], 'Its controller loses %s life' % m['n']]),
    (re.compile(r"^(?P<a>~ deals (?:\d+|X) damage to " + _AT + r") and (?P<n>\d+) damage to (?P<b>(?:up to one (?:other )?)?target .+)$", re.I),
     lambda m: [m['a'], '~ deals %s damage to %s' % (m['n'], re.sub(r'^up to one (?:other )?', '', m['b']))]),
    (re.compile(r"^~ deals (?P<n>\d+) damage to each opponent and each creature(?: and planeswalker)? they control$", re.I),
     lambda m: ['~ deals %s damage to each creature your opponents control' % m['n'], '~ deals %s damage to each opponent' % m['n']]),
)
_ITS_CONTROLLER = re.compile(r"^(?:~|it) deals (?P<n>\d+) damage to that (?:creature|permanent|artifact|land|enchantment|planeswalker)'s controller$", re.I)
_EQUAL = (
    (re.compile(r'^(?P<a>(?:~|it) deals) damage equal to (?P<x>.+?) to (?P<b>.+)$', re.I), r'\g<a> X damage to \g<b>, where X is \g<x>'),
    (re.compile(r'^(?P<a>(?:~|it) deals) damage to (?P<b>.+?) equal to (?P<x>.+)$', re.I), r'\g<a> X damage to \g<b>, where X is \g<x>'),
    (re.compile(r'^you gain life equal to (?P<x>.+)$', re.I), r'you gain X life, where X is \g<x>'),
    (re.compile(r'^(?P<who>each opponent|that player|target opponent|target player|defending player) loses life equal to (?P<x>.+)$', re.I), r'\g<who> loses X life, where X is \g<x>'),
    (re.compile(r'^draw cards equal to (?P<x>.+)$', re.I), r'draw X cards, where X is \g<x>'),
    (re.compile(r'^create a number of (?P<t>.+? tokens?) equal to (?P<x>.+)$', re.I), r'create X \g<t>, where X is \g<x>'),
    (re.compile(r'^put a number of (?P<t>\S+ counters) on (?P<w>.+?) equal to (?P<x>.+)$', re.I), r'put X \g<t> on \g<w>, where X is \g<x>'),
)
_UP_TO = re.compile(r'\bup to one (?:(?P<o>other )|)target ', re.I)
_NOTHING = re.compile(
    r"^(?:look at (?:the top card of )?(?:target|that) (?:opponent|player)(?:'s hand|'s library)|you may look at the top card of your library|"
    r"you may choose new targets for (?:the copy|the copies|that spell)|they can't be regenerated|it can't be regenerated|"
    r"until end of turn, you don't lose this mana as steps and phases end|you have no maximum hand size for the rest of the game|"
    r"(?:it|~|that creature) can block an additional creature this turn|damage can't be prevented this turn)$", re.I)


def smooth(sentences):
    """As mesmas frases escritas do jeito que os leitores conhecem -> (frases, facultativo?, dele?), ou None se nada mudou."""
    out, loose, theirs = [], False, False
    knows_them = P.knows('player') or P.knows('defending')
    for sentence in sentences:
        text = sentence
        if _NOTHING.match(text):
            continue
        for pattern, made in _ONE:
            text = pattern.sub(made, text)
        if not text:
            continue
        match = _HAVE.match(text)
        if match:
            text = '%s %s %s' % (match['who'], _VERBS[match['verb'].lower()], match['rest'])
            loose = loose or bool(match['may'])
        match = _PRONOUN.match(text)
        if match and (not out and P.knows('self') or out and _ON_SELF.search(out[-1])):
            text = '~ %s%s' % (match['verb'], match['rest'])
        if knows_them and _THEM.search(text):
            text, theirs = _THEM.sub('an opponent controls', text), True
            text = re.sub(r'\beach (creature|artifact|land|planeswalker|permanent|nonland permanent)( with [a-z]+)? an opponent controls\b', r'each \1\2 your opponents control', text)
        match = _ITS_CONTROLLER.match(text)
        if match and out:
            text = 'Its controller loses %s life' % match['n']
        for pattern, made in _EQUAL:
            text = pattern.sub(made, text)
        if _UP_TO.search(text) and not re.search(r'\bfrom (?:your|a|an opponent\'s|that player\'s) graveyard\b', text):
            text = _UP_TO.sub(lambda m: 'another target ' if m['o'] else 'target ', text)
            loose = True
        for pattern, made in _SPLITS:
            match = pattern.match(text)
            if match:
                out.extend(made(match))
                break
        else:
            out.append(text)
    return None if out == list(sentences) or not out else (out, loose, theirs)


def _flat(effects):
    for effect in effects:
        yield effect
        yield from _flat(effect.riders)
        for mode in effect.modes:
            yield from _flat(mode)


def reread(sentences, read):
    """Segunda tentativa de cards.parse_sentences, com as frases alisadas: [Effect], ou None."""
    found = smooth(sentences)
    if found is None:
        return None
    again, loose, theirs = found
    effects, unread = read(again)
    if unread or not effects:
        # o que vem depois do primeiro corte pode precisar de mais um ("put a counter on ~ and it gains flying and ...")
        more = smooth(again)
        if more is None:
            return None
        effects, unread = read(more[0])
        loose, theirs = loose or more[1], theirs or more[2]
        if unread or not effects:
            return None
    for effect in _flat(effects):
        if theirs and effect.target is not None and effect.target.controller == 'opp':
            effect.target = replace(effect.target, controller='them')
        if loose and (effect.target is not None or effect.on == 'target') and not effect.cost:
            effect.optional = True
    return effects


def count(text):
    """Contagens a mais para phrases.count."""
    match = re.match(r'^the number of (?P<o>other )?attacking (?P<w>.+?)(?: you control)?$', text.strip(), re.I)
    if match:
        word = match['w']
        flt = F(types=('creature',)) if word.lower() in ('creature', 'creatures') else P.group(word)
        return ('charging', (replace(flt, controller='you'), bool(match['o'])), 0) if flt is not None and not flt.combat else None
    return None


def need(text):
    """Condicoes a mais para phrases.need."""
    low = text.strip().lower()
    match = re.match(r'^you control (two|three|four|five) or more creatures with different powers$', low)
    if match:
        return ('at least', ('powers', '', 0), C.number(match.group(1)))
    match = re.match(r'^you control (two|three|four|five) or more tapped creatures$', low)
    if match:
        return ('at least', ('perms', F(types=('creature',), controller='you', tapped=True), 0), C.number(match.group(1)))
    if low in ("you're the monarch", 'you are the monarch'):
        return ('at least', ('titled', 'monarch', 0), 1)
    found = _when_need(text.strip())
    if found is not None:
        return found
    if low in ('you have the initiative',):
        return ('at least', ('titled', 'initiative', 0), 1)
    if low == 'an opponent controls more lands than you' or low == 'defending player controls more lands than you':
        return ('at least', ('foe lead', F(types=('land',)), 0), 1)
    match = re.match(r'^you have (\w+) or fewer cards in hand$', low)
    if match and C.number(match.group(1)):
        return ('at most', ('hand', '', 0), C.number(match.group(1)))
    return None


def _holds(view, seat, when):
    """Uma condicao que a mesa ja sabe conferir para os bonus (engine/bonus.py), agora num gatilho ou numa magica: 1 ou 0."""
    from engine import stats
    ctx, source = view.__dict__.get('ctx'), V._own(view)
    if ctx is None:
        return 0
    if source is None or source.seat != seat:
        source = next((perm for perm in view.field if perm.seat == seat), None)
        if source is None:
            source = V.Perm(id='', name='', info=V._FACE_DOWN, seat=seat, owner_seat=seat, zone='battlefield')
    try:
        return int(stats.Table(view.field, ctx).holds(when, source, source))
    except stats._Unknown:
        return 0


# So as que nao dependem da propria carta que fala (ela pode nem estar no campo)
_FREE_WHEN = frozenset(['commander', 'blessing', 'life', 'life_over', 'count', 'at_most', 'title', 'low_life', 'hand_lead', 'life_lead', 'foe_grave'])


def _when_need(text):
    from engine import bonus as B
    if re.search(r"^(?:it|~|enchanted|equipped|that)\b", text, re.I):
        return _event_need(text)
    when = B.parse_when(text)
    if not when or any(item[0] not in _FREE_WHEN or len(item) > 1 and isinstance(item[1], B.Count) and item[1].kind in ('counters', 'attached', 'shares', 'same_name')
                       for item in when):
        return None
    return ('at least', ('when', when, 0), 1)


V._NEW_COUNTS['when'] = _holds


def _subject_is(view, seat, flt):
    """A carta do acontecimento passa no filtro? (no campo, ou como esta impressa se ja saiu dele)"""
    event = view.__dict__.get('event') or {}
    wanted = str(event.get('card') or event.get('subject') or '')
    perm = view.perm(wanted) if wanted else None
    if perm is None and wanted:
        from game.models import GameObject
        obj = GameObject.objects.filter(game=view.game, id=wanted).select_related('card').first()
        perm = V.perm_of(obj, obj.card if obj.card_id else None, view.seat_of) if obj is not None else None
    return int(perm is not None and V.filter_match(flt, perm, seat))


V._NEW_COUNTS['subject is'] = _subject_is
_IS_A = re.compile(r"^(?:it|that (?:creature|land|card|artifact|permanent|spell))(?:'s| is| was) an? (?P<w>.+)$", re.I)
_SPELL_MV = re.compile(r"^(?:that spell's mana value is|that spell has mana value|it has mana value) (?P<n>\w+) or greater$|^(?P<m>\w+) or more mana was spent to cast (?:that spell|it)$", re.I)


def _event_need(text):
    match = _SPELL_MV.match(text)
    if match and P.knows('spell'):
        amount = C.number(match['n'] or match['m'])
        return ('at least', ('event', 'mv', 0), amount) if amount else None
    match = _IS_A.match(text)
    if match and (P.knows('that') or P.knows('spell')):
        word = match['w']
        flt = P.group(word if re.search(r'[A-Z]|creature|land|artifact|enchantment|token|permanent|planeswalker', word) else word + ' permanent')
        return ('at least', ('subject is', flt, 0), 1) if flt is not None else None
    return None


# ==================================================================== frases que andam juntas
_INSTEAD = re.compile(r"^(?:then )?if (?P<c>.+?), (?:instead (?P<a>.+)|(?P<b>[^,]+(?:, where X is [^,]+)?) instead)$", re.I)
_PEEK = re.compile(r'^(?:then )?(?:you may )?(?:look at|reveal) the top card of your library$', re.I)
_PEEK_TAKE = re.compile(r"^if it's an? (?P<w>.+?) card, (?P<may>you may )?(?:reveal (?:it|that card) and )?put (?:it|that card) (?P<to>into your hand|onto the battlefield)(?P<tap> tapped)?$", re.I)
_PEEK_REST = re.compile(r"^(?:otherwise|if you don't(?: put (?:it|the card|that card) (?:into your hand|onto the battlefield))?), (?P<may>you may )?put (?:it|that card|the card) "
                        r"(?P<to>into your graveyard|on the bottom of your library|into your hand)$", re.I)
_FLIP = re.compile(r'^(?:then )?flip a coin$', re.I)
_FLIP_SIDE = re.compile(r'^(?:if you (?P<w>win|lose) the flip|(?P<o>otherwise)), (?P<x>.+)$', re.I)


def _complete(first, other):
    """O fim da frase "... instead", com o que ela deixa por conta da primeira."""
    match = re.match(r'^(?:it|~|he|she) deals (\d+) damage$', other, re.I)
    if match:
        made, many = re.subn(r'\bdeals \d+ damage\b', 'deals %s damage' % match.group(1), first)
        return made if many == 1 else None
    match = re.match(r'^create (\w+) of those tokens$', other, re.I)
    if match:
        made, many = re.subn(r'\bcreate an? (.+?) token\b', r'create %s \1 tokens' % match.group(1), first, flags=re.I)
        return made if many == 1 else None
    match = re.match(r'^(put \w+ \+1/\+1 counters? on) (?:it|that creature|him|her)$', other, re.I)
    if match:
        where = re.match(r'^put \w+ \+1/\+1 counters? on (.+)$', first, re.I)
        return '%s %s' % (match.group(1), where.group(1)) if where else None
    match = re.match(r'^(?:it|that creature|he|she) (gets \+\d+/\+\d+(?: and gains [a-z ,]+)? until end of turn)$', other, re.I)
    if match:
        who = re.match(r'^(.+?) gets \+', first)
        return '%s %s' % (who.group(1), match.group(1)) if who else None
    return other if not re.search(r'\b(?:it|that|those|them)\b', other, re.I) else None


def grouped(sentences, position):
    """([Effect], quantas frases usou), ou (None, 0)."""
    first, rest = sentences[position], sentences[position + 1:]
    if not rest:
        return None, 0
    if _PEEK.match(first):
        take = _PEEK_TAKE.match(rest[0])
        flt = P.group(take['w'] if take['w'] != 'nonland' else 'nonland permanent') if take else None
        if flt is None:
            return None, 0
        after = _PEEK_REST.match(rest[1]) if len(rest) > 1 else None
        how = {'into your graveyard': 'graveyard', 'on the bottom of your library': 'bottom', 'into your hand': 'hand'}[after['to'].lower()] if after else 'stay'
        return [E('peek', amount=1, target=flt, to='hand' if 'hand' in take['to'] else 'battlefield', tapped=bool(take['tap']), how=how,
                  who='may' if after and after['may'] else '')], 3 if after else 2
    if _FLIP.match(first):
        sides, used = {}, 1
        for sentence in rest[:2]:
            match = _FLIP_SIDE.match(sentence)
            if not match:
                break
            side = (match['w'] or ('lose' if 'win' in sides else 'win')).lower()
            effects, unread = C.parse_sentences([match['x'][:1].upper() + match['x'][1:]])
            if unread or not effects or side in sides or sides and re.match(r'^it (?:gets|gains)', match['x'], re.I):
                return None, 0
            sides[side], used = effects, used + 1
        return ([E('coin', modes=[sides.get('win') or [], sides.get('lose') or []])], used) if sides and used == 1 + len(rest) else (None, 0)
    match = _INSTEAD.match(rest[0])
    if match:
        need_ = C.read_need(match['c'])
        other = _complete(first, match['a'] or match['b']) if need_ else None
        if not other:
            return None, 0
        plain, more = C.parse_sentences([first]), C.parse_sentences([other[:1].upper() + other[1:]])
        if plain[0] and more[0] and not plain[1] and not more[1] and not any(effect.cost for effect in plain[0] + more[0]):
            return [E('either', count=need_, modes=[more[0], plain[0]])], 2
    return None, 0


V._NEW_COUNTS['titled'] = lambda view, seat, arg: int(((view.game.table_state or {}).get('titles') or {}).get(arg) == seat)


# ==================================================================== efeitos proprios
_SADDLE = re.compile(r'^saddle (\d+)$', re.I)


def cost_option(text):
    match = _SADDLE.match(text.strip())
    if match:
        return E('tap_own', amount=int(match.group(1)), how='power', target=F(types=('creature',), controller='you', tapped=False, others=True))
    return None


def parse(text):
    match = re.match(r'^(~|target creature|each creature you control) becomes prepared$', text, re.I)
    if match:
        return E('prepare', on='self' if match.group(1) == '~' else 'all' if match.group(1).lower().startswith('each') else 'any')
    if re.match(r'^tap enchanted (?:creature|permanent|artifact)$', text, re.I):
        return E('tap_host')
    low = text.strip().lower()
    match = re.match(r'^climb to (hand|battlefield|battlefield tapped)$', low)
    if match:
        return E('climb', to=match.group(1).split()[0], tapped='tapped' in low)
    match = re.match(r'^level (\d+)$', low)
    if match:
        return E('level_up', amount=int(match.group(1)), on='self')
    if low == 'the ring tempts you':
        return E('ring')
    if low == 'you take the initiative':
        return E('initiative')
    if low in ('venture into the dungeon', 'venture into the undercity', 'you venture into the dungeon'):
        return E('venture', how='undercity' if 'undercity' in low else 'mine')
    if low == 'training':
        return E('train', how='training', on='self')
    if low == 'increment':
        return E('train', how='increment', on='self')
    if low == 'ingest':
        return E('ingest')
    if low in ('manifest dread', 'you manifest dread'):
        return E('dread')
    if re.match(r'^return (?:it|~) to the battlefield tapped and transformed under its owner\'s control$', low):
        return E('climb', to='battlefield', tapped=True, how='flip')
    if re.match(r'^return (?:it|~) to the battlefield transformed under (?:its owner\'s|your) control$', low):
        return E('climb', to='battlefield', how='flip')
    match = re.match(r'^double the number of \+1/\+1 counters on (~|it|target creature(?: you control)?)$', low)
    if match:
        return E('twice', on='target' if 'target' in low else 'self')
    if low == 'double the power and toughness of each creature you control until end of turn':
        return E('swell')
    match = re.match(r'^attacking creatures you control (?:get \+(\d+)/\+(\d+))?(?: and )?(?:(?:gain|have) (.+?))? until end of turn$', low)
    if match and (match.group(1) or match.group(3)):
        extra = C._keyword_list(match.group(3)) if match.group(3) else []
        return E('charge_up', power=int(match.group(1) or 0), toughness=int(match.group(2) or 0), keywords=tuple(extra)) if extra is not None else None
    match = re.match(r'^put (a|two|three|\d+) \+1/\+1 counters? on each (other )?attacking creature(?: you control)?$', low)
    if match:
        return E('charge_up', amount=C.number(match.group(1)), how='others' if match.group(2) else '')
    return None


SPELLED = (
    (re.compile(r'^Training$', re.I), lambda: 'Whenever ~ attacks, training.'),
    (re.compile(r'^Increment$', re.I), lambda: 'Whenever you cast a spell, increment.'),
    (re.compile(r'^Ingest$', re.I), lambda: 'Whenever ~ deals combat damage to a player, ingest.'),
)
WORTH_SPELLING = r'training|increment|ingest'


def _exploit(match):
    return 'When ~ enters, you may sacrifice a creature. If you do, %s' % match['what']


def _saddled(text):
    """"Whenever ~ attacks while saddled, X": sela na hora, com quem nao atacou."""
    found = re.search(r'^Saddle (\d+)\b[^\n]*$', text, re.M)
    if not found:
        return text
    text = re.sub(r'^(Whenever [^\n,]+? attacks) while saddled, (?!you may )([^\n]+)$', lambda m: '%s, you may saddle %s. If you do, %s' % (m[1], found[1], m[2]), text, flags=re.M)
    return text


_CLASS_NOTE = re.compile(r'^\(Gain the next level as a sorcery to add its ability\.\)\n?', re.M)
_GRAVE_BACK = re.compile(r'\breturn this card from your graveyard to (?:(?P<hand>your hand)|the battlefield(?P<tap> tapped)?)(?! (?:attached|with|and|under|face|transformed|at)\b)(?=[.,])')
_ATTACKERS_HAVE = re.compile(r'^Attacking creatures you control (?:have (?P<k>[a-z ,]+)|get (?P<g>\+\d+/\+\d+)(?: and have (?P<k2>[a-z ,]+))?)\.', re.M)
_WHILE = re.compile(r'^(?P<head>Whenever [^\n,]+? attacks) while you control (?P<what>[^\n,]+), ', re.M)


def rewrite(text):
    """Chamado por phrases.rewrite, com o texto cru da carta."""
    if 'xploit' in text:
        found = re.search(r'^When(?:ever)? (?P<who>[^\n,]+?) exploits a creature, (?P<what>[^\n]+)$', text, re.M)
        if found and re.search(r'^(?:[A-Z][a-z ,]*, )?[Ee]xploit\b[^\n]*$', text, re.M) and 'you control exploits' not in found['who'] + ' exploits':
            text = text.replace(found.group(0), _exploit(found))
            text = re.sub(r'^Exploit\b[^\n]*\n?', '', text, flags=re.M)
            text = re.sub(r', exploit\b', '', text)
    if 'while saddled' in text:
        text = _saddled(text)
    if 'while you control' in text:
        text = _WHILE.sub(r'\g<head>, if you control \g<what>, ', text)
    if 'Attacking creatures you control' in text:
        text = _ATTACKERS_HAVE.sub(lambda m: 'Whenever you attack, attacking creatures you control %s until end of turn.' % ' and '.join(
            filter(None, (m['g'] and 'get ' + m['g'], (m['k'] or m['k2']) and 'gain ' + (m['k'] or m['k2'])))), text)
    if 'this card from your graveyard to' in text:
        text = _climbing(text)
    if 'prepared' in text:
        for pattern, made in _PREPARED:
            text = pattern.sub(made, text)
    return text


# Carta "prepare": enquanto preparada, da para conjurar uma copia da magica do verso. O preparo e um marcador, e conjurar e uma
# habilidade que o gasta (o texto dela entra por with_spell, chamado de cards.read_card).
_PREPARED = (
    (re.compile(r'^(?:This creature|~|[A-Z][^\n.]*?) enters prepared\.', re.M), 'When ~ enters, ~ becomes prepared.'),
    (re.compile(r"\bif (?:this creature|~) isn't prepared, (?:it|he|she|this creature) becomes prepared", re.I), '~ becomes prepared'),
    (re.compile(r'\b(?:this creature|it|he|she) becomes prepared\b'), '~ becomes prepared'),
)


def with_spell(card):
    """O texto da frente mais a linha que conjura a copia da magica do verso."""
    text, cost, spell = card.oracle_text or '', (card.back_face_mana_cost or '').strip(), re.sub(r'\s*\([^()]*\)', '', card.back_face_oracle_text or '').strip()
    if not cost or not spell:
        return text
    slow = '' if 'Instant' in (card.back_face_type_line or '') else ' Activate only as a sorcery.'
    spell = re.sub(r'\b%s\b' % re.escape(card.back_face_name or '\0'), 'This creature', spell.replace('\n', ' '))
    return '%s\n%s, Remove a prepared counter from this creature: %s%s' % (text, cost, spell, slow)


def _climbing(text):
    lines = []
    for line in text.split('\n'):
        if re.match(r'^(?:When|Whenever|At the beginning) ', line):
            line = _GRAVE_BACK.sub(lambda m: 'climb to %s' % ('hand' if m['hand'] else 'battlefield tapped' if m['tap'] else 'battlefield'), line)
        lines.append(line)
    return '\n'.join(lines)


WORTH = r"|xploit|while saddled|while you control|^Attacking creatures you control|this card from your graveyard to|\bprepared\b"


# ==================================================================== linhas aplicadas aqui, ou que o bot pode deixar de usar
_LIFE = (
    (re.compile(r'^If you would gain life, you gain twice that much life instead$'), 'you', lambda n: 2 * n),
    (re.compile(r'^If you would gain life, you gain that much life plus (?P<n>\d+) instead$'), 'you', None),
    (re.compile(r"^Players can't gain life$"), 'any', lambda n: 0),
    (re.compile(r'^If a player would gain life, that player gains no life instead$'), 'any', lambda n: 0),
    (re.compile(r"^Your opponents can't gain life$"), 'opp', lambda n: 0),
    (re.compile(r'^If an opponent would gain life, that player loses that much life instead$'), 'opp', lambda n: -n),
)
_FREE_TO_IGNORE = re.compile(
    r"^(?:Saddle \d+|Firebending \d+|Level up .+|Read ahead"
    r"|If this card is in your opening hand, you may begin the game with it on the battlefield"
    r"|You may cast (?:[a-z]+ )*spells(?: this turn)? as though they had flash"
    r"|(?:Creature |Noncreature |Instant and sorcery |Green |Blue |Red |White |Black )?[Ss]pells you control can't be countered"
    r"|You don't lose unspent (?:[a-z]+ )?mana as steps and phases end|Damage can't be prevented"
    r'|The "legend rule" doesn\'t apply to permanents you control|Draft this card face up'
    r"|You may (?:choose not to untap ~ during your untap step|look at the top card of your library any time)"
    r"|Split second|Storied|You may play lands and cast spells from among cards exiled with ~)$", re.I)
_CLASS_COST = re.compile(r'^(?:\{[^}]+\})+: Level \d$')


def handled(line):
    if lends_line(line):
        return True
    from engine import bonus as B
    plain = P.plain_line(line or '')
    if B.swapped_line(plain) or B.star_line(plain) or re.match(r"^Enchanted (?:creature|permanent|artifact|land) doesn't untap during its controller's untap step\.?$", plain):
        return True
    return _handled(line)


def _handled(line):
    bare = (line or '').strip().rstrip('.')
    return bool(_FREE_TO_IGNORE.match(bare) or _CLASS_COST.match(bare)) or any(pattern.match(bare) for pattern, _, _ in _LIFE)


# ==================================================================== vida
@lru_cache(maxsize=4096)
def _life_rules(text):
    found = []
    for line in (text or '').split('\n'):
        bare = re.sub(r'\s*\([^()]*\)', '', line).strip().rstrip('.')
        for pattern, who, change in _LIFE:
            match = pattern.match(bare)
            if match:
                extra = int(match.groupdict().get('n') or 0)
                found.append((who, change or (lambda n, extra=extra: n + extra)))
    return tuple(found)


def life_gained(game_id, seat, amount):
    """Quanto muda a vida de quem ganharia `amount`, com o que esta em campo."""
    if amount <= 0:
        return amount
    from django.db.models import Q
    from game.models import GameObject
    rows = GameObject.objects.filter(game_id=game_id, zone='battlefield', is_face_down=False).filter(
        Q(card__oracle_text__contains='would gain life') | Q(card__oracle_text__contains="can't gain life")).values_list('card__oracle_text', 'controller__seat_position')
    for text, owner in rows:
        for who, change in _life_rules(text):
            if amount > 0 and (who == 'any' or (who == 'you') == (owner == seat)):
                amount = change(amount)
    return amount


# ==================================================================== niveis de Classe
_LEVEL_LINE = re.compile(r'^(?:\{[^}]+\})+: Level (?P<n>\d+)\b')


def level_of(perm):
    return max(1, V._count((perm.counters or {}).get('level'))) if perm is not None else 1


@lru_cache(maxsize=2048)
def text_at(text, level):
    """O texto de uma Classe que vale neste nivel: as habilidades dos niveis de cima ainda nao existem."""
    kept = []
    for line in (text or '').split('\n'):
        match = _LEVEL_LINE.match(line.strip())
        if match and int(match['n']) > level + 1:
            break
        kept.append(line)
        if match and int(match['n']) == level + 1:
            break
    return '\n'.join(kept)


def grade(perm):
    """view.read_table: a Classe so tem o texto do nivel em que esta (a subida para o seguinte continua a mostra)."""
    info = perm.info
    if 'Class' not in info.subtypes or ': Level ' not in (info.text or ''):
        return
    held = text_at(info.text, level_of(perm))
    if held != info.text:
        now = C.read(info.name, info.type_line, held, info.mana_cost, info.cmc)
        # os indices das habilidades sao os do texto inteiro (quem ativa usa a carta inteira)
        kept = {ability.index for ability in now.abilities}
        perm.info = replace(now, abilities=tuple(ability for ability in info.abilities if ability.index in kept), text=info.text, colors=info.colors)


# ==================================================================== do cemiterio, por gatilho
_CARDS = {}


def climbers(game, seats):
    """[(objeto, face)] das cartas nos cemiterios destes assentos com gatilho que as traz de volta."""
    from game.models import GameObject
    from engine.assist import board
    rows = GameObject.objects.filter(game=game, zone='graveyard', card__oracle_text__contains='this card from your graveyard to', owner__seat_position__in=list(seats)).select_related('card', 'owner')
    out = []
    for obj in rows:
        if any(re.match(r'^(?:When|Whenever|At the beginning) .*this card from your graveyard to', line) for line in (obj.card.oracle_text or '').split('\n')):
            out.append((obj, board.face(obj), obj.owner.seat_position))
    return out


def is_climb(ready):
    return any(effect.kind == 'climb' and not effect.how for effect in _flat(ready.effects))


# ==================================================================== o Anel, a iniciativa e as masmorras
RING_TEXT = ('Whenever ~ attacks, draw a card, then discard a card.', 'Whenever ~ deals combat damage to a player, each opponent loses 3 life.')
ROOMS = {
    'mine': {
        'start': ('Cave Entrance', 'Scry 1.', ('Goblin Lair',)),
        'Goblin Lair': ('Goblin Lair', 'Create a 1/1 red Goblin creature token.', ('Storeroom', 'Dark Pool')),
        'Storeroom': ('Storeroom', 'Put a +1/+1 counter on target creature you control.', ('Temple of Dumathoin',)),
        'Dark Pool': ('Dark Pool', 'Each opponent loses 1 life and you gain 1 life.', ('Temple of Dumathoin',)),
        'Temple of Dumathoin': ('Temple of Dumathoin', 'Draw a card.', ()),
    },
    'undercity': {
        'start': ('Secret Entrance', 'Search your library for a basic land card, reveal it, put it into your hand, then shuffle.', ('Forge', 'Lost Well')),
        'Forge': ('Forge', 'Put two +1/+1 counters on target creature you control.', ('Trap!',)),
        'Lost Well': ('Lost Well', 'Scry 2.', ('Stash',)),
        'Trap!': ('Trap!', 'Target player loses 5 life.', ('Archives',)),
        'Stash': ('Stash', 'Create a Treasure token.', ('Catacombs',)),
        'Archives': ('Archives', 'Draw a card.', ('Throne',)),
        'Catacombs': ('Catacombs', 'Create a 4/1 black Skeleton creature token with menace.', ('Throne',)),
        'Throne': ('Throne of the Dead Three', 'throne', ()),
    },
}
DUNGEON = {'mine': 'Lost Mine of Phandelver', 'undercity': 'Undercity'}


def ring_of(state, seat):
    return ((state.get('seats') or {}).get(str(seat)) or {}).get('ring') or {}


def crown_ring(table, state):
    """view.read_table: o portador do Anel nao pode ser bloqueado por criatura de poder maior."""
    for seat in table.seats:
        ring = ring_of(state, seat)
        perm = table.perm(ring.get('bearer')) if ring.get('bearer') else None
        if perm is not None and perm.seat == seat:
            perm.keywords = frozenset(perm.keywords) | {'skulk'}


def crown_people(table, table_state):
    """MESA: o portador do Anel de uma pessoa (table_state['mesa']['status']) vale o mesmo."""
    status = ((table_state or {}).get('mesa') or {}).get('status') or {}
    for seat, saved in status.items():
        perm = table.perm((saved.get('anel') or {}).get('portador')) if isinstance(saved, dict) and (saved.get('anel') or {}).get('portador') else None
        if perm is not None and str(perm.seat) == str(seat):
            perm.keywords = frozenset(perm.keywords) | {'skulk'}


def extra_faces(state, titles, bots):
    """Gatilhos que nao sao de permanente nenhuma: o Anel (nivel 2 e 4) e a iniciativa -> [(perm, info)]."""
    found = []
    for seat in bots:
        ring = ring_of(state, seat)
        lines = [text for text, least in zip(RING_TEXT, (2, 4)) if int(ring.get('level') or 0) >= least]
        if ring.get('bearer') and lines:
            found.append(({'id': str(ring['bearer']), 'seat': seat, 'host': None, 'extra': 'ring'},
                          {'name': 'O Anel', 'type_line': 'Creature', 'text': '\n'.join(lines).replace('~', 'O Anel'), 'image': ''}))
        if (titles or {}).get('initiative') == seat:
            found.append(({'id': 'initiative-%s' % seat, 'seat': seat, 'host': None, 'extra': 'initiative'},
                          {'name': 'Iniciativa', 'type_line': 'Enchantment', 'text': 'At the beginning of your upkeep, venture into the undercity.', 'image': ''}))
    return found


class Wider:
    """Aplicadores (mistura de families.Families)."""
    def do_prepare(self, effect, spell):
        view = self.view()
        mine = [view.perm(self.self_id)] if effect.on == 'self' else view.creatures(view.me)
        ready = [perm for perm in mine if perm is not None and 'emove a prepared counter' in (perm.info.text or '') and not V._count((perm.counters or {}).get('prepared'))]
        for perm in ready if effect.on != 'any' else ready[:1]:
            self.ok('add_counter', {'object_id': perm.id, 'counter_type': 'prepared'})
            self.parts.append('preparou %s' % perm.name)

    def do_coin(self, effect, spell):
        won = self.brain.rng.random() < 0.5
        self.parts.append('jogou a moeda: %s' % ('ganhou' if won else 'perdeu'))
        for part in effect.modes[0 if won else 1]:
            self.one(part, spell)

    def do_peek(self, effect, spell):
        from .effects import library_cards
        from .effects import mark
        view = self.view()
        top = library_cards(view)[:1]
        if not top:
            return
        card = top[0]
        if V.filter_match(effect.target, card, view.me):
            mark(self.marks, card)
            if effect.to == 'battlefield':
                self.arrive(card, tapped=effect.tapped)
            else:
                self.ok('move_card', {'object_id': card.id, 'zone': 'hand'})
            self.parts.append('revelou %s do topo e pôs %s' % (card.name, 'em campo' if effect.to == 'battlefield' else 'na mão'))
            return
        lands = len(view.lands(view.me))
        useless = card.info.is_land and lands >= 7 or not card.info.is_land and card.info.cmc > lands + 3
        if effect.how == 'hand':
            self.ok('move_card', {'object_id': card.id, 'zone': 'hand'})
            self.parts.append('pôs a carta do topo na mão')
        elif effect.how in ('graveyard', 'bottom') and (effect.who != 'may' or useless):
            self.ok('move_card' if effect.how == 'graveyard' else 'put_bottom', {'object_id': card.id, 'zone': 'graveyard'} if effect.how == 'graveyard' else {'object_id': card.id})
            self.parts.append('olhou o topo e mandou a carta para o %s' % ('cemitério' if effect.how == 'graveyard' else 'fundo'))
        else:
            self.parts.append('olhou a carta do topo e deixou')

    def do_tap_host(self, effect, spell):
        from . import deeds as D
        perm = D.host_of(self.view(), self.self_id)
        if perm is not None and not perm.tapped:
            self.ok('bot_tap', {'object_ids': [perm.id], 'tapped': True})
            self.parts.append('virou %s' % perm.name)

    def do_climb(self, effect, spell):
        """A propria carta volta do cemiterio (gatilho dela)."""
        from game.models import GameObject
        obj = GameObject.objects.filter(game_id=self.game_id, id=self.self_id, zone='graveyard').first() if self.self_id else None
        if obj is None:
            return
        self.ok('move_card', {'object_id': self.self_id, 'zone': effect.to})
        if effect.to == 'battlefield':
            S.mark_fresh(self.game_id, self.seat, [self.self_id])
            if effect.how == 'flip':
                self.ok('flip_card', {'object_id': self.self_id})
            if effect.tapped:
                self.ok('bot_tap', {'object_ids': [self.self_id], 'tapped': True})
        self.last = [str(self.self_id)]
        self.parts.append('%s voltou do cemitério para %s%s' % (self.source, 'a mão' if effect.to == 'hand' else 'o campo', ', transformada' if effect.how == 'flip' else ''))

    def do_level_up(self, effect, spell):
        perm = self.view().perm(self.self_id)
        if perm is None or level_of(perm) != effect.amount - 1:
            return
        for _ in range(effect.amount - V._count((perm.counters or {}).get('level'))):
            self.ok('add_counter', {'object_id': perm.id, 'counter_type': 'level'})
        self.parts.append('%s chegou ao nível %d' % (perm.name, effect.amount))

    def do_ring(self, effect, spell):
        from .brains import creature_value
        view = self.view()
        ring = dict(view.seat_state().get('ring') or {})
        ring['level'] = min(4, int(ring.get('level') or 0) + 1)
        mine = view.creatures(self.seat)
        text = 'o Anel tentou (nível %d)' % ring['level']
        if mine:
            # quem carrega: quem ja carregava se ainda esta aqui e ataca; senao a de maior valor com poder baixo o bastante para passar
            now = view.perm(ring.get('bearer')) if ring.get('bearer') else None
            best = now if now is not None and now.seat == self.seat else max(mine, key=lambda perm: (perm.can_attack or not perm.stays, creature_value(perm) - 0.6 * perm.power))
            ring['bearer'] = best.id
            text += ': %s carrega o Anel' % best.name
            self.last = [best.id]
        S.change_seat(self.game_id, self.seat, lambda state: state.update(ring=ring))
        self.parts.append(text)
        from . import triggers
        triggers.shout(self.game_id, 'tempted', self.seat, ring.get('bearer'))

    def do_initiative(self, effect, spell):
        self.ok('set_title', {'title': 'initiative', 'seat': self.seat})
        self.parts.append('tomou a iniciativa')
        self.do_venture(E('venture', how='undercity'), spell)

    def do_venture(self, effect, spell):
        view = self.view()
        now = dict(view.seat_state().get('dungeon') or {})
        if not now:
            now = {'name': effect.how, 'room': ''}
        rooms = ROOMS[now['name']]
        doors = rooms[now['room']][2] if now['room'] else ('start',)
        if not doors:                      # a ultima sala: masmorra completa, comeca outra
            now = {'name': effect.how, 'room': ''}
            rooms, doors = ROOMS[now['name']], ('start',)
        choices = [(door, self._room(rooms[door][1])) for door in doors]
        door, effects = max(choices, key=lambda item: self.brain.spell_value(view, item[1]) if item[1] else 9.0)
        last = not rooms[door][2]
        S.change_seat(self.game_id, self.seat, lambda state: state.update(dungeon={} if last else {'name': now['name'], 'room': door}))
        self.parts.append('entrou em %s (%s)' % (rooms[door][0], DUNGEON[now['name']]))
        if effects:
            for inner in effects:
                self.one(inner, False)
        else:
            self._throne()
        if last:
            self.parts.append('completou a masmorra')

    @staticmethod
    def _room(text):
        return [] if text == 'throne' else C.parse_sentences(C._sentences(text))[0]

    def _throne(self):
        from .effects import card_wish, library_cards
        view = self.view()
        top = [card for card in library_cards(view)[:10] if card.info.is_creature]
        if not top:
            self.parts.append('não havia criatura nas dez do topo')
            return
        best = max(top, key=lambda card: card_wish(view, card, 'battlefield'))
        self.ok('move_card', {'object_id': best.id, 'zone': 'battlefield'})
        S.mark_fresh(self.game_id, self.seat, [best.id])
        for _ in range(3):
            self.ok('add_counter', {'object_id': best.id, 'counter_type': '+1/+1'})
        self.ok('shuffle')
        self.parts.append('pôs %s em campo com três marcadores +1/+1' % best.name)

    def do_train(self, effect, spell):
        view = self.view()
        me = view.perm(self.self_id)
        if me is None:
            return
        if effect.how == 'training':
            ids = {str(item) for item in self.event.get('attackers') or ()}
            if not any(perm.id in ids and perm.id != me.id and perm.power > me.power for perm in view.creatures(self.seat)):
                return
        elif int(self.event.get('mv') or 0) <= min(me.power, me.toughness):
            return
        self.stack(me, '+1/+1', 1)
        self.last = [me.id]
        self.parts.append('%s ganhou um marcador +1/+1' % me.name)

    def do_ingest(self, effect, spell):
        card = self.top_of(self.view(), self.event.get('player'))
        if card is not None:
            self.ok('move_card', {'object_id': card.id, 'zone': 'exile'})
            self.parts.append('exilou %s do topo do grimório' % card.name)

    def do_dread(self, effect, spell):
        """Manifestar pavor: das duas do topo, a pior vira 2/2 e a outra vai para o cemiterio (criatura boa fica virada para baixo)."""
        from .effects import card_wish, library_cards
        view = self.view()
        top = library_cards(view)[:2]
        if not top:
            return
        best = max(top, key=lambda card: (card.info.is_creature, card_wish(view, card)))
        self.ok('move_card', {'object_id': best.id, 'zone': 'battlefield', 'face_down': True})
        for card in top:
            if card is not best:
                self.ok('move_card', {'object_id': card.id, 'zone': 'graveyard'})
        S.mark_fresh(self.game_id, self.seat, [best.id])
        self.last = [best.id]
        self.parts.append('manifestou pavor (2/2 virada para baixo)')

    def do_twice(self, effect, spell):
        view = self.view()
        perm = view.perm(self.self_id) if effect.on == 'self' else max(view.creatures(self.seat), key=lambda item: V._count((item.counters or {}).get('+1/+1')), default=None)
        have = V._count((perm.counters or {}).get('+1/+1')) if perm is not None else 0
        if have <= 0:
            return
        self.stack(perm, '+1/+1', min(have, 50))
        self.last = [perm.id]
        self.parts.append('%s dobrou os marcadores +1/+1' % perm.name)

    def do_swell(self, effect, spell):
        from .effects import pump_perm
        view = self.view()
        mine = [perm for perm in view.creatures(self.seat) if perm.power > 0]
        for perm in mine:
            pump_perm(self.game_id, perm.id, view.turn, perm.power, max(0, perm.toughness))
        if mine:
            self.parts.append('dobrou o poder e a resistência das criaturas até o fim do turno')

    def do_charge_up(self, effect, spell):
        """O que ganham os atacantes deste ataque."""
        view = self.view()
        ids = {str(item) for item in self.event.get('attackers') or ()}
        mine = [perm for perm in view.creatures(self.seat) if perm.id in ids and not (effect.how == 'others' and perm.id == str(self.self_id))]
        if not mine:
            return
        if effect.amount:
            for perm in mine:
                self.stack(perm, '+1/+1', effect.amount)
            self.parts.append('pôs %d marcador%s +1/+1 em cada atacante' % (effect.amount, '' if effect.amount == 1 else 'es'))
            return
        from .effects import pump_perm
        for perm in mine:
            pump_perm(self.game_id, perm.id, view.turn, effect.power, effect.toughness, effect.keywords)
        self.parts.append('atacantes ganharam %s' % ' e '.join(filter(None, ('+%d/+%d' % (effect.power, effect.toughness) if effect.power or effect.toughness else '', ', '.join(effect.keywords)))))


def value(brain, view, effect, spell=True):
    from .brains import HOLD, NEG
    kind = effect.kind
    if kind == 'climb':
        return 2.0
    if kind == 'prepare':
        return 1.2
    if kind == 'coin':
        from .families import value_of
        return sum(sum(value_of(brain, view, part, spell) for part in mode) for mode in effect.modes) / 2
    if kind == 'peek':
        return (1.6 if effect.how == 'hand' else 0.9) if view.my.library_count > 1 else NEG
    if kind == 'tap_host':
        return 0.3
    if kind == 'level_up':
        perm = V._own(view)
        return 3.2 if perm is not None and level_of(perm) == effect.amount - 1 else NEG
    if kind == 'ring':
        return 1.4 if view.creatures(view.me) else 0.4
    if kind == 'initiative':
        return 4.0
    if kind == 'venture':
        return 1.6
    if kind in ('train', 'ingest'):
        return 1.0
    if kind == 'dread':
        return 2.0 if view.my.library_count > 3 else NEG
    if kind == 'twice':
        perm = V._own(view) if effect.on == 'self' else None
        mine = [perm] if perm is not None else view.creatures(view.me)
        return 0.9 * max((V._count((item.counters or {}).get('+1/+1')) for item in mine), default=0)
    if kind == 'swell':
        return 0.3 * sum(perm.power for perm in view.creatures(view.me) if perm.can_attack) if view.active_seat == view.me and view.phase == 'main1' else (HOLD if spell else 0.5)
    if kind == 'charge_up':
        return 1.0
    return None


from . import common as _common      # as palavras-chave daqui entram na mesma lista de la (phrases.spell_out)
if not any(pattern is SPELLED[0][0] for pattern, _ in _common.SPELLED):
    _common.SPELLED += SPELLED
    _common.WORTH_SPELLING += '|' + WORTH_SPELLING


# ==================================================================== a parte principal de um gatilho
# O que se perde ao pular a frase so pode ser vantagem do proprio bot: nada de custo, perda, limite ou presente ao oponente
_DOWNSIDE = re.compile(
    r"\b(?:sacrifice|you lose|loses the game|discard|unless|can't|doesn't|don't|skip|instead|to you\b|exile ~|return ~|shuffle ~|remove|tap ~|tap it|flip|unattach|"
    r"only once|once each turn|activate|for each opponent|its owner|their owner|owner's|from your hand on|its controller|(?:that|target|each|an?) (?:player|opponent)s? (?!loses)[a-z]+|"
    r"opponents? may|they may|the rest|those cards|that card|this way|exiled|otherwise|until ~ leaves|ends? the turn|at the beginning|when|whenever|at end of|next)\b", re.I)
_BONUS = re.compile(
    r"^(?:then |also )*(?:if [^.]+?, )?(?:then )?(?:you may )?(?:put |draw |you draw|create |you create|you gain|scry|surveil|proliferate|investigate|untap |add |exile target|destroy target|"
    r"copy |double |it (?:gains?|gets?|deals|connives|explores|can)|~ (?:gains?|gets?|deals|connives|explores|becomes|can)|that creature (?:gains|gets|connives|explores)|they gain|those (?:creatures|tokens) gain|"
    r"creatures you control|return (?:target|up to|another)|transform|attach|goad|amass|incubate|discover|cloak|manifest|roll|you get|you become|each opponent loses|"
    r"target (?:creature you control|opponent loses)|gain|search your library|fight)", re.I)
_BETTER = re.compile(r"^(?:then )?if [^.]+?, (?:(?:instead )?(?:put|draw|create|you gain|you draw|(?:it|~|he|she) (?:gets|deals)) (?:two|three|four|five|six|seven|an additional|X|that many|\+?\d+|[+]\d+/[+]\d+)[^.]*?(?: instead)?|"
                     r"(?:put|draw|create|you gain|(?:it|~) deals) [^.]*? instead|instead (?:put|draw|create|you gain|(?:it|~) deals) [^.]*)$", re.I)
_SAFE_KINDS = frozenset(['draw', 'counters', 'drain', 'drains', 'damage', 'gain', 'tokens', 'scry', 'surveil', 'boost', 'proliferate', 'ramp', 'tutor', 'counted', 'investigate', 'remove',
                         'treasure', 'amass', 'pump', 'named', 'untap', 'connive', 'explore', 'monarch', 'recur', 'bounce', 'team', 'life'])


def bonus_only(sentence):
    """Pular esta frase so tira vantagem de quem controla a carta? (o bot faz o resto e perde o extra)"""
    text = sentence.strip()
    if _BETTER.match(text):
        return not re.search(r"\b(?:sacrifice|lose|discard|exile|unless)\b", re.sub(r'^(?:then )?if [^.]+?, ', '', text, flags=re.I), re.I)
    after = re.sub(r'^(?:then |also )*if [^.]+?, ', '', text, flags=re.I)
    return bool(_BONUS.match(text)) and not _DOWNSIDE.search(after) and not text.endswith('\u2014')


def main_part(trigger, read_effect):
    """Gatilho de varias frases em que so o fim nao foi lido -> (resultado de read_effect, frases puladas), ou None."""
    sentences = C._sentences(trigger.effect_text)
    if len(sentences) < 2 or trigger.modes or re.match(r'you may pay|pay ', trigger.effect_text, re.I):
        return None
    for keep in range(len(sentences) - 1, 0, -1):
        dropped = sentences[keep:]
        if not all(bonus_only(sentence) for sentence in dropped):
            return None                     # so se tira do fim para o comeco, e uma perda no fim proibe tudo
        found = read_effect(replace(trigger, effect_text='. '.join(sentences[:keep]) + '.'))
        if found[0]:
            return (found, '. '.join(dropped)) if all(effect.kind in _SAFE_KINDS for effect in found[0]) else None
    return None


# ==================================================================== auras: em quem vao, e o que emprestam a quem as usa
_HURTS = re.compile(
    r"^(?:At the beginning of the (?:upkeep|end step|draw step) of enchanted (?:creature|permanent)'s controller, |"
    r"When enchanted (?:creature|permanent) (?:is dealt damage|becomes tapped), (?:destroy|sacrifice) |"
    r"Whenever enchanted (?:creature|permanent) (?:becomes tapped|attacks or blocks|attacks|is dealt damage), (?:~ deals|its controller loses|~ deals \d+ damage to that)|"
    r"Enchanted (?:creature|permanent)(?:'s activated abilities can't be activated| can't (?:attack|block)| loses (?:all abilities|flying)| doesn't untap)|"
    r"Enchanted (?:creature|permanent) has \"At the beginning of your upkeep, (?:sacrifice|you lose)|"
    r"(?:\{[^}]+\})+: (?:Tap|Exile|Destroy) enchanted (?:creature|permanent)|Prevent all (?:combat )?damage that would be dealt by enchanted creature|"
    r"When ~ leaves the battlefield, enchanted (?:creature|permanent)'s controller sacrifices)", re.I)
_HELPS = re.compile(
    r"^(?:Whenever enchanted creature (?:attacks|deals (?:combat )?damage|blocks|becomes blocked)[^,]*, (?:you |put |create |draw |it gets \+|each opponent|~ deals|scry|investigate|untap |exile the top)|"
    r"Enchanted (?:creature|permanent) has (?:protection from|hexproof|ward|shroud|\"(?:Whenever ~ |Whenever you|At the beginning of your upkeep, (?:draw|create|put|you gain)|"
    r"(?:\{[^}]+\}(?:, )?)+(?:, [^:\"]+)?: (?:~ deals|~ gets \+|draw|create|target|untap|~ gains|add|regenerate)))|"
    r"Enchanted creature can't be (?:the target|blocked)|(?:\{[^}]+\})+: (?:Untap|Regenerate) enchanted (?:creature|permanent)|(?:\{[^}]+\})+: Enchanted creature (?:gets \+|gains)|"
    r"Creatures you control (?:have|get \+|that are enchanted get \+)|All damage that would be dealt to you is dealt to enchanted creature|"
    r"Prevent all (?:combat )?damage that would be dealt to enchanted creature|When enchanted (?:creature|permanent) dies)", re.I)


@lru_cache(maxsize=4096)
def leaning(name, type_line, text):
    """Em quem a aura vai: 'mine' (ajuda quem a usa), 'theirs' (atrapalha) ou '' (nao da para dizer)."""
    from engine import bonus as B
    good = bad = 0
    for grant in B.read(name, type_line, text).grants:
        if grant.scope != 'attach' or grant.unread:
            continue
        size = grant.power + grant.toughness
        if grant.lose or grant.base or size < 0 or grant.minus:
            bad += 1
        elif size > 0 or any(word not in ('defender', 'cant_block') for word in grant.keywords):
            good += 1
        else:
            bad += 1
    for line in C.clean_text(text or '', name):
        bare = P.plain_line(line)
        bad += bool(_HURTS.match(bare))
        good += bool(_HELPS.match(bare))
    return 'theirs' if bad and not good else 'mine' if good and not bad else ''


def freezes(text):
    """Segura virado quem ela encanta? (a mesa cumpre ao virar o turno: engine.bonus.kept_tapped)"""
    from engine import bonus as B
    return bool(B._STAYS_TAPPED.search(text or ''))


_LENT = re.compile(r"^(?:Enchanted|Equipped) (?:creature|permanent) (?:gets [+-]\d+/[+-]\d+(?:, has [a-z ,]+?,?)? and )?has (?:[a-z ,]+? and )?\"(?P<text>[^\"]+)\"$")
_LENT_ALL = re.compile(r"^(?P<who>(?:Other |Each other |Each )?[A-Za-z ,'-]*? you control) ha(?:ve|s) (?:[a-z ,]+? and )?\"(?P<text>[^\"]+)\"$")


@lru_cache(maxsize=4096)
def lent(name, text):
    """[(None = quem usa a carta | (Filter, menos a propria), habilidades)] que a carta empresta entre aspas (so ativadas que o bot sabe usar)."""
    out = []
    if '"' not in (text or ''):
        return ()
    for line in C.clean_text(text, name):
        bare = P.plain_line(line).rstrip('.')
        match, group = _LENT.match(bare), None
        if match is None:
            match = _LENT_ALL.match(bare)
            if match is None:
                continue
            who = match['who']
            others = bool(re.match(r'^(?:Each )?other ', who, re.I))
            flt = P.group(re.sub(r'^(?:Each )?(?:other )?', '', who, flags=re.I)[:1].lower() + re.sub(r'^(?:Each )?(?:other )?', '', who, flags=re.I)[1:]
                          if re.match(r'^(?:Each )?(?:other )?(?:creatures?|artifacts?|lands?|enchantments?|tokens?|permanents?)\b', who, re.I) else re.sub(r'^(?:Each )?(?:other )?', '', who, flags=re.I))
            if flt is None:
                continue
            group = (flt, others)
        if ': ' not in match['text']:
            continue
        found = tuple(ability for ability in C.bot_abilities(name, 'Creature', match['text'].rstrip('.') + '.')
                      if ability.kind == 'activated' and not any(effect.kind == 'mana' for effect in ability.effects))
        if found:
            out.append((group, found, bare))
    return tuple(out)


def lend(perms):
    """Cada permanente ganha as habilidades que auras, equipamentos e outras cartas lhe dao entre aspas (view.read_table)."""
    for number, source in enumerate(sorted(perms, key=lambda item: item.id)):
        if source.face_down or '"' not in (source.info.text or ''):
            continue
        for group, abilities, _ in lent(source.info.name, source.info.text):
            if group is None:
                hosts = [perm for perm in perms if source.attached_to and perm.id == source.attached_to]
            else:
                hosts = [perm for perm in perms if perm.seat == source.seat and not (group[1] and perm is source) and V.filter_match(group[0], perm, source.seat)]
            for perm in hosts:
                if perm.face_down:
                    continue
                extra = tuple(replace(ability, index=5000 + 40 * number + ability.index) for ability in abilities)
                perm.info = replace(perm.info, abilities=tuple(perm.info.abilities) + extra)


def lends_line(line):
    bare = P.plain_line(line).rstrip('.')
    if '"' not in bare:
        return False
    return any(found[2] == bare for found in lent('~', bare))


def aura_works(info, text):
    """Alguma coisa desta aura acontece mesmo na mesa? (bonus que a mesa soma, habilidade emprestada, segurar virado, gatilho ou entrada)"""
    from engine import bonus as B
    from . import triggers
    if info.etb or freezes(text) or lent(info.name, text):
        return True
    if any(not grant.unread for grant in B.read(info.name, info.type_line, text).grants):
        return True
    if any(ability.effects for ability in info.abilities):
        return True
    return any(ready.effects for ready in triggers.read(info.name, info.type_line, text))
