"""Regras de deck usadas pela importação, pelo editor, pelo construtor e pela página do deck."""
import difflib
import re
import threading
import time
import unicodedata

from django.db import transaction
from django.db.models import Count, Max

from cards.models import Card
from engine.validators import is_background, validate_commander_deck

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


def revalidate(deck, deck_cards=None, save=True):
    """Confere o deck de novo com as regras e a lista de banidas de hoje.

    Guarda o resultado quando ele mudou (uma carta que foi banida depois de o
    deck ser salvo, por exemplo). Deck arquivado fica como estava.
    """
    if deck_cards is None:
        deck_cards = list(deck.cards.select_related('card'))
    check = check_cards(deck.commander, deck.partner_commander, [(dc.card, dc.quantity) for dc in deck_cards])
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
PRINT_FIELDS = ('id', 'name', 'set_code', 'image_normal', 'digital', 'is_variant', 'released_at', 'layout')


def print_order(row):
    """Menor = melhor impressão para usar quando o jogador não escolheu nenhuma."""
    released = row['released_at']
    return (
        not row['image_normal'], row['digital'], row['layout'] == 'reversible_card', row['is_variant'],
        -(released.toordinal() if released else 0), row['id'],
    )


def find_cards(wanted):
    """Acha as cartas de uma lista em poucas consultas.

    wanted: [(texto do nome, código da edição ou '')]. Retorna uma lista na mesma
    ordem com a Card escolhida (a impressão da edição pedida, quando existe) ou None.
    """
    index = name_index()
    names = [index.find(text) for text, _set in wanted]
    prints = {}
    known = {name for name in names if name}
    if known:
        for row in Card.objects.filter(name__in=known).order_by().values(*PRINT_FIELDS):
            prints.setdefault(row['name'], []).append(row)

    picked = []
    for name, (_text, set_code) in zip(names, wanted):
        rows = prints.get(name)
        if not rows:
            picked.append(None)
            continue
        code = (set_code or '').lower()
        in_set = [row for row in rows if code and row['set_code'].lower() == code]
        picked.append(min(in_set or rows, key=print_order)['id'])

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


def store_deck(owner, name, commander, partner, rows, deck=None, source=''):
    """Grava o deck inteiro de uma vez, ou nada. Retorna (deck, Check).

    rows: [(Card, quantidade)]; duas linhas da mesma carta somam. Com `deck`,
    troca o conteúdo de um deck que já existe (o dono é conferido por quem chama).
    Problemas de regra não impedem gravar: o deck fica marcado como pendente.
    """
    if commander is None:
        raise DeckError('Escolha o comandante do deck.')
    if partner is not None and partner.id == commander.id:
        partner = None
    # O Background sempre fica como segundo comandante
    if partner is not None and is_background(card_info(commander)) and not is_background(card_info(partner)):
        commander, partner = partner, commander

    rows = merge_rows(rows, skip=(commander, partner))
    check = check_cards(commander, partner, rows)
    name = (name or '').strip()[:100] or commander.name.split(' // ')[0][:100]

    with transaction.atomic():
        if deck is None:
            deck = Deck(owner=owner)
        else:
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
    return deck, check
