"""BOT: o que o bot ve da mesa, lido do banco agora.

Sem trapaca: do que e escondido o bot so le a PROPRIA mao. Das maos e bibliotecas dos outros
entra apenas a quantidade (que e publica na mesa). A biblioteca do bot so e lida por effects.py
quando uma carta manda procurar nela.
"""
from dataclasses import dataclass, field

from engine import stats

from . import cards as C
from . import prints
from .combat import Unit

_ALL_TRIBES = frozenset(['Wall', 'Human', 'Vampire', 'Werewolf', 'Zombie', 'Scion', 'Dragon', 'Spirit', 'Cleric', 'Knight', 'Saproling', 'Demon', 'Goblin', 'Elf'])
BOT_KEY = 'bot'            # onde o estado dos bots mora em Game.table_state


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
    fresh: bool = False       # entrou (ou trocou de dono) depois do comeco do turno de quem controla: enjoo de invocacao
    quick: bool = False       # Thousand-Year Elixir: usa as habilidades sem esperar o turno seguinte
    stays: bool = False       # peca de combo que fica em casa (turn.spare_pieces)
    locked: bool = False      # aura do tipo Pacifism presa nela
    attached_to: str = ''
    attachments: list = field(default_factory=list)
    image: str = ''
    tax: int = 0              # imposto de comandante (na zona de comando)
    card_id: object = None
    colors: str = ''
    not_creature: bool = False   # BONUS: deus sem devocao, reconfigurar preso, Song of the Dryads: nao e criatura agora
    asleep: str = ''             # bot-tela: por que nao e criatura agora ("devocao 3 de 5"), quando a mesa sabe dizer
    crewed: bool = False         # bot-tela: veiculo tripulado neste turno (o assistente anotou): e criatura
    added: frozenset = frozenset()   # ALTERAR: tipos que a permanente ganhou a mao (engine/efeitos.py)
    copied_cost: str = ''        # bot-tela: custo da carta copiada, na ficha de copia (conta para a devocao)
    base: tuple = (0, 0)         # BONUS: de onde a soma parte (impresso, asterisco contado ou valor de base trocado)
    parts: list = field(default_factory=list)   # BONUS: [(de onde vem, poder, resistencia, detalhe)], para mostrar ao jogador
    notes: list = field(default_factory=list)   # BONUS: [(carta, o que a mesa nao soube calcular)]
    raw: tuple = (0, 0)          # BONUS: a soma antes do ajuste a mao
    doubt: bool = False          # BONUS: havia bonus nao calculado antes do ajuste
    adjusted: bool = False       # BONUS: o jogador ajustou o numero a mao
    spark: float = 0.0           # motors.sparks: o que o ataque dela dispara
    bite: float = 0.0            # ...e o golpe dela no jogador
    home: frozenset = frozenset()      # prints: o que quem controla tem em campo (travessia)
    unknown: frozenset = frozenset()   # 'power' / 'toughness' que o texto define e o bot nao sabe calcular (valor = palpite)

    def dies_to(self, amount):
        """Este dano mata a criatura pela conta? Resistencia desconhecida nunca e dada por morta."""
        return 'toughness' not in self.unknown and self.toughness <= amount

    @property
    def is_creature(self):
        return self.face_down or ((self.info.is_creature or self.crewed) and not self.not_creature)

    @property
    def types(self):
        """Tipos que valem agora (BONUS: o deus sem devocao nao e criatura)."""
        if self.face_down:
            return {'creature'}
        if self.not_creature:
            return (set(self.info.types) | self.added) - {'creature'}
        return set(self.info.types) | self.added | ({'creature'} if self.crewed else set())

    @property
    def tribes(self):
        return _ALL_TRIBES if self.info.every_type else frozenset()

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
        return (self.is_creature and not self.stays and not self.tapped and not self.locked and not self.has('defender')
                and (not self.fresh or self.has('haste')) and self.power > 0)

    @property
    def can_block(self):
        return self.is_creature and not self.tapped and not self.locked and not self.has('cant_block')

    @property
    def idle(self):
        """bot-tela: poderia ser criatura e agora nao e: deus sem devocao, veiculo sem tripulacao... O motivo, ou ''."""
        if self.is_creature or self.face_down:
            return ''
        if self.info.is_creature:
            return self.asleep or 'agora não é criatura'
        return 'veículo sem tripulação' if 'Vehicle' in self.info.subtypes else ''

    @property
    def sick(self):
        return self.fresh and not self.has('haste')

    @property
    def why_not(self):
        """bot-tela: por que a regra nao deixa atacar agora ('' = pode). Poder zero ataca: so nao vale a pena."""
        if self.idle:
            return self.idle
        if self.tapped:
            return 'virada'
        if self.sick:
            return 'entrou neste turno'
        if self.locked:
            return 'uma aura não deixa atacar'
        return 'tem defensor' if self.has('defender') else ''

    def unit(self, value=0.0):
        return Unit(id=self.id, name=self.name, power=self.power, toughness=self.toughness, keywords=self.keywords,
                    seat=self.seat, tapped=self.tapped, is_commander=self.is_commander, is_token=self.is_token,
                    value=value, can_attack=self.can_attack, can_block=self.can_block, image=self.image,
                    unknown=self.unknown, note=self.note, spark=self.spark, bite=self.bite, marks=prints.marks_of(self.keywords), colors=self.colors or '',
                    sorts=frozenset() if self.face_down else frozenset(self.info.types) | frozenset(self.info.subtypes) | self.tribes, home=self.home)

    @property
    def note(self):
        """BONUS: por que o numero nao e certo, quando a culpa e de um bonus que a mesa nao le."""
        names = list(dict.fromkeys(name for name, _ in self.notes if name != self.name))
        return 'Bônus não calculado (%s): ajuste no lápis' % ', '.join(names[:3]) if self.unknown and names else ''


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
    # bot-cartas: o que a frase chama de "~", "that player / that much", "the sacrificed creature" e "that creature"
    own_id: str = ''
    event: dict = field(default_factory=dict)
    paid: object = None                            # a permanente sacrificada para pagar (como estava)
    that: object = None                            # a permanente que o efeito anterior mexeu (como estava)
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


