"""Sinergia entre um comandante e as cartas do deck.

O catalogo inteiro e avaliado uma vez (estilos de jogo, funcao, tipos) e guardado
num arquivo em var/. A cada pedido, as cartas que cabem na identidade de cor do
comandante sao pontuadas contra os estilos ativos dele; a popularidade no EDHREC
entra como criterio de desempate para empurrar carta obscura para baixo.

Uma carta so aparece como "sinergia" se o texto ou o tipo dela casar com um
estilo do comandante ou com uma tribo que ele recompensa. O resto do deck
(ramp, compra, remocao, limpeza, protecao, terrenos) vem por funcao.
"""
import hashlib
import math
import os
import pickle
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

from django.conf import settings
from django.db.models import Count, Max

from . import deckfit
from .commander_archetypes import ARCHETYPES, BY_ID, score
from .commanders import rules_text
from .models import Card

try:
    from . import funcoes       # a leitura unica de funcoes (Medico, Analise e construtor)
except ImportError:
    funcoes = None

# ----------------------------------------------------------------- registro
# Cada carta do indice e uma tupla compacta (o indice tem ~32 mil cartas).
R_ID, R_NAME, R_CMC, R_MASK, R_RANK, R_PRICE, R_FLAGS, R_TAGS, R_ROLES, R_TYPES, R_MENTIONS = range(11)

COLOR_BITS = {'W': 1, 'U': 2, 'B': 4, 'R': 8, 'G': 16}

# Tipos e caracteristicas (R_FLAGS)
F_LAND, F_CREATURE, F_ARTIFACT, F_ENCHANTMENT, F_INSTANT, F_SORCERY, F_PLANESWALKER, F_LEGENDARY = (
    1 << n for n in range(8))
F_EQUIPMENT, F_AURA, F_VEHICLE, F_SAGA, F_BASIC, F_GAME_CHANGER, F_SNOW, F_FLYING = (
    1 << n for n in range(8, 16))
F_DEFENDER, F_XCOST, F_MULTICOLOR, F_COLORLESS, F_CHANGELING, F_BIG, F_SMALL, F_TRANSFORM = (
    1 << n for n in range(16, 24))
F_BATTLE = 1 << 24
F_FIXER = 1 << 25  # terreno que so conserta cores
# Que tipo de carta ela tira do cemiterio (para nao sugerir recursao de terreno a um reanimador)
F_GY_CREATURE, F_GY_LAND, F_GY_ARTIFACT, F_GY_SPELL, F_GY_ENCHANTMENT = (1 << n for n in range(26, 31))
F_GY_ANY = F_GY_CREATURE | F_GY_LAND | F_GY_ARTIFACT | F_GY_SPELL | F_GY_ENCHANTMENT
F_VALUE_BODY = 1 << 31  # criatura que rende ao entrar, morrer ou se sacrificar

# Funcoes no deck (R_ROLES)
ROLE_RAMP, ROLE_DRAW, ROLE_REMOVAL, ROLE_WIPE, ROLE_PROTECTION, ROLE_COUNTER, ROLE_TUTOR, ROLE_RECURSION = (
    1 << n for n in range(8))
ROLE_BIT = {'ramp': ROLE_RAMP, 'draw': ROLE_DRAW, 'removal': ROLE_REMOVAL, 'wipe': ROLE_WIPE, 'protection': ROLE_PROTECTION,
            'counter': ROLE_COUNTER, 'tutor': ROLE_TUTOR, 'recursion': ROLE_RECURSION}

ROLE_IDS = [
    (ROLE_RAMP, 'ramp'), (ROLE_DRAW, 'draw'), (ROLE_REMOVAL, 'removal'), (ROLE_WIPE, 'wipe'),
    (ROLE_PROTECTION, 'protection'), (ROLE_COUNTER, 'protection'), (ROLE_TUTOR, 'tutor'),
    (ROLE_RECURSION, 'recursion'),
]

# Secoes da receita de um deck. target = quantas cartas um deck comum leva.
CATEGORIES = [
    {'id': 'synergy', 'name': 'Sinergia', 'icon': 'sparkle', 'target': 28,
     'desc': 'O coração do deck: cartas que fazem o que o comandante pede.'},
    {'id': 'ramp', 'name': 'Ramp', 'icon': 'leaf', 'target': 10,
     'desc': 'Aceleração de mana para o comandante chegar cedo e voltar depois de morrer.'},
    {'id': 'draw', 'name': 'Compra', 'icon': 'book-open', 'target': 10,
     'desc': 'Vantagem de cartas para a mão não esvaziar.'},
    {'id': 'removal', 'name': 'Remoção', 'icon': 'crosshair', 'target': 8,
     'desc': 'Respostas pontuais às ameaças da mesa.'},
    {'id': 'wipe', 'name': 'Limpezas', 'icon': 'fire', 'target': 3,
     'desc': 'Limpam a mesa quando o jogo sai do controle.'},
    {'id': 'protection', 'name': 'Proteção', 'icon': 'shield', 'target': 4,
     'desc': 'Protegem o comandante e as peças principais, ou anulam a resposta do oponente.'},
    {'id': 'land', 'name': 'Terrenos', 'icon': 'mountains', 'target': 36,
     'desc': 'A base de mana: terrenos úteis na identidade de cor e o resto em básicos.'},
]
CATEGORY_BY_ID = {c['id']: c for c in CATEGORIES}
ROLE_LABELS = {
    'ramp': 'Ramp', 'draw': 'Compra', 'removal': 'Remoção', 'wipe': 'Limpeza de mesa',
    'protection': 'Proteção', 'tutor': 'Tutor', 'recursion': 'Recursão', 'land': 'Terreno',
}

TYPE_GROUPS = [
    ('creature', 'Criaturas'), ('planeswalker', 'Planeswalkers'), ('instant', 'Mágicas instantâneas'),
    ('sorcery', 'Feitiços'), ('artifact', 'Artefatos'), ('enchantment', 'Encantamentos'),
    ('other', 'Outras'), ('land', 'Terrenos'),
]

BASIC_BY_COLOR = {'W': 'Plains', 'U': 'Island', 'B': 'Swamp', 'R': 'Mountain', 'G': 'Forest'}
BASIC_NAMES = set(BASIC_BY_COLOR.values()) | {'Wastes'}
BASIC_LABELS = {
    'Plains': 'Planície', 'Island': 'Ilha', 'Swamp': 'Pântano', 'Mountain': 'Montanha',
    'Forest': 'Floresta', 'Wastes': 'Ermos',
}

EXCLUDED_LAYOUTS = ['planar', 'scheme', 'vanguard', 'token', 'double_faced_token', 'emblem', 'art_series', 'augment', 'host']
_EXCLUDED_TYPES = re.compile(r'\b(conspiracy|dungeon|stickers|attraction|plane|phenomenon|scheme|vanguard|contraption)\b')

_TYPE_SPLIT = re.compile(r'\s+[—-]\s+')
_IRREGULAR_PLURALS = {
    'elf': 'elves', 'wolf': 'wolves', 'dwarf': 'dwarves', 'werewolf': 'werewolves',
    'fungus': 'fungi', 'octopus': 'octopuses', 'ox': 'oxen', 'mouse': 'mice',
    'sphinx': 'sphinxes', 'merfolk': 'merfolk', 'ally': 'allies', 'mercenary': 'mercenaries',
    'faerie': 'faeries', 'pegasus': 'pegasi', 'cyclops': 'cyclopes', 'djinn': 'djinn',
    'sheep': 'sheep', 'fish': 'fish', 'elk': 'elk',
}
# Palavras de tipo que tambem sao texto comum de regras
_NOT_TRIBES = {
    'equipment', 'aura', 'time', 'lord', 'saga', 'vehicle', 'background', 'elder', 'and', 'the', 'of',
    'food', 'clue', 'treasure', 'blood', 'shrine', 'island', 'forest', 'swamp', 'mountain', 'plains',
    'spacecraft', 'room', 'class', 'curse', 'role', 'case', 'wall', 'egg', 'eye', 'survivor', 'pilot',
    'mount', 'detective', 'scout', 'coward', 'guest', 'employee', 'performer',
}

