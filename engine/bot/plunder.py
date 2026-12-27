"""BOT: saque. Cartas dos outros, Tesouros e as artefatos mais comuns dos decks do grupo.

  saque        "exile the top card of that player's library. Until end of turn, you may cast that card" (Ragavan, Grenzo, Etali,
               Stolen Strategy, Chandra): exila e joga na hora o que der. A que nao der fica no exilio
  Tesouros     Xorn, Academy Manufactor, Draconic Visitor: a ficha que ia ser criada vira outra(s)
  vitoria      "if you control twenty or more artifacts, you win the game"
  artefatos    Steel Hellkite, Myr Battlesphere, Herald's Horn, Idol of Oblivion
"""
import re
from dataclasses import replace

from . import cards as C
from . import phrases as P
from . import seats as S
from . import view as V

E = C.Effect
F = C.Filter
WORDS = {'twenty': 20, 'thirty': 30, 'fifty': 50}
_BASICS = {'Plains': 'W', 'Island': 'U', 'Swamp': 'B', 'Mountain': 'R', 'Forest': 'G'}
HELLKITE_MIN = 2.0       # o X do Steel Hellkite so compensa se levar pelo menos isto

# ==================================================================== contagens
V._NEW_COUNTS['made tokens'] = lambda view, seat, arg: int((view.seat_state() or {}).get('made') == view.turn) if seat == view.me else 0
V._NEW_COUNTS['their artifacts'] = lambda view, seat, arg: sum(
    1 for perm in view.of((view.__dict__.get('event') or {}).get('player')) if 'artifact' in perm.info.types and not perm.face_down)

# ==================================================================== leitura
_COIN = r'(?P<coin>create an? Treasure token and )?'
_TOP = re.compile(r"^" + _COIN + r"exile the top card of (?P<whose>that player's|target opponent's|each opponent's|each player's) library(?:\.|,? (?:then|and)) (?P<rest>.+)$", re.I)
_MAY = re.compile(r"^(?:until end of turn, )?you may (?P<how>cast|play) (?:that card|it|(?:any number of )?spells from among (?:those|those exiled) cards|those cards)(?: this turn)?"
                  r"(?P<free> without paying (?:its|their) mana costs?)?"
                  r"(?P<wild>,? and (?:you may spend mana as though it were mana of any (?:color|type)|mana of any type can be spent) to cast (?:that spell|those spells))?$", re.I)
_MANY = re.compile(r'^exile that many cards from the top of your library\. (?P<rest>.+)$', re.I)
_OR_ELSE = re.compile(r"^exile the top card of your library\. you may cast that card\. if you don't, (?P<else>.+)$", re.I)
_TWO_WAYS = re.compile(r'^exile the top (?P<n>two|three) cards of your library\. you may play (?:them|those cards) this turn\. if you exiled a land card this way, (?P<land>create .+?)\. '
                       r'if you exiled a nonland card this way, (?P<other>create .+)$', re.I)
_TREASURES_FOR = re.compile(r'^(?:you )?create a Treasure token for each artifact that player controls$', re.I)
_DIE = re.compile(r'^roll a d(?P<die>20|12|10|8|6|4)\. (?:you )?create a number of Treasure tokens equal to the result$', re.I)
_WIN = re.compile(r'^(?:if you control (?P<n>[a-z]+) or more (?P<what>artifacts|creatures), )?you win the game$', re.I)
_KILL_GAIN = re.compile(r'^(?:destroy|exile) another target creature\. if a creature is (?:destroyed|exiled) this way, you gain life equal to its (?P<stat>toughness|power)$', re.I)
_INSTEAD = re.compile(r'^(?P<plain>create .+?)\. if (?P<need>[^,]+), (?P<more>create .+?) instead$', re.I)
_HORN = re.compile(r"^look at the top card of your library\. if it's a creature card of the chosen type, you may reveal it and put it into your hand$", re.I)
_MUSTER = re.compile(r"^(?:you may )?tap x untapped (?P<what>[A-Z][a-z]+) you control\. if you do, ~ gets \+x/\+0 until end of turn and deals x damage to the player or planeswalker it's attacking$", re.I)
_OOZE = re.compile(r'^exile target card from a graveyard\. if it was a creature card, put a \+1/\+1 counter on ~ and you gain 1 life$', re.I)
_TRUTHS = re.compile(r'^you draw x cards and lose x life, where x is the number of colors of mana spent to cast this spell$', re.I)
_CYCLE_HAND = re.compile(r'^put any number of cards from your hand on the bottom of your library, then draw that many cards plus one$', re.I)
_REDIG = re.compile(r"^its controller reveals cards from the top of their library until they reveal a (?P<what>creature card|permanent card that shares a card type with that permanent|nonland permanent card|permanent card)"
                    r"(?:\. they put|, puts?) that card onto the battlefield(?:,? (?:and|then)) (?:puts? |shuffles? )?(?:the rest|all other cards revealed this way) (?:on the bottom of|into) their library(?: in (?:a random|any) order)?$", re.I)
