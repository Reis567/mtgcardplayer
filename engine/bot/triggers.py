"""BOT: os gatilhos das permanentes dos bots.

O bot aplica sozinho o gatilho de uma permanente DELE quando as duas metades sao certas:

    o acontecimento   e reconhecido pela condicao inteira da linha (engine.assist.triggers.read_triggers,
                      o mesmo leitor dos lembretes da mesa) e e algo que a mesa enxerga: etapa do turno,
                      permanente que entra ou sai, criatura que morre ou ataca, magica conjurada, carta
                      comprada, vida ganha. Dano de combate a um jogador e "e causado dano a ~" a mesa nao
                      ve, mas o combate do bot ve (fight.settle): essas condicoes sao lidas aqui;
    o efeito          e lido INTEIRO pelos padroes de cards.py (parse_sentences) e aplicado pelo mesmo
                      aplicador das magicas (effects.Applier), com as escolhas vindas do cerebro do nivel.

Qualquer duvida (frase a mais, condicao que a mesa nao confere, "it" que nao se sabe quem e) e o
gatilho NAO e aplicado: sai uma linha no registro, em nome do bot, dizendo qual gatilho de qual carta
ficou para o humano aplicar. Aplicar errado e pior do que nao aplicar.

Como os acontecimentos sao percebidos: um retrato da mesa antes (Watch) comparado com a mesa depois
(quem entrou, quem saiu e para onde, quantas compras, quem ganhou vida), mais os acontecimentos que so
quem fez a jogada conhece (etapa, magica conjurada, ataque, dano de combate). Assim o gatilho vale
para qualquer jeito de a coisa acontecer (carta jogada, ficha criada, criatura reanimada, morte no
combate ou por remocao), sem um aviso em cada efeito.

Laco (gatilho que dispara gatilho): no maximo MAX_ROUNDS rodadas por acontecimento, MAX_PER_TRIGGER
vezes o mesmo gatilho da mesma permanente por turno e MAX_PER_TURN gatilhos por turno na partida.

Pausa: com os bots pausados nada e aplicado. O gatilho resolvido dentro da jogada de um humano
(`inner`) volta junto com o desfazer dele, como as outras jogadas do bot fora da vez.
"""
import logging
import re
import threading
import time
from dataclasses import dataclass, replace
from functools import lru_cache

from engine.assist import triggers as T
from engine.assist.reader import front_types, lines as oracle_lines

from . import cards as C
from . import common, families, motors, phrases, repeats, wider
from . import seats as S
from .view import bot_state

log = logging.getLogger('engine.bot')

MAX_ROUNDS = 6           # rodadas de "gatilho que dispara gatilho" por acontecimento
MAX_PER_TRIGGER = 12     # vezes que o mesmo gatilho da mesma permanente resolve num turno
MAX_PER_TURN = 60        # gatilhos resolvidos num turno, na partida toda
STALE_SECONDS = 20.0     # retrato esquecido aberto (erro no meio de uma jogada): nao vale mais

# Acontecimentos que so o combate do bot enxerga (nomes proprios; o resto vem de engine.assist.triggers)
COMBAT_DAMAGE = 'combat_damage'            # a propria criatura causa dano de combate a um jogador
COMBAT_DAMAGE_ANY = 'combat_damage_any'    # uma criatura que o bot controla causa
COMBAT_DAMAGE_HOST = 'combat_damage_host'  # a criatura equipada / encantada causa
DEALT_DAMAGE = 'dealt_damage'              # e causado dano a propria criatura (so o de combate e visto)
ATTACKS_ALONE = 'attacks_alone'            # "whenever a creature you control attacks alone"
ATTACKS_MANY = 'attacks_many'              # "whenever you attack with two or more creatures" (Trigger.nth = quantas)
ATTACKS_SELF_MANY = 'attacks_self_many'    # "whenever ~ and at least two other creatures attack"
TAPPED_SELF = 'tapped_self'                # "whenever ~ becomes tapped" (terreno fica de fora: o Auto-Pay ja cobra)
BLOCKED = 'blocked'                        # "whenever ~ becomes blocked"
BLOCKS = 'blocks'                          # "whenever ~ blocks"
UNTAPPED = 'untapped'                      # "whenever ~ becomes untapped"
CURSED = 'cursed'                          # "whenever enchanted player is attacked"
TAPPED = 'tapped'                          # "whenever a Dwarf you control becomes tapped"
TARGETED, TARGETED_MINE, TARGETED_OPP = 'targeted', 'targeted_mine', 'targeted_opp'      # "whenever ~ becomes the target of..."
UNBLOCKED = 'unblocked'                    # "whenever ~ attacks and isn't blocked"
ATTACKS_SELF_ALONE = 'attacks_self_alone'  # "whenever ~ attacks alone"
MONSTROUS = 'monstrous'                    # "when ~ becomes monstrous"
# avisos de quem fez a acao (shout), que valem para quem controla a permanente
SHOUTS = {'crime': 'cometeu um crime', 'cycle': 'reciclou', 'scry': 'olhou o topo', 'surveil': 'vigiou', 'tempted': 'foi tentado pelo Anel'}
_OWN_EVENTS = (TARGETED, TARGETED_MINE, TARGETED_OPP, UNBLOCKED, ATTACKS_SELF_ALONE, MONSTROUS, 'scry surveil', *SHOUTS, COMBAT_DAMAGE, COMBAT_DAMAGE_ANY, COMBAT_DAMAGE_HOST, DEALT_DAMAGE, ATTACKS_ALONE, ATTACKS_MANY, ATTACKS_SELF_MANY,
               TAPPED_SELF, TAPPED, CURSED, BLOCKED, BLOCKS, UNTAPPED)
_OWN_RULES = (
    (re.compile(r'^Whenever ~ deals (?:combat )?damage to (?:a player|an opponent), '), COMBAT_DAMAGE, False),
    (re.compile(r'^Whenever a creature you control deals combat damage to (?:a player|an opponent), '),
     COMBAT_DAMAGE_ANY, False),
    (re.compile(r'^Whenever one or more creatures you control deal combat damage to (?:a player|an opponent|one or more players), '),
     COMBAT_DAMAGE_ANY, True),
    (re.compile(r'^Whenever (?:equipped|enchanted) creature deals combat damage to (?:a player|an opponent), '),
     COMBAT_DAMAGE_HOST, False),
    (re.compile(r'^Whenever ~ is dealt damage, '), DEALT_DAMAGE, False),
    (re.compile(r'^Whenever enchanted player is attacked, '), CURSED, True),
    (re.compile(r"^(?:If ~ hasn't been exerted this turn, y|Y)ou may (?=exert (?:~|it) as it attacks\. When you do, )"), T.ATTACKS_SELF, False),
    (re.compile(r'^Whenever a creature you control attacks alone, '), ATTACKS_ALONE, False),
    (re.compile(r'^Whenever ~ attacks (?:an opponent|a player), '), T.ATTACKS_SELF, False),
    (re.compile(r'^Whenever ~ becomes tapped, '), TAPPED_SELF, False),
    (re.compile(r'^Whenever ~ becomes blocked, '), BLOCKED, True),
    (re.compile(r'^Whenever ~ blocks, '), BLOCKS, True),
    (re.compile(r'^Whenever ~ blocks or becomes blocked, '), BLOCKED + BLOCKS, True),
    (re.compile(r'^Whenever ~ becomes untapped, '), UNTAPPED, False),
    (re.compile(r'^Whenever ~ blocks an? creature, (?!.*\b(?:that creature|the blocked creature)\b)'), BLOCKS, True),
    (re.compile(r'^Whenever ~ becomes blocked by an? creature, (?!.*\bthat creature\b)'), BLOCKED, True),
    (re.compile(r'^When ~ blocks, '), BLOCKS, True),
    (re.compile(r"^Whenever ~ attacks and isn't blocked, "), UNBLOCKED, False),
    (re.compile(r'^Whenever ~ attacks alone, '), ATTACKS_SELF_ALONE, False),
    (re.compile(r'^Whenever you cast a spell that targets ~, '), TARGETED_MINE, False),
    (re.compile(r'^Whenever ~ becomes the target of a spell or ability you control for the first time each turn, '), TARGETED_MINE, False),
    (re.compile(r'^When(?:ever)? ~ becomes the target of a spell(?: or ability)? an opponent controls, '), TARGETED_OPP, False),
    (re.compile(r'^When(?:ever)? ~ becomes the target of a spell(?: or ability)?, '), TARGETED, False),
    (re.compile(r'^When ~ becomes monstrous, '), MONSTROUS, False),
    (re.compile(r'^Whenever you commit a crime, '), 'crime', True),
    (re.compile(r'^Whenever (?:you|a player) cycles? (?:a|another) card, '), 'cycle', False),
    (re.compile(r'^Whenever you scry, '), 'scry', True),
    (re.compile(r'^Whenever you surveil, '), 'surveil', True),
    (re.compile(r'^Whenever you scry or surveil, '), 'scry surveil', True),
    (re.compile(r'^When(?:ever)? the Ring tempts you, '), 'tempted', True),
    (re.compile(r'^Whenever an? (?!creature an opponent)[^,]+? you control becomes tapped, '), TAPPED, False),
    (re.compile(r'^Whenever you attack with (?P<n>two|three|four|five) or more creatures, '), ATTACKS_MANY, True),
    (re.compile(r'^Whenever ~ and at least (?P<n>two) other creatures attack, '), ATTACKS_SELF_MANY, False),
)
# Os acontecimentos de engine.assist.triggers que este modulo sabe perceber. Nome novo que a frente dos
# assistentes acrescentar fica de fora ate ser tratado aqui (nunca e aplicado por engano).
_KNOWN_EVENTS = frozenset([
    T.PHASE, T.ENTERS_SELF, T.ENTERS, T.CAST, T.DRAW, T.ATTACKS_SELF, T.ATTACKS, T.ATTACKED, T.ATTACHED_ATTACKS,
    T.ATTACHED_DIES, T.DIES_SELF, T.DIES, T.LEAVES_SELF, T.GRAVE_SELF, T.GAIN_LIFE, T.LOSE_LIFE, T.DISCARD, T.COUNTERS_SELF, T.COUNTERS,
    T.SACRIFICE, T.LEAVES, T.GRAVE, T.GRAVE_OUT, T.LEVELED, T.CREATED, T.HIT_SELF, T.HIT_ATTACHED, T.HIT, T.HIT_ME])
