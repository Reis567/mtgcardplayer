"""LABORATORIO: o que as partidas simuladas ja mostraram sobre um deck, para as outras paginas (contrato 3 da rodada 6).

    from laboratorio.evidence import for_deck
    dados = for_deck(deck)          # nunca levanta erro por falta de teste: volta com games = 0

    games, decided, wins   partidas jogadas, as que tiveram vencedor e as que este deck venceu
    expected               vitorias que um deck igual aos outros teria (metade no 1x1, um terco na mesa de tres, um quarto na de quatro)
    low, high              faixa de 95% da chance real de vitoria (0 a 1), das partidas com vencedor
    tests, last_at         quantos testes entraram na conta e quando foi o ultimo
    enough                 ha partidas suficientes para dizer algo? (False: mostre so "ainda e cedo")
    current                {games, decided, wins, low, high} so com a lista EXATA de agora
    trust                  'ok' | 'fair' | 'low' | '': o quanto o bot entende deste deck (lists.trust), no teste mais novo
    cards                  {nome da carta: {
        seen, wins         partidas com vencedor em que ela veio, e quantas delas o deck venceu
        missed, wins_missed   idem, partidas em que ela estava no deck e nao veio
        played, stuck      vezes que saiu da mao, e vezes que ficou presa por tres turnos ou mais
        bot                'full' | 'part' | 'none': como o bot joga esta carta ('none' = o numero dela nao vale)
        verdict            'above' (ajudou), 'below' (atrapalhou) ou '' (cabe na sorte), ja corrigido para muitas cartas
        p                  a chance corrigida de ser so sorte (1.0 quando nao houve amostra)
    }}

So os Confrontos entram aqui (as outras experiencias jogam listas trocadas). So entram cartas que estao na lista de agora, e so partidas em que elas estavam no deck. Os numeros sao de
bots jogando: servem de pista, nunca de prova sobre a mesa de verdade. Comparar `wins/seen` com `wins_missed/missed`
a olho engana (partida longa mostra mais cartas); quem ja fez a conta certa e o `verdict`.
"""
import logging

from . import numbers as N
from .lists import trust
from .models import Experiment, ExperimentGame, Lembranca
from .planos import SEATS

log = logging.getLogger(__name__)
PARTY = 20              # partidas em que a carta veio, para a historia dizer algo dela
ENOUGH = 15            # partidas com vencedor
TRIED = 30             # mesas jogadas com as duas listas para uma troca contar como testada
HISTORY = 1200         # partidas de todas as versoes do deck
MOST_GAMES = 600       # as mais novas: o bastante para a conta, sem pesar na pagina


def empty():
    return {'games': 0, 'decided': 0, 'wins': 0, 'expected': 0.0, 'low': 0.0, 'high': 1.0, 'tests': 0, 'last_at': None,
            'enough': False, 'current': _tally([]), 'trust': '', 'cards': {}}


def _tally(results):
    decided = [result for result in results if result != ExperimentGame.NONE]
    wins = decided.count(ExperimentGame.WIN)
    low, high = N.interval(wins, len(decided))
    return {'games': len(results), 'decided': len(decided), 'wins': wins, 'low': low, 'high': high}


def _signature(commander, partner, cards):
    amount = {}
    for pk, quantity in cards:
        amount[pk] = amount.get(pk, 0) + quantity
    return (commander, partner, frozenset(amount.items()))


