"""LABORATORIO: os tipos de teste. O que jogar em seguida, e com que cartas, em que ordem.

Um teste e uma lista de jogos (arm, block):
    arm     qual das listas joga (0 = a de agora)
    block   a semente: mao, oponentes, assento e sorteios. As listas comparadas jogam o MESMO bloco

    match    Confronto: o deck contra outros
    matrix   Todos contra todos: arm = qual dupla de decks
    swap     Troca: ate 4 opcoes no lugar das mesmas cartas (inclui "sem a carta" e versao antiga contra nova)
    pair     Dupla: nenhuma das duas, so uma, so a outra, as duas juntas
    amount   Quantidade: menos e mais terrenos, rampa, compra...
    versions Mesao das versoes: as listas sentam na MESMA mesa, uma contra as outras, trocando de lugar
    combo    Combinacoes: escolhe as m melhores entre as que saem e as que entram, e confirma contra a lista de agora

A comparacao so rende quando a carta trocada aparece: se ela fica no fundo do grimorio, as duas listas jogam a
mesma partida, igual ate o ultimo lance. Por isso as sementes sao sorteadas SO entre as que poem pelo menos uma
carta trocada perto do topo (TOP), o mulligan nao a manda de volta para o fundo (bring_up, em trabalhos.py), e o resultado e dito das duas formas: "quando a troca aparece" (o que foi
medido) e "no deck todo" (aquilo vezes a chance de aparecer).

Nada aqui guarda estado: a proxima partida sai das que ja estao gravadas. Parar, cair e continuar dao no mesmo.
Quando o teste para sozinho: parada.py. plan['all'] = jogar todas; plan['rule'] diz que o teste e da regra nova.
"""
import itertools
import math
import random

from . import parada
from . import pares as P

SEATS = {'duel': 2, 'trio': 3, 'table': 4}
TOP = 20                 # "aparece": entre as 20 primeiras cartas (mao inicial e perto de 13 turnos comprando)
PAIR_TOP = 14            # a dupla precisa se encontrar em campo: as duas mais perto do topo
FOCUS_TOP = 12           # na triagem, a carta avaliada
FINAL, FINAL_BLOCKS = 100, 100000      # braco e sementes da confirmacao: partidas novas, que nao serviram para escolher
SPARE = 1.25             # blocos a mais, no maximo, para repor os que quebraram


def slots(entry):
    """A lista principal, uma posicao por copia fisica."""
    return [card for card, quantity in entry['cards'] for _ in range(quantity)]


def plan_for(row, done=(), whole=None):
    """whole: jogar todas, sem parar antes (vazio = o que o teste pede)."""
    plan = PLANS[row.kind](row, done)
    if whole is not None:
        plan.whole = whole
    return plan


