from django.db import models
from django.utils.text import slugify
import uuid


def _legacy_session_key():
    return uuid.uuid4().hex


class PlayerProfile(models.Model):
    """Jogador da mesa. Os pre-definidos (Ze, Reis, Laura...) vem do LifeCounter."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    # Campo antigo (um perfil por aba). Mantido so para nao quebrar dados existentes.
    session_key = models.CharField(max_length=40, unique=True, db_index=True, default=_legacy_session_key)
    nickname = models.CharField(max_length=30)
    slug = models.SlugField(max_length=50, unique=True, null=True, blank=True)
    photo = models.ImageField(upload_to='profiles/', blank=True, null=True)
    avatar_url = models.URLField(blank=True, null=True)
    avatar_color = models.CharField(max_length=7, default='#c9a24b')
    # Perfil pre-definido da mesa (sincronizado do LifeCounter)
    is_preset = models.BooleanField(default=False)
    # Perfis inativos nao aparecem na tela de escolha, mas mantem o historico
    active = models.BooleanField(default=True)
    lifecounter_id = models.PositiveIntegerField(null=True, blank=True, unique=True)
    lifecounter_photo = models.URLField(blank=True, default='')
    # Senha opcional do perfil (so o resumo; vazio = perfil aberto, entra com um toque)
    pin_hash = models.CharField(max_length=128, blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)
    last_seen = models.DateTimeField(auto_now=True)
    is_online = models.BooleanField(default=False)

    games_played = models.PositiveIntegerField(default=0)
    games_won = models.PositiveIntegerField(default=0)

    # AUTOPAY: modulos do Assistente de Jogo que este jogador ligou ({'autopay': True}).
    # Fica no perfil para valer em qualquer aparelho e em qualquer partida; os modulos
    # que existem estao em engine/assist/__init__.py.
    assist = models.JSONField(default=dict, blank=True)

    # BOT: perfil de sistema de um oponente controlado pela maquina (engine/bot). Fica sempre
    # com active=False: nao aparece na escolha de perfil, no placar, no grupo nem em busca, e
    # ninguem entra nele. bot_level: 'noob', 'medio', 'bom' ou 'hard'.
    is_bot = models.BooleanField(default=False, db_index=True)
    bot_level = models.CharField(max_length=10, blank=True, default='')

    class Meta:
        ordering = ['-is_preset', 'nickname']

    def __str__(self):
        return self.nickname

    @staticmethod
    def unique_slug(name, exclude_pk=None):
        base = slugify(name) or 'jogador'
        slug = base
        number = 2
        others = PlayerProfile.objects.all()
        if exclude_pk:
            others = others.exclude(pk=exclude_pk)
        while others.filter(slug=slug).exists():
            slug = f'{base}-{number}'
            number += 1
        return slug

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = PlayerProfile.unique_slug(self.nickname, exclude_pk=self.pk)
        super().save(*args, **kwargs)

    # PAGINAS: ponto unico de "quem e gente da turma". Toda lista de jogadores (escolha de
    # perfil, placar, grupo, adversarios, quem pode assistir) passa por aqui: perfil oculto
    # e perfil de bot ficam de fora, mesmo que um bot apareca ativo por engano.
    @classmethod
    def people(cls):
        return cls.objects.filter(active=True, is_bot=False)

    @property
    def listed(self):
        return self.active and not self.is_bot

    @property
    def has_pin(self):
        return bool(self.pin_hash)

    def set_pin(self, raw):
        from django.contrib.auth.hashers import make_password
        self.pin_hash = make_password(raw) if raw else ''

    def check_pin(self, raw):
        from django.contrib.auth.hashers import check_password
        return bool(self.pin_hash) and check_password(raw or '', self.pin_hash)

    @property
    def photo_url(self):
        if self.photo:
            return self.photo.url
        return self.avatar_url or ''

    @property
    def initials(self):
        parts = (self.nickname or '').split()
        if not parts:
            return '?'
        if len(parts) == 1:
            return parts[0][:1].upper()
        return (parts[0][:1] + parts[-1][:1]).upper()
