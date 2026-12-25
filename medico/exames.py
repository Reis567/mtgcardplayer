"""MEDICO: os exames da lista. Cada exame devolve um dicionario pronto para a pagina:

{'id', 'name', 'icon', 'state', 'head', 'points', 'text', 'problems', ...}
state: 'ruim' (tratar), 'atencao', 'bom' ou 'neutro' (so informa).
problems: [{'weight', 'title', 'math', 'means', 'cards'}]: o que vai para o resumo do topo. Todo
problema traz a conta (math) e o que ela muda na partida (means); sem conta nao ha problema.

O deck e comparado, sempre que ha dados, com a media dos decks do mesmo comandante; as duas
contas usam a mesma regua (cards.synergy), entao um erro de leitura do texto pesa igual dos dois lados.
As chances sao exatas (medico.contas): sem mulligan e sem compra extra, 7 cartas + 1 por turno.
"""
import re
from collections import Counter

from cards import leitura, metas

from . import contas
from .contas import chance          # noqa: F401 - usado pela receita e pelos testes
from .lista import WINS, wins_of

BAD, WARN, GOOD, INFO = 'ruim', 'atencao', 'bom', 'neutro'
COLOR_NAMES = {'W': 'Branco', 'U': 'Azul', 'B': 'Preto', 'R': 'Vermelho', 'G': 'Verde'}
ROLE_INFO = {
    'ramp': ('Aceleração', 'leaf', 'fontes de aceleração de mana'),
    'draw': ('Compra', 'book-open', 'cartas que compram ou dão vantagem'),
    'removal': ('Remoção', 'crosshair', 'respostas pontuais'),
    'wipe': ('Limpa-mesa', 'broom', 'limpezas de mesa'),
    'protection': ('Proteção', 'shield', 'proteções e anulações'),
}
CURVE_TOP = 7
KARSTEN = 'https://scrollvault.net/guides/commander-land-count-data.html'      # pagina que explica a conta; a original saiu do ar
# Terreno no verso de uma magica, na conta de terrenos do mesmo estudo (raro e mitico / demais)
BACK_LAND = {'mythic': 0.74}
BACK_LAND_OTHER = 0.38


def plural(number, one, many):
    return f'{number} {one if number == 1 else many}'


def decimal(value, digits=1):
    return f'{value:.{digits}f}'.replace('.', ',')


def pct(value):
    """0.617 -> 62; o que existe nunca vira 0 nem 100."""
    number = round(100 * value)
    return 1 if number == 0 and value > 0 else 99 if number == 100 and value < 1 else number


def full(lista):
    """A lista esta completa o bastante para cobrar quantidade?"""
    return lista.count >= lista.size - 2


def problem(weight, title, math, means, cards=()):
    return {'weight': weight, 'title': title, 'math': math, 'means': means, 'cards': list(cards)}


# ---------------------------------------------------------------- mana
def lands_goal(lista):
    """Quantos terrenos a comparacao usa: a media dos decks do comandante, ou a referencia geral."""
    return lista.goals()['land']['usual']


def back_worth(lista):
    return sum(item.qty * BACK_LAND.get(item.card.rarity, BACK_LAND_OTHER) for item in lista.spells if item.back_land)


def cheap_help(lista):
    """Aceleracao e compra de custo 2 ou menos: o que o estudo de terrenos desconta."""
    return sum(item.qty for item in lista.spells if item.cost.total <= 2 and {'ramp', 'draw'} & set(item.roles))


def formula(lista):
    """Terrenos pela regressao de Frank Karsten para 99 cartas: 31,42 + 3,13 x custo medio - 0,28 x baratas."""
    costs = [(card.cmc or 0, 1) for card in lista.leaders] + [(item.cmc, item.qty) for item in lista.spells]
    total = sum(quantity for _cost, quantity in costs)
    average = sum(cost * quantity for cost, quantity in costs) / total if total else 0.0
    cheap = cheap_help(lista)
    return {'lands': 31.42 + 3.13 * average - 0.28 * cheap, 'average': average, 'cheap': cheap}


