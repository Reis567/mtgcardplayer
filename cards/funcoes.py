"""A REGUA UNICA de funcoes: o que cada carta faz num deck de Commander, lido so do texto dela.

Usada pelo indice do construtor (cards.synergy.card_roles), pelo Medico e pela Analise do deck: o mesmo
deck tem de dar o mesmo numero nas tres telas. Aqui nao entra dado de uso, preco nem opiniao.

    funcoes(card)  -> {'ramp': '{T}: Add {G}.', ...}   funcao -> a linha do texto que justifica
    contar(cartas) -> {'ramp': 11, 'land': 36, ...}    cartas: Card, ou (Card, quantidade)

O que conta em cada funcao (terreno nao conta em nenhuma: so em 'land'):

- ramp        mais mana ou mais terrenos na mesa: pedra, criatura de mana, busca de terreno para o campo,
              terreno extra por turno, tesouros repetidos ou em lote, ritual, desconto no custo das magicas.
              Terreno buscado para a MAO nao e aceleracao; mana so no combate (firebending) tambem nao.
- draw        termina com mais cartas do que comecou. Na magica, comprar uma so repoe a propria carta e nao
              conta; na permanente, comprar ao entrar conta (o corpo fica). Comprar e descartar igual nao conta.
- removal     tira ou anula uma permanente do oponente. Tambem vem por alvo: removal_creature,
              removal_artifact, removal_enchantment, removal_planeswalker, removal_land.
- wipe        tira varias criaturas (ou permanentes) de uma vez. Quem e limpeza nao conta tambem como removal.
- protection  protege o que e seu ou anula a acao do oponente. counter marca as que anulam magica.
- tutor       busca carta que nao e terreno na biblioteca.
- recursion   traz OUTRA carta do cemiterio para a mao ou para a mesa, ou deixa jogar de la.
- win         encerra a partida sem depender de criatura solta: ver FORMAS.
"""
import re
from collections import Counter

from . import leitura

FUNCOES = ('ramp', 'draw', 'removal', 'wipe', 'protection', 'tutor', 'recursion', 'win')
NOMES = {
    'ramp': 'Aceleração', 'draw': 'Compra', 'removal': 'Remoção', 'wipe': 'Limpa-mesa', 'protection': 'Proteção',
    'tutor': 'Tutor', 'recursion': 'Recursão', 'win': 'Forma de vencer', 'land': 'Terreno',
}
ALVOS = ('creature', 'artifact', 'enchantment', 'planeswalker', 'land')
FRENTE_SO = ('modal_dfc', 'transform', 'flip', 'meld')      # o verso nao esta disponivel ao lancar

_LANDS = r'(?:lands?|forests?|plains|islands?|swamps?|mountains?|gates?|deserts?)'


def _re(*parts):
    return [re.compile(part, re.M) for part in parts]


def _first(patterns, text):
    return next((match for match in (pattern.search(text) for pattern in patterns) if match), None)


