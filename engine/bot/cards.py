"""BOT: o que o bot entende de uma carta, por padroes estritos do texto Oracle (sem Django).

O bot NAO entende todo texto de Magic e nao finge que entende. Cada frase da carta ou casa
inteira com um padrao daqui ou fica marcada como nao lida:
  - magica (instantanea / feitico) com frase nao lida: o bot nao joga;
  - permanente com linha nao lida: o bot joga a permanente e o registro mostra o texto para o
    humano aplicar o que afetar o lado dele.

`read(...)` devolve um CardInfo com tipos, palavras-chave, papeis (para avaliar) e efeitos
(para aplicar). Quem aplica os efeitos na mesa e effects.py.
"""
import re
from dataclasses import dataclass, field, replace

from engine.assist import abilities as A
from engine.assist import effects as AE
from engine.assist.sources import read_ability

X_MARK = 77            # numero que fica no lugar do X ao ler a carta; with_x troca pelo X escolhido

NUMBER_WORDS = {
    'a': 1, 'an': 1, 'one': 1, 'two': 2, 'three': 3, 'four': 4, 'five': 5, 'six': 6, 'seven': 7,
    'eight': 8, 'nine': 9, 'ten': 10, 'eleven': 11, 'twelve': 12, 'thirteen': 13,
}
_NUM = r'(a|an|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|\d+)'

# Palavras-chave que entram na conta de combate ou na escolha de alvos
COMBAT_KEYWORDS = (
    'flying', 'reach', 'first strike', 'double strike', 'deathtouch', 'trample', 'lifelink',
    'vigilance', 'haste', 'menace', 'defender', 'indestructible', 'hexproof', 'shroud', 'flash',
)
KEYWORD_NAMES = {
    'flying': 'voar', 'reach': 'alcance', 'first strike': 'iniciativa', 'double strike': 'golpe duplo',
    'deathtouch': 'toque mortífero', 'trample': 'atropelar', 'lifelink': 'vínculo com a vida',
    'vigilance': 'vigilância', 'haste': 'ímpeto', 'menace': 'ameaçar', 'defender': 'defensor',
    'indestructible': 'indestrutível', 'hexproof': 'resistência a magia', 'shroud': 'manto',
    'flash': 'lampejo', 'ward': 'resguardo', 'protection': 'proteção', 'unblockable': 'imbloqueável',
    'cant_block': 'não bloqueia',
}
# Palavras-chave sem efeito na conta do bot, mas que nao contam como "texto nao lido"
_HARMLESS_KEYWORDS = ('changeling', 'devoid')
_KEYWORD_PART = re.compile(
    r'^(?:(%s)|(ward)(?: \{[^}]+\}|—.+)?|(protection) from .+)$' % '|'.join(COMBAT_KEYWORDS + _HARMLESS_KEYWORDS), re.I)

BASIC_LAND_NAMES = ('Plains', 'Island', 'Swamp', 'Mountain', 'Forest', 'Wastes')
_COLOR_WORDS = {'white': 'W', 'blue': 'U', 'black': 'B', 'red': 'R', 'green': 'G'}
_BASIC_COLORS = {'Plains': 'W', 'Island': 'U', 'Swamp': 'B', 'Mountain': 'R', 'Forest': 'G'}
COLOR_NAMES = {'W': 'branco', 'U': 'azul', 'B': 'preto', 'R': 'vermelho', 'G': 'verde', 'C': 'incolor'}


def number(text):
    text = (text or '').strip().lower()
    if text.isdigit():
        return int(text)
    return NUMBER_WORDS.get(text)


def to_int(value, default=0):
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return default


# ---------------------------------------------------------------- alvos
@dataclass(frozen=True)
class Filter:
    """Que permanentes um efeito pode mirar. types vazio = qualquer permanente."""
    types: tuple = ()            # 'creature', 'artifact', 'enchantment', 'planeswalker', 'land'
    exclude: tuple = ()          # tipos que NAO pode ('land', 'creature', 'token', 'artifact'...)
    controller: str = 'any'      # 'any', 'opp', 'you'
    flying: bool = False
    power_min: int = None
    power_max: int = None
    toughness_max: int = None
    mv_max: int = None
    mv_min: int = None
    combat: bool = False         # so atacando ou bloqueando
    tapped: bool = None
    not_colors: tuple = ()       # 'nonblack' -> ('B',)
    legendary: bool = None

    def describe(self):
        return ' ou '.join(self.types) or 'permanente'


_TYPE_WORDS = ('creature', 'artifact', 'enchantment', 'planeswalker', 'land', 'battle')
_TARGET_RE = re.compile(
    r'^(?P<pre>(?:(?:non[a-z]+|attacking or blocking|attacking|blocking|tapped|untapped|legendary|another) )*)'
    r'(?P<noun>[a-z]+(?:(?:, | or |, or | and/or )[a-z]+)*)'
    r'(?P<ctrl> an opponent controls| you don\'t control| you control| your opponents control)?'
    r'(?: with (?P<cond>.+?))?$', re.I)
_COND_RE = re.compile(
    r'^(?:(?P<fly>flying)|power (?P<pn>\d+) or (?P<pd>greater|less)|toughness (?P<tn>\d+) or (?P<td>less)'
    r'|mana value (?P<mn>\d+) or (?P<md>less|greater))$', re.I)


def parse_target(text):
    """'nonland permanent an opponent controls' -> Filter, ou None se nao der para ler com certeza."""
    match = _TARGET_RE.match((text or '').strip())
    if not match:
        return None
    types, exclude, not_colors = [], [], []
    combat, tapped, legendary = False, None, None
    for word in match.group('pre').replace('attacking or blocking', 'attacking_or_blocking').split():
        low = word.lower()
        if low in ('attacking', 'blocking', 'attacking_or_blocking'):
            combat = True
        elif low == 'tapped':
            tapped = True
        elif low == 'untapped':
            tapped = False
        elif low == 'legendary':
            legendary = True
        elif low == 'another':
            continue
        elif low.startswith('non'):
            rest = low[3:]
            if rest in _TYPE_WORDS or rest == 'token':
                exclude.append(rest)
            elif rest in _COLOR_WORDS:
                not_colors.append(_COLOR_WORDS[rest])
            elif rest == 'legendary':
                legendary = False
            else:
                return None
        else:
            return None
    for noun in re.split(r', or |, | or | and/or ', match.group('noun').lower()):
        if noun == 'permanent':
            types = []
            break
        if noun not in _TYPE_WORDS:
            return None
        types.append(noun)
    else:
        if not types:
            return None
    controller = 'any'
    ctrl = (match.group('ctrl') or '').strip().lower()
    if ctrl in ('an opponent controls', "you don't control", 'your opponents control'):
        controller = 'opp'
    elif ctrl == 'you control':
        controller = 'you'
    extra = {}
    if match.group('cond'):
        cond = _COND_RE.match(match.group('cond').strip())
        if not cond:
            return None
        if cond.group('fly'):
            extra['flying'] = True
        elif cond.group('pn'):
            extra['power_min' if cond.group('pd').lower() == 'greater' else 'power_max'] = int(cond.group('pn'))
        elif cond.group('tn'):
            extra['toughness_max'] = int(cond.group('tn'))
        elif cond.group('mn'):
            extra['mv_max' if cond.group('md').lower() == 'less' else 'mv_min'] = int(cond.group('mn'))
    return Filter(types=tuple(types), exclude=tuple(exclude), controller=controller, combat=combat, tapped=tapped,
                  not_colors=tuple(not_colors), legendary=legendary, **extra)


