"""AUTOPAY: fontes de mana reconhecidas pelo texto Oracle.

Regra da casa: uma habilidade so vira fonte automatica quando a LINHA INTEIRA casa com um
padrao conhecido (custo, efeito e cada frase que vem depois). Nada e deduzido por palavra
solta. O que nao casa fica fora do pagamento automatico e aparece como "nao reconhecida".

Para ensinar uma fonte nova, quase sempre basta uma linha em EFFECTS (o que a habilidade
gera) ou em TAILS (a frase que vem depois do ponto).

Ha dois niveis de leitura. Sem `ctx['table']` vale so o basico de sempre ("{T}: Add ..." e
"{T}, Pay N life: Add ..."): e o que quem nao conhece a mesa pode usar sem errar. Com
`ctx['table']` (quem monta e table.gather, que le a partida) entram as fontes que dependem da
mesa ou que pedem mais do que virar: custo de ativacao em mana (Signets, terrenos de filtro,
Cabal Coffers), sacrificar a propria carta (Treasure, Lotus Petal), mana "que um terreno do
oponente geraria", "para cada...", cor escolhida, devocao. Essas opcoes trazem campos a mais
(`cost`, `after`, `no_tap`, `gain`, `explicit`, `unit`): quem pede `table` tem de saber usa-los.
Busca, descarte, sacrificar OUTRA permanente e habilidade sem limite de vezes continuam de fora.
"""
import itertools
import re
from dataclasses import dataclass, field, replace

from .costs import COLORS, TYPES, level_lines

BASIC_TYPES = {'Plains': 'W', 'Island': 'U', 'Swamp': 'B', 'Mountain': 'R', 'Forest': 'G'}
_NUMBER_WORDS = {'one': 1, 'two': 2, 'three': 3, 'four': 4, 'five': 5, 'six': 6, 'seven': 7, 'eight': 8}
_SELF = r'(?:~|[Tt]his (?:land|artifact|creature|permanent|token|enchantment|Equipment|Vehicle))'

# Restricoes de uso da mana ("Spend this mana only to cast ...") que o Auto-Pay entende
SPEND_LABELS = {
    'creature': 'só para mágicas de criatura',
    'artifact': 'só para mágicas de artefato',
    'noncreature': 'só para mágicas que não são de criatura',
    'instant_sorcery': 'só para mágicas instantâneas e feitiços',
    'multicolored': 'só para mágicas multicoloridas',
    'legendary': 'só para mágicas lendárias',
    'colorless': 'só para mágicas incolores',
    'spell': 'só paga esta mágica',        # convocar, improvisar: nao e mana, nao fica na reserva
}


def spend_label(spend):
    """Texto da restricao de uso. A chave pode juntar condicoes com "+": 'creature+sub:Dragon'."""
    if not spend:
        return ''
    if spend in SPEND_LABELS:
        return SPEND_LABELS[spend]
    parts = []
    for piece in spend.split('+'):
        if piece.startswith('sub:'):
            parts.append('do tipo ' + ' ou '.join(piece[4:].split('|')))
        elif piece in SPEND_LABELS:
            parts.append(SPEND_LABELS[piece][len('só para mágicas '):])
        else:
            return 'uso restrito'
    return 'só para mágicas ' + ', '.join(parts)


@dataclass(frozen=True)
class Option:
    """Um jeito de virar a fonte: a mana que sai e o que isso custa."""
    mana: tuple
    damage: int = 0      # dano que a fonte causa a quem a controla
    life: int = 0        # vida paga como custo de ativacao
    notes: tuple = ()    # avisos para a previa
    spend: str = ''      # chave de SPEND_LABELS; '' = mana sem restricao
    pattern: str = ''    # padrao que reconheceu a habilidade
    penalty: int = 0     # consequencia que nao e vida (ex.: nao desvira no proximo turno)
    # ---- so aparecem com ctx['table'] (ver o comeco do arquivo)
    cost: tuple = ()     # mana paga para ativar: uma tupla de tipos aceitos por ponto ({1} = TYPES)
    after: str = ''      # '' | 'sacrifice' | 'exile': o que acontece com a propria carta ao gerar
    no_tap: bool = False   # o custo nao vira a carta (Gold, Blood Pet, carta exilada da mao)
    gain: int = 0        # vida ganha junto com a mana (The Great Henge)
    explicit: bool = False   # so entra no plano quando o jogador escolhe esta opcao
    unit: tuple = ()     # mana de UMA unidade quando a quantidade vem de uma contagem (Gaea's Cradle)
    count: int = 0       # quantas unidades a mesa contou (ou o jogador informou)
    count_note: str = ''   # de onde saiu a quantidade ("4 criaturas suas")

    @property
    def life_loss(self):
        return self.damage + self.life

    @property
    def cost_text(self):
        """O custo de ativacao em simbolos: '{1}', '{W/B}', '{2}'."""
        generic = sum(1 for slot in self.cost if len(slot) >= len(TYPES))
        rest = ''.join('{%s}' % '/'.join(slot) for slot in self.cost if len(slot) < len(TYPES))
        return ('{%d}' % generic if generic else '') + rest


@dataclass
class Recognition:
    options: list = field(default_factory=list)
    patterns: list = field(default_factory=list)   # padroes que casaram
    unknown: list = field(default_factory=list)    # linhas com cara de habilidade de mana que nao casaram
    notes: list = field(default_factory=list)      # avisos da fonte inteira
    grants: list = field(default_factory=list)     # efeitos estaticos para outras permanentes
    needs_identity: bool = False
    trigger: bool = False                          # virar a fonte dispara algo que a mesa nao resolve
    needs_color: bool = False                      # gera "a cor escolhida" e a mesa ainda nao sabe qual
    tap_damage: int = 0                            # dano "sempre que for virada": vale para QUALQUER mana dela
    tap_penalty: int = 0                           # nao desvira sozinha: idem


# ---------------------------------------------------------------- efeito ("Add ...")
def _symbols(text):
    return tuple(re.findall(r'\{([WUBRGC])\}', text))


def _effect_fixed(match, ctx):
    return [_symbols(match.group(1))]


def _effect_choice(match, ctx):
    return [(symbol,) for symbol in _symbols(match.group(1))]


def _effect_any_color(match, ctx):
    return [(color,) for color in COLORS]


def _effect_any_one_color(match, ctx):
    amount = _NUMBER_WORDS[match.group(1)]
    return [(color,) * amount for color in COLORS]


def _effect_identity(match, ctx):
    return [(color,) for color in COLORS if color in ctx.get('identity', ())]


def _effect_fixed_or_chosen(match, ctx):
    # "ou uma mana da cor escolhida": a mesa nao guarda a cor escolhida, so a fixa e segura
    return [_symbols(match.group(1))]


