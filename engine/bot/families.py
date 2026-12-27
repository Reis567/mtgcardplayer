"""BOT: as familias de magica que nao cabem em "um verbo, um alvo".

Tres partes, na mesma ordem das de phrases.py / deeds.py:

    leitura      smooth(), grouped(), parse(), follow(), settle()   (chamadas por cards.py e phrases.py)
    aplicacao    Families: os do_* que effects.Applier herda por deeds.Deeds
    avaliacao    value(): quanto vale cada tipo daqui, na escala de Brain.effect_value

A regra geral (settle): se a parte principal da magica foi lida e o que sobrou e escolha ("you may"), palavra-chave
que so ajuda ou efeito que so interessa ao outro lado, a carta e jogavel. O que e escolha o bot recusa (e sempre
permitido); o resto vira um efeito 'left', que vai para "A fazer" com o texto da carta. Custo, desvantagem propria,
"instead", "unless" e alvo obrigatorio nunca sao deixados: a carta continua fora.
"""
import re
from dataclasses import replace

from . import cards as C
from . import gadgets
from . import phrases as P
from . import motors
from . import common
from . import plunder
from . import wider
from . import repeats
from . import seats as S
from . import view as V
from .actor import actor_for_seat
from .brains import HOLD, NEG, creature_value, creature_value_of_card, legal_targets, life_weight, perm_value, stats_value
from .view import count_value, filter_match, library_cards, zone_cards

CHOSEN = 'Chosentype'          # lugar do tipo de criatura escolhido ao resolver (Effect 'tribal')
E = C.Effect
_N = C._NUM


# ==================================================================== contagens que so existem ao resolver
def _hit(view, seat, what):
    found = getattr(view, 'hit', None) or ()
    if what == 'nontoken':
        return sum(1 for perm in found if not perm.is_token)
    if what == 'mine':
        return sum(1 for perm in found if not perm.is_token and perm.seat == seat)
    if what == 'mine all':
        return sum(1 for perm in found if perm.seat == seat)
    return len(found)


def _grave_types(view, seat, what):
    """Quantos tipos de carta ha entre as cartas do cemiterio (delirium)."""
    return len({word for card in view.graveyard for word in card.info.types if word not in ('legendary', 'basic')})


def _lead(view, seat, what):
    if what == 'life':
        return view.seats[seat].life
    if what == 'hand':
        return view.seats[seat].hand_count
    return sum(1 for perm in view.of(seat) if filter_match(what, perm, seat))


def _player_lead(view, seat, what):
    other = view.event.get('player')
    return _lead(view, other, what) - _lead(view, seat, what) if other in view.seats else 0


_counters_here = V._NEW_COUNTS['ctr']


def _counters_left(view, seat, kind):
    """Marcadores da propria carta; se ela ja saiu do campo, os que tinha ao sair (o acontecimento guarda)."""
    own = view.own_id or view.source_id
    if (own is None or view.perm(own) is None) and view.event.get('counters'):
        return V._count(view.event['counters'].get(kind))
    return _counters_here(view, seat, kind)


V._NEW_COUNTS.update({
    'hit': _hit,                                            # "for each creature destroyed this way"
    'number': lambda view, seat, n: 0 if int(n) == C.X_MARK else int(n),      # sem conjurar, X e 0
    #                # o X do custo numa condicao ("if X is 5 or more")
    'my colors': lambda view, seat, arg: len({color for perm in view.of(seat) for color in perm.colors}),
    'powers': lambda view, seat, arg: len({perm.power for perm in view.creatures(seat) if 'power' not in perm.unknown}),
    'commander mv': lambda view, seat, arg: max([card.info.cmc for card in list(view.command) + [perm for perm in view.of(seat) if perm.is_commander]], default=0),
    'that counters': lambda view, seat, arg: sum(V._count(value) for value in (view.that.counters or {}).values()) if view.that is not None else 0,
    'foe perms': lambda view, seat, flt: max((sum(1 for perm in view.of(other.seat) if filter_match(flt, perm, seat)) for other in view.opponents(seat)), default=0),
    'foe lead': lambda view, seat, what: max((_lead(view, other.seat, what) - _lead(view, seat, what) for other in view.opponents(seat)), default=0),
    'foe hand': lambda view, seat, arg: max((other.hand_count for other in view.opponents(seat)), default=0),
    'grave types': _grave_types,
    'fellows': lambda view, seat, arg: max(0, len(view.event.get('attackers') or ()) - 1),
    'player lead': _player_lead,                            # "if that player controls more creatures than you"
    'ctr': _counters_left,
    'aim power': lambda view, seat, arg: max((perm.power for perm in legal_targets(view, arg, seat)
                                             if perm.seat == seat and 'power' not in perm.unknown), default=0),
})


# ==================================================================== leitura
_SMOOTH = (
    (re.compile(r'^Target player creates '), 'Create '),
    (re.compile(r'^Target player scries (\S+), then draws a card$'), r'Scry \1. Draw a card'),
    # "Until end of turn, creatures you control gain trample and get +X/+X, where X is ..."
    (re.compile(r'^Until end of turn, (creatures you control .+?), where X is (.+)$'), r'\1 until end of turn, where X is \2'),
    (re.compile(r'^Return target nonland permanent and all other permanents with the same name as that permanent to their owners\' hands$'),
     "Return target nonland permanent to its owner's hand. Namesakes"),
    (re.compile(r'^(Destroy|Exile) target (.+?) and all other (?:permanents|creatures) with the same name as that (?:permanent|creature)$'),
     r'\1 target \2. Namesakes'),
    (re.compile(r'^((?:Destroy|Exile|Return) (?:all|each) .+?), then (.+ this way.*)$'), r'\1. \2'),
    (re.compile(r'^((?:Destroy|Exile) target (?:.+?)) and (up to one other target .+)$'), r'\1. You may exile \2'),
    (re.compile(r'^Target player draws (.+?) cards and loses (.+)$'), r'You draw \1 cards and lose \2'),
    (re.compile(r'^Target player draws '), 'You draw '),
    (re.compile(r'\bcreatures they control of the chosen type\b'), 'creatures you control of the chosen type'),
    (re.compile(r'^Target creature becomes [a-z]+ and gains '), 'Target creature gains '),
    (re.compile(r'^(.+?) also gains (.+?) until end of turn if (.+)$'), r'If \3, \1 gains \2 until end of turn'),
    (re.compile(r'^Search your library for a land card and put it onto the battlefield$'),
     'Search your library for a land card, put it onto the battlefield, then shuffle'),
    (re.compile(r'^(Search your library for up to .+? basic land cards) and/or [A-Z][a-z]+ cards, '), r'\1, '),          # so basicos: e "ate"
    (re.compile(r'^Search your library and/or graveyard for (an? .+? card(?: with mana value \d+ or less)?) and put it onto the battlefield$'),
     r'Search your library for \1, put it onto the battlefield, then shuffle'),
    (re.compile(r'^Search your library for (an? .+? card) and put that card onto the battlefield$'),
     r'Search your library for \1, put it onto the battlefield, then shuffle'),
    (re.compile(r'^Search your library for a card, put that card into your hand, discard a card at random, then shuffle$'),
     'Search your library for a card, put it into your hand, then shuffle. Discard a card at random'),
    (re.compile(r'^(Return target .+? from your graveyard to the battlefield) with (.+? counters?) on it$'), r'\1. Put \2 on it'),
    (re.compile(r'^(Surveil \d+), then return an? (.+? card from your graveyard to the battlefield) with (.+? counters?) on it$'), r'\1. Return target \2. Put \3 on it'),
    (re.compile(r'^(.+ deals (\d+) damage to .+) and you gain life equal to the damage dealt this way$'), r'\1. You gain \2 life'),
    (re.compile(r'^(Target creature you control deals damage equal to its power to) another target creature$'), r"\1 target creature you don't control"),
    (re.compile(r'^Target creature fights another target creature$'), "Target creature you control fights target creature you don't control"),
    (re.compile(r'^that creature fights ', re.I), 'It fights '),
    (re.compile(r'^then (?=you may )', re.I), ''),
    (re.compile(r'^(You (?:draw|gain) .+ the sacrificed creature\'s power), then you gain life equal to its toughness$'),
     r"\1. You gain life equal to the sacrificed creature's toughness"),
    (re.compile(r'^(.+), then put two cards from your hand both on top of your library or both on the bottom of your library$'), r'\1. Put two cards from your hand on top of your library'),
    (re.compile(r'^(If .+, )also create '), r'\1create '),
    (re.compile(r'^(Create a token that\'s a copy of )up to one (target )'), r'\1\2'),
    (re.compile(r'^(Target creature gets .+?) and loses all creature types( until end of turn)$'), r'\1\2'),
    (re.compile(r'^(.+?) and gain all creature types( until end of turn)$'), r'\1\2'),
    (re.compile(r'^Each (non-[A-Z][a-z]+) creature gets (-.+)$'), r'\1 creatures get \2'),
    (re.compile(r'^You draw cards? equal to '), 'Draw cards equal to '),
    (re.compile(r'^((?:Destroy|Exile) all nonland), nontoken permanents$'), r'\1 nontoken permanents'),
    (re.compile(r'^((?:Destroy|Exile) all .+? target player controls)$'), r'\1'),
    (re.compile(r'^(Proliferate, )then (.+)$'), r'Proliferate. \2'),
    (re.compile(r'^(Mill .+? cards?), then (you may .+)$'), r'\1. \2'),
    (re.compile(r'^(.+?), then (you may [^,]+)$'), r'\1. \2'),
    (re.compile(r'^(Look at the top (?:one|two|three|four|five) cards of )target player\'s library'), r'\1your library'),
    (re.compile(r'^Put a \+1/\+1 counter on each of those creatures and they gain (.+)$', re.I),
     r'Creatures you control gain \1. Put a +1/+1 counter on each creature you control'),
)
_MAIN = re.compile(r'^(If you cast this spell during your main phase, )(.+)$')


def _parts(text):
    """Corta nas frases, sem cortar dentro de aspas."""
    out, start, quoted = [], 0, False
    for index, letter in enumerate(text):
        if letter == '"':
            quoted = not quoted
        elif letter == '.' and not quoted and text[index + 1:index + 2] == ' ':
            out.append(text[start:index])
            start = index + 2
    piece = text[start:]
    out.append(piece)
    return [(part[:1].upper() + part[1:]) for part in out if part]


def chain(sentence):
    """"You gain 2 life, draw two cards, then discard two cards": tres ou mais efeitos meus em fila -> [Effect], ou None."""
    match = re.match(r'^(You )?(.+?, .+?),? (?:then|and) (.+)$', sentence)
    if not match or re.search(r'\b(?:target|each|if|where|for)\b|"', sentence, re.I):
        return None
    found = []
    for part in match.group(2).split(', ') + [match.group(3)]:
        effect = C.parse_effect(part[:1].upper() + part[1:]) or C.parse_effect('You ' + part)
        if effect is None or effect.cost:
            return None
        found.append(effect)
    return found


def smooth(sentences):
    """As mesmas frases, escritas do jeito que os padroes conhecem. Nunca muda o que a carta faz."""
    out = []
    for sentence in sentences:
        main = _MAIN.match(sentence)
        head, body = (main.group(1), main.group(2)) if main else ('', sentence)
        if main:
            body = body[:1].upper() + body[1:]
        for pattern, made in _SMOOTH:
            if made is None or not pattern.search(body):
                continue
            again = pattern.sub(made, body)
            if again.startswith(('Destroy', 'Exile')) and '. You may exile up to one' in again and again.startswith('Destroy'):
                again = again.replace('. You may exile up to', '. You may destroy up to')
            body = again
        for part in _parts(body):
            out.append(head + (part[:1].lower() + part[1:] if head else part))
    return out


# ---------------------------------------------------------------- o que pode ficar de fora
NOTHING = re.compile(          # palavra-chave que nao muda o que acontece ao resolver (ou que o bot pode recusar)
    r"^(?:Changeling|Devoid|Dredge \d+|Fuse|Aftermath|Cipher|Demonstrate|Ripple \d+|Retrace|Undaunted|Convoke|Delve|Improvise"
    r"|As an additional cost to cast this spell, you may .+|You may have that player shuffle"
    r"|Strive — .+|(?:\{[^}]+\})+, Discard this card: .+|Will of the Planeswalkers — .+|Starting with you, each player votes for planeswalk or chaos"
    r"|If planeswalk gets more votes, planeswalk|If chaos gets more votes or the vote is tied, chaos ensues"        # fora de Planechase nao ha o que fazer
    r"|If .+, (?:rather than pay this spell's mana cost, you may .+|you may pay .+ rather than pay this spell's mana cost)"
    r"|Put .+ time counters on each of those cards that has suspend|Until end of turn, you don't lose this mana as steps and phases end"
    r"|You may cast (?:this spell|~) as though it had flash.*|When(?:ever)? you cycle (?:this card|~), .+"
    r"|Whenever .+, you may .+|Whenever .+, return this card from your graveyard to your hand"
    r"|Each creature that convoked (?:this spell|~) .+)$")          # o bot nunca paga com convocar
_WAITS = re.compile(r'^(?:Storm|Rebound|Gravestorm|Paradigm|When you cast this spell, copy it for each .+)$')     # acontece sozinho e so ajuda: fica para a pessoa
_MAY = re.compile(r'^(?:then )?(?:if [^,]+, )?you may (?!have (?:target|each|that))', re.I)
_UP_TO = re.compile(r'^(?:then )?(?:up to|any number of) \w+ (?:other )?target ', re.I)
_IF_DONE = re.compile(r'^(?:if|when) (?:you|the player|that player|they) do(?:es)?\b', re.I)
_TIED = re.compile(r"^(?:if you don't|otherwise|if you didn't|(?:then )?(?:that|those|it|they|the chosen|each of (?:those|them)|this)\b)", re.I)
_OTHER_SIDE = re.compile(r"^(?:then )?(?:(?:its|their|that [a-z]+'s|those [a-z]+s?') (?:controllers?|owners?) (?:may|draws?|gains?|creates?|investigates?|manifests?)\b"
                         r"|that player (?:investigates?|may)\b|its controller incubates\b|each player who searched (?:their|a) library this way shuffles$"
    r"|for each [a-z]+ (?:destroyed|sacrificed|exiled) this way, its controller may\b"
    r"|each opponent may\b|for each opponent who\b)", re.I)
_JUST_HELPS = re.compile(
    r"^(?:then )?(?:if [^,]+, )?(?:for each [^,]+, )?(?:you )?(?:draw|gain \d+ life|gain life|create|scry|surveil|investigate|incubate|populate|proliferate|amass|venture into the dungeon$|(?:~|it) deals \d+ damage to each opponent$"
    r"|each opponent who has .+ loses \d+ life$|whenever .+ this turn, (?:you (?:draw|become the monarch)|draw|create|populate|its controller gets a poison)"
    r"|untap (?:all|each|up to|that|those|it)\b|put .+ counters? on (?:each|it|them|that|those)\b.*|creatures you control (?:gain|get \+)"
    r"|(?:you and )?permanents you control gain|those (?:creatures|tokens|lands) gain|(?:it|that creature|that token) gains"
    r"|take an extra turn|have no maximum hand size|the monarch\b)", re.I)
