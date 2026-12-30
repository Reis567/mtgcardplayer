"""LABORATORIO: criar, parar, continuar e repetir testes. Um tipo de teste por funcao; o que cada um joga esta em planos.py."""
import math
import random

from django.db import transaction
from django.utils import timezone

from cards.models import Card
from engine.bot import LEVELS

from . import jobs, parada, pares
from .lists import group_of, how_bot, snapshot, usable_decks
from .models import Experiment, ExperimentGame, Job
from .planos import FINAL_BLOCKS, SEATS, slots

SIZES = (20, 40, 80, 160)                       # Confronto: partidas
ROUNDS = (4, 10, 20)                            # Todos contra todos: partidas por dupla
TABLES = (40, 80, 160)                          # Mesao das versoes: partidas
BLOCKS = {'swap': (60, 120, 240), 'pair': (40, 80, 160), 'amount': (40, 80, 160)}      # sementes jogadas por TODAS as listas (blocos)
QUICK = 30               # comparar decks: o minimo de mesas para aparecer diferenca grande (evidence.TRIED)
SCREENS = {120: 60, 240: 120, 480: 240}         # Combinacoes: partidas da triagem -> blocos da confirmacao
MAX_OPEN = 3             # testes abertos por pessoa
MAX_OPPONENTS = 12
MAX_MATRIX = 8
MAX_OPTIONS = 4          # opcoes contra a lista de agora
MAX_PACK = 20            # cartas trocadas de uma vez
MAX_OUT, MAX_IN = 10, 14  # Combinacoes
KEEP = 30                # por pessoa; ao passar, o mais antigo ja terminado sai

# Quantidade: nome, o que entra quando AUMENTA e o que entra quando DIMINUI
GROUPS = {
    'lands': ('Terrenos', 'terrenos básicos do deck', 'cartas comuns do deck'),
    'ramp': ('Aceleração de mana', 'aceleração do próprio deck', 'outras cartas do deck'),
    'draw': ('Compra de cartas', 'compra do próprio deck', 'outras cartas do deck'),
    'removal': ('Remoção', 'remoção do próprio deck', 'outras cartas do deck'),
    'creatures': ('Criaturas', 'criaturas do próprio deck', 'outras cartas do deck'),
    'heavy': ('Cartas caras (custo 5 ou mais)', 'cartas caras do próprio deck', 'cartas do deck com custo até 3'),
}
SPREADS = {'2': (0, -4, -2, 2, 4), '1': (0, -2, -1, 1, 2), 'more': (0, 2, 4), 'less': (0, -4, -2)}


class LabError(Exception):
    """O pedido nao pode ser atendido; a mensagem e para o jogador."""


# ---------------------------------------------------------------- Confronto e Todos contra todos
def create(player, deck, opponents, mode, level, games, first='any', every=False):
    """Confronto: o deck contra os escolhidos, com as listas de agora."""
    if games not in SIZES:
        raise LabError('Escolha uma das opções da tela.')
    return _start(player, deck, _lists(deck, opponents, mode), 'match', {}, mode, level, first, games, every=every)


def create_matrix(player, decks, level, rounds, every=False):
    """Todos contra todos, sempre um contra um: cada dupla joga `rounds` partidas, metade comecando."""
    decks = list({deck.pk: deck for deck in decks}.values())
    if not 3 <= len(decks) <= MAX_MATRIX:
        raise LabError('Escolha de 3 a %d decks para o todos contra todos.' % MAX_MATRIX)
    if rounds not in ROUNDS:
        raise LabError('Escolha uma das opções da tela.')
    listed = [snapshot(deck) for deck in decks]
    lists = {'deck': listed[0], 'opponents': [], 'decks': listed}
    return _start(player, None, lists, 'matrix', {}, Experiment.DUEL, level, 'any', rounds * math.comb(len(decks), 2),
                  name='Todos contra todos: %d decks' % len(decks), every=every)