def perm_of(obj, card, seat_of):
    """Perm com o que a propria carta diz (sem bonus de ninguem)."""
    face_down = bool(obj.is_face_down and obj.zone == 'battlefield')
    info = _FACE_DOWN if face_down else info_of(obj, card)
    seat = seat_of.get(obj.controller_id)
    image = copied = ''
    if card is not None and not face_down:
        back = bool(obj.is_transformed and card.is_double_faced() and card.back_face_name)
        image = (card.back_face_image_small if back else card.image_small) or ''
        if obj.is_token and not back:
            copied = (card.mana_cost or '').split(' // ')[0]
    return Perm(
        id=str(obj.id), name='Carta virada para baixo' if face_down else info.name, info=info, seat=seat,
        owner_seat=seat_of.get(obj.owner_id, seat), zone=obj.zone, tapped=obj.is_tapped,
        counters=dict(obj.counters or {}), is_commander=bool(obj.is_commander and not face_down),
        is_token=obj.is_token, face_down=face_down, power=info.power, toughness=info.toughness,
        keywords=info.keywords, image=image, card_id=obj.card_id, colors=info.colors, copied_cost=copied,
        tax=2 * int(obj.commander_cast_count or 0) if obj.is_commander else 0,
    )


def link(perms, links):
    """Liga cada anexo a quem o segura."""
    by_id = {perm.id: perm for perm in perms}
    for child, host in (links if isinstance(links, dict) else {}).items():
        if child in by_id and host in by_id:
            by_id[child].attached_to = host
            by_id[host].attachments.append(by_id[child])


def newcomers(table_state, turn):
    """bot-tela: funcao id -> chegou depois do comeco deste turno? None quando a mesa nao sabe.

    Ao virar o turno a mesa anota o que o jogador da vez ja controlava (`steady`, em _advance_turn). O que nao
    esta la entrou depois: carta, ficha, copia, qualquer caminho. Quem sai e volta, ou troca de dono, sai da lista."""
    saved = (table_state or {}).get('steady')
    if not isinstance(saved, dict) or saved.get('turn') != turn:
        return None
    known = set(saved.get('ids') or ())
    return lambda perm_id: perm_id not in known


def once(make):
    """A conta so e feita se alguem pedir, e uma vez so."""
    kept = []

    def value():
        if not kept:
            kept.append(make())
        return kept[0]
    return value


def front_line(type_line):
    return (type_line or '').split(' // ')[0].lower()


def commander_casts(objects, seat_of):
    total = {}
    for obj in objects:
        seat = seat_of.get(obj.owner_id)
        total[seat] = total.get(seat, 0) + int(obj.commander_cast_count or 0)
    return total


