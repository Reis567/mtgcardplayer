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
from engine.bot.tests import BotTableBase, make_deck
from game import history, insights
from game.models import Game, GamePlayer
from game.stats import deck_history, player_history
from game.tests import TableTestCase, make_game, make_profile
from game.views import SoloAgainView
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

    def test_solo_nao_tem_tirar_do_historico(self):
        self.assertFalse(history.can_remove(self.game, self.seat(self.game)))
        ok, _ = history.remove_from_history(self.game, self.ana)
        self.assertFalse(ok)
        self.assertEqual(Game.objects.get(id=self.game.id).kind, 'solo')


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
        self.assertEqual([seat.game_id for seat in mine.context['history']['solo_live']], [game.id])
        self.assertContains(mine, 'id="contra-a-maquina"')
        self.assertContains(mine, 'Contra Bot Médio e Bot Hard')
        self.login(self.bia)
        theirs = self.client.get(url)
        self.assertEqual(theirs.context['history']['live'], [])
        self.assertEqual(theirs.context['history']['solo_live'], [])
        self.assertNotContains(theirs, str(game.id))
        self.assertNotContains(theirs, 'id="contra-a-maquina"')

    def test_no_perfil_a_solo_fica_em_grupo_proprio_fora_do_em_andamento_das_mesas(self):
        # BOT-ENTORNO-2: a solo aberta nao entra na lista nem no numero de "em andamento"
        real, _ = make_game([(self.ana, self.deck_a), (self.bia, self.deck_b)], lobby_name='Mesa de verdade')
        url = reverse('profile_detail', args=[self.ana.slug])
        self.login(self.ana)
        before = self.client.get(url)
        game = self.solo()
        after = self.client.get(url)
        for response in (before, after):
            self.assertEqual([seat.game_id for seat in response.context['history']['live']], [real.id])
            self.assertEqual(response.context['totals']['live'], 1)
        self.assertEqual(before.context['history']['solo_live'], [])
        self.assertEqual([seat.game_id for seat in after.context['history']['solo_live']], [game.id])
        self.assertContains(after, '<span class="chip chip-moss">1</span>')       # o numero das mesas nao mudou
        self.assertContains(after, '1 em aberto')
        self.assertContains(after, 'data-confirm-title="Encerrar esta partida contra a máquina?"')

    def test_a_solo_nao_gasta_as_vagas_das_mesas_no_inicio_e_tem_limite_proprio(self):
        # BOT-ENTORNO-2: quem tem quatro ou mais mesas de gente continua vendo as quatro
        from lobby.views import HOME_LIVE_GAMES, HOME_SOLO_GAMES
        reals = [make_game([(self.ana, self.deck_a), (self.bia, self.deck_b)], lobby_name='Mesa %d' % number)[0]
                 for number in range(HOME_LIVE_GAMES)]
        self.login(self.ana)
        before = self.client.get(reverse('lobby_list'))
        solos = [self.solo(levels=('noob',)) for _ in range(HOME_SOLO_GAMES + 1)]
        after = self.client.get(reverse('lobby_list'))
        shown = {seat.game_id for seat in after.context['table_seats']}
        self.assertEqual(shown, {game.id for game in reals})
        self.assertEqual(shown, {seat.game_id for seat in before.context['table_seats']})
        self.assertFalse(after.context['more_live'])
        self.assertNotContains(after, 'Há mais partidas em andamento')
        # As duas mais recentes contra a maquina, e o caminho para as outras
        self.assertEqual(len(after.context['solo_seats']), HOME_SOLO_GAMES)
        self.assertTrue({seat.game_id for seat in after.context['solo_seats']} <= {game.id for game in solos})
        self.assertTrue(after.context['more_solo'])
        self.assertContains(after, 'id="soloMore"')
        self.assertContains(after, '%s#contra-a-maquina' % reverse('profile_detail', args=[self.ana.slug]))
        self.assertFalse(before.context['more_solo'])
        self.assertNotContains(before, 'id="soloMore"')

    def test_muitas_mesas_continuam_com_o_ver_todas_delas_sem_a_solo_na_conta(self):
        from lobby.views import HOME_LIVE_GAMES
        for number in range(HOME_LIVE_GAMES + 1):
            make_game([(self.ana, self.deck_a), (self.bia, self.deck_b)], lobby_name='Mesa %d' % number)
        game = self.solo(levels=('noob',))
        self.login(self.ana)
        response = self.client.get(reverse('lobby_list'))
        self.assertEqual(len(response.context['table_seats']), HOME_LIVE_GAMES)
        self.assertTrue(response.context['more_live'])
        self.assertEqual([seat.game_id for seat in response.context['solo_seats']], [game.id])
        self.assertFalse(response.context['more_solo'])
        self.assertContains(response, 'Há mais partidas em andamento')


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


