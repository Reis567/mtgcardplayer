"""MEDICO: a lista do deck lida uma vez, com tudo o que os exames e a receita perguntam de cada carta.

Funcao, sinergia, popularidade e preco vem do indice de cards.synergy; quanto cada carta e usada
com o comandante, de cards.deckplan (dados de uso guardados). Nada aqui espera a rede: o que nao
esta guardado e pedido em segundo plano e a pagina diz que esta buscando.
"""
import re
from collections import Counter

from django.db.models import Min

from cards import commanders, deckplan, played, similar
from cards import synergy as S
from cards.models import Card
from decks.builder import land_colors
from decks.models import DeckCard
from decks.views import cost_pips, is_land_card
from engine.assist.sources import read_card

ROLES = ('ramp', 'draw', 'removal', 'wipe', 'protection')
_TAPPED = re.compile(r'enters(?: the battlefield)? tapped(?![^.\n]*\bunless\b)', re.I)
_TAPPED_MAYBE = re.compile(r'\bunless\b|\bif you (?:control|don\'t|do not)|you may (?:pay|reveal)|opponents? controls?', re.I)

# Formas de ganhar: (chave, rotulo, padrao no texto normalizado)
WINS = (
    ('alt', 'Vence sem combate', re.compile(
        r'you win the game|repeat this process|(target|each|that) (player|opponent)s? loses? the game|(opponents|players) lose the game')),
    ('team', 'Time inteiro mais forte', None),
    ('combat', 'Combate ou turno extra', re.compile(
        r'additional combat phase|take an extra turn|creatures you control (gain|have) [^.\n]*(double strike|trample|infect)')),
    ('drain', 'Dano ou perda de vida em todos', re.compile(
        r'(whenever|at the beginning)[^.\n]{0,170}(each opponent loses|(deals?|damage)[^.\n]{0,30} to (each opponent|each player|any target)|target (player|opponent) loses)'
        r'|each opponent loses (x|half|life equal|that much)')),
    ('poison', 'Veneno', re.compile(r'\binfect\b|\btoxic\b|poison counter')),
    ('mill', 'Esvaziar a biblioteca', re.compile(r'(each|target) (opponent|player) mills? (x|half|ten|\d{2}|that many)|(opponent|player) mills? [^.\n]*(each|every)')),
)
_WINS_TEXT = {key: pattern for key, _label, pattern in WINS}


# O indice le a funcao pelo texto e deixa passar alguns jeitos de escrever; aqui a mesma correcao vale
# para as cartas do deck e para as dos decks do comandante, entao a comparacao continua justa.
_MORE_ROLES = (
    ('protection', re.compile(
        r'enchanted (creature|permanent)[^.\n]{0,60}\bha(s|ve)\b[^.\n]{0,40}(hexproof|shroud|indestructible|protection from)'
        r'|target (creature|permanent|artifact|enchantment|commander)[^.\n]{0,40} gains? [^.\n]{0,40}(hexproof|indestructible|protection from|shroud)'
        r'|\b(\w+ )?\w+s you control (have|gain) [^.\n]{0,40}(hexproof|shroud|indestructible)'
        r'|(target|up to \w+ target) [^.\n]{0,40}you control phases? out')),
    ('draw', re.compile(r'draws? (two|three|x) additional cards|draws? an additional card')),
    ('wipe', re.compile(
        r'creatures (your opponents control|target (player|opponent) controls) get -(\d+|x)/-(\d+|x)'
        r'|(destroy|exile) (those|each of those) creatures|each creature with mana value [^.\n]{0,40} loses all abilities')),
)
_AURA_REMOVAL = re.compile(
    r"enchanted (creature|permanent|artifact)[^.\n]{0,90}(loses all|can't attack|is an? )|enchanted (creature|permanent) is an? ")


def fix_roles(roles, text, type_line):
    """As funcoes do indice mais o que o texto da carta mostra e ele nao marcou."""
    roles = list(roles)
    for role, pattern in _MORE_ROLES:
        if role not in roles and pattern.search(text):
            roles.append(role)
    if 'Aura' in (type_line or '') and 'removal' not in roles and _AURA_REMOVAL.search(text) \
            and 'creature you control' not in text and 'protection' not in roles:
        roles.append('removal')
    if 'wipe' in roles and 'removal' in roles:
        roles.remove('removal')
    return roles


_USEFUL_LAND = re.compile(
    r'^(this land|~|[^.\n]{2,60}) enters( the battlefield)? tapped\.?$|^\{t\}: add [^.\n]*\.?( ~ deals 1 damage to you\.)?$'
    r'|^when (this land|~|[^,\n]{2,60}) enters( the battlefield)?, (you gain 1 life|scry 1|surveil 1|sacrifice it unless [^.]*)\.?$'
    r'|^as (this land|~|[^,\n]{2,60}) enters( the battlefield)?, choose a color[^.\n]*\.?$')


