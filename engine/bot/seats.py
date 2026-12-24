"""BOT: os assentos dos bots. Perfis de sistema, quem e bot numa partida e o estado gravado.

O estado dos bots de uma partida mora em Game.table_state['bot'] (sem migracao):
    seats    {assento: {'level', 'turn', 'stage', 'fresh': [...], 'land': bool, 'skip': [...], 'acts': n, 'temp': {...}}}
    started  o humano ja mandou comecar (antes disso os bots esperam o mulligan dele)
    paused   o humano pausou os bots
    speed    'slow' | 'normal' | 'fast'
    combat   ataque de um bot esperando os bloqueios do humano
    last     resultado do ultimo combate que envolveu o humano (para a tela mostrar)
"""
import threading

from . import LEVELS, LEVEL_NAMES, MAX_BOTS
from .view import BOT_KEY, bot_state

BOT_COLORS = ('#9aa3ad', '#b9a98a', '#8d9c8f')    # tons neutros: o destaque da mesa continua sendo o amarelo
SPEEDS = {'slow': 1.7, 'normal': 0.95, 'fast': 0.4}

_bot_gp = {}
_bot_gp_guard = threading.Lock()


def bot_profile(level, index):
    """Perfil de sistema do bot (criado na primeira vez). index: 0, 1 ou 2."""
    from accounts.models import PlayerProfile
    if level not in LEVELS:
        raise ValueError('nivel de bot desconhecido: %r' % (level,))
    index = max(0, min(MAX_BOTS - 1, int(index)))
    slug = 'bot-%s-%d' % (level, index + 1)
    profile = PlayerProfile.objects.filter(slug=slug).first()
    name = 'Bot %s' % LEVEL_NAMES[level] + ('' if index == 0 else ' %d' % (index + 1))
    if profile is None:
        profile = PlayerProfile.objects.create(
            nickname=name, slug=slug, is_bot=True, bot_level=level, active=False, is_preset=False,
            avatar_color=BOT_COLORS[index], avatar_url='/static/img/bot/%s.svg' % level,
        )
    elif not profile.is_bot or profile.active or profile.bot_level != level:
        # Um perfil de gente com esse endereco nao vira bot: o bot ganha outro
        if not profile.is_bot:
            return _fallback_profile(level, index, name)
        profile.active = False
        profile.bot_level = level
        profile.save(update_fields=['active', 'bot_level'])
    return profile


def _fallback_profile(level, index, name):
    from accounts.models import PlayerProfile
    profile = PlayerProfile.objects.filter(is_bot=True, bot_level=level, nickname=name).first()
    if profile is None:
        profile = PlayerProfile.objects.create(
            nickname=name, is_bot=True, bot_level=level, active=False,
            avatar_color=BOT_COLORS[index], avatar_url='/static/img/bot/%s.svg' % level)
    return profile


def is_bot_gp(game_player_id):
    """Este GamePlayer e de um bot? (guardado: isso nunca muda)"""
    if game_player_id is None:
        return False
    known = _bot_gp.get(game_player_id)
    if known is not None:
        return known
    from game.models import GamePlayer
    found = bool(GamePlayer.objects.filter(id=game_player_id).values_list('player__is_bot', flat=True).first())
    with _bot_gp_guard:
        if len(_bot_gp) > 20000:
            _bot_gp.clear()
        _bot_gp[game_player_id] = found
    return found


def remember(game_player_id, is_bot):
    with _bot_gp_guard:
        _bot_gp[game_player_id] = bool(is_bot)


def has_bots(game):
    return bool(bot_state(game.table_state).get('seats'))


def change(game_id, fn):
    """Aplica fn(estado dos bots) e grava. Devolve o que fn devolver."""
    from realtime.consumers import update_table

    def apply(table):
        state = dict(bot_state(table))
        result = fn(state)
        table[BOT_KEY] = state
        return result
    return update_table(game_id, apply)


def change_seat(game_id, seat, fn):
    """Aplica fn(estado do assento) e grava."""
    def apply(state):
        seats = dict(state.get('seats') or {})
        mine = dict(seats.get(str(seat)) or {})
        result = fn(mine)
        seats[str(seat)] = mine
        state['seats'] = seats
        return result
    return change(game_id, apply)


def mark_fresh(game_id, seat, ids):
    """Cartas que entraram no campo do bot neste turno (enjoo de invocacao)."""
    ids = [str(item) for item in ids]
    if not ids:
        return

    def apply(mine):
        mine['fresh'] = list(dict.fromkeys(list(mine.get('fresh') or []) + ids))[-80:]
    change_seat(game_id, seat, apply)