def land_classes(lista):
    """{mascara de cores: terrenos}: cada terreno pelas cores que faz de verdade."""
    classes = Counter()
    for item in lista.lands:
        classes[contas.mask_of(item.colors) | (contas.BITS['C'] if '{C}' in (item.card.oracle_text or '') else 0)] += item.qty
    return classes


def slots_of(cost, identity):
    slots = Counter()
    for slot in cost.slots:
        mask = contas.mask_of(color for color in slot if color in identity or color == 'C')
        if mask:
            slots[mask] += 1
    return slots


def castable(lista):
    """De cada carta com cor no custo: chance de as cores fecharem no turno dela, ja tendo os terrenos.

    So terrenos contam (quem ajuda alem deles aparece na simulacao). [{'item', 'turn', 'odds', ...}], a pior primeiro.
    """
    classes = land_classes(lista)
    spells = max(lista.count - lista.land_count, 0)
    rows, known = [], {}
    entries = [(None, card, leitura.cost_of(card)) for card in lista.leaders] + [(item, item.card, item.cost) for item in lista.spells]
    for item, card, cost in entries:
        slots = slots_of(cost, lista.identity)
        if not slots or item is not None and item.back_land:
            continue
        turn = max(cost.total + (2 if cost.x else 0), 1)        # X = 0 nao e jogada: conta com X = 2
        key = (tuple(sorted(slots.items())), turn)
        if key not in known:
            known[key] = contas.color_odds(classes, spells, slots, min(turn, 9), min(turn, 9))
        if known[key] is not None:
            rows.append({'item': item, 'card': card, 'name': card.name.split(' // ')[0], 'turn': turn, 'odds': known[key], 'cost': cost,
                         'percent': pct(known[key])})
    rows.sort(key=lambda row: (row['odds'], row['name']))
    return rows


def color_rows(lista, hard):
    """Por cor: simbolos pedidos, terrenos que fazem, a carta mais exigente e quantas fontes ela pede."""
    pips = lista.pips()
    total = sum(pips.values())
    lands, spells = lista.land_count, max(lista.count - lista.land_count, 0)
    rows = []
    for color in lista.identity:
        have = sum(item.qty for item in lista.lands if color in item.colors)
        others = sum(item.qty for item in lista.spells if color in item.makes and item.cmc <= 3)
        # A carta que mais exige desta cor: a que pede mais fontes para fechar em 9 de 10
        worst = None
        for row in hard:
            wanted = row['cost'].pips(color)
            if not wanted or not lands:
                continue
            turn = min(row['turn'], 9)
            needed = contas.sources_needed(lands, spells, wanted, turn, turn)
            if worst is None or needed > worst['needed']:
                worst = {'needed': needed, 'row': row, 'pips': wanted}
        early = contas.by_turn(have, 3, 1, max(lista.count, 40))
        rows.append({'color': color, 'name': COLOR_NAMES[color], 'pips': pips[color], 'need': round(100 * pips[color] / total) if total else 0,
                     'lands': have, 'others': others, 'early': pct(early), 'needed': worst and worst['needed'],
                     'worst': worst and worst['row'], 'worst_pips': worst and worst['pips'],
                     'lack': max(worst['needed'] - have, 0) if worst else 0, 'state': GOOD})
    return rows


def drops(lista, lands=None):
    """[{'turn', 'odds'}]: chance de ter terreno para todo turno ate T, com a lista e com outra quantidade."""
    lands = lista.land_count if lands is None else lands
    return [{'turn': turn, 'percent': pct(contas.by_turn(lands, turn, turn, max(lista.count, 40)))} for turn in (2, 3, 4, 5, 6)]


