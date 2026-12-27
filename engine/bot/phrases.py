"""BOT: as frases de efeito que se montam por partes (grupo, contagem, quem sofre), sem Django.

cards.py le frase por frase com um padrao para cada uma. Aqui a frase e desmontada: "creatures you control with
flying" e um GRUPO, "the number of Swamps you control" e uma CONTAGEM, "each opponent" e um JOGADOR, e as mesmas pecas
servem para qualquer verbo. Continua valendo a regra da casa: a frase casa INTEIRA ou nao casa; adjetivo, tipo ou
condicao que nao se conhece recusa a frase.

    group(texto)    -> cards.Filter de permanentes, ou None
    card_group(...) -> cards.Filter de cartas (biblioteca, cemiterio, mao), ou None
    count(texto)    -> contagem (kind, arg, plus) que view.count_value sabe fazer, ou None
    parse(texto)    -> cards.Effect, ou None        (chamado no fim de cards.parse_effect)

Contexto: "that player", "that much" e "that creature" so fazem sentido num gatilho. triggers.py diz o que existe
(`with context(player=True, amount=True)`); fora dele essas palavras recusam a frase.
"""
import re
import threading
from contextlib import contextmanager
from dataclasses import replace
from functools import lru_cache

from . import cards as C

COUNT_MARK = 78        # numero que fica no lugar da contagem ("where X is", "equal to"); effects troca na hora
_N = C._NUM
_local = threading.local()


@contextmanager
def context(**known):
    """O que o acontecimento do gatilho oferece: player (ha um "that player"), amount ("that much")."""
    old = getattr(_local, 'known', {})
    _local.known = known
    try:
        yield
    finally:
        _local.known = old


def common():
    from . import common as found
    from . import wider  # noqa: F401  (acrescenta as palavras-chave dele a common.SPELLED)
    return found


def wider():
    from . import wider as found
    return found


def knows(what):
    return bool(getattr(_local, 'known', {}).get(what))


# ---------------------------------------------------------------- grupos
_TYPES = {'creature': 'creature', 'artifact': 'artifact', 'enchantment': 'enchantment', 'planeswalker': 'planeswalker',
          'land': 'land', 'battle': 'battle'}
_TYPES.update({word + 's': word for word in list(_TYPES)})
_SPELL_TYPES = {'instant': 'instant', 'instants': 'instant', 'sorcery': 'sorcery', 'sorceries': 'sorcery'}
_CONTROL = ((" your opponents control", 'opp'), (" an opponent controls", 'opp'), (" you don't control", 'opp'),
            (" opponents control", 'opp'), (" you control", 'you'))
_SPLIT = re.compile(r', and/or |, or |, and | and/or | or | and |, ')
_WITH = re.compile(
    r'^(?:(?P<stat>power|toughness|mana value) (?P<n>\d+)(?: or (?P<way>greater|less))?'
    r'|(?:a|one or more) (?P<kind>\+1/\+1 |-1/-1 )?counters? on (?:it|them)|(?P<many>\+1/\+1 |-1/-1 )?counters on them'
    r'|(?P<word>[a-z ]+))$')


def _piece(words, spells):
    """Um pedaco da lista ("tapped artifact creatures") -> dict de campos do Filter, ou None."""
    out = {'exclude': [], 'colors': [], 'not_colors': [], 'not_subtypes': [], 'subtypes': [], 'needs': []}
    types, noun = [], False
    known = dict(_TYPES, **_SPELL_TYPES) if spells else _TYPES
    for word in words:
        low = word.lower()
        if low in ('other', 'another'):
            out['others'] = True
        elif low in known and word == low:
            types.append(known[low])
            noun = True
        elif low in ('permanent', 'permanents'):
            noun = True
            out['permanent'] = True
        elif low in ('token', 'tokens') and not spells:
            out['token'] = noun = True
        elif low in ('commander', 'commanders') and not spells:
            out['commander'] = noun = True
        elif low in ('attacking', 'blocking', 'attacking_or_blocking') and not spells:
            out['combat'] = True
        elif low in ('tapped', 'untapped') and not spells:
            out['tapped'] = low == 'tapped'
        elif low == 'legendary':
            out['legendary'] = True
        elif low == 'basic':
            out['needs'].append('basic')
        elif low == 'colorless':
            out['not_colors'].extend('WUBRG')
        elif low in C._COLOR_WORDS:
            out['colors'].append(C._COLOR_WORDS[low])
        elif '/' in low and all(part in C._COLOR_WORDS for part in low.split('/')):       # "white or blue" (common.join_colors)
            out['colors'].append(''.join(C._COLOR_WORDS[part] for part in low.split('/')))
        elif re.fullmatch(r'non-[A-Z][a-z]+', word):
            out['not_subtypes'].append(word[4:])
        elif low.startswith('non'):
            rest = low[3:]
            if rest in _TYPES or rest == 'basic' or (rest == 'token' and not spells):
                out['exclude'].append(rest)
            elif rest in C._COLOR_WORDS:
                out['not_colors'].append(C._COLOR_WORDS[rest])
            elif rest == 'legendary':
                out['legendary'] = False
            else:
                return None
        elif re.fullmatch(r'[A-Z][a-z]+', word) and low not in C._NOT_A_TYPE and C.singular_type(word).lower() not in C._CARD_TYPES:
            out['subtypes'].append(C.singular_type(word))
            noun = True
        else:
            return None
    if not noun or len(out['subtypes']) > 1 or len(out['colors']) > 1:
        return None
    out['colors'] = list(''.join(out['colors']))
    if types:
        out['types'] = [types[-1]]
        if len(types) > 1:
            out['needs'].extend(types)
    return out


_LIFTED = ('others', 'tapped', 'combat')


def _build(piece, **more):
    fields = {key: tuple(value) if isinstance(value, list) else value for key, value in piece.items() if key != 'permanent'}
    fields.update(more)
    return C.Filter(**fields)


def _nouns(text, spells=False):
    """A parte de tipos ("artifact, creature, or Vehicle") -> (Filter, None) ou None."""
    text = text.replace('attacking or blocking', 'attacking_or_blocking')
    pieces = []
    for part in _SPLIT.split(text):
        piece = _piece(part.split(), spells)
        if piece is None:
            return None
        pieces.append(piece)
    if len(pieces) == 1:
        return _build(pieces[0])
    # Lista: "another" e "tapped" do comeco valem para todos; outro adjetivo so se nao houver duvida de quem ele pega
    lifted = {key: pieces[0].pop(key) for key in _LIFTED if key in pieces[0]}
    if any(key in piece for piece in pieces for key in _LIFTED):
        return None
    plain = [set(key for key, value in piece.items() if value not in ([], None)) for piece in pieces]
    if all(keys == {'types'} for keys in plain):
        return C.Filter(types=tuple(dict.fromkeys(piece['types'][0] for piece in pieces)), **lifted)
    if all(keys == {'subtypes'} for keys in plain):
        return C.Filter(subtypes=tuple(piece['subtypes'][0] for piece in pieces), **lifted)
    if len(plain[0] - {'types', 'subtypes', 'permanent'}) and not all(keys - {'types', 'subtypes', 'permanent'} for keys in plain[1:]):
        return None           # "legendary creature or planeswalker": o adjetivo pega os dois?
    return C.Filter(alts=tuple(_build(piece) for piece in pieces), **lifted)


def _narrow(flt, text):
    """A condicao depois do "with": "power 4 or greater", "flying", "a +1/+1 counter on it" -> Filter, ou None."""
    match = _WITH.match(text.strip())
    if not match:
        return None
    if match.group('stat'):
        value, way = int(match.group('n')), match.group('way')
        stat = {'mana value': 'mv'}.get(match.group('stat'), match.group('stat'))
        return replace(flt, **{**({} if way == 'greater' else {stat + '_max': value}), **({} if way == 'less' else {stat + '_min': value})})
    if match.group('word'):
        word = match.group('word').strip()
        if word in C.COMBAT_KEYWORDS:
            return replace(flt, keywords=flt.keywords + (word,))
        return None
    return replace(flt, counter=(match.group('kind') or match.group('many') or 'any').strip())


def group(text):
    """"other creatures you control with flying" / "nontoken artifact" / "non-Human creature" -> Filter, ou None."""
    text = common().join_colors((text or '').strip())
    controller = 'any'
    for phrase, who in _CONTROL:
        if phrase in text + ' ':
            if text.count(phrase) != 1 or controller != 'any':
                return None
            text, controller = text.replace(phrase, '', 1), who
            break
    without = None
    if ' without ' in text:
        text, _, without = text.partition(' without ')
        if without not in C.COMBAT_KEYWORDS:
            return None
    text, _, narrow = text.partition(' with ')
    flt = _nouns(text)
    if flt is None:
        return None
    if narrow:
        flt = _narrow(flt, narrow)
        if flt is None:
            return None
    if without:
        flt = replace(flt, not_keywords=(without,))
    return replace(flt, controller=controller)


def card_group(text):
    """Que carta (fora do campo): "Goblin creature", "basic land", "noncreature, nonland"... -> Filter, ou None."""
    return C.card_filter(text)


def cards_with(what, cond):
    """card_group mais a condicao depois de "card(s) with"."""
    flt = card_group(what)
    if flt is None or not cond:
        return flt
    flt = _narrow(flt, re.sub(r'^with ', '', cond))
    return None if flt is None or flt.keywords or flt.counter else flt


# ---------------------------------------------------------------- contagens
_STAT = r'(power|toughness|mana value)'
_SHORT = {'mana value': 'mv'}
_WHOSE_GRAVE = {'your graveyard': 'you', 'all graveyards': 'all', "your opponents' graveyards": 'opp', "opponents' graveyards": 'opp'}


