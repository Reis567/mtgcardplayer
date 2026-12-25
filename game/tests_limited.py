"""MESA-LIMITADA: deck de draft, partida 1x1 de 20 de vida e o aviso do fim (game/limited.py)."""
from datetime import timedelta
from unittest import mock

from django.db import IntegrityError, transaction
from django.test import TransactionTestCase
from django.utils import timezone

from accounts.models import PlayerProfile
from cards.models import Card
from decks.limited import LimitedDeckError, check_limited, save_limited_deck
from decks.models import Deck, DeckCard
from game import limited
from game.models import Game, GameFinish, GameObject


def card(name, type_line='Creature — Bear', cost='{1}{G}', cmc=2, colors='G', power='2', toughness='2', text=''):
    land = 'Land' in type_line
    return Card.objects.get_or_create(name=name, defaults={
        'scryfall_id': __import__('uuid').uuid4(), 'type_line': type_line, 'mana_cost': '' if land else cost, 'cmc': 0 if land else cmc,
        'colors': '' if land else colors, 'color_identity': colors, 'oracle_text': text,
        'power': None if land else power, 'toughness': None if land else toughness})[0]


def limited_deck(player, name='Verde', extra=(), total=40):
    bear, forest = card('Urso de Teste'), card('Forest', 'Basic Land — Forest', text='({T}: Add {G}.)')
    others = sum(quantity for _card, quantity in extra)
    return save_limited_deck(player, name, [(forest, 17), (bear, total - 17 - others), *extra], [(card('Reserva'), 3)])


def person(name, **extra):
    return PlayerProfile.objects.create(nickname=name, **extra)


class LimitedBase(TransactionTestCase):
    def setUp(self):
        self.calls = []
        patcher = mock.patch.object(limited, '_callbacks', [lambda game: self.calls.append((game.id, game.winner and game.winner.seat_position))])
        patcher.start()
        self.addCleanup(patcher.stop)
        self.ana, self.bia = person('Ana'), person('Bia')
        self.deck_a, self.deck_b = limited_deck(self.ana), limited_deck(self.bia)

    def game(self, first_seat=0, entries=None, **extra):
        return limited.create_match_game(
            entries or [(self.ana, self.deck_a), (self.bia, self.deck_b)], best_of=3, game_number=1, first_seat=first_seat, **extra)


