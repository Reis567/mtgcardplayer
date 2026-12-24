from datetime import timedelta

from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from game.models import Game, GameAction, GamePlayer
from game.stats import deck_history
from game.tests import TableTestCase, log, make_card, make_deck, make_game, make_profile

from .models import DeckCard


def finish(game, winner=None):
    """Termina a partida com vencedor (ou sem, como o encerramento manual)."""
    if winner:
        GamePlayer.objects.filter(id=winner.id).update(has_won=True)
        GamePlayer.objects.filter(game=game).exclude(id=winner.id).update(is_alive=False, has_lost=True)
    Game.objects.filter(id=game.id).update(status='finished', winner=winner, finished_at=timezone.now())


def age(game, days, minutes=30):
    """Joga a partida para o passado, com a ultima jogada `minutes` depois do inicio."""
    start = timezone.now() - timedelta(days=days)
    Game.objects.filter(id=game.id).update(created_at=start)
    GameAction.objects.filter(game=game).update(timestamp=start + timedelta(minutes=minutes))


class DeckPageTests(TableTestCase):
    def setUp(self):
        self.ana = make_profile('Ana')
        self.bia = make_profile('Bia')
        self.caio = make_profile('Caio')
        self.green = make_deck(self.ana, 'Verde', commander=make_card('Comandante Verde', price_usd=12.5))
        self.blue = make_deck(self.bia, 'Azul', commander=make_card('Comandante Azul'))
        self.black = make_deck(self.caio, 'Preto', commander=make_card('Comandante Preto'))
        self.url = reverse('deck_detail', args=[self.green.id])

    def seed(self):
        """Da mais antiga para a mais nova: vitoria, derrota, sem resultado, vitoria (com a Bia pilotando), em andamento."""
        two = [(self.ana, self.green), (self.bia, self.blue)]
        three = [(self.ana, self.green), (self.bia, self.blue), (self.caio, self.black)]
        game, seats = make_game(two); finish(game, seats[0]); age(game, 6, minutes=60)
        game, seats = make_game(three); finish(game, seats[2]); age(game, 5, minutes=90)
        self.none, _ = make_game(two, lobby_name='Mesa parada'); finish(self.none); age(self.none, 4, minutes=10)
        game, seats = make_game([(self.bia, self.green), (self.caio, self.black)]); finish(game, seats[0]); age(game, 3, minutes=30)
        self.live, _ = make_game(two); age(self.live, 1, minutes=5)

    def test_precisa_do_codigo_da_mesa(self):
        self.assertEqual(self.client.get(self.url).status_code, 302)

    def test_deck_sem_partidas(self):
        self.login(self.ana)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['history']['totals']['games'], 0)
        self.assertContains(response, 'Ainda sem partidas')
        self.assertNotContains(response, 'Comandantes que enfrentou')

    def test_numeros_do_deck(self):
        self.seed()
        self.login(self.ana)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        history = response.context['history']
        totals = history['totals']
        self.assertEqual((totals['games'], totals['won'], totals['lost'], totals['none'], totals['live']), (5, 2, 1, 1, 1))
        # Sem resultado e em andamento ficam fora do aproveitamento: 2 vitorias em 3 decididas
        self.assertEqual(totals['rate'], 67)
        self.assertEqual(history['form'], ['won', 'none', 'lost', 'won'])
        self.assertEqual(history['time_average'], '47 min')    # 60, 90, 10 e 30 minutos

        versus = {row['commander'].name: row for row in history['versus']}
        self.assertEqual((versus['Comandante Azul']['games'], versus['Comandante Azul']['won'], versus['Comandante Azul']['their_wins']), (4, 1, 0))
        self.assertEqual((versus['Comandante Preto']['games'], versus['Comandante Preto']['won'], versus['Comandante Preto']['their_wins']), (2, 1, 1))
        self.assertEqual(history['versus'][0]['commander'].name, 'Comandante Azul')

        pilots = {row['player'].nickname: row for row in history['pilots']}
        self.assertEqual((pilots['Ana']['games'], pilots['Ana']['won']), (4, 1))
        self.assertEqual((pilots['Bia']['games'], pilots['Bia']['won']), (1, 1))

        self.assertContains(response, 'Comandantes que enfrentou')
        self.assertContains(response, 'Quem jogou com ele')
        self.assertContains(response, reverse('game_summary', args=[self.none.id]))
        self.assertContains(response, reverse('game_summary', args=[self.live.id]))
        self.assertContains(response, 'Mesa parada')
        self.assertContains(response, reverse('deck_analyzer', args=[self.green.id]))

    def test_paginas_do_historico(self):
        other = [(self.ana, self.green), (self.bia, self.blue)]
        for day in range(15):
            game, seats = make_game(other); finish(game, seats[day % 2]); age(game, day + 1)
        self.login(self.ana)
        first = self.client.get(self.url)
        self.assertFalse(first.context['open_matches'])
        self.assertEqual(len(first.context['match_page'].object_list), 12)
        second = self.client.get(self.url, {'partidas': '2'})
        self.assertTrue(second.context['open_matches'])
        self.assertEqual(len(second.context['match_page'].object_list), 3)
        self.assertEqual(self.client.get(self.url, {'partidas': 'abc'}).status_code, 200)
        self.assertEqual(self.client.get(self.url, {'partidas': '99'}).status_code, 200)

    def test_mesmo_deck_em_dois_assentos(self):
        game, seats = make_game([(self.ana, self.green), (self.bia, self.green), (self.caio, self.black)])
        finish(game, seats[1])
        history = deck_history(self.green)
        self.assertEqual((history['totals']['games'], history['totals']['won'], history['totals']['lost']), (2, 1, 1))
        self.assertEqual([seat.table_size for seat in history['seats']], [3, 3])

    def test_poucas_consultas_com_muitas_partidas(self):
        other = [(self.ana, self.green), (self.bia, self.blue), (self.caio, self.black)]
        for day in range(30):
            game, seats = make_game(other); finish(game, seats[day % 3]); age(game, day + 1)
        with self.assertNumQueries(3):
            deck_history(self.green)

        # A pagina inteira tambem nao cresce com o numero de partidas
        self.login(self.ana)
        url = self.url + '?partidas=1'
        self.client.get(url)    # aquece o cache da ultima jogada
        with CaptureQueriesContext(connection) as few:
            self.client.get(url)
        for day in range(30, 50):
            game, seats = make_game(other); finish(game, seats[day % 3]); age(game, day + 1)
        self.client.get(url)
        with CaptureQueriesContext(connection) as many:
            self.client.get(url)
        self.assertEqual(len(many), len(few))
        self.assertLessEqual(len(many), 14)

    def test_preco_e_destaques(self):
        DeckCard.objects.create(deck=self.green, card=make_card('Carta cara', 'Artifact', cmc=2, price_usd=40, game_changer=True), quantity=1)
        DeckCard.objects.create(deck=self.green, card=make_card('Carta barata', 'Instant', cmc=1, price_usd=0.5), quantity=1)
        DeckCard.objects.create(deck=self.green, card=make_card('Sem preco', 'Sorcery', cmc=6), quantity=1)
        DeckCard.objects.create(deck=self.green, card=make_card('Forest', 'Basic Land - Forest', price_usd=3), quantity=30)
        self.login(self.ana)
        response = self.client.get(self.url)
        price = response.context['price']
        self.assertEqual(price['total'], 'US$ 53,00')         # 12,50 + 40 + 0,50; terreno basico nao entra
        self.assertEqual(price['unknown'], 1)
        self.assertEqual(price['top'][0]['card'].name, 'Carta cara')
        self.assertEqual(response.context['game_changers'], ['Carta cara'])
        self.assertEqual(response.context['avg_cmc'], '3,00')
        self.assertContains(response, 'Game Changers')

    def test_deck_sem_preco_conhecido(self):
        self.login(self.bia)
        response = self.client.get(reverse('deck_detail', args=[self.blue.id]))
        self.assertIsNone(response.context['price'])
        self.assertNotContains(response, 'Preço estimado')

    def test_deck_excluido_continua_abrindo(self):
        self.seed()
        self.assertEqual(self.green.remove(), 'archived')
        self.login(self.caio)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['history']['totals']['games'], 5)
        self.assertFalse(response.context['is_owner'])
        self.assertContains(response, 'Excluído pelo dono')
        self.assertNotContains(response, 'Levar para a mesa')

    def play(self, game, seats, turns, cards, cast=True):
        """Partida com vencedor em que o assento 0 comeca, conjura o comandante no seu turno `turns` e baixa `cards`."""
        seat = seats[0]
        log(game, seat, 'starting_player', 'sorteio', {'seat': 0, 'roll': 20, 'player': seat.player.nickname})
        for turn in range(2, turns * len(seats) + 1):
            log(game, seats[(turn - 1) % len(seats)], 'turn_change', f'Turno {turn} - {seats[(turn - 1) % len(seats)].player.nickname}', turn=turn)
        last = turns * len(seats)
        if cast:
            log(game, seat, 'zone_change', 'conjurou', {'card': 'Comandante Verde', 'from': 'command', 'to': 'battlefield'}, turn=last)
        for name in cards:
            log(game, seat, 'zone_change', 'baixou', {'card': name, 'from': 'hand', 'to': 'battlefield'}, turn=last)
        log(game, seat, 'draw', 'comprou', {'card': 'Carta Comprada'}, turn=last)
        Game.objects.filter(id=game.id).update(turn_number=last)
        finish(game, seat)

    def list_cards(self):
        for name, type_line in (('Elfo', 'Creature'), ('Anel', 'Artifact'), ('Carta Comprada', 'Instant'),
                                ('Carta Parada', 'Sorcery'), ('Bosque Duplo', 'Land'), ('Forest', 'Basic Land')):
            DeckCard.objects.create(deck=self.green, card=make_card(name, type_line=type_line), quantity=1)

    def test_analises_do_deck(self):
        self.list_cards()
        two = [(self.ana, self.green), (self.bia, self.blue)]
        game, seats = make_game(two); self.play(game, seats, 2, ['Elfo', 'Anel', 'Bosque Duplo', 'Carta de Outro Deck'])
        game, seats = make_game(two); self.play(game, seats, 4, ['Elfo'], cast=False)
        self.login(self.ana)
        response = self.client.get(self.url + '?partidas=1')
        self.assertEqual(response.status_code, 200)
        insights = response.context['insights']
        self.assertEqual((insights['games'], insights['solid'], insights['placed']), (2, False, 2))
        commander = insights['commander']
        # Conjurado numa das duas partidas, no 2º turno do proprio jogador
        self.assertEqual((commander['cast_total'], commander['turn_list'], commander['never'], commander['turn_solid']),
                         (1, [2], 1, False))
        # Terreno e carta que nao e da lista ficam fora; o comandante tambem
        self.assertEqual([(card['name'], card['times'], card['games']) for card in insights['cards']],
                         [('Elfo', 2, 2), ('Anel', 1, 1)])
        # Lista: 5 sem o terreno basico, mais o comandante; "Carta Parada" nunca apareceu
        self.assertEqual((insights['appeared'], insights['listed']), (5, 6))
        self.assertEqual(insights['unseen'], [])      # com 2 partidas a lista ainda nao e mostrada
        self.assertContains(response, 'no 2º turno do jogador')
        self.assertNotContains(response, 'Nunca apareceram')
        self.assertNotContains(response, '<span>colocação média</span>')
        self.assertContains(response, 'este deck ficou em 1º nas duas')

        game, seats = make_game(two); self.play(game, seats, 3, ['Anel'])
        response = self.client.get(self.url + '?partidas=1')
        insights = response.context['insights']
        self.assertEqual((insights['games'], insights['solid'], insights['unseen']), (3, True, ['Carta Parada']))
        self.assertEqual(insights['commander']['turn_list'], [2, 3])
        self.assertContains(response, 'Nunca apareceram em 3 partidas (1)')

    def test_deck_sem_partida_com_vencedor_nao_mostra_analises(self):
        game, _seats = make_game([(self.ana, self.green), (self.bia, self.blue)])
        finish(game)
        self.login(self.ana)
        response = self.client.get(self.url + '?partidas=1')
        self.assertEqual(response.context['insights'], {'games': 0})
        self.assertNotContains(response, 'id="analises"')