def _lists(deck, opponents, mode):
    """opponents: decks (vale a lista de agora) ou listas ja guardadas por outro teste."""
    kept = [entry for entry in opponents if isinstance(entry, dict)]
    unique = {str(entry['deck']) if isinstance(entry, dict) else str(entry.pk): entry for entry in opponents}
    if not kept:
        unique.pop(str(deck.pk), None)
    if not unique:
        raise LabError('Escolha pelo menos um deck adversário.')
    if len(unique) > MAX_OPPONENTS:
        raise LabError('Escolha no máximo %d adversários: com mais do que isso sobram poucas partidas para cada um.' % MAX_OPPONENTS)
    if len(unique) < SEATS.get(mode, 2) - 1:
        raise LabError('A mesa de %s precisa de pelo menos %s adversários.' % (('três', 'dois') if mode == 'trio' else ('quatro', 'três')))
    return {'deck': snapshot(deck), 'opponents': [entry if isinstance(entry, dict) else snapshot(entry) for entry in unique.values()]}


# ---------------------------------------------------------------- comparacoes
class Cards:
    """As cartas do pedido, conferidas contra a lista do deck."""

    def __init__(self, deck, entry):
        self.entry = entry
        self.slots = slots(entry)
        self.identity = set(entry['identity'] or '')
        self.known = Card.objects.in_bulk(set(self.slots))
        self.names = {card.name: pk for pk, card in self.known.items()}
        self.used = set()

    def out(self, wanted):
        """Posicoes das cartas que saem (uma copia de cada pedido)."""
        found = []
        for pk in wanted:
            place = next((slot for slot, card in enumerate(self.slots) if card == pk and slot not in self.used), None)
            if place is None:
                raise LabError('Uma das cartas marcadas para sair não está mais no deck. Escolha de novo.')
            self.used.add(place)
            found.append(place)
        return found

    def into(self, wanted, leaving=()):
        """Cartas que entram: existem, cabem nas cores e nao estao no deck (basico pode repetir)."""
        found = Card.objects.in_bulk(wanted)
        gone = {self.known[self.slots[slot]].name for slot in leaving}
        names = []
        for pk in wanted:
            card = found.get(pk)
            if card is None:
                raise LabError('Uma das cartas que entram não existe mais no catálogo.')
            if set(card.color_identity or '') - self.identity:
                raise LabError('%s não cabe nas cores do comandante.' % card.name)
            if card.commander_legal is False:
                raise LabError('%s não é permitida em Commander.' % card.name)
            if 'Basic' not in (card.type_line or ''):
                if card.name in names:
                    raise LabError('%s está repetida entre as que entram.' % card.name)
                if card.name in self.names and card.name not in gone:
                    raise LabError('%s já está no deck.' % card.name)
            names.append(card.name)
        self.known.update(found)
        return list(wanted)

    def note(self, *groups):
        """Como o bot joga cada carta em teste: {id: [nome, 'full'|'part'|'none'|'land', motivo]}."""
        return {str(pk): [self.known[pk].name, *how_bot(self.known[pk])] for pk in dict.fromkeys(pk for group in groups for pk in group if pk)}


def _names(cards, pks, most=2):
    names = [cards.known[pk].name.split(' // ')[0] for pk in pks]
    return ' + '.join(names[:most]) + (' e mais %d' % (len(names) - most) if len(names) > most else '')


def create_swap(player, deck, opponents, mode, level, first, blocks, out, options, every=False):
    """Troca. out: cartas que saem; options: ate 4 listas do que entra no lugar. Lista vazia = jogar sem elas."""
    lists = _lists(deck, opponents, mode)
    cards = Cards(deck, lists['deck'])
    out, options = list(out), [list(option) for option in options]
    if not out:
        raise LabError('Escolha pelo menos uma carta do deck para sair.')
    if len(out) > MAX_PACK:
        raise LabError('Troque no máximo %d cartas de uma vez.' % MAX_PACK)
    if not options or len(options) > MAX_OPTIONS:
        raise LabError('Monte de 1 a %d opções para comparar.' % MAX_OPTIONS)
    if len({tuple(sorted(option)) for option in options}) < len(options):
        raise LabError('Duas opções estão iguais.')
    leaving = cards.out(out)
    arms = [{'name': 'Lista de agora', 'swap': {}}]
    for option in options:
        if option and len(option) != len(out):
            raise LabError('Saem %d e entram %d: cada opção precisa ter tantas cartas quanto as que saem, ou nenhuma (jogar sem elas).'
                           % (len(out), len(option)))
        coming = cards.into(option, leaving)
        arms.append({'name': _names(cards, coming) if coming else 'Sem ' + _names(cards, out),
                     'swap': {str(slot): (coming[place] if coming else None) for place, slot in enumerate(leaving)}})
    plan = {'arms': arms, 'cards': cards.note(out, *options), 'out': out, 'options': options}
    name = '%s: %s' % (_names(cards, out), 'com e sem' if options == [[]] else 'troca por ' + arms[1]['name'] if len(arms) == 2
                       else '%d opções no lugar' % len(options))
    return _compare(player, deck, lists, 'swap', plan, mode, level, first, blocks, name, every)