class SoloSummaryTests(SoloBase):
    """Item 3: o resumo da partida contra a maquina e o "Jogar de novo"."""

    def setUp(self):
        super().setUp()
        self.game = self.solo()
        self.url = reverse('game_summary', args=[self.game.id])
        self.again = reverse('game_solo_again', args=[self.game.id])
        self.login(self.ana)

    def solo_games(self):
        return Game.objects.filter(kind='solo').exclude(id=self.game.id)

    def test_resumo_diz_contra_a_maquina_o_nivel_de_cada_bot_e_que_o_jogador_ganhou(self):
        Game.objects.filter(id=self.game.id).update(turn_number=9)
        finish(self.game, self.seat(self.game))
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        solo = response.context['solo']
        self.assertEqual([(bot.player.nickname, bot.bot_level) for bot in solo['bots']],
                         [('Bot Médio', 'Médio'), ('Bot Hard', 'Hard')])
        self.assertTrue(solo['human_won'])
        self.assertIsNone(solo['bot_won'])
        self.assertContains(response, 'Partida contra a máquina')
        self.assertContains(response, 'Ana venceu a máquina')
        self.assertContains(response, 'em 9 turnos')
        self.assertContains(response, '<em>nível Médio</em>')
        self.assertContains(response, '<em>nível Hard</em>')
        self.assertContains(response, 'Assento 3 &middot; nível Hard')      # no cartao do assento
        self.assertContains(response, 'Não entra no histórico nem nas estatísticas')
        self.assertContains(response, 'id="soloAgain"')
        self.assertContains(response, 'Jogar de novo')
        self.assertContains(response, 'Trocar oponentes')
        self.assertContains(response, '%s?deck=%s' % (reverse('solo_new'), self.deck_a.id))
        self.assertContains(response, reverse('game_replay', args=[self.game.id]))
        self.assertNotContains(response, 'Tirar do histórico')

    def test_resumo_quando_um_bot_ganha(self):
        finish(self.game, self.seat(self.game, 2))
        response = self.client.get(self.url)
        solo = response.context['solo']
        self.assertFalse(solo['human_won'])
        self.assertEqual(solo['bot_won'].player.nickname, 'Bot Hard')
        self.assertContains(response, 'Bot Hard venceu</strong>')
        self.assertContains(response, 'Bot de nível Hard, com')
        self.assertNotContains(response, 'venceu a máquina')
        self.assertContains(response, 'id="soloAgain"')

    def test_em_andamento_ainda_nao_ha_jogar_de_novo(self):
        response = self.client.get(self.url)
        self.assertNotContains(response, 'id="soloAgain"')
        self.assertNotContains(response, 'Trocar oponentes')
        self.assertContains(response, 'Voltar para a mesa')
        self.assertContains(response, '<em>nível Médio</em>')

    def test_encerrada_sem_vencedor_tambem_oferece_jogar_de_novo(self):
        finish(self.game)
        response = self.client.get(self.url)
        self.assertContains(response, 'Encerrada sem vencedor')
        self.assertContains(response, 'id="soloAgain"')
        self.assertContains(response, 'Trocar oponentes')

    def test_partida_normal_nao_ganha_nada_do_modo_solo(self):
        real, seats = make_game([(self.ana, self.deck_a), (self.bia, self.deck_b)], lobby_name='Mesa de verdade')
        finish(real, seats[0])
        response = self.client.get(reverse('game_summary', args=[real.id]))
        self.assertIsNone(response.context['solo'])
        self.assertNotContains(response, 'Jogar de novo')
        self.assertNotContains(response, 'a máquina')
        self.assertContains(response, 'Ana venceu</strong>')
        self.assertContains(response, '2 jogadores')

    def test_replay_da_partida_solo_encerrada_abre_para_quem_jogou(self):
        finish(self.game, self.seat(self.game))
        self.assertEqual(self.client.get(reverse('game_replay', args=[self.game.id])).status_code, 200)

    def test_jogar_de_novo_cria_outra_partida_com_o_mesmo_deck_e_os_mesmos_oponentes(self):
        from game.models import GameObject
        table = dict(self.game.table_state)
        table['bot'] = dict(table['bot'], speed='fast')
        Game.objects.filter(id=self.game.id).update(table_state=table)
        finish(self.game, self.seat(self.game))
        response = self.client.post(self.again)
        new = self.solo_games().get()
        self.assertRedirects(response, reverse('game_play', args=[new.id]), fetch_redirect_response=False)
        self.assertEqual((new.kind, new.status), ('solo', 'active'))
        before = list(self.game.players.select_related('player').order_by('seat_position'))
        after = list(new.players.select_related('player').order_by('seat_position'))
        self.assertEqual(after[0].player_id, self.ana.id)
        self.assertEqual([(seat.player.bot_level, seat.deck_id) for seat in after],
                         [(seat.player.bot_level, seat.deck_id) for seat in before])
        self.assertEqual([seat.player.bot_level for seat in after[1:]], ['medio', 'hard'])
        self.assertEqual(new.table_state['bot']['speed'], 'fast')
        # A mesa abre pronta: mao inicial comprada (a do bot pode ter passado por mulligan)
        hands = [GameObject.objects.filter(game=new, owner=seat, zone='hand').count() for seat in after]
        self.assertEqual(hands[0], 7)
        for cards in hands[1:]:
            self.assertTrue(1 <= cards <= 7, hands)
        self.game.refresh_from_db()
        self.assertEqual(self.game.status, 'finished')      # a antiga fica como estava

    def test_clique_duplo_em_jogar_de_novo_abre_uma_partida_so(self):
        finish(self.game, self.seat(self.game))
        first = self.client.post(self.again)
        second = self.client.post(self.again)
        self.assertEqual(self.solo_games().count(), 1)
        self.assertEqual(first['Location'], second['Location'])

    def test_jogar_de_novo_de_partida_antiga_nao_cai_na_partida_recem_criada_do_mesmo_deck(self):
        # Achado da bot2: a trava do clique duplo olhava so jogador + deck + 15 s
        finish(self.game, self.seat(self.game))                      # a antiga: contra Medio e Hard
        recent = self.solo(levels=('noob',))                         # aberta agora pela entrada, mesmo deck
        response = self.client.post(self.again)
        new = self.solo_games().exclude(id=recent.id).get()
        self.assertRedirects(response, reverse('game_play', args=[new.id]), fetch_redirect_response=False)
        self.assertEqual([seat.player.bot_level for seat in new.players.select_related('player').order_by('seat_position')[1:]],
                         ['medio', 'hard'])
        self.assertEqual(new.table_state['again_of'], str(self.game.id))
        self.assertNotIn('again_of', Game.objects.get(id=recent.id).table_state)
        # e o clique duplo na antiga continua abrindo uma so
        second = self.client.post(self.again)
        self.assertEqual(second['Location'], response['Location'])
        self.assertEqual(self.solo_games().count(), 2)

    def test_de_novo_de_duas_partidas_diferentes_abre_uma_repeticao_de_cada(self):
        finish(self.game, self.seat(self.game))
        other = self.solo(levels=('bom',))
        finish(other, self.seat(other))
        first = self.client.post(self.again)
        second = self.client.post(reverse('game_solo_again', args=[other.id]))
        self.assertNotEqual(first['Location'], second['Location'])
        origins = sorted(game.table_state.get('again_of', '') for game in self.solo_games().exclude(id=other.id))
        self.assertEqual(origins, sorted([str(self.game.id), str(other.id)]))

    def test_passado_o_tempo_do_clique_duplo_jogar_de_novo_abre_outra(self):
        finish(self.game, self.seat(self.game))
        first = self.client.post(self.again)
        Game.objects.filter(id__in=self.solo_games().values('id')).update(
            created_at=timezone.now() - timedelta(seconds=SoloAgainView.DOUBLE_CLICK + 5))
        second = self.client.post(self.again)
        self.assertNotEqual(first['Location'], second['Location'])
        self.assertEqual(self.solo_games().count(), 2)

    def test_repeticao_encerrada_na_hora_nao_segura_o_proximo_jogar_de_novo(self):
        finish(self.game, self.seat(self.game))
        self.client.post(self.again)
        finish(self.solo_games().get())
        self.client.post(self.again)
        self.assertEqual(self.solo_games().count(), 2)

    def test_deck_do_jogador_fora_do_ar_manda_escolher_outro(self):
        finish(self.game, self.seat(self.game))
        type(self.deck_a).objects.filter(id=self.deck_a.id).update(is_archived=True)
        response = self.client.post(self.again)
        self.assertRedirects(response, reverse('solo_new'), fetch_redirect_response=False)
        self.assertEqual(self.solo_games().count(), 0)
        self.assertContains(self.client.get(reverse('solo_new')), 'não está mais disponível')

    def test_deck_de_bot_fora_do_ar_e_sorteado_de_novo(self):
        finish(self.game, self.seat(self.game))
        type(self.deck_b).objects.filter(id=self.deck_b.id).update(is_valid=False)
        response = self.client.post(self.again)
        new = self.solo_games().get()
        self.assertRedirects(response, reverse('game_play', args=[new.id]), fetch_redirect_response=False)
        decks = set(new.players.filter(player__is_bot=True).values_list('deck_id', flat=True))
        self.assertEqual(decks, {self.deck_a.id})      # o unico deck valido que sobrou

    def test_jogar_de_novo_da_partida_de_outro_jogador_e_recusado(self):
        finish(self.game, self.seat(self.game))
        self.login(self.bia)
        response = self.client.post(self.again)
        self.assertRedirects(response, reverse('lobby_list'), fetch_redirect_response=False)
        self.assertEqual(self.solo_games().count(), 0)

    def test_jogar_de_novo_so_existe_para_partida_contra_a_maquina(self):
        real, seats = make_game([(self.ana, self.deck_a), (self.bia, self.deck_b)])
        finish(real, seats[0])
        self.assertEqual(self.client.post(reverse('game_solo_again', args=[real.id])).status_code, 404)
        self.assertEqual(self.solo_games().count(), 0)
        # e pelo endereco (GET) so volta para o resumo
        response = self.client.get(self.again)
        self.assertRedirects(response, self.url, fetch_redirect_response=False)


