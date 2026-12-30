"""BOT-TELA: tela de entrada da partida contra a maquina.

O jogador escolhe o deck dele, de 1 a 3 bots, o nivel e o deck de cada um (ou sorteado) e a
partida comeca direto na mesa, sem sala de espera. Quem cria a partida, senta os bots e faz
o mulligan deles e engine/bot/setup.py; aqui fica so o formulario e a conferencia do que veio dele.
"""
from datetime import timedelta
from urllib.parse import quote

from django.conf import settings
from django.contrib import messages
from django.db.models import Count, Q
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.templatetags.static import static
from django.utils import timezone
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
# "Passo a passo" e um ritmo so da tela (static/js/bot.js): o bot para depois de cada jogada e espera o
# jogador mandar a proxima. Para o servidor a partida nasce no ritmo normal.
STEP = 'step'
STEP_NOTE = 'O bot para depois de cada jogada e espera você mandar a próxima.'

# Lista do deck, para ver antes de comecar: grupos na ordem em que se le um deck
GROUPS = (
    ('creature', 'Criaturas'), ('planeswalker', 'Planeswalkers'), ('instant', 'Mágicas instantâneas'), ('sorcery', 'Feitiços'),
    ('artifact', 'Artefatos'), ('enchantment', 'Encantamentos'), ('battle', 'Batalhas'), ('land', 'Terrenos'), ('other', 'Outras'),
)


def _group_of(type_line):
    kind = (type_line or '').split('//')[0].lower()
    if 'creature' in kind:
        return 'creature'
    if 'land' in kind:
        return 'land'
    for key in ('planeswalker', 'instant', 'sorcery', 'artifact', 'enchantment', 'battle'):
        if key in kind:
            return key
    return 'other'


def _bot_reads(card):
    '''Como o bot le esta carta: ('ok' | 'part' | 'no', motivo, frases que ele deixa). 'part' = joga, mas nao aplica todo o texto.'''
    try:
        from engine.bot.cards import read_card
        from engine.bot.triggers import still_unread
        info = read_card(card)
        left = still_unread(info)       # sem os gatilhos que o bot aplica sozinho
    except Exception:
        return 'ok', '', []
    if not getattr(info, 'playable', True):
        return 'no', getattr(info, 'why_not', '') or 'o bot não sabe jogar', []
    unread = [str(text).replace('~', card.name)[:200] for text in left]
    if unread:
        return 'part', 'joga, mas deixa para você aplicar', unread[:4]
    return 'ok', '', []


def deck_list(deck):
    '''O deck em grupos (criaturas, magicas, terrenos...) e quanto dele um bot sabe jogar.'''
    groups = {key: [] for key, _ in GROUPS}
    played = partly = total = 0
    costs = []
    for row in deck.cards.select_related('card').order_by('card__cmc', 'card__name'):
        card = row.card
        state, why, left = _bot_reads(card)
        group = _group_of(card.type_line)
        total += row.quantity
        if state != 'no':
            played += row.quantity
        if state == 'part':
            partly += row.quantity
        if group != 'land':
            costs.extend([card.cmc or 0] * row.quantity)
        groups[group].append({'name': card.name, 'qty': row.quantity, 'cost': card.mana_cost or '', 'bot': state, 'why': why, 'left': left})
    commanders = [card for card in (deck.commander, deck.partner_commander if deck.partner_commander_id else None) if card]
    return {
        'id': str(deck.id), 'name': deck.name, 'owner': deck.ready.label if hasattr(deck, 'ready') else deck.owner.nickname, 'colors': deck.color_identity or '',
        'commanders': [{'name': card.name, 'cost': card.mana_cost or '', 'type': card.type_line or '', 'image': card.image_normal or ''}
                       for card in commanders],
        'total': total + len(commanders), 'main': total, 'bot_plays': played, 'bot_partly': partly,
        'average': round(sum(costs) / len(costs), 2) if costs else 0,
        'groups': [{'key': key, 'name': name, 'count': sum(item['qty'] for item in groups[key]), 'cards': groups[key]}
                   for key, name in GROUPS if groups[key]],
    }


class SoloDeckView(View):
    '''A lista de um deck valido da mesa, para o jogador ver antes de por um bot para joga-lo.'''

    def get(self, request, deck_id):
        player = get_current_player(request)
        if not player:
            return JsonResponse({'error': 'Entre com o seu perfil.'}, status=403)
        deck = Deck.playable().filter(id=deck_id).select_related('commander', 'partner_commander', 'owner').first()
        if deck is None:
            return JsonResponse({'error': 'Este deck não está mais disponível.'}, status=404)
        return JsonResponse(deck_list(deck))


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


def _takes_counter():
    '''A criacao da partida aceita `counter` (bots podem anular)? Entrou na rodada 4 do servidor do bot.'''
    import inspect
    from engine.bot.setup import create_solo_game
    return 'counter' in inspect.signature(create_solo_game).parameters