def for_deck(deck):
    from cards.models import Card
    tests = {test.pk: test for test in Experiment.objects.filter(deck=deck, kind=Experiment.MATCH).order_by('-created_at')[:30]}
    if not tests:
        return empty()
    games = list(ExperimentGame.objects.filter(experiment__in=tests).order_by('-experiment__created_at', '-number').values_list(
        'experiment_id', 'result', 'data')[:MOST_GAMES])
    if not games:
        return empty()
    now = list(deck.cards.values_list('card_id', 'quantity'))
    mine = _signature(deck.commander_id, deck.partner_commander_id, now)
    lists = {pk: test.lists['deck'] for pk, test in tests.items()}
    same = {pk for pk, entry in lists.items() if _signature(entry['commander'], entry['partner'], entry['cards']) == mine}
    ids = {card for card, _ in now} | {card for entry in lists.values() for card, _ in entry['cards']}
    names = dict(Card.objects.filter(pk__in=ids).values_list('pk', 'name'))
    wanted = {names[card] for card, _ in now if card in names}
    inside = {pk: {names[card] for card, _ in entry['cards'] if card in names} for pk, entry in lists.items()}

    out = {**empty(), **_tally([result for _, result, _ in games])}
    used = [pk for pk in tests if any(pk == game[0] for game in games)]
    newest = tests[used[0]]
    base = {pk: 1 / SEATS[test.mode] for pk, test in tests.items()}
    cards = {}
    rows = []                      # partidas com vencedor, para a conta de cada carta
    for pk, result, data in games:
        met = {}
        for card, (came, played, stuck) in (data.get('cards') or {}).items():
            name = names.get(int(card))
            if name in wanted:
                fact = cards.setdefault(name, _fact())
                fact['played'] += played
                fact['stuck'] += stuck
                met[name] = met.get(name, 0) + came
        if result == ExperimentGame.NONE:
            continue
        won = result == ExperimentGame.WIN
        rows.append({'won': won, 'seen': set(met), 'inside': inside[pk], 'depth': sum(row[0] for row in (data.get('cards') or {}).values())})
        for name in inside[pk] & wanted:
            fact = cards.setdefault(name, _fact())
            fact['seen' if name in met else 'missed'] += 1
            fact['wins' if name in met else 'wins_missed'] += won
    bot = newest.lists['deck']['bot']
    cannot, partly = {name for name, _ in bot['cannot']}, set(bot['partly'])
    for name, fact in cards.items():
        fact['bot'] = 'none' if name in cannot else 'part' if name in partly else 'full'
    # A conta das cartas so junta partidas em que TODAS estas cartas estavam no deck: a carta que faltou no deck nao "deixou de vir"
    common = [row for row in rows if wanted <= row['inside']]
    lands = set(Card.objects.filter(pk__in=ids, type_line__contains='Land').values_list('name', flat=True))
    effects, _ = N.card_effects([{**row, 'seen': row['seen'] - lands - cannot} for row in common])
    for row in effects:
        if len(common) >= ENOUGH:
            cards[row['card']].update(verdict=row['verdict'], p=row['p'])
    out.update(tests=len(used), last_at=newest.created_at, enough=out['decided'] >= ENOUGH, trust=trust(bot), cards=cards,
               current=_tally([result for pk, result, _ in games if pk in same]),
               expected=sum(base[pk] for pk, result, _ in games if result != ExperimentGame.NONE))
    return out


def _fact():
    return {'seen': 0, 'wins': 0, 'missed': 0, 'wins_missed': 0, 'played': 0, 'stuck': 0, 'bot': 'full', 'verdict': '', 'p': 1.0}


def lineage(deck, most=40):
    """Os testes do mesmo dono com o mesmo comandante: o deck, as copias dele e as que ja foram apagadas."""
    if deck.commander is None:
        return []
    tests = Experiment.objects.filter(owner=deck.owner_id, kind__in=(Experiment.MATCH, Experiment.SWAP, 'versions')).order_by('-created_at')[:most * 2]
    return [test for test in tests if test.lists['deck'].get('commander_name') == deck.commander.name][:most]


def history(deck):
    """O que as partidas de TODAS as versoes do deck mostraram de cada carta, esteja ela na lista de agora ou nao.

    {'games', 'played': parte das magicas que sai da mao, 'cards': {nome: {'came', 'wins', 'expected', 'played', 'stuck', 'edge', 'sign'}}}
    came: partidas em que veio. expected: vitorias que as MESMAS listas teriam sem olhar a carta. played, stuck: parte das copias que saiu da
    mao e que ficou presa. edge: ganho por partida, ja descontado o ganho medio das cartas (partida longa mostra mais cartas e quem vence jogou
    mais). sign: 'parada' (quase nunca sai da mao), 'boa' ou 'ruim' (longe da media por mais de dois desvios) ou ''. E pista, nao prova.
    """
    from cards.models import Card
    tests = lineage(deck)
    rows = list(ExperimentGame.objects.filter(experiment__in=[test.pk for test in tests]).exclude(result=ExperimentGame.NONE).order_by('-id').values_list(
        'experiment_id', 'arm', 'result', 'data')[:HISTORY]) if tests else []
    rows = [(test, arm, result == ExperimentGame.WIN, data['cards']) for test, arm, result, data in rows if data.get('cards')]
    total, facts = {}, {}
    for test, arm, won, _ in rows:
        count = total.setdefault((test, arm), [0, 0])
        count[0] += 1
        count[1] += won
    for test, arm, won, cards in rows:
        base = total[test, arm][1] / total[test, arm][0]
        for pk, (copies, played, stuck) in cards.items():
            fact = facts.setdefault(int(pk), [0, 0, 0.0, 0.0, 0, 0, 0])
            for place, amount in enumerate((1, won, base, base * (1 - base), copies, played, stuck)):
                fact[place] += amount
    known = {card.pk: card for card in Card.objects.filter(pk__in=facts).only('pk', 'name', 'type_line')}
    facts = {pk: fact for pk, fact in facts.items() if pk in known and 'Land' not in (known[pk].type_line or '').split(' // ')[0] and fact[4]}
    if not facts:
        return {'games': len(rows), 'played': 0.0, 'cards': {}}
    merged = {}
    for pk, fact in facts.items():                    # impressoes diferentes da mesma carta contam juntas
        kept = merged.setdefault(known[pk].name, [0] * 7)
        for place, amount in enumerate(fact):
            kept[place] += amount
    usual = sum(fact[5] for fact in merged.values()) / sum(fact[4] for fact in merged.values())
    drift = sum(fact[1] - fact[2] for fact in merged.values()) / sum(fact[0] for fact in merged.values())
    out = {}
    for name, (came, wins, expected, spread, copies, played, stuck) in merged.items():
        edge, left, held = (wins - expected) / came - drift, played / copies, stuck / copies
        sign = ''
        if came >= PARTY:
            if left <= usual / 2 and held >= 0.35:
                sign = 'parada'
            elif came >= 2 * PARTY and abs(edge) * came >= 2 * spread ** 0.5 and spread:
                sign = 'boa' if edge > 0 else 'ruim'
        out[name] = {'came': came, 'wins': wins, 'expected': expected, 'played': left, 'stuck': held, 'edge': edge, 'sign': sign}
    return {'games': len(rows), 'played': usual, 'cards': out}


