"""LABORATORIO: a pagina de rever uma partida guardada (narrar.py). Nas comparacoes, o mesmo bloco com cada lista, lado a lado."""
import re

from django.utils.html import escape
from django.utils.safestring import mark_safe

from accounts.templatetags.ui import mana

from .comparar import arm_names
from .narrar import named, read
from .planos import plan_for


def page(experiment, number):
    game = experiment.games.filter(number=number).exclude(story='').first()
    if game is None:
        return None
    games = [game]
    if experiment.kind not in ('match', 'matrix'):
        games = list(experiment.games.filter(block=game.block).exclude(story='').order_by('arm'))
        if len(games) > 2:               # a de agora e a primeira que terminou diferente dela: duas colunas cabem na tela
            other = next((row for row in games[1:] if (row.result == 'win') != (games[0].result == 'win')), games[1])
            games = [games[0], other]
    names = seats(experiment, game)
    stories = [read(row.story) for row in games]
    same = shared(stories) if len(stories) > 1 else 0
    labels = arm_names(experiment)
    mine = next((seat for seat, (_, me) in names.items() if me), None)
    return {'number': number, 'shared': turns(stories[0][:same], names), 'shared_count': same, 'names': [name for name, _ in names.values()],
            'columns': [{'title': labels.get(row.arm, '') if len(games) > 1 else '', 'result': result_of(experiment, row), 'won': row.result == 'win',
                         'turn': row.data.get('turn'), 'turns': turns(story[same:], names)} for row, story in zip(games, stories)], 'mine': mine}


def seats(experiment, game):
    """{assento: (nome do deck, e o testado?)}"""
    if experiment.kind == 'matrix':
        plan = plan_for(experiment)
        table = [experiment.lists['decks'][side]['name'] for side in plan.pairs[game.arm]]
        seat = game.block % 2
        return {seat: (table[0], True), 1 - seat: (table[1], False)}
    seat, foes = plan_for(experiment).seating(game.block)
    if experiment.kind == 'versions':        # mesao: os numeros da mesa sao das versoes, e a primeira e a referencia
        lists = experiment.plan['names']
        table = [(lists[index], False) for index in foes]
        table.insert(seat, (lists[0], True))
        return dict(enumerate(table))
    table = [(experiment.lists['opponents'][index]['name'], False) for index in foes]
    table.insert(seat, (experiment.lists['deck']['name'], True))
    return dict(enumerate(table))


def result_of(experiment, game):
    """No mesao quem venceu tem nome; nas outras, o resultado e do deck testado."""
    if experiment.kind == 'versions':
        winner = 0 if game.result == 'win' else game.data.get('by')
        return '%s venceu' % experiment.plan['names'][winner] if winner is not None else 'Sem vencedor'
    return game.get_result_display()


def shared(stories):
    """Quantos lances as duas partidas tem iguais desde o comeco, sem cortar um turno no meio."""
    count = 0
    for one, other in zip(*stories):
        if one != other:
            break
        count += 1
    if count and any(count < len(story) and story[count][0] == story[count - 1][0] for story in stories):
        turn = stories[0][count - 1][0]
        while count and stories[0][count - 1][0] == turn:
            count -= 1
    return count


COST = re.compile(r'(?:\{[0-9A-Z/]+\})+')


def drawn(text):
    """O lance com os custos em simbolos."""
    return mark_safe(COST.sub(lambda found: mana(found.group()), escape(text)))


def turns(rows, names):
    """[{'turn', 'lines': [(texto, e do deck testado?)]}]"""
    out, called = [], {seat: name for seat, (name, _) in names.items()}
    for turn, seat, text in rows:
        text = drawn(named(text, called))
        if not out or out[-1]['turn'] != turn:
            out.append({'turn': turn, 'lines': []})
        out[-1]['lines'].append((text, bool(seat is not None and names.get(seat, ('', False))[1])))
    return out
