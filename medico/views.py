"""MEDICO: Decks > Medico do deck. A pagina le tudo e nao muda nada; trocar e so por pedido do dono."""
import logging
import uuid

from django.apps import apps
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views import View

from accounts.templatetags.ui import asset
from accounts.views import get_current_player
from cards.models import Card
from combos import data as combo_data
from decks.models import Deck
from decks.service import DeckError, check_cards
from decks.views import json_body, need_player
from laboratorio.evidence import tried_swaps

from . import exames, modelo, numeros, partidas, plano, prontuario, receita, service
from .lista import Lista
from .models import Consulta

logger = logging.getLogger(__name__)

BUDGET_ANY = 0
SMALL = 20              # com menos cartas que isso nao ha o que examinar
STATE_ORDER = {exames.BAD: 0, exames.WARN: 1, exames.INFO: 2, exames.GOOD: 3}
STATE_WORDS = {exames.BAD: ('Tratar', 'warning-circle'), exames.WARN: ('Atenção', 'warning'),
               exames.GOOD: ('Em dia', 'check-circle'), exames.INFO: ('Informativo', 'info')}


def open_decks():
    """Decks de Commander que o medico atende (o deck de draft fica de fora)."""
    decks = Deck.visible().select_related('owner', 'commander', 'partner_commander')
    return [deck for deck in decks.order_by('name') if is_commander(deck)]


def is_commander(deck):
    return getattr(deck, 'format', 'commander') in ('commander', '', None) and deck.commander_id is not None


def budget_of(request):
    try:
        value = int(request.GET.get('teto', receita.BUDGET_DEFAULT))
    except ValueError:
        return receita.BUDGET_DEFAULT
    return value if value in receita.BUDGETS or value == BUDGET_ANY else receita.BUDGET_DEFAULT


class PickView(View):
    """Escolher o deck."""

    def get(self, request):
        player = get_current_player(request)
        if not player:
            return redirect('login')
        wanted = (request.GET.get('deck') or '').strip()
        if wanted:
            try:
                return redirect('medico_deck', deck_id=uuid.UUID(wanted))
            except ValueError:
                pass
        decks = open_decks()
        return render(request, 'medico/pick.html', {
            'player': player, 'my_decks': [deck for deck in decks if deck.owner_id == player.id],
            'group_decks': [deck for deck in decks if deck.owner_id != player.id and not deck.owner.is_bot],
            'gone': request.GET.get('sumiu') == '1'})


def whole_combos(deck):
    """(combos completos para a tela, oracle_id de todas as pecas)."""
    whole, _near, pieces = deck_combos(deck)
    return whole, pieces


def deck_combos(deck):
    """(combos completos para a tela, {combo: carta que falta}, oracle_id das pecas dos completos)."""
    if not combo_data.has_combos():
        return [], {}, set()
    from combos.models import ComboCard
    ids, single = combo_data.deck_combos(deck)
    pieces = set()
    for start in range(0, len(ids), 500):
        pieces |= {str(key) for key in ComboCard.objects.filter(combo_id__in=ids[start:start + 500]).values_list('oracle_id', flat=True)}
    return combo_data.pick(ids, 6) if ids else [], single or {}, pieces


def lab_facts(deck):
    """O que o Laboratorio ja jogou com este deck, ou {}. Sem o modulo, o medico segue sem testes."""
    try:
        from laboratorio.evidence import for_deck
    except ImportError:
        return {}
    try:
        facts = for_deck(deck)
    except Exception:           # teste e enfeite aqui: nunca derruba o laudo
        logger.exception('medico: sem os testes do laboratorio')
        return {}
    return facts if facts.get('games') else {}


