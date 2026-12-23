from django.db import models
from accounts.models import PlayerProfile
from cards.models import Card
import uuid


class Deck(models.Model):
    """Deck de Commander"""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    owner = models.ForeignKey(PlayerProfile, on_delete=models.CASCADE, related_name='decks')
    name = models.CharField(max_length=100)

    commander = models.ForeignKey(
        Card,
        on_delete=models.PROTECT,
        related_name='decks_as_commander'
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

    @classmethod
    def visible(cls):
        """Decks que aparecem nas listas e podem ser escolhidos na mesa."""
        return cls.objects.filter(is_archived=False)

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

    def card_count(self):
        """Total de cartas no deck (incluindo comandante)"""
        count = 1  # Comandante
        if self.partner_commander:
            count += 1
        count += sum(dc.quantity for dc in self.cards.all())
        return count


class DeckCard(models.Model):
    """Carta no deck (nao-comandante)"""
    deck = models.ForeignKey(Deck, on_delete=models.CASCADE, related_name='cards')
    card = models.ForeignKey(Card, on_delete=models.PROTECT)
    quantity = models.PositiveSmallIntegerField(default=1)

    class Meta:
        unique_together = ['deck', 'card']

    def __str__(self):
        return f"{self.quantity}x {self.card.name}"
