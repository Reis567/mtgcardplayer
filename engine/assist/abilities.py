"""ASSISTENTES: habilidades ativadas lidas do texto Oracle ("custo: efeito").

O que este arquivo faz:
    read_abilities   texto de uma face -> lista de Ability (custo em partes, efeito, avisos)
    build_preview    uma Ability + o estado da permanente + as fontes do Auto-Pay -> a previa que
                     a tela mostra e que o servidor confere de novo na confirmacao

Cada parte do custo e de um tipo. As que a mesa sabe pagar sozinha, sem ambiguidade: mana (pelo
mesmo motor do Auto-Pay), virar ou desvirar a propria permanente, pagar vida, sacrificar ou
exilar a PROPRIA permanente, tirar marcadores dela e a lealdade de planeswalker. Qualquer outra
("Sacrifice a creature", "Discard a card", "Exile two cards from your graveyard") fica descrita
como custo manual: o jogador paga a mao e marca que pagou.

Fica de fora, de proposito: habilidade de mana simples ({T}: Add ...), que continua sendo o
clique de virar e o Auto-Pay; habilidade que so vale fora do campo (reciclar, desenterrar,
ninjutsu...); habilidade entre aspas, que a carta da a OUTRA permanente.

Sem Django: tudo aqui recebe os dados ja lidos.
"""
import hashlib
import json
import re
from dataclasses import dataclass, replace
from functools import lru_cache

from . import costs as C
from . import effects as E
from .plan import X_MAX, build_preview as mana_preview, clean_request
from .reader import NUMBER, front_types, lines, number
from .sources import read_ability as read_mana_ability

MANA = 'mana'
TAP = 'tap'
UNTAP = 'untap'
LIFE = 'life'
SAC_SELF = 'sac_self'
EXILE_SELF = 'exile_self'
REMOVE_COUNTER = 'remove_counter'
LOYALTY = 'loyalty'
MANUAL = 'manual'

ACTIVATED = 'activated'
LOYALTY_ABILITY = 'loyalty'
KEYWORD = 'keyword'
MODE_STEP = 100

_CARD_ID = re.compile(r'[0-9a-f-]{36}')
_SYMBOLS = re.compile(r'(?:\{[^{}]+\})+')
_PAY_LIFE = re.compile(r'Pay (\d+) life')
_REMOVE = re.compile(r'Remove (%s|X) %s counters? from ~' % (NUMBER, E.COUNTER_KIND))
# Como comeca cada parte de um custo de verdade. Linha com ":" cujo comeco nao e nada disto nao
# e tratada como habilidade ativada (pode ser texto de escolha, de modo, de nome...).
_COST_START = re.compile(
    r'^(?:\{|Pay |Sacrifice |Discard |Exile |Remove |Tap |Untap |Return |Reveal |Put |Mill |Forage|'
    r'Collect evidence |Behold |Blight |Waterbend |Exert |Turn |Unattach |Craft with |Choose |Earthbend |'
    r'Airbend |Lose |Give |Shuffle |Flip |Roll |Draw |Spend )')
_LOYALTY = re.compile(r'^([+\u2212-]?)(\d+|X): (.+)$')
# "this card" e como o texto fala da carta fora do campo (reciclar, desenterrar, canalizar...)
_ELSEWHERE = re.compile(r'\bthis card\b|~ from (?:your|a) graveyard', re.I)
_EQUIP = re.compile(r'^Equip( [A-Za-z][A-Za-z ,-]*?)?(?: ((?:\{[^{}]+\})+)|\u2014(.+))$')
_KEYWORD_COST = re.compile(r'^(Level up|Outlast|Reconfigure|Fortify) ((?:\{[^{}]+\})+)$')
_CREW = re.compile(r'^(Crew|Saddle) (\d+)$')
_CLASS_LEVEL = re.compile(r'^Level \d+$')

KEYWORD_EFFECTS = {
    'Equip': ('Anexar a uma criatura que você controla. Só no seu turno, como feitiço.', 'attach'),
    'Reconfigure': ('Anexar a uma criatura que você controla, ou soltar. Só como feitiço.', 'attach'),
    'Fortify': ('Anexar a um terreno que você controla. Só como feitiço.', 'attach'),
    'Level up': ('Put a level counter on ~. Activate only as a sorcery.', ''),
    'Outlast': ('Put a +1/+1 counter on ~. Activate only as a sorcery.', ''),
    'Crew': ('Este Veículo vira criatura artefato até o fim do turno.', ''),
    'Saddle': ('Esta Montaria fica selada até o fim do turno. Só como feitiço.', ''),
}


