"""PASTAS: guardar, organizar e usar cartas guardadas.

Contrato com as outras telas: `cards_in(folder)` e `find(player, folder_id)`.
Toda escrita confere o dono aqui dentro, nao so na tela.
"""
import uuid
from datetime import timedelta

from django.db import IntegrityError, transaction
from django.db.models import Count, F, Max, Q
from django.utils import timezone

from cards.models import Card
from decks.models import Deck, DeckCard
from decks.service import (
    BOARD_LABELS, DeckError, calculate_color_identity, card_info, copy_limit, fold, legal_status, name_index, read_list,
    store_deck,
)

from game.models import GamePlayer

from .models import Folder, FolderCard

MAX_FOLDERS = 100
MAX_CARDS = 1000
MAX_IDS = 400           # cartas por pedido
MAX_TEXT = 60000
SUGGEST_FOR = 12        # sugestoes so para as primeiras linhas nao achadas (cada uma custa uma busca)
PURGE_DAYS = 7
DECK_SIZE = 100
FIRST_NAME = 'Cartas guardadas'


class FolderError(DeckError):
    """Problema que a tela mostra ao jogador."""


# ------------------------------------------------------------------ leitura
def card_key(card):
    return str(card.oracle_id) if card.oracle_id else 'n:' + fold(card.name)[:240]


def short(card):
    return card.name.split(' // ')[0]


def owned(player):
    """Pastas do jogador, a usada por ultimo primeiro; as "Rever" ficam no fim."""
    return Folder.objects.filter(owner=player, removed_at=None).order_by('review', F('used_at').desc(nulls_last=True), '-created_at')


def shared_with(player):
    """Pastas que os outros jogadores mostram ao grupo."""
    return Folder.objects.filter(shared=True, removed_at=None, owner__active=True, owner__is_bot=False).exclude(owner=player)


def find(player, folder_id):
    """A pasta, se este jogador pode ve-la (dele, ou mostrada ao grupo); senao None."""
    try:
        key = uuid.UUID(str(folder_id))
    except ValueError:
        return None
    if player is None:
        return None
    return Folder.objects.select_related('owner', 'commander', 'deck').filter(id=key, removed_at=None).filter(
        Q(owner=player) | Q(shared=True, owner__active=True, owner__is_bot=False)).first()


def mine(player, folder_id):
    """A pasta, so se for deste jogador. Pasta alheia responde igual a pasta que nao existe."""
    folder = find(player, folder_id)
    if folder is None or folder.owner_id != player.id:
        raise FolderError('Essa pasta não existe mais ou não é sua.')
    return folder


def cards_in(folder):
    """Queryset de Card da pasta, na ordem que o dono deixou."""
    return Card.objects.filter(folder_rows__folder=folder).order_by('folder_rows__position', 'folder_rows__id')


def folder_list(player):
    """Pastas do jogador para o seletor: leve, uma consulta."""
    rows = owned(player).annotate(total=Count('rows')).values('id', 'name', 'total', 'shared', 'review')
    return [{'id': str(row['id']), 'name': row['name'], 'count': row['total'], 'shared': row['shared'], 'review': row['review']} for row in rows]


def saved_map(player, card_ids):
    """{id da carta: [ids das pastas do jogador em que ela esta]}, por carta e nao por impressao."""
    cards = Card.objects.filter(id__in=card_ids).only('id', 'oracle_id', 'name')
    keys = {}
    for card in cards:
        keys.setdefault(card_key(card), []).append(card.id)
    found = {card_id: [] for ids in keys.values() for card_id in ids}
    names = list(keys)
    for row in FolderCard.objects.filter(folder__owner=player, folder__removed_at=None, key__in=names).order_by().values_list('key', 'folder_id'):
        for card_id in keys[row[0]]:
            found[card_id].append(str(row[1]))
    return found


# ------------------------------------------------------------------ pasta
def clean_name(value):
    name = ' '.join(str(value or '').split())[:60]
    if not name:
        raise FolderError('Dê um nome para a pasta.')
    return name


