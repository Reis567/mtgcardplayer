"""MEDICO: o prontuario. Cada consulta guarda a lista examinada e os numeros exatos dela.

So a consulta do dono grava, e so quando a lista mudou desde a anterior: abrir a pagina de novo nao cria linha.
"""
import uuid

from django.db import models


class Consulta(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    deck = models.ForeignKey('decks.Deck', on_delete=models.CASCADE, related_name='consultas')
    created_at = models.DateTimeField(auto_now_add=True)
    seen_at = models.DateTimeField(auto_now=True)
    digest = models.CharField(max_length=40)                 # muda quando a lista muda
    rows = models.JSONField(default=list)                    # [[id da carta, nome curto, quantas], ...]
    numbers = models.JSONField(default=dict)                 # medico.numeros.measure
    problems = models.JSONField(default=list, blank=True)    # titulos dos problemas do resumo

    class Meta:
        ordering = ['-created_at']
        indexes = [models.Index(fields=['deck', '-created_at'], name='consulta_deck')]


class Trava(models.Model):
    """OFICINA: as cartas intocaveis de um deck. Nenhuma receita, proposta ou evolucao tira estas."""
    deck = models.OneToOneField('decks.Deck', on_delete=models.CASCADE, primary_key=True, related_name='trava')
    keys = models.JSONField(default=list)            # lista.Item.key: vale para qualquer impressao da carta


def locked_keys(deck):
    row = Trava.objects.filter(deck=deck).first()
    return set(row.keys) if row else set()


class Rodada(models.Model):
    """OFICINA: esta copia nasceu de outro deck, com estas trocas. Ver rodadas.py."""
    deck = models.OneToOneField('decks.Deck', on_delete=models.CASCADE, primary_key=True, related_name='rodada')
    parent = models.ForeignKey('decks.Deck', on_delete=models.SET_NULL, null=True, blank=True, related_name='rodadas')
    number = models.PositiveSmallIntegerField(default=1)
    gone = models.JSONField(default=list)            # nomes das cartas que sairam
    came = models.JSONField(default=list)            # nomes das que entraram
