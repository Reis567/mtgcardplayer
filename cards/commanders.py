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
from django.db import connection
from django.db.models import Count, Max, Q

from . import portugues, typo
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
    ('both', 'Líderes e lendários'), ('lead', 'Só líderes'), ('is', 'Só lendários'),
    ('wild', 'Curingas'), ('all', 'Tudo'),
]

# As tres camadas de uma busca por tribo, na ordem em que aparecem
TRIBE_SECTIONS = [
    ('lead', 'Líderes da tribo', 'líder', 'líderes'),
    ('is', 'Lendários da tribo', 'lendário', 'lendários'),
    ('wild', 'Curingas', 'curinga', 'curingas'),
]

# Nome em portugues dos tipos de criatura (a busca aceita portugues e ingles)
TRIBE_PT = {
    'human': 'Humano', 'elf': 'Elfo', 'goblin': 'Goblin', 'zombie': 'Zumbi', 'dragon': 'Dragão',
    'angel': 'Anjo', 'demon': 'Demônio', 'vampire': 'Vampiro', 'merfolk': 'Tritão', 'wizard': 'Mago',
    'warrior': 'Guerreiro', 'knight': 'Cavaleiro', 'soldier': 'Soldado', 'beast': 'Fera',
    'elemental': 'Elemental', 'spirit': 'Espírito', 'dinosaur': 'Dinossauro', 'pirate': 'Pirata',
    'cat': 'Gato', 'dog': 'Cachorro', 'bird': 'Pássaro', 'snake': 'Cobra', 'rat': 'Rato',
    'sliver': 'Sliver', 'eldrazi': 'Eldrazi', 'faerie': 'Fada', 'giant': 'Gigante',
    'treefolk': 'Arbóreo', 'fungus': 'Fungo', 'skeleton': 'Esqueleto', 'horror': 'Horror',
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
    'kavu': 'Kavu', 'leviathan': 'Leviatã', 'serpent': 'Serpente', 'octopus': 'Polvo',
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
    'djinn': 'Djinn', 'efreet': 'Efreet', 'wall': 'Barreira', 'illusion': 'Ilusão',
    'myr': 'Myr', 'drake': 'Dragonete', 'wolverine': 'Carcaju', 'crocodile': 'Crocodilo',
    'rhino': 'Rinoceronte', 'hippo': 'Hipopótamo', 'squid': 'Lula', 'jellyfish': 'Água-viva',
    'spawn': 'Cria', 'scion': 'Rebento', 'drone': 'Zangão', 'pest': 'Peste', 'army': 'Exército',
    'employee': 'Funcionário', 'child': 'Criança', 'coward': 'Covarde', 'survivor': 'Sobrevivente',
    'mole': 'Toupeira', 'bee': 'Abelha', 'elk': 'Alce', 'lion': 'Leão', 'tiger': 'Tigre',
    'weasel': 'Doninha', 'slug': 'Lesma', 'snail': 'Caracol', 'sheep': 'Ovelha', 'yeti': 'Ieti',
    'mount': 'Montaria', 'lhurgoyf': 'Lhurgoyf', 'homunculus': 'Homúnculo', 'germ': 'Germe',
    'cyclops': 'Ciclope', 'basilisk': 'Basilisco', 'gargoyle': 'Gárgula', 'harpy': 'Harpia',
    'vedalken': 'Vedalken', 'kor': 'Kor', 'kithkin': 'Kithkin', 'naga': 'Naga', 'viashino': 'Viashino',
    'azra': 'Azra', 'tiefling': 'Tiferino', 'time lord': 'Senhor do Tempo', 'dalek': 'Dalek',
    'cyberman': 'Cyberman', 'astartes': 'Astartes', 'necron': 'Necron', 'tyranid': 'Tirânida',
    'inkling': 'Tintídeo', 'fractal': 'Fractal', 'weird': 'Esquisito', 'horse ': 'Cavalo',
}
TRIBE_PT.pop('horse ')

# Jeitos comuns de chamar a tribo que nao sao o nome oficial
TRIBE_ALIASES = {
    'fractius': 'sliver', 'felino': 'cat', 'gata': 'cat', 'cao': 'dog', 'cachorra': 'dog', 'ave': 'bird',
    'serpente marinha': 'serpent', 'sereia': 'merfolk', 'tritoes': 'merfolk', 'ent': 'treefolk',
    'arvore': 'treefolk', 'feiticeiro': 'wizard', 'bruxa': 'warlock', 'elfa': 'elf', 'dino': 'dinosaur',
    'rex': 'dinosaur', 'saproling': 'saproling', 'fungos': 'fungus', 'cogumelo': 'fungus', 'morto-vivo': 'zombie',
    'morto vivo': 'zombie', 'zombi': 'zombie', 'ladrao': 'rogue', 'sacerdote': 'cleric', 'padre': 'cleric',
    'guerreira': 'warrior', 'fera': 'beast', 'besta': 'beast', 'macaco': 'ape', 'coelha': 'rabbit', 'ratazana': 'rat',
    'lobisomen': 'werewolf', 'esqueleto': 'skeleton', 'caveira': 'skeleton', 'demonio': 'demon', 'diabo': 'devil',
    'anjo': 'angel', 'fantasma': 'spirit', 'espectro': 'specter', 'robo': 'robot', 'alien': 'alien', 'et': 'alien',
    'sapo': 'frog', 'ra': 'frog', 'urso': 'bear', 'cavalo': 'horse', 'peixe': 'fish', 'polvo': 'octopus',
    'tubarao': 'shark', 'cobra': 'snake', 'naja': 'snake', 'serpente': 'snake', 'vorme': 'wurm', 'verme': 'worm',
    'gnomo': 'gnome', 'duende': 'goblin', 'ogro': 'ogre', 'gigante': 'giant', 'ciclope': 'cyclops',
    'hobbit': 'halfling', 'pequenino': 'halfling', 'toptero': 'thopter', 'construto': 'construct',
    'planta': 'plant', 'muralha': 'wall', 'parede': 'wall', 'barreira': 'wall', 'deus': 'god', 'deusa': 'god',
    'ofidio': 'snake', 'pirata': 'pirate', 'vampira': 'vampire', 'maga': 'wizard', 'humana': 'human', 'soldada': 'soldier',
}