# "put a +1/+1 counter on it": nestes acontecimentos "it" e a propria permanente...
_IT_SELF = frozenset([TARGETED, TARGETED_MINE, TARGETED_OPP, UNBLOCKED, ATTACKS_SELF_ALONE, MONSTROUS, T.LEVELED, *SHOUTS, 'scry surveil', T.ENTERS_SELF, T.ATTACKS_SELF, T.PHASE, T.GAIN_LIFE, T.DRAW, T.COUNTERS_SELF, T.HIT_SELF, COMBAT_DAMAGE, DEALT_DAMAGE, ATTACKS_SELF_MANY, TAPPED_SELF, BLOCKED, BLOCKS, BLOCKED + BLOCKS, UNTAPPED])
# ...e nestes e a carta do acontecimento (a que entrou, a que atacou, a que causou o dano)
_IT_SUBJECT = frozenset([T.ENTERS, T.ATTACKS, T.CREATED, T.COUNTERS, T.HIT, T.ATTACHED_ATTACKS, T.HIT_ATTACHED, COMBAT_DAMAGE_ANY, COMBAT_DAMAGE_HOST, ATTACKS_ALONE, TAPPED])
_ASKS_GRAVES = re.compile(r'\bcards? leaves? your graveyard')
_PLAIN_ETB = re.compile(r'^When ~ enters(?: the battlefield)?, ')
# A parte da condicao que read_triggers marca como "a mesa nao confere" e o bot confere pela carta do acontecimento
_QUALIFIER = re.compile(r' with (power|toughness|mana value) (\d+) or (greater|less)(?: enters?| attacks?)?$')
_QUALIFIER_WORD = re.compile(r' with (?:(flying)|an? (\+1/\+1) counter on it) (?:enters|attacks)$')

PHASE_REASON = {'upkeep': 'manutenção', 'draw': 'etapa de compra', 'main1': 'fase principal',
                'combat_begin': 'início do combate', 'main2': 'segunda fase principal', 'end': 'etapa final'}


@dataclass(frozen=True)
class Ready:
    """Um gatilho de uma face, com o efeito ja lido (ou o motivo de nao ter sido)."""
    trigger: object           # engine.assist.triggers.Trigger (os proprios daqui usam a mesma classe)
    effects: tuple = ()       # cards.Effect; vazio = o bot nao aplica
    optional: bool = False    # "you may": o cerebro decide
    it: str = ''              # '' | 'self' | 'subject': em quem cai o "put a counter on it"
    plain_etb: bool = False   # "When ~ enters, ...": na carta conjurada quem aplica e turn.entered
    why: str = ''             # por que nao aplica (vazio quando aplica)
    turn_limit: int = 0       # "This ability triggers only once each turn" -> 1
    first: bool = False       # "attacks for the first time each turn": so na primeira vez (o dobro, se algo o dobra)
    qualifier: tuple = ()     # ('power', 4, 'greater'): condicao sobre a carta que entrou / atacou
    part: str = ''            # as frases do fim que nao foram lidas e que o bot perde (wider.main_part)


def _own_triggers(name, type_line, text, taken):
    """Gatilhos de dano de combate / dano recebido, que o leitor dos lembretes nao acompanha."""
    found = []
    if any(kind in ('Instant', 'Sorcery') for kind in front_types(type_line)):
        return found
    is_land = 'Land' in front_types(type_line)
    for line in oracle_lines(text, name):
        if line.index in taken or line.chapters or line.gated or line.level:
            continue
        body = line.body
        if '"' in body.split(', ')[0]:
            continue
        for pattern, event, once in _OWN_RULES:
            match = pattern.match(body)
            if not match or is_land and event == TAPPED_SELF:
                continue
            effect_text = body[match.end():].strip()
            found.append(T.Trigger(
                index=1000 + len(found), line=line.index, event=event, text=re.sub(r'\s*\([^()]*\)', '', line.raw).strip(),
                effect_text=effect_text[:1].upper() + effect_text[1:], scope=T.YOU, once=once, word=line.word,
                nth=(C.number(match.group('n')) + (event == ATTACKS_SELF_MANY)) if 'n' in pattern.groupindex else 0))
            break
    return found


def _qualifier(trigger):
    """A condicao a mais da linha ("with power 4 or greater"), se for uma que o bot confere; None se nao der."""
    if trigger.event == T.SACRIFICE:
        # O leitor marca "so se foi sacrificio"; o retrato ja sabe (event['by']). Sacrificio de pessoa ele nao ve
        return ('sacrificed',)
    if trigger.event not in (T.ENTERS, T.ATTACKS, T.CAST):
        return None
    condition = re.sub(r'\s*\([^()]*\)', '', trigger.text).split(', ')[0]
    if re.search(r' of the chosen type(?: enters| attacks| enters or attacks)?$', condition) and ' with ' not in condition:
        return ('type',)
    found = _QUALIFIER.search(condition)
    if condition.count(' with ') != 1:
        return None
    if found:
        return (found.group(1), int(found.group(2)), found.group(3)) if trigger.event != T.CAST or found.group(1) == 'mana value' else None
    found = _QUALIFIER_WORD.search(condition)
    if found and trigger.event != T.CAST:
        return ('has', 'flying') if found.group(1) else ('counter', found.group(2))
    return None


# O que cada acontecimento oferece ao texto do efeito (phrases.context)
_HAS_PLAYER = frozenset([T.DRAW, T.CAST, T.LOSE_LIFE, T.DISCARD, T.HIT_SELF, T.HIT_ATTACHED, T.HIT, COMBAT_DAMAGE, COMBAT_DAMAGE_ANY, COMBAT_DAMAGE_HOST])
# ...e de quem e a carta do acontecimento ("its controller"; "that player" quando ela e de um oponente)
_HAS_CONTROLLER = frozenset([T.DIES, T.ENTERS, T.GRAVE, T.LEAVES, T.SACRIFICE, T.CREATED])
_HAS_AMOUNT = frozenset([T.GAIN_LIFE, T.LOSE_LIFE, T.HIT_SELF, T.HIT_ATTACHED, COMBAT_DAMAGE, COMBAT_DAMAGE_HOST, DEALT_DAMAGE])
_HAS_DEFENDER = frozenset([UNBLOCKED, ATTACKS_SELF_ALONE, T.ATTACKS_SELF, T.ATTACKS, T.ATTACHED_ATTACKS, ATTACKS_ALONE, ATTACKS_SELF_MANY])
_GONE_SELF = frozenset([T.DIES_SELF, T.GRAVE_SELF, T.LEAVES_SELF])
# Mana que se perde quando a etapa acaba: so vale gerar nos gatilhos das fases principais e do que acontece nelas
_MANA_TIMES = frozenset([T.ENTERS_SELF, T.ENTERS, T.CAST, T.SACRIFICE])
_NEEDS_SELF = frozenset(['mark', 'boost', 'counters', 'untap', 'tap', 'double', 'explore', 'connive', 'transform', 'fight', 'adapt', 'clone'])


_EXERT = re.compile(r'^exert (?:~|it) as it attacks\. When you do, ', re.I)
# "for each opponent, create a 1/1 white Human creature token that's tapped and attacking that player..."
_EACH_FOE = re.compile(r"^for each opponent, create an? (?!X)(.+? token)( that's tapped and attacking that (?:player|opponent)(?: or a planeswalker they control)?)$", re.I)


