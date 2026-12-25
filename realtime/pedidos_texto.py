"""PEDIDOS: o que o texto Oracle de uma carta pede dos outros jogadores. Sem Django.

    aims(name, type_line, text)        o que a carta faz com UM alvo (para sugerir o pedido ao dono)
    sweeps(name, type_line, text, x)   o que a carta faz com TODOS de um grupo (limpa-mesa)
    fees(name, type_line, text)        o "a menos que pague" que cai sobre outro jogador (Rhystic Study)

Tudo aqui so SUGERE: quem pede escolhe, e quem e dono da carta decide. Frase que nao da para ler
inteira sai com `loose` (a tela manda conferir) ou nao sai (a tela pergunta).
"""
import re
from dataclasses import dataclass, field, replace

from engine.assist import triggers as T
from engine.assist.reader import lines, sentences
from engine.bot import cards as C

# acao -> (como o dono le o botao, verbo no registro, precisa de numero?)
OPS = ('exile', 'destroy', 'bounce', 'sacrifice', 'shuffle', 'top', 'bottom', 'control', 'tap', 'untap', 'counter',
       'damage', 'shrink', 'other')
_N = r"(X|\d+|an?|one|two|three|four|five|six|seven|eight|nine|ten|that many)"
_MANY = r'(?:up to (?:one|two|three|four|X|\d+) )?(?:another |other |one |two |three |four |X )?(?:other )?targets? '
_WORDS = {'one': 1, 'two': 2, 'three': 3, 'four': 4, 'five': 5, 'six': 6, 'seven': 7, 'eight': 8, 'nine': 9, 'ten': 10,
          'a': 1, 'an': 1}


def amount(word):
    """'3', 'two' -> int; 'X' e o que nao for numero -> None."""
    word = (word or '').strip()
    return int(word) if word.isdigit() else _WORDS.get(word.lower())


@dataclass(frozen=True)
class Group:
    """Que permanentes entram: um Filter do leitor de cartas e o que ele nao sabe dizer."""
    flt: object = None
    grounded: bool = False          # "without flying"
    others: bool = False            # "each other creature": a propria carta fica
    loose: bool = False             # havia uma condicao que o app nao leu
    not_kinds: tuple = ()           # "non-Dragon creatures"


@dataclass(frozen=True)
class Aim:
    op: str
    group: Group = None
    n: int = None
    counter: str = ''
    needs_n: bool = False           # o texto diz X (ou "igual ao poder"): quem pede informa
    riders: tuple = ()
    raw: str = ''


@dataclass(frozen=True)
class Sweep:
    op: str
    group: Group = None
    n: int = None                   # dano, -N/-N, ou quantas cada um sacrifica
    counter: str = ''
    who: str = 'each'               # 'each' | 'opp' | 'one' (um jogador escolhido): quem perde
    pick: bool = False              # cada jogador escolhe N das suas (Innocent Blood)
    keep: tuple = ()                # o que cada um GUARDA: ('n', 2) | ('power', 4) | ('kinds', ('artifact', ...)); o resto sai
    needs_x: bool = False
    modal: bool = False
    riders: tuple = ()
    raw: str = ''


@dataclass(frozen=True)
class Fee:
    trigger: object                 # gatilho lido por engine/assist/triggers.py
    cost: str                       # '1', '2', 'X' (Esper Sentinel: o poder dela)
    effect: str = 'other'           # 'draw' | 'treasure' | 'lose' | 'other'
    n: int = 1
    may: bool = False
    said: str = ''
    first: bool = False             # "their first ... spell each turn"
    marks: dict = field(default_factory=dict, hash=False, compare=False)


# ---------------------------------------------------------------- que cartas
_STOP = re.compile(r'[,.;]| until | unless | if | then | where | equal to | this turn')
_NONFLY = re.compile(r' without flying\b')