# ---------------------------------------------------------------- efeitos
@dataclass
class Effect:
    """Um efeito que o bot sabe aplicar.

    kind:
      remove      destroy / exile / bounce de um alvo                (how, target=Filter, riders)
      wipe        destroy / exile de todos de um grupo               (how, target=Filter)
      damage      N de dano                                          (amount, to: 'any' | 'creature' | 'player' | 'each_opp' | 'each_creature' | 'each_opp_creature' | 'each_player', target=Filter)
      draw        compra N                                           (amount)
      discard     descarta N da propria mao (depois de comprar)      (amount)
      gain        ganha N de vida                                    (amount)
      lose        perde N de vida (o proprio bot)                    (amount)
      drain       cada oponente perde N (e o bot ganha `gain`)       (amount, gain)
      tokens      cria fichas de criatura                            (amount, token)
      fetch       busca terreno(s) basico(s) na biblioteca           (amount, to: 'battlefield' | 'hand' | 'split', tapped, land_types)
      recur       devolve criatura do proprio cemiterio              (amount, to: 'hand' | 'battlefield')
      counters    poe N marcadores +1/+1                             (amount, on: 'target' | 'each' | 'self')
      pump        +P/+T (e palavras-chave) ate o fim do turno        (power, toughness, keywords, on: 'target' | 'team')
    """
    kind: str
    amount: int = 0
    power: int = 0
    toughness: int = 0
    keywords: tuple = ()
    how: str = ''
    to: str = ''
    target: Filter = None
    gain: int = 0
    token: dict = None
    tapped: bool = False
    land_types: tuple = ()
    on: str = ''
    riders: list = field(default_factory=list)
    optional: bool = False


_TOKEN_RE = re.compile(
    r'^[Cc]reates? ' + _NUM + r' (?:(tapped) )?(\d+)/(\d+) '
    r'((?:(?:white|blue|black|red|green|colorless)(?:, | and |, and )?)+) '
    r'((?:[A-Z][a-z\'-]+ )+?)(artifact |enchantment )?creature tokens?'
    r'(?: with ([a-z ,]+?))?$')
_NAMED_TOKEN_RE = re.compile(r'^[Cc]reates? ' + _NUM + r' (?:(tapped) )?(Treasure|Food|Clue|Blood|Map|Powerstone) tokens?$')
_NAMED_TOKENS = {
    'Treasure': ('Artifact — Treasure', '{T}, Sacrifice this artifact: Add one mana of any color.'),
    'Food': ('Artifact — Food', '{2}, {T}, Sacrifice this artifact: You gain 3 life.'),
    'Clue': ('Artifact — Clue', '{2}, Sacrifice this artifact: Draw a card.'),
    'Blood': ('Artifact — Blood', '{1}, {T}, Discard a card, Sacrifice this artifact: Draw a card.'),
    'Map': ('Artifact — Map', '{1}, {T}, Sacrifice this artifact: Target creature you control explores.'),
    'Powerstone': ('Artifact — Powerstone', '{T}: Add {C}. This mana can\'t be spent to cast a nonartifact spell.'),
}


def _keyword_list(text):
    """'flying and lifelink' / 'flying, vigilance, and trample' -> ['flying', 'lifelink'] ou None."""
    parts = [part.strip() for part in re.split(r', and |, | and ', (text or '').strip()) if part.strip()]
    if not parts or any(part.lower() not in COMBAT_KEYWORDS for part in parts):
        return None
    return [part.lower() for part in parts]


def parse_token(sentence):
    """Ficha descrita no texto -> {'count', 'name', 'type', 'power', 'toughness', 'colors', 'keywords', 'tapped'}."""
    match = _TOKEN_RE.match(sentence)
    if match:
        count = number(match.group(1))
        keywords = _keyword_list(match.group(8)) if match.group(8) else []
        if count is None or keywords is None:
            return None
        colors = ''.join(_COLOR_WORDS[word] for word in re.findall(r'white|blue|black|red|green', match.group(5)))
        subtypes = match.group(6).strip()
        kind = (match.group(7) or '').strip().capitalize()
        return {
            'count': count, 'name': subtypes, 'power': match.group(3), 'toughness': match.group(4), 'colors': colors,
            'type': ('%s Creature — %s' % (kind, subtypes)).strip(), 'keywords': keywords,
            'abilities': ', '.join(word.capitalize() for word in keywords), 'tapped': bool(match.group(2)),
        }
    match = _NAMED_TOKEN_RE.match(sentence)
    if match:
        count = number(match.group(1))
        if count is None:
            return None
        type_line, text = _NAMED_TOKENS[match.group(3)]
        return {'count': count, 'name': match.group(3), 'power': '', 'toughness': '', 'colors': '', 'type': type_line,
                'keywords': [], 'abilities': text, 'tapped': bool(match.group(2)), 'row': 'enchantments'}
    return None


_FETCH_KIND = r'(basic land|basic (?:Plains|Island|Swamp|Mountain|Forest)|(?:Plains|Island|Swamp|Mountain|Forest)(?: or (?:Plains|Island|Swamp|Mountain|Forest))?)'
_FETCH_RE = re.compile(
    r'^search your library for (?:(a|an)|up to ' + _NUM + r') ' + _FETCH_KIND + r' cards?, '
    r'(?:reveal (?:it|them|that card|those cards), )?'
    r'put (?:it|them|that card|those cards) (onto the battlefield( tapped)?|into your hand), then shuffle$', re.I)
_FETCH_SPLIT_RE = re.compile(
    r'^search your library for up to two basic land cards, reveal those cards, put one onto the battlefield tapped '
    r'and the other into your hand, then shuffle$', re.I)
_DAMAGE_RE = re.compile(r'^(?:~|it|this spell) deals ' + _NUM + r' damage to (.+)$', re.I)
_DAMAGE_TO = {
    'any target': ('any', None), 'target player': ('player', None), 'target opponent': ('player', None),
    'target player or planeswalker': ('player', None), 'target opponent or planeswalker': ('player', None),
    'each opponent': ('each_opp', None), 'each creature': ('each_creature', None),
    'each player': ('each_player', None), 'each creature your opponents control': ('each_opp_creature', None),
    'each creature and each player': ('each_creature_player', None),
    'each other creature': ('each_creature', None),
}
_WIPE_GROUPS = {
    'creatures': Filter(types=('creature',)), 'artifacts': Filter(types=('artifact',)),
    'enchantments': Filter(types=('enchantment',)), 'planeswalkers': Filter(types=('planeswalker',)),
    'artifacts and enchantments': Filter(types=('artifact', 'enchantment')),
    'nonland permanents': Filter(exclude=('land',)),
    'creatures and planeswalkers': Filter(types=('creature', 'planeswalker')),
    'artifacts, creatures, and enchantments': Filter(types=('artifact', 'creature', 'enchantment')),
    'other creatures': Filter(types=('creature',)),
    'creatures your opponents control': Filter(types=('creature',), controller='opp'),
    'nontoken creatures': Filter(types=('creature',), exclude=('token',)),
    'tokens': None,
}

