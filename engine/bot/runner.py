"""BOT: o ritmo do bot ao vivo.

Uma tarefa asyncio por partida. Ela chama turn.step (no fio do banco), manda o estado novo
para a mesa e espera um pouco antes do passo seguinte, para o humano conseguir acompanhar.
A tarefa termina quando nao ha nada para o bot fazer (vez do humano, pausa, esperando
bloqueio) e e acordada de novo por `kick`: a cada conexao na mesa e depois de cada jogada.

Como o ponto do turno fica gravado na partida, um reinicio do servico nao perde nada: a
primeira conexao depois dele acorda a tarefa e o bot continua de onde estava.
"""
import asyncio
import logging
import os

from channels.db import database_sync_to_async

from . import seats as S

log = logging.getLogger('engine.bot')

_tasks = {}          # partida -> tarefa em curso
_poked = set()       # partidas que pediram outro passo enquanto um estava em curso
_no_bots = set()     # partidas que ja se sabe que nao tem bot (nao consulta o banco a cada jogada)
MAX_STEPS = 4000     # passos por despertar; seguranca contra um laco sem fim


def delay_for(speed):
    """Pausa entre dois passos do bot, em segundos. BOT_DELAY (ambiente) vale para os testes."""
    forced = os.environ.get('BOT_DELAY')
    if forced:
        try:
            return max(0.0, float(forced))
        except ValueError:
            pass
    return S.SPEEDS.get(speed, S.SPEEDS['normal'])


def kick(game_id):
    """Acorda o bot desta partida, se houver bot e ele nao estiver ja em curso. So no laco de eventos."""
    key = str(game_id)
    if key in _no_bots:
        return
    task = _tasks.get(key)
    if task is not None and not task.done():
        _poked.add(key)      # a jogada chegou no meio de um passo: a tarefa olha a mesa mais uma vez
        return
    _tasks[key] = asyncio.ensure_future(_run(key))


def _look(game_id):
    """(tem bot, ritmo)"""
    from game.models import Game
    from .view import bot_state
    table = Game.objects.filter(id=game_id).values_list('table_state', flat=True).first()
    state = bot_state(table)
    return bool(state.get('seats')), state.get('speed') or 'normal'


async def _broadcast(game_id):
    from channels.layers import get_channel_layer
    from realtime import consumers
    sender = consumers.GameConsumer()
    sender.game_id = game_id
    sender.group_name = 'game_%s' % game_id
    sender.channel_layer = get_channel_layer()
    payloads = await sender.game_state_payloads()
    if payloads:
        await sender.channel_layer.group_send(sender.group_name, {'type': 'game_state_update', 'payloads': payloads})


async def _run(game_id):
    from .turn import step
    try:
        has_bots, speed = await database_sync_to_async(_look)(game_id)
        if not has_bots:
            if len(_no_bots) > 5000:
                _no_bots.clear()
            _no_bots.add(game_id)
            return
        # Um instante antes do primeiro passo: quem acabou de jogar ve a propria jogada assentar
        await asyncio.sleep(min(0.35, delay_for(speed)))
        for _ in range(MAX_STEPS):
            _poked.discard(game_id)
            status = await database_sync_to_async(step)(game_id)
            if status in ('acted', 'wait'):
                await _broadcast(game_id)
            if status != 'acted':
                if game_id in _poked:
                    continue
                return
            _, speed = await database_sync_to_async(_look)(game_id)
            await asyncio.sleep(delay_for(speed))
    except asyncio.CancelledError:
        raise
    except Exception:
        log.exception('tarefa do bot da partida %s parou com erro', game_id)
    finally:
        if _tasks.get(game_id) is asyncio.current_task():
            _tasks.pop(game_id, None)
        _poked.discard(game_id)


def forget(game_id):
    """Uma partida ganhou bots depois de ter sido vista sem eles (so os testes precisam)."""
    _no_bots.discard(str(game_id))
