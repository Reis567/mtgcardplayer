"""Busca que perdoa: "sol rign" sugere Sol Ring, "raoi" sugere Raio.

    closest(termo, limit, allow)   [nome em ingles] das cartas de nome mais parecido

So serve para quando a busca normal nao achou nada: se o termo ja esta inteiro no nome de
alguma carta, a resposta e vazia (o problema nao e de digitacao). Nada e trocado sozinho: a
tela oferece e o jogador escolhe. Palavras certas mas fora de ordem ou com outras no meio
("jace sculptor") tambem entram.

Conta uma letra trocada, a mais, a menos ou duas invertidas em cada palavra (duas nas
palavras longas) e o espaco esquecido ("solring"). Os nomes, nas duas linguas, ficam em
memoria; o indice e montado por tras na primeira busca do processo (warm).
"""
import sys
import threading
import time
from array import array
from functools import lru_cache

from django.db import connection
from django.db.models import Count, Max

from . import portugues
from .models import Card

MAX_WORDS = 7
_BIT = {letter: 1 << at for at, letter in enumerate('abcdefghijklmnopqrstuvwxyz0123456789')}


def _mask(text):
    mask = 0
    for letter in text:
        mask |= _BIT.get(letter, 0)
    return mask


def distance(a, b, most):
    """Edicoes entre a e b, contando a troca de duas letras vizinhas como uma; most + 1 se passar."""
    if abs(len(a) - len(b)) > most:
        return most + 1
    before, row = None, list(range(len(b) + 1))
    for i, letter in enumerate(a, 1):
        new = [i]
        for j, other in enumerate(b, 1):
            cost = min(row[j] + 1, new[j - 1] + 1, row[j - 1] + (letter != other))
            if i > 1 and j > 1 and letter == b[j - 2] and a[i - 2] == other:
                cost = min(cost, before[j - 2] + 1)
            new.append(cost)
        if min(new) > most:
            return most + 1
        before, row = row, new
    return row[-1]


def _allowed(size):
    return 0 if size < 3 else 1 if size < 7 else 2


class Index:
    """Palavras de todos os nomes e em que nomes elas aparecem."""

    def __init__(self, names):
        """names: [(texto do nome sem acento, nome em ingles, posto de uso)]"""
        self.names = names
        self.words = {}                     # palavra -> posicoes em names
        self.joined = {}                    # tamanho -> [(nome sem espacos, letras, posicao)]
        for at, (key, _name, _rank) in enumerate(names):
            for word in dict.fromkeys(key.split()):
                self.words.setdefault(word, array('i')).append(at)
            solid = key.replace(' ', '')
            self.joined.setdefault(len(solid), []).append((solid, _mask(solid), at))
        self.by_size, self.by_first = {}, {}
        for word in self.words:
            self.by_size.setdefault(len(word), []).append((word, _mask(word)))
            self.by_first.setdefault(word[0], []).append(word)

    def _near(self, word, last):
        """{palavra do catalogo: custo}. A ultima pode estar pela metade ("contramga")."""
        most = _allowed(len(word))
        found = {word: 0} if word in self.words else {}
        if not most:
            return found
        mask = _mask(word)
        for size in range(max(len(word) - most, 2), len(word) + most + 1):
            for other, letters in self.by_size.get(size, ()):
                if (mask ^ letters).bit_count() > 2 * most or other in found:
                    continue
                cost = distance(word, other, most)
                if cost <= most and (len(word) > 3 or size == 3 and sorted(word) == sorted(other)):
                    # quem erra quase nunca erra a primeira letra
                    found[other] = cost + (0 if other[0] == word[0] else 0.3)
        if last and len(word) >= 4:
            longer = [other for other in self.by_first.get(word[0], ()) if len(other) > len(word) and other not in found]
            found.update((other, 0.2) for other in longer if other.startswith(word))
            if not found:
                for other in longer:
                    cost = min(distance(word, other[:len(word)], 1), distance(word, other[:len(word) + 1], 1))
                    if cost <= 1:
                        found[other] = cost + 0.4
        return found

    def closest(self, term, limit, allow=None):
        words = portugues.fold(term).split()
        if not words or len(words) > MAX_WORDS or len(''.join(words)) < 3:
            return []
        scores = None
        for at, word in enumerate(words):
            here = {}
            for other, cost in self._near(word, at == len(words) - 1).items():
                for name in self.words[other]:
                    if cost < here.get(name, 9):
                        here[name] = cost
            scores = here if scores is None else {name: scores[name] + cost for name, cost in here.items() if name in scores}
            if not scores:
                break
        key = ' '.join(words)
        for name, cost in (scores or {}).items():
            if cost < 0.5 and key in self.names[name][0] and (allow is None or self.names[name][1] in allow):
                return []           # o termo esta certo: quem esvaziou a tela foi outra coisa
        found = {}

        def offer(name, cost):
            _key, english, rank = self.names[name]
            if allow is None or english in allow:
                item = (cost, rank)
                if item < found.get(english, (99, 0)):
                    found[english] = item

        for name, cost in (scores or {}).items():
            offer(name, cost + 0.15 * max(0, len(self.names[name][0].split()) - len(words)))
        solid = ''.join(words)
        most = 0 if len(solid) < 5 else 1 if len(solid) < 10 else 2
        mask = _mask(solid)
        for size in range(len(solid) - most, len(solid) + most + 1):
            for other, letters, name in self.joined.get(size, ()):
                if (mask ^ letters).bit_count() <= 2 * most:
                    cost = distance(solid, other, most)
                    if cost <= most:
                        offer(name, cost + 0.4)
        ordered = sorted(found.items(), key=lambda item: item[1])
        return [english for english, (cost, _rank) in ordered if cost <= ordered[0][1][0] + 0.8][:limit]


