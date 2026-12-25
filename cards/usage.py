"""Dados de uso real no Commander: o que e jogado junto com cada comandante e cada carta.

A fonte e o JSON publico do EDHREC (o mesmo que alimenta as paginas do site deles):

    pages/commanders/<comandante>.json            cartas dos decks daquele comandante
    pages/commanders/<a>-<b>.json                 o mesmo para uma dupla (Partner, Background...)
    pages/commanders/<comandante>/<tema>.json     so os decks de um tema
    pages/commanders/<comandante>/<nivel>[/<tema>].json   so os decks de um nivel de mesa
    pages/tags/<tema>/<cores>.json                decks de um tema nas cores, de qualquer comandante
    pages/cards/<carta>.json                      cartas jogadas junto com a carta e quem a usa
    pages/partners/<comandante>.json              com quem ele divide o comando, e em quantos decks
    pages/commanders/year.json                    os comandantes mais jogados

Regras desta camada:

- So o nome da carta sai daqui, dentro do endereco. Nenhum cabecalho leva nome do
  site, de jogador, e-mail ou endereco: o cliente se apresenta com um nome generico.
- Cada pagina fica guardada em CardUsage ja enxuta (nomes e numeros). Vale por
  FRESH_DAYS; depois disso continua servindo enquanto uma nova e buscada.
- Resposta ruim (rede fora, erro do servidor, JSON torto) nunca apaga o que ja
  estava guardado: so adia a proxima tentativa.
- Quem pede nunca fica preso: a busca roda numa fila propria, uma requisicao por
  vez e espacadas (MIN_INTERVAL), e `get` espera no maximo o `wait` que recebeu.
  Depois de tres falhas seguidas a fila descansa alguns minutos.
- Nos testes (settings.TESTING) a rede fica desligada; quem testa troca `fetch_raw`.
"""
import json
import logging
import queue
import re
import threading
import time
import unicodedata
from datetime import timedelta

from django.conf import settings
from django.db import close_old_connections, connection
from django.utils import timezone

from .models import CardUsage

log = logging.getLogger(__name__)

SOURCE_NAME = 'EDHREC'
SOURCE_URL = 'https://edhrec.com'
BASE_URL = 'https://json.edhrec.com/pages/'
# Nome generico de cliente: nada que identifique o site ou o dono
USER_AGENT = 'Mozilla/5.0 (compatible; card-usage-reader/1.0)'
CONNECT_TIMEOUT = 3.0
READ_TIMEOUT = 6.0
MAX_BYTES = 4 * 1024 * 1024

PAYLOAD_VERSION = 1
FRESH_DAYS = 14           # depois disso a pagina e buscada de novo
MISSING_DAYS = 3          # "a fonte nao conhece" e conferido de novo depois disso
RETRY_SECONDS = 600       # espera minima depois de uma falha (dobra a cada falha seguida)
RETRY_MAX_SECONDS = 6 * 3600
MIN_INTERVAL = 0.6        # segundos entre duas requisicoes
QUEUE_SIZE = 60
BREAKER_FAILS = 3         # falhas seguidas que fazem a fila descansar
BREAKER_SECONDS = 300

COMMANDER, CARD, PARTNERS, TOP = CardUsage.COMMANDER, CardUsage.CARD, CardUsage.PARTNERS, CardUsage.TOP
TOP_KEY = 'year'

# Listas da fonte que nao dizem "isto e muito usado aqui": novidades da semana
SKIP_TAGS = {'newcards', 'newcommanders'}


class FetchError(Exception):
    """A fonte nao respondeu direito (rede, tempo esgotado, erro do servidor, JSON torto)."""


class BadPayload(FetchError):
    """Respondeu, mas o conteudo nao tem o formato esperado."""


# ------------------------------------------------------------------- enderecos

_SLUG_DROP = re.compile(r"[^a-z0-9 -]+")
_SLUG_SPACES = re.compile(r'[\s-]+')
SPLIT_LAYOUTS = ('split',)


