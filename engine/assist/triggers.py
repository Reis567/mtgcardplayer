"""ASSISTENTES: habilidades desencadeadas lidas do texto Oracle, para os LEMBRETES de gatilho.

Este modulo nunca aplica nada: ele so diz "este gatilho e do tipo tal" (read_triggers) e
"este acontecimento da mesa dispara este gatilho" (match). Quem decide o que fazer e o jogador.

Um gatilho so e reconhecido quando a condicao INTEIRA (do "When / Whenever / At the beginning"
ate a primeira virgula) casa com um padrao conhecido. Condicao que a mesa nao consegue ver
("is dealt damage", "becomes the target", "tap a land for mana"...) nao vira lembrete.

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
    lose_life      um jogador perde vida
    hit_self / hit_attached / hit   dano de combate a um jogador: da propria criatura, da equipada
                   ou encantada, de uma criatura (filtro, de quem). Entre humanos a mesa nao sabe se
                   o dano passou: o lembrete nasce no ataque e pergunta ("conectou?"); contra o bot
                   o servidor sabe o resultado
    cast_self      a propria carta e conjurada ("When you cast this spell")
    discard        um jogador descarta (carta que vai da mao para o cemiterio)
    counters_self  marcador posto na propria permanente
    counters       marcador posto em uma permanente (filtro, de quem)
    tapped_self / untapped_self     a propria permanente e virada / desvirada a mao
    sacrifice      permanente levada do campo ao cemiterio por quem a controla (a mesa nao sabe se
                   foi sacrificio: o lembrete avisa)
`nth` (CAST e DRAW): "second spell each turn", "second card each turn", contando o que a mesa viu.

Sem Django.
"""
import re
from dataclasses import dataclass, replace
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
LOSE_LIFE = 'lose_life'
HIT_SELF = 'hit_self'
HIT_ATTACHED = 'hit_attached'
HIT = 'hit'
CAST_SELF = 'cast_self'
DISCARD = 'discard'
COUNTERS_SELF = 'counters_self'
COUNTERS = 'counters'
TAPPED_SELF = 'tapped_self'
UNTAPPED_SELF = 'untapped_self'
SACRIFICE = 'sacrifice'
LEAVES = 'leaves'          # outra permanente sai do campo
GRAVE = 'grave'            # outra permanente vai do campo para o cemiterio (artefato, terreno...)
CREATED = 'created'        # um jogador cria ficha
HIT_ME = 'hit_me'          # criatura causa dano de combate a quem controla a permanente
GRAVE_OUT = 'grave_out'    # carta sai do cemiterio de um jogador
SEARCH = 'search'          # um jogador procura na propria biblioteca
LEVELED = 'leveled'        # a propria Classe chegou ao nivel `nth` (marcador 'level')
HIT_EVENTS = (HIT_SELF, HIT_ATTACHED, HIT, HIT_ME)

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
    if low == 'commander':
        return bool(thing.get('commander'))
    if low == 'historic':
        return 'legendary' in types or 'artifact' in types or 'Saga' in thing.get('subtypes', ())
    if low in _COLOR_WORDS:
        return _COLOR_WORDS[low] in (thing.get('colors') or '')
    if low == 'colorless':
        return not (thing.get('colors') or '')
    if low == 'multicolored':
        return len(thing.get('colors') or '') > 1
    if word.startswith('non-') and word[4:5].isupper():      # "non-Gnome creature"
        return word[4:] not in thing.get('subtypes', ())
    # Subtipo ("Dragon", "Elf", "Equipment"), no singular
    return word in thing.get('subtypes', ())


_KNOWN_LOWER = set(_CARD_TYPES) | {'non' + item for item in _CARD_TYPES} | set(_COLOR_WORDS) | {
    'permanent', 'commander', 'token', 'nontoken', 'legendary', 'historic', 'colorless', 'multicolored'}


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
            if word.startswith('non-') and word[4:5].isupper():
                words.append(word)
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
    nth: int = 0              # CAST e DRAW: "second spell each turn" = 2
    counter: str = ''         # COUNTERS_SELF e COUNTERS: de que marcador a condicao fala ('' = qualquer)
    modes: tuple = ()         # "Choose one \u2014": ((texto do modo, leitura de effects.read), ...)
    versus: str = ''          # HIT: 'opponents' = o jogador que leva o dano e oponente de quem controla
    first: bool = False       # CAST: "their first noncreature spell each turn": um lembrete por jogador por turno
    zone: str = ''            # CAST e ENTERS: de onde a carta tem de ter saido ('hand')
    level: int = 0            # so existe com a Classe neste nivel ou acima
    unpaid: bool = False      # a unica condicao do efeito e "unless that player pays": o jogador diz se pagou
    beyond: bool = False      # DRAW: menos a primeira compra da etapa de compra de quem compra

    @property
    def needs_host(self):
        """Tudo o que o efeito faz e na criatura equipada ou encantada: sem ela, o gatilho nao faz nada."""
        return bool(self.effects) and all(effect.word == 'host' for effect in self.effects)

    @property
    def counters_only(self):
        """O efeito inteiro e por ou tirar marcador da propria permanente."""
        return bool(self.effects) and all(effect.kind == E.COUNTER for effect in self.effects)