# Frases que acompanham uma remocao e nao mudam o que o bot faz
_RIDER_IGNORE = re.compile(
    r"^(?:it can't be regenerated|they can't be regenerated|a creature destroyed this way can't be regenerated"
    r"|if (?:that|the) (?:creature|permanent) would die this turn, exile it instead)$", re.I)
_RIDER_WIPE_GAIN = re.compile(r'^you gain ' + _NUM + r' life for each (?:creature|permanent) destroyed this way$', re.I)
_RIDER_TOKEN = re.compile(r'^its controller (creates? .+)$', re.I)
_RIDER_LIFE_POWER = re.compile(r'^its controller gains life equal to its (power|toughness)$', re.I)
_RIDER_LIFE = re.compile(r'^its controller gains ' + _NUM + r' life$', re.I)
_RIDER_LAND = re.compile(
    r'^its controller may search their library for a basic land card, put (?:that card|it) onto the battlefield tapped, then shuffle$', re.I)
# Frases de custo que o bot ignora: paga sempre o custo impresso inteiro (nunca menos)
_IGNORABLE = re.compile(r"^(?:this spell costs \{[^}]+\}(?:\{[^}]+\})* less to cast .+|(?:this spell|~) can't be countered)$", re.I)
# Jeitos opcionais de usar a carta que o bot nao usa (joga sempre do jeito normal)
_OPTIONAL_LINE = re.compile(
    r'^(?:Cycling|[A-Z][a-z]+cycling|Basic landcycling|Flashback|Reinforce|Overload|Buyback|Retrace|Jump-start|Foretell|'
    r'Escape|Madness|Plot|Embalm|Eternalize|Unearth|Encore|Disturb|Bestow|Evoke|Dash|Blitz|Morph|Megamorph|Disguise|'
    r'Ninjutsu|Channel|Transmute|Forecast|Scavenge|Boast|Outlast|Level up|Crew|Reconfigure|Mutate|Prototype|'
    r'More Than Meets the Eye|Freerunning|Spectacle|Surge|Emerge|Awaken|Entwine|Kicker|Multikicker|Cleave)\b')


def parse_effect(sentence):
    """Uma frase (sem ponto final, nome da carta ja trocado por ~) -> Effect ou None."""
    text = sentence.strip()
    low = text.lower()

    match = re.match(r'^(destroy|exile) target (.+)$', text, re.I)
    if match:
        target = parse_target(match.group(2))
        if target is not None:
            return Effect('remove', how=match.group(1).lower(), target=target)
        return None
    match = re.match(r"^return (?:up to one )?target (.+) to its owner's hand$", text, re.I)
    if match:
        target = parse_target(match.group(1))
        if target is not None and 'card' not in match.group(1):
            return Effect('remove', how='bounce', target=target)
        return None
    match = re.match(r'^(destroy|exile) (?:all|each) (.+)$', text, re.I)
    if match:
        group = _WIPE_GROUPS.get(match.group(2).lower())
        if group is not None:
            return Effect('wipe', how=match.group(1).lower(), target=group)
        return None
    match = re.match(r'^target creature(?: you control)? gets \+(\d+)/\+(\d+)(?: and gains (.+?))? until end of turn$', text, re.I)
    if match:
        extra = _keyword_list(match.group(3)) if match.group(3) else []
        if extra is not None:
            return Effect('pump', on='target', power=int(match.group(1)), toughness=int(match.group(2)), keywords=tuple(extra))
        return None
    match = re.match(r'^creatures you control get \+(\d+)/\+(\d+)(?: and gain (.+?))? until end of turn$', text, re.I)
    if match:
        extra = _keyword_list(match.group(3)) if match.group(3) else []
        if extra is not None:
            return Effect('pump', on='team', power=int(match.group(1)), toughness=int(match.group(2)), keywords=tuple(extra))
        return None
    match = re.match(r'^each creature gets -(\d+)/-(\d+) until end of turn$', text, re.I)
    if match and match.group(1) == match.group(2) and int(match.group(1)):
        return Effect('damage', amount=int(match.group(1)), to='each_creature', how='shrink')
    match = re.match(r'^target (creature(?: an opponent controls| you don\'t control)?) gets -(\d+)/-(\d+) until end of turn$', text, re.I)
    if match and int(match.group(3)):
        target = parse_target(match.group(1))
        if target is not None:
            return Effect('damage', amount=int(match.group(3)), to='creature', target=target, how='shrink')
    match = _DAMAGE_RE.match(text)
    if match:
        amount = number(match.group(1))
        where = match.group(2).strip().lower()
        if amount is None:
            return None
        if where in _DAMAGE_TO:
            return Effect('damage', amount=amount, to=_DAMAGE_TO[where][0])
        if where.startswith('target '):
            target = parse_target(where[7:])
            if target is not None and (not target.types or 'creature' in target.types or 'planeswalker' in target.types):
                return Effect('damage', amount=amount, to='creature', target=target)
        return None
    match = re.match(r'^(?:you )?draw ' + _NUM + r' cards?(?:, then discard ' + _NUM + r' cards?)?$', text, re.I)
    if match:
        amount = number(match.group(1))
        if amount is None:
            return None
        effect = Effect('draw', amount=amount)
        if match.group(2):
            effect.riders.append(Effect('discard', amount=number(match.group(2)) or 1))
        return effect
    match = re.match(r'^(?:you )?draw ' + _NUM + r' cards? and (?:you )?lose ' + _NUM + r' life$', text, re.I)
    if match and number(match.group(1)) and number(match.group(2)):
        effect = Effect('draw', amount=number(match.group(1)))
        effect.riders.append(Effect('lose', amount=number(match.group(2))))
        return effect
    match = re.match(r'^target player draws ' + _NUM + r' cards? and loses ' + _NUM + r' life$', text, re.I)
    if match and number(match.group(1)) and number(match.group(2)):
        effect = Effect('draw', amount=number(match.group(1)))
        effect.riders.append(Effect('lose', amount=number(match.group(2))))
        return effect
    match = re.match(r'^you gain ' + _NUM + r' life$', text, re.I)
    if match and number(match.group(1)):
        return Effect('gain', amount=number(match.group(1)))
    match = re.match(r'^you lose ' + _NUM + r' life$', text, re.I)
    if match and number(match.group(1)):
        return Effect('lose', amount=number(match.group(1)))
    match = re.match(r'^each opponent loses ' + _NUM + r' life(?: and you gain ' + _NUM + r' life)?$', text, re.I)
    if match and number(match.group(1)):
        return Effect('drain', amount=number(match.group(1)), gain=number(match.group(2)) or 0 if match.group(2) else 0)
    match = re.match(r'^target (?:opponent|player) loses ' + _NUM + r' life(?: and you gain ' + _NUM + r' life)?$', text, re.I)
    if match and number(match.group(1)):
        return Effect('damage', amount=number(match.group(1)), to='player', how='lose',
                      gain=number(match.group(2)) or 0 if match.group(2) else 0)
    token = parse_token(text)
    if token is not None:
        return Effect('tokens', amount=token['count'], token=token)
    if _FETCH_SPLIT_RE.match(text):
        return Effect('fetch', amount=2, to='split', tapped=True, land_types=())
    match = _FETCH_RE.match(text)
    if match:
        amount = 1 if match.group(1) else number(match.group(2))
        if amount is None:
            return None
        kind = match.group(3)
        land_types = tuple(word for word in BASIC_LAND_NAMES if re.search(r'\b%s\b' % word, kind))
        basic_only = 'basic' in kind.lower()
        to = 'battlefield' if match.group(4).lower().startswith('onto') else 'hand'
        return Effect('fetch', amount=amount, to=to, tapped=bool(match.group(5)), land_types=land_types,
                      how='basic' if basic_only else 'typed')
    match = re.match(r'^return (?:target|up to ' + _NUM + r' target) creature cards? from your graveyard to (your hand|the battlefield)$', text, re.I)
    if match:
        amount = number(match.group(1)) if match.group(1) else 1
        if amount is None:
            return None
        return Effect('recur', amount=amount, to='hand' if 'hand' in match.group(2).lower() else 'battlefield')
    match = re.match(r'^put ' + _NUM + r' \+1/\+1 counters? on (target creature(?: you control)?|each creature you control|~|it)$', text, re.I)
    if match and number(match.group(1)):
        where = match.group(2).lower()
        on = 'each' if where.startswith('each') else ('self' if where in ('~', 'it') else 'target')
        return Effect('counters', amount=number(match.group(1)), on=on)
    if low.startswith('counter target'):
        return None
    return None


