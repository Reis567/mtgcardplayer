"""Cartas relacionadas a uma carta, para a pagina de detalhe.

Usa o indice de sinergia (cards/synergy.py) como biblioteca:

- comandante: as cartas que melhor casam com ele dentro da identidade de cor,
  no geral ("Mais usadas") e separadas por tipo;
- carta comum: as cartas que jogam junto com ela (mesmos estilos, mesma tribo,
  mesma funcao no deck) e os comandantes que pedem esse tipo de carta.

"Mais usadas" e a popularidade da carta no Commander (posicao no EDHREC, quanto
menor mais usada) combinada com a sinergia. Nao existe dado de uso por
comandante, entao nada aqui promete "aparece em X% dos decks".
"""
import threading
import time
from urllib.parse import quote

from . import commanders
from . import synergy as S
from .commander_archetypes import ARCHETYPES, BY_ID
from .models import Card

# Abas da secao, na ordem em que aparecem
TABS = [
    ('top', 'Mais usadas', 'ranking'),
    ('creature', 'Criaturas', 'sword'),
    ('instant', 'Instantâneas', 'lightning'),
    ('sorcery', 'Feitiços', 'flame'),
    ('artifact', 'Artefatos', 'gear'),
    ('enchantment', 'Encantamentos', 'sparkle'),
    ('planeswalker', 'Planeswalkers', 'shield-star'),
    ('land', 'Terrenos', 'mountains'),
]
TOP_SIZE = 24
TAB_SIZE = 24
COMMANDER_SIZE = 12

ROLE_ICONS = {
    'Ramp': 'leaf', 'Compra': 'book-open', 'Remoção': 'crosshair', 'Limpeza de mesa': 'fire',
    'Proteção': 'shield', 'Anulação': 'prohibit', 'Tutor': 'magnifying-glass', 'Recursão': 'arrows-clockwise',
    'Terreno': 'mountains',
}
_THEME_ICONS = {a['name']: a['icon'] for a in ARCHETYPES}

# Estilos que quase toda carta "tem" e por isso nao dizem com quem ela joga
GENERIC_THEMES = S.SOFT_THEMES | {'ramp', 'draw', 'colorless', 'multicolor', 'legends', 'creaturespells'}
# Em terreno, estes estilos so dizem "isto gera mana"
LAND_NOISE = {'ramp', 'colorless', 'multicolor', 'commandzone'}
_LAND_NOISE_NAMES = {BY_ID[theme]['name'] for theme in LAND_NOISE if theme in BY_ID}
# Estilo que o proprio tipo da carta entrega, mesmo sem texto que fale dele
TYPE_THEMES = [
    (S.F_EQUIPMENT, 'equipment'), (S.F_AURA, 'auras'), (S.F_VEHICLE, 'vehicles'),
    (S.F_SAGA, 'sagas'), (S.F_PLANESWALKER, 'superfriends'),
]
# Estilos "genericos" para um comandante; entre cartas comuns, dobrador joga com dobrador
CARD_SOFT_THEMES = S.SOFT_THEMES - {'doublers'}
INTERACTION_ROLES = S.ROLE_REMOVAL | S.ROLE_WIPE | S.ROLE_PROTECTION | S.ROLE_COUNTER
ROLE_WEIGHT = 0.8
MAX_THEMES = 3

_cache = {}
_cache_lock = threading.Lock()
CACHE_SECONDS = 15 * 60
CACHE_SIZE = 96


# --------------------------------------------------------------------- comuns

def _front(name):
    return (name or '').split(' // ')[0].strip()


def _chip(label):
    if label in ROLE_ICONS:
        icon = ROLE_ICONS[label]
    elif label in _THEME_ICONS:
        icon = _THEME_ICONS[label]
    elif label.startswith(('Tribo', 'Ajuda', 'Suporte tribal')):
        icon = 'paw-print'
    else:
        icon = 'sparkle'
    return {'t': label, 'i': icon}


# Funcao que repete um estilo ja mostrado na mesma carta ("Compra de cartas" + "Compra")
_ROLE_THEME = {'ramp': 'ramp', 'draw': 'draw', 'tutor': 'tutors', 'recursion': 'graveyard'}