_OBJECT = r"((?:[A-Za-z][A-Za-z'-]*)(?: [A-Za-z][A-Za-z'-]*){0,3}?(?:,? or (?:an? )?[A-Za-z][A-Za-z'-]*(?: [A-Za-z][A-Za-z'-]*)?)*)"
_WITH = r'( with(?:out)? [^,]+?| of the chosen type)?'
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


@_rule(r'Whenever ~ enters or deals combat damage to %s' % r'(?:a player|an opponent)')
def _enters_or_hits(match):
    return [{'event': ENTERS_SELF, 'scope': YOU}, {'event': HIT_SELF, 'scope': YOU}]


@_rule(r'Whenever ~ attacks or becomes the target of a spell')
def _attacks_or_target(match):
    return [{'event': ATTACKS_SELF, 'scope': YOU, 'note': 'também dispara quando vira alvo de mágica: isso a mesa não vê'}]


@_rule(r'Whenever ~ attacks for the first time each turn')
def _attacks_first(match):
    return [{'event': ATTACKS_SELF, 'scope': YOU, 'note': 'só no primeiro ataque do turno'}]


@_rule(r'When(?:ever)? ~ dies or is put into exile from the battlefield')
def _dies_or_exiled(match):
    return [{'event': LEAVES_SELF, 'scope': YOU, 'check': True, 'note': 'só se morreu ou foi exilada'}]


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


_OTHERS = r'(another |an? |one or more other |one or more )%s( you control| an opponent controls)?%s'


@_rule(r"Whenever " + _OTHERS % (_OBJECT, _WITH) + r" (?:is|are) put into (?:a|an opponent's|your) graveyard from the battlefield")
def _grave(match):
    another, phrase, whose, qualifier = match.groups()
    if not whose and 'into a graveyard' not in match.group(0):
        whose = ' you control' if 'into your' in match.group(0) else ' an opponent controls'
    return _object_rule(match, GRAVE, GRAVE_SELF, (another, phrase, whose, qualifier))


@_rule(r'Whenever ~ dies or another %s( you control)?%s is put into a graveyard from the battlefield' % (_OBJECT, _WITH))
def _grave_or_self(match):
    phrase, whose, qualifier = match.groups()
    others = _object_rule(match, GRAVE, GRAVE_SELF, ('another', phrase, whose, qualifier))
    return [{'event': DIES_SELF, 'scope': YOU}] + others if others else []


@_rule(r'Whenever ' + _OTHERS % (_OBJECT, _WITH) + r' leaves? the battlefield( without dying)?')
def _leaves(match):
    another, phrase, whose, qualifier, alive = match.groups()
    found = _object_rule(match, LEAVES, LEAVES_SELF, (another, phrase, whose, qualifier))
    if found and alive:
        found[0].update(check=True, note='só se não morreu')
    return found


@_rule(r'Whenever ' + _OTHERS % (_OBJECT, _WITH) + r' enters or (dies|attacks)')
def _enters_or(match):
    another, phrase, whose, qualifier, also = match.groups()
    groups = (another, phrase, whose, qualifier)
    return _object_rule(match, ENTERS, ENTERS_SELF, groups) + (
        _object_rule(match, DIES, DIES_SELF, groups) if also == 'dies' else _object_rule(match, ATTACKS, ATTACKS_SELF, groups))


@_rule(r'Whenever ' + _OTHERS % (_OBJECT, _WITH) + r' enters?(?: the battlefield)? (tapped|untapped)')
def _enters_tapped(match):
    another, phrase, whose, qualifier, how = match.groups()
    found = _object_rule(match, ENTERS, ENTERS_SELF, (another, phrase, whose, qualifier))
    if found:
        found[0].update(check=True, note='só se entrou %s' % ('virada' if how == 'tapped' else 'desvirada'))
    return found