# ---------------------------------------------------------------- aceleracao
_RAMP = _re(
    r'\{t\}[^:\n]{0,60}: [^\n]{0,160}?\badds? (?:\{[wubrgc\d]|one|two|three|four|five|x |an amount of|that much|an additional)',
    r'^[+\u2212-]\d+: add ',
    # Outro custo no lugar de virar: sacrificar, descartar, tirar marcadores. "{1}: Add" so troca mana por mana
    r'^(?:sacrifice|discard|remove|pay|exile|tap)\b[^:\n]{0,60}: add ',
    # Ritual: a magica (ou um modo dela) da mana
    r'^(?:\u2022 )?add (?:\{[wubrgc]\}|x mana|an amount of|(?:one|two|three|four|five|six|seven|ten) mana)',
    # Mana de gatilho, menos a que so existe durante o combate
    r'^(?:when|whenever|at the beginning of)[^\n]{0,200}(?:\byou|\band|\bmay|,) add (?:\{[wubrgc]\}|x mana|an amount of|that much|(?:one|two|three) mana)(?![^\n]*until end of combat)',
    r'search your library for [^.\n]{0,80}\b%s\b[^.\n]{0,160}onto the battlefield' % _LANDS,
    r'search your library for [^.\n]{0,80}\b%s\b[^\n]{0,120}\bput (?:it|them|that card|those cards|one)[^.\n]{0,20} onto the battlefield' % _LANDS,
    r'\bput [^.\n]{0,60}\bland cards? [^.\n]{0,80}onto the battlefield',
    r'you may play (?:an|two|three|up to \w+) additional lands?',
    r'creates? (?:two|three|four|five|x|that many|\d+|a number of) [^.\n]{0,40}treasure tokens?',
    r'(?:whenever|at the beginning of)[^\n]{0,200}\n?(?:\u2022[^\n]*\n)*?[^\n]{0,60}\bcreates? an? [^.\n]{0,30}treasure token',
    r'whenever (?:you|a player) taps? [^.\n]{0,40} for mana, (?:that player |they |you )?adds?',
    r'if you tap a (?:land|permanent) for mana, it produces',
    r'\b(?:land|forest|plains|island|swamp|mountain) is tapped for mana[^.\n]{0,60}adds?',
    r'for each [^.\n]{0,60}, (?:you )?creates? an? [^.\n]{0,30}treasure token',
    r'untap all lands you control',
    # Desconto no custo do que voce lanca
    r'(?:spells?|abilities)\b[^.\n]{0,60}\bcosts? (?:up to )?(?:\{(?:\d|x|[wubrg])\})+ less to (?:cast|activate)(?<!this spell costs)',
)
_NOT_RAMP_LINE = re.compile(
    r"(?:its controller|that player|that spell's controller|target opponent|each opponent|an opponent) creates? [^.\n]{0,30}treasure"
    r"|becomes? an? [^.\n]{0,20}treasure|this spell costs|spells? your opponents cast|\bequip (?:abilities|costs?)"
    r"|this ability costs|until end of combat")
_SWAPS_LAND = re.compile(r'as an additional cost to cast this spell, sacrifice a land\.(?!\s*search your library for up to two)')


def _ramp(text):
    if _SWAPS_LAND.search(text):
        return None
    for pattern in _RAMP:
        for match in pattern.finditer(text):
            start = text.rfind('\n', 0, match.start()) + 1
            end = text.find('\n', match.end())
            if not _NOT_RAMP_LINE.search(text[start:end if end >= 0 else len(text)]):
                return match
    return None


# ---------------------------------------------------------------- compra
_N = {'a': 1, 'an': 1, 'one': 1, 'two': 2, 'three': 3, 'four': 4, 'five': 5, 'six': 6, 'seven': 7, 'eight': 8, 'nine': 9, 'ten': 10}
_DRAW = re.compile(
    r"\bdraws? (?:up to )?(?P<n>an additional card|a card for each|a card|(?:two|three|four|five|six|seven|eight|nine|ten|x|\d+)(?: additional)? cards"
    r"|that many (?:additional )?cards|(?:half|twice|a number of|as many)[^.\n]{0,40}cards|cards equal)")
_CLUE = re.compile(r'\binvestigates?\b|creates? (?P<n>an?|two|three|x|that many) clue tokens?')
# Comprar como condicao ("sempre que voce comprar"), proibicao ou compra dos outros nao e comprar
_DRAW_COND = re.compile(
    r"(?:\bwhenever|\bwhen|\bif|\bfirst time|\bcan't|\bdon't|\bwould|\bunless|\bnumber of times|\bfor each time|\bcost[^.\n]{0,12} to)\b[^,:.\n]*$")
_DRAW_OTHERS = re.compile(
    r"(?:\bopponents?\b(?! (?:deals?|controls?|loses?|discards?))|\bthat player|\bits controller|\btheir controller|\bits owner|\bthat spell's controller|\bthe player|\bthey|\bdefending player)"
    r"(?: each| may| also| then)*$")