def _attacking(effects, how):
    """As fichas destes efeitos entram viradas e atacando -> (efeitos, achou alguma?)."""
    out, found = [], False
    for effect in effects:
        if effect.kind == 'tokens':
            effect, found = replace(effect, token={**effect.token, 'attacking': how, 'tapped': True}), True
        elif effect.kind == 'cheat':
            effect, found = replace(effect, kind='charge', tapped=True), True
        elif effect.kind in ('counted', 'group', 'extra') and effect.riders:
            riders, inside = _attacking(effect.riders, how)
            effect, found = replace(effect, riders=riders), found or inside
        out.append(effect)
    return out, found


def _read_effect(trigger):
    """(efeitos, opcional, em quem cai o "it", motivo de nao aplicar, limite por turno, condicao a mais)."""
    from .effects import Applier
    qualifier = ()
    if trigger.check:
        qualifier = _qualifier(trigger)
        if qualifier is None:
            return (), False, '', 'a condição tem uma parte que a mesa não confere', 0, ()
    event = trigger.event
    subject = 'self' if event in _IT_SELF or event in _GONE_SELF else 'other' if event in _IT_SUBJECT and not trigger.once else ''
    each_other = event == T.PHASE and trigger.scope != T.YOU
    text = repeats.first_time(trigger)[1]
    if event == T.ENTERS:
        text = motors.IF_CAST.sub('', text)
    text = re.sub(r'\bReturn that creature to your hand at', "Return it to its owner's hand at", text)
    exert = _EXERT.match(text)
    each_foe = bool(_EACH_FOE.match(text))
    text = _EACH_FOE.sub(r'Create X \1s\2, where X is the number of opponents you have', _EXERT.sub('', text))
    text = text[:1].upper() + text[1:]
    text, joins = families.smooth_trigger(text, event_card=event in _IT_SUBJECT and not trigger.once,
                                          attacking=event in (T.ATTACKS_SELF, T.ATTACKS, ATTACKS_MANY))
    told = phrases.tell(text, modes=[mode[0] for mode in trigger.modes], subject=subject,
                        player=event in _HAS_PLAYER and not trigger.once or each_other or event in _HAS_CONTROLLER and trigger.scope != T.YOU and not trigger.once,
                        controller=event in _HAS_CONTROLLER and not trigger.once, defending=event in _HAS_DEFENDER and not trigger.once,
                        amount=event in _HAS_AMOUNT and not trigger.once, gone=event in _GONE_SELF,
                        that=event in _IT_SUBJECT and not trigger.once, spell=event == T.CAST and not trigger.once)
    effects = told.effects
    if joins:
        effects, found = _attacking(effects, 'each' if each_foe else True)
        if not found:
            return (), told.optional, '', 'efeito que o bot não lê inteiro', 0, ()
    if not effects:
        return (), told.optional, '', 'efeito que o bot não lê inteiro', 0, ()
    if exert:
        effects = [C.Effect('exert', optional=True)] + [replace(effect, optional=True) for effect in effects]
    if any(getattr(Applier, 'do_' + effect.kind, None) is None and not effect.cost for effect in _flat(effects)):
        return (), told.optional, '', 'efeito que o bot lê, mas não aplica num gatilho', 0, ()
    it = subject if told.uses else ''
    if it == 'other':
        it = 'subject'
        if any(effect.kind == 'shuffle_self' for effect in _flat(effects)):
            return (), told.optional, '', 'o efeito mexe em duas cartas diferentes', 0, ()
    if event in _GONE_SELF and any(effect.kind in _NEEDS_SELF and effect.on == 'self' and not effect.about for effect in _flat(effects)):
        return (), told.optional, '', 'o efeito cai numa carta que já saiu do campo', 0, ()
    if any(effect.kind == 'mana' for effect in _flat(effects)) and event not in _MANA_TIMES \
            and not (event == T.PHASE and trigger.phase in ('main1', 'main2')):
        return (), told.optional, '', 'mana que se perde fora das fases principais', 0, ()
    return tuple(effects), told.optional or bool(exert), it, '', told.limit, qualifier


def _flat(effects):
    for effect in effects:
        yield effect
        yield from _flat(effect.riders)
        for mode in effect.modes:
            yield from _flat(mode)


def _modes_below(rows, line):
    """Os modos ("• ...") que vem logo abaixo da linha do gatilho, no formato de Trigger.modes."""
    found = []
    for raw in rows[line + 1:]:
        if not raw.strip().startswith('\u2022'):
            break
        found.append((re.sub(r'\s*\([^()]*\)', '', raw).strip(),))
    return tuple(found)


@lru_cache(maxsize=4096)
def read(name, type_line, text):
    """Os gatilhos de uma face que o bot acompanha: tupla de Ready."""
    text = phrases.spell_out(text)
    try:
        reader = T.every_trigger if ': Level ' in (text or '') else T.read_triggers      # Classe: Trigger.level e conferido em resolve
        known = [trigger for trigger in reader(name, type_line, text) if trigger.event in _KNOWN_EVENTS]
    except Exception:
        log.exception('falha ao ler os gatilhos de %s', name)
        known = []
    own = _own_triggers(name, type_line, text, {trigger.line for trigger in known if trigger.event not in T.HIT_EVENTS and not (
        trigger.check and trigger.event == T.ATTACKS and re.search(r'\byou attack with (?:two|three)', trigger.text))})
    taken = {trigger.line for trigger in own}
    known = [trigger for trigger in known if trigger.line not in taken]
    found = []
    rows = (text or '').split('\n')
    for trigger in known + own:
        if trigger.effect_text.endswith('\u2014') and not trigger.modes:
            trigger = replace(trigger, modes=_modes_below(rows, trigger.line))
        effects, optional, it, why, turn_limit, qualifier = _read_effect(trigger)
        part = ''
        if not effects and why == 'efeito que o bot não lê inteiro':
            from . import wider
            main = wider.main_part(trigger, _read_effect)
            if main is not None:                # faz a parte principal; o extra que nao foi lido o bot perde
                (effects, optional, it, why, turn_limit, qualifier), part = main
        cleaned = C.clean_text(trigger.text, name)
        plain = trigger.event == T.ENTERS_SELF and bool(cleaned and _PLAIN_ETB.match(cleaned[0]))
        found.append(Ready(trigger=trigger, effects=effects, optional=optional, it=it, plain_etb=plain, why=why,
                           turn_limit=turn_limit or int('for the first time each turn, ' in trigger.text and trigger.event == TARGETED_MINE),
                           qualifier=qualifier, part=part, first=repeats.first_time(trigger)[0]))
    return tuple(found)


def applied_lines(name, type_line, text):
    """Linhas (como estao na carta) cujos gatilhos o bot aplica sozinho. Para quem avalia a carta."""
    return tuple(dict.fromkeys(ready.trigger.text for ready in read(name, type_line, text) if ready.effects))


@lru_cache(maxsize=4096)
def host_gifts(name, type_line, text):
    """Soma do que rendem os gatilhos de quem veste esta carta e que o bot aplica sozinho."""
    if 'nchanted creature' not in (text or '') and 'quipped creature' not in (text or ''):
        return 0.0
    total = 0.0
    for ready in read(name, type_line, text):
        if ready.effects and re.match(r'^Whenever (?:enchanted|equipped) creature (?:deals|attacks)', ready.trigger.text):
            total += 1.6 if 'deals' in ready.trigger.text[:40] else 1.2
    return total


@lru_cache(maxsize=4096)
def _automatic(name, type_line, text):
    by_line = {}
    for ready in read(name, type_line, text):
        by_line.setdefault(ready.trigger.text, []).append(bool(ready.effects) and not ready.part)
        # Gatilho de escolha com todos os modos lidos: as linhas "\u2022 ..." tambem sao aplicadas
        if len(ready.effects) == 1 and ready.effects[0].kind == 'modal' and len(ready.effects[0].modes) == len(ready.trigger.modes):
            for mode in ready.trigger.modes:
                by_line.setdefault('\u2022 ' + mode[0].lstrip('\u2022 '), []).append(True)
    # Habilidade ativada de escolha: idem, quando todos os modos dela foram lidos
    rows = [phrases.plain_line(line) for line in C.clean_text(text, name)]
    for ability in C.bot_abilities(name, type_line, text):
        if len(ability.effects) != 1 or ability.effects[0].kind != 'modal':
            continue
        for place, line in enumerate(rows):
            if line.endswith(ability.text.strip()) and ability.cost_text and line.startswith(ability.cost_text) or ability.text[:10] in line and ': Choose ' in line:
                below = []
                for other in rows[place + 1:]:
                    if not other.startswith('\u2022'):
                        break
                    below.append(other)
                if len(below) == len(ability.effects[0].modes):
                    for other in below:
                        by_line.setdefault(other, []).append(True)
    return frozenset(line for raw, applied in by_line.items() if all(applied) for line in map(phrases.plain_line, C.clean_text(raw, name)))


def still_unread(info):
    """As linhas de info.unread que o bot NAO aplica mesmo: sem as dos gatilhos que ele resolve sozinho (senao
    a tela mandaria o humano aplicar a mao o que o bot tambem vai aplicar)."""
    if not info.unread or not info.is_permanent:
        return list(info.unread)
    done = _automatic(info.name, info.type_line, info.text)
    from .gadgets import handled
    return [line for line in info.unread if line not in done and not handled(line)]


