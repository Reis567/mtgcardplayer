"""OFICINA: Decks > Medico > Melhorar o deck. Propoe mudancas, manda testar no Laboratorio e leva a lista escolhida."""
import logging

from django.db.models import Count
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views import View

from accounts.views import get_current_player
from cards.models import Card
from decks.models import Deck
from decks.service import DeckError, store_deck
from decks.versions import main_part
from decks.views import json_body, need_player
from laboratorio import forma, jobs, report
from laboratorio import service as lab
from laboratorio.evidence import history, tried_swaps
from laboratorio.lists import snapshot, usable_decks
from laboratorio.models import Experiment

from . import oficina, rodadas, service
from .lista import Lista
from .models import Trava, locked_keys
from .views import SMALL, as_uuid, deck_combos, is_commander, lab_facts, lab_view

logger = logging.getLogger(__name__)

PRICES = (0, 2, 5, 10, 25)
STEPS = (5, 8, 12)
FOES = 3
EVOLVE = ((120, 'Rápida'), (240, 'Média'), (480, 'Completa'))


def group_choices(player, deck):
    """[deck do grupo], os mais jogados primeiro. Os FOES primeiros vem marcados."""
    from game.models import GamePlayer
    decks = [row for row in usable_decks().order_by('name') if row.pk != deck.pk]
    played = dict(GamePlayer.objects.filter(deck__in=[row.pk for row in decks]).values_list('deck').annotate(total=Count('id')))
    decks.sort(key=lambda row: (row.owner_id == player.id, -played.get(row.pk, 0)))
    return decks[:24]


class WorkshopView(View):
    """A pagina. Tudo por endereco (?foco=&teto=&ordem=&meta=1&grupo=...): da para voltar e mandar o link."""

    def get(self, request, deck_id):
        player = get_current_player(request)
        if not player:
            return redirect('login')
        deck = Deck.visible().select_related('owner', 'commander', 'partner_commander').filter(id=deck_id).first()
        if deck is None or not is_commander(deck):
            return redirect(reverse('medico') + '?sumiu=1')
        lista, mine = Lista(deck), deck.owner_id == player.id
        small = lista.count < 40
        asked = request.GET
        focus = asked.get('foco') if asked.get('foco') in oficina.FOCUS_LABELS else ''
        budget = next((value for value in PRICES if str(value) == asked.get('teto')), 0)
        order, meta = 'preco' if asked.get('ordem') == 'preco' else 'ajuda', asked.get('meta') == '1'
        group = group_choices(player, deck)
        wanted = {key for key in map(as_uuid, asked.getlist('grupo')) if key}
        if not wanted & {row.pk for row in group}:
            wanted = {row.pk for row in group[:FOES]}
        for row in group:
            row.is_picked = row.pk in wanted
        form, rows, uses, lab_facts_now = forma.read(deck), [], {}, {}
        if not small:
            lab_facts_now = lab_facts(deck)
            if meta:
                uses = oficina.read_group([row for row in group if row.is_picked])
            stuck = [row['name'] for row in form['stuck']]
            proposals = oficina.Oficina(lista, deck_combos(deck)[2], lab_facts_now, focus, uses, budget, stuck, tried_swaps(deck), rodadas.settled(deck), past=history(deck),
                                        hint=form['reasons'][0]['id'] if form['enough'] and form['reasons'] else '').write()
            if order == 'preco':
                proposals.sort(key=lambda row: (row.bet, -row.value))
            rows = [row.row(number) for number, row in enumerate(proposals, 1)]
        in_deck = {str(item.card.id): item for item in lista.items}
        swap_for = {row['out']['id']: row['number'] for row in rows}
        for row in form['stuck']:
            row['swap'] = swap_for.get(row['pk'])
        images = {item.card.id: item.card.image_small or '' for item in lista.items}
        for row in form['carry'] + form['stuck']:
            row['image'] = images.get(row['pk'], '')
        locks = locked_keys(deck)
        priced = [row['price_value'] for row in rows if row['price_value'] is not None]
        family = rodadas.family(deck)
        return render(request, 'medico/oficina.html', {
            'family': family, 'family_picked': sum(row['picked'] for row in family), 'fresh': asked.get('nova') == '1' and bool(family),
            'player': player, 'deck': deck, 'lista': lista, 'leaders': lista.leaders, 'mine': mine, 'small': small, 'pending': lista.pending,
            'rows': rows, 'sure': sum(row['level'] != 'aposta' for row in rows), 'bets': sum(row['level'] == 'aposta' for row in rows), 'form': form, 'lab': lab_view(lab_facts_now, {item.name: item for item in lista.items}),
            'focus': focus, 'focuses': list(oficina.FOCUS_LABELS.items()), 'budget': budget, 'budgets': [(value, 'Até US$ %d por carta' % value if value else 'Qualquer preço') for value in PRICES],
            'order': order, 'meta': meta, 'group': group, 'uses': [oficina.KINDS[kind] for kind in uses], 'total': sum(priced),
            'usable': usable_decks().filter(pk=deck.pk).exists(), 'worker_alive': jobs.worker_alive(),
            'locked': sorted(((item.key, item.short) for item in lista.items if item.key in locks), key=lambda row: row[1]),
            'free': sorted(((item.key, item.short) for item in in_deck.values() if item.key not in locks and not item.land), key=lambda row: row[1]),
            'tables': lab.TABLES, 'blocks': lab.BLOCKS['swap'], 'quick': (lab.QUICK,) + lab.BLOCKS['swap'][:2], 'evolve': EVOLVE, 'paths': [(name, about) for _, name, about in oficina.PATHS],
            'tests': Experiment.objects.filter(deck=deck, kind__in=('versions', 'swap', 'combo')).select_related('owner').defer('lists')[:6],
            'client': {'apply': reverse('medico_trocar', args=[deck.id]), 'copy': reverse('medico_oficina_copiar', args=[deck.id]),
                       'test': reverse('medico_oficina_testar', args=[deck.id]), 'lock': reverse('medico_oficina_travar', args=[deck.id]),
                       'page': reverse('medico_oficina', args=[deck.id]), 'doctor': reverse('medico_deck', args=[deck.id]), 'ready': reverse('medico_pronto', args=[deck.id]),
                       'pending': lista.pending, 'count': lista.count, 'rows': rows, 'steps': STEPS, 'pace': report.pace(), 'fallback': report.PACE,
                       'tables': lab.TABLES, 'blocks': lab.BLOCKS['swap'], 'screens': lab.SCREENS, 'maxOut': lab.MAX_OUT, 'maxIn': lab.MAX_IN}})


