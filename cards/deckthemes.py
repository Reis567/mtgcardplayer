"""Os planos de um comandante: o que os decks dele de fato tentam fazer, em portugues e com cartas de exemplo.

A fonte de uso (cards.usage) diz quantos decks do comandante seguem cada tema. Aqui saem da lista os
rotulos que nao sao plano ("midrange", "good stuff"), os outros ganham nome e icone, e as cartas de
exemplo sao as que os decks do tema jogam bem mais do que os decks do comandante em geral.

Comandante sem pagina na fonte: os planos vem do texto dele, e as cartas de exemplo dos decks daquele
tema nas mesmas cores, com qualquer comandante.
"""
import time

from . import commanders, played, usage
from . import synergy as S
from .commander_archetypes import BY_ID

# Rotulos da fonte que nao respondem "o que esse deck faz"
NOT_PLANS = {
    'midrange', 'good-stuff', 'toolbox', 'tempo', 'rock', 'unnatural', 'triggered-abilities', 'commander-matters', 'vanilla',
    'power', 'haste', 'sunforger', 'budget', 'aikido', 'historic', 'donate', 'paradox', 'control', 'aggro', 'ramp', 'card-draw',
    'anthems', 'cantrips', 'exile', 'weenies', 'hatebears', 'banding', 'deathtouch', 'cedh', 'counters-matter', 'big-mana',
    'attack-triggers', 'multicolor-matters', 'mono-color', 'tron', 'devoid', 'legends',
}
# Planos vagos: so aparecem quando o comandante quase nao tem outro
VAGUE = {'control', 'aggro', 'ramp', 'tempo', 'big-mana', 'legends', 'anthems'}
# slug da fonte: (nome, icone, estilo local de cards.commander_archetypes)
PLANS = {
    'ad-nauseam': ('Ad Nauseam', 'infinity', 'combo'), 'affinity': ('Afinidade com artefatos', 'gear', 'artifacts'),
    'aristocrats': ('Sacrifício que drena', 'knife', 'aristocrats'), 'artifacts': ('Artefatos', 'gear', 'artifacts'),
    'auras': ('Auras', 'shield-star', 'auras'), 'big-mana': ('Muito mana', 'tree', 'ramp'),
    'birthing-pod': ('Trocar criatura por outra maior', 'arrow-fat-up', 'cheat'), 'blink': ('Sair e voltar', 'eye', 'blink'),
    'burn': ('Dano direto', 'fire', 'burn'), 'cascade': ('Cascata', 'arrows-split', 'cascade'), 'chaos': ('Caos', 'shuffle', 'chaos'),
    'clones': ('Cópias', 'copy', 'clones'), 'combo': ('Combo', 'infinity', 'combo'), 'control': ('Controle', 'shield', 'control'),
    'counterspells': ('Anulações', 'prohibit', 'counterspells'), 'cycling': ('Reciclar', 'arrows-clockwise', 'cycling'),
    'devotion': ('Devoção', 'drop-half', 'devotion'), 'discard': ('Descarte', 'hand-palm', 'discard'),
    'discover': ('Descobrir', 'compass', 'cascade'), 'dredge': ('Dragar', 'skull', 'selfmill'), 'dungeon': ('Masmorras', 'key', 'dungeon'),
    'enchantress': ('Encantamentos', 'sparkle', 'enchantress'), 'energy': ('Energia', 'battery-charging', 'energy'),
    'equipment': ('Equipamentos', 'axe', 'equipment'), 'etb': ('Efeitos ao entrar', 'door-open', 'blink'),
    'experience-counters': ('Experiência', 'medal', 'experience'), 'extra-combats': ('Combates extras', 'arrows-clockwise', 'extra_combat'),
    'extra-turns': ('Turnos extras', 'clock-counter-clockwise', 'extraturns'), 'flash': ('Jogar no turno dos outros', 'hourglass', 'flash'),
    'flying': ('Voadores', 'bird', 'flyers'), 'food': ('Comida', 'coins', 'foodclue'), 'forced-combat': ('Forçar o ataque', 'megaphone', 'goad'),
    'foretell': ('Predizer', 'eye-closed', ''), 'go-wide': ('Muitas criaturas', 'users', 'gowide'), 'goad': ('Provocar', 'megaphone', 'goad'),
    'graveyard': ('Cemitério', 'skull', 'graveyard'), 'group-hug': ('Presentes para a mesa', 'handshake', 'grouphug'),
    'group-slug': ('Dano em todos', 'bomb', 'groupslug'), 'impulse-draw': ('Jogar do exílio', 'paper-plane-right', 'impulse'),
    'infect': ('Veneno', 'flask', 'infect'), 'landfall': ('Terrenos entrando', 'mountains', 'lands'),
    'lands-matter': ('Terrenos', 'mountains', 'lands'), 'land-destruction': ('Destruir terrenos', 'mountains', ''),
    'lifedrain': ('Drenar vida', 'drop', 'drain'), 'lifegain': ('Ganhar vida', 'heart', 'lifegain'), 'mill': ('Triturar', 'books', 'mill'),
    'minus-1-minus-1-counters': ('Marcadores -1/-1', 'minus-circle', 'minus'), 'modified-creatures': ('Criaturas modificadas', 'barbell', 'counters'),
    'monarch': ('Monarca', 'crown-simple', 'monarch'), 'party': ('Grupo de aventureiros', 'identification-card', 'party'),
    'pillow-fort': ('Fortaleza', 'shield-check', 'pillowfort'), 'pingers': ('Dano aos poucos', 'crosshair', 'burn'),
    'planeswalkers': ('Planeswalkers', 'star', 'superfriends'), 'plus-1-plus-1-counters': ('Marcadores +1/+1', 'plus-circle', 'counters'),
    'politics': ('Política', 'gavel', 'politics'), 'populate': ('Copiar fichas', 'users-three', 'tokens'), 'prison': ('Prisão', 'lock', 'stax'),
    'proliferate': ('Proliferar', 'circles-three', 'proliferate'), 'prowess': ('Destreza', 'magic-wand', 'spellslinger'),
    'reanimator': ('Reanimar', 'ghost', 'reanimator'), 'sacrifice': ('Sacrifício', 'knife', 'aristocrats'), 'sagas': ('Sagas', 'scroll', 'sagas'),
    'self-damage': ('Pagar vida', 'heart-break', 'lifepay'), 'self-mill': ('Encher o cemitério', 'tray', 'selfmill'),
    'spell-copy': ('Copiar mágicas', 'stack', 'spellcopy'), 'spellslinger': ('Mágicas e feitiços', 'magic-wand', 'spellslinger'),
    'stax': ('Trava de mesa', 'lock', 'stax'), 'stompy': ('Criaturas grandes', 'barbell', 'bigstuff'), 'storm': ('Rajada', 'tornado', 'storm'),
    'suspend': ('Suspender', 'hourglass-high', 'timecounters'), 'tap-untap': ('Virar e desvirar', 'hand-tap', 'tapping'),
    'theft': ('Roubar cartas', 'hand-grabbing', 'theft'), 'time-counters': ('Marcadores de tempo', 'hourglass-high', 'timecounters'),
    'tokens': ('Fichas', 'users-three', 'tokens'), 'topdeck': ('Topo do grimório', 'stack-simple', 'topdeck'),
    'toughness-matters': ('Resistência vira ataque', 'castle-turret', 'toughness'), 'treasure': ('Tesouros', 'coins', 'treasure'),
    'unblockable': ('Não pode ser bloqueado', 'detective', 'saboteur'), 'vehicles': ('Veículos', 'rocket', 'vehicles'),
    'voltron': ('Um atacante só', 'sword', 'voltron'), 'wheels': ('Trocar a mão inteira', 'spiral', 'wheels'),
    'ramp': ('Acelerar e jogar grande', 'tree', 'ramp'), 'tempo': ('Atrasar os outros', 'timer', 'control'),
    'aggro': ('Ataque rápido', 'lightning', 'aggro'), 'legends': ('Lendárias', 'crown', 'legends'), 'anthems': ('Fortalecer o time', 'arrow-fat-up', 'gowide'),
    'x-spells': ('Mágicas com X', 'hexagon', 'xspells'), 'annihilator': ('Aniquilador', 'planet', 'bigstuff'),
}
# Estilo do texto do comandante -> tema da fonte, para quem ainda nao tem pagina propria
SLUG_OF = {
    'counters': 'plus-1-plus-1-counters', 'minus': 'minus-1-minus-1-counters', 'superfriends': 'planeswalkers', 'lands': 'lands-matter',
    'pillowfort': 'pillow-fort', 'selfmill': 'self-mill', 'extra_combat': 'extra-combats', 'extraturns': 'extra-turns',
    'gowide': 'go-wide', 'flyers': 'flying', 'spellcopy': 'spell-copy', 'xspells': 'x-spells', 'grouphug': 'group-hug',
    'groupslug': 'group-slug', 'drain': 'lifedrain', 'bigstuff': 'stompy', 'infect': 'infect', 'impulse': 'impulse-draw',
    'toughness': 'toughness-matters', 'goad': 'forced-combat', 'experience': 'experience-counters', 'tapping': 'tap-untap',
    'lifepay': 'self-damage', 'saboteur': 'unblockable', 'timecounters': 'time-counters',
}
for _slug, (_, _, _style) in PLANS.items():
    if _style and _style not in SLUG_OF:
        SLUG_OF[_style] = _slug
