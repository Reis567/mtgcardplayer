from django.shortcuts import render, redirect, get_object_or_404
from django.views import View
from django.views.decorators.csrf import csrf_exempt
from django.utils.decorators import method_decorator
from django.http import HttpResponse, JsonResponse
from django.contrib import messages
from django.core.paginator import Paginator
from django.urls import reverse
from django.db.models import Min
import json
import uuid
from urllib.parse import urlsplit
from accounts.views import get_current_player, get_tab_id, _safe_next
from cards import portugues, typo
from cards.models import Card
from .models import Deck, DeckCard
from engine.validators import can_pair, pair_needs
from .service import (
    BOARD_LABELS, SIDE_BOARDS, TYPE_GROUPS, DeckError, arrange, card_info, card_payload, check_cards, find_cards,
    legal_status, move_card, deck_text, printings, read_list, revalidate, rows_from_payload, search_cards,
    side_from_payload, side_marks, store_deck, suggest_names,
)

# Uma lista de deck não passa disso nem com comentários e edição em cada linha
MAX_LIST_CHARS = 60000


def json_body(request):
    """Corpo JSON do pedido como dict, ou None."""
    try:
        data = json.loads(request.body or b'{}')
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def need_player(request):
    """(perfil, None) ou (None, resposta 401) para as chamadas JSON."""
    player = get_current_player(request)
    if player:
        return player, None
    return None, JsonResponse({'error': 'Escolha um perfil para continuar.'}, status=401)


class ParseDecklistView(View):
    """Lê a lista colada e devolve as cartas achadas e o que não existe no catálogo"""

    SUGGEST_FOR = 15        # sugestões só para as primeiras linhas não encontradas (cada uma custa uma busca)

    def post(self, request):
        _player, denied = need_player(request)
        if denied:
            return denied
        data = json_body(request)
        if data is None:
            return JsonResponse({'error': 'Pedido inválido.'})
        text = str(data.get('decklist') or '').strip()
        if not text:
            return JsonResponse({'error': 'A lista está vazia.'})
        if len(text) > MAX_LIST_CHARS:
            return JsonResponse({'error': 'A lista é grande demais para um deck.'})
        fixes = data.get('fixes') if isinstance(data.get('fixes'), dict) else None

        reading = read_list(text, fixes)
        if not reading.entries and not reading.missing:
            if reading.side:
                return JsonResponse({'error': 'A lista só tem cartas de sideboard ou maybeboard: faltam as cartas do deck.'})
            return JsonResponse({'error': 'Não achei nenhuma carta na lista.'})

        found = [entry['card'] for entry in reading.entries]
        status = legal_status(found + [entry['card'] for entry in reading.side])

        def listed(entries):
            return [dict(card_payload(entry['card'], status.get(entry['card'].id, '')),
                         qty=entry['qty'], found=True, section=entry['section'], lines=entry['lines'])
                    for entry in entries]

        cards = listed(reading.entries)

        # O que não casou exatamente: nada entra sozinho, o jogador escolhe entre as sugestões
        missing = []
        for position, line in enumerate(reading.missing):
            names = suggest_names(line.name) if position < self.SUGGEST_FOR else []
            options = [card for card in find_cards([(name, '') for name in names]) if card]
            option_status = legal_status(options)
            missing.append({
                'line': line.line, 'text': line.name, 'raw': line.raw, 'qty': line.quantity,
                'counted': line.counted, 'section': line.section,
                'suggestions': [card_payload(card, option_status.get(card.id, '')) for card in options],
            })

        # Quem pode dividir o comando com quem, entre as cartas da lista
        infos = {card.name: card_info(card) for card in found}
        needs = {name: pair_needs(info) for name, info in infos.items()}
        able = [name for name, value in needs.items() if value]
        pairs = {
            name: [other for other in able if other != name and can_pair(infos[name], infos[other])]
            for name in able
        }
        for entry in cards:
            entry['pair_needs'] = needs.get(entry['name'], [])

        return JsonResponse({
            'name': reading.name,
            'cards': cards,
            # BOARDS: sideboard e maybeboard, guardados com o deck e fora das 100 ('section' diz a lista)
            'side': listed(reading.side),
            'missing': missing,
            'outside': [{'section': section, 'label': label, 'count': sum(line.quantity for line in lines),
                         'cards': [{'qty': line.quantity, 'name': line.name} for line in lines]}
                        for section, label, lines in reading.outside],
            'ignored': reading.ignored,
            'commanders': [card.name for card in reading.commanders][:2],
            'pairs': pairs,
            'total': len(cards),
        })


class DeckCardSearchView(View):
    """Busca de carta pelo nome para acrescentar ao deck ou corrigir uma linha"""

    def get(self, request):
        _player, denied = need_player(request)
        if denied:
            return denied
        query = request.GET.get('q', '').strip()[:80]
        if len(query) < 2:
            return JsonResponse({'results': []})
        return JsonResponse({'results': search_cards(query, commanders=request.GET.get('commander') == '1')})


class DeckPrintingsView(View):
    """Impressões de uma carta, para o jogador escolher a arte que vai para a mesa"""

    def get(self, request):
        _player, denied = need_player(request)
        if denied:
            return denied
        try:
            card = Card.objects.filter(id=int(request.GET.get('card', ''))).first()
        except ValueError:
            card = None
        if card is None:
            return JsonResponse({'error': 'Carta não encontrada.'}, status=404)
        return JsonResponse({'name': card.name, 'current': card.id, 'printings': printings(card)})


class DeckCheckView(View):
    """Valida um deck que ainda está na tela (importação ou edição), sem gravar"""

    def post(self, request):
        _player, denied = need_player(request)
        if denied:
            return denied
        try:
            commander, partner, rows = arrange(*rows_from_payload(json_body(request)))
        except DeckError as problem:
            return JsonResponse({'error': str(problem)}, status=400)
        return JsonResponse(check_cards(commander, partner, rows).as_json())


class DeckListView(View):
    """Lista de todos os decks"""

    def get(self, request):
        tab_id = get_tab_id(request)
        player = get_current_player(request)
        if not player:
            return redirect('login')

        # Mostrar todos os decks, com os do jogador atual primeiro
        decks = Deck.visible().select_related('commander', 'partner_commander', 'owner')

        # Separar decks próprios e de outros
        my_decks = [d for d in decks if d.owner_id == player.id]
        other_decks = [d for d in decks if d.owner_id != player.id]

        return render(request, 'decks/deck_list.html', {
            'my_decks': my_decks,
            'other_decks': other_decks,
            'player': player,
            'tab_id': tab_id
        })


