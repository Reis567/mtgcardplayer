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
"""
import json
import logging
import time
import zlib
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

log = logging.getLogger('realtime.game')

STALE_DAYS = 3            # pilha parada ha mais tempo que isso e apagada (partida abandonada)
PURGE_EVERY_SECONDS = 3600

_loaded = set()           # partidas cuja pilha ja foi trazida do banco neste processo
_saved = {}               # partida -> ids das linhas que este processo sabe que estao no banco
_resync = set()           # partidas em que a ultima gravacao falhou: regravar tudo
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


def load(undo, game_key, tables, depth):
    """Traz do banco a pilha da partida, uma vez por processo. Nao faz nada nas seguintes."""
    if game_key in _loaded:
        return
    _loaded.add(game_key)
    if undo.get(game_key):
        # Ja ha pilha em memoria sem ter passado por aqui: vale ela, e o banco e acertado
        _resync.add(game_key)
        return
    from game.models import GameUndoEntry
    try:
        rows = list(GameUndoEntry.objects.filter(game_id=game_key).order_by('id'))
        entries = []
        for row in rows[-depth:]:
            entries.append({
                'seat': row.seat, 'action': row.action, 'label': row.label, 'snap': unpack(row.snap),
                # De outro processo: nunca se junta com uma jogada de agora
                'at': float('-inf'), 'sid': row.id, 'saved_label': row.label,
            })
        if not all(_fits_schema(entry['snap'], tables) for entry in entries):
            entries = []
    except Exception:
        log.exception('pilha de desfazer da partida %s ilegivel: descartada', game_key)
        entries, rows = [], None
    if entries:
        undo[game_key] = entries
    kept = {entry['sid'] for entry in entries}
    if rows is None or len(kept) != len(rows):
        _saved.pop(game_key, None)     # ha linha sobrando (ou nao se sabe): a proxima gravacao limpa
        _resync.add(game_key)
    else:
        _saved[game_key] = kept


def persist(undo, game_key):
    """Deixa o banco igual a pilha em memoria. Chamada dentro da transacao da jogada."""
    stack = undo.get(game_key) or []
    saved = _saved.get(game_key)
    keep = {entry['sid'] for entry in stack if entry.get('sid') is not None}
    changed = (
        game_key in _resync or saved is None or bool(saved - keep)
        or any(entry.get('sid') is None or entry.get('saved_label') != entry['label'] for entry in stack)
    )
    if not changed:
        return
    from game.models import GameUndoEntry
    try:
        with transaction.atomic():
            if game_key in _resync or saved is None:
                GameUndoEntry.objects.filter(game_id=game_key).exclude(id__in=keep).delete()
                found = set(GameUndoEntry.objects.filter(game_id=game_key).values_list('id', flat=True))
                for entry in stack:
                    if entry.get('sid') not in found:
                        entry.pop('sid', None)
            elif saved - keep:
                GameUndoEntry.objects.filter(id__in=saved - keep).delete()
            keep = set()
            for entry in stack:
                if entry.get('sid') is None:
                    row = GameUndoEntry.objects.create(
                        game_id=game_key, seat=entry['seat'], action=str(entry['action'])[:40],
                        label=str(entry['label'])[:80], snap=pack(entry['snap']))
                    entry['sid'] = row.id
                    entry['saved_label'] = entry['label']
                elif entry.get('saved_label') != entry['label']:
                    GameUndoEntry.objects.filter(id=entry['sid']).update(label=str(entry['label'])[:80])
                    entry['saved_label'] = entry['label']
                keep.add(entry['sid'])
        _saved[game_key] = keep
        _resync.discard(game_key)
        _loaded.add(game_key)
    except Exception:
        log.exception('falha ao gravar a pilha de desfazer da partida %s', game_key)
        _resync.add(game_key)
        return
    _purge_stale()


def clear(undo, game_key):
    """Partida encerrada: some a pilha, da memoria e do banco."""
    from game.models import GameUndoEntry
    undo.pop(game_key, None)
    try:
        GameUndoEntry.objects.filter(game_id=game_key).delete()
        _saved[game_key] = set()
        _resync.discard(game_key)
        _loaded.add(game_key)
    except Exception:
        log.exception('falha ao apagar a pilha de desfazer da partida %s', game_key)
        _resync.add(game_key)


def _purge_stale():
    """De hora em hora, apaga as pilhas de partidas em que ninguem joga ha dias."""
    now = time.monotonic()
    if _purged_at[0] and now - _purged_at[0] < PURGE_EVERY_SECONDS:
        return
    _purged_at[0] = now
    from django.db.models import Max
    from game.models import GameUndoEntry
    try:
        limit = timezone.now() - timedelta(days=STALE_DAYS)
        stale = [row['game_id'] for row in GameUndoEntry.objects.order_by().values('game_id').annotate(
            last=Max('created_at')).filter(last__lt=limit)]
        if stale:
            with transaction.atomic():
                GameUndoEntry.objects.filter(game_id__in=stale).delete()
            for game_id in stale:
                _saved.pop(str(game_id), None)
    except Exception:
        log.exception('falha ao limpar pilhas de desfazer antigas')


def forget_memory(undo=None):
    """O que um reinicio do processo faz: zera tudo o que este modulo guarda em memoria (testes)."""
    if undo is not None:
        undo.clear()
    _loaded.clear()
    _saved.clear()
    _resync.clear()
    _columns_now.clear()
    _purged_at[0] = 0.0