def owned(request, deck_id):
    """(jogador, deck, resposta de recusa)."""
    player, denied = need_player(request)
    if denied:
        return None, None, denied
    deck = get_object_or_404(Deck.visible().select_related('commander', 'partner_commander'), id=deck_id)
    if deck.owner_id != player.id:
        return player, deck, JsonResponse({'error': 'Só o dono pode mexer neste deck.'}, status=403)
    if not is_commander(deck):
        return player, deck, JsonResponse({'error': 'O médico só atende decks de Commander.'}, status=400)
    return player, deck, None


def changes_of(data):
    """[(sai, entra)] de {changes: [[sai, entra], ...]}. ValueError quando vem torto."""
    rows = data['changes']
    if not isinstance(rows, list) or not 1 <= len(rows) <= oficina.MOST:
        raise ValueError
    out = [(int(out_id), int(in_id)) for out_id, in_id in rows]
    if len({row[0] for row in out}) != len(out) or len({row[1] for row in out}) != len(out):
        raise ValueError
    return out


class LockView(View):
    """POST {key, on}: tranca ou solta uma carta. A trava vale para receitas, propostas e evolucao."""

    def post(self, request, deck_id):
        _player, deck, denied = owned(request, deck_id)
        if denied:
            return denied
        data = json_body(request)
        key = str(data.get('key') or '') if isinstance(data, dict) else ''
        cards = {str(card.oracle_id or card.name.split(' // ')[0].lower()) for card in (row.card for row in deck.cards.select_related('card'))}
        on = isinstance(data, dict) and data.get('on') is True
        keys = locked_keys(deck)
        if on and key not in cards:
            return JsonResponse({'error': 'Essa carta não está mais no deck.'}, status=400)
        keys = (keys | {key}) if on else (keys - {key})
        Trava.objects.update_or_create(deck=deck, defaults={'keys': sorted(keys & cards)})
        return JsonResponse({'on': on, 'total': len(keys & cards)})


