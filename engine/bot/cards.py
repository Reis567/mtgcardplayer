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
from engine.assist.plan import read_cost_rules
from engine.assist.reader import nickname
from engine.assist.sources import read_ability

from . import prints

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
    'fear', 'intimidate', 'shadow', 'horsemanship', 'skulk', 'wither', 'infect', 'flanking',      # prints.py
)
KEYWORD_NAMES = {
    'flying': 'voar', 'reach': 'alcance', 'first strike': 'iniciativa', 'double strike': 'golpe duplo',
    'deathtouch': 'toque mortífero', 'trample': 'atropelar', 'lifelink': 'vínculo com a vida',
    'vigilance': 'vigilância', 'haste': 'ímpeto', 'menace': 'ameaçar', 'defender': 'defensor',
    'indestructible': 'indestrutível', 'hexproof': 'resistência a magia', 'shroud': 'manto',
    'flash': 'lampejo', 'ward': 'resguardo', 'protection': 'proteção', 'unblockable': 'imbloqueável',
    'cant_block': 'não bloqueia', **prints.NAMES,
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
    colors: tuple = ()           # 'blue spell' / 'green creature card' -> ('U',): precisa ter uma destas cores
    subtypes: tuple = ()         # 'Aura or Equipment card' -> ('Aura', 'Equipment'): precisa ter um destes subtipos
    needs: tuple = ()            # 'artifact creature' -> ('artifact', 'creature'): precisa ter TODOS estes tipos
    # ---- pecas de phrases.group (view.filter_match confere todas)
    others: bool = False         # "another" / "other": menos a propria carta (Applier troca por not_id)
    not_id: str = ''             # a permanente que fica de fora
    alts: tuple = ()             # "creature or Vehicle": passa em UM destes Filters
    not_subtypes: tuple = ()     # "non-Human"
    keywords: tuple = ()         # "with flying": precisa ter todas
    not_keywords: tuple = ()     # "without flying"
    counter: str = ''            # "with a +1/+1 counter on it"; 'any' = qualquer marcador
    token: bool = None           # "creature token"
    commander: bool = None
    toughness_min: int = None
    mana: bool = False           # "with a mana ability"
    many_colors: bool = None     # True: "multicolored"; False: "monocolored"

    def describe(self, many=False):
        """O grupo em portugues, para o registro e para os avisos: 'criatura', '2 artefatos ou criaturas'."""
        if self.alts:
            return ' ou '.join(dict.fromkeys(alt.describe(many) for alt in self.alts))
        words = [TYPE_NAMES[word][many] for word in self.types if word in TYPE_NAMES] or list(self.subtypes)
        text = ' ou '.join(words) or ('fichas' if many else 'ficha') * bool(self.token) or ('permanentes' if many else 'permanente')
        for word in self.exclude:
            if word in TYPE_NAMES:
                text += ' que não seja %s' % TYPE_NAMES[word][0]
        if 'token' in self.exclude:
            text += ' que não seja ficha'
        return text


TYPE_NAMES = {'creature': ('criatura', 'criaturas'), 'artifact': ('artefato', 'artefatos'), 'enchantment': ('encantamento', 'encantamentos'),
              'planeswalker': ('planeswalker', 'planeswalkers'), 'land': ('terreno', 'terrenos'), 'battle': ('batalha', 'batalhas')}
_TYPE_WORDS = ('creature', 'artifact', 'enchantment', 'planeswalker', 'land', 'battle')
_TARGET_RE = re.compile(
    r'^(?P<pre>(?:(?:non[a-z]+|attacking or blocking|attacking|blocking|tapped|untapped|legendary|another'
    r'|white|blue|black|red|green|multicolored|monocolored) )*)'
    r'(?P<noun>[a-z]+(?:(?:, | or |, or | and/or )[a-z]+)*)'
    r'(?P<ctrl> an opponent controls| you don\'t control| you control| your opponents control)?'
    r'(?: with (?P<cond>.+?))?$', re.I)
_COND_RE = re.compile(
    r'^(?:(?P<fly>flying)|power (?P<pn>\d+) or (?P<pd>greater|less)|toughness (?P<tn>\d+) or (?P<td>less)'
    r'|mana value (?P<mn>\d+) or (?P<md>less|greater))$', re.I)


_TWO_NONS = re.compile(r'\b(non[a-z]+), (?=non[a-z]+ )')


def parse_target(text):
    """'nonland permanent an opponent controls' -> Filter, ou None se nao der para ler com certeza."""
    text = _TWO_NONS.sub(r'\1 ', text or '')            # "nonartifact, nonblack creature": os dois valem juntos
    found = _parse_target(text)
    if found is None:
        from . import phrases
        return phrases.group(text)
    return found


def _parse_target(text):
    match = _TARGET_RE.match((text or '').strip())
    if not match:
        return None
    types, exclude, not_colors, colors = [], [], [], []
    combat, tapped, legendary, others, many = False, None, None, False, None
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
            others = True
        elif low in ('multicolored', 'monocolored'):
            many = low == 'multicolored'
        elif low in _COLOR_WORDS:
            colors.append(_COLOR_WORDS[low])
        elif low.startswith('non'):
            rest = low[3:]
            if rest in _TYPE_WORDS or rest in ('token', 'basic'):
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
                  not_colors=tuple(not_colors), legendary=legendary, colors=tuple(colors), others=others, many_colors=many, **extra)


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
    Rodada 4 (cada tipo tem um papel em ROLES, para o cerebro avaliar):
      counter     anula magica: so leitura, quem usa e o cerebro    (target=Filter da magica, how: '' | 'unless', amount, to: '' | 'exile')
      tutor       busca carta na biblioteca                          (amount, target=Filter da carta, to: 'hand' | 'top' | 'battlefield' | 'graveyard', tapped)
      regrow      devolve carta do proprio cemiterio                 (amount, target=Filter da carta, to: 'hand' | 'battlefield', tapped)
      sacrifice   sacrifica permanente propria                       (amount, target=Filter)
      choice      um entre os efeitos de `riders` (custo "A ou B")
      edict       jogadores sacrificam                               (amount, target=Filter, who: 'each_opp' | 'each_player' | 'target')
      fight       minha criatura luta / da dano igual ao poder       (how: 'fight' | 'bite')
      scry        olha as N do topo e manda as ruins embora          (amount, how: 'scry' | 'surveil')
      topdeck     poe N cartas da mao no topo da biblioteca          (amount)
      mill        tritura N                                          (amount, who: 'you' | 'target' | 'each_opp' | 'each_player')
      extra_land  mais um terreno neste turno / terreno da mao em campo (how: 'drop' | 'put')
      draws       compra pela contagem de `count`                    (count)
      protect     indestrutivel / resistencia a magia ate o fim do turno (keywords, on: 'team' | 'target', how: '' | 'permanents')
      exile_self  a propria carta vai para o exilio depois de resolver
      shuffle_self a propria carta volta para a biblioteca
      untap / tap desvira ou vira permanentes                        (amount, target=Filter, on: 'target' | 'self' | 'all', how: 'other')
      boost       +P/+T e palavras-chave ate o fim do turno          (power, toughness, keywords, count, on: 'self' | 'target' | 'group', target, how: 'other')
      grow        marcadores +1/+1 num grupo ou em alvos com filtro  (amount, take, on: 'target' | 'group', target, how: 'other')
      adapt       N marcadores +1/+1 em si, se nao tiver nenhum      (amount)
      proliferate mais um marcador de cada tipo                      (amount = vezes)
      each_draw   cada jogador compra N                              (amount, who: 'each_player' | 'target' = voce e um oponente)
      exile_grave exila cemiterio                                    (who: 'target' | 'each_opp' | 'all' | 'card', target=Filter da carta)
      drains      cada oponente perde vida pela contagem             (count, how: 'same' = o bot ganha o que perderam)
      gains / loses  o bot ganha / perde vida pela contagem          (count, amount = por unidade)
      swarm       cria fichas pela contagem                          (count, token)
      dig         olha as N do topo e fica com algumas               (amount, take, target=Filter da carta, to: 'hand' | 'battlefield', how: 'bottom' | 'graveyard', tapped)
      top_land    revela a do topo: terreno para o campo, senao para a mao (tapped)
      cheat       poe em campo uma carta da mao                      (target=Filter da carta, tapped)
      trade       paga riders[0] e, se pagou, faz os outros riders
      strip       oponente descarta N                                (amount, who)
      modal       escolhe um dos `modes`
    Rodada 6 (montados por phrases.py, aplicados por deeds.py):
      counted     faz `riders` com a contagem `count` no lugar da marca (how 'x') ou vezes a contagem (how 'each')
      group       faz `riders` (efeitos que dividem a mesma condicao `need`)
      hurt        jogadores levam dano ou perdem vida                (amount, who, how: 'damage' | 'lose', gain)
      sweep       dano ou -N/-N em todas de um grupo                 (amount, target, how: 'damage' | 'shrink', who)
      mark        N marcadores do tipo `how`                         (amount, on: 'self' | 'host' | 'target' | 'group', target, take)
      double      dobra os marcadores +1/+1; bolster N; explore / connive
      nofight     nao pode bloquear neste turno                      (on, target)
      gift        outro jogador cria a ficha                         (token, who)
      amass / clone  exercito cresce / ficha copia de permanente     (amount, token | on, target)
      leave_self / pick_up   a propria carta volta para a mao / uma permanente minha volta
      steal       ganha o controle                                   (target, until)
      blink       exila e devolve permanente minha                   (target)
      raise       poe em campo criatura de qualquer cemiterio        (target, tapped)
      wheel       cada jogador descarta a mao e compra N             (amount, how)
      monarch / transform / named (energia, experiencia) / mana (reserva: keywords = simbolos, how 'any')
      later       guarda a frase `how` para a proxima etapa          (to: 'end' | 'upkeep')
      pluck       olha a mao de um oponente e descarta a melhor      (target=Filter da carta, amount)
      seek        revela do topo ate achar                           (target, to)
      divide      N de dano dividido entre alvos                     (amount, target)
      pay         paga mana (parte de "you may pay")                 (how = '{2}', cost=True)
    about='last': o efeito cai na carta que o efeito anterior mexeu ("It gains haste until end of turn").
    cost=True: custo adicional da magica (pago antes do resto; sem como pagar, a magica nao e jogavel).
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
    who: str = ''                # quem faz ou sofre: 'you' | 'target' | 'each_opp' | 'each_player'
    cost: bool = False           # custo adicional da magica
    count: tuple = None          # contagem que define a quantidade ao resolver: (kind, arg, plus), ver count_spec
    take: int = 0                # 'dig': quantas das cartas olhadas ficam; 'grow': em quantos alvos
    modes: list = field(default_factory=list)      # 'modal': uma lista de efeitos por modo que o bot leu
    need: tuple = None           # condicao para o efeito valer: (Filter ou 'graveyard', minimo), ver read_need
    about: str = ''              # 'last': cai no que o efeito anterior mexeu, nao na propria carta
    until: bool = False          # 'remove' (exile): so ate a propria permanente sair do campo (Banishing Light)

    @property
    def role(self):
        """O papel deste efeito, para o cerebro avaliar (um efeito = um papel)."""
        if self.kind in ('counted', 'group', 'tribal', 'perfoe') and self.riders:
            return self.riders[0].role
        if self.kind == 'either':
            return (self.modes[0] or self.modes[1])[0].role
        if self.kind == 'mark' and self.how == '-1/-1' and self.on != 'self':
            return 'removal'
        if self.kind == 'damage' and self.to in ('each_creature', 'each_opp_creature', 'each_creature_player'):
            return 'wipe'
        return ROLES.get(self.kind, 'other')


