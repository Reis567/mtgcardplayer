"""DRAFT: abre os pacotes.

Colecao (`set`): a receita da epoca (RECIPES). O que sai em pacote vem do campo `booster` do Scryfall quando
o import ja o preencheu; enquanto estiver vazio, valem as impressoes comuns da data principal da colecao.
Os outros tipos sao montados por nos a partir de DraftCard (draft/catalog.py): 10 comuns, 3 incomuns,
1 rara ou mitica e 1 livre, com piso de qualidade, criaturas, curva, remocao e cores conferidos por pacote.

Terreno basico nunca ocupa lugar de carta: na montagem ele e gratis. So o basico da neve entra, nas colecoes
em que ele faz falta (no lugar em que o pacote trazia o terreno).
"""
import datetime
import random
from collections import Counter, defaultdict
from dataclasses import dataclass

from django.utils import timezone

from cards.models import Card

from . import catalog
from .ratings import COLORS, ordered

COMMON, UNCOMMON, RARE, MYTHIC = 'common', 'uncommon', 'rare', 'mythic'


class NotReady(Exception):
    """O catalogo do draft ainda nao foi montado, ou o tipo escolhido nao tem cartas."""


# ---------------------------------------------------------------- receitas de cada epoca
# Cada lugar do pacote: nome da casa -> quantas. 'wild' e 'foil' sorteiam a raridade; 'dfc', 'bonus', 'snow' sao casas proprias.
OLD = {COMMON: 11, UNCOMMON: 3, RARE: 1}                                  # 1993-2008: 15 cartas, basico na folha das comuns
MODERN = {COMMON: 10, UNCOMMON: 3, RARE: 1}                               # 2008-2024: a 15a era o terreno basico
MASTERS = {COMMON: 10, UNCOMMON: 3, RARE: 1, 'foil': 1}                   # reedicoes: 15 cartas, uma brilhante de qualquer raridade
PLAY = {COMMON: 7, UNCOMMON: 3, RARE: 1, 'wild': 1, 'foil': 1}            # play booster (2024 em diante): 13 mais o terreno
PLAY_SINCE = datetime.date(2024, 2, 9)
MYTHIC_SINCE = datetime.date(2008, 10, 3)
WILD = ((COMMON, 0.18), (UNCOMMON, 0.58), (RARE, 0.20), (MYTHIC, 0.04))
FOIL = ((COMMON, 0.62), (UNCOMMON, 0.28), (RARE, 0.085), (MYTHIC, 0.015))
DFC = ((COMMON, 0.52), (UNCOMMON, 0.34), (RARE, 0.115), (MYTHIC, 0.025))
RECIPES = {
    'isd': {COMMON: 9, UNCOMMON: 3, RARE: 1, 'dfc': 1}, 'dka': {COMMON: 9, UNCOMMON: 3, RARE: 1, 'dfc': 1},
    'soi': {COMMON: 9, UNCOMMON: 3, RARE: 1, 'dfc': 1}, 'emn': {COMMON: 9, UNCOMMON: 3, RARE: 1, 'dfc': 1},
    'tsp': {COMMON: 10, UNCOMMON: 3, RARE: 1, 'bonus': 1}, 'tsr': {COMMON: 10, UNCOMMON: 3, RARE: 1, 'bonus': 1},
    '2xm': {COMMON: 8, UNCOMMON: 3, RARE: 2, 'foil': 2}, '2x2': {COMMON: 8, UNCOMMON: 3, RARE: 2, 'foil': 2},
    'stx': {COMMON: 9, UNCOMMON: 3, RARE: 1, 'bonus': 1}, 'bro': {COMMON: 9, UNCOMMON: 3, RARE: 1, 'bonus': 1},
    'mom': {COMMON: 9, UNCOMMON: 3, RARE: 1, 'bonus': 1}, 'woe': {COMMON: 9, UNCOMMON: 3, RARE: 1, 'bonus': 1},
    'otj': {COMMON: 6, UNCOMMON: 3, RARE: 1, 'bonus': 1, 'wild': 1, 'foil': 1},
    'csp': {COMMON: 11, UNCOMMON: 3, RARE: 1, 'snow': 1}, 'mh1': {COMMON: 10, UNCOMMON: 3, RARE: 1, 'snow': 1},
    'khm': {COMMON: 10, UNCOMMON: 3, RARE: 1, 'snow': 1},
}
BONUS_SETS = {'tsp': 'tsb', 'stx': 'sta', 'bro': 'brr', 'mom': 'mul', 'woe': 'wot', 'otj': 'otp'}
MASTERS_SETS = {'mma', 'mm2', 'mm3', 'ema', 'ima', 'a25', 'uma', 'dmr', 'rvr', 'inr'}
# Pacote sempre com pelo menos uma destas
ALWAYS = {'war': 'Planeswalker', 'dom': 'Legendary Creature'}


@dataclass
class Row:
    id: int
    key: str
    rarity: str
    bucket: str          # W U B R G, M (mais de uma cor) ou C (incolor e terreno)
    type_line: str
    dfc: bool = False
    # so nos pacotes montados por nos:
    cmc: float = 0
    role: str = ''
    score: float = 50
    weight: float = 1