_DOUBT = re.compile(r"\b(?:instead|unless|lose|loses|lost|sacrifice|can't|skip|discard|discards|rather|opponents? (?:gains?|draws?|creates?)|each player)\b|\btarget\b", re.I)
_HELPS_ALWAYS = re.compile(r"^(?:each opponent who has .+ loses \d+ life|if a creature dealt damage this way would die this turn, exile it instead)$", re.I)
_LABEL = re.compile(r"^(?:that creature|that permanent|it|each of them|each of those creatures|they)(?:'s|'re| is| are) .+ in addition to (?:its|their) other (?:[a-z]+ and )?types$"
                    r"|^change the text of that creature by replacing all instances of one creature type with [a-z]+$", re.I)
_TALKS_BACK = re.compile(r'\b(?:it|its|that|those|them|they|this)\b', re.I)
_WEAK = frozenset(['left', 'gate', 'lose', 'exile_self', 'shuffle_self', 'sacrifice', 'discard', 'scry', 'counter', 'later'])


def _is_label(sentence):
    """So muda cor ou tipo ("It's a black Zombie in addition to its other colors and types"); com poder e resistencia nao."""
    return bool(_LABEL.match(sentence)) and not re.search(r'\d+/\d+', sentence)


def may_wait(sentence):
    """Esta frase pode ficar para a pessoa aplicar sem que a carta fique errada?"""
    if _WAITS.match(sentence) or _is_label(sentence):
        return True
    if _OTHER_SIDE.match(sentence):
        return True
    if _HELPS_ALWAYS.match(sentence):
        return True
    return bool(_JUST_HELPS.match(sentence)) and not _DOUBT.search(sentence)


def useful(effects):
    return any(not effect.cost and effect.kind not in _WEAK and not (effect.kind == 'group' and not useful(effect.riders)) for effect in effects)


def refuse_choices(sentences):
    """Tira as frases que o bot nao le e pode recusar ("You may ...", com o "If you do" dela). None se algo depende dela."""
    kept, position = [], 0
    while position < len(sentences):
        sentence = sentences[position]
        alone = C.parse_sentences([sentence])
        if NOTHING.match(sentence):
            position += 1
            while position < len(sentences) and 'you may' in sentence and _IF_DONE.match(sentences[position]):
                position += 1
            continue
        if (_MAY.match(sentence) or _UP_TO.match(sentence)) and alone[1]:
            position += 1
            while position < len(sentences) and _IF_DONE.match(sentences[position]):
                position += 1
            if position < len(sentences) and _TIED.match(sentences[position]):
                return None
            continue
        kept.append(sentence)
        position += 1
    return kept


def settle(sentences):
    """A leitura de settle_all com a remocao opcional que vem depois de outro efeito dentro de um 'extra' (sem alvo, nao impede)."""
    effects, unread = settle_all(sentences)
    for index, effect in enumerate(effects):
        if index and effect.kind == 'remove' and effect.optional and not effect.cost:
            effects[index] = E('extra', need=effect.need, riders=[replace(effect, need=None)])
    return effects, unread


_X_STEP = re.compile(r'^if %d is (\d+) or more, ' % C.X_MARK, re.I)


def settle_all(sentences):
    """(efeitos, frases nao lidas) de uma magica: a leitura inteira; senao a parte principal e o que pode esperar."""
    sentences = smooth(sentences)
    effects, unread = C.parse_sentences(sentences)
    if not unread:
        return effects, unread
    capped = [_X_STEP.match(sentence) for sentence in sentences]
    if any(capped):
        rest = [sentence for sentence, big in zip(sentences, capped) if not big]
        if not C.parse_sentences(rest)[1]:
            if all(re.match(r'you may ', sentence[big.end():], re.I) for sentence, big in zip(sentences, capped) if big):
                return C.parse_sentences(rest)           # "If X is 5 or more, you may ...": recusar e permitido
            least = min(int(big.group(1)) for big in capped if big)
            return C.parse_sentences(rest)[0] + [E('gate', need=('at most', ('number', C.X_MARK, 0), least - 1))], []
    fewer = refuse_choices(sentences)
    if fewer is None or not fewer:
        return effects, unread
    first = C.parse_sentences(fewer)
    if not first[1]:
        return first if useful(first[0]) else (effects, unread)
    waiting = [sentence for sentence in fewer if _WAITS.match(sentence) or _is_label(sentence)]
    fewer = [sentence for sentence in fewer if sentence not in waiting]
    for cut in range(len(fewer), 0, -1):
        head, left = C.parse_sentences(fewer[:cut])
        if left:
            continue
        tail, after = fewer[cut:], []
        for sentence in tail + waiting:
            own = C.parse_sentences([sentence])      # "Exile ~" no fim: isso o bot sabe fazer
            if not own[1] and own[0] and all(effect.kind in ('exile_self', 'shuffle_self') for effect in own[0]):
                after.extend(own[0])
            elif not own[1] and own[0] and _JUST_HELPS.match(sentence) and not _TALKS_BACK.search(sentence):
                after.extend(own[0])                 # "Draw a card" depois de uma frase que ficou para a pessoa
            elif may_wait(sentence):
                after.append(left_for_person(sentence))
            else:
                return effects, unread
        if useful(head) and not any(effect.kind == 'counter' for effect in head):
            return head + after, []
        break
    return effects, unread


def left_for_person(sentence):
    return E('left', how=sentence.replace(str(C.X_MARK), 'X'))


# ---------------------------------------------------------------- frases que dependem do que foi tirado do campo
_THIS_WAY = re.compile(r'\b(?P<what>nontoken creature|creature|permanent|card|artifact|enchantment|land)s?(?P<mine> you controlled that was)? '
                       r'(?:destroyed|exiled|returned|put into a graveyard|returned to (?:its owner\'s|their owners\') hands?) this way\b')
_THAT_MV = re.compile(r"\bthe mana value of the (?:permanent|creature|artifact|card) (?:destroyed|exiled) this way\b")
_ITS_TOKEN = re.compile(r"^For each (?:creature|permanent) (?:destroyed|exiled) this way, its controller (creates? .+)$", re.I)
_OWN_LOSS = re.compile(r'^Each player loses life equal to the number of creatures they controlled that were destroyed this way$', re.I)


def follow(sentence, effects):
    """"Draw a card for each creature destroyed this way": vai junto do efeito que tirou as permanentes. True se foi lida."""
    last = effects[-1] if effects else None
    if last is None or last.cost:
        return False
    if common.follow(sentence, effects):
        return True
    if last.kind == 'refresh':
        return repeats.follow(sentence, last)
    if last.kind in ('wipe', 'cull'):
        if last.kind == 'cull' and C._RIDER_IGNORE.match(sentence):
            return True
        if _OWN_LOSS.match(sentence):
            last.riders.append(E('toll'))
            return True
        if re.match(r'^return a creature card put into a graveyard this way to the battlefield under your control$', sentence, re.I):
            last.riders.append(E('reap'))
            return True
        if re.match(r"^add \{([WUBRG])\} or \{([WUBRG])\} for each permanent destroyed this way$", sentence, re.I):
            colors = tuple(re.findall(r'\{(.)\}', sentence.upper()))
            last.riders.append(E('counted', count=('hit', 'all', 0), riders=[E('mana', amount=1, how='any', keywords=colors)], how='each'))
            return True
        # Day of the Dragons: "exile all creatures you control. Then create that many 5/5 Dragons"
        sentence = re.sub(r'^(?:then )?create that many (.+? token)s\b(.*)$', r'Create a \1\2 for each permanent destroyed this way', sentence, flags=re.I)
        if not _THIS_WAY.search(sentence):
            return False
        rider = _with_hits(sentence)
        if rider is None:
            return False
        last.riders.append(rider)
        return True
    if last.kind != 'remove' or last.target is None or C._RIDER_LOSE_MV.match(sentence):
        return False                      # "You lose life equal to its mana value": cards.py ja prende na remocao
    if sentence == 'Namesakes':
        last.riders.append(E('namesakes'))
        return True
    match = _ITS_TOKEN.match(sentence)
    if match:
        token = C.parse_token(re.sub(r'^creates ', 'create ', match.group(1), flags=re.I))
        if token is None:
            return False
        last.riders.append(E('tokens', amount=token['count'], token=token, on='controller', who='each'))
        return True
    if last.amount > 1:
        return False
    if re.match(r"^its controller manifests the top card of their library$", sentence, re.I):
        last.riders.append(E('manifest'))
        return True
    text = _THAT_MV.sub("that permanent's mana value", sentence)
    match = re.match(r"^its controller loses life equal to its power plus its toughness$", text, re.I)
    if match:
        last.riders.append(E('dues'))
        return True
    if not re.search(r"\bthat (?:creature|permanent|artifact|enchantment|land)'s (?:power|toughness|mana value)\b|\bnumber of counters on that creature\b", text):
        return False
    text = re.sub(r"\bthat (?:enchantment|land)'s", "that permanent's", text)
    with P.context(that=True):
        effect = C.parse_effect(re.sub(r'^You (?=create|gain|draw)', '', text)) or C.parse_effect(text)
    if effect is None or effect.cost:
        return False
    last.riders.append(E('extra', riders=[effect]))
    return True


def _with_hits(sentence):
    """A frase com "... this way" trocada por uma contagem -> Effect('extra'), ou None."""
    found = _THIS_WAY.search(sentence)
    what = ('mine' if 'nontoken' in found.group('what') else 'mine all') if found.group('mine') else 'nontoken' if 'nontoken' in found.group('what') else 'all'
    text = sentence[:found.start()] + 'hits' + sentence[found.end():]
    text = re.sub(r'\b(?:the number of|for each) hits\b', lambda item: item.group(0), text)
    match = re.match(r'^for each hits, (?:you )?(.+)$', text, re.I)
    if match:
        text = match.group(1) + ' for each hits'
    text = re.sub(r'^You ', '', text)
    text = text[:1].upper() + text[1:]
    with P.context(hits=('hit', what, 0)):
        effect = C.parse_effect(text) or C.parse_effect('You ' + text[:1].lower() + text[1:])
    return E('extra', riders=[effect]) if effect is not None and not effect.cost else None


# ---------------------------------------------------------------- familias de varias frases
_TYPE_WORDS = (
    (re.compile(r"\bcreatures that aren't of the chosen type\b", re.I), 'non-%s creatures' % CHOSEN),
    (re.compile(r'\bcreatures you control of (?:the chosen|that) type\b', re.I), '%s creatures you control' % CHOSEN),
    (re.compile(r'\bpermanent you control of (?:the chosen|that) type\b', re.I), '%s you control' % CHOSEN),
    (re.compile(r'\bcreature cards of (?:the chosen|that) type\b', re.I), '%s creature cards' % CHOSEN),
    (re.compile(r'\bcards of the chosen type\b', re.I), '%s cards' % CHOSEN),
    (re.compile(r'\bcreature you control of the chosen type\b', re.I), '%s creature you control' % CHOSEN),
    (re.compile(r'\bcreature you control of (?:the chosen|that) type\b', re.I), '%s creature you control' % CHOSEN),
)
_SUMMON = re.compile(r'^Reveal cards from the top of your library until you reveal X creature cards of the chosen type, where X is the number of '
                     r'creatures you control of that type$')
_IMPULSE_1 = re.compile(r'^Exile the top (?:' + _N + r' cards|(card)) of your library$', re.I)
_IMPULSE_2 = re.compile(r'^(?:(?:Until (?:the )?end of (?:your next )?turn, )?you may play (?:them|those cards|that card|it|cards exiled this way)'
                        r'(?: this turn| until (?:the )?end of (?:your next )?turn| until your next end step)?)$', re.I)
_ALL_LANDS = re.compile(r'^Put all (?P<what>.+?) cards (?:from among them|revealed this way) (?P<dest>into your hand|onto the battlefield(?P<tap> tapped)?) '
                        r'and (?:put )?the rest (?P<rest>into your graveyard|on the bottom of your library(?: in (?:any|a random) order)?)$', re.I)