def group_of(text, many=False):
    """'creature an opponent controls with power 4 or less gets...' -> Group com o maior trecho que deu para ler."""
    text = (text or '').strip()
    grounded = bool(_NONFLY.search(text[:80]))
    if grounded:
        text = _NONFLY.sub('', text, count=1)
    if many:
        text = C._singular(re.sub(r', and | and (?:all |each )?', ' and/or ', text))
        text = re.sub(r', (?=[a-z]+(?:,| and/or ))', ' and/or ', text)
        text = re.sub(r' (?:that player controls|they control|of their choice|target (?:player|opponent) controls)\b', '', text).strip()
        text = re.sub(r'^(.*?)\bpermanents? that (?:are not|aren\'t) legendary\b', r'nonlegendary \1permanent', text)
    kind = re.match(r"(non-)?([A-Z][a-z]+) (?=(?:creature|permanent)s?\b)", text)
    if kind:
        text = text[kind.end():]
    others = bool(re.match(r'(?:all |each )?other ', text, re.I))
    text = re.sub(r'^(?:all |each )?other ', '', text, flags=re.I)
    words = text.split()
    for size in range(min(len(words), 18), 0, -1):
        piece = ' '.join(words[:size]).rstrip('.,;')
        following = words[size] if size < len(words) else ''
        if following.lower().rstrip('s.,') in ('card', 'spell', 'player', 'opponent') and not piece.endswith(','):
            continue
        flt = C.parse_target(re.sub(r' and/or ', ' or ', piece))
        if flt is None:
            continue
        rest = ' ' + ' '.join(words[size:])
        if kind and not kind.group(1):
            flt = replace(flt, subtypes=(kind.group(2),))
        barred = (kind.group(2),) if kind and kind.group(1) else ()
        loose = bool(re.match(r" (?:with|that|of|except|if|you|which|each|other than|and/or|tokens?\b|an? )", rest))
        if re.match(r' tokens?\b', rest):
            return Group(replace(flt, needs=(*flt.needs,)), grounded, others, True, barred)
        return Group(flt, grounded, others, loose, barred)
    return None


# ---------------------------------------------------------------- o que acompanha o efeito
_LIFE = re.compile(r"(?:its|that (?:creature|permanent|artifact|land|enchantment|planeswalker)'s|their) controller gains (\d+) life", re.I)
_LIFE_BY = re.compile(r'controller gains life equal to its (power|toughness|mana value)', re.I)
_MAKES = re.compile(r"(?:controller|owner|that player|they)s? (creates? [^.]+)", re.I)
_LAND = re.compile(r"(?:controller|that player|they)s? may search their library for (?:a|up to \w+) basic land", re.I)
_DRAWS = re.compile(r"(?:controller|owner|that player) (?:may )?draws? (a card|\w+ cards)", re.I)


def riders_of(text):
    """O que o DONO da carta ganha junto (a ficha do Beast Within, a vida do Swords)."""
    out = []
    found = _LIFE.search(text)
    if found:
        out.append(('life', int(found.group(1))))
    found = _LIFE_BY.search(text)
    if found:
        out.append(('life_by', found.group(1).lower()))
    found = _MAKES.search(text)
    if found:
        made = C.parse_token(re.sub(r'^creates?', 'create', found.group(1).strip(), flags=re.I))
        if made is not None:
            out.append(('token', made))
        else:
            out.append(('note', 'cria ficha: veja o texto'))
    if _LAND.search(text):
        out.append(('note', 'pode buscar um terreno básico'))
    found = _DRAWS.search(text)
    if found:
        word = found.group(1).split()[0]
        out.append(('draw', amount(word) or 1))
    return tuple(out)


# ---------------------------------------------------------------- um alvo
def _aim_rules():
    owner = r" (?:to|into|on|onto) (?:its|their|that \w+'s|the top or bottom of its)"
    return (
        (re.compile(r'\bdestroys? ' + _MANY + r'(.+)', re.I), 'destroy'),
        (re.compile(r'\bexiles? ' + _MANY + r'(.+)', re.I), 'exile'),
        (re.compile(r'\breturns? ' + _MANY + r"(.+?)" + owner + r" owners?'?s? hands?", re.I), 'bounce'),
        (re.compile(r'\bputs? ' + _MANY + r"(.+?) on top of (?:its|their) owner", re.I), 'top'),
        (re.compile(r'\bputs? ' + _MANY + r"(.+?) on the bottom of (?:its|their) owner", re.I), 'bottom'),
        (re.compile(r'\bputs? ' + _MANY + r"(.+?) into its owner's library (?:second|third)", re.I), 'top'),
        (re.compile(r'\bowners? of ' + _MANY + r'(.+?) shuffles? it into', re.I), 'shuffle'),
        (re.compile(r'\bshuffles? ' + _MANY + r"(.+?) into (?:its|their) owner", re.I), 'shuffle'),
        (re.compile(r'\bgains? control of ' + _MANY + r'(.+)', re.I), 'control'),
        (re.compile(r'\btap or untap ' + _MANY + r'(.+)', re.I), 'tap'),
        (re.compile(r'(?<!or )\btap ' + _MANY + r'(.+)', re.I), 'tap'),
        (re.compile(r'\buntap ' + _MANY + r'(.+)', re.I), 'untap'),
    )


