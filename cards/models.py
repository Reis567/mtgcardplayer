from django.db import models


# "Colecao" das cartas inventadas na pagina Criar cartas (treino/cartas.py)
INVENTED = 'xinv'


class RealCards(models.Manager):
    """So as cartas que existem: catalogo, buscas, decks, draft e laboratorio leem por aqui."""
    def get_queryset(self):
        return super().get_queryset().exclude(set_code=INVENTED)


class Card(models.Model):
    RARITY_CHOICES = [
        ('common', 'Common'),
        ('uncommon', 'Uncommon'),
        ('rare', 'Rare'),
        ('mythic', 'Mythic'),
        ('special', 'Special'),
        ('bonus', 'Bonus'),
    ]

    # Layouts que possuem duas faces
    DOUBLE_FACED_LAYOUTS = [
        'transform',        # Werewolves, Innistrad (vira ao transformar)
        'modal_dfc',        # MDFCs de Zendikar/Strixhaven (escolhe qual lado jogar)
        'reversible_card',  # Cartas reversiveis
        'flip',             # Cartas flip de Kamigawa (viram de cabeca pra baixo)
        'meld',             # Cartas que combinam (Brisela, etc)
    ]

    scryfall_id = models.UUIDField(unique=True, db_index=True)
    name = models.CharField(max_length=255, db_index=True)
    mana_cost = models.CharField(max_length=100, blank=True, null=True)
    cmc = models.FloatField(default=0)
    type_line = models.CharField(max_length=255, db_index=True)
    oracle_text = models.TextField(blank=True, null=True)
    colors = models.CharField(max_length=50, blank=True, default='')
    color_identity = models.CharField(max_length=50, blank=True, default='')
    set_code = models.CharField(max_length=10, db_index=True)
    set_name = models.CharField(max_length=255)
    rarity = models.CharField(max_length=20, choices=RARITY_CHOICES)
    image_small = models.URLField(max_length=500, blank=True, null=True)
    image_normal = models.URLField(max_length=500, blank=True, null=True)
    image_large = models.URLField(max_length=500, blank=True, null=True)
    power = models.CharField(max_length=10, blank=True, null=True)
    toughness = models.CharField(max_length=10, blank=True, null=True)
    loyalty = models.CharField(max_length=10, blank=True, null=True)

    # Double-Faced Card (DFC) support
    layout = models.CharField(max_length=30, blank=True, default='normal')

    # Dados extras do Scryfall (preenchidos pelo import_cards; vazios ate a
    # primeira importacao depois da migracao)
    oracle_id = models.UUIDField(null=True, blank=True, db_index=True)
    released_at = models.DateField(null=True, blank=True)
    edhrec_rank = models.PositiveIntegerField(null=True, blank=True, db_index=True)
    # legal, banned, not_legal ou '' (desconhecido)
    commander_legal = models.CharField(max_length=12, blank=True, default='')
    keywords = models.CharField(max_length=500, blank=True, default='')
    price_usd = models.FloatField(null=True, blank=True)
    game_changer = models.BooleanField(default=False)
    digital = models.BooleanField(default=False)
    # Impressao promocional, sem borda, showcase etc. (evitada como imagem padrao)
    is_variant = models.BooleanField(default=False)
    # Cada linha e uma impressao; uma por carta leva esta marca e e a que o catalogo
    # e as buscas mostram. Calculada por cards.printings (comando mark_primary_cards,
    # chamado tambem ao final do import_cards). Falsa em todas ate a primeira execucao.
    # O indice dela e o card_primary_browse, la embaixo.
    is_primary = models.BooleanField(default=False)
    # DRAFT: preenchidos pelo import_cards; None ate a primeira importacao depois da migracao.
    # booster: a impressao sai em pacote de verdade (False = so em deck pronto, caixa, colecionador...).
    booster = models.BooleanField(null=True, blank=True)
    collector_number = models.CharField(max_length=12, null=True, blank=True)
    set_type = models.CharField(max_length=20, null=True, blank=True)

    # Back face data (para transform, modal_dfc, flip, etc)
    back_face_name = models.CharField(max_length=255, blank=True, null=True)
    back_face_mana_cost = models.CharField(max_length=100, blank=True, null=True)
    back_face_type_line = models.CharField(max_length=255, blank=True, null=True)
    back_face_oracle_text = models.TextField(blank=True, null=True)
    back_face_power = models.CharField(max_length=10, blank=True, null=True)
    back_face_toughness = models.CharField(max_length=10, blank=True, null=True)
    back_face_loyalty = models.CharField(max_length=10, blank=True, null=True)
    back_face_image_small = models.URLField(max_length=500, blank=True, null=True)
    back_face_image_normal = models.URLField(max_length=500, blank=True, null=True)
    back_face_image_large = models.URLField(max_length=500, blank=True, null=True)

    def is_double_faced(self):
        """Retorna True se a carta tem duas faces"""
        return self.layout in self.DOUBLE_FACED_LAYOUTS

    def is_transformable(self):
        """Retorna True se a carta pode transformar durante o jogo"""
        return self.layout in ['transform', 'flip']

    def is_modal(self):
        """Retorna True se e MDFC (escolhe qual lado jogar)"""
        return self.layout == 'modal_dfc'

    objects = RealCards()
    every = models.Manager()       # com as inventadas: a mesa de treino e o replay

    class Meta:
        ordering = ['name']
        indexes = [
            # So as impressoes principais (uma por carta), ja na ordem "mais usadas" e com
            # as colunas que o catalogo filtra e ordena. As buscas leem este indice em vez
            # das linhas da tabela, que sao largas (imagens, verso) e custam caro de varrer.
            models.Index(
                fields=['edhrec_rank', 'name', 'type_line', 'color_identity', 'cmc', 'power',
                        'toughness', 'rarity', 'set_code', 'oracle_id', 'oracle_text'],
                name='card_primary_browse', condition=models.Q(is_primary=True),
            ),
            # Filtro de raridade: as impressoes de cada carta ja na ordem de preferencia
            # (a principal primeiro), para achar a melhor de cada uma sem ler a tabela
            models.Index(
                fields=['rarity', 'oracle_id', '-is_primary', 'digital', 'is_variant', '-released_at'],
                name='card_rarity_prints',
            ),
        ]

    def __str__(self):
        return f"{self.name} ({self.set_code.upper()})"

    def get_colors_display(self):
        if not self.colors:
            return 'Colorless'
        color_map = {'W': 'White', 'U': 'Blue', 'B': 'Black', 'R': 'Red', 'G': 'Green'}
        return ', '.join(color_map.get(c, c) for c in self.colors.split(',') if c)