_BURN_EXILE = re.compile(r'^if (?:that|the) creature would die this turn, exile it instead$', re.I)
_DISCARDS = re.compile(r'^that player discards (?P<n>an?|two|three) cards?$', re.I)
_SPOTLIGHT = re.compile(r'^each opponent chooses fame or fortune\. for each player who chose fame, .+?\. untap those creatures .+?\. for each player who chose fortune, you draw a card and create a Treasure token$', re.I)
_CAPSTONE = re.compile(r'^exile cards from the top of your library until you exile cards with total mana value (?P<n>\d+) or greater\. you may cast any number of spells from among them without paying their mana costs$', re.I)
_SOLSTICE = re.compile(r"^exile cards from the top of your library until you exile a nonland card\. you may cast that card without paying its mana cost if the spell's mana value is less than the number of Mountains you control\. "
                       r"if you don't cast that card this way, put it into your hand$", re.I)
_WHISTLE = re.compile(r'^whistle$', re.I)
_SNATCH = re.compile(r"^exile target instant or sorcery card from an opponent's graveyard\. you may cast it this turn, and mana of any type can be spent to cast that spell\. if that spell would be put into a graveyard, exile it instead$", re.I)
_BALANCE = re.compile(r'^(?:you may )?reveal the top card of your library\. if you do, you may cast that card without paying its mana cost if the two spells have the same mana value$', re.I)
_EMBLEM = re.compile(r'^you get an emblem with "(?P<text>[^"]+?)\.?"?$', re.I)
_CURSE_GOLD = re.compile(r'^create a Gold token\. each opponent attacking that player does the same$', re.I)
_EXILED_FROM = 'cards are put into exile from your library and/or your graveyard, put a +1/+1 counter on'
_PASSIVE = (
    re.compile(r'^this spell costs \{X\} less to cast, where X is the greatest number of artifacts an opponent controls$', re.I),       # engine.assist.table._reduction
    re.compile(r'^treasures you control have "\{T\}, sacrifice ~: add two mana of any one color\."$', re.I),                              # engine.assist.table.gather
    re.compile(r'^whenever one or more cards are put into exile from your library and/or your graveyard, put a \+1/\+1 counter on ~$', re.I),      # own_exiled
    re.compile(r"^~ can't attack a player it has already attacked this turn$", re.I),                                                       # turn.stage_combat
    re.compile(r'^equipped creature has nonbasic landwalk$', re.I),                                                                       # view.walk_past
    re.compile(r'^the first spell you cast each turn that mana from a treasure was spent to cast has cascade$', re.I),                       # turn: rain
)
V._NEW_COUNTS['richer foes'] = lambda view, seat, arg: sum(
    1 for other in view.opponents(seat) if other.life > view.seats[(view.__dict__.get('event') or {}).get('player', other.seat)].life)
_PER_FOE = re.compile(r'^for each opponent, exile up to one target (?P<what>.+?) that player controls until ~ leaves the battlefield$', re.I)


def _treasure(count=1):
    return E('tokens', amount=count, token={**C.parse_effect('Create a Treasure token').token, 'count': count})


def _token(text):
    return C.parse_effect(text[:1].upper() + text[1:])


def grouped(sentences, position):
    """([Effect], quantas frases usou), ou (None, 0)."""
    for size in (4, 3, 2, 1):
        if position + size <= len(sentences):
            found = _read('. '.join(sentences[position:position + size]), size)
            if found:
                return found, size
    return None, 0


