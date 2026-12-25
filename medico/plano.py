"""MEDICO: o plano do deck. Que temas a lista sustenta, o que fica de fora, quanto ela depende do
comandante e qual a forca dela pelos criterios oficiais e ao lado dos outros decks do grupo.
"""
import time
from collections import Counter
from statistics import median

from cards import played
from cards import synergy as S
from cards.commander_archetypes import BY_ID

from cards import leitura

from . import contas
from .exames import BAD, GOOD, INFO, WARN, decimal, join, pct, plural, problem

TYPES = (('creature', 'Criaturas'), ('instant', 'Instantâneas'), ('sorcery', 'Feitiços'), ('artifact', 'Artefatos'),
         ('enchantment', 'Encantamentos'), ('planeswalker', 'Planeswalkers'))
THEME_MIN = 6               # menos cartas que isso nao sustentam um tema
JOINED, JOINED_GAIN = 0.42, 0.05
ONLY_HERE = 0.20            # sinergia do EDHREC: usada com este comandante bem mais do que nas mesmas cores


def themes_of(lista):
    """Temas com cartas o bastante, do maior para o menor: [{'name', 'cards', 'leader'}]."""
    groups, tribes, payoffs = {}, {}, Counter()
    for item in lista.spells:
        if item.record is None:
            continue
        profile = lista.profile(item.record)
        for theme in profile['all_themes']:
            groups.setdefault(theme, []).append(item)
        for tribe in profile['types']:
            tribes.setdefault(tribe, []).append(item)
        for tribe in profile['tribes']:
            payoffs[tribe] += 1
    plan = lista.plan.merged if lista.plan else {'scores': {}, 'tribes': []}
    wanted = {theme for theme, points in plan['scores'].items() if points >= 2}
    rows = [{'id': theme, 'name': BY_ID[theme]['name'], 'desc': BY_ID[theme]['desc'], 'cards': cards, 'leader': theme in wanted}
            for theme, cards in groups.items() if theme in BY_ID and theme != 'tribal']
    for tribe, cards in tribes.items():
        # Muito humano por acaso nao e tribo: precisa do comandante ou de quem recompense
        if tribe in S._NOT_TRIBES or not (tribe in plan['tribes'] or payoffs[tribe] >= 3):
            continue
        rows.append({'id': 'tribo-' + tribe, 'name': 'Tribo: ' + tribe.title(), 'desc': f'{payoffs[tribe]} cartas recompensam o tipo.',
                     'cards': cards, 'leader': tribe in plan['tribes']})
    for row in rows:
        row['count'] = sum(item.qty for item in row['cards'])
        row['cards'].sort(key=lambda item: (item.cmc, item.short))
    rows = [row for row in rows if row['count'] >= THEME_MIN]
    rows.sort(key=lambda row: (-row['count'] - (6 if row['leader'] else 0), row['name']))
    return rows


def is_joined(item):
    return item.strength >= JOINED or (item.gain or 0) >= JOINED_GAIN


def composition(lista):
    """Tipos de carta ao lado da media dos decks do comandante: [{'name', 'mine', 'usual', 'gap'}]."""
    types = (lista.plan.data.get('types') or {}) if lista.trusted else {}
    rows = []
    for key, name in TYPES:
        mine = sum(item.qty for item in lista.spells if key == S.type_group(item.record[S.R_FLAGS] if item.record is not None else 0))
        usual = types.get(key)
        if mine or usual:
            anyway = sum(item.qty for item in lista.spells if key.title() in item.type_line)
            rows.append({'id': key, 'name': name, 'mine': mine, 'any': anyway, 'usual': usual, 'gap': mine - usual if usual is not None else 0})
    return rows


