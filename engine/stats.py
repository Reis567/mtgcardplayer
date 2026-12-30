"""BONUS: poder e resistencia de agora de cada criatura do campo. Uma conta so, para a mesa inteira.

Quem usa: engine/bot/view.py (a conta do combate e as decisoes do bot) e o estado da partida
(realtime/consumers.py), que mostra o numero na carta. Assim o numero da carta e o da conta sao o mesmo.

Entra uma lista de Perm (engine/bot/view.py) com os anexos ja ligados e um Context; nenhuma consulta ao
banco e feita aqui. A ordem segue as camadas do Magic que a mesa conhece: valor impresso ou definido pelo
texto, valor de base trocado ("base power and toughness 3/3"), e depois tudo o que soma.

O que o texto diz e a mesa nao sabe calcular nunca vira zero calado: a criatura fica com `unknown` e uma
nota com o nome da carta, ate o jogador por o numero dele (Context.manual), que vale tambem no combate.
"""
import re
from dataclasses import dataclass, field
from functools import lru_cache

from . import bonus as B
from . import efeitos as F

_SIZE_COUNTER = re.compile(r'([+-]\d+)/([+-]\d+)')
_SYMBOL = re.compile(r'\{([^}]+)\}')
_BASIC = ('Plains', 'Island', 'Swamp', 'Mountain', 'Forest')
_COLOR_WORDS = {'white': 'W', 'blue': 'U', 'black': 'B', 'red': 'R', 'green': 'G'}
STATS = ('power', 'toughness')
START_LIFE = 40


@dataclass
class Context:
    """O que a conta precisa saber alem do campo. As contas preguicosas sao funcoes (so rodam se alguem pedir)."""
    turn: int = 0
    active: int = None
    start_life: int = START_LIFE                   # MESA-LIMITADA: 20 na partida de draft
    life: dict = field(default_factory=dict)       # assento -> vida
    hands: dict = field(default_factory=dict)      # assento -> cartas na mao
    alive: tuple = ()                              # assentos em jogo
    graves: object = None                          # () -> [(assento do dono, linha de tipo em minusculas)]
    casts: object = None                           # () -> {assento: vezes que conjurou comandante}
    temp: dict = field(default_factory=dict)       # assento -> bonus do time ate o fim do turno (bot)
    pump: dict = field(default_factory=dict)       # id -> bonus da criatura ate o fim do turno (bot)
    eot: dict = field(default_factory=dict)        # id -> {'p','t','kw'} ate o fim do turno (assistentes)
    choices: dict = field(default_factory=dict)    # id da carta -> tipo ou cor escolhida ao entrar
    titles: dict = field(default_factory=dict)     # 'monarch' / 'initiative' -> assento
    effects: dict = field(default_factory=dict)    # ALTERAR: id -> efeitos postos a mao que valem agora (engine/efeitos.py)
    blessed: frozenset = frozenset()               # assentos com a bencao da cidade marcada na mesa
    manual: dict = field(default_factory=dict)     # id -> {'p','t','turn'} ajuste a mao do jogador


