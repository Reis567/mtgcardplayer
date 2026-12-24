"""AUTOPAY: custo de mana lido simbolo por simbolo.

Nada aqui usa o valor de mana convertido: o custo e a lista de simbolos de `mana_cost`.
Simbolo que o Auto-Pay nao sabe pagar (neve, meio ponto, {Y}...) deixa o custo como
"pagamento manual", sem palpite.
"""
import re
from dataclasses import dataclass

COLORS = ('W', 'U', 'B', 'R', 'G')
TYPES = COLORS + ('C',)   # tipos de mana que uma fonte pode gerar
PHYREXIAN_LIFE = 2        # vida paga por simbolo phyrexiano

GENERIC = 'generic'
COLOR = 'color'
COLORLESS = 'colorless'
HYBRID = 'hybrid'                    # {W/U}, {C/W}
MONO_HYBRID = 'mono_hybrid'          # {2/W}
PHYREXIAN = 'phyrexian'              # {W/P}
HYBRID_PHYREXIAN = 'hybrid_phyrexian'  # {G/W/P}
VARIABLE = 'variable'                # {X}
SNOW = 'snow'                        # {S}
UNKNOWN = 'unknown'

_SYMBOL_RE = re.compile(r'\{([^{}]*)\}')


@dataclass(frozen=True)
class Symbol:
    text: str            # como esta na carta: '{2/W}'
    kind: str
    amount: int = 0      # generico: quanto; hibrido monocolor: quanto custa pagar sem a cor
    colors: tuple = ()   # tipos de mana que pagam o simbolo

    @property
    def is_phyrexian(self):
        return self.kind in (PHYREXIAN, HYBRID_PHYREXIAN)


def parse_symbol(inner):
    """Um simbolo (o texto de dentro das chaves) -> Symbol."""
    text = '{%s}' % inner
    code = inner.strip().upper()
    if code.isdigit():
        amount = int(code)
        return Symbol(text, GENERIC if amount <= 99 else UNKNOWN, amount=amount)
    if code in COLORS:
        return Symbol(text, COLOR, colors=(code,))
    if code == 'C':
        return Symbol(text, COLORLESS, colors=('C',))
    if code == 'X':
        return Symbol(text, VARIABLE)
    if code == 'S':
        return Symbol(text, SNOW)
    parts = code.split('/')
    if len(parts) == 2:
        first, second = parts
        if first in TYPES and second in COLORS and first != second:
            return Symbol(text, HYBRID, colors=(first, second))
        if first == '2' and second in COLORS:
            return Symbol(text, MONO_HYBRID, amount=2, colors=(second,))
        if first in TYPES and second == 'P':
            return Symbol(text, PHYREXIAN, colors=(first,))
    if len(parts) == 3 and parts[2] == 'P' and parts[0] in COLORS and parts[1] in COLORS and parts[0] != parts[1]:
        return Symbol(text, HYBRID_PHYREXIAN, colors=(parts[0], parts[1]))
    return Symbol(text, UNKNOWN)


@dataclass(frozen=True)
class ManaCost:
    text: str
    symbols: tuple

    @property
    def is_empty(self):
        """Sem custo de mana nenhum (terreno, carta de suspender...). {0} NAO e vazio."""
        return not self.symbols

    @property
    def unsupported(self):
        """Simbolos que o Auto-Pay nao paga."""
        return tuple(symbol for symbol in self.symbols if symbol.kind in (UNKNOWN, SNOW))

    @property
    def x_count(self):
        return sum(1 for symbol in self.symbols if symbol.kind == VARIABLE)

    @property
    def phyrexian(self):
        return tuple(symbol for symbol in self.symbols if symbol.is_phyrexian)

    @property
    def generic(self):
        return sum(symbol.amount for symbol in self.symbols if symbol.kind == GENERIC)

    @property
    def colors(self):
        """Cores que aparecem no custo (e por elas que se decide a cor de uma face)."""
        found = []
        for symbol in self.symbols:
            for color in symbol.colors:
                if color in COLORS and color not in found:
                    found.append(color)
        return tuple(found)


def parse_cost(text):
    """'{2}{U}{U}' -> ManaCost. Texto fora das chaves torna o custo desconhecido."""
    text = (text or '').strip()
    symbols = tuple(parse_symbol(inner) for inner in _SYMBOL_RE.findall(text))
    leftover = _SYMBOL_RE.sub('', text).strip()
    if leftover:
        symbols += (Symbol(leftover, UNKNOWN),)
    return ManaCost(text, symbols)


# ---------------------------------------------------------------- faces
@dataclass(frozen=True)
class Face:
    index: int
    name: str
    mana_cost: str
    type_line: str
    is_land: bool = False
    is_back: bool = False     # verso de carta de duas faces modal (entra transformada)

    @property
    def cost(self):
        return parse_cost(self.mana_cost)


# Leiautes em que as duas metades estao na mesma face e qualquer uma pode ser conjurada da mao
_TWO_HALVES = ('split', 'adventure')


_LEVEL_GATE = re.compile(r'^(?:LEVEL \d|.*: Level \d+$)')