def _things(text):
    """O que "the number of" ou "for each" conta -> spec com plus 0, ou None."""
    low = text.lower()
    if low in ('opponents you have', 'opponent you have', 'opponent', 'opponents'):
        return ('opponents', '', 0)
    if low in ('card in your hand', 'cards in your hand'):
        return ('hand', '', 0)
    if low in ('basic land type among lands you control', 'basic land types among lands you control'):
        return ('domain', '', 0)
    match = re.match(r'^(?:(.+) )?cards? in (.+)$', text)
    if match:
        who = _WHOSE_GRAVE.get(match.group(2))
        flt = card_group((match.group(1) or '').replace(' and/or ', ' or ')) if who else None
        if flt is None and who and match.group(1):
            flt = card_group(re.sub(r'\band\b', 'or', match.group(1)))
        return ('gravecards', (flt, who), 0) if flt is not None else None
    match = re.match(r'^([a-z]+|\+1/\+1|-1/-1) counters? on (~|it)$', text)
    if match and (match.group(2) == '~' or knows('self')):
        return ('ctr', match.group(1), 0)
    where = 'any'
    if text.endswith(' on the battlefield'):
        text = text[:-len(' on the battlefield')]
    elif not re.search(r'\bcontrols?\b', text):
        return None
    flt = group(text)
    if flt is None or flt.combat:
        return None
    return ('perms', flt if flt.controller != 'any' else replace(flt, controller=where), 0)


def count(text):
    """Contagem escrita por extenso -> (kind, arg, plus), ou None."""
    text = text.strip().rstrip('.')
    if text == "that spell's mana value" and knows('spell'):
        return ('event', 'mv', 0)
    match = re.match(r'^(?:the number of )?(colors among permanents|different powers among creatures) you control$', text)
    if match:
        return ('my colors' if match.group(1).startswith('colors') else 'powers', '', 0)
    if text == 'the number of card types among cards in your graveyard':
        return ('grave types', '', 0)
    if text == 'the mana value of a commander you own on the battlefield or in the command zone':
        return ('commander mv', '', 0)
    if text == 'the number of counters on that creature' and knows('that'):
        return ('that counters', '', 0)
    if text == "the number of cards in target opponent's hand":
        return ('foe hand', '', 0)
    match = re.match(r'^the number of (.+) those opponents control$', text)
    if match:
        flt = group(match.group(1))
        return ('foe perms', flt, 0) if flt is not None and flt.controller == 'any' and not flt.combat else None
    if text == 'the number of hits':
        return getattr(_local, 'known', {}).get('hits')
    old = C.count_spec(text)
    if old is not None or C._GREATEST_POWER.match(text):
        return old or ('max_power', 'creature', 0)
    match = re.match(r'^(?:(\d+|one|two|three) plus (.+)|(.+) plus (\d+|one|two|three))$', text)
    if match:
        spec = count(match.group(2) or match.group(3))
        return (spec[0], spec[1], spec[2] + C.number(match.group(1) or match.group(4))) if spec else None
    match = re.match(r'^(twice|three times|half) (.+?)(, rounded (?:up|down))?$', text)
    if match:
        spec = count(match.group(2))
        if spec is None or (match.group(1) == 'half') != bool(match.group(3)):
            return None
        return ('half', (spec, match.group(3).endswith('up')), 0) if match.group(3) else ('times', (2 if match.group(1) == 'twice' else 3, spec), 0)
    match = re.match(r'^the number of (.+)$', text)
    if match:
        return _things(match.group(1))
    match = re.match(r'^the (?:(greatest|highest) %s among|total %s of) (.+)$' % (_STAT, _STAT), text)
    if match:
        flt = group(match.group(4))
        if flt is None or flt.controller == 'any' or flt.combat:
            return None
        stat = match.group(2) or match.group(3)
        return ('stat', ('max' if match.group(1) else 'sum', _SHORT.get(stat, stat), flt), 0)
    match = re.match(r"^(~'s|its|the sacrificed (?:creature|permanent|artifact|land|enchantment)'s"
                     r"|that (?:creature|permanent|spell|artifact|card)'s) %s$" % _STAT, text)
    if match:
        whose, stat = match.group(1), _SHORT.get(match.group(2), match.group(2))
        if whose == "~'s":
            return ('me', stat, 0)
        if whose.startswith('the sacrificed'):
            return ('paid', stat, 0)
        if whose == 'its' and knows('self'):
            return ('me', stat, 0)
        return ('that', stat, 0) if knows('that') else None
    if text == 'the number of other attacking creatures' and knows('defending'):
        return ('fellows', '', 0)
    if text == 'the hand difference':
        return ('foe lead', 'hand', 0)
    if text == 'your life total':
        return ('life', '', 0)
    if text == 'the number of cards in that player\'s hand' and knows('player'):
        return ('event', 'hand', 0)
    return wider().count(text)


def each(text):
    """O que vem depois de "for each" -> contagem, ou None."""
    text = text.strip().rstrip('.')
    match = re.match(r'^different power among creatures you control$', text)
    if match:
        return ('powers', '', 0)
    match = re.match(r'^(.+) target opponent controls$', text)
    if match:
        flt = group(match.group(1))
        return ('foe perms', flt, 0) if flt is not None and flt.controller == 'any' and not flt.combat else None
    if text in ("spell you've cast this turn", 'spell you cast this turn'):
        return ('spells', '', 0)
    if text == 'hits':                     # "for each creature destroyed this way" (families.follow)
        return getattr(_local, 'known', {}).get('hits')
    old = C._each_phrase(text)
    if old is not None:
        return old
    match = re.match(r'^other (.+)$', text)
    found = _things('other ' + match.group(1) if match else text)
    return found if found is not None else wider().count('the number of ' + text)


# ---------------------------------------------------------------- contagem em volta de um efeito qualquer
_EACH_KINDS = frozenset(['draw', 'gain', 'lose', 'damage', 'drain', 'tokens', 'boost', 'pump', 'counters', 'grow', 'mill', 'scry',
                         'mana', 'hurt', 'mark', 'sweep', 'adapt', 'named'])


def _inner(text):
    """O efeito (ou os dois) de dentro da contagem -> lista de Effect, ou None."""
    text = text.strip()
    effect = C.parse_effect(text)
    if effect is not None:
        return None if effect.cost or effect.kind in ('counted', 'counter') else [effect]
    parts = C._split_compound(text)
    return parts if parts and not any(part.cost or part.kind in ('counted', 'counter') for part in parts) else None


def _with_mark(text, spec):
    """`text` ja com COUNT_MARK no lugar da quantidade."""
    if spec is None:
        return None
    parts = _inner(text)
    if not parts or not any(C._marked(part, COUNT_MARK) for part in parts):
        return None
    if not all(C._marked(part, COUNT_MARK) for part in parts):     # "create a token, then you gain life equal to ...": so a segunda depende da conta
        return C.Effect('group', riders=[C.Effect('counted', count=spec, riders=[part], how='x') if C._marked(part, COUNT_MARK) else part for part in parts])
    return C.Effect('counted', count=spec, riders=parts, how='x')


_EQUAL = (
    (re.compile(r'^(?P<a>(?:.+ )?(?:gains?|loses?)) life equal to (?P<c>.+)$'), '%(a)s 78 life'),
    (re.compile(r'^(?P<a>(?:.+ )?draws?) (?:a number of )?cards equal to (?P<c>.+)$', re.I), '%(a)s 78 cards'),
    (re.compile(r'^(?P<a>(?:.+ )?mills?) (?:a number of )?cards equal to (?P<c>.+)$', re.I), '%(a)s 78 cards'),
    (re.compile(r'^(?P<a>(?:~|it) deals) damage equal to (?P<c>.+?) to (?P<b>(?:any target|target|each|that player|defending player|you).*)$'),
     '%(a)s 78 damage to %(b)s'),
    (re.compile(r'^(?P<a>(?:~|it) deals) damage to (?P<b>.+?) equal to (?P<c>.+)$'), '%(a)s 78 damage to %(b)s'),
    (re.compile(r'^create a number of (?P<b>.+? tokens?(?: with [a-z ,]+)?) equal to (?P<c>.+)$', re.I), 'create 78 %(b)s'),
    (re.compile(r'^put a number of (?P<b>\S+ counters on .+?) equal to (?P<c>.+)$', re.I), 'put 78 %(b)s'),
    (re.compile(r'^add an amount of (?P<b>\{[WUBRGC]\}) equal to (?P<c>.+)$', re.I), 'add 78 %(b)s'),
)


def _counted(text):
    match = re.match(r'^(.+?),? where X is (.+)$', text)
    if match:
        return _with_mark(re.sub(r'\bX\b', str(COUNT_MARK), match.group(1)), count(match.group(2)))
    for pattern, made in _EQUAL:
        match = pattern.match(text)
        if match:
            return _with_mark(made % match.groupdict(), count(match.group('c')))
    match = re.match(r'^for each (.+?), (.+)$', text, re.I) or re.match(r'^(.+) for each (.+)$', text)
    if match:
        what, base = (match.group(1), match.group(2)) if text[:9].lower() == 'for each ' else (match.group(2), match.group(1))
        spec, parts = each(what), _inner(base)
        if spec is None or not parts or any(part.kind not in _EACH_KINDS or part.riders or part.gain for part in parts):
            return None
        return C.Effect('counted', count=spec, riders=parts, how='each')
    if knows('amount') and re.search(r'\bthat (?:much|many)\b', text):
        if re.search(r'\bplus\b|\btwice\b', text) or len(re.findall(r'\bthat (?:much|many)\b', text)) != 1:
            return None
        return _with_mark(re.sub(r'\bthat (?:much|many)\b', str(COUNT_MARK), text), ('event', 'amount', 0))
    return None


# ---------------------------------------------------------------- jogadores
_WHO = r'(?P<who>each opponent|each other player|each player|target player|target opponent|that player|defending player|its controller|that (?:creature|permanent|land|artifact|card)\'s (?:controller|owner)|they|you)'
_WHO_KEY = {'each opponent': 'each_opp', 'each other player': 'each_opp', 'each player': 'each_player', 'target player': 'target',
            'target opponent': 'target', 'that player': 'event', 'defending player': 'event', 'they': 'event', 'you': 'you'}


def who_of(text):
    """'each opponent' -> 'each_opp'; "that player" so num gatilho que tem um jogador; None se nao da para saber."""
    if re.search(r"(?:controller|owner)$", text or '', re.I):
        return 'event' if knows('controller') else None
    key = _WHO_KEY.get((text or '').lower())
    if key == 'event' and not knows('defending' if text.lower() == 'defending player' else 'player'):
        return None
    return key


# ---------------------------------------------------------------- frases
_ON_GROUP = re.compile(r'^(?:(?P<self>~)|each (?P<each>.+)|(?P<up>up to (?P<many>one|two|three|four) )?(?P<other>other |another )?target (?P<one>.+)'
                       r'|(?P<host>(?:equipped|enchanted) creature)|each of (?:up to )?(?P<some>two|three|four) (?P<others>other )?target (?P<those>.+))$', re.I)
