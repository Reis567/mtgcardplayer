from django.db import models
from accounts.models import PlayerProfile
from cards.models import Card
from decks.models import Deck
from .history import GameQuerySet, GamePlayerQuerySet
import uuid


class Game(models.Model):
    """Partida de Commander, ou de draft (format 'limited': 1 contra 1, 20 de vida, sem comandante)"""
    STATUS_CHOICES = [
        ('setup', 'Configurando'),
        ('mulligans', 'Mulligans'),
        ('active', 'Em Andamento'),
        ('paused', 'Pausado'),
        ('finished', 'Finalizado'),
    ]

    PHASE_CHOICES = [
        ('untap', 'Desvirar'),
        ('upkeep', 'Manutencao'),
        ('draw', 'Compra'),
        ('main1', 'Primeira Fase Principal'),
        ('combat_begin', 'Inicio do Combate'),
        ('combat_attackers', 'Declarar Atacantes'),
        ('combat_blockers', 'Declarar Bloqueadores'),
        ('combat_damage', 'Dano de Combate'),
        ('combat_end', 'Fim do Combate'),
        ('main2', 'Segunda Fase Principal'),
        ('end', 'Fase Final'),
        ('cleanup', 'Limpeza'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='setup')

    turn_number = models.PositiveIntegerField(default=0)
    active_player_seat = models.PositiveSmallIntegerField(default=0)
    current_phase = models.CharField(max_length=20, choices=PHASE_CHOICES, default='untap')

    created_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    # Tipo da partida. So a 'normal' entra em historico, estatisticas e rankings;
    # 'test' e a partida de teste (nao fica salva) e 'solo' e a partida contra a maquina.
    KIND_CHOICES = [
        ('normal', 'Normal'),
        ('test', 'Teste'),
        ('solo', 'Contra a maquina'),
        ('bots', 'Com bots'),            # SALA: mesa de amigos completada com bots: nao conta para ninguem
        ('draft', 'Draft'),          # MESA-LIMITADA: jogo de uma partida do torneio de um draft
        ('pod', 'Draft de Commander'),   # a mesa unica de um draft de Commander (draft/pod.py)
    ]
    kind = models.CharField(max_length=10, choices=KIND_CHOICES, default='normal', db_index=True)

    # MESA-LIMITADA: as regras da mesa. 'limited' = 20 de vida, sem zona de comando nem dano de
    # comandante (game/limited.py cria essas partidas)
    FORMAT_CHOICES = [('commander', 'Commander'), ('limited', 'Limitado')]
    format = models.CharField(max_length=10, choices=FORMAT_CHOICES, default='commander')

    winner = models.ForeignKey(
        'GamePlayer',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='games_won'
    )

    # Organizacao visual da mesa que precisa sobreviver a recarga e a reinicio
    # do servidor: {'arrows': [...], 'stacks': {assento: [...]}}
    table_state = models.JSONField(default=dict, blank=True)

    # Game.objects.counted(): so as partidas que entram em historico e estatistica (game/history.py)
    objects = GameQuerySet.as_manager()

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"Game {str(self.id)[:8]} - Turn {self.turn_number}"

    @property
    def counts_for_history(self):
        """Partida de verdade entre jogadores: a unica que entra em historico e estatisticas."""
        return self.kind == 'normal'

    @property
    def is_limited(self):
        return self.format == 'limited'

    @property
    def starting_life(self):
        return 20 if self.is_limited else 40

    @property
    def table_title(self):
        """Nome da partida nas paginas: o da sala de onde ela saiu ou, no draft, a rodada e o jogo."""
        name = getattr(getattr(self, 'lobby', None), 'name', '')
        if name:
            return name
        if self.kind == 'solo' and hasattr(self, 'treino'):
            return 'Mesa de treino'
        if self.kind not in ('draft', 'pod'):
            return 'Partida de Commander'
        from .limited import match_label
        return match_label(self)

    def get_active_player(self):
        return self.players.filter(seat_position=self.active_player_seat).first()


class GamePlayer(models.Model):
    """Jogador em uma partida"""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    game = models.ForeignKey(Game, on_delete=models.CASCADE, related_name='players')
    player = models.ForeignKey(PlayerProfile, on_delete=models.CASCADE)
    deck = models.ForeignKey(Deck, on_delete=models.PROTECT)
    seat_position = models.PositiveSmallIntegerField()

    life = models.IntegerField(default=40)
    poison_counters = models.PositiveSmallIntegerField(default=0)

    is_alive = models.BooleanField(default=True)
    has_lost = models.BooleanField(default=False)
    has_won = models.BooleanField(default=False)

    lands_played_this_turn = models.PositiveSmallIntegerField(default=0)

    # Marcadores livres do jogador (energia, experiencia...): {cor: quantidade}
    counters = models.JSONField(default=dict, blank=True)
    # Ids das ultimas acoes aplicadas deste jogador: uma acao reenviada depois
    # de uma queda de conexao nao vale duas vezes
    recent_action_ids = models.JSONField(default=list, blank=True)

    # GamePlayer.objects.counted(): so os assentos de partidas que contam (game/history.py)
    objects = GamePlayerQuerySet.as_manager()

    class Meta:
        unique_together = ['game', 'seat_position']
        ordering = ['seat_position']

    def __str__(self):
        return f"{self.player.nickname} (Seat {self.seat_position})"


class CommanderDamage(models.Model):
    """Rastreamento de dano de comandante (21 = derrota)"""
    game = models.ForeignKey(Game, on_delete=models.CASCADE, related_name='commander_damage')
    target_player = models.ForeignKey(
        GamePlayer,
        on_delete=models.CASCADE,
        related_name='commander_damage_received'
    )
    source_player = models.ForeignKey(
        GamePlayer,
        on_delete=models.CASCADE,
        related_name='commander_damage_dealt'
    )
    commander_card = models.ForeignKey(Card, on_delete=models.PROTECT)
    damage = models.PositiveIntegerField(default=0)

    class Meta:
        unique_together = ['game', 'target_player', 'source_player', 'commander_card']

    def __str__(self):
        return f"{self.source_player} -> {self.target_player}: {self.damage}"


class GameObject(models.Model):
    """Objeto de jogo - representa uma carta em qualquer zona"""
    ZONE_CHOICES = [
        ('library', 'Biblioteca'),
        ('hand', 'Mao'),
        ('battlefield', 'Campo de Batalha'),
        ('graveyard', 'Cemiterio'),
        ('exile', 'Exilio'),
        ('command', 'Zona de Comando'),
        ('stack', 'Pilha'),
    ]

    BATTLEFIELD_ROW_CHOICES = [
        ('creatures', 'Criaturas'),
        ('enchantments', 'Encantamentos/Artefatos'),
        ('lands', 'Terrenos'),
        ('other', 'Outros'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    game = models.ForeignKey(Game, on_delete=models.CASCADE, related_name='game_objects')
    card = models.ForeignKey(Card, on_delete=models.PROTECT, null=True, blank=True)

    # Token support - when card is null, these fields define the token
    is_token = models.BooleanField(default=False)
    token_name = models.CharField(max_length=100, blank=True, default='')
    token_type = models.CharField(max_length=100, blank=True, default='')
    token_power = models.CharField(max_length=10, blank=True, default='')
    token_toughness = models.CharField(max_length=10, blank=True, default='')
    token_colors = models.CharField(max_length=50, blank=True, default='')
    token_abilities = models.TextField(blank=True, default='')

    owner = models.ForeignKey(GamePlayer, on_delete=models.CASCADE, related_name='owned_objects')
    controller = models.ForeignKey(GamePlayer, on_delete=models.CASCADE, related_name='controlled_objects')

    zone = models.CharField(max_length=20, choices=ZONE_CHOICES)
    zone_position = models.PositiveIntegerField(default=0)

    # Battlefield organization
    battlefield_row = models.CharField(max_length=20, choices=BATTLEFIELD_ROW_CHOICES, default='other')

    is_tapped = models.BooleanField(default=False)
    is_face_down = models.BooleanField(default=False)
    is_transformed = models.BooleanField(default=False)  # Para DFCs - mostra face traseira

    # Reveal mechanics (for scry, reveal effects)
    is_revealed = models.BooleanField(default=False)
    revealed_to = models.JSONField(default=list, blank=True)  # Player IDs who can see

    counters = models.JSONField(default=dict, blank=True)
    damage_marked = models.PositiveIntegerField(default=0)

    is_commander = models.BooleanField(default=False)
    commander_cast_count = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ['zone', 'zone_position']

    def __str__(self):
        name = self.token_name if self.is_token else (self.card.name if self.card else 'Unknown')
        return f"{name} ({self.zone}) - {self.controller.player.nickname}"


class GameAction(models.Model):
    """Log de acoes do jogo"""
    ACTION_TYPES = [
        ('game_start', 'Inicio do Jogo'),
        ('draw', 'Comprar'),
        ('play_land', 'Jogar Terreno'),
        ('cast_spell', 'Lancar Magia'),
        ('activate', 'Ativar Habilidade'),
        ('tap', 'Virar'),
        ('untap', 'Desvirar'),
        ('attack', 'Atacar'),
        ('block', 'Bloquear'),
        ('damage', 'Dano'),
        ('life_change', 'Mudanca de Vida'),
        ('zone_change', 'Mudanca de Zona'),
        ('counter_change', 'Mudanca de Marcadores'),
        ('phase_change', 'Mudanca de Fase'),
        ('turn_change', 'Mudanca de Turno'),
        ('concede', 'Conceder'),
        ('win', 'Vitoria'),
        ('lose', 'Derrota'),
        ('chat', 'Chat'),
        ('manual', 'Acao Manual'),
        # New actions for library manipulation
        ('scry', 'Videncia'),
        ('look_top', 'Ver Topo'),
        ('put_top', 'Colocar no Topo'),
        ('put_bottom', 'Colocar no Fundo'),
        ('reveal', 'Revelar'),
        ('shuffle_into', 'Embaralhar Dentro'),
        # Token actions
        ('create_token', 'Criar Token'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    game = models.ForeignKey(Game, on_delete=models.CASCADE, related_name='actions')
    action_type = models.CharField(max_length=20, choices=ACTION_TYPES)
    player = models.ForeignKey(GamePlayer, on_delete=models.CASCADE, null=True, blank=True)

    data = models.JSONField(default=dict, blank=True)
    display_text = models.TextField()

    timestamp = models.DateTimeField(auto_now_add=True)
    turn_number = models.PositiveIntegerField()
    phase = models.CharField(max_length=20)

    class Meta:
        ordering = ['timestamp']

    def __str__(self):
        return f"[T{self.turn_number}] {self.display_text}"


# MESA-LIMITADA: o fim de uma partida de draft, entregue ao torneio uma vez so (game/limited.py).
# Fica fora da linha da partida de proposito: o desfazer regrava a linha inteira de Game, e a
# marca de "ja avisei" nao pode voltar junto. A linha existe a partir do fim; `delivered_at`
# vazio = ainda dentro do prazo de desfazer o golpe final, ou o aviso falhou e sera tentado de novo.
class GameFinish(models.Model):
    game = models.OneToOneField(Game, on_delete=models.CASCADE, primary_key=True, related_name='finish')
    due_at = models.DateTimeField(db_index=True)
    reason = models.CharField(max_length=20, blank=True, default='')
    delivered_at = models.DateTimeField(null=True, blank=True, db_index=True)
    attempts = models.PositiveSmallIntegerField(default=0)

    def __str__(self):
        return f"Fim da partida {self.game_id} ({'entregue' if self.delivered_at else 'pendente'})"


# REPLAY: desfazer que sobrevive ao reinicio do servico. Uma linha por jogada que da para
# voltar (as ultimas de cada partida), com o retrato das linhas da partida de antes dela,
# comprimido. Quem grava e le e realtime/undo_store.py; a mesa continua usando a lista em
# memoria de realtime/consumers.py, que e recarregada daqui quando o processo recomeca.
class GameUndoEntry(models.Model):
    game = models.ForeignKey(Game, on_delete=models.CASCADE, related_name='undo_entries')
    seat = models.PositiveSmallIntegerField()
    action = models.CharField(max_length=40)
    label = models.CharField(max_length=80)
    snap = models.BinaryField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['id']

    def __str__(self):
        return f"Desfazer {self.action} (assento {self.seat})"


# REPLAY: ate onde a pilha de desfazer acompanhou a partida.
# last_action diz ate onde o registro (GameAction) da partida tinha ido na ultima vez em que
# a mesa gravou a pilha: se o registro andou sem a pilha ver (versao anterior do servico no
# ar, jogada por outro caminho), a pilha gravada nao vale mais e e descartada ao ser lida.
# undo_cids sao os ids dos ultimos pedidos de desfazer aplicados (separados por espaco): o
# reenvio de um deles depois de um reinicio nao desfaz outra jogada.
class GameUndoMark(models.Model):
    game = models.OneToOneField(Game, on_delete=models.CASCADE, primary_key=True, related_name='undo_mark')
    last_action = models.BigIntegerField(default=0)
    undo_cids = models.CharField(max_length=600, blank=True, default='')
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"Marca do desfazer ({self.game_id})"


# REPLAY: retrato publico da mesa no fim de cada turno e no fim da partida (o que quem
# assiste ve: campo, vida, marcadores, cemiterio, exilio e as contagens de mao e de
# biblioteca; nunca as cartas da mao nem a ordem da biblioteca). Um por turno: turno
# desfeito e passado de novo regrava o mesmo. Quem monta e le e game/replay.py.
class GameReplayFrame(models.Model):
    KIND_CHOICES = [('turn', 'Fim do turno'), ('end', 'Fim da partida')]

    game = models.ForeignKey(Game, on_delete=models.CASCADE, related_name='replay_frames')
    turn = models.PositiveIntegerField()
    kind = models.CharField(max_length=8, choices=KIND_CHOICES, default='turn')
    data = models.BinaryField()
    saved_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['turn']
        unique_together = ['game', 'turn']

    def __str__(self):
        return f"Retrato do turno {self.turn} ({self.kind})"