def difference(now, before, close={}):
    """{posicao na lista `now`: carta de `before` que vai nela, ou None}. Outra impressao da mesma carta nao e troca.

    `close`: a troca de outra lista ja comparada; a carta que as duas tem fica na mesma posicao, para as partidas serem as mesmas."""
    places, left = {}, slots(before)
    for slot, card in enumerate(slots(now)):
        if card in left:
            left.remove(card)
        else:
            places[slot] = None
    names = dict(Card.objects.filter(pk__in=set(left) | {slots(now)[slot] for slot in places}).values_list('pk', 'name'))
    same = {names.get(card) for card in left}
    for slot in list(places):
        name = names.get(slots(now)[slot])
        if name in same:
            twin = next((card for card in left if names.get(card) == name), None)
            if twin is not None:
                left.remove(twin)
                del places[slot]
    if not places and not left:
        raise LabError('As duas listas são iguais: não há o que comparar.')
    if len(left) > len(places):
        raise LabError('A outra lista tem mais cartas do que a de agora. Complete o deck antes de comparar.')
    left = [card for card in left if card in names]
    for slot, card in close.items():
        if slot in places and card in left:
            places[slot] = card
            left.remove(card)
    for slot, card in zip([slot for slot, card in places.items() if card is None], left):
        places[slot] = card
    return places


def create_version(player, deck, before, opponents, mode, level, first, blocks, before_name='versão antiga', every=False):
    """Troca entre duas listas inteiras do mesmo comandante: `before` (lista guardada) contra a de agora.

    A lista de agora e o braco 0; assim "acima" quer dizer que a OUTRA e melhor, como em toda troca."""
    lists = _lists(deck, opponents, mode)
    now = lists['deck']
    if (now['commander'], now['partner']) != (before['commander'], before['partner']):
        raise LabError('As duas listas têm comandantes diferentes. Para isso, use o Confronto: as duas contra os mesmos adversários.')
    places = difference(now, before)
    left = [card for card in places.values() if card]
    cards = Cards(deck, now)
    cards.known.update(Card.objects.in_bulk(left))
    out = [slots(now)[slot] for slot in places]
    plan = {'arms': [{'name': 'Lista de agora', 'swap': {}}, {'name': before_name[:60], 'swap': {str(slot): card for slot, card in places.items()}}],
            'cards': cards.note(out, left), 'out': out, 'options': [left], 'version': True}
    return _compare(player, deck, lists, 'swap', plan, mode, level, first, blocks, 'Agora contra %s' % before_name[:60], every)


def before_of(experiment):
    """(lista guardada, nome) do deck de um teste antigo, para create_version."""
    from django.utils import timezone as clock
    return experiment.lists['deck'], 'Lista de %s' % clock.localtime(experiment.created_at).strftime('%d/%m %H:%M')


def changed_entry(entry, swap, name):
    """A lista guardada com outra carta em algumas posicoes ({posicao: carta ou None})."""
    from collections import Counter
    cards = [swap.get(place, card) for place, card in enumerate(slots(entry))]
    return {**entry, 'name': name, 'cards': [[card, count] for card, count in Counter(card for card in cards if card).items()]}