# -------------------------------------------------------------------- funcoes
_LAND_WORDS = r'(basic |snow )?(land|forest|plains|island|swamp|mountain|gate|desert)'
_RITUAL_TEXT = r'^(\u2022 )?add (\{[wubrgc]\}|x mana|an amount of|(one|two|three|four|five|six|seven|ten) mana)'
ROLE_PATTERNS = [
    (ROLE_RAMP, [
        r'\{t\}[^:\n]{0,40}: add ',
        r'\{t\}[^:\n]{0,40}: [^\n]{0,70}\badd (one|two|three|x|an amount of|that much|\{[wubrgc\d])',
        r'search your library for [^.]{0,80}%s cards?[^.]{0,120}(onto the battlefield|put (it|them|that card|one) onto)' % _LAND_WORDS,
        r'put [^.]{0,50}land cards? [^.]{0,60}onto the battlefield',
        r'you may play (an|two|up to \w+) additional lands?',
        r'creates? (two|three|four|five|x|that many|\d+) [^.]{0,40}treasure tokens?',
        r'(whenever|at the beginning of)[^\n]{0,160}creates? a[^.]{0,30}treasure token',
        r'whenever you tap a[^.]{0,30} for mana, add',
        r'whenever a player taps a land for mana, (that player|they) adds?',
        r'lands? you control[^.]{0,40}(has|have|gains?) "\{t\}: add',
        r'enchanted (land|forest) is tapped for mana[^.]{0,40}adds?',
        r'^sacrifice an? [^:\n]{0,30}: add ',
        # Rituais: a magica em si da mana (Dark Ritual, Brightstone Ritual, Jeska's Will)
        _RITUAL_TEXT,
        # Redutores de custo (os Medallions, Goblin Warchief, Urza's Incubator)
        r'spells (you cast |of the chosen type )+cost (up to )?\{\d\} less to cast',
    ]),
    (ROLE_DRAW, [
        r'draws? (two|three|four|five|six|seven|x|that many|\d+) cards',
        r'draw cards equal',
        r'draw a card for each',
        r'(whenever|at the beginning of)[^.,]{0,140},[^.]{0,90}\bdraws? a card',
        r'draw (a|an additional) card\.? ?(then|you lose|and)',
        r'^draw a card\.?$',
        r'look at the top [^\n]{0,60}put (one|two|\w+) of them into your hand',
        r'exile the top [^.]{0,60}of your library.{0,120}you may (play|cast)',
        r'draws? (two|three|x) additional cards|draws? an additional card',
        # Todo mundo compra (Howling Mine, Temple Bell) ou troca a mao (Windfall)
        r'draws cards equal|^\{t\}[^:\n]*: each player draws a card',
        r'scry \d, then draw a card',
        r'reveal the top [^\n]{0,90}put (all|any number of|up to \w+) [^.\n]{0,60}into your hand',
        r'put one pile into your hand|exile the top card of your library face down\. put that card into your hand',
    ]),
    (ROLE_REMOVAL, [
        r'(destroy|exile) (up to (one|two|three|x) )?(other |another )?target (?!card|spell|player|opponent)[^.]{0,60}(creature|permanent|artifact|enchantment|planeswalker|nonland)s?\b(?! (card|spell|you control|you own))'
        # Piscar (exilar e devolver) nao e remocao: Flicker of Fate, Flickerwisp
        r'(?![^.]{0,60}\bthen return (it|that card|them)\b)(?![^.]{0,40}\. return (it|that card|them|the exiled cards?) to the battlefield)',
        r'deals? (\d+|x|that much) damage to (any target|target creature|target attacking|up to \w+ target|each of up to)',
        r'target creature gets -(\d+|x)/-(\d+|x)',
        r'\bfights? (up to one )?(other |another )?target',
        r'deals damage equal to its power to (another |up to one )?target',
        r"return target (nonland permanent|creature|permanent)[^.]{0,40}to its owner's hand",
        r'target (opponent|player) sacrifices a[^.]{0,30}(creature|permanent)',
        r'each (opponent|player|other player) sacrifices an? [^.]{0,40}(creature|permanent|planeswalker)',
        r'owner of target (nonland permanent|permanent|creature)[^.]{0,20}shuffles it into',
        r'deals damage to (any target|target creature|target permanent)[^.]{0,30} equal to',
        r'deals damage equal to [^.]{0,80} to (any target|target creature|target permanent|target planeswalker)',
        r"put target [^.]{0,40}(creature|permanent)[^.]{0,30}(on top of|on the bottom of|into) its owner's library",
        r'target (creature|permanent)[^.]{0,40}loses all abilities',
        # So artefatos e encantamentos, mesmo que todos: e resposta, nao limpeza de mesa
        r'(destroy|exile) (all|each) (other )?(non[a-z]+ )?(artifacts?|enchantments?)\b(?! cards?)',
        # Aura que tira a criatura ou a permanente do jogo sem destruir (Darksteel Mutation, Song of the Dryads)
        r"^enchanted (creature|permanent)[^.\n]{0,130}loses? all (other )?abilities|^enchanted permanent is an? |^enchanted (creature|permanent) can't attack or block",
    ]),
    (ROLE_WIPE, [
        r'(destroy|exile) (all|each) (other )?(non-?[a-z]+ |[a-z]+ )?((artifacts?|enchantments?|lands?|planeswalkers?)(, and |, | and | or )){0,3}(creatures?|permanents?|planeswalkers?)\b(?! cards?)'
        r'(?![^.]{0,80}whose controller was dealt)',
        # Sobrecarga troca "alvo" por "cada": Cyclonic Rift, Mizzium Mortars, Damn
        r'(destroy|exile|return|damage to) target (nonland permanent|creature|permanent)[^\n]{0,260}\noverload\b',
        r'(all|each other|each) creatures? gets? (twice )?-(\d+|x)/-(\d+|x)',
        r'deals? (\d+|x|that much) damage to each (other )?creature',
        r'each player sacrifices (all|\w+ of|every|six|five|four|three)[^.]{0,30}(creatures?|permanents?)',
        r"return all (attacking |nonland |other |nontoken )?(creatures|permanents)[^.]{0,40}to their owner(s'|'s) hands?",
        r'each (opponent|player) sacrifices all',
        r'\bsacrifices all (creatures|permanents|nonland permanents)',
        r'creatures (your opponents control|target (player|opponent) controls) get -(\d+|x)/-(\d+|x)',
    ]),
    (ROLE_PROTECTION, [
        r'(creatures|permanents|creature|permanent)s? you control[^.]{0,30}(gains?|have|has) [^.]{0,30}(hexproof|indestructible|protection from|shroud)',
        r'target (creature|permanent)( you control)? gains? [^.]{0,40}(hexproof|indestructible|protection from)',
        r'equipped creature has [^.]{0,30}(hexproof|shroud|indestructible)',
        r'(permanents?|creatures?) you control phases? out',
        r'you have (hexproof|shroud)|your (commander|permanents)[^.]{0,30}hexproof',
        r'regenerate (target|each|all)',
        r'^enchanted (creature|permanent)[^.\n]{0,60}\bha(s|ve)\b[^.\n]{0,40}(hexproof|shroud|indestructible|protection from)',
        r'^(umbra|totem) armor',
        r'target (creature|permanent|artifact|enchantment|commander)[^.\n]{0,40} gains? [^.\n]{0,40}(hexproof|indestructible|protection from|shroud)',
        r'on target (creature|permanent) you control\. (it|that creature) gains [^.\n]{0,30}(hexproof|indestructible)',
        r'\b\w+s you control (have|gain) [^.\n]{0,40}(hexproof|shroud|indestructible)',
    ]),
    (ROLE_COUNTER, [r'counter target (spell|noncreature|creature|instant|activated|triggered|artifact|enchantment)']),
    (ROLE_TUTOR, [r'search your library for (a|an|up to \w+|any number of|two|three) (?![^.]{0,40}(land|forest|plains|island|swamp|mountain))[^.]{0,60}cards?']),
    (ROLE_RECURSION, [r'return [^.]{0,60}from your graveyard to (your hand|the battlefield)']),
]
ROLE_PATTERNS = [(bit, [re.compile(p, re.M) for p in patterns]) for bit, patterns in ROLE_PATTERNS]

# Terrenos que so servem para consertar cores: inuteis em deck de uma cor so
_FIXER_LAND = re.compile(r"mana of any|any (one )?color|search your library for a basic|basic land card|commander's color identity")

FRONT_ONLY_LAYOUTS = ('modal_dfc', 'transform', 'flip', 'meld')

# Os padroes do catalogo de estilos foram feitos para reconhecer COMANDANTES e sao
# largos demais para escolher as 99: "cemiterio" casa com qualquer carta que cite a
# palavra. Aqui a carta so recebe o estilo se realmente fizer aquilo.
_CARD_GATES = {
    'graveyard': re.compile(
        r'(return|put|cast|play|exile)[^.]{0,90}from (your|a|any|target player\'s|an opponent\'s) graveyard'
        r'|from (your|a) graveyard[^.]{0,50}(to your hand|to the battlefield|onto the battlefield)'
        r'|\bmills?\b|\bsurveil|\bdredge\b|\bdelve\b|\bescape\b|\bunearth\b|\bflashback\b|\bembalm\b|\beternalize\b'
        r'|\bencore\b|\bdisturb\b|\bretrace\b|\bjump-start\b|\bscavenge\b|collect evidence'
        r'|into your graveyard from (your library|anywhere)|top [^.]{0,30}cards? of your library into your graveyard'
        r'|(is|are) put into (your|a) graveyard from|leaves? your graveyard'
        r'|for each [^.]{0,40}cards? in your graveyard|number of [^.]{0,40}cards? in your graveyard'
        r'|target [^.]{0,50}cards? (in|from) [^.]{0,24}graveyards?|enchant [^.]{0,24}card in a graveyard'
    ),
    'reanimator': re.compile(
        r'(return|put)[^.]{0,90}creature cards?[^.]{0,60}(from|in) (your|a|any|target player\'s|an opponent\'s) graveyards?[^.]{0,80}(to|onto) the battlefield'
        r'|(return|put)[^.]{0,60}from (your|a) graveyard (to|onto) the battlefield'
        r'|\bunearth\b|\bencore\b|\bembalm\b|\beternalize\b|\bdisturb\b|\bpersist\b|\bundying\b'
        r'|discard[^.]{0,60}creature card|search your library for[^.]{0,60}put (it|them|that card) into your graveyard'
        r'|\bmills?\b|\bsurveil|\bdredge\b'
        r'|target [^.]{0,30}creature cards? (in|from) [^.]{0,24}graveyards?|enchant creature card in a graveyard'
    ),
}

