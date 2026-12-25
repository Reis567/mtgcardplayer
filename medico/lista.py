"""MEDICO: a lista do deck lida uma vez, com tudo o que os exames e a receita perguntam de cada carta.

A funcao de cada carta vem de cards.funcoes e as metas de cards.metas, as mesmas da Analise e do construtor;
sinergia, popularidade e preco, do indice de cards.synergy; quanto cada carta e usada com o comandante, de
cards.deckplan (dados de uso guardados). Nada aqui espera a rede: o que nao
esta guardado e pedido em segundo plano e a pagina diz que esta buscando.
"""
import re
from collections import Counter

from django.db.models import Min

from cards import commanders, deckplan, funcoes, leitura, metas, played, similar
from cards import synergy as S
from cards.models import Card
from decks.builder import land_colors
from decks.models import DeckCard
from decks.views import is_land_card
from engine.assist.sources import read_card

ROLES = ('ramp', 'draw', 'removal', 'wipe', 'protection')
_TAPPED = re.compile(r'enters(?: the battlefield)? tapped(?![^.\n]*\bunless\b)', re.I)
_TAPPED_MAYBE = re.compile(r'\bunless\b|\bif you (?:control|don\'t|do not)|you may (?:pay|reveal)|opponents? controls?', re.I)

WINS = funcoes.FORMAS


def named(found):
    """As funcoes de quantidade (ROLES) na leitura de cards.funcoes, na ordem da pagina."""
    return [role for role in ROLES if role in found]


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
    # Terreno que so busca outro (Evolving Wilds): o que ele traz entra virado, e o turno se perde igual
    if re.search(r'search your library[^.]*battlefield tapped', text, re.I) and 'add' not in text.lower():
        return 'as vezes' if 'untap that land' in text.lower() else 'sempre'
    for sentence in re.split(r'(?<=\.)\s|\n', text):
        if _TAPPED.search(sentence) or re.search(r'enters(?: the battlefield)? tapped', sentence, re.I):
            return 'as vezes' if _TAPPED_MAYBE.search(text) else 'sempre'
    return ''


_reading = {}           # (id da carta, texto) -> leitura; o texto nao muda entre pedidos
READING_KEPT = 6000


def reading(card):
    """Custo, texto das duas faces e o que a carta responde, lidos uma vez por processo."""
    key = (card.id, card.mana_cost, card.oracle_text, card.back_face_oracle_text)
    found = _reading.get(key)
    if found is None:
        if len(_reading) >= READING_KEPT:
            _reading.clear()
        text = leitura.full_text(card)
        found = _reading[key] = (leitura.cost_of(card), text, leitura.answers(card, text))
    return found


def mana_made(found, identity):
    return ''.join(c for c in 'WUBRG' if c in identity and any(c in option.mana for option in found.options))


class Item:
    """Uma carta da lista principal."""

    def __init__(self, card, quantity, identity, record, use=None, gain=None, strength=0.0, why=(), traits=0):
        self.card, self.qty, self.record = card, quantity, record
        self.name = card.name
        self.short = card.name.split(' // ')[0]
        self.key = str(card.oracle_id or self.short.lower())
        self.type_line = (card.type_line or '').split(' // ')[0]
        self.land = is_land_card(card)
        self.basic = 'basic' in self.type_line.lower() and self.land
        self.cost, self.whole, self.answers = reading(card)
        self.cmc = int(card.cmc or 0)
        self.back_land = not self.land and 'Land' in (card.back_face_type_line or (card.type_line or '').partition(' // ')[2])
        # {funcao: a linha do texto que justifica}, da regua unica
        self.found = {} if self.land else funcoes.funcoes(card)
        self.roles = named(self.found)
        self.use, self.gain = use, gain
        self.strength, self.why = strength, list(why)
        self.traits = traits
        self.tags = [role for role in funcoes.FUNCOES if role in self.found]
        self.colors = land_colors(card.type_line, card.oracle_text, identity) if self.land else ''
        self.makes = ''
        self.tapped = tapped(card) if self.land and not self.basic else ''
        self.text = commanders.rules_text(card.name, card.oracle_text)
        if not self.land and 'ramp' in self.roles and 'add' in self.text:
            found = read_card(card.name, card.type_line or '', card.oracle_text or '', {'identity': identity})
            self.makes = mana_made(found, identity)

    @property
    def percent(self):
        return played.percent(self.use) if self.use is not None else None


def changed(rows, changes):
    """As linhas do deck com as trocas aplicadas: a mesma carta soma, a que zera some.

    A carta que entra ocupa o lugar da que sai: as partidas simuladas das duas versoes usam a mesma
    ordem de compra, e a diferenca entre elas e so das trocas.
    """
    rows = [[card, quantity] for card, quantity in rows]
    for gone, new, quantity in changes:
        place = next((index for index, row in enumerate(rows) if gone is not None and row[0].id == gone.id), None)
        if place is not None:
            quantity = min(quantity, rows[place][1])
            rows[place][1] -= quantity
        if new is not None and (gone is None or place is not None):
            twin = next((row for row in rows if row[0].name == new.name), None)
            if twin:
                twin[1] += quantity
            else:
                rows.insert(len(rows) if place is None else place + 1, [new, quantity])
    return [(card, quantity) for card, quantity in rows if quantity > 0]


class Lista:
    """O deck, os comandantes e o plano do comandante (dados de uso), prontos para examinar."""

    def __init__(self, deck, budget=None, changes=(), rows=None):
        """changes: [(carta que sai ou None, carta que entra ou None, quantas)] para examinar a lista sem mexer no deck.
        rows: [(carta, quantas)] no lugar das cartas do deck (a lista de uma consulta antiga)."""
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

        rows = rows if rows is not None else [(row.card, row.quantity) for row in
                    deck.all_cards.filter(board=DeckCard.MAIN).select_related('card').order_by('card__name')]
        if changes:
            rows = changed(rows, changes)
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
            self.items.append(Item(card, quantity, self.identity, record, use, gain, strength, why,
                                   traits.get(record[S.R_ID], 0) if record is not None else 0))
        self.spells = [item for item in self.items if not item.land]
        self.lands = [item for item in self.items if item.land]
        self.land_count = sum(item.qty for item in self.lands)
        self.back_lands = sum(item.qty for item in self.spells if item.back_land)
        self.count = sum(item.qty for item in self.items)
        self.size = 100 - len(self.leaders)
        self.leader_roles = {role for card in self.leaders for role in funcoes.funcoes(card)}
        self.keys = {item.key for item in self.items} | {str(card.oracle_id or '') for card in self.leaders}
        self.names = {item.short.lower() for item in self.items} | {
            card.name.split(' // ')[0].lower() for card in self.leaders}

    # -------------------------------------------------------------- os decks do comandante
    def pool(self):
        """Cartas que os decks do comandante jogam: [(registro, uso, ganho, etiqueta, funcoes)]."""
        return metas.linhas(self.plan) if self.plan else []

    def goals(self):
        """Quanto um deck costuma levar de cada funcao e de onde vem o numero (cards.metas)."""
        if not hasattr(self, '_goals'):
            self._goals = metas.metas(self.plan)
        return self._goals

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
            for slot in reading(card)[0].slots:
                for color in slot:
                    if color in self.identity:
                        total[color] += quantity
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
    return list(funcoes.vitorias(item.text, item.cmc))
