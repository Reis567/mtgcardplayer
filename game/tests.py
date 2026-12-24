import uuid
from datetime import timedelta

from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from accounts.models import PlayerProfile
from accounts.views import ACCESS_SESSION_KEY, PLAYER_SESSION_KEY
from cards.models import Card
from decks.models import Deck
from lobby.models import Lobby, LobbyPlayer
from lobby.start import start_game

from .models import Game, GameAction, GamePlayer
from .stats import last_plays


def make_card(name, type_line='Legendary Creature', **extra):
    return Card.objects.create(
        scryfall_id=uuid.uuid4(), name=name, type_line=type_line,
        set_code='tst', set_name='Teste', rarity='rare', **extra)


def make_profile(name):
    return PlayerProfile.objects.create(nickname=name)


def make_deck(owner, name, commander=None, colors='G'):
    return Deck.objects.create(
        owner=owner, name=name, commander=commander or make_card(f'Comandante de {name}'),
        color_identity=colors, is_valid=True)


def make_game(seats, lobby_name=None, **fields):
    """Partida ja em andamento. seats: lista de (perfil, deck)."""
    game = Game.objects.create(status='active', turn_number=1, **fields)
    players = [
        GamePlayer.objects.create(game=game, player=profile, deck=deck, seat_position=position)
        for position, (profile, deck) in enumerate(seats)
    ]
    GameAction.objects.create(game=game, action_type='game_start', display_text='Partida iniciada!',
                              turn_number=1, phase='main1')
    if lobby_name:
        lobby = Lobby.objects.create(name=lobby_name, status='in_game', game=game)
        for position, (profile, deck) in enumerate(seats):
            LobbyPlayer.objects.create(lobby=lobby, player=profile, deck=deck, is_ready=True, seat_position=position)
    return game, players


class TableTestCase(TestCase):
    def login(self, profile):
        session = self.client.session
        session[ACCESS_SESSION_KEY] = True
        session[PLAYER_SESSION_KEY] = str(profile.id)
        session.save()


