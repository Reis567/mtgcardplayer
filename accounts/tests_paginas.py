"""PAGINAS: perfil de bot nao aparece em lugar nenhum de gente.

Os bots de verdade nascem com active=False e so jogam partida 'solo' (que nao conta). Aqui o
pior caso e forcado de proposito: um bot ATIVO, sentado numa partida NORMAL que terminou com
ele ganhando. Mesmo assim ele nao pode aparecer em lista, placar, grupo ou adversarios.
"""
from django.urls import reverse
from django.utils import timezone

from accounts.management.commands.sync_lifecounter_profiles import Command as SyncCommand
from accounts.models import PlayerProfile
from engine.bot.seats import bot_profile
from game import insights
from game.models import Game, GamePlayer
from game.stats import player_history
from game.tests import ACCESS_SESSION_KEY, PLAYER_SESSION_KEY, TableTestCase, make_deck, make_game, make_profile


class BotProfileHiddenTests(TableTestCase):
    def setUp(self):
        insights._digest_cache.clear()
        self.ana, self.bia = make_profile('Ana'), make_profile('Bia')
        self.deck_a, self.deck_b = make_deck(self.ana, 'Deck da Ana'), make_deck(self.bia, 'Deck da Bia')
        self.bot = bot_profile('hard', 0)
        # O pior caso: bot ativo por engano e com partida normal ganha
        PlayerProfile.objects.filter(pk=self.bot.pk).update(active=True)
        self.bot.refresh_from_db()
        self.game, seats = make_game([(self.ana, self.deck_a), (self.bia, self.deck_b), (self.bot, self.deck_b)])
        GamePlayer.objects.filter(id=seats[2].id).update(has_won=True)
        Game.objects.filter(id=self.game.id).update(status='finished', winner=seats[2], finished_at=timezone.now())

    def test_ponto_unico_de_gente(self):
        self.assertEqual(set(PlayerProfile.people()), {self.ana, self.bia})
        self.assertFalse(self.bot.listed)
        self.assertTrue(self.ana.listed)
        PlayerProfile.objects.filter(pk=self.bia.pk).update(active=False)
        self.assertEqual(set(PlayerProfile.people()), {self.ana})

    def test_escolha_de_perfil_nao_mostra_nem_aceita_bot(self):
        session = self.client.session
        session[ACCESS_SESSION_KEY] = True
        session.save()
        response = self.client.get(reverse('profiles'))
        self.assertEqual(set(response.context['profiles']), {self.ana, self.bia})
        self.assertNotContains(response, self.bot.nickname)
        self.assertEqual(self.client.post(reverse('profiles'), {'profile_id': str(self.bot.id)}).status_code, 404)
        self.assertNotIn(PLAYER_SESSION_KEY, self.client.session)

    def test_sessao_presa_a_um_bot_nao_vale_como_jogador(self):
        self.login(self.bot)
        response = self.client.get(reverse('lobby_list'))
        self.assertEqual(response.status_code, 302)
        self.assertIn('/perfis/', response['Location'])

    def test_placar_e_ultimas_partidas_do_inicio_sem_bot(self):
        self.login(self.ana)
        response = self.client.get(reverse('lobby_list'))
        names = [row.nickname for row in response.context['ranking'] + response.context['ranking_rest']]
        self.assertEqual(sorted(names), ['Ana', 'Bia'])
        # Partida ganha por um bot nao vira "ultima partida" da turma
        self.assertEqual(response.context['recent_games'], [])
        self.assertNotContains(response, self.bot.nickname)

    def test_ultima_partida_de_gente_nao_lista_bot_entre_os_outros(self):
        winner = self.game.players.get(player=self.ana)
        Game.objects.filter(id=self.game.id).update(winner=winner)
        self.login(self.ana)
        response = self.client.get(reverse('lobby_list'))
        recent = response.context['recent_games']
        self.assertEqual(len(recent), 1)
        self.assertEqual([other.nickname for other in recent[0].others], ['Bia'])

    def test_adversarios_do_perfil_sem_bot(self):
        history = player_history(self.ana)
        self.assertEqual([row['player'].nickname for row in history['rivals']], ['Bia'])
        self.login(self.ana)
        response = self.client.get(reverse('profile_detail', args=[self.ana.slug]))
        self.assertNotContains(response, reverse('profile_detail', args=[self.bot.slug]))

    def test_grupo_sem_bot_no_ranking(self):
        overview = insights.group_overview()
        self.assertEqual(sorted(person['player'].nickname for person in overview['ranking']), ['Ana', 'Bia'])
        self.login(self.ana)
        response = self.client.get(reverse('group_stats'))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, reverse('profile_detail', args=[self.bot.slug]))

    def test_partida_so_de_bots_nao_aparece_para_assistir(self):
        from lobby.views import watchable_games
        other = bot_profile('noob', 0)
        make_game([(self.bot, self.deck_a), (other, self.deck_b)], lobby_name='Simulação de bots')
        self.assertEqual(watchable_games(self.ana), [])

    def test_perfil_de_bot_por_endereco_mostra_pagina_curta(self):
        self.login(self.ana)
        response = self.client.get(reverse('profile_detail', args=[self.bot.slug]))
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'accounts/profile_bot.html')
        self.assertContains(response, 'Oponente da máquina')
        self.assertContains(response, 'Nível Hard')
        self.assertContains(response, reverse('solo_new'))
        # Nada de numeros nem historico, mesmo com partida no banco
        self.assertNotIn('history', response.context)
        self.assertNotContains(response, 'Histórico')

    def test_perfil_de_bot_de_nivel_estranho_ou_sem_jogador_escolhido_nao_quebra(self):
        PlayerProfile.objects.filter(pk=self.bot.pk).update(bot_level='')
        session = self.client.session
        session[ACCESS_SESSION_KEY] = True
        session.save()
        response = self.client.get(reverse('profile_detail', args=[self.bot.slug]))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, reverse('solo_new'))
        self.assertNotContains(response, 'Nível')

    def test_bot_de_verdade_nasce_fora_das_listas(self):
        fresh = bot_profile('medio', 1)
        self.assertTrue(fresh.is_bot)
        self.assertFalse(fresh.active)
        self.assertNotIn(fresh, PlayerProfile.people())

    def test_nome_de_bot_nao_pode_ser_tomado_por_um_perfil_novo(self):
        session = self.client.session
        session[ACCESS_SESSION_KEY] = True
        session.save()
        response = self.client.post(reverse('profile_create'), {'name': self.bot.nickname.upper(), 'color': '#e0457b'})
        self.assertContains(response, 'Já existe um perfil com esse nome')
        self.assertEqual(PlayerProfile.objects.filter(nickname__iexact=self.bot.nickname).count(), 1)

    def test_sincronizacao_do_contador_nao_liga_pessoa_a_perfil_de_bot(self):
        command = SyncCommand()
        remote = {'id': 991, 'slug': 'bot-hard', 'name': self.bot.nickname}
        self.assertEqual(command._find(remote, {}), (None, ''))
        self.assertEqual(command._find({'id': 992, 'slug': 'ana', 'name': 'ana'}, {})[0], self.ana)
