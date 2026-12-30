"""LABORATORIO: transforma as partidas gravadas no que a pagina mostra.

Duas regras valem em todo canto: numero sempre com a quantidade de partidas ao lado, e frase de
conclusao so quando a faixa de incerteza permite E o teste terminou (olhar no meio e parar quando
o numero agrada tambem e um jeito de enxergar o que nao existe).
"""
from collections import Counter

from cards.models import Card

from . import comparar
from . import numbers as N
from . import parada, pares
from .lists import changes, trust
from .models import Experiment, ExperimentGame, Job
from .planos import SEATS, plan_for

EARLY = 15              # com menos partidas decididas que isto, a pagina so diz que e cedo
SCREW_TURN, SCREW_LANDS = 4, 2
FLOOD_TURN, FLOOD_SHARE = 8, 0.6
HOW = {'combate': 'Dano de combate', 'comandante': '21 de dano do comandante', 'dano': 'Dano de mágicas e habilidades',
       'veneno': 'Veneno', 'biblioteca': 'Ficou sem cartas para comprar'}
_cache = {}


def pct(value):
    return '%d%%' % round(value * 100)


def css(value):
    return '%.1f' % (value * 100)


def number(value):
    """7.0 -> '7', 7.5 -> '7,5'"""
    return ('%.1f' % value).rstrip('0').rstrip('.').replace('.', ',')


def band(wins, games, looks=1):
    low, high = N.interval(wins, games, looks)
    return {'wins': wins, 'games': games, 'low': low, 'high': high, 'rate': wins / games if games else None,
            'rate_text': pct(wins / games) if games else '', 'low_text': pct(low), 'high_text': pct(high),
            'left': css(low), 'width': css(high - low), 'dot': css(wins / games) if games else '0'}


def columns(counter, first, last):
    """Colunas de um histograma, com o topo em 100% da altura."""
    top = max(counter.values(), default=0)
    return [{'label': str(key), 'count': counter.get(key, 0), 'height': css(counter.get(key, 0) / top) if top else '0',
             'peak': bool(top) and counter.get(key, 0) == top} for key in range(first, last + 1)]


def build(experiment):
    """Tudo o que a pagina mostra. Guardado por (experiencia, partidas, situacao): so muda quando muda."""
    count = experiment.games.count()
    key = (experiment.pk, count, experiment.status, experiment.games_total, bool(experiment.plan.get('all')))
    if key in _cache:
        return _cache[key]
    made = _build(experiment) if experiment.kind == Experiment.MATCH else comparar.build(experiment)
    if len(_cache) > 24:
        _cache.clear()
    _cache[key] = made
    return made


def _build(experiment):
    games = list(experiment.games.all())
    decided = [game for game in games if game.result != ExperimentGame.NONE]
    wins = [game for game in decided if game.result == ExperimentGame.WIN]
    losses = [game for game in decided if game.result == ExperimentGame.LOSS]
    final = experiment.status == Experiment.DONE
    duel = experiment.mode == Experiment.DUEL
    base = 1 / SEATS[experiment.mode]
    entry = experiment.lists['deck']
    # A cada "mais partidas" a conclusao usa o degrau ja reservado para ela (pares.LADDER); o primeiro e o de sempre
    share = [alpha for _, alpha in pares.LADDER[2:]][experiment.plan.get('extended', 0)] / 0.05
    plan = plan_for(experiment, comparar.outcome_rows(games))
    mark = plan.marks()[0] if plan.ruled else None
    if mark:                    # a regra que para sozinha: o rigor e o da ultima conferida (parada.py)
        share = mark['alpha'] / 0.05
    overall = band(len(wins), len(decided), 1 / share)
    overall['early'] = len(decided) < EARLY
    overall['verdict'] = mark['verdict'] if mark else N.verdict(overall['low'], overall['high'], base) if final and len(decided) >= EARLY else ''
    ids = {int(pk) for game in games for pk in game.data.get('cards', ())}
    cards = {card.pk: card for card in Card.objects.filter(pk__in=ids).only('id', 'name', 'type_line', 'image_small', 'image_normal')}
    bots = [entry['bot']] + [foe['bot'] for foe in experiment.lists['opponents']]
    weak_foes = [foe['name'] for foe in experiment.lists['opponents'] if trust(foe['bot']) == 'low']
    out = {
        'played': len(games), 'decided': len(decided), 'undecided': len(games) - len(decided), 'final': final, 'duel': duel,
        'base': base, 'base_text': pct(base), 'base_css': css(base), 'overall': overall,
        'early': len(decided) < EARLY, 'early_limit': EARLY,
        'many_undecided': len(games) >= 10 and (len(games) - len(decided)) / len(games) > 0.2,
        'stop': stopped(experiment, plan, games), 'next': mark['next'] if mark and not final else None, 'ruled': bool(mark),
        'foes': _foes(experiment, decided, base, final and len(decided) >= EARLY, share),
        'turns': _turns(wins, losses), 'how': _how(experiment, wins, losses),
        'opening': _opening(games), 'mana': _mana(games), 'commander': _commander(games),
        'cards': _cards(decided, cards, entry['bot'], final), 'stuck': _stuck(games, cards, entry['bot'], final),
        'bot': dict(entry['bot'], trust=trust(entry['bot']), full_css=css(entry['bot']['full'] / max(1, entry['bot']['total'])),
                    part_css=css(entry['bot']['part'] / max(1, entry['bot']['total']))),
        'weak_foes': weak_foes, 'trusted': all(trust(bot) == 'ok' for bot in bots),
        'kind': 'match', 'stories': _stories(experiment, games),
        'failed': sum(1 for game in games if game.data.get('end') in ('falha', 'tempo')),
    }
    return out


