"""LABORATORIO: a lista de um deck guardada na experiencia, e o que o bot sabe jogar dela.

lista = {'deck': uuid, 'name', 'owner': apelido, 'commander': id, 'partner': id|None, 'commander_name', 'identity',
         'cards': [[id da carta, quantidade], ...],          (so a lista principal)
         'bot': {'total', 'full', 'part', 'none', 'cannot': [[nome, motivo]], 'partly': [nome]}}
"""
import random
import uuid

from cards.models import Card

SEATS = 4


def usable_decks():
    """Decks de Commander validos que o Laboratorio aceita (os de draft ficam de fora)."""
    from decks.models import Deck
    found = Deck.visible().filter(is_valid=True, commander__isnull=False, owner__is_bot=False)
    if any(field.name == 'format' for field in Deck._meta.get_fields()):      # frente mesa-limitada
        found = found.filter(format='commander')
    return found.select_related('owner', 'commander', 'partner_commander')


def snapshot(deck):
    entries = list(deck.cards.select_related('card').order_by('id'))
    copies = [(entry.card, entry.quantity) for entry in entries]
    commanders = [card for card in (deck.commander, deck.partner_commander) if card is not None]
    return {'deck': str(deck.pk), 'name': deck.name, 'owner': deck.owner.nickname, 'commander': deck.commander_id,
            'partner': deck.partner_commander_id, 'commander_name': ' + '.join(card.name for card in commanders),
            'identity': deck.color_identity, 'cards': [[card.pk, quantity] for card, quantity in copies],
            'bot': coverage(copies + [(card, 1) for card in commanders])}


def coverage(copies):
    """Quantas cartas (fora terrenos) o bot joga lendo tudo, joga so em parte, ou nem joga."""
    from engine.bot.cards import read_card
    from engine.bot.triggers import still_unread
    out = {'total': 0, 'full': 0, 'part': 0, 'none': 0, 'cannot': [], 'partly': []}
    for card, quantity in copies:
        try:
            info = read_card(card)
            left = still_unread(info)       # sem os gatilhos que o bot aplica sozinho
        except Exception:
            info, left = None, []
        if info is not None and info.is_land:
            continue
        out['total'] += quantity
        if info is None or not info.playable:
            out['none'] += quantity
            out['cannot'].append([card.name, (info.why_not if info else '') or 'efeito que o bot não sabe aplicar'])
        elif left:
            out['part'] += quantity
            out['partly'].append(card.name)
        else:
            out['full'] += quantity
    out['cannot'].sort()
    out['partly'].sort()
    return out


def trust(bot):
    """O quanto da para confiar, pelo que o bot entende do deck: 'ok', 'fair' ou 'low'.

    Conta como perda a carta que ele nao joga e metade da que joga so em parte."""
    if not bot.get('total'):
        return 'low'
    score = (bot['full'] + bot['part'] / 2) / bot['total']
    return 'ok' if score >= 0.85 else 'fair' if score >= 0.7 else 'low'


def seating(experiment, number):
    """Quem enfrenta quem na partida `number`: (assento do deck, [indices dos adversarios na ordem dos assentos]).

    Cada adversario aparece o mesmo tanto (diferenca maxima de um) e o assento do deck reveza."""
    count = len(experiment.lists['opponents'])
    if experiment.mode == experiment.DUEL:
        return (number // count) % 2, [number % count]
    # Mesa: baralhos de adversarios embaralhados um atras do outro, tres por partida, sem repetir na mesma mesa
    rng = random.Random(experiment.seed)
    need = SEATS - 1
    queue, table = [], []
    for _ in range(number + 1):
        table = []
        while len(table) < need:
            if not any(index not in table for index in queue):
                more = list(range(count))
                rng.shuffle(more)
                queue += more
            index = next(index for index in queue if index not in table)
            queue.remove(index)
            table.append(index)
    return number % SEATS, table


def sandbox_rows(entries):
    """Linhas para o banco a parte: um Deck por assento, na ordem, todos do mesmo dono de mentira.

    Devolve (linhas, [id do deck de cada assento])."""
    from accounts.models import PlayerProfile
    from decks.models import Deck, DeckCard
    from .sandbox import cards_by_id
    owner = PlayerProfile(nickname='Laboratorio', slug='laboratorio', active=False)
    cards = {card.pk: card for card in cards_by_id(
        {pk for entry in entries for pk, _ in entry['cards']} | {entry['commander'] for entry in entries}
        | {entry['partner'] for entry in entries if entry['partner']})}
    decks, rows = [], []
    for entry in entries:
        deck = Deck(id=uuid.uuid4(), owner=owner, name=entry['name'][:100], commander=cards[entry['commander']],
                    partner_commander=cards.get(entry['partner']), color_identity=entry['identity'], is_valid=True)
        decks.append(deck)
        rows += [DeckCard(deck=deck, card=cards[pk], quantity=quantity) for pk, quantity in entry['cards'] if pk in cards]
    lands = {pk for pk, card in cards.items() if 'Land' in (card.type_line or '').split(' // ')[0]}
    return [(PlayerProfile, [owner]), (Card, list(cards.values())), (Deck, decks), (DeckCard, rows)], [deck.pk for deck in decks], lands


def changes(before, after):
    """O que mudou entre duas listas: ([[nome, quantas]] que entraram, idem que sairam), por nome da carta."""
    def by_name(entry, names):
        out = {}
        for pk, quantity in entry['cards'] + [[entry['commander'], 1]] + ([[entry['partner'], 1]] if entry['partner'] else []):
            name = names.get(pk, 'carta removida do catálogo')
            out[name] = out.get(name, 0) + quantity
        return out
    ids = {pk for entry in (before, after) for pk, _ in entry['cards']} | {
        entry[key] for entry in (before, after) for key in ('commander', 'partner') if entry[key]}
    names = dict(Card.objects.filter(pk__in=ids).values_list('pk', 'name'))
    old, new = by_name(before, names), by_name(after, names)
    came = [[name, new[name] - old.get(name, 0)] for name in sorted(new) if new[name] > old.get(name, 0)]
    left = [[name, old[name] - new.get(name, 0)] for name in sorted(old) if old[name] > new.get(name, 0)]
    return came, left