def link_from(player, data):
    """(comandante, deck) que a tela mandou. O deck pode ser de outra pessoa: e so uma referencia."""
    commander = deck = None
    if data.get('commander'):
        try:
            commander = Card.objects.filter(id=int(data['commander'])).first()
        except (TypeError, ValueError):
            commander = None
        if commander is None:
            raise FolderError('Não encontrei esse comandante.')
    if data.get('deck'):
        try:
            deck = Deck.visible().filter(id=uuid.UUID(str(data['deck'])), owner=player).first()
        except ValueError:
            deck = None
        if deck is None:
            raise FolderError('Esse deck não existe ou não é seu.')
    return commander, deck


def create(player, data):
    name = clean_name(data.get('name'))
    if Folder.objects.filter(owner=player, removed_at=None).count() >= MAX_FOLDERS:
        raise FolderError(f'Cada jogador pode ter até {MAX_FOLDERS} pastas. Apague alguma para criar outra.')
    if any(fold(other) == fold(name) for other in owned(player).values_list('name', flat=True)):
        raise FolderError('Você já tem uma pasta com esse nome.')
    commander, deck = link_from(player, data)
    return Folder.objects.create(owner=player, name=name, note=str(data.get('note') or '').strip()[:500],
                                 commander=commander, deck=deck, shared=data.get('shared') is True)


def edit(folder, player, data):
    name = clean_name(data.get('name'))
    if any(fold(other) == fold(name) for other in owned(player).exclude(id=folder.id).values_list('name', flat=True)):
        raise FolderError('Você já tem uma pasta com esse nome.')
    # Deck ja ligado que o dono depois arquivou continua ligado ate ele trocar
    if data.get('deck') and str(data['deck']) == str(folder.deck_id):
        commander, _none = link_from(player, dict(data, deck=None))
        deck = folder.deck
    else:
        commander, deck = link_from(player, data)
    if folder.review:       # continua ligada ao deck e so do dono
        deck, data = folder.deck, dict(data, shared=False)
    folder.name, folder.note = name, str(data.get('note') or '').strip()[:500]
    folder.commander, folder.deck, folder.shared = commander, deck, data.get('shared') is True
    folder.save(update_fields=['name', 'note', 'commander', 'deck', 'shared', 'updated_at'])
    return folder


def remove(folder):
    """Apaga a pasta, com volta por alguns dias. As apagadas ha mais tempo saem de vez."""
    now = timezone.now()
    Folder.objects.filter(owner_id=folder.owner_id, removed_at__lt=now - timedelta(days=PURGE_DAYS)).delete()
    Folder.objects.filter(id=folder.id).update(removed_at=now)


def restore(player, folder_id):
    try:
        with transaction.atomic():
            done = Folder.objects.filter(id=uuid.UUID(str(folder_id)), owner=player).exclude(removed_at=None).update(removed_at=None)
    except (ValueError, IntegrityError):        # ja nasceu outra "Rever" do mesmo deck
        done = 0
    if not done:
        raise FolderError('Não dá mais para trazer essa pasta de volta.')
    return Folder.objects.get(id=folder_id)


# ------------------------------------------------------------------ cartas
def ids_from(values, limit=MAX_IDS):
    if not isinstance(values, list) or len(values) > limit:
        raise FolderError('Lista de cartas inválida.')
    try:
        return list(dict.fromkeys(int(value) for value in values))
    except (TypeError, ValueError):
        raise FolderError('Lista de cartas inválida.')


def _touch(folder):
    now = timezone.now()
    Folder.objects.filter(id=folder.id).update(used_at=now, updated_at=now)


