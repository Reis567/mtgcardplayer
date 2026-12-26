"""Construtor de deck: escolhe o comandante, sugere, guia a montagem ou entrega a lista pronta.

As sugestoes e a lista pronta vem de cards.deckplan: as cartas mais usadas de
verdade com aquele comandante (ou com a dupla de comandantes), com a heuristica
de estilos de cards.synergy como reserva quando nao ha dado de uso.
"""
import json

from django.db import transaction
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.views import View

from accounts.views import get_current_player, parse_uuid
from cards import commanders, deckbuild, deckfit, deckplan, deckthemes, pairing, synergy
from cards.commander_archetypes import ARCHETYPES, BY_ID, GROUP_NAMES
from cards.deckmana import land_colors
from cards.models import Card
from engine.validators import BASIC_LANDS, validate_commander_deck

from .models import Deck, DeckCard
from .service import card_info, legal_status

BUDGETS = [('', 'Sem limite de preço'), ('20', 'Até US$ 20 por carta'), ('5', 'Até US$ 5 por carta'), ('1', 'Até US$ 1 por carta')]

# Erros que impedem salvar (a contagem errada so marca o deck como incompleto)
BLOCKING_ERRORS = {'COMMANDER_NOT_FOUND', 'COLOR_IDENTITY_VIOLATION', 'SINGLETON_VIOLATION', 'CARD_NOT_FOUND', 'CARDS_NOT_FOUND'}


def find_commander(value):
    """Comandante do indice pelo id de qualquer impressao ou pelo nome."""
    value = str(value or '').strip()
    if not value:
        return None
    index = commanders.get_index()
    name = value
    if value.isdigit():
        entry = index['by_id'].get(int(value))
        if entry:
            return entry
        name = Card.objects.filter(id=int(value)).values_list('name', flat=True).first() or ''
    for key in (name.lower(), name.split(' // ')[0].lower()):
        entry = index['by_name'].get(key)
        if entry:
            return entry
    return None


def find_partner(entry, value):
    """Segundo comandante (entrada do indice) se ele pode dividir o comando com `entry`; senao None."""
    other = find_commander(value)
    if other is None or other['id'] == entry['id']:
        return None
    rows = {row['id']: row for row in Card.objects.filter(id__in=[entry['id'], other['id']]).values(*pairing.FIELDS)}
    if len(rows) < 2 or not pairing.can_pair(rows[entry['id']], rows[other['id']]):
        return None
    return other


def _ids(value, limit=200):
    """"12,34x5" -> [(12, 1), (34, 5)]: ids de carta com quantidade, mandados pelo navegador."""
    found = []
    for part in str(value or '').split(',')[:limit]:
        card_id, _, amount = part.partition('x')
        if card_id.isdigit() and (not amount or amount.isdigit()):
            found.append((int(card_id), max(1, min(int(amount or 1), 99))))
    return found


def _wishes(params):
    """O que o jogador respondeu antes de montar: nivel da mesa, o que evitar, cartas proibidas e quanto gastar."""
    level = params.get('level') or ''
    try:
        total = float(params.get('total') or '')
    except ValueError:
        total = None
    avoid = params.get('avoid')
    return {
        'level': int(level) if level.isdigit() and int(level) in deckfit.LEVEL_BY_ID else 0,
        'ban': [card_id for card_id, _ in _ids(params.get('ban'))],
        'avoid': None if avoid is None else [kind for kind in avoid.split(',') if kind in deckfit.AVOID_BIT],
        'total': total if total and 10 <= total <= 100000 else None,
    }


def _options(params):
    """Tema, orcamento e Game Changers pedidos pelo navegador."""
    themes = [t for t in (params.get('themes') or '').split(',') if t in BY_ID]
    try:
        budget = float(params.get('budget') or '')
    except ValueError:
        budget = None
    return themes, budget if budget and budget > 0 else None, params.get('gc') != '0'


def make_scorer(commander, params):
    """Scorer pronto, ou None enquanto o indice de sinergia ainda esta sendo montado."""
    index = synergy.get_index()
    if index is None:
        return None
    themes, budget, allow_gc = _options(params)
    if 'themes' not in params:
        themes = [t['id'] for t in synergy.commander_themes(commander) if t['on']]
    return synergy.Scorer(index, commander, themes, budget, allow_gc)


