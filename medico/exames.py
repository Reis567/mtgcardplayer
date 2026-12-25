"""MEDICO: os exames da lista. Cada exame devolve um dicionario pronto para a pagina:

{'id', 'name', 'icon', 'state', 'head', 'text', ...}
state: 'ruim' (tratar), 'atencao', 'bom' ou 'neutro' (so informa).

O deck e comparado, sempre que ha dados, com a media dos decks do mesmo comandante; as duas
contas usam a mesma regua (cards.synergy), entao um erro de leitura do texto pesa igual dos dois lados.
"""
from math import comb

from decks.views import cost_pips

from .lista import WINS, wins_of

BAD, WARN, GOOD, INFO = 'ruim', 'atencao', 'bom', 'neutro'
COLOR_NAMES = {'W': 'Branco', 'U': 'Azul', 'B': 'Preto', 'R': 'Vermelho', 'G': 'Verde'}
ROLE_INFO = {
    'ramp': ('Aceleração', 'leaf', 'fontes de aceleração de mana', 10),
    'draw': ('Compra', 'book-open', 'cartas que compram ou dão vantagem', 9),
    'removal': ('Remoção', 'crosshair', 'respostas pontuais', 7),
    'wipe': ('Limpa-mesa', 'broom', 'limpezas de mesa', 2),
    'protection': ('Proteção', 'shield', 'proteções e anulações', 3),
}
CURVE_TOP = 7


def plural(number, one, many):
    return f'{number} {one if number == 1 else many}'


def decimal(value, digits=1):
    return f'{value:.{digits}f}'.replace('.', ',')


def chance(sources, draws, wanted=1, size=99):
    """Chance de ver `wanted` fontes ou mais em `draws` cartas de um baralho de `size`."""
    sources, draws = min(sources, size), min(draws, size)
    miss = sum(comb(sources, got) * comb(size - sources, draws - got) for got in range(min(wanted, draws + 1))
               if draws - got <= size - sources)
    return 1 - miss / comb(size, draws) if size else 0.0


def lands_goal(lista):
    """Quantos terrenos a comparacao usa: a media dos decks do comandante, ou 36."""
    return lista.plan.lands() if lista.plan and lista.plan.data else 36