class CardUsage(models.Model):
    """Dados de uso real no Commander (o que e jogado junto com um comandante ou com
    uma carta), buscados na fonte externa por cards.usage e guardados aqui.

    Uma linha por pagina da fonte. `payload` ja vem enxuto (so nomes e numeros).
    Resposta ruim nunca apaga um `payload` bom: so conta em `failures`.
    """
    COMMANDER, CARD, PARTNERS, TOP = 'commander', 'card', 'partners', 'top'
    KIND_CHOICES = [
        (COMMANDER, 'Comandante'), (CARD, 'Carta'), (PARTNERS, 'Parceiros'), (TOP, 'Mais jogados'),
    ]
    OK, MISSING = 'ok', 'missing'

    kind = models.CharField(max_length=12, choices=KIND_CHOICES)
    # Endereco da pagina na fonte (so letras, numeros e hifens, feito do nome da carta)
    key = models.CharField(max_length=220)
    name = models.CharField(max_length=255, blank=True, default='')
    # ok: tem dados. missing: a fonte nao conhece esta carta.
    status = models.CharField(max_length=8, default=OK)
    payload = models.JSONField(default=dict, blank=True)
    # Ultima resposta aproveitada (dados ou "nao existe") e ultima tentativa
    fetched_at = models.DateTimeField(null=True, blank=True)
    checked_at = models.DateTimeField(null=True, blank=True)
    failures = models.PositiveSmallIntegerField(default=0)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['kind', 'key'], name='card_usage_kind_key')]

    def __str__(self):
        return f'{self.kind}:{self.key} ({self.status})'


class CardPt(models.Model):
    """Nome, tipo e texto oficiais em portugues de uma carta (uma linha por oracle_id),
    trazidos do Scryfall pelo comando import_portugues. Sem linha = nunca saiu em portugues.

    O texto e o IMPRESSO na colecao `set_code`: pode ser de uma regra antiga. Quem mostra
    compara com o texto atual em ingles (cards.portugues.notice).
    """
    oracle_id = models.UUIDField(unique=True)
    name_en = models.CharField(max_length=255, db_index=True)       # como em Card.name ("Frente // Verso")
    name = models.CharField(max_length=255)
    type_line = models.CharField(max_length=255, blank=True, default='')
    text = models.TextField(blank=True, default='')
    back_name = models.CharField(max_length=255, blank=True, default='')
    back_type_line = models.CharField(max_length=255, blank=True, default='')
    back_text = models.TextField(blank=True, default='')
    # Outros nomes que a carta ja teve em portugues, um por linha: servem para a busca
    other_names = models.TextField(blank=True, default='')
    set_code = models.CharField(max_length=10, blank=True, default='')
    released_at = models.DateField(null=True, blank=True)
    # Nome sem acento nem pontuacao, para a busca por pedaco
    name_key = models.TextField(blank=True, default='')
    # Texto das duas faces sem acento nem pontuacao, com espaco nas pontas (portugues.search_key)
    search_text = models.TextField(blank=True, default='')

    def __str__(self):
        return f'{self.name} ({self.name_en})'
