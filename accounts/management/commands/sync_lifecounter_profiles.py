"""
Traz os perfis da mesa (nome, cor e foto) do LifeCounter.

    python manage.py sync_lifecounter_profiles
    python manage.py sync_lifecounter_profiles --map Reis2=reis   # perfil antigo vira o "reis"
    python manage.py sync_lifecounter_profiles --hide-others      # esconde quem nao veio de la

As fotos ficam em MEDIA_ROOT/profiles (fora do repositorio).
"""
from io import BytesIO

import requests
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from accounts.models import PlayerProfile
from accounts.photos import process_photo

HEADERS = {'User-Agent': 'MTGCardsApp/1.0', 'Accept': 'application/json'}


class Command(BaseCommand):
    help = 'Sincroniza os perfis de jogador com o LifeCounter'

    def add_arguments(self, parser):
        parser.add_argument('--map', action='append', default=[], metavar='APELIDO=slug',
                            help='Liga um perfil existente (pelo apelido) a um perfil do LifeCounter')
        parser.add_argument('--hide-others', action='store_true',
                            help='Marca como inativos os perfis que nao vieram do LifeCounter')
        parser.add_argument('--photos', action='store_true', help='Baixa as fotos de novo mesmo sem mudanca')

    def handle(self, *args, **options):
        explicit = {}
        for item in options['map']:
            if '=' not in item:
                raise CommandError(f'--map espera APELIDO=slug, recebeu {item!r}')
            nickname, slug = item.split('=', 1)
            explicit[slug.strip()] = nickname.strip()

        base = settings.LIFECOUNTER_API.rstrip('/')
        response = requests.get(f'{base}/profiles/', headers=HEADERS, timeout=30)
        response.raise_for_status()
        remote_profiles = response.json()

        synced = []
        for remote in remote_profiles:
            profile, how = self._find(remote, explicit)
            if profile is None:
                profile, how = PlayerProfile(), 'criado'

            profile.lifecounter_id = remote['id']
            profile.nickname = remote['name'][:30]
            if not PlayerProfile.objects.filter(slug=remote['slug']).exclude(pk=profile.pk).exists():
                profile.slug = remote['slug']
            if remote.get('color'):
                profile.avatar_color = remote['color']
            profile.is_preset = True
            profile.active = True

            photo_url = remote.get('photo_url') or ''
            photo_note = ''
            if photo_url and (options['photos'] or photo_url != profile.lifecounter_photo or not profile.photo):
                try:
                    photo = requests.get(photo_url, headers=HEADERS, timeout=60)
                    photo.raise_for_status()
                    processed = process_photo(BytesIO(photo.content))
                    if profile.photo:
                        profile.photo.delete(save=False)
                    profile.photo.save(f"{remote['slug']}.jpg", processed, save=False)
                    profile.lifecounter_photo = photo_url
                    photo_note = ' +foto'
                except (requests.RequestException, ValueError) as exc:
                    photo_note = f' (foto falhou: {exc})'

            profile.save()
            synced.append(profile.pk)
            self.stdout.write(f'{how:<22} {profile.nickname}{photo_note}')

        if options['hide_others']:
            hidden = PlayerProfile.objects.exclude(pk__in=synced).filter(active=True)
            for profile in hidden:
                self.stdout.write(f'escondido              {profile.nickname}')
            hidden.update(active=False)

        self.stdout.write(self.style.SUCCESS(f'{len(synced)} perfis sincronizados'))

    def _find(self, remote, explicit):
        profile = PlayerProfile.objects.filter(lifecounter_id=remote['id']).first()
        if profile:
            return profile, 'atualizado'
        nickname = explicit.get(remote['slug'])
        if nickname:
            profile = PlayerProfile.objects.filter(nickname__iexact=nickname, is_bot=False).first()
            if profile is None:
                raise CommandError(f'--map: nao existe perfil com o apelido {nickname!r}')
            return profile, f'ligado ({nickname})'
        # PAGINAS: perfil de bot nunca e ligado a uma pessoa do contador (ele ficaria ativo)
        profile = PlayerProfile.objects.filter(nickname__iexact=remote['name'], is_bot=False).order_by('created_at').first()
        if profile:
            return profile, 'ligado pelo nome'
        return None, ''