def stopped(experiment, plan, games):
    """Parou sozinho antes do maximo? {'why': 'certo'|'longe', 'done', 'total', 'saved', 'time'} ou None."""
    if experiment.status != Experiment.DONE or plan.whole or not plan.ruled and not plan.compares:
        return None
    if plan_for(experiment, comparar.outcome_rows(games), whole=True).next() is None:
        return None
    marks, done = plan.marks(), len(games)
    saved = max(0, experiment.games_total - done)
    timed = sum(game.seconds for game in games) / done if done else 0
    return {'why': 'certo' if any(mark['verdict'] for mark in marks) else 'longe', 'done': done, 'total': experiment.games_total, 'saved': saved,
            'time': spell(saved * timed / 60) if saved * timed >= 120 else ''}


def _stories(experiment, games):
    """As partidas guardadas para rever, das mais curtas para as mais longas em cada lado."""
    foes = experiment.lists['opponents']
    kept = sorted((game for game in games if game.story), key=lambda game: (game.result != ExperimentGame.WIN, game.data.get('turn') or 0))
    return [{'number': game.number, 'text': 'Contra ' + ', '.join(foes[index]['name'] for index in game.data.get('foes', ())),
             'result': '%s no turno %s' % (game.get_result_display(), game.data.get('turn'))} for game in kept]


def _foes(experiment, decided, base, final, share=1):
    foes = experiment.lists['opponents']
    rows = []
    for index, foe in enumerate(foes):
        met = [game for game in decided if index in game.data.get('foes', ())]
        row = band(sum(1 for game in met if game.result == ExperimentGame.WIN), len(met), looks=len(foes) / min(1, share))
        row.update(name=foe['name'], owner=foe['owner'], commander=foe['commander_name'], weak=trust(foe['bot']) == 'low',
                   verdict=N.verdict(row['low'], row['high'], base) if final else '')
        rows.append(row)
    return rows


def _turns(wins, losses):
    won = Counter(max(1, game.data.get('turn') or 1) for game in wins)
    lost = Counter(max(1, game.data.get('turn') or 1) for game in losses)
    if not won and not lost:
        return None
    keys = list(won) + list(lost)
    first, last = min(keys), max(keys)
    if last - first < 5:
        last = first + 5
    parts = []
    for title, counter, kind in (('Quando ganha', won, 'win'), ('Quando perde', lost, 'loss')):
        middle = N.median(list(counter.elements()))
        parts.append({'title': title, 'kind': kind, 'games': sum(counter.values()), 'columns': columns(counter, first, last),
                      'median': number(middle) if middle is not None else ''})
    return parts


def _how(experiment, wins, losses):
    """Como o deck derrubou os adversarios nas vitorias, e como ele caiu nas derrotas."""
    def rows(counter):
        total = sum(counter.values())
        return [{'name': HOW.get(key, key), 'count': count, 'width': css(count / total)} for key, count in counter.most_common()]
    won = Counter(cause for game in wins for cause in game.data.get('fell', {}).values())
    lost = Counter(game.data['how'] for game in losses if game.data.get('how'))
    return {'won': rows(won), 'lost': rows(lost)} if won or lost else None


def _opening(games):
    kept = [game.data for game in games if game.data.get('hand_size')]
    if not kept:
        return None
    lands = Counter(min(7, data['hand']) for data in kept)
    again = sum(1 for data in kept if data.get('mull'))
    return {'games': len(kept), 'columns': columns(lands, 0, 7), 'mulligan': band(again, len(kept)),
            'mean': number(sum(data['hand'] for data in kept) / len(kept))}


