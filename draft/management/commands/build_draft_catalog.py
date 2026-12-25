import time

from django.core.management.base import BaseCommand

from draft import catalog


class Command(BaseCommand):
    help = 'Monta o catalogo do draft: colecoes, anos, tribos e a ficha de cada carta'

    def handle(self, *args, **options):
        started = time.time()
        data = catalog.build()
        self.stdout.write(self.style.SUCCESS(
            f'Draft: {len(data["sets"])} colecoes, {sum(row["cards"] for row in data["years"])} cartas em {len(data["years"])} anos, '
            f'{len(data["tribes"])} tribos em {time.time() - started:.1f}s'))
