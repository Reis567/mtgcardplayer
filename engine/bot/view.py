"""BOT: o que o bot ve da mesa, lido do banco agora.

Sem trapaca: do que e escondido o bot so le a PROPRIA mao. Das maos e bibliotecas dos outros
entra apenas a quantidade (que e publica na mesa). A biblioteca do bot so e lida por effects.py
quando uma carta manda procurar nela.
"""
from dataclasses import dataclass, field

from . import cards as C
from .combat import Unit

BOT_KEY = 'bot'            # onde o estado dos bots mora em Game.table_state
_SYMBOL = __import__('re').compile(r'\{([^}]+)\}')
_PLUS, _MINUS = '+1/+1', '-1/-1'


@dataclass
class Perm:
    """Uma carta ou ficha, com o que vale agora (marcadores, anexos e bonus ja somados)."""
    id: str
    name: str
    info: C.CardInfo
    seat: int                 # quem controla
    owner_seat: int
    zone: str = 'battlefield'
    tapped: bool = False
    counters: dict = field(default_factory=dict)
    is_commander: bool = False
    is_token: bool = False
    face_down: bool = False
    power: int = 0
    toughness: int = 0
    keywords: frozenset = frozenset()
    fresh: bool = False       # entrou neste turno (enjoo de invocacao), so se sabe das cartas dos bots
    locked: bool = False      # aura do tipo Pacifism presa nela
    attached_to: str = ''
    attachments: list = field(default_factory=list)
    image: str = ''
    tax: int = 0              # imposto de comandante (na zona de comando)
    card_id: object = None
    colors: str = ''
    unknown: frozenset = frozenset()   # 'power' / 'toughness' que o texto define e o bot nao sabe calcular (valor = palpite)

    def dies_to(self, amount):
        """Este dano mata a criatura pela conta? Resistencia desconhecida nunca e dada por morta."""
        return 'toughness' not in self.unknown and self.toughness <= amount

    @property
    def is_creature(self):
        return self.face_down or self.info.is_creature

    @property
    def is_land(self):
        return not self.face_down and self.info.is_land

    def has(self, keyword):
        return keyword in self.keywords

    @property
    def loyalty(self):
        """Lealdade agora: o marcador, ou a impressa se a mesa ainda nao tem marcador."""
        if 'loyalty' in self.counters:
            return _count(self.counters.get('loyalty'))
        return self.info.loyalty

    @property
    def can_attack(self):
        return (self.is_creature and not self.tapped and not self.locked and not self.has('defender')
                and (not self.fresh or self.has('haste')) and self.power > 0)

    @property
    def can_block(self):
        return self.is_creature and not self.tapped and not self.locked and not self.has('cant_block')

    def unit(self, value=0.0):
        return Unit(id=self.id, name=self.name, power=self.power, toughness=self.toughness, keywords=self.keywords,
                    seat=self.seat, tapped=self.tapped, is_commander=self.is_commander, is_token=self.is_token,
                    value=value, can_attack=self.can_attack, can_block=self.can_block, image=self.image,
                    unknown=self.unknown)


@dataclass
class Seat:
    seat: int
    gp: object                # GamePlayer
    nickname: str
    life: int
    alive: bool
    is_bot: bool
    level: str = ''
    hand_count: int = 0
    library_count: int = 0
    commander_damage: dict = field(default_factory=dict)   # id do comandante -> dano recebido

    @property
    def worst_commander_damage(self):
        return max(self.commander_damage.values(), default=0)


@dataclass
class Table:
    game: object
    turn: int
    phase: str
    active_seat: int
    seats: dict                # assento -> Seat
    field: list                # todas as permanentes do campo (Perm)
    me: int = None             # assento de quem olha
    hand: list = field(default_factory=list)       # so a mao de `me`
    command: list = field(default_factory=list)
    graveyard: list = field(default_factory=list)
    state: dict = field(default_factory=dict)      # table_state['bot']
    hand_has_play: bool = False                    # ha carta na mao que a mana do turno paga (quem preenche e turn.py)
    cards: dict = field(default_factory=dict)      # cartas ja carregadas (id -> Card), para montar outras zonas
    seat_of: dict = field(default_factory=dict)    # id do GamePlayer -> assento
    source_id: str = ''                            # a permanente cuja habilidade esta sendo avaliada (brains.ability_value)
    source_cost: int = 0                           # quanta mana ela custa
    _library: list = None                          # a propria biblioteca, lida so quando uma carta manda procurar nela

    @property
    def turn_of_mine(self):
        """Em que turno proprio o jogador esta (1, 2, 3...)."""
        return (max(self.turn, 1) - 1) // max(1, len(self.seats)) + 1

    def of(self, seat):
        return [perm for perm in self.field if perm.seat == seat]

    def creatures(self, seat):
        return [perm for perm in self.field if perm.seat == seat and perm.is_creature]

    def lands(self, seat):
        return [perm for perm in self.field if perm.seat == seat and perm.is_land]

    def opponents(self, seat=None):
        seat = self.me if seat is None else seat
        return [other for other in self.seats.values() if other.seat != seat and other.alive]

    def perm(self, perm_id):
        perm_id = str(perm_id)
        return next((perm for perm in self.field if perm.id == perm_id), None)

    @property
    def my(self):
        return self.seats[self.me]

    def seat_state(self, seat=None):
        seat = self.me if seat is None else seat
        return ((self.state.get('seats') or {}).get(str(seat))) or {}


