"""REPLAY: guarda no banco a pilha de desfazer de cada partida.

A mesa (realtime/consumers.py) continua trabalhando com a lista em memoria `_undo`, do
mesmo jeito de sempre. Este modulo so faz duas coisas com ela:

  load(undo, partida)     na primeira vez que o processo mexe na partida, traz do banco
                          a pilha que o processo anterior deixou (o servico reinicia a
                          cada publicacao, com gente jogando);
  persist(undo, partida)  depois de cada jogada, deixa o banco igual a lista em memoria
                          (entra a jogada nova, sai a mais velha, somem todas numa barreira).

A gravacao acontece dentro da transacao da propria jogada: ou valem as duas ou nenhuma.
Se gravar falhar, a jogada vale do mesmo jeito e a pilha e regravada inteira na proxima.
Se a transacao da jogada nao fechar depois da gravacao (committed nao e chamada), a proxima
gravacao confere linha por linha o que esta mesmo no banco antes de confiar na memoria.

A pilha gravada so vale para a partida exatamente como a ultima jogada vista por ela a
deixou. Junto vai uma marca (GameUndoMark) dizendo ate onde o registro da partida tinha ido;
ao ler, se o registro andou sem a pilha ver (a versao anterior do servico esteve no ar,
alguem jogou por outro caminho), a pilha e descartada, como sempre foi num reinicio.
Na duvida, descarta: perder o desfazer e melhor do que voltar jogadas que ele nao viu.

Limite conhecido: a marca acompanha o REGISTRO de jogadas. Se uma versao anterior a este
modulo voltar ao ar com partida em andamento e nela so forem feitas jogadas que nao escrevem
no registro (mudar uma carta de fileira), a pilha guardada nao percebe. Ao voltar de versao
com partidas abertas, esvazie a pilha antes de subir esta de novo:
    DELETE FROM game_gameundoentry;
(sem linhas nao ha o que desfazer; a mesa segue normal e a pilha recomeca na proxima jogada).
"""
import json
import logging
import time
import uuid
import zlib
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

log = logging.getLogger('realtime.game')

STALE_DAYS = 3               # pilha parada ha mais tempo que isso e apagada (partida abandonada)
FINISHED_KEEP_MINUTES = 60   # partida terminada: a pilha (o golpe final dado por engano) dura isso
PURGE_EVERY_SECONDS = 3600
UNDO_CIDS_KEPT = 8           # ids de pedidos de desfazer ja aplicados que a marca guarda

_loaded = set()           # partidas cuja pilha ja foi trazida do banco neste processo
_saved = {}               # partida -> ids das linhas que este processo sabe que estao no banco
_resync = set()           # partidas em que a ultima gravacao falhou: regravar tudo
_unconfirmed = set()      # partidas com gravacao feita numa transacao que ainda nao se sabe se fechou
_marks = {}               # partida -> (ultimo registro visto, ids de desfazer) como esta gravado no banco
_undo_cids = {}           # partida -> ids dos ultimos pedidos de desfazer aplicados
_purged_at = [0.0]


def pack(snap):
    """Retrato (dicionario de colunas e linhas) em bytes comprimidos."""
    return zlib.compress(json.dumps(snap, separators=(',', ':')).encode('utf-8'), 1)


def unpack(blob):
    return json.loads(zlib.decompress(bytes(blob)).decode('utf-8'))


_columns_now = {}         # tabela -> colunas que ela tem neste processo (o esquema nao muda sem reinicio)


def _fits_schema(snap, tables):
    """O retrato so serve se as tabelas ainda tem as mesmas colunas de quando foi tirado.

    Uma publicacao que acrescenta coluna reinicia o servico: regravar linhas antigas sem
    ela quebraria a partida. Nesse caso a pilha anterior e descartada, como era antes.
    """
    from django.db import connection
    for name, table, _column in tables:
        if table not in _columns_now:
            with connection.cursor() as cursor:
                _columns_now[table] = {
                    info.name for info in connection.introspection.get_table_description(cursor, table)}
        if name not in snap or set(snap[name][0]) != _columns_now[table]:
            return False
    return True


