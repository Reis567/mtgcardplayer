"""Regras de deck usadas pela importação, pelo editor, pelo construtor e pela página do deck."""
import difflib
import re
import threading
import time
import unicodedata

from django.db import transaction
from django.db.models import Count, Max, Min

from cards import portugues, typo
from cards.models import Card
from engine.validators import (
    DECK_SECTIONS, SECTION_LABELS, calculate_color_identity, copy_limit, is_background, is_valid_commander,
    read_decklist, validate_commander_deck,
)

from .models import Deck, DeckCard

# Rótulo curto que aparece ao lado da carta com problema
MARKS = {
    'BANNED_CARD': 'Banida',
    'NOT_LEGAL_CARD': 'Não vale no Commander',
    'COLOR_IDENTITY_VIOLATION': 'Fora da cor',
    'SINGLETON_VIOLATION': 'Cópias demais',
    'INVALID_COMMANDER': 'Não pode comandar',
    'INVALID_PARTNER_COMMANDER': 'Não pode comandar',
}
# Erros que não são falta de carta: o deck está fora das regras, não só incompleto
COUNT_ERRORS = {'INVALID_CARD_COUNT'}

# BOARDS: listas laterais, guardadas com o deck e fora das 100 cartas
SIDE_BOARDS = DeckCard.SIDE_BOARDS
BOARD_LABELS = {DeckCard.MAIN: 'Deck', DeckCard.SIDEBOARD: 'Sideboard', DeckCard.MAYBEBOARD: 'Talvez'}
# Título de cada lista lateral no texto exportado (os nomes que os outros sites usam)
BOARD_HEADINGS = ((DeckCard.SIDEBOARD, 'Sideboard'), (DeckCard.MAYBEBOARD, 'Maybeboard'))


def legal_status(cards):
    """{id da carta: 'legal' | 'banned' | 'not_legal' | ''} no Commander.

    Vale a carta, não a impressão: uma tiragem de colecionador (borda dourada,
    por exemplo) vem como not_legal do Scryfall, mas a carta em si é válida.
    """
    cards = [card for card in cards if card]
    seen = {}
    oracle_ids = {card.oracle_id for card in cards if card.oracle_id}
    names = {card.name for card in cards if not card.oracle_id}
    if oracle_ids:
        rows = Card.objects.filter(oracle_id__in=oracle_ids).order_by().values_list('oracle_id', 'commander_legal').distinct()
        for key, status in rows:
            seen.setdefault(key, set()).add(status)
    if names:
        rows = Card.objects.filter(name__in=names, oracle_id__isnull=True).order_by().values_list('name', 'commander_legal').distinct()
        for key, status in rows:
            seen.setdefault(key, set()).add(status)

    def pick(statuses):
        return next((status for status in ('banned', 'legal', 'not_legal') if status in statuses), '')

    return {card.id: pick(seen.get(card.oracle_id or card.name, ())) for card in cards}


def card_info(card, status=''):
    """Carta no formato que o validador entende."""
    return {
        'name': card.name, 'type_line': card.type_line, 'oracle_text': card.oracle_text,
        'color_identity': card.color_identity, 'colors': card.colors, 'power': card.power,
        'oracle_id': card.oracle_id, 'commander_legal': status,
    }


TYPE_GROUPS = [
    ('creature', 'Criaturas'), ('instant', 'Mágicas instantâneas'), ('sorcery', 'Feitiços'),
    ('enchantment', 'Encantamentos'), ('artifact', 'Artefatos'), ('planeswalker', 'Planeswalkers'),
    ('land', 'Terrenos'), ('other', 'Outras'),
]


def type_group(type_line):
    """Em que bloco da lista a carta aparece (o mesmo critério da página do deck)."""
    lowered = (type_line or '').split(' // ')[0].lower()
    return next((group for group, _label in TYPE_GROUPS if group in lowered), 'other')