def bucket_of(colors, type_line=''):
    colors = ordered((colors or '').replace(',', ''))
    return colors if len(colors) == 1 else 'M' if colors else 'C'


def read_set(code):
    """As cartas que saem em pacote desta colecao, uma impressao de cada."""
    fields = ('id', 'oracle_id', 'name', 'rarity', 'colors', 'type_line', 'mana_cost', 'layout', 'is_variant', 'released_at', 'booster')
    rows = list(Card.objects.filter(set_code=code, digital=False).order_by('is_variant', 'id').values(*fields))
    if any(row['booster'] for row in rows):
        rows = [row for row in rows if row['booster']]
    else:
        dates = Counter(row['released_at'] for row in rows if not row['is_variant'])
        main = dates.most_common(1)[0][0] if dates else None
        rows = [row for row in rows if not row['is_variant'] and row['released_at'] == main]
    found, seen = [], set()
    for row in rows:
        key = str(row['oracle_id'] or row['name'])
        if key in seen or not catalog.fits_pack(row):
            continue
        seen.add(key)
        found.append(Row(row['id'], key, row['rarity'], bucket_of(row['colors']), row['type_line'] or '',
                         dfc=row['layout'] in ('transform', 'modal_dfc', 'meld')))
    return found


def read_bonus(code):
    """Folha extra da colecao (cartas antigas de Time Spiral, Arquivo Mistico...): qualquer impressao em papel serve."""
    if code == 'tsr':
        rows = Card.objects.filter(set_code='tsr', digital=False, rarity__in=('special', 'bonus'))
    else:
        rows = Card.objects.filter(set_code=BONUS_SETS[code], digital=False)
    found, seen = [], set()
    for row in rows.order_by('is_variant', 'id').values('id', 'oracle_id', 'name', 'rarity', 'colors', 'type_line', 'mana_cost', 'layout'):
        key = str(row['oracle_id'] or row['name'])
        if key not in seen and catalog.fits_pack(row):
            seen.add(key)
            found.append(Row(row['id'], key, row['rarity'], bucket_of(row['colors']), row['type_line'] or ''))
    return found


class SetBox:
    """As folhas de uma colecao e a receita do pacote dela."""

    def __init__(self, code):
        self.code = code
        rows = read_set(code)
        if not rows:
            raise NotReady('Esta coleção não tem cartas para abrir pacote.')
        self.snow = [row for row in rows if 'Basic' in row.type_line and 'Snow' in row.type_line]
        rows = [row for row in rows if 'Basic' not in row.type_line]
        released = catalog.release_of(code) or datetime.date(2000, 1, 1)
        self.recipe = dict(RECIPES.get(code) or (
            MASTERS if code in MASTERS_SETS else PLAY if released >= PLAY_SINCE else MODERN if released >= MYTHIC_SINCE else OLD))
        self.bonus = read_bonus(code) if 'bonus' in self.recipe else []
        for slot, sheet in (('bonus', self.bonus), ('snow', self.snow)):
            if slot in self.recipe and not sheet:
                self.recipe.pop(slot)
                if slot == 'bonus':
                    self.recipe[COMMON] += 1
        self.sheets = defaultdict(list)
        self.dfc = defaultdict(list)
        for row in rows:
            (self.dfc if row.dfc and 'dfc' in self.recipe else self.sheets)[row.rarity].append(row)
        if 'dfc' in self.recipe and not self.dfc:
            self.recipe.pop('dfc')
            self.recipe[COMMON] += 1
        rares, mythics = len(self.sheets[RARE]), len(self.sheets[MYTHIC])
        # Folha das raras: cada rara duas vezes, cada mitica uma (53 e 15 dao 1 mitica em 8; 60 e 20, 1 em 7)
        self.mythic_odds = mythics / (2 * rares + mythics) if rares and mythics else 0.0
        self.always = ALWAYS.get(code)

    def _rare(self, rng):
        return MYTHIC if rng.random() < self.mythic_odds else RARE

    def _draw(self, sheets, rarity, used, rng):
        for name in (rarity, RARE, UNCOMMON, COMMON):
            options = [row for row in sheets.get(name, ()) if row.key not in used]
            if options:
                return rng.choice(options)
        return None

    def open(self, rng):
        for _ in range(60):
            pack = self._open(rng)
            if not self.always or any(all(word in row.type_line for word in self.always.split()) for row in pack):
                break
        return pack

    def _open(self, rng):
        used, pack = set(), []

        def add(row):
            if row is not None:
                used.add(row.key)
                pack.append(row)
        for _ in range(self.recipe.get(RARE, 0)):
            add(self._draw(self.sheets, self._rare(rng), used, rng))
        for _ in range(self.recipe.get(UNCOMMON, 0)):
            add(self._draw(self.sheets, UNCOMMON, used, rng))
        for row in balanced(self.sheets[COMMON], self.recipe.get(COMMON, 0), rng):
            add(row)
        for slot, odds, sheets in (('wild', WILD, self.sheets), ('foil', FOIL, self.sheets), ('dfc', DFC, self.dfc)):
            for _ in range(self.recipe.get(slot, 0)):
                rarity = roll(odds, rng)
                add(self._draw(sheets, MYTHIC if rarity == MYTHIC and sheets.get(MYTHIC) else RARE if rarity == MYTHIC else rarity, used, rng))
        for _ in range(self.recipe.get('bonus', 0)):
            options = [row for row in self.bonus if row.key not in used]
            if options:
                add(rng.choice(options))
        for _ in range(self.recipe.get('snow', 0)):
            add(rng.choice(self.snow))
        # Nada de lugar vazio: numa colecao com folha curta, completa com o que houver
        target = sum(self.recipe.values())
        while len(pack) < target:
            row = self._draw(self.sheets, COMMON, used, rng)
            if row is None:
                break
            add(row)
        order = {MYTHIC: 0, RARE: 0, 'special': 1, 'bonus': 1, UNCOMMON: 2, COMMON: 3}
        return sorted(pack, key=lambda row: (order.get(row.rarity, 4), 'Basic' in row.type_line))