def bot_state(table_state):
    saved = (table_state or {}).get(BOT_KEY)
    return saved if isinstance(saved, dict) else {}


def _token_info(obj):
    return C.read_token(obj.token_name, obj.token_type, obj.token_abilities, obj.token_power, obj.token_toughness,
                        obj.token_colors)


def info_of(obj, card=None):
    """CardInfo da face que esta valendo para este objeto."""
    card = card if card is not None else obj.card
    if card is None:
        return _token_info(obj)
    if obj.is_token and obj.token_type:
        # Ficha de copia: a mesa guarda nome, tipo e texto da face copiada
        return C.read(obj.token_name or card.name, obj.token_type, obj.token_abilities or '', '', 0,
                      obj.token_power, obj.token_toughness, obj.token_colors or '')
    back = bool(obj.is_transformed and card.is_double_faced() and card.back_face_name)
    return C.read_card(card, back=back)


_FACE_DOWN = C.read('Carta virada para baixo', 'Creature', '', '', 0, '2', '2')


def read_table(game, me=None, cards=None):
    """Monta a Table. `me` e o assento do bot que vai decidir (so a mao dele entra)."""
    from django.db.models import Count
    from game.models import GameObject

    table_state = game.table_state or {}
    state = bot_state(table_state)
    seat_states = state.get('seats') or {}
    seats, seat_of = {}, {}
    for gp in game.players.select_related('player').all():
        profile = gp.player
        seats[gp.seat_position] = Seat(
            seat=gp.seat_position, gp=gp, nickname=profile.nickname, life=gp.life, alive=gp.is_alive,
            is_bot=bool(getattr(profile, 'is_bot', False)), level=getattr(profile, 'bot_level', '') or '',
            commander_damage={key: int(value or 0) for key, value in
                              ((table_state.get('cmd_damage') or {}).get(str(gp.seat_position)) or {}).items()},
        )
        seat_of[gp.id] = gp.seat_position
    for row in GameObject.objects.filter(game=game, zone__in=('hand', 'library')).values(
            'owner_id', 'zone').annotate(total=Count('id')):
        seat = seats.get(seat_of.get(row['owner_id']))
        if seat is not None:
            if row['zone'] == 'hand':
                seat.hand_count = row['total']
            else:
                seat.library_count = row['total']

    objects = list(GameObject.objects.filter(game=game, zone='battlefield'))
    mine = []
    if me is not None and me in seats:
        mine = list(GameObject.objects.filter(game=game, owner=seats[me].gp, zone__in=('hand', 'command', 'graveyard')))
    if cards is None:
        from realtime.consumers import cached_cards   # o mesmo guardado de cartas que a mesa usa
        cards = cached_cards(obj.card_id for obj in objects + mine)

    links = table_state.get('attach') or {}
    fresh = {str(seat): set(saved.get('fresh') or ()) for seat, saved in seat_states.items() if isinstance(saved, dict)}
    # Bonus de uma criatura so ate o fim do turno (Giant Growth do bot): {id: {turn, power, toughness, keywords}}
    pumped = {str(key): value for key, value in (state.get('pump') or {}).items()
              if isinstance(value, dict) and value.get('turn') == game.turn_number}
    # O que o bot escolheu quando a permanente entrou (cor, tipo de criatura): {id da permanente: escolha}
    chosen = {}
    for saved in seat_states.values():
        if isinstance(saved, dict) and isinstance(saved.get('chosen'), dict):
            chosen.update(saved['chosen'])
    temp = {str(seat): saved.get('temp') for seat, saved in seat_states.items()
            if isinstance(saved, dict) and isinstance(saved.get('temp'), dict)
            and saved['temp'].get('turn') == game.turn_number}

    def make(obj):
        card = cards.get(obj.card_id) if obj.card_id else None
        face_down = bool(obj.is_face_down and obj.zone == 'battlefield')
        info = _FACE_DOWN if face_down else info_of(obj, card)
        seat = seat_of.get(obj.controller_id)
        image = ''
        if card is not None and not face_down:
            back = bool(obj.is_transformed and card.is_double_faced() and card.back_face_name)
            image = (card.back_face_image_small if back else card.image_small) or ''
        return Perm(
            id=str(obj.id), name='Carta virada para baixo' if face_down else info.name, info=info, seat=seat,
            owner_seat=seat_of.get(obj.owner_id, seat), zone=obj.zone, tapped=obj.is_tapped,
            counters=dict(obj.counters or {}), is_commander=bool(obj.is_commander and not face_down),
            is_token=obj.is_token, face_down=face_down, power=info.power, toughness=info.toughness,
            keywords=info.keywords, image=image, card_id=obj.card_id, colors=info.colors,
            tax=2 * int(obj.commander_cast_count or 0) if obj.is_commander else 0,
        )

    field_perms = [perm for perm in (make(obj) for obj in objects) if perm.seat is not None]
    by_id = {perm.id: perm for perm in field_perms}
    for child, host in links.items():
        if child in by_id and host in by_id:
            by_id[child].attached_to = host
            by_id[host].attachments.append(by_id[child])
    lords = {}          # "Other Elves you control get +1/+1": {assento: [permanentes]}
    for perm in field_perms:
        if perm.info.lords and not perm.face_down:
            lords.setdefault(perm.seat, []).append(perm)
    # Hinos ("Creatures you control get +1/+1"), por quem controla
    anthems = {}
    for perm in field_perms:
        info = perm.info
        if perm.face_down or not (info.anthem_power or info.anthem_toughness or info.anthem_keywords
                                  or info.tribe_power or info.tribe_toughness or info.tribe_keywords):
            continue
        anthems.setdefault(perm.seat, []).append(perm)
    graves = []

    def graveyards():
        """(assento do dono, linha de tipo) de cada carta nos cemiterios; lido so se alguma carta contar isso."""
        if not graves:
            graves.append([(seat_of.get(owner), (type_line or '').lower()) for owner, type_line in
                           GameObject.objects.filter(game=game, zone='graveyard').values_list('owner_id', 'card__type_line')])
        return graves[0]

    def star_value(perm, kind, arg, plus):
        seat = perm.seat
        if kind == 'hand':
            total = seats[seat].hand_count if seat in seats else 0
        elif kind in ('control', 'field'):
            total = sum(1 for other in field_perms if not other.face_down and (kind == 'field' or other.seat == seat)
                        and (arg == 'permanent' or arg in other.info.types or arg in other.info.subtypes))
        elif kind in ('grave', 'graves'):
            total = sum(1 for owner, type_line in graveyards() if (kind == 'graves' or owner == seat) and arg in type_line)
        else:   # devocao: simbolos de mana das cores nos custos das permanentes que ele controla
            total = 0
            for other in field_perms:
                if other.seat != seat or other.face_down or other.is_token:
                    continue
                cost = (other.info.mana_cost or '').split(' // ')[0]
                total += sum(1 for symbol in _SYMBOL.findall(cost) if set(symbol.split('/')) & set(arg))
        return total + plus

    for perm in field_perms:
        if not perm.is_creature:
            continue
        info = perm.info
        if info.variable_pt and not perm.face_down:
            # Poder/resistencia com asterisco: o que da para contar e contado; o resto fica marcado como
            # desconhecido, com um palpite pelo custo no lugar do zero (a conta de combate nao mata por ele)
            for stat, kind, arg, plus in info.star:
                setattr(perm, stat, star_value(perm, kind, arg, plus))
            guess = max(1, min(int(info.cmc or 0), 6))
            for index, stat in enumerate(('power', 'toughness')):
                if stat in info.star_unknown:
                    setattr(perm, stat, info.star_fixed[index] + guess)
            perm.unknown = frozenset(info.star_unknown)
        power, toughness = perm.power, perm.toughness
        keywords = set(perm.keywords)
        plus = _count(perm.counters.get(_PLUS)) - _count(perm.counters.get(_MINUS))
        for extra in perm.attachments:
            if extra.info.attach_base:
                # Aura que troca o poder/resistencia base (Darksteel Mutation, Lignify): vale no lugar do impresso
                power, toughness = extra.info.attach_base
                perm.unknown = frozenset()
                if extra.info.attach_strip:
                    keywords = set()
        power += plus
        toughness += plus
        for extra in perm.attachments:
            power += extra.info.attach_power
            toughness += extra.info.attach_toughness
            if extra.info.attach_each:
                each_power, each_toughness, what = extra.info.attach_each
                amount = count_of(field_perms, extra.seat, what)
                power += each_power * amount
                toughness += each_toughness * amount
            keywords.update(extra.info.attach_keywords)
            if extra.info.attach_pacify:
                perm.locked = True
        for source in anthems.get(perm.seat, ()):
            if source.info.anthem_others and source.id == perm.id:
                continue
            power += source.info.anthem_power
            toughness += source.info.anthem_toughness
            keywords.update(source.info.anthem_keywords)
        for source in lords.get(perm.seat, ()):
            for others, flt, more_power, more_toughness, words in source.info.lords:
                if not (others and source.id == perm.id) and in_group(flt, perm):
                    power += more_power
                    toughness += more_toughness
                    keywords.update(words)
        for source in anthems.get(perm.seat, ()):
            # Hino do tipo escolhido (Vanquisher's Banner): so quando o bot anotou o tipo ao entrar
            tribe = chosen.get(source.id)
            if not tribe or not (source.info.tribe_power or source.info.tribe_toughness or source.info.tribe_keywords):
                continue
            if source.info.tribe_others and source.id == perm.id:
                continue
            if not (tribe in info.subtypes or info.every_type or (info.joins_type and chosen.get(perm.id) == tribe)):
                continue
            power += source.info.tribe_power
            toughness += source.info.tribe_toughness
            keywords.update(source.info.tribe_keywords)
        bonus = temp.get(str(perm.seat))
        if bonus:
            power += int(bonus.get('power') or 0)
            toughness += int(bonus.get('toughness') or 0)
            keywords.update(bonus.get('keywords') or ())
        bonus = pumped.get(perm.id)
        if bonus:
            power += int(bonus.get('power') or 0)
            toughness += int(bonus.get('toughness') or 0)
            keywords.update(bonus.get('keywords') or ())
        perm.power, perm.toughness, perm.keywords = max(0, power), toughness, frozenset(keywords)
        perm.fresh = perm.id in fresh.get(str(perm.seat), ())

    table = Table(game=game, turn=game.turn_number, phase=game.current_phase, active_seat=game.active_player_seat,
                  seats=seats, field=field_perms, me=me, state=state, cards=cards, seat_of=seat_of)
    for obj in mine:
        perm = make(obj)
        perm.seat = me
        if obj.zone == 'hand':
            table.hand.append(perm)
        elif obj.zone == 'command':
            table.command.append(perm)
        else:
            table.graveyard.append(perm)
    return table


