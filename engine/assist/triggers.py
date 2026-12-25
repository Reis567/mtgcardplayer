"""ASSISTENTES: habilidades desencadeadas lidas do texto Oracle, para os LEMBRETES de gatilho.

Este modulo nunca aplica nada: ele so diz "este gatilho e do tipo tal" (read_triggers) e
"este acontecimento da mesa dispara este gatilho" (match). Quem decide o que fazer e o jogador.

Um gatilho so e reconhecido quando a condicao INTEIRA (do "When / Whenever / At the beginning"
ate a primeira virgula) casa com um padrao conhecido. Condicao que a mesa nao consegue ver
(dano de combate, "becomes the target", "second spell each turn"...) nao vira lembrete.

Acontecimentos que a mesa enxerga (campo `event` de Trigger):
    phase          comeco de etapa: upkeep, draw, main1, combat_begin, main2, end
    enters_self    a propria permanente entra no campo
    enters         outra permanente entra (filtro por tipo, de quem)
    cast           uma magica e conjurada (carta que sai da mao ou do comando para o campo)
    draw           um jogador compra carta
    attacks_self   a propria criatura e declarada atacante
    attacks        criatura declarada atacante (filtro, de quem); `once` = uma vez por ataque
    attacked       criatura ataca quem controla a permanente
    attached_attacks / attached_dies   a criatura equipada ou encantada ataca / morre
    dies_self      a propria criatura vai do campo para o cemiterio
    dies           outra criatura morre (filtro, de quem)
    leaves_self    a propria permanente sai do campo
    grave_self     a propria permanente vai do campo para o cemiterio (aura, artefato...)
    gain_life      quem controla ganha vida

Sem Django.
"""
import re
from dataclasses import dataclass
from functools import lru_cache

from . import effects as E
from .reader import front_types, lines, subtypes

PHASE = 'phase'
ENTERS_SELF = 'enters_self'
ENTERS = 'enters'
CAST = 'cast'
DRAW = 'draw'
ATTACKS_SELF = 'attacks_self'
ATTACKS = 'attacks'
ATTACKED = 'attacked'
ATTACHED_ATTACKS = 'attached_attacks'
ATTACHED_DIES = 'attached_dies'
DIES_SELF = 'dies_self'
DIES = 'dies'
LEAVES_SELF = 'leaves_self'
GRAVE_SELF = 'grave_self'
GAIN_LIFE = 'gain_life'

YOU = 'you'
OPPONENTS = 'opponents'
EACH = 'each'

# Etapas do turno em que a mesa lembra gatilhos, na ordem (os nomes sao os de Game.current_phase)
PHASE_ORDER = ('untap', 'upkeep', 'draw', 'main1', 'combat_begin', 'combat_attackers', 'combat_blockers',
               'combat_damage', 'combat_end', 'main2', 'end', 'cleanup')
_PHASE_WORDS = {
    'upkeep': 'upkeep', 'draw step': 'draw', 'end step': 'end',
    'precombat main phase': 'main1', 'first main phase': 'main1',
    'postcombat main phase': 'main2', 'second main phase': 'main2',
}
_WHOSE = {
    'your': YOU, 'each': EACH, "each player's": EACH, 'the': EACH,
    "each opponent's": OPPONENTS, "each other player's": OPPONENTS,
}
_CARD_TYPES = ('creature', 'artifact', 'enchantment', 'land', 'planeswalker', 'battle', 'instant', 'sorcery')
_COLOR_WORDS = {'white': 'W', 'blue': 'U', 'black': 'B', 'red': 'R', 'green': 'G'}


@dataclass(frozen=True)
class Filter:
    """De que objeto a condicao fala: alternativas ("artifact or creature"), cada uma uma lista de palavras."""
    alternatives: tuple = ()   # ((palavra, ...), ...); vazio = qualquer objeto
    another: bool = False

    def allows(self, thing):
        """thing: {'types': ('Artifact', 'Creature'), 'subtypes': (...), 'is_token': bool, 'colors': 'WU',
        'legendary': bool}"""
        if not self.alternatives:
            return True
        return any(all(_word_allows(word, thing) for word in words) for words in self.alternatives)