class SoloCloseTests(SoloBase):
    """Item 4: o jogador encerra a partida contra a maquina sozinho, pelas paginas."""

    def setUp(self):
        super().setUp()
        self.game = self.solo()
        self.login(self.ana)

    def test_um_envio_do_proprio_jogador_encerra_sem_depender_de_ninguem(self):
        from engine.bot import turn
        from game.models import GameAction
        response = self.client.post(reverse('game_close', args=[self.game.id]), {'next': '/lobby/'})
        self.assertRedirects(response, '/lobby/', fetch_redirect_response=False)
        self.game.refresh_from_db()
        self.assertEqual((self.game.status, self.game.winner_id), ('finished', None))
        self.assertEqual(Lobby.objects.get(game=self.game).status, 'finished')
        end = GameAction.objects.get(game=self.game, action_type='game_end')
        self.assertEqual(end.display_text, 'Ana encerrou a partida')
        self.assertEqual(turn.step(self.game.id), 'over')        # os bots param: nao ha mais partida
        home = self.client.get(reverse('lobby_list'))
        self.assertEqual(home.context['solo_seats'], [])
        self.assertContains(home, 'Partida encerrada.')
        # e o resumo ja oferece a proxima
        summary = self.client.get(reverse('game_summary', args=[self.game.id]))
        self.assertContains(summary, 'Encerrada sem vencedor')
        self.assertContains(summary, 'id="soloAgain"')

    def test_encerrar_duas_vezes_nao_quebra(self):
        url = reverse('game_close', args=[self.game.id])
        self.client.post(url)
        response = self.client.post(url, HTTP_X_REQUESTED_WITH='XMLHttpRequest')
        self.assertEqual(response.json(), {'ok': True, 'closed_now': False})

    def test_a_pergunta_fala_da_maquina_e_nao_de_todos_os_jogadores(self):
        pages = (reverse('lobby_list'), reverse('game_summary', args=[self.game.id]),
                 reverse('profile_detail', args=[self.ana.slug]))
        for url in pages:
            with self.subTest(pagina=url):
                response = self.client.get(url)
                self.assertContains(response, 'data-confirm-title="Encerrar esta partida contra a máquina?"')
                self.assertNotContains(response, 'para todos os jogadores')

    def test_partida_entre_jogadores_mantem_a_pergunta_para_todos(self):
        Game.objects.filter(id=self.game.id).update(status='finished')
        make_game([(self.ana, self.deck_a), (self.bia, self.deck_b)], lobby_name='Mesa de verdade')
        response = self.client.get(reverse('lobby_list'))
        self.assertContains(response, 'data-confirm-title="Encerrar esta partida para todos os jogadores?"')
        self.assertNotContains(response, 'Encerrar esta partida contra a máquina?')

    def test_abandono_nao_vale_para_partida_entre_jogadores(self):
        from realtime.consumers import solo_abandoned
        real, seats = make_game([(self.ana, self.deck_a), (self.bia, self.deck_b), (make_profile('Caio'), self.deck_b)])
        GamePlayer.objects.filter(id=seats[0].id).update(is_alive=False, has_lost=True)
        self.assertIsNone(solo_abandoned(real, GamePlayer.objects.select_related('player').get(id=seats[0].id)))
        real.refresh_from_db()
        self.assertEqual(real.status, 'active')


