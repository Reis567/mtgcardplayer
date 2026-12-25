"""AUTOPAY: monta a previa do pagamento.

Junta o custo (costs.py), as fontes (sources.py) e a busca (solver.py) num dicionario pronto
para a tela e para o servidor conferir na confirmacao. Sem Django: recebe tudo ja lido.

A mesma funcao (`build_preview`) serve a previa e a confirmacao: com os mesmos dados e o
mesmo pedido ela devolve sempre o mesmo plano, e a assinatura (`sig`) prova isso.
"""
import hashlib
import itertools
import json
import re
from dataclasses import dataclass, field

from . import costs as C
from .solver import ANY, Choice, Source, solve
from .sources import flexibility, spell_allows, spend_label

X_MAX = 99
ADJUST_MAX = 30
AMOUNT_MAX = 60        # quantidade informada pelo jogador numa fonte que conta coisas da mesa
EXTRA_MAX = 20         # vezes que um custo opcional repetido (Multikicker) pode ser pago numa previa
DELVE_MAX = 40
ACTIVATIONS_MAX = 4    # fontes com custo de ativacao em mana usadas num mesmo plano
ACTIVATION_RUNS = 48   # quantas combinacoes delas a busca testa
_COLOR_WORDS = {'White': 'W', 'Blue': 'U', 'Black': 'B', 'Red': 'R', 'Green': 'G'}
_CARD_TYPES = ('Creature', 'Artifact', 'Enchantment', 'Planeswalker', 'Instant', 'Sorcery', 'Legendary', 'Battle')
# "Green spells you cast cost {1} less to cast." e variacoes: so a linha inteira, com valor fixo
_COST_MOD = re.compile(
    r'^(?:(?P<what>[A-Z][a-z]+(?: and [a-z]+)?) spells|Spells)(?P<who> you cast| your opponents cast)?'
    r' cost \{(?P<n>\d+)\} (?P<dir>less|more) to cast\.$')


@dataclass
class TableSource:
    """Permanente do jogador que o Auto-Pay reconheceu como fonte de mana."""
    id: str
    name: str
    options: list
    image: str = ''
    kind: str = 'other'        # land | artifact | creature | other
    tapped: bool = False
    notes: list = field(default_factory=list)
    auto: bool = True          # entra sozinha na sugestao
    warn: str = ''             # por que nao entra sozinha (enjoo de invocacao...)
    partial: bool = False      # tem outra habilidade de mana que nao foi reconhecida
    blocked: str = ''          # por que nao pode ser usada agora (Null Rod, ninguem pode pagar vida...)
    zone: str = 'battlefield'  # 'hand': a mana sai de uma carta da mao (Simian Spirit Guide)
    needs_color: bool = False  # gera "a cor escolhida" e a mesa ainda nao sabe qual: a tela pergunta
    chosen: str = ''           # a cor escolhida que a mesa guardou para esta carta
    amount: object = None      # quantidade que o jogador informou no lugar da contagem da mesa


@dataclass
class CostRule:
    """Linha de texto que muda o custo das magicas ("Spells you cast cost {1} less to cast.")."""
    source: str        # nome da permanente
    amount: int        # negativo reduz
    what: str = ''     # '' = todas; cor, tipo ou subtipo
    who: str = ''      # '' = todo mundo; 'you' = so quem controla; 'opponents' = so os oponentes
    mine: bool = True  # a permanente e de quem esta conjurando


# Qualquer frase que mexa no custo de conjurar; a que nao casa com _COST_MOD vira aviso.
# Pega tambem "costs three mana to cast" (Trinisphere) e "cost an additional ... to cast".
_COST_HINT = re.compile(r'\bcosts? [^.\n]*\bto cast\b', re.I)
# Outro jeito de pagar que uma permanente oferece (Omniscience, Fist of Suns, K'rrik, convocar
# dado por outra carta...). O Auto-Pay nao usa: so avisa, para o jogador pagar a mao se quiser.
_ALT_HINTS = (
    re.compile(r'rather than pay(?:ing)? the mana costs? (?:for|of) ', re.I),
    re.compile(r'\bin a cost, you may pay [^.]* rather than pay that mana', re.I),
    re.compile(r'^(?:once (?:during )?each (?:of your )?turns?, )?(?:you|any player) may cast [^.:]*\bspells?\b[^.:]*'
               r' without paying (?:its|their) mana costs?', re.I),
    re.compile(r'^[^.:]*\bspells?\b[^.:]* may be cast without paying (?:its|their) mana costs?', re.I),
    re.compile(r'^[^.:]*\bspells?\b[^.:]* ha(?:s|ve) (?:convoke|improvise|delve|affinity for [^.]+)\.', re.I),
)
_ALT_EVERYONE = re.compile(r'any player|each player|its controller|^(?:[a-z]+ )?spells have ', re.I)
_TRIGGER_START = re.compile(r'^(?:when|whenever|at the beginning) ', re.I)
# Opcoes que nao geram mana: a permanente e virada para pagar ESTA magica (Convoke, Improvise)
HELPERS = {'convocar': 'convoke', 'improvisar': 'improvise'}
# Categorias que a mesa nao sabe conferir ("Commander spells you cast...")
_UNSUPPORTED_WHAT = ('Commander', 'Premium')


def _what_supported(what):
    if ' and ' in what:
        return all(part.capitalize() in _CARD_TYPES for part in what.split(' and '))
    return what not in _UNSUPPORTED_WHAT


def unread_cost_lines(oracle_text):
    """Linhas de uma permanente que mudam o custo das magicas e que o Auto-Pay NAO calcula."""
    found = []
    for raw, gated in C.level_lines(oracle_text):
        line = re.sub(r'\s*\([^()]*\)', '', raw).strip()   # texto de lembrete nao conta
        if not _COST_HINT.search(line) or 'this spell' in line.lower():
            continue   # "this spell": e o custo da propria carta, nao o das outras
        match = _COST_MOD.match(line)
        if match and _what_supported(match.group('what') or '') and not gated:
            continue
        found.append(line)   # inclui a reducao do nivel 2 de uma Classe: a mesa nao sabe o nivel
    return found