def context(table_state, turn, active, **extra):
    """Context com o que mora em Game.table_state."""
    table = table_state or {}

    def asdict(value):
        return value if isinstance(value, dict) else {}
    eot = asdict(table.get('assist_eot'))
    bot = asdict(table.get('bot'))
    seats = asdict(bot.get('seats'))
    manual = {str(key): value for key, value in asdict(table.get('pt_manual')).items()
              if isinstance(value, dict) and value.get('turn') in (None, turn)}
    # O que o bot escolheu quando a permanente dele entrou fica no assento dele; a escolha feita na mesa manda
    choices = {str(key): value for saved in seats.values() if isinstance(saved, dict)
               for key, value in asdict(saved.get('chosen')).items() if isinstance(value, str)}
    choices = {**choices, **{str(key): value for key, value in asdict(table.get('mana_colors')).items() if isinstance(value, str)},
               **{str(key): value for key, value in asdict(table.get('pt_choice')).items() if isinstance(value, str)}}
    return Context(
        turn=turn, active=active, effects=F.active_rows(table, turn, active), start_life=20 if table.get('match') else START_LIFE, manual=manual, choices=choices, titles=asdict(table.get('titles')),
        blessed=frozenset(int(seat) for seat, saved in asdict(asdict(table.get('mesa')).get('status')).items() if str(seat).isdigit() and asdict(saved).get('bencao')),
        temp={int(seat): saved['temp'] for seat, saved in seats.items() if str(seat).isdigit() and isinstance(saved, dict)
              and isinstance(saved.get('temp'), dict) and saved['temp'].get('turn') == turn},
        pump={str(key): value for key, value in asdict(bot.get('pump')).items()
              if isinstance(value, dict) and value.get('turn') == turn},
        eot={str(key): value for key, value in asdict(eot.get('cards')).items() if isinstance(value, dict)}
        if eot.get('turn') == turn else {}, **extra)


def _int(value):
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


class _Unknown(Exception):
    """A mesa nao tem como contar isto agora."""


