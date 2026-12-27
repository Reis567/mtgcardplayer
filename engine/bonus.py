"""BONUS: o que o texto de uma permanente faz com o poder e a resistencia das criaturas, o tempo todo.

So texto: nada de Django, nada da partida. Quem soma e engine/stats.py.

Regra da casa: a frase so vira conta quando casa INTEIRA com um padrao. A frase que mexe em poder ou
resistencia e nao casa vira um Grant com `unread` verdadeiro: a mesa marca as criaturas que ela pode
alcancar como "ha bonus nao calculado" em vez de mostrar um numero errado como se fosse certo.

Efeito de magica, de habilidade ativada, de gatilho ou "ate o fim do turno" nao e daqui.
"""
import re
from dataclasses import dataclass, replace

from .assist.reader import lines as _lines

_COLORS = {'white': 'W', 'blue': 'U', 'black': 'B', 'red': 'R', 'green': 'G'}
_TYPES = {'creature': 'creature', 'artifact': 'artifact', 'enchantment': 'enchantment', 'land': 'land',
          'planeswalker': 'planeswalker', 'permanent': 'permanent', 'instant': 'instant', 'sorcery': 'sorcery'}
_PLURALS = {'creatures': 'creature', 'artifacts': 'artifact', 'enchantments': 'enchantment', 'lands': 'land',
            'planeswalkers': 'planeswalker', 'permanents': 'permanent'}
_ODD = {'Elves': 'Elf', 'Wolves': 'Wolf', 'Dwarves': 'Dwarf', 'Werewolves': 'Werewolf', 'Mice': 'Mouse', 'Fungi': 'Fungus',
        'Allies': 'Ally', 'Mercenaries': 'Mercenary', 'Harpies': 'Harpy', 'Pegasi': 'Pegasus', 'Oxen': 'Ox',
        'Foxes': 'Fox', 'Sphinxes': 'Sphinx', 'Phoenixes': 'Phoenix', 'Leeches': 'Leech', 'Cyclopes': 'Cyclops',
        'Octopuses': 'Octopus', 'Heroes': 'Hero', 'Nautiluses': 'Nautilus', 'Locuses': 'Locus', 'Children': 'Child'}
# Subtipos que nao sao de criatura: "changeling" nao conta como eles
OTHER_SUBTYPES = frozenset((
    'Aura', 'Equipment', 'Vehicle', 'Treasure', 'Food', 'Clue', 'Blood', 'Fortification', 'Shrine', 'Saga', 'Curse', 'Background',
    'Room', 'Class', 'Case', 'Role', 'Rune', 'Cartouche', 'Gate', 'Desert', 'Locus', 'Town', 'Cave', 'Lair', 'Tower', 'Mine',
    'Plains', 'Island', 'Swamp', 'Mountain', 'Forest', 'Map', 'Powerstone', 'Junk', 'Gold', 'Spacecraft', 'Planet', 'Sphere'))
_NUMBERS = {'a': 1, 'an': 1, 'one': 1, 'two': 2, 'three': 3, 'four': 4, 'five': 5, 'six': 6, 'seven': 7, 'eight': 8,
            'nine': 9, 'ten': 10, 'eleven': 11, 'twelve': 12, 'thirteen': 13, 'fifteen': 15, 'twenty': 20}
KEYWORDS = ('flying', 'first strike', 'double strike', 'deathtouch', 'haste', 'hexproof', 'indestructible', 'lifelink',
            'menace', 'reach', 'shroud', 'trample', 'vigilance', 'defender', 'ward')


@dataclass(frozen=True)
class Match:
    """Grupo de cartas: um OU de grupos de condicoes ("artifact and/or enchantment", "legendary creature").

    Cada condicao e (tipo, valor, nega): 'type', 'sub' (valor = grafias aceitas), 'color', 'colorless',
    'multicolored', 'legendary', 'basic', 'snow', 'token', 'commander', 'chosen' (type/color)."""
    options: tuple


@dataclass(frozen=True)
class Group:
    """Quem: o grupo, de quem e ('you', 'opp', 'all') e se a propria carta fica de fora."""
    match: Match
    who: str = 'all'
    others: bool = False


@dataclass(frozen=True)
class Count:
    """Uma contagem. kind: perm, attached, grave, grave_types, colors, counters, hand, life, devotion,
    domain, greatest_mv, opponents, casts, auras_on, shares, same_name, sum."""
    kind: str
    arg: object = None
    who: str = 'you'
    plus: int = 0
    times: int = 1


@dataclass(frozen=True)
class Grant:
    scope: str                      # 'attach' (quem a segura), 'self', 'field'
    power: int = 0
    toughness: int = 0
    each: object = None             # Count: power e toughness valem por unidade contada
    groups: tuple = ()              # scope 'field': quem recebe (Group); vazio no nao lido = todas de `who`
    who: str = 'all'
    others: bool = False
    when: tuple = ()                # condicoes: ((nome, ...), ...)
    keywords: tuple = ()
    minus: tuple = ()               # palavras que a criatura perde
    base: object = None             # (poder, resistencia) que passam a ser os de base; int ou Count
    lose: bool = False              # perde as habilidades
    unread: bool = False
    text: str = ''

    @property
    def sized(self):
        return bool(self.power or self.toughness or self.base or self.unread)


