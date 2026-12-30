"""LABORATORIO: quando um teste para sozinho (sem Django).

Conferir o placar a cada partida e parar quando ele agrada fabrica conclusao que nao existe. Aqui as conferidas sao
poucas e marcadas (LADDER, em fracao do tamanho pedido), e cada uma so conclui com um rigor proprio, mais duro no
comeco. Com nada para descobrir, a chance de o teste concluir alguma coisa, somando todas as conferidas e as duas
dobras de partidas, fica abaixo de 5% (a conta exata esta em tests/test_parada.py).

O teste para por dois motivos:
    'certo'   ja da para concluir;
    'longe'   indo como vai, a chance de as partidas que faltam levarem a uma conclusao e menor que LEAST.
O segundo nunca vira conclusao: quem quiser joga as que faltam, e o rigor continua o mesmo, porque a conta do erro
foi feita sem contar com essa parada.

Vale para testes com plan['rule'] == RULE. Os mais antigos seguem a escada deles (pares.LADDER).
"""
import math
from statistics import NormalDist

RULE = 2
LADDER = ((0.25, 0.005), (0.5, 0.010), (0.75, 0.014), (1, 0.026), (2, 0.012), (4, 0.006))
FLOOR = 16              # nenhuma conferida antes disto
LEAST = 0.10            # 'longe': chance de ainda concluir
_normal = NormalDist()


def steps(total, cycle=1, floor=FLOOR):
    """[(quantas partidas, rigor)] das conferidas. cycle: partidas ate todos passarem pelos mesmos lugares; so se confere em volta completa."""
    out = {}
    for share, alpha in LADDER:
        size = math.ceil(total * share)
        if share < 1:
            size = min(total, math.ceil(max(size, floor) / cycle) * cycle)
        out[size] = max(alpha, out.get(size, 0))
    return sorted(out.items())


def hope(z, share, alpha):
    """Chance de concluir no fim (para qualquer lado), estando em `z` desvios com `share` das partidas jogadas."""
    need, left = _normal.inv_cdf(1 - alpha / 2) * math.sqrt(share), math.sqrt(1 - share)
    return _normal.cdf((z - need) / left) + _normal.cdf((-z - need) / left)


def far(z, size, total, alpha):
    """Nesta conferida ja da para desistir? total: o tamanho pedido; alpha: o rigor da conferida dele."""
    return size < total and hope(z, size / total, alpha) < LEAST


def reached(ladder, count):
    """(quantas conferidas ja passaram, a proxima ou None)."""
    past = sum(1 for size, _ in ladder if size <= count)
    return past, ladder[past][0] if past < len(ladder) else None


def rate(outcomes, base, total, ladder, compared=1, least=1):
    """Uma taxa contra `base`. outcomes: True/False, ou None (partida sem vencedor), na ordem em que foram marcadas.

    Devolve {'verdict', 'look', 'size', 'alpha', 'far', 'next'}: a conclusao da primeira conferida que concluiu (e que as partidas seguintes nao
    desmentiram), o rigor em vigor e, se for o caso, que ja nao vale a pena seguir. least: vencedores para poder dizer algo."""
    from .numbers import interval, verdict
    past, coming = reached(ladder, len(outcomes))
    last = dict(ladder)[total]
    out = {'verdict': '', 'look': past, 'size': ladder[past - 1][0] if past else 0, 'alpha': ladder[max(0, past - 1)][1] / compared, 'far': False, 'next': coming}
    for number, (size, alpha) in enumerate(ladder[:past], 1):
        known = [won for won in outcomes[:size] if won is not None]
        if len(known) < least:
            continue
        low, high = interval(sum(known), len(known), compared, 1 - alpha)
        found = verdict(low, high, base)
        if found:
            every = [won for won in outcomes if won is not None]
            mean = sum(every) / len(every)
            if (mean > base) == (found == 'above') and mean != base:
                out.update(verdict=found, look=number, size=size, alpha=alpha / compared)
            return out
        if number == past:
            z = (sum(known) - len(known) * base) / math.sqrt(len(known) * base * (1 - base))
            out['far'] = far(z, size, total, last / compared)
    return out


def settled(rows):
    """Todas as perguntas do teste ja tem resposta, ou nao vao ter?"""
    return bool(rows) and all(row['verdict'] or row['far'] for row in rows)