class Table:
    def __init__(self, perms, ctx):
        self.perms = perms
        self.ctx = ctx
        self.reads = {}
        for perm in perms:
            self.reads[perm.id] = B.Bonus() if perm.face_down else B.read(perm.info.name, perm.info.type_line, perm.info.text)
        self._devotion = {}
        self._words = {}
        self._counted = {}     # contagem que ja foi feita para outra criatura do mesmo hino
        # Aura que troca o que a criatura e ("is a green Elk creature with base power..."): valem os tipos dela
        self.became = {}
        for perm in perms:
            for extra in perm.attachments:
                for grant in self.reads[extra.id].attach:
                    if grant.lose and re.search(r'\bis an? ', grant.text):
                        self.became[perm.id] = grant.text

    # ------------------------------------------------------------ quem e o que
    def types(self, perm):
        if perm.face_down:
            return ('creature',)
        types = perm.info.types - {'creature'} if perm.not_creature else perm.info.types
        types = types | set(perm.added)
        if perm.id in self.became:       # Darksteel Mutation: "is an Insect artifact creature" tambem conta como artefato
            types = types | {name for name in ('artifact', 'enchantment') if re.search(r'\b%s\b' % name, self.became[perm.id])}
        return types

    def fits(self, match, perm, source=None):
        return any(all(self._is(perm, kind, value, source) != negated for kind, value, negated in option)
                   for option in match.options)

    def _is(self, perm, kind, value, source):
        if kind == 'type':
            return value == 'permanent' or value in self.types(perm)
        if kind == 'sub':
            if perm.face_down:
                return False
            if any(name in str(item.get('sub') or '').split() for item in self.ctx.effects.get(perm.id) or () for name in value):
                return True
            if perm.id in self.became and not (set(value) & B.OTHER_SUBTYPES):
                return any(re.search(r'\b%s\b' % re.escape(name), self.became[perm.id]) for name in value)
            if any(name in perm.info.subtypes for name in value):
                return True
            if perm.info.joins_type and self.ctx.choices.get(perm.id) in value:
                return True         # "~ is the chosen type in addition to its other types"
            return perm.is_creature and not (set(value) & B.OTHER_SUBTYPES) and changeling(perm)
        if kind == 'token':
            return perm.is_token
        if kind == 'commander':
            return perm.is_commander
        if kind == 'color':
            painted = [letter for word, letter in _COLOR_WORDS.items() if re.search(r'\b%s\b' % word, self.became.get(perm.id, ''))]
            return not perm.face_down and value in (painted or perm.colors or '')
        if kind == 'colorless':
            return perm.face_down or not re.sub('[^WUBRG]', '', perm.colors or '')
        if kind == 'multicolored':
            return not perm.face_down and len(set(re.sub('[^WUBRG]', '', perm.colors or ''))) > 1
        if kind in ('legendary', 'basic'):
            return not perm.face_down and kind in perm.info.types
        if kind == 'snow':
            return not perm.face_down and 'Snow' in perm.info.type_line
        if kind == 'counter':
            return _int((perm.counters or {}).get(value)) > 0
        if kind == 'keyword':
            return self.has(perm, value)
        if kind == 'chosen':
            picked = self.ctx.choices.get(source.id) if source is not None else None
            if not picked:
                raise _Unknown('choice')
            if value == 'color':
                return self._is(perm, 'color', picked[:1].upper(), source)
            return self._is(perm, 'sub', (picked,), source)
        raise _Unknown(kind)

    def has(self, perm, word):
        """Tem a palavra-chave agora: propria, de anexo, de hino ou ate o fim do turno (e ninguem a tirou)."""
        key = (perm.id, word)
        if key not in self._words:
            effects = self.ctx.effects.get(perm.id) or ()
            got, lost = F.words_of(effects, perm.counters)
            mute = any(grant.lose for extra in perm.attachments for grant in self.reads[extra.id].attach) or any(item.get('mute') for item in effects)
            saved = self.ctx.eot.get(perm.id) or {}
            self._words[key] = word in got or word not in lost and not any(word in grant.minus for extra in perm.attachments for grant in self.reads[extra.id].attach) and (
                not mute and word in perm.info.keywords and not perm.face_down
                or any(word in extra.info.attach_keywords or any(word in grant.keywords and not grant.when for grant in self.reads[extra.id].attach)
                       for extra in perm.attachments)
                or any(word in source.info.anthem_keywords and source.seat == perm.seat and not source.face_down
                       and not (source.info.anthem_others and source.id == perm.id) for source in self.perms)
                or word in (saved.get('kw') or ())
                or any(word in (extra.get('keywords') or ()) for extra in (self.ctx.temp.get(perm.seat) or {}, self.ctx.pump.get(perm.id) or {})))
        return self._words[key]

    def group(self, group, seat, skip=None, source=None):
        return [perm for perm in self.perms if self.inside(group, perm, seat, skip, source)]

    def inside(self, group, perm, seat, skip=None, source=None):
        if group.others and skip is not None and perm.id == skip.id:
            return False
        if group.who == 'you' and perm.seat != seat or group.who == 'opp' and perm.seat == seat:
            return False
        return self.fits(group.match, perm, source)

    def lord_reaches(self, flt, perm):
        """A criatura e do grupo (Filter de engine/bot/cards.py) de um hino que so da palavras-chave?"""
        types = self.types(perm)
        return ((not flt.subtypes or self._is(perm, 'sub', tuple(flt.subtypes), None))
                and all(need in types for need in flt.needs or ())
                and (not flt.colors or any(self._is(perm, 'color', color, None) for color in flt.colors))
                and (flt.legendary is None or ('legendary' in types) == flt.legendary))

    def tribe_reaches(self, source, perm):
        """Hino do tipo escolhido: a criatura e do tipo que se escolheu para `source`?"""
        picked = self.ctx.choices.get(source.id)
        return bool(picked) and self._is(perm, 'sub', (picked,), source)

    # ------------------------------------------------------------ contagens
    def count(self, count, source, target):
        """Quanto vale a contagem: `source` e a carta que diz, `target` a criatura que recebe."""
        return self._raw(count, source, target) * count.times + count.plus

    def _raw(self, count, source, target):
        kind, seat = count.kind, source.seat
        if kind == 'sum':
            return sum(self.count(part, source, target) for part in count.arg)
        if kind == 'perm':
            # "other": menos a propria carta que diz; no hino, menos a criatura que recebe
            skip = target if source.id != target.id and source.attached_to != target.id else source
            key = (source.id, count.arg, skip.id if count.arg.others else '')
            if key not in self._counted:
                self._counted[key] = len(self.group(count.arg, seat, skip, source))
            return self._counted[key]
        if kind == 'attached':
            holder = source if count.who == 'self' else target
            return sum(1 for extra in holder.attachments if self.fits(count.arg, extra, source))
        if kind == 'counters':
            counters = (source if count.who == 'self' else target).counters or {}
            if count.arg is None:
                return sum(_int(value) for name, value in counters.items() if not str(name).startswith('marker-'))
            return _int(counters.get(count.arg))
        if kind == 'hand':
            return self.ctx.hands.get(seat, 0)
        if kind == 'life':
            return max(0, self.ctx.life.get(seat, 0))
        if kind == 'opponents':
            return sum(1 for other in self.ctx.alive if other != seat)
        if kind == 'devotion':
            return self.devotion(seat, count.arg)
        if kind == 'domain':
            return len({name for perm in self.perms if perm.seat == seat and not perm.face_down and 'land' in perm.info.types
                        for name in perm.info.subtypes if name in _BASIC})
        if kind == 'colors':
            return len({letter for perm in self.group(count.arg, seat, source, source) if not perm.face_down
                        for letter in (perm.colors or '') if letter in 'WUBRG'})
        if kind == 'greatest_mv':
            return max((_int(perm.info.cmc) for perm in self.group(count.arg, seat, source, source)
                        if not perm.face_down and not perm.is_token), default=0)
        if kind == 'auras_on':
            by_id = {perm.id: perm for perm in self.perms}
            return sum(1 for perm in self.perms if perm.seat == seat and not perm.face_down and 'Aura' in perm.info.subtypes
                       and perm.attached_to in by_id and by_id[perm.attached_to].is_creature)
        if kind == 'shares':
            mine = creature_types(target)
            return sum(1 for perm in self.perms if perm.is_creature and perm.id != target.id and share(mine, creature_types(perm)))
        if kind == 'same_name':
            return sum(1 for perm in self.perms if perm.is_creature and perm.id != target.id and perm.seat == seat
                       and perm.name == target.name)
        if kind in ('grave', 'grave_types'):
            if self.ctx.graves is None:
                raise _Unknown(kind)
            cards = [line for owner, line in self.ctx.graves()
                     if count.who == 'all' or (owner == seat) == (count.who == 'you')]
            if kind == 'grave_types':
                return len({name for line in set(cards) for name in (
                    'artifact', 'battle', 'creature', 'enchantment', 'instant', 'kindred', 'land', 'planeswalker', 'sorcery')
                    if re.search(r'\b(?:tribal|kindred)\b' if name == 'kindred' else r'\b%s\b' % name, line)})
            if count.arg is None:
                return len(cards)
            if count.arg.options == ((('type', 'permanent', False),),):
                return sum(1 for line in cards if not re.search(r'\b(?:instant|sorcery)\b', line))
            return sum(1 for line in cards if any(all(
                bool(re.search(r'\b(?:%s)\b' % '|'.join(re.escape(word.lower()) for word in
                                                         ((value,) if isinstance(value, str) else value)), line)) != negated
                for _, value, negated in option) for option in count.arg.options))
        if kind == 'casts':
            if self.ctx.casts is None:
                raise _Unknown(kind)
            return self.ctx.casts().get(seat, 0)
        raise _Unknown(kind)

    def devotion(self, seat, letters):
        key = (seat, letters)
        if key not in self._devotion:
            total = 0
            for perm in self.perms:
                if perm.seat != seat or perm.face_down:
                    continue
                # Ficha de copia tem o custo da carta copiada; as outras nao tem custo (bot-tela)
                cost = perm.copied_cost if perm.is_token else (perm.info.mana_cost or '').split(' // ')[0]
                total += sum(1 for symbol in _SYMBOL.findall(cost) if set(symbol.split('/')) & set(letters))
            self._devotion[key] = total
        return self._devotion[key]

    # ------------------------------------------------------------ condicoes
    def holds(self, when, source, target):
        return all(self._holds(item, source, target) for item in when)

    def _holds(self, item, source, target):
        kind, seat = item[0], source.seat
        if kind == 'my_turn':
            return self.ctx.active == seat
        if kind == 'commander':
            return any(perm.is_commander and perm.seat == seat for perm in self.perms)
        if kind == 'life':
            return self.ctx.life.get(seat, 0) >= item[1]
        if kind == 'life_over':
            return self.ctx.life.get(seat, 0) >= self.ctx.start_life + item[1]
        if kind == 'tapped':
            return source.tapped
        if kind == 'untapped':
            return not source.tapped
        if kind == 'count':
            return self.count(item[1], source, source) >= item[2]
        if kind == 'at_most':
            return self.count(item[1], source, source) <= item[2]
        if kind == 'host':
            return self.fits(item[1], target, source)
        if kind == 'worn':
            return any(perm.id == source.attached_to and perm.is_creature for perm in self.perms)
        if kind == 'title':
            return self.ctx.titles.get(item[1]) == seat
        if kind == 'low_life':
            seats = (seat,) if item[1] else [other for other in self.ctx.alive if other != seat]
            return any(self.ctx.life.get(other, START_LIFE) <= item[2] for other in seats)
        if kind in ('hand_lead', 'life_lead'):
            have = self.ctx.hands if kind == 'hand_lead' else self.ctx.life
            return all(have.get(seat, 0) > have.get(other, 0) for other in self.ctx.alive if other != seat)
        if kind == 'foe_grave':
            if self.ctx.graves is None:
                raise _Unknown(kind)
            owners = [owner for owner, _ in self.ctx.graves() if owner != seat]
            return any(owners.count(other) >= item[1] for other in set(owners))
        if kind == 'blessing':
            # Com dez permanentes a bencao vem; antes disso, so quem joga sabe se ja a teve
            if sum(1 for perm in self.perms if perm.seat == seat) >= 10 or seat in self.ctx.blessed:
                return True
            raise _Unknown('a bênção da cidade')
        raise _Unknown(kind)


