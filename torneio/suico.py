"""O suico, em funcoes puras: sem banco, sem relogio, sem Django.

Um resultado e um dicionario
    {'a': id, 'b': id ou None (folga), 'winner': 'a' | 'b' | 'draw' | 'none' | 'void',
     'a_wins': n, 'b_wins': n, 'draws': n}
'none' e derrota dos dois (ninguem apareceu); 'void' nao conta para nada.

Desempates (os oficiais de torneio de Magic), nesta ordem depois dos pontos:
    OMW%  media do aproveitamento de confrontos dos adversarios
    GW%   aproveitamento do proprio jogador nos jogos
    OGW%  media do aproveitamento dos adversarios nos jogos
Nenhum aproveitamento vale menos que 33%, e a rodada de folga nao entra na media dos
adversarios (nao houve adversario). As contas sao em fracoes exatas: dois jogadores so
ficam empatados quando estao mesmo.
"""
from fractions import Fraction

FLOOR = Fraction(33, 100)
WIN, DRAW = 3, 1
MAX_PLAYERS = 12      # acima disso a busca completa deixa de ser barata


def rounds_for(count):
    """Quantas rodadas: 2 jogadores, uma partida so; 3 e 4, todos contra todos; 5 a 8, tres rodadas."""
    if count < 2:
        return 0
    if count == 2:
        return 1
    if count <= 8:
        return 3
    return 4


def full_rounds(count):
    """Rodadas de um todos contra todos (com numero impar, cada um folga uma vez)."""
    return max(1, count - 1 + count % 2) if count >= 2 else 0