def make_plan(entry, partner, params, wait=0.0):
    """Plano do construtor (cards.deckplan), ou None enquanto o indice de sinergia e montado."""
    index = synergy.get_index()
    if index is None:
        return None
    themes, budget, allow_gc = _options(params)
    return deckplan.Plan(index, entry, partner, themes if 'themes' in params else None, budget, allow_gc,
                         theme=(params.get('theme') or '').strip().lower(), wait=wait, **_wishes(params))


def _have_ids(params):
    """Ids das cartas que ja estao no deck, mandados pelo navegador."""
    ids = []
    for part in (params.get('have') or '').split(',')[:200]:
        if part.isdigit():
            ids.append(int(part))
    return ids


def pairing_payload(card, wait=0.0):
    """Com quem o comandante divide o comando, para o seletor do segundo comandante."""
    try:
        found = pairing.partners_for(card, wait=wait, limit=18)
    except Exception:  # noqa: BLE001 - sem o seletor o construtor segue funcionando
        import logging
        logging.getLogger(__name__).exception('Falha ao listar os parceiros de %s', getattr(card, 'id', card))
        return None
    if not found:
        return None
    found['credit'] = usage_credit() if found['source'] == 'usage' else None
    return found


def usage_credit():
    from cards import usage
    return usage.credit()


def commander_payload(entry):
    return {
        'id': entry['id'], 'name': entry['name'], 'img': entry['image'] or '',
        'mc': entry['mana_cost'], 'cmc': entry['cmc'], 'tl': entry['type_line'],
        'identity': entry['identity'], 'colorName': entry['color_name'],
    }


def basics_for(entry, partner=None):
    """Terrenos basicos da identidade do comandante (ou da dupla): [{id, name, label, color, img, ...}]."""
    colors = deckplan.merge_entries(entry, partner)['identity']
    names = [(synergy.BASIC_BY_COLOR[c], c) for c in colors] or [('Wastes', '')]
    result = []
    for name, color in names:
        row = Card.objects.filter(name=name, type_line__startswith='Basic').order_by(
            'digital', 'is_variant', '-released_at', 'id').values('id', 'image_normal', 'type_line').first()
        if not row:
            continue
        result.append({
            'id': row['id'], 'name': name, 'label': synergy.BASIC_LABELS[name], 'color': color,
            'img': row['image_normal'] or '', 'mc': '', 'cmc': 0, 'tl': row['type_line'], 'g': 'land',
            'roles': ['land'], 'syn': 0, 'why': [], 'price': None, 'rank': None, 'gc': False, 'basic': True,
        })
    return result


# --------------------------------------------------- cores dos terrenos (resumo do deck)

def add_land_sources(cards, identity):
    """Poe em cada terreno da lista o campo `src`: as cores do deck que ele fornece."""
    lands = [card for card in cards if card.get('g') == 'land']
    if not lands:
        return cards
    rows = {row['id']: row for row in Card.objects.filter(id__in=[card['id'] for card in lands]).values(
        'id', 'type_line', 'oracle_text', 'back_face_oracle_text')}
    for card in lands:
        row = rows.get(card['id'])
        card['src'] = land_colors(row['type_line'], row['oracle_text'], identity, row['back_face_oracle_text']) if row else ''
    return cards


def reference_payload(plan):
    """Como e o deck medio do comandante na fonte de uso (para o resumo comparar), ou None."""
    data = plan.data if plan and plan.source == 'usage' else None
    types = (data or {}).get('types') or {}
    if not types.get('land'):
        return None
    curve = [0] * 8
    weight = 0
    for cost, amount in ((data or {}).get('curve') or {}).items():
        try:
            curve[min(int(cost), 7)] += int(amount)
            weight += int(cost) * int(amount)
        except (TypeError, ValueError):
            continue
    return {
        'name': plan.short, 'decks': plan.shown_decks, 'lands': types.get('land'), 'basics': types.get('basic'),
        'creatures': types.get('creature'), 'curve': curve if any(curve) else None,
        'avg': round(weight / sum(curve), 2) if any(curve) else None,
    }