# O que a carta PODE fazer e o bot simplesmente nao usa: ninguem precisa fazer nada na mesa
_COST_HEAD = re.compile(r"^(?:(?:\{[^}]+\})+|[+\u2212-]?\d+|[+\u2212-]?X|\{[^}]+\}[^:\"]*|(?:Sacrifice|Discard|Pay|Tap|Untap|Exile|Remove|Return|Put|Reveal|Mill|Collect evidence|Waterbend|Exert)\b[^:\"]*): ")
_CHOICE = re.compile(
    r"^(?:You may (?!have\b)|(?:During|Once during|Once each) (?:each of )?(?:your turns?|turn)\b[^.]*\byou may |(?:When|Whenever|At) [^\"]*?, (?:if [^,]+, )?you may (?!have\b)"
    r"|(?:If|As long as) [^.]*, you may |Activate |Partner\b|Level up\b|Spend this mana |This ability costs |Any player may activate |Choose (?:one|two)|\u2022 "
    r"|(?:Sorcery|Instant|Creature) (?:spells|cards) you |~ can't be countered|Ward\b|Prowess$|Equip\b|Fortify\b|Enlist$|Exert\b|Warp\b|Station$|Craft\b|Saddle\b|Specialize\b"
    r"|Look at the top card of your library any time"
    r"|Doctor's companion$|Choose a Background$|~ can be your commander\.?$|Squad \{|~ escapes with |Compleated$|When ~ is turned face up, "
    r"|~ enters with .+ for each time it was kicked\.?$|When ~ enters, if (?:it|he|she|they|~) was kicked, )", re.I)


def for_person(info):
    """O que da carta fica mesmo para uma pessoa aplicar: efeito obrigatorio que a mesa nao faz. Habilidade que o bot
    podia ativar e nao ativa, e "you may" que ele nao usa, ficam de fora: nao ha nada a fazer."""
    left = []
    partly = {phrases.plain_line(line) for ready in read(info.name, info.type_line, info.text) if ready.part
              for line in C.clean_text(ready.trigger.text, info.name)}
    for line in still_unread(info):
        plain = phrases.plain_line(line)
        if line in partly or plain in partly:
            continue                            # o bot faz a parte principal sozinho; o extra que ele perde nao e de ninguem aplicar
        if _COST_HEAD.match(plain) or _CHOICE.match(plain) and ' unless ' not in plain:
            continue
        left.append(line)
    return left


# ---------------------------------------------------------------- retrato da mesa
_FIELD_COLUMNS = ('id', 'controller_id', 'owner_id', 'card_id', 'is_token', 'is_face_down', 'is_transformed',
                  'token_name', 'token_type', 'token_abilities', 'token_colors', 'counters', 'is_tapped')
_local = threading.local()


def _open():
    found = getattr(_local, 'open', None)
    if found is None:
        found = _local.open = {}
    return found


class Watch:
    """O que a mesa tinha num instante: quem estava no campo, a vida de cada um e quantas compras houve."""

    def __init__(self, game_id):
        self.game_id = str(game_id)
        self.handled = set()      # permanentes cujo "When ~ enters" ja foi aplicado por quem as pos em campo
        self.sacked = set()       # permanentes que o dono sacrificou (effects.Applier.bury, custos de habilidade)
        self.dropped = []         # descartes: (assento, objeto da carta como view.Perm)
        self.shouts = []          # avisos de quem fez a acao (shout)
        self.take()

    def take(self):
        from django.db.models import Count
        from game.models import Game, GameAction, GameObject, GamePlayer
        self.at = time.monotonic()
        from .windows import waiting_card
        self.field = {str(row['id']): row for row in GameObject.objects.filter(
            game_id=self.game_id, zone='battlefield').values(*_FIELD_COLUMNS)}
        self.seat_of, self.life = {}, {}
        for player_id, seat, life in GamePlayer.objects.filter(game_id=self.game_id).values_list(
                'id', 'seat_position', 'life'):
            self.seat_of[player_id] = seat
            self.life[seat] = life
        self.draws = {player_id: total for player_id, total in GameAction.objects.filter(
            game_id=self.game_id, action_type='draw').values_list('player_id').annotate(total=Count('id'))}
        # cartas que saem do cemiterio: so interessa se alguma permanente pergunta
        self.graves = {}
        if any(_ASKS_GRAVES.search(text or '') for text in GameObject.objects.filter(game_id=self.game_id, zone='battlefield', card__oracle_text__contains='eave your graveyard').values_list(
                'card__oracle_text', flat=True)):
            self.graves = {str(key): (seat, kind, name) for key, seat, kind, name in GameObject.objects.filter(game_id=self.game_id, zone='graveyard').values_list(
                'id', 'owner__seat_position', 'card__type_line', 'card__name')}
        table, self.turn = Game.objects.filter(id=self.game_id).values_list('table_state', 'turn_number').first() or ({}, None)
        self.field.pop(waiting_card(table), None)       # conjurada, mas ainda sem resposta da mesa: nao entrou no campo
        links = (table or {}).get('attach')
        self.attach = dict(links) if isinstance(links, dict) else {}

    def diff(self):
        """Os acontecimentos entre o retrato guardado e agora. O retrato passa a ser o de agora."""
        from game.models import GameAction, GameObject
        from engine.assist import board
        old_graves, (shouts, self.shouts) = self.graves, (self.shouts, [])
        old_field, old_life, old_draws, old_attach = self.field, self.life, self.draws, self.attach
        sacked, self.sacked = self.sacked, set()
        dropped, self.dropped = self.dropped, []
        turn = self.turn                  # o que aconteceu desde o retrato e do turno dele
        self.take()
        events = list(shouts)
        if old_graves:
            events.extend({'kind': 'grave_out', 'seat': seat, 'id': key, 'name': name, 'thing': T.describe_thing(kind or '')}
                          for key, (seat, kind, name) in old_graves.items() if key not in self.graves)
        new_ids = [key for key in self.field if key not in old_field]
        gone_ids = [key for key in old_field if key not in self.field]
        objects = {}
        if new_ids or gone_ids:
            objects = {str(obj.id): obj for obj in GameObject.objects.filter(
                game_id=self.game_id, id__in=new_ids + gone_ids).select_related('card', 'controller')}
        for key in new_ids:
            obj = objects.get(key)
            if obj is None or obj.zone != 'battlefield':
                continue
            info = board.face(obj)
            events.append({'kind': 'enters', 'seat': self.seat_of.get(obj.controller_id), 'id': key,
                           'name': 'uma carta virada para baixo' if obj.is_face_down else info['name'],
                           'thing': board.thing(obj, info), 'made': bool(obj.is_token)})
        # Ficha que sai do campo deixa de existir: para onde ia (cemiterio ou mao) so o registro sabe
        vanished = [key for key in gone_ids if key not in objects]
        fates = {}
        if vanished:
            for data in GameAction.objects.filter(
                    game_id=self.game_id, action_type='zone_change', data__is_token=True).order_by(
                    '-timestamp').values_list('data', flat=True)[:len(vanished)]:
                if isinstance(data, dict):
                    fates.setdefault(data.get('card') or '', []).append(data.get('to') or '')
        for key in gone_ids:
            row = old_field[key]
            obj = objects.get(key)
            seat = self.seat_of.get(row['controller_id'])
            if obj is None:
                info = {'name': row['token_name'] or 'Ficha', 'type_line': row['token_type'] or '',
                        'text': row['token_abilities'] or '', 'image': '', 'loyalty': '',
                        'colors': row['token_colors'] or '', 'keywords': ''}
                left = fates.get(info['name']) or []
                to = left.pop() if left else ''
            else:
                obj.is_transformed = row['is_transformed']      # a face que estava para cima no campo (nao e gravado)
                info = board.face(obj)
                to = obj.zone
            if row['is_face_down']:
                what, name, gone = dict(board.FACE_DOWN_THING), 'uma carta virada para baixo', None
            else:
                what = T.describe_thing(info['type_line'], is_token=row['is_token'], colors=info['colors'])
                name, gone = info['name'], {'id': key, 'info': info, 'seat': seat}
            base = {'seat': seat, 'id': key, 'name': name, 'thing': what, 'to': to, 'gone': gone,
                    'counters': dict(row['counters'] or {}),
                    'children': [child for child, host in old_attach.items() if host == key]}
            events.append(dict(base, kind='leaves', by=seat if key in sacked else None))
            if to == 'graveyard' and 'creature' in [item.lower() for item in what['types']]:
                events.append(dict(base, kind='dies'))
        for player_id, total in self.draws.items():
            more = total - old_draws.get(player_id, 0)
            if more > 0 and player_id in self.seat_of:
                events.append({'kind': 'draw', 'seat': self.seat_of[player_id], 'count': more})
        for seat, life in self.life.items():
            if seat in old_life and life > old_life[seat]:
                events.append({'kind': 'gain_life', 'seat': seat, 'amount': life - old_life[seat]})
            elif seat in old_life and life < old_life[seat]:
                events.append({'kind': 'lose_life', 'seat': seat, 'amount': old_life[seat] - life})
        for seat, card in dropped:
            events.append({'kind': 'discard', 'seat': seat, 'id': card.id, 'name': card.name, 'thing': thing_of(card)})
        grown = [(key, row['counters'] or {}, (old_field[key] if key in old_field else {}).get('counters') or {})
                 for key, row in self.field.items() if row['counters'] and row['counters'] != (old_field.get(key) or {}).get('counters')]
        more = {key: {kind: _int(value) - _int(old.get(kind)) for kind, value in now.items() if _int(value) > _int(old.get(kind))}
                for key, now, old in grown}
        more = {key: kinds for key, kinds in more.items() if kinds}
        turned = [key for key, row in self.field.items() if row['is_tapped'] and key in old_field and not old_field[key]['is_tapped']]
        events.extend({'kind': UNTAPPED, 'seat': self.seat_of.get(row['controller_id']), 'id': key, 'name': ''} for key, row in self.field.items()
                      if not row['is_tapped'] and key in old_field and old_field[key]['is_tapped'])
        if turned:
            for obj in GameObject.objects.filter(game_id=self.game_id, id__in=turned).select_related('card', 'controller'):
                info = board.face(obj)
                events.append({'kind': TAPPED, 'seat': self.seat_of.get(obj.controller_id), 'id': str(obj.id), 'name': info['name'],
                               'thing': board.thing(obj, info)})
        if more:
            for obj in GameObject.objects.filter(game_id=self.game_id, id__in=list(more)).select_related('card', 'controller'):
                info, seat = board.face(obj), self.seat_of.get(obj.controller_id)
                for kind, amount in more[str(obj.id)].items():
                    # Quem pos: a mesa nao guarda; marcador que ajuda quase sempre e de quem controla, o que atrapalha nao conta
                    events.append({'kind': 'counter', 'seat': seat, 'id': str(obj.id), 'name': info['name'], 'thing': board.thing(obj, info),
                                   'counter': kind, 'count': min(amount, MAX_PER_TRIGGER), 'amount': amount,
                                   'total': _int((self.field[str(obj.id)]['counters'] or {}).get(kind)), 'by': None if kind.startswith('-') else seat})
        common.note(self.game_id, turn, events)
        return events


