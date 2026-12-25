"""NOITE: a noite de jogo marcada e a resposta de cada um."""
import uuid

from django.db import models

from accounts.models import PlayerProfile


class Night(models.Model):
    COMMANDER, DRAFT = 'commander', 'draft'
    KINDS = [(COMMANDER, 'Commander'), (DRAFT, 'Draft')]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    host = models.ForeignKey(PlayerProfile, on_delete=models.CASCADE, related_name='hosted_nights')
    kind = models.CharField(max_length=10, choices=KINDS, default=COMMANDER)
    starts_at = models.DateTimeField(db_index=True)
    seats = models.PositiveSmallIntegerField(default=4)
    note = models.CharField(max_length=160, blank=True, default='')
    # So no draft: o que sera aberto ({'kind': 'set', 'config': {'sets': ['dom']}, 'label': 'Dominaria'})
    draft_setup = models.JSONField(default=dict, blank=True)

    # Quando se perguntou "voce vai?" para este horario. Mudou o horario, a pergunta e outra: resposta mais
    # antiga que isto precisa ser confirmada e nao reserva lugar.
    asked_at = models.DateTimeField()
    moved_from = models.DateTimeField(null=True, blank=True)
    revision = models.PositiveIntegerField(default=0)       # SEQUENCE do arquivo de calendario
    cancelled_at = models.DateTimeField(null=True, blank=True)

    lobby = models.OneToOneField('lobby.Lobby', on_delete=models.SET_NULL, null=True, blank=True, related_name='night')
    draft = models.OneToOneField('draft.DraftEvent', on_delete=models.SET_NULL, null=True, blank=True, related_name='night')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['starts_at']

    @property
    def title(self):
        return 'Noite de draft' if self.kind == self.DRAFT else 'Noite de Commander'

    def __str__(self):
        return f'{self.title} ({self.starts_at:%Y-%m-%d %H:%M} UTC)'


class Answer(models.Model):
    YES, MAYBE, NO = 'yes', 'maybe', 'no'
    CHOICES = [(YES, 'Vou'), (MAYBE, 'Talvez'), (NO, 'Não vou')]

    night = models.ForeignKey(Night, on_delete=models.CASCADE, related_name='answers')
    player = models.ForeignKey(PlayerProfile, on_delete=models.CASCADE, related_name='night_answers')
    choice = models.CharField(max_length=5, choices=CHOICES)
    deck = models.ForeignKey('decks.Deck', on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    # Quando deu esta resposta (trocar so o deck nao mexe): e a ordem dos lugares
    answered_at = models.DateTimeField()
    saw_cancel = models.BooleanField(default=False)      # ja tocou em "Entendi" no aviso de cancelada

    class Meta:
        ordering = ['answered_at', 'id']
        constraints = [models.UniqueConstraint(fields=['night', 'player'], name='night_answer_player')]