@_rule(r'Whenever your commander enters or attacks')
def _commander(match):
    mine = Filter(alternatives=(('commander',),))
    return [{'event': ENTERS, 'scope': YOU, 'filter': mine}, {'event': ATTACKS, 'scope': YOU, 'filter': mine}]


@_rule(r'Whenever (?:a |an )?(.+?) you control of the chosen type (enters or attacks|enters|attacks)')
def _chosen_type(match):
    words = match.group(1).split(' ', 1)
    another = words[0] == 'another'
    flt = read_filter(words[1] if another and len(words) > 1 else match.group(1))
    if flt is None:
        return []
    flt = Filter(alternatives=flt.alternatives, another=another)
    return [{'event': event, 'scope': YOU, 'filter': flt, 'check': True, 'note': 'só se for do tipo escolhido'}
            for event, word in ((ENTERS, 'enters'), (ATTACKS, 'attacks')) if word in match.group(2)]


@_rule(r'Whenever you (create or sacrifice|create) (a|one or more) (creature |artifact )?tokens?')
def _created(match):
    also, many, kind = match.groups()
    flt = Filter(alternatives=((kind.strip(), 'token'),) if kind else (('token',),))
    found = [{'event': CREATED, 'scope': YOU, 'filter': flt, 'once': many != 'a'}]
    if also != 'create':
        found.append({'event': SACRIFICE, 'scope': YOU, 'filter': flt, 'check': True, 'note': 'só se foi sacrifício'})
    return found


@_rule(r'Whenever (one or more )?(creature |land |artifact )?cards? leaves? your graveyard')
def _grave_out(match):
    kind = (match.group(2) or '').strip()
    return [{'event': GRAVE_OUT, 'scope': YOU, 'once': bool(match.group(1)),
             'filter': Filter(alternatives=((kind,),)) if kind else Filter()}]


@_rule(r'Whenever (an opponent|a player) searches their library')
def _searches(match):
    return [{'event': SEARCH, 'scope': _who(match.group(1)), 'once': True, 'note': 'só se foi mesmo uma busca'}]


@_rule(r'Whenever (you play|an opponent plays|a player plays) a land')
def _plays_land(match):
    return [{'event': ENTERS, 'scope': _who(match.group(1)), 'zone': 'hand', 'filter': Filter(alternatives=(('land',),))}]


@_rule(r'When ~ becomes level (\d+)')
def _leveled(match):
    return [{'event': LEVELED, 'scope': YOU, 'nth': int(match.group(1))}]


@_rule(r'Whenever (a creature|one or more creatures) deals? combat damage to you')
def _hit_me(match):
    return [{'event': HIT_ME, 'scope': EACH, 'once': match.group(1) != 'a creature'}]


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


@_rule(r'Whenever (another player|a player) attacks with (?:two|three|five) or more creatures')
def _someone_attacks_many(match):
    return [{'event': ATTACKS, 'scope': OPPONENTS if match.group(1).startswith('another') else EACH, 'once': True, 'check': True,
             'filter': Filter(alternatives=(('creature',),)), 'note': 'só se atacou com essa quantidade de criaturas'}]


@_rule(r'Whenever an opponent attacks you with two or more creatures, draws their second card each turn, or casts their second spell each turn')
def _trouble(match):
    return _attacks_me_many(match) + [{'event': DRAW, 'scope': OPPONENTS, 'nth': 2}, {'event': CAST, 'scope': OPPONENTS, 'nth': 2}]


@_rule(r'Whenever you attack a player')
def _attack_a_player(match):
    return [{'event': ATTACKS, 'scope': YOU, 'once': True, 'filter': Filter(alternatives=(('creature',),)),
             'note': 'dispara uma vez para cada jogador atacado'}]


@_rule(r'Whenever an opponent attacks you with (?:two|three) or more creatures')
def _attacks_me_many(match):
    return [{'event': ATTACKED, 'scope': YOU, 'once': True, 'check': True, 'note': 'só se atacou com essa quantidade de criaturas'}]


@_rule(r'Whenever you attack with one or more (non-[A-Z][a-z]+ creatures|[A-Z][a-z]+)')
def _you_attack_kind(match):
    flt = read_filter(match.group(1))
    return [] if flt is None else [{'event': ATTACKS, 'scope': YOU, 'filter': flt, 'once': True}]


@_rule(r'Whenever you cast a spell from exile')
def _cast_from_exile(match):
    return [{'event': CAST, 'scope': YOU, 'zone': 'exile'}]


@_rule(r'When you play another land')
def _another_land(match):
    return [{'event': ENTERS, 'scope': YOU, 'zone': 'hand', 'filter': Filter(alternatives=(('land',),), another=True)}]