ROLES = {
    'remove': 'removal', 'wipe': 'wipe', 'damage': 'burn', 'draw': 'draw', 'draws': 'draw', 'gain': 'lifegain',
    'drain': 'burn', 'tokens': 'tokens', 'fetch': 'ramp', 'recur': 'recursion', 'counters': 'pump', 'pump': 'pump',
    'lose': 'other', 'discard': 'other',
    'counter': 'counter', 'tutor': 'tutor', 'regrow': 'recursion', 'sacrifice': 'cost', 'choice': 'cost',
    'edict': 'removal', 'fight': 'removal', 'scry': 'filter', 'topdeck': 'filter', 'mill': 'mill',
    'extra_land': 'ramp', 'protect': 'protection', 'exile_self': 'other', 'shuffle_self': 'other',
    'bounce_land': 'other', 'sac_self': 'cost',
    'untap': 'other', 'tap': 'other', 'boost': 'pump', 'grow': 'pump', 'adapt': 'pump', 'proliferate': 'pump',
    'each_draw': 'draw', 'exile_grave': 'other', 'drains': 'burn', 'gains': 'lifegain', 'loses': 'other',
    'swarm': 'tokens', 'dig': 'draw', 'top_land': 'draw', 'cheat': 'ramp', 'trade': 'other', 'strip': 'other',
    'modal': 'other', 'tap_own': 'cost',
    'counted': 'other', 'group': 'other', 'hurt': 'burn', 'sweep': 'wipe', 'mark': 'pump', 'double': 'pump', 'bolster': 'pump',
    'nofight': 'other', 'gift': 'other', 'amass': 'tokens', 'clone': 'tokens', 'leave_self': 'other', 'pick_up': 'other',
    'steal': 'removal', 'blink': 'other', 'raise': 'recursion', 'wheel': 'draw', 'monarch': 'draw', 'transform': 'other',
    'return_self': 'recursion', 'mana': 'ramp', 'named': 'other', 'explore': 'draw', 'connive': 'draw', 'later': 'other', 'pluck': 'other', 'seek': 'draw',
    'divide': 'burn', 'pay': 'cost', 'animate': 'other', 'attach': 'other',
    # families.py
    'left': 'other', 'gate': 'other', 'extra': 'other', 'either': 'other', 'tribal': 'other', 'perfoe': 'removal', 'spread': 'removal', 'fracture': 'removal',
    'seize': 'removal', 'robbery': 'recursion', 'refill': 'draw', 'dragons': 'tokens',
    'goad': 'other', 'cull': 'wipe', 'keep_one': 'wipe', 'deluge': 'wipe', 'ignition': 'wipe', 'max_edict': 'removal', 'syphon': 'other', 'hurts': 'burn',
    'poison': 'burn', 'rebase': 'pump', 'predation': 'removal', 'legion': 'tokens', 'victimize': 'recursion', 'raise_all': 'recursion',
    'living_death': 'wipe', 'summons': 'tokens', 'piles': 'draw', 'sift': 'draw', 'excavate': 'draw', 'deal': 'draw', 'discard_or': 'other',
    'charge': 'ramp', 'expose': 'draw', 'dress': 'tutor',      # motors.py
    'loot': 'draw', 'hoard': 'ramp', 'win': 'other', 'feast': 'removal', 'pillage': 'removal', 'hellkite': 'removal', 'muster': 'burn', 'horn': 'draw',      # plunder.py
    'ooze': 'other', 'truths': 'draw', 'cycle_hand': 'draw',
    'more_combat': 'other', 'refresh': 'other', 'exert': 'other', 'nth': 'other',      # repeats.py
    'summon': 'recursion', 'impulse': 'draw', 'freebie': 'other', 'cascade': 'other',
    # gadgets.py
    'slip': 'other', 'awaken': 'other', 'wish': 'recursion', 'tinker': 'pump', 'purge': 'other', 'cauldron': 'other', 'presence': 'removal', 'obliterate': 'wipe',
}
# Magicas que so servem em resposta a algo. Enquanto o cerebro nao souber usar um destes tipos, a carta e lida
# (info.effects, info.reactive) mas fica de fora (playable = False). bot-cerebro: acrescente o tipo aqui.
REACTIVE_KINDS = ('counter',)
REACTIVE_READY = frozenset()


_TOKEN_RE = re.compile(
    r'^[Cc]reates? ' + _NUM + r' (?:(tapped) )?(\d+)/(\d+) '
    r'((?:(?:white|blue|black|red|green|colorless)(?:, | and |, and )?)+) '
    r'((?:[A-Z][a-z\'-]+ )+?)(artifact |enchantment )?creature tokens?'
    r'(?: with ([a-z ,]+?))?$')
_TOKEN_QUOTE = re.compile(r'^(?P<head>[Cc]reates? .+? creature tokens?) with (?:(?P<kw>[a-z ,]+?),? and )?"(?P<said>[^"]+)"$')
_NAMED_TOKEN_RE = re.compile(r'^[Cc]reates? ' + _NUM + r' (?:(tapped) )?(Treasure|Food|Clue|Blood|Map|Powerstone|Lander|Mutagen|Gold) tokens?$')
_NAMED_TOKENS = {
    'Treasure': ('Artifact — Treasure', '{T}, Sacrifice this artifact: Add one mana of any color.'),
    'Food': ('Artifact — Food', '{2}, {T}, Sacrifice this artifact: You gain 3 life.'),
    'Clue': ('Artifact — Clue', '{2}, Sacrifice this artifact: Draw a card.'),
    'Blood': ('Artifact — Blood', '{1}, {T}, Discard a card, Sacrifice this artifact: Draw a card.'),
    'Map': ('Artifact — Map', '{1}, {T}, Sacrifice this artifact: Target creature you control explores.'),
    'Lander': ('Artifact — Lander', '{2}, {T}, Sacrifice this artifact: Search your library for a basic land card, put it onto the battlefield tapped, then shuffle.'),
    'Mutagen': ('Artifact — Mutagen', '{1}, {T}, Sacrifice this artifact: Put a +1/+1 counter on target creature. Activate only as a sorcery.'),
    'Gold': ('Artifact — Gold', 'Sacrifice this artifact: Add one mana of any color.'),
    'Powerstone': ('Artifact — Powerstone', '{T}: Add {C}. This mana can\'t be spent to cast a nonartifact spell.'),
}


def _keyword_list(text):
    """'flying and lifelink' / 'flying, vigilance, and trample' -> ['flying', 'lifelink'] ou None."""
    parts = [part.strip() for part in re.split(r', and |, | and ', (text or '').strip()) if part.strip()]
    if not parts or any(part.lower() not in COMBAT_KEYWORDS for part in parts):
        return None
    return [part.lower() for part in parts]


_TOKEN_WORDS = ('changeling', 'prowess', 'infect', 'islandwalk', 'swampwalk', 'forestwalk', 'mountainwalk', 'plainswalk', 'wither', 'decayed')


def _token_keywords(text):
    """As palavras-chave da ficha: as de combate e as que ficam escritas nela (triggers e a mesa leem o texto)."""
    parts = [part.strip() for part in re.split(r', and |, | and ', text) if part.strip()]
    extra = [part for part in parts if part in _TOKEN_WORDS]
    known = [part for part in parts if part not in _TOKEN_WORDS]
    found = _keyword_list(', '.join(known)) if known else []
    return None if found is None else extra + found


def parse_token(sentence):
    """Ficha descrita no texto -> {'count', 'name', 'type', 'power', 'toughness', 'colors', 'keywords', 'tapped'}."""
    quoted = _TOKEN_QUOTE.match(sentence)
    if quoted:
        # 'with flying and "When this token dies, ..."': o texto vai escrito na ficha, e os gatilhos leem de la
        token = parse_token(quoted.group('head') + (' with ' + quoted.group('kw') if quoted.group('kw') else ''))
        if token is None or token.get('row'):
            return None
        said = re.sub(r'~', 'this creature', quoted.group('said'))
        said = said[:1].upper() + said[1:]
        return {**token, 'abilities': '\n'.join(part for part in (token['abilities'], said) if part)}
    match = _TOKEN_RE.match(sentence)
    if match:
        count = number(match.group(1))
        keywords = [] if not match.group(8) else _token_keywords(match.group(8))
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


_FETCH_KIND = r'(basic land|(?:basic )?(?:Plains|Island|Swamp|Mountain|Forest)(?:(?:, or |, | or )(?:Plains|Island|Swamp|Mountain|Forest)){0,4})'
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


def _spares(group):
    """'others' quando o efeito de todos poupa a propria carta ("destroy all other creatures", "each other creature")."""
    return 'others' if re.match(r'^(?:each )?other\b', group, re.I) else ''


# Frases que acompanham uma remocao e nao mudam o que o bot faz
_RIDER_IGNORE = re.compile(
    r"^(?:it can't be regenerated|they can't be regenerated|a creature destroyed this way can't be regenerated"
    r"|if (?:that|the) (?:creature|permanent) would die this turn, exile it instead)$", re.I)
_RIDER_WIPE_GAIN = re.compile(r'^you gain ' + _NUM + r' life for each (?:creature|permanent) destroyed this way$', re.I)
_RIDER_TOKEN = re.compile(r"^(?:its|that creature's|that permanent's|that spell's) controller (creates? .+)$", re.I)
_RIDER_LIFE_POWER = re.compile(r'^its controller gains life equal to its (power|toughness)$', re.I)
_RIDER_LIFE = re.compile(r'^its controller gains ' + _NUM + r' life$', re.I)
_RIDER_LAND = re.compile(
    r'^(?:its|that land\'s) controller may search their library for a basic land card, put (?:that card|it) onto the battlefield( tapped)?, then shuffle$', re.I)
_RIDER_LOSE_MV = re.compile(r"^you lose life equal to (?:that card's|that permanent's|that creature's|its) mana value$", re.I)
_RIDER_COUNTER_EXILE = re.compile(
    r"^if that spell is countered this way, exile it instead of putting it into its owner's graveyard$", re.I)
# Frases de custo que o bot ignora: paga sempre o custo impresso inteiro (nunca menos)
_IGNORABLE = re.compile(r"^(?:this spell costs \{[^}]+\}(?:\{[^}]+\})* less to cast .+|(?:this spell|~) can't be countered"
                        r"|look at target (?:player|opponent)'s hand|if you search your library this way, shuffle)$", re.I)
# Custo alternativo ou jeito opcional de conjurar que o bot nunca usa (paga o custo impresso, nao promete presente,
# nao reforca, nao conjura do cemiterio): a frase e a condicao dela nao mudam o que acontece
_UNUSED_WAY = re.compile(
    r"^(?:(?:if [^.]+?, )?you may [^.]+ rather than pay (?:this spell's|~'s) mana cost(?: if [^.]+)?"
    r"|if you control a commander, you may cast this spell without paying its mana cost"
    r"|gift an? [a-z ]+|if the gift was promised, [^.]+"
    r"|if this spell was (?:kicked|bargained|cast from (?:a|your) graveyard), [^.]+"
    r"|if the (?:\{[^}]+\})+ cost was paid, [^.]+)$", re.I)
# Jeitos opcionais de usar a carta que o bot nao usa (joga sempre do jeito normal)
_OPTIONAL_LINE = re.compile(
    r'^(?:Cycling|[A-Z][a-z]+cycling|Basic landcycling|Flashback|Reinforce|Overload|Buyback|Retrace|Jump-start|Foretell|'
    r'Escape|Madness|Plot|Embalm|Eternalize|Unearth|Encore|Disturb|Bestow|Evoke|Dash|Blitz|Morph|Megamorph|Disguise|'
    r'Ninjutsu|Channel|Transmute|Forecast|Scavenge|Boast|Outlast|Level up|Crew|Reconfigure|Mutate|Prototype|'
    r'More Than Meets the Eye|Freerunning|Spectacle|Surge|Emerge|Awaken|Entwine|Kicker|Multikicker|Cleave|'
    r'Convoke|Delve|Improvise|Affinity|Undaunted|Miracle|Suspend|Escalate|Bargain|Split second|Replicate|Conspire|'
    r'Casualty|Harmonize|Assist)\b')


# ---------------------------------------------------------------- rodada 4: mais frases
_PLURALS = (('creatures', 'creature'), ('artifacts', 'artifact'), ('enchantments', 'enchantment'),
            ('planeswalkers', 'planeswalker'), ('lands', 'land'), ('permanents', 'permanent'), ('battles', 'battle'))
_CARD_TYPES = ('creature', 'artifact', 'enchantment', 'planeswalker', 'land', 'battle', 'instant', 'sorcery')
_PROTECT_WORDS = frozenset(['hexproof', 'indestructible'])


def _singular(text):
    for plural, single in _PLURALS:
        text = re.sub(r'\b%s\b' % plural, single, text, flags=re.I)
    return text


def _wipe_group(text):
    """'creatures with power 4 or greater' / 'nonland permanents your opponents control' -> Filter, ou None."""
    key = text.strip().lower()
    if key in _WIPE_GROUPS:
        return _WIPE_GROUPS[key]
    if re.search(r'\btarget\b|\bcards?\b', key):
        return None
    return parse_target(_singular(text.strip()))


def card_filter(text):
    """_card_filter e, para o que ele nao le ("Goblin creature", "basic land"), as pecas de phrases.card_group."""
    found = _card_filter(text)
    if found is None and text:
        from . import phrases
        return phrases.card_nouns(text)
    return found


def _card_filter(text):
    """Que CARTA (na biblioteca, no cemiterio, na pilha) um efeito pega: 'instant or sorcery', 'green creature',
    'Aura or Equipment', 'nonland permanent', 'noncreature', '' (qualquer carta) -> Filter, ou None."""
    text = (text or '').strip()
    if not text:
        return Filter()
    parts = re.split(r', or |, | or | and/or ', text)
    types, subtypes, exclude, colors, not_colors = [], [], [], [], []
    legendary, permanent = None, False
    for part in parts:
        words = part.split()
        if not words:
            return None
        noun, lead = words[-1], words[:-1]
        low = noun.lower()
        if lead and len(parts) > 1:
            return None                      # "green creature or artifact": nao da para saber o que o adjetivo pega
        if len(parts) == 1 and not lead and low.startswith('non') and low[3:] in _CARD_TYPES:
            exclude.append(low[3:])          # "noncreature" (spell)
        elif len(parts) == 1 and not lead and low == 'multicolored':
            return Filter(many_colors=True)
        elif len(parts) == 1 and not lead and low in _COLOR_WORDS:
            colors.append(_COLOR_WORDS[low]) # "blue" (spell)
        elif low == 'permanent' and noun == low:
            permanent = True
        elif low in _CARD_TYPES and noun == low:
            types.append(low)
        elif re.fullmatch(r'[A-Z][a-z]+', noun) and low not in _CARD_TYPES:
            subtypes.append(noun)
        else:
            return None
        for word in lead:
            small = word.lower()
            if small in _COLOR_WORDS:
                colors.append(_COLOR_WORDS[small])
            elif small == 'legendary':
                legendary = True
            elif small.startswith('non') and small[3:] in _CARD_TYPES:
                exclude.append(small[3:])
            elif small.startswith('non') and small[3:] in _COLOR_WORDS:
                not_colors.append(_COLOR_WORDS[small[3:]])
            elif small == 'nonlegendary':
                legendary = False
            else:
                return None
    if subtypes and (types or permanent):
        return None
    if permanent:
        if types:
            return None
        exclude.extend(word for word in ('instant', 'sorcery') if word not in exclude)
    return Filter(types=tuple(types), subtypes=tuple(subtypes), exclude=tuple(exclude), colors=tuple(colors),
                  not_colors=tuple(not_colors), legendary=legendary)


