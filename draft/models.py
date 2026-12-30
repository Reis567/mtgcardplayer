"""DRAFT: todo o estado de um draft vive aqui, no banco.

O servidor reinicia em publicacoes, entao nada do andamento fica so na memoria: pacotes, filas,
relogios, escolhas e montagem do deck sao linhas destas tabelas. Quem mexe nelas e draft/service.py,
sempre dentro de uma transacao (o SQLite do projeto usa IMMEDIATE: uma jogada por vez).
"""
import uuid

from django.db import models

from accounts.models import PlayerProfile
from cards.models import Card


class DraftEvent(models.Model):
    WAITING, DRAFTING, BUILDING, PLAYING, FINISHED, CANCELLED = (
        'waiting', 'drafting', 'building', 'playing', 'finished', 'cancelled')
    STATUS_CHOICES = [
        (WAITING, 'Esperando gente'), (DRAFTING, 'Escolhendo cartas'), (BUILDING, 'Montando os decks'),
        (PLAYING, 'Torneio em andamento'), (FINISHED, 'Terminado'), (CANCELLED, 'Cancelado'),
    ]
    OPEN = (WAITING, DRAFTING, BUILDING, PLAYING)

    SET, YEAR, GENERAL, TRIBAL, CUBE, PAUPER = 'set', 'year', 'general', 'tribal', 'cube', 'pauper'
    THEME, COLORS, CHAOS = 'theme', 'colors', 'chaos'
    KIND_CHOICES = [
        (SET, 'Por coleção'), (YEAR, 'Por ano'), (GENERAL, 'Geral'), (TRIBAL, 'Tribal'),
        (CUBE, 'Cubo'), (PAUPER, 'Só comuns'), (THEME, 'Por tema'), (COLORS, 'Por cores'), (CHAOS, 'Caos'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=80)
    host = models.ForeignKey(PlayerProfile, on_delete=models.CASCADE, related_name='hosted_drafts')
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default=WAITING, db_index=True)
    seats = models.PositiveSmallIntegerField(default=8)
    packs = models.PositiveSmallIntegerField(default=3)
    kind = models.CharField(max_length=10, choices=KIND_CHOICES, default=SET)
    # {'sets': ['dom', ...]} | {'from': 1997, 'to': 1999} | {'tribes': ['Goblin', ...]} | {}
    config = models.JSONField(default=dict, blank=True)
    # Tempo da primeira escolha do pacote (as seguintes tem menos: ha menos carta para ler). 0 = sem limite.
    pick_seconds = models.PositiveSmallIntegerField(default=60)
    build_seconds = models.PositiveSmallIntegerField(default=900)
    best_of = models.PositiveSmallIntegerField(default=3)
    fill_bots = models.BooleanField(default=True)
    bot_level = models.CharField(max_length=10, default='bom')

    pack_number = models.PositiveSmallIntegerField(default=0)     # rodada de pacotes em andamento (1, 2, 3)
    # Cresce a cada mudanca: a tela descarta estado velho e as filas de pacotes usam como ordem de chegada
    version = models.PositiveIntegerField(default=0)
    # Ultima vez que o relogio andou. Servidor parado ou ninguem conectado = o relogio nao anda (service.resume)
    clock_at = models.DateTimeField(null=True, blank=True)
    build_deadline = models.DateTimeField(null=True, blank=True)
    note = models.CharField(max_length=200, blank=True, default='')   # por que foi cancelado, ou aviso do servidor

    # Pausa pedida por alguem da mesa: nenhum prazo corre e ninguem escolhe
    paused_at = models.DateTimeField(null=True, blank=True)
    paused_by = models.CharField(max_length=80, blank=True, default='')
    # 'draft' passa pacotes; 'sealed' abre seis e vai direto para a montagem; 'piles' e o draft para dois (draft/piles.py)
    mode = models.CharField(max_length=10, default='draft')
    # De teste: fora das listas dos outros e do historico; apagado com tudo depois de service.TEST_HOURS
    test = models.BooleanField(default=False)
    # Surpresas sorteadas (draft/surprises.py). SEGREDO: a tela so recebe o que ja aconteceu
    fate = models.JSONField(default=dict, blank=True)
    # Draft para dois: as pilhas abertas e o monte. SEGREDO: o monte nunca sai do servidor
    piles = models.JSONField(default=dict, blank=True)
    # Draft de Commander: a partida unica que todos jogam no fim (draft/pod.py)
    table = models.ForeignKey('game.Game', on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    next = models.ForeignKey('self', on_delete=models.SET_NULL, null=True, blank=True, related_name='previous')   # "de novo com o mesmo grupo"

    created_at = models.DateTimeField(auto_now_add=True)
    started_at = models.DateTimeField(null=True, blank=True)
    build_started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.name} ({self.get_status_display()})'


class DraftSeat(models.Model):
    event = models.ForeignKey(DraftEvent, on_delete=models.CASCADE, related_name='places')
    player = models.ForeignKey(PlayerProfile, on_delete=models.CASCADE, related_name='draft_seats')
    position = models.PositiveSmallIntegerField()
    deck = models.ForeignKey('decks.Deck', on_delete=models.SET_NULL, null=True, blank=True, related_name='draft_seats')
    deck_ready = models.BooleanField(default=False)

    pick_deadline = models.DateTimeField(null=True, blank=True)    # prazo do pacote que esta na mao
    selected = models.CharField(max_length=24, blank=True, default='')   # carta marcada: e ela que vai se o tempo acabar
    missed = models.PositiveSmallIntegerField(default=0)           # prazos perdidos em seguida
    auto = models.BooleanField(default=False)                      # o servidor escolhe por ele ate ele voltar
    left = models.BooleanField(default=False)                      # saiu da mesa (pode voltar)
    notice = models.JSONField(default=dict, blank=True)            # ultimo aviso para o jogador (escolha automatica...)
    # {'main': [token da escolha, ...], 'basics': {'W': 8, ...}, 'auto': bool} e, no Commander, 'commander': token
    build = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ['position']
        constraints = [
            models.UniqueConstraint(fields=['event', 'player'], name='draft_seat_player'),
            models.UniqueConstraint(fields=['event', 'position'], name='draft_seat_position'),
        ]

    def __str__(self):
        return f'{self.player.nickname} @ {self.event.name}'