def card_payload(card, status=''):
    """Carta no formato que as telas de importar e de editar usam."""
    info = card_info(card, status)
    limit = copy_limit(info)
    return {
        'id': card.id,
        'name': card.name,
        'name_pt': portugues.name_pt(card),
        'type_line': card.type_line or '',
        'oracle_text': card.oracle_text or '',
        'mana_cost': card.mana_cost or '',
        'cmc': card.cmc or 0,
        'color_identity': ''.join(c for c in 'WUBRG' if c in (card.color_identity or '')),
        'image_small': card.image_small or '',
        'image_normal': card.image_normal or '',
        'set_code': card.set_code or '',
        'set_name': card.set_name or '',
        'group': type_group(card.type_line),
        'legal': status,
        'max': 0 if limit is None else limit,           # 0 = quantas quiser
        'can_command': is_valid_commander(info) or is_background(info),
    }


class Check:
    """Resultado da validação de um deck já com as cartas do catálogo."""

    def __init__(self, result, status):
        self.result = result
        self.status = status                    # id da carta -> legalidade
        self.is_valid = result.is_valid
        self.errors = result.errors
        self.messages = [error.message for error in result.errors]
        self.count = result.card_count
        self.color_identity = result.color_identity
        self.marks = {}                         # nome da carta -> [rótulos]
        for error in result.errors:
            label = MARKS.get(error.code)
            if label and error.card_name:
                labels = self.marks.setdefault(error.card_name, [])
                if label not in labels:
                    labels.append(label)

    @property
    def only_count(self):
        """O único problema é a quantidade de cartas."""
        return bool(self.errors) and all(error.code in COUNT_ERRORS for error in self.errors)

    def as_json(self):
        return {
            'valid': self.is_valid, 'count': self.count, 'identity': self.color_identity,
            'only_count': self.only_count, 'marks': self.marks,
            'errors': [{'code': error.code, 'message': error.message, 'card': error.card_name} for error in self.errors],
            'warnings': list(self.result.warnings),
        }


def check_cards(commander, partner, rows):
    """Valida comandante(s) e cartas. rows: [(Card, quantidade)]."""
    cards = [commander, partner] + [card for card, _quantity in rows]
    status = legal_status(cards)
    by_name = {card.name: card_info(card, status.get(card.id, '')) for card in cards if card}
    result = validate_commander_deck(
        [(quantity, card.name) for card, quantity in rows],
        commander.name, by_name.get, partner.name if partner else None,
    )
    return Check(result, status)


def side_marks(commander, partner, cards):
    """{id da carta: [avisos]} para cartas das listas laterais.

    Carta lateral não conta nas regras: banida ou fora da cor, ela só ganha um
    aviso leve, para o jogador saber antes de puxar para o deck.
    """
    cards = [card for card in cards if card]
    if not cards:
        return {}
    identity = set(calculate_color_identity(card_info(commander), card_info(partner) if partner else None))
    status = legal_status(cards)
    marks = {}
    for card in cards:
        labels = []
        if status.get(card.id) == 'banned':
            labels.append(MARKS['BANNED_CARD'])
        elif status.get(card.id) == 'not_legal':
            labels.append(MARKS['NOT_LEGAL_CARD'])
        if {color for color in (card.color_identity or '').upper() if color in 'WUBRG'} - identity:
            labels.append(MARKS['COLOR_IDENTITY_VIOLATION'])
        if labels:
            marks[card.id] = labels
    return marks


def revalidate(deck, deck_cards=None, save=True):
    """Confere o deck de novo com as regras e a lista de banidas de hoje.

    Guarda o resultado quando ele mudou (uma carta que foi banida depois de o
    deck ser salvo, por exemplo). Deck arquivado fica como estava.
    """
    if deck_cards is None:
        deck_cards = list(deck.cards.select_related('card'))
    check = check_cards(deck.commander, deck.partner_commander, [(dc.card, dc.quantity) for dc in deck_cards])
    if getattr(deck, 'ready', None) is not None:
        # PRONTOS: deck de loja joga como saiu de fabrica, mesmo com carta banida depois (ela so ganha o aviso)
        check.is_valid, check.errors, check.messages = True, [], []
    changed = deck.is_valid != check.is_valid or list(deck.validation_errors or []) != check.messages
    if save and changed and not deck.is_archived:
        # update() para não mexer em updated_at: o deck não foi editado
        Deck.objects.filter(pk=deck.pk).update(is_valid=check.is_valid, validation_errors=check.messages)
        deck.is_valid, deck.validation_errors = check.is_valid, check.messages
    check.changed = changed
    return check