def _read(text, size):
    match = _TOP.match(text)
    if match:
        may, whose = _MAY.match(match.group('rest')), match.group('whose').lower()
        if not may or whose.startswith('that') and not P.knows('player'):
            return None
        who = {'that': 'event', 'targ': 'target'}.get(whose[:4]) or ('each_opp' if 'opponent' in whose else 'each_player')
        loot = E('loot', amount=1, who=who, how=may.group('how').lower(), to='free' if may.group('free') else 'wild' if may.group('wild') else '')
        return ([_treasure()] if match.group('coin') else []) + [loot]
    match = _MANY.match(text)
    if match and P.knows('amount'):
        may = _MAY.match(match.group('rest'))
        return [E('loot', amount=0, who='you', how=may.group('how').lower())] if may and not may.group('free') else None
    match = _OR_ELSE.match(text)
    if match:
        other = C.parse_effect(match.group('else'))
        return [E('loot', amount=1, who='you', how='cast', riders=[other])] if other else None
    match = _TWO_WAYS.match(text)
    if match:
        land, other = _token(match.group('land')), _token(match.group('other'))
        return [E('loot', amount=C.number(match.group('n')), who='you', how='play', modes=[[land], [other]])] if land and other else None
    if _TREASURES_FOR.match(text) and P.knows('player'):
        return [E('hoard', count=('their artifacts', '', 0))]
    match = _DIE.match(text)
    if match:
        return [E('hoard', take=int(match.group('die')))]
    match = _WIN.match(text)
    if match:
        if not match.group('n'):
            return [E('win')]
        least = need('you control %s or more %s' % (match.group('n'), match.group('what')))
        return [E('win', need=least)] if least else None
    match = _KILL_GAIN.match(text)
    if match:
        return [E('feast', how='exile' if text[:5].lower() == 'exile' else 'destroy', to=match.group('stat').lower(), target=F(types=('creature',), others=True))]
    match = _INSTEAD.match(text)
    if match:
        need, plain, more = C.read_need(match.group('need')), _token(match.group('plain')), _token(match.group('more'))
        return [E('either', count=need, modes=[[more], [plain]])] if need and plain and more else None
    match = _PER_FOE.match(text)
    if match:
        jail = C.parse_effect('Exile target %s an opponent controls until ~ leaves the battlefield' % match.group('what'))
        return [E('perfoe', riders=[replace(jail, optional=True)])] if jail else None
    match = _MUSTER.match(text)
    if match and P.knows('defending'):
        return [E('muster', target=F(subtypes=(match.group('what').capitalize(),), controller='you'))]
    if re.match(r'^gain control of all artifacts that player controls$', text, re.I) and P.knows('player'):
        return [E('pillage', target=F(types=('artifact',)))]
    match = _REDIG.match(text)
    if match:
        what = match.group('what').lower()
        return [E('redig', how='same' if 'shares' in what else 'creature' if what.startswith('creature') else 'nonland' if what.startswith('nonland') else 'permanent')]
    if _DISCARDS.match(text) and not P.knows('player'):
        return [E('empty_hit', amount=C.number(_DISCARDS.match(text).group('n')))]
    if _BALANCE.match(text) and P.knows('spell'):
        return [E('balance', optional=True)]
    match = _EMBLEM.match(text)
    if match:
        return [E('emblem', how=match.group('text'))]
    match = _CAPSTONE.match(text)
    if match:
        return [E('capstone', amount=int(match.group('n')))]
    for pattern, kind in ((_BURN_EXILE, 'burn_exile'), (_SPOTLIGHT, 'spotlight'), (_SOLSTICE, 'solstice'), (_WHISTLE, 'whistle'), (_SNATCH, 'snatch'), (_CURSE_GOLD, 'curse_gold')):
        if pattern.match(text):
            return [E(kind)]
    for pattern, kind in ((_HORN, 'horn'), (_OOZE, 'ooze'), (_TRUTHS, 'truths'), (_CYCLE_HAND, 'cycle_hand')):
        if pattern.match(text):
            return [E(kind)]
    return [E('hellkite', optional=True)] if text.lower() == 'hellkite' else None


def need(text):
    """Condicoes daqui ("Activate only if you created a token this turn")."""
    if re.match(r'^you created a token this turn$', text.strip(), re.I):
        return ('at least', ('made tokens', '', 0), 1)
    if text.strip().lower() == 'no opponent has more life than that player':
        return ('at most', ('richer foes', '', 0), 0)
    match = re.match(r'^you control (twenty|thirty|fifty) or more (artifact|creature)s$', text.strip(), re.I)
    if match:
        return ('at least', ('perms', replace(P.group(match.group(2).lower()), controller='you'), 0), WORDS[match.group(1).lower()])
    return None


