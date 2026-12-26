"""TREINO: a pagina de montagem e as acoes da mesa de treino (recomecar, voltar a um turno, guardar)."""
import json
import math

from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.views import View

from accounts.views import get_current_player, parse_uuid
from cards.models import Card

from . import build, tables
from .models import Situation, Training

MAX_SAVED = 40
JSON_LIMIT = 40000


def brief(card):
    return {'id': card.id, 'name': card.name.split(' // ')[0], 'image': card.image_normal or card.image_small or '',
            'type': (card.type_line or '').split(' // ')[0]}


def body(request):
    if len(request.body) > JSON_LIMIT:
        return {}
    try:
        data = json.loads(request.body or b'{}')
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def fail(text, status=400):
    return JsonResponse({'error': text}, status=status)


def table_url(game):
    return JsonResponse({'url': '/game/%s/' % game.id})


class PlayerMixin:
    """As respostas JSON daqui pedem um perfil."""
    def dispatch(self, request, *args, **kwargs):
        self.player = get_current_player(request)
        if not self.player:
            return fail('Entre com o seu perfil.', 403)
        return super().dispatch(request, *args, **kwargs)


def with_cards(setup):
    """As cartas citadas numa montagem, para a pagina desenhar."""
    ids = {item for side, zones in build.ZONES.items() for zone in zones for item in setup[side][zone]}
    return {str(card.id): brief(card) for card in Card.every.filter(id__in=ids)}


class TrainingView(View):
    def get(self, request):
        from engine.bot import LEVEL_NAMES, LEVEL_NOTES, LEVELS
        player = get_current_player(request)
        if not player:
            return redirect('login')
        setup, name = {}, ''
        game_id, saved_id = parse_uuid(request.GET.get('mesa')), parse_uuid(request.GET.get('situacao'))
        if game_id:
            found = Training.objects.filter(game_id=game_id, owner=player).first()
            setup = found.setup if found else {}
        elif saved_id:
            found = Situation.objects.filter(id=saved_id, owner=player, data=None).first()
            setup, name = (found.setup, found.name) if found else ({}, '')
        elif (request.GET.get('carta') or '').isdigit():       # veio de Criar cartas: ela ja na mao, com os terrenos para jogar
            card = Card.every.filter(id=int(request.GET['carta'][:9])).first()
            setup = {'custom': True, 'lands': math.ceil(card.cmc), 'me': {'hand': [card.id]}} if card else {}
        setup = build.clean(setup)
        decks = list(build.training_decks().filter(ready__isnull=True).select_related('owner').order_by('name'))
        store = list(build.training_decks().filter(ready__isnull=False, is_valid=True).select_related('ready').order_by('ready__title'))
        mine = [deck for deck in decks if deck.owner_id == player.id]
        chosen = request.GET.get('deck') or setup['deck'] or (str(max(mine, key=lambda deck: deck.updated_at).id) if mine else '')
        if parse_uuid(chosen) not in {deck.id for deck in decks + store}:
            chosen = str((mine or decks or store)[0].id) if mine or decks or store else ''
        setup['deck'] = chosen
        return render(request, 'treino/treino.html', {
            'player': player, 'my_decks': mine, 'group_decks': [deck for deck in decks if deck.owner_id != player.id],
            'store_decks': store, 'saved': Situation.objects.filter(owner=player).defer('data', 'setup')[:MAX_SAVED],
            'levels': [(key, LEVEL_NAMES[key], LEVEL_NOTES[key]) for key in LEVELS],
            'data': {'setup': setup, 'cards': with_cards(setup), 'name': name, 'most': build.MOST, 'max_lands': build.MAX_LANDS},
        })


class DeckView(PlayerMixin, View):
    def get(self, request):
        deck = build.find_deck(request.GET.get('deck'))
        if deck is None:
            return fail('Deck não encontrado.', 404)
        rows = [{**brief(row.card), 'quantity': row.quantity} for row in deck.cards.select_related('card').order_by('card__name')]
        heads = [{**brief(card), 'quantity': 1, 'leader': True} for card in (deck.commander, deck.partner_commander) if card]
        return JsonResponse({'name': deck.name, 'cards': heads + rows})


class StartView(PlayerMixin, View):
    def post(self, request):
        try:
            return table_url(build.create(self.player, body(request).get('setup')))
        except tables.TrainingError as error:
            return fail(str(error))


def clean_name(value):
    return ' '.join(str(value or '').split())[:60]


def keep(player, **fields):
    if Situation.objects.filter(owner=player).count() >= MAX_SAVED:
        raise tables.TrainingError('Você já tem %d situações guardadas. Apague alguma antes.' % MAX_SAVED)
    return Situation.objects.create(owner=player, **fields)


class SaveView(PlayerMixin, View):
    def post(self, request):
        data = body(request)
        name, setup = clean_name(data.get('name')), build.clean(data.get('setup'))
        deck = build.find_deck(setup['deck'])
        if not name:
            return fail('Dê um nome para a situação.')
        if deck is None:
            return fail('Escolha o deck antes de guardar.')
        try:
            made = keep(self.player, name=name, note=deck.name[:120], setup=setup)
        except tables.TrainingError as error:
            return fail(str(error))
        return JsonResponse({'id': str(made.id), 'name': made.name, 'note': made.note})


class SituationView(PlayerMixin, View):
    def post(self, request, situation_id, action):
        found = Situation.objects.filter(id=situation_id, owner=self.player).first()
        if found is None:
            return fail('Essa situação não existe mais.', 404)
        if action == 'apagar':
            found.delete()
            return JsonResponse({'ok': True})
        if action != 'jogar':
            return fail('Ação desconhecida.', 404)
        try:
            if found.data:
                return table_url(tables.open_copy(self.player, found.data, found.setup, 'Situação guardada: %s' % found.name))
            return table_url(build.create(self.player, found.setup))
        except tables.TrainingError as error:
            return fail(str(error))


class TableView(PlayerMixin, View):
    """Da propria mesa: os turnos para voltar (GET) e o que fazer (POST)."""

    def get(self, request, game_id):
        training = Training.objects.filter(game_id=game_id, owner=self.player).first()
        if training is None:
            return fail('Esta não é uma mesa de treino sua.', 404)
        return JsonResponse({'turns': list(training.game.treino_marks.values_list('turn', flat=True))})

    def post(self, request, game_id):
        training = Training.objects.select_related('game').filter(game_id=game_id, owner=self.player).first()
        if training is None:
            return fail('Esta não é uma mesa de treino sua.', 404)
        data = body(request)
        try:
            if data.get('do') == 'again':
                made = build.create(self.player, training.setup)
                tables.leave(training.game)
                return table_url(made)
            if data.get('do') == 'back':
                mark = training.game.treino_marks.filter(turn=build.number(data.get('turn'), 0, 0, 9999)).last()
                if mark is None:
                    return fail('Esse turno não está mais guardado.')
                return table_url(tables.back_to(training, mark))
            if data.get('do') == 'keep':
                name = clean_name(data.get('name'))
                if not name:
                    return fail('Dê um nome para a situação.')
                seat = training.game.players.select_related('deck').get(player=self.player)
                keep(self.player, name=name, note=('%s, turno %d' % (seat.deck.name[:90], training.game.turn_number)),
                     setup=training.setup, data=tables.pack(game_id))
                return JsonResponse({'ok': True})
        except tables.TrainingError as error:
            return fail(str(error))
        return fail('Ação desconhecida.')
