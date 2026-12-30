"""REPLAY: os passos de cada turno, reconstruidos do registro sobre os retratos.

O retrato (game/replay.py) e a mesa no FIM de cada turno. O registro (GameAction) diz o que
foi feito, mas pelo nome da carta e nao por qual carta. Aqui as duas coisas se juntam: a
partir da mesa do fim do turno anterior, cada linha do registro vira uma lista de mudancas
pequenas (ops) que a pagina aplica e anima, uma jogada por vez.

Regras:
  - o retrato do fim do turno e a verdade. Quando ha mais de uma carta com o mesmo nome, a
    escolhida e a que deixa a mesa mais perto do retrato;
  - a linha que nao da para reconstruir com certeza fica sem ops (a pagina mostra so a
    legenda) e nada e inventado;
  - no fim do turno, o que sobrar de diferenca entre a mesa reconstruida e o retrato vira o
    "acerto" do turno (turn['fix']), aplicado sem movimento. A mesa do turno seguinte parte
    sempre do retrato gravado, entao um erro nao passa de um turno para o outro;
  - so entra carta cujo nome o registro ja mostrava a todos. Carta comprada, carta de mao
    devolvida a biblioteca e carta virada para baixo nunca sao identificadas.

Ops (listas, para virar JSON):
  ['life', assento, vida]
  ['pl', assento, campo, valor]              poison, alive, hand, lib, marks, named, other_name
  ['add', assento, zona, carta, posicao, de] de = [de onde veio, assento] ou None
  ['del', assento, zona, id, para]           para = [para onde foi, assento] ou None
  ['card', assento, zona, carta]             a carta de mesmo id passa a ser esta
  ['ord', assento, zona, [ids]]              a zona fica nesta ordem
  ['tbl', chave, valor]                      attach, notes, titles, daynight, cmd, active, phase
  ['fx', 'attack', de, para, [ids]]          nao muda a mesa: quem atacou quem, e com quais cartas
"""
import copy
import re

from .replay import ROW_CODES, short_id

PHASES = ('untap', 'upkeep', 'draw', 'main1', 'combat_begin', 'combat_attackers',
          'combat_blockers', 'combat_damage', 'combat_end', 'main2', 'end', 'cleanup')
ZONES = {'battlefield': 'bf', 'graveyard': 'gy', 'exile': 'ex', 'command': 'cmd'}
COUNTS = {'hand': 'hand', 'library': 'lib'}
PUBLIC = ('bf', 'gy', 'ex', 'cmd')
OFF_FIELD = ('gy', 'ex', 'cmd')
FACE_DOWN = 'uma carta virada para baixo'
MASKED = {FACE_DOWN, 'uma carta', 'uma carta da mão', 'uma carta da biblioteca', 'a carta do topo', 'Unknown', ''}
TABLE_KEYS = ('attach', 'notes', 'titles', 'daynight', 'cmd', 'active', 'phase')
PLAYER_KEYS = ('poison', 'alive', 'hand', 'lib', 'marks', 'named', 'other_name')
MERGE_MS = 1600          # a mesa junta num desfazer so as jogadas iguais com ate 1,5 s entre elas
HIT_GAP_MS = 4000        # mudancas de vida seguidas (cliques de -1) contam como um golpe so
BIG_HIT = 10

# Acoes da mesa que o desfazer volta, e as que apagam a pilha de desfazer (realtime/consumers.py)
_BARRIER = 'barrier'
_BARRIER_TYPES = {'shuffle_into', 'discard', 'starting_player', 'concede', 'game_end'}
_SHUFFLED = ' embaralhou a biblioteca'
_CMD_LIFE = re.compile(r', vida (-?\d+) -> (-?\d+)$')


# --------------------------------------------------------------------------------------
# Estado da mesa e ops
# --------------------------------------------------------------------------------------

def _cmd_sorted(damage):
    return sorted(([item[0], item[1], item[2], item[3]] for item in damage or []),
                  key=lambda item: (item[0], -item[3], -1 if item[1] is None else item[1], item[2] or 0))


def state_of(frame):
    """O estado de trabalho de um retrato: as mesmas chaves, sempre todas presentes."""
    players = []
    for source in frame.get('players') or []:
        player = {key: value for key, value in source.items() if key not in PUBLIC}
        for zone in PUBLIC:
            player[zone] = [dict(card) for card in source.get(zone) or []]
        players.append(player)
    return {
        'active': frame.get('active'), 'phase': frame.get('phase') or 'main1', 'players': players,
        'attach': dict(frame.get('attach') or {}), 'notes': dict(frame.get('notes') or {}),
        'titles': dict(frame.get('titles') or {}), 'daynight': frame.get('daynight'),
        'cmd': _cmd_sorted(frame.get('cmd')),
    }


def public_view(state, ids=True):
    """O estado sem o que e so de trabalho; ids=False tira o id das cartas fora do campo."""
    view = {key: copy.deepcopy(state.get(key)) for key in TABLE_KEYS}
    view['players'] = []
    for source in state['players']:
        player = {key: copy.deepcopy(value) for key, value in source.items() if key not in PUBLIC}
        for zone in PUBLIC:
            cards = [dict(card) for card in source[zone]]
            if not ids and zone != 'bf':
                for card in cards:
                    card.pop('i', None)
                cards.sort(key=lambda card: sorted((key, str(value)) for key, value in card.items()))
            player[zone] = cards
        view['players'].append(player)
    return view


def _player(state, seat):
    for player in state['players']:
        if player['s'] == seat:
            return player
    raise KeyError(seat)


def apply_op(state, op):
    """Aplica uma op ao estado (a pagina tem a mesma funcao em JavaScript)."""
    kind = op[0]
    if kind == 'life':
        _player(state, op[1])['life'] = op[2]
    elif kind == 'pl':
        player = _player(state, op[1])
        if op[3] is None:
            player.pop(op[2], None)
        else:
            player[op[2]] = copy.deepcopy(op[3])
    elif kind == 'add':
        zone = _player(state, op[1])[op[2]]
        index = op[4] if len(op) > 4 and isinstance(op[4], int) and 0 <= op[4] <= len(zone) else len(zone)
        zone.insert(index, dict(op[3]))
    elif kind == 'del':
        zone = _player(state, op[1])[op[2]]
        zone[:] = [card for card in zone if card.get('i') != op[3]]
    elif kind == 'card':
        zone = _player(state, op[1])[op[2]]
        for index, card in enumerate(zone):
            if card.get('i') == op[3].get('i'):
                zone[index] = dict(op[3])
    elif kind == 'ord':
        order = {card_id: index for index, card_id in enumerate(op[3])}
        _player(state, op[1])[op[2]].sort(key=lambda card: order.get(card.get('i'), len(order)))
    elif kind == 'tbl':
        state[op[1]] = copy.deepcopy(op[2])
    return state


def diff(old, new, hints=False):
    """As ops que levam o estado `old` ao estado `new`.

    hints: quando uma carta some e a mao (ou a biblioteca) do dono cresce, a op diz para onde
    ela foi, e o contrario para a carta que aparece. So o desfazer usa isso: ali a mesa volta
    a um estado que ja existiu. O acerto do fim do turno nao sugere movimento nenhum.
    """
    ops = []
    for key in TABLE_KEYS:
        if old.get(key) != new.get(key):
            ops.append(['tbl', key, copy.deepcopy(new.get(key))])
    before = {(player['s'], zone, card['i']) for player in old['players'] for zone in PUBLIC for card in player[zone]}
    after = {(player['s'], zone, card['i']) for player in new['players'] for zone in PUBLIC for card in player[zone]}
    ids_before = {item[2] for item in before}
    ids_after = {item[2] for item in after}
    for target in new['players']:
        seat = target['s']
        try:
            source = _player(old, seat)
        except KeyError:
            continue
        spare = {'hand': 0, 'lib': 0}
        if hints:
            spare = {key: (target.get(key) or 0) - (source.get(key) or 0) for key in spare}
        if source.get('life') != target.get('life'):
            ops.append(['life', seat, target.get('life')])
        for key in PLAYER_KEYS:
            if source.get(key) != target.get(key):
                ops.append(['pl', seat, key, copy.deepcopy(target.get(key))])
        for zone in PUBLIC:
            current = []
            wanted = [card['i'] for card in target[zone]]
            for card in source[zone]:
                if (seat, zone, card['i']) in after:
                    current.append(card['i'])
                    continue
                where = None
                if hints and card['i'] not in ids_after:
                    for key in ('hand', 'lib'):
                        if spare[key] > 0 and where is None:
                            spare[key] -= 1
                            where = [key, seat]
                ops.append(['del', seat, zone, card['i'], where])
            had = {card['i']: card for card in source[zone]}
            for index, card in enumerate(target[zone]):
                if (seat, zone, card['i']) in before:
                    if had[card['i']] != card:
                        ops.append(['card', seat, zone, dict(card)])
                    continue
                where = None
                if hints and card['i'] not in ids_before:
                    for key in ('hand', 'lib'):
                        if spare[key] < 0 and where is None:
                            spare[key] += 1
                            where = [key, seat]
                place = min(index, len(current))
                current.insert(place, card['i'])
                ops.append(['add', seat, zone, dict(card), place, where])
            if current != wanted:
                ops.append(['ord', seat, zone, wanted])
    return ops