def alt_cost_lines(oracle_text, mine=True):
    """Linhas de uma permanente que dao OUTRO jeito de pagar magicas (o Auto-Pay nao usa).

    mine: a permanente e de quem esta conjurando. "You may..." de um oponente nao vale para mim.
    """
    found = []
    for raw in (oracle_text or '').split('\n'):
        line = re.sub(r'\s*\([^()]*\)', '', raw).strip()
        low = line.lower()
        if not line or 'this spell' in low or _TRIGGER_START.match(line):
            continue
        if not any(pattern.search(line) for pattern in _ALT_HINTS):
            continue
        if mine or _ALT_EVERYONE.search(line):
            found.append(line)
    return found


def read_cost_rules(name, oracle_text, mine):
    """Regras de custo escritas numa permanente do campo."""
    rules = []
    for raw, gated in C.level_lines(oracle_text):
        match = _COST_MOD.match(raw.strip())
        if gated or not match or not _what_supported(match.group('what') or ''):
            continue   # linha de nivel (Classe, carta de nivel): nao e aplicada, vira aviso
        amount = int(match.group('n'))
        who = {' you cast': 'you', ' your opponents cast': 'opponents'}.get(match.group('who') or '', '')
        rules.append(CostRule(source=name, amount=-amount if match.group('dir') == 'less' else amount,
                              what=match.group('what') or '', who=who, mine=mine))
    return rules


def rule_applies(rule, type_line, colors):
    """A regra vale para uma magica com esta linha de tipo e estas cores, conjurada pelo jogador?"""
    if rule.who == 'you' and not rule.mine:
        return False
    if rule.who == 'opponents' and rule.mine:
        return False
    what = rule.what
    if not what:
        return True
    parts = re.split(r'\u2014| - ', type_line or '', maxsplit=1)
    front = parts[0]
    subtypes = parts[1].split() if len(parts) > 1 else []
    if what in _COLOR_WORDS:
        return _COLOR_WORDS[what] in (colors or ())
    if ' and ' in what:
        return any(part.capitalize() in front for part in what.split(' and '))
    if what == 'Noncreature':
        return 'Creature' not in front
    if what == 'Nonartifact':
        return 'Artifact' not in front
    if what == 'Permanent':
        return 'Instant' not in front and 'Sorcery' not in front
    if what == 'Multicolored':
        return len(colors or ()) > 1
    if what == 'Colorless':
        return not colors
    if what == 'Historic':
        return 'Legendary' in front or 'Artifact' in front or 'Saga' in subtypes
    if what in _CARD_TYPES:
        return what in front
    return ' ' not in what and what in subtypes


def mana_text(mana):
    return ''.join('{%s}' % m for m in mana)


def pool_text(pool):
    return ''.join('{%s}' % m * int(pool.get(m, 0)) for m in C.TYPES)


def clean_pool(raw):
    raw = raw if isinstance(raw, dict) else {}
    out = {}
    for mana in C.TYPES:
        try:
            value = int(raw.get(mana) or 0)
        except (TypeError, ValueError):
            value = 0
        out[mana] = max(0, min(99, value))
    return out


def _int(value, default, low, high):
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    return max(low, min(high, number))


def clean_request(raw):
    """Pedido da tela, ja sem nada estranho."""
    raw = raw if isinstance(raw, dict) else {}
    selection = raw.get('sources')
    if isinstance(selection, list):
        selection = [str(item) for item in selection[:80] if isinstance(item, str)]
        selection = list(dict.fromkeys(selection))
    else:
        selection = None
    choices = {}
    if isinstance(raw.get('choices'), dict):
        for key, value in list(raw['choices'].items())[:80]:
            if isinstance(key, str) and isinstance(value, int) and not isinstance(value, bool) and 0 <= value < 40:
                choices[key] = value
    phyrexian = []
    if isinstance(raw.get('phyrexian'), list):
        for item in raw['phyrexian'][:20]:
            if isinstance(item, int) and not isinstance(item, bool) and 0 <= item < 20 and item not in phyrexian:
                phyrexian.append(item)
    amounts = {}
    if isinstance(raw.get('amounts'), dict):
        for key, value in list(raw['amounts'].items())[:40]:
            if isinstance(key, str) and isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= AMOUNT_MAX:
                amounts[key] = value
    extras = {}
    if isinstance(raw.get('extras'), dict):
        for key, value in list(raw['extras'].items())[:30]:
            if isinstance(key, str) and len(key) <= 24 and isinstance(value, int) and not isinstance(value, bool) \
                    and 0 < value <= EXTRA_MAX:
                extras[key] = value
    return {
        'amounts': amounts,
        'extras': extras,
        'delve': _int(raw.get('delve'), 0, 0, DELVE_MAX),
        'face': _int(raw.get('face'), 0, 0, 3),
        'x': _int(raw.get('x'), 0, 0, X_MAX),
        'adjust': _int(raw.get('adjust'), 0, -ADJUST_MAX, ADJUST_MAX),
        'phyrexian': sorted(phyrexian),
        'sources': selection,
        'choices': choices,
        'prefer': 'few' if raw.get('prefer') == 'few' else 'safe',
    }


def _missing_text(missing, names=None):
    """O que faltou pagar, em simbolos. names: vaga hibrida -> o simbolo como esta na carta ({G/W}),
    que e o que tem desenho; montado noutra ordem ({W/G}) o simbolo nao existe."""
    generic = sum(1 for slot in missing if slot == ANY)
    out = []
    for slot in missing:
        if slot == ANY:
            continue
        ordered = [m for m in C.TYPES if m in slot]
        out.append((names or {}).get(slot) or '{%s}' % '/'.join(ordered))
    if generic:
        out.insert(0, '{%d}' % generic)
    return out


