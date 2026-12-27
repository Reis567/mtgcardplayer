"""OFICINA: o que mudar num deck, em ordem de importancia, mesmo quando nenhum exame reclama.

A referencia e a lista que o montador (cards.deckbuild) faria para o mesmo comandante, com as intocaveis dentro:
o que ela tem e o deck nao, entra; o que o deck tem e ela nao, pode sair. Cada mudanca e escolhida contando as
anteriores, entao "as 5 primeiras" ja sao um pacote que se sustenta.

O que pesa em cada carta: quanto os decks do comandante a jogam, a funcao que falta ou sobra, formas de vencer,
o que o Laboratorio mostrou, o foco pedido (um motivo das derrotas) e os decks do grupo que ela responde.
"""
from collections import Counter

from django.utils.timezone import localtime

from cards import deckbuild, deckplan, leitura, played
from cards import synergy as S
from cards.models import Card
from decks.service import legal_status
from laboratorio.lists import how_bot

from .lista import Item, reading, wins_of
from .models import locked_keys
from .receita import ROLE_WORDS, money

MOST = 15
FOCUS_LABELS = {
    'cedo': 'Segurar o começo', 'criaturas': 'Mais criaturas cedo', 'terrenos': 'Não travar de mana', 'sobra': 'Mais compra de cartas',
    'comandante': 'Comandante mais cedo', 'presas': 'Menos carta parada', 'fecha': 'Fechar a partida',
}
KINDS = {'creature': 'criaturas', 'artifact': 'artefatos', 'enchantment': 'encantamentos', 'graveyard': 'cemitério'}
GAIN_MIN = -0.35          # abaixo de SURE a troca e uma aposta: quase empate, so vale testando
GAIN_MORE = -2.0         # segunda rodada em diante: a pessoa pediu mais trocas, entao completa a lista com apostas
SURE = 0.04
LESS_USED = 0.05         # entra uma carta bem menos jogada com o comandante, e nada concreto pede por ela: tambem e aposta
HINT = 0.2              # o motivo mais comum das derrotas pesa isto, sem ninguem pedir
LAND_SWAPS = 3
LAND_USE = 0.2          # terreno que entra: pelo menos isto dos decks do comandante
LAND_AHEAD = 0.1        # e isto a mais do que o que sai
BASICS = 12             # com menos basicos que isto, nenhum sai
CHEAP = 0.25            # carta quase de graca conta como isto na ordem por preco


# ---------------------------------------------------------------- o grupo
def read_group(decks):
    """O que os decks do grupo mais usam: {'creature': quantos decks, ...}. So o que aparece em pelo menos metade."""
    from cards import funcoes
    index = S.get_index()
    if index is None or not decks:
        return {}
    found = Counter()
    for deck in decks:
        cards = [row.card for row in deck.cards.select_related('card')]
        kinds = [(card.type_line or '').split(' // ')[0] for card in cards]
        spells = [kind for kind in kinds if 'Land' not in kind]
        count = {'creature': sum('Creature' in kind for kind in spells), 'artifact': sum('Artifact' in kind for kind in spells),
                 'enchantment': sum('Enchantment' in kind for kind in spells),
                 'graveyard': sum('recursion' in funcoes.funcoes(card) for card in cards if 'Land' not in (card.type_line or ''))}
        for kind, least in (('creature', 28), ('artifact', 14), ('enchantment', 10), ('graveyard', 6)):
            found[kind] += count[kind] >= least
    return {kind: total for kind, total in found.items() if total * 2 >= len(decks)}