# --------------------------------------------------------------------------------------
# O que cada linha do registro e (para o icone, o ritmo e os momentos da linha do tempo)
# --------------------------------------------------------------------------------------

def kind_of(action_type, data, text):
    data = data if isinstance(data, dict) else {}
    if action_type == 'zone_change':
        if data.get('mill'):
            return 'mill'
        if data.get('is_token'):
            return 'gone'
        source, target = data.get('from'), data.get('to')
        if source == 'library' and target == 'hand':
            return 'draw'
        if target == 'battlefield':
            return {'command': 'cast', 'hand': 'play', 'battlefield': 'move'}.get(source, 'back')
        if target == 'graveyard':
            return {'battlefield': 'die', 'hand': 'discard'}.get(source, 'move')
        return {'exile': 'exile', 'hand': 'bounce', 'library': 'tuck', 'command': 'tocmd'}.get(target, 'move')
    if action_type == 'life_change':
        return 'cmd' if 'commander' in data else 'life'
    if action_type == 'counter_change':
        return 'poison' if 'poison' in data else 'counter' if 'counter' in data else 'mark'
    if action_type == 'manual':
        for key, kind in (('undo', 'undo'), ('is_transformed', 'flip'), ('face_down', 'facedown'), ('title', 'title'),
                          ('attach', 'attach'), ('note', 'note'), ('daynight', 'daynight'), ('mana_pool', 'mana'),
                          ('respond', 'respond')):
            if key in data:
                return kind
        return 'shuffle' if (text or '').endswith(_SHUFFLED) else 'other'
    return {
        'draw': 'draw', 'tap': 'tap', 'untap': 'untap', 'untap_all': 'untap', 'phase_change': 'phase',
        'turn_change': 'turn', 'discard': 'discard', 'shuffle_into': 'shuffle', 'put_top': 'tuck',
        'put_bottom': 'tuck', 'create_token': 'token', 'concede': 'concede', 'attack': 'attack',
        'dice_roll': 'dice', 'reveal': 'reveal', 'scry': 'look', 'look_top': 'look', 'cast_spell': 'pay',
        'starting_player': 'first', 'game_start': 'start', 'game_end': 'end',
    }.get(action_type, 'other')


def _acts(item):
    """As acoes da mesa que podem ter escrito esta linha (None: nenhuma que o desfazer volte)."""
    kind, data, text = item['type'], item['data'], item['text'] or ''
    if kind in _BARRIER_TYPES or (kind == 'put_bottom' and 'mulligan' in data):
        return _BARRIER
    if kind == 'manual':
        if not data and text.endswith(_SHUFFLED):
            return _BARRIER
        for key, action in (('is_transformed', 'flip_card'), ('face_down', 'face_down'), ('title', 'set_title'),
                            ('attach', 'attach'), ('note', 'card_note'), ('daynight', 'set_daynight')):
            if key in data:
                return (action,)
        if data.get('resolve') == 'stay':   # MAGICA
            return ('resolve_spell',)
        if data.get('by_hand'):   # DUELO
            return ('bot_block', 'duel_hand')
        if 'goad' in data:
            return ('duel_goad',)
        return ('mana_pool',) if 'mana_pool' in data and 'emptied' not in data else None
    if kind == 'zone_change' and data.get('resolve'):   # MAGICA
        return ('resolve_spell',)
    if kind == 'zone_change':
        return ('mill',) if data.get('mill') else ('put_top', 'put_bottom') if 'from' not in data else ('move_card',)
    if kind == 'draw':
        return None if data.get('auto') else ('draw_card',)
    if kind == 'life_change':
        return ('commander_damage',) if 'commander' in data else ('change_life',)
    if kind == 'counter_change':
        if 'poison' in data:
            return ('poison',)
        if 'color' in data:
            return ('player_counter',)
        if 'named' in data:
            return ('named_counter',)
        return ('add_counter',) if data.get('add') else ('remove_counter',)
    if kind == 'phase_change':
        return ('go_to_phase',) if 'from' in data else ('next_phase',)
    if kind == 'create_token':
        return ('copy_object',) if 'copy_of' in data else ('create_token',)
    return {
        'tap': ('tap_card',), 'untap': ('tap_card',), 'untap_all': ('untap_all',),
        'turn_change': ('next_turn', 'next_phase'), 'put_top': ('put_top',), 'put_bottom': ('put_bottom',),
        'damage': ('bot_block', 'duel_ok', 'duel_block') if 'attacker' in data else None,   # DUELO
        'attack': ('declare_attack',), 'cast_spell': ('autopay_confirm',) if data.get('autopay') else None,
    }.get(kind)


def undo_plan(items):
    """{indice da linha "desfez a ultima jogada": indice do primeiro passo que ela desfaz}.

    Refaz, so com o registro, a pilha de desfazer da mesa: cada jogada que da para voltar
    entra, jogadas iguais do mesmo jogador em seguida se juntam, sorteio e embaralhamento
    esvaziam a pilha. A linha que nao encontra a jogada dela fica fora (vira so legenda).
    """
    stack, plan = [], {}
    for index, item in enumerate(items):
        data, who, at = item['data'], item['by'], item['entry'][2]
        if item['type'] == 'manual' and data.get('undo'):
            for position in range(len(stack) - 1, -1, -1):
                if stack[position]['by'] == who and data['undo'] in stack[position]['acts']:
                    plan[index] = stack[position]['start']
                    del stack[position:]
                    break
            continue
        acts = _acts(item)
        if acts == _BARRIER:
            del stack[:]
            continue
        if not acts:
            continue
        start, alone = index, False
        if acts == ('autopay_confirm',):
            # O pagamento escreve antes as linhas do que fez: as fontes viradas, a vida, a carta
            alone = True
            span = len(data.get('sources') or []) + (1 if data.get('life') else 0) + 1
            if index and items[index - 1]['type'] == 'manual' and 'is_transformed' in items[index - 1]['data']:
                span += 1
            start = max(0, index - span)
            while start < index and items[start]['by'] != who:
                start += 1
        elif acts[0] == 'bot_block':     # DUELO: a vida que mudou antes da linha do combate
            alone, start = True, max(0, index - int(data.get('lines') or 0))
        elif acts == ('declare_attack',) and index and items[index - 1]['by'] == who and \
                items[index - 1]['type'] == 'phase_change' and items[index - 1]['data'].get('to') == 'combat_attackers':
            start = index - 1
        while stack and stack[-1]['start'] >= start:
            stack.pop()
        top = stack[-1] if stack else None
        if top and not alone and not top['alone'] and top['by'] == who and top['acts'] == acts and at - top['at'] < MERGE_MS:
            top['at'] = at
            continue
        stack.append({'by': who, 'acts': acts, 'start': start, 'at': at, 'alone': alone})
        del stack[:-8]
    return plan


# --------------------------------------------------------------------------------------
# A reconstrucao
# --------------------------------------------------------------------------------------