def exam_mana(lista):
    size = max(lista.count, 40)
    lands, back = lista.land_count, lista.back_lands
    goal, rule = lands_goal(lista), formula(lista)
    worth = lands + back_worth(lista)
    known = bool(lista.plan and lista.plan.data)
    # Problema so quando a lista sai da faixa entre as duas referencias, e nao de uma delas
    low, high = min(goal, rule['lands']), max(goal, rule['lands'])
    points, problems, state = [], [], GOOD
    screw = 1 - contas.by_turn(lands, 4, 3, size)
    flood = contas.by_turn(lands, 4, 7, size)
    four, wished = contas.by_turn(lands, 4, 4, size), contas.by_turn(round(low), 4, 4, size)
    if full(lista):
        source = f'Decks de {lista.short}: {goal}. ' if known else ''
        math = (f'{lands} terrenos' + (f' e {back} no verso de mágica' if back else '') + f'. {source}Conta de Karsten para custo médio '
                f'{decimal(rule["average"], 2)} e {rule["cheap"]} acelerações ou compras baratas: {round(rule["lands"])}.')
        if worth <= low - 1.8:
            state = BAD if worth <= low - 3.5 else WARN
            problems.append(problem(
                60 + 8 * (low - worth), 'Faltam terrenos', math,
                f'Quatro terrenos até o turno 4 saem em {pct(four)}% das partidas; com {round(low)}, em {pct(wished)}%. '
                f'Em {pct(screw)}% você chega ao turno 4 com dois ou menos.'))
        elif worth >= high + 2.5:
            state = WARN
            problems.append(problem(
                30 + 4 * (worth - high), 'Terrenos sobrando', math,
                f'São {round(worth - high)} vagas que podiam ser mágica: cada uma é uma compra a menos que ajuda no meio da partida.'))
    # A comparacao da tabela: a ponta da faixa que o deck ainda nao alcanca; dentro da faixa, nenhuma
    wanted = round(low) if worth <= low - 1 else round(high) if worth >= high + 1 else lands
    hard = castable(lista) if lands else []
    colors = color_rows(lista, hard)
    stuck = [row for row in hard if row['odds'] < 0.75 and row['item'] is not None]
    leader = next((row for row in hard if row['item'] is None), None)
    if lista.count >= 60 and len(lista.identity) > 1:
        for row in colors:
            mine = [card for card in stuck if row['color'] in ''.join(card['cost'].slots)]
            if row['lack'] and row['worst'] and row['worst']['odds'] < 0.75 and len(mine) >= 2:
                row['state'] = BAD if len(mine) >= 5 or row['worst']['odds'] < 0.5 and len(mine) >= 3 else WARN
        short = [row for row in colors if row['state'] in (BAD, WARN)]
        if short:
            worst = max(short, key=lambda row: (row['state'] == BAD, row['lack']))
            cards = [card for card in stuck if worst['color'] in ''.join(card['cost'].slots)]
            state = BAD if BAD in (state, worst['state']) else WARN
            first = cards[0]
            problems.append(problem(
                40 + 4 * min(len(cards), 8) + (12 if worst['state'] == BAD else 0), f'{worst["name"]} abaixo do que as cartas pedem',
                f'{worst["lands"]} terrenos fazem {worst["name"].lower()}; {worst["worst"]["name"]} pede {worst["needed"]} para sair no turno '
                f'{worst["worst"]["turn"]} em 9 de cada 10 vezes.',
                f'{first["name"]} trava por cor em {100 - first["percent"]}% das vezes em que você já tem os terrenos para ela'
                + (f', e outras {len(cards) - 1} passam de 25%.' if len(cards) > 2 else ', e outra passa de 25%.' if len(cards) == 2 else '.'),
                [card['item'] for card in cards[:8]]))
        if leader and leader['odds'] < 0.8:
            state = BAD if state == BAD else WARN
            problems.append(problem(
                58 + 60 * (0.8 - leader['odds']), f'As cores de {leader["name"].split(",")[0]} demoram',
                f'No turno {leader["turn"]}, já com {leader["turn"]} terrenos na mesa, as cores do comandante fecham em {leader["percent"]}% das vezes.',
                'Nas outras, ele espera uma cor aparecer com a mana parada.'))
    always = [item for item in lista.lands if item.tapped == 'sempre']
    tapped, maybe = sum(item.qty for item in always), sum(item.qty for item in lista.lands if item.tapped == 'as vezes')
    opening = contas.chance(tapped, 9, 2, size)
    if lands and tapped >= max(8, round(lands * 0.25)):
        state = BAD if state == BAD else WARN
        problems.append(problem(
            16 + 1.4 * tapped, f'{tapped} terrenos entram sempre virados', f'{tapped} de {lands} terrenos ({round(100 * tapped / lands)}%).',
            f'Em {pct(opening)}% das partidas você vê dois ou mais até o turno 2: cada um jogado no começo atrasa um turno de mana.', always[:10]))
    points = []
    head = f'{lands} terrenos' + (f' + {plural(back, "carta", "cartas")} com terreno no verso' if back else '')
    return {'id': 'mana', 'name': 'Mana', 'icon': 'mountains', 'state': state, 'head': head, 'points': points, 'problems': problems,
            'text': '' if problems else 'Terrenos na conta e cores bem servidas.', 'colors': colors, 'goal': goal, 'known': known, 'rule': rule,
            'rule_lands': round(rule['lands']), 'rule_average': decimal(rule['average'], 2), 'tapped': tapped, 'maybe': maybe, 'lands': lands,
            'back': back, 'drops': [dict(row, wished=other['percent']) for row, other in zip(drops(lista), drops(lista, wanted))],
            'wished': wanted, 'screw': pct(screw), 'flood': pct(flood), 'hard': [row for row in hard if row['odds'] < 0.8][:8],
            'karsten': KARSTEN, 'leader': leader, 'mono': len(lista.identity) < 2}