_BOTH = frozenset(['+1/+1'])
_HELPS = frozenset(['+1/+1', 'shield', 'flying', 'first strike', 'double strike', 'deathtouch', 'lifelink', 'trample', 'vigilance',
                    'reach', 'hexproof', 'indestructible', 'menace', 'haste'])
_KEYWORD_COUNTERS = _HELPS - {'+1/+1', 'shield'}


def _where(text):
    """Em quem cai: dict(on, target, take, optional), ou None."""
    match = _ON_GROUP.match(text)
    if not match:
        return None
    if match.group('self'):
        return {'on': 'self'}
    if match.group('host'):
        return {'on': 'host'}
    if match.group('each'):
        flt = group(match.group('each'))
        return {'on': 'group', 'target': flt} if flt is not None and flt.controller != 'any' and not flt.combat else None
    flt = group(match.group('one') or match.group('those'))
    if flt is None:
        return None
    if match.group('other') or match.group('others'):
        flt = replace(flt, others=True)
    take = C.number(match.group('many') or match.group('some') or 'one')
    return {'on': 'target', 'target': flt, 'take': take, 'optional': bool(match.group('up') or match.group('some'))}


def _mark(text):
    """put N <tipo> counters on <onde>."""
    match = re.match(r'^put ' + _N + r' (?P<kind>[+-]\d/[+-]\d|[a-z]+(?: strike)?) counters? on (?P<where>.+)$', text, re.I)
    if not match or not C.number(match.group(1)):
        return None
    kind, where = match.group('kind').lower(), _where(match.group('where'))
    if where is None or kind in ('of', 'additional', 'more'):
        return None
    if where['on'] != 'self' and kind not in _HELPS and kind != '-1/-1':
        return None                       # marcador que nao se sabe se ajuda ou atrapalha: so na propria carta
    if kind == '-1/-1' and where['on'] == 'host':
        return None
    return C.Effect('mark', amount=C.number(match.group(1)), how=kind, **where)


def _boost(text):
    """<quem> gets +N/+M [and gains <palavras>] until end of turn, para qualquer grupo ou alvo."""
    match = re.match(r"^(?P<who>.+?) (?:gets? (?P<p>[+-]\d+)/(?P<t>[+-]\d+)(?: and (?:gains? (?P<w>.+?)|(?P<cb>can't be blocked)))?"
                     r"|gains? (?P<only>.+?)|(?P<block>can't block)|(?P<un>can't be blocked)) (?:until end of turn|this turn)$", text)
    if not match:
        return None
    who = match.group('who')
    where = _where(who[:1].lower() + who[1:] if who[:1] in 'TUE' and who.split()[0] in ('Target', 'Up', 'Each', 'Equipped', 'Enchanted') else who)
    if where is None:
        flt = group(re.sub(r'^all ', '', _lower_type(who)))
        if flt is None or flt.combat or re.match(r'^(?:an?|target) ', who, re.I):
            return None
        where = {'on': 'group', 'target': flt}
    words, extra = match.group('w') or match.group('only'), []
    if words:
        parts = [part.strip() for part in re.split(r', and |, | and ', words) if part.strip()]
        if not parts or any(part not in C.COMBAT_KEYWORDS for part in parts):
            return None
        extra = parts
    if match.group('cb') or match.group('un'):
        extra = extra + ['unblockable']
    if match.group('block'):
        extra = ['cant_block']
    power, toughness = int(match.group('p') or 0), int(match.group('t') or 0)
    target = where.get('target')
    if power > 0 and toughness < 0 and where['on'] == 'self' and not extra:
        return C.Effect('boost', power=power, toughness=toughness, on='self')          # effects.value so usa se ela sobrevive
    if power < 0 or toughness < 0:
        if where['on'] not in ('group', 'target') or extra or power > 0 or toughness > 0:
            return None
        if where['on'] == 'target' and where['take'] > 1:
            return None
        if toughness == 0:
            return None                   # so tira poder: nao muda o que o bot faz fora do combate
        if where['on'] == 'target':
            return C.Effect('damage', amount=-toughness, power=power, to='creature', target=target, how='shrink',
                            optional=where.get('optional', False)) if _hits_creatures(target) else None
        return C.Effect('sweep', amount=-toughness, target=target, how='shrink') if _hits_creatures(target) else None
    if 'cant_block' in extra:
        if where['on'] != 'target' and not (where['on'] == 'group' and target.controller == 'opp'):
            return None
        return C.Effect('nofight', keywords=('cant_block',), **where)
    if target is not None:
        if target.controller == 'opp' or where['on'] == 'group' and target.controller != 'you':
            return None
        if not _hits_creatures(target):
            return None
    return C.Effect('boost', power=power, toughness=toughness, keywords=tuple(extra), **where)


def _lower_type(text):
    """'Creatures you control' no comeco da frase -> 'creatures you control' (subtipo continua em maiuscula)."""
    head = text.split(' ')[0]
    if head.lower() in _TYPES or head.lower() in ('other', 'another', 'attacking', 'tapped', 'untapped', 'legendary', 'nontoken', 'permanents', 'all') \
            or head.lower() in C._COLOR_WORDS or head.lower().startswith('non'):
        return head[:1].lower() + text[1:]
    return text


def _hits_creatures(flt):
    if flt is None:
        return False
    if flt.alts:
        return all(_hits_creatures(alt) for alt in flt.alts)
    return flt.types == ('creature',) or bool(flt.subtypes) and flt.subtypes[0] not in C._NOT_CREATURE_TYPES or bool(flt.commander)


def _damage(text):
    match = re.match(r'^(?:~|it|this spell) deals ' + _N + r' damage to (.+)$', text, re.I)
    if not match or not C.number(match.group(1)):
        return None
    amount, where = C.number(match.group(1)), match.group(2)
    who = who_of(re.sub(r"^the player or planeswalker (?:it's|~'s|~ is) attacking$", 'defending player', where))
    if who and who != 'target':
        return C.Effect('hurt', amount=amount, who=who, how='damage')
    match = re.match(r'^each (.+?)(?: and each (opponent|player))?$', where)
    if match and match.group(1) not in ('opponent', 'player'):
        flt = group(match.group(1))
        if flt is None or flt.combat or not (_hits_creatures(flt) or set(flt.types) <= {'creature', 'planeswalker'} and flt.types):
            return None
        return C.Effect('sweep', amount=amount, target=flt, how='damage', who={'opponent': 'each_opp', 'player': 'each_player'}.get(match.group(2), ''))
    match = re.match(r'^up to one target (.+)$', where)
    if match:
        flt = group(match.group(1))
        if flt is not None and flt.types and set(flt.types) <= {'creature', 'planeswalker'}:
            return C.Effect('damage', amount=amount, to='creature', target=flt, optional=True)
    return None


def _tokens(text):
    """Fichas para outro jogador, investigar, juntar exercito, copia de permanente."""
    low = text.lower()
    match = re.match(r'^investigate( twice| three times)?$', low)
    if match:
        token = C.parse_token('create %s Clue token' % {None: 'a', ' twice': 'two', ' three times': 'three'}[match.group(1)])
        return C.Effect('tokens', amount=token['count'], token=token)
    match = re.match(r'^amass (?:([A-Z][a-z]+) )?(\d+)$', text, re.I)
    if match:
        kind = C.singular_type((match.group(1) or 'Zombies').capitalize())
        token = C.parse_token('create a 0/0 black %s Army creature token' % kind)
        return C.Effect('amass', amount=int(match.group(2)), token=token, how=kind)
    match = re.match(r'^' + _WHO + r' (creates? .+)$', text, re.I)
    if match:
        who, token = who_of(match.group('who')), C.parse_token(re.sub(r'^creates?', 'create', match.group(2)))
        if not who or token is None:
            return None
        return C.Effect('tokens', amount=token['count'], token=token) if who == 'you' else C.Effect('gift', token=token, who=who)
    match = re.match(r"^create (?:(a)|(two)) (tapped )?tokens? that(?:'s| are) (?:a copy|copies) of (~|target .+?|equipped creature|enchanted creature)"
                     r"(?:, except (?:it's not|the token isn't|they aren't|it isn't) legendary)?$", text, re.I)
    if match:
        where = _where(match.group(4)[:1].lower() + match.group(4)[1:])
        if where is None:
            return None
        return C.Effect('clone', amount=1 if match.group(1) else 2, tapped=bool(match.group(3)), **where)
    return None


_PLACE = {'on top of': 'top', 'on the bottom of': 'bottom'}