_DROPS = re.compile(r"^[^.\n]{0,60}?(?:,? then|,? and|\. (?:then )?if you do,?)(?: you)? (?:discard (?P<n>a|one|two|three|that many|your hand)\b|put (?P<m>a|one|two|three) cards?\b|put (?P<self>~) on)")
_PLAYS = _re(
    r'exile the top [^\n]{0,120}\bof (?:your|their|each player\'s|that player\'s) library[^\n]{0,260}\byou may (?:play|cast)',
    r'exile (?:cards from )?the top [^\n]{0,60}library until[^\n]{0,200}you may (?:play|cast)',
    r'you may (?:play|cast) [^.\n]{0,70}from the top of your library',
    r'exile the top card of your library face down\. put that card into your hand',
    r'you become the monarch',
    r'put one (?:of those )?piles? into your hand',
    r'each player discards their hand, then draws|draws cards equal',
)
# Olhar o topo e ficar com uma: numa magica so repoe a carta; na permanente, ou com duas ou mais, sobra carta
_TAKES = re.compile(
    r'(?:look at|reveal) (?:the top|cards from the top|that many cards)[^\n]{0,260}\bput (?P<n>it|that card|one|two|three|any number|up to \w+|all|them|those|an?)\b[^.\n]{0,90}\binto your hand')
_TAKES_MANY = ('two', 'three', 'any number', 'all', 'them', 'those')


def _clause(text, position):
    """(o que vem antes na mesma frase, a linha inteira ate ali)."""
    line = text.rfind('\n', 0, position) + 1
    stop = max(text.rfind('. ', line, position) + 2 if text.rfind('. ', line, position) >= 0 else line, line)
    return text[stop:position], text[line:position]


def _draw(text, spell):
    paid = re.search(r'as an additional cost to cast this spell, discard (a|two|three) cards?', text) if spell else None
    additional = _N[paid.group(1)] if paid else 0
    for match in _DRAW.finditer(text):
        before, line = _clause(text, match.start())
        if _DRAW_COND.search(before) and not re.search(r'\bif you would draw[^\n]*$', before):
            continue
        if _DRAW_OTHERS.search(before.rstrip()) and not re.search(r"\byou and [^.\n]{0,30} each $|each player's draw step|\bwhenever a player ", before):
            continue
        amount = _N.get(match.group('n').split(' ')[0], 2)
        variable = match.group('n').startswith(('x ', 'cards equal', 'that many', 'a card for each', 'half', 'twice', 'a number'))
        if match.group('n') == 'a card for each':
            amount = 2
        cost = line.split(':')[0] if ':' in line and '"' not in line.split(':')[0] else ''
        repeated = bool(re.search(r'\bwhenever\b|\bat the beginning\b|\beach (?:upkeep|turn)\b', line)) or bool(cost)
        drops = _DROPS.search(text[match.end():match.end() + 120])
        if drops:
            back = drops.group('n') or drops.group('m') or 'one'
            # "Compre X e descarte 3" (Greater Good) continua valendo; "descarte a mesma quantia", nao
            amount = 0 if back in ('that many', 'your hand') else amount if variable else amount - _N[back]
        # Pagar com carta da mao: troca, nao ganho
        if re.search(r'\bdiscard (?:a|another) [^.\n]{0,20}card|\bdiscard ~', cost) or re.search(r'you may discard a card\. if you do, $', line):
            amount -= 1
        if amount <= 0:
            continue
        if spell and not (repeated and not cost):
            if amount - additional >= 2:
                return match
            continue
        # Pedra que se sacrifica por uma carta: troca uma pela outra
        if amount == 1 and (re.search(r'\b(?:sacrifice|exile) ~', cost) or
                            line.startswith('when ~ is put into a graveyard') and re.search(r'sacrifice ~[^:\n]*:', text)):
            continue
        return match
    found = _first(_PLAYS, text)
    if found:
        # Exilar uma carta e poder jogar: na magica, so repoe a propria
        if spell and re.search(r'exile the top card of your library[^\n]*you may (?:play|cast)|library until you exile an? ', found.group(0)) \
                and not re.search(r'whenever|at the beginning', _clause(text, found.start())[1]) and not re.search(r'^storm', text, re.M):
            return None
        return found
    for match in _TAKES.finditer(text):
        if not spell or match.group('n').startswith(_TAKES_MANY) or match.group('n') == 'up to two':
            if 'opponent' not in match.group(0).split('put')[-1]:
                return match
    for match in _CLUE.finditer(text):
        line = _clause(text, match.start())[1]
        if match.group('n') in ('two', 'three', 'x', 'that many') or 'whenever' in line or 'at the beginning' in line \
                or re.match(r'[^:"]*:', line) and not re.search(r'sacrifice ~', line):
            if not re.search(r"(?:its controller|that player|opponent)(?: may)? $", line):
                return match
    return None