class DraftPack(models.Model):
    """Um pacote e o que ainda resta dentro dele. SECRETO: so quem esta com ele na mao pode ver."""
    event = models.ForeignKey(DraftEvent, on_delete=models.CASCADE, related_name='boosters')
    pack_number = models.PositiveSmallIntegerField()
    origin = models.PositiveSmallIntegerField()        # lugar que abriu
    holder = models.PositiveSmallIntegerField()        # lugar com quem esta
    arrived = models.PositiveIntegerField(default=0)   # ordem na fila do lugar
    size = models.PositiveSmallIntegerField(default=0)
    # [[token, id da carta], ...]. Os tokens mudam cada vez que o pacote passa de mao.
    cards = models.JSONField(default=list)

    class Meta:
        ordering = ['arrived', 'id']
        constraints = [models.UniqueConstraint(fields=['event', 'pack_number', 'origin'], name='draft_pack_origin')]


class DraftPick(models.Model):
    seat = models.ForeignKey(DraftSeat, on_delete=models.CASCADE, related_name='picks')
    card = models.ForeignKey(Card, on_delete=models.PROTECT, related_name='+')
    pack_number = models.PositiveSmallIntegerField()
    pick_number = models.PositiveSmallIntegerField()
    auto = models.BooleanField(default=False)
    token = models.CharField(max_length=24, db_index=True)
    seen = models.JSONField(default=list, blank=True)      # ids das cartas que estavam no pacote (para rever depois do torneio)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['pack_number', 'pick_number']
        constraints = [models.UniqueConstraint(fields=['seat', 'pack_number', 'pick_number'], name='draft_pick_once')]


class DraftCard(models.Model):
    """Ficha de draft de cada carta de papel (uma por oracle_id), feita uma vez por draft/catalog.py.

    Ano, geral, tribal, cubo e as notas dos bots saem daqui, sem varrer as 114 mil impressoes.
    """
    oracle_id = models.UUIDField(unique=True)
    card = models.ForeignKey(Card, on_delete=models.CASCADE, related_name='+')    # impressao que aparece no pacote
    first = models.ForeignKey(Card, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')    # a primeira impressao
    name = models.CharField(max_length=255)
    year = models.PositiveSmallIntegerField(db_index=True)     # ano da PRIMEIRA impressao em papel
    released = models.DateField()
    rarity = models.CharField(max_length=10)                   # common, uncommon, rare, mythic (da primeira impressao)
    pauper = models.BooleanField(default=False)                # ja saiu como comum em papel
    colors = models.CharField(max_length=5, blank=True, default='')      # cores do custo, na ordem WUBRG
    identity = models.CharField(max_length=5, blank=True, default='')
    cmc = models.FloatField(default=0)
    role = models.CharField(max_length=10)                     # creature, removal, trick, fixer, land, other
    score = models.FloatField(default=0, db_index=True)        # 0 a 100: forca em draft, um contra um
    usable = models.BooleanField(default=True)                 # serve para pacote montado por nos
    bot_ok = models.PositiveSmallIntegerField(default=2)       # 2 o bot joga inteira, 1 em parte, 0 nao joga
    # Nomes entre barras: '|Goblin|Warrior|'. `tribes` = o que a criatura e; `cares` = de que tribo o texto fala.
    tribes = models.CharField(max_length=200, blank=True, default='')
    cares = models.CharField(max_length=300, blank=True, default='')

    class Meta:
        indexes = [models.Index(fields=['usable', 'rarity', 'year'], name='draft_card_pool')]


class DraftCube(models.Model):
    """Cubo salvo por alguem do grupo: uma lista de cartas para draftar (draft/cubes.py). Todos usam; so o dono muda."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    owner = models.ForeignKey(PlayerProfile, on_delete=models.CASCADE, related_name='draft_cubes')
    name = models.CharField(max_length=60)
    text = models.TextField(blank=True, default='')            # a lista como a pessoa escreveu, para editar depois
    cards = models.JSONField(default=list)                     # ids das cartas achadas, repetidos quando a lista repete
    missing = models.JSONField(default=list, blank=True)       # nomes que nao foram achados
    source = models.CharField(max_length=200, blank=True, default='')     # endereco no CubeCobra, se veio de la
    art = models.CharField(max_length=500, blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-updated_at']

    def __str__(self):
        return self.name


class DraftCubeCopy(models.Model):
    """A lista do cubo como estava quando o draft foi criado. Fica fora do evento para nao pesar a cada jogada."""
    event = models.OneToOneField(DraftEvent, on_delete=models.CASCADE, related_name='cube_copy')
    name = models.CharField(max_length=60)
    cards = models.JSONField(default=list)


class DraftCatalog(models.Model):
    """O que a tela de criar draft oferece (colecoes, anos, tribos), ja calculado."""
    key = models.CharField(max_length=20, primary_key=True)
    payload = models.JSONField(default=dict)
    signature = models.CharField(max_length=80, blank=True, default='')
    built_at = models.DateTimeField(auto_now=True)
