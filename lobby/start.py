"""Inicio de partida a partir de uma mesa.

Um unico caminho para o WebSocket e para o formulario: dois jogadores clicando
em "iniciar" no mesmo instante recebem a MESMA partida (antes, cada clique
criava uma e a mesa se dividia em duas).
"""
import random as rand
import threading

from django.db import transaction
from django.utils import timezone

_locks = {}
_locks_guard = threading.Lock()


def _lock_for(lobby_id):
    with _locks_guard:
        return _locks.setdefault(str(lobby_id), threading.Lock())


def start_game(lobby_id):
    """{'success': True, 'game_id': ...} ou {'success': False, 'error': ...}"""
    from lobby.models import Lobby
    from game.models import Game as GameModel
    from game.models import GamePlayer as GamePlayerModel
    from game.models import GameObject as GameObjectModel
    from game.models import GameAction as GameActionModel

    # O servico roda em um processo so: a trava garante um inicio por vez por mesa
    with _lock_for(lobby_id), transaction.atomic():
        lobby = Lobby.objects.filter(id=lobby_id).first()
        if lobby is None:
            return {'success': False, 'error': 'Essa mesa foi fechada. Volte para a lista e abra outra.'}

        # Alguem ja iniciou: todo mundo vai para a mesma partida
        if lobby.game_id:
            if lobby.game.status == 'finished':
                return {'success': False, 'error': 'A partida dessa mesa já foi encerrada. Abra outra mesa.'}
            return {'success': True, 'game_id': str(lobby.game_id)}

        if lobby.status != 'waiting' or not lobby.can_start():
            return {'success': False, 'error': 'Nem todos os jogadores estão prontos'}

        lobby.players.filter(reserved=True).delete()   # NOITE: quem confirmou e nao chegou fica de fora

        # Criar jogo
        # O tipo da mesa (normal, teste...) vai para a partida: e ele que decide se ela conta
        game_instance = GameModel.objects.create(status='setup', kind=lobby.kind)

        # Criar jogadores do jogo
        game_players = []
        for i, lp in enumerate(lobby.players.select_related('player', 'deck').all()):
            lp.seat_position = i
            lp.save()
            gp = GamePlayerModel.objects.create(
                game=game_instance,
                player=lp.player,
                deck=lp.deck,
                seat_position=i,
                life=40
            )
            game_players.append(gp)

        # Atualizar lobby
        lobby.game = game_instance
        lobby.status = 'in_game'
        lobby.started_at = timezone.now()
        lobby.save()

        # ========== SETUP GAME (inline) ==========
        for gp in game_players:
            player_deck = gp.deck

            # Comandante vai para zona de comando
            GameObjectModel.objects.create(
                game=game_instance,
                card=player_deck.commander,
                owner=gp,
                controller=gp,
                zone='command',
                is_commander=True
            )

            if player_deck.partner_commander:
                GameObjectModel.objects.create(
                    game=game_instance,
                    card=player_deck.partner_commander,
                    owner=gp,
                    controller=gp,
                    zone='command',
                    is_commander=True
                )

            # Uma entrada por copia fisica, embaralhadas juntas. (Embaralhar por
            # carta distinta deixaria as copias de um terreno basico em sequencia.)
            copies = [
                deck_card.card
                for deck_card in player_deck.cards.select_related('card').all()
                for _ in range(deck_card.quantity)
            ]
            rand.shuffle(copies)

            # As 7 primeiras sao a mao inicial
            GameObjectModel.objects.bulk_create([
                GameObjectModel(
                    game=game_instance,
                    card=card,
                    owner=gp,
                    controller=gp,
                    zone='hand' if position < 7 else 'library',
                    zone_position=position
                )
                for position, card in enumerate(copies)
            ])

        # Definir jogador ativo (aleatorio)
        player_count = len(game_players)
        game_instance.active_player_seat = rand.randint(0, player_count - 1)
        game_instance.turn_number = 1
        game_instance.current_phase = 'main1'
        game_instance.status = 'active'
        # Ninguem controlava nada antes do primeiro turno (enjoo de invocacao: engine/bot/view.newcomers)
        game_instance.table_state = {**(game_instance.table_state or {}), 'steady': {'turn': 1, 'ids': []}}
        game_instance.save()

        # Log de inicio
        GameActionModel.objects.create(
            game=game_instance,
            action_type='game_start',
            display_text='Partida iniciada!',
            turn_number=1,
            phase='main1'
        )
        # ========== FIM SETUP GAME ==========

        return {'success': True, 'game_id': str(game_instance.id)}
