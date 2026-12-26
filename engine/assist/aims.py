"""ASSISTENTES: o alvo de um efeito ("target creature an opponent controls") lido e conferido.

read_aim    texto do alvo -> Aim, so quando a frase INTEIRA e de palavras que a mesa sabe conferir.
            "target attacking creature", "target creature with flying" e parecidos ficam de fora: a
            mesa nao teria certeza de quem pode ser o alvo, e o efeito continua texto.
fits        uma carta (o dicionario `facts` montado por board.facts) pode ser este alvo?
aim_label   o alvo em portugues, para o botao

Sem Django.
"""
import re
from dataclasses import dataclass
from functools import lru_cache

from .reader import subtypes, front_types

FIELD = 'battlefield'
GRAVE = 'graveyard'
HAND = 'hand'            # so a propria mao ("a land card from your hand")
MINE = 'mine'          # "you control" / "your graveyard"
OPP = 'opp'            # "an opponent controls" / "an opponent's graveyard"
THAT = 'that'          # "that player controls": o jogador do acontecimento (so para quem le com that=True)
ANYONE = ''

_TYPES = {'artifact': 'Artifact', 'creature': 'Creature', 'enchantment': 'Enchantment', 'land': 'Land',
          'planeswalker': 'Planeswalker', 'battle': 'Battle', 'instant': 'Instant', 'sorcery': 'Sorcery'}
_PERMANENTS = ('Artifact', 'Creature', 'Enchantment', 'Land', 'Planeswalker', 'Battle')
_COLORS = {'white': 'W', 'blue': 'U', 'black': 'B', 'red': 'R', 'green': 'G'}
_ADJ = (r'(?:tapped|untapped|legendary|nonlegendary|basic|nonbasic|token|nontoken|colorless|white|blue|black|red|green|'
        r'nonland|noncreature|nonartifact|nonenchantment|nonwhite|nonblue|nonblack|nonred|nongreen|non-[A-Z][a-z]+)')
_NOUN = r'(?:artifact|creature|enchantment|land|planeswalker|battle|instant|sorcery|permanent|commander|historic|[A-Z][a-z]+)'
_ITEM = r'(?:%s(?:, | ))*%s(?: (?:artifact|creature|enchantment|land|planeswalker))?' % (_ADJ, _NOUN)
_SIDE = (r"(?: (you control|you own|an opponent controls|you don't control|your opponents control|that player controls|"
         r'defending player controls))?')
_LIMIT = r'(?: with (mana value|power|toughness) (\d+) or (less|greater))?'
# "target creature", "another target artifact", "up to one other target creature you control"
_HEAD = r'(up to one )?(another |other )?target '
TARGET = _HEAD + r'(%s(?:(?:, (?:and/or |or |and )?| or | and/or )%s)*)' % (_ITEM, _ITEM) + _SIDE + _LIMIT + r'( you control)?'
_TARGET = re.compile(TARGET)
# "target creature card from your graveyard", "target card in a graveyard"
_CARD = re.compile(_HEAD + r'(?:((?:%s)(?:(?:, (?:or )?| or )(?:%s))*) )?card' % (_ITEM, _ITEM) + _LIMIT
                   + r" (?:from|in) (your|a|an opponent's|that player's) (graveyard|hand)")
_SPLIT = re.compile(r', (?:and/or |or |and )?| or | and/or ')
_SPLIT_ADJ = re.compile(r'(?<=[a-z]), (?=(?:non|tapped|untapped))')


@dataclass(frozen=True)
class Aim:
    zone: str
    side: str
    items: tuple            # cada jeito de servir: tupla de palavras que valem juntas
    other: bool = False     # "another": a propria permanente nao serve
    up_to: bool = False     # "up to one": pode ficar sem alvo
    owned: bool = False     # "you own"
    limit: tuple = ()       # ('mana value', 3, 'less')