USE_ROWID = None          # None: decide pelo banco em uso (os testes forcam False)


def _last_action(game_key):
    """Ate onde foi o registro (GameAction) da partida: um numero que muda a cada linha nova.

    O registro tem id sorteado (UUID), entao nao da para perguntar "qual e o ultimo id".
    No SQLite usa-se o numero interno da linha (rowid): linha nova recebe sempre um numero
    maior que todos os que a tabela tem, e a consulta sai do indice da partida sem ler as
    linhas (0,06 ms medidos). Em outro banco, a quantidade de registros da partida.
    """
    from django.db import connection
    from game.models import GameAction
    use_rowid = connection.vendor == 'sqlite' if USE_ROWID is None else USE_ROWID
    if use_rowid:
        game_field = GameAction._meta.get_field('game')
        with connection.cursor() as cursor:
            cursor.execute(
                'SELECT MAX(rowid) FROM %s WHERE %s = %%s' % (
                    connection.ops.quote_name(GameAction._meta.db_table),
                    connection.ops.quote_name(game_field.column)),
                [game_field.target_field.get_db_prep_value(uuid.UUID(str(game_key)), connection)])
            return cursor.fetchone()[0] or 0
    return GameAction.objects.filter(game_id=game_key).count()


def _write_mark(game_key, mark):
    """Grava a marca da partida. Com pilha, e a escrita que toda jogada faz: por isso vai
    direto ao banco, sem remontar a consulta a cada vez (0,25 ms a menos por jogada)."""
    from django.db import connection
    from game.models import GameUndoMark
    meta = GameUndoMark._meta
    name = connection.ops.quote_name
    with connection.cursor() as cursor:
        cursor.execute(
            'UPDATE %s SET %s = %%s, %s = %%s, %s = %%s WHERE %s = %%s' % (
                name(meta.db_table), name(meta.get_field('last_action').column),
                name(meta.get_field('undo_cids').column), name(meta.get_field('updated_at').column),
                name(meta.pk.column)),
            [mark[0], mark[1], connection.ops.adapt_datetimefield_value(timezone.now()),
             meta.pk.get_db_prep_value(uuid.UUID(str(game_key)), connection)])
        if cursor.rowcount:
            return
    GameUndoMark.objects.create(game_id=game_key, last_action=mark[0], undo_cids=mark[1])


def finished_too_long(status, finished_at):
    """Partida terminada ha mais tempo que o prazo do golpe final (ou sem a hora do fim)."""
    return status == 'finished' and (
        finished_at is None or finished_at < timezone.now() - timedelta(minutes=FINISHED_KEEP_MINUTES))


def _why_not_valid(game_key, mark):
    """A pilha gravada ainda fala da partida como ela esta? Devolve o motivo quando nao."""
    from game.models import Game
    game = Game.objects.filter(id=game_key).values_list('status', 'finished_at').first()
    if game is None:
        return 'a partida nao existe mais'
    status, finished_at = game
    if finished_too_long(status, finished_at):
        return 'a partida terminou'
    if mark is None:
        return 'nao ha marca de ate onde ela acompanhou a partida'
    if mark[0] != _last_action(game_key):
        return 'a partida andou sem ela ver'
    return None