def grouped(sentences, position):
    """([Effect], quantas frases usou) das familias escritas em mais de uma frase, ou (None, 0)."""
    found, used = gadgets.grouped(sentences, position)
    if not found:
        found, used = plunder.grouped(sentences, position)
    if not found:
        found, used = motors.grouped(sentences, position)
    if not found:
        found, used = wider.grouped(sentences, position)
    if found:
        return found, used
    first = sentences[position]
    rest = sentences[position + 1:]
    second, third, fourth = (rest + ['', '', ''])[:3]
    if re.match(r'^choose a creature type$', first, re.I) and rest:
        if _SUMMON.match(second) and re.match(r'^put those cards onto the battlefield, then shuffle the rest of the revealed cards into your library$', third, re.I):
            return [E('tribal', riders=[E('summon', target=C.Filter(types=('creature',), subtypes=(CHOSEN,)))])], 3
        texts = []
        for sentence in rest:
            for pattern, made in _TYPE_WORDS:
                sentence = pattern.sub(made, sentence)
            if re.search(r'\b(?:chosen|that) type\b', sentence):
                return None, 0
            texts.append(sentence)
        effects, unread = C.parse_sentences(texts)
        if effects and not unread and CHOSEN in str(effects) and not any(effect.cost for effect in effects):
            return [E('tribal', riders=effects)], 1 + len(rest)
        return None, 0
    match = re.match(r'^The owner of target (.+?) shuffles it into their library, then (reveals the top card of their library|draws ' + _N + r' cards?)$', first, re.I)
    if match:
        flt = C.parse_target(match.group(1))
        if flt is None:
            return None, 0
        if match.group(3):
            return [E('remove', how='shuffle', target=flt, riders=[E('owner_draws', amount=C.number(match.group(3)))])], 1
        if re.match(r"^if it's a permanent card, they put it onto the battlefield$", second, re.I):
            return [E('remove', how='shuffle', target=flt, riders=[E('warp')])], 2
        return None, 0
    if re.match(r'^reveal the top five cards of your library$', first, re.I) and re.match(r'^an opponent separates those cards into two piles$', second, re.I) \
            and re.match(r'^put one pile into your hand and the other into your graveyard$', third, re.I):
        return [E('piles', amount=5)], 3
    if re.match(r'^choose two target creature cards in your graveyard$', first, re.I) and re.match(r'^sacrifice a creature$', second, re.I) \
            and re.match(r'^if you do, return the chosen cards to the battlefield tapped$', third, re.I):
        return [E('victimize', amount=2, target=C.Filter(types=('creature',)))], 3
    if re.match(r'^each other player discards a card$', first, re.I) and re.match(r'^you draw a card for each card discarded this way$', second, re.I):
        return [E('syphon', how='hand', riders=[E('draw', amount=1)])], 2
    if re.match(r'^each other player sacrifices a creature of their choice$', first, re.I):
        match = re.match(r'^you (create .+?) for each creature sacrificed this way$', second, re.I)
        token = C.parse_token(match.group(1)) if match else None
        if token:
            return [E('syphon', how='creature', target=C.Filter(types=('creature',)), riders=[E('tokens', amount=token['count'], token=token)])], 2
        return None, 0
    if re.match(r'^choose up to one creature$', first, re.I) and re.match(r'^destroy the rest$', second, re.I):
        return [E('cull', how='destroy', who='but one', target=C.Filter(types=('creature',)))], 2
    if re.match(r'^each player chooses a creature they control$', first, re.I) and re.match(r'^destroy the rest$', second, re.I):
        return [E('keep_one', how='destroy')], 2
    if re.match(r'^each player puts a vow counter on a creature they control and sacrifices the rest$', first, re.I) \
            and re.match(r"^each of those creatures can't attack you or planeswalkers you control for as long as it has a vow counter on it$", second, re.I):
        return [E('keep_one', how='sacrifice', to='vow'), left_for_person(second)], 2
    if re.match(r'^for each player, you choose from among the permanents that player controls an artifact, a creature, an enchantment, and a planeswalker$', first, re.I) \
            and re.match(r'^(?:then )?each player sacrifices all other nonland permanents they control$', second, re.I):
        return [E('cull', how='sacrifice', who='tragic', target=C.Filter(exclude=('land',)))], 2
    if re.match(r'^each player exiles all creature cards from their graveyard, then sacrifices all creatures they control, then puts all cards they exiled this way onto the battlefield$', first, re.I):
        return [E('living_death')], 1
    match = _IMPULSE_1.match(first)
    if match and _IMPULSE_2.match(second):
        amount = 1 if match.group(2) else C.number(match.group(1))
        return ([E('impulse', amount=amount)], 2) if amount else (None, 0)
    match = re.match(r'^(?:look at|reveal) the top ' + _N + r' cards of your library$', first, re.I)
    if match and C.number(match.group(1)):
        amount = C.number(match.group(1))
        lands = _ALL_LANDS.match(second)
        if lands:
            flt = P.card_group(lands.group('what'))
            if flt is None:
                return None, 0
            return [E('dig', amount=amount, take=99, target=flt, tapped=bool(lands.group('tap')), optional=True,
                      to='hand' if 'hand' in lands.group('dest').lower() else 'battlefield',
                      how='graveyard' if 'graveyard' in lands.group('rest').lower() else 'bottom')], 2
        if re.match(r'^put one of (?:them|those cards) into your hand and the rest on top of your library in any order$', second, re.I):
            return [E('sift', amount=amount, how='keep')], 2
        taken = re.match(r'^(?:you may )?put (?:up to ' + _N + r'|(any number of)) (?P<what>.+? )?cards(?: with mana value (?P<mv>\d+) or less)? from among them (?P<dest>into your hand|onto the battlefield(?P<tap> tapped)?)'
                         r'(?: and the rest (?:of the revealed cards )?(?P<rest>into your graveyard|into your hand|on the bottom of your library(?: in (?:any|a random) order)?))?$', second, re.I)
        after = re.match(r"^then put all cards revealed this way that weren't put onto the battlefield into your graveyard$|^put the rest (?P<rest>into your graveyard|on the bottom of your library(?: in (?:any|a random) order)?)$", third, re.I)
        if taken and bool(taken.group('rest')) != bool(after):
            flt = P.card_group((taken.group('what') or '').strip()) if taken.group('what') else C.Filter()
            rest = (taken.group('rest') or after.group('rest') or 'into your graveyard').lower()
            if flt is None:
                return None, 0
            if taken.group('mv'):
                flt = replace(flt, mv_max=int(taken.group('mv')))
            return [E('dig', amount=amount, take=C.number(taken.group(1)) if taken.group(1) else 99, target=flt, tapped=bool(taken.group('tap')), optional=True,
                      to='hand' if 'hand' in taken.group('dest').lower() else 'battlefield',
                      how='graveyard' if 'graveyard' in rest else 'hand' if 'hand' in rest else 'bottom')], 3 if after else 2
        found = re.match(r'^you may reveal any number of (?P<what>.+?) cards from among them and put the revealed cards into your hand$', second, re.I)
        if found and re.match(r'^put the rest on the bottom of your library', third, re.I):
            flt = P.card_group(found.group('what'))
            return ([E('dig', amount=amount, take=99, target=flt, optional=True, to='hand', how='bottom')], 3) if flt is not None else (None, 0)
        if amount == 3 and re.match(r'^an opponent chooses one of them$', second, re.I) and re.match(r'^put that card into your graveyard and the rest into your hand$', third, re.I):
            return [E('sift', amount=3, how='opponent')], 3
        if re.match(r'^put one of (?:them|those cards) into your hand, one (?:of them )?on top of your library, and one (?:of them )?on the bottom of your library$', second, re.I):
            return [E('sift', amount=amount, how='top')], 2
        if amount == 3 and re.match(r'^put one of them into your hand, put one of them on the bottom of your library, and exile one of them$', second, re.I) \
                and re.match(r'^you may play the exiled card this turn$', third, re.I):
            return [E('sift', amount=amount, how='play')], 3
    match = re.match(r"^choose (up to two|any number of) target creatures? (you don't control|you control)$", first, re.I)
    if match and re.match(r"^for each of (?:those creatures|them), create a token that's a copy of that creature(, except it has haste)?$", second, re.I):
        haste = second.endswith('haste') or bool(re.match(r'^those tokens gain haste$', third, re.I))
        end = fourth if haste and not second.endswith('haste') else third
        if not haste or not re.match(r'^exile (?:them|those tokens) at the beginning of the next end step$', end, re.I):
            return None, 0
        side = 'you' if match.group(2).lower() == 'you control' else 'opp'
        # "any number" com Strive: um alvo so custa o preco impresso, e escolher um e permitido
        made = E('clone', amount=1, take=2 if match.group(1).lower() == 'up to two' else 1, on='target',
                 target=C.Filter(types=('creature',), controller=side), who='each')
        return [made, E('boost', on='self', about='last', keywords=('haste',)),
                E('later', to='end', riders=[E('exile_self', about='last')], about='last')], 3 if second.endswith('haste') else 4
    if re.match(r'^choose odd or even$', first, re.I):
        match = re.match(r"^(exile|return|destroy) each creature with (mana value|power) of the chosen quality(?: to its owner's hand)?$", second, re.I)
        if match:
            return [E('cull', how={'return': 'bounce'}.get(match.group(1).lower(), match.group(1).lower()), who='odd mv' if match.group(2).lower() != 'power' else 'odd power',
                      target=C.Filter(types=('creature',)))], 2
    if re.match(r'^choose a number between 0 and 10$', first, re.I) and re.match(r'^destroy all creatures with power greater than or equal to the chosen number$', second, re.I):
        return [E('cull', how='destroy', who='number', target=C.Filter(types=('creature',)))], 2
    if re.match(r'^choose target creature you control$', first, re.I):
        if re.match(r"^destroy all creatures with power less than that creature's power$", second, re.I):
            return [E('cull', how='destroy', who='below', target=C.Filter(types=('creature',)))], 2
        if re.match(r"^create a token that's a copy of that creature$", second, re.I):
            return [E('clone', amount=1, on='target', target=C.Filter(types=('creature',), controller='you'))], 2
    match = re.match(r'^choose target (.+) you control$', first, re.I)
    if match and re.match(r"^for each creature chosen this way, create a token that's a copy of it$", second, re.I):
        flt = P.group(match.group(1))
        return ([E('clone', amount=1, on='target', target=replace(flt, controller='you'))], 2) if flt is not None else (None, 0)
    match = re.match(r'^choose target opponent$', first, re.I)
    if match and re.search(r'\bthat player controls$', second):
        words = re.sub(r'that player controls$', 'those opponents control', second)
        effect = C.parse_effect(re.sub(r'^You (create|draw|gain)', lambda item: item.group(1).capitalize(), words))
        if effect is not None:
            return [effect], 2
    match = re.match(r'^choose any number of target opponents$', first, re.I)
    if match and 'those opponents control' in second:      # Strive: com um alvo so custa o preco impresso; conta so o melhor deles
        effect = C.parse_effect(second)
        return ([effect], 2) if effect is not None else (None, 0)
    if re.match(r'^(?:untap all creatures and gain control of them until end of turn|untap those creatures)$', first, re.I) \
            and re.match(r'^they gain haste until end of turn$', second, re.I):
        if first.lower().startswith('untap all'):
            return [E('seize', target=C.Filter(types=('creature',)), until=True, how='haste')], 2
    match = re.match(r'^gain control of all (.+?) until end of turn$', first, re.I)
    if match and re.match(r'^untap those creatures$', second, re.I) and re.match(r'^they gain haste until end of turn$', third, re.I) and 'target' not in first:
        flt = P.group(match.group(1))
        return ([E('seize', target=flt, until=True, how='haste')], 3) if flt is not None else (None, 0)
    match = re.match(r'^for each player, choose a creature( or planeswalker)? card in that player\'s graveyard$', first, re.I)
    if match and re.match(r'^put those cards onto the battlefield under your control$', second, re.I):
        return [E('robbery', target=C.Filter(types=('creature', 'planeswalker') if match.group(1) else ('creature',)))], 2
    match = re.match(r'^discard (?:all the cards in )?your hand, then draw (?:' + _N + r' cards|(that many) cards( plus one)?)$', re.sub(r' in your hand, then', ' in your hand, then', first).replace('all the cards in your hand', 'your hand'), re.I)
    if match:
        amount = C.number(match.group(1)) if match.group(1) else -1
        return ([E('refill', amount=amount, take=1 if match.group(3) else 0)], 1) if amount else (None, 0)
    if re.match(r'^choose two target creatures controlled by different players$', first, re.I) and re.match(r"^return those creatures to their owners' hands$", second, re.I):
        return [E('spread', riders=[E('remove', how='bounce', target=C.Filter(types=('creature',), controller=side)) for side in ('opp', 'you')])], 2
    match = re.match(r'^each player mills ' + _N + r' cards$', first, re.I)
    if match and C.number(match.group(1)):
        made = re.match(r'^for each creature card put into a graveyard this way, you (create .+)$', second, re.I)
        token = C.parse_token(made.group(1)) if made else None
        if token:
            return [E('summons', amount=C.number(match.group(1)), token=token)], 2
    if re.match(r'^choose any target, then choose another target for each time this spell was kicked$', first, re.I):
        match = re.match(r'^~ deals ' + _N + r' damage to each of them$', second, re.I)
        if match and C.number(match.group(1)):
            return [E('damage', amount=C.number(match.group(1)), to='any')], 2
    match = re.match(r"^for each creature your opponents control, (create a (\d+)/(\d+) .+?creature token)$", first, re.I)
    if match and re.match(r'^each of those tokens fights a different one of those creatures$', second, re.I):
        token = C.parse_token(match.group(1))
        return ([E('predation', token=token)], 2) if token else (None, 0)
    match = re.match(r'^(?:then )?discard (' + _N[1:-1] + r') cards unless you discard an? (.+) card$', first, re.I) \
        or re.match(r'^(?:then )?that player discards (' + _N[1:-1] + r') cards unless they discard an? (.+) card$', first, re.I)
    if match and C.number(match.group(1)) and position:
        flt = P.card_group(match.groups()[-1])
        return ([E('discard_or', amount=C.number(match.group(1)), target=flt)], 1) if flt is not None else (None, 0)
    match = re.match(r'^For each opponent, gain control of up to one target (.+?) that player controls until end of turn$', first, re.I)
    if match and re.match(r'^untap those creatures$', second, re.I) and re.match(r'^they gain haste until end of turn$', third, re.I):
        flt = P.group(match.group(1))
        return ([E('perfoe', riders=[E('steal', target=flt, until=True, optional=True), E('untap', on='self', about='last'),
                                     E('boost', on='self', about='last', keywords=('haste',))])], 3) if flt is not None else (None, 0)
    if re.match(r'^tap target creature$', first, re.I):
        match = re.match(r'^if (.+?), exile that creature$', second, re.I)
        need = C.read_need(match.group(1)) if match else None
        if need:
            flt = C.Filter(types=('creature',))
            return [E('either', need=None, count=need, modes=[[E('remove', how='exile', target=flt)], [E('tap', amount=1, on='target', target=flt)]])], 2
    match = re.match(r'^exile target (.+)$', first, re.I)
    if match and re.match(r"^each player other than its controller creates a token that's a copy of it$", second, re.I):
        flt = C.parse_target(match.group(1))
        return ([E('fracture', how='exile', target=flt)], 2) if flt is not None else (None, 0)
    match = re.match(r'^as an additional cost to cast this spell, pay x life$', first, re.I)
    if match and re.match(r'^all creatures get -x/-x until end of turn$', second, re.I):
        return [E('deluge')], 2
    match = re.match(r'^(?:if (?P<a>.+?), instead (?P<b>.+)|(?P<c>return that card .+) instead if (?P<d>.+))$', second, re.I)
    if match:
        other = match.group('b') or ''
        if match.group('c'):
            if not re.match(r'^return that card from your graveyard to the battlefield$', match.group('c'), re.I):
                return None, 0
            other = re.sub(r'to your hand$', 'to the battlefield', first)
        need = C.read_need(match.group('a') or match.group('d'))
        plain, more = C.parse_sentences([first]), C.parse_sentences(smooth([other[:1].upper() + other[1:]]))
        if need and plain[0] and more[0] and not plain[1] and not more[1] and not any(effect.cost for effect in plain[0] + more[0]):
            return [E('either', count=need, modes=[more[0], plain[0]])], 2
    return None, 0


# ---------------------------------------------------------------- uma frase so
_CULLS = (
    (re.compile(r"^destroy all creatures that aren't enchanted$", re.I), dict(how='destroy', who='bare', target=C.Filter(types=('creature',)))),
    (re.compile(r'^destroy all creatures with no counters on them$', re.I), dict(how='destroy', who='clean', target=C.Filter(types=('creature',)))),
    (re.compile(r"^return each creature without a \+1/\+1 counter on it to its owner's hand$", re.I), dict(how='bounce', who='no plus', target=C.Filter(types=('creature',)))),
    (re.compile(r'^each player sacrifices all permanents they control that are one or more colors$', re.I), dict(how='sacrifice', who='colored', target=C.Filter())),
    (re.compile(r"^put all creatures on the bottom of their owners' libraries$", re.I), dict(how='bottom', who='all', target=C.Filter(types=('creature',)))),
    (re.compile(r'^each creature deals damage to itself equal to its power$', re.I), dict(how='damage', who='own power', target=C.Filter(types=('creature',)))),
    (re.compile(r"^destroy all creatures with power greater than target creature's power$", re.I), dict(how='destroy', who='above', target=C.Filter(types=('creature',)))),
    (re.compile(r'^exile each creature with power greater than the number of cards in your hand$', re.I), dict(how='exile', who='over hand', target=C.Filter(types=('creature',)))),
    (re.compile(r'^exile each creature with power less than the number of cards in your hand$', re.I), dict(how='exile', who='under hand', target=C.Filter(types=('creature',)))),
)
_GOAD = re.compile(r"^goad (?:(all|each) creatures?|(up to (one|two|three) )?target creatures?)"
                   r"( you don't control| your opponents control| an opponent controls| (?:that|defending|target) player controls)?$", re.I)