class LimitedDeckTests(LimitedBase):
    def test_grava_sem_comandante_e_com_sideboard(self):
        deck = self.deck_a
        self.assertEqual((deck.format, deck.commander_id, deck.is_valid, deck.color_identity), ('limited', None, True, 'G'))
        self.assertEqual(deck.card_count(), 40)
        self.assertEqual(deck.board_cards(DeckCard.SIDEBOARD).count(), 1)

    def test_minimo_de_quarenta_e_copias_a_vontade(self):
        bear = card('Urso de Teste')
        self.assertEqual(check_limited([(bear, 40)]), [])
        self.assertEqual(check_limited([(bear, 30), (bear, 9)]), ['O deck tem 39 de 40 cartas: falta 1.'])
        self.assertFalse(limited_deck(self.ana, total=38).is_valid)

    def test_regravar_troca_as_duas_listas_do_mesmo_deck(self):
        bear, spare = card('Urso de Teste'), card('Reserva')
        again = save_limited_deck(self.ana, 'Novo', [(bear, 20), (bear, 17), (spare, 3)], [], deck=self.deck_a)
        self.assertEqual(again.pk, self.deck_a.pk)
        self.assertEqual({row.card.name: row.quantity for row in again.all_cards.all()}, {'Urso de Teste': 37, 'Reserva': 3})

    def test_deck_de_outro_ou_de_commander_nao_e_regravado(self):
        with self.assertRaises(LimitedDeckError):
            save_limited_deck(self.bia, 'x', [], [], deck=self.deck_a)

    def test_so_o_limitado_fica_sem_comandante(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            Deck.objects.create(owner=self.ana, name='Sem comandante')

    def test_fora_das_listas_de_commander(self):
        self.assertFalse(Deck.visible().exists())
        self.assertFalse(Deck.commanders().exists())


class LimitedGameTests(LimitedBase):
    def test_partida_nasce_pronta(self):
        game = self.game(first_seat=1, source={'match': 7, 'tournament': 3})
        self.assertEqual((game.kind, game.format, game.status, game.active_player_seat, game.turn_number),
                         ('draft', 'limited', 'active', 1, 1))
        self.assertEqual([gp.life for gp in game.players.all()], [20, 20])
        self.assertFalse(GameObject.objects.filter(game=game, zone='command').exists())
        self.assertFalse(GameObject.objects.filter(game=game, is_commander=True).exists())
        for gp in game.players.all():
            self.assertEqual(GameObject.objects.filter(owner=gp, zone='hand').count(), 7)
            self.assertEqual(GameObject.objects.filter(owner=gp, zone='library').count(), 33)
        self.assertEqual(limited.match_of(game), {'match': 7, 'tournament': 3, 'best_of': 3, 'game_number': 1})
        self.assertEqual(game.table_state['steady'], {'turn': 1, 'ids': []})
        self.assertFalse(Game.objects.counted().exists())

    def test_recusa_entrada_errada(self):
        short = limited_deck(self.bia, total=39)
        for entries in ([(self.ana, self.deck_a)], [(self.ana, self.deck_a), (self.ana, self.deck_a)],
                        [(self.ana, self.deck_a), (self.bia, short)], [(self.ana, self.deck_a), (self.bia, None)]):
            with self.assertRaises(limited.LimitedError):
                self.game(entries=entries)
        self.assertFalse(Game.objects.exists())


class FinishTests(LimitedBase):
    def end(self, game, winner_seat):
        won = game.players.get(seat_position=winner_seat)
        game.winner, game.status, game.finished_at = won, 'finished', timezone.now()
        game.save()

    def due(self, game):
        GameFinish.objects.filter(game=game).update(due_at=timezone.now() - timedelta(seconds=1))

    def test_golpe_final_espera_o_prazo_e_avisa_uma_vez(self):
        game = self.game()
        self.end(game, 1)
        self.assertEqual(self.calls, [])
        self.assertFalse(limited.deliver(game.id))
        self.due(game)
        self.assertTrue(limited.sealed(game))
        self.assertTrue(limited.deliver(game.id))
        self.assertFalse(limited.deliver(game.id))
        self.assertEqual(limited.settle_due(), 0)
        self.assertEqual(self.calls, [(game.id, 1)])

    def test_golpe_desfeito_nao_avisa_e_o_segundo_fim_avisa(self):
        game = self.game()
        self.end(game, 1)
        game.winner, game.status, game.finished_at = None, 'active', None
        game.save()
        self.assertFalse(GameFinish.objects.exists())
        self.end(game, 0)
        self.due(game)
        limited.settle_due()
        self.assertEqual(self.calls, [(game.id, 0)])

    def test_finish_por_fora_vale_na_hora(self):
        game = self.game()
        self.assertTrue(limited.finish(game, self.bia))
        self.assertFalse(limited.finish(game, self.ana))
        self.assertEqual(self.calls, [(game.id, 1)])

    def test_empate(self):
        game = self.game()
        self.assertTrue(limited.finish(game, None, reason='draw'))
        self.assertEqual(self.calls, [(game.id, None)])

    def test_reinicio_no_meio_a_varredura_entrega(self):
        game = self.game()
        # O processo caiu entre gravar o fim e anotar: so a linha da partida ficou
        Game.objects.filter(id=game.id).update(status='finished', finished_at=timezone.now() - timedelta(minutes=5))
        self.assertEqual(limited.settle_due(), 1)
        self.assertEqual(self.calls, [(game.id, None)])

    def test_callback_que_falha_nao_deixa_metade_e_tenta_de_novo(self):
        game = self.game()

        def broken(_game):
            PlayerProfile.objects.create(nickname='Metade')
            raise RuntimeError('quebrou')
        with mock.patch.object(limited, '_callbacks', [broken]), self.assertLogs('game.limited', 'ERROR'):
            limited.finish(game, self.ana)
        self.assertFalse(PlayerProfile.objects.filter(nickname='Metade').exists())
        self.assertEqual(self.calls, [])
        self.due(game)
        self.assertEqual(limited.settle_due(), 1)
        self.assertEqual(self.calls, [(game.id, 0)])

    def test_simulada_nao_avisa(self):
        game = self.game(simulated=True)
        limited.finish(game, self.ana)
        self.assertEqual((limited.settle_due(), self.calls), (0, []))
