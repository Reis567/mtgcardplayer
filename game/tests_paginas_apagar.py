"""PAGINAS: "Apagar partida" de uma partida em andamento, pelo bloco do inicio.

Quem pode: so quem esta sentado na partida (a mesma regra do "Tirar do historico").
O que acontece (game.history.delete_mode):
  - de teste, contra a maquina, ou sem mais ninguem sentado: some de vez, na hora;
  - partida que conta com outras pessoas: e encerrada e sai do historico de todos, com
    24 horas para quem jogou devolver; depois a faxina apaga.
"""
import random
import uuid

from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer
from django.urls import reverse

from accounts.models import PlayerProfile
from engine.bot import seats as bot_seats
from engine.bot import setup
from lobby.models import Lobby

from . import history, insights, stats
from .models import Game, GameAction, GameObject, GamePlayer
from .tests import TableTestCase, make_deck, make_game, make_profile


class Base(TableTestCase):
    def setUp(self):
        insights._group_cache.clear()
        insights._digest_cache.clear()
        stats._last_play_cache.clear()
        bot_seats._bot_gp.clear()
        self.ana, self.bia, self.caio = (make_profile(name) for name in ('Ana', 'Bia', 'Caio'))
        self.deck_a = make_deck(self.ana, 'Deck da Ana', colors='G')
        self.deck_b = make_deck(self.bia, 'Deck da Bia', colors='U')

    def table(self, kind='normal', alone=False, name='Mesa da noite'):
        seats = [(self.ana, self.deck_a)] if alone else [(self.ana, self.deck_a), (self.bia, self.deck_b)]
        game, players = make_game(seats, lobby_name=name, kind=kind)
        Lobby.objects.filter(game=game).update(kind=kind)
        return game, players

    def solo(self):
        return setup.create_solo_game(self.ana, self.deck_a, [{'level': 'noob', 'deck': self.deck_b}],
                                      rng=random.Random(3))

    def delete(self, game, who, **data):
        self.login(who)
        return self.client.post(reverse('game_delete', args=[game.id]), data, follow=True)

    def texts(self, response):
        return [str(message) for message in response.context['messages']]


class DeleteModeTests(Base):
    """A regra, num lugar so."""

    def test_sozinho_na_mesa_some_na_hora(self):
        game, players = self.table(alone=True)
        self.assertEqual(history.delete_mode(game, players[0]), history.DELETE_NOW)

    def test_partida_que_conta_com_mais_gente_da_um_dia(self):
        game, players = self.table()
        self.assertEqual(history.delete_mode(game, players[0]), history.DELETE_DAY)
        self.assertEqual(history.delete_mode(game, players[1]), history.DELETE_DAY)

    def test_de_teste_e_contra_a_maquina_somem_na_hora_mesmo_com_mais_assentos(self):
        game, players = self.table(kind='test')
        self.assertEqual(history.delete_mode(game, players[1]), history.DELETE_NOW)
        solo = self.solo()
        mine = GamePlayer.objects.get(game=solo, player=self.ana)
        self.assertEqual(history.delete_mode(solo, mine), history.DELETE_NOW)

    def test_bot_sentado_nao_conta_como_outra_pessoa(self):
        game, players = self.table(alone=True)
        bot = PlayerProfile.objects.create(nickname='Bot de teste', is_bot=True)
        GamePlayer.objects.create(game=game, player=bot, deck=self.deck_b, seat_position=1)
        self.assertEqual(history.delete_mode(game, players[0]), history.DELETE_NOW)

    def test_quem_nao_esta_sentado_e_partida_encerrada_nao_tem_apagar(self):
        game, players = self.table(alone=True)
        self.assertIsNone(history.delete_mode(game, None))
        Game.objects.filter(id=game.id).update(status='finished')
        game.refresh_from_db()
        self.assertIsNone(history.delete_mode(game, players[0]))