@dataclass(frozen=True)
class Bonus:
    grants: tuple = ()
    defines: tuple = ()             # (('power' | 'toughness', Count), ...): poder com asterisco
    not_creature: tuple = ()        # ('devotion', letras, n) | ('attached',) | ('counter', nome) | ('unread', texto)
    land: bool = False              # "Enchanted permanent is a colorless Forest land": quem a segura deixa de ser criatura
    choice: str = ''                # 'type' | 'color': o texto depende de uma escolha feita ao entrar

    @property
    def attach(self):
        return tuple(grant for grant in self.grants if grant.scope == 'attach')


# ---------------------------------------------------------------- grupos ("legendary creatures", "artifact and/or enchantment")
def singular(word):
    """Grafias possiveis do subtipo no singular. A linha de tipo da carta e quem decide qual existe."""
    if word in _ODD:
        return (_ODD[word],)
    out = [word]
    if word.endswith('ies'):
        out.append(word[:-1])
    elif word.endswith('s') and not word.endswith('ss'):
        out.append(word[:-1])
    return tuple(out)


def _piece(text):
    """Um lado do "e/ou" -> condicoes, ou None. Precisa dizer um tipo, um subtipo ou ficha."""
    found, head = [], False
    for word in text.split():
        negated = False
        if word.lower().startswith('non-'):
            negated, word = True, word[4:]
        elif word.lower().startswith('non') and word.lower()[3:] in _TYPES or word.lower() in ('nontoken', 'nonlegendary', 'nonbasic'):
            negated, word = True, word[3:]
        low = word.lower()
        kind = _TYPES.get(low) or _PLURALS.get(low)
        if kind:
            found.append(('type', kind, negated))
            head = head or not negated
        elif low in ('token', 'tokens'):
            found.append(('token', True, negated))
            head = head or not negated
        elif low in _COLORS:
            found.append(('color', _COLORS[low], negated))
        elif low in ('colorless', 'multicolored', 'legendary', 'basic', 'snow', 'commander', 'historic'):
            if low == 'historic':
                return None
            found.append((low, True, negated))
            head = head or low == 'commander'
        elif re.match(r"^[A-Z][A-Za-z'-]+$", word):
            found.append(('sub', singular(word), negated))
            head = head or not negated
        else:
            return None
    return tuple(found) if head and found else None


def parse_match(text, joined=False):
    """'Elf creatures' / 'artifact and/or enchantment' / 'Aura and Equipment' -> Match ou None.

    joined: "instant and sorcery" dentro de "cards" tambem e OU (o texto do Magic usa "and" nas listas)."""
    text = re.sub(r'^(?:an?|each) ', '', text.strip())
    parts = [part.strip() for part in re.split(r',? and/or |,? or |,? and |, ', text) if part.strip()]
    options = [_piece(part) for part in parts]
    if not options or any(option is None for option in options):
        return None
    return Match(tuple(options))


_WHO = (
    (re.compile(r'^(.+?) you control$'), 'you'),
    (re.compile(r'^(.+?) (?:your opponents control|an opponent controls|you don\'t control)$'), 'opp'),
    (re.compile(r'^(.+?) on the battlefield$'), 'all'),
)
_CHOSEN = re.compile(r' of the chosen (type|color)$')
_OTHER = re.compile(r'^(?:each )?(?:an)?other ', re.I)
_WITH = re.compile(r'^(.*?[Cc]reatures?(?: you control| your opponents control)?) with (flying|trample|deathtouch|lifelink|haste|vigilance|reach|menace'
                   r'|first strike|double strike|defender|a \+1/\+1 counter on (?:it|them)|\+1/\+1 counters on (?:it|them))$')


def parse_group(text, loose=False):
    """'other Zombies you control', 'Creatures your opponents control', 'Creatures you control of the chosen type'.

    loose: sem dizer de quem, vale para todas ("Creatures of the chosen color")."""
    text = text.strip()
    having = _WITH.match(text)
    if having:      # "Creatures you control with flying", "with a +1/+1 counter on it"
        base, what = parse_group(having.group(1), loose), having.group(2)
        extra = ('counter', '+1/+1', False) if 'counter' in what else ('keyword', what, False)
        return base and Group(Match(tuple(option + (extra,) for option in base.match.options)), base.who, base.others)
    chosen = _CHOSEN.search(text)
    if chosen:
        text = text[:chosen.start()]
    others = bool(_OTHER.match(text))
    text = _OTHER.sub('', text)
    text = re.sub(r'^(?:[Ee]ach|[Aa]ll) ', '', text)
    who = None
    # "creature you control that's a Cat, Elemental, or Beast"
    kinds = re.match(r"^(.*?creatures? you control) that(?:'s| is| are) (?:an? )?((?:[A-Z][A-Za-z]+(?:,? or (?:an? )?|, )?)+)$", text)
    if kinds and not chosen:
        base, more = parse_group(kinds.group(1)), parse_match(re.sub(r'\ban? ', '', kinds.group(2)))
        if base is None or more is None:
            return None
        return Group(Match(tuple(option + extra for option in base.match.options for extra in more.options)), base.who, others)
    for pattern, name in _WHO:
        match = pattern.match(text)
        if match:
            text, who = match.group(1), name
            break
    if who is None:
        if not loose:
            return None
        who = 'all'
    # "Creatures", "Elves" no comeco da frase: a maiuscula do tipo nao pode virar subtipo
    first, _, rest = text.partition(' ')
    if first.lower() in _TYPES or first.lower() in _PLURALS or first.lower() in _COLORS or first.lower() in (
            'legendary', 'nonlegendary', 'colorless', 'commander', 'multicolored', 'nontoken', 'token', 'tokens', 'attacking'):
        text = (first.lower() + ' ' + rest).strip()
    match = parse_match(text)
    if match is None:
        return None
    if chosen:
        match = Match(tuple(option + (('chosen', chosen.group(1), False),) for option in match.options))
    return Group(match, who, others)