def _role_labels(roles, flags, only=None, have=()):
    labels = []
    chosen = roles if only is None else roles & only
    for role in S.role_names(chosen, flags):
        label = S.ROLE_LABELS.get(role)
        if role == 'protection' and chosen & S.ROLE_COUNTER and not chosen & S.ROLE_PROTECTION:
            label = 'Anulação'
        if not label or role == 'land' or label in labels or label in have:
            continue
        twin = BY_ID.get('counterspells' if label == 'Anulação' else _ROLE_THEME.get(role))
        if twin and twin['name'] in have:
            continue
        labels.append(label)
    return labels


def _payloads(items):
    """[(record, [motivos])] -> dicionarios para o navegador, na mesma ordem."""
    ids = [record[S.R_ID] for record, _ in items]
    rows = {row['id']: row for row in Card.objects.filter(id__in=ids).values(
        'id', 'mana_cost', 'type_line', 'image_normal')}
    cards = []
    for record, why in items:
        row = rows.get(record[S.R_ID])
        if not row:
            continue  # saiu do catalogo depois que o indice foi montado
        cards.append({
            'id': record[S.R_ID],
            'name': record[S.R_NAME],
            'img': row['image_normal'] or '',
            'mc': row['mana_cost'] or '',
            'tl': (row['type_line'] or '').split(' // ')[0],
            'rank': record[S.R_RANK] or None,
            'gc': bool(record[S.R_FLAGS] & S.F_GAME_CHANGER),
            'why': [_chip(label) for label in why[:3]],
        })
    return cards


def _usage(pop):
    """Peso da popularidade: aqui ela manda mais que no construtor, a secao e de "mais usadas"."""
    return 0.1 + 0.9 * pop ** 0.85


def _spread(scored, step):
    """Rendimento decrescente por motivo principal, para a lista nao virar uma coisa so.

    scored: [(valor, record, [motivos])] -> mesma lista reordenada.
    """
    scored.sort(key=lambda item: (-item[0], item[1][S.R_NAME]))
    seen = {}
    spread = []
    for value, record, why in scored:
        key = why[0] if why else ''
        position = seen.get(key, 0)
        seen[key] = position + 1
        spread.append((value / (1 + step * position), record, why))
    spread.sort(key=lambda item: (-item[0], item[1][S.R_NAME]))
    return spread


def _groups(scored, lands=None, top=None):
    """Monta as abas a partir de [(valor, record, [motivos])] (scored vem sem terrenos).

    top: lista ja pronta para "Mais usadas"; sem ela, saem as melhores de scored.
    """
    by_type = {}
    for item in scored:
        by_type.setdefault(S.type_group(item[1][S.R_FLAGS]), []).append(item)
    if lands:
        by_type['land'] = lands
    if top is None:
        top = _spread([item for item in scored if item[2]], 0.05)

    groups = []
    for tab_id, name, icon in TABS:
        if tab_id == 'top':
            chosen = top[:TOP_SIZE]
        else:
            chosen = sorted(by_type.get(tab_id, []), key=lambda item: (-item[0], item[1][S.R_NAME]))[:TAB_SIZE]
        cards = _payloads([(record, why) for _, record, why in chosen])
        if cards:
            groups.append({'id': tab_id, 'name': name, 'icon': icon, 'cards': cards})
    return groups


# ----------------------------------------------------------------- comandante

def _for_commander(index, entry):
    themes = S.commander_themes(entry)
    active = [theme['id'] for theme in themes if theme['on']]
    scorer = S.Scorer(index, entry, active)

    scored = []
    for record, strength, why, pop in scorer.pool():
        flags = record[S.R_FLAGS]
        if flags & S.F_LAND:
            continue
        reasons = list(why) if strength >= S.SYNERGY_MIN else []
        value = min(strength, 1.4) * _usage(pop) if reasons else 0.0
        has_role = bool(record[S.R_ROLES])
        # Carta boa em qualquer deck da cor: entra pela popularidade
        value += pop * pop * (0.5 if has_role else 0.22)
        reasons += _role_labels(record[S.R_ROLES], flags, have=reasons)
        scored.append((value, record, reasons))

    lands = []
    for record, strength, why, value in S.ranked(scorer, 'land')[:TAB_SIZE]:
        reasons = list(why) if strength >= S.SYNERGY_MIN else []
        lands.append((value, record, reasons))

    name = _front(entry['name'])
    shown = [theme for theme in themes if theme['on']]
    if shown:
        lead = 'Cartas que fazem o que %s pede, dentro da identidade de cor.' % name
    else:
        lead = 'As cartas mais usadas no Commander que cabem na identidade de cor de %s.' % name
    return {
        'state': 'ready',
        'mode': 'commander',
        'lead': lead,
        'themes': [{'t': theme['name'], 'i': theme['icon']} for theme in shown],
        'builder_url': '/decks/builder/?commander=' + quote(entry['name']),
        'groups': _groups(scored, lands),
        'commanders': [],
    }