def field_stats(game, table_state, objects, cards, seat_of, players):
    """BONUS: {id: o que mostrar} das criaturas do campo, sem consulta nenhuma: tudo ja foi lido por quem monta o
    estado da partida. `objects` = cartas fora da biblioteca; `players` = [{'seat_position', 'life', 'is_alive'}]."""
    perms, printed, hands = [], {}, {}
    for obj in objects:
        if obj.zone == 'hand':
            seat = seat_of.get(obj.owner_id)
            hands[seat] = hands.get(seat, 0) + 1
        if obj.zone != 'battlefield' or seat_of.get(obj.controller_id) is None:
            continue
        card = cards.get(obj.card_id) if obj.card_id else None
        perm = perm_of(obj, card, seat_of)
        perms.append(perm)
        if perm.face_down:
            printed[perm.id] = ('2', '2')
        elif card is None or (obj.is_token and obj.token_type):
            printed[perm.id] = (str(obj.token_power or ''), str(obj.token_toughness or ''))
        elif obj.is_transformed and card.is_double_faced() and card.back_face_name:
            printed[perm.id] = (str(card.back_face_power or ''), str(card.back_face_toughness or ''))
        else:
            printed[perm.id] = (str(card.power or ''), str(card.toughness or ''))
    link(perms, table_state.get('attach'))
    ctx = stats.context(
        table_state, game.turn_number, game.active_player_seat, hands=hands,
        life={item['seat_position']: item['life'] for item in players},
        alive=tuple(item['seat_position'] for item in players if item['is_alive']),
        graves=once(lambda: [
            (seat_of.get(obj.owner_id), front_line(cards[obj.card_id].type_line)) for obj in objects
            if obj.zone == 'graveyard' and obj.card_id in cards]),
        casts=once(lambda: commander_casts([obj for obj in objects if obj.is_commander and not obj.is_token], seat_of)))
    stats.apply(perms, ctx)
    out = {}
    for perm in perms:
        entry = stats.shown(perm, printed[perm.id])
        ask = stats.asks(perm)
        if ask:
            entry = {**(entry or {}), 'ask': ask, 'pick': ctx.choices.get(perm.id, '')}
        if entry is not None:
            out[perm.id] = entry
    return out


def walk_past(field, seats):
    """Trailblazer's Boots: quem calca passa sem bloqueio quando todos os adversarios vivos tem terreno nao basico."""
    worn = [perm for perm in field if any('has nonbasic landwalk' in (extra.info.text or '') for extra in perm.attachments)]
    if worn:
        rough = {perm.seat for perm in field if perm.is_land and 'Basic' not in perm.info.type_line}
        for perm in worn:
            if all(seat in rough for seat, other in seats.items() if other.alive and seat != perm.seat):
                perm.keywords = frozenset(perm.keywords) | {'unblockable'}