def fold(text):
    """Minusculas, sem acento e com apostrofo reto: para casar nomes de fontes diferentes."""
    text = unicodedata.normalize('NFKD', text or '')
    text = ''.join(ch for ch in text if not unicodedata.combining(ch))
    return text.replace('\u2019', "'").lower().strip()


def slug(name, layout=''):
    """Endereco da carta na fonte: "Atraxa, Praetors' Voice" -> atraxa-praetors-voice.

    Carta de duas faces usa so a frente; carta dividida (Fire // Ice) junta as duas.
    """
    name = name or ''
    parts = [part.strip() for part in name.split(' // ') if part.strip()]
    if len(parts) > 1:
        name = ' '.join(parts) if layout in SPLIT_LAYOUTS and parts[0] != parts[1] else parts[0]
    text = fold(name).replace('+', 'plus ').replace('&', ' ')
    text = _SLUG_DROP.sub('', text)
    return _SLUG_SPACES.sub('-', text).strip('-')


def pair_key(first, second):
    """Chave de uma dupla de comandantes, igual seja qual for a ordem."""
    return 'pair/' + '+'.join(sorted([first, second]))


def is_online():
    return bool(getattr(settings, 'CARD_USAGE_ONLINE', False))


# ------------------------------------------------------------------ transporte

def fetch_raw(path):
    """Busca uma pagina da fonte: ('ok', dicionario) ou ('missing', None).

    E o unico ponto que toca a rede. Levanta FetchError em qualquer outra situacao.
    """
    import requests

    url = BASE_URL + path + '.json'
    try:
        response = requests.get(
            url, timeout=(CONNECT_TIMEOUT, READ_TIMEOUT), allow_redirects=False, stream=True,
            headers={'User-Agent': USER_AGENT, 'Accept': 'application/json'},
        )
    except requests.RequestException as error:
        raise FetchError('sem resposta: %s' % type(error).__name__) from error
    try:
        # A fonte responde 403 (e nao 404) para pagina que nao existe
        if response.status_code in (403, 404):
            return 'missing', None
        if response.status_code != 200:
            raise FetchError('resposta %d' % response.status_code)
        body = response.raw.read(MAX_BYTES + 1, decode_content=True)
    except requests.RequestException as error:
        raise FetchError('leitura interrompida: %s' % type(error).__name__) from error
    except OSError as error:
        raise FetchError('leitura interrompida: %s' % type(error).__name__) from error
    finally:
        response.close()
    if len(body) > MAX_BYTES:
        raise FetchError('resposta grande demais')
    try:
        data = json.loads(body.decode('utf-8'))
    except (ValueError, UnicodeDecodeError) as error:
        raise BadPayload('nao e JSON') from error
    if not isinstance(data, dict):
        raise BadPayload('JSON sem o formato esperado')
    return 'ok', data


_pace_lock = threading.Lock()
_pace_state = {'last': 0.0}


def pace(interval=None, clock=time.monotonic, sleep=time.sleep):
    """Segura a chamada ate passar `interval` desde a requisicao anterior (limite de ritmo)."""
    interval = MIN_INTERVAL if interval is None else interval
    with _pace_lock:
        now = clock()
        wait = _pace_state['last'] + interval - now
        if wait > 0:
            sleep(wait)
            now = clock()
        _pace_state['last'] = now
    return max(wait, 0.0)


# -------------------------------------------------------------------- leitura

def _number(value, default=0):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return default
    return value


def _cardlists(raw):
    try:
        lists = raw['container']['json_dict']['cardlists']
    except (KeyError, TypeError) as error:
        raise BadPayload('sem as listas de cartas') from error
    if not isinstance(lists, list):
        raise BadPayload('listas de cartas em formato estranho')
    return lists


def _card_info(raw):
    try:
        info = raw['container']['json_dict']['card']
    except (KeyError, TypeError):
        return {}
    return info if isinstance(info, dict) else {}