def only_mana(card):
    """O terreno so faz mana (no maximo ganha 1 de vida ou olha 1 carta ao entrar)."""
    text = re.sub(r'\([^)]*\)', '', card.oracle_text or '').lower()
    lines = [line.strip() for line in text.split('\n') if line.strip()]
    return all(_USEFUL_LAND.match(line) for line in lines) and ' // ' not in (card.type_line or '')


def entry_for(card):
    """O comandante no indice de comandantes, ou None."""
    if card is None:
        return None
    index = commanders.get_index()
    name = card.name.lower()
    return index['by_id'].get(card.id) or index['by_name'].get(name) or index['by_name'].get(name.split(' // ')[0])


def tapped(card):
    """'sempre', 'as vezes' ou '' : como o terreno entra."""
    text = (card.oracle_text or '')
    for sentence in re.split(r'(?<=\.)\s|\n', text):
        if _TAPPED.search(sentence) or re.search(r'enters(?: the battlefield)? tapped', sentence, re.I):
            return 'as vezes' if _TAPPED_MAYBE.search(text) else 'sempre'
    return ''


def mana_made(found, identity):
    return ''.join(c for c in 'WUBRG' if c in identity and any(c in option.mana for option in found.options))


class Item:
    """Uma carta da lista principal."""

    def __init__(self, card, quantity, identity, record, roles=(), use=None, gain=None, strength=0.0, why=(), traits=0):
        self.card, self.qty, self.record = card, quantity, record
        self.name = card.name
        self.short = card.name.split(' // ')[0]
        self.key = str(card.oracle_id or self.short.lower())
        self.type_line = (card.type_line or '').split(' // ')[0]
        self.land = is_land_card(card)
        self.basic = 'basic' in self.type_line.lower() and self.land
        self.cmc = int(card.cmc or 0)
        self.back_land = not self.land and 'Land' in (card.back_face_type_line or (card.type_line or '').partition(' // ')[2])
        self.roles = list(roles)
        self.use, self.gain = use, gain
        self.strength, self.why = strength, list(why)
        self.traits = traits
        self.colors = land_colors(card.type_line, card.oracle_text, identity) if self.land else ''
        self.makes = ''
        self.tapped = tapped(card) if self.land and not self.basic else ''
        self.text = commanders.rules_text(card.name, card.oracle_text)
        if not self.land:
            self.roles = fix_roles(self.roles, self.text, self.type_line)
        if not self.land and 'ramp' in self.roles and 'add' in self.text:
            found = read_card(card.name, card.type_line or '', card.oracle_text or '', {'identity': identity})
            self.makes = mana_made(found, identity)

    @property
    def percent(self):
        return played.percent(self.use) if self.use is not None else None