def settle_homes(field):
    """O que cada jogador tem em campo, para a travessia ("can't be blocked as long as defending player controls an Island")."""
    if not any('walk:' in word for perm in field for word in perm.keywords):
        return
    homes = {}
    for perm in field:
        if perm.face_down:
            continue
        home = homes.setdefault(perm.seat, set())
        if perm.is_land:
            home.update(perm.info.subtypes)
            home.update(word for word, held in (('nonbasic', 'Basic' not in perm.info.type_line), ('legendary', 'legendary' in perm.info.types),
                                                ('artifact', 'artifact' in perm.info.types), ('snow land', 'Snow' in perm.info.type_line)) if held)
        for word in ('artifact', 'enchantment'):
            if word in perm.info.types:
                home.add(word)
                if word == 'artifact' and perm.is_creature:
                    home.add('artifact creature')
    for perm in field:
        if perm.is_creature:
            perm.home = frozenset(homes.get(perm.seat, ()))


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

    fresh = {str(seat): set(saved.get('fresh') or ()) for seat, saved in seat_states.items() if isinstance(saved, dict)}

    def make(obj):
        return perm_of(obj, cards.get(obj.card_id) if obj.card_id else None, seat_of)

    field_perms = [perm for perm in (make(obj) for obj in objects) if perm.seat is not None]
    link(field_perms, table_state.get('attach'))
    from . import wider
    for perm in field_perms:
        wider.grade(perm)                   # Classe: so o texto dos niveis ja alcancados
    if me is not None:
        from . import gadgets
        from .extras import lend
        gadgets.share(field_perms, state, cards)      # antes: o Marvin tambem copia o que o caldeirao deu
        lend(field_perms)
        wider.lend(field_perms)
    ctx = stats.context(
        table_state, game.turn_number, game.active_player_seat, life={seat: item.life for seat, item in seats.items()},
        hands={seat: item.hand_count for seat, item in seats.items()},
        alive=tuple(seat for seat, item in seats.items() if item.alive),
        graves=once(lambda: [(seat_of.get(owner), front_line(type_line)) for owner, type_line in
                             GameObject.objects.filter(game=game, zone='graveyard').values_list('owner_id', 'card__type_line')]),
        casts=once(lambda: commander_casts(GameObject.objects.filter(game=game, is_commander=True, is_token=False), seat_of)))
    stats.apply(field_perms, ctx)
    walk_past(field_perms, seats)
    settle_homes(field_perms)
    arrived = newcomers(table_state, game.turn_number)
    for perm in field_perms:
        if perm.is_creature or perm.idle:
            perm.fresh = perm.id in fresh.get(str(perm.seat), ()) or bool(
                arrived and perm.seat == game.active_player_seat and arrived(perm.id))

    table = Table(game=game, turn=game.turn_number, phase=game.current_phase, active_seat=game.active_player_seat,
                  seats=seats, field=field_perms, me=me, state=state, cards=cards, seat_of=seat_of)
    table.__dict__['ctx'] = ctx               # as condicoes de engine/bonus.py tambem servem a gatilhos e magicas (wider._holds)
    for obj in mine:
        perm = make(obj)
        perm.seat = me
        if obj.zone == 'hand':
            table.hand.append(perm)
        elif obj.zone == 'command':
            table.command.append(perm)
        else:
            table.graveyard.append(perm)
    wider.crown_ring(table, state)
    wider.crown_people(table, table_state)
    if me is not None:
        gadgets.adjust(table)
    return table


def filter_match(flt, perm, me=None):
    """A permanente passa nas condicoes do filtro (tipo, quem controla, poder, valor de mana, cor, subtipo...)?

    Nao olha regra de alvo (resistencia a magia, manto) nem indestrutivel: isso e de quem mira ou destroi."""
    if flt is None:
        return True
    if perm.info.type_line == 'Emblem':
        return False              # emblema nao e permanente: ninguem mira nem destroi
    mine = perm.seat == me
    if flt.controller in ('opp', 'them') and mine:        # 'them': o jogador do acontecimento (quem mira confere qual)
        return False
    if flt.controller == 'you' and not mine:
        return False
    types = perm.types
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
    if flt.many_colors is not None and ((len(set(perm.colors or '') & set('WUBRG')) > 1) != flt.many_colors or not flt.many_colors and not perm.colors):
        return False
    if flt.colors and not (set(flt.colors) & set(perm.colors or '')):
        return False
    if flt.legendary is not None and ('legendary' in types) != flt.legendary:
        return False
    if flt.needs and not set(flt.needs) <= types:
        return False
    if flt.subtypes and not has_subtype(perm, flt.subtypes):
        return False
    # ---- pecas de phrases.group
    if flt.not_id and perm.id == flt.not_id:
        return False
    if flt.token is not None and bool(perm.is_token) != flt.token:
        return False
    if flt.commander is not None and bool(perm.is_commander) != flt.commander:
        return False
    if flt.not_subtypes and has_subtype(perm, flt.not_subtypes):
        return False
    if any(not perm.has(word) for word in flt.keywords) or any(perm.has(word) for word in flt.not_keywords):
        return False
    if flt.toughness_min is not None and not (perm.is_creature and 'toughness' not in perm.unknown and perm.toughness >= flt.toughness_min):
        return False
    if flt.counter and not any(_count(value) > 0 for name, value in (perm.counters or {}).items() if flt.counter in ('any', name)):
        return False
    if flt.alts and not any(filter_match(alt, perm, me) for alt in flt.alts):
        return False
    return True