def with_coverage(entry):
    from .lists import coverage
    known = Card.objects.in_bulk({card for card, _ in entry['cards']} | {entry['commander'], entry['partner']} - {None})
    copies = [(known[card], count) for card, count in entry['cards'] if card in known]
    return {**entry, 'bot': coverage(copies + [(known[key], 1) for key in (entry['commander'], entry['partner']) if key in known])}


def prefix_arms(deck, entry, changes, sizes):
    """[(nome, {posicao: carta})]: a lista com as primeiras n mudancas, para cada n. changes: [(sai, entra)]."""
    cards = Cards(deck, entry)
    leaving = cards.out([out for out, _ in changes])
    coming = cards.into([into for _, into in changes], leaving)
    sizes = sorted({min(size, len(changes)) for size in sizes if size > 0})
    if not sizes:
        raise LabError('Marque pelo menos uma mudança para testar.')
    if len(sizes) > 3:
        raise LabError('Escolha até três quantidades de mudanças: com a lista de agora são quatro, uma mesa cheia.')
    return cards, [('Com %d mudança%s' % (size, '' if size == 1 else 's'), dict(zip(leaving[:size], coming[:size]))) for size in sizes]


def create_steps(player, deck, changes, sizes, level, games, opponents=None, mode='duel', focus=''):
    """A lista de agora contra ela mesma com 5, 8, 12... mudancas. Sem adversarios: todas na mesma mesa (mesao).
    Com adversarios: cada versao joga as mesmas partidas contra eles."""
    entry = snapshot(deck)
    cards, steps = prefix_arms(deck, entry, changes, sizes)
    title = 'Lista de agora contra %s mudanças' % ', '.join(str(len(swap)) for _, swap in steps)
    if opponents:
        lists = _lists(deck, opponents, mode)
        if games not in BLOCKS['swap']:
            raise LabError('Escolha uma das opções da tela.')
        plan = {'arms': [{'name': 'Lista de agora', 'swap': {}}] + [
                    {'name': name, 'swap': {str(place): card for place, card in swap.items()}} for name, swap in steps],
                'cards': cards.note([out for out, _ in changes], [into for _, into in changes]), 'steps': True,
                'out': [out for out, _ in changes], 'options': [[into for _, into in changes]]}
        return _compare(player, deck, lists, 'swap', plan, mode, level, 'any', games, title + focus)
    versions = [{**entry, 'name': 'Lista de agora'}] + [with_coverage(changed_entry(entry, swap, name)) for name, swap in steps]
    return create_versions(player, deck, versions, level, games, title)


def create_packs(player, deck, packs, level, games, opponents):
    """A lista de agora e ate tres pacotes de trocas, cada um numa lista, nas mesmas partidas. packs: [(nome, [(sai, entra)])]."""
    if not 1 <= len(packs) <= 3:
        raise LabError('Escolha de 1 a 3 direções para testar.')
    lists = _lists(deck, opponents, {3: Experiment.TRIO}.get(len(opponents) + 1, Experiment.TABLE if len(opponents) >= 3 else Experiment.DUEL))
    arms, sides, notes = [{'name': 'Lista de agora', 'swap': {}}], [], {}
    for name, changes in packs:
        cards = Cards(deck, lists['deck'])
        leaving = cards.out([out for out, _ in changes])
        coming = cards.into([into for _, into in changes], leaving)
        arms.append({'name': name, 'swap': {str(place): card for place, card in zip(leaving, coming)}})
        notes.update(cards.note([out for out, _ in changes], coming))
        sides += [['%s: sai' % name, [out for out, _ in changes]], ['%s: entra' % name, coming]]
    plan = {'arms': arms, 'cards': notes, 'out': list(dict.fromkeys(out for _, changes in packs for out, _ in changes)),
            'options': [[into for _, into in changes] for _, changes in packs], 'packs': True, 'sides': sides}
    mode = {3: Experiment.TRIO}.get(len(opponents) + 1, Experiment.TABLE if len(opponents) >= 3 else Experiment.DUEL)
    return _compare(player, deck, lists, 'swap', plan, mode, level, 'any', games, 'O que melhora este deck: %s' % ', '.join(name.lower() for name, _ in packs))


