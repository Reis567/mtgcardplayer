"""AUTOPAY: busca da melhor combinacao de pagamento.

Entrada: as "vagas" do custo (cada uma aceita certos tipos de mana), a reserva do jogador e
as fontes desviradas (cada uma com as suas opcoes). Saida: quais fontes virar, com qual
opcao, e o que sobra.

Como decide, nesta ordem (modo 'safe', o padrao):
    1. paga tudo (o que faltar aparece em `missing`)
    2. perde o minimo de vida
    3. evita outras consequencias (fonte que nao desvira no proximo turno)
    4. vira o minimo de permanentes
    5. gera o minimo de mana (usa a reserva antes e deixa em pe a fonte que gera mais)
    6. guarda as fontes mais versateis (gasta Mountain antes de Command Tower)
No modo 'few' o item 4 vem antes do 2 (menos permanentes, mesmo custando vida).
A reserva e sempre usada antes de virar qualquer coisa.

A busca e exaustiva nas vagas com cor (com poda) e exata por programacao dinamica no
generico. Fontes iguais sao agrupadas, e um teto de nos (`node_limit`) garante que a busca
termina rapido mesmo com dezenas de fontes; se o teto for atingido, vale o melhor plano
encontrado e `exhaustive` vem falso. O resultado e deterministico.
"""
from dataclasses import dataclass, field

from .costs import TYPES

ANY = frozenset(TYPES)
_ORDER = {mana: index for index, mana in enumerate(TYPES)}
_UNPAID = 10 ** 9   # "posicao" de uma vaga deixada sem pagar: as vagas iguais seguintes tambem ficam
# Na hora de gastar mana solta no generico: primeiro a incolor, depois as cores
_SPEND_FIRST = ('C', 'W', 'U', 'B', 'R', 'G')


@dataclass(frozen=True)
class Choice:
    """Uma opcao de uma fonte, como o resolvedor enxerga."""
    mana: tuple
    life: int = 0          # vida perdida (dano + vida paga)
    penalty: int = 0       # outras consequencias
    restricted: bool = False   # a sobra desta mana nao pode ir para a reserva


@dataclass
class Source:
    id: str
    choices: tuple
    flex: int = 0


@dataclass
class Solution:
    taps: list = field(default_factory=list)        # [(id da fonte, indice da opcao)]
    missing: list = field(default_factory=list)     # vagas que ficaram sem pagar (frozenset de tipos)
    pool_used: dict = field(default_factory=dict)   # {tipo: quantidade} tirada da reserva
    leftover: dict = field(default_factory=dict)    # mana gerada que sobrou (vai para a reserva)
    wasted: dict = field(default_factory=dict)      # sobra de mana com restricao (se perde)
    life: int = 0
    penalty: int = 0
    surplus: int = 0
    generated: int = 0     # mana que as fontes viradas geram, somada
    flex: int = 0
    nodes: int = 0
    exhaustive: bool = True

    @property
    def payable(self):
        return not self.missing


def _counts(items):
    out = {}
    for item in items:
        out[item] = out.get(item, 0) + 1
    return out