_SYM = r'\{[WUBRGC]\}'
# (chave, expressao da frase "Add ..." sem o ponto final, funcao, aviso opcional)
EFFECTS = (
    ('fixo', re.compile(r'Add ((?:%s)+)' % _SYM), _effect_fixed, ''),
    ('escolha', re.compile(r'Add (%s(?:, %s)*,? or %s)' % (_SYM, _SYM, _SYM)), _effect_choice, ''),
    ('qualquer_cor', re.compile(r'Add one mana of any color'), _effect_any_color, ''),
    ('n_de_uma_cor', re.compile(r'Add (two|three|four|five) mana of any one color'), _effect_any_one_color, ''),
    ('identidade', re.compile(r"Add one mana of any color in your commander's color identity"), _effect_identity, ''),
    ('fixo_ou_escolhida', re.compile(r'Add (%s) or one mana of the chosen color' % _SYM), _effect_fixed_or_chosen,
     'a cor escolhida não é conhecida pela mesa: só a cor fixa entra no cálculo'),
)


# ---------------------------------------------------------------- frases depois do efeito
# Cada frase que vem depois de "Add ... ." precisa casar com uma destas; senao a linha
# inteira fica como nao reconhecida. A funcao devolve o que muda na opcao.
def _tail_damage(match):
    return {'damage': int(match.group(1))}


def _tail_no_untap_next(match):
    return {'notes': ('não desvira na sua próxima etapa de desvirar (controle à mão)',), 'penalty': 1}


def _tail_min_lands(match):
    word = match.group(1)
    return {'min_lands': _NUMBER_WORDS.get(word) or int(word)}


def _tail_control_basic(match):
    return {'needs_land_type': match.group(1)}


def _tail_spend(kind):
    return lambda match: {'spend': kind}


def _tail_path(match):
    return {'notes': ('se pagar criatura do tipo do comandante: vidência 1, à mão',)}


TAILS = (
    ('dano', re.compile(r'%s deals (\d+) damage to you\.' % _SELF), _tail_damage),
    ('nao_desvira', re.compile(r"%s doesn't untap during your next untap step\." % _SELF), _tail_no_untap_next),
    ('min_terrenos', re.compile(r'Activate only if you control (\d+|five|six|seven) or more lands\.'), _tail_min_lands),
    ('controla_basico', re.compile(r'Activate only if you control an? (Plains|Island|Swamp|Mountain|Forest)\.'), _tail_control_basic),
    ('so_criatura', re.compile(r'Spend this mana only to cast (?:a )?creature spells?\.'), _tail_spend('creature')),
    ('so_artefato', re.compile(r'Spend this mana only to cast (?:an )?artifact spells?\.'), _tail_spend('artifact')),
    ('so_artefato', re.compile(r'Spend this mana only to cast artifact spells or activate abilities of artifacts\.'), _tail_spend('artifact')),
    ('so_artefato', re.compile(r'Spend this mana only to cast an artifact spell or activate an ability of an artifact source\.'), _tail_spend('artifact')),
    ('so_artefato', re.compile(r"This mana can't be spent to cast a nonartifact spell\."), _tail_spend('artifact')),
    ('so_nao_criatura', re.compile(r'Spend this mana only to cast (?:a )?noncreature spells?\.'), _tail_spend('noncreature')),
    ('so_instantanea_feitico', re.compile(r'Spend this mana only to cast (?:an )?instant or sorcery spells?\.'), _tail_spend('instant_sorcery')),
    ('so_multicolorida', re.compile(r'Spend this mana only to cast (?:a )?multicolored spells?\.'), _tail_spend('multicolored')),
    ('so_lendaria', re.compile(r'Spend this mana only to cast (?:a )?legendary spells?\.'), _tail_spend('legendary')),
    ('caminho_ancestral', re.compile(r'When that mana is spent to cast a creature spell that shares a creature type with your commander, scry 1\.'), _tail_path),
)

# Custo da habilidade: so virar, ou virar e pagar vida. Mais nada.
_COST = re.compile(r'^\{T\}(?:, Pay (\d+) life)?: (Add .*)$')
# Linhas que mudam a fonte inteira
_ON_TAP_DAMAGE = re.compile(r'^Whenever %s becomes tapped, it deals (\d+) damage to you\.$' % _SELF)
_NO_UNTAP = re.compile(r"^%s doesn't untap during your untap step\.$" % _SELF)
# Gatilho ao virar que nao e o dano conhecido (Forbidden Orchard...): a fonte nao entra sozinha
_ON_TAP_OTHER = re.compile(r'Whenever %s becomes tapped|Whenever you tap %s for mana' % (_SELF, _SELF))
# Efeitos estaticos (valem para outras permanentes)
_GRANT_LANDS_ANY = re.compile(r'^Lands you control have "\{T\}: Add one mana of any color\."$')
_ALL_LANDS_TYPE = re.compile(r'^Each land is an? (Plains|Island|Swamp|Mountain|Forest) in addition to its other land types\.$')
_ALL_LANDS_ALSO = re.compile(r'^All lands are (Plains|Island|Swamp|Mountain|Forest)s? in addition to their other types\.$')
_MY_LANDS_ALSO = re.compile(r'^Lands you control are (Plains|Island|Swamp|Mountain|Forest)s? in addition to their other types\.$')
# Prismatic Omen, Dryad of the Ilysian Grove, Leyline of the Guildpact
_MY_LANDS_EVERY = re.compile(r'^Lands you control are every basic land type in addition to their other types\.$')
# Blood Moon, Magus of the Moon, Harbinger of the Seas: o terreno nao basico perde o texto e so gera essa cor
_NONBASIC_TYPE = re.compile(r'^Nonbasic lands are (Plains|Island|Swamp|Mountain|Forest)s?\.$')
# Null Rod, Stony Silence, Collector Ouphe, Cursed Totem, Karn, Linvala, Clarion Conqueror: a habilidade
# de mana tambem e uma habilidade ativada. Com "unless they're mana abilities" a linha nao casa (nem importa).
_NO_ACTIVATE = re.compile(r"^Activated abilities of (artifacts|creatures|artifacts, creatures, and planeswalkers)"
                          r"( your opponents control)? can't be activated\.$")
# Yasharn, Angel of Jubilation (ninguem paga vida) e Karn's Sylex (so nao paga vida para conjurar)
_NO_PAY_LIFE = re.compile(r"^Players can't pay life or sacrifice (?:nonland permanents|creatures) to cast spells or activate abilities\.$")
_NO_PAY_LIFE_SPELLS = re.compile(r"^Players can't pay life to cast spells or to activate abilities that aren't mana abilities\.$")
# ---- Mana a mais ao virar (gatilhos e dobradores que o Auto-Pay soma; quem aplica e table.gather)
_BONUS_LAND_SAME = re.compile(r'^Whenever (you tap|a player taps) a land for mana, (?:add|that player adds) one mana of any type '
                              r'that land produced\.$')
_BONUS_NONLAND_SAME = re.compile(r'^Whenever you tap a nonland permanent for mana, add one mana of any type that permanent produced\.$')
_BONUS_BASIC = re.compile(r'^Whenever you tap an? (Plains|Island|Swamp|Mountain|Forest) for mana, add an additional (%s)\.$' % _SYM)
_BONUS_CREATURE = re.compile(r'^Whenever you tap a creature for mana, add an additional (%s)\.$' % _SYM)
_MULTIPLY = re.compile(r'^If you tap a permanent for mana, it produces (twice|three times) as much of that mana instead\.$')
_AURA_BONUS = re.compile(r'^Whenever enchanted (land|Forest|Plains|Island|Swamp|Mountain) is tapped for mana, its controller adds '
                         r'an additional (.+)\.$')
