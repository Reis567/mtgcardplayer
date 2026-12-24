from django.core.management.base import BaseCommand, CommandError

from accounts.models import PlayerProfile


class Command(BaseCommand):
    help = 'Tira a senha de um perfil (para quando o dono esqueceu). Uso: limpar_senha_perfil <slug>'

    def add_arguments(self, parser):
        parser.add_argument('slug', nargs='?', help='Slug do perfil, como aparece em /perfis/<slug>/')

    def handle(self, *args, **options):
        if not options['slug']:
            for profile in PlayerProfile.objects.exclude(pin_hash='').order_by('nickname'):
                self.stdout.write('%s (%s)' % (profile.slug, profile.nickname))
            return
        try:
            profile = PlayerProfile.objects.get(slug=options['slug'])
        except PlayerProfile.DoesNotExist:
            raise CommandError('Nao existe perfil com o slug "%s".' % options['slug'])
        if not profile.pin_hash:
            self.stdout.write('O perfil %s ja esta sem senha.' % profile.nickname)
            return
        profile.pin_hash = ''
        profile.save(update_fields=['pin_hash'])
        self.stdout.write(self.style.SUCCESS('Senha do perfil %s removida.' % profile.nickname))
