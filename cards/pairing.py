"""Quem divide o comando com quem, e que cartas uma carta cita pelo nome.

As regras de dupla vem de engine.validators (Partner, Partner with, Partner de
grupo, Friends forever, Choose a Background, Doctor's companion). Aqui elas viram
uma lista ordenada: primeiro o par que o texto da carta nomeia, depois os pares
mais usados de verdade (cards.usage), depois os demais pela popularidade.
"""
import re

from django.db.models import Q

from engine import validators

from . import commanders, usage
from . import synergy as S
from .models import Card

LIMIT = 12
_pairables = {'index': None, 'items': []}
_FIELDS = ('id', 'name', 'type_line', 'oracle_text', 'color_identity', 'colors', 'power', 'oracle_id')
FIELDS = _FIELDS


def card_dict(card):
    """Carta (modelo ou dicionario de values()) no formato que o validador entende."""
    if isinstance(card, dict):
        return card
    return {field: getattr(card, field) for field in _FIELDS}


def _candidates():
    """[(entrada do indice de comandantes, carta)] de quem tem alguma habilidade de dupla."""
    index = commanders.get_index()
    if _pairables['index'] is not index:
        entries = {entry['id']: entry for entry in index['entries']
                   if entry.get('partner') or entry.get('kind') == 'background'
                   or 'doctor' in (entry.get('type_line') or '').lower()}
        rows = Card.objects.filter(id__in=list(entries)).values(*_FIELDS)
        _pairables['items'] = [(entries[row['id']], row) for row in rows]
        _pairables['index'] = index
    return _pairables['items']


def describe(info):
    """(tipo, titulo do bloco, explicacao) da habilidade de dupla de uma carta."""
    if info['with']:
        return 'with', 'Par certo', 'O texto desta carta nomeia o parceiro: os dois foram feitos para comandar juntos.'
    if info['background']:
        return 'background', 'Backgrounds mais usados', 'Ela escolhe um Background, que entra como segundo comandante e soma as cores dele.'
    if info['is_background']:
        return 'chooser', 'Quem mais escolhe este Background', 'Um Background acompanha um comandante com "Choose a Background".'
    if info['companion']:
        return 'doctor', 'Doctors mais usados com ela', "Doctor's companion: ela divide o comando com um Doctor (Time Lord Doctor)."
    if info['is_doctor']:
        return 'companion', 'Companheiras mais usadas', "Este Doctor pode dividir o comando com uma carta que tenha Doctor's companion."
    if info['groups']:
        group = sorted(info['groups'])[0]
        label = 'Friends forever' if group == 'friends forever' else 'Partner — %s' % group.title()
        return 'group', 'Parceiros mais usados', '%s: ela divide o comando com outra carta do mesmo grupo.' % label
    if info['partner']:
        return 'partner', 'Parceiros mais usados', 'Partner: ela divide o comando com qualquer outra carta com Partner, somando as cores.'
    return '', '', ''


def can_pair(first, second):
    """As duas cartas podem comandar o mesmo deck?"""
    return validators.can_pair(card_dict(first), card_dict(second))


def partners_for(card, wait=0.0, limit=LIMIT):
    """Com quem a carta divide o comando, na ordem em que isso acontece de verdade.

    Devolve None se ela nao tem habilidade de dupla. Senao:
    {kind, title, note, source ('usage' ou 'local'), pending, total, items: [...]}.
    """
    me = card_dict(card)
    info = validators.pairing(me)
    kind, title, note = describe(info)
    if not kind:
        return None

    named = {name.lower() for name in info['with']}
    eligible = []
    for entry, row in _candidates():
        if entry.get('legal') in ('banned', 'not_legal'):
            continue
        if validators.can_pair(me, row):
            eligible.append(entry)
    if not eligible:
        return None

    page = usage.partners(me['name'], getattr(card, 'layout', '') or '', wait=wait)
    counts = {}
    for name, count, path in (page.data or {}).get('pairs', []) if page else []:
        counts[usage.fold(name)] = (count, path)

    def order(entry):
        front = entry['name'].split(' // ')[0].lower()
        count = counts.get(usage.fold(entry['name'].split(' // ')[0]), (0, ''))[0]
        return (front not in named, -count, entry.get('rank') or 10 ** 9, entry['name'])

    eligible.sort(key=order)
    items = []
    for entry in eligible[:limit]:
        front = entry['name'].split(' // ')[0]
        count = counts.get(usage.fold(front), (0, ''))[0]
        why = []
        if front.lower() in named:
            why.append('Par indicado no texto')
        if count:
            why.append('%s decks juntos' % '{:,}'.format(count).replace(',', '.'))
        items.append({
            'id': entry['id'], 'name': entry['name'], 'img': entry.get('image') or '',
            'identity': entry['identity'], 'color_name': entry.get('color_name') or '',
            'tl': entry.get('type_line') or '', 'decks': count or None, 'why': why,
            'named': front.lower() in named,
            'builder_url': '/decks/builder/?commander=%d&partner=%d' % (card_id(card), entry['id']),
        })
    return {
        'kind': kind, 'title': title, 'note': note, 'source': 'usage' if counts else 'local',
        'pending': bool(page.pending), 'total': len(eligible), 'items': items,
        'decks': (page.data or {}).get('decks') if page else None,
    }