@_rule(r'Whenever you attack(?: with one or more creatures)?')
def _you_attack(match):
    return [{'event': ATTACKS, 'scope': YOU, 'filter': Filter(alternatives=(('creature',),)), 'once': True}]


@_rule(r'Whenever (?:a creature|one or more creatures) attacks? you(?: or a planeswalker you control)?')
def _attacked(match):
    return [{'event': ATTACKED, 'scope': YOU, 'once': 'one or more' in match.group(0)}]


@_rule(r'When (?:equipped|enchanted) (?:creature|permanent) dies or is put into exile')
def _attached_gone(match):
    return [{'event': ATTACHED_DIES, 'scope': YOU, 'note': 'também dispara se ela for exilada: isso a mesa não vê aqui'}]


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


_FIRST_WORDS = r'(?:([A-Za-z][A-Za-z ,-]*?) )?'


@_rule(r'Whenever (you cast|an opponent casts|a player casts) (?:your|their) first %sspell each turn' % _FIRST_WORDS)
def _cast_first(match):
    who, phrase = match.groups()
    flt = read_filter(phrase)
    return [] if flt is None else [{'event': CAST, 'scope': _who(who), 'filter': flt, 'first': True, 'note': 'confira se é mesmo a primeira do turno'}]


@_rule(r'Whenever (you cast|an opponent casts|a player casts) (?:an? )?%sspell from (?:your|their) hand' % _FIRST_WORDS)
def _cast_from_hand(match):
    who, phrase = match.groups()
    flt = read_filter(phrase)
    return [] if flt is None else [{'event': CAST, 'scope': _who(who), 'filter': flt, 'zone': 'hand'}]


@_rule(r'Whenever an opponent draws a card except the first one they draw in each of their draw steps')
def _draw_beyond(match):
    return [{'event': DRAW, 'scope': OPPONENTS, 'beyond': True}]


@_rule(r'Whenever (you draw|an opponent draws|a player draws) a card')
def _draw(match):
    who = match.group(1)
    scope = YOU if who.startswith('you') else (OPPONENTS if who.startswith('an opponent') else EACH)
    return [{'event': DRAW, 'scope': scope}]


@_rule(r'Whenever you gain life')
def _gain(match):
    return [{'event': GAIN_LIFE, 'scope': YOU}]


def _who(words):
    return YOU if words.startswith('you') else (OPPONENTS if words.startswith('an opponent') else EACH)


@_rule(r'Whenever (you lose|an opponent loses|a player loses) life')
def _lose(match):
    return [{'event': LOSE_LIFE, 'scope': _who(match.group(1))}]


# ---- dano de combate a um jogador
_HIT_PLAYER = r'(?:a player|an opponent)(?: or (?:a )?planeswalker)?'


@_rule(r'Whenever ~ deals (?:combat )?damage to %s' % _HIT_PLAYER)
def _hit_self(match):
    return [{'event': HIT_SELF, 'scope': YOU}]


@_rule(r'Whenever (?:equipped|enchanted) creature deals (?:combat damage(?= *,)|(?:combat )?damage to (?:%s|a player or battle))' % _HIT_PLAYER)
def _hit_attached(match):
    found = {'event': HIT_ATTACHED, 'scope': YOU}
    if ' damage to ' not in match.group(0):
        found['note'] = 'também dispara com dano de combate em criatura: isso a mesa não vê'
    return [found]


@_rule(r'Whenever (another |an? |one or more other |one or more )%s you control( with [^,]+?)? deals? combat damage to %s' % (_OBJECT, _HIT_PLAYER))
def _hit(match):
    another, phrase, qualifier = match.groups()
    flt = read_filter(phrase)
    if flt is None:
        return []
    another = another.strip().lower()
    return [{'event': HIT, 'scope': YOU, 'once': another.startswith('one or more'), 'check': bool(qualifier),
             'filter': Filter(alternatives=flt.alternatives, another=another in ('another', 'one or more other'))}]


@_rule(r'Whenever a creature deals combat damage to one of your opponents')
def _hit_any(match):
    return [{'event': HIT, 'scope': EACH, 'filter': Filter(alternatives=(('creature',),)), 'versus': OPPONENTS}]


# ---- a propria magica, descarte, a segunda do turno
@_rule(r'When you cast (?:this spell|~)')
def _cast_self(match):
    return [{'event': CAST_SELF, 'scope': YOU}]


_NTH = {'second': 2, 'third': 3, 'fourth': 4, 'fifth': 5}


