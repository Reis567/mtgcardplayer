"""Indice de comandantes em memoria.

Le do banco todas as cartas que podem ser comandante, junta as impressoes de
cada uma, detecta os estilos de jogo e responde a busca com filtros. O indice e
montado uma vez por processo e refeito quando o catalogo de cartas muda.
"""
import datetime
import difflib
import hashlib
import math
import pickle
import re
import threading
import time
import unicodedata
from pathlib import Path

from django.conf import settings
from django.db.models import Count, Max, Q

from .commander_archetypes import ARCHETYPES, BY_ID, score
from .models import Card

PAGE_SIZE = 48

GUILDS = {
    'WU': 'Azorius', 'UB': 'Dimir', 'BR': 'Rakdos', 'RG': 'Gruul', 'GW': 'Selesnya',
    'WB': 'Orzhov', 'UR': 'Izzet', 'BG': 'Golgari', 'RW': 'Boros', 'GU': 'Simic',
    'WUB': 'Esper', 'UBR': 'Grixis', 'BRG': 'Jund', 'RGW': 'Naya', 'GWU': 'Bant',
    'WBG': 'Abzan', 'URW': 'Jeskai', 'BGU': 'Sultai', 'RWB': 'Mardu', 'GUR': 'Temur',
    'WUBR': 'Sem verde', 'UBRG': 'Sem branco', 'BRGW': 'Sem azul',
    'RGWU': 'Sem preto', 'GWUB': 'Sem vermelho', 'WUBRG': '5 cores',
}
COLOR_NAMES = {'W': 'Branco', 'U': 'Azul', 'B': 'Preto', 'R': 'Vermelho', 'G': 'Verde'}
IDENTITY_NAMES = {frozenset(k): v for k, v in GUILDS.items()}
IDENTITY_NAMES.update({frozenset(k): v for k, v in COLOR_NAMES.items()})
IDENTITY_NAMES[frozenset()] = 'Incolor'

# (valor, rotulo, palavra no texto)
KEYWORDS = [
    ('flying', 'Voar'), ('trample', 'Atropelar'), ('deathtouch', 'Toque mortífero'),
    ('lifelink', 'Vínculo com a vida'), ('haste', 'Ímpeto'), ('vigilance', 'Vigilância'),
    ('first strike', 'Iniciativa'), ('double strike', 'Golpe duplo'), ('menace', 'Ameaçar'),
    ('reach', 'Alcance'), ('hexproof', 'Resistência a magia'), ('indestructible', 'Indestrutível'),
    ('flash', 'Lampejo'), ('ward', 'Proteção (ward)'), ('defender', 'Defensor'),
]

PARTNER_OPTIONS = [
    ('any', 'Qualquer parceria'),
    ('partner', 'Partner'),
    ('partner_with', 'Partner com um par certo'),
    ('friends', 'Friends forever'),
    ('background', 'Escolhe um Background'),
    ('doctor', "Doctor's companion"),
    ('none', 'Sem parceria'),
]

KIND_OPTIONS = [
    ('creature', 'Criatura'), ('planeswalker', 'Planeswalker'),
    ('vehicle', 'Veículo ou nave'), ('background', 'Background'),
]

POPULARITY_OPTIONS = [
    ('top100', 'Top 100'), ('top500', 'Top 500'), ('top1000', 'Top 1000'),
    ('hidden', 'Fora do radar'),
]

ERA_OPTIONS = [
    ('1', 'Último ano'), ('3', 'Últimos 3 anos'), ('classic', 'Antes de 2015'),
]

SORT_OPTIONS = [
    ('auto', 'Mais relevantes'), ('pop', 'Mais populares'), ('new', 'Mais novos'),
    ('name', 'Nome, A a Z'), ('cmc', 'Mais baratos de mana'), ('cmc_desc', 'Mais caros de mana'),
    ('power', 'Maior poder'), ('price', 'Menor preço'), ('price_desc', 'Maior preço'),
]

TRIBE_MODES = [
    ('both', 'Tudo'), ('lead', 'Dá bônus'), ('is', 'É do tipo'),
]

