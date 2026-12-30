"""DRAFT: os cubos. Um cubo e uma lista fixa de cartas que o grupo drafta: uma copia de cada (ou as que a lista mandar).

De onde vem (config['cube'] do evento)
    'group'         as cartas dos decks do grupo (boosters.group_cube); muda com os decks
    'pronto:<nome>' cubos publicos copiados do CubeCobra para draft/cubos/*.json: nome das cartas, autor e endereco
    '<uuid>'        cubo salvo por alguem do grupo (DraftCube): lista colada ou importada

O evento guarda a propria copia da lista (DraftCubeCopy) quando nasce: editar ou apagar o cubo nao mexe em draft criado.
"""
import csv
import io
import json
import re
import threading
import time
from pathlib import Path

import requests
from django.core.exceptions import ValidationError
from django.db import transaction

from cards.models import Card

from . import catalog
from .models import DraftCard, DraftCube, DraftCubeCopy

GROUP, READY = 'group', 'pronto:'
PACK = 15
MIN_CARDS, MAX_CARDS = PACK * 2 * 3, 2000      # o menor draft: dois lugares, tres pacotes
MAX_TEXT, MAX_LINES, MAX_COPIES, MAX_EACH = 90000, 3000, 20, 40
FOLDER = Path(__file__).parent / 'cubos'
ORDER = ('pauper', 'regular', 'vintage', 'sinergia', 'wtwlf', 'commander')


class CubeError(ValueError):
    """Pedido que nao vale; o texto e para o jogador."""


# ---------------------------------------------------------------- ler uma lista
_QTY = re.compile(r'^(\d{1,2})\s*[xX]?\s+(?=\S)')
_TAIL = re.compile(r'\s*(?:\*[A-Za-z]+\*|\^[^^]*\^|#\S.*)\s*$')
_PRINT = re.compile(r'\s*[(\[]([A-Za-z0-9]{2,6})[)\]](?:\s+\S{1,8})?\s*$')
_ASIDE = re.compile(r'^[#/\s\[]*(maybe ?board|side ?board|talvez|reserva)\b', re.I)
_MAIN = re.compile(r'^[#/\s\[]*(main ?board|cube|cubo|main|deck)\s*[:\]]?$', re.I)


def lines_of(text):
    """[(quantidade, nome, codigo da colecao)] do que foi colado: um nome por linha, com ou sem numero, colecao e
    comentario; tambem o CSV que o CubeCobra exporta. O que vem depois de "Maybeboard" fica de fora."""
    text = str(text or '').replace('\r', '\n').lstrip('\ufeff')
    first = text.lstrip().split('\n', 1)[0].lower().replace('"', '')
    if first.startswith('name,'):
        return _from_csv(text.lstrip())
    found, aside = [], False
    for raw in text.split('\n'):
        line = raw.strip().lstrip('\u2022-*').strip()
        if not line:
            continue
        if _ASIDE.match(line):
            aside = True
            continue
        if _MAIN.match(line):
            aside = False
            continue
        if aside or line.startswith(('#', '//')):
            continue
        found.append(_line(line))
    return found


def _line(line):
    line = _TAIL.sub('', line)
    code, tail = '', _PRINT.search(line)
    if tail and tail.start():
        code, line = tail.group(1), line[:tail.start()].strip()
    many = _QTY.match(line)
    if many and not _known(line):          # "1996 World Champion" e nome, nao quantidade
        return max(1, min(MAX_COPIES, int(many.group(1)))), line[many.end():].strip(), code
    return 1, line, code


def _known(text):
    from decks import service as decks
    return decks.name_index().find(text)


def _from_csv(text):
    found = []
    try:
        for row in csv.DictReader(io.StringIO(text)):
            row = {str(key or '').strip().lower(): value for key, value in row.items()}
            if str(row.get('maybeboard') or '').strip().lower() in ('true', '1', 'yes'):
                continue
            name = str(row.get('name') or '').strip()
            if name:
                found.append((1, name, str(row.get('set') or '').strip()[:8]))
    except csv.Error:
        raise CubeError('Não consegui ler esse arquivo. Cole a lista com um nome por linha.') from None
    return found