def _attach_rider(effect, sentence):
    """Frase que acompanha a remocao anterior. Devolve True se foi entendida."""
    if _RIDER_IGNORE.match(sentence):
        return True
    match = _RIDER_TOKEN.match(sentence)
    if match:
        token = parse_token(re.sub(r'^creates ', 'create ', match.group(1), flags=re.I))
        if token is None:
            return False
        effect.riders.append(Effect('tokens', amount=token['count'], token=token, on='controller'))
        return True
    match = _RIDER_LIFE_POWER.match(sentence)
    if match:
        effect.riders.append(Effect('gain', on='controller', how=match.group(1).lower()))
        return True
    match = _RIDER_LIFE.match(sentence)
    if match and number(match.group(1)):
        effect.riders.append(Effect('gain', on='controller', amount=number(match.group(1))))
        return True
    if _RIDER_LAND.match(sentence):
        effect.riders.append(Effect('fetch', on='controller', amount=1, to='battlefield', tapped=True, how='basic'))
        return True
    return False


def parse_sentences(sentences):
    """Lista de frases -> (efeitos, frases nao lidas)."""
    effects, unread = [], []
    for sentence in sentences:
        if _IGNORABLE.match(sentence):
            continue
        effect = parse_effect(sentence)
        if effect is not None:
            effects.append(effect)
            continue
        if effects and effects[-1].kind == 'remove' and _attach_rider(effects[-1], sentence):
            continue
        if effects and effects[-1].kind == 'wipe':
            match = _RIDER_WIPE_GAIN.match(sentence)
            if match and number(match.group(1)):
                effects[-1].gain = number(match.group(1))
                continue
            if _RIDER_IGNORE.match(sentence):
                continue
        unread.append(sentence)
    return effects, unread


# ---------------------------------------------------------------- a carta inteira
@dataclass(frozen=True)
class ExtraMana:
    """Habilidade de mana que o motor do Auto-Pay deixa de fora e o bot ativa por conta propria.

    cost     '' (so virar), '{1}' ou '{W/B}' (hibrido de um terreno de filtro)
    kind     'fixed'      gera uma das combinacoes de `outputs`
             'any'        uma mana de qualquer cor
             'identity'   uma mana de uma cor da identidade do comandante
             'chosen'     uma mana da cor escolhida quando entrou (o bot anota a cor que escolheu)
             'opponents'  uma mana de cor que um terreno de oponente geraria (Exotic Orchard)
             'mine'       uma mana de cor que um terreno meu geraria (Reflecting Pool)
    """
    cost: str = ''
    kind: str = 'fixed'
    outputs: tuple = ()


_X_OPPONENTS = re.compile(r'^\{T\}: Add one mana of any (?:color|type) that a land an opponent controls could produce$')
_X_MINE = re.compile(r'^\{T\}: Add one mana of any (?:color|type) that a land you control could produce$')
_X_PAY_FIXED = re.compile(r'^\{1\}, \{T\}: Add ((?:\{[WUBRGC]\}){2})$')
_X_FILTER = re.compile(r'^\{([WUBRG])/([WUBRG])\}, \{T\}: Add \{([WUBRG])\}\{([WUBRG])\}, \{([WUBRG])\}\{([WUBRG])\}, '
                       r'or \{([WUBRG])\}\{([WUBRG])\}$')
_X_PAY_ANY = re.compile(r'^\{1\}, \{T\}: Add one mana of any color$')
_X_PAY_IDENTITY = re.compile(
    r"^\{1\}, \{T\}: Add one mana of any color in your commander's color identity"
    r"(?:\. If you spend this mana to cast your commander, it enters with a number of additional \+1/\+1 counters on it "
    r"equal to the number of times it's been cast from the command zone this game)?$")
_X_CHOSEN = re.compile(r'^\{T\}: Add (?:\{[WUBRGC]\} or )?one mana of the chosen color$')
_CHOOSE_COLOR = re.compile(
    r'^(~ enters(?: the battlefield)? tapped\. )?As (?:~|it|this land|this artifact) enters(?: the battlefield)?, '
    r'choose a color(?: other than (white|blue|black|red|green))?$', re.I)


def read_extra_mana(bare):
    """ExtraMana da linha (sem o ponto final), ou None."""
    if _X_OPPONENTS.match(bare):
        return ExtraMana('', 'opponents')
    if _X_MINE.match(bare):
        return ExtraMana('', 'mine')
    match = _X_PAY_FIXED.match(bare)
    if match:
        return ExtraMana('{1}', 'fixed', (tuple(re.findall(r'\{([WUBRGC])\}', match.group(1))),))
    match = _X_FILTER.match(bare)
    if match:
        symbols = match.groups()
        pairs = tuple((symbols[i], symbols[i + 1]) for i in (2, 4, 6))
        if all(set(pair) <= set(symbols[:2]) for pair in pairs):
            return ExtraMana('{%s/%s}' % symbols[:2], 'fixed', pairs)
        return None
    if _X_PAY_ANY.match(bare):
        return ExtraMana('{1}', 'any')
    if _X_PAY_IDENTITY.match(bare):
        return ExtraMana('{1}', 'identity')
    if _X_CHOSEN.match(bare):
        return ExtraMana('', 'chosen')
    return None


@dataclass(frozen=True)
class BotAbility:
    """Habilidade ativada (ou de lealdade) que o bot sabe pagar e aplicar sozinho."""
    index: int
    kind: str              # 'activated' | 'loyalty'
    cost_text: str
    effects: tuple
    text: str = ''         # o efeito como esta na carta
    mana: str = ''         # parte de mana do custo
    tap: bool = False
    life: int = 0
    sac: bool = False      # sacrifica a propria permanente
    loyalty: int = 0       # variacao da lealdade (com sinal)