@dataclass(frozen=True)
class CostPart:
    kind: str
    text: str             # como esta na carta
    amount: int = 0       # vida, marcadores, lealdade (com sinal)
    counter: str = ''     # REMOVE_COUNTER: o tipo
    variable: bool = False  # a quantidade e X


@dataclass(frozen=True)
class Ability:
    index: int            # posicao entre as habilidades da face
    line: int             # linha do texto da carta
    kind: str             # ACTIVATED | LOYALTY_ABILITY | KEYWORD
    cost_text: str
    effect_text: str      # com ~ no lugar da propria carta
    parts: tuple
    effects: tuple = ()   # efeitos simples que a mesa sabe aplicar
    notes: tuple = ()     # quando pode ser usada
    conditional: bool = False
    word: str = ''        # palavra de habilidade ou nome da habilidade-chave
    gate: str = ''        # de que nivel depende, quando depende
    after: str = ''       # 'attach': depois de pagar, a tela abre o anexar de sempre
    simple_mana: bool = False   # {T}: Add ... reconhecida pelo Auto-Pay
    modes: tuple = ()     # "Choose one \u2014": ((texto do modo, leitura de effects.read), ...)
    own_cost: bool = False  # o custo fala so da propria permanente: "it" no efeito e ela

    @property
    def mana_cost(self):
        return ''.join(part.text for part in self.parts if part.kind == MANA)

    @property
    def has_x(self):
        return '{X}' in self.mana_cost or any(part.variable for part in self.parts)

    def for_x(self, x):
        """A mesma habilidade com o X pago no texto do efeito ("Create X Treasure tokens" com X = 3)."""
        if not self.has_x or self.effects or x <= 0:
            return self
        text = E.with_x(self.effect_text, x)
        if text is None or text == self.effect_text:
            return self
        read = E.read(text, it_is_self=self.own_cost)
        return replace(self, effects=tuple(read['effects']), notes=tuple(read['notes']), conditional=read['conditional'])

    @property
    def manual(self):
        return tuple(part.text for part in self.parts if part.kind == MANUAL)

    def has(self, kind):
        return any(part.kind == kind for part in self.parts)


def _split_cost(text):
    """Partes do custo, separadas por virgula (virgula dentro de uma parte manual volta a juntar)."""
    return [part.strip() for part in text.split(', ') if part.strip()]


def _part(text):
    if text == '{T}':
        return CostPart(TAP, text)
    if text == '{Q}':
        return CostPart(UNTAP, text)
    if _SYMBOLS.fullmatch(text):
        cost = C.parse_cost(text)
        if cost.unsupported or '{T}' in text or '{Q}' in text or '{E}' in text:
            return CostPart(MANUAL, text)
        return CostPart(MANA, text)
    match = _PAY_LIFE.fullmatch(text)
    if match:
        return CostPart(LIFE, text, amount=int(match.group(1)))
    if text == 'Sacrifice ~':
        return CostPart(SAC_SELF, text)
    if text == 'Exile ~':
        return CostPart(EXILE_SELF, text)
    match = _REMOVE.fullmatch(text)
    if match:
        if match.group(1) == 'X':
            return CostPart(REMOVE_COUNTER, text, counter=match.group(2).lower(), variable=True)
        return CostPart(REMOVE_COUNTER, text, amount=number(match.group(1)), counter=match.group(2).lower())
    return CostPart(MANUAL, text)


def read_cost(text):
    """'{2}, {T}, Sacrifice ~' -> tupla de CostPart; None se nao tiver cara de custo."""
    pieces = _split_cost(text)
    if not pieces or not _COST_START.match(pieces[0]):
        return None
    parts = []
    for piece in pieces:
        part = _part(piece)
        if part.kind == MANUAL and parts and parts[-1].kind == MANUAL and not _COST_START.match(piece):
            # continuacao de uma lista ("Sacrifice an artifact, a creature, and a land")
            parts[-1] = CostPart(MANUAL, parts[-1].text + ', ' + piece)
        else:
            parts.append(part)
    kinds = [part.kind for part in parts]
    for single in (MANA, TAP, UNTAP, LIFE, SAC_SELF, EXILE_SELF, REMOVE_COUNTER):
        if kinds.count(single) > 1:
            return None   # custo estranho (duas partes de mana, dois tipos de marcador): nao adivinhar
    if TAP in kinds and UNTAP in kinds or SAC_SELF in kinds and EXILE_SELF in kinds:
        return None
    return tuple(parts)


