"""AUTOPAY: fontes de mana reconhecidas pelo texto Oracle.

Regra da casa: uma habilidade so vira fonte automatica quando a LINHA INTEIRA casa com um
padrao conhecido (custo, efeito e cada frase que vem depois). Nada e deduzido por palavra
solta. O que nao casa fica fora do pagamento automatico e aparece como "nao reconhecida".

Para ensinar uma fonte nova, quase sempre basta uma linha em EFFECTS (o que a habilidade
gera) ou em TAILS (a frase que vem depois do ponto). Sacrificio, busca, marcadores e custo
de ativacao em mana ficam de fora de proposito.
"""
import re
from dataclasses import dataclass, field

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
}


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

    @property
    def life_loss(self):
        return self.damage + self.life


@dataclass
class Recognition:
    options: list = field(default_factory=list)
    patterns: list = field(default_factory=list)   # padroes que casaram
    unknown: list = field(default_factory=list)    # linhas com cara de habilidade de mana que nao casaram
    notes: list = field(default_factory=list)      # avisos da fonte inteira
    grants: list = field(default_factory=list)     # efeitos estaticos para outras permanentes
    needs_identity: bool = False
    trigger: bool = False                          # virar a fonte dispara algo que a mesa nao resolve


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
    """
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
        found.patterns.append(key)
        found.options.extend(options)

    if on_tap_damage or stays_tapped:
        found.options = [
            Option(mana=o.mana, damage=o.damage + on_tap_damage, life=o.life, notes=o.notes,
                   spend=o.spend, pattern=o.pattern, penalty=o.penalty + stays_tapped)
            for o in found.options
        ]
    found.options = dedupe(found.options)
    return found


def dedupe(options):
    """Mesma mana e mesma restricao: fica a opcao que custa menos."""
    best = {}
    for option in options:
        key = (tuple(sorted(option.mana)), option.spend)
        current = best.get(key)
        if current is None or (option.life_loss, option.penalty, len(option.notes)) < (
                current.life_loss, current.penalty, len(current.notes)):
            best[key] = option
    return list(best.values())


def spell_allows(spend, spell_type_line, spell_colors):
    """A mana com restricao `spend` pode pagar esta magica?"""
    if not spend:
        return True
    front = re.split(r'\u2014| - ', spell_type_line or '')[0]
    is_creature = 'Creature' in front
    if spend == 'creature':
        return is_creature
    if spend == 'noncreature':
        return not is_creature
    if spend == 'artifact':
        return 'Artifact' in front
    if spend == 'instant_sorcery':
        return 'Instant' in front or 'Sorcery' in front
    if spend == 'multicolored':
        return len(spell_colors or ()) > 1
    if spend == 'legendary':
        return 'Legendary' in front
    return False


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


__all__ = ['Option', 'Recognition', 'read_card', 'read_ability', 'effect_on_mana', 'spell_allows', 'flexibility', 'dedupe',
           'is_land_type', 'land_subtypes', 'BASIC_TYPES', 'SPEND_LABELS', 'EFFECTS', 'TAILS', 'TYPES']