class DeleteNowTests(Base):
    def test_sozinho_apaga_de_vez_com_tudo_o_que_era_da_partida(self):
        game, players = self.table(alone=True)
        GameObject.objects.create(game=game, card=self.deck_a.commander, owner=players[0], controller=players[0],
                                  zone='command')
        response = self.delete(game, self.ana)
        self.assertRedirects(response, '/lobby/')
        self.assertEqual(self.texts(response), ['Partida apagada de vez.'])
        self.assertFalse(Game.objects.filter(id=game.id).exists())
        self.assertFalse(GamePlayer.objects.filter(game_id=game.id).exists())
        self.assertFalse(GameAction.objects.filter(game_id=game.id).exists())
        self.assertFalse(GameObject.objects.filter(game_id=game.id).exists())
        self.assertFalse(Lobby.objects.filter(name='Mesa da noite').exists())
        # O deck e o perfil continuam; a partida nao deixou rastro no historico nem nos numeros
        self.assertTrue(type(self.deck_a).objects.filter(id=self.deck_a.id).exists())
        profile = self.client.get(reverse('profile_detail', args=[self.ana.slug]))
        self.assertEqual(profile.context['totals']['games'], 0)
        self.assertEqual(profile.context['history']['live'], [])
        self.assertEqual(history.removed_games(self.ana), [])
        self.assertNotContains(profile, 'Mesa da noite')

    def test_some_do_bloco_do_inicio(self):
        game, _ = self.table(alone=True)
        self.login(self.ana)
        self.assertEqual([seat.game_id for seat in self.client.get('/lobby/').context['table_seats']], [game.id])
        response = self.delete(game, self.ana)
        self.assertEqual(response.context['table_seats'], [])
        self.assertNotContains(response, 'aria-label="Partidas em andamento"')

    def test_contra_a_maquina_o_dono_apaga_e_os_bots_continuam_existindo(self):
        game = self.solo()
        bots = list(PlayerProfile.objects.filter(is_bot=True).values_list('id', flat=True))
        self.assertTrue(bots)
        response = self.delete(game, self.ana)
        self.assertEqual(self.texts(response), ['Partida apagada de vez.'])
        self.assertFalse(Game.objects.filter(id=game.id).exists())
        self.assertFalse(Lobby.objects.filter(game_id=game.id).exists())
        self.assertEqual(set(PlayerProfile.objects.filter(is_bot=True).values_list('id', flat=True)), set(bots))
        self.assertEqual(response.context['solo_seats'], [])

    def test_de_teste_qualquer_um_dos_sentados_apaga(self):
        game, _ = self.table(kind='test')
        response = self.delete(game, self.bia)
        self.assertEqual(self.texts(response), ['Partida apagada de vez.'])
        self.assertFalse(Game.objects.filter(id=game.id).exists())

    def test_avisa_quem_esta_com_a_mesa_aberta(self):
        game, _ = self.table(alone=True)
        layer = get_channel_layer()
        channel = async_to_sync(layer.new_channel)()
        async_to_sync(layer.group_add)(f'game_{game.id}', channel)
        self.delete(game, self.ana)
        self.assertEqual(async_to_sync(layer.receive)(channel), {'type': 'game_deleted', 'by': 'Ana'})

    def test_segundo_clique_nao_da_erro(self):
        game, _ = self.table(alone=True)
        self.delete(game, self.ana)
        response = self.delete(game, self.ana)
        self.assertRedirects(response, '/lobby/')
        self.assertEqual(self.texts(response), ['Essa partida já tinha sido apagada.'])

    def test_volta_para_a_pagina_de_onde_veio_so_se_for_do_proprio_app(self):
        game, _ = self.table(alone=True)
        self.login(self.ana)
        response = self.client.post(reverse('game_delete', args=[game.id]), {'next': 'https://outro.example/x'})
        self.assertRedirects(response, '/lobby/', fetch_redirect_response=False)


class DeleteDayTests(Base):
    """Partida que conta, com mais gente: encerra, sai do historico de todos e da um dia."""

    def test_encerra_e_tira_do_historico_sem_apagar_do_banco(self):
        game, _ = self.table()
        response = self.delete(game, self.ana)
        self.assertRedirects(response, '/lobby/')
        game.refresh_from_db()
        self.assertEqual((game.status, game.kind), ('finished', 'test'))
        self.assertIsNone(game.winner_id)
        self.assertEqual(history.removal_of(game)['name'], 'Ana')
        self.assertIsNotNone(history.purge_time(game))
        self.assertIn('Quem jogou pode devolvê-la pelo perfil até ', self.texts(response)[0])
        self.assertEqual(response.context['table_seats'], [])
        # Fora do historico e dos numeros dos dois
        for who in (self.ana, self.bia):
            self.login(who)
            profile = self.client.get(reverse('profile_detail', args=[who.slug]))
            self.assertEqual(profile.context['totals']['games'], 0)
            self.assertEqual(profile.context['history']['live'], [])

    def test_quem_jogou_devolve_ao_historico_dentro_do_prazo(self):
        game, _ = self.table()
        self.delete(game, self.ana)
        self.assertEqual([item.id for item in history.removed_games(self.bia)], [game.id])
        self.login(self.bia)
        self.client.post(reverse('game_history', args=[game.id]), {'action': 'restore'})
        game.refresh_from_db()
        self.assertEqual((game.status, game.kind), ('finished', 'normal'))
        self.assertEqual(self.client.get(reverse('profile_detail', args=[self.bia.slug])).context['totals']['games'], 1)

    def test_a_mesa_aberta_recebe_o_aviso_de_encerrada_e_nao_o_de_apagada(self):
        game, _ = self.table()
        layer = get_channel_layer()
        channel = async_to_sync(layer.new_channel)()
        async_to_sync(layer.group_add)(f'game_{game.id}', channel)
        self.delete(game, self.bia)
        self.assertEqual(async_to_sync(layer.receive)(channel), {'type': 'game_closed', 'by': 'Bia'})


