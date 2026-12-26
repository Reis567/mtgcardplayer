from django.db import models
from accounts.models import PlayerProfile
from cards.models import Card
import uuid


class Deck(models.Model):
    """Deck de Commander (format 'commander') ou deck de draft (format 'limited').

    MESA-LIMITADA: o deck limitado nasce num draft (decks/limited.py), nao tem comandante e nao
    aparece em nada do Commander: `Deck.visible()` e `Deck.commanders()` nunca o trazem.
    """
    COMMANDER, LIMITED = 'commander', 'limited'
    FORMATS = [(COMMANDER, 'Commander'), (LIMITED, 'Limitado (draft)')]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    owner = models.ForeignKey(PlayerProfile, on_delete=models.CASCADE, related_name='decks')
    name = models.CharField(max_length=100)

    format = models.CharField(max_length=10, choices=FORMATS, default=COMMANDER, db_index=True)

    # MESA-LIMITADA: so o deck limitado fica sem comandante (a restricao do banco garante)
    commander = models.ForeignKey(
        Card,
        on_delete=models.PROTECT,
        related_name='decks_as_commander',
        null=True,
        blank=True
    )
    partner_commander = models.ForeignKey(
        Card,
        on_delete=models.PROTECT,
        related_name='decks_as_partner',
        null=True,
        blank=True
    )

    color_identity = models.CharField(max_length=10, blank=True)
    raw_decklist = models.TextField(blank=True)
    is_valid = models.BooleanField(default=False)
    validation_errors = models.JSONField(default=list, blank=True)

    # Exclusao pelo dono: o deck some das listas, mas continua guardado (com as
    # cartas) para as partidas em que foi usado.
    is_archived = models.BooleanField(default=False, db_index=True)
    archived_at = models.DateTimeField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-updated_at']
        constraints = [
            models.CheckConstraint(
                condition=models.Q(format='limited') | models.Q(commander__isnull=False),
                name='deck_commander_so_falta_no_limitado'),
        ]

    @property
    def is_limited(self):
        return self.format == self.LIMITED

    @classmethod
    def commanders(cls):
        """MESA-LIMITADA: todos os decks de Commander (arquivados tambem), nunca os de draft."""
        return cls.objects.filter(format=cls.COMMANDER)

    @classmethod
    def visible(cls):
        """Os decks do grupo: os que aparecem nas listas, no sorteio dos bots e nos numeros."""
        return cls.commanders().filter(is_archived=False, ready__isnull=True)

    @classmethod
    def playable(cls):
        """PRONTOS: o que pode ir para a mesa: os decks do grupo e os Commander de loja, todos validos."""
        return cls.commanders().filter(is_archived=False, is_valid=True)

    def remove(self):
        """Exclui o deck. Se ja foi usado em partida, so arquiva (a partida guarda a copia).

        Retorna 'archived' ou 'deleted'.
        """
        from django.utils import timezone
        from lobby.models import LobbyPlayer
        from game.models import GamePlayer

        # Quem estava com este deck escolhido numa sala de espera volta a escolher
        LobbyPlayer.objects.filter(deck=self).update(deck=None, is_ready=False)

        if GamePlayer.objects.filter(deck=self).exists():
            self.is_archived = True
            self.archived_at = timezone.now()
            self.save(update_fields=['is_archived', 'archived_at'])
            return 'archived'

        self.delete()
        return 'deleted'

    def __str__(self):
        return f"{self.name} ({self.owner.nickname})"

    # BOARDS: as cartas ficam em tres listas. `cards` e so a principal (o deck que
    # vai para a mesa e que as regras conferem); sideboard e maybeboard ficam
    # guardados ao lado e so aparecem para quem pede por `side_cards` ou `all_cards`.
    @property
    def cards(self):
        """Cartas da lista principal (as 99, sem o comandante). Nunca traz as laterais."""
        return self.all_cards.filter(board=DeckCard.MAIN)

    @property
    def side_cards(self):
        """Cartas guardadas fora das 100: sideboard e maybeboard."""
        return self.all_cards.exclude(board=DeckCard.MAIN)

    def board_cards(self, board):
        """Cartas de uma das listas ('main', 'sideboard' ou 'maybeboard')."""
        return self.all_cards.filter(board=board)

    def card_count(self):
        """Total de cartas no deck (incluindo comandante). As listas laterais nao contam."""
        count = 1 if self.commander_id else 0  # Comandante (o deck limitado nao tem)
        if self.partner_commander:
            count += 1
        count += sum(dc.quantity for dc in self.cards.all())
        return count