_GRANT_CREATURES_ANY = re.compile(r'^Creatures you control have "\{T\}: Add one mana of any color\."$')
# Carta de nivel: o que vem depois de "LEVEL 1-4" so vale com marcadores, que o Auto-Pay nao le
_LEVEL_LINE = re.compile(r'^LEVEL \d', re.I)
# Cara de habilidade de mana (so para avisar que existe e nao foi reconhecida). Sem diferenca de
# maiuscula: "{T}: For each color among permanents you control, add one mana of that color."
_LOOKS_MANA = re.compile(r':[^"]*\badd\b', re.I)
# Efeito que mexe na mana e que o Auto-Pay nao calcula (so aviso, nunca automacao)
_ALTERS_MANA = re.compile(
    r"tapped for mana|taps? an? [^.]*for mana|causes you to add|produces? [^.]*instead|"
    r"can't be tapped for mana|have \"\{T\}[^\"]*: Add|has \"\{T\}[^\"]*: Add|"
    r"spend [a-z ]*mana (?:only )?as though|can't pay life", re.I)
# ---- Efeitos que desligam ou trocam a mana das fontes. O que o Auto-Pay nao calcula e vale para a
# mesa inteira BLOQUEIA o plano (o pagamento fica manual); o que vale para uma permanente so, que a
# mesa nao sabe qual e (aura, equipamento, carta com nome escolhido), ou que ja passou (gatilho,
# habilidade ativada), vira aviso.
_LOSES_ALL = re.compile(r'\bloses? all (?:other )?(?:abilities|card types|land types)', re.I)
_CANT_ACTIVATE = re.compile(r"can't be activated(?! unless they're mana abilities)", re.I)
_LAND_BECOMES = re.compile(r'\b(?:lands?|permanents?)\b[^.]*? (?:is|are|becomes?) (?:an? )?(?:colorless )?'
                           r'(?:Plains|Island|Swamp|Mountain|Forest)s?\b(?! in addition)', re.I)
_PRODUCES_OTHER = re.compile(r'produces? [^.]*instead', re.I)
_PRODUCES_MORE = re.compile(r'produces (?:twice|three times) as much of that mana instead', re.I)
_TAP_TRIGGER = re.compile(r'^Whenever (?:(?:a player|an opponent|you) taps? an? [^,.]*for mana|an? [^,.]* is tapped for mana)', re.I)
# "..., that player adds one mana of any type that land produced." e so: mana a mais, o plano continua valendo
_TAP_ADDS = re.compile(r'^Whenever [^,.]*for mana[^,.]*,(?: if [^,.]*,)? (?:that player |its controller |they |you )?'
                       r'(?:may )?adds? [^.]*\.$', re.I)
_TAP_HARM = re.compile(r'damage|destroy|return|untap|sacrifice|\blose|gains? control|remove|create|\btap all', re.I)
_ONLY_AS_THOUGH = re.compile(r'spend [a-z ]*mana only as though', re.I)
_ACTIVATED = re.compile(r'^[^"]*?: ')                       # custo de ativacao antes de qualquer aspas
_CHAPTER = re.compile(r'^(?:[IVX]+(?:, )?)+ \u2014 ')        # capitulo de saga
_ABILITY_WORD = re.compile(r"^[A-Z~][A-Za-z~' -]{2,40} \u2014 ")
_ONE_SHOT = re.compile(r'^(?:When |Whenever |At the beginning |Until |Target |\u2022)')
_ATTACHED = re.compile(r'\b(?:enchanted|equipped|fortified) (?:creature|land|permanent|artifact|Plains|Island|Swamp|Mountain|Forest)\b'
                       r'|\bchosen (?:name|permanent)\b', re.I)


_ENCHANT_LINE = re.compile(r'^Enchant ([^\n(]+)', re.M)


def _target_kinds(line, oracle_text):
    """Em que tipo de permanente o efeito pode estar: tupla com 'land', 'creature', 'artifact', 'other'.

    Aura: vale a linha "Enchant ..." da carta. Equipamento e aura sem essa linha (bestow): o que a
    propria frase diz. Nome ou permanente escolhidos: qualquer uma, menos terreno quando a carta
    manda escolher algo que nao seja terreno.
    """
    everything = ('land', 'creature', 'artifact', 'other')
    nonland = ('creature', 'artifact', 'other')
    match = _ENCHANT_LINE.search(oracle_text or '')
    where = match.group(1).lower() if match else ''
    low = line.lower()
    if not where:
        if 'equipped creature' in low or 'enchanted creature' in low:
            return ('creature',)
        if 'fortified land' in low or 'enchanted land' in low:
            return ('land',)
        if 'enchanted artifact' in low:
            return ('artifact',)
        if re.search(r'choose an? nonland', (oracle_text or '').lower()):
            return nonland
        if re.search(r'\blands? [^.]*with the chosen name', low) or 'choose a nonbasic land card name' in (oracle_text or '').lower():
            return ('land',)
        return everything
    if 'nonland permanent' in where:
        return nonland
    if 'permanent' in where:
        return everything
    kinds = tuple(kind for kind in ('land', 'creature', 'artifact') if re.search(r'\b%s\b' % kind, where))
    return kinds or everything


def _scope(line):
    """Para quem o efeito vale: 'you' (so quem controla a carta), 'opponents' ou 'all'."""
    low = line.lower()
    if re.search(r'\byou control\b|\bif you tap\b|\bwhenever you tap\b|\byou may spend\b', low):
        return 'you'
    if 'opponent' in low:
        return 'opponents'
    return 'all'