# ---------------------------------------------------------------- contagens
_GRAVE_WHO = {'your graveyard': 'you', 'all graveyards': 'all', "your opponents' graveyards": 'opp'}
_GRAVE = r"(your graveyard|all graveyards|your opponents' graveyards)"
_COUNTERS_ON = re.compile(r'^(?:([+-]\d/[+-]\d|[a-z]+(?: [a-z]+)?) )?counters? on (~|it|them|that creature)$')


def parse_count(text):
    """O que vem depois de "for each" ou de "equal to" / "X is" -> Count ou None."""
    text = text.strip().rstrip('.')
    match = re.match(r'^(\d+) plus (.+)$', text) or re.match(r'^(.+?) plus (\d+)$', text)
    if match:
        number, rest = (match.group(1), match.group(2)) if match.group(1).isdigit() else (match.group(2), match.group(1))
        inner = parse_count(rest)
        return Count(inner.kind, inner.arg, inner.who, inner.plus + int(number), inner.times) if inner else None
    if text.startswith('twice '):
        inner = parse_count(text[6:])
        return Count(inner.kind, inner.arg, inner.who, inner.plus * 2, inner.times * 2) if inner else None
    match = re.match(r'^the number of (.+) plus the number of (.+)$', text)
    if match:
        first, second = parse_count(match.group(1)), parse_count(match.group(2))
        return Count('sum', (first, second)) if first and second else None
    text = re.sub(r'^the number of ', '', text)
    match = re.match(r'^(.+) and each (.+)$', text)
    if match:
        first, second = parse_count(match.group(1)), parse_count(match.group(2))
        return Count('sum', (first, second)) if first and second else None
    if text == 'other creature on the battlefield that shares at least one creature type with it':
        return Count('shares')
    if text == 'other creature you control with the same name as that creature':
        return Count('same_name')
    if text == 'your life total':
        return Count('life')
    if text in ('card in your hand', 'cards in your hand'):
        return Count('hand')
    if text in ('opponent you have', 'opponents you have'):
        return Count('opponents')
    if text in ('basic land type among lands you control', 'basic land types among lands you control'):
        return Count('domain')
    if text in ("Aura you control that's attached to a creature", "Auras you control that are attached to creatures"):
        return Count('auras_on')
    if re.match(r"^times? you've cast (?:a|your) commander from the command zone this game$", text):
        return Count('casts')
    match = re.match(r'^your devotion to (\w+)(?: and (?:to )?(\w+))?$', text)
    if match:
        names = [name for name in match.groups() if name]
        return Count('devotion', ''.join(_COLORS[name] for name in names)) if all(name in _COLORS for name in names) else None
    match = re.match(r'^colors? among (.+)$', text)
    if match:
        group = parse_group(match.group(1))
        return Count('colors', group) if group else None
    match = re.match(r'^the greatest mana value among (.+)$', text)
    if match:
        group = parse_group(match.group(1))
        return Count('greatest_mv', group) if group else None
    match = re.match(r'^card types? among cards in ' + _GRAVE + '$', text)
    if match:
        return Count('grave_types', None, _GRAVE_WHO[match.group(1)])
    match = re.match(r'^(?:(.+) )?cards? in ' + _GRAVE + '$', text)
    if match:
        inner = parse_match(match.group(1)) if match.group(1) else None
        if match.group(1) and (inner is None or any(kind not in ('type', 'sub') for option in inner.options for kind, _, _ in option)):
            return None
        return Count('grave', inner, _GRAVE_WHO[match.group(2)])
    match = _COUNTERS_ON.match(text)
    if match:
        return Count('counters', match.group(1), 'self' if match.group(2) == '~' else 'target')
    match = re.match(r'^(.+) attached to (it|~|that creature)$', text)
    if match:
        inner = parse_match(match.group(1))
        return Count('attached', inner, 'self' if match.group(2) == '~' else 'target') if inner else None
    group = parse_group(text)
    return Count('perm', group) if group else None


# ---------------------------------------------------------------- condicoes ("as long as ...")
def _number(word):
    return int(word) if word.isdigit() else _NUMBERS.get(word.lower())


_PERMANENT_CARD = tuple((('type', name, False),) for name in ('artifact', 'battle', 'creature', 'enchantment', 'land', 'planeswalker'))