@_rule(r'Whenever (you cast|an opponent casts|a player casts) (?:your|their) (second|third|fourth|fifth) spell each turn')
def _cast_nth(match):
    return [{'event': CAST, 'scope': _who(match.group(1)), 'nth': _NTH[match.group(2)]}]


@_rule(r'Whenever (you draw|an opponent draws|a player draws) (?:your|their) (second|third|fourth|fifth) card each turn')
def _draw_nth(match):
    return [{'event': DRAW, 'scope': _who(match.group(1)), 'nth': _NTH[match.group(2)]}]


_DISCARDED = {
    'a card': (Filter(), False), 'one or more cards': (Filter(), True),
    'a land card': (Filter(alternatives=(('land',),)), False),
    'a creature card': (Filter(alternatives=(('creature',),)), False),
    'a noncreature, nonland card': (Filter(alternatives=(('noncreature', 'nonland'),)), False),
}


@_rule(r'Whenever (you discard|an opponent discards|a player discards) (%s)' % '|'.join(
    sorted((re.escape(key) for key in _DISCARDED), key=len, reverse=True)))
def _discard(match):
    flt, once = _DISCARDED[match.group(2)]
    return [{'event': DISCARD, 'scope': _who(match.group(1)), 'filter': flt, 'once': once}]


@_rule(r'Whenever you cycle or discard (a|another) card')
def _cycle_or_discard(match):
    return [{'event': DISCARD, 'scope': YOU}]


# ---- entra desvirada, marcadores, virar e desvirar, sacrificio
@_rule(r'When ~ enters untapped')
def _enters_untapped(match):
    return [{'event': ENTERS_SELF, 'scope': YOU, 'check': True, 'note': 'só se entrou desvirada'}]


_COUNTER_WORD = r"(\+1/\+1|-1/-1|[a-z]+)"


@_rule(r'Whenever (one or more|an?) %s counters? (?:is|are) put on ~' % _COUNTER_WORD)
def _counters_self(match):
    return [{'event': COUNTERS_SELF, 'scope': YOU, 'counter': match.group(2), 'once': match.group(1) == 'one or more'}]


@_rule(r'Whenever you put one or more %s counters on ~' % _COUNTER_WORD)
def _counters_self_by_you(match):
    return [{'event': COUNTERS_SELF, 'scope': YOU, 'counter': match.group(1), 'once': True}]


@_rule(r'Whenever one or more %s counters are put on (a|another) %s you control' % (_COUNTER_WORD, _OBJECT))
def _counters_any(match):
    found = _counters(match)
    return [dict(item, versus='any') for item in found]


@_rule(r'Whenever you put one or more counters on a permanent or player')
def _counters_all(match):
    return [{'event': COUNTERS, 'scope': EACH, 'once': True, 'note': 'marcador em jogador a mesa não acompanha aqui'}]


@_rule(r'Whenever you put one or more %s counters on (a|another) %s you control' % (_COUNTER_WORD, _OBJECT))
def _counters(match):
    counter, another, phrase = match.groups()
    flt = read_filter(phrase)
    if flt is None:
        return []
    return [{'event': COUNTERS, 'scope': YOU, 'counter': counter, 'once': True,
             'filter': Filter(alternatives=flt.alternatives, another=another == 'another')}]


@_rule(r'Whenever ~ becomes (tapped|untapped)')
def _tapped(match):
    return [{'event': TAPPED_SELF if match.group(1) == 'tapped' else UNTAPPED_SELF, 'scope': YOU}]


@_rule(r'Whenever (you sacrifice|an opponent sacrifices|a player sacrifices) (another |an? )%s' % _OBJECT)
def _sacrifice(match):
    who, another, phrase = match.groups()
    flt = read_filter(phrase)
    if flt is None:
        return []
    # a mesa ve a permanente ir do campo ao cemiterio pela mao de quem a controla; se foi sacrificio
    # (e nao destruicao ou dano) so o jogador sabe
    return [{'event': SACRIFICE, 'scope': _who(who), 'check': True, 'note': 'só se foi sacrifício',
             'filter': Filter(alternatives=flt.alternatives, another=another.strip() == 'another')}]


@_rule(r'Whenever you attack with (?:two|three) or more creatures')
def _you_attack_many(match):
    return [{'event': ATTACKS, 'scope': YOU, 'filter': Filter(alternatives=(('creature',),)), 'once': True,
             'check': True, 'note': 'só se atacou com essa quantidade de criaturas'}]


@_rule(r'At the beginning of each of your main phases')
def _every_main(match):
    return [{'event': PHASE, 'scope': YOU, 'phase': phase} for phase in ('main1', 'main2')]


