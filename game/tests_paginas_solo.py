"""PAGINAS: o entorno da partida contra a maquina, fora da mesa.

A partida e criada pelo caminho de verdade (engine.bot.setup.create_solo_game): mesa 'solo',
humano no assento 0, bots nos seguintes, com os decks de quem for sorteado.
"""
import random
from datetime import timedelta

from django.urls import reverse
from django.utils import timezone

from accounts.models import PlayerProfile
from engine.bot import seats as bot_seats
from engine.bot import setup
from engine.bot.tests import make_deck
from game import history, insights
from game.models import Game, GamePlayer
from game.stats import deck_history, player_history
from game.tests import TableTestCase, make_game, make_profile
from lobby.models import Lobby
from lobby.views import watchable_games


def finish(game, winner=None):
    if winner is not None:
        GamePlayer.objects.filter(id=winner.id).update(has_won=True)
        GamePlayer.objects.filter(game=game).exclude(id=winner.id).update(is_alive=False, has_lost=True)
    Game.objects.filter(id=game.id).update(status='finished', winner=winner, finished_at=timezone.now())
    Lobby.objects.filter(game=game).update(status='finished')
    game.refresh_from_db()


class SoloBase(TableTestCase):
    levels = ('medio', 'hard')

    def setUp(self):
        insights._digest_cache.clear()
        insights._group_cache.clear()
        bot_seats._bot_gp.clear()
        self.ana, self.bia = make_profile('Ana'), make_profile('Bia')
        self.deck_a = make_deck(self.ana, 'Deck da Ana')
        self.deck_b = make_deck(self.bia, 'Deck da Bia')

    def solo(self, player=None, deck=None, levels=None, bot_deck=None):
        player = player or self.ana
        game = setup.create_solo_game(
            player, deck or self.deck_a,
            [{'level': level, 'deck': bot_deck or self.deck_b} for level in (levels or self.levels)],
            rng=random.Random(3))
        return game

    def seat(self, game, position=0):
        return GamePlayer.objects.select_related('player').get(game=game, seat_position=position)