def load(undo, game_key, tables, depth):
    """Traz do banco a pilha da partida, uma vez por processo. Nao faz nada nas seguintes."""
    if game_key in _loaded:
        return
    _loaded.add(game_key)
    from game.models import GameUndoEntry, GameUndoMark
    try:
        mark = GameUndoMark.objects.filter(game_id=game_key).values_list('last_action', 'undo_cids').first()
    except Exception:
        log.exception('marca do desfazer da partida %s ilegivel', game_key)
        mark = None
    if mark is not None:
        _marks[game_key] = (mark[0], mark[1])
        _undo_cids.setdefault(game_key, mark[1].split())
    if undo.get(game_key):
        # Ja ha pilha em memoria sem ter passado por aqui: vale ela, e o banco e acertado
        _resync.add(game_key)
        return
    try:
        rows = list(GameUndoEntry.objects.filter(game_id=game_key).order_by('id'))
        entries = []
        if rows:
            reason = _why_not_valid(game_key, mark)
            if reason:
                log.warning('pilha de desfazer da partida %s descartada: %s', game_key, reason)
            else:
                for row in rows[-depth:]:
                    entries.append({
                        'seat': row.seat, 'action': row.action, 'label': row.label, 'snap': unpack(row.snap),
                        # De outro processo: nunca se junta com uma jogada de agora
                        'at': float('-inf'), 'sid': row.id, 'saved_label': row.label,
                    })
                if not all(_fits_schema(entry['snap'], tables) for entry in entries):
                    log.warning('pilha de desfazer da partida %s descartada: as tabelas mudaram', game_key)
                    entries = []
    except Exception:
        log.exception('pilha de desfazer da partida %s ilegivel: descartada', game_key)
        entries, rows = [], None
    if entries:
        undo[game_key] = entries
    kept = {entry['sid'] for entry in entries}
    if rows is None or len(kept) != len(rows):
        # Ha linha que nao serve (ou nao se sabe): sai ja, e a proxima gravacao confere de novo
        _saved.pop(game_key, None)
        _resync.add(game_key)
        try:
            with transaction.atomic():
                GameUndoEntry.objects.filter(game_id=game_key).exclude(id__in=kept).delete()
        except Exception:
            log.exception('falha ao apagar a pilha descartada da partida %s', game_key)
    else:
        _saved[game_key] = kept


def already_undone(game_key, cid):
    """Este pedido de desfazer (id da tela) ja foi aplicado? Vale tambem depois de um reinicio."""
    return bool(cid) and cid in _undo_cids.get(game_key, ())


def persist(undo, game_key, undo_cid=None):
    """Deixa o banco igual a pilha em memoria. Chamada dentro da transacao da jogada.

    undo_cid: id do pedido de desfazer que acabou de ser aplicado (ou None).
    """
    stack = undo.get(game_key) or []
    if game_key in _unconfirmed:
        # A transacao da gravacao anterior nao fechou: as linhas que este processo da como
        # gravadas podem nao existir (e o numero delas pode ter ido para outra partida)
        _resync.add(game_key)
        _marks.pop(game_key, None)
    if undo_cid:
        recent = _undo_cids.setdefault(game_key, [])
        recent.append(str(undo_cid)[:64])
        del recent[:-UNDO_CIDS_KEPT]
    saved = _saved.get(game_key)
    keep = {entry['sid'] for entry in stack if entry.get('sid') is not None}
    changed = (
        game_key in _resync or saved is None or bool(saved - keep)
        or any(entry.get('sid') is None or entry.get('saved_label') != entry['label'] for entry in stack)
    )
    cids = ' '.join(_undo_cids.get(game_key, ()))
    if not changed and not stack and _marks.get(game_key, (0, '')) == (0, cids):
        return      # nada na pilha e nada a acertar: a jogada nao paga nada por isto
    from game.models import GameUndoEntry, GameUndoMark
    try:
        with transaction.atomic():
            if changed:
                if game_key in _resync or saved is None:
                    GameUndoEntry.objects.filter(game_id=game_key).exclude(id__in=keep).delete()
                    found = set(GameUndoEntry.objects.filter(game_id=game_key).values_list('id', flat=True))
                    for entry in stack:
                        if entry.get('sid') not in found:
                            entry.pop('sid', None)
                elif saved - keep:
                    GameUndoEntry.objects.filter(game_id=game_key, id__in=saved - keep).delete()
                keep = set()
                for entry in stack:
                    if entry.get('sid') is not None and entry.get('saved_label') != entry['label']:
                        if not GameUndoEntry.objects.filter(game_id=game_key, id=entry['sid']).update(
                                label=str(entry['label'])[:80]):
                            entry.pop('sid', None)      # a linha sumiu: entra de novo logo abaixo
                    if entry.get('sid') is None:
                        row = GameUndoEntry.objects.create(
                            game_id=game_key, seat=entry['seat'], action=str(entry['action'])[:40],
                            label=str(entry['label'])[:80], snap=pack(entry['snap']))
                        entry['sid'] = row.id
                    entry['saved_label'] = entry['label']
                    keep.add(entry['sid'])
            # A marca: ate onde o registro da partida foi com a pilha vendo. Com a pilha vazia
            # so interessam os ids de desfazer (nao ha o que conferir depois).
            mark = (_last_action(game_key) if stack else 0, cids)
            wrote_mark = _marks.get(game_key) != mark and bool(stack or cids or game_key in _marks)
            if wrote_mark:
                _write_mark(game_key, mark)
        if changed:
            _saved[game_key] = keep
            _resync.discard(game_key)
        if wrote_mark:
            _marks[game_key] = mark
        _loaded.add(game_key)
        _unconfirmed.add(game_key)      # ate a transacao da jogada fechar (committed)
    except Exception:
        log.exception('falha ao gravar a pilha de desfazer da partida %s', game_key)
        _resync.add(game_key)
        _marks.pop(game_key, None)
        # A jogada vale, mas o banco ficou com a pilha de antes dela. Se o processo cair antes
        # da proxima gravacao, essa pilha atrasada nao pode ser lida: a marca e anulada ja.
        try:
            with transaction.atomic():
                GameUndoMark.objects.filter(game_id=game_key).update(last_action=-1)
        except Exception:
            log.exception('falha ao anular a marca do desfazer da partida %s', game_key)
        return
    _purge_stale()