def _word_allows(word, thing):
    types = [item.lower() for item in thing.get('types', ())]
    low = word.lower()
    if low == 'permanent':
        return 'instant' not in types and 'sorcery' not in types
    if low in _CARD_TYPES:
        return low in types
    if low.startswith('non') and low[3:] in _CARD_TYPES:
        return low[3:] not in types
    if low == 'token':
        return bool(thing.get('is_token'))
    if low == 'nontoken':
        return not thing.get('is_token')
    if low == 'legendary':
        return 'legendary' in types
    if low == 'historic':
        return 'legendary' in types or 'artifact' in types or 'Saga' in thing.get('subtypes', ())
    if low in _COLOR_WORDS:
        return _COLOR_WORDS[low] in (thing.get('colors') or '')
    if low == 'colorless':
        return not (thing.get('colors') or '')
    if low == 'multicolored':
        return len(thing.get('colors') or '') > 1
    # Subtipo ("Dragon", "Elf", "Equipment"), no singular
    return word in thing.get('subtypes', ())


_KNOWN_LOWER = set(_CARD_TYPES) | {'non' + item for item in _CARD_TYPES} | set(_COLOR_WORDS) | {
    'permanent', 'token', 'nontoken', 'legendary', 'historic', 'colorless', 'multicolored'}


def read_filter(phrase):
    """'nontoken creature', 'artifact or creature', 'Dragon' -> Filter; None se houver palavra desconhecida."""
    phrase = (phrase or '').strip()
    if not phrase or phrase in ('spell', 'spells'):
        return Filter()
    alternatives = []
    for chunk in re.split(r', or | or |, ', phrase):
        words = []
        for word in chunk.split():
            if word in ('a', 'an'):
                continue
            if word[0].isupper():
                words.append(word[:-1] if word.endswith('s') and len(word) > 3 and not word.endswith('ss') else word)
                continue
            single = word[:-1] if word.endswith('s') and word[:-1] in _KNOWN_LOWER else word
            if single not in _KNOWN_LOWER:
                return None
            words.append(single)
        if not words:
            return None
        alternatives.append(tuple(words))
    return Filter(alternatives=tuple(alternatives))


@dataclass(frozen=True)
class Trigger:
    index: int
    line: int
    event: str
    text: str                 # a linha como esta na carta (sem o lembrete entre parenteses)
    effect_text: str
    scope: str = YOU          # de quem e o acontecimento, visto de quem controla a permanente
    phase: str = ''           # PHASE: qual etapa
    filter: Filter = Filter()
    once: bool = False        # "one or more", "whenever you attack": uma vez por acontecimento
    check: bool = False       # ha uma condicao a mais que a mesa nao confere ("with power 4 or greater")
    effects: tuple = ()
    conditional: bool = False
    word: str = ''
    notes: tuple = ()         # avisos que o texto traz ("só uma vez por turno")

    @property
    def counters_only(self):
        """O efeito inteiro e por ou tirar marcador da propria permanente."""
        return bool(self.effects) and all(effect.kind == E.COUNTER for effect in self.effects)


_OBJECT = r"((?:[A-Za-z][A-Za-z'-]*)(?: [A-Za-z][A-Za-z'-]*){0,3}?(?:,? or (?:an? )?[A-Za-z][A-Za-z'-]*(?: [A-Za-z][A-Za-z'-]*)?)*)"
_WITH = r'( with [^,]+?)?'
_SELF_EVENTS = {
    'enters': ENTERS_SELF, 'enters the battlefield': ENTERS_SELF, 'attacks': ATTACKS_SELF, 'dies': DIES_SELF,
    'leaves the battlefield': LEAVES_SELF, 'is put into a graveyard from the battlefield': GRAVE_SELF,
    'blocks': None,
}
_SELF_EVENT = r'(%s)' % '|'.join(sorted((re.escape(key) for key in _SELF_EVENTS), key=len, reverse=True))

# (expressao da condicao, funcao que devolve lista de dicts com os campos do Trigger). A condicao
# vai do comeco da linha ate ", " (a virgula que separa do efeito).
_RULES = []


