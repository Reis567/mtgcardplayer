"""BOT: a memoria do que e PUBLICO sobre cada jogador, e o risco que isso traz. Usada pelo Bom e pelo Hard.

So entra aqui o que uma pessoa sentada na mesa teria visto:

    carta que se sabe estar na mao    a mao mostrada, a carta revelada, a que voltou do campo, do cemiterio, do
                                      exilio ou da zona de comando, a que um bot buscou mostrando, o topo revelado
                                      que foi comprado
    carta que se sabe estar no topo   topo revelado, ou carta posta no topo vinda de uma zona publica
    o que se ve na mesa               campo, cemiterio, exilio, zona de comando, imposto do comandante, mana aberta
                                      e quantas cartas ha em cada mao

Nunca a mao nem a biblioteca de outro jogador alem disso. A anotacao guarda so o id da carta, quem a tem e como
foi vista (table_state['bot']['known']): fica no banco (o reinicio do servico nao a perde) e volta junto com a mesa
quando alguem desfaz uma jogada. A carta jogada, descartada, posta na biblioteca ou embaralhada sai da anotacao na
mesma jogada, e nao volta se for comprada de novo as escondidas.

O risco (`Risk`) e separado em dois: o que e CERTO (carta conhecida, com mana aberta que a paga) e o que e SUSPEITA
(mana aberta nas cores certas e cartas que ninguem viu). O Bom usa o certo e desconfia pouco; o Hard pesa os dois.
"""
import logging
import re
import zlib
from dataclasses import dataclass, field

from .view import bot_state, zone_cards

log = logging.getLogger('engine.bot')

KEY = 'known'
MAX_KNOWN = 120
PUBLIC_ZONES = frozenset(['battlefield', 'graveyard', 'exile', 'command'])
# Jogadas que podem ensinar alguma coisa ou tirar uma carta de onde se sabia que ela estava
LEARNS = frozenset(['reveal_hand', 'reveal_card', 'move_card', 'put_top'])
MOVES = frozenset(['move_card', 'autopay_confirm', 'draw_card', 'mulligan', 'mulligan_keep', 'zone_to_library',
                   'shuffle_library', 'next_turn', 'shuffle_into', 'put_top', 'put_bottom', 'reorder_scry', 'discard_random', 'mill'])
ACTIONS = LEARNS | MOVES
# Depois destas ninguem mais sabe o que esta no topo da biblioteca de quem as fez
_TOP_LOST = frozenset(['mulligan', 'mulligan_keep', 'zone_to_library', 'shuffle_library', 'shuffle_into', 'reorder_scry',
                       'put_top'])


# ---------------------------------------------------------------- anotar
def before(game_id, action, data):
    """Antes de uma jogada: de onde sai a carta que vai para a mao ou para o topo. None se nao ha o que guardar."""
    if action not in ACTIONS:
        return None
    held = {'game_id': str(game_id), 'action': action, 'object': None, 'from': None}
    object_id = (data or {}).get('object_id')
    if action in ('move_card', 'put_top') and isinstance(object_id, str):
        held['object'] = object_id
        if object_id != 'library_top' and (action == 'put_top' or data.get('zone') == 'hand'):
            from game.models import GameObject
            held['from'] = GameObject.objects.filter(game_id=game_id, id=object_id, is_token=False).values_list(
                'zone', flat=True).first()
    elif action == 'reveal_card':
        held['object'] = object_id
    return held


def after(held, seat, result):
    """Depois da jogada que deu certo: aprende o que ela mostrou e esquece o que ela escondeu."""
    if held is None or not (isinstance(result, dict) and result.get('success')):
        return
    try:
        _after(held, seat, result)
    except Exception:
        log.exception('bot da partida %s: erro ao anotar o que ficou publico', held['game_id'])