# ------------------------------------------------------------------ nomes
_SLASHES = re.compile(r'\s*/{1,3}\s*')
_SPACES = re.compile(r'\s+')
_NOT_WORD = re.compile(r'[^a-z0-9]+')
_LETTERS = str.maketrans({
    '\u2019': "'", '\u2018': "'", '`': "'", '\u00b4': "'", '\u201c': '"', '\u201d': '"',
    '\u2013': '-', '\u2014': '-', '\u00e6': 'ae', '\u00c6': 'ae', '\u0153': 'oe', '\u00f8': 'o', '\u00df': 'ss',
})


def fold(text):
    """Nome sem acento, em minúsculas e com um só jeito de escrever aspas, espaços e '//'.

    "Lim-Dul's Vault" e "lim-dûl’s  vault" viram a mesma coisa; "Fire/Ice" e "Fire /// Ice" também.
    """
    text = unicodedata.normalize('NFKD', (text or '').translate(_LETTERS))
    text = ''.join(ch for ch in text if not unicodedata.combining(ch)).lower()
    return _SPACES.sub(' ', _SLASHES.sub(' // ', text)).strip()


class NameIndex:
    """Todos os nomes do catálogo em memória, para achar carta sem varrer a tabela.

    Acha pelo nome inteiro ou só pela face da frente de uma carta de duas faces.
    Nada de "contém": o que não casar volta como não encontrado, com sugestões.
    """

    def __init__(self, names):
        self.full, self.front = {}, {}
        for name in sorted(names):
            key = fold(name)
            self.full.setdefault(key, name)
        for key, name in self.full.items():
            if ' // ' in key:
                self.front.setdefault(key.split(' // ')[0], name)
        self._loose = None

    def find(self, text):
        """Nome do catálogo para o texto, ou None."""
        key = fold(text)
        return self.full.get(key) or self.front.get(key)

    def loose(self):
        if self._loose is None:
            self._loose = {}
            for source in (self.front, self.full):
                for key, name in source.items():
                    self._loose[_NOT_WORD.sub('', key)] = name
        return self._loose

    def suggest(self, text, limit=3):
        """Nomes parecidos, para o jogador escolher (nunca são usados sozinhos)."""
        key = fold(text)
        if len(key) < 3:
            return []
        found = []

        def add(name):
            if name and name not in found:
                found.append(name)

        add(self.loose().get(_NOT_WORD.sub('', key)))       # só a pontuação muda
        slack = max(3, len(key) // 4)
        for source in (self.full, self.front):
            near = [other for other in source if abs(len(other) - len(key)) <= slack]
            for other in difflib.get_close_matches(key, near, n=limit, cutoff=0.74):
                add(source[other])
        if len(found) < limit and len(key) >= 4:
            starts = sorted((other for other in self.full if other.startswith(key)), key=len)
            for other in starts[:limit]:
                add(self.full[other])
        return found[:limit]

    def search(self, text, limit=60):
        """Nomes que batem com o que foi digitado: começo do nome, começo de palavra, depois meio."""
        key = fold(text)
        if len(key) < 2:
            return []
        starts, words, inside = [], [], []
        spaced = ' ' + key
        for other, name in self.full.items():
            at = other.find(key)
            if at < 0:
                continue
            if at == 0:
                starts.append(name)
            elif spaced in other:
                words.append(name)
            else:
                inside.append(name)
        for group in (starts, words, inside):
            group.sort(key=lambda name: (len(name), name))
        return (starts + words + inside)[:limit]


def catalog_name(text):
    """Nome do catálogo para o texto: em inglês e, se não existir, em português.

    Dois nomes iguais em português ficam sem resposta: quem escolhe é o jogador."""
    name = name_index().find(text)
    if name is None:
        same = portugues.exact_en(text)
        name = name_index().find(same[0]) if len(same) == 1 else None
    return name


def suggest_names(text, limit=3):
    """Nomes parecidos, nas duas línguas, para o jogador escolher."""
    near = [name_index().find(name) for name in [*portugues.exact_en(text), *typo.closest(text, limit)]]
    near += name_index().suggest(text, limit)
    if len(near) < limit:
        near += [name_index().find(row[3]) for row in portugues.names().near(text, limit)]
    return [name for name in dict.fromkeys(near) if name][:max(limit, 1)]


CHECK_EVERY = 60        # segundos entre conferências do catálogo
_names_lock = threading.Lock()
_names = {'index': None, 'signature': None, 'checked': 0.0}


def _names_signature():
    stats = Card.objects.aggregate(total=Count('id'), newest=Max('id'))
    return (stats['total'], stats['newest'])


def name_index():
    """Índice de nomes pronto. É refeito quando o catálogo ganha ou perde cartas."""
    now = time.time()
    if _names['index'] is not None and now - _names['checked'] < CHECK_EVERY:
        return _names['index']
    with _names_lock:
        signature = _names_signature()
        if _names['index'] is None or signature != _names['signature']:
            names = Card.objects.order_by().values_list('name', flat=True).distinct()
            _names.update(index=NameIndex(names), signature=signature)
        _names['checked'] = time.time()
        return _names['index']


def forget_names():
    """Joga o índice fora (os testes trocam o catálogo a cada caso)."""
    _names.update(index=None, signature=None, checked=0.0)


# -------------------------------------------------------------- impressões
PRINT_FIELDS = ('id', 'name', 'set_code', 'image_normal', 'digital', 'is_variant', 'released_at', 'layout', 'scryfall_id')


def print_order(row):
    """Menor = melhor impressão para usar quando o jogador não escolheu nenhuma."""
    released = row['released_at']
    return (
        not row['image_normal'], row['digital'], row['layout'] == 'reversible_card', row['is_variant'],
        -(released.toordinal() if released else 0), row['id'],
    )


def find_cards(wanted):
    """Acha as cartas de uma lista em poucas consultas.

    wanted: [(texto do nome, código da edição ou '')], com um terceiro item opcional:
    o código da impressão exata, que o texto exportado daqui traz. Retorna uma lista
    na mesma ordem com a Card escolhida (a impressão pedida, quando existe) ou None.
    """
    wanted = [(tuple(item) + ('', ''))[:3] for item in wanted]
    names = [catalog_name(text) for text, _set, _code in wanted]
    prints = {}
    known = {name for name in names if name}
    if known:
        for row in Card.objects.filter(name__in=known).order_by().values(*PRINT_FIELDS):
            prints.setdefault(row['name'], []).append(row)

    picked = []
    for name, (_text, set_code, print_code) in zip(names, wanted):
        rows = prints.get(name)
        if not rows:
            picked.append(None)
            continue
        code = (set_code or '').lower()
        in_set = [row for row in rows if code and row['set_code'].lower() == code]
        exact = [row for row in rows if print_code and row['scryfall_id'].hex.startswith(print_code.lower())]
        picked.append(min(exact or in_set or rows, key=print_order)['id'])

    cards = Card.objects.in_bulk({card_id for card_id in picked if card_id})
    return [cards.get(card_id) if card_id else None for card_id in picked]


# ------------------------------------------------------------------ gravar
class DeckError(Exception):
    """Problema que impede gravar o deck; a mensagem vai para o jogador."""


def merge_rows(rows, skip=()):
    """Junta linhas da mesma carta somando as quantidades. rows: [(Card, quantidade)].

    A primeira impressão que aparece é a que fica. `skip`: cartas que não entram
    (os comandantes, que ficam fora das 99).
    """
    def key(card):
        return card.oracle_id or fold(card.name)

    skipped = {key(card) for card in skip if card}
    merged = {}
    for card, quantity in rows:
        if key(card) in skipped or quantity <= 0:
            continue
        if key(card) in merged:
            merged[key(card)][1] += quantity
        else:
            merged[key(card)] = [card, quantity]
    return [(card, min(quantity, 99)) for card, quantity in merged.values()]


def arrange(commander, partner, rows):
    """Deixa o deck na forma em que é gravado: comandantes fora das 99 e linhas repetidas somadas."""
    if commander is None:
        raise DeckError('Escolha o comandante do deck.')
    if partner is not None and (partner.oracle_id or partner.name) == (commander.oracle_id or commander.name):
        partner = None
    # O Background sempre fica como segundo comandante
    if partner is not None and is_background(card_info(commander)) and not is_background(card_info(partner)):
        commander, partner = partner, commander
    return commander, partner, merge_rows(rows, skip=(commander, partner))


def rows_from_payload(data):
    """(comandante, parceiro, [(Card, quantidade)]) a partir dos ids que a tela manda."""
    if not isinstance(data, dict):
        raise DeckError('Pedido inválido.')

    def as_id(value):
        try:
            return int(value)
        except (TypeError, ValueError):
            return None

    items = data.get('cards') or []
    if not isinstance(items, list) or len(items) > 400:
        raise DeckError('Lista de cartas inválida.')
    quantities = {}
    for item in items:
        try:
            card_id, quantity = int(item.get('id')), int(item.get('qty', 1))
        except (TypeError, ValueError, AttributeError):
            raise DeckError('Lista de cartas inválida.')
        if quantity > 0:
            quantities[card_id] = min(quantities.get(card_id, 0) + quantity, 99)

    commander_id, partner_id = as_id(data.get('commander')), as_id(data.get('partner'))
    cards = Card.objects.in_bulk(set(quantities) | {card_id for card_id in (commander_id, partner_id) if card_id})
    if commander_id not in cards:
        raise DeckError('Escolha o comandante do deck.')
    if partner_id and partner_id not in cards:
        raise DeckError('Não encontrei o segundo comandante. Escolha de novo.')
    if any(card_id not in cards for card_id in quantities):
        raise DeckError('Alguma carta da lista não existe mais no catálogo. Recarregue a página.')
    return cards[commander_id], cards.get(partner_id), [(cards[card_id], quantity) for card_id, quantity in quantities.items()]


def merge_side(side):
    """Listas laterais na forma em que são gravadas. side: [(Card, quantidade, lista)].

    Linhas da mesma carta na mesma lista somam; o que vier com lista desconhecida
    ou sem quantidade fica de fora. Aqui não há regra de formato: a carta pode ser
    o comandante, estar também na principal ou fora da cor.
    """
    merged = {}
    for card, quantity, board in side or ():
        if board not in SIDE_BOARDS or quantity <= 0:
            continue
        key = (board, card.oracle_id or fold(card.name))
        if key in merged:
            merged[key][1] += quantity
        else:
            merged[key] = [card, quantity, board]
    return [(card, min(quantity, 99), board) for card, quantity, board in merged.values()]


def side_from_payload(data):
    """[(Card, quantidade, lista)] das listas laterais que a tela manda, ou None se ela não mandou."""
    if not isinstance(data, dict) or data.get('side') is None:
        return None
    items = data['side']
    if not isinstance(items, list) or len(items) > 600:
        raise DeckError('Lista lateral inválida.')
    wanted = []
    for item in items:
        try:
            card_id, quantity, board = int(item.get('id')), int(item.get('qty', 1)), item.get('board')
        except (TypeError, ValueError, AttributeError):
            raise DeckError('Lista lateral inválida.')
        if board not in SIDE_BOARDS:
            raise DeckError('Lista lateral inválida.')
        if quantity > 0:
            wanted.append((card_id, quantity, board))
    cards = Card.objects.in_bulk({card_id for card_id, _quantity, _board in wanted})
    if any(card_id not in cards for card_id, _quantity, _board in wanted):
        raise DeckError('Alguma carta da lista não existe mais no catálogo. Recarregue a página.')
    return merge_side([(cards[card_id], quantity, board) for card_id, quantity, board in wanted])


def store_deck(owner, name, commander, partner, rows, deck=None, source='', side=None):
    """Grava o deck inteiro de uma vez, ou nada. Retorna (deck, Check).

    rows: [(Card, quantidade)]; duas linhas da mesma carta somam. Com `deck`,
    troca o conteúdo de um deck que já existe (o dono é conferido por quem chama).
    Problemas de regra não impedem gravar: o deck fica marcado como pendente.

    side: [(Card, quantidade, lista)] do sideboard e do maybeboard. None deixa as
    listas laterais do deck como estão; uma lista (mesmo vazia) troca as duas.
    As laterais não entram na conferência das regras.
    """
    commander, partner, rows = arrange(commander, partner, rows)
    if side is not None:
        side = merge_side(side)
    check = check_cards(commander, partner, rows)
    name = (name or '').strip()[:100] or commander.name.split(' // ')[0][:100]

    with transaction.atomic():
        if deck is None:
            deck = Deck(owner=owner)
        else:
            from .versions import keep_before
            keep_before(deck)
            deck.cards.all().delete()
        deck.name = name
        deck.commander = commander
        deck.partner_commander = partner
        deck.color_identity = check.color_identity
        deck.raw_decklist = source or '\n'.join('%d %s' % (quantity, card.name) for card, quantity in rows)
        deck.is_valid = check.is_valid
        deck.validation_errors = check.messages
        deck.save()
        DeckCard.objects.bulk_create([DeckCard(deck=deck, card=card, quantity=quantity) for card, quantity in rows])
        if side is not None:
            deck.side_cards.delete()
            DeckCard.all_boards.bulk_create([
                DeckCard(deck=deck, card=card, quantity=quantity, board=board) for card, quantity, board in side])
        if not check.is_valid:
            # Quem estava com ele escolhido numa sala de espera volta a escolher
            from lobby.models import LobbyPlayer
            LobbyPlayer.objects.filter(deck=deck, lobby__status='waiting').update(deck=None, is_ready=False)
    return deck, check


def move_card(deck, row_id, board):
    """Manda uma carta do deck (todas as cópias) para outra lista. Retorna (carta, Check ou None).

    É o botão de mover da página do deck. Quando a lista principal muda, o deck é
    conferido de novo na hora e o resultado fica gravado; entre as duas laterais
    nada é conferido. A carta que já está na lista de destino soma as cópias, a
    não ser que ali só caiba uma.
    """
    if board not in BOARD_LABELS:
        raise DeckError('Lista desconhecida.')
    with transaction.atomic():
        row = deck.all_cards.select_related('card').filter(id=row_id).first()
        if row is None:
            raise DeckError('Essa carta não está mais nesta lista. Recarregue a página.')
        card, source = row.card, row.board
        if source == board:
            return card, None
        short = card.name.split(' // ')[0]
        if DeckCard.MAIN in (source, board):
            from .versions import keep_before
            keep_before(deck)

        def key(other):
            return other.oracle_id or fold(other.name)

        if board == DeckCard.MAIN and key(card) in {key(leader) for leader in (deck.commander, deck.partner_commander) if leader}:
            raise DeckError('%s já é comandante deste deck.' % short)
        there = next((other for other in deck.board_cards(board).select_related('card') if key(other.card) == key(card)), None)
        if there is not None:
            if copy_limit(card_info(card)) == 1:
                raise DeckError('%s já está %s.' % (short, 'no deck' if board == DeckCard.MAIN else 'no ' + BOARD_LABELS[board].lower()))
            if there.quantity + row.quantity > 99:
                raise DeckError('Não cabem mais de 99 cópias de %s numa lista.' % short)
            there.quantity += row.quantity
            there.save(update_fields=['quantity'])
            row.delete()
        else:
            row.board = board
            row.save(update_fields=['board'])

        check = None
        if DeckCard.MAIN in (source, board):
            main = list(deck.cards.select_related('card').order_by('card__name'))
            check = check_cards(deck.commander, deck.partner_commander, [(dc.card, dc.quantity) for dc in main])
            deck.raw_decklist = '\n'.join('%d %s' % (dc.quantity, dc.card.name) for dc in main)
            deck.is_valid, deck.validation_errors = check.is_valid, check.messages
            if not check.is_valid:
                # Quem estava com ele escolhido numa sala de espera volta a escolher
                from lobby.models import LobbyPlayer
                LobbyPlayer.objects.filter(deck=deck, lobby__status='waiting').update(deck=None, is_ready=False)
        deck.save()     # a lista mudou: o deck sobe na ordem dos editados
    return card, check


# ------------------------------------------------------------ ler uma lista
class Reading:
    """Lista colada já conferida com o catálogo."""

    def __init__(self):
        self.name = ''
        self.entries = []       # [{'card', 'qty', 'section', 'lines'}] do deck, uma por carta
        self.side = []          # o mesmo para sideboard e maybeboard ('section' diz qual), fora das 100
        self.missing = []       # linhas (DeckLine) do deck ou das laterais que não existem no catálogo
        self.outside = []       # [(seção, rótulo, [DeckLine])] que não são guardadas (Companion)
        self.ignored = []       # títulos de categoria e linhas que não são carta

    @property
    def commanders(self):
        return [entry['card'] for entry in self.entries if entry['section'] == 'commander']

    @property
    def rows(self):
        return [(entry['card'], entry['qty']) for entry in self.entries]

    @property
    def side_rows(self):
        """[(Card, quantidade, lista)] das listas laterais."""
        return [(entry['card'], entry['qty'], entry['section']) for entry in self.side]


def read_list(text, fixes=None):
    """Lê a lista de qualquer um dos formatos aceitos e procura cada carta no catálogo.

    fixes: {número da linha: nome certo, ou '' para deixar a linha de fora}, as
    correções que o jogador fez para as linhas não encontradas.
    """
    parsed = read_decklist(text)
    fixes = {str(key): value for key, value in (fixes or {}).items()}
    reading = Reading()
    reading.name = parsed.name
    reading.ignored = list(parsed.ignored)

    index = name_index()
    lines, wanted = [], []
    outside = {}
    for line in parsed.lines:
        if line.section not in DECK_SECTIONS and line.section not in SIDE_BOARDS:
            outside.setdefault(line.section, []).append(line)
            continue
        fix = fixes.get(str(line.line))
        if fix is not None:
            if not str(fix).strip():
                reading.ignored.append(line.raw)
                continue
            lines.append(line)
            wanted.append((str(fix), ''))
        elif line.alt_name and index.find(line.alt_name):
            lines.append(line)
            wanted.append((line.alt_name, '', line.print_code))      # o "(xxx)" fazia parte do nome
        else:
            lines.append(line)
            wanted.append((line.name, line.set_code, line.print_code))

    by_key = {}
    for line, card in zip(lines, find_cards(wanted)):
        if card is None:
            reading.missing.append(line)
            continue
        # A mesma carta pode estar no deck e numa lista lateral: cada lista soma as suas linhas
        board = line.section if line.section in SIDE_BOARDS else 'main'
        key = (board, card.oracle_id or fold(card.name))
        entry = by_key.get(key)
        if entry is None:
            entry = by_key[key] = {'card': card, 'qty': 0, 'section': board, 'lines': 0}
            (reading.side if board in SIDE_BOARDS else reading.entries).append(entry)
        entry['qty'] += line.quantity
        entry['lines'] += 1
        if line.section == 'commander':
            entry['section'] = 'commander'
    reading.outside = [(section, SECTION_LABELS.get(section, section.capitalize()), found)
                       for section, found in outside.items()]
    return reading


def search_cards(text, limit=20, commanders=False):
    """Cartas cujo nome bate com o texto, as mais jogadas primeiro. Uma por nome."""
    index = name_index()
    names = [name for name in index.search(text, limit=120) if not name.startswith('A-')]
    # Em português: 0 é o nome exato, 1 começa com o texto, 2 e 3 têm o texto no meio
    close = {}
    for group, name in portugues.names_en(text, limit=120):
        name = index.find(name)
        if name and not name.startswith('A-'):
            close.setdefault(name, group)
    names += [name for name in close if name not in set(names)]
    maybe = not names
    if maybe:           # ninguem com esse nome: os parecidos, para a tela dizer "Você quis dizer"
        names = [name for name in map(index.find, typo.closest(text, 5)) if name]
        close = {name: 0 for name in names[:1]}
    if not names:
        return []
    place = {name: position for position, name in enumerate(names)}
    ranks = dict(Card.objects.filter(name__in=names).order_by().values('name').annotate(
        rank=Min('edhrec_rank')).values_list('name', 'rank'))
    starts = fold(text)
    names.sort(key=lambda name: (
        fold(name) != starts and close.get(name) != 0,
        not fold(name).startswith(starts) and close.get(name, 9) > 1, ranks.get(name) is None, ranks.get(name) or 0,
        place[name]))
    cards, seen = [], set()
    for card in find_cards([(name, '') for name in names[:limit * 3]]):
        # "Sol Ring // Sol Ring" (impressão reversível) é a mesma carta que "Sol Ring"
        key = card.oracle_id or card.name if card else None
        if card and key not in seen:
            seen.add(key)
            cards.append(card)
    status = legal_status(cards)
    results = [card_payload(card, status.get(card.id, '')) for card in cards]
    if maybe:
        for card in results:
            card['maybe'] = True
    if commanders:
        results = [card for card in results if card['can_command']]
    # O que não vale no formato (planos, esquemas, cartas de brincadeira) vai para o fim
    results.sort(key=lambda card: card['legal'] == 'not_legal')
    return results[:limit]


def printings(card):
    """Todas as impressões da carta, da mais nova para a mais antiga, para escolher a arte."""
    same = Card.objects.filter(oracle_id=card.oracle_id) if card.oracle_id else Card.objects.filter(name=card.name)
    rows = list(same.order_by().values(
        'id', 'name', 'set_code', 'set_name', 'released_at', 'image_small', 'image_normal', 'is_variant', 'digital'))
    rows.sort(key=lambda row: (-(row['released_at'].toordinal() if row['released_at'] else 0), row['set_code'], row['id']))
    return [{
        'id': row['id'], 'name': row['name'], 'set_code': row['set_code'] or '', 'set_name': row['set_name'] or '',
        'year': row['released_at'].year if row['released_at'] else None,
        'image_small': row['image_small'] or '', 'image_normal': row['image_normal'] or '',
        'variant': row['is_variant'], 'digital': row['digital'],
    } for row in rows if row['image_normal'] or row['id'] == card.id]


# ------------------------------------------------------------------ exportar
_SET_CODE = re.compile(r'^[A-Za-z0-9]{2,6}$')


def deck_text(deck, deck_cards=None, commander=True, sections=True, sets=True, exact=False, side=True,
              side_cards=None):
    """O deck em texto, do jeito que a importação daqui lê de volta igual.

    commander: os comandantes entram na lista. sections: eles vêm sob o título
    "Commander" e o resto sob "Deck" (formato do Arena). sets: cada linha traz a
    edição, "(CMM)". exact: quando só a edição não basta para voltar na mesma
    arte, a linha traz também "^arte:código^", que só a importação daqui entende.
    side: as listas laterais vão no fim, cada uma sob o seu título ("Sideboard",
    "Maybeboard"), que é o que diz à importação que elas ficam fora das 100.
    """
    if deck_cards is None:
        deck_cards = list(deck.cards.select_related('card').order_by('card__name'))
    if not side:
        side_cards = []
    elif side_cards is None:
        side_cards = list(deck.side_cards.select_related('card').order_by('card__name'))
    leaders = [(1, card) for card in (deck.commander, deck.partner_commander) if card] if commander else []
    main = [(deck_card.quantity, deck_card.card) for deck_card in deck_cards]
    boards = [(heading, [(deck_card.quantity, deck_card.card) for deck_card in side_cards if deck_card.board == board])
              for board, heading in BOARD_HEADINGS]

    def edition(card):
        return card.set_code if sets and _SET_CODE.match(card.set_code or '') else ''

    codes = {}
    if exact:
        entries = leaders + main + [entry for _heading, rows in boards for entry in rows]
        back = find_cards([(card.name, edition(card)) for _quantity, card in entries])
        codes = {card.id: card.scryfall_id.hex[:8]
                 for (_quantity, card), found in zip(entries, back) if found is None or found.id != card.id}

    def line(quantity, card):
        text = '%d %s' % (quantity, card.name)
        if edition(card):
            text += ' (%s)' % edition(card).upper()
        if card.id in codes:
            text += ' ^arte:%s^' % codes[card.id]
        return text

    leader_lines = [line(quantity, card) for quantity, card in leaders]
    main_lines = [line(quantity, card) for quantity, card in main]
    if leader_lines and sections:
        blocks = ['Commander'] + leader_lines + ['', 'Deck'] + main_lines
    else:
        blocks = leader_lines + main_lines
    for heading, rows in boards:
        if rows:
            blocks += ['', heading] + [line(quantity, card) for quantity, card in rows]
    return '\n'.join(blocks) + '\n'