def _move(text):
    """Permanente ou carta que muda de zona."""
    match = re.match(r"^put (up to one )?target (.+?) (on top of|on the bottom of) (?:its owner's|their owner's) library$", text, re.I)
    if match:
        flt = group(match.group(2))
        return C.Effect('remove', how=_PLACE[match.group(3)], target=flt, optional=bool(match.group(1))) if flt is not None else None
    match = re.match(r"^(?:shuffle target (.+?) into its owner's library|the owner of target (.+?) shuffles it into their library)$", text, re.I)
    if match:
        flt = group(match.group(1) or match.group(2))
        return C.Effect('remove', how='shuffle', target=flt) if flt is not None else None
    if re.match(r"^return ~ to (?:its|his|her|their) owner's hand$", text, re.I):
        return C.Effect('leave_self', to='hand')
    match = re.match(r"^return ~ to the battlefield(?P<tap> tapped)?(?: under (?:its owner's|your) control)?(?: with (?:an?|(?P<n>two|three)) (?P<kind>\S+) counters? on it)?$", text, re.I)
    if match and knows('gone'):
        return C.Effect('return_self', tapped=bool(match.group('tap')), how=match.group('kind') or '', amount=C.number(match.group('n') or 'one'))
    match = re.match(r"^return (?:an?|(another)) (.+?) you control to its owner's hand$", text, re.I)
    if match:
        flt = group(match.group(2) + ' you control')
        return C.Effect('pick_up', target=replace(flt, others=bool(match.group(1)))) if flt is not None else None
    match = re.match(r"^gain control of target (.+)$", text, re.I)
    if match:
        until = match.group(1).endswith(' until end of turn')
        flt = group(re.sub(r' until end of turn$', '', match.group(1)))
        if flt is None or flt.controller == 'you' or flt.others:
            return None
        return C.Effect('steal', target=flt, until=until)
    match = re.match(r"^exile (?P<up>up to one )?(?P<other>another |other )?target (?P<what>.+?), then return (?:it|that card|them) to the battlefield under "
                     r"(?P<who>your|its owner's|their owner's|their owners') control$", text, re.I)
    if match:
        flt = group(match.group('what'))
        if flt is None or flt.controller == 'opp':
            return None
        return C.Effect('blink', target=replace(flt, controller='you', others=bool(match.group('other')) or flt.others), optional=True)
    # ---- cemiterio, com qualquer filtro de carta
    match = re.match(r'^(?:return|put) (?:(?P<all>all)|(?P<t>target|up to ' + _N + r' target|an?)) (?P<what>.+? )?cards?(?: (?P<cond>with .+?))? '
                     r'from (?P<whose>your|a) graveyard (?:to|onto) (?P<dest>your hand|the battlefield)(?P<tap> tapped)?(?: under your control)?$', text, re.I)
    if match:
        flt = cards_with((match.group('what') or '').strip(), match.group('cond'))
        amount = 99 if match.group('all') else C.number(match.group(3)) if match.group(3) else 1
        if flt is None or not amount or (match.group('whose').lower() == 'a' and 'hand' in match.group('dest').lower()):
            return None
        to = 'hand' if 'hand' in match.group('dest').lower() else 'battlefield'
        if match.group('whose').lower() == 'a':
            return C.Effect('raise', amount=1, target=flt, tapped=bool(match.group('tap'))) if amount == 1 else None
        return C.Effect('regrow', amount=amount, target=flt, to=to, tapped=bool(match.group('tap')))
    match = re.match(r'^search your library for (?:(an?)|up to ' + _N + r') (?P<what>.+? )?cards?(?: (?P<cond>with .+?))?'
                     r'(?P<reveal>, reveal (?:it|them|that card|those cards))?(?:, put (?:it|them|that card|those cards) '
                     r'(?P<dest>into your hand|onto the battlefield(?P<tap> tapped)?|into your graveyard), then shuffle'
                     r'|, then shuffle and put (?:it|that card|the card) on top)$', text, re.I)
    if match:
        flt = cards_with((match.group('what') or '').strip(), match.group('cond'))
        amount = 1 if match.group(1) else C.number(match.group(2))
        dest = (match.group('dest') or '').lower()
        to = 'top' if not dest else 'hand' if 'hand' in dest else 'graveyard' if 'graveyard' in dest else 'battlefield'
        if flt is None or not amount or (to == 'top' and amount != 1):
            return None
        return C.Effect('tutor', amount=amount, target=flt, to=to, tapped=bool(match.group('tap')), how='reveal' if match.group('reveal') else '')
    match = re.match(r'^put (?:an?|up to ' + _N + r') (?P<what>.+? )?cards? from your hand onto the battlefield( tapped)?$', text, re.I)
    if match and not match.group(1):
        flt = card_group((match.group('what') or '').strip())
        return C.Effect('cheat', amount=1, target=flt, tapped=bool(match.group(3))) if flt is not None else None
    match = re.match(r'^exile (?:up to one )?target (?P<what>.+? )?card from (?:a|an opponent\'s|target player\'s|that player\'s) graveyard$', text, re.I)
    if match:
        flt = card_group((match.group('what') or '').strip())
        return C.Effect('exile_grave', who='card', target=flt) if flt is not None else None
    return None


def _players(text):
    """Vida, descarte, sacrificio, compra e triturar para qualquer jogador."""
    match = re.match(r'^' + _WHO + r' (?P<rest>.+)$', text, re.I)
    if not match:
        return None
    who, rest = who_of(match.group('who')), match.group('rest')
    if not who:
        return None
    found = re.match(r'^(loses?|gains?) ' + _N + r' life(?: and you gain ' + _N + r' life)?$', rest)
    if found and C.number(found.group(2)):
        gain = C.number(found.group(3)) if found.group(3) else 0
        if found.group(1).startswith('gain'):
            if gain or who in ('each_opp', 'event'):
                return None
            return C.Effect('gain', amount=C.number(found.group(2))) if who in ('you', 'target') else None
        return C.Effect('hurt', amount=C.number(found.group(2)), who=who, how='lose', gain=gain)
    if who == 'you':
        return None
    found = re.match(r'^discards ' + _N + r' cards?( at random)?$', rest)
    if found and C.number(found.group(1)) and who != 'each_player':
        return C.Effect('strip', amount=C.number(found.group(1)), who=who, how='random' if found.group(2) else '')
    found = re.match(r'^sacrifices ' + _N + r' (.+?)(?: of their choice)?$', rest)
    if found and C.number(found.group(1)):
        flt = group(found.group(2))
        if flt is None or flt.controller != 'any' or flt.others:
            return None
        return C.Effect('edict', amount=C.number(found.group(1)), target=flt, who=who)
    found = re.match(r'^mills ' + _N + r' cards?$', rest)
    if found and C.number(found.group(1)):
        return C.Effect('mill', amount=C.number(found.group(1)), who=who)
    found = re.match(r'^(discards|shuffles) their hand(?: and graveyard into their library)?, then draws ' + _N + r' cards?$', rest)
    if found and who == 'each_player' and C.number(found.group(2)) and ('graveyard' in rest) == (found.group(1) == 'shuffles'):
        return C.Effect('wheel', amount=C.number(found.group(2)), how='shuffle' if found.group(1) == 'shuffles' else 'discard')
    return None


_MANA = re.compile(r'^add (?:(?P<sym>(?:\{[WUBRGC]\})+)|' + _N + r' (?P<one>\{[WUBRGC]\})|' + _N + r' mana (?P<any>of any (?:one )?color|in any combination of colors))$', re.I)


def _others(text):
    low = text.lower()
    if low == 'you become the monarch':
        return C.Effect('monarch')
    if low in ('transform ~', 'convert ~'):
        return C.Effect('transform', on='self')
    if low == 'tap ~':
        return C.Effect('tap', amount=1, on='self')
    match = _MANA.match(text)
    if match:
        if match.group('sym'):
            symbols = tuple(re.findall(r'\{(.)\}', match.group('sym').upper()))
            return C.Effect('mana', amount=1, keywords=symbols)
        if match.group('one'):
            return C.Effect('mana', amount=C.number(match.group(2)), keywords=(match.group('one').upper()[1],))
        return C.Effect('mana', amount=C.number(match.group(4)), how='any')
    match = re.match(r'^you get ((?:\{E\})+)$', text, re.I)
    if match:
        return C.Effect('named', amount=match.group(1).count('{E}'), how='energy')
    if low == 'you get an experience counter':
        return C.Effect('named', amount=1, how='experience')
    match = re.match(r'^(~|(another )?target creature you control) (explores|connives)$', low)
    if match:
        where = {'on': 'self'} if match.group(1) == '~' else {
            'on': 'target', 'take': 1, 'target': C.Filter(types=('creature',), controller='you', others=bool(match.group(2)))}
        return C.Effect('explore' if match.group(3) == 'explores' else 'connive', amount=1, **where)
    match = re.match(r'^tap (?:(?P<all>all) (?P<g>.+)|up to ' + _N + r' (?P<o>other )?target (?P<t>.+))$', text, re.I)
    if match:
        flt = group(match.group('g') or match.group('t'))
        if flt is None or flt.controller == 'you' or (match.group('all') and flt.controller != 'opp'):
            return None
        return C.Effect('tap', amount=99 if match.group('all') else C.number(match.group(3)), on='all' if match.group('all') else 'target', target=flt)
    match = re.match(r'^untap (?:all (?P<all>.+)|(?P<x>each) (?P<g>.+))$', text, re.I)
    if match:
        flt = group(match.group('all') or match.group('g'))
        return C.Effect('untap', amount=99, on='all', target=flt) if flt is not None and flt.controller == 'you' and not flt.combat else None
    match = re.match(r'^(tap or untap) target (.+)$', text, re.I)
    if match:
        flt = group(match.group(2))
        if flt is None or flt.controller != 'any':
            return None
        return C.Effect('modal', modes=[[C.Effect('untap', amount=1, on='target', target=flt)], [C.Effect('tap', amount=1, on='target', target=flt)]])
    match = re.match(r'^(untap) (equipped|enchanted) creature$', text, re.I)
    if match:
        return C.Effect('untap', amount=1, on='host')
    match = re.match(r'^double the number of \+1/\+1 counters on (.+)$', text, re.I)
    if match:
        where = _where(match.group(1))
        return C.Effect('double', **where) if where is not None and not (where.get('target') and where['target'].controller == 'opp') else None
    match = re.match(r'^distribute ' + _N + r' \+1/\+1 counters among (?:one, two, or three|one or two|any number of|up to (?:two|three|four|five)) '
                     r'(other )?target (.+)$', text, re.I)
    if match:
        flt = group(match.group(3))
        if flt is None or flt.controller == 'opp' or not C.number(match.group(1)):
            return None
        return C.Effect('mark', amount=C.number(match.group(1)), how='+1/+1', on='target', take=1, target=replace(flt, others=bool(match.group(2))))
    match = re.match(r'^bolster (\d+)$', low)
    if match:
        return C.Effect('bolster', amount=int(match.group(1)))
    match = re.match(r'^remove ' + _N + r' ([a-z]+|\+1/\+1|-1/-1) counters? from ~$', text, re.I)
    if match and C.number(match.group(1)):
        return C.Effect('mark', amount=-C.number(match.group(1)), how=match.group(2).lower(), on='self')
    match = re.match(r'^(~|(?:another )?target creature you control) deals damage equal to its power to (?:up to one )?(?:other |another )?target (.+)$', text)
    if match:
        flt = group(match.group(2))
        if flt is not None and set(flt.types) <= {'creature', 'planeswalker'} and flt.types and flt.controller == 'opp':
            return C.Effect('fight', how='bite', on='self' if match.group(1) == '~' else '')
    return None


