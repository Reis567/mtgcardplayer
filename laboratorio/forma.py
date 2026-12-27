"""LABORATORIO: quem carrega o deck e por que ele perde, pelas partidas ja jogadas pelos bots.

    from laboratorio.forma import read
    read(deck)  ->  {'games', 'wins', 'losses', 'tests', 'enough', 'carry': [...], 'stuck': [...], 'reasons': [...]}

carry    cartas que mais aparecem nas vitorias: {'pk', 'name', 'came', 'wins', 'rate', 'base', 'sure'}
stuck    cartas que ficam na mao nas derrotas: {'pk', 'name', 'held', 'seen', 'share'}
family   True quando o deck ainda jogou pouco e a leitura vem de todas as versoes dele (mesmo dono, mesmo comandante)
reasons  motivos das derrotas: {'id', 'text', 'share', 'other', 'focus', 'count'}; `other` e a parte das VITORIAS em que o
         mesmo aconteceu. So entra o que acontece bem mais quando perde: o que acontece igual nas duas nao explica nada.

Partida longa mostra mais cartas, e quem vence costuma ter jogado mais: por isso a comparacao da carta e so entre
partidas em que ela veio, contra a media do deck, e o "ja da para confiar" vem da conta corrigida de evidence.for_deck.
"""
from collections import Counter

from .evidence import for_deck, lineage
from .models import Experiment, ExperimentGame

MOST = 400
ENOUGH_LOSSES = 8
EARLY = 8                    # turnos do deck
CARRY_MIN = 6                # partidas em que a carta veio
GAP = 0.12                   # quanto mais nas derrotas do que nas vitorias para virar motivo

FOCUS = {
    'cedo': 'Segurar o começo', 'criaturas': 'Mais criaturas cedo', 'terrenos': 'Não travar de mana', 'sobra': 'Mais compra de cartas',
    'comandante': 'Comandante mais cedo', 'presas': 'Menos carta parada', 'fecha': 'Fechar a partida',
}


def rows_of(deck, family=False):
    """[(venceu, dados)] das partidas em que este deck jogou com a propria lista: confrontos e o braco 0 das trocas."""
    tests = [test.pk for test in lineage(deck, 30)] if family else list(
        Experiment.objects.filter(deck=deck, kind__in=('match', 'swap', 'versions')).order_by('-created_at').values_list('pk', flat=True)[:30])
    rows = ExperimentGame.objects.filter(experiment__in=tests, arm=0).exclude(result=ExperimentGame.NONE).order_by('-id').values_list('result', 'data')[:MOST]
    return tests, [(result == ExperimentGame.WIN, data) for result, data in rows if data.get('turn')]


def happened(data, creatures):
    """O que aconteceu nesta partida: {motivo}."""
    out, turn = set(), data['turn']
    lands, cards = data.get('lands') or [], data.get('cards') or {}
    if turn <= EARLY:
        out.add('cedo')
    if sum(row[1] for pk, row in cards.items() if int(pk) in creatures) <= 1:
        out.add('criaturas')
    if len(lands) >= 4 and lands[3] <= 2:
        out.add('terrenos')
    seen, seen_lands = data.get('seen') or [], data.get('seen_lands') or []
    if len(seen) >= 7 and seen[-1] and seen_lands[-1] / seen[-1] >= 0.55:
        out.add('sobra')
    if data.get('cmd') is None or data['cmd'] >= 7:
        out.add('comandante')
    if sum(row[2] for row in cards.values()) >= 3:
        out.add('presas')
    if turn >= 14:
        out.add('fecha')
    return out


WORDS = {
    'cedo': 'Perdeu até o turno %d' % EARLY,
    'criaturas': 'Jogou no máximo uma criatura',
    'terrenos': 'Tinha 2 terrenos ou menos no turno 4',
    'sobra': 'Mais da metade das cartas que vieram eram terrenos',
    'comandante': 'O comandante não entrou, ou só entrou do turno 7 em diante',
    'presas': 'Três cartas ou mais ficaram paradas na mão',
    'fecha': 'A partida passou do turno 14 e o deck não conseguiu fechar',
}


def read(deck):
    from cards.models import Card
    tests, rows = rows_of(deck)
    family = False
    if sum(not won for won, _ in rows) < ENOUGH_LOSSES:
        more_tests, more = rows_of(deck, True)
        if len(more) > len(rows):
            tests, rows, family = more_tests, more, True
    out = {'family': family, 'games': len(rows), 'wins': 0, 'losses': 0, 'tests': len(tests), 'enough': False, 'carry': [], 'stuck': [], 'reasons': [], 'how': []}
    if not rows:
        return out
    now = dict(deck.cards.values_list('card_id', 'quantity'))
    known = {card.pk: card for card in Card.objects.filter(pk__in=now)}
    spells = {pk for pk, card in known.items() if 'Land' not in (card.type_line or '').split(' // ')[0]}
    every = {int(pk) for _, data in rows for pk in data.get('cards') or {}}
    creatures = set(Card.objects.filter(pk__in=every, type_line__contains='Creature').values_list('pk', flat=True))
    wins = sum(won for won, _ in rows)
    losses = len(rows) - wins
    out.update(wins=wins, losses=losses, enough=losses >= ENOUGH_LOSSES)
    seen, held = {}, {}
    lost, won_too, how = Counter(), Counter(), Counter()
    for won, data in rows:
        for pk, (came, _played, stuck) in (data.get('cards') or {}).items():
            pk = int(pk)
            if pk in spells and came:
                row = seen.setdefault(pk, [0, 0])
                row[0] += 1
                row[1] += won
                if not won:
                    row = held.setdefault(pk, [0, 0])
                    row[0] += 1
                    row[1] += bool(stuck)
        (won_too if won else lost).update(happened(data, creatures))
        if not won and data.get('how'):
            how[data['how']] += 1
    base = wins / len(rows)
    sure = for_deck(deck)['cards'] if wins else {}
    short = lambda pk: known[pk].name.split(' // ')[0]
    out['carry'] = sorted(({
        'pk': pk, 'name': short(pk), 'came': came, 'wins': good, 'rate': good / came, 'rate_text': '%d%%' % round(100 * good / came),
        'base': '%d%%' % round(100 * base), 'sure': (sure.get(known[pk].name) or {}).get('verdict') == 'above',
    } for pk, (came, good) in seen.items() if came >= CARRY_MIN and good and good / came > base), key=lambda row: (-row['sure'], -row['rate'] * row['came'] / (row['came'] + 6), row['name']))[:8]
    out['stuck'] = sorted(({
        'pk': pk, 'name': short(pk), 'seen': came, 'held': stuck, 'share': '%d%%' % round(100 * stuck / came)}
        for pk, (came, stuck) in held.items() if stuck >= 2 and stuck / came >= 0.25), key=lambda row: (-row['held'], row['name']))[:8]
    if losses:
        for key, count in lost.items():
            share, other = count / losses, won_too[key] / wins if wins else 0.0
            if count >= 3 and share >= 0.2 and share - other >= GAP:
                out['reasons'].append({'id': key, 'text': WORDS[key], 'count': count, 'share': '%d%%' % round(100 * share), 'other': '%d%%' % round(100 * other) if wins else '',
                                       'focus': FOCUS[key], 'weight': share - other, 'width': '%.1f' % (100 * share)})
        out['reasons'].sort(key=lambda row: -row['weight'])
        out['reasons'] = out['reasons'][:4]
        out['how'] = [{'name': name, 'share': '%d%%' % round(100 * count / losses)} for name, count in how.most_common(3)]
    return out