class DeckImportView(View):
    """Importar deck de texto"""

    def get(self, request):
        tab_id = get_tab_id(request)
        player = get_current_player(request)
        if not player:
            return redirect('login')

        return render(request, 'decks/deck_import.html', {
            'player': player,
            'tab_id': tab_id
        })

    def post(self, request):
        if request.content_type == 'application/json':
            return self.save_reviewed(request)

        tab_id = get_tab_id(request)
        player = get_current_player(request)
        if not player:
            return redirect('login')

        deck_name = request.POST.get('name', '').strip()[:100]
        commander_name = request.POST.get('commander', '').strip()
        partner_name = request.POST.get('partner', '').strip()
        decklist_text = request.POST.get('decklist', '').strip()

        def again(**problem):
            return render(request, 'decks/deck_import.html', dict(problem, player=player, tab_id=tab_id, form_data={
                'name': deck_name, 'commander': commander_name, 'partner': partner_name or None,
                'decklist': decklist_text,
            }))

        if not decklist_text:
            return again(error='Cole a lista de cartas do deck.')
        if len(decklist_text) > MAX_LIST_CHARS:
            return again(error='A lista é grande demais para um deck.')

        reading = read_list(decklist_text)
        # Comandante: o que veio no formulário ou, sem ele, a seção Commander da lista
        if commander_name:
            chosen = find_cards([(commander_name, '')] + ([(partner_name, '')] if partner_name else []))
            commander, partner = chosen[0], chosen[1] if partner_name else None
        else:
            listed = reading.commanders
            commander, partner = (listed + [None, None])[:2]
            if commander is None:
                return again(error='Diga quem é o comandante do deck.')

        # Nada de carta "parecida": o que não existe no catálogo volta para o jogador corrigir
        # (linha de sideboard ou maybeboard que não existe só fica de fora, sem travar o deck)
        missing = [line.name for line in reading.missing if line.section not in SIDE_BOARDS]
        if commander is None:
            missing.insert(0, commander_name)
        if partner_name and partner is None:
            missing.insert(0, partner_name)
        if missing:
            return again(errors=['Não encontrei "%s" no catálogo. Confira o nome em inglês.' % name for name in missing[:12]]
                         + (['E mais %d que não encontrei.' % (len(missing) - 12)] if len(missing) > 12 else []))

        try:
            deck, _check = store_deck(player, deck_name or reading.name, commander, partner, reading.rows,
                                      source=decklist_text, side=reading.side_rows)
        except DeckError as problem:
            return again(error=str(problem))

        redirect_url = f'/decks/{deck.id}/?tab={tab_id}' if tab_id else f'/decks/{deck.id}/'
        return redirect(redirect_url)

    def save_reviewed(self, request):
        """Grava o deck que o jogador revisou na tela: as cartas chegam pelo id."""
        player, denied = need_player(request)
        if denied:
            return denied
        data = json_body(request)
        try:
            commander, partner, rows = rows_from_payload(data)
            deck, check = store_deck(player, str(data.get('name') or ''), commander, partner, rows,
                                     source=str(data.get('source') or '')[:MAX_LIST_CHARS],
                                     side=side_from_payload(data))
        except DeckError as problem:
            return JsonResponse({'error': str(problem)}, status=400)
        return JsonResponse({'url': reverse('deck_detail', args=[deck.id]), 'valid': check.is_valid})


MATCH_PAGE = 12


def _money(value):
    """'US$ 1.234,56' (acima de cem dolares, sem centavos)."""
    text = f'{value:,.0f}' if value >= 100 else f'{value:,.2f}'
    return 'US$ ' + text.replace(',', ' ').replace('.', ',').replace(' ', '.')