def exam_plan(lista):
    """Quantas cartas conversam com o comandante, as que nao fazem nem isso nem uma funcao, e o que sobra sem ele."""
    if not lista.plan:
        return None
    joined = [item for item in lista.spells if is_joined(item)]
    themes = themes_of(lista)
    lead = {item.key for row in themes[:3] for item in row['cards']}
    loose = [item for item in lista.spells if not is_joined(item) and not item.roles and (item.use or 0) < 0.05]
    loose.sort(key=lambda item: (item.strength, -item.cmc, item.short))
    outside = [item for item in loose if item.key not in lead]
    spells = sum(item.qty for item in lista.spells)
    share = sum(item.qty for item in joined) / spells if spells else 0
    problems, state = [], GOOD
    kinds = composition(lista)
    if lista.count >= lista.size - 10:
        if share < 0.45:
            state = WARN
            problems.append(problem(
                36 + 60 * (0.45 - share), f'Pouca carta trabalha para {lista.short}', f'{sum(item.qty for item in joined)} de {spells} mágicas casam com o que '
                f'{lista.short} faz ou aparecem mais nos decks desse comandante que nos outros.',
                'Na maior parte das compras, ter o comandante na mesa não muda nada do que você faz.', loose[:8]))
        elif len(outside) >= 12:
            state = WARN
            problems.append(problem(
                28 + len(outside) / 2, f'{len(outside)} cartas fora do plano', 'Sem função (mana, compra, remoção, proteção), sem ligação com o comandante e fora '
                'dos três maiores temas da lista.', 'São compras que não adiantam nem o plano nem a defesa.', outside[:8]))
        # Criatura encantamento conta como criatura na media da fonte; aqui ela tambem serve ao tema
        far = [row for row in kinds if row['usual'] is not None and row['gap'] <= -8 and row['mine'] < row['usual'] * 0.6
               and row['any'] < row['usual'] * 0.75]
        spellish = [row for row in kinds if row['id'] in ('instant', 'sorcery') and row['usual'] is not None]
        lack = sum(row['gap'] for row in spellish)
        if len(spellish) == 2 and lack <= -9:
            mine, usual = (sum(row[key] for row in spellish) for key in ('mine', 'usual'))
            state = WARN
            problems.append(problem(
                40 - lack / 2, 'Faltam mágicas instantâneas e feitiços', f'O seu tem {mine}; os decks de {lista.short} levam perto de {usual}.',
                f'Se {lista.short} rende quando você conjura, ele fica parado em boa parte dos turnos.'))
        elif far:
            row = min(far, key=lambda row: row['gap'])
            state = WARN
            problems.append(problem(
                30 - row['gap'] / 2, f'Poucos {row["name"].lower()}' if row['id'] in ('artifact', 'enchantment', 'planeswalker', 'sorcery') else f'Poucas {row["name"].lower()}',
                f'O seu tem {row["mine"]}; os decks de {lista.short} levam perto de {row["usual"]}.', 'O que o comandante recompensa aparece menos vezes.'))
    return {'id': 'plano', 'name': 'Plano', 'icon': 'path', 'state': state,
            'head': join([f'{row["name"]} ({row["count"]})' for row in themes[:2]]) or 'sem tema claro', 'points': [], 'problems': problems,
            'themes': themes[:4], 'small': [row for row in themes[4:8]], 'joined': sum(item.qty for item in joined), 'spells': spells,
            'share': pct(share), 'loose': outside, 'kinds': kinds, 'known': any(row['usual'] is not None for row in kinds),
            'text': '', 'leader': dependence(lista, joined)}


def dependence(lista, joined):
    """O que acontece com o deck se o comandante for removido."""
    only = [item for item in lista.spells if (item.gain or 0) >= ONLY_HERE]
    only.sort(key=lambda item: (-(item.gain or 0), item.short))
    guards = lista.with_role('protection')
    costs = [leitura.cost_of(card).total for card in lista.leaders] or [0]
    cost = max(costs)
    size = max(lista.count, 40)
    early = [item for item in guards if item.cmc <= 3]
    odds = contas.by_turn(sum(item.qty for item in early), min(cost + 1, 10), 1, size)
    spells = sum(item.qty for item in lista.spells) or 1
    count = sum(item.qty for item in only)
    return {'only': only, 'count': count, 'share': pct(count / spells), 'joined': sum(item.qty for item in joined), 'spells': spells, 'cost': cost,
            'again': cost + 2, 'guards': sorted(guards, key=lambda item: (item.cmc, item.short)), 'odds': pct(odds) if early else 0, 'turn': min(cost + 1, 10),
            'level': 'alta' if count >= spells * 0.4 else 'média' if count >= spells * 0.2 else 'baixa'}


# ---------------------------------------------------------------- forca pelos criterios oficiais
BRACKET_SOURCE = 'https://magic.wizards.com/en/news/announcements/commander-brackets-beta-update-december-14-2026'
BRACKET_DATE = '14/12/2026'
BRACKET_NAMES = {1: 'Exhibition', 2: 'Battlecruiser', 3: 'Clash', 4: 'High-Power', 5: 'Unlimited'}
BRACKET_TURNS = {2: 8, 3: 7, 4: 5}
FAST_MANA = {name.lower() for name in (
    'Ancient Tomb', 'Chrome Mox', "Gaea's Cradle", 'Gemstone Caverns', 'Grim Monolith', "Lion's Eye Diamond", 'Mana Vault', "Mishra's Workshop",
    'Mox Amber', 'Mox Diamond', 'Mox Opal', "Serra's Sanctum")}