class SoloNewView(View):
    """Formulario da partida contra a maquina e criacao dela."""

    def _page(self, request, player, chosen=None, bots=None, speed='normal', error='', asked=False, counter=True):
        decks = [_deck_row(deck, player) for deck in decks_for(player).select_related('partner_commander')]
        ids = {deck['id'] for deck in decks}
        # PRONTOS: os de loja so entram na pagina quando ja vieram escolhidos; a janela de escolha busca os outros
        asked_ids = {value for value in [chosen] + [bot.get('deck') for bot in bots or []] if value} - ids
        for deck in Deck.playable().filter(id__in=asked_ids).select_related('commander', 'partner_commander', 'owner'):
            decks.append({**_deck_row(deck, player), 'store': True, 'owner': deck.ready.label if hasattr(deck, 'ready') else deck.owner.nickname})
            ids.add(str(deck.id))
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
                'deck': chosen, 'bots': bots, 'speed': speed if speed in {key for key, _, _ in SPEEDS} or speed == STEP else 'normal',
                'max_bots': MAX_BOTS, 'default_level': DEFAULT_LEVEL, 'counter': bool(counter),
                'levels': [{'key': key, 'name': LEVEL_NAMES[key], 'note': LEVEL_NOTES[key], 'avatar': bot_avatar(key)}
                           for key in LEVELS],
            },
            'speeds': SPEEDS,
            'step': {'key': STEP, 'name': 'Passo a passo', 'note': STEP_NOTE},
            'can_counter': _takes_counter(),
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
        from engine.bot.setup import ASKING, SoloError, create_solo_game, opening_hands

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
        # "Bots podem anular" (so o Bom e o Hard anulam): ligado se o formulario nao trouxe a chave
        counter = request.POST.get('counter') == '1' if request.POST.get('counter_sent') else True

        def again(error):
            return self._page(request, player, chosen=str(chosen) if chosen else None, bots=sent, speed=request.POST.get('speed') or speed,
                              error=error, counter=counter)

        valid = Deck.playable()
        deck = valid.filter(id=chosen).first() if chosen else None
        if deck is None:
            return again('Escolha o deck com que você vai jogar.')
        if not levels:
            return again('Escolha pelo menos um oponente.')
        if len(all_levels) > MAX_BOTS:
            return again('Escolha de 1 a %d oponentes.' % MAX_BOTS)
        step = speed == STEP
        if step:
            speed = 'normal'   # o passo a passo e da tela: ela liga ao abrir a mesa
        if speed not in {key for key, _, _ in SPEEDS}:
            speed = 'normal'
            return again('Ritmo desconhecido. Escolha Devagar, Normal, Rápido ou Passo a passo.')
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
            extra = {'counter': counter} if _takes_counter() else {}
            game = create_solo_game(player, deck, bots, speed=speed, asking=ASKING, **extra)
        except SoloError as problem:
            return again(str(problem))
        opening_hands(game)
        return redirect('game_play', game_id=game.id)


# NOITE: "Jogar agora", a primeira partida em um toque
QUICK_REPEAT = 20       # segundos em que um segundo toque volta para a partida que acabou de nascer


def quick_deck(player):
    """O deck com que "Jogar agora" senta o jogador: o proprio mexido por ultimo; sem deck, o que o grupo mais joga."""
    valid = Deck.visible().filter(is_valid=True).select_related('commander', 'owner')
    return valid.filter(owner=player).order_by('-updated_at').first() or valid.annotate(
        used=Count('gameplayer', filter=Q(gameplayer__game__kind='normal', gameplayer__game__status='finished')),
    ).order_by('-used', '-updated_at').first() or Deck.playable().select_related('commander', 'owner').order_by('?').first()


class QuickPlayView(View):
    """Um toque e o jogador ja esta na mesa: o deck de quick_deck contra um bot Medio com deck sorteado do grupo."""

    def get(self, request):
        return redirect('lobby_list')

    def post(self, request):
        from engine.bot.setup import ASKING, SoloError, create_solo_game, opening_hands
        from game.models import Game

        player = get_current_player(request)
        if not player:
            return redirect('login')
        # Toque duplo: a partida que acabou de nascer, nao outra igual
        fresh = Game.objects.filter(
            kind='solo', players__player=player, turn_number=1, created_at__gte=timezone.now() - timedelta(seconds=QUICK_REPEAT),
        ).exclude(status='finished').order_by('-created_at').first()
        if fresh:
            return redirect('game_play', game_id=fresh.id)
        deck = quick_deck(player)
        if deck is None:
            messages.error(request, 'Ainda não há deck pronto no grupo. Monte ou importe o primeiro.')
            return redirect('lobby_list')
        try:
            game = create_solo_game(player, deck, [{'level': DEFAULT_LEVEL, 'deck': None}], asking=ASKING)
        except SoloError as problem:
            messages.error(request, str(problem))
            return redirect('lobby_list')
        opening_hands(game)
        return redirect('game_play', game_id=game.id)