class DeckDetailView(View):
    """Detalhes do deck"""

    def get(self, request, deck_id):
        tab_id = get_tab_id(request)
        player = get_current_player(request)
        if not player:
            return redirect('login')

        # Permitir visualizar qualquer deck
        deck = get_object_or_404(Deck.commanders(), id=deck_id)
        # BOARDS: as três listas vêm numa consulta só; daqui em diante `deck_cards` é só a principal
        every_card = list(deck.all_cards.select_related('card').order_by('card__name'))
        portugues.dress([dc.card for dc in every_card])
        deck_cards = [dc for dc in every_card if dc.board == DeckCard.MAIN]

        # Regras e lista de banidas de hoje: marca as cartas com problema
        check = revalidate(deck, deck_cards)
        for dc in deck_cards:
            dc.marks = check.marks.get(dc.card.name, ())

        # BOARDS: sideboard e maybeboard, fora das 100. Não entram em nenhuma conta
        # desta página (regras, curva, cores, preço, análises): só são listados.
        side_cards = [dc for dc in every_card if dc.board != DeckCard.MAIN]
        soft = side_marks(deck.commander, deck.partner_commander, [dc.card for dc in side_cards])
        for dc in side_cards:
            dc.marks = soft.get(dc.card_id, ())
        # O dono manda a carta para outra lista direto daqui: os destinos de cada lista
        owner_here = deck.owner_id == player.id and not deck.is_archived
        targets = {
            DeckCard.MAIN: {'key': DeckCard.MAIN, 'label': 'Deck', 'to': 'o deck', 'icon': 'stack'},
            DeckCard.SIDEBOARD: {'key': DeckCard.SIDEBOARD, 'label': 'Sideboard', 'to': 'o sideboard', 'icon': 'tray'},
            DeckCard.MAYBEBOARD: {'key': DeckCard.MAYBEBOARD, 'label': 'Talvez', 'to': 'o talvez', 'icon': 'bookmark-simple'},
        }

        def moves_from(board):
            return [target for key, target in targets.items() if key != board] if owner_here else []

        side_boards = []
        for board in SIDE_BOARDS:
            rows = [dc for dc in side_cards if dc.board == board]
            side_boards.append({'key': board, 'label': BOARD_LABELS[board], 'cards': rows,
                                'count': sum(dc.quantity for dc in rows), 'moves': moves_from(board)})

        # Agrupar cartas por tipo
        cards_by_type = {
            'Creatures': [],
            'Instants': [],
            'Sorceries': [],
            'Enchantments': [],
            'Artifacts': [],
            'Planeswalkers': [],
            'Lands': [],
            'Other': []
        }

        # Dados para curva de mana
        mana_curve = {i: 0 for i in range(8)}  # 0-6 e 7+

        # Distribuicao de cores
        color_distribution = {'W': 0, 'U': 0, 'B': 0, 'R': 0, 'G': 0, 'C': 0}

        total_cmc, spell_count = 0, 0
        game_changers = [card.name for card in (deck.commander, deck.partner_commander) if card and card.game_changer]

        for dc in deck_cards:
            card = dc.card
            qty = dc.quantity
            type_line = card.type_line.lower() if card.type_line else ''
            if card.game_changer:
                game_changers.append(card.name)
            if 'land' not in type_line:
                total_cmc += (card.cmc or 0) * qty
                spell_count += qty

            # Agrupar por tipo
            if 'creature' in type_line:
                cards_by_type['Creatures'].append(dc)
            elif 'instant' in type_line:
                cards_by_type['Instants'].append(dc)
            elif 'sorcery' in type_line:
                cards_by_type['Sorceries'].append(dc)
            elif 'enchantment' in type_line:
                cards_by_type['Enchantments'].append(dc)
            elif 'artifact' in type_line:
                cards_by_type['Artifacts'].append(dc)
            elif 'planeswalker' in type_line:
                cards_by_type['Planeswalkers'].append(dc)
            elif 'land' in type_line:
                cards_by_type['Lands'].append(dc)
            else:
                cards_by_type['Other'].append(dc)

            # Curva de mana (excluir lands)
            if 'land' not in type_line:
                cmc = int(card.cmc) if card.cmc else 0
                if cmc >= 7:
                    mana_curve[7] += qty
                else:
                    mana_curve[cmc] += qty

            # Distribuicao de cores
            if card.colors:
                for color in card.colors.split(','):
                    color = color.strip().upper()
                    if color in color_distribution:
                        color_distribution[color] += qty
            else:
                color_distribution['C'] += qty

        # Remover categorias vazias
        cards_by_type = {k: v for k, v in cards_by_type.items() if v}

        # Calcular max para escala do grafico
        max_mana_curve = max(mana_curve.values()) if mana_curve.values() else 1
        total_colored = sum(color_distribution.values()) or 1

        from game.insights import deck_insights, is_land
        from game.stats import deck_history
        history = deck_history(deck)
        by_name = {dc.card.name: dc.card for dc in deck_cards}
        for card in (deck.commander, deck.partner_commander):
            if card:
                by_name.setdefault(card.name, card)
        insights = deck_insights(deck, history, list(by_name),
                                 lands=[name for name, card in by_name.items() if is_land(card.type_line)])
        for card in insights.get('cards', ()):
            card['card'] = by_name.get(card['name'])
        for row in history['versus']:
            row['against'] = insights.get('versus', {}).get(row['commander'].id)
        match_page = Paginator(history['seats'], MATCH_PAGE).get_page(request.GET.get('partidas'))

        return render(request, 'decks/deck_detail.html', {
            'deck': deck,
            'deck_cards': deck_cards,
            'export_text': deck_text(deck, deck_cards, exact=True, side_cards=side_cards),
            'side_boards': side_boards,
            'main_moves': moves_from(DeckCard.MAIN),
            'move_url': reverse('deck_move', args=[deck.id]),
            'side_total': sum(board['count'] for board in side_boards),
            'check': check,
            'commander_marks': [
                (card.name, check.marks[card.name]) for card in (deck.commander, deck.partner_commander)
                if card and card.name in check.marks],
            'history': history,
            'insights': insights,
            'match_page': match_page,
            'open_matches': 'partidas' in request.GET,
            # PAGINAS: botao de levar o deck para a mesa. O pedido cria a sala; se o jogador ja
            # esta numa sala aberta, ele volta para ca com ?levar=1 e a pagina pergunta aonde levar
            # (so nesse caso as salas sao consultadas). Deck fora das regras: a janela explica.
            'open_seats': self._open_seats(player, deck) if request.GET.get('levar') == '1' else [],
            'take_open': request.GET.get('levar') == '1' and not deck.is_archived,
            'avg_cmc': ('%.2f' % (total_cmc / spell_count)).replace('.', ',') if spell_count else None,
            'price': self._price(deck, deck_cards),
            'game_changers': game_changers,
            'player': player,
            'is_owner': deck.owner_id == player.id and not deck.is_archived,
            'came_from': self._came_from(request, deck),
            'card_count': deck.card_count(),
            'tab_id': tab_id,
            'cards_by_type': cards_by_type,
            'mana_curve': mana_curve,
            'max_mana_curve': max_mana_curve,
            'color_distribution': color_distribution,
            'total_colored': total_colored,
        })

    @staticmethod
    def _open_seats(player, deck):
        """PAGINAS: salas abertas em que o jogador esta sentado (para perguntar aonde levar o deck)."""
        if deck.is_archived:
            return []
        from lobby.views import open_seats_of
        return open_seats_of(player)

    @staticmethod
    def _price(deck, deck_cards):
        """Preco estimado em dolar: a impressao mais barata de cada carta, sem terrenos basicos.

        Retorna None quando nenhuma carta do deck tem preco conhecido.
        """
        entries = [(deck.commander, 1)] + ([(deck.partner_commander, 1)] if deck.partner_commander else [])
        entries += [(dc.card, dc.quantity) for dc in deck_cards]
        entries = [(card, qty) for card, qty in entries if card and 'basic land' not in (card.type_line or '').lower()]
        cheapest = dict(Card.objects.filter(
            oracle_id__in={card.oracle_id for card, _qty in entries if card.oracle_id},
            digital=False, price_usd__gt=0,
        ).values('oracle_id').annotate(low=Min('price_usd')).values_list('oracle_id', 'low'))

        total, unknown, priced = 0, 0, []
        for card, qty in entries:
            value = cheapest.get(card.oracle_id) or card.price_usd
            if not value:
                unknown += qty
                continue
            total += value * qty
            priced.append({'card': card, 'value': value, 'text': _money(value)})
        if not priced:
            return None
        priced.sort(key=lambda item: (-item['value'], item['card'].name))
        return {'total': _money(total), 'unknown': unknown, 'top': priced[:5]}

    @staticmethod
    def _came_from(request, deck):
        """De onde o jogador abriu o deck (perfil ou lista), para voltar depois de excluir."""
        referer = urlsplit(request.META.get('HTTP_REFERER', ''))
        if referer.netloc == request.get_host() and (
                referer.path.startswith('/perfis/') or referer.path == '/decks/'):
            return referer.path
        return ''

    def post(self, request, deck_id):
        """Deletar deck - apenas o dono pode"""
        tab_id = get_tab_id(request)
        player = get_current_player(request)
        if not player:
            return redirect('login')

        # Apenas o dono pode deletar
        deck = get_object_or_404(Deck.commanders(), id=deck_id, owner=player, is_archived=False)

        if request.POST.get('action') == 'delete':
            name = deck.name
            deck.remove()
            messages.success(request, f'Deck "{name}" excluído.')
            return redirect(_safe_next(request, '/decks/'))

        redirect_url = f'/decks/{deck_id}/?tab={tab_id}' if tab_id else f'/decks/{deck_id}/'
        return redirect(redirect_url)