# ---------------------------------------------------------------- curva
def exam_curve(lista):
    mine = [0] * (CURVE_TOP + 1)
    for item in lista.spells:
        mine[min(item.cmc, CURVE_TOP)] += item.qty
    spells = sum(mine)
    average = lista.average_cmc()
    usual, usual_average = None, None
    if lista.trusted and lista.plan.data.get('curve'):
        usual = [0] * (CURVE_TOP + 1)
        weight = total = 0
        for cost, amount in lista.plan.data['curve'].items():
            if str(cost).isdigit():
                usual[min(int(cost), CURVE_TOP)] += amount
                weight += int(cost) * amount
                total += amount
        usual_average = weight / total if total else None
        # Na mesma quantidade de magicas do deck, para as barras se compararem
        usual = [amount * spells / total for amount in usual] if total else None
    early, heavy = sum(mine[:3]), sum(mine[6:])
    points, problems, state = [], [], GOOD
    clumsy = contas.chance(heavy, 7, 2, max(lista.count, 40))
    quiet = 1 - contas.chance(early, contas.seen(2), 1, max(lista.count, 40))
    if spells >= 40:
        limit = max(usual_average + 0.45, 3.0) if usual_average else 3.6
        if average >= limit + 0.4:
            state = BAD
        elif average >= limit:
            state = WARN
        if state != GOOD:
            heavy_cards = sorted((item for item in lista.spells if item.cmc >= 6), key=lambda item: (-item.cmc, item.short))
            problems.append(problem(
                32 + 44 * (average - limit), 'Deck mais pesado que o normal', f'Custo médio {decimal(average, 2)}' + (
                    f', contra {decimal(usual_average, 2)} nos decks de {lista.short}' if usual_average else '')
                + f'; {plural(heavy, "carta", "cartas")} de custo 6 ou mais.',
                f'Em {pct(clumsy)}% das mãos iniciais vêm duas ou mais dessas, que não saem antes do meio da partida.' if clumsy >= 0.1 or not usual_average
                else f'Num turno de 6 manas cabem {decimal(6 / average)} mágicas em média, contra {decimal(6 / usual_average)} nesses decks.', heavy_cards[:10]))
        usual_early = sum(usual[:3]) if usual else 20
        if early < min(usual_early - 7, 16):
            state = BAD if state == BAD else WARN
            problems.append(problem(
                38, 'Pouca jogada no começo', f'{plural(early, "carta", "cartas")} de custo 2 ou menos'
                + (f'; a média dos decks de {lista.short} é {round(usual_early)}.' if usual else '.'),
                f'Em {pct(quiet)}% das partidas nenhuma delas aparece até o turno 2, e a mesa anda sem você.'))
    peak = max(mine + (usual or [])) or 1
    return {'id': 'curva', 'name': 'Curva', 'icon': 'chart-bar', 'state': state, 'head': f'custo médio {decimal(average, 2)}',
            'points': points, 'problems': problems, 'text': '' if problems else 'No ritmo dos decks do comandante.' if usual else 'Sem exagero.',
            'usual': usual_average and decimal(usual_average, 2), 'early': early, 'heavy': heavy,
            'bars': [{'cost': f'{cost}+' if cost == CURVE_TOP else str(cost), 'count': count,
                      'height': round(100 * count / peak, 1),
                      # O numero fica acima da barra e da marca da media, para um nao cobrir o outro
                      'top': round(100 * max(count, usual[cost] if usual else 0) / peak, 1),
                      'usual': round(usual[cost], 1) if usual else None,
                      'usual_text': decimal(usual[cost]) if usual else None,
                      'mark': round(100 * usual[cost] / peak, 1) if usual else None} for cost, count in enumerate(mine)]}


