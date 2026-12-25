"""MEDICO: guardar a consulta e comparar com a anterior."""
import hashlib
from datetime import timedelta

from django.utils import timezone

from cards.models import Card

from . import numeros
from .models import Consulta

KEEP = 20                   # consultas guardadas por deck
SAME_VISIT = timedelta(hours=2)


def digest_of(rows):
    text = '|'.join(f'{name}:{quantity}' for _card, name, quantity in sorted(rows, key=lambda row: (row[1], str(row[0]))))
    return hashlib.sha1(text.encode()).hexdigest()


def rows_of(lista):
    leaders = [[str(card.id), card.name.split(' // ')[0], 1] for card in lista.leaders]
    return leaders + [[str(item.card.id), item.short, item.qty] for item in lista.items]


def visit(lista, numbers, problems, save, wanted=''):
    """A consulta de agora ao lado de uma anterior com lista diferente. Devolve o que a pagina mostra, ou None.

    wanted: id da consulta escolhida para comparar; sem ela, a ultima com lista diferente.
    """
    rows = rows_of(lista)
    digest = digest_of(rows)
    past = list(Consulta.objects.filter(deck=lista.deck).order_by('-created_at')[:KEEP])
    last = past[0] if past else None
    if save:
        if last and last.digest == digest:
            if (last.numbers, last.problems) != (numbers, problems):
                last.numbers, last.problems = numbers, problems
                last.save()
        elif last and len(past) > 1 and timezone.now() - last.created_at < SAME_VISIT:
            # Trocas feitas uma a uma na mesma tarde sao uma consulta so: a comparacao fica com a lista de antes delas
            last.digest, last.rows, last.numbers, last.problems = digest, rows, numbers, problems
            last.save()
        else:
            last = Consulta.objects.create(deck=lista.deck, digest=digest, rows=rows, numbers=numbers, problems=problems)
            past.insert(0, last)
            old = Consulta.objects.filter(deck=lista.deck).order_by('-created_at').values_list('id', flat=True)[KEEP:]
            if old:
                Consulta.objects.filter(id__in=list(old)).delete()
    others = [row for row in past if row.digest != digest]
    if not others:
        return None
    before = next((row for row in others if str(row.id) == wanted), others[0])
    return dict(against(before, rows, numbers), gone=[title for title in before.problems if title not in problems],
                fresh=[title for title in problems if title not in before.problems],
                others=[{'id': str(row.id), 'at': row.created_at} for row in others])


def against(before, rows, numbers):
    then, now = {}, {}
    for source, into in ((before.rows, then), (rows, now)):
        for _card, name, quantity in source:
            into[name] = into.get(name, 0) + quantity

    def gained(first, second):
        return [{'name': name, 'qty': quantity - first.get(name, 0)} for name, quantity in sorted(second.items()) if quantity > first.get(name, 0)]
    changes = numeros.compare(before.numbers, numbers) if before.numbers.get('v') == numbers.get('v') else []
    return {'id': str(before.id), 'at': before.created_at, 'came': gained(then, now), 'left': gained(now, then), 'changes': changes,
            'better': sum(row['way'] == 'up' for row in changes), 'worse': sum(row['way'] == 'down' for row in changes)}


def cards_of(consulta):
    """[(Card, quantas)] da lista principal daquela consulta (sem os comandantes de hoje)."""
    leaders = {str(consulta.deck.commander_id), str(consulta.deck.partner_commander_id)}
    wanted = {str(card): quantity for card, _name, quantity in consulta.rows if str(card) not in leaders}
    return [(card, wanted[str(card.id)]) for card in Card.objects.filter(id__in=list(wanted)).order_by('name')]