def roll(odds, rng):
    point = rng.random() * sum(chance for _, chance in odds)
    for name, chance in odds:
        point -= chance
        if point < 0:
            return name
    return odds[-1][0]


def balanced(sheet, count, rng):
    """`count` comuns diferentes, com as cinco cores presentes e cada comum com a mesma chance de sair.

    A folha impressa ja distribui as cores: aqui vai uma de cada cor e o resto e sorteado so com o que falta
    para a proporcao de cada cor dar certo.
    """
    groups = defaultdict(list)
    for row in sheet:
        groups[row.bucket].append(row)
    if not sheet or count <= 0:
        return []
    fixed = [color for color in COLORS if groups[color] and len(groups[color]) * count / len(sheet) >= 0.95] if count >= 6 else []
    chosen = [rng.choice(groups[color]) for color in fixed]
    left = {name: max(0.0, len(rows) * count / len(sheet) - (name in fixed)) for name, rows in groups.items()}
    used = {row.key for row in chosen}
    while len(chosen) < min(count, len(sheet)):
        names = [name for name in left if any(row.key not in used for row in groups[name])]
        weights = [left[name] for name in names]
        if not any(weights):
            weights = [len(groups[name]) for name in names]
        name = rng.choices(names, weights)[0]
        row = rng.choice([row for row in groups[name] if row.key not in used])
        used.add(row.key)
        chosen.append(row)
    return chosen


# ---------------------------------------------------------------- porta de entrada
class Opener:
    """Abre os pacotes de um draft. Um por mesa: sabe o que ja saiu e controla a repeticao."""

    def __init__(self, event, rng=None):
        self.event = event
        self.rng = rng or random.SystemRandom()
        self.boxes = {}

    def rows(self, pack_number):
        if self.event.kind == 'set':
            codes = self.event.config['sets']
            code = codes[(pack_number - 1) % len(codes)]
            if code not in self.boxes:
                self.boxes[code] = SetBox(code)
            return self.boxes[code].open(self.rng)
        raise NotReady('Este tipo de draft ainda não está disponível.')

    def open(self, pack_number):
        rows = self.rows(pack_number)
        cards = Card.objects.in_bulk([row.id for row in rows])
        return [cards[row.id] for row in rows]


def open_booster(event, rng, pack_number=1):
    return Opener(event, rng).open(pack_number)


def available_sets():
    return options()['sets']


def options():
    """O que a tela de criar draft oferece."""
    data = catalog.payload()
    kinds = [{'kind': 'set', 'label': 'Por coleção', 'hint': 'Pacotes como os da época, de uma coleção só ou de uma por pacote.'}]
    return {'ready': bool(data['sets']), 'kinds': kinds, 'sets': data['sets'], 'years': data['years'], 'tribes': data['tribes'],
            'cube': {'cards': 0, 'max_seats': 0}}


def check_config(kind, config, seats=8, packs=3):
    """Configuracao conferida e limpa, pronta para gravar. ValueError com texto para o jogador."""
    if not isinstance(config, dict):
        raise ValueError('Configuração inválida.')
    if kind == 'set':
        codes = config.get('sets')
        codes = [codes] if isinstance(codes, str) else codes
        if not isinstance(codes, (list, tuple)) or not codes:
            raise ValueError('Escolha a coleção.')
        codes = [str(code).lower() for code in codes][:packs]
        known = {row['code'] for row in available_sets()}
        if not set(codes) <= known:
            raise ValueError('Esta coleção não está disponível para draft.')
        if len(set(codes)) == 1:
            codes = codes[:1]
        elif len(codes) != packs:
            raise ValueError('Escolha uma coleção para cada pacote, ou uma só para todos.')
        return {'sets': codes}
    raise ValueError('Este tipo de draft ainda não está disponível.')


def config_label(kind, config):
    if kind == 'set':
        return ' + '.join(catalog.set_info(code)['name'] for code in config.get('sets', []))
    return ''


def config_art(kind, config):
    if kind == 'set' and config.get('sets'):
        return catalog.set_info(config['sets'][0])['art']
    return ''
