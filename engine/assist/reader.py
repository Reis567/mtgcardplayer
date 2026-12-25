"""ASSISTENTES: leitura do texto Oracle, comum aos modulos de habilidades, gatilhos e marcadores.

Regra da casa (a mesma do Auto-Pay): uma linha so vira algo automatico quando casa INTEIRA
com um padrao conhecido. O que nao casa continua sendo texto para o jogador ler.

Aqui so ha texto: nada de Django, nada da partida.
"""
import re
from dataclasses import dataclass

from .costs import level_lines

NUMBER_WORDS = {
    'a': 1, 'an': 1, 'one': 1, 'two': 2, 'three': 3, 'four': 4, 'five': 5, 'six': 6, 'seven': 7,
    'eight': 8, 'nine': 9, 'ten': 10, 'eleven': 11, 'twelve': 12, 'thirteen': 13, 'fourteen': 14,
    'fifteen': 15, 'twenty': 20,
}
NUMBER = r'(?:an?|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|twenty|\d+)'

# "this creature", "this artifact"...: a propria permanente. "this card" fica de fora de proposito:
# e como o texto fala da carta fora do campo (mao, cemiterio).
_THIS = re.compile(
    r'\b[Tt]his (?:creature|artifact|land|permanent|token|enchantment|Equipment|Vehicle|Aura|Saga|'
    r'planeswalker|battle|Class|Case|Fortification|Spacecraft|Planet|Siege|Room|Mount)\b')
_REMINDER = re.compile(r'\s*\([^()]*\)')
_CHAPTER = re.compile(r'^((?:[IVX]+(?:, )?)+) \u2014 (.*)$')
# "Landfall — ...", "Boast — ...": palavra de habilidade, sem valor de regra
_ABILITY_WORD = re.compile(r"^([A-Z][A-Za-z' -]{2,40}) \u2014 (.+)$")
_LEVEL_HEAD = re.compile(r'^LEVEL (\d+)(?:-(\d+)|\+)$')
_ROMAN = {'I': 1, 'II': 2, 'III': 3, 'IV': 4, 'V': 5, 'VI': 6, 'VII': 7, 'VIII': 8}


def number(word):
    """'a', 'two', '3' -> int; None se nao for um numero conhecido."""
    word = (word or '').strip().lower()
    if word.isdigit():
        return int(word)
    return NUMBER_WORDS.get(word)


def short_names(name):
    """Jeitos como a carta chama a si mesma no texto: nome inteiro e a parte antes da virgula."""
    full = (name or '').split(' // ')[0].strip()
    names = [full]
    head = full.split(',')[0].strip()
    if head and head != full and len(head) > 2:
        names.append(head)
    return [item for item in names if len(item) > 2]


_NICK = r'\bWhen(?:ever)? (%s) (?:enters|attacks|dies|deals|leaves|becomes)\b'


def nickname(name, text):
    """"Loran of the Third Path" -> 'Loran', so quando um gatilho da carta a chama assim ("When Loran enters").
    Em "Angel of Mercy" ninguem escreve "When Angel enters": a palavra continua sendo o tipo."""
    full = (name or '').split(' // ')[0].strip()
    head = re.split(r' of | the ', full)[0].strip()
    if len(head) < 3 or head == full or not re.search(_NICK % re.escape(head), text or ''):
        return ''
    return head


def clean(raw, name=''):
    """Linha sem o lembrete entre parenteses, com a propria carta trocada por ~."""
    line = (raw or '').strip()
    if line.startswith('(') and line.endswith(')') and line.count('(') == 1:
        return ''   # linha que e so lembrete (a das Sagas)
    line = _REMINDER.sub('', line).strip()
    for label in short_names(name):
        line = re.sub(r'(?<![A-Za-z])%s(?![A-Za-z])' % re.escape(label), '~', line)
    return _THIS.sub('~', line)


@dataclass(frozen=True)
class Line:
    index: int          # posicao da linha no texto da carta
    raw: str            # como esta na carta
    text: str           # limpa (sem lembrete, com ~)
    body: str           # limpa e sem a palavra de habilidade
    word: str = ''      # palavra de habilidade ("Landfall")
    chapters: tuple = ()  # capitulos de Saga a que a linha pertence
    level: tuple = ()   # carta de nivel: (minimo, maximo ou None); () = vale sempre
    gated: bool = False  # depende de nivel (carta de nivel ou Classe)


def lines(oracle_text, name=''):
    """As linhas do texto de uma face, prontas para os leitores de cada modulo."""
    out = []
    level = ()
    nick = nickname(name, oracle_text)
    for index, (raw, gated) in enumerate(level_lines(oracle_text)):
        stripped = raw.strip()
        head = _LEVEL_HEAD.match(stripped)
        if head:
            level = (int(head.group(1)), int(head.group(2)) if head.group(2) else None)
            continue
        text = clean(raw, name)
        if nick:
            text = re.sub(r'(?<![A-Za-z~])%s(?![A-Za-z])' % re.escape(nick), '~', text)
        if not text:
            continue
        chapters = ()
        word = ''
        body = text
        chapter = _CHAPTER.match(text)
        if chapter:
            chapters = tuple(_ROMAN[item] for item in chapter.group(1).split(', ') if item in _ROMAN)
            body = chapter.group(2)
        else:
            ability_word = _ABILITY_WORD.match(text)
            if ability_word and '"' not in ability_word.group(1):
                word, body = ability_word.group(1), ability_word.group(2)
        out.append(Line(index=index, raw=stripped, text=text, body=body, word=word, chapters=chapters,
                        level=level, gated=gated))
    return out


def sentences(text):
    """Frases de um trecho, sem o ponto final. Ponto dentro de aspas nao corta."""
    out = []
    depth = False
    start = 0
    for position, char in enumerate(text):
        if char == '"':
            depth = not depth
        elif char == '.' and not depth:
            piece = text[start:position].strip()
            if piece:
                out.append(piece)
            start = position + 1
    rest = text[start:].strip()
    if rest:
        out.append(rest)
    return out


def front_types(type_line):
    """('Legendary', 'Creature') da parte da linha de tipo antes do travessao."""
    return tuple(re.split(r'\u2014| - ', (type_line or '').split(' // ')[0])[0].split())


def subtypes(type_line):
    parts = re.split(r'\u2014| - ', (type_line or '').split(' // ')[0], maxsplit=1)
    return tuple(parts[1].split()) if len(parts) > 1 else ()


__all__ = ['Line', 'lines', 'clean', 'sentences', 'number', 'NUMBER', 'NUMBER_WORDS', 'short_names',
           'front_types', 'subtypes']
