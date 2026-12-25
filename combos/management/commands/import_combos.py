"""PAGINAS: baixa os combos do Commander Spellbook e grava os mais jogados.

    python manage.py import_combos                      baixa e grava
    python manage.py import_combos --file variants.json.gz

A fonte publica o arquivo inteiro para download (json.commanderspellbook.com). Nada sai
daqui: um GET com cliente generico, sem nome do site nem de jogador. O arquivo e lido aos
poucos e gravado em lotes pequenos, so o que mudou, para o site nao travar no meio.
Pode rodar quantas vezes for preciso; arquivo cortado nao apaga nada.
"""
import gzip
import hashlib
import json
import os
import tempfile
import uuid

import ijson
import requests
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from urllib3.exceptions import HTTPError

from combos import data
from combos.models import Combo, ComboCard

URL = 'https://json.commanderspellbook.com/variants.json.gz'
HEADERS = {'User-Agent': 'Mozilla/5.0 (compatible; combo-reader/1.0)', 'Accept': 'application/json'}
BATCH = 400


def clean(variant, minimum):
    """Os campos de um combo, ou None quando ele nao interessa (fora do Commander, spoiler, pouco jogado)."""
    popularity = int(variant.get('popularity') or 0)
    if (variant.get('status') != 'OK' or variant.get('spoiler') or popularity < minimum
            or not (variant.get('legalities') or {}).get('commander')):
        return None
    cards = {}
    for use in variant.get('uses') or []:
        card = use.get('card') or {}
        try:
            oracle = uuid.UUID(str(card.get('oracleId')))
        except ValueError:
            return None                      # peca que nao da para achar no catalogo: melhor nao mostrar pela metade
        row = cards.setdefault(oracle, {'oracle_id': oracle, 'name': str(card.get('name') or '')[:255], 'quantity': 0, 'as_commander': False})
        row['quantity'] += int(use.get('quantity') or 1)
        row['as_commander'] = row['as_commander'] or bool(use.get('mustBeCommander'))
    if not cards:
        return None
    results = [row['feature'] for row in variant.get('produces') or []]
    shown = [row['name'] for row in results if row.get('status') != 'H'] or [row['name'] for row in results]
    needs = [str(variant.get(key) or '').strip() for key in ('easyPrerequisites', 'notablePrerequisites')]
    fields = {
        'spell_id': str(variant['id'])[:120],
        'identity': ''.join(c for c in 'WUBRG' if c in str(variant.get('identity') or '')),
        'popularity': popularity,
        'size': len(cards),
        'templates': [str(row['template']['name']) for row in variant.get('requires') or []],
        'results': shown,
        'mana': str(variant.get('manaNeeded') or '')[:200],
        'needs': '\n'.join(text for text in needs if text),
        'steps': str(variant.get('description') or '').strip(),
    }
    text = json.dumps([fields, [[str(c['oracle_id']), c['name'], c['quantity'], c['as_commander']] for c in cards.values()]], sort_keys=True)
    return dict(fields, digest=hashlib.sha1(text.encode('utf-8')).hexdigest()), list(cards.values())


class Command(BaseCommand):
    help = 'Importa os combos mais jogados do Commander Spellbook'

    def add_arguments(self, parser):
        parser.add_argument('--file', help='Usa um variants.json(.gz) ja baixado')
        parser.add_argument('--min-popularity', type=int, default=50, help='Minimo de decks com o combo (padrao: 50)')

    def handle(self, *args, **options):
        if options['file']:
            return self.load(options['file'], options['min_popularity'])
        with tempfile.NamedTemporaryFile(suffix='.combos', delete=False) as target:
            path = target.name
            try:
                self.stdout.write('Baixando %s' % URL)
                with requests.get(URL, headers=HEADERS, stream=True, timeout=120) as response:
                    response.raise_for_status()
                    # O arquivo vem com Content-Encoding: gzip; guarda como chegou e descompacta na leitura
                    for chunk in response.raw.stream(65536, decode_content=False):
                        target.write(chunk)
            except (requests.RequestException, HTTPError, OSError) as error:
                target.close()
                os.remove(path)
                raise CommandError('Fonte fora do ar, nada mudou: %s' % error)
        try:
            self.load(path, options['min_popularity'])
        finally:
            os.remove(path)

    def load(self, path, minimum):
        with open(path, 'rb') as source:
            packed = source.read(2) == b'\x1f\x8b'
        known = dict(Combo.objects.values_list('spell_id', 'digest'))
        seen, batch, written, read = set(), [], 0, 0
        try:
            with (gzip.open if packed else open)(path, 'rb') as source:
                for variant in ijson.items(source, 'variants.item'):
                    read += 1
                    found = clean(variant, minimum)
                    if not found or found[0]['spell_id'] in seen:
                        continue
                    seen.add(found[0]['spell_id'])
                    if known.get(found[0]['spell_id']) == found[0]['digest']:
                        continue
                    batch.append(found)
                    if len(batch) >= BATCH:
                        written += self.save(batch)
                        batch = []
        except (ijson.JSONError, OSError, EOFError) as error:
            data.forget()
            raise CommandError('Arquivo cortado ou invalido depois de %d combos; nada foi apagado: %s' % (read, error))
        written += self.save(batch)
        gone = [key for key in known if key not in seen]
        if known and len(seen) < len(known) * 0.7:
            self.stdout.write(self.style.WARNING('So %d combos para %d no banco: parece incompleto, nenhum foi apagado.' % (len(seen), len(known))))
            gone = []
        for start in range(0, len(gone), BATCH):
            Combo.objects.filter(spell_id__in=gone[start:start + BATCH]).delete()
        data.forget()
        self.stdout.write(self.style.SUCCESS('Combos: %d lidos, %d na lista, %d gravados, %d apagados.' % (read, len(seen), written, len(gone))))

    def save(self, batch):
        if not batch:
            return 0
        with transaction.atomic():
            Combo.objects.filter(spell_id__in=[fields['spell_id'] for fields, _ in batch]).delete()
            Combo.objects.bulk_create([Combo(**fields) for fields, _ in batch])
            ids = dict(Combo.objects.filter(spell_id__in=[fields['spell_id'] for fields, _ in batch]).values_list('spell_id', 'id'))
            ComboCard.objects.bulk_create([ComboCard(combo_id=ids[fields['spell_id']], **card) for fields, cards in batch for card in cards])
        return len(batch)
