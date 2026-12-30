import asyncio
import base64
import json
import logging
import os
import re
import threading
import time
from urllib.parse import parse_qs
from channels.generic.websocket import AsyncJsonWebsocketConsumer
from channels.db import database_sync_to_async
import datetime
import uuid
from django.db import connection, transaction
from django.db.models import Count, F
from django.utils import timezone
import random

log = logging.getLogger('realtime.game')

VALID_ZONES = ('library', 'hand', 'battlefield', 'graveyard', 'exile', 'command', 'stack')
VALID_ROWS = ('creatures', 'enchantments', 'lands', 'other')
# Marcadores livres de cada jogador (os cinco circulos ao lado da vida)
PLAYER_COUNTER_COLORS = {'red': 'vermelho', 'blue': 'azul', 'green': 'verde', 'yellow': 'amarelo', 'purple': 'roxo'}
# Fileiras que a mesa desenha. 'other' e so o valor inicial do banco: carta com
# essa fileira nao tinha onde aparecer e sumia da tela de quem estava assistindo.
SHOWN_ROWS = ('creatures', 'enchantments', 'lands')


def row_for(obj):
    """Fileira do campo de batalha pelo tipo da carta ou da ficha."""
    if obj.is_token:
        type_line = (obj.token_type or '').lower()
    else:
        type_line = (obj.card.type_line or '').split(' // ')[0].lower() if obj.card else ''
    if 'creature' in type_line:
        return 'creatures'
    if 'land' in type_line:
        return 'lands'
    return 'enchantments'

# Pilhas de cartas (organizacao visual do campo): gravadas em Game.table_state para
# quem recarrega ou entra depois ver igual. Uma trava por partida evita que duas
# gravacoes simultaneas se atropelem (o servico roda em um processo so).
_table_locks = {}
_table_locks_guard = threading.Lock()


def _table_lock(game_id):
    with _table_locks_guard:
        return _table_locks.setdefault(str(game_id), threading.Lock())


def clean_stacks(raw, allowed_ids):
    """Pilhas validas: so cartas de allowed_ids, cada carta em uma pilha, 2 ou mais por pilha."""
    stacks, used = [], set()
    for item in (raw if isinstance(raw, list) else [])[:60]:
        if not isinstance(item, dict):
            continue
        cards = []
        for card_id in (item.get('cards') if isinstance(item.get('cards'), list) else [])[:60]:
            card_id = str(card_id)
            if card_id in allowed_ids and card_id not in used and card_id not in cards:
                cards.append(card_id)
        if len(cards) < 2:
            continue
        used.update(cards)
        stacks.append({'id': to_int(item.get('id'), len(stacks) + 1, 1, 100000), 'cards': cards, 'topCardId': cards[-1]})
    return stacks


# Carta virada para baixo (morph, manifest, disguise...): so quem a controla ou e dono
# recebe os dados dela; para os outros vai o verso e nenhum texto.
FACE_DOWN_NAME = 'Carta virada para baixo'
_CARD_BACK_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 63 88">'
    '<rect width="63" height="88" rx="4" fill="#0d1312"/>'
    '<rect x="3" y="3" width="57" height="82" rx="3" fill="#1a2522" stroke="#c9a24b" stroke-width="1.2"/>'
    '<ellipse cx="31.5" cy="44" rx="17" ry="25" fill="none" stroke="#c9a24b" stroke-width="1"/>'
    '<path d="M31.5 24l6 20-6 20-6-20z" fill="#c9a24b"/></svg>'
)
CARD_BACK = 'data:image/svg+xml;base64,' + base64.b64encode(_CARD_BACK_SVG.encode('utf-8')).decode('ascii')

TABLE_TITLES = {'monarch': 'o monarca', 'initiative': 'a iniciativa'}


def public_name(obj):
    """Nome que pode ir para o registro: carta virada para baixo no campo (ou escondida no exilio) nao e identificada."""
    if obj.is_face_down and obj.zone in ('battlefield', 'exile'):   # PENDENCIAS: ficha tambem vira para baixo
        return 'uma carta virada para baixo'
    return obj.token_name if obj.is_token else (obj.card.name if obj.card else 'Unknown')


def mask_face_down(card):
    return {
        **card,
        'card_id': None, 'name': FACE_DOWN_NAME, 'full_name': FACE_DOWN_NAME,
        'type_line': '', 'mana_cost': '', 'oracle_text': '', 'power': None, 'toughness': None,
        'image_small': CARD_BACK, 'image_normal': CARD_BACK,
        'is_commander': False, 'commander_cast_count': 0,
        'is_double_faced': False, 'is_transformed': False, 'layout': 'normal',
        'back_face': None, 'front_face': None,
        # PENDENCIAS: ficha virada para baixo aparece como qualquer carta escondida (so o verso)
        'is_token': False, 'is_copy': False, 'token_colors': '',
    }


# Presenca na mesa: quem esta com a pagina aberta, o que cada um silenciou e a carta
# ou zona que esta olhando. Vive so na memoria deste processo: nada disso vai ao banco
# e some quando a pessoa fecha a pagina.
_presence = {}
_presence_guard = threading.Lock()
_ID_RE = re.compile(r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}')
VIEWABLE_ZONES = ('graveyard', 'exile', 'library', 'command')


def _presence_seat(game_id, seat):
    table = _presence.setdefault(str(game_id), {})
    return table.setdefault(int(seat), {
        'conns': 0, 'emotes_off': False, 'voice_off': False, 'hover': None, 'viewing': None,
        'left_at': None,
    })


def presence_join(game_id, seat):
    with _presence_guard:
        _presence_seat(game_id, seat)['conns'] += 1


def presence_leave(game_id, seat):
    with _presence_guard:
        entry = _presence_seat(game_id, seat)
        entry['conns'] = max(0, entry['conns'] - 1)
        if entry['conns'] == 0:
            entry['hover'] = None
            entry['viewing'] = None
            entry['left_at'] = time.monotonic()


def presence_update(game_id, seat, data):
    """Guarda so o que veio no recado; devolve True se algo mudou."""
    with _presence_guard:
        entry = _presence_seat(game_id, seat)
        before = dict(entry)
        if 'hover' in data:
            hover = data.get('hover')
            entry['hover'] = hover if isinstance(hover, str) and _ID_RE.fullmatch(hover) else None
        if 'viewing' in data:
            viewing = data.get('viewing')
            entry['viewing'] = None
            if isinstance(viewing, dict) and viewing.get('zone') in VIEWABLE_ZONES:
                entry['viewing'] = {
                    'zone': viewing['zone'],
                    'seat': to_int(viewing.get('seat'), int(seat), 0, 20),
                }
        if 'emotes_off' in data:
            entry['emotes_off'] = bool(data.get('emotes_off'))
        if 'voice_off' in data:
            entry['voice_off'] = bool(data.get('voice_off'))
        return entry != before


def presence_snapshot(game_id):
    key = str(game_id)
    now = time.monotonic()
    # Latencia de cada assento: a menor entre as conexoes dele (dois aparelhos no mesmo perfil)
    rtts = {}
    for conn in _game_conns.get(key, ()):
        if conn.seat is not None and conn.rtt is not None and (conn.seat not in rtts or conn.rtt < rtts[conn.seat]):
            rtts[conn.seat] = conn.rtt
    with _presence_guard:
        return {
            str(seat): {
                'online': entry['conns'] > 0,
                'n': entry['conns'],
                'rtt': rtts.get(seat) if entry['conns'] > 0 else None,
                # Ha quantos segundos o assento esta sem nenhuma conexao (0 = conectado)
                'away': 0 if entry['conns'] > 0 else int(now - (entry['left_at'] or now)),
                'emotes_off': entry['emotes_off'],
                'voice_off': entry['voice_off'],
                'hover': entry['hover'],
                'viewing': entry['viewing'],
            }
            for seat, entry in _presence.get(key, {}).items()
        }


def seat_away_seconds(game_id, seat):
    """Ha quantos segundos o assento esta sem nenhuma conexao (0 = conectado).

    Quem nunca apareceu desde que o servidor subiu conta a partir da primeira conexao
    que chegou a esta partida: depois de um reinicio todos tem o mesmo prazo para voltar.
    """
    key = str(game_id)
    now = time.monotonic()
    with _presence_guard:
        entry = _presence.get(key, {}).get(int(seat))
        if entry and entry['conns'] > 0:
            return 0
        since = entry['left_at'] if entry and entry['left_at'] else _game_seen_at.get(key, now)
    return max(0.001, now - since)


# Conexoes abertas em cada partida (so neste processo). Servem para o batimento: o servidor
# pergunta a cada poucos segundos, derruba a conexao que ficou muda (rede que sumiu sem
# fechar nada: wifi -> 4G, tunel, aparelho dormindo) e os outros ficam sabendo logo que
# aquele jogador caiu, em vez de olhar para uma mesa parada sem explicacao.
_game_conns = {}        # partida -> conexoes abertas
_game_tickers = {}      # partida -> tarefa de acompanhamento
_game_seen_at = {}      # partida -> quando a primeira conexao chegou (neste processo)
_presence_sent = {}     # partida -> assinatura da ultima presenca enviada
HEARTBEAT_SECONDS = 5
HEARTBEAT_TIMEOUT = 16  # conexao que ja respondeu ao batimento e ficou muda por esse tempo cai
# Jogador sem conexao na propria vez: depois deste prazo qualquer outro pode passar o turno dele
ABSENT_PASS_SECONDS = int(os.environ.get('GAME_ABSENT_PASS_SECONDS', '60'))

FATAL_MESSAGES = {
    'auth': 'Sua sessão expirou. Entre de novo para voltar à mesa.',
    'not_player': 'Você não está sentado nesta partida.',
    'not_found': 'Esta partida não existe mais.',
}
FATAL_CLOSE_CODES = {'auth': 4401, 'not_player': 4403, 'not_found': 4404}

# Jogadas ja aplicadas, pelo id que a tela mandou junto. Quando a conexao cai antes de a
# resposta chegar, a tela reenvia com o mesmo id e a jogada vale uma vez so.
# Vive na memoria: um reinicio do servidor esquece a lista.
_recent_cids = {}       # partida -> {id: resultado}
CIDS_KEPT = 300
CID_GAMES_KEPT = 100
_CID_RE = re.compile(r'[A-Za-z0-9_-]{6,48}')

# Limites de cada conexao. A folga e grande para o uso normal (selecionar a mesa inteira e
# mover manda uma jogada por carta); o que passa disso e recusado sem derrubar ninguem.
MAX_MESSAGE_CHARS = 32 * 1024
RATE_CAPACITY = 150         # rajada permitida
RATE_PER_SECOND = 30
RATE_STRIKES_TO_CLOSE = 1500
GENERIC_ERROR = 'Não foi possível executar a ação.'

GAME_ACTIONS = frozenset([
    'move_card', 'tap_card', 'change_life', 'add_counter', 'remove_counter',
    'next_phase', 'next_turn', 'draw_card', 'shuffle_library', 'concede',
    'scry', 'look_top', 'put_top', 'put_bottom', 'reveal_card',
    'shuffle_into', 'reorder_scry', 'set_battlefield_row',
    'go_to_phase', 'view_library', 'roll_dice', 'set_starting_player',
    'create_token', 'untap_all', 'flip_card', 'mill', 'copy_object',
    'player_counter', 'discard_random', 'reveal_hand', 'zone_to_library',
    'face_down', 'commander_damage', 'poison', 'set_title', 'close_game',
    'attach', 'card_note', 'set_daynight', 'undo',
    'named_counter', 'set_pref', 'mulligan', 'mulligan_keep', 'respond', 'declare_attack',  # CONFORTO
    'assist_set', 'mana_pool', 'autopay_preview', 'autopay_confirm', 'mana_color',  # AUTOPAY
    'bot_control', 'bot_block', 'bot_attack', 'bot_preview', 'bot_bury',  # BOT
    'pt_adjust', 'pt_choice',  # BONUS
    'match_draw', 'match_confirm',  # MESA-LIMITADA
    'resolve_spell',  # MAGICA
    'hideaway_look', 'hideaway_hide', 'hideaway_ask', 'hideaway_skip', 'hideaway_peek', 'hideaway_play',  # HIDEAWAY
])

ARROW_KEYS_TEXT = ('sourceCardId', 'targetType', 'targetId')
ARROW_KEYS_NUMBER = ('targetSeat', 'targetXPercent', 'targetYPercent', 'targetX', 'targetY')


def clean_arrow(raw, seat):
    """Seta desenhada por um jogador, so com os campos conhecidos (ela e repassada aos outros)."""
    if not isinstance(raw, dict):
        return None
    arrow = {}
    for key in ARROW_KEYS_TEXT:
        value = raw.get(key)
        if isinstance(value, str) and len(value) <= 64:
            arrow[key] = clean_text(value, 64)
        elif isinstance(value, (int, float)) and not isinstance(value, bool):
            arrow[key] = value
    for key in ARROW_KEYS_NUMBER:
        value = raw.get(key)
        if isinstance(value, (int, float)) and not isinstance(value, bool) and -100000 < value < 100000:
            arrow[key] = value
        elif value is None and key in raw:
            arrow[key] = None
    if not arrow.get('sourceCardId'):
        return None
    arrow['creatorSeat'] = seat
    return arrow


# PENDENCIAS: setas guardadas na partida (table_state['arrows']). Antes o servidor so
# repassava e quem recarregava a pagina perdia as setas que os outros continuavam vendo.
ARROWS_KEPT = 60


def _arrow_key(arrow):
    """Mesma comparacao que a tela faz para tirar uma seta."""
    return (arrow.get('sourceCardId'), arrow.get('targetType'), arrow.get('targetId'))


def change_arrows(table, op, payload=None):
    """Aplica em table (o table_state da partida) o que um jogador fez com as setas."""
    saved = [a for a in (table.get('arrows') or []) if isinstance(a, dict)]
    if op == 'add':
        for arrow in payload or []:
            same = any(_arrow_key(a) == _arrow_key(arrow) and a.get('targetXPercent') == arrow.get('targetXPercent')
                       for a in saved)
            if not same:
                saved.append(arrow)
    elif op == 'remove':
        saved = [a for a in saved if _arrow_key(a) != _arrow_key(payload)]
    elif op == 'remove_from_card':
        saved = [a for a in saved if a.get('sourceCardId') != payload]
    elif op == 'clear':
        saved = []
    table['arrows'] = saved[-ARROWS_KEPT:]


def shown_arrows(table, on_field):
    """Setas que ainda fazem sentido: as que saem de uma carta que continua no campo."""
    return [a for a in (table.get('arrows') or [])
            if isinstance(a, dict) and a.get('sourceCardId') in on_field][-ARROWS_KEPT:]


# PENDENCIAS: arte das fichas oficiais. A tela busca a ficha no Scryfall e manda o endereco da
# imagem; como esse endereco vai para a tela de todos, so entra o que for do proprio Scryfall.
# Fica em table_state['token_art'] ({id da ficha: {'n': normal, 's': pequena}}), sem coluna nova.
TOKEN_ART_DOMAINS = ('scryfall.io', 'scryfall.com')
TOKEN_ART_KEPT = 400
_TOKEN_ART_RE = re.compile(r'https://([a-z0-9.-]+)/[A-Za-z0-9/_.-]+\.(?:jpg|jpeg|png|webp)(?:\?[0-9]{1,12})?')


def clean_token_image(value):
    """Devolve o endereco se for uma imagem https de um dominio do Scryfall; senao, ''."""
    if not isinstance(value, str) or len(value) > 300:
        return ''
    match = _TOKEN_ART_RE.fullmatch(value)
    if not match:
        return ''
    host = match.group(1)
    if '..' in value or not any(host == domain or host.endswith('.' + domain) for domain in TOKEN_ART_DOMAINS):
        return ''
    return value


def token_art_of(table, object_id):
    art = ((table or {}).get('token_art') or {}).get(str(object_id))
    if not isinstance(art, dict) or not clean_token_image(art.get('n')):
        return None
    return {'n': art['n'], 's': clean_token_image(art.get('s')) or art['n']}


def save_token_art(game_id, object_ids, art):
    def change(table):
        saved = dict(table.get('token_art') or {})
        for object_id in object_ids:
            saved[str(object_id)] = art
        while len(saved) > TOKEN_ART_KEPT:
            saved.pop(next(iter(saved)))
        table['token_art'] = saved
    update_table(game_id, change)


# PENDENCIAS: o que cada um silenciou vale por conexao (aba ou aparelho), nao por assento. Com
# duas abas ou dois aparelhos no mesmo perfil, a ultima que falasse mandava: uma aba antiga que
# reconectava apagava o aviso "silenciou as reacoes" de quem tinha silenciado na outra, e ele so
# voltava quando a pessoa recarregava a pagina. O assento aparece silenciado quando todas as
# conexoes dele que ja disseram a preferencia estao silenciadas (se uma ainda mostra, ele ve).
def seat_quiet(game_id, seat):
    """(reacoes desligadas, voz desligada) do assento; None se nenhuma conexao dele disse ainda."""
    told = [conn.quiet for conn in _game_conns.get(str(game_id), ())
            if conn.seat == seat and conn.quiet is not None]
    if not told:
        return None
    emotes_off = all(quiet[0] for quiet in told)
    return emotes_off, all(quiet[1] if emotes_off else (quiet[0] or quiet[1]) for quiet in told)


# PENDENCIAS: imagem de carta que nao carregou na tela de alguem. A pagina manda o endereco que
# falhou e recebe as imagens de outras impressoes da mesma carta, mais o texto dela (para
# desenhar a carta em texto se nenhuma imagem servir). So dados do banco de cartas, que
# qualquer um na mesa pode ver; nada da partida.
CARD_ART_SHOWN = 5
CARD_ART_PER_MINUTE = 60
_CARD_ART_RE = re.compile(r'/(front|back)/[0-9a-f]/[0-9a-f]/'
                          r'([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})\.[a-z]{3,4}(?:\?[0-9]*)?$')


def card_art_options(url):
    """{'url', 'card', 'options'} para o endereco de imagem que falhou; vazio se nao for de carta do banco."""
    from cards.models import Card
    asked = url[:400] if isinstance(url, str) else ''
    reply = {'url': asked, 'card': None, 'options': []}
    found = _CARD_ART_RE.search(asked)
    if not found:
        return reply
    back = found.group(1) == 'back'
    card = Card.objects.filter(scryfall_id=found.group(2)).first()
    if card is None:
        return reply
    two_sided = back and bool(card.back_face_name)
    reply['card'] = {
        'name': (card.back_face_name if two_sided else card.name) or '',
        'mana_cost': (card.back_face_mana_cost if two_sided else card.mana_cost) or '',
        'type_line': (card.back_face_type_line if two_sided else card.type_line) or '',
        'oracle_text': (card.back_face_oracle_text if two_sided else card.oracle_text) or '',
        'power': (card.back_face_power if two_sided else card.power) or '',
        'toughness': (card.back_face_toughness if two_sided else card.toughness) or '',
        'loyalty': (card.back_face_loyalty if two_sided else card.loyalty) or '',
    }
    same = Card.objects.filter(oracle_id=card.oracle_id) if card.oracle_id else Card.objects.filter(name=card.name)
    for other in same.exclude(pk=card.pk).order_by('is_variant', '-released_at', 'pk')[:CARD_ART_SHOWN * 4]:
        if back:
            images = (other.back_face_image_small, other.back_face_image_normal, other.back_face_image_large)
        else:
            images = (other.image_small, other.image_normal, other.image_large)
        if not (images[0] or images[1]):
            continue
        reply['options'].append({'small': images[0] or images[1], 'normal': images[1] or images[0],
                                 'large': images[2] or images[1] or images[0]})
        if len(reply['options']) >= CARD_ART_SHOWN:
            break
    return reply


# PENDENCIAS: espectadores. Quem tem o acesso da mesa e um perfil, mas nao esta sentado
# nesta partida, entra so para assistir: recebe o estado que qualquer um pode ver (sem mao,
# sem biblioteca, sem carta virada para baixo) e nao envia jogada nenhuma.
WATCHERS_SHOWN = 20
SPECTATOR_ERROR = 'Você está assistindo: só quem está sentado na partida joga.'


def watchers_snapshot(game_id):
    """Apelidos de quem esta assistindo agora (um por perfil, mesmo com duas abas)."""
    names = {}
    for conn in _game_conns.get(str(game_id), ()):
        if conn.watcher and conn._present:
            names.setdefault(conn.watcher['id'], conn.watcher['name'])
    return sorted(names.values(), key=str.lower)[:WATCHERS_SHOWN]


def presence_signature(seats):
    """O que muda a tela dos outros (a contagem de ausencia cada tela faz sozinha)."""
    return tuple(sorted(
        (seat, info['online'], info['n'], None if info['rtt'] is None else round(info['rtt'] / 25),
         info['emotes_off'], info['voice_off'], info['hover'], json.dumps(info['viewing'], sort_keys=True))
        for seat, info in seats.items()))


async def _game_tick(game_key):
    """Enquanto ha gente na mesa: pergunta se cada conexao esta viva e atualiza a presenca."""
    try:
        while _game_conns.get(game_key):
            await asyncio.sleep(HEARTBEAT_SECONDS)
            now = time.monotonic()
            for conn in list(_game_conns.get(game_key) or ()):
                if conn.heartbeat and now - conn.last_seen > HEARTBEAT_TIMEOUT:
                    await conn.drop_dead()
            conns = list(_game_conns.get(game_key) or ())
            # O servidor tambem pergunta: aba em segundo plano atrasa os temporizadores do
            # navegador, mas responde a uma mensagem na hora
            ping = json.dumps({'type': 'ping', 't': int(now * 1000)})
            for conn in conns:
                try:
                    await conn.send(text_data=ping)
                except Exception:
                    pass
            if conns:
                await conns[0].broadcast_presence(only_if_changed=True)
    except Exception:
        log.exception('falha no acompanhamento da partida %s', game_key)
    finally:
        _game_tickers.pop(game_key, None)


# Envio do estado para a mesa: varias jogadas em sequencia viram um envio so.
# Partida -> instante do ultimo pedido de envio (enquanto houver um envio em curso).
_broadcast_pending = {}
BROADCAST_QUIET = 0.03   # espera depois da ultima jogada antes de montar o estado
BROADCAST_MAX_WAIT = 0.15  # numa rajada longa, a mesa recebe algo pelo menos a cada 150 ms

# Numero de ordem das jogadas. Cada resposta de jogada leva o seu e cada estado leva o da ultima
# jogada que ele ja contem: a tela descarta um estado mais velho do que a resposta que ja recebeu
# (ele chegaria atrasado e desfaria por um instante o que o jogador acabou de fazer).
# Comeca na hora atual para continuar crescendo depois de um reinicio do servidor.
_rev = [int(time.time() * 1000)]

# Cartas ja lidas do banco. O texto e a imagem de uma carta nao mudam durante a partida,
# e reler as cem cartas da mesa a cada jogada era o que mais pesava para montar o estado.
_card_cache = {}
_card_cache_at = [0.0]
CARD_CACHE_SECONDS = 900
CARD_CACHE_MAX = 8000


def cached_cards(card_ids):
    """Devolve {id: Card} para os ids pedidos, lendo do banco so os que faltam."""
    from cards.models import Card
    now = time.monotonic()
    if now - _card_cache_at[0] > CARD_CACHE_SECONDS or len(_card_cache) > CARD_CACHE_MAX:
        _card_cache.clear()
        _card_cache_at[0] = now
    missing = [card_id for card_id in set(card_ids) if card_id and card_id not in _card_cache]
    for start in range(0, len(missing), 400):
        for card in Card.every.filter(id__in=missing[start:start + 400]):
            _card_cache[card.id] = card
    return _card_cache


def update_table(game_id, change):
    """Le o table_state mais recente, aplica change(table) e grava. Devolve o que change devolver.

    Sempre na mesma ordem (transacao do banco, depois a trava da mesa), para nunca cruzar
    com uma jogada que ja esta gravando.
    """
    from game.models import Game
    with transaction.atomic(), _table_lock(game_id):
        fresh = Game.objects.filter(id=game_id).first()
        if fresh is None:
            return None
        table = dict(fresh.table_state or {})
        result = change(table)
        fresh.table_state = table
        fresh.save(update_fields=['table_state'])
        return result


# ---------------------------------------------------------------- desfazer
# Antes de cada jogada que da para voltar, guarda-se uma copia das linhas da partida
# (partida, jogadores e cartas). Desfazer e regravar essas linhas. Fica so na memoria:
# reiniciar o servidor esvazia a lista, e a partida continua normalmente.
UNDOABLE = {
    'move_card': 'mover carta', 'tap_card': 'virar carta', 'change_life': 'mudar a vida',
    'add_counter': 'pôr marcador', 'remove_counter': 'tirar marcador',
    'next_phase': 'avançar a fase', 'next_turn': 'passar o turno', 'go_to_phase': 'mudar de fase',
    'draw_card': 'comprar carta', 'put_top': 'pôr no topo', 'put_bottom': 'pôr no fundo',
    'set_battlefield_row': 'mudar de fileira', 'create_token': 'criar ficha', 'untap_all': 'desvirar tudo',
    'flip_card': 'transformar', 'mill': 'triturar', 'copy_object': 'criar cópia',
    'player_counter': 'marcador de jogador', 'face_down': 'virar para baixo',
    'commander_damage': 'dano de comandante', 'poison': 'veneno', 'set_title': 'título da mesa',
    'pt_adjust': 'ajustar poder e resistência', 'pt_choice': 'escolher o tipo',   # BONUS
    'attach': 'anexar', 'card_note': 'anotação', 'set_daynight': 'dia e noite',
    'named_counter': 'marcador de jogador', 'declare_attack': 'declarar ataque',  # CONFORTO
    'mana_pool': 'reserva de mana', 'autopay_confirm': 'pagamento (Auto-Pay)',  # AUTOPAY
    'resolve_spell': 'resolver mágica',   # MAGICA
    'hideaway_play': 'jogar a carta escondida', 'hideaway_skip': 'não esconder carta',   # HIDEAWAY
    'bot_block': 'bloqueio contra o bot', 'bot_attack': 'ataque ao bot', 'bot_bury': 'mover as criaturas mortas',  # BOT
}
# Sorteio feito, mao embaralhada, partida encerrada: dali para tras nao se volta
UNDO_BARRIERS = {
    'shuffle_library', 'shuffle_into', 'reorder_scry', 'zone_to_library', 'discard_random',
    'set_starting_player', 'concede', 'close_game',
    'mulligan', 'mulligan_keep',  # CONFORTO: mao embaralhada e cartas escondidas no fundo
    'match_confirm',  # MESA-LIMITADA: resultado confirmado por quem perdeu
}
UNDO_DEPTH = 8
UNDO_MERGE_SECONDS = 1.5   # jogadas iguais em sequencia (virar dez cartas) voltam de uma vez
_undo = {}


# REPLAY: a pilha de desfazer tambem fica no banco (realtime/undo_store.py), para um reinicio
# do servico nao a apagar. `_undo` continua sendo a lista com que a mesa trabalha: quem
# registra ou tira jogadas dela nao muda nada. O que muda e que ela e trazida do banco na
# primeira vez que o processo mexe na partida (undo_load) e regravada depois de cada jogada
# (undo_persist, na mesma transacao da jogada).
def undo_load(game_id):
    from . import undo_store
    undo_store.load(_undo, str(game_id), _snapshot_tables(), UNDO_DEPTH)


def undo_persist(game_id, undo_cid=None):
    from . import undo_store
    undo_store.persist(_undo, str(game_id), undo_cid)


def undo_already_done(game_id, cid):
    """REPLAY: reenvio de um pedido de desfazer que ja valeu (a lista de ids sobrevive ao reinicio)."""
    from . import undo_store
    return undo_store.already_undone(str(game_id), cid)


def undo_committed(game_id):
    from . import undo_store
    undo_store.committed(str(game_id))


def undo_expired(game):
    """REPLAY: partida terminada ha mais tempo que o prazo do golpe final: nao se desfaz mais.

    E o mesmo prazo com que a pilha guardada e descartada num reinicio; aqui ele vale
    tambem para a pilha que ficou na memoria do processo."""
    from . import undo_store
    return undo_store.finished_too_long(game.status, game.finished_at)


def undo_clear(game_id):
    """REPLAY: partida encerrada fora da mesa (botao das paginas): a pilha some de vez."""
    from . import undo_store
    undo_store.clear(_undo, str(game_id))


def replay_frame(game, kind='turn'):
    """REPLAY: guarda o retrato publico da mesa (fim de turno ou fim de partida) para o replay.

    So o que quem assiste ve; a montagem e a gravacao ficam em game/replay.py e uma falha
    la nao atrapalha a jogada.
    """
    from game.replay import record_frame
    record_frame(game, kind)


def _snapshot_tables():
    from game.models import Game, GamePlayer, GameObject
    return (
        ('game', Game._meta.db_table, 'id'),
        ('players', GamePlayer._meta.db_table, 'game_id'),
        ('objects', GameObject._meta.db_table, 'game_id'),
    )


def take_snapshot(game_id):
    key = uuid.UUID(str(game_id)).hex
    snap = {}
    with connection.cursor() as cursor:
        for name, table, column in _snapshot_tables():
            cursor.execute(f'SELECT * FROM "{table}" WHERE "{column}" = %s', [key])
            columns = [item[0] for item in cursor.description]
            rows = [
                tuple(str(value) if isinstance(value, (datetime.datetime, datetime.date, datetime.time)) else value
                      for value in row)
                for row in cursor.fetchall()
            ]
            snap[name] = (columns, rows)
    return snap


def restore_snapshot(game_id, snap):
    key = uuid.UUID(str(game_id)).hex
    tables = {name: table for name, table, _ in _snapshot_tables()}
    with connection.cursor() as cursor:
        # Cartas: saem as de agora (inclusive fichas criadas depois) e voltam as de antes
        columns, rows = snap['objects']
        cursor.execute(f'DELETE FROM "{tables["objects"]}" WHERE "game_id" = %s', [key])
        if rows:
            names = ', '.join(f'"{column}"' for column in columns)
            marks = ', '.join(['%s'] * len(columns))
            cursor.executemany(f'INSERT INTO "{tables["objects"]}" ({names}) VALUES ({marks})', rows)
        # Jogadores e partida: mesmas linhas, valores de antes
        for name in ('players', 'game'):
            columns, rows = snap[name]
            id_index = columns.index('id')
            sets = ', '.join(f'"{column}" = %s' for column in columns if column != 'id')
            for row in rows:
                values = [value for column, value in zip(columns, row) if column != 'id']
                cursor.execute(f'UPDATE "{tables[name]}" SET {sets} WHERE "id" = %s', values + [row[id_index]])


def undo_info(game_id):
    undo_load(game_id)   # REPLAY: depois de um reinicio, a pilha volta do banco
    stack = _undo.get(str(game_id))
    if not stack:
        return None
    return {'seat': stack[-1]['seat'], 'label': stack[-1]['label']}


def release_links(game, object_id):
    """BONUS: a carta saiu do campo. Quem estava preso nela fica solto (e volta para a fileira do proprio
    tipo) e o que ela tinha na mesa se perde: se voltar ao campo, volta limpa."""
    from game.models import GameObject
    from engine.bot import limits
    key = str(object_id)

    def change(table):
        links = table.get('attach') or {}
        loose = [child for child, host in links.items() if host == key]
        if loose or key in links:
            table['attach'] = {child: host for child, host in links.items() if key not in (child, host)}
        for name in ('pt_manual', 'pt_choice'):
            if key in _as_dict(table.get(name)):
                table[name] = {card: value for card, value in table[name].items() if card != key}
        limits.forget(table, key)        # BOT: criatura incitada que saiu do campo
        alterar.forget(table, key)       # ALTERAR
        return loose
    loose = update_table(game.id, change) or []
    for child in GameObject.objects.filter(game=game, id__in=loose, zone='battlefield').select_related('card'):
        if child.battlefield_row != row_for(child):
            child.battlefield_row = row_for(child)
            child.save(update_fields=['battlefield_row'])
    contra.release(game, object_id)   # CONTRA: "ate esta carta sair do campo"
    alterar.loose_sources(game, key)   # ALTERAR: copias que dependiam dela


def steady_ids(game, active):
    """bot-tela: o que o jogador da vez ja controlava no comeco do turno (enjoo de invocacao: engine/bot/view.newcomers)."""
    from game.models import GameObject
    return [str(item) for item in GameObject.objects.filter(
        game=game, controller=active, zone='battlefield').values_list('id', flat=True)]


def not_steady(game, object_id):
    """bot-tela: a carta entrou no campo ou trocou de dono agora: deixa de contar como estando desde o comeco do turno."""
    key = str(object_id)
    if key not in (_as_dict((game.table_state or {}).get('steady')).get('ids') or ()):
        return

    def change(table):
        saved = _as_dict(table.get('steady'))
        table['steady'] = {**saved, 'ids': [item for item in saved.get('ids') or () if item != key]}
    update_table(game.id, change)


def clock_turn_change(game_id, old_seat):
    """Fecha o tempo de quem estava na vez e comeca a contar o turno seguinte."""
    from game.models import Game
    with _table_lock(game_id):
        fresh = Game.objects.filter(id=game_id).first()
        if fresh is None:
            return
        table = dict(fresh.table_state or {})
        clock = dict(table.get('clock') or {})
        totals = dict(clock.get('totals') or {})
        now = time.time()
        started = clock.get('turn_started')
        if started and old_seat is not None:
            spent = max(0.0, now - float(started))
            totals[str(old_seat)] = round(float(totals.get(str(old_seat)) or 0) + spent, 1)
        clock['turn_started'] = now
        clock['totals'] = totals
        table['clock'] = clock
        fresh.table_state = table
        fresh.save(update_fields=['table_state'])


def solo_abandoned(game, game_player):
    """PAGINAS: na partida contra a maquina, o jogador desistir e abandonar a partida.

    Com um bot so, a desistencia ja termina a partida com o bot vencedor (_check_winner). Com
    mais de um bot vivo ninguem ganhou e os bots param (engine/bot/turn.py): a partida ficaria
    aberta para sempre. Aqui ela encerra sem vencedor, com o mesmo registro do "Encerrar
    partida", sem depender de mais ninguem. Devolve o apelido de quem saiu, ou None.
    """
    from engine.bot.seats import has_bots
    if not (game.kind in ('solo', 'pod', 'bots') or game.kind == 'test' and has_bots(game)) or game.status == 'finished' or game_player.player.is_bot:
        return None
    if game.players.filter(is_alive=True, player__is_bot=False).exists():
        return None
    from game.models import GameAction
    from lobby.models import Lobby
    nickname = game_player.player.nickname
    game.status = 'finished'
    game.finished_at = timezone.now()
    save_game(game)
    replay_frame(game, 'end')
    Lobby.objects.filter(game_id=game.id).exclude(status='finished').update(status='finished')
    GameAction.objects.create(
        game=game, action_type='game_end', player=game_player,
        data={'manual': True, 'by': nickname, 'abandoned': True},
        display_text=f'{nickname} abandonou a partida contra a máquina',
        turn_number=game.turn_number, phase=game.current_phase)
    return nickname


def save_game(game):
    """Grava a partida sem tocar em table_state.

    Pilhas, dano de comandante e titulos da mesa tem gravacao propria (com trava). Uma
    acao que carregou a partida um instante antes nao pode regravar a versao antiga deles.
    """
    fields = [f.name for f in game._meta.concrete_fields if not f.primary_key and f.name != 'table_state']
    game.save(update_fields=fields)


