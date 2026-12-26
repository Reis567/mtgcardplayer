"""Uma carta, varias impressoes.

A tabela Card tem uma linha por IMPRESSAO (Sol Ring aparece mais de cem vezes). Decks e
partidas apontam para impressoes especificas, entao nenhuma linha some: uma por carta
leva a marca `is_primary`, e e essa que o catalogo e as buscas mostram.

Carta = mesmo `oracle_id` do Scryfall (o nome, quando o oracle_id esta vazio). Assim a
versao reversivel "Command Tower // Command Tower" conta como Command Tower, e duas
cartas diferentes de mesmo nome (as de brincadeira) continuam separadas.

Impressao principal, nesta ordem: com imagem, de papel (nao digital), sem ser variante
(promocional, sem borda, showcase...), nao reversivel, a mais recente, e o menor id.

As listas saem do indice parcial `card_primary_browse` (so as principais, com as colunas
de filtro e ordem): por isso as funcoes daqui trabalham com ids e so no fim buscam as
linhas completas da pagina pedida.
"""
import threading
import time
from collections import namedtuple

from django.db.models import CharField, F, Min
from django.db.models.functions import Cast, Coalesce

from .models import Card

# Ordem "mais usadas": posicao no EDHREC (1 = a mais usada), sem posicao por ultimo
POPULAR = (F('edhrec_rank').asc(nulls_last=True), 'name', 'id')

_FIELDS = ('id', 'name', 'oracle_id', 'released_at', 'digital', 'is_variant', 'layout',
           'image_normal', 'is_primary')

# A carta de uma linha, em texto: o oracle_id (32 hexadecimais) ou, sem ele, o nome
_KEY = Coalesce(Cast('oracle_id', CharField()), 'name')


def card_key(row):
    return row['oracle_id'] or row['name']


def print_order(row):
    """Menor = melhor impressao para mostrar."""
    released = row['released_at']
    return (
        not row['image_normal'], bool(row['digital']), bool(row['is_variant']),
        row['layout'] == 'reversible_card', -(released.toordinal() if released else 0), row['id'],
    )


def recompute_primary(batch_size=500, progress=None):
    """Recalcula a marca no banco inteiro e grava so as linhas que mudaram.

    Le a tabela uma vez e escreve em lotes pequenos, cada um na sua transacao, para o
    banco nao ficar travado com o site no ar. Primeiro marca as novas principais e so
    depois desmarca as antigas: no meio do caminho uma carta pode aparecer duas vezes,
    nunca sumir. Pode rodar quantas vezes for preciso.
    """
    best = {}
    marked = set()
    total = 0
    for row in Card.objects.order_by().values(*_FIELDS).iterator(chunk_size=5000):
        total += 1
        if row['is_primary']:
            marked.add(row['id'])
        key = card_key(row)
        order = print_order(row)
        current = best.get(key)
        if current is None or order < current:
            best[key] = order

    wanted = {order[-1] for order in best.values()}
    to_mark = sorted(wanted - marked)
    to_clear = sorted(marked - wanted)
    done = 0
    for ids, value in ((to_mark, True), (to_clear, False)):
        for start in range(0, len(ids), batch_size):
            chunk = ids[start:start + batch_size]
            Card.objects.filter(id__in=chunk).update(is_primary=value)
            done += len(chunk)
            if progress:
                progress(done, len(to_mark) + len(to_clear))
    forget()
    return {'prints': total, 'cards': len(wanted), 'marked': len(to_mark), 'cleared': len(to_clear)}


def has_marks():
    """Falso enquanto a marca nao foi calculada (logo depois da migracao)."""
    return Card.objects.filter(is_primary=True).order_by().exists()


# --------------------------------------------------------------- numeros da base

_facts = None
_facts_lock = threading.Lock()
FACTS_SECONDS = 30 * 60


def forget():
    global _facts
    with _facts_lock:
        _facts = None


def facts():
    """Numeros que mudam so quando o catalogo e importado: total de impressoes e de
    cartas e a lista de colecoes. Ficam na memoria; uma contagem barata por pedido
    percebe que o catalogo mudou."""
    global _facts
    prints = Card.objects.count()
    marked = has_marks()
    now = time.time()
    with _facts_lock:
        hit = _facts
    if hit and hit['prints'] == prints and hit['marked'] == marked and now - hit['at'] < FACTS_SECONDS:
        return hit
    # Uma impressao de cada colecao (pelo indice de set_code) e so entao o nome dela:
    # o DISTINCT direto varre a tabela inteira
    samples = list(Card.objects.order_by().values('set_code').annotate(sample=Min('id'))
                   .values_list('sample', flat=True))
    sets = {}
    for start in range(0, len(samples), 500):
        sets.update(Card.objects.filter(id__in=samples[start:start + 500]).values_list('set_code', 'set_name'))
    result = {
        'at': now,
        'prints': prints,
        'marked': marked,
        'cards': Card.objects.filter(is_primary=True).count() if marked else prints,
        'sets': sorted(({'set_code': code, 'set_name': name} for code, name in sets.items()),
                       key=lambda s: (s['set_name'].lower(), s['set_code'])),
    }
    with _facts_lock:
        _facts = result
    return result