def _rule(pattern):
    def register(build):
        _RULES.append((re.compile('^' + pattern + ', '), build))
        return build
    return register


@_rule(r"At the beginning of (your|each|each player's|each opponent's|each other player's|the) "
       r"(upkeep|draw step|end step|precombat main phase|first main phase|postcombat main phase|second main phase)")
def _phase(match):
    return [{'event': PHASE, 'scope': _WHOSE[match.group(1)], 'phase': _PHASE_WORDS[match.group(2)]}]


@_rule(r'At the beginning of combat on your turn')
def _combat_mine(match):
    return [{'event': PHASE, 'scope': YOU, 'phase': 'combat_begin'}]


@_rule(r'At the beginning of each combat')
def _combat_each(match):
    return [{'event': PHASE, 'scope': EACH, 'phase': 'combat_begin'}]


@_rule(r"At the beginning of combat on each opponent's turn")
def _combat_theirs(match):
    return [{'event': PHASE, 'scope': OPPONENTS, 'phase': 'combat_begin'}]


@_rule(r'When(?:ever)? ~ %s(?: or %s)?' % (_SELF_EVENT, _SELF_EVENT))
def _self(match):
    found = []
    for key in (match.group(1), match.group(2)):
        event = _SELF_EVENTS.get(key) if key else None
        if event and event not in [item['event'] for item in found]:
            found.append({'event': event, 'scope': YOU})
    return found


@_rule(r'When ~ enters(?: the battlefield)? and at the beginning of your (upkeep|end step)')
def _enters_and_phase(match):
    return [{'event': ENTERS_SELF, 'scope': YOU}, {'event': PHASE, 'scope': YOU, 'phase': _PHASE_WORDS[match.group(1)]}]


def _object_rule(match, event, self_event, groups):
    """Regras de "outra permanente entra / morre / ataca": monta o filtro e o dono."""
    another, phrase, whose, qualifier = groups
    flt = read_filter(phrase)
    if flt is None:
        return []
    scope = {'you control': YOU, 'under your control': YOU, 'an opponent controls': OPPONENTS,
             "under an opponent's control": OPPONENTS}.get((whose or '').strip(), EACH)
    another = (another or '').strip().lower()
    flt = Filter(alternatives=flt.alternatives, another=another in ('another', 'one or more other'))
    return [{'event': event, 'scope': scope, 'filter': flt, 'once': another.startswith('one or more'),
             'check': bool(qualifier)}]


@_rule(r'Whenever (another |an? |one or more other |one or more )%s( you control| an opponent controls)?%s enters?'
       r"(?: the battlefield)?( under your control| under an opponent's control)?" % (_OBJECT, _WITH))
def _enters(match):
    another, phrase, whose, qualifier, under = match.groups()
    if whose and under:
        return []
    return _object_rule(match, ENTERS, ENTERS_SELF, (another, phrase, whose or under, qualifier))


@_rule(r'Whenever ~ or another %s( you control)?%s enters?(?: the battlefield)?( under your control)?' % (_OBJECT, _WITH))
def _enters_or_self(match):
    phrase, whose, qualifier, under = match.groups()
    others = _object_rule(match, ENTERS, ENTERS_SELF, ('another', phrase, whose or under, qualifier))
    if not others:
        return []
    return [{'event': ENTERS_SELF, 'scope': YOU}] + others


@_rule(r'Whenever (another |an? |one or more other |one or more )%s( you control| an opponent controls)?%s dies?' % (_OBJECT, _WITH))
def _dies(match):
    another, phrase, whose, qualifier = match.groups()
    return _object_rule(match, DIES, DIES_SELF, (another, phrase, whose, qualifier))


@_rule(r'Whenever ~ or another %s( you control)?%s dies' % (_OBJECT, _WITH))
def _dies_or_self(match):
    phrase, whose, qualifier = match.groups()
    others = _object_rule(match, DIES, DIES_SELF, ('another', phrase, whose, qualifier))
    if not others:
        return []
    return [{'event': DIES_SELF, 'scope': YOU}] + others


