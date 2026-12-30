"""LABORATORIO: o que as comparacoes mostram (Troca, Dupla, Quantidade, Combinacoes, Todos contra todos).

Mesma regra de report.py: numero sempre com a quantidade de partidas, e frase de conclusao so nos momentos
marcados (pares.LADDER). `say` e a conclusao em uma frase; `kind` dela: 'good', 'bad', 'flat' ou 'wait'.
"""
import itertools
import math
from collections import Counter

from cards.models import Card

from . import numbers as N
from . import pares as P
from .lists import _whole, how_bot, trust
from .models import Experiment
from .planos import FINAL, FOCUS_TOP, plan_for

SAME_ENOUGH = 0.06         # a faixa inteira dentro disto: "jogam praticamente igual"
SCREW_TURN, SCREW_LANDS, FLOOD_TURN, FLOOD_SHARE = 4, 2, 8, 0.6


def points(value, plus=True):
    """0.12 -> '+12'"""
    whole = round(value * 100)
    return ('+' if whole > 0 and plus else '−' if whole < 0 else '') + str(abs(whole))


def pct(value):
    return '%d%%' % round(value * 100)


def css(value):
    return '%.1f' % (100 * min(1.0, max(0.0, value)))


def scale(found):
    """Um contraste pronto para o desenho: a regua vai de -50 a +50 pontos (o que passa disso encosta na borda)."""
    low, high = max(-0.5, found['low']), min(0.5, found['high'])
    return {**found, 'text': points(found['delta']), 'low_text': points(found['low']), 'high_text': points(found['high']),
            'left': css(low + 0.5), 'width': css(high - low), 'dot': css(max(-0.5, min(0.5, found['delta'])) + 0.5)}


def rate_row(name, wins, games, looks=1):
    low, high = N.interval(wins, games, looks)
    return {'name': name, 'wins': wins, 'games': games, 'rate': wins / games if games else 0, 'rate_text': pct(wins / games) if games else '-',
            'left': css(low), 'width': css(high - low), 'dot': css(wins / games) if games else '0', 'low_text': pct(low), 'high_text': pct(high)}


def outcome_rows(games):
    """As partidas como planos.py as le."""
    return [(game.arm, game.block, game.result, game.data.get('end') not in ('falha', 'tempo'), game.data.get('by')) for game in games]


def build(experiment):
    from .report import stopped
    games = list(experiment.games.all())
    done = outcome_rows(games)
    plan = plan_for(experiment, done)
    out = {
        'kind': experiment.kind, 'played': len(games), 'final': experiment.status == Experiment.DONE, 'title': experiment.plan.get('title', ''),
        'copied': sum(1 for game in games if game.data.get('copied')), 'broken': sum(1 for row in done if not row[3]),
        'weak_foes': [foe['name'] for foe in experiment.lists['opponents'] if trust(foe['bot']) == 'low'],
        'doubt': doubts(experiment), 'stop': stopped(experiment, plan, games),
    }
    out.update({'swap': _swap, 'amount': _amount, 'pair': _pair, 'combo': _combo, 'matrix': _matrix, 'versions': _versions}[experiment.kind](experiment, plan, games, out['final']))
    if out['doubt']['none'] and out['say']['kind'] != 'wait':
        out['say'] = {'kind': 'wait', 'text': 'Este teste não vale como resposta: o bot não sabe jogar %s, então ela ficou na mão o tempo todo.'
                      % _and(out['doubt']['none'])}
    out['stories'] = stories(experiment, games)
    return out


def _and(names):
    names = list(names)
    return names[0] if len(names) == 1 else ', '.join(names[:-1]) + ' e ' + names[-1]


def doubts(experiment):
    """Cartas em teste que o bot joga mal. A que ele nao joga anula o teste; a que joga em parte diminui a confianca."""
    out = {'none': [], 'part': [], 'why': [], 'total': 0, 'parts': [], 'nones': []}
    for name, how, why in noted(experiment).values():
        out['total'] += how != 'land'
        # Numa lista grande contra outra, uma carta parada nao anula tudo: so na troca pequena
        if how == 'none' and len(experiment.plan.get('out', ())) <= 5 and experiment.kind != 'combo':
            out['none'].append(name)
        elif how in ('none', 'part'):
            out['part'].append(name)
        if how in ('none', 'part'):
            out['why'].append([name, why, how])
            out['nones' if how == 'none' else 'parts'].append(name.split(' // ')[0])
    out['ok'] = out['total'] - len(out['why'])
    return out