# ---------------------------------------------------------------- funcoes
def role_goal(lista, role):
    """(alvo, vem dos decks do comandante?)."""
    goal = lista.goals()[role]
    return goal['usual'], goal['fonte'] == metas.COMANDANTE


# (turno ate quando a funcao precisa aparecer, o que acontece sem ela)
ROLE_NEED = {
    'ramp': (3, 'os turnos 2 e 3 passam sem adiantar mana, e o comandante sai no tempo normal ou depois'),
    'draw': (5, 'a mão acaba e você passa a jogar só o que comprar no turno'),
    'removal': (6, 'uma ameaça sozinha na mesa fica lá até alguém cuidar dela por você'),
    'wipe': (8, 'quando a mesa de alguém dispara na frente, não há como voltar'),
    'protection': (6, 'uma remoção basta para tirar o comandante ou a peça principal'),
}

SHORT_TITLES = {'ramp': ('Pouca aceleração', 'Nenhuma aceleração'), 'draw': ('Pouca compra de cartas', 'Nenhuma compra de cartas'),
                'removal': ('Pouca remoção', 'Nenhuma remoção'), 'wipe': ('Poucas limpezas de mesa', 'Nenhuma limpeza de mesa'),
                'protection': ('Pouca proteção', 'Nenhuma proteção')}


def exam_role(lista, role):
    name, icon, what = ROLE_INFO[role]
    count = lista.role_count(role)
    goal, known = role_goal(lista, role)
    cards = sorted(lista.with_role(role), key=lambda item: (item.cmc, item.short))
    turn, without = ROLE_NEED[role]
    size = max(lista.count, 40)
    # Carta que se paga mais barata (Blasphemous Act) conta como jogavel
    useful = sum(item.qty for item in cards if item.cmc <= turn or re.search(r'this spell costs [^.]*less', item.whole))
    odds, wished = contas.by_turn(useful, turn, 1, size), contas.by_turn(goal, turn, 1, size)
    state, points, problems = GOOD, [], []
    if lista.count >= lista.size - 10:
        missing = goal - count
        # O numero dos decks do comandante e uma media: so vira problema quando a distancia e clara
        # Enquanto os decks do comandante nao chegam, a referencia geral nao acusa nada: a media dele pode ser outra
        state = {'ruim': BAD, 'atencao': WARN}.get('' if lista.pending and not known else metas.alarme(count, goal), GOOD)
        if state != GOOD:
            source = f'os decks de {lista.short} levam perto de {goal}' if known else f'a referência geral é {goal} (o comandante do meio entre {metas.REFERENCIA_COMANDANTES})'
            weight = {'ramp': 46, 'draw': 46, 'removal': 44, 'wipe': 26, 'protection': 28}[role] + (14 if state == BAD else 0) + min(missing, 8)
            problems.append(problem(
                weight, SHORT_TITLES[role][not count], f'O seu tem {count}; {source}.',
                (f'Você vê uma até o turno {turn} em {pct(odds)}% das partidas' + (f' (com {goal}, seriam {pct(wished)}%)' if goal > count else '')
                 + f'. Nas outras, {without}.' if useful else f'Com {goal}, você veria uma até o turno {turn} em {pct(wished)}% das partidas. Sem isso, {without}.')
                + (f' {lista.short} também faz isso, mas só depois de descer.' if role in lista.leader_roles else ''), cards[:8]))
    cheap = sum(item.qty for item in cards if item.cmc <= 2)
    if role == 'ramp' and state == GOOD and count >= 6 and cheap * 3 < count:
        state = WARN
        problems.append(problem(
            34, 'A aceleração chega tarde', f'{cheap} de {count} custam 2 ou menos.',
            f'Só em {pct(contas.by_turn(cheap, 2, 1, size))}% das partidas há uma para o turno 2; as outras competem com jogar o próprio plano.', cards[:8]))
    return {'id': role, 'name': name, 'icon': icon, 'state': state, 'head': plural(count, 'carta', 'cartas'), 'what': what,
            'count': count, 'goal': goal, 'known': known, 'points': points, 'problems': problems, 'cards': cards, 'turn': turn, 'odds': pct(odds),
            'text': '' if points or known else 'Referência de um deck comum.'}