@_rule(r'At the beginning of each of your (precombat|postcombat) main phases')
def _each_main(match):
    return [{'event': PHASE, 'scope': YOU, 'phase': 'main1' if match.group(1) == 'precombat' else 'main2'}]


# "put a counter on it": so nestes acontecimentos "it" e com certeza a propria permanente
_IT_IS_SELF = (ENTERS_SELF, ATTACKS_SELF, PHASE, GAIN_LIFE, DRAW, HIT_SELF, CAST_SELF, COUNTERS_SELF, TAPPED_SELF,
               UNTAPPED_SELF)
# acontecimentos de UMA carta que nao e esta: "it" / "that creature" no efeito e ela
_IT_IS_CARD = (ENTERS, ATTACKS, HIT, ATTACHED_ATTACKS, HIT_ATTACHED)
# acontecimentos com quantidade: "that much life", "that many cards"
_HAS_AMOUNT = (GAIN_LIFE, LOSE_LIFE, COUNTERS, COUNTERS_SELF)
# acontecimentos que tem um jogador: "that player" no efeito e ele (quem comprou, quem levou o dano...)
_NAMES_PLAYER = (SEARCH, DRAW, CAST, LOSE_LIFE, DISCARD) + HIT_EVENTS
_REMINDER = re.compile(r'\s*\([^()]*\)')
# Gatilho que so existe com a carta FORA do campo (Bloodghast, Vengevine, Squee: "return this card
# from your graveyard"; suspender: "if this card is suspended"). No campo ele nao acontece, entao
# nao vira lembrete. "This card" e como o texto atual chama a carta fora do campo; os gatilhos de
# sair do campo podem falar dela ("When enchanted creature dies, return this card to its owner's
# hand") e os que dizem "also triggers if this card is in exile" valem nos dois lugares.
_OFF_FIELD = re.compile(r"\bthis card\b|~ from (?:your|a|its owner's) graveyard|\bif ~ is (?:in |suspended|exiled)", re.I)
_BOTH_PLACES = re.compile(r'\balso triggers\b', re.I)
_FROM_FIELD = (DIES_SELF, LEAVES_SELF, GRAVE_SELF, ATTACHED_DIES)
_GONE = (DIES_SELF, LEAVES_SELF, GRAVE_SELF, CAST_SELF)
_NEVER_ON_FIELD = ('Instant', 'Sorcery')


# "When ~ enters and whenever an opponent draws...": dois gatilhos com o mesmo efeito
_TWO = re.compile(r'^When(?:ever)? (~ enters|~ attacks|you cast this spell) and (when(?:ever)? .+)$', re.S)
_TWO_FIRST = {'~ enters': ENTERS_SELF, '~ attacks': ATTACKS_SELF, 'you cast this spell': CAST_SELF}
_CLASS_LEVEL = re.compile(r'^(?:\{[^{}]+\})+: Level (\d+)$')


def _split_two(body):
    match = _TWO.match(body)
    if not match:
        return body, None
    return match.group(2)[:1].upper() + match.group(2)[1:], _TWO_FIRST[match.group(1)]


def _same_words(body):
    """A condicao com as palavras que as regras conhecem: "creatures your opponents control" = "an opponent controls"."""
    head, comma, rest = body.partition(', ')
    return re.sub(r' your opponents control\b', ' an opponent controls', head) + comma + rest


def read_triggers(name, type_line, oracle_text):
    """Gatilhos da face que a mesa sabe acompanhar. Devolve tupla de Trigger."""
    return tuple(item for item in _every(name, type_line, oracle_text, False) if not item.level)


def every_trigger(name, type_line, oracle_text):
    """read_triggers mais os que so existem com a Classe em certo nivel (Trigger.level: quem chama confere), lidos para
    quem joga: o efeito aceita tambem os formatos de effects._WIDE (tomar o controle, exilar o topo do outro...)."""
    return _every(name, type_line, oracle_text, True)


# "defending player" no efeito e quem levou o ataque: so estes acontecimentos sabem quem e
_ATTACK_EVENTS = (ATTACKS_SELF, ATTACKS, ATTACHED_ATTACKS)


def names_defender(trigger):
    return trigger.event in _ATTACK_EVENTS and 'defending player' in trigger.effect_text.lower()


def _known_defender(text):
    """"Defending player loses 1 life" -> "That player loses 1 life"."""
    return re.sub(r'\b([Dd])efending player', lambda m: 'That player' if m.group(1) == 'D' else 'that player', text)