@_rule(r'Whenever (another |an? |one or more other |one or more )%s( you control| an opponent controls)?%s attacks?' % (_OBJECT, _WITH))
def _attacks(match):
    another, phrase, whose, qualifier = match.groups()
    return _object_rule(match, ATTACKS, ATTACKS_SELF, (another, phrase, whose, qualifier))


@_rule(r'Whenever you attack(?: with one or more creatures)?')
def _you_attack(match):
    return [{'event': ATTACKS, 'scope': YOU, 'filter': Filter(alternatives=(('creature',),)), 'once': True}]


@_rule(r'Whenever (?:a creature|one or more creatures) attacks? you(?: or a planeswalker you control)?')
def _attacked(match):
    return [{'event': ATTACKED, 'scope': YOU, 'once': 'one or more' in match.group(0)}]


@_rule(r'When(?:ever)? (?:equipped|enchanted|fortified) (?:creature|permanent) (attacks|dies)')
def _attached(match):
    return [{'event': ATTACHED_ATTACKS if match.group(1) == 'attacks' else ATTACHED_DIES, 'scope': YOU}]


@_rule(r'Whenever (you cast or copy|you cast|an opponent casts|a player casts) (?:an? )?(?:([A-Za-z][A-Za-z ,-]*?) )?spell%s' % _WITH)
def _cast(match):
    who, phrase, qualifier = match.groups()
    flt = read_filter(phrase)
    if flt is None:
        return []
    scope = YOU if who.startswith('you') else (OPPONENTS if who.startswith('an opponent') else EACH)
    return [{'event': CAST, 'scope': scope, 'filter': flt, 'check': bool(qualifier)}]


@_rule(r'Whenever (you draw|an opponent draws|a player draws) a card')
def _draw(match):
    who = match.group(1)
    scope = YOU if who.startswith('you') else (OPPONENTS if who.startswith('an opponent') else EACH)
    return [{'event': DRAW, 'scope': scope}]


@_rule(r'Whenever you gain life')
def _gain(match):
    return [{'event': GAIN_LIFE, 'scope': YOU}]


# "put a counter on it": so nestes acontecimentos "it" e com certeza a propria permanente
_IT_IS_SELF = (ENTERS_SELF, ATTACKS_SELF, PHASE, GAIN_LIFE, DRAW)
_REMINDER = re.compile(r'\s*\([^()]*\)')
# Gatilho que so existe com a carta FORA do campo (Bloodghast, Vengevine, Squee: "return this card
# from your graveyard"; suspender: "if this card is suspended"). No campo ele nao acontece, entao
# nao vira lembrete. "This card" e como o texto atual chama a carta fora do campo; os gatilhos de
# sair do campo podem falar dela ("When enchanted creature dies, return this card to its owner's
# hand") e os que dizem "also triggers if this card is in exile" valem nos dois lugares.
_OFF_FIELD = re.compile(r"\bthis card\b|~ from (?:your|a|its owner's) graveyard|\bif ~ is (?:in |suspended|exiled)", re.I)
_BOTH_PLACES = re.compile(r'\balso triggers\b', re.I)
_FROM_FIELD = (DIES_SELF, LEAVES_SELF, GRAVE_SELF, ATTACHED_DIES)
_NEVER_ON_FIELD = ('Instant', 'Sorcery')


@lru_cache(maxsize=4096)
def read_triggers(name, type_line, oracle_text):
    """Gatilhos da face que a mesa sabe acompanhar. Devolve tupla de Trigger."""
    found = []
    if any(kind in _NEVER_ON_FIELD for kind in front_types(type_line)):
        return ()   # magica instantanea ou feitico nao fica no campo: gatilho dela e de outra zona
    for line in lines(oracle_text, name):
        if line.chapters or line.gated or line.level:
            continue   # capitulo de Saga e do modulo de marcadores; nivel a mesa nao confere
        body = line.body
        if '"' in body.split(', ')[0]:
            continue
        for pattern, build in _RULES:
            match = pattern.match(body)
            if not match:
                continue
            effect_text = body[match.end():].strip()
            effect_text = effect_text[:1].upper() + effect_text[1:]
            off_field = bool(_OFF_FIELD.search(body)) and not _BOTH_PLACES.search(body)
            for fields in build(match):
                if off_field and fields['event'] not in _FROM_FIELD:
                    continue
                names_player = fields['event'] in (DRAW, CAST) or (fields['event'] == PHASE and fields.get('scope') != YOU)
                read = E.read(effect_text, it_is_self=fields['event'] in _IT_IS_SELF, that_player=names_player)
                found.append(Trigger(
                    index=len(found), line=line.index, text=_REMINDER.sub('', line.raw).strip(), effect_text=effect_text,
                    effects=tuple(read['effects']), conditional=read['conditional'], word=line.word,
                    notes=tuple(read['notes']), **fields))
            break
    return tuple(found)