def noted(experiment):
    """{id: [nome, como o bot joga, motivo]}. Num teste aberto vale o que o bot sabe hoje, nao o que sabia no pedido."""
    notes = experiment.plan.get('cards') or {}
    if not experiment.is_open or not notes:
        return notes
    cards = Card.objects.in_bulk([int(pk) for pk in notes])
    return {pk: [note[0], *how_bot(cards[int(pk)])] if int(pk) in cards else note for pk, note in notes.items()}


def _share(plan, changed):
    return P.seen_share(changed, len(plan.base), plan.top)


def _versus(plan, found, changed):
    """Um contraste com a conta para o deck todo: so conta nas partidas em que a troca aparece."""
    share = _share(plan, changed)
    row = scale(found)
    row.update(share=pct(share), deck_text=points(found['delta'] * share), deck_low=points(found['low'] * share), deck_high=points(found['high'] * share),
               flat=found['look'] > 0 and max(abs(found['low']), abs(found['high'])) <= SAME_ENOUGH,
               same=found['blocks'] - found.get('plus', 0) - found.get('minus', 0))
    return row


def _card_facts(experiment, plan, games):
    """Das cartas em teste: em quantas partidas vieram, quantas vezes foram jogadas e quantas ficaram presas."""
    notes = noted(experiment)
    facts = {}
    for game in games:
        for pk, (came, played, stuck) in (game.data.get('cards') or {}).items():
            if pk in notes:
                fact = facts.setdefault(pk, [0, 0, 0, 0])
                fact[0] += 1
                fact[1] += came
                fact[2] += played
                fact[3] += stuck
    images = {str(card.pk): card.image_normal or card.image_small or '' for card in Card.objects.filter(pk__in=[int(pk) for pk in notes])}
    return [{'pk': pk, 'name': note[0], 'bot': note[1], 'why': note[2], 'image': images.get(pk, ''), 'came': facts.get(pk, [0] * 4)[0],
             'seen': facts.get(pk, [0] * 4)[1], 'played': facts.get(pk, [0] * 4)[2], 'stuck': facts.get(pk, [0] * 4)[3]} for pk, note in notes.items()]


def _arms(experiment, plan, wins):
    return [rate_row(arm['name'], sum(wins[number].values()), len(wins[number])) for number, arm in enumerate(experiment.plan['arms'])]


# ---------------------------------------------------------------- o placar e as derrotas
def _board(experiment, plan, games, arms):
    """O topo da pagina: vitorias de cada lista, o normal da mesa, por que perdeu e os combos de cada uma."""
    fair, words = {Experiment.TABLE: (0.25, '1 em 4'), Experiment.TRIO: (1 / 3, '1 em 3')}.get(experiment.mode, (0.5, '1 em 2'))
    rows, combos = [], _combo_counts(experiment)
    known = experiment.plan.get('rounds') or []
    for number, arm in enumerate(arms):
        mine = [game for game in games if game.arm == number and game.data.get('end') not in ('falha', 'tempo')]
        lost = [game.data for game in mine if game.result == 'loss']
        lands = [data['lands'][4] for data in (game.data for game in mine) if len(data.get('lands') or ()) > 4]
        rows.append({**arm, 'number': number, 'deck': known[number] if number < len(known) else None, 'combos': combos[number] if number < len(combos) else None,
                     'closed': sum(1 for game in mine if (game.data.get('combo') or [False])[0]),
                     'fell': '%.0f' % (sum(data.get('turn') or 0 for data in lost) / len(lost)) if lost else '',
                     'lands': ('%.1f' % (sum(lands) / len(lands))).replace('.', ',') if lands else ''})
    base = [game for game in games if game.arm == 0]
    lost = [game.data for game in games if game.result == 'loss']
    how = Counter(data['how'] for data in lost if data.get('how'))
    # So a lista de agora entra na conta contra o normal: as partidas das outras sao as mesmas mesas, nao contam em dobro
    found = N.interval(arms[0]['wins'], arms[0]['games'], 4) if arms[0]['games'] else (0, 1)
    text = ''
    if len(base) >= 5 and found[1] < fair:
        text = 'O deck perde mais do que o normal desta mesa com qualquer uma das listas. A troca de cartas não é o maior problema.' if all(
            row['rate'] < fair for row in arms) else 'A lista de agora perde mais do que o normal desta mesa.'
    elif len(base) >= 5 and not any(row['wins'] for row in arms):
        text = 'Nenhuma vitória até aqui. Em %d mesas isso ainda pode ser azar: %s.' % (
            arms[0]['games'], 'um deck normal passa em branco em %s das vezes' % pct((1 - fair) ** arms[0]['games']))
    return {'rows': rows, 'fair': pct(fair), 'fair_css': css(fair), 'fair_words': words, 'text': text, 'tables': arms[0]['games'],
            'how': [{'name': {'combate': 'dano de combate', 'comandante': 'dano de comandante', 'dano': 'dano fora de combate'}.get(name, name), 'count': count}
                    for name, count in how.most_common(3)], 'lost': len(lost), 'any_combo': any(row['combos'] and row['combos'][0] for row in rows)}


