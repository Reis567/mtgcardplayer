"""NOITE: "Jogar agora", lugar guardado e mesa equilibrada."""
import uuid
from unittest import mock

from django.urls import reverse

from cards.models import Card
from combos.models import Combo, ComboCard
from decks.models import DeckCard
from engine.bot.tests import make_deck
from game.models import Game
from game.tests import TableTestCase, make_card, make_game, make_profile

from . import balance
from .models import Lobby, LobbyPlayer
from .solo import quick_deck


class QuickPlayTests(TableTestCase):
    def setUp(self):
        self.ana, self.bia, self.novo = (make_profile(name) for name in ('Ana', 'Bia', 'Novo'))
        self.url = reverse('quick_play')

    def test_perfil_sem_deck_cai_na_mesa_com_o_deck_mais_jogado_do_grupo(self):
        deck = make_deck(self.ana, 'Deck da Ana')
        make_deck(self.bia, 'Deck da Bia')
        game, _ = make_game([(self.ana, deck)])
        Game.objects.filter(id=game.id).update(status='finished')
        self.login(self.novo)
        self.assertContains(self.client.get(reverse('lobby_list')), 'Você com Deck da Ana, de Ana, contra um bot Médio')
        response = self.client.post(self.url)
        game = Game.objects.get(kind='solo')
        self.assertRedirects(response, reverse('game_play', args=[game.id]), fetch_redirect_response=False)
        seats = list(game.players.select_related('player', 'deck').order_by('seat_position'))
        self.assertEqual([seat.player.bot_level for seat in seats], ['', 'medio'])
        self.assertEqual((seats[0].player, seats[0].deck), (self.novo, deck))
        self.assertEqual(game.status, 'active')
        self.assertEqual(Game.objects.counted().filter(players__player=self.novo).count(), 0)

    def test_quem_tem_deck_joga_com_o_seu(self):
        make_deck(self.bia, 'Deck da Bia')
        mine = make_deck(self.ana, 'Deck da Ana')
        self.assertEqual(quick_deck(self.ana), mine)

    def test_toque_duplo_nao_abre_duas_partidas(self):
        make_deck(self.ana, 'Deck da Ana')
        self.login(self.ana)
        first, second = self.client.post(self.url), self.client.post(self.url)
        self.assertEqual(first['Location'], second['Location'])
        self.assertEqual(Game.objects.filter(kind='solo').count(), 1)

    def test_sem_deck_nenhum_o_inicio_nao_oferece_e_o_pedido_volta(self):
        self.login(self.novo)
        self.assertNotContains(self.client.get(reverse('lobby_list')), 'Jogar agora')
        self.assertRedirects(self.client.post(self.url), reverse('lobby_list'))
        self.assertFalse(Game.objects.exists())

    def test_abrir_o_endereco_nao_cria_partida(self):
        make_deck(self.ana, 'Deck da Ana')
        self.login(self.ana)
        self.assertRedirects(self.client.get(self.url), reverse('lobby_list'))
        self.assertFalse(Game.objects.exists())


