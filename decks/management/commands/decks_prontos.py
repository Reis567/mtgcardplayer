from django.core.management.base import BaseCommand

from decks import ready


class Command(BaseCommand):
    help = 'PRONTOS: cria ou atualiza os Commander de loja e os decks dos mundiais. Repetir nao duplica nada.'

    def handle(self, *args, **options):
        done = ready.sync()
        self.stdout.write('Decks prontos: %d gravados, %d ja estavam certos.' % (done['made'], done['same']))
        if done['missing']:
            self.stdout.write(self.style.WARNING('Sem todas as cartas no catalogo: %s' % ', '.join(done['missing'])))