class SoloCloseAtTableTests(BotTableBase):
    """Item 4, pela mesa (acoes do WebSocket): encerrar e desistir valem na hora, sem mais ninguem."""
    levels = ('medio', 'hard')

    def test_encerrar_pela_mesa_fecha_a_partida_na_hora(self):
        result = self.act(self.me, 'close_game')
        self.assertTrue(result['success'])
        self.assertTrue(result['broadcast_closed'])
        game = self.fresh_game()
        self.assertEqual((game.status, game.winner_id), ('finished', None))
        self.assertEqual(Lobby.objects.get(game=game).status, 'finished')

    def test_desistir_com_mais_de_um_bot_vivo_encerra_sem_vencedor(self):
        result = self.act(self.me, 'concede')
        self.assertTrue(result['success'])
        self.assertTrue(result.get('broadcast_closed'))
        self.assertEqual(result['by'], self.human.nickname)
        game = self.fresh_game()
        self.assertEqual((game.status, game.winner_id), ('finished', None))
        self.assertEqual(Lobby.objects.get(game=game).status, 'finished')
        self.assertIn('%s abandonou a partida contra a máquina' % self.human.nickname, self.texts(action_type='game_end'))
        self.assertFalse(GamePlayer.objects.filter(game=game, has_won=True).exists())

    def test_bot_que_sai_nao_encerra_a_partida_e_o_ultimo_de_pe_ganha(self):
        first = self.act(self.seat(1), 'concede')
        self.assertFalse(first.get('broadcast_closed'))
        self.assertEqual(self.fresh_game().status, 'active')
        self.act(self.seat(2), 'concede')
        game = self.fresh_game()
        self.assertEqual(game.status, 'finished')
        self.assertEqual(game.winner_id, self.me.id)


