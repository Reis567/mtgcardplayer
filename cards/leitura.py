"""O que o texto de uma carta diz sobre custo, mana gerada, compra e o que ela responde.

A leitura e por padrao de texto (o ingles do Oracle), sem adivinhar: o que nao casa fica de fora, e a
pagina avisa que a conta vem do texto. Tudo aqui e funcao da carta, sem banco e sem deck.
"""
import re

from cards.commanders import rules_text
from engine.assist.sources import read_card

COLORS = 'WUBRG'

# ---------------------------------------------------------------- custo
_SYMBOL = re.compile(r'\{([^}]+)\}')


class Cost:
    """Custo de uma face: generico, simbolos de cor (cada um com as cores que servem) e se tem X."""

    def __init__(self, text):
        self.generic, self.slots, self.x = 0, [], False
        for raw in _SYMBOL.findall(text or ''):
            symbol = raw.upper()
            if symbol.isdigit():
                self.generic += int(symbol)
            elif symbol == 'X':
                self.x = True
            elif symbol in ('S',):
                self.generic += 1
            else:
                parts = symbol.split('/')
                colors = ''.join(part for part in parts if part in COLORS + 'C' and part)
                if 'P' in parts:            # simbolo que tambem se paga com vida: nao trava por cor nem custa mana
                    continue
                if parts[0].isdigit():      # {2/W}: a cor ajuda, mas nao trava
                    self.generic += 1
                elif colors:
                    self.slots.append(colors)
                else:
                    self.generic += 1

    @property
    def total(self):
        return self.generic + len(self.slots)

    def pips(self, color):
        """Simbolos que so essa cor paga."""
        return sum(slot == color for slot in self.slots)


def cost_of(card):
    """O custo pelo qual a carta costuma entrar em jogo: a frente; carta partida, a metade mais barata."""
    halves = (card.mana_cost or '').split(' // ')
    if (card.layout or '') in ('split', 'aftermath') and len(halves) > 1:
        return min((Cost(half) for half in halves), key=lambda cost: cost.total)
    return Cost(halves[0])


def full_text(card):
    """Texto das duas faces, normalizado (minusculas, sem lembrete, nome trocado por ~)."""
    return rules_text(card.name, card.oracle_text, card.back_face_oracle_text)


# ---------------------------------------------------------------- mana
_FETCH_BASIC = re.compile(r'search your library for ([^.]{0,90}?)\b(?:basic )?(?:land|forest|plains|island|swamp|mountain)[^.]{0,120}?onto the battlefield( tapped)?')
_TWO_LANDS = re.compile(r'up to two|two basic|two (?:basic )?land')
_BOTH_ENTER = re.compile(r'put (?:them|those cards) onto the battlefield')
_NUMBER = {'a': 1, 'an': 1, 'one': 1, 'two': 2, 'three': 3, 'four': 4, 'five': 5, 'six': 6, 'seven': 7}
_ADD_LINE = re.compile(r'^(?:\{\d\}, )?\{T\}(?:, [^:\n]{0,40})?: (Add [^\n]*)$', re.M)
_WORD_AMOUNT = re.compile(r'Add (two|three|four|five) mana')
_ANY = re.compile(r'any (?:one )?color|any type|chosen color|commander\'s color identity|any combination of colors', re.I)


def makes(card, identity):
    """(quantas manas, cores) que a permanente gera sozinha ao virar, ou (0, '')."""
    text = re.sub(r'\([^)]*\)', '', card.oracle_text or '')
    found = read_card(card.name, card.type_line or '', card.oracle_text or '', {'identity': identity})
    amount, colors = 0, set()
    for option in found.options:
        if option.spend or option.life:
            continue
        amount = max(amount, len(option.mana))
        colors.update(option.mana)
    if not amount:
        # Pedra que cobra {1} para virar (Signet) rende uma a menos; a de cor livre conta como uma
        for line in _ADD_LINE.finditer(text):
            if 'acrifice' in line.group(0).split(':')[0] or 'Spend this mana only' in line.group(1):
                continue
            body = line.group(1)
            word = _WORD_AMOUNT.match(body)
            first = body.split('.')[0]
            produced = _NUMBER[word.group(1)] if word else 1 if ' or ' in first or _ANY.search(first) else len(re.findall(r'\{[WUBRGC]\}', first))
            if line.group(0).startswith('{1}'):
                produced -= 1
            if produced <= 0:
                continue
            amount = max(amount, produced)
            colors.update(re.findall(r'\{([WUBRGC])\}', first))
            if _ANY.search(first):
                colors.update(identity)
    return amount, ''.join(color for color in COLORS if color in colors and color in identity)