def tried_swaps(deck):
    """As trocas que o Laboratorio ja jogou com este comandante e este dono, do teste mais novo para o mais velho.

    [{'out': nomes que sairam, 'into': nomes que entraram, 'wins', 'wins_before', 'tables', 'better': provou ganho?, 'id', 'at'}]
    Vale para qualquer copia do deck, e continua valendo depois que o deck ou o teste e apagado (`id` None: sem pagina para abrir).
    """
    if deck.commander is None:
        return []
    name = deck.commander.name
    tests = Experiment.objects.filter(owner=deck.owner_id, kind=Experiment.SWAP).exclude(status__in=(Experiment.QUEUED, Experiment.RUNNING))
    out = [{**row, 'id': test.pk, 'at': test.created_at} for test in tests.order_by('-created_at')[:20]
           if test.lists['deck'].get('commander_name') == name for row in results_of(test)]
    out += [{**row, 'id': None, 'at': kept.tested_at} for kept in Lembranca.objects.filter(owner=deck.owner_id, commander=name)[:20] for row in kept.rows]
    return sorted(out, key=lambda row: row['at'], reverse=True)


def results_of(test):
    """O placar de cada lista de uma troca contra a de agora. Entre duas versoes vale nos dois sentidos: nao se sabe qual a pessoa chama de nova."""
    from cards.models import Card
    from .planos import plan_for
    from .trabalhos import played
    slots = [pk for pk, quantity in test.lists['deck']['cards'] for _ in range(quantity)]
    results, out, verdicts = {}, [], None
    for arm, block, result in test.games.values_list('arm', 'block', 'result'):
        results.setdefault(block, {})[arm] = result
    for number, arm in enumerate(test.plan.get('arms') or ()):
        swap = {int(place): card for place, card in (arm.get('swap') or {}).items() if card}
        both = [row for row in results.values() if 0 in row and number in row]
        if not number or not swap:
            continue
        verdicts = verdicts or plan_for(test, played(test)).verdicts()
        if len(both) < TRIED and not verdicts[number]['verdict'] and not verdicts[number].get('far'):      # poucas mesas, e nao foi o teste que parou sozinho
            continue
        before, after = [sum(row[side] == ExperimentGame.WIN for row in both) for side in (0, number)]
        verdict = verdicts[number]['verdict']
        names = dict(Card.objects.filter(pk__in=set(swap.values()) | {slots[place] for place in swap}).values_list('pk', 'name'))
        gone, came = [sorted({names[card] for card in cards if card in names}) for cards in ((slots[place] for place in swap), swap.values())]
        out.append({'tables': len(both), 'out': gone, 'into': came, 'wins': after, 'wins_before': before, 'better': verdict == 'above'})
        if test.plan.get('version'):
            out.append({'tables': len(both), 'out': came, 'into': gone, 'wins': before, 'wins_before': after, 'better': verdict == 'below'})
    return out


def remember(sender, instance, **kwargs):
    """Antes de apagar um teste de troca, guarda o placar dele. Apagar nunca falha por causa disto."""
    try:
        rows = results_of(instance) if instance.kind == Experiment.SWAP else []
        if rows:
            Lembranca.objects.create(owner_id=instance.owner_id, commander=instance.lists['deck'].get('commander_name') or '', rows=rows, tested_at=instance.created_at)
    except Exception:
        log.exception('o placar do teste %s nao foi guardado', instance.pk)
