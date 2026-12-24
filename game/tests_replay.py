"""REPLAY: testes dos retratos da mesa (o que e gravado e o que nunca e) e da pagina de replay."""
import json
import re
import time
from datetime import timedelta
from pathlib import Path

from django.conf import settings
from django.test import TransactionTestCase
from django.urls import reverse
from django.utils import timezone

from accounts.models import PlayerProfile
from accounts.views import ACCESS_SESSION_KEY, PLAYER_SESSION_KEY
from realtime import consumers, undo_store
from realtime.tests import make_card, make_game

from . import replay
from .models import Game, GameAction, GameObject, GamePlayer, GameReplayFrame
from .views import close_game


class ReplayBase(TransactionTestCase):
    def setUp(self):
        for store in (consumers._presence, consumers._game_conns, consumers._recent_cids):
            store.clear()
        undo_store.forget_memory(consumers._undo)
        replay._purged_at[0] = time.monotonic()   # a limpeza periodica tem o seu teste
        self.game, self.seats = make_game(hand=3, library=6)
        self.a, self.b = self.seats

    def act(self, gp, action, data=None, game=None):
        consumer = consumers.GameConsumer()
        consumer.game_id = str((game or self.game).id)
        consumer.player_id = str(gp.player_id)
        consumer.seat = gp.seat_position
        run = consumers.GameConsumer.__dict__['execute_game_action'].func
        result = run(consumer, action, {} if data is None else data)
        self.assertTrue(result.get('success'), (action, result))
        return result

    def zone(self, gp, zone):
        return list(GameObject.objects.filter(game=gp.game, owner=gp, zone=zone).select_related('card').order_by('zone_position'))

    def frames(self, game=None):
        return {row.turn: (row.kind, replay.unpack(row.data))
                for row in GameReplayFrame.objects.filter(game=game or self.game)}

    def login(self, profile):
        session = self.client.session
        session[ACCESS_SESSION_KEY] = True
        session[PLAYER_SESSION_KEY] = str(profile.id)
        session.save()