_AIMS = _aim_rules()
_COUNTER = re.compile(r'\bputs? ' + _N + r' ([+-]\d/[+-]\d|[a-z]+) counters? on ' + _MANY + r'(.+)', re.I)
_DAMAGE = re.compile(r'\bdeals? (?:' + _N + r' damage|damage (equal to [^.]+?)) to (any (?:other )?target|' + _MANY + r'(.+))', re.I)
_DAMAGE_BY = re.compile(r'\bdeals? damage to ' + _MANY + r'(.+?) (?:equal to|based on)', re.I)
_SHRINK = re.compile(_MANY + r'(.+?) gets? -(\d+|X)/-(\d+|X)\b', re.I)
_EDICT = re.compile(r'\btarget (?:player|opponent) sacrifices (?:an?|one|two|X|\d+) ([^.]+)', re.I)
_CONTROL_AURA = re.compile(r'^You control enchanted (creature|permanent|artifact|land|planeswalker|enchantment)\b', re.I)
_ANY = Group(C.Filter(types=('creature', 'planeswalker')))


def _group_or_none(words):
    if re.match(r'(?:player|opponent|spell|card|graveyard)', words or '', re.I):
        return None
    return group_of(words)


def _clean(name, text):
    return [line for line in lines(text or '', name)]


def aims(name, type_line, text):
    """O que a carta pode fazer com um alvo, na ordem do texto e sem repetir."""
    out = []
    text = re.sub(r'\byou own(?: or control)?\b', 'you control', text or '')     # "target creature you own": nunca e a do outro
    for line in _clean(name, text):
        body = line.body
        if '"' in body:
            body = re.sub(r'"[^"]*"', '""', body)
        control = _CONTROL_AURA.match(body)
        if control:
            out.append(Aim('control', group_of(control.group(1)), raw=line.raw))
            continue
        after = sentences(body)
        for index, sentence in enumerate(after):
            rest = '. '.join(after[index:index + 4])
            made = _aims_of(sentence, riders_of(rest), line.raw)
            out.extend(made)
    seen, kept = set(), []
    for aim in out:
        key = (aim.op, aim.n, aim.counter, aim.group)
        if key not in seen:
            seen.add(key)
            kept.append(aim)
    return tuple(kept[:8])


def _aims_of(sentence, riders, raw):
    found = []
    for pattern, op in _AIMS:
        match = pattern.search(sentence)
        group = _group_or_none(match.group(1)) if match else None
        if group is not None and group.flt.controller != 'you':
            found.append((match.start(), Aim(op, group, riders=riders if op not in ('tap', 'untap') else (), raw=raw)))
            if 'tap or untap' in match.group(0).lower():
                found.append((match.start() + 1, Aim('untap', group, raw=raw)))
    match = _COUNTER.search(sentence)
    if match:
        group = _group_or_none(match.group(3))
        if group is not None and group.flt.controller != 'you':
            count = amount(match.group(1))
            found.append((match.start(), Aim('counter', group, count, match.group(2), count is None, raw=raw)))
    match = _DAMAGE.search(sentence)
    if match:
        group = _ANY if match.group(3).lower().startswith('any') else _group_or_none(match.group(4))
        if group is not None and group.flt.controller != 'you':
            count = amount(match.group(1))
            found.append((match.start(), Aim('damage', group, count, needs_n=count is None, riders=riders, raw=raw)))
    match = None if match else _DAMAGE_BY.search(sentence)
    if match:
        group = _group_or_none(match.group(1))
        if group is not None:
            found.append((match.start(), Aim('damage', group, needs_n=True, raw=raw)))
    match = _SHRINK.search(sentence)
    if match and match.group(2) == match.group(3):
        group = _group_or_none(match.group(1))
        if group is not None:
            count = amount(match.group(2))
            found.append((match.start(), Aim('shrink', group, count, needs_n=count is None, raw=raw)))
    match = _EDICT.search(sentence)
    if match:
        group = group_of(match.group(1))
        if group is not None:
            found.append((match.start(), Aim('sacrifice', replace(group, loose=False), riders=riders, raw=raw)))
    return [aim for _, aim in sorted(found, key=lambda item: item[0])]


