"""LABORATORIO: as paginas do Laboratorio de decks."""
import uuid

from django.contrib import messages
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.views import View

from accounts.views import get_current_player
from engine.bot import LEVEL_NAMES, LEVEL_NOTES, LEVELS, level_name

from . import jobs, report, service
from .lists import usable_decks
from .models import Experiment


def as_uuids(values):
    out = []
    for value in values:
        try:
            out.append(uuid.UUID(str(value)))
        except ValueError:
            continue
    return out


class LabView(View):
    """Pedir um teste novo e ver os que ja existem."""

    def get(self, request):
        return self.page(request)

    def page(self, request, status=200, problem='', chosen=None):
        player = get_current_player(request)
        decks = list(usable_decks().order_by('name'))
        chosen = chosen or {}
        wanted = as_uuids([chosen.get('deck') or request.GET.get('deck') or ''])
        current = wanted[0] if wanted else None
        mine = [deck for deck in decks if deck.owner_id == player.id]
        if current is None and decks:
            current = (mine or decks)[0].pk
        picked = set(chosen['foes']) if 'foes' in chosen else {deck.pk for deck in decks if deck.pk != current}
        if 'foes' not in chosen and len(picked) > service.MAX_OPPONENTS:
            picked = {deck.pk for deck in _spread(decks, current)[:service.MAX_OPPONENTS]}
        for deck in decks:
            deck.is_picked = deck.pk in picked
        experiments = list(Experiment.objects.select_related('owner').defer('lists')[:60])
        for experiment in experiments:
            experiment.level_text = level_name(experiment.level)
            experiment.summary = report.build(experiment)['overall'] if experiment.status == Experiment.DONE else None
            experiment.done = experiment.games_total if experiment.summary else experiment.games.count()
        return render(request, 'laboratorio/lab.html', {
            'player': player, 'my_decks': mine, 'group_decks': [deck for deck in decks if deck.owner_id != player.id], 'decks': decks,
            'current': current, 'levels': [(key, LEVEL_NAMES[key], LEVEL_NOTES[key]) for key in LEVELS], 'sizes': service.SIZES,
            'pace': report.pace(), 'max_foes': service.MAX_OPPONENTS, 'mode': chosen.get('mode') or 'duel', 'level': chosen.get('level') or 'bom',
            'games': chosen.get('games') or 40, 'problem': problem, 'worker_alive': jobs.worker_alive(),
            'mine': [e for e in experiments if e.owner_id == player.id], 'group': [e for e in experiments if e.owner_id != player.id][:12],
        }, status=status)

    def post(self, request):
        player = get_current_player(request)
        decks = {deck.pk: deck for deck in usable_decks()}
        wanted = as_uuids([request.POST.get('deck') or ''])
        foes = as_uuids(request.POST.getlist('foes'))
        games = request.POST.get('games') or ''
        chosen = {'deck': wanted[0] if wanted else '', 'foes': foes, 'mode': request.POST.get('mode') or '',
                  'level': request.POST.get('level') or '', 'games': int(games) if games.isdecimal() and len(games) < 5 else 0}
        try:
            deck = decks.get(wanted[0]) if wanted else None
            if deck is None:
                raise service.LabError('Escolha o deck que vai ser testado.')
            made = service.create(player, deck, [decks[pk] for pk in foes if pk in decks], chosen['mode'], chosen['level'], chosen['games'])
        except service.LabError as error:
            return self.page(request, status=400, problem=str(error), chosen=chosen)
        return redirect('lab_experiment', experiment_id=made.pk)


def _spread(decks, current):
    """Decks do grupo revezando os donos, para a escolha inicial nao ser so de uma pessoa."""
    by_owner = {}
    for deck in sorted(decks, key=lambda deck: deck.updated_at, reverse=True):
        if deck.pk != current:
            by_owner.setdefault(deck.owner_id, []).append(deck)
    rows = list(by_owner.values())
    return [row[place] for place in range(max(map(len, rows), default=0)) for row in rows if place < len(row)]


def context_for(experiment, player):
    result = report.build(experiment)
    before = experiment.baseline
    return {'x': experiment, 'r': result, 'p': report.progress(experiment), 'player': player, 'level_text': level_name(experiment.level),
            'cmp': report.compare(before, experiment) if before is not None else None,
            'is_mine': experiment.owner_id == player.id}


def revision(experiment, context):
    return '%s-%d-%s' % (experiment.status, context['p']['done'], int(context['p']['idle']))


class ExperimentView(View):
    def get(self, request, experiment_id):
        player = get_current_player(request)
        experiment = get_object_or_404(Experiment.objects.select_related('owner', 'job', 'baseline'), pk=experiment_id)
        context = context_for(experiment, player)
        decks = list(usable_decks().order_by('name'))
        context.update(rev=revision(experiment, context), retests=experiment.retests.select_related('owner').defer('lists'),
                       my_decks=[deck for deck in decks if deck.owner_id == player.id],
                       group_decks=[deck for deck in decks if deck.owner_id != player.id])
        return render(request, 'laboratorio/experiment.html', context)


class ExperimentLiveView(View):
    """O pedaco da pagina que muda enquanto as partidas chegam."""

    def get(self, request, experiment_id):
        experiment = Experiment.objects.select_related('owner', 'job', 'baseline').filter(pk=experiment_id).first()
        if experiment is None:
            return JsonResponse({'error': 'Esse teste foi apagado.'}, status=404)
        context = context_for(experiment, get_current_player(request))
        rev = revision(experiment, context)
        out = {'rev': rev, 'open': experiment.is_open}
        if rev != request.GET.get('rev'):
            out['html'] = render_to_string('laboratorio/_result.html', context, request=request)
        return JsonResponse(out)


class ExperimentActionView(View):
    """Parar, continuar, apagar (so o dono) e testar outra versao (qualquer um, vira um teste seu)."""

    def post(self, request, experiment_id, action):
        player = get_current_player(request)
        experiment = get_object_or_404(Experiment.objects.select_related('owner', 'job'), pk=experiment_id)
        here = redirect('lab_experiment', experiment_id=experiment.pk)
        if action not in ('parar', 'continuar', 'apagar', 'versao'):
            raise Http404
        try:
            if action == 'versao':
                wanted = as_uuids([request.POST.get('deck') or ''])
                deck = usable_decks().filter(pk=wanted[0]).first() if wanted else None
                if deck is None:
                    raise service.LabError('Escolha o deck da nova versão.')
                return redirect('lab_experiment', experiment_id=service.retest(player, experiment, deck).pk)
            if experiment.owner_id != player.id:
                raise service.LabError('Só quem pediu este teste pode mexer nele.')
            if action == 'parar':
                service.stop(experiment)
            elif action == 'continuar':
                service.resume(experiment)
            elif action == 'apagar':
                service.remove(experiment)
                messages.success(request, 'Teste apagado.')
                return redirect('lab')
        except service.LabError as error:
            messages.error(request, str(error))
        return here
