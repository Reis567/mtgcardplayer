"""LABORATORIO: as contas (sem Django, sem numpy). O que decide se um numero ja diz alguma coisa.

Regra da casa: nada vira conclusao se puder ser so sorte. Por isso
    - a taxa de vitoria usa o intervalo exato de Clopper-Pearson, que nunca promete mais certeza do que tem;
    - varias comparacoes olhadas juntas (adversarios, cartas) dividem a margem de erro entre si;
    - a carta "que ajudou" e medida entre partidas de duracao parecida (partida longa mostra mais cartas
      e tem outra taxa de vitoria: sem isso, toda carta pareceria boa ou ruim) e com teste exato.
Os testes conferem isto com dados simulados de probabilidade conhecida (tests/test_numeros.py).
"""
import math
from functools import lru_cache

CONFIDENCE = 0.95


def _binom_cdf(k, n, p):
    if k < 0:
        return 0.0
    if k >= n:
        return 1.0
    if p <= 0:
        return 1.0
    if p >= 1:
        return 0.0
    log_p, log_q = math.log(p), math.log1p(-p)
    top = math.lgamma(n + 1)
    return min(1.0, math.fsum(math.exp(top - math.lgamma(i + 1) - math.lgamma(n - i + 1) + i * log_p + (n - i) * log_q)
                              for i in range(k + 1)))


def _solve(fn):
    """Raiz de uma funcao decrescente em [0, 1]."""
    low, high = 0.0, 1.0
    for _ in range(50):
        middle = (low + high) / 2
        if fn(middle) > 0:
            low = middle
        else:
            high = middle
    return (low + high) / 2


@lru_cache(maxsize=4096)
def interval(wins, games, looks=1, confidence=CONFIDENCE):
    """Faixa exata (Clopper-Pearson) para a chance real. looks: quantas faixas sao olhadas juntas."""
    if games <= 0:
        return 0.0, 1.0
    alpha = (1 - confidence) / max(1, looks)
    low = 0.0 if wins == 0 else _solve(lambda p: alpha / 2 - (1 - _binom_cdf(wins - 1, games, p)))
    high = 1.0 if wins == games else _solve(lambda p: _binom_cdf(wins, games, p) - alpha / 2)
    return low, high


def _wilson_cc(wins, games, z):
    """Wilson com correcao de continuidade (parte do intervalo da diferenca)."""
    p, q = wins / games, 1 - wins / games
    bottom = 2 * (games + z * z)
    low = 0.0 if wins == 0 else max(0.0, (2 * games * p + z * z - 1 - z * math.sqrt(
        max(0.0, z * z - 2 - 1 / games + 4 * p * (games * q + 1)))) / bottom)
    high = 1.0 if wins == games else min(1.0, (2 * games * p + z * z + 1 + z * math.sqrt(
        max(0.0, z * z + 2 - 1 / games + 4 * p * (games * q - 1)))) / bottom)
    return low, high


def difference(wins_a, games_a, wins_b, games_b, z=1.959964):
    """(b - a, minimo, maximo): intervalo de Newcombe com correcao de continuidade."""
    if not games_a or not games_b:
        return 0.0, -1.0, 1.0
    pa, pb = wins_a / games_a, wins_b / games_b
    la, ua = _wilson_cc(wins_a, games_a, z)
    lb, ub = _wilson_cc(wins_b, games_b, z)
    delta = pb - pa
    return (delta, max(-1.0, delta - math.hypot(pb - lb, ua - pa)), min(1.0, delta + math.hypot(ub - pb, pa - la)))


def verdict(low, high, base):
    """'above' / 'below' quando a faixa inteira fica de um lado; senao ''."""
    return 'above' if low > base else 'below' if high < base else ''


