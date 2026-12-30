"""BOT: o que o texto das cartas diz sobre QUEM pode (ou tem de) atacar QUEM.

    taxa       Ghostly Prison, Propaganda, Sphere of Safety: tanto de mana por atacante, ou ninguem ataca
    proibicao  Vow of Duty ("can't attack you"), Moat, Blazing Archon, Ensnaring Bridge
    limite     Crawlspace, Silent Arbiter: no maximo N atacantes
    obrigacao  "attacks each combat if able" e incitar (goad): ataca, e outro jogador que nao quem incitou, se puder

`war(view)` responde pelo bot da vez; brains.py so escolhe entre o que ela deixa, turn.py paga a taxa. O ataque do bot e
sempre contra um jogador so: com criatura incitada na mesa, o alvo sai dos que nao incitaram.

Incitar por magica mora em table_state['bot']['goad'] = {id da criatura: {assento de quem incitou: turno}} e acaba quando
comeca o proximo turno de quem incitou (turn_over). A regra que o bot nao le nao vira palpite: fica como era.
"""
import re
from dataclasses import dataclass
from functools import lru_cache

from . import cards as C

_YOU = r"you(?: or (?:a )?planeswalkers? you control)?"
_TAX = re.compile(r"^(as long as ~ is untapped, )?creatures can't attack " + _YOU + r" unless their controller pays ((?:\{[^}]+\})+) for each "
                  r"(?:creature they control that's attacking you|of those creatures)(?:, where X is the number of (creature|artifact|enchantment|land)s you control)?$", re.I)
_BAN = re.compile(r"^creatures(?: with power (\d+) or (greater|less)|( with power greater than the number of cards in your hand)"
                  r"| (with|without) ([a-z ]+?))? can't attack( " + _YOU + r")?$", re.I)
_CAP = re.compile(r"^no more than (one|two|three) creatures? can attack (you )?each combat$", re.I)
_HOST = re.compile(r'^(?:enchanted|equipped) (?:creature|permanent) (.+)$', re.I)
_MUST = re.compile(r'\battacks? (?:each combat|each turn|this turn|this combat) if able\b', re.I)
_ALL_MUST = re.compile(r'^(all creatures|creatures your opponents control) attack each combat if able$', re.I)
_ALONE = re.compile(r"^~ can't attack(?: or block)? alone$", re.I)
_UNLESS = re.compile(r"^~ can't attack(?: or block)? unless (.+)$", re.I)
_DEFENDER_HAS = re.compile(r'^defending player controls an? ([A-Z][a-z]+)$')
_SYMBOL = re.compile(r'\{([^}]+)\}')
_WORDS = {'one': 1, 'two': 2, 'three': 3}


@dataclass(frozen=True)
class Rule:
    kind: str                # tax, ban, cap, host_ban, host_off, host_goad, host_must, must, all_must, alone, unless
    cost: str = ''           # tax: o custo por atacante ('{2}', '{X}')
    count: str = ''          # tax: o tipo contado no X
    untapped: bool = False   # tax: so com a carta desvirada (Archangel of Tithes)
    word: str = ''           # ban: a palavra-chave
    way: str = ''            # ban: with / without / greater / less / hand
    n: int = 0
    mine: bool = True        # protege so quem controla (False: vale para a mesa toda)
    text: str = ''


@lru_cache(maxsize=4096)
def rules_of(name, text):
    """As regras de ataque de uma carta. Texto entre aspas e de outra carta (a ficha que ela cria): fica de fora."""
    low = (text or '').lower()
    if 'attack' not in low and 'goaded' not in low:
        return ()
    found = []
    for line in C.clean_text(text, name):
        if '"' in line or ': ' in line:
            continue
        for part in re.split(r'\.(?:\s+|$)', line):
            rule = _rule(part.strip())
            if rule is not None:
                found.append(rule)
    return tuple(found)