def describe_thing(type_line, is_token=False, colors=''):
    """O objeto de um acontecimento, no formato que Filter.allows entende."""
    return {'types': front_types(type_line), 'subtypes': subtypes(type_line), 'is_token': bool(is_token),
            'colors': ''.join(color for color in 'WUBRG' if color in (colors or '').upper())}


def match(trigger, event, perm):
    """O acontecimento dispara o gatilho desta permanente?

    event  {'kind': ..., 'seat': de quem e o acontecimento, 'thing': describe_thing(...), 'id': objeto,
            'phase': etapa, 'active': assento da vez, 'defender': assento atacado, 'attached_to': {...}}
    perm   {'id', 'seat' (quem controla), 'host' (em que carta esta anexada, ou None)}
    Devolve True ou False.
    """
    kind = event['kind']
    mine = event.get('seat') == perm['seat']
    is_self = event.get('id') is not None and str(event.get('id')) == str(perm['id'])

    def scope_ok():
        return trigger.scope == EACH or (trigger.scope == YOU and mine) or (trigger.scope == OPPONENTS and not mine)

    if trigger.event == PHASE:
        if kind != PHASE or event.get('phase') != trigger.phase:
            return False
        my_turn = event.get('active') == perm['seat']
        return trigger.scope == EACH or (trigger.scope == YOU and my_turn) or (trigger.scope == OPPONENTS and not my_turn)
    if trigger.event in (ENTERS_SELF, ATTACKS_SELF, DIES_SELF, LEAVES_SELF, GRAVE_SELF):
        wanted = {ENTERS_SELF: 'enters', ATTACKS_SELF: 'attacks', DIES_SELF: 'dies', LEAVES_SELF: 'leaves',
                  GRAVE_SELF: 'leaves'}[trigger.event]
        if trigger.event == GRAVE_SELF and event.get('to') != 'graveyard':
            return False
        return kind == wanted and is_self
    if trigger.event in (ENTERS, DIES, ATTACKS):
        wanted = {ENTERS: 'enters', DIES: 'dies', ATTACKS: 'attacks'}[trigger.event]
        if kind != wanted or not scope_ok():
            return False
        if trigger.filter.another and is_self:
            return False
        return trigger.filter.allows(event.get('thing') or {})
    if trigger.event == CAST:
        return kind == 'cast' and scope_ok() and trigger.filter.allows(event.get('thing') or {})
    if trigger.event == DRAW:
        return kind == 'draw' and scope_ok()
    if trigger.event == GAIN_LIFE:
        return kind == 'gain_life' and mine
    if trigger.event == ATTACKED:
        return kind == 'attacks' and event.get('defender') == perm['seat']
    if trigger.event in (ATTACHED_ATTACKS, ATTACHED_DIES):
        wanted = 'attacks' if trigger.event == ATTACHED_ATTACKS else 'dies'
        return kind == wanted and perm.get('host') is not None and str(perm['host']) == str(event.get('id'))
    return False


__all__ = ['Trigger', 'Filter', 'read_triggers', 'read_filter', 'match', 'describe_thing', 'PHASE_ORDER',
           'PHASE', 'ENTERS_SELF', 'ENTERS', 'CAST', 'DRAW', 'ATTACKS_SELF', 'ATTACKS', 'ATTACKED',
           'ATTACHED_ATTACKS', 'ATTACHED_DIES', 'DIES_SELF', 'DIES', 'LEAVES_SELF', 'GRAVE_SELF', 'GAIN_LIFE',
           'YOU', 'OPPONENTS', 'EACH']
