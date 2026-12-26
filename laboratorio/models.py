"""LABORATORIO: a fila de trabalho pesado e as experiencias do Laboratorio de decks.

Job e a fila (qualquer frente poe trabalho nela por `laboratorio.jobs.enqueue`); quem executa e
`manage.py trabalhador`, fora do processo da mesa. Experiment e ExperimentGame guardam o
Laboratorio: as partidas simuladas NAO viram Game no banco principal, so uma linha com numeros.
"""
import uuid

from django.db import models
from django.db.models import Q

from accounts.models import PlayerProfile


class Job(models.Model):
    QUEUED, RUNNING, DONE, FAILED, CANCELLED = 'queued', 'running', 'done', 'failed', 'cancelled'
    STATUS = [(QUEUED, 'Na fila'), (RUNNING, 'Rodando'), (DONE, 'Pronto'), (FAILED, 'Falhou'), (CANCELLED, 'Cancelado')]
    OPEN = (QUEUED, RUNNING)

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    kind = models.CharField(max_length=40)
    payload = models.JSONField(default=dict, blank=True)
    # Onde o trabalho parou: o handler devolve lab.again(state) e recebe isto de volta em job.state
    state = models.JSONField(default=dict, blank=True)
    result = models.JSONField(default=dict, blank=True)
    error = models.TextField(blank=True, default='')
    status = models.CharField(max_length=10, choices=STATUS, default=QUEUED)
    # Maior primeiro. 0 = laboratorio; o torneio usa 10 (tem gente esperando a rodada)
    priority = models.SmallIntegerField(default=0)
    # De quem e o trabalho: a fila reveza entre pessoas, uma parte de cada vez
    owner = models.ForeignKey(PlayerProfile, on_delete=models.CASCADE, null=True, blank=True, related_name='+')
    # Pedido repetido com a mesma chave devolve o mesmo trabalho
    key = models.CharField(max_length=120, blank=True, default='')
    progress = models.PositiveIntegerField(default=0)
    total = models.PositiveIntegerField(default=1)
    # Vezes que a parte atual comecou sem terminar (queda do processo, erro, tempo)
    attempts = models.PositiveSmallIntegerField(default=0)
    cancel_requested = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    not_before = models.DateTimeField(null=True, blank=True)
    last_run_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['created_at']
        indexes = [models.Index(fields=['status', '-priority', 'created_at'], name='job_queue')]
        constraints = [models.UniqueConstraint(fields=['key'], condition=~Q(key=''), name='job_unique_key')]

    def __str__(self):
        return '%s %s (%s)' % (self.kind, str(self.id)[:8], self.status)

    @property
    def is_open(self):
        return self.status in self.OPEN


class WorkerStatus(models.Model):
    """Sinal de vida do trabalhador: uma linha so (pk=1)."""
    beat_at = models.DateTimeField()
    started_at = models.DateTimeField()
    pid = models.PositiveIntegerField(default=0)
    rss_mb = models.PositiveIntegerField(default=0)
    job = models.UUIDField(null=True, blank=True)
    units_done = models.PositiveIntegerField(default=0)