CHECK_EVERY = 300
_lock = threading.Lock()
_state = {'index': None, 'signature': None, 'checked': 0.0}


def _build():
    names, ranks = [], {}
    rows = Card.objects.filter(is_primary=True).order_by().values_list('name', 'edhrec_rank')
    for name, rank in rows.iterator(chunk_size=2000):
        if name.startswith('A-'):
            continue
        faces = name.split(' // ')
        if len(faces) == 2 and faces[0] == faces[1]:
            name = faces[0]
        ranks[name] = rank or 10 ** 9
        names.append((portugues.fold(name), name, ranks[name]))
    for keys, _oracle, _shown, english, rank in portugues.names().rows:
        if english in ranks:
            names += [(key, english, ranks[english]) for key in dict.fromkeys(keys)]
    return Index(names)


def index():
    now = time.time()
    if _state['index'] is not None and now - _state['checked'] < CHECK_EVERY:
        return _state['index']
    with _lock:
        stats = Card.objects.aggregate(total=Count('id'), newest=Max('id'))
        signature = (stats['total'], stats['newest'], portugues._signature())
        if _state['index'] is None or signature != _state['signature']:
            _state.update(index=_build(), signature=signature)
            _remember.cache_clear()
        _state['checked'] = time.time()
        return _state['index']


def warm():
    """Monta o indice por tras, para a primeira busca errada nao esperar por ele."""
    if _state['index'] is not None or 'test' in sys.argv:       # nos testes, outra conexao veria outro banco
        return

    def run():
        try:
            index()
        except Exception:
            pass        # a busca que precisar dele monta
        finally:
            connection.close()

    threading.Thread(target=run, name='typo-index', daemon=True).start()


def forget():
    _state.update(index=None, signature=None, checked=0.0)
    _remember.cache_clear()


@lru_cache(maxsize=256)
def _remember(term, limit):
    return tuple(_state['index'].closest(term, limit))


def closest(term, limit=3, allow=None):
    """Nomes em ingles das cartas de nome mais parecido com o termo, a melhor aposta primeiro.
    `allow` limita as respostas a um conjunto de nomes (as cartas que cabem no deck)."""
    term = (term or '').strip()[:80]
    if len(term) < 3:
        return []
    known = index()
    return list(_remember(term, limit)) if allow is None else known.closest(term, limit, allow)


def offers(term, limit=3):
    """[{'name', 'name_pt'}] para o "Voce quis dizer" das paginas."""
    return [{'name': name, 'name_pt': portugues.name_by_english(name)} for name in closest(term, limit)]


def links(request, field, term=None, limit=3):
    """As ofertas ja com o endereco da mesma pagina, trocando so o termo errado pelo nome certo
    (os outros filtros e campos ficam; a pagina volta para a primeira)."""
    values = request.GET.getlist(field)
    term = term if term is not None else (values[0] if values else '')
    found = offers(term, limit)
    for item in found:
        params = request.GET.copy()
        params.pop('page', None)
        params.setlist(field, [item['name'] if value.strip() == term.strip() else value for value in values])
        item['url'] = '?' + params.urlencode()
    return found


def nearest_word(term, words):
    """A palavra da lista a um erro de distancia do termo ('tesoro' -> 'tesouro'), ou ''."""
    key = portugues.fold(term)
    most = _allowed(len(key))
    if len(key) < 4 or key in words:
        return ''
    found = min(((distance(key, word, most) + (0 if word[0] == key[0] else 0.3), word) for word in words if word), default=(9, ''))
    return found[1] if found[0] <= most else ''