# Tribos classicas, na ordem em que aparecem no seletor
CLASSIC_TRIBES = [
    'elf', 'goblin', 'zombie', 'vampire', 'dragon', 'human', 'merfolk', 'wizard', 'angel', 'demon',
    'dinosaur', 'sliver', 'knight', 'soldier', 'warrior', 'spirit', 'elemental', 'cat', 'pirate', 'ninja',
    'faerie', 'squirrel', 'wolf', 'eldrazi',
    'samurai', 'werewolf', 'cleric', 'rogue', 'bird', 'rat', 'dog', 'hydra', 'ally', 'skeleton',
    'fungus', 'saproling', 'dwarf', 'giant', 'treefolk', 'beast', 'god', 'snake', 'insect', 'spider',
    'phyrexian', 'artificer', 'shaman', 'druid', 'horror', 'kraken', 'thopter', 'myr',
]
CLASSIC_FIRST = 12      # quantas aparecem antes do "mais tribos"

_PT_PLURALS = {
    'cão': 'cães', 'cidadão': 'cidadãos', 'deus': 'deuses', 'trol': 'trols', 'golem': 'golens',
    'eldrazi': 'eldrazi', 'sliver': 'slivers', 'kavu': 'kavus', 'myr': 'myr', 'kor': 'kor',
    'lobisomem': 'lobisomens', 'homem': 'homens', 'herói': 'heróis', 'djinn': 'djinns',
}


def pt_plural(name):
    """Plural em portugues do nome de uma tribo ('Dragão' -> 'Dragões')."""
    lowered = name.lower()
    if lowered in _PT_PLURALS:
        plural = _PT_PLURALS[lowered]
    elif lowered.endswith('ão'):
        plural = lowered[:-2] + 'ões'
    elif lowered.endswith('ês'):
        plural = lowered[:-2] + 'eses'
    elif lowered.endswith(('al', 'el', 'ol', 'ul')):
        plural = lowered[:-1] + 'is'
    elif lowered.endswith('m'):
        plural = lowered[:-1] + 'ns'
    elif lowered.endswith(('r', 'z')):
        plural = lowered + 'es'
    elif lowered.endswith(('s', 'x')):
        plural = lowered
    else:
        plural = lowered + 's'
    return name[0] + plural[1:] if name[:1].isupper() else plural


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
    'eldrazi': 'eldrazi', 'kithkin': 'kithkin', 'vedalken': 'vedalken', 'kor': 'kor', 'myr': 'myr',
    'treefolk': 'treefolk', 'moonfolk': 'moonfolk', 'samurai': 'samurai', 'viashino': 'viashino',
    'aven': 'aven', 'nephilim': 'nephilim', 'efreet': 'efreet', 'kavu': 'kavu', 'oni': 'oni',
    'kirin': 'kirin', 'deer': 'deer', 'squid': 'squid', 'jellyfish': 'jellyfish', 'starfish': 'starfish',
    'hero': 'heroes', 'homunculus': 'homunculi', 'goose': 'geese', 'child': 'children',
    'cyberman': 'cybermen', 'astartes': 'astartes', 'custodes': 'custodes', 'zubera': 'zubera',
    'thalakos': 'thalakos', 'soltari': 'soltari', 'dauthi': 'dauthi', 'naga': 'naga', 'leech': 'leeches',
}
# Plurais alternativos que o texto das cartas tambem usa
_EXTRA_PLURALS = {'elfs': 'elf', 'dwarfs': 'dwarf', 'funguses': 'fungus', 'merfolks': 'merfolk', 'eldrazis': 'eldrazi'}

# Palavras do tipo que tambem sao texto de regras comum
_NOT_TRIBES = {
    'equipment', 'aura', 'time', 'lord', 'saga', 'vehicle', 'background', 'elder', 'and', 'the', 'of', 'or',
    'food', 'clue', 'treasure', 'blood', 'shrine', 'island', 'forest', 'swamp', 'mountain', 'plains',
    'spacecraft', 'room', 'class', 'curse', 'role', 'case', 'head', 'ship', 'art', 'lady', 'proper',
    'locus', 'champion', 'designer', 'carrier', 'processor', 'etiquette', 'gus', 'qu', 'armored', 'mystic',
}
# Tipos que quase so existem em fichas (nao aparecem no catalogo de cartas)
_TOKEN_TYPES = {
    'saproling', 'thopter', 'servo', 'germ', 'spawn', 'scion', 'pest', 'inkling', 'fractal', 'pentavite',
    'tetravite', 'triskelavite', 'camarid', 'caribou', 'graveborn', 'deserter', 'splinter', 'sand',
    'reflection', 'prism', 'army', 'golem', 'myr', 'construct', 'citizen', 'drone', 'egg', 'servo',
}