# ---------------------------------------------------------------- todos de um grupo
_ALL = re.compile(r'^(?:(?:.+?,? )?then )?(destroy|exile|tap) (?:all|each) (.+)$', re.I)
_ALL_BACK = re.compile(r"^return (?:all|each) (.+?) to (?:their|its) owners?'?s? hands?", re.I)
_ALL_LIBRARY = re.compile(r"^put all (.+?) on the bottom of their owners?'?s? librar", re.I)
_ALL_DAMAGE = re.compile(r'\bdeals? (?:' + _N + r' damage|damage (equal to [^.]+?)) to each (?!player|opponent)(.+)', re.I)
_ALL_COUNTER = re.compile(r'^put ' + _N + r' ([+-]\d/[+-]\d|[a-z]+) counters? on each (.+)$', re.I)
_ALL_SHRINK = re.compile(r'^(?:all |each )?((?:other )?(?:non\S+ )*creatures? .*?)\s?gets? -(\d+|X)/-(\d+|X) until', re.I)
_EACH_SACS = re.compile(r'^each (player|opponent|other player) sacrifices (all|an?|one|two|three|four|five|six|X|\d+) (.+)$', re.I)
_KEEPS = re.compile(r'^each (player|opponent|other player) chooses (.+?),? (?:then|and) (sacrifice|destroy)s (?:the rest|all other .+)$', re.I)
_KEEP_POWER = re.compile(r'^any number of (.+?) with total power (\d+) or less$', re.I)
_KEEP_KINDS = (re.compile(r'^from among the ((?:nonland )?permanents) they control (.+)$', re.I),
               re.compile(r'^(.+) from among the ((?:nonland )?permanents) they control$', re.I))
_KEEP_N = re.compile(r'^(?:up to )?(an?|one|two|three|four|five|six|\d+) (?!number of )(.+)$', re.I)
_KEEP_KIND = re.compile(r'(?:, and |, | and )?an? (artifact|creature|enchantment|planeswalker|land|battle)', re.I)
_BOUND = re.compile(r"^(?:When(?:ever)? [^,]+, |At [^,]+, |(?:[^:.]{1,120}): )(?:if [^,]+, )?(?:you may )?", re.I)
_BULLET = re.compile('^\u2022 *(?:[^\u2014.]{1,40} \u2014 )?')


def sweeps(name, type_line, text, x=None):
    """Os jeitos de limpar a mesa que a carta tem. Modal: um por marca (a tela pergunta qual)."""
    out = []
    overload = re.search(r'^Overload\b', text or '', re.M | re.I)
    for line in _clean(name, text):
        body = line.body
        modal = body.startswith('\u2022')
        body = _BULLET.sub('', body)
        body = re.sub(r'"[^"]*"', '""', body)
        body = re.sub(r'(each player chooses [^.]+)\. Destroy the rest', r'\1, then destroys the rest', body, flags=re.I)
        parts = sentences(body)
        for index, sentence in enumerate(parts):
            rest = '. '.join(parts[index:index + 3])
            tries = [_BOUND.sub('', sentence).strip()]
            if overload:
                tries.append(re.sub(r'\btarget\b', 'each', tries[0]))
            for said in tries:
                sweep = _sweep_of(said, x, modal or (bool(overload) and said != tries[0]), riders_of(rest), line.raw)
                if sweep is not None:
                    out.append(sweep)
                    break
    return tuple(out[:8])


def _sweep_of(said, x, modal, riders, raw):
    needs = bool(re.search(r'\bX\b', said)) and x is None
    if x is not None:
        said = re.sub(r'\bX\b', str(int(x)), said)
    else:
        said = re.sub(r'\bmana value X\b', 'mana value 0', said)

    def made(op, words, **extra):
        group = group_of(words, many=True)
        if group is None:
            return None
        who = 'opp' if group.flt.controller == 'opp' else 'each'
        if group.flt.controller == 'you':
            return None
        if re.search(r'\btarget (?:player|opponent) controls\b', words):
            who = 'one'
        return Sweep(op, group, who=who, needs_x=needs, modal=modal, riders=riders, raw=raw, **extra)

    match = _KEEPS.match(said)
    if match:
        words, keep = _kept(match.group(2).strip())
        found = made(match.group(3).lower(), words, keep=keep) if keep else None
        return replace(found, who='each' if match.group(1).lower() == 'player' else 'opp') if found else None
    match = _ALL.match(said)
    if match:
        if re.search(r'\b(?:cards?|graveyards?|spells?)\b', match.group(2).split(',')[0]) and 'creature' not in match.group(2)[:30]:
            return None
        return made(match.group(1).lower(), match.group(2))
    match = _ALL_BACK.match(said)
    if match:
        return made('bounce', match.group(1))
    match = _ALL_LIBRARY.match(said)
    if match:
        return made('bottom', match.group(1))
    match = _ALL_DAMAGE.search(said)
    if match:
        words = re.split(r' and (?:each|to each) (?:player|opponent)', match.group(3))[0]
        count = amount(match.group(1))
        found = made('damage', words, n=count)
        return replace(found, needs_x=count is None) if found else None
    match = _ALL_COUNTER.match(said)
    if match:
        count = amount(match.group(1))
        found = made('counter', match.group(3), n=count, counter=match.group(2))
        return replace(found, needs_x=count is None) if found else None
    match = _ALL_SHRINK.match(said)
    if match and match.group(2) == match.group(3):
        count = amount(match.group(2))
        found = made('shrink', match.group(1), n=count)
        return replace(found, needs_x=count is None) if found else None
    match = _EACH_SACS.match(said)
    if match:
        whole = match.group(2).lower() == 'all'
        count = None if whole else amount(match.group(2))
        found = made('sacrifice', match.group(3), n=count, pick=not whole)
        if found:
            who = 'each' if match.group(1).lower() == 'player' else 'opp'
            return replace(found, who=who, needs_x=not whole and count is None)
    return None