# ------------------------------------------------------------- uma por carta

# Ate este tanto de cartas, a lista sai direto das impressoes escolhidas (busca por id)
_DIRECT_LIMIT = 900

# Da melhor impressao para a pior, dentro da mesma carta. E a ordem do indice
# card_rarity_prints: a principal vem na frente, e o resto segue a regra da principal.
_BEST_FIRST = (F('is_primary').desc(), F('digital').asc(), F('is_variant').asc(),
               F('released_at').desc(), F('id').asc())


def best_prints(set_code='', rarities=()):
    """{carta: id} da melhor impressao de cada carta entre as que estao na colecao e/ou
    tem uma das raridades pedidas."""
    # `every` para o indice bastar sozinho; as criadas pelo grupo saem em card_list, que parte de Card.objects
    prints = Card.every.all()
    rarities = list(dict.fromkeys(rarities))
    chosen = {}
    if set_code:
        # Uma colecao tem no maximo alguns milhares de impressoes. A raridade e conferida
        # aqui, e nao no banco, para ele entrar pelo indice da colecao
        rows = prints.filter(set_code=set_code).annotate(_key=_KEY).order_by('_key', *_BEST_FIRST)
        wanted = set(rarities)
        for key, pk, rarity in rows.values_list('_key', 'id', 'rarity'):
            if not wanted or rarity in wanted:
                chosen.setdefault(key, pk)
        return chosen

    # Uma raridade: o indice ja entrega cada carta com a melhor impressao na frente,
    # sem ordenar nem ler a tabela. Varias: o banco ordena as que passaram.
    same = prints.filter(rarity=rarities[0]) if len(rarities) == 1 else prints.filter(rarity__in=rarities)
    rows = same.filter(oracle_id__isnull=False).order_by('oracle_id', *_BEST_FIRST)
    for key, pk in rows.values_list(Cast('oracle_id', CharField()), 'id'):
        chosen.setdefault(key, pk)
    for key, pk in same.filter(oracle_id__isnull=True).order_by('name', *_BEST_FIRST).values_list('name', 'id'):
        chosen.setdefault(key, pk)
    return chosen


def card_list(cards, set_code='', rarities=(), filtered=True, known=None):
    """UMA impressao por carta, na ordem de `cards`, pronta para paginar.

    `cards` e um queryset de Card ja com a ordem e com os filtros que valem para a carta
    inteira (nome, texto, tipo, cores, custo, poder): eles sao iguais em todas as
    impressoes, entao sao conferidos so na principal. `filtered=False` avisa que nao ha
    filtro nenhum, e ai nem a lista de ids e montada: so a pagina pedida. `known` e o
    resultado de facts(), para quem ja o tem em maos.

    Colecao e raridade mudam de impressao para impressao. Com eles a carta continua
    aparecendo se QUALQUER impressao dela passa no filtro, e e mostrada por essa
    impressao (a melhor entre as que passam; a principal, se ela passa): quem procura
    Sol Ring em "Commander Masters" ve o Sol Ring daquela colecao.

    Enquanto a marca nao foi calculada, devolve todas as impressoes (cartas repetidas,
    como era antes) em vez de um catalogo vazio.
    """
    rarities = [r for r in rarities if r]
    ids = cards.values_list('id', flat=True)
    if not (known['marked'] if known else has_marks()):
        if set_code:
            ids = ids.filter(set_code=set_code)
        if rarities:
            ids = ids.filter(rarity__in=rarities)
        if not (filtered or set_code or rarities):
            return LazyCardList(ids, (known or facts())['prints'])
        return CardList(list(ids))

    if not (set_code or rarities):
        ids = ids.filter(is_primary=True)
        if not filtered:
            return LazyCardList(ids, (known or facts())['cards'])
        return CardList(list(ids))

    chosen = best_prints(set_code, rarities)
    if not chosen:
        return CardList([])
    if len(chosen) <= _DIRECT_LIMIT:
        # Poucas cartas: os filtros e a ordem sao conferidos nas proprias escolhidas
        return CardList(list(ids.filter(id__in=list(chosen.values()))))
    keys = cards.filter(is_primary=True).values_list(_KEY, flat=True)
    return CardList([chosen[key] for key in keys if key in chosen])


