"""Cartas parecidas: as que cumprem o MESMO PAPEL e disputam a mesma vaga no deck.

Parecida nao e "do mesmo arquetipo": e a carta que voce poria no lugar da outra.
Uma pedra de mana de custo 1 disputa vaga com outras pedras baratas, nao com
qualquer carta que fale de mana. A conta olha, nesta ordem:

1. a funcao (pedra de mana, criatura que gera mana, busca de terreno, compra
   recorrente, remocao pontual, limpeza, protecao, anulacao, tutor, recursao) ou,
   para carta sem funcao, o que ela faz de mais especifico (dobrar fichas, por
   exemplo) e a tribo que ela ajuda;
2. o tipo de carta e a faixa de custo;
3. a identidade de cor: primeiro as que cabem em todo deck em que a carta entra,
   depois as de outras cores.

Entre as que passam, a ordem e o uso real: a popularidade da carta no Commander
(posicao no EDHREC) e, na frente de todas, as que o proprio EDHREC lista como
parecidas na pagina da carta (cards.usage).
"""
from . import played, usage
from . import synergy as S
from .commander_archetypes import ARCHETYPES, BY_ID

LIMIT = 36
OTHER_LIMIT = 12
MAX_THEMES = 3
# Estilos que quase toda carta tem ou que so repetem a funcao
GENERIC = S.SOFT_THEMES - {'doublers'} | {
    'ramp', 'draw', 'colorless', 'multicolor', 'legends', 'creaturespells', 'tribal'}
PERMANENT = S.F_CREATURE | S.F_ARTIFACT | S.F_ENCHANTMENT | S.F_PLANESWALKER | S.F_LAND | S.F_BATTLE
SUBTYPES = [(S.F_EQUIPMENT, 'Equipamento'), (S.F_AURA, 'Aura'), (S.F_VEHICLE, 'Veículo'), (S.F_SAGA, 'Saga')]

FUNCTION_LABELS = {
    'rock': 'Pedra de mana', 'dork': 'Criatura que gera mana', 'landramp': 'Busca terreno', 'ramp': 'Aceleração de mana',
    'ritual': 'Ritual de mana', 'anthem': 'Bônus para o time',
    'draw-engine': 'Compra recorrente', 'draw-spell': 'Compra de cartas', 'removal': 'Remoção pontual',
    'removal-body': 'Remoção em permanente', 'wipe': 'Limpeza de mesa', 'protection': 'Proteção',
    'counter': 'Anulação', 'tutor': 'Tutor', 'recursion': 'Recursão', 'land': 'Terreno',
}


HITS = S.T_HITS_CREATURE | S.T_HITS_OTHER | S.T_HITS_ANY
ATTACHED = S.F_EQUIPMENT | S.F_AURA | S.F_VEHICLE
REMOVAL_KINDS = {'removal', 'removal-body'}


def same_targets(mine, theirs):
    """Duas remocoes disputam a vaga se acertam o mesmo tipo de coisa (criatura x artefato/encantamento)."""
    if not mine or not theirs or (mine | theirs) & S.T_HITS_ANY:
        return True
    return bool(mine & theirs)


def profile(record, traits=0):
    """O papel de uma carta: {functions, roles, themes, tribes, group, cmc, flags, mask}.

    `traits`: os bits finos da carta em index['traits'] (compra de uma vez so, ritual, alvo da remocao).
    """
    flags, roles = record[S.R_FLAGS], record[S.R_ROLES]
    permanent = bool(flags & PERMANENT)
    functions = set()
    if flags & S.F_LAND:
        functions.add('land')
    else:
        if roles & S.ROLE_RAMP:
            if flags & S.F_CREATURE:
                functions.add('dork')
            elif flags & S.F_ARTIFACT:
                functions.add('rock')
            elif flags & (S.F_SORCERY | S.F_INSTANT):
                functions.add('ritual' if traits & S.T_RITUAL else 'landramp')
            else:
                functions.add('ramp')
        if roles & S.ROLE_DRAW:
            # Compra ao entrar ou ao sacrificar a propria carta (Mulldrifter, Hedron Archive) e de uma vez so
            functions.add('draw-engine' if permanent and not traits & S.T_ONESHOT_DRAW else 'draw-spell')
        if roles & S.ROLE_REMOVAL:
            functions.add('removal-body' if permanent else 'removal')
        if roles & S.ROLE_WIPE:
            functions.add('wipe')
        if roles & S.ROLE_PROTECTION:
            functions.add('protection')
        if roles & S.ROLE_COUNTER:
            functions.add('counter')
        if roles & S.ROLE_TUTOR:
            functions.add('tutor')
        if roles & S.ROLE_RECURSION:
            functions.add('recursion')
        if traits & S.T_TEAM_PUMP:
            functions.add('anthem')

    tags = record[S.R_TAGS]
    points = {}
    for position in range(0, len(tags), 2):
        theme = ARCHETYPES[tags[position]]['id']
        if theme not in GENERIC and tags[position + 1] >= 2:
            points[theme] = tags[position + 1]
    themes = {}
    if points:
        best = max(points.values())
        for theme, value in sorted(points.items(), key=lambda item: (-item[1], item[0])):
            if len(themes) < MAX_THEMES and value >= max(2, best * 0.5):
                themes[theme] = value
    return {
        'functions': functions, 'roles': roles, 'themes': themes, 'all_themes': points,
        'tribes': set(record[S.R_MENTIONS]), 'types': set(record[S.R_TYPES]) if flags & S.F_CREATURE else set(),
        'group': S.type_group(flags), 'cmc': record[S.R_CMC], 'flags': flags, 'mask': record[S.R_MASK],
        'permanent': permanent, 'hits': traits & HITS,
    }