class CloseGameTests(TableTestCase):
    def setUp(self):
        self.ana = make_profile('Ana')
        self.bia = make_profile('Bia')
        self.caio = make_profile('Caio')
        self.game, _ = make_game(
            [(self.ana, make_deck(self.ana, 'Deck A')), (self.bia, make_deck(self.bia, 'Deck B'))],
            lobby_name='Mesa de teste')
        self.url = reverse('game_close', args=[self.game.id])

    def test_participante_encerra(self):
        self.login(self.ana)
        response = self.client.post(self.url, {'next': '/perfis/ana/'})
        self.assertRedirects(response, '/perfis/ana/', fetch_redirect_response=False)

        self.game.refresh_from_db()
        self.assertEqual(self.game.status, 'finished')
        self.assertIsNotNone(self.game.finished_at)
        self.assertIsNone(self.game.winner)
        self.assertFalse(self.game.players.filter(has_won=True).exists())

        action = GameAction.objects.get(game=self.game, action_type='game_end')
        self.assertEqual(action.display_text, 'Ana encerrou a partida')
        self.assertEqual(action.player.player, self.ana)
        self.assertEqual(Lobby.objects.get(game=self.game).status, 'finished')

    def test_quem_nao_joga_nao_encerra(self):
        self.login(self.caio)
        response = self.client.post(self.url, HTTP_ACCEPT='application/json')
        self.assertEqual(response.status_code, 403)
        self.assertFalse(response.json()['ok'])
        response = self.client.post(self.url)
        self.assertEqual(response.status_code, 302)

        self.game.refresh_from_db()
        self.assertEqual(self.game.status, 'active')
        self.assertIsNone(self.game.finished_at)
        self.assertFalse(GameAction.objects.filter(game=self.game, action_type='game_end').exists())
        self.assertEqual(Lobby.objects.get(game=self.game).status, 'in_game')

    def test_sem_perfil_nao_encerra(self):
        response = self.client.post(self.url)
        self.assertEqual(response.status_code, 302)
        self.game.refresh_from_db()
        self.assertEqual(self.game.status, 'active')

    def test_encerrar_duas_vezes_nao_da_erro(self):
        self.login(self.ana)
        first = self.client.post(self.url, HTTP_ACCEPT='application/json')
        self.assertEqual(first.json(), {'ok': True, 'closed_now': True})
        self.game.refresh_from_db()
        finished_at = self.game.finished_at

        self.login(self.bia)
        second = self.client.post(self.url, HTTP_ACCEPT='application/json')
        self.assertEqual(second.status_code, 200)
        self.assertEqual(second.json(), {'ok': True, 'closed_now': False})
        self.game.refresh_from_db()
        self.assertEqual(self.game.finished_at, finished_at)
        self.assertEqual(GameAction.objects.filter(game=self.game, action_type='game_end').count(), 1)

    def test_partida_com_vencedor_continua_com_vencedor(self):
        winner = self.game.players.get(player=self.bia)
        winner.has_won = True
        winner.save()
        self.game.status = 'finished'
        self.game.winner = winner
        self.game.save()

        self.login(self.ana)
        response = self.client.post(self.url, HTTP_ACCEPT='application/json')
        self.assertEqual(response.json(), {'ok': True, 'closed_now': False})
        self.game.refresh_from_db()
        self.assertEqual(self.game.winner, winner)
        # A mesa que ainda apontava para ela como "em jogo" e acertada
        self.assertEqual(Lobby.objects.get(game=self.game).status, 'finished')

    def test_so_aceita_post(self):
        self.login(self.ana)
        self.assertEqual(self.client.get(self.url).status_code, 405)

    def test_partida_inexistente(self):
        self.login(self.ana)
        self.assertEqual(self.client.post(reverse('game_close', args=[uuid.uuid4()])).status_code, 404)

    def test_avisa_quem_esta_na_mesa(self):
        layer = get_channel_layer()
        channel = async_to_sync(layer.new_channel)()
        async_to_sync(layer.group_add)(f'game_{self.game.id}', channel)

        self.login(self.ana)
        self.client.post(self.url)
        self.assertEqual(async_to_sync(layer.receive)(channel), {'type': 'game_closed', 'by': 'Ana'})

    def test_nao_mexe_em_table_state(self):
        Game.objects.filter(id=self.game.id).update(table_state={'cmd_damage': {'0': {'x': 3}}})
        self.login(self.ana)
        self.client.post(self.url)
        self.game.refresh_from_db()
        self.assertEqual(self.game.table_state, {'cmd_damage': {'0': {'x': 3}}})

    def test_some_das_partidas_em_andamento(self):
        self.login(self.ana)
        home = self.client.get('/lobby/')
        self.assertEqual([seat.game_id for seat in home.context['my_seats']], [self.game.id])
        self.assertContains(home, self.url)

        self.client.post(self.url)
        home = self.client.get('/lobby/')
        self.assertEqual(home.context['my_seats'], [])
        self.assertNotContains(home, self.url)

    def test_placar_da_home_ignora_partida_sem_vencedor(self):
        self.login(self.ana)
        self.client.post(self.url)
        home = self.client.get('/lobby/')
        self.assertEqual(home.context['ranking'], [])
        self.assertIsNone(home.context['me'])

    def test_mesa_nao_leva_para_partida_encerrada(self):
        lobby = Lobby.objects.get(game=self.game)
        self.login(self.ana)
        response = self.client.get(reverse('lobby_detail', args=[lobby.id]))
        self.assertRedirects(response, reverse('game_play', args=[self.game.id]), fetch_redirect_response=False)

        self.client.post(self.url)
        response = self.client.get(reverse('lobby_detail', args=[lobby.id]))
        self.assertRedirects(response, reverse('game_summary', args=[self.game.id]), fetch_redirect_response=False)
        # Quem ficou com a sala de espera aberta nao e mandado para a partida morta
        result = start_game(lobby.id)
        self.assertFalse(result['success'])

    def test_mesa_ao_vivo_de_partida_encerrada_nao_abre(self):
        self.login(self.ana)
        self.client.post(self.url)
        response = self.client.get(reverse('game_play', args=[self.game.id]))
        self.assertRedirects(response, reverse('game_summary', args=[self.game.id]), fetch_redirect_response=False)

    def test_perfil_lista_em_andamento_com_botao(self):
        self.login(self.ana)
        page = self.client.get('/perfis/ana/')
        self.assertContains(page, self.url)
        # No perfil de quem joga com ela o botao tambem aparece (Ana esta na partida)
        self.assertContains(self.client.get('/perfis/bia/'), self.url)
        # Quem nao esta na partida ve a lista sem o botao
        self.login(self.caio)
        self.assertNotContains(self.client.get('/perfis/ana/'), self.url)