# ---------------------------------------------------------------- carta comum

_support = {'built': None, 'counts': {}}


def _tribe_support(index):
    """Quantas cartas do indice recompensam cada tribo (refeito quando o indice muda)."""
    if _support['built'] != index.get('built') or not _support['counts']:
        counts = {}
        for record in index['cards']:
            for tribe in record[S.R_MENTIONS]:
                counts[tribe] = counts.get(tribe, 0) + 1
        _support['counts'] = counts
        _support['built'] = index.get('built')
    return _support['counts']


def _profile(index, record):
    """O que a carta faz: estilos (com pontos), tribos e funcoes."""
    flags = record[S.R_FLAGS]
    is_land = bool(flags & S.F_LAND)
    tags = record[S.R_TAGS]
    interaction = bool(flags & (S.F_INSTANT | S.F_SORCERY) and record[S.R_ROLES] & INTERACTION_ROLES)
    points = {}
    for position in range(0, len(tags), 2):
        theme = ARCHETYPES[tags[position]]['id']
        if theme == 'tribal':
            continue
        value = tags[position + 1]
        if is_land and (theme in LAND_NOISE or value < 3):
            continue  # em terreno, estilo fraco e quase sempre so "paga vida" ou "gera mana"
        if interaction and value < 4:
            continue  # resposta pontual se liga as outras pela funcao, nao por um efeito lateral
        points[theme] = value
    for bit, theme in TYPE_THEMES:
        if flags & bit and theme in BY_ID:
            points[theme] = max(points.get(theme, 0), 3)

    # Fica o que a carta faz de mais forte; estilo generico so entra se nao houver mais nada
    specific = {theme: value for theme, value in points.items() if theme not in CARD_SOFT_THEMES}
    if not specific and not record[S.R_ROLES] and not record[S.R_MENTIONS]:
        specific = points
    themes = {}
    if specific:
        best = max(specific.values())
        for theme, value in sorted(specific.items(), key=lambda item: (-item[1], item[0])):
            if len(themes) < MAX_THEMES and value >= max(2, best * 0.5):
                themes[theme] = value

    tribes = list(record[S.R_MENTIONS])
    tribe_points = 6
    own_types = [t for t in record[S.R_TYPES]] if flags & S.F_CREATURE else []
    if not tribes and own_types and len(themes) <= 1:
        # Criatura sem texto tribal: vale a tribo dela que mais tem apoio no formato
        support = _tribe_support(index)
        best_tribe = max(own_types, key=lambda tribe: support.get(tribe, 0))
        if support.get(best_tribe, 0) >= 4:
            tribes = [best_tribe]
            tribe_points = 2 if themes else 4
    generic_tribal = any(ARCHETYPES[tags[p]]['id'] == 'tribal' for p in range(0, len(tags), 2))
    if tribes or generic_tribal:
        themes['tribal'] = tribe_points

    return {
        'themes': themes,
        'tribes': tribes,
        'own_types': own_types,
        'roles': record[S.R_ROLES],
        'is_land': is_land,
    }


def _color_factor(own_mask, mask, same_bonus=1.0):
    if own_mask and mask == own_mask:
        return same_bonus
    if not own_mask or not mask or not mask & ~own_mask:
        return 1.0  # cabe em qualquer deck em que a carta entra
    if mask & own_mask:
        return 0.8
    return 0.6