def effect_on_mana(line):
    """Uma linha (ja limpa) que nao e habilidade de mana da propria carta: o que ela faz com a mana da mesa?

    Devolve ('block', para quem), ('harm', None), ('warn', None) ou (None, None). 'harm' e o efeito
    que desliga ou troca a mana de UMA permanente que a mesa nao sabe qual e (aura, equipamento,
    carta com nome escolhido): quem chama decide que fontes ficam fora da sugestao.
    """
    if 'in graveyards' in line or " isn't a spell" in line or line.startswith('You may have '):
        return None, None    # Yixlid Jailer nao toca no campo; Dryad Arbor e as copias falam delas mesmas
    one_shot = bool(_ACTIVATED.match(line) or _CHAPTER.match(line))
    body = line
    if not one_shot:
        body = _ABILITY_WORD.sub('', line, count=1)
    attached = bool(_ATTACHED.search(line))
    if _TAP_TRIGGER.match(body):
        adds = _TAP_ADDS.match(body) and body.count('.') == 1 and not _TAP_HARM.search(body)
        if adds:
            return 'warn', None          # mana a mais (Utopia Sprawl, Mirari's Wake): o plano continua valendo
        if attached:
            return 'harm', None
        if re.search(r', you may gain \d+ life\.$', body):
            return None, None            # Sanctimony: nao muda a mana de ninguem
        return 'block', _scope(body)
    one_shot = one_shot or bool(_ONE_SHOT.match(body))
    if _PRODUCES_OTHER.search(line):
        if _PRODUCES_MORE.search(line) or _ACTIVATED.match(line) or _CHAPTER.match(line):
            return 'warn', None
        if attached:
            return 'harm', None
        return 'block', _scope(line)     # Contamination, Damping Sphere, Hall of Gemstone (todo turno)
    changes = (_LOSES_ALL.search(line) or _CANT_ACTIVATE.search(line) or _LAND_BECOMES.search(line)
               or "can't be tapped for mana" in line or _ONLY_AS_THOUGH.search(line))
    if changes:
        if one_shot and _LAND_BECOMES.search(line) and not (_LOSES_ALL.search(line) or _CANT_ACTIVATE.search(line)):
            # "If that land is a Swamp, ..." e so uma condicao; "becomes" e "for as long as" mudam o terreno
            if not re.search(r'\bbecomes?\b|for as long as', line):
                return None, None
        if one_shot:
            return 'warn', None
        if attached:
            return 'harm', None          # Spreading Seas, Darksteel Mutation, Phyrexian Revoker
        return 'block', _scope(line)
    if "can't pay life" in line:
        return 'block', 'all'
    if 'as though' in line and one_shot:
        return None, None    # "you may spend mana as though..." so para as cartas exiladas por um gatilho
    if _ALTERS_MANA.search(line):
        return 'warn', None
    return None, None


def _clean_line(raw, name):
    """Tira parenteses de lembrete e troca o nome da carta por ~."""
    line = raw.strip()
    if line.startswith('(') and line.endswith(')') and line.count('(') == 1:
        line = line[1:-1].strip()
    line = re.sub(r'\s*\([^()]*\)', '', line).strip()
    if name:
        short = name.split(' // ')[0]
        for label in (short, short.split(',')[0]):
            if label and len(label) > 2:
                line = line.replace(label, '~')
    return line


def _split_sentences(text):
    """'Add {C}{C}. This land deals 2 damage to you.' -> ('Add {C}{C}', ['This land deals...'])"""
    head, dot, rest = text.partition('.')
    if not dot:
        return None, []
    tails = [part.strip() + '.' for part in rest.split('.') if part.strip()]
    return head.strip(), tails


def read_ability(line, ctx):
    """Uma linha ja limpa -> (lista de Option, chave do padrao) ou (None, None) se nao casar.

    Lista vazia com chave: a habilidade foi reconhecida, mas a condicao de ativar nao vale agora.
    Com ctx['table'] a leitura e a completa (read_table_ability).
    """
    if ctx.get('table'):
        return read_table_ability(line, ctx)
    match = _COST.match(line)
    if not match:
        return None, None
    life = int(match.group(1) or 0)
    head, tails = _split_sentences(match.group(2))
    if head is None:
        return None, None
    produced = None
    key = note = ''
    for key, pattern, build, note in EFFECTS:
        found = pattern.fullmatch(head)
        if found:
            produced = build(found, ctx)
            break
    if produced is None:
        return None, None
    damage, penalty, spend = 0, 0, ''
    notes = (note,) if note else ()
    conditions = {}
    tail_keys = []
    for sentence in tails:
        for tail_key, pattern, build in TAILS:
            found = pattern.fullmatch(sentence)
            if found:
                change = build(found)
                damage += change.get('damage', 0)
                penalty += change.get('penalty', 0)
                notes += change.get('notes', ())
                spend = change.get('spend', spend)
                for name in ('min_lands', 'needs_land_type'):
                    if name in change:
                        conditions[name] = change[name]
                tail_keys.append(tail_key)
                break
        else:
            return None, None
    pattern_key = '+'.join([key + ('_vida' if life else '')] + tail_keys)
    if 'min_lands' in conditions and ctx.get('lands', 0) < conditions['min_lands']:
        return [], pattern_key
    if 'needs_land_type' in conditions and conditions['needs_land_type'] not in ctx.get('land_types', ()):
        return [], pattern_key
    options = [
        Option(mana=tuple(mana), damage=damage, life=life, notes=notes, spend=spend,
               pattern=pattern_key, penalty=penalty)
        for mana in produced if mana
    ]
    return options, pattern_key


# ---------------------------------------------------------------- leitura completa (ctx['table'])
# Tudo daqui ate read_table_ability so vale para quem conhece a mesa. O ctx traz, alem de
# identity / lands / land_types:
#   field            [{'mine', 'types', 'subtypes', 'creature', 'legendary'}] de cada permanente a vista
#   basic_counts     {'Swamp': n}: quantos terrenos MEUS tem cada tipo basico (ja com Urborg, Blood Moon...)
#   basic_only       idem, so os terrenos com o supertipo Basic
#   opp_land_colors  cores que os terrenos dos oponentes poderiam gerar
#   my_land_types    tipos de mana que os MEUS terrenos poderiam gerar
#   devotion         {'G': n}: devocao a cada cor
#   me               {'counters', 'chosen', 'power'} da propria permanente
_GENERIC_SLOT = tuple(TYPES)
_WORD_NUMBERS = dict(_NUMBER_WORDS, a=1, an=1, nine=9, ten=10)
_CARD_TYPE_WORDS = {'creature': 'Creature', 'artifact': 'Artifact', 'enchantment': 'Enchantment', 'land': 'Land',
                    'planeswalker': 'Planeswalker'}
# Palavras de habilidade na frente da linha (so enfeite: a condicao vem escrita na propria frase)
_ABILITY_WORDS = re.compile(r'^(?:Metalcraft|Vivid|Ferocious|Corrupted|Delirium|Threshold) \u2014 ')
_COST_SYMBOLS = re.compile(r'(?:\{[^{}]+\})+')
_SAC_SELF = re.compile(r'Sacrifice %s' % _SELF)
SACRIFICE_PENALTY = 3      # sacrificar a propria fonte: so quando o resto nao paga
COMBOS_MAX = 21            # "N manas em qualquer combinacao": acima disso sao opcoes demais para a tela