def _gate(line):
    if line.level:
        low, high = line.level
        return 'nível %d%s' % (low, '+' if high is None else '-%d' % high)
    if line.gated:
        return 'nível da Classe'
    return ''


@lru_cache(maxsize=4096)
def read_abilities(name, type_line, oracle_text):
    """Habilidades ativadas que a face oferece NO CAMPO. Devolve tupla de Ability."""
    found = []
    walker = 'Planeswalker' in front_types(type_line)

    def modes_of(place, effect_text):
        return E.read_modes(effect_text, [item.text for item in every[place + 1:]])

    def add(line, kind, cost_text, effect_text, parts, word='', after='', simple=False, gate=None, effects=None, modes=()):
        # "Remove a counter from ~: It deals 1 damage...": com o custo falando so da propria carta, "it" e ela
        own_cost = '~' in cost_text and not any(part.kind == MANUAL for part in parts)
        read = E.read(effect_text, it_is_self=own_cost)
        found.append(Ability(
            index=len(found), line=line.index, kind=kind, cost_text=cost_text, effect_text=effect_text,
            parts=tuple(parts), effects=tuple(read['effects']) if effects is None else effects, notes=tuple(read['notes']),
            conditional=read['conditional'], word=word, gate=_gate(line) if gate is None else gate,
            after=after, simple_mana=simple, modes=modes, own_cost=own_cost))

    every = lines(oracle_text, name)
    for place, line in enumerate(every):
        if line.chapters:
            continue   # capitulo de Saga: e gatilho, nao habilidade ativada
        body = line.body
        # ---- lealdade
        match = _LOYALTY.match(line.text)
        if match and (walker or match.group(1)):
            sign, value, effect = match.groups()
            variable = value == 'X'
            amount = 0 if variable else int(value)
            if sign in ('\u2212', '-'):
                amount = -amount
            cost_text = '%s%s' % (sign.replace('-', '\u2212'), value)
            add(line, LOYALTY_ABILITY, cost_text, effect,
                [CostPart(LOYALTY, cost_text, amount=amount, variable=variable)], modes=modes_of(place, effect))
            continue
        # ---- habilidades-chave com custo
        match = _EQUIP.match(line.text)
        if match:
            who, mana, other = match.groups()
            parts = read_cost(mana or other)
            if parts:
                text, after = KEYWORD_EFFECTS['Equip']
                if who:
                    text = 'Anexar a: %s. Só no seu turno, como feitiço.' % who.strip()
                add(line, KEYWORD, mana or other, text, parts, word='Equip', after=after)
            continue
        match = _KEYWORD_COST.match(line.text)
        if match:
            word, mana = match.groups()
            parts = list(read_cost(mana) or ())
            if parts:
                if word == 'Outlast':
                    parts.append(CostPart(TAP, '{T}'))
                text, after = KEYWORD_EFFECTS[word]
                add(line, KEYWORD, mana + (', {T}' if word == 'Outlast' else ''), text, parts, word=word, after=after)
            continue
        match = _CREW.match(line.text)
        if match:
            word, power = match.groups()
            manual = 'Virar criaturas desviradas suas com poder total %s ou mais' % power
            add(line, KEYWORD, '%s %s' % (word, power), KEYWORD_EFFECTS[word][0], [CostPart(MANUAL, manual)], word=word,
                effects=(E.Effect(E.PUMP, 1, word='self', words=('creature' if word == 'Crew' else 'saddled',)),))
            continue
        # ---- custo: efeito
        head, colon, effect = body.partition(': ')
        if not colon or '"' in head or not effect.strip():
            continue
        parts = read_cost(head)
        if parts is None:
            continue
        if _ELSEWHERE.search(head) or _ELSEWHERE.search(effect.split('"')[0]) or line.word == 'Forecast':
            continue   # reciclar, canalizar, desenterrar...: nao e habilidade de permanente no campo
        simple = read_mana_ability(line.text, {})[0] is not None and not line.word
        gate = None
        if _CLASS_LEVEL.match(effect.rstrip('.')):
            gate = ''   # a propria linha de subir de nivel da Classe nao depende de nivel
        add(line, ACTIVATED, head, effect, parts, word=line.word, simple=simple, gate=gate,
            modes=modes_of(place, effect))
    return tuple(found)