def _condition(text):
    """"if <condicao que se confere>, <efeito>" e "<efeito> if <condicao>" -> o efeito com `need`."""
    match = re.match(r'^if (.+?), (.+)$', text, re.I)
    if match:
        need, rest = C.read_need(match.group(1)), match.group(2)
    else:
        match = re.match(r'^(.+?) if (you .+)$', text)
        if not match or ' instead' in text:
            return None
        need, rest = C.read_need(match.group(2)), match.group(1)
    if need is None or re.search(r'\binstead\b', rest):
        return None
    parts = _inner(rest)
    if not parts:
        may = re.match(r'^you may (.+)$', rest)
        parts = _inner(may.group(1)) if may else None
        if not parts or any(part.kind not in C._MAY_KINDS for part in parts):
            return None
        for part in parts:
            part.optional = True
    if len(parts) == 1:
        if parts[0].need is not None:
            return None
        parts[0].need = need
        return parts[0]
    return C.Effect('group', riders=parts, need=need)


def _many_targets(text):
    match = re.match(r'^(destroy|exile) (?:any number of target|up to ' + _N + r' (other )?target) (.+)$', text, re.I)
    if match:
        flt = group(match.group(4))
        amount = C.number(match.group(2)) if match.group(2) else 20
        if flt is None or not amount:
            return None
        return C.Effect('remove', how=match.group(1).lower(), target=replace(flt, others=bool(match.group(3)) or flt.others), amount=amount, optional=True)
    match = re.match(r"^(destroy|exile) up to one (other |another )?target (.+)$", text, re.I)
    if match:
        flt = group(match.group(3))
        if flt is None:
            return None
        return C.Effect('remove', how=match.group(1).lower(), target=replace(flt, others=bool(match.group(2)) or flt.others), optional=True)
    return None


_READERS = (_counted, _damage, _mark, _boost, _tokens, _move, _players, _others, _many_targets, _condition)


def parse(text):
    """Uma frase que cards.py nao leu -> Effect, ou None."""
    text = text.strip()
    if '"' in text and not text.lower().startswith('create'):
        return None
    for reader in _READERS:
        effect = reader(text)
        if effect is not None:
            return effect
    return None


# ---------------------------------------------------------------- condicoes
_LEAST = r'(an?|one|two|three|four|five|six|seven|eight|nine|ten|\d+)( or more| or fewer)?'


def need(text):
    """Condicao que a mesa confere: ('at least' | 'at most', contagem, n) -> effects.need_met; None se nao da."""
    text = text.strip()
    low = text.lower()
    from . import plunder
    found = common().need(text) or plunder.need(text) or wider().need(text)
    if found:
        return found
    if low == "it's your turn":
        return ('turn', 'mine')
    if low == 'you control your commander':
        return ('at least', ('perms', C.Filter(commander=True, controller='you'), 0), 1)
    match = re.match(r'^that player (?:controls more (.+) than you|has more (cards in hand|life) than you)$', text)
    if match and knows('player'):
        flt = group(match.group(1)) if match.group(1) else 'hand' if match.group(2) == 'cards in hand' else 'life'
        if flt is None or match.group(1) and (flt.controller != 'any' or flt.combat):
            return None
        return ('at least', ('player lead', flt, 0), 1)
    match = re.match(r'^an opponent (?:has more (life) than you|has more (cards in hand) than you|controls more (.+) than you)$', text)
    if match:
        flt = group(match.group(3)) if match.group(3) else None
        if match.group(3) and (flt is None or flt.controller != 'any' or flt.combat):
            return None
        return ('at least', ('foe lead', 'life' if match.group(1) else 'hand' if match.group(2) else flt, 0), 1)
    if low == 'you cast this spell during your main phase':
        return ('main', 'mine')
    match = re.match(r'^(\d+) is (\d+) or (more|less)$', low)       # "if X is 5 or more", com a marca no lugar do X
    if match and int(match.group(1)) == C.X_MARK:
        return ('at least' if match.group(3) == 'more' else 'at most', ('number', C.X_MARK, 0), int(match.group(2)))
    match = re.match(r'^there are ' + _LEAST + r' card types among cards in your graveyard$', low)
    if match and C.number(match.group(1)):
        return ('at least', ('grave types', '', 0), C.number(match.group(1)))
    if low == "it's not your turn":
        return ('turn', 'other')
    if low in ('you have no cards in hand', 'you have no cards in your hand'):
        return ('at most', ('hand', '', 0), 0)
    if low == 'you have the city\'s blessing':
        return None
    match = re.match(r"^you control (no )?" + _LEAST.replace('(an?|', '(an?|another|') + r' (.+)$', text)
    if match and not match.group(1):
        flt = group(match.group(4))
        if flt is None or flt.controller != 'any' or flt.combat:
            return None
        if match.group(2) == 'another':
            flt = replace(flt, others=True)
        least = C.number(match.group(2)) or 1
        return ('at most' if match.group(3) == ' or fewer' else 'at least', ('perms', replace(flt, controller='you'), 0), least)
    match = re.match(r'^you control (?:no )(.+)$', text)
    if match:
        flt = group(match.group(1))
        return ('at most', ('perms', replace(flt, controller='you'), 0), 0) if flt is not None and flt.controller == 'any' and not flt.combat else None
    match = re.match(r'^you have (\d+) or (more|less) life$', low)
    if match:
        return ('at least' if match.group(2) == 'more' else 'at most', ('life', '', 0), int(match.group(1)))
    match = re.match(r'^an opponent controls ' + _LEAST + r' (.+)$', text)
    if match and (C.number(match.group(1)) or 1) == 1:
        flt = group(match.group(3))
        return ('at least', ('perms', replace(flt, controller='opp'), 0), 1) if flt is not None and flt.controller == 'any' and not flt.combat else None
    match = re.match(r'^(?:there are )?' + _LEAST + r' (?:or more )?(.+? )?cards (?:are )?in your graveyard$', text)
    if match and match.group(2) != ' or fewer':
        flt = card_group((match.group(3) or '').strip())
        return ('at least', ('gravecards', (flt, 'you'), 0), C.number(match.group(1))) if flt is not None else None
    match = re.match(r'^(?:~|it) has (?:(an?)|' + _N + r' or more|(no)) (\S+) counters? on it$', text)
    if match:
        if match.group(3):
            return ('at most', ('ctr', match.group(4), 0), 0)
        return ('at least', ('ctr', match.group(4), 0), C.number(match.group(2)) if match.group(2) else 1)
    return None


def card_nouns(text):
    """card_group sem voltar a cards.card_filter (e ele quem chama)."""
    text = (text or '').strip()
    if re.fullmatch(r'non[a-z]+(?:, non[a-z]+)+', text):
        flt = _nouns(text.replace(',', '') + ' permanent', spells=True)
        return flt if flt is not None and not flt.subtypes else None
    flt = _nouns(text, spells=True)
    if flt is None or flt.others:
        return None
    if re.search(r'\bpermanent\b', text):
        if flt.alts or flt.types:
            return None
        flt = replace(flt, exclude=flt.exclude + ('instant', 'sorcery'))
    return flt


# ---------------------------------------------------------------- frases que falam do efeito anterior
_PRONOUN = re.compile(r"^(?P<then>then )?(?P<you>you )?(?P<head>(?:tap|untap|exile|sacrifice|destroy|transform|regenerate|put .+? counters? on|return) )?"
                      r"(?P<it>it|that creature|that permanent|that token|the token|the creature|this token|they|them|those creatures|those tokens|the tokens|each of them|each of those creatures)\b"
                      r"(?P<rest>.*)$", re.I)
# Efeitos que deixam uma carta em `Applier.last` (a que a proxima frase chama de "it")
LEAVES_LAST = frozenset(['pump', 'boost', 'untap', 'tap', 'grow', 'mark', 'tokens', 'swarm', 'steal', 'raise', 'recur', 'regrow', 'clone',
                         'counters', 'protect', 'cheat', 'charge', 'blink', 'amass', 'legion', 'seize'])
_ABOUT_KINDS = frozenset(['boost', 'untap', 'tap', 'mark', 'counters', 'double', 'sac_self', 'exile_self', 'explore', 'connive', 'nofight', 'fight'])


def about_last(sentence, effects):
    """"It gains haste until end of turn" / "Put a +1/+1 counter on it" logo depois de mexer numa carta -> Effect com about='last'."""
    if not effects:
        return None
    last = effects[-1]
    if last.kind in ('counted', 'group') and last.riders:
        last = last.riders[-1]
    if last.about != 'last' and (last.kind not in LEAVES_LAST or last.on in ('self', 'all') or last.how == 'permanents' and last.on == 'team'
                                 or last.kind in ('recur', 'regrow') and last.to != 'battlefield'):
        return None
    match = _PRONOUN.match(sentence)
    if not match or match.group('you') and match.group('head') is None:
        return None
    rest = re.sub(r'^ get\b', ' gets', re.sub(r'^ gain\b', ' gains', match.group('rest')))
    rest = re.sub(r' and gain ', ' and gains ', rest)
    if rest == ' gains haste':
        rest += ' until end of turn'      # sem prazo no texto: nos turnos seguintes ela ja nao precisa
    text = (match.group('head') or '') + '~' + rest
    if re.search(r'\b(?:it|its|that|those|them|they)\b', rest):
        return None
    match = re.match(r'^~ (?:has|have) (.+)$', text)
    if match and last.kind in ('tokens', 'swarm', 'clone'):
        return None                       # habilidade permanente da ficha
    effect = C.parse_effect(text)
    if effect is None or effect.kind not in _ABOUT_KINDS or effect.on not in ('self', '') or effect.need:
        return None
    effect.about = 'last'
    return effect


def to_controller(sentence, effects):
    """"Destroy target creature. Its controller loses 2 life": so depois de tirar UMA permanente -> Effect com who='that'."""
    last = effects[-1] if effects else None
    if last is None or last.kind != 'remove' or last.target is None or last.on == 'group' or not re.match(r'^(?:its|that \w+\'s) controller ', sentence, re.I):
        return None
    with context(controller=True):
        effect = _players(sentence)
    if effect is None or effect.who != 'event' or effect.kind not in ('hurt', 'strip', 'mill', 'edict'):
        return None
    effect.who = 'that'
    return effect