def _when_more(text):
    """Condicoes menos comuns, todas conferidas com o que a mesa ja tem: mao, vida, cemiterio, titulos, marcadores."""
    if text == 'you have no cards in hand':
        return (('at_most', Count('hand'), 0),)
    match = re.match(r'^you have (?:exactly )?(\w+) or (fewer|more) cards in (?:your )?hand$', text)
    if match and _number(match.group(1)) is not None:
        return (('at_most' if match.group(2) == 'fewer' else 'count', Count('hand'), _number(match.group(1))),)
    if text == 'you have more cards in hand than each opponent':
        return (('hand_lead',),)
    if text == 'you have more life than each opponent':
        return (('life_lead',),)
    match = re.match(r'^(you|an opponent) ha(?:ve|s) (\w+) or less life$', text)
    if match and _number(match.group(2)) is not None:
        return (('low_life', match.group(1) == 'you', _number(match.group(2))),)
    if text in ('your life total is greater than your starting life total', 'you have more life than your starting life total'):
        return (('life_over', 1),)
    match = re.match(r'^an opponent has (\w+) or more cards in (?:their|his or her) graveyard$', text)
    if match and _number(match.group(1)):
        return (('foe_grave', _number(match.group(1))),)
    match = re.match(r'^(?:there are )?(\w+) or more permanent cards (?:are )?in your graveyard$', text)
    if match and _number(match.group(1)):
        return (('count', Count('grave', Match(_PERMANENT_CARD)), _number(match.group(1))),)
    match = re.match(r"^(?:there's|there is) an? (.+? card) in your graveyard$", text)
    if match:
        count = parse_count(match.group(1) + ' in your graveyard')
        return (('count', count, 1),) if count else None
    match = re.match(r"^(?:you're|you are) the monarch$|^you have the (initiative)$", text)
    if match:
        return (('title', match.group(1) or 'monarch'),)
    match = re.match(r'^an opponent controls an? (.+)$', text)
    if match:
        count = parse_count(match.group(1) + ' your opponents control') or parse_count(match.group(1) + 's your opponents control')
        return (('count', count, 1),) if count else None
    match = re.match(r'^you control no (.+)$', text)
    if match and not re.match(r'(?:un)?tapped |other ', match.group(1)):
        count = parse_count(match.group(1) + ' you control')
        return (('at_most', count, 0),) if count else None
    match = re.match(r'^~ has (?:an? )?(?:([a-z]+|\+1/\+1|-1/-1) )?counters? on it$', text)
    if match:
        return (('count', Count('counters', match.group(1), 'self'), 1),)
    match = re.match(r'^~ has no (?:([a-z]+|\+1/\+1) )?counters on it$', text)
    if match:
        return (('at_most', Count('counters', match.group(1), 'self'), 0),)
    if text == '~ is attached to a creature':
        return (('worn',),)
    return None


def _named_subject(when, rest):
    """'as long as it's untapped' depois de '~ has hexproof': o "it" e a propria carta (ou a criatura anexada)."""
    who = '~' if rest.startswith('~ ') else 'enchanted creature' if re.match(r'(?:Enchanted|Equipped) creature ', rest) else ''
    if not who:
        return when
    return re.sub(r"^it has ", who + ' has ', re.sub(r"^it(?:'s| is) ", who + ' is ', when))


def parse_when(text):
    """-> tupla de condicoes, ou None quando a mesa nao sabe conferir."""
    text = text.strip()
    found = _when_known(text)
    if found is None:
        found = _when_more(text)
    if found is None and ' and ' in text:
        # "~ is untapped and you control an Island": as duas metades tem de ser lidas inteiras
        for match in re.finditer(r' and ', text):
            first, second = parse_when(text[:match.start()]), parse_when(text[match.end():])
            if first and second:
                return first + second
    return found


def _when_known(text):
    if text == "it's your turn":
        return (('my_turn',),)
    if text in ('you control your commander', 'you control a commander'):
        return (('commander',),)
    if text == "you have the city's blessing":
        return (('blessing',),)
    match = re.match(r'^you have (?:at least )?(\w+)(?: or more)? life$', text)
    if match and _number(match.group(1)):
        return (('life', _number(match.group(1))),)
    match = re.match(r'^you have at least (\w+) life more than your starting life total$', text)
    if match and _number(match.group(1)):
        return (('life_over', _number(match.group(1))),)
    match = re.match(r'^~ has (\w+) or more ([a-z]+|\+1/\+1) counters on it$', text)
    if match and _number(match.group(1)):
        return (('count', Count('counters', match.group(2), 'self'), _number(match.group(1))),)
    match = re.match(r'^~ is (tapped|untapped|equipped|enchanted)$', text)
    if match:
        if match.group(1) in ('tapped', 'untapped'):
            return ((match.group(1),),)
        word = 'Equipment' if match.group(1) == 'equipped' else 'Aura'
        return (('count', Count('attached', Match(((('sub', (word,), False),),)), 'self'), 1),)
    match = re.match(r'^(?:there are )?(\w+) or more (.+?)(?: are)? in (your graveyard)$', text)
    if match and _number(match.group(1)):
        what = match.group(2)
        count = parse_count('%s in %s' % (what, match.group(3)))
        return (('count', count, _number(match.group(1))),) if count else None
    match = re.match(r'^there are (\w+) or more (card types among cards in your graveyard)$', text)
    if match and _number(match.group(1)):
        return (('count', parse_count(match.group(2)), _number(match.group(1))),)
    match = re.match(r'^(?:you control|there are) (\w+) or more (.+)$', text)
    if match and _number(match.group(1)):
        what = match.group(2)
        count = parse_count(what if what.endswith('on the battlefield') else what + ' you control')
        return (('count', count, _number(match.group(1))),) if count else None
    match = re.match(r'^you control (an?|another) (.+)$', text)
    if match:
        count = parse_count(('other ' if match.group(1) == 'another' else '') + match.group(2) + ' you control')
        return (('count', count, 1),) if count else None
    match = re.match(r'^(?:equipped|enchanted) (?:creature|permanent) is (?:an? )?(.+)$', text)
    if match:
        what = match.group(1)
        inner = parse_match(what if re.search(r'[A-Z]|creature', what) else what + ' creature')
        return (('host', inner),) if inner else None
    return None