class Proposal:
    """Uma mudanca: sai uma, entra outra."""

    def __init__(self, out, card, record, gain, reason, against, bet=False):
        self.bet = bet or gain < SURE                 # aposta: nunca entra no pacote de melhorias, so quem marcar uma a uma
        self.out, self.card, self.record, self.gain, self.reason, self.against = out, card, record, gain, reason, against
        self.test = None
        self.price = record[S.R_PRICE]
        self.value = gain / max(self.price if self.price is not None else 5.0, CHEAP)

    def learn(self, tried):
        """O teste mais novo que ja jogou esta troca manda mais do que a previsao."""
        test = next((test for test in tried if self.out.card.name in test['out'] and self.card.name in test['into']), None)
        if test is None:
            return
        ahead = test['wins'] > test['wins_before']      # na frente sem prova: a previsao continua valendo
        self.test, self.bet = test, False if test['better'] else self.bet if ahead else True
        self.gain = max(self.gain, SURE) if test['better'] else self.gain
        self.reason = '%s no teste de %s: a lista com ela ganhou %d de %d mesas, e a sem ela, %d. %s' % (
            'Ganhou mais' if test['better'] else 'Saiu na frente, sem provar ganho,' if ahead else 'Não mostrou ganho', localtime(test['at']).strftime('%d/%m'), test['wins'], test['tables'], test['wins_before'], self.reason)

    @property
    def level(self):
        return 'aposta' if self.bet else 'grande' if self.gain >= 0.55 else 'média' if self.gain >= 0.25 else 'pequena'

    @property
    def bars(self):
        return {'grande': 3, 'média': 2, 'pequena': 1, 'aposta': 0}[self.level]

    def row(self, number):
        short = lambda card: card.name.split(' // ')[0]
        image = lambda card: card.image_normal or card.image_small or ''
        return {'number': number, 'out': {'id': self.out.card.id, 'name': short(self.out.card), 'image': image(self.out.card), 'key': self.out.key},
                'in': {'id': self.card.id, 'name': short(self.card), 'image': image(self.card)}, 'reason': self.reason, 'against': self.against, 'test': str(self.test['id'] or '') if self.test else '', 'tested': bool(self.test),
                'ahead': bool(self.test and self.test['wins'] > self.test['wins_before']),
                'level': self.level, 'bars': self.bars, 'price': money(self.price) or 'sem preço', 'price_value': self.price,
                'gain': round(self.gain, 3), 'value': round(self.value, 3)}