GAME_CHANGERS = FAST_MANA | {name.lower() for name in (
    'Drannith Magistrate', 'Enlightened Tutor', 'Farewell', 'Humility', 'Smothering Tithe', "Teferi's Protection", 'Cyclonic Rift', 'Displacer Kitten',
    'Fierce Guardianship', 'Force of Will', 'Gifts Ungiven', 'Intuition', 'Mana Drain', 'Mystical Tutor', 'Narset, Parter of Veils', 'Rhystic Study',
    "Thassa's Oracle", 'Ad Nauseam', "Bolas's Citadel", 'Braids, Cabal Minion', 'Demonic Consultation', 'Demonic Tutor', 'Entomb', 'Griselbrand',
    'Imperial Seal', 'Necropotence', 'Opposition Agent', 'Orcish Bowmasters', 'Tainted Pact', 'Tergrid, God of Fright', 'Vampiric Tutor', 'Gamble',
    "Jeska's Will", 'Underworld Breach', 'Crop Rotation', 'Natural Order', 'Seedborn Muse', 'Survival of the Fittest', 'Sylvan Primordial', 'Worldly Tutor',
    'Aura Shards', 'Grand Arbiter Augustin IV', 'Notion Thief', 'Field of the Dead', 'Glacial Chasm', 'The One Ring', 'The Tabernacle at Pendrell Vale')}


def bracket(names, denial, turns, pairs):
    """(menor bracket em que a lista cabe, [motivos]). names: nomes curtos; as outras: cartas ou combos achados."""
    changers = sorted({name for name in names if name.lower() in GAME_CHANGERS})
    fast = [name for name in changers if name.lower() in FAST_MANA]
    level, why = 2, []
    if denial:
        level = 5
        why.append(('Destrói ou trava terrenos em massa', 'só o bracket 5 permite', denial))
    if len(changers) > 6 or len(fast) > 3:
        level = 5
        why.append((f'{plural(len(changers), "Game Changer", "Game Changers")}' + (f', {len(fast)} de mana rápida' if fast else ''), 'o bracket 4 vai até 6, com 3 de mana rápida', changers))
    elif len(changers) > 3 or fast:
        level = max(level, 4)
        why.append((f'{plural(len(changers), "Game Changer", "Game Changers")}' + (f', {len(fast)} de mana rápida' if fast else ''), 'o bracket 3 vai até 3, sem mana rápida', changers))
    elif changers:
        level = max(level, 3)
        why.append((plural(len(changers), 'Game Changer', 'Game Changers'), 'os brackets 1 e 2 não permitem nenhum', changers))
    if pairs:
        level = max(level, 4)
        why.append((plural(len(pairs), 'combo infinito de duas cartas', 'combos infinitos de duas cartas'), 'abaixo do bracket 4 não se leva de propósito', pairs))
    if len(turns) >= 3:
        level = max(level, 4)
        why.append((f'{len(turns)} cartas de turno extra', 'abaixo do bracket 4 a ideia é não passar de um turno a mais', turns))
    return level, why


_group = {'at': 0, 'rows': {}}


def group_stats():
    """Numeros simples de cada deck de Commander do grupo (sem bots), guardados por cinco minutos."""
    from decks.models import Deck, DeckCard
    now = time.time()
    if now - _group['at'] < 300 and _group['rows']:
        return _group['rows']
    index = S.get_index()
    if index is None:
        return {}
    by_id = {record[S.R_ID]: record for record in index['cards']}
    rows = {}
    decks = {deck.id: deck for deck in Deck.visible().filter(is_valid=True, owner__is_bot=False).select_related('commander')}
    missing = []
    entries = list(DeckCard.objects.filter(deck_id__in=decks).values_list('deck_id', 'card_id', 'card__name', 'card__cmc', 'card__type_line', 'quantity'))
    for _deck, card, name, _cmc, _kind, _quantity in entries:
        if card not in by_id:
            missing.append(name)
    others = S.lookup(index, sorted(set(missing))) if missing else {}
    for deck, card, name, cmc, kind, quantity in entries:
        stats = rows.setdefault(deck, {'spells': 0, 'cost': 0.0, 'reply': 0, 'ramp': 0, 'draw': 0, 'changers': 0, 'names': set()})
        if name.split(' // ')[0].lower() in GAME_CHANGERS:
            stats['changers'] += 1
        stats['names'].add(name)
        if 'land' in (kind or '').split(' // ')[0].lower():
            continue
        stats['spells'] += quantity
        stats['cost'] += (cmc or 0) * quantity
        record = by_id.get(card) or others.get(name.lower()) or others.get(name.lower().split(' // ')[0])
        roles = record[S.R_ROLES] if record is not None else 0
        stats['reply'] += quantity * bool(roles & (S.ROLE_REMOVAL | S.ROLE_WIPE | S.ROLE_COUNTER))
        stats['ramp'] += quantity * bool(roles & S.ROLE_RAMP)
        stats['draw'] += quantity * bool(roles & S.ROLE_DRAW)
    # Copias quase iguais do mesmo deck (teste do medico, versao nova) contam uma vez so
    kept = {}
    for pk, stats in rows.items():
        if stats['spells'] < 40:
            continue
        leader = decks[pk].commander_id
        if any(decks[other].commander_id == leader and len(stats['names'] & kept[other]['names']) > 0.85 * len(stats['names']) for other in kept):
            continue
        kept[pk] = stats
    for stats in rows.values():
        stats['average'] = stats['cost'] / stats['spells'] if stats['spells'] else 0.0
    _group.update(at=now, rows={'all': rows, 'kept': kept})
    return _group['rows']


