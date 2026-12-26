"""DRAFT: quanto vale uma carta em draft, um contra um, com deck de 40.

Nao ha nota de gente guardada em lugar nenhum: a nota sai do que a carta e (corpo pelo custo, evasao,
remocao, compra, raridade). Serve aos bots, ao "montar para mim", a escolha automatica e ao piso de
qualidade dos pacotes montados por nos. `sheet_of(card)` e pura; `sheets(ids)` guarda na memoria.
"""
import re
import threading
from dataclasses import dataclass, field

COLORS = 'WUBRG'
BASIC_NAMES = {'W': 'Plains', 'U': 'Island', 'B': 'Swamp', 'R': 'Mountain', 'G': 'Forest'}
LAND_TYPES = {'plains': 'W', 'island': 'U', 'swamp': 'B', 'mountain': 'R', 'forest': 'G'}
CREATURE, REMOVAL, TRICK, FIXER, LAND, OTHER = 'creature', 'removal', 'trick', 'fixer', 'land', 'other'
RARITY_BONUS = {'common': 0, 'uncommon': 3, 'rare': 6, 'mythic': 10, 'special': 5, 'bonus': 5}

NUM = {'a': 1, 'an': 1, 'one': 1, 'two': 2, 'three': 3, 'four': 4, 'five': 5, 'six': 6, 'seven': 7, 'eight': 8}
_KEYWORDS = {
    'flying': 9, 'shadow': 7, 'fear': 6, 'intimidate': 6, 'horsemanship': 9, 'skulk': 3, 'menace': 4, 'deathtouch': 6,
    'first strike': 4, 'double strike': 11, 'lifelink': 5, 'trample': 2, 'haste': 2, 'vigilance': 2, 'reach': 2, 'hexproof': 4,
    'shroud': 3, 'flash': 2, 'ward': 3, 'indestructible': 8, 'prowess': 3, 'persist': 6, 'undying': 7, 'defender': -14,
    'infect': 3, 'toxic': 2, 'unblockable': 9, 'exalted': 4, 'cascade': 10, 'annihilator': 14, 'evolve': 4, 'riot': 3,
}
_HARD = re.compile(
    r'(destroy|exile) (up to one |up to two |another )?target (?P<how>(?:[a-z\-]+,? ){0,5})?(creature|permanent)(?! card)(?! spell)'
    r'|target (player|opponent) sacrifices a creature|each opponent sacrifices a creature'
    r'|(enchanted creature|target creature) can\'t attack or block|enchanted creature can\'t attack'
    r'|gain control of (up to one )?target (?:[a-z\-]+ )?(creature|permanent)|enchanted creature doesn\'t untap|you control enchanted creature'
    r'|exile target (creature(?! card)|nonland permanent)|fights? (up to one )?(another )?target creature'
    r'|deals damage equal to its power to (up to one )?target creature|put target creature (?!card).{0,30}(library|graveyard)')
_RESTRICTED = re.compile(r'target (attacking|blocking|tapped|nonblack|non[a-z]+|artifact|legendary|white|blue|black|red|green|creature with)|power \d or (less|greater)|if ')
_HATE = re.compile(          # so pega uma cor ou uma tribo: metade das partidas nao serve para nada
    r'(destroy|exile|damage to|counter) (all |target |each )(white|blue|black|red|green|[a-z]+walk|wall|artifact creature|legendary)s? ?(creature|permanent|spell|[a-z]+)?'
    r'|if it\'s (white|blue|black|red|green)|target (wall|island|swamp|plains|mountain|forest)|protection from (white|blue|black|red|green)\.$')
# Alvo do proprio lado (salvar a criatura, sacrificio de valor): nao tira nada do adversario
_OWN = re.compile(r'(destroy|exile) (up to (one|two|three) |another |any number of )?(other )?target (?:[a-z\-]+,? ){1,5}you (control|own)\b')
_BLINK = re.compile(r'exile (up to one |another )?target (?:[a-z\-]+ ){0,3}(creature|permanent)[^.]*[.,] (then )?return (that card|it|them|those cards) to the battlefield')
_DAMAGE = re.compile(r'deals? (?P<n>\d+|x|that much|damage equal)\s?(damage)? ?(divided as you choose among|to) (any number of |up to one |up to two |one or two |any |another |each of )?'
                     r'(target(?! player| opponent)|any target|one, two, or three|or two|attacking|creature)')
