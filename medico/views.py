"""MEDICO: Decks > Medico do deck. A pagina le tudo e nao muda nada; trocar e so por pedido do dono."""
import uuid

from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views import View

from accounts.views import get_current_player
from combos import data as combo_data
from decks.models import Deck
from decks.service import DeckError, check_cards
from decks.views import json_body, need_player

from . import exames, partidas, receita, service
from .lista import Lista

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
    if not combo_data.has_combos():
        return [], set()
    from combos.models import ComboCard
    ids, _single = combo_data.deck_combos(deck)
    pieces = set()
    for start in range(0, len(ids), 500):
        pieces |= {str(key) for key in ComboCard.objects.filter(combo_id__in=ids[start:start + 500]).values_list('oracle_id', flat=True)}
    return combo_data.pick(ids, 4) if ids else [], pieces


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
        combos, pieces = whole_combos(deck)
        check = check_cards(deck.commander, deck.partner_commander, [(item.card, item.qty) for item in lista.items])
        exams = exames.all_exams(lista, check, combos)
        for exam in exams:
            exam['word'], exam['mark'] = STATE_WORDS[exam['state']]
        small = lista.count < SMALL
        games = partidas.diagnose(deck, player, {item.name: item.card.type_line for item in lista.items})
        plan = None
        if lista.plan is not None:
            plan = receita.Receita(lista, games['evidence'], check, pieces, budget, exams, only_theme).write()
        cards = {item.name: item for item in lista.items}
        for fact in games['stuck'] + games['idle']:
            fact['item'] = cards[fact['name']]
        by_id = {exam['id']: exam for exam in exams}
        ordered = sorted(exams, key=lambda exam: STATE_ORDER[exam['state']])
        mine = deck.owner_id == player.id
        done = service.done(request.session, deck.id) if mine else []
        return render(request, 'medico/deck.html', {
            'player': player, 'deck': deck, 'lista': lista, 'leaders': lista.leaders, 'mine': mine, 'small': small,
            'exams': ordered, 'mana': by_id['mana'], 'curve': by_id['curva'], 'check': check,
            'treat': [exam for exam in ordered if exam['state'] in (exames.BAD, exames.WARN)],
            'fine': sum(exam['state'] == exames.GOOD for exam in exams),
            'games': games, 'recipe': plan, 'pending': lista.pending, 'done': list(reversed(done)),
            'budget': budget, 'budgets': [(value, f'até US$ {value}') for value in receita.BUDGETS] + [(BUDGET_ANY, 'sem teto')],
            'only_theme': only_theme, 'source': source_words(lista),
            'client': {'swap': reverse('medico_trocar', args=[deck.id]), 'undo': reverse('medico_desfazer', args=[deck.id]),
                       'copy': reverse('medico_copiar', args=[deck.id]), 'ready': reverse('medico_pronto', args=[deck.id]),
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


class SwapView(View):
    """POST {out, in, qty, count}: aplica uma troca no deck do dono."""

    def post(self, request, deck_id):
        player, denied = need_player(request)
        if denied:
            return denied
        data = json_body(request)
        try:
            out_id, in_id = (int(data[key]) if data.get(key) else None for key in ('out', 'in'))
            quantity = int(data.get('qty') or 1)
            count = int(data['count']) if data.get('count') is not None else None
        except (TypeError, ValueError, AttributeError, KeyError):
            return JsonResponse({'error': 'Pedido inválido.'}, status=400)
        deck = get_object_or_404(Deck.visible(), id=deck_id)
        if deck.owner_id != player.id:
            return JsonResponse({'error': 'Só o dono pode trocar cartas deste deck.'}, status=403)
        if not is_commander(deck):
            return JsonResponse({'error': 'O médico só atende decks de Commander.'}, status=400)
        try:
            entry, check = service.swap(deck_id, player, out_id, in_id, quantity, count)
        except service.Conflict as error:
            return JsonResponse({'error': str(error), 'reload': True}, status=409)
        except DeckError as error:
            return JsonResponse({'error': str(error)}, status=400)
        service.remember(request.session, deck_id, service.done(request.session, deck_id) + [entry])
        return JsonResponse({'done': entry, 'valid': check.is_valid, 'count': service.main_count(deck)})


class UndoView(View):
    """POST {id}: desfaz uma troca feita por aqui."""

    def post(self, request, deck_id):
        player, denied = need_player(request)
        if denied:
            return denied
        deck = get_object_or_404(Deck.visible(), id=deck_id)
        if deck.owner_id != player.id:
            return JsonResponse({'error': 'Só o dono pode trocar cartas deste deck.'}, status=403)
        rows = service.done(request.session, deck_id)
        wanted = (json_body(request) or {}).get('id')
        entry = next((row for row in rows if row['id'] == wanted), None)
        if entry is None:
            return JsonResponse({'error': 'Essa troca já foi desfeita.', 'reload': True}, status=409)
        rest = [row for row in rows if row['id'] != wanted]
        try:
            check = service.undo(deck_id, player, entry)
        except service.Conflict as error:
            # O deck foi editado por fora: esta troca nao tem mais como voltar
            service.remember(request.session, deck_id, rest)
            return JsonResponse({'error': str(error), 'reload': True}, status=409)
        except DeckError as error:
            return JsonResponse({'error': str(error)}, status=400)
        service.remember(request.session, deck_id, rest)
        return JsonResponse({'undone': entry['id'], 'valid': check.is_valid, 'count': service.main_count(deck)})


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
