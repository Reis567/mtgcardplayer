"""TREINO: a mesa de treino. A partida e uma partida contra a maquina comum (Game.kind 'solo');
aqui fica o que ela tem a mais: a montagem que a criou, os turnos para onde da para voltar e as
situacoes guardadas pelo jogador."""
import uuid

from django.db import models

from accounts.models import PlayerProfile
from game.models import Game


class Training(models.Model):
    """O que criou esta partida: serve para recomecar igual e para mudar a montagem."""
    game = models.OneToOneField(Game, on_delete=models.CASCADE, related_name='treino')
    owner = models.ForeignKey(PlayerProfile, on_delete=models.CASCADE, related_name='+')
    setup = models.JSONField(default=dict)


class Mark(models.Model):
    """A mesa inteira no comeco de um turno do jogador (treino/tables.py)."""
    game = models.ForeignKey(Game, on_delete=models.CASCADE, related_name='treino_marks')
    turn = models.PositiveIntegerField()
    data = models.BinaryField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['turn', 'id']


class Situation(models.Model):
    """Situacao guardada: a montagem da pagina (`setup`) ou a mesa como estava no meio da partida (`data`)."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    owner = models.ForeignKey(PlayerProfile, on_delete=models.CASCADE, related_name='+')
    name = models.CharField(max_length=60)
    note = models.CharField(max_length=120, blank=True, default='')
    setup = models.JSONField(default=dict)
    data = models.BinaryField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']