def exam_functions(lista, roles):
    """A tabela das funcoes, mais o que nao tem alvo (tutor, volta do cemiterio)."""
    extra = []
    for role, name, icon in (('tutor', 'Busca (tutor)', 'magnifying-glass'), ('recursion', 'Volta do cemitério', 'arrow-counter-clockwise')):
        cards = sorted((item for item in lista.spells if role in item.tags), key=lambda item: (item.cmc, item.short))
        extra.append({'id': role, 'name': name, 'icon': icon, 'count': sum(item.qty for item in cards), 'cards': cards})
    problems = [row for exam in roles for row in exam['problems']]
    state = BAD if any(exam['state'] == BAD for exam in roles) else WARN if problems else GOOD
    short = [exam['name'].lower() for exam in roles if exam['state'] in (BAD, WARN)]
    return {'id': 'funcoes', 'name': 'Funções', 'icon': 'squares-four', 'state': state, 'head': 'abaixo em ' + join(short) if short else 'nada em falta',
            'points': [], 'problems': problems, 'text': '', 'rows': roles, 'extra': extra, 'known': any(exam['known'] for exam in roles)}


def join(words):
    return ', '.join(words[:-1]) + (' e ' if len(words) > 1 else '') + words[-1] if words else ''


# ---------------------------------------------------------------- o que o deck consegue responder
TARGETS = (
    ('creature', 'Criatura', 'paw-print', 'uma criatura que trava ou acelera a partida (Drannith Magistrate, Craterhoof)'),
    ('artifact', 'Artefato', 'gear', 'The One Ring, Skullclamp ou uma pedra de combo'),
    ('enchantment', 'Encantamento', 'scroll', 'Rhystic Study ou Smothering Tithe'),
    ('planeswalker', 'Planeswalker', 'star', 'um planeswalker protegido por bloqueadores'),
    ('board', 'Mesa cheia', 'users-three', 'um exército de fichas ou de criaturas'),
    ('graveyard', 'Cemitério', 'skull', 'reanimação e Living Death'),
    ('spell', 'Mágica na pilha', 'prohibit', 'a peça final de um combo ou uma limpeza de mesa'),
    ('air', 'Voadores', 'bird', 'um time de voadores'),
)
ANSWER_TURN = 7


def answer_groups(lista):
    """{alvo: ([resolvem], [so ganham tempo])}, com terrenos e o comandante."""
    entries = [(item, item.answers) for item in lista.items]
    found = {key: ([], []) for key, _n, _i, _w in TARGETS}
    for item, answer in entries:
        for kind in ('creature', 'artifact', 'enchantment', 'planeswalker', 'graveyard', 'spell'):
            if kind in answer.hits:
                found[kind][0 if answer.hits[kind] == leitura.FULL else 1].append(item)
        if 'creature' in answer.mass and ('wipe' in item.roles or answer.hits['creature'] == leitura.FULL and not item.land):
            found['board'][0].append(item)
        elif 'creature' in answer.mass or 'wipe' in item.roles:
            found['board'][1].append(item)
        if leitura.air_guard(item.card):
            found['air'][0].append(item)
    return found


