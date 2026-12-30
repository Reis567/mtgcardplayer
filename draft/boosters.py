"""DRAFT: abre os pacotes.

Colecao (`set`): a receita da epoca (RECIPES). O que sai em pacote vem do campo `booster` do Scryfall quando
o import ja o preencheu; enquanto estiver vazio, valem as impressoes comuns da data principal da colecao.
Os outros tipos sao montados por nos a partir de DraftCard (draft/catalog.py): 10 comuns, 3 incomuns,
1 rara ou mitica e 1 livre, com piso de qualidade, criaturas, curva, remocao e cores conferidos por pacote.

Terreno basico nunca ocupa lugar de carta: na montagem ele e gratis. So o basico da neve entra, nas colecoes
em que ele faz falta (no lugar em que o pacote trazia o terreno).
"""
import datetime
import math
import random
import re
from collections import Counter, defaultdict
from dataclasses import dataclass

from django.db.models import Count, Q

from cards.models import Card

from . import catalog, cubes, surprises, themes
from .models import DraftCard
from .ratings import COLORS, mana_made, ordered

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
    'csp': {COMMON: 10, UNCOMMON: 3, RARE: 1, 'snow': 1}, 'mh1': {COMMON: 10, UNCOMMON: 3, RARE: 1, 'snow': 1},
    'khm': {COMMON: 10, UNCOMMON: 3, RARE: 1, 'snow': 1},
}
BONUS_WEIGHT = {COMMON: 8, UNCOMMON: 8, RARE: 2, MYTHIC: 1}       # duas em tres sao incomuns; mitica, 1 em 15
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


def _printing(row):
    """Ordem de preferencia entre impressoes da mesma carta: a moldura comum e, nela, o menor numero da colecao."""
    digits = re.sub(r'\D', '', row['collector_number'] or '')
    return bool(row['is_variant']), int(digits) if digits else 10 ** 6, row['id']


def read_set(code):
    """As cartas que saem em pacote desta colecao, uma impressao de cada."""
    fields = ('id', 'oracle_id', 'name', 'rarity', 'colors', 'type_line', 'mana_cost', 'layout', 'is_variant', 'released_at', 'booster',
              'collector_number')
    rows = sorted(Card.objects.filter(set_code=code, digital=False).values(*fields), key=_printing)
    if any(row['booster'] for row in rows):
        rows = [row for row in rows if row['booster']]
    else:
        dates = Counter(row['released_at'] for row in rows if not row['is_variant'])
        main = dates.most_common(1)[0][0] if dates else None
        rows = [row for row in rows if row['released_at'] == main and (
            not row['is_variant'] or (row['type_line'] or '').startswith('Basic Snow'))]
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
    fields = ('id', 'oracle_id', 'name', 'rarity', 'colors', 'type_line', 'mana_cost', 'layout', 'is_variant', 'collector_number')
    for row in sorted(rows.values(*fields), key=_printing):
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
                add(rng.choices(options, [BONUS_WEIGHT.get(row.rarity, 1) for row in options])[0])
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


# ---------------------------------------------------------------- pacotes montados por nos
PACK = 15
FLOOR = catalog.FLOOR
WANT_CREATURES, WANT_REMOVAL, WANT_CHEAP, MAX_LANDS, MAX_HEAVY, MAX_COLOR = 7, 1, 7, 2, 3, 5
ROW_FIELDS = ('card_id', 'first_id', 'oracle_id', 'rarity', 'colors', 'cmc', 'role', 'score', 'tribes', 'cares')


@dataclass
class Mixed(Row):
    tribes: frozenset = frozenset()
    cares: frozenset = frozenset()
    letters: str = ''          # todas as cores do custo
    theme: bool = False        # carta do tema escolhido

    @property
    def land(self):
        return self.role == 'land'


def read_mixed(query, first=False, flat=False):
    """Fichas de DraftCard como linhas de sorteio. first: mostra a primeira impressao. flat: ignora a raridade."""
    rows = []
    for card, original, oracle, rarity, colors, cmc, role, score, names, cares in query.order_by('oracle_id').values_list(*ROW_FIELDS):
        rows.append(Mixed(
            original if first and original else card, str(oracle), COMMON if flat else rarity, bucket_of(colors), '', cmc=cmc, role=role,
            score=score, weight=math.exp(max(-1.2, min(1.2, (score - 46) / 14))),
            tribes=frozenset(names.strip('|').split('|')) if names else frozenset(),
            cares=frozenset(cares.strip('|').split('|')) if cares else frozenset(), letters=colors))
    return rows


def sampled(query, rng, most):
    """Uma amostra de `query` com ate most[raridade] cartas de cada: base enorme nao precisa ser lida inteira."""
    ids = defaultdict(list)
    for pk, rarity in query.order_by('oracle_id').values_list('pk', 'rarity'):
        ids[rarity].append(pk)
    chosen = [pk for rarity, found in ids.items() for pk in (rng.sample(found, most[rarity]) if len(found) > most[rarity] else found)]
    return DraftCard.objects.filter(pk__in=chosen)


MANY = {COMMON: 900, UNCOMMON: 420, RARE: 220, MYTHIC: 60}
ALL_RARITIES = {COMMON: 900, UNCOMMON: 700, RARE: 900, MYTHIC: 300}      # mesa que abre muita rara
FEW = {COMMON: 260, UNCOMMON: 180, RARE: 60, MYTHIC: 20}


def quality_floor(rows, needed):
    """Tira o fundo do barril: tudo abaixo de FLOOR, desde que sobrem cartas para nao repetir demais."""
    good = [row for row in rows if row.score >= FLOOR]
    if len(good) >= needed:
        return good
    return sorted(rows, key=lambda row: -row.score)[:max(needed, len(good))]