def labels(reference):
    """O papel da carta de referencia, em palavras: ["Pedra de mana", "Custo 1"]."""
    found = [FUNCTION_LABELS[name] for name in sorted(reference['functions']) if name in FUNCTION_LABELS]
    found += [BY_ID[theme]['name'] for theme in reference['themes'] if theme in BY_ID]
    found += ['Ajuda %s' % S._plural(tribe).title() for tribe in sorted(reference['tribes'])[:2]]
    return found


def _score(reference, candidate):
    """(pontos, motivos) de uma candidata para a carta de referencia; 0 se nao disputa a vaga."""
    points = 0.0
    reasons = []
    shared = reference['functions'] & candidate['functions']
    common = reference['roles'] & candidate['roles']
    if common & S.ROLE_REMOVAL and not same_targets(reference['hits'], candidate['hits']):
        # Remocao de criatura nao disputa vaga com remocao de artefato ou encantamento
        shared = shared - REMOVAL_KINDS
        common &= ~S.ROLE_REMOVAL
    # Uma pedra de mana que tambem compra ao ser sacrificada e, antes de tudo, pedra de mana
    primary = reference['functions'] & {'rock', 'dork', 'landramp', 'ritual'}
    if primary and not shared & primary and 'draw-spell' in shared:
        shared = shared - {'draw-spell'}
    if reference['functions']:
        if not shared:
            # Mesma funcao em outro formato de carta (pedra x criatura de mana) ainda conta, valendo menos
            if not common or 'land' in reference['functions']:
                return 0.0, []
            points += 2.0
            for bit, name in S.ROLE_IDS:
                if common & bit:
                    reasons.append(S.ROLE_LABELS.get(name, name))
                    break
        else:
            points += 4.0 * len(shared)
            reasons += [FUNCTION_LABELS[name] for name in sorted(shared) if name != 'land'][:2]

    theme_points = 0.0
    for theme, value in reference['themes'].items():
        theirs = candidate['all_themes'].get(theme)
        if theirs:
            theme_points += 1.0 + 2.0 * min(value, theirs, 6) / 6
            if len(reasons) < 3:
                reasons.append(BY_ID[theme]['name'])
    tribes = reference['tribes'] & candidate['tribes']
    if tribes:
        theme_points += 2.5
        reasons.append('Ajuda %s' % S._plural(sorted(tribes)[0]).title())
    if not reference['functions']:
        if reference['themes'] or reference['tribes']:
            if not theme_points:
                return 0.0, []
        else:
            # Carta sem funcao nem estilo marcado: vale o mesmo tipo e, em criatura, a mesma tribo
            if candidate['group'] != reference['group']:
                return 0.0, []
            if reference['types']:
                if not reference['types'] & candidate['types']:
                    return 0.0, []
                reasons.append(sorted(reference['types'] & candidate['types'])[0].title())
                theme_points += 2.0
            else:
                theme_points += 1.0
    points += theme_points

    if 'land' in reference['functions']:
        fixer = S.F_FIXER
        if (reference['flags'] & fixer) != (candidate['flags'] & fixer):
            points -= 1.5
        if candidate['mask'] == reference['mask']:
            points += 2.0
            reasons.append('Mesmas cores')
        return max(points, 0.0), reasons

    if candidate['group'] == reference['group']:
        points += 1.5
    elif candidate['permanent'] == reference['permanent']:
        points += 0.5
    for bit, name in SUBTYPES:
        if reference['flags'] & bit and candidate['flags'] & bit:
            points += 1.5
            reasons.append(name)
    # Equipamento, Aura e Veiculo ocupam outra vaga: a compra de uma espada nao e a de um
    # encantamento, e um equipamento que busca terreno nao e pedra de mana
    if (reference['flags'] ^ candidate['flags']) & ATTACHED:
        points -= 4.0
    gap = abs(reference['cmc'] - candidate['cmc'])
    if gap == 0:
        points += 1.5
    elif gap == 1:
        points += 1.0
    elif gap == 2:
        points += 0.25
    elif 'anthem' not in shared:
        # Finalizador de time troca por outro de custo bem diferente (Craterhoof 8 x Overwhelming Stampede 5)
        points -= 1.5 + 0.5 * min(gap - 3, 3)
    return max(points, 0.0), reasons


