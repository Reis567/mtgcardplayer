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


# ---------------------------------------------------------------- custos que o jogador escolhe
# Custo opcional a mais (Kicker) e custo alternativo (Overload, Flashback) escritos na carta com um
# valor de mana: viram OPCOES que o jogador liga no painel. So a linha inteira, no formato da
# palavra-chave; o que nao e mana (sacrificar, exilar, descartar) fica dito em `note`, para o jogador
# fazer a mao. O que nao casa aqui continua so como aviso (cost_notes).
_MANA = r'((?:\{[^{}]+\})+)'


@dataclass(frozen=True)
class CostOption:
    key: str            # identifica a opcao no pedido da tela ('kicker', 'overload', 'spree1'...)
    kind: str           # 'add': soma ao custo | 'alt': entra no lugar do custo de mana
    label: str          # nome na tela
    cost: str = ''      # mana, em simbolos ('' = nenhuma mana)
    repeat: bool = False    # pode ser pago varias vezes (Multikicker, Replicate, Squad)
    zone: str = ''      # '' = da mao ou da zona de comando; 'graveyard' = so do cemiterio
    note: str = ''      # o que a opcao pede ou causa e a mesa NAO faz: o jogador resolve a mao
    keyword: str = ''   # a palavra da carta (o aviso generico dela deixa de aparecer)
    needs: str = ''     # condicao que a mesa confere: 'commander' (controlar um comandante)


def _plain(line):
    """A linha sem o texto de lembrete."""
    return re.sub(r'\s*\([^()]*\)', '', line).strip()


# (palavra, repete, o que a mesa nao faz)
_ADD_KEYWORDS = (
    ('Kicker', False, ''),
    ('Multikicker', True, ''),
    ('Buyback', False, 'a carta volta para a sua mão ao resolver'),
    ('Entwine', False, ''),
    ('Offspring', False, 'ao entrar, crie a ficha 1/1 cópia dela'),
    ('Squad', True, 'ao entrar, crie uma ficha cópia para cada vez paga'),
    ('Replicate', True, 'copie a mágica uma vez para cada vez paga'),
    ('Escalate', True, 'uma vez para cada modo além do primeiro'),
)
_ALT_KEYWORDS = (
    ('Overload', ''),
    ('Evoke', 'ela é sacrificada ao entrar'),
    ('Dash', 'volta para a sua mão no fim do turno'),
    ('Blitz', 'é sacrificada no fim do turno'),
    ('Bestow', 'entra como Aura encantando uma criatura'),
    ('Cleave', ''),
    ('Mutate', 'vai para cima ou para baixo de uma criatura sua'),
    ('Warp', 'é exilada no fim do turno'),
    ('Miracle', 'só ao comprá-la, se for a primeira carta comprada no turno'),
    ('Spectacle', 'só se um oponente perdeu vida neste turno'),
    ('Prowl', 'só se a condição de Prowl valeu neste turno'),
    ('Surge', 'só se você ou um companheiro já conjurou outra mágica neste turno'),
    ('Freerunning', 'só se a condição de Freerunning valeu neste turno'),
    ('Emerge', 'sacrifique uma criatura e desconte o valor de mana dela no ajuste do genérico'),
    ('Web-slinging', 'devolva uma criatura virada sua para a mão'),
    ('Sneak', 'devolva um atacante não bloqueado para a mão'),
)
_GRAVE_KEYWORDS = (
    ('Flashback', 'exile a carta depois de resolver'),
    ('Disturb', 'entra transformada; se fosse para o cemitério, exile-a'),
    ('Harmonize', 'exile a carta depois de resolver; virar uma criatura reduz o custo (use o ajuste do genérico)'),
    ('Mayhem', 'só se você a descartou neste turno'),
)
_KICKER_TWO = re.compile(r'^Kicker %s and/or %s$' % (_MANA, _MANA))
_PROTOTYPE = re.compile(r'^Prototype %s \u2014 \S+$' % _MANA)
_IMPENDING = re.compile(r'^Impending (\d+)\u2014%s$' % _MANA)
_STRIVE = re.compile(r'^Strive \u2014 This spell costs %s more to cast for each target beyond the first\.$' % _MANA)
_MORE_PER_TARGET = re.compile(r'^This spell costs %s more to cast for each target beyond the first\.$' % _MANA)
_SPREE = re.compile(r'^\+ %s \u2014 (.+)$' % _MANA)
_ESCAPE = re.compile(r'^Escape\u2014%s, (Exile \w+ other cards from your graveyard)\.$' % _MANA)
_DASHED = re.compile(r'^(Flashback|Evoke)\u2014(?:%s, )?([^{}]+)\.$' % _MANA)
_RATHER = re.compile(r"^(?:If [^.]+, )?[Yy]ou may (?:pay %s|(?!cast\b)([^{}.]+?)) rather than pay this spell's mana cost(?: if [^.]+)?\.$" % _MANA)
_FREE_COMMANDER = re.compile(r'^If you control a commander, you may cast this spell without paying its mana cost\.$')