class Experiment(models.Model):
    """Uma experiencia do Laboratorio: um deck contra adversarios escolhidos, N partidas entre bots.

    `lists` guarda a lista de cartas de cada deck no momento do pedido: editar o deck depois nao muda
    o que foi medido, e a versao nova pode enfrentar exatamente os mesmos adversarios (`baseline`)."""
    QUEUED, RUNNING, DONE, CANCELLED, FAILED = 'queued', 'running', 'done', 'cancelled', 'failed'
    STATUS = [(QUEUED, 'Na fila'), (RUNNING, 'Jogando'), (DONE, 'Pronta'), (CANCELLED, 'Parada'), (FAILED, 'Falhou')]
    DUEL, TRIO, TABLE = 'duel', 'trio', 'table'
    MODES = [(DUEL, 'Um contra um'), (TRIO, 'Mesa de três'), (TABLE, 'Mesa de quatro')]
    MATCH, MATRIX, SWAP, PAIR, AMOUNT, COMBO, VERSIONS = 'match', 'matrix', 'swap', 'pair', 'amount', 'combo', 'versions'
    KINDS = [(MATCH, 'Confronto'), (MATRIX, 'Todos contra todos'), (SWAP, 'Troca'), (PAIR, 'Dupla'), (AMOUNT, 'Quantidade'),
             (COMBO, 'Combinações'), (VERSIONS, 'Mesão das versões')]
    FIRST = [('any', 'Reveza'), ('deck', 'O deck testado'), ('foe', 'Um adversário')]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    owner = models.ForeignKey(PlayerProfile, on_delete=models.CASCADE, related_name='experiments')
    deck = models.ForeignKey('decks.Deck', on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    deck_name = models.CharField(max_length=100)
    mode = models.CharField(max_length=6, choices=MODES, default=DUEL)
    kind = models.CharField(max_length=8, choices=KINDS, default=MATCH)
    first = models.CharField(max_length=4, choices=FIRST, default='any')     # quem comeca as partidas
    # O que se compara (ver laboratorio/planos.py); vazio no confronto
    plan = models.JSONField(default=dict, blank=True)
    level = models.CharField(max_length=10)
    games_total = models.PositiveSmallIntegerField()          # no maximo: a comparacao para antes quando ja da para concluir
    seed = models.PositiveIntegerField()
    # {'deck': lista, 'opponents': [lista, ...]}; ver laboratorio/lists.py
    lists = models.JSONField()
    baseline = models.ForeignKey('self', on_delete=models.SET_NULL, null=True, blank=True, related_name='retests')
    job = models.ForeignKey(Job, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    status = models.CharField(max_length=10, choices=STATUS, default=QUEUED)
    created_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']

    @property
    def is_open(self):
        return self.status in (self.QUEUED, self.RUNNING)


class ExperimentGame(models.Model):
    """O resumo de uma partida simulada, do ponto de vista do deck testado."""
    WIN, LOSS, NONE = 'win', 'loss', 'none'
    RESULTS = [(WIN, 'Venceu'), (LOSS, 'Perdeu'), (NONE, 'Sem vencedor')]

    experiment = models.ForeignKey(Experiment, on_delete=models.CASCADE, related_name='games')
    number = models.PositiveSmallIntegerField()               # a ordem em que foi jogada
    # Qual lista jogou e com que semente (planos.py): o mesmo bloco com listas diferentes e a mesma partida
    arm = models.PositiveSmallIntegerField(default=0)
    block = models.PositiveIntegerField(default=0)
    result = models.CharField(max_length=5, choices=RESULTS)
    # O que foi medido: ver laboratorio/collect.py
    data = models.JSONField(default=dict)
    seconds = models.FloatField(default=0)
    # A partida contada lance a lance, comprimida (laboratorio/narrar.py); so nas que valem a pena rever
    story = models.TextField(blank=True, default='')

    class Meta:
        ordering = ['number']
        constraints = [models.UniqueConstraint(fields=['experiment', 'number'], name='experiment_game_number'),
                       models.UniqueConstraint(fields=['experiment', 'arm', 'block'], name='experiment_game_block')]


class Lembranca(models.Model):
    """O que um teste de troca mostrou, guardado quando ele e apagado: a Oficina nao pode sugerir de novo o que ja nao ajudou."""
    owner = models.ForeignKey(PlayerProfile, on_delete=models.CASCADE, related_name='+')
    commander = models.CharField(max_length=200, db_index=True)       # nome: vale para qualquer impressao e qualquer copia do deck
    rows = models.JSONField(default=list)                             # evidence.results_of, sem o id e a data
    tested_at = models.DateTimeField()

    class Meta:
        ordering = ['-tested_at']