def _combo_counts(experiment):
    """[(combos completos na lista, quantos deles o bot sabe fechar)] de cada lista da troca."""
    from combos.data import has_combos
    from engine.bot.loops import readable
    if not has_combos():
        return []
    entry = experiment.lists['deck']
    slots = [pk for pk, quantity in entry['cards'] for _ in range(quantity)]
    leaders = [pk for pk in (entry['commander'], entry['partner']) if pk]
    out, plans = [], [arm.get('swap') or {} for arm in experiment.plan['arms']]
    oracles = dict(Card.objects.filter(pk__in=set(slots) | set(leaders) | {pk for swap in plans for pk in swap.values() if pk}).values_list('pk', 'oracle_id'))
    for swap in plans:
        cards = [swap.get(str(place), pk) for place, pk in enumerate(slots)] + leaders
        found = _whole(frozenset(oracles[pk] for pk in cards if oracles.get(pk)))
        out.append((len(found), sum(1 for combo in found if readable(combo, list(combo.cards.all())))))
    return out


def _sides(experiment, facts):
    """As cartas que mudam, com a imagem e o que aconteceu com cada uma: as que so a lista de agora tem e as de cada opcao."""
    known = {fact['pk']: fact for fact in facts}
    pick = lambda pks: [known[str(pk)] for pk in pks if str(pk) in known]
    out = experiment.plan.get('out') or []
    if experiment.plan.get('sides'):
        named = [(name, pks) for name, pks in experiment.plan['sides']]
        rows = named if experiment.plan.get('packs') else [('Saíram da original', out)] + [('Entraram na ' + name, pks) for name, pks in named]
        return [{'name': name, 'cards': pick(pks), 'title': name} for name, pks in rows if pks]
    return [{'name': arm['name'], 'cards': pick(pks)} for arm, pks in zip(experiment.plan['arms'], [out, *(experiment.plan.get('options') or [])]) if pks]