def floors_payload(plan):
    """Minimo de cartas por funcao que a lista pronta deste comandante respeita.

    E o piso do motor: com decks o bastante do proprio comandante ele acompanha o que
    esses decks jogam (goblins quase nao levam limpeza de mesa), senao e o piso padrao.
    """
    floors = dict(deckplan.ROLE_FLOORS)
    if not plan.data:
        return floors
    try:
        lands = (plan.data.get('types') or {}).get('land') or deckplan.LANDS_DEFAULT
        low, high = deckplan.lands_range(plan)
        spells = [deckplan._item(plan, *hit) for hit in plan.pool() if not hit[0][synergy.R_FLAGS] & synergy.F_LAND]
        floors.update(deckplan.role_floors(plan, spells, plan.size - max(low, min(lands, high))))
    except Exception:  # noqa: BLE001 - sem isso o resumo so compara com o piso padrao
        import logging
        logging.getLogger(__name__).exception('Falha ao calcular as cotas de %s', plan.short)
    return floors


def _folder(player, folder_id):
    """(pasta, [cartas]) pelo contrato da frente de pastas, ou (None, []) quando nao ha pasta ou o app nao existe."""
    if not folder_id:
        return None, []
    try:
        from pastas import service
    except ImportError:
        return None, []
    folder = service.find(player, folder_id)
    return (folder, list(service.cards_in(folder)[:300])) if folder else (None, [])


def folder_payload(player, folder_id, merged, leading=(), scorer=None, plan=None):
    """Cartas da pasta que cabem no deck, para comecar por elas: {id, name, cards, outside, banned}, ou None."""
    folder, rows = _folder(player, folder_id)
    if folder is None:
        return None
    identity = set(merged['identity'])
    status = legal_status(rows)
    fits, outside, banned = [], 0, 0
    leaders = {name.split(' // ')[0].lower() for name in leading}
    for card in rows:
        if card.name.split(' // ')[0].lower() in leaders:
            continue
        if set(c for c in (card.color_identity or '') if c in 'WUBRG') - identity:
            outside += 1
        elif status.get(card.id) in ('banned', 'not_legal'):
            banned += 1
        else:
            fits.append((card, 1))
    return {'id': str(folder.id), 'name': folder.name, 'cards': add_land_sources(card_payloads(fits, scorer, plan), merged['identity']),
            'outside': outside, 'banned': banned}


def folder_leaders(player, folder_id):
    """Sem comandante escolhido: os da propria pasta que podem comandar."""
    folder, rows = _folder(player, folder_id)
    if folder is None:
        return {}
    by_name = commanders.get_index()['by_name']
    found = [by_name[card.name.lower()] for card in rows if card.name.lower() in by_name]
    return {'folder': folder, 'folder_total': len(rows), 'folder_leaders': [e for e in found if e['kind'] != 'background'][:12]}


def usage_payload(plan):
    """De onde vem as sugestoes (plan.summary), o deck medio do comandante e as cotas por funcao."""
    summary = plan.summary()
    summary['reference'] = reference_payload(plan)
    summary['floors'] = floors_payload(plan)
    return summary


def _fallback_payload(card):
    """Carta fora do indice de sinergia (banida, por exemplo): so o basico para listar."""
    type_line = (card.type_line or '').split(' // ')[0]
    lowered = type_line.lower()
    group = next((g for g in ('land', 'creature', 'planeswalker', 'instant', 'sorcery', 'artifact', 'enchantment')
                  if g in lowered), 'other')
    return {
        'id': card.id, 'name': card.name, 'img': card.image_normal or '', 'mc': card.mana_cost or '',
        'cmc': int(card.cmc or 0), 'tl': type_line, 'g': group, 'roles': ['land'] if group == 'land' else [],
        'syn': 0, 'why': [], 'price': card.price_usd, 'rank': card.edhrec_rank, 'gc': card.game_changer,
        'basic': 'basic' in lowered,
    }


def deck_payload(deck, scorer, plan=None):
    """Cartas de um deck salvo, no formato que o construtor usa."""
    return card_payloads([(row.card, row.quantity) for row in deck.cards.select_related('card')], scorer, plan)