def fetched(text):
    """Terrenos que a magica (ou a permanente, ao entrar) poe na mesa buscando na biblioteca."""
    match = _FETCH_BASIC.search(text)
    if not match or 'that player' in text or 'its controller' in text:
        return 0
    whole = match.group(0)
    if _TWO_LANDS.search(whole):
        return 2 if _BOTH_ENTER.search(whole) or 'put those' in whole or 'put them' in whole else 1
    return 1


# ---------------------------------------------------------------- compra
_DRAW_NOW = re.compile(r'\bdraws? (a|two|three|four|five|six|seven|\d+) cards?')
_DRAW_TURN = re.compile(r'^at the beginning of (?:your (?:upkeep|draw step|end step|next upkeep|first main phase|precombat main phase)|each (?:upkeep|end step))[^\n]{0,120}\bdraw (a|an additional|two) cards?[^\n]*', re.M)
_GIVES_BACK = re.compile(r'(?:then |, )?(?:put|discard) (a|one|two|three) cards?(?: from your hand on|, then|\.|$)', re.M)
_ENTERS_DRAW = re.compile(r'^when ~ enters[^\n]{0,80}\bdraw (a|two|three|four) cards?', re.M)


def draws(card, text):
    """(cartas compradas na hora, cartas a mais por turno). So o que nao depende da mesa."""
    kind = (card.type_line or '').split(' // ')[0]
    steady = _DRAW_TURN.search(text)
    per_turn = 0 if not steady or ' if ' in steady.group(0) or 'unless' in steady.group(0) else _NUMBER.get(steady.group(1), 1)
    if 'Instant' in kind or 'Sorcery' in kind:
        total = 0
        for match in _DRAW_NOW.finditer(text):
            before = text[max(0, match.start() - 60):match.start()]
            if re.search(r'whenever|opponent|if |may pay|each player', before):
                continue
            total = max(total, int(match.group(1)) if match.group(1).isdigit() else _NUMBER[match.group(1)])
        back = _GIVES_BACK.search(text) if total else None      # Brainstorm e as que descartam rendem menos
        return max(min(total, 7) - (_NUMBER[back.group(1)] if back else 0), 0), 0
    enters = _ENTERS_DRAW.search(text)
    return (_NUMBER[enters.group(1)] if enters and ' if ' not in enters.group(0) else 0), per_turn


# ---------------------------------------------------------------- o que a carta responde
CREATURE, ARTIFACT, ENCHANTMENT, WALKER, LAND, GRAVEYARD, SPELL = (
    'creature', 'artifact', 'enchantment', 'planeswalker', 'land', 'graveyard', 'spell')
PERMANENTS = (CREATURE, ARTIFACT, ENCHANTMENT, WALKER)
_KINDS = ((CREATURE, 'creature'), (ARTIFACT, 'artifact'), (ENCHANTMENT, 'enchantment'), (WALKER, 'planeswalker'), (LAND, 'land'))

# Resolve de vez, ou so ganha tempo (devolve para a mao, vira, impede de atacar)
FULL, SOFT = 'full', 'soft'

_TARGETS = re.compile(
    r'\b(?P<verb>destroys?|exiles?|gains? control of|put|return|tap|counter|shuffles?)\s'
    r'(?P<how>(?:up to (?:one|two|three|x|\w+) |any number of |each of |x |two |three )?(?:other |another )?target |all |each )'
    r'(?P<what>[^.;\n]{2,110})')
_DAMAGE = re.compile(
    r'deals? (?P<n>\d+|x|that much|twice x|damage equal to [^.\n]{0,70}?|\d+ plus[^.\n]{0,30}?|damage(?= to [^.\n]{0,60} equal to))(?: damage)?(?: divided[^.\n]{0,40}?)? (?:to|among) '
    r'(?P<what>any (?:other )?target|(?:any number of|one or two|one, two, or three|up to \w+) (?:other )?targets?\b|(?:up to \w+ |another |each of (?:up to )?\w+ |one or two |any number of |each )?(?:other )?(?:target)?[^.\n]{0,60})')