# ---------------------------------------------------------------- Troca
def _swap(experiment, plan, games, final):
    wins, verdicts = plan.wins(), plan.verdicts()
    arms = _arms(experiment, plan, wins)
    changed = len(set().union(*plan.swaps(0)))
    versus = [{**_versus(plan, verdicts[arm], changed), 'name': arms[arm]['name'], 'arm': arm} for arm in range(1, plan.size)]
    version = bool(experiment.plan.get('version'))
    better = [row for row in versus if row['verdict'] == 'above']
    worse = [row for row in versus if row['verdict'] == 'below']
    blocks = max((row['blocks'] for row in versus), default=0)
    if len(versus) == 1:
        row = versus[0]
        thing = 'A outra lista' if version else 'A troca'
        if better:
            say = 'good', '%s ganha mais: %s pontos nas partidas em que a diferença aparece.' % (thing, row['text'])
        elif worse:
            say = 'bad', ('A lista de agora é melhor: a outra ganha %s pontos a menos.' if version else
                          'Melhor não trocar: a lista nova ganha %s pontos a menos quando a troca aparece.') % row['text'].lstrip('−')
        elif not final:
            say = 'wait', _so_far(plan, wins, arms)
        elif row['flat']:
            say = 'flat', 'Tanto faz: as duas listas jogam praticamente igual.'
        else:
            say = 'flat', ('Não dá para concluir: em %d mesas, %s ganhou %d e %s ganhou %d, e isso cabe na sorte. Trocar as cartas não mostrou ganho.' % (
                blocks, 'a lista de agora', arms[0]['wins'], 'a outra' if version else 'a nova', arms[1]['wins'])) if row['text'] != '0' else (
                'Não dá para concluir: deu empate, e com estas partidas ainda pode haver diferença para um dos lados.')
    else:
        if better:
            top = max(better, key=lambda row: row['delta'])
            say = 'good', 'Vale trocar: com %s o deck ganha mais (%s pontos quando a troca aparece).' % (top['name'], top['text'])
            if len(better) > 1:
                say = 'good', 'Vale trocar: %s ganham mais do que a lista de agora. Entre elas o teste não separa; a maior diferença foi a de %s.' % (
                    _and([row['name'] for row in better]), top['name'])
        elif not final:
            say = 'wait', _so_far(plan, wins, arms)
        elif len(worse) == len(versus):
            say = 'bad', 'Fique com a lista de agora: todas as opções ganharam menos.'
        else:
            say = 'flat', 'Não dá para dizer que alguma opção é melhor do que a lista de agora.%s' % (
                ' %s ficou para trás.' % _and([row['name'] for row in worse]) if worse else '')
    if experiment.plan.get('rounds'):
        say = say[0], say[1].replace('a lista de agora', 'a original').replace('A lista de agora', 'A original').replace('todas as opções ganharam', 'as rodadas ganharam').replace('alguma opção é', 'alguma rodada é')
    facts = _card_facts(experiment, plan, games)
    return {'arms': arms, 'versus': versus, 'say': {'kind': say[0], 'text': say[1]}, 'facts': facts, 'version': version, 'rounds': experiment.plan.get('rounds') or [],
            'board': _board(experiment, plan, games, arms), 'sides': _sides(experiment, facts),
            'changed': changed, 'share': pct(_share(plan, changed)), 'top': plan.top, 'blocks': blocks, 'blocks_total': plan.blocks}


EARLY = 20            # mesas: abaixo disso o placar balanca mais do que qualquer troca de cartas


def preview(score, games, coming, what='mesa'):
    """O placar enquanto joga, sem concluir. score: [(nome, vitorias)]; coming: com quantas partidas o placar e conferido de novo."""
    if not games:
        return 'Ainda jogando. O placar aparece com a primeira partida completa.'
    text = 'Por enquanto, em %d %s%s: %s. ' % (games, what, '' if games == 1 else 's', _and(['%s %d' % (name, wins) for name, wins in score]))
    text += 'Com tão poucas, uma ou duas vitórias de diferença são sorte.' if games < EARLY else 'A diferença ainda cabe na sorte.'
    return text + (' O placar é conferido de novo com %d.' % coming if coming else '')


def _coming(plan, count):
    ladder = plan.ladder or P.looks(plan.row.plan['blocks'])
    return next((size for size, _ in ladder if count < size <= plan.blocks), None)


def _so_far(plan, wins, arms):
    """So as mesas que todas as listas ja jogaram: comparar quantidades diferentes enganaria."""
    still = [0] + (plan.undecided() or list(range(1, plan.size)))
    blocks = set.intersection(*(set(wins[arm]) for arm in still))
    return preview([(arms[arm]['name'], sum(wins[arm][block] for block in blocks)) for arm in still], len(blocks), _coming(plan, len(blocks)))