def log(game, seat, action_type, text, data=None, turn=1):
    return GameAction.objects.create(
        game=game, player=seat, action_type=action_type, display_text=text, data=data or {},
        turn_number=turn, phase='main1')


class GameSummaryTests(TableTestCase):
    def setUp(self):
        self.ana = make_profile('Ana')
        self.bia = make_profile('Bia')
        self.caio = make_profile('Caio')
        self.duda = make_profile('Duda')
        decks = [make_deck(p, f'Deck {p.nickname}') for p in (self.ana, self.bia, self.caio)]
        self.game, (self.s_ana, self.s_bia, self.s_caio) = make_game(
            list(zip((self.ana, self.bia, self.caio), decks)), lobby_name='Mesa do resumo')
        self.url = reverse('game_summary', args=[self.game.id])

    def play_to_the_end(self):
        """Bia concede, Caio cai por dano de comandante de Ana: Ana vence."""
        game = self.game
        log(game, self.s_ana, 'draw', 'Ana comprou uma carta', {'card': 'Forest'})
        log(game, self.s_ana, 'zone_change', 'Ana comprou uma carta', {'card': 'uma carta', 'from': 'library', 'to': 'hand'})
        log(game, self.s_ana, 'zone_change', 'Ana moveu Forest de hand para battlefield',
            {'card': 'Forest', 'from': 'hand', 'to': 'battlefield'})
        log(game, self.s_ana, 'zone_change', 'Ana moveu Comandante de command para battlefield',
            {'card': 'Comandante', 'from': 'command', 'to': 'battlefield'})
        log(game, self.s_bia, 'zone_change', 'Bia triturou 3: A, B, C',
            {'cards': ['A', 'B', 'C'], 'from': 'library', 'to': 'graveyard', 'mill': True})
        log(game, self.s_bia, 'create_token', 'Bia criou 3x Soldado', {'token_name': 'Soldado', 'count': 3})
        log(game, self.s_ana, 'life_change', 'Bia: 40 -> 31', {'target': 'Bia', 'old': 40, 'new': 31})
        log(game, self.s_bia, 'life_change', 'Bia: 31 -> 35', {'target': 'Bia', 'old': 31, 'new': 35})
        log(game, self.s_ana, 'turn_change', 'Turno 2 - Bia', turn=2)
        log(game, self.s_bia, 'concede', 'Bia concedeu', turn=2)
        log(game, self.s_ana, 'life_change', 'Caio: 40 -> 0', {'target': 'Caio', 'old': 40, 'new': 0}, turn=2)
        log(game, self.s_ana, 'life_change', 'Caio: 0 -> 12', {'target': 'Caio', 'old': 0, 'new': 12}, turn=2)
        log(game, self.s_ana, 'life_change', 'Caio: dano de comandante de Comandante 0 -> 12, vida 12 -> 0',
            {'target': 'Caio', 'commander': 'Comandante', 'old': 0, 'new': 12}, turn=2)
        GamePlayer.objects.filter(id=self.s_bia.id).update(is_alive=False, has_lost=True, life=35)
        GamePlayer.objects.filter(id=self.s_caio.id).update(is_alive=False, has_lost=True, life=0, poison_counters=3)
        GamePlayer.objects.filter(id=self.s_ana.id).update(has_won=True, counters={'green': 2})
        Game.objects.filter(id=game.id).update(status='finished', winner=self.s_ana, turn_number=2)

    def test_precisa_de_perfil(self):
        self.assertEqual(self.client.get(self.url).status_code, 302)

    def test_partida_em_andamento(self):
        self.login(self.ana)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Partida em andamento')
        self.assertContains(response, reverse('game_close', args=[self.game.id]))
        self.assertContains(response, 'Voltar para a mesa')
        self.assertFalse(response.context['show_life_chart'])
        # Quem nao joga ve o resumo, sem os botoes da partida
        self.login(self.duda)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, reverse('game_close', args=[self.game.id]))
        self.assertNotContains(response, 'Voltar para a mesa')

    def test_partida_com_vencedor(self):
        self.play_to_the_end()
        self.login(self.duda)
        # sessao, perfil (3x: middleware, view, barra), partida, jogadores, registro, comandantes, mesa
        with self.assertNumQueries(10):
            response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Ana venceu')
        context = response.context
        self.assertEqual([seat.player.nickname for seat in context['ranked']], ['Ana', 'Caio', 'Bia'])
        by_name = {seat.player.nickname: seat for seat in context['seats']}
        self.assertEqual(by_name['Ana'].state[0], 'Venceu')
        self.assertEqual(by_name['Bia'].exit, {'order': 1, 'cause': 'concede', 'commander': None})
        # A primeira queda de Caio foi desfeita (vida voltou); vale a do dano de comandante
        self.assertEqual(by_name['Caio'].exit, {'order': 2, 'cause': 'commander', 'commander': 'Comandante'})
        ana, bia, caio = (by_name[name].numbers for name in ('Ana', 'Bia', 'Caio'))
        self.assertEqual((ana['draws'], ana['onto_field'], ana['commander_casts']), (2, 2, 1))
        self.assertEqual((bia['to_graveyard'], bia['tokens']), (3, 3))
        self.assertEqual((bia['life_lost'], bia['life_gained']), (9, 4))
        self.assertEqual((caio['life_lost'], caio['life_gained']), (52, 12))
        self.assertTrue(context['show_life_chart'])
        self.assertEqual(context['page_data']['life'][self.s_caio.seat_position][-1][1], 0)
        self.assertEqual(len(context['page_data']['log']), context['log_total'])
        self.assertEqual(context['log_total'], 14)

    def test_dano_de_comandante_e_marcadores(self):
        from .models import GameObject
        commander = GameObject.objects.create(
            game=self.game, card=self.s_ana.deck.commander, owner=self.s_ana, controller=self.s_ana,
            zone='command', is_commander=True, commander_cast_count=2)
        Game.objects.filter(id=self.game.id).update(table_state={
            'cmd_damage': {str(self.s_bia.seat_position): {str(commander.id): 21, 'lixo': 'x'}},
            'titles': {'monarch': self.s_caio.seat_position},
        })
        GamePlayer.objects.filter(id=self.s_bia.id).update(poison_counters=4, counters={'red': 2, 'blue': 0})
        self.login(self.ana)
        response = self.client.get(self.url)
        by_name = {seat.player.nickname: seat for seat in response.context['seats']}
        hit = by_name['Bia'].damage[0]
        self.assertEqual((hit['name'], hit['amount'], hit['lethal'], hit['owner']),
                         (self.s_ana.deck.commander.name, 21, True, self.s_ana))
        self.assertEqual(by_name['Bia'].marks, [{'color': 'red', 'label': 'vermelho', 'amount': 2}])
        self.assertEqual(by_name['Ana'].commanders[0]['casts'], 2)
        self.assertTrue(by_name['Caio'].is_monarch)
        self.assertContains(response, '4 de veneno')

    def test_encerrada_sem_vencedor(self):
        self.login(self.ana)
        self.client.post(reverse('game_close', args=[self.game.id]))
        response = self.client.get(self.url)
        self.assertContains(response, 'Encerrada sem vencedor')
        self.assertContains(response, 'Ana encerrou a partida em')
        self.assertEqual({seat.state[0] for seat in response.context['seats']}, {'Sem resultado'})
        self.assertNotContains(response, reverse('game_close', args=[self.game.id]))
        # O aviso de encerramento nao conta como jogada nem estica o tempo de jogo
        self.assertEqual(response.context['seats'][0].numbers['actions'], 0)
        self.assertIsNone(response.context['duration'])

    def test_encerrada_pelo_botao_da_mesa(self):
        """A mesa (consumer) grava o encerramento como acao 'manual', dias depois da ultima jogada."""
        Game.objects.filter(id=self.game.id).update(status='finished', finished_at=timezone.now())
        closing = log(self.game, self.s_bia, 'manual', 'Bia encerrou a partida', turn=2)
        GameAction.objects.filter(id=closing.id).update(timestamp=timezone.now() + timedelta(days=3))
        self.game.refresh_from_db()
        before = GameAction.objects.filter(game=self.game).exclude(id=closing.id).latest('timestamp').timestamp

        self.assertEqual(last_plays([self.game])[self.game.id], before)
        self.login(self.ana)
        response = self.client.get(self.url)
        self.assertContains(response, 'Encerrada sem vencedor')
        self.assertContains(response, 'Bia encerrou a partida em')
        self.assertEqual({seat.state[0] for seat in response.context['seats']}, {'Sem resultado'})

    def test_partida_inexistente(self):
        self.login(self.ana)
        self.assertEqual(self.client.get(reverse('game_summary', args=[uuid.uuid4()])).status_code, 404)