class DeckExportView(View):
    """O deck em texto, com as opções da aba Exportar. Qualquer perfil pode ver qualquer deck."""

    def get(self, request, deck_id):
        _player, denied = need_player(request)
        if denied:
            return denied
        deck = get_object_or_404(Deck.commanders().select_related('commander', 'partner_commander'), id=deck_id)

        def on(name, default):
            return request.GET.get(name, default) not in ('0', '', 'false', 'off')

        text = deck_text(deck, commander=on('commander', '1'), sections=on('sections', '1'),
                         sets=on('sets', '1'), exact=on('art', '1'), side=on('side', '1'))
        return HttpResponse(text, content_type='text/plain; charset=utf-8')


class DeckEditView(View):
    """Editar um deck do jogador: cartas, quantidades, comandante e nome"""

    def get(self, request, deck_id):
        player = get_current_player(request)
        if not player:
            return redirect('login')
        deck = get_object_or_404(Deck.commanders().select_related('commander', 'partner_commander'), id=deck_id)
        if deck.is_archived:
            messages.error(request, 'Este deck foi excluído e não pode mais ser editado.')
            return redirect('deck_detail', deck_id=deck.id)
        if deck.owner_id != player.id:
            messages.error(request, 'Só o dono pode editar este deck.')
            return redirect('deck_detail', deck_id=deck.id)

        every_row = list(deck.all_cards.select_related('card').order_by('card__name'))
        rows = [dc for dc in every_row if dc.board == DeckCard.MAIN]
        side_rows = [dc for dc in every_row if dc.board != DeckCard.MAIN]
        status = legal_status([deck.commander, deck.partner_commander] + [dc.card for dc in rows + side_rows])

        def payload(card):
            return card_payload(card, status.get(card.id, ''))

        config = {
            'deck': {'id': str(deck.id), 'name': deck.name, 'url': reverse('deck_detail', args=[deck.id])},
            'commander': payload(deck.commander),
            'partner': payload(deck.partner_commander) if deck.partner_commander else None,
            'cards': [dict(payload(dc.card), qty=dc.quantity) for dc in rows],
            # BOARDS: as listas laterais e em qual delas a tela abre (?lista=sideboard)
            'side': {board: [dict(payload(dc.card), qty=dc.quantity) for dc in side_rows if dc.board == board]
                     for board in SIDE_BOARDS},
            'board': request.GET.get('lista') if request.GET.get('lista') in SIDE_BOARDS else 'main',
            'groups': TYPE_GROUPS,
            'urls': {
                'save': reverse('deck_edit', args=[deck.id]), 'check': reverse('deck_check'),
                'search': reverse('deck_card_search'), 'printings': reverse('deck_printings'),
                'card': '/cards/card/0/',
            },
        }
        return render(request, 'decks/deck_edit.html', {'deck': deck, 'player': player, 'config': config})

    def post(self, request, deck_id):
        player, denied = need_player(request)
        if denied:
            return denied
        deck = Deck.commanders().filter(id=deck_id, owner=player, is_archived=False).first()
        if deck is None:
            return JsonResponse({'error': 'Esse deck não existe ou não é seu.'}, status=404)
        data = json_body(request)
        try:
            commander, partner, rows = rows_from_payload(data)
            deck, check = store_deck(player, str(data.get('name') or '').strip() or deck.name, commander, partner, rows,
                                     deck=deck, side=side_from_payload(data))
        except DeckError as problem:
            return JsonResponse({'error': str(problem)}, status=400)
        messages.success(request, 'Deck salvo.' if check.is_valid else 'Deck salvo. Ainda há pendências para ele ir para a mesa.')
        return JsonResponse({'url': reverse('deck_detail', args=[deck.id]), 'valid': check.is_valid})


class DeckMoveView(View):
    """BOARDS: manda uma carta do deck para outra lista (principal, sideboard ou talvez), direto da página do deck"""

    def post(self, request, deck_id):
        player, denied = need_player(request)
        if denied:
            return denied
        deck = Deck.commanders().select_related('commander', 'partner_commander').filter(
            id=deck_id, owner=player, is_archived=False).first()
        if deck is None:
            return JsonResponse({'error': 'Esse deck não existe ou não é seu.'}, status=404)
        data = json_body(request) or {}
        try:
            was_valid = deck.is_valid
            card, check = move_card(deck, int(data.get('row')), str(data.get('to')))
        except (TypeError, ValueError):
            return JsonResponse({'error': 'Pedido inválido.'}, status=400)
        except DeckError as problem:
            return JsonResponse({'error': str(problem)}, status=400)
        board = str(data.get('to'))
        text = '%s foi para %s.' % (card.name.split(' // ')[0], 'o deck' if board == DeckCard.MAIN else 'o ' + BOARD_LABELS[board].lower())
        if check is not None and was_valid != check.is_valid:
            text += ' O deck está pronto para jogar.' if check.is_valid else ' O deck ficou com pendências.'
        messages.success(request, text)
        return JsonResponse({'ok': True, 'valid': deck.is_valid, 'message': text})


