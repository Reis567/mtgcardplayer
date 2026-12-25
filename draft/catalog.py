"""DRAFT: o catalogo do draft, calculado uma vez e guardado (DraftCard e DraftCatalog)."""
import datetime
import re
from collections import Counter, defaultdict

from django.utils import timezone

from cards.models import Card

from .models import DraftCatalog

# Nao sao pacote de draft para um contra um (ou o pacote tinha 8 ou 12 cartas, ou e edicao de mesa, piada, reimpressao solta)
DENY = {
    'cns', 'cn2', 'bbd', 'cmr', 'clb', 'cmm', 'unk', 'und', 'ust', 'unf', 'unh', 'ugl', 'cmb1', 'cmb2', 'mb1', 'mb2', 'fmb1', 'plst',
    'arn', 'atq', 'drk', 'fem', 'hml', 'all', 'chr', 'ptk', 'sum', 'who', 'pip', '40k', 'clu', 'acr', 'spg', 'mar', 'slz', 'big', 'tsb',
    'dbl', '30a', 'itp', 'rqs', 'tle', 'tmc', 'hoc',
}
ALLOW = {'por', 'p02', 's99'}       # tipo "starter" no Scryfall, mas vinham em pacote de 15
DENY_NAME = re.compile(
    r'Commander|Jumpstart|Planechase|Archenemy|Anthology|Promos?\b|Masters Edition|Duels?\b|Challenger|Starter|Welcome|Unknown|Mystery'
    r'|Conspiracy|Foreign|Summer|Collectors|Alchemy|Eternal$|Secret Lair|The List|Guild Kit|Game Night|Theme Deck|Universe\b|Special Guests')
DRAFT_TYPES = {'core', 'expansion', 'masters', 'draft_innovation'}
NEEDS_BOOSTER = {'fdn'}             # sem o campo `booster` nao da para separar o pacote das cartas de deck pronto
# Aposta (ante), destreza e cartas retiradas de circulacao pela editora
BANNED = {
    'Contract from Below', 'Demonic Attorney', 'Darkpact', 'Jeweled Bird', 'Tempest Efreet', 'Amulet of Quoz', 'Bronze Tablet', 'Rebirth',
    'Timmerian Fiends', 'Chaos Orb', 'Falling Star', 'Shahrazad', 'Invoke Prejudice', 'Cleanse', 'Stone-Throwing Devils', 'Pradesh Gypsies',
    'Jihad', 'Imprison', 'Crusade',
}
BAD_LAYOUTS = {'token', 'double_faced_token', 'emblem', 'art_series', 'planar', 'scheme', 'vanguard', 'front_card', 'host', 'augment'}
_BAD_TYPE = re.compile(r'\b(Conspiracy|Dungeon|Stickers|Attraction|Contraption|Token|Emblem|Plane|Phenomenon|Scheme|Vanguard|Hero|Card)\b')


def fits_pack(row):
    """A impressao e uma carta de verdade de pacote? row: dict com name, layout, type_line e mana_cost."""
    front = (row['type_line'] or '').split(' // ')[0]
    if row['name'] in BANNED or row['layout'] in BAD_LAYOUTS or _BAD_TYPE.search(front) or not front:
        return False
    if row['layout'] == 'meld' and not row['mana_cost'] and 'Land' not in front:
        return False              # o resultado da fusao nao e carta: e o verso das duas partes
    return not ('Basic' in front and 'Land' in front and 'Snow' not in front)


def read_sets(today=None):
    """As colecoes que podem ser draftadas, da mais nova para a mais velha."""
    today = today or timezone.localdate()
    names = {}
    stats = defaultdict(lambda: {'dates': Counter(), 'keys': defaultdict(set), 'boost': defaultdict(set), 'known': False})
    rows = Card.objects.filter(digital=False).order_by().values_list(
        'set_code', 'set_name', 'set_type', 'released_at', 'rarity', 'oracle_id', 'is_variant', 'booster', 'type_line')
    for code, name, kind, released, rarity, oracle, variant, booster, type_line in rows.iterator(chunk_size=5000):
        names[code] = (name, kind)
        group = stats[code]
        group['known'] = group['known'] or booster is True
        if type_line and type_line.startswith('Basic'):
            continue
        if booster:
            group['boost'][rarity].add(oracle)
        if not variant:
            group['dates'][released] += 1
            group['keys'][rarity].add(oracle)
    found = []
    for code, group in stats.items():
        name, kind = names[code]
        if code in DENY or (DENY_NAME.search(name) and code not in ALLOW) or not group['dates']:
            continue
        if kind and kind not in DRAFT_TYPES and code not in ALLOW:
            continue
        if code in NEEDS_BOOSTER and not group['known']:
            continue
        released = group['dates'].most_common(1)[0][0]
        counts = group['boost'] if group['known'] else group['keys']
        common, uncommon = len(counts['common']), len(counts['uncommon'])
        rare = len(counts['rare']) + len(counts['mythic'])
        if released is None or released > today or common < 50 or uncommon < 35 or rare < 35:
            continue
        found.append({'code': code, 'name': name, 'released': released.isoformat(),
                      'cards': common + uncommon + rare})
    found.sort(key=lambda row: (row['released'], row['name']), reverse=True)
    for row in found:
        row['art'] = _set_art(row['code'])
    return found


def _set_art(code):
    """A rara mais conhecida da colecao."""
    cards = Card.objects.filter(set_code=code, digital=False).exclude(image_normal='').exclude(image_normal=None)
    card = cards.filter(rarity__in=('rare', 'mythic'), is_variant=False).order_by('edhrec_rank').exclude(edhrec_rank=None).first() or cards.first()
    return art_of(card)


def art_of(card):
    """So a ilustracao da carta (o recorte do Scryfall fica no mesmo caminho das outras imagens)."""
    url = (card.image_normal or '') if card else ''
    return url.replace('/normal/', '/art_crop/')


EMPTY = {'sets': [], 'years': [], 'tribes': []}


def build():
    data = {**EMPTY, 'sets': read_sets()}
    DraftCatalog.objects.update_or_create(key='options', defaults={'payload': data})
    return data


def payload():
    row = DraftCatalog.objects.filter(key='options').first()
    return row.payload if row else build()


def set_info(code):
    return next((row for row in payload()['sets'] if row['code'] == code), {'code': code, 'name': code.upper(), 'art': '', 'released': None})


def release_of(code):
    released = set_info(code)['released']
    return datetime.date.fromisoformat(released) if released else None