def card_matches(flt, info):
    """A carta (CardInfo) passa no filtro de carta? Serve para biblioteca, cemiterio e magica na pilha."""
    if flt is None:
        return True
    types = set(info.types)
    if flt.mana and not info.is_mana_source:
        return False
    if flt.types and not (set(flt.types) & types):
        return False
    if any(word in types for word in flt.exclude):
        return False
    if flt.subtypes and not (set(flt.subtypes) & set(info.subtypes)):
        return False
    if flt.colors and not (set(flt.colors) & set(info.colors or '')):
        return False
    if flt.not_colors and set(flt.not_colors) & set(info.colors or ''):
        return False
    if flt.many_colors is not None and (len(set(info.colors or '') & set('WUBRG')) > 1) != flt.many_colors:
        return False
    if flt.mv_max is not None and info.cmc > flt.mv_max:
        return False
    if flt.mv_min is not None and info.cmc < flt.mv_min:
        return False
    if flt.legendary is not None and ('legendary' in types) != flt.legendary:
        return False
    if flt.needs and not set(flt.needs) <= types:
        return False
    if flt.power_max is not None and (info.variable_pt or info.power > flt.power_max):
        return False
    if flt.toughness_max is not None and (info.variable_pt or info.toughness > flt.toughness_max):
        return False
    if flt.power_min is not None and (info.variable_pt or 'creature' not in types or info.power < flt.power_min):
        return False
    if flt.toughness_min is not None and (info.variable_pt or 'creature' not in types or info.toughness < flt.toughness_min):
        return False
    if flt.not_subtypes and set(flt.not_subtypes) & set(info.subtypes):
        return False
    if flt.keywords and not set(flt.keywords) <= set(info.keywords) or set(flt.not_keywords) & set(info.keywords):
        return False
    if flt.alts and not any(card_matches(alt, info) for alt in flt.alts):
        return False
    return True


spell_matches = card_matches

_COUNTER_RE = re.compile(
    r'^counter target (?P<what>.+? )?spell(?: with mana value (?P<mv>\d+)(?: or (?P<dir>less|greater))?)?'
    r'(?: unless its controller pays \{(?P<pay>\d+)\})?$', re.I)
_COUNTER_IF = re.compile(r"^counter target spell if it's (white|blue|black|red|green)$", re.I)
_TUTOR_RE = re.compile(
    r'^search your library for (?:(a|an)|up to ' + _NUM + r') (?P<what>.+? )?cards?'
    r'(?: with (?P<stat>mana value|power|toughness) (?P<mv>\d+)(?P<less> or less)?)?'
    r'(?P<reveal>, reveal (?:it|them|that card|those cards))?'
    r'(?:, put (?:it|them|that card|those cards) (?P<dest>into your hand|onto the battlefield(?P<tap> tapped)?|into your graveyard), then shuffle'
    r'|, then shuffle and put (?:it|that card|the card) on top)$', re.I)
_REGROW_RE = re.compile(
    r'^return (?:target|up to ' + _NUM + r' target) (?P<what>.+? )?cards?(?: with mana value (?P<mv>\d+) or less)? '
    r'from your graveyard to (?P<dest>your hand|the battlefield(?P<tap> tapped)?)$', re.I)
_REGROW_ALL = re.compile(
    r'^return all (?P<what>.+? )cards from your graveyard to (?P<dest>your hand|the battlefield(?P<tap> tapped)?)$', re.I)
_REANIMATE_RE = re.compile(r'^put target creature card from (?:a|your) graveyard onto the battlefield under your control$', re.I)
_ADD_COST = re.compile(r'^as an additional cost to cast this spell, (.+)$', re.I)
_EDICT_RE = re.compile(
    r'^(each opponent|each player|target opponent|target player) sacrifices ' + _NUM + r' (.+?)(?: of their choice)?$', re.I)
_FIGHT_RE = re.compile(
    r"^target creature you control (fights|deals damage equal to its power to) target creature(?: or planeswalker)? "
    r"(?:you don't control|an opponent controls)$", re.I)
_MILL_RE = re.compile(r'^(target player|target opponent|each opponent|each player|you) mills? ' + _NUM + r' cards?$', re.I)
_GREATEST_POWER = re.compile(r'^the greatest power among creatures you control$', re.I)
_EACH_YOU_CONTROL = re.compile(r'^([A-Za-z]+) you control$')


def _cost_option(text):
    match = re.match(r'^sacrifice (?:(another)|' + _NUM + r'(?: other)?) (.+)$', text, re.I)
    if match:
        # "another" / "other": quem sacrifica nunca escolhe a propria carta (Applier.do_sacrifice)
        amount = 1 if match.group(1) else number(match.group(2))
        target = parse_target(_singular(match.group(3))) or permanent_word(match.group(3))
        if amount and target is not None and target.controller == 'any':
            return Effect('sacrifice', amount=amount, target=replace(target, controller='you'))
        return None
    match = re.match(r'^discard ' + _NUM + r' cards?$', text, re.I)
    if match and number(match.group(1)):
        return Effect('discard', amount=number(match.group(1)))
    match = re.match(r'^pay (\d+) life$', text, re.I)
    if match and int(match.group(1)):
        return Effect('lose', amount=int(match.group(1)))
    match = re.match(r'^pay ((?:\{(?:\d+|[WUBRGC](?:/[WUBRG])?)\})+)$', text)
    if match:
        return Effect('pay', how=match.group(1))
    from . import wider
    return wider.cost_option(text)


def _ability_cost(text):
    """Parte de custo de uma habilidade que nao e mana, virar, vida ou a propria carta -> Effect com cost=True, ou None."""
    found = _cost_option(text)
    if found is None:
        match = re.match(r'^discard an? (.+) card$', text, re.I)
        if match:
            flt = card_filter(match.group(1))
            found = Effect('discard', amount=1, target=flt) if flt is not None else None
    if found is None:
        match = re.match(r'^tap ' + _NUM + r' untapped (.+?) you control$', text, re.I)
        if match and number(match.group(1)):
            target = parse_target(_singular(match.group(2))) or permanent_word(match.group(2))
            if target is not None:
                found = Effect('tap_own', amount=number(match.group(1)), target=replace(target, controller='you', tapped=False))
    if found is None or found.kind in ('lose', 'pay'):
        return None
    found.cost = True
    return found


def _parse_add_cost(text):
    """'sacrifice a creature' / 'discard a card or pay 3 life' -> Effect com cost=True, ou None."""
    whole = _cost_option(text)
    if whole is None:
        match = re.match(r'^tap an untapped (.+) you control$', text, re.I)
        flt = parse_target(match.group(1)) if match else None
        if flt is not None and flt.controller == 'any':
            whole = Effect('tap_own', amount=1, target=replace(flt, controller='you', tapped=False))
    if whole is not None:
        whole.cost = True
        return whole
    start = 0
    while True:
        cut = text.find(' or ', start)
        if cut < 0:
            return None
        left, right = _cost_option(text[:cut].strip()), _cost_option(text[cut + 4:].strip())
        if left is not None and right is not None:
            left.cost = right.cost = True
            return Effect('choice', riders=[left, right], cost=True)
        start = cut + 4


def _count_phrase(text):
    """Contagem para "draw cards equal to ..." -> (kind, arg, plus), ou None."""
    if _GREATEST_POWER.match(text.strip()):
        return ('max_power', 'creature', 0)
    return count_spec(text)


def _each_phrase(text):
    """Contagem para "draw a card for each ..." -> (kind, arg, plus), ou None."""
    match = _EACH_YOU_CONTROL.match(text.strip())
    if not match:
        return None
    word = match.group(1)
    if word.lower() in _CARD_TYPES[:5] and word == word.lower():
        return ('control', word, 0)
    if re.fullmatch(r'[A-Z][a-z]+', word):
        return ('control', word, 0)
    return None


def _parse_more(text):
    """As frases da rodada 4. Cada uma casa inteira ou nao casa."""
    match = re.match(r'^until end of turn, (.+)$', text, re.I)
    if match:
        return parse_effect(match.group(1) + ' until end of turn')

    # ---- anulacao (so leitura: quem usa e o cerebro)
    match = _COUNTER_IF.match(text)
    if match:
        return Effect('counter', target=Filter(colors=(_COLOR_WORDS[match.group(1).lower()],)))
    match = _COUNTER_RE.match(text)
    if match:
        flt = card_filter(match.group('what'))
        if flt is None or flt.subtypes:
            return None
        if match.group('mv'):
            value = int(match.group('mv'))
            way = (match.group('dir') or '').lower()
            flt = replace(flt, mv_max=None if way == 'greater' else value, mv_min=None if way == 'less' else value)
        effect = Effect('counter', target=flt)
        if match.group('pay'):
            effect.how, effect.amount = 'unless', int(match.group('pay'))
        return effect

    # ---- custo adicional
    match = _ADD_COST.match(text)
    if match:
        return _parse_add_cost(match.group(1).strip())

    # ---- buscar na biblioteca
    match = _TUTOR_RE.match(text)
    if match:
        amount = 1 if match.group(1) else number(match.group(2))
        flt = card_filter(match.group('what'))
        if not amount or flt is None:
            return None
        if match.group('mv'):
            value, stat = int(match.group('mv')), match.group('stat').lower()
            if stat != 'mana value':
                if not match.group('less') or flt.types != ('creature',):
                    return None
                flt = replace(flt, **{stat + '_max': value})
            else:
                flt = replace(flt, mv_max=value, mv_min=None if match.group('less') else value)
        dest = (match.group('dest') or '').lower()
        to = 'top' if not dest else 'hand' if 'hand' in dest else 'graveyard' if 'graveyard' in dest else 'battlefield'
        if to == 'top' and amount != 1:
            return None
        return Effect('tutor', amount=amount, target=flt, to=to, tapped=bool(match.group('tap')),
                      how='reveal' if match.group('reveal') else '')

    # ---- cemiterio
    match = _REGROW_RE.match(text)
    if match:
        amount = number(match.group(1)) if match.group(1) else 1
        flt = card_filter(match.group('what'))
        if not amount or flt is None:
            return None
        if match.group('mv'):
            flt = replace(flt, mv_max=int(match.group('mv')))
        return Effect('regrow', amount=amount, target=flt, tapped=bool(match.group('tap')),
                      to='hand' if 'hand' in match.group('dest').lower() else 'battlefield')
    match = _REGROW_ALL.match(text)
    if match:
        flt = card_filter(match.group('what'))
        if flt is None:
            return None
        return Effect('regrow', amount=99, target=flt, tapped=bool(match.group('tap')),
                      to='hand' if 'hand' in match.group('dest').lower() else 'battlefield')
    if _REANIMATE_RE.match(text):
        return Effect('regrow', amount=1, target=Filter(types=('creature',)), to='battlefield')

    # ---- sacrificio forcado, luta
    match = _EDICT_RE.match(text)
    if match:
        amount = number(match.group(2))
        target = parse_target(_singular(match.group(3)))
        if not amount or target is None or target.controller != 'any':
            return None
        who = {'each opponent': 'each_opp', 'each player': 'each_player'}.get(match.group(1).lower(), 'target')
        return Effect('edict', amount=amount, target=target, who=who)
    match = _FIGHT_RE.match(text)
    if match:
        return Effect('fight', how='fight' if match.group(1).lower() == 'fights' else 'bite')

    # ---- topo da biblioteca, triturar
    match = re.match(r'^(scry|surveil) ' + _NUM + r'$', text, re.I)
    if match and number(match.group(2)):
        return Effect('scry', amount=number(match.group(2)), how=match.group(1).lower())
    match = re.match(r'^put ' + _NUM + r' cards? from your hand on top of your library(?: in any order)?$', text, re.I)
    if match and number(match.group(1)):
        return Effect('topdeck', amount=number(match.group(1)))
    match = _MILL_RE.match(text)
    if match and number(match.group(2)):
        who = {'each opponent': 'each_opp', 'each player': 'each_player', 'you': 'you'}.get(match.group(1).lower(), 'target')
        return Effect('mill', amount=number(match.group(2)), who=who)
    match = re.match(r'^mill ' + _NUM + r' cards?$', text, re.I)
    if match and number(match.group(1)):
        return Effect('mill', amount=number(match.group(1)), who='you')

    # ---- terreno a mais
    if re.match(r'^you may play an additional land this turn$', text, re.I):
        return Effect('extra_land', how='drop')
    match = re.match(r'^(?:you may )?put a (?:(basic) )?land card from your hand onto the battlefield( tapped)?$', text, re.I)
    if match:
        return Effect('extra_land', how='put', tapped=bool(match.group(2)),
                      target=Filter(types=('land',), needs=('basic',) if match.group(1) else ()))

    # ---- compra e descarte
    match = re.match(r'^discard ' + _NUM + r' cards?$', text, re.I)
    if match and number(match.group(1)):
        return Effect('discard', amount=number(match.group(1)))
    match = re.match(r'^target player draws ' + _NUM + r' cards?$', text, re.I)
    if match and number(match.group(1)):
        return Effect('draw', amount=number(match.group(1)))
    match = re.match(r'^draw a card for each (.+)$', text, re.I)
    if match:
        spec = _each_phrase(match.group(1))
        return Effect('draws', count=spec) if spec else None
    match = re.match(r'^draw cards equal to (.+)$', text, re.I)
    if match:
        spec = _count_phrase(match.group(1))
        return Effect('draws', count=spec) if spec else None

    # ---- palavras-chave ate o fim do turno
    match = re.match(r'^(creatures|permanents) you control gain (.+?) until end of turn$', text, re.I)
    if match:
        words = _keyword_list(match.group(2))
        if words is None:
            return None
        only = set(words) <= _PROTECT_WORDS
        if match.group(1).lower() == 'permanents':
            return Effect('protect', on='team', how='permanents', keywords=tuple(words)) if only else None
        return Effect('protect' if only else 'pump', on='team', keywords=tuple(words))
    match = re.match(r'^target (creature|permanent)(?: you control)? gains (.+?) until end of turn$', text, re.I)
    if match:
        words = _keyword_list(match.group(2))
        if words is None:
            return None
        only = set(words) <= _PROTECT_WORDS
        if match.group(1).lower() == 'permanent':
            return Effect('protect', on='target', how='permanents', keywords=tuple(words)) if only else None
        return Effect('protect' if only else 'pump', on='target', keywords=tuple(words))

    # ---- terreno que devolve terreno (Simic Growth Chamber) e a carta que se sacrifica ao entrar
    if re.match(r"^return a land you control to its owner's hand$", text, re.I):
        return Effect('bounce_land')
    if re.match(r'^sacrifice ~$', text, re.I):       # nunca "it": num gatilho pode ser outra permanente
        return Effect('sac_self')

    # ---- a propria carta depois de resolver
    if re.match(r'^exile ~$', text, re.I):
        return Effect('exile_self')
    if re.match(r"^shuffle ~ into its owner's library$", text, re.I):
        return Effect('shuffle_self')
    return _parse_third(text)