_ANY_TRIBE = re.compile(
    r'chosen (creature )?type|choose a creature type|shares? (a|at least one) creature type|'
    r'\bchangeling\b|creature type of your choice|is every creature type|are every creature type'
)

_TESTING = bool(getattr(settings, 'TESTING', False))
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
    """Regex que diz se o texto trata um tipo de criatura como tribo.

    Vale o plural solto ("Elves you control", "other Zombies") e o singular em
    contexto ("another Elf", "Elf spells", "Goblin card", "non-Human"). Nao vale
    o tipo de uma ficha criada ("create a Zombie creature token"): isso fica em
    token_tribes.
    """
    plural = re.escape(_plural(word))
    escaped = re.escape(word)
    not_token = r'(?! (?:creature )?tokens?\b)'
    pattern = (
        r'\b(?:other|another|each|every|nontoken|target|a|an|legendary|attacking|tapped|untapped|equip) ' + escaped + r'\b' + not_token +
        r'|\b' + escaped + r' (?:you control|you own|spells?|cards?|creatures?' + not_token + r'|permanents?|sources?|offering)'
        r'|\b' + escaped + r',? (?:or|and) (?:[a-z]+ ){1,2}(?:cards?|spells?)'
    )
    if plural != escaped:
        pattern = r'\b' + plural + r'\b' + not_token + '|' + pattern
    return re.compile(pattern)


_tribe_patterns = {}
# "Angel, Demon, or Dragon": se um tipo da lista vale, os vizinhos tambem valem
_TYPE_LIST = re.compile(r'[a-z]+(?:, [a-z]+)*,? (?:and/or|or|and) [a-z]+')
# Trecho que so descreve a ficha criada: "create a 1/1 green Elf Warrior creature token"
_TOKEN_CLAUSE = re.compile(r"(?:[a-z0-9/*,'-]+ ){0,6}(?:creature )?tokens?")
# "becomes a Vampire in addition to its other types", "except it's a 4/4 black Zombie"
_BECOMES = re.compile(r"([a-z0-9/*' ]{3,60}) in addition to (?:its|their) other (?:creature )?types|except (?:it's|they're) ([a-z0-9/*' ]{3,60})")

# Trechos em que o tipo aparece como alvo ou inimigo, nao como tribo a favor
_HOSTILE = re.compile(
    r"can't be blocked (?:by|except by) [a-z ,/-]+|protection from [a-z ,]+|destroy (?:all|each|target) [a-z-]+|"
    r"opponent casts an? [a-z]+(?: or [a-z]+)? spell|whenever an? [a-z]+ deals (?:combat )?damage to you|"
    r"if (?:he|she|it|they) (?:wasn't|isn't|weren't|aren't) an? [a-z]+"
)

# Tribos que andam juntas: quem e de uma e recompensa a outra lidera as duas
RELATED_TRIBES = {
    'fungus': ('saproling',), 'eldrazi': ('spawn', 'scion', 'drone'), 'werewolf': ('wolf',), 'wolf': ('werewolf',),
    'thopter': ('artificer',), 'artificer': ('thopter', 'servo', 'construct'), 'saproling': ('fungus',),
}


def tribal_types(text, own_subtypes, known_forms):
    """Tipos de criatura que o texto do comandante recompensa.

    Considera os tipos do proprio comandante e qualquer outro tipo conhecido
    citado no texto (a Kaalia nao e Anjo, mas pede Anjos, Demonios e Dragoes).
    known_forms: {palavra no singular ou plural: tipo}.
    """
    words = set(re.findall(r'[a-z]+', text))
    mentioned = {known_forms[word] for word in words if word in known_forms}
    if not mentioned:
        return []
    text = _HOSTILE.sub(' ', text)
    found = []
    for subtype in [t for t in own_subtypes if t in mentioned] + sorted(mentioned - set(own_subtypes)):
        pattern = _tribe_patterns.get(subtype)
        if pattern is None:
            pattern = _tribe_patterns[subtype] = _tribe_pattern(subtype)
        if pattern.search(text):
            found.append(subtype)
        elif subtype in own_subtypes and re.search(r'\bnon-?%s\b' % re.escape(subtype), text):
            found.append(subtype)       # "non-Vampire" num Vampiro: separa a tribo do resto
    if found and len(mentioned) > len(found):
        outside = _TOKEN_CLAUSE.sub(' ', text)
        for listing in _TYPE_LIST.findall(outside):
            types = [known_forms[w] for w in re.findall(r'[a-z]+', listing) if w in known_forms]
            if len(types) >= 2 and any(t in found for t in types):
                found += [t for t in types if t not in found]
    return found