_PAYABLE_PARTS = frozenset([A.MANA, A.TAP, A.LIFE, A.SAC_SELF, A.LOYALTY])


def usable_ability(ability):
    """BotAbility de uma engine.assist.abilities.Ability, ou None se o bot nao sabe pagar ou aplicar."""
    if ability.simple_mana or ability.kind not in (A.ACTIVATED, A.LOYALTY_ABILITY):
        return None
    if ability.has_x or ability.gate or ability.conditional:
        return None
    if any(part.kind not in _PAYABLE_PARTS for part in ability.parts):
        return None
    sentences = [sentence for sentence in _sentences(ability.effect_text)
                 if not any(pattern.fullmatch(sentence) for pattern, _ in AE.TIMING)]
    effects, unread = parse_sentences(sentences)
    if not effects or unread:
        return None
    made = {'mana': '', 'tap': False, 'life': 0, 'sac': False, 'loyalty': 0}
    for part in ability.parts:
        if part.kind == A.MANA:
            made['mana'] = part.text
        elif part.kind == A.TAP:
            made['tap'] = True
        elif part.kind == A.LIFE:
            made['life'] = part.amount
        elif part.kind == A.SAC_SELF:
            made['sac'] = True
        elif part.kind == A.LOYALTY:
            made['loyalty'] = part.amount
    return BotAbility(index=ability.index, kind='loyalty' if ability.kind == A.LOYALTY_ABILITY else 'activated',
                      cost_text=ability.cost_text, effects=tuple(effects), text=ability.effect_text.strip(), **made)


def bot_abilities(name, type_line, oracle_text):
    try:
        found = A.read_abilities(name or '', type_line or '', oracle_text or '')
    except Exception:
        return ()
    return tuple(made for made in (usable_ability(ability) for ability in found) if made is not None)


def _swap_x(effect, x):
    changes = {}
    if effect.amount == X_MARK:
        changes['amount'] = x
    if effect.gain == X_MARK:
        changes['gain'] = x
    if effect.token:
        changes['token'] = {key: (x if value == X_MARK else str(x) if value == str(X_MARK) else value)
                            for key, value in effect.token.items()}
    return replace(effect, riders=[_swap_x(rider, x) for rider in effect.riders], **changes)


def _marked(effect):
    token = effect.token or {}
    return (effect.amount == X_MARK or effect.gain == X_MARK or any(value in (X_MARK, str(X_MARK)) for value in token.values())
            or any(_marked(rider) for rider in effect.riders))


def with_x(info, x):
    """Copia da carta com o X escolhido no lugar da marca (efeitos, marcadores ao entrar e custo)."""
    return replace(
        info, effects=[_swap_x(effect, x) for effect in info.effects], etb=[_swap_x(effect, x) for effect in info.etb],
        modes=[[_swap_x(effect, x) for effect in mode] for mode in info.modes],
        etb_counters=x if info.etb_counters == X_MARK else info.etb_counters,
        cmc=info.cmc + x * info.x_count, x_value=x)


@dataclass
class CardInfo:
    name: str = ''
    type_line: str = ''
    types: frozenset = frozenset()       # 'creature', 'land', 'artifact', 'enchantment', 'instant', 'sorcery', 'planeswalker'
    subtypes: tuple = ()
    mana_cost: str = ''
    cmc: int = 0
    has_x: bool = False
    power: int = 0
    toughness: int = 0
    variable_pt: bool = False            # poder ou resistencia com * (ou X): o valor vem do texto
    star: tuple = ()                     # o que o bot sabe contar: ((stat, kind, arg, plus), ...), ver read_star
    star_unknown: tuple = ()             # 'power' / 'toughness' que o texto define e o bot NAO sabe calcular
    star_fixed: tuple = (0, 0)           # parte fixa impressa (o 1 de "1+*")
    keywords: frozenset = frozenset()
    colors: str = ''
    roles: frozenset = frozenset()       # para avaliar: 'land', 'ramp', 'draw', 'removal', 'wipe', 'counter', 'burn', 'tutor', 'tokens', ...
    effects: list = field(default_factory=list)        # magica: o que faz ao resolver
    modes: list = field(default_factory=list)          # magica modal: uma lista de efeitos por modo entendido
    etb: list = field(default_factory=list)            # permanente: efeitos ao entrar no campo
    etb_counters: int = 0                # entra com N marcadores +1/+1
    enters_tapped: bool = False
    is_mana_source: bool = False
    mana_amount: int = 0                 # quanta mana gera por virada (a maior opcao)
    equip_cost: str = ''                 # '{2}' se tem Equip de mana simples
    attach_power: int = 0                # bonus de equipamento / aura
    attach_toughness: int = 0
    attach_keywords: tuple = ()
    attach_lock: bool = False            # aura do tipo Pacifism: a criatura nao ataca nem bloqueia
    aura: bool = False
    anthem_power: int = 0                # "Creatures you control get +X/+Y"
    anthem_toughness: int = 0
    anthem_others: bool = False          # "Other creatures you control..."
    anthem_keywords: tuple = ()
    sac_fetch: Effect = None             # "{T}, Sacrifice ~: Search your library for a basic land..." (Evolving Wilds)
    sac_fetch_life: int = 0              # vida paga para isso (Verdant Catacombs)
    x_count: int = 0                     # quantos {X} no custo (0 = sem X)
    x_value: int = None                  # X ja escolhido (copia feita por with_x)
    loyalty: int = 0                     # lealdade impressa do planeswalker
    abilities: tuple = ()                # habilidades ativadas e de lealdade que o bot sabe usar (BotAbility)
    attach_each: tuple = ()              # (poder, resistencia, o que conta): "+1/+1 for each Forest you control"
    attach_return: str = ''              # aura: a criatura volta ao campo quando morre ('creature' | 'both')
    extra_mana: tuple = ()               # habilidades de mana que o Auto-Pay nao usa e o bot ativa sozinho (ExtraMana)
    chooses_color: bool = False          # "As ~ enters, choose a color"
    not_color: str = ''                  # "...other than green" -> 'G'
    land_colors: frozenset = frozenset() # cores que o terreno gera (para avaliar a mao inicial)
    land_any: bool = False               # terreno que gera qualquer cor (ou que busca o basico que faltar)
    unread: list = field(default_factory=list)         # linhas que o bot nao entendeu
    playable: bool = True                # o bot joga esta carta?
    why_not: str = ''                    # motivo, em portugues, quando nao joga

    @property
    def is_creature(self):
        return 'creature' in self.types

    @property
    def is_land(self):
        return 'land' in self.types

    @property
    def is_permanent(self):
        return not (self.types & {'instant', 'sorcery'})

    @property
    def instant_speed(self):
        """Da para jogar fora da propria vez (instantanea ou lampejo)."""
        return 'instant' in self.types or 'flash' in self.keywords

    @property
    def vanilla(self):
        """Criatura 'seca': sem texto alem de palavras-chave."""
        return self.is_creature and not self.unread and not self.etb


# ---------------------------------------------------------------- poder / resistencia com asterisco
def _is_number(value):
    return bool(re.fullmatch(r'-?\d+', str(value).strip()))