def filter_match(flt, perm, me=None):
    """A permanente passa nas condicoes do filtro (tipo, quem controla, poder, valor de mana, cor, subtipo...)?

    Nao olha regra de alvo (resistencia a magia, manto) nem indestrutivel: isso e de quem mira ou destroi."""
    if flt is None:
        return True
    mine = perm.seat == me
    if flt.controller == 'opp' and mine:
        return False
    if flt.controller == 'you' and not mine:
        return False
    types = {'creature'} if perm.face_down else set(perm.info.types)
    if flt.types and not (set(flt.types) & types):
        return False
    if any(word in types for word in flt.exclude):
        return False
    if 'token' in flt.exclude and perm.is_token:
        return False
    if flt.combat:
        return False      # o bot aplica fora do combate: ninguem esta atacando ou bloqueando
    if flt.flying and not perm.has('flying'):
        return False
    if flt.power_min is not None and not (perm.is_creature and perm.power >= flt.power_min):
        return False
    if flt.power_max is not None and not (perm.is_creature and perm.power <= flt.power_max):
        return False
    if flt.toughness_max is not None and not (perm.is_creature and perm.toughness <= flt.toughness_max):
        return False
    if (flt.power_min is not None or flt.power_max is not None) and 'power' in perm.unknown:
        return False      # poder que o bot nao sabe calcular: nao afirma que passa
    if flt.toughness_max is not None and 'toughness' in perm.unknown:
        return False
    cmc = 0 if perm.is_token or perm.face_down else perm.info.cmc
    if flt.mv_max is not None and cmc > flt.mv_max:
        return False
    if flt.mv_min is not None and cmc < flt.mv_min:
        return False
    if flt.tapped is not None and perm.tapped != flt.tapped:
        return False
    if flt.not_colors and set(flt.not_colors) & set(perm.colors or ''):
        return False
    if flt.colors and not (set(flt.colors) & set(perm.colors or '')):
        return False
    if flt.legendary is not None and ('legendary' in types) != flt.legendary:
        return False
    if flt.needs and not set(flt.needs) <= types:
        return False
    if flt.subtypes and not has_subtype(perm, flt.subtypes):
        return False
    return True