def _names(value, limit=12):
    if not isinstance(value, list):
        return []
    return [str(item)[:200] for item in value if isinstance(item, str) and item.strip()][:limit]


def _views(raw):
    """(etiqueta da lista, cartas) de cada lista aproveitavel."""
    for block in _cardlists(raw):
        if not isinstance(block, dict):
            continue
        tag = str(block.get('tag') or '')[:40]
        views = block.get('cardviews')
        if tag in SKIP_TAGS or not isinstance(views, list):
            continue
        yield tag, [view for view in views if isinstance(view, dict) and isinstance(view.get('name'), str)]


def parse_commander(raw):
    """Pagina de comandante (ou dupla, ou tema) -> dados enxutos."""
    info = _card_info(raw)
    cards, seen = [], set()
    for tag, views in _views(raw):
        if tag == 'topcommanders':
            continue   # pagina de tema: quem lidera, nao o que se joga
        for view in views:
            name = view['name'].strip()
            decks = int(_number(view.get('num_decks')))
            potential = int(_number(view.get('potential_decks')))
            if not name or name in seen or decks <= 0 or potential <= 0:
                continue
            seen.add(name)
            synergy = view.get('synergy')
            cards.append([name[:200], tag, decks, potential,
                          round(float(synergy), 4) if isinstance(synergy, (int, float)) else None])
    if not cards:
        raise BadPayload('pagina de comandante sem cartas')

    themes = []
    for item in raw.get('tag_counts') if isinstance(raw.get('tag_counts'), list) else []:
        if isinstance(item, dict) and isinstance(item.get('slug'), str) and isinstance(item.get('value'), str):
            count = int(_number(item.get('count')))
            if count > 0 and re.fullmatch(r'[a-z0-9-]{1,60}', item['slug']):
                themes.append([item['slug'], item['value'][:60], count])
    themes.sort(key=lambda theme: -theme[2])

    curve = raw.get('panels', {}).get('mana_curve') if isinstance(raw.get('panels'), dict) else None
    curve = {str(k): int(_number(v)) for k, v in curve.items()} if isinstance(curve, dict) else {}
    types = {key: int(_number(raw.get(key))) for key in (
        'creature', 'instant', 'sorcery', 'artifact', 'enchantment', 'battle', 'planeswalker',
        'land', 'basic', 'nonbasic') if isinstance(raw.get(key), (int, float))}
    return {
        'v': PAYLOAD_VERSION,
        'name': str(info.get('name') or '')[:255],
        'decks': int(_number(info.get('num_decks'))),
        'rank': int(_number(info.get('rank'))) or None,
        'types': types,
        'curve': curve,
        'themes': themes[:16],
        'similar': _names(raw.get('similar')),
        'cards': cards,
    }


def parse_card(raw):
    """Pagina de carta -> cartas jogadas junto, comandantes que a usam e cartas parecidas."""
    info = _card_info(raw)
    cards, commanders, seen = [], [], set()
    for tag, views in _views(raw):
        for view in views:
            name = view['name'].strip()
            decks = int(_number(view.get('num_decks')))
            potential = int(_number(view.get('potential_decks')))
            if not name or decks <= 0 or potential <= 0:
                continue
            if tag == 'topcommanders':
                commanders.append([name[:200], decks, potential])
                continue
            if name in seen:
                continue
            seen.add(name)
            lift = view.get('lift')
            cards.append([name[:200], tag, decks, potential,
                          round(float(lift), 3) if isinstance(lift, (int, float)) else None])
    if not cards and not commanders:
        raise BadPayload('pagina de carta sem cartas')
    return {
        'v': PAYLOAD_VERSION,
        'name': str(info.get('name') or '')[:255],
        'decks': int(_number(info.get('num_decks'))),
        'potential': int(_number(info.get('potential_decks'))),
        'similar': _names(raw.get('similar')),
        'commanders': commanders,
        'cards': cards,
    }


