"""ASSISTENTES: marcadores que o texto da carta determina (sugestoes, sempre com confirmacao).

O que e lido aqui:
    entra com N marcadores   "~ enters with two +1/+1 counters on it", X (a tela pergunta o valor e
                             propoe o X pago no Auto-Pay), Modular N, Fading N, Vanishing N, Graft N
    lealdade inicial         planeswalker: o numero impresso na carta
    Saga                     marcador de conhecimento ao entrar e no comeco da fase principal do
                             dono, com o capitulo que ele liga
    manutencao               Vanishing e Fading (tirar um marcador), Cumulative upkeep (marcador de
                             idade); "At the beginning of your upkeep, put a ... counter" vem de
                             triggers.py (gatilho cujo efeito inteiro e marcador na propria carta)
    nivel                    "Level up {custo}": mais um marcador de nivel
    proliferar               lista do que tem marcador na mesa (permanentes e jogadores)

Nada aqui muda a mesa: sao sugestoes. Sem Django.
"""
import re
from dataclasses import dataclass
from functools import lru_cache

from .effects import COUNTER_KIND, counter_name
from .reader import NUMBER, front_types, lines, number, subtypes

ENTERS = 'enters'          # ao entrar no campo
UPKEEP = 'upkeep'          # na manutencao de quem controla
MAIN = 'main1'             # no comeco da fase principal de quem controla (Saga)
ANYTIME = 'anytime'        # so pelo menu da carta (subir de nivel)

_ENTERS_WITH = re.compile(
    r'^~ enters(?: the battlefield)? with (%s|X|a number of) %s counters? on (?:it|him|her|them)'
    r'(\.| for each [^.]+\.| if [^.]+\.|, where X is [^.]+\.| equal to [^.]+\.)$'
    % (NUMBER, COUNTER_KIND))
_ENTERS_EXTRA = re.compile(r'^~ enters(?: the battlefield)? with [^.]*\bcounters?\b')
_KEYWORD_ENTERS = {
    'Modular': '+1/+1', 'Fading': 'fade', 'Vanishing': 'time', 'Graft': '+1/+1',
}
_KEYWORD_N = re.compile(r'^(Modular|Fading|Vanishing|Graft) (\d+)$')
_VANISHING = re.compile(r'^Vanishing(?: \d+)?$')
_FADING = re.compile(r'^Fading \d+$')
_CUMULATIVE = re.compile(r'^Cumulative upkeep\b')
_LEVEL_UP = re.compile(r'^Level up ((?:\{[^{}]+\})+)$')
_REMINDER = re.compile(r'\s*\([^()]*\)')

# Marcadores que nao sao de proliferar: as etiquetas coloridas da mesa sao so marcas visuais
_NOT_COUNTER = re.compile(r'^marker-')


@dataclass(frozen=True)
class Suggestion:
    when: str              # ENTERS | UPKEEP | MAIN | ANYTIME
    counter: str           # tipo do marcador
    amount: int = 0        # com sinal; 0 = a tela pergunta
    ask: bool = False      # quantidade que o texto nao fixa (X, "for each")
    text: str = ''         # a linha da carta que manda
    label: str = ''        # o que e, em portugues
    check: bool = False    # ha uma condicao ("if ...") que a mesa nao confere
    saga: bool = False     # marcador de conhecimento: o capitulo depende de quantos ja ha
    key: str = ''          # identifica a sugestao dentro da carta


def _plain(raw):
    return _REMINDER.sub('', raw).strip()