def packs_for(deck):
    """As direcoes a testar, a partir do que o Laboratorio ja viu deste deck."""
    lista = Lista(deck)
    if lista.pending or lista.plan is None:
        return []
    form = forma.read(deck)
    return oficina.directions(lista, [row['id'] for row in form['reasons']], pieces=deck_combos(deck)[2], lab=lab_facts(deck),
                              stuck=[row['name'] for row in form['stuck']], tried=tried_swaps(deck), settled=rodadas.settled(deck), past=history(deck))


class TestView(View):
    """POST {what: mesao | grupo | evoluir | caminhos, ...}: cria o teste no Laboratorio e devolve o endereco."""

    def post(self, request, deck_id):
        player, denied = need_player(request)
        if denied:
            return denied
        deck = usable_decks().filter(id=deck_id).first()
        if deck is None:
            return JsonResponse({'error': 'Este deck está com pendência de regra: acerte a lista antes de testar.'}, status=400)
        data = json_body(request)
        try:
            what, games, level = data['what'], int(data.get('games') or 0), str(data.get('level') or 'bom')
            changes = changes_of(data) if what not in ('caminhos', 'rodadas', 'direcoes') else []
            picked = [key for key in map(as_uuid, data.get('decks') or []) if key]
            sizes = [int(size) for size in data.get('sizes') or []]
            foes = [key for key in map(as_uuid, data.get('foes') or []) if key]
        except (TypeError, ValueError, KeyError, AttributeError):
            return JsonResponse({'error': 'Pedido inválido. Recarregue a página.'}, status=400)
        try:
            made = self.rounds(player, deck, picked, foes, games, level, data.get('table') is True) if what == 'rodadas' else self.make(
                player, deck, what, changes, sizes, foes, games, level)
        except lab.LabError as error:
            return JsonResponse({'error': str(error)}, status=400)
        return JsonResponse({'url': reverse('lab_experiment', args=[made.pk])})

    def make(self, player, deck, what, changes, sizes, foes, games, level):
        if what == 'mesao':
            return lab.create_steps(player, deck, changes, sizes, level, games)
        if what == 'caminhos':
            return self.paths(player, deck, level, games)
        found = {row.pk: row for row in usable_decks().filter(pk__in=foes).exclude(pk=deck.pk)}
        rivals = [found[key] for key in foes if key in found]
        if not rivals:
            raise lab.LabError('Escolha pelo menos um deck do grupo para enfrentar.')
        if what == 'direcoes':
            packs = packs_for(deck)
            if not packs:
                raise lab.LabError('Não achei cartas para puxar este deck em outra direção. Os dados do comandante podem ainda estar chegando.')
            return lab.create_packs(player, deck, [(name, [(row.out.card.pk, row.card.pk) for row in rows]) for name, _about, rows in packs], level, games, rivals)
        if what == 'grupo':
            return lab.create_steps(player, deck, changes, sizes, level, games, opponents=rivals)
        if what == 'evoluir':
            out, into = [row[0] for row in changes][:lab.MAX_OUT], [row[1] for row in changes][:lab.MAX_IN]
            return lab.create_combo(player, deck, rivals, 'duel', level, 'any', games, out, into)
        raise lab.LabError('Escolha uma das opções da tela.')

    def rounds(self, player, deck, picked, foes, games, level, together):
        """O original e as rodadas no mesmo teste: contra o grupo, ou todas na mesma mesa."""
        versions = rodadas.labels([row for row in rodadas.family(deck) if row['deck'].pk in picked])
        usable = set(usable_decks().filter(pk__in=[version.pk for version, _ in versions]).values_list('pk', flat=True))
        broken = [version.name for version, _ in versions if version.pk not in usable]
        if broken:
            raise lab.LabError('%s está com pendência de regra: acerte a lista antes de testar.' % broken[0])
        mine = {version.pk for version, _ in versions}
        found = {row.pk: row for row in usable_decks().filter(pk__in=foes).exclude(pk__in=mine)}
        return lab.create_rounds(player, versions, level, games, None if together else [found[key] for key in foes if key in found])

    def paths(self, player, deck, level, games):
        lista = Lista(deck)
        locks = locked_keys(deck)
        keep = [(item.record[0], item.qty) for item in lista.items if item.record is not None and item.key in locks]
        made = [] if lista.pending else oficina.three_paths(lista, keep)
        if not made:
            raise lab.LabError('Os dados deste comandante ainda estão chegando. Tente de novo em um minuto.')
        base = snapshot(deck)
        entries = [{**base, 'name': 'Lista de agora'}]
        for name, _about, rows in made:
            entries.append(lab.with_coverage({**base, 'name': name, 'cards': [[card.pk, count] for card, count in rows]}))
        return lab.create_versions(player, deck, entries, level, games, 'Três caminhos: agressiva, controle e combo')