LEAVES_EXILED = re.compile(r'^if (?:it|that creature|that permanent) would leave the battlefield, exile it instead of putting it anywhere else$', re.I)
_BORROW = re.compile(r'^untap target (?P<what>.+?) and gain control of (?:it|them) until end of turn$', re.I)
_LATER = (
    (re.compile(r"^(?P<do>.+?) at the beginning of the next end step$", re.I), 'end'),
    (re.compile(r"^at the beginning of the next end step, (?P<do>.+)$", re.I), 'end'),
    (re.compile(r"^(?P<do>.+?) at the beginning of the next turn's upkeep$", re.I), 'upkeep'),
    (re.compile(r"^at the beginning of the next turn's upkeep, (?P<do>.+)$", re.I), 'upkeep'),
)


def later(sentence, effects):
    """"Sacrifice it at the beginning of the next end step" -> Effect('later') com o que fazer em `riders`."""
    for pattern, when in _LATER:
        match = pattern.match(sentence)
        if not match:
            continue
        text = match.group('do')
        inner = about_last(text, effects) if effects else None
        if inner is None:
            back = re.match(r"^return (?:it|that card|the exiled card|those cards|them) to the battlefield under (?:its owner's|your|their owner's|their owners') control$", text, re.I)
            if back and effects and effects[-1].kind == 'remove' and effects[-1].how == 'exile' and not effects[-1].riders:
                effects[-1].to = 'back'          # o aplicador guarda quem exilou para devolver
                inner = C.Effect('come_back', about='last')
            else:
                inner = C.parse_effect(text)
                if inner is None or re.search(r'\b(?:it|that|those|them)\b', text) or inner.kind not in ('draw', 'sac_self', 'exile_self', 'leave_self', 'gain'):
                    return None
        return C.Effect('later', to=when, riders=[inner], about=inner.about)
    return None


_PLUCK_1 = re.compile(r'^(target opponent|target player|that player|look at target (?:opponent|player)\'s hand)(?: reveals (?:their|his or her) hand)?$', re.I)
_PLUCK_2 = re.compile(r'^you choose an? (?P<what>.+? )?card(?: (?P<cond>with .+?))? from it$', re.I)
_PLUCK_3 = re.compile(r'^(?:(?:that player|they) discards? that card|(?P<exile>exile that card))$', re.I)
_SEEK_1 = re.compile(r'^reveal cards from the top of your library until you reveal an? (?P<what>.+? )?card$', re.I)
_SEEK_2 = re.compile(r'^put that card (?P<to>into your hand|onto the battlefield) and the rest on the bottom of your library(?: in (?:a random|any) order)?$', re.I)
_THREAT = re.compile(r'^gain control of target (?P<what>.+?) until end of turn$', re.I)
_BOTTOM = re.compile(r'^(?:then )?put the rest (?P<rest>into your graveyard|on the bottom of your library(?: in (?:any|a random) order)?)$', re.I)
_LOOK = re.compile(r'^(?:look at|reveal) the top ' + _N + r' cards of your library$', re.I)
_TAKE = re.compile(
    r'^(?:you may )?(?:reveal|put) (?:an?|up to ' + _N + r'|(?P<all>all)) (?P<what>.+? )?cards?(?: (?P<cond>with .+?))? from among them'
    r'(?: and put (?:it|them)| and put (?:that card|those cards))? (?P<dest>into your hand|onto the battlefield(?P<tap> tapped)?)$', re.I)


def grouped(sentences, position):
    """Efeitos de varias frases que cards._parse_group nao leu -> ([Effect], quantas frases), ou (None, 0)."""
    first = sentences[position]
    borrowed = _BORROW.match(first)
    if borrowed:
        effect = C.parse_effect('Gain control of target %s until end of turn' % borrowed.group('what'))
        return ([effect, C.Effect('untap', on='self', about='last')], 1) if effect is not None else (None, 0)
    second = sentences[position + 1] if position + 1 < len(sentences) else ''
    third = sentences[position + 2] if position + 2 < len(sentences) else ''
    match = _PLUCK_1.match(first)
    if match and second:
        chosen, gone = _PLUCK_2.match(second), _PLUCK_3.match(third)
        who = 'event' if match.group(1).lower() == 'that player' else 'target'
        if chosen and gone and (who != 'event' or knows('player')):
            flt = cards_with((chosen.group('what') or '').strip(), chosen.group('cond'))
            if flt is None:
                return None, 0
            return [C.Effect('pluck', amount=1, target=flt, who=who, how='exile' if gone.group('exile') else '')], 3
        return None, 0
    match = _SEEK_1.match(first)
    if match and _SEEK_2.match(second):
        flt = card_group((match.group('what') or '').strip())
        if flt is None:
            return None, 0
        return [C.Effect('seek', target=flt, to='hand' if 'hand' in _SEEK_2.match(second).group('to').lower() else 'battlefield')], 2
    match = _LOOK.match(first)
    if match and C.number(match.group(1)):
        taken, rest = _TAKE.match(second), _BOTTOM.match(third)
        if taken and rest:
            flt = cards_with((taken.group('what') or '').strip(), taken.group('cond'))
            many = 99 if taken.group('all') else C.number(taken.group(1)) if taken.group(1) else 1
            if flt is None or not many:
                return None, 0
            return [C.Effect('dig', amount=C.number(match.group(1)), take=many, target=flt, tapped=bool(taken.group('tap')), optional=True,
                             to='hand' if 'hand' in taken.group('dest').lower() else 'battlefield',
                             how='graveyard' if 'graveyard' in rest.group('rest').lower() else 'bottom')], 3
    match = re.match(r'^look at the top card of your library$', first, re.I)
    if match:
        land = re.match(r"^if it's a land card, you may put it onto the battlefield( tapped)?$", second, re.I)
        other = re.match(r"^(?:otherwise|if you don't put the card onto the battlefield), put it into your hand$", third, re.I)
        if land and other:
            return [C.Effect('top_land', amount=1, tapped=bool(land.group(1)))], 3
        if land:
            return [C.Effect('dig', amount=1, take=1, target=C.Filter(types=('land',)), to='battlefield', tapped=bool(land.group(1)), optional=True, how='top')], 2
        if re.match(r'^you may put that card (?:into your graveyard|on the bottom of your library)$', second, re.I):
            return [C.Effect('scry', amount=1, how='surveil' if 'graveyard' in second else 'scry')], 2
    match = re.match(r"^exile (up to one )?(?:another |other )?target (.+)$", first, re.I)
    if match and re.match(r"^return (?:it|that card) to the battlefield under (?:its owner's|your) control$", re.sub(r'^then ', '', second), re.I):
        effect = C.parse_effect(first + ", then return that card to the battlefield under your control")
        return ([effect], 2) if effect is not None else (None, 0)
    return None, 0


# ---------------------------------------------------------------- dano dividido
def _divided(text):
    match = re.match(r'^(?:~|it) deals ' + _N + r' damage divided as you choose among (?:any number of|up to (?:two|three|four|five)|one, two, or three|one or two) '
                     r'(?P<what>targets|target (?P<g>.+))$', text, re.I)
    if not match or not C.number(match.group(1)):
        return None
    if match.group('what').lower() == 'targets':
        return C.Effect('divide', amount=C.number(match.group(1)), to='any', target=C.Filter(types=('creature',)))
    flt = group(match.group('g'))
    if flt is None or not flt.types or not set(flt.types) <= {'creature', 'planeswalker'}:
        return None
    return C.Effect('divide', amount=C.number(match.group(1)), to='creature', target=flt)


# ---------------------------------------------------------------- vira criatura, prende-se
_BECOMES = re.compile(
    r"^(?P<until>until end of turn, )?~ becomes an? (?P<p>\d+)/(?P<t>\d+) (?P<words>(?:[A-Za-z-]+ )*?)creature(?: with (?P<kw>[a-z][a-z ,]*?))?"
    r"(?: that's still a land)?(?P<end> until end of turn)?$")
_ATTACH = re.compile(r'^attach ~ to (?P<what>it|target .+)$', re.I)
STILL = re.compile(r"^(?:it's|~'s|~ is) still an? (?:land|artifact|enchantment|planeswalker)$", re.I)


def _becomes(text):
    match = _BECOMES.match(text[:1].lower() + text[1:] if text[:5] == 'Until' else text)
    if not match or bool(match.group('until')) == bool(match.group('end')):
        return None
    words = match.group('kw') or ''
    words = re.sub(r'(?:,? and |^)all creature types$', '', words)
    found = C._keyword_list(words) if words else ()
    if found is None:
        return None
    return C.Effect('animate', power=int(match.group('p')), toughness=int(match.group('t')), keywords=tuple(found), on='self')


def _attach(text):
    match = _ATTACH.match(text)
    if not match:
        return None
    if match.group('what').lower() == 'it':
        return C.Effect('attach', about='last')
    flt = group(match.group('what')[7:])
    if flt is None or flt.controller != 'you' or 'creature' not in flt.types:
        return None
    return C.Effect('attach', target=flt)


_READERS = _READERS[:1] + (_divided, _becomes, _attach) + _READERS[1:]


# ---------------------------------------------------------------- nomes de modo e palavras de habilidade
# "Landfall — Whenever...": a palavra em italico nao tem regra. Ficam de fora as que tem (custo, limite ou regra propria)
_RULED_WORDS = frozenset(['Strive', 'Equip', 'Ward', 'Companion', 'Boast', 'Forecast', 'Channel', 'Bloodrush', 'Cycling', 'Escape', 'Flashback',
                          'Kicker', 'Buyback', 'Madness', 'Cumulative upkeep', 'Morph', 'Megamorph', 'Mutate', 'Craft', 'Unearth', 'Encore',
                          'Eternalize', 'Embalm', 'Echo', 'Recover', 'Entwine', 'Splice', 'Splice onto Arcane', 'Spectacle', 'Evoke', 'Cleave',
                          'Impending', 'Offspring', 'Harmonize', 'Warp', 'Mobilize', 'Level up', 'Exhaust', 'Max speed', 'Solved', 'To solve',
                          'Chapter', 'Specialize', 'Reinforce', 'Multikicker', 'Replicate', 'Emerge', 'Bestow', 'Awaken', 'Overload', 'Suspend',
                          'Casualty', 'Prototype', 'Plot', 'Saddle', 'Visit', 'Boost', 'Station', 'Gift', 'Sneak', 'Web-slinging'])
_ABILITY_WORD = re.compile(r"^([A-Z][A-Za-z' -]{2,40}) — (?=[A-Z~{])")


