"""MEDICO: os numeros exatos de uma lista, para comparar duas versoes (trocas marcadas, consulta anterior)."""
from cards import leitura

from . import contas
from .exames import ROLE_INFO, castable, decimal, pct
from .plano import is_joined

VERSION = 2
# (chave, nome na tela, formato, para que lado melhora: 1 mais, -1 menos, 0 depende)
ROWS = (
    ('lands', 'Terrenos', 'n', 0),
    ('four', '4 terrenos até o turno 4', '%', 1),
    ('screw', '2 terrenos ou menos no turno 4', '%', -1),
    ('tapped', 'Terrenos sempre virados', 'n', -1),
    ('leader', 'Cores do comandante no turno dele', '%', 1),
    ('stuck', 'Cartas que travam por cor em mais de 25%', 'n', -1),
    ('average', 'Custo médio', 'd', -1),
    ('ramp', 'Aceleração', 'n', 1), ('draw', 'Compra', 'n', 1), ('removal', 'Remoção', 'n', 1), ('wipe', 'Limpa-mesa', 'n', 0),
    ('protection', 'Proteção', 'n', 1),
    ('artifact', 'Resposta a artefato até o turno 7', '%', 1), ('enchantment', 'Resposta a encantamento até o turno 7', '%', 1),
    ('creature', 'Resposta a criatura até o turno 7', '%', 1), ('graveyard', 'Resposta a cemitério até o turno 7', '%', 1),
    ('joined', 'Mágicas ligadas ao comandante', 'n', 1),
)
FEW = 0.015                 # diferenca de chance menor que isso nao se anuncia


def measure(lista):
    size = max(lista.count, 40)
    hard = castable(lista) if lista.land_count else []
    leaders = [row['odds'] for row in hard if row['item'] is None]
    out = {'v': VERSION, 'lands': lista.land_count, 'four': contas.by_turn(lista.land_count, 4, 4, size),
           'screw': 1 - contas.by_turn(lista.land_count, 4, 3, size), 'tapped': sum(item.qty for item in lista.lands if item.tapped == 'sempre'),
           'leader': min(leaders) if leaders else 1.0, 'stuck': sum(row['odds'] < 0.75 for row in hard if row['item'] is not None),
           'average': round(lista.average_cmc(), 3), 'joined': sum(item.qty for item in lista.spells if is_joined(item))}
    for role in ROLE_INFO:
        out[role] = lista.role_count(role)
    for kind in ('artifact', 'enchantment', 'creature', 'graveyard'):
        out[kind] = contas.by_turn(sum(item.qty for item in lista.items if item.answers.hits.get(kind) == leitura.FULL), 7, 1, size)
    return out


def show(value, kind):
    return f'{pct(value)}%' if kind == '%' else decimal(value, 2) if kind == 'd' else str(value)


def compare(before, after, everything=False):
    """[{'name', 'before', 'after', 'way'}]: way 'up' (melhorou), 'down' (piorou) ou '' (mudou, sem lado certo)."""
    rows = []
    for key, name, kind, side in ROWS:
        if key not in before or key not in after:
            continue
        gap = after[key] - before[key]
        moved = abs(gap) >= (FEW if kind == '%' else 0.01 if kind == 'd' else 1)
        if not moved and not everything:
            continue
        rows.append({'key': key, 'name': name, 'before': show(before[key], kind), 'after': show(after[key], kind),
                     'way': '' if not moved or not side else 'up' if gap * side > 0 else 'down'})
    return rows