# ---------------------------------------------------------------- Quantidade
def _amount(experiment, plan, games, final):
    wins, verdicts = plan.wins(), plan.verdicts()
    data, steps = experiment.plan, experiment.plan['steps']
    changed = max(steps + [0]) - min(steps + [0])
    by_arm = {}
    for game in games:
        if game.data.get('end') not in ('falha', 'tempo'):
            by_arm.setdefault(game.arm, []).append(game.data)
    rows = []
    for arm, step in enumerate(steps):
        row = rate_row(data['now'] + step, sum(wins[arm].values()), len(wins[arm]))
        found = verdicts.get(arm)
        row.update(step=step, now=step == 0, verdict=found['verdict'] if found else '', versus=_versus(plan, found, changed) if found else None,
                   **_mana_facts(by_arm.get(arm, ())))
        rows.append(row)
    rows.sort(key=lambda row: row['step'])
    better, worse = [row for row in rows if row['verdict'] == 'above'], [row for row in rows if row['verdict'] == 'below']
    what = {'lands': 'terrenos', 'ramp': 'acelerações', 'draw': 'compras', 'removal': 'remoções', 'creatures': 'criaturas', 'heavy': 'cartas caras'}[data['what']]
    open_rows = [row['name'] for row in rows if row['verdict'] != 'below']
    if better:
        top = max(better, key=lambda row: row['versus']['delta'])
        say = 'good', '%s com %s %s o deck ganha mais do que com os %d de agora.' % (
            'Mude a quantidade:', _and([str(row['name']) for row in better]), what, data['now'])
        if len(better) > 1:
            say = 'good', say[1] + ' A maior diferença foi com %d.' % top['name']
    elif not final:
        say = 'wait', _so_far(plan, wins, [{'name': 'com %s' % row['name']} for row in sorted(rows, key=lambda row: row['step'] and steps.index(row['step']))])
    elif worse:
        say = 'good', 'A quantidade de agora está boa: com %s %s o deck ganha menos. %s, a diferença cabe na sorte.' % (
            _and([str(row['name']) for row in worse]), what, 'Entre %d e %d' % (min(open_rows), max(open_rows)) if len(open_rows) > 1 else 'No resto')
    else:
        say = 'flat', 'De %d a %d %s, não dá para dizer que alguma quantidade ganha mais: a diferença cabe na sorte.' % (rows[0]['name'], rows[-1]['name'], what)
    blocks = max((len(wins[arm]) for arm in range(plan.size)), default=0)
    return {'rows': rows, 'say': {'kind': say[0], 'text': say[1]}, 'what': data['what'], 'what_text': what, 'now': data['now'], 'blocks': blocks,
            'blocks_total': plan.blocks, 'lands_kind': data['what'] == 'lands'}


def _mana_facts(rows):
    def at(data, name, turn):
        series = data.get(name) or []
        return series[turn - 1] if len(series) >= turn else None
    early = [value for value in (at(data, 'lands', SCREW_TURN) for data in rows) if value is not None]
    late = [(at(data, 'seen_lands', FLOOD_TURN), at(data, 'seen', FLOOD_TURN)) for data in rows]
    late = [lands / seen for lands, seen in late if seen]
    came = [data.get('cmd') for data in rows if data.get('cmd')]
    return {'screw': pct(sum(value <= SCREW_LANDS for value in early) / len(early)) if len(early) >= 10 else '-',
            'flood': pct(sum(value >= FLOOD_SHARE for value in late) / len(late)) if len(late) >= 10 else '-',
            'cmd': ('%.1f' % (sum(came) / len(came))).replace('.', ',') if len(came) >= 10 else '-'}


# ---------------------------------------------------------------- Dupla
def _pair(experiment, plan, games, final):
    wins, values = plan.wins(), plan.values()
    arms = _arms(experiment, plan, wins)
    found = plan.synergy()
    half = {**found, 'delta': found['delta'] / 2, 'low': found['low'] / 2, 'high': found['high'] / 2}      # a regua desta conta vai ao dobro
    synergy = {**scale(half), 'text': points(found['delta']), 'low_text': points(found['low']), 'high_text': points(found['high'])}
    names = [experiment.plan['cards'][str(card)][0] for card in experiment.plan['pair']]
    alone = []
    for arm, name in ((1, names[0]), (2, names[1]), (3, 'As duas juntas')):
        outcomes = plan.outcomes(arm, wins)
        plus, minus = sum(new and not old for new, old in outcomes), sum(old and not new for new, old in outcomes)
        alone.append({**scale({**P.contrast(plus, minus, len(outcomes), 0.05 / 3), 'verdict': ''}), 'name': name, 'blocks': len(outcomes)})
    if found['verdict'] == 'above':
        say = 'good', 'Elas rendem mais juntas do que separadas: %s pontos além da soma das duas.' % synergy['text']
    elif found['verdict'] == 'below':
        say = 'bad', 'Juntas elas rendem menos do que a soma das duas (%s pontos): uma faz o trabalho da outra, ou disputam a mesma mana.' % synergy['text']
    elif not final:
        say = 'wait', _so_far(plan, wins, arms)
    else:
        say = 'flat', 'Não dá para dizer que uma melhora a outra: a sinergia medida (%s pontos) cabe na sorte.' % synergy['text']
    return {'arms': arms, 'synergy': synergy, 'alone': alone, 'say': {'kind': say[0], 'text': say[1]}, 'names': names, 'blocks': len(values),
            'blocks_total': plan.blocks, 'top': plan.top, 'facts': _card_facts(experiment, plan, games), 'swapped': any(experiment.plan['rest'])}