def has_subtype(perm, subtypes):
    """Tem um destes subtipos? Changeling tem todos os de criatura."""
    if perm.face_down:
        return False
    if set(subtypes) & set(perm.info.subtypes):
        return True
    return perm.info.every_type and any(word not in C._NOT_CREATURE_TYPES for word in subtypes)


def in_group(flt, perm):
    """A criatura e do grupo de um hino (cards.CardInfo.lords)? So olha o que a carta diz: poder e palavras ainda mudam."""
    types = {'creature'} if perm.face_down else set(perm.info.types)
    if flt.subtypes and not has_subtype(perm, flt.subtypes):
        return False
    if flt.needs and not set(flt.needs) <= types:
        return False
    if flt.colors and not set(flt.colors) & set(perm.colors or ''):
        return False
    return flt.legendary is None or ('legendary' in types) == flt.legendary


def zone_cards(view, objects, seat=None):
    """Perm (so com o que a carta diz) de objetos fora do campo: biblioteca, cemiterio. Na ordem recebida."""
    from realtime.consumers import cached_cards
    seat = view.me if seat is None else seat
    missing = [obj.card_id for obj in objects if obj.card_id and obj.card_id not in view.cards]
    if missing:
        view.cards.update(cached_cards(missing))
    found = []
    for obj in objects:
        card = view.cards.get(obj.card_id) if obj.card_id else None
        if card is None:
            continue
        info = info_of(obj, card)
        found.append(Perm(id=str(obj.id), name=info.name, info=info, seat=seat, owner_seat=seat, zone=obj.zone,
                          is_commander=bool(obj.is_commander), power=info.power, toughness=info.toughness,
                          keywords=info.keywords, image=card.image_small or '', card_id=obj.card_id, colors=info.colors))
    return found