def _after(held, seat, result):
    from game.models import Game, GameObject
    game_id, action = held['game_id'], held['action']
    state = bot_state(Game.objects.filter(id=game_id).values_list('table_state', flat=True).first())
    if not state.get('seats'):
        return
    known = dict(state.get(KEY) or {})
    fresh = dict(known)
    if fresh and action in MOVES:
        fresh = _still(game_id, fresh, held, seat)
    learned = []
    if action == 'reveal_hand':
        learned = [(str(card.get('id')), 'mostrou') for card in result.get('cards') or []]
    elif action == 'reveal_card':
        card = result.get('revealed_card') or {}
        if not card.get('is_token'):
            learned = [(str(card.get('id')), 'mostrou')]
    elif held['from'] in PUBLIC_ZONES:
        learned = [(held['object'], 'voltou')]
    if learned:
        rows = GameObject.objects.filter(game_id=game_id, id__in=[item[0] for item in learned], is_token=False).values_list(
            'id', 'zone', 'owner__seat_position')
        where = {str(row[0]): row[1:] for row in rows}
        for object_id, how in learned:
            zone, owner = where.get(object_id, (None, None))
            if zone in ('hand', 'library'):
                fresh[object_id] = {'seat': owner, 'zone': 'hand' if zone == 'hand' else 'top', 'how': how}
    if fresh != known:
        _save(game_id, fresh)


def _still(game_id, known, held, seat):
    """As anotacoes que continuam valendo depois da jogada `held`, feita pelo assento `seat`."""
    from game.models import GameObject
    action = held['action']
    where = {str(row[0]): row[1:] for row in GameObject.objects.filter(game_id=game_id, id__in=list(known)).values_list(
        'id', 'zone', 'zone_position')}
    kept = {}
    for object_id, note in known.items():
        zone, position = where.get(object_id, (None, None))
        mine = note.get('seat') == seat
        if note.get('zone') == 'hand':
            if zone == 'hand' and not (mine and action == 'mulligan'):
                kept[object_id] = note
            continue
        if zone == 'hand':
            # O topo que todos viram foi comprado: agora se sabe que esta na mao
            if action in ('draw_card', 'next_turn') or held['object'] == 'library_top':
                kept[object_id] = {**note, 'zone': 'hand'}
            continue
        if zone != 'library' or (mine and action in _TOP_LOST):
            continue
        above = GameObject.objects.filter(game_id=game_id, zone='library', owner__seat_position=note.get('seat'),
                                          zone_position__lt=position).exists()
        if not above:
            kept[object_id] = note
    return kept


def learn(game_id, seat, ids, zone='hand', how='buscou'):
    """O bot do assento `seat` mostrou estas cartas a mesa (busca com "reveal it"): todos sabem onde estao."""
    from game.models import Game
    try:
        state = bot_state(Game.objects.filter(id=game_id).values_list('table_state', flat=True).first())
        known = dict(state.get(KEY) or {})
        for object_id in ids:
            known[str(object_id)] = {'seat': seat, 'zone': zone, 'how': how}
        _save(game_id, known)
    except Exception:
        log.exception('bot da partida %s: erro ao anotar uma carta mostrada', game_id)


def _save(game_id, known):
    from . import seats as S
    trimmed = dict(list(known.items())[-MAX_KNOWN:])
    S.change(game_id, lambda state: state.__setitem__(KEY, trimmed))


# ---------------------------------------------------------------- ler
COLORS = frozenset('WUBRG')
_PROTECTS = re.compile(
    r'(?:creatures|permanents) you control (?:gain|have|phase)[^.]*?(?:indestructible|phase out|hexproof)'
    r'|(?:creatures|permanents) you control phase out'
    r'|(?:target|another target) (?:creature|permanent)(?: you control)?[^.]*?(?:gains?|phases)[^.]*?(?:indestructible|hexproof|out|'
    r'protection from)|creature you control\. (?:it|that creature) gains [^.]*?(?:indestructible|hexproof|protection from)', re.I)
_PROTECTS_ALL = re.compile(
    r'(?:creatures|permanents) you control (?:gain|have)[^.]*?indestructible|(?:creatures|permanents) you control phase out'
    r'|all permanents you control phase out', re.I)


@dataclass
class Foe:
    """O que se sabe de um oponente olhando a mesa."""
    seat: int
    hand: list = field(default_factory=list)       # cartas da mao dele que todos conhecem (view.Perm)
    top: list = field(default_factory=list)        # carta conhecida no topo da biblioteca dele
    unknown: int = 0                               # cartas da mao dele que ninguem viu
    open: int = 0                                  # mana que ele pode gerar agora
    colors: frozenset = frozenset()                # cores dessa mana ('*' = qualquer uma)
    full: int = 0                                  # mana que ele tera no proximo turno dele, com um terreno a mais
    all_colors: frozenset = frozenset()
    identity: frozenset = frozenset()              # cores do comandante a mostra e do que ele ja jogou
    commanders: list = field(default_factory=list) # comandantes na zona de comando (view.Perm, com o imposto)
    used: dict = field(default_factory=dict)       # o que ja gastou, no cemiterio e no exilio: {'counter': n, 'trick': n}
    answers: bool = True                           # pode jogar fora da vez (bot Noob e Medio nunca jogam)
    counters: bool = True                          # pode anular (a opcao da partida e o nivel, se for bot)


