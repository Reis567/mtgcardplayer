"""Mini torneio suico depois de um draft.

Todo o estado vive aqui: um reinicio do servico no meio da rodada nao perde nada, e quem
faz o torneio andar (torneio/service.py) so le e grava estas linhas.
"""
import uuid

from django.db import models
from django.urls import reverse

from accounts.models import PlayerProfile
from decks.models import Deck
from game.models import Game


class Tournament(models.Model):
    STATUS = [('active', 'Em andamento'), ('finished', 'Encerrado')]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=100)
    # Quem comanda: corrige resultado, decide ausencia. Pode passar para outro (torneio.service.take_host)
    host = models.ForeignKey(PlayerProfile, on_delete=models.SET_NULL, null=True, related_name='hosted_tournaments')
    # Draft de onde veio (draft.DraftEvent.id). Unico: o mesmo draft nunca abre dois torneios
    draft_id = models.UUIDField(null=True, blank=True, unique=True)
    status = models.CharField(max_length=10, choices=STATUS, default='active', db_index=True)
    best_of = models.PositiveSmallIntegerField(default=3)
    rounds_total = models.PositiveSmallIntegerField(default=3)
    current_round = models.PositiveSmallIntegerField(default=0)
    seed = models.PositiveIntegerField(default=0)
    # Rodada terminada: quando a proxima comeca (ou quando sai a classificacao final)
    next_at = models.DateTimeField(null=True, blank=True)
    ended_early = models.BooleanField(default=False)
    # O draft ja foi avisado do fim (se o aviso falhar, e tentado de novo)
    draft_told = models.BooleanField(default=False)
    # Surpresa do draft: em 1 a 1, os dois jogam a terceira partida com o deck do outro
    swap_decider = models.BooleanField(default=False)
    # Sobe a cada mudanca: a tela descarta estado mais velho que o que ja mostrou
    version = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return self.name

    def get_absolute_url(self):
        return reverse('torneio_page', args=[self.id])

    @property
    def wins_needed(self):
        return self.best_of // 2 + 1


class Entrant(models.Model):
    """Um lugar do draft no torneio. O mesmo perfil de bot pode ocupar varios lugares."""
    tournament = models.ForeignKey(Tournament, on_delete=models.CASCADE, related_name='entrants')
    player = models.ForeignKey(PlayerProfile, on_delete=models.CASCADE, related_name='tournament_entries')
    name = models.CharField(max_length=40)
    # O deck registrado. As trocas com o sideboard sao feitas em copias: este nunca muda
    deck = models.ForeignKey(Deck, on_delete=models.PROTECT, related_name='tournament_entries')
    position = models.PositiveSmallIntegerField()
    dropped = models.BooleanField(default=False)
    dropped_round = models.PositiveSmallIntegerField(null=True, blank=True)
    drop_reason = models.CharField(max_length=20, blank=True, default='')
    final_rank = models.PositiveSmallIntegerField(null=True, blank=True)
    last_seen = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['position']
        unique_together = ['tournament', 'position']

    def __str__(self):
        return self.name


class Round(models.Model):
    tournament = models.ForeignKey(Tournament, on_delete=models.CASCADE, related_name='rounds')
    number = models.PositiveSmallIntegerField()
    started_at = models.DateTimeField()
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['number']
        unique_together = ['tournament', 'number']


class Match(models.Model):
    STATUS = [
        ('playing', 'Jogando'),        # ha um jogo aberto na mesa
        ('between', 'Entre jogos'),    # troca com o sideboard e escolha de quem comeca
        ('sim', 'Bots jogando'),       # na fila do trabalhador
        ('done', 'Encerrado'),
    ]
    # 'none' = derrota dos dois (ausentes); 'void' = nao conta (torneio encerrado antes da hora)
    WINNERS = [('a', 'A'), ('b', 'B'), ('draw', 'Empate'), ('none', 'Derrota dos dois'), ('void', 'Anulado')]
    HOW = [
        ('played', 'Jogado'), ('bye', 'Folga'), ('sim', 'Simulado'), ('random', 'Sorteado'), ('absence', 'Ausência'),
        ('drop', 'Desistência'), ('agreed', 'Empate combinado'), ('corrected', 'Corrigido'), ('void', 'Anulado'),
    ]

    round = models.ForeignKey(Round, on_delete=models.CASCADE, related_name='matches')
    table = models.PositiveSmallIntegerField()
    a = models.ForeignKey(Entrant, on_delete=models.CASCADE, related_name='matches_a')
    b = models.ForeignKey(Entrant, on_delete=models.CASCADE, null=True, blank=True, related_name='matches_b')
    status = models.CharField(max_length=10, choices=STATUS, default='playing')
    a_wins = models.PositiveSmallIntegerField(default=0)
    b_wins = models.PositiveSmallIntegerField(default=0)
    draws = models.PositiveSmallIntegerField(default=0)
    winner = models.CharField(max_length=5, choices=WINNERS, blank=True, default='')
    how = models.CharField(max_length=10, choices=HOW, blank=True, default='')
    # Entre jogos: {'next': 2, 'chooser': 'b', 'choice': '', 'ready': {'a': bool, 'b': bool}}
    stage = models.JSONField(default=dict, blank=True)
    deadline = models.DateTimeField(null=True, blank=True)
    # Listas trocadas neste confronto: {'a': {'main': {id da carta: qtd}}}
    builds = models.JSONField(default=dict, blank=True)
    # Contagem de ausencia: {'seats': ['b'], 'by': nome, 'until': ISO}
    absence = models.JSONField(default=dict, blank=True)
    draw_offer = models.CharField(max_length=1, blank=True, default='')
    job_id = models.CharField(max_length=64, blank=True, default='')
    started_at = models.DateTimeField()
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['table']
        unique_together = ['round', 'table']


class MatchGame(models.Model):
    match = models.ForeignKey(Match, on_delete=models.CASCADE, related_name='games')
    number = models.PositiveSmallIntegerField()
    game = models.ForeignKey(Game, on_delete=models.SET_NULL, null=True, blank=True, related_name='tournament_games')
    first = models.CharField(max_length=1, default='a')
    winner = models.CharField(max_length=5, blank=True, default='')   # 'a', 'b', 'draw'
    turns = models.PositiveSmallIntegerField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['number']
        unique_together = ['match', 'number']


class LogEntry(models.Model):
    """O que aconteceu no torneio, a vista de todos: ausencias, desistencias, correcoes..."""
    tournament = models.ForeignKey(Tournament, on_delete=models.CASCADE, related_name='log')
    kind = models.CharField(max_length=20)
    text = models.CharField(max_length=300)
    by = models.ForeignKey(PlayerProfile, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    data = models.JSONField(default=dict, blank=True)
    at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-id']


class ChampionDuel(models.Model):
    """PRONTOS: duelo com os decks dos mundiais (torneio/campeoes.py). Sem torneio = convite esperando alguem."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    host = models.ForeignKey(PlayerProfile, on_delete=models.CASCADE, related_name='champion_duels')
    host_deck = models.ForeignKey(Deck, on_delete=models.CASCADE, related_name='+')
    guest = models.ForeignKey(PlayerProfile, on_delete=models.CASCADE, null=True, blank=True, related_name='+')
    guest_deck = models.ForeignKey(Deck, on_delete=models.CASCADE, null=True, blank=True, related_name='+')
    best_of = models.PositiveSmallIntegerField(default=3)
    tournament = models.OneToOneField(Tournament, on_delete=models.CASCADE, null=True, blank=True, related_name='duel')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']
