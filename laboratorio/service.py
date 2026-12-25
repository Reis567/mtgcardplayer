"""LABORATORIO: criar, parar, continuar e repetir experiencias."""
import random

from django.db import transaction
from django.utils import timezone

from engine.bot import LEVELS

from . import jobs
from .lists import snapshot, usable_decks
from .models import Experiment, ExperimentGame, Job

SIZES = (20, 40, 80, 160)
MAX_OPEN = 3             # experiencias abertas por pessoa
MAX_OPPONENTS = 12
KEEP = 30                # por pessoa; ao passar, a mais antiga ja terminada sai


class LabError(Exception):
    """O pedido nao pode ser atendido; a mensagem e para o jogador."""


def create(player, deck, opponents, mode, level, games):
    """Nova experiencia com as listas de agora. deck e opponents: decks de usable_decks()."""
    unique = {opponent.pk: opponent for opponent in opponents}
    unique.pop(deck.pk, None)
    opponents = list(unique.values())
    if not opponents:
        raise LabError('Escolha pelo menos um deck adversário.')
    if len(opponents) > MAX_OPPONENTS:
        raise LabError('Escolha no máximo %d adversários: com mais do que isso sobram poucas partidas para cada um.' % MAX_OPPONENTS)
    if mode == Experiment.TABLE and len(opponents) < 3:
        raise LabError('A mesa de quatro precisa de pelo menos três adversários.')
    lists = {'deck': snapshot(deck), 'opponents': [snapshot(opponent) for opponent in opponents]}
    return _start(player, deck, lists, mode, level, games, random.SystemRandom().randrange(1, 2 ** 31 - 1))


def retest(player, before, deck):
    """O mesmo teste (adversarios, modo, nivel e quantidade) com a lista de agora de `deck`."""
    if before.status != Experiment.DONE:
        raise LabError('Espere a primeira terminar para comparar.')
    lists = {'deck': snapshot(deck), 'opponents': before.lists['opponents']}
    return _start(player, deck, lists, before.mode, before.level, before.games_total, before.seed, baseline=before)


def _start(player, deck, lists, mode, level, games, seed, baseline=None):
    if mode not in dict(Experiment.MODES) or level not in LEVELS or games not in SIZES:
        raise LabError('Escolha uma das opções da tela.')
    with transaction.atomic():
        mine = Experiment.objects.filter(owner=player)
        twin = mine.filter(status__in=(Experiment.QUEUED, Experiment.RUNNING), mode=mode, level=level, games_total=games,
                           deck=deck, baseline=baseline)
        for other in twin:          # dois cliques no botao: a mesma experiencia
            if other.lists == lists:
                return other
        if mine.filter(status__in=(Experiment.QUEUED, Experiment.RUNNING)).count() >= MAX_OPEN:
            raise LabError('Você já tem %d testes em andamento. Espere um terminar ou pare um deles.' % MAX_OPEN)
        made = Experiment.objects.create(owner=player, deck=deck, deck_name=deck.name, mode=mode, level=level,
                                         games_total=games, seed=seed, lists=lists, baseline=baseline)
        made.job = jobs.enqueue('experiment', {'experiment': str(made.pk)}, owner=player, total=games, key='experiment:%s' % made.pk)
        made.save(update_fields=['job'])
        old = mine.exclude(status__in=(Experiment.QUEUED, Experiment.RUNNING)).order_by('-created_at').values_list('pk', flat=True)[KEEP:]
        Experiment.objects.filter(pk__in=list(old)).delete()
    return made


def stop(experiment):
    """Para onde esta. As partidas ja jogadas ficam."""
    changed = Experiment.objects.filter(pk=experiment.pk, status__in=(Experiment.QUEUED, Experiment.RUNNING)).update(
        status=Experiment.CANCELLED, finished_at=timezone.now())
    if changed and experiment.job_id:
        jobs.cancel(experiment.job)
    return bool(changed)


def resume(experiment):
    """Continua uma que foi parada (ou que falhou), do ponto em que ficou."""
    with transaction.atomic():
        if Experiment.objects.filter(owner=experiment.owner, status__in=(Experiment.QUEUED, Experiment.RUNNING)).count() >= MAX_OPEN:
            raise LabError('Você já tem %d testes em andamento. Espere um terminar ou pare um deles.' % MAX_OPEN)
        if not Experiment.objects.filter(pk=experiment.pk, status__in=(Experiment.CANCELLED, Experiment.FAILED)).update(
                status=Experiment.QUEUED, finished_at=None):
            return False
        done = ExperimentGame.objects.filter(experiment=experiment).count()
        # Trabalho novo: o antigo pode ter sido apagado pela faxina ou ainda estar parando
        job = jobs.enqueue('experiment', {'experiment': str(experiment.pk)}, owner=experiment.owner, total=experiment.games_total)
        Job.objects.filter(pk=job.pk).update(progress=done)
        Experiment.objects.filter(pk=experiment.pk).update(job=job)
    return True


def remove(experiment):
    if experiment.is_open:
        stop(experiment)
    experiment.delete()


__all__ = ['LabError', 'create', 'retest', 'stop', 'resume', 'remove', 'usable_decks', 'SIZES']