def pays(info, amount, colors, tax=0):
    """`amount` de mana nestas cores paga a carta? (conta por alto, do que esta a mostra)"""
    if info.cmc + tax > amount:
        return False
    if '*' in colors:
        return True
    for symbol in re.findall(r'\{([^}]+)\}', info.mana_cost or ''):
        wanted = set(symbol) & COLORS
        if wanted and not (wanted & colors) and 'P' not in symbol and '2' not in symbol:
            return False
    return True


def trick_of(info):
    """O bonus de combate de uma instantanea lida inteira ("+3/+3 ate o fim do turno"), ou None."""
    if info.is_permanent or 'instant' not in info.types or len(info.effects) != 1 or info.x_count:
        return None
    effect = info.effects[0]
    return effect if effect.kind == 'pump' and effect.on == 'target' else None


def shields(info, every=False):
    """A carta responde protegendo a mesa (Heroic Intervention) ou uma permanente (Tamiyo's Safekeeping)?"""
    if not info.instant_speed or info.is_land:
        return False
    return bool((_PROTECTS_ALL if every else _PROTECTS).search(info.text or ''))


def foes(view):
    """{assento: Foe} dos oponentes vivos de quem olha. Lido uma vez por retrato da mesa."""
    found = view.__dict__.get('_foes')
    if found is None:
        try:
            found = _foes(view)
        except Exception:
            log.exception('bot: erro ao ler o que e publico na mesa')
            found = {}
        view.__dict__['_foes'] = found
    return found


def _source_colors(perm):
    info = perm.info
    if info.land_any:
        return frozenset('*')
    if perm.is_land:
        return frozenset(info.land_colors)
    return frozenset(re.findall(r'\{([WUBRG])\}', ' '.join(re.findall(r'[Aa]dd ([^.\n]*)', info.text or '')))) or frozenset('*')


def _foes(view):
    from game.models import GameObject
    state = view.state or {}
    found = {}
    for other in view.opponents():
        foe = Foe(seat=other.seat)
        if other.is_bot:
            foe.answers = other.level in ('bom', 'hard')
            foe.counters = foe.answers and state.get('counter') is not False
        spare, every = set(), set()
        for perm in view.of(other.seat):
            if perm.face_down:
                continue
            foe.identity |= set(perm.info.colors or '')
            if perm.is_land or perm.info.is_mana_source:
                gives = max(1, perm.info.mana_amount)
                foe.full += gives
                every |= _source_colors(perm)
                if not perm.tapped:
                    foe.open += gives
                    spare |= _source_colors(perm)
        foe.full += 1
        foe.colors, foe.all_colors = frozenset(spare), frozenset(every)
        found[other.seat] = foe
    known = {key: note for key, note in (state.get(KEY) or {}).items()
             if isinstance(note, dict) and note.get('seat') in found}
    if view.game is not None and found:
        rows = list(GameObject.objects.filter(game=view.game, zone__in=('graveyard', 'exile', 'command'),
                                              owner__in=[view.seats[seat].gp for seat in found], is_token=False))
        if known:
            rows += list(GameObject.objects.filter(game=view.game, id__in=list(known), zone__in=('hand', 'library')))
        for seat, foe in found.items():
            mine = [obj for obj in rows if obj.owner_id == view.seats[seat].gp.id]
            taxes = {str(obj.id): 2 * int(obj.commander_cast_count or 0) for obj in mine}
            for card in zone_cards(view, mine, seat):
                note = known.get(card.id)
                if card.zone == 'hand':
                    if note and note.get('zone') == 'hand':
                        foe.hand.append(card)
                    continue
                if card.zone == 'library':
                    if note and note.get('zone') == 'top':
                        foe.top.append(card)
                    continue
                foe.identity |= set(card.info.colors or '')
                if card.zone == 'command':
                    if card.is_commander:
                        card.tax = taxes.get(card.id, 0)
                        foe.commanders.append(card)
                elif 'instant' in card.info.types:
                    if 'counter' in card.info.roles:
                        foe.used['counter'] = foe.used.get('counter', 0) + 1
                    elif trick_of(card.info) is not None:
                        foe.used['trick'] = foe.used.get('trick', 0) + 1
    for foe in found.values():
        foe.unknown = max(0, view.seats[foe.seat].hand_count - len(foe.hand))
        foe.identity = frozenset(foe.identity & COLORS)
    return found


