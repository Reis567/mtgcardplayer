"""TREINO: guardar a mesa inteira e abrir outra partida a partir dela.

Voltar a um turno nao mexe na partida aberta: nasce uma copia dela naquele ponto, com ids novos
(partida, assentos e cartas), e a antiga e encerrada. Assim nada do que a mesa guarda na memoria
(desfazer, relogios, bots em curso) se mistura entre as duas.
"""
import json
import time
import uuid
import zlib

from django.db import connection, transaction
from django.utils import timezone

from .models import Mark, Training

MARKS_KEPT = 40


class TrainingError(Exception):
    """A mesa nao pode ser criada; a mensagem e para o jogador."""


def pack(game_id):
    from realtime.consumers import take_snapshot
    return zlib.compress(json.dumps(take_snapshot(game_id)).encode(), 6)


def mark_turn(game):
    """Comeco de turno: guarda a mesa, se for de treino e a vez for do jogador."""
    if game.kind != 'solo' or not Training.objects.filter(game_id=game.id).exists():
        return
    if game.players.filter(seat_position=game.active_player_seat, player__is_bot=True).exists():
        return
    Mark.objects.filter(game=game, turn__gte=game.turn_number).delete()   # voltou com o desfazer: vale o turno de agora
    Mark.objects.create(game=game, turn=game.turn_number, data=pack(game.id))
    old = list(Mark.objects.filter(game=game).order_by('-turn').values_list('id', flat=True)[MARKS_KEPT:])
    if old:
        Mark.objects.filter(id__in=old).delete()


def _fresh_ids(text, made=None):
    """Troca os ids da partida, dos assentos e das cartas, nas duas grafias (com e sem tracos)."""
    made = {} if made is None else made
    if not made:
        data = json.loads(text)
        for name in ('game', 'players', 'objects'):
            columns, rows = data[name]
            place = columns.index('id')
            for row in rows:
                made[str(row[place])] = uuid.uuid4()
    for old, new in made.items():
        text = text.replace(old, new.hex).replace(str(uuid.UUID(old)), str(new))
    return text, made


def _insert(model, columns, rows):
    """Grava as linhas; coluna que nasceu depois da copia entra com o valor padrao dela."""
    fields = {field.column: field for field in model._meta.concrete_fields}
    kept = [place for place, name in enumerate(columns) if name in fields]
    late = [name for name in fields if name not in columns]
    names = [columns[place] for place in kept] + late
    extra = [fields[name].get_db_prep_save(fields[name].get_default(), connection) for name in late]
    sql = 'INSERT INTO "%s" (%s) VALUES (%s)' % (
        model._meta.db_table, ', '.join('"%s"' % name for name in names), ', '.join(['%s'] * len(names)))
    with connection.cursor() as cursor:
        cursor.executemany(sql, [[row[place] for place in kept] + extra for row in rows])


def open_copy(owner, data, setup, text, marks=()):
    """Outra partida, igual a mesa guardada em `data`. marks: turnos anteriores que ela continua podendo visitar."""
    from cards.models import Card
    from decks.models import Deck
    from game.models import Game, GameAction, GameObject, GamePlayer

    raw, ids = _fresh_ids(zlib.decompress(bytes(data)).decode())
    snap = json.loads(raw)
    column = lambda name, key: {row[snap[name][0].index(key)] for row in snap[name][1]} - {None}
    decks, cards = column('players', 'deck_id'), column('objects', 'card_id')
    if Deck.objects.filter(id__in=[uuid.UUID(str(item)) for item in decks]).count() < len(decks):
        raise TrainingError('O deck dessa mesa foi apagado.')
    if Card.objects.filter(id__in=cards).count() < len(cards):
        raise TrainingError('Uma carta dessa mesa não existe mais no catálogo.')
    columns, rows = snap['game']
    row = dict(zip(columns, rows[0]))
    winner = row.get('winner_id')
    row.update(status='active', finished_at=None, winner_id=None, created_at=str(timezone.now().replace(tzinfo=None)))
    table = json.loads(row['table_state'] or '{}')
    table['clock'] = {'turn_started': time.time(), 'totals': {}}
    table.pop('again_of', None)
    row['table_state'] = json.dumps(table)
    with transaction.atomic():
        _insert(Game, list(row), [list(row.values())])
        _insert(GamePlayer, *snap['players'])
        _insert(GameObject, *snap['objects'])
        game = Game.objects.get(id=uuid.UUID(str(row['id'])))
        if winner:
            game.players.update(has_won=False)
        Training.objects.create(game=game, owner=owner, setup=setup)
        for mark in marks:
            again, _ = _fresh_ids(zlib.decompress(bytes(mark.data)).decode(), dict(ids))
            Mark.objects.create(game=game, turn=mark.turn, data=zlib.compress(again.encode(), 6))
        GameAction.objects.create(game=game, action_type='game_start', display_text=text,
                                  turn_number=game.turn_number, phase=game.current_phase)
    return game


def leave(game):
    """A mesa que ficou para tras: encerrada, sai da lista de partidas abertas."""
    from lobby.models import Lobby
    from game.models import Game
    Game.objects.filter(id=game.id).exclude(status='finished').update(status='finished', finished_at=timezone.now())
    Lobby.objects.filter(game_id=game.id).exclude(status='finished').update(status='finished')


def back_to(training, mark):
    marks = training.game.treino_marks.filter(turn__lte=mark.turn)
    made = open_copy(training.owner, mark.data, training.setup, 'De volta ao começo do turno %d' % mark.turn, marks)
    leave(training.game)
    return made