class Oficina:
    def __init__(self, lista, pieces=(), lab=None, focus='', group=None, budget=None, stuck=(), tried=(), settled=((), ()), only=False, past=None, hint=''):
        self.usual = (past or {}).get('played') or 0.0
        self.past = (past or {}).get('cards') or {}   # laboratorio.evidence.history: as partidas de todas as versoes do deck
        self.hint = hint if hint in FOCUS_LABELS and not focus else ''      # o motivo mais comum das derrotas
        self.only = only                              # directions: so entra o que serve ao foco
        self.came, self.gone = map(set, settled)      # rodadas.settled: o que as rodadas anteriores puseram e tiraram
        self.tried = tried                            # laboratorio.evidence.tried_swaps: o que ja foi para o teste
        self.lista, self.plan = lista, lista.plan
        self.pieces = {str(key) for key in pieces}
        self.lab = (lab or {}).get('cards') or {}
        self.focus = focus if focus in FOCUS_LABELS else ''
        self.group = group or {}
        self.budget = budget
        self.stuck = set(stuck)                      # nomes das que ficaram paradas na mao nas derrotas
        self.locked = locked_keys(lista.deck)
        # A rodada nova nao desfaz a velha, a nao ser que as partidas digam o contrario
        self.back = {name.split(' // ')[0].lower(): fact for name, fact in self.past.items()
                     if fact['sign'] == 'boa' and name.split(' // ')[0].lower() in self.gone}
        self.gone -= set(self.back)
        self.came -= {name.split(' // ')[0].lower() for name, fact in self.past.items() if fact['sign'] in ('parada', 'ruim')}

    # ------------------------------------------------------------ preparo
    def _ready(self):
        lista = self.lista
        keep = [(item.record[S.R_ID], item.qty) for item in lista.items if item.record is not None and self.is_locked(item)]
        self.builder = deckbuild.build(self.plan, keep=keep)
        self.wanted = {played.front(item['record'][S.R_NAME]).lower(): item for item in self.builder.items}
        self.use = {row[0][S.R_ID]: row[1] for row in self.plan.pool()}
        self.roles = Counter(role for item in lista.spells for role in item.roles for _ in range(item.qty))
        self.wins = sum(bool(wins_of(item)) for item in lista.spells)
        self.top = sum(item.qty for item in lista.spells if item.cmc >= deckplan.TOP_END)
        self.early = sum(item.qty for item in lista.spells if item.cmc <= 2)
        self.floors, self.ceilings = self.builder.floors, self.builder.ceilings
        self.lands = lista.land_count - self.plan.lands()          # negativo: falta terreno

    def is_locked(self, item):
        return item.key in self.locked

    def stays(self, item):
        """Nao se propoe tirar: intocavel, peca de combo completo, cita o comandante, sem dado nenhum, ou que as partidas mostraram boa."""
        if self.sign(item.name) == 'boa' or self.is_locked(item) or item.short.lower() in self.came or item.key in self.pieces or item.record is None or item.back_land:
            return True
        text = (item.card.oracle_text or '').lower()
        return any(leader.name.split(' // ')[0].split(',')[0].lower() in text for leader in self.lista.leaders)

    def worth(self, record, strength=0.0, name=''):
        value = self.plan.rank_of(record, self.use.get(record[S.R_ID], 0.0)) + 0.08 * min(strength, 1.2)
        if name:
            value += {'above': 0.35, 'below': -0.25}.get((self.lab.get(name) or {}).get('verdict'), 0.0)
            if name.split(' // ')[0] in self.stuck:
                value -= 0.15
            value += {'parada': -0.5, 'ruim': -0.25, 'boa': 0.25}.get(self.sign(name), 0.0)
        return value

    def sign(self, name):
        return (self.past.get(name) or {}).get('sign') or ''

    def idle(self, item):
        """Quase nunca saiu da mao, e nao e porque o bot nao sabe ler a carta: vale trocar."""
        return self.sign(item.name) == 'parada' and how_bot(item.card)[0] != 'none'

    # ------------------------------------------------------------ quanto vale entrar e sair, no estado de agora
    def coming(self, item, card):
        record, roles, cmc = item['record'], self.plan.roles_of(item['record']), item['record'][S.R_CMC]
        value, why = self.worth(record, item['strength']), []
        for role in roles:
            missing = self.floors.get(role, 0) - self.roles[role]
            if missing > 0:
                value += 0.35
                why.append('faltava %s: o deck tem %d e o piso é %d' % (ROLE_WORDS[role], self.roles[role], self.floors[role]))
        # Quem tem combo completo ja sabe vencer: nao troca carta boa por mais uma forma de vencer
        if self.builder.wins(record) and self.wins < deckbuild.WIN_FLOOR and not self.pieces:
            value += 0.3
            why.append('é mais uma forma de vencer: o deck tem %d' % self.wins)
        if cmc <= 2 and self.early < deckplan.EARLY_MIN:
            value += 0.15
            why.append('dá o que fazer nos primeiros turnos')
        known = self.back.get(record[S.R_NAME].split(' // ')[0].lower())
        if known:
            value += 0.35
            why.insert(0, 'volta: tinha saído numa rodada, mas nas partidas em que ela veio o deck ganhou %d de %d, e o normal seriam %d' % (known['wins'], known['came'], round(known['expected'])))
        boost, words = self.focused(record, roles, cmc)
        if boost:
            value += boost
            why.append(words)
        against = ''
        if self.group and card is not None:
            hits = reading(card)[2].hits
            kinds = [kind for kind in self.group if hits.get(kind) == leitura.FULL]
            if 'creature' in self.group and 'wipe' in roles and 'creature' not in kinds:
                kinds.append('creature')
            if kinds:
                value += 0.3 * len(kinds)
                against = 'Responde a %s, que o grupo usa muito.' % ' e '.join(KINDS[kind] for kind in kinds)
        return value, why, against

    def focused(self, record, roles, cmc):
        """O motivo das derrotas que a pessoa quer atacar; sem escolha, o mais comum nas partidas, com peso menor."""
        focus = self.focus or self.hint
        creature = bool(record[S.R_FLAGS] & S.F_CREATURE)
        hit = {
            'cedo': (cmc <= 3 and (creature or 'removal' in roles)) or 'wipe' in roles,
            'criaturas': creature and cmc <= 3, 'terrenos': 'ramp' in roles and cmc <= 2, 'sobra': 'draw' in roles,
            'comandante': 'ramp' in roles and cmc <= 2, 'presas': cmc <= 2, 'fecha': bool(self.builder.wins(record)),
        }.get(focus)
        return (0.45 if self.focus else HINT, 'ataca o motivo das derrotas: %s' % FOCUS_LABELS[focus].lower()) if hit else (0.0, '')

    def leaving(self, item):
        """(valor de manter, por que sai)."""
        value, why = self.worth(item.record, item.strength, item.name), ''
        for role in item.roles:
            spare = self.roles[role] - self.floors.get(role, 0)
            limit = self.ceilings.get(role)
            if spare <= 0:
                value += 0.6                     # deixa a funcao abaixo do piso: quase nunca sai
            elif limit and self.roles[role] > limit:
                value -= 0.35
                why = 'sobra %s: são %d, e %d bastam' % (ROLE_WORDS[role], self.roles[role], limit)
        if wins_of(item) and self.wins <= deckbuild.WIN_FLOOR:
            value += 0.4
        if item.cmc >= deckplan.TOP_END and self.top > deckplan.TOP_END_MAX:
            value -= 0.25
            why = why or 'há carta cara demais: %d de custo %d ou mais' % (self.top, deckplan.TOP_END)
        if self.focus == 'presas' and item.cmc >= 5:
            value -= 0.2
        if self.idle(item):
            fact = self.past[item.name]
            why = 'ficou parada: em %d partidas em que veio, saiu da mão só %d%% das vezes, e a média do deck é %d%%' % (fact['came'], round(100 * fact['played']), round(100 * self.usual))
        elif self.sign(item.name) == 'ruim':
            fact = self.past[item.name]
            why = 'veio em %d partidas e o deck ganhou %d; o normal seriam %d' % (fact['came'], fact['wins'], round(fact['expected']))
        elif item.short in self.stuck:
            why = why or 'ficou parada na mão nas derrotas'
        elif (self.lab.get(item.name) or {}).get('verdict') == 'below':
            why = why or 'o deck ganhou menos quando ela veio'
        if played.front(item.record[S.R_NAME]).lower() in self.wanted:
            value += 0.2                         # a lista de referencia tambem a escolheu
        return value, why

    # ------------------------------------------------------------ as mudancas
    def candidates(self):
        """O que pode entrar: a lista de referencia, depois o que mais se joga com o comandante, e o que responde ao grupo."""
        have, found = self.lista.names, {}
        rows = [item for name, item in self.wanted.items() if name not in have]
        rows += [item for item in self.builder.pool if (item['use'] or 0) >= deckplan.FLOOR_MIN_USE]
        for item in rows:
            record = item['record']
            name = played.front(record[S.R_NAME]).lower()
            if name in have or name in self.gone or record[S.R_ID] in found or record[S.R_FLAGS] & S.F_LAND:
                continue
            if self.budget and (record[S.R_PRICE] is None or record[S.R_PRICE] > self.budget):
                continue
            found[record[S.R_ID]] = item
        cards = Card.objects.in_bulk(list(found))
        status = legal_status(cards.values())
        return [(item, cards[key]) for key, item in found.items() if key in cards and status.get(key) not in ('banned', 'not_legal')]

    def lands_swaps(self):
        """Terreno por terreno: sai o que os decks do comandante quase nao usam (ou um basico, se sobram), entra o que usam muito."""
        have, legal, coming = self.lista.names, self.lista.identity, []
        for row in self.plan.pool():
            record, use = row[0], row[1] or 0.0
            name = played.front(record[S.R_NAME]).lower()
            if (record[S.R_FLAGS] & S.F_LAND and use >= LAND_USE and name not in have and name not in self.gone
                    and not (self.budget and (record[S.R_PRICE] is None or record[S.R_PRICE] > self.budget))):
                coming.append((use, record))
        coming = sorted(coming, key=lambda row: (-row[0], row[1][S.R_NAME]))[:20]
        cards = Card.objects.in_bulk([record[S.R_ID] for _, record in coming])
        status = legal_status(cards.values())
        going = [item for item in self.lista.lands if not self.is_locked(item) and item.short.lower() not in self.came and item.key not in self.pieces]
        basics = sum(item.qty for item in going if item.basic)
        made = []
        for use, record in coming:
            card = cards.get(record[S.R_ID])
            if card is None or status.get(card.pk) in ('banned', 'not_legal'):
                continue
            new = Item(card, 1, legal, record, use)
            if new.basic or not new.land or new.tapped == 'sempre':
                continue
            fits = [item for item in going if set(item.colors) <= set(new.colors) and use - self.land_use(item) >= LAND_AHEAD and (not item.basic or basics > BASICS)]
            if not fits:
                continue
            leave = min(fits, key=lambda item: (item.basic, item.tapped != 'sempre', self.land_use(item), item.short))
            going.remove(leave)
            basics -= leave.basic
            words = 'Terreno por terreno: está em %d%% dos decks de %s. %s.' % (played.percent(use), self.lista.short,
                                                                               'Sai um básico, e ainda ficam %d' % basics if leave.basic else
                                                                               'O que sai entra sempre virado' if leave.tapped == 'sempre' else
                                                                               'O que sai está em %d%%' % played.percent(leave.use) if leave.use else 'O que sai é raro neles')
            made.append(Proposal(leave, card, record, min(0.24, 0.05 + 0.25 * (use - self.land_use(leave))), words, ''))
            if len(made) == LAND_SWAPS:
                break
        return made

    def land_use(self, item):
        """Basico conta como zero: todo deck o usa, mas mais uma copia dele nao faz falta."""
        return 0.0 if item.basic else item.use or 0.0

    def write(self, most=MOST):
        """[Proposal], da que mais ajuda para a que menos ajuda. [] quando nao ha dado do comandante."""
        if self.plan is None or self.lista.count < 40:
            return []
        self._ready()
        incoming, cuts = self.candidates(), [item for item in self.lista.spells if not self.stays(item) and item.qty == 1]
        if self.only:
            lost = {name for test in self.tried if not test['better'] and test['wins'] <= test['wins_before'] for name in test['into']}
            incoming = [(item, card) for item, card in incoming if card.name not in lost and how_bot(card)[0] != 'none'       # o bot nao joga: o teste nao mediria nada
                        and self.focused(item['record'], self.plan.roles_of(item['record']), item['record'][S.R_CMC])[0]]
        support, made = self.builder.support(), []
        lands = [] if self.only else self.lands_swaps()
        most -= len(lands)
        while len(made) < most and incoming and cuts:
            enter = max(((*self.coming(item, card), item, card) for item, card in incoming
                         if not self.builder.lacking(item['record'], support) and not self._over(item)), key=lambda row: row[0], default=None)
            if enter is None:
                break
            value, why, against, item, card = enter
            roles = set(self.plan.roles_of(item['record']))
            # Entre as que quase empatam, sai a da mesma funcao: a troca fica facil de entender
            leave = min(((self.leaving(old)[0] - (0.08 if roles & set(old.roles) else 0), old.short, old) for old in cuts), key=lambda row: row[:2])[2]
            stay, against_out = self.leaving(leave)
            gain = value - stay
            if gain < (GAIN_MORE if self.came or self.only else GAIN_MIN):
                break
            incoming = [row for row in incoming if row[0] is not item]
            cuts.remove(leave)
            made.append(Proposal(leave, card, item['record'], gain, self.words(item, leave, why, against_out), against,
                                 not (why or against or self.drags(leave) or self.idle(leave)) and self.less_used(item, leave)))
            self._apply(item, leave)
        made += lands
        for row in made:
            row.learn(self.tried)
        return sorted(made, key=lambda row: (row.bet, -row.gain))

    def drags(self, leave):
        return (self.lab.get(leave.name) or {}).get('verdict') == 'below' or self.sign(leave.name) == 'ruim'

    def less_used(self, item, leave):
        """Entra uma carta bem menos jogada com este comandante do que a que sai."""
        return self.plan.source == 'usage' and not leave.land and (leave.use or 0) - (self.use.get(item['record'][S.R_ID]) or 0) >= LESS_USED

    def _over(self, item):
        roles = self.plan.roles_of(item['record'])
        if item['record'][S.R_CMC] >= deckplan.TOP_END and self.top >= deckplan.TOP_END_MAX:
            return True
        return any(role in self.ceilings and self.roles[role] >= self.ceilings[role] for role in roles)

    def _apply(self, item, leave):
        self.roles.update(self.plan.roles_of(item['record']))
        self.roles.subtract(leave.roles)
        cmc = item['record'][S.R_CMC]
        self.top += (cmc >= deckplan.TOP_END) - (leave.cmc >= deckplan.TOP_END)
        self.early += (cmc <= 2) - (leave.cmc <= 2)
        self.wins += bool(self.builder.wins(item['record'])) - bool(wins_of(leave))

    def words(self, item, leave, why, against_out):
        use, old = self.use.get(item['record'][S.R_ID]), leave.use
        out = []
        if why:
            out.append(why[0][0].upper() + why[0][1:] + '.')
        if use and self.plan.source == 'usage':
            new, was = played.percent(use), played.percent(old) if old else 0
            if was and abs(new - was) <= 3:
                out.append('As duas são quase tão usadas com %s: %d%% e %d%% dos decks.' % (self.lista.short, new, was))
            else:
                out.append('Está em %d%% dos decks de %s. A que sai %s.' % (new, self.lista.short, 'está em %d%%' % was if was else 'é rara neles'))
        if against_out:
            out.append(('A que sai ' + against_out if against_out.startswith(('ficou', 'veio')) else against_out[0].upper() + against_out[1:]) + '.')
        return ' '.join(out) or 'Encaixa melhor no plano do comandante.'


