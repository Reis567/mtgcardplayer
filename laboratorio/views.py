"""LABORATORIO: as paginas do Laboratorio de decks."""
import uuid

from django.contrib import messages
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone
from django.views import View

from accounts.views import get_current_player
from cards.models import Card
from engine.bot import LEVEL_NAMES, LEVEL_NOTES, LEVELS, level_name

from . import escolha, jobs, report, rever, service
from .lists import group_of, how_bot, store_decks, trust, usable_decks
from .models import Experiment

# Os testes, na ordem da tela: endereco, a pergunta que respondem, icone, explicacao, titulo da pagina
TESTS = [
    ('confronto', 'Como o deck se sai?', 'sword', 'Contra um, alguns ou todos os decks do grupo: quanto ganha, em que turno, como perde.', 'Confronto'),
    ('prova', 'E contra os decks de loja?', 'archive', 'O deck enfrenta até 12 Commander de loja. Todos têm a mesma medida, então dá para ver em que nível ele está.', 'Prova contra os de loja'),
    ('troca', 'Vale trocar esta carta?', 'swap', 'Uma carta, um pacote ou até quatro opções no mesmo lugar, nas mesmas partidas.', 'Troca'),
    ('combinacoes', 'Qual a melhor combinação?', 'puzzle-piece', 'Marque as que podem sair e as candidatas. O laboratório elimina as piores e confirma a melhor.', 'Combinações'),
    ('dupla', 'Estas duas rendem mais juntas?', 'link', 'Nenhuma, só uma, só a outra e as duas: mede se uma melhora a outra.', 'Dupla'),
    ('quantidade', 'Quantos terrenos?', 'mountains', 'Terrenos, aceleração, compra ou remoção: joga com menos e com mais até achar o ponto.', 'Quantidade'),
    ('versao', 'A versão nova é melhor?', 'clock-counter-clockwise', 'A lista de agora contra uma lista antiga, nas mesmas partidas.', 'Nova contra antiga'),
    ('todos', 'Quem manda no grupo?', 'table', 'Todos contra todos, um contra um, com a tabela de quem ganha de quem.', 'Todos contra todos'),
]
SLUGS = {row[0]: row for row in TESTS}
KIND_OF = {'confronto': 'match', 'prova': 'match', 'troca': 'swap', 'combinacoes': 'combo', 'dupla': 'pair', 'quantidade': 'amount', 'versao': 'swap', 'todos': 'matrix'}
SPREADS = [('2', 'De 2 em 2, até 4 para cada lado'), ('1', 'De 1 em 1, até 2 para cada lado'), ('more', 'Só com mais'), ('less', 'Só com menos')]


def as_uuids(values):
    out = []
    for value in values:
        try:
            out.append(uuid.UUID(str(value)))
        except ValueError:
            continue
    return out


def as_ids(text, most=40):
    """'12,5,7' -> [12, 5, 7]; o que nao for numero cai fora."""
    return [int(part) for part in str(text or '').split(',')[:most] if part.isdecimal() and len(part) < 12]


def as_number(text):
    return int(text) if str(text or '').isdecimal() and len(str(text)) < 5 else 0


def split(decks, player):
    return {'my_decks': [deck for deck in decks if deck.owner_id == player.id], 'group_decks': [deck for deck in decks if deck.owner_id != player.id]}


class LabView(View):
    """A entrada: o que descobrir, a fila de agora e os testes que ja existem."""

    def get(self, request):
        player = get_current_player(request)
        decks = list(usable_decks().order_by('name'))
        wanted = as_uuids([request.GET.get('deck') or ''])
        deck = next((deck for deck in decks if wanted and deck.pk == wanted[0]), None)
        experiments = list(Experiment.objects.exclude(status__in=(Experiment.QUEUED, Experiment.RUNNING)).select_related(
            'owner', 'deck').defer('lists')[:60])          # os abertos aparecem na fila
        for experiment in experiments:
            experiment.level_text = level_name(experiment.level)
            experiment.title = experiment.plan.get('title', '')
            experiment.say = report.headline(experiment) if experiment.status == Experiment.DONE else None
            experiment.done = 0 if experiment.say else experiment.games.count()
        return render(request, 'laboratorio/lab.html', {
            'player': player, 'tests': TESTS, 'deck': deck, 'decks': decks, 'worker_alive': jobs.worker_alive(), 'queue': report.queue(),
            'mine': [e for e in experiments if e.owner_id == player.id], 'group': [e for e in experiments if e.owner_id != player.id][:12],
        })