def card_payloads(rows, scorer, plan=None):
    """[(Card, quantidade)] no formato que o construtor usa, com a impressao que o jogador escolheu.

    Com o plano, cada carta leva tambem o numero de uso com o comandante ("71% dos decks").
    """
    records = synergy.lookup(scorer.index, [card.name for card, _ in rows]) if scorer else {}
    used = {}
    if plan is not None:
        for record, use, gain, decks, tag in plan.pool():
            used[record[synergy.R_ID]] = (record, use, gain, decks, tag)
    cards = []
    for card, quantity in rows:
        record = records.get(card.name.lower()) or records.get(card.name.split(' // ')[0].lower())
        hit = used.get(record[synergy.R_ID]) if record else None
        if hit:
            payload = deckplan.present(plan, [deckplan._item(plan, *hit)])
            payload = payload[0] if payload else None
        else:
            payload = None
        if payload is None and record:
            strength, why = scorer.synergy(record)
            payload = synergy.card_payload(record, {
                'image_normal': card.image_normal, 'mana_cost': card.mana_cost, 'type_line': card.type_line,
            }, strength, why)
        if payload is None:
            payload = _fallback_payload(card)
        # mantem a impressao que o jogador ja tinha
        payload.update(id=card.id, img=card.image_normal or payload.get('img') or '')
        payload['qty'] = quantity
        cards.append(payload)
    return cards


class DeckBuilderView(View):
    """Pagina do construtor.

    ?commander=<id ou nome> abre direto no comandante, ?partner=<id ou nome> ja com o
    segundo comandante, ?theme=<tema da fonte de uso> ja com o tema, ?deck=<id> edita um deck.
    """

    def get(self, request):
        player = get_current_player(request)
        if not player:
            return redirect('login')
        if not commanders.ready():
            return render(request, 'cards/preparando.html', {'active_page': 'builder', 'player': player})

        context = {'player': player, 'budgets': BUDGETS}
        deck = None
        deck_id = parse_uuid(request.GET.get('deck'))
        if deck_id:
            deck = Deck.commanders().filter(id=deck_id, owner=player, is_archived=False).select_related(
                'commander', 'partner_commander').first()
            if deck is None:
                context['error'] = 'Esse deck não existe ou não é seu.'

        wanted = deck.commander_id if deck else request.GET.get('commander', '')
        entry = find_commander(wanted)
        if wanted and entry is None and 'error' not in context:
            context['error'] = 'Não achei esse comandante. Procure pelo nome abaixo.'
            deck = None

        partner = None
        wanted_partner = (deck.partner_commander_id or '') if deck else request.GET.get('partner', '')
        if entry is not None and wanted_partner:
            partner = find_partner(entry, wanted_partner)
            if partner is None:
                if deck:
                    context['error'] = 'O segundo comandante deste deck não pode ser aberto no construtor.'
                    deck, entry = None, None
                else:
                    context['error'] = 'Esses dois não podem comandar juntos. Escolha o segundo comandante abaixo.'
            elif entry['kind'] == 'background' and not deck:
                entry, partner = partner, entry  # o Background e sempre o segundo

        if entry is None:
            index = commanders.get_index()
            popular = sorted((e for e in index['entries'] if e['position'] and e['image']),
                             key=lambda e: e['position'])[:12]
            context['popular'] = popular
            context.update(folder_leaders(player, request.GET.get('pasta')))
            return render(request, 'decks/deck_builder.html', context)

        merged = deckplan.merge_entries(entry, partner)
        themes = synergy.commander_themes(merged)
        scorer = make_scorer(merged, {})
        commander_card = Card.objects.filter(id=entry['id']).first()
        theme = (request.GET.get('theme') or '').strip().lower()
        # O que ja esta guardado sai na hora; o que falta e pedido a fonte em segundo plano
        plan = make_plan(entry, partner, {'theme': theme}, wait=0.0)
        folder = None if deck else folder_payload(player, request.GET.get('pasta'), merged,
                                                  [e['name'] for e in (entry, partner) if e], scorer, plan)
        config = {
            'commander': commander_payload(entry),
            'partner': commander_payload(partner) if partner else None,
            'size': 98 if partner else 99,
            'identity': merged['identity'],
            'colorName': merged['color_name'],
            'pairing': pairing_payload(commander_card) if commander_card and not deck else None,
            'usage': usage_payload(plan) if plan else None,
            'theme': plan.theme if plan else '',
            'themes': themes,
            'allThemes': [{'id': a['id'], 'name': a['name'], 'icon': a['icon'], 'desc': a['desc'],
                           'group': GROUP_NAMES.get(a['group'], '')} for a in ARCHETYPES],
            'categories': synergy.CATEGORIES,
            'floors': deckplan.ROLE_FLOORS,
            'levels': [{key: level[key] for key in ('id', 'name', 'desc', 'gc')} for level in deckfit.LEVELS],
            'levelAvoid': deckplan.LEVEL_AVOID,
            'avoid': [{'id': row[0], 'name': row[1], 'icon': row[2], 'desc': row[3]} for row in deckfit.AVOID],
            'folder': folder,
            'typeGroups': synergy.TYPE_GROUPS,
            'basics': basics_for(entry, partner),
            'nonbasicLands': synergy.NONBASIC_LANDS.get(len(merged['identity']), 16),
            'deck': None,
            'urls': {
                'suggest': '/decks/builder/api/suggest/', 'auto': '/decks/builder/api/auto/',
                'search': '/decks/builder/api/search/', 'save': '/decks/builder/api/save/',
                'partners': '/decks/builder/api/partners/', 'plans': '/decks/builder/api/plans/',
                'check': '/decks/builder/api/check/', 'swap': '/decks/builder/api/swap/',
            },
        }
        if deck:
            config['deck'] = {'id': str(deck.id), 'name': deck.name, 'cards': add_land_sources(
                deck_payload(deck, scorer, plan), merged['identity'])}

        context.update({
            'commander': entry,
            'commander_card': commander_card,
            'partner': partner,
            'partner_card': Card.objects.filter(id=partner['id']).first() if partner else None,
            'merged': merged,
            'deck_size': config['size'],
            'themes': themes,
            'editing': deck,
            'config': config,
        })
        return render(request, 'decks/deck_builder.html', context)