def _mana(games):
    def at(data, name, turn):
        series = data.get(name) or []
        return series[turn - 1] if len(series) >= turn else None
    early = [at(game.data, 'lands', SCREW_TURN) for game in games]
    early = [value for value in early if value is not None]
    late = [(at(game.data, 'seen_lands', FLOOD_TURN), at(game.data, 'seen', FLOOD_TURN)) for game in games]
    late = [lands / seen for lands, seen in late if seen]
    if not early:
        return None
    return {'screw': band(sum(1 for value in early if value <= SCREW_LANDS), len(early)), 'screw_turn': SCREW_TURN,
            'screw_lands': SCREW_LANDS, 'flood': band(sum(1 for value in late if value >= FLOOD_SHARE), len(late)) if late else None,
            'flood_turn': FLOOD_TURN, 'flood_share': pct(FLOOD_SHARE), 'mean': number(sum(early) / len(early))}


def _commander(games):
    reached = [game.data.get('cmd') for game in games if game.data.get('turn')]
    came = [turn for turn in reached if turn]
    if not reached:
        return None
    middle = N.median(came)
    return {'came': band(len(came), len(reached)), 'median': number(middle) if middle is not None else ''}


def _by_name(game, cards):
    """{nome: [veio, jogada, presa]} de uma partida (impressoes diferentes da mesma carta contam juntas)."""
    out = {}
    for pk, row in game.data.get('cards', {}).items():
        card = cards.get(int(pk))
        if card is not None:
            total = out.setdefault(card.name, [0, 0, 0])
            for place in range(3):
                total[place] += row[place]
    return out


def _cards(decided, cards, bot, final):
    # Terreno fica de fora: tem quadro proprio, e cada pergunta a mais diminui o que da para concluir das outras
    skip = {name for name, _ in bot['cannot']} | {card.name for card in cards.values() if 'Land' in (card.type_line or '')}
    partly = set(bot['partly'])
    image = {card.name: card.image_normal or card.image_small or '' for card in cards.values()}
    ids = {card.name: card.pk for card in cards.values()}
    rows, few = N.card_effects([{
        'won': game.result == ExperimentGame.WIN,
        'seen': set(_by_name(game, cards)) - skip,
        'depth': sum(row[0] for row in game.data.get('cards', {}).values()),
    } for game in decided])
    for row in rows:
        (won_with, with_), (won_without, without) = row['with'], row['without']
        a, b = won_with / with_, won_without / without
        row.update(name=row['card'], pk=ids.get(row['card']), image=image.get(row['card'], ''), partly=row['card'] in partly, drawn=with_, missed=without,
                   with_text=pct(a), without_text=pct(b), with_css=css(a), without_css=css(b), gap=a - b,
                   left=css(min(a, b)), width=css(abs(a - b)), verdict=row['verdict'] if final else '')
    rows.sort(key=lambda row: (-row['gap'], row['name']))
    return {'rows': rows, 'few': few, 'helped': [row for row in rows if row['verdict'] == 'above'],
            'hurt': [row for row in rows if row['verdict'] == 'below'], 'min': N.MIN_WITH}


STUCK_MIN = 5


def _stuck(games, cards, bot, final):
    """Cartas que chegaram a mao com tempo de jogar e nunca sairam dela."""
    unplayed = {name for name, _ in bot['cannot']}
    lands = {card.name for card in cards.values() if 'Land' in (card.type_line or '')}
    chance, held = Counter(), Counter()
    for game in games:
        for name, (_, played, stuck) in _by_name(game, cards).items():
            if name not in unplayed and name not in lands:
                chance[name] += played + stuck
                held[name] += stuck
    usual = sum(held.values()) / sum(chance.values()) if sum(chance.values()) else 0
    known = [name for name in chance if chance[name] >= STUCK_MIN]
    rows, ids = [], {card.name: card.pk for card in cards.values()}
    for name in known:
        row = band(held[name], chance[name], looks=len(known))
        row.update(name=name, pk=ids.get(name), verdict='above' if final and row['low'] > usual else '')
        if held[name]:
            rows.append(row)
    rows.sort(key=lambda row: (not row['verdict'], -row['rate'], -row['games'], row['name']))
    return {'rows': rows[:8], 'usual_text': pct(usual), 'usual_css': css(usual), 'known': len(known), 'min': STUCK_MIN}


def headline(experiment):
    """{'kind', 'text', 'side'} do teste terminado, para as listas."""
    made = build(experiment)
    if experiment.kind != Experiment.MATCH:
        return made['say']
    overall = made['overall']
    if not overall['games']:
        return {'kind': 'flat', 'text': 'Nenhuma partida teve vencedor.'}
    if overall['early']:
        return {'kind': 'flat', 'text': '%d de %d, pouco para concluir' % (overall['wins'], overall['games'])}
    return {'kind': {'above': 'good', 'below': 'bad'}.get(overall['verdict'], 'flat'),
            'text': '%s de vitórias (entre %s e %s)' % (overall['rate_text'], overall['low_text'], overall['high_text'])}