# ---------- que raridades saem no pacote ----------
# chave: (nome, como e, lugares do pacote, raridades que entram)
MIXES = {
    'normal': ('Como num pacote', '10 comuns, 3 incomuns e 1 rara por pacote, mais 1 livre.', None, None),
    'rich': ('Mais raras', '4 raras, 5 incomuns e 6 comuns por pacote.', (RARE,) * 4 + (UNCOMMON,) * 5 + (COMMON,) * 6, None),
    'uncommon': ('Comuns e incomuns', 'Nenhuma rara: 5 incomuns e 10 comuns por pacote.', (UNCOMMON,) * 5 + (COMMON,) * 10, (COMMON, UNCOMMON)),
    'rares': ('Só raras e míticas', 'Quinze raras ou míticas por pacote.', (RARE,) * 15, (RARE, MYTHIC)),
    'flat': ('Tudo misturado', 'Toda carta tem a mesma chance, seja qual for a raridade.', (COMMON,) * 15, None),
}
STRONG = 46.0             # "so cartas fortes": nota minima em draft
FILTERED = ('general', 'theme', 'tribal', 'colors', 'pauper', 'year')      # tipos que aceitam epoca, raridade e forca


def narrowed(query, config, kind=''):
    """Epoca (ano da primeira impressao), raridade e forca, quando o anfitriao pediu."""
    if kind != 'year' and config.get('from'):
        query = query.filter(year__gte=config['from'], year__lte=config['to'])
    rarities = MIXES[config.get('mix') or 'normal'][3]
    if rarities and kind != 'pauper':
        query = query.filter(rarity__in=rarities)
    if config.get('strong'):
        query = query.filter(score__gte=STRONG)
    return query