# ---------------------------------------------------------------- bloco 3: grupos, contagens e frases de habilidade
_ODD_TYPES = {'Elves': 'Elf', 'Wolves': 'Wolf', 'Werewolves': 'Werewolf', 'Dwarves': 'Dwarf', 'Mice': 'Mouse',
              'Fungi': 'Fungus', 'Merfolk': 'Merfolk', 'Sheep': 'Sheep', 'Allies': 'Ally', 'Heroes': 'Hero',
              'Harpies': 'Harpy', 'Pegasus': 'Pegasus', 'Plains': 'Plains', 'Locus': 'Locus', 'Homunculus': 'Homunculus'}


def singular_type(word):
    """'Zombies' -> 'Zombie', 'Sphinxes' -> 'Sphinx', 'Elf' -> 'Elf'."""
    if word in _ODD_TYPES:
        return _ODD_TYPES[word]
    if re.search(r'(?:x|ch|sh|ss)es$', word):
        return word[:-2]
    return word[:-1] if word.endswith('s') and not word.endswith('ss') else word


# Palavras de maiuscula no comeco da linha que nao sao tipo de criatura
_NOT_A_TYPE = frozenset(['other', 'nontoken', 'token', 'tokens', 'attacking', 'blocking', 'blocked', 'unblocked', 'tapped', 'untapped',
                         'equipped', 'enchanted', 'modified', 'historic', 'colorless', 'multicolored', 'monocolored', 'commander',
                         'commanders', 'snow', 'basic', 'outlaw', 'outlaws', 'suspected', 'saddled', 'renowned', 'face-down', 'permanents', 'each', 'all',
                         'spells', 'target', 'your', 'these', 'those', 'nonlegendary', 'noncreature', 'chosen', 'party', 'cards', 'instants', 'sorceries'])


def permanent_word(text):
    """Um grupo escrito por subtipo ou por dois tipos: 'Goblin', 'Elf creatures', 'artifact creature', 'Foods',
    'white creatures' -> Filter; None se nao for exatamente isso."""
    words = (text or '').strip().split()
    if not words or len(words) > 2:
        return None
    head = words[0]
    if len(words) == 2:
        if words[1].lower() not in ('creature', 'creatures'):
            return None
        low = head.lower()
        if low == 'artifact':
            return Filter(types=('creature',), needs=('artifact', 'creature'))
        if low in _COLOR_WORDS:
            return Filter(types=('creature',), colors=(_COLOR_WORDS[low],))
        if low == 'legendary':
            return Filter(types=('creature',), legendary=True)
        if not re.fullmatch(r'[A-Z][a-z]+', head) or low in _CARD_TYPES or low in _NOT_A_TYPE or low.startswith('non'):
            return None
        return Filter(types=('creature',), subtypes=(singular_type(head),))
    if head in ('creature', 'creatures'):
        return Filter(types=('creature',))
    if not re.fullmatch(r'[A-Z][a-z]+', head) or head.lower() in _COLOR_WORDS or singular_type(head).lower() in _CARD_TYPES \
            or head.lower() in _NOT_A_TYPE:
        return None
    return Filter(subtypes=(singular_type(head),))


_LORD = re.compile(r'^(Other )?((?:[A-Z][a-z]+ creatures)|[A-Z][a-z]+|(?:[a-z]+ creatures)) you control '
                   r'(?:get \+(\d+)/\+(\d+)(?: and have (.+))?|have (.+))$')


def read_lord(bare):
    """'Other Elf creatures you control get +1/+1' -> (True, Filter, 1, 1, ()), ou None."""
    match = _LORD.match(bare)
    if not match:
        return None
    group = match.group(2)
    if group.split()[0].lower() in ('creatures', 'permanents', 'lands', 'artifacts', 'enchantments'):
        return None                              # "Creatures you control ...": lido como hino (anthem)
    flt = permanent_word(group)
    if flt is None or (flt.subtypes and flt.subtypes[0] in _NOT_CREATURE_TYPES):
        return None
    words = match.group(5) or match.group(6)
    keywords = _keyword_list(words) if words else []
    if keywords is None:
        return None
    return (bool(match.group(1)), flt, int(match.group(3) or 0), int(match.group(4) or 0), tuple(keywords))


_NOT_CREATURE_TYPES = frozenset(['Food', 'Treasure', 'Clue', 'Blood', 'Map', 'Equipment', 'Aura', 'Vehicle', 'Shrine', 'Gate',
                                 'Plains', 'Island', 'Swamp', 'Mountain', 'Forest', 'Desert', 'Saga', 'Powerstone'])


def _any_count(text):
    """Contagem com certeza: 'the number of Swamps you control', 'your devotion to black',
    'the greatest power among creatures you control'... -> (kind, arg, plus), ou None."""
    return _count_phrase(text)


_BOOST_GROUP = re.compile(
    r'^(other )?(.+?) you control (?:gain (?P<first>[a-z ,]+?) and )?get \+(?P<p>\d+|X)/\+(?P<t>\d+|X)'
    r'(?: and gain (?P<words>[a-z ,]+?))? until end of turn(?:, where X is (?P<where>.+))?$', re.I)
_BOOST_SELF = re.compile(r'^~ (?:gets \+(\d+)/\+(\d+)(?: and gains ([a-z ,]+?))?|gains ([a-z ,]+?)) until end of turn$')
_EVADE = re.compile(r"^(?:(~)|(?:up to one )?target (creature(?: you control)?(?: with power \d+ or less)?)) can't be blocked this turn$", re.I)
_GROW = re.compile(
    r'^put ' + _NUM + r' \+1/\+1 counters? on (?:(?P<each>each) (?P<other>other )?(?P<group>.+?) you control'
    r'|(?P<another>another )?target (?P<one>.+)|each of up to (?P<many>two|three|four) (?P<others>other )?target creatures(?: you control)?)$', re.I)
_DIG_LOOK = re.compile(r'^(?:look at|reveal) the top ' + _NUM + r' cards of your library$', re.I)
_DIG_TAKE = re.compile(
    r'^(?:you may )?(?:reveal|put) (?:(?:an?|(?P<one>one))|up to ' + _NUM + r') (?P<what>.+? )?cards?(?: with mana value (?P<mv>\d+) or less)? '
    r'from among them (?:and put (?:it|them|that card|those cards) )?(?P<dest>into your hand|onto the battlefield(?P<tap> tapped)?)$', re.I)
_DIG_KEEP = re.compile(
    r'^put ' + _NUM + r' of (?:them|those cards) into your hand and the (?:rest|other) '
    r'(?P<rest>into your graveyard|on the bottom of your library(?: in (?:any|a random) order)?)$', re.I)
_DIG_REST = re.compile(r'^(?:then )?put the rest (?P<rest>into your graveyard|on the bottom of your library(?: in (?:any|a random) order)?)$', re.I)
_IF_YOU_DO = re.compile(r'^(?:if|when) you do, (.+)$', re.I)
_GAIN_LOST = re.compile(r'^you gain life equal to the life lost this way$', re.I)
_TOP_LAND = re.compile(r"^if it's a land card, put it onto the battlefield( tapped)?$", re.I)
_TOP_ELSE = re.compile(r'^otherwise, (?:draw a card|put (?:that card|it) into your hand)$', re.I)


def _group(text, other=False):
    """O grupo de "each X you control" / "X you control get" -> Filter de permanentes proprias, ou None."""
    text = text.strip()
    flt = parse_target(_singular(text)) or permanent_word(text)
    if flt is None or flt.controller != 'any' or flt.combat:
        return None
    return replace(flt, controller='you')


def _parse_exile(text):
    """Exilar cemiterio, ou exilar ate a permanente sair do campo: antes do "exile target ..." de sempre."""
    match = re.match(r"^exile (?:(target player's|target opponent's)|(each opponent's)) graveyard$", text, re.I)
    if match:
        return Effect('exile_grave', who='target' if match.group(1) else 'each_opp')
    if re.match(r'^exile all graveyards$', text, re.I):
        return Effect('exile_grave', who='all')
    match = re.match(r'^exile (?:up to one )?target (?P<what>.+? )?card from a graveyard$', text, re.I)
    if match:
        flt = card_filter(match.group('what'))
        return Effect('exile_grave', who='card', target=flt) if flt is not None else None
    match = re.match(r'^exile (up to one )?(another |other )?target (.+?) until ~ leaves the battlefield$', text, re.I)
    if match:
        target = parse_target(match.group(3))
        if target is not None:
            if match.group(2):
                target = replace(target, others=True)
            return Effect('remove', how='exile', target=target, until=True, optional=bool(match.group(1)))
        return None
    return None