_GRAVEYARD_OBJECTS = [
    (F_GY_CREATURE, re.compile(r'creature cards?[^.]{0,90}graveyards?|graveyards?[^.]{0,90}creature cards?|\bunearth\b|\bembalm\b|\beternalize\b|\bencore\b')),
    (F_GY_LAND, re.compile(r'land cards?[^.]{0,90}graveyards?|graveyards?[^.]{0,90}land cards?|lands? from your graveyard')),
    (F_GY_ARTIFACT, re.compile(r'(artifact|equipment|vehicle) cards?[^.]{0,90}graveyards?|graveyards?[^.]{0,90}(artifact|equipment|vehicle) cards?')),
    (F_GY_SPELL, re.compile(r'(instant|sorcery)( and/or sorcery| or sorcery)? (cards?|spells?)[^.]{0,90}graveyards?|graveyards?[^.]{0,90}(instant|sorcery)|\bflashback\b|\bjump-start\b')),
    (F_GY_ENCHANTMENT, re.compile(r'(enchantment|aura|saga) cards?[^.]{0,90}graveyards?|graveyards?[^.]{0,90}(enchantment|aura|saga) cards?')),
]
_GY_PERMANENT = re.compile(r'permanent cards?[^.]{0,90}graveyards?|graveyards?[^.]{0,90}permanent cards?')
_VALUE_BODY = re.compile(r'when(ever)? ~ (enters|dies|leaves the battlefield)|when ~ is put into a graveyard|sacrifice ~[:,]|\bevoke\b|\bpersist\b|\bundying\b')
_GRAVEYARD_THEMES = ('graveyard', 'reanimator')


def graveyard_objects(text, creature=False):
    """Bits dos tipos de carta que o texto tira do cemiterio."""
    bits = 0
    for bit, pattern in _GRAVEYARD_OBJECTS:
        if pattern.search(text):
            bits |= bit
    if _GY_PERMANENT.search(text):
        bits |= F_GY_CREATURE | F_GY_LAND | F_GY_ARTIFACT | F_GY_ENCHANTMENT
    return bits


# Um tipo citado assim nao e apoio a tribo ("bloqueada por um Goblin", "nao-Elfo")
_TRIBE_AGAINST = r"(blocked by an? |blocking an? |protection from |non-?|destroy (target|all|each) |damage to (target|each|all) |isn't an? |other than an? |except (for )?)"
_NOT_RAMP = re.compile(
    r'as an additional cost to cast this spell, sacrifice a land\.(?!\s*search your library for up to two)|'
    r'(its controller|that player|that spell\'s controller|target opponent|each opponent) creates? [^.]{0,30}treasure|'
    r'becomes? a treasure'
)
_BASIC_WORDS = [('W', 'plains'), ('U', 'island'), ('B', 'swamp'), ('R', 'mountain'), ('G', 'forest')]

# Tracos finos de uma carta, guardados a parte em index['traits'] ({id: bits}): quem
# le o indice antigo, sem eles, simplesmente nao os encontra.
T_TRIBAL_WIPE, T_ONESHOT_DRAW, T_HITS_CREATURE, T_HITS_OTHER, T_HITS_ANY, T_RITUAL, T_TEAM_PUMP = 1, 2, 4, 8, 16, 32, 64
# Bonus de forca para o time inteiro (Craterhoof Behemoth, Overwhelming Stampede, Glorious Anthem);
# o senhor de uma tribo ("other Elf creatures you control get") nao entra
_TEAM_PUMP = re.compile(
    r"(?:^|[.,:;\u2014\n] ?|\bother |\band |\bturn, )creatures you control (get|gain|have)[^.\n]{0,60}\+(\d+|x)/\+(\d+|x)", re.M)
_TRIBAL_WIPE = re.compile(r"of the chosen (creature )?type|of a type chosen|share a creature type")
_ONESHOT_LINE = re.compile(r"^[^\n]*(sacrifice ~[^:\n]{0,40}:|^when(ever)? ~ (enters|dies|leaves the battlefield)|^when ~ is put into a graveyard)[^\n]*$", re.M)
# So o que a carta TIRA da mesa conta como alvo: "put a +1/+1 counter on target creature" num modo nao faz dela remocao de criatura
_HITS_CREATURE = re.compile(
    r"(destroy|exile|damage to|return|put|tap) (up to (one|two|three|x) )?(other |another )?target [^.\n]{0,50}\bcreature"
    r"|any target|\bfights?\b|target creature (gets -|[^.\n]{0,40}loses all)|sacrifices an? [^.]{0,30}creature"
    r"|damage [^.\n]{0,80}to (another |up to one )?target creature")
_HITS_OTHER = re.compile(r"target [^.]{0,50}\b(artifact|enchantment)|(destroy|exile) (all|each) [^.]{0,30}(artifacts?|enchantments?)")
_HITS_ANY = re.compile(r"target (nonland |noncreature )?permanent|target [^.]{0,30}\bor (nonland )?permanent|sacrifices an? [^.]{0,30}permanent")
_RITUAL = re.compile(_RITUAL_TEXT, re.M)
_LAND_FETCH = re.compile(r"search your library|land cards? [^.]{0,60}onto the battlefield|additional lands?")


def card_roles(role_text, type_line='', cmc=None):
    """Bits ROLE_* de uma carta que nao e terreno, pelo texto normalizado (rules_text).

    Quem le e cards.funcoes, a mesma regua do Medico; os padroes daqui so valem sem aquele modulo.
    """
    if funcoes is not None:
        found = funcoes.do_texto(role_text, type_line, cmc)
        return sum(bit for name, bit in ROLE_BIT.items() if name in found)
    roles = 0
    for bit, patterns in ROLE_PATTERNS:
        if any(p.search(role_text) for p in patterns):
            roles |= bit
    if roles & ROLE_RAMP and _NOT_RAMP.search(role_text):
        roles &= ~ROLE_RAMP
    # Aura que transforma e protege a propria criatura (indestrutivel no texto) nao e protecao se ela tira tudo
    if roles & ROLE_PROTECTION and roles & ROLE_REMOVAL and re.search(r'^enchanted [^\n]*loses? all', role_text, re.M):
        roles &= ~ROLE_PROTECTION
    # Uma limpeza de mesa nao conta tambem como remocao pontual
    if roles & ROLE_WIPE:
        roles &= ~ROLE_REMOVAL
    return roles


def card_traits(flags, roles, role_text):
    """Bits T_* de uma carta que nao e terreno, a partir do texto que define a funcao dela."""
    traits = 0
    if roles & ROLE_WIPE and _TRIBAL_WIPE.search(role_text):
        traits |= T_TRIBAL_WIPE
    if roles & ROLE_DRAW:
        # Compra que so acontece uma vez (ao entrar, ao morrer, ao sacrificar a propria carta)
        rest = _ONESHOT_LINE.sub('', role_text)
        if rest != role_text and not any(p.search(rest) for bit, patterns in ROLE_PATTERNS if bit == ROLE_DRAW
                                         for p in patterns):
            traits |= T_ONESHOT_DRAW
    if roles & ROLE_REMOVAL:
        if _HITS_CREATURE.search(role_text):
            traits |= T_HITS_CREATURE
        if _HITS_OTHER.search(role_text):
            traits |= T_HITS_OTHER
        if _HITS_ANY.search(role_text):
            traits |= T_HITS_ANY
    if roles & ROLE_RAMP and flags & (F_INSTANT | F_SORCERY) and _RITUAL.search(role_text) \
            and not _LAND_FETCH.search(role_text):
        traits |= T_RITUAL
    if _TEAM_PUMP.search(role_text):
        traits |= T_TEAM_PUMP
    return traits

