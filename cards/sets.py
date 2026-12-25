"""PAGINAS: as colecoes do catalogo, para Cartas > Colecoes.

O banco guarda set_code e set_name em cada impressao, mas nao o tipo da colecao. Os grupos
da pagina saem do que as impressoes dizem:

    digital      todas as impressoes sao digitais (Alchemy, MTGO, Arena)
    especial     so tem variantes (promocionais, Secret Lair, sem borda...) ou menos de MIN_MAIN cartas
                 (menos a que ainda vai sair: dela so se conhece uma parte)
    commander    o nome da colecao diz Commander
    principal    o resto

Data da colecao = a data que mais aparece nas impressoes dela (listas como The List recebem
cartas durante anos). "Carta nova" = a impressao em papel mais antiga da carta e desta colecao.
"""
import re
import threading
import time
from collections import Counter

from django.db.models import Exists, OuterRef
from django.utils import timezone

from . import printings
from .models import Card

MAIN, COMMANDER, SPECIAL, DIGITAL = 'principais', 'commander', 'especiais', 'digitais'
KINDS = ((MAIN, 'Principais'), (COMMANDER, 'Commander'), (SPECIAL, 'Especiais e promocionais'), (DIGITAL, 'Só digitais'))
MIN_MAIN = 20
KEEP_SECONDS = 6 * 60 * 60

_BASIC = re.compile(r'\bBasic\b.*\bLand\b')
_COMMANDER = re.compile(r'\bCommander\b')
_cache = {}
_lock = threading.Lock()


def read_sets():
    """Uma leitura do catalogo: a lista de colecoes, da mais recente para a mais antiga."""
    fields = ('id', 'name', 'oracle_id', 'set_code', 'released_at', 'digital', 'is_variant', 'edhrec_rank', 'type_line')
    first = {}
    groups = {}
    for pk, name, oracle, code, released, digital, variant, rank, type_line in (
            Card.objects.exclude(set_code='').order_by().values_list(*fields).iterator(chunk_size=5000)):
        key = oracle or name
        group = groups.setdefault(code, {'dates': Counter(), 'paper': 0, 'plain': 0, 'prints': 0, 'cards': {}})
        group['prints'] += 1
        group['paper'] += not digital
        group['plain'] += not (variant or digital)
        if released:
            group['dates'][released] += 1
            if not digital and (key not in first or released < first[key]):
                first[key] = released
        best = group['cards'].get(key)
        row = (rank or 10 ** 9, bool(variant), pk, released, bool(_BASIC.search(type_line or '')))
        # a data que vale para "nova" e a mais antiga da carta dentro da colecao
        if best is None:
            group['cards'][key] = row
        else:
            dates = [day for day in (best[3], released) if day]
            keep = min(best, row, key=lambda item: item[:3])
            group['cards'][key] = keep[:3] + (min(dates) if dates else None,) + keep[4:]

    today = timezone.localdate()
    names = {item['set_code']: item['set_name'] for item in printings.facts()['sets']}
    found = []
    for code, group in groups.items():
        cards = group['cards']
        new = [row for key, row in cards.items() if row[3] and first.get(key) == row[3]]
        pool = [row for row in new if not row[4]] or [row for row in cards.values() if not row[4]] or list(cards.values())
        name = names.get(code) or code.upper()
        date = max(group['dates'].items(), key=lambda item: (item[1], item[0]))[0] if group['dates'] else None
        if not group['paper']:
            kind = DIGITAL
        elif not group['plain'] or (len(cards) < MIN_MAIN and not (date and date > today)):
            kind = SPECIAL
        else:
            kind = COMMANDER if _COMMANDER.search(name) else MAIN
        found.append({
            'code': code, 'name': name, 'date': date, 'kind': kind, 'cards': len(cards), 'prints': group['prints'],
            'soon': bool(date and date > today), 'new': len(new) if kind != DIGITAL else 0, 'cover': min(pool)[2],
        })
    images = {}
    for start in range(0, len(found), 500):
        images.update(Card.objects.in_bulk([row['cover'] for row in found[start:start + 500]]))
    for row in found:
        cover = images.get(row['cover'])
        row['image'] = (cover.image_normal or '') if cover else ''
        row['cover_name'] = cover.name if cover else ''
    found.sort(key=lambda row: (-(row['date'].toordinal() if row['date'] else 0), row['name'].lower()))
    return found


def all_sets():
    """As colecoes, guardadas na memoria ate o catalogo mudar de tamanho ou por KEEP_SECONDS."""
    prints = printings.facts()['prints']
    with _lock:
        if _cache.get('prints') == prints and time.time() - _cache['at'] < KEEP_SECONDS:
            return _cache['sets']
    found = read_sets()
    with _lock:
        _cache.update(prints=prints, at=time.time(), sets=found)
    return found


def forget():
    with _lock:
        _cache.clear()


def find_set(code):
    return next((row for row in all_sets() if row['code'] == code), None)


def only_new(cards):
    """So as impressoes que sao a primeira em papel da carta delas."""
    earlier = Card.objects.filter(oracle_id=OuterRef('oracle_id'), digital=False, released_at__lt=OuterRef('released_at'))
    return cards.filter(oracle_id__isnull=False, digital=False, released_at__isnull=False).filter(~Exists(earlier))


def cards_of(code, order, new_only=False):
    """As cartas da colecao, uma impressao de cada (a melhor da propria colecao), em `order`."""
    prints = Card.objects.filter(set_code=code)
    chosen = set(printings.best_prints(set_code=code).values())
    rows = prints.annotate(_key=printings._KEY)
    keys = set(only_new(rows).order_by().values_list('_key', flat=True)) if new_only else None
    return printings.CardList([pk for pk, key in rows.order_by(*order).values_list('id', '_key')
                               if pk in chosen and (keys is None or key in keys)])
