"""Bots nos lugares vagos da sala de amigos (lobby/bots.py) e a partida que nasce dela."""
from datetime import timedelta

from django.urls import reverse
from django.utils import timezone

from accounts.models import PlayerProfile
from engine.bot import seats
from engine.bot.tests import BotTableBase, make_deck as real_deck
from engine.bot.turn import step
from engine.bot.view import bot_state
from game.history import delete_mode, purge_finished_tests
from game.models import Game, GameAction
from game.tests import TableTestCase, make_deck, make_profile
from noite.service import _close_empty_room
from realtime import consumers

from . import bots
from .models import Lobby, LobbyPlayer
from .revanche import join, state
from .start import start_game


class RoomBotTests(TableTestCase):
    def setUp(self):
        self.ana, self.bia, self.caio = (make_profile(name) for name in ('Ana', 'Bia', 'Caio'))
        self.deck, self.other = make_deck(self.ana, 'A'), make_deck(self.bia, 'B')
        self.lobby = Lobby.objects.create(name='Sexta', max_players=4)
        LobbyPlayer.objects.create(lobby=self.lobby, player=self.ana, deck=self.deck, is_ready=True, seat_position=0)
        self.url = reverse('lobby_detail', args=[self.lobby.pk])
        self.login(self.ana)

    def send(self, **data):
        return self.client.post(self.url, data, headers={'x-requested-with': 'XMLHttpRequest'})

    def names(self):
        return [row.player.nickname for row in self.lobby.players.select_related('player').order_by('seat_position')]

    def test_poe_muda_e_tira(self):
        data = self.send(action='add_bot', level='bom', deck_id=str(self.other.pk)).json()
        seat = data['state']['players'][1]
        self.assertEqual((data['ok'], seat['is_bot'], seat['level'], seat['is_ready'], seat['deck_id'], data['state']['can_start']),
                         (True, True, 'bom', True, str(self.other.pk), True))
        self.send(action='add_bot', level='bom')
        self.assertEqual(self.names(), ['Ana', 'Bot Bom', 'Bot Bom 2'])
        self.assertTrue(self.send(action='change_bot', player_id=seat['id'], level='hard', deck_id='').json()['ok'])
        self.assertEqual(self.names(), ['Ana', 'Bot Hard', 'Bot Bom 2'])
        self.assertIsNone(self.lobby.players.get(seat_position=1).deck)
        gone = str(self.lobby.players.get(seat_position=1).player_id)
        self.assertTrue(self.send(action='remove_bot', player_id=gone).json()['ok'])
        again = self.send(action='remove_bot', player_id=gone)
        self.assertEqual((again.status_code, again.json()['error']), (409, 'Esse bot já saiu da mesa.'))

    def test_pedido_torto_e_mesa_cheia(self):
        self.assertEqual(self.send(action='add_bot', level='deus').status_code, 409)
        self.assertEqual(self.send(action='add_bot', level='bom', deck_id='xx').status_code, 409)
        self.assertEqual(self.send(action='remove_bot', player_id=str(self.ana.pk)).status_code, 409)       # gente nao sai por aqui
        for _ in range(3):
            self.send(action='add_bot', level='medio')
        self.assertEqual(self.send(action='add_bot').json()['error'], 'A mesa está cheia.')
        self.login(self.bia)
        LobbyPlayer.objects.filter(player=self.bia).delete()
        self.send(action='remove_bot', player_id=str(bots.of(self.lobby).first().player_id))                # de fora da sala
        self.assertEqual(bots.of(self.lobby).count(), 3)

    def test_cinco_bots_do_mesmo_nivel_em_mesa_de_seis(self):
        self.lobby.max_players = 6
        self.lobby.save()
        bots.fill(self.lobby, 'hard')
        self.assertEqual(self.names()[1:], ['Bot Hard', 'Bot Hard 2', 'Bot Hard 3', 'Bot Hard 4', 'Bot Hard 5'])

    def test_quem_chega_toma_o_lugar_do_ultimo_bot(self):
        bots.fill(self.lobby)
        self.login(self.bia)
        self.assertContains(self.client.get(reverse('lobby_list')), 'um cede o lugar')
        self.assertEqual(self.client.get(self.url).status_code, 200)
        self.assertEqual(self.names(), ['Ana', 'Bot Médio', 'Bot Médio 2', 'Bia'])
        for name in ('D', 'E'):
            self.login(make_profile(name))
            self.client.get(self.url)
        self.login(self.caio)
        self.assertRedirects(self.client.get(self.url), reverse('lobby_list'), fetch_redirect_response=False)   # so gente: cheia

    def test_sem_ninguem_os_bots_saem(self):
        bots.fill(self.lobby)
        self.client.post(self.url, {'action': 'leave'})
        self.assertEqual(self.lobby.players.count(), 0)

    def test_queda_tira_gente_e_nao_tira_bot(self):
        bots.add(self.lobby)
        LobbyPlayer.objects.create(lobby=self.lobby, player=self.bia, seat_position=2)
        sweep = consumers.LobbyConsumer.__dict__['remove_absent'].func
        consumers._lobby_online[consumers._lobby_key(self.lobby.pk, self.ana.pk)] = 1
        self.addCleanup(consumers._lobby_online.clear)
        self.assertEqual(sweep(consumers.LobbyConsumer(), str(self.lobby.pk), 0), (1, False))
        self.assertEqual(self.names(), ['Ana', 'Bot Médio'])
        consumers._lobby_online.clear()
        sweep(consumers.LobbyConsumer(), str(self.lobby.pk), 0)
        self.assertEqual(self.names(), [])

    def test_abrir_mesa_ja_com_bots(self):
        self.client.post(reverse('lobby_create'), {'name': 'X', 'max_players': '3', 'bots': '1'})
        self.assertEqual([row.player.is_bot for row in Lobby.objects.get(name='X').players.all()], [False, True, True])

    def test_noite_com_a_sala_so_de_bots_pode_mudar(self):
        class Night:
            lobby, draft = self.lobby, None
        self.lobby.players.update(reserved=True)
        bots.add(self.lobby)
        _close_empty_room(Night)
        self.assertFalse(Lobby.objects.filter(pk=self.lobby.pk).exists())