class Context:
    """O que a reconstrucao sabe da partida alem do registro e dos retratos."""

    def __init__(self, seats, names, rows, by_name, commanders, life=40):
        self.life = life               # vida inicial do formato (20 no draft)
        self.seat_of_nick = {seat.player.nickname: seat.seat_position for seat in seats}
        self.seat_of_id = {seat.id: seat.seat_position for seat in seats}
        self.seats = [seat.seat_position for seat in seats]
        self.names = names              # id da carta -> nomes que o registro pode usar para ela
        self.rows = rows                # id da carta -> fileira pelo tipo ('c', 'e', 'l')
        self.by_name = by_name          # nome -> {assento do dono: id da carta}
        self.commanders = commanders    # {(assento do dono, id da carta)}
        self.tokens = {}                # nome da ficha -> como ela e nos retratos (tipo, poder, arte)
        self._next = 0

    def new_id(self):
        self._next += 1
        return 'z%d' % self._next

    def resolve(self, name, owner):
        """O id da carta com este nome nesta partida (de preferencia a do dono)."""
        if not name or name in MASKED:
            return None
        found = self.by_name.get(name)
        if not found:
            return None
        return found.get(owner, next(iter(found.values())))


def _identity(card):
    return {key: card[key] for key in ('c', 'k', 'tk', 'a', 'fd') if key in card}


def _same_card(one, other):
    return _identity(one) == _identity(other)


