"""BOT: partidas bot contra bot sem navegador, em massa.

    manage.py bot_sim --plan massa            conferencia de robustez: os quatro niveis, mesas de 2 e de 4
    manage.py bot_sim --plan ordem            duelos entre niveis, decks espelhados e assentos alternados;
                                              cada sorteio e jogado duas vezes, com os niveis trocados
    manage.py bot_sim --levels hard,noob      um confronto so, repetido --games vezes

Cada partida usa o mesmo codigo do bot ao vivo (engine/bot/turn.py) e e conferida a cada passo
(engine/bot/sim.py). As partidas sao apagadas no fim. --shard 2/6 roda so a segunda de seis fatias
do plano (para dividir entre processos, cada um com a sua copia do banco). --out grava uma linha
JSON por partida.
"""
import itertools
import json
import random

from django.core.management.base import BaseCommand, CommandError

from engine.bot import LEVELS, sim


def real_decks(names=None):
    """Decks validos, um por comandante. Sem nomes pedidos, ficam de fora os de teste ('zz ...')."""
    from decks.models import Deck
    decks = Deck.visible().filter(is_valid=True).select_related('commander').order_by('created_at')
    if names:
        found = []
        for name in names:
            deck = decks.filter(name=name).first()
            if deck is None:
                raise CommandError('deck "%s" nao encontrado' % name)
            found.append(deck)
        return found
    seen, found = set(), []
    for deck in decks:
        if deck.name.lower().startswith('zz') or deck.commander_id in seen:
            continue
        seen.add(deck.commander_id)
        found.append(deck)
    return found


def plan_massa(decks, games):
    """Mesas de 2 (todos os pares ordenados de niveis) e de 4 (os quatro niveis em todas as ordens)."""
    rng = random.Random(2024)
    matches = []
    pairs = list(itertools.product(LEVELS, repeat=2))
    orders = list(itertools.permutations(LEVELS))
    two = max(1, round(games * 0.65))
    for index in range(two):
        levels = pairs[index % len(pairs)]
        matches.append((list(levels), [rng.choice(decks), rng.choice(decks)]))
    for index in range(games - two):
        levels = orders[index % len(orders)]
        matches.append((list(levels), [rng.choice(decks) for _ in range(4)]))
    return matches


def plan_ordem(decks, rounds, only=None):
    """Para cada par de niveis: cada par de decks jogado duas vezes, trocando quem fica com qual deck
    e quem senta primeiro. Assim nem o deck nem o assento favorecem um dos niveis.

    As partidas saem de duas em duas (indices 2k e 2k+1): mesmos decks nos mesmos assentos, niveis
    trocados. O comando da a mesma semente as duas, entao as bibliotecas comecam na mesma ordem e
    cada nivel joga os dois lados do mesmo sorteio. only: pares a manter, como {('hard', 'bom')}."""
    matches = []
    deck_pairs = list(itertools.combinations_with_replacement(decks, 2))
    for strong, weak in itertools.combinations(reversed(LEVELS), 2):
        if only and (strong, weak) not in only and (weak, strong) not in only:
            continue
        for _ in range(rounds):
            for first, second in deck_pairs:
                matches.append(([strong, weak], [first, second]))
                matches.append(([weak, strong], [first, second]))
                if first.id != second.id:
                    matches.append(([strong, weak], [second, first]))
                    matches.append(([weak, strong], [second, first]))
    return matches