def _parse_third(text):
    """As frases do bloco 3 (habilidades ativadas e gatilhos). Cada uma casa inteira ou nao casa."""
    # ---- desvirar e virar
    if re.match(r'^untap ~$', text, re.I):
        return Effect('untap', amount=1, on='self')
    match = re.match(r'^untap (?:(another )?target|up to ' + _NUM + r' (other )?target) (.+)$', text, re.I)
    if match:
        amount = number(match.group(2)) if match.group(2) else 1
        target = parse_target(_singular(match.group(4))) or permanent_word(match.group(4))
        if amount and target is not None:
            return Effect('untap', amount=amount, on='target', target=target,
                          how='other' if match.group(1) or match.group(3) else '')
        return None
    match = re.match(r'^untap (?:up to ' + _NUM + r' (lands)|all (.+?) you control)$', text, re.I)
    if match:
        if match.group(2):
            return Effect('untap', amount=number(match.group(1)) or 0, on='all', target=Filter(types=('land',), controller='you'))
        target = _group(match.group(3))
        return Effect('untap', amount=99, on='all', target=target) if target is not None else None
    match = re.match(r'^tap (?:up to one )?target (.+)$', text, re.I)
    if match:
        target = parse_target(match.group(1))
        return Effect('tap', amount=1, on='target', target=target) if target is not None and target.controller != 'you' else None

    # ---- bonus ate o fim do turno
    match = _BOOST_SELF.match(text)
    if match:
        words = match.group(3) or match.group(4)
        extra = _keyword_list(words) if words else []
        if extra is None:
            return None
        return Effect('boost', on='self', power=int(match.group(1) or 0), toughness=int(match.group(2) or 0), keywords=tuple(extra))
    match = _EVADE.match(text)
    if match:
        if match.group(1):
            return Effect('boost', on='self', keywords=('unblockable',))
        target = parse_target(match.group(2))
        return Effect('boost', on='target', target=target, keywords=('unblockable',)) if target is not None else None
    match = _BOOST_GROUP.match(text)
    if match:
        target = _group(match.group(2))
        if target is None or (match.group('first') and match.group('words')):
            return None
        words = match.group('first') or match.group('words')
        extra = _keyword_list(words) if words else []
        by_x = [match.group('p') == 'X', match.group('t') == 'X']
        if extra is None or any(by_x) != bool(match.group('where')):
            return None
        spec = _any_count(match.group('where')) if match.group('where') else None
        if any(by_x) and spec is None:
            return None
        # com contagem, power e toughness sao 1 ou 0: quantas vezes a contagem entra em cada um
        return Effect('boost', on='group', target=target, how='other' if match.group(1) else '', keywords=tuple(extra), count=spec,
                      power=(1 if by_x[0] else 0) if spec else int(match.group('p')),
                      toughness=(1 if by_x[1] else 0) if spec else int(match.group('t')))
    match = re.match(r'^creatures your opponents control get -(\d+)/-(\d+) until end of turn$', text, re.I)
    if match and match.group(1) == match.group(2) and int(match.group(1)):
        return Effect('damage', amount=int(match.group(1)), to='each_opp_creature', how='shrink')

    # ---- marcadores
    match = _GROW.match(text)
    if match and number(match.group(1)):
        amount = number(match.group(1))
        if match.group('each'):
            target = _group(match.group('group'))
            return Effect('grow', amount=amount, on='group', target=target, how='other' if match.group('other') else '') if target else None
        if match.group('many'):
            return Effect('grow', amount=amount, take=number(match.group('many')), on='target', optional=True,
                          target=Filter(types=('creature',)), how='other' if match.group('others') else '')
        target = parse_target(match.group('one')) or permanent_word(match.group('one'))
        if target is None or target.controller == 'opp':
            return None
        return Effect('grow', amount=amount, take=1, on='target', target=target, how='other' if match.group('another') else '')
    match = re.match(r'^adapt (\d+)$', text, re.I)
    if match and int(match.group(1)):
        return Effect('adapt', amount=int(match.group(1)), on='self')
    match = re.match(r'^proliferate( twice)?$', text, re.I)
    if match:
        return Effect('proliferate', amount=2 if match.group(1) else 1)

    # ---- cartas
    match = re.match(r'^(each player draws|you and target opponent each draw) ' + _NUM + r' cards?$', text, re.I)
    if match and number(match.group(2)):
        return Effect('each_draw', amount=number(match.group(2)), who='each_player' if match.group(1).lower().startswith('each') else 'target')
    match = re.match(r'^draw X cards, where X is (.+)$', text, re.I)
    if match:
        spec = _any_count(match.group(1))
        return Effect('draws', count=spec) if spec else None
    match = re.match(r'^(target player|target opponent|each opponent) discards ' + _NUM + r' cards?$', text, re.I)
    if match and number(match.group(2)):
        return Effect('strip', amount=number(match.group(2)), who='each_opp' if match.group(1).lower().startswith('each') else 'target')
    match = re.match(r'^put target (?P<what>.+? )?card from your graveyard on top of your library$', text, re.I)
    if match:
        flt = card_filter(match.group('what'))
        return Effect('regrow', amount=1, target=flt, to='top') if flt is not None else None
    match = re.match(r'^put an? (?P<what>.+? )?card from your hand onto the battlefield( tapped)?$', text, re.I)
    if match:
        flt = card_filter(match.group('what'))
        return Effect('cheat', amount=1, target=flt, tapped=bool(match.group(2))) if flt is not None else None
    match = re.match(r'^look at the top ' + _NUM + r' cards of your library, then put them back in any order$', text, re.I)
    if match and number(match.group(1)):
        return Effect('scry', amount=number(match.group(1)), how='order')
    # ---- vida e fichas pela contagem
    match = re.match(r'^each opponent loses (?:life equal to (.+)|X life, where X is (.+))$', text, re.I)
    if match:
        spec = _any_count(match.group(1) or match.group(2))
        return Effect('drains', count=spec) if spec else None
    match = re.match(r'^you (gain|lose) life equal to (.+)$', text, re.I)
    if match:
        spec = _any_count(match.group(2))
        return Effect('gains' if match.group(1).lower() == 'gain' else 'loses', amount=1, count=spec) if spec else None
    match = re.match(r'^you gain ' + _NUM + r' life for each (.+)$', text, re.I)
    if match and number(match.group(1)):
        spec = _each_phrase(match.group(2))
        return Effect('gains', amount=number(match.group(1)), count=spec) if spec else None
    match = re.match(r'^create (?:X (.+?), where X is (.+)|an? (.+?) for each (.+))$', text, re.I)
    if match:
        spec = _any_count(match.group(2)) if match.group(1) else _each_phrase(match.group(4))
        token = parse_token('create two ' + match.group(1) if match.group(1) else 'create a ' + match.group(3))
        return Effect('swarm', count=spec, token=token) if spec and token else None

    # ---- dois basicos do mesmo tipo (Myriad Landscape)
    if re.match(r'^search your library for up to two basic land cards that share a land type, put them onto the battlefield tapped, '
                r'then shuffle$', text, re.I):
        return Effect('fetch', amount=2, to='battlefield', tapped=True, how='basic', on='share')

    # ---- luta da propria permanente, exilio ate ela sair do campo
    match = re.match(r"^~ (fights|deals damage equal to its power to) (up to one )?(?:other |another )?target creature"
                     r"(?: (?:you don't control|an opponent controls))$", text, re.I)
    if match:
        return Effect('fight', how='fight' if match.group(1).lower() == 'fights' else 'bite', on='self', optional=bool(match.group(2)))
    return None


def _parse_group(sentences, position):
    """Efeitos escritos em mais de uma frase -> ([Effect], quantas frases usou), ou (None, 0)."""
    first = sentences[position]
    second = sentences[position + 1] if position + 1 < len(sentences) else ''
    third = sentences[position + 2] if position + 2 < len(sentences) else ''
    match = _DIG_LOOK.match(first)
    if match and number(match.group(1)) and second:
        amount = number(match.group(1))
        keep = _DIG_KEEP.match(second)
        if keep and number(keep.group(1)):
            return [Effect('dig', amount=amount, take=number(keep.group(1)), target=Filter(), to='hand',
                           how='graveyard' if 'graveyard' in keep.group('rest').lower() else 'bottom')], 2
        taken, rest = _DIG_TAKE.match(second), _DIG_REST.match(third)
        if taken and rest:
            flt = card_filter(taken.group('what'))
            many = number(taken.group(2)) if taken.group(2) else 1
            if flt is None or not many:
                return None, 0
            if taken.group('mv'):
                flt = replace(flt, mv_max=int(taken.group('mv')))
            return [Effect('dig', amount=amount, take=many, target=flt, tapped=bool(taken.group('tap')),
                           to='hand' if 'hand' in taken.group('dest').lower() else 'battlefield', optional=True,
                           how='graveyard' if 'graveyard' in rest.group('rest').lower() else 'bottom')], 3
        return None, 0
    if second and _IF_YOU_DO.match(second):
        # "You may sacrifice a creature. If you do, draw two cards."
        optional = bool(re.match(r'^you may ', first, re.I))
        paid = re.sub(r'^you may ', '', first, flags=re.I)
        cost = _cost_option(paid) or _ability_cost(paid) or (Effect('sac_self') if paid.lower() == 'sacrifice ~' else None)
        effects, unread = parse_sentences([_IF_YOU_DO.match(second).group(1)]) if cost is not None else ([], [])
        if cost is not None and effects and not unread:
            cost.cost = True
            return [Effect('trade', riders=[cost] + effects, optional=optional)], 2
        return None, 0
    land = _TOP_LAND.match(second)
    otherwise = _TOP_ELSE.match(third)
    if land and otherwise:
        match = re.match(r'^(?:(.+), then )?reveal the top card of your library$', first, re.I)
        if match:
            before = parse_effect(match.group(1)) if match.group(1) else None
            if match.group(1) and before is None:
                return None, 0
            return ([before] if before else []) + [Effect('top_land', amount=1, tapped=bool(land.group(1)),
                                                                how='draw' if 'draw' in otherwise.group(0).lower() else '')], 3
    return None, 0


_MODAL_HEAD = re.compile(r'^choose one —$', re.I)


def read_modal(lines):
    """['choose one —', '• ...', '• ...'] -> Effect('modal') com os modos que o bot le inteiros, ou None."""
    if len(lines) < 2 or not _MODAL_HEAD.match(lines[0]) or not all(line.startswith('•') for line in lines[1:]):
        return None
    from . import phrases
    modes = []
    for line in lines[1:]:
        effects, unread = parse_sentences(_sentences(phrases.plain_mode(line)))
        if effects and not unread and not any(effect.cost for effect in effects):
            modes.append(effects)
    return Effect('modal', modes=modes) if modes else None       # escolher so entre os modos lidos e sempre permitido


def join_modal_etb(lines):
    """Tira de `lines` a "When ~ enters, choose one —" com os modos dela -> (linhas que sobram, [Effect])."""
    from . import phrases
    left, found, position = [], [], 0
    while position < len(lines):
        match = re.match(r'^When ~ enters(?: the battlefield)?, (choose (?:one|two|one or more|one or both|up to (?:one|two|three|four)) —)$', lines[position])
        end = position + 1
        while match and end < len(lines) and lines[end].startswith('•'):
            end += 1
        modal = None
        if match and match.group(1) == 'choose one —':
            modal = read_modal([match.group(1)] + list(lines[position + 1:end]))
        elif match:
            modal = next(iter(phrases.tell(match.group(1), modes=lines[position + 1:end], subject='self').effects), None)
        if modal is not None:
            found.append(modal)
            position = end
            continue
        left.append(lines[position])
        position += 1
    return left, found


def read_enters(text, optional):
    """O efeito de "When ~ enters, ..." -> [Effect] se o bot leu tudo, senao []."""
    from . import phrases
    text = re.sub(r'^have (?:it|~) fight ', '~ fights ', text) if optional else text
    told = phrases.tell(text, subject='self')
    if told.limit:
        return []
    for effect in told.effects:
        effect.optional = effect.optional or optional
    return told.effects


@dataclass
class Reading:
    """Um texto de efeito solto, lido: `effects` para aplicar e `unread` com as frases que o bot nao sabe."""
    effects: list
    unread: list

    @property
    def ok(self):
        return bool(self.effects) and not self.unread


def read_text(text, name=''):
    """Le um texto de efeito que nao e a carta inteira (o efeito de um gatilho, de uma habilidade, de um modo).

    Nunca levanta erro. So aplique se `.ok`: com frase em `unread`, nada deve ser aplicado pela metade."""
    try:
        sentences = []
        lines = clean_text(text or '', name)
        modal = read_modal(lines)
        if modal is not None:
            return Reading([modal], [])
        for line in lines:
            sentences.extend(_sentences(line))
        optional = bool(sentences) and bool(re.match(r'^you may ', sentences[0], re.I))
        if optional:
            sentences[0] = sentences[0][8:].strip()
        effects, unread = parse_sentences(sentences)
        if optional and effects:
            for effect in (effects if len(sentences) == 1 else effects[:1]):
                effect.optional = True
        return Reading(effects, unread)
    except Exception:
        return Reading([], [str(text or '')])


def parse_effect(sentence):
    """Uma frase (sem ponto final, nome da carta ja trocado por ~) -> Effect ou None."""
    found = _parse_effect(sentence)
    if found is None:
        from . import families, phrases
        from . import repeats
        found = phrases.parse(sentence)
        if found is None:
            found = families.parse(sentence.strip())
        if found is None:
            from . import motors
            found = motors.parse(sentence.strip())
        if found is None:
            from . import common
            found = common.parse(sentence)
        if found is None:
            from . import wider
            found = wider.parse(sentence)
        return found if found is not None else repeats.parse(sentence.strip())
    return found


def _parse_effect(sentence):
    text = sentence.strip()
    low = text.lower()
    special = _parse_exile(text)
    if special is not None:
        return special

    match = re.match(r"^(destroy|exile) target (.+?) if it's (white|blue|black|red|green)$", text, re.I)
    if match:
        target = parse_target(match.group(2))
        if target is not None and not target.colors:
            return Effect('remove', how=match.group(1).lower(), target=replace(target, colors=(_COLOR_WORDS[match.group(3).lower()],)))
        return None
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
    match = re.match(r'^(destroy|exile) up to ' + _NUM + r' target (.+)$', text, re.I)
    if match:
        target = parse_target(_singular(match.group(3)))
        amount = number(match.group(2))
        if target is not None and amount:
            return Effect('remove', how=match.group(1).lower(), target=target, amount=amount)
        return None
    match = re.match(r"^return up to " + _NUM + r" target (.+) to (?:their owners' hands|its owner's hand)$", text, re.I)
    if match:
        target = parse_target(_singular(match.group(2)))
        amount = number(match.group(1))
        if target is not None and amount and 'card' not in match.group(2):
            return Effect('remove', how='bounce', target=target, amount=amount)
        return None
    match = re.match(r'^(destroy|exile) (?:all|each) (.+)$', text, re.I)
    if match:
        group = _wipe_group(match.group(2))
        if group is not None:
            return Effect('wipe', how=match.group(1).lower(), target=group, on=_spares(match.group(2)))
        return None
    match = re.match(r"^return all (.+) to their owners?'s? hands?$", text, re.I)
    if match:
        group = _wipe_group(match.group(1))
        if group is not None:
            return Effect('wipe', how='bounce', target=group, on=_spares(match.group(1)))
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
            return Effect('damage', amount=amount, to=_DAMAGE_TO[where][0], on=_spares(where))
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
    return _parse_more(text)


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
    match = _RIDER_LAND.match(sentence)
    if match:
        effect.riders.append(Effect('fetch', on='controller', amount=1, to='battlefield', tapped=bool(match.group(1)), how='basic'))
        return True
    if effect.kind == 'counter' and _RIDER_COUNTER_EXILE.match(sentence):
        effect.to = 'exile'
        return True
    if effect.kind != 'counter' and _RIDER_LOSE_MV.match(sentence):
        effect.riders.append(Effect('lose', how='mv'))
        return True
    return False


def _split_compound(sentence):
    """'Draw two cards and create a Treasure token' / 'Scry 2, then draw a card' -> os efeitos, na ordem.

    So vale se CADA pedaco, sozinho, e uma frase que o bot le inteira; senao devolve None."""
    for glue in (', then ', ' and '):
        start = 0
        while True:
            cut = sentence.find(glue, start)
            if cut < 0:
                break
            left, right = sentence[:cut].strip(), sentence[cut + len(glue):].strip()
            first = parse_effect(left)
            if first is not None and not first.cost:
                second = parse_effect(right)
                rest = [second] if second is not None else _split_compound(right)
                if rest and not any(effect.cost for effect in rest):
                    return [first] + rest
            start = cut + len(glue)
    return None