class Sim:
    def __init__(self, ctx, state):
        self.ctx = ctx
        self.state = state
        self.links = dict(state['attach'])     # anexos: carta -> carta em que esta
        self.memo = dict(state['notes'])       # anotacoes
        self.faces = {}                        # carta virada para baixo a vista de todos -> como era
        self.kept = {}                         # marcadores de carta que saiu do campo (voltam com ela)
        self.casts = {}                        # comandante -> vezes que saiu da zona de comando
        self.other = {}                        # assento -> nome do marcador livre
        for player in state['players']:
            if player.get('other_name'):
                self.other[player['s']] = player['other_name']
            for card in player['cmd']:
                if card.get('cc'):
                    self.casts[card['i']] = card['cc']
        self.target = None
        self.where_in_target = {}
        self.touched = set()
        self.ops = []
        self.turn_ops = []
        self.began_with = set()
        self.sure = True
        self.reached = None

    def clone(self):
        other = Sim(self.ctx, copy.deepcopy(self.state))
        other.links, other.memo, other.faces, other.kept, other.casts, other.other = copy.deepcopy(
            (self.links, self.memo, self.faces, self.kept, self.casts, self.other))
        return other

    # ---------------------------------------------------------------- apoio
    def emit(self, *op):
        op = list(op)
        apply_op(self.state, op)
        self.ops.append(op)

    def player(self, seat):
        return _player(self.state, seat)

    def names(self, card):
        if card.get('fd'):
            return (FACE_DOWN,)
        if 'tk' in card:
            return (card['tk'][0],)
        return self.ctx.names.get(card.get('c'), ())

    def row_of(self, card, asked=None):
        if asked in ROW_CODES:
            return ROW_CODES[asked]
        if card.get('fd'):
            return 'c'
        if 'tk' in card:
            kind = str(card['tk'][1] or '').lower()
            return 'c' if 'creature' in kind else 'l' if 'land' in kind else 'e'
        return self.ctx.rows.get(card.get('c'), 'e')

    def find(self, card_id):
        for player in self.state['players']:
            for zone in PUBLIC:
                for card in player[zone]:
                    if card['i'] == card_id:
                        return player['s'], zone, card
        return None

    def on_field(self):
        return {card['i'] for player in self.state['players'] for card in player['bf']}

    def in_target(self, card_id, zone='bf'):
        """A carta como esta no retrato do fim do turno (None se nao esta nessa zona)."""
        place = self.where_in_target.get(card_id)
        if place and place[1] == zone:
            return self.target_zone(place[0], zone)[place[2]]
        return None

    def target_zone(self, seat, zone):
        return _player(self.target, seat)[zone] if self.target else []

    def candidates(self, zone, actor, test):
        found = []
        for player in self.state['players']:
            for card in player[zone]:
                if actor is not None:
                    if zone == 'bf' and actor not in (player['s'], card.get('o', player['s'])):
                        continue
                    if zone != 'bf' and actor != player['s']:
                        continue
                if test(card):
                    found.append((player['s'], card))
        return found

    def pick(self, zone, actor, test, score=None):
        found = self.candidates(zone, actor, test)
        if not found and zone != 'bf':
            found = self.candidates(zone, None, test)
        if not found:
            return None
        if score:
            found.sort(key=lambda item: score(item[0], item[1]))
        return found[0]

    def named(self, name):
        return lambda card: name in self.names(card)

    def slot(self, seat, zone, card_id):
        """Onde a carta entra para a zona ficar na ordem do retrato."""
        place = self.where_in_target.get(card_id)
        cards = self.player(seat)[zone]
        if not place or place[:2] != (seat, zone):
            return len(cards)
        for index, other in enumerate(cards):
            there = self.where_in_target.get(other['i'])
            if there and there[:2] == (seat, zone) and there[2] > place[2]:
                return index
        return len(cards)

    def claim(self, seat, zone, test):
        """Uma carta do retrato que ainda nao esta na mesa reconstruida e serve para esta jogada."""
        present = None
        for index, entry in enumerate(self.target_zone(seat, zone)):
            if zone == 'bf':
                if present is None:
                    present = {card['i'] for player in self.state['players'] for where in PUBLIC for card in player[where]}
                if entry['i'] in present:
                    continue
            elif entry.get('i') is not None:
                continue
            if test(entry):
                return index, entry
        return None

    def leaving(self, card):
        """Entre cartas de mesmo nome no campo, qual sai: a que o retrato do fim do turno nao
        mostra no campo; senao a que esta diferente de como termina; por ultimo a que ja esta
        igual ao retrato (e, dessas, a que nao tem nada de seu: nem virada, nem marcador)."""
        end = self.in_target(card['i'])
        if end is None:
            return 0
        if end != card:
            return 1
        return 3 if card.get('t') or card.get('n') else 2

    def claim_field(self, seat, test):
        """Carta do retrato que entra no campo deste jogador (ou, se ela termina o turno no
        campo de outro, a de la: e a mesma carta, que ainda vai mudar de dono)."""
        found = self.claim(seat, 'bf', test)
        if not found:
            found = next((hit for hit in (self.claim(other, 'bf', test) for other in self.ctx.seats
                                          if other != seat) if hit), None)
        return found

    def bind(self, seat, zone, index, card_id):
        self.target_zone(seat, zone)[index]['i'] = card_id
        self.where_in_target[card_id] = (seat, zone, index)

    def unbind(self, card_id):
        place = self.where_in_target.get(card_id)
        if place and place[1] != 'bf':
            self.target_zone(place[0], place[1])[place[2]]['i'] = None
            del self.where_in_target[card_id]

    def count(self, seat, key, delta):
        if delta:
            self.touched.add((seat, key))
            self.emit('pl', seat, key, (self.player(seat).get(key) or 0) + delta)

    def change(self, seat, zone, card, **changes):
        new = dict(card)
        for key, value in changes.items():
            if value in (None, 0, False, {}):
                new.pop(key, None)
            else:
                new[key] = value
        if new != card:
            self.emit('card', seat, zone, new)
        return new

    def left_field(self, card):
        """A carta saiu do campo: anexos e anotacao dela acabam, os marcadores ficam guardados."""
        card_id = card['i']
        self.links = {child: host for child, host in self.links.items() if card_id not in (child, host)}
        self.memo.pop(card_id, None)
        self.faces.pop(card_id, None)
        if card.get('n'):
            self.kept[card_id] = dict(card['n'])

    def sync_table(self):
        field = self.on_field()
        attach = {child: host for child, host in self.links.items() if child in field and host in field}
        if attach != self.state['attach']:
            self.emit('tbl', 'attach', attach)
        notes = {card_id: text for card_id, text in self.memo.items() if card_id in field}
        if notes != self.state['notes']:
            self.emit('tbl', 'notes', notes)

    def is_commander(self, card, owner):
        return not card.get('k') and card.get('c') is not None and (owner, card['c']) in self.ctx.commanders

    # ---------------------------------------------------------------- turno
    def begin(self, frame):
        """Comeca um turno. frame: o retrato do fim dele (None se nao foi gravado)."""
        self.target = state_of(frame) if frame else None
        self.where_in_target = {}
        self.touched = set()
        self.turn_ops = []
        self.began_with = {card['i'] for player in self.state['players'] for zone in PUBLIC for card in player[zone]}
        if not self.target:
            return
        for player in self.target['players']:
            seat = player['s']
            for index, card in enumerate(player['bf']):
                self.where_in_target[card['i']] = (seat, 'bf', index)
            for zone in OFF_FIELD:
                for card in player[zone]:
                    card['i'] = None
                try:
                    mine = self.player(seat)[zone]
                except KeyError:
                    continue
                self._bind_rest(seat, zone, mine)

    def _bind_rest(self, seat, zone, cards):
        for card in cards:
            if card['i'] in self.where_in_target:
                continue
            found = self.claim(seat, zone, lambda entry: _same_card(entry, card))
            if found:
                self.bind(seat, zone, found[0], card['i'])

    def finish(self):
        """Fim do turno: (acerto, retrato com os ids). A mesa passa a ser o retrato."""
        if not self.target:
            return [], None
        for player in self.target['players']:
            seat = player['s']
            for zone in OFF_FIELD:
                try:
                    self._bind_rest(seat, zone, self.player(seat)[zone])
                except KeyError:
                    pass
                for card in player[zone]:
                    if card['i'] is None:
                        card['i'] = self.ctx.new_id()
        self.settle_twins()
        fix = diff(self.state, self.target)
        self.reached = self.state            # ate onde a reconstrucao chegou, antes do acerto
        self.state = self.target
        self.target = None
        field = self.on_field()
        self.links = dict(self.state['attach'])
        self.memo = dict(self.state['notes'])
        self.faces = {card_id: card for card_id, card in self.faces.items() if card_id in field}
        for player in self.state['players']:
            if player.get('other_name'):
                self.other[player['s']] = player['other_name']
            for card in player['cmd']:
                if card.get('cc'):
                    self.casts[card['i']] = card['cc']
        return fix, self.state

    def settle_twins(self):
        """Cartas iguais que entraram no campo neste turno (tres fichas de mesmo nome, duas
        copias da mesma carta): o registro nao diz qual e qual, entao o id de cada uma so e
        decidido aqui, do jeito que fecha com o retrato. Troca os ids nas ops ja feitas."""
        rename = {}
        for player in self.target['players']:
            seat = player['s']
            mine = [card for card in self.player(seat)['bf'] if card['i'] not in self.began_with]
            if not mine:
                continue
            present = {card['i'] for card in self.player(seat)['bf']}
            ends = [card for card in player['bf'] if card['i'] not in self.began_with
                    and (card['i'] not in present or any(card['i'] == own['i'] for own in mine))]
            groups = {}
            for card in mine:
                groups.setdefault(repr(sorted(_identity(card).items())), ([], []))[0].append(card)
            for card in ends:
                key = repr(sorted(_identity(card).items()))
                if key in groups:
                    groups[key][1].append(card)
            for cards, wanted in groups.values():
                if len(cards) < 2 and not any(str(card['i']).startswith('z') for card in cards):
                    continue
                free = list(wanted)
                moved = []
                for card in cards:      # primeiro quem ja esta igual ao retrato
                    twin = next((end for end in free if end == card), None)
                    if twin is not None:
                        free.remove(twin)
                    else:
                        moved.append(card)
                for card in moved:      # depois o resto: o igual a menos do id, senao o que sobrar
                    rest = {key: value for key, value in card.items() if key != 'i'}
                    twin = next((end for end in free if {k: v for k, v in end.items() if k != 'i'} == rest), None)
                    if twin is None:
                        twin = next((end for end in free if end['i'] == card['i']), free[0] if free else None)
                    if twin is not None:
                        free.remove(twin)
                        if twin['i'] != card['i']:
                            rename[card['i']] = twin['i']
        if not rename:
            return
        # Um id so muda para outro que fique livre: ou ninguem o usa, ou quem o usa tambem muda
        used = {card['i'] for player in self.state['players'] for zone in PUBLIC for card in player[zone]}
        rename = {old: new for old, new in rename.items() if new not in used or new in rename}
        if len(set(rename.values())) != len(rename):
            return

        def swap(card_id):
            return rename.get(card_id, card_id)
        for ops in self.turn_ops:
            for op in ops:
                if op[0] in ('add', 'card'):
                    op[3]['i'] = swap(op[3]['i'])
                    if op[0] == 'add' and len(op) > 5 and op[5] and op[5][0] == 'was':
                        op[5][1] = swap(op[5][1])
                elif op[0] == 'del':
                    op[3] = swap(op[3])
                elif op[0] == 'ord':
                    op[3] = [swap(card_id) for card_id in op[3]]
                elif op[0] == 'fx':
                    op[4] = [swap(card_id) for card_id in op[4]]
        for player in self.state['players']:
            for zone in PUBLIC:
                for card in player[zone]:
                    card['i'] = swap(card['i'])

    def snapshot(self):
        bound = [[card.get('i') for card in player[zone]] for player in self.target['players'] for zone in OFF_FIELD] \
            if self.target else None
        return copy.deepcopy((self.state, self.links, self.memo, self.faces, self.kept, self.casts, self.other,
                              bound, self.where_in_target))

    def restore(self, snap):
        """Volta a mesa a um ponto guardado; devolve as ops que levam ate la."""
        state, links, memo, faces, kept, casts, other, bound, where = copy.deepcopy(snap)
        ops = diff(self.state, state, hints=True)
        self.turn_ops.append(ops)
        self.state, self.links, self.memo, self.faces, self.kept, self.casts, self.other = \
            state, links, memo, faces, kept, casts, other
        if self.target and bound is not None:
            lists = iter(bound)
            for player in self.target['players']:
                for zone in OFF_FIELD:
                    for card, card_id in zip(player[zone], next(lists)):
                        card['i'] = card_id
            self.where_in_target = where
        return ops

    # ---------------------------------------------------------------- uma linha do registro
    def step(self, item):
        """As ops de uma linha do registro e se ela foi reconstruida com certeza."""
        self.ops, self.sure = [], True
        self.turn_ops.append(self.ops)
        data, text = item['data'], item['text'] or ''
        actor = self.ctx.seat_of_id.get(item['by'])
        handler = getattr(self, 'on_' + item['type'], None)
        if handler:
            try:
                handler(actor, data, text)
                self.sync_table()
            except (KeyError, IndexError, TypeError, ValueError, AttributeError):
                # Linha fora do esperado (registro antigo, outra versao): fica so a legenda
                self.sure = False
        return self.ops, self.sure

    def seat(self, nickname):
        return self.ctx.seat_of_nick.get(nickname)

    def set_life(self, seat, old, new):
        self.touched.add((seat, 'life'))
        self.emit('life', seat, new)
        player = self.player(seat)
        if new <= 0 and player.get('alive'):
            self.emit('pl', seat, 'alive', False)
        elif old <= 0 < new and not player.get('alive'):
            self.emit('pl', seat, 'alive', True)

    def on_life_change(self, actor, data, text):
        seat = self.seat(data.get('target'))
        if seat is None:
            self.sure = False
            return
        if 'commander' not in data:
            self.set_life(seat, int(data['old']), int(data['new']))
            return
        old, new, name = int(data['old']), int(data['new']), data['commander']
        damage = [list(entry) for entry in self.state['cmd']]
        entry = next((e for e in damage if e[0] == seat and e[3] == old and name in self.ctx.names.get(e[2], ())), None)
        if entry is None:
            taken = {(e[1], e[2]) for e in damage if e[0] == seat}
            options = sorted(((owner, card) for owner, card in self.ctx.commanders
                              if name in self.ctx.names.get(card, ()) and (owner, card) not in taken),
                             key=lambda option: (option[0] != actor, option[0]))
            if not options:
                self.sure = False
            else:
                entry = [seat, options[0][0], options[0][1], 0]
                damage.append(entry)
        if entry is not None:
            entry[3] = new
            self.emit('tbl', 'cmd', _cmd_sorted(e for e in damage if e[3] > 0))
        life = _CMD_LIFE.search(text)
        if life:
            self.set_life(seat, int(life.group(1)), int(life.group(2)))

    def on_concede(self, actor, data, text):
        if actor is not None and self.player(actor).get('alive'):
            self.emit('pl', actor, 'alive', False)

    def on_counter_change(self, actor, data, text):
        if 'poison' in data:
            self.emit('pl', self.seat(data['target']), 'poison', int(data['poison']))
        elif 'color' in data:
            self._marks(self.seat(data['target']), 'marks', data['color'], int(data['new']))
        elif 'named' in data:
            seat = self.seat(data['target'])
            if 'new' not in data:
                name = text.split(' chamou o marcador livre de ', 1)
                if len(name) == 2:
                    self.other[seat] = name[1][:16]
            else:
                self._marks(seat, 'named', data['named'], int(data['new']))
            has = (self.player(seat).get('named') or {}).get('other') and self.other.get(seat)
            if (has or None) != self.player(seat).get('other_name'):
                self.emit('pl', seat, 'other_name', has or None)
        elif 'counter' in data:
            self._card_counter(actor, data['card'], str(data['counter'])[:40], 1 if data.get('add') else -1)

    def _marks(self, seat, key, name, value):
        marks = dict(self.player(seat).get(key) or {})
        if value > 0:
            marks[str(name)[:40]] = value
        else:
            marks.pop(str(name)[:40], None)
        self.emit('pl', seat, key, marks or None)

    def _card_counter(self, actor, name, counter, delta):
        def score(seat, card):
            have = (card.get('n') or {}).get(counter, 0)
            end = self.in_target(card['i'])
            want = (end.get('n') or {}).get(counter, 0) if end else have
            return 0 if (want - have) * delta > 0 else 1

        def test(card):
            return name in self.names(card) and (delta > 0 or (card.get('n') or {}).get(counter, 0) > 0)
        found = self.pick('bf', actor, test, score)
        if not found:
            self.sure = False
            return
        seat, card = found
        marks = dict(card.get('n') or {})
        marks[counter] = max(0, marks.get(counter, 0) + delta)
        if not marks[counter]:
            del marks[counter]
        self.change(seat, 'bf', card, n=marks)

    def on_tap(self, actor, data, text, want=True):
        def score(seat, card):
            end = self.in_target(card['i'])
            return 0 if end is not None and bool(end.get('t')) == want else 1 if end is None else 2
        found = self.pick('bf', actor, lambda card: data['card'] in self.names(card) and bool(card.get('t')) != want, score)
        if not found:
            self.sure = False
            return
        self.change(found[0], 'bf', found[1], t=1 if want else None)

    def on_untap(self, actor, data, text):
        self.on_tap(actor, data, text, want=False)

    def untap_all(self, seat, held=()):
        for card in list(self.player(seat)['bf']):
            if card.get('t') and card.get('i') not in held:
                self.change(seat, 'bf', card, t=None)

    def on_untap_all(self, actor, data, text):
        self.untap_all(actor)

    def on_turn_change(self, actor, data, text):
        seat = next((s for nick, s in self.ctx.seat_of_nick.items() if text.endswith(' - ' + nick)), None)
        if seat is None:
            self.sure = False
            return
        if self.state['active'] != seat:
            self.emit('tbl', 'active', seat)
        if self.state['phase'] != 'untap':
            self.emit('tbl', 'phase', 'untap')
        self.untap_all(seat, data.get('held') or ())

    def on_starting_player(self, actor, data, text):
        if isinstance(data.get('seat'), int) and data['seat'] in self.ctx.seats and self.state['active'] != data['seat']:
            self.emit('tbl', 'active', data['seat'])

    def on_phase_change(self, actor, data, text):
        phase = data.get('to')
        if phase not in PHASES:
            now = self.state.get('phase')
            phase = PHASES[PHASES.index(now) + 1] if now in PHASES[:-1] else None
        if phase and phase != self.state.get('phase'):
            self.emit('tbl', 'phase', phase)

    def on_attack(self, actor, data, text):
        """Ataque declarado: nada muda de lugar, mas a pagina mostra quem foi para cima de quem."""
        target = self.ctx.seat_of_nick.get(data.get('defender'))
        if actor is None or target is None:
            return
        chosen = []
        for name in data.get('attackers') or []:
            found = next((card['i'] for card in self.player(actor)['bf']
                          if card['i'] not in chosen and name in self.names(card)), None)
            if found is not None:
                chosen.append(found)
        self.ops.append(['fx', 'attack', actor, target, chosen])

    def on_draw(self, actor, data, text):
        # O nome da carta comprada esta no registro, mas e so de quem comprou: nao e lido
        self.count(actor, 'lib', -1)
        self.count(actor, 'hand', 1)

    def on_discard(self, actor, data, text):
        names = list(data.get('cards') or [])
        self.count(actor, 'hand', -len(names))
        for name in names:
            self.arrive(actor, 'gy', name, ['hand', actor])

    def on_shuffle_into(self, actor, data, text):
        if 'mulligan' in data:
            player = self.player(actor)
            total = (player.get('hand') or 0) + (player.get('lib') or 0)
            hand = min(7, total) if total >= 0 else player.get('hand') or 0
            self.count(actor, 'lib', total - hand - (player.get('lib') or 0))
            self.count(actor, 'hand', hand - (player.get('hand') or 0))
        elif 'zone' in data:
            amount = int(data.get('count') or 0)
            if data['zone'] == 'hand':
                self.count(actor, 'hand', -amount)
            elif data['zone'] in ZONES:
                zone = ZONES[data['zone']]
                for card in list(self.player(actor)[zone]):
                    self.unbind(card['i'])
                    self.emit('del', actor, zone, card['i'], ['lib', actor])
            self.count(actor, 'lib', amount)
        else:
            self.to_library(actor, data)

    def on_put_top(self, actor, data, text):
        self.to_library(actor, data)

    def on_put_bottom(self, actor, data, text):
        if 'mulligan' in data:
            amount = int(data.get('count') or 0)
            self.count(actor, 'hand', -amount)
            self.count(actor, 'lib', amount)
        else:
            self.to_library(actor, data)

    def to_library(self, actor, data):
        source = data.get('from')
        if source == 'hand':
            self.count(actor, 'hand', -1)
            self.count(actor, 'lib', 1)
        elif source in ZONES:
            self.move(actor, {'card': data.get('card'), 'from': source, 'to': 'library'}, '')
        elif source != 'library':
            self.sure = False

    def on_create_token(self, actor, data, text):
        amount = max(1, min(50, int(data.get('count') or 1)))
        name = data.get('token_name') or 'Ficha'
        model = None
        if data.get('copy_of'):
            wanted = short_id(data['copy_of'])
            source = self.find(wanted)
            origin = source[2] if source else self.in_target(wanted)
            if origin is None:
                # A copiada e uma de varias iguais que entraram neste turno: o registro nao diz qual
                # delas ficou com qual id, mas o nome basta para saber como e a copia
                origin = next((card for seat in [actor] + [s for s in self.ctx.seats if s != actor]
                               for card in self.player(seat)['bf']
                               if 'c' in card and not card.get('fd') and name in self.names(card)), None)
            if origin and not origin.get('fd'):
                model = dict(_identity(origin), r=origin.get('r') or 'c')
                if 'c' in model:
                    model['k'] = 1
                    if origin.get('x'):
                        model['x'] = 1
        for _ in range(amount):
            if model:
                found = self.claim(actor, 'bf', lambda entry: _same_card(entry, model))
            else:
                found = self.claim(actor, 'bf', lambda entry: 'tk' in entry and entry['tk'][0] == name)
            if found:
                card = dict(_identity(found[1]), i=found[1]['i'], r=found[1].get('r') or 'c')
                if found[1].get('x'):
                    card['x'] = 1
            elif model:
                card = dict(model, i=self.ctx.new_id())
            elif data.get('copy_of'):
                self.sure = False
                return
            else:
                # Nao chega ao fim do turno no campo: vale o que outro retrato mostra dessa ficha
                card = dict(self.ctx.tokens.get(name) or {'tk': [name, '', '', '', '']}, i=self.ctx.new_id())
                card['r'] = self.row_of(card)
            self.emit('add', actor, 'bf', card, self.slot(actor, 'bf', card['i']), ['new', actor])

    def on_manual(self, actor, data, text):
        if 'is_transformed' in data:
            want = bool(data['is_transformed'])

            def score(seat, card):
                end = self.in_target(card['i'])
                return 0 if end is not None and bool(end.get('x')) == want else 1
            for zone in PUBLIC:
                found = self.pick(zone, actor, lambda card: data['card'] in self.names(card) and 'c' in card
                                  and bool(card.get('x')) != want, score if zone == 'bf' else None)
                if found:
                    self.change(found[0], zone, found[1], x=1 if want else None)
                    return
            self.sure = False
        elif 'face_down' in data:
            self.face(actor, bool(data['face_down']), text)
        elif 'title' in data:
            titles = dict(self.state['titles'])
            if isinstance(data.get('seat'), int):
                titles[data['title']] = data['seat']
            else:
                titles.pop(data['title'], None)
            if titles != self.state['titles']:
                self.emit('tbl', 'titles', titles)
        elif 'daynight' in data:
            value = data['daynight'] if data['daynight'] in ('day', 'night') else None
            if value != self.state['daynight']:
                self.emit('tbl', 'daynight', value)
        elif 'attach' in data:
            child = short_id(data['attach'])
            if data.get('to'):
                self.links[child] = short_id(data['to'])
            else:
                self.links.pop(child, None)
        elif 'note' in data:
            card_id = short_id(data['note'])
            found = self.find(card_id)
            if ' apagou a anotação de ' in text:
                self.memo.pop(card_id, None)
                return
            note = None
            for name in (self.names(found[2]) if found else ()):
                head = ' anotou em %s: ' % name
                if head in text:
                    note = text.split(head, 1)[1]
                    break
            if note is None and ' anotou em ' in text and ': ' in text.split(' anotou em ', 1)[1]:
                note = text.split(' anotou em ', 1)[1].split(': ', 1)[1]
            if note:
                self.memo[card_id] = note[:120]
            else:
                self.sure = False

    def face(self, actor, down, text):
        if down:
            # O registro nao diz qual carta foi virada: so vale quando o retrato mostra qual
            def test(card):
                end = self.in_target(card['i'])
                return not card.get('fd') and end is not None and end.get('fd')
            found = self.pick('bf', actor, test)
            if not found:
                self.sure = False
                return
            seat, card = found
            self.faces[card['i']] = dict(card)
            hidden = {key: card[key] for key in ('i', 'r', 't', 'n') if key in card}
            hidden['fd'] = 1
            self.emit('card', seat, 'bf', hidden)
            return
        name = text.split(' mostrou a face de ', 1)[1] if ' mostrou a face de ' in text else ''

        def score(seat, card):
            known = self.faces.get(card['i'])
            end = self.in_target(card['i'])
            if known and name in self.names(known):
                return 0
            return 0 if end is not None and not end.get('fd') and name in self.names(end) else 1
        options = self.candidates('bf', actor, lambda card: card.get('fd'))
        options.sort(key=lambda item: score(item[0], item[1]))
        if not options or (len(options) > 1 and score(*options[0]) == 1):
            self.sure = False
            return
        seat, card = options[0]
        owner = seat
        known = self.faces.pop(card['i'], None)
        end = self.in_target(card['i'])
        if known and name in self.names(known):
            face = dict(_identity(known))
            owner = known.get('o', seat)
        elif end is not None and not end.get('fd') and name in self.names(end):
            face = dict(_identity(end))
            owner = end.get('o', seat)
        else:
            found = self.ctx.resolve(name, seat)
            if found is None:
                self.sure = False
                return
            face = {'c': found}
        shown = {key: card[key] for key in ('i', 'r', 't', 'n') if key in card}
        shown.update(face)
        if self.is_commander(shown, owner):
            shown['m'] = 1
        if owner != seat:
            shown['o'] = owner
        self.emit('card', seat, 'bf', shown)

    def on_zone_change(self, actor, data, text):
        if data.get('mill'):
            names = list(data.get('cards') or [])
            self.count(actor, 'lib', -len(names))
            for name in names:
                self.arrive(actor, 'gy', name, ['lib', actor])
        elif data.get('is_token'):
            found = self.pick('bf', actor, lambda card: ('tk' in card or card.get('k')) and data['card'] in self.names(card),
                              lambda seat, card: self.leaving(card))
            if not found:
                self.sure = False
                return
            self.left_field(found[1])
            self.emit('del', found[0], 'bf', found[1]['i'], ['gone', found[0]])
        else:
            self.move(actor, data, text)

    def arrive(self, seat, zone, name, source):
        """Carta que chega de uma zona escondida a uma zona que todos veem, fora do campo."""
        found = self.claim(seat, zone, lambda entry: name in self.names(entry))
        if found:
            card = dict(_identity(found[1]), i=self.ctx.new_id())
            if found[1].get('cc'):
                card['cc'] = found[1]['cc']
            self.bind(seat, zone, found[0], card['i'])
        else:
            card_id = self.ctx.resolve(name, seat)
            if name == FACE_DOWN and zone == 'ex':   # HIDEAWAY: escondida no exilio, so o verso
                card = {'i': self.ctx.new_id(), 'fd': 1}
            elif card_id is None:
                self.sure = False
                return None
            else:
                card = {'i': self.ctx.new_id(), 'c': card_id}
        self.emit('add', seat, zone, card, self.slot(seat, zone, card['i']), source)
        return card

    def move(self, actor, data, text):
        name, source, target = data.get('card') or '', data.get('from'), data.get('to')
        asked_seat = data.get('target_seat') if data.get('target_seat') in self.ctx.seats else None
        was_down = '(estava virada para baixo)' in text
        enters_down = name == FACE_DOWN and source != 'battlefield' and target == 'battlefield'
        if actor is None:
            self.sure = False
            return
        card, from_seat, hint = None, actor, None
        if source == 'exile' and data.get('hideaway') and target == 'battlefield':
            # HIDEAWAY: a escondida foi jogada: o verso do exilio passa a ter nome
            card_id = self.ctx.resolve(name, actor)
            found = self.pick('ex', actor, lambda c: bool(c.get('fd'))) if card_id is not None else None
            if found:
                shown = {'i': found[1]['i'], 'c': card_id}
                self.emit('card', found[0], 'ex', shown)
        if source in ZONES and not enters_down:
            zone = ZONES[source]
            test = (lambda c: bool(c.get('fd'))) if (was_down or name == FACE_DOWN) and zone == 'bf' else self.named(name)

            def score(seat, option):
                # Entre cartas de mesmo nome, a que o retrato do fim do turno mostra no destino
                end = self.where_in_target.get(option['i'])
                if target == 'battlefield':
                    return 0 if end and end[1] == 'bf' and (asked_seat is None or end[0] == asked_seat) else 1
                if zone == 'bf':
                    return self.leaving(option)
                return 1 if end and end[1] == zone else 0
            found = self.pick(zone, actor, test, score)
            if found:
                from_seat, card = found
            else:
                self.sure = False
        elif source in COUNTS:
            self.count(actor, COUNTS[source], -1)
            hint = [COUNTS[source], actor]
        else:
            self.sure = False
        owner = card.get('o', from_seat) if card else actor
        if target in COUNTS or target not in ZONES:
            to_seat = asked_seat if asked_seat is not None else owner
            if card:
                if source == 'battlefield':
                    self.left_field(card)
                self.unbind(card['i'])
                self.emit('del', from_seat, ZONES[source], card['i'], [COUNTS.get(target, 'gone'), to_seat])
            if target in COUNTS:
                self.count(to_seat, COUNTS[target], 1)
            return
        zone = ZONES[target]
        if asked_seat is not None:
            to_seat = asked_seat
        elif zone == 'bf':
            to_seat = from_seat if card else actor
        else:
            to_seat = owner
        if card is None:
            if zone != 'bf':
                self.arrive(to_seat, zone, name, hint)
                return
            # Vem da mao ou da biblioteca: e uma carta de verdade, nunca a ficha de copia de mesmo nome
            found = self.claim_field(to_seat, (lambda e: bool(e.get('fd'))) if enters_down
                                     else (lambda e: 'k' not in e and 'tk' not in e and name in self.names(e)))
            if found:
                new = dict(_identity(found[1]), i=found[1]['i'], r=found[1].get('r') or 'c')
                for key in ('m', 'o'):
                    if key in found[1]:
                        new[key] = found[1][key]
            elif enters_down:
                new = {'i': self.ctx.new_id(), 'r': self.row_of({'fd': 1}, data.get('row')), 'fd': 1}
            else:
                card_id = self.ctx.resolve(name, actor)
                if card_id is None:
                    self.sure = False
                    return
                new = {'i': self.ctx.new_id(), 'c': card_id}
                new['r'] = self.row_of(new, data.get('row'))
                if self.is_commander(new, actor):
                    new['m'] = 1
                if to_seat != actor:
                    new['o'] = actor
            self.emit('add', to_seat, 'bf', new, self.slot(to_seat, 'bf', new['i']), hint)
            return
        # carta que todos ja viam: muda de zona (ou de dono do campo) com o mesmo id
        old_zone = ZONES[source]
        was = None
        if zone == 'bf':
            new = dict(card)
            new.pop('t', None)
            new.pop('cc', None)
            if old_zone != 'bf':
                end = self.in_target(card['i'])
                if end is None and self.target:
                    # Fora do campo o id e so da reconstrucao; no campo vale o do retrato
                    found = self.claim_field(to_seat, lambda entry: _same_card(entry, card))
                    if found:
                        end, was = found[1], ['was', card['i']]
                        new['i'] = end['i']
                new['r'] = end['r'] if end is not None and data.get('row') not in ROW_CODES else self.row_of(new, data.get('row'))
                if self.kept.get(card['i']):
                    new['n'] = self.kept.pop(card['i'])
                if self.is_commander(new, owner):
                    new['m'] = 1
                if old_zone == 'cmd':
                    self.casts[new['i']] = (card.get('cc') or self.casts.get(card['i'], 0)) + 1
            elif data.get('row') in ROW_CODES:
                new['r'] = ROW_CODES[data['row']]
            if owner != to_seat:
                new['o'] = owner
            else:
                new.pop('o', None)
        else:
            if card.get('fd'):
                known = self.faces.get(card['i'])
                card_id = known.get('c') if known and name in self.names(known) else self.ctx.resolve(name, owner)
                face = _identity(known) if known and name in self.names(known) else {'c': card_id} if card_id else None
                if face is None:
                    self.sure = False
                    face = {'fd': 1}
            else:
                face = _identity(card)
            new = dict(face, i=card['i'])
            if zone == 'cmd' and self.is_commander(new, owner) and self.casts.get(card['i']):
                new['cc'] = self.casts[card['i']]
        if old_zone == 'bf' and zone != 'bf':
            self.left_field(card)
        if old_zone != 'bf':
            self.unbind(card['i'])
        if zone != 'bf':
            found = self.claim(to_seat, zone, lambda entry: _same_card(entry, new))
            if found:
                if found[1].get('cc'):
                    new['cc'] = found[1]['cc']
                self.bind(to_seat, zone, found[0], new['i'])
        self.emit('del', from_seat, old_zone, card['i'], None)
        self.emit('add', to_seat, zone, new, self.slot(to_seat, zone, new['i']), was)