_STAR_BOTH = re.compile(r"^~'s power and toughness are each equal to (.+)$", re.I)
_STAR_SPLIT = re.compile(r"^~'s power is equal to (.+) and its toughness is equal to that number plus (\d+)$", re.I)
_STAR_ONE = re.compile(r"^~'s (power|toughness) is equal to (.+)$", re.I)
_COUNT_GRAVE = re.compile(r'^the number of (creature |land |artifact |enchantment |instant |sorcery )?cards in '
                          r'(your graveyard|all graveyards)$', re.I)
_COUNT_FIELD = re.compile(r'^the number of ([A-Za-z]+) (you control|on the battlefield)$')
_COUNT_DEVOTION = re.compile(r'^your devotion to (white|blue|black|red|green)(?: and (white|blue|black|red|green))?$', re.I)
_PLURAL_TYPES = {'lands': 'land', 'creatures': 'creature', 'artifacts': 'artifact', 'enchantments': 'enchantment',
                 'planeswalkers': 'planeswalker', 'permanents': 'permanent'}
_ODD_PLURALS = {'Elves': 'Elf', 'Wolves': 'Wolf', 'Dwarves': 'Dwarf', 'Mice': 'Mouse', 'Fungi': 'Fungus',
                'Merfolk': 'Merfolk', 'Sheep': 'Sheep'}
_COLOR_LETTER = {'white': 'W', 'blue': 'U', 'black': 'B', 'red': 'R', 'green': 'G'}


def count_spec(text):
    """Uma contagem que o bot faz com certeza -> (kind, arg, plus), ou None.

    kind: 'hand' (cartas na mao de quem controla), 'control' / 'field' (permanentes de um tipo que ele
    controla / no campo todo), 'grave' / 'graves' (cartas no cemiterio dele / em todos), 'devotion'."""
    text = text.strip().rstrip('.')
    plus = 0
    match = re.match(r'^(\d+) plus (.+)$', text, re.I)
    if match:
        plus, text = int(match.group(1)), match.group(2)
    else:
        match = re.match(r'^(.+) plus (\d+)$', text, re.I)
        if match:
            text, plus = match.group(1), int(match.group(2))
    if text.lower() == 'the number of cards in your hand':
        return ('hand', '', plus)
    match = _COUNT_GRAVE.match(text)
    if match:
        return ('grave' if match.group(2).lower().startswith('your') else 'graves', (match.group(1) or '').strip().lower(), plus)
    match = _COUNT_FIELD.match(text)
    if match:
        word = match.group(1)
        if word.lower() in _PLURAL_TYPES:
            what = _PLURAL_TYPES[word.lower()]
        elif word[:1].isupper():
            what = _ODD_PLURALS.get(word) or (word[:-1] if word.endswith('s') else word)
        else:
            return None
        return ('control' if match.group(2) == 'you control' else 'field', what, plus)
    match = _COUNT_DEVOTION.match(text)
    if match:
        return ('devotion', ''.join(_COLOR_LETTER[name.lower()] for name in match.groups() if name), plus)
    return None


def read_star(info, lines, power, toughness):
    """Poder/resistencia que o texto define ("igual ao numero de..."). O que o bot conta com certeza vai
    para info.star; o que ele nao sabe vai para info.star_unknown (NUNCA e tratado como zero)."""
    stars = {'power': not _is_number(power), 'toughness': not _is_number(toughness)}
    fixed = {}
    for stat, raw in (('power', power), ('toughness', toughness)):
        fixed[stat] = sum(int(part) for part in re.findall(r'\d+', raw)) if stars[stat] else 0
    found, used = {}, []
    for line in lines:
        bare = line.strip().rstrip('.')
        match = _STAR_SPLIT.match(bare)
        if match:
            spec = count_spec(match.group(1))
            if spec:
                found.setdefault('power', spec)
                found.setdefault('toughness', (spec[0], spec[1], spec[2] + int(match.group(2))))
                used.append(line)
            continue
        match = _STAR_BOTH.match(bare)
        if match:
            spec = count_spec(match.group(1))
            if spec:
                found.setdefault('power', spec)
                found.setdefault('toughness', spec)
                used.append(line)
            continue
        match = _STAR_ONE.match(bare)
        if match:
            spec = count_spec(match.group(2))
            if spec:
                found.setdefault(match.group(1).lower(), spec)
                used.append(line)
    info.star = tuple((stat,) + found[stat] for stat in ('power', 'toughness') if stars[stat] and stat in found)
    info.star_unknown = tuple(stat for stat in ('power', 'toughness') if stars[stat] and stat not in found)
    info.star_fixed = (fixed['power'], fixed['toughness'])
    if used:
        info.unread = [line for line in info.unread if line not in used]


def clean_text(oracle_text, name):
    """Texto sem lembretes entre parenteses e com o nome da carta trocado por ~, linha a linha."""
    lines = []
    short = (name or '').split(' // ')[0]
    labels = [label for label in (short, short.split(',')[0]) if label and len(label) > 2]
    for raw in (oracle_text or '').split('\n'):
        line = re.sub(r'\s*\([^()]*\)', '', raw).strip()
        if not line:
            continue
        for label in labels:
            line = line.replace(label, '~')
        line = re.sub(r'\b[Tt]his (?:creature|artifact|enchantment|land|permanent|Equipment|Aura|Vehicle|token|planeswalker)\b', '~', line)
        lines.append(line)
    return lines


def _sentences(line):
    return [part.strip() for part in re.split(r'\.(?:\s+|$)', line) if part.strip()]


def _keyword_line(line):
    """Linha so de palavras-chave -> lista (em minusculas), ou None."""
    parts = [part.strip() for part in re.split(r'[,;]', line) if part.strip()]
    found = []
    for part in parts:
        match = _KEYWORD_PART.match(part)
        if not match:
            return None
        found.append((match.group(1) or match.group(2) or match.group(3)).lower())
    return found or None


_ETB_RE = re.compile(r'^When ~ enters(?: the battlefield)?, (you may )?(.+)$')
_ENTERS_COUNTERS = re.compile(r'^~ enters(?: the battlefield)? with ' + _NUM + r' \+1/\+1 counters? on it$', re.I)
_ENTERS_TAPPED = re.compile(r'^~ enters(?: the battlefield)? tapped(?: unless .+)?$', re.I)
_SHOCK = re.compile(r"^As ~ enters(?: the battlefield)?, you may pay \d+ life\. If you don't, it enters(?: the battlefield)? tapped\.?$", re.I)
_EQUIP = re.compile(r'^Equip (\{[^}]+\}(?:\{[^}]+\})*)$')
_ATTACH_GETS = re.compile(r'^(?:Equipped|Enchanted) creature gets ([+-]\d+)/([+-]\d+)(?: and (?:has|gains) (.+))?$')
_ATTACH_HAS = re.compile(r'^(?:Equipped|Enchanted) creature (?:has|gains) (.+)$')
_ATTACH_LOCK = re.compile(r"^Enchanted creature can't attack or block(?:, and its activated abilities can't be activated)?$")
_ATTACH_EACH = re.compile(
    r'^(?:Equipped|Enchanted) creature gets \+(\d+)/\+(\d+) for each '
    r'(Plains|Island|Swamp|Mountain|Forest|creature|land|artifact|enchantment) you control$')