class BalanceTests(TableTestCase):
    def setUp(self):
        from combos import data
        balance._kept.clear()
        data.forget()
        self.addCleanup(data.forget)
        self.ana, self.bia, self.caio = (make_profile(name) for name in ('Ana', 'Bia', 'Caio'))
        self.changers = [make_card('Forte %d' % n, cmc=4) for n in range(5)]
        Card.objects.filter(pk__in=[card.pk for card in self.changers]).update(game_changer=True)
        self.a, self.b, self.c = make_deck(self.ana, 'A'), make_deck(self.bia, 'B'), make_deck(self.caio, 'C')
        self.lobby = Lobby.objects.create(name='Sala')
        for position, (player, deck) in enumerate(((self.ana, self.a), (self.bia, self.b), (self.caio, self.c))):
            LobbyPlayer.objects.create(lobby=self.lobby, player=player, deck=deck, seat_position=position)
        self.url = reverse('lobby_balance', args=[self.lobby.pk])

    def strong(self, deck, count):
        for card in self.changers[:count]:
            DeckCard.objects.create(deck=deck, card=card, quantity=1)

    def test_diz_quem_destoa_com_os_numeros_contados(self):
        self.strong(self.a, 5)
        self.strong(self.b, 1)
        self.login(self.caio)
        table = self.client.get(self.url).json()['table']
        self.assertEqual(table['line'], 'O deck de Ana, Chefe de A, destoa: 5 Game Changers (os outros: 0 e 1).')
        self.assertEqual(table['odd'], str(self.ana.pk))
        self.assertEqual([row['cells'][0] for row in table['rows']],
                         [{'text': '5', 'far': True}, {'text': '1', 'far': False}, {'text': '0', 'far': False}])
        self.assertNotIn('Forte', str(table))            # so contagem: nenhuma carta da lista de ninguem

    def test_decks_parecidos_e_diferenca_pequena_nao_acusam_ninguem(self):
        self.strong(self.a, 2)
        line = balance.table(self.lobby)['line']
        self.assertTrue(line.startswith('Nenhum deck destoa: Game Changers de 0 a 2'), line)

    def test_o_que_a_instalacao_nao_tem_nao_aparece(self):
        Card.objects.update(game_changer=False)
        with mock.patch.dict('sys.modules', {'cards.funcoes': None}):
            columns = balance.table(self.lobby)['columns']
        self.assertEqual(columns, ['Custo médio'])

    def test_aceleracao_vem_da_regua_unica_quando_ela_existe(self):
        import cards
        ruler = mock.Mock()
        ruler.contar.side_effect = lambda rows: {'ramp': 12 if rows[0][0] else 0}
        with mock.patch.dict('sys.modules', {'cards.funcoes': ruler}), mock.patch.object(cards, 'funcoes', ruler, create=True):
            table = balance.table(self.lobby)
        self.assertIn('Aceleração', table['columns'])
        self.assertEqual(table['rows'][0]['cells'][-1]['text'], '12')

    def test_combos_completos(self):
        from combos import data
        pieces = [make_card('Peça %d' % n, cmc=4, oracle_id=uuid.uuid4()) for n in range(4)]
        for number in range(2):
            combo = Combo.objects.create(spell_id='c%d' % number, size=2, digest='x')
            for card in pieces[number * 2:number * 2 + 2]:
                ComboCard.objects.create(combo=combo, oracle_id=card.oracle_id, name=card.name)
                DeckCard.objects.create(deck=self.b, card=card)
        data.forget()
        line = balance.table(self.lobby)['line']
        self.assertEqual(line, 'O deck de Bia, Chefe de B, destoa: 2 combos completos (os outros: 0 e 0).')

    def test_so_quem_esta_sentado_ve_e_um_deck_so_nao_mostra_nada(self):
        self.login(make_profile('Duda'))
        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.assertEqual(self.client.get(self.url + '?perto=1').status_code, 403)
        self.lobby.players.filter(player__in=[self.bia, self.caio]).update(deck=None)
        self.assertIsNone(balance.table(self.lobby))

    def test_acha_um_deck_meu_mais_perto(self):
        self.strong(self.a, 5)
        calm = make_deck(self.ana, 'Calmo')
        make_deck(self.bia, 'Outro da Bia')
        self.login(self.ana)
        data = self.client.get(self.url + '?perto=1').json()
        self.assertEqual((data['deck']['id'], data['current']), (str(calm.pk), False))
        self.assertIn('Calmo fica mais perto dos outros: 0 Game Changers', data['line'])
        self.login(self.caio)
        self.lobby.players.filter(player=self.ana).update(deck=calm)
        self.assertTrue(self.client.get(self.url + '?perto=1').json()['current'])

    def test_muitos_decks_a_conta_inteira_so_nos_mais_proximos(self):
        self.strong(self.a, 5)
        for number in range(12):
            make_deck(self.ana, 'D%02d' % number)
        with mock.patch.object(balance, 'facts', wraps=balance.facts) as counted:
            self.assertFalse(balance.nearest(self.lobby, self.ana)['current'])
        self.assertLessEqual(len({call.args[0].pk for call in counted.call_args_list}), balance.CLOSE_LOOK + 3)

    def test_sem_deck_proprio_ou_sem_deck_dos_outros_explica(self):
        self.login(self.ana)
        self.lobby.players.exclude(player=self.ana).update(deck=None)
        response = self.client.get(self.url + '?perto=1')
        self.assertEqual((response.status_code, response.json()['error']), (409, 'Ninguém mais escolheu o deck ainda.'))
