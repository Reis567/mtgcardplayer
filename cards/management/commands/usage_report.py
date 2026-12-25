"""Mostra no terminal o que o site monta e sugere, para conferir com olho de jogador.

    python manage.py usage_report --commander "Atraxa, Praetors' Voice"
    python manage.py usage_report --commander "Tymna the Weaver" --partner "Thrasios, Triton Hero"
    python manage.py usage_report --commander "Krenko, Mob Boss" --suggest
    python manage.py usage_report --card "Sol Ring"
    python manage.py usage_report --commander "Edgar Markov" --offline     (so o que ja esta guardado)
    python manage.py usage_report --commander "Edgar Markov" --local       (finge que nao ha dado nenhum)

Com --json sai um dicionario so, para outro programa ler.
"""
import json

from django.core.management.base import BaseCommand, CommandError

from cards import commanders, deckplan, pairing, played, related, similar, usage
from cards import synergy as S
from cards.models import Card


def find_card(name):
    return (Card.objects.filter(name__iexact=name, is_primary=True).first()
            or Card.objects.filter(name__istartswith=name + ' // ', is_primary=True).first()
            or Card.objects.filter(name__iexact=name).first())


def find_entry(name):
    index = commanders.get_index()
    key = name.strip().lower()
    return index['by_name'].get(key) or index['by_name'].get(key.split(' // ')[0]) or next(
        (entry for entry in index['entries'] if entry['name'].lower().split(' // ')[0] == key), None)