def exam_answers(lista):
    size, groups, rows, problems = max(lista.count, 40), answer_groups(lista), [], []
    leader_hits = {kind for card in lista.leaders for kind, how in leitura.answers(card).hits.items() if how == leitura.FULL}
    for key, name, icon, example in TARGETS:
        solid, weak = groups[key]
        count = sum(item.qty for item in solid)
        odds = contas.by_turn(count, ANSWER_TURN, 1, size)
        instant = sum(item.qty for item in solid if item.answers.instant)
        state = INFO if key in ('spell', 'air', 'planeswalker') else GOOD
        if lista.count >= lista.size - 10 and key in ('creature', 'artifact', 'enchantment', 'graveyard') and key not in leader_hits:
            if not count:
                state = WARN if key == 'graveyard' or weak else BAD
            elif count <= 2 and key != 'graveyard' or key == 'creature' and count <= 4:
                state = WARN
        rows.append({'id': key, 'name': name, 'icon': icon, 'count': count, 'weak': sum(item.qty for item in weak), 'instant': instant,
                     'odds': pct(odds) if count else 0, 'state': state, 'cards': sorted(solid, key=lambda item: (item.cmc, item.short)),
                     'soft': sorted(weak, key=lambda item: (item.cmc, item.short)), 'example': example, 'leader': key in leader_hits})
    by_id = {row['id']: row for row in rows}
    none = [by_id[key] for key in ('creature', 'artifact', 'enchantment') if by_id[key]['state'] == BAD]
    thin = [by_id[key] for key in ('creature', 'artifact', 'enchantment') if by_id[key]['state'] == WARN]
    for row in none:
        problems.append(problem(
            54 if row['id'] != 'creature' else 66, f'Nada tira {row["name"].lower()} da mesa', f'0 cartas de {lista.count} destroem, exilam ou roubam '
            f'{row["name"].lower()}.', f'Se cair {row["example"]}, fica até o fim ou até outro jogador resolver.'))
    if thin:
        names = join([row['name'].lower() for row in thin])
        cards = list({item.key: item for row in thin for item in row['cards']}.values())
        problems.append(problem(
            30 + 3 * len(thin), f'Poucas respostas a {names}', '; '.join(
                f'{row["name"].lower()}: {row["count"]} (uma na mão até o turno {ANSWER_TURN} em {row["odds"]}%)' for row in thin) + '.',
            f'Se cair {thin[-1]["example"]}, o normal é não ter a resposta na hora.', cards[:8]))
    grave = by_id['graveyard']
    if grave['state'] == WARN and not grave['count']:
        problems.append(problem(
            22, 'Nada mexe no cemitério dos outros', f'0 cartas de {lista.count} exilam ou travam cemitério.',
            'Contra reanimação, destruir a criatura só adia: ela volta. Um terreno como Bojuka Bog ou Scavenger Grounds não gasta vaga de mágica.'))
    state = BAD if none else WARN if thin or grave['state'] == WARN else GOOD
    gaps = [row['name'].lower() for row in none] + ([grave['name'].lower()] if not grave['count'] else [])
    return {'id': 'respostas', 'name': 'Respostas', 'icon': 'shield-slash', 'state': state,
            'head': 'sem resposta a ' + join(gaps) if gaps else 'poucas para ' + join([row['name'].lower() for row in thin]) if thin else 'responde a tudo um pouco',
            'points': [], 'problems': problems, 'text': '', 'rows': rows, 'turn': ANSWER_TURN}