def put(folder, items):
    """Guarda cartas no fim da pasta. items: [(Card, anotacao)] . Retorna (entraram, ja estavam)."""
    with transaction.atomic():
        _touch(folder)      # escreve primeiro: dois toques ao mesmo tempo entram em fila no banco
        have = set(folder.rows.values_list('key', flat=True))
        last = folder.rows.aggregate(last=Max('position'))['last']
        position = 0 if last is None else last + 1
        fresh, repeated = [], []
        for card, note in items:
            key = card_key(card)
            if key in have:
                repeated.append(card)
                continue
            have.add(key)
            fresh.append(FolderCard(folder=folder, card=card, key=key, note=note[:200], position=position))
            position += 1
        if len(have) > MAX_CARDS:
            raise FolderError(f'Uma pasta guarda até {MAX_CARDS} cartas.')
        FolderCard.objects.bulk_create(fresh)
    return [row.card for row in fresh], repeated


def save_card(player, card_id, folder_id=None):
    """Um toque: guarda na pasta pedida ou na ultima usada. Sem nenhuma pasta, cria a primeira."""
    card = Card.objects.filter(id=card_id).first()
    if card is None:
        raise FolderError('Essa carta não está mais no catálogo.')
    if folder_id:
        folder = mine(player, folder_id)
    else:
        folder = owned(player).filter(review=False).first() or create(player, {'name': FIRST_NAME})
    added, _repeated = put(folder, [(card, '')])
    return folder, card, bool(added)


def review_folder(player, deck):
    """A pasta "Rever" do jogador para o deck, ou None."""
    if player is None or deck is None:
        return None
    return Folder.objects.filter(owner=player, deck=deck, review=True, removed_at=None).first()


def mark_review(player, game_id, card_id):
    """ "Rever depois", na mesa: guarda na pasta "Rever" do deck que o jogador usa nessa partida.
    Nada disso passa pela partida: nao ha registro nem aviso para os outros."""
    try:
        seat = GamePlayer.objects.select_related('deck').filter(game_id=uuid.UUID(str(game_id)), player=player).first()
    except ValueError:
        seat = None
    if seat is None:
        raise FolderError('Você não está nesta partida.')
    card = Card.objects.filter(id=card_id).first()
    if card is None:
        raise FolderError('Essa carta não está mais no catálogo.')
    folder = review_folder(player, seat.deck)
    if folder is None:
        try:
            with transaction.atomic():
                folder = Folder.objects.create(owner=player, deck=seat.deck, review=True, name=f'Rever: {seat.deck.name}'[:60])
        except IntegrityError:      # dois toques ao mesmo tempo
            folder = review_folder(player, seat.deck)
    added, _repeated = put(folder, [(card, '')])
    return folder, card, bool(added)


def drop_card(player, card_id, folder_id):
    """Tira a carta da pasta, qualquer que seja a impressao guardada."""
    folder = mine(player, folder_id)
    card = Card.objects.filter(id=card_id).first()
    if card is not None:
        folder.rows.filter(key=card_key(card)).delete()
    return folder


def pull(folder, card_ids):
    """Tira cartas e devolve o que e preciso para desfazer."""
    rows = list(folder.rows.filter(card_id__in=card_ids))
    folder.rows.filter(id__in=[row.id for row in rows]).delete()
    return [{'card': row.card_id, 'note': row.note, 'position': row.position} for row in rows]


def give_back(folder, items):
    """Desfaz `pull`: as cartas voltam para o lugar em que estavam, com a anotacao."""
    if not isinstance(items, list) or len(items) > MAX_IDS:
        raise FolderError('Pedido inválido.')
    try:
        wanted = {int(item['card']): (str(item.get('note') or '')[:200], max(0, int(item.get('position') or 0))) for item in items}
    except (TypeError, ValueError, KeyError, AttributeError):
        raise FolderError('Pedido inválido.')
    cards = Card.objects.in_bulk(list(wanted))
    with transaction.atomic():
        put(folder, [(cards[card_id], note) for card_id, (note, _position) in wanted.items() if card_id in cards])
        for card_id, (_note, position) in wanted.items():
            folder.rows.filter(card_id=card_id).update(position=position)
    return len(cards)