def create_rounds(player, versions, level, games, opponents=None, every=False):
    """As rodadas da Oficina no mesmo teste. versions: [(deck, nome)], o original primeiro.

    Com adversarios, cada lista joga as mesmas mesas contra eles; sem, todas sentam na mesma mesa."""
    if not 2 <= len(versions) <= 4:
        raise LabError('Escolha de 2 a 4 versões para testar juntas.')
    base, title = versions[0][0], ' contra '.join(name for _, name in versions)
    known = [{'id': str(deck.pk), 'name': deck.name} for deck, _ in versions]
    entries = [{**snapshot(deck), 'name': name} for deck, name in versions]
    for entry in entries[1:]:
        if opponents is not None and entry['commander_name'] != entries[0]['commander_name']:      # outra impressao do mesmo comandante serve
            raise LabError('Os decks têm comandantes diferentes. Para isso, ponha todos na mesma mesa.')
    if opponents is None:
        return create_versions(player, base, entries, level, games, title, known, every)
    mode = {3: Experiment.TRIO}.get(len(opponents) + 1, Experiment.TABLE if len(opponents) >= 3 else Experiment.DUEL)
    lists = _lists(base, opponents, mode)
    arms, sides, close, seen = [{'name': versions[0][1], 'swap': {}}], [], {}, set(slots(entries[0]))
    gone = []
    for entry in entries[1:]:
        close = difference(entries[0], entry, close)
        arms.append({'name': entry['name'], 'swap': {str(place): card for place, card in close.items()}})
        gone += [slots(entries[0])[place] for place in close]
        sides.append([entry['name'], [card for card in dict.fromkeys(close.values()) if card and card not in seen]])
        seen |= set(close.values())
    gone = list(dict.fromkeys(gone))
    options = [[card for card in arm['swap'].values() if card] for arm in arms[1:]]
    cards = Cards(base, entries[0])
    cards.known.update(Card.objects.in_bulk({card for option in options for card in option}))
    plan = {'arms': arms, 'cards': cards.note(gone, *options), 'out': gone, 'options': options, 'rounds': known, 'sides': sides}
    return _compare(player, base, lists, 'swap', plan, mode, level, 'any', games, title, every)


def create_versions(player, deck, versions, level, games, title, rounds=None, every=False):
    """Mesao: de 2 a 4 listas do mesmo dono na mesma mesa. versions: listas guardadas, a primeira e a referencia."""
    if not 2 <= len(versions) <= 4:
        raise LabError('O mesão precisa de 2 a 4 listas.')
    if games not in TABLES:
        raise LabError('Escolha uma das opções da tela.')
    mode = {seats: name for name, seats in SEATS.items()}[len(versions)]
    lists = {'deck': versions[0], 'opponents': versions[1:], 'versions': versions}
    return _start(player, deck, lists, 'versions', {'names': [entry['name'] for entry in versions], **({'rounds': rounds} if rounds else {})}, mode, level, 'any', games, name=title, every=every)


def variants(experiment):
    """[(numero, nome, lista)] do que este teste deixa levar para casa: as listas que nao sao a de agora."""
    if experiment.kind == 'versions':
        return [(number, entry['name'], entry) for number, entry in enumerate(experiment.lists['versions']) if number]
    base = experiment.lists.get('deck')
    if experiment.kind == 'swap':
        return [(number, arm['name'], changed_entry(base, {int(place): card for place, card in arm['swap'].items()}, arm['name']))
                for number, arm in enumerate(experiment.plan['arms']) if number and None not in arm['swap'].values()]
    if experiment.kind == 'combo' and experiment.status == Experiment.DONE:
        from .planos import plan_for
        from .trabalhos import played
        plan = plan_for(experiment, played(experiment))
        found = plan.found()
        swap = plan.final_swap(found) if found else {}
        return [(1, 'A combinação que ficou', changed_entry(base, swap, 'A combinação que ficou'))] if swap else []
    return []