_XORN = re.compile(r'^if you would create one or more treasure tokens, instead create those tokens plus an additional treasure token$', re.I)
_MANUFACTOR = re.compile(r'^if you would create a clue, food, or treasure token, instead create one of each$', re.I)
_VISITOR = re.compile(r'^if one or more artifact tokens would be created under your control, that many 5/5 red dragon creature tokens with flying are created instead$', re.I)
_SWAPS = (('xorn', _XORN), ('manufactor', _MANUFACTOR), ('visitor', _VISITOR))


def handled(line):
    bare = (line or '').strip()
    bare = bare if bare.endswith('."') else bare.rstrip('.')
    return any(pattern.match(bare) for _, pattern in _SWAPS) or any(pattern.match(bare) for pattern in _PASSIVE)


def _swap_kinds(perm):
    if perm.face_down or 'oken' not in (perm.info.text or ''):
        return ()
    lines = [line.rstrip('.') for line in C.clean_text(perm.info.text, perm.info.name)]
    return [kind for kind, pattern in _SWAPS if any(pattern.match(line) for line in lines)]


def swapped(view, token):
    """As fichas que entram no lugar desta: [ficha, ...]. O dono dos efeitos escolhe a ordem: Xorn, Manufactor e so no fim o dragao."""
    if 'Artifact' not in token.get('type', '') or token.get('name') not in C._NAMED_TOKENS and 'Creature' in token.get('type', ''):
        return [token]
    have = [kind for perm in view.of(view.me) for kind in _swap_kinds(perm)]
    if not have:
        return [token]
    bag = [dict(token)]
    if 'manufactor' in have and token['name'] in ('Treasure', 'Food', 'Clue'):
        times = 3 ** (have.count('manufactor') - 1)            # o segundo Manufactor troca cada uma das tres de novo
        bag = [{**C.parse_effect('Create a %s token' % name).token, 'count': token['count'] * times, 'tapped': token.get('tapped')} for name in ('Treasure', 'Food', 'Clue')]
    for item in bag:
        if item['name'] == 'Treasure':
            item['count'] += have.count('xorn')
    if 'visitor' in have:
        dragon = C.parse_effect('Create a 5/5 red Dragon creature token with flying').token
        return [{**dragon, 'count': sum(item['count'] for item in bag)}]
    return bag


# ==================================================================== aplicar
def _top(view, seat, amount):
    from game.models import GameObject
    return V.zone_cards(view, list(GameObject.objects.filter(game=view.game, owner=view.seats[seat].gp, zone='library').order_by('zone_position')[:amount]), seat)


def _spare(view):
    return sum(max(1, perm.info.mana_amount) for perm in view.of(view.me) if perm.info.is_mana_source and not perm.tapped)


def _targets(view, effect, event):
    if effect.who == 'you':
        return [view.me]
    if effect.who == 'event':
        seat = (event or {}).get('player')
        return [seat] if seat in view.seats and view.seats[seat].alive and seat != view.me else []
    foes = [other.seat for other in view.opponents()]
    if effect.who == 'target':
        return sorted(foes, key=lambda seat: -view.seats[seat].library_count)[:1]
    return foes + ([view.me] if effect.who == 'each_player' else [])


def _victims(view, seat, value):
    return [perm for perm in view.of(seat) if not perm.is_land and int(perm.info.cmc or 0) == value and not perm.has('indestructible')]


def hellkite_choice(brain, view, seat):
    """(X, valor, alvos): o X que mais tira de quem levou o dano, com a mana que sobrou."""
    best = (0, 0.0, [])
    for x in range(0, _spare(view) + 1):
        hit = _victims(view, seat, x)
        worth = sum(brain.target_value(view, perm) for perm in hit) - 0.25 * x
        if hit and worth > best[1]:
            best = (x, worth, hit)
    return best


def _myrs(view, effect):
    return [perm for perm in view.creatures(view.me) if not perm.tapped and perm.id != str(view.own_id or '') and V.has_subtype(perm, effect.target.subtypes)]