def parse_partners(raw):
    """Pagina de duplas -> [[nome do par, decks, endereco da pagina da dupla]]."""
    info = _card_info(raw)
    pairs = []
    counts = raw.get('partnercounts')
    for item in counts if isinstance(counts, list) else []:
        if not isinstance(item, dict) or not isinstance(item.get('value'), str):
            continue
        count = int(_number(item.get('count')))
        href = str(item.get('href') or '')
        match = re.fullmatch(r'/commanders/([a-z0-9-]{1,200})', href)
        if count > 0 and item['value'].strip():
            pairs.append([item['value'].strip()[:200], count, 'commanders/' + match.group(1) if match else ''])
    if not pairs:
        raise BadPayload('pagina de duplas vazia')
    pairs.sort(key=lambda pair: -pair[1])
    return {'v': PAYLOAD_VERSION, 'name': str(info.get('name') or '')[:255],
            'decks': int(_number(info.get('num_decks'))), 'pairs': pairs[:80]}


def parse_top(raw):
    """Pagina dos comandantes mais jogados -> [[nome, decks, endereco]]."""
    commanders = []
    for _, views in _views(raw):
        for view in views:
            decks = int(_number(view.get('num_decks')))
            address = str(view.get('sanitized') or '')
            if decks > 0 and re.fullmatch(r'[a-z0-9-]{1,200}', address):
                commanders.append([view['name'].strip()[:200], decks, address])
    if not commanders:
        raise BadPayload('lista de comandantes vazia')
    return {'v': PAYLOAD_VERSION, 'commanders': commanders}


PARSERS = {COMMANDER: parse_commander, CARD: parse_card, PARTNERS: parse_partners, TOP: parse_top}
_KEY = re.compile(r'[a-z0-9+/-]{1,220}')
_REDIRECT = re.compile(r'/(commanders/[a-z0-9-]{1,200})')


def _paths(kind, key):
    """Enderecos a tentar para uma chave, em ordem."""
    if kind == CARD:
        return ['cards/' + key]
    if kind == PARTNERS:
        return ['partners/' + key]
    if kind == TOP:
        return ['commanders/' + key]
    if key.startswith('tag/'):
        return ['tags/' + key[len('tag/'):]]
    if key.startswith('pair/'):
        rest = key[len('pair/'):]
        pair, _, theme = rest.partition('/')
        first, _, second = pair.partition('+')
        if theme:
            # O tema de uma dupla mora embaixo do endereco verdadeiro dela, ja descoberto
            row = CardUsage.objects.filter(kind=COMMANDER, key='pair/' + pair, status=CardUsage.OK).first()
            base = (row.payload or {}).get('path') if row else ''
            return [base + '/' + theme] if base else []
        return ['commanders/%s-%s' % (first, second), 'commanders/%s-%s' % (second, first)]
    return ['commanders/' + key]


def fetch_page(kind, key):
    """('ok', dados enxutos) ou ('missing', None) para uma chave. Levanta FetchError."""
    if not _KEY.fullmatch(key or ''):
        return 'missing', None
    parser = PARSERS[kind]
    tried = set()
    todo = _paths(kind, key)
    requests_left = 4
    while todo and requests_left > 0:
        path = todo.pop(0)
        if path in tried:
            continue
        tried.add(path)
        requests_left -= 1
        pace()
        status, raw = fetch_raw(path)
        if status != 'ok':
            continue
        redirect = raw.get('redirect')
        if isinstance(redirect, str):
            match = _REDIRECT.fullmatch(redirect)
            if match:
                todo.insert(0, match.group(1))
            continue
        payload = parser(raw)
        payload['path'] = path
        return 'ok', payload
    return 'missing', None


# ---------------------------------------------------------------------- guarda