def _matching_commanders(card_name, own_mask, profile):
    """Comandantes que pedem este tipo de carta: [{id, name, img, identity, ..., why}]."""
    themes = {theme: points for theme, points in profile['themes'].items() if theme != 'tribal'}
    specific = [theme for theme in themes if theme not in GENERIC_THEMES]
    card_tribes = set(profile['tribes']) | set(profile['own_types'])
    if not specific and not card_tribes:
        return []

    own = {color for color, bit in S.COLOR_BITS.items() if own_mask & bit}
    skip = _front(card_name).lower()
    found = []
    for entry in commanders.get_index()['entries']:
        if entry.get('legal') not in (None, '', 'legal'):
            continue
        if not own <= set(entry['identity']):
            continue
        if _front(entry['name']).lower() == skip:
            continue
        parts = []
        scores = entry['scores']
        matched_specific = False
        for theme, points in themes.items():
            theirs = scores.get(theme)
            if not theirs:
                continue
            weight = 0.55 + 0.45 * min(points, 6) / 6
            match = 0.5 + 0.5 * min(theirs, 6) / 6
            if theme in GENERIC_THEMES:
                match *= 0.5
            else:
                matched_specific = True
            parts.append((weight * match, BY_ID[theme]['name']))
        shared = card_tribes & set(entry['tribes'])
        if shared:
            tribe = sorted(shared)[0]
            parts.append((1.15, 'Tribo: %s' % tribe.title()))
            matched_specific = True
        if not matched_specific:
            continue
        parts.sort(key=lambda part: -part[0])
        strength = parts[0][0] + sum(0.4 * part[0] for part in parts[1:3])
        if strength < 0.6:
            continue
        pop = S.popularity(entry.get('rank'))
        found.append((strength * _usage(pop), entry, [label for _, label in parts[:3]]))

    found.sort(key=lambda item: (-item[0], item[1]['name']))
    return [{
        'id': entry['id'],
        'name': entry['name'],
        'img': entry.get('image') or '',
        'identity': entry['identity'],
        'color_name': entry.get('color_name') or '',
        'position': entry.get('position') or None,
        'why': [_chip(label) for label in why],
        'builder_url': '/decks/builder/?commander=' + quote(entry['name']),
    } for _, entry, why in found[:COMMANDER_SIZE]]


def _for_card(index, record):
    profile = _profile(index, record)
    themes = profile['themes']
    roles = profile['roles']
    is_land = profile['is_land']
    own_mask = record[S.R_MASK]

    pseudo = {
        'name': record[S.R_NAME],
        'identity': 'WUBRG',
        'scores': themes,
        'tribes': profile['tribes'],
        'cmc': record[S.R_CMC],
    }
    scorer = S.Scorer(index, pseudo, list(themes))

    scored = []
    lands = []
    for other in index['cards']:
        flags = other[S.R_FLAGS]
        if flags & S.F_BASIC or not scorer.allowed(other):
            continue
        strength, why = scorer.synergy(other)
        reasons = list(why) if strength >= S.SYNERGY_MIN else []
        total = strength if reasons else 0.0
        other_land = bool(flags & S.F_LAND)
        if other_land and not is_land:
            reasons = [label for label in reasons if label not in _LAND_NOISE_NAMES]
            if not reasons:
                continue  # terreno que so "gera mana" nao e parceiro de carta nenhuma
        if is_land and other_land:
            total += ROLE_WEIGHT
            reasons.append('Terreno')
        elif roles & other[S.R_ROLES] and not other_land and not is_land:
            total += ROLE_WEIGHT
            reasons += _role_labels(other[S.R_ROLES], flags, only=roles, have=reasons)
        if total < S.SYNERGY_MIN:
            continue
        pop = S.popularity(other[S.R_RANK])
        same = 1.3 if is_land and other_land else 1.0  # terreno das mesmas cores vem primeiro
        value = min(total, 1.6) * _usage(pop) * _color_factor(own_mask, other[S.R_MASK], same)
        if other_land:
            lands.append((value, other, reasons))
        else:
            scored.append((value, other, reasons))

    lands.sort(key=lambda item: (-item[0], item[1][S.R_NAME]))
    if is_land:
        # Para um terreno, os outros terrenos sao o assunto principal
        groups = _groups(scored, top=lands)
    else:
        groups = _groups(scored, lands)

    shown = []
    for theme in themes:
        if theme == 'tribal':
            for tribe in profile['tribes']:
                shown.append({'t': 'Tribo: %s' % tribe.title(), 'i': 'paw-print'})
            if not profile['tribes']:
                shown.append({'t': 'Suporte tribal', 'i': 'paw-print'})
        else:
            shown.append({'t': BY_ID[theme]['name'], 'i': BY_ID[theme]['icon']})
    if is_land:
        shown.append({'t': 'Terreno', 'i': 'mountains'})
    else:
        for label in _role_labels(roles, record[S.R_FLAGS], have=[chip['t'] for chip in shown]):
            shown.append(_chip(label))

    match_commanders = _matching_commanders(record[S.R_NAME], own_mask, profile)

    name = _front(record[S.R_NAME])
    if not groups and not match_commanders:
        return _same_kind(index, record)
    if is_land:
        lead = 'Os terrenos mais usados no Commander que entram nos mesmos decks de %s.' % name
    else:
        lead = 'Cartas que jogam junto com %s: mesmo estilo, mesma tribo ou mesma função no deck.' % name
    return {
        'state': 'ready',
        'mode': 'card',
        'lead': lead,
        'themes': shown,
        'builder_url': '',
        'groups': groups,
        'commanders': match_commanders,
    }