_ATTACH_RETURN = re.compile(
    r"^When enchanted creature dies, return that card to the battlefield under (?:your|its owner's) control"
    r'(\. Return (?:~|this card) to the battlefield attached to that creature at the beginning of the next end step)?$')
_ANTHEM = re.compile(r'^(Other creatures|Creatures) you control get ([+-]\d+)/([+-]\d+)(?: and have (.+))?$')
_ANTHEM_HAVE = re.compile(r'^(Other creatures|Creatures) you control have (.+)$')

_SAC_FETCH = re.compile(
    r'^\{T\}, (?:Pay (\d+) life, )?Sacrifice (?:~|this land|this artifact): (Search your library for .+?)'
    r'(?:\. Then if you control four or more lands, untap that land)?$')

_ROLE_HINTS = (
    ('counter', re.compile(r'\bcounter target\b[^.]*\bspell', re.I)),
    ('wipe', re.compile(r'\b(?:destroy|exile) all (?:creatures|nonland permanents|artifacts|enchantments)|deals \d+ damage to each creature', re.I)),
    ('removal', re.compile(r'\b(?:destroy|exile) target|deals? (?:\d+|x) damage to (?:any target|target creature)|target (?:creature|player) [^.]*sacrifices', re.I)),
    ('draw', re.compile(r'\bdraws? (?:a|an|one|two|three|four|five|six|seven|x|\d+) cards?', re.I)),
    ('tutor', re.compile(r'\bsearch your library for (?!(?:a|an|up to \w+) (?:basic )?(?:land|plains|island|swamp|mountain|forest))', re.I)),
    ('ramp', re.compile(r'\bsearch your library for [^.]*\b(?:land|plains|island|swamp|mountain|forest)\b[^.]*onto the battlefield', re.I)),
    ('tokens', re.compile(r'\bcreates? [^.]*\btokens?\b', re.I)),
    ('recursion', re.compile(r'\breturn [^.]*\bfrom (?:your|a) graveyard', re.I)),
    ('protection', re.compile(r'\bgains? (?:hexproof|indestructible|protection)', re.I)),
    ('pump', re.compile(r'\bgets? \+\d+/\+\d+', re.I)),
    ('lifegain', re.compile(r'\byou gain \d+ life', re.I)),
)

_cache = {}


def read(name, type_line, oracle_text, mana_cost='', cmc=0, power=None, toughness=None, colors='', layout='normal',
         loyalty=''):
    """Le a face da frente de uma carta. Resultado guardado: o texto de uma carta nao muda."""
    key = (name, type_line, oracle_text, mana_cost, power, toughness, loyalty)
    cached = _cache.get(key)
    if cached is not None:
        return cached
    if len(_cache) > 20000:
        _cache.clear()
    info = _read(name or '', type_line or '', oracle_text or '', mana_cost or '', cmc, power, toughness, colors or '', layout)
    if 'planeswalker' in info.types and str(loyalty or '').isdigit():
        info.loyalty = int(loyalty)
    _cache[key] = info
    return info


def _read(name, type_line, oracle_text, mana_cost, cmc, power, toughness, colors, layout):
    raw_text = oracle_text
    front_cost = mana_cost.split(' // ')[0]
    if '{X}' in front_cost:
        # O X do custo vira uma marca numerica: as frases com X sao lidas pelos padroes de sempre
        oracle_text = re.sub(r'\bX\b', str(X_MARK), oracle_text)
        # e o valor de mana conta o X como zero (with_x soma o X escolhido)
        cmc = sum(int(symbol) if symbol.isdigit() else 0 if symbol == 'X' else 1
                  for symbol in re.findall(r'\{([^}]+)\}', front_cost))
    front_type = type_line.split(' // ')[0]
    head, _, tail = front_type.partition('—')
    types = frozenset(word.lower() for word in head.split() if word.lower() in (
        'creature', 'land', 'artifact', 'enchantment', 'instant', 'sorcery', 'planeswalker', 'battle', 'legendary', 'basic'))
    subtypes = tuple(tail.split())
    info = CardInfo(name=name.split(' // ')[0], type_line=front_type, types=types, subtypes=subtypes,
                    mana_cost=mana_cost, cmc=int(float(cmc or 0)), has_x='{X}' in front_cost,
                    x_count=front_cost.count('{X}'), colors=colors)
    if power is not None and toughness is not None and str(power) != '' and 'creature' in types:
        info.variable_pt = not (_is_number(power) and _is_number(toughness))
        info.power = to_int(power, 0)
        info.toughness = to_int(toughness, 0)
    oracle_lines = clean_text(oracle_text, name)

    keywords, roles = set(), set()
    is_spell = bool(types & {'instant', 'sorcery'})

    if is_spell:
        _read_spell(info, oracle_lines, roles)
    else:
        _read_permanent(info, oracle_lines, keywords, roles)
        info.abilities = bot_abilities(name.split(' // ')[0], front_type, raw_text)
        if info.sac_fetch is not None:
            # Evolving Wilds: ja e tratado como terreno que busca (turn.crack_land)
            info.abilities = tuple(ability for ability in info.abilities
                                   if not (ability.sac and ability.effects[0].kind == 'fetch'))
        if info.abilities:
            # Linha de habilidade que o bot usa sozinho nao e "texto nao lido"
            texts = [ability.text.rstrip('.') for ability in info.abilities]
            info.unread = [line for line in info.unread if not any(line.rstrip('.').endswith(text) for text in texts)]

    info.keywords = frozenset(keywords)
    if info.variable_pt:
        read_star(info, oracle_lines, str(power), str(toughness))
    # ---- papeis: dos efeitos lidos e, para o que nao foi lido, de pistas soltas do texto
    full = ' '.join(oracle_lines)
    if 'land' in types:
        roles.add('land')
    if info.is_mana_source and 'land' not in types:
        roles.add('ramp')
    for effect in list(info.effects) + list(info.etb) + [e for mode in info.modes for e in mode]:
        roles.add({'remove': 'removal', 'wipe': 'wipe', 'damage': 'burn', 'draw': 'draw', 'gain': 'lifegain',
                   'drain': 'burn', 'tokens': 'tokens', 'fetch': 'ramp', 'recur': 'recursion',
                   'counters': 'pump', 'pump': 'pump', 'lose': 'other', 'discard': 'other'}.get(effect.kind, 'other'))
        if effect.kind == 'damage' and effect.to in ('each_creature', 'each_opp_creature', 'each_creature_player'):
            roles.add('wipe')
    for role, pattern in _ROLE_HINTS:
        if pattern.search(full):
            roles.add(role)
    if info.equip_cost or 'Equipment' in subtypes:
        roles.add('equipment')
    if info.aura:
        roles.add('aura')
    if 'creature' in types:
        roles.add('creature')
    if 'planeswalker' in types:
        roles.add('planeswalker')
    info.roles = frozenset(roles)

    # ---- o bot joga?
    x_used = info.etb_counters == X_MARK or any(
        _marked(effect) for effect in list(info.effects) + list(info.etb) + [e for mode in info.modes for e in mode])
    if info.has_x and (not x_used or any(str(X_MARK) in line for line in info.unread)):
        # Sem saber o que o X faz, nao ha como escolher o X
        info.playable, info.why_not = False, 'custo com X que o bot não sabe usar'
    elif 'planeswalker' in types and not any(ability.kind == 'loyalty' for ability in info.abilities):
        info.playable, info.why_not = False, 'planeswalker sem habilidade que o bot entenda'
    elif 'battle' in types:
        info.playable, info.why_not = False, 'batalha (o bot não usa)'
    elif layout in ('split', 'adventure', 'flip') and is_spell:
        info.playable, info.why_not = False, 'carta de duas metades'
    elif is_spell and (info.unread or not (info.effects or info.modes)):
        info.playable = False
        info.why_not = 'anulação (o bot não anula)' if 'counter' in roles else 'efeito que o bot não sabe aplicar'
    elif info.aura and not (info.attach_power or info.attach_toughness or info.attach_keywords or info.attach_lock
                            or info.attach_each or info.attach_return):
        info.playable, info.why_not = False, 'aura que o bot não sabe usar'
    elif 'land' not in types and not mana_cost and not is_spell:
        info.playable, info.why_not = False, 'sem custo de mana'
    return info