def _rule(text):
    match = _TAX.match(text)
    if match:
        if ('X' in match.group(2)) != bool(match.group(3)):
            return None
        return Rule('tax', cost=match.group(2), count=(match.group(3) or '').lower(), untapped=bool(match.group(1)), text=text)
    match = _BAN.match(text)
    if match:
        n, way, hand, side, words, you = match.groups()
        if side:
            words = words.replace(' or islandwalk', '').strip().lower()
            if words not in C.COMBAT_KEYWORDS:
                return None
            return Rule('ban', way=side.lower(), word=words, mine=bool(you), text=text)
        return Rule('ban', way='hand' if hand else (way or '').lower(), n=int(n or 0), mine=bool(you), text=text)
    match = _CAP.match(text)
    if match:
        return Rule('cap', n=_WORDS[match.group(1).lower()], mine=bool(match.group(2)), text=text)
    match = _ALL_MUST.match(text)
    if match:
        return Rule('all_must', mine=match.group(1).lower() != 'all creatures', text=text)
    match = _HOST.match(text)
    if match:
        body = match.group(1)
        if re.search(r"\bcan't attack " + _YOU + r'(?:,|$)', body, re.I):
            return Rule('host_ban', text=text)
        if re.search(r"\bcan't attack(?:$|,| or block)", body, re.I):
            return Rule('host_off', text=text)
        if re.search(r'\bis goaded$', body, re.I):
            return Rule('host_goad', text=text)
        return Rule('host_must', text=text) if _MUST.search(body) else None
    if _ALONE.match(text):
        return Rule('alone', text=text)
    match = _UNLESS.match(text)
    if match:
        return Rule('unless', word=match.group(1), text=text)
    return Rule('must', text=text) if re.match(r'^~ attacks each (?:combat|turn) if able\b', text, re.I) else None


def of(perm):
    return () if perm.face_down else rules_of(perm.info.name, perm.info.text or '')


def mana_of(cost):
    """Quanto de mana um custo pede; o phyrexiano conta como um."""
    return sum(int(symbol) if symbol.isdigit() else 1 for symbol in _SYMBOL.findall(cost))