def _items(text):
    """'nonartifact, nonblack creature' -> (('nonartifact', 'nonblack', 'creature'),); None se for ambiguo."""
    # a virgula entre dois adjetivos nao separa itens
    text = re.sub(r'\b(%s), (?=%s\b)' % (_ADJ, _ADJ), r'\1 ', text)
    pieces = [piece.split() for piece in _SPLIT.split(text)]
    if len(pieces) > 1 and len(pieces[0]) > 1:
        lead = [word for word in pieces[0] if re.fullmatch(_ADJ, word)]
        # "untapped artifact or creature": o adjetivo vale para os dois ou so para o primeiro?
        if lead and not all(any(re.fullmatch(_ADJ, word) for word in piece) for piece in pieces[1:]):
            return None
    return tuple(tuple(piece) for piece in pieces)


@lru_cache(maxsize=2048)
def read_aim(text, that=False):
    """that: quem chama sabe quem e "that player" (gatilho de dano de combate, ataque...)."""
    text = (text or '').strip()
    text = text[:1].lower() + text[1:]
    match = _CARD.fullmatch(text)
    if match:
        up_to, other, what, key, value, way, whose, place = match.groups()
        if place == 'hand' and whose != 'your' or whose == "that player's" and not that:
            return None
        items = _items(what) if what else (('card',),)
        side = {'your': MINE, 'a': ANYONE, "that player's": THAT}.get(whose, OPP)
        limit = (key, int(value), way) if key else ()
        return Aim(HAND if place == 'hand' else GRAVE, side, items, bool(other), bool(up_to), False, limit) if items else None
    match = _TARGET.fullmatch(text)
    if not match:
        return None
    up_to, other, what, side, key, value, way, late = match.groups()
    if side and late:
        return None
    side = side or (late or '').strip() or None
    theirs = that and side == 'that player controls'
    if side in ('that player controls', 'defending player controls') and not theirs:
        return None       # de quem? a mesa nao sabe aqui
    items = _items(what)
    if items is None or any(set(item) & {'instant', 'sorcery'} for item in items):
        return None       # magica na pilha nao e permanente
    if any(item[-1] in ('Spell', 'Player', 'Opponent', 'Token') for item in items):
        return None
    where = THAT if theirs else ANYONE if side in (None, 'you own') else (MINE if side == 'you control' else OPP)
    return Aim(FIELD, where, items, bool(other), bool(up_to), side == 'you own', (key, int(value), way) if key else ())


def make_facts(type_line, colors='', *, tapped=False, token=False, commander=False, mine=True, owned=True,
               mana_value=0, power=None, toughness=None):
    """O que `fits` precisa saber de uma carta. power e toughness: None quando nao sao um numero."""
    line = (type_line or '').split(' // ')[0]
    return {'types': frozenset(front_types(line)), 'subtypes': frozenset(subtypes(line)), 'colors': frozenset(colors or ''),
            'tapped': bool(tapped), 'token': bool(token), 'commander': bool(commander), 'mine': bool(mine),
            'owned': bool(owned), 'mana value': mana_value, 'power': power, 'toughness': toughness}


def _word(word, facts):
    types = facts['types']
    if word == 'card':
        return True
    if word == 'permanent':
        return bool(types & set(_PERMANENTS))
    if word in _TYPES:
        return _TYPES[word] in types
    if word == 'commander':
        return facts['commander']
    if word == 'historic':
        return bool(types & {'Artifact', 'Legendary'}) or 'Saga' in facts['subtypes']
    if word in ('tapped', 'untapped'):
        return facts['tapped'] == (word == 'tapped')
    if word in ('token', 'nontoken'):
        return facts['token'] == (word == 'token')
    if word in ('legendary', 'basic'):
        return word.capitalize() in types
    if word in ('nonlegendary', 'nonbasic'):
        return word[3:].capitalize() not in types
    if word == 'colorless':
        return not facts['colors'] & set('WUBRG')
    if word in _COLORS:
        return _COLORS[word] in facts['colors']
    if word.startswith('non-'):
        return word[4:] not in facts['subtypes']
    if word.startswith('non'):
        rest = word[3:]
        return _COLORS[rest] not in facts['colors'] if rest in _COLORS else _TYPES[rest] not in types
    return word in facts['subtypes']


