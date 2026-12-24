"""Confere a lista pronta do construtor para todos os comandantes do catalogo.

Roda `synergy.autobuild` com os estilos padrao de cada comandante e acusa qualquer
lista fora do razoavel: total diferente de 99, carta repetida ou fora da identidade,
terrenos demais ou de menos, uma funcao dominando o deck (39 pedras de mana) ou
criaturas de menos. Serve de trava depois de mexer no motor ou de importar cartas.

    manage.py audit_builder            # todos os comandantes
    manage.py audit_builder --step 5   # um a cada cinco (rapido)
"""
import time
from collections import Counter

from django.core.management.base import BaseCommand, CommandError

from cards import commanders, synergy

# Faixas aceitas numa lista pronta
LANDS = (35, 38)
ROLE_MAX = {'ramp': 18, 'draw': 19, 'removal': 17, 'wipe': 7, 'protection': 16}
ROLE_MIN = {'ramp': 8, 'draw': 8, 'removal': 6, 'wipe': 2}
TYPE_MAX = 34   # cartas de um mesmo tipo que nao seja criatura nem terreno
CREATURE_FLOOR = 8


def audit(entry, index):
    """Problemas da lista pronta de um comandante: [(tipo, detalhe)]."""
    themes = [theme['id'] for theme in synergy.commander_themes(entry) if theme['on']]
    scorer = synergy.Scorer(index, entry, themes)
    picks = synergy.autobuild(scorer, entry['mana_cost'])

    problems = []
    types, roles, names = Counter(), Counter(), Counter()
    for record, _, _, quantity in picks:
        flags = record[synergy.R_FLAGS]
        group = synergy.type_group(flags)
        types[group] += quantity
        if not flags & synergy.F_BASIC:
            names[record[synergy.R_NAME]] += quantity
        if record[synergy.R_MASK] & ~scorer.mask:
            problems.append(('fora da identidade de cor', record[synergy.R_NAME]))
        if group != 'land':
            for role in synergy.ROLE_ORDER:
                if record[synergy.R_ROLES] & synergy._role_bits(role):
                    roles[role] += 1

    total = sum(quantity for *_, quantity in picks)
    if total != 99:
        problems.append(('total diferente de 99', total))
    repeated = [name for name, count in names.items() if count > 1]
    if repeated:
        problems.append(('carta repetida', ', '.join(repeated[:3])))
    if not LANDS[0] <= types['land'] <= LANDS[1]:
        problems.append(('terrenos fora de %d-%d' % LANDS, types['land']))
    wanted = synergy.creature_minimum(scorer)
    if types['creature'] < min(wanted, CREATURE_FLOOR):
        problems.append(('menos de %d criaturas' % CREATURE_FLOOR, types['creature']))
    elif types['creature'] < wanted:
        problems.append(('criaturas abaixo do minimo do estilo', '%d de %d' % (types['creature'], wanted)))
    for role, limit in ROLE_MAX.items():
        if roles[role] > limit:
            problems.append(('%s acima de %d' % (role, limit), roles[role]))
    for role, least in ROLE_MIN.items():
        if roles[role] < least:
            problems.append(('%s abaixo de %d' % (role, least), roles[role]))
    for group, amount in types.items():
        if group in ('land', 'creature') or amount <= TYPE_MAX:
            continue
        if group == 'artifact' and not entry['identity']:
            continue  # deck incolor e feito de artefatos
        problems.append(('mais de %d cartas do tipo %s' % (TYPE_MAX, group), amount))
    return problems, types, roles


class Command(BaseCommand):
    help = 'Confere a lista pronta do construtor para os comandantes do catalogo'

    def add_arguments(self, parser):
        parser.add_argument('--step', type=int, default=1, help='Avalia um comandante a cada N')
        parser.add_argument('--examples', type=int, default=6, help='Exemplos mostrados por problema')

    def handle(self, *args, **options):
        index = synergy.get_index()
        if index is None:
            index = synergy.rebuild()
        entries = [entry for entry in commanders.get_index()['entries']
                   if entry.get('legal', 'legal') != 'banned'][::max(options['step'], 1)]

        started = time.time()
        found, examples, sums = Counter(), {}, Counter()
        for entry in entries:
            try:
                problems, types, roles = audit(entry, index)
            except Exception as error:  # noqa: BLE001
                problems, types, roles = [('erro ao montar', repr(error)[:90])], Counter(), Counter()
            for kind, detail in problems:
                found[kind] += 1
                shown = examples.setdefault(kind, [])
                if len(shown) < options['examples']:
                    shown.append('%s (%s)' % (entry['name'], detail))
            sums.update({'criaturas': types['creature'], 'terrenos': types['land']})
            sums.update(roles)

        count = len(entries) or 1
        self.stdout.write('%d comandantes em %.0fs' % (len(entries), time.time() - started))
        self.stdout.write('medias: ' + ', '.join('%s %.1f' % (key, value / count) for key, value in sums.items()))
        if not found:
            self.stdout.write(self.style.SUCCESS('Nenhuma lista fora do razoavel.'))
            return
        for kind, amount in found.most_common():
            self.stdout.write(self.style.WARNING('%s: %d' % (kind, amount)))
            for example in examples[kind]:
                self.stdout.write('    ' + example)
        raise CommandError('%d problema(s) em %d comandantes' % (sum(found.values()), len(entries)))
