"""BOT: as maos do bot. Executa acoes de mesa em nome de um assento, pelo mesmo caminho de um jogador.

`Actor.act` chama GameConsumer.execute_game_action (a mesma funcao que atende o WebSocket):
mesmas regras, mesmo registro, mesma pilha de desfazer. Nao ha conexao: o consumer aqui e so
o portador de partida, perfil e assento.

Dentro de uma acao de humano (bot_block, bot_attack) usa-se `inner`, que chama a acao interna
sem abrir outra entrada no desfazer: tudo o que o combate fez volta junto com a acao do humano.
"""
import logging

from django.db import transaction

log = logging.getLogger('engine.bot')

# Na simulacao em massa a pilha de desfazer (um retrato da partida por jogada) e desligada:
# ninguem vai desfazer nada e ela e o que mais custa. Ao vivo fica sempre ligada.
UNDO = True


def _consumers():
    from realtime import consumers
    return consumers


class Actor:
    def __init__(self, game_id, game_player, bot=True):
        consumers = _consumers()
        self.game_id = str(game_id)
        self.gp = game_player
        self.seat = game_player.seat_position
        self.nick = game_player.player.nickname
        self.consumer = consumers.GameConsumer()
        self.consumer.game_id = self.game_id
        self.consumer.player_id = str(game_player.player_id)
        self.consumer.seat = self.seat
        self.consumer.is_bot_actor = bool(bot)   # BOT: abre as acoes internas (bot_say, bot_tap...)

    def act(self, action, data=None):
        """Uma jogada completa (transacao, desfazer, numero de ordem), como a de um jogador."""
        consumers = _consumers()
        if not UNDO:
            return self.inner(action, data)
        from . import memory
        run = consumers.GameConsumer.__dict__['execute_game_action'].func
        held = memory.before(self.game_id, action, data)
        result = run(self.consumer, action, dict(data or {}), None)
        memory.after(held, self.seat, result)              # CEREBRO: o que esta jogada deixou publico
        return result

    def run(self, action, data):
        from . import memory
        held = memory.before(self.game_id, action, data)
        result = self.consumer._execute_game_action(action, data)
        memory.after(held, self.seat, result)              # CEREBRO
        return result

    def inner(self, action, data=None):
        """A mesma jogada, dentro de uma transacao que ja esta aberta (sem entrada propria no desfazer)."""
        with transaction.atomic():
            result = self.run(action, dict(data or {}))
        consumers = _consumers()
        consumers._rev[0] += 1
        return result

    def ok(self, action, data=None, inner=False):
        result = (self.inner if inner else self.act)(action, data)
        if not (isinstance(result, dict) and result.get('success')):
            raise BotActionFailed('%s: %s' % (action, (result or {}).get('error') if isinstance(result, dict) else result))
        return result

    def say(self, text, kind='manual', data=None, inner=False):
        """Linha do registro escrita pelo bot (o que ele fez, em portugues)."""
        payload = {'text': text, 'kind': kind, 'data': data or {}}
        return (self.inner if inner else self.act)('bot_say', payload)


class BotActionFailed(Exception):
    """Uma acao de mesa do bot foi recusada. Quem chama decide: tentar outra coisa ou passar o turno."""


def actor_for_seat(game, seat):
    from game.models import GamePlayer
    gp = GamePlayer.objects.select_related('player').filter(game=game, seat_position=seat).first()
    return None if gp is None else Actor(game.id, gp, bot=bool(gp.player.is_bot))