def fits(aim, facts):
    """A carta serve? (a zona e a propria permanente quem chama confere)."""
    if aim.side == MINE and not facts['mine'] or aim.side in (OPP, THAT) and facts['mine']:
        return False
    if aim.owned and not facts['owned']:
        return False
    if aim.limit:
        key, value, way = aim.limit
        have = facts[key]
        # None: a mesa nao sabe o numero (poder *): fica na lista, com aviso de quem monta (board.aim_choices)
        if have is not None and (have > value if way == 'less' else have < value):
            return False
    return any(all(_word(word, facts) for word in item) for item in aim.items)


_LABELS = {
    'artifact': 'artefato', 'creature': 'criatura', 'enchantment': 'encantamento', 'land': 'terreno', 'battle': 'batalha',
    'planeswalker': 'planeswalker', 'instant': 'mágica instantânea', 'sorcery': 'feitiço', 'permanent': 'permanente',
    'commander': 'comandante', 'historic': 'histórica', 'card': 'carta', 'tapped': 'que esteja virada',
    'untapped': 'que esteja desvirada', 'legendary': 'que seja lendária', 'nonlegendary': 'que não seja lendária',
    'basic': 'que seja básico', 'nonbasic': 'que não seja básico', 'token': 'que seja ficha', 'nontoken': 'que não seja ficha',
    'colorless': 'incolor', 'white': 'branca', 'blue': 'azul', 'black': 'preta', 'red': 'vermelha', 'green': 'verde',
    'nonland': 'que não seja terreno', 'noncreature': 'que não seja criatura', 'nonartifact': 'que não seja artefato',
    'nonenchantment': 'que não seja encantamento', 'nonwhite': 'que não seja branca', 'nonblue': 'que não seja azul',
    'nonblack': 'que não seja preta', 'nonred': 'que não seja vermelha', 'nongreen': 'que não seja verde',
}
_LIMITS = {'mana value': 'valor de mana', 'power': 'poder', 'toughness': 'resistência'}


def _item_label(item):
    nouns = [word for word in item if not re.fullmatch(_ADJ, word)]
    rest = [word for word in item if re.fullmatch(_ADJ, word)]
    said = ' '.join(reversed([_LABELS.get(word, word) for word in nouns]))
    for position, word in enumerate(rest):
        said += (' e ' if position else ' ') + (_LABELS.get(word) or 'que não seja ' + word[4:])
    return said


def aim_label(text):
    """'criatura de um oponente', 'outra permanente sua', 'criatura do seu cemitério'."""
    aim = read_aim(text, that=True)
    if aim is None:
        return 'alvo'
    said = ', '.join(_item_label(item) for item in aim.items)
    if len(aim.items) > 1:
        head, _, last = said.rpartition(', ')
        said = '%s ou %s' % (head, last)
    if aim.limit:
        key, value, way = aim.limit
        said += ' com %s %d ou %s' % (_LIMITS[key], value, 'menos' if way == 'less' else 'mais')
    if aim.zone in (GRAVE, HAND):
        where = 'da sua mão' if aim.zone == HAND else {MINE: 'do seu cemitério', OPP: 'do cemitério de um oponente', THAT: 'do cemitério daquele jogador'}.get(aim.side, 'de um cemitério')
        if said != 'carta':
            said = 'carta histórica' if said == 'histórica' else 'carta de ' + said
        return '%s %s%s' % (said, where, ', que não seja esta' if aim.other else '')
    said += {MINE: ' que você controla', OPP: ' de um oponente', THAT: ' daquele jogador'}.get(aim.side, ' da qual você é o dono' if aim.owned else '')
    return said + (', que não seja esta' if aim.other else '')


__all__ = ['Aim', 'read_aim', 'make_facts', 'fits', 'aim_label', 'TARGET', 'FIELD', 'GRAVE', 'HAND', 'MINE', 'OPP', 'THAT']
