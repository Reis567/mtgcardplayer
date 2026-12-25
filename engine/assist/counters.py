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

from .aims import read_aim
from .effects import COUNTER_KIND, counter_name
from .reader import NUMBER, front_types, lines, number, subtypes

ENTERS = 'enters'          # ao entrar no campo
UPKEEP = 'upkeep'          # na manutencao de quem controla
MAIN = 'main1'             # no comeco da fase principal de quem controla (Saga)
ANYTIME = 'anytime'        # so pelo menu da carta (subir de nivel)

_ENTERS_WITH = re.compile(
    r'^~ enters(?: the battlefield)?(?: tapped)? with (%s|X|a number of) %s counters? on (?:it|him|her|them)'
    r'(\.| for each [^.]+\.| if [^.]+\.|, where X is [^.]+\.| equal to [^.]+\.)$'
    % (NUMBER, COUNTER_KIND))
_ENTERS_EXTRA = re.compile(r'^~ enters(?: the battlefield)?(?: tapped)? with [^.]*\bcounters?\b')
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


# ---------------------------------------------------------------- "um marcador a mais", "o dobro"
@dataclass(frozen=True)
class Boost:
    """Hardened Scales, Doubling Season...: muda quantos marcadores sao postos."""
    how: str               # 'plus' (mais um), 'twice' (o dobro) ou 'half' (metade, para baixo)
    counter: str = ''      # so deste tipo ('' = qualquer)
    aim: str = ''          # em que permanente ("target creature you control"); '' = nenhuma
    by: str = ''           # 'you' = so os que voce poe; 'opponent' = so os que um oponente poe
    players: str = ''      # 'me' = tambem nos seus; 'any' = tambem nos de qualquer jogador


_HOW = {'twice that many': 'twice', 'that many plus one': 'plus', 'half that many': 'half'}
_BOOST_PUT = re.compile(
    r'If one or more (\+1/\+1 )?counters would be put on (.+?), (twice that many|that many plus one)'
    r'(?: \+1/\+1| of each of those kinds of)? counters are put on (?:it|that creature|that permanent) instead\.')
_BOOST_WHO = re.compile(
    r'If (an effect|you|an opponent) would put one or more counters on (.+?), (?:it puts|put|they put) '
    r'(twice that many|that many plus one|half that many)(?: of (?:those|each of those kinds of))?(?: counters)? on that permanent'
    r'(?: or player)? instead(, rounded down)?\.')
_BOOST_ME = re.compile(r'If you would get one or more counters, you get (twice that many|that many plus one) of each of those kinds of counters instead\.')
_BY = {'an effect': '', 'you': 'you', 'an opponent': 'opponent'}


def _boost_aim(text):
    """'an artifact or creature you control' -> ('target artifact or creature you control', jogadores)."""
    players = ''
    if text == 'a permanent or player':
        return 'target permanent', 'any'
    if text.endswith(' or on yourself'):
        text, players = text[:-len(' or on yourself')], 'me'
    other = text.startswith('another ')
    text = re.sub(r'^(?:another|an?) ', '', text)
    aim = '%starget %s' % ('another ' if other else '', text)
    return (aim if read_aim(aim) is not None else ''), players


# ---- quantidade de fichas criadas (Parallel Lives, Mondrak, Primal Vigor, Ojer Taq)
_TOKENS_EFFECT = re.compile(r'If an effect would create one or more tokens( under your control)?, it creates twice that many of those tokens instead\.')
_TOKENS_MADE = re.compile(r'If one or more (creature )?tokens would be created( under your control)?, '
                          r'(twice|three times) that many of those tokens are created instead\.')
_TOKENS_OTHER = re.compile(r'(?:If|The first time) [^.]*\bwould (?:create|be created)\b[^.]*\.', re.S)
_TOKEN_KINDS = re.compile(r'\b(clue|food|treasure|fish|shark|creature|artifact)\b(?=[^.]*? tokens?\b)', re.I)


@dataclass(frozen=True)
class TokenBoost:
    times: int              # 2 ou 3; 0 = muda a criacao de outro jeito (ficha a mais, outra ficha): a mesa so avisa
    who: str = 'you'        # fichas de quem: 'you' (de quem controla), 'any' ou 'opponents'
    kinds: tuple = ()       # so fichas com uma destas palavras no nome ou no tipo


@lru_cache(maxsize=4096)
def read_token_boosts(name, type_line, oracle_text):
    """Efeitos da face que mudam as fichas criadas. Dobrar e triplicar so com a frase inteira conhecida."""
    found = []
    if 'token' not in (oracle_text or ''):
        return ()
    for line in lines(oracle_text, name):
        if line.level or line.gated or line.chapters:
            continue
        text = line.text
        match = _TOKENS_EFFECT.fullmatch(text)
        if match:
            found.append(TokenBoost(2, 'you' if match.group(1) else 'any'))
            continue
        match = _TOKENS_MADE.fullmatch(text)
        if match:
            found.append(TokenBoost(2 if match.group(3) == 'twice' else 3, 'you' if match.group(2) else 'any',
                                    ('creature',) if match.group(1) else ()))
            continue
        match = _TOKENS_OTHER.match(text)
        if match and 'token' in match.group(0):
            head = re.split(r'\bcreated\b|, (?:instead|you may|create|they|that|those)\b', match.group(0))[0]
            low = head.lower()
            who = 'opponents' if 'an opponent would' in low else 'any' if 'a player would' in low else 'you'
            found.append(TokenBoost(0, who, tuple(word.lower() for word in _TOKEN_KINDS.findall(head + ' token'))))
    return tuple(found)


@lru_cache(maxsize=4096)
def read_boosts(name, type_line, oracle_text):
    """Efeitos da face que mudam a quantidade de marcadores postos. So a linha inteira conhecida."""
    found = []
    if 'counters' not in (oracle_text or ''):
        return ()
    for line in lines(oracle_text, name):
        if line.level or line.gated or line.chapters:
            continue
        match = _BOOST_PUT.fullmatch(line.text)
        if match:
            aim, players = _boost_aim(match.group(2))
            if aim:
                found.append(Boost(_HOW[match.group(3)], '+1/+1' if match.group(1) else '', aim, '', players))
            continue
        match = _BOOST_WHO.fullmatch(line.text)
        if match:
            aim, players = _boost_aim(match.group(2))
            if aim:
                found.append(Boost(_HOW[match.group(3)], '', aim, _BY[match.group(1)], players))
            continue
        match = _BOOST_ME.fullmatch(line.text)
        if match:
            found.append(Boost(_HOW[match.group(1)], '', '', '', 'me'))
    return tuple(found)


def boosted(amount, hows, bad=False):
    """`amount` marcadores depois dos efeitos `hows`. Quem controla a permanente escolhe a ordem: somar antes de
    dobrar da mais, e e o que ele quer, menos num marcador ruim (`bad`: -1/-1), em que dobra primeiro.
    None: ha metade junto com outro efeito, e a mesa nao escolhe a ordem pelo jogador."""
    if 'half' in hows:
        return None if len(set(hows)) > 1 else amount // (2 ** len(hows))
    plus, twice = hows.count('plus'), 2 ** hows.count('twice')
    return amount * twice + plus if bad else (amount + plus) * twice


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


__all__ = ['Boost', 'read_boosts', 'boosted', 'Suggestion', 'read_counters', 'saga_chapters', 'unread_enters', 'proliferate_kinds', 'PLAYER_KINDS',
           'ENTERS', 'UPKEEP', 'MAIN', 'ANYTIME']