def card_id(card):
    return card['id'] if isinstance(card, dict) else card.id


# ------------------------------------------------------- cartas citadas

_AFTER = re.compile(r'(?:named|[Pp]artner with|[Mm]elds? with|[Mm]eld them into) ([^.;()\n]+)')
_WORD = re.compile(r"[^\s]+")
NAMED_LIMIT = 6
_NAMED_FIELDS = ('id', 'name', 'image_normal', 'mana_cost', 'type_line', 'edhrec_rank')


def _real_cards():
    return Card.objects.filter(is_primary=True).exclude(layout__in=S.EXCLUDED_LAYOUTS).exclude(name__startswith='A-')


def named_cards(card):
    """Cartas ligadas a esta pelo nome: as que o texto dela cita e as que citam ela.

    [{id, name, img, mc, tl, rank, why}] (o par de "Partner with", as metades de
    uma fusao, "Urza's Mine" e as irmas...). So vale nome exato de carta que existe.
    """
    front = card.name.split(' // ')[0].strip()
    text = '\n'.join(part for part in (card.oracle_text, card.back_face_oracle_text) if part)
    wanted = []
    for match in _AFTER.finditer(text):
        words = _WORD.findall(match.group(1))[:9]
        for size in range(len(words), 0, -1):
            name = ' '.join(words[:size]).rstrip(',:')
            if name and name[0].isupper() and name.lower() != front.lower():
                wanted.append(name)
    found = []
    seen = {front.lower()}
    if wanted:
        rows = list(_real_cards().filter(name__in=wanted).values(*_NAMED_FIELDS))
        fronts = _real_cards().filter(layout__in=Card.DOUBLE_FACED_LAYOUTS).filter(
            Q(*[Q(name__startswith=name + ' // ') for name in wanted[:40]], _connector=Q.OR)).values(*_NAMED_FIELDS)
        by_name = {row['name'].split(' // ')[0].lower(): row for row in list(fronts) + rows}
        for name in wanted:  # do nome mais longo para o mais curto: "Toothy, Imaginary Friend" antes de "Toothy"
            row = by_name.get(name.lower())
            if row and row['name'].split(' // ')[0].lower() not in seen:
                seen.add(row['name'].split(' // ')[0].lower())
                found.append((row, 'Citada no texto'))
    if len(front) >= 4:
        mentions = _real_cards().filter(
            Q(oracle_text__contains='named ' + front) | Q(oracle_text__contains='artner with ' + front)
            | Q(oracle_text__contains='elds with ' + front) | Q(oracle_text__contains='eld them into ' + front)
        ).order_by('edhrec_rank').values(*_NAMED_FIELDS, 'oracle_text')[:40]
        pattern = re.compile(r'(?:named|artner with|elds with|eld them into) %s(?![A-Za-z])' % re.escape(front))
        for row in mentions:
            key = row['name'].split(' // ')[0].lower()
            if key in seen or not pattern.search(row['oracle_text'] or ''):
                continue
            seen.add(key)
            found.append((row, 'Cita esta carta'))
    index = S.get_index()
    if index is not None:
        # So carta de verdade e valida no Commander; e quem cita esta precisa ser jogada por alguem
        from . import played
        found = [(row, why) for row, why in found
                 if played.find(index, row['name']) is not None and (why == 'Citada no texto' or row['edhrec_rank'])]
    return [{
        'id': row['id'], 'name': row['name'], 'img': row['image_normal'] or '', 'mc': row['mana_cost'] or '',
        'tl': (row['type_line'] or '').split(' // ')[0], 'rank': row['edhrec_rank'], 'why': why,
    } for row, why in found[:NAMED_LIMIT]]