@lru_cache(maxsize=4096)
def read_counters(name, type_line, oracle_text, loyalty=''):
    """Sugestoes de marcador que a face determina. Devolve tupla de Suggestion."""
    found = []
    types = front_types(type_line)
    if 'Planeswalker' in types:
        printed = str(loyalty or '').strip()
        if printed.isdigit() and int(printed) > 0:
            found.append(Suggestion(ENTERS, 'loyalty', int(printed), text='Lealdade inicial: %s' % printed,
                                    label='lealdade inicial', key='loyalty'))
        else:
            found.append(Suggestion(ENTERS, 'loyalty', 0, ask=True, text='Lealdade inicial: %s' % (printed or 'X'),
                                    label='lealdade inicial', key='loyalty'))
    chapters = saga_chapters(name, type_line, oracle_text)
    if chapters:
        # "Read ahead": o jogador escolhe em que capitulo a Saga comeca
        ahead = any(line.text == 'Read ahead' for line in lines(oracle_text, name))
        found.append(Suggestion(ENTERS, 'lore', 0 if ahead else 1, ask=ahead, text='Read ahead' if ahead else chapters.get(1, ''),
                                label='capítulo em que começa' if ahead else 'capítulo I', saga=True, key='lore-in'))
        found.append(Suggestion(MAIN, 'lore', 1, text='', label='próximo capítulo', saga=True, key='lore'))
    for line in lines(oracle_text, name):
        if line.chapters or line.gated or line.level:
            continue
        text = line.text
        match = _ENTERS_WITH.match(text)
        if match:
            amount, kind, tail = match.groups()
            ask = amount in ('X', 'a number of') or tail.startswith((' for each', ', where', ' equal to'))
            found.append(Suggestion(
                ENTERS, kind.lower(), 0 if ask else number(amount), ask=ask, text=_plain(line.raw),
                label='entra com marcadores %s' % counter_name(kind.lower()), check=tail.startswith(' if'),
                key='in-%d' % line.index))
            continue
        match = _KEYWORD_N.match(text)
        if match:
            word, amount = match.group(1), int(match.group(2))
            kind = _KEYWORD_ENTERS[word]
            found.append(Suggestion(ENTERS, kind, amount, text='%s %d' % (word, amount),
                                    label='%s: entra com marcadores %s' % (word, counter_name(kind)),
                                    key='kw-%d' % line.index))
        if _VANISHING.match(text):
            found.append(Suggestion(UPKEEP, 'time', -1, text=text,
                                    label='Vanishing: tirar um marcador de tempo (sem marcadores, sacrifique)',
                                    key='vanishing'))
        elif _FADING.match(text):
            found.append(Suggestion(UPKEEP, 'fade', -1, text=text,
                                    label='Fading: tirar um marcador de desvanecimento (se não der, sacrifique)',
                                    key='fading'))
        elif _CUMULATIVE.match(text):
            found.append(Suggestion(UPKEEP, 'age', 1, text=_plain(line.raw),
                                    label='Manutenção cumulativa: mais um marcador de idade (depois pague o custo)',
                                    key='age'))
        elif _LEVEL_UP.match(text):
            found.append(Suggestion(ANYTIME, 'level', 1, text=text,
                                    label='Subir de nível (pague %s à mão)' % _LEVEL_UP.match(text).group(1),
                                    key='level'))
    return tuple(found)


def unread_enters(name, type_line, oracle_text):
    """Linhas "enters with ... counters" que NAO foram entendidas (para os testes e para o relatorio)."""
    out = []
    for line in lines(oracle_text, name):
        if _ENTERS_EXTRA.match(line.text) and not _ENTERS_WITH.match(line.text):
            out.append(line.text)
    return out


@lru_cache(maxsize=2048)
def _saga_chapters(name, type_line, oracle_text):
    if 'Saga' not in subtypes(type_line):
        return ()
    chapters = {}
    for line in lines(oracle_text, name):
        for chapter in line.chapters:
            chapters[chapter] = _plain(line.raw)
    return tuple(sorted(chapters.items()))


def saga_chapters(name, type_line, oracle_text):
    """{numero do capitulo: linha da carta} de uma Saga; vazio se nao for Saga."""
    return dict(_saga_chapters(name, type_line, oracle_text))


# ---------------------------------------------------------------- proliferar
PLAYER_KINDS = (
    ('poison', 'veneno'), ('energy', 'energia'), ('experience', 'experiência'), ('rad', 'radiação'),
    ('tickets', 'ingressos'),
)


def proliferate_kinds(counters):
    """Tipos de marcador de uma permanente que recebem mais um ao proliferar."""
    out = []
    for kind, amount in (counters or {}).items():
        try:
            value = int(amount or 0)
        except (TypeError, ValueError):
            continue
        if value > 0 and not _NOT_COUNTER.match(str(kind)):
            out.append(str(kind))
    return sorted(out)


__all__ = ['Suggestion', 'read_counters', 'saga_chapters', 'unread_enters', 'proliferate_kinds', 'PLAYER_KINDS',
           'ENTERS', 'UPKEEP', 'MAIN', 'ANYTIME']
