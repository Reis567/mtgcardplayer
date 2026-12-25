"""O resumo da pagina Analise (/decks/analyzer/), com a contagem, as metas e os avisos do Medico.

A Analise mostra o retrato; o Medico explica e receita. As duas telas chamam as mesmas funcoes, entao o
mesmo deck nao pode sair com numeros diferentes numa e na outra.
"""
from cards import funcoes, metas

from . import exames
from .lista import Lista
from .views import STATE_WORDS, source_words, whole_combos

ICONS = {'ramp': 'trend-up', 'draw': 'cards', 'removal': 'crosshair', 'wipe': 'broom', 'protection': 'shield'}


def warnings(exam):
    """Os avisos de um exame em (titulo, conta)."""
    return [{'title': exam['name'], 'math': point} for point in exam['points']]


def meter(label, icon, count, goal, state, cards=(), why='', waiting=False):
    """Uma linha do medidor: a barra vai ate a media e o traco marca onde comeca o aviso."""
    top = max(goal['usual'], count, 1)
    word = (why or STATE_WORDS[state][0]).rstrip('.') + '.'
    if state == exames.GOOD and waiting and count < goal['usual']:
        word = 'Esperando os números do comandante para comparar.'
    elif state == exames.GOOD:
        gap = count - goal['usual']
        word = 'Em dia.' if gap >= 0 else 'Um pouco abaixo da média, sem motivo para alarme.'
    return {'label': label, 'icon': icon, 'count': count, 'usual': goal['usual'], 'min': goal['min'] if count < goal['min'] else 0, 'state': state, 'word': word,
            'fill': round(100 * count / top), 'mark': round(100 * goal['usual'] / top), 'cards': cards}


def summary(deck):
    lista = Lista(deck)
    goals = lista.goals()
    mana, curve = exames.exam_mana(lista), exames.exam_curve(lista)
    # So a quantidade de terrenos entra aqui; as cores da mana ficam para o Medico
    lands = [{'title': 'Terrenos', 'math': point} for point in mana['points'] if point.startswith('São ') and ' terreno' in point]
    short = goals['land']['usual'] - lista.land_count - lista.back_lands * 0.5
    land_state = exames.GOOD if not lands else exames.BAD if short >= 3 else exames.WARN
    rows = [meter('Terrenos', 'mountains', lista.land_count, dict(goals['land'], min=0), land_state, why=lands[0]['math'] if lands else '')]
    bad, warn = [], []
    (bad if land_state == exames.BAD else warn).extend(lands)
    for role in metas.CONTADAS:
        exam = exames.exam_role(lista, role)
        cards = [{'card': item.card, 'name': item.short, 'qty': item.qty, 'line': item.found[role]} for item in exam['cards']]
        rows.append(meter(funcoes.NOMES[role], ICONS[role], exam['count'], goals[role], exam['state'], cards, exam['points'][0] if exam['points'] else '',
                          lista.pending and goals[role]['fonte'] == metas.PADRAO))
        (bad if exam['state'] == exames.BAD else warn).extend(warnings(exam))
    (bad if curve['state'] == exames.BAD else warn).extend(warnings(curve))
    known = goals['ramp']['fonte'] == metas.COMANDANTE
    decks = f"{goals['ramp']['decks']:,}".replace(',', '.')
    return {
        'rows': rows, 'bad': bad, 'warn': warn, 'pending': lista.pending, 'missing': max(lista.size - lista.count, 0),
        'whole': lista.count + len(lista.leaders), 'source': source_words(lista), 'usual_cmc': curve['usual'], 'known': known,
        'from': (f'Metas: média de {decks} decks de {lista.short} (EDHREC), contada pela mesma leitura de texto.' if known else
                 f'Metas: o meio do caminho entre {metas.REFERENCIA_COMANDANTES} comandantes (EDHREC), ' + ('enquanto os dados do comandante não chegam.' if lista.pending else f'porque faltam decks de {lista.short} para comparar.')),
        'combos': whole_combos(deck)[0],
    }
