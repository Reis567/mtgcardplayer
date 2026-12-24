"""Pre-aquece os dados de uso (cards.usage) para o site responder na hora.

Busca e guarda, uma pagina por vez e com pausa entre elas:

- os comandantes dos decks salvos no site (e as duplas deles);
- os comandantes mais jogados do formato (lista da propria fonte, completada pela
  popularidade que vem com o catalogo);
- com --cards N, as N cartas mais usadas (pagina de "cartas relacionadas").

    manage.py warm_usage                  # decks do site + 150 comandantes mais jogados
    manage.py warm_usage --top 400 --cards 300
    manage.py warm_usage --only "Atraxa, Praetors' Voice;Edgar Markov"
    manage.py warm_usage --force          # busca de novo mesmo o que ainda vale

So precisa de saida HTTPS para json.edhrec.com. Sem rede nada quebra: o comando
avisa e o site segue com o que ja tem guardado e com a heuristica local.
"""
import time

from django.core.management.base import BaseCommand

from cards import commanders, usage
from cards.models import Card, CardUsage


class Command(BaseCommand):
    help = 'Busca e guarda os dados de uso real dos comandantes (e cartas) mais jogados'

    def add_arguments(self, parser):
        parser.add_argument('--top', type=int, default=150, help='Quantos comandantes mais jogados aquecer')
        parser.add_argument('--cards', type=int, default=0, help='Quantas cartas mais usadas aquecer')
        parser.add_argument('--only', default='', help='So estes comandantes (nomes separados por ;)')
        parser.add_argument('--no-decks', action='store_true', help='Nao inclui os comandantes dos decks do site')
        parser.add_argument('--force', action='store_true', help='Busca de novo mesmo o que ainda vale')
        parser.add_argument('--pause', type=float, default=1.0, help='Segundos entre duas requisicoes')

    def handle(self, *args, **options):
        usage.MIN_INTERVAL = max(options['pause'], 0.3)
        self.force = options['force']
        self.counts = {'ok': 0, 'missing': 0, 'error': 0, 'fresh': 0}
        self.errors_in_a_row = 0
        started = time.time()
        index = commanders.get_index()

        jobs = []  # (tipo, chave, nome)
        seen = set()

        def add(kind, key, name):
            if key and (kind, key) not in seen:
                seen.add((kind, key))
                jobs.append((kind, key, name))

        def add_commander(entry, partner=None):
            names = [(entry['name'], '')] + ([(partner['name'], '')] if partner else [])
            add(usage.COMMANDER, usage.commander_key(names), ' + '.join(name for name, _ in names))
            for item in (entry, partner):
                if item and (item.get('partner') or item.get('kind') == 'background'
                             or 'time lord doctor' in (item.get('type_line') or '').lower()):
                    add(usage.PARTNERS, usage.slug(item['name']), item['name'])

        if options['only']:
            for name in [part.strip() for part in options['only'].split(';') if part.strip()]:
                entry = index['by_name'].get(name.lower())
                if entry is None:
                    self.stderr.write('Nao achei o comandante "%s" no catalogo.' % name)
                    continue
                add_commander(entry)
        else:
            if not options['no_decks']:
                from decks.models import Deck
                pairs = Deck.objects.filter(is_archived=False).values_list(
                    'commander__name', 'partner_commander__name').distinct()
                for name, partner_name in pairs:
                    entry = index['by_name'].get((name or '').lower())
                    partner = index['by_name'].get((partner_name or '').lower()) if partner_name else None
                    if entry:
                        add_commander(entry, partner)
                        if partner:
                            add_commander(entry)
            wanted = max(options['top'], 0)
            if wanted:
                self.run(usage.TOP, usage.TOP_KEY, 'Mais jogados')
                top = usage.cached(usage.TOP, usage.TOP_KEY)
                added = 0
                for name, _, _ in (top.data or {}).get('commanders', []) if top else []:
                    entry = index['by_name'].get(name.lower())
                    if entry and added < wanted:
                        add_commander(entry)
                        added += 1
                ranked = sorted((entry for entry in index['entries'] if entry.get('position')
                                 and entry.get('legal') in (None, '', 'legal')), key=lambda entry: entry['position'])
                for entry in ranked:
                    if added >= wanted:
                        break
                    before = len(jobs)
                    add_commander(entry)
                    added += 1 if len(jobs) > before else 0

        if options['cards'] > 0:
            rows = Card.objects.filter(is_primary=True, edhrec_rank__isnull=False).exclude(
                type_line__startswith='Basic').order_by('edhrec_rank').values_list('name', 'layout')[:options['cards']]
            for name, layout in rows:
                add(usage.CARD, usage.slug(name, layout), name.split(' // ')[0])

        self.stdout.write('%d paginas na lista.' % len(jobs))
        for position, (kind, key, name) in enumerate(jobs, 1):
            if self.errors_in_a_row >= 5:
                self.stderr.write(self.style.ERROR(
                    'Cinco falhas seguidas: a fonte nao esta respondendo daqui. Parei; o que ja estava guardado continua valendo.'))
                break
            self.run(kind, key, name)
            if position % 25 == 0:
                self.stdout.write('  %d/%d...' % (position, len(jobs)))

        total = CardUsage.objects.filter(status=CardUsage.OK).count()
        self.stdout.write(self.style.SUCCESS(
            'Pronto em %.0fs: %d novas, %d ainda valiam, %d que a fonte nao conhece, %d falhas. %d paginas guardadas.' % (
                time.time() - started, self.counts['ok'], self.counts['fresh'], self.counts['missing'],
                self.counts['error'], total)))

    def run(self, kind, key, name):
        row = CardUsage.objects.filter(kind=kind, key=key).first()
        if not self.force and row is not None and row.status != usage.ERROR and not usage.is_due(row):
            self.counts['fresh'] += 1
            return
        outcome = usage.refresh(kind, key, name)
        self.counts[outcome] = self.counts.get(outcome, 0) + 1
        self.errors_in_a_row = self.errors_in_a_row + 1 if outcome == 'error' else 0
        if outcome == 'error':
            self.stderr.write('  falhou: %s (%s)' % (name, key))