_NOT_MINE = re.compile(r"\b(you control|you own|your graveyard|from your hand|you cast)\b")
_BACK = re.compile(r'then return (?:it|that card|them|those cards|the exiled)|\breturn (?:it|that card|them|those cards|the exiled cards?) to the battlefield')
_WEAKEN = re.compile(r'(?:target|each|all|enchanted) (?:[a-z-]+ )?creatures?[^.\n]{0,40} gets? (?:twice )?-(?:\d+|x)/-([1-9]\d*|x)')
_EDICT = re.compile(r'(?:target|each|that|defending) (?:opponent|player|other player)s? sacrifices? (?:an?|two|three|x|half)[^.\n]{0,40}?creatures?\b')
_FIGHT = re.compile(r'\bfights? (?:up to one |another |other )*target|deals damage equal to its power to (?:up to one |another |other )*target')
_PIN = re.compile(r"enchanted (?P<what>creature|permanent|artifact)[^.\n]{0,120}?(?P<how>loses all|can't attack|can't block|doesn't untap|is an? )")
_LOSES = re.compile(r'target (?P<what>creature|permanent|nonland permanent)[^.\n]{0,60}(?:loses all abilities|becomes? an? (?![^.\n]*in addition))')
_OWNER = re.compile(r"(?:the )?owner of target (?P<what>[^.\n]{0,60}?) (?:shuffles|puts)|target (?P<other>(?:nonland )?permanent|creature)'s owner (?:shuffles|puts)")
_GRAVE = re.compile(
    r"exiles? (?!the top)(?:(?!your graveyard|your library|owner's graveyard|instead|: )[^.\n]){0,90}\bgraveyards?\b(?! this way)"
    r"|cards? in graveyards can't|if [^.\n]{0,60}would (?:be put into|go to) (?:a|an opponent's) graveyard[^.\n]{0,40}exile"
    r"|graveyards? (?:lose|can't)|puts? all (?:the )?cards from their graveyard on the bottom|shuffles? (?:their|his or her) graveyard into"
    r"|creature cards? from (?:a|an opponent's|target player's) graveyard onto the battlefield under your control")
_MASS_SACRIFICE = re.compile(r'each (?:player|opponent)\b[^.\n]{0,90}? sacrifices all (?:other )?(?:permanents|nonland permanents|(?P<only>creatures))')
_COUNTER = re.compile(r"counter (?:up to one )?target (?P<what>[^.\n]{0,60}?)(?:spell|ability)")


def kinds_in(phrase):
    """Que tipos de permanente uma frase depois de "alvo" cobre."""
    phrase = re.split(r'\b(?:that|with|if|unless|whose|named|and (?:you|each|its|that|put|create|exile|target))\b', phrase)[0]
    if 'graveyard' in phrase or re.search(r'\bcards?\b', phrase) or 'token' in phrase and 'nontoken' not in phrase:
        return set()
    if 'permanent' in phrase:
        found = set(PERMANENTS) | {LAND}
        for kind, word in _KINDS:
            if 'non' + word in phrase:
                found.discard(kind)
        if 'nonland' in phrase:
            found.discard(LAND)
        return found
    return {kind for kind, word in _KINDS if re.search(r'(?<!non)(?<!non-)\b%ss?\b' % word, phrase)
            and not (kind == LAND and 'nonland' in phrase)}


class Answers:
    """O que a carta responde: {tipo: FULL ou SOFT}, em massa ou nao, e se da para usar no turno dos outros."""

    def __init__(self):
        self.hits, self.mass = {}, set()
        self.instant = False
        # So o que tira ou anula a permanente (virar e roubar ate o fim do turno ficam de fora): {tipo: forca}
        self.single, self.sweep = {}, {}

    def add(self, kinds, how, mass=False, gone=True):
        for kind in kinds:
            side = self.sweep if mass else self.single
            if gone and side.get(kind) != FULL:
                side[kind] = how
            if self.hits.get(kind) != FULL:
                self.hits[kind] = how
            if mass:
                self.mass.add(kind)


