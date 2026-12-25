"""PASTAS: Minhas pastas, a pagina da pasta e as chamadas do botao de guardar."""
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.text import slugify
from django.views import View

from accounts.views import get_current_player
from decks.models import Deck
from decks.service import DeckError, type_group
from decks.views import json_body

from . import service
from .service import FolderError

COVERS = 4


class ApiView(View):
    """Chamada JSON com perfil e corpo conferidos. `run(player, data, **ids)` devolve o dicionario da resposta."""

    def dispatch(self, request, *args, **kwargs):
        player = get_current_player(request)
        if player is None:
            return JsonResponse({'error': 'Escolha um perfil para continuar.'}, status=401)
        if request.method != 'POST':
            return JsonResponse({'error': 'Pedido inválido.'}, status=405)
        data = json_body(request)
        if data is None:
            return JsonResponse({'error': 'Pedido inválido.'}, status=400)
        try:
            return JsonResponse(self.run(player, data, **kwargs))
        except Http404:
            return JsonResponse({'error': 'Essa pasta não existe.'}, status=404)
        except DeckError as problem:
            return JsonResponse({'error': str(problem)}, status=400)
        except (TypeError, ValueError):
            return JsonResponse({'error': 'Pedido inválido.'}, status=400)


def seen(player, folder_id):
    folder = service.find(player, folder_id)
    if folder is None:
        raise Http404
    return folder


def owned(player, folder_id):
    folder = seen(player, folder_id)
    if folder.owner_id != player.id:
        raise Http404
    return folder


def said(count, one, many):
    return f'{count} {one if count == 1 else many}'


# ------------------------------------------------------------------ o botao de guardar
class StateView(ApiView):
    """Pastas do jogador e em quais delas esta cada carta da tela."""

    def run(self, player, data):
        ids = service.ids_from(data.get('cards') or [])
        return {'folders': service.folder_list(player),
                'saved': {str(key): value for key, value in service.saved_map(player, ids).items()}}


class SaveView(ApiView):
    def run(self, player, data):
        folder, card, added = service.save_card(player, int(data.get('card')), data.get('folder') or None)
        return {'folder': {'id': str(folder.id), 'name': folder.name}, 'added': added, 'card': card.id,
                'folders': service.folder_list(player), 'saved': service.saved_map(player, [card.id])[card.id]}


class ReviewView(ApiView):
    """Na mesa: marcar a carta para rever depois. Resposta so para quem marcou."""

    def run(self, player, data):
        folder, card, added = service.mark_review(player, data.get('game'), int(data.get('card')))
        return {'folder': {'id': str(folder.id), 'name': folder.name}, 'added': added, 'card': card.id,
                'folders': service.folder_list(player), 'saved': service.saved_map(player, [card.id])[card.id]}


class DropView(ApiView):
    def run(self, player, data):
        card = int(data.get('card'))
        folder = service.drop_card(player, card, data.get('folder'))
        return {'folder': {'id': str(folder.id), 'name': folder.name}, 'card': card,
                'folders': service.folder_list(player), 'saved': service.saved_map(player, [card]).get(card, [])}


class CreateView(ApiView):
    def run(self, player, data):
        folder = service.create(player, data)
        return {'id': str(folder.id), 'name': folder.name, 'url': reverse('pasta', args=[folder.id])}


class RestoreView(ApiView):
    def run(self, player, data, folder_id):
        folder = service.restore(player, folder_id)
        return {'id': str(folder.id), 'name': folder.name, 'url': reverse('pasta', args=[folder.id])}


# ------------------------------------------------------------------ dentro da pasta
class FolderActionView(ApiView):
    """Uma acao na pasta. Copiar vale em pasta do grupo; o resto e so do dono."""

    def run(self, player, data, folder_id, action):
        handler = getattr(self, 'do_' + action.replace('-', '_'), None)
        if handler is None:
            raise FolderError('Pedido inválido.')
        folder = seen(player, folder_id) if action == 'copiar' else owned(player, folder_id)
        return handler(player, folder, data)

    def do_editar(self, player, folder, data):
        service.edit(folder, player, data)
        return {'ok': True}

    def do_apagar(self, player, folder, data):
        service.remove(folder)
        return {'ok': True, 'url': reverse('pastas') + f'?apagada={folder.id}'}

    def do_tirar(self, player, folder, data):
        return {'taken': service.pull(folder, service.ids_from(data.get('cards'), service.MAX_CARDS))}

    def do_devolver(self, player, folder, data):
        service.give_back(folder, data.get('items'))
        return {'cards': card_rows(folder)}

    def do_mover(self, player, folder, data):
        return self.carry(player, folder, data, True)

    def do_copiar(self, player, folder, data):
        return self.carry(player, folder, data, False)

    def carry(self, player, folder, data, move):
        ids = service.ids_from(data.get('cards'), service.MAX_CARDS)
        target, added, repeated, taken = service.transfer(player, folder, ids, data.get('to'), move)
        words = said(len(added), 'carta foi' if move else 'carta copiada', 'cartas foram' if move else 'cartas copiadas')
        text = f'{words} para {target.name}.'
        if repeated:
            text += ' ' + said(len(repeated), 'já estava lá.', 'já estavam lá.')
        return {'message': text, 'taken': taken, 'added': [card.id for card in added], 'to': str(target.id)}

    def do_anotar(self, player, folder, data):
        return {'note': service.annotate(folder, int(data.get('card')), data.get('note'))}

    def do_ordenar(self, player, folder, data):
        service.reorder(folder, service.ids_from(data.get('cards'), service.MAX_CARDS))
        return {'ok': True}

    def do_colar(self, player, folder, data):
        added, repeated, missing = service.paste(folder, data.get('text'))
        return {'added': len(added), 'repeated': [service.short(card) for card in repeated], 'missing': missing,
                'cards': card_rows(folder)}