def _dead_weight(view):
    """O que da mao vale trocar por outra carta: o que o bot nao joga, terreno de sobra e o que esta longe de poder pagar."""
    lands = len(view.lands(view.me))
    away, kept = [], 0
    for card in view.hand:
        if card.id == view.own_id:
            continue
        if card.info.is_land:
            kept += 1
            if lands + kept > 6:
                away.append(card)
        elif not card.info.playable and not card.info.reactive or card.info.cmc > lands + 3:
            away.append(card)
    return away


def _colors(view):
    found = set()
    for perm in view.of(view.me):
        if perm.is_land or perm.info.is_mana_source:
            text = perm.info.text or ''
            found |= set(re.findall(r'\{([WUBRG])\}', text)) | {color for word, color in _BASICS.items() if word in perm.info.type_line}
            if 'any color' in text or 'any type' in text:
                return 3
    return min(3, len(found)) or 1


class Plunder:
    """Aplicadores (mistura de families.Families)."""
    def do_loot(self, effect, spell):
        view = self.view()
        amount = effect.amount or int((self.event or {}).get('amount') or 0)
        cards = []
        for seat in _targets(view, effect, self.event):
            for card in _top(view, seat, amount):
                self.show(card)
                self.ok('move_card', {'object_id': card.id, 'zone': 'exile'})
                cards.append(card)
                if effect.who != 'you':
                    self.parts.append('exilou %s do topo de %s' % (card.name, self.nick(view, seat) if seat != self.seat else 'sua biblioteca'))
        if not cards:
            return
        if effect.who == 'you':
            self.parts.append('exilou do topo %s' % ', '.join(card.name for card in cards))
        self.own_exiled(sum(card.seat == self.seat for card in cards))
        played = self.play_exiled(cards, lands=effect.how == 'play', wild=effect.to == 'wild', free=effect.to == 'free')
        if effect.riders and not played:
            for other in effect.riders:
                self.one(other, spell)
        for wanted, mode in zip((True, False), effect.modes):
            if any(card.info.is_land == wanted for card in cards):
                for other in mode:
                    self.one(other, spell)

    def do_hoard(self, effect, spell):
        if effect.take:
            many = self.brain.rng.randint(1, effect.take)
            self.parts.append('rolou %d no d%d' % (many, effect.take))
        else:
            many = V.count_value(self.view(), self.seat, effect.count)
        if many:
            self.do_tokens(_treasure(many), spell)

    def do_win(self, effect, spell):
        view = self.view()
        self.parts.append('VENCEU A PARTIDA pelo efeito de %s' % self.source)
        for other in view.opponents():
            self.life(other.seat, -max(1, other.life))

    def do_feast(self, effect, spell):
        from .effects import remove_perm
        view = self.view()
        target = self.brain.removal_target(view, E('remove', how=effect.how, target=effect.target))
        if target is None or target.id == self.self_id:
            return
        self.show(target)
        remove_perm(self.actor, target, effect.how, self.inner)
        gain = max(0, target.toughness if effect.to == 'toughness' else target.power)
        self.life(self.seat, gain)
        self.parts.append('%s %s e ganhou %d de vida' % ('exilou' if effect.how == 'exile' else 'destruiu', target.name, gain))

    def do_pillage(self, effect, spell):
        view = self.view()
        seat = (self.event or {}).get('player')
        taken = [perm for perm in view.of(seat) if V.filter_match(effect.target, perm, self.seat)] if seat in view.seats and seat != self.seat else []
        for perm in taken:
            self.ok('move_card', {'object_id': perm.id, 'zone': 'battlefield', 'target_seat': self.seat})
            self.show(perm)
        if taken:
            from .effects import some_names
            S.mark_fresh(self.game_id, self.seat, [perm.id for perm in taken])
            self.parts.append('tomou o controle dos artefatos de %s: %s' % (self.nick(view, seat), some_names(taken, 8)))

    def do_hellkite(self, effect, spell):
        from .effects import remove_perm, some_names
        from .mana import pay_cost
        view = self.view()
        seat = (self.event or {}).get('player')
        if seat not in view.seats or seat == self.seat:
            return
        x, worth, hit = hellkite_choice(self.brain, view, seat)
        if worth < HELLKITE_MIN or x and not pay_cost(self.actor, view.game, '{%d}' % x, self.source, inner=self.inner, once=True):
            return
        for perm in hit:
            self.show(perm)
            remove_perm(self.actor, perm, 'destroy', self.inner)
        self.parts.append('pagou X = %d e destruiu %s' % (x, some_names(hit, 8)))

    def do_muster(self, effect, spell):
        from .effects import pump_perm
        view = self.view()
        view.own_id = str(self.self_id or '')
        ready, me = _myrs(view, effect), view.perm(self.self_id)
        seat = (self.event or {}).get('player')
        if not ready or me is None or seat not in view.seats:
            return
        self.ok('bot_tap', {'object_ids': [perm.id for perm in ready], 'tapped': True})
        pump_perm(self.game_id, me.id, view.turn, len(ready), 0)
        self.life(seat, -len(ready))
        self.parts.append('virou %d %s: +%d/+0 e %d de dano em %s' % (len(ready), effect.target.subtypes[0], len(ready), len(ready), self.nick(view, seat)))

    def do_horn(self, effect, spell):
        view = self.view()
        tribe = (view.seat_state().get('chosen') or {}).get(str(self.self_id))
        top = V.library_cards(view)[:1]
        if tribe and top and top[0].info.is_creature and (top[0].info.every_type or V.has_subtype(top[0], (tribe,))):
            self.show(top[0])
            self.ok('move_card', {'object_id': top[0].id, 'zone': 'hand'})
            self.parts.append('revelou %s do topo e pôs na mão' % top[0].name)

    def do_ooze(self, effect, spell):
        view = self.view()
        card = ooze_choice(view)
        if card is None:
            return
        self.show(card)
        self.ok('move_card', {'object_id': card.id, 'zone': 'exile'})
        self.parts.append('exilou %s do cemitério' % card.name)
        if card.info.is_creature:
            self.do_counters(E('counters', amount=1, on='self'), spell)
            self.life(self.seat, 1)

    def do_truths(self, effect, spell):
        many = _colors(self.view())
        self.do_draw(E('draw', amount=many), spell)
        self.life(self.seat, -many)
        self.parts.append('perdeu %d de vida' % many)

    # ---- o que acompanha a remocao ou o dano que acabou de acontecer
    def do_redig(self, effect, spell):
        from .actor import actor_for_seat
        from game.models import GameObject
        view, lost = self.view(), self.that
        if lost is None or not view.seats[lost.seat].alive:
            return
        owner, found, away = view.seats[lost.seat], None, []
        library = GameObject.objects.filter(game=view.game, owner=owner.gp, zone='library').order_by('zone_position')
        for card in V.zone_cards(view, list(library), lost.seat):
            types = card.info.types
            if (card.info.is_creature if effect.how == 'creature' else card.info.is_permanent and (
                    effect.how == 'permanent' or effect.how == 'nonland' and not card.info.is_land
                    or effect.how == 'same' and bool(set(types) & set(lost.types) & {'creature', 'artifact', 'enchantment', 'land', 'planeswalker', 'battle'}))):
                found = card
                break
            away.append(card)
        other = actor_for_seat(view.game, lost.seat)
        if found is not None:
            self.show(found)
            other.ok('move_card', {'object_id': found.id, 'zone': 'battlefield'}, inner=self.inner)
        for card in away:
            other.ok('put_bottom', {'object_id': card.id}, inner=self.inner)
        self.parts.append('%s revelou %d do topo e %s' % (owner.nickname, len(away) + (found is not None), 'pôs %s em campo' % found.name if found is not None else 'não achou nada'))

    def do_burn_exile(self, effect, spell):
        from game.models import GameObject
        hit = self.that
        if hit is not None and not hit.is_token and GameObject.objects.filter(pk=hit.id, zone='graveyard').exists():
            self.ok('move_card', {'object_id': hit.id, 'zone': 'exile'})
            self.parts.append('%s foi para o exílio' % hit.name)

    def do_empty_hit(self, effect, spell):
        """"That player discards two cards", depois do dano: quem levou o dano."""
        if self.hit_seat is not None:
            before, self.event = self.event, {**(self.event or {}), 'player': self.hit_seat}
            try:
                self.do_strip(E('strip', amount=effect.amount, who='event'), spell)
            finally:
                self.event = before

    # ---- o que as cartas do Ragavan pedem
    def do_snatch(self, effect, spell):
        from game.models import GameObject
        from .gadgets import _graves
        from .families import free_ok
        from .mana import Wallet
        view = self.view()
        room = Wallet(view.game, self.actor.gp).capacity
        pile = [card for seat, card in _graves(view) if card.seat != self.seat and card.info.types & {'instant', 'sorcery'}]
        ready = [card for card in pile if free_ok(card.info) and card.info.cmc <= room]
        card = max(ready or pile, key=lambda card: card.info.cmc, default=None)
        if card is None:
            return
        self.show(card)
        self.ok('move_card', {'object_id': card.id, 'zone': 'exile'})
        self.parts.append('exilou %s do cemitério' % card.name)
        if self.play_exiled([card], lands=False, wild=True) and GameObject.objects.filter(pk=card.id, zone='graveyard').exists():
            self.ok('move_card', {'object_id': card.id, 'zone': 'exile'})

    def do_balance(self, effect, spell):
        from .families import free_ok, free_worth
        view = self.view()
        top = V.library_cards(view)[:1]
        if not top:
            return
        self.show(top[0])
        same = not top[0].info.is_land and top[0].info.cmc == int((self.event or {}).get('mv') or 0)
        self.parts.append('revelou %s do topo' % top[0].name)
        if same and free_ok(top[0].info) and free_worth(self.brain, view, top[0]) > 0:
            self.cast_free(top[0], 'conjurou %s sem pagar' % top[0].name)

    def do_emblem(self, effect, spell):
        name = 'Emblema de %s' % self.source.split(',')[0]
        text = effect.how[:1].upper() + effect.how[1:].replace('this emblem', name) + '.'
        self._make_tokens({'name': name, 'type': 'Emblem', 'power': '', 'toughness': '', 'colors': '',
                           'abilities': text, 'count': 1, 'row': 'enchantments'})
        self.parts.append('ganhou o emblema: %s' % text)

    def do_curse_gold(self, effect, spell):
        """Um Ouro para mim, e um para quem atacou, se for um oponente meu."""
        gold = {'name': 'Gold', 'type': 'Token Artifact', 'power': '', 'toughness': '', 'colors': '', 'count': 1, 'row': 'artifacts',
                'abilities': 'Sacrifice this artifact: Add one mana of any color.'}
        gold = (C.parse_effect('Create a Gold token') or E('tokens')).token or gold
        self.do_tokens(E('tokens', amount=1, token={**gold, 'count': 1}), spell)
        who = (self.event or {}).get('who')
        if who is not None and who != self.seat:
            self.make_tokens({**gold, 'count': 1}, for_seat=who)
            self.parts.append('%s também criou um Ouro' % self.nick(self.view(), who))

    def own_exiled(self, many=1):
        """Cartas do meu deck ou cemiterio foram para o exilio: Laelia cresce."""
        if many:
            for perm in self.view().of(self.seat):
                if _EXILED_FROM in (perm.info.text or ''):
                    self.ok('bot_tap', {'object_ids': [], 'counter': {'object_id': perm.id, 'type': '+1/+1', 'value': int((perm.counters or {}).get('+1/+1') or 0) + 1}})
                    self.parts.append('%s ganhou um marcador +1/+1' % perm.name)

    # ---- do topo do proprio deck
    def do_spotlight(self, effect, spell):
        """Cada oponente escolhe: sem criatura, fama nao lhe custa nada; com criatura, dar uma carta e um Tesouro sai mais barato."""
        view = self.view()
        paid = [other for other in view.opponents() if view.creatures(other.seat)]
        for other in view.opponents():
            self.parts.append('%s escolheu %s' % (other.nickname, 'fortuna' if other in paid else 'fama'))
        if paid:
            self.do_draw(E('draw', amount=len(paid)), spell)
            self.do_tokens(_treasure(len(paid)), spell)

    def _exile_until(self, done):
        cards = []
        for card in V.library_cards(self.view()):
            self.show(card)
            self.ok('move_card', {'object_id': card.id, 'zone': 'exile'})
            cards.append(card)
            if done(cards):
                break
        self.parts.append('exilou do topo %s' % ', '.join(card.name for card in cards[-6:]) if cards else 'não havia carta no topo')
        self.own_exiled(len(cards))
        return cards

    def do_capstone(self, effect, spell):
        cards = self._exile_until(lambda cards: sum(card.info.cmc for card in cards) >= effect.amount)
        self.play_exiled([card for card in cards if not card.info.is_land], lands=False, free=True)

    def do_solstice(self, effect, spell):
        cards = self._exile_until(lambda cards: not cards[-1].info.is_land)
        if not cards or cards[-1].info.is_land:
            return
        card, view = cards[-1], self.view()
        hills = sum(1 for perm in view.lands(view.me) if V.has_subtype(perm, ('Mountain',)))
        if card.info.cmc < hills and self.play_exiled([card], lands=False, free=True):
            return
        self.ok('move_card', {'object_id': card.id, 'zone': 'hand'})
        self.parts.append('pôs %s na mão' % card.name)

    def do_whistle(self, effect, spell):
        found = next((card for card in V.library_cards(self.view()) if card.info.is_creature), None)
        self.do_seek(E('seek', target=F(types=('creature',)), to='hand'), spell)
        if found is not None and found.info.cmc:
            self.do_counters(E('counters', amount=found.info.cmc, on='target'), spell)

    def do_cycle_hand(self, effect, spell):
        view = self.view()
        view.own_id = str(self.self_id or '')
        away = _dead_weight(view)
        for card in away:
            self.ok('put_bottom', {'object_id': card.id})
        self.parts.append('pôs %d da mão no fundo' % len(away))
        self.do_draw(E('draw', amount=len(away) + 1), spell)