# "You may X" no meio do texto: so para efeito que nunca faz mal a quem usa (o bot sempre diz sim)
_MAY_KINDS = frozenset(['cheat', 'charge', 'dress', 'draw', 'draws', 'untap', 'tap', 'regrow', 'recur', 'tutor', 'fetch', 'counters', 'grow', 'gain', 'gains',
                        'tokens', 'swarm', 'extra_land', 'scry', 'remove', 'mark', 'boost', 'steal', 'blink', 'clone', 'raise', 'explore',
                        'connive', 'mill', 'strip', 'hurt', 'exile_grave', 'mana', 'named', 'double', 'amass', 'pick_up', 'transform', 'goad'])


def _parse_may(sentence):
    match = re.match(r'^you may (.+)$', sentence, re.I)
    effect = parse_effect(match.group(1)) if match else None
    if effect is not None and effect.kind == 'counted' and all(part.kind in _MAY_KINDS and not part.riders for part in effect.riders):
        effect.optional = True
        return effect
    if effect is None or effect.kind not in _MAY_KINDS or effect.riders or effect.cost:
        return None
    effect.optional = True
    return effect


_ABOUT_IT = re.compile(r'^(?:then )?(?:it (?:deals|gets|gains|fights|can\'t)\b|put .+ counters? on it$|(?:un)?tap it$|sacrifice it$|exile it$)', re.I)
_OTHER_CARD_KINDS = frozenset(['remove', 'recur', 'regrow', 'tutor', 'fetch', 'tokens', 'swarm', 'cheat', 'dig', 'fight', 'top_land', 'extra_land', 'exile_grave'])


def _it_is_another(sentence, effects):
    """"Untap target creature. Put a +1/+1 counter on it": depois de mexer em outra carta ou criar ficha, "it" nao e ~."""
    return bool(_ABOUT_IT.match(sentence)) and any(effect.on == 'target' or effect.kind in _OTHER_CARD_KINDS for effect in effects)


def parse_sentences(sentences):
    """Lista de frases -> (efeitos, frases nao lidas)."""
    effects, unread = _parse_all(sentences)
    if unread:
        from . import wider
        again = wider.reread(list(sentences), _parse_all)      # as mesmas frases, ditas do jeito que os leitores conhecem
        if again:
            return again, []
    return effects, unread


def _parse_all(sentences):
    from . import families, phrases
    effects, unread = [], []
    sentences = list(sentences)
    position = 0
    while position < len(sentences):
        group, used = _parse_group(sentences, position)
        if not group:
            group, used = phrases.grouped(sentences, position)
        if not group:
            group, used = families.grouped(sentences, position)
        if group:
            effects.extend(group)
            position += used
            continue
        sentence = sentences[position]
        position += 1
        if _IGNORABLE.match(sentence) or _UNUSED_WAY.match(sentence):
            continue
        if effects and effects[-1].kind == 'later' and effects[-1].riders[0].kind == 'exile_self' and phrases.LEAVES_EXILED.match(sentence):
            effects[-1].riders[0].how = 'strict'
            continue
        if re.match(r'^then ', sentence, re.I) and not re.match(r'^then shuffle', sentence, re.I):
            sentence = sentence[5:].strip()
        if families.follow(sentence, effects):
            continue
        effect = phrases.about_last(sentence, effects) or phrases.later(sentence, effects)
        if effect is None and not _it_is_another(sentence, effects):
            effect = parse_effect(sentence) or _parse_may(sentence)
        if effect is not None:
            effects.append(effect)
            continue
        if effects and effects[-1].kind == 'recur' and effects[-1].to == 'battlefield' and _RIDER_LOSE_MV.match(sentence):
            effects[-1].kind, effects[-1].target = 'regrow', Filter(types=('creature',))         # o mesmo efeito, no tipo que sabe cobrar a vida
        if effects and effects[-1].kind in ('remove', 'counter', 'regrow') and _attach_rider(effects[-1], sentence):
            continue
        effect = phrases.to_controller(sentence, effects)
        if effect is not None:
            effects.append(effect)
            continue
        parts = _split_compound(sentence) or phrases.shared(sentence)
        if parts:
            effects.extend(parts)
            continue
        if effects and effects[-1].kind == 'animate' and phrases.STILL.match(sentence):
            continue
        lost = effects[-1].riders[-1] if effects and effects[-1].kind == 'trade' and effects[-1].riders else effects[-1] if effects else None
        if lost is not None and lost.kind in ('drains', 'drain') and _GAIN_LOST.match(sentence):
            lost.how = 'same'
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
             'opponents'  uma mana de cor que um terreno de oponente geraria (Exotic Orchard); quem paga e o Auto-Pay
             'mine'       uma mana de cor que um terreno meu geraria (Reflecting Pool); quem paga e o Auto-Pay
             'tribe'      uma mana de qualquer cor, so para conjurar criatura do tipo escolhido (Cavern of Souls)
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
_X_TRIBE = re.compile(
    r"^\{T\}: Add one mana of any color\. Spend this mana only to cast a creature spell of the chosen type"
    r"(?:, and that spell can't be countered| or activate an ability of a creature source of the chosen type)?$")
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
    if _X_TRIBE.match(bare):
        return ExtraMana('', 'tribe')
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
    exile: bool = False    # exila a propria permanente
    remove: tuple = ()     # (tipo de marcador, quantos) tirados da propria permanente
    costs: tuple = ()      # Effects com cost=True: sacrificar outra, descartar, virar outra
    need: tuple = None     # "Activate only if you control ...": (Filter ou 'graveyard', minimo)
    early: bool = False    # so serve antes do combate (bonus ate o fim do turno)
    less: tuple = None     # "costs {1} less to activate for each ...": (quanto, contagem); gadgets.adjust desconta na mesa


_PAYABLE_PARTS = frozenset([A.MANA, A.TAP, A.LIFE, A.SAC_SELF, A.LOYALTY, A.EXILE_SELF, A.REMOVE_COUNTER])
_EARLY_KINDS = frozenset(['slip', 'awaken', 'animate', 'pump', 'boost', 'tap', 'protect'])
_ONLY_IF = re.compile(r'^Activate only if (.+?)(?: and only as a sorcery)?$')
_NEED_CONTROL = re.compile(r'^you control (?:an?|' + _NUM + r' or more) (.+)$', re.I)
_NEED_GRAVE = re.compile(r'^there are ' + _NUM + r' or more cards in your graveyard$', re.I)


def touches_self(effect):
    """O efeito cai na propria permanente (ou um dos modos / da troca dele)?"""
    return effect.on == 'self' and effect.about != 'last' or effect.kind in ('exile_self', 'sac_self', 'shuffle_self', 'leave_self') \
        and effect.about != 'last' or bool(effect.until) \
        or any(touches_self(rider) for rider in effect.riders) or any(touches_self(inner) for mode in effect.modes for inner in mode)


def read_need(text):
    """'you control a creature with power 4 or greater' -> (Filter, 1); None se o bot nao sabe conferir."""
    found = _read_need(text)
    if found is None:
        from . import phrases
        return phrases.need(text)
    return found


def _read_need(text):
    match = _NEED_GRAVE.match(text.strip())
    if match and number(match.group(1)):
        return ('graveyard', number(match.group(1)))
    match = _NEED_CONTROL.match(text.strip())
    if match:
        least = number(match.group(1)) if match.group(1) else 1
        target = parse_target(_singular(match.group(2))) or permanent_word(match.group(2))
        if least and target is not None and target.controller == 'any':
            return (replace(target, controller='you'), least)
    return None


_KICKED = re.compile(r'^~ enters with an? (\S+) counter on it for each time it was kicked$')
_CONVERGE = re.compile(r'^~ enters with a \+1/\+1 counter on it for each color of mana spent to cast it$')
_CREW = re.compile(r'^Crew (\d+)$')


def usable_ability(ability):
    """BotAbility de uma engine.assist.abilities.Ability, ou None se o bot nao sabe pagar ou aplicar."""
    crew = _CREW.match(ability.cost_text or '')
    if crew:
        cost = Effect('tap_own', amount=int(crew.group(1)), how='power', target=Filter(types=('creature',), controller='you', tapped=False), cost=True)
        return BotAbility(index=ability.index, kind='activated', cost_text=ability.cost_text, effects=(Effect('animate', on='self'),),
                          text='Crew', costs=(cost,), early=True)
    if ability.simple_mana or ability.kind not in (A.ACTIVATED, A.LOYALTY_ABILITY):
        return None
    if ability.has_x or ability.gate:
        return None
    costs = []
    for part in ability.parts:
        if part.kind == A.MANUAL:
            cost = _ability_cost(part.text)
            if cost is None:
                return None
            costs.append(cost)
        elif part.kind not in _PAYABLE_PARTS:
            return None
    if len(costs) > 1:
        return None
    from . import gadgets
    sentences, need, less, chosen = [], None, None, None
    from .phrases import rewrite
    if ability.modes and re.match(r'^Choose (?:one|two|one or both|one or more)(?: \u2014|\.|$)', ability.effect_text):
        from . import phrases
        head = re.match(r'^Choose (?:one or both|one or more|one|two)', ability.effect_text).group(0)
        chosen = phrases.tell(head + ' \u2014', modes=[mode[0] for mode in ability.modes]).effects
        if not chosen:
            return None
    for sentence in _sentences(rewrite(ability.effect_text)) if chosen is None else ():
        if any(pattern.fullmatch(sentence) for pattern, _ in AE.TIMING):
            continue
        match = _ONLY_IF.match(sentence)
        if match:
            need = read_need(match.group(1))
            if need is None:
                return None
            continue
        off = gadgets.discount(sentence)
        if off is not None:
            less = off
            continue
        sentences.append(sentence)
    if ability.conditional and need is None:
        return None          # condicao que nao e o "Activate only if" conferido aqui (need_met)
    effects, unread = (chosen, []) if chosen else parse_sentences(sentences)
    if not effects or unread:
        return None
    if any(touches_self(effect) for effect in effects) and any(part.kind in (A.SAC_SELF, A.EXILE_SELF) for part in ability.parts):
        return None          # a permanente ja saiu do campo ao pagar: o efeito nela nao teria onde cair
    made = {'mana': '', 'tap': False, 'life': 0, 'sac': False, 'loyalty': 0, 'costs': tuple(costs), 'need': need, 'less': less,
            'early': any(effect.kind in _EARLY_KINDS for effect in effects)}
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
        elif part.kind == A.EXILE_SELF:
            made['exile'] = True
        elif part.kind == A.REMOVE_COUNTER:
            made['remove'] = (part.counter, part.amount)
    return BotAbility(index=ability.index, kind='loyalty' if ability.kind == A.LOYALTY_ABILITY else 'activated',
                      cost_text=ability.cost_text, effects=tuple(effects), text=ability.effect_text.strip(), **made)


def bot_abilities(name, type_line, oracle_text):
    try:
        found = A.read_abilities(name or '', type_line or '', oracle_text or '')
    except Exception:
        return ()
    made = [ability for ability in (usable_ability(ability) for ability in found) if ability is not None]
    if 'creature' in (type_line or '').split(' // ')[0].lower():
        # "becomes a 5/5" numa criatura troca o tamanho dela, nao soma: isso o bot nao faz
        made = [ability for ability in made if not any(effect.kind == 'animate' for effect in ability.effects)]
    return tuple(made)


_FILTER_NUMBERS = ('mv_max', 'mv_min', 'power_max', 'power_min', 'toughness_max', 'toughness_min')


def _swap_filter(flt, x, mark):
    if flt is None:
        return None
    changes = {key: x for key in _FILTER_NUMBERS if getattr(flt, key) == mark}
    return replace(flt, **changes) if changes else flt


def _pairs(value):
    if not isinstance(value, tuple):
        return []
    return [value[:2]] + [pair for item in value for pair in _pairs(item)]


def _swap_number(value, x, mark):
    if not isinstance(value, tuple):
        return value
    if value[:2] == ('number', mark):
        return ('number', x) + value[2:]
    return tuple(_swap_number(item, x, mark) for item in value)


def _swap_x(effect, x, mark=X_MARK):
    """O efeito com o numero escolhido no lugar da marca (X do custo, ou a contagem de phrases.COUNT_MARK)."""
    changes = {key: x if getattr(effect, key) == mark else -x for key in ('amount', 'gain', 'power', 'toughness', 'take')
               if getattr(effect, key) in (mark, -mark)}
    if effect.token:
        changes['token'] = {key: (x if value == mark else str(x) if value == str(mark) else value)
                            for key, value in effect.token.items()}
    if effect.target is not None:
        changes['target'] = _swap_filter(effect.target, x, mark)
    for key in ('need', 'count'):            # "if X is 5 or more": o X do custo dentro de uma condicao
        if ('number', mark) in _pairs(getattr(effect, key)):
            changes[key] = _swap_number(getattr(effect, key), x, mark)
    return replace(effect, riders=[_swap_x(rider, x, mark) for rider in effect.riders],
                   modes=[[_swap_x(inner, x, mark) for inner in mode] for mode in effect.modes], **changes)


def _marked(effect, mark=X_MARK):
    token = effect.token or {}
    return (any(getattr(effect, key) in (mark, -mark) for key in ('amount', 'gain', 'power', 'toughness', 'take'))
            or any(value in (mark, str(mark)) for value in token.values())
            or (effect.target is not None and any(getattr(effect.target, key) == mark for key in _FILTER_NUMBERS))
            or any(_marked(rider, mark) for rider in effect.riders) or any(_marked(inner, mark) for mode in effect.modes for inner in mode))