def token_tribes(text, known_forms, skip=()):
    """Tipos das fichas que o comandante cria ou em que transforma criaturas.

    Rhys cria Elfos, Gisa cria Zumbis, Olivia transforma em Vampiro.
    """
    found = []
    # so as palavras entre o "create" e "creature token": o que vem antes e condicao
    pieces = [re.split(r'\bcreates?\b', clause)[-1] for clause in _TOKEN_CLAUSE.findall(text)]
    for groups in _BECOMES.findall(text):
        pieces += [' '.join(part.split()[-4:]) for part in groups if part]
    for piece in pieces:
        for word in re.findall(r'[a-z]+', piece):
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

    # Tipos de criatura conhecidos: os das lendas, os que aparecem em varias
    # cartas do catalogo e os que so existem em fichas
    legend_types = set()
    for prints in groups.values():
        front = (prints[0]['type_line'] or '').split(' // ')[0]
        parts = _TYPE_SPLIT.split(front, 1)
        if len(parts) > 1 and 'creature' in parts[0].lower():
            legend_types.update(word.lower() for word in parts[1].split())
    seen = {}
    for type_line in Card.objects.filter(type_line__contains='Creature').values_list('type_line', flat=True).distinct():
        parts = _TYPE_SPLIT.split(type_line.split(' // ')[0], 1)
        if len(parts) > 1 and 'creature' in parts[0].lower():
            for word in set(parts[1].lower().split()):
                seen[word] = seen.get(word, 0) + 1
    known_types = legend_types | {word for word, count in seen.items() if count >= 3} | _TOKEN_TYPES
    known_types = {word for word in known_types if word.isalpha() and len(word) > 1} - _NOT_TRIBES
    legend_types &= known_types
    known_forms = {}
    for word in known_types:
        known_forms[word] = word
    for word in known_types:
        known_forms.setdefault(_plural(word), word)
    for form, word in _EXTRA_PLURALS.items():
        if word in known_types:
            known_forms.setdefault(form, word)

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
    # Tribos: para cada tipo, quantos comandantes lideram e quantos so sao do tipo
    leaders, members = {}, {}
    wild = 0
    for entry in entries:
        if entry['kind'] == 'background' or entry['legal'] in ('banned', 'not_legal'):
            continue
        if entry['any_tribe']:
            wild += 1
        own = set(entry['subtypes']) & known_types
        for tribe in set(entry['tribes']) | set(entry['token_tribes']) | own:
            if tribe_section(entry, tribe) == 'lead':
                leaders[tribe] = leaders.get(tribe, 0) + 1
            else:
                members[tribe] = members.get(tribe, 0) + 1
    tribes = []
    forms = {}
    for key in set(members) | set(leaders):
        pt = TRIBE_PT.get(key, '')
        name = key.title()
        lead, plain = leaders.get(key, 0), members.get(key, 0)
        tribes.append({
            'key': key, 'name': name, 'pt': pt, 'label': pt or name, 'plural': pt_plural(pt) if pt else _plural(key).title(),
            'lords': lead, 'members': plain, 'total': lead + plain,
        })
        for form in (key, _plural(key), pt, pt_plural(pt) if pt else ''):
            if form:
                forms.setdefault(fold(form), key)
    for form, key in list(_EXTRA_PLURALS.items()) + list(TRIBE_ALIASES.items()):
        if key in leaders or key in members:
            forms.setdefault(fold(form), key)
    tribes.sort(key=lambda t: (-t['total'], -t['lords'], t['name']))
    return {
        'entries': entries,
        'by_id': {e['id']: e for e in entries},
        'by_name': {e['name'].lower(): e for e in entries},
        'tribes': tribes,
        'tribe_keys': {t['key'] for t in tribes},
        'tribe_by_key': {t['key']: t for t in tribes},
        'tribe_forms': forms,
        'wild_count': wild,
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
    if _TESTING:
        return None  # nos testes o catalogo e o do teste, nunca o do disco
    try:
        with open(_cache_file(), 'rb') as handle:
            saved = pickle.load(handle)
    except (OSError, EOFError, pickle.PickleError, AttributeError, ValueError):
        return None
    # Indice vazio nunca vale: e resto de um banco sem cartas (os testes gravavam um aqui), e quem
    # abrisse o site com ele veria "0 comandantes" ate a remontagem terminar
    if saved.get('code') == _code_version() and saved['index'].get('entries'):
        return saved['signature'], saved['index']
    return None


def _save(signature, index):
    if _TESTING or not index['entries']:
        return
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
    done = _cache['done'] = threading.Event()

    def run():
        try:
            _build_and_store()
        except Exception:
            pass  # fica com o indice anterior e tenta de novo na proxima checagem
        finally:
            _cache['building'] = False
            done.set()
            connection.close()

    threading.Thread(target=run, name='commander-index', daemon=True).start()


def ready():
    """Ha indice para usar agora? Se nao ha, comeca a montar em segundo plano e devolve False.

    Para as telas que preferem dizer "preparando" a segurar a pagina os segundos da primeira
    montagem. Quem precisa do indice de qualquer jeito chama get_index, que espera.
    """
    if _cache['index'] is not None or _TESTING:
        return True
    with _lock:
        if _cache['index'] is None and not _cache.get('building'):
            saved = _load_saved()
            if saved:
                _cache.update(signature=saved[0], index=saved[1], built=0.0)
            else:
                _refresh_in_background()
        return _cache['index'] is not None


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
        if _cache['index'] is None and _cache.get('building'):
            _cache['done'].wait(120)  # ja esta sendo montado: esperar custa menos que montar dois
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
        'tribe_mode': params.get('tribe_mode') if params.get('tribe_mode') in dict(TRIBE_MODES) else 'both',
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
    if tokens and not all(token in entry['search'] for token in tokens) and entry['name'] not in f.get('pt_names', ()):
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
    if tribe and tribe_section(entry, tribe) is None:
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
    # PORTUGUES: cada trecho vale no texto em ingles ou no texto traduzido
    if text_terms and not all(term in entry['text'] or entry['name'] in f.get('pt_texts', {}).get(term, ()) for term in text_terms):
        return False
    return True


def resolve_tribe(text, index):
    """Tipo de criatura digitado -> chave do indice, ou '' se nao existe.

    Aceita portugues e ingles, singular e plural, com ou sem acento, apelidos
    ("gato", "ent", "sereia") e pequenos erros de digitacao.
    """
    word = ' '.join(fold(text).split())
    if not word:
        return ''
    forms = index['tribe_forms']
    if word in forms:
        return forms[word]
    candidates = []
    for suffix, swap in (('oes', 'ao'), ('aes', 'ao'), ('ais', 'al'), ('eis', 'el'), ('ns', 'm'), ('ies', 'y'),
                         ('ves', 'f'), ('es', ''), ('s', ''), ('a', 'o'), ('as', 'o')):
        if word.endswith(suffix) and len(word) > len(suffix):
            candidates.append(word[:-len(suffix)] + swap)
    for candidate in candidates:
        if candidate in forms:
            return forms[candidate]
    if len(word) >= 4:
        close = difflib.get_close_matches(word, forms, n=1, cutoff=0.78 if len(word) >= 6 else 0.85)
        if close:
            return forms[close[0]]
    return ''


def tribe_suggestions(text, index, limit=5):
    """Tribos de nome parecido com o que foi digitado, para quando nada bate."""
    word = ' '.join(fold(text).split())
    if not word:
        return []
    forms = index['tribe_forms']
    keys = []
    for form in [f for f in forms if f.startswith(word[:3])] + difflib.get_close_matches(word, forms, n=8, cutoff=0.55):
        if forms[form] not in keys:
            keys.append(forms[form])
    by_key = index['tribe_by_key']
    return sorted((by_key[k] for k in keys), key=lambda t: -t['total'])[:limit]


def tribe_section(entry, tribe):
    """Camada do comandante numa busca por tribo.

    'lead' = da bonus, busca, barateia ou cria fichas do tipo (ou e do tipo e
    serve a qualquer tribo); 'is' = e do tipo, mas o texto nao recompensa a
    tribo; 'wild' = serve para qualquer tribo; None = nao tem a ver.
    """
    if tribe in entry['tribes'] or tribe in entry['token_tribes']:
        return 'lead'
    if tribe in entry['subtypes']:
        if entry['any_tribe']:
            return 'lead'
        related = RELATED_TRIBES.get(tribe)
        if related and any(r in entry['tribes'] or r in entry['token_tribes'] for r in related):
            return 'lead'
        return 'is'
    if entry['any_tribe']:
        return 'wild'
    return None


_SECTION_ORDER = {'lead': 0, 'is': 1, 'wild': 2}


def tribe_names(key, index=None):
    """(singular, plural) da tribo para mostrar ao jogador."""
    info = (index or get_index())['tribe_by_key'].get(key)
    if info:
        return info['label'], info['plural']
    name = TRIBE_PT.get(key) or key.title()
    return name, pt_plural(name)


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
    f['fuzzy'] = True. Com tribo, guarda em f: 'tribe_key', 'tribe_counts'
    (quantos em cada camada, ja com os outros filtros) e 'tribe_unknown'.
    """
    index = get_index()
    tokens = fold(f['q']).split()
    f['fuzzy'] = False
    text_terms = [t.strip().lower() for t in re.split(r'[;,]', f['text']) if t.strip()]
    # PORTUGUES: comandantes que batem pelo nome ou pelo texto em portugues (nomes em ingles)
    close = {name: place for place, name in portugues.names_en(f['q'])} if tokens else {}
    f['pt_names'] = set(close)
    f['pt_texts'] = {term: set(portugues.text_rows(term).values_list('name_en', flat=True)) for term in text_terms}
    tribe = resolve_tribe(f['tribe'], index)
    f['tribe_key'] = tribe
    f['tribe_unknown'] = bool(f['tribe']) and not tribe
    f['tribe_counts'] = {'lead': 0, 'is': 0, 'wild': 0}

    if f['tribe_unknown']:
        base = []          # tipo de criatura que nao existe
        tokens = []
    else:
        base = [e for e in index['entries'] if _base_match(e, f, tokens, text_terms, tribe)]
    fuzzy_order = None
    if tokens and not base:
        candidates = [e for e in index['entries'] if _base_match(e, f, [], text_terms, tribe)]
        base = near_names(candidates, f['q'], 60)       # PORTUGUES
        if base:
            f['fuzzy'] = True
            fuzzy_order = {id(e): position for position, e in enumerate(base)}

    selected = f['archetypes']
    if not selected:
        passes = lambda e: True                                             # noqa: E731
    elif f['arch_mode'] == 'any':
        passes = lambda e: any(a in e['scores'] for a in selected)          # noqa: E731
    else:
        passes = lambda e: all(a in e['scores'] for a in selected)          # noqa: E731

    sections = None
    if tribe:
        sections = {id(e): tribe_section(e, tribe) for e in base}
        counts = f['tribe_counts']
        for entry in base:
            if passes(entry):
                counts[sections[id(entry)]] += 1
        mode = f['tribe_mode']
        if mode == 'both':
            base = [e for e in base if sections[id(e)] != 'wild']
        elif mode != 'all':
            base = [e for e in base if sections[id(e)] == mode]

    results = [e for e in base if passes(e)]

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
        order = lambda e: (fuzzy_order[id(e)],)                              # noqa: E731
    elif sort == 'auto' and tribe:
        order = lambda e: (relevance(e) if selected else 0, popularity(e), e['name'])   # noqa: E731
    elif sort == 'auto':
        if selected:
            order = lambda e: (relevance(e), e['name'])                      # noqa: E731
        elif tokens:
            first = tokens[0]
            order = lambda e: (close.get(e['name'], 9) != 0, not fold(e['name']).startswith(first) and close.get(e['name'], 9) > 1, popularity(e), e['name'])  # noqa: E731
        elif index['has_rank']:
            order = lambda e: (popularity(e), e['name'])                     # noqa: E731
        else:
            order = None
    elif sort == 'pop':
        order = lambda e: (popularity(e), e['name'])                         # noqa: E731
    elif sort == 'new':
        order = lambda e: (-(e['released'].toordinal() if e['released'] else 0), e['name'])  # noqa: E731
    elif sort == 'cmc':
        order = lambda e: (e['cmc'], popularity(e))                          # noqa: E731
    elif sort == 'cmc_desc':
        order = lambda e: (-e['cmc'], popularity(e))                         # noqa: E731
    elif sort == 'power':
        order = lambda e: (-(e['power_n'] if e['power_n'] is not None else -1), popularity(e))  # noqa: E731
    elif sort == 'price':
        order = lambda e: (e['price'] if e['price'] is not None else far, e['name'])     # noqa: E731
    elif sort == 'price_desc':
        order = lambda e: (-(e['price'] or 0), e['name'])                    # noqa: E731
    else:
        order = None

    if sections is not None:
        # As camadas nunca se misturam: a ordenacao escolhida vale dentro de cada uma
        rank = lambda e: _SECTION_ORDER[sections[id(e)]]                     # noqa: E731
        results = sorted(results, key=(lambda e: (rank(e),) + order(e)) if order else rank)
    elif order:
        results = sorted(results, key=order)
    return results, facets


def tribe_summary(f, index=None):
    """Resumo da tribo escolhida para o cabecalho dos resultados, ou None sem tribo."""
    if not f.get('tribe'):
        return None
    index = index or get_index()
    if f.get('tribe_unknown') or not f.get('tribe_key'):
        return {
            'unknown': True, 'typed': f['tribe'],
            'suggestions': [{'label': t['label'], 'name': t['name'], 'total': t['total']}
                            for t in tribe_suggestions(f['tribe'], index)],
        }
    key = f['tribe_key']
    singular, plural = tribe_names(key, index)
    counts = dict(f.get('tribe_counts') or {})
    counts['total'] = sum(counts.get(k, 0) for k in ('lead', 'is', 'wild'))
    counts['both'] = counts.get('lead', 0) + counts.get('is', 0)
    return {
        'unknown': False, 'key': key, 'name': singular, 'plural': plural, 'en': key.title(),
        'mode': f['tribe_mode'], 'counts': counts,
    }


def section_head(section, tribe, count, index=None):
    """Titulo e explicacao de uma camada, para o cabecalho dentro da lista."""
    singular, plural = tribe_names(tribe, index)
    if section == 'lead':
        return {'id': 'lead', 'icon': 'crown', 'title': 'Líderes da tribo', 'count': count,
                'text': 'Dão bônus, buscam, barateiam ou criam fichas de %s. Nem todos são %s: o que conta é recompensar a tribo.' % (singular, plural)}
    if section == 'is':
        return {'id': 'is', 'icon': 'paw-print', 'title': 'Lendários da tribo', 'count': count,
                'text': 'São %s, mas o texto não recompensa a tribo. Lideram pelo que fazem, ou entram nas 99.' % plural}
    return {'id': 'wild', 'icon': 'shuffle', 'title': 'Curingas', 'count': count,
            'text': 'Não são %s: servem para qualquer tribo, porque deixam você escolher o tipo ou contam como todos.' % plural}


# Palavras que o jogador digita -> estilo de cards.commander_archetypes (alem dos nomes dos proprios planos)
STYLE_WORDS = {
    'encantamento': 'enchantress', 'enchantment': 'enchantress', 'cemiterio': 'graveyard', 'graveyard': 'graveyard', 'reanimator': 'reanimator',
    'reanimar': 'reanimator', 'sacrificio': 'aristocrats', 'aristocrats': 'aristocrats', 'ficha': 'tokens', 'token': 'tokens',
    'marcador': 'counters', 'marcadore': 'counters', 'counter': 'counters', 'artefato': 'artifacts', 'artifact': 'artifacts',
    'equipamento': 'equipment', 'equipment': 'equipment', 'voltron': 'voltron', 'magica': 'spellslinger', 'magia': 'spellslinger',
    'spellslinger': 'spellslinger', 'terreno': 'lands', 'land': 'lands', 'landfall': 'lands', 'vida': 'lifegain', 'lifegain': 'lifegain',
    'mill': 'mill', 'triturar': 'mill', 'descarte': 'discard', 'discard': 'discard', 'roubar': 'theft', 'roubo': 'theft', 'theft': 'theft',
    'veneno': 'infect', 'infect': 'infect', 'poison': 'infect', 'blink': 'blink', 'stax': 'stax', 'prisao': 'pillowfort', 'pillowfort': 'pillowfort',
    'caos': 'chaos', 'chaos': 'chaos', 'tesouro': 'treasure', 'treasure': 'treasure', 'planeswalker': 'superfriends', 'superfriend': 'superfriends',
    'veiculo': 'vehicles', 'vehicle': 'vehicles', 'tribal': 'tribal', 'ramp': 'ramp', 'rampa': 'ramp', 'compra': 'draw', 'draw': 'draw',
    'clone': 'clones', 'copia': 'clones', 'voadore': 'flyers', 'voador': 'flyers', 'storm': 'storm', 'combo': 'combo', 'politica': 'politics',
    'monarca': 'monarch', 'saga': 'sagas', 'aura': 'auras', 'wheel': 'wheels', 'burn': 'burn', 'controle': 'control', 'control': 'control',
    'energia': 'energy', 'energy': 'energy', 'proliferar': 'proliferate', 'proliferate': 'proliferate', 'aggro': 'aggro', 'lendaria': 'legends',
    'cascata': 'cascade', 'cascade': 'cascade', 'masmorra': 'dungeon', 'dungeon': 'dungeon', 'goad': 'goad', 'ninjutsu': 'saboteur',
}
_names_ready = {'built': None, 'rows': [], 'words': {}}


def _name_rows(index):
    """[(comandante, nome sem acento, palavras)] e {palavra: posicoes}, prontos uma vez por indice."""
    if _names_ready['built'] is not index['entries']:
        rows, words = [], {}
        for entry in index['entries']:
            if entry['kind'] == 'background' or entry['legal'] == 'not_legal':
                continue
            name = fold(entry['name'])
            parts = re.findall(r'[a-z0-9]+', name.replace("'", ''))
            for part in parts:
                words.setdefault(part, []).append(len(rows))
            rows.append((entry, name, parts, ''.join(parts)))
        _names_ready.update(built=index['entries'], rows=rows, words=words)
    return _names_ready['rows'], _names_ready['words']


def _similar_words(token, words, cutoff=0.72):
    """{palavra dos nomes: semelhanca} para um termo digitado errado."""
    matcher = difflib.SequenceMatcher(None, '', token)   # o segundo texto fica pronto: comparar varios e rapido
    found = {}
    for word in words:
        best = 0.0
        for candidate, cut in ((word, 0.0), (word[:len(token) + 1], 0.06)):
            if cut and candidate == word:
                continue
            if 2.0 * min(len(candidate), len(token)) / (len(candidate) + len(token)) < cutoff:
                continue
            matcher.set_seq1(candidate)
            if matcher.quick_ratio() >= cutoff:
                best = max(best, matcher.ratio() - cut)
        if best >= cutoff:
            found[word] = best
    return found


def _word_means(token, index):
    """(tribo, estilo, cores) que uma palavra digitada quer dizer; vazio no que nao for."""
    forms = index['tribe_forms']
    singular = token[:-1] if token.endswith('s') and len(token) > 3 else token
    tribe = resolve_tribe(token, index) if token in forms or singular in forms or len(token) >= 5 else ''
    if tribe and token not in forms and singular not in forms:
        # Palavra parecida com tribo so vale quando muda o fim (plural em portugues), nao por erro de digitacao
        tribe = tribe if any(form[:4] == token[:4] for form in forms if forms[form] == tribe) else ''
    style = STYLE_WORDS.get(token) or STYLE_WORDS.get(singular) or ''
    colors = next((key for key, name in IDENTITY_NAMES.items() if fold(name) == token), None)
    return tribe, style, colors


def _by_portuguese(query, index, limit):
    """Comandantes pelo nome em portugues, quando o app tem esses nomes (cards.portugues)."""
    try:
        from . import portugues
        ids = portugues.match_names(query, 900)       # os comandantes podem vir depois de muitas cartas
    except Exception:  # noqa: BLE001 - sem os nomes em portugues a busca segue pelos em ingles
        return []
    order = {str(oracle): place for place, oracle in enumerate(ids)}
    found = {}
    for card_id, oracle in Card.objects.filter(oracle_id__in=ids).values_list('id', 'oracle_id'):
        entry = index['by_id'].get(card_id)
        if entry is not None:
            found.setdefault(id(entry), (order[str(oracle)], entry))
    return [entry for _, entry in sorted(found.values(), key=lambda pair: pair[0])]


def suggest(query, limit=12):
    """Comandantes para o que foi digitado: nome, nome em portugues, tribo ("elfos"), estilo ("cemiterio"), cor
    ("golgari"), e misturas ("yuriko ninja", "elfos verde"). Erro de digitacao no nome por ultimo.
    """
    return [entry for entry, _ in suggest_why(query, limit)]


def suggest_why(query, limit=12):
    """[(comandante, por que apareceu)]; o motivo e vazio quando foi pelo nome."""
    index = get_index()
    folded = ' '.join(fold(query).split())
    if len(folded) < 2:
        return []
    rows, words = _name_rows(index)
    tokens = re.findall(r'[a-z0-9]+', folded.replace("'", ''))
    if not tokens:
        return []
    glued = ''.join(tokens)
    means = {token: _word_means(token, index) if len(token) >= 3 else ('', '', None) for token in tokens}
    groups = []
    for entry, name, parts, joined in rows:
        if name.startswith(folded):
            groups.append((0, entry, ''))
            continue
        kind = means[tokens[0]] if len(tokens) == 1 else ('', '', None)
        if all(any(part.startswith(token) for part in parts) for token in tokens) and (
                not kind[0] or tribe_section(entry, kind[0]) == 'lead'):
            groups.append((1, entry, ''))
            continue
        if len(glued) >= 4 and glued in joined:
            groups.append((1, entry, ''))
            continue
        why, named = [], 0
        for token in tokens:
            tribe, style, colors = means[token]
            if len(token) >= 3 and any(part.startswith(token) for part in parts):
                named += 1
            elif tribe and tribe_section(entry, tribe) in ('lead', 'is'):
                why.append((0 if tribe_section(entry, tribe) == 'lead' else 1, 'Tribo: ' + tribe_names(tribe, index)[1]))
            elif style and entry['scores'].get(style, 0) >= 3:
                why.append((0, 'Estilo: ' + BY_ID[style]['name']))
            elif colors is not None and entry['colors'] == colors:
                why.append((0, IDENTITY_NAMES[colors]))
            else:
                break
        else:
            groups.append((4 if kind[0] and named else 2 if named else 3 + max(place for place, _ in why), entry, ', '.join(text for _, text in why)))
            continue
        if all(token in name for token in tokens):
            groups.append((5, entry, ''))
    best = min((group for group, _, _ in groups), default=9)
    groups.sort(key=lambda row: (row[0], row[1]['rank'] or 10 ** 9, row[1]['name']))
    found = [(entry, why) for _, entry, why in groups]
    seen = {id(entry) for entry, _ in found}
    if best > 1:
        extra = [(entry, '') for entry in _by_portuguese(query, index, limit) if id(entry) not in seen]
        seen |= {id(entry) for entry, _ in extra}
        found = extra + found if best > 2 else found + extra
    # Nome digitado errado: so quando nada bateu de verdade
    if best >= 5 or not found:
        # PORTUGUES: as duas linguas, a letra trocada e o espaco esquecido (cards.typo)
        close = {entry['name']: entry for entry, _, _, _ in rows}
        extra = [(close[name], 'Nome parecido') for name in typo.closest(query, limit, close) if id(close[name]) not in seen]
        seen |= {id(entry) for entry, _ in extra}
        found = extra + found
        scored = {}
        long = [token for token in tokens if len(token) >= 3]
        for token in long:
            for word, value in _similar_words(token, words).items():
                for place in words[word]:
                    scored.setdefault(place, {})[token] = max(value, scored.get(place, {}).get(token, 0))
        close = [(-sum(hits.values()), rows[place][0]) for place, hits in scored.items() if len(hits) == len(long)]
        close.sort(key=lambda pair: (pair[0], pair[1]['rank'] or 10 ** 9, pair[1]['name']))
        found += [(entry, 'Nome parecido') for _, entry in close[:limit] if id(entry) not in seen]
    return found[:limit]


_PT_WORDS = {fold(form): key for key, pt in TRIBE_PT.items() for form in (pt, pt_plural(pt))}


def token_word(folded):
    """PORTUGUES: 'dragao' -> 'dragon', para buscar ficha oficial. '' se nao e tipo de criatura."""
    return _PT_WORDS.get(folded, '')


def token_words():
    """PORTUGUES: {tipo de criatura em portugues, sem acento: em ingles}."""
    return _PT_WORDS


def near_names(entries, query, limit):
    """PORTUGUES: comandantes de nome parecido nas duas linguas; na falta, os do metodo antigo."""
    by_name = {entry['name']: entry for entry in entries}
    close = [by_name[name] for name in typo.closest(query, limit, by_name)]
    return close or fuzzy_names(entries, query, limit)


def name_pt(entry):
    """PORTUGUES: nome oficial em portugues do comandante, ou ''."""
    return portugues.name_by_english(entry['name'])


def tribe_label(key):
    """'Elfo (Elf)' para mostrar ao jogador."""
    name = key.title()
    return '%s (%s)' % (TRIBE_PT[key], name) if key in TRIBE_PT and TRIBE_PT[key] != name else name


def present(entry, selected=(), tribe=''):
    """Dados de um comandante prontos para o template."""
    tribe_note = ''
    section = tribe_section(entry, tribe) if tribe else None
    if section:
        singular, plural = tribe_names(tribe)
        if tribe in entry['tribes']:
            tribe_note = 'Recompensa %s' % plural
        elif tribe in entry['token_tribes']:
            tribe_note = 'Cria %s' % plural
        elif section == 'lead':
            tribe_note = 'É %s e serve a qualquer tribo' % singular
        elif section == 'wild':
            tribe_note = 'Serve para qualquer tribo'
    ids = [a for a in selected if a in entry['scores']]
    ids += [a for a in entry['arch_ids'] if a not in ids]
    tags = [{'id': a, 'name': BY_ID[a]['name'], 'icon': BY_ID[a]['icon'], 'on': a in selected} for a in ids[:3]]
    price = entry['price']
    return dict(
        entry, name_pt=name_pt(entry), tags=tags, more_tags=max(len(ids) - 3, 0),
        price_text=('US$ %.2f' % price).replace('.', ',') if price else '',
        tribe_text=', '.join(t.title() for t in entry['tribes'][:3]),
        tribe_note=tribe_note, section=section,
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
        key = f.get('tribe_key')
        suffix = {'lead': ', só líderes', 'is': ', só lendários', 'wild': ', só curingas', 'all': ', com curingas'}.get(f['tribe_mode'], '')
        add('Tribo: %s%s' % (tribe_label(key) if key else f['tribe'], suffix if key else ''), 'tribe')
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