# ---------------------------------------------------------------- a frase
_SIZE = re.compile(
    r'^gets? (?:an additional )?([+-])(\d+|X)/([+-])(\d+|X)(?:, where X is (?P<x>.+?))?(?: for each (?P<each>.+?))?'
    r'(?P<tail>(?: and|,) (?:has|have|is|are|can\'t|doesn\'t|loses?|attacks?)\b.*)?$')
_BASE = re.compile(
    r'^(?P<head>(?:(?:loses all abilities and )?(?:is|are) an? [A-Za-z ,]*?with|has|have)) base power and toughness '
    r'(\d+|X)/(\d+|X)(?:, where X is (?P<x>.+?))?(?P<tail>(?:,| and| named)\b.*)?$')
_LAND = re.compile(r'^is an? (?:colorless )?(?:[A-Z][a-z]+ )?land\b(?!.*creature)')
_LOSES_ALL = re.compile(r'\blos(?:es|e) all (?:other )?abilities\b')
_SUBJECT = re.compile(r"^(.+?) (?=(?:also )?(?:gets?|ha(?:s|ve) [a-z, ]+ and gets?|has base|have base|is an? |are |loses all abilities and is)\b)")
_FORBIDDEN_TAIL = re.compile(r'\bgets?\b|\bpower\b(?! \d+ or less)|\btoughness\b|\bas long as\b|\bfor each\b')
# Frase que mexe em poder/resistencia (ou em ser criatura): se nao for lida, tem de aparecer como nao lida
_TOUCHES = re.compile(r'\bgets? (?:an additional )?[+-][\dX]|\bbase power\b|\bbase toughness\b|power and toughness each|'
                      r"(?:power|toughness) (?:is|are)(?: each)? equal to\b|switch|\bis an? \d+/\d+\b|\bis \d+/\d+\b")
# O que nao vale o tempo todo: gatilho, ativada, lealdade, magica, ate o fim do turno
_MOMENT = re.compile(r'^(?:When|Whenever|At)\b|\buntil (?:end of|your next)\b|^[+\u2212-]?\d+: |^0: |\bemblem\b|\bthis turn, |'
                     r'^As ~ enters|^If\b|\bfrom the command zone,')
_ACTIVATED = re.compile(r'^[^"]*?(?:\{[^}]+\}|Sacrifice|Tap|Pay|Discard|Exile|Remove|Return)[^":]*: ')


def _keywords(tail):
    """Palavras-chave que uma cauda da ("and has first strike and ward {2}"): so as de combate, sem as aspas."""
    tail = re.sub(r'"[^"]*"', '', tail or '')
    got, lost = [], []
    for verb, words in re.findall(r"\b(has|have|loses?) ((?:(?!\b(?:has|have|loses?|is|are|can't|doesn't)\b).)+)", tail):
        for part in re.split(r',? and |, ', words):
            word = part.strip().lower()
            word = 'ward' if word.startswith('ward') else word
            if word in KEYWORDS:
                (lost if verb.startswith('lose') else got).append(word)
    if "can't be blocked" in tail and "can't be blocked by" not in tail and "can't be blocked except" not in tail:
        got.append('unblockable')
    if re.search(r"can't (?:attack or )?block\b(?! or)", tail) and "can't be" not in tail:
        got.append('cant_block')
    return tuple(got), tuple(lost)


def _subject(text):
    """'Equipped creature' -> ('attach', ()), '~' -> ('self', ()), 'Other Elves you control' -> ('field', grupos)."""
    text = text.strip()
    low = text.lower()
    if low in ('equipped creature', 'enchanted creature', 'enchanted permanent'):
        return 'attach', ()
    if text == '~':
        return 'self', ()
    groups = []
    for part in re.split(r' and (?=other |each other )', text):
        group = parse_group(part, loose=True)
        if group is None:
            return None
        groups.append(group)
    return 'field', tuple(groups)


def _predicate(scope, groups, text, when, source):
    text = re.sub(r'^also ', '', text.strip())
    # "has first strike and gets +X/+0, where X is ..." -> a mesma coisa na ordem de sempre
    match = re.match(r'^(ha(?:s|ve) [a-z, ]+?),? and (gets? [^"]+)$', text)
    if match:
        inner = _predicate(scope, groups, match.group(2), when, source)
        got, _ = _keywords(' and ' + match.group(1))
        return replace(inner, keywords=inner.keywords + got) if inner else None
    match = _SIZE.match(text)
    if match:
        tail = match.group('tail') or ''
        if _FORBIDDEN_TAIL.search(re.sub(r'"[^"]*"', '', tail)) or re.search(r'"[^"]*\b(?:gets? [+-]\d|base power)', tail):
            return None
        sign_p, power, sign_t, toughness = match.group(1), match.group(2), match.group(3), match.group(4)
        each = None
        if 'X' in (power, toughness):
            if not match.group('x') or match.group('each'):
                return None
            each = parse_count(match.group('x'))
            if each is None:
                return None
            if any(value not in ('X', '0') for value in (power, toughness)):
                return None
            power, toughness = ('1' if power == 'X' else '0'), ('1' if toughness == 'X' else '0')
        elif match.group('x'):
            return None
        elif match.group('each'):
            each = parse_count(match.group('each'))
            if each is None:
                return None
        got, lost = _keywords(tail)
        return Grant(scope, int(sign_p + power), int(sign_t + toughness), each, groups, when=when, keywords=got, minus=lost,
                     text=source)
    match = _BASE.match(text)
    if match:
        power, toughness = match.group(2), match.group(3)
        if 'X' in (power, toughness):
            count = parse_count(match.group('x') or '')
            if count is None:
                return None
        elif match.group('x'):
            return None
        tail = match.group('tail') or ''
        if _FORBIDDEN_TAIL.search(re.sub(r'"[^"]*"', '', tail)):
            return None
        base = tuple(count if value == 'X' else int(value) for value in (power, toughness))
        got, lost = _keywords(tail)
        return Grant(scope, groups=groups, when=when, base=base, keywords=got, minus=lost,
                     lose=bool(_LOSES_ALL.search(text)), text=source)
    match = re.match(r'^(?:has|have) base (power|toughness) (\d+)$', text)
    if match:
        value = int(match.group(2))
        return Grant(scope, groups=groups, when=when, text=source,
                     base=(value, None) if match.group(1) == 'power' else (None, value))
    return None