class DeletePermissionTests(Base):
    def test_quem_nao_esta_sentado_nao_apaga(self):
        for game in (self.table(alone=True)[0], self.table(kind='test', name='Ensaio')[0], self.table(name='Outra')[0]):
            response = self.delete(game, self.caio)
            self.assertEqual(self.texts(response), ['Só quem está na partida pode apagá-la.'])
            game.refresh_from_db()
            self.assertEqual((game.status, history.removal_of(game)), ('active', None))

    def test_partida_contra_a_maquina_de_outro_jogador_nao_se_apaga(self):
        game = self.solo()
        self.delete(game, self.bia)
        self.assertTrue(Game.objects.filter(id=game.id, status='active').exists())

    def test_sem_perfil_vai_para_a_entrada_e_nada_muda(self):
        game, _ = self.table(alone=True)
        response = self.client.post(reverse('game_delete', args=[game.id]))
        self.assertRedirects(response, reverse('login'), fetch_redirect_response=False)
        self.assertTrue(Game.objects.filter(id=game.id).exists())

    def test_partida_ja_encerrada_nao_se_apaga_por_aqui(self):
        game, _ = self.table()
        Game.objects.filter(id=game.id).update(status='finished')
        response = self.delete(game, self.ana)
        self.assertIn('já foi encerrada', self.texts(response)[0])
        game.refresh_from_db()
        self.assertEqual((game.kind, history.removal_of(game)), ('normal', None))   # continua no historico

    def test_so_por_post(self):
        game, _ = self.table(alone=True)
        self.login(self.ana)
        self.assertEqual(self.client.get(reverse('game_delete', args=[game.id])).status_code, 405)
        self.assertTrue(Game.objects.filter(id=game.id).exists())


class HomeButtonTests(Base):
    """O botao no bloco do inicio: um por linha, com a pergunta certa na janela do app."""

    def forms(self, response):
        html = response.content.decode()
        return [chunk.split('</form>')[0] for chunk in html.split('<form method="post" action="/game/')[1:]
                if '/apagar/' in chunk.split('"')[0]]

    def test_cada_linha_tem_o_botao_e_a_pergunta_diz_a_diferenca_para_encerrar(self):
        alone, _ = self.table(alone=True, name='Mesa sozinha')
        shared, _ = self.table(name='Mesa cheia')
        ensaio, _ = self.table(kind='test', name='Ensaio')
        solo = self.solo()
        self.login(self.ana)
        response = self.client.get('/lobby/')
        modes = {str(seat.game_id): seat.delete_mode for seat in response.context['my_seats']}
        self.assertEqual(modes, {str(alone.id): 'now', str(shared.id): 'day', str(ensaio.id): 'now', str(solo.id): 'now'})
        forms = {form.split('/')[0]: form for form in self.forms(response)}
        self.assertEqual(set(forms), set(modes))
        for game_id, form in forms.items():
            self.assertIn('data-confirm=', form)             # janela do app, nunca confirm nativo
            self.assertIn('data-confirm-danger', form)
            self.assertIn('Encerrar é diferente', form)
            self.assertIn('data-delete-mode="%s"' % modes[game_id], form)
            self.assertNotIn('onclick', form)
        self.assertIn('some de vez, agora: não vai para o histórico nem para os números', forms[str(alone.id)])
        self.assertIn('quem jogou tem 24 horas para devolvê-la', forms[str(shared.id)])
        self.assertIn('Apagar esta partida de teste?', forms[str(ensaio.id)])
        self.assertIn('Apagar esta partida contra a máquina?', forms[str(solo.id)])

    def test_quem_so_ve_a_mesa_dos_outros_nao_tem_botao(self):
        self.table(name='Mesa cheia')
        self.login(self.caio)
        self.assertEqual(self.forms(self.client.get('/lobby/')), [])


class GoneTests(Base):
    """Quem abre a mesa, o resumo ou o replay de uma partida apagada cai numa tela que explica."""

    def test_mesa_resumo_e_replay_de_partida_apagada(self):
        game, _ = self.table(alone=True)
        self.delete(game, self.ana)
        for name in ('game_play', 'game_summary', 'game_replay'):
            response = self.client.get(reverse(name, args=[game.id]))
            self.assertEqual(response.status_code, 404)
            self.assertTemplateUsed(response, 'game/game_gone.html')
            self.assertContains(response, 'Essa partida não existe mais', status_code=404)
            self.assertContains(response, 'Voltar às mesas', status_code=404)

    def test_partida_que_nunca_existiu_tambem(self):
        self.login(self.bia)
        response = self.client.get(reverse('game_play', args=[uuid.uuid4()]))
        self.assertEqual(response.status_code, 404)
        self.assertTemplateUsed(response, 'game/game_gone.html')

    def test_sem_perfil_continua_indo_para_a_entrada(self):
        response = self.client.get(reverse('game_play', args=[uuid.uuid4()]))
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response['Location'].startswith(reverse('login')))