def open_watch(game_id):
    """Abre o retrato da partida para a jogada que vai comecar. Devolve o retrato, ou None se ja havia um
    aberto (jogada por dentro de outra: quem abriu primeiro e quem fecha). Sempre com close_watch num finally."""
    key = str(game_id)
    opened = _open()
    current = opened.get(key)
    if current is not None and time.monotonic() - current.at < STALE_SECONDS:
        return None
    try:
        watch = Watch(key)
    except Exception:
        log.exception('gatilhos: falha ao tirar o retrato da partida %s', key)
        opened.pop(key, None)
        return None
    opened[key] = watch
    return watch


def etb_done(game_id, object_id):
    """Quem pos esta permanente em campo ja aplicou o "When ~ enters" dela (effects.Applier.arrive,
    turn.play_land): o gatilho nao resolve de novo."""
    watch = _open().get(str(game_id))
    if watch is not None:
        watch.handled.add(str(object_id))


def etb_times(view, seat, card):
    """Quantas vezes o "When ~ enters" desta carta acontece (Panharmonicon, Elesh Norn, Yarok)."""
    return repeats.times(view, seat, card.id, {'kind': 'enters', 'seat': seat, 'id': card.id, 'thing': thing_of(card)})


def sacrificed(game_id, object_id):
    """O dono sacrificou esta permanente (custo ou efeito): vale para "whenever you sacrifice"."""
    watch = _open().get(str(game_id))
    if watch is not None:
        watch.sacked.add(str(object_id))


def shout(game_id, kind, seat, object_id=''):
    """Algo que so quem fez sabe (foi alvo, cometeu crime, reciclou, tentacao do Anel): entra no proximo diff."""
    watch = _open().get(str(game_id))
    if watch is not None:
        watch.shouts.append({'kind': kind, 'seat': seat, 'id': str(object_id or ''), 'name': ''})


_AIMS = frozenset(['remove', 'pump', 'boost', 'counters', 'mark', 'fight', 'protect', 'tap', 'untap', 'damage', 'steal', 'seize', 'slip', 'twice'])


def aimed(game_id, seat, effects, marks):
    """Uma magica ou habilidade do assento acabou de resolver: avisa quem foi alvo ("heroic") e o crime."""
    if not any(effect.kind in _AIMS and (effect.target is not None or effect.on == 'target') for effect in _flat(effects)):
        return
    hit = {str(item.get('id')): item.get('seat') for item in marks if item.get('id')}
    for key in hit:
        shout(game_id, TARGETED, seat, key)
    if any(owner is not None and owner != seat for owner in hit.values()):
        shout(game_id, 'crime', seat)


def discarded(game_id, seat, card):
    """O assento descartou esta carta (view.Perm): vale para "whenever you discard a card"."""
    watch = _open().get(str(game_id))
    if watch is not None:
        watch.dropped.append((seat, card))


def _int(value):
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def close_watch(watch):
    if watch is not None:
        opened = _open()
        if opened.get(watch.game_id) is watch:
            opened.pop(watch.game_id, None)


def flush(game_id, events=(), rng=None, inner=False, cast_ids=()):
    """Resolve os gatilhos do que aconteceu desde o ultimo retrato, mais os acontecimentos avisados.

    cast_ids: permanentes que o proprio bot acabou de conjurar (o "When ~ enters" delas e de turn.entered).
    Devolve quantos gatilhos foram aplicados. Nunca levanta erro: gatilho com problema fica no registro
    do servidor e a jogada segue."""
    try:
        return _flush(str(game_id), list(events), rng, inner, frozenset(str(item) for item in cast_ids))
    except Exception:
        log.exception('gatilhos: falha na partida %s', game_id)
        return 0


def clash(game_id, attackers, assign, inner=False):
    """Depois dos bloqueios: "whenever ~ becomes blocked" e "whenever ~ blocks" das criaturas dos bots. Mexe em `attackers` e `assign`."""
    try:
        _clash(game_id, attackers, assign, inner)
    except Exception:
        log.exception('gatilhos: falha nos bloqueios da partida %s', game_id)


def _clash(game_id, attackers, assign, inner):
    from game.models import Game, GameObject
    from .fight import unit_of
    from .view import read_table
    by_id = {unit.id: (unit, BLOCKED) for unit in attackers if assign.get(unit.id)}
    by_id.update({unit.id: (unit, BLOCKS) for group in assign.values() for unit in group})
    by_id.update({unit.id: (unit, UNBLOCKED) for unit in attackers if not assign.get(unit.id)})
    if not by_id:
        return
    loud = {str(item) for item, text in GameObject.objects.filter(game_id=game_id, id__in=list(by_id)).values_list('id', 'card__oracle_text')
            if text and re.search(r"^When(?:ever)? [^,\n]+ (?:blocks|becomes blocked|attacks and isn't blocked)(?: by)?(?: a creature)?, ", text, re.M)}
    events = [{'kind': kind, 'seat': unit.seat, 'id': key, 'name': unit.name} for key, (unit, kind) in by_id.items() if key in loud]
    if not events or not flush(game_id, events, inner=inner):
        return
    view = read_table(Game.objects.get(id=game_id))

    def again(unit):
        perm = view.perm(unit.id)
        if perm is None or not view.seats[unit.seat].is_bot:
            return None if perm is None else unit
        return unit_of(perm)
    attackers[:] = [unit for unit in map(again, attackers) if unit is not None]
    for key in list(assign):
        assign[key] = [unit for unit in map(again, assign[key]) if unit is not None]


def cast_now(game_id, event):
    """Resolve so os gatilhos de uma magica que o humano acabou de conjurar, sem olhar o que mais mudou na mesa
    (a carta que "entrou" ainda pode ser anulada): o resto e do flush que vem depois."""
    try:
        watch = _open().get(str(game_id))
        common.note(game_id, watch.turn if watch is not None else None, [event])
        return resolve(str(game_id), [event], inner=True)
    except Exception:
        log.exception('gatilhos: falha na partida %s', game_id)
        return 0


def _flush(key, pending, rng, inner, cast_ids):
    given = list(pending)
    watch = _open().get(key)
    if watch is None:
        watch = Watch(key)          # ninguem abriu retrato: valem so os avisados (e o que eles encadearem)
    else:
        pending = watch.diff() + pending
    common.note(key, watch.turn, given)
    total = 0
    for event in [event for event in pending if event['kind'] == T.PHASE and event.get('phase') in ('upkeep', 'end')]:
        extra = phase_duties(key, event, rng, inner)
        if extra:
            pending = pending + watch.diff()
            total += extra
    for round_number in range(MAX_ROUNDS):
        if not pending:
            break
        handled, watch.handled = frozenset(watch.handled), set()
        done = resolve(key, pending, rng, inner, handled | cast_ids if round_number == 0 else handled)
        total += done
        if not done:
            break
        pending = watch.diff()
    return total