COMPARED = (('average', 'Custo médio', 2, 'menor é mais rápido'), ('ramp', 'Aceleração', 0, 'cartas'), ('draw', 'Compra', 0, 'cartas'),
            ('reply', 'Interação', 0, 'remoção, limpeza e anulação'), ('changers', 'Game Changers', 0, 'lista oficial'))


def beside_group(lista):
    """Este deck ao lado dos outros do grupo: [{'name', 'mine', 'middle', 'low', 'high'}] e quantos decks."""
    rows = group_stats()
    if not rows:
        return [], 0
    mine = rows['all'].get(lista.deck.id)
    others = [stats for pk, stats in rows['kept'].items() if pk != lista.deck.id and not (
        mine and len(stats['names'] & mine['names']) > 0.85 * len(mine['names']))]
    if mine is None or len(others) < 3:
        return [], len(others)
    found = []
    for key, name, digits, hint in COMPARED:
        values = [stats[key] for stats in others]
        shown = [decimal(value, digits) if digits else str(round(value)) for value in (mine[key], median(values), min(values), max(values))]
        found.append({'id': key, 'name': name, 'hint': hint, 'mine': shown[0], 'middle': shown[1], 'low': shown[2], 'high': shown[3],
                      'above': sum(mine[key] > value for value in values), 'total': len(values)})
    return found, len(others)


def exam_force(lista, combos=()):
    """A forca pelos criterios oficiais dos brackets, e o deck ao lado dos outros do grupo. Sem nota."""
    items = lista.items
    names = [item.short for item in items] + [card.name.split(' // ')[0] for card in lista.leaders]
    denial = [item.short for item in items if leitura.LAND_DENIAL.search(item.whole)]
    turns = [item.short for item in items if leitura.EXTRA_TURN.search(item.whole)]
    pairs = [' + '.join(piece.name for piece in combo.pieces) for combo in combos
             if combo.size == 2 and not combo.templates and any(word in ' '.join(combo.results) for word in ('Infinite', 'Win the game', 'loses the game', 'lose the game'))]
    level, why = bracket(names, denial, turns, pairs)
    rows, total = beside_group(lista)
    return {'id': 'forca', 'name': 'Força', 'icon': 'gauge', 'state': INFO, 'head': f'cabe a partir do bracket {level} ({BRACKET_NAMES[level]})',
            'points': [], 'problems': [], 'text': '', 'level': level, 'label': BRACKET_NAMES[level], 'why': [{'what': what, 'rule': rule, 'cards': cards} for what, rule, cards in why],
            'turns': BRACKET_TURNS.get(level), 'extra': turns if len(turns) < 3 else [], 'source': BRACKET_SOURCE, 'date': BRACKET_DATE,
            'group': rows, 'decks': total, 'changers': len({name for name in names if name.lower() in GAME_CHANGERS})}


# ---------------------------------------------------------------- combos
def near_combos(lista, single, limit=6):
    """Combos a uma carta: a que falta, com quantas pecas ja estao no deck. single: {combo: ComboCard que falta}."""
    from cards import printings
    from combos import data as combo_data

    from .receita import money
    if not single:
        return []
    found = sorted(combo_data.pick(single, limit * 5), key=lambda combo: bool(combo.templates))
    prints = {card.oracle_id: card for card in printings.primaries().filter(oracle_id__in={single[combo.id].oracle_id for combo in found}).only(
        'id', 'oracle_id', 'name', 'image_small', 'image_normal', 'price_usd', 'commander_legal')}
    rows, used = [], set()
    for combo in found:
        card = prints.get(single[combo.id].oracle_id)
        if card is None or card.commander_legal in ('banned', 'not_legal') or card.id in used:
            continue
        used.add(card.id)
        rows.append({'combo': combo, 'card': card, 'have': [piece for piece in combo.pieces if piece.oracle_id != card.oracle_id],
                     'price': money(card.price_usd), 'also': sum(other.oracle_id == card.oracle_id for other in single.values()) - 1})
        if len(rows) >= limit:
            break
    return rows


def percent_of(item):
    return played.percent(item.use) if item.use is not None else None


__all__ = ['exam_plan', 'exam_force', 'near_combos', 'bracket', 'BAD']