_lock = threading.Lock()
_TESTING = bool(getattr(settings, 'TESTING', False))
_state = {
    'index': None, 'signature': None, 'file_time': 0.0, 'used': 0.0, 'checked': 0.0, 'asked': 0.0,
    'building': False, 'watcher': False, 'error': '',
}
IDLE_SECONDS = 15 * 60   # sem uso por esse tempo, o indice sai da memoria
CHECK_EVERY = 120        # segundos entre conferencias do catalogo e do arquivo
REBUILD_EVERY = 600      # no maximo uma remontagem a cada 10 min (o import muda o catalogo o tempo todo)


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
        pattern = r'\b%s\b(?! tokens?)|' % plural + pattern
    return re.compile(pattern)


_tribe_patterns = {}


_against_patterns = {}


def _mentioned_tribes(text, known_forms):
    """Tipos de criatura que o texto da carta recompensa ("Goblins you control", "another Elf")."""
    mentioned = {known_forms[word] for word in set(re.findall(r'[a-z]+', text)) if word in known_forms}
    found = []
    for tribe in sorted(mentioned):
        pattern = _tribe_patterns.get(tribe)
        if pattern is None:
            pattern = _tribe_patterns[tribe] = _tribe_pattern(tribe)
        if not pattern.search(text):
            continue
        against = _against_patterns.get(tribe)
        if against is None:
            against = _against_patterns[tribe] = re.compile(
                _TRIBE_AGAINST + r'(%s|%s)\b' % (re.escape(tribe), re.escape(_plural(tribe))))
        if against.search(text) and not pattern.search(against.sub(' ', text)):
            continue
        found.append(tribe)
    return found