_MINUS = re.compile(r'(target|enchanted) creature gets [+\-]?(\d+|x)/-(?P<n>\d+|x)')
_SWEEP = re.compile(r'(destroy|exile) all (other )?(?:[a-z\-]+ )?(creatures|permanents)|all creatures get -|deals (\d+|x) damage to each (other )?creature|each creature with')
_PUMP = re.compile(r'(target creature|target creature you control|creatures you control|each creature you control)( gets?| get) \+(\d+|x)/\+(\d+|x)')
_ADD = re.compile(r'add (?P<what>[^.]*)', re.I)
_ENTERS = re.compile(r'when(ever)? [^.,]{0,40}?(enters|comes into play)[^.]*?, (?P<what>[^.]*)')
_TOKENS = re.compile(r'create (?P<n>a|an|two|three|four|five|six|x|\d+) (?:tapped )?(?P<p>\d+)/(?P<t>\d+)(?P<rest>[^.]*?)creature tokens?(?P<tail>[^.]*)')
_GRANTS = ('flying', 'trample', 'lifelink', 'first strike', 'double strike', 'menace', 'vigilance', 'fear', 'intimidate', 'deathtouch', 'indestructible')
_TAPPER = re.compile(r'\{t\}[^:.]*: tap target (?!land)[^.]*(creature|permanent)|tap target (artifact, creature|creature)[^.]*\. (it|that creature) doesn\'t untap')
_NEUTRAL = re.compile(r'enchanted creature (loses all abilities|becomes|has base power and toughness)|tap target [^.]*creature[^.]*\. (it|that creature) doesn\'t untap')
_PING = re.compile(r'\{t\}[^:.]*: [^.]*deals (\d+|x) damage to (any target|target creature|target attacking)')


@dataclass
class Sheet:
    id: int
    name: str
    score: float
    colors: str = ''          # cores do custo, WUBRG
    identity: str = ''
    cmc: float = 0
    role: str = OTHER
    creature: bool = False
    pips: dict = field(default_factory=dict)      # {'R': 2}: simbolos que so aquela cor paga
    makes: str = ''           # cores que a carta gera ou busca (terreno, artefato de mana...)
    bot_ok: int = 2
    tribes: tuple = ()
    basic: bool = False
    rarity: str = 'common'
    leader: bool = False      # pode ser o comandante no draft de Commander
    needs: tuple = ()         # cada simbolo colorido e as cores que o pagam: ('R', 'WU')

    @property
    def land(self):
        return self.role == LAND

    def castable(self, colors):
        return all(any(color in colors for color in need) for need in self.needs)


def ordered(colors):
    return ''.join(color for color in COLORS if color in (colors or ''))


def _int(value):
    match = re.match(r'-?\d+', str(value or ''))
    return int(match.group()) if match else None


def _pips(cost):
    pips = {}
    for symbol in re.findall(r'\{([^}]+)\}', (cost or '').split('//')[0]):
        if symbol in COLORS and len(symbol) == 1:
            pips[symbol] = pips.get(symbol, 0) + 1
    return pips


def cost_needs(cost, colors=''):
    """Simbolos coloridos do custo da frente. {2/W} e {W/P} dao para pagar sem a cor: nao entram."""
    needs = []
    symbols = re.findall(r'\{([^}]+)\}', (cost or '').split('//')[0])
    for symbol in symbols:
        parts = symbol.split('/')
        if len(parts) > 1 and any(part not in COLORS for part in parts):
            continue
        payers = ordered(parts)
        if payers:
            needs.append(payers)
    if not symbols:       # sem custo (suspender, indicador de cor): vale a cor da carta
        needs = list(ordered((colors or '').replace(',', '')))
    return tuple(needs)


def cost_colors(cost, colors=''):
    """Cores que o custo exige. Hibrido conta como a primeira cor so se nao houver outra: aqui valem todas."""
    found = {symbol for part in re.findall(r'\{([^}]+)\}', (cost or '').split('//')[0]) for symbol in part.split('/') if symbol in COLORS}
    return ordered(found) if found else ordered((colors or '').replace(',', ''))