def _same_kind(index, record):
    """Carta sem estilo, tribo nem funcao: as mais usadas do mesmo tipo e das mesmas cores."""
    own_mask = record[S.R_MASK]
    group = S.type_group(record[S.R_FLAGS])
    name = _front(record[S.R_NAME]).lower()
    chosen = []
    for other in index['cards']:  # ja vem da mais usada para a menos usada
        flags = other[S.R_FLAGS]
        if other[S.R_MASK] != own_mask or flags & S.F_BASIC or S.type_group(flags) != group:
            continue
        if _front(other[S.R_NAME]).lower() == name:
            continue
        chosen.append((other, _role_labels(other[S.R_ROLES], flags)))
        if len(chosen) >= TOP_SIZE:
            break
    cards = _payloads(chosen)
    if not cards:
        return {
            'state': 'empty',
            'message': 'Esta carta não tem um estilo de jogo, uma tribo ou uma função de deck que dê para '
                       'ligar a outras cartas.',
        }
    return {
        'state': 'ready',
        'mode': 'card',
        'lead': 'Esta carta não tem um estilo de jogo marcado. Estas são as mais usadas do mesmo tipo e '
                'das mesmas cores.',
        'themes': [],
        'builder_url': '',
        'groups': [{'id': 'top', 'name': TABS[0][1], 'icon': TABS[0][2], 'cards': cards}],
        'commanders': [],
    }


# ------------------------------------------------------------------- entrada

def _build(card):
    index = S.get_index()
    if index is None:
        return {
            'state': 'preparing',
            'message': 'As recomendações estão sendo preparadas. Isso leva um ou dois minutos na primeira vez.',
        }

    name = _front(card.name)
    commander_index = commanders.get_index()
    entry = commander_index['by_id'].get(card.id) or commander_index['by_name'].get(card.name.lower()) \
        or commander_index['by_name'].get(name.lower())
    if entry:
        result = _for_commander(index, entry)
    else:
        found = S.lookup(index, [card.name])
        record = found.get(card.name.lower()) or found.get(name.lower())
        if record is None:
            return {
                'state': 'empty',
                'message': 'Esta carta fica fora das recomendações: não é válida no Commander ou só existe '
                           'em versão digital.',
            }
        result = _for_card(index, record)

    result['ranked'] = bool(index.get('has_rank'))
    if result['state'] == 'ready' and not result['groups'] and not result['commanders']:
        return {'state': 'empty', 'message': 'Não achei cartas que combinem com esta.'}
    return result


def related(card):
    """Dados da secao "Cartas relacionadas" de uma carta (dicionario pronto para virar JSON)."""
    key = card.name.lower()
    now = time.time()
    with _cache_lock:
        hit = _cache.get(key)
        if hit and now - hit[0] < CACHE_SECONDS:
            return hit[1]
    result = _build(card)
    if result['state'] != 'preparing':
        with _cache_lock:
            if len(_cache) >= CACHE_SIZE:
                for old in sorted(_cache, key=lambda k: _cache[k][0])[:CACHE_SIZE // 4]:
                    del _cache[old]
            _cache[key] = (now, result)
    return result