class War:
    """As regras de ataque da mesa para as criaturas de um jogador."""

    def __init__(self, view, seat, capacity=None):
        self.view, self.seat = view, seat
        self._capacity = capacity
        self.taxes, self.caps, self.bans = {}, {}, []
        self.pushed = False
        self.goads = goads_of(getattr(view.game, 'table_state', None), view.state)
        for perm in view.field:
            for rule in of(perm):
                if rule.kind == 'tax' and perm.seat != seat and not (rule.untapped and perm.tapped):
                    cost = rule.cost
                    if rule.count:
                        cost = '{%d}' % sum(1 for other in view.of(perm.seat) if rule.count in other.types)
                    self.taxes.setdefault(perm.seat, []).append((perm.name, cost))
                elif rule.kind == 'cap' and not (rule.mine and perm.seat == seat):
                    self.caps.setdefault(perm.seat if rule.mine else None, []).append((rule.n, perm.name))
                elif rule.kind == 'ban' and not (rule.mine and perm.seat == seat):
                    self.bans.append((perm, rule))
                elif rule.kind == 'all_must' and not (rule.mine and perm.seat == seat):
                    self.pushed = True

    # ---- quem pode
    def blocked_by(self, perm, seat):
        """O nome da carta que nao deixa `perm` atacar `seat`, ou ''."""
        for rule in of(perm):
            if rule.kind == 'unless' and not self._met(rule.word, seat):
                return perm.name
        for item in perm.attachments:
            for rule in of(item):
                if rule.kind == 'host_off' or rule.kind == 'host_ban' and item.seat == seat:
                    return item.name
        for source, rule in self.bans:
            if rule.mine and source.seat != seat:
                continue
            if (rule.way == '' or rule.way == 'with' and perm.has(rule.word) or rule.way == 'without' and not perm.has(rule.word)
                    or rule.way == 'greater' and perm.power >= rule.n or rule.way == 'less' and perm.power <= rule.n
                    or rule.way == 'hand' and perm.power > self.view.seats[source.seat].hand_count):
                return source.name
        return ''

    def free(self, perm, seat):
        return not self.blocked_by(perm, seat)

    def _met(self, text, seat):
        """"unless you control another artifact": o que a mesa nao confere conta como nao cumprido (ficar em casa e sempre legal)."""
        match = _DEFENDER_HAS.match(text)
        if match:
            return any(match.group(1) in perm.info.subtypes for perm in self.view.of(seat))
        if self.view.me != self.seat:
            return True           # criatura de quem joga: a pessoa sabe
        from .effects import need_met
        need = C.read_need(text)
        return bool(need) and bool(need_met(self.view, need))

    # ---- quanto custa e quantos cabem
    def price(self, seat):
        return sum(mana_of(cost) for _, cost in self.taxes.get(seat, ()))

    def bill(self, seat, attackers):
        """O custo escrito para `attackers` criaturas atacarem `seat`."""
        total, rest = 0, ''
        for _, cost in self.taxes.get(seat, ()):
            for symbol in _SYMBOL.findall(cost):
                if symbol.isdigit():
                    total += int(symbol) * attackers
                else:
                    rest += '{%s}' % symbol * attackers
        return ('{%d}' % total if total else '') + rest

    @property
    def capacity(self):
        if self._capacity is None:
            from .mana import Wallet
            self._capacity = Wallet(self.view.game, self.view.seats[self.seat].gp).capacity
        return self._capacity

    def most(self, seat):
        """Quantas criaturas podem atacar `seat`, pelo limite das cartas e pela mana que ha para a taxa."""
        room = min([n for key in (None, seat) for n, _ in self.caps.get(key, ())] or [999])
        price = self.price(seat)
        toll = self.view.seat_state().get('toll') if price and self.view.me == self.seat else None      # turn.toll_first
        if toll and toll[0] == self.view.turn:
            room = min(room, toll[1])
        return min(room, self.capacity // price) if price else room

    # ---- quem tem de
    def goaders(self, perm):
        """Os assentos que incitaram esta criatura."""
        found = {int(seat) for seat in (self.goads.get(perm.id) or {}) if str(seat).isdigit()}
        found.update(item.seat for item in perm.attachments if any(rule.kind == 'host_goad' for rule in of(item)))
        return found

    def must(self, perm):
        return bool(self.pushed or self.goaders(perm) or any(rule.kind == 'must' for rule in of(perm))
                    or any(rule.kind == 'host_must' for item in perm.attachments for rule in of(item)))

    def forced(self, perms):
        return [perm for perm in perms if self.must(perm)]

    def prey(self, perms, others):
        """Dos oponentes, os que o ataque pode ter como alvo: com criatura incitada, fora quem incitou (se sobrar alguem)."""
        others = [other for other in others if self.most(other.seat) > 0]
        away = set()
        for perm in perms:
            away |= self.goaders(perm)
        return [other for other in others if other.seat not in away] or others

    def trim(self, seat, chosen, weight):
        """`chosen` dentro do que a mesa deixa contra `seat`: tira quem nao pode e, passando do limite, quem pesa menos."""
        kept = [perm for perm in chosen if self.free(perm, seat)]
        room = self.most(seat)
        if len(kept) > room:
            kept = sorted(kept, key=lambda perm: (self.must(perm), weight(perm)), reverse=True)[:max(0, room)]
        if len(kept) == 1 and any(rule.kind == 'alone' for rule in of(kept[0])):
            return []
        return kept

    def settle(self, choice, candidates, others, weight):
        """A escolha do cerebro com quem e obrigado a atacar. A taxa ninguem e obrigado a pagar."""
        push = self.forced(candidates)
        if not push:
            return choice if choice and choice[1] else None
        if not choice or not choice[1]:
            open_to = [(sum(1 for perm in push if self.free(perm, other.seat)), -other.life, other.seat)
                       for other in others if not self.price(other.seat)]
            best = max(open_to, default=(0, 0, None))
            if not best[0]:
                return None
            choice = (best[2], [])
        seat, chosen = choice[0], list(choice[1])
        if not self.price(seat):
            chosen += [perm for perm in push if perm not in chosen]
        chosen = self.trim(seat, chosen, weight)
        return (seat, chosen) if chosen else None

    def names(self, seat):
        return list(dict.fromkeys(name for name, _ in self.taxes.get(seat, ())))


def goads_of(table, state=None):
    """{id da criatura: {assento de quem incitou: turno}}: os efeitos dos bots e as marcas que as pessoas puseram (table_state['goad'])."""
    from .view import bot_state
    both = {}
    for saved in ((state if state is not None else bot_state(table)).get('goad'), (table or {}).get('goad')):
        for key, value in (saved if isinstance(saved, dict) else {}).items():
            if isinstance(value, dict):
                both.setdefault(key, {}).update(value)
    return both


def war(view, seat=None):
    """As regras para as criaturas de `seat` (o bot da vez), guardadas no retrato da mesa."""
    seat = view.me if seat is None else seat
    saved = view.__dict__.setdefault('_wars', {})
    if seat not in saved:
        saved[seat] = War(view, seat)
    return saved[seat]


def notices(view, seat, target, attackers, declared=()):
    """Avisos para quem ataca `target`: a mesa conta, mas nao cobra nem impede (o texto da carta manda).

    declared: quem ja ataca outro jogador neste combate."""
    rules, said = War(view, seat, capacity=0), []
    for perm in attackers:
        name = rules.blocked_by(perm, target)
        if name:
            said.append('%s não pode atacar %s (%s)' % (perm.name, view.seats[target].nickname, name) if name != perm.name
                        else '%s tem uma condição para atacar: confira o texto' % perm.name)
        elif target in rules.goaders(perm) and any(other.seat not in rules.goaders(perm) for other in view.opponents(seat)):
            said.append('%s foi incitada por %s: tem de atacar outro jogador' % (perm.name, view.seats[target].nickname))
    room = min(rules.caps.get(None, []) + rules.caps.get(target, []), default=None)
    if room and len(attackers) > room[0]:
        said.append('%s: no máximo %d atacante%s' % (room[1], room[0], '' if room[0] == 1 else 's'))
    if rules.taxes.get(target) and attackers:
        said.append('%s: pague %s para este ataque' % (' e '.join(rules.names(target)), rules.bill(target, len(attackers))))
    picked = {perm.id for perm in attackers} | set(declared)
    left = [perm.name for perm in rules.forced(view.creatures(seat)) if perm.id not in picked and perm.can_attack]
    if left:
        said.append('%s %s de atacar neste turno, se puder' % (', '.join(left[:4]), 'tem' if len(left) == 1 else 'têm'))
    return said[:6]


# ---------------------------------------------------------------- incitar (goad)
def goad(game_id, ids, seat, turn):
    """`seat` incitou estas criaturas: vale ate o comeco do proximo turno dele."""
    from . import seats as S

    def apply(state):
        saved = {key: dict(value) for key, value in (state.get('goad') or {}).items() if isinstance(value, dict)}
        for perm_id in ids:
            saved.setdefault(str(perm_id), {})[str(seat)] = turn
        state['goad'] = saved
    S.change(game_id, apply)


def turn_over(game):
    """O turno virou: acaba o que o jogador que esta comecando a vez incitou."""
    from . import seats as S
    from .view import bot_state
    seat, turn = str(game.active_player_seat), game.turn_number

    def apply(state):
        kept = {}
        for key, value in (state.get('goad') or {}).items():
            rest = {who: when for who, when in value.items() if who != seat or when == turn} if isinstance(value, dict) else {}
            if rest:
                kept[key] = rest
        state['goad'] = kept
    if bot_state(game.table_state).get('goad'):
        S.change(game.id, apply)
    if (game.table_state or {}).get('goad'):      # DUELO: a marca posta por uma pessoa
        from realtime.consumers import update_table
        update_table(game.id, apply)


def forget(table, object_id):
    """A criatura saiu do campo: se voltar, e outra (chamado com a table_state aberta, por consumers.release_links)."""
    from .view import bot_state
    from .seats import BOT_KEY
    state = bot_state(table)
    if str(object_id) in (table.get('goad') or {}):
        table['goad'] = {key: value for key, value in table['goad'].items() if key != str(object_id)}
    if str(object_id) in (state.get('goad') or {}):
        table[BOT_KEY] = {**state, 'goad': {key: value for key, value in state['goad'].items() if key != str(object_id)}}
