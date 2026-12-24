"""Cartas relacionadas a uma carta, para a pagina de detalhe.

A fonte principal e o uso real em decks de Commander (cards.usage):

- comandante: as cartas mais usadas nos decks DELE, com a porcentagem dos decks
  e o quanto aquilo passa do normal ("+38% sinergia"), no geral e por tipo, e os
  temas mais montados com ele;
- carta comum: as cartas que mais aparecem nos decks que usam ela (a porcentagem
  desses decks e quantas vezes isso passa do esperado) e os comandantes que mais
  usam ela;
- em qualquer carta: primeiro quem divide o comando com ela (cards.pairing) e as
  cartas que o texto dela cita pelo nome.

Sem dado de uso (fonte fora do ar, carta que a fonte nao conhece), a secao cai
para a heuristica local: o indice de sinergia (cards/synergy.py) casa estilos,
tribos e funcoes, com a popularidade geral da carta no Commander mandando bem
mais do que antes e sem carta que ninguem joga. Nesse caso nada promete
"aparece em X% dos decks": o texto da secao diz de onde a lista veio.
"""
import threading
import time
from urllib.parse import quote

from . import commanders, deckplan, pairing, played, usage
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
# A secao ja carrega depois da pagina: pode esperar um pouco pela fonte
WAIT = 2.5
# Carta comum: so entra quem aparece em pelo menos esta fracao dos decks da carta
PAIR_MIN_SHARE = 0.04
PAIR_MIN_DECKS = 20
# "Jogam junto" de verdade: aparecem bem mais do que o normal ao lado da carta
PAIR_LIFT = 1.25
LIFT_CAP = 6.0
SIGNATURE_MIN = 0.08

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
    if isinstance(label, dict):
        return label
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


def _use_chip(text, title=''):
    return {'t': text, 'i': 'chart-bar', 'k': 'use', 'h': title}


def _gain_chip(text, title=''):
    return {'t': text, 'i': 'trend-up', 'k': 'gain', 'h': title}


def _times(lift):
    """4.27 -> "4,3x" (vezes o esperado)."""
    text = '%.1f' % lift if lift < 10 else '%d' % round(lift)
    return text.replace('.', ',').replace(',0', '') + 'x'


def _usage(pop):
    """Peso da popularidade na heuristica local: carta que quase ninguem joga nao aparece."""
    return 0.03 + 0.97 * pop ** 1.15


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