def mana_made(type_line, text):
    """Cores que a carta produz ou vai buscar."""
    low = (text or '').lower()
    made = set()
    front = (type_line or '').lower()
    if 'land' in front:
        made |= {color for word, color in LAND_TYPES.items() if word in front}
    for match in _ADD.finditer(text or ''):
        what = match.group('what')
        if re.search(r'any (one )?color|any type|any combination of colors|chosen color', what, re.I):
            return COLORS
        made |= {symbol for symbol in re.findall(r'\{([WUBRG])\}', what)}
        made |= {part for pair in re.findall(r'\{([WUBRG])/([WUBRG])\}', what) for part in pair}
    if re.search(r'search your library for (a|up to two|up to one|up to three|two) (basic )?(land|snow land)', low):
        return COLORS
    if 'search your library' in low:
        made |= {color for word, color in LAND_TYPES.items() if re.search(r'search your library for [^.]*\b%s\b' % word, low)}
    return ordered(made)


def _damage(low):
    best = None
    for match in _DAMAGE.finditer(low):
        value = match.group('n')
        amount = int(value) if value.isdigit() else 4
        best = max(best or 0, amount)
    return best


def _removal(low):
    """Nota de remocao, ou None. So olha efeitos sobre criatura dos outros."""
    low = _BLINK.sub('~', _OWN.sub('~', low))
    amount = _damage(low)
    best = None
    if amount:
        best = {1: 42, 2: 55, 3: 62}.get(amount, 66)
    match = _MINUS.search(low)
    if match:
        size = match.group('n')
        size = int(size) if size.isdigit() else 4
        if size >= 1:
            best = max(best or 0, {1: 38, 2: 55, 3: 61}.get(size, 65))
    match = _HARD.search(low)
    if match:
        found = match.group(0)
        value = 66
        if _RESTRICTED.search(low[match.start():match.end() + 40]):
            value -= 7
        if 'sacrifices' in found or 'doesn\'t untap' in found or 'fight' in found or 'power to' in found:
            value -= 5
        if 'gain control' in found and 'until end of turn' in low:
            value = 34
        if 'can\'t attack' in found and 'block' not in found:
            value -= 10
        best = max(best or 0, value)
    if best:
        if _HATE.search(low):
            best -= 24
        elif re.search(r'target creature with flying|to target creature with|creatures? with flying\.$', low) and not re.search(r'any target|without flying', low):
            best -= 31
        elif re.search(r'(creature|creatures) with flying|unless (its|that) (controller|player) pays|can\'t attack unless', low):
            best -= 15
    return best


def _token_body(low):
    """Corpo das fichas criadas, na mesma conta do corpo de uma criatura. Fichas condicionais valem menos."""
    total = 0.0
    for match in _TOKENS.finditer(low):
        count = NUM.get(match.group('n')) or (3 if match.group('n') == 'x' else int(match.group('n')) if match.group('n').isdigit() else 1)
        size = int(match.group('p')) * 1.15 + int(match.group('t')) * 0.85
        if 'flying' in match.group('rest') + match.group('tail'):
            size *= 1.5
        line = low[low.rfind('\n', 0, match.start()) + 1:match.start()]
        sentence = line[line.rfind('.') + 1:]
        if 'kicked' in sentence or ':' in sentence or 'if ' in sentence:
            count *= 0.35
        total += min(count, 5) * size
    return min(total, 14.0)


def _real_cost(low, cmc):
    """Custo que se paga de verdade quando a carta tem um caminho mais barato."""
    if re.search(r'(^|\n)delve', low):
        return max(2.0, cmc - 4)
    ninja = re.search(r'ninjutsu ((?:\{[^}]+\})+)', low)
    if ninja:
        symbols = re.findall(r'\{([^}]+)\}', ninja.group(1))
        return min(cmc, sum(int(symbol) if symbol.isdigit() else 1 for symbol in symbols))
    return cmc