NOT_YOURS = {'success': False, 'error': 'Essa carta é de outro jogador: só o dono ou quem a controla mexe nela.'}


def can_touch(obj, game_player):
    """So o dono da carta, ou quem a controla agora, pode mexer nela.

    A tela ja escondia as opcoes nas cartas dos outros, mas o servidor aceitava
    o pedido de qualquer jogador (selecao multipla, atalho de teclado...).
    """
    if game_player.id in (obj.owner_id, obj.controller_id):
        return True
    # BOT: o bot aplica os efeitos das cartas dele nas cartas dos outros, e na partida contra a
    # maquina o humano mexe nas cartas do bot (nao ha a quem pedir). Entre humanos nada muda.
    from engine.bot.seats import is_bot_gp
    return is_bot_gp(game_player.id) or is_bot_gp(obj.owner_id) or is_bot_gp(obj.controller_id)


# Caracteres que nao entram em texto digitado por jogador e mostrado aos outros
# (nome de token, tipo de marcador...): a mesa monta HTML com esses textos.
_UNSAFE_CHARS = re.compile(r'[<>&"`\\\x00-\x1f\x7f]')


def clean_text(value, max_length):
    text = str(value if value is not None else '').replace("'", '\u2019')
    return _UNSAFE_CHARS.sub(' ', text).strip()[:max_length]


def to_int(value, default, minimum, maximum):
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    return max(minimum, min(maximum, number))


# ---------------------------------------------------------------- SORTEIO
# SORTEIO: o sorteio de quem comeca vale uma vez. Quem sorteia e o servidor (um d20 por jogador
# vivo; empate no maior numero rola tudo de novo), e o resultado fica em Game.table_state['start']:
#   {'seat': assento que comeca, 'roll': numero dele, 'rolls': {assento: numero},
#    'by': quem pediu, 'by_seat': assento de quem pediu, 'count': quantos sorteios ja houve}
# Depois de feito, um novo pedido e recusado. Refazer e so do dono da mesa (quem abriu a sala)
# e so no turno 1; passado o turno 1 nao existe mais sorteio, feito ou nao.
START_DIE = 20
START_TRIES = 200
_table_owners = {}        # id da partida -> assento do dono (nao muda depois que a partida comeca)
TABLE_OWNERS_KEPT = 300


def table_owner_seat(game):
    """SORTEIO: assento do dono da mesa: quem abriu a sala (o primeiro a entrar nela).

    Partida sem sala (criada direto no banco) tem como dono o menor assento.
    """
    from lobby.models import LobbyPlayer
    key = str(game.id)
    if key in _table_owners:
        return _table_owners[key]
    seats = {player_id: seat for player_id, seat in game.players.values_list('player_id', 'seat_position')}
    owner = None
    joined = LobbyPlayer.objects.filter(lobby__game_id=game.id, player__is_bot=False).order_by('joined_at', 'id')
    for player_id in joined.values_list('player_id', flat=True):
        if player_id in seats:
            owner = seats[player_id]
            break
    if owner is None and seats:
        owner = min(seats.values())
    if owner is not None:
        if len(_table_owners) >= TABLE_OWNERS_KEPT:
            _table_owners.pop(next(iter(_table_owners)))
        _table_owners[key] = owner
    return owner


def start_state(game, table):
    """SORTEIO: o que a tela precisa saber para mostrar (ou esconder) o sorteio de quem comeca."""
    saved = _as_dict(table.get('start'))
    done = isinstance(saved.get('seat'), int)
    # MESA-LIMITADA: no draft quem comeca ja veio decidido (sorteio do servidor ou escolha de quem perdeu)
    open_now = game.status == 'active' and game.turn_number <= 1 and not game.is_limited
    return {'start': {
        'done': done,
        'seat': saved.get('seat') if done else None,
        'roll': saved.get('roll') if done else None,
        'rolls': _as_dict(saved.get('rolls')) if done else {},
        'by': saved.get('by') if done else None,
        'count': to_int(saved.get('count'), 0, 0, 9999) if done else 0,
        'owner_seat': table_owner_seat(game),
        'can_roll': open_now and not done,     # qualquer jogador sentado, uma vez
        'can_redo': open_now and done,         # so o dono da mesa (a tela compara com owner_seat)
    }}


def roll_for_start(seats, rng=None):
    """SORTEIO: um d20 por assento; se o maior numero empatar, todos rolam de novo."""
    import random
    rng = rng or random
    rolls = {}
    for _ in range(START_TRIES):
        rolls = {seat: rng.randint(1, START_DIE) for seat in seats}
        best = max(rolls.values())
        winners = [seat for seat, value in rolls.items() if value == best]
        if len(winners) == 1:
            return winners[0], rolls
    # (na pratica nao chega aqui) empate sem fim: um dos empatados fica com o maior numero
    winner = rng.choice(winners)
    rolls = {seat: (START_DIE if seat == winner else min(value, START_DIE - 1)) for seat, value in rolls.items()}
    return winner, rolls


# ---------------------------------------------------------------- CONFORTO
# CONFORTO: pacote "conforto de jogo" (marcadores de jogador com nome, compra automatica
# ao receber o turno, mulligan London, respondo / sem resposta e atacantes declarados).
# O que e gravado mora em Game.table_state, sem migracao:
#   named   {assento: {tipo: quantidade, 'other_name': nome do marcador livre}}
#   prefs   {assento: {'auto_draw': bool}}
#   mull    {assento: {'count': mulligans feitos, 'kept': ja ficou com a mao}}
#   attacks {'turn': turno, 'phase': fase em que foi declarado, 'by': {carta: assento atacado}}
# As respostas (respondo / sem resposta) sao so comunicacao: ficam na memoria deste processo.
CONFORTO_ACTIONS = frozenset(['named_counter', 'set_pref', 'mulligan', 'mulligan_keep', 'respond', 'declare_attack'])
NAMED_COUNTERS = {
    'energy': 'energia', 'experience': 'experiência', 'rad': 'radiação',
    'storm': 'storm', 'tickets': 'ingressos', 'other': 'outro',
}
NAMED_OTHER_MAX = 16
PLAYER_PREFS = ('auto_draw',)
RESPONSE_KINDS = ('respond', 'pass')
COMBAT_PHASES = ('combat_begin', 'combat_attackers', 'combat_blockers', 'combat_damage', 'combat_end')
MULLIGAN_HAND = 7
RESPOND_ALERT_SECONDS = 1.5   # um aviso de "respondo" por conexao nesse intervalo
RESPONSE_GAMES_KEPT = 200
# partida -> {'at': (turno, fase, assento da vez), 'seats': {assento: 'respond' | 'pass'}}
# Valem so para aquele turno e aquela fase: mudou um dos dois, deixam de ser enviadas.
_responses = {}


def _as_dict(value):
    return value if isinstance(value, dict) else {}


def plural(count, one, many):
    return f"{count} {one if count == 1 else many}"


def mulligan_free(players):
    """Mulligans que nao custam carta: em Commander com 3 ou mais jogadores, o primeiro."""
    return 1 if players >= 3 else 0


def mulligan_owed(saved, players, hand=MULLIGAN_HAND):
    """Quantas cartas o jogador ainda deve devolver ao fundo (0 se ja ficou com a mao)."""
    saved = _as_dict(saved)
    if saved.get('kept') or not saved.get('count'):
        return 0
    count = to_int(saved.get('count'), 0, 0, 99)
    return max(0, min(hand, count - mulligan_free(players)))


def attacks_now(table, turn, phase):
    """Atacantes declarados que ainda valem: mesmo turno e o combate nao terminou."""
    saved = _as_dict(table.get('attacks'))
    if saved.get('turn') != turn:
        return {}
    if phase not in COMBAT_PHASES and phase != saved.get('phase'):
        return {}
    return dict(_as_dict(saved.get('by')))


def conforto_state(game, table, on_field, players):
    """O que o pacote conforto acrescenta ao estado que vai para a mesa."""
    seats = [str(player['seat_position']) for player in players]
    seated = len(seats)
    named, prefs, mulligans = {}, {}, {}
    for seat in seats:
        saved = _as_dict(_as_dict(table.get('named')).get(seat))
        named[seat] = {kind: to_int(saved.get(kind), 0, 0, 9999) for kind in NAMED_COUNTERS}
        named[seat]['other_name'] = clean_text(saved.get('other_name'), NAMED_OTHER_MAX)
        saved = _as_dict(_as_dict(table.get('prefs')).get(seat))
        prefs[seat] = {pref: saved.get(pref) is True for pref in PLAYER_PREFS}
        saved = _as_dict(_as_dict(table.get('mull')).get(seat))
        mulligans[seat] = {
            'count': to_int(saved.get('count'), 0, 0, 99),
            'owed': mulligan_owed(saved, seated),
        }
    attacks = {
        card_id: to_int(seat, -1, -1, 20)
        for card_id, seat in attacks_now(table, game.turn_number, game.current_phase).items()
        if card_id in on_field and str(seat) in seats
    }
    entry = _responses.get(str(game.id))
    current = (game.turn_number, game.current_phase, game.active_player_seat)
    responses = dict(entry['seats']) if entry and entry['at'] == current else {}
    return {
        'named_counters': named,
        'prefs': prefs,
        'mulligans': mulligans,
        'mulligan_free': mulligan_free(seated),
        'attacks': attacks,
        'responses': responses,
    }


# ---------------------------------------------------------------- AUTOPAY
# AUTOPAY: Assistente de Jogo, modulo Auto-Pay (ajuda a pagar o custo de mana) e a reserva de
# mana de cada jogador. A leitura das cartas, o calculo e a validacao moram em engine/assist
# (sem Django, com testes proprios); aqui ficam so as acoes da mesa:
#   assist_set       liga ou desliga um modulo do assistente (gravado no PERFIL do jogador)
#   mana_pool        ajuste a mao da propria reserva (somar, tirar, esvaziar)
#   autopay_preview  calcula o plano de pagamento a partir do estado gravado; nao muda nada
#   autopay_confirm  recalcula, confere e aplica tudo de uma vez (ou nada)
#   mana_color       guarda a cor escolhida de uma permanente minha ("mana da cor escolhida")
# A reserva mora em Game.table_state: mana {assento: {W, U, B, R, G, C}}. Como o desfazer
# guarda a linha inteira da partida, ela volta junto com as cartas e a vida. A cor escolhida
# mora em Game.table_state: mana_colors {id da permanente: cor}.
AUTOPAY_ACTIONS = frozenset(['assist_set', 'mana_pool', 'autopay_preview', 'autopay_confirm', 'mana_color'])
AUTOPAY_KEYS_KEPT = 24
# Jogadas iguais em sequencia viram uma entrada so no desfazer (virar dez cartas). Dois pagamentos
# seguidos nao: desfazer devolve um pagamento, nunca dois.
AUTOPAY_UNDO_ALONE = frozenset(['autopay_confirm', 'resolve_spell', 'bot_block'])   # MAGICA e DUELO: cada uma tem a sua volta
AUTOPAY_STALE = 'A mesa mudou depois da prévia. Confira o pagamento de novo.'
# Tentativas de pagamento ja aplicadas, pela chave que a tela mandou: (partida, assento) -> [chaves].
# Um segundo clique no Confirmar (ou um reenvio) com a mesma chave nao paga duas vezes.
_autopay_keys = {}


# ---------------------------------------------------------------- MESA-LIMITADA
# Partida de draft (game/limited.py): 1 contra 1, 20 de vida, sem comandante, com o fim entregue ao
# torneio. O golpe final pode ser desfeito por alguns segundos; esta tarefa espera esse prazo, entrega o
# resultado e atualiza as telas. Se o servico reiniciar no meio, a primeira conexao (ou a pagina do
# torneio, por settle_due) entrega.
LIMITED_ACTIONS = frozenset(['match_draw', 'match_confirm'])
LIMITED_OVER = 'Esta partida já terminou e o resultado já foi para o torneio.'
LIMITED_NO_CLOSE = 'Jogo de torneio não se encerra sem resultado: desista ou combine o empate com o adversário.'
_limited_tasks = {}


def limited_state(game, table, seat_of):
    """MESA-LIMITADA: o que a partida de draft acrescenta ao estado da mesa."""
    base = {'format': game.format, 'starting_life': game.starting_life, 'match': None}
    if game.kind != 'draft':
        return base
    from game import limited
    from game.models import GameFinish
    match = limited.match_of(game)
    row = GameFinish.objects.filter(game_id=game.id).first() if game.status == 'finished' else None
    offer = _as_dict(table.get('draw_offer'))
    base['match'] = {
        'label': limited.match_label(game), 'title': match.get('title') or '', 'round': match.get('round'),
        'game_number': match.get('game_number'), 'best_of': match.get('best_of'), 'score': match.get('score'),
        'url': limited.match_url(game),
        'draw_by': offer.get('seat') if game.status != 'finished' and offer.get('turn') == game.turn_number else None,
        # Quem ja decidiu a mao inicial
        'kept': [seat for seat in (0, 1) if _as_dict(_as_dict(table.get('mull')).get(str(seat))).get('kept') is True],
        # Terminou: ate quando da para desfazer o golpe final (None = o resultado ja vale)
        'final': bool(row and (row.delivered_at or row.due_at <= timezone.now())),
        'undo_left': max(0, round((row.due_at - timezone.now()).total_seconds())) if row and not row.delivered_at else 0,
    }
    if base['match']['final']:
        base['undo'] = None
    return base


async def _limited_wait(game_id):
    from game import limited
    try:
        for _ in range(20):
            left = await database_sync_to_async(limited.seconds_left)(game_id)
            if left is None:
                return
            await asyncio.sleep(left + 0.05)
            if await database_sync_to_async(limited.deliver)(game_id):
                from channels.layers import get_channel_layer
                await get_channel_layer().group_send(f'game_{game_id}', {'type': 'limited_refresh'})
                return
    except Exception:
        log.exception('falha ao entregar o fim da partida %s', game_id)
    finally:
        _limited_tasks.pop(str(game_id), None)


def limited_kick(state):
    """MESA-LIMITADA: a partida de draft terminou? Acorda (uma vez) a tarefa que entrega o resultado."""
    if not state or not state.get('match') or state.get('status') != 'finished':
        return
    key = state['game_id']
    if key not in _limited_tasks:
        _limited_tasks[key] = asyncio.ensure_future(_limited_wait(key))


# ---------------------------------------------------------------- BOT
# Partida contra a maquina (engine/bot). O bot e um jogador sentado que age pelo servidor,
# pelas mesmas acoes de mesa. Daqui so saem os desvios para la:
#   bot_say, bot_tap                      so o proprio bot (engine/bot/actor.py) consegue chamar
#   bot_control, bot_block, bot_attack    do humano: comecar/pausar/forcar passar e o combate com o bot
#   bot_preview, bot_bury                 do humano: conta do combate sem mexer na mesa; mover as mortas
BOT_ACTIONS = frozenset(['bot_say', 'bot_tap', 'bot_control', 'bot_block', 'bot_attack', 'bot_preview', 'bot_bury'])
# Escolhas do humano sobre os bots: nao voltam com o desfazer
BOT_KEPT_ON_UNDO = ('paused', 'speed', 'started', 'ready', 'counter', 'asking', 'asks')   # BOT cerebro: 'counter' = os bots podem anular


def people_state(game, table, players):
    """GENTE: as jogadas da mesa de pessoas, para a tela avisar quem nao estava olhando."""
    from game import gente
    try:
        return gente.state(game, table, players)
    except Exception:   # um aviso nao pode derrubar a mesa
        log.exception('falha ao montar as jogadas da partida %s', game.id)
        return {'gente': None}


def rematch_state(game):
    """FIM: a sala "Jogar de novo com a turma" desta partida (None: nao oferece)."""
    from lobby import revanche
    return revanche.state(game)


def spells_state(table, objects, cards, seat_of):
    """MAGICA: as instantaneas e feiticos que esperam no campo o Resolver de quem jogou."""
    from game import magica
    bots = {to_int(seat, -1, -1, 20) for seat in _as_dict(_as_dict(table.get('bot')).get('seats'))}
    return magica.state(table, objects, cards, seat_of, bots)


def hideaway_state(game, table, objects):
    """HIDEAWAY: quem tem carta escondida, se a condicao esta cumprida e a escolha que espera (game/hideaway.py)."""
    if not table.get('hideaway'):
        return {'hideaway': None}
    from game import hideaway
    try:
        return hideaway.state(game, table, objects, {gp.id: gp for gp in game.players.all()})
    except Exception:
        log.exception('hideaway: falha ao montar o estado da partida %s', game.id)
        return {'hideaway': None}


def bot_public_state(game, table, players):
    """BOT: o que a partida contra a maquina acrescenta ao estado da mesa."""
    from engine.bot.actions import public_state
    return public_state(game, table, players)


def bot_recent_actions(game, table, rows):
    """BOT: o registro da mesa sem as linhas mecanicas do bot (fica a linha clara de cada jogada dele)."""
    try:
        from engine.bot.actions import recent_actions
        return recent_actions(game, table, rows)
    except Exception:
        log.exception('falha ao enxugar o registro da partida %s', game.id)
        return rows


BOT_UNDO_THROUGH = ('bot_block', 'bot_attack', 'bot_bury', 'duel_ok', 'duel_block')


def bot_undo_skip(game_id, stack, seat):
    """BOT: contra a maquina, o bot segue jogando logo depois do combate e a ultima jogada da mesa passa
    a ser dele. Devolve quantas entradas do topo da pilha sao de bots quando logo abaixo delas esta um
    combate deste assento (bloqueio, ataque, mover as mortas): o desfazer do humano volta tudo junto."""
    try:
        from game.models import Game
        table = Game.objects.filter(id=game_id).values_list('table_state', flat=True).first() or {}
        bots = {int(key) for key in ((table.get('bot') or {}).get('seats') or {})}
        if not bots or seat in bots:
            return 0
        count = 0
        for entry in reversed(stack):
            if entry['seat'] not in bots:
                break
            count += 1
        if 0 < count < len(stack):
            mine = stack[-1 - count]
            if mine['seat'] == seat and mine['action'] in BOT_UNDO_THROUGH:
                return count
    except Exception:
        log.exception('falha ao olhar a pilha de desfazer da partida %s', game_id)
    return 0


def bot_end_of_turn(game):
    """BOT: o turno de alguem vai acabar: o bot que joga em seguida pode usar uma instantanea (so Bom e Hard)."""
    try:
        if not (game.table_state or {}).get('bot'):
            return
        from engine.bot import instant
        if instant.end_of_turn(game.id, game.active_player_seat, inner=True):
            # A partida carregada no inicio da acao nao pode regravar a mesa antiga
            game.refresh_from_db()
    except Exception:
        log.exception('falha no fim de turno dos bots da partida %s', game.id)


def bot_before_action(consumer, action, data):
    """BOT cerebro: antes de uma jogada de humano numa partida com bots. Guarda o retrato da mesa (para os
    gatilhos das permanentes dos bots) e de onde a carta sai (para a anulacao). None se nao ha o que olhar."""
    try:
        from engine.bot import instant, memory, runner
        if (action not in instant.HUMAN_WATCHED and action not in memory.ACTIONS) or consumer.seat is None or getattr(consumer, 'is_bot_actor', False):
            return None
        if str(consumer.game_id) in runner._no_bots:
            return None
        return instant.human_before(consumer.game_id, consumer.seat, action, data)
    except Exception:
        log.exception('falha antes da jogada "%s" na partida %s (bots)', action, consumer.game_id)
        return None


def bot_after_action(held, result):
    """BOT cerebro: depois da jogada do humano, por dentro dela (volta junto no desfazer): um bot pode anular
    a carta que ele conjurou, e os gatilhos das permanentes dos bots resolvem. Nunca desfaz a jogada."""
    if held is None:
        return
    try:
        from engine.bot import instant
        instant.human_after(held, result)
    except Exception:
        log.exception('falha depois de uma jogada na partida %s (bots)', held.get('game_id'))


def bot_close_action(held):
    """BOT cerebro: fecha o retrato aberto por bot_before_action (sempre, mesmo se a jogada falhou)."""
    if held is None:
        return
    try:
        from engine.bot import instant
        instant.human_close(held)
    except Exception:
        log.exception('falha ao fechar o retrato da partida %s (bots)', held.get('game_id'))


def bot_forget_undone(game_id, since):
    """BOT cerebro: o desfazer voltou a mesa; as linhas dos bots escritas de la para ca saem do feed da tela
    (a pendencia "para voce aplicar" de uma jogada desfeita nao pode ficar). No registro geral elas ficam."""
    if since is None:
        return
    from game.models import GameAction
    from game.gente import undone   # GENTE: e as jogadas das pessoas
    for row in GameAction.objects.filter(undone(), game_id=game_id, timestamp__gte=since):
        if not row.data.get('control'):
            row.data['undone'] = True
            row.save(update_fields=['data'])


def bot_kick(game_id):
    """BOT: acorda o bot da partida (se houver) depois de uma conexao ou de uma jogada."""
    try:
        from engine.bot import runner
        runner.kick(game_id)
    except Exception:
        log.exception('falha ao acordar o bot da partida %s', game_id)


class AutopayAbort(Exception):
    """AUTOPAY: uma das jogadas do pagamento falhou; tudo o que ja tinha sido feito e desfeito."""


def autopay_apply_taps(step, plan, seat):
    """AUTOPAY: executa as fontes de um plano (plan['taps']) pelas acoes de sempre da mesa.

    step(nome, dados) roda uma acao e levanta AutopayAbort se ela falhar. Cada linha do plano diz o
    que a fonte pede alem de virar: `no_tap` (nao vira), `after` ('sacrifice' vai para o cemiterio,
    'exile' para o exilio), `gain` (vida ganha). Quem monta o plano sem steps=True so recebe viradas.
    """
    for tap in plan['taps']:
        if not tap.get('no_tap'):
            if step('tap_card', {'object_id': tap['id']}).get('is_tapped') is not True:
                raise AutopayAbort('tap_card')
    if plan['life_loss']:
        step('change_life', {'target_seat': seat, 'delta': -plan['life_loss']})
    if plan.get('life_gain'):
        step('change_life', {'target_seat': seat, 'delta': plan['life_gain']})
    for tap in plan['taps']:
        if tap.get('after') in ('sacrifice', 'exile'):
            step('move_card', {'object_id': tap['id'], 'zone': 'graveyard' if tap['after'] == 'sacrifice' else 'exile'})


def autopay_state(game, table, players):
    """AUTOPAY: o que o assistente acrescenta ao estado que vai para a mesa."""
    from accounts.models import PlayerProfile
    from engine import assist
    from engine.assist.plan import clean_pool
    saved = dict(PlayerProfile.objects.filter(
        id__in=[player['player_id'] for player in players]).values_list('id', 'assist'))
    seats, pools = {}, {}
    from engine.assist import board
    bots = {seat for seat, item in board.flags(game.id).items() if item.get('bot')}
    for player in players:
        seat = str(player['seat_position'])
        seats[seat] = assist.clean_assist(saved.get(uuid.UUID(player['player_id'])), bots and player['seat_position'] not in bots)
        pools[seat] = clean_pool(_as_dict(_as_dict(table.get('mana')).get(seat)))
    return {
        'assist': {'modules': assist.public_modules(), 'seats': seats},
        'mana_pool': pools,
    }


# ---------------------------------------------------------------- ASSISTENTES
# ASSISTENTES: os outros tres modulos do Assistente de Jogo, no mesmo padrao do Auto-Pay (opcao
# por jogador no perfil, nada muda sem o jogador confirmar, o servidor refaz e confere tudo).
# A leitura das cartas mora em engine/assist (abilities, triggers, counters, effects; board.py le
# a partida); aqui ficam so as acoes da mesa:
#   ability_list / ability_preview   o que a carta oferece e a previa de uma ativacao; nao mudam nada
#   ability_confirm    paga o custo de uma vez, aplica os efeitos simples que o jogador marcou e registra
#   reminder_done      fecha um lembrete de gatilho (feito ou ignorado); nao muda a mesa
#   reminder_apply     aplica o efeito simples de um lembrete (comprar, vida, marcador...)
#   effect_open        abre o lembrete de uma linha da carta pelo menu, mesmo que a mesa nao tenha visto o acontecimento
#   reminder_targets   as cartas que podem ser o alvo dos efeitos de um lembrete; nao muda nada
#   counter_list / counter_apply     sugestoes de marcador da carta, e a que o jogador confirmou
#   proliferate        mais um marcador de cada tipo no que o jogador marcou
# Os lembretes moram em Game.table_state: assist_rem {assento: [lembrete]} e assist_done
# {assento: [ids fechados]}. Cada assento so recebe os seus (state_for_seat).
ASSISTENTES_MODULE = {
    'ability_list': 'abilities', 'ability_preview': 'abilities', 'ability_confirm': 'abilities',
    'effect_open': 'triggers', 'reminder_done': None, 'reminder_apply': None, 'reminder_targets': None,
    'counter_list': 'counters', 'counter_apply': 'counters', 'proliferate': 'counters',
}
ASSISTENTES_ACTIONS = frozenset(ASSISTENTES_MODULE)
ASSISTENTES_UNDO = {
    'ability_confirm': 'ativar habilidade', 'reminder_apply': 'aplicar lembrete',
    'counter_apply': 'marcadores (assistente)', 'proliferate': 'proliferar',
}
GAME_ACTIONS = GAME_ACTIONS | ASSISTENTES_ACTIONS
UNDOABLE.update(ASSISTENTES_UNDO)
# Cada confirmacao do assistente e uma entrada do desfazer, nunca junta com a anterior
AUTOPAY_UNDO_ALONE = AUTOPAY_UNDO_ALONE | frozenset(ASSISTENTES_UNDO)
# PEDIDOS: pedir algo na carta do outro (realtime/pedidos.py). So quem controla a carta aplica
from . import pedidos   # noqa: E402
GAME_ACTIONS = GAME_ACTIONS | frozenset(pedidos.ACTIONS)
UNDOABLE.update(pedidos.UNDO)
AUTOPAY_UNDO_ALONE = AUTOPAY_UNDO_ALONE | frozenset(pedidos.UNDO)
# CONTRA: o efeito da carta de quem joga aplicado no que e do bot (realtime/contra.py)
from . import contra   # noqa: E402
GAME_ACTIONS = GAME_ACTIONS | frozenset(contra.ACTIONS)
UNDOABLE.update(contra.UNDO)
AUTOPAY_UNDO_ALONE = AUTOPAY_UNDO_ALONE | frozenset(contra.UNDO)
# ALTERAR: poder, habilidades, tipo, marcadores, copia e Saga mudados a mao (realtime/alterar.py)
from . import alterar   # noqa: E402
GAME_ACTIONS = GAME_ACTIONS | frozenset(alterar.ACTIONS)
UNDOABLE.update(alterar.UNDO)
AUTOPAY_UNDO_ALONE = AUTOPAY_UNDO_ALONE | (frozenset(alterar.UNDO) - {'card_damage', 'card_counters'})
# DUELO: o ataque entre pessoas: bloqueio, a conta que os dois confirmam e as marcas (game/duelo.py)
from game import duelo   # noqa: E402
GAME_ACTIONS = GAME_ACTIONS | frozenset(duelo.ACTIONS)
UNDOABLE.update(duelo.UNDO)
AUTOPAY_UNDO_ALONE = AUTOPAY_UNDO_ALONE | (frozenset(duelo.UNDO) - {'duel_goad'})
# MESA: fase, turnos, exilio com prazo, topo da biblioteca, emblemas, masmorra, votacao... (realtime/mesa.py e exilio.py)
from . import mesa   # noqa: E402
GAME_ACTIONS = GAME_ACTIONS | mesa.ACTIONS
UNDOABLE.update(mesa.UNDO)
AUTOPAY_UNDO_ALONE = AUTOPAY_UNDO_ALONE | frozenset(mesa.UNDO)
# FACIL: pagar com um toque e o aviso de terreno (realtime/facil.py)
from . import facil   # noqa: E402
GAME_ACTIONS = GAME_ACTIONS | frozenset(facil.ACTIONS)
UNDOABLE.update(facil.UNDO)
AUTOPAY_UNDO_ALONE = AUTOPAY_UNDO_ALONE | frozenset(facil.ACTIONS)
ASSISTENTES_STALE = 'A mesa mudou depois da prévia. Confira de novo.'
_REMINDER_ID_RE = re.compile(r'[0-9a-f]{12}')


def assistentes_state(game, table, objects, cards, seat_of):
    """ASSISTENTES: o que os tres modulos acrescentam ao estado (nada, se ninguem ligou nenhum)."""
    from engine.assist import board
    try:
        seat_flags = board.flags(game.id)
        if not board.any_on(seat_flags):   # ALTERAR: dano marcado a mao aparece mesmo sem assistente
            marked = board.shown_end_of_turn(table, game.turn_number, objects, cards)
            return {'assist_eot': marked} if marked else {}
        return {
            'assist_hints': contra.hints(objects, cards, seat_of, seat_flags, board.hints(objects, cards, seat_of, seat_flags)),
            'assist_eot': board.shown_end_of_turn(table, game.turn_number, objects, cards),
            # de todos os assentos aqui; state_for_seat deixa em cada copia so os de quem recebe
            'assist_rem': {
                str(seat): contra.mark(board.shown_reminders(table, seat, game.turn_number), seat_flags)
                for seat, item in seat_flags.items() if item.get('triggers') or item.get('counters')
            },
        }
    except Exception:
        log.exception('assistentes: falha ao montar o estado da partida %s', game.id)
        return {}


def assistentes_for_seat(state, seat):
    """ASSISTENTES: lembrete e privado. Cada jogador recebe so os seus; quem assiste, nenhum."""
    if 'assist_rem' not in state:
        return state
    everyone = _as_dict(state.get('assist_rem'))
    return {**state, 'assist_rem': list(everyone.get(str(seat)) or []) if seat is not None else []}


def assistentes_after_undo(game, current):
    """ASSISTENTES: o desfazer devolve a mesa, mas lembrete que o jogador ja fechou continua fechado."""
    from engine.assist import board
    table = dict(game.table_state or {})
    if board.keep_closed(table, current):
        game.table_state = table
        game.save(update_fields=['table_state'])


def bonus_state(game, table, objects, cards, seat_of, players):
    """BONUS: poder e resistencia de agora das criaturas do campo (engine/stats.py, a mesma conta do combate do bot)
    e a escolha de tipo ou cor que o texto de um hino espera. Nenhuma consulta ao banco: tudo ja foi lido."""
    from engine.bot.view import field_stats
    try:
        return field_stats(game, table, objects, cards, seat_of, players)
    except Exception:
        log.exception('bonus: falha ao calcular o poder das criaturas da partida %s', game.id)
        return {}


def bonus_perm(game_id, object_id):
    from engine.bot.view import read_table
    from game.models import Game
    perm = read_table(Game.objects.get(id=game_id)).perm(object_id)
    return perm if perm is not None and perm.is_creature else None


def bonus_deaths(assist, pt):
    """BONUS: "dano letal" do assistente com a resistencia de agora (anexos e hinos), nao so com a impressa."""
    marked = assist.get('assist_eot')
    for key, entry in (marked or {}).items():
        now = pt.get(key)
        if now and 't' in now and entry.get('dmg'):
            entry.pop('dead', None)
            if not now.get('un') and entry['dmg'] >= now['t']:
                entry['dead'] = True
    return assist


@database_sync_to_async
def resolve_player_id(scope):
    """Identifica o jogador pela sessao (cookie), nunca so pela URL.

    O jogador e o perfil escolhido nesta sessao; o que vier na URL e ignorado.
    Retorna (player_id ou None, tab_id ou None).
    """
    query = parse_qs(scope.get('query_string', b'').decode('utf-8', 'ignore'))
    tab_id = (query.get('tab') or [None])[0]

    session = scope.get('session')
    if session is None:
        return None, tab_id

    current = session.get('player_id')
    return (str(current) if current else None), tab_id


def state_for_seat(state, seat):
    """Copia do estado em que cada jogador so recebe as cartas da propria mao.

    Das maos alheias vai apenas um marcador por carta (id e dono), o bastante
    para a mesa mostrar a quantidade.
    """
    zones_data = {}
    for zone_seat, zones in state['zones_data'].items():
        if any(card.get('is_face_down') for card in zones['battlefield']):
            zones = {**zones, 'battlefield': [
                mask_face_down(card) if card.get('is_face_down') and (
                    seat is None or str(seat) not in (str(card.get('controller_seat')), str(card.get('owner_seat')))
                ) else card
                for card in zones['battlefield']
            ]}
        if seat is not None and str(zone_seat) == str(seat):
            zones_data[zone_seat] = zones
            continue
        hidden_hand = [{
            'id': card['id'],
            'hidden': True,
            'card_id': None,
            'name': '',
            'full_name': '',
            'type_line': '',
            'mana_cost': '',
            'oracle_text': '',
            'power': None,
            'toughness': None,
            'image_small': '',
            'image_normal': '',
            'is_tapped': False,
            'counters': {},
            'is_commander': False,
            'zone': 'hand',
            'battlefield_row': 'other',
            'owner_seat': card.get('owner_seat'),
            'controller_seat': card.get('controller_seat'),
            'is_token': False,
            'is_double_faced': False,
            'is_transformed': False,
            'layout': 'normal',
            'back_face': None,
            'front_face': None,
        } for card in zones['hand']]
        zones_data[zone_seat] = {**zones, 'hand': hidden_hand}
    return assistentes_for_seat(mesa.for_seat({**state, 'zones_data': zones_data}, seat), seat)   # ASSISTENTES: lembretes so de quem recebe


# Sala de espera: quem esta com a pagina aberta. Uma queda de conexao (trocar de aba no
# celular, rede ruim, reinicio do servidor) NAO tira ninguem da mesa na hora: o lugar fica
# guardado por LOBBY_GRACE_SECONDS e a pagina reconecta sozinha. A mesa nunca e apagada
# por ficar vazia aqui; a limpeza das mesas velhas fica na lista de mesas.
LOBBY_GRACE_SECONDS = 300
_lobby_online = {}      # (mesa, jogador) -> conexoes abertas
_lobby_last_seen = {}   # (mesa, jogador) -> quando a ultima conexao caiu
_lobby_sweeps = {}      # mesa -> tarefa que confere os ausentes


def _lobby_key(lobby_id, player_id):
    return str(lobby_id), str(player_id)