def compare(before, after):
    """Duas versoes contra os mesmos adversarios. Conclusao so com as duas terminadas."""
    a, b = build(before), build(after)
    delta, low, high = N.difference(a['overall']['wins'], a['decided'], b['overall']['wins'], b['decided'])
    both = before.status == Experiment.DONE and after.status == Experiment.DONE
    came, left = changes(before.lists['deck'], after.lists['deck'])

    def points(value):
        return ('+' if value > 0 else '−' if value < 0 else '') + str(abs(round(value * 100)))
    return {'before': before, 'a': a, 'b': b, 'came': came, 'left': left, 'same': not came and not left, 'ready': both,
            'delta': points(delta), 'low': points(low), 'high': points(high), 'known': bool(a['decided'] and b['decided']),
            'left_css': css((low + 1) / 2), 'width_css': css((high - low) / 2), 'dot_css': css((delta + 1) / 2),
            'verdict': N.verdict(low, high, 0) if both else ''}


# Segundos por partida quando ainda nao ha medida deste servidor: a produzida no computador de desenvolvimento, vezes tres
PACE = {'duel': 18, 'trio': 40, 'table': 60}


def pace():
    """{'duel-bom': segundos por partida} nas ultimas simulacoes; so entra o que ja tem 5 medidas."""
    out = {}
    recent = ExperimentGame.objects.filter(seconds__gt=0).order_by('-id').values_list('experiment__mode', 'experiment__level', 'seconds')[:600]
    for mode, level, seconds in recent:
        mine = out.setdefault('%s-%s' % (mode, level), [])
        if len(mine) < 40:
            mine.append(seconds)
    return {key: round(sum(times) / len(times), 1) for key, times in out.items() if len(times) >= 5}


def spell(minutes):
    """Tempo por extenso, sem precisao que nao existe."""
    if minutes < 1:
        return 'menos de 1 minuto'
    if minutes < 90:
        return 'cerca de %d min' % round(minutes)
    return 'cerca de %s h' % number(round(minutes / 30) / 2)


def progress(experiment):
    """Andamento: barra, tempo que falta e recado da fila."""
    from . import jobs
    ruled, every = experiment.plan.get('rule') == parada.RULE, bool(experiment.plan.get('all'))
    done = experiment.games.count()
    total = max(experiment.games_total, done if experiment.is_open else 0)
    out = {'most': not every and (ruled or experiment.kind not in ('match', 'matrix', 'versions')),
           'stoppable': experiment.is_open and ruled and not every and not experiment.plan.get('extended'), 'done': done, 'total': total, 'width': css(min(1, done / total)), 'eta': '', 'waiting': '', 'idle': False}
    if not experiment.is_open:
        return out
    if not jobs.worker_alive():
        out.update(idle=True, waiting='O computador que joga as partidas está parado agora. O teste está guardado na fila e começa '
                                      'sozinho quando ele voltar.')
        return out
    job = experiment.job
    others = Job.objects.filter(status__in=Job.OPEN).exclude(owner=experiment.owner)
    if done == 0 and job is not None and job.status == Job.QUEUED:
        own = Job.objects.filter(status__in=Job.OPEN, owner=experiment.owner, created_at__lt=job.created_at).count()
        if own:
            out['waiting'] = 'Na fila: começa depois dos seus testes que já estão rodando.'
        elif others.exists():
            out['waiting'] = 'Na fila: há outro trabalho na frente. A vez passa de um para o outro a cada partida.'
    times = list(experiment.games.filter(seconds__gt=0).values_list('seconds', flat=True))
    if len(times) >= 3:
        turns = 1 + others.order_by().values('owner').distinct().count()
        # Partida copiada (nada mudaria) sai de graca: conta no tempo medio
        out['eta'] = spell(max(0, total - done) * (sum(times) / done) * turns / 60)
    return out


def queue():
    """A fila agora, na ordem em que as pessoas sao atendidas: quem, o que, quanto falta."""
    rows = []
    busy = Job.objects.filter(status__in=Job.OPEN).exclude(kind='experiment').count()
    for experiment in Experiment.objects.filter(status__in=(Experiment.QUEUED, Experiment.RUNNING)).select_related('owner', 'job').defer(
            'lists').order_by('created_at')[:20]:
        rows.append({'x': experiment, 'p': progress(experiment)})
    return {'rows': rows, 'tournament': busy}