def lab_view(facts, cards):
    """Os testes do Laboratorio em numeros de tela, so com cartas da lista de hoje."""
    if not facts or not facts.get('decided'):
        return None
    rows = [dict(fact, name=name, item=cards[name]) for name, fact in facts['cards'].items() if name in cards]
    stuck = [dict(row, share=exames.pct(row['stuck'] / row['seen'])) for row in rows
             if row['seen'] >= 20 and row['bot'] == 'full' and row['stuck'] / row['seen'] >= 0.4]
    return {'games': facts['games'], 'decided': facts['decided'], 'wins': facts['wins'], 'expected': exames.decimal(facts['expected']),
            'low': exames.pct(facts['low']), 'high': exames.pct(facts['high']), 'fair': exames.pct(facts['expected'] / facts['decided']),
            'enough': facts['enough'], 'last': facts['last_at'], 'tests': facts['tests'], 'trust': facts['trust'],
            'verdict': 'acima' if facts['low'] > facts['expected'] / facts['decided'] else 'abaixo' if facts['high'] < facts['expected'] / facts['decided'] else '',
            'above': [row for row in rows if row['verdict'] == 'above'], 'below': [row for row in rows if row['verdict'] == 'below'],
            'stuck': sorted(stuck, key=lambda row: -row['share'])[:8]}


class DeckDoctorView(View):
    """O diagnostico inteiro de um deck."""

    def get(self, request, deck_id):
        player = get_current_player(request)
        if not player:
            return redirect('login')
        deck = Deck.visible().select_related('owner', 'commander', 'partner_commander').filter(id=deck_id).first()
        if deck is None or not is_commander(deck):
            return redirect(reverse('medico') + '?sumiu=1')
        budget, only_theme = budget_of(request), request.GET.get('tema') == '1'
        lista = Lista(deck)
        combos, near, pieces = deck_combos(deck)
        check = check_cards(deck.commander, deck.partner_commander, [(item.card, item.qty) for item in lista.items])
        exams = exames.all_exams(lista, check, combos)
        small = lista.count < SMALL
        force = None if small else plano.exam_force(lista, combos)
        for exam in exams + ([force] if force else []):
            exam['word'], exam['mark'] = STATE_WORDS[exam['state']]
        games = partidas.diagnose(deck, player, {item.name: item.card.type_line for item in lista.items})
        lab = lab_facts(deck)
        recipe = None
        if lista.plan is not None:
            recipe = receita.Receita(lista, games['evidence'], check, pieces, budget, exams, only_theme, lab, tried_swaps(deck)).write()
        cards = {item.name: item for item in lista.items}
        for fact in games['stuck'] + games['idle'] + (games['wins']['cards'] + games['wins']['sure'] if games['wins'] else []):
            fact['item'] = cards[fact['name']]
        by_id = {exam['id']: exam for exam in exams}
        top, rest = exames.worst_first(exams)
        # As cinco funcoes aparecem juntas no exame de funcoes
        ordered = sorted((exam for exam in exams if exam['id'] not in exames.ROLE_INFO), key=lambda exam: STATE_ORDER[exam['state']])
        mine = deck.owner_id == player.id
        done = service.done(request.session, deck.id) if mine else []
        past, model = None, None
        if not small:
            model = modelo.build(lista)
            # So a visita do dono, com os dados do comandante ja aqui, vale como consulta
            past = prontuario.visit(lista, numeros.measure(lista), [row['title'] for row in top + rest],
                                    mine and not lista.pending and lista.plan is not None, request.GET.get('consulta', ''))
        return render(request, 'medico/deck.html', {
            'player': player, 'deck': deck, 'lista': lista, 'leaders': lista.leaders, 'mine': mine, 'small': small,
            'exams': ordered, 'mana': by_id['mana'], 'curve': by_id['curva'], 'check': check, 'plan': by_id.get('plano'),
            'jobs': by_id['funcoes'], 'replies': by_id['respostas'], 'wins': by_id['vitoria'], 'rules': by_id.get('regras'), 'force': force,
            'near': [] if small else plano.near_combos(lista, near), 'top': top, 'rest': rest, 'past': past, 'lab': lab_view(lab, cards),
            'pastas': apps.is_installed('pastas'),
            'treat': [exam for exam in ordered if exam['state'] in (exames.BAD, exames.WARN)],
            'fine': sum(exam['state'] == exames.GOOD for exam in ordered),
            'games': games, 'recipe': recipe, 'pending': lista.pending, 'done': list(reversed(done)),
            'budget': budget, 'budgets': [(value, f'até US$ {value}') for value in receita.BUDGETS] + [(BUDGET_ANY, 'sem teto')],
            'only_theme': only_theme, 'source': source_words(lista), 'model': model,
            'client': {'swap': reverse('medico_trocar', args=[deck.id]), 'undo': reverse('medico_desfazer', args=[deck.id]),
                       'copy': reverse('medico_copiar', args=[deck.id]), 'ready': reverse('medico_pronto', args=[deck.id]),
                       'preview': reverse('medico_simular', args=[deck.id]), 'worker': asset('js/medico-sim.js'),
                       'names': {str(item.card.id): item.short for item in lista.items}, 'images': {
                           str(item.card.id): item.card.image_normal or item.card.image_small or '' for item in lista.items if not item.land},
                       'pastas': apps.is_installed('pastas'), 'past': past and past['id'],
                       'count': lista.count, 'pending': lista.pending}})