def with_x(info, x):
    """Copia da carta com o X escolhido no lugar da marca (efeitos, marcadores ao entrar e custo)."""
    return replace(
        info, effects=[_swap_x(effect, x) for effect in info.effects], etb=[_swap_x(effect, x) for effect in info.etb],
        modes=[[_swap_x(effect, x) for effect in mode] for mode in info.modes],
        cast_effects=[_swap_x(effect, x) for effect in info.cast_effects],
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
    attach_steal: bool = False           # aura que toma a criatura (Control Magic); common.take_by_aura
    attach_lean: str = ''                # aura lida so por wider.leaning: 'mine' | 'theirs'
    attach_goad: bool = False            # aura que incita (Shiny Impetus): vai na criatura do oponente
    attach_lock: bool = False            # aura que vai em criatura do OPONENTE (Pacifism, Darksteel Mutation)
    attach_pacify: bool = False          # ...e a criatura encantada nao ataca nem bloqueia (Pacifism)
    attach_base: tuple = ()              # aura que troca o poder/resistencia base: (poder, resistencia)
    attach_strip: bool = False           # ...e a criatura perde todas as habilidades
    aura: bool = False
    regen: tuple = ()                    # prints.regeneration: quem regenera, custo e se vira
    umbra: bool = False                  # aura que morre no lugar de quem veste
    enchants: str = ''                  # aura de terreno: 'land' ou o tipo basico (Wild Growth, Utopia Sprawl)
    anthem_power: int = 0                # "Creatures you control get +X/+Y"
    anthem_toughness: int = 0
    anthem_others: bool = False          # "Other creatures you control..."
    anthem_keywords: tuple = ()
    sac_fetch: Effect = None             # "{T}, Sacrifice ~: Search your library for a basic land..." (Evolving Wilds)
    sac_fetch_life: int = 0              # vida paga para isso (Verdant Catacombs)
    multikick: tuple = ()                # Everflowing Chalice: (custo de cada vez, marcador): turn.kick paga quantas der
    converge: bool = False               # "a +1/+1 counter for each color of mana spent": turn.execute conta as cores pagas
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
    reactive: str = ''                   # magica que so serve em resposta ('counter'): quem usa e o cerebro
    no_hand_limit: bool = False          # "You have no maximum hand size"
    land_drops: int = 0                  # "You may play an additional land on each of your turns"
    curse: bool = False                  # aura de jogador (Curse of Opulence): o bot escolhe um oponente ao entrar
    chooses_type: bool = False           # "As ~ enters, choose a creature type" (o bot anota o tipo que escolheu)
    joins_type: bool = False             # "~ is the chosen type in addition to its other types"
    every_type: bool = False             # changeling
    lords: tuple = ()                    # hinos de um grupo: ((outros?, Filter, poder, resistencia, palavras), ...)
    cast_effects: list = field(default_factory=list)   # "When you cast this spell, ..." (so quando e conjurada)
    stays_tapped: bool = False           # "~ doesn't untap during your untap step" (Mana Vault)
    tribe_power: int = 0                 # "Creatures you control of the chosen type get +X/+Y"
    tribe_toughness: int = 0
    tribe_others: bool = False
    tribe_keywords: tuple = ()
    whole_cmc: int = 0                   # carta de duas metades: o valor de mana fora da pilha (0 = vale cmc)
    playable: bool = True                # o bot joga esta carta?
    why_not: str = ''                    # motivo, em portugues, quando nao joga
    text: str = ''                       # CEREBRO: o texto da face, para triggers.py ler os gatilhos

    @property
    def is_creature(self):
        return 'creature' in self.types

    @property
    def pending(self):
        """Frases da magica que o bot nao aplica e manda para "A fazer" (families.settle): a carta e jogavel mesmo assim."""
        return tuple(effect.how for effects in [self.effects] + list(self.modes) for effect in effects if effect.kind == 'left')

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
    from . import phrases
    count_of = lambda text: count_spec(text) or phrases.count(text)
    stars = {'power': not _is_number(power), 'toughness': not _is_number(toughness)}
    fixed = {}
    for stat, raw in (('power', power), ('toughness', toughness)):
        fixed[stat] = sum(int(part) for part in re.findall(r'\d+', raw)) if stars[stat] else 0
    found, used = {}, []
    for line in lines:
        bare = line.strip().rstrip('.')
        match = _STAR_SPLIT.match(bare)
        if match:
            spec = count_of(match.group(1))
            if spec:
                found.setdefault('power', spec)
                found.setdefault('toughness', (spec[0], spec[1], spec[2] + int(match.group(2))))
                used.append(line)
            continue
        match = _STAR_BOTH.match(bare)
        if match:
            spec = count_of(match.group(1))
            if spec:
                found.setdefault('power', spec)
                found.setdefault('toughness', spec)
                used.append(line)
            continue
        match = _STAR_ONE.match(bare)
        if match:
            spec = count_of(match.group(2))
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
    from .phrases import spell_out
    lines = []
    oracle_text = spell_out(oracle_text)         # "Prowess", "Fabricate 2": o texto inteiro no lugar da palavra
    short = (name or '').split(' // ')[0]
    labels = [label for label in (short, short.split(',')[0]) if label and len(label) > 2]
    nick = nickname(short, oracle_text)          # "Karlov of the Ghost Council" se chama de "Karlov" no texto
    for raw in (oracle_text or '').split('\n'):
        line = re.sub(r'\s*\([^()]*\)', '', raw).strip()
        if not line:
            continue
        for label in labels:
            line = line.replace(label, '~')
        if nick:
            line = re.sub(r'(?<![A-Za-z~])%s(?![A-Za-z])' % re.escape(nick), '~', line)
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


_LAND_BONUS = re.compile(r'^Whenever enchanted (?:land|Forest|Plains|Island|Swamp|Mountain) is tapped for mana, its controller adds an additional '
                         r'(?:(?:\{[WUBRGC]\})+|one mana of (?:any|the chosen) color|two mana in any combination of colors)$'
                         r'|^Enchanted land has "\{T\}: Add (?:one|two) mana of any (?:one )?color\."$')
_ETB_RE = re.compile(r'^When ~ enters(?: the battlefield)?, (you may )?(.+)$')
_ENTERS_COUNTERS = re.compile(r'^~ enters(?: the battlefield)? with ' + _NUM + r' \+1/\+1 counters? on it$', re.I)
_ENTERS_COUNTED = re.compile(r'^~ enters(?: the battlefield)? with ((?:an?|X|77|two|three) (?:\+1/\+1|[a-z]+) counters?) on it((?:, where X is| for each) (?!time ).+)$', re.I)
_ENTERS_IF = re.compile(r'^~ enters(?: the battlefield)? with ' + _NUM + r' (?!loyalty)(\+1/\+1|-1/-1|[a-z]+) counters? on it if (.+)$', re.I)
_ENTERS_OTHER = re.compile(r'^~ enters(?: the battlefield)? with ' + _NUM + r' (?!loyalty)(-1/-1|[a-z]+) counters? on it$', re.I)
_ENTERS_TAPPED = re.compile(r'^~ enters(?: the battlefield)? tapped(?: unless .+)?$', re.I)
_SHOCK = re.compile(r"^As ~ enters(?: the battlefield)?, you may pay \d+ life\. If you don't, it enters(?: the battlefield)? tapped\.?$", re.I)
_EQUIP = re.compile(r'^Equip (\{[^}]+\}(?:\{[^}]+\})*)$')
_ATTACH_GETS = re.compile(r'^(?:Equipped|Enchanted) creature gets ([+-]\d+)/([+-]\d+)(?: and (?:has|gains) (.+))?$')
_ATTACH_HAS = re.compile(r'^(?:Equipped|Enchanted) creature (?:has|gains) (.+)$')
_ATTACH_PROTECTED = re.compile(r'^(?:Equipped|Enchanted) creature gets (\+\d+)/(\+\d+) and has protection from .+$')
_ATTACH_QUOTED = re.compile(r'^(?:Equipped|Enchanted) creature gets (\+\d+)/(\+\d+) and has "(?:Whenever|When|At) .+"$')
_ATTACH_TYPED = re.compile(
    r'^Enchanted creature gets ([+-]\d+)/([+-]\d+), has (.+), and is an? [A-Z][a-z]+ in addition to its other (?:creature )?types$')
_ATTACH_UNBLOCKABLE = re.compile(r"^(?:Equipped|Enchanted) creature can't be blocked(?: and has (.+))?$")
# As "Vow": o dono poe na propria criatura, e a parte do "can't attack you" nao muda nada nela
_ATTACH_VOW = re.compile(r"^Enchanted creature gets \+(\d+)/\+(\d+), has (.+), and can't attack you or planeswalkers you control$")
# Shiny Impetus, Predatory Impetus, Eye of Nidhogg nao (troca a criatura toda)
_ATTACH_GOAD = re.compile(r"^Enchanted creature gets \+(\d+)/\+(\d+)(?:, has ([a-z ]+))?(?:, must be blocked if able)?,? and is goaded$")
_ATTACH_BASE = (
    # Darksteel Mutation
    (re.compile(r'^Enchanted creature is an? [A-Za-z ]+ creature with base power and toughness (\d+)/(\d+) and has ([a-z ,]+), '
                r'and it loses all other abilities, card types, and creature types$'), True),
    # Kenrith's Transformation, Witness Protection, Amphibian Downpour
    (re.compile(r'^Enchanted creature loses all abilities and is an? [A-Za-z ]+ creature with base power and toughness (\d+)/(\d+)'
                r'(?: named [A-Za-z ]+)?()$'), True),
    # Lignify
    (re.compile(r'^Enchanted creature is an? [A-Za-z ]+ with base power and toughness (\d+)/(\d+) and loses all abilities()$'), True),
    # Super State
    (re.compile(r'^Enchanted creature has base power and toughness (\d+)/(\d+) and has (.+)$'), False),
)
_ATTACH_LOCK = re.compile(r"^Enchanted creature can't attack or block(?:, and its activated abilities can't be activated)?$")
_ATTACH_EACH = re.compile(
    r'^(?:Equipped|Enchanted) creature gets \+(\d+)/\+(\d+) for each '
    r'(Plains|Island|Swamp|Mountain|Forest|creature|land|artifact|enchantment'
    r'|artifact and/or enchantment|creature and/or enchantment) you control(?: and has (.+))?$')
_ATTACH_RETURN = re.compile(
    r"^When enchanted creature dies, return that card to the battlefield under (?:your|its owner's) control"
    r'(\. Return (?:~|this card) to the battlefield attached to that creature at the beginning of the next end step)?$')
_ANTHEM = re.compile(r'^(Other creatures|Creatures) you control get ([+-]\d+)/([+-]\d+)(?: and have (.+))?$')
_ANTHEM_HAVE = re.compile(r'^(Other creatures|Creatures) you control have (.+)$')
_TRIBE_ANTHEM = re.compile(r'^(Other creatures|Creatures) you control of the chosen type get ([+-]\d+)/([+-]\d+)(?: and have (.+))?$')
_CHOOSE_TYPE = re.compile(r'^As ~ enters(?: the battlefield)?, choose a creature type$')
_JOINS_TYPE = re.compile(r'^~ is the chosen type in addition to its other types$')
_REVEAL_LAND = re.compile(r"^As ~ enters(?: the battlefield)?, you may reveal an? .+ card from your hand\. If you don't, ~ enters(?: the battlefield)? tapped\.?$")
_NO_HAND_LIMIT = re.compile(r'^You have no maximum hand size$')
_LAND_DROPS = re.compile(r'^You may play (an|two|three) additional lands? on each of your turns$')
_ETB_SAC_FETCH = re.compile(
    r'^When ~ enters(?: the battlefield)?, sacrifice it\. When you do, (search your library for .+?, then shuffle) '
    r'and you gain (\d+) life\.?$')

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
    info.text = oracle_text or ''        # CEREBRO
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
    if layout == 'split' and ' // ' in mana_cost and '{X}' not in mana_cost:
        # Wear // Tear: o Auto-Pay paga e conjura a metade da frente; fora da pilha o valor de mana e o das duas
        info.whole_cmc = info.cmc
        info.mana_cost = front_cost
        info.cmc = sum(int(symbol) if symbol.isdigit() else 1 for symbol in re.findall(r'\{([^}]+)\}', front_cost))
    if power is not None and toughness is not None and str(power) != '' and ('creature' in types or 'Vehicle' in type_line):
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
            from .phrases import rewrite
            texts = [rewrite(ability.text).rstrip('.') for ability in info.abilities]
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
        roles.add(ROLES.get(effect.kind, 'other'))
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
        _marked(effect) for effect in list(info.effects) + list(info.etb) + list(info.cast_effects) + [e for mode in info.modes for e in mode])
    if info.has_x and (not x_used or any(str(X_MARK) in line for line in info.unread)):
        # Sem saber o que o X faz, nao ha como escolher o X
        info.playable, info.why_not = False, 'custo com X que o bot não sabe usar'
    elif 'planeswalker' in types and not any(ability.kind == 'loyalty' for ability in info.abilities):
        info.playable, info.why_not = False, 'planeswalker sem habilidade que o bot entenda'
    elif 'battle' in types:
        info.playable, info.why_not = False, 'batalha (o bot não usa)'
    elif is_spell and (layout in ('adventure', 'flip') or layout == 'split' and not info.whole_cmc):
        info.playable, info.why_not = False, 'carta de duas metades'
    elif is_spell and (info.unread or not (info.effects or info.modes)):
        info.playable = False
        info.why_not = 'anulação: só sai em resposta' if 'counter' in roles else 'efeito que o bot não sabe aplicar'
    elif is_spell and info.reactive and info.reactive not in REACTIVE_READY:
        # Lida inteira, mas so serve em resposta: fica de fora ate o cerebro saber usar (REACTIVE_READY)
        info.playable = False
        info.why_not = 'anulação: só sai em resposta' if info.reactive == 'counter' else 'só serve em resposta (o bot não usa)'
    elif info.aura and _leans(info, raw_text):
        pass
    elif info.aura and not (info.attach_power or info.attach_toughness or info.attach_keywords or info.attach_lock or info.attach_steal
                            or info.attach_each or info.attach_return or info.attach_base or info.enchants and not info.unread or gifts(info, raw_text)
                            or _counted_aura(info, raw_text)):   # BONUS
        info.playable, info.why_not = False, 'aura que o bot não sabe usar'
    elif 'land' not in types and not mana_cost and not is_spell:
        info.playable, info.why_not = False, 'sem custo de mana'
    return info


