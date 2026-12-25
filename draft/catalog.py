"""DRAFT: o catalogo do draft, calculado uma vez e guardado (DraftCard e DraftCatalog)."""
import datetime
import os
import re
import subprocess
import sys
import time
from collections import Counter, defaultdict

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from cards.models import Card

from . import ratings, tribes
from .models import DraftCard, DraftCatalog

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
JOKE_SETS = {'ugl', 'unh', 'ust', 'unf', 'und'}
# So funcionam com o draft de Conspiracy na mao, com adesivos, ingressos ou atracoes: nada disso existe na mesa
_NO_TABLE = re.compile(r'\bdraft(ed|ing|s)?\b|\bstickers?\b|\btickets?\b|\battractions?\b|\{tk\}|\bcontraptions?\b', re.I)
_BAD_TYPE = re.compile(r'\b(Conspiracy|Dungeon|Stickers|Attraction|Contraption|Token|Emblem|Plane|Phenomenon|Scheme|Vanguard|Card)\b|^Hero$')


def fits_pack(row):
    """A impressao e uma carta de verdade de pacote? row: dict com name, layout, type_line e mana_cost."""
    front = (row['type_line'] or '').split(' // ')[0]
    if row['name'] in BANNED or row['layout'] in BAD_LAYOUTS or _BAD_TYPE.search(front.split('\u2014')[0].strip()) or not front:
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


# ---------------------------------------------------------------- fichas de todas as cartas
RARITIES = ('common', 'uncommon', 'rare', 'mythic')


def _display(rows):
    """Impressao que aparece no pacote: a principal do catalogo, se for de papel; senao a comum mais nova."""
    return next((row for row in rows if row[5]), None) or max(rows, key=lambda row: (not row[4], row[2] or datetime.date.min, -row[0]))


def build_cards(today=None, reads=True, progress=None):
    """Refaz DraftCard. Le as impressoes uma vez, em linhas finas, e so depois o texto de uma impressao por carta."""
    today = today or timezone.localdate()
    groups = defaultdict(list)
    skipped = set()
    rows = Card.objects.filter(digital=False).exclude(oracle_id=None).order_by().values_list(
        'id', 'oracle_id', 'released_at', 'rarity', 'is_variant', 'is_primary', 'commander_legal', 'name', 'layout', 'type_line', 'mana_cost', 'set_code')
    for pk, oracle, released, rarity, variant, primary, legal, name, layout, type_line, cost, code in rows.iterator(chunk_size=5000):
        if released is None or released > today or oracle in skipped:
            continue
        if legal == 'not_legal' or not fits_pack({'name': name, 'layout': layout, 'type_line': type_line, 'mana_cost': cost}) \
                or (type_line or '').startswith('Basic'):
            skipped.add(oracle)
            continue
        groups[oracle].append((pk, oracle, released, rarity, variant, primary, code))
    chosen = {}
    for oracle, prints in groups.items():
        first = min(prints, key=lambda row: (row[2], row[4], row[0]))
        if first[6] in JOKE_SETS:
            continue
        plain = [row for row in prints if not row[4]] or prints
        original = min(plain, key=lambda row: (row[2], row[0]))
        rarity = original[3] if original[3] in RARITIES else 'rare'
        chosen[_display(prints)[0]] = (oracle, first[2], original[0], rarity, any(row[3] == 'common' for row in plain))
    groups.clear()

    kinds = set()
    for type_line in Card.objects.filter(is_primary=True, type_line__contains='Creature').order_by().values_list('type_line', flat=True).iterator():
        front = type_line.split(' // ')[0]
        if '\u2014' in front:
            kinds.update(word for word in front.split('\u2014')[1].split() if word.isalpha())
    expression, words = tribes.pattern(kinds - {'Time', 'Lord'})

    ids = list(chosen)
    made = []
    for start in range(0, len(ids), 400):
        for card in Card.objects.filter(pk__in=ids[start:start + 400]).only(*ratings.FIELDS):
            oracle, released, original, rarity, pauper = chosen[card.pk]
            card.rarity = rarity
            sheet = ratings.sheet_of(card, reads=reads)
            changeling = 'Changeling' in (card.keywords or '') or 'every creature type' in (card.oracle_text or '')
            own = list(sheet.tribes) + (['Changeling'] if changeling and sheet.creature else [])
            cares = tribes.mentioned(card.oracle_text, card.name, expression, words)
            made.append(DraftCard(
                oracle_id=oracle, card_id=card.pk, first_id=original, name=card.name, year=released.year, released=released, rarity=rarity,
                pauper=pauper, colors=sheet.colors, identity=sheet.identity, cmc=sheet.cmc, role=sheet.role, score=sheet.score,
                usable=not sheet.basic and not _NO_TABLE.search((card.oracle_text or '').replace(card.name, '')), bot_ok=sheet.bot_ok,
                tribes=_bars(own, 200), cares=_bars(cares, 300)))
        if progress:
            progress(min(start + 400, len(ids)), len(ids))
    # Em pedacos pequenos, cada um na sua transacao: a mesa de quem esta jogando nunca espera por isto mais que um instante.
    # Quem abrir pacote no meio ve parte das notas novas e parte das antigas, o que nao faz diferenca.
    fields = [field.name for field in DraftCard._meta.concrete_fields if field.name not in ('id', 'oracle_id')]
    for start in range(0, len(made), 250):
        DraftCard.objects.bulk_create(made[start:start + 250], update_conflicts=True, unique_fields=['oracle_id'], update_fields=fields)
        time.sleep(0.01)
    fresh = {row.oracle_id for row in made}
    old = [pk for pk, oracle in DraftCard.objects.values_list('pk', 'oracle_id') if oracle not in fresh]
    for start in range(0, len(old), 500):
        DraftCard.objects.filter(pk__in=old[start:start + 500]).delete()
    return len(made)


