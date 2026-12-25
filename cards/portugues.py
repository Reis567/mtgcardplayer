"""Cartas em portugues: nome, texto e busca.

So entra o que saiu impresso: os dados vem do Scryfall pelo comando import_portugues e
ficam em CardPt, por oracle_id. Carta sem versao em portugues nao tem linha, e as
funcoes daqui devolvem vazio: nada e traduzido por conta propria.

    name_pt(card)               'Raio' ou ''
    names_for(oracle_ids)       {oracle_id: nome} de varias cartas
    text_pt(card)               {'name', 'type_line', 'text'[, 'back']} ou None
    match_names(termo, limit)   [oracle_id], nome exato primeiro
    names_en(termo)             o mesmo, em nomes em ingles, para quem indexa pelo nome
    text_matches(termo)         queryset de oracle_id com o termo no texto traduzido

Os nomes ficam em memoria (a busca por pedaco nao le o banco); os textos, no banco.
"""
import difflib
import re
import threading
import time
import unicodedata
from datetime import date
from uuid import UUID

from django.db.models import Case, Count, IntegerField, Max, Q, When

from .models import Card, CardPt

_LETTERS = {code: base for code in range(0xC0, 0x180)
            if (base := unicodedata.normalize('NFKD', chr(code))[0]).isascii()}
_LETTERS |= str.maketrans({'\u2014': '-', '\u2013': '-', 'æ': 'ae', 'Æ': 'ae', 'œ': 'oe', 'Œ': 'oe', 'ø': 'o', 'ß': 'ss'})
_APOSTROPHES = re.compile("['\u2019\u2018`\u00b4]")
_NOT_WORD = re.compile(r'[^a-z0-9]+')


def fold(text):
    """Sem acento, minusculas, pontuacao vira espaco: 'Jace, o Escultor' = 'jace o escultor'."""
    text = (text or '').translate(_LETTERS)
    if not text.isascii():
        text = unicodedata.normalize('NFKD', text)
        text = ''.join(ch for ch in text if not unicodedata.combining(ch))
    text = text.lower()
    return _NOT_WORD.sub(' ', _APOSTROPHES.sub('', text)).strip()


# ------------------------------------------------------------ nomes, em memoria