def _many(n, thing):
    return 'a %s' % thing if n == 1 else '%d %ss' % (n, thing)


# Palavras-chave que sao um gatilho ou um efeito escrito por extenso so no lembrete: valem pelo texto inteiro
_SPELLED = (
    (re.compile(r'^Afterlife (\d+)$', re.I), lambda n: 'When ~ dies, create %s with flying.' % _many(n, '1/1 white and black Spirit creature token')),
    (re.compile(r'^Fabricate (\d+)$', re.I), lambda n: 'When ~ enters, choose one \u2014\n\u2022 Put %s on ~.\n\u2022 Create %s.' % (
        _many(n, '+1/+1 counter'), _many(n, '1/1 colorless Servo artifact creature token'))),
    (re.compile(r'^Support (\d+)$', re.I), lambda n: 'When ~ enters, put a +1/+1 counter on each of up to %s other target creatures.' % (
        {1: 'one', 2: 'two', 3: 'three', 4: 'four'}.get(n, str(n)))),
    (re.compile(r'^Prowess$', re.I), lambda n: 'Whenever you cast a noncreature spell, ~ gets +1/+1 until end of turn.'),
    (re.compile(r'^Annihilator (\d+)$', re.I), lambda n: 'Whenever ~ attacks, defending player sacrifices %s of their choice.' % _many(n, 'permanent')),
    (re.compile(r'^(?:Riot|Unleash)$', re.I), lambda n: '~ enters with a +1/+1 counter on it.'),        # das duas opcoes, a que sempre vale
    (re.compile(r'^Modular (\d+)$', re.I), lambda n: '~ enters with %s on it.' % _many(n, '+1/+1 counter')),
    (re.compile(r'^Living weapon$', re.I), lambda n: 'When ~ enters, create a 0/0 black Phyrexian Germ creature token, then attach ~ to it.'),
    (re.compile(r'^For Mirrodin!$', re.I), lambda n: 'When ~ enters, create a 2/2 red Rebel creature token, then attach ~ to it.'),
    (re.compile(r'^Job select$', re.I), lambda n: 'When ~ enters, create a 1/1 colorless Hero creature token, then attach ~ to it.'),
    (re.compile(r'^Toxic (\d+)$', re.I), lambda n: 'Whenever ~ deals combat damage to a player, that player gets %s.' % _many(n, 'poison counter')),
    (re.compile(r'^Melee$', re.I), lambda n: 'Whenever ~ attacks, it gets +1/+1 until end of turn.'),      # o bot ataca um jogador por vez
    (re.compile(r'^Evolve$', re.I), lambda n: 'Whenever another creature you control enters, evolve.'),
    (re.compile(r'^Dethrone$', re.I), lambda n: 'Whenever ~ attacks, dethrone.'),
    (re.compile(r'^Battle cry$', re.I), lambda n: 'Whenever ~ attacks, battle cry.'),
    (re.compile(r'^Mentor$', re.I), lambda n: 'Whenever ~ attacks, mentor.'),
    (re.compile(r'^Exalted$', re.I), lambda n: 'Whenever a creature you control attacks alone, that creature gets +1/+1 until end of turn.'),
    (re.compile(r'^Persist$', re.I), lambda n: 'When ~ dies, persist.'),
    (re.compile(r'^Undying$', re.I), lambda n: 'When ~ dies, undying.'),
    (re.compile(r'^Ravenous$', re.I), lambda n: '~ enters with %d +1/+1 counters on it.\nWhen ~ enters, if %d is 5 or more, draw a card.' % (C.X_MARK, C.X_MARK)),
    (re.compile(r'^Vanishing (\d+)$', re.I), lambda n: '~ enters with %s on it.\nAt the beginning of your upkeep, vanish.' % _many(n, 'time counter')),
    (re.compile(r'^Extort$', re.I), lambda n: 'Whenever you cast a spell, you may pay {W/B}. If you do, each opponent loses 1 life. '
                                              'You gain life equal to the life lost this way.'),
)
_ENTER_TAPPED = re.compile(r'^(?P<what>(?:nonbasic )?[a-z]+(?:(?:, |,? and )(?:nonbasic )?[a-z]+)*) your opponents control enter tapped\.?$', re.I)
_WORTH_SPELLING = re.compile(r'\b(?:afterlife|fabricate|support|prowess|annihilator|riot|unleash|modular|living weapon|for mirrodin|job select|extort'
                             r'|toxic|melee|evolve|dethrone|battle cry|mentor|exalted|persist|undying|ravenous|vanishing|exiled cards?)\b'
                             r'|opponents control enter tapped', re.I)


# Fiend Hunter: o par "quando entra, exile" / "quando sai, devolva" e a mesma prisao de Banishing Light, em duas linhas
_BORROWED = re.compile(r"^(?P<head>When (?P<me>[^,\n]+?) enters(?: the battlefield)?, (?:you may )?)exile (?P<what>(?:another |up to one (?:other )?)?target [^.\n]+)\.\n"
                       r"When (?P=me) leaves the battlefield, return the exiled card to the battlefield under its owner's control\.?$", re.M)


# Linhas que so existem em uma ou duas cartas, trocadas antes da leitura por algo que o bot sabe (plunder.py)
_REWRITE = (
    # Outpost Siege e irmaos: das duas escolhas o bot fica sempre com Khans (a que rende sem depender de nada)
    (re.compile(r'^As [^\n]+? enters(?: the battlefield)?, choose Khans or Dragons\.\n(?:\u2022 )?Khans \u2014 (?P<a>[^\n]+)\n(?:\u2022 )?Dragons \u2014 [^\n]+$', re.M), r'\g<a>'),
    (re.compile(r'^\{X\}: Destroy each nonland permanent with mana value X whose controller was dealt combat damage by [^\n]+? this turn\. Activate only once each turn\.$', re.M),
     'Whenever ~ deals combat damage to a player, hellkite.'),
    (re.compile(r'(?<= attacks, )s?he (?=deals damage equal to )'), 'it '),
)
_REWRITE += (
    # "Enchanted creature has menace and "Whenever this creature ...": o gatilho dado vira o gatilho de quem veste
    (re.compile(r'^(?P<who>Enchanted|Equipped) creature (?P<gets>gets [+-]\d+/[+-]\d+)?(?P<and> and )?(?P<has>has )(?P<words>[a-z ,]+? and )?"Whenever this creature (?P<rest>[^"]+?)\.?"(?: \([^\n]*\))?$', re.M),
     lambda match: ('%s creature %s\n' % (match['who'], ' and '.join(filter(None, (match['gets'], match['words'] and 'has ' + match['words'][:-5])))) if match['gets'] or match['words'] else '')
     + 'Whenever %s creature %s.' % (match['who'].lower(), match['rest'])),
    (re.compile(r'(?<=deals )(?P<n>\d+|X) damage to target player(?: or planeswalker)?\. That player(?: or that planeswalker\'s controller)? discards ', re.I), r'\g<n> damage to target opponent. That player discards '),
    # Custo a mais que e opcional: o bot nunca paga, entao a parte que depende dele nao acontece
    (re.compile(r'^As an additional cost to cast this spell, you may waterbend [^\n]+\n(?P<body>[^\n]*?) If this spell\'s additional cost was paid, [^.\n]+\.', re.M), r'\g<body>'),
    (re.compile(r'^Lands you control gain all basic land types until end of turn\.\n', re.M), ''),
    (re.compile(r'^The owner of (?P<what>target [^\n]+?) puts it into their library second from the top or on the bottom\.', re.M), r"Put \g<what> on the bottom of its owner's library."),
    (re.compile(r', you may draw (?P<n>a|two|three) cards?\. If you do, discard (?P<d>a|two) cards?\.'),
     lambda match: ', draw %s card%s, then discard %s card%s.' % (match['n'], '' if match['n'] == 'a' else 's', match['d'], '' if match['d'] == 'a' else 's')),
    (re.compile(r"^Whenever an? (?P<who>[A-Z][a-z]+) you control attacks, choose one that hasn't been chosen this turn \u2014", re.M), 'Whenever one or more \\g<who>s you control attack, choose one \u2014'),
    (re.compile(r"gains haste until end of turn and can't be blocked this turn"), "can't be blocked this turn"),
    (re.compile(r'^Commander creatures you own have "Whenever this creature attacks a player, (?P<rest>[^"]+?)\.?"(?: \([^\n]*\))?$', re.M), r'Whenever a commander you control attacks, \g<rest>.'),
    (re.compile(r'\nParadigm(?: \([^\n]*\))?$', re.M), ''),
    (re.compile(r'^Reveal cards from the top of your library until you reveal a creature card\. Put that card into your hand [^\n]*? When you reveal a creature card this way, put X \+1/\+1 counters on target creature you control, [^\n]+$', re.M), 'Whistle.'),
    (re.compile(r'^Creatures target player controls get \+', re.M), 'Creatures you control get +'),
    (re.compile(r' Put each of those cards into your hand instead if there are three or more Lesson cards in your graveyard\.'), ''),
    (re.compile(r'^Search your library for an instant card with mana value 3, reveal it, and put it into your hand\. Then repeat this process for instant cards with mana values 2 and 1\. Then shuffle\.', re.M),
     ' '.join('Search your library for an instant card with mana value %d, reveal it, put it into your hand, then shuffle.' % n for n in (3, 2, 1))),
)
_WORTH = re.compile(r'has (?:[a-z ,]+ and )?"Whenever this creature|\. That player(?: or that planeswalker\'s controller)? discards |you may waterbend |gain all basic land types'
                    r'|second from the top or on the bottom|Creatures target player controls get|Put each of those cards into your hand instead|repeat this process for instant|hasn.t been chosen this turn|gains haste until end of turn and can.t be blocked|Commander creatures you own have "Whenever|If you do, discard |\nParadigm|When you reveal a creature card this way|choose Khans or Dragons|was dealt combat damage by| attacks, s?he deals damage equal to ')


@lru_cache(maxsize=1)
def _worth_common():
    return re.compile(common().WORTH.lstrip('|'), re.M)


@lru_cache(maxsize=1)
def _worth_wider():
    return re.compile(wider().WORTH.lstrip('|'), re.M)


@lru_cache(maxsize=1)
def _worth_spelled():
    return re.compile(r'\b(?:%s)\b' % common().WORTH_SPELLING, re.I)