def library_cards(view):
    """A biblioteca do proprio bot, do topo para o fundo. So e lida quando uma carta dele manda procurar ou
    olhar o topo; a ordem so pode ser usada por quem olha o topo (scry), nunca para escolher o que buscar."""
    if view._library is None:
        from game.models import GameObject
        gp = view.seats[view.me].gp
        view._library = zone_cards(view, list(GameObject.objects.filter(
            game=view.game, owner=gp, zone='library').order_by('zone_position')))
    return view._library


def count_value(view, seat, spec):
    """Quanto vale agora uma contagem lida por cards.count_spec (ou 'max_power'), para o assento."""
    if not spec:
        return 0
    kind, arg, plus = spec
    if kind == 'max_power':
        return max((perm.power for perm in view.creatures(seat) if 'power' not in perm.unknown), default=0) + plus
    if kind == 'hand':
        return (view.seats[seat].hand_count if seat in view.seats else 0) + plus
    if kind in ('control', 'field'):
        return sum(1 for perm in view.field if not perm.face_down and (kind == 'field' or perm.seat == seat)
                   and (arg == 'permanent' or arg in perm.info.types or arg in perm.info.subtypes
                        or (arg[:1].isupper() and has_subtype(perm, (arg,))))) + plus
    if kind == 'devotion':
        total = 0
        for perm in view.of(seat):
            if not perm.face_down and not perm.is_token:
                cost = (perm.info.mana_cost or '').split(' // ')[0]
                total += sum(1 for symbol in _SYMBOL.findall(cost) if set(symbol.split('/')) & set(arg))
        return total + plus
    if kind == 'graves':
        from game.models import GameObject
        return sum(1 for type_line in GameObject.objects.filter(game=view.game, zone='graveyard').values_list('card__type_line', flat=True)
                   if arg in (type_line or '').lower()) + plus
    if kind == 'grave' and seat == view.me:
        return sum(1 for card in view.graveyard if not arg or arg in card.info.types) + plus
    return 0


def count_of(field_perms, seat, what):
    """Quantas permanentes de um tipo o assento controla ("for each Forest you control")."""
    words = what.split('|')          # 'artifact|enchantment' = "artifact and/or enchantment" (conta cada permanente uma vez)
    total = 0
    for perm in field_perms:
        if perm.seat != seat or perm.face_down:
            continue
        if any(word.lower() in perm.info.types or word in perm.info.subtypes for word in words):
            total += 1
    return total


def _count(value):
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0