def _clauses(text):
    """'~ gets +2/+2 and other creatures you control get +2/+2 and have trample' -> as duas frases."""
    pieces = re.split(r' and (?=(?:other [A-Za-z ]*creatures|creatures|equipped creature|enchanted creature|~)[a-z ]* gets? )', text)
    return [piece.strip() for piece in pieces]


def _sentence(text, source):
    """Uma frase inteira -> lista de Grant, ou None."""
    when = ()
    match = re.match(r'^As long as (.+?), (.+)$', text)
    if match:
        when, text = parse_when(match.group(1)), match.group(2)
        host = match.group(1).startswith(('enchanted creature', 'equipped creature', 'enchanted permanent'))
        if host:
            text = re.sub(r'^it (?=gets?\b|has base\b)', 'enchanted creature ', text)
        elif re.match(r'^~ ', match.group(1)):
            text = re.sub(r'^it (?=gets?\b|has base\b)', '~ ', text)
    else:
        match = re.match(r'^During your turn, (.+)$', text)
        if match:
            when, text = (('my_turn',),), match.group(1)
        else:
            match = re.match(r'^(.+) as long as ([^"]+)$', text)
            if match:
                when, text = parse_when(_named_subject(match.group(2), match.group(1))), match.group(1)
            else:
                match = re.match(r'^(.+) during your turn$', text)
                if match:
                    when, text = (('my_turn',),), match.group(1)
    if when is None:
        return None
    out = []
    for piece in _clauses(text):
        head = _SUBJECT.match(piece)
        if head is None:
            return None
        subject = _subject(head.group(1))
        if subject is None:
            return None
        grant = _predicate(subject[0], subject[1], piece[head.end():], when, source)
        if grant is None:
            return None
        out.append(grant)
    return out


# bot-cartas: hino que so da palavras ("Creatures you control with ... have trample", "As long as ..., ~ has flying")
_WORDS_ONLY = re.compile(r"^(?P<who>.+?) (?:ha(?:s|ve) (?P<words>[a-z][a-z, ]*)|(?P<free>can't be blocked)|(?P<wall>can't block))$")


def _only_words(text, source):
    """Frase que so da palavras-chave de combate, lida inteira -> Grant, ou None (a palavra que a mesa nao conhece recusa)."""
    when = ()
    match = re.match(r'^As long as (.+?), (.+)$', text)
    if match:
        when, text = parse_when(match.group(1)), match.group(2)
        if re.match(r'^~ ', match.group(1)):
            text = re.sub(r"^it (?=has |can't)", '~ ', text)
        elif re.match(r'(?:enchanted|equipped) creature ', match.group(1)):
            text = re.sub(r"^it (?=has |can't)", 'enchanted creature ', text)
    else:
        match = re.match(r'^During your turn, (.+)$', text) or re.match(r'^(.+) during your turn$', text)
        if match:
            when, text = (('my_turn',),), match.group(1)
        else:
            match = re.match(r'^(.+) as long as ([^"]+)$', text)
            if match:
                when, text = parse_when(_named_subject(match.group(2), match.group(1))), match.group(1)
    match = _WORDS_ONLY.match(text) if when is not None else None
    if not match:
        return None
    if match.group('words'):
        words = tuple(part.strip() for part in re.split(r', and |, | and ', match.group('words')) if part.strip())
        if not words or any(word not in KEYWORDS or word == 'ward' for word in words):
            return None
    else:
        words = ('unblockable',) if match.group('free') else ('cant_block',)
    subject = _subject(match.group('who'))
    if subject is None or subject[0] == 'attach' and not when:
        return None                 # equipamento e aura sem condicao: cards.py ja le
    return Grant(subject[0], groups=subject[1], when=when, keywords=words, text=source)


_CLEAN_TAIL = re.compile(r"(?: and|,) (?:(?:has|have) (?P<words>(?:[a-z, ]|ward \{[^}]+\})+)|can't be blocked|can't block|attacks? each combat if able)$")


_SWAPPED = re.compile(r"^Enchanted (?:creature|permanent) (?:(?:loses all abilities and )?is an? [A-Za-z ,]*?creature with|loses all abilities and has|has) base power and toughness \d+/\d+"
                      r"(?: in addition to its other (?:creature )?types)?$")
_WEAKER = re.compile(r"^Enchanted creature gets [+-]\d+/[+-]\d+ and loses all abilities$")


def swapped_line(line):
    """Aura que troca o tamanho (e as habilidades) de quem a usa, lida inteira: stats._creature ja aplica."""
    return bool(_SWAPPED.match(line.rstrip('.')))