# ---------------------------------------------------------------- Combinacoes
def _combo(experiment, plan, games, final):
    data = experiment.plan
    state, places = plan.race(), plan.places
    pool = [data['cards'][str(card)] for card in plan.pool]
    wins = Counter()
    count = Counter()
    for game in games:
        if game.arm < FINAL:
            count[game.arm] += 1
            wins[game.arm] += game.result == 'win'
    rows = []
    for index, (name, how, why) in enumerate(pool):
        row = rate_row(name, wins[index], count[index], looks=len(pool))
        row.update(index=index, pk=plan.pool[index], bot=how, why=why, new=index >= places,
                   state='in' if index in state['in'] else 'out' if index in state['out'] else 'open')
        rows.append(row)
    rows.sort(key=lambda row: ({'in': 0, 'open': 1, 'out': 2}[row['state']], -row['rate'], row['index']))
    out = {'rows': rows, 'places': places, 'options': math.comb(len(pool), places), 'screening': state['need'] is not None, 'screened': sum(count.values()),
           'screen_total': data['screen'], 'focus_top': FOCUS_TOP, 'blocks_total': plan.blocks, 'blocks': 0, 'versus': None, 'leave': [], 'enter': [],
           'pairs': _companions(plan, games) if state['need'] is None else []}
    if out['screening']:
        out['say'] = {'kind': 'wait', 'text': 'Triagem: cada carta joga no mesmo lugar, nas mesmas partidas. %d de %d ainda na disputa.' % (len(state['open']), len(pool))}
        return out
    swap = plan.final_swap(sorted(state['in']))
    out['leave'] = [data['cards'][str(plan.base[slot])][0] for slot in swap]
    out['enter'] = [data['cards'][str(card)][0] for card in swap.values()]
    if not swap:
        out['say'] = {'kind': 'flat', 'text': 'Fique com as que já estão: nenhuma candidata se mostrou melhor na triagem.'}
        return out
    found = plan.verdicts()[1]
    out['versus'] = _versus(plan, found, len(swap))
    out['blocks'] = found['blocks']
    text = 'sai %s, entra %s' % (_and(out['leave']), _and(out['enter']))
    if found['verdict'] == 'above':
        say = 'good', 'Troque: %s. A nova combinação ganhou da lista de agora em partidas novas (%s pontos quando aparece).' % (text, out['versus']['text'])
    elif found['verdict'] == 'below':
        say = 'bad', 'A combinação que venceu a triagem (%s) perdeu na confirmação. Fique com a lista de agora.' % text
    elif not final:
        say = 'wait', 'A triagem escolheu: %s. Agora a confirmação, em partidas novas. %s' % (text, _so_far(plan, plan.wins(), [{'name': 'a lista de agora'}, {'name': 'a nova'}]))
    else:
        say = 'flat', 'A melhor da triagem foi: %s. Na confirmação, a diferença (%s pontos) cabe na sorte: dá para usar por gosto, não por certeza.' % (text, out['versus']['text'])
    out['say'] = {'kind': say[0], 'text': say[1]}
    return out


def _companions(plan, games, least=14):
    """Duplas do pool que, quando vieram juntas, ganharam acima do que cada uma ganha. So pista: ninguem conclui daqui."""
    rows = [(game.result == 'win', {index for index, card in enumerate(plan.pool) if str(card) in (game.data.get('cards') or {})})
            for game in games if game.arm < FINAL and game.data.get('end') not in ('falha', 'tempo')]
    if not rows:
        return []
    total = sum(won for won, _ in rows) / len(rows)
    single = {}
    for index in range(len(plan.pool)):
        mine = [won for won, here in rows if index in here]
        single[index] = sum(mine) / len(mine) if mine else total
    out = []
    for one, two in itertools.combinations(range(len(plan.pool)), 2):
        mine = [won for won, here in rows if one in here and two in here]
        if len(mine) >= least:
            rate = sum(mine) / len(mine)
            extra = rate - (single[one] + single[two] - total)
            if extra > 2 * math.sqrt(0.25 / len(mine)):             # menos que isto e o balanco normal da sorte
                names = plan.row.plan['cards']
                out.append({'one': names[str(plan.pool[one])][0], 'two': names[str(plan.pool[two])][0], 'pks': [plan.pool[one], plan.pool[two]],
                            'games': len(mine), 'rate_text': pct(rate), 'extra': extra, 'extra_text': points(extra), 'in': [one, two]})
    out.sort(key=lambda row: -row['extra'])
    return out[:3]