# --------------------------------------------------------------------------------------
# A partida inteira
# --------------------------------------------------------------------------------------

def blank_state(ctx, seats, commanders):
    """A mesa antes de qualquer jogada, ate onde da para saber sem retrato."""
    players = []
    for seat in seats:
        number = seat.seat_position
        players.append({
            's': number, 'life': ctx.life, 'poison': 0, 'alive': True, 'hand': 7, 'lib': 0, 'bf': [], 'gy': [], 'ex': [],
            'cmd': [{'i': ctx.new_id(), 'c': card} for owner, card in sorted(commanders) if owner == number],
        })
    return {'active': None, 'phase': 'main1', 'players': players, 'attach': {}, 'notes': {}, 'titles': {},
            'daynight': None, 'cmd': []}


def _pristine(card):
    """Carta que ja estava na mesa sem o registro dizer como: entra como chegou, sem o que as jogadas fazem."""
    return {key: value for key, value in card.items() if key not in ('t', 'n', 'x')}


def _run_turn(sim, items, first, frame, plan):
    """Passa as linhas de um turno pela reconstrucao: ([(ops, certeza)], acerto, retrato com ids)."""
    sim.begin(frame)
    snaps = {index: None for index in plan.values()}
    steps = []
    for offset, item in enumerate(items):
        index = first + offset
        if index in snaps:
            snaps[index] = sim.snapshot()
        if index in plan:
            snap = snaps.get(plan[index])
            steps.append((sim.restore(snap), True) if snap is not None else ([], False))
            continue
        steps.append(sim.step(item))
    fix, end = sim.finish()
    return steps, fix, end