def read_activation_cost(text):
    """Custo de uma habilidade de mana -> {'tap', 'life', 'mana', 'after'} ou None se tiver algo a mais.

    Entende: {T}, Pay N life, simbolos de mana ({1}, {W/B}, {2}{G}) e sacrificar a PROPRIA carta.
    Sem {T} e sem sacrificio a habilidade poderia ser usada varias vezes: essa fica de fora.
    """
    found = {'tap': False, 'life': 0, 'mana': (), 'after': ''}
    for part in text.split(', '):
        part = part.strip()
        if part == '{T}' and not found['tap']:
            found['tap'] = True
            continue
        match = re.fullmatch(r'Pay (\d+) life', part)
        if match and not found['life']:
            found['life'] = int(match.group(1))
            continue
        if _COST_SYMBOLS.fullmatch(part) and not found['mana']:
            slots = []
            for inner in re.findall(r'\{([^{}]+)\}', part):
                if inner.isdigit():
                    slots.extend([_GENERIC_SLOT] * int(inner))
                elif inner in TYPES:
                    slots.append((inner,))
                elif re.fullmatch(r'[WUBRG]/[WUBRG]', inner) and inner[0] != inner[2]:
                    slots.append((inner[0], inner[2]))
                else:
                    return None      # {X}, phyrexiana, neve...
            if not slots or len(slots) > 6:
                return None
            found['mana'] = tuple(slots)
            continue
        if _SAC_SELF.fullmatch(part) and not found['after']:
            found['after'] = 'sacrifice'
            continue
        return None
    if not found['tap'] and not found['after']:
        return None
    return found


def count_on_table(what, ctx):
    """Quantos ha de `what` na mesa: (quantidade, texto para a previa) ou None se a frase nao for conhecida.

    A contagem e o que a mesa ve: linha de tipo e marcadores. Efeito que muda tipo (terreno animado,
    veiculo tripulado) nao entra; por isso a quantidade pode ser corrigida pelo jogador na previa.
    """
    field = ctx.get('field') or ()
    me = ctx.get('me') or {}
    match = re.fullmatch(r'(charge|\+1/\+1) counters? on %s' % _SELF, what)
    if match:
        amount = int((me.get('counters') or {}).get(match.group(1)) or 0)
        return amount, '%d marcador%s %s nesta carta' % (amount, '' if amount == 1 else 'es', match.group(1))
    match = re.fullmatch(r'basic (Plains|Island|Swamp|Mountain|Forest) you control', what)
    if match:
        amount = int((ctx.get('basic_only') or {}).get(match.group(1)) or 0)
        return amount, '%d %s básico%s seu%s' % (amount, match.group(1), *(('', '') if amount == 1 else ('s', 's')))
    match = re.fullmatch(r'(creature|artifact|enchantment|land)s? you control', what)
    if match:
        word = _CARD_TYPE_WORDS[match.group(1)]
        if word == 'Creature':
            amount = sum(1 for item in field if item['mine'] and item['creature'])
        else:
            amount = sum(1 for item in field if item['mine'] and word in item['types'])
        names = {'Creature': ('criatura sua', 'criaturas suas'), 'Artifact': ('artefato seu', 'artefatos seus'),
                 'Enchantment': ('encantamento seu', 'encantamentos seus'), 'Land': ('terreno seu', 'terrenos seus')}[word]
        return amount, '%d %s' % (amount, names[0] if amount == 1 else names[1])
    match = re.fullmatch(r"([A-Z][a-z]+(?:'s)?) (you control|on the battlefield)", what)
    if match:
        word, where = match.groups()
        mine = where == 'you control'
        if word in BASIC_TYPES:
            if not mine:
                return None
            amount = int((ctx.get('basic_counts') or {}).get(word) or 0)
        else:
            amount = sum(1 for item in field if (item['mine'] or not mine)
                         and (word in item['subtypes'] or (item.get('changeling') and item['creature'])))
        return amount, '%d %s %s' % (amount, word, ('seu' if amount == 1 else 'seus') if mine else 'na mesa')
    return None


def _combos(types, amount):
    """Todas as combinacoes de `amount` manas dos tipos dados."""
    return [tuple(combo) for combo in itertools.combinations_with_replacement(types, amount)]


def _fx_opponent_lands(match, ctx, meta):
    colors = ctx.get('opp_land_colors') or ()
    meta['note'] = 'cor que um terreno de oponente geraria' if colors else ''
    return [(color,) for color in COLORS if color in colors]


def _fx_my_lands(match, ctx, meta):
    types = ctx.get('my_land_types') or ()
    return [(mana,) for mana in TYPES if mana in types]


def _fx_chosen(match, ctx, meta):
    color = (ctx.get('me') or {}).get('chosen') or ''
    amount = _WORD_NUMBERS[match.group(1)]
    if color not in COLORS:
        return []          # a mesa ainda nao sabe a cor: quem chama pede ao jogador (needs_color)
    return [(color,) * amount]


def _fx_fixed_or_chosen(match, ctx, meta):
    color = (ctx.get('me') or {}).get('chosen') or ''
    fixed = _symbols(match.group(1))
    if color not in COLORS:
        return [fixed]
    return [fixed, (color,)]


def _fx_for_each(match, ctx, meta):
    counted = count_on_table(match.group(2), ctx)
    if counted is None:
        return None
    unit = _symbols(match.group(1))
    meta.update(units=[unit], count_note=counted[1])
    return [unit * counted[0]]


def _fx_x_one_color_count(match, ctx, meta):
    counted = count_on_table(match.group(1), ctx)
    if counted is None:
        return None
    meta.update(units=[(color,) for color in COLORS], count_note=counted[1])
    return [(color,) * counted[0] for color in COLORS]


def _power_of(ctx):
    power = (ctx.get('me') or {}).get('power')
    return power if isinstance(power, int) else None


def _fx_x_one_color_power(match, ctx, meta):
    power = _power_of(ctx)
    if power is None:
        return None
    power = max(0, power)
    # poder impresso e marcadores: aura, equipamento e efeito de turno a mesa nao soma
    meta.update(units=[(color,) for color in COLORS], count_note='poder %d (impresso e marcadores)' % power, explicit=True)
    return [(color,) * power for color in COLORS]


def _fx_fixed_power(match, ctx, meta):
    power = _power_of(ctx)
    if power is None:
        return None
    power = max(0, power)
    unit = _symbols(match.group(1))
    meta.update(units=[unit], count_note='poder %d (impresso e marcadores)' % power, explicit=True)
    return [unit * power]


def _fx_choice_of_groups(match, ctx, meta):
    return [_symbols(group) for group in re.split(r',? or |, ', match.group(1))]


def _fx_combination(match, ctx, meta):
    return _combos(COLORS, _WORD_NUMBERS[match.group(1)])


def _fx_combination_of(match, ctx, meta):
    types = _symbols(match.group(2))
    return _combos(types, _WORD_NUMBERS[match.group(1)])


def _fx_devotion(match, ctx, meta):
    devotion = ctx.get('devotion') or {}
    colors = [color for color in COLORS if int(devotion.get(color) or 0) > 0]
    meta.update(units=[(color,) for color in colors], count_note='sua devoção a cada cor')
    return [(color,) * int(devotion[color]) for color in colors]


def _fx_color_per_counter(match, ctx, meta):
    counted = count_on_table(match.group(1), ctx)
    if counted is None:
        return None
    meta.update(units=[(color,) for color in COLORS], count_note=counted[1])
    return [(color,) * counted[0] for color in COLORS]