class Command(BaseCommand):
    help = 'Roda partidas bot contra bot e confere o estado da mesa a cada passo.'

    def add_arguments(self, parser):
        parser.add_argument('--plan', choices=('massa', 'ordem'), default=None)
        parser.add_argument('--levels', default='', help='niveis separados por virgula (um confronto so)')
        parser.add_argument('--decks', default='', help='nomes de decks separados por ;')
        parser.add_argument('--games', type=int, default=20, help='partidas (plano massa ou confronto so)')
        parser.add_argument('--rounds', type=int, default=1, help='voltas do plano ordem')
        parser.add_argument('--only', default='', help='plano ordem: so estes pares, como hard-bom,bom-medio')
        parser.add_argument('--max-turns', type=int, default=30)
        parser.add_argument('--seed', type=int, default=1)
        parser.add_argument('--shard', default='1/1')
        parser.add_argument('--out', default='')
        parser.add_argument('--no-check', action='store_true')

    def handle(self, *args, **options):
        names = [name.strip() for name in options['decks'].split(';') if name.strip()]
        decks = real_decks(names)
        if not decks:
            raise CommandError('nenhum deck valido no banco')
        if options['plan'] == 'massa':
            matches = plan_massa(decks, options['games'])
        elif options['plan'] == 'ordem':
            only = set()
            for pair in options['only'].split(','):
                names = tuple(name.strip() for name in pair.split('-') if name.strip())
                if not names:
                    continue
                if len(names) != 2 or any(name not in LEVELS for name in names):
                    raise CommandError('--only e uma lista de pares como hard-bom,bom-medio')
                only.add(names)
            matches = plan_ordem(decks, options['rounds'], only)
        else:
            levels = [level.strip() for level in options['levels'].split(',') if level.strip()]
            if len(levels) < 2 or any(level not in LEVELS for level in levels):
                raise CommandError('use --plan ou --levels com 2 a 4 niveis de: %s' % ', '.join(LEVELS))
            rng = random.Random(options['seed'])
            matches = [(levels, [rng.choice(decks) for _ in levels]) for _ in range(options['games'])]
        try:
            part, parts = (int(value) for value in options['shard'].split('/'))
        except ValueError:
            raise CommandError('--shard e N/M')
        chosen = [(index, match) for index, match in enumerate(matches) if index % parts == part - 1]
        self.stdout.write('%d partidas no plano, %d nesta fatia; decks: %s' % (
            len(matches), len(chosen), ', '.join(deck.name for deck in decks)))
        out = open(options['out'], 'a', encoding='utf-8') if options['out'] else None
        totals = {'games': 0, 'won': 0, 'limit': 0, 'bad': 0, 'problems': 0, 'seconds': 0.0}
        try:
            for index, (levels, match_decks) in chosen:
                # no plano ordem as duas partidas de cada dupla (niveis trocados) usam o mesmo sorteio
                deal = index // 2 if options['plan'] == 'ordem' else index
                result = sim.play_game(levels, match_decks, max_turns=options['max_turns'],
                                       seed=options['seed'] * 100003 + deal, check=not options['no_check'])
                result['index'] = index
                result['deal'] = deal
                result.pop('trace', None) if not result.get('error') else None
                totals['games'] += 1
                totals['seconds'] += result['seconds']
                totals['won'] += 1 if result['ended'] == 'vitoria' else 0
                totals['limit'] += 1 if result['ended'] == 'limite de turnos' else 0
                totals['bad'] += 1 if result['ended'] not in ('vitoria', 'limite de turnos') else 0
                totals['problems'] += 1 if result['problems'] or result['error'] else 0
                if out:
                    out.write(json.dumps(result, ensure_ascii=False) + '\n')
                    out.flush()
                line = '#%d %s [%s] -> %s em %d turnos, vencedor %s (%.1fs)' % (
                    index, ' x '.join(levels), ' / '.join(result.get('decks') or []), result['ended'], result['turns'],
                    result['winner_level'] or '-', result['seconds'])
                if result['problems'] or result['error']:
                    line += '  PROBLEMA: %s' % (result['error'] or '; '.join(result['problems'][:3]))
                self.stdout.write(line)
        finally:
            if out:
                out.close()
        self.stdout.write(
            '%(games)d partidas: %(won)d com vencedor, %(limit)d no limite de turnos, %(bad)d interrompidas, '
            '%(problems)d com problema; %(seconds).0f s' % totals)