class Usage:
    """O que `get` devolve: os dados guardados (se houver) e a situacao da busca."""
    __slots__ = ('kind', 'key', 'status', 'data', 'fetched_at', 'pending')

    def __init__(self, kind, key, row=None, pending=False):
        self.kind = kind
        self.key = key
        good = row is not None and row.status == CardUsage.OK and bool(row.payload)
        self.status = row.status if row is not None else 'none'
        self.data = row.payload if good else None
        self.fetched_at = row.fetched_at if row is not None else None
        self.pending = pending

    def __bool__(self):
        return self.data is not None

    @property
    def missing(self):
        return self.status == CardUsage.MISSING


ERROR = 'error'


def _read(kind, key):
    return CardUsage.objects.filter(kind=kind, key=key).first()


def is_due(row, now=None):
    """A pagina precisa ser buscada (de novo)?"""
    if row is None:
        return True
    now = now or timezone.now()
    if row.failures and row.checked_at:
        backoff = min(RETRY_SECONDS * 2 ** (min(row.failures, 8) - 1), RETRY_MAX_SECONDS)
        if now - row.checked_at < timedelta(seconds=backoff):
            return False
    if row.status == ERROR or not row.fetched_at:
        return True
    limit = MISSING_DAYS if row.status == CardUsage.MISSING else FRESH_DAYS
    if row.status == CardUsage.OK and (row.payload or {}).get('v') != PAYLOAD_VERSION:
        return True
    return now - row.fetched_at > timedelta(days=limit)


def _store(kind, key, name, outcome, payload=None):
    """Grava o resultado de uma busca. outcome: 'ok', 'missing' ou 'error'."""
    now = timezone.now()
    row = _read(kind, key)
    had_data = row is not None and row.status == CardUsage.OK and bool(row.payload)
    if outcome == 'ok':
        values = {'status': CardUsage.OK, 'payload': payload, 'fetched_at': now, 'checked_at': now,
                  'failures': 0, 'name': (name or (payload or {}).get('name') or '')[:255]}
    elif had_data:
        # "Nao existe" ou erro para uma pagina que ja tinhamos: fica o que estava guardado
        values = {'checked_at': now, 'failures': min(row.failures + 1, 60)}
    elif outcome == 'missing':
        values = {'status': CardUsage.MISSING, 'payload': {}, 'fetched_at': now, 'checked_at': now,
                  'failures': 0, 'name': (name or '')[:255]}
    else:
        values = {'status': ERROR, 'payload': {}, 'checked_at': now,
                  'failures': min((row.failures if row else 0) + 1, 60), 'name': (name or '')[:255]}
    CardUsage.objects.update_or_create(kind=kind, key=key, defaults=values)


_breaker = {'fails': 0, 'until': 0.0}


def breaker_open():
    return time.monotonic() < _breaker['until']


def refresh(kind, key, name=''):
    """Busca a pagina agora e grava. Devolve 'ok', 'missing' ou 'error'. Nunca levanta."""
    try:
        outcome, payload = fetch_page(kind, key)
    except FetchError as error:
        log.info('Dados de uso: %s:%s falhou (%s)', kind, key, error)
        _breaker['fails'] += 1
        if _breaker['fails'] >= BREAKER_FAILS:
            _breaker['until'] = time.monotonic() + BREAKER_SECONDS
            _breaker['fails'] = 0
        outcome, payload = 'error', None
    except Exception:  # noqa: BLE001 - nada aqui pode derrubar quem chamou
        log.exception('Dados de uso: erro inesperado em %s:%s', kind, key)
        outcome, payload = 'error', None
    else:
        _breaker['fails'] = 0
    try:
        _store(kind, key, name, outcome, payload)
    except Exception:  # noqa: BLE001
        log.exception('Dados de uso: nao consegui gravar %s:%s', kind, key)
        return 'error'
    return outcome


# ------------------------------------------------------------------------ fila

_jobs = queue.Queue(maxsize=QUEUE_SIZE)
_inflight = {}
_inflight_lock = threading.Lock()
_worker = {'thread': None}