def committed(game_key):
    """A transacao da jogada fechou: o que persist gravou esta mesmo no banco."""
    _unconfirmed.discard(game_key)


def clear(undo, game_key):
    """Partida encerrada (ou mexida por fora da mesa): some a pilha, da memoria e do banco."""
    from game.models import GameUndoEntry
    undo.pop(game_key, None)
    _loaded.add(game_key)
    _saved[game_key] = set()
    # Quem chama pode estar numa transacao que ainda nao fechou: se a partida for reaberta,
    # a primeira gravacao confere o banco em vez de confiar que ele ficou vazio
    _resync.add(game_key)
    try:
        with transaction.atomic():
            GameUndoEntry.objects.filter(game_id=game_key).delete()
    except Exception:
        log.exception('falha ao apagar a pilha de desfazer da partida %s', game_key)


def _purge_stale():
    """De hora em hora, apaga as pilhas de partidas em que ninguem joga ha dias e as de
    partidas terminadas ha mais de FINISHED_KEEP_MINUTES."""
    now = time.monotonic()
    if _purged_at[0] and now - _purged_at[0] < PURGE_EVERY_SECONDS:
        return
    _purged_at[0] = now
    from django.db.models import Max
    from game.models import GameUndoEntry, GameUndoMark
    try:
        limit = timezone.now() - timedelta(days=STALE_DAYS)
        stale = {row['game_id'] for row in GameUndoEntry.objects.order_by().values('game_id').annotate(
            last=Max('created_at')).filter(last__lt=limit)}
        stale |= set(GameUndoEntry.objects.order_by().filter(
            game__status='finished',
            game__finished_at__lt=timezone.now() - timedelta(minutes=FINISHED_KEEP_MINUTES),
        ).values_list('game_id', flat=True).distinct())
        old_marks = set(GameUndoMark.objects.filter(updated_at__lt=limit).values_list('game_id', flat=True))
        with transaction.atomic():
            if stale:
                GameUndoEntry.objects.filter(game_id__in=stale).delete()
            if old_marks:
                GameUndoMark.objects.filter(game_id__in=old_marks, updated_at__lt=limit).delete()
        for game_id in stale:
            _saved.pop(str(game_id), None)
        for game_id in old_marks:
            _marks.pop(str(game_id), None)
            _undo_cids.pop(str(game_id), None)
    except Exception:
        log.exception('falha ao limpar pilhas de desfazer antigas')


def forget_memory(undo=None):
    """O que um reinicio do processo faz: zera tudo o que este modulo guarda em memoria (testes)."""
    if undo is not None:
        undo.clear()
    _loaded.clear()
    _saved.clear()
    _resync.clear()
    _unconfirmed.clear()
    _marks.clear()
    _undo_cids.clear()
    _columns_now.clear()
    _purged_at[0] = 0.0