@lru_cache(maxsize=4096)
def _every_type(text):
    return bool(re.search(r'^Changeling\b|\bis every creature type\b', text, re.M))


@lru_cache(maxsize=4096)
def leveled(text):
    """Classe ou carta com niveis: a mesa nao sabe em que nivel esta, entao nao da as palavras de um nivel que talvez nao valha."""
    return bool(re.search(r'\blevel \d', text or '', re.I))


@lru_cache(maxsize=4096)
def _own_types(subtypes):
    return subtypes - B.OTHER_SUBTYPES


def changeling(perm):
    return not perm.face_down and _every_type(perm.info.text or '')


def creature_types(perm):
    """Subtipos de criatura (True = todos)."""
    if perm.face_down:
        return frozenset()
    return True if changeling(perm) else _own_types(frozenset(perm.info.subtypes))


def share(first, second):
    if first is True or second is True:
        return bool(first) and bool(second)
    return bool(first & second)


def apply(perms, ctx):
    """Preenche power, toughness, keywords, unknown, not_creature, parts, notes e printed de cada Perm."""
    on_field = {perm.id for perm in perms}
    ctx.effects = {key: kept for key, kept in (
        (key, [item for item in found if F.alive(item, ctx.turn, ctx.active, on_field)]) for key, found in ctx.effects.items()) if kept}
    for perm in perms:      # ALTERAR: tipo e cor trocados a mao valem para todos os hinos, antes de qualquer conta
        for item in ctx.effects.get(perm.id) or ():
            perm.added = perm.added | frozenset(item.get('add') or ())
            if isinstance(item.get('col'), str):
                perm.colors = item['col']
    table = Table(perms, ctx)
    for perm in perms:
        # Veiculo tripulado (ou outra permanente que o assistente fez virar criatura ate o fim do turno) (bot-tela)
        if not perm.face_down and not perm.info.is_creature:
            perm.crewed = 'creature' in ((ctx.eot.get(perm.id) or {}).get('kw') or ()) or 'creature' in perm.added
    for perm in perms:
        read = table.reads[perm.id]
        for rule in read.not_creature:
            if rule[0] == 'devotion':
                have = table.devotion(perm.seat, rule[1])
                perm.not_creature = have < rule[2]
                perm.asleep = 'devoção %d de %d: ainda não é criatura' % (have, rule[2])
            elif rule[0] == 'attached':
                perm.not_creature = bool(perm.attached_to)
                perm.asleep = 'anexada: agora não é criatura'
            elif rule[0] == 'counter':
                perm.not_creature = _int((perm.counters or {}).get(rule[1])) > 0
                perm.asleep = 'com marcador de %s: ainda não é criatura' % {'time': 'tempo'}.get(rule[1], rule[1])
            else:
                perm.notes.append((perm.name, 'pode não ser criatura agora: leia o texto'))
        if any(table.reads[extra.id].land for extra in perm.attachments):
            perm.not_creature, perm.asleep = True, 'virou terreno'
        for item in ctx.effects.get(perm.id) or ():      # o mais novo manda
            if item.get('off'):
                perm.not_creature, perm.asleep = True, 'deixou de ser criatura'
            elif 'creature' in (item.get('add') or ()):
                perm.not_creature = False
    # Quem perdeu as habilidades nao da bonus nem se define pelo texto
    mute = {perm.id for perm in perms for extra in perm.attachments
            if any(grant.lose for grant in table.reads[extra.id].attach) or table.reads[extra.id].land}
    mute |= {key for key, found in ctx.effects.items() if any(item.get('mute') for item in found)}
    fields = [(perm, grant) for perm in perms if perm.id not in mute
              for grant in table.reads[perm.id].grants if grant.scope == 'field']
    for perm in perms:
        if perm.is_creature:
            _creature(table, perm, mute, fields)