class Plan:
    """done: [(arm, block, resultado, ok, quem venceu)] na ordem em que foram jogadas; ok = a partida valeu (nao quebrou);
    o ultimo so importa no mesao das versoes."""
    compares = True

    def __init__(self, row, done=()):
        self.row, self.done = row, [tuple(item[:4]) for item in done]
        self.by = {(item[0], item[1]): item[4] for item in done if len(item) > 4}       # mesao: que lista venceu
        self.count = SEATS[row.mode]
        self.base = slots(row.lists['deck'])
        self.ruled = row.plan.get('rule') == parada.RULE
        self.whole = bool(row.plan.get('all'))

    @property
    def asked(self):
        """O tamanho pedido no comeco, sem as dobras."""
        return self.row.games_total // 2 ** self.row.plan.get('extended', 0)

    @property
    def cycle(self):
        """Partidas ate o deck passar por todos os assentos (um contra um: por todos os adversarios tambem)."""
        return 2 * len(self.row.lists['opponents']) if self.count == 2 else self.count

    @property
    def ladder(self):
        return parada.steps(self.asked, self.cycle)

    @property
    def patient(self):
        """Nao desiste no meio: pediram todas, ou ja pediram mais partidas depois do fim."""
        return self.whole or bool(self.row.plan.get('extended'))

    def marks(self):
        """As perguntas do teste, cada uma com {'verdict', 'far', ...} (parada.rate)."""
        return []

    def stops(self):
        return self.ruled and not self.patient and parada.settled(self.marks())

    def rng(self, block, what):
        return random.Random('%s-%s-%s' % (self.row.seed, block, what))

    def seating(self, block):
        """(assento do deck, [indices dos adversarios na ordem dos assentos]). Cada adversario aparece o mesmo
        tanto (diferenca maxima de um) e o assento reveza; o bloco nao depende de quantos outros ja foram jogados."""
        foes = len(self.row.lists['opponents'])
        if self.count == 2:
            return (block // foes) % 2, [block % foes]
        # Mesa: baralhos de adversarios embaralhados um atras do outro, sem repetir na mesma mesa
        rng = random.Random(self.row.seed)
        block %= FINAL_BLOCKS
        queue, table = [], []
        for _ in range(block + 1):
            table = []
            while len(table) < self.count - 1:
                if not any(index not in table for index in queue):
                    more = list(range(foes))
                    rng.shuffle(more)
                    queue += more
                index = next(index for index in queue if index not in table)
                queue.remove(index)
                table.append(index)
        return block % self.count, table

    def starter(self, seat):
        """Quem comeca: o assento 0, que reveza entre todos; ou sempre o deck; ou sempre o seguinte a ele."""
        return {'deck': seat, 'foe': (seat + 1) % self.count}.get(self.row.first, 0)

    def table(self, arm, block):
        """Tudo o que a partida precisa: {'entries', 'seat', 'foes', 'starter', 'orders', 'slots', 'watch'}.

        orders: o grimorio de cada assento; slots: de que posicao da lista veio cada carta do deck testado;
        watch: (posicoes que precisam ficar perto do topo, quao perto, todas ou basta uma), ou None."""
        seat, foes = self.seating(block)
        entries = [self.row.lists['opponents'][index] for index in foes]
        orders = [self.shuffled(slots(entry), block, 'foe-%d' % index) for entry, index in zip(entries, foes)]
        entries.insert(seat, self.row.lists['deck'])
        mine = self.order(arm, block)
        orders.insert(seat, [card for _, card in mine])
        return {'entries': entries, 'seat': seat, 'foes': foes, 'starter': self.starter(seat), 'orders': orders,
                'slots': [slot for slot, _ in mine], 'watch': self.watch(block)}

    def shuffled(self, cards, block, what):
        cards = list(cards)
        self.rng(block, what).shuffle(cards)
        return cards

    def order(self, arm, block):
        """[(posicao na lista, carta)] do topo para o fundo."""
        return self.shuffled(enumerate(self.base), block, 'deck')

    def watch(self, block):
        return None


class Match(Plan):
    compares = False
    least = 15               # vencedores para dizer algo (report.EARLY)

    def results(self):
        """True, False ou None (sem vencedor), na ordem dos blocos."""
        return [{'win': True, 'loss': False}.get(result) for _, _, result, _ in sorted(self.done, key=lambda item: item[1])]

    def marks(self):
        return [parada.rate(self.results(), 1 / self.count, self.asked, self.ladder, least=self.least)]

    def next(self):
        if self.stops():
            return None
        played = {block for _, block, _, _ in self.done}
        block = next((n for n in range(self.row.games_total) if n not in played), None)
        return None if block is None else (0, block)


class Matrix(Plan):
    compares = False

    def __init__(self, row, done=()):
        super().__init__(row, done)
        self.pairs = list(itertools.combinations(range(len(row.lists['decks'])), 2))

    @property
    def ladder(self):
        """Em voltas completas (todas as duplas, dos dois lados)."""
        return parada.steps(self.asked // len(self.pairs), 2, math.ceil(parada.FLOOR / (len(self.row.lists['decks']) - 1)))

    def marks(self):
        """Uma pergunta por deck: ganha mais ou menos da metade do que joga contra o grupo?"""
        rounds = {}
        for arm, block, result, _ in self.done:
            rounds.setdefault(block, {})[arm] = result
        full = [rounds[block] for block in sorted(rounds) if len(rounds[block]) == len(self.pairs)]
        size, each = len(self.row.lists['decks']), len(self.row.lists['decks']) - 1
        ladder, out = [(rounds * each, alpha) for rounds, alpha in self.ladder], []
        for deck in range(size):
            mine = [None if turn[arm] == 'none' else (turn[arm] == 'win') == (one == deck)
                    for turn in full for arm, (one, other) in enumerate(self.pairs) if deck in (one, other)]
            out.append(parada.rate(mine, 0.5, self.asked // len(self.pairs) * each, ladder, compared=size))
        return out

    def next(self):
        if self.stops():
            return None
        played = {(arm, block) for arm, block, _, _ in self.done}
        for block in range(self.row.games_total // len(self.pairs)):
            for arm in range(len(self.pairs)):
                if (arm, block) not in played:
                    return arm, block
        return None

    def table(self, arm, block):
        one, other = self.pairs[arm]
        seat = block % 2
        entries = [self.row.lists['decks'][one], self.row.lists['decks'][other]]
        orders = [self.shuffled(slots(entry), '%d-%d' % (arm, block), side) for entry, side in zip(entries, 'ab')]
        if seat:
            entries.reverse()
            orders.reverse()
        return {'entries': entries, 'seat': seat, 'foes': [other], 'starter': self.starter(seat), 'orders': orders,
                'slots': [], 'watch': None}


class Versions(Plan):
    """De 2 a 4 listas na mesma mesa. lists: 'versions' (a 0 e a primeira do pedido). Quem venceu sai de
    `result` (a 0) e de data['by'] (o numero da outra). O assento gira a cada partida: em `count` partidas,
    cada lista passou por todos os lugares, e comecou uma vez."""
    compares = False

    def __init__(self, row, done=()):
        super().__init__(row, done)
        self.count = len(row.lists['versions'])

    @property
    def cycle(self):
        return self.count

    def marks(self):
        """Uma pergunta por lista: das mesas que ela ou a primeira venceram, ela venceu mais da metade?"""
        winners = [(0 if result == 'win' else self.by.get((arm, block))) if ok else None for arm, block, result, ok in sorted(self.done, key=lambda item: item[1])]
        return [parada.rate([None if winner not in (0, number) else winner == number for winner in winners], 0.5, self.asked, self.ladder,
                            compared=self.count - 1, least=5) for number in range(1, self.count)]

    def next(self):
        if self.stops():
            return None
        played = {block for _, block, _, _ in self.done}
        block = next((n for n in range(self.row.games_total) if n not in played), None)
        return None if block is None else (0, block)

    def seating(self, block):
        """assentos[lugar] = lista. A ordem em volta da mesa tambem muda a cada volta completa."""
        order = list(range(1, self.count))
        self.rng(block // self.count, 'volta').shuffle(order)
        order.insert(0, 0)
        turn = block % self.count
        around = order[turn:] + order[:turn]
        return around.index(0), [number for number in around if number]

    def table(self, arm, block):
        seat, foes = self.seating(block)
        around = list(foes)
        around.insert(seat, 0)
        entries = [self.row.lists['versions'][number] for number in around]
        # O mesmo sorteio de posicoes para todas: carta que esta em duas listas vem na mesma altura nas duas
        orders = [self.shuffled(slots(entry), block, 'versoes') for entry in entries]
        return {'entries': entries, 'seat': seat, 'foes': foes, 'starter': 0, 'orders': orders, 'slots': [], 'watch': None}


class Arms(Plan):
    """Varias listas jogando os mesmos blocos. plan: {'blocks': tamanho pedido, 'extended': 0..2, 'arms': [{'name', 'swap': {posicao: carta|None}}]}"""
    top = TOP

    @property
    def ladder(self):
        return parada.steps(self.row.plan['blocks'], self.cycle) if self.ruled else None

    @property
    def blocks(self):
        return self.row.plan['blocks'] * 2 ** self.row.plan.get('extended', 0)

    @property
    def size(self):
        return len(self.row.plan['arms'])

    def swaps(self, block):
        """[{posicao: carta que entra, ou None para jogar sem ela}] de cada lista neste bloco."""
        return [{int(slot): card for slot, card in arm['swap'].items()} for arm in self.row.plan['arms']]

    def permutation(self, block, changed):
        """Embaralhamento em que pelo menos uma posicao trocada cai perto do topo."""
        rng, order = self.rng(block, 'deck'), list(range(len(self.base)))
        for _ in range(10000):
            rng.shuffle(order)
            if not changed or any(slot in changed for slot in order[:self.top]):
                return order
        return order

    def order(self, arm, block):
        swaps = self.swaps(block)
        order = self.permutation(block, set().union(*swaps))
        mine = swaps[arm]
        return [(slot, card) for slot, card in ((slot, mine.get(slot, self.base[slot])) for slot in order) if card is not None]

    def watch(self, block):
        return sorted(set().union(*self.swaps(block))), self.top, False

    def wins(self):
        """{arm: {block: venceu}} so dos blocos em que nenhuma lista quebrou."""
        broken = {block for _, block, _, ok in self.done if not ok}
        out = {arm: {} for arm in range(self.size)}
        for arm, block, result, _ in self.done:
            if block not in broken and arm in out:
                out[arm][block] = result == 'win'
        return out

    def outcomes(self, arm, wins=None):
        """[(venceu com `arm`, venceu com a lista de agora)] em ordem de bloco."""
        wins = self.wins() if wins is None else wins
        return [(wins[arm][block], wins[0][block]) for block in sorted(wins[arm]) if block in wins[0]]

    def verdicts(self):
        """{arm: judge(...)} das opcoes contra a lista de agora."""
        wins = self.wins()
        return {arm: P.judge(self.outcomes(arm, wins), self.row.plan['blocks'], self.size - 1, self.ladder, self.whole) for arm in range(1, self.size)}

    def marks(self):
        return list(self.verdicts().values())

    def over(self, found, count):
        """Esta pergunta ja nao precisa de partidas?"""
        return count >= self.blocks or not self.whole and bool(found['verdict'] or found.get('far') and not self.patient)

    def undecided(self):
        """Opcoes que ainda precisam de partidas. `look` == 0 ou sem veredito, e ainda ha blocos a jogar."""
        wins = self.wins()
        return [arm for arm, found in self.verdicts().items() if not self.over(found, len(self.outcomes(arm, wins)))]

    def next(self):
        left = self.undecided()
        if not left:
            return None
        played = {(arm, block) for arm, block, _, _ in self.done}
        broken = {block for _, block, _, ok in self.done if not ok}
        for block in range(int(self.blocks * SPARE) + 2):
            if block not in broken:
                for arm in [0] + left:
                    if (arm, block) not in played:
                        return arm, block
        return None


class Swap(Arms):
    pass


class Amount(Arms):
    """Quantidade: a cada bloco, sorteia quais cartas saem e quais entram (a carta media de cada grupo, nao uma so).

    plan: + 'steps' [0, -4, -2, 2, 4], 'group' e 'rest' (posicoes), 'more' e 'less' (cartas copiadas ao entrar)."""

    def swaps(self, block):
        plan, rng = self.row.plan, self.rng(block, 'amount')
        up, down = max(plan['steps'] + [0]), -min(plan['steps'] + [0])
        rest, group = rng.sample(plan['rest'], up), rng.sample(plan['group'], down)
        more, less = [rng.choice(plan['more']) for _ in range(up)], [rng.choice(plan['less']) for _ in range(down)]
        return [dict(zip(rest[:step], more)) if step > 0 else dict(zip(group[:-step], less)) for step in plan['steps']]


class Pair(Arms):
    """Dupla: as duas cartas sempre perto do topo. Listas na ordem: nenhuma, so a primeira, so a segunda, as duas.

    Na lista em que a carta nao esta, entra no lugar a que sairia por ela, ou nada (a proxima do deck vem antes)."""
    top = PAIR_TOP

    def permutation(self, block, changed):
        rng, order = self.rng(block, 'deck'), list(range(len(self.base)))
        rng.shuffle(order)
        for slot, place in zip(self.row.plan['spots'], rng.sample(range(self.top), 2)):
            at = order.index(slot)
            order[at], order[place] = order[place], order[at]
        return order

    def watch(self, block):
        return self.row.plan['spots'], self.top, True

    def values(self):
        wins = self.wins()
        blocks = [block for block in sorted(wins[0]) if all(block in wins[arm] for arm in range(4))]
        return [wins[3][block] - wins[1][block] - wins[2][block] + wins[0][block] for block in blocks]

    def synergy(self):
        return P.judge_average(self.values(), self.row.plan['blocks'], self.ladder, self.whole)

    def marks(self):
        return [self.synergy()]

    def undecided(self):
        return [] if self.over(self.synergy(), len(self.values())) else [1, 2, 3]


class Combo(Arms):
    """Combinacoes. plan: 'pool' (as que saem primeiro, depois as que entram), 'spots' (posicoes das que saem),
    'screen' (partidas da triagem), 'blocks' (blocos da confirmacao).

    Triagem: arm = indice no pool. A cada bloco, um lugar perto do topo recebe uma carta de cada vez, e os
    outros lugares recebem outras do pool, sorteadas: a carta e avaliada em companhias diferentes."""

    @property
    def pool(self):
        return self.row.plan['pool']

    @property
    def places(self):
        return len(self.row.plan['spots'])

    def race(self):
        broken = {(arm, block) for arm, block, _, ok in self.done if not ok}
        wins = {}
        for arm, block, result, _ in sorted(self.done, key=lambda item: item[1]):
            if arm < FINAL:
                # partida quebrada na triagem conta como derrota: a carta que trava a mesa nao pode ganhar com isso
                wins.setdefault(arm, []).append(result == 'win' and (arm, block) not in broken)
        return P.race(len(self.pool), self.places, wins, self.row.plan['screen'])

    def found(self):
        """Quem ficou, ou None se a triagem nao acabou."""
        state = self.race()
        return None if state['need'] is not None else sorted(state['in'])

    def final_swap(self, found):
        """{posicao: carta} da melhor combinacao em relacao a lista de agora."""
        stay = set(found)
        leave = [spot for index, spot in enumerate(self.row.plan['spots']) if index not in stay]
        return dict(zip(leave, [self.pool[index] for index in found if index >= self.places]))

    # ---- a confirmacao e uma Troca comum, com sementes novas
    size = 2

    def swaps(self, block):
        return [{}, self.final_swap(self.found())]

    def wins(self):
        final = [(arm - FINAL, block, result, ok) for arm, block, result, ok in self.done if arm >= FINAL]
        kept, self.done = self.done, final
        try:
            return super().wins()
        finally:
            self.done = kept

    def order(self, arm, block):
        if arm >= FINAL:
            return super().order(arm - FINAL, block)
        rng, spots = self.rng(block, 'deck'), self.row.plan['spots']
        order = list(range(len(self.base)))
        rng.shuffle(order)
        at, place = order.index(spots[0]), rng.randrange(FOCUS_TOP)
        order[at], order[place] = order[place], order[at]
        others = [index for index in rng.sample(range(len(self.pool)), len(self.pool)) if index != arm]
        put = dict(zip(spots, [self.pool[index] for index in [arm] + others]))
        return [(slot, put.get(slot, self.base[slot])) for slot in order]

    def watch(self, block):
        return super().watch(block) if block >= FINAL_BLOCKS else ([self.row.plan['spots'][0]], FOCUS_TOP, True)

    def next(self):
        state = self.race()
        if state['need'] is not None:
            played = {(arm, block) for arm, block, _, _ in self.done}
            for block in range(state['need']):
                for arm in state['open']:
                    if (arm, block) not in played:
                        return arm, block
        if not self.final_swap(sorted(state['in'])):
            return None                      # as que ja estavam venceram a triagem: nada a confirmar
        if not self.undecided():
            return None
        played = {(arm, block) for arm, block, _, _ in self.done}
        broken = {block for arm, block, _, ok in self.done if not ok and arm >= FINAL}
        for block in range(FINAL_BLOCKS, FINAL_BLOCKS + int(self.blocks * SPARE) + 2):
            if block not in broken:
                for arm in (FINAL, FINAL + 1):
                    if (arm, block) not in played:
                        return arm, block
        return None


PLANS = {'match': Match, 'matrix': Matrix, 'swap': Swap, 'pair': Pair, 'amount': Amount, 'combo': Combo, 'versions': Versions}