# ---------------------------------------------------------------- protecao
_COUNTER = _re(
    r"counter (?:up to one |any number of )?(?:other )?target (?:[^.\n]{0,60}\b)?(?:spell|ability|spells|abilities)\b",
    r'counter that spell|counter it unless|counter all ')
_SAFE = r'(?:hexproof|shroud|indestructible|protection from|ward)'
_PROTECT = _re(
    r'\b(?:creatures?|permanents?|artifacts?|enchantments?|planeswalkers?|commanders?|tokens?|\w+s) you control\b[^.\n]{0,60}\b(?:gains?|have|has)\b [^.\n]{0,60}%s' % _SAFE,
    r'\btarget [^.\n]{0,60}\b(?:creature|permanent|artifact|enchantment|commander|planeswalker|land)s?\b[^.\n]{0,60}? gains? [^.\n]{0,60}%s' % _SAFE,
    r'\btarget [^.\n]{0,30}you control\b[^\n]{0,60}\. (?:it|that creature|that permanent) (?:also )?gains? [^.\n]{0,40}%s' % _SAFE,
    r'(?:equipped|enchanted) (?:creature|permanent|artifact|land)[^.\n]{0,90}\b(?:has|have|gains?)\b[^.\n]{0,60}%s' % _SAFE,
    r'(?:indestructible|hexproof|shield) counters? on (?:another |up to \w+ )?(?:other )?(?:target|each|enchanted)',
    r'\byou control(?: of your choice)? phases? out',
    r'\byou (?:and [^.\n]{0,40} )?(?:gain|have) (?:hexproof|shroud|protection from)',
    r'\byour (?:commanders?|permanents)[^.\n]{0,40}%s' % _SAFE,
    r'^(?:umbra|totem) armor',
    r'^[^"\n]*\bregenerate (?:target|each|all|another|enchanted|equipped)',
    r"(?:you control|you cast|enchanted creature|spells?)[^.\n]{0,40} can't be (?:countered|the targets?)(?<!this spell can't be countered)",
    r"(?:opponents?|players?) can't (?:cast (?:spells|noncreature)|activate)[^.\n]{0,60}(?:this turn|your turns?|combat)",
    r"(?:during your turn|on your turn)[^.\n]{0,40}opponents can't (?:cast|activate)",
    r"prevent all (?:noncombat )?damage that would be dealt to (?:(?:attacking |blocking )?creatures|permanents|other|target|another|each|you and)",
    r"\b(?:return|exile) (?:up to one )?target [^.\n]{0,40}\bspell\b(?! card)",
    r"(?:change the targets? of|choose (?:a )?new targets? for) (?:up to one )?target [^.\n]{0,40}(?:spell|ability)",
    r"(?:permanents|creatures) you control can't be (?:sacrificed|destroyed)",
)
_SELF_SPELL = re.compile(r"^(?:this spell|~) can't be countered")


_SAFE_WORDS = re.compile(r"hexproof|shroud|indestructible|protection from|\bward\b|shield counter|phase|umbra|totem|regenerate|can't|prevent all|\btargets? (?:of|for)|\bspell\b")


def _protection(text):
    if not _SAFE_WORDS.search(text):
        return None
    for pattern in _PROTECT:
        for match in pattern.finditer(text):
            sentence, line = _clause(text, match.start())
            whole = sentence + match.group(0)
            if _SELF_SPELL.search(whole.strip()) or "don't control" in whole or 'opponent controls' in whole:
                continue
            if re.search(r'enchanted [^.\n]*loses? all', line + text[match.start():].split('\n')[0]):        # Darksteel Mutation: indestrutivel, mas e remocao
                continue
            return match
    return None