def phase_duties(game_id, event, rng=None, inner=False):
    """O que nao e gatilho de permanente: efeitos guardados para esta etapa e a carta do monarca."""
    from game.models import Game, GamePlayer
    from .actor import Actor
    from .deeds import run_later
    table = Game.objects.filter(id=game_id).values_list('table_state', flat=True).first() or {}
    state = bot_state(table)
    seats = state.get('seats') or {}
    if not seats or state.get('paused'):
        return 0
    done = 0
    if any(isinstance(saved, dict) and saved.get('later') for saved in seats.values()):
        done += run_later(game_id, event['phase'], inner=inner, rng=rng)
    holder = (table.get('titles') or {}).get('monarch')
    if event['phase'] == 'end' and holder is not None and holder == event.get('active') and str(holder) in seats:
        gp = GamePlayer.objects.select_related('player').filter(game_id=game_id, seat_position=holder, is_alive=True).first()
        if gp is not None:
            actor = Actor(game_id, gp)
            (actor.inner if inner else actor.act)('draw_card', {})
            actor.say('%s é o monarca: comprou 1 carta' % actor.nick, 'manual', {'bot': True, 'seat': holder}, inner=inner)
            done += 1
    return done


# ---------------------------------------------------------------- quem dispara
def _own_match(trigger, event, perm):
    kind = event['kind']
    if trigger.event == DEALT_DAMAGE:
        return kind == DEALT_DAMAGE and str(event.get('id')) == perm['id']
    if trigger.event in (ATTACKS_ALONE, ATTACKS_MANY, ATTACKS_SELF_MANY):
        if kind != 'attacks' or event.get('seat') != perm['seat']:
            return False
        many = int(event.get('many') or 0)
        if trigger.event == ATTACKS_ALONE:
            return many == 1
        return many >= trigger.nth and (trigger.event == ATTACKS_MANY or str(event.get('id')) == perm['id'])
    if trigger.event == ATTACKS_SELF_ALONE:
        return kind == 'attacks' and str(event.get('id')) == perm['id'] and int(event.get('many') or 0) == 1
    if trigger.event in (TARGETED, TARGETED_MINE, TARGETED_OPP):
        return kind == TARGETED and str(event.get('id')) == perm['id'] and (
            trigger.event == TARGETED or (event.get('seat') == perm['seat']) == (trigger.event == TARGETED_MINE))
    if trigger.event in (UNBLOCKED, MONSTROUS):
        return kind == trigger.event and str(event.get('id')) == perm['id']
    if trigger.event in SHOUTS or trigger.event == 'scry surveil':
        return kind in SHOUTS and kind in trigger.event.split() and (event.get('seat') == perm['seat'] or 'a player cycles' in trigger.text)
    if trigger.event == CURSED:
        return kind == 'attacks' and event.get('defender') is not None and perm.get('cursed') == str(event.get('defender'))
    if trigger.event in (BLOCKED, BLOCKS, BLOCKED + BLOCKS):
        return kind in (BLOCKED, BLOCKS) and kind in trigger.event and str(event.get('id')) == perm['id']
    if trigger.event == UNTAPPED:
        return kind == UNTAPPED and str(event.get('id')) == perm['id']
    if trigger.event == TAPPED_SELF:
        return kind == TAPPED and str(event.get('id')) == perm['id']
    if trigger.event == TAPPED:
        return kind == TAPPED and event.get('seat') == perm['seat'] and motors.tap_passes(trigger, event)
    if kind != COMBAT_DAMAGE:
        return False
    if trigger.event == COMBAT_DAMAGE:
        return str(event.get('id')) == perm['id']
    if trigger.event == COMBAT_DAMAGE_ANY:
        return event.get('seat') == perm['seat']
    return perm.get('host') is not None and str(perm['host']) == str(event.get('id'))


def matches(ready, event, perm):
    trigger = ready.trigger
    if trigger.event in _OWN_EVENTS:
        return _own_match(trigger, event, perm)
    if event['kind'] in (COMBAT_DAMAGE, DEALT_DAMAGE, TAPPED, UNTAPPED, BLOCKED, BLOCKS, UNBLOCKED, TARGETED, MONSTROUS) or event['kind'] in SHOUTS:
        return False
    return T.match(trigger, event, perm)


def reason(trigger, event, perm, nick_of):
    """Por que o gatilho disparou, em portugues, para a linha do registro."""
    kind = event['kind']
    mine = event.get('seat') == perm['seat']
    who = '' if mine else '%s ' % nick_of(event.get('seat'))
    name = event.get('name') or ''
    is_self = str(event.get('id')) == perm['id']
    if kind == T.PHASE:
        label = PHASE_REASON.get(event.get('phase'), 'etapa')
        return label if event.get('active') == perm['seat'] else '%s de %s' % (label, nick_of(event.get('active')))
    if kind == 'enters':
        return 'entrou no campo' if is_self else 'entrou %s' % name
    if kind == 'dies':
        return 'morreu' if is_self else 'morreu %s' % name
    if kind == 'leaves':
        return 'saiu do campo' if is_self else 'saiu do campo %s' % name
    if kind == 'attacks':
        return 'atacou' if is_self else '%s atacou' % name
    if kind == 'cast':
        return '%sconjurou %s' % (who, name)
    if kind == 'draw':
        return '%scomprou carta' % who
    if kind == 'gain_life':
        return 'ganhou vida'
    if kind == COMBAT_DAMAGE:
        return 'dano de combate em %s' % nick_of(event.get('defender'))
    if kind == DEALT_DAMAGE:
        return 'recebeu dano'
    if kind in (BLOCKED, BLOCKS, UNTAPPED):
        return {BLOCKED: 'foi bloqueada', BLOCKS: 'bloqueou', UNTAPPED: 'desvirou'}[kind]
    if kind in SHOUTS:
        return SHOUTS[kind]
    if kind in (UNBLOCKED, TARGETED, MONSTROUS, 'grave_out'):
        return {UNBLOCKED: 'não foi bloqueada', TARGETED: 'foi alvo', MONSTROUS: 'ficou monstruosa', 'grave_out': 'saiu carta do cemitério'}[kind]
    if kind == TAPPED:
        return 'virou' if is_self else '%s virou' % name
    if kind == 'hit':
        return '%s causou dano em %s' % (name, nick_of(event.get('defender')))
    if kind == 'lose_life':
        return '%sperdeu vida' % who
    if kind == 'discard':
        return '%sdescartou %s' % (who, name)
    if kind == 'counter':
        return 'recebeu marcador' if is_self else '%s recebeu marcador' % name
    return 'gatilho'


def is_self_gone(ready, event, perm):
    return bool(event.get('gone')) and ready.trigger.event in _GONE_SELF and str(event.get('id')) == perm['id']


def _player_of(event, perm):
    """Quem e "that player" / "defending player" neste acontecimento."""
    if event['kind'] in ('hit', 'attacks', COMBAT_DAMAGE, UNBLOCKED):
        return event.get('defender')
    if event['kind'] == T.PHASE:
        return event.get('active')
    return event.get('seat')


def number_it(game, event, players):
    """Que magica ou compra do turno e esta ("your second spell each turn"): preenche first / last do acontecimento."""
    if 'last' in event or event.get('seat') not in players:
        return
    from game.models import GameAction
    rows = GameAction.objects.filter(game=game, player=players[event['seat']], turn_number=game.turn_number)
    if event['kind'] == 'draw':
        last = rows.filter(action_type='draw').count()
        first = last - max(1, int(event.get('count') or 1)) + 1
    else:
        first = last = rows.filter(action_type='cast_spell', data__autopay=True).count()
    event['first'], event['last'] = first, last


