"""LABORATORIO: comparar decks inteiros. Quem combina com o deck escolhido, e o pedido do teste.

Mesma base = mesmo comandante e pelo menos BASE das cartas em comum: serve para copia feita em qualquer lugar do app."""
from . import service
from .lists import store_decks, usable_decks

MOST = 4                 # uma mesa cheia
BASE = 0.6
STORE = 12               # quantos de loja a pagina mostra
RIVALS = 9               # adversarios escolhidos sozinhos
EQUAL = (service.QUICK,) + service.BLOCKS['swap'][:2]      # mesas iguais para cada lista
HOWS = ('iguais', 'mesa', 'duplas')


def leaders(deck):
    return tuple(sorted(card.name for card in (deck.commander, deck.partner_commander) if card is not None))


def cards_of(decks):
    """{deck: {nome da carta: copias}} so da lista principal."""
    from decks.models import DeckCard
    out = {deck.pk: {} for deck in decks}
    for pk, name, count in DeckCard._base_manager.filter(deck__in=out, board='main').values_list('deck_id', 'card__name', 'quantity'):
        out[pk][name] = out[pk].get(name, 0) + count
    return out


def changes(one, two):
    """Quantas cartas de `two` nao estao em `one`."""
    return sum(max(count - one.get(name, 0), 0) for name, count in two.items())


def relatives(deck, decks=None):
    """[(deck, cartas diferentes, mesma base?)] com o mesmo comandante, do mais parecido para o menos."""
    decks = list(usable_decks().filter(commander__name=deck.commander.name)) if decks is None and deck.commander else decks or []
    mine = leaders(deck)
    others = [other for other in decks if other.pk != deck.pk and leaders(other) == mine]
    if not others:
        return []
    lists = cards_of([deck, *others])
    total = max(sum(lists[deck.pk].values()), 1)
    out = [(other, changes(lists[deck.pk], lists[other.pk])) for other in others]
    return sorted([(other, many, many <= total * (1 - BASE)) for other, many in out], key=lambda row: (row[1], row[0].name))


def versions_for(deck):
    """As outras versoes desta base que sao do mesmo dono, para o aviso nas paginas do deck."""
    if deck.is_archived or not deck.is_valid or deck.commander is None:
        return []
    return [(other, many) for other, many, same in relatives(deck) if same and other.owner_id == deck.owner_id and many][:MOST - 1]


def groups(deck, decks, player):
    """[{'key', 'name', 'note', 'rows': [(deck, texto)], 'pick': [ids]}] na ordem da tela; `pick` e o atalho, ja com o deck."""
    from medico.rodadas import family
    near = relatives(deck, decks)
    base = [(other, many) for other, many, same in near if same]
    same = [(other, many) for other, many, close in near if not close]
    known = {other.pk for other, _, _ in near} | {deck.pk}
    rest = [other for other in decks if other.pk not in known]
    from .views import _spread
    mine, theirs = [other for other in rest if other.owner_id == player.id], _spread([other for other in rest if other.owner_id != player.id])
    store = list(store_decks()[:STORE])
    path = [row['deck'].pk for row in family(deck) if row['picked'] and row['deck'].pk != deck.pk]
    order = [pk for pk in path if any(pk == other.pk for other, many in base if many)] + [other.pk for other, many in base if many and other.pk not in path]
    say = lambda many: 'lista igual à do escolhido' if not many else 'muda %d carta%s' % (many, '' if many == 1 else 's')
    out = [
        {'key': 'base', 'name': 'Da mesma base', 'note': 'Cópias e versões deste deck.', 'rows': [(other, say(many)) for other, many in base], 'pick': order},
        {'key': 'comandante', 'name': 'Do mesmo comandante', 'note': 'Outra lista para o mesmo comandante.', 'rows': [(other, say(many)) for other, many in same],
         'pick': [other.pk for other, many, _ in near if many]},
        {'key': 'grupo', 'name': 'Outros decks do grupo', 'note': '', 'rows': [(other, other.owner.nickname) for other in theirs + mine], 'pick': [other.pk for other in theirs + mine]},
        {'key': 'loja', 'name': 'De loja', 'note': 'Prontos, como saem da caixa: boa medida de força.', 'rows': [(other, other.ready.label) for other in store], 'pick': [other.pk for other in store]},
    ]
    for group in out:
        group['pick'] = [deck.pk] + group['pick'][:MOST - 1] if group['pick'] else []
    return [group for group in out if group['rows']]


def names_for(decks):
    """O nome de cada lista no teste. Rodadas da Oficina usam os nomes de la; nome repetido ganha o dono ou a letra."""
    from medico import rodadas
    line = {row['deck'].pk: row for row in rodadas.family(decks[0])}
    if len(decks) > 1 and all(deck.pk in line for deck in decks):
        return dict((deck.pk, name) for deck, name in rodadas.labels([line[deck.pk] for deck in decks]))
    out = {}
    for deck in decks:
        name = deck.name[:52]
        if name in out.values():
            name = '%s (%s)' % (name, deck.owner.nickname[:20])
        letters = iter('BCDEFG')
        while name in out.values():
            name = '%s %s' % (deck.name[:52], next(letters))
        out[deck.pk] = name
    return out


def create(player, decks, how, against, level, size, usable, every=False):
    """decks: 2 a 4, o primeiro e a referencia. how: HOWS. against: 'grupo' | 'loja'. size: 0, 1 ou 2 (rapido, normal, caprichado)."""
    if not 2 <= len(decks) <= MOST:
        raise service.LabError('Escolha de 2 a %d decks para comparar.' % MOST)
    if how not in HOWS or size not in (0, 1, 2):
        raise service.LabError('Escolha uma das opções da tela.')
    names = names_for(decks)
    if how == 'duplas':
        if len(decks) == 2:
            return service.create(player, decks[0], decks[1:], 'duel', level, service.SIZES[size], every=every)
        return service.create_matrix(player, decks, level, service.ROUNDS[size], every)
    versions = [(deck, names[deck.pk]) for deck in decks]
    if how == 'mesa':
        return service.create_rounds(player, versions, level, service.TABLES[size], None, every)
    foes = rivals(decks, against, usable)
    if not foes:
        raise service.LabError('Não sobrou deck no grupo para enfrentar. Escolha os de loja como adversários.')
    return service.create_rounds(player, versions, level, EQUAL[size], foes, every)


def rivals(decks, against, usable):
    """Os adversarios das partidas iguais, escolhidos sozinhos: ate RIVALS, revezando os donos, sem outra versao dos comparados."""
    from .views import _spread
    chosen, bosses = {deck.pk for deck in decks}, {leaders(deck) for deck in decks}
    if against == 'loja':
        return [deck for deck in store_decks()[:RIVALS + MOST] if deck.pk not in chosen][:RIVALS]
    left = [deck for deck in usable if deck.pk not in chosen]
    return _spread([deck for deck in left if leaders(deck) not in bosses] or left)[:RIVALS]