# ---------------------------------------------------------------- formas de ganhar
def exam_wins(lista, whole=()):
    """Formas de ganhar que o texto das cartas mostra, e os combos completos do deck."""
    groups = {}
    for item in lista.spells:
        for key in wins_of(item):
            groups.setdefault(key, []).append(item)
    big = [item for item in lista.spells if (item.card.power or '').isdigit() and int(item.card.power) >= 6]
    shown = [{'name': label, 'cards': groups[key]} for key, label, _p in WINS if groups.get(key)]
    if len(big) >= 3:
        shown.append({'name': 'Criaturas de força 6 ou mais', 'cards': big})
    cards = {item.key for rows in groups.values() for item in rows}
    total = len(cards) + len({item.key for item in big} - cards)
    # O comandante tambem fecha partida: 21 de dano, ou o texto dele
    powers = [int(card.power) for card in lista.leaders if (card.power or '').isdigit()]
    voltron = bool(powers) and max(powers) >= 5
    problems, state = [], GOOD
    odds = contas.by_turn(total, 8, 1, max(lista.count, 40))
    if lista.count >= lista.size - 10 and not whole:
        listed = list({item.key: item for rows in groups.values() for item in rows}.values())
        if total <= 1 and not voltron:
            crowd = sum(item.qty for item in lista.spells if 'Creature' in item.type_line)
            state = WARN if crowd >= 28 else BAD
            problems.append(problem(
                34 if crowd >= 28 else 50, 'Quase nada encerra a partida', f'{total} de {lista.count} cartas fecham o jogo pelo texto, sem contar o combate comum.',
                f'Sobra o combate comum: {crowd} criaturas para tirar 120 de vida de três oponentes, sem golpe final quando a mesa trava.', listed))
        elif total <= 3:
            state = WARN
            problems.append(problem(
                32, 'Poucas cartas que encerram a partida', f'{total} cartas; uma delas aparece até o turno 8 em {pct(odds)}% das partidas.',
                'Se elas forem exiladas ou ficarem no fundo da biblioteca, não há plano B.', listed))
    return {'id': 'vitoria', 'name': 'Formas de ganhar', 'icon': 'trophy', 'state': state,
            'head': plural(total, 'carta que fecha o jogo', 'cartas que fecham o jogo')
            + (f' e {plural(len(whole), "combo completo", "combos completos")}' if whole else ''),
            'points': [], 'problems': problems, 'text': 'Pelo texto das cartas; o combate com o que está na mesa não entra nesta conta.',
            'groups': shown, 'combos': whole, 'total': total}


# ---------------------------------------------------------------- regras
def exam_rules(lista, check):
    state = GOOD if check.is_valid else WARN if check.only_count else BAD
    problems = [] if check.is_valid else [problem(
        200, 'O deck não vai para a mesa assim', ' '.join(str(message).rstrip('.') + '.' for message in check.messages[:4]),
        'A sala de espera recusa o deck até isso ser resolvido.')]
    return {'id': 'regras', 'name': 'Regras', 'icon': 'gavel', 'state': state,
            'head': 'pronto para jogar' if check.is_valid else f'{lista.count + len(lista.leaders)} de 100 cartas'
            if check.only_count else 'fora das regras', 'problems': problems,
            'points': [] if check.is_valid else check.messages[:6], 'text': 'Legal no Commander.' if check.is_valid else ''}


def all_exams(lista, check, whole=(), near=None):
    from . import plano
    roles = [exam_role(lista, role) for role in ('ramp', 'draw', 'removal', 'wipe', 'protection')]
    exams = [exam_mana(lista), exam_curve(lista)] + roles + [
        exam_functions(lista, roles), exam_answers(lista), exam_wins(lista, whole), plano.exam_plan(lista)]
    if not check.is_valid:
        exams.insert(0, exam_rules(lista, check))
    return [exam for exam in exams if exam]


def worst_first(exams, limit=5):
    """Os problemas do topo da pagina, do que mais pesa para o que menos pesa."""
    rows = [dict(row, exam=exam['id'], icon=exam['icon'], state=exam['state']) for exam in exams if exam['id'] not in ROLE_INFO
            for row in exam['problems']]
    rows.sort(key=lambda row: (-row['weight'], row['title']))
    return rows[:limit], rows[limit:]
