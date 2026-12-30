"""LABORATORIO: as contas das comparacoes (sem Django). Duas listas, a mesma partida.

Cada BLOCO e uma semente: a mesma mao, o mesmo oponente, o mesmo sorteio, jogada uma vez com cada lista.
So interessa o que MUDOU: se as duas ganham (ou as duas perdem) aquele bloco nao diz nada.

Quando parar. Olhar o resultado no meio e parar quando ele agrada fabrica conclusao que nao existe. Aqui os
momentos de olhar sao fixos (LADDER, em fracao do tamanho pedido) e cada um gasta um pedaco dos 5% de erro
que o teste inteiro pode ter; a soma fecha nos 5%, entao o teste vale parando em qualquer um deles. "Repetir
com mais partidas" e o degrau seguinte da mesma escada, ja descontado desde o comeco. Varias opcoes contra a
lista de agora dividem o erro entre elas (Bonferroni).

Conferido por simulacao em tests/test_pares.py: com listas iguais, menos de 5% dos testes concluem alguma coisa.
"""
import math
from statistics import NormalDist

from . import parada
from .numbers import _binom_cdf, interval

LADDER = ((0.5, 0.006), (0.75, 0.010), (1, 0.024), (2, 0.007), (4, 0.003))
MOST_EXTENSIONS = 2
_normal = NormalDist()


def looks(blocks):
    """[(blocos jogados, parte do erro)] dos momentos de olhar, para um teste pedido com `blocks` blocos."""
    return [(max(1, math.ceil(blocks * share)), alpha) for share, alpha in LADDER]


def sign_p(plus, minus):
    """Chance (bicaudal, exata) de uma divisao assim ou mais torta se as listas fossem iguais."""
    total = plus + minus
    if not total:
        return 1.0
    return min(1.0, 2 * _binom_cdf(min(plus, minus), total, 0.5))


def contrast(plus, minus, blocks, alpha):
    """Diferenca na chance de vencer, com a faixa. plus: blocos que so a nova venceu; minus: so a outra.

    A direcao vem da divisao dos blocos que mudaram (Clopper-Pearson, exato); o tamanho leva tambem a
    incerteza de quantos blocos mudam. O zero fica fora da faixa exatamente quando sign_p < alpha."""
    changed = plus + minus
    if not blocks:
        return {'delta': 0.0, 'low': -1.0, 'high': 1.0, 'verdict': ''}
    few, many = interval(changed, blocks, confidence=1 - alpha)
    if not changed:
        return {'delta': 0.0, 'low': -many, 'high': many, 'verdict': ''}
    low, high = (2 * side - 1 for side in interval(plus, changed, confidence=1 - alpha))
    return {'delta': (plus - minus) / blocks, 'low': low * (few if low > 0 else many), 'high': high * (many if high > 0 else few),
            'verdict': 'above' if low > 0 else 'below' if high < 0 else ''}


def judge(outcomes, blocks, compared=1, ladder=None, whole=False):
    """O que ja da para dizer. outcomes: [(venceu com a nova, venceu com a outra)] na ordem dos blocos.

    Decide so nos momentos da escada: devolve o contraste do primeiro momento que concluiu, ou o do ultimo
    momento alcancado; `look` diz qual (0 = nenhum ainda, e ai a faixa mostrada e a de agora, sem veredito).

    ladder: os momentos de parada.steps, que tambem dizem quando desistir (`far`). whole: jogou alem de uma
    conclusao; valem os numeros de todas as partidas, e a conclusao so fica se elas nao a desmentirem."""
    out, moments = None, ladder or looks(blocks)
    for number, (size, alpha) in enumerate(moments, 1):
        if len(outcomes) < size:
            break
        plus = sum(1 for new, old in outcomes[:size] if new and not old)
        minus = sum(1 for new, old in outcomes[:size] if old and not new)
        out = {**contrast(plus, minus, size, alpha / compared), 'plus': plus, 'minus': minus, 'blocks': size, 'look': number,
               'far': bool(ladder) and parada.far((plus - minus) / math.sqrt(max(1, plus + minus)), size, blocks, dict(ladder or {blocks: 1})[blocks] / compared)}
        if out['verdict']:
            return _whole(out, outcomes, moments, compared) if whole and len(outcomes) > size else out
    if out is None or len(outcomes) > out['blocks']:         # entre dois momentos: numeros de agora, sem concluir
        plus = sum(1 for new, old in outcomes if new and not old)
        minus = sum(1 for new, old in outcomes if old and not new)
        look = out['look'] if out else 0
        alpha = moments[min(look, len(moments) - 1)][1] / compared
        out = {**contrast(plus, minus, len(outcomes), alpha), 'plus': plus, 'minus': minus, 'blocks': len(outcomes), 'look': look, 'verdict': '', 'far': False}
    return out