_CHOOSE = re.compile(r'^Choose (one|two)( or both| or more)? —$')
_CHOOSE_THREE = re.compile(r'^Choose three\. You may choose the same mode more than once\.?$')
_CHOOSE_BOTH = re.compile(r'^Choose one\. If you control a commander as you cast this spell, you may choose both instead\.?$')


def gifts(info, text=None):
    """Quanto valem os gatilhos que a aura ou o equipamento da a quem o usa (Curiosity, Mask of Memory), so os que o bot aplica."""
    from .triggers import host_gifts
    return host_gifts(info.name, info.type_line, text if text is not None else info.text or '')


def _leans(info, text):
    """Aura que os outros leitores nao aproveitam: vai em criatura minha ou na de um oponente? Marca attach_lock / attach_lean."""
    if (info.attach_power or info.attach_toughness or info.attach_keywords or info.attach_lock or info.attach_steal or info.attach_each
            or info.attach_return or info.attach_base or info.enchants or info.attach_goad):
        return False
    from . import wider
    side = wider.leaning(info.name, info.type_line, text)
    if not side or not wider.aura_works(info, text):
        return False
    info.attach_lock = side == 'theirs'
    info.attach_lean = side
    return True


def _counted_aura(info, text):
    """BONUS: All That Glitters e parecidas (a conta esta em engine/bonus.py)."""
    from engine.bonus import counted_boost
    return counted_boost(info.name, info.type_line, text)


def _read_spell(info, lines, roles):
    from . import families, phrases
    joined = [phrases.plain_line(line) for line in lines]
    # Linha de palavra-chave opcional antes do "Choose" (Escalate, Kicker...): o bot nao usa
    body = [line for line in joined if not _OPTIONAL_LINE.match(line)]
    head = _CHOOSE.match(body[0]) if body else None
    three = bool(body and _CHOOSE_THREE.match(body[0]))
    if head or three or (body and _CHOOSE_BOTH.match(body[0])):
        # "um ou mais" / "os dois se tiver comandante": escolher um so e sempre permitido
        modes, waits = [], []
        for line in body[1:]:
            if not line.startswith('•'):
                bare = line.rstrip('.')
                if families.may_wait(bare):
                    waits.append(families.left_for_person(bare))
                elif not families.NOTHING.match(bare):
                    info.unread.append(line)
                continue
            effects, unread = families.settle(_sentences(phrases.plain_mode(line)))
            if effects and not unread:
                modes.append(effects)
        if head and head.group(1) == 'two':
            if head.group(2):
                modes = []
            else:
                # "Choose two": cada par de modos lidos vira uma opcao
                modes = [first + second for index, first in enumerate(modes) for second in modes[index + 1:]]
        if three:
            from itertools import combinations_with_replacement
            # "Choose three", com repeticao: cada trio dos modos lidos (cada efeito escolhe o alvo na hora)
            modes = [[effect for mode in trio for effect in mode] for trio in combinations_with_replacement(modes, 3)]
        info.modes = [mode + waits for mode in modes]
        if info.modes:
            info.unread = [line for line in info.unread if line]
            if all(any(effect.kind in REACTIVE_KINDS for effect in mode) for mode in modes):
                info.reactive = next(effect.kind for effect in modes[0] if effect.kind in REACTIVE_KINDS)
        else:
            info.unread = joined
        return
    sentences = []
    from . import offhand
    for line in joined:
        if _OPTIONAL_LINE.match(line) or offhand.reads(line):
            continue
        sentences.extend(_sentences(line))
    effects, unread = families.settle(sentences)
    for effect in effects:
        if effect.kind == 'cascade' and effect.how != 'discover':
            effect.amount = info.cmc
    info.effects = effects
    info.unread = unread
    info.reactive = next((effect.kind for effect in effects if effect.kind in REACTIVE_KINDS), '')


def _read_permanent(info, lines, keywords, roles):
    from engine.bonus import applied_line
    mana_options = 0
    land_colors = set()
    from . import phrases
    lines, modal_etb = join_modal_etb([phrases.plain_line(line) for line in lines])
    info.etb.extend(modal_etb)
    for line in lines:
        found = prints.tags(line.rstrip('.'))
        if found is not None:
            keywords.update(found)
            continue
        shield = prints.regeneration(line.rstrip('.'))
        if shield is not None:
            info.regen += (shield,)
            continue
        if line.rstrip('.') in ('Umbra armor', 'Totem armor'):
            info.umbra = True
            continue
        found = _keyword_line(line)
        if found is not None:
            keywords.update(word for word in found if word not in _HARMLESS_KEYWORDS)
            if 'changeling' in found:
                info.every_type = True
            continue
        bare = line.rstrip('.')
        extra = read_extra_mana(bare)
        if extra is not None and extra.kind == 'tribe':
            # Cavern of Souls: a mana colorida so paga criatura do tipo escolhido (mana.Wallet.with_extras confere)
            info.extra_mana += (extra,)
            continue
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
        if read_cost_rules(info.name, line, True):
            continue          # "Artifact spells you cast cost {1} less": o Auto-Pay ja desconta quando o bot paga
        if re.match(r"^~ doesn't untap during your untap step$", bare):
            info.stays_tapped = True
            continue
        lord = read_lord(bare)
        if lord is not None:
            info.lords += (lord,)
            continue
        match = re.match(r'^When you cast this spell, (you may )?(.+)$', line)
        if match:
            effects, unread = parse_sentences(_sentences(match.group(2)))
            if effects and not unread and not any(effect.on == 'self' for effect in effects):
                for effect in effects:
                    effect.optional = effect.optional or bool(match.group(1))
                info.cast_effects.extend(effects)
                continue
        if _SHOCK.match(line) or _ENTERS_TAPPED.match(bare) or _REVEAL_LAND.match(line):
            # "you may pay 2 life / reveal a card": o bot nunca paga nem revela, o terreno entra virado
            info.enters_tapped = True
            continue
        if _NO_HAND_LIMIT.match(bare):
            info.no_hand_limit = True
            continue
        match = _LAND_DROPS.match(bare)
        if match:
            info.land_drops += number(match.group(1))
            continue
        if _CHOOSE_TYPE.match(bare):
            info.chooses_type = True
            continue
        if bare == 'Enchant player':
            info.curse = True
            continue
        if _JOINS_TYPE.match(bare):
            info.joins_type = True
            continue
        match = _TRIBE_ANTHEM.match(bare)
        if match:
            extra = _keyword_list(match.group(4)) if match.group(4) else []
            if extra is not None:
                info.tribe_others = match.group(1).startswith('Other')
                info.tribe_power += int(match.group(2))
                info.tribe_toughness += int(match.group(3))
                info.tribe_keywords += tuple(extra)
                continue
        match = _ETB_SAC_FETCH.match(line)
        if match:
            effect = parse_effect(match.group(1))
            if effect is not None and effect.kind == 'fetch':
                info.etb.extend([Effect('sac_self'), effect, Effect('gain', amount=int(match.group(2)))])
                info.land_any = True
                continue
        match = _ENTERS_COUNTERS.match(bare)
        if match and number(match.group(1)):
            info.etb_counters = number(match.group(1))
            continue
        match = _KICKED.match(bare)
        price = re.search(r'Multikicker ((?:\{[^}]+\})+)', '\n'.join(lines)) if match else None
        if price:
            info.multikick = (price.group(1), match.group(1))
            continue
        if _CONVERGE.match(bare):
            info.converge = True
            continue
        match = _ENTERS_COUNTED.match(bare)
        if match:
            with phrases.context(self=True):
                effect = phrases.parse('Put %s on ~%s' % (match.group(1), match.group(2)))
            if effect is not None and effect.kind == 'counted':
                info.etb.append(effect)
                continue
        if bare == 'You control enchanted creature':
            info.attach_steal = True
            continue
        match = _ENTERS_IF.match(bare)
        if match and number(match.group(1)):
            met = read_need(match.group(3))
            if met is not None:
                info.etb.append(Effect('mark', amount=number(match.group(1)), on='self', how=match.group(2).lower(), need=met))
                continue
        match = _ENTERS_OTHER.match(bare)
        if match and number(match.group(1)):
            info.etb.append(Effect('mark', amount=number(match.group(1)), on='self', how=match.group(2).lower()))
            continue
        if re.match(r"^~ can't block and can't be blocked$", bare):
            keywords.update(('cant_block', 'unblockable'))
            continue
        if bare == 'Cascade':
            info.cast_effects.append(Effect('cascade', amount=info.cmc))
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
        if re.match(r'^Enchant (?:land|Forest|Plains|Island|Swamp|Mountain)(?: you control)?$', bare):
            info.aura, info.enchants = True, bare[8:].replace(' you control', '')
            continue
        if info.enchants and _LAND_BONUS.match(bare):
            continue                      # quem soma a mana e o Auto-Pay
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
            if extra is None:
                extra = prints.protections(match.group(1))
            if extra is not None:
                info.attach_keywords += tuple(extra)
                continue
        if _ATTACH_LOCK.match(bare):
            info.attach_lock = info.attach_pacify = True
            continue
        match = _ATTACH_PROTECTED.match(bare) or _ATTACH_QUOTED.match(bare)
        if match:
            # O bonus conta; a protecao (ou o texto que a criatura ganha) o bot nao sabe aplicar: a linha continua
            # na lista do que ele nao leu
            info.attach_power += int(match.group(1))
            info.attach_toughness += int(match.group(2))
            shield = re.search(r' and has (protection from .+)$', bare)
            shield = prints.protections(shield.group(1)) if shield else None
            if shield is not None:
                info.attach_keywords += shield
                continue
            info.unread.append(line)
            continue
        match = _ATTACH_TYPED.match(bare)
        if match:
            extra = _keyword_list(match.group(3))
            if extra is not None:
                info.attach_power += int(match.group(1))
                info.attach_toughness += int(match.group(2))
                info.attach_keywords += tuple(extra)
                continue
        match = _ATTACH_UNBLOCKABLE.match(bare)
        extra = (_keyword_list(match.group(1)) if match.group(1) else []) if match else None
        if extra is not None:
            info.attach_keywords += ('unblockable',) + tuple(extra)
            continue
        match = _ATTACH_GOAD.match(bare)
        extra = (_keyword_list(match.group(3)) if match.group(3) else []) if match else None
        if extra is not None:
            info.attach_goad = True
            info.attach_power += int(match.group(1))
            info.attach_toughness += int(match.group(2))
            info.attach_keywords += tuple(extra)
            continue
        if re.match(r'^~ attacks each combat if able$', bare):
            continue                      # quem obriga e limits.py
        match = _ATTACH_VOW.match(bare)
        extra = _keyword_list(match.group(3)) if match else None
        if extra is not None:
            info.attach_power += int(match.group(1))
            info.attach_toughness += int(match.group(2))
            info.attach_keywords += tuple(extra)
            continue
        done = False
        for pattern, strip in _ATTACH_BASE:
            match = pattern.match(bare)
            if match:
                extra = _keyword_list(match.group(3)) if match.group(3) else []
                if extra is not None:
                    info.attach_base = (int(match.group(1)), int(match.group(2)))
                    info.attach_strip = strip
                    info.attach_lock = strip          # perder as habilidades: vai na criatura do oponente
                    info.attach_keywords += tuple(extra)
                    done = True
                break
        if done:
            continue
        match = _ATTACH_EACH.match(bare)
        if match:
            extra = _keyword_list(match.group(4)) if match.group(4) else []
            if extra is not None:
                info.attach_each = (int(match.group(1)), int(match.group(2)), match.group(3).replace(' and/or ', '|'))
                info.attach_keywords += tuple(extra)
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
            effects = read_enters(match.group(2), bool(match.group(1)))
            if effects:
                info.etb.extend(effects)
                continue
        if applied_line(info.name, info.type_line, line):
            continue          # "~ gets +1/+1 for each ...", "As long as ..., ~ has flying": a leitura da mesa ja soma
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
    text = card.oracle_text or ''
    if card.layout == 'prepare':
        from .wider import with_spell
        text = with_spell(card)
    return read(card.name, card.type_line or '', text, card.mana_cost or '', card.cmc or 0,
                card.power, card.toughness, card.colors or '', card.layout or 'normal', card.loyalty or '')


def read_token(name, type_line, abilities, power, toughness, colors=''):
    """CardInfo de uma ficha da mesa (nome, tipo e texto digitados ou vindos da carta)."""
    return read(name or 'Ficha', type_line or '', abilities or '', '', 0, power, toughness, colors or '')