def resolve(game_id, events, rng=None, inner=False, cast_ids=frozenset()):
    """Aplica os gatilhos que estes acontecimentos disparam nas permanentes dos bots. Devolve quantos aplicou."""
    from game.models import Game
    from engine.assist import board
    from .actor import Actor
    from .brains import brain_for
    from .effects import Applier, fresh
    from realtime import pedidos          # PEDIDOS: antes do imposto (um importa o outro)
    from realtime.imposto import is_tax   # PEDIDOS

    game = Game.objects.filter(id=game_id).first()
    if game is None or game.status == 'finished' or not events:
        return 0
    state = bot_state(game.table_state)
    seat_states = state.get('seats') or {}
    if not seat_states or state.get('paused'):
        return 0
    players = {gp.seat_position: gp for gp in game.players.select_related('player').all()}
    bots = {seat for seat, gp in players.items() if str(seat) in seat_states and gp.is_alive}
    if not bots:
        return 0
    humans = any(str(seat) not in seat_states and gp.is_alive for seat, gp in players.items())

    def nick_of(seat):
        gp = players.get(seat)
        return gp.player.nickname if gp is not None else 'outro jogador'

    links = (game.table_state or {}).get('attach')
    links = links if isinstance(links, dict) else {}
    candidates = []
    for obj, info, seat in board.field(game, bots):
        candidates.append(({'id': str(obj.id), 'seat': seat, 'host': links.get(str(obj.id)),
                            'cursed': str(((seat_states.get(str(seat)) or {}).get('chosen') or {}).get(str(obj.id)) or '')}, info, False))
    for obj, info, seat in wider.climbers(game, bots):          # "return this card from your graveyard": o gatilho e da carta la
        candidates.append(({'id': str(obj.id), 'seat': seat, 'host': None, 'grave': True}, info, False))
    candidates.extend((perm, info, False) for perm, info in wider.extra_faces(state, (game.table_state or {}).get('titles'), bots))
    levels = {}
    hosted = {}
    seen_gone = set()
    for event in events:
        for child in event.get('children') or ():
            hosted[str(child)] = event.get('id')
        gone = event.get('gone')
        if gone and gone['seat'] in bots and gone['id'] not in seen_gone:
            seen_gone.add(gone['id'])
            candidates.append(({'id': str(gone['id']), 'seat': gone['seat'], 'host': None}, gone['info'], True))
    for perm, _, _ in candidates:
        if perm['host'] is None and perm['id'] in hosted:
            perm['host'] = hosted[perm['id']]       # o anexo se solta quando a criatura sai: vale o de antes

    table_now = []

    def qualifies(qualifier, event, perm):
        """A carta do acontecimento cumpre "with power N or greater"? (lida da mesa agora)"""
        if qualifier[0] == 'sacrificed':
            return True           # T.match ja exige que quem controla tenha sacrificado
        if qualifier[0] == 'type':
            chosen = ((seat_states.get(str(perm['seat'])) or {}).get('chosen') or {}).get(perm['id'])
            return bool(chosen) and str(chosen).lower() in [str(item).lower() for item in (event.get('thing') or {}).get('subtypes') or ()]
        if qualifier[0] == 'mana value':
            value = mana_value(game_id, event.get('id'))
            return value is not None and (value >= qualifier[1] if qualifier[2] == 'greater' else value <= qualifier[1])
        if not table_now:
            from .view import read_table
            table_now.append(read_table(game))
        subject = table_now[0].perm(event.get('id'))
        if subject is None or not subject.is_creature:
            return False
        if qualifier[0] == 'has':
            return bool(subject.has(qualifier[1]))
        if qualifier[0] == 'counter':
            return _int((subject.counters or {}).get(qualifier[1])) > 0
        if qualifier[0] in subject.unknown:
            return False
        value = subject.power if qualifier[0] == 'power' else subject.toughness
        return value >= qualifier[1] if qualifier[2] == 'greater' else value <= qualifier[1]

    # ---- o que dispara, na ordem dos acontecimentos
    charging = [str(event.get('id')) for event in events if event['kind'] == 'attacks']
    for event in events:
        if event['kind'] == 'attacks':
            event['many'] = len(charging)
    plan = []
    arrived = {str(event.get('id')) for event in events if event['kind'] == 'enters'}
    for perm, info, is_gone in candidates:
        readies = read(info['name'], info['type_line'], info['text'])
        if not readies:
            continue
        for ready in readies:
            if bool(perm.get('grave')) != wider.is_climb(ready):
                continue          # no cemiterio so vale o gatilho que traz a carta de volta; em campo, esse nao existe
            if ready.trigger.level > 1:
                if not levels:
                    levels.update({str(key): max(1, _int((value or {}).get('level'))) for key, value in game.game_objects.filter(zone='battlefield', id__in=[
                        item[0]['id'] for item in candidates if not str(item[0]['id']).startswith('initiative')]).values_list('id', 'counters')})
                if levels.get(perm['id'], 1) < ready.trigger.level:
                    continue
            hits = []
            for event in events:
                kind = event['kind']
                is_self = str(event.get('id')) == perm['id']
                if is_gone and not is_self and kind not in ('dies', 'leaves', 'hit', COMBAT_DAMAGE, DEALT_DAMAGE):
                    continue      # quem ja saiu so ve a propria saida, as mortes da mesma leva e o combate em que estava
                if kind == 'cast' and (is_self or perm['id'] in arrived):
                    continue      # "whenever you cast" so vale de quem ja estava no campo quando a magica foi conjurada
                if ready.plain_etb and kind == 'enters' and is_self and perm['id'] in cast_ids:
                    continue      # carta que o bot conjurou: o "When ~ enters" ja foi aplicado (ou avisado) por turn.entered
                if ready.trigger.nth and kind in ('cast', 'draw'):
                    number_it(game, event, players)
                if matches(ready, event, perm) and (not ready.qualifier or qualifies(ready.qualifier, event, perm)):
                    hits.append(event)
            if not hits:
                continue
            if ready.trigger.once:
                plan.append((perm, info, ready, hits[0], 1))
            else:
                for event in hits:
                    # "your second card each turn": uma vez, mesmo comprando duas de uma vez
                    plan.append((perm, info, ready, event, 1 if ready.trigger.nth else max(1, int(event.get('count') or 1))))
    if not plan:
        return 0

    saved = state.get('trig') if isinstance(state.get('trig'), dict) and state['trig'].get('turn') == game.turn_number else {}
    counts = dict(saved.get('by') or {})
    total = int(saved.get('total') or 0)
    told = list(saved.get('told') or [])
    capped = bool(saved.get('capped'))
    applied = 0
    doubled = {perm['seat'] for perm, info, gone in candidates if not gone and 'additional time' in (info['text'] or '')}
    if doubled and not table_now:
        from .view import read_table
        table_now.append(read_table(game))
    left = {}          # (assento, motivo) -> gatilhos que ficaram para o humano
    for perm, info, ready, event, times in plan:
        key = '%s:%d' % (perm['id'], ready.trigger.index)
        if not ready.effects:
            if humans and is_tax(ready.trigger):
                continue          # PEDIDOS: "a menos que pague": a propria mesa pergunta a quem jogou (realtime/imposto.py)
            if humans and key not in told:
                told.append(key)
                left.setdefault((perm['seat'], reason(ready.trigger, event, perm, nick_of)), []).append((perm, info, ready))
            continue
        gp = players[perm['seat']]
        level = (seat_states.get(str(perm['seat'])) or {}).get('level') or gp.player.bot_level or 'medio'
        echo = repeats.times(table_now[0], perm['seat'], perm['id'], event) if perm['seat'] in doubled else 1
        limit = ready.turn_limit or (echo if ready.first else 0)
        for _ in range(times * echo):
            if limit and counts.get(key, 0) >= limit:
                break             # "this ability triggers only once each turn"
            if total >= MAX_PER_TURN or counts.get(key, 0) >= MAX_PER_TRIGGER:
                if not capped:
                    capped = True
                    Actor(game_id, gp).say(
                        '%s: gatilhos demais neste turno (%s). O bot parou de aplicar: confira o que faltou.' % (
                            gp.player.nickname, info['name']), 'manual',
                        {'bot': True, 'seat': perm['seat'], 'card': info['name'], 'image': info['image'],
                         'card_id': perm['id'], 'marks': [],
                         'todo': [('%s: %s — %s' % (gp.player.nickname, info['name'], ready.trigger.text))[:400]],
                         'trigger': {'applied': False, 'capped': True}}, inner=inner)
                break
            if Game.objects.filter(id=game_id, status='finished').exists():
                break
            actor = Actor(game_id, gp)
            brain = brain_for(level, rng)
            told_by = {'player': _player_of(event, perm), 'amount': event.get('amount') or 0,
                       'subject': str(event.get('id') or '') if ready.trigger.event in _IT_SUBJECT else '',
                       'card': str(event.get('id') or ''), 'resolved': counts.get(key, 0) + 1, 'counters': event.get('counters') or {}, 'attackers': charging, 'who': event.get('seat'),
                       'mv': (mana_value(game_id, event.get('id')) or 0) if event['kind'] == 'cast' else 0}
            if ready.optional:
                view = fresh(game_id, perm['seat'])
                view.source_id = view.own_id = str(event.get('id')) if ready.it == 'subject' else perm['id']
                view.event = told_by
                view.that = view.perm(told_by['subject']) if told_by['subject'] else None
                if not brain.wants_may(view, ready.effects):
                    break
            applier = Applier(game_id, actor, brain, info['name'], inner=inner)
            applier.self_id = str(event.get('id')) if ready.it == 'subject' else perm['id']
            applier.event = told_by
            if is_self_gone(ready, event, perm):
                told_by['lki'] = wider.last_known(event['gone'], event.get('counters'))
            if told_by['subject'] and any(effect.count and effect.count[0] == 'that' for effect in _flat(ready.effects)):
                applier.that = fresh(game_id, perm['seat']).perm(told_by['subject'])
            if event['kind'] == 'cast' and ready.it == 'subject':
                applier.self_id = perm['id']
            applier.run(ready.effects, spell=False)
            counts[key] = counts.get(key, 0) + 1
            total += 1
            if not applier.parts:
                continue          # nada a fazer (sem alvo): nao vira linha
            applied += 1
            actor.say('%s: gatilho de %s (%s): %s' % (
                actor.nick, info['name'], reason(ready.trigger, event, perm, nick_of), '; '.join(applier.parts)),
                'manual', {'bot': True, 'seat': perm['seat'], 'card': info['name'], 'image': info['image'],
                           'card_id': perm['id'], 'marks': applier.marks, 'todo': applier.todo,
                           'trigger': {'applied': True, 'event': event['kind'], 'text': ready.trigger.text}},
                inner=inner)
    for (seat, why), items in left.items():
        gp = players[seat]
        names = list(dict.fromkeys(info['name'] for _, info, _ in items))
        first = items[0][1]
        text = '%s: %s para você aplicar (%s): %s' % (
            gp.player.nickname, 'gatilho' if len(items) == 1 else '%d gatilhos' % len(items), why,
            ', '.join(names[:6]) + ('...' if len(names) > 6 else ''))
        Actor(game_id, gp).say(text, 'manual', {
            'bot': True, 'seat': seat, 'card': first['name'], 'image': first['image'],
            'card_id': items[0][0]['id'], 'marks': [],
            # uma frase por coisa a fazer, comecando por quem faz (o bot dono do gatilho): a tela poe em "A fazer"
            'todo': [('%s: %s — %s' % (gp.player.nickname, info['name'], ready.trigger.text))[:400]
                     for _, info, ready in items[:8]],
            'trigger': {'applied': False}}, inner=inner)

    def remember(saved_state):
        saved_state['trig'] = {'turn': game.turn_number, 'by': counts, 'total': total, 'told': told[-200:],
                               'capped': capped}
    S.change(game_id, remember)
    return applied