class NewView(View):
    """O formulario de cada tipo de teste."""

    def get(self, request, slug):
        return self.page(request, slug)

    def page(self, request, slug, status=200, problem=''):
        if slug not in SLUGS:
            raise Http404
        player = get_current_player(request)
        asked = request.POST if request.method == 'POST' else request.GET
        decks = list(usable_decks().order_by('name'))
        mine = [deck for deck in decks if deck.owner_id == player.id]
        wanted = as_uuids([asked.get('deck') or ''])
        current = next((deck.pk for deck in decks if wanted and deck.pk == wanted[0]), None) or ((mine or decks)[0].pk if decks else None)
        most = service.MAX_MATRIX if slug == 'todos' else service.MAX_OPPONENTS
        given = set(as_uuids(asked.getlist('foes')))
        if not given and request.method == 'GET':
            others = [deck for deck in decks if slug == 'todos' or deck.pk != current]
            given = {deck.pk for deck in (others if len(others) <= most else _spread(others))[:most]}
        foes = decks
        if slug == 'prova':      # os adversarios sao os de loja
            foes = list(store_decks())
            for deck in foes:
                deck.label = deck.ready.label
            asked_ids = set(as_uuids(asked.getlist('foes')))
            given = asked_ids or {deck.pk for deck in foes[:10]}
        for deck in foes:
            deck.is_picked = deck.pk in given
        kind = KIND_OF[slug]
        sizes = {'confronto': service.SIZES, 'prova': service.SIZES, 'todos': service.ROUNDS, 'combinacoes': tuple(service.SCREENS)}.get(slug) or service.BLOCKS[kind]
        cards = {name: _brief(as_ids(asked.get(name))) for name in ('out', 'into')}
        olds = [{'x': row, 'name': service.before_of(row)[1]} for row in Experiment.objects.filter(kind__in=('match', 'swap', 'amount', 'pair', 'combo'))
                .exclude(deck=None).select_related('deck', 'owner')[:40]] if slug == 'versao' else []
        from decks.models import DeckVersion
        versions = list(DeckVersion.objects.filter(deck__in=decks).select_related('deck')[:200]) if slug == 'versao' else []
        for row in versions:
            row.pk_text = str(row.pk)
        data = {'slug': slug, 'max': most, 'pace': report.pace(), 'fallback': report.PACE, 'seats': {'duel': 2, 'trio': 3, 'table': 4},
                'out': cards['out'], 'into': cards['into'], 'maxOut': {'troca': service.MAX_PACK, 'combinacoes': service.MAX_OUT, 'dupla': 2}.get(slug, 0),
                'maxIn': {'troca': service.MAX_PACK, 'combinacoes': service.MAX_IN, 'dupla': 2}.get(slug, 0), 'maxOptions': service.MAX_OPTIONS,
                'screens': service.SCREENS, 'people': len({row['x'].owner_id for row in report.queue()['rows']} - {player.id}), 'deckApi': reverse('lab_deck'), 'cardApi': reverse('lab_cards')}
        return render(request, 'laboratorio/new.html', {
            'player': player, 'decks': decks, **split(decks, player), 'current': current, 'slug': slug, 'kind': kind, 'test': SLUGS[slug], 'tests': TESTS,
            'levels': [(key, LEVEL_NAMES[key], LEVEL_NOTES[key]) for key in LEVELS], 'sizes': sizes, 'middle': sizes[1], 'max_foes': most,
            'groups': [(key, row[0]) for key, row in service.GROUPS.items()], 'spreads': SPREADS, 'olds': olds, 'versions': versions, 'foes': foes, 'before': asked.get('before', ''),
            'what': asked.get('what') or 'lands', 'spread': asked.get('spread') or '2',
            'mode': asked.get('mode') or 'duel', 'level': asked.get('level') or 'bom', 'first': asked.get('first') or 'any',
            'games': as_number(asked.get('games')) or sizes[1], 'every': asked.get('every') == '1', 'problem': problem, 'worker_alive': jobs.worker_alive(), 'data': data,
        }, status=status)

    def post(self, request, slug):
        live = request.headers.get('X-Requested-With') == 'XMLHttpRequest'
        try:
            made = self.make(request, slug)
        except service.LabError as error:
            if live:
                return JsonResponse({'error': str(error)}, status=400)
            return self.page(request, slug, status=400, problem=str(error))
        url = reverse('lab_experiment', args=[made.pk])
        return JsonResponse({'url': url}) if live else redirect(url)

    def make(self, request, slug):
        if slug not in SLUGS:
            raise Http404
        player, form = get_current_player(request), request.POST
        decks = {deck.pk: deck for deck in usable_decks()}
        rivals = {deck.pk: deck for deck in store_decks()} if slug == 'prova' else decks
        foes = [rivals[pk] for pk in as_uuids(form.getlist('foes')) if pk in rivals]
        level, games, every = form.get('level') or '', as_number(form.get('games')), form.get('every') == '1'
        if slug == 'todos':
            return service.create_matrix(player, foes, level, games, every)
        wanted = as_uuids([form.get('deck') or ''])
        deck = decks.get(wanted[0]) if wanted else None
        if deck is None:
            raise service.LabError('Escolha o deck que vai ser testado.')
        mode, first = form.get('mode') or '', form.get('first') or 'any'
        if slug in ('confronto', 'prova'):
            return service.create(player, deck, foes, mode, level, games, first, every)
        common = (player, deck, foes, mode, level, first, games)
        if slug == 'troca':
            options = [as_ids(text) for text in form.getlist('option')]
            return service.create_swap(*common, as_ids(form.get('out')), options, every)
        if slug == 'combinacoes':
            return service.create_combo(*common, as_ids(form.get('out')), as_ids(form.get('into')), every)
        if slug == 'dupla':
            return service.create_pair(*common, as_ids(form.get('pair')), as_ids(form.get('out')), every)
        if slug == 'quantidade':
            return service.create_amount(*common, form.get('what') or '', form.get('spread') or '', every)
        old = as_uuids([form.get('before') or ''])
        before = Experiment.objects.filter(pk=old[0]).first() if old else None
        kept = _version(form.get('before'))
        if kept is not None:
            from decks.versions import lab_entry
            entry, name = lab_entry(kept), kept.name or 'Lista de antes de %s' % timezone.localtime(kept.created_at).strftime('%d/%m %H:%M')
        elif before is not None:
            entry, name = service.before_of(before)
        elif old and old[0] in decks:
            entry, name = service.snapshot(decks[old[0]]), decks[old[0]].name
        else:
            raise service.LabError('Escolha a lista antiga.')
        return service.create_version(player, deck, entry, foes, mode, level, first, games, name, every)