def _groups(scored, lands=None, top=None, top_name=None, extra=()):
    """Monta as abas a partir de [(valor, record, [motivos])] (scored vem sem terrenos).

    top: lista ja pronta para "Mais usadas"; sem ela, saem as melhores de scored.
    extra: abas a mais, logo depois da primeira: [(id, nome, icone, lista)].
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
            name = top_name or name
        else:
            chosen = sorted(by_type.get(tab_id, []), key=lambda item: (-item[0], item[1][S.R_NAME]))[:TAB_SIZE]
        cards = _payloads([(record, why) for _, record, why in chosen])
        if cards:
            groups.append({'id': tab_id, 'name': name, 'icon': icon, 'cards': cards})
        if tab_id == 'top':
            for extra_id, extra_name, extra_icon, items in extra:
                cards = _payloads([(record, why) for _, record, why in items[:TAB_SIZE]])
                if cards:
                    groups.append({'id': extra_id, 'name': extra_name, 'icon': extra_icon, 'cards': cards})
    return groups


# ----------------------------------------------------------------- comandante

def _builder_url(entry, partner=None, theme=''):
    url = '/decks/builder/?commander=%d' % entry['id']
    if partner:
        url += '&partner=%d' % partner['id']
    if theme:
        url += '&theme=' + quote(theme)
    return url


def _commander_usage(index, entry, plan, solo_decks=None):
    """Comandante com dado de uso: o que os decks dele (ou dos parecidos) realmente jogam.

    solo_decks: quando `plan` e o da dupla mais usada, quantos decks o comandante tem sozinho.
    """
    own = plan.source == 'usage'
    spells, lands, signature = [], [], []
    for record, use, gain, decks, tag in plan.pool():
        flags = record[S.R_FLAGS]
        if flags & S.F_BASIC:
            continue
        percent = played.percent(use)
        chips = [_use_chip(plan.use_label(percent), plan.use_title(percent, decks))]
        points = int(round(gain * 100))
        if own and points >= 5:
            chips.append(_gain_chip('+%d%% sinergia' % points,
                                    'Aparece %d pontos acima do que é normal para uma carta dessas cores' % points))
        if flags & S.F_LAND:
            lands.append((use, record, chips))
            continue
        chips = chips + _role_labels(record[S.R_ROLES], flags)
        spells.append((use, record, chips))
        if own and gain >= SIGNATURE_MIN:
            signature.append((gain, record, chips))
    signature.sort(key=lambda item: (-item[0], item[1][S.R_NAME]))

    name = _front(entry['name'])
    extra = []
    top_name = None
    if own:
        extra.append(('signature', 'Mais características', 'trend-up', signature))
        lead = ('O que os %s decks de %s realmente jogam: a porcentagem é em quantos deles a carta aparece, '
                'e a sinergia é o quanto isso passa do normal para uma carta dessas cores.'
                % (played.thousands(plan.shown_decks), plan.short))
        if plan.partner is not None and solo_decks is not None:
            lead = ('%s quase sempre comanda em dupla (sem dupla são %s decks). Abaixo, o que os %s decks da '
                    'dupla mais usada, %s, realmente jogam: a porcentagem é em quantos deles a carta aparece, e a '
                    'sinergia é o quanto isso passa do normal para uma carta dessas cores.'
                    % (name.split(',')[0], played.thousands(solo_decks), played.thousands(plan.shown_decks), plan.short))
        top = None
    else:
        # Sem pagina propria: na frente o que o texto dele pede, depois o que os parecidos jogam
        top_name = 'Pelo texto dele'
        top = []
        for ranked_item in S.ranked(plan.scorer, 'synergy'):
            if len(top) >= TOP_SIZE:
                break
            if ranked_item[0][S.R_RANK]:
                top.append((ranked_item[3], ranked_item[0], list(ranked_item[2])))
        extra.append(('near', 'Em decks parecidos', 'chart-bar', spells))
        lead = ('Ainda não há dados de uso de %s. Na frente vêm as cartas que o texto dele pede; as porcentagens '
                'são dos decks dos comandantes mais parecidos nas mesmas cores (%s).'
                % (name, ', '.join(plan.neighbors[:4])))
        if not top:
            top, top_name, extra = None, 'Em decks parecidos', []
    if top is None:
        top = spells
    themes = [{'t': item['name'], 'i': 'tag', 'n': '%s decks' % played.thousands(item['decks']),
               'href': _builder_url(entry, plan.partner, theme=item['slug'])}
              for item in plan.themes[:8] if item['decks'] >= 5]
    return {
        'state': 'ready',
        'mode': 'commander',
        'lead': lead,
        'themes': themes,
        'themes_label': 'Temas mais montados',
        'builder_url': _builder_url(entry, plan.partner),
        'build_label': 'Montar deck com esta dupla' if plan.partner is not None else '',
        'groups': _groups(spells, lands, top=top, top_name=top_name, extra=extra),
        'commanders': [],
        'source': plan.source,
        'credit': usage.credit(),
        'foot': 'A porcentagem em cada carta é a parte dos decks que usa a carta. A ordem é essa: da mais usada '
                'para a menos usada.' if own else
                'As porcentagens são a média dos decks de comandantes parecidos, não dos decks deste comandante.',
    }


def _for_commander(index, entry, scorer=None):
    themes = S.commander_themes(entry)
    active = [theme['id'] for theme in themes if theme['on']]
    scorer = scorer or deckplan.StrictScorer(index, entry, active, skip=[_front(entry['name'])])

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
        lead = ('Sem dados de uso de %s agora. Estas são cartas que fazem o que o texto dele pede, dentro da '
                'identidade de cor, das mais jogadas no Commander para as menos.' % name)
    else:
        lead = ('Sem dados de uso de %s agora. Estas são as cartas mais usadas no Commander que cabem na '
                'identidade de cor dele.' % name)
    return {
        'state': 'ready',
        'mode': 'commander',
        'lead': lead,
        'themes': [{'t': theme['name'], 'i': theme['icon']} for theme in shown],
        'builder_url': _builder_url(entry),
        'groups': _groups(scored, lands),
        'commanders': [],
        'source': 'local',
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


_PAIR_TAGS = {'lands': 'land', 'utilitylands': 'land'}


def _card_usage(index, record, data):
    """Carta comum com dado de uso: o que aparece nos decks que usam ela, e quem comanda esses decks."""
    name = _front(record[S.R_NAME])
    own = name.lower()
    spells, lands = [], []
    seen = set()
    every = data.get('decks') or 0
    for other_name, tag, decks, potential, lift in data.get('cards') or []:
        other = played.find(index, other_name)
        if other is None or other[S.R_ID] in seen or _front(other[S.R_NAME]).lower() == own:
            continue
        flags = other[S.R_FLAGS]
        # A parte de TODOS os decks com a carta. O "potential" da fonte conta so os decks
        # que poderiam usar a outra pela cor: com ele, uma carta de tres cores que aparece
        # em 3% dos decks viraria "28%".
        share = min(played.share(decks, every), 1.0) if every else played.share(decks, potential)
        if flags & S.F_BASIC or decks < PAIR_MIN_DECKS or share < PAIR_MIN_SHARE:
            continue
        seen.add(other[S.R_ID])
        percent = played.percent(share)
        if every:
            title = 'Em %s dos %s decks com %s' % (played.thousands(decks), played.thousands(every), name)
        else:
            title = 'Em %d%% dos decks com %s que poderiam usar esta carta (%s decks)' % (
                percent, name, played.thousands(decks))
        chips = [_use_chip('%d%% dos decks' % percent, title)]
        factor = min(lift or 1.0, LIFT_CAP)
        if lift and lift >= PAIR_LIFT:
            chips.append(_gain_chip('%s o esperado' % _times(lift),
                                    'Aparece %s mais ao lado de %s do que nos outros decks' % (_times(lift), name)))
        value = share * factor ** 1.2
        if flags & S.F_LAND:
            lands.append((value, other, chips, lift or 0.0))
        else:
            spells.append((value, other, chips + _role_labels(other[S.R_ROLES], flags), lift or 0.0))

    # "Jogam junto": quem aparece bem mais que o normal ao lado da carta. Se a carta entra em
    # quase todo deck (Sol Ring), nada passa do normal e a lista e simplesmente a das mais usadas.
    close = [item[:3] for item in spells if item[3] >= PAIR_LIFT]
    everything = [item[:3] for item in spells]
    if len(close) >= 8:
        top, top_name = _ordered(close), 'Jogam junto'
        extra = [('all', 'Mais usadas', 'ranking', _ordered(_by_share(everything)))]
    else:
        top, top_name, extra = _ordered(_by_share(everything)), 'Mais usadas', []
    lands = [item[:3] for item in lands]
    is_land = bool(record[S.R_FLAGS] & S.F_LAND)
    groups = _groups(everything, lands, top=top, top_name=top_name, extra=extra)

    commanders_index = commanders.get_index()['by_name']
    match = []
    for commander_name, decks, potential in data.get('commanders') or []:
        entry = commanders_index.get(commander_name.lower())
        if entry is None or entry.get('legal') in ('banned', 'not_legal') or not potential:
            continue
        percent = played.percent(played.share(decks, potential))
        match.append({
            'id': entry['id'], 'name': entry['name'], 'img': entry.get('image') or '',
            'identity': entry['identity'], 'color_name': entry.get('color_name') or '',
            'position': None,
            'why': [_use_chip('%d%% dos decks' % percent,
                              'Em %d%% dos %s decks de %s' % (percent, played.thousands(potential),
                                                              _front(entry['name']))),
                    {'t': '%s decks' % played.thousands(decks), 'i': 'stack', 'k': 'count'}],
            'builder_url': _builder_url(entry),
        })
        if len(match) >= COMMANDER_SIZE:
            break

    total, potential = data.get('decks') or 0, data.get('potential') or 0
    lead = 'O que aparece nos decks que usam %s' % name
    if total:
        lead = 'O que aparece nos %s decks que usam %s' % (played.thousands(total), name)
        if potential:
            lead += ' (%d%% dos decks que poderiam usá-la)' % played.percent(played.share(total, potential))
    lead += ('. A porcentagem é em quantos desses decks a carta aparece; "o esperado" compara com os decks '
             'que não usam %s.' % name)
    return {
        'state': 'ready',
        'mode': 'card',
        'lead': lead,
        'themes': [],
        'builder_url': '',
        'groups': groups,
        'commanders': match,
        'commanders_title': 'Comandantes que mais usam',
        'commanders_lead': 'Os comandantes com mais decks usando %s, e em que parte dos decks de cada um ela entra.' % name,
        'source': 'usage',
        'credit': usage.credit(),
        'foot': 'A porcentagem em cada carta é a parte dos decks com %s que também usa a carta.' % name,
        'is_land': is_land,
    }


def _by_share(items):
    """Reordena [(valor, record, chips)] pela porcentagem que ja esta no primeiro chip."""
    def share(item):
        try:
            return int(item[2][0]['t'].split('%')[0])
        except (KeyError, ValueError, IndexError, TypeError):
            return 0
    return [(share(item), item[1], item[2]) for item in items]


def _ordered(items):
    return sorted(items, key=lambda item: (-item[0], item[1][S.R_NAME]))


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
    ranked_index = bool(index.get('has_rank'))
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
        if ranked_index and not other[S.R_RANK]:
            continue  # carta sem posicao de uso: ninguem joga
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
        lead = ('Sem dados de uso de %s agora. Estes são os terrenos mais usados no Commander que entram nos '
                'mesmos decks.' % name)
    else:
        lead = ('Sem dados de uso de %s agora. Estas são cartas do mesmo estilo, da mesma tribo ou da mesma '
                'função, das mais jogadas no Commander para as menos.' % name)
    return {
        'state': 'ready',
        'mode': 'card',
        'lead': lead,
        'themes': shown,
        'builder_url': '',
        'groups': groups,
        'commanders': match_commanders,
        'source': 'local',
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
        'source': 'local',
    }


# ------------------------------------------------------------------- entrada

def _named_first(result, named):
    """Poe na frente da primeira aba as cartas que o texto cita (ou que citam esta)."""
    if not named:
        return
    cards = [{
        'id': item['id'], 'name': item['name'], 'img': item['img'], 'mc': item['mc'], 'tl': item['tl'],
        'rank': item['rank'] or None, 'gc': False, 'why': [{'t': item['why'], 'i': 'link', 'k': 'named'}],
    } for item in named]
    if result.get('state') != 'ready':
        result.clear()
        result.update(state='ready', mode='card', lead='Cartas ligadas a esta pelo nome.', themes=[],
                      builder_url='', groups=[], commanders=[], source='local')
    groups = result['groups']
    if not groups:
        groups.append({'id': 'top', 'name': 'Citadas no texto', 'icon': 'link', 'cards': cards})
        return
    names = {card['name'] for card in cards}
    first = groups[0]
    extras = {card['name']: card for card in first['cards'] if card['name'] in names}
    for card in cards:
        if card['name'] in extras:
            # Mantem o numero de uso da carta e acrescenta o motivo do nome
            card['why'] = card['why'] + extras[card['name']]['why'][:2]
    first['cards'] = cards + [card for card in first['cards'] if card['name'] not in names]


def _build(card, wait):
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
    found = S.lookup(index, [card.name])
    record = found.get(card.name.lower()) or found.get(name.lower())
    layout = getattr(card, 'layout', '') or ''
    leads = entry is not None and entry.get('kind') != 'background'

    # As buscas entram todas na fila antes de esperar por qualquer uma
    started = time.monotonic()
    if leads:
        usage.commander([(card.name, layout)], wait=0)
    elif record is not None:
        usage.card(card.name, layout, wait=0)
    partners = pairing.partners_for(card, wait=0) if entry is not None else None

    def left():
        return max(wait - (time.monotonic() - started), 0.0) if wait else 0.0

    pending = False
    if leads:
        plan = deckplan.Plan(index, entry, wait=left())
        pending = plan.pending
        solo_decks = None
        if partners is not None and partners['pending']:
            partners = pairing.partners_for(card, wait=left())
        best = partners['items'][0] if partners and partners['items'] else None
        solo = plan.shown_decks if plan.source == 'usage' else 0
        # Quem comanda em dupla quase nunca comanda sozinho: valem os decks do par do texto,
        # ou os da dupla mais usada quando ela tem bem mais decks do que o comandante sozinho
        if best and not plan.pending and (best['named'] or (best['decks'] or 0) > 2 * solo):
            other = commander_index['by_id'].get(best['id'])
            if other is not None:
                paired = deckplan.Plan(index, entry, partner=other, wait=left())
                pending = pending or paired.pending
                if paired.source == 'usage' and paired.pool():
                    plan, solo_decks = paired, solo
        if plan.source in ('usage', 'neighbors') and plan.pool():
            result = _commander_usage(index, entry, plan, solo_decks)
        else:
            result = _for_commander(index, entry, plan.scorer)
    elif record is None:
        result = {
            'state': 'empty',
            'message': 'Esta carta fica fora das recomendações: não é válida no Commander ou só existe '
                       'em versão digital.',
        }
    else:
        page = usage.card(card.name, layout, wait=left())
        pending = page.pending
        result = _card_usage(index, record, page.data) if page else None
        if result is None or not (result['groups'] or result['commanders']):
            result = _for_card(index, record)

    if partners is not None and partners['pending'] and left() > 0:
        partners = pairing.partners_for(card, wait=left())
    if partners is not None:
        pending = pending or partners['pending']
    _named_first(result, pairing.named_cards(card))

    if result['state'] == 'ready' and not result['groups'] and not result['commanders'] and not partners:
        result = {'state': 'empty', 'message': 'Não achei cartas que combinem com esta.'}
    if result['state'] != 'ready' and partners:
        result = {'state': 'ready', 'mode': 'card', 'lead': '', 'themes': [], 'builder_url': '', 'groups': [],
                  'commanders': [], 'source': 'local'}
    result['ranked'] = bool(index.get('has_rank')) and result.get('source') != 'usage'
    result['partners'] = partners
    result['pending'] = bool(pending)
    if partners and partners['source'] == 'usage' and not result.get('credit'):
        result['credit'] = usage.credit()
    return result


def related(card, wait=WAIT):
    """Dados da secao "Cartas relacionadas" de uma carta (dicionario pronto para virar JSON)."""
    key = card.name.lower()
    now = time.time()
    with _cache_lock:
        hit = _cache.get(key)
        if hit and now - hit[0] < CACHE_SECONDS:
            return hit[1]
    result = _build(card, wait)
    # Enquanto a fonte ainda esta respondendo, nada fica guardado: o proximo pedido ja pega o dado novo
    if result['state'] != 'preparing' and not result.get('pending'):
        with _cache_lock:
            if len(_cache) >= CACHE_SIZE:
                for old in sorted(_cache, key=lambda k: _cache[k][0])[:CACHE_SIZE // 4]:
                    del _cache[old]
            _cache[key] = (now, result)
    return result


def forget():
    """Esvazia o que esta guardado em memoria (testes)."""
    with _cache_lock:
        _cache.clear()