def read(text, suggest=True):
    """Confere a lista com o catalogo: {'ids', 'cards', 'missing', 'left_out'}. `ids` repete a carta que a lista repete."""
    from decks import service as decks
    if len(str(text or '')) > MAX_TEXT:
        raise CubeError('Lista grande demais: um cubo tem no máximo %d cartas.' % MAX_CARDS)
    lines = lines_of(text)
    if len(lines) > MAX_LINES:
        raise CubeError('Lista grande demais: um cubo tem no máximo %d cartas.' % MAX_CARDS)
    lines = [(count, name, code) for count, name, code in lines if name]
    ids, missing, left_out, seen = [], {}, {}, {}
    for (count, name, _), card in zip(lines, decks.find_cards([(name, code) for _, name, code in lines])):
        if card is None:
            missing.setdefault(name[:120], None)
        elif not playable(card):
            left_out.setdefault(card.name, None)
        else:
            ids += [card.pk] * count
            seen[card.pk] = card
    if len(ids) > MAX_CARDS:
        raise CubeError('Esta lista tem %d cartas. Um cubo tem no máximo %d.' % (len(ids), MAX_CARDS))
    names = list(missing)
    return {'ids': ids, 'cards': seen, 'left_out': list(left_out),
            'missing': [{'name': name, 'maybe': decks.suggest_names(name, 2) if suggest and at < 12 else []} for at, name in enumerate(names)]}


def playable(card):
    """Terreno basico (e gratis na montagem), ficha, Conspiracy, adesivo, aposta: nada disso entra em pacote."""
    row = {'name': card.name, 'layout': card.layout, 'type_line': card.type_line, 'mana_cost': card.mana_cost}
    return catalog.fits_pack(row) and not catalog._NO_TABLE.search((card.oracle_text or '').replace(card.name, ''))


