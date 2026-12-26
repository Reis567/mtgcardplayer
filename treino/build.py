"""TREINO: da montagem feita na pagina para uma partida na mesa.

A montagem (`setup`), sempre passada por `clean`:
    deck    id do deck do jogador            foe     'dummy' (boneco) ou 'bot'
    level   nivel do bot                     foe_deck  id do deck do bot ('' = sorteado)
    first   'me' | 'foe' | 'any'             custom  False = partida comum, desde a mao inicial
    lands   terrenos do deck ja na mesa      fill    completar a mao ate 7
    me      {life, hand, field, grave, exile, top, mix}: listas de ids de carta, com repeticao
            (mix: embaralhadas no deck)
    them    {life, hand, field, grave}
"""
import random

from django.db import transaction

from .models import Training
from .tables import TrainingError, mark_turn

ZONES = {'me': ('hand', 'field', 'grave', 'exile', 'top', 'mix'), 'them': ('hand', 'field', 'grave')}
PLACE = {'hand': 'hand', 'field': 'battlefield', 'grave': 'graveyard', 'exile': 'exile'}
MOST = 40            # cartas por lado
MAX_LANDS = 15
DUMMY = 'Boneco de treino'


def number(value, default, low, high):
    try:
        return max(low, min(high, int(value)))
    except (TypeError, ValueError):
        return default


def training_decks():
    """Decks do grupo e de loja; nao precisam estar validos: treino serve para deck pela metade."""
    from decks.models import Deck
    return Deck.commanders().filter(is_archived=False, commander__isnull=False, owner__is_bot=False)


def clean(raw):
    from cards.models import Card
    from engine.bot import LEVELS
    raw = raw if isinstance(raw, dict) else {}
    out = {'deck': str(raw.get('deck') or '')[:40], 'foe_deck': str(raw.get('foe_deck') or '')[:40],
           'foe': 'bot' if raw.get('foe') == 'bot' else 'dummy',
           'level': raw.get('level') if raw.get('level') in LEVELS else 'bom',
           'first': raw.get('first') if raw.get('first') in ('me', 'foe') else 'any',
           'custom': raw.get('custom') is True, 'fill': raw.get('fill') is not False,
           'lands': number(raw.get('lands'), 0, 0, MAX_LANDS)}
    asked = set()
    for side, zones in ZONES.items():
        given = raw.get(side) if isinstance(raw.get(side), dict) else {}
        out[side] = {'life': number(given.get('life'), 40, 1, 999)}
        left = MOST
        for zone in zones:
            ids = [item for item in (given.get(zone) if isinstance(given.get(zone), list) else [])
                   if isinstance(item, int) and not isinstance(item, bool) and 0 < item < 2 ** 31][:left]
            left -= len(ids)
            asked.update(ids)
            out[side][zone] = ids
    known = set(Card.every.filter(id__in=asked).values_list('id', flat=True))
    for side, zones in ZONES.items():
        for zone in zones:
            out[side][zone] = [item for item in out[side][zone] if item in known]
    return out


def find_deck(value, decks=None):
    from accounts.views import parse_uuid
    wanted = parse_uuid(value)
    return (decks if decks is not None else training_decks()).select_related(
        'commander', 'partner_commander', 'owner').filter(id=wanted).first() if wanted else None


def dummy_profile():
    from accounts.models import PlayerProfile
    profile, _ = PlayerProfile.objects.get_or_create(slug='bot-boneco', defaults={
        'nickname': DUMMY, 'is_bot': True, 'bot_level': 'noob', 'active': False,
        'avatar_color': '#9aa3ad', 'avatar_url': '/static/img/bot/noob.svg'})
    return profile


def _seat(game, gp, plan, commanders, library, rng, lands=0, fill=0):
    """Poe as cartas de um lado da mesa. Devolve os ids que ja estao no campo."""
    from cards.models import INVENTED, Card
    from game.models import GameObject
    from realtime.consumers import row_for
    cards = Card.every.in_bulk({item for zone in plan.values() if isinstance(zone, list) for item in zone})
    rng.shuffle(library)
    rows, waiting = [], list(commanders)

    def put(card, zone, position=0, leader=False):
        row = GameObject(game=game, card=card, owner=gp, controller=gp, zone=zone, zone_position=position, is_commander=leader)
        if zone == 'battlefield':
            row.battlefield_row = row_for(row)
        rows.append(row)

    def pull(card):
        """A carta sai do deck se estiver nele (qualquer edicao); se nao, vem de fora."""
        if card.set_code == INVENTED:
            return card            # pode ter o nome de uma carta de verdade, com outro custo ou texto
        place = next((i for i, item in enumerate(library) if item.id == card.id), None)
        if place is None:
            place = next((i for i, item in enumerate(library) if item.name == card.name), None)
        return library.pop(place) if place is not None else card

    top = []
    for zone in ('field', 'hand', 'grave', 'exile', 'top'):
        for spot, pk in enumerate(plan.get(zone) or []):
            card = cards[pk]
            leader = next((item for item in waiting if item.name == card.name), None) if zone != 'top' and card.set_code != INVENTED else None
            if leader is not None:
                waiting.remove(leader)
                put(leader, PLACE[zone], spot, True)
            elif zone == 'top':
                top.append(pull(card))
            else:
                put(pull(card), PLACE[zone], spot)
    if plan.get('mix'):
        library.extend(cards[pk] for pk in plan['mix'])
        rng.shuffle(library)
    for leader in waiting:
        put(leader, 'command', leader=True)
    for spot in range(lands):
        place = next((i for i, item in enumerate(library) if 'Land' in (item.type_line or '').split(' // ')[0]), None)
        if place is None:
            break
        put(library.pop(place), 'battlefield', 50 + spot)
    held = len(plan.get('hand') or [])
    for spot in range(held, fill):
        if library:
            put(library.pop(), 'hand', spot)
    for spot, card in enumerate(top + library):
        put(card, 'library', 10 + spot)
    GameObject.objects.bulk_create(rows)
    return [str(row.id) for row in rows if row.zone == 'battlefield']