def answers(card, text=None):
    text = full_text(card) if text is None else text
    out = Answers()
    overload = re.search(r'\boverload\b', text)
    for match in _TARGETS.finditer(text):
        verb, how, what = match.group('verb'), match.group('how'), match.group('what')
        rest = text[match.end():match.end() + 160].split('\n')[0]
        head = re.split(r', then|, and |\band (?:you|create|put)\b', what)[0]
        if verb == 'counter' or 'spell' in head and verb != 'exile' and 'permanent' not in head:
            continue
        if _NOT_MINE.search(head) and "don't control" not in head:
            continue
        if _BACK.search(what) or _BACK.search(rest) and 'until' not in what:
            continue                    # piscar nao e remocao
        # "each" de compra, busca e gatilho nao mira nada; so conta "destroy/exile/return all|each <permanente>"
        mass = how in ('all ', 'each ') and 'whose controller was dealt' not in what      # Steel Hellkite: so quem levou dano
        if mass and verb.startswith('gain'):
            continue
        kinds = kinds_in(head)
        if not kinds:
            continue
        if verb.startswith(('destroy', 'exile')) or verb.startswith('gain'):
            borrowed = verb.startswith('gain') and 'until end of turn' in what + rest[:60]
            out.add(kinds, SOFT if borrowed else FULL, mass or bool(overload), not borrowed)
        elif verb == 'return' and re.search(r"owner(?:'s|s'|s)* hands?", what + rest):
            out.add(kinds, SOFT, mass or bool(overload))
        elif verb == 'put' and re.search(r"(?:top|bottom|into) [^.\n]{0,30}library", what):
            out.add(kinds, FULL, mass)
        elif verb == 'tap' and not mass:
            out.add(kinds & {CREATURE}, SOFT, gone=False)
    for match in _DAMAGE.finditer(text):
        what, amount = match.group('what'), match.group('n')
        if _NOT_MINE.search(what) and "don't control" not in what or text[max(0, match.start() - 12):match.start()].endswith('combat '):
            continue
        small = amount in ('1', '2')
        each = what.startswith('each')
        if 'any' in what.split(' ')[:1] or what.endswith('targets'):
            out.add({CREATURE, WALKER}, SOFT if small else FULL)
        elif 'target' in what or each and re.search(r'\bcreatures?\b', what):
            out.add(kinds_in(what) & {CREATURE, WALKER}, SOFT if small else FULL, each or bool(overload),
                gone=not re.search(r'(?:player|opponent) or planeswalker', what))     # queima no jogador: chega em walker, mas nao e resposta
    for match in _WEAKEN.finditer(text):
        out.add({CREATURE}, SOFT if match.group(1) == '1' else FULL, match.group(0).startswith(('each', 'all')))
    if re.search(r"(?:creatures your opponents control|creatures target (?:player|opponent) controls|all (?:other )?creatures) get -(?:[2-9]|\d\d|x)/-(?:[2-9]|\d\d|x)", text):
        out.add({CREATURE}, FULL, True)
    if re.search(r'(?:destroy|exile) (?:those|each of those) creatures', text):
        out.add({CREATURE}, FULL, True)
    if re.search(r'puts? (?:a|two|three|x|that many) -1/-1 counters? on (?:up to \w+ )?(?:another )?target (?!creature you control)[^.\n]{0,20}creature', text):
        out.add({CREATURE}, SOFT)
    if _FIGHT.search(text):
        out.add({CREATURE}, FULL)
    if _EDICT.search(text):         # quem escolhe e o oponente: ganha tempo, nao resolve a criatura que incomoda
        out.add({CREATURE}, SOFT)
    for match in _PIN.finditer(text):
        if 'enchant' in text and not re.search(r'enchant [^\n]*(?:you control|graveyard)', text):
            if match.group('how') == 'is a ' or match.group('how') == 'is an ' or match.group('how') == 'loses all':
                out.add({CREATURE} if match.group('what') == 'creature' else kinds_in(match.group('what')) - {LAND}, FULL)
            else:
                out.add({CREATURE}, SOFT, gone=match.group('how') != "can't block")
    for match in _LOSES.finditer(text):
        out.add(kinds_in(match.group('what')) - {LAND}, SOFT if 'until end of turn' in match.group(0) else FULL,
                gone='until end of turn' not in match.group(0))
    for match in _OWNER.finditer(text):
        out.add(kinds_in(match.group('what') or match.group('other')), FULL)
    swept = _MASS_SACRIFICE.search(text)
    if swept:
        out.add({CREATURE} if swept.group('only') else set(PERMANENTS), FULL, True)
    if _GRAVE.search(text):
        out.add({GRAVEYARD}, FULL)
    for match in _COUNTER.finditer(text):
        what = match.group('what') or ''
        if 'activated' in what or 'triggered' in what:
            continue
        out.add({SPELL}, SOFT if re.search(r'unless|creature|artifact|enchantment|legendary|mana value', what + text[match.end():match.end() + 40]) and 'noncreature' not in what else FULL)
    type_line = card.type_line or ''
    out.instant = 'Instant' in type_line or 'flash' in (card.keywords or '').lower() or SPELL in out.hits or bool(
        re.search(r'^[^"\n]*(?:\{t\}|sacrifice ~|\{\d\}|\{[wubrg]\})[^:"\n]*: [^\n]*(?:destroy|exile|deals|return|tap) [^\n]*target', text, re.M)
        and 'activate only as a sorcery' not in text)
    return out


def air_guard(card):
    """Criatura que consegue bloquear voador."""
    words = (card.keywords or '').lower()
    return 'Creature' in (card.type_line or '').split(' // ')[0] and ('flying' in words or 'reach' in words)


# ---------------------------------------------------------------- pressao, travas e turnos extras (para a forca)
EXTRA_TURN = re.compile(r'takes? (?:an|two|x) extra turns?|extra turn after this one')
LAND_DENIAL = re.compile(
    r"(?:destroy|exile) all (?:nonbasic )?lands|(?:destroy|exile) all [^.\n]{0,60}\blands\b|return all lands|each player sacrifices (?:all|\w+) lands|"
    r"nonbasic lands are (?:mountains|islands|plains|swamps|forests)|lands don't untap|players can't untap more than|"
    r"nonbasic lands don't untap|each player (?:sacrifices|returns)[^.\n]{0,30}\blands?\b[^.\n]{0,20}(?:except|for each)|destroy all permanents")