class DeckAnalyzerView(View):
    """Analisador de Deck - analisa deck existente e da sugestoes"""

    RECOMMENDED_COUNTS = {
        'ramp': {'min': 8, 'ideal': 12, 'name': 'Ramp'},
        'removal': {'min': 6, 'ideal': 10, 'name': 'Removal'},
        'draw': {'min': 8, 'ideal': 12, 'name': 'Card Draw'},
        'board_wipe': {'min': 2, 'ideal': 4, 'name': 'Board Wipes'},
        'lands': {'min': 33, 'ideal': 37, 'name': 'Terrenos'},
    }

    KNOWN_COMBOS = [
        {
            'name': 'Dramatic Scepter',
            'cards': ['Isochron Scepter', 'Dramatic Reversal'],
            'description': 'Mana infinita'
        },
        {
            'name': 'Thoracle',
            'cards': ['Thassa\'s Oracle', 'Demonic Consultation'],
            'description': 'Vitoria instantanea'
        },
        {
            'name': 'Niv Curiosity',
            'cards': ['Niv-Mizzet', 'Curiosity'],
            'description': 'Dano infinito'
        },
    ]

    def get_player_context(self, request):
        tab_id = get_tab_id(request)
        player = get_current_player(request)
        return {'player': player, 'tab_id': tab_id}

    def categorize_card(self, card):
        import re
        categories = []
        oracle = (card.oracle_text or '').lower()
        type_line = (card.type_line or '').lower()

        if re.search(r'add .* mana|search .* land|treasure', oracle):
            categories.append('ramp')
        if re.search(r'destroy target|exile target|deals .* damage to', oracle):
            categories.append('removal')
        if re.search(r'draw .* card|draws .* card|scry', oracle):
            categories.append('draw')
        if re.search(r'destroy all|exile all', oracle):
            categories.append('board_wipe')
        if 'land' in type_line:
            categories.append('lands')

        return categories

    def detect_combos(self, card_names):
        found = []
        names_lower = [n.lower() for n in card_names]

        for combo in self.KNOWN_COMBOS:
            cards_lower = [c.lower() for c in combo['cards']]
            if all(any(cc in cn for cn in names_lower) for cc in cards_lower):
                found.append(combo)
        return found

    def get(self, request, deck_id):
        context = self.get_player_context(request)
        if not context['player']:
            return redirect('login')

        deck = get_object_or_404(Deck.commanders(), id=deck_id)
        deck_cards = deck.cards.select_related('card').all()

        analysis = {
            'mana_curve': {i: 0 for i in range(8)},
            'type_distribution': {},
            'color_distribution': {'W': 0, 'U': 0, 'B': 0, 'R': 0, 'G': 0, 'C': 0},
            'category_counts': {k: 0 for k in self.RECOMMENDED_COUNTS.keys()},
            'avg_cmc': 0,
            'total_cards': deck.card_count(),
        }

        total_cmc = 0
        non_land_count = 0
        card_names = [deck.commander.name]
        deck_list = [deck.commander] + [dc.card for dc in deck_cards]   # PASTAS

        for dc in deck_cards:
            card = dc.card
            qty = dc.quantity
            type_line = (card.type_line or '').lower()
            card_names.append(card.name)

            if 'land' not in type_line:
                cmc = int(card.cmc) if card.cmc else 0
                total_cmc += cmc * qty
                non_land_count += qty
                analysis['mana_curve'][min(cmc, 7)] += qty

            main_type = 'Other'
            for t in ['Creature', 'Instant', 'Sorcery', 'Enchantment', 'Artifact', 'Planeswalker', 'Land']:
                if t.lower() in type_line:
                    main_type = t
                    break
            analysis['type_distribution'][main_type] = analysis['type_distribution'].get(main_type, 0) + qty

            if card.colors:
                for color in card.colors.split(','):
                    color = color.strip().upper()
                    if color in analysis['color_distribution']:
                        analysis['color_distribution'][color] += qty
            else:
                analysis['color_distribution']['C'] += qty

            for cat in self.categorize_card(card):
                if cat in analysis['category_counts']:
                    analysis['category_counts'][cat] += qty

        analysis['avg_cmc'] = round(total_cmc / non_land_count, 2) if non_land_count > 0 else 0

        # PASTAS: as cartas do deck que formam cada combo, para guardar daqui
        found_combos = [dict(combo, saveable=[card for name in combo['cards'] for card in deck_list if name.lower() in card.name.lower()])
                        for combo in self.detect_combos(card_names)]

        alerts = []
        warnings = []

        for cat_id, rec in self.RECOMMENDED_COUNTS.items():
            count = analysis['category_counts'].get(cat_id, 0)
            if count < rec['min']:
                alerts.append(f"Faltam {rec['name']}: {count}/{rec['min']} minimo")
            elif count < rec['ideal']:
                warnings.append(f"{rec['name']} abaixo do ideal: {count}/{rec['ideal']}")

        if analysis['avg_cmc'] > 3.5:
            alerts.append(f"CMC medio muito alto: {analysis['avg_cmc']}")
        if analysis['total_cards'] < 100:
            alerts.append(f"Deck incompleto: {analysis['total_cards']}/100 cartas")

        context.update({
            'deck': deck,
            'analysis': analysis,
            'recommendations': self.RECOMMENDED_COUNTS,
            'alerts': alerts,
            'warnings': warnings,
            'found_combos': found_combos,
            'max_curve': max(analysis['mana_curve'].values()) or 1,
            'total_colored': sum(analysis['color_distribution'].values()) or 1,
        })

        return render(request, 'decks/deck_analyzer.html', context)


LANDS_DEFAULT, LANDS_MIN, LANDS_MAX = 37, 30, 45
BASIC_OF = {'W': 'Plains', 'U': 'Island', 'B': 'Swamp', 'R': 'Mountain', 'G': 'Forest'}


def lands_wanted(value):
    """Número de terrenos pedido, sempre dentro do que o formulário aceita.

    Vazio, texto ou número quebrado viram o padrão; fora da faixa vai para o limite.
    """
    try:
        lands = int(str(value).strip())
    except (TypeError, ValueError):
        return LANDS_DEFAULT
    return max(LANDS_MIN, min(LANDS_MAX, lands))


def is_land_card(card):
    """Terreno pela face da frente (carta dupla com terreno no verso conta como mágica)."""
    return 'land' in (card.type_line or '').split(' // ')[0].lower()