class LobbyConsumer(AsyncJsonWebsocketConsumer):
    """Consumer para sala de espera com sincronização em tempo real"""

    async def connect(self):
        self.lobby_id = self.scope['url_route']['kwargs']['lobby_id']
        self.group_name = f'lobby_{self.lobby_id}'
        self.player_id = None
        self.player_nickname = None
        self.tab_id = None
        self.counted = False

        self.player_id, self.tab_id = await resolve_player_id(self.scope)

        seat = None
        if self.player_id:
            self.player_nickname = await self.get_player_nickname()
            key = _lobby_key(self.lobby_id, self.player_id)
            _lobby_online[key] = _lobby_online.get(key, 0) + 1
            _lobby_last_seen.pop(key, None)
            self.counted = True
            # Quem voltou depois de perder o lugar senta de novo, se ainda couber
            seat = await self.ensure_seat()

        await self.channel_layer.group_add(self.group_name, self.channel_name)
        await self.accept()

        if seat == 'closed':
            await self.send_json({'type': 'lobby_closed', 'message': 'Essa mesa foi fechada.'})
            return
        if seat == 'full':
            await self.send_json({'type': 'error', 'message': 'A mesa encheu enquanto você estava fora.'})

        await self.send_lobby_state()
        await self.broadcast_lobby_state()
        self._schedule_sweep()

    async def disconnect(self, close_code):
        if self.player_id and getattr(self, 'counted', False):
            key = _lobby_key(self.lobby_id, self.player_id)
            remaining = _lobby_online.get(key, 1) - 1
            if remaining > 0:
                _lobby_online[key] = remaining
            else:
                _lobby_online.pop(key, None)
                _lobby_last_seen[key] = time.time()
                self._schedule_sweep()

        await self.channel_layer.group_discard(self.group_name, self.channel_name)
        # Os outros veem que este jogador ficou sem conexao
        await self.broadcast_lobby_state()

    def _schedule_sweep(self):
        lobby_id = str(self.lobby_id)
        task = _lobby_sweeps.get(lobby_id)
        if task and not task.done():
            return
        _lobby_sweeps[lobby_id] = asyncio.ensure_future(self._sweep_later(lobby_id, time.time()))

    async def _sweep_later(self, lobby_id, scheduled):
        """Passada a carencia, libera o lugar de quem continua sem conexao."""
        pending = False
        try:
            await asyncio.sleep(LOBBY_GRACE_SECONDS)
            removed, pending = await self.remove_absent(lobby_id, scheduled)
            if removed:
                await self.broadcast_lobby_state()
        except asyncio.CancelledError:
            raise
        except Exception as error:
            print(f"[WS Lobby] Erro ao conferir ausentes: {error}")
        finally:
            _lobby_sweeps.pop(lobby_id, None)
        if pending:
            self._schedule_sweep()

    @database_sync_to_async
    def remove_absent(self, lobby_id, scheduled):
        """(lugares liberados, ainda ha ausente dentro da carencia)."""
        from lobby import bots
        from lobby.models import Lobby, LobbyPlayer
        now = time.time()
        removed, pending = 0, False
        for seat in LobbyPlayer.objects.filter(lobby_id=lobby_id, lobby__status='waiting', reserved=False, player__is_bot=False):   # NOITE: lugar guardado espera
            key = _lobby_key(lobby_id, seat.player_id)
            if _lobby_online.get(key, 0) > 0:
                continue
            if now - _lobby_last_seen.get(key, scheduled) >= LOBBY_GRACE_SECONDS - 2:
                seat.delete()
                _lobby_last_seen.pop(key, None)
                removed += 1
            else:
                pending = True
        if removed:
            room = Lobby.objects.filter(id=lobby_id).first()
            if room is not None:
                bots.tidy(room)       # SALA: so sobraram bots
        return removed, pending

    @database_sync_to_async
    def ensure_seat(self):
        """Garante o lugar do jogador na mesa: 'ok', 'full', 'started' ou 'closed'."""
        from lobby import bots
        from lobby.models import Lobby, LobbyPlayer
        lobby = Lobby.objects.filter(id=self.lobby_id).first()
        if lobby is None:
            return 'closed'
        if LobbyPlayer.objects.filter(lobby=lobby, player_id=self.player_id).exists():
            return 'ok'
        if lobby.status != 'waiting':
            return 'started'
        if not bots.make_room(lobby):       # SALA: bot cede o lugar para quem chega
            return 'full'
        taken = set(lobby.players.values_list('seat_position', flat=True))
        seat = 0
        while seat in taken:
            seat += 1
        LobbyPlayer.objects.create(lobby=lobby, player_id=self.player_id, seat_position=seat)
        return 'ok'

    @database_sync_to_async
    def get_player_nickname(self):
        from accounts.models import PlayerProfile
        try:
            player = PlayerProfile.objects.get(id=self.player_id)
            return player.nickname
        except:
            return None

    @database_sync_to_async
    def get_lobby_state(self):
        from lobby.models import Lobby
        from lobby.state import build_lobby_state
        try:
            state = build_lobby_state(Lobby.objects.get(id=self.lobby_id))
        except Lobby.DoesNotExist:
            return None
        for seated in state['players']:
            seated['online'] = seated['is_bot'] or _lobby_online.get(_lobby_key(self.lobby_id, seated['id']), 0) > 0
        return state

    def _my_seat(self):
        """Lugar do jogador nesta mesa (senta de novo se a queda tirou), ou (None, motivo)."""
        from lobby import bots
        from lobby.models import Lobby, LobbyPlayer
        lobby = Lobby.objects.filter(id=self.lobby_id).first()
        if lobby is None:
            return None, 'Essa mesa foi fechada. Volte para a lista e abra outra.'
        seat = LobbyPlayer.objects.filter(lobby=lobby, player_id=self.player_id).first()
        if seat:
            return seat, None
        if lobby.status != 'waiting':
            return None, 'A partida desta mesa já começou.'
        if not bots.make_room(lobby):       # SALA: bot cede o lugar para quem chega
            return None, 'A mesa está cheia.'
        taken = set(lobby.players.values_list('seat_position', flat=True))
        position = 0
        while position in taken:
            position += 1
        return LobbyPlayer.objects.create(lobby=lobby, player_id=self.player_id, seat_position=position), None

    @database_sync_to_async
    def do_select_deck(self, player_id, deck_id):
        from decks.models import Deck
        try:
            seat, problem = self._my_seat()
            if seat is None:
                return {'success': False, 'error': problem}
            deck = Deck.playable().filter(id=deck_id).first()
            if deck is None:
                return {'success': False, 'error': 'Esse deck não está mais disponível. Escolha outro.'}
            seat.deck = deck
            seat.is_ready = False  # trocar de deck tira o "pronto"
            seat.save()
            return {'success': True, 'deck_name': deck.name}
        except Exception as error:
            print(f"[WS select_deck] Error: {error}")
            return {'success': False, 'error': 'Não foi possível escolher o deck. Recarregue a página e tente de novo.'}

    @database_sync_to_async
    def do_toggle_ready(self, player_id):
        try:
            seat, problem = self._my_seat()
            if seat is None:
                return {'success': False, 'error': problem}
            if not seat.deck:
                return {'success': False, 'error': 'Escolha um deck primeiro.'}
            seat.is_ready = not seat.is_ready
            seat.save()
            return {'success': True, 'is_ready': seat.is_ready}
        except Exception as error:
            print(f"[WS toggle_ready] Error: {error}")
            return {'success': False, 'error': 'Não foi possível marcar como pronto. Recarregue a página e tente de novo.'}

    @database_sync_to_async
    def do_start_game(self):
        from lobby.start import start_game
        try:
            return start_game(self.lobby_id)
        except Exception:
            import traceback
            traceback.print_exc()
            return {'success': False, 'error': 'Não foi possível iniciar a partida. Tente de novo em instantes.'}

    async def receive_json(self, content):
        action = content.get('action')
        # O jogador e sempre o da sessao desta conexao
        player_id = self.player_id

        # Debug
        print(f"[WS Lobby] Action: {action}, Player ID: {player_id}, Self Player ID: {self.player_id}")

        if action == 'chat':
            await self.channel_layer.group_send(
                self.group_name,
                {
                    'type': 'chat_message',
                    'message': str(content.get('message', ''))[:500],
                    'sender': self.player_nickname or 'Visitante',
                    'sender_id': self.player_id,
                }
            )

        elif action == 'select_deck':
            deck_id = content.get('deck_id')
            if player_id and deck_id:
                result = await self.do_select_deck(player_id, deck_id)
                if result['success']:
                    await self.broadcast_lobby_state()
                else:
                    await self.send_json({'type': 'error', 'message': result.get('error')})

        elif action == 'toggle_ready':
            if player_id:
                result = await self.do_toggle_ready(player_id)
                if result['success']:
                    await self.broadcast_lobby_state()
                else:
                    await self.send_json({'type': 'error', 'message': result.get('error')})

        elif action == 'start_game':
            result = await self.do_start_game()
            if result['success']:
                await self.channel_layer.group_send(
                    self.group_name,
                    {
                        'type': 'game_starting',
                        'game_id': result['game_id']
                    }
                )
            else:
                await self.send_json({'type': 'error', 'message': result.get('error')})

        elif action == 'get_state':
            await self.send_lobby_state()

    async def send_lobby_state(self):
        state = await self.get_lobby_state()
        if state:
            await self.send_json({
                'type': 'lobby_state',
                'data': state
            })

    async def broadcast_lobby_state(self):
        state = await self.get_lobby_state()
        if state:
            print(f"[WS broadcast] Broadcasting to group {self.group_name}")
            print(f"[WS broadcast] Players: {[(p['nickname'], p['is_ready']) for p in state['players']]}")
            await self.channel_layer.group_send(
                self.group_name,
                {
                    'type': 'lobby_update',
                    'data': state
                }
            )

    async def chat_message(self, event):
        await self.send_json({
            'type': 'chat',
            'message': event['message'],
            'sender': event['sender'],
            'sender_id': event.get('sender_id'),
        })

    async def lobby_update(self, event):
        print(f"[WS lobby_update] Sending update to player {self.player_nickname} (id={self.player_id})")
        await self.send_json({
            'type': 'lobby_state',
            'data': event['data']
        })

    async def game_starting(self, event):
        await self.send_json({
            'type': 'game_starting',
            'game_id': event['game_id']
        })