def _kept(said):
    """(de que grupo, o que cada um guarda) em "any number of creatures they control with total power 4 or less"."""
    match = _KEEP_POWER.match(said)
    if match:
        return match.group(1), ('power', int(match.group(2)))
    for index, pattern in enumerate(_KEEP_KINDS):
        match = pattern.match(said)
        if match:
            group, listed = match.group(1 + index), match.group(2 - index)
            kinds = tuple(kind.lower() for kind in _KEEP_KIND.findall(listed))
            return (group, ('kinds', kinds)) if kinds and not _KEEP_KIND.sub('', listed).strip() else ('', ())
    match = _KEEP_N.match(said)
    return (match.group(2), ('n', amount(match.group(1)))) if match and ' from ' not in match.group(2) else ('', ())


def fits(group, perm, me):
    """A permanente (engine/bot/view.Perm) entra no grupo, para quem joga no assento `me`?"""
    from engine.bot.view import filter_match
    if group is None or group.flt is None:
        return True
    if group.grounded and perm.has('flying'):
        return False
    if group.not_kinds and set(group.not_kinds) & set(() if perm.face_down else perm.info.subtypes):
        return False
    return filter_match(replace(group.flt, combat=False), perm, me)


# ---------------------------------------------------------------- imposto
_PAYS = re.compile(r"(.+?) unless (?:that player|they|he or she|that (?:spell|creature)'s controller) pays? "
                   r"((?:\{[^}]+\})+)(?:, where X is ~'s power)?", re.I)
_PAYS_FIRST = re.compile(r"(?:that player|they) may pay ((?:\{[^}]+\})+)\. If (?:the player|that player|they) "
                         r"(?:doesn't|does not|don't), (.+)", re.I)


def fees(name, type_line, text):
    """Os gatilhos "a menos que aquele jogador pague" desta permanente."""
    if 'pay' not in (text or ''):
        return ()
    out = []
    for trigger in T.every_trigger(name, type_line, text):
        if trigger.event not in (T.CAST, T.DRAW) or trigger.scope == T.YOU:
            continue
        said = (trigger.effect_text or '').strip()
        match = _PAYS.search(said)
        if match:
            what, cost = match.group(1), match.group(2)
        else:
            match = _PAYS_FIRST.search(said)
            if not match:
                continue
            what, cost = match.group(2), match.group(1)
        may = bool(re.match(r'you may ', what, re.I))
        what = re.sub(r'^you may ', '', what.strip(), flags=re.I)
        kind, n = 'other', 1
        drawn = re.fullmatch(r'(?:you )?draws? (a card|(\w+) cards)\.?', what, re.I)
        made = re.fullmatch(r'(?:you )?creates? (a|\w+) Treasure tokens?\.?', what, re.I)
        lost = re.fullmatch(r'(?:that player|they) loses? (\d+) life\.?', what, re.I)
        if drawn:
            kind, n = 'draw', amount(drawn.group(2)) or 1
        elif made:
            kind, n = 'treasure', amount(made.group(1)) or 1
        elif lost:
            kind, n = 'lose', int(lost.group(1))
        out.append(Fee(trigger, ''.join(re.findall(r'\{([^}]+)\}', cost)), kind, n, may, what[:120], bool(trigger.first)))
    return tuple(out)