class CompareView(View):
    """Comparar de 2 a 4 decks inteiros: chega com os parentes do deck ja marcados e um botao so."""

    def get(self, request):
        return self.page(request)

    def page(self, request, status=200, problem=''):
        player = get_current_player(request)
        asked = request.POST if request.method == 'POST' else request.GET
        decks = list(usable_decks().order_by('name'))
        wanted = as_uuids([asked.get('deck') or ''])
        mine = sorted([deck for deck in decks if deck.owner_id == player.id], key=lambda deck: deck.updated_at, reverse=True)
        deck = next((deck for deck in decks if wanted and deck.pk == wanted[0]), None) or next(iter(mine or decks), None)
        shown = escolha.groups(deck, decks, player) if deck is not None else []
        picks = {group['key']: group['pick'] for group in shown if len(group['pick']) > 1}
        here = {row.pk for group in shown for row, _ in group['rows']}
        given = [pk for pk in as_uuids(asked.getlist('com')) if pk in here][:escolha.MOST - 1]
        chosen = [deck.pk] + given if given else next(iter(picks.values()), [])
        for group in shown:
            group['size'] = len(group['pick'])
        boss = {str(row.pk): ' + '.join(escolha.leaders(row)) for group in shown for row, _ in group['rows']}
        if deck is not None:
            boss[str(deck.pk)] = ' + '.join(escolha.leaders(deck))
        rivals = {against: len(escolha.rivals([deck], against, decks)) for against in ('grupo', 'loja')} if deck is not None else {}
        data = {'picks': {key: [str(pk) for pk in pks] for key, pks in picks.items()}, 'boss': boss, 'most': escolha.MOST, 'pace': report.pace(), 'fallback': report.PACE,
                'mesa': service.TABLES, 'iguais': escolha.EQUAL, 'duplas': service.ROUNDS, 'um': service.SIZES, 'rivals': rivals,
                'people': len({row['x'].owner_id for row in report.queue()['rows']} - {player.id})}
        return render(request, 'laboratorio/compare.html', {
            'player': player, **split(decks, player), 'deck': deck, 'shown': shown, 'chosen': set(chosen), 'data': data, 'problem': problem, 'worker_alive': jobs.worker_alive(),
            'how': asked.get('how') or '', 'every': asked.get('every') == '1', 'against': asked.get('against') or ('grupo' if rivals.get('grupo', 0) >= 3 or not rivals.get('loja') else 'loja'),
            'level': asked.get('level') or 'bom', 'levels': [(key, LEVEL_NAMES[key], LEVEL_NOTES[key]) for key in LEVELS],
        }, status=status)

    def post(self, request):
        live = request.headers.get('X-Requested-With') == 'XMLHttpRequest'
        form, usable = request.POST, list(usable_decks())
        known = {deck.pk: deck for deck in [*store_decks(), *usable]}
        wanted = list(dict.fromkeys(as_uuids([form.get('deck') or '', *form.getlist('com')])))
        try:
            made = escolha.create(get_current_player(request), [known[pk] for pk in wanted if pk in known], form.get('how') or '', form.get('against') or 'grupo',
                                  form.get('level') or '', as_number(form.get('size')), usable, form.get('every') == '1')
        except service.LabError as error:
            return JsonResponse({'error': str(error)}, status=400) if live else self.page(request, status=400, problem=str(error))
        url = reverse('lab_experiment', args=[made.pk])
        return JsonResponse({'url': url}) if live else redirect(url)


