"""PRONTOS: duelo de campeoes. Um contra um com os decks de 60 cartas dos campeonatos mundiais.

O duelo e um torneio de dois jogadores e uma rodada: a mesa, as trocas com a reserva entre jogos, a
ausencia e o fim sao os de sempre (torneio/service.py). Contra um bot ele comeca na hora; contra um
amigo fica esperando num link (ChampionDuel sem torneio) ate alguem aceitar com o deck que escolher.
"""
from datetime import timedelta
from urllib.parse import quote

from django.contrib import messages
from django.db import transaction
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views import View

from accounts.views import get_current_player, parse_uuid
from decks import ready
from decks.models import ReadyDeck
from engine.bot import LEVEL_NAMES, LEVELS

from . import service
from .models import ChampionDuel, MatchGame, Tournament

WAIT_HOURS = 24        # convite que ninguem aceitou


def champion(value):
    pk = parse_uuid(value)
    return ReadyDeck.objects.filter(kind=ReadyDeck.CHAMPION, deck_id=pk).select_related('deck').first() if pk else None


def open_duels():
    """Convites esperando alguem. Os velhos saem aqui mesmo."""
    waiting = ChampionDuel.objects.filter(tournament__isnull=True)
    waiting.filter(created_at__lt=timezone.now() - timedelta(hours=WAIT_HOURS)).delete()
    return waiting.select_related('host', 'host_deck__ready__face').order_by('-created_at')


def begin(host, host_deck, guest, guest_deck, best_of):
    """Abre o torneio de dois e devolve o Tournament."""
    name = '%s x %s' % (host_deck.ready.title, guest_deck.ready.title)
    return service.create(name, host, [(host, host_deck), (guest, guest_deck)], best_of=best_of, rounds='one')


def table_url(tournament):
    """Direto para a mesa do jogo aberto; sem jogo aberto, a pagina do confronto."""
    game = MatchGame.objects.filter(match__round__tournament=tournament, winner='', game__isnull=False).order_by('-number').first()
    return '/game/%s/' % game.game_id if game and tournament.status == 'active' else tournament.get_absolute_url()


def _cards():
    return [{
        'id': str(row.deck_id), 'title': row.title, 'pilot': row.pilot, 'year': row.released.year, 'style': row.style, 'note': row.note,
        'winner': row.winner, 'image': row.face.image_normal or '', 'colors': row.deck.color_identity,
    } for row in ready.listing(ReadyDeck.CHAMPION)]


class ChampionsView(View):
    """A pagina: escolhe o seu deck, o do outro e contra quem."""

    def get(self, request):
        player = get_current_player(request)
        if not player:
            return redirect('/perfis/?next=' + quote(request.get_full_path()))
        mine = Tournament.objects.filter(duel__isnull=False, status='active', entrants__player=player).order_by('-created_at')[:3]
        return render(request, 'torneio/campeoes.html', {
            'decks': _cards(), 'levels': [(key, LEVEL_NAMES[key]) for key in LEVELS],
            'going': [{'name': t.name, 'url': table_url(t)} for t in mine],
            'waiting': list(open_duels()[:6]), 'active_page': 'ready'})

    def post(self, request):
        player = get_current_player(request)
        if not player:
            return redirect('login')
        mine = champion(request.POST.get('deck'))
        if mine is None:
            messages.error(request, 'Escolha o seu deck.')
            return redirect('champions')
        best_of = 1 if request.POST.get('best_of') == '1' else 3
        other = champion(request.POST.get('other'))
        if request.POST.get('against') == 'friend':
            fresh = ChampionDuel.objects.filter(host=player, tournament__isnull=True, host_deck=mine.deck, best_of=best_of,
                                                created_at__gte=timezone.now() - timedelta(seconds=15)).first()   # toque duplo
            duel = fresh or ChampionDuel.objects.create(
                host=player, host_deck=mine.deck, guest_deck=other.deck if other else None, best_of=best_of)
            return redirect('champion_duel', duel_id=duel.id)
        level = request.POST.get('level')
        level = level if level in LEVELS else 'medio'
        if other is None:       # sorteado: so os agressivos, que e o que o bot sabe conduzir
            pool = ReadyDeck.objects.filter(kind=ReadyDeck.CHAMPION, style='Agressivo').select_related('deck')
            other = pool.exclude(pk=mine.pk).order_by('?').first() or pool.order_by('?').first() or mine
        fresh = ChampionDuel.objects.filter(host=player, guest__is_bot=True, host_deck=mine.deck, tournament__status='active',
                                            created_at__gte=timezone.now() - timedelta(seconds=15)).select_related('tournament').first()
        if fresh:
            return redirect(table_url(fresh.tournament))
        from engine.bot.seats import bot_profile
        bot = bot_profile(level, 0)
        with transaction.atomic():
            tournament = begin(player, mine.deck, bot, other.deck, best_of)
            ChampionDuel.objects.create(host=player, host_deck=mine.deck, guest=bot, guest_deck=other.deck,
                                        best_of=best_of, tournament=tournament)
        return redirect(table_url(tournament))