def _library(deck):
    return [row.card for row in deck.cards.select_related('card') for _ in range(row.quantity)]


def create(player, raw, rng=None):
    """Cria a partida de treino e devolve o Game. Levanta TrainingError com a frase para o jogador."""
    from game.models import Game, GameAction, GamePlayer
    from engine.bot import seats
    from engine.bot.setup import opening_hands, valid_decks
    from engine.bot.view import BOT_KEY

    rng = rng or random.Random()
    setup = clean(raw)
    deck = find_deck(setup['deck'])
    if deck is None:
        raise TrainingError('Escolha o deck com que você vai treinar.')
    mine = _library(deck)
    if len(mine) < 7:
        raise TrainingError('Esse deck ainda tem menos de 7 cartas.')
    dummy = setup['foe'] == 'dummy'
    if dummy:
        foe, foe_deck = dummy_profile(), deck
    else:
        foe = seats.bot_profile(setup['level'], 0)
        foe_deck = find_deck(setup['foe_deck'], valid_decks()) or find_deck(setup['foe_deck'], training_decks().filter(is_valid=True))
        if setup['foe_deck'] and foe_deck is None:
            raise TrainingError('O deck escolhido para o bot não está mais disponível.')
        if foe_deck is None:
            pool = list(valid_decks().select_related('commander', 'partner_commander'))
            foe_deck = rng.choice([item for item in pool if item.commander_id != deck.commander_id] or pool or [deck])
    custom = setup['custom']
    empty = {zone: [] for zone in ZONES['me']}
    plans = [setup['me'], setup['them']] if custom else [{'life': 40, **empty}, {'life': 40, **empty}]
    first = {'me': 0, 'foe': 1}.get(setup['first'], rng.randint(0, 1))
    if dummy:
        first = 0          # o boneco so passaria a vez

    with transaction.atomic():
        game = Game.objects.create(status='setup', kind='solo')
        me = GamePlayer.objects.create(game=game, player=player, deck=deck, seat_position=0, life=plans[0]['life'])
        other = GamePlayer.objects.create(game=game, player=foe, deck=foe_deck, seat_position=1, life=plans[1]['life'])
        seats.remember(me.id, False)
        seats.remember(other.id, True)
        leaders = lambda item: [card for card in (item.commander, item.partner_commander) if card]
        field = _seat(game, me, plans[0], leaders(deck), mine, rng, setup['lands'] if custom else 0,
                      7 if not custom or setup['fill'] else 0)
        theirs = _seat(game, other, plans[1], [] if dummy else leaders(foe_deck), [] if dummy else _library(foe_deck), rng,
                       0 if dummy or not custom else setup['lands'], 0 if dummy else 7)
        # Mao escolhida ou boneco: nada de mulligan de bot para esperar
        ready = custom and bool(setup['me']['hand'] or field)
        game.table_state = {
            'steady': {'turn': 1, 'ids': field if first == 0 else theirs},
            BOT_KEY: {'seats': {'1': {'level': foe.bot_level, **({'dummy': True} if dummy else {})}},
                      'started': ready, 'paused': False, 'speed': 'normal', 'counter': True}}
        game.active_player_seat, game.turn_number = first, 1
        game.current_phase, game.status = 'main1', 'active'
        game.save()
        Training.objects.create(game=game, owner=player, setup=setup)
        GameAction.objects.create(game=game, action_type='game_start', turn_number=1, phase='main1',
                                  display_text='Treino iniciado!' if not custom else 'Treino iniciado, com a situação montada!')
    if not dummy and not (custom and setup['them']['hand']):
        opening_hands(game)
    game.refresh_from_db()
    mark_turn(game)
    return game