def cost_pips(mana_cost):
    """Quantos símbolos de cada cor há num custo. Híbrido conta para as duas cores."""
    import re
    pips = dict.fromkeys('WUBRG', 0)
    for symbol in re.findall(r'\{([^}]+)\}', mana_cost or ''):
        for color in set(symbol.upper()) & set('WUBRG'):
            pips[color] += 1
    return pips


class ManaBaseGeneratorView(View):
    """Gerador de Mana Base"""

    def get_player_context(self, request):
        tab_id = get_tab_id(request)
        player = get_current_player(request)
        saved_decks = Deck.visible().filter(commander__isnull=False).select_related('owner').order_by('name')
        return {'player': player, 'tab_id': tab_id, 'saved_decks': saved_decks,
                'lands_min': LANDS_MIN, 'lands_max': LANDS_MAX}

    def color_needs(self, rows, commanders=()):
        """Peso de cada cor: os símbolos de todas as cartas; comandante conta em dobro."""
        color_pips = dict.fromkeys('WUBRG', 0)
        weighted = [(card, 2) for card in commanders if card] + list(rows)
        for card, quantity in weighted:
            for color, count in cost_pips(card.mana_cost).items():
                color_pips[color] += count * quantity
        return color_pips

    def suggest_lands(self, colors, color_pips, total_lands=LANDS_DEFAULT):
        from django.db.models import F, Min

        suggestions = {'basics': {}, 'duals': [], 'utility': []}

        # Cor da identidade sem símbolo nenhum ainda ganha pelo menos um básico;
        # sem símbolo em cor nenhuma, divide por igual
        weights = {color: color_pips.get(color, 0) for color in colors}
        if not any(weights.values()):
            weights = dict.fromkeys(colors, 1)
        total_pips = sum(weights.values())
        basic_count = max(total_lands - 12, 15)
        for color in colors:
            suggestions['basics'][BASIC_OF[color]] = max(1, round(basic_count * weights[color] / total_pips))

        # Terrenos de duas ou mais cores, todos dentro da identidade do deck, os mais jogados primeiro
        if len(colors) >= 2:
            lands = (Card.objects.filter(type_line__icontains='Land', color_identity__contains=',')
                     .exclude(type_line__icontains='Basic')
                     .exclude(commander_legal__in=['banned', 'not_legal']))
            for color in 'WUBRG':
                if color not in colors:
                    lands = lands.exclude(color_identity__contains=color)
            best = (lands.values('name', 'oracle_id').annotate(rank=Min('edhrec_rank'), first_id=Min('id'))
                    .order_by(F('rank').asc(nulls_last=True), 'name')[:40])
            ids, seen = [], set()
            for row in best:
                # A impressão reversível ("Nome // Nome") é a mesma carta
                key = row['oracle_id'] or row['name'].split(' // ')[0].lower()
                if key not in seen and len(ids) < 10:
                    seen.add(key)
                    ids.append(row['first_id'])
            found = Card.objects.in_bulk(ids)
            suggestions['duals'] = [found[card_id] for card_id in ids if card_id in found]

        # Utilitários. A Command Tower não serve para deck de uma cor só ou incolor.
        names = ['Reliquary Tower', "Rogue's Passage"]
        if len(colors) >= 2:
            names.insert(0, 'Command Tower')
        for card in find_cards([(name, '') for name in names]):
            if card:
                suggestions['utility'].append(card)

        return suggestions

    def parse_decklist(self, decklist_text):
        """Lê a lista colada, em qualquer formato aceito na importação, e separa terrenos de mágicas."""
        reading = read_list(decklist_text)
        cards_data = []
        land_count = non_land_count = 0
        for card, quantity in reading.rows:
            is_land = is_land_card(card)
            cards_data.append({
                'card': card, 'name': card.name, 'quantity': quantity, 'mana_cost': card.mana_cost,
                'is_land': is_land, 'color_identity': card.color_identity,
            })
            if is_land:
                land_count += quantity
            else:
                non_land_count += quantity
        return {
            'cards': cards_data,
            'total_cards': land_count + non_land_count,
            'current_lands': land_count,
            'non_land_cards': non_land_count,
            'missing': [line.name for line in reading.missing],
        }

    def get(self, request):
        context = self.get_player_context(request)
        if not context['player']:
            return redirect('login')

        deck_id = (request.GET.get('deck') or '').strip()
        commander_name = request.GET.get('commander', '').strip()
        total_lands = lands_wanted(request.GET.get('lands', LANDS_DEFAULT))

        deck = None
        deck_missing = False
        deck_stats = None
        commander = None
        suggestions = None
        color_pips = {}
        colors = []

        if deck_id:
            try:
                deck = Deck.commanders().filter(id=uuid.UUID(deck_id)).select_related('commander', 'partner_commander').first()
            except ValueError:
                deck = None
            if deck and deck.commander:
                commander = deck.commander
                colors = [c for c in 'WUBRG' if c in (deck.color_identity or '').upper()]
                rows = [(dc.card, dc.quantity) for dc in deck.cards.select_related('card')]
                color_pips = self.color_needs(rows, [deck.commander, deck.partner_commander])
                lands = sum(quantity for card, quantity in rows if is_land_card(card))
                deck_stats = {'current_lands': lands, 'non_land_cards': sum(quantity for _card, quantity in rows) - lands}
                suggestions = self.suggest_lands(colors, color_pips, total_lands)
            else:
                deck, deck_missing = None, True

        elif commander_name:
            commander = find_cards([(commander_name, '')])[0]

            if commander:
                colors = [c for c in 'WUBRG' if c in (commander.color_identity or '').upper()]
                for c in colors:
                    color_pips[c] = 1
                suggestions = self.suggest_lands(colors, color_pips, total_lands)

        context.update({
            'deck': deck,
            'deck_missing': deck_missing,
            'deck_stats': deck_stats,
            'commander': commander,
            'commander_name': commander_name,
            'maybe': typo.links(request, 'commander') if commander_name and not commander else [],
            'colors': colors,
            'color_pips': color_pips,
            'suggestions': suggestions,
            'total_lands': total_lands,
            'decklist_text': '',
            'decklist_analysis': None,
        })

        return render(request, 'decks/mana_base_generator.html', context)

    def post(self, request):
        """Handle decklist paste and analysis"""
        context = self.get_player_context(request)
        if not context['player']:
            return redirect('login')

        decklist_text = request.POST.get('decklist', '').strip()[:MAX_LIST_CHARS]
        total_lands = lands_wanted(request.POST.get('lands_count', LANDS_DEFAULT))

        if not decklist_text:
            context.update({
                'decklist_text': decklist_text,
                'total_lands': total_lands,
            })
            return render(request, 'decks/mana_base_generator.html', context)

        # Parse the decklist
        parsed = self.parse_decklist(decklist_text)

        if not parsed['cards']:
            context.update({
                'decklist_text': decklist_text,
                'total_lands': total_lands,
            })
            return render(request, 'decks/mana_base_generator.html', context)

        # Calculate color pips from cards
        color_pips = self.color_needs([(item['card'], item['quantity']) for item in parsed['cards']])

        # Determine colors with pips
        colors = [c for c, count in color_pips.items() if count > 0]

        # Generate land suggestions
        suggestions = self.suggest_lands(colors, color_pips, total_lands)

        context.update({
            'decklist_text': decklist_text,
            'decklist_analysis': parsed,
            'color_pips': color_pips,
            'colors': colors,
            'suggestions': suggestions,
            'total_lands': total_lands,
            'commander': None,
        })

        return render(request, 'decks/mana_base_generator.html', context)