class ChampionListView(View):
    """A lista de um deck de campeao, com a reserva e quanto dele um bot sabe jogar."""

    def get(self, request, deck_id):
        from lobby.solo import deck_list
        row = champion(deck_id)
        if row is None:
            return JsonResponse({'error': 'Este deck não está mais disponível.'}, status=404)
        data = deck_list(row.deck)
        data['side'] = [{'name': item.card.name, 'qty': item.quantity, 'cost': item.card.mana_cost or ''}
                        for item in row.deck.board_cards('sideboard').select_related('card').order_by('card__cmc', 'card__name')]
        data['images'] = {item.card.name: item.card.image_normal or '' for item in row.deck.all_cards.select_related('card')}
        return JsonResponse(data)


class ChampionDuelView(View):
    """O convite: quem abriu espera; quem chega pelo link escolhe o deck e aceita."""

    def get(self, request, duel_id):
        player = get_current_player(request)
        if not player:
            return redirect('/perfis/?next=' + quote(request.get_full_path()))
        duel = ChampionDuel.objects.filter(id=duel_id).select_related('host', 'host_deck__ready__face', 'tournament').first()
        as_json = 'estado' in request.GET
        if duel is None:
            if as_json:
                return JsonResponse({'gone': True})
            messages.info(request, 'Esse convite não existe mais. Abra outro duelo.')
            return redirect('champions')
        if duel.tournament_id:
            url = table_url(duel.tournament)
            return JsonResponse({'url': url}) if as_json else redirect(url)
        if as_json:
            return JsonResponse({'waiting': True})
        return render(request, 'torneio/campeoes_convite.html', {
            'duel': duel, 'is_host': duel.host_id == player.id, 'decks': _cards(),
            'suggested': str(duel.guest_deck_id or ''), 'link': request.build_absolute_uri(request.path), 'active_page': 'ready'})

    def post(self, request, duel_id):
        player = get_current_player(request)
        if not player:
            return redirect('login')
        with transaction.atomic():      # BEGIN IMMEDIATE: dois aceites entram um de cada vez
            duel = ChampionDuel.objects.filter(id=duel_id).select_related('host', 'host_deck__ready', 'tournament').first()
            if duel is None:
                messages.info(request, 'Esse convite não existe mais. Abra outro duelo.')
                return redirect('champions')
            if duel.tournament_id:
                return redirect(table_url(duel.tournament))
            if request.POST.get('action') == 'cancel':
                if duel.host_id == player.id:
                    duel.delete()
                return redirect('champions')
            chosen = champion(request.POST.get('deck'))
            if duel.host_id == player.id or chosen is None:
                messages.error(request, 'Escolha o seu deck para aceitar.' if duel.host_id != player.id else 'Falta outra pessoa aceitar o duelo.')
                return redirect('champion_duel', duel_id=duel.id)
            tournament = begin(duel.host, duel.host_deck, player, chosen.deck, duel.best_of)
            duel.guest, duel.guest_deck, duel.tournament = player, chosen.deck, tournament
            duel.save()
        return redirect(table_url(tournament))