def cost_options(oracle_text, mana_cost=''):
    """Custos que o jogador escolhe pagar: lista de CostOption, na ordem do texto.

    mana_cost: o custo impresso (Jump-start e Retrace conjuram do cemiterio pelo custo normal).
    Custo com {X} numa opcao a mais nao e oferecido (seriam dois X diferentes): continua aviso.
    """
    found = []
    spree = 0

    def add(option):
        cost = parse_cost(option.cost)
        if cost.unsupported or (option.kind == 'add' and cost.x_count):
            return
        if all(option.key != other.key for other in found):
            found.append(option)

    for raw in (oracle_text or '').split('\n'):
        line = _plain(raw)
        if not line:
            continue
        match = _KICKER_TWO.match(line)
        if match:
            add(CostOption('kicker', 'add', 'Kicker %s' % match.group(1), match.group(1), keyword='Kicker'))
            add(CostOption('kicker2', 'add', 'Kicker %s' % match.group(2), match.group(2), keyword='Kicker'))
            continue
        done = False
        for word, repeat, note in _ADD_KEYWORDS:
            match = re.match(r'^%s %s$' % (word, _MANA), line)
            if match:
                add(CostOption(word.lower(), 'add', word, match.group(1), repeat=repeat, note=note, keyword=word))
                done = True
                break
        if done:
            continue
        match = _STRIVE.match(line) or _MORE_PER_TARGET.match(line)
        if match:
            add(CostOption('strive', 'add', 'Alvo além do primeiro', match.group(1), repeat=True,
                           note='uma vez para cada alvo além do primeiro', keyword='Strive'))
            continue
        match = _SPREE.match(line)
        if match:
            spree += 1
            text = match.group(2)
            add(CostOption('spree%d' % spree, 'add', 'Modo %d: %s' % (spree, text if len(text) <= 60 else text[:57] + '...'),
                           match.group(1), keyword='Spree'))
            continue
        for word, note in _ALT_KEYWORDS:
            match = re.match(r'^%s %s$' % (word, _MANA), line)
            if match:
                add(CostOption(word.lower(), 'alt', word, match.group(1), note=note, keyword=word))
                done = True
                break
        if done:
            continue
        match = _PROTOTYPE.match(line)
        if match:
            add(CostOption('prototype', 'alt', 'Prototype', match.group(1), keyword='Prototype',
                           note='entra com a cor e o tamanho do protótipo'))
            continue
        match = _IMPENDING.match(line)
        if match:
            add(CostOption('impending', 'alt', 'Impending', match.group(2), keyword='Impending',
                           note='entra com %s marcadores de tempo e não é criatura até o último sair' % match.group(1)))
            continue
        for word, note in _GRAVE_KEYWORDS:
            match = re.match(r'^%s %s$' % (word, _MANA), line)
            if match:
                add(CostOption(word.lower(), 'alt', word, match.group(1), zone='graveyard', note=note, keyword=word))
                done = True
                break
        if done:
            continue
        match = _ESCAPE.match(line)
        if match:
            add(CostOption('escape', 'alt', 'Escape', match.group(1), zone='graveyard', keyword='Escape',
                           note='à mão: %s' % match.group(2)))
            continue
        match = _DASHED.match(line)
        if match:
            word = match.group(1)
            add(CostOption(word.lower(), 'alt', word, match.group(2) or '', keyword=word,
                           zone='graveyard' if word == 'Flashback' else '',
                           note='à mão: %s%s' % (match.group(3), '; exile a carta depois de resolver' if word == 'Flashback'
                                                 else '; ela é sacrificada ao entrar')))
            continue
        if line in ('Jump-start', 'Retrace') and mana_cost:
            add(CostOption(line.lower(), 'alt', line, mana_cost, zone='graveyard', keyword=line,
                           note='à mão: descarte uma carta; exile esta depois de resolver' if line == 'Jump-start'
                           else 'à mão: descarte um terreno'))
            continue
        if _FREE_COMMANDER.match(line):
            add(CostOption('free', 'alt', 'Sem pagar o custo de mana', '', needs='commander', keyword='rather',
                           note='só se você controla um comandante'))
            continue
        match = _RATHER.match(line)
        if match:
            condition = re.match(r'^If ([^.]+?), you may', line)
            tail = re.search(r"mana cost if ([^.]+)\.$", line)
            why = condition.group(1) if condition else (tail.group(1) if tail else '')
            parts = []
            if match.group(2):
                parts.append('à mão: %s' % match.group(2))
            if why:
                parts.append('só se: %s' % why)
            add(CostOption('rather', 'alt', 'Custo alternativo da carta', match.group(1) or '', keyword='rather',
                           note='; '.join(parts)))
    return found


def cost_notes(oracle_text, skip=()):
    """Avisos sobre custos que nao estao em `mana_cost`: [{'kind', 'text'}].

    kind: 'additional' (custo a mais, obrigatorio ou opcional), 'alternative' (outro custo
    no lugar do de mana) ou 'modifier' (a propria carta muda quanto custa).
    skip: palavras que ja viraram opcao do painel (cost_options) ou que a mesa ja calcula; 'rather'
    cobre o custo alternativo escrito por extenso.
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
            if keyword not in skip:
                add('additional', '%s: custo opcional a mais.' % keyword)
            continue
        keyword = _starts_with_keyword(line, _ALTERNATIVE_KEYWORDS)
        if keyword:
            if keyword not in skip:
                add('alternative', '%s: custo alternativo.' % keyword)
            continue
        keyword = _starts_with_keyword(line, _MODIFIER_KEYWORDS)
        if keyword:
            if keyword not in skip:
                add('modifier', '%s: a carta pode custar menos.' % keyword)
            continue
        if _SPREE.match(_plain(line)) and 'Spree' in skip:
            continue
        plain = re.sub(r'\([^()]*\)', '', line)
        if _ALTERNATIVE_TEXT.search(plain) and 'you may' in plain.lower() and 'this spell' in plain.lower():
            # (sem "this spell" a linha fala de OUTRAS magicas: Rishkar's Expertise, Bolas's Citadel)
            if 'rather' not in skip:
                add('alternative', 'A carta tem um custo alternativo no texto.')
        elif _SELF_MODIFIER.search(plain) and plain.lower().startswith('this spell costs'):
            if 'self' not in skip and not ('Strive' in skip and _MORE_PER_TARGET.match(_plain(line))):
                add('modifier', 'O texto da carta muda o custo dela.')
    return notes