@lru_cache(maxsize=8192)
def _every(name, type_line, oracle_text, wide):
    found = []
    if any(kind in _NEVER_ON_FIELD for kind in front_types(type_line)):
        return ()   # magica instantanea ou feitico nao fica no campo: gatilho dela e de outra zona
    every = lines(oracle_text, name)
    level = 0
    for place, line in enumerate(every):
        reached = _CLASS_LEVEL.match(line.text) if 'Class' in subtypes(type_line) else None
        if reached:
            level = int(reached.group(1))
            continue
        if line.chapters or line.level or (line.gated and not level):
            continue   # capitulo de Saga e do modulo de marcadores; carta de nivel a mesa nao confere
        body, also = _split_two(_same_words(line.body))
        if '"' in body.split(', ')[0]:
            continue
        for pattern, build in _RULES:
            match = pattern.match(body)
            if not match:
                continue
            effect_text = body[match.end():].strip()
            effect_text = effect_text[:1].upper() + effect_text[1:]
            off_field = bool(_OFF_FIELD.search(body)) and not _BOTH_PLACES.search(body)
            built = build(match)
            if also and built:
                built = [{'event': also, 'scope': YOU}] + built
            for fields in built:
                if off_field and fields['event'] not in _FROM_FIELD:
                    continue
                fields = dict(fields)
                note = fields.pop('note', None)
                fields['level'] = level
                names_player = fields['event'] in _NAMES_PLAYER or (fields['event'] == PHASE and fields.get('scope') != YOU)
                how = {'it_is_self': fields['event'] in _IT_IS_SELF, 'that_player': names_player,
                       'it_is_card': fields['event'] in _IT_IS_CARD and not fields.get('once'),
                       'just_gone': fields['event'] in (DIES_SELF, GRAVE_SELF),
                       'event_amount': fields['event'] in _HAS_AMOUNT}
                said = effect_text
                if wide:
                    if fields['event'] in _ATTACK_EVENTS and 'defending player' in effect_text.lower():
                        said, how['that_player'] = _known_defender(effect_text), True
                    if fields['event'] in HIT_EVENTS and not fields.get('once'):
                        how['event_amount'] = True      # "that much damage", "that many Treasure tokens"
                    how['that_player'] = int(how['that_player']) | 2
                read = E.read(said, **how)
                if names_player and fields.get('scope') != YOU and 'each other player' in effect_text.lower():
                    read = dict(read, effects=[], conditional=False)     # "other" e em relacao a quem fez, nao ao dono da carta
                if fields['event'] in (DIES_SELF, LEAVES_SELF, GRAVE_SELF):
                    # "for each +1/+1 counter on it": quantos ela tinha ao sair, que o lembrete guarda
                    read = dict(read, effects=[E.replace(effect, per='had:' + effect.per[8:]) if effect.per.startswith('counter:')
                                               else effect for effect in read['effects']])
                if fields['event'] in _GONE and any(E.needs_field(effect) for effect in read['effects']):
                    read = dict(read, effects=[], conditional=False)     # a carta ja nao esta no campo quando dispara
                modes = E.read_modes(said, [item.text for item in every[place + 1:]], **how)      # os modos leem "that player" como o efeito
                found.append(Trigger(
                    index=len(found), line=line.index, text=_REMINDER.sub('', line.raw).strip(), effect_text=effect_text,
                    effects=tuple(read['effects']), conditional=read['conditional'], unpaid=bool(read.get('unpaid')), word=line.word, modes=modes,
                    notes=tuple(read['notes']) + ((note,) if note else ()), **fields))
            break
    return tuple(found)