_COLOR_SLUG = {'W': 'mono-white', 'U': 'mono-blue', 'B': 'mono-black', 'R': 'mono-red', 'G': 'mono-green', '': 'colorless',
               'WUBRG': 'five-color'}

MAX_PLANS = 8
SAMPLE = 4
MIN_SHARE = 0.02        # tema com menos que isto dos decks do comandante nao e um plano dele
MIN_DECKS = 20
SAMPLE_MIN_USE = 0.12   # carta de exemplo aparece em ao menos esta parte dos decks do tema


def color_slug(identity):
    """'WBR' -> 'mardu', como a fonte chama; '' quando ela nao tem nome para as quatro cores."""
    if identity in _COLOR_SLUG:
        return _COLOR_SLUG[identity]
    name = commanders.IDENTITY_NAMES.get(frozenset(identity), '')
    return name.lower() if name and ' ' not in name else ''


def tribe_of(slug):
    """Tribo de um tema da fonte ('faeries' -> 'faerie'), ou ''."""
    forms = commanders.get_index().get('tribe_forms') or {}
    word = slug.replace('-', ' ')
    return '' if slug in PLANS or slug in NOT_PLANS else forms.get(word, '')


def describe(slug, name=''):
    """{slug, name, icon, style, tribe} de um tema da fonte."""
    if slug in PLANS:
        label, icon, style = PLANS[slug]
        return {'slug': slug, 'name': label, 'icon': icon, 'style': style, 'tribe': ''}
    tribe = tribe_of(slug)
    if tribe:
        return {'slug': slug, 'name': commanders.tribe_names(tribe)[1], 'icon': 'paw-print', 'style': 'tribal', 'tribe': tribe}
    return {'slug': slug, 'name': name or slug.replace('-', ' ').title(), 'icon': 'tag', 'style': '', 'tribe': ''}