def _creature(table, perm, mute, fields):
    ctx, info = table.ctx, perm.info
    value = {'power': perm.power, 'toughness': perm.toughness}
    loose, unknown = set(), set()     # loose: asterisco que ninguem conta (some se o valor de base for trocado)
    keywords = set() if perm.id in mute else set(perm.keywords)
    parts, notes = [], perm.notes

    def missing(source, why=''):
        unknown.update(STATS)
        notes.append((source.name, why or 'bônus que a mesa não calcula'))

    if info.variable_pt and not perm.face_down and perm.id not in mute:
        # Asterisco: o que da para contar e contado; o resto fica com um palpite pelo custo e marcado
        known = dict(table.reads[perm.id].defines)
        legacy = {stat: (kind, arg, plus) for stat, kind, arg, plus in info.star}
        guess = max(1, min(_int(info.cmc), 6))
        for index, stat in enumerate(STATS):
            if stat not in legacy and stat not in info.star_unknown:
                continue
            try:
                if stat in known:
                    value[stat] = table.count(known[stat], perm, perm)
                elif stat in legacy:
                    value[stat] = _legacy(table, perm, *legacy[stat])
                else:
                    raise _Unknown(stat)
            except _Unknown:
                value[stat] = info.star_fixed[index] + guess
                loose.add(stat)
        if loose:
            notes.append((perm.name, 'o texto define e a mesa não sabe contar'))
    elif info.variable_pt and perm.id in mute:
        value = {stat: _int(info.star_fixed[index]) if stat in info.star_unknown or any(star[0] == stat for star in info.star)
                 else value[stat] for index, stat in enumerate(STATS)}

    # ---- valor de base trocado, depois as somas
    grants = []
    for extra in perm.attachments:
        grants.extend((extra, grant) for grant in table.reads[extra.id].attach)
    if perm.id not in mute:
        grants.extend((perm, grant) for grant in table.reads[perm.id].grants if grant.scope == 'self')
    grants.extend(fields)
    active = []
    for source, grant in grants:
        try:
            if grant.scope == 'field' and not _reached(table, grant, source, perm):
                continue
            if grant.unread:
                missing(source)
                continue
            if grant.when and not table.holds(grant.when, source, perm):
                continue
            active.append((source, grant))
        except _Unknown as problem:
            if grant.sized:
                missing(source, 'falta escolher o tipo ou a cor' if str(problem) == 'choice' else '')
    for source, grant in active:
        if grant.base is not None:
            try:
                base = {stat: table.count(item, source, perm) if isinstance(item, B.Count) else item
                        for stat, item in zip(STATS, grant.base)}
            except _Unknown:
                missing(source)
                continue
            for stat, item in base.items():
                if item is not None:
                    value[stat] = item
                    loose.discard(stat)
            parts.append((source.name, value['power'], value['toughness'], 'base'))
    effects = ctx.effects.get(perm.id) or ()
    for item in effects:
        base = item.get('b')
        if isinstance(base, list) and len(base) == 2:
            for stat, amount in zip(STATS, base):
                if amount is not None:
                    value[stat] = _int(amount)
                    loose.discard(stat)
            parts.append((item.get('l') or 'efeito', value['power'], value['toughness'], 'base'))
    unknown |= loose
    start = dict(value)

    def add(label, power, toughness, kind=''):
        if power or toughness:
            value['power'] += power
            value['toughness'] += toughness
            parts.append((label, power, toughness, kind))

    for name, amount in (perm.counters or {}).items():
        shape = _SIZE_COUNTER.fullmatch(str(name))
        amount = _int(amount)
        if shape and amount > 0:
            add('%d marcador%s %s' % (amount, '' if amount == 1 else 'es', name),
                int(shape.group(1)) * amount, int(shape.group(2)) * amount, 'marcador')
    lost = set()
    for source, grant in active:
        keywords.update(grant.keywords)
        lost.update(grant.minus)
        if not (grant.power or grant.toughness):
            continue
        try:
            amount = table.count(grant.each, source, perm) if grant.each is not None else 1
        except _Unknown:
            missing(source)
            continue
        add(source.name, grant.power * amount, grant.toughness * amount,
            '' if grant.each is None else '%d x %+d/%+d' % (amount, grant.power, grant.toughness))
    # Palavras e travas que o leitor do bot tira das mesmas cartas
    for extra in perm.attachments:
        keywords.update(extra.info.attach_keywords)
        if extra.info.attach_pacify:
            perm.locked = True
    for source in table.perms:
        words = source.info.anthem_keywords
        if words and source.seat == perm.seat and source.id not in mute and not source.face_down and not leveled(source.info.text) \
                and not (source.info.anthem_others and source.id == perm.id):
            keywords.update(words)
        # Hino de um grupo ou do tipo escolhido: aqui so as palavras; o +X/+X ja entrou pela leitura de engine/bonus.py
        if source.seat != perm.seat or source.id in mute or source.face_down or leveled(source.info.text):
            continue
        for others, flt, _, _, words in source.info.lords:
            if words and not (others and source.id == perm.id) and table.lord_reaches(flt, perm):
                keywords.update(words)
        if source.info.tribe_keywords and not (source.info.tribe_others and source.id == perm.id) and table.tribe_reaches(source, perm):
            keywords.update(source.info.tribe_keywords)
    for saved, label in ((ctx.temp.get(perm.seat), 'até o fim do turno'), (ctx.pump.get(perm.id), 'até o fim do turno')):
        if saved:
            add(label, _int(saved.get('power')), _int(saved.get('toughness')), 'turno')
            keywords.update(saved.get('keywords') or ())
    saved = ctx.eot.get(perm.id)
    if saved:
        add('até o fim do turno', _int(saved.get('p')), _int(saved.get('t')), 'turno')
        keywords.update(word for word in saved.get('kw') or () if isinstance(word, str))
    for item in effects:
        add(item.get('l') or 'efeito', _int(item.get('p')), _int(item.get('t')), 'turno' if item.get('u') == 'turn' else '')
        if item.get('kw') and 'locked' in item['kw']:
            perm.locked = True
    got, gone = F.words_of(effects, perm.counters)
    lost = (lost - got) | gone
    keywords |= got - {'locked'}
    if sum(1 for item in effects if item.get('sw')) % 2:
        value['power'], value['toughness'] = value['toughness'], value['power']
        parts.append(('poder e resistência trocados', value['power'], value['toughness'], 'troca'))
    perm.raw, perm.doubt = (value['power'], value['toughness']), bool(unknown)
    saved = ctx.manual.get(perm.id)
    if saved:
        add('ajuste à mão' + (' (só neste turno)' if saved.get('turn') is not None else ''), _int(saved.get('p')), _int(saved.get('t')), 'mao')
        perm.adjusted = True
        unknown.clear()
    perm.base = (start['power'], start['toughness'])
    perm.power, perm.toughness = max(0, value['power']), value['toughness']
    perm.keywords = frozenset(keywords - lost)
    perm.unknown = frozenset(unknown)
    perm.parts = parts