class ReadyDeck(models.Model):
    """PRONTOS: marca um deck que ja veio montado (decks/ready.py). Fica fora de `Deck.visible()`."""
    PRECON, CHAMPION = 'precon', 'champion'
    KINDS = [(PRECON, 'Commander de loja'), (CHAMPION, 'Campeonato mundial')]

    slug = models.CharField(max_length=80, unique=True)
    deck = models.OneToOneField(Deck, on_delete=models.CASCADE, related_name='ready')
    kind = models.CharField(max_length=10, choices=KINDS, db_index=True)
    title = models.CharField(max_length=100)
    face = models.ForeignKey(Card, on_delete=models.PROTECT, related_name='+')      # arte da vitrine
    released = models.DateField()
    set_code = models.CharField(max_length=10)
    set_name = models.CharField(max_length=255)
    # So nos dos mundiais: quem jogou, o jeito do deck, como se joga e se foi o campeao daquele ano
    pilot = models.CharField(max_length=60, blank=True, default='')
    style = models.CharField(max_length=40, blank=True, default='')
    note = models.CharField(max_length=250, blank=True, default='')
    winner = models.BooleanField(default=False)
    digest = models.CharField(max_length=40, blank=True, default='')

    def __str__(self):
        return self.title

    @property
    def label(self):
        return '%s, %d' % (self.set_name, self.released.year)


class DeckVersion(models.Model):
    """VERSOES: uma lista antiga do deck (decks/versions.py)."""
    deck = models.ForeignKey(Deck, on_delete=models.CASCADE, related_name='versions')
    name = models.CharField(max_length=60, blank=True, default='')
    entry = models.JSONField()
    auto = models.BooleanField(default=False)       # guardada sozinha antes de uma edicao
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at', '-id']


class MainBoardManager(models.Manager):
    """So as cartas da lista principal."""

    def get_queryset(self):
        return super().get_queryset().filter(board='main')


class DeckCard(models.Model):
    """Carta no deck (nao-comandante), na lista principal ou numa das laterais.

    `DeckCard.objects` e `deck.cards` so enxergam a lista principal, para que
    contagem, regras, analises e a biblioteca da partida nunca peguem carta
    lateral por descuido. Quem quer as laterais pede por `DeckCard.all_boards`,
    `deck.all_cards`, `deck.side_cards` ou `deck.board_cards(...)`.
    """
    MAIN, SIDEBOARD, MAYBEBOARD = 'main', 'sideboard', 'maybeboard'
    BOARDS = [(MAIN, 'Principal'), (SIDEBOARD, 'Sideboard'), (MAYBEBOARD, 'Talvez')]
    SIDE_BOARDS = (SIDEBOARD, MAYBEBOARD)

    deck = models.ForeignKey(Deck, on_delete=models.CASCADE, related_name='all_cards')
    card = models.ForeignKey(Card, on_delete=models.PROTECT)
    quantity = models.PositiveSmallIntegerField(default=1)
    board = models.CharField(max_length=12, choices=BOARDS, default=MAIN)

    objects = MainBoardManager()
    all_boards = models.Manager()

    class Meta:
        # A mesma carta pode estar na principal e numa lateral ao mesmo tempo
        unique_together = ['deck', 'card', 'board']
        # Admin, dumpdata e `deck.all_cards` enxergam as tres listas
        default_manager_name = 'all_boards'

    def __str__(self):
        return f"{self.quantity}x {self.card.name}"