def room(cards, packs=3):
    """Para quantos lugares esta quantidade de cartas da."""
    seats = min(8, cards // (PACK * packs))
    return seats if seats >= 2 else 0


# ---------------------------------------------------------------- os prontos
_files, _resolved, _lock = {}, {}, threading.Lock()


def ready_file(name):
    if name not in ORDER:
        return None
    if name not in _files:
        _files[name] = json.loads((FOLDER / f'{name}.json').read_text(encoding='utf-8'))
    return _files[name]


def ready_list(name):
    """O cubo pronto conferido com o catalogo daqui. Guardado enquanto o catalogo nao muda."""
    from decks import service as decks
    data = ready_file(name)
    if data is None:
        return None
    index = decks.name_index()
    with _lock:
        held = _resolved.get(name)
        if held is None or held[0] is not index:
            made = read('\n'.join(data['cards']), suggest=False)
            made.pop('cards')
            held = _resolved[name] = (index, made)
    return held[1]


# ---------------------------------------------------------------- qualquer cubo
def find(key):
    """{'key', 'name', 'ids', ...} do cubo escolhido, ou None. O do grupo tem caminho proprio (boosters.cube_rows)."""
    key = str(key or '')
    if key.startswith(READY):
        data = ready_file(key[len(READY):])
        if data is None:
            return None
        return {'key': key, 'name': data['name'], 'art': _art(data['art']), 'by': data['by'], 'url': data['url'], 'hint': data['hint'],
                'copied': data['copied'], **ready_list(key[len(READY):])}
    cube = saved(key)
    if cube is None:
        return None
    return {'key': str(cube.pk), 'name': cube.name, 'art': cube.art, 'by': cube.owner.nickname, 'url': cube.source, 'ids': cube.cards,
            'missing': [{'name': name, 'maybe': []} for name in cube.missing], 'left_out': [], 'cube': cube}


def saved(key):
    try:
        return DraftCube.objects.select_related('owner').filter(pk=str(key)).first()
    except (ValueError, TypeError, ValidationError):
        return None


_arts = {}


def _art(name):
    if not _arts.get(name):
        _arts[name] = _find_art(name)
    return _arts[name]


def _find_art(name):
    card = Card.objects.filter(name=name, is_primary=True).first() or Card.objects.filter(name=name).exclude(image_normal=None).first()
    return catalog.art_of(card)


def listed(player=None):
    """O que a tela oferece alem do cubo do grupo: os prontos e os que o pessoal salvou."""
    out = []
    for name in ORDER:
        data = ready_file(name)
        held = _resolved.get(name)
        out.append({'key': READY + name, 'name': data['name'], 'hint': data['hint'], 'by': data['by'], 'url': data['url'], 'copied': data['copied'],
                    'cards': len(held[1]['ids']) if held else len(data['cards']), 'art': _art(data['art']), 'own': False, 'mine': False})
    for cube in DraftCube.objects.select_related('owner').defer('text', 'missing')[:60]:
        out.append(saved_dict(cube, player))
    return out


def saved_dict(cube, player=None):
    return {'key': str(cube.pk), 'name': cube.name, 'hint': '', 'by': cube.owner.nickname, 'url': cube.source, 'copied': '', 'cards': len(cube.cards),
            'art': cube.art, 'own': True, 'mine': bool(player and cube.owner_id == player.pk)}


def details(key, player=None):
    """O cubo com as cartas, para ver antes de draftar. O dono recebe tambem o texto, para editar."""
    if key == GROUP:
        from . import boosters
        ids, base = [row.id for row in boosters.cube_rows()], {'key': GROUP, 'name': 'Cubo do grupo', 'by': '', 'url': '', 'missing': [], 'left_out': []}
    else:
        base = find(key)
        if base is None:
            raise CubeError('Esse cubo não existe mais. Recarregue a página.')
        ids = base.pop('ids')
    cube = base.pop('cube', None)
    out = {**base, 'cards': cards_of(ids), 'total': len(ids), 'seats': room(len(ids)), 'mine': bool(cube and player and cube.owner_id == player.pk)}
    if out['mine']:
        out['text'] = cube.text
    return out


def cards_of(ids):
    """Uma ficha por carta diferente, com a quantidade."""
    from .service import card_dict
    many = {}
    for pk in ids:
        many[pk] = many.get(pk, 0) + 1
    cards = Card.objects.in_bulk(list(many))
    keep = ('id', 'name', 'mana_cost', 'cmc', 'type_line', 'colors', 'rarity', 'image', 'image_large', 'back_image', 'back_name', 'keywords')
    found = []
    for pk, count in many.items():
        if pk in cards:
            full = card_dict(cards[pk], str(pk))
            found.append({'token': str(pk), 'qty': count, **{name: full[name] for name in keep}})
    return found


# ---------------------------------------------------------------- salvar, apagar
def check(text):
    """O que a tela mostra enquanto a pessoa monta a lista."""
    made = read(text)
    return {'total': len(made['ids']), 'different': len(set(made['ids'])), 'missing': made['missing'], 'left_out': made['left_out'],
            'seats': room(len(made['ids'])), 'least': MIN_CARDS}


def save(player, name, text, key=None, source=''):
    name = ' '.join(str(name or '').split())[:60]
    if not name:
        raise CubeError('Dê um nome ao cubo.')
    made = read(text, suggest=False)
    ids = made['ids']
    if len(ids) < MIN_CARDS:
        raise CubeError('Achei %d cartas. Um cubo precisa de pelo menos %d, o bastante para dois jogadores.' % (len(ids), MIN_CARDS))
    best = min(made['cards'].values(), key=lambda card: card.edhrec_rank or 10 ** 7)
    fields = {'name': name, 'text': str(text)[:MAX_TEXT], 'cards': ids, 'missing': [row['name'] for row in made['missing']][:300],
              'art': catalog.art_of(best)[:500]}
    with transaction.atomic():
        if key:
            cube = saved(key)
            if cube is None:
                raise CubeError('Esse cubo não existe mais.')
            if cube.owner_id != player.pk:
                raise CubeError('Só quem criou o cubo pode mudar a lista.')
            for field, value in fields.items():
                setattr(cube, field, value)
            cube.save()
        else:
            if DraftCube.objects.filter(owner=player).count() >= MAX_EACH:
                raise CubeError('Você já tem %d cubos. Apague um para salvar outro.' % MAX_EACH)
            cube = DraftCube.objects.create(owner=player, source=address(source), **fields)
    return cube


def remove(player, key):
    cube = saved(key)
    if cube is None:
        return
    if cube.owner_id != player.pk:
        raise CubeError('Só quem criou o cubo pode apagar.')
    cube.delete()


# ---------------------------------------------------------------- buscar no CubeCobra
HOST = 'https://cubecobra.com'
_ID = re.compile(r'^[A-Za-z0-9_-]{2,64}$')
_LINK = re.compile(r'^(?:https?://)?(?:www\.)?cubecobra\.com/(?:cube/(?:[a-z]+/)?|c/)([A-Za-z0-9_-]{2,64})(?:[/?#].*)?$', re.I)
MAX_BYTES, GET_SECONDS, EVERY = 200_000, 20, 3
_last = [0.0]


def cube_id(link):
    """O codigo do cubo num endereco do CubeCobra (ou o proprio codigo), ou ''."""
    link = str(link or '').strip()
    found = _LINK.match(link)
    return found.group(1) if found else link if _ID.match(link) else ''


def address(link):
    found = cube_id(link)
    return f'{HOST}/cube/overview/{found}' if found else ''


def fetch(link):
    """A lista de um cubo publico do CubeCobra. So fala com este endereco, sem seguir desvio, com tamanho e tempo contados."""
    found = cube_id(link)
    if not found:
        raise CubeError('Cole o endereço de um cubo do CubeCobra, como cubecobra.com/cube/overview/thepaupercube.')
    with _lock:
        if time.monotonic() - _last[0] < EVERY:
            raise CubeError('Espere uns segundos e tente de novo.')
        _last[0] = time.monotonic()
    late = 'O CubeCobra não respondeu agora. Tente de novo daqui a pouco ou cole a lista.'
    body, until = b'', time.monotonic() + GET_SECONDS
    try:
        with requests.get(f'{HOST}/cube/api/cubelist/{found}', timeout=(5, 10), stream=True, allow_redirects=False,
                          headers={'User-Agent': 'Mozilla/5.0 (compatible; cube-list)', 'Accept': 'text/plain'}) as answer:
            if answer.status_code in (400, 403, 404):
                raise CubeError('Não achei esse cubo no CubeCobra. Confira o endereço e se ele é público.')
            if answer.status_code != 200 or 'text/plain' not in answer.headers.get('Content-Type', ''):
                raise CubeError(late)
            for part in answer.iter_content(16384):
                body += part
                if len(body) > MAX_BYTES or time.monotonic() > until:
                    raise CubeError('Esse cubo é grande demais ou a resposta demorou. Cole a lista.')
    except requests.RequestException:
        raise CubeError(late) from None
    text = '\n'.join(line.strip() for line in body.decode('utf-8', 'replace').splitlines() if line.strip())
    if not text:
        raise CubeError('Esse cubo está vazio.')
    return {'text': text, 'link': address(found)}


# ---------------------------------------------------------------- o draft
def freeze(event, key, before=None):
    """Guarda no evento a lista que ele vai usar. `before`: o draft de que este e a continuacao."""
    if key == GROUP:
        return
    held = copy_of(before)
    made = {'name': held.name, 'ids': held.cards} if held else find(key)
    DraftCubeCopy.objects.create(event=event, name=made['name'], cards=made['ids'])


def copy_of(event):
    return DraftCubeCopy.objects.filter(event_id=event.pk).first() if event is not None else None


def ids_of(event):
    held = copy_of(event)
    if held is None:
        made = find(event.config.get('cube'))
        return made['ids'] if made else []
    return held.cards


def rows(ids):
    """As cartas como linhas de sorteio, todas com a mesma chance. Quem nao tem ficha de draft e avaliada na hora."""
    from .boosters import COMMON, Mixed, bucket_of
    from .ratings import FIELDS, sheet_of
    different = list(dict.fromkeys(ids))
    cards = Card.objects.only(*set(FIELDS) | {'oracle_id'}).in_bulk(different)
    sheets = {row[0]: row[1:] for row in DraftCard.objects.filter(oracle_id__in=[card.oracle_id for card in cards.values() if card.oracle_id])
              .values_list('oracle_id', 'colors', 'cmc', 'role', 'score')}
    made = {}
    for pk, card in cards.items():
        found = sheets.get(card.oracle_id)
        if found is None:
            sheet = sheet_of(card, reads=False)
            found = (sheet.colors, sheet.cmc, sheet.role, sheet.score)
        colors, cmc, role, score = found
        made[pk] = Mixed(pk, str(card.oracle_id or pk), COMMON, bucket_of(colors), '', cmc=cmc, role=role, score=score, letters=colors)
    return [made[pk] for pk in ids if pk in made]