class SoloDoesNotCountTests(SoloBase):
    """Item 2: partida 'solo' fora de historico e estatistica de todo mundo."""

    def setUp(self):
        super().setUp()
        # Uma partida de verdade entre Ana e Bia (Bia ganhou) e uma solo que a Ana ganhou
        self.real, seats = make_game([(self.ana, self.deck_a), (self.bia, self.deck_b)], lobby_name='Mesa de verdade')
        finish(self.real, seats[1])
        self.game = self.solo()
        finish(self.game, self.seat(self.game))

    def test_o_filtro_unico_deixa_a_solo_de_fora(self):
        self.assertEqual(list(Game.objects.counted()), [self.real])
        self.assertEqual(set(GamePlayer.objects.counted().values_list('game_id', flat=True)), {self.real.id})
        self.assertFalse(self.game.counts_for_history)
        self.assertEqual(history.kind_tag('solo')['label'], 'Contra a máquina')

    def test_perfil_do_jogador_nao_soma_a_solo(self):
        data = player_history(self.ana)
        self.assertEqual((data['totals']['games'], data['totals']['won'], data['totals']['lost']), (1, 0, 1))
        self.assertEqual([seat.game_id for seat in data['seats']], [self.real.id])
        self.assertEqual([row['player'].nickname for row in data['rivals']], ['Bia'])
        self.assertEqual(data['off_record'], 0)      # solo encerrada nao e "tirada do historico"
        self.login(self.ana)
        response = self.client.get(reverse('profile_detail', args=[self.ana.slug]))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, str(self.game.id))
        self.assertNotContains(response, 'Bot Médio')

    def test_deck_do_jogador_e_deck_que_o_bot_usou_nao_ganham_partida(self):
        mine = deck_history(self.deck_a)
        used_by_bot = deck_history(self.deck_b)
        self.assertEqual(mine['totals']['games'], 1)
        self.assertEqual(mine['totals']['won'], 0)
        self.assertEqual(used_by_bot['totals']['games'], 1)      # so a da Bia na mesa de verdade
        self.assertEqual(used_by_bot['totals']['won'], 1)
        self.login(self.bia)
        response = self.client.get(reverse('deck_detail', args=[self.deck_b.id]))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'Bot Médio')
        self.assertNotContains(response, 'Bot Hard')

    def test_placar_ultimas_partidas_e_grupo_ignoram_a_solo(self):
        self.login(self.ana)
        response = self.client.get(reverse('lobby_list'))
        rows = {row.nickname: (row.played, row.won) for row in response.context['ranking']}
        self.assertEqual(rows, {'Ana': (1, 0), 'Bia': (1, 1)})
        self.assertEqual([game.id for game in response.context['recent_games']], [self.real.id])
        overview = insights.group_overview()
        self.assertEqual(overview['counts']['done'], 1)
        self.assertEqual({person['player'].nickname: person['games'] for person in overview['ranking']},
                         {'Ana': 1, 'Bia': 1})
        self.assertEqual(sum(entry['games'] for entry in overview['commanders']), 2)

    def test_cartas_e_medias_do_grupo_nao_leem_a_solo(self):
        averages = insights.group_averages()
        self.assertEqual(averages['games'], 1)
        self.assertEqual(list(insights.digests([self.real, self.game], {})), [self.real.id])

    def test_solo_nao_tem_tirar_do_historico_nem_entra_na_faxina(self):
        self.assertFalse(history.can_remove(self.game, self.seat(self.game)))
        ok, _ = history.remove_from_history(self.game, self.ana)
        self.assertFalse(ok)
        Game.objects.filter(id=self.game.id).update(created_at=timezone.now() - timedelta(days=9),
                                                    finished_at=timezone.now() - timedelta(days=9))
        history.purge_finished_tests()
        self.assertTrue(Game.objects.filter(id=self.game.id, kind='solo').exists())


class SoloHomeTests(SoloBase):
    """Item 2: no inicio, a solo em andamento e so de quem joga, como "Continuar contra a maquina"."""

    def test_a_propria_aparece_como_continuar_contra_a_maquina(self):
        game = self.solo()
        self.login(self.ana)
        response = self.client.get(reverse('lobby_list'))
        self.assertEqual([seat.game_id for seat in response.context['solo_seats']], [game.id])
        self.assertEqual(response.context['table_seats'], [])
        self.assertContains(response, 'Continuar contra a máquina')
        self.assertContains(response, 'Contra Bot Médio e Bot Hard')
        self.assertContains(response, 'data-solo-game="%s"' % game.id)
        self.assertNotContains(response, 'em andamento</div>')     # sem o titulo das mesas: so ha a solo
        self.assertEqual(response.context['watch_games'], [])

    def test_mesa_de_verdade_e_solo_ficam_em_blocos_separados(self):
        real, _ = make_game([(self.ana, self.deck_a), (self.bia, self.deck_b)], lobby_name='Mesa de verdade')
        game = self.solo(levels=('noob',))
        self.login(self.ana)
        response = self.client.get(reverse('lobby_list'))
        self.assertEqual([seat.game_id for seat in response.context['table_seats']], [real.id])
        self.assertEqual([seat.game_id for seat in response.context['solo_seats']], [game.id])
        self.assertContains(response, 'Você tem uma partida em andamento')
        self.assertContains(response, 'Contra Bot Noob')

    def test_os_outros_nao_veem_a_solo_alheia_no_inicio(self):
        game = self.solo()
        self.assertEqual(watchable_games(self.bia), [])
        self.login(self.bia)
        response = self.client.get(reverse('lobby_list'))
        self.assertEqual(response.context['watch_games'], [])
        self.assertEqual(response.context['my_seats'], [])
        self.assertEqual(response.context['lobbies'], [])       # a mesa 'solo' nao e sala para entrar
        self.assertNotContains(response, str(game.id))
        self.assertNotContains(response, 'Continuar contra a máquina')

    def test_solo_encerrada_some_do_inicio(self):
        game = self.solo()
        finish(game)
        self.login(self.ana)
        response = self.client.get(reverse('lobby_list'))
        self.assertEqual(response.context['solo_seats'], [])
        self.assertNotContains(response, 'Continuar contra a máquina')

    def test_perfil_mostra_a_solo_em_andamento_so_para_o_dono(self):
        game = self.solo()
        url = reverse('profile_detail', args=[self.ana.slug])
        self.login(self.ana)
        mine = self.client.get(url)
        self.assertEqual([seat.game_id for seat in mine.context['history']['live']], [game.id])
        self.assertContains(mine, 'Contra a máquina')
        self.login(self.bia)
        theirs = self.client.get(url)
        self.assertEqual(theirs.context['history']['live'], [])
        self.assertNotContains(theirs, str(game.id))