def _read_spell(info, lines, roles):
    joined = list(lines)
    if joined and re.match(r'^Choose one(?: or both| or more)? —$', joined[0]):
        for line in joined[1:]:
            if not line.startswith('•'):
                info.unread.append(line)
                continue
            effects, unread = parse_sentences(_sentences(line.lstrip('• ').strip()))
            if effects and not unread:
                info.modes.append(effects)
        if info.modes:
            info.unread = [line for line in info.unread if line]
        else:
            info.unread = joined
        return
    sentences = []
    for line in joined:
        if _OPTIONAL_LINE.match(line):
            continue
        sentences.extend(_sentences(line))
    effects, unread = parse_sentences(sentences)
    info.effects = effects
    info.unread = unread


def _read_permanent(info, lines, keywords, roles):
    mana_options = 0
    land_colors = set()
    for line in lines:
        found = _keyword_line(line)
        if found is not None:
            keywords.update(word for word in found if word not in _HARMLESS_KEYWORDS)
            continue
        bare = line.rstrip('.')
        options, pattern = read_ability(line, {})
        if options is not None:
            info.is_mana_source = True
            mana_options = max([mana_options, 1] + [len(option.mana) for option in options])
            for option in options:
                land_colors.update(color for color in option.mana if color in 'WUBRG')
            if 'identidade' in (pattern or ''):
                info.land_any = True
            if _X_CHOSEN.match(bare):
                info.extra_mana += (ExtraMana('', 'chosen'),)
                info.land_any = True
            continue
        extra = read_extra_mana(bare)
        if extra is not None:
            info.extra_mana += (extra,)
            info.is_mana_source = True
            mana_options = max(mana_options, 1)
            if extra.kind == 'fixed':
                for output in extra.outputs:
                    land_colors.update(color for color in output if color in 'WUBRG')
            else:
                info.land_any = True
            continue
        match = _CHOOSE_COLOR.match(bare)
        if match:
            info.chooses_color = True
            info.enters_tapped = info.enters_tapped or bool(match.group(1))
            info.not_color = _COLOR_WORDS.get((match.group(2) or '').lower(), '')
            continue
        if _IGNORABLE.match(bare) or _OPTIONAL_LINE.match(line):
            continue
        if _SHOCK.match(line) or _ENTERS_TAPPED.match(bare):
            info.enters_tapped = True
            continue
        match = _ENTERS_COUNTERS.match(bare)
        if match and number(match.group(1)):
            info.etb_counters = number(match.group(1))
            continue
        if re.match(r"^~ can't block$", bare):
            keywords.add('cant_block')
            continue
        if re.match(r"^~ can't be blocked$", bare):
            keywords.add('unblockable')
            continue
        match = _EQUIP.match(bare)
        if match:
            info.equip_cost = match.group(1)
            continue
        if re.match(r'^Enchant creature(?: you control)?$', bare):
            info.aura = True
            continue
        match = _ATTACH_GETS.match(bare)
        if match:
            extra = _keyword_list(match.group(3)) if match.group(3) else []
            if extra is not None:
                info.attach_power += int(match.group(1))
                info.attach_toughness += int(match.group(2))
                info.attach_keywords += tuple(extra)
                continue
        match = _ATTACH_HAS.match(bare)
        if match:
            extra = _keyword_list(match.group(1))
            if extra is not None:
                info.attach_keywords += tuple(extra)
                continue
        if _ATTACH_LOCK.match(bare):
            info.attach_lock = True
            continue
        match = _ATTACH_EACH.match(bare)
        if match:
            info.attach_each = (int(match.group(1)), int(match.group(2)), match.group(3))
            continue
        match = _ATTACH_RETURN.match(bare)
        if match:
            info.attach_return = 'both' if match.group(1) else 'creature'
            continue
        match = _ANTHEM.match(bare)
        if match:
            extra = _keyword_list(match.group(4)) if match.group(4) else []
            if extra is not None:
                info.anthem_others = match.group(1).startswith('Other')
                info.anthem_power += int(match.group(2))
                info.anthem_toughness += int(match.group(3))
                info.anthem_keywords += tuple(extra)
                continue
        match = _ANTHEM_HAVE.match(bare)
        if match:
            extra = _keyword_list(match.group(2))
            if extra is not None:
                info.anthem_others = match.group(1).startswith('Other')
                info.anthem_keywords += tuple(extra)
                continue
        match = _SAC_FETCH.match(bare)
        if match:
            effect = parse_effect(match.group(2))
            if effect is not None and effect.kind == 'fetch':
                info.sac_fetch = effect
                info.sac_fetch_life = int(match.group(1) or 0)
                info.land_any = True
                continue
        match = _ETB_RE.match(line)
        if match:
            effects, unread = parse_sentences(_sentences(match.group(2)))
            if effects and not unread:
                for effect in effects:
                    effect.optional = bool(match.group(1))
                info.etb.extend(effects)
                continue
        info.unread.append(line)
    info.mana_amount = mana_options
    if 'land' in info.types:
        for word, color in _BASIC_COLORS.items():
            if word in info.subtypes:
                land_colors.add(color)
        if not info.is_mana_source:
            # Terreno basico (a mana vem do tipo, sem texto) ou terreno que o Auto-Pay le pelo tipo
            if any(word in info.subtypes for word in BASIC_LAND_NAMES[:5]):
                info.is_mana_source = True
                info.mana_amount = 1
        info.land_colors = frozenset(land_colors)


def read_card(card, back=False):
    """CardInfo de um cards.models.Card (a face da frente, ou a de tras com back=True)."""
    if back and card.back_face_name:
        return read(card.back_face_name, card.back_face_type_line or '', card.back_face_oracle_text or '',
                    card.back_face_mana_cost or '', 0, card.back_face_power, card.back_face_toughness,
                    card.colors or '', card.layout or 'normal')
    return read(card.name, card.type_line or '', card.oracle_text or '', card.mana_cost or '', card.cmc or 0,
                card.power, card.toughness, card.colors or '', card.layout or 'normal', card.loyalty or '')


def read_token(name, type_line, abilities, power, toughness, colors=''):
    """CardInfo de uma ficha da mesa (nome, tipo e texto digitados ou vindos da carta)."""
    return read(name or 'Ficha', type_line or '', abilities or '', '', 0, power, toughness, colors or '')
