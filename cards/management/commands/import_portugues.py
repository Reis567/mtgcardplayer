"""Traz do Scryfall o nome, o tipo e o texto em portugues das cartas.

Le a busca paginada `lang:pt` (cerca de 220 paginas), em ordem de nome: as impressoes de
uma mesma carta chegam juntas, entao so uma carta por vez fica na memoria. Grava em lotes
pequenos e so o que mudou: pode rodar quantas vezes for preciso, com o site no ar.
"""
import itertools
import json
import re
import time
from datetime import date
from uuid import UUID

import requests
from django.core.management.base import BaseCommand, CommandError
from django.db import reset_queries, transaction

from cards import portugues
from cards.models import CardPt

API = 'https://api.scryfall.com/cards/search'
QUERY = {'q': 'lang:pt', 'unique': 'prints', 'order': 'name', 'dir': 'asc'}
HEADERS = {'User-Agent': 'MTGCardsApp/1.0', 'Accept': 'application/json'}
PAUSE = 0.6             # a busca do Scryfall aceita 2 pedidos por segundo
TRIES = 6
BATCH = 200
FIELDS = ['name_en', 'name', 'type_line', 'text', 'back_name', 'back_type_line', 'back_text',
          'other_names', 'set_code', 'released_at', 'name_key', 'search_text']
SKIP_LAYOUTS = {'art_series', 'token', 'double_faced_token', 'emblem'}

_MARK = re.compile(r'^//.*//$')         # "//PRT-Prototype_Mech//", marca interna da impressao

_OLD_SYMBOL = re.compile(r'(?<!\w)o([0-9WUBRGXT])(?!\w)')        # "o2" no lugar de {2}
_SPLIT_COST = re.compile(r'\{(\d)\}(\d)(?!\d)')                 # "{1}2" no lugar de {12}


def faces_of(card):
    faces = card.get('card_faces') or [card]
    return faces[:2]


def clean_text(text, other_type=''):
    """O texto da face sem as marcas de impressao nem o lembrete do verso, que as cartas
    modais de duas faces trazem no rodape ("Terreno", "{T}: Adicione {U}.")."""
    text = _SPLIT_COST.sub(r'{\1\2}', _OLD_SYMBOL.sub(r'{\1}', text or ''))
    lines = [line.strip() for line in text.replace('\r', '').split('\n')]
    lines = [line for line in lines if line and not _MARK.match(line)]
    if other_type:
        # Fica nas duas ultimas linhas: o tipo (ou um dos subtipos) e o custo ou a habilidade
        kinds = {part.strip().lower() for part in [other_type, *re.split(' [\u2014\u2013-] ', other_type), *other_type.split()]}
        for position in range(max(1, len(lines) - 3), len(lines)):
            if lines[position].lower() in kinds:
                lines = lines[:position]
                break
    return '\n'.join(lines)


def read_print(card):
    """Uma impressao em portugues ja limpa, ou None se nao traz nada aproveitavel."""
    faces = faces_of(card)
    released = card.get('released_at') or ''
    names, types, texts = [], [], []
    complete, wrong = True, set()
    for position, face in enumerate(faces):
        english = portugues.without_reminder(face.get('oracle_text'))
        name = (face.get('printed_name') or '').strip()
        if ' // ' in name:                          # nome inteiro repetido em cada face
            parts = name.split(' // ')
            name = parts[position] if position < len(parts) else ''
        if name.lower() == (face.get('name') or '').lower():
            name = ''
        other = faces[1 - position].get('printed_type_line') or '' if card.get('layout') == 'modal_dfc' and len(faces) > 1 else ''
        text = clean_text(face.get('printed_text'), other)
        if len(text) == 1:                          # terreno basico: so o simbolo da cor
            text = ''
        if english and (not text or text == face['oracle_text'] or not portugues.is_portuguese(text)):
            complete = False
        names.append(name)
        types.append((face.get('printed_type_line') or '').strip())
        texts.append(text if english else '')
        if english and text:
            wrong |= portugues.differences(english, text, card.get('keywords') or () if len(faces) == 1 else ())
    if not complete and not any(names):
        return None
    return {'names': names, 'types': types, 'texts': texts, 'complete': complete, 'wrong': len(wrong),
            'released': released, 'set': card.get('set') or ''}


def choose(prints):
    """Os dados da carta a partir de todas as impressoes dela (dicts do Scryfall), ou None.

    O texto sai da impressao que menos diverge do texto atual em ingles e, no empate, da
    mais nova. O nome, da mais nova que tem nome em portugues.
    """
    card = prints[0]
    faces = faces_of(card)
    read = [item for item in map(read_print, prints) if item]
    read.sort(key=lambda item: item['released'], reverse=True)
    if not read:
        return None
    texts = [item for item in read if item['complete']]
    best = min(texts, key=lambda item: item['wrong']) if texts else read[0]
    names, others = [], []
    for position, face in enumerate(faces):
        named = [item['names'][position] for item in read if len(item['names']) > position and item['names'][position]]
        names.append(named[0] if named else face.get('name') or '')
        others += [name for name in dict.fromkeys(named) if portugues.fold(name) != portugues.fold(names[-1])]
    english = card.get('name') or ''
    halves = english.split(' // ')
    if len(halves) == 2 and halves[0] == halves[1]:         # impressao reversivel: a mesma carta dos dois lados
        english, faces, names = halves[0], faces[:1], names[:1]
    two = len(faces) > 1
    body = best['texts'] if texts else ['', '']
    kinds = best['types'] if texts else ['', '']
    return {
        'name_en': english[:255], 'name': names[0][:255], 'type_line': kinds[0][:255], 'text': body[0],
        'back_name': names[1][:255] if two else '', 'back_type_line': kinds[1][:255] if two and len(kinds) > 1 else '',
        'back_text': body[1] if two and len(body) > 1 else '',
        'other_names': '\n'.join(others),
        'set_code': best['set'][:10], 'released_at': date.fromisoformat(best['released']) if best['released'] else None,
        'name_key': '|'.join(portugues.fold(name) for name in [' '.join(names[:2]), *others]),
        'search_text': portugues.search_key(kinds[0], *body[:2 if two else 1]),
    }