_SAC_OWN = re.compile(r'^sacrifice (?:an?|' + _N + r') ([a-z]+)$', re.I)


def parse(text):
    """Uma frase inteira -> Effect, ou None."""
    match = re.match(r'^if (.+?), destroy all other creatures$', text, re.I)
    if match:                             # Martial Coup, White Sun's Twilight: as fichas recem-criadas ficam
        need = C.read_need(match.group(1))
        return E('cull', how='destroy', who='others', target=C.Filter(types=('creature',)), need=need) if need else None
    for pattern, fields in _CULLS:
        if pattern.match(text):
            return E('cull', **fields)
    match = _GOAD.match(text)
    if match:
        whose = (match.group(4) or '').strip().lower()
        who = 'event' if whose.startswith(('that', 'defending')) else 'target' if whose.startswith('target') else ''
        if who == 'event' and not (P.knows('player') or P.knows('defending')):
            return None
        return E('goad', amount=C.number(match.group(3)) if match.group(3) else 1, on='all' if match.group(1) else 'target', who=who,
                 optional=bool(match.group(2)))
    if re.match(r'^goad (?:it|that creature|them|those creatures)$', text, re.I):
        return E('goad', on='last')
    low = text.lower()
    if low in _BARE:
        return E(*_BARE[low][:1], how=_BARE[low][1])
    match = re.match(r'^that player draws ' + _N + r' cards?$', low)
    if match and C.number(match.group(1)) and P.knows('player'):
        return E('each_draw', who='event', amount=C.number(match.group(1)))
    if low == 'that player loses half their life, rounded up' and P.knows('player'):
        return E('halve', who='event')
    match = re.match(r'^return another target (.+?) from your graveyard to (your hand|the battlefield)$', text, re.I)
    if match:
        effect = C.parse_effect('Return target %s from your graveyard to %s' % match.groups())
        return replace(effect, target=replace(effect.target, others=True)) if effect is not None and effect.target is not None else None
    match = re.match(r'^create an? (tapped )?X/X (.+?), where X is (.+)$', text, re.I)
    if match:
        spec = P.count(match.group(3))
        token = C.parse_token('create a %s%d/%d %s' % (match.group(1) or '', P.COUNT_MARK, P.COUNT_MARK, match.group(2)))
        return E('sized', token=token, count=spec) if spec is not None and token is not None else None
    match = re.match(r'^return an? (.+?) card at random from your graveyard to your hand$', text, re.I)
    if match:
        flt = P.card_group(match.group(1))
        return E('lucky', target=flt, to='hand') if flt is not None else None
    if low == 'cascade':
        return E('cascade')
    if low == 'populate':
        return E('extra', riders=[E('clone', amount=1, on='target', target=C.Filter(types=('creature',), controller='you', token=True))])
    if low == 'each player discards their hand, then draws cards equal to the greatest number of cards a player discarded this way':
        return E('wheel', amount=-1, how='discard')
    if low == 'target creature you control deals damage equal to its power to each other creature and each opponent':
        return E('ignition')
    if re.match(r'^(?:each|target) opponent sacrifices a creature with the greatest power among creatures (?:that player controls|they control)$', low):
        return E('max_edict', who='each_opp' if low.startswith('each') else 'target')
    if low == 'each opponent draws a card, then you draw a card for each opponent who drew a card this way':
        return E('deal')
    if low == 'draw cards equal to the number of cards in your hand, then discard a card for each card drawn this way':
        return E('excavate')
    if low == 'put all creature cards from all graveyards onto the battlefield under your control':
        return E('raise_all', target=C.Filter(types=('creature',)), who='me')
    if low == "return all artifact and enchantment cards from all graveyards to the battlefield under their owners' control":
        return E('raise_all', target=C.Filter(types=('artifact', 'enchantment')), who='owners')
    if low == 'return any number of permanent cards with different names from your graveyard to the battlefield':
        return E('regrow', amount=99, target=C.Filter(exclude=('instant', 'sorcery')), to='battlefield', how='names')
    if low == "add {r} for each card in target opponent's hand":
        return E('counted', count=('foe hand', '', 0), riders=[E('mana', amount=1, keywords=('R',))], how='each')
    match = re.match(r"^for each token you control, create a token that's a copy of that permanent$", low)
    if match:
        return E('legion', target=C.Filter(token=True, controller='you'))
    if low == "for each creature target player controls, create a token that's a copy of that creature":
        return E('legion', target=C.Filter(types=('creature',)), who='best')
    match = re.match(r'^you may cast an? (?:(.+?) )?spell with mana value (\d+) or less from your hand without paying its mana cost$', low)
    if match:
        flt = P.card_group(match.group(1) or '')
        return E('freebie', target=replace(flt, mv_max=int(match.group(2))), optional=True) if flt is not None else None
    match = re.match(r'^creatures you control have base power and toughness (\d+)/(\d+) until end of turn$', low)
    if match and match.group(1) == match.group(2):
        return E('rebase', amount=int(match.group(1)))
    match = re.match(r'^(each opponent|target opponent|target player|that player|you) gets? ' + _N + r' poison counters?$', low)
    if match and C.number(match.group(2)):
        who = P.who_of(match.group(1))
        return E('poison', amount=C.number(match.group(2)), who=who) if who else None
    match = re.match(r'^draw cards equal to the power of target creature you control$', low)
    if match:
        return E('draws', count=('aim power', C.Filter(types=('creature',), controller='you'), 0))
    match = re.match(r'^~ deals damage to each opponent equal to (the number of .+?) that player controls$', text, re.I)
    if match:
        spec = P.count(match.group(1) + ' you control')
        return E('hurts', count=spec) if spec else None
    # ---- varios alvos obrigatorios: cada um de um tipo, ou N do mesmo grupo
    match = re.match(r'^(destroy|exile) (target .+?, .*and target .+)$', text, re.I)
    if match:
        parts = [part.strip() for part in re.split(r', and |, | and ', match.group(2))]
        flts = [C.parse_target(part[7:]) if part.startswith('target ') else None for part in parts]
        return E('spread', riders=[E('remove', how=match.group(1).lower(), target=flt) for flt in flts]) if all(flts) else None
    match = re.match(r"^(destroy|exile|return) " + _N + r" target (.+?)(?: to their owners' hands)?$", text, re.I)
    if match and C.number(match.group(2)) and (match.group(1).lower() == 'return') == text.endswith("owners' hands"):
        flt, amount = C.parse_target(C._singular(match.group(3))) or P.group(match.group(3)), C.number(match.group(2))
        if flt is None or 'card' in match.group(3):
            return None
        how = {'return': 'bounce'}.get(match.group(1).lower(), match.group(1).lower())
        if amount == C.X_MARK:            # o X escolhido e o numero de alvos: escolher menos e sempre permitido
            return E('remove', how=how, target=flt, amount=amount)
        return E('spread', riders=[E('remove', how=how, target=flt) for _ in range(amount)]) if 2 <= amount <= 8 else None
    match = re.match(r'^(destroy|exile) up to one target (.+?), up to one target (.+?), and up to one target (.+)$', text, re.I)
    if match:
        flts = [C.parse_target(part) for part in match.groups()[1:]]
        return E('spread', optional=True, riders=[E('remove', how=match.group(1).lower(), target=flt, optional=True) for flt in flts]) if all(flts) else None
    match = re.match(r'^for (?:each opponent|any number of opponents), (destroy|exile) (?:up to one )?target (.+?) that player controls$', text, re.I)
    if match:
        flt = C.parse_target(match.group(2))
        return E('perfoe', riders=[E('remove', how=match.group(1).lower(), target=flt, optional=True)]) if flt is not None else None
    match = re.match(r'^(destroy|exile) all (.+?) and all (.+)$', text, re.I)
    if match:
        flts = [C._wipe_group(match.group(index)) for index in (2, 3)]
        return E('wipe', how=match.group(1).lower(), target=C.Filter(alts=tuple(flts))) if all(flts) else None
    match = re.match(r"^(destroy|exile) all (.+?) that aren't legendary$", text, re.I)
    if match:
        flt = C._wipe_group(match.group(2))
        return E('wipe', how=match.group(1).lower(), target=replace(flt, legendary=False)) if flt is not None else None
    # ---- dano em mais de um grupo
    match = re.match(r'^~ deals ' + _N + r' damage to each (.+?) and each planeswalker$', text, re.I)
    if match and C.number(match.group(1)):
        flt = P.group(match.group(2))
        if flt is None or flt.combat or not P._hits_creatures(flt):
            return None
        return E('sweep', amount=C.number(match.group(1)), how='damage', target=C.Filter(alts=(flt, C.Filter(types=('planeswalker',)))), to='walkers')
    match = re.match(r'^put ' + _N + r' -1/-1 counters? on each creature$', text, re.I)
    if match and C.number(match.group(1)):
        return E('mark', amount=C.number(match.group(1)), how='-1/-1', on='group', target=C.Filter(types=('creature',)))
    # ---- proprio
    match = _SAC_OWN.match(text)
    if match and match.group(2).lower().rstrip('s') in ('land', 'creature', 'artifact', 'permanent'):
        flt = C.parse_target(C._singular(match.group(2)))
        amount = C.number(match.group(1)) if match.group(1) else 1
        return E('sacrifice', amount=amount, target=replace(flt, controller='you')) if flt is not None and amount else None
    match = re.match(r'^draw ' + _N + r' cards?, then discard ' + _N + r' cards? at random$', low)
    if match and C.number(match.group(1)):
        return E('draw', amount=C.number(match.group(1)), riders=[E('discard', amount=C.number(match.group(2)) or 1, how='random')])
    match = re.match(r'^you and that player each (create .+)$', text, re.I)
    if match:
        token = C.parse_token(match.group(1))
        return E('group', riders=[E('tokens', amount=token['count'], token=token), E('gift', token=token, who='target')]) if token else None
    match = re.match(r'^you and that player each draw ' + _N + r' cards?$', low)
    if match and C.number(match.group(1)):
        return E('each_draw', amount=C.number(match.group(1)), who='target')
    if low in ('choose an opponent', 'choose target opponent'):
        return E('group')                 # quem e decide a frase seguinte (gift, each_draw): aqui nao acontece nada
    match = re.match(r'^create ((?:an? .+? creature tokens?(?: with [a-z ]+?)?, )+and an? .+? creature tokens?(?: with [a-z ]+)?)$', text, re.I)
    if match:
        tokens = [C.parse_token('create ' + re.sub(r'^and ', '', part.strip())) for part in match.group(1).split(', ')]
        return E('group', riders=[E('tokens', amount=1, token=token) for token in tokens]) if all(tokens) else None
    match = re.match(r'^you (put|return) (.+)$', text, re.I)
    if match:
        return P.parse(match.group(1).capitalize() + ' ' + match.group(2))
    match = re.match(r'^exile ~ with (?:\w+) time counters on it$', low)
    if match:
        return E('group', riders=[E('exile_self'), left_for_person(text)])
    found = chain(text)
    if found:
        return E('group', riders=found)
    # ---- mais buscas, fichas e grupos
    match = re.match(r'^search your library for up to X basic land cards, where X is (.+?), put (?:those cards|them) onto the battlefield( tapped)?, then shuffle$', text, re.I)
    if match:
        return P._with_mark('Search your library for up to %d basic land cards, put them onto the battlefield%s, then shuffle' % (P.COUNT_MARK, match.group(2) or ''),
                            P.count(match.group(1)))
    match = re.match(r'^proliferate ' + _N + r' times$', low)
    if match and C.number(match.group(1)):
        return E('proliferate', amount=C.number(match.group(1)))
    match = re.match(r'^each player sacrifices all (.+?) they control$', text, re.I)
    if match:
        flt = C._wipe_group(match.group(1)) or P.group(match.group(1))
        return E('cull', how='sacrifice', who='all', target=flt) if flt is not None else None
    match = re.match(r"^(return|destroy|exile) all (.+?) target (?:player|opponent) controls(?: to their owner's hand)?$", text, re.I)
    if match:
        flt = C._wipe_group(match.group(2)) or P.group(match.group(2))
        how = {'return': 'bounce'}.get(match.group(1).lower(), match.group(1).lower())
        return E('cull', how=how, who='foe', target=flt) if flt is not None else None
    match = re.match(r'^gain control of (?:all|each) (.+?)( until end of turn)?$', text, re.I)
    if match and 'target' not in text:
        flt = P.group(match.group(1))
        return E('seize', target=flt, until=bool(match.group(2))) if flt is not None else None
    match = re.match(r"^for each (.+), create a token that's a copy of that creature$", text, re.I)
    if match:
        flt = P.group(match.group(1))
        return E('legion', target=flt) if flt is not None and flt.controller == 'you' else None
    match = re.match(r'^tap ' + _N + r' target permanents$', low)
    if match and C.number(match.group(1)):
        return E('tap', amount=C.number(match.group(1)), on='target', target=C.Filter(), optional=True)
    match = re.match(r'^return ((?:up to one target [a-z]+ card, )+and up to one target [a-z]+ card) from your graveyard to your hand$', low)
    if match:
        parts = [C.parse_effect('Return %s from your graveyard to your hand' % part.replace('and ', '').replace('up to one target', 'target')) for part in match.group(1).split(', ')]
        return E('extra', riders=parts) if all(parts) else None
    match = re.match(r'^discover ' + _N + r'$', low)
    if match and C.number(match.group(1)):
        return E('cascade', amount=C.number(match.group(1)) + 1, how='discover')
    match = re.match(r'^each player other than target player creates (.+)$', text, re.I)
    if match:
        token = C.parse_token('create ' + match.group(1))
        return E('dragons', token=token) if token else None
    if low == 'each opponent sacrifices a creature or planeswalker with the greatest mana value among creatures and planeswalkers they control':
        return E('max_edict', who='each_opp', how='mv')
    return None