def rewrite(text):
    if text and _WORTH.search(text):
        for pattern, made in _REWRITE:
            text = pattern.sub(made, text)
    if text and _worth_wider().search(text):
        text = wider().rewrite(text)
    if text and _worth_common().search(text):
        for pattern, made in common().REWRITE:
            text = pattern.sub(made, text)
    return text


def spell_out(text):
    """O texto da carta com as palavras-chave de _SPELLED trocadas pela frase que elas querem dizer."""
    text = rewrite(text)
    if not text or not (_WORTH_SPELLING.search(text) or _worth_spelled().search(text)):
        return text
    text = _BORROWED.sub(r'\g<head>exile \g<what> until \g<me> leaves the battlefield.', text)
    out = []
    for raw in text.split('\n'):
        line = re.sub(r'\s*\([^()]*\)', '', raw).strip()
        entered = _ENTER_TAPPED.match(line)
        if entered:
            words = re.split(r', and |, | and ', entered.group('what').lower())
            single = [re.sub(r's$', '', word) for word in words]
            single[0] = ('an ' if single[0][0] in 'aeiou' else 'a ') + single[0]
            if len(single) == 2 and 'nonbasic' not in single[1]:
                single = [' or '.join(single)]
            out.extend('Whenever %s an opponent controls enters, tap it.' % (word if word[:2] == 'a ' or word[:3] == 'an ' else 'a ' + word)
                       for word in single)
            continue
        kept, extra = [], []
        parts = [part.strip() for part in line.split(',')]
        for part in parts:
            for pattern, write in _SPELLED:
                match = pattern.match(part)
                if match:
                    extra.append(write(int(match.group(1)) if match.groups() else 0))
                    break
            else:
                for pattern, write in common().SPELLED:
                    match = pattern.match(part)
                    if match:
                        extra.append(write(*match.groups()))
                        break
                else:
                    kept.append(part)
        if not extra:
            out.append(raw)
            continue
        if kept:
            out.append(', '.join(kept))
        out.extend(extra)
    return '\n'.join(out)


_SHARED = re.compile(r"^(?P<who>each opponent|each other player|each player|that player|defending player|you|any number of target (?:players|opponents) each) "
                     r"(?P<first>.+?),? and (?P<second>(?:loses?|gains?|discards?|sacrifices?|mills?|draws?|creates?|adds?|gets?) .+)$", re.I)


def shared(sentence):
    """"Each opponent discards two cards and loses 2 life": o mesmo jogador nas duas metades -> [Effect], ou None."""
    match = _SHARED.match(sentence)
    if not match:
        return None
    who, halves = match.group('who'), [match.group('first'), match.group('second')]
    if who.lower().startswith('any number'):
        who = 'each opponent'                 # escolher todos os oponentes e sempre permitido
        halves = [re.sub(r'^(lose|gain|discard|sacrifice|mill|draw|create)\b', r'\1s', half) for half in halves]
    heads = ['', ''] if who.lower() == 'you' else [who + ' ', who + ' ']
    found = []
    for head, half in zip(heads, halves):
        effect = C.parse_effect(head + half)
        if effect is None and not head:
            effect = C.parse_effect('you ' + half)
        if effect is None or effect.cost:
            return None
        found.append(effect)
    return found


def plain_line(line):
    """A linha sem a palavra de habilidade ("Landfall — ")."""
    match = _ABILITY_WORD.match(line)
    if match and match.group(1) not in _RULED_WORDS and not re.match(r'^[IVX]+$', match.group(1)):
        return line[match.end():]
    return line


def plain_mode(line):
    """O texto de um modo sem o marcador e sem o nome dele ("• Sell Contraband — ")."""
    text = line.lstrip('• ').strip()
    match = re.match(r"^[A-Z][^—{}.]{2,40} — (?=[A-Z~])", text)
    return text[match.end():] if match else text


# ---------------------------------------------------------------- o texto de um gatilho
_ONCE = re.compile(r'^(?:This ability triggers|Do this) only once (?:each|per) turn$', re.I)
_SUBJECT = re.compile(r"^(?P<then>then )?(?P<head>(?:attach|tap|untap|exile|sacrifice|destroy|transform|put .+? counters? on|return|you may (?:tap|untap|exile|sacrifice|put .+? counters? on|return|have)|have) )?"
                      r"(?P<it>it|that creature|that permanent|that artifact|that enchantment|that card|that land|that token)(?P<rest>(?:'s)?\b.*)$", re.I)


def with_subject(sentences):
    """Troca por "~" o "it" / "that creature" que e a carta do acontecimento. -> (frases, trocou?)"""
    out, used, moved = [], False, False
    for sentence in sentences:
        if not moved:
            match = _SUBJECT.match(sentence)
            if match and re.match(r"'s (?:controller|owner)\b", match.group('rest')):
                match = None                  # quem controla a carta, nao a carta (who_of cuida)
            if match and not re.search(r"\b(?:it|that creature|them|they)\b", match.group('rest')):
                sentence = (match.group('then') or '') + (match.group('head') or '') + '~' + match.group('rest')
                sentence = re.sub(r'\bhave ~ (deal|fight|get|gain)\b', r'~ \1s', sentence)
                used = True
        if re.search(r'\btarget\b|\bcreate\b|\bsearch\b|\breveal\b|\blook at\b', sentence, re.I):
            moved = True                  # dai para a frente "it" pode ser o alvo ou a ficha (about_last cuida)
        out.append(sentence)
    return out, used


class Told:
    """Um gatilho lido: effects, optional, uses (a frase falava do "it" do acontecimento), limit, need."""
    __slots__ = ('effects', 'optional', 'uses', 'limit')

    def __init__(self, effects=(), optional=False, uses=False, limit=0):
        self.effects, self.optional, self.uses, self.limit = list(effects), optional, uses, limit


def _all_effects(effects):
    for effect in effects:
        yield effect
        yield from _all_effects(effect.riders)


def tell(text, modes=(), subject='', **known):
    """O efeito de um gatilho -> Told (effects vazio quando alguma frase nao foi lida inteira).

    subject  'self': "it" e a propria permanente; 'other': e a carta do acontecimento; '': nao da para saber.
    known    o que o acontecimento oferece (ver `context`)."""
    if re.match(r'^choose one —$', text.strip(), re.I):
        read = []
        for mode in modes:
            told = tell(plain_mode(mode), subject=subject, **known)
            if told.effects and not told.uses:
                read.append(told.effects)
        return Told([C.Effect('modal', modes=read)] if read else ())
    match = re.match(r"^choose one that hasn't been chosen( this turn)? \u2014$", text.strip(), re.I)
    if match:
        told = tell('choose one \u2014', modes, subject, **known)
        for effect in told.effects:          # cada modo uma vez (por turno, ou para sempre): Applier.do_modal guarda quais
            effect.how = 'turn' if match.group(1) else 'ever'
        return told
    match = re.match(r'^choose (two|one or more|one or both|up to (one|two|three|four)) \u2014$', text.strip(), re.I)
    if match:
        read = []
        for mode in modes:
            told = tell(plain_mode(mode), subject=subject, **known)
            if told.effects and not told.uses:
                read.append(told.effects)
        exact = match.group(1).lower() == 'two'
        if not read or exact and len(read) < 2:
            return Told()
        many = 2 if exact else C.number(match.group(2)) if match.group(2) else 9
        return Told([C.Effect('modal', modes=read, take=many, how='exact' if exact else 'some')])
    sentences = C._sentences(text)
    from . import repeats
    parts = repeats.resolved_times(sentences)
    if parts is not None:                    # Omnath: "... if this is the first time this ability has resolved this turn"
        effects, uses = [], False
        for when, some in parts:
            told = tell('. '.join(some), subject=subject, **known)
            if not told.effects or told.limit:
                return Told()
            uses = uses or told.uses
            effects.extend([C.Effect('nth', count=when, riders=told.effects)] if when else told.effects)
        return Told(effects, False, uses)
    known['controller'] = bool(known.get('controller')) and 'target' not in text      # "its controller" seria o do alvo
    limit = 0
    if len(sentences) > 1 and _ONCE.match(sentences[-1]):
        sentences, limit = sentences[:-1], 1
    if not sentences:
        return Told()
    condition, optional, uses = None, False, False
    with context(self=subject == 'self', **known):
        match = re.match(r'^if (.+?), (.+)$', sentences[0], re.I)
        if match:
            condition = C.read_need(match.group(1))
            if condition is None:
                return Told()
            sentences = [match.group(2)] + sentences[1:]
        first = sentences[0]
        may = re.match(r'^you may (.+)$', first, re.I)
        if not subject and with_subject(sentences)[1]:
            return Told()                        # "it" e uma carta que ja saiu de campo ou uma de varias
        if subject:
            changed, uses = with_subject(sentences)
            if uses and subject == 'other' and any('~' in sentence for sentence in sentences):
                return Told()                    # duas cartas na mesma frase: a daqui e a do acontecimento
            sentences = changed
            may = re.match(r'^you may (.+)$', sentences[0], re.I)
        tries = [sentences]
        if may:
            optional = True
            tries = [[may.group(1)] + sentences[1:], ['you ' + may.group(1)] + sentences[1:], sentences]
        effects = []
        for attempt in tries:
            found, unread = C.parse_sentences(attempt)
            if found and not unread:
                effects = found
                break
        else:
            # Regra geral das magicas (families.settle): a parte principal lida, o resto que so e escolha ou ajuda
            # fica para a pessoa. Com "you may" na frente, nao: a escolha e da frase inteira
            if not may:
                from . import families
                found, unread = families.settle(sentences)
                left = [effect.how for effect in _all_effects(found) if effect.kind == 'left']
                # "it" sozinho num gatilho pode ser o alvo ou a propria carta: na duvida, a linha inteira fica para a pessoa
                if left and not unread and not any(re.search(r'\b(?:it|them)\b', text) for text in left):
                    effects = found
    if not effects:
        return Told(optional=optional)
    if uses and subject == 'other' and any(effect.target is not None and effect.target.others for effect in effects):
        return Told()
    for effect in effects:
        if condition is not None:
            if effect.need is not None:
                return Told()
            effect.need = condition
        if optional:
            effect.optional = True
    return Told(effects, optional, uses, limit)