def fetch(ids):
    """As cartas desses ids, na mesma ordem."""
    ids = list(ids)
    rows = Card.objects.in_bulk(ids)
    return [rows[pk] for pk in ids if pk in rows]


class CardList:
    """Lista de ids que se comporta como lista de cartas para o Paginator: sabe o
    total e so busca no banco as linhas da pagina pedida."""

    ordered = True

    def __init__(self, ids):
        self.ids = ids

    def __len__(self):
        return len(self.ids)

    def __getitem__(self, item):
        if isinstance(item, slice):
            return fetch(self.ids[item])
        return fetch([self.ids[item]])[0]


class LazyCardList:
    """O mesmo, para a lista sem filtro: o total ja e conhecido e o banco entrega so
    os ids da pagina pedida, direto do indice."""

    ordered = True

    def __init__(self, ids, total):
        self.queryset = ids
        self.total = total

    def __len__(self):
        return self.total

    def __getitem__(self, item):
        if isinstance(item, slice):
            return fetch(self.queryset[item])
        return fetch(self.queryset[item:item + 1])[0]


def prints_of(card):
    """Todas as impressoes da mesma carta (a propria tambem), da mais recente para a
    mais antiga. Carta sem oracle_id junta pelo nome, como na marca."""
    if card.oracle_id:
        same = Card.objects.filter(oracle_id=card.oracle_id)
    else:
        same = Card.objects.filter(name=card.name, oracle_id__isnull=True)
    return same.order_by(F('released_at').desc(nulls_last=True), 'set_code', 'id')


def primary_of(card):
    """A impressao principal da mesma carta (a propria, se a marca ainda nao existe)."""
    if card.is_primary:
        return card
    same = Card.objects.filter(oracle_id=card.oracle_id) if card.oracle_id else Card.objects.filter(name=card.name)
    return same.filter(is_primary=True).order_by().first() or card


def primaries(cards=None):
    """So as impressoes principais (todas, enquanto a marca nao foi calculada)."""
    cards = Card.objects.all() if cards is None else cards
    return cards.filter(is_primary=True) if has_marks() else cards


def find_by_name(text):
    """A carta com esse nome, pela impressao principal. Aceita o nome sem maiusculas ou
    so um pedaco dele, em ingles ou em portugues (a mais usada entre as que casam; as digitais "A-..." por ultimo)."""
    text = (text or '').strip()
    if not text:
        return None
    exact = Card.objects.filter(name=text).order_by('-is_primary', 'id').first()
    if exact:
        return exact
    from . import portugues
    pool = primaries().order_by(*POPULAR).values_list('id', flat=True)
    found = (
        pool.filter(name__iexact=text).first()
        or pool.filter(oracle_id__in=[row[1] for row in portugues.names().exact(text)]).first()
        or pool.filter(name__icontains=text).exclude(name__startswith='A-').first()
        or pool.filter(name__icontains=text).first()
        or pool.filter(portugues.name_q(text)).first()
    )
    return Card.objects.filter(id=found).first() if found else None


# O que as buscas por pontuacao (cartas parecidas, arquetipos) olham em cada candidata.
# Tudo isto esta no indice card_primary_browse: avaliar milhares de cartas nao le a tabela.
LIGHT_FIELDS = ('id', 'name', 'type_line', 'oracle_text', 'color_identity', 'cmc', 'power',
                'toughness', 'edhrec_rank')
Light = namedtuple('Light', LIGHT_FIELDS)


def most_used(cards, limit):
    """As `limit` cartas mais usadas de `cards` (uma impressao por carta), em versao leve.

    E o corte das buscas que pontuam em Python: entram as mais jogadas DEPOIS dos
    filtros, e nao as primeiras do alfabeto. `cards` leva so filtros de carta.
    """
    marked = has_marks()
    pool = cards.filter(is_primary=True) if marked else cards
    rows = pool.order_by(*POPULAR).values_list(*LIGHT_FIELDS)
    if marked:
        return [Light(*row) for row in rows[:limit]]
    # Sem a marca as impressoes se repetem: fica a primeira de cada nome
    found, seen = [], set()
    for row in rows[:limit * 4]:
        if row[1] not in seen:
            seen.add(row[1])
            found.append(Light(*row))
            if len(found) >= limit:
                break
    return found