def describe_thing(type_line, is_token=False, colors='', commander=False):
    """O objeto de um acontecimento, no formato que Filter.allows entende."""
    return {'types': front_types(type_line), 'subtypes': subtypes(type_line), 'is_token': bool(is_token), 'commander': bool(commander),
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
        if trigger.filter.another and is_self or trigger.zone and trigger.zone != event.get('from'):
            return False
        return trigger.filter.allows(event.get('thing') or {})
    if trigger.event in (LEAVES, GRAVE, CREATED, GRAVE_OUT):
        wanted = {LEAVES: 'leaves', GRAVE: 'leaves', CREATED: 'enters', GRAVE_OUT: 'grave_out'}[trigger.event]
        if kind != wanted or not scope_ok() or trigger.filter.another and is_self:
            return False
        if trigger.event == GRAVE and event.get('to') != 'graveyard' or trigger.event == CREATED and not event.get('made'):
            return False
        return trigger.filter.allows(event.get('thing') or {})
    if trigger.event == HIT_ME:
        return kind == 'hit' and event.get('defender') == perm['seat']
    if trigger.event == SEARCH:
        return kind == 'search' and scope_ok()
    if trigger.event == LEVELED:
        return kind == 'counter' and is_self and event.get('counter') == 'level' and event.get('total') == trigger.nth

    def nth_ok():
        # "second spell each turn": so quando a mesa contou e esta e a segunda
        return not trigger.nth or int(event.get('first') or 0) <= trigger.nth <= int(event.get('last') or 0)

    if trigger.event == CAST:
        # a propria permanente sendo conjurada ainda nao esta no campo: o gatilho dela nao ve
        return (kind == 'cast' and not is_self and scope_ok() and nth_ok() and trigger.zone in ('', event.get('from'))
                and trigger.filter.allows(event.get('thing') or {}))
    if trigger.event == CAST_SELF:
        return kind == 'cast' and is_self
    if trigger.event == DRAW:
        return kind == 'draw' and scope_ok() and nth_ok() and not (trigger.beyond and event.get('usual'))
    if trigger.event == LOSE_LIFE:
        return kind == 'lose_life' and scope_ok()
    if trigger.event == DISCARD:
        return kind == 'discard' and scope_ok() and trigger.filter.allows(event.get('thing') or {})
    if trigger.event == HIT_SELF:
        return kind == 'hit' and is_self
    if trigger.event == HIT_ATTACHED:
        return kind == 'hit' and perm.get('host') is not None and str(perm['host']) == str(event.get('id'))
    if trigger.event == HIT:
        if kind != 'hit' or not scope_ok() or (trigger.filter.another and is_self):
            return False
        if trigger.versus == OPPONENTS and event.get('defender') == perm['seat']:
            return False
        return trigger.filter.allows(event.get('thing') or {})
    if trigger.event in (COUNTERS_SELF, COUNTERS):
        if kind != 'counter' or (trigger.counter and trigger.counter != event.get('counter')):
            return False
        if trigger.event == COUNTERS_SELF:
            return is_self
        if trigger.versus == 'any':
            return mine and not (trigger.filter.another and is_self) and trigger.filter.allows(event.get('thing') or {})
        if trigger.scope == EACH:
            return event.get('by') == perm['seat']
        # "you put ... on a creature you control": quem pos e quem controla sao o dono do gatilho
        return (mine and event.get('by') == perm['seat'] and not (trigger.filter.another and is_self)
                and trigger.filter.allows(event.get('thing') or {}))
    if trigger.event in (TAPPED_SELF, UNTAPPED_SELF):
        return kind == ('tapped' if trigger.event == TAPPED_SELF else 'untapped') and is_self
    if trigger.event == SACRIFICE:
        if kind != 'leaves' or event.get('to') != 'graveyard' or event.get('by') != event.get('seat'):
            return False
        return scope_ok() and not (trigger.filter.another and is_self) and trigger.filter.allows(event.get('thing') or {})
    if trigger.event == GAIN_LIFE:
        return kind == 'gain_life' and mine
    if trigger.event == ATTACKED:
        return kind == 'attacks' and event.get('defender') == perm['seat']
    if trigger.event in (ATTACHED_ATTACKS, ATTACHED_DIES):
        wanted = 'attacks' if trigger.event == ATTACHED_ATTACKS else 'dies'
        return kind == wanted and perm.get('host') is not None and str(perm['host']) == str(event.get('id'))
    return False


__all__ = ['every_trigger', 'names_defender', 'LEAVES', 'GRAVE', 'CREATED', 'HIT_ME', 'GRAVE_OUT', 'SEARCH', 'LEVELED', 'Trigger', 'Filter', 'read_triggers', 'read_filter', 'match', 'describe_thing', 'PHASE_ORDER',
           'PHASE', 'ENTERS_SELF', 'ENTERS', 'CAST', 'DRAW', 'ATTACKS_SELF', 'ATTACKS', 'ATTACKED',
           'ATTACHED_ATTACKS', 'ATTACHED_DIES', 'DIES_SELF', 'DIES', 'LEAVES_SELF', 'GRAVE_SELF', 'GAIN_LIFE',
           'LOSE_LIFE', 'HIT_SELF', 'HIT_ATTACHED', 'HIT', 'HIT_EVENTS', 'CAST_SELF', 'DISCARD', 'COUNTERS_SELF',
           'COUNTERS', 'TAPPED_SELF', 'UNTAPPED_SELF', 'SACRIFICE', 'YOU', 'OPPONENTS', 'EACH']