# ---------------------------------------------------------------- avisos de quem faz a jogada
def thing_of(perm):
    """Uma carta lida por view.py, no formato que os filtros dos gatilhos entendem."""
    if perm.face_down:
        return {'types': ('Creature',), 'subtypes': (), 'is_token': False, 'colors': ''}
    return T.describe_thing(perm.info.type_line, is_token=perm.is_token, colors=perm.colors)


def _notes(turn):
    return turn.__dict__.setdefault('_trigger_notes', {'events': [], 'cast': []})


def mana_value(game_id, object_id):
    """Valor de mana impresso da carta do acontecimento (ficha vale 0); None se ela sumiu."""
    from game.models import GameObject
    obj = GameObject.objects.filter(game_id=game_id, id=object_id).select_related('card').first() if object_id else None
    return None if obj is None else int(obj.card.cmc or 0) if obj.card_id and not obj.is_token else 0


def joined_attack(ids):
    """Fichas criadas "tapped and attacking" por um gatilho de ataque: entram na conta do combate (attack)."""
    joined = getattr(_local, 'joined', None)
    if joined is not None:
        joined.extend(str(item) for item in ids)


def note_cast(turn, card):
    """O bot da vez conjurou esta carta (turn.execute): vale para "whenever you cast" e "an opponent casts"."""
    notes = _notes(turn)
    notes['events'].append({'kind': 'cast', 'seat': turn.seat, 'id': card.id, 'name': card.name, 'thing': thing_of(card)})
    notes['cast'].append(card.id)
    motors.note_cast(turn.game.id, turn.game.turn_number, card.id)


def phase(turn, name):
    """Comeco de uma etapa do turno do bot da vez. Cada etapa dispara uma vez por turno."""
    saved = turn.me.get('phases')
    done = list(saved.get('done') or []) if isinstance(saved, dict) and saved.get('turn') == turn.game.turn_number else []
    if name in done:
        return 0
    turn.save(phases={'turn': turn.game.turn_number, 'done': done + [name]})
    turn.flush()
    return flush(turn.game.id, [{'kind': T.PHASE, 'phase': name, 'active': turn.seat}], rng=turn.rng)


def after_step(turn):
    """Fim de um passo do bot da vez: resolve o que o passo fez acontecer."""
    notes = turn.__dict__.pop('_trigger_notes', None) or {'events': [], 'cast': []}
    events = list(notes['events'])
    try:
        from game.models import Game
        now = Game.objects.filter(id=turn.game.id).values_list('active_player_seat', 'status', 'table_state').first()
        if now is not None and now[1] != 'finished' and now[0] != turn.seat:
            seats = bot_state(now[2]).get('seats') or {}
            if str(now[0]) not in seats:
                # A vez passou para o humano: a manutencao dele comeca agora ("at the beginning of each upkeep")
                events.append({'kind': T.PHASE, 'phase': 'upkeep', 'active': now[0]})
    except Exception:
        log.exception('gatilhos: falha ao ver de quem e a vez na partida %s', turn.game.id)
    return flush(turn.game.id, events, rng=turn.rng, cast_ids=notes['cast'])


def attack(turn, target_seat, attackers):
    """O bot declarou o ataque: resolve os gatilhos de ataque e devolve os atacantes como estao agora
    (o bonus, o marcador ou a ficha que o gatilho deu ja entram na conta do combate)."""
    events = [{'kind': 'attacks', 'seat': turn.seat, 'id': perm.id, 'name': perm.name, 'thing': thing_of(perm),
               'defender': target_seat} for perm in attackers]
    _local.joined = joined = []
    try:
        done = flush(turn.game.id, events, rng=turn.rng)
    finally:
        _local.joined = None
    if not done:
        return attackers
    from game.models import Game
    from .view import read_table
    view = read_table(Game.objects.get(id=turn.game.id), me=turn.seat)
    again = [view.perm(perm_id) for perm_id in dict.fromkeys([perm.id for perm in attackers] + joined)]
    return [perm for perm in again if perm is not None and perm.is_creature and perm.seat == turn.seat]


def combat(game_id, attacker_seat, defender_seat, attackers, outcome, rng=None, inner=False):
    """Depois de um combate resolvido: dano de combate a um jogador, dano recebido e (pelo retrato) mortes e
    vida ganha."""
    events = []
    for unit in attackers:
        amount = outcome.unblocked.get(unit.id, 0)
        if amount > 0:
            events.append({'kind': COMBAT_DAMAGE, 'seat': unit.seat, 'id': unit.id, 'name': unit.name,
                           'defender': defender_seat, 'amount': amount})
    if events:
        events.extend(_hits(game_id, events))
        crown(game_id, events, defender_seat, inner)
    for unit_id, amount in outcome.damage.items():
        if amount > 0:
            events.append({'kind': DEALT_DAMAGE, 'id': unit_id, 'amount': amount})
    return flush(game_id, events, rng=rng, inner=inner)


def _hits(game_id, events):
    """Os mesmos golpes no formato de engine.assist.triggers ('hit'), com o que cada criatura e."""
    from engine.assist import board
    from game.models import GameObject
    by_id = {event['id']: event for event in events}
    return [dict(by_id[str(obj.id)], kind='hit', thing=board.thing(obj, board.face(obj)))
            for obj in GameObject.objects.filter(game_id=game_id, id__in=list(by_id)).select_related('card', 'controller')]


def crown(game_id, events, defender_seat, inner=False):
    """Criatura que causa dano de combate ao monarca leva o titulo para quem a controla."""
    from game.models import Game
    from .actor import actor_for_seat
    game = Game.objects.filter(id=game_id).first()
    titles = (game.table_state or {}).get('titles') or {} if game is not None else {}
    seat = events[0]['seat']
    for title in ('monarch', 'initiative'):
        if titles.get(title) != defender_seat:
            continue
        actor = actor_for_seat(game, seat)
        if actor is not None:
            (actor.inner if inner else actor.act)('set_title', {'title': title, 'seat': seat})
            state = bot_state(game.table_state)
            if title == 'initiative' and str(seat) in (state.get('seats') or {}):        # quem toma a iniciativa entra na masmorra
                from .brains import brain_for
                from .effects import Applier
                applier = Applier(game_id, actor, brain_for((state['seats'][str(seat)] or {}).get('level') or 'medio'), 'Iniciativa', inner=inner)
                applier.run([C.Effect('venture', how='undercity')], spell=False)
                if applier.parts:
                    actor.say('%s tomou a iniciativa: %s' % (actor.nick, '; '.join(applier.parts)), 'manual', {'bot': True, 'seat': seat}, inner=inner)


def human_phase(game_id, phase_name, seat, inner=True):
    """Etapa do turno de um humano que a mesa sabe quando acontece (a etapa final, quando ele passa a vez)."""
    return flush(game_id, [{'kind': T.PHASE, 'phase': phase_name, 'active': seat}], inner=inner)


__all__ = ['read', 'applied_lines', 'still_unread', 'for_person', 'etb_done', 'sacrificed', 'discarded', 'phase_duties', 'Watch', 'open_watch', 'close_watch', 'flush', 'resolve', 'note_cast', 'phase',
           'after_step', 'attack', 'combat', 'human_phase', 'thing_of', 'matches', 'MAX_ROUNDS', 'MAX_PER_TRIGGER',
           'MAX_PER_TURN']