class MixBox:
    """Pacote de 15: 10 comuns, 3 incomuns, 1 rara ou mitica e 1 livre, montado para ser jogavel.

    A cada carta sorteada olha o que ainda falta no pacote (cor ausente, criatura, remocao, custo baixo) e
    restringe o sorteio enquanto falta. `out` conta as copias que ja sairam na mesa inteira.
    """
    slots = (RARE, UNCOMMON, UNCOMMON, UNCOMMON, 'free') + (COMMON,) * 10

    def __init__(self, rows, tables, mix='normal'):
        """tables: quantos pacotes a mesa vai abrir (para calcular quantas copias sao toleraveis)."""
        self.slots = MIXES[mix][2] or self.slots
        floors, copies = {COMMON: 10, UNCOMMON: 3.5, RARE: 1, MYTHIC: 0.2}, {COMMON: 11, UNCOMMON: 4, RARE: 1.2, MYTHIC: 0.3}
        if MIXES[mix][2]:
            many = Counter(self.slots)
            floors = copies = {COMMON: many[COMMON], UNCOMMON: many[UNCOMMON], RARE: many[RARE] * 0.9, MYTHIC: many[RARE] * 0.15}
        self.sheets = defaultdict(list)
        for row in rows:
            self.sheets[row.rarity].append(row)
        for rarity, share in floors.items():
            self.sheets[rarity] = quality_floor(self.sheets[rarity], int(share * tables * 0.7) + 5)
        self.out = Counter()
        self.colors = [color for color in COLORS if any(row.bucket == color for row in rows)]
        self.limit = {rarity: max(1, math.ceil(share * tables / max(1, len(self.sheets[rarity])) * 1.6))
                      for rarity, share in copies.items()}
        # Com duas ou tres cores na mesa, cada pacote tem mais de cada uma
        self.most = max(MAX_COLOR, PACK // max(1, len(self.colors)) + 1)

    def pools(self, slot, rng):
        """Folhas em que este lugar pode sortear, na ordem de preferencia."""
        if slot == 'free':
            slot = roll(((COMMON, 0.45), (UNCOMMON, 0.40), (RARE, 0.13), (MYTHIC, 0.02)), rng)
        if slot == RARE and rng.random() < 0.125:
            slot = MYTHIC
        nearest = {MYTHIC: (MYTHIC, RARE, UNCOMMON, COMMON), RARE: (RARE, MYTHIC, UNCOMMON, COMMON),
                   UNCOMMON: (UNCOMMON, COMMON, RARE, MYTHIC), COMMON: (COMMON, UNCOMMON, RARE, MYTHIC)}[slot]
        return [self.sheets[name] for name in nearest]

    def allowed(self, row, pack, used):
        """O que nunca pode: repetir no pacote, passar do limite da mesa, terreno e custo alto demais, cor demais."""
        if row.key in used or self.out[row.key] >= self.limit[row.rarity]:
            return False
        if row.land and sum(other.land for other in pack) >= MAX_LANDS:
            return False
        if row.cmc >= 6 and sum(other.cmc >= 6 for other in pack) >= MAX_HEAVY:
            return False
        return row.bucket == 'C' or sum(other.bucket == row.bucket for other in pack) < self.most

    def needs(self, pack, left, rng):
        """Condicoes que a proxima carta precisa cumprir, da mais urgente para a menos."""
        wants = []
        creatures = sum(row.role == 'creature' for row in pack)
        removal = sum(row.role == 'removal' for row in pack)
        cheap = sum(not row.land and row.cmc <= 3 for row in pack)
        missing = [color for color in self.colors if not any(row.bucket == color for row in pack)]
        if missing and left <= len(missing) + 4:
            wants.append(lambda row: row.bucket in missing)
        if creatures < WANT_CREATURES and left <= WANT_CREATURES - creatures + 3:
            wants.append(lambda row: row.role == 'creature')
        if removal < WANT_REMOVAL and left <= 6:
            wants.append(lambda row: row.role == 'removal')
        if cheap < WANT_CHEAP and left <= WANT_CHEAP - cheap + 2:
            wants.append(lambda row: not row.land and row.cmc <= 3)
        return wants

    def weigh(self, row):
        return row.weight * 0.3 ** self.out[row.key] * (0.35 if row.role in ('other', 'fixer') else 0.5 if row.role in ('land', 'trick') else 1)

    def draw(self, sheets, pack, used, wants, rng):
        """Uma carta: tenta cumprir todas as condicoes, depois larga as menos urgentes."""
        for count in range(len(wants), -1, -1):
            for sheet in sheets:
                options = [row for row in sheet if self.allowed(row, pack, used) and all(want(row) for want in wants[:count])]
                if options:
                    return self.by_color(options, rng)
        for sheet in sheets:         # mesa grande, base pequena: melhor repetir na mesa do que faltar carta
            options = [row for row in sheet if row.key not in used]
            if options:
                return self.by_color(options, rng)
        return None

    def by_color(self, options, rng):
        """Sorteia a cor antes da carta: cor com mais cartas na base nao toma conta do draft."""
        groups = defaultdict(list)
        for row in options:
            groups[row.bucket].append(row)
        names = sorted(groups)
        name = rng.choices(names, [{'M': 0.55, 'C': 0.5}.get(name, 1.0) for name in names])[0]
        rows = groups[name]
        return rng.choices(rows, [self.weigh(row) for row in rows])[0]

    def open(self, rng):
        pack, used = [], set()
        for index, slot in enumerate(self.slots):
            wants = self.needs(pack, len(self.slots) - index, rng)
            row = self.draw(self.pools(slot, rng), pack, used, wants, rng)
            if row is None:
                break
            used.add(row.key)
            self.out[row.key] += 1
            pack.append(row)
        order = {MYTHIC: 0, RARE: 0, UNCOMMON: 1, COMMON: 2}
        return sorted(pack, key=lambda row: order[row.rarity])


class ThemeBox(MixBox):
    """Pacote com pelo menos metade das cartas do tema; o resto e o basico para o deck funcionar."""
    MEMBERS = 8

    def __init__(self, rows, tables, mix='normal'):
        super().__init__(rows, tables, mix)
        groups = Counter(row.bucket for row in rows if row.theme)
        if groups and max(groups.values()) > sum(groups.values()) * 0.8:       # tema de um grupo so (as multicoloridas)
            self.most = self.MEMBERS

    def needs(self, pack, left, rng):
        wants = super().needs(pack, left, rng)
        return [lambda row: row.theme] + wants if sum(row.theme for row in pack) < self.MEMBERS else wants


class ChaosBox:
    """Cada pacote de uma colecao sorteada."""
    MOST = 24              # colecoes diferentes por mesa: cada uma e lida do banco uma vez

    def __init__(self, codes, rng):
        self.codes, self.left, self.boxes = rng.sample(codes, min(self.MOST, len(codes))), [], {}

    def open(self, rng):
        if not self.left:
            self.left = rng.sample(self.codes, len(self.codes))
        code = self.left.pop()
        if code not in self.boxes:
            self.boxes[code] = SetBox(code)
        return self.boxes[code].open(rng)


class CubeBox:
    """Cubo: uma copia de cada carta. As cartas da mesa sao separadas antes e distribuidas como quem reparte um baralho
    arrumado por cor e tipo, entao todo pacote recebe a mesma mistura de cores, criaturas e custos."""

    def __init__(self, rows, tables):
        self.rows, self.tables, self.piles = rows, tables, []

    def open(self, rng):
        if not self.piles:
            rows = rng.sample(self.rows, min(len(self.rows), self.tables * PACK))
            rows.sort(key=lambda row: (row.bucket, row.role == 'creature', row.role, row.cmc))
            count = max(1, len(rows) // PACK)
            self.piles = [rows[index::count][:PACK] for index in range(count)]
            rng.shuffle(self.piles)
        return self.piles.pop()


class TribalBox(MixBox):
    """Pacote de 15 das tribos escolhidas: gente delas, cartas que falam delas e uma base neutra nas mesmas cores."""
    MEMBERS, NEUTRAL = 8, 5
    SHARES = {'normal': {COMMON: 10, UNCOMMON: 6, RARE: 2, MYTHIC: 0.9}, 'rich': {COMMON: 5, UNCOMMON: 6, RARE: 6, MYTHIC: 3},
              'uncommon': {COMMON: 10, UNCOMMON: 7, RARE: 1, MYTHIC: 1}, 'rares': {COMMON: 1, UNCOMMON: 1, RARE: 6, MYTHIC: 3},
              'flat': {COMMON: 1, UNCOMMON: 1, RARE: 1, MYTHIC: 1}}

    def __init__(self, tribe_rows, neutral, tables, mix='normal'):
        """tribe_rows: {tribo: [criaturas]}; neutral: remocao, truques, correcao de mana e cartas que falam das tribos."""
        self.names = sorted(tribe_rows)
        everyone = {row.key: row for rows in tribe_rows.values() for row in rows}
        super().__init__(list(everyone.values()) + [row for row in neutral if row.key not in everyone], tables, mix)
        self.shares = self.SHARES.get(mix, self.SHARES['normal'])
        self.few_rares = mix == 'normal'
        # Raridade aqui e so tempero: a tribo pequena usa a gente que tem
        self.members = {}
        for name, rows in tribe_rows.items():
            self.members[name] = quality_floor(rows, int(self.MEMBERS / len(tribe_rows) * tables * 0.45))
        self.cards = {'cares': [row for row in neutral if row.cares & set(self.names) and row.role != 'creature' and row.key not in everyone]}
        for role in ('removal', 'trick', 'land', 'fixer', 'other'):
            self.cards[role] = [row for row in neutral if row.role == role and row.score >= FLOOR]
        self.turn = 0

    def _pick(self, rows, pack, used, rng, cap, strict=False):
        """Sorteio com raridade pesando: comum sai mais que rara. cap: copias na mesa (strict: nem uma a mais)."""
        options = [row for row in rows if row.key not in used and self.out[row.key] < cap]
        if not options and not strict:
            options = [row for row in rows if row.key not in used]
        if not options:
            return None
        rares = sum(row.rarity in (RARE, MYTHIC) for row in pack)
        heavy = sum(row.cmc >= 6 for row in pack)
        weights = [self.shares[row.rarity] * row.weight * 0.3 ** self.out[row.key] * (0.05 if self.few_rares and rares >= 2 and row.rarity in (RARE, MYTHIC) else 1)
                   * (0.05 if heavy >= MAX_HEAVY and row.cmc >= 6 else 1) * (1.5 if row.cmc <= 3 else 1) for row in options]
        return rng.choices(options, weights)[0]

    def open(self, rng):
        pack, used = [], set()

        def add(row):
            if row is None:
                return False
            used.add(row.key)
            self.out[row.key] += 1
            pack.append(row)
            return True
        total = len(self.names)
        for _ in range(self.MEMBERS):                 # em rodizio: todas as tribos aparecem igual na mesa
            for shift in range(total):
                name = self.names[(self.turn + shift) % total]
                if add(self._pick(self.members[name], pack, used, rng, 4)):
                    self.turn += shift + 1
                    break
        have = Counter(row.bucket for row in pack)

        def lean(rows):
            """Remocao e truque puxam para as cores que o pacote ainda nao tem."""
            least = [row for row in rows if row.bucket == 'C' or have[row.bucket] <= min((have[color] for color in self.colors), default=0) + 1]
            return least or rows
        plan = ['removal', 'removal', 'cares', 'trick' if rng.random() < 0.6 else 'other', 'land' if rng.random() < 0.7 else 'fixer',
                'removal' if rng.random() < 0.4 else 'cares']
        for kind in plan:
            # Poucas cartas falam de certas tribos: esgotadas as copias, entra outra ajuda no lugar em vez da mesma carta vinte vezes
            for other in (kind, 'removal', 'trick', 'other'):
                rows = self.cards.get(other) or []
                if add(self._pick(lean(rows) if other in ('removal', 'trick') else rows, pack, used, rng, 3, strict=True)):
                    have[pack[-1].bucket] += 1
                    break
        while len(pack) < PACK:
            if not add(self._pick([row for rows in self.members.values() for row in rows], pack, used, rng, 5)):
                if not add(self._pick([row for rows in self.cards.values() for row in rows], pack, used, rng, 9)):
                    break
        order = {MYTHIC: 0, RARE: 0, UNCOMMON: 1, COMMON: 2}
        return sorted(pack, key=lambda row: order[row.rarity])


# ---------------------------------------------------------------- bases de cada tipo
def group_cube():
    """Fichas das cartas que estao nos decks do grupo (sem terreno basico e sem carta so de mesa cheia)."""
    from decks.models import Deck, DeckCard
    decks = Deck.visible().filter(owner__active=True, owner__is_bot=False, commander__isnull=False)
    ids = decks.order_by().values('pk')
    oracles = DeckCard.objects.filter(deck__in=ids).order_by().values('card__oracle_id')
    leaders = decks.order_by().values('commander__oracle_id')
    return DraftCard.objects.filter(usable=True, score__gte=26).filter(Q(oracle_id__in=oracles) | Q(oracle_id__in=leaders))


def cube_rows():
    """Lista do cubo: terrenos e artefatos de mana entram em dose, senao tomam conta (sao o que mais ha em deck de Commander)."""
    rows = read_mixed(group_cube(), flat=True)
    rest = [row for row in rows if row.role not in ('land', 'fixer')]
    lands = sorted((row for row in rows if row.role == 'land'), key=lambda row: -row.score)[:len(rest) // 14]
    fixers = sorted((row for row in rows if row.role == 'fixer'), key=lambda row: -row.score)[:len(rest) // 14]
    return rest + lands + fixers


def year_query(first, last):
    return DraftCard.objects.filter(usable=True, year__gte=first, year__lte=last)


def pool_of(kind, config):
    """As fichas de que saem os pacotes montados por nos (None: o tipo tem base propria)."""
    usable = DraftCard.objects.filter(usable=True)
    if kind == 'year':
        query = year_query(config['from'], config['to'])
    elif kind in ('general', 'theme'):
        query = usable.filter(score__gte=FLOOR + 4)
    elif kind == 'pauper':
        query = usable.filter(pauper=True, score__gte=FLOOR + 2)
    elif kind == 'colors':
        out = [color for color in COLORS if color not in config['colors']]
        query = usable.filter(score__gte=FLOOR + 2)
        for color in out:              # terreno que so serve a quem ficou de fora tambem sai
            query = query.exclude(colors__contains=color).exclude(role='land', identity__contains=color)
    else:
        return None
    return narrowed(query, config, kind)


def theme_rows(query, key, rng, most, flat):
    """As cartas do tema (marcadas) e uma base neutra: remocao, truques, mana e criaturas comuns."""
    on = {str(oracle) for oracle in query.filter(themes.query(key)).values_list('oracle_id', flat=True)}
    rows = read_mixed(sampled(query.filter(oracle_id__in=on) if len(on) < 900 else query.filter(themes.query(key)), rng, most), flat=flat)
    for row in rows:
        row.theme = True
    return rows + [row for row in read_mixed(sampled(query, rng, FEW), flat=flat) if row.key not in on]


def chaos_codes(config):
    first, last = config.get('from') or 0, config.get('to') or 9999
    return [row['code'] for row in catalog.payload()['sets'] if first <= int(row['released'][:4]) <= last]


def tribal_rows(names, rng, config=None):
    """({tribo: criaturas nas cores dela}, neutras nas cores da mesa)."""
    info = {row['key']: row for row in catalog.payload()['tribes']}
    colors = set(''.join(info[name]['colors'] for name in names))
    # Uma leitura so da tabela (sao dezenas de milhares de fichas); a separacao por tribo e papel e feita aqui
    wanted, about = Q(), Q()
    for name in names:
        wanted |= Q(tribes__contains=f'|{name}|')
        about |= Q(cares__contains=f'|{name}|')
    config = config or {}
    helpers = ('removal', 'trick', 'fixer', 'land')
    # Ajuda neutra e comum ou incomum; quem pediu mais raras recebe raras tambem ai
    helping = {'normal': (COMMON, UNCOMMON), 'uncommon': (COMMON, UNCOMMON), 'rares': (RARE, MYTHIC)}.get(
        config.get('mix') or 'normal', (COMMON, UNCOMMON, RARE, MYTHIC))
    base = narrowed(DraftCard.objects.filter(usable=True), config).filter(
        Q(role='creature') & wanted | Q(role__in=helpers, score__gte=FLOOR, rarity__in=helping)
        | ~Q(role='creature') & about & Q(score__gte=26))
    pools, about_ids = defaultdict(lambda: defaultdict(list)), []
    for pk, role, rarity, own, score, tribes, cares in base.order_by('oracle_id').values_list(
            'pk', 'role', 'rarity', 'colors', 'score', 'tribes', 'cares'):
        if role == 'creature':
            for name in names:
                if f'|{name}|' in tribes and set(own) <= set(info[name]['colors']):
                    pools[name][rarity].append(pk)
            continue
        if score >= FLOOR and role in helpers and rarity in helping and set(own) <= colors:
            pools[f' {role}'][rarity].append(pk)
        if any(f'|{name}|' in cares for name in names) and set(own) <= colors:
            about_ids.append(pk)
    picked = {key: [pk for rarity, ids in found.items() for pk in (rng.sample(ids, FEW[rarity]) if len(ids) > FEW[rarity] else ids)]
              for key, found in pools.items()}
    every = set(about_ids).union(*picked.values())
    where = {str(oracle): pk for oracle, pk in DraftCard.objects.filter(pk__in=every).values_list('oracle_id', 'pk')}
    rows = {where[row.key]: row for row in read_mixed(DraftCard.objects.filter(pk__in=every))}
    members = {name: [rows[pk] for pk in picked.get(name, ())] for name in names}
    neutral = [rows[pk] for pk in dict.fromkeys([pk for role in helpers for pk in picked.get(f' {role}', ())] + about_ids)]
    # terreno neutro so serve se corrigir as cores da mesa
    makes = _land_colors([row for row in neutral if row.land])
    neutral = [row for row in neutral if not row.land or len(makes.get(row.key, set()) & colors) >= min(2, len(colors))]
    return members, neutral


def _land_colors(rows):
    lands = Card.objects.filter(pk__in=[row.id for row in rows]).only('id', 'type_line', 'oracle_text')
    by_id = {card.pk: set(mana_made(card.type_line, card.oracle_text)) for card in lands}
    return {row.key: by_id.get(row.id, set()) for row in rows}


# ---------------------------------------------------------------- pacote menor
SIZES = (9, 12)            # alem do inteiro


def shrink(cards, size, rng):
    """O pacote com menos cartas: fica a primeira (a rara) e o resto e sorteado, na mesma ordem."""
    if len(cards) <= size:
        return cards
    keep = {0, *rng.sample(range(1, len(cards)), size - 1)}
    return [pk for spot, pk in enumerate(cards) if spot in keep]


def kept(config, packs):
    """Quantas cartas cada um leva de um draft de pacotes."""
    size = config.get('size') or PACK
    return packs * ((size + 1) // 2 if config.get('burn') else size)


# ---------------------------------------------------------------- porta de entrada
class Opener:
    """Abre os pacotes de um draft. Um por mesa: sabe o que ja saiu e controla a repeticao."""

    def __init__(self, event, rng=None):
        self.event = event
        self.rng = rng or random.SystemRandom()
        self.boxes = {}

    def box(self, pack_number):
        event, config = self.event, self.event.config
        if event.kind == 'set':
            code = config['sets'][(pack_number - 1) % len(config['sets'])]
            if code not in self.boxes:
                self.boxes[code] = SetBox(code)
            return self.boxes[code]
        if 'mixed' not in self.boxes:
            tables = event.seats * event.packs
            mix = config.get('mix') or 'normal'
            most, flat = MANY if mix in ('normal', 'uncommon') else ALL_RARITIES, mix == 'flat'
            query = pool_of(event.kind, config)
            if event.kind == 'tribal':
                self.boxes['mixed'] = TribalBox(*tribal_rows(config['tribes'], self.rng, config), tables, mix)
            elif event.kind == 'chaos':
                self.boxes['mixed'] = ChaosBox(chaos_codes(config), self.rng)
            else:
                if event.kind == 'year':
                    rows = read_mixed(sampled(query, self.rng, most), first=True, flat=flat)
                elif event.kind in ('general', 'colors'):
                    rows = read_mixed(sampled(query, self.rng, most), flat=flat)
                elif event.kind == 'theme':
                    rows = theme_rows(query, config['theme'], self.rng, most, flat)
                elif event.kind == 'pauper':
                    rows = read_mixed(sampled(query, self.rng, MANY), flat=True)
                elif event.kind == 'cube':
                    rows = cube_rows() if config.get('cube', cubes.GROUP) == cubes.GROUP else cubes.rows(cubes.ids_of(event))
                else:
                    raise NotReady('Tipo de draft desconhecido.')
                if len(rows) < PACK * 3:
                    raise NotReady('O catálogo do draft ainda está sendo montado. Tente de novo em um minuto.')
                self.boxes['mixed'] = CubeBox(rows, tables) if event.kind == 'cube' else (
                    ThemeBox if event.kind == 'theme' else MixBox)(rows, tables, 'normal' if event.kind == 'pauper' else mix)
        return self.boxes['mixed']

    def open(self, pack_number):
        rows = self.box(pack_number).open(self.rng)
        cards = Card.objects.in_bulk([row.id for row in rows])
        return [cards[row.id] for row in rows if row.id in cards]


def cube_pool(event):
    """As fichas do cubo deste draft."""
    if event.config.get('cube', cubes.GROUP) == cubes.GROUP:
        return group_cube()
    return DraftCard.objects.filter(usable=True, oracle_id__in=Card.objects.filter(pk__in=set(cubes.ids_of(event))).values('oracle_id'))


def golden_pack(event, pack_number, rng):
    """Pacote dourado: quinze raras ou miticas diferentes, do mesmo assunto do draft quando ele tem o bastante. [] se nao der."""
    kind, config = event.kind, {key: value for key, value in event.config.items() if key != 'mix'}
    if kind == 'set':
        rows = [row for row in read_set(config['sets'][(pack_number - 1) % len(config['sets'])]) if row.rarity in (RARE, MYTHIC)]
        if len(rows) >= PACK:
            rares = [row for row in rows if row.rarity == RARE]
            mythics = rng.sample([row for row in rows if row.rarity == MYTHIC], min(2, len(rows) - len(rares)))
            chosen = mythics + balanced(rares, PACK - len(mythics), rng)
            chosen += rng.sample([row for row in rows if row not in chosen], PACK - len(chosen))
            return _cards(sorted(chosen, key=lambda row: row.rarity != MYTHIC))
        query = DraftCard.objects.filter(usable=True, score__gte=FLOOR)            # colecao pequena: raras de qualquer uma
    elif kind == 'tribal':
        about = Q()
        for name in config['tribes']:
            about |= Q(tribes__contains=f'|{name}|') | Q(cares__contains=f'|{name}|')
        query = narrowed(DraftCard.objects.filter(usable=True, score__gte=FLOOR), config).filter(about)
    elif kind == 'cube':
        query = cube_pool(event)
    elif kind in ('pauper', 'chaos'):         # so comuns: o dourado e justamente o que nao caberia ali
        query = narrowed(DraftCard.objects.filter(usable=True, score__gte=FLOOR + 4), config)
    else:
        query = pool_of(kind, config)
        if kind == 'theme' and query.filter(themes.query(config['theme']), rarity__in=(RARE, MYTHIC)).count() >= PACK * 3:
            query = query.filter(themes.query(config['theme']))
    shown = {} if kind == 'year' else {'card__rarity__in': (RARE, MYTHIC)}      # rara tambem na versao que aparece no pacote
    query = query.filter(rarity__in=(RARE, MYTHIC), **shown)
    if query.count() < PACK * 2:
        query = DraftCard.objects.filter(usable=True, score__gte=FLOOR + 4, rarity__in=(RARE, MYTHIC), card__rarity__in=(RARE, MYTHIC))
    rows = read_mixed(sampled(query, rng, ALL_RARITIES), first=kind == 'year')
    pack = MixBox(rows, 1, 'rares').open(rng) if len(rows) >= PACK else []
    return _cards(pack) if len(pack) == PACK else []


def _cards(rows):
    cards = Card.objects.in_bulk([row.id for row in rows])
    return [cards[row.id] for row in rows if row.id in cards]


def open_booster(event, rng, pack_number=1):
    """Um pacote avulso (sem controle de repeticao na mesa: para uma mesa use Opener)."""
    return Opener(event, rng).open(pack_number)


def available_sets():
    return catalog.payload()['sets']


KINDS = (
    ('set', 'Por coleção', 'Pacotes como os da época. Uma coleção só, ou uma diferente a cada pacote.'),
    ('general', 'Geral', 'Cartas de toda a história do jogo, misturadas.'),
    ('theme', 'Por tema', 'Lendas, voadores, artefatos, cemitério: metade de cada pacote é do tema.'),
    ('tribal', 'Tribal', 'De 2 a 8 tribos: as criaturas delas, as cartas que falam delas e remoção para todo mundo.'),
    ('colors', 'Por cores', 'Só duas ou três cores na mesa. Todo mundo briga pelas mesmas cartas.'),
    ('chaos', 'Caos', 'Cada pacote é de uma coleção sorteada. Ninguém sabe o que vem.'),
    ('pauper', 'Só comuns', 'Só cartas que já saíram como comuns. Barato, simples e disputado.'),
    ('year', 'Por ano', 'Só cartas lançadas no ano (ou nos anos) que você escolher, com a arte da primeira vez.'),
    ('cube', 'Cubo', 'Uma lista fixa de cartas: cubos famosos, o do grupo ou um seu.'),
)
MIN_TRIBES, MAX_TRIBES = 2, 8


def cube_size():
    return len(cube_rows())


def options(player=None):
    """O que a tela de criar draft oferece."""
    data = catalog.payload()
    size = cube_size() if data['years'] else 0
    seats = min(8, size // (PACK * 3))
    kinds = [{'kind': kind, 'label': label, 'hint': hint} for kind, label, hint in KINDS]
    return {'ready': bool(data['sets']), 'kinds': kinds, 'sets': data['sets'], 'years': data['years'], 'tribes': data['tribes'],
            'cube': {'cards': size, 'max_seats': seats if seats >= 2 else 0}, 'cubes': cubes.listed(player), 'themes': themes.listed(),
            'surprises': surprises.listed(), 'chances': list(surprises.CHANCES), 'mixes': [{'key': key, 'label': row[0], 'hint': row[1]} for key, row in MIXES.items()]}


def check_config(kind, config, seats=8, packs=3, event=None):
    """Configuracao conferida e limpa, pronta para gravar. ValueError com texto para o jogador.

    Guarda tambem `label` e `art`, para as listas nao precisarem abrir o catalogo.
    event: o draft que ja existe (ou o que se repete): o cubo dele e a copia guardada, nao o cubo como esta agora.
    """
    if not isinstance(config, dict):
        raise ValueError('Configuração inválida.')
    data = catalog.payload()
    if kind not in {name for name, _, _ in KINDS}:
        raise ValueError('Escolha o tipo de draft.')
    if not data['sets'] and not data['years']:
        raise ValueError('O catálogo do draft ainda está sendo montado. Tente de novo em um minuto.')
    config = {**config, **_filters(kind, config, data)}
    clean = {**(_check_cube(config, data, seats, packs, event) if kind == 'cube' else _CHECKS[kind](config, data, seats, packs)), **_rules(config)}
    if kind in FILTERED or kind == 'chaos':
        clean.update({key: config[key] for key in ('from', 'to', 'mix', 'strong') if config.get(key) and key not in clean})
    if kind != 'set':
        clean.setdefault('art', '')
    return clean


def _filters(kind, config, data):
    """Epoca, raridade e forca conferidas. Vazio quando o tipo nao usa ou quando o pedido e "tudo"."""
    out = {'mix': '', 'strong': False}
    if kind in FILTERED:
        mix = config.get('mix') or 'normal'
        if mix not in MIXES:
            raise ValueError('Mistura de raridades desconhecida.')
        out.update(mix='' if mix == 'normal' or kind == 'pauper' else mix, strong=config.get('strong') is True)
    if kind == 'year' or kind not in FILTERED and kind != 'chaos':
        return out
    years = [row['year'] for row in data['years']]
    try:
        first, last = int(config.get('from') or years[0]), int(config.get('to') or years[-1])
    except (TypeError, ValueError, IndexError):
        raise ValueError('Escolha a época de novo.') from None
    first, last = max(years[0], min(first, last)), min(years[-1], max(first, last))
    if first > last:
        raise ValueError('Escolha a época de novo.')
    out.update({'from': 0, 'to': 0} if (first, last) == (years[0], years[-1]) else {'from': first, 'to': last})
    return out


def _rules(config):
    """Regras do evento que valem para qualquer tipo: escolha dupla, pacotes iguais para todos e rodadas do torneio."""
    out = {key: True for key in ('double', 'same', 'commander', 'burn', 'league', 'halves') if config.get(key) is True}
    if config.get('size') in SIZES and not isinstance(config.get('size'), bool):
        out['size'] = config['size']
    if config.get('rounds') in ('one', 'all'):
        out['rounds'] = config['rounds']
    return {**out, **surprises.clean(config)}


def _span(config):
    if not config.get('from'):
        return ''
    return str(config['from']) if config['from'] == config['to'] else f"{config['from']} a {config['to']}"


def _titled(text, config):
    return f'{text}, {_span(config)}' if _span(config) else text


def _enough(query, config, seats, packs, mix=None):
    """Ha carta para a mesa sem repetir demais? A mesma comum pode sair umas quatro vezes, como num pacote de verdade."""
    mix = mix or config.get('mix') or 'normal'
    counts = dict(query.order_by().values_list('rarity').annotate(total=Count('id')))
    tables, creatures = seats * packs, query.filter(role='creature').count()
    if mix == 'flat':
        ok = sum(counts.values()) * 3 >= tables * PACK
    else:
        many = Counter(MIXES[mix][2] or MixBox.slots)
        rares = counts.get(RARE, 0) + counts.get(MYTHIC, 0)
        ok = all(have * 4 >= tables * need for have, need in (
            (counts.get(COMMON, 0), many[COMMON]), (counts.get(UNCOMMON, 0), many[UNCOMMON]), (rares, many[RARE])))
    if not ok or creatures * 3 < tables * WANT_CREATURES:
        raise ValueError('Há poucas cartas com esses filtros para esta mesa. Aumente a época, troque a raridade ou diminua os lugares.')


def _check_general(config, data, seats, packs):
    _enough(pool_of('general', config), config, seats, packs)
    return {'label': _titled('Todas as épocas', config) if not _span(config) else f'Cartas de {_span(config)}'}


def _check_pauper(config, data, seats, packs):
    _enough(pool_of('pauper', config), config, seats, packs, 'flat')
    return {'label': f'Comuns de {_span(config)}' if _span(config) else 'Só cartas comuns'}


def _check_theme(config, data, seats, packs):
    key = config.get('theme')
    if not isinstance(key, str) or key not in themes.THEMES:
        raise ValueError('Escolha o tema.')
    query = pool_of('theme', config)
    _enough(query, config, seats, packs)
    found = query.filter(themes.query(key))
    if found.count() * 3 < seats * packs * ThemeBox.MEMBERS:
        raise ValueError('Esse tema tem poucas cartas com esses filtros. Aumente a época ou troque a raridade.')
    best = found.exclude(card__edhrec_rank=None).order_by('card__edhrec_rank').select_related('card').first()
    return {'theme': key, 'label': _titled(themes.label(key), config), 'art': catalog.art_of(best.card) if best else ''}


COLOR_NAMES = {'W': 'Branco', 'U': 'Azul', 'B': 'Preto', 'R': 'Vermelho', 'G': 'Verde'}


def _check_colors(config, data, seats, packs):
    colors = ordered(''.join(str(item) for item in config['colors']) if isinstance(config.get('colors'), (list, str)) else '')
    if len(colors) not in (2, 3):
        raise ValueError('Escolha duas ou três cores.')
    config = {**config, 'colors': colors}
    _enough(pool_of('colors', config), config, seats, packs)
    names = [COLOR_NAMES[color].lower() for color in colors]
    return {'colors': colors, 'label': _titled(', '.join(names[:-1]) + ' e ' + names[-1], config).capitalize()}


def _check_chaos(config, data, seats, packs):
    if len(chaos_codes(config)) < 4:
        raise ValueError('Há poucas coleções nessa época para o caos. Aumente a faixa de anos.')
    return {'label': f'Coleções de {_span(config)}' if _span(config) else 'Coleções sorteadas'}


def _check_set(config, data, seats, packs):
    codes = config.get('sets')
    codes = [codes] if isinstance(codes, str) else codes
    if not isinstance(codes, (list, tuple)) or not codes:
        raise ValueError('Escolha a coleção.')
    codes = [str(code).lower() for code in codes][:packs]
    known = {row['code']: row for row in data['sets']}
    if not set(codes) <= set(known):
        raise ValueError('Esta coleção não está disponível para draft.')
    if len(set(codes)) == 1:
        codes = codes[:1]
    elif len(codes) != packs:
        raise ValueError('Escolha uma coleção para cada pacote, ou uma só para todos.')
    return {'sets': codes, 'label': ' + '.join(dict.fromkeys(known[code]['name'] for code in codes)), 'art': known[codes[0]]['art']}


def _check_year(config, data, seats, packs):
    years = [row['year'] for row in data['years']]
    try:
        first = int(config.get('from'))
        last = int(config.get('to') or first)
    except (TypeError, ValueError):
        raise ValueError('Escolha o ano.') from None
    if first > last:
        first, last = last, first
    if not years or first < years[0] or last > years[-1]:
        raise ValueError(f'Escolha anos de {years[0]} a {years[-1]}.' if years else 'Escolha o ano.')
    if config.get('mix') or config.get('strong'):
        _enough(pool_of('year', {**config, 'from': first, 'to': last}), config, seats, packs)
    query = year_query(first, last).filter(score__gte=26)
    counts = dict(query.order_by().values_list('rarity').annotate(total=Count('id')))
    creatures = query.filter(role='creature').count()
    # cada comum pode sair ate umas quatro vezes na mesa, como num pacote de verdade
    if counts.get(COMMON, 0) * 4 < seats * packs * 10 or counts.get(UNCOMMON, 0) < 20 or counts.get(RARE, 0) < 20 or creatures < 70:
        raise ValueError('Há poucas cartas nesse período para esta mesa. Aumente a faixa de anos ou diminua os lugares.')
    best = query.exclude(card__edhrec_rank=None).order_by('card__edhrec_rank').select_related('first', 'card').first()
    art = catalog.art_of(best.first or best.card) if best else ''
    return {'from': first, 'to': last, 'label': str(first) if first == last else f'{first} a {last}', 'art': art}


def _check_tribal(config, data, seats, packs):
    known = {row['key']: row for row in data['tribes']}
    names = config.get('tribes')
    if not names and config.get('random'):
        try:
            count = int(config['random'])
        except (TypeError, ValueError):
            count = 0
        if not MIN_TRIBES <= count <= MAX_TRIBES:
            raise ValueError(f'Escolha de {MIN_TRIBES} a {MAX_TRIBES} tribos.')
        names = random_tribes(count, data['tribes'])
    if not isinstance(names, (list, tuple)):
        raise ValueError('Escolha as tribos.')
    names = list(dict.fromkeys(str(name) for name in names))
    if not set(names) <= set(known):
        raise ValueError('Uma dessas tribos não tem gente suficiente para um draft.')
    if not MIN_TRIBES <= len(names) <= MAX_TRIBES:
        raise ValueError(f'Escolha de {MIN_TRIBES} a {MAX_TRIBES} tribos.')
    colors = set(''.join(known[name]['colors'] for name in names))
    if len(colors) < 2 or (seats > 4 and len(colors) < 3):
        raise ValueError('Essas tribos são quase todas da mesma cor e todo mundo disputaria as mesmas cartas. Escolha uma de outra cor.')
    if sum(known[name]['cards'] for name in names) * 3 < seats * packs * TribalBox.MEMBERS:
        raise ValueError('Essas tribos são pequenas para tanta gente. Escolha mais uma tribo ou diminua os lugares.')
    if config.get('from') or config.get('mix') or config.get('strong'):
        _check_members(names, known, config, seats, packs)
    labels = [known[name]['label'] for name in names]
    return {'tribes': names, 'label': _titled(' e '.join([', '.join(labels[:-1]), labels[-1]]), config), 'art': known[names[0]]['art']}


def _check_members(names, known, config, seats, packs):
    """Com epoca ou raridade escolhida, cada tribo ainda tem gente?"""
    total = 0
    for name in names:
        have = sum(set(own) <= set(known[name]['colors']) for own in narrowed(DraftCard.objects.filter(
            usable=True, role='creature', tribes__contains=f'|{name}|'), config).values_list('colors', flat=True))
        if have < 12:
            raise ValueError(f"{known[name]['label']}: só {have} {'criatura' if have == 1 else 'criaturas'} com esses filtros. Aumente a época, troque a raridade ou a tribo.")
        total += have
    if total * 4 < seats * packs * TribalBox.MEMBERS:
        raise ValueError('Essas tribos têm pouca gente com esses filtros. Aumente a época, escolha mais uma tribo ou diminua os lugares.')


def random_tribes(count, tribes, rng=None):
    """Sorteia tribos que, juntas, espalhem bem as cores."""
    rng = rng or random.SystemRandom()
    best = None
    for _ in range(60):
        names = rng.sample(tribes, min(count, len(tribes)))
        spread = Counter(color for row in names for color in row['colors'])
        value = len(spread) * 3 - (max(spread.values()) - min(spread.values()) if len(spread) == 5 else 4)
        if best is None or value > best[0]:
            best = (value, names)
    return [row['key'] for row in best[1]]


def _check_cube(config, data, seats, packs, event=None):
    key = str(config.get('cube') or cubes.GROUP)
    if key != cubes.GROUP:
        held = cubes.copy_of(event)
        made = {'name': held.name, 'ids': held.cards, 'art': config.get('art') or ''} if held else cubes.find(key)
        if made is None:
            raise ValueError('Esse cubo não existe mais. Escolha outro.')
        size = len(made['ids'])
        if size < (1 if config.get('same') else seats) * packs * PACK:      # espelho: uma pilha so, igual para todos
            fits = size // (packs * PACK)
            raise ValueError(f"{made['name']} tem {size} cartas. " + (
                f'Com {packs} pacotes por pessoa, dá para {fits} lugares.' if fits >= 2 else f'Com {packs} pacotes por pessoa, não dá nem para dois.'))
        return {'cube': key, 'cards': size, 'label': f"{made['name']}, {size} cartas", 'art': made['art']}
    size = cube_size()
    if size < seats * packs * PACK:
        fits = size // (packs * PACK)
        raise ValueError(f'Os decks do grupo somam {size} cartas diferentes para o cubo. '
                         + (f'Com {packs} pacotes, isso dá para {fits} lugares.' if fits >= 2 else 'Ainda é pouco para um draft.'))
    return {'cube': key, 'cards': size, 'label': f'Cubo do grupo, {size} cartas'}


_CHECKS = {
    'set': _check_set, 'year': _check_year, 'tribal': _check_tribal, 'cube': _check_cube,
    'general': _check_general, 'pauper': _check_pauper, 'theme': _check_theme, 'colors': _check_colors, 'chaos': _check_chaos,
}


def config_label(kind, config):
    return config.get('label') or ''


def config_extras(kind, config):
    """O que muda no pacote, em frases curtas para a sala."""
    out = [MIXES[config['mix']][0]] if config.get('mix') in MIXES else []
    return out + (['Só cartas fortes'] if config.get('strong') else []) + ([f"Pacotes de {config['size']} cartas"] if config.get('size') else [])


def config_art(kind, config):
    return config.get('art') or ''
