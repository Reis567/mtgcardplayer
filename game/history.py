"""Quais partidas contam: o ponto unico de historico e estatistica.

So a partida `kind == 'normal'` entra em historico, perfil, pagina de deck, placar,
ranking, pagina do grupo e analises. Partida de teste ('test') e partida contra a
maquina ('solo') ficam de fora de tudo isso, do comeco ao fim.

Quem le partidas para mostrar historico ou fazer conta passa por aqui:

    Game.objects.counted()             partidas que contam
    GamePlayer.objects.counted()       assentos de partidas que contam
    counted_q('gameplayer__game__')    a mesma condicao, a partir de outro modelo

Consulta que precisa de TODAS as partidas (abrir a mesa, a pagina e o replay de uma
partida, "em andamento", "assistir", saber se um deck ja foi usado) continua usando
`.objects` direto, e diz por que no lugar.

Tambem mora aqui o que tira uma partida do historico (ela vira 'test'), a faxina que
apaga de vez as partidas de teste encerradas ha mais de KEEP_HOURS horas e as partidas
contra a maquina encerradas ha mais de SOLO_KEEP_DAYS dias, e o "Apagar partida" de uma
partida em andamento (delete_mode, delete_now).
"""
from datetime import datetime, timedelta

from django.db import models, transaction
from django.db.models import Max, Q
from django.utils import timezone

COUNTED_KIND = 'normal'
TEST_KIND = 'test'
POD_KIND = 'pod'           # a mesa de um draft de Commander: idem
DRAFT_KIND = 'draft'       # MESA-LIMITADA: jogo de um torneio de draft: conta so para o torneio e nunca e apagado daqui
SOLO_KIND = 'solo'         # contra a maquina: nao conta e so existe para quem joga nela

BOTS_KIND = 'bots'         # SALA: mesa de amigos completada com bots: nao conta para ninguem; quem quiser assiste

KEEP_HOURS = 24            # partida de teste encerrada fica esse tempo antes de ser apagada
SOLO_KEEP_DAYS = 7         # partida contra a maquina encerrada fica esse tempo (resumo, replay, "jogar de novo")
KEEP = {TEST_KIND: timedelta(hours=KEEP_HOURS), SOLO_KIND: timedelta(days=SOLO_KEEP_DAYS),
        BOTS_KIND: timedelta(days=SOLO_KEEP_DAYS)}
PURGE_KINDS = (TEST_KIND, SOLO_KIND, BOTS_KIND)   # so estas saem na faxina; partida que conta nunca e apagada

KIND_TAGS = {
    'test': {'label': 'Teste', 'icon': 'flask', 'hint': 'Partida de teste: não entra no histórico nem nas estatísticas'},
    'solo': {'label': 'Contra a máquina', 'icon': 'robot',
             'hint': 'Partida contra a máquina: não entra no histórico nem nas estatísticas'},
    'bots': {'label': 'Com bots', 'icon': 'robot',
             'hint': 'Mesa completada com bots: não entra no histórico nem nas estatísticas'},
    'pod': {'label': 'Draft de Commander', 'icon': 'cards-three',
            'hint': 'A mesa de um draft de Commander: não entra no histórico nem nas estatísticas'},
    # MESA-LIMITADA
    'draft': {'label': 'Um contra um', 'icon': 'cards-three',
              'hint': 'Partida de draft ou de deck dos mundiais: conta para o torneio ou o duelo, não para os números de Commander'},
}


def counted_q(prefix=''):
    """Q de "partida que conta". prefix leva ate a partida: 'game__' num GamePlayer,
    'gameplayer__game__' num PlayerProfile."""
    return Q(**{prefix + 'kind': COUNTED_KIND})


class GameQuerySet(models.QuerySet):
    def counted(self):
        """So as partidas que entram em historico e estatistica."""
        return self.filter(counted_q())

    def uncounted(self):
        """Partidas de teste e contra a maquina."""
        return self.exclude(counted_q())


class GamePlayerQuerySet(models.QuerySet):
    def counted(self):
        """So os assentos de partidas que entram em historico e estatistica."""
        return self.filter(counted_q('game__'))

    def uncounted(self):
        return self.exclude(counted_q('game__'))