def _creature_score(card, low, keywords, cmc):
    power, toughness = _int(card.power), _int(card.toughness)
    star = power is None or toughness is None or '*' in f'{card.power}{card.toughness}' \
        or bool(re.search(r'(~|this creature) gets \+1/\+[01] for each', low))
    power, toughness = power or 0, toughness or 0
    cmc = _real_cost(low, cmc)
    if star:
        power = max(power, min(4, round(cmc * 0.8)))
        toughness = max(toughness, min(4, round(cmc * 0.8)))
    body = power * 1.15 + toughness * 0.85 + _token_body(low)
    score = 43 + 5.0 * max(-3.2, min(4.5, body - (1.42 * cmc + 1.0))) - (4 if cmc <= 1 else 0)
    for word, value in _KEYWORDS.items():
        if word in keywords:
            if word in ('flying', 'shadow', 'fear', 'intimidate', 'horsemanship', 'unblockable', 'menace', 'double strike'):
                value = value * (0.4 if power < 1 else 0.8 if power == 1 else 1.1 if power == 2 else 1.4 if power == 3 else 1.8)
            score += value
    if "can't be blocked" in low and 'except' not in low:
        score += 6
    if _PING.search(low):
        score += 21
    for match in _ENTERS.finditer(low):
        what = match.group('what')
        kill = _removal(what)
        if kill:
            score += 4 + (kill - 40) * 0.5
        if 'draw' in what:
            score += 7
        if re.search(r'return (up to one |up to two )?target [^.]*creature card', what):
            score += 12
        elif 'return target' in what:
            score += 10
        if 'loses' in what and 'life' in what:
            score += 6
        if 'scry' in what or 'surveil' in what:
            score += 3
        if 'counter on' in what:
            score += 4
        if 'gain' in what and 'life' in what:
            score += 2
        if 'search' in what:
            score += 4
        if 'discard' in what:
            score += 5
        break
    hits = re.search(r'whenever [^.]* deals (combat )?damage to (a player|an opponent)[^.,]*, (?P<what>[^.]*)', low)
    if hits:
        score += 10 if re.search(r'draw|discard|destroy|exile|create', hits.group('what')) else 4
    if re.search(r'\{t\}[^:.]*: (target player )?draws? a card', low):
        score += 17
    if _TAPPER.search(low):
        score += 14
    if re.search(r'(?:land|plains|island|swamp|mountain|forest)cycling|(^|\n)cycling \{', low):
        score += 4
    if re.search(r'exile all cards from your library|you lose the game|skip your draw step', low):
        score -= 45
    if re.search(r"doesn't untap during your untap step", low):
        score -= 12
    if re.search(r'at the beginning of your upkeep, (sacrifice|you lose|~ deals|pay)|cumulative upkeep|echo \{|skip your|unless you pay', low):
        score -= 9
    if re.search(r"~ can't block|this creature can't block", low):
        score -= 5
    if re.search(r"(~|this creature) can't attack", low):
        score -= 9
    if re.search(r'sacrifice (~|this creature) (at|unless)|as an additional cost to cast', low):
        score -= 12
    if 'enters tapped' in low or 'enters the battlefield tapped' in low:
        score -= 2
    if re.search(r'other (?:[a-z]+ )?creatures you control get \+', low):
        score += 11
    if re.search(r'\{[^}]+\}[^:.]*: (~|this creature) gets \+', low):
        score += 3
    if not low.strip():
        score -= 2
    if cmc > 5:
        score -= (cmc - 5) * 3 + max(0, cmc - 7) * 6
    if power == 0 and 'defender' not in keywords and not star:
        score -= 4
    return score


def _worn_score(low, cmc, equipment):
    """Equipamento e aura que melhora a propria criatura: o que da, quanto custa mover, se volta para a mao."""
    gives = re.search(r'creature [^.]*?gets \+(\d+|x)/\+(\d+|x)', low)
    power, toughness = ((3 if value == 'x' else int(value)) for value in gives.groups()) if gives else (0, 0)
    words = sum(1 for word in _GRANTS if re.search(r'(enchanted|equipped) creature [^.]*\b(gets|has|gains)[^.]*\b' + word, low))
    if equipment:
        move = re.search(r'equip (?:[a-z ]*)\{(\d+)\}', low)
        move = int(move.group(1)) if move else 3
        value = 30 + (13 * power if power > 1 else 4 * power) + 5 * toughness + 7 * words - 5 * max(0, move - 1) - 2 * cmc
        return max(20, min(72, value))
    value = 16 + 6 * power + 3 * toughness + 7 * words - 3 * max(0, cmc - 2)
    if re.search(r'return (~|this card|it) to its owner\'s hand|draw a card|totem armor|umbra armor', low):
        value += 12
    return max(12, min(58, value))