class Lista:
    """O deck, os comandantes e o plano do comandante (dados de uso), prontos para examinar."""

    def __init__(self, deck, budget=None):
        self.deck = deck
        self.leaders = [card for card in (deck.commander, deck.partner_commander) if card]
        self.identity = ''.join(c for c in 'WUBRG' if any(c in (card.color_identity or '') for card in self.leaders))
        self.short = ' + '.join(card.name.split(' // ')[0].split(',')[0] for card in self.leaders)
        self.index = S.get_index()
        self.plan = None
        entry = entry_for(deck.commander)
        partner = entry_for(deck.partner_commander)
        if self.index is not None and entry is not None:
            self.plan = deckplan.Plan(self.index, entry, partner, budget=budget)

        rows = [(row.card, row.quantity) for row in
                deck.all_cards.filter(board=DeckCard.MAIN).select_related('card').order_by('card__name')]
        records = S.lookup(self.index, [card.name for card, _q in rows]) if self.index else {}
        used = {}
        if self.plan and self.plan.data:
            # O uso de cada carta sem o teto de preco: a carta cara que ja esta no deck continua conhecida
            for record, use, gain, _decks, tag in played.commander_cards(
                    self.index, self.plan.data, self.plan.mask, self.plan.skip):
                used[record[S.R_ID]] = (use, gain, tag)
        traits = (self.index or {}).get('traits') or {}
        self.items = []
        for card, quantity in rows:
            name = card.name.lower()
            record = records.get(name) or records.get(name.split(' // ')[0])
            use = gain = None
            tag, strength, why = '', 0.0, []
            if record is not None and self.plan:
                use, gain, tag = used.get(record[S.R_ID], (0.0 if self.plan.data else None, None, ''))
                strength, why = self.plan.scorer.synergy(record)
                roles = self.plan.roles_of(record, tag)
            elif is_land_card(card):
                roles = []
            else:
                # Carta fora do indice (ou indice sendo montado): a funcao sai do texto na hora
                bits = S.card_roles(commanders.rules_text(card.name, card.oracle_text))
                roles = [role for role in S.ROLE_ORDER if bits & deckplan.ROLE_BITS[role]]
            self.items.append(Item(card, quantity, self.identity, record, roles, use, gain, strength, why,
                                   traits.get(record[S.R_ID], 0) if record is not None else 0))
        self.spells = [item for item in self.items if not item.land]
        self.lands = [item for item in self.items if item.land]
        self.land_count = sum(item.qty for item in self.lands)
        self.back_lands = sum(item.qty for item in self.spells if item.back_land)
        self.count = sum(item.qty for item in self.items)
        self.size = 100 - len(self.leaders)
        self.keys = {item.key for item in self.items} | {str(card.oracle_id or '') for card in self.leaders}
        self.names = {item.short.lower() for item in self.items} | {
            card.name.split(' // ')[0].lower() for card in self.leaders}

    # -------------------------------------------------------------- os decks do comandante
    def pool(self):
        """Cartas que os decks do comandante jogam: [(registro, uso, ganho, etiqueta, funcoes)]."""
        if not hasattr(self, '_pool'):
            rows = self.plan.pool() if self.plan else []
            texts = {pk: (name, text, kind) for pk, name, text, kind in Card.objects.filter(
                id__in=[row[0][S.R_ID] for row in rows]).values_list('id', 'name', 'oracle_text', 'type_line')}
            self._pool = []
            for record, use, gain, _decks, tag in rows:
                roles = self.plan.roles_of(record, tag)
                name, text, kind = texts.get(record[S.R_ID], ('', '', ''))
                if not record[S.R_FLAGS] & S.F_LAND:
                    roles = fix_roles(roles, commanders.rules_text(name, text), kind.split(' // ')[0])
                self._pool.append((record, use, gain, tag, roles))
        return self._pool

    def usual_roles(self):
        """Quantas cartas de cada funcao um deck medio do comandante tem ({} sem dados o bastante).

        A soma do uso das cartas de uma funcao e o numero medio delas; a pagina so traz as mais
        usadas, entao a soma e esticada ate o tamanho do deck (no maximo 1,5x), como em deckplan.
        """
        if not hasattr(self, '_usual'):
            self._usual = {}
            rows = [row for row in self.pool() if not row[0][S.R_FLAGS] & S.F_LAND] if self.trusted else []
            listed = sum(row[1] for row in rows)
            if listed:
                stretch = max(1.0, min((self.plan.size - self.plan.lands()) / listed, 1.5))
                self._usual = {role: int(round(stretch * sum(row[1] for row in rows if role in row[4]))) for role in ROLES}
        return self._usual

    # -------------------------------------------------------------- situacao dos dados
    @property
    def trusted(self):
        """Ha decks o bastante do proprio comandante para comparar numeros."""
        return bool(self.plan) and deckplan.trusted(self.plan)

    @property
    def pending(self):
        # Sem o comandante no indice enquanto ele e remontado (catalogo novo): e questao de segundos
        return self.index is None or bool(self.plan.pending if self.plan else commanders._cache.get('building'))

    def role_count(self, role):
        return sum(item.qty for item in self.spells if role in item.roles)

    def with_role(self, role):
        return [item for item in self.spells if role in item.roles]

    def pips(self):
        """Simbolos de cada cor nas magicas (o comandante conta em dobro)."""
        total = Counter()
        for card, quantity in [(item.card, item.qty) for item in self.spells] + [(card, 2) for card in self.leaders]:
            for color, count in cost_pips(card.mana_cost).items():
                if color in self.identity:
                    total[color] += count * quantity
        return total

    def average_cmc(self):
        total = sum(item.qty for item in self.spells)
        return sum(item.cmc * item.qty for item in self.spells) / total if total else 0.0

    def released(self):
        """{oracle_id: primeira impressao}: carta nova demais ainda nao aparece nos dados de uso."""
        if not hasattr(self, '_released'):
            ids = [item.card.oracle_id for item in self.spells if item.card.oracle_id]
            self._released = dict(Card.objects.filter(oracle_id__in=ids).order_by().values('oracle_id').annotate(
                first=Min('released_at')).values_list('oracle_id', 'first'))
        return self._released

    def profile(self, record):
        return similar.profile(record, (self.index.get('traits') or {}).get(record[S.R_ID], 0))


def wins_of(item):
    """De que jeitos a carta termina a partida: ['alt', 'team', ...]."""
    found = [key for key, pattern in _WINS_TEXT.items() if pattern is not None and pattern.search(item.text)]
    if item.traits & S.T_TEAM_PUMP and item.cmc >= 4:
        found.append('team')
    return found