def has_subtype(perm, subtypes):
    """Tem um destes subtipos? Changeling tem todos os de criatura."""
    if perm.face_down:
        return False
    if set(subtypes) & set(perm.info.subtypes):
        return True
    return perm.info.every_type and any(word not in C._NOT_CREATURE_TYPES for word in subtypes)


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
    if kind in _NEW_COUNTS:
        return _NEW_COUNTS[kind](view, seat, arg) + plus
    if kind == 'max_power':
        return max((perm.power for perm in view.creatures(seat) if 'power' not in perm.unknown), default=0) + plus
    if kind == 'hand':
        return (view.seats[seat].hand_count if seat in view.seats else 0) + plus
    if kind in ('control', 'field'):
        return sum(1 for perm in view.field if not perm.face_down and (kind == 'field' or perm.seat == seat)
                   and (arg == 'permanent' or arg in perm.types or arg in perm.info.subtypes
                        or (arg[:1].isupper() and has_subtype(perm, (arg,))))) + plus
    if kind == 'devotion':
        total = 0
        for perm in view.of(seat):
            if not perm.face_down and not perm.is_token:
                cost = (perm.info.mana_cost or '').split(' // ')[0]
                total += sum(1 for symbol in stats._SYMBOL.findall(cost) if set(symbol.split('/')) & set(arg))
        return total + plus
    if kind == 'graves':
        from game.models import GameObject
        return sum(1 for type_line in GameObject.objects.filter(game=view.game, zone='graveyard').values_list('card__type_line', flat=True)
                   if arg in (type_line or '').lower()) + plus
    if kind == 'grave' and seat == view.me:
        return sum(1 for card in view.graveyard if not arg or arg in card.info.types) + plus
    return 0


def _own(view):
    return view.perm(view.own_id or view.source_id) if (view.own_id or view.source_id) else None


def _stat(perm, stat):
    """Poder, resistencia ou valor de mana de uma permanente (ou de como ela estava ao sair)."""
    if perm is None:
        return 0
    if stat == 'mv':
        return 0 if perm.is_token or perm.face_down else _count(perm.info.cmc)
    return 0 if stat in perm.unknown else max(0, getattr(perm, stat))


def _matching(view, seat, flt):
    """As permanentes de uma contagem, do ponto de vista do assento ("other" = menos a propria carta)."""
    own = view.own_id or view.source_id
    return [perm for perm in view.field if filter_match(flt, perm, seat) and not (flt.others and perm.id == own)]


def _stat_of(view, seat, arg):
    how, stat, flt = arg
    values = [_stat(perm, stat) for perm in _matching(view, seat, flt)]
    return (max(values, default=0) if how == 'max' else sum(values))


def _grave_cards(view, seat, arg):
    flt, who = arg
    if who == 'you' and seat == view.me:
        return sum(1 for card in view.graveyard if C.card_matches(flt, card.info))
    from game.models import GameObject
    total = 0
    for other in view.seats.values():
        if who == 'all' or (who == 'opp') == (other.seat != seat):
            total += sum(1 for card in zone_cards(view, list(GameObject.objects.filter(
                game=view.game, owner=other.gp, zone='graveyard')), other.seat) if C.card_matches(flt, card.info))
    return total


def _own_counters(view, seat, kind):
    perm = _own(view)
    return _count(perm.counters.get(kind)) if perm is not None else 0


def _event_value(view, seat, what):
    if what == 'hand':
        other = view.seats.get(view.event.get('player'))
        return other.hand_count if other is not None else 0
    return _count(view.event.get(what))


_NEW_COUNTS = {
    'perms': lambda view, seat, arg: len(_matching(view, seat, arg)),
    'stat': _stat_of,
    'gravecards': _grave_cards,
    'opponents': lambda view, seat, arg: len(view.opponents(seat)),
    'life': lambda view, seat, arg: max(0, view.seats[seat].life),
    'domain': lambda view, seat, arg: len({word for perm in view.lands(seat) for word in perm.info.subtypes if word in C.BASIC_LAND_NAMES[:5]}),
    'me': lambda view, seat, arg: _stat(_own(view), arg),
    'ctr': _own_counters,
    'event': _event_value,
    'paid': lambda view, seat, arg: _stat(view.paid, arg),
    'that': lambda view, seat, arg: _stat(view.that, arg),
    'times': lambda view, seat, arg: arg[0] * count_value(view, seat, arg[1]),
    'half': lambda view, seat, arg: (count_value(view, seat, arg[0]) + (1 if arg[1] else 0)) // 2,
}


def count_of(field_perms, seat, what):
    """Quantas permanentes de um tipo o assento controla ("for each Forest you control")."""
    words = what.split('|')          # 'artifact|enchantment' = "artifact and/or enchantment" (conta cada permanente uma vez)
    total = 0
    for perm in field_perms:
        if perm.seat != seat or perm.face_down:
            continue
        if any(word.lower() in perm.types or word in perm.info.subtypes for word in words):
            total += 1
    return total


def _count(value):
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0