# (chave, expressao da frase "Add ..." sem o ponto final, funcao(match, ctx, meta))
TABLE_EFFECTS = (
    ('terreno_oponente', re.compile(r'Add one mana of any color that a land an opponent controls could produce'),
     _fx_opponent_lands),
    ('terreno_meu', re.compile(r'Add one mana of any type that a land you control could produce'), _fx_my_lands),
    ('cor_escolhida', re.compile(r'Add (one|two|three|four) mana of the chosen color'), _fx_chosen),
    ('fixo_ou_escolhida', re.compile(r'Add (%s) or one mana of the chosen color' % _SYM), _fx_fixed_or_chosen),
    ('para_cada', re.compile(r'Add (%s) for each (.+)' % _SYM), _fx_for_each),
    ('x_de_uma_cor', re.compile(r'Add X mana of any one color, where X is the number of (.+)'), _fx_x_one_color_count),
    ('x_pelo_poder', re.compile(r"Add X mana of any one color, where X is %s's power" % _SELF), _fx_x_one_color_power),
    ('fixo_pelo_poder', re.compile(r"Add an amount of (%s) equal to %s's power" % (_SYM, _SELF)), _fx_fixed_power),
    ('escolha_de_grupos', re.compile(r'Add ((?:%s)+(?:, (?:%s)+)+,? or (?:%s)+)' % (_SYM, _SYM, _SYM)), _fx_choice_of_groups),
    ('combinacao', re.compile(r'Add (two) mana in any combination of colors'), _fx_combination),
    ('combinacao_de', re.compile(r'Add (two|three) mana in any combination of (%s(?:, %s)*,? and/or %s)' % (_SYM, _SYM, _SYM)),
     _fx_combination_of),
)
# Efeitos que ocupam mais de uma frase: casam com o texto inteiro depois do custo
TABLE_FULL_EFFECTS = (
    ('devocao', re.compile(r'Choose a color\. Add an amount of mana of that color equal to your devotion to that color\.'),
     _fx_devotion),
    ('cor_por_marcador', re.compile(r'Choose a color\. Add one mana of that color for each (.+)\.'), _fx_color_per_counter),
)


def _tt_two_types(match, ctx, produced):
    have = ctx.get('land_types', ())
    return {} if match.group(1) in have or match.group(2) in have else {'inactive': True}


def _tt_control(match, ctx, produced):
    need = _WORD_NUMBERS.get(match.group(1)) or int(match.group(1))
    counted = count_on_table(match.group(2) + ' you control', ctx)
    if counted is None:
        return None
    return {} if counted[0] >= need else {'inactive': True}


def _tt_urza(match, ctx, produced):
    names = {(item.get('land_name') or '') for item in (ctx.get('field') or ()) if item['mine']}
    if match.group(1) in names and match.group(2) in names:
        return {'replace': [_symbols(match.group(3))]}
    return {}


def _tt_gain(match, ctx, produced):
    return {'gain': int(match.group(1))}


def _tt_spend(kind, note=''):
    return lambda match, ctx, produced: {'spend': kind, 'notes': (note,) if note else ()}


def _tt_spend_subtype(match, ctx, produced):
    words = [word for word in re.split(r',? (?:and/or|or) |, ', match.group(1)) if word]
    creature = bool(match.group(2))
    return {'spend': ('creature+' if creature else '') + 'sub:' + '|'.join(words)}


def _tt_note(text):
    return lambda match, ctx, produced: {'notes': (text,)}


_SUBTYPE_LIST = r'((?:[A-Z][a-z]+)(?:(?:, |,? and/or |,? or )(?:[A-Z][a-z]+))*)'
# (chave, expressao da frase inteira, funcao(match, ctx, produced) -> o que muda; None = nao sei)
TABLE_TAILS = (
    ('controla_um_de_dois', re.compile(r'Activate only if you control an? (Plains|Island|Swamp|Mountain|Forest) '
                                       r'or an? (Plains|Island|Swamp|Mountain|Forest)\.'), _tt_two_types),
    ('controla_n', re.compile(r'Activate only if you control (an?|two|three|four|five|six|seven|eight|\d+)(?: or more)? '
                              r'(artifacts?|creatures?|enchantments?|[A-Z][a-z]+)\.'), _tt_control),
    ('urza', re.compile(r"If you control an (Urza's [A-Z][A-Za-z-]+) and an (Urza's [A-Z][A-Za-z-]+), add ((?:%s)+) instead\." % _SYM),
     _tt_urza),
    ('ganha_vida', re.compile(r'You gain (\d+) life\.'), _tt_gain),
    ('so_incolor', re.compile(r'Spend this mana only to cast colorless spells\.'), _tt_spend('colorless')),
    ('so_criatura', re.compile(r'Spend this mana only to cast creature spells or activate abilities of (?:creatures|creature sources)\.'),
     _tt_spend('creature')),
    ('so_instantanea_feitico', re.compile(r'Spend this mana only to cast instant and sorcery spells\.'), _tt_spend('instant_sorcery')),
    ('so_lendaria', re.compile(r"Spend this mana only to cast a legendary spell, and that spell can't be countered\."),
     _tt_spend('legendary', 'a mágica paga com esta mana não pode ser anulada')),
    ('so_subtipo', re.compile(r'Spend this mana only to cast (?:an? )?%s( creature)? spells?\.' % _SUBTYPE_LIST), _tt_spend_subtype),
    ('incolor_eldrazi', re.compile(r'Spend this mana only to cast colorless Eldrazi spells or activate abilities of colorless Eldrazi\.'),
     _tt_spend('colorless+sub:Eldrazi')),
    ('impeto_se_dragao', re.compile(r'If that mana is spent on a Dragon creature spell, it gains haste until end of turn\.'),
     _tt_note('se pagar uma criatura Dragão, ela ganha ímpeto até o fim do turno')),
    ('nao_anulavel', re.compile(r"If that mana is spent on an instant or sorcery spell, that spell can't be countered\."),
     _tt_note('se pagar instantânea ou feitiço, a mágica não pode ser anulada')),
    ('copia_magica', re.compile(r'When that mana is spent to cast an? (?:red )?instant or sorcery spell, copy that spell and you may '
                                r'choose new targets for the copy\.'),
     _tt_note('se pagar instantânea ou feitiço, a mágica é copiada: faça a cópia à mão')),
)