class BuilderApiView(View):
    """Base das respostas JSON: resolve o comandante (e o segundo) e o plano de sugestoes."""

    wait = deckplan.WAIT_COMMANDER

    def prepare_plan(self, request):
        """((comandante, segundo, indice), None) ou (None, resposta pronta), sem montar o plano de uso."""
        entry = find_commander(request.GET.get('commander'))
        if entry is None:
            return None, JsonResponse({'error': 'Comandante não encontrado.'}, status=404)
        partner = find_partner(entry, request.GET.get('partner')) if request.GET.get('partner') else None
        index = synergy.get_index()
        if index is None:
            return None, JsonResponse({'building': True})
        return (entry, partner, index), None

    def prepare(self, request):
        """(plano, None) ou (None, resposta pronta)."""
        entry = find_commander(request.GET.get('commander'))
        if entry is None:
            return None, JsonResponse({'error': 'Comandante não encontrado.'}, status=404)
        partner = None
        if request.GET.get('partner'):
            partner = find_partner(entry, request.GET.get('partner'))
            if partner is None:
                return None, JsonResponse({'error': 'Esses dois não podem comandar juntos.'}, status=400)
        plan = make_plan(entry, partner, request.GET, wait=self.wait)
        if plan is None:
            return None, JsonResponse({'building': True})
        return plan, None


class BuilderSuggestView(BuilderApiView):
    def get(self, request):
        plan, early = self.prepare(request)
        if early:
            return early
        sections = deckplan.suggestions(plan, _have_ids(request.GET))
        for section in sections:
            add_land_sources(section['cards'], plan.merged['identity'])
        return JsonResponse({'sections': sections, 'themes': list(plan.scorer.weights), 'usage': usage_payload(plan)})


class BuilderAutoView(BuilderApiView):
    def get(self, request):
        plan, early = self.prepare(request)
        if early:
            return early
        part = request.GET.get('part', '')
        built = deckbuild.build(plan, keep=_ids(request.GET.get('keep')), fresh=[card_id for card_id, _ in _ids(request.GET.get('fresh'))],
                                part=part if part in synergy.CATEGORY_BY_ID else '')
        cards = add_land_sources(deckplan.present(plan, built.all), plan.merged['identity'])
        return JsonResponse({'cards': cards, 'usage': usage_payload(plan), 'check': deckbuild.report(built)})