class Command(BaseCommand):
    help = 'Lista pronta, sugestoes, relacionadas e parecidas no terminal, com os numeros de uso.'

    def add_arguments(self, parser):
        parser.add_argument('--commander', default='')
        parser.add_argument('--partner', default='')
        parser.add_argument('--theme', default='', help='tema da fonte de uso (ex.: infect)')
        parser.add_argument('--card', default='', help='relacionadas e parecidas de uma carta')
        parser.add_argument('--suggest', action='store_true', help='sugestoes por funcao em vez da lista pronta')
        parser.add_argument('--have', default='', help='nomes ja no deck, separados por ";" (para "combina com")')
        parser.add_argument('--offline', action='store_true', help='nao busca nada: so o que ja esta guardado')
        parser.add_argument('--local', action='store_true', help='ignora os dados de uso (como se a fonte nao existisse)')
        parser.add_argument('--wait', type=float, default=8.0)
        parser.add_argument('--json', action='store_true')

    def handle(self, *args, **options):
        index = S.get_index()
        if index is None:
            raise CommandError('O indice de sinergia ainda nao existe: rode "manage.py build_card_index".')
        wait = 0.0 if options['offline'] or options['local'] else options['wait']
        original = usage.is_online
        if options['offline'] or options['local']:
            usage.is_online = lambda: False
        saved_get = usage.get
        if options['local']:
            usage.get = lambda kind, key, name='', wait=0.0: usage.Usage(kind, key)
            usage.cached = lambda kind, key: usage.Usage(kind, key)
            deckplan.neighbor_data = lambda entry, index, skip=(): (None, [])
        try:
            if options['card']:
                data = self.card(options['card'], wait)
            elif options['commander']:
                data = self.commander(index, options, wait)
            else:
                raise CommandError('Diga --commander ou --card.')
        finally:
            usage.is_online = original
            usage.get = saved_get
        if options['json']:
            self.stdout.write(json.dumps(data, ensure_ascii=False, indent=1))

    # ------------------------------------------------------------ comandante
    def commander(self, index, options, wait):
        entry = find_entry(options['commander'])
        if entry is None:
            raise CommandError('Comandante nao encontrado: %s' % options['commander'])
        partner = None
        if options['partner']:
            partner = find_entry(options['partner'])
            if partner is None:
                raise CommandError('Segundo comandante nao encontrado: %s' % options['partner'])
        plan = deckplan.Plan(index, entry, partner, theme=options['theme'], wait=wait)
        summary = plan.summary()
        card = Card.objects.filter(id=entry['id']).first()
        partners = pairing.partners_for(card, wait=wait) if card else None
        data = {'commander': entry['name'], 'partner': partner['name'] if partner else None,
                'identity': plan.merged['identity'], 'size': plan.size, 'usage': summary,
                'partners': partners}
        out = self.stdout.write if not options['json'] else (lambda text: None)
        out('== %s | cores %s | %d cartas' % (' + '.join(plan.names), plan.merged['identity'] or 'incolor', plan.size))
        out('   fonte: %s | %s' % (plan.source, summary['text']))
        if plan.themes:
            out('   temas: ' + ', '.join('%s (%s)' % (item['name'], played.thousands(item['decks'])) for item in plan.themes[:10]))
        if partners:
            out('   %s [%s]: %s' % (partners['title'], partners['source'], '; '.join(
                '%s (%s)' % (item['name'], ', '.join(item['why']) or '-') for item in partners['items'][:10])))

        if options['suggest']:
            have = []
            for name in [part.strip() for part in options['have'].split(';') if part.strip()]:
                record = played.find(index, name)
                if record is not None:
                    have.append(record[S.R_ID])
            sections = deckplan.suggestions(plan, have)
            data['sections'] = sections
            for section in sections:
                out('\n-- %s (leve umas %s; %d com numero de uso)' % (section['name'], section['target'], section['known']))
                for item in section['cards'][:24]:
                    out('   %-36s %s' % (item['name'][:36], ' | '.join(item['used'] + item['why'])))
            return data

        cards = deckplan.present(plan, deckplan.autobuild(plan))
        data['cards'] = cards
        total = sum(item['qty'] for item in cards)
        lands = sum(item['qty'] for item in cards if item['g'] == 'land')
        roles, groups, curve = {}, {}, {}
        for item in cards:
            groups[item['g']] = groups.get(item['g'], 0) + item['qty']
            if item['g'] == 'land':
                continue
            for role in item['roles']:
                roles[role] = roles.get(role, 0) + 1
            slot = min(int(item['cmc']), 7)
            curve[slot] = curve.get(slot, 0) + 1
        data['stats'] = {'total': total, 'lands': lands, 'roles': roles, 'groups': groups, 'curve': curve}
        out('   total %d | terrenos %d | tipos %s' % (total, lands, groups))
        out('   funcoes %s | curva %s' % (roles, sorted(curve.items())))
        records = S.lookup(index, [item['name'] for item in cards])
        outside = [item['name'] for item in cards
                   if (records.get(item['name'].lower()) or (0,) * 11)[S.R_MASK] & ~plan.mask]
        if outside:
            out('   FORA DA IDENTIDADE: %s' % ', '.join(outside))
        data['outside'] = outside
        for group, label in S.TYPE_GROUPS:
            rows = [item for item in cards if item['g'] == group]
            if not rows:
                continue
            out('\n-- %s (%d)' % (label, sum(item['qty'] for item in rows)))
            for item in rows:
                reason = ' | '.join(item['used'] + item['why']) or (
                    '(basico, na proporcao das cores)' if item.get('basic') else '(sem numero de uso: escolha da heuristica local)')
                out('   %s%-36s %s' % ('%dx ' % item['qty'] if item['qty'] > 1 else '', item['name'][:36], reason))
        return data

    # ----------------------------------------------------------------- carta
    def card(self, name, wait):
        card = find_card(name)
        if card is None:
            raise CommandError('Carta nao encontrada: %s' % name)
        related.forget()
        data = related.related(card, wait=wait)
        found = similar.for_card(card, wait=wait) or {'items': [], 'role': [], 'source': 'local'}
        out = self.stdout.write
        out('== %s | relacionadas: %s (%s)' % (card.name, data.get('state'), data.get('source')))
        out('   ' + (data.get('lead') or data.get('message') or ''))
        partners = data.get('partners')
        if partners:
            out('   %s [%s]: %s' % (partners['title'], partners['source'], '; '.join(
                '%s (%s)' % (item['name'], ', '.join(item['why']) or '-') for item in partners['items'][:10])))
        for item in data.get('themes') or []:
            out('   tema: %s %s' % (item['t'], item.get('n') or ''))
        for group in data.get('groups') or []:
            out('\n-- %s' % group['name'])
            for item in group['cards'][:16]:
                out('   %-36s %s' % (item['name'][:36], ' | '.join(chip['t'] for chip in item['why'])))
        if data.get('commanders'):
            out('\n-- %s' % (data.get('commanders_title') or 'Comandantes que combinam'))
            for item in data['commanders']:
                out('   %-36s %s' % (item['name'][:36], ' | '.join(chip['t'] for chip in item['why'])))
        out('\n== parecidas (%s) | papel: %s' % (found['source'], ', '.join(found['role']) or '-'))
        rows = []
        for item in found['items']:
            record = item['record']
            rows.append({'name': record[S.R_NAME], 'rank': record[S.R_RANK], 'tier': item['tier'],
                         'pick': item['pick'], 'reasons': item['reasons']})
            out('   %-36s #%-6s %s%s%s' % (record[S.R_NAME][:36], record[S.R_RANK] or '-',
                                           '[outras cores] ' if item['tier'] == 'other' else '',
                                           '[indicada pela fonte] ' if item['pick'] else '', ' | '.join(item['reasons'])))
        return {'card': card.name, 'related': data, 'similar': {'role': found['role'], 'source': found['source'], 'items': rows}}