class _Costing:
    """Custo final de uma face: vagas para o resolvedor e o que mostrar na tela."""

    def __init__(self, cost, x, phyrexian, tax, rules_total, adjust):
        self.cost = cost
        self.x = x
        self.tax = tax
        self.rules_total = rules_total
        self.adjust = adjust
        self.fixed_slots = []        # vagas com cor, fora os hibridos monocolores
        self.mono = []               # simbolos {2/W}
        self.phyrexian_life = 0
        self.kept = []               # simbolos pagos com mana (para mostrar)
        self.phyrexian = []          # [{'index', 'symbol', 'life': bool}]
        index = 0
        for symbol in cost.symbols:
            if symbol.kind in (C.COLOR, C.COLORLESS, C.HYBRID):
                self.fixed_slots.append(frozenset(symbol.colors))
                self.kept.append(symbol.text)
            elif symbol.is_phyrexian:
                with_life = index in phyrexian
                self.phyrexian.append({'index': index, 'symbol': symbol.text, 'life': with_life})
                index += 1
                if with_life:
                    self.phyrexian_life += C.PHYREXIAN_LIFE
                else:
                    self.fixed_slots.append(frozenset(symbol.colors))
                    self.kept.append(symbol.text)
            elif symbol.kind == C.MONO_HYBRID:
                self.mono.append(symbol)
                self.kept.append(symbol.text)
        self.base_generic = cost.generic + x * cost.x_count
        self.generic = max(0, self.base_generic + tax + rules_total + adjust)

    def variants(self):
        """Cada jeito de pagar os hibridos monocolores: (vagas, generico)."""
        mono = self.mono[:6]
        for picks in itertools.product((True, False), repeat=len(mono)):
            slots = list(self.fixed_slots)
            extra = 0
            for symbol, with_color in zip(mono, picks):
                if with_color:
                    slots.append(frozenset(symbol.colors))
                else:
                    extra += symbol.amount
            for symbol in self.mono[6:]:
                slots.append(frozenset(symbol.colors))
            generic = max(0, self.base_generic + extra + self.tax + self.rules_total + self.adjust)
            yield slots + [None] * generic, generic

    @property
    def final_text(self):
        """O que sera pago com mana, em simbolos."""
        text = ''.join(self.kept)
        if self.generic or not text:
            text = '{%d}' % self.generic + text
        return text