class _Search:
    def __init__(self, slots, pool, sources, forced, prefer, node_limit):
        self.forced = forced
        self.prefer = prefer
        self.node_limit = node_limit
        self.leaf_limit = max(40, node_limit // 8)
        self.nodes = 0
        self.stopped = False
        slots = [frozenset(slot) if slot is not None else ANY for slot in slots]
        self.total_slots = len(slots)
        colored = [slot for slot in slots if slot != ANY]
        self.generic = sum(1 for slot in slots if slot == ANY)
        self.pool = {mana: max(0, int(pool.get(mana, 0))) for mana in TYPES}
        self.pool_start = dict(self.pool)
        self.extra = {mana: 0 for mana in TYPES}      # gerada e ainda nao gasta
        self.extra_r = {mana: 0 for mana in TYPES}    # idem, com restricao de uso
        # Fontes iguais viram um grupo so
        groups = {}
        for source in sources:
            if not source.choices:
                continue
            key = (source.choices, source.flex)
            groups.setdefault(key, []).append(source.id)
        self.types = []
        for (choices, flex), ids in groups.items():
            self.types.append({'choices': choices, 'flex': flex, 'ids': ids,
                               'amount': max(len(choice.mana) for choice in choices)})
        self.types.sort(key=lambda t: (min((c.life, c.penalty) for c in t['choices']), t['flex'],
                                       -max(len(c.mana) for c in t['choices']), t['ids'][0]))
        self.left = [len(t['ids']) for t in self.types]
        # Vagas com cor: primeiro a mais apertada (menos folga entre as fontes que a pagam e as vagas
        # iguais a ela). Com a cor escassa resolvida antes, a busca nao gasta nos caminhos em que as
        # fontes dela ja foram para outra cor (AUTOPAY-22). Vagas iguais continuam vizinhas.
        demand = {}
        for slot in colored:
            demand[slot] = demand.get(slot, 0) + 1

        def slack(slot):
            supply = sum(self.pool[mana] for mana in slot)
            for info in self.types:
                if any(mana in slot for choice in info['choices'] for mana in choice.mana):
                    supply += len(info['ids'])
            return supply - demand[slot]
        self.colored = sorted(colored, key=lambda slot: (slack(slot), len(slot), sorted(_ORDER[m] for m in slot)))
        # Para o generico: fontes de 1 mana (pela opcao mais barata) e fontes de mais de 1
        self.single_cost = {}
        self.multi_picks = {}
        for type_index, info in enumerate(self.types):
            if info['amount'] <= 1:
                life, penalty, choice_index = min((c.life, c.penalty, i) for i, c in enumerate(info['choices']))
                self.single_cost[type_index] = (life, penalty, choice_index)
                continue
            by_amount = {}
            for choice_index, choice in enumerate(info['choices']):
                rank = (choice.life, choice.penalty, choice_index)
                if len(choice.mana) not in by_amount or rank < by_amount[len(choice.mana)]:
                    by_amount[len(choice.mana)] = rank
            self.multi_picks[type_index] = [(amount, rank[0], rank[1], info['flex'], type_index, rank[2])
                                            for amount, rank in sorted(by_amount.items())]
        self.single_order = sorted(self.single_cost, key=lambda t: (self.single_cost[t][:2], self.types[t]['flex'], t))
        self.multi_types = sorted(self.multi_picks)
        self.leaves = 0
        self.max_choices = max((len(t['choices']) for t in self.types), default=1)
        self.taps = []          # [(indice do grupo, indice da opcao)]
        self.jokers = []        # vagas com cor que ficaram sem pagar
        self.life = self.penalty = self.flex = self.made = 0
        self.best = None
        self.best_key = None
        self.memo = {}

    # ---- ordem de preferencia
    def key(self, jokers, life, penalty, taps, generated, flex):
        if self.prefer == 'few':
            return (jokers, taps, life, penalty, generated, flex)
        return (jokers, life, penalty, taps, generated, flex)

    def lower_bound(self, index):
        """A melhor chave que ainda da para alcancar a partir daqui: serve para podar.

        Faltam (vagas com cor ainda nao vistas + generico - mana solta) pontos de mana; cada
        fonte gera no maximo `amount`, entao pelo menos ceil(falta / amount) fontes ainda viram,
        cada uma valendo pelo menos a menor versatilidade das que restam.
        """
        need = (len(self.colored) - index) + self.generic - sum(self.floating(mana) for mana in TYPES)
        more_taps = more_flex = 0
        if need > 0:
            amount, flex = 0, None
            for type_index, count in enumerate(self.left):
                if count > 0:
                    info = self.types[type_index]
                    amount = max(amount, info['amount'])
                    flex = info['flex'] if flex is None else min(flex, info['flex'])
            if amount:
                more_taps = -(-need // amount)
                more_flex = more_taps * flex
        return self.key(len(self.jokers), self.life, self.penalty, len(self.taps) + more_taps,
                        self.made + max(0, need), self.flex + more_flex)

    # ---- mana solta (reserva primeiro, depois a com restricao, depois a comum)
    def take(self, mana):
        for box, name in ((self.pool, 'pool'), (self.extra_r, 'extra_r'), (self.extra, 'extra')):
            if box[mana] > 0:
                box[mana] -= 1
                return name
        return None

    def give_back(self, mana, name):
        getattr(self, name)[mana] += 1

    def floating(self, mana):
        return self.pool[mana] + self.extra_r[mana] + self.extra[mana]

    def tap(self, type_index, choice_index):
        info = self.types[type_index]
        choice = info['choices'][choice_index]
        self.left[type_index] -= 1
        box = self.extra_r if choice.restricted else self.extra
        for mana in choice.mana:
            box[mana] += 1
        self.taps.append((type_index, choice_index))
        self.life += choice.life
        self.penalty += choice.penalty
        self.flex += info['flex']
        self.made += len(choice.mana)

    def untap(self, type_index, choice_index):
        info = self.types[type_index]
        choice = info['choices'][choice_index]
        self.left[type_index] += 1
        box = self.extra_r if choice.restricted else self.extra
        for mana in choice.mana:
            box[mana] -= 1
        self.taps.pop()
        self.life -= choice.life
        self.penalty -= choice.penalty
        self.flex -= info['flex']
        self.made -= len(choice.mana)

    # ---- vagas com cor
    def search(self, index, min_rank):
        self.nodes += 1
        if self.nodes > self.node_limit:
            self.stopped = True
            return
        if self.best_key is not None and self.lower_bound(index) >= self.best_key:
            return
        if index == len(self.colored):
            self.finish()
            return
        slot = self.colored[index]
        same_next = index + 1 < len(self.colored) and self.colored[index + 1] == slot

        def go(rank):
            self.search(index + 1, rank if same_next else 0)

        accepted = sorted(slot, key=_ORDER.get)
        if len(accepted) == 1 and self.floating(accepted[0]) > 0:
            name = self.take(accepted[0])
            go(0)
            self.give_back(accepted[0], name)
            return
        # 1) mana que ja esta solta. A ordem entre vagas iguais (min_rank) vale so para as fontes
        #    viradas: a mana solta pode ter acabado de sair da fonte virada para a vaga gemea
        #    (terreno de duas manas pagando dois hibridos iguais), e ai nao existia "antes".
        #    Depois de uma vaga deixada sem pagar, as gemeas tambem ficam (_UNPAID).
        if min_rank < _UNPAID:
            for mana in accepted:
                if self.floating(mana) <= 0:
                    continue
                name = self.take(mana)
                go(min_rank)
                self.give_back(mana, name)
                if self.stopped:
                    return
        # 2) virar uma fonte que gere um tipo aceito
        for type_index, info in enumerate(self.types):
            if self.left[type_index] <= 0:
                continue
            for choice_index, choice in enumerate(info['choices']):
                for mana in accepted:
                    if mana not in choice.mana:
                        continue
                    rank = 6 + (type_index * self.max_choices + choice_index) * 6 + _ORDER[mana]
                    if rank < min_rank:
                        continue
                    self.tap(type_index, choice_index)
                    box = self.extra_r if choice.restricted else self.extra
                    box[mana] -= 1
                    go(rank)
                    box[mana] += 1
                    self.untap(type_index, choice_index)
                    if self.stopped:
                        return
        # 3) nao pagar esta vaga (so vale se nao houver plano que pague tudo)
        self.jokers.append(slot)
        go(_UNPAID)
        self.jokers.pop()

    # ---- generico: o que estiver solto e, se faltar, programacao dinamica nas fontes que restam
    def generic_plan(self, need):
        """Melhor jeito de gerar `need` de mana com as fontes que restam.

        Fontes que so geram 1 entram na ordem do que custa menos (vida, consequencia,
        versatilidade): para elas isso ja e o otimo. As que geram mais de 1 (Sol Ring, Ancient
        Tomb...) sao poucas e passam por programacao dinamica, que decide quantas valem a pena.

        Devolve (jokers, vida, penalidade, viradas, produzido, flex, [(grupo, opcao)]).
        """
        memo_key = (tuple(self.left), need)
        if memo_key in self.memo:
            return self.memo[memo_key]
        few = self.prefer == 'few'
        # ---- fontes de 1 mana, das mais baratas para as mais caras
        singles = []          # [(grupo, opcao)] na ordem em que seriam viradas
        cum = [(0, 0, 0)]     # somas de (vida, penalidade, flex) para as k primeiras
        want = None if self.forced else need
        for type_index in self.single_order:
            count = self.left[type_index]
            if count <= 0:
                continue
            life, penalty, choice_index = self.single_cost[type_index]
            flex = self.types[type_index]['flex']
            if want is not None:
                count = min(count, want - len(singles))
            for _ in range(count):
                last = cum[-1]
                cum.append((last[0] + life, last[1] + penalty, last[2] + flex))
                singles.append((type_index, choice_index))
            if want is not None and len(singles) >= want:
                break
        # ---- fontes de mais de 1 mana: soma gerada -> (valor, caminho)
        instances = []
        for type_index in self.multi_types:
            count = self.left[type_index]
            if count > 0:
                instances.extend([self.multi_picks[type_index]] * (count if self.forced else min(count, need)))
        cap = need + max((pick[0] for picks in instances for pick in picks), default=1) - 1
        states = {0: ((0, 0, 0, 0), None)}
        for picks in instances:
            new_states = {} if self.forced else dict(states)
            for total, (value, path) in states.items():
                for amount, life, penalty, flex, type_index, choice_index in picks:
                    reached = total + amount
                    if not self.forced and reached > cap:
                        continue
                    if few:
                        candidate = (value[0] + 1, value[1] + life, value[2] + penalty, value[3] + flex)
                    else:
                        candidate = (value[0] + life, value[1] + penalty, value[2] + 1, value[3] + flex)
                    current = new_states.get(reached)
                    if current is None or candidate < current[0]:
                        new_states[reached] = (candidate, (path, type_index, choice_index))
            states = new_states
        best = None
        for total, (value, path) in states.items():
            if few:
                taps, life, penalty, flex = value
            else:
                life, penalty, taps, flex = value
            used = len(singles) if self.forced else min(len(singles), max(0, need - total))
            produced = total + used
            extra = cum[used]
            rank = self.key(max(0, need - produced), life + extra[0], penalty + extra[1], taps + used,
                            max(0, produced - need), flex + extra[2])
            if best is None or rank < best[0]:
                best = (rank, max(0, need - produced), life + extra[0], penalty + extra[1], taps + used,
                        produced, flex + extra[2], path, used)
        _, jokers, life, penalty, taps, produced, flex, path, used = best
        chosen = []
        while path is not None:
            path, type_index, choice_index = path
            chosen.append((type_index, choice_index))
        chosen.reverse()
        chosen.extend(singles[:used])
        result = (jokers, life, penalty, taps, produced, flex, chosen)
        self.memo[memo_key] = result
        return result

    def finish(self):
        self.leaves += 1
        if self.leaves > self.leaf_limit:
            self.stopped = True
            return
        floating = sum(self.floating(mana) for mana in TYPES)
        from_floating = min(self.generic, floating)
        need = self.generic - from_floating
        if need > 0 or (self.forced and any(self.left)):
            jokers, life, penalty, taps, produced, flex, chosen = self.generic_plan(need)
        else:
            jokers, life, penalty, taps, produced, flex, chosen = 0, 0, 0, 0, 0, 0, []
        total_jokers = len(self.jokers) + jokers
        total_life = self.life + life
        total_penalty = self.penalty + penalty
        total_taps = len(self.taps) + taps
        # sobra = mana gerada por fontes que nao pagou nada
        generated_floating = sum(self.extra[m] + self.extra_r[m] for m in TYPES)
        pool_floating = sum(self.pool.values())
        pool_for_generic = min(self.generic, pool_floating)
        generated_for_generic = from_floating - pool_for_generic
        surplus = (generated_floating - generated_for_generic) + max(0, produced - need)
        # Empate em vida e em viradas: ganha o plano que GERA menos mana. E o que usa a reserva
        # antes (ela se perde na virada do turno) e deixa em pe a fonte que gera mais.
        generated = self.made + produced
        rank = self.key(total_jokers, total_life, total_penalty, total_taps, generated, self.flex + flex)
        if self.best_key is not None and rank >= self.best_key:
            return
        self.best_key = rank
        self.best = self.snapshot(chosen, jokers, need, surplus, total_life, total_penalty, self.flex + flex)
        self.best['generated'] = generated

    def rescue(self):
        """A busca foi cortada pelo teto de nos sem achar plano que pague tudo (AUTOPAY-22).

        Fecha as vagas com cor por emparelhamento (cada vaga com uma fonte ou com uma mana da
        reserva): se existe pagamento com uma vaga por fonte, o emparelhamento acha. O generico
        segue pelo caminho de sempre. O plano que sai daqui e valido, mas pode nao ser o mais
        barato; `exhaustive` continua falso e a tela avisa.
        """
        givers = [('pool', mana) for mana in TYPES for _ in range(self.pool[mana])]
        givers += [('source', type_index) for type_index, info in enumerate(self.types) for _ in info['ids']]

        def pays(giver, slot):
            kind, value = giver
            if kind == 'pool':
                return value in slot
            return any(mana in slot for choice in self.types[value]['choices'] for mana in choice.mana)

        owner = {}   # indice em givers -> indice da vaga

        def place(slot_index, seen):
            slot = self.colored[slot_index]
            for giver_index, giver in enumerate(givers):
                if giver_index in seen or not pays(giver, slot):
                    continue
                seen.add(giver_index)
                if giver_index not in owner or place(owner[giver_index], seen):
                    owner[giver_index] = slot_index
                    return True
            return False

        if not all(place(slot_index, set()) for slot_index in range(len(self.colored))):
            return
        undo = []
        for giver_index, slot_index in sorted(owner.items()):
            kind, value = givers[giver_index]
            slot = self.colored[slot_index]
            if kind == 'pool':
                undo.append(('pool', value, self.take(value)))
                continue
            choices = self.types[value]['choices']
            choice_index = min((index for index, choice in enumerate(choices) if any(m in slot for m in choice.mana)),
                               key=lambda index: (choices[index].life, choices[index].penalty, index))
            mana = min((m for m in choices[choice_index].mana if m in slot), key=_ORDER.get)
            self.tap(value, choice_index)
            box = self.extra_r if choices[choice_index].restricted else self.extra
            box[mana] -= 1
            undo.append(('source', value, choice_index, box, mana))
        self.leaves = 0
        self.finish()
        for step in reversed(undo):
            if step[0] == 'pool':
                self.give_back(step[1], step[2])
            else:
                step[3][step[4]] += 1
                self.untap(step[1], step[2])

    def snapshot(self, chosen, generic_jokers, need, surplus, life, penalty, flex):
        """Fotografia do plano atual, ja com o generico resolvido."""
        pool = dict(self.pool)
        extra_r = dict(self.extra_r)
        extra = dict(self.extra)
        taps = list(self.taps) + list(chosen)
        for type_index, choice_index in chosen:
            choice = self.types[type_index]['choices'][choice_index]
            box = extra_r if choice.restricted else extra
            for mana in choice.mana:
                box[mana] += 1
        to_pay = self.generic - generic_jokers
        for box in (pool, extra_r, extra):
            for mana in _SPEND_FIRST:
                while to_pay > 0 and box[mana] > 0:
                    box[mana] -= 1
                    to_pay -= 1
        # ids: dentro de cada grupo, as fontes saem na ordem em que vieram
        used = {}
        tapped = []
        for type_index, choice_index in taps:
            ids = self.types[type_index]['ids']
            position = used.get(type_index, 0)
            used[type_index] = position + 1
            tapped.append((ids[position], self.types[type_index]['choices'][choice_index]))
        return {
            'taps': tapped,
            'missing': list(self.jokers) + [ANY] * generic_jokers,
            'pool_used': {m: self.pool_start[m] - pool[m] for m in TYPES if self.pool_start[m] - pool[m] > 0},
            'leftover': {m: extra[m] for m in TYPES if extra[m] > 0},
            'wasted': {m: extra_r[m] for m in TYPES if extra_r[m] > 0},
            'life': life, 'penalty': penalty, 'surplus': surplus, 'flex': flex,
        }


def solve(slots, pool, sources, forced=False, prefer='safe', node_limit=4000):
    """Melhor pagamento para `slots`.

    slots    lista de conjuntos de tipos aceitos (None = generico, aceita qualquer mana)
    pool     {tipo: quantidade} ja disponivel na reserva
    sources  lista de Source (so as desviradas e permitidas)
    forced   True: TODAS as fontes dadas sao viradas (o jogador escolheu a dedo)
    prefer   'safe' (menos vida primeiro) ou 'few' (menos permanentes primeiro)

    Devolve Solution; `taps` traz (id, Choice) na ordem em que as fontes foram escolhidas.
    """
    search = _Search(slots, pool or {}, sources, forced, prefer, node_limit)
    search.search(0, 0)
    if search.stopped and (search.best is None or search.best['missing']):
        search.rescue()
    found = search.best
    if found is None:
        # so acontece se o teto de nos for minusculo: plano vazio, tudo faltando
        found = {'taps': [], 'missing': [frozenset(s) if s is not None else ANY for s in slots],
                 'pool_used': {}, 'leftover': {}, 'wasted': {}, 'life': 0, 'penalty': 0, 'surplus': 0, 'flex': 0,
                 'generated': 0}
    return Solution(nodes=search.nodes, exhaustive=not search.stopped, **found)