class SoloConcedeOneBotTests(BotTableBase):
    levels = ('hard',)

    def test_desistir_contra_um_bot_so_da_a_vitoria_ao_bot(self):
        result = self.act(self.me, 'concede')
        self.assertTrue(result['success'])
        self.assertFalse(result.get('broadcast_closed'))
        game = self.fresh_game()
        self.assertEqual(game.status, 'finished')
        self.assertEqual(game.winner_id, self.bot.id)
        self.assertEqual(self.texts(action_type='game_end'), [])


class SoloSummaryLogTests(SoloBase):
    """BOT-ENTORNO-3: no registro do resumo, uma linha por jogada do bot (como na mesa)."""
    levels = ('medio',)

    def setUp(self):
        from game.models import GameAction
        super().setUp()
        self.game = self.solo()
        self.me, self.bot = self.seat(self.game, 0), self.seat(self.game, 1)
        GameAction.objects.filter(game=self.game).delete()
        lines = [
            (self.me, 'zone_change', {'from': 'hand', 'to': 'battlefield'}, 'Ana moveu Forest de hand para battlefield'),
            (self.me, 'phase_change', {}, 'Fase: Combate'),
            (self.bot, 'tap', {}, 'Bot Médio virou Plains'),
            (self.bot, 'zone_change', {'from': 'hand', 'to': 'battlefield'}, 'Bot Médio moveu Plains de hand para battlefield'),
            (self.bot, 'manual', {'bot': True, 'seat': 1}, 'Bot Médio jogou o terreno Plains'),
            (self.bot, 'phase_change', {}, 'Fase: Segunda Fase Principal'),
            (self.bot, 'cast_spell', {'autopay': True}, 'Bot Médio pagou {1}{W} por Savannah Lions'),
            (self.bot, 'cast_spell', {'bot': True, 'card': 'Savannah Lions'}, 'Bot Médio conjurou Savannah Lions por {1}{W}'),
            (self.bot, 'life_change', {'target': 'Ana', 'old': 40, 'new': 38}, 'Ana: 40 -> 38'),
        ]
        start = timezone.now() - timedelta(minutes=10)
        for number, (seat, kind, data, text) in enumerate(lines):
            action = GameAction.objects.create(game=self.game, player=seat, action_type=kind, data=data,
                                               display_text=text, turn_number=1, phase='main1')
            GameAction.objects.filter(id=action.id).update(timestamp=start + timedelta(seconds=number))
        self.kept = ['Ana moveu Forest de hand para battlefield', 'Fase: Combate', 'Bot Médio jogou o terreno Plains',
                     'Bot Médio conjurou Savannah Lions por {1}{W}', 'Ana: 40 -> 38']
        self.hidden = ['Bot Médio virou Plains', 'Bot Médio moveu Plains de hand para battlefield',
                       'Fase: Segunda Fase Principal', 'Bot Médio pagou {1}{W} por Savannah Lions']

    def seats(self):
        return list(self.game.players.select_related('player', 'deck__commander', 'deck__partner_commander', 'deck__owner'))

    def test_registro_do_resumo_esconde_as_linhas_mecanicas_do_bot_e_so_as_dele(self):
        from game.stats import build_summary
        summary = build_summary(self.game, self.seats())
        self.assertEqual([entry[4] for entry in summary['log']], self.kept)
        self.assertEqual(summary['log_total'], len(self.kept))

    def test_os_numeros_da_partida_continuam_contando_o_que_o_bot_fez(self):
        from game.stats import build_summary
        summary = build_summary(self.game, self.seats())
        self.assertEqual(summary['numbers'][self.bot.id]['onto_field'], 1)     # o terreno, da linha escondida
        self.assertEqual(summary['numbers'][self.me.id]['onto_field'], 1)
        self.assertEqual(summary['numbers'][self.me.id]['life_lost'], 2)
        # "Jogadas registradas" acompanha o que o registro lista: terreno, magica e o dano
        self.assertEqual(summary['numbers'][self.bot.id]['actions'], 3)
        self.assertEqual(summary['numbers'][self.me.id]['actions'], 2)

    def test_a_pagina_do_resumo_lista_uma_linha_por_jogada_do_bot(self):
        self.login(self.ana)
        response = self.client.get(reverse('game_summary', args=[self.game.id]))
        self.assertEqual(response.status_code, 200)
        self.assertEqual([entry[4] for entry in response.context['page_data']['log']], self.kept)
        self.assertEqual(response.context['log_total'], len(self.kept))
        for text in self.hidden:
            self.assertNotContains(response, text)

    def test_o_replay_nao_muda_continua_com_todas_as_linhas(self):
        import json
        from game.replay import replay_data
        from game.stats import action_rows
        rows = action_rows(self.game)
        self.assertEqual(len(rows), len(self.kept) + len(self.hidden))       # nada foi apagado do banco
        dumped = json.dumps(replay_data(self.game, self.seats(), rows), ensure_ascii=False, default=str)
        for text in ('moveu Plains', 'virou Plains', 'jogou o terreno Plains', 'Segunda Fase Principal'):
            self.assertIn(text, dumped)

    def test_partida_entre_jogadores_nao_perde_linha_nenhuma(self):
        from game.models import GameAction
        from game.stats import bot_noise, build_summary
        real, seats = make_game([(self.ana, self.deck_a), (self.bia, self.deck_b)])
        GameAction.objects.create(game=real, player=seats[1], action_type='zone_change',
                                  data={'from': 'hand', 'to': 'battlefield'}, display_text='Bia moveu Plains de hand para battlefield',
                                  turn_number=1, phase='main1')
        GameAction.objects.create(game=real, player=seats[1], action_type='phase_change', data={},
                                  display_text='Fase: Combate', turn_number=1, phase='combat')
        loaded = list(real.players.select_related('player', 'deck__commander'))
        self.assertIsNone(bot_noise(loaded))
        texts = [entry[4] for entry in build_summary(real, loaded)['log']]
        self.assertIn('Bia moveu Plains de hand para battlefield', texts)
        self.assertIn('Fase: Combate', texts)
        self.assertEqual(len(texts), GameAction.objects.filter(game=real).count())