def closed_to(game, seat):
    """Partida contra a maquina e de quem joga nela: quem nao esta sentado (seat None) nao
    entra, nao assiste, nao ve o resumo nem o replay."""
    return game.kind == SOLO_KIND and seat is None


def kind_tag(kind):
    """Etiqueta de uma partida que nao conta ({'label', 'icon', 'hint'}), ou None se ela conta."""
    return KIND_TAGS.get(kind)


# --------------------------------------------------------------------------------------
# Tirar do historico e devolver
# --------------------------------------------------------------------------------------

MARK = 'history'    # chave em Game.table_state: {'by': id do perfil, 'name': apelido, 'at': ISO, 'was': tipo}


def removal_of(game):
    """Quem tirou a partida do historico e quando ({'by', 'name', 'at', 'was'}), ou None."""
    mark = (game.table_state or {}).get(MARK)
    return mark if isinstance(mark, dict) and mark.get('by') else None


def _parse(moment):
    try:
        value = datetime.fromisoformat(str(moment))
    except (TypeError, ValueError):
        return None
    return value if timezone.is_aware(value) else timezone.make_aware(value)


def removed_at(game):
    mark = removal_of(game)
    return _parse(mark.get('at')) if mark else None


def purge_time(game, last_action=None):
    """Quando a partida encerrada (de teste ou contra a maquina) passa a poder ser apagada
    (None se ainda nao da para saber). O prazo e o do tipo dela (KEEP)."""
    moments = [m for m in (game.finished_at, removed_at(game)) if m]
    if not game.finished_at and last_action:
        moments.append(last_action)   # terminou com vencedor sem finished_at: vale a ultima jogada
    if not moments:
        return None
    return max(moments) + KEEP.get(game.kind, KEEP[TEST_KIND])


def _forget(game_id):
    """Limpa o que o processo guarda na memoria sobre a partida (numeros ja calculados)."""
    from . import insights, stats
    insights._group_cache.clear()
    insights._digest_cache.pop(game_id, None)
    for key in [key for key in stats._last_play_cache if key[0] == game_id]:
        stats._last_play_cache.pop(key, None)


def can_remove(game, seat):
    """A acao "Tirar do historico" vale para quem jogou uma partida encerrada que conta."""
    return bool(seat) and game.status == 'finished' and game.kind == COUNTED_KIND


def remove_from_history(game, profile):
    """A partida sai do historico e das estatisticas de todos: vira 'test' e entra na faxina.

    So quem jogou nela, e so partida encerrada. Devolve (True, None) ou (False, motivo).
    A troca do tipo e a anotacao de quem tirou sao gravadas juntas, debaixo da trava da
    mesa (update_table), na mesma ordem das jogadas: nunca cruzam com uma delas.
    """
    from lobby.models import Lobby
    from realtime.consumers import update_table
    from .models import Game, GamePlayer

    if not GamePlayer.objects.filter(game=game, player=profile).exists():
        return False, 'Só quem jogou a partida pode tirá-la do histórico.'
    if game.status != 'finished':
        return False, 'Encerre a partida antes de tirá-la do histórico.'
    mark = {'by': str(profile.id), 'name': profile.nickname, 'at': timezone.now().isoformat(), 'was': COUNTED_KIND}

    def change(table):
        if not Game.objects.filter(id=game.id, kind=COUNTED_KIND, status='finished').update(kind=TEST_KIND):
            return False
        Lobby.objects.filter(game_id=game.id).update(kind=TEST_KIND)
        table[MARK] = mark
        return True

    if not update_table(game.id, change):
        return False, 'Essa partida já está fora do histórico.'
    game.kind = TEST_KIND
    game.table_state = dict(game.table_state or {}, **{MARK: mark})
    _forget(game.id)
    return True, None


