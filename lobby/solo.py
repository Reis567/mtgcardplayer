"""BOT-TELA: tela de entrada da partida contra a maquina.

O jogador escolhe o deck dele, de 1 a 3 bots, o nivel e o deck de cada um (ou sorteado) e a
partida comeca direto na mesa, sem sala de espera. Quem cria a partida, senta os bots e faz
o mulligan deles e engine/bot/setup.py; aqui fica so o formulario e a conferencia do que veio dele.
"""
from urllib.parse import quote

from django.conf import settings
from django.shortcuts import redirect, render
from django.templatetags.static import static
from django.views import View

from accounts.views import get_current_player, parse_uuid
from decks.models import Deck
from engine.bot import LEVEL_NAMES, LEVEL_NOTES, LEVELS, LIMITS, MAX_BOTS

from .views import decks_for

DEFAULT_LEVEL = 'medio'
SPEEDS = (
    ('slow', 'Devagar', 'Dá tempo de ler cada jogada do bot.'),
    ('normal', 'Normal', 'Ritmo de gente jogando.'),
    ('fast', 'Rápido', 'Para testar o deck sem esperar.'),
)


def bot_avatar(level):
    """Endereco do avatar do bot de um nivel (o mesmo arquivo que o perfil de sistema usa)."""
    return '%s?v=%s' % (static('img/bot/%s.svg' % level), settings.ASSET_VERSION)


def _deck_row(deck, player):
    commander = deck.commander
    return {
        'id': str(deck.id),
        'name': deck.name,
        'commander': commander.name if commander else '',
        'partner': deck.partner_commander.name if deck.partner_commander_id else '',
        'image': (commander.image_normal or '') if commander else '',
        'colors': deck.color_identity or '',
        'owner': deck.owner.nickname,
        'mine': deck.owner_id == player.id,
    }


class SoloNewView(View):
    """Formulario da partida contra a maquina e criacao dela."""

    def _page(self, request, player, chosen=None, bots=None, speed='normal', error='', asked=False):
        decks = [_deck_row(deck, player) for deck in decks_for(player).select_related('partner_commander')]
        ids = {deck['id'] for deck in decks}
        notice = ''
        if chosen not in ids:
            # Sem escolha: o deck proprio mexido por ultimo (o que o jogador deve querer testar)
            own = Deck.visible().filter(owner=player, is_valid=True).order_by('-updated_at').values_list('id', flat=True).first()
            chosen = str(own) if own else ''
            if asked:
                # Veio um deck no endereco e ele nao serve: avisa, para ninguem comecar com outro sem notar
                name = next((deck['name'] for deck in decks if deck['id'] == chosen), '')
                notice = 'O deck deste endereço não pode ser usado em partida (não está válido, foi arquivado ou apagado).'
                if name:
                    notice += ' Ficou escolhido %s: troque se não for esse.' % name
        bots = [bot for bot in (bots or []) if bot.get('level') in LEVELS][:MAX_BOTS]
        for bot in bots:
            if bot.get('deck') not in ids:
                bot['deck'] = ''
        if not bots:
            bots = [{'level': DEFAULT_LEVEL, 'deck': ''}]
        return render(request, 'lobby/solo_new.html', {
            'player': player,
            'decks': decks,
            'setup': {
                'deck': chosen, 'bots': bots, 'speed': speed if speed in {key for key, _, _ in SPEEDS} else 'normal',
                'max_bots': MAX_BOTS, 'default_level': DEFAULT_LEVEL,
                'levels': [{'key': key, 'name': LEVEL_NAMES[key], 'note': LEVEL_NOTES[key], 'avatar': bot_avatar(key)}
                           for key in LEVELS],
            },
            'speeds': SPEEDS,
            'limits': LIMITS,
            'error': error,
            'notice': notice,
            'active_page': 'lobby',
        })

    def get(self, request):
        player = get_current_player(request)
        if not player:
            return redirect('/perfis/?next=' + quote(request.get_full_path()))
        asked = bool((request.GET.get('deck') or '').strip())
        chosen = parse_uuid(request.GET.get('deck'))
        return self._page(request, player, chosen=str(chosen) if chosen else None, asked=asked)

    def post(self, request):
        from engine.bot.setup import SoloError, create_solo_game, opening_hands

        player = get_current_player(request)
        if not player:
            return redirect('login')

        chosen = parse_uuid(request.POST.get('deck'))
        speed = request.POST.get('speed') or 'normal'
        all_levels = request.POST.getlist('bot_level')
        levels = all_levels[:MAX_BOTS]
        bot_decks = [value.strip() for value in request.POST.getlist('bot_deck')[:MAX_BOTS]]
        bot_decks += [''] * (len(levels) - len(bot_decks))
        sent = [{'level': level, 'deck': str(parse_uuid(bot_decks[index]) or '')} for index, level in enumerate(levels)]

        def again(error):
            return self._page(request, player, chosen=str(chosen) if chosen else None, bots=sent, speed=speed, error=error)

        valid = Deck.visible().filter(is_valid=True)
        deck = valid.filter(id=chosen).first() if chosen else None
        if deck is None:
            return again('Escolha o deck com que você vai jogar.')
        if not levels:
            return again('Escolha pelo menos um oponente.')
        if len(all_levels) > MAX_BOTS:
            return again('Escolha de 1 a %d oponentes.' % MAX_BOTS)
        if speed not in {key for key, _, _ in SPEEDS}:
            speed = 'normal'
            return again('Ritmo desconhecido. Escolha Devagar, Normal ou Rápido.')
        bots = []
        for index, entry in enumerate(sent):
            if entry['level'] not in LEVELS:
                return again('Nível de bot desconhecido.')
            bot_deck = None
            if bot_decks[index]:
                # Veio um deck para este bot: ou ele vale, ou o pedido volta (nada de virar "sorteado" calado)
                bot_deck = valid.filter(id=entry['deck']).first() if entry['deck'] else None
                if bot_deck is None:
                    return again('Um dos decks escolhidos para os bots não está mais disponível. Escolha outro ou deixe sorteado.')
            bots.append({'level': entry['level'], 'deck': bot_deck})
        try:
            game = create_solo_game(player, deck, bots, speed=speed)
        except SoloError as problem:
            return again(str(problem))
        opening_hands(game)
        return redirect('game_play', game_id=game.id)