class CardComparatorView(View):
    """Comparador de Cartas - Comparacao completa com insights"""

    def get_player_context(self, request):
        tab_id = get_tab_id(request)
        player = get_current_player(request)
        return {'player': player, 'tab_id': tab_id}

    def parse_power_toughness(self, value):
        """Parse power/toughness value, handling * and other special values"""
        if not value:
            return None
        try:
            return int(value)
        except ValueError:
            if '*' in str(value):
                return -1  # Variable
            return None

    def count_keywords(self, oracle_text):
        """Count important keywords in oracle text"""
        keywords = {
            'flying': 'Flying',
            'trample': 'Trample',
            'lifelink': 'Lifelink',
            'deathtouch': 'Deathtouch',
            'vigilance': 'Vigilance',
            'haste': 'Haste',
            'first strike': 'First Strike',
            'double strike': 'Double Strike',
            'hexproof': 'Hexproof',
            'indestructible': 'Indestructible',
            'menace': 'Menace',
            'reach': 'Reach',
            'flash': 'Flash',
            'ward': 'Ward',
        }
        found = []
        oracle_lower = (oracle_text or '').lower()
        for kw, display in keywords.items():
            if kw in oracle_lower:
                found.append(display)
        return found

    def analyze_card(self, card):
        """Analyze a single card and return structured data"""
        import re

        oracle = card.oracle_text or ''

        # Count colored pips
        mana_cost = card.mana_cost or ''
        pip_counts = {'W': 0, 'U': 0, 'B': 0, 'R': 0, 'G': 0}
        for color in pip_counts:
            pip_counts[color] = len(re.findall(r'\{' + color + r'\}', mana_cost, re.IGNORECASE))

        # Card advantage indicators
        draws_cards = bool(re.search(r'draw.*card', oracle, re.IGNORECASE))
        has_removal = bool(re.search(r'destroy|exile|return.*to.*hand', oracle, re.IGNORECASE))
        has_ramp = bool(re.search(r'add.*mana|search.*land', oracle, re.IGNORECASE))
        has_protection = bool(re.search(r'hexproof|indestructible|protection from', oracle, re.IGNORECASE))

        return {
            'card': card,
            'cmc': float(card.cmc) if card.cmc else 0,
            'power': self.parse_power_toughness(card.power),
            'toughness': self.parse_power_toughness(card.toughness),
            'keywords': self.count_keywords(oracle),
            'keyword_count': len(self.count_keywords(oracle)),
            'pip_counts': pip_counts,
            'total_pips': sum(pip_counts.values()),
            'colors': [c.strip() for c in (card.colors or '').split(',') if c.strip()],
            'color_count': len([c for c in (card.colors or '').split(',') if c.strip()]),
            'rarity': card.rarity or 'common',
            'type_line': card.type_line or '',
            'is_creature': 'creature' in (card.type_line or '').lower(),
            'is_instant': 'instant' in (card.type_line or '').lower(),
            'is_sorcery': 'sorcery' in (card.type_line or '').lower(),
            'draws_cards': draws_cards,
            'has_removal': has_removal,
            'has_ramp': has_ramp,
            'has_protection': has_protection,
        }

    def generate_insights(self, analyzed_cards):
        """Generate insights comparing the cards"""
        insights = []

        if len(analyzed_cards) < 2:
            return insights

        # CMC comparison
        cmcs = [(a['card'].name, a['cmc']) for a in analyzed_cards]
        min_cmc = min(c[1] for c in cmcs)
        max_cmc = max(c[1] for c in cmcs)
        cheapest = [c[0] for c in cmcs if c[1] == min_cmc]

        if min_cmc != max_cmc:
            insights.append({
                'type': 'efficiency',
                'icon': '&#9889;',
                'title': 'Eficiência de mana',
                'text': f"<strong>{', '.join(cheapest)}</strong>: menor custo, CMC {int(min_cmc)}",
                'winner': cheapest[0]
            })

        # Keyword comparison (for creatures)
        creatures = [a for a in analyzed_cards if a['is_creature']]
        if len(creatures) >= 2:
            most_keywords = max(creatures, key=lambda x: x['keyword_count'])
            if most_keywords['keyword_count'] > 0:
                insights.append({
                    'type': 'abilities',
                    'icon': '&#11088;',
                    'title': 'Habilidades',
                    'text': f"<strong>{most_keywords['card'].name}</strong> tem mais palavras-chave: {', '.join(most_keywords['keywords'][:4])}",
                    'winner': most_keywords['card'].name
                })

            # Power comparison
            powers = [(c['card'].name, c['power']) for c in creatures if c['power'] is not None and c['power'] >= 0]
            if powers:
                max_power = max(p[1] for p in powers)
                strongest = [p[0] for p in powers if p[1] == max_power]
                insights.append({
                    'type': 'combat',
                    'icon': '&#9876;',
                    'title': 'Poder de combate',
                    'text': f"<strong>{', '.join(strongest)}</strong>: maior poder ({max_power})",
                    'winner': strongest[0]
                })

            # Toughness comparison
            toughnesses = [(c['card'].name, c['toughness']) for c in creatures if c['toughness'] is not None and c['toughness'] >= 0]
            if toughnesses:
                max_tough = max(t[1] for t in toughnesses)
                toughest = [t[0] for t in toughnesses if t[1] == max_tough]
                insights.append({
                    'type': 'defense',
                    'icon': '&#128737;',
                    'title': 'Resistência',
                    'text': f"<strong>{', '.join(toughest)}</strong>: maior resistência ({max_tough})",
                    'winner': toughest[0]
                })

        # Card advantage
        card_draw = [a for a in analyzed_cards if a['draws_cards']]
        if card_draw:
            names = [a['card'].name for a in card_draw]
            insights.append({
                'type': 'advantage',
                'icon': '&#128214;',
                'title': 'Vantagem de cartas',
                'text': f"<strong>{', '.join(names)}</strong>: compra cartas",
                'winner': names[0]
            })

        # Removal
        removal = [a for a in analyzed_cards if a['has_removal']]
        if removal:
            names = [a['card'].name for a in removal]
            insights.append({
                'type': 'removal',
                'icon': '&#128165;',
                'title': 'Remoção',
                'text': f"<strong>{', '.join(names)}</strong>: remove ameaças",
                'winner': names[0]
            })

        # Mana efficiency (pip count vs cmc)
        pip_efficiency = []
        for a in analyzed_cards:
            if a['cmc'] > 0:
                eff = a['total_pips'] / a['cmc']
                pip_efficiency.append((a['card'].name, eff, a['total_pips']))

        if pip_efficiency:
            easiest = min(pip_efficiency, key=lambda x: x[1])
            if easiest[2] > 0:
                insights.append({
                    'type': 'casting',
                    'icon': '&#127775;',
                    'title': 'Facilidade de conjuração',
                    'text': f"<strong>{easiest[0]}</strong> é a mais fácil de conjurar ({easiest[2]} símbolo{'s' if easiest[2] != 1 else ''} colorido{'s' if easiest[2] != 1 else ''})",
                    'winner': easiest[0]
                })

        return insights

    def get(self, request):
        from django.db.models import Q

        context = self.get_player_context(request)

        card_names = request.GET.getlist('card')
        cards = []
        analyzed_cards = []
        missing = []

        for name in card_names[:4]:
            if name.strip():
                card = Card.objects.filter(
                    Q(name__iexact=name.strip()) | Q(name__istartswith=name.strip() + ' //')
                ).first() or find_cards([(name, '')])[0]       # ou o nome em português
                if card:
                    cards.append(card)
                    analyzed_cards.append(self.analyze_card(card))
                else:
                    missing.append({'typed': name.strip(), 'maybe': typo.links(request, 'card', name)})

        # Generate comparison table data
        comparison_table = []
        if len(analyzed_cards) >= 2:
            # CMC row
            cmcs = [a['cmc'] for a in analyzed_cards]
            min_cmc = min(cmcs)
            comparison_table.append({
                'label': 'Custo de mana (CMC)',
                'values': [{'value': int(c) if c == int(c) else c, 'best': c == min_cmc} for c in cmcs],
                'best_idx': cmcs.index(min_cmc)
            })

            # Power (if creatures)
            powers = [a['power'] for a in analyzed_cards]
            if any(p is not None and p >= 0 for p in powers):
                display_powers = []
                for p in powers:
                    if p is None:
                        display_powers.append({'value': '-', 'best': False})
                    elif p == -1:
                        display_powers.append({'value': '*', 'best': False})
                    else:
                        display_powers.append({'value': p, 'best': False})
                max_power = max((p for p in powers if p is not None and p >= 0), default=0)
                for i, p in enumerate(powers):
                    if p == max_power and p >= 0:
                        display_powers[i]['best'] = True
                comparison_table.append({
                    'label': 'Poder',
                    'values': display_powers,
                    'best_idx': powers.index(max_power) if max_power in powers else -1
                })

            # Toughness
            toughnesses = [a['toughness'] for a in analyzed_cards]
            if any(t is not None and t >= 0 for t in toughnesses):
                display_toughs = []
                for t in toughnesses:
                    if t is None:
                        display_toughs.append({'value': '-', 'best': False})
                    elif t == -1:
                        display_toughs.append({'value': '*', 'best': False})
                    else:
                        display_toughs.append({'value': t, 'best': False})
                max_tough = max((t for t in toughnesses if t is not None and t >= 0), default=0)
                for i, t in enumerate(toughnesses):
                    if t == max_tough and t >= 0:
                        display_toughs[i]['best'] = True
                comparison_table.append({
                    'label': 'Resistência',
                    'values': display_toughs,
                    'best_idx': toughnesses.index(max_tough) if max_tough in toughnesses else -1
                })

            # Keywords count
            kw_counts = [a['keyword_count'] for a in analyzed_cards]
            if any(k > 0 for k in kw_counts):
                max_kw = max(kw_counts)
                comparison_table.append({
                    'label': 'Palavras-chave',
                    'values': [{'value': k, 'best': k == max_kw and k > 0} for k in kw_counts],
                    'best_idx': kw_counts.index(max_kw)
                })

            # Colored pips
            pips = [a['total_pips'] for a in analyzed_cards]
            min_pips = min(pips)
            comparison_table.append({
                'label': 'Símbolos coloridos',
                'values': [{'value': p, 'best': p == min_pips} for p in pips],
                'best_idx': pips.index(min_pips)
            })

        # Generate insights
        insights = self.generate_insights(analyzed_cards)

        # Determine overall winner (most "wins")
        overall_winner = None
        if insights:
            winner_counts = {}
            for insight in insights:
                w = insight.get('winner')
                if w:
                    winner_counts[w] = winner_counts.get(w, 0) + 1
            if winner_counts:
                overall_winner = max(winner_counts, key=winner_counts.get)

        context.update({
            'cards': cards,
            'analyzed_cards': analyzed_cards,
            'card_names': card_names,
            'missing': missing,
            'comparison_table': comparison_table,
            'insights': insights,
            'overall_winner': overall_winner,
        })

        return render(request, 'decks/card_comparator.html', context)