# Nome em portugues dos tipos de criatura mais procurados (a busca aceita os dois)
TRIBE_PT = {
    'human': 'Humano', 'elf': 'Elfo', 'goblin': 'Goblin', 'zombie': 'Zumbi', 'dragon': 'Dragão',
    'angel': 'Anjo', 'demon': 'Demônio', 'vampire': 'Vampiro', 'merfolk': 'Tritão', 'wizard': 'Mago',
    'warrior': 'Guerreiro', 'knight': 'Cavaleiro', 'soldier': 'Soldado', 'beast': 'Fera',
    'elemental': 'Elemental', 'spirit': 'Espírito', 'dinosaur': 'Dinossauro', 'pirate': 'Pirata',
    'cat': 'Felino', 'dog': 'Cão', 'bird': 'Ave', 'snake': 'Serpente', 'rat': 'Rato',
    'sliver': 'Fractius', 'eldrazi': 'Eldrazi', 'faerie': 'Fada', 'giant': 'Gigante',
    'treefolk': 'Ent', 'fungus': 'Fungo', 'skeleton': 'Esqueleto', 'horror': 'Horror',
    'cleric': 'Clérigo', 'rogue': 'Ladino', 'shaman': 'Xamã', 'druid': 'Druida',
    'artificer': 'Artífice', 'ninja': 'Ninja', 'samurai': 'Samurai', 'wolf': 'Lobo',
    'werewolf': 'Lobisomem', 'squirrel': 'Esquilo', 'spider': 'Aranha', 'insect': 'Inseto',
    'dwarf': 'Anão', 'orc': 'Orc', 'god': 'Deus', 'hydra': 'Hidra', 'phoenix': 'Fênix',
    'sphinx': 'Esfinge', 'kraken': 'Kraken', 'bear': 'Urso', 'ally': 'Aliado',
    'assassin': 'Assassino', 'monk': 'Monge', 'noble': 'Nobre', 'advisor': 'Conselheiro',
    'scout': 'Batedor', 'minotaur': 'Minotauro', 'centaur': 'Centauro', 'ogre': 'Ogro',
    'troll': 'Trol', 'golem': 'Golem', 'construct': 'Constructo', 'phyrexian': 'Phyrexiano',
    'mutant': 'Mutante', 'hero': 'Herói', 'villain': 'Vilão', 'rabbit': 'Coelho',
    'mouse': 'Camundongo', 'frog': 'Sapo', 'bat': 'Morcego', 'lizard': 'Lagarto',
    'otter': 'Lontra', 'raccoon': 'Guaxinim', 'turtle': 'Tartaruga', 'elephant': 'Elefante',
    'horse': 'Cavalo', 'ooze': 'Lodo', 'plant': 'Planta', 'saproling': 'Saprófita',
    'scarecrow': 'Espantalho', 'shapeshifter': 'Metamorfo', 'warlock': 'Bruxo', 'bard': 'Bardo',
    'ranger': 'Patrulheiro', 'barbarian': 'Bárbaro', 'berserker': 'Berserker',
    'archer': 'Arqueiro', 'mercenary': 'Mercenário', 'rebel': 'Rebelde', 'pilot': 'Piloto',
    'robot': 'Robô', 'alien': 'Alienígena', 'doctor': 'Doutor', 'detective': 'Detetive',
    'gnome': 'Gnomo', 'thopter': 'Tóptero', 'servo': 'Servo', 'wurm': 'Vorme',
    'kavu': 'Kavu', 'leviathan': 'Leviatã', 'serpent': 'Serpente marinha', 'octopus': 'Polvo',
    'crab': 'Caranguejo', 'fish': 'Peixe', 'shark': 'Tubarão', 'whale': 'Baleia',
    'ape': 'Macaco', 'monkey': 'Mico', 'boar': 'Javali', 'ox': 'Boi', 'goat': 'Bode',
    'fox': 'Raposa', 'badger': 'Texugo', 'scorpion': 'Escorpião', 'gorgon': 'Górgona',
    'satyr': 'Sátiro', 'nymph': 'Ninfa', 'unicorn': 'Unicórnio', 'pegasus': 'Pégaso',
    'griffin': 'Grifo', 'dryad': 'Dríade', 'avatar': 'Avatar', 'praetor': 'Pretor',
    'incarnation': 'Encarnação', 'nightmare': 'Pesadelo', 'specter': 'Espectro',
    'wraith': 'Aparição', 'shade': 'Sombra', 'devil': 'Diabo', 'imp': 'Diabrete',
    'gremlin': 'Gremlin', 'kobold': 'Kobold', 'halfling': 'Halfling', 'peasant': 'Camponês',
    'citizen': 'Cidadão', 'scientist': 'Cientista', 'guest': 'Convidado', 'performer': 'Artista',
    'egg': 'Ovo', 'worm': 'Verme', 'bringer': 'Portador', 'archon': 'Arconte',
    'djinn': 'Djinn', 'efreet': 'Efreet', 'dragon turtle': 'Tartaruga-dragão',
}
_TRIBE_FROM_PT = {}

RARITY_LABELS = {'common': 'Comum', 'uncommon': 'Incomum', 'rare': 'Rara', 'mythic': 'Mítica'}

_REMINDER = re.compile(r'\([^)]*\)')
_SELF_WORDS = re.compile(r'\bthis (creature|vehicle|spacecraft|permanent|artifact|enchantment)\b')
_TYPE_SPLIT = re.compile(r'\s+[—-]\s+')
_IRREGULAR_PLURALS = {
    'elf': 'elves', 'wolf': 'wolves', 'dwarf': 'dwarves', 'werewolf': 'werewolves',
    'fungus': 'fungi', 'octopus': 'octopuses', 'ox': 'oxen', 'mouse': 'mice',
    'sphinx': 'sphinxes', 'human': 'humans', 'merfolk': 'merfolk', 'phyrexian': 'phyrexians',
    'ally': 'allies', 'mercenary': 'mercenaries', 'faerie': 'faeries', 'pegasus': 'pegasi',
    'cyclops': 'cyclopes', 'djinn': 'djinn', 'sheep': 'sheep', 'fish': 'fish', 'elk': 'elk',
}

# Palavras do tipo que tambem sao texto de regras comum
_NOT_TRIBES = {
    'equipment', 'aura', 'time', 'lord', 'saga', 'vehicle', 'background', 'elder', 'and', 'the', 'of',
    'food', 'clue', 'treasure', 'blood', 'shrine', 'island', 'forest', 'swamp', 'mountain', 'plains',
    'spacecraft', 'room', 'class', 'curse', 'role', 'case',
}