def _version(value):
    """'v12' -> a versao guardada do deck (decks/versions.py)."""
    from decks.models import DeckVersion
    text = str(value or '')
    return DeckVersion.objects.filter(pk=int(text[1:])).select_related('deck__owner').first() if text[:1] == 'v' and text[1:].isdecimal() and len(text) < 12 else None


def _spread(decks):
    """Decks do grupo revezando os donos, para a escolha inicial nao ser so de uma pessoa."""
    by_owner = {}
    for deck in sorted(decks, key=lambda deck: deck.updated_at, reverse=True):
        by_owner.setdefault(deck.owner_id, []).append(deck)
    rows = list(by_owner.values())
    return [row[place] for place in range(max(map(len, rows), default=0)) for row in rows if place < len(row)]


def _brief(ids):
    """As cartas para a tela, na ordem pedida, com o que o bot faz com cada uma."""
    found = Card.objects.in_bulk(ids)
    out = []
    for pk in ids:
        card = found.get(pk)
        if card is not None:
            how, why = how_bot(card)
            out.append({'id': pk, 'name': card.name.split(' // ')[0], 'image': card.image_normal or card.image_small or '', 'bot': how, 'why': why,
                        'type': card.type_line or '', 'cmc': int(card.cmc or 0)})
    return out


class DeckCardsView(View):
    """As cartas de um deck, para escolher o que sai."""

    def get(self, request):
        wanted = as_uuids([request.GET.get('deck') or ''])
        deck = usable_decks().filter(pk=wanted[0]).first() if wanted else None
        if deck is None:
            return JsonResponse({'error': 'Deck não encontrado.'}, status=404)
        rows = list(deck.cards.select_related('card').order_by('card__name'))
        cards = {row['id']: row for row in _brief([row.card_id for row in rows])}
        counts = {key: 0 for key in service.GROUPS}
        for row in rows:
            for key in group_of(row.card):
                counts[key] += row.quantity
        return JsonResponse({'name': deck.name, 'identity': deck.color_identity or '', 'counts': counts,
                             'cards': [{**cards[row.card_id], 'quantity': row.quantity} for row in rows]})