class SoloPurgeTests(SoloBase):
    """Faxina: partida contra a maquina encerrada ha mais de 7 dias sai do banco, com o replay."""
    levels = ('medio',)

    def old(self, game, days, finished_at=True):
        """Joga a partida (e o registro dela) para `days` dias atras."""
        from game.models import GameAction
        moment = timezone.now() - timedelta(days=days)
        Game.objects.filter(id=game.id).update(created_at=moment - timedelta(hours=1),
                                               finished_at=moment if finished_at else None)
        GameAction.objects.filter(game=game).update(timestamp=moment)

    def ended(self, days, winner=True, **how):
        from game.replay import record_frame
        game = self.solo()
        record_frame(game, 'end')
        finish(game, self.seat(game) if winner else None)
        self.old(game, days, **how)
        return game

    def test_solo_encerrada_ha_mais_de_sete_dias_sai_com_replay_registro_e_sala(self):
        from game.models import GameAction, GameObject, GameReplayFrame
        game = self.ended(history.SOLO_KEEP_DAYS + 1)
        self.assertTrue(GameReplayFrame.objects.filter(game_id=game.id).exists())
        self.assertEqual(history.purge_finished_tests(), 1)
        for model in (GameReplayFrame, GameAction, GameObject, GamePlayer):
            self.assertFalse(model.objects.filter(game_id=game.id).exists(), model.__name__)
        self.assertFalse(Game.objects.filter(id=game.id).exists())
        self.assertFalse(Lobby.objects.filter(kind='solo').exists())
        # O que nao e da partida fica: decks, o jogador e o perfil do bot
        self.assertTrue(type(self.deck_a).objects.filter(id__in=[self.deck_a.id, self.deck_b.id]).count() == 2)
        self.assertTrue(PlayerProfile.objects.filter(is_bot=True, bot_level='medio').exists())
        self.assertEqual(history.purge_finished_tests(), 0)

    def test_deck_que_so_o_bot_usou_volta_a_poder_ser_excluido_depois_da_faxina(self):
        self.ended(history.SOLO_KEEP_DAYS + 1)
        history.purge_finished_tests()
        self.assertEqual(self.deck_b.remove(), 'deleted')

    def test_solo_encerrada_ha_menos_de_sete_dias_fica(self):
        game = self.ended(history.SOLO_KEEP_DAYS - 1)
        self.assertEqual(history.purge_finished_tests(), 0)
        self.assertTrue(Game.objects.filter(id=game.id).exists())
        # e sai quando o prazo dela chega
        later = timezone.now() + timedelta(days=1, minutes=5)
        self.assertEqual(history.purge_finished_tests(now=later), 1)

    def test_solo_em_andamento_nunca_sai_por_mais_antiga_que_seja(self):
        game = self.solo()
        self.old(game, 60, finished_at=False)
        self.assertEqual(history.purge_finished_tests(), 0)
        self.assertEqual(Game.objects.get(id=game.id).status, 'active')

    def test_encerrada_sem_data_de_fim_vale_pela_ultima_jogada(self):
        game = self.ended(history.SOLO_KEEP_DAYS + 2, finished_at=False)
        self.assertEqual(history.purge_finished_tests(), 1)
        recent = self.ended(1, finished_at=False)
        self.assertEqual(history.purge_finished_tests(), 0)
        self.assertTrue(Game.objects.filter(id=recent.id).exists())
        self.assertFalse(Game.objects.filter(id=game.id).exists())

    def test_partida_que_conta_e_prazo_da_de_teste_nao_mudam(self):
        real, seats = make_game([(self.ana, self.deck_a), (self.bia, self.deck_b)], lobby_name='Mesa de verdade')
        finish(real, seats[0])
        self.old(real, 90)
        test, seats = make_game([(self.ana, self.deck_a), (self.bia, self.deck_b)], lobby_name='Ensaio', kind='test')
        finish(test, seats[0])
        Game.objects.filter(id=test.id).update(created_at=timezone.now() - timedelta(hours=30),
                                               finished_at=timezone.now() - timedelta(hours=history.KEEP_HOURS - 2))
        self.assertEqual(history.purge_finished_tests(), 0)
        Game.objects.filter(id=test.id).update(finished_at=timezone.now() - timedelta(hours=history.KEEP_HOURS + 1))
        self.assertEqual(history.purge_finished_tests(), 1)      # a de teste sai em 24 h, como antes
        self.assertTrue(Game.objects.filter(id=real.id).exists())
        self.assertFalse(Game.objects.filter(id=test.id).exists())

    def test_abrir_o_inicio_faz_a_faxina(self):
        game = self.ended(history.SOLO_KEEP_DAYS + 3)
        keep = self.ended(2)
        self.login(self.ana)
        self.assertEqual(self.client.get(reverse('lobby_list')).status_code, 200)
        self.assertFalse(Game.objects.filter(id=game.id).exists())
        self.assertTrue(Game.objects.filter(id=keep.id).exists())

    def test_resumo_avisa_ate_quando_a_partida_fica_guardada(self):
        game = self.ended(2)
        self.login(self.ana)
        response = self.client.get(reverse('game_summary', args=[game.id]))
        due = history.purge_time(Game.objects.get(id=game.id))
        self.assertEqual(response.context['purge_at'], due)
        self.assertAlmostEqual((due - timezone.now()).total_seconds(), 5 * 86400, delta=120)
        self.assertContains(response, 'Fica guardada por 7 dias depois de encerrada')
        live = self.solo()
        self.assertNotContains(self.client.get(reverse('game_summary', args=[live.id])), 'Fica guardada')
