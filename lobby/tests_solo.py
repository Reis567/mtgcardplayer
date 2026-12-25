"""BOT-TELA: testes da entrada da partida contra a maquina (formulario, criacao e os dois atalhos)."""
from django.urls import reverse
from django.utils.html import escape

from decks.models import Deck
from engine.bot import LEVEL_NAMES, LEVEL_NOTES, LEVELS, LIMITS, MAX_BOTS
from engine.bot.tests import make_deck
from game.models import Game, GameObject
from game.tests import TableTestCase, make_profile


class SoloEntryTests(TableTestCase):
    def setUp(self):
        self.ana = make_profile('Ana')
        self.bia = make_profile('Bia')
        self.deck = make_deck(self.ana, 'Deck da Ana')
        self.other = make_deck(self.bia, 'Deck da Bia')
        self.url = reverse('solo_new')

    def post(self, **data):
        self.login(self.ana)
        return self.client.post(self.url, data)

    def test_sem_perfil_vai_escolher_o_perfil_e_volta(self):
        response = self.client.get(self.url + '?deck=%s' % self.deck.id)
        self.assertEqual(response.status_code, 302)
        self.assertIn('next=', response['Location'])
        self.assertIn('solo', response['Location'])

    def test_formulario_traz_os_quatro_niveis_com_a_linha_de_como_cada_um_joga(self):
        self.login(self.ana)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        setup = response.context['setup']
        self.assertEqual([level['key'] for level in setup['levels']], list(LEVELS))
        for level in setup['levels']:
            self.assertEqual(level['name'], LEVEL_NAMES[level['key']])
            self.assertEqual(level['note'], LEVEL_NOTES[level['key']])
            self.assertIn('img/bot/%s.svg' % level['key'], level['avatar'])
        self.assertEqual(setup['max_bots'], MAX_BOTS)
        self.assertEqual(setup['bots'], [{'level': 'medio', 'deck': ''}])
        # os decks validos da mesa entram na busca, os meus e os dos outros
        self.assertEqual({deck['name'] for deck in response.context['decks']}, {'Deck da Ana', 'Deck da Bia'})

    def test_lista_do_que_o_bot_nao_faz_vem_do_motor_e_recolhida(self):
        self.login(self.ana)
        response = self.client.get(self.url)
        html = response.content.decode()
        self.assertEqual(tuple(response.context['limits']), tuple(LIMITS))
        for line in LIMITS:
            self.assertIn(escape(line), html)
        # recolhida por padrao: a pagina fica curta e "Comecar partida" a vista
        self.assertIn('<details class="panel limits-box" id="soloLimits">', html)
        self.assertIn('%d pontos' % len(LIMITS), html)

    def test_sem_escolha_vem_o_meu_deck_e_o_endereco_pode_trazer_outro(self):
        self.login(self.ana)
        self.assertEqual(self.client.get(self.url).context['setup']['deck'], str(self.deck.id))
        chosen = self.client.get(self.url + '?deck=%s' % self.other.id).context['setup']['deck']
        self.assertEqual(chosen, str(self.other.id))
        self.assertFalse(self.client.get(self.url).context['notice'])
        # deck que nao existe ou invalido: volta para o meu, avisando (ninguem comeca com outro deck sem notar)
        Deck.objects.filter(id=self.other.id).update(is_valid=False)
        for asked in (str(self.other.id), 'lixo'):
            response = self.client.get(self.url + '?deck=%s' % asked)
            self.assertEqual(response.context['setup']['deck'], str(self.deck.id))
            self.assertIn('não pode ser usado', response.context['notice'])
            self.assertIn('Deck da Ana', response.context['notice'])
            self.assertContains(response, 'id="soloNotice"')

    def test_criar_abre_a_mesa_direto_com_os_bots_nos_niveis_pedidos(self):
        response = self.post(deck=str(self.deck.id), speed='fast', bot_level=['noob', 'hard'], bot_deck=['', str(self.other.id)])
        game = Game.objects.get()
        self.assertRedirects(response, reverse('game_play', args=[game.id]), fetch_redirect_response=False)
        self.assertEqual(game.kind, 'solo')
        self.assertEqual(game.status, 'active')
        players = list(game.players.select_related('player', 'deck').order_by('seat_position'))
        self.assertEqual(players[0].player_id, self.ana.id)
        self.assertEqual(players[0].deck_id, self.deck.id)
        self.assertEqual([seat.player.bot_level for seat in players[1:]], ['noob', 'hard'])
        self.assertEqual(players[2].deck_id, self.other.id)
        self.assertEqual(game.table_state['bot']['speed'], 'fast')
        # a mao inicial ja foi comprada: a minha com 7, pronta para o mulligan; os bots ja decidiram a deles
        hands = [GameObject.objects.filter(game=game, owner=seat, zone='hand').count() for seat in players]
        self.assertEqual(hands[0], 7)
        for size in hands[1:]:
            self.assertTrue(4 <= size <= 7, hands)

    def test_pausar_e_soltar_em_silencio_nao_escreve_no_registro(self):
        # o "passo a passo" da tela pausa e solta os bots a cada jogada: com `quiet` o registro nao enche
        from engine.bot import actions
        from game.models import GameAction
        self.post(deck=str(self.deck.id), bot_level=['medio'], bot_deck=[''])
        game = Game.objects.get()
        seat = game.players.get(seat_position=0)

        def control(**data):
            game.refresh_from_db()
            return actions.handle(None, 'bot_control', data, game, seat)

        before = GameAction.objects.filter(game=game).count()
        self.assertTrue(control(op='pause', quiet=True)['success'])
        game.refresh_from_db()
        self.assertTrue(game.table_state['bot']['paused'])
        self.assertTrue(control(op='resume', quiet=True)['success'])
        game.refresh_from_db()
        self.assertFalse(game.table_state['bot']['paused'])
        self.assertEqual(GameAction.objects.filter(game=game).count(), before)
        # sem `quiet` continua escrevendo, como antes
        control(op='pause')
        self.assertEqual(GameAction.objects.filter(game=game).count(), before + 1)

    def test_lista_do_deck_vem_em_grupos_e_diz_quanto_o_bot_joga(self):
        self.login(self.ana)
        response = self.client.get(reverse('solo_deck', args=[self.other.id]))
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data['name'], 'Deck da Bia')
        self.assertEqual(data['commanders'][0]['name'], self.other.commander.name)
        self.assertEqual(data['main'], sum(row.quantity for row in self.other.cards.all()))
        self.assertEqual(data['total'], self.other.card_count())
        self.assertEqual(sum(group['count'] for group in data['groups']), data['main'])
        self.assertTrue(0 <= data['bot_plays'] <= data['main'])
        for group in data['groups']:
            for card in group['cards']:
                self.assertIn(card['bot'], ('ok', 'part', 'no'))
                self.assertEqual(bool(card['left']), card['bot'] == 'part')
                self.assertEqual(bool(card['why']), card['bot'] != 'ok')
        # deck que nao existe ou nao vale: 404 com a frase pronta
        import uuid
        missing = self.client.get(reverse('solo_deck', args=[uuid.uuid4()]))
        self.assertEqual(missing.status_code, 404)
        self.assertIn('error', missing.json())

    def test_passo_a_passo_e_aceito_e_a_partida_nasce_no_ritmo_normal(self):
        response = self.client.get(self.url) if False else None
        self.login(self.ana)
        page = self.client.get(self.url)
        self.assertContains(page, 'value="step"')
        self.assertContains(page, 'Passo a passo')
        self.assertContains(page, 'O que cada nível faz')
        self.post(deck=str(self.deck.id), speed='step', bot_level=['medio'], bot_deck=[''])
        game = Game.objects.get()
        self.assertEqual(game.table_state['bot']['speed'], 'normal')

    def test_tres_oponentes_cabem(self):
        self.post(deck=str(self.deck.id), bot_level=['noob', 'medio', 'hard'], bot_deck=['', '', ''])
        game = Game.objects.get()
        self.assertEqual(game.players.count(), 1 + MAX_BOTS)

    def test_pedido_ruim_volta_ao_formulario_com_o_motivo_e_nao_cria_partida(self):
        cases = [
            (dict(bot_level=['medio']), 'Escolha o deck'),
            (dict(deck=str(self.deck.id)), 'pelo menos um oponente'),
            (dict(deck=str(self.deck.id), bot_level=['impossivel']), 'desconhecido'),
            # pedido torto nao vira outra coisa calado: quatro bots, ritmo inventado, deck de bot que nao e um deck
            (dict(deck=str(self.deck.id), bot_level=['noob', 'medio', 'bom', 'hard']), 'de 1 a 3 oponentes'),
            (dict(deck=str(self.deck.id), bot_level=['medio'], speed='warp'), 'Ritmo desconhecido'),
            (dict(deck=str(self.deck.id), bot_level=['medio'], bot_deck=['lixo']), 'não está mais disponível'),
        ]
        for data, message in cases:
            response = self.post(**data)
            self.assertEqual(response.status_code, 200)
            self.assertContains(response, message)
        self.assertFalse(Game.objects.exists())

    def test_deck_de_bot_que_saiu_do_ar_e_recusado_e_a_escolha_do_resto_fica(self):
        Deck.objects.filter(id=self.other.id).update(is_valid=False)
        response = self.post(deck=str(self.deck.id), speed='slow', bot_level=['bom'], bot_deck=[str(self.other.id)])
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'não está mais disponível')
        self.assertFalse(Game.objects.exists())
        setup = response.context['setup']
        self.assertEqual((setup['deck'], setup['speed'], setup['bots']), (str(self.deck.id), 'slow', [{'level': 'bom', 'deck': ''}]))

    def test_inicio_leva_ao_formulario_e_o_deck_que_nao_fecha_nao_oferece_a_partida(self):
        self.login(self.ana)
        self.assertContains(self.client.get(reverse('lobby_list')), 'href="%s"' % self.url)
        # o deck de teste nao tem 100 cartas: a pagina dele nao oferece mesa nem partida contra a maquina
        page = self.client.get(reverse('deck_detail', args=[self.deck.id]))
        self.assertNotContains(page, 'id="soloButton"')