def restore_to_history(game, profile):
    """Desfaz o "Tirar do historico" enquanto a partida nao foi apagada. So quem jogou nela.

    Partida que ja nasceu de teste nao tem para onde voltar: so volta a que foi tirada.
    """
    from lobby.models import Lobby
    from realtime.consumers import update_table
    from .models import Game, GamePlayer

    if not GamePlayer.objects.filter(game=game, player=profile).exists():
        return False, 'Só quem jogou a partida pode devolvê-la ao histórico.'

    def change(table):
        mark = table.get(MARK)
        if not (isinstance(mark, dict) and mark.get('by')):
            return False
        if not Game.objects.filter(id=game.id, kind=TEST_KIND).update(kind=COUNTED_KIND):
            return False
        Lobby.objects.filter(game_id=game.id).update(kind=COUNTED_KIND)
        table.pop(MARK, None)
        return True

    if not update_table(game.id, change):
        return False, 'Essa partida não foi tirada do histórico.'
    game.kind = COUNTED_KIND
    game.table_state = {key: value for key, value in (game.table_state or {}).items() if key != MARK}
    _forget(game.id)
    return True, None


def removed_games(profile):
    """Partidas que `profile` jogou e que foram tiradas do historico, ainda nao apagadas.

    De proposito olha as que NAO contam: e a lista de onde da para devolver uma delas.
    Cada partida vem com .removal (quem tirou e quando) e .purge_at (quando some de vez).
    """
    from .models import Game

    games, seen = [], set()
    for game in Game.objects.filter(kind=TEST_KIND, players__player=profile).select_related(
            'lobby').prefetch_related('players__player'):
        mark = removal_of(game)
        if not mark or game.id in seen:
            continue
        seen.add(game.id)
        game.removal = mark
        game.removed_at = _parse(mark.get('at'))
        game.purge_at = purge_time(game)
        game.title = getattr(getattr(game, 'lobby', None), 'name', '') or 'Partida de Commander'
        games.append(game)
    games.sort(key=lambda game: game.removed_at or game.created_at, reverse=True)
    return games


# --------------------------------------------------------------------------------------
# Apagar uma partida em andamento
# --------------------------------------------------------------------------------------

DELETE_NOW = 'now'    # some na hora, de vez
DELETE_DAY = 'day'    # encerra e sai do historico de todos; apagada de vez KEEP_HOURS depois


def delete_mode(game, seat):
    """O que "Apagar partida" faz para quem esta no assento `seat` (GamePlayer ou None).

    A regra e a de "Tirar do historico": so quem esta sentado na partida. O que muda e
    se ha mais gente nela:

      DELETE_NOW  a partida nao conta (teste, contra a maquina) ou nao tem mais ninguem
                  sentado: nao ha de quem tirar nada, some na hora.
      DELETE_DAY  partida que conta, com outras pessoas: e encerrada e sai do historico e
                  dos numeros de todos na hora, mas quem jogou tem KEEP_HOURS para devolver
                  (o mesmo "Tirar do historico" da partida encerrada); depois a faxina apaga.
      None        nao pode: nao esta sentado, ou a partida ja foi encerrada (ai vale o
                  "Tirar do historico" do resumo dela).
    """
    from .models import GamePlayer

    if not seat or game.status == 'finished':
        return None
    if game.kind in (DRAFT_KIND, POD_KIND):
        return None          # MESA-LIMITADA: o torneio depende dela (sair e desistir)
    others = GamePlayer.objects.filter(game=game, player__is_bot=False).exclude(id=seat.id)
    if game.kind == BOTS_KIND and others.exists():
        return None          # SALA: apagar na hora tiraria a mesa dos outros; encerrar continua valendo
    if game.kind != COUNTED_KIND:
        return DELETE_NOW
    return DELETE_DAY if others.exists() else DELETE_NOW


