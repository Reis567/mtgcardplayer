"""SALA: bots nos lugares vagos de uma mesa de amigos.

O bot senta como qualquer jogador (LobbyPlayer com um perfil de sistema) e ja nasce pronto: nunca segura a mesa
nem comeca a partida sozinho. Quem chega pelo convite tem preferencia: com a sala cheia, um bot cede o lugar.
Sala em que so sobraram bots se esvazia. `deck` vazio num bot quer dizer sorteado na hora de comecar.
"""
from engine.bot import LEVELS
from engine.bot import seats as S

from .models import LobbyPlayer

DEFAULT_LEVEL = 'medio'


class RoomError(ValueError):
    """O pedido nao pode ser atendido; o texto e para o jogador."""


def of(lobby):
    return lobby.players.filter(player__is_bot=True)


def _open(lobby):
    lobby.refresh_from_db()
    if lobby.status != 'waiting' or lobby.game_id:
        raise RoomError('A partida desta mesa já começou.')


def _profile(lobby, level, skip=None):
    """Um perfil deste nivel que ainda nao esta sentado aqui ("Bot Bom", "Bot Bom 2"...)."""
    from engine.bot.setup import level_profile
    if level not in LEVELS:
        raise RoomError('Nível de bot desconhecido.')
    taken = set(lobby.players.exclude(pk=skip).values_list('player_id', flat=True))
    for index in range(12):
        profile = level_profile(level, index)
        if profile.pk not in taken:
            return profile
    raise RoomError('Bots demais nesta mesa.')


def _deck(deck_id):
    from decks.models import Deck
    if not deck_id:
        return None
    deck = Deck.playable().filter(id=deck_id).first()
    if deck is None:
        raise RoomError('Esse deck não está mais disponível. Escolha outro ou deixe sorteado.')
    return deck


def add(lobby, level=DEFAULT_LEVEL, deck_id=None):
    _open(lobby)
    taken = set(lobby.players.values_list('seat_position', flat=True))
    if len(taken) >= lobby.max_players:
        raise RoomError('A mesa está cheia.')
    deck = _deck(deck_id)
    return LobbyPlayer.objects.create(lobby=lobby, player=_profile(lobby, level), deck=deck, is_ready=True,
                                      seat_position=next(seat for seat in range(99) if seat not in taken))


def change(lobby, player_id, level, deck_id=None):
    _open(lobby)
    row = of(lobby).select_related('player').filter(player_id=player_id).first()
    if row is None:
        raise RoomError('Esse bot já saiu da mesa.')
    row.deck = _deck(deck_id)
    if row.player.bot_level != level:
        row.player = _profile(lobby, level, skip=row.pk)
    row.save(update_fields=['player', 'deck'])
    return row


def remove(lobby, player_id):
    _open(lobby)
    if not of(lobby).filter(player_id=player_id).delete()[0]:
        raise RoomError('Esse bot já saiu da mesa.')


def fill(lobby, level=DEFAULT_LEVEL):
    """Um bot em cada lugar vago."""
    while lobby.players.count() < lobby.max_players:
        add(lobby, level)


def make_room(lobby):
    """Chegou gente e a sala esta cheia: o ultimo bot que sentou cede o lugar. False se so ha gente."""
    if lobby.players.count() < lobby.max_players:
        return True
    last = of(lobby).order_by('-joined_at', '-seat_position').first()
    if last is None:
        return False
    last.delete()
    return True


def tidy(lobby):
    """Sem ninguem (nem lugar guardado), os bots tambem saem: sala so de bots nao fica aberta."""
    if not lobby.game_id and not lobby.players.filter(player__is_bot=False).exists():
        of(lobby).delete()


def draw_decks(rows):
    """Escolhe o deck dos bots que estao sem um que sirva, sem repetir comandante enquanto houver outro. Grava."""
    from engine.bot.setup import SoloError, draw_deck
    taken = {row.deck.commander_id for row in rows if row.deck_id and row.deck.is_valid}
    pool = None
    for row in rows:
        if not row.player.is_bot or (row.deck_id and row.deck.is_valid):
            continue
        try:
            row.deck, pool = draw_deck(taken, pool)
        except SoloError as problem:
            raise RoomError(str(problem)) from None
        taken.add(row.deck.commander_id)
        row.save(update_fields=['deck'])


def bot_seats(game):
    """{assento: {'level'}} dos bots de uma partida que acabou de nascer, para o estado gravado dela."""
    found = {}
    for gp in game.players.select_related('player'):
        S.remember(gp.id, gp.player.is_bot)
        if gp.player.is_bot:
            found[str(gp.seat_position)] = {'level': gp.player.bot_level or DEFAULT_LEVEL}
    return found