class MixedGameTests(BotTableBase):
    """Duas pessoas e dois bots, da sala ao fim."""

    def setUp(self):
        super().setUp()
        self.friend = PlayerProfile.objects.create(nickname='Amiga')
        self.lobby = Lobby.objects.create(name='Sexta', max_players=4)
        for position, player in enumerate((self.human, self.friend)):
            LobbyPlayer.objects.create(lobby=self.lobby, player=player, deck=self.deck, is_ready=True, seat_position=position)
        real_deck(self.friend, 'Outro deck')
        for level in ('medio', 'bom'):
            bots.add(self.lobby, level)

    def begin(self, kind='normal'):
        Lobby.objects.filter(pk=self.lobby.pk).update(kind=kind)
        result = start_game(self.lobby.pk)
        self.assertTrue(result['success'], result)
        self.game = Game.objects.get(pk=result['game_id'])
        return self.game

    def give_turn(self, seat):
        Game.objects.filter(pk=self.game.pk).update(active_player_seat=seat)

    def test_nasce_com_bots_e_fora_da_conta(self):
        game = self.begin()
        saved = bot_state(game.table_state)
        self.assertEqual((game.kind, sorted(saved['seats']), saved['started'], saved['paused']), ('bots', ['2', '3'], False, False))
        self.assertEqual(saved['seats']['3']['level'], 'bom')
        self.lobby.refresh_from_db()
        self.assertEqual(self.lobby.kind, 'bots')
        self.assertFalse(Game.objects.counted().filter(pk=game.pk).exists())
        self.assertTrue(all(gp.deck_id for gp in game.players.all()))              # sorteados na hora
        self.assertEqual(start_game(self.lobby.pk)['game_id'], str(game.pk))       # segundo toque: a mesma partida
        self.assertIsNone(delete_mode(game, self.seat(0)))
        self.assertEqual(consumers.table_owner_seat(game), 0)

    def test_so_bots_nao_comeca_e_teste_segue_teste(self):
        LobbyPlayer.objects.filter(lobby=self.lobby, player__is_bot=False).delete()
        self.assertIn('Falta gente', start_game(self.lobby.pk)['error'])
        LobbyPlayer.objects.create(lobby=self.lobby, player=self.human, deck=self.deck, is_ready=True)
        self.assertEqual(self.begin('test').kind, 'test')

    def test_bots_esperam_todas_as_maos(self):
        self.begin()
        self.give_turn(2)
        self.assertEqual(step(self.game.pk), 'idle')
        self.act(self.seat(0), 'bot_control', {'op': 'start', 'now': True})        # ainda nao tinha ficado com a mao
        self.assertFalse(self.state()['started'])
        self.assertEqual(self.public(self.seat(1))['bot']['ready'], [0])
        self.assertEqual(step(self.game.pk), 'idle')
        self.act(self.seat(1), 'bot_control', {'op': 'start'})
        self.assertTrue(self.state()['started'])
        self.assertEqual(step(self.game.pk), 'acted')

    def test_comeca_sem_esperar_quem_sumiu(self):
        self.begin()
        self.act(self.seat(0), 'bot_control', {'op': 'start'})
        self.act(self.seat(0), 'bot_control', {'op': 'start', 'now': True})
        self.assertTrue(self.state()['started'])

    def answer(self, seat, value):
        return self.act(self.seat(seat), 'bot_control', {'op': 'answer', 'id': self.state()['ask']['id'], 'value': value})

    def asked(self):
        """A vez do bot do assento 2, com uma criatura para conjurar e a pergunta aberta."""
        self.begin()
        for seat in (0, 1):
            self.act(self.seat(seat), 'bot_control', {'op': 'start'})
        bot = self.seat(2)
        self.clear(bot)
        self.lands(bot, 2)
        self.bear = self.put(bot, 'Grizzly Bears')
        self.turn_of(bot)
        for _ in range(40):
            if step(self.game.pk) == 'wait':
                break
        self.assertEqual(self.state()['ask']['seats'], [0, 1])

    def test_pergunta_para_as_duas_pessoas(self):
        self.asked()
        self.answer(0, 'ok')
        self.assertEqual(step(self.game.pk), 'asking')                 # falta a outra
        self.assertIsNotNone(self.public(self.seat(1))['bot']['ask']['left'])
        self.answer(1, 'ok')
        self.assertEqual(step(self.game.pk), 'acted')
        self.assertIsNone(self.state().get('ask'))

    def test_quem_demora_deixa_passar_e_quem_responde_segura(self):
        self.asked()
        self.answer(0, 'hold')
        seats.change(self.game.pk, lambda state: state['ask'].update(at=state['ask']['at'] - 40))
        self.assertEqual(step(self.game.pk), 'asking')                 # a outra perdeu o prazo; esta disse que vai responder
        self.answer(0, 'ok')
        self.assertEqual(step(self.game.pk), 'acted')

    def run_bots(self):
        for _ in range(400):
            status = step(self.game.pk)
            if self.state().get('ask'):
                for seat in self.state()['ask']['seats']:
                    self.answer(seat, 'ok')
                continue
            combat = self.state().get('combat')
            if status == 'wait' or (status == 'idle' and combat):
                target = self.seat(combat['defender_seat'])
                self.assertFalse(target.player.is_bot)
                answer = self.act(target, 'bot_block', {'combat_id': combat['id'], 'blocks': {}})
                self.assertTrue(answer['success'], answer)
            elif status in ('idle', 'over'):
                return
        self.fail('os bots nao param')

    def test_anda_varios_turnos_e_alguem_cai(self):
        self.begin()
        self.give_turn(0)
        for seat in (0, 1):
            self.act(self.seat(seat), 'bot_control', {'op': 'start'})
        self.game.players.update(life=900)
        for _ in range(6):
            for seat in (0, 1):
                game = self.fresh_game()
                self.assertEqual(game.active_player_seat, seat)
                self.act(self.seat(seat), 'next_turn', {})
                self.run_bots()
        self.assertGreaterEqual(self.fresh_game().turn_number, 12)
        self.assertFalse(GameAction.objects.filter(game=self.game, data__problem=True).exists())
        # uma pessoa sai: a outra segue com os bots
        self.act(self.seat(0), 'next_turn', {})
        self.run_bots()
        self.act(self.seat(0), 'concede', {})
        self.run_bots()
        game = self.fresh_game()
        self.assertEqual((game.status, game.active_player_seat), ('active', 1))
        self.act(self.seat(1), 'next_turn', {})
        self.run_bots()
        self.assertEqual((self.fresh_game().active_player_seat, self.seat(1).is_alive), (1, True), self.texts()[-12:])
        # a outra tambem: acaba sem vencedor, com dois bots vivos
        self.assertTrue(self.act(self.seat(1), 'concede', {}).get('broadcast_closed'))
        self.assertEqual((self.fresh_game().status, self.fresh_game().winner), ('finished', None))

    def test_atacado_que_sai_nao_prende_o_bot(self):
        self.begin()
        self.give_turn(2)
        from engine.bot import seats as S
        S.change(self.game.pk, lambda saved: saved.update(started=True, combat={
            'id': 'c1', 'turn': 1, 'attacker_seat': 2, 'defender_seat': 0, 'attackers': []}))
        self.assertEqual(step(self.game.pk), 'idle')
        self.act(self.seat(0), 'concede', {})
        self.assertEqual(step(self.game.pk), 'acted')
        self.assertNotIn('combat', self.state())

    def test_bot_vence_e_revanche_leva_os_bots(self):
        self.begin()
        for seat in (0, 1):
            gp = self.seat(seat)
            gp.is_alive = False
            gp.save()
        gp = self.seat(3)
        gp.is_alive = False
        gp.save()
        self.consumer(self.seat(2))._check_winner(self.fresh_game())
        game = self.fresh_game()
        self.assertEqual((game.status, game.winner.seat_position), ('finished', 2))
        lobby, problem = join(game, self.human)
        self.assertEqual((problem, lobby.kind), ('', 'normal'))
        self.assertEqual([(row.player.is_bot, bool(row.deck_id)) for row in lobby.players.all()], [(True, True), (True, True), (False, True)])
        join(self.fresh_game(), self.friend)
        self.assertEqual(state(self.fresh_game())['names'], [self.human.nickname, 'Amiga'])

    def test_faxina_apaga_depois_de_uma_semana(self):
        self.begin()
        Game.objects.filter(pk=self.game.pk).update(status='finished', finished_at=timezone.now())
        purge_finished_tests()
        self.assertTrue(Game.objects.filter(pk=self.game.pk).exists())
        old = timezone.now() - timedelta(days=8)
        Game.objects.filter(pk=self.game.pk).update(finished_at=old, created_at=old)
        purge_finished_tests()
        self.assertFalse(Game.objects.filter(pk=self.game.pk).exists())