def delete_now(game, nickname=''):
    """Apaga de vez a partida em andamento: jogadores, cartas, registro, retratos do replay,
    pilha de desfazer e a sala de onde ela saiu. Devolve True se apagou agora.

    Na mesma ordem das jogadas (transacao do banco, depois a trava da mesa), para nao cruzar
    com uma que esta gravando. Quem esta com a mesa aberta e avisado e sai para a tela que
    explica (GameConsumer.game_deleted).
    """
    from lobby.models import Lobby
    from realtime.consumers import _table_lock, undo_clear
    from .models import Game

    with transaction.atomic(), _table_lock(game.id):
        # A condicao de novo: entre a pagina e aqui a partida pode ter sido encerrada ou apagada
        if not Game.objects.filter(id=game.id).exclude(status='finished').exclude(kind__in=(DRAFT_KIND, POD_KIND)).exists():
            return False
        Lobby.objects.filter(game_id=game.id).delete()
        Game.objects.filter(id=game.id).delete()
    try:
        undo_clear(game.id)
    except Exception as error:
        print(f'[apagar] Pilha de desfazer da partida {game.id}: {error}')
    _forget(game.id)
    try:
        from asgiref.sync import async_to_sync
        from channels.layers import get_channel_layer
        async_to_sync(get_channel_layer().group_send)(
            f'game_{game.id}', {'type': 'game_deleted', 'by': nickname})
    except Exception as error:  # o aviso nao pode derrubar o apagar
        print(f'[apagar] Aviso aos jogadores falhou: {error}')
    return True


# --------------------------------------------------------------------------------------
# Faxina: partida de teste e partida contra a maquina encerradas nao ficam guardadas
# --------------------------------------------------------------------------------------

def purge_finished_tests(now=None):
    """Apaga de vez as partidas que nao contam e ja passaram do prazo: as de teste encerradas
    ha mais de KEEP_HOURS e as contra a maquina encerradas ha mais de SOLO_KEEP_DAYS (com
    retratos de replay, pilha de desfazer, registro e a sala de onde sairam). Devolve quantas apagou.

    O prazo conta do fim da partida ou, na que foi tirada do historico, de quando ela foi
    tirada (para dar tempo de desfazer). Partida em andamento e partida que conta nunca saem.
    Barata quando nao ha o que apagar: uma consulta por tipo.
    """
    from lobby.models import Lobby
    from .models import Game

    now = now or timezone.now()
    stale = []
    cutoff = now - KEEP[TEST_KIND]
    # Criada ha menos de KEEP_HOURS nao pode ter terminado ha mais do que isso
    old = list(Game.objects.filter(kind=TEST_KIND, status='finished', created_at__lt=cutoff).annotate(
        last_action=Max('actions__timestamp')).only('id', 'kind', 'finished_at', 'created_at', 'table_state'))
    for game in old:
        due = purge_time(game, game.last_action) or (game.created_at + KEEP[TEST_KIND])
        if due <= now:
            stale.append(game.id)
    # Contra a maquina: nao tem "tirada do historico", entao o banco ja separa as vencidas
    # (sem carregar a mesa de cada uma); as sem finished_at valem pela ultima jogada
    cutoff = now - KEEP[SOLO_KIND]
    for game in Game.objects.filter(kind__in=(SOLO_KIND, BOTS_KIND), status='finished', created_at__lt=cutoff).filter(
            Q(finished_at__lt=cutoff) | Q(finished_at__isnull=True)).annotate(
            last_action=Max('actions__timestamp')).only('id', 'finished_at', 'created_at'):
        ended = game.finished_at or game.last_action or game.created_at
        if ended + KEEP[SOLO_KIND] <= now:
            stale.append(game.id)
    if not stale:
        return 0

    removed = 0
    for game_id in stale:
        try:
            with transaction.atomic():
                # A condicao de novo: entre a leitura e aqui a partida pode ter voltado ao historico
                if not Game.objects.filter(id=game_id, kind__in=PURGE_KINDS, status='finished').exists():
                    continue
                Lobby.objects.filter(game_id=game_id).delete()
                Game.objects.filter(id=game_id).delete()
        except Exception as error:  # uma partida que nao sai nao pode derrubar a home
            print(f'[faxina] Nao apaguei a partida {game_id}: {error}')
            continue
        removed += 1
        try:
            from realtime.consumers import undo_clear
            undo_clear(game_id)   # a pilha de desfazer que o processo tem na memoria
        except Exception as error:
            print(f'[faxina] Pilha de desfazer da partida {game_id}: {error}')
        _forget(game_id)
    return removed
