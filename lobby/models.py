from django.db import models
from accounts.models import PlayerProfile
from decks.models import Deck
import uuid


class Lobby(models.Model):
    """Sala de espera para partida"""
    STATUS_CHOICES = [
        ('waiting', 'Aguardando Jogadores'),
        ('ready', 'Pronto para Iniciar'),
        ('in_game', 'Em Jogo'),
        ('finished', 'Finalizado'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=100, default='Partida Commander')
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='waiting')

    min_players = models.PositiveSmallIntegerField(default=2)
    max_players = models.PositiveSmallIntegerField(default=4)

    created_at = models.DateTimeField(auto_now_add=True)
    started_at = models.DateTimeField(null=True, blank=True)

    # Tipo da partida. So a 'normal' entra em historico, estatisticas e rankings;
    # 'test' e a partida de teste (nao fica salva) e 'solo' e a partida contra a maquina.
    KIND_CHOICES = [
        ('normal', 'Normal'),
        ('test', 'Teste'),
        ('solo', 'Contra a maquina'),
        ('bots', 'Com bots'),       # SALA: gente e bots na mesma mesa (a sala vira isto ao comecar)
    ]
    kind = models.CharField(max_length=10, choices=KIND_CHOICES, default='normal', db_index=True)

    game = models.OneToOneField(
        'game.Game',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='lobby'
    )

    class Meta:
        verbose_name_plural = 'Lobbies'
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.name} ({self.get_status_display()})"

    @property
    def counts_for_history(self):
        """Partida de verdade entre jogadores: a unica que entra em historico e estatisticas."""
        return self.kind == 'normal'

    def player_count(self):
        return self.players.count()

    def ready_count(self):
        return self.players.filter(is_ready=True).count()

    def can_start(self):
        # NOITE: lugar guardado de quem ainda nao chegou nao segura a mesa (e sai quando a partida comeca)
        here = self.players.filter(reserved=False)
        ready = here.filter(is_ready=True).count()
        total = here.count()
        return total >= self.min_players and ready == total


class LobbyPlayer(models.Model):
    """Jogador no lobby"""
    lobby = models.ForeignKey(Lobby, on_delete=models.CASCADE, related_name='players')
    player = models.ForeignKey(PlayerProfile, on_delete=models.CASCADE)
    deck = models.ForeignKey(Deck, on_delete=models.SET_NULL, null=True, blank=True)

    is_ready = models.BooleanField(default=False)
    joined_at = models.DateTimeField(auto_now_add=True)
    # NOITE: lugar guardado para quem confirmou a noite e ainda nao abriu a sala
    reserved = models.BooleanField(default=False)
    seat_position = models.PositiveSmallIntegerField(null=True, blank=True)

    class Meta:
        unique_together = ['lobby', 'player']
        ordering = ['joined_at']

    def __str__(self):
        return f"{self.player.nickname} @ {self.lobby.name}"