# ---------------------------------------------------------------- tres caminhos
PATHS = (
    ('agressiva', 'Agressiva', 'Baixa criaturas cedo e ataca todo turno.'),
    ('controle', 'Controle', 'Responde a tudo, compra cartas e vence no fim.'),
    ('combo', 'Combo', 'Procura as peças e fecha a partida com elas.'),
)


DIRECTIONS = {
    'cedo': ('Segurar o começo', 'Criaturas baratas, remoção e limpeza de mesa.'), 'sobra': ('Mais compra', 'Mais cartas que compram outras.'),
    'fecha': ('Fechar a partida', 'Mais cartas que ganham o jogo sozinhas.'), 'criaturas': ('Mais criaturas cedo', 'Corpos de custo até 3.'),
    'terrenos': ('Mana mais cedo', 'Aceleração de custo até 2.'), 'comandante': ('Comandante mais cedo', 'Aceleração de custo até 2.'), 'presas': ('Lista mais leve', 'Saem as caras, entram as de custo até 2.'),
}
PACK, PACK_LEAST = 8, 3       # trocas em cada direcao


def directions(lista, reasons=(), **known):
    """[(nome, explicacao, [Proposal])]: ate tres pacotes que puxam o deck para lados diferentes, para o teste dizer qual serve.

    `reasons`: os motivos das derrotas (laboratorio.forma), que entram primeiro. O que ja foi testado sem ganhar mais fica de fora."""
    out, seen = [], set()
    for focus in dict.fromkeys([key for key in reasons if key in DIRECTIONS] + ['cedo', 'sobra', 'fecha', 'terrenos', 'presas']):
        name, about = DIRECTIONS[focus]
        rows = Oficina(lista, focus=focus, only=True, **known).write(PACK)
        cards = frozenset(row.card.pk for row in rows)
        if len(rows) < PACK_LEAST or name in [row[0] for row in out] or any(len(cards & other) * 2 > len(cards) for other in seen):
            continue
        seen.add(cards)
        out.append((name, about, rows))
        if len(out) == 3:
            break
    return out