# ---------------------------------------------------------------- textos de gatilho
_BARE = {                      # palavra-chave escrita por phrases.spell_out: o efeito inteiro e daqui
    'evolve': ('evolve', ''), 'dethrone': ('dethrone', ''), 'persist': ('revive', '-1/-1'), 'undying': ('revive', '+1/+1'),
    'battle cry': ('battlecry', ''), 'mentor': ('mentor', ''), 'vanish': ('vanish', ''),
}
_SMOOTH_TRIGGER = (
    (re.compile(r"(damage to each opponent) and each planeswalker (?:you don't control|they control)\b", re.I), r'\1'),     # planeswalker: a conta do bot nao ataca nenhum
    (re.compile(r'\bdraws? an additional card\b'), lambda m: m.group(0).replace('an additional', 'a')),
    (re.compile(r'\bcreate a Food token or a Treasure token\b', re.I), lambda m: m.group(0)[:6] + ' a Treasure token'),
    (re.compile(r'\b(haste until end of turn) and attacks this combat if able\b'), r'\1'),
    (re.compile(r'^(you )(scry|surveil|mill|investigate)\b', re.I), lambda m: m.group(2).capitalize()),
    (re.compile(r'^creatures target player controls (get \+)', re.I), r'Creatures you control \1'),
    (re.compile(r'^support (\d+)$', re.I), lambda m: 'Put a +1/+1 counter on each of up to %s target creatures' % (
        {'2': 'two', '3': 'three', '4': 'four'}.get(m.group(1), m.group(1)))),
    (re.compile(r'^investigate X times, where X is the number of opponents you have$', re.I), 'Investigate for each opponent you have'),
    (re.compile(r'^choose an opponent\. If that player has more cards in hand than you, draw cards equal to the difference\b', re.I),
     'Draw cards equal to the hand difference'),
)
_ENERGY_WORD = re.compile(r'\byou get ' + _N + r' \{E\}(?!\{)', re.I)
_ATTACKING = re.compile(r" (?:that's|that is|that are) tapped and attacking(?: that (?:player|opponent)(?: or a planeswalker they control)?)?(?=$|, where X is |\. )")
_POWER_OF = re.compile(r'^(?:it|that creature) deals damage equal to its power to ', re.I)


def smooth_trigger(text, event_card=False, attacking=False):
    """O texto de um gatilho do jeito que os padroes conhecem -> (texto, fichas entram atacando?).

    event_card  "it" e a carta do acontecimento (a que entrou): "it deals damage equal to its power" vira a conta dela
    attacking   e um gatilho de ataque: "tapped and attacking" faz sentido"""
    text = text.rstrip('.')
    for pattern, made in _SMOOTH_TRIGGER:
        text = pattern.sub(made, text)
    text = _ENERGY_WORD.sub(lambda m: 'you get ' + '{E}' * (C.number(m.group(1)) or 1), text)
    if event_card:
        text = _POWER_OF.sub("~ deals damage equal to that creature's power to ", text)
    joins = attacking and bool(_ATTACKING.search(text))
    if joins:
        text = _ATTACKING.sub('', text)
        text = re.sub(r'^(create (?:an?|two|three|four|five)) (?=\d)', r'\1 tapped ', text, flags=re.I)
    return text, joins


# ==================================================================== o tipo escolhido no lugar da marca
def retype(value, word):
    if value == CHOSEN:
        return word
    if isinstance(value, C.Filter):
        return replace(value, subtypes=retype(value.subtypes, word), not_subtypes=retype(value.not_subtypes, word),
                       alts=tuple(retype(alt, word) for alt in value.alts))
    if isinstance(value, C.Effect):
        return replace(value, target=retype(value.target, word), count=retype(value.count, word),
                       riders=[retype(rider, word) for rider in value.riders])
    if isinstance(value, tuple):
        return tuple(retype(item, word) for item in value)
    return value


def tribe_for(brain, view, effect):
    """(tipo, valor): o tipo de criatura com que a magica rende mais."""
    from .effects import creature_type_choice, value_of
    words = [creature_type_choice(view)] + [word for perm in view.creatures(view.me) for word in perm.info.subtypes]
    best = ('', NEG)
    for word in list(dict.fromkeys(word for word in words if word))[:8]:
        total = _sum(value_of(brain, view, retype(rider, word)) for rider in effect.riders)
        if not best[0] or total > best[1]:
            best = (word, total)
    return best


# ==================================================================== quem cada limpeza pega
def cull_hits(brain, view, effect, floor=None):
    me = view.me
    found = [perm for perm in view.field if filter_match(effect.target, perm, me)]
    if effect.how == 'destroy':
        found = [perm for perm in found if not perm.has('indestructible')]
    who = effect.who
    if who in ('odd mv', 'odd power', 'number', 'foe'):
        if who == 'number':
            pools = [[perm for perm in found if 'power' not in perm.unknown and perm.power >= n] for n in range(11)]
        elif who == 'foe':
            pools = [[perm for perm in found if perm.seat == other.seat] for other in view.opponents()]
        else:
            of = (lambda perm: V._stat(perm, 'mv')) if who == 'odd mv' else (lambda perm: perm.power)
            pools = [[perm for perm in found if of(perm) % 2 == odd and (who == 'odd mv' or 'power' not in perm.unknown)] for odd in (0, 1)]
        return max(pools, key=lambda pool: _net(view, pool), default=[])
    if who == 'bare':
        return [perm for perm in found if not any(extra.info.aura for extra in perm.attachments)]
    if who == 'clean':
        return [perm for perm in found if not any(V._count(value) > 0 for value in (perm.counters or {}).values())]
    if who == 'no plus':
        return [perm for perm in found if V._count((perm.counters or {}).get('+1/+1')) <= 0]
    if who == 'colored':
        return [perm for perm in found if perm.colors]
    if who == 'own power':
        return [perm for perm in found if 'power' not in perm.unknown and perm.power > 0 and perm.dies_to(perm.power) and not perm.has('indestructible')]
    if who in ('over hand', 'under hand'):
        size = len(view.hand)
        return [perm for perm in found if 'power' not in perm.unknown and (perm.power > size if who == 'over hand' else perm.power < size)]
    if who == 'but one':
        keep = max((perm for perm in found if perm.seat == me), key=creature_value, default=None)
        return [perm for perm in found if perm is not keep]
    if who == 'tragic':
        kept = []
        for seat in view.seats.values():
            for kind in ('artifact', 'creature', 'enchantment', 'planeswalker'):
                options = [perm for perm in found if perm.seat == seat.seat and kind in perm.types]
                if options:       # um de cada tipo; a mesma permanente pode servir para dois: dos outros, a que menos vale
                    kept.append(max(options, key=perm_value) if seat.seat == me else min(options, key=perm_value))
        return [perm for perm in found if not any(perm is other for other in kept)]
    if who in ('above', 'below'):
        if floor is None:
            floor = above_floor(brain, view, effect)
        if who == 'below':
            return [perm for perm in found if floor is not None and 'power' not in perm.unknown and perm.power < floor.power]
        return [perm for perm in found if floor is not None and 'power' not in perm.unknown and perm.power > floor.power]
    return found


def above_floor(brain, view, effect):
    """Fell the Mighty: a criatura alvo cujo poder separa melhor o que morre."""
    options = [perm for perm in legal_targets(view, C.Filter(types=('creature',), controller='you' if effect.who == 'below' else 'any'), view.me) if 'power' not in perm.unknown]
    return max(options, key=lambda perm: _net(view, cull_hits(brain, view, effect, perm)), default=None)


def _net(view, hit):
    return sum(-perm_value(perm) if perm.seat == view.me else perm_value(perm) for perm in hit)


def _wipe_worth(brain, view, hit):
    """A mesma barra das outras limpezas (Brain.wipe_value) para uma lista ja escolhida."""
    if not any(perm.seat != view.me for perm in hit):
        return NEG
    net = _net(view, hit) - 1.5
    pressure = getattr(brain, 'pressure', None)
    if callable(pressure) and net > -6 and pressure(view) >= 1.0:
        return max(net, 1.0) + 5.0
    return net if net >= brain.wipe_margin else HOLD


def shrink_choice(brain, view):
    """Toxic Deluge: (X, valor) com o preco em vida descontado; (0, HOLD ou NEG) se nenhum X vale."""
    best, saw = (0, NEG), False
    life = view.my.life
    for x in range(1, min(16, life)):
        value = brain.wipe_value(view, None, 'damage', x)
        if value <= NEG / 2:
            continue
        saw = True
        if value == HOLD:
            continue
        value -= x * life_weight(life) * 0.6
        if value > best[1] and life - x >= 1:
            best = (x, value)
    return best if best[0] and best[1] > 0 else (0, HOLD if saw else NEG)


def ignition_choice(brain, view):
    best = (None, 0.0, [])
    for own in legal_targets(view, C.Filter(types=('creature',), controller='you'), view.me):
        power = 0 if 'power' in own.unknown else own.power
        if power <= 0:
            continue
        dead = [perm for perm in view.field if perm.is_creature and perm is not own and not perm.has('indestructible')
                and (perm.dies_to(power) or own.has('deathtouch'))]
        worth = _net(view, dead) + sum(brain.face_value(view, power, other.seat) for other in view.opponents())
        if worth > best[1]:
            best = (own, worth, dead)
    return best


def spread_plan(brain, view, effect):
    """[(remocao, permanente)] com um alvo diferente para cada uma, ou None se falta alvo obrigatorio."""
    from .effects import own_matching
    used, plan = [], []
    for part in effect.riders:
        options = [perm for perm in brain.removal_candidates(view, part) if not any(perm is other for other in used)]
        if options:
            target = max(options, key=lambda perm: brain.target_value(view, perm))
        else:
            own = [] if part.optional else [perm for perm in legal_targets(view, part.target, view.me, part.how)
                                            if perm.seat == view.me and not any(perm is other for other in used)]
            if not own:
                if part.optional:
                    continue
                return None
            target = min(own, key=perm_value)
        used.append(target)
        plan.append((part, target))
    return plan


def castable_free(view, target):
    """Cartas da mao que da para conjurar de graca: o bot sabe jogar, sem X e sem custo adicional."""
    return [card for card in view.hand if free_ok(card.info) and C.card_matches(target, card.info)]


def free_ok(info):
    return not info.is_land and info.playable and not info.x_count and not info.reactive and not any(effect.cost for effect in info.effects)


def free_worth(brain, view, card):
    from .effects import card_wish
    info = card.info
    if info.is_permanent:
        return card_wish(view, card, 'battlefield')
    if info.modes:
        return max(brain.spell_value(view, mode) for mode in info.modes)
    return brain.spell_value(view, info.effects)


def biggest(view, seat, effect):
    """As criaturas de maior poder (ou criaturas e planeswalkers de maior valor de mana) de um assento."""
    if effect.how == 'mv':
        pool = [perm for perm in view.of(seat) if perm.is_creature or 'planeswalker' in perm.types]
        return [perm for perm in pool if V._stat(perm, 'mv') == max(V._stat(other, 'mv') for other in pool)]
    pool = view.creatures(seat)
    return [perm for perm in pool if perm.power == max(other.power for other in pool)]


def _owner(perm):
    seat = getattr(perm, 'owner_seat', None)
    return perm.seat if seat is None else seat