class ReplayFrameTests(ReplayBase):
    """O retrato do fim do turno: o que quem assiste ve, e nada alem disso."""

    def test_passar_o_turno_grava_a_mesa_como_ela_estava_no_fim_dele(self):
        first, second, kept = self.zone(self.a, 'hand')
        self.act(self.a, 'move_card', {'object_id': str(first.id), 'zone': 'battlefield'})
        self.act(self.a, 'tap_card', {'object_id': str(first.id)})
        self.act(self.a, 'add_counter', {'object_id': str(first.id), 'counter_type': '+1/+1'})
        self.act(self.a, 'move_card', {'object_id': str(second.id), 'zone': 'graveyard'})
        self.act(self.a, 'change_life', {'target_seat': 1, 'delta': -4})
        self.act(self.a, 'poison', {'target_seat': 1, 'delta': 2})
        self.assertEqual(self.frames(), {})          # nada e gravado antes de o turno acabar
        self.act(self.a, 'next_turn')

        frames = self.frames()
        self.assertEqual(list(frames), [1])
        kind, frame = frames[1]
        self.assertEqual((kind, frame['turn'], frame['active']), ('turn', 1, 0))
        mine, theirs = frame['players']
        self.assertEqual((mine['s'], mine['life'], mine['hand'], mine['lib']), (0, 40, 1, 6))
        self.assertEqual((theirs['life'], theirs['poison'], theirs['hand'], theirs['lib']), (36, 2, 3, 6))
        # Virada no fim do turno: o retrato e de antes de o passar de turno mexer em qualquer coisa
        self.assertEqual(mine['bf'], [{'i': replay.short_id(first.id), 'r': 'c', 't': 1, 'n': {'+1/+1': 1}, 'c': first.card_id}])
        self.assertEqual(mine['gy'], [{'c': second.card_id}])
        self.assertEqual([card['c'] for card in mine['cmd']], [self.zone(self.a, 'command')[0].card_id])
        # A carta que ficou na mao nao esta em lugar nenhum do retrato
        self.assertNotIn(kept.card_id, [card.get('c') for player in frame['players']
                                        for zone in ('bf', 'gy', 'ex', 'cmd') for card in player[zone]])

    def test_mao_e_biblioteca_nunca_entram_no_retrato_nem_na_pagina(self):
        hidden = {obj.card.name for gp in self.seats for zone in ('hand', 'library') for obj in self.zone(gp, zone)}
        shown = self.zone(self.a, 'hand')[0]
        hidden.discard(shown.card.name)
        self.act(self.a, 'move_card', {'object_id': str(shown.id), 'zone': 'battlefield'})
        self.act(self.a, 'next_turn')
        self.act(self.b, 'next_turn')
        self.act(self.b, 'concede')
        hidden_ids = {obj.card_id for gp in self.seats for zone in ('hand', 'library') for obj in self.zone(gp, zone)}

        for _kind, frame in self.frames().values():
            text = json.dumps(frame)
            for player in frame['players']:
                self.assertEqual(set(player) - {'s', 'life', 'poison', 'alive', 'hand', 'lib', 'bf', 'gy', 'ex', 'cmd'}, set())
                self.assertIsInstance(player['hand'], int)
                self.assertIsInstance(player['lib'], int)
                for zone in ('bf', 'gy', 'ex', 'cmd'):
                    for card in player[zone]:
                        self.assertNotIn(card.get('c'), hidden_ids)
            for name in hidden:
                self.assertNotIn(name, text)

        self.login(self.a.player)
        page = self.client.get(reverse('game_replay', args=[self.game.id]))
        self.assertEqual(page.status_code, 200)
        body = page.content.decode()
        self.assertIn(shown.card.name, body)
        for name in hidden:
            self.assertNotIn(name, body)

    def test_carta_virada_para_baixo_entra_sem_dizer_qual_e(self):
        secret = self.zone(self.a, 'hand')[0]
        self.act(self.a, 'move_card', {'object_id': str(secret.id), 'zone': 'battlefield', 'face_down': True})
        self.act(self.a, 'tap_card', {'object_id': str(secret.id)})
        # Comandante virado para baixo tambem nao e apontado como comandante
        commander = self.zone(self.b, 'command')[0]
        self.act(self.b, 'move_card', {'object_id': str(commander.id), 'zone': 'battlefield', 'face_down': True})
        self.act(self.a, 'next_turn')

        frame = self.frames()[1][1]
        mine, theirs = frame['players']
        self.assertEqual(mine['bf'], [{'i': replay.short_id(secret.id), 'r': mine['bf'][0]['r'], 't': 1, 'fd': 1}])
        self.assertEqual(set(theirs['bf'][0]) - {'i', 'r', 'fd'}, set())
        self.assertNotIn(secret.card.name, json.dumps(frame))

        self.login(self.b.player)
        body = self.client.get(reverse('game_replay', args=[self.game.id])).content.decode()
        self.assertNotIn(secret.card.name, body)
        self.assertNotIn('"%d"' % secret.card_id, body)        # nem a carta entra na lista de cartas da pagina
        # Desvirada no turno seguinte, passa a aparecer dali em diante (e so dali)
        self.act(self.b, 'next_turn')
        self.act(self.a, 'face_down', {'object_id': str(secret.id)})
        self.act(self.a, 'next_turn')
        frames = self.frames()
        self.assertNotIn(secret.card.name, json.dumps(frames[1][1]) + json.dumps(frames[2][1]))
        self.assertEqual(frames[3][1]['players'][0]['bf'][0].get('c'), secret.card_id)

    def test_ficha_anexo_anotacao_e_dano_de_comandante(self):
        host, aura = self.zone(self.a, 'hand')[:2]
        for card in (host, aura):
            self.act(self.a, 'move_card', {'object_id': str(card.id), 'zone': 'battlefield'})
        self.act(self.a, 'attach', {'object_id': str(aura.id), 'target_id': str(host.id)})
        self.act(self.a, 'card_note', {'object_id': str(host.id), 'text': 'ataca'})
        self.act(self.a, 'create_token', {'token_name': 'Goblin', 'token_type': 'Creature Token', 'token_power': '1',
                                          'token_toughness': '1', 'token_image': 'https://cards.scryfall.io/normal/front/a/b/x.jpg'})
        commander = self.zone(self.a, 'command')[0]
        self.act(self.a, 'commander_damage', {'target_seat': 1, 'commander_id': str(commander.id), 'delta': 5})
        self.act(self.a, 'next_turn')

        frame = self.frames()[1][1]
        self.assertEqual(frame['attach'], {replay.short_id(aura.id): replay.short_id(host.id)})
        self.assertEqual(frame['notes'], {replay.short_id(host.id): 'ataca'})
        self.assertEqual(frame['cmd'], [[1, 0, commander.card_id, 5]])
        token = next(card for card in frame['players'][0]['bf'] if 'tk' in card)
        self.assertEqual(token['tk'], ['Goblin', 'Creature Token', '1', '1', ''])
        self.assertEqual(token['a'], 'https://cards.scryfall.io/normal/front/a/b/x.jpg')

    def test_dia_e_noite_ficam_no_retrato_e_a_pagina_os_mostra(self):
        """Achados REPLAY-11 e 12: a mesa do replay diz se era dia ou noite e marca a carta anotada."""
        self.act(self.a, 'next_turn')
        self.act(self.b, 'set_daynight', {'value': 'night'})
        self.act(self.b, 'next_turn')
        self.act(self.a, 'set_daynight', {'value': None})
        self.act(self.a, 'next_turn')
        frames = self.frames()
        self.assertNotIn('daynight', frames[1][1])
        self.assertEqual(frames[2][1]['daynight'], 'night')
        self.assertNotIn('daynight', frames[3][1])
        self.login(self.a.player)
        response = self.client.get(reverse('game_replay', args=[self.game.id]))
        turns = response.context['page_data']['turns']
        self.assertEqual([turn['frame'].get('daynight') for turn in turns[:3]], [None, 'night', None])
        html = response.content.decode()
        self.assertIn('js/replay.js', html)             # a mesa e desenhada pelo script do replay,
        script = (Path(settings.BASE_DIR) / 'static' / 'js' / 'replay.js').read_text(encoding='utf-8')
        self.assertIn('rpDayNight', script)             # que poe a etiqueta Dia/Noite
        self.assertIn('rp-badge-a', script)             # e o sinal de anotacao na miniatura

    def test_fim_de_partida_grava_o_ultimo_retrato(self):
        self.act(self.a, 'next_turn')
        self.act(self.b, 'change_life', {'target_seat': 0, 'delta': -40})
        self.assertEqual(Game.objects.get(id=self.game.id).status, 'finished')
        frames = self.frames()
        self.assertEqual({turn: kind for turn, (kind, _frame) in frames.items()}, {1: 'turn', 2: 'end'})
        self.assertEqual((frames[2][1]['players'][0]['life'], frames[2][1]['players'][0]['alive']), (0, False))

    def test_encerrar_pela_mesa_e_pelas_paginas_grava_o_ultimo_retrato(self):
        self.act(self.a, 'close_game')
        self.assertEqual(self.frames()[1][0], 'end')
        other, seats = make_game()
        gp = GamePlayer.objects.select_related('player').get(id=seats[0].id)
        self.assertTrue(close_game(Game.objects.get(id=other.id), gp))
        self.assertEqual(self.frames(other)[1][0], 'end')

    def test_turno_desfeito_e_passado_de_novo_fica_com_um_retrato_so(self):
        card = self.zone(self.a, 'hand')[0]
        self.act(self.a, 'next_turn')
        self.act(self.a, 'undo')
        self.assertEqual(Game.objects.get(id=self.game.id).turn_number, 1)
        # O retrato do passar de turno desfeito fica guardado, mas nao vale enquanto o turno 1 nao acabar
        self.assertEqual(replay.visible_frames(Game.objects.get(id=self.game.id)), {})
        self.act(self.a, 'move_card', {'object_id': str(card.id), 'zone': 'battlefield'})
        self.act(self.a, 'next_turn')
        frames = self.frames()
        self.assertEqual(list(frames), [1])
        self.assertEqual(len(frames[1][1]['players'][0]['bf']), 1)

    def test_golpe_final_desfeito_nao_deixa_fim_de_partida_no_replay(self):
        self.act(self.a, 'change_life', {'target_seat': 1, 'delta': -40})
        self.assertEqual(self.frames()[1][0], 'end')
        self.act(self.a, 'undo')
        game = Game.objects.get(id=self.game.id)
        self.assertEqual(game.status, 'active')
        self.assertEqual(replay.visible_frames(game), {})
        self.act(self.a, 'next_turn')
        self.assertEqual(self.frames()[1][0], 'turn')
        self.assertEqual(self.frames()[1][1]['players'][1]['life'], 40)

    def test_falha_ao_gravar_o_retrato_nao_impede_o_passar_de_turno(self):
        original = replay.build_frame
        replay.build_frame = lambda game: (_ for _ in ()).throw(RuntimeError('quebrou'))
        try:
            with self.assertLogs('game.replay', level='ERROR'):
                self.act(self.a, 'next_turn')
        finally:
            replay.build_frame = original
        self.assertEqual(Game.objects.get(id=self.game.id).turn_number, 2)
        self.assertEqual(self.frames(), {})

    def test_limites_teto_por_partida_e_limpeza_das_abandonadas(self):
        Game.objects.filter(id=self.game.id).update(turn_number=replay.MAX_FRAMES + 1)
        self.act(self.a, 'next_turn')
        self.assertEqual(self.frames(), {})          # passou do teto: nao grava mais

        old, old_seats = make_game()
        done, done_seats = make_game()
        self.act(old_seats[0], 'next_turn', game=old)
        self.act(done_seats[0], 'next_turn', game=done)
        self.act(done_seats[1], 'concede', game=done)
        long_ago = timezone.now() - timedelta(days=replay.ABANDONED_DAYS + 1)
        GameReplayFrame.objects.filter(game__in=[old, done]).update(saved_at=long_ago)
        replay._purged_at[0] = time.monotonic() - replay.PURGE_EVERY_SECONDS - 1
        fresh, fresh_seats = make_game()
        self.act(fresh_seats[0], 'next_turn', game=fresh)
        self.assertEqual(self.frames(old), {})                 # aberta e parada ha mais de um mes
        self.assertEqual(sorted(self.frames(done)), [1, 2])    # terminada: o replay fica
        self.assertEqual(sorted(self.frames(fresh)), [1])