def _spell_score(card, low, cmc, front):
    """(nota, papel) do que nao e criatura nem terreno."""
    if 'planeswalker' in front:
        return 76 - max(0, cmc - 5) * 4, OTHER
    if _SWEEP.search(low):
        return 58 - max(0, cmc - 5) * 3 - (24 if _HATE.search(low) else 0), REMOVAL
    kill = _removal(low)
    if 'land' not in front and re.search(r'x damage (divided|to )', low):
        kill = max(kill or 0, 66)
    if re.search(r'deals damage to (any target|target creature)[^.]* equal to', low):
        kill = max(kill or 0, 64)
    if not kill and ('aura' in front or 'enchantment' in front or 'instant' in front) and _NEUTRAL.search(low) \
            and not re.search(r'enchanted creature (becomes|has)[^.]*(flying|[4-9]/[4-9])', low):
        kill = 57
    pump = _PUMP.search(low)
    instantish = 'instant' in front or 'sorcery' in front or 'aura' in front
    if kill and not (pump and 'fight' not in low and 'aura' in front):
        kill -= max(0, cmc - 3) * 3.5
        if cmc <= 1:
            kill += 3
        if 'instant' in front:
            kill += 2
        if 'draw a card' in low:
            kill += 3
        if not instantish:
            kill -= 6
        return kill, REMOVAL
    makes = mana_made(front, card.oracle_text)
    if 'artifact' in front and re.search(r'\{t\}: add \{c\}', low):
        return (76 if '{c}{c}' in low and cmc <= 2 else 45 - max(0, cmc - 2) * 5), FIXER if makes else OTHER
    if 'equipment' not in front and _TAPPER.search(low):
        return 56 - max(0, cmc - 4) * 3, OTHER
    if makes and cmc <= 4 and ('add ' in low or 'land' in low):
        return (39 if len(makes) > 1 else 33) - (max(0, cmc - 3) * 4) + (3 if cmc <= 2 else 0), FIXER
    if _BLINK.search(low):
        return 33 + (3 if 'draw a card' in low else 0), TRICK
    if pump and 'aura' not in front and 'equipment' not in front:
        everyone = re.search(r'creatures you control get \+(\d+|x)', low)
        if everyone and (everyone.group(1) == 'x' or int(everyone.group(1)) >= 3):
            return 60, TRICK
        return 40 - max(0, cmc - 2) * 4 + (4 if 'draw a card' in low else 0) + (3 if everyone else 0), TRICK
    if 'equipment' in front or 'aura' in front:
        return _worn_score(low, cmc, 'equipment' in front), OTHER
    tokens = _token_body(low)
    if tokens:
        return 46 + 4.5 * max(-3.5, min(4.0, tokens - (1.42 * cmc + 1.0))), OTHER
    if re.search(r'create[s]? (a|an|two|three|four|five|x|\d+)[^.]*creature token', low):
        return 46 - max(0, cmc - 4) * 3, OTHER
    draw = re.search(r'draw (two|three|four|five|x|\d) cards', low)
    if draw:
        return 43 - max(0, cmc - 4) * 3 - (12 if 'each player' in low else 0), OTHER
    if 'counter target' in low:
        return 39 - max(0, cmc - 3) * 3 - (8 if re.search(r'counter target (?!spell)', low) else 0), OTHER
    if re.search(r'return (up to one |up to two |two )?target (?:nonland |attacking )?(creature|permanent)s? to', low):
        return 36 - max(0, cmc - 2) * 2 + (9 if 'draw a card' in low else 0), OTHER
    if re.search(r'return (up to one |up to two |up to three |two )?target creature cards?', low):
        return (42 if 'battlefield' in low else 36) - max(0, cmc - 3) * 2, OTHER
    if re.search(r'(target (player|opponent)|each opponent) discards', low):
        return 42 - max(0, cmc - 3) * 3, OTHER
    if re.search(r'tap (up to )?(two|three|x|all)|can\'t block this turn', low):
        return 34, TRICK
    if re.search(r'draw a card', low):
        return 34, OTHER
    if re.search(r'destroy target (artifact|enchantment|land|noncreature)|destroy all (artifact|enchantment|land|island|swamp|plains|mountain|forest)', low):
        return 23, OTHER
    if re.search(r'deals (\d|x) damage to (target player|target opponent|each opponent)', low):
        return 34, OTHER
    return 25, OTHER


def _reads(card):
    """0 o bot nao joga, 1 joga em parte, 2 joga inteira."""
    try:
        from engine.bot.cards import read_card
        info = read_card(card)
    except Exception:   # noqa: BLE001 - carta estranha nao pode derrubar o draft
        return 1
    if not getattr(info, 'playable', True):
        return 0
    return 1 if getattr(info, 'unread', None) else 2