# ==================================================================== aplicacao
class Families(gadgets.Gadgets, repeats.Repeats, motors.Motors, plunder.Plunder, common.Common, wider.Wider):
    """Aplicadores (mistura de deeds.Deeds, que e mistura de effects.Applier)."""
    hit = ()               # as permanentes que a ultima limpeza tirou, como estavam

    # ---- em volta de outros efeitos
    def do_left(self, effect, spell):
        self.todo.append('%s: %s — %s' % (self.actor.nick, self.source, effect.how.replace('~', self.source)))

    def do_gate(self, effect, spell):
        pass

    def do_extra(self, effect, spell):
        for part in effect.riders:
            self.one(part, False)

    def do_either(self, effect, spell):
        from .effects import need_met
        for part in effect.modes[0 if need_met(self.view(), effect.count) else 1]:
            self.one(part, spell)

    def do_tribal(self, effect, spell):
        word, _ = tribe_for(self.brain, self.view(), effect)
        if not word:
            self.parts.append('não havia tipo de criatura para escolher')
            return
        self.parts.append('escolheu o tipo %s' % word)
        for part in effect.riders:
            self.one(retype(part, word), spell)

    def do_goad(self, effect, spell):
        from . import limits
        view = self.view()
        hit = goad_hits(self.brain, view, effect, self.event, self.last)
        if not hit:
            if spell:
                self.parts.append('não havia criatura para incitar')
            return
        self.last = [perm.id for perm in hit]
        limits.goad(self.game_id, self.last, self.seat, view.turn)
        for perm in hit[:3]:
            self.show(perm)
        self.parts.append('incitou %s: até o próximo turno de %s, %s de atacar, e outro jogador se puder' % (
            ', '.join('%s (de %s)' % (perm.name, self.nick(view, perm.seat)) for perm in hit[:5]) + (' e mais %d' % (len(hit) - 5) if len(hit) > 5 else ''),
            self.actor.nick, 'tem' if len(hit) == 1 else 'têm'))

    def do_perfoe(self, effect, spell):
        """"For each opponent, ... that player controls": uma vez contra cada um."""
        done = len(self.parts)
        for other in self.view().opponents():
            for part in effect.riders:
                if part.target is None:
                    self.one(part, False)
                    continue
                view = self.view()
                options = [perm for perm in legal_targets(view, part.target, view.me, part.how if part.kind == 'remove' else '') if perm.seat == other.seat]
                self.last = []
                if not options:
                    continue
                target = max(options, key=lambda perm: self.brain.target_value(view, perm))
                if part.kind == 'remove':
                    self.take_away(view, target, part)
                else:
                    self.borrow(view, target)
        if len(self.parts) == done and spell:
            self.parts.append('não havia alvo')

    def borrow(self, view, target):
        self.ok('move_card', {'object_id': target.id, 'zone': 'battlefield', 'target_seat': self.seat})
        S.mark_fresh(self.game_id, self.seat, [target.id])
        self.show(target)
        self.last = [target.id]
        self.parts.append('tomou o controle de %s (de %s) até o fim do turno' % (target.name, self.nick(view, target.seat)))
        self.schedule({'when': 'end', 'what': 'give_back', 'ids': [target.id], 'seat': target.seat})

    def take_away(self, view, target, effect):
        """Tira UMA permanente ja escolhida, com os acompanhamentos do efeito."""
        from .effects import VERB, remove_perm, whose
        self.that, self.that_how = target, effect.how
        zone = remove_perm(self.actor, target, effect.how, self.inner)
        self.show(target)
        self.parts.append('%s %s%s%s' % (VERB[effect.how], target.name, whose(view, target, self.seat),
                                         ' (comandante: volta para a zona de comando)' if zone == 'command' else ''))
        for rider in effect.riders:
            self.rider(view, target, rider)

    def do_fracture(self, effect, spell):
        """Fractured Identity: cada jogador menos o dono do momento fica com uma copia, e a permanente e exilada."""
        view = self.view()
        target = self.brain.removal_target(view, effect)
        if target is None:
            self.parts.append('não havia alvo')
            return
        for seat in [other.seat for other in view.seats.values() if other.alive and other.seat != target.seat]:
            actor = self.actor if seat == self.seat else actor_for_seat(view.game, seat)
            result = actor.ok('copy_object', {'object_id': target.id, 'count': 1}, inner=self.inner)
            ids = [str(item) for item in result.get('token_ids') or result.get('created') or ()]
            if view.seats[seat].is_bot and ids:
                S.mark_fresh(self.game_id, seat, ids)
        self.take_away(view, target, effect)
        self.parts.append('os outros jogadores receberam uma cópia dela')

    def do_spread(self, effect, spell):
        view = self.view()
        plan = spread_plan(self.brain, view, effect)
        if not plan:
            self.parts.append('não havia alvos suficientes')
            return
        for part, target in plan:
            self.take_away(view, target, part)

    # ---- palavras-chave que sao um gatilho
    def do_evolve(self, effect, spell):
        view = self.view()
        me, other = view.perm(self.self_id), view.perm(self.event.get('card'))
        if me is None or other is None or not me.is_creature or not other.is_creature or me.unknown or other.unknown:
            return
        if other.power > me.power or other.toughness > me.toughness:
            self.ok('add_counter', {'object_id': me.id, 'counter_type': '+1/+1'})
            self.parts.append('%s evoluiu (marcador +1/+1)' % me.name)

    def do_dethrone(self, effect, spell):
        view = self.view()
        target = view.seats.get(self.event.get('player'))
        if target is not None and target.life >= max(seat.life for seat in view.seats.values() if seat.alive):
            self.ok('add_counter', {'object_id': self.self_id, 'counter_type': '+1/+1'})
            self.parts.append('atacou quem tem mais vida: marcador +1/+1')

    def do_revive(self, effect, spell):
        """Persist / undying: volta se nao tinha o marcador ao morrer."""
        if V._count((self.event.get('counters') or {}).get(effect.how)) > 0:
            return
        self.do_return_self(replace(effect, kind='return_self', amount=1), spell)

    def _fellow_attackers(self):
        view = self.view()
        found = [view.perm(item) for item in self.event.get('attackers') or ()]
        return view, [perm for perm in found if perm is not None and perm.is_creature and perm.id != str(self.self_id)]

    def do_battlecry(self, effect, spell):
        from .effects import pump_perm, some_names
        view, others = self._fellow_attackers()
        for perm in others:
            pump_perm(self.game_id, perm.id, view.turn, 1, 0)
        if others:
            self.parts.append('%s +1/+0 até o fim do turno' % some_names(others))

    def do_mentor(self, effect, spell):
        view, others = self._fellow_attackers()
        me = view.perm(self.self_id)
        weaker = [perm for perm in others if me is not None and not me.unknown and not perm.unknown and perm.power < me.power]
        if weaker:
            best = max(weaker, key=creature_value)
            self.ok('add_counter', {'object_id': best.id, 'counter_type': '+1/+1'})
            self.show(best)
            self.parts.append('marcador +1/+1 em %s' % best.name)

    def do_vanish(self, effect, spell):
        """Vanishing: tira um marcador de tempo; ao tirar o ultimo, sacrifica."""
        me = self.view().perm(self.self_id)
        have = V._count(me.counters.get('time')) if me is not None else 0
        if have <= 0:
            return
        self.ok('remove_counter', {'object_id': me.id, 'counter_type': 'time'})
        if have > 1:
            self.parts.append('tirou um marcador de tempo (sobram %d)' % (have - 1))
        elif self.do_sac_self(E('sac_self'), spell) is not False:
            self.parts.append('acabaram os marcadores de tempo')

    def do_halve(self, effect, spell):
        view = self.view()
        for seat in self.seats_for(view, effect.who):
            amount = (max(0, view.seats[seat].life) + 1) // 2
            self.life(seat, -amount)
            self.parts.append('%s perdeu metade da vida (%d)' % (self.nick(view, seat), amount))

    def do_sized(self, effect, spell):
        n = max(0, min(count_value(self.view(), self.seat, effect.count), 999))
        if n:                                 # 0/0 morreria na hora
            self.do_tokens(replace(effect, kind='tokens', token={**effect.token, 'power': str(n), 'toughness': str(n)}), spell)

    def do_lucky(self, effect, spell):
        cards = [card for card in self.view().graveyard if C.card_matches(effect.target, card.info)]
        if not cards:
            return
        card = self.brain.rng.choice(cards)
        self.ok('move_card', {'object_id': card.id, 'zone': 'hand'})
        self.show(card)
        self.last = [card.id]
        self.parts.append('voltou para a mão, ao acaso: %s' % card.name)

    # ---- acompanhamentos de uma remocao (self.that = a permanente, como estava)
    def do_warp(self, effect, spell):
        """Chaos Warp: o dono revela a carta do topo e, se for permanente, ela entra em campo."""
        view = self.view()
        seat = _owner(self.that)
        card = self.top_of(view, seat)
        if card is None:
            return
        self.show(card)
        if not card.info.is_permanent:
            self.parts.append('%s revelou %s, que não é permanente' % (self.nick(view, seat), card.name))
            return
        self.parts.append('%s revelou %s e pôs em campo' % (self.nick(view, seat), card.name))
        self.enter_for(view, card, seat)

    def top_of(self, view, seat):
        from game.models import GameObject
        if seat not in view.seats:
            return None
        obj = GameObject.objects.filter(game=view.game, owner=view.seats[seat].gp, zone='library').order_by('zone_position').first()
        return next(iter(zone_cards(view, [obj], seat)), None) if obj is not None else None

    def enter_for(self, view, card, seat, tapped=False):
        """Uma carta entra em campo sob o controle do dono dela (o "ao entrar" dos outros bots e dos gatilhos deles)."""
        if seat == self.seat:
            self.arrive(card, tapped=tapped)
            return
        self.ok('move_card', {'object_id': card.id, 'zone': 'battlefield'})
        if tapped or card.info.enters_tapped:
            self.ok('bot_tap', {'object_ids': [card.id], 'tapped': True})
        if view.seats[seat].is_bot:
            S.mark_fresh(self.game_id, seat, [card.id])

    def do_manifest(self, effect, spell):
        view, seat = self.view(), self.that.seat
        card = self.top_of(view, seat)
        if card is None:
            return
        self.ok('move_card', {'object_id': card.id, 'zone': 'battlefield', 'face_down': True})
        if view.seats[seat].is_bot:
            S.mark_fresh(self.game_id, seat, [card.id])
        self.parts.append('%s manifestou a carta do topo da biblioteca (2/2 virada para baixo)' % self.nick(view, seat))

    def do_owner_draws(self, effect, spell):
        view = self.view()
        seat = _owner(self.that)
        actor = self.actor if seat == self.seat else actor_for_seat(view.game, seat)
        for _ in range(effect.amount):
            (actor.inner if self.inner else actor.act)('draw_card', {})
        self.parts.append('%s comprou %d carta%s' % (self.nick(view, seat), effect.amount, '' if effect.amount == 1 else 's'))

    def do_dues(self, effect, spell):
        """Phthisis: quem controlava a criatura perde vida igual a poder mais resistencia."""
        gone = self.that
        amount = max(0, gone.power) + max(0, gone.toughness)
        if amount and not gone.unknown:
            self.life(gone.seat, -amount)
            self.parts.append('%s perdeu %d de vida' % (self.nick(self.view(), gone.seat), amount))
        elif gone.unknown:
            self.todo.append('%s perde vida igual ao poder mais a resistência de %s' % (self.nick(self.view(), gone.seat), gone.name))

    def do_namesakes(self, effect, spell):
        from .effects import remove_perm, some_names
        view, gone = self.view(), self.that
        how = getattr(self, 'that_how', 'destroy')
        same = [perm for perm in view.field if perm.name == gone.name and not perm.face_down
                and not (how == 'destroy' and perm.has('indestructible'))]
        for perm in same:
            remove_perm(self.actor, perm, how, self.inner)
            self.show(perm)
        if same:
            self.parts.append('e as outras de mesmo nome: %s' % some_names(same))

    # ---- limpezas
    def do_cull(self, effect, spell):
        from .effects import VERB, remove_perm, some_names
        view = self.view()
        hit = [perm for perm in cull_hits(self.brain, view, effect) if effect.who != 'others' or perm.id not in self.last]
        if not hit:
            self.parts.append('não havia o que tirar do campo')
            return
        for perm in hit:
            if effect.how == 'sacrifice':
                self.bury(perm)
            else:
                remove_perm(self.actor, perm, effect.how, self.inner)
                self.show(perm)
        self.hit = tuple(hit)
        self.parts.append('%s %s' % ({'sacrifice': 'fez sacrificar', **VERB}[effect.how], some_names(hit, 8)))
        for rider in effect.riders:
            self.one(rider, False)

    def do_seize(self, effect, spell):
        """Controle de um grupo inteiro (ate o fim do turno, ou de vez)."""
        view = self.view()
        mine = [perm for perm in view.field if filter_match(effect.target, perm, self.seat)]
        taken = [perm for perm in mine if perm.seat != self.seat]
        for perm in taken:
            self.ok('move_card', {'object_id': perm.id, 'zone': 'battlefield', 'target_seat': self.seat})
            self.show(perm)
        S.mark_fresh(self.game_id, self.seat, [perm.id for perm in taken])
        if effect.until:
            for seat in {perm.seat for perm in taken}:
                self.schedule({'when': 'end', 'what': 'give_back', 'ids': [perm.id for perm in taken if perm.seat == seat], 'seat': seat})
        self.last = [perm.id for perm in mine]
        if effect.how == 'haste' and mine:
            from .effects import pump_many
            self.ok('bot_tap', {'object_ids': self.last, 'tapped': False})
            pump_many(self.game_id, self.last, view.turn, 0, 0, ('haste',))
        from .effects import some_names
        self.parts.append('tomou o controle de %s%s' % (some_names(taken, 8) if taken else 'nada', ' até o fim do turno' if taken and effect.until else ''))

    def do_robbery(self, effect, spell):
        view = self.view()
        for seat in [other.seat for other in view.seats.values() if other.alive]:
            pile = [card for card in raise_all_cards(view, effect) if card.seat == seat]
            if pile:
                card = max(pile, key=_grave_worth)
                self.take_from_grave(card)
                self.parts.append('pôs em campo %s (do cemitério de %s)' % (card.name, self.nick(view, seat)))

    def do_refill(self, effect, spell):
        hand = list(self.view().hand)
        self.drop(hand)
        self.hit = tuple(hand)
        amount = effect.amount if effect.amount >= 0 else len(hand) + effect.take
        if amount:
            self.do_draw(E('draw', amount=amount), spell)

    def do_dragons(self, effect, spell):
        """"Each player other than target player creates ...": quem fica sem a ficha e o oponente mais perigoso."""
        view = self.view()
        out = left_out(self.brain, view)
        self.do_tokens(E('tokens', amount=effect.token['count'], token=effect.token), spell)
        for other in view.opponents():
            if other.seat != out:
                ids = self.make_tokens(effect.token, for_seat=other.seat)
                if other.is_bot:
                    S.mark_fresh(self.game_id, other.seat, ids)
        if out is not None:
            self.parts.append('todos menos %s receberam a ficha' % self.nick(view, out))

    def do_toll(self, effect, spell):
        view = self.view()
        for seat in view.seats.values():
            lost = sum(1 for perm in self.hit if perm.seat == seat.seat)
            if lost and seat.alive:
                self.life(seat.seat, -lost)
                self.parts.append('%s perdeu %d de vida' % (seat.nickname, lost))

    def do_reap(self, effect, spell):
        """Necromantic Selection: volta ao campo, sob o meu controle, a melhor criatura que esta limpeza matou."""
        from game.models import GameObject
        view = self.view()
        ids = [perm.id for perm in self.hit if not perm.is_token]
        found = []
        for obj in GameObject.objects.filter(game=view.game, id__in=ids, zone='graveyard'):
            found.extend(zone_cards(view, [obj], view.seat_of.get(obj.owner_id)))
        found = [card for card in found if card.info.is_creature and not card.info.x_count]
        if found:
            card = max(found, key=creature_value_of_card)
            self.take_from_grave(card)
            self.parts.append('pôs em campo %s' % card.name)

    def take_from_grave(self, card):
        self.show(card)
        if card.seat == self.seat:
            self.arrive(card)
        else:
            self.ok('move_card', {'object_id': card.id, 'zone': 'battlefield', 'target_seat': self.seat})
            S.mark_fresh(self.game_id, self.seat, [card.id])
        self.last = [card.id]

    def do_deluge(self, effect, spell):
        from .effects import pump_many, remove_perm, some_names
        view = self.view()
        x, _ = shrink_choice(self.brain, view)
        if not x:
            self.parts.append('pagou 0 de vida')
            return
        self.life(self.seat, -x)
        dead = [perm for perm in view.field if perm.is_creature and perm.dies_to(x)]
        for perm in dead:
            remove_perm(self.actor, perm, 'damage', self.inner)
            self.show(perm)
        weak = [perm.id for perm in view.field if perm.is_creature and not any(perm is other for other in dead)]
        if weak:
            pump_many(self.game_id, weak, view.turn, -x, -x)
        self.parts.append('pagou %d de vida: cada criatura fica com -%d/-%d%s' % (x, x, x, ' e morreram %s' % some_names(dead, 8) if dead else ''))

    def do_keep_one(self, effect, spell):
        from .effects import remove_perm, some_names
        view = self.view()
        for seat in [other for other in view.seats.values() if other.alive]:
            mine = view.creatures(seat.seat)
            if not mine:
                continue
            if not seat.is_bot and len(mine) > 1:
                self.todo.append('%s escolhe uma criatura; as outras dele %s' % (
                    seat.nickname, 'são destruídas' if effect.how == 'destroy' else 'são sacrificadas'))
                self.parts.append('%s precisa escolher uma criatura para ficar' % seat.nickname)
                continue
            keep = max(mine, key=creature_value)
            rest = [perm for perm in mine if perm is not keep]
            for perm in rest:
                if effect.how == 'sacrifice':
                    self.bury(perm)
                elif not perm.has('indestructible'):
                    remove_perm(self.actor, perm, 'destroy', self.inner)
                    self.show(perm)
            if effect.to:
                self.ok('add_counter', {'object_id': keep.id, 'counter_type': effect.to})
            self.parts.append('%s ficou com %s%s' % (seat.nickname, keep.name, ' e perdeu %s' % some_names(rest) if rest else ''))

    def do_ignition(self, effect, spell):
        from .effects import remove_perm, some_names
        view = self.view()
        own, _, dead = ignition_choice(self.brain, view)
        if own is None:
            self.parts.append('não havia criatura que valesse a pena')
            return
        self.show(own)
        for perm in dead:
            remove_perm(self.actor, perm, 'damage', self.inner)
            self.show(perm)
        for other in view.opponents():
            self.life(other.seat, -own.power)
        self.parts.append('%s causou %d de dano a cada outra criatura e a cada oponente%s' % (
            own.name, own.power, ': morreram %s' % some_names(dead, 8) if dead else ''))

    def do_max_edict(self, effect, spell):
        view = self.view()
        victims = view.opponents()
        if effect.who == 'target':
            victims = sorted(victims, key=lambda other: max((perm.power for perm in view.creatures(other.seat)), default=-1), reverse=True)[:1]
        for victim in victims:
            mine = biggest(view, victim.seat, effect)
            if not mine:
                self.parts.append('%s não tinha o que sacrificar' % victim.nickname)
                continue
            ties = biggest(view, victim.seat, effect)
            if not victim.is_bot and (len(ties) > 1 or effect.how != 'mv' and any('power' in perm.unknown for perm in mine)):
                self.todo.append('%s sacrifica %s entre os dele (a escolha é dele)' % (
                    victim.nickname, 'a criatura ou planeswalker de maior valor de mana' if effect.how == 'mv' else 'uma criatura com o maior poder'))
                self.parts.append('%s precisa sacrificar uma criatura' % victim.nickname)
                continue
            gone = min(ties, key=perm_value)
            self.bury(gone)
            self.parts.append('%s sacrificou %s' % (victim.nickname, gone.name))

    def do_syphon(self, effect, spell):
        """Cada outro jogador descarta (ou sacrifica) e eu ganho uma vez por jogador que tinha o que perder."""
        view = self.view()
        if effect.how == 'hand':
            times = sum(1 for other in view.opponents() if other.hand_count)
            self.do_strip(E('strip', amount=1, who='each_opp'), False)
        else:
            times = sum(1 for other in view.opponents() if any(filter_match(effect.target, perm, None) for perm in view.of(other.seat)))
            self.do_edict(E('edict', amount=1, target=effect.target, who='each_opp'), False)
        from .deeds import times as many
        for part in effect.riders:
            if times:
                self.one(many(part, times), False)

    def do_hurts(self, effect, spell):
        view = self.view()
        for other in view.opponents():
            amount = max(0, count_value(view, other.seat, effect.count))
            if amount:
                self.life(other.seat, -amount)
                self.parts.append('causou %d de dano a %s' % (amount, other.nickname))

    def do_poison(self, effect, spell):
        view = self.view()
        seats = [self.brain.player_target(view, 0)] if effect.who == 'target' else self.seats_for(view, effect.who)
        for seat in seats:
            if seat is None:
                continue
            self.ok('poison', {'target_seat': seat, 'delta': effect.amount})
            self.parts.append('%s recebeu %d marcador%s de veneno' % (self.nick(view, seat), effect.amount, '' if effect.amount == 1 else 'es'))

    # ---- criaturas e fichas
    def do_rebase(self, effect, spell):
        from .effects import pump_perm, some_names
        view = self.view()
        mine = [perm for perm in view.creatures(self.seat) if not perm.unknown]
        for perm in mine:
            base = (2, 2) if perm.face_down else (perm.info.power, perm.info.toughness)
            pump_perm(self.game_id, perm.id, view.turn, effect.amount - base[0], effect.amount - base[1])
        if mine:
            self.parts.append('%s com poder e resistência base %d/%d até o fim do turno' % (some_names(mine), effect.amount, effect.amount))

    def do_predation(self, effect, spell):
        from .effects import remove_perm, some_names
        view = self.view()
        foes = [perm for perm in view.field if perm.is_creature and perm.seat != self.seat]
        if not foes:
            self.parts.append('nenhum oponente tinha criatura')
            return
        ids = self.make_tokens({**effect.token, 'count': min(len(foes), 50)})
        S.mark_fresh(self.game_id, self.seat, ids)
        view = self.view()
        dead, lost = [], 0
        for foe, token_id in zip(foes, ids):
            mine = view.perm(token_id)
            if mine is None:
                continue
            if foe.dies_to(mine.power) and not foe.has('indestructible'):
                remove_perm(self.actor, foe, 'damage', self.inner)
                self.show(foe)
                dead.append(foe)
            if foe.power > 0 and (mine.dies_to(foe.power) or foe.has('deathtouch')):
                remove_perm(self.actor, mine, 'damage', self.inner)
                lost += 1
        self.parts.append('criou %d fichas, uma para lutar com cada criatura: morreram %s%s' % (
            len(ids), some_names(dead, 8) if dead else 'nenhuma', ' e %d ficha%s' % (lost, '' if lost == 1 else 's') if lost else ''))

    def do_legion(self, effect, spell):
        view = self.view()
        sources = legion_sources(view, effect)
        made = []
        for perm in sources[:40]:
            result = self.ok('copy_object', {'object_id': perm.id, 'count': 1})
            made.extend(str(item) for item in result.get('token_ids') or result.get('created') or ())
        if made:
            S.mark_fresh(self.game_id, self.seat, made)
            self.last = made
        self.parts.append('criou %d ficha%s cópia' % (len(made), '' if len(made) == 1 else 's'))

    # ---- cemiterio
    def do_victimize(self, effect, spell):
        from .effects import own_matching, regrow_options, card_wish
        view = self.view()
        options = regrow_options(view, replace(effect, to='battlefield'))
        mine = own_matching(view, C.Filter(types=('creature',)))
        if len(options) < effect.amount or not mine:
            self.parts.append('não havia alvos ou criatura para sacrificar')
            return
        chosen = sorted(options, key=lambda card: card_wish(view, card, 'battlefield'), reverse=True)[:effect.amount]
        paid = min(mine, key=perm_value)
        self.bury(paid)
        self.parts.append('sacrificou %s' % paid.name)
        for card in chosen:
            self.show(card)
            self.arrive(card, tapped=True)
        self.parts.append('devolveu ao campo %s' % ', '.join(card.name for card in chosen))

    def do_raise_all(self, effect, spell):
        from .effects import some_names
        view = self.view()
        back = raise_all_cards(view, effect)
        for card in back:
            if effect.who == 'me':
                self.take_from_grave(card)
            else:
                self.show(card)
                self.enter_for(view, card, card.seat)
        self.parts.append('devolveu ao campo %s' % (some_names(back, 8) if back else 'nada'))

    def do_living_death(self, effect, spell):
        view = self.view()
        flt = E('raise_all', target=C.Filter(types=('creature',)), who='owners')
        back = raise_all_cards(view, flt)
        for perm in [perm for perm in view.field if perm.is_creature]:
            self.bury(perm)
        for card in back:
            self.show(card)
            self.enter_for(view, card, card.seat)
        self.parts.append('todas as criaturas foram sacrificadas e as dos cemitérios voltaram: %s' % (
            ', '.join(card.name for card in back[:8]) + ('...' if len(back) > 8 else '') if back else 'nenhuma'))

    def do_summons(self, effect, spell):
        from game.models import GameObject
        view = self.view()
        found = 0
        for other in view.seats.values():
            if other.alive:
                top = list(GameObject.objects.filter(game=view.game, owner=other.gp, zone='library').order_by('zone_position')[:effect.amount])
                found += sum(1 for card in zone_cards(view, top, other.seat) if card.info.is_creature)
        self.do_mill(E('mill', amount=effect.amount, who='each_player'), spell)
        if found:
            self.do_tokens(E('tokens', amount=found, token={**effect.token, 'count': found}), spell)

    # ---- biblioteca e mao
    def do_piles(self, effect, spell):
        """Fact or Fiction: quem separa e um oponente bot (escolher qual oponente e de quem conjura); eu fico com a melhor pilha."""
        from .effects import card_wish
        view = self.view()
        top = library_cards(view)[:effect.amount]
        divider = next((other for other in view.opponents() if other.is_bot), None)
        if not top or divider is None:
            self.do_left(E('left', how='separar em duas pilhas as cinco cartas do topo: uma vai para a mão, a outra para o cemitério'), spell)
            return
        for card in top:
            self.show(card)
        first, second = [], []
        for card in sorted(top, key=lambda card: card_wish(view, card), reverse=True):
            sums = [sum(card_wish(view, other) for other in pile) for pile in (first, second)]
            (first if sums[0] <= sums[1] else second).append(card)
        best, other = sorted((first, second), key=lambda pile: sum(card_wish(view, card) for card in pile), reverse=True)
        for card in best:
            self.ok('move_card', {'object_id': card.id, 'zone': 'hand'})
        for card in other:
            self.ok('move_card', {'object_id': card.id, 'zone': 'graveyard'})
        self.parts.append('%s separou as cinco do topo; ficou com %s, e foram para o cemitério %s' % (
            divider.nickname, ', '.join(card.name for card in best), ', '.join(card.name for card in other) or 'nenhuma'))

    def do_sift(self, effect, spell):
        from .effects import card_wish
        view = self.view()
        top = library_cards(view)[:effect.amount]
        ranked = sorted(top, key=lambda card: card_wish(view, card), reverse=True)
        if not ranked:
            return
        away = None
        if effect.how == 'play' and len(ranked) > 1:
            # A exilada so vale se for jogada agora: um terreno quando ainda cabe, senao a mais barata das outras
            away = next((card for card in ranked if card.info.is_land and self.land_open(view)), None) or min(ranked[1:], key=lambda card: card.info.cmc)
            ranked = [card for card in ranked if card is not away]
        if effect.how == 'opponent' and len(ranked) > 1:           # um oponente manda uma para o cemiterio: a melhor
            self.ok('move_card', {'object_id': ranked[0].id, 'zone': 'graveyard'})
            for card in ranked[1:]:
                self.ok('move_card', {'object_id': card.id, 'zone': 'hand'})
            self.parts.append('revelou %d cartas: %s foi para o cemitério e o resto para a mão' % (len(top), ranked[0].name))
            return
        self.ok('move_card', {'object_id': ranked[0].id, 'zone': 'hand'})
        if effect.how == 'keep':
            for card in reversed(ranked[1:]):
                self.ok('put_top', {'object_id': card.id})
            self.parts.append('olhou %d cartas, pôs uma na mão e deixou as outras no topo' % len(top))
            return
        for card in ranked[1:] if effect.how == 'play' else ranked[2:]:
            self.ok('put_bottom', {'object_id': card.id})
        self.parts.append('olhou %d cartas e pôs uma na mão' % len(top))
        if away is not None:
            self.ok('move_card', {'object_id': away.id, 'zone': 'exile'})
            self.play_exiled([away])

    def do_excavate(self, effect, spell):
        many = len(self.view().hand)
        if many:
            self.do_draw(E('draw', amount=many), spell)
            self.do_discard(E('discard', amount=many), spell)

    def do_deal(self, effect, spell):
        view = self.view()
        drew = 0
        for other in view.opponents():
            actor = actor_for_seat(view.game, other.seat)
            result = (actor.inner if self.inner else actor.act)('draw_card', {})
            drew += bool(isinstance(result, dict) and result.get('success'))
        self.parts.append('cada oponente comprou uma carta')
        if drew:
            self.do_draw(E('draw', amount=drew), spell)

    def do_discard_or(self, effect, spell):
        """"Discard two cards unless you discard an artifact card": a mais barata para mim das duas saidas."""
        from .effects import card_wish
        view = self.view()
        gone = self.brain.discards(view, min(effect.amount, len(view.hand)))
        fits = [card for card in view.hand if C.card_matches(effect.target, card.info)]
        if fits:
            one = min(fits, key=lambda card: card_wish(view, card))
            if card_wish(view, one) <= sum(max(0.3, card_wish(view, card)) for card in gone):
                gone = [one]
        self.drop(gone)

    def do_summon(self, effect, spell):
        view = self.view()
        many = sum(1 for perm in view.creatures(self.seat) if V.has_subtype(perm, effect.target.subtypes))
        found = []
        for card in library_cards(view):
            if len(found) >= many:
                break
            if C.card_matches(effect.target, card.info) or card.info.every_type and card.info.is_creature:
                found.append(card)
        for card in found:
            self.show(card)
            self.arrive(card)
        self.shuffle()
        self.parts.append('pôs em campo do topo da biblioteca: %s' % (', '.join(card.name for card in found) or 'nada'))

    # ---- conjurar sem ser da mao, ou sem pagar
    def land_open(self, view):
        mine = view.seat_state()
        return view.active_seat == self.seat and (not mine.get('land') or int(mine.get('extra_land') or 0) > 0)

    def do_impulse(self, effect, spell):
        """"Exile the top N cards. You may play them": o bot joga na hora o que der (depois dela ele nao olha o exilio)."""
        top = library_cards(self.view())[:effect.amount]
        for card in top:
            self.show(card)
            self.ok('move_card', {'object_id': card.id, 'zone': 'exile'})
        self.parts.append('exilou do topo %s' % ', '.join(card.name for card in top) if top else 'a biblioteca estava vazia')
        self.own_exiled(len(top))
        self.play_exiled(top)

    def play_exiled(self, cards, lands=True, wild=False, free=False):
        """Joga do exilio o que der. lands: "play" (e nao so "cast"); wild: mana de qualquer cor paga; free: sem pagar. Devolve quantas jogou."""
        from .effects import need_met
        from .mana import Wallet, pay_cost
        view = self.view()
        if view.active_seat != self.seat:
            return 0
        played = 0
        land = next((card for card in cards if card.info.is_land), None) if lands else None
        if land is not None and self.land_open(view):
            def spend(mine):
                if mine.get('land'):
                    mine['extra_land'] = max(0, int(mine.get('extra_land') or 0) - 1)
                mine['land'] = True
            S.change_seat(self.game_id, self.seat, spend)
            self.arrive(land)
            self.parts.append('jogou o terreno %s do exílio' % land.name)
            played += 1
        left = [card for card in cards if free_ok(card.info)]
        for _ in range(len(left)):
            view = self.view()
            wallet = Wallet(view.game, self.actor.gp)
            ready = []
            for card in left:
                cost = (card.info.mana_cost or '').split(' // ')[0]
                worth = free_worth(self.brain, view, card)
                if worth == HOLD:
                    worth = 0.4               # guardar para depois nao da: ou joga agora, ou fica no exilio
                if cost and wild:
                    cost = '{%d}' % card.info.cmc
                if cost and worth > 0 and worth != HOLD and (free or wallet.payable_cost(cost, card.name, keep_life=5, once=True) is not None):
                    ready.append((worth, card, cost))
            if not ready:
                break
            _, card, cost = max(ready, key=lambda item: item[0])
            left = [other for other in left if other is not card]
            if free:
                self.cast_free(card, 'conjurou %s do exílio sem pagar' % card.name)
                played += 1
            elif pay_cost(self.actor, view.game, cost, card.name, keep_life=5, inner=self.inner, once=True):
                self.cast_free(card, 'pagou %s e conjurou %s do exílio' % (cost, card.name))
                played += 1
        return played

    def cast_free(self, card, words):
        """A carta resolve: permanente entra, magica faz o efeito e vai para o cemiterio. O custo ja foi tratado."""
        from . import triggers
        from .effects import Applier
        info = card.info
        self.show(card)
        self.parts.append(words)
        triggers.resolve(str(self.game_id), [{'kind': 'cast', 'seat': self.seat, 'id': card.id, 'name': card.name,
                                              'thing': triggers.thing_of(card)}], inner=self.inner)
        if info.is_permanent:
            self.arrive(card)
            return
        self.ok('move_card', {'object_id': card.id, 'zone': 'graveyard'})
        effects = info.effects
        if info.modes:
            view = self.view()
            effects = max(info.modes, key=lambda mode: self.brain.spell_value(view, mode))
        inner = Applier(self.game_id, self.actor, self.brain, info.name, inner=self.inner)
        inner.self_id = card.id
        inner.run(effects)
        self.parts.extend('%s: %s' % (info.name, part) for part in inner.parts)
        self.marks.extend(inner.marks)
        self.todo.extend(inner.todo)

    def do_freebie(self, effect, spell):
        view = self.view()
        options = [(free_worth(self.brain, view, card), card) for card in castable_free(view, effect.target)]
        options = [item for item in options if item[0] > 0 and item[0] != HOLD]
        if options:
            card = max(options, key=lambda item: item[0])[1]
            self.cast_free(card, 'conjurou %s sem pagar' % card.name)

    def do_cascade(self, effect, spell):
        view = self.view()
        away, found = [], None
        for card in library_cards(view):
            if not card.info.is_land and (card.info.whole_cmc or card.info.cmc) < effect.amount:
                found = card
                break
            away.append(card)
        self.parts.append(('descobrir: revelou %s' if effect.how == 'discover' else 'cascata: revelou %s') % (found.name if found is not None else 'a biblioteca inteira'))
        if found is not None:
            worth = free_worth(self.brain, view, found) if free_ok(found.info) else 0.0
            if worth > 0 and worth != HOLD:
                self.cast_free(found, 'conjurou %s sem pagar' % found.name)
            elif effect.how == 'discover':
                self.show(found)
                self.ok('move_card', {'object_id': found.id, 'zone': 'hand'})
            else:
                self.show(found)
                away.append(found)
        self.brain.rng.shuffle(away)
        for card in away:
            self.ok('put_bottom', {'object_id': card.id})