def listed(data):
    """Os planos de uma pagina de comandante, do mais montado para o menos."""
    total = (data or {}).get('decks') or 0
    found, vague = [], []
    for slug, name, count in (data or {}).get('themes') or []:
        if slug in NOT_PLANS and slug not in VAGUE or slug.endswith('-companion') or count < max(MIN_DECKS if total >= 200 else 3, total * MIN_SHARE):
            continue
        (vague if slug in VAGUE else found).append(
            dict(describe(slug, name), decks=count, share=min(count / total, 1) if total else None))
    if len(found) < 3:
        found = sorted(found + vague[:3 - len(found)], key=lambda plan: -plan['decks'])
    return found[:MAX_PLANS]


def from_text(entry):
    """Os planos que o texto do comandante pede, para quem nao tem pagina na fonte."""
    found, seen = [], set()
    for tribe in entry.get('tribes') or []:
        slug = usage.slug(commanders._plural(tribe))
        found.append(dict(describe(slug), slug=slug, tribe=tribe, style='tribal', name=commanders.tribe_names(tribe)[1],
                          icon='paw-print', decks=None, share=None))
        seen.add(slug)
    for theme in S.commander_themes(entry):
        slug = SLUG_OF.get(theme['id'], '')
        if not slug or slug in seen or slug in NOT_PLANS or not theme['on']:
            continue
        seen.add(slug)
        found.append(dict(describe(slug), decks=None, share=None))
    return found[:MAX_PLANS]