def _whole(found, outcomes, moments, compared):
    plus = sum(1 for new, old in outcomes if new and not old)
    minus = sum(1 for new, old in outcomes if old and not new)
    past = sum(1 for size, _ in moments if size <= len(outcomes))
    now = contrast(plus, minus, len(outcomes), moments[past - 1][1] / compared)
    same = plus > minus if found['verdict'] == 'above' else minus > plus
    return {**found, **now, 'plus': plus, 'minus': minus, 'blocks': len(outcomes), 'verdict': found['verdict'] if same else ''}


def average(values, alpha):
    """Media com faixa (t aproximado) de valores pequenos por bloco; um pseudo-bloco de cada lado evita faixa zero."""
    count = len(values)
    if count < 2:
        return {'delta': sum(values) / count if count else 0.0, 'low': -2.0, 'high': 2.0, 'verdict': '', 'z': 0.0}
    middle = sum(values) / count
    spread = math.sqrt((math.fsum((value - middle) ** 2 for value in values) + 2) / (count - 1) / count)
    z = _normal.inv_cdf(1 - alpha / 2)
    reach = spread * (z + (z ** 3 + z) / (4 * (count - 1)) + (5 * z ** 5 + 16 * z ** 3 + 3 * z) / (96 * (count - 1) ** 2))
    low, high = max(-2.0, middle - reach), min(2.0, middle + reach)
    return {'delta': middle, 'low': low, 'high': high, 'verdict': 'above' if low > 0 else 'below' if high < 0 else '', 'z': middle / spread}


def judge_average(values, blocks, ladder=None, whole=False):
    """judge() para um numero por bloco (a sinergia de uma dupla)."""
    out, moments = None, ladder or looks(blocks)
    for number, (size, alpha) in enumerate(moments, 1):
        if len(values) < size:
            break
        out = {**average(values[:size], alpha), 'blocks': size, 'look': number}
        out['far'] = bool(ladder) and parada.far(out['z'], size, blocks, dict(ladder or {blocks: 1})[blocks])
        if out['verdict']:
            if whole and len(values) > size:
                now = average(values, moments[sum(1 for need, _ in moments if need <= len(values)) - 1][1])
                return {**out, **now, 'blocks': len(values), 'verdict': out['verdict'] if (now['delta'] > 0) == (out['verdict'] == 'above') and now['delta'] else ''}
            return out
    if out is None or len(values) > out['blocks']:
        look = out['look'] if out else 0
        out = {**average(values, moments[min(look, len(moments) - 1)][1]), 'blocks': len(values), 'look': look, 'verdict': '', 'far': False}
    return out


def seen_share(changed, size, top):
    """Chance de pelo menos uma das cartas trocadas estar entre as `top` primeiras do grimorio."""
    if changed <= 0 or size <= 0:
        return 0.0
    if size - changed < top:
        return 1.0
    return 1 - math.comb(size - changed, top) / math.comb(size, top)


# ---------------------------------------------------------------- escolher as m melhores entre varias (SAR)
def rounds(cards, budget):
    """Quantas partidas cada carta ainda na disputa tera jogado ao fim de cada rodada (cards - 1 rodadas).

    E o "aceita e rejeita" de Bubeck, Wang e Viswanathan (2013): a cada rodada sai da disputa a carta mais longe
    da linha de corte, para dentro (ja esta escolhida) ou para fora, e as partidas que sobram vao para as que
    ainda estao perto dela."""
    if cards < 2:
        return []
    scale = 0.5 + math.fsum(1 / step for step in range(2, cards + 1))
    out, before = [], 1
    for step in range(1, cards):
        before = max(before, math.ceil(max(0, budget - cards) / (scale * (cards + 1 - step))))
        out.append(before)
    return out


def race(cards, wanted, wins, budget):
    """Onde a disputa esta. cards: quantas; wanted: quantas ficam; wins: {carta: [0/1 por bloco]}.

    Devolve {'in': [...], 'out': [...], 'open': [...], 'need': partidas que as abertas precisam ter} e, quando
    acabou, 'need' None e 'in' completo."""
    inside, outside, still = [], [], list(range(cards))
    for need in rounds(cards, budget):
        left = wanted - len(inside)
        if left <= 0:
            outside += still
            still = []
            break
        if left >= len(still):
            inside += still
            still = []
            break
        if any(len(wins.get(card, ())) < need for card in still):
            return {'in': inside, 'out': outside, 'open': still, 'need': need}
        score = {card: sum(wins[card][:need]) / need for card in still}
        # Empate: vale a ordem dada (as cartas que ja estao no deck vem antes: na duvida, nao troca)
        ranked = sorted(still, key=lambda card: (-score[card], card))
        edge_in, edge_out = score[ranked[left - 1]], score[ranked[left]]
        best, worst = score[ranked[0]] - edge_out, edge_in - score[ranked[-1]]
        gone = ranked[-1] if worst >= best else ranked[0]
        (outside if worst >= best else inside).append(gone)
        still.remove(gone)
    if still:
        left = wanted - len(inside)
        ranked = sorted(still, key=lambda card: (-sum(wins.get(card, ())) / max(1, len(wins.get(card, ()))), card))
        inside += ranked[:left]
        outside += ranked[left:]
    return {'in': inside, 'out': outside, 'open': [], 'need': None}
