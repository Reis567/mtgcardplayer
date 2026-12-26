"""DRAFT: ligacao com o que e de outras frentes (deck limitado em `decks`, torneio em `torneio`).

Se a outra ponta nao existir, o draft nao quebra: o deck fica guardado no lugar (DraftSeat.build) e o
evento segue sem torneio.
"""
import importlib
import importlib.util
import logging

from cards.models import Card

from . import pod
from .ratings import BASIC_NAMES

log = logging.getLogger('draft')


def _module(name):
    try:
        if importlib.util.find_spec(name) is None:
            return None
    except (ImportError, ValueError):
        return None
    return importlib.import_module(name)


def basic_card(color, set_code=''):
    """Impressao de papel do terreno basico desta cor, da propria colecao quando houver."""
    basics = Card.objects.filter(name=BASIC_NAMES[color], digital=False, type_line__startswith='Basic Land')
    return (set_code and basics.filter(set_code=set_code, is_variant=False).order_by('id').first()) \
        or basics.filter(is_primary=True).first() or basics.order_by('is_variant', 'id').first()


def save_deck(event, seat, main, side, leader=None):
    """Grava o deck limitado do lugar. main e side: [(Card, quantidade)]. None se `decks.limited` nao existir."""
    limited = _module('decks.limited')
    if limited is None:
        return None
    name = f'{event.name}: {seat.player.nickname}'[:100]
    extra = {'commander': leader, 'minimum': 59} if leader is not None else {}
    return limited.save_limited_deck(seat.player, name, main, side, deck=seat.deck, **extra)


def start_tournament(event):
    service = _module('torneio.service')
    if service is None:
        log.warning('draft %s sem torneio: app ausente', event.id)
        return None
    return service.create_from_draft(event)


def tournament_of(event):
    return _tournament(event)


def _tournament(event):
    models = _module('torneio.models')
    return models.Tournament.objects.filter(draft_id=event.id).first() if models else None


def tournament_url(event):
    if event.status not in (event.PLAYING, event.FINISHED):
        return None
    if event.config.get('commander'):
        return pod.url(event)
    found = _tournament(event)
    return found.get_absolute_url() if found else None


def standings(event):
    """{posicao do lugar: {'place', 'wins', 'losses'}} quando o torneio souber dizer; senao {}."""
    if event.config.get('commander'):
        return pod.standings(event)
    found = _tournament(event)
    if found is None:
        return {}
    try:
        rows = _module('torneio.service').standings(found)
    except Exception:   # noqa: BLE001 - a pagina guardada abre mesmo sem a classificacao
        log.exception('classificacao do draft %s', event.id)
        return {}

    def read(row, *names):
        for name in names:
            value = row.get(name) if isinstance(row, dict) else getattr(row, name, None)
            if value is not None:
                return value
        return None
    places = {}
    for index, row in enumerate(rows, 1):
        position = read(row, 'position', 'seat')
        if isinstance(position, int):
            places[position] = {'place': read(row, 'place', 'rank') or index, 'wins': read(row, 'wins'), 'losses': read(row, 'losses')}
    return places