# ---------------------------------------------------------------- tutor e recursao
_SEARCH = re.compile(r'\b(?:search|searches) (?:your|their) (?:library|graveyard, hand,? and/or library|library and/or graveyard|graveyard and/or library|library and graveyard)[^.\n]{0,24}? for (?P<what>[^.\n]{0,140}?\bcards?\b[^,.\n]{0,60})')
_LAND_ONLY = re.compile(r'(?<!non)\b(?:%s|basic)\b' % _LANDS)
_OTHER_KIND = re.compile(r'\b(?:creature|artifact|enchantment|instant|sorcery|planeswalker|permanent|nonland|aura|equipment|legendary)\b')
_RECURSION = _re(
    r'\b(?:return|put)s? (?P<what>[^.\n]{0,150}?)\b(?:from|in) (?:your|a|any|all|each|their|target player\'s|that player\'s|an opponent\'s) graveyards?[^.\n]{0,60}(?:to|into|onto|on top of) (?:your hand|the battlefield|your library|their hand|its owner\'s hand)',
    r'\breturn (?P<what>[^.\n]{0,60}cards?[^.\n]{0,40}) from your graveyard',
    r'you may (?:play|cast) (?P<what>[^.\n]{0,90}) from (?:your|a) graveyard',
    r'\bcards? in your graveyard[^.\n]{0,40} (?:gains?|has|have) (?:flashback|escape|unearth|encore|retrace|embalm|disturb|blitz|jump-start)',
    r'target (?P<what>[^.\n]{0,60}card) in your graveyard gains (?:flashback|escape)',
    r'(?:enchant (?P<what>creature card in a graveyard))',
    r'choose (?P<what>[^.\n]{0,60}cards?) (?:in|from) your graveyard[^\n]{0,80}\. (?:return|put) ',
)
_ITSELF = re.compile(r'^(?:~|(?:it|this card|this creature|that card)\b)')


def _tutor(text):
    if 'search' not in text:
        return None
    for match in _SEARCH.finditer(text):
        what = match.group('what')
        if _LAND_ONLY.search(what) and not _OTHER_KIND.search(what.replace('basic land', '')):
            continue
        before = _clause(text, match.start())[0]
        if re.search(r"(?:its controller|that player|opponents?|its owner|their controller)(?: may| each| then)*\s*$", before) or re.search(r'whenever [^,\n]*$', before):
            continue
        return match
    return None


def _recursion(text):
    if 'graveyard' not in text:
        return None
    for pattern in _RECURSION:
        for match in pattern.finditer(text):
            if not _ITSELF.search((match.groupdict().get('what') or '').strip()):
                return match
    return None


# ---------------------------------------------------------------- formas de vencer: (chave, rotulo, padrao)
FORMAS = (
    ('alt', 'Vence sem combate', re.compile(
        r"you win the game|repeat this process|(?:target|each|that) (?:player|opponent)s? loses? the game|(?:opponents|players) lose the game")),
    ('team', 'Time inteiro mais forte', re.compile(
        r"(?:^|[.,:;\u2014\n] ?|\bother |\band |\bturn, )creatures you control (?:get|gain|have)[^.\n]{0,60}\+(?:\d+|x)/\+(?:\d+|x)", re.M)),
    ('combat', 'Combate ou turno extra', re.compile(
        r'additional combat phase|takes? (?:an|two) extra turns?|creatures you control (?:gain|have) [^.\n]*(?:double strike|trample|infect)')),
    ('drain', 'Dano ou perda de vida em todos', re.compile(
        r"(?:whenever|at the beginning)[^.\n]{0,170}(?:each opponent loses|(?:deals?|damage)[^.\n]{0,30} to (?:each opponent|each player|any target|that player|them)\b|target (?:player|opponent) loses)"
        r"|each opponent loses (?:x|half|life equal|that much)")),
    ('poison', 'Veneno', re.compile(r'\binfect\b|\btoxic\b|\b(?:gets?|gives?|puts?)\b[^.\n]{0,40}poison counter')),
    ('mill', 'Esvaziar a biblioteca', re.compile(
        r'(?:each|target) (?:opponent|player) mills? (?:x|half|ten|\d{2}|that many)|(?:opponent|player) mills? [^.\n]*(?:each|every)')),
)
TIME_CUSTO = 4      # bonus de time em carta mais barata que isso ajuda, mas nao costuma encerrar


def vitorias(text, cmc=None):
    """De que jeitos o texto termina a partida: {'drain': trecho}."""
    found = {}
    for key, _label, pattern in FORMAS:
        match = pattern.search(text)
        if match and not (key == 'team' and cmc is not None and cmc < TIME_CUSTO):
            found[key] = match
    return found


# ---------------------------------------------------------------- a leitura inteira
_ULTIMATE = re.compile(r'^[\u2212-](?:[6-9]|1\d): [^\n]*', re.M)