# ---------------------------------------------------------------- risco
def _chance(each, count, most):
    return min(most, 1.0 - (1.0 - each) ** max(0, count))


def _counter_card(card, view):
    if 'counter' not in card.info.roles or not card.card_id:
        return None
    from .instant import counter_of
    return counter_of(view.cards.get(card.card_id))


def counter_risk(view, info, colors='', from_zone='hand', x=None, spend=0):
    """(certo, suspeita) de que alguem anule esta magica minha agora. certo: a carta e conhecida e a mana a paga."""
    from .instant import fits
    sure, guess = False, 0.0
    if re.search(r"can't be countered", info.text or '', re.I):
        return False, 0.0
    for foe in foes(view).values():
        if not foe.counters:
            continue
        for card in foe.hand:
            counter = _counter_card(card, view)
            if counter is not None and pays(card.info, foe.open, foe.colors) and fits(counter, info, colors, from_zone, x):
                sure = True
        blue = 'U' in foe.identity and (foe.colors & {'U', '*'})
        if blue and foe.open >= 2:
            each = 0.04 + 0.03 * min(3, foe.used.get('counter', 0))
            guess = max(guess, _chance(each, foe.unknown, 0.45))
    return sure, guess


def tricks(view, seat):
    """Os truques de combate conhecidos que este oponente paga agora: [(poder, resistencia, palavras-chave)]."""
    foe = foes(view).get(seat)
    if foe is None or not foe.answers:
        return []
    found = []
    for card in foe.hand:
        effect = trick_of(card.info)
        if effect is not None and pays(card.info, foe.open, foe.colors):
            found.append((effect.power, effect.toughness, frozenset(effect.keywords)))
    return found


def trick_guess(view, seat):
    """Suspeita (0 a 0,25) de um truque de combate que ninguem viu."""
    foe = foes(view).get(seat)
    if foe is None or not foe.answers or foe.open < 1 or not (foe.colors & {'G', 'W', 'R', '*'}):
        return 0.0
    if not (foe.identity & {'G', 'W', 'R'}):
        return 0.0
    return _chance(0.015 + 0.03 * min(3, foe.used.get('trick', 0)), foe.unknown, 0.25)


def ambushers(view, seat):
    """Criaturas com lampejo conhecidas na mao dele que ele paga agora: podem aparecer para bloquear."""
    foe = foes(view).get(seat)
    if foe is None or (view.seats[seat].is_bot):
        return []              # o bot nao joga criatura com lampejo fora da vez
    return [card for card in foe.hand if card.info.is_creature and 'flash' in card.info.keywords
            and pays(card.info, foe.open, foe.colors)]


def shielded(view, seat, every=False, how=''):
    """O oponente mostrou uma protecao (indestrutivel, sair de fase, resistencia a magia) e tem mana para ela agora?
    every: que salve a mesa toda; contra limpa-mesa que nao destroi nem da dano, so sair de fase serve."""
    foe = foes(view).get(seat)
    if foe is None or view.seats[seat].is_bot:
        return False           # os bots nao usam essas cartas em resposta
    return any(shields(card.info, every) and pays(card.info, foe.open, foe.colors)
               and (how in ('', 'destroy', 'damage') or 'phase out' in (card.info.text or '').lower()) for card in foe.hand)


def burst(view, seat):
    """([criaturas com impeto que ele mostrou e paga no proximo turno], maior bonus de ataque que ele mostrou)"""
    foe = foes(view).get(seat)
    if foe is None:
        return [], 0
    ready = [card for card in foe.hand if pays(card.info, foe.full, foe.all_colors)]
    haste = [card for card in ready if card.info.is_creature and 'haste' in card.info.keywords and card.power > 0]
    pumps = [trick_of(card.info).power for card in ready if trick_of(card.info) is not None]
    return haste, max(pumps, default=0) if foe.answers else 0