def sheet_of(card, reads=True):
    """Ficha de draft de uma carta (Card ou qualquer objeto com os mesmos campos)."""
    name = card.name or ''
    front = (card.type_line or '').split(' // ')[0].lower()
    text = card.oracle_text or ''
    short = name.split(' // ')[0]
    low = re.sub(r'\([^)]*\)', '', text).replace(short, '~').replace(short.split(',')[0], '~').lower()
    cmc = float(card.cmc or 0)
    keywords = {word.strip().lower() for word in (card.keywords or '').split(',') if word.strip()}
    if not keywords:
        first = low.split('\n')
        keywords = {word for word in _KEYWORDS for line in first if line.startswith(word) or f', {word}' in line[:60]}
    basic = 'basic' in front and 'land' in front
    makes = mana_made(front, text)
    creature = 'creature' in front
    if 'land' in front and not creature:
        role = LAND
        score = 2 if basic else (47 if len(makes) == 5 else 43 if len(makes) >= 2 else 24)
        if basic and 'snow' in front:
            score = 6
        if not basic and ('enters tapped' not in low and 'enters the battlefield tapped' not in low):
            score += 3
        if re.search(r'becomes a \d+/\d+', low):
            score += 14
    elif creature:
        role = CREATURE
        score = _creature_score(card, low, keywords, cmc)
        if makes and '{t}: add' in low:
            score += 7
    else:
        score, role = _spell_score(card, low, cmc, front)
        if 'vehicle' in front:
            score = max(score, 44)
    rarity = card.rarity or 'common'
    if not basic:
        score += RARITY_BONUS.get(rarity, 0) * (0.5 if role == LAND else 1)
        if card.back_face_oracle_text and (card.layout or '') in ('transform', 'modal_dfc', 'adventure', 'split', 'saga'):
            score += 4
        rank = getattr(card, 'edhrec_rank', None)
        if rank and role != LAND:
            score += 3 if rank < 1000 else 2 if rank < 4000 else 1 if rank < 10000 else 0
    if re.search(r'\bcommanders?\b|\bcommand zone\b|your opponents each|choose a background|\bpartner\b', low):
        score -= 22
    elif re.search(r'each other player|two or more opponents|different players?|will of the council|council\'s dilemma|defending player\. .*each opponent|\bmyriad\b|\bmelee\b|assist', low):
        score -= 7
    colors = cost_colors(card.mana_cost, card.colors)
    identity = ordered((card.color_identity or '').replace(',', '')) or colors
    subtypes = ()
    if creature:
        tail = re.split(r'—|-- ', (card.type_line or '').split(' // ')[0])
        subtypes = tuple(tail[1].split()) if len(tail) > 1 else ()
    return Sheet(
        id=card.pk, name=name, score=round(max(1.0, min(99.0, score)), 1), colors=colors,
        identity=identity, cmc=cmc, role=role, creature=creature,
        pips=_pips(card.mana_cost), makes=makes, bot_ok=(2 if role == LAND else _reads(card)) if reads else 2,
        tribes=subtypes, basic=basic, rarity=rarity,
        leader=bool(identity) and getattr(card, 'commander_legal', '') != 'banned' and (
            'legendary' in front and creature or 'can be your commander' in (card.oracle_text or '')),
        needs=() if role == LAND else cost_needs(card.mana_cost, card.colors))


_cache = {}
_guard = threading.Lock()
FIELDS = ('id', 'name', 'type_line', 'oracle_text', 'mana_cost', 'cmc', 'colors', 'color_identity', 'power', 'toughness', 'loyalty',
          'rarity', 'keywords', 'layout', 'edhrec_rank', 'commander_legal', 'back_face_oracle_text', 'back_face_type_line', 'back_face_name',
          'back_face_mana_cost', 'back_face_power', 'back_face_toughness', 'back_face_loyalty')


def sheets(ids):
    """{id da carta: Sheet}. A ficha de uma impressao nao muda, entao fica guardada."""
    from cards.models import Card
    ids = set(ids)
    found = {pk: _cache.get(pk) for pk in ids}
    missing = [pk for pk, sheet in found.items() if sheet is None]
    if missing:
        fresh = {}
        for start in range(0, len(missing), 500):
            for card in Card.objects.filter(pk__in=missing[start:start + 500]).only(*FIELDS):
                fresh[card.pk] = sheet_of(card)
        with _guard:
            if len(_cache) > 8000:
                _cache.clear()
            _cache.update(fresh)
        found.update(fresh)
    return {pk: sheet for pk, sheet in found.items() if sheet is not None}


def forget():
    with _guard:
        _cache.clear()