def path_plan(entry, partner, style, wait=0.0):
    """Um plano do montador inclinado para um dos caminhos. Muda pisos, tetos e a nota das cartas."""
    index = S.get_index()
    plan = deckplan.Plan(index, entry, partner, avoid=() if style == 'combo' else None, wait=wait)
    plan.pool()
    pieces = combo_pieces(plan) if style == 'combo' else {}
    normal = plan.rank_of

    def rank(record, use=None):
        value, flags, cmc = normal(record, use), record[S.R_FLAGS], record[S.R_CMC]
        roles = plan.roles_of(record)
        if style == 'agressiva':
            value += (0.22 if flags & S.F_CREATURE and cmc <= 3 else 0) - (0.18 if 'wipe' in roles else 0) - (0.15 if cmc >= 6 else 0)
        elif style == 'controle':
            value += (0.25 if set(roles) & {'removal', 'wipe'} else 0) + (0.12 if 'draw' in roles or flags & S.F_INSTANT else 0) - (0.1 if flags & S.F_CREATURE and not roles else 0)
        else:
            value += pieces.get(record[S.R_ID], 0) + (0.12 if 'draw' in roles else 0)
        return value
    plan.rank_of = rank
    plan.path = style
    return plan


def combo_pieces(plan):
    """{id: bonus} das pecas do combo de duas ou tres cartas mais jogado que cabe inteiro nas cartas do comandante."""
    try:
        found = deckbuild.combos(plan, [row[0][S.R_ID] for row in plan.pool()], limit=40)
    except Exception:           # sem os combos carregados, o caminho sai so com tutor e compra
        return {}
    out = {}
    for combo in [combo for combo in found if combo['size'] <= 3 and not combo['more']][:3]:
        for key in combo['ids']:
            out[key] = 1.0
    return out