def shown_wipe(view):
    """Alguem mostrou uma limpa-mesa que paga no proximo turno dele?"""
    return any('wipe' in card.info.roles and pays(card.info, foe.full, foe.all_colors) for foe in foes(view).values()
               for card in foe.hand)


def coming(view):
    """[(carta, assento, comandante?, certeza)] do que se sabe que os oponentes podem conjurar no proximo turno deles."""
    found = []
    for foe in foes(view).values():
        for card in foe.hand:
            if not card.info.is_land and pays(card.info, foe.full, foe.all_colors):
                found.append((card, foe.seat, bool(card.is_commander), 0.9))
        for card in foe.top:
            if not card.info.is_land and pays(card.info, foe.full, foe.all_colors):
                found.append((card, foe.seat, bool(card.is_commander), 0.8))
        for card in foe.commanders:
            if pays(card.info, foe.full, foe.all_colors, card.tax):
                found.append((card, foe.seat, True, 0.6))
    return found


# Pares que acabam com a partida sozinhos. So nomes exatos; a peca so conta quando a outra esta a mostra.
COMBOS = (
    ('Isochron Scepter', 'Dramatic Reversal'), ("Thassa's Oracle", 'Demonic Consultation'), ("Thassa's Oracle", 'Tainted Pact'),
    ('Kiki-Jiki, Mirror Breaker', 'Zealous Conscripts'), ('Kiki-Jiki, Mirror Breaker', 'Pestermite'),
    ('Kiki-Jiki, Mirror Breaker', 'Deceiver Exarch'), ('Kiki-Jiki, Mirror Breaker', 'Restoration Angel'),
    ('Kiki-Jiki, Mirror Breaker', 'Felidar Guardian'), ('Splinter Twin', 'Pestermite'), ('Splinter Twin', 'Deceiver Exarch'),
    ('Mikaeus, the Unhallowed', 'Triskelion'), ('Mikaeus, the Unhallowed', 'Walking Ballista'),
    ('Heliod, Sun-Crowned', 'Walking Ballista'), ('Exquisite Blood', 'Sanguine Bond'),
    ('Exquisite Blood', 'Vito, Thorn of the Dusk Rose'), ('Niv-Mizzet, Parun', 'Curiosity'),
    ("Painter's Servant", 'Grindstone'), ('Devoted Druid', 'Vizier of Remedies'), ('Basalt Monolith', 'Rings of Brighthearth'),
    ('Bloodchief Ascension', 'Mindcrank'), ('Felidar Guardian', 'Saheeli Rai'), ('Food Chain', 'Squee, the Immortal'),
)
_PARTNERS = {}
for _one, _two in COMBOS:
    _PARTNERS.setdefault(_one, set()).add(_two)
    _PARTNERS.setdefault(_two, set()).add(_one)


def combo_piece(view, name, seat, card_id=None):
    """`name`, com este oponente, fecha um par conhecido com outra carta dele que todos veem (campo, comando, mao)?"""
    partners = _PARTNERS.get(name)
    if not partners or seat == view.me:
        return False
    if any(perm.name in partners and perm.id != card_id for perm in view.of(seat)):
        return True
    foe = foes(view).get(seat)
    return foe is not None and any(card.name in partners for card in foe.hand + foe.commanders)


def signature(view):
    """O que, mudando, faz o bot refazer a conta do turno: o que os outros mostraram, tem na mesa e de mana aberta,
    as vidas, e as minhas permanentes (so a falta de uma conta: ver `changed`)."""
    others = [[foe.seat, view.seats[foe.seat].life, foe.open, view.seats[foe.seat].hand_count,
               sorted(card.id for card in foe.hand + foe.top), sorted(perm.id for perm in view.of(foe.seat))]
              for foe in foes(view).values()]
    return {'others': zlib.crc32(repr(others).encode()), 'life': view.my.life,
            'mine': sorted(perm.id[:8] for perm in view.of(view.me))}


def changed(old, new):
    """A mesa mudou por fora do meu plano desde a ultima conta? (as permanentes que eu mesmo pus nao contam)"""
    if not old:
        return False
    return old.get('others') != new['others'] or old.get('life') != new['life'] or bool(
        set(old.get('mine') or ()) - set(new['mine']))