def _cost_reason(reference, candidate):
    gap = candidate['cmc'] - reference['cmc']
    if gap == 0:
        return 'Mesmo custo (%d)' % candidate['cmc']
    return 'Custo %d' % candidate['cmc']


def similar(index, record, picks=(), limit=LIMIT, other_limit=OTHER_LIMIT, allowed=None):
    """Cartas que disputam a vaga de `record`.

    picks: nomes que a fonte de dados lista como parecidas (vao na frente).
    allowed: funcao(registro) -> bool para filtros extras.
    Devolve (referencia, [item]), item = {record, score, reasons, tier, pick}, com
    tier 'same' (cabe em todo deck em que a carta entra) ou 'other' (outras cores).
    """
    traits = index.get('traits') or {}
    reference = profile(record, traits.get(record[S.R_ID], 0))
    own = played.front(record[S.R_NAME]).lower()
    picked = {}
    for position, name in enumerate(picks or ()):
        found = played.find(index, name)
        if found is not None:
            picked.setdefault(found[S.R_ID], position)

    # Corte rapido antes da conta completa: quem nao divide funcao, estilo ou tipo nem e avaliado
    is_land = 'land' in reference['functions']
    wanted_roles = reference['roles']
    wanted_tags = {position for position, archetype in enumerate(ARCHETYPES) if archetype['id'] in reference['themes']}
    wanted_tribes = reference['tribes']
    group = reference['group']
    team = 'anthem' in reference['functions']

    same, other = [], []
    for candidate in index['cards']:
        flags = candidate[S.R_FLAGS]
        if flags & S.F_BASIC or played.front(candidate[S.R_NAME]).lower() == own:
            continue
        is_pick = candidate[S.R_ID] in picked
        if not is_pick:
            if is_land != bool(flags & S.F_LAND):
                continue
            if is_land:
                pass
            elif team and traits.get(candidate[S.R_ID], 0) & S.T_TEAM_PUMP:
                pass
            elif wanted_roles:
                if not candidate[S.R_ROLES] & wanted_roles:
                    continue
            elif wanted_tags or wanted_tribes:
                tags = candidate[S.R_TAGS]
                if not any(tags[position] in wanted_tags for position in range(0, len(tags), 2)) and not (
                        wanted_tribes and wanted_tribes & set(candidate[S.R_MENTIONS])):
                    continue
            elif S.type_group(flags) != group:
                continue
        if allowed is not None and not allowed(candidate):
            continue
        theirs = profile(candidate, traits.get(candidate[S.R_ID], 0))
        points, reasons = _score(reference, theirs)
        if is_pick:
            points = max(points, 4.0)
        if points < 4.0:
            continue
        pop = S.popularity(candidate[S.R_RANK])
        # O uso real ordena; a afinidade separa quem disputa a vaga de quem so lembra
        value = (points ** 0.75) * (0.08 + 0.92 * pop)
        reasons = reasons[:2] + [_cost_reason(reference, theirs)]
        item = {'record': candidate, 'score': points, 'value': value, 'reasons': reasons,
                'pick': is_pick, 'pick_order': picked.get(candidate[S.R_ID], 99)}
        fits = not candidate[S.R_MASK] & ~reference['mask']
        item['tier'] = 'same' if fits else 'other'
        (same if fits else other).append(item)

    def order(item):
        return (not item['pick'], item['pick_order'] if item['pick'] else 0, -item['value'], item['record'][S.R_NAME])

    same.sort(key=order)
    other.sort(key=order)
    best = max([item['score'] for item in same + other] or [1.0])
    for item in same + other:
        item['percent'] = int(round(min(item['score'] / best, 1.0) * 100))
    return reference, same[:limit] + other[:other_limit]


def for_card(card, wait=0.0, allowed=None):
    """Parecidas de uma carta do catalogo: dicionario pronto, ou None enquanto o indice e montado.

    {'state', 'role': [...], 'items': [...], 'source', 'pending', 'credit'}
    """
    index = S.get_index()
    if index is None:
        return None
    found = S.lookup(index, [card.name])
    record = found.get(card.name.lower()) or found.get(played.front(card.name).lower())
    if record is None:
        return {'state': 'unknown', 'role': [], 'items': [], 'source': 'local', 'pending': False, 'credit': None}
    page = usage.card(card.name, card.layout or '', wait=wait)
    picks = (page.data or {}).get('similar') or [] if page else []
    reference, items = similar(index, record, picks, allowed=allowed)
    return {
        'state': 'ready' if items else 'empty',
        'role': labels(reference),
        'items': items,
        'source': 'usage' if picks else 'local',
        'pending': bool(page.pending),
        'credit': usage.credit() if picks else None,
    }
