"""Liga os dados de uso (cards.usage) as cartas do catalogo local.

Os dados de uso trazem nomes; aqui eles viram registros do indice de sinergia
(cards.synergy), que ja sabe identidade de cor, tipo, funcao e legalidade de cada
carta. Carta banida, so digital ou fora do catalogo nao casa e por isso nunca e
sugerida.
"""
from . import synergy as S
from .usage import fold

# Quantos decks um numero precisa ter por tras para valer sozinho. Abaixo disso a
# porcentagem e puxada para o uso normal da carta naquelas cores.
TRUST_DECKS = 30

_names = {'built': None, 'map': {}}


def name_map(index):
    """{nome sem acento e em minusculas: registro}, tambem pela face da frente."""
    if _names['built'] != index.get('built') or not _names['map']:
        found = {}
        fronts = {}
        for record in index['cards']:
            key = fold(record[S.R_NAME])
            found.setdefault(key, record)
            if ' // ' in key:
                fronts.setdefault(key.split(' // ')[0], record)
        for key, record in fronts.items():
            found.setdefault(key, record)
        _names['map'] = found
        _names['built'] = index.get('built')
    return _names['map']


def find(index, name):
    """Registro do indice para um nome vindo da fonte (ou None)."""
    names = name_map(index)
    key = fold(name)
    return names.get(key) or names.get(key.split(' // ')[0])


def front(name):
    return (name or '').split(' // ')[0].strip()


def share(decks, potential):
    """Fracao dos decks (0 a 1)."""
    return decks / potential if potential else 0.0


def steady_share(decks, potential, baseline):
    """Fracao dos decks, puxada para o uso normal da carta quando ha poucos decks.

    Com 41 decks no total, "em 3 de 6" nao quer dizer 50%: a media com o uso de
    sempre (baseline) pesa TRUST_DECKS decks.
    """
    if potential <= 0:
        return 0.0
    baseline = min(max(baseline, 0.0), 1.0)
    return (decks + TRUST_DECKS * baseline) / (potential + TRUST_DECKS)


def percent(value):
    """0.617 -> 62 (inteiro, de 0 a 100; nunca "0%" para algo que existe)."""
    number = int(round(value * 100))
    if number == 0 and value > 0:
        return 1
    return max(0, min(number, 100))


def thousands(number):
    """47765 -> "47.765" (ponto de milhar, como se escreve aqui)."""
    return '{:,}'.format(int(number)).replace(',', '.')


def commander_cards(index, data, mask, skip=()):
    """Cartas de uma pagina de comandante que existem aqui e cabem na identidade.

    Devolve [(registro, uso, sinergia, decks, etiqueta)], do mais usado para o menos.
    `uso` ja vem estabilizado (steady_share). `skip`: nomes (em minusculas, so a
    frente) que nao entram, como os proprios comandantes.
    """
    found = []
    seen = set()
    for name, tag, decks, potential, synergy in data.get('cards') or []:
        record = find(index, name)
        if record is None or record[S.R_ID] in seen:
            continue
        if record[S.R_MASK] & ~mask:
            continue
        if front(record[S.R_NAME]).lower() in skip:
            continue
        seen.add(record[S.R_ID])
        raw = share(decks, potential)
        gain = synergy if synergy is not None else 0.0
        use = steady_share(decks, potential, raw - gain)
        found.append((record, use, gain, decks, tag))
    found.sort(key=lambda item: (-item[1], item[0][S.R_NAME]))
    return found