def ooze_choice(view):
    from .gadgets import _graves
    piles = [card for _, card in _graves(view) if card.info.is_creature]
    return max(piles, key=lambda card: (card.seat != view.me, card.info.cmc), default=None)


def value(brain, view, effect, spell=True):
    kind, event = effect.kind, view.__dict__.get('event') or {}
    if kind == 'loot':
        if effect.who == 'you' and view.my.library_count <= max(2, effect.amount) + 1:
            return -5.0
        many = max(1, len(_targets(view, effect, event)) if effect.who != 'event' else 1) * max(1, effect.amount or int(event.get('amount') or 2))
        each = 2.2 if effect.to == 'free' else 0.9 if _spare(view) >= 4 else 0.5
        return each * min(many, 5) + (0.6 if effect.riders or effect.modes else 0.0)
    if kind == 'hoard':
        return 1.0 * min(6, (effect.take + 1) / 2 if effect.take else V.count_value(view, view.me, effect.count) if event else 3)
    if kind == 'win':
        return 50.0
    if kind == 'redig':
        return -1.6
    if kind == 'snatch':
        from .gadgets import _graves
        return 2.0 if any(card.seat != view.me and card.info.types & {'instant', 'sorcery'} for _, card in _graves(view)) else 0.0
    if kind in ('balance', 'curse_gold'):
        return 0.9
    if kind == 'emblem':
        return 7.0
    if kind == 'burn_exile':
        return 0.1
    if kind == 'empty_hit':
        return 0.9 * effect.amount if any(other.hand_count for other in view.opponents()) else 0.0
    if kind == 'spotlight':
        return 1.9 * sum(1 for other in view.opponents() if view.creatures(other.seat))
    if kind in ('capstone', 'solstice', 'whistle'):
        return {'capstone': 4.0, 'solstice': 2.0, 'whistle': 2.8}[kind] if view.my.library_count > 12 else -5.0
    if kind == 'feast':
        target = brain.removal_target(view, E('remove', how=effect.how, target=effect.target))
        return brain.target_value(view, target) + 0.5 if target is not None else 0.0
    if kind == 'pillage':
        seat = event.get('player')
        rows = view.of(seat) if seat in view.seats else [perm for other in view.opponents()[:1] for perm in view.of(other.seat)]
        return 1.5 * min(6, sum(1 for perm in rows if 'artifact' in perm.info.types))
    if kind == 'hellkite':
        seat = event.get('player')
        return hellkite_choice(brain, view, seat)[1] if seat in view.seats else 2.0
    if kind == 'muster':
        return 0.8 * len(_myrs(view, effect))
    if kind == 'horn':
        return 0.8
    if kind == 'ooze':
        return 0.9 if ooze_choice(view) is not None else 0.0
    if kind == 'truths':
        many = _colors(view)
        return many * 1.0 - 0.3 * many if view.my.life > many + 5 and view.my.library_count > many + 1 else -5.0
    if kind == 'cycle_hand':
        many = len(_dead_weight(view))
        return 0.9 + 0.8 * many if many and view.my.library_count > many + 2 else -99.0
    return None