def exam_mana(lista):
    size = max(lista.count, 40)
    goal = lands_goal(lista)
    lands, back = lista.land_count, lista.back_lands
    worth = lands + back * 0.5
    always = sum(item.qty for item in lista.lands if item.tapped == 'sempre')
    maybe = sum(item.qty for item in lista.lands if item.tapped == 'as vezes')
    points, state = [], GOOD
    # A comparacao de quantidade so vale para o deck inteiro
    if lista.count >= lista.size - 2:
        if worth <= goal - 3:
            state = BAD
            points.append(f'São {plural(lands, "terreno", "terrenos")}; o alvo para este comandante é perto de {goal}. '
                          'Com menos, a mesa trava mais vezes.')
        elif worth <= goal - 2:
            state = WARN
            points.append(f'São {plural(lands, "terreno", "terrenos")}, um pouco abaixo do alvo de {goal}.')
        elif lands >= goal + 4:
            state = WARN
            points.append(f'São {lands} terrenos, {lands - goal} acima do alvo de {goal}: vaga que podia ser mágica.')

    # ----- cores: o que as cartas pedem contra o que os terrenos dao
    pips = lista.pips()
    total_pips = sum(pips.values())
    colors = []
    sources = {c: sum(item.qty for item in lista.lands if c in item.colors) for c in lista.identity}
    others = {c: sum(item.qty for item in lista.spells if c in item.makes and item.cmc <= 3) for c in lista.identity}
    for color in lista.identity:
        need = pips[color] / total_pips if total_pips else 0.0
        early = chance(sources[color], 10, 1, size)
        hard = []
        for item in lista.spells:
            wanted = cost_pips(item.card.mana_cost)[color]
            if wanted < 2 or '/' in (item.card.mana_cost or ''):
                continue
            odds = chance(sources[color] + others[color], 7 + max(item.cmc, wanted), wanted, size)
            if odds < 0.5:
                hard.append((odds, item.short, wanted))
        hard.sort()
        row = {'color': color, 'name': COLOR_NAMES[color], 'pips': pips[color], 'need': round(100 * need),
               'lands': sources[color], 'share': round(100 * sources[color] / lands) if lands else 0,
               'others': others[color], 'early': round(100 * early), 'hard': [name for _o, name, _w in hard[:3]],
               'state': GOOD}
        if pips[color] and lista.count >= 60:
            if early < 0.6 and need >= 0.12:
                row['state'] = BAD
            elif early < 0.72 and need >= 0.15 or need >= 0.3 and early < 0.8 or len(hard) >= 3:
                row['state'] = WARN
        colors.append(row)
    for row in colors:
        if row['state'] == BAD:
            state = BAD
            points.append(f'{row["name"]}: só {plural(row["lands"], "terreno faz", "terrenos fazem")} essa cor, e ela é '
                          f'{row["need"]}% do que as cartas pedem. Chance de ter a cor até o turno 3: {row["early"]}%.')
        elif row['state'] == WARN:
            state = BAD if state == BAD else WARN
            points.append(f'{row["name"]}: {row["lands"]} terrenos para {row["need"]}% dos símbolos '
                          f'({row["early"]}% de chance de ter a cor até o turno 3).'
                          + (f' Difícil pagar {", ".join(row["hard"][:2])} no tempo.' if row['hard'] else ''))
    if lands and always >= max(9, round(lands * 0.27)):
        state = BAD if state == BAD else WARN
        points.append(f'{always} terrenos entram sempre virados: isso custa turnos no começo.')
    head = f'{lands} terrenos' + (f' + {plural(back, "carta", "cartas")} com terreno no verso' if back else '')
    return {'id': 'mana', 'name': 'Base de mana', 'icon': 'mountains', 'state': state, 'head': head, 'points': points,
            'text': 'Terrenos na conta e cores bem servidas.' if not points else '', 'colors': colors, 'goal': goal,
            'tapped': always, 'maybe': maybe, 'lands': lands}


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
    points, state = [], GOOD
    if spells >= 40:
        limit = max(usual_average + 0.45, 3.0) if usual_average else 3.6
        if average >= limit + 0.4:
            state = BAD
        elif average >= limit:
            state = WARN
        if state != GOOD:
            points.append(f'Custo médio {decimal(average, 2)}' + (
                f', contra {decimal(usual_average, 2)} nos decks de {lista.short}.' if usual_average else ': deck pesado.')
                + f' São {plural(heavy, "carta", "cartas")} de custo 6 ou mais.')
        usual_early = sum(usual[:3]) if usual else 20
        if early < min(usual_early - 7, 16):
            state = BAD if state == BAD else WARN
            points.append(f'Só {plural(early, "carta", "cartas")} de custo 2 ou menos'
                          + (f' (a média do comandante é {round(usual_early)})' if usual else '')
                          + ': os primeiros turnos passam em branco.')
    peak = max(mine + (usual or [])) or 1
    return {'id': 'curva', 'name': 'Curva', 'icon': 'chart-bar', 'state': state, 'head': f'custo médio {decimal(average, 2)}',
            'points': points, 'text': '' if points else 'Curva no ritmo do comandante.' if usual else 'Curva sem exagero.',
            'usual': usual_average and decimal(usual_average, 2),
            'bars': [{'cost': f'{cost}+' if cost == CURVE_TOP else str(cost), 'count': count,
                      'height': round(100 * count / peak, 1),
                      # O numero fica acima da barra e da marca da media, para um nao cobrir o outro
                      'top': round(100 * max(count, usual[cost] if usual else 0) / peak, 1),
                      'usual': round(usual[cost], 1) if usual else None,
                      'usual_text': decimal(usual[cost]) if usual else None,
                      'mark': round(100 * usual[cost] / peak, 1) if usual else None} for cost, count in enumerate(mine)]}


def role_goal(lista, role):
    """(alvo, vem dos decks do comandante?)."""
    if lista.trusted and lista.usual_roles():
        return lista.usual_roles().get(role, 0), True
    return ROLE_INFO[role][3], False