def shares(data):
    """({nome: parte dos decks}, {lista: estimativa para carta que a pagina nao traz}).

    A pagina so traz as mais usadas de cada lista: a que ficou de fora tem menos do que a ultima, e
    vale aqui metade dela.
    """
    use, rare = {}, {}
    for name, tag, decks, potential, _ in data.get('cards') or []:
        use[name] = played.share(decks, potential)
        rare[tag] = min(rare.get(tag, 1.0), use[name])
    return use, {tag: least / 2 for tag, least in rare.items()}


def _samples(index, mask, skip, page, base=None):
    """As cartas que mais separam o tema dos outros decks: [(registro, uso no tema, uso geral)]."""
    usual, rare = shares(base) if base else ({}, {})
    rows = []
    for name, tag, decks, potential, gain in page.get('cards') or []:
        use = played.steady_share(decks, potential, usual.get(name, rare.get(tag, 0.0)))
        if use < SAMPLE_MIN_USE:
            continue
        before = usual.get(name, rare.get(tag, 0.0)) if base else max(use - (gain or 0.0), 0.0)
        # O que separa este plano dos outros do comandante, e tambem o que o separa de um deck qualquer
        rows.append((1.5 * (use - before) + (gain or 0.0), use, before, name))
    rows.sort(key=lambda row: (-row[0], row[3]))
    found = []
    for _, use, before, name in rows:
        record = played.find(index, name)
        if record is None or record[S.R_MASK] & ~mask or record[S.R_FLAGS] & S.F_LAND:
            continue
        if played.front(record[S.R_NAME]).lower() in skip:
            continue
        found.append((record, use, before))
        if len(found) >= SAMPLE * 4:
            break
    return found


def _distinct(plans):
    """Deixa cada plano com cartas que os outros ainda nao mostraram, enquanto houver."""
    shown = set()
    for plan in plans:
        fresh = [row for row in plan['sample'] if row[0][S.R_ID] not in shown]
        plan['sample'] = (fresh + [row for row in plan['sample'] if row not in fresh])[:SAMPLE]
        shown.update(row[0][S.R_ID] for row in plan['sample'])
    return plans


def plans(entry, index, names, wait=0.0):
    """(planos, falta chegar, origem). Cada plano leva `sample`: [(registro, uso no tema, uso geral)].

    O que nao esta guardado e pedido a fonte em segundo plano; a tela pergunta de novo.
    """
    until = time.monotonic() + wait
    pages = [(name, '') for name in names]
    base = usage.commander(pages, wait=wait)
    mask = S._mask(entry['identity'])
    skip = {played.front(name).lower() for name in names}
    pending = base.pending
    if base:
        found, source = listed(base.data), 'usage'
        ask = lambda slug, left: usage.commander(pages, theme=slug, wait=left)  # noqa: E731
    else:
        found, source = from_text(entry), 'text'
        colors = color_slug(entry['identity'])
        ask = lambda slug, left: usage.tag(slug, colors, wait=left)  # noqa: E731
        if pending:
            return [dict(plan, sample=[]) for plan in found], True, source
    result = []
    for plan in found:
        page = ask(plan['slug'], max(until - time.monotonic(), 0.0))
        pending = pending or page.pending
        if not page and not page.pending and source == 'text':
            continue   # nas cores dele ninguem monta isso
        sample = _samples(index, mask, skip, page.data, base.data if base else None) if page else []
        result.append(dict(plan, sample=sample))
    return _distinct(result), pending, source