def _number(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _mask(color_identity):
    mask = 0
    for color in color_identity or '':
        mask |= COLOR_BITS.get(color, 0)
    return mask


def type_group(flags):
    if flags & F_LAND:
        return 'land'
    if flags & F_CREATURE:
        return 'creature'
    if flags & F_PLANESWALKER:
        return 'planeswalker'
    if flags & F_INSTANT:
        return 'instant'
    if flags & F_SORCERY:
        return 'sorcery'
    if flags & F_ARTIFACT:
        return 'artifact'
    if flags & F_ENCHANTMENT:
        return 'enchantment'
    return 'other'


def role_names(roles, flags=0):
    names = []
    if flags & F_LAND:
        names.append('land')
    for bit, name in ROLE_IDS:
        if roles & bit and name not in names:
            names.append(name)
    return names


# ------------------------------------------------------------------- montagem
FIELDS = [
    'id', 'name', 'mana_cost', 'cmc', 'type_line', 'oracle_text', 'color_identity', 'colors',
    'image_normal', 'power', 'toughness', 'layout', 'back_face_oracle_text', 'oracle_id',
    'released_at', 'edhrec_rank', 'commander_legal', 'keywords', 'price_usd', 'game_changer',
    'digital', 'is_variant',
]
_ARCH_INDEX = {a['id']: n for n, a in enumerate(ARCHETYPES)}


def _print_order(row):
    released = row['released_at']
    return (
        not row['image_normal'], row['digital'], row['is_variant'], row['layout'] == 'reversible_card',
        -(released.toordinal() if released else 0), row['id'],
    )


def _flags(row, front_type, text):
    lowered = front_type.lower()
    flags = 0
    for word, bit in (('land', F_LAND), ('creature', F_CREATURE), ('artifact', F_ARTIFACT),
                      ('enchantment', F_ENCHANTMENT), ('instant', F_INSTANT), ('sorcery', F_SORCERY),
                      ('planeswalker', F_PLANESWALKER), ('legendary', F_LEGENDARY), ('equipment', F_EQUIPMENT),
                      ('aura', F_AURA), ('vehicle', F_VEHICLE), ('saga', F_SAGA), ('basic', F_BASIC),
                      ('snow', F_SNOW), ('battle', F_BATTLE)):
        if re.search(r'\b%s\b' % word, lowered):
            flags |= bit
    if row['game_changer']:
        flags |= F_GAME_CHANGER
    keywords = (row['keywords'] or '').lower()
    if 'flying' in keywords or re.search(r'(^|\n|, )flying\b', text):
        flags |= F_FLYING
    if 'defender' in keywords or re.search(r'(^|\n|, )defender\b', text):
        flags |= F_DEFENDER
    if 'changeling' in keywords or 'changeling' in text:
        flags |= F_CHANGELING
    if '{X}' in (row['mana_cost'] or ''):
        flags |= F_XCOST
    colors = [c for c in (row['colors'] or '') if c in COLOR_BITS]
    if len(colors) > 1:
        flags |= F_MULTICOLOR
    if not colors and not flags & F_LAND:
        flags |= F_COLORLESS
    if flags & F_CREATURE:
        power = _number(row['power'])
        if power is not None and power >= 5:
            flags |= F_BIG
        if power is not None and power <= 2 and (row['cmc'] or 0) <= 3:
            flags |= F_SMALL
    if row['layout'] == 'transform':
        flags |= F_TRANSFORM
    if flags & F_LAND and not flags & F_BASIC and _FIXER_LAND.search(text):
        flags |= F_FIXER
    return flags


def build_index(progress=None):
    """Avalia o catalogo inteiro. Leva perto de um minuto: rode pelo build_card_index."""
    best = {}
    rows = Card.objects.exclude(layout__in=EXCLUDED_LAYOUTS).exclude(name__startswith='A-').values(*FIELDS)
    for row in rows.iterator(chunk_size=4000):
        key = row['oracle_id'] or row['name']
        entry = best.get(key)
        if entry is None:
            entry = best[key] = {'row': row, 'order': _print_order(row), 'price': None, 'rank': None,
                                 'legal': set(), 'paper': False, 'gc': False}
        else:
            order = _print_order(row)
            if order < entry['order']:
                entry['row'], entry['order'] = row, order
        if row['price_usd'] and not row['digital'] and (entry['price'] is None or row['price_usd'] < entry['price']):
            entry['price'] = row['price_usd']
        if row['edhrec_rank'] and (entry['rank'] is None or row['edhrec_rank'] < entry['rank']):
            entry['rank'] = row['edhrec_rank']
        if row['commander_legal']:
            entry['legal'].add(row['commander_legal'])
        if not row['digital']:
            entry['paper'] = True
        if row['game_changer']:
            entry['gc'] = True

    # Tipos de criatura conhecidos, para achar tribos no texto
    known_types = set()
    for entry in best.values():
        front = (entry['row']['type_line'] or '').split(' // ')[0]
        parts = _TYPE_SPLIT.split(front, 1)
        if len(parts) > 1 and 'creature' in parts[0].lower():
            known_types.update(word.lower() for word in parts[1].split())
    known_types -= _NOT_TRIBES
    known_forms = {}
    for word in known_types:
        known_forms[word] = word
        known_forms.setdefault(_plural(word), word)

    cards = []
    basics = {}
    traits = {}
    fit = {}
    empty = ()
    interned = {}
    done = 0
    for entry in best.values():
        done += 1
        if progress and done % 5000 == 0:
            progress(done, len(best))
        row = entry['row']
        if not entry['paper'] or 'banned' in entry['legal'] or entry['legal'] == {'not_legal'}:
            continue
        front_type = (row['type_line'] or '').split(' // ')[0]
        if not front_type or _EXCLUDED_TYPES.search(front_type.lower()):
            continue
        name = row['name']
        if name.count(' // ') == 1:
            first, second = name.split(' // ')
            if first == second:
                name = first

        text = rules_text(name, row['oracle_text'], row['back_face_oracle_text'])
        row['game_changer'] = entry['gc']
        flags = _flags(row, front_type, text)
        if not flags & F_LAND:
            flags |= graveyard_objects(text)
            if flags & F_CREATURE and _VALUE_BODY.search(text):
                flags |= F_VALUE_BODY

        tags = bytearray()
        if not flags & F_BASIC:
            for archetype in ARCHETYPES:
                points = score(archetype, text)
                gate = _CARD_GATES.get(archetype['id'])
                if points and gate is not None and not gate.search(text):
                    points = 0
                if points:
                    tags.append(_ARCH_INDEX[archetype['id']])
                    tags.append(min(points, 12))

        roles = 0
        if not flags & F_LAND:
            # O verso de uma carta dupla nao esta disponivel ao lancar: so a frente define a funcao
            role_text = text
            if row['back_face_oracle_text'] and row['layout'] in FRONT_ONLY_LAYOUTS:
                role_text = rules_text(name, row['oracle_text'])
            roles = card_roles(role_text, front_type, int(row['cmc'] or 0))
            found = card_traits(flags, roles, role_text)
            if found:
                traits[row['id']] = found
            what = (
                deckfit.needs(role_text, False, flags & F_ARTIFACT, flags & F_ENCHANTMENT, flags & F_EQUIPMENT, flags & F_AURA, flags & F_VEHICLE),
                deckfit.gives(role_text, flags & F_INSTANT, flags & F_SORCERY, flags & F_ARTIFACT, flags & F_ENCHANTMENT,
                              flags & F_EQUIPMENT, flags & F_AURA, flags & F_PLANESWALKER, flags & F_VEHICLE),
                deckfit.avoided(role_text, roles & ROLE_TUTOR),
                deckfit.wins(role_text, found & T_TEAM_PUMP, int(row['cmc'] or 0)),
            )
            if any(what):
                fit[row['id']] = what

        types = empty
        if flags & F_LAND:
            # Para terrenos, guarda as cores dos tipos basicos citados (fetch lands)
            types = tuple(color for color, word in _BASIC_WORDS if re.search(r'\b%s\b' % word, text))
        elif flags & F_CREATURE:
            parts = _TYPE_SPLIT.split(front_type, 1)
            if len(parts) > 1:
                types = tuple(interned.setdefault(w.lower(), w.lower()) for w in parts[1].split())
        mentions = tuple(interned.setdefault(t, t) for t in _mentioned_tribes(text, known_forms)) or empty

        record = (
            row['id'], name, int(row['cmc'] or 0), _mask(row['color_identity']), entry['rank'],
            entry['price'], flags, bytes(tags), roles, types, mentions,
        )
        if flags & F_BASIC and name in BASIC_NAMES:
            basics[name] = record
        cards.append(record)

    cards.sort(key=lambda r: (r[R_RANK] or 10 ** 9, r[R_NAME]))
    return {
        'cards': cards,
        'basics': basics,
        'traits': traits,
        'fit': fit,
        'has_rank': any(r[R_RANK] for r in cards),
        'built': time.time(),
    }


def _signature():
    stats = Card.objects.aggregate(total=Count('id'), newest=Max('id'), ranked=Count('edhrec_rank'))
    return (stats['total'], stats['newest'], stats['ranked'])


def _code_version():
    digest = hashlib.sha1()
    for name in ('synergy.py', 'commander_archetypes.py', 'deckfit.py', 'funcoes.py', 'leitura.py'):
        path = Path(__file__).parent / name
        if path.exists():
            digest.update(path.read_bytes())
    return digest.hexdigest()[:16]


def _cache_file():
    return Path(settings.BASE_DIR) / 'var' / 'card-synergy.pickle'


def _load_saved():
    try:
        with open(_cache_file(), 'rb') as handle:
            return pickle.load(handle)
    except (OSError, EOFError, pickle.PickleError, AttributeError, ValueError, ImportError):
        return None


def _file_time():
    try:
        return _cache_file().stat().st_mtime
    except OSError:
        return 0.0


def rebuild(progress=None):
    """Monta e grava o indice. Chamado pelo comando build_card_index."""
    signature = _signature()
    index = build_index(progress)
    saved = {'signature': signature, 'code': _code_version(), 'index': index}
    try:
        path = _cache_file()
        path.parent.mkdir(exist_ok=True)
        temporary = path.with_suffix('.tmp')
        with open(temporary, 'wb') as handle:
            pickle.dump(saved, handle, pickle.HIGHEST_PROTOCOL)
        temporary.replace(path)
    except OSError:
        pass  # sem permissao de escrita: o indice fica so na memoria
    with _lock:
        _state.update(index=index, signature=signature, file_time=_file_time(), used=time.time())
    return index


def _build_elsewhere():
    """Monta o indice em outro processo, com prioridade baixa, para o site nao engasgar.

    A montagem e so CPU (regex em 30 mil cartas): dentro do servidor ela disputaria
    o interpretador com as requisicoes. O servidor apanha o arquivo novo sozinho.
    """
    manage = Path(settings.BASE_DIR) / 'manage.py'
    if not manage.exists():
        return False
    command = [sys.executable, str(manage), 'build_card_index', '--only', 'synergy']
    if os.name == 'posix' and shutil.which('nice'):
        command = ['nice', '-n', '10'] + command
    try:
        process = subprocess.run(
            command, cwd=str(settings.BASE_DIR), stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=1800,
        )
    except (OSError, subprocess.SubprocessError) as error:
        _state['error'] = str(error)
        return False
    if process.returncode != 0:
        _state['error'] = (process.stderr or b'').decode('utf-8', 'replace')[-400:]
        return False
    return True


def _rebuild_in_background():
    """Nunca monta dentro de uma requisicao: quem chega usa o indice atual, ou espera."""
    def run():
        try:
            _state['error'] = ''
            if not _build_elsewhere():
                rebuild()
            _state['checked'] = 0.0  # a proxima chamada apanha o arquivo novo
        except Exception as error:  # noqa: BLE001 - o site segue funcionando sem o indice
            _state['error'] = str(error)
        finally:
            _state['building'] = False

    with _lock:
        if _state['building']:
            return
        _state['building'] = True
        _state['asked'] = time.time()
    threading.Thread(target=run, name='card-synergy-build', daemon=True).start()


def _watch_idle():
    """Solta o indice da memoria quando ninguem usa o construtor por um tempo."""
    def run():
        while True:
            time.sleep(60)
            with _lock:
                if _state['index'] is None or time.time() - _state['used'] > IDLE_SECONDS:
                    _state['index'] = None
                    _state['watcher'] = False
                    return

    with _lock:
        if _state['watcher']:
            return
        _state['watcher'] = True
    threading.Thread(target=run, name='card-synergy-idle', daemon=True).start()


def get_index():
    """Indice pronto, ou None enquanto ele esta sendo montado pela primeira vez.

    Fica em memoria e em disco. Quando o catalogo muda, as consultas continuam com
    o indice atual enquanto um novo e montado em segundo plano; quando o arquivo em
    disco e trocado (pelo comando build_card_index, no fim do import), ele e relido.
    """
    now = time.time()
    index = _state['index']
    if _TESTING:
        # Nos testes o indice e o que o proprio teste montou (install_index); nada de disco nem de fundo
        return index
    if index is not None and now - _state['checked'] < CHECK_EVERY:
        _state['used'] = now
        return index

    _state['checked'] = now
    file_time = _file_time()
    if file_time and (index is None or file_time > _state['file_time']):
        saved = _load_saved()
        if saved and saved.get('code') == _code_version():
            index = saved['index']
            with _lock:
                _state.update(index=index, signature=saved.get('signature'), file_time=file_time)
    if index is None:
        # Se a ultima montagem falhou, espera um pouco antes de tentar de novo
        if not _state['error'] or now - _state['asked'] > 300:
            _rebuild_in_background()
        return None

    _state['used'] = now
    _watch_idle()
    if not _state['building'] and now - _state['asked'] > REBUILD_EVERY and _state['signature'] != _signature():
        _rebuild_in_background()
    return index


def install_index(index):
    """Poe um indice pronto em uso (testes) ou tira o que estava (None)."""
    with _lock:
        _state.update(index=index, checked=time.time(), used=time.time())


def is_building():
    return _state['building']


# ------------------------------------------------------------------ pontuacao

def _member(theme, flags, cmc):
    """Quanto o TIPO da carta serve a um estilo, sem olhar o texto (0 a 1)."""
    if theme == 'artifacts':
        if flags & F_ARTIFACT and not flags & F_LAND:
            return 0.5 if cmc <= 2 else 0.4
    elif theme == 'enchantress':
        if flags & F_ENCHANTMENT:
            return 0.5
    elif theme == 'equipment':
        if flags & F_EQUIPMENT:
            return 0.75
    elif theme == 'auras':
        if flags & F_AURA:
            return 0.7
    elif theme == 'voltron':
        if flags & F_EQUIPMENT:
            return 0.6
        if flags & F_AURA:
            return 0.45
    elif theme == 'vehicles':
        if flags & F_VEHICLE:
            return 0.75
    elif theme == 'superfriends':
        if flags & F_PLANESWALKER:
            return 0.8
    elif theme == 'legends':
        if flags & F_LEGENDARY and not flags & F_LAND:
            return 0.45
    elif theme == 'spellslinger':
        if flags & (F_INSTANT | F_SORCERY):
            return 0.42 if cmc <= 2 else 0.32
    elif theme == 'storm':
        if flags & (F_INSTANT | F_SORCERY) and cmc <= 1:
            return 0.45
    elif theme == 'flyers':
        if flags & F_FLYING and flags & F_CREATURE:
            return 0.5
    elif theme == 'toughness':
        if flags & F_DEFENDER:
            return 0.6
    elif theme == 'bigstuff':
        if flags & F_BIG:
            return 0.5
    elif theme in ('reanimator', 'cheat'):
        if flags & F_BIG and cmc >= 6:
            return 0.45
    elif theme == 'weenie':
        if flags & F_SMALL:
            return 0.4
    elif theme == 'sagas':
        if flags & F_SAGA:
            return 0.8
    elif theme == 'snow':
        if flags & F_SNOW:
            return 0.6
    elif theme == 'xspells':
        if flags & F_XCOST:
            return 0.7
    elif theme == 'colorless':
        if flags & F_COLORLESS and not flags & F_ARTIFACT:
            return 0.6
    elif theme == 'multicolor':
        if flags & F_MULTICOLOR:
            return 0.4
    elif theme == 'transform':
        if flags & F_TRANSFORM:
            return 0.55
    elif theme == 'creaturespells':
        if flags & F_CREATURE:
            return 0.3
    elif theme == 'ramp':
        # Quem acelera a mana quer onde gastar: magicas com X e coisas grandes
        if flags & F_XCOST:
            return 0.7
        if flags & F_BIG and cmc >= 6:
            return 0.65
    return 0.0


def popularity(rank):
    """0 a 1: 1 para a carta mais usada do formato, perto de 0 para as que ninguem usa."""
    if not rank:
        return 0.03
    return max(0.03, 1 - math.log10(rank) / 4.5)


# Estilos genericos demais para guiar a escolha de cartas: so entram ligados
# quando o comandante nao tem coisa mais especifica
SOFT_THEMES = {'combo', 'activated', 'doublers', 'commandzone', 'altwin', 'tutors', 'control'}

# Estilos que coincidem com uma funcao do deck. Mais uma pedra de mana nao e "sinergia"
# com um comandante de ramp: ela entra pela cota de ramp, que fica um pouco maior.
ROLE_THEMES = {'ramp': 'ramp', 'draw': 'draw', 'control': 'removal'}


def commander_themes(entry, limit=4):
    """Estilos do comandante: [{id, name, icon, desc, points, on}], do mais forte ao mais fraco."""
    scores = dict(entry['scores'])
    if not entry['identity']:
        scores['colorless'] = max(scores.get('colorless', 0), 4)
    ordered = [(theme_id, points) for theme_id, points in sorted(scores.items(), key=lambda item: -item[1])
               if theme_id in BY_ID]
    specific = [theme_id for theme_id, _ in ordered if theme_id not in SOFT_THEMES]
    on = set(specific[:limit])
    if len(on) < 2:
        on |= {theme_id for theme_id, _ in ordered[:limit]}
    themes = []
    for theme_id, points in ordered:
        archetype = BY_ID[theme_id]
        themes.append({
            'id': theme_id, 'name': archetype['name'], 'icon': archetype['icon'],
            'desc': archetype['desc'], 'points': points, 'on': theme_id in on,
        })
    return themes


def theme_weights(entry, active):
    """Peso de cada estilo ativo: o que o comandante faz melhor pesa mais."""
    weights = {}
    for theme_id in active:
        if theme_id not in BY_ID:
            continue
        points = entry['scores'].get(theme_id, 3)
        weights[theme_id] = 0.55 + 0.45 * min(points, 6) / 6
    return weights


class Scorer:
    """Pontua as cartas do indice para um comandante e um conjunto de estilos."""

    def __init__(self, index, commander, active, budget=None, allow_game_changers=True):
        self.index = index
        self.commander = commander
        self.mask = _mask(commander['identity'])
        self.color_count = len(commander['identity'])
        self.weights = theme_weights(commander, active)
        self.theme_index = {_ARCH_INDEX[t]: t for t in self.weights}
        self.tribes = set(commander['tribes']) if 'tribal' in self.weights else set()
        self.budget = budget
        self.allow_game_changers = allow_game_changers
        self.commander_name = commander['name'].split(' // ')[0].lower()
        self.graveyard_objects = graveyard_objects(commander.get('text') or '')
        self._pool = None

    def allowed(self, record):
        if record[R_MASK] & ~self.mask:
            return False
        flags = record[R_FLAGS]
        if not self.allow_game_changers and flags & F_GAME_CHANGER:
            return False
        if self.budget is not None and record[R_PRICE] is not None and record[R_PRICE] > self.budget \
                and not flags & F_BASIC:
            return False
        return record[R_NAME].split(' // ')[0].lower() != self.commander_name

    def synergy(self, record):
        """(forca de 0 a ~1.6, [motivos]) da carta com os estilos ativos."""
        flags, cmc = record[R_FLAGS], record[R_CMC]
        parts = []
        tags = record[R_TAGS]
        text_points = {}
        for position in range(0, len(tags), 2):
            theme = self.theme_index.get(tags[position])
            if theme:
                text_points[theme] = tags[position + 1]

        for theme, weight in self.weights.items():
            if theme == 'tribal':
                continue
            points = text_points.get(theme, 0)
            text_match = 0.5 + 0.5 * min(points, 6) / 6 if points else 0.0
            member = _member(theme, flags, cmc)
            if theme in _GRAVEYARD_THEMES and self.graveyard_objects:
                wanted = flags & F_GY_ANY
                if text_match and wanted and not wanted & self.graveyard_objects:
                    # Recursao de outro tipo de carta (terrenos, artefatos) nao serve a este comandante
                    text_match *= 0.4
                if self.graveyard_objects & F_GY_CREATURE and flags & F_VALUE_BODY:
                    # Comandante que devolve criaturas: toda criatura que rende ao entrar ou morrer joga de novo
                    member = max(member, 0.5)
            if theme == 'tokens' and self.tribes and text_match and not (
                    flags & F_CHANGELING or any(t in self.tribes for t in record[R_TYPES])
                    or any(t in self.tribes for t in record[R_MENTIONS])):
                # Comandante tribal: ficha de outro tipo de criatura vale pouco
                text_match *= 0.7
            match = max(text_match, member)
            if text_match and member:
                match += 0.15
            role = ROLE_THEMES.get(theme)
            if match and role and record[R_ROLES] & _role_bits(role) and not member:
                match = min(match, 0.36)  # abaixo do corte de sinergia; ainda desempata dentro da funcao
            if match:
                parts.append((weight * match, BY_ID[theme]['name']))

        if self.tribes:
            weight = self.weights['tribal']
            member = [t for t in record[R_TYPES] if t in self.tribes]
            mention = [t for t in record[R_MENTIONS] if t in self.tribes]
            if not member and flags & F_CHANGELING:
                member = sorted(self.tribes)[:1]
            if mention and member:
                parts.append((weight * 1.15, 'Tribo: %s' % mention[0].title()))
            elif mention:
                parts.append((weight * 1.0, 'Ajuda %s' % _plural(mention[0]).title()))
            elif member:
                parts.append((weight * 0.8, 'Tribo: %s' % member[0].title()))
            elif text_points.get('tribal') and not record[R_MENTIONS]:
                # Suporte tribal generico ("escolha um tipo de criatura")
                parts.append((weight * 0.62, 'Suporte tribal'))
        elif 'tribal' in self.weights and text_points.get('tribal') and not record[R_MENTIONS]:
            parts.append((self.weights['tribal'] * 0.7, 'Suporte tribal'))

        if not parts:
            return 0.0, []
        parts.sort(key=lambda part: -part[0])
        strength = parts[0][0]
        if len(parts) > 1:
            strength += 0.5 * parts[1][0]
        if len(parts) > 2:
            strength += 0.25 * parts[2][0]
        return strength, [label for _, label in parts[:3]]

    def pool(self):
        """Todas as cartas permitidas, ja pontuadas: [(record, sinergia, motivos, popularidade)]."""
        if self._pool is None:
            pool = []
            for record in self.index['cards']:
                if not self.allowed(record):
                    continue
                strength, why = self.synergy(record)
                pool.append((record, strength, why, popularity(record[R_RANK])))
            self._pool = pool
        return self._pool

    # Nota final de uma carta como peca de sinergia
    @staticmethod
    def synergy_score(strength, pop):
        return strength * (0.2 + 0.8 * pop ** 0.55)

    # Nota de uma carta dentro de uma funcao (ramp, compra...): popularidade manda,
    # sinergia com o comandante desempata a favor das que combinam
    @staticmethod
    def role_score(record, strength, pop, role):
        value = pop * (1 + 0.6 * min(strength, 1.2))
        cmc = record[R_CMC]
        if role == 'ramp':
            value *= 1.15 if cmc <= 2 else (1.0 if cmc == 3 else (0.8 if cmc == 4 else 0.55))
        elif role == 'removal':
            value *= 1.1 if cmc <= 2 else (1.0 if cmc <= 3 else 0.85)
        return value


SYNERGY_MIN = 0.42


def _role_bits(category):
    return {
        'ramp': ROLE_RAMP, 'draw': ROLE_DRAW, 'removal': ROLE_REMOVAL, 'wipe': ROLE_WIPE,
        'protection': ROLE_PROTECTION | ROLE_COUNTER,
    }.get(category, 0)


# Terrenos populares que so prestam em um tipo de deck
_LAND_NEEDS = {
    'Field of the Dead': 'colors3', 'Three Tree City': 'tribal', 'Cavern of Souls': 'tribal',
    'Unclaimed Territory': 'tribal', 'Secluded Courtyard': 'tribal',
}


def ranked(scorer, category):
    """Cartas de uma secao, da melhor para a pior: [(record, sinergia, motivos, nota)]."""
    result = []
    if category == 'synergy':
        for record, strength, why, pop in scorer.pool():
            if strength >= SYNERGY_MIN and not record[R_FLAGS] & F_LAND:
                result.append((record, strength, why, scorer.synergy_score(strength, pop)))
        # Rendimento decrescente dentro de cada estilo: a 30a carta de cemiterio vale
        # menos que a 3a de sacrificio, para a lista cobrir todos os estilos ativos
        result.sort(key=lambda item: (-item[3], item[0][R_NAME]))
        seen = {}
        spread = []
        for record, strength, why, value in result:
            theme = why[0] if why else ''
            position = seen.get(theme, 0)
            seen[theme] = position + 1
            spread.append((record, strength, why, value / (1 + 0.035 * position)))
        result = spread
    elif category == 'land':
        mono = scorer.color_count <= 1
        tribal = bool(scorer.tribes)
        for record, strength, why, pop in scorer.pool():
            flags = record[R_FLAGS]
            if not flags & F_LAND or flags & F_BASIC:
                continue
            if mono and flags & F_FIXER:
                continue
            needs = _LAND_NEEDS.get(record[R_NAME])
            if needs == 'colors3' and scorer.color_count < 3 or needs == 'tribal' and not tribal:
                continue
            value = pop * (1 + 0.5 * min(strength, 1.2))
            named = record[R_TYPES]  # cores dos terrenos basicos que ele busca
            if named:
                useful = sum(1 for color in named if color in scorer.commander['identity'])
                if not useful:
                    continue
                if useful < len(named):
                    value *= 0.55
            result.append((record, strength, why, value))
    else:
        bits = _role_bits(category)
        # Limpeza de tribo ("destrua o que nao for do tipo escolhido") so serve a deck de tribo
        tribal_only = (scorer.index.get('traits') or {}) if category == 'wipe' and not scorer.tribes else {}
        for record, strength, why, pop in scorer.pool():
            if record[R_ROLES] & bits and not record[R_FLAGS] & F_LAND:
                if tribal_only and tribal_only.get(record[R_ID], 0) & T_TRIBAL_WIPE:
                    continue
                result.append((record, strength, why, scorer.role_score(record, strength, pop, category)))
    result.sort(key=lambda item: (-item[3], item[0][R_NAME]))
    return result


def goodstuff(scorer, creatures_only=False):
    """As cartas mais usadas na identidade do comandante, com um empurrao para as que combinam."""
    result = []
    for record, strength, why, pop in scorer.pool():
        flags = record[R_FLAGS]
        if flags & F_LAND or not record[R_RANK]:
            continue
        if creatures_only and not flags & F_CREATURE:
            continue
        result.append((record, strength, why, pop * (1 + 0.6 * min(strength, 1.2))))
    result.sort(key=lambda item: (-item[3], item[0][R_NAME]))
    return result


# Decks que vivem de magicas ou de permanentes que nao sao criaturas levam menos criaturas
_FEW_CREATURES = {'spellslinger', 'storm', 'spellcopy', 'superfriends', 'counterspells', 'control', 'bigspells',
                  'xspells', 'extraturns', 'wheels', 'stax', 'pillowfort', 'gravespells', 'cycling'}
_SOME_CREATURES = {'artifacts', 'equipment', 'enchantress', 'auras', 'voltron', 'vehicles', 'sagas', 'treasure',
                   'foodclue', 'mill', 'burn', 'groupslug', 'grouphug', 'lands', 'chaos', 'energy'}


# Teto de cartas que nao sao criatura, por tipo: (tipo, teto comum, teto quando o deck e
# sobre aquele tipo, estilos que contam). Sem isso um comandante sem tema vira uma pilha de
# artefatos populares, e um de equipamentos leva 40 artefatos e 8 criaturas.
TYPE_CAPS = [
    (F_ARTIFACT, 18, 28, {'artifacts', 'equipment', 'vehicles', 'colorless', 'treasure', 'voltron', 'foodclue',
                          'energy'}),
    (F_ENCHANTMENT, 14, 28, {'enchantress', 'auras', 'sagas', 'voltron', 'pillowfort'}),
    (F_INSTANT, 15, 24, {'spellslinger', 'storm', 'spellcopy', 'counterspells', 'control', 'flash', 'gravespells'}),
    (F_SORCERY, 12, 18, {'spellslinger', 'storm', 'spellcopy', 'bigspells', 'xspells', 'gravespells', 'wheels',
                         'extraturns', 'burn'}),
    (F_PLANESWALKER, 4, 14, {'superfriends', 'proliferate'}),
]


def type_caps(scorer):
    """[(bit do tipo, teto)] que valem para este comandante."""
    themes = set(scorer.weights)
    caps = []
    for bit, limit, themed, styles in TYPE_CAPS:
        if bit == F_ARTIFACT and not scorer.commander['identity']:
            limit = 44  # deck incolor e feito de artefatos
        elif themes & styles:
            limit = themed
        caps.append((bit, limit))
    return caps


def creature_minimum(scorer):
    """Quantas criaturas a lista pronta leva no minimo, pelo estilo principal do comandante."""
    ordered = sorted(scorer.weights, key=lambda theme: -scorer.weights[theme])
    if not ordered:
        return 22
    if ordered[0] in _FEW_CREATURES:
        return 8
    if set(ordered[:3]) & (_FEW_CREATURES | _SOME_CREATURES):
        return 16
    return 22


# ------------------------------------------------------------------- respostas

def present(items, limit=None):
    """Transforma [(record, sinergia, motivos, ...)] em dicionarios para o navegador."""
    items = items[:limit] if limit else items
    ids = [item[0][R_ID] for item in items]
    rows = {row['id']: row for row in Card.objects.filter(id__in=ids).values(
        'id', 'mana_cost', 'type_line', 'image_normal')}
    cards = []
    for item in items:
        record, strength, why = item[0], item[1], item[2]
        row = rows.get(record[R_ID])
        if not row:
            continue  # carta saiu do catalogo depois que o indice foi montado
        cards.append(card_payload(record, row, strength, why))
    return cards


def card_payload(record, row, strength=0.0, why=()):
    flags = record[R_FLAGS]
    roles = role_names(record[R_ROLES], flags)
    reasons = list(why) if strength >= SYNERGY_MIN else []
    for role in roles:
        label = ROLE_LABELS.get(role)
        if label and label not in reasons and role != 'land':
            reasons.append(label)
    if not reasons and not flags & F_LAND and record[R_RANK] and record[R_RANK] <= 3000:
        reasons.append('Muito usada')
    return {
        'id': record[R_ID],
        'name': record[R_NAME],
        'img': row.get('image_normal') or '',
        'mc': row.get('mana_cost') or '',
        'cmc': record[R_CMC],
        'tl': (row.get('type_line') or '').split(' // ')[0],
        'g': type_group(flags),
        'roles': roles,
        'syn': round(min(strength, 1.6), 2) if strength >= SYNERGY_MIN else 0,
        'why': reasons[:4],
        'price': record[R_PRICE],
        'rank': record[R_RANK],
        'gc': bool(flags & F_GAME_CHANGER),
        'basic': bool(flags & F_BASIC),
    }


SECTION_SIZES = {'synergy': 72, 'ramp': 30, 'draw': 30, 'removal': 30, 'wipe': 16, 'protection': 20, 'land': 36}


def suggestions(scorer):
    """Sugestoes por secao para o comandante."""
    sections = []
    role_bits = ROLE_RAMP | ROLE_DRAW | ROLE_REMOVAL | ROLE_WIPE | ROLE_PROTECTION | ROLE_COUNTER
    for category in CATEGORIES:
        items = ranked(scorer, category['id'])
        if category['id'] == 'synergy' and len(items) < SECTION_SIZES['synergy']:
            have = {item[0][R_ID] for item in items}
            items = items + [item for item in goodstuff(scorer)
                             if item[0][R_ID] not in have and not item[0][R_ROLES] & role_bits][
                                 :SECTION_SIZES['synergy'] - len(items)]
        sections.append({
            'id': category['id'], 'name': category['name'], 'icon': category['icon'],
            'target': category['target'], 'desc': category['desc'],
            'total': len(items),
            'cards': present(items, SECTION_SIZES[category['id']]),
        })
    return sections


# Quantos terrenos nao basicos valem a pena, pelo numero de cores
NONBASIC_LANDS = {0: 16, 1: 8, 2: 15, 3: 21, 4: 26, 5: 29}
# Teto de cartas por valor de mana entre as magicas (deixa folga para a sinergia)
CURVE_CAPS = {0: 4, 1: 11, 2: 17, 3: 16, 4: 12, 5: 8, 6: 5, 7: 4}


ROLE_ORDER = ('ramp', 'draw', 'removal', 'wipe', 'protection')

# Quantas criaturas da tribo um deck tribal leva no minimo, quando existem tantas que prestam
TRIBE_MINIMUM = 24
# Quantas cartas de cada funcao cabem alem da meta antes de o deck virar so aquilo
ROLE_SLACK = {'ramp': 3, 'draw': 4, 'removal': 4, 'wipe': 2, 'protection': 3}


def autobuild(scorer, commander_cost=''):
    """Lista pronta de 99 cartas: [(record, sinergia, motivos, quantidade)]."""
    targets = {c['id']: c['target'] for c in CATEGORIES}
    land_total = targets['land'] + (1 if scorer.commander.get('cmc', 0) >= 6 else 0)
    spell_total = 99 - land_total

    themed_roles = {ROLE_THEMES[theme] for theme in scorer.weights if theme in ROLE_THEMES}
    caps = {role: targets[role] + ROLE_SLACK[role] + (3 if role in themed_roles else 0) for role in ROLE_ORDER}
    bits = {role: _role_bits(role) for role in ROLE_ORDER}

    picked = {}
    order = []
    curve = {}
    role_count = {role: 0 for role in ROLE_ORDER}
    locked = set()  # cartas que entraram para bater a meta de uma funcao
    kinds = type_caps(scorer)
    kind_count = {bit: 0 for bit, _ in kinds}
    kind_limit = dict(kinds)

    def kind_of(record):
        flags = record[R_FLAGS]
        if flags & F_CREATURE:
            return None
        for bit, _ in kinds:
            if flags & bit:
                return bit
        return None

    def roles_of(record):
        return [role for role in ROLE_ORDER if record[R_ROLES] & bits[role]]

    def take(item, respect_curve=True, respect_caps=True, respect_kinds=None, reserve=0):
        record = item[0]
        if respect_kinds is None:
            respect_kinds = respect_caps
        if record[R_ID] in picked:
            return False
        slot = min(record[R_CMC], 7)
        if respect_curve and curve.get(slot, 0) >= CURVE_CAPS[slot]:
            return False
        roles = roles_of(record)
        if respect_caps and roles and role_count[roles[0]] >= caps[roles[0]]:
            return False
        kind = kind_of(record)
        if respect_kinds and kind and kind_count[kind] >= kind_limit[kind] - (reserve if kind == F_ARTIFACT else 0):
            return False
        picked[record[R_ID]] = item
        order.append(item)
        curve[slot] = curve.get(slot, 0) + 1
        for role in roles:
            role_count[role] += 1
        if kind:
            kind_count[kind] += 1
        return True

    def drop(item):
        record = item[0]
        del picked[record[R_ID]]
        order.remove(item)
        curve[min(record[R_CMC], 7)] -= 1
        for role in roles_of(record):
            role_count[role] -= 1
        kind = kind_of(record)
        if kind:
            kind_count[kind] -= 1

    synergy = ranked(scorer, 'synergy')
    functional = sum(targets[r] for r in role_count)
    core = spell_total - functional

    # 1. O nucleo de sinergia (guardando lugar entre os artefatos para as pedras de mana)
    for item in synergy:
        if len(order) >= core:
            break
        take(item, reserve=8)

    # 2. Cada funcao ate a meta, contando o que a sinergia ja trouxe
    for role in ROLE_ORDER:
        options = ranked(scorer, role)
        for respect_kinds in (True, False):  # primeiro sem estourar um tipo de carta; depois o que houver
            for item in options:
                if role_count[role] >= targets[role] or len(order) >= spell_total:
                    break
                if take(item, respect_curve=role != 'wipe', respect_caps=False, respect_kinds=respect_kinds):
                    locked.add(item[0][R_ID])

    # 3. Sobrou espaco: mais sinergia e depois as cartas mais usadas na identidade
    for item in synergy:
        if len(order) >= spell_total:
            break
        take(item)
    popular = goodstuff(scorer)
    for respect_curve, respect_caps in ((True, True), (False, True), (False, False)):
        for item in popular:
            if len(order) >= spell_total:
                break
            take(item, respect_curve=respect_curve, respect_caps=respect_caps)

    # 4. Criaturas de menos: troca as ultimas cartas que nao sao criatura pelas melhores criaturas
    def creature_count():
        return sum(1 for item in order if item[0][R_FLAGS] & F_CREATURE)

    missing = creature_minimum(scorer) - creature_count()
    if missing > 0:
        # Nao mexe no que garante a meta de uma funcao (a unica limpeza de mesa, por exemplo)
        replaceable = [item for item in reversed(order)
                       if not item[0][R_FLAGS] & F_CREATURE and item[0][R_ID] not in locked
                       and all(role_count[role] > targets[role] for role in roles_of(item[0]))]
        for candidate in goodstuff(scorer, creatures_only=True):
            if missing <= 0 or not replaceable:
                break
            if candidate[0][R_ID] in picked:
                continue
            out = replaceable.pop(0)
            drop(out)
            if take(candidate, respect_curve=False):
                missing -= 1
            else:
                take(out, respect_curve=False, respect_caps=False)
                replaceable.insert(0, out)

    # 5. Deck tribal com pouca gente da tribo: as cartas mais fracas de fora dao lugar a membros.
    #    Sem isso os outros estilos do comandante (fichas, agressivo...) ocupam o deck e um
    #    Edgar Markov sai com 13 vampiros.
    if scorer.tribes:
        def in_tribe(record):
            return bool(record[R_FLAGS] & F_CHANGELING) or any(t in scorer.tribes for t in record[R_TYPES])

        def helps_tribe(item):
            return in_tribe(item[0]) or any(t in scorer.tribes for t in item[0][R_MENTIONS])

        missing = TRIBE_MINIMUM - sum(1 for item in order if in_tribe(item[0]))
        if missing > 0:
            members = sorted(
                (item for item in scorer.pool()
                 if in_tribe(item[0]) and item[0][R_FLAGS] & F_CREATURE and not item[0][R_FLAGS] & F_LAND
                 and item[0][R_RANK] and item[0][R_ID] not in picked),
                key=lambda item: (-scorer.synergy_score(item[1], item[3]), item[0][R_NAME]))
            replaceable = [item for item in reversed(order)
                           if not helps_tribe(item) and item[0][R_ID] not in locked
                           and all(role_count[role] > targets[role] for role in roles_of(item[0]))]
            for candidate in members:
                if missing <= 0 or not replaceable:
                    break
                out = replaceable.pop(0)
                drop(out)
                if take(candidate, respect_caps=False):
                    missing -= 1
                else:
                    take(out, respect_curve=False, respect_caps=False)
                    replaceable.insert(0, out)

    result = [(record, strength, why, 1) for record, strength, why, _ in order]

    # 4. Terrenos: os nao basicos mais uteis e o resto em basicos, pelos simbolos de mana
    colors = scorer.commander['identity']
    wanted = NONBASIC_LANDS[len(colors)]
    basics = scorer.index['basics']
    if not colors and 'Wastes' not in basics:
        wanted = land_total
    lands = ranked(scorer, 'land')[:wanted]
    result += [(record, strength, why, 1) for record, strength, why, _ in lands]

    remaining = land_total - len(lands)
    if remaining > 0:
        costs = Card.objects.filter(id__in=[item[0][R_ID] for item in order]).values_list('mana_cost', flat=True)
        pips = {color: 0 for color in colors}
        for cost in list(costs) + [commander_cost or '']:
            for color in colors:
                pips[color] += (cost or '').count(color)
        for name, quantity in split_basics(colors, pips, remaining).items():
            record = basics.get(name)
            if record and quantity:
                result.append((record, 0.0, [], quantity))
    return result


def split_basics(colors, pips, total):
    """Divide `total` terrenos basicos entre as cores, na proporcao dos simbolos de mana."""
    if total <= 0:
        return {}
    if not colors:
        return {'Wastes': total}
    weight = sum(pips.get(c, 0) for c in colors)
    shares = {}
    for color in colors:
        share = (pips.get(color, 0) / weight) if weight else 1 / len(colors)
        shares[color] = share * total
    counts = {color: max(int(shares[color]), 1 if total >= len(colors) else 0) for color in colors}
    while sum(counts.values()) < total:
        color = max(colors, key=lambda c: shares[c] - counts[c])
        counts[color] += 1
    while sum(counts.values()) > total:
        color = max(colors, key=lambda c: counts[c] - shares[c])
        counts[color] -= 1
    return {BASIC_BY_COLOR[color]: counts[color] for color in colors}


def search_cards(scorer, query, limit=12):
    """Busca livre por nome dentro da identidade de cor (para adicionar qualquer carta)."""
    words = query.lower().split()
    if not words:
        return []
    found = []
    for item in scorer.pool():
        name = item[0][R_NAME].lower()
        if all(word in name for word in words):
            found.append((not name.startswith(words[0]), -item[3], item))
    found.sort(key=lambda entry: (entry[0], entry[1]))
    return present([entry[2] for entry in found[:limit]])


def lookup(index, names):
    """Registros do indice pelos nomes (para reabrir um deck salvo): {nome em minusculas: registro}."""
    wanted = {name.lower() for name in names}
    wanted |= {name.split(' // ')[0].lower() for name in names}
    found = {}
    for record in index['cards']:
        key = record[R_NAME].lower()
        front = key.split(' // ')[0]
        if key in wanted or front in wanted:
            found[key] = record
            found.setdefault(front, record)
    return found