def listed(abilities):
    """As que entram no menu da carta: tudo menos a habilidade de mana simples. "Choose one \u2014" vira
    uma linha para cada modo (index = MODE_STEP * modo + index da habilidade)."""
    out = []
    for ability in abilities:
        if ability.simple_mana:
            continue
        if not ability.modes:
            out.append(ability)
        for position, (text, read) in enumerate(ability.modes, 1):
            out.append(replace(ability, index=MODE_STEP * position + ability.index, effect_text=text, effects=tuple(read['effects']),
                               notes=tuple(read['notes']), conditional=read['conditional'], modes=()))
    return out


# ---------------------------------------------------------------- previa
def clean_ability_request(raw):
    """Pedido da tela para uma habilidade, ja sem nada estranho."""
    raw = raw if isinstance(raw, dict) else {}
    request = clean_request(raw)
    request['adjust'] = 0
    request['face'] = 0
    # Sem a lista (primeira previa): vale a sugestao da mesa, que build_preview monta
    apply = None
    if isinstance(raw.get('apply'), list):
        apply = []
        for item in raw['apply'][:8]:
            if isinstance(item, int) and not isinstance(item, bool) and 0 <= item < 8 and item not in apply:
                apply.append(item)
        apply.sort()
    request['apply'] = apply
    picks = {}
    if isinstance(raw.get('mana_pick'), dict):
        for key, value in list(raw['mana_pick'].items())[:8]:
            if isinstance(key, str) and key.isdigit() and isinstance(value, int) and not isinstance(value, bool) and 0 <= value < E.MOST_OPTIONS:
                picks[key] = value
    request['mana_pick'] = picks
    request['mana_by_hand'] = raw.get('mana_by_hand') is True
    # jogador escolhido para cada efeito que pede um ("target opponent loses 2 life"): {posicao: assento}
    targets = {}
    if isinstance(raw.get('targets'), dict):
        for key, value in list(raw['targets'].items())[:8]:
            if not (isinstance(key, str) and key.isdigit()) or isinstance(value, bool):
                continue
            # assento (jogador) ou id de carta
            if isinstance(value, int) and 0 <= value < 20 or isinstance(value, str) and _CARD_ID.fullmatch(value):
                targets[key] = value
    request['targets'] = targets
    return request


def _loyalty_now(perm):
    """(lealdade agora, de onde veio) ou (None, motivo) se a mesa nao sabe."""
    counters = perm.get('counters') or {}
    if 'loyalty' in counters:
        return int(counters.get('loyalty') or 0), 'marcadores'
    others = [kind for kind, amount in counters.items() if amount and not str(kind).startswith('marker-')]
    if others:
        return None, 'a carta tem outros marcadores e nenhum de lealdade'
    printed = str(perm.get('loyalty') or '')
    if printed.isdigit():
        return int(printed), 'impressa'
    return None, 'a lealdade inicial desta carta não é um número fixo'