class CardsView(View):
    """Cartas que entram: cabem neste deck? o bot sabe jogar?"""

    def get(self, request):
        ids = as_ids(request.GET.get('ids'), most=30)
        wanted = as_uuids([request.GET.get('deck') or ''])
        deck = usable_decks().filter(pk=wanted[0]).first() if wanted else None
        rows = _brief(ids)
        if deck is not None:
            colors = dict(Card.objects.filter(pk__in=ids).values_list('pk', 'color_identity'))
            here = set(deck.cards.filter(card__name__in=[card.name for card in Card.objects.filter(pk__in=ids)]).values_list('card__name', flat=True))
            here = {name.split(' // ')[0] for name in here}
            for row in rows:
                if set(colors.get(row['id']) or '') - set(deck.color_identity or ''):
                    row['problem'] = 'Não cabe nas cores do comandante.'
                row['here'] = row['name'] in here
        return JsonResponse({'cards': rows})


# ---------------------------------------------------------------- um teste
def context_for(experiment, player):
    result = report.build(experiment)
    before = experiment.baseline
    foes = experiment.lists['opponents']
    return {'x': experiment, 'r': result, 'p': report.progress(experiment), 'player': player, 'level_text': level_name(experiment.level),
            'cmp': report.compare(before, experiment) if before is not None else None,
            'title': experiment.plan.get('title', ''), 'foe_names': [foe['name'] for foe in foes],
            'deck_trust': trust(experiment.lists['deck']['bot']),
            'is_mine': experiment.owner_id == player.id, 'takes': takes(experiment, player, result)}


def takes(experiment, player, result):
    """As listas que o dono do deck pode aplicar ou copiar, quando o teste termina."""
    if experiment.plan.get('rounds'):          # as rodadas ja sao decks: a pagina leva a cada um
        return []
    if experiment.is_open or experiment.deck_id is None or experiment.deck.owner_id != player.id or experiment.deck.is_archived:
        return []
    found = service.variants(experiment)
    if not found:
        return []
    base = dict(experiment.lists['deck']['cards'])
    names = {card.pk: card.name.split(' // ')[0] for card in Card.objects.filter(
        pk__in={pk for _, _, entry in found for pk, _ in entry['cards']} | set(base)).only('pk', 'name')}
    winners = {row['name'] for row in (result.get('arms') if experiment.kind == 'versions' else result.get('versus') or []) if row.get('verdict') == 'above'} \
        if experiment.kind in ('versions', 'swap') else set()
    out = []
    for number, name, entry in found:
        cards = dict(entry['cards'])
        out.append({'number': number, 'name': name, 'best': name in winners or (experiment.kind == 'combo' and result['say']['kind'] == 'good'),
                    'enter': sorted(names[pk] for pk, count in cards.items() if count > base.get(pk, 0) and pk in names),
                    'leave': sorted(names[pk] for pk, count in base.items() if count > cards.get(pk, 0) and pk in names)})
    return out


def revision(experiment, context):
    return '%s-%d-%s%s' % (experiment.status, context['p']['done'], int(context['p']['idle']), '-t' if experiment.plan.get('all') else '')


class ExperimentView(View):
    def get(self, request, experiment_id):
        player = get_current_player(request)
        experiment = get_object_or_404(Experiment.objects.select_related('owner', 'job', 'baseline', 'deck'), pk=experiment_id)
        context = context_for(experiment, player)
        context.update(rev=revision(experiment, context), can_extend=service.can_extend(experiment, open_question(experiment, context['r'])), can_finish=service.can_finish(experiment),
                       usable=experiment.deck_id is not None and usable_decks().filter(pk=experiment.deck_id).exists())
        return render(request, 'laboratorio/experiment.html', context)


def open_question(experiment, result):
    """Ainda ha o que descobrir com mais partidas?"""
    if experiment.kind == 'match':
        return not result['overall']['verdict']
    return result['say']['kind'] == 'flat' and bool(result.get('blocks'))