def star_line(line):
    """"~'s power and toughness are each equal to ..." que a mesa sabe contar."""
    return bool(re.match(r"^~'s (?:power|toughness)", line) and _define(line.rstrip('.')))


_NOT_A_TYPE = re.compile(r'(?:(?:un)?tapped|equipped|enchanted|blocking|modified|goaded|fortified|hosted|premium|suspected|'
                         r'face-\w+|non\w+|\w+-bordered)$', re.I)


def applied_line(name, type_line, line):
    """Esta linha inteira ja vale na mesa (poder, resistencia, palavras de combate)? Com qualquer sobra, nao."""
    found = read(name, type_line, line)
    if not found.grants or any(grant.unread or grant.lose or grant.base for grant in found.grants):
        return False
    # "Equipped creatures", "Nonblack creatures": o leitor guarda como se fosse um tipo, e na mesa nao vale
    if any(check[0] == 'sub' and any(_NOT_A_TYPE.match(word) for word in check[1])
           for grant in found.grants for group in grant.groups for option in group.match.options for check in option):
        return False
    pieces = list(_halves(_split(line.rstrip('.'))))
    if len(pieces) == 2 and len(_split(line.rstrip('.'))) == 1:
        return all(applied_line(name, type_line, piece) for piece in pieces)
    if len(pieces) != 1 or '"' in line or len(_clauses(pieces[0])) != 1 or 'attacks' in line:
        return False
    if all(not grant.sized for grant in found.grants):
        return True
    text = re.sub(r'^As long as .+?, ', '', pieces[0])
    text = re.sub(r' as long as [^"]+$| during your turn$', '', re.sub(r'^During your turn, ', '', text))
    rest = re.sub(r"^.+? gets? (?:an additional )?[+-][\dX]+/[+-][\dX]+", '', text)
    rest = re.sub(r"(?: for each |, where X is )(?:(?! and (?:has|have|can't)\b).)+", '', rest)
    if not rest:
        return True
    tail = _CLEAN_TAIL.fullmatch(rest)
    if not tail:
        return False
    return not tail.group('words') or all(part.strip() in KEYWORDS and part.strip() != 'ward' or re.match(r'^ward \{[^}]+\}$', part.strip())
                                          for part in re.split(r', and |, | and ', tail.group('words')) if part.strip())


def _unread(text, source, scope=None):
    low = text.lower()
    if scope is None:
        scope = ('attach' if re.search(r'\b(?:equipped|enchanted) (?:creature|permanent|land|artifact|enchantment)\b', low)
                 else 'self' if re.search(r"^~(?:'s)? |, ~(?:'s)? (?:gets|power|toughness|has|base|is)|^As long as ~[^,]*, (?:it|its) |^The chosen |^[A-Z][A-Za-z' -]*'s (?:power|toughness)", text)
                 else 'field')
    who = 'all'
    groups = ()
    if scope == 'field':
        who = ('opp' if re.search(r"your opponents control|you don't control|an opponent controls", low)
               else 'you' if 'you control' in low else 'all')
        head = _SUBJECT.match(re.sub(r'^As long as .+?, ', '', text))
        found = _subject(head.group(1)) if head else None
        if found and found[0] == 'field':
            groups = found[1]
    return Grant(scope, groups=groups, who=who, others=bool(re.match(r'^(?:each )?other\b', low)), unread=True, text=source)


_DEVOTION_GOD = re.compile(r"^As long as your devotion to (\w+)(?: and (?:to )?(\w+))? is less than (\w+), ~ isn't a creature$")
_STAR_BOTH = re.compile(r"^~'s power and toughness are each equal to (.+)$")
_STAR_SPLIT = re.compile(r"^~'s power is equal to (.+) and its toughness is equal to that number plus (\d+)$")
_STAR_ONE = re.compile(r"^~'s (power|toughness) is equal to (.+)$")
_ENCHANTED_TWICE = re.compile(r'^(Enchanted (?:creature|permanent)) (?=is |loses |has |gets )')

_cache = {}


def read(name, type_line, oracle_text):
    """Bonus de uma face. Guardado: o texto de uma carta nao muda."""
    key = (name, type_line, oracle_text)
    found = _cache.get(key)
    if found is None:
        if len(_cache) > 20000:
            _cache.clear()
        found = _cache[key] = _read(name or '', type_line or '', oracle_text or '')
    return found