def _grave_worth(card):
    return creature_value_of_card(card) if card.info.is_creature else 1.0 + 0.55 * card.info.cmc


def left_out(brain, view):
    others = view.opponents()
    return max(others, key=lambda other: sum(perm_value(perm) for perm in view.of(other.seat)), default=None).seat if others else None


def raise_all_cards(view, effect):
    from game.models import GameObject
    found = []
    for seat in view.seats.values():
        if seat.alive:
            for card in zone_cards(view, list(GameObject.objects.filter(game=view.game, owner=seat.gp, zone='graveyard')), seat.seat):
                if C.card_matches(effect.target, card.info) and card.info.is_permanent and not card.info.aura:
                    found.append(card)
    return found


def legion_sources(view, effect):
    if effect.who == 'best':
        sides = [[perm for perm in view.creatures(seat.seat) if not perm.face_down and not (seat.seat == view.me and 'legendary' in perm.types)]
                 for seat in view.seats.values() if seat.alive]
        return max(sides, key=lambda side: sum(perm_value(perm) for perm in side), default=[])
    return [perm for perm in view.of(view.me) if filter_match(effect.target, perm, view.me) and not perm.face_down]


# ==================================================================== quanto vale
def _sum(values):
    values = list(values)
    if any(item <= NEG / 2 for item in values):
        return NEG
    if values and all(item == HOLD for item in values):
        return HOLD
    return sum(0.0 if item == HOLD else item for item in values)


