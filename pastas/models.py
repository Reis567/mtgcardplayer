"""PASTAS: cartas guardadas pelo jogador, fora de qualquer deck."""
import uuid

from django.db import models

from accounts.models import PlayerProfile
from cards.models import Card
from decks.models import Deck


class Folder(models.Model):
    """Pasta de cartas de um perfil. Privada ate o dono mostrar ao grupo."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    owner = models.ForeignKey(PlayerProfile, on_delete=models.CASCADE, related_name='folders')
    name = models.CharField(max_length=60)
    note = models.CharField(max_length=500, blank=True, default='')
    # Para que a pasta serve (opcional): um comandante ou um deck que ja existe
    commander = models.ForeignKey(Card, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    deck = models.ForeignKey(Deck, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    shared = models.BooleanField(default=False)
    # "Rever": cartas marcadas na mesa para o deck. Nasce sozinha e nunca e mostrada ao grupo
    review = models.BooleanField(default=False)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    # Ultima vez que uma carta entrou: a pasta mais recente e a que recebe o proximo toque
    used_at = models.DateTimeField(null=True, blank=True)
    # Apagada: some na hora e e excluida de vez depois (service.PURGE_DAYS), para dar tempo de desfazer
    removed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['name']
        indexes = [models.Index(fields=['owner', 'removed_at', '-used_at'], name='pasta_do_dono')]
        constraints = [models.UniqueConstraint(fields=['owner', 'deck'], condition=models.Q(review=True, removed_at=None), name='pasta_rever_unica')]

    def __str__(self):
        return f'{self.name} ({self.owner.nickname})'


class FolderCard(models.Model):
    """Carta numa pasta. Vale a carta, nao a impressao: `key` impede guardar a mesma duas vezes."""
    folder = models.ForeignKey(Folder, on_delete=models.CASCADE, related_name='rows')
    card = models.ForeignKey(Card, on_delete=models.CASCADE, related_name='folder_rows')
    key = models.CharField(max_length=255, db_index=True)
    note = models.CharField(max_length=200, blank=True, default='')
    position = models.PositiveIntegerField(default=0)
    added_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['position', 'id']
        constraints = [models.UniqueConstraint(fields=['folder', 'key'], name='pasta_carta_unica')]

    def __str__(self):
        return f'{self.card.name} em {self.folder.name}'
