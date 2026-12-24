import time

from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = ('Marca a impressao principal de cada carta (Card.is_primary), a que o catalogo e as '
            'buscas mostram. Rode depois do migrate; o import_cards ja chama ao final.')

    def add_arguments(self, parser):
        parser.add_argument('--batch-size', type=int, default=500,
                            help='Quantas linhas gravar por transacao (default: 500)')

    def handle(self, *args, **options):
        from cards.printings import recompute_primary

        started = time.time()
        stats = recompute_primary(batch_size=max(options['batch_size'], 1))
        self.stdout.write(self.style.SUCCESS(
            f'Impressoes: {stats["prints"]}. Cartas: {stats["cards"]}. '
            f'Marcadas agora: {stats["marked"]}, desmarcadas: {stats["cleared"]} '
            f'({time.time() - started:.1f}s)'
        ))