FLOORS = {'agressiva': {'removal': 7, 'wipe': 0, 'draw': 9}, 'controle': {'removal': 12, 'wipe': 4, 'draw': 11}, 'combo': {'draw': 12, 'protection': 4}}


class PathBuilder(deckbuild.Builder):
    def first_pass(self):
        style = self.plan.path
        for role, least in FLOORS[style].items():
            self.floors[role] = least if role == 'wipe' else max(self.floors.get(role, 0), least)
        if style == 'agressiva':
            self.type_caps.pop(S.F_CREATURE, None)
        self.pool.sort(key=lambda item: -self.score(item))
        super().first_pass()


def three_paths(lista, keep=()):
    """[(nome, explicacao, [(carta, quantas)])] das tres versoes do mesmo comandante."""
    from .lista import entry_for
    entry, partner = entry_for(lista.deck.commander), entry_for(lista.deck.partner_commander)
    if entry is None or lista.index is None:
        return []
    out = []
    for style, name, about in PATHS:
        made = PathBuilder(path_plan(entry, partner, style), keep).run()
        rows = [(item['record'][S.R_ID], item['qty']) for item in made.all]
        cards = Card.objects.in_bulk([key for key, _ in rows])
        out.append((name, about, [(cards[key], count) for key, count in rows if key in cards]))
    return out