class Names:
    """Todos os nomes em portugues. Cada item: (chaves, oracle_id, nome, nome em ingles, posto)."""

    __slots__ = ('rows', 'by_id', 'by_english', 'exact_key')

    def __init__(self, rows, ranks):
        self.rows, self.by_id, self.by_english, self.exact_key = [], {}, {}, {}
        for oracle_id, name, back, english, others in rows:
            keys = [fold(name)]
            if back:
                keys.append(fold(back))
                keys.append(keys[0] + ' ' + keys[1])     # "Fogo // Gelo" digitado inteiro
            keys += [fold(other) for other in others.split('\n') if other]
            shown = name + ' // ' + back if back else name
            row = (tuple(keys), oracle_id, shown, english, ranks.get(oracle_id) or 10 ** 9)
            self.by_id[oracle_id] = row
            self.by_english[english] = row
            self.rows.append(row)
            for key in dict.fromkeys(keys):
                self.exact_key.setdefault(key, []).append(row)
        self.rows.sort(key=lambda row: row[4])           # as mais usadas primeiro em cada grupo

    def exact(self, text):
        key = fold(text)
        return self.exact_key.get(key, []) if key else []

    def search(self, text, limit=None):
        """[(grupo, linha)]: 0 nome exato, 1 comeca com, 2 comeco de palavra, 3 no meio."""
        key = fold(text)
        if len(key) < 2:
            return []
        groups = ([], [], [], [])
        spaced = ' ' + key
        for row in self.rows:
            best = 4
            for name in row[0]:
                at = name.find(key)
                if at < 0:
                    continue
                best = min(best, 0 if name == key else 1 if at == 0 else 2 if spaced in name else 3)
            if best < 4:
                groups[best].append(row)
        found = [(place, row) for place, group in enumerate(groups) for row in group]
        return found[:limit] if limit else found

    def near(self, text, limit=3):
        """Nomes parecidos (erro de digitacao)."""
        key = fold(text)
        if len(key) < 4:
            return []
        slack = max(3, len(key) // 4)
        near = [other for other in self.exact_key if abs(len(other) - len(key)) <= slack]
        found = []
        for other in difflib.get_close_matches(key, near, n=limit, cutoff=0.74):
            found.extend(row for row in self.exact_key[other] if row not in found)
        return found[:limit]


CHECK_EVERY = 60        # segundos entre conferencias da tabela
_lock = threading.Lock()
_names = {'index': None, 'signature': None, 'checked': 0.0}


def _signature():
    stats = CardPt.objects.aggregate(total=Count('id'), newest=Max('id'))
    return stats['total'], stats['newest']


def names():
    """Indice de nomes pronto (refeito quando a tabela ganha ou perde cartas)."""
    now = time.time()
    if _names['index'] is not None and now - _names['checked'] < CHECK_EVERY:
        return _names['index']
    with _lock:
        signature = _signature()
        if _names['index'] is None or signature != _names['signature']:
            ranks = {}
            if signature[0]:
                ranks = dict(Card.objects.filter(is_primary=True, edhrec_rank__isnull=False, oracle_id__isnull=False)
                             .order_by().values_list('oracle_id', 'edhrec_rank'))
            rows = CardPt.objects.order_by().values_list('oracle_id', 'name', 'back_name', 'name_en', 'other_names')
            _names.update(index=Names(rows.iterator(chunk_size=2000), ranks), signature=signature)
            from . import typo
            typo.warm()
        _names['checked'] = time.time()
        return _names['index']


def forget():
    """Joga o indice fora (depois do import e nos testes)."""
    _names.update(index=None, signature=None, checked=0.0)


def _as_id(value):
    if value is None or isinstance(value, UUID):
        return value
    try:
        return UUID(str(value))
    except ValueError:
        return None


def name_pt(card):
    """Nome oficial em portugues ('Frente // Verso' em carta de duas faces), ou ''."""
    return _shown(names().by_id.get(_as_id(getattr(card, 'oracle_id', None))))


def _shown(row):
    """O nome em portugues da linha; '' se nao ha ou se e igual ao nome em ingles."""
    return row[2] if row and row[2] != row[3] else ''


def name_by_english(name):
    return _shown(names().by_english.get(name))


def names_for(oracle_ids):
    by_id = names().by_id
    found = {}
    for value in oracle_ids:
        name = _shown(by_id.get(_as_id(value)))
        if name:
            found[value] = name
    return found


def match_names(term, limit=None):
    """[oracle_id] das cartas cujo nome em portugues bate com o termo, o exato primeiro."""
    return [row[1] for _place, row in names().search(term, limit)]


def names_en(term, limit=None):
    """[(grupo, nome em ingles)] para as buscas que so conhecem o nome. Grupo 0 = exato."""
    return [(place, row[3]) for place, row in names().search(term, limit)]


def exact_en(term):
    """Nomes em ingles das cartas com exatamente esse nome em portugues (mais de um = ambiguo)."""
    return list(dict.fromkeys(row[3] for row in names().exact(term)))


# ------------------------------------------------------------- busca por efeito

# Impressoes antigas e novas escrevem a mesma coisa de jeitos diferentes, e o jogador
# escreve do jeito dele. As duas pontas passam pela mesma regra: "compre um card" e
# "compre uma carta" se encontram.
_SAME = [
    (re.compile(r'\b(um|o|do|no|ao|dois|este|esse|outro|os|dos|nos|aos|deste|desse|neste|nesse|aquele|todos os|proximo|primeiro|segundo) cards?\b'),
     lambda m: _FEMININE[m.group(1)] + (' cartas' if m.group(0).endswith('s') else ' carta')),
    (re.compile(r'\bcards\b'), 'cartas'),
    (re.compile(r'\bcard\b'), 'carta'),
    (re.compile(r'\b(entrar?|entram|entrarem|entre) em jogo\b'), r'\1 no campo de batalha'),
    (re.compile(r'\bjogue a magica\b'), 'conjure a magica'),
]
_FEMININE = {
    'um': 'uma', 'o': 'a', 'do': 'da', 'no': 'na', 'ao': 'a', 'dois': 'duas', 'este': 'esta', 'esse': 'essa',
    'outro': 'outra', 'os': 'as', 'dos': 'das', 'nos': 'nas', 'aos': 'as', 'deste': 'desta', 'desse': 'dessa',
    'neste': 'nesta', 'nesse': 'nessa', 'aquele': 'aquela', 'todos os': 'todas as', 'proximo': 'proxima',
    'primeiro': 'primeira', 'segundo': 'segunda',
}


def _same(text):
    for pattern, new in _SAME:
        text = pattern.sub(new, text)
    return text


def search_key(*texts):
    """Texto pronto para busca, com espaco nas pontas para casar comeco de palavra."""
    return ' ' + _same(fold(' '.join(t for t in texts if t))) + ' '


# "destruir" acha "destrua" e "destroi"; "comprar" acha "compre"
_INFINITIVE = re.compile(r'^([a-z]{3,})(?:ar|er|ir)$')
_SHORT = {'a', 'o', 'e', 'de', 'da', 'do', 'as', 'os', 'em', 'um', 'na', 'no'}


def text_words(term):
    """Os comecos de palavra que o texto precisa ter."""
    words = _same(fold(term)).split()
    words = [word for word in words if word not in _SHORT] or words
    return [_INFINITIVE.sub(r'\1', word) for word in dict.fromkeys(words)][:8]


def text_rows(term):
    """CardPt com todas as palavras do termo no texto traduzido (nenhuma, se o termo for curto)."""
    words = text_words(term)
    if not words or max(len(word) for word in words) < 3:
        return CardPt.objects.none()
    rows = CardPt.objects.order_by()
    for word in words:
        rows = rows.filter(search_text__contains=' ' + word)
    return rows


def text_matches(term):
    return text_rows(term).values('oracle_id')


def name_matches(term):
    """Os oracle_id das cartas com o termo em algum lugar do nome em portugues: a lista que
    sai da memoria ou, quando ela e grande demais para ir na consulta, um queryset."""
    key = fold(term)
    if len(key) < 2:
        return []
    found = match_names(term, 901)
    if len(found) <= 900:
        return found
    return CardPt.objects.order_by().filter(name_key__contains=key).values('oracle_id')


def name_q(term):
    """Condicao para somar a uma busca de Card (ou ComboCard) pelo nome."""
    return Q(oracle_id__in=name_matches(term))


def text_q(term):
    """Condicao para somar a uma busca de Card pelo texto de regras."""
    return Q(oracle_id__in=text_matches(term))


def closeness(term):
    """Expressao para ordenar Card: 0 o nome e exatamente esse (em qualquer das duas
    linguas), 1 todas as outras, que seguem a ordem de sempre."""
    exact = [row[1] for row in names().exact(term)]
    same = Q(name__iexact=term) | Q(name__istartswith=term + ' // ')
    if exact:
        same |= Q(oracle_id__in=exact)
    return Case(When(same, then=0), default=1, output_field=IntegerField())


def dress(cards):
    """Poe `name_pt` em cada carta de uma pagina de resultados."""
    by_id = names().by_id
    for card in cards:
        card.name_pt = _shown(by_id.get(card.oracle_id))
    return cards


# --------------------------------------------------------------- texto da carta

def row_for(card):
    oracle_id = getattr(card, 'oracle_id', None)
    return CardPt.objects.filter(oracle_id=oracle_id).first() if oracle_id else None


def as_text(row):
    data = {'name': row.name, 'type_line': row.type_line, 'text': row.text}
    if row.back_name:
        data['back'] = {'name': row.back_name, 'type_line': row.back_type_line, 'text': row.back_text}
    return data


def text_pt(card):
    """Nome, tipo e texto impressos em portugues, ou None se a carta nunca saiu em portugues."""
    row = row_for(card)
    return as_text(row) if row else None


# O texto impresso pode ser de uma regra antiga. O que da para conferir sem traduzir:
# simbolos de mana, numeros, habilidades de palavra-chave e o "qualquer alvo" de 2018.

_REMINDER = re.compile(r'\([^()]*\)')
_SYMBOL = re.compile(r'\{([^{}]+)\}')
_NUMBER = re.compile(r'(?<![\w/{+\-])[+\-\u2212]?\d+(?:/[+\-\u2212]?\d+)?')
_TWICE = re.compile(r'\bduas vezes\b', re.I)          # em ingles e "twice", que nao e numero
_ANY_TARGET = re.compile(r'\bany target\b(?! \w+s\b)', re.I)
_WORDS_EN = {'two': 2, 'three': 3, 'four': 4, 'five': 5, 'six': 6, 'seven': 7, 'eight': 8, 'nine': 9, 'ten': 10, 'twenty': 20}
_WORDS_PT = {'dois': 2, 'duas': 2, 'tres': 3, 'quatro': 4, 'cinco': 5, 'seis': 6, 'sete': 7, 'oito': 8, 'nove': 9, 'dez': 10, 'vinte': 20}
# Palavra-chave em ingles -> comeco dela em portugues (sem acento)
KEYWORDS_PT = {
    'Flying': 'voar', 'Trample': 'atropelar', 'Haste': 'impeto', 'Vigilance': 'vigilancia', 'Deathtouch': 'toque mortifero',
    'Lifelink': 'vinculo com a vida', 'First strike': 'iniciativa', 'Double strike': 'golpe duplo', 'Reach': 'alcance',
    'Menace': 'ameacar', 'Hexproof': 'resistencia a magia', 'Indestructible': 'indestrutivel', 'Defender': 'defensor',
    'Flash': 'lampejo', 'Protection': 'protecao', 'Flashback': 'recapitular', 'Cycling': 'reciclar', 'Equip': 'equipar',
}


def without_reminder(text):
    return _REMINDER.sub('', text or '').strip()


def _numbers(text, words):
    text = _TWICE.sub(' ', _SYMBOL.sub(' ', _REMINDER.sub(' ', text)))
    found = {match.replace('\u2212', '-') for match in _NUMBER.findall(text)}
    found |= {str(words[word]) for word in fold(text).split() if word in words}
    return {value for value in found if value not in ('1', '0')}


def _symbols(text):
    """Os conjuntos de simbolos do texto, com e sem os lembretes."""
    return {frozenset(symbol.upper() for symbol in _SYMBOL.findall(part)) for part in (text, _REMINDER.sub(' ', text))}


def differences(english, portuguese, keywords=()):
    """O que no texto em portugues nao bate com o texto atual em ingles: um conjunto com
    'simbolos', 'numeros', 'habilidades' e 'alvo'. Vazio = nada que se possa notar assim."""
    english, portuguese = english or '', portuguese or ''
    found = set()
    # O lembrete entre parenteses vai e vem entre as impressoes: vale com ele ou sem ele
    if not _symbols(english) & _symbols(portuguese):
        found.add('simbolos')
    if _numbers(english, _WORDS_EN) != _numbers(portuguese, _WORDS_PT):
        found.add('numeros')
    folded = ' ' + fold(portuguese) + ' '
    for word in keywords:
        translated = KEYWORDS_PT.get(word.strip())
        if translated and ' ' + translated not in folded:
            found.add('habilidades')
            break
    if _ANY_TARGET.search(english) and not re.search(r'qualquer alvo|alvo qualquer|quaisquer alvos', folded):
        found.add('alvo')
    return found


_EN_WORDS = {'the', 'of', 'you', 'your', 'target', 'creature', 'when', 'whenever', 'this', 'and', 'with', 'each', 'to', 'until', 'from'}
_PT_WORDS = {'de', 'do', 'da', 'voce', 'seu', 'sua', 'alvo', 'criatura', 'quando', 'que', 'este', 'esta', 'e', 'com', 'cada', 'um', 'uma', 'ate', 'em'}


def is_portuguese(text):
    """Falso para o texto que o Scryfall marcou como portugues mas ainda esta em ingles."""
    words = fold(_SYMBOL.sub(' ', text or '')).split()
    english = sum(word in _EN_WORDS for word in words)
    return english <= sum(word in _PT_WORDS for word in words)


# Depois de julho de 2009 "entrar em jogo" virou "entrar no campo de batalha"
_OLD_TERMS = date(2009, 7, 17)


def notice(card, row):
    """(gravidade, aviso) sobre a idade do texto impresso. Gravidade: '' sem ressalva,
    'old' termos antigos, 'changed' o texto atual em ingles e outro."""
    year = row.released_at.year if row.released_at else None
    print_of = f'Impressão de {year}' if year else 'Impressão antiga'
    english = '\n'.join(text for text in (card.oracle_text, card.back_face_oracle_text) if text)
    if not without_reminder(english):
        return '', ''
    if not row.text and not row.back_text:
        return 'changed', 'Só o nome saiu em português: não há texto traduzido.'
    keywords = (card.keywords or '').split(',')
    changed = differences(english, row.text + '\n' + row.back_text, keywords)
    if changed == {'alvo'}:
        return 'changed', f'{print_of}: hoje ela pode mirar qualquer alvo. Vale o texto atual, em inglês.'
    if changed:
        return 'changed', f'{print_of}: não bate com o texto atual. Vale o texto em inglês.'
    if row.released_at and row.released_at < _OLD_TERMS:
        return 'old', f'{print_of}, com termos antigos. Na dúvida, vale o texto em inglês.'
    return '', f'{print_of}.'


def english_text(card):
    """O mesmo formato de as_text, com o texto atual em ingles."""
    halves = (card.name or '').split(' // ')
    data = {'name': halves[0], 'type_line': (card.type_line or '').split(' // ')[0], 'text': card.oracle_text or ''}
    if card.back_face_name and card.back_face_name != halves[0]:
        data['back'] = {'name': card.back_face_name, 'type_line': card.back_face_type_line or '',
                        'text': card.back_face_oracle_text or ''}
    return data


TEXT_FIELDS = ('id', 'scryfall_id', 'oracle_id', 'name', 'type_line', 'oracle_text', 'keywords', 'layout',
               'back_face_name', 'back_face_type_line', 'back_face_oracle_text')


def texts_for(cards):
    """{Card.id: dados das duas linguas} para as telas (uma consulta)."""
    cards = list(cards)
    rows = {row.oracle_id: row for row in CardPt.objects.filter(oracle_id__in={card.oracle_id for card in cards if card.oracle_id})}
    found = {}
    for card in cards:
        row = rows.get(card.oracle_id)
        data = {'en': english_text(card), 'pt': None, 'level': '', 'note': '', 'flips': card.is_double_faced()}
        if row and (row.text or row.back_text or _shown_name(row)):
            data['pt'] = as_text(row)
            data['level'], data['note'] = notice(card, row)
        found[card.id] = data
    return found


def _shown_name(row):
    return row.name != row.name_en.split(' // ')[0]


# Fichas mais comuns que nao sao tipo de criatura, para a busca de ficha oficial
TOKENS_PT = {
    'tesouro': 'treasure', 'comida': 'food', 'pista': 'clue', 'sangue': 'blood', 'mapa': 'map', 'ouro': 'gold',
}


def token_name(term):
    """O nome em ingles de uma ficha pedida em portugues, ou ''."""
    key = fold(term)
    if key in TOKENS_PT:
        return TOKENS_PT[key]
    from . import commanders
    return commanders.token_word(key)


def token_near(term):
    """O nome em ingles da ficha de nome parecido, em qualquer das linguas, ou ''."""
    from . import commanders, typo
    known = {**{fold(word): word for word in [*TOKENS_PT.values(), *commanders.TRIBE_PT]}, **commanders.token_words(), **TOKENS_PT}
    return known.get(typo.nearest_word(term, known), '')
