"""BOT: cria a partida contra a maquina.

A partida nasce pelo mesmo caminho das outras (lobby.start.start_game): uma mesa do tipo
'solo' com o humano e os bots ja prontos, iniciada na hora, sem sala de espera. Cada bot e
um PlayerProfile de sistema (seats.bot_profile) sentado com um deck de verdade.
"""
import random
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from . import LEVELS, MAX_BOTS, level_name
from . import seats as S
from .view import BOT_KEY


class SoloError(Exception):
    """A partida solo nao pode ser criada; a mensagem e para o jogador."""


def valid_decks():
    from decks.models import Deck
    group = Deck.visible().filter(is_valid=True)
    return group if group.exists() else Deck.playable()      # PRONTOS: grupo sem deck nenhum usa os de loja


ASKING = 'always'        # partida com gente: o bot conjura e pergunta "resolve?" (windows.py)


def level_profile(level, index):
    """O perfil do bot numero `index` (a partir de 0) deste nivel, seja qual for o numero."""
    return S.bot_profile(level, index) if index < MAX_BOTS else _extra_profile(level, index)


def draw_deck(taken, pool=None, rng=None):
    """(deck sorteado sem repetir comandante de `taken` enquanto houver outro, lista ja lida para o proximo sorteio)."""
    pool = pool if pool is not None else list(valid_decks().select_related('commander'))
    if not pool:
        raise SoloError('Não há deck válido para o bot usar.')
    return (rng or random).choice([option for option in pool if option.commander_id not in taken] or pool), pool


def bot_table(seats, speed='normal', counter=True, started=False, asking=''):
    """O estado dos bots com que uma partida nasce (table_state['bot']). seats: {assento: {'level'}}."""
    return {'seats': seats, 'started': bool(started), 'paused': False,
            'speed': speed if speed in S.SPEEDS else 'normal',
            'counter': bool(counter),       # CEREBRO
            'asking': asking}               # windows.py: '' = o bot joga direto, sem perguntar "resolve?"


def create_solo_game(player, deck, bots, rng=None, speed='normal', humans=True, counter=True, asking=''):
    """Cria e inicia a partida. Devolve o Game.

    player, deck   o humano e o deck dele (None, None na simulacao: so bots)
    bots           [{'level': 'medio', 'deck': Deck ou None (sorteado)}], de 1 a 3 (ate 4 sem humano)
    counter        CEREBRO: os bots Bom e Hard podem anular magicas (opcao "bots podem anular", ligada por padrao)
    asking         o bot espera a resposta da mesa a cada magica: '' (simulacao, laboratorio) | windows.MODES
    """
    from game.models import Game
    from lobby.models import Lobby, LobbyPlayer
    from lobby.start import start_game

    rng = rng or random.Random()
    limit = MAX_BOTS if player is not None else MAX_BOTS + 1
    if not bots or len(bots) > limit:
        raise SoloError('Escolha de 1 a %d bots.' % MAX_BOTS)
    if player is not None and (deck is None or not deck.is_valid):
        raise SoloError('Escolha um deck válido para jogar.')
    pool = None
    seated = []
    used = {}
    for entry in bots:
        level = entry.get('level')
        if level not in LEVELS:
            raise SoloError('Nível de bot desconhecido.')
        bot_deck = entry.get('deck')
        if bot_deck is None:
            taken = {seat_deck.commander_id for _, seat_deck in seated} | ({deck.commander_id} if deck is not None else set())
            bot_deck, pool = draw_deck(taken, pool, rng)
        elif not bot_deck.is_valid:
            raise SoloError('O deck escolhido para o bot não é válido.')
        index = used.get(level, 0)
        used[level] = index + 1
        if index >= MAX_BOTS + 1:
            raise SoloError('Bots demais do mesmo nível.')
        profile = level_profile(level, index)
        seated.append((profile, bot_deck))

    with transaction.atomic():
        if player is not None:
            name = '%s contra a máquina' % player.nickname
        else:
            name = 'Simulação de bots'
        lobby = Lobby.objects.create(name=name[:100], kind='solo', min_players=2, max_players=len(seated) + 1)
        now = timezone.now()
        order = ([(player, deck)] if player is not None else []) + seated
        for position, (profile, seat_deck) in enumerate(order):
            row = LobbyPlayer.objects.create(lobby=lobby, player=profile, deck=seat_deck, is_ready=True, seat_position=position)
            # A ordem dos assentos segue joined_at: o humano e sempre o assento 0
            LobbyPlayer.objects.filter(pk=row.pk).update(joined_at=now + timedelta(milliseconds=position))
        result = start_game(lobby.id)
        if not result.get('success'):
            raise SoloError(result.get('error') or 'Não foi possível iniciar a partida.')
        game = Game.objects.get(id=result['game_id'])
        game.kind = 'solo'
        seats = {}
        for gp in game.players.select_related('player').all():
            S.remember(gp.id, gp.player.is_bot)
            if gp.player.is_bot:
                seats[str(gp.seat_position)] = {'level': gp.player.bot_level}
        table = dict(game.table_state or {})
        table[BOT_KEY] = bot_table(seats, speed, counter, started=player is None, asking=asking if player is not None else '')
        game.table_state = table
        game.save(update_fields=['kind', 'table_state'])
    return game


def _extra_profile(level, index):
    """Quarto bot do mesmo nivel (so a simulacao pede): perfil de sistema a mais."""
    from accounts.models import PlayerProfile
    name = 'Bot %s %d' % (level_name(level), index + 1)
    slug = 'bot-%s-%d' % (level, index + 1)
    profile = PlayerProfile.objects.filter(slug=slug, is_bot=True).first()
    if profile is None:
        profile = PlayerProfile.objects.create(
            nickname=name, slug=slug, is_bot=True, bot_level=level, active=False,
            avatar_color=S.BOT_COLORS[0], avatar_url='/static/img/bot/%s.svg' % level)
    return profile


def opening_hands(game, rng=None):
    """Mulligan dos bots (feito logo depois de criar a partida)."""
    from .turn import mulligans
    done = {}
    for seat in sorted(int(key) for key in (game.table_state or {}).get(BOT_KEY, {}).get('seats', {})):
        try:
            done[seat] = mulligans(game.id, seat, rng)
        except Exception:
            import logging
            logging.getLogger('engine.bot').exception('mulligan do bot falhou na partida %s, assento %s', game.id, seat)
    return done