def _bars(names, limit):
    text = ''.join(f'|{name}' for name in dict.fromkeys(names))
    return (text[:limit - 1].rsplit('|', 1)[0] if len(text) >= limit else text) + '|' if text else ''


# ---------------------------------------------------------------- anos e tribos
FLOOR = 36.0              # abaixo disto a carta nao entra em pacote montado por nos (se houver outras)


def year_counts():
    counts = defaultdict(int)
    for year in DraftCard.objects.filter(usable=True).order_by().values_list('year', flat=True).iterator():
        counts[year] += 1
    return [{'year': year, 'cards': count} for year, count in sorted(counts.items())]


MIN_TRIBE = 45            # criaturas boas de uma tribo, nas cores dela
MIN_TRIBE_LOW = 28        # das quais comuns e incomuns


def main_colors(counts, most=3):
    """Cores em que a tribo cabe: as que mais tem gente, ate cobrir quatro em cada cinco, no maximo tres."""
    total = sum(counts.values())
    chosen, covered = [], 0
    for color in sorted(counts, key=lambda item: -counts[item]):
        if len(chosen) == most or (chosen and covered >= 0.8 * total) or counts[color] < 6:
            break
        chosen.append(color)
        covered += counts[color]
    return ratings.ordered(chosen)


def read_tribes():
    """Tribos com gente suficiente para um draft, da maior para a menor."""
    members = defaultdict(list)
    for names, colors, rarity, card_id, score in DraftCard.objects.filter(
            usable=True, role='creature', score__gte=FLOOR).exclude(tribes='').order_by().values_list(
            'tribes', 'colors', 'rarity', 'card_id', 'score').iterator():
        for name in names.strip('|').split('|'):
            members[name].append((colors, rarity, card_id, score))
    found = []
    for name, rows in members.items():
        if name in tribes.SKIP or name == 'Changeling' or len(rows) < MIN_TRIBE:
            continue
        counts = Counter(row[0] for row in rows if len(row[0]) == 1)
        for most in (3, 5):          # tribo espalhada pelas cinco cores (Fractius): entra com todas
            colors = main_colors(counts, most)
            fits = [row for row in rows if set(row[0]) <= set(colors)]
            if len(fits) >= MIN_TRIBE:
                break
        low = sum(1 for row in fits if row[1] in ('common', 'uncommon'))
        if not colors or len(fits) < MIN_TRIBE or low < MIN_TRIBE_LOW:
            continue
        found.append({'key': name, 'label': tribes.label(name), 'colors': colors, 'cards': len(fits), 'ids': [row[2] for row in fits]})
    found.sort(key=lambda row: -row['cards'])
    for row in found:
        ids = row.pop('ids')
        best = None
        for start in range(0, min(len(ids), 1500), 500):
            card = Card.objects.filter(pk__in=ids[start:start + 500]).exclude(edhrec_rank=None).order_by('edhrec_rank').first()
            if card and (best is None or card.edhrec_rank < best.edhrec_rank):
                best = card
        row['art'] = art_of(best or Card.objects.filter(pk=ids[0]).first())
    return found


# ---------------------------------------------------------------- guardar e ler
EMPTY = {'sets': [], 'years': [], 'tribes': []}
KEEP_SECONDS = 60
_memory = {}


def build(reads=True, progress=None):
    """Refaz tudo (colecoes, fichas, anos, tribos). Comando build_draft_catalog; roda tambem no fim do import_cards."""
    build_cards(reads=reads, progress=progress)
    data = {'sets': read_sets(), 'years': year_counts(), 'tribes': read_tribes()}
    DraftCatalog.objects.update_or_create(key='options', defaults={'payload': data})
    forget()
    return data


def payload():
    """O catalogo guardado. Se ainda nao existe, manda montar em outro processo e devolve vazio (nunca monta dentro do pedido)."""
    if _memory and time.time() - _memory['at'] < KEEP_SECONDS:
        return _memory['data']
    row = DraftCatalog.objects.filter(key='options').first()
    if row is None:
        build_elsewhere()
        return EMPTY
    _memory.update(at=time.time(), data=row.payload)
    return row.payload


def forget():
    _memory.clear()


def build_elsewhere():
    """Monta o catalogo num processo a parte, com prioridade baixa, para nao pesar no servidor da mesa."""
    if settings.TESTING:
        return False
    limit = timezone.now() - datetime.timedelta(minutes=20)
    with transaction.atomic():
        if DraftCatalog.objects.filter(key='building', built_at__gte=limit).exists():
            return False
        DraftCatalog.objects.update_or_create(key='building', defaults={'payload': {}})
    command = [sys.executable, str(settings.BASE_DIR / 'manage.py'), 'build_draft_catalog']
    if os.name == 'posix':
        command = ['nice', '-n', '15'] + command
    flags = {'creationflags': subprocess.BELOW_NORMAL_PRIORITY_CLASS} if os.name == 'nt' else {'start_new_session': True}
    subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **flags)
    return True


def set_info(code):
    return next((row for row in payload()['sets'] if row['code'] == code), {'code': code, 'name': code.upper(), 'art': '', 'released': None})


def release_of(code):
    released = set_info(code)['released']
    return datetime.date.fromisoformat(released) if released else None