# ---------------------------------------------------------------- Todos contra todos
def _matrix(experiment, plan, games, final):
    decks = experiment.lists['decks']
    size, marks = len(decks), plan.marks() if plan.ruled else None
    strict = 0.05 / (marks[0]['alpha'] * size) if marks else 1         # o rigor da ultima conferida
    rounds = Counter(game.arm for game in games)
    wins, count = Counter(), Counter()
    for game in games:
        if game.result == 'none':
            continue
        one, two = plan.pairs[game.arm]
        winner, loser = (one, two) if game.result == 'win' else (two, one)
        wins[winner, loser] += 1
        count[one, two] += 1
        count[two, one] += 1
    rows = []
    for one in range(size):
        cells = []
        for two in range(size):
            if one == two:
                cells.append(None)
                continue
            total, mine = count[one, two], wins[one, two]
            low, high = N.interval(mine, total, looks=len(plan.pairs) * strict)
            cells.append({'wins': mine, 'games': total, 'rate': mine / total if total else None, 'rate_text': pct(mine / total) if total else '',
                          'verdict': N.verdict(low, high, 0.5) if final else '', 'foe': decks[two]['name'],
                          'heat': css((mine / total) * 0.5) if total else '0'})
        mine, total = sum(wins[one, two] for two in range(size)), sum(count[one, two] for two in range(size))
        row = rate_row(decks[one]['name'], mine, total, looks=size * strict)
        row.update(cells=cells, owner=decks[one]['owner'], weak=trust(decks[one]['bot']) == 'low', index=one,
                   verdict='' if not final else marks[one]['verdict'] if marks else N.verdict(*N.interval(mine, total, looks=size), 0.5))
        rows.append(row)
    ranked = sorted(rows, key=lambda row: (-row['rate'], row['name']))
    strong, weak = [row['name'] for row in ranked if row['verdict'] == 'above'], [row['name'] for row in ranked if row['verdict'] == 'below']
    if not final:
        say = 'wait', 'Ainda jogando. A tabela enche aos poucos, uma partida de cada dupla por vez.' + (
            ' Por enquanto, %s na frente, com %d de %d.' % (ranked[0]['name'], ranked[0]['wins'], ranked[0]['games']) if ranked[0]['wins'] else '')
    elif strong:
        say = 'good', '%s %s acima do grupo.' % (_and(strong), 'ficaram' if len(strong) > 1 else 'ficou') + (' %s %s abaixo.' % (
            _and(weak), 'ficaram' if len(weak) > 1 else 'ficou') if weak else '')
    elif weak:
        say = 'bad', '%s %s abaixo do grupo; entre os outros, a diferença cabe na sorte.' % (_and(weak), 'ficaram' if len(weak) > 1 else 'ficou')
    else:
        say = 'flat', 'Não dá para separar os decks: nenhum ganhou ou perdeu mais do que a sorte explica.'
    return {'ranked': ranked, 'heads': [deck['name'] for deck in decks], 'table': rows, 'say': {'kind': say[0], 'text': say[1]}, 'each': max(rounds.values(), default=0) if final else experiment.games_total // len(plan.pairs),
            'pairs': len(plan.pairs), 'weak_foes': [deck['name'] for deck in decks if trust(deck['bot']) == 'low']}


