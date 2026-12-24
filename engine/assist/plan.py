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
from .sources import SPEND_LABELS, flexibility, spell_allows

X_MAX = 99
ADJUST_MAX = 30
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
    return {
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


def _rank(solution, prefer):
    taps = len(solution.taps)
    if prefer == 'few':
        return (len(solution.missing), taps, solution.life, solution.penalty, solution.generated, solution.flex)
    return (len(solution.missing), solution.life, solution.penalty, taps, solution.generated, solution.flex)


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
                  blockers=(), no_life=''):
    """Previa do pagamento.

    spell    {'object_id', 'name', 'image', 'faces': [Face], 'colors': [cores de cada face],
              'notes': [avisos de custo de cada face], 'tax': imposto do comandante}
    request  o que a tela pediu (face, x, phyrexian, adjust, sources, choices, prefer)
    pool     reserva do jogador
    sources  lista de TableSource (todas as reconhecidas, viradas ou nao)
    rules    lista de CostRule de todo o campo
    identity cores do comandante ('' = desconhecida): desempata o que gastar no generico
    blockers cartas do campo que mudam a mana das fontes de um jeito que o Auto-Pay nao calcula
             (Contamination, Manabarbs, Humility...): com alguma, nao ha plano, o pagamento e manual
    no_life  carta do campo que impede pagar vida para conjurar (Yasharn): sem phyrexiana com vida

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
    elif cost.is_empty:
        out['manual'] = {'code': 'no_cost', 'text': 'Esta carta não tem custo de mana. O pagamento é manual.'}
    elif cost.unsupported:
        shown = ' '.join(symbol.text for symbol in cost.unsupported)
        out['manual'] = {'code': 'symbol', 'text': 'O custo tem um símbolo que o Auto-Pay não sabe pagar (%s). O pagamento é manual.' % shown}
    elif blockers:
        names = ', '.join(blockers)
        out['manual'] = {'code': 'effect', 'text': 'Na mesa: %s. Esse efeito muda a mana que as fontes geram e o Auto-Pay não o calcula. O pagamento é manual.' % names}

    # ---- custo final
    applied = [rule for rule in rules if rule_applies(rule, face.type_line, colors)]
    rules_total = sum(rule.amount for rule in applied)
    tax = int(spell.get('tax') or 0)
    x = request['x'] if cost.x_count else 0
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
    out['cost'] = {
        'text': face.mana_cost,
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
    for source in sources:
        allowed = [(index, option) for index, option in enumerate(source.options)
                   if spell_allows(option.spend, face.type_line, colors)]
        blocked = source.blocked
        if not blocked and not allowed:
            blocked = 'a mana desta fonte não paga esta carta' if source.options else 'não pode ser ativada agora'
        if not blocked and all(option.life > life_budget for _, option in allowed):
            blocked = 'você não tem vida para pagar o custo desta fonte'
        if blocked:
            allowed = []
        else:
            allowed = [(index, option) for index, option in allowed if option.life <= life_budget]
        entry = {
            'id': source.id, 'name': source.name, 'image': source.image, 'kind': source.kind,
            'tapped': source.tapped, 'auto': source.auto and not source.tapped and bool(allowed),
            'warn': source.warn, 'notes': list(source.notes), 'partial': source.partial,
            'options': [{'i': index, 'mana': list(option.mana), 'damage': option.damage, 'life': option.life,
                         'notes': list(option.notes), 'spend': SPEND_LABELS.get(option.spend, '')}
                        for index, option in allowed],
            'blocked': blocked,
        }
        out['sources'].append(entry)
        if not source.tapped and allowed:
            usable[source.id] = allowed
    out['tapped_sources'] = sum(1 for source in sources if source.tapped)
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
        chosen_ids = [sid for sid in usable if by_id[sid].auto]
    out['invalid_sources'] = invalid

    def solver_sources(ids):
        result = []
        for sid in ids:
            allowed = usable[sid]
            wanted = request['choices'].get(sid) if forced else None
            if wanted is not None and any(index == wanted for index, _ in allowed):
                allowed = [(index, option) for index, option in allowed if index == wanted]
            choices = tuple(Choice(mana=option.mana, life=option.life_loss, penalty=option.penalty,
                                   restricted=bool(option.spend)) for _, option in allowed)
            result.append((Source(id=sid, choices=choices, flex=flexibility([o for _, o in allowed], identity) + (3 if by_id[sid].kind == 'creature' else 0)), allowed))
        return result

    def best_solution(ids, prefer, is_forced):
        prepared = solver_sources(ids)
        best = None
        variants = list(costing.variants())
        limit = max(300, node_limit // len(variants))   # muitos hibridos monocolores: a busca de cada jeito e mais curta
        for slots, generic in variants:
            solution = solve(slots, pool, [source for source, _ in prepared], forced=is_forced,
                             prefer=prefer, node_limit=limit)
            if best is None or _rank(solution, prefer) < _rank(best[0], prefer):
                best = (solution, generic)
        return best[0], {source.id: (source, allowed) for source, allowed in prepared}

    def plan_of(solution, lookup):
        taps = []
        life_parts = []
        effects = []
        order = {sid: position for position, sid in enumerate(by_id)}
        for sid, choice in sorted(solution.taps, key=lambda item: order.get(item[0], 0)):
            source, allowed = lookup[sid]
            position = source.choices.index(choice)
            index, option = allowed[position]
            table_source = by_id[sid]
            notes = list(option.notes) + list(table_source.notes)
            if option.spend:
                notes.append(SPEND_LABELS.get(option.spend, ''))
            taps.append({
                'id': sid, 'name': table_source.name, 'image': table_source.image, 'option': index,
                'mana': list(option.mana), 'damage': option.damage, 'life': option.life, 'notes': notes,
                'warn': table_source.warn,
            })
            if option.damage:
                life_parts.append({'name': table_source.name, 'amount': option.damage, 'kind': 'damage'})
            if option.life:
                life_parts.append({'name': table_source.name, 'amount': option.life, 'kind': 'life'})
            for note in notes:
                text = '%s: %s' % (table_source.name, note)
                if text not in effects:
                    effects.append(text)
            if table_source.warn:
                text = '%s: %s' % (table_source.name, table_source.warn)
                if text not in effects:
                    effects.append(text)
        if costing.phyrexian_life:
            life_parts.append({'name': 'mana phyrexiana', 'amount': costing.phyrexian_life, 'kind': 'phyrexian'})
        life_loss = solution.life + costing.phyrexian_life
        short = life_short(solution, lookup)
        pool_after = {m: pool[m] - solution.pool_used.get(m, 0) + solution.leftover.get(m, 0) for m in C.TYPES}
        if any(solution.leftover.values()):
            effects.append('Sobra %s: fica na sua reserva.' % pool_text(solution.leftover))
        if any(solution.wasted.values()):
            effects.append('Sobra %s com uso restrito: essa mana se perde.' % pool_text(solution.wasted))
        return {
            'payable': solution.payable and not short,
            'life_short': short,
            'missing': _missing_text(solution.missing, slot_names),
            'taps': taps,
            'pool_used': {m: solution.pool_used.get(m, 0) for m in C.TYPES if solution.pool_used.get(m)},
            'pool_after': pool_after,
            'leftover': {m: v for m, v in solution.leftover.items() if v},
            'life_loss': life_loss,
            'life_parts': life_parts,
            'life_after': life - life_loss,
            'lethal': life_loss > 0 and life - life_loss <= 0,
            'effects': effects,
            'mana_used': costing.final_text,
            'exhaustive': solution.exhaustive,
        }

    def life_short(solution, lookup):
        """O plano pede PAGAR mais vida do que o jogador tem? (dano nao entra: dano pode matar)

        As habilidades de mana vem antes de pagar o custo da magica: o dano delas ja saiu da vida
        quando chega a hora de pagar a mana phyrexiana.
        """
        paid = damage = 0
        for sid, choice in solution.taps:
            source, allowed = lookup[sid]
            option = allowed[source.choices.index(choice)][1]
            paid += option.life
            damage += option.damage
        if paid > life:
            return True
        return bool(costing.phyrexian_life) and paid + damage + costing.phyrexian_life > life

    solution, lookup = best_solution(chosen_ids, request['prefer'], forced)
    if not forced and request['prefer'] == 'few' and solution.payable and life_short(solution, lookup):
        # menos permanentes custava vida que nao ha: vale o plano que perde menos vida
        solution, lookup = best_solution(chosen_ids, 'safe', False)
    out['plan'] = plan_of(solution, lookup)
    out['mode'] = 'custom' if forced else request['prefer']

    if not forced:
        # Outra combinacao com consequencias diferentes: o jogador escolhe
        other = 'few' if request['prefer'] == 'safe' else 'safe'
        alt_solution, alt_lookup = best_solution(chosen_ids, other, False)
        main = out['plan']
        if alt_solution.payable and solution.payable:
            alt = plan_of(alt_solution, alt_lookup)
            if alt['payable'] and main['payable'] and (len(alt['taps']), alt['life_loss']) != (len(main['taps']), main['life_loss']):
                label = 'Virar menos permanentes' if other == 'few' else 'Perder menos vida'
                out['alternatives'].append({'prefer': other, 'label': label, 'plan': alt})
        if cost.x_count:
            out['cost']['x_max'] = _x_max(cost, costing, request, pool, [s for s, _ in solver_sources(chosen_ids)], node_limit)
    out['sig'] = _signature(out)
    return out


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
        'taps': [(tap['id'], tap['option']) for tap in plan.get('taps', [])],
        'pool_used': plan.get('pool_used'), 'pool_after': plan.get('pool_after'),
        'life': plan.get('life_loss'), 'payable': plan.get('payable'),
    }
    return hashlib.sha1(json.dumps(core, sort_keys=True).encode('utf-8')).hexdigest()[:16]