def _settle_start(sim, items, first, frame, plan):
    """Mesa de partida de um turno que nao tem o retrato do turno anterior.

    O turno e reconstruido de teste a partir do que se sabe; o que o retrato do fim mostra e
    nenhuma jogada explica ja estava na mesa quando o turno comecou (a carta entra sem virar
    nem marcador: isso as jogadas do turno dizem), e as contagens de mao e de biblioteca sao
    as que fecham a conta. Duas voltas: a segunda ja ve as cartas que a primeira achou.
    """
    start = sim.state
    for attempt in (1, 2):
        trial = sim.clone()
        _steps, residue, end = _run_turn(trial, items, first, frame, plan)
        if not residue:
            break
        for op in residue:
            kind = op[0]
            if kind == 'tbl':
                if attempt == 2:
                    start[op[1]] = copy.deepcopy(op[2])
                continue
            try:
                player, reached = _player(start, op[1]), _player(trial.reached, op[1])
            except KeyError:
                continue
            if kind == 'life':
                if (op[1], 'life') not in trial.touched:
                    player['life'] = op[2]
            elif kind == 'pl' and op[2] in ('hand', 'lib'):
                player[op[2]] = (player.get(op[2]) or 0) + (op[3] or 0) - (reached.get(op[2]) or 0)
            elif kind == 'pl':
                if attempt == 2 and op[3] is None:
                    player.pop(op[2], None)
                elif attempt == 2:
                    player[op[2]] = copy.deepcopy(op[3])
            elif kind == 'add':
                if not any(card['i'] == op[3]['i'] for zone in PUBLIC for card in player[zone]):
                    player[op[2]].append(_pristine(op[3]) if op[2] == 'bf' else dict(op[3]))
            elif kind == 'del':
                player[op[2]][:] = [card for card in player[op[2]] if card['i'] != op[3]]
            elif kind == 'card' and op[2] != 'bf':
                for index, card in enumerate(player[op[2]]):
                    if card['i'] == op[3]['i']:
                        player[op[2]][index] = dict(op[3])
        for player in start['players']:
            for zone in PUBLIC:
                try:
                    order = {card['i']: index for index, card in enumerate(_player(end, player['s'])[zone])}
                except KeyError:
                    continue
                player[zone].sort(key=lambda card: order.get(card['i'], len(order)))
        sim.links, sim.memo = dict(start['attach']), dict(start['notes'])
    return start


