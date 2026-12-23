import time

from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = 'Remonta os indices derivados do catalogo (comandantes, estilos de jogo e sinergia)'

    def add_arguments(self, parser):
        parser.add_argument('--only', choices=['commanders', 'synergy'],
                            help='Monta so um dos indices')

    def handle(self, *args, **options):
        only = options.get('only')

        if only in (None, 'commanders'):
            from cards import commanders

            started = time.time()
            index = commanders.get_index(force=True)
            self.stdout.write(self.style.SUCCESS(
                f'Comandantes: {len(index["entries"])} em {time.time() - started:.1f}s'
            ))

        if only in (None, 'synergy'):
            from cards import synergy

            started = time.time()

            def progress(done, total):
                self.stdout.write(f'  sinergia: {done}/{total} cartas...')

            index = synergy.rebuild(progress)
            self.stdout.write(self.style.SUCCESS(
                f'Sinergia: {len(index["cards"])} cartas em {time.time() - started:.1f}s'
            ))