class Command(BaseCommand):
    help = 'Traz do Scryfall o nome e o texto em portugues das cartas (busca paginada, pode repetir)'

    def add_arguments(self, parser):
        parser.add_argument('--file', help='Le as cartas de um arquivo JSON Lines ja baixado, em ordem de nome')
        parser.add_argument('--pages', type=int, default=0, help='Para depois de tantas paginas (teste)')

    def handle(self, *args, **options):
        started = time.time()
        self.partial = bool(options['pages'])
        self.existing = dict(CardPt.objects.values_list('oracle_id', 'pk'))
        self.seen, self.stats = set(), {'novas': 0, 'mudaram': 0, 'iguais': 0, 'sem dados': 0}
        cards = self.from_file(options['file']) if options['file'] else self.from_api(options['pages'])

        self.waiting = []
        try:
            self.read(cards)
        finally:
            self.save()             # uma falha no meio nao perde o que ja veio

        gone = [pk for oracle_id, pk in self.existing.items() if oracle_id not in self.seen]
        if gone and not self.partial:
            # Resposta incompleta nao pode apagar o que ja existe
            if len(self.seen) >= 0.9 * len(self.existing):
                for start in range(0, len(gone), 500):
                    CardPt.objects.filter(pk__in=gone[start:start + 500]).delete()
                self.stdout.write(f'Removidas por nao existirem mais: {len(gone)}')
            else:
                self.stdout.write(self.style.WARNING(f'Vieram so {len(self.seen)} cartas: nada foi removido.'))
        portugues.forget()
        self.stdout.write(self.style.SUCCESS(
            'Cartas em portugues: %d. ' % CardPt.objects.count()
            + ', '.join(f'{label}: {total}' for label, total in self.stats.items())
            + f'. Tempo: {time.time() - started:.0f} s'))

    def read(self, cards):
        for _name, group in itertools.groupby(cards, key=lambda card: card.get('name')):
            by_id = {}
            for card in group:
                if card.get('layout') in SKIP_LAYOUTS:
                    continue
                key = card.get('oracle_id') or faces_of(card)[0].get('oracle_id')
                if key:
                    by_id.setdefault(UUID(key), []).append(card)
            for oracle_id, prints in by_id.items():
                data = choose(prints)
                if data is None:
                    self.stats['sem dados'] += 1
                elif oracle_id not in self.seen:
                    self.seen.add(oracle_id)
                    self.waiting.append((oracle_id, data))
            if len(self.waiting) >= BATCH:
                self.save()

    def save(self):
        items, self.waiting = self.waiting, []
        if not items:
            return
        found = {row.oracle_id: row for row in CardPt.objects.filter(oracle_id__in=[key for key, _data in items])}
        new, changed = [], []
        for oracle_id, data in items:
            row = found.get(oracle_id)
            if row is None:
                new.append(CardPt(oracle_id=oracle_id, **data))
            elif any(getattr(row, field) != value for field, value in data.items()):
                for field, value in data.items():
                    setattr(row, field, value)
                changed.append(row)
        with transaction.atomic():
            CardPt.objects.bulk_create(new)
            if changed:
                CardPt.objects.bulk_update(changed, FIELDS, batch_size=50)
        reset_queries()
        self.stats['novas'] += len(new)
        self.stats['mudaram'] += len(changed)
        self.stats['iguais'] += len(items) - len(new) - len(changed)

    @staticmethod
    def from_file(path):
        with open(path, encoding='utf-8') as lines:
            for line in lines:
                if line.strip():
                    yield json.loads(line)

    def from_api(self, pages):
        session = requests.Session()
        session.headers.update(HEADERS)
        url, params, page = API, QUERY, 0
        while url:
            data = self.get(session, url, params)
            page += 1
            yield from data.get('data') or ()
            if page % 20 == 0 or page == 1:
                self.stdout.write(f'Pagina {page} (de cerca de {(data.get("total_cards") or 0) // 175 + 1}), {len(self.seen)} cartas...')
                self.stdout.flush()
            if pages and page >= pages:
                return
            url, params = data.get('next_page') if data.get('has_more') else None, None
            time.sleep(PAUSE)

    def get(self, session, url, params):
        problem = ''
        for attempt in range(TRIES):
            if attempt:
                time.sleep(min(60, 5 * 2 ** attempt))
            try:
                response = session.get(url, params=params, timeout=60)
                if response.status_code == 200:
                    return response.json()
                problem = f'resposta {response.status_code}'
                if response.status_code in (400, 404):
                    break
            except (requests.RequestException, ValueError) as error:
                problem = type(error).__name__
        raise CommandError(f'O Scryfall nao respondeu ({problem}). O que ja veio foi gravado; rode de novo para completar.')