def create_pair(player, deck, opponents, mode, level, first, blocks, pair, out=(), every=False):
    """Dupla: rendem mais juntas? As que ja estao no deck saem para dar lugar a nada; a que nao esta entra no lugar de uma de `out`."""
    lists = _lists(deck, opponents, mode)
    cards = Cards(deck, lists['deck'])
    pair, out = list(pair), list(out)
    if len(pair) != 2 or pair[0] == pair[1]:
        raise LabError('Escolha duas cartas diferentes.')
    present = {card: card in cards.slots for card in pair}
    need = [card for card in pair if not present[card]]
    if len(need) != len(out):
        raise LabError('Para cada carta que ainda não está no deck, escolha uma que sai no lugar dela.' if len(need) > len(out)
                       else 'As duas cartas já estão no deck: não precisa tirar outra.')
    if set(out) & set(pair):
        raise LabError('A carta que sai não pode ser uma das duas testadas.')
    spots, rest = [], []
    leaving = iter(cards.out(out))
    for card in pair:
        if present[card]:
            spots.append(cards.out([card])[0])
            rest.append(None)
        else:
            spot = next(leaving)
            cards.into([card], [spot])
            spots.append(spot)
            rest.append(cards.slots[spot])
    names = [cards.known[card].name.split(' // ')[0] for card in pair]
    choices = [(rest[0], rest[1]), (pair[0], rest[1]), (rest[0], pair[1]), tuple(pair)]
    labels = ['Nenhuma das duas', 'Só ' + names[0], 'Só ' + names[1], 'As duas juntas']
    arms = [{'name': label, 'swap': {str(spots[0]): one, str(spots[1]): two}} for label, (one, two) in zip(labels, choices)]
    plan = {'arms': arms, 'spots': spots, 'pair': pair, 'rest': rest, 'cards': cards.note(pair, out)}
    return _compare(player, deck, lists, 'pair', plan, mode, level, first, blocks, 'Dupla: %s e %s' % tuple(names), every)


def create_amount(player, deck, opponents, mode, level, first, blocks, what, spread, every=False):
    """Quantidade: menos e mais de um grupo, sorteando a cada partida quais cartas saem e entram."""
    if what not in GROUPS or spread not in SPREADS:
        raise LabError('Escolha uma das opções da tela.')
    lists = _lists(deck, opponents, mode)
    cards = Cards(deck, lists['deck'])
    groups = {pk: group_of(card) for pk, card in cards.known.items()}
    basic = {pk for pk, card in cards.known.items() if 'Basic' in (card.type_line or '')}
    legend = {pk for pk, card in cards.known.items() if 'Legendary' in (card.type_line or '')}
    dead = {pk for pk, card in cards.known.items() if how_bot(card)[0] == 'none'}
    group = [slot for slot, pk in enumerate(cards.slots) if what in groups[pk]]
    rest = [slot for slot, pk in enumerate(cards.slots) if what not in groups[pk] and 'lands' not in groups[pk]]
    if what == 'lands':
        # Terreno a mais e basico, na proporcao dos que o deck ja usa; o que sai tambem, se houver basicos que cheguem
        plain = [slot for slot in group if cards.slots[slot] in basic]
        more = [cards.slots[slot] for slot in plain]
        steps = SPREADS[spread]
        if len(plain) >= -min(steps):
            group = plain
        if not more and max(steps) > 0:
            raise LabError('Este deck não tem terreno básico para servir de terreno a mais. Teste com menos terrenos, ou use a Troca.')
    else:
        # Cartas do proprio grupo entram de novo; lendaria repetida nao serve (a segunda copia seria carta morta)
        more = [cards.slots[slot] for slot in group if cards.slots[slot] not in legend | dead]
    less = [cards.slots[slot] for slot in rest if cards.slots[slot] not in legend | dead
            and (what != 'heavy' or (cards.known[cards.slots[slot]].cmc or 0) <= 3)]
    now = sum(1 for pk in cards.slots if what in groups[pk])
    steps = [step for step in SPREADS[spread] if -step <= len(group)]
    if len(steps) < 2 or (max(steps) > 0 and (not more or len(rest) < max(steps))) or (min(steps) < 0 and not less):
        raise LabError('Este deck tem poucas cartas desse tipo para variar a quantidade (%d).' % now)
    arms = [{'name': '%d' % (now + step) + ('' if step else ' (agora)'), 'swap': {}} for step in steps]
    plan = {'arms': arms, 'what': what, 'now': now, 'steps': steps, 'group': group, 'rest': rest, 'more': more, 'less': less, 'cards': {}}
    return _compare(player, deck, lists, 'amount', plan, mode, level, first, blocks, 'Quantidade: %s' % GROUPS[what][0].split(' (')[0].lower(), every)