def strata(values, size=15, most=8):
    """Divide as partidas em grupos de tamanho parecido, na ordem de `values` (cartas vistas).

    Valores iguais ficam sempre no mesmo grupo. Devolve uma lista paralela com o numero do grupo."""
    count = max(1, min(most, len(values) // size))
    ranked = sorted(values)
    cuts = [ranked[len(ranked) * step // count] for step in range(1, count)]
    return [sum(1 for cut in cuts if value >= cut) for value in values]


def _hypergeometric(total, wins, seen):
    """{vitorias entre as vistas: chance}, com as margens fixas."""
    low, high = max(0, seen + wins - total), min(seen, wins)
    whole = math.comb(total, seen)
    return low, [math.comb(wins, k) * math.comb(total - wins, seen - k) / whole for k in range(low, high + 1)]


def stratified_p(rows):
    """Teste exato (bicaudal) de associacao entre `vista` e `venceu` dentro de cada grupo.

    rows: [(grupo, vista, venceu)]. Sob "a carta nao muda nada", o total de vitorias entre as partidas
    em que ela apareceu segue a soma de hipergeometricas independentes."""
    tables = {}
    for group, seen, won in rows:
        cell = tables.setdefault(group, [0, 0, 0, 0])      # total, vitorias, vistas, vitorias vistas
        cell[0] += 1
        cell[1] += bool(won)
        cell[2] += bool(seen)
        cell[3] += bool(seen and won)
    start, chances, observed = 0, [1.0], 0
    for total, wins, seen, both in tables.values():
        observed += both
        low, part = _hypergeometric(total, wins, seen)
        merged = [0.0] * (len(chances) + len(part) - 1)
        for i, a in enumerate(chances):
            for j, b in enumerate(part):
                merged[i + j] += a * b
        start, chances = start + low, merged
    mine = chances[observed - start]
    return min(1.0, math.fsum(chance for chance in chances if chance <= mine * (1 + 1e-9)))


def holm(pvalues):
    """Valores de p corrigidos para muitas perguntas ao mesmo tempo (Holm), na mesma ordem."""
    order = sorted(range(len(pvalues)), key=lambda i: pvalues[i])
    fixed, worst = [1.0] * len(pvalues), 0.0
    for rank, index in enumerate(order):
        worst = max(worst, min(1.0, pvalues[index] * (len(pvalues) - rank)))
        fixed[index] = worst
    return fixed


def median(values):
    ranked = sorted(values)
    if not ranked:
        return None
    middle = len(ranked) // 2
    return ranked[middle] if len(ranked) % 2 else (ranked[middle - 1] + ranked[middle]) / 2


MIN_WITH = MIN_WITHOUT = 8      # menos que isto de um dos lados, a carta nem entra na conta


def card_effects(games):
    """O quanto cada carta mudou a taxa de vitoria.

    games: [{'won': bool, 'seen': set(cartas), 'depth': cartas vistas na partida}] (so partidas decididas).
    Devolve [{'card', 'with': (v, n), 'without': (v, n), 'p': corrigido, 'verdict': 'above'|'below'|''}],
    e a quantidade de cartas que ficou de fora por falta de amostra."""
    groups = strata([game['depth'] for game in games])
    names = sorted(set().union(*(game['seen'] for game in games))) if games else []
    rows, few = [], 0
    for name in names:
        seen = [name in game['seen'] for game in games]
        many = sum(seen)
        if many < MIN_WITH or len(games) - many < MIN_WITHOUT:
            few += 1
            continue
        won_with = sum(1 for game, here in zip(games, seen) if here and game['won'])
        won_without = sum(1 for game, here in zip(games, seen) if not here and game['won'])
        # O lado (ajudou ou atrapalhou) vem da mesma comparacao dentro dos grupos, nao da taxa bruta
        excess = 0.0
        for group in set(groups):
            inside = [(here, game['won']) for game, here, mine in zip(games, seen, groups) if mine == group]
            share = sum(won for _, won in inside) / len(inside)
            excess += sum(won - share for here, won in inside if here)
        rows.append({'card': name, 'with': (won_with, many), 'without': (won_without, len(games) - many), 'excess': excess,
                     'p': stratified_p(list(zip(groups, seen, [game['won'] for game in games])))})
    for row, fixed in zip(rows, holm([row['p'] for row in rows])):
        row['p'] = fixed
        row['verdict'] = '' if fixed >= 1 - CONFIDENCE else 'above' if row['excess'] > 0 else 'below'
    return rows, few