def build_preview(spell, request, pool, sources, rules=(), life=40, node_limit=4000, identity=None,
                  blockers=(), no_life='', steps=False, needs=None):
    """Previa do pagamento.

    spell    {'object_id', 'name', 'image', 'faces': [Face], 'colors': [cores de cada face],
              'notes': [avisos de custo de cada face], 'tax': imposto do comandante}
             e, opcionais: 'options' [CostOption de cada face] (custos que o jogador escolhe),
             'reducers' [{'name', 'amount'} de cada face] (a propria carta custa menos pela mesa),
             'delve' (cartas do cemiterio que podem ser exiladas), 'zone', 'has_commander',
             'alt_faces' {chave da opcao: (linha de tipo, cores)} (Bestow e Aura, Disturb e o verso)
    request  o que a tela pediu (face, x, phyrexian, adjust, sources, choices, prefer, extras, delve)
    pool     reserva do jogador
    sources  lista de TableSource (todas as reconhecidas, viradas ou nao)
    rules    lista de CostRule de todo o campo
    identity cores do comandante ('' = desconhecida): desempata o que gastar no generico
    blockers cartas do campo que mudam a mana das fontes de um jeito que o Auto-Pay nao calcula
             (Contamination, Manabarbs, Humility...): com alguma, nao ha plano, o pagamento e manual
    no_life  carta do campo que impede pagar vida para conjurar (Yasharn): sem phyrexiana com vida
    steps    quem chama sabe executar o que vai alem de virar (sacrificar a fonte, exilar a carta da
             mao, ganhar vida): `after`, `no_tap` e `gain` de cada linha de plan['taps']. Sem isso
             essas opcoes nao entram em plano nenhum.
    needs    {cor: simbolos} que as OUTRAS cartas da mao pedem: entre fontes igualmente versateis, fica em pe a
             da cor que ainda vai fazer falta

    Vida PAGA (mana phyrexiana, "{T}, Pay 1 life") so se paga tendo essa vida; dano (Ancient Tomb,
    City of Brass) pode levar a zero, e ai a previa marca `lethal`.
    """
    request = clean_request(request)
    pool = clean_pool(pool)
    faces = spell['faces']
    face_index = request['face'] if request['face'] < len(faces) else 0
    face = faces[face_index]
    colors = tuple(spell.get('colors', [()] * len(faces))[face_index])
    cost = face.cost
    # ---- custos que o jogador escolhe: um alternativo (no lugar do custo de mana) e os opcionais a mais
    zone = spell.get('zone') or 'hand'
    every_option = list((spell.get('options') or [[]] * len(faces))[face_index])
    offered = [option for option in every_option
               if option.kind == 'add' or (option.zone == 'graveyard') == (zone == 'graveyard')]
    extras = {}
    alt = None
    shown_options = []
    for option in offered:
        off = ''
        if option.needs == 'commander' and not spell.get('has_commander'):
            off = 'você não controla um comandante'
        count = 0 if off else min(request['extras'].get(option.key, 0), EXTRA_MAX if option.repeat else 1)
        if option.kind == 'alt':
            if count and alt is None:
                alt = option
            else:
                count = 0
        shown_options.append([option, count, off])
    if zone == 'graveyard' and alt is None:
        # do cemiterio so se conjura por um custo desses: o primeiro que puder ja vem escolhido
        for item in shown_options:
            if item[0].kind == 'alt' and not item[2]:
                alt, item[1] = item[0], 1
                break
    symbols = list(C.parse_cost(alt.cost).symbols if alt is not None else cost.symbols)
    for option, count, _ in shown_options:
        if count:
            extras[option.key] = count
            if option.kind == 'add':
                symbols.extend(C.parse_cost(option.cost).symbols * count)
    request['extras'] = extras
    # Como a magica e por esse custo: Bestow nao e criatura, Prototype tem as cores do prototipo. Vale para as
    # regras de custo e para a mana de uso restrito.
    type_line = face.type_line
    if alt is not None and alt.key in (spell.get('alt_faces') or {}):
        type_line, colors = spell['alt_faces'][alt.key]
        colors = tuple(colors)
    printed = cost
    if alt is not None or extras:
        cost = C.ManaCost(''.join(symbol.text for symbol in symbols), tuple(symbols))
    out = {
        'object_id': spell['object_id'],
        'name': spell['name'],
        'image': spell.get('image', ''),
        'face': face_index,
        'faces': [{'index': f.index, 'name': f.name, 'mana_cost': f.mana_cost, 'type_line': f.type_line,
                   'is_land': f.is_land} for f in faces],
        'type_line': face.type_line,
        'pool': pool,
        'life': life,
        'manual': None,
        'plan': None,
        'alternatives': [],
        'sources': [],
        'notes': list(spell.get('notes', [[]] * len(faces))[face_index]),
        'request': request,
    }
    if face.is_land:
        out['manual'] = {'code': 'land', 'text': 'Esta face é um terreno: não há custo de mana para pagar.'}
    elif zone == 'graveyard' and alt is None:
        out['manual'] = {'code': 'zone', 'text': 'O Auto-Pay não sabe por qual custo esta carta sai do cemitério. O pagamento é manual.'}
    elif cost.is_empty and alt is None:
        out['manual'] = {'code': 'no_cost', 'text': 'Esta carta não tem custo de mana. O pagamento é manual.'}
    elif cost.unsupported:
        shown = ' '.join(symbol.text for symbol in cost.unsupported)
        out['manual'] = {'code': 'symbol', 'text': 'O custo tem um símbolo que o Auto-Pay não sabe pagar (%s). O pagamento é manual.' % shown}
    elif blockers:
        names = ', '.join(blockers)
        out['manual'] = {'code': 'effect', 'text': 'Na mesa: %s. Esse efeito muda a mana que as fontes geram e o Auto-Pay não o calcula. O pagamento é manual.' % names}

    # ---- custo final
    applied = [rule for rule in rules if rule_applies(rule, type_line, colors)]
    rules_total = sum(rule.amount for rule in applied)
    tax = int(spell.get('tax') or 0)
    x = request['x'] if cost.x_count else 0
    # a propria carta custa menos pelo que ha na mesa (Affinity, Undaunted): so no generico
    reducers = [item for item in (spell.get('reducers') or [[]] * len(faces))[face_index] if item.get('amount')]
    rules_total -= sum(int(item['amount']) for item in reducers)
    # Delve: cada carta exilada do cemiterio paga {1} do generico (o jogador exila a mao)
    delve_max = int(spell.get('delve') or 0) if face_index == 0 else 0
    delve = 0
    if delve_max:
        room = max(0, cost.generic + x * cost.x_count + tax + rules_total + request['adjust'])
        delve_max = min(delve_max, room, DELVE_MAX)
        delve = min(request['delve'], delve_max)
        rules_total -= delve
    request['delve'] = delve
    # Mana phyrexiana com vida: so com a vida para pagar, e se nada no campo proibir
    phyrexian = []
    life_budget = 0 if no_life else life
    for index in request['phyrexian']:
        if index < len(cost.phyrexian) and life_budget >= C.PHYREXIAN_LIFE:
            phyrexian.append(index)
            life_budget -= C.PHYREXIAN_LIFE
    costing = _Costing(cost, x, phyrexian, tax, rules_total, request['adjust'])
    for item in costing.phyrexian:
        item['can_life'] = item['life'] or life_budget >= C.PHYREXIAN_LIFE
    life_budget = max(0, life - costing.phyrexian_life)   # o que ainda da para pagar de vida nas fontes
    # Spree: "Choose one or more additional costs": sem nenhum modo a magica nao pode ser conjurada
    modes = [count for option, count, _ in shown_options if option.keyword == 'Spree']
    needs_mode = bool(modes) and not any(modes)
    todo = [{'label': option.label, 'text': option.note} for option, count, _ in shown_options if count and option.note]
    if delve:
        todo.append({'label': 'Delve', 'text': 'à mão: exile %d carta%s do seu cemitério' % (delve, '' if delve == 1 else 's')})
    out['cost'] = {
        'text': face.mana_cost,
        'printed': printed.text,
        'alt': alt.key if alt is not None else '',
        'options': [{'key': option.key, 'kind': option.kind, 'label': option.label, 'cost': option.cost,
                     'repeat': option.repeat, 'count': count, 'note': option.note, 'off': off}
                    for option, count, off in shown_options],
        'chosen': [option.label if count == 1 else '%s ×%d' % (option.label, count)
                   for option, count, _ in shown_options if count],
        'todo': todo,
        'reducers': [{'name': item['name'], 'amount': -int(item['amount'])} for item in reducers],
        'delve': {'value': delve, 'max': delve_max} if delve_max or delve else None,
        'zone': zone,
        'needs_mode': needs_mode,
        'symbols': [symbol.text for symbol in cost.symbols],
        'x_count': cost.x_count,
        'x': x,
        'phyrexian': costing.phyrexian,
        'phyrexian_life': costing.phyrexian_life,
        'no_life': no_life,
        'tax': tax,
        'rules': [{'name': rule.source, 'amount': rule.amount} for rule in applied],
        'adjust': request['adjust'],
        'generic': costing.generic,
        'final': costing.final_text,
        'floor': costing.base_generic + tax + rules_total + request['adjust'] < 0,
    }
    request['x'] = x
    request['phyrexian'] = phyrexian
    slot_names = {}
    for symbol in cost.symbols:
        if len(symbol.colors) > 1:
            slot_names.setdefault(frozenset(symbol.colors), '{%s/%s}' % tuple(symbol.colors[:2]))

    # ---- fontes
    usable = {}
    by_id = {source.id: source for source in sources}
    wants_colorless = any('C' in symbol.colors for symbol in cost.symbols)
    for source in sources:
        helps = bool(source.options) and all(option.pattern in HELPERS for option in source.options)
        if helps and (not steps or face_index != 0 or out['manual']):
            continue     # convocar/improvisar: so para a face que tem a palavra, e so para quem executa os passos
        allowed = [(index, option) for index, option in enumerate(source.options)
                   if spell_allows(option.spend, type_line, colors)
                   and (steps or not (option.after or option.gain or option.no_tap))
                   # ajuda que so paga generico entra como {C}; num custo que pede {C} de verdade ela nao serve
                   and (option.pattern not in HELPERS
                        or (steps and face_index == 0 and not (wants_colorless and option.mana == ('C',))))]
        blocked = source.blocked
        if not blocked and not allowed:
            if source.needs_color:
                blocked = 'diga a cor escolhida para esta carta'
            elif source.options and not steps and all(o.after or o.gain or o.no_tap for o in source.options):
                blocked = 'esta fonte pede mais do que virar: use-a à mão'
            else:
                blocked = 'a mana desta fonte não paga esta carta' if source.options else 'não pode ser ativada agora'
        if not blocked and all(option.life > life_budget for _, option in allowed):
            blocked = 'você não tem vida para pagar o custo desta fonte'
        if not blocked and not any(option.mana for _, option in allowed):
            blocked = 'não gera mana agora (%s)' % (allowed[0][1].count_note or 'quantidade zero')
        if blocked:
            allowed = []
        else:
            allowed = [(index, option) for index, option in allowed if option.life <= life_budget and option.mana]
        counted = next((option for option in source.options if option.unit), None)
        entry = {
            'id': source.id, 'name': source.name, 'image': source.image, 'kind': source.kind,
            'tapped': source.tapped, 'warn': source.warn, 'notes': list(source.notes), 'partial': source.partial,
            'auto': source.auto and not source.tapped and any(not option.explicit for _, option in allowed),
            'options': [{'i': index, 'mana': list(option.mana), 'damage': option.damage, 'life': option.life,
                         'notes': list(option.notes), 'spend': spend_label(option.spend), 'cost': option.cost_text,
                         'after': option.after, 'gain': option.gain, 'explicit': option.explicit,
                         'helper': HELPERS.get(option.pattern, '')}
                        for index, option in allowed],
            'blocked': blocked, 'zone': source.zone,
            'needs_color': source.needs_color, 'chosen': source.chosen,
        }
        if counted is not None:
            entry['count'] = {'amount': counted.count, 'note': counted.count_note, 'by_hand': source.amount is not None}
        out['sources'].append(entry)
        if not source.tapped and allowed:
            usable[source.id] = allowed
    out['tapped_sources'] = sum(1 for source in sources if source.tapped and source.zone == 'battlefield')
    if out['manual']:
        out['sig'] = _signature(out)
        return out

    selection = request['sources']
    forced = selection is not None
    invalid = []
    if forced:
        invalid = [sid for sid in selection if sid not in usable]
        chosen_ids = [sid for sid in selection if sid in usable]
    else:
        chosen_ids = [sid for sid in usable if by_id[sid].auto and any(not option.explicit for _, option in usable[sid])]
    out['invalid_sources'] = invalid
    spell_needs = set()
    for symbol in cost.symbols:
        spell_needs.update(symbol.colors)

    def options_for(sid, by_hand):
        """As opcoes da fonte que valem nesta conta. `by_hand`: o jogador marcou a fonte a dedo."""
        allowed = usable[sid]
        wanted = request['choices'].get(sid) if by_hand else None
        if wanted is not None and any(index == wanted for index, _ in allowed):
            return [(index, option) for index, option in allowed if index == wanted]
        free = [(index, option) for index, option in allowed if not option.explicit]
        # so opcoes que pedem escolha (sacrificar, exilar da mao): marcar a fonte ja e a escolha
        return free if free or not by_hand else allowed

    def flex_of(sid, allowed):
        wanted = max((min(4, int((needs or {}).get(mana, 0))) for _, option in allowed for mana in option.mana), default=0)
        return flexibility([option for _, option in allowed], identity) + (3 if by_id[sid].kind == 'creature' else 0) + wanted

    def as_choice(option):
        return Choice(mana=option.mana, life=option.life_loss, penalty=option.penalty, restricted=bool(option.spend))

    def best_solution(ids, prefer, is_forced, by_hand=None):
        """Melhor pagamento com as fontes `ids`. Devolve (_Paid, {id: (Source, opcoes)}).

        As fontes com custo de ativacao em mana (Signet, terreno de filtro) entram por fora da busca:
        para cada conjunto delas, o custo vira vaga a pagar e a mana que geram entra como mana solta.
        O plano so vale se existir uma ORDEM em que cada uma e paga antes de gerar (_Activations.order).
        """
        by_hand = is_forced if by_hand is None else by_hand
        plain, paid = [], []
        for sid in ids:
            allowed = options_for(sid, by_hand)
            free = [(index, option) for index, option in allowed if not option.cost]
            costly = [(index, option) for index, option in allowed if option.cost]
            if free:
                plain.append((Source(id=sid, choices=tuple(as_choice(option) for _, option in free),
                                     flex=flex_of(sid, free)), free))
            if costly:
                paid.append((sid, costly, not free, flex_of(sid, costly)))
        lookup = {source.id: (source, allowed) for source, allowed in plain}
        variants = list(costing.variants())
        limit = max(300, node_limit // len(variants))   # muitos hibridos monocolores: a busca de cada jeito e mais curta
        best = None

        def consider(found):
            nonlocal best
            if best is None or found.rank(prefer) < best.rank(prefer):
                best = found

        must = [sid for sid, _, only, _ in paid if is_forced and only]
        needs = set(spell_needs)
        for _, costly, _, _ in paid:
            for _, option in costly:
                for slot in option.cost:
                    if len(slot) < len(C.TYPES):
                        needs.update(slot)
        plain_sources = [source for source, _ in plain]
        for slots, generic in variants:
            if not must:
                base = _Paid(solve(slots, pool, plain_sources, forced=is_forced, prefer=prefer, node_limit=limit))
                consider(base)
                if not paid or (not is_forced and base.payable and not base.life and not base.penalty):
                    continue     # ja fecha sem custo nenhum: a fonte com custo de ativacao fica em pe
            runs = 0
            tried = None
            for activations in _activation_sets(paid, must, is_forced, spell_needs):
                tried = tried or activations
                if runs >= ACTIVATION_RUNS:
                    break
                active = {sid for sid, _, _, _ in activations}
                others = [source for source in plain_sources if source.id not in active]   # a mesma carta nao vira duas vezes
                for order in itertools.permutations(activations):
                    for state in _paid_in_order(order, pool, others, needs):
                        runs += 1
                        if runs > ACTIVATION_RUNS:
                            break
                        rest = [source for source in others if source.id not in state['used']]
                        solution = solve(slots, state['pool'], rest, forced=is_forced, prefer=prefer,
                                         node_limit=max(200, limit // 3))
                        if solution.payable:
                            consider(_Paid(solution, tuple(order), state))
                    if runs > ACTIVATION_RUNS:
                        break
            if best is None and tried:
                # o jogador marcou uma fonte com custo de ativacao e nao ha mana para ativa-la
                active = {sid for sid, _, _, _ in tried}
                others = [source for source in plain_sources if source.id not in active]
                consider(_Paid(solve(slots, pool, others, forced=is_forced, prefer=prefer, node_limit=limit),
                               tuple(tried), None))
        return best, lookup

    def tap_rows(found, lookup):
        """As fontes do plano, na ordem da mesa: [(id, indice da opcao, Option)]."""
        rows = []
        for sid, choice in found.payers + list(found.solution.taps):
            source, allowed = lookup[sid]
            index, option = allowed[source.choices.index(choice)]
            rows.append((sid, index, option))
        rows.extend((sid, index, option) for sid, index, option, _ in found.activations)
        order = {sid: position for position, sid in enumerate(by_id)}
        rows.sort(key=lambda row: order.get(row[0], 0))
        return rows

    def plan_of(found, lookup):
        solution = found.solution
        taps = []
        life_parts = []
        effects = []
        gain = 0
        for sid, index, option in tap_rows(found, lookup):
            table_source = by_id[sid]
            notes = list(option.notes) + list(table_source.notes)
            if option.count_note:
                notes.append(option.count_note)
            if option.spend and option.pattern not in HELPERS:
                notes.append(spend_label(option.spend))
            taps.append({
                'id': sid, 'name': table_source.name, 'image': table_source.image, 'option': index,
                'mana': list(option.mana), 'damage': option.damage, 'life': option.life, 'notes': notes,
                'warn': table_source.warn, 'cost': option.cost_text, 'after': option.after,
                'no_tap': option.no_tap, 'gain': option.gain, 'zone': table_source.zone, 'explicit': option.explicit,
                'helper': HELPERS.get(option.pattern, ''),
            })
            gain += option.gain
            if option.damage:
                life_parts.append({'name': table_source.name, 'amount': option.damage, 'kind': 'damage'})
            if option.life:
                life_parts.append({'name': table_source.name, 'amount': option.life, 'kind': 'life'})
            for note in notes:
                if option.pattern in HELPERS:
                    break        # a linha do plano ja diz "convocar": nao repete no resumo
                text = '%s: %s' % (table_source.name, note)
                if text not in effects:
                    effects.append(text)
            if table_source.warn:
                text = '%s: %s' % (table_source.name, table_source.warn)
                if text not in effects:
                    effects.append(text)
        if costing.phyrexian_life:
            life_parts.append({'name': 'mana phyrexiana', 'amount': costing.phyrexian_life, 'kind': 'phyrexian'})
        life_loss = found.life + costing.phyrexian_life
        short = life_short(found, lookup)
        # com fonte de custo de ativacao, a busca final partiu da mana que estava solta depois das ativacoes
        start = found.pool if found.pool is not None else pool
        pool_after = {m: start[m] - solution.pool_used.get(m, 0) + solution.leftover.get(m, 0) for m in C.TYPES}
        pool_used = {m: pool[m] - pool_after[m] for m in C.TYPES if pool[m] > pool_after[m]}
        leftover = {m: pool_after[m] - pool[m] for m in C.TYPES if pool_after[m] > pool[m]}
        if leftover:
            effects.append('Sobra %s: fica na sua reserva.' % pool_text(leftover))
        if any(solution.wasted.values()):
            effects.append('Sobra %s com uso restrito: essa mana se perde.' % pool_text(solution.wasted))
        if gain:
            effects.append('Você ganha %d de vida.' % gain)
        missing = _missing_text(solution.missing, slot_names)
        if not found.valid:
            # nao ha mana para ATIVAR a fonte antes de ela gerar: e isso que falta primeiro
            missing = [option.cost_text for _, _, option, _ in found.activations]
        return {
            'payable': found.payable and not short and not needs_mode,
            'life_short': short,
            'missing': missing,
            'taps': taps,
            'pool_used': pool_used,
            'pool_after': pool_after,
            'leftover': leftover,
            'life_loss': life_loss,
            'life_gain': gain,
            'life_parts': life_parts,
            'life_after': life - life_loss,
            'lethal': life_loss > 0 and life - life_loss <= 0,
            'effects': effects,
            'mana_used': costing.final_text,
            'exhaustive': solution.exhaustive,
        }

    def life_short(found, lookup):
        """O plano pede PAGAR mais vida do que o jogador tem? (dano nao entra: dano pode matar)

        As habilidades de mana vem antes de pagar o custo da magica: o dano delas ja saiu da vida
        quando chega a hora de pagar a mana phyrexiana.
        """
        paid = damage = 0
        for _, _, option in tap_rows(found, lookup):
            paid += option.life
            damage += option.damage
        if paid > life:
            return True
        return bool(costing.phyrexian_life) and paid + damage + costing.phyrexian_life > life

    found, lookup = best_solution(chosen_ids, request['prefer'], forced)
    if not forced and request['prefer'] == 'few' and found.payable and life_short(found, lookup):
        # menos permanentes custava vida que nao ha: vale o plano que perde menos vida
        found, lookup = best_solution(chosen_ids, 'safe', False)
    out['plan'] = plan_of(found, lookup)
    out['mode'] = 'custom' if forced else request['prefer']

    if not forced:
        # Outra combinacao com consequencias diferentes: o jogador escolhe
        other = 'few' if request['prefer'] == 'safe' else 'safe'
        main = out['plan']
        if main['payable']:
            alt_found, alt_lookup = best_solution(chosen_ids, other, False)
            if alt_found.payable:
                alt = plan_of(alt_found, alt_lookup)
                if alt['payable'] and (len(alt['taps']), alt['life_loss']) != (len(main['taps']), main['life_loss']):
                    label = 'Virar menos permanentes' if other == 'few' else 'Perder menos vida'
                    out['alternatives'].append({'prefer': other, 'label': label, 'plan': alt})
        else:
            # Nao fecha com o que entra sozinho: fecha com as fontes que so entram por escolha do jogador
            # (sacrificar a permanente, exilar a carta da mao)? A tela oferece. As que ficaram de fora
            # por duvida (criatura que acabou de entrar, aura que a mesa nao sabe onde esta) NAO sao
            # oferecidas: o Auto-Pay nao sabe se elas geram mana agora.
            waiting = [sid for sid in usable if sid not in chosen_ids and not by_id[sid].warn]
            if waiting:
                wide, wide_lookup = best_solution(chosen_ids + waiting, 'safe', False, by_hand=True)
                wide_plan = plan_of(wide, wide_lookup) if wide.payable else None
                if wide_plan and wide_plan['payable']:
                    extra = [tap for tap in wide_plan['taps'] if tap['id'] in waiting]
                    out['offer'] = {
                        'sources': [tap['id'] for tap in wide_plan['taps']],
                        'choices': {tap['id']: tap['option'] for tap in wide_plan['taps']},
                        'extra': [{'id': tap['id'], 'name': tap['name'], 'after': tap['after'], 'warn': tap['warn'],
                                   'zone': tap['zone']} for tap in extra],
                        'life_loss': wide_plan['life_loss'], 'lethal': wide_plan['lethal'],
                    }
        if cost.x_count:
            plain_sources = [Source(id=sid, choices=tuple(as_choice(option) for _, option in options_for(sid, False)
                                                           if not option.cost), flex=0) for sid in chosen_ids]
            out['cost']['x_max'] = _x_max(cost, costing, request, pool, [s for s in plain_sources if s.choices], node_limit)
    out['sig'] = _signature(out)
    return out


class _Paid:
    """Um pagamento encontrado: o que a busca devolveu e as fontes com custo de ativacao que entram nele.

    state: como a mesa ficou depois das ativacoes (_paid_in_order); None com ativacoes = nao ha
    mana para ativa-las (o plano nao vale).
    """

    def __init__(self, solution, activations=(), state=None):
        self.solution = solution
        self.activations = activations     # ((id, indice, Option, versatilidade), ...) na ordem em que sao ativadas
        self.valid = not activations or state is not None
        state = state or {}
        self.payers = list(state.get('taps', ()))      # [(id, Choice)] viradas para pagar as ativacoes
        self.pool = state.get('pool')
        self.life = solution.life + state.get('life', 0) + sum(option.life_loss for _, _, option, _ in activations)
        self.penalty = solution.penalty + state.get('penalty', 0) + sum(option.penalty for _, _, option, _ in activations)
        self.taps = len(solution.taps) + len(self.payers) + len(activations)
        self.generated = (solution.generated + state.get('generated', 0)
                          + sum(len(option.mana) for _, _, option, _ in activations))
        self.flex = solution.flex + state.get('flex', 0) + sum(flex for _, _, _, flex in activations)

    @property
    def payable(self):
        return self.solution.payable and self.valid

    def rank(self, prefer):
        missing = len(self.solution.missing) + (0 if self.valid else 1)
        if prefer == 'few':
            return (missing, self.taps, self.life, self.penalty, self.generated, self.flex)
        return (missing, self.life, self.penalty, self.taps, self.generated, self.flex)


def _activation_sets(paid, must, forced, spell_needs):
    """Conjuntos de ativacoes a testar, dos menores para os maiores: listas de (id, indice, Option, flex).

    paid: [(id, [(indice, Option)], so tem opcao com custo, flex)]. Com `forced` (o jogador marcou
    as fontes) toda fonte de `must` entra; fora disso so entra a opcao que ajuda: gera mais do que
    custa, ou gera uma cor que o custo pede.
    """
    candidates = []
    for sid, costly, only, flex in paid:
        picks = []
        for index, option in costly:
            helps = len(option.mana) > len(option.cost) or any(mana in spell_needs for mana in option.mana)
            if forced or helps:
                picks.append((sid, index, option, flex))
        if picks:
            candidates.append(picks)
    low = len(must) if forced else 1
    top = min(len(candidates), ACTIVATIONS_MAX)
    for size in range(max(1, low), top + 1):
        for group in itertools.combinations(candidates, size):
            if forced and any(sid not in {picks[0][0] for picks in group} for sid in must):
                continue
            for activations in itertools.product(*group):
                yield list(activations)


def _paid_in_order(order, pool, plain, needs):
    """Ativa as fontes de `order` uma a uma e devolve cada jeito de a mesa ficar depois disso.

    Cada ativacao so e paga com mana que ja existe naquele momento: a da reserva, a que sobrou de
    uma fonte ja virada, a de uma ativacao anterior, ou a de uma fonte sem custo virada para isso
    (nunca mana com restricao de uso). E isso que impede o Signet de "pagar a si mesmo".

    needs: tipos de mana que ainda vao fazer falta (cores do custo e das ativacoes): para pagar
    um ponto generico basta a fonte mais barata que nao gere nenhum deles; se nao houver, cada
    jeito diferente e testado. Devolve dicionarios {pool, used, taps, life, penalty, flex, generated}.
    """
    steps = []
    for _, _, option, _ in order:
        steps.extend(('pay', slot) for slot in option.cost)
        steps.append(('make', option.mana))
    start = {'pool': {mana: int(pool.get(mana, 0)) for mana in C.TYPES}, 'used': frozenset(), 'taps': (),
             'life': 0, 'penalty': 0, 'flex': 0, 'generated': 0}

    def ways(state, slot):
        found = []
        for mana in slot:
            if state['pool'][mana] > 0:
                found.append((mana not in needs, 0, 0, 0, C.TYPES.index(mana), ('pool', mana)))
        seen = set()
        for source in plain:
            if source.id in state['used']:
                continue
            key = (source.choices, source.flex)
            if key in seen:
                continue     # fontes iguais: a primeira livre vale por todas
            seen.add(key)
            idle = not any(mana in needs for choice in source.choices for mana in choice.mana)
            for choice in source.choices:
                if choice.restricted:
                    continue
                for mana in dict.fromkeys(choice.mana):
                    if mana in slot:
                        spare = idle and not choice.life and not choice.penalty and len(choice.mana) == 1
                        found.append((spare, choice.life, choice.penalty, source.flex, C.TYPES.index(mana),
                                      ('tap', source, choice, mana)))
        spare = [item for item in found if item[0]]
        if spare:
            # nao faz falta em mais nada: um jeito so (a reserva antes de virar; depois a menos versatil)
            spare.sort(key=lambda item: (item[5][0] != 'pool', item[3], item[4]))
            return [spare[0][5]]
        found.sort(key=lambda item: (item[5][0] != 'pool', item[1], item[2], item[3], item[4]))
        return [item[5] for item in found]

    def go(state, position):
        if position == len(steps):
            yield state
            return
        kind, value = steps[position]
        if kind == 'make':
            after = dict(state['pool'])
            for mana in value:
                after[mana] += 1
            yield from go(dict(state, pool=after), position + 1)
            return
        for way in ways(state, value):
            after = dict(state['pool'])
            if way[0] == 'pool':
                after[way[1]] -= 1
                yield from go(dict(state, pool=after), position + 1)
                continue
            _, source, choice, mana = way
            for made in choice.mana:
                after[made] += 1
            after[mana] -= 1
            yield from go({
                'pool': after, 'used': state['used'] | {source.id}, 'taps': state['taps'] + ((source.id, choice),),
                'life': state['life'] + choice.life, 'penalty': state['penalty'] + choice.penalty,
                'flex': state['flex'] + source.flex, 'generated': state['generated'] + len(choice.mana),
            }, position + 1)

    yield from go(start, 0)


def _x_max(cost, costing, request, pool, solver_list, node_limit):
    """Maior X que as fontes sugeridas pagam."""
    capacity = sum(pool.values()) + sum(max(len(choice.mana) for choice in source.choices) for source in solver_list)
    high = min(X_MAX, max(0, capacity // max(1, cost.x_count)))

    def payable(value):
        trial = _Costing(cost, value, request['phyrexian'], costing.tax, costing.rules_total, costing.adjust)
        return any(solve(slots, pool, solver_list, node_limit=min(node_limit, 600)).payable
                   for slots, _ in trial.variants())

    # Se X paga, X - 1 tambem paga: busca binaria
    low = 0
    if not payable(0):
        return 0
    while low < high:
        middle = (low + high + 1) // 2
        if payable(middle):
            low = middle
        else:
            high = middle - 1
    return low


def _signature(preview):
    """Resumo do que a tela mostrou: a confirmacao so vale para o mesmo plano."""
    plan = preview.get('plan') or {}
    core = {
        'object': preview['object_id'], 'face': preview['face'],
        'manual': (preview.get('manual') or {}).get('code'),
        'final': (preview.get('cost') or {}).get('final'),
        'extras': sorted(((preview.get('request') or {}).get('extras') or {}).items()),
        'delve': (preview.get('request') or {}).get('delve'),
        'taps': [(tap['id'], tap['option']) for tap in plan.get('taps', [])],
        'pool_used': plan.get('pool_used'), 'pool_after': plan.get('pool_after'),
        'life': plan.get('life_loss'), 'payable': plan.get('payable'),
    }
    return hashlib.sha1(json.dumps(core, sort_keys=True).encode('utf-8')).hexdigest()[:16]