class GameConsumer(AsyncJsonWebsocketConsumer):
    """Consumer principal do jogo com sincronização em tempo real"""

    seat = None
    rtt = None            # latencia medida pelo batimento, em ms
    heartbeat = False     # a pagina desta conexao responde ao batimento (a anterior nao respondia)
    last_seen = 0.0
    _joined = False
    _present = False
    watcher = None        # PENDENCIAS: {'id', 'name'} quando a conexao e de quem so assiste
    quiet = None          # PENDENCIAS: (reacoes desligadas, voz desligada) ditas por esta conexao

    async def connect(self):
        self.game_id = self.scope['url_route']['kwargs']['game_id']
        self.group_name = f'game_{self.game_id}'
        self.player_id = None
        self.tab_id = None
        self.last_seen = time.monotonic()

        self.player_id, self.tab_id = await resolve_player_id(self.scope)

        # So entra quem esta sentado nesta partida. Quem nao esta recebe o motivo e a
        # pagina para de tentar (sessao vencida deixava a mesa reconectando para sempre).
        session = self.scope.get('session')
        allowed = session is not None and await database_sync_to_async(lambda: bool(session.get('table_access')))()
        player_info = await self.get_player_info() if allowed else None
        # PENDENCIAS: com o acesso da mesa e um perfil, quem nao esta sentado assiste
        if allowed and not player_info:
            self.watcher = await self.get_watcher()
        if not player_info and not self.watcher:
            code = await self.refusal_code()
            await self.accept()
            await self.send_json({'type': 'fatal', 'code': code, 'message': FATAL_MESSAGES[code]})
            await self.close(code=FATAL_CLOSE_CODES[code])
            return
        self.seat = player_info['seat'] if player_info else None   # PENDENCIAS: None = assistindo

        await self.channel_layer.group_add(self.group_name, self.channel_name)
        await self.accept()
        self._joined = True

        key = str(self.game_id)
        _game_seen_at.setdefault(key, time.monotonic())
        _game_conns.setdefault(key, set()).add(self)
        if key not in _game_tickers:
            _game_tickers[key] = asyncio.ensure_future(_game_tick(key))

        # Enviar estado inicial
        await self.send_game_state()
        bot_kick(self.game_id)   # BOT: se for a vez de um bot (ou o servico reiniciou), ele segue

        # Avisa a mesa de que este jogador esta com a pagina aberta
        if not self.watcher:   # PENDENCIAS: quem assiste nao ocupa assento na presenca
            presence_join(self.game_id, self.seat)
        self._present = True
        await self.broadcast_presence()

    # PENDENCIAS: perfil de quem vai assistir (ativo, com a partida existindo)
    @database_sync_to_async
    def get_watcher(self):
        from game.models import Game
        from accounts.models import PlayerProfile
        if not self.player_id:
            return None
        try:
            profile = PlayerProfile.objects.filter(id=self.player_id, active=True).first()
            if profile is None or not Game.objects.filter(id=self.game_id).exists():
                return None
            # PAGINAS: partida contra a maquina nao tem plateia: so quem joga nela conecta
            if Game.objects.filter(id=self.game_id, kind='solo').exists():
                return None
        except Exception:
            return None
        return {'id': str(profile.id), 'name': profile.nickname}

    @database_sync_to_async
    def refusal_code(self):
        from game.models import Game
        session = self.scope.get('session')
        if session is None or not session.get('table_access') or not self.player_id:
            return 'auth'
        try:
            exists = Game.objects.filter(id=self.game_id).exists()
        except Exception:
            exists = False
        return 'not_player' if exists else 'not_found'

    def _leave(self):
        """Tira esta conexao da mesa. Devolve True se ela ainda contava como presente."""
        key = str(self.game_id)
        conns = _game_conns.get(key)
        if conns is not None:
            conns.discard(self)
            if not conns:
                _game_conns.pop(key, None)
        if not self._present:
            return False
        self._present = False
        if self.watcher:   # PENDENCIAS: nao ha assento a liberar, mas a mesa e avisada
            return True
        presence_leave(self.game_id, self.seat)
        quiet = seat_quiet(self.game_id, self.seat)   # PENDENCIAS: saiu uma aba; vale o que as outras disseram
        if quiet is not None:
            presence_update(self.game_id, self.seat, {'emotes_off': quiet[0], 'voice_off': quiet[1]})
        return True

    # PENDENCIAS: guarda o que ESTA conexao silenciou e devolve o recado com o valor do assento
    def quiet_of_seat(self, payload):
        if not isinstance(payload, dict) or not ('emotes_off' in payload or 'voice_off' in payload):
            return payload
        mine = self.quiet or (False, False)
        self.quiet = (bool(payload['emotes_off']) if 'emotes_off' in payload else mine[0],
                      bool(payload['voice_off']) if 'voice_off' in payload else mine[1])
        seat = seat_quiet(self.game_id, self.seat) or self.quiet
        return {**payload, 'emotes_off': seat[0], 'voice_off': seat[1]}

    async def disconnect(self, close_code):
        if not self._joined:
            return
        self._joined = False
        await self.channel_layer.group_discard(self.group_name, self.channel_name)
        if self._leave():
            await self.broadcast_presence()

    async def drop_dead(self):
        """Conexao muda (a rede sumiu sem fechar nada): sai da mesa ja e o canal e fechado."""
        log.info('conexao muda na partida %s, assento %s: derrubada', self.game_id, self.seat)
        try:
            await self.channel_layer.group_discard(self.group_name, self.channel_name)
            if self._leave():
                await self.broadcast_presence()
            await self.close(code=4408)
        except Exception:
            log.exception('falha ao derrubar conexao muda da partida %s', self.game_id)

    async def broadcast_presence(self, only_if_changed=False):
        key = str(self.game_id)
        seats = presence_snapshot(self.game_id)
        signature = presence_signature(seats)
        watchers = watchers_snapshot(self.game_id)   # PENDENCIAS
        signature = (signature, tuple(watchers))
        if only_if_changed and _presence_sent.get(key) == signature:
            return
        _presence_sent[key] = signature
        await self.channel_layer.group_send(
            self.group_name,
            {
                'type': 'presence_message',
                'seats': seats,
                # Ha quanto tempo esta mesa tem alguem conectado neste processo: assento que
                # nao aparece em `seats` esta fora desde entao
                'up': int(time.monotonic() - _game_seen_at.get(key, time.monotonic())),
                'pass_after': ABSENT_PASS_SECONDS,
                'watchers': watchers,   # PENDENCIAS: quem esta assistindo
            }
        )

    async def presence_message(self, event):
        await self.send_json({
            'type': 'presence', 'seats': event['seats'],
            'up': event.get('up', 0), 'pass_after': event.get('pass_after', ABSENT_PASS_SECONDS),
            'watchers': event.get('watchers', []),   # PENDENCIAS
        })

    @database_sync_to_async
    def get_game_state(self):
        from game.models import Game, GamePlayer, GameObject, GameAction, CommanderDamage
        try:
            rev = _rev[0]
            game = Game.objects.get(id=self.game_id)
            if (game.table_state or {}).get('hideaway'):   # HIDEAWAY: a fonte pode ter saido por qualquer caminho
                from game import hideaway
                hideaway.settle(game)
                game.refresh_from_db(fields=['table_state'])
            players = []
            zones_data = {}
            seat_of = {}

            for gp in game.players.select_related('player', 'deck__commander').all():
                seat_of[gp.id] = gp.seat_position
                players.append({
                    'id': str(gp.id),
                    'player_id': str(gp.player.id),
                    'nickname': gp.player.nickname,
                    'photo_url': gp.player.photo_url,
                    'avatar_color': gp.player.avatar_color or '#c9a24b',
                    'seat_position': gp.seat_position,
                    'life': gp.life,
                    'poison_counters': gp.poison_counters,
                    'counters': {color: int((gp.counters or {}).get(color) or 0) for color in PLAYER_COUNTER_COLORS},
                    'is_alive': gp.is_alive,
                    'has_won': gp.has_won,
                    'commander_name': gp.deck.commander.name if gp.deck and gp.deck.commander else None
                })
                zones_data[gp.seat_position] = {
                    'hand': [],
                    'battlefield': [],
                    'graveyard': [],
                    'exile': [],
                    'command': [],
                    'library_count': 0
                }

            field_ids = {}
            commanders = []
            # Organizar objetos por zona
            # A biblioteca so entra na contagem: as cartas dela (a maior parte da partida) nao sao carregadas
            for counted in GameObject.objects.filter(game=game, zone='library').values('controller__seat_position').annotate(total=Count('id')):
                if counted['controller__seat_position'] in zones_data:
                    zones_data[counted['controller__seat_position']]['library_count'] = counted['total']
            # Quem sao os comandantes e publico, esteja a carta onde estiver
            for obj in GameObject.objects.filter(game=game, is_commander=True, is_token=False).select_related('card', 'owner'):
                if obj.card:
                    commanders.append({
                        'id': str(obj.id),
                        'name': obj.card.name,
                        'image_small': obj.card.image_small or '',
                        'owner_seat': obj.owner.seat_position,
                    })
            # Dono e controlador saem do mapa de assentos e a carta do cache: uma consulta so
            objects = list(GameObject.objects.filter(game=game).exclude(zone='library'))
            cards = cached_cards(obj.card_id for obj in objects)
            altered = alterar.effects_now(game, game.table_state or {}, objects)   # ALTERAR
            for obj in objects:
                seat = seat_of.get(obj.controller_id)
                if seat is None:
                    continue
                owner_seat = seat_of.get(obj.owner_id, seat)
                if obj.zone == 'library':
                    zones_data[seat]['library_count'] += 1
                elif obj.zone in zones_data[seat]:
                    # Handle tokens vs regular cards
                    if obj.is_token and not obj.card_id:
                        obj_data = {
                            'id': str(obj.id),
                            'card_id': None,
                            'name': obj.token_name,
                            'type_line': obj.token_type or '',
                            'mana_cost': '',
                            'oracle_text': obj.token_abilities or '',
                            'power': obj.token_power,
                            'toughness': obj.token_toughness,
                            'image_small': '',
                            'image_normal': '',
                            'is_tapped': obj.is_tapped,
                            'counters': obj.counters or {},
                            'is_commander': False,
                            'zone': obj.zone,
                            'battlefield_row': obj.battlefield_row,
                            'owner_seat': owner_seat,
                            'controller_seat': seat,
                            'is_token': True,
                            'token_colors': obj.token_colors
                        }
                    else:
                        card = cards.get(obj.card_id)
                        is_dfc = card.is_double_faced() if card else False

                        # Se transformada e tem dados da face traseira, usar esses dados
                        if obj.is_transformed and is_dfc and card.back_face_name:
                            display_name = card.back_face_name
                            display_type = card.back_face_type_line or ''
                            display_mana = card.back_face_mana_cost or ''
                            display_oracle = card.back_face_oracle_text or ''
                            display_power = card.back_face_power
                            display_toughness = card.back_face_toughness
                            display_image_small = card.back_face_image_small or ''
                            display_image_normal = card.back_face_image_normal or ''
                        else:
                            display_name = card.name if card else 'Unknown'
                            display_type = (card.type_line or '') if card else ''
                            display_mana = (card.mana_cost or '') if card else ''
                            display_oracle = (card.oracle_text or '') if card else ''
                            display_power = card.power if card else None
                            display_toughness = card.toughness if card else None
                            display_image_small = (card.image_small or '') if card else ''
                            display_image_normal = (card.image_normal or '') if card else ''

                        obj_data = {
                            'id': str(obj.id),
                            'card_id': str(card.id) if card else None,
                            'name': display_name,
                            'full_name': card.name if card else 'Unknown',  # Nome completo (Frente // Verso)
                            'type_line': display_type,
                            'mana_cost': display_mana,
                            'oracle_text': display_oracle,
                            'power': display_power,
                            'toughness': display_toughness,
                            'image_small': display_image_small,
                            'image_normal': display_image_normal,
                            'is_tapped': obj.is_tapped,
                            'counters': obj.counters or {},
                            'is_commander': obj.is_commander,
                            'commander_cast_count': obj.commander_cast_count if obj.is_commander else 0,
                            'zone': obj.zone,
                            'battlefield_row': obj.battlefield_row,
                            'owner_seat': owner_seat,
                            'controller_seat': seat,
                            'is_token': False,
                            # DFC support
                            'is_double_faced': is_dfc,
                            'is_transformed': obj.is_transformed,
                            'layout': card.layout if card else 'normal',
                            # Dados da outra face (para UI de flip preview)
                            'back_face': {
                                'name': card.back_face_name,
                                'type_line': card.back_face_type_line,
                                'mana_cost': card.back_face_mana_cost,
                                'oracle_text': card.back_face_oracle_text,
                                'power': card.back_face_power,
                                'toughness': card.back_face_toughness,
                                'image_small': card.back_face_image_small,
                                'image_normal': card.back_face_image_normal,
                            } if is_dfc else None,
                            'front_face': {
                                'name': card.name.split(' // ')[0] if card and ' // ' in card.name else (card.name if card else ''),
                                'type_line': card.type_line,
                                'mana_cost': card.mana_cost,
                                'oracle_text': card.oracle_text,
                                'power': card.power,
                                'toughness': card.toughness,
                                'image_small': card.image_small,
                                'image_normal': card.image_normal,
                            } if is_dfc else None
                        }
                    obj_data['is_face_down'] = bool(obj.is_face_down and obj.zone == 'battlefield')   # PENDENCIAS: ficha tambem
                    alterar.dress(obj_data, altered)   # ALTERAR
                    if obj.is_token and obj.card_id:
                        # Ficha de copia: tem a carta inteira (imagem e texto), mas e ficha
                        obj_data['is_token'] = True
                        obj_data['is_copy'] = True
                    elif obj.is_token:
                        # PENDENCIAS: ficha oficial com arte. Para a tela e desenhada como a de copia
                        # (pela imagem), sem o selo de copia
                        art = token_art_of(game.table_state, obj.id)
                        if art:
                            obj_data.update(image_small=art['s'], image_normal=art['n'], is_copy=True, is_art_token=True)
                    if obj.is_face_down and obj.zone == 'exile':
                        # HIDEAWAY: o verso para todo mundo; a face so por `hideaway_peek`, para quem controla a fonte
                        obj_data = {**mask_face_down(obj_data), 'is_face_down': True}
                    zones_data[seat][obj.zone].append(obj_data)
                    if obj.zone == 'battlefield':
                        field_ids.setdefault(seat, set()).add(str(obj.id))

            # Anexos e anotacoes so valem enquanto as cartas estao no campo;
            # o que ficou para tras (carta saiu) e apagado de vez
            table_now = game.table_state or {}
            on_field = set().union(*field_ids.values()) if field_ids else set()
            saved_links = table_now.get('attach') or {}
            saved_notes = table_now.get('notes') or {}
            shown_field = on_field
            on_field = on_field | mesa.kept_ids(table_now)   # MESA: fora de fase, a carta nao perde anexo nem anotacao
            attachments = {child: host for child, host in saved_links.items() if child in on_field and host in on_field}
            notes = {card_id: text for card_id, text in saved_notes.items() if card_id in on_field}
            # AUTOPAY: a cor escolhida tambem so vale enquanto a carta esta no campo (ao voltar, escolhe-se de novo)
            saved_colors = _as_dict(table_now.get('mana_colors'))
            colors_gone = any(card_id not in on_field for card_id in saved_colors)
            stale = any(key not in on_field for name in ('pt_manual', 'pt_choice') for key in _as_dict(table_now.get(name)))   # BONUS
            if len(attachments) != len(saved_links) or len(notes) != len(saved_notes) or colors_gone or stale:
                def prune(table):
                    table['attach'] = {c: h for c, h in (table.get('attach') or {}).items() if c in on_field and h in on_field}
                    table['notes'] = {c: t for c, t in (table.get('notes') or {}).items() if c in on_field}
                    if table.get('mana_colors'):
                        table['mana_colors'] = {c: m for c, m in _as_dict(table['mana_colors']).items() if c in on_field}
                    for name in ('pt_manual', 'pt_choice'):   # BONUS
                        if table.get(name):
                            table[name] = {c: v for c, v in _as_dict(table[name]).items() if c in on_field}
                update_table(game.id, prune)
            on_field = shown_field
            attachments = {c: h for c, h in attachments.items() if c in on_field and h in on_field}
            # PENDENCIAS: arte de ficha que ja nao existe sai do que e guardado
            saved_art = table_now.get('token_art') or {}
            if saved_art:
                alive = {str(obj.id) for obj in objects if obj.is_token}
                if any(key not in alive for key in saved_art):
                    update_table(game.id, lambda table: table.update(
                        token_art={k: v for k, v in (table.get('token_art') or {}).items() if k in alive}))

            pt = bonus_state(game, table_now, objects, cards, seat_of, players)   # BONUS

            # Ações recentes
            recent_actions = []
            for action in GameAction.objects.filter(game=game).order_by('-timestamp')[:50]:
                recent_actions.append({
                    'id': str(action.id),
                    'action_type': action.action_type,
                    'display_text': action.display_text,
                    'turn_number': action.turn_number,
                    'phase': action.phase,
                    'timestamp': action.timestamp.isoformat()
                })
            # BOT: na partida contra a maquina o registro nao repete as acoes mecanicas do bot (virar, mover...)
            recent_actions = bot_recent_actions(game, table_now, recent_actions)

            # Commander damage
            cmd_damage = {}
            for cd in CommanderDamage.objects.filter(game=game):
                key = f"{cd.target_player.seat_position}_{cd.source_player.seat_position}"
                cmd_damage[key] = cd.damage

            # Encontrar jogador ativo
            active_player = None
            for p in players:
                if p['seat_position'] == game.active_player_seat:
                    active_player = p['nickname']
                    break

            return {
                'rev': rev,
                'game_id': str(game.id),
                'status': game.status,
                'turn_number': game.turn_number,
                'current_phase': game.current_phase,
                'phase_display': game.get_current_phase_display(),
                'active_player_seat': game.active_player_seat,
                'active_player_name': active_player,
                'players': players,
                'zones_data': zones_data,
                'recent_actions': recent_actions,
                'cmd_damage': cmd_damage,
                'commanders': commanders,
                # Dano de comandante por alvo e por comandante, e quem tem cada titulo da mesa
                'commander_damage': (game.table_state or {}).get('cmd_damage') or {},
                'titles': (game.table_state or {}).get('titles') or {},
                'attachments': attachments,
                'notes': notes,
                'daynight': table_now.get('daynight'),
                **start_state(game, table_now),  # SORTEIO
                # Quem pode desfazer agora (so o autor da ultima jogada da mesa) e o que seria desfeito
                'undo': None if undo_expired(game) else undo_info(game.id),   # REPLAY: prazo do golpe final
                # Relogio: inicio da partida, inicio do turno e tempo somado de cada jogador
                'clock': {
                    'now': time.time(),
                    'started': game.created_at.timestamp() if game.created_at else None,
                    'finished': game.finished_at.timestamp() if game.finished_at else None,
                    'turn_started': ((game.table_state or {}).get('clock') or {}).get('turn_started'),
                    'totals': ((game.table_state or {}).get('clock') or {}).get('totals') or {},
                },
                # So as pilhas cujas cartas continuam no campo daquele jogador
                'stacks': {
                    str(seat): clean_stacks(((game.table_state or {}).get('stacks') or {}).get(str(seat)), field_ids.get(seat, set()))
                    for seat in zones_data
                },
                **conforto_state(game, table_now, on_field, players),  # CONFORTO
                **autopay_state(game, table_now, players),  # AUTOPAY
                **bonus_deaths(assistentes_state(game, table_now, objects, cards, seat_of), pt),  # ASSISTENTES, BONUS
                'pt': pt,  # BONUS
                **alterar.state(game, table_now, objects, altered, zones_data),  # ALTERAR
                **pedidos.state(game, table_now, players, objects, cards, seat_of, on_field),  # PEDIDOS
                **bot_public_state(game, table_now, players),  # BOT
                **limited_state(game, table_now, seat_of),  # MESA-LIMITADA
                **spells_state(table_now, objects, cards, seat_of),  # MAGICA
                **hideaway_state(game, table_now, objects),  # HIDEAWAY
                **people_state(game, table_now, players),  # GENTE
                **duelo.table_state(game, table_now, players),  # DUELO
                **mesa.state(game, table_now, players, objects, cards, seat_of, on_field),  # MESA
                **facil.state(game),  # FACIL
                'revanche': rematch_state(game),  # FIM
                'winner_id': str(game.winner_id) if game.winner_id else None,
                # PENDENCIAS: setas desenhadas na mesa (quem recarrega ou entra depois ve as mesmas)
                'arrows': shown_arrows(table_now, on_field),
            }
        except Game.DoesNotExist:
            return None

    @database_sync_to_async
    def get_game_player(self):
        from game.models import GamePlayer
        from accounts.models import PlayerProfile
        if not self.player_id:
            return None
        try:
            player = PlayerProfile.objects.get(id=self.player_id)
            return GamePlayer.objects.select_related('player').get(game_id=self.game_id, player=player)
        except:
            return None

    @database_sync_to_async
    def get_player_info(self):
        """Get player nickname and seat for emotes"""
        from game.models import GamePlayer
        from accounts.models import PlayerProfile
        if not self.player_id:
            return None
        try:
            player = PlayerProfile.objects.get(id=self.player_id)
            gp = GamePlayer.objects.select_related('player').get(game_id=self.game_id, player=player)
            return {'nickname': gp.player.nickname, 'seat': gp.seat_position}
        except:
            return None

    @database_sync_to_async
    def execute_game_action(self, action, data, cid=None):
        # Uma transacao por jogada: embaralhar ou devolver carta ao topo grava cem cartas,
        # e antes cada uma ia sozinha para o disco (era o que mais travava a mesa)
        game_key = str(self.game_id)
        if cid:
            cid = '%s:%s' % (self.seat, cid)   # cada assento tem os seus ids
            done = _recent_cids.get(game_key, {}).get(cid)
            if done is not None:
                # Reenvio depois de uma queda: a jogada ja valeu, so a resposta se perdeu
                return {**done, 'duplicate': True}
        undo_load(game_key)   # REPLAY: pilha de desfazer que o processo anterior deixou
        if action == 'undo' and cid and undo_already_done(game_key, cid):
            # REPLAY: a resposta se perdeu, o servico reiniciou e a tela reenviou o mesmo pedido:
            # aquele desfazer ja valeu, e repetir voltaria outra jogada
            return {'success': True, 'duplicate': True}
        with transaction.atomic():
            if action == 'undo':
                result = self._undo_last()
            else:
                stack = _undo.get(game_key) or []
                now = time.monotonic()
                merge = bool(
                    stack and stack[-1]['seat'] == self.seat and stack[-1]['action'] == action
                    and now - stack[-1]['at'] < UNDO_MERGE_SECONDS
                    and action not in AUTOPAY_UNDO_ALONE   # AUTOPAY: cada pagamento tem a sua entrada
                )
                snap = take_snapshot(game_key) if action in UNDOABLE and self.seat is not None and not merge else None
                clock = timezone.now()   # BOT cerebro: as linhas dos bots daqui em diante somem se esta jogada for desfeita
                assist_held = self._assistentes_before(action, data)   # ASSISTENTES: lembretes de gatilho
                bot_held = bot_before_action(self, action, data)   # BOT cerebro: gatilhos e anulacao dos bots
                try:
                    result = self._execute_game_action(action, data)
                    bot_after_action(bot_held, result)   # BOT cerebro
                finally:
                    bot_close_action(bot_held)   # BOT cerebro
                self._assistentes_after(action, data, result, assist_held)   # ASSISTENTES
                if isinstance(result, dict) and result.get('success'):
                    self._hideaway_after()   # HIDEAWAY
                    mesa.after(self.game_id, self.seat, action, data, result)   # MESA
                done = isinstance(result, dict) and result.get('success')
                if done and (action in UNDO_BARRIERS or result.get('barrier')):   # MAGICA: resolver embaralhando a biblioteca
                    _undo.pop(game_key, None)
                elif done and action in UNDOABLE and self.seat is not None and not result.get('no_undo'):   # DUELO: esperar o outro nao e jogada
                    if merge:
                        stack[-1]['at'] = now
                        stack[-1]['label'] = UNDOABLE[action] + ' (várias)'
                    elif snap is not None:
                        stack = _undo.setdefault(game_key, [])
                        stack.append({'seat': self.seat, 'action': action, 'label': (result.get('undo_label') or UNDOABLE[action]), 'snap': snap, 'at': now,
                                      'clock': clock})
                        del stack[:-UNDO_DEPTH]
            # REPLAY: o banco fica igual a pilha, na transacao da jogada
            undo_persist(game_key, cid if action == 'undo' and isinstance(result, dict) and result.get('success') else None)
        undo_committed(game_key)   # REPLAY: a transacao fechou, a gravacao da pilha valeu
        _rev[0] += 1
        if isinstance(result, dict):
            result['rev'] = _rev[0]
            if cid and result.get('success') and not result.get('private'):
                if game_key not in _recent_cids and len(_recent_cids) >= CID_GAMES_KEPT:
                    _recent_cids.pop(next(iter(_recent_cids)))
                recent = _recent_cids.setdefault(game_key, {})
                recent[cid] = result
                while len(recent) > CIDS_KEPT:
                    recent.pop(next(iter(recent)))
        return result

    def _hideaway_after(self):
        """HIDEAWAY: a fonte saiu do campo nesta jogada (ficha que some, limpa-mesa...): solta o vinculo ja aqui."""
        from game import hideaway
        from game.models import Game
        game = Game.objects.filter(id=self.game_id).first()
        if game is not None and (game.table_state or {}).get('hideaway'):
            hideaway.settle(game)

    # Quem chama uma jogada por dentro de outra pode dizer a frase do registro (game/magica.py)
    _said = None

    def _said_text(self, text):
        return (self._said or {}).get('text') or text

    def _token_play(self, game, name, image):
        from game import gente   # GENTE
        return {} if gente.has_bots(game.table_state) else {'play': {'k': 'token', 'card': name, 'image': image or ''}}

    def _said_data(self):
        return (self._said or {}).get('data') or {}

    def _undo_last(self):
        from game.models import Game, GamePlayer, GameAction
        game_key = str(self.game_id)
        stack = _undo.get(game_key) or []
        if self.seat is None or not self.player_id:
            return {'success': False, 'error': 'Not authenticated'}
        if not stack:
            return {'success': False, 'error': 'Não há jogada para desfazer.'}
        entry = stack[-1]
        # BOT: o combate com o bot se desfaz mesmo depois de o bot ter seguido jogando
        bot_skipped = bot_undo_skip(self.game_id, stack, self.seat)
        if bot_skipped:
            entry = stack[-1 - bot_skipped]
        if entry['seat'] != self.seat:
            return {'success': False, 'error': 'A última jogada da mesa não foi sua.'}
        # MESA-LIMITADA: resultado ja entregue ao torneio nao volta; antes disso, ate o empate por morte dupla volta
        from game import limited
        draft = Game.objects.filter(id=self.game_id, kind=limited.DRAFT_KIND).first()
        if draft is not None and limited.sealed(draft):
            return {'success': False, 'error': LIMITED_OVER}
        # REPLAY: partida encerrada a mao (sem vencedor) nao aceita desfazer, como nao aceita jogada
        if draft is None and Game.objects.filter(id=self.game_id, status='finished', winner__isnull=True).exists():
            return {'success': False, 'error': 'Esta partida foi encerrada.'}
        # REPLAY: com vencedor, o golpe final so se desfaz dentro do prazo (mesmo sem reinicio)
        ended = Game.objects.filter(id=self.game_id, status='finished').only('status', 'finished_at').first()
        if ended is not None and undo_expired(ended):
            return {'success': False, 'error': 'Esta partida já terminou há tempo demais para desfazer.'}
        with _table_lock(self.game_id):
            current = Game.objects.filter(id=self.game_id).values_list('table_state', flat=True).first() or {}
            restore_snapshot(game_key, entry['snap'])
            bot_forget_undone(self.game_id, entry.get('clock'))   # BOT cerebro
            game = Game.objects.get(id=self.game_id)
            if 'stacks' in current:
                # As pilhas sao arrumacao de cada jogador: ficam como estao agora
                table = dict(game.table_state or {})
                table['stacks'] = current['stacks']
                game.table_state = table
                game.save(update_fields=['table_state'])
            # PENDENCIAS: as setas tambem ficam como estao agora (as telas nao voltam as antigas)
            if (game.table_state or {}).get('arrows') != current.get('arrows'):
                table = dict(game.table_state or {})
                table['arrows'] = current.get('arrows') or []
                game.table_state = table
                game.save(update_fields=['table_state'])
            # CONFORTO: a compra automatica e escolha de cada jogador e nao volta com o desfazer
            if current.get('prefs') != (game.table_state or {}).get('prefs'):
                table = dict(game.table_state or {})
                table['prefs'] = current.get('prefs') or {}
                game.table_state = table
                game.save(update_fields=['table_state'])
            assistentes_after_undo(game, current)   # ASSISTENTES: lembrete ja fechado continua fechado
            pedidos.after_undo(game, current)   # PEDIDOS: pedido ja respondido continua respondido
            duelo.after_undo(game, current)   # DUELO: o bloqueio ja proposto continua proposto
            mesa.after_undo(game, current)   # MESA: voto e limite de mao de cada um ficam
            # BOT: pausa, ritmo e "comecar" tambem ficam como estao agora
            bot_now = current.get('bot') if isinstance(current.get('bot'), dict) else None
            bot_old = (game.table_state or {}).get('bot')
            if bot_now and isinstance(bot_old, dict) and any(bot_now.get(k) != bot_old.get(k) for k in BOT_KEPT_ON_UNDO):
                table = dict(game.table_state or {})
                table['bot'] = {**bot_old, **{k: bot_now[k] for k in BOT_KEPT_ON_UNDO if k in bot_now}}
                game.table_state = table
                game.save(update_fields=['table_state'])
            if game.kind == limited.DRAFT_KIND:   # MESA-LIMITADA
                if (game.table_state or {}).get('draw_offer') != current.get('draw_offer'):
                    game.table_state = {**(game.table_state or {}), 'draw_offer': current.get('draw_offer')}
                    game.save(update_fields=['table_state'])
                limited.note_finish(game)    # a partida reabriu: o fim anotado deixa de valer
        if bot_skipped:
            del stack[-bot_skipped:]   # BOT: as jogadas dos bots que voltaram junto
        stack.pop()
        game_player = GamePlayer.objects.select_related('player').filter(game=game, seat_position=self.seat).first()
        GameAction.objects.create(
            game=game,
            action_type='manual',
            player=game_player,
            data={'undo': entry['action']},
            display_text=f"{game_player.player.nickname} desfez a última jogada ({entry['label']})",
            turn_number=game.turn_number,
            phase=game.current_phase
        )
        return {'success': True}

    @pedidos.watch   # PEDIDOS: a jogada pode gerar "voce paga?" (Rhystic Study, Smothering Tithe...)
    def _execute_game_action(self, action, data):
        from game.models import Game, GamePlayer, GameObject, GameAction, CommanderDamage
        from accounts.models import PlayerProfile
        import random

        if not self.player_id:
            return {'success': False, 'error': 'Not authenticated'}

        try:
            game = Game.objects.get(id=self.game_id)
            player = PlayerProfile.objects.get(id=self.player_id)
            game_player = GamePlayer.objects.get(game=game, player=player)
        except Exception:
            return {'success': False, 'error': 'Você não está sentado nesta partida.'}

        # MESA-LIMITADA: jogo de torneio com o resultado entregue nao muda mais, e nao se encerra sem resultado
        if game.kind == 'draft':
            from game import limited
            if game.status == 'finished' and limited.sealed(game):
                return {'success': False, 'error': LIMITED_OVER}
            if action == 'close_game':
                return {'success': False, 'error': LIMITED_NO_CLOSE}
            if action == 'concede' and game.status == 'finished':
                return {'success': False, 'error': 'Esta partida já terminou.'}
            if action in LIMITED_ACTIONS:
                return self._limited_action(action, data, game, game_player)

        # Partida encerrada a mao (sem vencedor) nao aceita mais jogadas
        if game.status == 'finished' and not game.winner_id and action != 'close_game':
            return {'success': False, 'error': 'Esta partida foi encerrada.'}

        try:
            # CONFORTO: as acoes do pacote conforto ficam num metodo proprio, mais abaixo
            if action in CONFORTO_ACTIONS:
                return self._conforto_action(action, data, game, game_player)
            # AUTOPAY: assistente de jogo e reserva de mana, tambem em metodo proprio
            if action in AUTOPAY_ACTIONS:
                return self._autopay_action(action, data, game, game_player)
            # ASSISTENTES: habilidades ativadas, lembretes de gatilho e marcadores, tambem em metodo proprio
            if action in ASSISTENTES_ACTIONS:
                return self._assistentes_action(action, data, game, game_player)
            if action in ('pt_adjust', 'pt_choice'):   # BONUS
                return self._bonus_action(action, data, game, game_player)
            if action in pedidos.ACTIONS:   # PEDIDOS
                return pedidos.handle(self, action, data, game, game_player)
            if action in contra.ACTIONS:   # CONTRA
                return contra.handle(self, action, data, game, game_player)
            if action in alterar.ACTIONS:   # ALTERAR
                return alterar.handle(self, action, data, game, game_player)
            if action in duelo.ACTIONS:   # DUELO
                return duelo.act(self, action, data, game, game_player)
            if action in mesa.ACTIONS:   # MESA
                return mesa.handle(self, action, data, game, game_player)
            if action in facil.ACTIONS:   # FACIL
                return facil.handle(self, action, data, game, game_player)
            # BOT: acoes da partida contra a maquina, em engine/bot/actions.py
            if action in BOT_ACTIONS:
                from game import gente
                # DUELO: o ataque entre pessoas usa as mesmas acoes de combate, tambem na mesa que tem bots
                if not gente.has_bots(game.table_state) or duelo.is_mine(data.get('combat_id')):
                    return duelo.handle(self, action, data, game, game_player)
                from engine.bot import actions as bot_actions
                return bot_actions.handle(self, action, data, game, game_player)

            if action == 'resolve_spell':   # MAGICA: game/magica.py
                from game import magica
                return magica.resolve(self, data, game, game_player)
            if action.startswith('hideaway_'):   # HIDEAWAY: game/hideaway.py
                from game import hideaway
                return hideaway.handle(self, action, data, game, game_player)

            if action == 'move_card':
                obj_id = data.get('object_id')
                new_zone = data.get('zone')
                target_seat = data.get('target_seat')  # For moving to another player
                row = data.get('row')  # For battlefield organization
                face_down = bool(data.get('face_down'))

                if new_zone not in VALID_ZONES:
                    return {'success': False, 'error': 'Zona invalida'}
                if row not in VALID_ROWS:
                    row = None
                if target_seat is not None:
                    target_seat = to_int(target_seat, None, 0, 20)

                if obj_id == 'library_top':
                    # Arrastar o deck: vale a carta do topo da propria biblioteca
                    obj = GameObject.objects.filter(
                        game=game, owner=game_player, zone='library'
                    ).order_by('zone_position').first()
                    if not obj:
                        return {'success': False, 'error': 'Sua biblioteca esta vazia'}
                    if new_zone == 'library':
                        return {'success': True}
                else:
                    obj = GameObject.objects.filter(id=obj_id, game=game).first()
                if not obj:
                    return {'success': False, 'error': 'Object not found'}
                if not can_touch(obj, game_player):
                    return NOT_YOURS

                old_zone = obj.zone
                old_controller = obj.controller
                if old_zone == 'battlefield' and new_zone != 'battlefield':   # ALTERAR
                    if alterar.dies_to_exile(obj, new_zone):
                        new_zone = 'exile'
                    alterar.leaving(game, obj, new_zone)

                # Get card/token name for logging
                card_name = obj.token_name if obj.is_token else (obj.card.name if obj.card else 'Unknown')

                # Tokens cease to exist when they leave the battlefield (per MTG rules)
                # Exception: tokens can move to exile or return to battlefield
                if obj.is_token and old_zone == 'battlefield' and new_zone not in ['battlefield', 'exile']:
                    # Token goes to graveyard/hand/library = ceases to exist
                    release_links(game, obj.id)   # BONUS
                    obj.delete()

                    GameAction.objects.create(
                        game=game,
                        action_type='zone_change',
                        player=game_player,
                        data={
                            'card': card_name,
                            'from': old_zone,
                            'to': new_zone,
                            'is_token': True, **self._said_data()
                        },
                        display_text=self._said_text(f"{game_player.player.nickname} destruiu token {card_name}"),
                        turn_number=game.turn_number,
                        phase=game.current_phase
                    )
                    return {'success': True, 'token_destroyed': True}

                if new_zone == 'command' and game.is_limited:   # MESA-LIMITADA: essa zona nao existe na tela, a carta sumiria
                    return {'success': False, 'error': 'No draft não há zona de comando.'}

                obj.zone = new_zone
                obj.is_tapped = False

                # Reset transform state when leaving battlefield (cards always enter other zones face-up)
                if old_zone == 'battlefield' and new_zone != 'battlefield':
                    obj.is_transformed = False

                # Fora do campo a carta e sempre do dono: mao, cemiterio, exilio e
                # biblioteca de quem a trouxe, mesmo que outro jogador a controlasse
                if new_zone != 'battlefield' and obj.controller_id != obj.owner_id:
                    obj.controller = obj.owner

                # Virada para baixo so existe no campo: entra escondida se pedido, sai revelada
                was_face_down = obj.is_face_down and old_zone == 'battlefield'
                was_hidden = obj.is_face_down and old_zone == 'exile'   # HIDEAWAY: escondida no exilio
                if was_face_down and new_zone == 'battlefield':
                    card_name = 'uma carta virada para baixo'
                enters_face_down = face_down and new_zone == 'battlefield' and old_zone != 'battlefield' and not obj.is_token
                if new_zone != 'battlefield':
                    obj.is_face_down = was_hidden and new_zone == 'exile'   # HIDEAWAY: soltar no proprio exilio nao revela
                elif old_zone != 'battlefield' and not enters_face_down:
                    obj.is_face_down = False
                elif enters_face_down:
                    obj.is_face_down = True
                    if row not in SHOWN_ROWS:
                        row = 'creatures'

                # Handle moving to another player's battlefield
                if target_seat is not None:
                    new_controller = GamePlayer.objects.filter(game=game, seat_position=target_seat).first()
                    if new_controller:
                        obj.controller = new_controller

                # Handle battlefield row
                if new_zone == 'battlefield':
                    if row in SHOWN_ROWS:
                        obj.battlefield_row = row
                    elif old_zone != 'battlefield' or obj.battlefield_row not in SHOWN_ROWS:
                        # Sem fileira pedida: decide pelo tipo
                        obj.battlefield_row = row_for(obj)

                # Increment commander cast count when casting from command zone
                if obj.is_commander and old_zone == 'command' and new_zone == 'battlefield':
                    obj.commander_cast_count += 1

                obj.save()
                if old_zone == 'battlefield' and new_zone != 'battlefield':
                    release_links(game, obj.id)   # BONUS
                    if (game.table_state or {}).get('hideaway'):   # HIDEAWAY
                        from game import hideaway
                        hideaway.left(game, obj.id)
                if new_zone == 'battlefield' and (old_zone != 'battlefield' or obj.controller_id != old_controller.id):
                    not_steady(game, obj.id)
                if new_zone == 'battlefield' and old_zone != 'battlefield' and not enters_face_down:
                    from game import magica   # MAGICA
                    magica.note_entry(game, obj, old_zone)
                    from game import hideaway   # HIDEAWAY
                    hideaway.entered(game, obj)
                    alterar.entered(game, obj)   # ALTERAR: lealdade, defesa, capitulo I

                # GENTE: a frase da jogada (game/gente.py). Carta escondida nunca vai com nome para o registro
                from game import gente
                to_nick = obj.controller.player.nickname if target_seat is not None and obj.controller != old_controller else ''
                display_text, played = gente.told_move(
                    game_player.player.nickname, obj, old_zone, new_zone, to_nick=to_nick, face_down=enters_face_down,
                    was_face_down=was_face_down, drew=obj_id == 'library_top', put=bool(data.get('put')))
                if was_hidden and new_zone in ('hand', 'library', 'exile'):   # HIDEAWAY: continua sem nome
                    card_name = 'uma carta virada para baixo'
                    display_text, played = f"{game_player.player.nickname} moveu uma carta escondida do exílio para {gente.TO[new_zone]}", ''
                hidden = enters_face_down or was_face_down or was_hidden or {old_zone, new_zone} == {'hand', 'library'}
                if getattr(self, 'is_bot_actor', False) and not hidden:   # a linha clara do bot e outra (engine/bot)
                    display_text = f"{game_player.player.nickname} moveu {card_name} de {old_zone} para {new_zone}"
                if old_zone == 'library' and new_zone == 'hand':
                    card_name = 'uma carta'
                elif old_zone == 'hand' and new_zone == 'library':
                    card_name = 'uma carta da mão'
                elif enters_face_down:
                    card_name = 'uma carta virada para baixo'
                shown_play = {} if gente.has_bots(game.table_state) else gente.play((self._said.get('kind') or 'resolve') if self._said else played, obj)

                GameAction.objects.create(
                    game=game,
                    action_type='zone_change',
                    player=game_player,
                    data={
                        'card': card_name,
                        'from': old_zone,
                        'to': new_zone,
                        'target_seat': target_seat,
                        'row': row, **shown_play, **self._said_data()
                    },
                    display_text=self._said_text(display_text),
                    turn_number=game.turn_number,
                    phase=game.current_phase
                )
                return {'success': True}

            elif action == 'tap_card':
                obj_id = data.get('object_id')
                obj = GameObject.objects.filter(id=obj_id, game=game, zone='battlefield').first()
                if not obj:
                    return {'success': False, 'error': 'Object not found'}
                if not can_touch(obj, game_player):
                    return NOT_YOURS

                obj.is_tapped = not obj.is_tapped
                obj.save()

                card_name = public_name(obj)
                action_text = 'virou' if obj.is_tapped else 'desvirou'
                GameAction.objects.create(
                    game=game,
                    action_type='tap' if obj.is_tapped else 'untap',
                    player=game_player,
                    data={'card': card_name},
                    display_text=f"{game_player.player.nickname} {action_text} {card_name}",
                    turn_number=game.turn_number,
                    phase=game.current_phase
                )
                return {'success': True, 'is_tapped': obj.is_tapped}

            elif action == 'flip_card':
                # Transformar/Flip carta de duas faces (DFC)
                obj_id = data.get('object_id')
                obj = GameObject.objects.filter(id=obj_id, game=game).first()
                if not obj:
                    return {'success': False, 'error': 'Object not found'}
                if not can_touch(obj, game_player):
                    return NOT_YOURS

                if obj.is_face_down:
                    return {'success': False, 'error': 'Essa carta está virada para baixo: mostre a face antes de transformar.'}

                # Verificar se a carta tem duas faces
                if obj.card and obj.card.is_double_faced():
                    obj.is_transformed = not obj.is_transformed
                    obj.save()

                    # Determinar qual face esta mostrando agora
                    if obj.is_transformed:
                        current_face = obj.card.back_face_name or 'Face traseira'
                        action_text = 'transformou'
                    else:
                        current_face = obj.card.name.split(' // ')[0] if ' // ' in obj.card.name else obj.card.name
                        action_text = 'destransformou'

                    GameAction.objects.create(
                        game=game,
                        action_type='manual',
                        player=game_player,
                        data={'card': obj.card.name, 'is_transformed': obj.is_transformed},
                        display_text=f"{game_player.player.nickname} {action_text} {obj.card.name} -> {current_face}",
                        turn_number=game.turn_number,
                        phase=game.current_phase
                    )
                    return {'success': True, 'is_transformed': obj.is_transformed}
                else:
                    return {'success': False, 'error': 'Card is not double-faced'}

            elif action == 'change_life':
                target_seat = data.get('target_seat')
                delta = to_int(data.get('delta'), 0, -1000, 1000)
                target = GamePlayer.objects.filter(game=game, seat_position=target_seat).first()
                if not target:
                    return {'success': False, 'error': 'Player not found'}
                # CONFORTO: vida digitada chega como valor final; a diferenca e calculada aqui,
                # sobre a vida gravada, e vale como uma mudanca so
                if data.get('value') is not None:
                    delta = to_int(data.get('value'), target.life, -9999, 9999) - target.life

                old_life = target.life
                target.life += delta
                target.save()

                if target.life <= 0 and target.is_alive:
                    target.is_alive = False
                    target.has_lost = True
                    target.save()
                    self._check_winner(game)
                elif old_life <= 0 < target.life and not target.is_alive:
                    # Vida voltou a ficar positiva: desfaz a eliminacao (clique errado)
                    self._revive_player(game, target)

                GameAction.objects.create(
                    game=game,
                    action_type='life_change',
                    player=game_player,
                    data={'target': target.player.nickname, 'old': old_life, 'new': target.life},
                    display_text=f"{target.player.nickname}: {old_life} -> {target.life}",
                    turn_number=game.turn_number,
                    phase=game.current_phase
                )
                return {'success': True, 'new_life': target.life}

            elif action == 'player_counter':
                # Marcador livre do jogador (radiacao, energia, experiencia...). Fica gravado
                # e vai para todos, como a vida; qualquer jogador ajusta o de qualquer um.
                color = data.get('color')
                if color not in PLAYER_COUNTER_COLORS:
                    return {'success': False, 'error': 'Marcador desconhecido'}
                delta = to_int(data.get('delta'), 0, -1000, 1000)
                target_seat = to_int(data.get('target_seat'), None, 0, 20)
                with transaction.atomic():
                    target = GamePlayer.objects.select_for_update().select_related('player').filter(
                        game=game, seat_position=target_seat).first()
                    if not target:
                        return {'success': False, 'error': 'Player not found'}
                    counters = dict(target.counters or {})
                    old = int(counters.get(color) or 0)
                    new = max(0, min(9999, old + delta))
                    counters[color] = new
                    target.counters = counters
                    target.save(update_fields=['counters'])
                if new != old:
                    GameAction.objects.create(
                        game=game,
                        action_type='counter_change',
                        player=game_player,
                        data={'target': target.player.nickname, 'color': color, 'old': old, 'new': new},
                        display_text=f"{target.player.nickname}: marcador {PLAYER_COUNTER_COLORS[color]} {old} -> {new}",
                        turn_number=game.turn_number,
                        phase=game.current_phase
                    )
                return {'success': True, 'seat': target.seat_position, 'color': color, 'delta': delta, 'value': new}

            elif action == 'add_counter':
                obj_id = data.get('object_id')
                counter_type = clean_text(data.get('counter_type') or '+1/+1', 30) or '+1/+1'
                obj = GameObject.objects.filter(id=obj_id, game=game).first()
                if not obj:
                    return {'success': False, 'error': 'Object not found'}
                if not can_touch(obj, game_player):
                    return NOT_YOURS

                counters = obj.counters or {}
                counters[counter_type] = counters.get(counter_type, 0) + 1
                obj.counters = counters
                obj.save()

                card_name = public_name(obj)
                GameAction.objects.create(
                    game=game,
                    action_type='counter_change',
                    player=game_player,
                    data={'card': card_name, 'counter': counter_type, 'add': True},
                    display_text=f"{game_player.player.nickname} adicionou {counter_type} em {card_name}",
                    turn_number=game.turn_number,
                    phase=game.current_phase
                )
                return {'success': True, 'counters': counters}

            elif action == 'remove_counter':
                obj_id = data.get('object_id')
                counter_type = clean_text(data.get('counter_type') or '+1/+1', 30) or '+1/+1'
                obj = GameObject.objects.filter(id=obj_id, game=game).first()
                if not obj:
                    return {'success': False, 'error': 'Object not found'}
                if not can_touch(obj, game_player):
                    return NOT_YOURS

                counters = obj.counters or {}
                counters[counter_type] = max(0, counters.get(counter_type, 0) - 1)
                obj.counters = counters
                obj.save()

                card_name = public_name(obj)
                GameAction.objects.create(
                    game=game,
                    action_type='counter_change',
                    player=game_player,
                    data={'card': card_name, 'counter': counter_type, 'add': False},
                    display_text=f"{game_player.player.nickname} removeu {counter_type} de {card_name}",
                    turn_number=game.turn_number,
                    phase=game.current_phase
                )
                return {'success': True, 'counters': counters}

            elif action == 'next_phase':
                phases = ['untap', 'upkeep', 'draw', 'main1', 'combat_begin', 'combat_attackers',
                          'combat_blockers', 'combat_damage', 'combat_end', 'main2', 'end', 'cleanup']
                current_idx = phases.index(game.current_phase)

                # Depois da Limpeza o turno acaba: passa para o proximo jogador
                if current_idx == len(phases) - 1:
                    return self._advance_turn(game, game_player)

                game.current_phase = phases[mesa.phase_after(game, phases, current_idx)]   # MESA: etapa pulada
                save_game(game)
                if game.current_phase in ('end', 'cleanup'):
                    mesa.turn_ends(game)

                GameAction.objects.create(
                    game=game,
                    action_type='phase_change',
                    player=game_player,
                    display_text=f"Fase: {game.get_current_phase_display()}",
                    turn_number=game.turn_number,
                    phase=game.current_phase
                )
                return {'success': True, 'phase': game.current_phase}

            elif action == 'next_turn':
                absent = None
                if data.get('absent') and game.active_player_seat != game_player.seat_position:
                    # Turno de quem esta sem conexao, passado por outro jogador
                    absent = game.players.select_related('player').filter(
                        seat_position=game.active_player_seat).first()
                    away = seat_away_seconds(game.id, game.active_player_seat)
                    if absent is None or away < ABSENT_PASS_SECONDS:
                        if absent is None or away == 0:
                            return {'success': False, 'error': 'Quem está na vez está conectado.'}
                        wait = int(ABSENT_PASS_SECONDS - away) + 1
                        return {'success': False, 'error': f'{absent.player.nickname} caiu agora há pouco: dá para passar a vez em {wait} s.'}
                    GameAction.objects.create(
                        game=game,
                        action_type='manual',
                        player=game_player,
                        display_text=f"{game_player.player.nickname} passou o turno de {absent.player.nickname} (sem conexão)",
                        turn_number=game.turn_number,
                        phase=game.current_phase
                    )
                # CONFORTO: turno de outro jogador passado por quem nao esta na vez (a tela pede
                # confirmacao antes): o registro diz quem passou o turno de quem
                if absent is None and game.active_player_seat != game_player.seat_position:
                    owner = game.players.select_related('player').filter(
                        seat_position=game.active_player_seat).first()
                    if owner is not None:
                        GameAction.objects.create(
                            game=game,
                            action_type='manual',
                            player=game_player,
                            data={'passed_for': owner.player.nickname},
                            display_text=f"{game_player.player.nickname} passou o turno de {owner.player.nickname}",
                            turn_number=game.turn_number,
                            phase=game.current_phase
                        )
                bot_end_of_turn(game)   # BOT: instantanea no fim do turno de quem joga antes do bot
                return self._advance_turn(game, game_player)

            elif action == 'untap_all':
                # Untap all permanents controlled by the player
                count = GameObject.objects.filter(
                    game=game,
                    controller=game_player,
                    zone='battlefield',
                    is_tapped=True
                ).exclude(id__in=alterar.stunned(game, game_player.seat_position)).update(is_tapped=False)

                if count > 0:
                    GameAction.objects.create(
                        game=game,
                        action_type='untap_all',
                        player=game_player,
                        display_text=f"{game_player.player.nickname} desvirou todas as permanentes ({count})",
                        turn_number=game.turn_number,
                        phase=game.current_phase
                    )
                return {'success': True, 'count': count}

            elif action == 'draw_card':
                library = GameObject.objects.filter(
                    game=game,
                    owner=game_player,
                    zone='library'
                ).order_by('zone_position').first()

                if not library:
                    # Nao elimina sozinho: um atalho apertado sem querer nao pode
                    # tirar ninguem da partida. Quem perdeu usa "Conceder".
                    if game.is_limited and game.status != 'finished':   # MESA-LIMITADA: a tela pergunta e manda `lose`
                        if data.get('lose') is True:
                            self._limited_lose(game, game_player, game_player, 'library')
                            return {'success': True, 'lost': True}
                        return {'success': False, 'code': 'library_empty',
                                'error': 'Seu grimório acabou: quem tem de comprar e não consegue perde a partida.'}
                    return {'success': False, 'error': 'Sua biblioteca esta vazia'}

                library.zone = 'hand'
                library.save()

                GameAction.objects.create(
                    game=game,
                    action_type='draw',
                    player=game_player,
                    data={'card': library.card.name},
                    display_text=f"{game_player.player.nickname} comprou uma carta",
                    turn_number=game.turn_number,
                    phase=game.current_phase
                )
                return {'success': True, 'card_id': str(library.id)}

            elif action == 'mill':
                count = to_int(data.get('count'), 1, 1, 100)
                top = list(GameObject.objects.filter(
                    game=game, owner=game_player, zone='library'
                ).select_related('card').order_by('zone_position')[:count])
                if not top:
                    return {'success': False, 'error': 'Sua biblioteca esta vazia'}

                last = GameObject.objects.filter(
                    game=game, owner=game_player, zone='graveyard'
                ).order_by('-zone_position').values_list('zone_position', flat=True).first()
                position = (last if last is not None else -1) + 1
                names = []
                for obj in top:
                    obj.zone = 'graveyard'
                    obj.zone_position = position
                    obj.is_tapped = False
                    obj.is_revealed = False
                    obj.controller = game_player
                    obj.save()
                    position += 1
                    names.append(obj.card.name if obj.card else 'Unknown')

                shown = ', '.join(names[:8]) + ('...' if len(names) > 8 else '')
                quantity = 'uma carta' if len(names) == 1 else f'{len(names)} cartas'
                GameAction.objects.create(
                    game=game,
                    action_type='zone_change',
                    player=game_player,
                    data={'cards': names, 'from': 'library', 'to': 'graveyard', 'mill': True},
                    display_text=f"{game_player.player.nickname} triturou {quantity}: {shown}"[:250],
                    turn_number=game.turn_number,
                    phase=game.current_phase
                )
                return {'success': True, 'milled': len(names)}

            elif action == 'close_game':
                # Encerrar a partida sem vencedor (mesa abandonada, partida de teste...)
                if game.status != 'finished':
                    from lobby.models import Lobby
                    game.status = 'finished'
                    game.finished_at = timezone.now()
                    save_game(game)
                    replay_frame(game, 'end')   # REPLAY: a mesa como ficou
                    # Mesmo registro que o botao "Encerrar partida" das paginas (game.views.close_game)
                    Lobby.objects.filter(game_id=game.id).exclude(status='finished').update(status='finished')
                    GameAction.objects.create(
                        game=game,
                        action_type='game_end',
                        player=game_player,
                        data={'manual': True, 'by': game_player.player.nickname},
                        display_text=f"{game_player.player.nickname} encerrou a partida",
                        turn_number=game.turn_number,
                        phase=game.current_phase
                    )
                return {'success': True, 'broadcast_closed': True, 'by': game_player.player.nickname}

            elif action == 'face_down':
                # Vira a carta do campo para baixo (os outros param de ver) ou mostra a face
                obj = GameObject.objects.filter(id=data.get('object_id'), game=game, zone='battlefield').select_related('card').first()
                if not obj:
                    return {'success': False, 'error': 'Object not found'}
                if not can_touch(obj, game_player):
                    return NOT_YOURS
                # PENDENCIAS: ficha tambem vira para baixo (antes era recusada aqui)
                obj.is_face_down = not obj.is_face_down
                if obj.is_face_down:
                    obj.is_transformed = False
                obj.save()
                real_name = obj.card.name if obj.card else (obj.token_name or 'Unknown')
                GameAction.objects.create(
                    game=game,
                    action_type='manual',
                    player=game_player,
                    data={'face_down': obj.is_face_down},
                    display_text=(
                        f"{game_player.player.nickname} virou uma carta para baixo" if obj.is_face_down
                        else f"{game_player.player.nickname} mostrou a face de {real_name}"
                    ),
                    turn_number=game.turn_number,
                    phase=game.current_phase
                )
                return {'success': True, 'is_face_down': obj.is_face_down}

            elif action == 'commander_damage':
                # Dano de comandante recebido por um jogador, por comandante (21 do mesmo e derrota)
                target = GamePlayer.objects.filter(game=game, seat_position=to_int(data.get('target_seat'), -1, -1, 20)).first()
                commander = GameObject.objects.filter(
                    id=data.get('commander_id'), game=game, is_commander=True
                ).select_related('card', 'owner__player').first() if _ID_RE.fullmatch(str(data.get('commander_id') or '')) else None
                if not target or not commander:
                    return {'success': False, 'error': 'Jogador ou comandante não encontrado'}
                delta = to_int(data.get('delta'), 0, -100, 100)
                affect_life = data.get('affect_life', True) is not False
                with _table_lock(self.game_id):
                    fresh = Game.objects.get(id=self.game_id)
                    table = dict(fresh.table_state or {})
                    all_damage = dict(table.get('cmd_damage') or {})
                    taken = dict(all_damage.get(str(target.seat_position)) or {})
                    old = to_int(taken.get(str(commander.id)), 0, 0, 999)
                    new = max(0, min(999, old + delta))
                    taken[str(commander.id)] = new
                    all_damage[str(target.seat_position)] = taken
                    table['cmd_damage'] = all_damage
                    fresh.table_state = table
                    fresh.save(update_fields=['table_state'])
                # A partida carregada no inicio da acao nao pode regravar a mesa antiga
                game.table_state = table
                applied = new - old
                if applied == 0:
                    return {'success': True, 'damage': new}
                life_note = ''
                if affect_life:
                    old_life = target.life
                    target.life -= applied
                    target.save()
                    if target.life <= 0 and target.is_alive:
                        target.is_alive = False
                        target.has_lost = True
                        target.save()
                        self._check_winner(game)
                    elif old_life <= 0 < target.life and not target.is_alive:
                        self._revive_player(game, target)
                    life_note = f", vida {old_life} -> {target.life}"
                commander_name = commander.card.name if commander.card else 'comandante'
                GameAction.objects.create(
                    game=game,
                    action_type='life_change',
                    player=game_player,
                    data={'target': target.player.nickname, 'commander': commander_name, 'old': old, 'new': new},
                    display_text=f"{target.player.nickname}: dano de comandante de {commander_name} {old} -> {new}{life_note}",
                    turn_number=game.turn_number,
                    phase=game.current_phase
                )
                return {'success': True, 'damage': new}

            elif action == 'poison':
                target = GamePlayer.objects.filter(game=game, seat_position=to_int(data.get('target_seat'), -1, -1, 20)).first()
                if not target:
                    return {'success': False, 'error': 'Player not found'}
                delta = to_int(data.get('delta'), 0, -100, 100)
                old = target.poison_counters
                target.poison_counters = max(0, min(999, old + delta))
                target.save()
                if target.poison_counters != old:
                    GameAction.objects.create(
                        game=game,
                        action_type='counter_change',
                        player=game_player,
                        data={'target': target.player.nickname, 'poison': target.poison_counters},
                        display_text=f"{target.player.nickname}: veneno {old} -> {target.poison_counters}",
                        turn_number=game.turn_number,
                        phase=game.current_phase
                    )
                if game.is_limited:   # MESA-LIMITADA: 10 de veneno e derrota (desfazer ou tirar o veneno reabre)
                    if target.poison_counters >= 10 and target.is_alive:
                        self._limited_lose(game, game_player, target, 'poison')
                    elif old >= 10 > target.poison_counters and not target.is_alive and target.life > 0:
                        self._revive_player(game, target)
                return {'success': True, 'poison': target.poison_counters}

            elif action == 'attach':
                # Equipamento ou aura presa a outra carta do campo (de qualquer jogador).
                # target_id vazio solta a carta.
                def field_card(raw):
                    if not _ID_RE.fullmatch(str(raw or '')):
                        return None
                    return GameObject.objects.filter(id=raw, game=game, zone='battlefield').select_related(
                        'card', 'controller__player').first()
                source = field_card(data.get('object_id'))
                if not source:
                    return {'success': False, 'error': 'A carta não está no campo'}
                if game_player.id not in (source.controller_id, source.owner_id):
                    return {'success': False, 'error': 'Essa carta não é sua'}
                target = None
                if data.get('target_id'):
                    target = field_card(data.get('target_id'))
                    if not target or target.id == source.id:
                        return {'success': False, 'error': 'Escolha outra carta do campo'}
                source_key = str(source.id)
                target_key = str(target.id) if target else None

                def change_links(table):
                    links = dict(table.get('attach') or {})
                    before = links.get(source_key)
                    if target_key:
                        # Sem voltas: o alvo nao pode estar preso, direto ou nao, a esta carta
                        step, seen = target_key, set()
                        while step and step not in seen:
                            if step == source_key:
                                return 'volta'
                            seen.add(step)
                            step = links.get(step)
                        links[source_key] = target_key
                    else:
                        links.pop(source_key, None)
                    table['attach'] = links
                    return before
                before = update_table(self.game_id, change_links)
                if before == 'volta':
                    return {'success': False, 'error': 'A outra carta já está anexada a esta'}
                # BONUS: no proprio campo o anexo vai para a fileira de quem o recebe; solto, volta para a dele
                row = None
                if target is None:
                    row = row_for(source) if before else None
                elif data.get('tuck') and target.controller_id == source.controller_id:
                    row = target.battlefield_row if target.battlefield_row in SHOWN_ROWS else row_for(target)
                if row and row != source.battlefield_row:
                    source.battlefield_row = row
                    source.save(update_fields=['battlefield_row'])
                if before != target_key:
                    nick = game_player.player.nickname
                    if target:
                        whose = '' if target.controller_id == game_player.id else f" (de {target.controller.player.nickname})"
                        text = f"{nick} anexou {public_name(source)} a {public_name(target)}{whose}"
                    else:
                        text = f"{nick} soltou {public_name(source)}"
                    GameAction.objects.create(
                        game=game, action_type='manual', player=game_player,
                        data={'attach': source_key, 'to': target_key},
                        display_text=text, turn_number=game.turn_number, phase=game.current_phase
                    )
                return {'success': True}

            elif action == 'card_note':
                # Anotacao curta presa a uma carta do campo, vista por todos
                obj = GameObject.objects.filter(
                    id=data.get('object_id'), game=game, zone='battlefield'
                ).select_related('card').first() if _ID_RE.fullmatch(str(data.get('object_id') or '')) else None
                if not obj:
                    return {'success': False, 'error': 'A carta não está no campo'}
                if game_player.id not in (obj.controller_id, obj.owner_id):
                    return {'success': False, 'error': 'Essa carta não é sua'}
                note = clean_text(data.get('text'), 60)
                note_key = str(obj.id)

                def change_notes(table):
                    notes = dict(table.get('notes') or {})
                    before = notes.get(note_key) or ''
                    if note:
                        notes[note_key] = note
                    else:
                        notes.pop(note_key, None)
                    table['notes'] = notes
                    return before
                before = update_table(self.game_id, change_notes)
                if before != note:
                    nick = game_player.player.nickname
                    GameAction.objects.create(
                        game=game, action_type='manual', player=game_player,
                        data={'note': note_key},
                        display_text=(f"{nick} anotou em {public_name(obj)}: {note}" if note
                                      else f"{nick} apagou a anotação de {public_name(obj)}"),
                        turn_number=game.turn_number, phase=game.current_phase
                    )
                return {'success': True}

            elif action == 'set_daynight':
                # Dia ou noite (ou nenhum dos dois): vale para a mesa inteira
                value = data.get('value') if data.get('value') in ('day', 'night') else None

                def change_daynight(table):
                    before = table.get('daynight')
                    table['daynight'] = value
                    return before
                before = update_table(self.game_id, change_daynight)
                if before != value:
                    nick = game_player.player.nickname
                    GameAction.objects.create(
                        game=game, action_type='manual', player=game_player,
                        data={'daynight': value},
                        display_text={'day': f"{nick}: ficou dia", 'night': f"{nick}: ficou noite"}.get(
                            value, f"{nick} tirou o marcador de dia e noite"),
                        turn_number=game.turn_number, phase=game.current_phase
                    )
                return {'success': True}

            elif action == 'set_title':
                # Monarca e iniciativa: um jogador por vez tem cada um (ou ninguem)
                title = data.get('title')
                if title not in TABLE_TITLES:
                    return {'success': False, 'error': 'Titulo invalido'}
                holder = None
                if data.get('seat') is not None:
                    holder = GamePlayer.objects.filter(game=game, seat_position=to_int(data.get('seat'), -1, -1, 20)).select_related('player').first()
                    if not holder:
                        return {'success': False, 'error': 'Player not found'}
                with _table_lock(self.game_id):
                    fresh = Game.objects.get(id=self.game_id)
                    table = dict(fresh.table_state or {})
                    titles = dict(table.get('titles') or {})
                    before = titles.get(title)
                    titles[title] = holder.seat_position if holder else None
                    table['titles'] = titles
                    fresh.table_state = table
                    fresh.save(update_fields=['table_state'])
                if before != titles[title]:
                    if holder:
                        text = (f"{holder.player.nickname} virou o monarca" if title == 'monarch'
                                else f"{holder.player.nickname} ficou com a iniciativa")
                    else:
                        text = 'Ninguém é o monarca agora' if title == 'monarch' else 'Ninguém tem a iniciativa agora'
                    GameAction.objects.create(
                        game=game,
                        action_type='manual',
                        player=game_player,
                        data={'title': title, 'seat': titles[title]},
                        display_text=text,
                        turn_number=game.turn_number,
                        phase=game.current_phase
                    )
                return {'success': True}

            elif action == 'discard_random':
                # Descarte ao acaso: o sorteio e do servidor
                count = to_int(data.get('count'), 1, 1, 100)
                hand = list(GameObject.objects.filter(
                    game=game, owner=game_player, zone='hand'
                ).select_related('card'))
                if not hand:
                    return {'success': False, 'error': 'Sua mão está vazia'}
                picked = random.sample(hand, min(count, len(hand)))
                names = []
                for obj in picked:
                    obj.zone = 'graveyard'
                    obj.is_tapped = False
                    obj.save()
                    names.append(obj.card.name if obj.card else 'Unknown')
                GameAction.objects.create(
                    game=game,
                    action_type='discard',
                    player=game_player,
                    data={'cards': names, 'random': True},
                    display_text=f"{game_player.player.nickname} descartou ao acaso: {', '.join(names)}",
                    turn_number=game.turn_number,
                    phase=game.current_phase
                )
                return {'success': True, 'count': len(names)}

            elif action == 'reveal_hand':
                # Mostra a mao inteira para a mesa
                hand = list(GameObject.objects.filter(
                    game=game, owner=game_player, zone='hand'
                ).select_related('card').order_by('zone_position'))
                if not hand:
                    return {'success': False, 'error': 'Sua mão está vazia'}
                cards = [{
                    'id': str(obj.id),
                    'name': obj.card.name if obj.card else 'Unknown',
                    'image_small': (obj.card.image_small or '') if obj.card else '',
                    'image_normal': (obj.card.image_normal or '') if obj.card else '',
                } for obj in hand]
                GameAction.objects.create(
                    game=game,
                    action_type='reveal',
                    player=game_player,
                    data={'cards': [c['name'] for c in cards], 'zone': 'hand'},
                    display_text=f"{game_player.player.nickname} revelou a mão ({len(cards)} carta{'s' if len(cards) != 1 else ''})",
                    turn_number=game.turn_number,
                    phase=game.current_phase
                )
                return {
                    'success': True,
                    'broadcast_hand': True,
                    'player': game_player.player.nickname,
                    'seat': game_player.seat_position,
                    'cards': cards
                }

            elif action == 'zone_to_library':
                # Cemiterio (ou exilio, ou mao) inteiro de volta para a biblioteca, embaralhando
                zone = data.get('zone')
                if zone not in ('graveyard', 'exile', 'hand'):
                    return {'success': False, 'error': 'Zona invalida'}
                moved = list(GameObject.objects.filter(game=game, owner=game_player, zone=zone))
                returned = 0
                for obj in moved:
                    if obj.is_token:
                        obj.delete()
                        continue
                    obj.zone = 'library'
                    obj.is_tapped = False
                    obj.is_face_down = False
                    obj.is_transformed = False
                    obj.controller = obj.owner
                    obj.save()
                    returned += 1
                library_cards = list(GameObject.objects.filter(game=game, owner=game_player, zone='library'))
                random.shuffle(library_cards)
                for i, card in enumerate(library_cards):
                    card.zone_position = i
                GameObject.objects.bulk_update(library_cards, ['zone_position'])
                zone_name = {'graveyard': 'o cemitério', 'exile': 'o exílio', 'hand': 'a mão'}[zone]
                GameAction.objects.create(
                    game=game,
                    action_type='shuffle_into',
                    player=game_player,
                    data={'zone': zone, 'count': returned},
                    display_text=f"{game_player.player.nickname} embaralhou {zone_name} na biblioteca ({returned} carta{'s' if returned != 1 else ''})",
                    turn_number=game.turn_number,
                    phase=game.current_phase
                )
                return {'success': True, 'count': returned}

            elif action == 'shuffle_library':
                library_cards = list(GameObject.objects.filter(
                    game=game,
                    owner=game_player,
                    zone='library'
                ))
                random.shuffle(library_cards)
                for i, card in enumerate(library_cards):
                    card.zone_position = i
                GameObject.objects.bulk_update(library_cards, ['zone_position'])

                GameAction.objects.create(
                    game=game,
                    action_type='manual',
                    player=game_player,
                    display_text=f"{game_player.player.nickname} embaralhou a biblioteca",
                    turn_number=game.turn_number,
                    phase=game.current_phase
                )
                return {'success': True}

            elif action == 'concede':
                game_player.is_alive = False
                game_player.has_lost = True
                game_player.save()

                GameAction.objects.create(
                    game=game,
                    action_type='concede',
                    player=game_player,
                    display_text=f"{game_player.player.nickname} concedeu",
                    turn_number=game.turn_number,
                    phase=game.current_phase
                )

                game.finish_reason = 'concede'   # MESA-LIMITADA: desistencia vale na hora, nao ha o que desfazer
                self._check_winner(game)
                # PAGINAS: contra a maquina, desistir com mais de um bot vivo encerra a partida
                left = solo_abandoned(game, game_player)
                if left:
                    return {'success': True, 'broadcast_closed': True, 'by': left}
                return {'success': True}

            # ========== NEW LIBRARY MANIPULATION ACTIONS ==========

            elif action == 'scry':
                # Look at top X cards - private action (only sender sees)
                count = to_int(data.get('count'), 1, 1, 10)  # Max 10 cards
                library_cards = list(GameObject.objects.filter(
                    game=game,
                    owner=game_player,
                    zone='library'
                ).select_related('card').order_by('zone_position')[:count])

                cards_data = [{
                    'id': str(c.id),
                    'name': c.card.name,
                    'type_line': c.card.type_line or '',
                    'mana_cost': c.card.mana_cost or '',
                    'oracle_text': c.card.oracle_text or '',
                    'image_normal': c.card.image_normal or '',
                    'image_small': c.card.image_small or ''
                } for c in library_cards]

                GameAction.objects.create(
                    game=game,
                    action_type='scry',
                    player=game_player,
                    data={'count': count},
                    # ASSISTENTES: a mesma janela serve ao surveil (topo ou cemiterio)
                    display_text=f"{game_player.player.nickname} fez {'surveil' if data.get('surveil') is True else 'videncia'} {count}",
                    turn_number=game.turn_number,
                    phase=game.current_phase
                )

                return {'success': True, 'cards': cards_data, 'private': True}

            elif action == 'look_top':
                # Look at top X cards without logging (internal use)
                count = to_int(data.get('count'), 1, 1, 10)
                library_cards = list(GameObject.objects.filter(
                    game=game,
                    owner=game_player,
                    zone='library'
                ).select_related('card').order_by('zone_position')[:count])

                cards_data = [{
                    'id': str(c.id),
                    'name': c.card.name,
                    'type_line': c.card.type_line or '',
                    'mana_cost': c.card.mana_cost or '',
                    'oracle_text': c.card.oracle_text or '',
                    'image_normal': c.card.image_normal or '',
                    'image_small': c.card.image_small or ''
                } for c in library_cards]

                return {'success': True, 'cards': cards_data, 'private': True}

            elif action == 'put_top':
                # Put a card on top of library
                obj_id = data.get('object_id')
                if obj_id == 'library_top':
                    obj = GameObject.objects.filter(
                        game=game, owner=game_player, zone='library'
                    ).order_by('zone_position').first()
                    if not obj:
                        return {'success': False, 'error': 'Sua biblioteca esta vazia'}
                    obj_id = obj.id
                else:
                    obj = GameObject.objects.filter(id=obj_id, game=game).first()
                if not obj:
                    return {'success': False, 'error': 'Object not found'}
                if not can_touch(obj, game_player):
                    return NOT_YOURS

                # Tokens can't go to library - they cease to exist
                if obj.is_token:
                    card_name = obj.token_name
                    obj.delete()
                    GameAction.objects.create(
                        game=game,
                        action_type='zone_change',
                        player=game_player,
                        data={'card': card_name, 'is_token': True},
                        display_text=f"{game_player.player.nickname} destruiu token {card_name}",
                        turn_number=game.turn_number,
                        phase=game.current_phase
                    )
                    return {'success': True, 'token_destroyed': True}

                old_zone = obj.zone
                if old_zone == 'battlefield':   # ALTERAR
                    alterar.leaving(game, obj, 'library')
                    release_links(game, obj.id)
                card_name = obj.card.name if obj.card else 'Unknown'
                # Carta que vem da mao ou da propria biblioteca nao tem o nome divulgado
                shown_name = 'uma carta da mão' if old_zone == 'hand' else ('uma carta da biblioteca' if old_zone == 'library' else card_name)
                if obj.is_face_down and old_zone == 'exile':   # HIDEAWAY
                    shown_name = 'uma carta virada para baixo'
                obj.is_face_down = False

                # Shift all library cards down by 1 to make room at position 0
                library_cards = GameObject.objects.filter(
                    game=game,
                    owner=obj.owner,
                    zone='library'
                ).exclude(id=obj_id).order_by('zone_position')

                library_cards.update(zone_position=F('zone_position') + 1)

                # Place the card at position 0 (top)
                obj.zone = 'library'
                obj.zone_position = 0
                obj.is_tapped = False
                obj.is_transformed = False
                obj.controller = obj.owner
                obj.save()

                GameAction.objects.create(
                    game=game,
                    action_type='put_top',
                    player=game_player,
                    data={'card': shown_name, 'from': old_zone},
                    display_text=f"{game_player.player.nickname} colocou {shown_name} no topo da biblioteca",
                    turn_number=game.turn_number,
                    phase=game.current_phase
                )
                return {'success': True}

            elif action == 'put_bottom':
                # Put a card on bottom of library
                obj_id = data.get('object_id')
                if obj_id == 'library_top':
                    obj = GameObject.objects.filter(
                        game=game, owner=game_player, zone='library'
                    ).order_by('zone_position').first()
                    if not obj:
                        return {'success': False, 'error': 'Sua biblioteca esta vazia'}
                    obj_id = obj.id
                else:
                    obj = GameObject.objects.filter(id=obj_id, game=game).first()
                if not obj:
                    return {'success': False, 'error': 'Object not found'}
                if not can_touch(obj, game_player):
                    return NOT_YOURS

                # Tokens can't go to library - they cease to exist
                if obj.is_token:
                    card_name = obj.token_name
                    obj.delete()
                    GameAction.objects.create(
                        game=game,
                        action_type='zone_change',
                        player=game_player,
                        data={'card': card_name, 'is_token': True},
                        display_text=f"{game_player.player.nickname} destruiu token {card_name}",
                        turn_number=game.turn_number,
                        phase=game.current_phase
                    )
                    return {'success': True, 'token_destroyed': True}

                old_zone = obj.zone
                if old_zone == 'battlefield':   # ALTERAR
                    alterar.leaving(game, obj, 'library')
                    release_links(game, obj.id)
                card_name = obj.card.name if obj.card else 'Unknown'
                # Carta que vem da mao ou da propria biblioteca nao tem o nome divulgado
                shown_name = 'uma carta da mão' if old_zone == 'hand' else ('a carta do topo' if old_zone == 'library' else card_name)
                if obj.is_face_down and old_zone == 'exile':   # HIDEAWAY
                    shown_name = 'uma carta virada para baixo'
                obj.is_face_down = False
                # Get maximum position (bottom of library)
                max_pos = GameObject.objects.filter(
                    game=game,
                    owner=obj.owner,
                    zone='library'
                ).exclude(id=obj.id).order_by('-zone_position').values_list('zone_position', flat=True).first()

                obj.zone = 'library'
                obj.zone_position = (max_pos or 0) + 1
                obj.is_tapped = False
                obj.is_transformed = False
                obj.controller = obj.owner
                obj.save()

                GameAction.objects.create(
                    game=game,
                    action_type='put_bottom',
                    player=game_player,
                    data={'card': shown_name, 'from': old_zone},
                    display_text=f"{game_player.player.nickname} colocou {shown_name} no fundo da biblioteca",
                    turn_number=game.turn_number,
                    phase=game.current_phase
                )
                return {'success': True}

            elif action == 'reveal_card':
                # Reveal a card to all players
                obj_id = data.get('object_id')
                if obj_id == 'library_top':
                    obj = GameObject.objects.filter(
                        game=game, owner=game_player, zone='library'
                    ).select_related('card').order_by('zone_position').first()
                    if not obj:
                        return {'success': False, 'error': 'Sua biblioteca esta vazia'}
                else:
                    obj = GameObject.objects.filter(id=obj_id, game=game).select_related('card').first()
                if not obj:
                    return {'success': False, 'error': 'Object not found'}
                if not can_touch(obj, game_player):
                    return NOT_YOURS

                obj.is_revealed = True
                obj.save()

                card_name = obj.token_name if obj.is_token else (obj.card.name if obj.card else 'Unknown')
                card_image = '' if obj.is_token else (obj.card.image_normal or '' if obj.card else '')

                GameAction.objects.create(
                    game=game,
                    action_type='reveal',
                    player=game_player,
                    data={'card': card_name, 'zone': obj.zone},
                    display_text=(
                        f"{game_player.player.nickname} revelou o topo da biblioteca: {card_name}"
                        if obj.zone == 'library' else f"{game_player.player.nickname} revelou {card_name}"
                    ),
                    turn_number=game.turn_number,
                    phase=game.current_phase
                )

                return {
                    'success': True,
                    'broadcast_reveal': True,
                    'revealed_card': {
                        'id': str(obj.id),
                        'name': card_name,
                        'image_normal': card_image,
                        'player': game_player.player.nickname,
                        'is_token': obj.is_token
                    }
                }

            elif action == 'shuffle_into':
                # Put a card into library and shuffle
                obj_id = data.get('object_id')
                if obj_id == 'library_top':
                    obj = GameObject.objects.filter(
                        game=game, owner=game_player, zone='library'
                    ).order_by('zone_position').first()
                    if not obj:
                        return {'success': False, 'error': 'Sua biblioteca esta vazia'}
                    obj_id = obj.id
                else:
                    obj = GameObject.objects.filter(id=obj_id, game=game).first()
                if not obj:
                    return {'success': False, 'error': 'Object not found'}
                if not can_touch(obj, game_player):
                    return NOT_YOURS

                # Tokens can't go to library - they cease to exist
                if obj.is_token:
                    card_name = obj.token_name
                    obj.delete()
                    GameAction.objects.create(
                        game=game,
                        action_type='zone_change',
                        player=game_player,
                        data={'card': card_name, 'is_token': True},
                        display_text=f"{game_player.player.nickname} destruiu token {card_name}",
                        turn_number=game.turn_number,
                        phase=game.current_phase
                    )
                    return {'success': True, 'token_destroyed': True}

                old_zone = obj.zone
                if old_zone == 'battlefield':   # ALTERAR
                    alterar.leaving(game, obj, 'library')
                    release_links(game, obj.id)
                card_name = obj.card.name if obj.card else 'Unknown'
                if old_zone == 'hand':
                    card_name = 'uma carta da mão'
                elif obj.is_face_down and old_zone == 'exile':   # HIDEAWAY
                    card_name = 'uma carta virada para baixo'
                obj.is_face_down = False

                # Move to library
                obj.zone = 'library'
                obj.is_tapped = False
                obj.is_transformed = False
                obj.controller = obj.owner
                obj.save()

                # Shuffle all library cards
                library_cards = list(GameObject.objects.filter(
                    game=game,
                    owner=obj.owner,
                    zone='library'
                ))
                random.shuffle(library_cards)
                for i, card in enumerate(library_cards):
                    card.zone_position = i
                GameObject.objects.bulk_update(library_cards, ['zone_position'])

                GameAction.objects.create(
                    game=game,
                    action_type='shuffle_into',
                    player=game_player,
                    data={'card': card_name, 'from': old_zone, **self._said_data()},
                    display_text=self._said_text(f"{game_player.player.nickname} embaralhou {card_name} na biblioteca"),
                    turn_number=game.turn_number,
                    phase=game.current_phase
                )
                return {'success': True}

            elif action == 'reorder_scry':
                # Reorder cards after scrying - receives list of {id, position: 'top'|'bottom'}
                order = data.get('order', [])

                if not order:
                    return {'success': True, 'private': True}

                # Separate cards going to top vs bottom
                top_cards = [item for item in order if item.get('position') != 'bottom']
                bottom_cards = [item for item in order if item.get('position') == 'bottom']

                # Get all library cards ordered by position
                library_cards = list(GameObject.objects.filter(
                    game=game,
                    owner=game_player,
                    zone='library'
                ).order_by('zone_position'))

                # Get IDs of cards being reordered
                reorder_ids = {item['id'] for item in order}

                # Remove reordered cards from the middle of the library
                remaining_cards = [c for c in library_cards if str(c.id) not in reorder_ids]

                # Calculate new positions: top_cards first, then remaining, then bottom_cards
                new_position = 0

                # Place top cards first (in order they were added to top)
                for item in top_cards:
                    obj = GameObject.objects.filter(id=item['id'], game=game).first()
                    if obj:
                        obj.zone_position = new_position
                        obj.save()
                        new_position += 1

                # Place remaining library cards
                for card in remaining_cards:
                    card.zone_position = new_position
                    new_position += 1
                GameObject.objects.bulk_update(remaining_cards, ['zone_position'])

                # Place bottom cards last
                for item in bottom_cards:
                    obj = GameObject.objects.filter(id=item['id'], game=game).first()
                    if obj:
                        obj.zone_position = new_position
                        obj.save()
                        new_position += 1

                return {'success': True, 'private': True}

            elif action == 'set_battlefield_row':
                # Move a card to a specific battlefield row
                obj_id = data.get('object_id')
                row = data.get('row')
                obj = GameObject.objects.filter(id=obj_id, game=game, zone='battlefield').first()
                if not obj:
                    return {'success': False, 'error': 'Object not found on battlefield'}
                if not can_touch(obj, game_player):
                    return NOT_YOURS

                obj.battlefield_row = row if row in SHOWN_ROWS else row_for(obj)
                obj.save()
                return {'success': True}

            elif action == 'go_to_phase':
                # Go directly to a specific phase
                target_phase = data.get('phase')
                valid_phases = ['untap', 'upkeep', 'draw', 'main1', 'combat_begin', 'combat_attackers',
                               'combat_blockers', 'combat_damage', 'combat_end', 'main2', 'end', 'cleanup']
                if target_phase not in valid_phases:
                    return {'success': False, 'error': 'Invalid phase'}

                old_phase = game.current_phase
                game.current_phase = target_phase
                save_game(game)
                if target_phase in ('end', 'cleanup'):
                    mesa.turn_ends(game)   # MESA: o que volta na etapa final

                GameAction.objects.create(
                    game=game,
                    action_type='phase_change',
                    player=game_player,
                    data={'from': old_phase, 'to': target_phase},
                    display_text=f"Fase: {game.get_current_phase_display()}",
                    turn_number=game.turn_number,
                    phase=game.current_phase
                )
                return {'success': True, 'phase': target_phase}

            elif action == 'view_library':
                # View entire library - private action
                library_cards = list(GameObject.objects.filter(
                    game=game,
                    owner=game_player,
                    zone='library'
                ).select_related('card').order_by('zone_position'))

                cards_data = [{
                    'id': str(c.id),
                    'name': c.card.name,
                    'type_line': c.card.type_line or '',
                    'mana_cost': c.card.mana_cost or '',
                    'oracle_text': c.card.oracle_text or '',
                    'image_normal': c.card.image_normal or '',
                    'image_small': c.card.image_small or ''
                } for c in library_cards]

                GameAction.objects.create(
                    game=game,
                    action_type='look_top',
                    player=game_player,
                    data={'count': len(library_cards), 'full': True},
                    display_text=f"{game_player.player.nickname} olhou a biblioteca",
                    turn_number=game.turn_number,
                    phase=game.current_phase
                )

                return {'success': True, 'cards': cards_data, 'private': True}

            elif action == 'roll_dice':
                # Roll dice - broadcast to all players
                sides = to_int(data.get('sides'), 20, 2, 1000)
                # O resultado e sorteado aqui; o navegador de quem rola nao decide
                result = random.randint(1, sides)

                GameAction.objects.create(
                    game=game,
                    action_type='dice_roll',
                    player=game_player,
                    data={'sides': sides, 'result': result},
                    display_text=(
                        f"{game_player.player.nickname} jogou a moeda: {'cara' if result == 1 else 'coroa'}"
                        if sides == 2 else f"{game_player.player.nickname} rolou d{sides}: {result}"
                    ),
                    turn_number=game.turn_number,
                    phase=game.current_phase
                )

                return {
                    'success': True,
                    'broadcast_dice': True,
                    'player': game_player.player.nickname,
                    'seat': game_player.seat_position,
                    'sides': sides,
                    'result': result
                }

            elif action == 'set_starting_player':
                # SORTEIO: vale uma vez; o servidor sorteia (o assento e o numero que a tela
                # mandava antes nao sao mais lidos) e so o dono da mesa refaz, no turno 1
                if game.status != 'active':
                    return {'success': False, 'error': 'A partida já terminou: não há mais sorteio de quem começa.'}
                if game.is_limited:   # MESA-LIMITADA
                    return {'success': False, 'error': 'No torneio quem começa já está decidido.'}
                if game.turn_number > 1:
                    # Sortear de novo no meio da partida trocaria de quem e a vez, sem volta
                    return {'success': False, 'error': 'A partida já andou: o sorteio de quem começa só vale no primeiro turno.'}
                saved = _as_dict((game.table_state or {}).get('start'))
                done = isinstance(saved.get('seat'), int)
                redo = done and data.get('redo') is True
                seated = {gp.seat_position: gp for gp in game.players.select_related('player')}
                if done and not redo:
                    first = seated.get(saved.get('seat'))
                    name = first.player.nickname if first else 'alguém'
                    return {'success': False, 'error': f'O sorteio já foi feito: {name} começa.'}
                if redo:
                    owner = seated.get(table_owner_seat(game))
                    if owner is None or owner.id != game_player.id:
                        name = owner.player.nickname if owner else 'o dono da mesa'
                        return {'success': False, 'error': f'Só {name}, que abriu a mesa, pode refazer o sorteio.'}
                alive = sorted(seat for seat, gp in seated.items() if gp.is_alive)
                if not alive:
                    return {'success': False, 'error': 'Não há jogador para sortear.'}
                seat, rolls = roll_for_start(alive)
                roll = rolls[seat]
                player_name = seated[seat].player.nickname
                by = game_player.player.nickname
                count = to_int(saved.get('count'), 0, 0, 9999) + 1 if done else 1

                game.active_player_seat = seat
                save_game(game)
                clock_turn_change(game.id, None)
                start = {'seat': seat, 'roll': roll, 'rolls': {str(key): value for key, value in rolls.items()},
                         'by': by, 'by_seat': game_player.seat_position, 'count': count}
                update_table(game.id, lambda table: table.__setitem__('start', start))

                shown = ', '.join(f'{seated[key].player.nickname} {value}' for key, value in sorted(rolls.items()))
                text = (f"{by} (dono da mesa) refez o sorteio: {player_name} começa, com {roll} ({shown})" if redo
                        else f"{by} sorteou quem começa: {player_name}, com {roll} ({shown})")
                GameAction.objects.create(
                    game=game,
                    action_type='starting_player',
                    player=game_player,
                    data={'seat': seat, 'roll': roll, 'player': player_name, 'rolls': start['rolls'],
                          'by': by, 'redo': bool(redo), 'count': count},
                    display_text=text[:250],
                    turn_number=game.turn_number,
                    phase=game.current_phase
                )

                return {
                    'success': True,
                    'broadcast_starting': True,
                    'player': player_name,
                    'seat': seat,
                    'roll': roll,
                    'start': {'rolls': start['rolls'], 'by': by, 'by_seat': game_player.seat_position, 'redo': bool(redo)},
                }

            elif action == 'copy_object':
                # Copia uma carta ou ficha que esta no campo (de qualquer jogador) como
                # ficha de quem pediu: um jogador cria, os outros copiam.
                source = GameObject.objects.filter(
                    id=data.get('object_id'), game=game, zone='battlefield'
                ).select_related('card').first()
                if not source:
                    return {'success': False, 'error': 'Só dá para copiar o que está no campo de batalha.'}
                if source.is_face_down and not can_touch(source, game_player):
                    return {'success': False, 'error': 'Essa carta está virada para baixo: não dá para copiar sem ela ser revelada.'}
                count = to_int(data.get('count'), 1, 1, 20)

                copied_card = None if (source.is_token and not source.card_id) else source.card
                if copied_card is None:
                    fields = {
                        'token_name': source.token_name, 'token_type': source.token_type,
                        'token_power': source.token_power, 'token_toughness': source.token_toughness,
                        'token_colors': source.token_colors, 'token_abilities': source.token_abilities,
                    }
                else:
                    card = source.card
                    back = bool(card and source.is_transformed and card.back_face_name)
                    fields = {
                        'token_name': clean_text((card.back_face_name if back else card.name.split(' // ')[0]) if card else 'Cópia', 100),
                        'token_type': clean_text(((card.back_face_type_line if back else card.type_line) or '').split(' // ')[0] if card else '', 100),
                        'token_power': clean_text((card.back_face_power if back else card.power) or '' if card else '', 10),
                        'token_toughness': clean_text((card.back_face_toughness if back else card.toughness) or '' if card else '', 10),
                        'token_colors': clean_text((card.colors or '').replace(',', '') if card else '', 50),
                        'token_abilities': clean_text((card.back_face_oracle_text if back else card.oracle_text) or '' if card else '', 500),
                    }
                row = source.battlefield_row if source.battlefield_row in SHOWN_ROWS else row_for(source)

                created = [
                    str(GameObject.objects.create(
                        game=game, card=copied_card, is_token=True, owner=game_player, controller=game_player,
                        zone='battlefield', battlefield_row=row,
                        is_transformed=bool(copied_card and source.is_transformed), **fields
                    ).id)
                    for _ in range(count)
                ]
                from game import hideaway   # HIDEAWAY: a copia tambem esconde a carta dela
                if hideaway.amounts(hideaway.text_of(source)):
                    for entry in GameObject.objects.select_related('card').filter(id__in=created):
                        hideaway.entered(game, entry)
                if copied_card is not None:   # ALTERAR: a copia tambem entra com lealdade, defesa ou capitulo I
                    for entry in GameObject.objects.select_related('card', 'controller').filter(id__in=created):
                        alterar.entered(game, entry)
                # PENDENCIAS: copia de ficha oficial leva a arte junto
                source_art = token_art_of(game.table_state, source.id) if copied_card is None else None
                if source_art:
                    save_token_art(game.id, created, source_art)
                count_text = f"{count}x " if count > 1 else ""
                GameAction.objects.create(
                    game=game,
                    action_type='create_token',
                    player=game_player,
                    data={'token_name': fields['token_name'], 'count': count, 'copy_of': str(source.id),
                          **self._token_play(game, fields['token_name'], (source.card.image_small or '') if copied_card else '')},
                    display_text=(
                        f"{game_player.player.nickname} criou {count_text}ficha de cópia de {fields['token_name']}"
                        if copied_card else f"{game_player.player.nickname} copiou {count_text}{fields['token_name']}"
                    ),
                    turn_number=game.turn_number,
                    phase=game.current_phase
                )
                return {'success': True, 'token_ids': created}

            elif action == 'create_token':
                # Create token(s) on the battlefield
                token_name = clean_text(data.get('token_name'), 100) or 'Token'
                token_type = clean_text(data.get('token_type'), 100) or 'Creature Token'
                token_power = clean_text(data.get('token_power'), 10)
                token_toughness = clean_text(data.get('token_toughness'), 10)
                token_colors = clean_text(data.get('token_colors'), 50)
                token_abilities = clean_text(data.get('token_abilities'), 500)
                count = to_int(data.get('count'), 1, 1, 50)
                is_tapped = bool(data.get('is_tapped', False))
                row = data.get('row', 'creatures')
                if row not in SHOWN_ROWS:
                    row = 'creatures'

                created_tokens = []
                for _ in range(count):
                    token = GameObject.objects.create(
                        game=game,
                        card=None,
                        is_token=True,
                        token_name=token_name,
                        token_type=token_type,
                        token_power=token_power,
                        token_toughness=token_toughness,
                        token_colors=token_colors,
                        token_abilities=token_abilities,
                        owner=game_player,
                        controller=game_player,
                        zone='battlefield',
                        battlefield_row=row,
                        is_tapped=is_tapped
                    )
                    created_tokens.append(str(token.id))

                # PENDENCIAS: arte da ficha oficial (so endereco de imagem do Scryfall)
                token_image = clean_token_image(data.get('token_image'))
                if token_image:
                    save_token_art(game.id, created_tokens, {
                        'n': token_image, 's': clean_token_image(data.get('token_image_small')) or token_image})

                count_text = f"{count}x " if count > 1 else ""
                GameAction.objects.create(
                    game=game,
                    action_type='create_token',
                    player=game_player,
                    data={'token_name': token_name, 'count': count, **self._token_play(game, token_name, token_image)},
                    display_text=f"{game_player.player.nickname} criou {count_text}{token_name}",
                    turn_number=game.turn_number,
                    phase=game.current_phase
                )

                return {'success': True, 'token_ids': created_tokens}

            return {'success': False, 'error': 'Unknown action'}

        except Exception:
            # O detalhe fica no registro do servidor; o navegador recebe so o aviso
            log.exception('erro na acao "%s" da partida %s, assento %s', action, self.game_id, self.seat)
            return {'success': False, 'error': GENERIC_ERROR}

    def _check_winner(self, game):
        alive = game.players.filter(is_alive=True)
        if alive.count() == 1:
            winner = alive.first()
            winner.has_won = True
            winner.save()
            game.winner = winner
            game.status = 'finished'
            game.finished_at = timezone.now()
            save_game(game)
            replay_frame(game, 'end')   # REPLAY: a mesa como ficou
        elif game.is_limited and game.status == 'finished' and game.winner_id and not alive.exists():
            # MESA-LIMITADA: quem tinha vencido tambem caiu no mesmo golpe: empate
            game.players.update(has_won=False)
            game.winner = None
            save_game(game)
            replay_frame(game, 'end')

    # ------------------------------------------------------------ MESA-LIMITADA
    def _limited_lose(self, game, author, target, kind):
        """Derrota pela regra na partida de draft: 10 de veneno, comprar sem grimorio."""
        from game.models import GameAction
        said = {'poison': 'chegou a 10 marcadores de veneno', 'library': 'não tem mais cartas na biblioteca'}[kind]
        GameAction.objects.create(
            game=game, action_type='manual', player=author, data={'rule_loss': kind, 'loser': target.seat_position},
            display_text=f"{target.player.nickname} {said} e perdeu", turn_number=game.turn_number, phase=game.current_phase)
        target.is_alive = False
        target.has_lost = True
        target.save()
        self._check_winner(game)

    def _limited_action(self, action, data, game, game_player):
        """MESA-LIMITADA: empate combinado e confirmacao do resultado."""
        from game import limited
        from game.models import GameAction
        seat, nick = game_player.seat_position, game_player.player.nickname
        rival = game.players.select_related('player').exclude(id=game_player.id).first()
        if action == 'match_confirm':
            if game.status != 'finished':
                return {'success': False, 'error': 'A partida ainda não terminou.'}
            # Quem perdeu confirma; contra bot, ou no empate, qualquer um dos dois
            if game.winner_id == game_player.id and not rival.player.is_bot:
                return {'success': False, 'error': f'Quem confirma é {rival.player.nickname}. Ou espere alguns segundos.'}
            limited.confirm(game)
            return {'success': True}
        if game.status == 'finished':
            return {'success': False, 'error': 'Esta partida já terminou.'}
        if rival.player.is_bot:
            return {'success': False, 'error': 'O bot não combina empate.'}
        offer = _as_dict((game.table_state or {}).get('draw_offer'))
        standing = offer.get('seat') if offer.get('turn') == game.turn_number else None
        op = data.get('op')

        def say(text):
            GameAction.objects.create(game=game, action_type='manual', player=game_player, data={'draw_offer': op},
                                      display_text=text, turn_number=game.turn_number, phase=game.current_phase)

        def put(value):
            update_table(self.game_id, lambda table: table.__setitem__('draw_offer', value))
        if op == 'offer' and standing != rival.seat_position:
            if standing != seat:
                put({'seat': seat, 'turn': game.turn_number})
                say(f'{nick} propôs empate')
            return {'success': True}
        if op in ('offer', 'accept') and standing == rival.seat_position:
            put(None)
            limited.finish(game, None, reason='draw', text=f'{rival.player.nickname} e {nick} combinaram o empate')
            return {'success': True}
        if op == 'refuse' and standing is not None:
            put(None)
            say(f'{nick} recusou o empate' if standing != seat else f'{nick} retirou a proposta de empate')
            return {'success': True}
        return {'success': False, 'error': 'A proposta de empate não vale mais.'}

    def _revive_player(self, game, target):
        """Desfaz uma eliminacao; se ela tinha encerrado a partida, reabre."""
        target.is_alive = True
        target.has_lost = False
        target.save()

        if game.status == 'finished':
            game.players.filter(has_won=True).update(has_won=False)
            game.winner = None
            game.finished_at = None
            game.status = 'active'
            save_game(game)

    def _advance_turn(self, game, game_player):
        """Passa o turno ao proximo jogador vivo e desvira as permanentes dele."""
        from game.models import GameObject, GameAction

        alive_players = list(game.players.filter(is_alive=True).order_by('seat_position'))
        if not alive_players:
            return {'success': False, 'error': 'No alive players'}

        mesa.turn_ends(game)   # MESA: quem pulou a etapa final na tela recebe agora o que voltava nela
        # O proximo vivo depois do assento da vez (vale tambem quando quem estava na vez acabou de sair),
        # com os turnos extras e os pulados (realtime/mesa.py)
        active = mesa.next_active(game, alive_players)

        replay_frame(game, 'turn')   # REPLAY: a mesa no fim do turno, antes de qualquer mudanca
        old_seat = game.active_player_seat
        game.active_player_seat = active.seat_position
        game.turn_number += 1
        game.current_phase = 'untap'
        save_game(game)
        clock_turn_change(game.id, old_seat)
        lost = mesa.turn_began(game, active, old_seat, game.turn_number - 1)   # MESA: volta de fase antes de desvirar
        # PENDENCIAS: as setas valem para o turno em que foram desenhadas
        steady = {'turn': game.turn_number, 'ids': steady_ids(game, active)}

        def turn_marks(table):
            change_arrows(table, 'clear')
            table['steady'] = steady
        update_table(game.id, turn_marks)

        # Reset lands played
        game.players.update(lands_played_this_turn=0)

        # Desvirar permanentes do jogador ativo (menos as que uma aura segura viradas)
        try:
            from engine.bonus import kept_tapped
            held = kept_tapped(game.id, active.id)
        except Exception:
            log.exception('partida %s: falha ao conferir as auras que seguram virado', game.id)
            held = []
        if 'untap' not in lost:
            # ALTERAR: atordoamento (gasto agora) e "nao desvira"
            held = list(dict.fromkeys([*held, *alterar.stay_tapped(game, active.seat_position, game.turn_number - 1, old_seat)]))
            GameObject.objects.filter(
                game=game,
                controller=active,
                zone='battlefield',
                is_tapped=True
            ).exclude(id__in=held).update(is_tapped=False)

        GameAction.objects.create(
            game=game,
            action_type='turn_change',
            player=game_player,
            display_text=f"Turno {game.turn_number} - {active.player.nickname}",
            data={'held': held} if held else {},
            turn_number=game.turn_number,
            phase=game.current_phase
        )
        alterar.turned(game, active)   # ALTERAR: prazos e capitulos
        # CONFORTO: quem pediu compra automatica recebe a carta do turno aqui, na mesma
        # transacao do passar de turno (duas abas ou um reenvio nao compram duas vezes)
        if 'draw' not in lost:
            self._conforto_turn_start(game, active)
        self._autopay_turn_start(game)   # AUTOPAY: a mana que sobrou na reserva nao passa de turno
        if game.kind == 'solo':   # TREINO: turno para onde da para voltar
            from treino.tables import mark_turn
            mark_turn(game)
        return {'success': True, 'turn': game.turn_number, 'active_seat': game.active_player_seat}

    # ------------------------------------------------------------ CONFORTO
    def _conforto_turn_start(self, game, active):
        """CONFORTO: compra a carta do turno para quem ligou a compra automatica."""
        from game.models import Game, GameObject, GameAction
        table = Game.objects.filter(id=game.id).values_list('table_state', flat=True).first() or {}
        prefs = _as_dict(_as_dict(table.get('prefs')).get(str(active.seat_position)))
        if prefs.get('auto_draw') is not True:
            return False
        top = GameObject.objects.filter(
            game=game, owner=active, zone='library'
        ).select_related('card').order_by('zone_position').first()
        if top is None:
            # Biblioteca vazia: ninguem sai da partida sozinho (mesma regra de "Comprar")
            return False
        top.zone = 'hand'
        top.save()
        GameAction.objects.create(
            game=game,
            action_type='draw',
            player=active,
            data={'card': top.card.name if top.card else '', 'auto': True},
            display_text=f"{active.player.nickname} comprou a carta do turno (automático)",
            turn_number=game.turn_number,
            phase=game.current_phase
        )
        return True

    def _bonus_action(self, action, data, game, game_player):
        """BONUS: numero que o jogador poe a mao numa criatura e tipo ou cor escolhida para um hino.

        O ajuste e guardado como diferenca: marcador ou anexo que vier depois continua somando."""
        from game.models import GameAction, GameObject
        from engine.bot.view import read_table
        obj = GameObject.objects.filter(id=data.get('object_id'), game=game, zone='battlefield').select_related(
            'card').first() if _ID_RE.fullmatch(str(data.get('object_id') or '')) else None
        if not obj:
            return {'success': False, 'error': 'A carta não está no campo'}
        if not can_touch(obj, game_player):
            return NOT_YOURS
        key, nick = str(obj.id), game_player.player.nickname

        def log_line(text):
            GameAction.objects.create(
                game=game, action_type='manual', player=game_player, data={action: key},
                display_text=text[:250], turn_number=game.turn_number, phase=game.current_phase)

        def save(name, value):
            def change(table):
                saved = {card: item for card, item in _as_dict(table.get(name)).items() if card != key}
                before = _as_dict(table.get(name)).get(key)
                if value is not None:
                    saved[key] = value
                table[name] = saved
                return before
            return update_table(self.game_id, change)

        if action == 'pt_choice':
            value = clean_text(data.get('value'), 30).strip()
            if value and not re.fullmatch(r"[A-Za-z][A-Za-z' -]*", value):
                return {'success': False, 'error': 'Escreva o tipo em inglês, como está na carta'}
            value = value[:1].upper() + value[1:]
            if save('pt_choice', value or None) != (value or None):
                names = {'W': 'branco', 'U': 'azul', 'B': 'preto', 'R': 'vermelho', 'G': 'verde'}
                log_line(f"{nick} escolheu {names.get(value, value)} para {public_name(obj)}" if value
                         else f"{nick} apagou a escolha de {public_name(obj)}")
            return {'success': True}

        if data.get('clear'):
            if save('pt_manual', None) is not None:
                log_line(f"{nick} tirou o ajuste de poder e resistência de {public_name(obj)}")
            return {'success': True}
        perm = read_table(game).perm(key)
        if perm is None or not perm.is_creature:
            return {'success': False, 'error': 'Essa carta não é uma criatura agora'}
        power = to_int(data.get('power'), None, 0, 999)
        toughness = to_int(data.get('toughness'), None, -99, 999)
        if power is None or toughness is None:
            return {'success': False, 'error': 'Número inválido'}
        entry = {'p': power - perm.raw[0], 't': toughness - perm.raw[1]}
        if data.get('turn'):
            entry['turn'] = game.turn_number
        same = not entry['p'] and not entry['t'] and not perm.doubt
        if save('pt_manual', None if same else entry) != (None if same else entry):
            log_line(f"{nick} ajustou {public_name(obj)} para {power}/{toughness}" + (' neste turno' if data.get('turn') else ''))
        return {'success': True}

    def _conforto_action(self, action, data, game, game_player):
        """CONFORTO: acoes do pacote conforto de jogo. Cada jogador so mexe no que e dele."""
        from game.models import Game, GamePlayer, GameObject, GameAction
        seat = game_player.seat_position
        seat_key = str(seat)
        nick = game_player.player.nickname

        def log(kind, text, extra=None):
            GameAction.objects.create(
                game=game, action_type=kind, player=game_player, data=extra or {},
                display_text=text[:250], turn_number=game.turn_number, phase=game.current_phase
            )

        def id_list(raw, limit):
            """So ids bem formados, sem repetir, na ordem em que vieram."""
            ids = []
            for item in (raw if isinstance(raw, list) else [])[:limit]:
                if isinstance(item, str) and _ID_RE.fullmatch(item) and item not in ids:
                    ids.append(item)
            return ids

        if action == 'named_counter':
            # Marcador do proprio jogador com nome (energia, radiacao...), visto por todos
            kind = data.get('kind')
            if not isinstance(kind, str) or kind not in NAMED_COUNTERS:
                return {'success': False, 'error': 'Marcador desconhecido'}
            delta = to_int(data.get('delta'), 0, -1000, 1000)
            rename = kind == 'other' and data.get('name') is not None
            new_name = clean_text(data.get('name'), NAMED_OTHER_MAX) if rename else ''

            def change_named(table):
                everyone = dict(_as_dict(table.get('named')))
                mine = dict(_as_dict(everyone.get(seat_key)))
                old = to_int(mine.get(kind), 0, 0, 9999)
                new = max(0, min(9999, old + delta))
                old_name = clean_text(mine.get('other_name'), NAMED_OTHER_MAX)
                mine[kind] = new
                if rename:
                    mine['other_name'] = new_name
                everyone[seat_key] = mine
                table['named'] = everyone
                return old, new, old_name
            old, new, old_name = update_table(self.game_id, change_named)
            other_name = new_name if rename else old_name
            label = (other_name or 'marcador livre') if kind == 'other' else NAMED_COUNTERS[kind]
            if rename and new_name != old_name and new_name:
                log('counter_change', f"{nick} chamou o marcador livre de {new_name}", {'target': nick, 'named': kind})
            if new != old:
                log('counter_change', f"{nick}: {label} {old} -> {new}",
                    {'target': nick, 'named': kind, 'old': old, 'new': new})
            return {'success': True, 'seat': seat, 'kind': kind, 'value': new}

        if action == 'set_pref':
            pref = data.get('pref')
            if not isinstance(pref, str) or pref not in PLAYER_PREFS:
                return {'success': False, 'error': 'Preferência desconhecida'}
            value = data.get('value') is True

            def change_pref(table):
                everyone = dict(_as_dict(table.get('prefs')))
                mine = dict(_as_dict(everyone.get(seat_key)))
                before = mine.get(pref) is True
                mine[pref] = value
                everyone[seat_key] = mine
                table['prefs'] = everyone
                return before
            before = update_table(self.game_id, change_pref)
            if before != value:
                log('manual', f"{nick} {'ligou' if value else 'desligou'} a compra automática no começo do turno",
                    {'pref': pref, 'value': value})
            return {'success': True, 'pref': pref, 'value': value}

        if action == 'mulligan':
            # London: a mao inteira volta para a biblioteca, embaralha e compra 7, numa jogada so.
            # A contagem fica gravada; as cartas do fundo sao escolhidas em 'mulligan_keep'.
            seated = game.players.count()
            hand = list(GameObject.objects.filter(game=game, owner=game_player, zone='hand'))
            for obj in hand:
                obj.zone = 'library'
                obj.is_tapped = False
                obj.is_transformed = False
                obj.is_revealed = False
                obj.controller = game_player
            GameObject.objects.bulk_update(hand, ['zone', 'is_tapped', 'is_transformed', 'is_revealed', 'controller'])
            library = list(GameObject.objects.filter(game=game, owner=game_player, zone='library'))
            if not library:
                return {'success': False, 'error': 'Você não tem cartas para embaralhar.'}
            random.shuffle(library)
            drawn = 0
            for position, card in enumerate(library):
                card.zone_position = position
                if position < MULLIGAN_HAND:
                    card.zone = 'hand'
                    drawn += 1
            GameObject.objects.bulk_update(library, ['zone_position', 'zone'])

            def change_mull(table):
                everyone = dict(_as_dict(table.get('mull')))
                count = to_int(_as_dict(everyone.get(seat_key)).get('count'), 0, 0, 99) + 1
                owed = max(0, min(drawn, count - mulligan_free(seated)))
                everyone[seat_key] = {'count': count, 'kept': owed == 0}
                table['mull'] = everyone
                return count, owed
            count, owed = update_table(self.game_id, change_mull)
            cost = (f"se ficar com a mão, devolve {plural(owed, 'carta', 'cartas')} ao fundo" if owed else 'grátis')
            log('shuffle_into',
                f"{nick} fez o {count}º mulligan: embaralhou a mão na biblioteca e comprou {drawn} ({cost})",
                {'mulligan': count, 'count': len(hand), 'owed': owed})
            return {'success': True, 'count': count, 'owed': owed, 'drawn': drawn}

        if action == 'mulligan_keep':
            # Fica com a mao: devolve ao fundo, na ordem escolhida, as cartas que a contagem pede
            seated = game.players.count()
            table = Game.objects.filter(id=game.id).values_list('table_state', flat=True).first() or {}
            saved = _as_dict(_as_dict(table.get('mull')).get(seat_key))
            if game.is_limited and not saved.get('count') and not saved.get('kept'):
                # MESA-LIMITADA: ficar com a primeira mao tambem e dito a mesa (o adversario espera por isso)
                def keep_first(table):
                    table['mull'] = {**_as_dict(table.get('mull')), seat_key: {'count': 0, 'kept': True}}
                update_table(self.game_id, keep_first)
                log('manual', f"{nick} ficou com a mão inicial", {'mulligan': 0})
                return {'success': True, 'returned': 0}
            if saved.get('kept') or not saved.get('count'):
                return {'success': False, 'error': 'Não há mulligan esperando a sua decisão.'}
            hand = {str(obj.id): obj for obj in GameObject.objects.filter(game=game, owner=game_player, zone='hand')}
            owed = mulligan_owed(saved, seated, len(hand))
            ids = id_list(data.get('object_ids'), MULLIGAN_HAND + 5)
            if len(ids) != owed or any(card_id not in hand for card_id in ids):
                return {'success': False,
                        'error': f"Escolha {plural(owed, 'carta', 'cartas')} da sua mão para devolver ao fundo."}
            last = GameObject.objects.filter(
                game=game, owner=game_player, zone='library'
            ).order_by('-zone_position').values_list('zone_position', flat=True).first()
            position = (last if last is not None else -1) + 1
            moved = []
            for card_id in ids:
                obj = hand[card_id]
                obj.zone = 'library'
                obj.zone_position = position
                obj.is_tapped = False
                obj.is_revealed = False
                position += 1
                moved.append(obj)
            GameObject.objects.bulk_update(moved, ['zone', 'zone_position', 'is_tapped', 'is_revealed'])

            def keep_hand(table):
                everyone = dict(_as_dict(table.get('mull')))
                everyone[seat_key] = {**_as_dict(everyone.get(seat_key)), 'kept': True}
                table['mull'] = everyone
            update_table(self.game_id, keep_hand)
            log('put_bottom',
                f"{nick} ficou com a mão e devolveu {plural(owed, 'carta', 'cartas')} ao fundo da biblioteca",
                {'mulligan': to_int(saved.get('count'), 0, 0, 99), 'count': owed})
            return {'success': True, 'returned': owed}

        if action == 'respond':
            # "Respondo" e "sem resposta": so comunicacao, nao trava nada e nada vai ao banco
            kind = data.get('kind')
            if kind in (None, ''):
                kind = ''
            elif not isinstance(kind, str) or kind not in RESPONSE_KINDS:
                return {'success': False, 'error': 'Resposta desconhecida'}
            if not game_player.is_alive:
                return {'success': False, 'error': 'Você já saiu desta partida.'}
            game_key = str(game.id)
            current = (game.turn_number, game.current_phase, game.active_player_seat)
            entry = _responses.get(game_key)
            if not entry or entry['at'] != current:
                entry = {'at': current, 'seats': {}}
            before = entry['seats'].get(seat_key)
            if kind:
                entry['seats'][seat_key] = kind
            else:
                entry['seats'].pop(seat_key, None)
            if game_key not in _responses and len(_responses) >= RESPONSE_GAMES_KEPT:
                _responses.pop(next(iter(_responses)))
            _responses[game_key] = entry
            result = {'success': True, 'kind': kind}
            now = time.monotonic()
            if kind == 'respond' and before != 'respond' and now - getattr(self, '_last_respond', -1e9) >= RESPOND_ALERT_SECONDS:
                self._last_respond = now
                log('manual', f"{nick}: respondo!", {'respond': True})
                result['conforto_notice'] = {'kind': 'respond', 'seat': seat, 'nickname': nick}
            return result

        if action == 'declare_attack':
            # Marca permanentes do proprio jogador como atacando um oponente (ou tira a marca)
            from game import gente   # GENTE
            ids = id_list(data.get('object_ids'), 100)
            if not ids:
                return {'success': False, 'error': 'Escolha as criaturas que vão atacar.'}
            target = None
            if data.get('target_seat') is not None:
                target = GamePlayer.objects.select_related('player').filter(
                    game=game, seat_position=to_int(data.get('target_seat'), -1, -1, 20)).first()
                if not target or target.id == game_player.id:
                    return {'success': False, 'error': 'Escolha outro jogador para atacar.'}
                if not target.is_alive:
                    return {'success': False, 'error': f"{target.player.nickname} já saiu da partida."}
            mine = {str(obj.id): obj for obj in GameObject.objects.filter(
                game=game, id__in=ids, zone='battlefield', controller=game_player).select_related('card')}
            if len(mine) != len(ids):
                return {'success': False, 'error': 'Só dá para atacar com o que você controla no campo.'}
            prey, error = duelo.prey_of(game, seat, target, data.get('target_object'))   # DUELO: planeswalker ou batalha
            if error:
                return {'success': False, 'error': error}
            old_phase = game.current_phase
            if target and game.active_player_seat == seat and old_phase not in ('combat_attackers', 'combat_blockers', 'combat_damage'):
                # Atacar na propria vez leva a mesa para "Atacantes": e por ali que o servidor
                # sabe quando o combate acabou e tira as marcas
                game.current_phase = 'combat_attackers'
                save_game(game)
                log('phase_change', f"Fase: {game.get_current_phase_display()}", {'from': old_phase, 'to': game.current_phase})
            target_seat = target.seat_position if target else None

            def change_attacks(table):
                by = attacks_now(table, game.turn_number, old_phase)
                changed = 0
                at = duelo.aims(table, game.turn_number)   # DUELO
                for card_id in ids:
                    if by.get(card_id) != target_seat or at.get(card_id) != (prey.id if prey else None):
                        changed += 1
                    if target_seat is None:
                        by.pop(card_id, None)
                    else:
                        by[card_id] = target_seat
                    at.pop(card_id, None)
                    if prey:
                        at[card_id] = prey.id
                at = {card_id: aim for card_id, aim in at.items() if card_id in by}
                table['attacks'] = {'turn': game.turn_number, 'phase': game.current_phase, 'by': by, **({'at': at} if at else {})}
                return changed
            changed = update_table(self.game_id, change_attacks)
            if changed:
                names = [public_name(mine[card_id]) for card_id in ids]
                shown = ', '.join(names[:6]) + ('...' if len(names) > 6 else '')
                if target:
                    log('attack', f"{nick} atacou {duelo.prey_name(prey, target)} com {shown}",
                        {'attackers': names, 'defender': target.player.nickname,
                         **({} if gente.has_bots(game.table_state) else gente.play(
                             'attack', marks=[gente.mark_of(mine[card_id], seat) for card_id in ids][:gente.MARKS_MAX]))})
                else:
                    log('attack', f"{nick} tirou do ataque: {shown}", {'attackers': names, 'defender': None})
            return {'success': True, 'attacking': changed, 'notices': duelo.warnings(self.game_id, seat, target_seat, ids) if changed and target else []}

        return {'success': False, 'error': 'Unknown action'}

    # ------------------------------------------------------------ AUTOPAY
    def _autopay_turn_start(self, game):
        """AUTOPAY: passou o turno, a reserva de todo mundo esvazia (e o registro diz o que sobrou)."""
        from game.models import GameAction, GamePlayer
        from engine.assist.plan import clean_pool, pool_text

        def empty(table):
            saved = _as_dict(table.get('mana'))
            left = {seat: clean_pool(pool) for seat, pool in saved.items() if any(clean_pool(pool).values())}
            if saved:
                table['mana'] = {}
            return left
        left = update_table(game.id, empty) or {}
        for seat, pool in left.items():
            owner = GamePlayer.objects.select_related('player').filter(
                game=game, seat_position=to_int(seat, -1, -1, 20)).first()
            if owner is None:
                continue
            GameAction.objects.create(
                game=game, action_type='manual', player=owner, data={'mana_pool': {}, 'emptied': pool},
                display_text=f"A reserva de mana de {owner.player.nickname} esvaziou: sobrou {pool_text(pool)}",
                turn_number=game.turn_number, phase=game.current_phase
            )

    def _autopay_action(self, action, data, game, game_player):
        """AUTOPAY: acoes do Assistente de Jogo. Cada jogador so mexe no que e dele."""
        from game.models import GameObject, GameAction
        from accounts.models import PlayerProfile
        from engine import assist
        from engine.assist import table as assist_table
        from engine.assist.costs import TYPES
        from engine.assist.plan import build_preview, clean_pool, clean_request, pool_text
        seat = game_player.seat_position
        seat_key = str(seat)
        nick = game_player.player.nickname

        def log(kind, text, extra=None):
            GameAction.objects.create(
                game=game, action_type=kind, player=game_player, data=extra or {},
                display_text=text[:250], turn_number=game.turn_number, phase=game.current_phase
            )

        def refuse(code, error, **extra):
            # 'private': a tela do Auto-Pay trata a recusa no proprio painel, sem o aviso geral
            return {'success': False, 'private': True, 'code': code, 'error': error, **extra}

        if action == 'assist_set':
            from engine.assist import board
            module = data.get('module')
            if not isinstance(module, str) or module not in assist.MODULE_KEYS:
                return {'success': False, 'error': 'Módulo desconhecido'}
            if module not in assist.AVAILABLE_KEYS:
                return {'success': False, 'error': 'Esse módulo do assistente ainda não está disponível.'}
            value = data.get('value') is True
            profile = PlayerProfile.objects.select_for_update().get(id=game_player.player_id)
            before = assist.is_enabled(profile.assist, module, any(item.get('bot') for item in board.flags(game.id).values()))
            profile.assist = assist.set_module(profile.assist, module, value)
            profile.save(update_fields=['assist'])
            if before != value:
                name = next(item['name'] for item in assist.MODULES if item['key'] == module)
                log('manual', f"{nick} {'ligou' if value else 'desligou'} o {name} (Assistente de Jogo)",
                    {'assist': module, 'value': value})
            return {'success': True, 'module': module, 'value': value}

        if action == 'mana_pool':
            # Ajuste a mao da propria reserva: quem paga sem o assistente ou deixa mana flutuando
            clear = data.get('clear') is True
            mana = data.get('mana')
            delta = to_int(data.get('delta'), 0, -99, 99)
            if not clear and (not isinstance(mana, str) or mana not in TYPES or not delta):
                return {'success': False, 'error': 'Mana desconhecida'}

            def change_pool(table):
                everyone = dict(_as_dict(table.get('mana')))
                before = clean_pool(everyone.get(seat_key))
                after = {kind: 0 for kind in TYPES} if clear else dict(before)
                if not clear:
                    after[mana] = max(0, min(99, before[mana] + delta))
                everyone[seat_key] = after
                table['mana'] = everyone
                return before, after
            before, after = update_table(self.game_id, change_pool)
            if before != after:
                shown = pool_text(after) or 'vazia'
                log('manual', f"{nick} ajustou a reserva de mana: {shown}", {'mana_pool': after})
            return {'success': True, 'seat': seat, 'pool': after}

        if action == 'mana_color':
            # A cor que o jogador escolheu quando a permanente entrou (Coldsteel Heart, Utopia Sprawl):
            # a mesa nao tem como saber, entao o dono diz. Vazio apaga.
            from engine.assist.costs import COLORS
            target_id = data.get('object_id')
            color = data.get('color') if data.get('color') in COLORS else ''
            target = GameObject.objects.select_related('card').filter(
                id=target_id, game=game, zone='battlefield').first() if isinstance(target_id, str) and _ID_RE.fullmatch(target_id) else None
            if target is None or target.is_face_down or target.controller_id != game_player.id:
                return refuse('gone', 'Essa carta não está no seu campo.')
            target_key = str(target.id)

            def change_color(table):
                saved = {key: value for key, value in _as_dict(table.get('mana_colors')).items() if value in COLORS}
                before = saved.get(target_key, '')
                if color:
                    saved[target_key] = color
                else:
                    saved.pop(target_key, None)
                if len(saved) > 400:
                    saved = dict(list(saved.items())[-400:])
                table['mana_colors'] = saved
                return before
            before = update_table(self.game_id, change_color)
            if before != color:
                names = {'W': 'branco', 'U': 'azul', 'B': 'preto', 'R': 'vermelho', 'G': 'verde'}
                shown = public_name(target)
                log('manual', f"{nick} marcou a cor escolhida de {shown}: {names[color]}" if color
                    else f"{nick} apagou a cor escolhida de {shown}", {'mana_color': target_key, 'color': color})
            return {'success': True, 'object_id': target_key, 'color': color}

        # ---- previa e confirmacao do pagamento
        object_id = data.get('object_id')
        if not isinstance(object_id, str) or not _ID_RE.fullmatch(object_id):
            return refuse('gone', 'Carta desconhecida.')
        request = clean_request(data)
        req = to_int(data.get('req'), 0, 0, 10 ** 9)
        key = data.get('key')
        keys_of = (str(game.id), seat)
        if action == 'autopay_confirm':
            # Antes de tudo: o segundo clique chega quando a carta ja saiu da mao
            if not isinstance(key, str) or not _CID_RE.fullmatch(key):
                return refuse('bad_key', 'Pedido de pagamento inválido.', req=req)
            if key in _autopay_keys.get(keys_of, ()):
                return refuse('duplicate', 'Esse pagamento já foi feito.', req=req)

        def read_preview():
            obj = GameObject.objects.select_related('card').filter(id=object_id, game=game).first()
            if obj is None or assist_table.spell_of(obj, game_player) is None:
                return None, None, None
            found = assist_table.gather(game, game_player, obj, amounts=request['amounts'], steps=True)
            preview = build_preview(found['spell'], request, found['pool'], found['sources'],
                                    rules=found['rules'], life=found['life'], identity=found['identity'],
                                    blockers=found['blockers'], no_life=found['no_life'], steps=True, needs=found['needs'])
            preview.update(rev=found['rev'], warnings=found['warnings'], unrecognized=found['unrecognized'],
                           cost_warnings=found['cost_warnings'], partial=found['partial'],
                           alt_costs=found['alt_costs'], held=found['held'], zone=obj.zone, req=req,
                           boosters=found['boosters'], ask_color=found['ask_color'])
            return obj, found, preview

        obj, found, preview = read_preview()
        if preview is None:
            return refuse('gone', 'Essa carta não está mais num lugar de onde você possa conjurá-la.', req=req)

        if action == 'autopay_preview':
            return {'success': True, 'private': True, 'preview': preview, 'req': req}

        # autopay_confirm
        if data.get('rev') != preview['rev'] or data.get('sig') != preview['sig']:
            # A mesa mudou entre a previa e a confirmacao (outra aba, outro aparelho, vida,
            # reserva...): nada e aplicado e a tela recebe a previa nova para o jogador conferir
            return refuse('stale', AUTOPAY_STALE, preview=preview, req=req)
        plan = preview.get('plan')
        if preview.get('manual') or plan is None:
            return refuse('manual', 'Esta carta pede pagamento manual.', preview=preview, req=req)
        if preview.get('invalid_sources'):
            return refuse('invalid', 'Uma das fontes escolhidas não pode ser usada.', preview=preview, req=req)
        if not plan['payable']:
            return refuse('unpayable', 'As fontes escolhidas não pagam o custo.', preview=preview, req=req)
        if plan['lethal'] and data.get('lethal_ok') is not True:
            return refuse('lethal', 'Este pagamento leva a sua vida a zero.', preview=preview, req=req)
        row = data.get('row') if data.get('row') in SHOWN_ROWS else None
        face = found['spell']['faces'][preview['face']]

        def step(name, payload):
            # As mesmas acoes que o jogador faria a mao: mesmas regras, mesmo registro
            result = self._execute_game_action(name, payload)
            if not (isinstance(result, dict) and result.get('success')):
                raise AutopayAbort(name)
            return result

        try:
            with transaction.atomic():
                autopay_apply_taps(step, plan, seat)
                pool_after = clean_pool(plan['pool_after'])

                def change_pool(table):
                    everyone = dict(_as_dict(table.get('mana')))
                    everyone[seat_key] = pool_after
                    table['mana'] = everyone
                update_table(self.game_id, change_pool)
                move = {'object_id': object_id, 'zone': 'battlefield'}
                if row:
                    move['row'] = row
                step('move_card', move)
                cost = preview['cost']
                if face.is_back or cost['alt'] == 'disturb':
                    step('flip_card', {'object_id': object_id})
                names = [tap['name'] for tap in plan['taps']]
                text = f"{nick} pagou {plan['mana_used']} por {face.name} com o Auto-Pay"
                how = list(cost['chosen']) + ([f"Delve {cost['delve']['value']}"] if cost['delve'] and cost['delve']['value'] else [])
                if obj.zone == 'graveyard':
                    how.insert(0, 'do cemitério')
                if how:
                    text += f" ({', '.join(how)})"

                def listed(taps):
                    # Fontes iguais juntas ("3 Island"): a linha diz tudo sem ser cortada
                    counted = {}
                    for tap in taps:
                        counted[tap['name']] = counted.get(tap['name'], 0) + 1
                    parts = [name if amount == 1 else f'{amount} {name}' for name, amount in counted.items()]
                    rest = sum(list(counted.values())[12:])
                    return ', '.join(parts[:12]) + (f' e mais {rest}' if rest else '')
                turned = [tap for tap in plan['taps'] if not tap.get('after') and not tap.get('helper')]
                helped = [tap for tap in plan['taps'] if tap.get('helper')]
                gone = [tap for tap in plan['taps'] if tap.get('after') == 'sacrifice']
                exiled = [tap for tap in plan['taps'] if tap.get('after') == 'exile']
                done_parts = []
                if turned:
                    done_parts.append('virou ' + listed(turned))
                if helped:
                    done_parts.append(('convocou com ' if helped[0]['helper'] == 'convoke' else 'improvisou com ') + listed(helped))
                if gone:
                    done_parts.append('sacrificou ' + listed(gone))
                if exiled:
                    done_parts.append('exilou da mão ' + listed(exiled))
                if done_parts:
                    text += ': ' + '; '.join(done_parts)
                if plan['pool_used']:
                    text += f" (usou {pool_text(plan['pool_used'])} da reserva)"
                if plan['life_loss']:
                    text += f" e perdeu {plan['life_loss']} de vida"
                log('cast_spell', text, {
                    'autopay': True, 'card': face.name, 'cost': plan['mana_used'], 'sources': names,
                    'life': plan['life_loss'], 'pool_used': plan['pool_used'], 'mana_pool': pool_after,
                })
        except AutopayAbort as failed:
            log_text = 'pagamento do Auto-Pay desfeito na partida %s, assento %s: falhou "%s"'
            logging.getLogger('realtime.game').warning(log_text, self.game_id, seat, failed)
            return refuse('failed', 'Não foi possível concluir o pagamento. Nada foi alterado.', req=req)
        done = _autopay_keys.setdefault(keys_of, [])
        done.append(key)
        del done[:-AUTOPAY_KEYS_KEPT]
        while len(_autopay_keys) > RESPONSE_GAMES_KEPT * 6:
            _autopay_keys.pop(next(iter(_autopay_keys)))
        return {'success': True, 'req': req, 'paid': {
            'card': face.name, 'taps': len(plan['taps']), 'life': plan['life_loss'], 'pool': pool_after}}

    # ------------------------------------------------------------ ASSISTENTES
    def _assistentes_before(self, action, data):
        """ASSISTENTES: antes de uma jogada que pode disparar lembrete, guarda o que so se sabe antes."""
        from engine.assist import board
        if action not in board.WATCHED or not self.player_id:
            return None
        try:
            seat_flags = board.flags(self.game_id)
            if not board.any_on(seat_flags, 'triggers', 'counters'):
                return None
            from game.models import Game, GamePlayer
            game = Game.objects.filter(id=self.game_id).first()
            game_player = GamePlayer.objects.filter(game_id=self.game_id, player_id=self.player_id).first()
            if game is None or game_player is None:
                return None
            data = data if isinstance(data, dict) else {}
            return {'flags': seat_flags, 'game': game, 'player': game_player,
                    'ctx': board.before(action, data, game, game_player)}
        except Exception:
            log.exception('assistentes: falha antes da acao "%s" da partida %s', action, self.game_id)
            return None

    def _assistentes_after(self, action, data, result, held):
        """ASSISTENTES: depois de uma jogada que deu certo, gera os lembretes que ela dispara.

        Um erro aqui nunca desfaz a jogada: fica no registro do servidor e a mesa segue sem o lembrete.
        """
        from engine.assist import board
        if not (isinstance(result, dict) and result.get('success')):
            return
        try:
            if action == 'assist_set':
                if result.get('module') in board.MODULES:
                    with transaction.atomic():
                        self._assistentes_toggled(result['module'])
                return
            if action in board.TURN_ACTIONS:
                contra.turn_over(self.game_id)   # CONTRA: o que era "ate o fim do turno" e o que foi incitado
            if held is None:
                return
            with transaction.atomic():
                game, events, turned = board.after(action, data if isinstance(data, dict) else {}, result,
                                                   held['ctx'], held['game'], held['player'])
                if any(event.get('kind') in ('cast', 'draw') for event in events):
                    # "second spell each turn": a mesa conta as magicas e as compras de cada um no turno
                    counted_turn = game.turn_number
                    update_table(self.game_id, lambda table: board.count_events(table, events, counted_turn))
                fresh = board.event_reminders(game, events, held['flags'])
                if turned:
                    fresh = board.phase_reminders(game, held['flags']) + fresh
                fresh = pedidos.without_settled(self.game_id, fresh)   # PEDIDOS: o bot ja respondeu esta pergunta
                if not fresh and not turned:
                    return
                turn = game.turn_number
                # a vez que acabou era de um bot: o que disparou nela segue para o turno seguinte
                carry = board.carried_from(held['flags'], (held['ctx'] or {}).get('active')) if turned else None

                def change(table):
                    board.drop_old(table, turn, carry=carry)
                    board.merge_reminders(table, fresh, turn)
                update_table(self.game_id, change)
        except Exception:
            log.exception('assistentes: falha depois da acao "%s" da partida %s', action, self.game_id)

    def _assistentes_toggled(self, module):
        """ASSISTENTES: o jogador ligou ou desligou um modulo: os lembretes dele acompanham na hora."""
        from game.models import Game
        from engine.assist import board
        board.forget_flags()   # a preferencia e do perfil: vale para qualquer partida em que ele esteja
        if module not in ('triggers', 'counters') or self.seat is None:
            return
        seat_flags = board.flags(self.game_id, fresh=True)
        game = Game.objects.get(id=self.game_id)
        fresh = board.current_reminders(game, seat_flags, self.seat)
        seat, turn = self.seat, game.turn_number

        def change(table):
            board.drop_old(table, turn, seat=seat, modules=(module,))
            board.merge_reminders(table, fresh, turn)
        update_table(self.game_id, change)

    def _assistentes_run(self, action, data):
        """ASSISTENTES: uma jogada feita por dentro de outra (passo de uma confirmacao), com os lembretes."""
        held = self._assistentes_before(action, data)
        result = self._execute_game_action(action, data)
        self._assistentes_after(action, data, result, held)
        return result

    def _assistentes_action(self, action, data, game, game_player):
        """ASSISTENTES: habilidades ativadas, lembretes de gatilho e marcadores. Cada um so mexe no que e dele."""
        from game.models import Game, GameObject, GameAction, GamePlayer
        from engine import assist
        from engine.assist import abilities as assist_abilities, board, counters as assist_counters
        from engine.assist import effects as assist_effects
        from engine.assist.costs import TYPES
        from engine.assist.plan import clean_pool, mana_text
        seat = game_player.seat_position
        seat_key = str(seat)
        nick = game_player.player.nickname
        req = to_int(data.get('req'), 0, 0, 10 ** 9)
        seat_flags = board.flags(game.id)
        with_bots = any(item.get('bot') for item in seat_flags.values())
        enabled = assist.clean_assist(game_player.player.assist, with_bots)

        def log_line(kind, text, extra=None):
            GameAction.objects.create(
                game=game, action_type=kind, player=game_player, data=extra or {},
                display_text=text[:250], turn_number=game.turn_number, phase=game.current_phase
            )

        def refuse(code, error, **extra):
            # 'private': a tela do assistente trata a recusa no proprio painel, sem o aviso geral
            return {'success': False, 'private': True, 'code': code, 'error': error, 'req': req, **extra}

        def step(name, payload):
            # As mesmas acoes que o jogador faria a mao: mesmas regras, mesmo registro, mesmos lembretes
            result = self._assistentes_run(name, payload)
            if not (isinstance(result, dict) and result.get('success')):
                raise AutopayAbort(name)
            return result

        def my_permanent(object_id):
            if not isinstance(object_id, str) or not _ID_RE.fullmatch(object_id):
                return None
            found = GameObject.objects.select_related('card').filter(id=object_id, game=game, zone='battlefield').first()
            if found is None or found.is_face_down or found.controller_id != game_player.id:
                return None
            return found

        boosts = []       # Hardened Scales, Doubling Season...: lidos da mesa uma vez, quando o primeiro marcador e posto
        put_events = []   # marcadores postos por esta confirmacao: disparam "whenever one or more counters are put on..."

        def boost_of(counter, amount, target=None, target_seat=None):
            """Quantos marcadores entram de verdade, contando o que esta na mesa."""
            if not boosts:
                boosts.append(board.count_boosts(game))
            total, names, sure = board.boosted(boosts[0], seat, counter, amount, obj=target, seat=target_seat)
            if names:
                said = ' e '.join(dict.fromkeys(names))
                line = f"{said}: {amount} marcador{'' if amount == 1 else 'es'} {'virou' if amount == 1 else 'viraram'} {total}" if sure \
                    else f"{said} mudam a quantidade de marcadores: confira, a mesa pôs {amount}"
                if line not in told:
                    told.append(line)
            return total

        def tokens_of(amount, described):
            """Quantas fichas nascem de verdade, contando Parallel Lives e parecidas."""
            total, names, others = board.token_total(game, seat, amount, described)
            lines = []
            if names:
                lines.append(f"{' e '.join(dict.fromkeys(names))}: {amount} ficha{'' if amount == 1 else 's'} "
                             f"{'virou' if amount == 1 else 'viraram'} {total}")
            if others:
                lines.append(f"{' e '.join(dict.fromkeys(others))} muda{'' if len(set(others)) == 1 else 'm'} as fichas criadas: faça essa parte à mão")
            told.extend(line for line in lines if line not in told)
            return total

        def copy_tokens(card, amount):
            info = board.face(card)
            left = tokens_of(amount, '%s %s' % (info['name'], info['type_line']))
            for start in range(0, min(left, 100), 20):
                step('copy_object', {'object_id': str(card.id), 'count': min(left - start, 20)})

        def flush_counters():
            """Os gatilhos de "marcador posto" do que esta confirmacao fez."""
            if not put_events:
                return
            made = board.event_reminders(Game.objects.get(id=game.id), put_events, board.flags(game.id))
            if made:
                update_table(self.game_id, lambda saved: board.merge_reminders(saved, made, game.turn_number))

        def change_counter(target, counter, delta=0, value=None, note=''):
            if delta > 0 and value is None and counter != 'lore':
                delta = boost_of(counter, delta, target=target)
            target.refresh_from_db(fields=['counters'])
            counters = dict(target.counters or {})
            old = to_int(counters.get(counter), 0, 0, 9999)
            new = max(0, min(9999, old + delta if value is None else value))
            if new == old:
                return old, new
            counters[counter] = new
            target.counters = counters
            target.save(update_fields=['counters'])
            name = public_name(target)
            moved = abs(new - old)
            many = '' if moved == 1 else 'es'
            if new > old and not target.is_face_down:
                put_events.append({'kind': 'counter', 'seat': target.controller.seat_position, 'id': str(target.id), 'name': name,
                                   'thing': board.thing(target, board.face(target)), 'by': seat, 'counter': counter, 'amount': moved, 'total': new})
            if new > old:
                text = f"{nick} pôs {moved} marcador{many} {assist_effects.counter_name(counter)} em {name}"
            else:
                text = f"{nick} tirou {moved} marcador{many} {assist_effects.counter_name(counter)} de {name}"
            log_line('counter_change', f"{text} ({old} -> {new}){note}",
                     {'card': name, 'counter': counter, 'add': new > old, 'old': old, 'new': new, 'assist': True})
            return old, new

        def add_mana(produced):
            def change_pool(table):
                everyone = dict(_as_dict(table.get('mana')))
                pool = clean_pool(everyone.get(seat_key))
                for mana in produced:
                    if mana in TYPES:
                        pool[mana] = min(99, pool[mana] + 1)
                everyone[seat_key] = pool
                table['mana'] = everyone
                return pool
            pool = update_table(self.game_id, change_pool)
            log_line('manual', f"{nick} gerou {mana_text(produced)} para a reserva de mana", {'mana_pool': pool})

        told = []      # recados da jogada para quem confirmou ("pedido enviado a Fulano", "dano letal")

        def give_named(target_seat, kind, amount):
            """Marcador com nome (radiacao) em outro jogador."""
            holder = GamePlayer.objects.select_related('player').filter(game=game, seat_position=target_seat).first()
            if holder is None or kind not in NAMED_COUNTERS:
                raise AutopayAbort('target')

            def give(table):
                everyone = dict(_as_dict(table.get('named')))
                named = dict(_as_dict(everyone.get(str(target_seat))))
                old = to_int(named.get(kind), 0, 0, 9999)
                named[kind] = min(9999, old + amount)
                everyone[str(target_seat)] = named
                table['named'] = everyone
                return old, named[kind]
            old, new = update_table(self.game_id, give)
            log_line('counter_change', f"{holder.player.nickname}: {NAMED_COUNTERS[kind]} {old} -> {new}",
                     {'target': holder.player.nickname, 'named': kind, 'old': old, 'new': new})

        def on_card(effect, source_name, source=None):
            """Efeito em uma carta escolhida ('target' = id). Carta de outro jogador so ele mexe: vira pedido."""
            read = assist_effects.Effect.from_dict(effect)
            chosen = GameObject.objects.select_related('card', 'controller__player', 'owner__player').filter(
                id=effect['target'], game=game, zone__in=('battlefield', 'graveyard', 'hand', 'exile')).first()
            if read is None or chosen is None or (chosen.zone == 'exile') != (read.kind == assist_effects.PLAY_EXILED) or chosen.zone == 'hand' and (
                    read.kind != assist_effects.PUT or chosen.owner_id != game_player.id):
                raise AutopayAbort('target')
            name = public_name(chosen)
            object_id = str(chosen.id)
            kind = read.kind
            if kind == assist_effects.PLAY_EXILED:
                step('move_card', {'object_id': object_id, 'zone': 'battlefield', 'target_seat': seat})
                return
            if kind == assist_effects.COUNTER_ON:
                change_counter(chosen, read.counter, delta=read.amount)
                return
            if kind in (assist_effects.HIT, assist_effects.PLAYER_LOSE):
                info = board.face(chosen)
                types = ('Creature',) if chosen.is_face_down else board.front_types(info['type_line'])
                log_line('damage', f"{source_name} causou {read.amount} de dano em {name}", {'assist': True, 'card': name})
                if 'Planeswalker' in types:
                    if 'loyalty' not in (chosen.counters or {}) and str(info['loyalty']).isdigit():
                        chosen.counters = dict(chosen.counters or {}, loyalty=int(info['loyalty']))
                        chosen.save(update_fields=['counters'])
                    if 'loyalty' in (chosen.counters or {}):
                        change_counter(chosen, 'loyalty', delta=-read.amount)
                if 'Battle' in types and 'defense' in (chosen.counters or {}):
                    change_counter(chosen, 'defense', delta=-read.amount)
                if 'Creature' in types:
                    entry = update_table(self.game_id, lambda saved: board.add_end_of_turn(
                        saved, game.turn_number, object_id, damage=read.amount))
                    now = bonus_perm(game.id, object_id)   # BONUS: a resistencia de agora, com anexos e hinos
                    toughness = now.toughness if now is not None and not now.unknown else None
                    if toughness is not None and entry.get('dmg', 0) >= toughness:
                        from engine.bot.seats import is_bot_gp
                        if is_bot_gp(chosen.controller_id) and not now.has('indestructible'):
                            # carta de bot: nao ha a quem avisar, ela morre agora
                            home = chosen.is_commander and not game.is_limited and is_bot_gp(chosen.owner_id)
                            step('move_card', {'object_id': object_id, 'zone': 'command' if home else 'graveyard'})
                            told.append(f"{name} levou dano letal e morreu")
                        else:
                            told.append(f"{name} levou dano letal ({entry['dmg']} de {toughness})")
                return
            if kind == assist_effects.PUMP:
                pump(read, [chosen], source_name)
                return
            if kind == assist_effects.COPY:
                copy_tokens(chosen, read.amount)
                return
            if kind == assist_effects.ATTACH:
                if source is None:
                    raise AutopayAbort('attach')
                step('attach', {'object_id': str(source.id), 'target_id': object_id})
                return
            if kind == assist_effects.PUT:
                step('move_card', {'object_id': object_id, 'zone': 'battlefield', 'put': True})
                if read.dest == 'tapped' and step('tap_card', {'object_id': object_id}).get('is_tapped') is not True:
                    raise AutopayAbort('tap_card')
                return
            if not can_touch(chosen, game_player):
                holder = chosen.owner if chosen.zone == 'graveyard' else chosen.controller
                said = assist_effects.describe_on(read, name)
                if kind != assist_effects.CONTROL and board.flags(game.id).get(holder.seat_position, {}).get('triggers'):
                    ask = board.ask_reminder(game, holder.seat_position, nick, chosen, said, read, source_name)
                    update_table(self.game_id, lambda saved: board.merge_reminders(saved, [ask], game.turn_number))
                    told.append(f"pedido enviado a {holder.player.nickname}: {said}")
                else:
                    told.append(f"{holder.player.nickname} precisa resolver à mão: {said}")
                log_line('manual', f"{nick} escolheu {name}, de {holder.player.nickname}: {said}", {'assist': True, 'card': name})
                return
            if kind == assist_effects.CONTROL:
                was = chosen.controller.seat_position
                step('move_card', {'object_id': object_id, 'zone': 'battlefield', 'target_seat': seat})
                if read.word and was != seat:
                    contra.hold(game, source.id if source is not None else object_id, object_id, 'eot' if read.word == 'eot' else 'control', was)
                    told.append(f"{name} volta para quem controlava {'no fim do turno' if read.word == 'eot' else 'quando esta carta sair do campo'}")
                return
            if kind in (assist_effects.TAP, assist_effects.UNTAP):
                wanted = kind == assist_effects.TAP
                if chosen.is_tapped != wanted and step('tap_card', {'object_id': object_id}).get('is_tapped') is not wanted:
                    raise AutopayAbort('tap_card')
                return
            if kind == assist_effects.RECUR:
                if read.dest in ('top', 'bottom'):
                    step('put_' + read.dest, {'object_id': object_id})
                    return
                step('move_card', {'object_id': object_id, 'zone': 'hand' if read.dest == 'hand' else 'battlefield'})
                if read.dest == 'tapped' and step('tap_card', {'object_id': object_id}).get('is_tapped') is not True:
                    raise AutopayAbort('tap_card')
                if 'transformed' in read.words:
                    step('flip_card', {'object_id': object_id})
                return
            if kind == assist_effects.BLINK:
                step('move_card', {'object_id': object_id, 'zone': 'exile'})
                step('move_card', {'object_id': object_id, 'zone': 'battlefield'})
                return
            zone = {assist_effects.DESTROY: 'graveyard', assist_effects.SACRIFICE: 'graveyard', assist_effects.EXILE: 'exile', assist_effects.BOUNCE: 'hand'}.get(kind)
            if zone is None:
                raise AutopayAbort(str(kind))
            if chosen.is_commander and zone != 'hand':
                from engine.bot.seats import is_bot_gp
                if is_bot_gp(chosen.owner_id):
                    zone = 'command'     # o bot sempre leva o comandante dele de volta
                else:
                    told.append(f"{name} é comandante: o dono pode levá-lo para a zona de comando")
            if with_bots and kind != assist_effects.SACRIFICE:
                from engine.bot import instant, seats as bot_seats
                if bot_seats.is_bot_gp(chosen.controller_id):
                    how = {assist_effects.DESTROY: 'destroy', assist_effects.EXILE: 'exile', assist_effects.BOUNCE: 'bounce'}[kind]
                    shield = instant.save_perm(game.id, chosen.controller.seat_position, object_id, how)
                    if shield:
                        told.append(f"{chosen.controller.player.nickname} respondeu com {shield}: {name} ficou no campo")
                        return
            step('move_card', {'object_id': object_id, 'zone': zone})
            if zone == 'exile' and read.word == 'until' and source is not None and not chosen.is_token and with_bots:
                contra.hold(game, source.id, object_id, 'exile', chosen.controller.seat_position)
                told.append(f"{name} volta quando {source_name} sair do campo")

        def people(read, target, source_name, source):
            """Cada jogador, ou o escolhido, faz a parte dele. Eu e o bot na hora; outro humano recebe o pedido."""
            everyone = {item.seat_position: item for item in GamePlayer.objects.filter(
                game=game, is_alive=True).select_related('player')}
            if read.dest:
                seats = [each for each in everyone if read.dest == 'each' or (each == seat) == (read.dest == 'me')]
            else:
                seats = [target]
            info = {'name': source_name, 'image': board.face(source)['image'] if source is not None else ''}
            fresh = []
            for each in sorted(seats):
                holder = everyone.get(each)
                if holder is None:
                    raise AutopayAbort('target')
                who = holder.player.nickname
                if read.word == 'exile_grave' and (each == seat or holder.player.is_bot):
                    gone = GameObject.objects.filter(game=game, owner=holder, zone='graveyard').update(zone='exile')
                    log_line('zone_change', f"{nick} exilou o cemitério de {who} ({gone} carta{'' if gone == 1 else 's'}): {source_name}",
                             {'from': 'graveyard', 'to': 'exile', 'assist': True})
                elif each == seat and read.word in ('draw', 'mill', 'exile_top'):
                    apply_effect(assist_effects.own_part(read).as_dict(), None, 0, source_name)
                elif each == seat and read.word in ('discard', 'discard_random'):
                    told.append(f"agora é com você: descartar {read.amount}")
                elif holder.player.is_bot:
                    exiled = contra.bot_does(game, holder, read)
                    if exiled and read.words:
                        contra.play_reminders(game, seat, source, exiled, 'keep' in read.words)
                elif read.word == 'sacrifice' and not board.aim_choices(game, holder, assist_effects.own_part(read), limit=1):
                    told.append(f"{'você' if each == seat else who} não tem o que sacrificar")
                elif each == seat or board.flags(game.id).get(each, {}).get('triggers'):
                    fresh.append(board.ask_player(game, each, nick, info, source.id if source is not None else game.id, read, source_name))
                    if each != seat:
                        told.append(f"pedido enviado a {who}")
                else:
                    told.append(f"{who} resolve à mão a parte dele")
            if fresh:
                update_table(self.game_id, lambda saved: board.merge_reminders(saved, fresh, game.turn_number))

        def pump(read, objects, source_name):
            """Bonus e palavras-chave ate o fim do turno: uma etiqueta na carta, que vence sozinha na virada."""
            if not objects:
                return
            power, toughness = (int(value) for value in (read.size or '+0/+0').split('/'))

            def change(saved):
                return [board.add_end_of_turn(saved, game.turn_number, item.id, power=power, toughness=toughness, keywords=read.words)
                        for item in objects]
            entries = update_table(self.game_id, change)
            names = ', '.join(public_name(item) for item in objects[:6]) + (f" e mais {len(objects) - 6}" if len(objects) > 6 else '')
            log_line('manual', f"{names}: {assist_effects.gain_text(read)} até o fim do turno ({source_name})", {'assist': True})
            for item, entry in zip(objects, entries):
                now = board.body_of(item, entry)[1]
                if toughness < 0 and now is not None and now <= entry.get('dmg', 0):
                    told.append(f"{public_name(item)} ficou sem resistência")
            if any(flag.get('bot') for flag in board.flags(game.id).values()):
                # partida contra a maquina: o combate do bot soma o mesmo bonus
                from engine.bot.effects import pump_perm
                for item in objects:
                    pump_perm(self.game_id, item.id, game.turn_number, power, toughness,
                              [word for word in read.words if word not in ('creature', 'saddled', 'regenerate')])

        def aimed_at(position, effect, read, source, asked):
            """O alvo de um efeito de lembrete: (escolhido ou None, pode ficar sem?)."""
            if effect.get('card'):
                zone = 'graveyard' if ' graveyard' in read.aim else 'exile' if read.kind == assist_effects.PLAY_EXILED else 'battlefield'
                found = GameObject.objects.filter(id=str(effect['card']), game=game, zone=zone, is_token__in=(
                    [False] if zone == 'graveyard' else [False, True])).exists()
                return (str(effect['card']) if found else None), False
            seats = assist_effects.player_choices(read.who, seat, seats_alive(), asked['ev']) if read.who else []
            cards = [card['id'] for card in board.aim_choices(game, game_player, read, source, ev=asked['ev'])] if read.aim else []
            chosen = asked['targets'].get(str(position))
            if isinstance(chosen, bool) or not isinstance(chosen, (int, str)) or chosen not in seats and chosen not in cards:
                chosen = seats[0] if len(seats) == 1 and not read.aim else None
            return chosen, bool(read.aim) and (read.optional or read.aim.startswith('up to'))

        def apply_effect(effect, target, pick=0, source_name='Efeito'):
            kind = effect.get('kind')
            amount = to_int(effect.get('amount'), 0, -999, 999)
            if effect.get('per'):
                # "for each Goblin you control": a mesa conta agora, depois do que os efeitos de antes fizeram
                count = board.measure(game, game_player, str(effect['per']), target)
                if count is None:
                    raise AutopayAbort('per')
                told.append(f"contou {count} ({assist_effects.per_label(str(effect['per']))})")
                amount = max(-999, min(999, amount * count))
                effect = {**effect, 'amount': amount}
                del effect['per']
                if kind == assist_effects.MANA:
                    effect['options'] = [list(option) * min(count, 99) for option in effect.get('options') or []]
                if kind == assist_effects.PUMP:
                    effect['size'] = '/'.join('%+d' % (int(side) * count) for side in str(effect.get('size') or '+0/+0').split('/'))
                elif amount == 0:
                    return
            if effect.get('aim') and isinstance(effect.get('target'), str):
                on_card(effect, source_name, target)
            elif kind == assist_effects.UNTAP and effect.get('word') == 'all':
                read = assist_effects.Effect.from_dict(effect)
                others = False
                for each in board.pump_targets(game, game_player, read, target):
                    if not each.is_tapped:
                        continue
                    if not can_touch(each, game_player):
                        others = True
                    elif step('tap_card', {'object_id': str(each.id)}).get('is_tapped') is not False:
                        raise AutopayAbort('tap_card')
                if others:
                    told.append('cada um dos outros jogadores desvira as dele')
            elif effect.get('word') == 'host' and kind != assist_effects.PUMP:
                found = board.pump_targets(game, game_player, assist_effects.Effect.from_dict(effect), target)
                if not found:
                    raise AutopayAbort('host')
                on_card({**effect, 'aim': assist_effects.THAT_CARD, 'target': str(found[0].id)}, source_name, target)
            elif kind == assist_effects.PUMP:
                read = assist_effects.Effect.from_dict(effect)
                pump(read, board.pump_targets(game, game_player, read, target), source_name)
            elif kind == assist_effects.DRAW:
                for _ in range(amount):
                    step('draw_card', {})
            elif kind == assist_effects.GAIN:
                step('change_life', {'target_seat': seat, 'delta': amount})
            elif kind == assist_effects.LOSE:
                step('change_life', {'target_seat': seat, 'delta': -amount})
            elif kind == assist_effects.MILL:
                step('mill', {'count': amount})
            elif kind == assist_effects.MANA:
                options = [option for option in effect.get('options') or [] if isinstance(option, (list, tuple))]
                if not options:
                    raise AutopayAbort('mana')
                add_mana(list(options[max(0, min(pick, len(options) - 1))]))
            elif kind == assist_effects.COUNTER:
                if target is None:
                    raise AutopayAbort('counter')
                if effect.get('word') == 'adapt':
                    target.refresh_from_db(fields=['counters'])
                    if to_int((target.counters or {}).get('+1/+1'), 0, 0, 9999) > 0:
                        told.append('já tem marcador +1/+1: nada a pôr')
                        return
                change_counter(target, str(effect.get('counter') or ''), delta=amount)
            elif kind == assist_effects.PEOPLE:
                people(assist_effects.Effect.from_dict(effect), effect.get('target'), source_name, target)
            elif kind in (assist_effects.PLAYER_LOSE, assist_effects.PLAYER_GAIN):
                chosen = effect.get('target')
                if not isinstance(chosen, int) or isinstance(chosen, bool):
                    raise AutopayAbort('target')
                if str(effect.get('word') or '').startswith('half_'):
                    life = max(0, GamePlayer.objects.get(game=game, seat_position=chosen).life)
                    amount = (life + (effect['word'] == 'half_up')) // 2
                sign = 1 if kind == assist_effects.PLAYER_GAIN else -1
                step('change_life', {'target_seat': chosen, 'delta': sign * abs(amount)})
            elif kind == assist_effects.OPP_LOSE:
                others = GamePlayer.objects.filter(game=game, is_alive=True).exclude(id=game_player.id)
                for other_seat in others.order_by('seat_position').values_list('seat_position', flat=True):
                    step('change_life', {'target_seat': other_seat, 'delta': -abs(amount)})
            elif kind == assist_effects.TOKEN:
                wanted = effect.get('token') if isinstance(effect.get('token'), dict) else None
                if not wanted or amount < 1:
                    raise AutopayAbort('token')
                amount = tokens_of(amount, '%s %s' % (wanted.get('token_name') or '', wanted.get('token_type') or ''))
                for start in range(0, min(amount, 300), 50):
                    step('create_token', dict(wanted, count=min(amount - start, 50)))
            elif kind == assist_effects.COPY:
                if target is None:
                    raise AutopayAbort('copy')
                copy_tokens(target, max(1, amount))
            elif kind == assist_effects.LEVEL:
                if target is None:
                    raise AutopayAbort('level')
                change_counter(target, 'level', value=amount)
            elif kind == assist_effects.SAC_SELF:
                if target is None:
                    raise AutopayAbort('sacrifice')
                step('move_card', {'object_id': str(target.id), 'zone': 'graveyard'})
            elif kind == assist_effects.UNTAP_SELF:
                if target is None:
                    raise AutopayAbort('untap')
                target.refresh_from_db(fields=['is_tapped'])
                if target.is_tapped and step('tap_card', {'object_id': str(target.id)}).get('is_tapped') is not False:
                    raise AutopayAbort('tap_card')
            elif kind == assist_effects.TRANSFORM:
                if target is None:
                    raise AutopayAbort('transform')
                step('flip_card', {'object_id': str(target.id)})
            elif kind == assist_effects.COUNTER_EACH and effect.get('aim'):
                read = assist_effects.Effect.from_dict(effect)
                others = False
                for each in board.pump_targets(game, game_player, read, target):
                    have = to_int((each.counters or {}).get(read.counter), 0, 0, 9999)
                    if read.dest == 'double' and not have:
                        continue
                    if can_touch(each, game_player):
                        change_counter(each, read.counter, delta=have * read.amount if read.dest == 'double' else read.amount)
                    else:
                        others = True
                if others:
                    told.append('cada um dos outros jogadores põe os marcadores nas dele')
            elif kind == assist_effects.PLAYER_COUNTER:
                word = str(effect.get('word') or '')
                if effect.get('dest'):
                    seats = [each for each, alive in seats_alive() if alive and (effect['dest'] == 'each' or each != seat)]
                else:
                    seats = [effect.get('target')]
                for each in seats:
                    if not isinstance(each, int) or isinstance(each, bool):
                        raise AutopayAbort('target')
                    total = boost_of(word, amount, target_seat=each)
                    if word == 'poison':
                        step('poison', {'target_seat': each, 'delta': total})
                    else:
                        give_named(each, word, total)
            elif kind == assist_effects.COUNTER_EACH:
                counter = str(effect.get('counter') or '')
                for each in board.controlled(game, game_player, str(effect.get('word') or 'creature'), skip=target):
                    change_counter(each, counter, delta=amount)
            elif kind == assist_effects.EXILE_TOP:
                for _ in range(amount):
                    step('move_card', {'object_id': 'library_top', 'zone': 'exile'})
            elif kind == assist_effects.MONARCH:
                step('set_title', {'title': 'monarch', 'seat': seat})
            elif kind == assist_effects.NAMED:
                word = str(effect.get('word') or '')
                step('named_counter', {'kind': word, 'delta': boost_of(word, amount, target_seat=seat)})
            else:
                raise AutopayAbort(str(kind))

        def seats_alive():
            return list(GamePlayer.objects.filter(game=game).order_by('seat_position').values_list('seat_position', 'is_alive'))

        def used(key):
            return key in _autopay_keys.get((str(game.id), seat), ())

        def remember(key):
            done = _autopay_keys.setdefault((str(game.id), seat), [])
            done.append(key)
            del done[:-AUTOPAY_KEYS_KEPT]
            while len(_autopay_keys) > RESPONSE_GAMES_KEPT * 6:
                _autopay_keys.pop(next(iter(_autopay_keys)))

        def my_reminders():
            table = Game.objects.filter(id=game.id).values_list('table_state', flat=True).first() or {}
            return contra.mark(board.shown_reminders(table, seat, game.turn_number), board.flags(game.id))

        module = ASSISTENTES_MODULE[action]
        if game_player.player.is_bot:
            enabled = {}     # bot nao tem tela: nem previa, nem sugestao, nem lembrete
        if module is not None and not enabled.get(module):
            return refuse('off', 'Esse módulo do Assistente de Jogo está desligado nas suas configurações.')
        confirming = action in ASSISTENTES_UNDO
        key = data.get('key')
        if confirming:
            # Antes de tudo: o segundo clique (ou o reenvio) chega quando a mesa ja mudou
            if not isinstance(key, str) or not _CID_RE.fullmatch(key):
                return refuse('bad_key', 'Pedido inválido.')
            if used(key):
                return refuse('duplicate', 'Isso já foi feito.')

        # ---------------------------------------------------- habilidades ativadas
        if module == 'abilities':
            obj = my_permanent(data.get('object_id'))
            if obj is None:
                return refuse('gone', 'Essa carta não está mais no seu campo.')
            if action == 'ability_list':
                info, rows = board.ability_rows(obj)
                return {'success': True, 'private': True, 'req': req, 'object_id': str(obj.id),
                        'name': info['name'], 'image': info['image'], 'abilities': rows}
            info, offered = board.abilities_of(obj)
            index = to_int(data.get('index'), -1, -1, 2000)
            ability = next((item for item in offered if item.index == index), None)
            if ability is None:
                return refuse('gone', 'Essa habilidade não existe mais nesta carta.')
            perm, found, blocked, rev = board.ability_context(game, game_player, obj, ability)
            preview = assist_abilities.build_preview(
                ability, perm, data, found['pool'], found['sources'], life=found['life'], identity=found['identity'],
                blockers=found['blockers'], no_life=found['no_life'], blocked=blocked,
                players=seats_alive(), seat=seat,
                aims=board.aim_lists(game, game_player, ability.for_x(to_int(data.get('x'), 0, 0, 99)).effects, obj, leaves=(
                    ability.has(assist_abilities.SAC_SELF) or ability.has(assist_abilities.EXILE_SELF))))
            preview.update(rev=rev, req=req, effect_shown=board.shown(ability.effect_text, info['name']),
                           cost_shown=board.shown(ability.cost_text, info['name']),
                           unrecognized=found['unrecognized'], held=found['held'], partial=found['partial'],
                           table_warnings=found['warnings'])
            if action == 'ability_preview':
                return {'success': True, 'private': True, 'preview': preview, 'req': req}

            # ability_confirm
            if data.get('rev') != rev or data.get('sig') != preview['sig']:
                return refuse('stale', ASSISTENTES_STALE, preview=preview)
            if preview['problems']:
                return refuse('problem', preview['problems'][0], preview=preview)
            mana = preview['mana']
            plan = mana.get('plan') if mana else None
            if mana is not None:
                if mana.get('manual') or plan is None:
                    return refuse('mana_manual', 'A mesa não sabe pagar esta mana: marque que vai pagar a mana à mão.',
                                  preview=preview)
                if mana.get('invalid_sources'):
                    return refuse('invalid', 'Uma das fontes escolhidas não pode ser usada.', preview=preview)
                if not plan['payable']:
                    return refuse('unpayable', 'As fontes escolhidas não pagam o custo.', preview=preview)
            if preview['manual'] and data.get('manual_ok') is not True:
                return refuse('manual_ok', 'Marque que você já pagou a parte do custo que é feita à mão.', preview=preview)
            if preview['lethal'] and data.get('lethal_ok') is not True:
                return refuse('lethal', 'Este custo leva a sua vida a zero.', preview=preview)
            from game import gente   # GENTE
            object_id = str(obj.id)
            chosen = [preview['effects'][position] for position in preview['request']['apply']]
            if any('choices' in effect and effect.get('target') is None for effect in chosen):
                return refuse('target', 'Escolha o alvo do efeito (ou desmarque o efeito).', preview=preview)
            if any('pick' in effect and effect['pick'] is None for effect in chosen):
                return refuse('mana_pick', 'Escolha a mana que vai para a reserva.', preview=preview)
            picks = preview['request']['mana_pick']
            token = None
            reads_token = any(effect['kind'] == assist_effects.TOKEN for effect in preview['effects'])
            if isinstance(data.get('token'), dict) and re.search(r'\bcreates?\b', ability.effect_text, re.I) and not reads_token:
                # A ficha que a tela leu do texto (quando o servidor nao soube ler): a mesma criacao de ficha que o jogador faria a mao
                token = {name: data['token'].get(name) for name in (
                    'token_name', 'token_type', 'token_power', 'token_toughness', 'token_colors', 'token_abilities',
                    'is_tapped', 'row', 'token_image', 'token_image_small')}
                token['count'] = to_int(data['token'].get('count'), 1, 1, 20)
            try:
                with transaction.atomic():
                    if plan is not None:
                        for tap in plan['taps']:
                            if step('tap_card', {'object_id': tap['id']}).get('is_tapped') is not True:
                                raise AutopayAbort('tap_card')
                        if plan['life_loss']:
                            step('change_life', {'target_seat': seat, 'delta': -plan['life_loss']})
                        pool_after = clean_pool(plan['pool_after'])

                        def change_pool(table):
                            everyone = dict(_as_dict(table.get('mana')))
                            everyone[seat_key] = pool_after
                            table['mana'] = everyone
                        update_table(self.game_id, change_pool)
                    leaves = None
                    for part in preview['steps']:
                        kind = part['kind']
                        if kind == assist_abilities.TAP:
                            if step('tap_card', {'object_id': object_id}).get('is_tapped') is not True:
                                raise AutopayAbort('tap_card')
                        elif kind == assist_abilities.UNTAP:
                            if step('tap_card', {'object_id': object_id}).get('is_tapped') is not False:
                                raise AutopayAbort('tap_card')
                        elif kind == assist_abilities.LIFE:
                            step('change_life', {'target_seat': seat, 'delta': -part['amount']})
                        elif kind == assist_abilities.REMOVE_COUNTER:
                            change_counter(obj, part['counter'], delta=-part['amount'])
                        elif kind == assist_abilities.LOYALTY:
                            change_counter(obj, 'loyalty', value=part['to'])
                        elif kind == assist_abilities.SAC_SELF:
                            leaves = 'graveyard'
                        elif kind == assist_abilities.EXILE_SELF:
                            leaves = 'exile'
                    if leaves:
                        step('move_card', {'object_id': object_id, 'zone': leaves})
                    for effect in chosen:
                        apply_effect(effect, None if leaves else obj, to_int(picks.get(str(effect['i'])), 0, 0, assist_effects.MOST_OPTIONS - 1), info['name'])
                    if token is not None:
                        token['count'] = min(50, tokens_of(token['count'], '%s %s' % (token['token_name'] or '', token['token_type'] or '')))
                        step('create_token', token)
                    flush_counters()
                    cost = preview['cost_shown'] + (f", X = {preview['x']}" if preview['x_needed'] else '')
                    shown = preview['effect_shown']
                    label = f"{ability.word} de {info['name']}" if ability.kind == assist_abilities.KEYWORD else info['name']
                    log_line('activate', f"{nick} ativou {label} ({cost}): {shown}", {
                        'assist': True, 'card': info['name'], 'cost': preview['cost_shown'], 'effect': shown,
                        'x': preview['x'], 'by_hand': preview['manual'], 'applied': [effect['text'] for effect in chosen],
                        **({} if gente.has_bots(game.table_state) else gente.play('activate', obj)),   # GENTE
                    })
            except AutopayAbort as failed:
                log.warning('ativacao desfeita na partida %s, assento %s: falhou "%s"', self.game_id, seat, failed)
                return refuse('failed', 'Não foi possível concluir a ativação. Nada foi alterado.')
            remember(key)
            scry = next((effect['amount'] for effect in preview['effects'] if effect['kind'] == assist_effects.SCRY), 0)
            return {'success': True, 'req': req, 'activated': {
                'object_id': object_id, 'name': info['name'], 'after': '' if leaves else ability.after, 'scry': scry,
                # o que fica para a tela (janela de sempre) e para o jogador fazer a mao
                'client': [{'kind': effect['kind'], 'amount': effect['amount']} for effect in preview['effects'] if effect.get('client')],
                'hand': [effect['text'] for effect in preview['effects'] if effect.get('hand')],
                'applied': [effect['text'] for effect in chosen], 'told': told}}

        # ---------------------------------------------------- lembretes de gatilho e de marcador
        if action == 'effect_open':
            obj = my_permanent(data.get('object_id'))
            line = to_int(data.get('line'), -1, -1, 500)
            made = board.manual_reminder(game, obj, line, seat, seat_flags) if obj is not None else None
            if made is None:
                return refuse('gone', 'Essa carta não está mais no seu campo.')

            def open_line(table):
                # o mesmo gatilho ja esperando na lista: vale aquele, que sabe de quem foi o acontecimento
                mine = [item for item in _as_dict(table.get('assist_rem')).get(seat_key) or [] if isinstance(item, dict)
                        and item.get('obj') == made['obj'] and item.get('line') == made['line'] and item.get('turn') == game.turn_number]
                if mine:
                    return mine[-1]['id']
                board.merge_reminders(table, [made], game.turn_number)
                return made['id']
            ident = update_table(self.game_id, open_line)
            return {'success': True, 'private': True, 'req': req, 'id': ident, 'reminders': my_reminders()}
        if action in ('reminder_done', 'reminder_apply', 'reminder_targets'):
            ident = data.get('id')
            if not isinstance(ident, str) or not _REMINDER_ID_RE.fullmatch(ident):
                return refuse('gone', 'Lembrete desconhecido.')
            if action == 'reminder_done':
                whole = data.get('all') is True
                shown = to_int(data.get('n'), 0, 0, 99) or None
                update_table(self.game_id, lambda table: board.close_reminder(table, seat, ident, whole, True, shown))
                return {'success': True, 'private': True, 'req': req, 'reminders': my_reminders()}

            table = Game.objects.filter(id=game.id).values_list('table_state', flat=True).first() or {}
            mine = [item for item in _as_dict(table.get('assist_rem')).get(seat_key) or [] if isinstance(item, dict)]
            reminder = next((item for item in mine if item.get('id') == ident), None)
            if reminder is None or to_int(reminder.get('turn'), -1, -1, 10 ** 6) != game.turn_number:
                return refuse('gone', 'Esse lembrete não está mais aberto.', reminders=my_reminders())
            if not enabled.get(reminder.get('m')):
                return refuse('off', 'Esse módulo do Assistente de Jogo está desligado nas suas configurações.')
            if isinstance(reminder.get('modes'), list):
                # "Choose one": os efeitos sao os do modo que o jogador escolheu na lista
                mode = to_int(data.get('mode'), -1, -1, 20)
                if not 0 <= mode < len(reminder['modes']):
                    return refuse('mode', 'Escolha uma das opções.')
                reminder = dict(reminder, fx=reminder['modes'][mode].get('fx') or [])
            source = GameObject.objects.filter(id=str(reminder.get('obj')), game=game).first() \
                if _ID_RE.fullmatch(str(reminder.get('obj') or '')) else None
            if action == 'reminder_targets':
                found = {}
                for position, effect in enumerate(reminder.get('fx') or []):
                    read = assist_effects.Effect.from_dict(effect) if isinstance(effect, dict) else None
                    if read is not None and read.picks and not effect.get('card'):
                        found[str(position)] = board.aim_choices(game, game_player, read, source, ev=reminder.get('ev'))
                return {'success': True, 'private': True, 'req': req, 'id': ident, 'cards': found}
            skipped = assist_effects.CLIENT_KINDS + assist_effects.HAND_KINDS
            effects = []
            unaimed = False
            last = None             # a carta escolhida no efeito de antes ("untap that creature")
            broken = False          # o efeito de antes ficou de fora: o "if you do" depois dele tambem fica
            asked = data.get('targets') if isinstance(data.get('targets'), dict) else {}
            for position, effect in enumerate(reminder.get('fx') or []):
                read = assist_effects.Effect.from_dict(effect) if isinstance(effect, dict) else None
                if read is None or read.kind in skipped:
                    continue
                if read.linked and broken:
                    continue
                broken = False
                if read.aim == assist_effects.SAME:
                    if last is not None:
                        effects.append(dict(effect, target=last))
                    continue
                if read.who or read.picks or effect.get('card'):
                    # efeito em um jogador ou carta: o que a tela escolheu tem de ser um dos possiveis
                    chosen, may_skip = aimed_at(position, effect, read, source, {'targets': asked, 'ev': reminder.get('ev')})
                    if chosen is None and may_skip:
                        broken = True
                        unaimed = True      # "up to one", "you may": sem alvo, este efeito fica de fora
                        continue
                    if chosen is None:
                        return refuse('target', 'Essa carta saiu do lugar.' if effect.get('card') else 'Escolha o alvo do efeito.')
                    effect = dict(effect, target=chosen)
                    last = chosen if isinstance(chosen, str) else last
                effects.append(effect)
            by_hand = [assist_effects.describe(assist_effects.Effect.from_dict(effect)) for effect in reminder.get('fx') or []
                       if isinstance(effect, dict) and effect.get('kind') in assist_effects.HAND_KINDS]
            suggestion = reminder.get('ctr') if isinstance(reminder.get('ctr'), dict) else None
            if unaimed and not effects and suggestion is None:
                return refuse('target', 'Escolha o alvo do efeito.')
            if not effects and suggestion is None:
                return refuse('nothing', 'Este lembrete não tem efeito que a mesa saiba aplicar.')
            # varios disparos iguais de uma vez (cinco criaturas entraram, Soul Warden): so quando nenhum mira uma carta
            times = to_int(data.get('times'), 1, 1, 99)
            if times > to_int(reminder.get('n'), 1, 1, 99):
                return refuse('gone', 'A quantidade de disparos mudou. Confira de novo.', reminders=my_reminders())
            if times > 1 and (suggestion is not None or reminder.get('hit') == 2
                              or any(isinstance(effect.get('target'), str) for effect in effects)):
                return refuse('times', 'Aplique um disparo de cada vez.')
            target = my_permanent(reminder.get('obj'))
            needs_card = (assist_effects.COUNTER, assist_effects.LEVEL, assist_effects.UNTAP_SELF, assist_effects.TRANSFORM,
                          assist_effects.SAC_SELF)
            if target is None and (suggestion is not None or any(
                    effect.get('kind') in needs_card or str(effect.get('per') or '').startswith('counter:')
                    or effect.get('per') == 'power' or effect.get('kind') in (assist_effects.EXILE, assist_effects.CONTROL) and effect.get('word') in ('until', 'while')
                    or effect.get('kind') == assist_effects.ATTACH or effect.get('word') in ('self', 'host')
                    for effect in effects)):
                return refuse('gone', 'A carta deste lembrete não está mais no seu campo.')
            amount = 0
            if suggestion is not None:
                amount = to_int(suggestion.get('amount'), 0, -99, 99)
                if suggestion.get('ask'):
                    amount = to_int(data.get('amount'), 0, 0, 99)
                    if amount <= 0:
                        return refuse('amount', 'Diga quantos marcadores.')
                have = to_int((target.counters or {}).get(suggestion.get('counter')), 0, 0, 9999)
                if amount < 0 and have <= 0:
                    return refuse('empty', 'Não há marcador para tirar desta carta.')
            lost = drawn = 0
            for effect in effects:
                if effect.get('kind') == assist_effects.DRAW:
                    drawn += to_int(effect.get('amount'), 0, 0, 999)
                elif effect.get('kind') == assist_effects.LOSE:
                    per = str(effect.get('per') or '')
                    scale = 1 if not per else (board.measure(game, game_player, per, target) or 0) + (drawn if per == 'hand' else 0)
                    lost += to_int(effect.get('amount'), 0, 0, 999) * scale * times
            if lost and game_player.life - lost <= 0 and data.get('lethal_ok') is not True:
                return refuse('lethal', 'Este efeito leva a sua vida a zero.')
            if any(effect.get('kind') == assist_effects.MANA and len(effect.get('options') or []) > 1 for effect in effects) \
                    and (not isinstance(data.get('pick'), int) or isinstance(data.get('pick'), bool)):
                return refuse('mana_pick', 'Escolha a mana que vai para a reserva.')
            pick = to_int(data.get('pick'), 0, 0, assist_effects.MOST_OPTIONS - 1)
            done = []
            try:
                with transaction.atomic():
                    for effect in effects * times:
                        read = assist_effects.Effect.from_dict(effect)
                        said = effect.get('said') or assist_effects.describe(read)
                        if isinstance(effect.get('target'), str):
                            hit = GameObject.objects.filter(id=effect['target'], game=game).select_related('card').first()
                            said = effect.get('said') or assist_effects.describe_on(read, public_name(hit) if hit else 'o alvo')
                        apply_effect(effect, target, pick, reminder.get('name', 'Efeito'))
                        if len(done) < len(effects):
                            done.append(said)
                    if suggestion is not None:
                        counter = str(suggestion.get('counter') or '')
                        old, new = change_counter(target, counter, delta=amount)
                        if reminder.get('saga'):
                            done.append(f"capítulo {new}")
                        else:
                            many = '' if abs(amount) == 1 else 'es'
                            done.append(f"{'pôr' if amount > 0 else 'tirar'} {abs(amount)} marcador{many} "
                                        f"{assist_effects.counter_name(counter)}")
                    flush_counters()
                    update_table(self.game_id, lambda saved: board.close_reminder(saved, seat, ident, False, False, times=times))
                    what = 'a sugestão de marcador' if suggestion is not None else ('o pedido' if reminder.get('ask') else 'o gatilho')
                    log_line('manual', f"{nick} aplicou {what} de {reminder.get('name', 'uma carta')}{f' {times} vezes' if times > 1 else ''}: {', '.join(done)}",
                             {'assist': True, 'reminder': reminder.get('m'), 'card': reminder.get('name', ''), 'applied': done})
            except AutopayAbort as failed:
                if str(failed) == 'host':
                    return refuse('host', 'Esta carta não está em nenhuma criatura: não há o que aplicar.')
                log.warning('lembrete nao aplicado na partida %s, assento %s: falhou "%s"', self.game_id, seat, failed)
                return refuse('failed', 'Não foi possível aplicar. Nada foi alterado.')
            remember(key)
            return {'success': True, 'req': req, 'id': ident, 'applied': done, 'hand': by_hand, 'told': told,
                    'unaimed': unaimed}

        # ---------------------------------------------------- marcadores da carta
        if action in ('counter_list', 'counter_apply'):
            obj = my_permanent(data.get('object_id'))
            if obj is None:
                return refuse('gone', 'Essa carta não está mais no seu campo.')
            info, rows = board.counter_rows(obj)
            if action == 'counter_list':
                return {'success': True, 'private': True, 'req': req, 'object_id': str(obj.id),
                        'name': info['name'], 'image': info['image'], 'suggestions': rows,
                        'counters': dict(obj.counters or {})}
            row = next((item for item in rows if item['key'] == data.get('suggestion')), None)
            if row is None:
                return refuse('gone', 'Essa sugestão não vale mais para esta carta.')
            amount = row['amount']
            if row['ask']:
                amount = to_int(data.get('amount'), 0, 0, 99)
                if amount <= 0:
                    return refuse('amount', 'Diga quantos marcadores.')
            if amount < 0 and row['have'] <= 0:
                return refuse('empty', 'Não há marcador para tirar desta carta.')
            note = f": capítulo {row['chapter']}" if row.get('chapter') else ''
            old, new = change_counter(obj, row['counter'], delta=amount, note=note)
            object_id = str(obj.id)
            update_table(self.game_id, lambda saved: board.close_for_object(saved, seat, object_id, row['counter']))
            remember(key)
            flush_counters()
            return {'success': True, 'req': req, 'counter': row['counter'], 'old': old, 'new': new, 'told': told}

        # ---------------------------------------------------- proliferar
        if action == 'proliferate':
            ids = [item for item in (data.get('objects') if isinstance(data.get('objects'), list) else [])
                   if isinstance(item, str) and _ID_RE.fullmatch(item)][:200]
            seats = [item for item in (data.get('players') if isinstance(data.get('players'), list) else [])
                     if isinstance(item, int) and not isinstance(item, bool)][:20]
            chosen = {str(item.id): item for item in GameObject.objects.select_related('card').filter(
                game=game, zone='battlefield', id__in=set(ids))}
            if len(chosen) != len(set(ids)):
                return refuse('stale', 'Uma das cartas marcadas saiu do campo. Confira a lista de novo.')
            players = {item.seat_position: item for item in GamePlayer.objects.select_related('player').filter(
                game=game, seat_position__in=set(seats))}
            if len(players) != len(set(seats)):
                return refuse('stale', 'Um dos jogadores marcados não está na partida.')
            parts = []
            cards = 0
            with transaction.atomic():
                for object_id in dict.fromkeys(ids):
                    target = chosen[object_id]
                    kinds = assist_counters.proliferate_kinds(target.counters)
                    if not kinds:
                        continue
                    counters = dict(target.counters or {})
                    for kind in kinds:
                        counters[kind] = min(9999, to_int(counters.get(kind), 0, 0, 9999) + boost_of(kind, 1, target=target))
                    target.counters = counters
                    target.save(update_fields=['counters'])
                    cards += 1
                    shown_kinds = [assist_effects.counter_name(kind).removeprefix('de ') for kind in kinds]
                    parts.append(f"{public_name(target)} ({', '.join(shown_kinds)})")
                for target_seat in dict.fromkeys(seats):
                    target = players[target_seat]
                    got = []
                    if target.poison_counters > 0:
                        target.poison_counters = min(999, target.poison_counters + boost_of('poison', 1, target_seat=target_seat))
                        target.save(update_fields=['poison_counters'])
                        got.append('veneno')
                        if game.is_limited and target.poison_counters >= 10 and target.is_alive:   # MESA-LIMITADA
                            self._limited_lose(game, game_player, target, 'poison')
                    wanted = [kind for kind, _ in assist_counters.PLAYER_KINDS if kind in NAMED_COUNTERS]
                    more = {kind: boost_of(kind, 1, target_seat=target_seat) for kind in wanted}

                    def bump(table, target_key=str(target_seat), wanted=wanted, more=more):
                        everyone = dict(_as_dict(table.get('named')))
                        named = dict(_as_dict(everyone.get(target_key)))
                        raised = []
                        for kind in wanted:
                            value = to_int(named.get(kind), 0, 0, 9999)
                            if value > 0:
                                named[kind] = min(9999, value + more[kind])
                                raised.append(NAMED_COUNTERS[kind])
                        if raised:
                            everyone[target_key] = named
                            table['named'] = everyone
                        return raised
                    got.extend(update_table(self.game_id, bump) or [])
                    if got:
                        parts.append(f"{target.player.nickname} ({', '.join(got)})")
                if not parts:
                    return refuse('nothing', 'Nada do que foi marcado tem marcador para proliferar.')
                shown = '; '.join(parts[:10]) + (f' e mais {len(parts) - 10}' if len(parts) > 10 else '')
                log_line('counter_change', f"{nick} proliferou: {shown}", {'assist': True, 'proliferate': parts[:40]})
            remember(key)
            return {'success': True, 'req': req, 'proliferated': len(parts), 'cards': cards, 'told': told}

        return {'success': False, 'error': 'Unknown action'}

    async def conforto_notice(self, event):
        """CONFORTO: aviso para a mesa inteira (alguem quer responder)."""
        await self.send_json({'type': 'conforto_notice', **event['notice']})

    def take_token(self, cost):
        now = time.monotonic()
        tokens = getattr(self, '_tokens', float(RATE_CAPACITY))
        tokens = min(RATE_CAPACITY, tokens + (now - getattr(self, '_tokens_at', now)) * RATE_PER_SECOND)
        self._tokens_at = now
        if tokens < cost:
            self._tokens = tokens
            return False
        self._tokens = tokens - cost
        return True

    async def receive(self, text_data=None, bytes_data=None, **kwargs):
        if not self._joined or text_data is None:
            return
        self.last_seen = time.monotonic()
        if len(text_data) > MAX_MESSAGE_CHARS:
            log.warning('mensagem grande demais (%d) na partida %s, assento %s', len(text_data), self.game_id, self.seat)
            await self.send_json({'type': 'error', 'code': 'too_big', 'message': 'Mensagem grande demais.'})
            await self.close(code=4409)
            return
        try:
            content = json.loads(text_data)
        except ValueError:
            content = None
        if not isinstance(content, dict) or not isinstance(content.get('action'), str):
            await self.send_json({'type': 'error', 'code': 'bad_message', 'message': 'Mensagem inválida.'})
            return
        action = content['action'] = content['action'][:40]
        if not isinstance(content.get('data'), dict):
            content['data'] = {}
        cid = content.get('cid')
        cid = cid if isinstance(cid, str) and _CID_RE.fullmatch(cid) else None

        if not self.take_token(0.2 if action in ('ping', 'pong', 'presence') else 1):
            self._strikes = getattr(self, '_strikes', 0) + 1
            if self._strikes > RATE_STRIKES_TO_CLOSE:
                log.warning('rajada de mensagens na partida %s, assento %s: conexao fechada', self.game_id, self.seat)
                await self.close(code=4429)
                return
            if action in GAME_ACTIONS:
                reply = {'type': 'action_result', 'action': action, 'result': {
                    'success': False, 'code': 'rate',
                    'error': 'Muitas ações de uma vez. Espere um instante e tente de novo.'}}
                if cid:
                    reply['cid'] = cid
                await self.send_json(reply)
            return

        try:
            await self.receive_json(content)
        except Exception:
            log.exception('erro ao tratar "%s" na partida %s, assento %s', action, self.game_id, self.seat)
            if action in GAME_ACTIONS:
                reply = {'type': 'action_result', 'action': action, 'result': {'success': False, 'error': GENERIC_ERROR}}
                if cid:
                    reply['cid'] = cid
                await self.send_json(reply)

    async def receive_json(self, content):
        self.last_seen = time.monotonic()
        if not self._joined or not isinstance(content, dict):
            return
        action = content.get('action')

        # Batimento: a pagina pergunta (e conta a latencia que mediu) e responde ao servidor
        if action == 'ping':
            self.heartbeat = True
            rtt = content.get('rtt')
            if isinstance(rtt, (int, float)) and not isinstance(rtt, bool) and 0 <= rtt < 600000:
                self.rtt = int(rtt)
            stamp = content.get('t')
            await self.send_json({'type': 'pong', 't': stamp if isinstance(stamp, (int, float)) else 0})
            return
        if action == 'pong':
            self.heartbeat = True
            stamp = content.get('t')
            if isinstance(stamp, (int, float)) and not isinstance(stamp, bool):
                elapsed = time.monotonic() * 1000 - stamp
                if 0 <= elapsed < 60000:
                    self.rtt = int(elapsed)
            return

        # PENDENCIAS: imagem que nao carregou. Vale para quem joga e para quem assiste: e so
        # consulta ao banco de cartas, com teto por conexao.
        if action == 'card_art':
            now = time.monotonic()
            asks = [moment for moment in getattr(self, '_art_asks', ()) if now - moment < 60]
            if len(asks) < CARD_ART_PER_MINUTE:
                asks.append(now)
                reply = await database_sync_to_async(card_art_options)(content.get('url'))
                await self.send_json({'type': 'card_art', **reply})
            self._art_asks = asks
            return

        # PENDENCIAS: quem assiste so responde ao batimento e pode pedir de novo o estado que
        # ja recebe (o de quem nao esta sentado). Todo o resto e recusado aqui, antes de
        # chegar a qualquer tratamento: jogada, conversa, reacao, seta, pilha e presenca.
        if self.watcher or self.seat is None:
            if action == 'get_state':
                await self.send_game_state()
            elif action in GAME_ACTIONS:
                reply = {'type': 'action_result', 'action': action,
                         'result': {'success': False, 'code': 'spectator', 'error': SPECTATOR_ERROR}}
                cid = content.get('cid')
                if isinstance(cid, str) and _CID_RE.fullmatch(cid):
                    reply['cid'] = cid
                await self.send_json(reply)
            return

        if action == 'chat':
            message = content.get('message')
            if not isinstance(message, str) or not message.strip():
                return
            player_info = await self.get_player_info()
            if player_info:
                await self.channel_layer.group_send(
                    self.group_name,
                    {
                        'type': 'chat_message',
                        'message': message.strip()[:500],
                        'sender': player_info['nickname']
                    }
                )

        elif action == 'get_state':
            await self.send_game_state()

        # Arrow actions (visual only, no persistence needed)
        elif action == 'create_arrows':
            # As setas sao repassadas aos outros: so seguem os campos conhecidos, e no maximo 40 por vez
            raw = (content.get('data') or {}).get('arrows')
            new_arrows = [a for a in (clean_arrow(item, self.seat) for item in (raw if isinstance(raw, list) else [])[:40]) if a]
            if not new_arrows:
                return
            retold = await self.save_arrows('add', new_arrows)   # PENDENCIAS
            await self.channel_layer.group_send(
                self.group_name,
                {
                    'type': 'arrows_broadcast',
                    'action': 'add_arrows',
                    'arrows': new_arrows,
                    'sender_channel': self.channel_name
                }
            )
            if retold:   # GENTE: a jogada ganhou alvo: as telas mostram em quem
                await self.channel_layer.group_send(self.group_name, {'type': 'limited_refresh'})

        elif action == 'remove_arrow':
            arrow = clean_arrow((content.get('data') or {}).get('arrow'), self.seat)
            if not arrow:
                return
            await self.save_arrows('remove', arrow)   # PENDENCIAS
            await self.channel_layer.group_send(
                self.group_name,
                {
                    'type': 'arrows_broadcast',
                    'action': 'remove_arrow',
                    'arrow': arrow,
                    'sender_channel': self.channel_name
                }
            )

        elif action == 'remove_arrows':
            source = (content.get('data') or {}).get('sourceCardId')
            if not isinstance(source, str) or len(source) > 64:
                return
            await self.save_arrows('remove_from_card', clean_text(source, 64))   # PENDENCIAS
            await self.channel_layer.group_send(
                self.group_name,
                {
                    'type': 'arrows_broadcast',
                    'action': 'remove_from_card',
                    'sourceCardId': clean_text(source, 64),
                    'sender_channel': self.channel_name
                }
            )

        elif action == 'clear_arrows':
            await self.save_arrows('clear')   # PENDENCIAS
            await self.channel_layer.group_send(
                self.group_name,
                {
                    'type': 'arrows_broadcast',
                    'action': 'clear_all',
                    'sender_channel': self.channel_name
                }
            )

        # Card stacking (visual organization, broadcast to all)
        elif action == 'sync_stacks':
            # O assento e o de quem manda (nunca o que vier no pedido) e so entram cartas dele
            stacks = await self.save_stacks((content.get('data') or {}).get('stacks'))
            if stacks is not None:
                await self.channel_layer.group_send(
                    self.group_name,
                    {
                        'type': 'stacks_broadcast',
                        'seat': self.seat,
                        'stacks': stacks
                    }
                )

        elif action == 'presence':
            # Carta ou zona que o jogador esta olhando e o que ele silenciou. Nada e gravado.
            if self.seat is None:
                return
            now = time.monotonic()
            if now - getattr(self, '_presence_window', 0.0) >= 1.0:
                self._presence_window = now
                self._presence_count = 0
            self._presence_count = getattr(self, '_presence_count', 0) + 1
            if self._presence_count > 20:
                return
            payload = self.quiet_of_seat(content.get('data'))   # PENDENCIAS: silenciado vale por conexao
            if isinstance(payload, dict) and presence_update(self.game_id, self.seat, payload):
                await self.broadcast_presence()
            return

        elif action == 'send_emote':
            # Broadcast emote to all players
            payload = content.get('data') or {}
            emote = clean_text(payload.get('emote'), 60)
            # Reacao pronta (carinha + voz): a tela reconhece pela chave
            kind = str(payload.get('kind') or '')
            if not re.fullmatch(r'[a-z0-9_]{1,24}', kind):
                kind = ''
            # Uma reacao a cada meio segundo por conexao: ninguem trava a mesa falando
            now = time.monotonic()
            if emote and now - getattr(self, '_last_emote', 0.0) >= 0.5:
                self._last_emote = now
                player_info = await self.get_player_info()
                if player_info:
                    await self.channel_layer.group_send(
                        self.group_name,
                        {
                            'type': 'emote_message',
                            'sender': player_info['nickname'],
                            'seat': player_info['seat'],
                            'emote': emote,
                            'kind': kind,
                        }
                    )
            return

        elif action in GAME_ACTIONS:
            payload = content.get('data')
            cid = content.get('cid')
            if not (isinstance(cid, str) and _CID_RE.fullmatch(cid)):
                cid = None
            result = await self.execute_game_action(action, payload if isinstance(payload, dict) else {}, cid)

            # Send action result to the sender
            reply = {'type': 'action_result', 'action': action, 'result': result}
            if cid:
                reply['cid'] = cid
            await self.send_json(reply)

            if result.get('duplicate'):
                # Ja valeu e a mesa ja recebeu; quem reenviou acabou de receber o estado ao reconectar
                return
            if result.get('success'):
                bot_kick(self.game_id)   # BOT: a jogada pode ter passado a vez para um bot
            # CONFORTO: aviso que a mesa inteira precisa ver na hora ("respondo")
            if result.get('success') and result.get('conforto_notice'):
                await self.channel_layer.group_send(
                    self.group_name, {'type': 'conforto_notice', 'notice': result['conforto_notice']}
                )
            if result.get('success'):
                # Check if it's a private action (only sender sees)
                if result.get('private'):
                    # Send private data only to sender
                    await self.send_json({
                        'type': 'private_action',
                        'action': action,
                        'data': result
                    })
                # Check if we need to broadcast a reveal
                elif result.get('broadcast_reveal'):
                    await self.channel_layer.group_send(
                        self.group_name,
                        {
                            'type': 'card_revealed',
                            'card': result['revealed_card']
                        }
                    )
                    await self.broadcast_game_state()
                elif result.get('broadcast_closed'):
                    await self.channel_layer.group_send(
                        self.group_name, {'type': 'game_closed', 'by': result.get('by', '')}
                    )
                    await self.broadcast_game_state()
                # Mao revelada: todos recebem as cartas; a mesa nao muda
                elif result.get('broadcast_hand'):
                    await self.channel_layer.group_send(
                        self.group_name,
                        {
                            'type': 'hand_revealed',
                            'player': result['player'],
                            'seat': result['seat'],
                            'cards': result['cards']
                        }
                    )
                    await self.broadcast_game_state()
                # Check if we need to broadcast a dice roll
                elif result.get('broadcast_dice'):
                    await self.channel_layer.group_send(
                        self.group_name,
                        {
                            'type': 'dice_rolled',
                            'player': result['player'],
                            'seat': result['seat'],
                            'sides': result['sides'],
                            'result': result['result']
                        }
                    )
                    # A rolagem entra no registro de todos na hora
                    await self.broadcast_game_state()
                # Check if we need to broadcast starting player
                elif result.get('broadcast_starting'):
                    await self.channel_layer.group_send(
                        self.group_name,
                        {
                            'type': 'starting_player_selected',
                            'player': result['player'],
                            'seat': result['seat'],
                            'roll': result['roll'],
                            'start': result.get('start') or {},   # SORTEIO: os numeros de todos e quem pediu
                        }
                    )
                    await self.broadcast_game_state()
                else:
                    # Normal broadcast to all players
                    await self.broadcast_game_state()

    async def send(self, text_data=None, bytes_data=None, close=False):
        try:
            await super().send(text_data=text_data, bytes_data=bytes_data, close=close)
        except RuntimeError as err:
            # Recado da mesa para uma aba que acabou de fechar ou recarregar: nao ha para quem mandar
            if 'closed protocol' not in str(err):
                raise

    async def limited_refresh(self, event):
        # MESA-LIMITADA: o fim veio de fora da mesa ou acabou de ser entregue ao torneio
        await self.send_game_state()

    async def send_game_state(self):
        state = await self.get_game_state()
        limited_kick(state)   # MESA-LIMITADA
        if state:
            await self.send_json({
                'type': 'game_state',
                'state': state_for_seat(state, self.seat)
            })

    async def broadcast_game_state(self):
        # Jogadas em rajada (descartar a mao, virar vinte cartas) pedem vinte envios seguidos.
        # Montar o estado ocupa o mesmo fio que grava as jogadas, entao cada envio a mais
        # atrasa a jogada seguinte: o estado so e montado quando a rajada assenta
        # (30 ms sem jogada nova) ou, se ela for longa, a cada 150 ms.
        key = str(self.game_id)
        running = key in _broadcast_pending
        _broadcast_pending[key] = time.monotonic()
        if not running:
            asyncio.ensure_future(self._flush_game_state(key))

    async def _flush_game_state(self, key):
        try:
            waiting_since = time.monotonic()
            while True:
                await asyncio.sleep(BROADCAST_QUIET)
                asked_at = _broadcast_pending.get(key, 0.0)
                now = time.monotonic()
                if now - asked_at < BROADCAST_QUIET and now - waiting_since < BROADCAST_MAX_WAIT:
                    continue
                try:
                    payloads = await self.game_state_payloads()
                    if payloads:
                        await self.channel_layer.group_send(
                            self.group_name,
                            {
                                'type': 'game_state_update',
                                'payloads': payloads
                            }
                        )
                except Exception:
                    import logging
                    logging.getLogger(__name__).exception('falha ao enviar o estado da partida')
                if _broadcast_pending.get(key) == asked_at:
                    # Nenhuma jogada chegou enquanto o estado era montado: nada mais a mandar
                    break
                waiting_since = time.monotonic()
        finally:
            _broadcast_pending.pop(key, None)

    async def game_state_payloads(self):
        """O estado ja em texto, um por assento (cada um so ve a propria mao) e um para quem assiste."""
        state = await self.get_game_state()
        limited_kick(state)   # MESA-LIMITADA
        if not state:
            return None
        payloads = {'': json.dumps({'type': 'game_state', 'state': state_for_seat(state, None)})}
        for seat in state['zones_data']:
            payloads[str(seat)] = json.dumps({'type': 'game_state', 'state': state_for_seat(state, seat)})
        return payloads

    async def chat_message(self, event):
        await self.send_json({
            'type': 'chat',
            'message': event['message'],
            'sender': event['sender']
        })

    async def emote_message(self, event):
        await self.send_json({
            'type': 'emote',
            'sender': event['sender'],
            'seat': event['seat'],
            'emote': event['emote'],
            'kind': event.get('kind', '')
        })

    async def game_state_update(self, event):
        payloads = event.get('payloads')
        if payloads:
            # O texto ja vem pronto: nada de copiar e serializar o estado em cada conexao
            await self.send(text_data=payloads.get(str(self.seat)) or payloads[''])
            return
        await self.send_json({
            'type': 'game_state',
            'state': state_for_seat(event['state'], self.seat)
        })

    async def card_revealed(self, event):
        """Broadcast when a card is revealed to all players"""
        await self.send_json({
            'type': 'reveal',
            'card': event['card']
        })

    async def game_closed(self, event):
        # Vem daqui (acao close_game) ou da pagina que encerra partidas pela lista
        await self.send_json({'type': 'game_closed', 'by': event.get('by', '')})

    async def game_deleted(self, event):
        # PAGINAS: a partida foi apagada de vez pelo inicio (game.history.delete_now). A mesa
        # aberta mostra a tela que explica e para de reconectar; a conexao fecha aqui.
        try:
            await self.send_json({'type': 'game_deleted', 'by': event.get('by', '')})
            await self.close(code=FATAL_CLOSE_CODES['not_found'])
        except Exception:
            pass   # a conexao ja tinha caido

    async def hand_revealed(self, event):
        if self.watcher or self.seat is None:   # PENDENCIAS: mao mostrada a mesa nao vai para quem assiste
            return
        await self.send_json({
            'type': 'hand_revealed',
            'player': event['player'],
            'seat': event['seat'],
            'cards': event['cards']
        })

    async def dice_rolled(self, event):
        """Broadcast when a player rolls dice"""
        await self.send_json({
            'type': 'dice_roll',
            'player': event['player'],
            'seat': event.get('seat'),
            'sides': event['sides'],
            'result': event['result']
        })

    async def starting_player_selected(self, event):
        """Broadcast when starting player is determined"""
        await self.send_json({
            'type': 'starting_player_set',
            'player': event['player'],
            'seat': event['seat'],
            'roll': event['roll'],
            **(event.get('start') or {}),   # SORTEIO: rolls, by, by_seat, redo
        })

    async def arrows_broadcast(self, event):
        """Broadcast arrow updates to all players except sender"""
        # Don't send back to the sender (they already updated locally)
        if event.get('sender_channel') == self.channel_name:
            return

        data = {'action': event['action']}

        if event['action'] == 'add_arrows':
            data['arrows'] = event.get('arrows', [])
        elif event['action'] == 'remove_arrow':
            data['arrow'] = event.get('arrow', {})
        elif event['action'] == 'remove_from_card':
            data['sourceCardId'] = event.get('sourceCardId')
        # clear_all doesn't need extra data

        await self.send_json({
            'type': 'arrows_update',
            **data
        })

    # PENDENCIAS: grava as setas na partida, para quem recarregar ou entrar depois
    @database_sync_to_async
    def save_arrows(self, op, payload=None):
        if self.seat is None or not self.player_id:
            return
        update_table(self.game_id, lambda table: change_arrows(table, op, payload))
        if op != 'add':
            return False
        from game import gente   # GENTE
        with transaction.atomic(), _table_lock(self.game_id):
            changed = gente.note_targets(self.game_id, self.seat, payload or [])
        if changed:
            _rev[0] += 1
        return changed

    @database_sync_to_async
    def save_stacks(self, raw):
        from game.models import Game, GameObject
        if self.seat is None or not self.player_id:
            return None
        with transaction.atomic(), _table_lock(self.game_id):
            game = Game.objects.filter(id=self.game_id).first()
            if game is None:
                return None
            mine = {str(pk) for pk in GameObject.objects.filter(
                game=game, zone='battlefield', controller__seat_position=self.seat
            ).values_list('id', flat=True)}
            stacks = clean_stacks(raw, mine)
            table = dict(game.table_state or {})
            saved = dict(table.get('stacks') or {})
            saved[str(self.seat)] = stacks
            table['stacks'] = saved
            game.table_state = table
            game.save(update_fields=['table_state'])
            return stacks

    async def stacks_broadcast(self, event):
        """Broadcast card stack updates to all players"""
        await self.send_json({
            'type': 'stacks_update',
            'seat': event['seat'],
            'stacks': event['stacks']
        })