class _Texto:
    """O minimo que leitura.answers pergunta de uma carta."""

    def __init__(self, type_line):
        self.type_line, self.keywords = type_line, ''


def _spot(text, words):
    """A linha que explica a remocao: a primeira que cita uma acao contra permanente."""
    return re.search(words, text) or re.search(r'[^\n]+', text)


_ACTS = (r"destroys? |exiles? |gains? control of |to (?:its|their) owners?'?s? hands?|damage[^.\n]* to |gets? (?:twice )?-|\bget -|sacrifices? |\bfights? "
         r"|enchanted (?:creature|permanent|artifact)|loses all|library")


def do_texto(text, type_line='', cmc=None):
    """{funcao: trecho} de um texto ja normalizado (cards.commanders.rules_text) de carta que nao e terreno."""
    kind = type_line or ''
    # A ultima habilidade de um planeswalker quase nunca acontece: nao define a funcao da carta
    text = _ULTIMATE.sub('', text)
    # Sem a linha de tipo, vale como permanente (e o que mais ha)
    spell = 'Instant' in kind or 'Sorcery' in kind
    found = {}

    def mark(role, match):
        if match is not None:
            start, end = text.rfind('\n', 0, match.start()) + 1, text.find('\n', match.start())
            found[role] = text[start:end if end >= 0 else len(text)].strip('\u2022 ')

    mark('ramp', _ramp(text))
    mark('draw', _draw(text, spell))
    answer = leitura.answers(_Texto(kind), text)
    creature_sweep = answer.sweep.get('creature')
    hits = {**answer.sweep, **answer.single}
    # Uma carta e limpeza ou resposta pontual, nunca as duas. O modo em massa fraco (1 ou 2 de dano) perde
    # para uma resposta de verdade na mesma carta; sem criatura no meio (so artefatos), e resposta.
    if creature_sweep and not (creature_sweep == leitura.SOFT and answer.single.get('creature') == leitura.FULL):
        mark('wipe', _spot(text, _ACTS))
    elif any(target in hits for target in ALVOS[:4]) or 'land' in answer.single:
        spot = _spot(text, _ACTS)
        mark('removal', spot)
        for target in ALVOS:
            if target in hits:
                mark('removal_' + target, spot)
    counter = _first(_COUNTER, text)
    mark('counter', counter)
    mark('protection', counter or _protection(text))
    mark('tutor', _tutor(text))
    mark('recursion', _recursion(text))
    ends = vitorias(text, cmc)
    if ends:
        mark('win', next(iter(ends.values())))
    return found


def texto_de(card):
    """O texto que define a funcao: carta de duas faces vale pela frente, as outras pelas duas metades."""
    from .commanders import rules_text
    back = card.back_face_oracle_text if card.layout not in FRENTE_SO else ''
    return rules_text(card.name, card.oracle_text, back)


_lidas = {}             # (id, texto) -> funcoes: o texto nao muda entre pedidos
_GUARDADAS = 8000


def funcoes(card):
    """{funcao: trecho do texto} de uma carta do catalogo."""
    front = (card.type_line or '').split(' // ')[0]
    if 'Land' in front:
        return {'land': front}
    key = (card.id, card.oracle_text, card.back_face_oracle_text, card.cmc)
    found = _lidas.get(key)
    if found is None:
        if len(_lidas) >= _GUARDADAS:
            _lidas.clear()
        text = texto_de(card)
        found = do_texto(text, front, int(card.cmc or 0))
        # A justificativa aparece como esta escrita na carta, sem o lembrete entre parenteses
        back = card.back_face_oracle_text if card.layout not in FRENTE_SO else ''
        plain, printed = text.split('\n'), '\n'.join(part for part in (card.oracle_text, back) if part).split('\n')
        if len(plain) == len(printed):
            said = {line.strip('\u2022 '): re.sub(r'\s*\([^)]*\)', '', real).strip('\u2022 ') for line, real in zip(plain, printed)}
            found = {role: said.get(line) or line for role, line in found.items()}
        _lidas[key] = found
    return dict(found)


def contar(cartas):
    """{funcao: quantas} de uma lista de Card ou de (Card, quantidade)."""
    total = Counter()
    for row in cartas:
        card, quantity = row if isinstance(row, tuple) else (row, 1)
        for role in funcoes(card):
            total[role] += quantity
    return total
