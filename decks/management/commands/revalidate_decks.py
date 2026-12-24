from django.core.management.base import BaseCommand

from django.db.models import Prefetch

from decks.models import Deck, DeckCard
from decks.service import revalidate


class Command(BaseCommand):
    help = ('Confere todos os decks com as regras e a lista de banidas de hoje e atualiza quem está '
            '"pronto para jogar". Rode depois do deploy e depois de cada import_cards.')

    def add_arguments(self, parser):
        parser.add_argument('--dry-run', action='store_true', help='Só mostra o que mudaria, sem gravar.')

    def handle(self, *args, **options):
        dry = options['dry_run']
        # So a lista principal entra na conferencia (sideboard e maybeboard nao contam)
        main = Prefetch('all_cards', queryset=DeckCard.objects.select_related('card'), to_attr='main_cards')
        decks = Deck.visible().select_related('commander', 'partner_commander', 'owner').prefetch_related(main)
        changed = 0
        for deck in decks:
            was = deck.is_valid
            check = revalidate(deck, deck.main_cards, save=not dry)
            if not check.changed:
                continue
            changed += 1
            state = '%s -> %s' % ('pronto' if was else 'pendente', 'pronto' if check.is_valid else 'pendente')
            self.stdout.write('%s (%s): %s' % (deck.name, deck.owner.nickname, state))
            for message in check.messages:
                self.stdout.write('    ' + message)
        self.stdout.write('%d deck(s) conferido(s), %d %s.' % (
            decks.count(), changed, 'mudariam' if dry else 'atualizado(s)'))
