"""LABORATORIO: a lista de um deck guardada na experiencia, e o que o bot sabe jogar dela.

lista = {'deck': uuid, 'name', 'owner': apelido, 'commander': id, 'partner': id|None, 'commander_name', 'identity',
         'cards': [[id da carta, quantidade], ...],          (so a lista principal)
         'bot': {'total', 'full', 'part', 'none', 'cannot': [[nome, motivo]], 'partly': [nome]}}
"""
import uuid
from collections import Counter
from functools import lru_cache

from cards.models import Card


def usable_decks():
    """Decks de Commander validos que o Laboratorio aceita (os de draft ficam de fora)."""
    from decks.models import Deck
    found = Deck.visible().filter(is_valid=True, commander__isnull=False, owner__is_bot=False)
    if any(field.name == 'format' for field in Deck._meta.get_fields()):      # frente mesa-limitada
        found = found.filter(format='commander')
    return found.select_related('owner', 'commander', 'partner_commander')


def store_decks():
    """PROVA: os Commander de loja, dos mais novos para os mais antigos."""
    from decks.models import Deck
    return Deck.commanders().filter(is_valid=True, is_archived=False, ready__kind='precon').select_related(
        'owner', 'commander', 'partner_commander', 'ready').order_by('-ready__released', 'ready__title')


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
    from engine.bot.instant import counter_of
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
        if info is not None and not info.playable and 'instant' in info.types and counter_of(card) is not None:
            # anulacao lida: o Bom e o Hard usam na vez dos outros (em parte, se ele perde um extra do texto)
            out['part' if counter_of(card).left else 'full'] += quantity
            if counter_of(card).left:
                out['partly'].append(card.name)
        elif info is None or not info.playable:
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


def how_bot(card):
    """('full' | 'part' | 'none' | 'land', motivo): como o bot joga esta carta."""
    if 'Land' in (card.type_line or '').split(' // ')[0]:
        return 'land', ''
    bot = coverage([(card, 1)])
    if bot['none']:
        return 'none', bot['cannot'][0][1]
    return ('part', 'o bot usa só uma parte do texto dela') if bot['part'] else ('full', '')


def group_of(card):
    """Os grupos de quantidade em que a carta entra, pela leitura do bot (service.GROUPS)."""
    from engine.bot.cards import read_card
    try:
        info = read_card(card)
    except Exception:
        return set()
    if info.is_land:
        return {'lands'}
    roles = set(info.roles)
    out = {name for name, wanted in (('ramp', {'ramp'}), ('draw', {'draw'}), ('removal', {'removal', 'wipe', 'burn'}),
                                     ('creatures', {'creature'})) if roles & wanted}
    if info.cmc >= 5:
        out.add('heavy')
    return out


def trust(bot):
    """O quanto da para confiar, pelo que o bot entende do deck: 'ok', 'fair' ou 'low'.

    Conta como perda a carta que ele nao joga e metade da que joga so em parte."""
    if not bot.get('total'):
        return 'low'
    score = (bot['full'] + bot['part'] / 2) / bot['total']
    return 'ok' if score >= 0.85 else 'fair' if score >= 0.7 else 'low'


def sandbox_rows(entries, orders=None):
    """Linhas para o banco a parte: um Deck por assento, na ordem, todos do mesmo dono de mentira.

    orders: o grimorio de cada assento (planos.py), quando a lista jogada nao e a do pedido.
    Devolve (linhas, [id do deck de cada assento], ids dos terrenos)."""
    from accounts.models import PlayerProfile
    from decks.models import Deck, DeckCard
    from .sandbox import cards_by_id
    owner = PlayerProfile(nickname='Laboratorio', slug='laboratorio', active=False)
    lists = [sorted(Counter(order).items()) for order in orders] if orders else [entry['cards'] for entry in entries]
    cards = {card.pk: card for card in cards_by_id(
        {pk for entry in lists for pk, _ in entry} | {entry['commander'] for entry in entries}
        | {entry['partner'] for entry in entries if entry['partner']})}
    decks, rows = [], []
    for entry, copies in zip(entries, lists):
        deck = Deck(id=uuid.uuid4(), owner=owner, name=entry['name'][:100], commander=cards[entry['commander']],
                    partner_commander=cards.get(entry['partner']), color_identity=entry['identity'], is_valid=True)
        decks.append(deck)
        rows += [DeckCard(deck=deck, card=cards[pk], quantity=quantity) for pk, quantity in copies if pk in cards]
    combos = combo_rows(cards, decks, rows)
    lands = {pk for pk, card in cards.items() if 'Land' in (card.type_line or '').split(' // ')[0]}
    return [(PlayerProfile, [owner]), (Card, list(cards.values())), (Deck, decks), (DeckCard, rows)] + combos, [deck.pk for deck in decks], lands


def combo_rows(cards, decks, rows):
    """Os combos inteiros dentro de cada lista, para o bot fechar durante a partida (engine/bot/loops.py)."""
    from combos.models import Combo, ComboCard
    have = {deck.pk: {card.oracle_id for card in (deck.commander, deck.partner_commander) if card} for deck in decks}
    for row in rows:
        have[row.deck_id].add(row.card.oracle_id)
    found = {}
    for oracles in {frozenset(items - {None}) for items in have.values()}:
        found.update((combo.pk, combo) for combo in _whole(oracles))
    return [(Combo, list(found.values())), (ComboCard, [piece for combo in found.values() for piece in combo.cards.all()])] if found else []


@lru_cache(maxsize=64)
def _whole(oracles):
    from engine.bot.loops import whole
    return tuple(whole(oracles))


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