def circle(players, number, rng, playing=None):
    """A rodada `number` do todos contra todos, pelo metodo do circulo. A tabela so depende de `rng` (a semente do torneio).

    playing: quem continua. O adversario de quem desistiu folga."""
    order = list(players)
    rng.shuffle(order)
    if len(order) % 2:
        order.append(None)
    turn = (number - 1) % (len(order) - 1)
    spin = order[1:]
    order = order[:1] + spin[turn:] + spin[:turn]
    pairs = []
    for index in range(len(order) // 2):
        pair = [p for p in (order[index], order[-1 - index]) if p is not None and (playing is None or p in playing)]
        if pair:
            pairs.append((pair[0], pair[1]) if len(pair) == 2 else (pair[0], None))
    return sorted(pairs, key=lambda pair: pair[1] is None)


def _tally(players, history):
    rows = {p: {'id': p, 'points': 0, 'wins': 0, 'losses': 0, 'draws': 0, 'byes': 0, 'rounds': 0,
                'game_points': 0, 'games': 0, 'opponents': []} for p in players}

    def one(me, other, mine, theirs, draws, result):
        row = rows.get(me)
        if row is None:
            return
        row['rounds'] += 1
        row[{'win': 'wins', 'draw': 'draws', 'loss': 'losses'}[result]] += 1
        row['points'] += {'win': WIN, 'draw': DRAW, 'loss': 0}[result]
        row['game_points'] += WIN * mine + DRAW * draws
        row['games'] += mine + theirs + draws
        if other is None:
            row['byes'] += 1
        else:
            row['opponents'].append(other)

    for match in history:
        winner = match['winner']
        if winner == 'void':
            continue
        a, b = match['a'], match['b']
        wins_a, wins_b, draws = match.get('a_wins', 0), match.get('b_wins', 0), match.get('draws', 0)
        one(a, b, wins_a, wins_b, draws, {'a': 'win', 'draw': 'draw'}.get(winner, 'loss'))
        if b is not None:
            one(b, a, wins_b, wins_a, draws, {'b': 'win', 'draw': 'draw'}.get(winner, 'loss'))
    return rows


def _rate(points, possible):
    return max(FLOOR, Fraction(points, possible)) if possible else FLOOR


def standings(players, history):
    """Linhas da classificacao, da primeira para a ultima. `players`: ids na ordem de inscricao,
    inclusive quem desistiu (continua na tabela e na conta dos adversarios).

    Quem empata em tudo divide a mesma posicao ('rank' igual, 'tied' verdadeiro)."""
    players = list(players)
    rows = _tally(players, history)
    for row in rows.values():
        row['mw'] = _rate(row['points'], WIN * row['rounds'])
        row['gw'] = _rate(row['game_points'], WIN * row['games'])
    for row in rows.values():
        met = [rows[p] for p in row['opponents'] if p in rows]
        row['omw'] = sum((r['mw'] for r in met), Fraction(0)) / len(met) if met else FLOOR
        row['ogw'] = sum((r['gw'] for r in met), Fraction(0)) / len(met) if met else FLOOR

    def key(row):
        return row['points'], row['omw'], row['gw'], row['ogw']
    ordered = sorted((rows[p] for p in players), key=key, reverse=True)
    for index, row in enumerate(ordered):
        same_as_before = index > 0 and key(ordered[index - 1]) == key(row)
        row['rank'] = ordered[index - 1]['rank'] if same_as_before else index + 1
        row['tied'] = same_as_before
        if same_as_before:
            ordered[index - 1]['tied'] = True
    return ordered


def _matchings(items):
    """Todas as maneiras de formar pares com `items` (quantidade par)."""
    if not items:
        yield []
        return
    first, rest = items[0], items[1:]
    for index, other in enumerate(rest):
        for tail in _matchings(rest[:index] + rest[index + 1:]):
            yield [(first, other)] + tail


def pairings(players, history, rng):
    """Emparelhamento da proxima rodada: [(a, b), ...] e, com numero impar, (x, None) no fim (folga).

    players  quem continua no torneio (sem quem desistiu)
    history  confrontos ja encerrados
    rng      random.Random: os empates entre pares igualmente bons sao sorteados

    Busca completa: olha todas as combinacoes e fica com a melhor nesta ordem de importancia:
      1. ninguem folga pela segunda vez;
      2. ninguem repete adversario;
      3. a folga vai para quem esta mais embaixo na pontuacao;
      4. pares com a menor diferenca de pontos.
    Assim nao ha beco sem saida: se existe rodada sem repeticao, ela e encontrada; se nao
    existe (gente que desistiu), sai a que repete menos.
    """
    players = list(players)
    if len(set(players)) != len(players):
        raise ValueError('Jogador repetido no emparelhamento.')
    if len(players) > MAX_PLAYERS:
        raise ValueError('Torneio com jogadores demais.')
    if len(players) < 2:
        return [(p, None) for p in players]

    points = {p: 0 for p in players}
    points.update({p: row['points'] for p, row in _tally(players, history).items()})
    met, byes = {}, {}
    for match in history:
        if match['winner'] == 'void':
            continue
        if match['b'] is None:
            byes[match['a']] = byes.get(match['a'], 0) + 1
        else:
            pair = frozenset((match['a'], match['b']))
            met[pair] = met.get(pair, 0) + 1

    order = players[:]
    rng.shuffle(order)
    best, best_cost = None, None
    for free in (order if len(order) % 2 else [None]):
        rest = [p for p in order if p != free] if free is not None else order
        bye_cost = byes.get(free, 0) if free is not None else 0
        bye_points = points[free] if free is not None else 0
        for pairs in _matchings(rest):
            repeats = sum(met.get(frozenset(pair), 0) for pair in pairs)
            gap = sum((points[x] - points[y]) ** 2 for x, y in pairs)
            cost = (bye_cost, repeats, bye_points, gap)
            if best_cost is None or cost < best_cost:
                best, best_cost = (pairs, free), cost
    pairs, free = best
    pairs = [pair if rng.random() < .5 else pair[::-1] for pair in pairs]
    pairs.sort(key=lambda pair: (-max(points[pair[0]], points[pair[1]]), -min(points[pair[0]], points[pair[1]])))
    return pairs + ([(free, None)] if free is not None else [])