class DeckView(ApiView):
    """Levar cartas da pasta para um deck do jogador: primeiro a conferencia, depois a gravacao confirmada."""

    def run(self, player, data, folder_id, deck_id):
        folder = seen(player, folder_id)
        action = data.get('action')
        if action == 'conferir':
            deck = service.own_deck(player, deck_id)
            plan = service.DeckPlan(deck, list(service.cards_in(folder)))
            return {'count': plan.count, 'size': service.DECK_SIZE, 'items': {str(key): item for key, item in plan.items.items()}}
        if action == 'desfazer':
            deck, _check = service.take_back(player, deck_id, service.ids_from(data.get('cards')), data.get('board'))
            return {'message': f'As cartas saíram de {deck.name}.'}
        if action != 'adicionar':
            raise FolderError('Pedido inválido.')
        deck, check, cards = service.add_to_deck(player, folder, deck_id, service.ids_from(data.get('cards')), data.get('board'),
                                                 int(data.get('count')), data.get('over') is True)
        where = 'no talvez de' if data.get('board') == 'maybeboard' else 'em'
        return {'message': f'{said(len(cards), "carta entrou", "cartas entraram")} {where} {deck.name}.', 'count': check.count,
                'valid': check.is_valid, 'cards': [card.id for card in cards], 'url': reverse('deck_detail', args=[deck.id])}


def card_rows(folder):
    """As cartas da pasta no formato que a pagina desenha."""
    rows = folder.rows.select_related('card')
    return [{
        'id': row.card_id, 'name': row.card.name, 'image': row.card.image_normal or row.card.image_small or '',
        'small': row.card.image_small or '', 'type': row.card.type_line or '', 'group': type_group(row.card.type_line),
        'cost': row.card.mana_cost or '', 'cmc': row.card.cmc or 0, 'rank': row.card.edhrec_rank or 0,
        'identity': ''.join(c for c in 'WUBRG' if c in (row.card.color_identity or '')),
        'note': row.note, 'added': int(row.added_at.timestamp()),
    } for row in rows]


# ------------------------------------------------------------------ paginas
def shelf(folders):
    """Pastas para a estante: quantidade, cores e as primeiras cartas, sem uma consulta por pasta."""
    folders = list(folders.select_related('owner', 'commander', 'deck'))
    found = {folder.id: {'images': [], 'count': 0, 'colors': set()} for folder in folders}
    rows = service.FolderCard.objects.filter(folder_id__in=list(found)).order_by('position', 'id').values_list(
        'folder_id', 'card__image_small', 'card__color_identity')
    for folder_id, image, identity in rows:
        item = found[folder_id]
        item['count'] += 1
        item['colors'] |= {c for c in identity or '' if c in 'WUBRG'}
        if image and len(item['images']) < COVERS:
            item['images'].append(image)
    for folder in folders:
        folder.images, folder.count = found[folder.id]['images'], found[folder.id]['count']
        folder.colors = ''.join(c for c in 'WUBRG' if c in found[folder.id]['colors'])
    return folders


def my_decks(player):
    decks = Deck.visible().filter(owner=player).select_related('commander').order_by('name')
    return [{'id': str(deck.id), 'name': deck.name, 'image': deck.commander.image_small or '',
             'commander': deck.commander.name.split(' // ')[0]} for deck in decks]


def folder_json(folder):
    commander = folder.commander
    return {'id': str(folder.id), 'name': folder.name, 'note': folder.note, 'shared': folder.shared, 'review': folder.review,
            'commander': {'id': commander.id, 'name': commander.name} if commander else None,
            'deck': str(folder.deck_id) if folder.deck_id else ''}


class FolderListView(View):
    """Minhas pastas, e as que o grupo mostra."""

    def get(self, request):
        player = get_current_player(request)
        if not player:
            return redirect('login')
        return render(request, 'pastas/list.html', {
            'player': player, 'folders': shelf(service.owned(player)),
            'group_folders': shelf(service.shared_with(player).order_by('owner__nickname', 'name')),
            'client': {'page': 'list', 'decks': my_decks(player)}})


class FolderView(View):
    def get(self, request, folder_id):
        player = get_current_player(request)
        if not player:
            return redirect('login')
        folder = service.find(player, folder_id)
        if folder is None:
            raise Http404
        is_mine = folder.owner_id == player.id
        builder = reverse('deck_builder') + f'?pasta={folder.id}'
        leader = folder.commander or (folder.deck.commander if folder.deck else None)
        if leader:
            builder += f'&commander={leader.id}'
        return render(request, 'pastas/folder.html', {
            'player': player, 'folder': folder, 'mine': is_mine, 'builder_url': builder,
            'client': {'page': 'folder', 'mine': is_mine, 'folder': folder_json(folder), 'cards': card_rows(folder),
                       'decks': my_decks(player)}})


class ExportView(View):
    """A pasta em texto, uma carta por linha, que qualquer importacao de deck le."""

    def get(self, request, folder_id):
        player = get_current_player(request)
        folder = service.find(player, folder_id) if player else None
        if folder is None:
            raise Http404
        response = HttpResponse(service.as_text(folder), content_type='text/plain; charset=utf-8')
        if request.GET.get('baixar') == '1':
            response['Content-Disposition'] = f'attachment; filename="{slugify(folder.name) or "pasta"}.txt"'
        return response
