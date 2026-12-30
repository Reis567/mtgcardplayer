"""ALTERAR: o que os jogadores poem a mao em cima de uma permanente, um efeito de cada vez e com prazo.

So dados: nada de Django. Quem grava e realtime/alterar.py; quem soma e engine/stats.py.

table_state['efeitos'] = {id da carta: [efeito, ...]}, na ordem em que entraram. Um efeito:
    i   id curto                      l   de onde veio (texto livre, "Overrun")
    p t +poder/+resistencia           b   [poder, resistencia] de base (None = fica como esta)
    kw  palavras que ganha            no  palavras que perde
    mute  perde todas as habilidades  sw  troca poder com resistencia
    add tipos que ganha a mais        sub subtipo, col letras de cor ('' = incolor), off deixa de ser criatura
    hold nao desvira                  lab so uma marca ("Monstruosa")
    u   ate quando: 'turn' (este turno), 'next' (o comeco do proximo turno de `s`), 'while' (enquanto `src`
        estiver no campo), 'once' (so com hold: na proxima vez que ela desviraria), 'always'
    n   turno em que entrou           s   assento de quem pos          src carta que sustenta ('while')
"""
import re

from .bonus import KEYWORDS

KEY = 'efeitos'
UNTIL = ('turn', 'next', 'while', 'once', 'always')
# as palavras que a conta do combate entende; 'locked' = nao ataca nem bloqueia
WORDS = tuple(word for word in KEYWORDS if word != 'ward') + ('unblockable', 'cant_block', 'locked', 'infect')
TYPES = ('creature', 'artifact', 'enchantment', 'land')
TYPE_NAMES = {'creature': 'Creature', 'artifact': 'Artifact', 'enchantment': 'Enchantment', 'land': 'Land'}
MOST = 24           # efeitos por carta
_CHAPTER = re.compile(r'^((?:[IVX]+(?:, )?)+) (?:\u2014|-) (.+)$', re.M)
_ROMAN = ('', 'I', 'II', 'III', 'IV', 'V', 'VI', 'VII', 'VIII', 'IX', 'X')


def rows(table, card_id):
    saved = (table or {}).get(KEY)
    found = saved.get(str(card_id)) if isinstance(saved, dict) else None
    return [item for item in found if isinstance(item, dict)] if isinstance(found, list) else []


def alive(item, turn, active, on_field=None):
    until = item.get('u')
    if until == 'turn':
        return item.get('n') == turn
    if until == 'next':
        return not (turn > (item.get('n') or 0) and active == item.get('s'))
    if until == 'while' and on_field is not None:
        return item.get('src') in on_field
    return True


def active_rows(table, turn, active, on_field=None):
    """{id da carta: [efeitos que valem agora]}"""
    saved = (table or {}).get(KEY)
    if not isinstance(saved, dict):
        return {}
    out = {}
    for card_id in saved:
        kept = [item for item in rows(table, card_id) if alive(item, turn, active, on_field)]
        if kept:
            out[card_id] = kept
    return out


def held(table, turn, active, on_field, seat_of_card, seat):
    """Os ids de `seat` que um efeito nao deixa desvirar agora (o turno ja virou nos argumentos? nao: ainda o anterior)."""
    return [card_id for card_id, found in active_rows(table, turn, active, on_field).items()
            if seat_of_card.get(card_id) == seat and any(item.get('hold') and item.get('u') != 'turn' for item in found)]


def prune(table, turn, active, on_field, untapped=()):
    """Tira o que venceu, o que perdeu a carta e o "so na proxima vez" de quem passou pela etapa de desvirar."""
    saved = table.get(KEY)
    if not isinstance(saved, dict) or not saved:
        return
    out = {}
    for card_id in saved:
        if card_id not in on_field:
            continue
        kept = [item for item in rows(table, card_id) if alive(item, turn, active, on_field)
                and not (item.get('u') == 'once' and card_id in untapped)]
        if kept:
            out[card_id] = kept
    if out != saved:
        table[KEY] = out


def words_of(found, counters=None):
    """(ganha, perde) destes efeitos. Marcador com nome de habilidade ('flying') tambem da a habilidade."""
    got = {name for name, amount in (counters or {}).items() if name in KEYWORDS and _int(amount) > 0}
    lost = set()
    for item in found or ():
        for word in item.get('no') or ():
            lost.add(word)
            got.discard(word)
        for word in item.get('kw') or ():      # o mais novo manda
            got.add(word)
            lost.discard(word)
    return got, lost


def dress(type_line, found):
    """A linha de tipo como esta agora."""
    front, sep, back = (type_line or '').partition(' // ')
    head, dash, tail = front.partition('\u2014')
    words, subs = head.split(), tail.split()
    for item in found or ():
        for name in item.get('add') or ():
            word = TYPE_NAMES.get(name)
            if word and word not in words:
                words.append(word)
        if item.get('off') and 'Creature' in words:
            words.remove('Creature')
        for name in str(item.get('sub') or '').split():
            if name not in subs:
                subs.append(name)
    return ' '.join(words) + (' \u2014 ' + ' '.join(subs) if subs else '') + sep + back


def _int(value):
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


# ---------------------------------------------------------------- saga
def chapters(type_line, text):
    """{numero: texto} dos capitulos de uma Saga, ou {}."""
    if not re.search(r'\bSaga\b', (type_line or '').split(' // ')[0]):
        return {}
    out = {}
    for names, said in _CHAPTER.findall(text or ''):
        for name in names.split(', '):
            if name in _ROMAN:
                out[_ROMAN.index(name)] = said.strip()
    return out


def roman(number):
    return _ROMAN[number] if 0 < number < len(_ROMAN) else str(number)


# Defesa impressa das batalhas (o catalogo de cartas nao guarda esse numero)
DEFENSE = {
    'Alara': 7, 'Amonkhet': 4, 'Arcavios': 7, 'Azgol': 4, 'Belenon': 5, 'Dominaria': 5, 'Eldraine': 4, 'Ergamon': 5, 'Fiora': 4,
    'Gobakhan': 3, 'Ikoria': 6, 'Innistrad': 5, 'Ixalan': 4, 'Kaladesh': 4, 'Kaldheim': 4, 'Kamigawa': 4, 'Karsus': 4, 'Kylem': 5,
    'Lorwyn': 5, 'Mercadia': 4, 'Moag': 5, 'Muraganda': 6, 'New Capenna': 4, 'New Phyrexia': 6, 'Pyrulea': 4, 'Ravnica': 4,
    'Regatha': 5, 'Segovia': 4, 'Shandalar': 4, 'Tarkir': 5, 'Theros': 4, 'Tolvada': 5, 'Ulgrotha': 5, 'Vryn': 4, 'Xerex': 4,
    'Zendikar': 3}


def defense_of(name):
    front = (name or '').split(' // ')[0]
    return DEFENSE.get(front[len('Invasion of '):]) if front.startswith('Invasion of ') else None