class ExperimentLiveView(View):
    """O pedaco da pagina que muda enquanto as partidas chegam."""

    def get(self, request, experiment_id):
        experiment = Experiment.objects.select_related('owner', 'job', 'baseline', 'deck').filter(pk=experiment_id).first()
        if experiment is None:
            return JsonResponse({'error': 'Esse teste foi apagado.'}, status=404)
        context = context_for(experiment, get_current_player(request))
        rev = revision(experiment, context)
        out = {'rev': rev, 'open': experiment.is_open}
        if rev != request.GET.get('rev'):
            out['html'] = render_to_string('laboratorio/_live.html', context, request=request)
        return JsonResponse(out)


class ExperimentActionView(View):
    """Parar, continuar, jogar todas, mais partidas, apagar (so o dono) e testar a lista de agora contra a deste teste (qualquer um)."""

    def post(self, request, experiment_id, action):
        player = get_current_player(request)
        experiment = get_object_or_404(Experiment.objects.select_related('owner', 'job', 'deck'), pk=experiment_id)
        if action not in ('parar', 'continuar', 'mais', 'todas', 'apagar'):
            raise Http404
        try:
            if experiment.owner_id != player.id:
                raise service.LabError('Só quem pediu este teste pode mexer nele.')
            if action == 'parar':
                service.stop(experiment)
            elif action == 'continuar':
                service.resume(experiment)
            elif action == 'todas':
                service.play_all(experiment)
            elif action == 'mais':
                service.extend(experiment)
            else:
                service.remove(experiment)
                messages.success(request, 'Teste apagado.')
                return redirect('lab')
        except service.LabError as error:
            messages.error(request, str(error))
        return redirect('lab_experiment', experiment_id=experiment.pk)


class ReviewView(View):
    """Uma partida guardada, lance a lance; nas comparacoes, as listas lado a lado na mesma semente."""

    def get(self, request, experiment_id, number):
        experiment = get_object_or_404(Experiment.objects.select_related('owner', 'deck'), pk=experiment_id)
        page = rever.page(experiment, number)
        if page is None:
            raise Http404
        return render(request, 'laboratorio/review.html', {'player': get_current_player(request), 'x': experiment, 'v': page,
                                                           'title': experiment.plan.get('title', '')})


class RhythmView(View):
    """Mao e ritmo: milhares de partidas sem oponente, contadas no navegador."""

    def get(self, request):
        from .ritmo import deck_data
        player = get_current_player(request)
        decks = list(usable_decks().order_by('name'))
        wanted = as_uuids([request.GET.get('deck') or ''])
        shown = split(decks, player)
        deck = next((deck for deck in decks if wanted and deck.pk == wanted[0]), None) or next(iter(shown['my_decks'] or decks), None)
        return render(request, 'laboratorio/rhythm.html', {'player': player, 'decks': decks, **shown, 'deck': deck,
                                                           'data': deck_data(deck) if deck is not None else None})


# ---------------------------------------------------------------- em que turno sai
class TogetherView(View):
    def get(self, request):
        player = get_current_player(request)
        decks = list(usable_decks().order_by('name'))
        wanted = as_uuids([request.GET.get('deck') or ''])
        mine = [deck for deck in decks if deck.owner_id == player.id]
        current = next((deck.pk for deck in decks if wanted and deck.pk == wanted[0]), None) or ((mine or decks)[0].pk if decks else None)
        return render(request, 'laboratorio/juntas.html', {'player': player, 'decks': decks, **split(decks, player), 'current': current})


class TogetherApiView(View):
    def get(self, request):
        from .juntas import study
        wanted = as_uuids([request.GET.get('deck') or ''])
        deck = usable_decks().filter(pk=wanted[0]).first() if wanted else None
        extra = as_number(request.GET.get('extra'))
        made = study(deck, as_ids(request.GET.get('cards')), extra if extra in (1, 2) else 0) if deck is not None else None
        return JsonResponse(made) if made else JsonResponse({'error': 'Escolha uma carta do deck.'}, status=404)