def level_lines(oracle_text):
    """Linhas do texto de uma permanente, cada uma com a marca "so vale a partir de um nivel".

    Carta de nivel ("LEVEL 1-4") e Classe ("{2}{R}: Level 2"): o que vem depois dessas linhas
    depende de marcador ou do nivel da Classe, que a mesa nao guarda. Devolve [(linha, depende)].
    """
    gated = False
    out = []
    for raw in (oracle_text or '').split('\n'):
        if _LEVEL_GATE.match(raw.strip()):
            gated = True
        out.append((raw, gated))
    return out


def spell_faces(name, mana_cost, type_line, layout='normal', back_name='', back_mana_cost='', back_type_line='',
                back_text=''):
    """Faces que podem ser conjuradas da mao. A primeira e sempre a frente.

    A metade com Aftermath ("Cast this spell only from your graveyard") nao e oferecida.
    """
    name = name or ''
    mana_cost = mana_cost or ''
    type_line = type_line or ''
    names = name.split(' // ')
    costs = mana_cost.split(' // ')
    types = type_line.split(' // ')

    def land(text):
        return 'land' in (text or '').lower()

    front = Face(0, names[0], costs[0].strip(), types[0].strip(), is_land=land(types[0]))
    faces = [front]
    aftermath = (back_text or '').lstrip().lower().startswith('aftermath')
    if layout in _TWO_HALVES and len(names) > 1 and not aftermath:
        second_cost = costs[1].strip() if len(costs) > 1 else (back_mana_cost or '')
        second_type = types[1].strip() if len(types) > 1 else (back_type_line or '')
        faces.append(Face(1, names[1], second_cost, second_type, is_land=land(second_type)))
    elif layout == 'modal_dfc' and back_name:
        faces.append(Face(1, back_name, back_mana_cost or '', back_type_line or '',
                          is_land=land(back_type_line), is_back=True))
    return faces


# ---------------------------------------------------------------- avisos de custo
# Custos que o texto da carta acrescenta ou troca. O Auto-Pay NAO os calcula: so avisa,
# e o jogador usa o ajuste do generico ou paga a mao.
_ADDITIONAL = re.compile(r'^As an additional cost to cast this spell, (.+?)\.', re.I)
_OPTIONAL_KEYWORDS = (
    'Kicker', 'Multikicker', 'Buyback', 'Entwine', 'Replicate', 'Squad', 'Offspring', 'Bargain',
    'Casualty', 'Conspire', 'Escalate', 'Strive', 'Spree', 'Gift', 'Tiered',
)
_ALTERNATIVE_KEYWORDS = (
    'Flashback', 'Overload', 'Evoke', 'Dash', 'Emerge', 'Madness', 'Miracle', 'Prowl', 'Spectacle',
    'Surge', 'Mutate', 'Prototype', 'Foretell', 'Blitz', 'Disturb', 'Escape', 'Bestow', 'Morph',
    'Megamorph', 'Disguise', 'Suspend', 'Plot', 'Warp', 'Harmonize', 'Freerunning', 'Impending',
    'Ninjutsu', 'Awaken', 'Cleave', 'Jump-start', 'Retrace', 'Aftermath', 'Encore', 'Unearth',
    'Embalm', 'Eternalize', 'Mayhem', 'Sneak', 'Web-slinging',
)
_MODIFIER_KEYWORDS = ('Affinity', 'Convoke', 'Delve', 'Improvise', 'Undaunted', 'Assist', 'Offering')
_SELF_MODIFIER = re.compile(r'\bThis spell costs\b|\bcosts? \{[^}]+\}(?:\{[^}]+\})* (?:less|more) to cast\b', re.I)
_ALTERNATIVE_TEXT = re.compile(r"rather than pay(?:ing)? (?:this spell's|its) mana cost|without paying its mana cost", re.I)


def _starts_with_keyword(line, keywords):
    for keyword in keywords:
        if re.match(r'%s\b' % re.escape(keyword), line):
            return keyword
    return None


def cost_notes(oracle_text):
    """Avisos sobre custos que nao estao em `mana_cost`: [{'kind', 'text'}].

    kind: 'additional' (custo a mais, obrigatorio ou opcional), 'alternative' (outro custo
    no lugar do de mana) ou 'modifier' (a propria carta muda quanto custa).
    """
    notes = []
    seen = set()

    def add(kind, text):
        if (kind, text) not in seen:
            seen.add((kind, text))
            notes.append({'kind': kind, 'text': text})

    for raw in (oracle_text or '').split('\n'):
        line = raw.strip()
        if not line:
            continue
        match = _ADDITIONAL.match(line)
        if match:
            add('additional', 'Custo adicional: %s.' % match.group(1))
            continue
        keyword = _starts_with_keyword(line, _OPTIONAL_KEYWORDS)
        if keyword:
            add('additional', '%s: custo opcional a mais.' % keyword)
            continue
        keyword = _starts_with_keyword(line, _ALTERNATIVE_KEYWORDS)
        if keyword:
            add('alternative', '%s: custo alternativo.' % keyword)
            continue
        keyword = _starts_with_keyword(line, _MODIFIER_KEYWORDS)
        if keyword:
            add('modifier', '%s: a carta pode custar menos.' % keyword)
            continue
        plain = re.sub(r'\([^()]*\)', '', line)
        if _ALTERNATIVE_TEXT.search(plain) and 'you may' in plain.lower():
            add('alternative', 'A carta tem um custo alternativo no texto.')
        elif _SELF_MODIFIER.search(plain) and plain.lower().startswith('this spell costs'):
            add('modifier', 'O texto da carta muda o custo dela.')
    return notes