_ANY_TRIBE = re.compile(
    r'chosen (creature )?type|choose a creature type|shares? (a|at least one) creature type|'
    r'\bchangeling\b|creature type of your choice|is every creature type'
)

_lock = threading.Lock()
_cache = {'signature': None, 'checked': 0.0, 'index': None}


def fold(text):
    """Minusculas e sem acentos, para comparar o que o jogador digita."""
    text = unicodedata.normalize('NFKD', text or '')
    return ''.join(ch for ch in text if not unicodedata.combining(ch)).lower()


def identity_name(colors):
    return IDENTITY_NAMES.get(frozenset(colors)) or ', '.join(COLOR_NAMES.get(c, c) for c in 'WUBRG' if c in colors)


def rules_text(name, *texts):
    """Texto de regras normalizado para a deteccao de estilos."""
    text = '\n'.join(t for t in texts if t)
    text = _REMINDER.sub('', text)
    for part in (name or '').split(' // '):
        part = part.strip()
        if not part:
            continue
        text = text.replace(part, '~')
        short = part.split(',')[0].strip()
        if short != part and len(short) > 3:
            text = re.sub(r'\b%s\b' % re.escape(short), '~', text)
    text = text.lower()
    return _SELF_WORDS.sub('~', text)


def _plural(word):
    if word in _IRREGULAR_PLURALS:
        return _IRREGULAR_PLURALS[word]
    if word.endswith(('s', 'x', 'ch', 'sh')):
        return word + 'es'
    if word.endswith('y') and word[-2:-1] not in 'aeiou':
        return word[:-1] + 'ies'
    return word + 's'


def _tribe_pattern(word):
    plural = re.escape(_plural(word))
    escaped = re.escape(word)
    pattern = (
        r'\b(other|another|each|non-?|nontoken|target|a|an) %s\b(?! (creature )?tokens?)|'
        r'\b%s (you control|spells?|cards?|creatures?(?! tokens?)|permanents?)|'
        r'\b%s,? (or|and) [a-z]+ (creature )?(cards?|spells?|you control)'
    ) % (escaped, escaped, escaped)
    if plural != escaped:
        # plural: "other Elves", "Zombies you control"
        pattern = r'\b%s\b(?! tokens?)|' % plural + pattern
    return re.compile(pattern)


_tribe_patterns = {}


def tribal_types(text, own_subtypes, known_forms):
    """Tipos de criatura que o texto do comandante recompensa.

    Considera os tipos do proprio comandante e qualquer outro tipo conhecido
    citado no texto (a Kaalia nao e Anjo, mas pede Anjos, Demonios e Dragoes).
    known_forms: {palavra no singular ou plural: tipo}.
    """
    mentioned = {known_forms[word] for word in set(re.findall(r'[a-z]+', text)) if word in known_forms}
    if not mentioned:
        return []
    found = []
    for subtype in [t for t in own_subtypes if t in mentioned] + sorted(mentioned - set(own_subtypes)):
        pattern = _tribe_patterns.get(subtype)
        if pattern is None:
            pattern = _tribe_patterns[subtype] = _tribe_pattern(subtype)
        if pattern.search(text):
            found.append(subtype)
    return found


def token_tribes(text, known_forms, skip=()):
    """Tipos de criatura das fichas que o comandante cria (Rhys cria Elfos, Gisa cria Zumbis)."""
    found = []
    for sentence in re.findall(r'creates? [^.]{0,160}?creature tokens?', text):
        for word in re.findall(r'[a-z]+', sentence):
            tribe = known_forms.get(word)
            if tribe and tribe not in skip and tribe not in found:
                found.append(tribe)
    return found