def source_words(lista):
    """De onde vem a comparacao, em uma frase."""
    if lista.plan is None:
        return ''
    if lista.plan.source == 'usage' and lista.plan.data:
        total = f'{lista.plan.shown_decks:,}'.replace(',', '.')
        return f'Comparado com {total} decks de {lista.short} (EDHREC).'
    if lista.plan.data:
        return 'Há poucos decks deste comandante: a comparação usa comandantes parecidos.'
    return 'Sem dados de uso deste comandante agora: a comparação usa o texto das cartas e a popularidade no formato.'


def wanted_changes(data):
    """[(sai, entra, quantas)] de um pedido {out, in, qty} ou {swaps: [...]}. ValueError quando vem torto."""
    rows = data['swaps'] if data.get('swaps') is not None else [data]
    if not isinstance(rows, list) or not 1 <= len(rows) <= service.MOST:
        raise ValueError
    found = []
    for row in rows:
        out_id, in_id = (int(row[key]) if row.get(key) else None for key in ('out', 'in'))
        found.append((out_id, in_id, int(row.get('qty') or 1)))
    return found


class PreviewView(View):
    """POST {swaps: [...]}: a lista com as trocas marcadas, sem gravar nada. {consulta: id}: a lista daquela consulta.

    Devolve os numeros exatos de antes e depois e o modelo para o navegador jogar as duas versoes.
    """

    def post(self, request, deck_id):
        _player, denied = need_player(request)
        if denied:
            return denied
        deck = get_object_or_404(Deck.visible().select_related('commander', 'partner_commander'), id=deck_id)
        if not is_commander(deck):
            return JsonResponse({'error': 'O médico só atende decks de Commander.'}, status=400)
        data = json_body(request)
        if isinstance(data, dict) and data.get('consulta'):
            visit = Consulta.objects.filter(deck=deck, id=as_uuid(data['consulta'])).select_related('deck').first()
            if visit is None:
                return JsonResponse({'error': 'Essa consulta não está mais guardada.'}, status=404)
            return JsonResponse({'model': modelo.build(Lista(deck, rows=prontuario.cards_of(visit)))})
        try:
            changes = wanted_changes(data)
        except (TypeError, ValueError, AttributeError, KeyError):
            return JsonResponse({'error': 'Pedido inválido.'}, status=400)
        cards = Card.objects.in_bulk({pk for out_id, in_id, _quantity in changes for pk in (out_id, in_id) if pk})
        before = Lista(deck)
        after = Lista(deck, changes=[(cards.get(out_id), cards.get(in_id), max(1, min(quantity, 99))) for out_id, in_id, quantity in changes])
        return JsonResponse({'changes': numeros.compare(numeros.measure(before), numeros.measure(after)), 'model': modelo.build(after),
                             'count': after.count, 'size': after.size})


def as_uuid(value):
    try:
        return uuid.UUID(str(value))
    except ValueError:
        return None