def exam_role(lista, role):
    name, icon, what, _default = ROLE_INFO[role]
    count = lista.role_count(role)
    goal, known = role_goal(lista, role)
    cards = sorted(lista.with_role(role), key=lambda item: (item.cmc, item.short))
    state, points = GOOD, []
    if lista.count >= lista.size - 10:
        missing = goal - count
        # O numero dos decks do comandante e uma media: so vira problema quando a distancia e clara
        if missing >= 3 and count < goal * 0.5 or goal >= 2 and count == 0:
            state = BAD
        elif missing >= 3 and count < goal * 0.7 or missing == 2 and goal <= 4:
            state = WARN
        if state != GOOD:
            points.append((f'Os decks de {lista.short} levam perto de {goal}; o seu tem {count}.' if known else
                           f'O seu tem {count}; um deck comum leva perto de {goal}.'))
    cheap = sum(item.qty for item in cards if item.cmc <= 2)
    if role == 'ramp' and state == GOOD and count >= 6 and cheap * 3 < count:
        state = WARN
        points.append(f'Só {plural(cheap, "fonte custa", "fontes custam")} 2 ou menos: a aceleração chega tarde.')
    return {'id': role, 'name': name, 'icon': icon, 'state': state, 'head': plural(count, 'carta', 'cartas'), 'what': what,
            'count': count, 'goal': goal, 'known': known, 'points': points, 'cards': cards,
            'text': '' if points or known else 'Referência de um deck comum.'}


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
    points, state = [], GOOD
    if lista.count >= lista.size - 10 and not whole:
        if total <= 1 and not voltron:
            state = BAD
            points.append('Quase nenhuma carta do deck encerra a partida sozinha: ele depende de muitos ataques pequenos.')
        elif total <= 3:
            state = WARN
            points.append(f'Só achei {plural(total, "carta que fecha", "cartas que fecham")} a partida: se elas saírem do jogo, falta plano B.')
    return {'id': 'vitoria', 'name': 'Formas de ganhar', 'icon': 'trophy', 'state': state,
            'head': plural(total, 'carta que fecha o jogo', 'cartas que fecham o jogo')
            + (f' e {plural(len(whole), "combo completo", "combos completos")}' if whole else ''),
            'points': points, 'text': 'Pelo texto das cartas; o combate com o que está na mesa não entra nesta conta.',
            'groups': shown, 'combos': whole}


def exam_synergy(lista):
    """Quantas cartas conversam com o comandante, e quais nao fazem nem isso nem uma funcao."""
    if not lista.plan:
        return None
    joined = [item for item in lista.spells if item.strength >= 0.42 or (item.gain or 0) >= 0.05]
    others = [item for item in lista.spells if item not in joined and not item.roles and (item.use or 0) < 0.05]
    others.sort(key=lambda item: (item.strength, -item.cmc, item.short))
    spells = sum(item.qty for item in lista.spells)
    share = sum(item.qty for item in joined) / spells if spells else 0
    state, points = GOOD, []
    if lista.count >= lista.size - 10:
        if share < 0.3:
            state = WARN
            points.append(f'Menos de um terço das mágicas conversa com o que {lista.short} faz.')
        if len(others) >= 12:
            state = WARN
            points.append(f'{len(others)} cartas não têm função clara nem ligação com o comandante.')
    return {'id': 'sinergia', 'name': 'Sinergia com o comandante', 'icon': 'sparkle', 'state': state,
            'head': f'{sum(item.qty for item in joined)} de {spells} mágicas', 'points': points, 'cards': [],
            'loose': others, 'text': '' if points else f'Boa parte do deck trabalha para {lista.short}.'}


def exam_rules(lista, check):
    state = GOOD if check.is_valid else WARN if check.only_count else BAD
    return {'id': 'regras', 'name': 'Regras', 'icon': 'gavel', 'state': state,
            'head': 'pronto para jogar' if check.is_valid else f'{lista.count + len(lista.leaders)} de 100 cartas'
            if check.only_count else 'fora das regras',
            'points': [] if check.is_valid else check.messages[:6], 'text': 'Legal no Commander.' if check.is_valid else ''}


def all_exams(lista, check, whole=()):
    exams = [exam_mana(lista), exam_curve(lista)] + [
        exam_role(lista, role) for role in ('ramp', 'draw', 'removal', 'wipe', 'protection')]
    exams += [exam_wins(lista, whole), exam_synergy(lista)]
    if not check.is_valid:
        exams.insert(0, exam_rules(lista, check))
    return [exam for exam in exams if exam]