def read_table_ability(line, ctx):
    """read_ability para quem conhece a mesa: (lista de Option, chave) ou (None, None)."""
    text = _ABILITY_WORDS.sub('', line, count=1)
    head_cost, colon, effect = text.partition(': ')
    if not colon or '"' in head_cost:
        return None, None
    cost = read_activation_cost(head_cost)
    if cost is None or not (effect.startswith('Add ') or effect.startswith('Choose a color. Add ')):
        return None, None
    meta = {}
    produced = None
    key = ''
    tails = []
    for key, pattern, build in TABLE_FULL_EFFECTS:
        found = pattern.fullmatch(effect)
        if found:
            produced = build(found, ctx, meta)
            break
    else:
        head, tails = _split_sentences(effect)
        if head is None:
            return None, None
        for key, pattern, build in TABLE_EFFECTS:
            found = pattern.fullmatch(head)
            if found:
                produced = build(found, ctx, meta)
                break
        else:
            for key, pattern, build, note in EFFECTS:
                if note:
                    continue      # "ou a cor escolhida": a versao da mesa esta em TABLE_EFFECTS
                found = pattern.fullmatch(head)
                if found:
                    produced = build(found, ctx)
                    break
    if produced is None:
        return None, None
    damage, penalty, spend, gain = 0, 0, '', 0
    notes = (meta['note'],) if meta.get('note') else ()
    active = True
    tail_keys = []
    for sentence in tails:
        change = None
        for tail_key, pattern, build in TAILS:
            found = pattern.fullmatch(sentence)
            if found:
                change = build(found)
                break
        else:
            for tail_key, pattern, build in TABLE_TAILS:
                found = pattern.fullmatch(sentence)
                if found:
                    change = build(found, ctx, produced)
                    break
        if change is None:
            return None, None
        if 'min_lands' in change and ctx.get('lands', 0) < change['min_lands']:
            active = False
        if 'needs_land_type' in change and change['needs_land_type'] not in ctx.get('land_types', ()):
            active = False
        if change.get('inactive'):
            active = False
        if 'replace' in change:
            produced = change['replace']
            meta.pop('units', None)
        damage += change.get('damage', 0)
        penalty += change.get('penalty', 0)
        gain += change.get('gain', 0)
        notes += change.get('notes', ())
        spend = change.get('spend', spend)
        tail_keys.append(tail_key)
    if cost['mana'] and spend:
        return None, None    # mana paga para gerar mana com uso restrito: a sobra nao tem para onde ir
    parts = [key]
    if cost['life']:
        parts[0] += '_vida'
    if cost['mana']:
        parts[0] += '_custo'
    if cost['after']:
        parts[0] += '_sacrificio'
    pattern_key = '+'.join(parts + tail_keys)
    if not active:
        return [], pattern_key
    if cost['after']:
        penalty += SACRIFICE_PENALTY
        notes += ('a própria carta é sacrificada',)
    if cost['mana']:
        notes += ('custa %s para ativar' % Option(mana=(), cost=cost['mana']).cost_text,)
    options = []
    units = meta.get('units')
    by_hand = (ctx.get('me') or {}).get('amount')
    count_note = meta.get('count_note', '')
    if units and isinstance(by_hand, int) and by_hand >= 0:
        # o jogador corrigiu a contagem da mesa (terreno animado, poder mudado por outra carta...)
        produced = [tuple(unit) * by_hand for unit in units]
        count_note = 'quantidade informada por você: %d' % by_hand
    for position, mana in enumerate(produced):
        mana = tuple(mana)
        unit = tuple(units[position]) if units else ()
        if not mana and not unit:
            continue
        if cost['mana'] and len(mana) < len(cost['mana']) and not unit:
            continue      # gastar mais do que gera nunca ajuda
        options.append(Option(
            mana=mana, damage=damage, life=cost['life'], notes=notes, spend=spend, pattern=pattern_key,
            penalty=penalty, cost=cost['mana'], after=cost['after'], no_tap=not cost['tap'], gain=gain,
            explicit=bool(meta.get('explicit') or cost['after']), unit=unit,
            count=len(mana) // len(unit) if unit else 0, count_note=count_note if unit else ''))
    if len(options) > COMBOS_MAX:
        return None, None
    return options, pattern_key


_HAND_ABILITY = re.compile(r'^Exile this card from your hand: (Add (?:%s)+)\.$' % _SYM)


def read_hand_card(oracle_text):
    """Mana que a carta gera DA MAO (Simian Spirit Guide): lista de Option, vazia se nao tiver.

    So a opcao que o jogador escolhe: a carta sai da mao e vai para o exilio.
    """
    options = []
    for raw in (oracle_text or '').split('\n'):
        match = _HAND_ABILITY.match(re.sub(r'\s*\([^()]*\)', '', raw).strip())
        if match:
            options.append(Option(mana=_symbols(match.group(1)), pattern='exilar_da_mao', after='exile', no_tap=True,
                                  explicit=True, penalty=SACRIFICE_PENALTY, notes=('a carta sai da sua mão e é exilada',)))
    return options


def read_mana_bonus(line):
    """Linha (ja limpa) de uma permanente que da mana a mais quando OUTRA e virada: o grant, ou None.

    ('bonus_same', ('land' | 'nonland', 'you' | 'all'))  uma mana a mais de um tipo que a permanente gerou
    ('bonus_basic', (tipo basico, mana))                 "Whenever you tap a Swamp for mana, add an additional {B}."
    ('bonus_creature', mana)                             Badgermole Cub
    ('multiply', 2 | 3)                                  Mana Reflection, Nyxbloom Ancient
    ('aura_bonus', (onde, o que))                        Wild Growth: vale para o terreno em que a aura esta
    ('creatures_any_color', None)                        Cryptolith Rite
    """
    match = _BONUS_LAND_SAME.match(line)
    if match:
        return ('bonus_same', ('land', 'you' if match.group(1) == 'you tap' else 'all'))
    if _BONUS_NONLAND_SAME.match(line):
        return ('bonus_same', ('nonland', 'you'))
    match = _BONUS_BASIC.match(line)
    if match:
        return ('bonus_basic', (match.group(1), _symbols(match.group(2))))
    match = _BONUS_CREATURE.match(line)
    if match:
        return ('bonus_creature', _symbols(match.group(1)))
    match = _MULTIPLY.match(line)
    if match:
        return ('multiply', 2 if match.group(1) == 'twice' else 3)
    match = _AURA_BONUS.match(line)
    if match:
        where, what = match.groups()
        if re.fullmatch(r'(?:%s)+' % _SYM, what):
            return ('aura_bonus', (where, ('fixed', _symbols(what))))
        if what == 'one mana of any color':
            return ('aura_bonus', (where, ('any', 1)))
        if what == 'one mana of the chosen color':
            return ('aura_bonus', (where, ('chosen', 1)))
        if what == 'two mana in any combination of colors':
            return ('aura_bonus', (where, ('any', 2)))
        return None
    if _GRANT_CREATURES_ANY.match(line):
        return ('creatures_any_color', None)
    return None


def spend_extra(option, extra):
    """A opcao com `extra` (tupla de manas) somado ao que ela gera."""
    return replace(option, mana=tuple(option.mana) + tuple(extra))


def is_land_type(type_line):
    return 'Land' in re.split(r'\u2014| - ', type_line or '')[0]


def land_subtypes(type_line):
    """Tipos basicos (Plains, Island...) escritos na linha de tipo de um terreno."""
    parts = re.split(r'\u2014| - ', type_line or '', maxsplit=1)
    if len(parts) < 2 or 'Land' not in parts[0]:
        return ()
    return tuple(word for word in BASIC_TYPES if re.search(r'\b%s\b' % word, parts[1]))


def read_card(name, type_line, oracle_text, ctx=None):
    """Tudo o que a carta, no campo, oferece de mana. ctx: identity, lands, land_types."""
    ctx = ctx or {}
    found = Recognition()
    on_tap_damage = 0
    stays_tapped = 0
    leveler = any(_LEVEL_LINE.match(raw.strip()) for raw in (oracle_text or '').split('\n'))

    for word in land_subtypes(type_line):
        found.options.append(Option(mana=(BASIC_TYPES[word],), pattern='tipo_basico'))
        if 'tipo_basico' not in found.patterns:
            found.patterns.append('tipo_basico')

    for raw, gated in level_lines(oracle_text):
        line = _clean_line(raw, name)
        if not line:
            continue
        if gated:
            # Faixa de nivel ou nivel de Classe: a mesa nao sabe se ja vale. Nada e automatico:
            # habilidade de mana fica para o jogador, efeito sobre a mesa vira aviso.
            if _COST.match(line) or _LOOKS_MANA.search(line.split('"')[0]):
                found.unknown.append(line)
            elif effect_on_mana(line)[0] or _NO_PAY_LIFE.match(line) or _NO_PAY_LIFE_SPELLS.match(line):
                found.grants.append(('unknown_effect', None))
            continue
        match = _ON_TAP_DAMAGE.match(line)
        if match:
            on_tap_damage += int(match.group(1))
            found.patterns.append('dano_ao_virar')
            continue
        if _NO_UNTAP.match(line):
            found.notes.append('não desvira sozinha na sua etapa de desvirar')
            stays_tapped = 1   # consequencia: so entra no plano quando faz falta
            continue
        if _ON_TAP_OTHER.search(line):
            found.trigger = True
            continue
        if _GRANT_LANDS_ANY.match(line):
            found.grants.append(('lands_any_color', None))
            continue
        bonus = read_mana_bonus(line)
        if bonus is not None:
            found.grants.append(bonus)
            continue
        match = _ALL_LANDS_TYPE.match(line)
        if match:
            found.grants.append(('all_lands_type', match.group(1)))
            continue
        match = _ALL_LANDS_ALSO.match(line)
        if match:
            found.grants.append(('all_lands_type', match.group(1)))
            continue
        match = _MY_LANDS_ALSO.match(line)
        if match:
            found.grants.append(('my_lands_type', match.group(1)))
            continue
        if _MY_LANDS_EVERY.match(line):
            found.grants.extend(('my_lands_type', name) for name in BASIC_TYPES)
            continue
        match = _NONBASIC_TYPE.match(line)
        if match:
            found.grants.append(('nonbasic_type', match.group(1)))
            continue
        match = _NO_ACTIVATE.match(line)
        if match:
            kinds = tuple(kind for kind in ('artifact', 'creature') if kind in match.group(1))
            found.grants.append(('no_activate', (kinds, 'opponents' if match.group(2) else 'all')))
            continue
        if _NO_PAY_LIFE.match(line):
            found.grants.append(('no_pay_life', 'all'))
            continue
        if _NO_PAY_LIFE_SPELLS.match(line):
            found.grants.append(('no_pay_life', 'spells'))
            continue
        options, key = read_ability(line, ctx)
        if options is not None and leveler:
            found.unknown.append(line)   # a faixa de nivel depende dos marcadores: fica para o jogador
            continue
        if options is None:
            own = line.split('"')[0]
            if _LOOKS_MANA.search(own):
                found.unknown.append(line)
                continue
            effect, scope = effect_on_mana(line)
            if effect == 'block':
                found.grants.append(('blocking_effect', scope))
            elif effect == 'harm':
                found.grants.append(('target_effect', (_target_kinds(line, oracle_text), _scope(line))))
            elif effect == 'warn':
                found.grants.append(('unknown_effect', None))
            continue
        if key.startswith('identidade'):
            found.needs_identity = True
        if 'escolhida' in key.split('+')[0] and (ctx.get('me') or {}).get('chosen') not in COLORS:
            found.needs_color = True
        found.patterns.append(key)
        found.options.extend(options)

    if on_tap_damage or stays_tapped:
        # (o dano de "sempre que for virada" nao vale para a opcao que nao vira a carta)
        found.options = [
            replace(o, damage=o.damage + (0 if o.no_tap else on_tap_damage), penalty=o.penalty + stays_tapped)
            for o in found.options
        ]
    found.tap_damage, found.tap_penalty = on_tap_damage, stays_tapped
    found.options = dedupe(found.options)
    return found


def dedupe(options):
    """Mesma mana e mesma restricao: fica a opcao que custa menos."""
    best = {}

    def rank(option):
        return (option.life_loss, len(option.cost), option.penalty, bool(option.after), option.explicit, len(option.notes))
    for option in options:
        key = (tuple(sorted(option.mana)), option.spend, option.unit)
        current = best.get(key)
        if current is None or rank(option) < rank(current):
            best[key] = option
    return list(best.values())


def spell_allows(spend, spell_type_line, spell_colors):
    """A mana com restricao `spend` pode pagar esta magica?

    `spend` pode juntar condicoes com "+" (todas tem de valer): 'colorless+sub:Eldrazi'.
    Custo de habilidade (linha de tipo 'Ability') nunca aceita mana restrita a magicas.
    """
    if not spend:
        return True
    parts = re.split(r'\u2014| - ', spell_type_line or '', maxsplit=1)
    front = parts[0]
    if front.strip() == 'Ability':
        return False
    subtypes = parts[1].split() if len(parts) > 1 else []
    is_creature = 'Creature' in front

    def one(piece):
        if piece == 'spell':
            return True
        if piece == 'creature':
            return is_creature
        if piece == 'noncreature':
            return not is_creature
        if piece == 'artifact':
            return 'Artifact' in front
        if piece == 'instant_sorcery':
            return 'Instant' in front or 'Sorcery' in front
        if piece == 'multicolored':
            return len(spell_colors or ()) > 1
        if piece == 'legendary':
            return 'Legendary' in front
        if piece == 'colorless':
            return not (spell_colors or ())
        if piece.startswith('sub:'):
            return any(word in subtypes for word in piece[4:].split('|'))
        return False
    return all(one(piece) for piece in spend.split('+'))


def flexibility(options, identity=None):
    """Quanto a fonte e versatil: quanto maior, mais vale guardar para depois.

    Com a identidade do comandante conhecida, cor de fora dela nao conta: no deck azul e branco
    um Swamp so paga generico, entao e gasto antes de uma Island (e antes de um terreno de {C},
    que ainda paga custo incolor de verdade).
    """
    colors = {mana for option in options for mana in option.mana if mana in COLORS}
    if identity:
        colors = {color for color in colors if color in identity}
    amount = max((len(option.mana) for option in options), default=0)
    return len(colors) * 10 + amount + (1 if any('C' in option.mana for option in options) else 0)


__all__ = ['Option', 'Recognition', 'read_card', 'read_ability', 'read_table_ability', 'read_hand_card',
           'read_mana_bonus', 'read_activation_cost', 'count_on_table', 'spend_label', 'effect_on_mana', 'spell_allows', 'flexibility', 'dedupe',
           'is_land_type', 'land_subtypes', 'BASIC_TYPES', 'SPEND_LABELS', 'EFFECTS', 'TAILS', 'TYPES']