def _work():
    while True:
        kind, key, name, done = _jobs.get()
        try:
            close_old_connections()
            if not breaker_open():
                refresh(kind, key, name)
        finally:
            with _inflight_lock:
                _inflight.pop((kind, key), None)
            done.set()
            try:
                connection.close()
            except Exception:  # noqa: BLE001
                pass


def _submit(kind, key, name):
    """Poe a busca na fila (ou roda na hora, nos testes). Devolve o aviso de "terminou"."""
    if getattr(settings, 'TESTING', False):
        done = threading.Event()
        refresh(kind, key, name)
        done.set()
        return done
    with _inflight_lock:
        done = _inflight.get((kind, key))
        if done is not None:
            return done
        done = threading.Event()
        try:
            _jobs.put_nowait((kind, key, name, done))
        except queue.Full:
            return None
        _inflight[(kind, key)] = done
        thread = _worker['thread']
        if thread is None or not thread.is_alive():
            thread = threading.Thread(target=_work, name='card-usage', daemon=True)
            _worker['thread'] = thread
            thread.start()
    return done


def get(kind, key, name='', wait=0.0):
    """Dados guardados de uma pagina, buscando na fonte quando faltam ou venceram.

    Espera no maximo `wait` segundos pela busca. Sem dados, devolve um Usage vazio
    (falso em `if`), com `pending` dizendo se a busca continua em andamento.
    """
    if not key:
        return Usage(kind, key)
    row = _read(kind, key)
    pending = False
    if is_due(row) and is_online() and not breaker_open():
        done = _submit(kind, key, name)
        if done is not None:
            if wait and wait > 0:
                done.wait(wait)
            if done.is_set():
                row = _read(kind, key)
            else:
                pending = True
    return Usage(kind, key, row, pending)


def cached(kind, key):
    """So o que ja esta guardado, sem buscar nada."""
    return Usage(kind, key, _read(kind, key) if key else None)


# ------------------------------------------------------------------- atalhos

def commander_key(names_and_layouts):
    """Chave da pagina de um comandante ou de uma dupla: [(nome, layout)] -> chave."""
    slugs = [slug(name, layout) for name, layout in names_and_layouts if name]
    slugs = [item for item in slugs if item]
    if not slugs:
        return ''
    if len(slugs) == 1:
        return slugs[0]
    return pair_key(slugs[0], slugs[1])


def commander(names_and_layouts, theme='', wait=0.0):
    """Uso de um comandante (ou dupla), opcionalmente so dos decks de um tema ("elves"), de um nivel de
    mesa ("upgraded") ou dos dois ("upgraded/elves")."""
    key = commander_key(names_and_layouts)
    label = ' + '.join(name.split(' // ')[0] for name, _ in names_and_layouts if name)
    if not key:
        return Usage(COMMANDER, key)
    if theme and re.fullmatch(r'[a-z0-9-]{1,60}(/[a-z0-9-]{1,60})?', theme):
        if key.startswith('pair/') and not cached(COMMANDER, key):
            return Usage(COMMANDER, key + '/' + theme)
        return get(COMMANDER, key + '/' + theme, label, wait)
    return get(COMMANDER, key, label, wait)


def tag(theme, colors, wait=0.0):
    """Decks de um tema em certas cores, de qualquer comandante: tag('aristocrats', 'mardu')."""
    if not re.fullmatch(r'[a-z0-9-]{1,60}', theme or '') or not re.fullmatch(r'[a-z-]{1,20}', colors or ''):
        return Usage(COMMANDER, '')
    return get(COMMANDER, 'tag/%s/%s' % (theme, colors), '', wait)


def card(name, layout='', wait=0.0):
    return get(CARD, slug(name, layout), name.split(' // ')[0], wait)


def partners(name, layout='', wait=0.0):
    return get(PARTNERS, slug(name, layout), name.split(' // ')[0], wait)


def top_commanders(wait=0.0):
    return get(TOP, TOP_KEY, 'Mais jogados', wait)


def credit():
    """Como creditar a fonte na tela."""
    return {'name': SOURCE_NAME, 'url': SOURCE_URL}