def new_name(deck, player, tail, start=''):
    start = (start or deck.name)[:70]
    names = set(Deck.visible().filter(owner=player).values_list('name', flat=True))
    base, number = '%s (%s)' % (start, tail), 2
    name = base
    while name in names:
        name, number = '%s (%s %d)' % (start, tail, number), number + 1
    return name


def side_of(deck):
    return [(row.card, row.quantity, row.board) for row in deck.side_cards.select_related('card')]


class CopyView(View):
    """POST {changes}: um deck novo com as mudancas marcadas. O original nao muda."""

    def post(self, request, deck_id):
        player, deck, denied = owned(request, deck_id)
        if denied:
            return denied
        try:
            changes = changes_of(json_body(request))
        except (TypeError, ValueError, KeyError, AttributeError):
            return JsonResponse({'error': 'Pedido inválido. Recarregue a página.'}, status=400)
        rows = {row.card_id: [row.card, row.quantity] for row in deck.cards.select_related('card')}
        cards = Card.objects.in_bulk([into for _, into in changes])
        for out, into in changes:
            if out not in rows or into not in cards:
                return JsonResponse({'error': 'O deck mudou desde que esta página abriu. Recarregue.', 'reload': True}, status=409)
            rows[out][1] -= 1
            rows.setdefault(into, [cards[into], 0])[1] += 1
        plural = '' if len(changes) == 1 else 's'
        try:
            copy, _check = store_deck(player, self.name(deck, player, '%d mudança%s' % (len(changes), plural)), deck.commander, deck.partner_commander,
                                      [(card, count) for card, count in rows.values() if count > 0], side=side_of(deck))
        except DeckError as error:
            return JsonResponse({'error': str(error)}, status=400)
        rodadas.record(deck, copy)
        if locked_keys(deck):
            Trava.objects.update_or_create(deck=copy, defaults={'keys': sorted(locked_keys(deck))})
        return JsonResponse({'url': reverse('medico_oficina', args=[copy.id]) + '?nova=1', 'name': copy.name})

    def name(self, deck, player, tail):
        before = rodadas.behind(deck)
        return new_name(deck, player, 'rodada %d, mais %s' % (before[0].number + 1, tail), rodadas.root_name(deck)) if before else new_name(deck, player, tail)


class TakeView(View):
    """POST {how: aplicar | copiar}: leva para casa uma das listas de um teste do Laboratorio."""

    def post(self, request, experiment_id, number):
        experiment = get_object_or_404(Experiment.objects.select_related('deck'), pk=experiment_id)
        if experiment.deck_id is None:
            return JsonResponse({'error': 'O deck deste teste não existe mais.'}, status=404)
        player, deck, denied = owned(request, experiment.deck_id)
        if denied:
            return denied
        data = json_body(request)
        how = data.get('how') if isinstance(data, dict) else ''
        entry = next((entry for key, _name, entry in lab.variants(experiment) if key == number), None)
        if entry is None or how not in ('aplicar', 'copiar'):
            return JsonResponse({'error': 'Essa lista não está mais neste teste.'}, status=404)
        cards = Card.objects.in_bulk([pk for pk, _ in entry['cards']])
        if len(cards) != len({pk for pk, _ in entry['cards']}):
            return JsonResponse({'error': 'Uma carta desta lista saiu do catálogo.'}, status=409)
        rows = [(cards[pk], count) for pk, count in entry['cards']]
        if how == 'aplicar':
            if main_part(snapshot(deck)) != main_part(experiment.lists['deck']):
                return JsonResponse({'error': 'O deck mudou depois deste teste. Gere uma cópia para não perder o que você mexeu.'}, status=409)
            made, check = store_deck(player, deck.name, deck.commander, deck.partner_commander, rows, deck=deck)
            service.remember(request.session, deck.id, [])          # o desfazer do Medico valia para a lista velha
        else:
            made, check = store_deck(player, new_name(deck, player, entry['name'].lower()), deck.commander, deck.partner_commander, rows, side=side_of(deck))
            rodadas.record(deck, made)
        return JsonResponse({'url': reverse('deck_detail', args=[made.id]), 'name': made.name, 'valid': check.is_valid})