class SwapView(View):
    """POST {out, in, qty, count} ou {swaps: [...], count}: aplica no deck do dono, tudo ou nada."""

    def post(self, request, deck_id):
        player, denied = need_player(request)
        if denied:
            return denied
        data = json_body(request)
        try:
            changes = wanted_changes(data)
            count = int(data['count']) if data.get('count') is not None else None
        except (TypeError, ValueError, AttributeError, KeyError):
            return JsonResponse({'error': 'Pedido inválido.'}, status=400)
        deck = get_object_or_404(Deck.visible(), id=deck_id)
        if deck.owner_id != player.id:
            return JsonResponse({'error': 'Só o dono pode trocar cartas deste deck.'}, status=403)
        if not is_commander(deck):
            return JsonResponse({'error': 'O médico só atende decks de Commander.'}, status=400)
        try:
            entries, check = service.swap_many(deck_id, player, changes, count)
        except service.Conflict as error:
            return JsonResponse({'error': str(error), 'reload': True}, status=409)
        except DeckError as error:
            return JsonResponse({'error': str(error)}, status=400)
        service.remember(request.session, deck_id, service.done(request.session, deck_id) + entries)
        return JsonResponse({'done': entries[0], 'all': entries, 'valid': check.is_valid, 'count': service.main_count(deck)})


class UndoView(View):
    """POST {id} desfaz uma troca feita por aqui; {all: true} desfaz todas as guardadas."""

    def post(self, request, deck_id):
        player, denied = need_player(request)
        if denied:
            return denied
        deck = get_object_or_404(Deck.visible(), id=deck_id)
        if deck.owner_id != player.id:
            return JsonResponse({'error': 'Só o dono pode trocar cartas deste deck.'}, status=403)
        rows, data = service.done(request.session, deck_id), json_body(request) or {}
        every = isinstance(data, dict) and data.get('all') is True
        wanted = data.get('id') if isinstance(data, dict) else None
        chosen = rows if every else [row for row in rows if row['id'] == wanted]
        if not chosen:
            return JsonResponse({'error': 'Essa troca já foi desfeita.', 'reload': True}, status=409)
        rest = [row for row in rows if row not in chosen]
        try:
            check = service.undo_many(deck_id, player, chosen)
        except service.Conflict as error:
            # O deck foi editado por fora: esta troca nao tem mais como voltar. No desfazer geral as outras ainda podem ter
            if not every:
                service.remember(request.session, deck_id, rest)
            return JsonResponse({'error': str(error) if not every else 'O deck foi editado por fora e nem todas voltam. Desfaça uma por uma.',
                                 'reload': not every}, status=409)
        except DeckError as error:
            return JsonResponse({'error': str(error)}, status=400)
        service.remember(request.session, deck_id, rest)
        return JsonResponse({'undone': chosen[0]['id'], 'ids': [row['id'] for row in chosen], 'valid': check.is_valid,
                             'count': service.main_count(deck)})


class CopyView(View):
    """POST: copia o deck e devolve o endereco do medico na copia."""

    def post(self, request, deck_id):
        player, denied = need_player(request)
        if denied:
            return denied
        deck = get_object_or_404(Deck.visible().select_related('commander', 'partner_commander'), id=deck_id)
        if deck.owner_id != player.id:
            return JsonResponse({'error': 'Só o dono pode copiar o deck por aqui.'}, status=403)
        if not is_commander(deck):
            return JsonResponse({'error': 'O médico só atende decks de Commander.'}, status=400)
        copy = service.copy_deck(deck, player)
        return JsonResponse({'url': reverse('medico_deck', args=[copy.id]), 'name': copy.name})


class ReadyView(View):
    """GET: os dados do comandante ja chegaram? A pagina pergunta enquanto eles sao buscados."""

    def get(self, request, deck_id):
        player, denied = need_player(request)
        if denied:
            return denied
        deck = get_object_or_404(Deck.visible().select_related('commander', 'partner_commander'), id=deck_id)
        return JsonResponse({'ready': not is_commander(deck) or not Lista(deck).pending})