class BuilderCheckView(BuilderApiView):
    """Raio-X da lista que esta na tela: cores, formas de vencer, combos, cartas sem apoio e nivel."""
    wait = 0.0

    def get(self, request):
        plan, early = self.prepare(request)
        if early:
            return early
        return JsonResponse({'check': deckbuild.checkup(plan, _ids(request.GET.get('have')))})


class BuilderSwapView(BuilderApiView):
    """Alternativas para uma carta da lista: mesma funcao, custo perto e que combinem com o resto."""
    wait = 0.0

    def get(self, request):
        plan, early = self.prepare(request)
        if early:
            return early
        card_id = request.GET.get('card', '')
        if not card_id.isdigit():
            return JsonResponse({'error': 'Carta não encontrada.'}, status=400)
        found = deckbuild.alternatives(plan, int(card_id), [item for item, _ in _ids(request.GET.get('have'))])
        return JsonResponse({'cards': add_land_sources(deckplan.present(plan, found), plan.merged['identity'])})


class BuilderPlansView(BuilderApiView):
    """Os planos que o comandante apoia, com cartas de exemplo. A tela pergunta de novo enquanto `pending`."""
    wait = 1.2

    def get(self, request):
        plan, early = self.prepare_plan(request)
        if early:
            return early
        entry, partner, index = plan
        merged = deckplan.merge_entries(entry, partner)
        names = [entry['name']] + ([partner['name']] if partner else [])
        found, pending, source = deckthemes.plans(merged, index, names, wait=self.wait)
        images = dict(Card.objects.filter(id__in=[row[0][synergy.R_ID] for item in found for row in item['sample']]).values_list(
            'id', 'image_normal'))
        plans = [{
            'slug': item['slug'], 'name': item['name'], 'icon': item['icon'], 'decks': item['decks'],
            'share': round(item['share'] * 100) if item['share'] else None,
            'sample': [{'id': row[0][synergy.R_ID], 'name': row[0][synergy.R_NAME], 'img': images.get(row[0][synergy.R_ID]) or '',
                        'use': round(row[1] * 100)} for row in item['sample']],
        } for item in found]
        return JsonResponse({'plans': plans, 'pending': pending, 'source': source})


class BuilderSearchView(BuilderApiView):
    wait = 0.0

    def get(self, request):
        plan, early = self.prepare(request)
        if early:
            return early
        query = request.GET.get('q', '').strip()
        if len(query) < 2:
            return JsonResponse({'results': []})
        return JsonResponse({'results': add_land_sources(deckplan.search(plan, query), plan.merged['identity'])})


class BuilderPartnersView(View):
    """Com quem o comandante divide o comando, esperando um pouco pela fonte de uso."""

    def get(self, request):
        entry = find_commander(request.GET.get('commander'))
        card = Card.objects.filter(id=entry['id']).first() if entry else None
        if card is None:
            return JsonResponse({'error': 'Comandante não encontrado.'}, status=404)
        return JsonResponse({'pairing': pairing_payload(card, wait=2.5)})


