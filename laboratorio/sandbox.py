"""LABORATORIO: o banco a parte onde as simulacoes acontecem.

Um SQLite em memoria, criado na hora com as mesmas tabelas do principal (copiadas do proprio
esquema dele, entao acompanha as migracoes) e so com o que a partida precisa: as cartas dos decks,
os decks e os donos. Enquanto o bloco `with` esta aberto, o banco 'default' DESTE processo e o
de memoria: todo o codigo do bot roda sem saber da diferenca e nada chega ao banco principal.

So pode ser usado no trabalhador (um processo, uma linha de execucao). A troca vale para a linha
de execucao atual; dentro do Daphne ninguem chama isto.
"""
import gc
import random
import uuid
from contextlib import contextmanager
from copy import deepcopy

from django.db import connections, transaction
from django.db.models import UUIDField
from django.db.utils import load_backend

from . import turbo


def _memory_connection():
    settings = deepcopy(connections.settings['default'])
    settings.update({'NAME': ':memory:', 'OPTIONS': {}, 'CONN_MAX_AGE': None, 'ATOMIC_REQUESTS': False})
    made = load_backend(settings['ENGINE']).DatabaseWrapper(settings, alias='default')
    turbo.install(made)
    return made


def _schema(connection):
    """Tabelas e indices do banco principal, sem os que so servem ao catalogo de cartas."""
    with connection.cursor() as cursor:
        cursor.execute("SELECT sql FROM sqlite_master WHERE sql IS NOT NULL AND name NOT LIKE 'sqlite_%%' "
                       "AND type IN ('table', 'index') AND NOT (type = 'index' AND tbl_name = 'cards_card' "
                       "AND sql NOT LIKE 'CREATE UNIQUE%%') ORDER BY type DESC")
        return [row[0] for row in cursor.fetchall()]


class Sandbox:
    def __init__(self):
        self.main = connections['default']
        self.box = _memory_connection()

    def build(self, rows):
        for statement in _schema(self.main):
            with self.box.cursor() as cursor:
                cursor.execute(statement)
        with self.inside(), transaction.atomic():
            for model, objects in rows:
                manager = getattr(model, 'all_boards', None) or model._base_manager
                manager.bulk_create(objects, batch_size=200)

    @contextmanager
    def inside(self):
        before = connections['default']
        connections['default'] = self.box
        try:
            yield self
        finally:
            connections['default'] = before

    @contextmanager
    def outside(self):
        """Uma olhada rapida no banco principal de dentro do bloco (sinal de vida)."""
        before = connections['default']
        connections['default'] = self.main
        try:
            yield
        finally:
            connections['default'] = before

    def close(self):
        # close() do Django nao fecha banco em memoria (de proposito): fecha a conexao de verdade
        raw, self.box.connection = self.box.connection, None
        if raw is not None:
            raw.close()
        # A conexao se prende a si mesma por um circulo de referencias: sem isto a memoria sobe uns 10 MB por partida
        gc.collect()


def rows_for(decks=(), profiles=()):
    """Linhas a copiar para a simulacao: decks (com as cartas de todas as listas), donos e perfis."""
    from accounts.models import PlayerProfile
    from cards.models import Card
    from decks.models import Deck, DeckCard
    deck_ids = {deck.pk for deck in decks}
    decks = list(Deck.objects.filter(pk__in=deck_ids))
    entries = list(DeckCard.all_boards.filter(deck__in=deck_ids))
    card_ids = {entry.card_id for entry in entries} | {deck.commander_id for deck in decks} | {deck.partner_commander_id for deck in decks}
    people = {deck.owner_id for deck in decks} | {profile.pk for profile in profiles}
    return [(PlayerProfile, list(PlayerProfile.objects.filter(pk__in=people))), (Card, cards_by_id(card_ids)),
            (Deck, decks), (DeckCard, entries)]


def cards_by_id(ids):
    from cards.models import Card
    ids = sorted(pk for pk in ids if pk is not None)
    found = []
    for start in range(0, len(ids), 400):
        found.extend(Card.objects.filter(pk__in=ids[start:start + 400]))
    return found


@contextmanager
def open_sandbox(rows):
    box = Sandbox()
    try:
        box.build(rows)
        with box.inside():
            yield box
    finally:
        box.close()


@contextmanager
def steady_ids(seed):
    """Dentro do bloco, os ids de jogador, carta e registro saem de um sorteio com semente.

    Algumas escolhas do bot desempatam pela ordem dos ids (a fonte de mana que vira primeiro). Com ids ao
    acaso, a mesma semente podia dar partidas diferentes; e a comparacao do Laboratorio depende de a partida
    repetida ser a MESMA. So dentro do banco a parte: no principal os ids repetidos bateriam.
    O id da PARTIDA continua ao acaso, de proposito: a mesa guarda na memoria coisas por partida (jogada
    repetida, trava, retrato dos gatilhos), e duas partidas com o mesmo id se confundiriam."""
    from game.models import GameAction, GameObject, GamePlayer
    draw = random.Random('ids-%s' % (seed,))

    def make():
        return uuid.UUID(int=draw.getrandbits(128), version=4)
    fields = [model._meta.pk for model in (GamePlayer, GameObject, GameAction) if isinstance(model._meta.pk, UUIDField)]
    before = [(field, field.default) for field in fields]
    for field in fields:
        field.default = make
        field.__dict__.pop('_get_default', None)
    try:
        yield
    finally:
        for field, default in before:
            field.default = default
            field.__dict__.pop('_get_default', None)