# ---------------------------------------------------------------- Mesao das versoes
def _versions(experiment, plan, games, final):
    """Quem ganhou mais sentando na mesma mesa. Cada lista contra a primeira: das partidas que uma das duas
    venceu, em quantas foi a outra? Meio a meio e empate."""
    names, size = experiment.plan['names'], plan.count
    known = experiment.plan.get('rounds') or []
    wins, turns, decided = Counter(), {}, 0
    for game in games:
        winner = 0 if game.result == 'win' else game.data.get('by')
        if winner is None or game.data.get('end') in ('falha', 'tempo'):
            continue
        decided += 1
        wins[winner] += 1
        turns.setdefault(winner, []).append(game.data.get('turn') or 0)
    marks = plan.marks() if plan.ruled else None
    strict = 0.05 / (marks[0]['alpha'] * (size - 1)) if marks else 1         # o rigor da ultima conferida
    rows = []
    for number, name in enumerate(names):
        row = rate_row(name, wins[number], decided, looks=size * strict)
        low, high = N.interval(wins[number], wins[number] + wins[0], looks=size - 1) if number else (0.0, 1.0)
        row.update(index=number, deck=known[number] if number < len(known) else None, turn=round(sum(turns[number]) / len(turns[number]), 1) if turns.get(number) else None,
                   verdict=(marks[number - 1]['verdict'] if marks else N.verdict(low, high, 0.5)) if number and wins[number] + wins[0] else '',
                   weak=trust(experiment.lists['versions'][number]['bot']) == 'low')
        rows.append(row)
    ranked = sorted(rows, key=lambda row: (-row['wins'], row['index']))
    better, worse = [row['name'] for row in rows if row['verdict'] == 'above'], [row['name'] for row in rows if row['verdict'] == 'below']
    first = 'a lista de agora' if names[0] == 'Lista de agora' else names[0]
    stop = final and plan.stops() and len(games) < experiment.games_total
    if not final:
        say = 'wait', preview([(row['name'], row['wins']) for row in ranked], decided, marks[0]['next'] if marks else None)
    elif better:
        say = 'good', '%s %s mais do que %s, e a diferença passa da sorte.' % (_and(better), 'ganharam' if len(better) > 1 else 'ganhou', first)
    elif len(worse) == size - 1 and worse:
        say = 'bad', 'Fique com %s: %s, e a diferença passa da sorte.' % (first, 'a outra ganhou menos' if size == 2 else 'todas as outras ganharam menos')
    else:
        tied = len(ranked) > 1 and ranked[0]['wins'] == ranked[1]['wins']
        say = 'flat', ('Não dá para separar: %s. ' % ('houve empate no topo' if tied else '%s ficou na frente, mas por pouco' % ranked[0]['name'])) + (
            'Jogue as que faltam para ter mais certeza.' if stop else 'Dobre as partidas para ter mais certeza.')
    return {'arms': rows, 'ranked': ranked, 'decided': decided, 'fair': pct(1 / size), 'fair_css': css(1 / size), 'none': len(games) - decided,
            'say': {'kind': say[0], 'text': say[1]}, 'blocks': decided, 'weak_foes': []}


# ---------------------------------------------------------------- partidas para rever
def stories(experiment, games):
    """Partidas guardadas para rever. Nas comparacoes, so os blocos em que as listas terminaram diferente."""
    kept = [game for game in games if game.story]
    if experiment.kind == 'matrix':
        plan, decks = plan_for(experiment), experiment.lists['decks']
        return [{'number': game.number, 'turn': game.data.get('turn'), 'text': '%s contra %s' % tuple(decks[side]['name'] for side in plan.pairs[game.arm]),
                 'result': '%s venceu' % decks[plan.pairs[game.arm][0 if game.result == 'win' else 1]]['name'] if game.result != 'none' else 'sem vencedor'}
                for game in kept]
    if experiment.kind == 'versions':
        names = experiment.plan['names']
        return [{'number': game.number, 'turn': game.data.get('turn'), 'text': 'Mesão com %d listas' % len(names),
                 'result': '%s venceu' % names[0 if game.result == 'win' else game.data['by']] if game.result == 'win' or game.data.get('by') is not None
                 else 'sem vencedor'} for game in kept]
    blocks = {}
    for game in kept:
        blocks.setdefault(game.block, []).append(game)
    names = arm_names(experiment)
    foes = experiment.lists['opponents']
    out = []
    for mine in blocks.values():
        if len({game.result == 'win' for game in mine}) < 2:
            continue
        mine.sort(key=lambda game: game.arm)
        won = [names[game.arm] for game in mine if game.result == 'win']
        lost = [names[game.arm] for game in mine if game.result != 'win']
        out.append({'number': mine[0].number, 'text': 'Contra %s' % _and([foes[index]['name'] for index in mine[0].data.get('foes', ())] or ['?']),
                    'result': 'Venceu com: %s. Não venceu com: %s.' % (_and(won), _and(lost))})
    return out


def arm_names(experiment):
    if experiment.kind == 'combo':
        return {FINAL: 'Lista de agora', FINAL + 1: 'Nova combinação'}
    what = {'lands': 'terrenos'}.get(experiment.plan.get('what'), '')
    return {number: (arm['name'] + ' ' + what).strip() for number, arm in enumerate(experiment.plan.get('arms', ()))}