class BuilderSaveView(View):
    """Grava a lista como um deck do jogador (novo ou, com `deck`, por cima de um dele)."""

    def post(self, request):
        player = get_current_player(request)
        if not player:
            return JsonResponse({'error': 'Escolha um perfil para continuar.'}, status=401)
        try:
            data = json.loads(request.body or b'{}')
        except ValueError:
            return JsonResponse({'error': 'Pedido inválido.'}, status=400)

        entry = find_commander(data.get('commander'))
        if entry is None:
            return JsonResponse({'error': 'Comandante não encontrado.'}, status=400)
        commander = Card.objects.filter(id=entry['id']).first()
        if commander is None:
            return JsonResponse({'error': 'Comandante não encontrado.'}, status=400)
        partner = None
        if data.get('partner'):
            partner_entry = find_partner(entry, data.get('partner'))
            partner = Card.objects.filter(id=partner_entry['id']).first() if partner_entry else None
            if partner is None:
                return JsonResponse({'error': 'Esses dois não podem comandar juntos.'}, status=400)
            entry = deckplan.merge_entries(entry, partner_entry)

        quantities = {}
        for item in (data.get('cards') or [])[:400]:
            try:
                card_id, quantity = int(item.get('id')), int(item.get('qty', 1))
            except (TypeError, ValueError, AttributeError):
                return JsonResponse({'error': 'Lista de cartas inválida.'}, status=400)
            if quantity > 0:
                quantities[card_id] = min(quantities.get(card_id, 0) + quantity, 99)
        if not quantities:
            return JsonResponse({'error': 'A lista está vazia. Adicione pelo menos uma carta.'}, status=400)

        cards = {card.id: card for card in Card.objects.filter(id__in=quantities)}
        if len(cards) != len(quantities):
            return JsonResponse({'error': 'Alguma carta da lista não existe mais no catálogo. Recarregue a página.'}, status=400)

        identity = set(entry['identity'])
        outside = [card.name for card in cards.values()
                   if set(c for c in (card.color_identity or '') if c in 'WUBRG') - identity]
        if outside:
            return JsonResponse({'error': 'Fora da identidade de cor do comandante: %s.' % ', '.join(sorted(outside)[:6])}, status=400)

        by_name = {card.name.lower(): card for card in cards.values()}
        by_name[commander.name.lower()] = commander
        if partner is not None:
            by_name[partner.name.lower()] = partner
        # Carta banida entra na lista, mas o deck nao fica pronto para jogar ate ela sair
        status = legal_status(by_name.values())

        def card_lookup(name):
            card = by_name.get(name.lower())
            return card_info(card, status.get(card.id, '')) if card else None

        parsed = [(quantity, cards[card_id].name) for card_id, quantity in quantities.items()]
        result = validate_commander_deck(parsed, commander.name, card_lookup,
                                         partner_name=partner.name if partner else None)
        # O indice de comandantes ja garante que ele pode comandar (veiculos lendarios, por exemplo)
        errors = [e for e in result.errors if e.code not in ('INVALID_COMMANDER', 'INVALID_PARTNER_COMMANDER')]
        blocking = [e.message for e in errors if e.code in BLOCKING_ERRORS]
        if blocking:
            return JsonResponse({'error': ' '.join(blocking[:4])}, status=400)

        default_name = commander.name.split(' // ')[0]
        if partner is not None:
            default_name = '%s + %s' % (default_name.split(',')[0], partner.name.split(' // ')[0].split(',')[0])
        name = (str(data.get('name') or '').strip() or default_name)[:100]
        ordered = sorted(parsed, key=lambda item: (item[1] in BASIC_LANDS, item[1]))
        raw_decklist = '\n'.join('%d %s' % (quantity, card_name) for quantity, card_name in ordered)
        is_valid = not errors

        with transaction.atomic():
            deck = None
            deck_id = parse_uuid(data.get('deck'))
            if deck_id:
                deck = Deck.commanders().filter(id=deck_id, owner=player, is_archived=False).first()
                if deck is None:
                    return JsonResponse({'error': 'Esse deck não existe ou não é seu.'}, status=404)
                if deck.commander_id != commander.id and deck.commander.name != commander.name:
                    return JsonResponse({'error': 'O comandante do deck não pode ser trocado aqui.'}, status=400)
                old_partner = deck.partner_commander.name if deck.partner_commander_id else None
                if old_partner != (partner.name if partner else None):
                    return JsonResponse({'error': 'O segundo comandante do deck não pode ser trocado aqui.'}, status=400)
                from .versions import keep_before
                keep_before(deck)
                deck.name = name
                deck.color_identity = result.color_identity
                deck.raw_decklist = raw_decklist
                deck.is_valid = is_valid
                deck.validation_errors = [e.message for e in errors]
                deck.save()
                deck.cards.all().delete()
            else:
                deck = Deck.objects.create(
                    owner=player, name=name, commander=commander, partner_commander=partner,
                    color_identity=result.color_identity,
                    raw_decklist=raw_decklist, is_valid=is_valid,
                    validation_errors=[e.message for e in errors],
                )
            DeckCard.objects.bulk_create([
                DeckCard(deck=deck, card_id=card_id, quantity=quantity) for card_id, quantity in quantities.items()
            ])

        return JsonResponse({'url': '/decks/%s/' % deck.id, 'valid': is_valid, 'count': result.card_count})