def build_steps(ctx, seats, turns, plan, items_by_turn):
    """Reconstroi a partida. Em cada turno com retrato preenche as ops de cada jogada
    (entry[5]), turn['fix'] (o acerto), turn['frame'] com os ids das cartas e, quando o
    turno anterior nao tem retrato, turn['start'] (a mesa de onde o turno parte).

    Devolve [(numero do turno, jogadas sem certeza, tamanho do acerto)], para conferencia.
    """
    report = []
    for turn in turns:
        for player in (turn['frame'] or {}).get('players') or []:
            for zone in PUBLIC:
                for card in player.get(zone) or []:
                    if 'tk' in card and not card.get('fd'):
                        ctx.tokens.setdefault(card['tk'][0], {key: card[key] for key in ('tk', 'a') if key in card})
    sim = Sim(ctx, blank_state(ctx, seats, ctx.commanders))
    known = False           # a mesa de partida do proximo turno e um retrato gravado
    first = 0
    for turn in turns:
        items = items_by_turn.get(turn['n'], [])
        frame = turn['frame']
        if not frame:
            if not turn.get('live'):
                _run_turn(sim, items, first, None, plan)
            known = False
            first += len(items)
            continue
        if not known:
            _settle_start(sim, items, first, frame, plan)
            turn['start'] = public_view(sim.state)
        steps, fix, end = _run_turn(sim, items, first, frame, plan)
        unsure = 0
        for item, (ops, sure) in zip(items, steps):
            item['entry'][5] = ops
            unsure += 0 if sure else 1
        turn['fix'] = fix
        shown = public_view(end)
        turn['frame'] = dict(frame, players=shown['players'])
        if shown['cmd']:
            turn['frame']['cmd'] = shown['cmd']
        report.append((turn['n'], unsure, len(fix)))
        known = True
        first += len(items)
    return report