class ReplayPageTests(ReplayBase):
    def play(self):
        card = self.zone(self.a, 'hand')[0]
        self.act(self.a, 'move_card', {'object_id': str(card.id), 'zone': 'battlefield'})
        self.act(self.a, 'next_turn')
        self.act(self.b, 'change_life', {'target_seat': 0, 'delta': -5})
        self.act(self.b, 'next_turn')
        return card

    def data(self, response):
        return response.context['page_data']

    def test_quem_ve_o_resumo_ve_o_replay_e_sem_perfil_vai_para_a_entrada(self):
        self.play()
        url = reverse('game_replay', args=[self.game.id])
        self.assertEqual(self.client.get(url).status_code, 302)
        outsider = PlayerProfile.objects.create(nickname='Plateia')
        self.login(outsider)
        self.assertEqual(self.client.get(url).status_code, 200)
        self.assertEqual(self.client.get(reverse('game_summary', args=[self.game.id])).status_code, 200)
        self.assertContains(self.client.get(reverse('game_summary', args=[self.game.id])), url)

    def test_tela_de_fim_da_mesa_traz_o_desfazer_e_o_caminho_do_replay(self):
        """Achado REPLAY-9: a tela de fim cobre a mesa; o desfazer e o replay ficam nela."""
        self.login(PlayerProfile.objects.create(nickname='Plateia'))
        response = self.client.get(reverse('game_play', args=[self.game.id]))
        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        overlay = html[html.index('id="winnerOverlay"'):html.index('<!-- Ajuste de marcador do jogador -->')]
        self.assertRegex(overlay, r'id="winnerUndoBtn"[^>]*onclick="undoLast\(\)"[^>]*hidden')
        self.assertIn(reverse('game_replay', args=[self.game.id]), overlay)

    def test_partida_em_andamento_vai_ate_o_ultimo_turno_terminado(self):
        card = self.play()
        self.login(self.a.player)
        response = self.client.get(reverse('game_replay', args=[self.game.id]))
        data = self.data(response)
        self.assertEqual([(turn['n'], turn['kind'], bool(turn['frame']), turn['live']) for turn in data['turns']],
                         [(1, 'turn', True, False), (2, 'turn', True, False), (3, None, False, True)])
        self.assertEqual((data['finished'], data['winner'], data['frames']), (False, None, 2))
        self.assertEqual(data['cards'][card.card_id][0], card.card.name)
        self.assertEqual([turn['active'] for turn in data['turns']], [0, 1, 0])
        self.assertContains(response, 'Voltar para a mesa')
        # As jogadas de cada turno vem do registro, na ordem
        self.assertTrue(any('5' in play[1] and play[4] == 0 for play in data['turns'][1]['plays']))

    def test_jogadas_mostram_as_zonas_em_portugues(self):
        """O registro da mesa diz "de hand para battlefield"; no replay isso vai escrito para gente ler."""
        card = self.play()
        self.assertTrue(self.act(self.a, 'move_card', {'object_id': str(card.id), 'zone': 'graveyard'})['success'])
        self.login(self.a.player)
        data = self.data(self.client.get(reverse('game_replay', args=[self.game.id])))
        texts = [play[1] for turn in data['turns'] for play in turn['plays']]
        nick = self.a.player.nickname
        self.assertIn(f'{nick} moveu {card.card.name} da mão para o campo', texts)
        self.assertIn(f'{nick} moveu {card.card.name} do campo para o cemitério', texts)
        self.assertFalse([text for text in texts if re.search(r'\b(hand|battlefield|graveyard|library|exile)\b', text)], texts)
        # O texto que nao e de mudanca de zona passa como esta
        self.assertEqual(replay.play_text('Ana: 40 -> 35'), 'Ana: 40 -> 35')
        self.assertEqual(replay.play_text('Ana moveu Hand of Vecna de command para stack'),
                         'Ana moveu Hand of Vecna da zona de comando para a pilha')
        self.assertEqual(replay.play_text(None), '')

    def test_partida_terminada_destaca_eliminacao_e_vencedor(self):
        self.play()
        self.act(self.a, 'change_life', {'target_seat': 1, 'delta': -40})
        self.login(self.b.player)
        data = self.data(self.client.get(reverse('game_replay', args=[self.game.id])))
        last = data['turns'][-1]
        self.assertEqual((last['n'], last['kind'], last['live'], data['winner'], data['finished']), (3, 'end', False, 0, True))
        marks = [(play[3], play[4]) for play in last['plays'] if play[3] in ('out', 'win')]
        self.assertEqual(marks, [('out', 1), ('win', 0)])
        self.assertEqual(last['plays'][-1][1], '%s venceu a partida' % self.a.player.nickname)

    def replay(self):
        self.login(self.a.player)
        return self.data(self.client.get(reverse('game_replay', args=[self.game.id])))

    @staticmethod
    def flags(turn):
        return [(play[3], play[4]) for play in turn['plays'] if play[3] in ('out', 'back', 'win')]

    def test_golpe_final_desfeito_nao_marca_eliminacao_no_replay(self):
        """Achado REPLAY-13: a jogada desfeita continua na lista, mas ninguem foi eliminado."""
        a = self.a.player.nickname
        self.act(self.a, 'next_turn')
        self.act(self.b, 'change_life', {'target_seat': 0, 'delta': -40})
        self.assertEqual(Game.objects.get(id=self.game.id).status, 'finished')
        self.act(self.b, 'undo')
        self.act(self.b, 'move_card', {'object_id': str(self.zone(self.b, 'hand')[0].id), 'zone': 'battlefield'})
        self.act(self.b, 'next_turn')
        data = self.replay()
        turn = data['turns'][1]
        self.assertEqual(self.flags(turn), [])
        self.assertIn(f'{a}: 40 -> 0', [play[1] for play in turn['plays']])
        self.assertEqual((data['winner'], data['finished']), (None, False))

    def test_varias_mudancas_de_vida_juntadas_e_desfeitas_nao_marcam_eliminacao(self):
        for delta in (-38, -1, -1):
            self.act(self.a, 'change_life', {'target_seat': 1, 'delta': delta})
        self.assertEqual(self.flags(self.replay()['turns'][0]), [('out', 1), ('win', 0)])
        self.act(self.a, 'undo')
        self.assertEqual(GamePlayer.objects.get(id=self.b.id).life, 40)   # as tres voltaram juntas
        self.assertEqual(self.flags(self.replay()['turns'][0]), [])

    def test_eliminacao_que_valeu_continua_marcada_quando_outra_jogada_e_desfeita(self):
        card = self.zone(self.a, 'hand')[0]
        self.act(self.a, 'move_card', {'object_id': str(card.id), 'zone': 'battlefield'})
        self.act(self.a, 'change_life', {'target_seat': 1, 'delta': -40})
        self.act(self.a, 'tap_card', {'object_id': str(card.id)})
        self.act(self.a, 'undo')
        self.assertEqual(Game.objects.get(id=self.game.id).status, 'finished')
        self.assertEqual(self.flags(self.replay()['turns'][0]), [('out', 1), ('win', 0)])

    def test_volta_de_um_eliminado_desfeita_deixa_a_eliminacao_marcada(self):
        merge, consumers.UNDO_MERGE_SECONDS = consumers.UNDO_MERGE_SECONDS, 0   # cada jogada com o seu desfazer
        self.addCleanup(setattr, consumers, 'UNDO_MERGE_SECONDS', merge)
        self.act(self.a, 'change_life', {'target_seat': 1, 'delta': -40})
        self.act(self.a, 'change_life', {'target_seat': 1, 'delta': 5})
        self.assertEqual(self.flags(self.replay()['turns'][0]), [('out', 1), ('back', 1)])
        self.act(self.a, 'undo')
        self.assertEqual(Game.objects.get(id=self.game.id).status, 'finished')
        self.assertEqual(self.flags(self.replay()['turns'][0]), [('out', 1), ('win', 0)])
        self.act(self.a, 'undo')
        self.assertEqual(Game.objects.get(id=self.game.id).status, 'active')
        self.assertEqual(self.flags(self.replay()['turns'][0]), [])

    def test_passar_de_turno_desfeito_nao_cria_turno_no_replay(self):
        """Achado REPLAY-14: o turno que o desfazer apagou nao aparece, nem repete a linha depois."""
        a, b = self.a.player.nickname, self.b.player.nickname
        self.act(self.a, 'next_turn')
        self.act(self.a, 'undo')
        data = self.replay()
        self.assertEqual([turn['n'] for turn in data['turns']], [1])
        plays = [(play[1], play[3]) for play in data['turns'][0]['plays']]
        self.assertIn((f'Turno 2 - {b}', ''), plays)   # continua na lista do turno 1, sem ser um turno
        self.assertEqual(plays[-1], (f'{a} desfez a última jogada (passar o turno)', ''))
        self.act(self.a, 'next_turn')
        data = self.replay()
        self.assertEqual([(turn['n'], turn['active']) for turn in data['turns']], [(1, 0), (2, 1)])
        second = [(play[1], play[3]) for play in data['turns'][1]['plays']]
        self.assertEqual(second, [(f'Turno 2 - {b}', 'turn')])

    def test_partida_antiga_sem_retratos_mostra_so_as_jogadas(self):
        self.play()
        self.act(self.a, 'concede')
        GameReplayFrame.objects.filter(game=self.game).delete()
        self.login(self.a.player)
        response = self.client.get(reverse('game_replay', args=[self.game.id]))
        data = self.data(response)
        self.assertEqual((data['frames'], data['cards']), (0, {}))
        self.assertEqual(len(data['turns']), 3)
        self.assertTrue(all(turn['plays'] for turn in data['turns']))
        self.assertContains(response, 'A mesa não foi gravada nesta partida')
        self.assertNotContains(response, 'id="rpBoard"')

    def test_retrato_ilegivel_ou_de_outra_versao_e_ignorado(self):
        self.play()
        GameReplayFrame.objects.filter(game=self.game, turn=1).update(data=b'lixo')
        GameReplayFrame.objects.filter(game=self.game, turn=2).update(data=replay.pack({'v': 99, 'players': []}))
        self.login(self.a.player)
        with self.assertLogs('game.replay', level='ERROR'):
            response = self.client.get(reverse('game_replay', args=[self.game.id]))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.data(response)['frames'], 0)

    def test_nome_de_jogador_e_texto_de_jogada_saem_escapados(self):
        PlayerProfile.objects.filter(id=self.a.player_id).update(nickname='</script><b>x')
        GameAction.objects.create(game=self.game, action_type='manual', display_text='</script><img src=x onerror=1>',
                                  turn_number=1, phase='main1')
        self.login(self.b.player)
        body = self.client.get(reverse('game_replay', args=[self.game.id])).content.decode()
        self.assertNotIn('</script><b>x', body)
        self.assertNotIn('<img src=x', body)