class SoloIsPrivateTests(SoloBase):
    """Item 2: ninguem entra nem assiste a partida solo de outro jogador."""

    def setUp(self):
        super().setUp()
        self.game = self.solo()

    def refused(self, response):
        self.assertRedirects(response, reverse('lobby_list'), fetch_redirect_response=False)
        page = self.client.get(reverse('lobby_list'))
        self.assertContains(page, 'Essa partida contra a máquina é de outro jogador.')

    def test_mesa_resumo_e_replay_recusam_quem_nao_joga(self):
        self.login(self.bia)
        for name in ('game_play', 'game_summary', 'game_replay'):
            with self.subTest(pagina=name):
                self.refused(self.client.get(reverse(name, args=[self.game.id])))

    def test_depois_de_encerrada_continua_fechada_para_os_outros(self):
        finish(self.game, self.seat(self.game))
        self.login(self.bia)
        for name in ('game_play', 'game_summary', 'game_replay'):
            with self.subTest(pagina=name):
                self.refused(self.client.get(reverse(name, args=[self.game.id])))

    def test_quem_joga_abre_as_tres_paginas(self):
        self.login(self.ana)
        for name in ('game_play', 'game_summary', 'game_replay'):
            with self.subTest(pagina=name):
                self.assertEqual(self.client.get(reverse(name, args=[self.game.id])).status_code, 200)

    def test_sala_da_partida_solo_nao_senta_ninguem(self):
        lobby = Lobby.objects.get(game=self.game)
        self.login(self.bia)
        response = self.client.get(reverse('lobby_detail', args=[lobby.id]))
        self.assertEqual(response.status_code, 302)
        self.assertFalse(lobby.players.filter(player=self.bia).exists())
        self.assertFalse(GamePlayer.objects.filter(game=self.game, player=self.bia).exists())
        # e fechar pela pagina tambem nao: so quem joga encerra
        self.client.post(reverse('game_close', args=[self.game.id]))
        self.game.refresh_from_db()
        self.assertEqual(self.game.status, 'active')

    def test_partida_normal_continua_aberta_para_assistir(self):
        real, _ = make_game([(self.ana, self.deck_a)], lobby_name='Mesa de verdade')
        self.login(self.bia)
        response = self.client.get(reverse('game_play', args=[real.id]))
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context['is_spectator'])
        self.assertEqual([game.id for game in watchable_games(self.bia)], [real.id])

    def test_conexao_da_mesa_recusa_espectador_em_partida_solo(self):
        from asgiref.sync import async_to_sync
        from realtime.consumers import GameConsumer

        def watcher(game, profile):
            consumer = GameConsumer()
            consumer.game_id = str(game.id)
            consumer.player_id = str(profile.id)
            return async_to_sync(consumer.get_watcher)()

        real, _ = make_game([(self.ana, self.deck_a)])
        self.assertIsNone(watcher(self.game, self.bia))
        self.assertEqual(watcher(real, self.bia), {'id': str(self.bia.id), 'name': 'Bia'})