_OWN = frozenset(['goad', 'gate', 'tribal', 'spread', 'refill', 'seize', 'robbery', 'extra', 'perfoe', 'spread', 'cull', 'freebie', 'impulse', 'poison', 'legion'])


def goad_hits(brain, view, effect, event=None, last=()):
    """As criaturas que o bot incita. Em mesa de dois nao ha outro jogador para elas atacarem: nenhuma."""
    if effect.on == 'last':
        return [perm for perm in map(view.perm, last or ()) if perm is not None and perm.is_creature]
    if len(view.opponents()) < 2:
        return []
    creatures = [perm for perm in view.field if perm.is_creature and perm.seat != view.me]
    if effect.who == 'event':
        creatures = [perm for perm in creatures if perm.seat == (event or {}).get('player')]
    if effect.on == 'all':
        if effect.who == 'target':
            best = max(view.opponents(), key=lambda other: sum(perm.power for perm in creatures if perm.seat == other.seat), default=None)
            creatures = [perm for perm in creatures if best is not None and perm.seat == best.seat]
        return [perm for perm in creatures if perm.power > 0]
    options = [perm for perm in legal_targets(view, C.Filter(types=('creature',)), view.me) if perm in creatures]
    picked = []
    while options and len(picked) < max(1, effect.amount):
        target = brain.goad_target(view, options)
        if target is None:
            break
        picked.append(target)
        options.remove(target)
    return picked


def value(brain, view, effect, spell=True):
    """Valor de um tipo daqui, ou None se nao e daqui."""
    from .effects import card_wish, need_met, own_matching, regrow_options, value_of
    kind, me = effect.kind, view.me
    nothing = NEG if spell and not effect.optional else 0.0
    found = gadgets.value(brain, view, effect, spell)
    if found is None:
        found = repeats.value(brain, view, effect)
    if found is None:
        found = motors.value(brain, view, effect)
    if found is None:
        found = plunder.value(brain, view, effect, spell)
    if found is None:
        found = common.value(brain, view, effect, spell)
    if found is None:
        found = wider.value(brain, view, effect, spell)
    if found is not None:
        return found
    if effect.need and not need_met(view, effect.need) and kind in _OWN:
        return NEG if kind == 'gate' else 0.0
    if kind == 'left' or kind in ('warp', 'manifest', 'owner_draws', 'dues', 'namesakes', 'toll', 'reap'):
        return 0.0
    if kind in ('evolve', 'dethrone', 'mentor', 'battlecry'):
        return 1.0
    if kind == 'revive':
        return 2.0
    if kind == 'goad':
        if effect.on == 'last':
            return 0.5
        hit = goad_hits(brain, view, effect, view.__dict__.get('event'))
        return sum(brain.goad_value(view, perm) for perm in hit) if hit else nothing
    if kind == 'vanish':
        return 0.0
    if kind == 'halve':
        return 4.0
    if kind == 'sized':
        n = count_value(view, me, effect.count)
        return stats_value(n, n, effect.token['keywords']) if n > 0 else nothing
    if kind == 'lucky':
        return 1.5 if any(C.card_matches(effect.target, card.info) for card in view.graveyard) else nothing
    if kind == 'gate':
        return 0.0 if need_met(view, effect.need) else NEG
    if kind == 'extra':
        if effect.need and not need_met(view, effect.need):
            return 0.0
        total = 0.0
        for part in effect.riders:
            if part.need and not need_met(view, part.need):
                continue
            worth = value_of(brain, view, part, part.kind == 'wipe')
            if part.kind == 'wipe':              # "if X is 5 or more, destroy all other creatures": pode custar a minha mesa
                if worth == HOLD:
                    return HOLD
                total += worth if worth > NEG / 2 else 0.0
            elif worth > 0 and worth != HOLD:
                total += worth
        return total
    if kind == 'either':
        return _sum(value_of(brain, view, part, spell) for part in effect.modes[0 if need_met(view, effect.count) else 1])
    if kind == 'tribal':
        return tribe_for(brain, view, effect)[1]
    if kind == 'perfoe':
        total = 0.0
        part = effect.riders[0]
        for other in view.opponents():
            options = [brain.target_value(view, perm) for perm in legal_targets(view, part.target, me, part.how if part.kind == 'remove' else '')
                       if perm.seat == other.seat]
            total += max(options, default=0.0)
        if part.kind == 'steal':
            return 0.7 * total if total and view.active_seat == me and view.phase == 'main1' else (HOLD if total and spell else nothing)
        if not total:
            return nothing
        return total + 0.3 if total >= brain.hold_value or not spell else HOLD
    if kind == 'fracture':
        options = [brain.target_value(view, perm) for perm in brain.removal_candidates(view, effect)]
        if not options:
            return nothing
        return 1.6 * max(options) if max(options) >= brain.hold_value else HOLD
    if kind == 'spread':
        plan = spread_plan(brain, view, effect)
        if not plan:
            return nothing
        total = sum(-(0.3 if part.how == 'bounce' else 1.2) * perm_value(perm) if perm.seat == me else brain.target_value(view, perm) * (0.45 if part.how == 'bounce' else 1.0)
                    for part, perm in plan)
        return total if total >= max(1.0, brain.hold_value) or not spell else HOLD
    if kind == 'cull':
        return _wipe_worth(brain, view, cull_hits(brain, view, effect))
    if kind == 'seize':
        taken = [perm for perm in view.field if perm.seat != me and filter_match(effect.target, perm, me)]
        if not taken:
            return nothing
        if not effect.until:
            return sum(1.4 * perm_value(perm) for perm in taken)
        return 0.6 * sum(perm_value(perm) for perm in taken) if view.active_seat == me and view.phase == 'main1' else HOLD
    if kind == 'robbery':
        best = {}
        for card in raise_all_cards(view, effect):
            best[card.seat] = max(best.get(card.seat, 0.0), _grave_worth(card))
        return sum(best.values()) or nothing
    if kind == 'refill':
        size = max(0, len(view.hand) - (1 if spell else 0))
        amount = effect.amount if effect.amount >= 0 else size + effect.take
        if view.my.library_count <= amount + 1:
            return NEG
        net = 1.0 * amount - sum(max(0.3, card_wish(view, card)) * 0.8 for card in view.hand if card.id != view.own_id)
        return net if net > 0 else HOLD
    if kind == 'dragons':
        token = effect.token
        each = token['count'] * stats_value(int(token['power']), int(token['toughness']), token['keywords'], token=True)
        return each - 0.35 * each * max(0, len(view.opponents()) - 1)
    if kind == 'keep_one':
        rest = []
        for seat in view.seats.values():
            mine = view.creatures(seat.seat) if seat.alive else []
            keep = max(mine, key=creature_value, default=None)
            rest.extend(perm for perm in mine if perm is not keep and not (effect.how == 'destroy' and perm.has('indestructible')))
        return _wipe_worth(brain, view, rest)
    if kind == 'deluge':
        return shrink_choice(brain, view)[1]
    if kind == 'ignition':
        own, worth, _ = ignition_choice(brain, view)
        return worth if own is not None and worth >= 1.0 else (HOLD if view.creatures(me) else NEG)
    if kind == 'max_edict':
        tops = [min(biggest(view, other.seat, effect), key=perm_value, default=None) for other in view.opponents()]
        worths = [perm_value(perm) for perm in tops if perm is not None]
        return (sum(worths) if effect.who != 'target' else max(worths)) if worths else nothing
    if kind == 'syphon':
        if effect.how == 'hand':
            hit = sum(1 for other in view.opponents() if other.hand_count)
            worth = 0.8 * hit
        else:
            lows = [min((perm_value(perm) for perm in view.creatures(other.seat)), default=0.0) for other in view.opponents()]
            hit = sum(1 for low in lows if low)
            worth = sum(lows)
        from .deeds import times
        return worth + sum(value_of(brain, view, times(part, hit), spell) for part in effect.riders) if hit else nothing
    if kind == 'hurts':
        total = sum(brain.face_value(view, amount, other.seat) for other in view.opponents()
                    for amount in [count_value(view, other.seat, effect.count)] if amount > 0)
        return total or nothing
    if kind == 'poison':
        if effect.who == 'you':
            return -1.0 * effect.amount
        seats = 1 if effect.who in ('target', 'event') else len(view.opponents())
        return 0.7 * effect.amount * seats
    if kind == 'rebase':
        ready = [perm for perm in view.creatures(me) if perm.can_attack and not perm.unknown]
        gain = sum(effect.amount - (2 if perm.face_down else perm.info.power) for perm in ready)
        if view.active_seat != me or view.phase != 'main1' or gain < 3:
            return HOLD if view.creatures(me) else NEG
        return 0.35 * gain
    if kind == 'predation':
        foes = [perm for other in view.opponents() for perm in view.creatures(other.seat)]
        if not foes:
            return nothing
        power, tough = int(effect.token['power']), int(effect.token['toughness'])
        dead = sum(perm_value(perm) for perm in foes if perm.dies_to(power) and not perm.has('indestructible'))
        left = sum(1 for perm in foes if perm.power < tough and not perm.has('deathtouch'))
        return dead + left * stats_value(power, tough, (), token=True)
    if kind == 'legion':
        return 0.9 * sum(perm_value(perm) for perm in legion_sources(view, effect)[:40]) or nothing
    if kind == 'victimize':
        options = sorted((card_wish(view, card, 'battlefield') for card in regrow_options(view, replace(effect, to='battlefield'))), reverse=True)
        mine = own_matching(view, C.Filter(types=('creature',)))
        if len(options) < effect.amount or not mine:
            return NEG
        net = sum(options[:effect.amount]) - min(perm_value(perm) for perm in mine)
        return net if net > 0 else HOLD
    if kind == 'raise_all':
        total = 0.0
        for card in raise_all_cards(view, effect):
            worth = creature_value_of_card(card) if card.info.is_creature else 1.0 + 0.55 * card.info.cmc
            total += worth if effect.who == 'me' or card.seat == me else -worth / max(1, len(view.opponents()))
        return total if total > 1.0 else HOLD
    if kind == 'living_death':
        sides = {seat.seat: 0.0 for seat in view.seats.values() if seat.alive}
        for card in raise_all_cards(view, E('raise_all', target=C.Filter(types=('creature',)))):
            sides[card.seat] += creature_value_of_card(card)
        for perm in view.field:
            if perm.is_creature and perm.seat in sides:
                sides[perm.seat] -= perm_value(perm)
        others = [total for seat, total in sides.items() if seat != me]
        net = sides[me] - sum(others) / max(1, len(others))
        return net if net >= 3.0 else HOLD
    if kind == 'summons':
        if view.my.library_count <= effect.amount + 3:
            return NEG
        seats = sum(1 for seat in view.seats.values() if seat.alive)
        return 0.25 * effect.amount * seats * stats_value(int(effect.token['power']), int(effect.token['toughness']), (), token=True)
    if kind == 'piles':
        if view.my.library_count <= effect.amount or not any(other.is_bot for other in view.opponents()):
            return NEG                        # so uma pessoa poderia separar as pilhas
        return 4.0
    if kind == 'sift':
        return 2.0 + (0.6 if effect.how == 'play' else 0.2) if view.my.library_count > effect.amount else NEG
    if kind == 'excavate':
        size = len(view.hand) - (1 if spell else 0)
        return 0.7 * size if 0 < size < view.my.library_count - 1 else NEG
    if kind == 'deal':
        others = len(view.opponents())
        return NEG if view.my.library_count <= others + 1 else 1.0 * others
    if kind == 'discard_or':
        return -0.9
    if kind == 'summon':
        many = sum(1 for perm in view.creatures(me) if V.has_subtype(perm, effect.target.subtypes))
        return 3.0 * many if many else nothing
    if kind == 'impulse':
        if view.my.library_count <= effect.amount + 1:
            return NEG
        have = sum(max(1, perm.info.mana_amount) for perm in view.of(me) if perm.info.is_mana_source and not perm.tapped)
        spare = have - (view.source_cost or 0)
        return (0.45 if spare < 5 else 0.9) * min(effect.amount, 5) if view.active_seat == me else (HOLD if spell else 0.0)
    if kind == 'freebie':
        options = [free_worth(brain, view, card) for card in castable_free(view, effect.target) if card.id != view.own_id]
        options = [item for item in options if item > 0 and item != HOLD]
        return max(options, default=0.0)
    if kind == 'cascade':
        return 2.0 if view.my.library_count > 5 else 0.0
    return None