def build_preview(ability, perm, raw_request, pool, sources, life=40, identity=None, blockers=(), no_life='',
                  blocked='', players=(), seat=None, aims=None):
    """Previa de uma ativacao.

    perm     {'id', 'name', 'image', 'tapped', 'counters', 'loyalty' (impressa), 'warn' (enjoo...)}
    sources  fontes de mana do jogador (TableSource), como no Auto-Pay
    blocked  motivo pelo qual nada desta permanente pode ser ativado agora (Null Rod...)
    players  [(assento, vivo)] e seat (quem ativa): para o efeito que pede um jogador
    aims     {posicao do efeito: [{'id', 'name', ...}]}: cartas que podem ser o alvo (board.aim_lists)

    Devolve um dicionario pronto para a tela. `sig` resume o que foi mostrado: a confirmacao so
    vale para a mesma previa.
    """
    request = clean_ability_request(raw_request)
    x = request['x'] if ability.has_x else 0
    ability = ability.for_x(x)
    counters = perm.get('counters') or {}
    steps = []          # o que a mesa faz sozinha ao confirmar
    manual = list(ability.manual)
    problems = [blocked] if blocked else []
    warnings = []
    life_paid = 0
    for part in ability.parts:
        if part.kind == TAP:
            steps.append({'kind': TAP, 'text': 'virar esta permanente'})
            if perm.get('tapped'):
                problems.append('Esta permanente já está virada.')
            if perm.get('warn'):
                warnings.append(perm['warn'])
        elif part.kind == UNTAP:
            steps.append({'kind': UNTAP, 'text': 'desvirar esta permanente'})
            if not perm.get('tapped'):
                problems.append('Esta permanente não está virada.')
        elif part.kind == LIFE:
            life_paid += part.amount
            steps.append({'kind': LIFE, 'amount': part.amount, 'text': 'pagar %d de vida' % part.amount})
        elif part.kind == SAC_SELF:
            steps.append({'kind': SAC_SELF, 'text': 'sacrificar esta permanente (vai para o cemitério)'})
        elif part.kind == EXILE_SELF:
            steps.append({'kind': EXILE_SELF, 'text': 'exilar esta permanente'})
        elif part.kind == REMOVE_COUNTER:
            amount = x if part.variable else part.amount
            have = int(counters.get(part.counter) or 0)
            name = E.counter_name(part.counter)
            steps.append({'kind': REMOVE_COUNTER, 'counter': part.counter, 'amount': amount, 'have': have,
                          'text': 'tirar %d marcador%s %s (tem %d)' % (amount, '' if amount == 1 else 'es', name, have)})
            if amount > have:
                problems.append('Faltam marcadores %s nesta permanente: tem %d.' % (name, have))
        elif part.kind == LOYALTY:
            now, origin = _loyalty_now(perm)
            delta = -x if part.variable else part.amount
            if now is None:
                manual.append('Ajustar a lealdade em %s (%s)' % (part.text, origin))
            else:
                steps.append({'kind': LOYALTY, 'delta': delta, 'from': now, 'to': now + delta, 'origin': origin,
                              'text': 'lealdade %d \u2192 %d' % (now, now + delta)})
                if now + delta < 0:
                    problems.append('Lealdade insuficiente: tem %d.' % now)
    if no_life and life_paid:
        problems.append('%s no campo: ninguém pode pagar vida.' % no_life)

    # ---- mana: o mesmo motor do Auto-Pay, sem as regras de custo de magicas
    mana = None
    mana_cost = ability.mana_cost
    mana_life = 0
    if mana_cost and request['mana_by_hand']:
        manual.insert(0, 'Pagar %s' % mana_cost)
    elif mana_cost:
        usable = [source for source in sources if not (ability.has(TAP) and source.id == str(perm['id']))]
        spell = {
            'object_id': str(perm['id']), 'name': perm.get('name', ''), 'image': perm.get('image', ''),
            'faces': [C.Face(0, perm.get('name', ''), mana_cost, 'Ability')], 'colors': [()], 'notes': [[]], 'tax': 0,
        }
        mana = mana_preview(spell, request, pool, usable, rules=(), life=max(0, life - life_paid), identity=identity,
                            blockers=blockers, no_life=no_life)
        plan = mana.get('plan')
        if plan:
            mana_life = plan['life_loss']
    request['x'] = x

    life_loss = life_paid + mana_life
    if life_paid > life:
        problems.append('Você não tem %d de vida para pagar.' % life_paid)
    payable = not problems
    if mana is not None:
        payable = payable and not mana.get('manual') and bool(mana.get('plan')) and mana['plan']['payable'] \
            and not mana.get('invalid_sources')

    effects = []
    for position, effect in enumerate(ability.effects):
        entry = effect.as_dict()
        entry.update(i=position, text=E.describe(effect))
        if effect.kind == E.COUNTER and effect.amount < 0:
            have = int(counters.get(effect.counter) or 0)
            entry['have'] = have
        if effect.kind == E.MANA and len(effect.options) > 1:
            # word='pick' ("da cor escolhida"): a mesa nao sabe qual e, o jogador sempre aponta
            asked = request['mana_pick'].get(str(position), None if effect.word == 'pick' else 0)
            entry['pick'] = asked if asked is None else min(asked, len(effect.options) - 1)
        if effect.who or effect.picks:
            # efeito em um jogador ou em uma carta: quem pode ser, e quem foi escolhido. Um jogador so
            # possivel ja vem escolhido; carta nunca (o jogador sempre aponta o alvo)
            choices = E.player_choices(effect.who, seat, players) if effect.who else []
            cards = list((aims or {}).get(position) or ())
            chosen = request['targets'].get(str(position))
            if chosen not in choices and chosen not in [card['id'] for card in cards]:
                chosen = choices[0] if len(choices) == 1 and not effect.picks else None
            entry.update(choices=choices, target=chosen)
            if effect.picks:
                entry['cards'] = cards
                named = next((card['name'] for card in cards if card['id'] == chosen), None)
                if named:
                    entry['text'] = E.describe_on(effect, named)
        if effect.kind in E.CLIENT_KINDS:
            entry['client'] = True     # a tela abre a janela de sempre (vidência, proliferar)
        if effect.kind in E.HAND_KINDS:
            entry['hand'] = True       # quem faz e o jogador; a mesa so lembra
        if effect.kind == E.LEVEL:
            have = int(counters.get('level') or 1)
            entry['have'] = have
            if effect.amount != have + 1:
                warnings.append('esta Classe está no nível %d: o nível %d vem depois do %d'
                                % (have, effect.amount, effect.amount - 1))
        effects.append(entry)
    if blockers and any(effect.kind == E.MANA for effect in ability.effects):
        warnings.append('na mesa há efeito que muda a mana gerada: confira a reserva depois')
    if request['apply'] is None:
        # Sugestao: o que o texto manda fazer sem "you may" e sem condicao. O jogador desmarca o que nao quiser.
        request['apply'] = [entry['i'] for entry in effects if not entry.get('optional') and not ability.conditional
                            and not ability.effects[entry['i']].aim.startswith('up to')]
    # o que nao existe nao e pedido; o que e feito na tela (vidência, proliferar) ou a mao nao e do servidor
    request['apply'] = [item for item in request['apply'] if item < len(effects)
                        and effects[item]['kind'] not in E.CLIENT_KINDS + E.HAND_KINDS
                        # sem nenhum alvo possivel agora, o efeito nao tem o que fazer
                        and not (ability.effects[item].picks and not effects[item]['cards'] and not effects[item]['choices'])]
    # "If you do": acompanha o efeito de antes, sem ele nao acontece
    for position, effect in enumerate(ability.effects):
        if effect.linked and position and effects[position]['kind'] not in E.CLIENT_KINDS + E.HAND_KINDS:
            if position - 1 not in request['apply']:
                request['apply'] = [item for item in request['apply'] if item != position]
            elif not effect.optional and position not in request['apply'] and (
                    not effect.picks or effects[position]['cards'] or effects[position]['choices']):
                request['apply'] = sorted(request['apply'] + [position])
    request['targets'] = {str(entry['i']): entry['target'] for entry in effects if entry.get('target') is not None}
    out = {
        'object_id': str(perm['id']), 'index': ability.index, 'name': perm.get('name', ''), 'image': perm.get('image', ''),
        'kind': ability.kind, 'word': ability.word, 'gate': ability.gate, 'after': ability.after,
        'cost_text': ability.cost_text, 'effect_text': ability.effect_text,
        'steps': steps, 'manual': manual, 'mana': mana, 'mana_cost': mana_cost,
        'x_needed': ability.has_x, 'x': x, 'x_max': X_MAX,
        'effects': effects, 'conditional': ability.conditional,
        'notes': list(ability.notes) + (['uma habilidade de lealdade por turno, no seu turno, como feitiço']
                                        if ability.kind == LOYALTY_ABILITY else []),
        'warnings': warnings, 'problems': problems,
        'life': life, 'life_loss': life_loss, 'life_after': life - life_loss,
        'lethal': life_loss > 0 and life - life_loss <= 0,
        'payable': payable, 'request': request,
    }
    out['sig'] = _signature(out)
    return out


def _signature(preview):
    mana = preview.get('mana') or {}
    core = {
        'object': preview['object_id'], 'index': preview['index'], 'x': preview['x'],
        'cost': preview['cost_text'], 'effect': preview['effect_text'],
        'steps': [(step['kind'], step.get('amount'), step.get('delta'), step.get('counter')) for step in preview['steps']],
        'manual': preview['manual'], 'mana': mana.get('sig'), 'life': preview['life_loss'],
        'payable': preview['payable'], 'apply': preview['request']['apply'],
        'pick': sorted(preview['request']['mana_pick'].items()),
    }
    if preview['request'].get('targets'):
        core['targets'] = sorted(preview['request']['targets'].items())
    return hashlib.sha1(json.dumps(core, sort_keys=True).encode('utf-8')).hexdigest()[:16]


__all__ = ['Ability', 'CostPart', 'read_abilities', 'read_cost', 'listed', 'build_preview', 'clean_ability_request',
           'MANA', 'TAP', 'UNTAP', 'LIFE', 'SAC_SELF', 'EXILE_SELF', 'REMOVE_COUNTER', 'LOYALTY', 'MANUAL',
           'ACTIVATED', 'LOYALTY_ABILITY', 'KEYWORD']
