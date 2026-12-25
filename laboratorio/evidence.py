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
from . import numbers as N
from .lists import trust
from .models import Experiment, ExperimentGame
from .planos import SEATS

ENOUGH = 15            # partidas com vencedor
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