def _reached(table, grant, source, perm):
    """O hino alcanca esta criatura? No que nao foi lido, na duvida alcanca."""
    if grant.groups:
        for group in grant.groups:
            if table.inside(group, perm, source.seat, source, source):
                return True
        return False
    if grant.others and source.id == perm.id:
        return False
    return grant.who == 'all' or (grant.who == 'you') == (perm.seat == source.seat)


def _legacy(table, perm, kind, arg, plus):
    """Contagem lida por cards.count_spec (as mesmas de sempre)."""
    seat, ctx = perm.seat, table.ctx
    if kind == 'hand':
        total = ctx.hands.get(seat, 0)
    elif kind in ('control', 'field'):
        total = sum(1 for other in table.perms if not other.face_down and (kind == 'field' or other.seat == seat)
                    and (arg == 'permanent' or arg in table.types(other) or arg in other.info.subtypes))
    elif kind in ('grave', 'graves'):
        if ctx.graves is None:
            raise _Unknown(kind)
        total = sum(1 for owner, line in ctx.graves() if (kind == 'graves' or owner == seat) and arg in line)
    elif kind == 'devotion':
        total = table.devotion(seat, arg)
    else:
        raise _Unknown(kind)
    return total + plus


def shown(perm, printed):
    """O que vai para a tela sobre esta permanente, ou None quando ela vale o que esta impresso.

    {p, t, b: [poder, resistencia de base], parts: [[de onde, poder, resistencia, detalhe]], un: [[carta, por que]], adj, nc}"""
    if perm.not_creature:
        return {'nc': True}
    if not perm.is_creature:
        return None
    now = (str(perm.power), str(perm.toughness))
    if now == printed and not perm.notes and not perm.adjusted and not perm.parts:
        return None
    out = {'p': perm.power, 't': perm.toughness, 'b': list(perm.base)}
    if perm.parts:
        out['parts'] = [list(part) for part in perm.parts]
    if perm.unknown:
        out['un'] = [list(note) for note in dict.fromkeys(perm.notes)]
    if perm.adjusted:
        out['adj'] = True
    return out


def asks(perm):
    """'type' / 'color' quando um bonus do texto espera a escolha feita ao entrar, ou ''."""
    if perm.face_down:
        return ''
    for grant in B.read(perm.info.name, perm.info.type_line, perm.info.text).grants:
        for group in grant.groups:
            for option in group.match.options:
                for kind, value, _ in option:
                    if kind == 'chosen':
                        return value
    return ''
