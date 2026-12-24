"""REPLAY: testes da lista "Partidas em andamento" do inicio e do botao Assistir."""
from datetime import timedelta

from django.urls import reverse
from django.utils import timezone

from accounts.models import PlayerProfile
from game.models import Game, GameAction
from game.tests import TableTestCase, make_deck, make_game, make_profile

from .views import HOME_WATCH_GAMES, WATCH_HOURS, watchable_games


class WatchListTests(TableTestCase):
    def setUp(self):
        self.ana, self.bia, self.caio = (make_profile(name) for name in ('Ana', 'Bia', 'Caio'))
        self.game, self.seats = make_game(
            [(self.ana, make_deck(self.ana, 'Deck da Ana')), (self.bia, make_deck(self.bia, 'Deck da Bia'))],
            lobby_name='Mesa de sexta')
        Game.objects.filter(id=self.game.id).update(turn_number=4)

    def home(self, profile):
        self.login(profile)
        return self.client.get(reverse('lobby_list'))

    def test_aparece_para_quem_nao_joga_com_nome_jogadores_turno_e_botao(self):
        response = self.home(self.caio)
        self.assertEqual([game.id for game in response.context['watch_games']], [self.game.id])
        self.assertContains(response, 'Partidas em andamento')
        self.assertContains(response, 'Mesa de sexta')
        self.assertContains(response, 'Turno 4')
        self.assertContains(response, 'Assistir')
        self.assertContains(response, 'href="%s"' % reverse('game_play', args=[self.game.id]))
        shown = response.context['watch_games'][0]
        self.assertEqual([seat.player.nickname for seat in shown.seats], ['Ana', 'Bia'])
        self.assertEqual(shown.since, 'menos de 1 min')

    def test_nao_aparece_para_quem_esta_sentado_nela(self):
        response = self.home(self.ana)
        self.assertEqual(response.context['watch_games'], [])
        self.assertNotContains(response, 'id="assistir"')
        # A partida dele continua no alto, com "Voltar", uma vez so
        self.assertEqual([seat.game_id for seat in response.context['my_seats']], [self.game.id])
        self.assertEqual(response.content.decode().count('Mesa de sexta'), 1)

    def test_some_quando_a_partida_termina_ou_e_encerrada(self):
        self.assertEqual(len(watchable_games(self.caio)), 1)
        Game.objects.filter(id=self.game.id).update(status='finished', winner=self.seats[0], finished_at=timezone.now())
        self.assertEqual(watchable_games(self.caio), [])
        self.assertNotContains(self.home(self.caio), 'id="assistir"')

        other, _seats = make_game([(self.ana, make_deck(self.ana, 'Outro'))], lobby_name='Mesa encerrada')
        self.login(self.ana)
        self.client.post(reverse('game_close', args=[other.id]))
        self.assertEqual(Game.objects.get(id=other.id).status, 'finished')
        self.assertEqual(watchable_games(self.caio), [])

    def test_partida_parada_ha_muito_tempo_nao_esta_rolando(self):
        long_ago = timezone.now() - timedelta(hours=WATCH_HOURS + 1)
        Game.objects.filter(id=self.game.id).update(created_at=long_ago)
        GameAction.objects.filter(game=self.game).update(timestamp=long_ago)
        self.assertEqual(watchable_games(self.caio), [])
        # Alguem jogou de novo: volta a aparecer, e diz ha quanto tempo ela comecou
        GameAction.objects.create(game=self.game, action_type='draw', display_text='Ana comprou uma carta',
                                  turn_number=4, phase='main1')
        shown = watchable_games(self.caio)
        self.assertEqual([game.id for game in shown], [self.game.id])
        self.assertEqual(shown[0].since, '%d h 00 min' % (WATCH_HOURS + 1))

    def test_partida_so_de_perfis_ocultos_nao_aparece(self):
        PlayerProfile.objects.filter(id__in=[self.ana.id, self.bia.id]).update(active=False)
        self.assertEqual(watchable_games(self.caio), [])
        PlayerProfile.objects.filter(id=self.bia.id).update(active=True)
        self.assertEqual(len(watchable_games(self.caio)), 1)

    def test_a_mais_recente_primeiro_e_com_teto(self):
        games = []
        for index in range(HOME_WATCH_GAMES + 2):
            game, _seats = make_game([(self.bia, make_deck(self.bia, 'Deck %d' % index))], lobby_name='Mesa %d' % index)
            GameAction.objects.filter(game=game).update(timestamp=timezone.now() - timedelta(minutes=60 - index))
            games.append(game)
        shown = watchable_games(self.caio)
        self.assertEqual(len(shown), HOME_WATCH_GAMES)
        self.assertEqual(shown[0].id, self.game.id)             # jogada agora mesmo
        self.assertEqual(shown[1].id, games[-1].id)

    def test_entrar_pela_lista_cai_no_modo_espectador(self):
        self.login(self.caio)
        response = self.client.get(reverse('game_play', args=[self.game.id]))
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context['is_spectator'])
        self.assertIsNone(response.context['game_player'])
        self.assertContains(response, 'const IS_SPECTATOR = true')
        # Quem esta sentado continua entrando como jogador
        self.login(self.ana)
        self.assertFalse(self.client.get(reverse('game_play', args=[self.game.id])).context.get('is_spectator'))

    def test_perfil_de_quem_esta_em_jogo_oferece_assistir_a_quem_esta_de_fora(self):
        url = reverse('profile_detail', args=[self.ana.slug])
        play = reverse('game_play', args=[self.game.id])
        self.login(self.caio)
        response = self.client.get(url)
        self.assertContains(response, 'Assistir')
        self.assertContains(response, 'href="%s"' % play)
        self.assertNotContains(response, 'Voltar</a>')
        # Para quem joga nela o botao continua sendo "Voltar"
        self.login(self.bia)
        response = self.client.get(url)
        self.assertNotContains(response, 'Assistir')
        self.assertContains(response, 'href="%s"' % play)