def _read(name, type_line, oracle_text):
    front = type_line.split(' // ')[0]
    if re.search(r'\b(?:Instant|Sorcery)\b', front) or not oracle_text:
        return Bonus()
    grants, defines, not_creature = [], [], []
    land = False
    choice = ''
    is_creature = 'Creature' in front
    for line in _lines(oracle_text, name):
        body = line.body.rstrip('.')
        match = re.match(r'^As ~ enters(?: the battlefield)?, (?:you may )?choose an? (?:creature )?(type|color)\b', body)
        if match:
            choice = match.group(1)
        if is_creature and re.match(r'^(?:Bestow|Reconfigure)\b', body):
            not_creature.append(('attached',))
            continue
        if is_creature and re.match(r'^Impending \d', body):
            not_creature.append(('counter', 'time'))
            continue
        match = _DEVOTION_GOD.match(body)
        if match:
            letters = [_COLORS.get(word) for word in match.groups()[:2] if word]
            if all(letters) and _number(match.group(3)):
                not_creature.append(('devotion', ''.join(letters), _number(match.group(3))))
            continue
        if is_creature and re.search(r"~ isn't a creature\b", body) and not _MOMENT.search(body) and '"' not in body:
            not_creature.append(('unread', line.raw))
            continue
        found = _define(body)
        if found:
            defines.extend(found)
            continue
        if re.match(r"^~'s (?:power|toughness)", body) and not _ACTIVATED.match(body):
            continue        # poder com asterisco que ninguem le: cards.read_star ja marca como desconhecido
        pieces = _split(body)
        if pieces and (_ACTIVATED.match(pieces[0]) or re.match(r'^(?:When|Whenever|At)\b|^[+\u2212-]?\d+: ', pieces[0])):
            continue        # o resto da linha explica a habilidade ou o gatilho
        for sentence in _halves(pieces):
            quoted = re.sub(r'"[^"]*"', '""', sentence)
            if _MOMENT.search(quoted) or _ACTIVATED.match(sentence) or line.chapters:
                continue
            enchanted = _ENCHANTED_TWICE.match(sentence)
            if enchanted and _LAND.match(sentence[enchanted.end():]):
                land = True
                continue
            touches = _TOUCHES.search(quoted)
            in_quotes = not touches and _TOUCHES.search(sentence) and re.search(
                r'\b(?:equipped|enchanted) creature (?:has|gets)|\bcreatures? you control ha(?:s|ve)\b', sentence, re.I) \
                and not re.search(r'\bcreates?\b', quoted) and not re.search(r'"(?:When|Whenever|At |[^"]*: )', sentence)
            if not touches and not in_quotes:
                words = None if line.gated or line.raw.startswith('\u2022') or '"' in sentence else _only_words(sentence, line.raw)
                if words is not None:
                    grants.append(words)
                continue
            if line.gated or line.raw.startswith('\u2022') or in_quotes:
                grants.append(_unread(sentence, line.raw))
                continue
            made = _sentence(sentence, line.raw)
            grants.extend(made if made else [_unread(sentence, line.raw)])
    return Bonus(tuple(grants), tuple(defines), tuple(not_creature), land, choice)


_STAYS_TAPPED = re.compile(r"\b[Ee]nchanted (?:creature|permanent|artifact|land) (?:loses all abilities and )?doesn't untap during its controller's untap step(?=\.|,? and |$)")


def kept_tapped(game_id, seat_id):
    """Os ids das permanentes viradas deste jogador que uma aura nao deixa desvirar na etapa de desvirar."""
    from game.models import Game, GameObject
    links = (Game.objects.filter(id=game_id).values_list('table_state', flat=True).first() or {}).get('attach')
    if not isinstance(links, dict) or not links:
        return []
    rows = GameObject.objects.filter(game_id=game_id, id__in=list(links), zone='battlefield', is_face_down=False).select_related('card')
    hosts = [links[str(obj.id)] for obj in rows if obj.card_id and _STAYS_TAPPED.search(obj.card.oracle_text or '')]
    if not hosts:
        return []
    return [str(found) for found in GameObject.objects.filter(
        game_id=game_id, id__in=hosts, controller_id=seat_id, zone='battlefield', is_tapped=True).values_list('id', flat=True)]


_TWO = re.compile(r"^(?P<when>(?:As long as [^,]+|During your turn), )?(?P<a>(?:~|(?:[Ee]quipped|[Ee]nchanted) creature) (?:gets? [+-]\d+/[+-]\d+|has [a-z ]+)),? and "
                  r"(?P<b>(?:other |each other |attacking )?(?:[A-Za-z]+ )?(?:creatures?|permanents|artifacts)(?: you control)? (?:have|has|can't) [a-z, ]+)$")


def _halves(sentences):
    """'As long as ..., ~ gets +2/+2 and creatures you control have vigilance' -> duas frases, cada uma com a condicao."""
    for sentence in sentences:
        match = _TWO.match(sentence)
        if match:
            when = match['when'] or ''
            yield when + match['a']
            yield when + match['b']
        else:
            yield sentence


def _split(body):
    """Frases da linha; o ponto dentro de aspas nao corta."""
    from .assist.reader import sentences
    return sentences(body)


def _define(body):
    match = _STAR_SPLIT.match(body)
    if match:
        count = parse_count(match.group(1))
        if count is None:
            return []
        more = Count(count.kind, count.arg, count.who, count.plus + int(match.group(2)), count.times)
        return [('power', count), ('toughness', more)]
    match = _STAR_BOTH.match(body)
    if match:
        count = parse_count(match.group(1))
        return [('power', count), ('toughness', count)] if count else []
    match = _STAR_ONE.match(body)
    if match:
        count = parse_count(match.group(2))
        return [(match.group(1), count)] if count else []
    return []


__all__ = ['Bonus', 'Grant', 'Group', 'Match', 'Count', 'read', 'parse_group', 'parse_match', 'parse_count', 'parse_when',
           'OTHER_SUBTYPES', 'KEYWORDS']


def counted_boost(name, type_line, text):
    """A aura ou o equipamento da um bonus que cresce com uma contagem que a mesa sabe fazer ("for each artifact you
    control")? So os que ajudam a criatura: serve para o bot saber que a carta vale a pena."""
    grants = read(name, type_line, text).attach
    return any(grant.each is not None and grant.power >= 0 and grant.toughness >= 0 and grant.power + grant.toughness > 0
               for grant in grants) and not any(grant.lose or grant.unread for grant in grants)