def script(game, start, steps):
    """Registro com horario marcado. steps: (segundos desde o inicio, assento, tipo, texto, dados, turno)."""
    Game.objects.filter(id=game.id).update(created_at=start)
    GameAction.objects.filter(game=game).update(timestamp=start)
    for seconds, seat, action_type, text, data, turn in steps:
        action = log(game, seat, action_type, text, data, turn=turn)
        GameAction.objects.filter(id=action.id).update(timestamp=start + timedelta(seconds=seconds))


class InsightsTests(TableTestCase):
    """Analises tiradas do registro: turnos, ordem, saidas, variacoes de vida e cartas."""

    def setUp(self):
        self.ana = make_profile('Ana')
        self.bia = make_profile('Bia')
        self.caio = make_profile('Caio')
        decks = [make_deck(p, f'Deck {p.nickname}') for p in (self.ana, self.bia, self.caio)]
        self.game, (self.s_ana, self.s_bia, self.s_caio) = make_game(
            list(zip((self.ana, self.bia, self.caio), decks)), lobby_name='Mesa das analises')
        self.url = reverse('game_summary', args=[self.game.id])
        self.commander = 'Comandante de Deck Ana'

    def play(self):
        """Bia comeca; Caio passa o turno 2 em 4 s; Bia zera Caio; Ana derruba Bia com o comandante."""
        ana, bia, caio = self.s_ana, self.s_bia, self.s_caio
        hit = 'Bia: dano de comandante de Comandante de Deck Ana'
        script(self.game, timezone.now() - timedelta(hours=2), [
            (0, bia, 'starting_player', 'Bia começa', {'seat': 1, 'roll': 17, 'player': 'Bia'}, 1),
            (10, bia, 'zone_change', 'Bia baixou Forest', {'card': 'Forest', 'from': 'hand', 'to': 'battlefield', 'row': 'lands'}, 1),
            (20, bia, 'zone_change', 'Bia baixou Sol Ring', {'card': 'Sol Ring', 'from': 'hand', 'to': 'battlefield', 'row': 'creatures'}, 1),
            (25, bia, 'zone_change', 'Bia moveu uma carta', {'card': 'uma carta virada', 'from': 'hand', 'to': 'battlefield'}, 1),
            (60, bia, 'turn_change', 'Turno 2 - Caio', {}, 2),
            (64, caio, 'turn_change', 'Turno 3 - Ana', {}, 3),
            (70, ana, 'zone_change', 'Ana conjurou o comandante', {'card': self.commander, 'from': 'command', 'to': 'battlefield'}, 3),
            (80, ana, 'zone_change', 'Ana baixou Llanowar Elves', {'card': 'Llanowar Elves', 'from': 'hand', 'to': 'battlefield'}, 3),
            (90, ana, 'life_change', f'{hit} 0 -> 10, vida 40 -> 30', {'target': 'Bia', 'commander': self.commander, 'old': 0, 'new': 10}, 3),
            (95, ana, 'life_change', f'{hit} 10 -> 21, vida 30 -> 19', {'target': 'Bia', 'commander': self.commander, 'old': 10, 'new': 21}, 3),
            (184, ana, 'turn_change', 'Turno 4 - Bia', {}, 4),
            (200, bia, 'life_change', 'Caio: 40 -> 0', {'target': 'Caio', 'old': 40, 'new': 0}, 4),
            (244, bia, 'turn_change', 'Turno 5 - Ana', {}, 5),
            (250, ana, 'life_change', f'{hit} 21 -> 40, vida 19 -> 0', {'target': 'Bia', 'commander': self.commander, 'old': 21, 'new': 40}, 5),
            (304, ana, 'manual', 'Ana embaralhou a biblioteca', {}, 5),
        ])
        GamePlayer.objects.filter(id__in=[bia.id, caio.id]).update(is_alive=False, has_lost=True, life=0)
        GamePlayer.objects.filter(id=ana.id).update(has_won=True)
        Game.objects.filter(id=self.game.id).update(status='finished', winner=ana, turn_number=5)
        self.game.refresh_from_db()
        return list(GamePlayer.objects.filter(game=self.game).select_related('player', 'deck__commander').order_by('seat_position'))

    def digest(self):
        from .insights import digests
        seats = self.play()
        return digests([self.game], {self.game.id: seats})[self.game.id]

    def test_turnos_ordem_e_tempo(self):
        value = self.digest()
        self.assertEqual((value['size'], value['turns'], value['winner'], value['start']), (3, 5, 0, 1))
        # (turno, de quem, segundos, jogadas): troca de turno e sorteio nao contam como jogada
        self.assertEqual(value['turn_list'], [(1, 1, 60, 3), (2, 2, 4, 0), (3, 0, 120, 4), (4, 1, 60, 1), (5, 0, 60, 2)])
        ana, bia, caio = (value['seats'][pos] for pos in (0, 1, 2))
        self.assertEqual([seat['order'] for seat in (ana, bia, caio)], [2, 0, 1])
        self.assertEqual((ana['turns'], ana['turn_seconds'], ana['longest']), (2, 180, (120, 3)))
        self.assertEqual((bia['turns'], bia['turn_seconds']), (2, 120))
        # Turno passado em menos de 10 s nao entra na media de tempo
        self.assertEqual((caio['turns'], caio['skipped'], caio['turn_seconds']), (0, 1, 0))
        self.assertEqual((value['turns_played'], value['turn_seconds']), (4, 300))

    def test_saidas_colocacao_e_autor(self):
        value = self.digest()
        ana, bia, caio = (value['seats'][pos] for pos in (0, 1, 2))
        self.assertEqual((ana['place'], bia['place'], caio['place']), (1, 2, 3))
        self.assertIsNone(ana['exit'])
        self.assertEqual(caio['exit'], {'order': 1, 'turn': 4, 'cause': 'life', 'commander': None, 'by': None})
        # So o dano de comandante diz quem eliminou
        self.assertEqual(bia['exit'], {'order': 2, 'turn': 5, 'cause': 'commander', 'commander': self.commander, 'by': 0})
        # A lideranca so aparece quando alguem fica sozinho na frente
        self.assertEqual([(lead['turn'], lead['pos'], lead['first']) for lead in value['leads']], [(4, 0, True)])

    def test_variacoes_de_vida_juntam_cliques(self):
        value = self.digest()
        swings = [(s['pos'], s['before'], s['after'], s['turn'], s['by']) for s in value['swings']]
        # Os dois cliques seguidos em Bia viram uma queda so (40 -> 19)
        self.assertEqual(swings, [(2, 40, 0, 4, 1), (1, 40, 19, 3, 0), (1, 19, 0, 5, 0)])
        self.assertEqual(value['swings'][1]['commanders'], [self.commander])

    def test_cartas_e_comandante(self):
        value = self.digest()
        ana, bia = value['seats'][0], value['seats'][1]
        self.assertEqual((ana['casts'], ana['cast_turn'], ana['cast_own_turn']), (1, 3, 1))
        self.assertEqual(dict(ana['played']), {self.commander: 1, 'Llanowar Elves': 1})
        # Terreno e carta escondida ficam fora das cartas jogadas
        self.assertEqual((bia['lands'], bia['onto_field'], dict(bia['played'])), (1, 3, {'Sol Ring': 1}))
        self.assertEqual(sorted(name for name, _uses, _pos in value['top_cards']),
                         [self.commander, 'Llanowar Elves', 'Sol Ring'])

    def test_resumo_guardado_nao_consulta_de_novo(self):
        from .insights import digests
        seats = self.play()
        digests([self.game], {self.game.id: seats})
        with self.assertNumQueries(0):
            digests([self.game], {self.game.id: seats})

    def test_pagina_da_partida_mostra_as_analises(self):
        self.play()
        self.login(self.ana)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        story = response.context['story']
        self.assertEqual((story['longest']['seat'].player.nickname, story['longest']['turn'], story['longest']['text']),
                         ('Ana', 3, '2 min'))
        self.assertEqual(story['skipped'], 1)
        titles = [moment['title'] for moment in story['moments']]
        self.assertEqual(titles[0], 'Bia começa a partida')
        self.assertEqual(titles[-1], 'Ana vence')
        self.assertIn('Caio sai da partida', titles)
        self.assertEqual([(s['seat'].player.nickname, s['delta']) for s in story['swings']],
                         [('Caio', -40), ('Bia', -21), ('Bia', -19)])
        self.assertTrue(response.context['show_pace'])
        self.assertEqual(response.context['page_data']['pace'][2], [3, 0, 120, 4])
        for heading in ('Momentos da partida', 'Maiores variações de vida', 'Ritmo e tempo de cada um', 'Cartas mais mexidas'):
            self.assertContains(response, heading)

    def test_partida_sem_troca_de_turno_nao_inventa_tempo(self):
        """Partida antiga ou curta: sem turnos no registro, o painel de ritmo nao aparece."""
        GamePlayer.objects.filter(id=self.s_ana.id).update(has_won=True)
        Game.objects.filter(id=self.game.id).update(status='finished', winner=self.s_ana)
        self.login(self.ana)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.context['show_pace'])
        self.assertEqual(response.context['story']['swings'], [])
        self.assertNotContains(response, 'Ritmo e tempo de cada um')
        self.assertNotContains(response, 'Maiores variações de vida')
        self.assertNotContains(response, 'Cartas mais mexidas')