def transfer(player, source, card_ids, target_id, move):
    """Copia ou move cartas para outra pasta do jogador. Retorna (pasta, entraram, ja estavam, tiradas)."""
    target = mine(player, target_id)
    if target.id == source.id:
        raise FolderError('As cartas já estão nesta pasta.')
    if move and source.owner_id != player.id:
        raise FolderError('Só o dono pode tirar cartas desta pasta.')
    rows = source.rows.filter(card_id__in=card_ids).select_related('card')
    with transaction.atomic():
        added, repeated = put(target, [(row.card, row.note if source.owner_id == player.id else '') for row in rows])
        taken = pull(source, card_ids) if move else []
    return target, added, repeated, taken


def annotate(folder, card_id, note):
    note = ' '.join(str(note or '').split())[:200]
    if not folder.rows.filter(card_id=card_id).update(note=note):
        raise FolderError('Essa carta não está mais na pasta.')
    return note


def reorder(folder, card_ids):
    """Grava a ordem. Carta que a tela nao conhecia (entrou por outro aparelho) vai para o fim."""
    place = {card_id: index for index, card_id in enumerate(card_ids)}
    with transaction.atomic():
        rows = list(folder.rows.all())
        rows.sort(key=lambda row: (place.get(row.card_id, len(place)), row.position))
        for index, row in enumerate(rows):
            row.position = index
        FolderCard.objects.bulk_update(rows, ['position'], batch_size=200)


def paste(folder, text):
    """Lista colada, em qualquer formato que a importacao de deck le. As quantidades nao contam."""
    text = str(text or '')
    if not text.strip():
        raise FolderError('Cole a lista de cartas.')
    if len(text) > MAX_TEXT:
        raise FolderError('Essa lista é grande demais. Cole em partes.')
    reading = read_list(text)
    cards = [entry['card'] for entry in reading.entries + reading.side]
    added, repeated = put(folder, [(card, '') for card in cards]) if cards else ([], [])
    index = name_index()
    missing = [{'line': line.raw, 'near': index.suggest(line.name) if number < SUGGEST_FOR else []}
               for number, line in enumerate(reading.missing)]
    return added, repeated, missing


def as_text(folder):
    return ''.join(f'1 {name}\n' for name in cards_in(folder).values_list('name', flat=True))


# ------------------------------------------------------------------ levar para um deck
def _key(card):
    return card.oracle_id or fold(card.name)


class DeckPlan:
    """O que acontece com cada carta da pasta se ela entrar neste deck. Nao grava nada."""

    def __init__(self, deck, cards):
        self.deck = deck
        self.rows = list(deck.all_cards.select_related('card'))
        leaders = [card for card in (deck.commander, deck.partner_commander) if card]
        self.identity = set(calculate_color_identity(card_info(leaders[0]), card_info(leaders[1]) if len(leaders) > 1 else None))
        self.count = len(leaders) + sum(row.quantity for row in self.rows if row.board == DeckCard.MAIN)
        boards = {}
        for row in self.rows:
            boards.setdefault(_key(row.card), {})[row.board] = row.quantity
        lead = {_key(card) for card in leaders}
        status = legal_status(cards)
        self.items = {}
        for card in cards:
            here = boards.get(_key(card), {})
            single = copy_limit(card_info(card)) == 1
            problem, note = '', ''
            if _key(card) in lead:
                problem, note = 'comandante', 'É o comandante deste deck'
            elif DeckCard.MAIN in here and single:
                problem, note = 'repetida', 'Já está no deck'
            elif {c for c in (card.color_identity or '').upper() if c in 'WUBRG'} - self.identity:
                problem, note = 'cor', 'Fora da identidade de cor'
            elif status.get(card.id) == 'banned':
                problem, note = 'banida', 'Banida no Commander'
            elif status.get(card.id) == 'not_legal':
                problem, note = 'formato', 'Não vale no Commander'
            elif DeckCard.MAIN in here:
                note = f'O deck já tem {here[DeckCard.MAIN]}'
            else:
                side = next((board for board in DeckCard.SIDE_BOARDS if board in here), None)
                if side:
                    note = f'Já está no {BOARD_LABELS[side].lower()} deste deck'
            self.items[card.id] = {'problem': problem, 'note': note, 'maybe': DeckCard.MAYBEBOARD in here}