def create_combo(player, deck, opponents, mode, level, first, screen, out, into, every=False):
    """Combinacoes: quais `len(out)` ficam, entre as que podem sair e as candidatas a entrar."""
    if screen not in SCREENS:
        raise LabError('Escolha uma das opções da tela.')
    lists = _lists(deck, opponents, mode)
    cards = Cards(deck, lists['deck'])
    out, into = list(dict.fromkeys(out)), list(dict.fromkeys(into))
    if not 1 <= len(out) <= MAX_OUT or not 1 <= len(into) <= MAX_IN:
        raise LabError('Marque de 1 a %d cartas que podem sair e de 1 a %d candidatas a entrar.' % (MAX_OUT, MAX_IN))
    if len(out) + len(into) < 3:
        raise LabError('Com uma carta de cada lado não há combinação: use a Troca.')
    spots = cards.out(out)
    cards.into(into)
    plan = {'pool': out + into, 'spots': spots, 'screen': screen, 'cards': cards.note(out, into)}
    name = 'Combinações: %d que podem sair, %d que podem entrar' % (len(out), len(into))
    return _start(player, deck, lists, 'combo', {**plan, 'blocks': SCREENS[screen]}, mode, level, first,
                  screen + len(out) + len(into) + 2 * SCREENS[screen], name=name, every=every)


def _compare(player, deck, lists, kind, plan, mode, level, first, blocks, name, every=False):
    if blocks not in BLOCKS[kind] and not (kind == 'swap' and blocks == QUICK and (plan.get('rounds') or plan.get('packs'))):
        raise LabError('Escolha uma das opções da tela.')
    return _start(player, deck, lists, kind, {**plan, 'blocks': blocks}, mode, level, first, blocks * len(plan['arms']), name=name, every=every)


# ---------------------------------------------------------------- a fila
def _start(player, deck, lists, kind, plan, mode, level, first, games, name='', every=False):
    """every: jogar todas, em vez de parar sozinho quando ja da para responder (parada.py)."""
    if mode not in dict(Experiment.MODES) or level not in LEVELS or first not in dict(Experiment.FIRST):
        raise LabError('Escolha uma das opções da tela.')
    plan = {**plan, 'rule': parada.RULE, **({'all': True} if every else {}), **({'title': name} if name else {})}
    with transaction.atomic():
        mine = Experiment.objects.filter(owner=player)
        twin = mine.filter(status__in=(Experiment.QUEUED, Experiment.RUNNING), kind=kind, mode=mode, level=level, first=first,
                           games_total=games, deck=deck)
        for other in twin:          # dois cliques no botao: o mesmo teste
            if other.lists == lists and other.plan == plan:
                return other
        if mine.filter(status__in=(Experiment.QUEUED, Experiment.RUNNING)).count() >= MAX_OPEN:
            raise LabError('Você já tem %d testes em andamento. Espere um terminar ou pare um deles.' % MAX_OPEN)
        made = Experiment.objects.create(
            owner=player, deck=deck, deck_name=deck.name if deck is not None else name[:100], kind=kind, plan=plan, mode=mode, level=level,
            first=first, games_total=games, seed=random.SystemRandom().randrange(1, 2 ** 31 - 1), lists=lists)
        made.job = jobs.enqueue('experiment', {'experiment': str(made.pk)}, owner=player, total=games, key='experiment:%s' % made.pk)
        made.save(update_fields=['job'])
        old = mine.exclude(status__in=(Experiment.QUEUED, Experiment.RUNNING)).order_by('-created_at').values_list('pk', flat=True)[KEEP:]
        Experiment.objects.filter(pk__in=list(old)).delete()
    return made