# PENDENCIAS: pagina da partida para quem assiste
class SpectatorPageTests(TableTestCase):
    """Quem tem o acesso da mesa e um perfil, mas nao esta sentado, abre a partida so para assistir."""

    def setUp(self):
        from .models import GameObject
        self.ana, self.beto, self.visita = make_profile('Ana'), make_profile('Beto'), make_profile('Visita')
        self.game, self.players = make_game([(self.ana, make_deck(self.ana, 'A')), (self.beto, make_deck(self.beto, 'B'))])
        self.secret = make_card('Segredo da Mao da Ana', 'Instant')
        GameObject.objects.create(game=self.game, card=self.secret, owner=self.players[0], controller=self.players[0], zone='hand')
        self.url = reverse('game_play', args=[self.game.id])

    def test_quem_nao_esta_sentado_abre_a_mesa_como_espectador(self):
        self.login(self.visita)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'const mySeat = -1;')
        self.assertContains(response, 'const IS_SPECTATOR = true;')
        # A pagina nao leva carta de ninguem: o estado vem pelo WebSocket, ja filtrado
        self.assertNotContains(response, self.secret.name)
        self.assertNotIn('zones_data', response.context)

    def test_quem_esta_sentado_continua_jogando(self):
        self.login(self.beto)
        response = self.client.get(self.url)
        self.assertContains(response, 'const mySeat = 1;')
        self.assertContains(response, 'const IS_SPECTATOR = false;')
        self.login(self.ana)
        self.assertContains(self.client.get(self.url), 'const mySeat = 0;')

    def test_sem_acesso_ou_sem_perfil_continua_barrado(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.url.startswith('/login/'))
        session = self.client.session
        session[ACCESS_SESSION_KEY] = True
        session.save()
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.url.startswith('/perfis/'))

    def test_quem_assiste_nao_joga_nem_encerra_pela_pagina(self):
        self.login(self.visita)
        response = self.client.post(self.url, data='{"action": "change_life", "delta": -5}', content_type='application/json')
        self.assertEqual(response.status_code, 403)
        self.client.post(reverse('game_close', args=[self.game.id]))
        self.game.refresh_from_db()
        self.assertEqual(self.game.status, 'active')

    def test_partida_encerrada_sem_vencedor_leva_ao_resumo(self):
        self.game.status = 'finished'
        self.game.finished_at = timezone.now()
        self.game.save()
        self.login(self.visita)
        self.assertRedirects(self.client.get(self.url), reverse('game_summary', args=[self.game.id]), fetch_redirect_response=False)