def _number(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _partner_kind(text):
    if 'choose a background' in text:
        return 'background'
    if 'friends forever' in text:
        return 'friends'
    if "doctor's companion" in text:
        return 'doctor'
    if re.search(r'partner with|partner—|partner-', text):
        return 'partner_with'
    if re.search(r"(^|\n)partner\s*($|\n|,)", text):
        return 'partner'
    return ''


def _kind(front_type, text, power):
    lowered = front_type.lower()
    if 'background' in lowered:
        return 'background'
    if 'legendary' not in lowered:
        return 'other' if 'can be your commander' in text else None
    if 'creature' in lowered:
        return 'creature'
    if ('vehicle' in lowered or 'spacecraft' in lowered) and power not in (None, ''):
        return 'vehicle'
    if 'can be your commander' in text:
        return 'planeswalker' if 'planeswalker' in lowered else 'other'
    return None


def _signature():
    stats = Card.objects.aggregate(total=Count('id'), newest=Max('id'), ranked=Count('edhrec_rank'))
    return (stats['total'], stats['newest'], stats['ranked'])


FIELDS = [
    'id', 'name', 'mana_cost', 'cmc', 'type_line', 'oracle_text', 'color_identity',
    'rarity', 'image_normal', 'power', 'toughness', 'loyalty', 'layout',
    'back_face_oracle_text', 'back_face_type_line', 'oracle_id', 'released_at',
    'edhrec_rank', 'commander_legal', 'keywords', 'price_usd', 'game_changer',
    'digital', 'is_variant', 'set_name',
]


def _print_order(row):
    """Menor = melhor impressao para mostrar."""
    released = row['released_at']
    return (
        not row['image_normal'], row['digital'], row['layout'] == 'reversible_card', row['is_variant'],
        -(released.toordinal() if released else 0), row['id'],
    )


def build_index():
    rows = Card.objects.filter(
        Q(type_line__icontains='Legendary') |
        Q(type_line__icontains='Background') |
        Q(oracle_text__icontains='can be your commander')
    ).exclude(name__startswith='A-').values(*FIELDS)

    groups = {}
    for row in rows:
        # Cartas reversiveis vem como "Nome // Nome": e a mesma carta
        faces = row['name'].split(' // ')
        name = faces[0] if len(faces) == 2 and faces[0] == faces[1] else row['name']
        groups.setdefault(name, []).append(row)

    # Tipos de criatura conhecidos: os que aparecem em pelo menos uma lenda
    known_types = set()
    for prints in groups.values():
        front = (prints[0]['type_line'] or '').split(' // ')[0]
        parts = _TYPE_SPLIT.split(front, 1)
        if len(parts) > 1 and 'creature' in parts[0].lower():
            known_types.update(word.lower() for word in parts[1].split())
    known_types -= _NOT_TRIBES
    known_forms = {}
    for word in known_types:
        known_forms[word] = word
        known_forms.setdefault(_plural(word), word)

    today = datetime.date.today()
    entries = []
    for name, prints in groups.items():
        best = min(prints, key=_print_order)
        front_type = (best['type_line'] or '').split(' // ')[0]
        raw_text = best['oracle_text'] or ''
        kind = _kind(front_type, raw_text.lower(), best['power'])
        if not kind:
            continue

        text = rules_text(name, raw_text, best['back_face_oracle_text'])
        parts = _TYPE_SPLIT.split(front_type, 1)
        subtypes = parts[1].split() if len(parts) > 1 else []
        colors = frozenset(c for c in (best['color_identity'] or '') if c in 'WUBRG')

        scores = {}
        for archetype in ARCHETYPES:
            points = score(archetype, text)
            if points:
                scores[archetype['id']] = points
        own = [s.lower() for s in subtypes] if kind == 'creature' else []
        tribes = tribal_types(text, own, known_forms)
        if tribes:
            scores['tribal'] = scores.get('tribal', 0) + 2 + min(len(tribes), 3)
        makers = token_tribes(text, known_forms, skip=tribes)
        if 'planeswalker' in front_type.lower():
            scores['superfriends'] = scores.get('superfriends', 0) + 2
        if '{X}' in (best['mana_cost'] or ''):
            scores['xspells'] = scores.get('xspells', 0) + 2
        if best['layout'] == 'transform':
            scores.setdefault('transform', 2)

        keywords = {k.strip().lower() for k in (best['keywords'] or '').split(',') if k.strip()}
        if not keywords:
            keywords = {value for value, _ in KEYWORDS if re.search(r'\b%s\b' % value, text)}

        released = [p['released_at'] for p in prints if p['released_at']]
        prices = [p['price_usd'] for p in prints if p['price_usd'] and not p['digital']]
        ranks = [p['edhrec_rank'] for p in prints if p['edhrec_rank']]
        legal_values = {p['commander_legal'] for p in prints if p['commander_legal']}
        if 'banned' in legal_values:
            legal = 'banned'
        elif 'legal' in legal_values:
            legal = 'legal'
        elif legal_values:
            legal = 'not_legal'
        else:
            legal = ''
        first = min(released) if released else None

        ordered = sorted(scores.items(), key=lambda item: -item[1])
        entries.append({
            'id': best['id'],
            'name': name,
            'search': fold(name + ' ' + front_type),
            'image': best['image_normal'],
            'mana_cost': best['mana_cost'] or '',
            'cmc': best['cmc'] or 0,
            'type_line': front_type,
            'subtypes': [s.lower() for s in subtypes],
            'tribes': tribes,
            'token_tribes': makers,
            'any_tribe': bool(_ANY_TRIBE.search(text)),
            'colors': colors,
            'identity': ''.join(c for c in 'WUBRG' if c in colors),
            'color_name': identity_name(colors),
            'power': best['power'],
            'toughness': best['toughness'],
            'loyalty': best['loyalty'],
            'power_n': _number(best['power']),
            'toughness_n': _number(best['toughness']),
            'text': text,
            'keywords': keywords,
            'rarity': best['rarity'],
            'kind': kind,
            'partner': _partner_kind(text),
            'scores': scores,
            'arch_ids': [a for a, _ in ordered],
            'rank': min(ranks) if ranks else None,
            'position': None,
            'price': min(prices) if prices else None,
            'released': first,
            'year': first.year if first else None,
            'age_days': (today - first).days if first else None,
            'legal': legal,
            'game_changer': any(p['game_changer'] for p in prints),
        })

    # Posicao entre os comandantes, pela popularidade no EDHREC
    ranked = sorted((e for e in entries if e['rank'] and e['kind'] != 'background'), key=lambda e: e['rank'])
    for position, entry in enumerate(ranked, 1):
        entry['position'] = position

    entries.sort(key=lambda e: e['name'])
    # Tribos: quantos comandantes recompensam cada tipo e quantos sao daquele tipo
    members, lords = {}, {}
    for entry in entries:
        if entry['kind'] == 'background':
            continue
        for subtype in entry['subtypes']:
            if subtype in known_types:
                members[subtype] = members.get(subtype, 0) + 1
        for tribe in entry['tribes'] + entry['token_tribes']:
            lords[tribe] = lords.get(tribe, 0) + 1
    tribes = sorted(
        ({
            'key': key, 'name': key.title(), 'pt': TRIBE_PT.get(key, ''),
            'lords': lords.get(key, 0), 'members': members.get(key, 0),
        } for key in set(members) | set(lords) if lords.get(key, 0) or members.get(key, 0) >= 2),
        key=lambda t: (-t['lords'], -t['members'], t['name']),
    )
    return {
        'entries': entries,
        'by_id': {e['id']: e for e in entries},
        'by_name': {e['name'].lower(): e for e in entries},
        'tribes': tribes,
        'tribe_keys': {t['key'] for t in tribes},
        'has_rank': bool(ranked),
        'has_price': any(e['price'] for e in entries),
        'has_dates': any(e['released'] for e in entries),
        'has_legal': any(e['legal'] for e in entries),
    }


def _code_version():
    """Muda quando as regras de deteccao mudam, para o cache em disco nao ficar velho."""
    digest = hashlib.sha1()
    for name in ('commanders.py', 'commander_archetypes.py'):
        digest.update((Path(__file__).parent / name).read_bytes())
    return digest.hexdigest()[:16]


def _cache_file():
    return Path(settings.BASE_DIR) / 'var' / 'commander-index.pickle'


def _load_saved():
    """(assinatura, indice) gravados pela ultima montagem com este mesmo codigo, ou None."""
    try:
        with open(_cache_file(), 'rb') as handle:
            saved = pickle.load(handle)
    except (OSError, EOFError, pickle.PickleError, AttributeError, ValueError):
        return None
    if saved.get('code') == _code_version():
        return saved['signature'], saved['index']
    return None


def _save(signature, index):
    try:
        path = _cache_file()
        path.parent.mkdir(exist_ok=True)
        temporary = path.with_suffix('.tmp')
        with open(temporary, 'wb') as handle:
            pickle.dump({'signature': signature, 'code': _code_version(), 'index': index}, handle, pickle.HIGHEST_PROTOCOL)
        temporary.replace(path)
    except OSError:
        pass  # sem permissao de escrita: so fica sem o atalho


def _build_and_store():
    signature = _signature()
    index = build_index()
    _save(signature, index)
    _cache.update(index=index, signature=signature, built=time.time())
    return index


def _refresh_in_background():
    """Refaz o indice sem segurar nenhuma busca: quem chega usa o indice atual."""
    if _cache.get('building'):
        return
    _cache['building'] = True

    def run():
        try:
            _build_and_store()
        except Exception:
            pass  # fica com o indice anterior e tenta de novo na proxima checagem
        finally:
            _cache['building'] = False

    threading.Thread(target=run, name='commander-index', daemon=True).start()


CHECK_EVERY = 120        # segundos entre conferencias do catalogo
REBUILD_EVERY = 600      # no maximo uma remontagem a cada 10 min (o import muda o catalogo o tempo todo)


def get_index(force=False):
    """Indice pronto.

    Montar leva varios segundos, entao ele fica em memoria e em disco. Quando o
    catalogo muda, as buscas continuam com o indice atual enquanto um novo e
    montado em segundo plano. So a primeira montagem da vida (sem nada em disco)
    acontece dentro de uma requisicao.
    """
    now = time.time()
    index = _cache['index']
    if index is not None and not force and now - _cache['checked'] < CHECK_EVERY:
        return index
    with _lock:
        if force:
            _cache['checked'] = time.time()
            return _build_and_store()
        if _cache['index'] is None:
            saved = _load_saved()
            if saved:
                _cache.update(signature=saved[0], index=saved[1], built=0.0)
        if _cache['index'] is None:
            _build_and_store()
        elif _signature() != _cache['signature'] and time.time() - _cache.get('built', 0.0) > REBUILD_EVERY:
            _refresh_in_background()
        _cache['checked'] = time.time()
        return _cache['index']


# --------------------------------------------------------------------- busca

def parse_filters(params):
    """Le os filtros da URL (QueryDict). Aceita os nomes antigos."""
    def many(name):
        return [v for v in params.getlist(name) if v]

    def number(name):
        try:
            return float(params.get(name, ''))
        except (TypeError, ValueError):
            return None

    colors = [c for c in many('color') if c in 'WUBRG']
    counts = {int(v) for v in many('nc') if v.isdigit() and int(v) <= 5}
    if 'C' in params.getlist('color'):
        counts.add(0)

    archetypes = [a for a in many('arch') if a in BY_ID]
    legacy = params.get('archetype', '')
    if legacy in BY_ID and legacy not in archetypes:
        archetypes.append(legacy)

    mana_values = {min(max(int(v), 1), 7) for v in many('mv') if v.isdigit()}
    cmc_min, cmc_max = number('cmc_min'), number('cmc_max')
    if not mana_values and (cmc_min is not None or cmc_max is not None):
        low = int(cmc_min) if cmc_min is not None else 0
        high = int(cmc_max) if cmc_max is not None else 7
        mana_values = set(range(max(low, 1), min(high, 7) + 1))

    mode = params.get('color_mode', 'include')
    sort = params.get('sort', 'auto')
    return {
        'q': params.get('q', '').strip(),
        'colors': colors,
        'color_mode': mode if mode in ('include', 'exact', 'at_most') else 'include',
        'counts': counts,
        'archetypes': archetypes,
        'arch_mode': 'any' if params.get('arch_mode') == 'any' else 'all',
        'mana_values': mana_values,
        'tribe': params.get('tribe', '').strip(),
        'tribe_mode': params.get('tribe_mode', 'both') if params.get('tribe_mode') in dict(TRIBE_MODES) else 'both',
        'keywords': [k for k in many('kw') if k in dict(KEYWORDS)],
        'kinds': [k for k in many('kind') if k in dict(KIND_OPTIONS)],
        'partner': params.get('partner', '') if params.get('partner', '') in dict(PARTNER_OPTIONS) or params.get('partner') in ('yes', 'no') else '',
        'power_min': number('pmin') if number('pmin') is not None else number('power_min'),
        'power_max': number('pmax') if number('pmax') is not None else number('power_max'),
        'tough_min': number('tmin') if number('tmin') is not None else number('tough_min'),
        'tough_max': number('tmax') if number('tmax') is not None else number('tough_max'),
        'rarity': [r for r in many('rarity') if r in RARITY_LABELS],
        'popularity': params.get('pop', '') if params.get('pop', '') in dict(POPULARITY_OPTIONS) else '',
        'price_max': number('price'),
        'era': params.get('era', '') if params.get('era', '') in dict(ERA_OPTIONS) else '',
        'text': (params.get('text') or params.get('oracle') or '').strip(),
        'game_changer': params.get('gc', '') if params.get('gc', '') in ('no', 'only') else '',
        'show_all': params.get('legal') == 'all',
        'sort': sort if sort in dict(SORT_OPTIONS) else 'auto',
    }


def _base_match(entry, f, tokens, text_terms, tribe):
    if entry['kind'] == 'background' and 'background' not in f['kinds']:
        return False
    if f['kinds'] and entry['kind'] not in f['kinds'] and not (entry['kind'] == 'other' and 'planeswalker' in f['kinds']):
        return False
    if not f['show_all'] and entry['legal'] in ('banned', 'not_legal'):
        return False
    if tokens and not all(token in entry['search'] for token in tokens):
        return False

    colors = entry['colors']
    if f['colors']:
        selected = frozenset(f['colors'])
        if f['color_mode'] == 'exact':
            if colors != selected:
                return False
        elif f['color_mode'] == 'at_most':
            if not colors <= selected:
                return False
        elif not selected <= colors:
            return False
    if f['counts'] and len(colors) not in f['counts']:
        return False

    if f['mana_values'] and min(max(int(entry['cmc']), 1), 7) not in f['mana_values']:
        return False
    if tribe:
        mode = f['tribe_mode']
        is_member = tribe in entry['subtypes']
        rewards = tribe in entry['tribes'] or tribe in entry['token_tribes']
        if mode == 'is':
            if not is_member:
                return False
        elif mode == 'lead':
            if not (rewards or entry['any_tribe']):
                return False
        elif not (is_member or rewards or entry['any_tribe']):
            return False
    if f['keywords'] and not all(k in entry['keywords'] for k in f['keywords']):
        return False

    partner = f['partner']
    if partner in ('any', 'yes'):
        if not entry['partner']:
            return False
    elif partner in ('none', 'no'):
        if entry['partner']:
            return False
    elif partner and entry['partner'] != partner:
        return False

    for key, attr, lower in (('power_min', 'power_n', True), ('power_max', 'power_n', False),
                             ('tough_min', 'toughness_n', True), ('tough_max', 'toughness_n', False)):
        limit = f[key]
        if limit is None:
            continue
        value = entry[attr]
        if value is None or (value < limit if lower else value > limit):
            return False

    if f['rarity'] and entry['rarity'] not in f['rarity']:
        return False

    popularity = f['popularity']
    if popularity:
        position = entry['position']
        if popularity == 'hidden':
            if position is not None and position <= 1000:
                return False
        elif position is None or position > int(popularity[3:]):
            return False

    if f['price_max'] is not None and (entry['price'] is None or entry['price'] > f['price_max']):
        return False

    era = f['era']
    if era:
        if entry['released'] is None:
            return False
        if era == 'classic':
            if entry['year'] >= 2015:
                return False
        elif entry['age_days'] > int(era) * 365:
            return False

    if f['game_changer'] == 'no' and entry['game_changer']:
        return False
    if f['game_changer'] == 'only' and not entry['game_changer']:
        return False
    if text_terms and not all(term in entry['text'] for term in text_terms):
        return False
    return True


def resolve_tribe(text, index):
    """Tipo de criatura digitado (ingles ou portugues, singular ou plural) -> chave do indice."""
    word = fold(text).strip()
    if not word:
        return ''
    keys = index['tribe_keys']
    if not _TRIBE_FROM_PT:
        for key, name in TRIBE_PT.items():
            _TRIBE_FROM_PT[fold(name)] = key
    candidates = [word, _TRIBE_FROM_PT.get(word, '')]
    for suffix in ('es', 's'):
        if word.endswith(suffix):
            stem = word[:-len(suffix)]
            candidates += [stem, _TRIBE_FROM_PT.get(stem, '')]
    if word.endswith('oes'):                                  # dragoes -> dragao
        candidates.append(_TRIBE_FROM_PT.get(word[:-3] + 'ao', ''))
    if word.endswith('ves'):                                  # elves, wolves
        candidates.append(word[:-3] + 'f')
    for candidate in candidates:
        if candidate and candidate in keys:
            return candidate
    close = difflib.get_close_matches(word, list(keys) + list(_TRIBE_FROM_PT), n=1, cutoff=0.8)
    if close:
        return close[0] if close[0] in keys else _TRIBE_FROM_PT[close[0]]
    return word


def tribe_tier(entry, tribe):
    """0 = da bonus a tribo, 1 = cria fichas do tipo, 2 = serve para qualquer tribo, 3 = so e do tipo."""
    if tribe in entry['tribes']:
        return 0
    if tribe in entry['token_tribes']:
        return 1
    if entry['any_tribe']:
        return 2
    return 3


def fuzzy_names(entries, query, limit=60):
    """Comandantes com nome parecido com o que foi digitado (erro de digitacao)."""
    tokens = [t for t in re.findall(r'[a-z0-9]+', fold(query)) if len(t) >= 3]
    if not tokens:
        return []
    scored = []
    for entry in entries:
        words = re.findall(r'[a-z0-9]+', fold(entry['name']))
        total = 0.0
        for token in tokens:
            best = 0.0
            for word in words:
                # compara tambem com o comeco da palavra: "syt" acha "sythis"
                for candidate in (word, word[:len(token) + 1]):
                    matcher = difflib.SequenceMatcher(None, token, candidate)
                    if matcher.quick_ratio() > best:
                        best = max(best, matcher.ratio())
            if best < 0.72:
                total = 0.0
                break
            total += best
        if total:
            scored.append((-total / len(tokens), entry['rank'] or 10 ** 9, entry['name'], entry))
    scored.sort(key=lambda item: item[:3])
    return [item[3] for item in scored[:limit]]


def search(f):
    """Devolve (lista ordenada de comandantes, contagem por estilo).

    Se o nome digitado nao bate com nada, tenta nomes parecidos e marca
    f['fuzzy'] = True.
    """
    index = get_index()
    tokens = fold(f['q']).split()
    f['fuzzy'] = False
    text_terms = [t.strip().lower() for t in re.split(r'[;,]', f['text']) if t.strip()]
    tribe = resolve_tribe(f['tribe'], index)
    f['tribe_key'] = tribe

    if tribe and tribe not in index['tribe_keys']:
        base = []          # tipo de criatura que nao existe
        tokens = []
    else:
        base = [e for e in index['entries'] if _base_match(e, f, tokens, text_terms, tribe)]
    fuzzy_order = None
    if tokens and not base:
        candidates = [e for e in index['entries'] if _base_match(e, f, [], text_terms, tribe)]
        base = fuzzy_names(candidates, f['q'])
        if base:
            f['fuzzy'] = True
            fuzzy_order = {id(e): position for position, e in enumerate(base)}

    selected = f['archetypes']
    if not selected:
        results = base
    elif f['arch_mode'] == 'any':
        results = [e for e in base if any(a in e['scores'] for a in selected)]
    else:
        results = [e for e in base if all(a in e['scores'] for a in selected)]

    # Quantos comandantes sobram se o jogador marcar cada estilo
    facet_source = base if f['arch_mode'] == 'any' else results
    facets = {}
    for entry in facet_source:
        for archetype_id in entry['scores']:
            facets[archetype_id] = facets.get(archetype_id, 0) + 1

    sort = f['sort']
    far = 10 ** 9

    def popularity(entry):
        return entry['rank'] or far

    def relevance(entry):
        # Forca nos estilos marcados, com um empurrao para os mais jogados
        points = sum(min(entry['scores'].get(a, 0), 6) for a in selected)
        if entry['rank']:
            points += 4 * max(0.0, 1 - math.log(entry['rank']) / math.log(30000))
        return -points

    if sort == 'auto' and fuzzy_order is not None:
        results = sorted(results, key=lambda e: fuzzy_order[id(e)])
    elif sort == 'auto' and tribe:
        results = sorted(results, key=lambda e: (tribe_tier(e, tribe), relevance(e) if selected else 0, popularity(e), e['name']))
    elif sort == 'auto':
        if selected:
            results = sorted(results, key=lambda e: (relevance(e), e['name']))
        elif tokens:
            first = tokens[0]
            results = sorted(results, key=lambda e: (not fold(e['name']).startswith(first), popularity(e), e['name']))
        elif index['has_rank']:
            results = sorted(results, key=lambda e: (popularity(e), e['name']))
    elif sort == 'pop':
        results = sorted(results, key=lambda e: (popularity(e), e['name']))
    elif sort == 'new':
        results = sorted(results, key=lambda e: (-(e['released'].toordinal() if e['released'] else 0), e['name']))
    elif sort == 'cmc':
        results = sorted(results, key=lambda e: (e['cmc'], popularity(e)))
    elif sort == 'cmc_desc':
        results = sorted(results, key=lambda e: (-e['cmc'], popularity(e)))
    elif sort == 'power':
        results = sorted(results, key=lambda e: (-(e['power_n'] if e['power_n'] is not None else -1), popularity(e)))
    elif sort == 'price':
        results = sorted(results, key=lambda e: (e['price'] if e['price'] is not None else far, e['name']))
    elif sort == 'price_desc':
        results = sorted(results, key=lambda e: (-(e['price'] or 0), e['name']))
    return results, facets


def suggest(query, limit=12):
    """Autocompletar de comandantes: comeca com o texto, depois contem, depois parecido."""
    index = get_index()
    folded = fold(query).strip()
    if len(folded) < 2:
        return []
    usable = [e for e in index['entries'] if e['kind'] != 'background' and e['legal'] != 'not_legal']
    tokens = folded.split()
    starts, contains = [], []
    for entry in usable:
        name = fold(entry['name'])
        if name.startswith(folded):
            starts.append(entry)
        elif all(token in name for token in tokens):
            contains.append(entry)
    by_popularity = lambda e: (e['rank'] or 10 ** 9, e['name'])  # noqa: E731
    found = sorted(starts, key=by_popularity) + sorted(contains, key=by_popularity)
    if len(found) < 3:
        seen = {id(e) for e in found}
        found += [e for e in fuzzy_names(usable, query, limit) if id(e) not in seen]
    return found[:limit]


def tribe_label(key):
    """'Elf (Elfo)' para mostrar ao jogador."""
    name = key.title()
    return '%s (%s)' % (name, TRIBE_PT[key]) if key in TRIBE_PT and TRIBE_PT[key] != name else name


def present(entry, selected=(), tribe=''):
    """Dados de um comandante prontos para o template."""
    tribe_note = ''
    if tribe:
        tier = tribe_tier(entry, tribe)
        if tier == 0:
            tribe_note = 'Dá bônus para %s' % (TRIBE_PT.get(tribe) or tribe.title())
        elif tier == 1:
            tribe_note = 'Cria fichas de %s' % (TRIBE_PT.get(tribe) or tribe.title())
        elif tier == 2:
            tribe_note = 'Serve para qualquer tribo'
        else:
            tribe_note = 'É %s, sem bônus para a tribo' % (TRIBE_PT.get(tribe) or tribe.title())
    ids = [a for a in selected if a in entry['scores']]
    ids += [a for a in entry['arch_ids'] if a not in ids]
    tags = [{'id': a, 'name': BY_ID[a]['name'], 'icon': BY_ID[a]['icon'], 'on': a in selected} for a in ids[:3]]
    price = entry['price']
    return dict(
        entry, tags=tags, more_tags=max(len(ids) - 3, 0),
        price_text=('US$ %.2f' % price).replace('.', ',') if price else '',
        tribe_text=', '.join(t.title() for t in entry['tribes'][:3]),
        tribe_note=tribe_note, tribe_tier=tribe_tier(entry, tribe) if tribe else None,
    )


def active_filters(f):
    """Filtros ligados, como fichas removiveis: [{label, name, value}]."""
    chips = []

    def add(label, name, value=''):
        chips.append({'label': label, 'name': name, 'value': str(value)})

    if f['q']:
        add('"%s"' % f['q'], 'q')
    if f['colors']:
        prefix = {'include': 'Com', 'exact': 'Exatamente', 'at_most': 'Cabe em'}[f['color_mode']]
        add('%s %s' % (prefix, identity_name(f['colors'])), 'color', '*')
    names = {0: 'Incolor', 1: 'Mono', 2: '2 cores', 3: '3 cores', 4: '4 cores', 5: '5 cores'}
    for count in sorted(f['counts']):
        add(names[count], 'nc', count)
    for archetype_id in f['archetypes']:
        add(BY_ID[archetype_id]['name'], 'arch', archetype_id)
    for value in sorted(f['mana_values']):
        add('Custo %s' % ('7+' if value == 7 else value), 'mv', value)
    if f['tribe']:
        label = tribe_label(f.get('tribe_key') or f['tribe'].lower())
        suffix = {'lead': ', só quem dá bônus', 'is': ', só quem é do tipo'}.get(f['tribe_mode'], '')
        add('Tribo: %s%s' % (label, suffix), 'tribe')
    for keyword in f['keywords']:
        add(dict(KEYWORDS)[keyword], 'kw', keyword)
    for kind in f['kinds']:
        add(dict(KIND_OPTIONS)[kind], 'kind', kind)
    if f['partner']:
        add(dict(PARTNER_OPTIONS).get(f['partner'], 'Parceria'), 'partner')
    for key, name, label in (('power_min', 'pmin', 'Poder mín.'), ('power_max', 'pmax', 'Poder máx.'),
                             ('tough_min', 'tmin', 'Resistência mín.'), ('tough_max', 'tmax', 'Resistência máx.')):
        if f[key] is not None:
            add('%s %g' % (label, f[key]), name)
    for rarity in f['rarity']:
        add(RARITY_LABELS[rarity], 'rarity', rarity)
    if f['popularity']:
        add(dict(POPULARITY_OPTIONS)[f['popularity']], 'pop')
    if f['price_max'] is not None:
        add('Até US$ %g' % f['price_max'], 'price')
    if f['era']:
        add(dict(ERA_OPTIONS)[f['era']], 'era')
    if f['text']:
        add('Texto: %s' % f['text'], 'text')
    if f['game_changer']:
        add('Sem Game Changers' if f['game_changer'] == 'no' else 'Só Game Changers', 'gc')
    if f['show_all']:
        add('Com banidas', 'legal', 'all')
    return chips