def public_names(items):
    """Os nomes de carta que o registro mostrou a mesa inteira (nunca o da carta comprada)."""
    names = set()
    for item in items:
        kind, data, text = item['type'], item['data'], item['text'] or ''
        if kind in ('zone_change', 'tap', 'untap', 'counter_change', 'shuffle_into', 'put_top', 'put_bottom'):
            names.add(data.get('card'))
            if kind == 'zone_change' and isinstance(data.get('cards'), list):
                names.update(data['cards'])
        elif kind == 'discard' and isinstance(data.get('cards'), list):
            names.update(data['cards'])
        elif kind == 'life_change':
            names.add(data.get('commander'))
        elif kind == 'manual':
            if 'is_transformed' in data:
                names.add(data.get('card'))
            elif ' mostrou a face de ' in text:
                names.add(text.split(' mostrou a face de ', 1)[1])
    return {name for name in names if isinstance(name, str) and name not in MASKED}


def card_ids_in(turns):
    """Os ids de carta que aparecem em qualquer retrato, mesa de partida ou op."""
    found = set()

    def of_state(state):
        for player in (state or {}).get('players') or []:
            for zone in PUBLIC:
                found.update(card['c'] for card in player.get(zone) or [] if card.get('c') is not None)
        found.update(item[2] for item in (state or {}).get('cmd') or [] if item[2])

    def of_ops(ops):
        for op in ops or []:
            if op[0] in ('add', 'card') and op[3].get('c') is not None:
                found.add(op[3]['c'])
            elif op[0] == 'tbl' and op[1] == 'cmd':
                found.update(item[2] for item in op[2] or [] if item[2])
    for turn in turns:
        of_state(turn.get('frame'))
        of_state(turn.get('start'))
        of_ops(turn.get('fix'))
        for play in turn['plays']:
            of_ops(play[5] if len(play) > 5 else None)
    return found


# --------------------------------------------------------------------------------------
# A historia da partida: momentos da linha do tempo, vida por turno e resumo
# --------------------------------------------------------------------------------------

def storyline(ctx, turns, items_by_turn, plan, life_change):
    """(momentos, vida por turno, resumo).

    momentos: [posicao do turno, posicao da jogada, tipo, assento, texto]; tipo e 'out',
    'back', 'win', 'cast' (comandante conjurado) ou 'hit' (golpe grande).
    life_change: stats._life_change.
    """
    undone = set()
    for line, start in plan.items():
        undone.update(range(start, line))
    moments, hits, outs = [], [], []
    numbers = {seat: {'seat': seat, 'dealt': 0, 'taken': 0, 'healed': 0, 'played': 0, 'casts': 0, 'tokens': 0,
                      'draws': 0} for seat in ctx.seats}
    life = {seat: None for seat in ctx.seats}
    first_life = {}
    series = {seat: [] for seat in ctx.seats}
    stamps = []
    index = 0
    for position, turn in enumerate(turns):
        group = None
        for step, item in enumerate(items_by_turn.get(turn['n'], [])):
            entry, data = item['entry'], item['data']
            gone = index in undone or item.get('gone')
            index += 1
            stamps.append(entry[2])
            actor, mark, kind = entry[0], entry[3], entry[6]
            if mark in ('out', 'back'):
                moments.append([position, step, mark, entry[4], entry[1]])
                if mark == 'out':
                    outs.append({'seat': entry[4], 'by': actor if actor != entry[4] else None, 't': position, 's': step,
                                 'how': 'concede' if item['type'] == 'concede' else 'cmd' if 'commander' in data else 'life',
                                 'commander': data.get('commander') or ''})
            change = life_change(item['type'], data, item['text'])
            target = ctx.seat_of_nick.get(change[0]) if change else None
            if change and target is not None and not gone:
                if life[target] is None:
                    first_life[target] = change[1]
                    series[target][:] = [change[1]] * len(series[target])
                delta = change[2] - change[1]
                life[target] = change[2]
                if delta < 0:
                    numbers[target]['taken'] -= delta
                    if actor is not None and actor != target:
                        numbers[actor]['dealt'] -= delta
                elif delta > 0:
                    numbers[target]['healed'] += delta
                same = group and group['by'] == actor and group['to'] == target and group['s'] == step - 1 \
                    and (delta < 0) == (group['amount'] > 0) and entry[2] - group['at'] <= HIT_GAP_MS
                if same:
                    group.update(amount=group['amount'] - delta, s=step, at=entry[2],
                                 commander=change[3] or group['commander'])
                elif delta:
                    group = {'by': actor, 'to': target, 'amount': -delta, 't': position, 's': step, 'at': entry[2],
                             'commander': change[3] or '', 'first': step}
                    hits.append(group)
            elif not change:
                group = None
            if gone or actor is None:
                continue
            if kind == 'cast':
                numbers[actor]['casts'] += 1
                moments.append([position, step, 'cast', actor, entry[1]])
            if kind in ('play', 'cast', 'back'):
                numbers[actor]['played'] += 1
            elif kind == 'token':
                numbers[actor]['tokens'] += max(1, int(data.get('count') or 1)) if str(data.get('count') or 1).isdigit() else 1
            elif kind == 'draw':
                numbers[actor]['draws'] += 1
        frame = turn.get('frame')
        for seat in ctx.seats:
            if frame:
                found = next((player for player in frame['players'] if player['s'] == seat), None)
                if found:
                    life[seat] = found['life']
            series[seat].append(life[seat])
        if turn['plays'] and turn['plays'][-1][3] == 'win':
            moments.append([position, len(turn['plays']) - 1, 'win', turn['plays'][-1][4], turn['plays'][-1][1]])
    for seat in ctx.seats:
        series[seat] = [ctx.life if value is None else value for value in series[seat]]
    opening = turns[0].get('start') if turns else None
    start_life = {}
    for seat in ctx.seats:
        known = next((player['life'] for player in (opening or {}).get('players', []) if player['s'] == seat), None)
        if known is None:
            known = first_life.get(seat, ctx.life)
        start_life[seat] = known
        numbers[seat]['life'] = series[seat][-1] if series[seat] else known
    blows = [hit for hit in hits if hit['amount'] > 0]
    for hit in blows:
        if hit['amount'] >= BIG_HIT:
            moments.append([hit['t'], hit['s'], 'hit', hit['to'], str(hit['amount'])])
    moments.sort(key=lambda moment: (moment[0], moment[1]))
    best = max(blows, key=lambda hit: (hit['amount'], -hit['t'], -hit['s'])) if blows else None
    summary = {
        'turns': len(turns),
        'plays': sum(len(turn['plays']) for turn in turns),
        'ms': (max(stamps) - min(stamps)) if stamps else 0,
        'hit': {key: best[key] for key in ('by', 'to', 'amount', 't', 's', 'commander')} if best else None,
        'outs': outs,
        'players': [numbers[seat] for seat in ctx.seats],
    }
    return moments, {'start': start_life, 'turns': series}, summary