def stop(experiment):
    """Para onde esta. As partidas ja jogadas ficam."""
    changed = Experiment.objects.filter(pk=experiment.pk, status__in=(Experiment.QUEUED, Experiment.RUNNING)).update(
        status=Experiment.CANCELLED, finished_at=timezone.now())
    if changed and experiment.job_id:
        jobs.cancel(experiment.job)
    return bool(changed)


def _again(experiment, statuses, **values):
    """Poe na fila de novo, do ponto em que ficou."""
    with transaction.atomic():
        if Experiment.objects.filter(owner=experiment.owner, status__in=(Experiment.QUEUED, Experiment.RUNNING)).count() >= MAX_OPEN:
            raise LabError('Você já tem %d testes em andamento. Espere um terminar ou pare um deles.' % MAX_OPEN)
        if not Experiment.objects.filter(pk=experiment.pk, status__in=statuses).update(status=Experiment.QUEUED, finished_at=None, **values):
            return False
        done = ExperimentGame.objects.filter(experiment=experiment).count()
        # Trabalho novo: o antigo pode ter sido apagado pela faxina ou ainda estar parando
        job = jobs.enqueue('experiment', {'experiment': str(experiment.pk)}, owner=experiment.owner,
                           total=values.get('games_total', experiment.games_total))
        Job.objects.filter(pk=job.pk).update(progress=done)
        Experiment.objects.filter(pk=experiment.pk).update(job=job)
    return True


def resume(experiment):
    """Continua um que foi parado (ou que falhou)."""
    return _again(experiment, (Experiment.CANCELLED, Experiment.FAILED))


def can_extend(experiment, open_question=True):
    """Da para pedir mais partidas? Duas vezes no maximo: sao os degraus ja descontados do erro (pares.LADDER).

    open_question: comparacao que ja concluiu nao precisa; Todos contra todos nao tem escada e sempre pode refazer."""
    return (experiment.status == Experiment.DONE and experiment.kind != 'matrix' and open_question and not can_finish(experiment)
            and experiment.plan.get('extended', 0) < pares.MOST_EXTENSIONS)


def can_finish(experiment):
    """Parou sozinho e ainda ha partidas do pedido por jogar?"""
    from .planos import plan_for
    from .trabalhos import played
    return experiment.status == Experiment.DONE and not experiment.plan.get('all') and plan_for(experiment, played(experiment), whole=True).next() is not None


def play_all(experiment):
    """Jogar todas: tira a parada de um teste aberto, ou continua ate o fim um que parou sozinho."""
    plan = {**experiment.plan, 'all': True}
    if Experiment.objects.filter(pk=experiment.pk, status__in=(Experiment.QUEUED, Experiment.RUNNING, Experiment.CANCELLED, Experiment.FAILED)).update(plan=plan):
        return
    experiment.refresh_from_db()
    if not can_finish(experiment):
        raise LabError('Este teste já jogou todas as partidas.')
    _again(experiment, (Experiment.DONE,), plan=plan)


def extend(experiment):
    """O dobro de partidas: as que ja foram jogadas contam, e o rigor de cada olhada ja estava reservado."""
    if not can_extend(experiment):
        raise LabError('Este teste já foi aumentado o máximo de vezes. Para continuar, faça um novo.')
    plan = {**experiment.plan, 'extended': experiment.plan.get('extended', 0) + 1}
    if experiment.kind == 'combo':
        more = 2 * plan['blocks'] * 2 ** (plan['extended'] - 1)
    else:
        more = experiment.games_total
    return _again(experiment, (Experiment.DONE,), plan=plan, games_total=experiment.games_total + more)


def remove(experiment):
    if experiment.is_open:
        stop(experiment)
    experiment.delete()


__all__ = ['LabError', 'create', 'create_matrix', 'create_swap', 'create_version', 'create_pair', 'create_amount', 'create_combo', 'stop',
           'resume', 'extend', 'can_extend', 'can_finish', 'play_all', 'remove', 'usable_decks', 'SIZES', 'FINAL_BLOCKS']