def own_deck(player, deck_id):
    try:
        deck = Deck.visible().select_related('commander', 'partner_commander').filter(
            id=uuid.UUID(str(deck_id)), owner=player).first()
    except ValueError:
        deck = None
    if deck is None:
        raise FolderError('Esse deck não existe ou não é seu.')
    return deck


def _locked(player, deck_id):
    """O deck com a trava de escrita ja tomada (dois cliques nao se cruzam)."""
    deck = own_deck(player, deck_id)
    Deck.objects.filter(id=deck.id).update(updated_at=timezone.now())
    return own_deck(player, deck_id)


def _store(deck, rows):
    main = [(card, quantity) for card, quantity, board in rows if board == DeckCard.MAIN]
    side = [row for row in rows if row[2] != DeckCard.MAIN]
    return store_deck(deck.owner, deck.name, deck.commander, deck.partner_commander, main, deck=deck, side=side)


def add_to_deck(player, folder, deck_id, card_ids, board, count, over=False):
    """Poe uma copia de cada carta escolhida no deck, ou nenhuma se algo nao couber.

    count: cartas que o deck tinha quando a janela abriu. Se mudou, a conta que a pessoa
    confirmou nao vale mais. over: ela confirmou que o deck passa de 100.
    """
    if board not in (DeckCard.MAIN, DeckCard.MAYBEBOARD):
        raise FolderError('Lista desconhecida.')
    cards = list(cards_in(folder).filter(id__in=card_ids))
    if not cards or len(cards) != len(card_ids):
        raise FolderError('Alguma carta não está mais na pasta. Recarregue a página.' if card_ids else 'Escolha pelo menos uma carta.')
    with transaction.atomic():
        deck = _locked(player, deck_id)
        plan = DeckPlan(deck, cards)
        if plan.count != count:
            raise FolderError('O deck mudou desde que esta janela abriu. Escolha o deck de novo.')
        for card in cards:
            item = plan.items[card.id]
            if board == DeckCard.MAIN and item['problem']:
                raise FolderError(f'{short(card)} não pode entrar: {item["note"].lower()}.')
            if board == DeckCard.MAYBEBOARD and item['maybe']:
                raise FolderError(f'{short(card)} já está no talvez deste deck.')
        if board == DeckCard.MAIN and plan.count + len(cards) > DECK_SIZE and over is not True:
            raise FolderError(f'O deck ficaria com {plan.count + len(cards)} cartas. Confirme para passar de {DECK_SIZE}.')
        rows = [(row.card, row.quantity, row.board) for row in plan.rows] + [(card, 1, board) for card in cards]
        deck, check = _store(deck, rows)
    return deck, check, cards


def take_back(player, deck_id, card_ids, board):
    """Desfaz `add_to_deck`: tira uma copia de cada carta que tinha entrado."""
    if board not in (DeckCard.MAIN, DeckCard.MAYBEBOARD):
        raise FolderError('Lista desconhecida.')
    keys = {_key(card) for card in Card.objects.filter(id__in=card_ids)}
    with transaction.atomic():
        deck = _locked(player, deck_id)
        rows = []
        for row in deck.all_cards.select_related('card'):
            hit = row.board == board and _key(row.card) in keys
            if hit:
                keys.discard(_key(row.card))
            rows.append((row.card, row.quantity - (1 if hit else 0), row.board))
        if keys:
            raise FolderError('O deck mudou depois disso. Tire as cartas pela página do deck.')
        return _store(deck, rows)
