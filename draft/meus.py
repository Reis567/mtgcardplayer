"""DRAFT: os decks que ficaram dos drafts. Ver, copiar a lista e jogar de novo contra um bot.

O amistoso e uma partida de draft comum (game/limited.py) sem torneio atras: mesma mesa, mesmas regras,
e o resultado nao conta para nada.
"""
import logging
import random

from django.db import transaction
from django.utils import timezone

from decks.models import Deck

from . import bots, bridge, ratings, service, surprises
from .models import DraftEvent, DraftSeat

log = logging.getLogger('draft')

LIMIT = 40
FRIENDLY = 'friendly'      # chave no registro da partida: amistoso de quem


def _rows(deck):
    """[(carta, quantidade)] do principal, na ordem de custo."""
    rows = [(row.card, row.quantity) for row in deck.cards.select_related('card')]
    return sorted(rows, key=lambda row: ('Land' in (row[0].type_line or ''), row[0].cmc or 0, row[0].name))


def text_list(deck):
    """Lista em texto, no formato que o app e os outros sites leem."""
    main = (f'1 {deck.commander.name}\n' if deck.commander_id else '') + '\n'.join(f'{quantity} {card.name}' for card, quantity in _rows(deck))
    side = '\n'.join(f'{row.quantity} {row.card.name}' for row in deck.board_cards('sideboard').select_related('card').order_by('card__name'))
    return main + (f'\n\nSideboard\n{side}' if side else '')


def _pilot(seat):
    """O lugar que jogou o torneio com este deck: na troca surpresa, foi o outro sorteado."""
    other = surprises.partner(seat.event, seat.position)
    return seat.position if other is None else other


def decks_of(player):
    """Os decks de draft deste jogador, do mais novo para o mais velho."""
    seats = DraftSeat.objects.filter(player=player, deck__isnull=False, event__test=False).exclude(event__status=DraftEvent.CANCELLED) \
        .select_related('event', 'deck__commander').order_by('-event__created_at')[:LIMIT]
    result = []
    for seat in seats:
        rows = _rows(seat.deck)
        spells = [(card, quantity) for card, quantity in rows if 'Land' not in (card.type_line or '').split(' // ')[0]]
        place = bridge.standings(seat.event).get(_pilot(seat), {}) if seat.event.status == DraftEvent.FINISHED else {}
        count = dict.fromkeys(ratings.COLORS, 0)
        for card, quantity in spells:
            for color in ratings.cost_colors(card.mana_cost, card.colors):
                count[color] += quantity
        best = sorted(spells, key=lambda row: -ratings.sheet_of(row[0], reads=False).score)[:5]
        result.append({
            'leader': seat.deck.commander, 'id': str(seat.deck_id), 'event': seat.event, 'name': seat.event.name, 'line': service.event_face(seat.event),
            'colors': ''.join(color for color, total in count.items() if total >= 3) or seat.deck.color_identity,
            'when': timezone.localtime(seat.event.created_at), 'place': place.get('place'), 'wins': place.get('wins'), 'losses': place.get('losses'),
            'creatures': sum(quantity for card, quantity in spells if 'Creature' in (card.type_line or '')),
            'spells': sum(quantity for card, quantity in spells if 'Creature' not in (card.type_line or '')),
            'lands': sum(quantity for card, quantity in rows) - sum(quantity for _, quantity in spells),
            'best': [card for card, _ in best], 'art': (seat.deck.commander.image_normal if seat.deck.commander_id else '') or (best[0][0].image_normal if best else ''), 'text': text_list(seat.deck),
            'open': seat.event.status == DraftEvent.PLAYING, 'ready': seat.deck.is_valid,
        })
    return result


def open_friendly(player):
    """O amistoso em andamento deste jogador, se houver."""
    from game.limited import DRAFT_KIND, match_of
    from game.models import Game
    games = Game.objects.filter(kind=DRAFT_KIND, players__player=player).exclude(status='finished').order_by('-created_at')[:10]
    return next((game for game in games if match_of(game).get(FRIENDLY)), None)


def _rival(seat, rng):
    """Deck de bot do mesmo draft (mesmas cartas, briga justa); sem bot na mesa, de outro draft do mesmo tipo."""
    decks = DraftSeat.objects.filter(player__is_bot=True, deck__is_valid=True, deck__format=Deck.LIMITED, deck__commander__isnull=True).select_related('player', 'deck')
    near = list(decks.filter(event=seat.event)) or list(decks.filter(event__kind=seat.event.kind).order_by('-event__created_at')[:8]) \
        or list(decks.order_by('-event__created_at')[:8])
    return rng.choice(near) if near else None


def _build_rival(seat, rng):
    """Nenhum bot tem deck guardado: monta um com seis pacotes do mesmo tipo de draft."""
    from decks.limited import save_limited_deck
    from . import boosters
    event = seat.event
    opener = boosters.Opener(event, rng)
    cards = [card for number in range(6) for card in opener.open(number % event.packs + 1)]
    pool = [(str(index), sheet) for index, sheet in enumerate(ratings.sheets({card.pk for card in cards})[card.pk] for card in cards)]
    built = bots.auto_build(pool, for_bot=True)
    main = [(cards[int(token)], 1) for token in built['main']]
    main += [(bridge.basic_card(color), amount) for color, amount in built['basics'].items() if amount]
    bot = service._bot(event.bot_level, 0)
    return bot, save_limited_deck(bot, f'Amistoso: {event.name}'[:100], main, [])


def play_bot(player, deck_id, rng=None):
    """Abre um amistoso contra um bot com este deck. Devolve o endereco da mesa."""
    from game.limited import LimitedError, create_match_game, finish
    rng = rng or random.SystemRandom()
    seat = DraftSeat.objects.filter(player=player, deck_id=deck_id).select_related('event', 'deck').first()
    if seat is None:
        raise service.DraftError('Este deck não é seu.', 'forbidden')
    if seat.deck.commander_id:
        raise service.DraftError('O amistoso é de um contra um, com 20 de vida: deck com comandante não entra.', 'deck')
    if seat.event.status == DraftEvent.PLAYING:
        raise service.DraftError('Espere o torneio deste draft acabar para jogar amistosos com o deck.', 'phase')
    found = _rival(seat, rng)
    bot, deck = (found.player, found.deck) if found else _build_rival(seat, rng)
    with transaction.atomic():
        old = open_friendly(player)
        if old:                    # um de cada vez: o anterior nao fica aberto para sempre
            finish(old, reason='closed', text='Amistoso encerrado: outro começou no lugar')
        try:
            game = create_match_game(
                [(player, seat.deck), (bot, deck)], best_of=1, game_number=1, rng=rng,
                source={'title': f'Amistoso: {seat.event.name}'[:80], 'url': '/draft/decks/', FRIENDLY: str(player.pk)})
        except LimitedError as problem:
            raise service.DraftError(str(problem), 'deck') from None
    return f'/game/{game.pk}/'


def close_friendly(player):
    from game.limited import finish
    game = open_friendly(player)
    return bool(game and finish(game, reason='closed', text='Amistoso encerrado'))
