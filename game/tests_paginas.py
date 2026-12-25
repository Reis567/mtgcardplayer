"""PAGINAS: o que conta para historico e estatistica, partida de teste, "Tirar do historico" e a faxina.

So a partida `kind == 'normal'` aparece em historico, perfil, deck, placar, grupo e analises.
"""
import re
from datetime import timedelta
from pathlib import Path

from django.urls import reverse
from django.utils import timezone

from lobby.models import Lobby

from . import history, insights, stats
from .models import Game, GameAction, GameObject, GamePlayer, GameReplayFrame, GameUndoEntry
from .tests import TableTestCase, make_deck, make_game, make_profile


def finish(game, winner=None, when=None):
    """Termina a partida com vencedor (ou sem, como o encerramento manual)."""
    if winner:
        GamePlayer.objects.filter(id=winner.id).update(has_won=True)
        GamePlayer.objects.filter(game=game).exclude(id=winner.id).update(is_alive=False, has_lost=True)
    Game.objects.filter(id=game.id).update(status='finished', winner=winner, finished_at=when or timezone.now())
    game.refresh_from_db()


def age(game, hours):
    """Joga a partida inteira (inicio, jogadas e fim) para `hours` horas atras."""
    moment = timezone.now() - timedelta(hours=hours)
    Game.objects.filter(id=game.id).update(created_at=moment - timedelta(minutes=40))
    GameAction.objects.filter(game=game).update(timestamp=moment - timedelta(minutes=5))
    if game.status == 'finished' and game.finished_at:
        Game.objects.filter(id=game.id).update(finished_at=moment)
    game.refresh_from_db()


class Base(TableTestCase):
    def setUp(self):
        insights._group_cache.clear()
        insights._digest_cache.clear()
        stats._last_play_cache.clear()
        self.ana, self.bia, self.caio = (make_profile(name) for name in ('Ana', 'Bia', 'Caio'))
        self.deck_a = make_deck(self.ana, 'Deck da Ana', colors='G')
        self.deck_b = make_deck(self.bia, 'Deck da Bia', colors='U')
        self.two = [(self.ana, self.deck_a), (self.bia, self.deck_b)]

    def game(self, kind='normal', winner=0, name=None, live=False, seats=None):
        """Partida de dois (Ana e Bia). winner: indice do assento que vence, ou None (sem vencedor)."""
        game, players = make_game(seats or self.two, lobby_name=name or f'Mesa {kind}', kind=kind)
        Lobby.objects.filter(game=game).update(kind=kind)
        if not live:
            finish(game, players[winner] if winner is not None else None)
        return game, players

    def profile(self, who, viewer=None):
        self.login(viewer or who)
        return self.client.get(reverse('profile_detail', args=[who.slug]))


class CountedTests(Base):
    """O ponto unico: Game.objects.counted() e quem depende dele."""

    def seed(self):
        self.normal, _ = self.game('normal', name='Mesa de verdade')
        self.test, _ = self.game('test', name='Mesa de ensaio')
        self.solo, _ = self.game('solo', name='Contra o bot')

    def test_counted_so_devolve_partida_normal(self):
        self.seed()
        self.assertEqual(list(Game.objects.counted()), [self.normal])
        self.assertEqual({game.id for game in Game.objects.uncounted()}, {self.test.id, self.solo.id})
        self.assertEqual({seat.game_id for seat in GamePlayer.objects.counted()}, {self.normal.id})
        self.assertEqual({seat.game_id for seat in GamePlayer.objects.uncounted()}, {self.test.id, self.solo.id})
        self.assertTrue(self.normal.counts_for_history)
        self.assertFalse(self.test.counts_for_history)

    def test_perfil_nao_conta_nem_lista_teste_e_contra_a_maquina(self):
        self.seed()
        response = self.profile(self.ana)
        totals = response.context['totals']
        self.assertEqual((totals['games'], totals['won'], totals['lost'], totals['none'], totals['live']), (1, 1, 0, 0, 0))
        self.assertEqual([seat.game_id for seat in response.context['page'].object_list], [self.normal.id])
        history_data = response.context['history']
        self.assertEqual([row['games'] for row in history_data['decks']], [1])
        self.assertEqual([(row['player'].nickname, row['games']) for row in history_data['rivals']], [('Bia', 1)])
        self.assertEqual([row['games'] for row in history_data['colors']], [1])
        self.assertEqual([row['games'] for row in history_data['sizes']], [1])
        self.assertEqual(history_data['streak'], 1)
        self.assertEqual(response.context['insights']['games'], 1)
        self.assertContains(response, 'Mesa de verdade')
        self.assertNotContains(response, 'Mesa de ensaio')
        self.assertNotContains(response, 'Contra o bot')

    def test_derrota_em_teste_nao_vira_derrota(self):
        self.game('test', winner=1)
        self.game('solo', winner=1)
        totals = self.profile(self.ana).context['totals']
        self.assertEqual((totals['games'], totals['lost']), (0, 0))
        totals = self.profile(self.bia).context['totals']
        self.assertEqual((totals['games'], totals['won']), (0, 0))

    def test_perfil_mostra_teste_em_andamento_com_etiqueta_sem_contar(self):
        live, _ = self.game('test', name='Ensaio rolando', live=True)
        response = self.profile(self.ana)
        self.assertEqual([seat.game_id for seat in response.context['history']['live']], [live.id])
        self.assertEqual(response.context['totals']['games'], 0)
        self.assertEqual(response.context['totals']['live'], 0)
        self.assertContains(response, 'Ensaio rolando')
        self.assertContains(response, 'chip-kind')
        self.assertContains(response, 'Encerrar partida')      # quem joga nela continua podendo encerrar
        # Encerrada, some de vez do perfil
        finish(live)
        response = self.profile(self.ana)
        self.assertEqual(response.context['history']['live'], [])
        self.assertNotContains(response, 'Ensaio rolando')

    def test_pagina_do_deck_nao_conta_nem_lista(self):
        self.seed()
        self.game('test', name='Ensaio rolando', live=True)
        self.login(self.ana)
        response = self.client.get(reverse('deck_detail', args=[self.deck_a.id]))
        totals = response.context['history']['totals']
        self.assertEqual((totals['games'], totals['won'], totals['live']), (1, 1, 0))
        self.assertEqual([seat.game_id for seat in response.context['match_page'].object_list], [self.normal.id])
        self.assertEqual(response.context['insights']['games'], 1)
        self.assertEqual([row['games'] for row in response.context['history']['pilots']], [1])
        self.assertEqual([row['games'] for row in response.context['history']['versus']], [1])
        self.assertNotContains(response, 'Mesa de ensaio')
        self.assertNotContains(response, 'Ensaio rolando')

    def test_placar_e_ultimas_partidas_do_inicio(self):
        self.seed()
        self.login(self.ana)
        response = self.client.get(reverse('lobby_list'))
        self.assertEqual([(row.nickname, row.played, row.won) for row in response.context['ranking']],
                         [('Ana', 1, 1), ('Bia', 1, 0)])
        self.assertEqual((response.context['me'].played, response.context['me'].won), (1, 1))
        self.assertEqual([game.id for game in response.context['recent_games']], [self.normal.id])

    def test_placar_vazio_quando_so_ha_teste(self):
        self.game('test')
        self.game('solo')
        self.login(self.ana)
        response = self.client.get(reverse('lobby_list'))
        self.assertEqual(response.context['ranking'], [])
        self.assertIsNone(response.context['me'])
        self.assertEqual(response.context['recent_games'], [])

    def test_em_andamento_e_assistir_mostram_a_de_teste_com_etiqueta(self):
        live, _ = self.game('test', name='Ensaio rolando', live=True)
        self.login(self.ana)
        response = self.client.get(reverse('lobby_list'))
        self.assertEqual([seat.game_id for seat in response.context['my_seats']], [live.id])
        self.assertContains(response, 'Ensaio rolando')
        self.assertContains(response, 'chip-kind')
        self.login(self.caio)
        response = self.client.get(reverse('lobby_list'))
        self.assertEqual([game.id for game in response.context['watch_games']], [live.id])
        self.assertContains(response, 'chip-kind')
        self.assertContains(response, 'Teste')

    def test_pagina_do_grupo(self):
        self.seed()
        self.game('test', winner=None)
        self.game('test', live=True)
        self.login(self.ana)
        response = self.client.get(reverse('group_stats'))
        overview = response.context['overview']
        self.assertEqual(overview['counts'], {'done': 1, 'none': 0, 'live': 0})
        self.assertEqual([game.id for game in overview['games']], [self.normal.id])
        self.assertEqual([(row['player'].nickname, row['games'], row['won']) for row in overview['ranking']],
                         [('Ana', 1, 1), ('Bia', 1, 0)])
        self.assertEqual(sum(row['games'] for row in overview['commanders']), 2)
        for entry in overview['records'].values():
            self.assertEqual(entry['game'].id, self.normal.id)
        self.assertNotContains(response, 'Mesa de ensaio')

    def test_medias_do_grupo_e_resumos_ignoram_as_que_nao_contam(self):
        self.seed()
        self.assertEqual(insights.group_averages()['games'], 1)
        table = {}
        for seat in GamePlayer.objects.select_related('player'):
            table.setdefault(seat.game_id, []).append(seat)
        # Mesmo recebendo todas, o resumo de varias partidas so devolve a que conta
        self.assertEqual(list(insights.digests(list(Game.objects.all()), table)), [self.normal.id])

    def test_resumo_e_mesa_da_partida_de_teste_continuam_abrindo(self):
        game, _ = self.game('test', name='Mesa de ensaio')
        self.login(self.ana)
        response = self.client.get(reverse('game_summary', args=[game.id]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Partida de teste')
        self.assertContains(response, 'chip-kind')
        self.assertContains(response, 'Não entra no histórico nem nas estatísticas')
        self.assertNotContains(response, 'Tirar do histórico')     # ja esta fora
        self.assertEqual(self.client.get(reverse('game_replay', args=[game.id])).status_code, 200)
        response = self.client.get(reverse('game_play', args=[game.id]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'id="pgKind"')

    def test_mesa_da_partida_normal_nao_tem_etiqueta(self):
        game, _ = self.game('normal', live=True)
        self.login(self.ana)
        self.assertNotContains(self.client.get(reverse('game_play', args=[game.id])), 'id="pgKind"')
        self.assertNotContains(self.client.get(reverse('game_summary', args=[game.id])), 'chip-kind')

    def test_modulos_de_estatistica_nao_leem_partidas_sem_passar_pelo_ponto_unico(self):
        """Quem escrever consulta nova de historico em stats.py ou insights.py tem de usar
        .counted(), ou acrescentar aqui a linha com o motivo de precisar de todas."""
        allowed = {
            # resumo de UMA partida ja escolhida por quem chama (a pagina dela abre para qualquer tipo)
            "states = dict(Game.objects.filter(id__in=bare).values_list('id', 'table_state'))",
            # assentos das partidas "em andamento" que nao contam, mostradas com etiqueta no perfil
            "for other in GamePlayer.objects.filter(game_id__in=[seat.game_id for seat in side_live]).select_related(",
            # base das duas listas do perfil: logo abaixo vira mine.counted() e mine.uncounted()
            "mine = GamePlayer.objects.filter(player=profile).select_related(",
        }
        raw = re.compile(r'\b(Game|GamePlayer)\.objects\.(?!counted\(\))')
        loose = []
        for name in ('stats.py', 'insights.py'):
            for line in (Path(__file__).parent / name).read_text(encoding='utf-8').splitlines():
                if raw.search(line) and line.strip() not in allowed:
                    loose.append(f'{name}: {line.strip()}')
        self.assertEqual(loose, [])


class TestGameFlowTests(Base):
    """Partida de teste do nascimento ao fim: a sala marca, a partida herda."""

    def test_sala_de_teste_vira_partida_de_teste(self):
        from lobby.models import LobbyPlayer
        from lobby.start import start_game

        for kind in ('test', 'normal'):
            lobby = Lobby.objects.create(name=f'Sala {kind}', kind=kind)
            for position, (profile, deck) in enumerate(self.two):
                LobbyPlayer.objects.create(lobby=lobby, player=profile, deck=deck, is_ready=True, seat_position=position)
            result = start_game(lobby.id)
            self.assertTrue(result['success'], result)
            self.assertEqual(Game.objects.get(id=result['game_id']).kind, kind)


class RemoveFromHistoryTests(Base):
    def setUp(self):
        super().setUp()
        self.match, self.seats = self.game('normal', name='Mesa de sabado')
        self.url = reverse('game_history', args=[self.match.id])

    def remove(self, who, **extra):
        self.login(who)
        return self.client.post(self.url, {'action': 'remove', **extra})

    def restore(self, who, **extra):
        self.login(who)
        return self.client.post(self.url, {'action': 'restore', **extra})

    def kind(self):
        return Game.objects.get(id=self.match.id).kind

    def test_quem_jogou_tira_e_a_partida_sai_de_tudo(self):
        self.assertEqual(self.profile(self.ana).context['totals']['won'], 1)
        response = self.remove(self.ana, next='/perfis/ana/#historico')
        self.assertRedirects(response, '/perfis/ana/#historico', fetch_redirect_response=False)
        self.assertEqual(self.kind(), 'test')
        self.assertEqual(Lobby.objects.get(game=self.match).kind, 'test')
        mark = history.removal_of(Game.objects.get(id=self.match.id))
        self.assertEqual((mark['by'], mark['name'], mark['was']), (str(self.ana.id), 'Ana', 'normal'))

        for who in (self.ana, self.bia):       # sai do historico e dos numeros de TODOS
            response = self.profile(who)
            self.assertEqual(response.context['totals']['games'], 0)
            self.assertEqual(list(response.context['page'].object_list), [])
        self.login(self.ana)
        home = self.client.get(reverse('lobby_list'))
        self.assertEqual(home.context['ranking'], [])
        self.assertEqual(home.context['recent_games'], [])
        self.assertEqual(self.client.get(reverse('group_stats')).context['overview']['counts']['done'], 0)

    def test_quem_nao_jogou_nao_tira(self):
        response = self.remove(self.caio)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.kind(), 'normal')
        self.assertIsNone(history.removal_of(Game.objects.get(id=self.match.id)))
        response = self.client.post(self.url, {'action': 'remove'}, HTTP_X_REQUESTED_WITH='XMLHttpRequest')
        self.assertEqual(response.status_code, 403)
        self.assertFalse(response.json()['ok'])
        self.assertEqual(self.kind(), 'normal')

    def test_sem_perfil_nao_tira(self):
        response = self.client.post(self.url, {'action': 'remove'})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.kind(), 'normal')
        self.login(self.ana)
        self.assertEqual(self.client.get(self.url).status_code, 405)     # so por formulario (POST)
        self.assertEqual(self.kind(), 'normal')

    def test_quem_nao_jogou_nao_ve_a_acao(self):
        self.login(self.caio)
        self.assertNotContains(self.client.get(reverse('game_summary', args=[self.match.id])), 'Tirar do histórico')
        self.assertNotContains(self.profile(self.ana, viewer=self.caio), 'class="history-remove')
        # Quem jogou ve: no resumo e na linha do historico (no perfil dele e no do adversario)
        self.login(self.ana)
        self.assertContains(self.client.get(reverse('game_summary', args=[self.match.id])), 'Tirar do histórico')
        self.assertContains(self.profile(self.ana), 'class="history-remove')
        self.assertContains(self.profile(self.bia, viewer=self.ana), 'class="history-remove')

    def test_so_partida_encerrada(self):
        live, _ = self.game('normal', live=True)
        self.login(self.ana)
        url = reverse('game_history', args=[live.id])
        response = self.client.post(url, {'action': 'remove'}, HTTP_X_REQUESTED_WITH='XMLHttpRequest')
        self.assertEqual(response.status_code, 409)
        self.assertEqual(Game.objects.get(id=live.id).kind, 'normal')
        self.assertNotContains(self.client.get(reverse('game_summary', args=[live.id])), 'Tirar do histórico')

    def test_tirar_duas_vezes_nao_faz_nada_na_segunda(self):
        self.remove(self.ana)
        response = self.client.post(self.url, {'action': 'remove'}, HTTP_X_REQUESTED_WITH='XMLHttpRequest')
        self.assertEqual(response.status_code, 409)
        self.assertEqual(history.removal_of(Game.objects.get(id=self.match.id))['name'], 'Ana')

    def test_aviso_com_desfazer_aparece_uma_vez_no_perfil(self):
        self.remove(self.ana, next='/perfis/ana/')
        response = self.profile(self.ana)
        self.assertEqual(response.context['history_notice'].id, self.match.id)
        self.assertContains(response, 'id="historyNotice"')
        self.assertContains(response, 'Desfazer')
        self.assertContains(response, 'Mesa de sabado')
        response = self.profile(self.ana)
        self.assertIsNone(response.context['history_notice'])
        # A lista "Fora do historico" continua oferecendo a volta, so no proprio perfil
        self.assertEqual([game.id for game in response.context['removed']], [self.match.id])
        self.assertContains(response, 'Devolver ao histórico')
        self.assertEqual(self.profile(self.ana, viewer=self.bia).context['removed'], [])

    def test_desfazer_devolve_a_partida_e_os_numeros(self):
        self.remove(self.ana)
        response = self.restore(self.ana, next='/perfis/ana/')
        self.assertRedirects(response, '/perfis/ana/', fetch_redirect_response=False)
        self.assertEqual(self.kind(), 'normal')
        self.assertEqual(Lobby.objects.get(game=self.match).kind, 'normal')
        self.assertIsNone(history.removal_of(Game.objects.get(id=self.match.id)))
        response = self.profile(self.ana)
        self.assertEqual((response.context['totals']['games'], response.context['totals']['won']), (1, 1))
        self.assertEqual(response.context['removed'], [])
        self.assertIsNone(response.context['history_notice'])

    def test_outro_jogador_da_partida_tambem_devolve_e_quem_nao_jogou_nao(self):
        self.remove(self.ana)
        self.restore(self.caio)
        self.assertEqual(self.kind(), 'test')
        self.login(self.bia)
        summary = self.client.get(reverse('game_summary', args=[self.match.id]))
        self.assertContains(summary, 'Fora do histórico')
        self.assertContains(summary, 'Ana tirou esta partida do histórico')
        self.assertContains(summary, 'Devolver ao histórico')
        self.restore(self.bia)
        self.assertEqual(self.kind(), 'normal')

    def test_quem_nao_jogou_ve_o_aviso_no_resumo_sem_o_botao(self):
        self.remove(self.ana)
        self.login(self.caio)
        summary = self.client.get(reverse('game_summary', args=[self.match.id]))
        self.assertContains(summary, 'Fora do histórico')
        self.assertNotContains(summary, 'Devolver ao histórico')

    def test_partida_que_nasceu_de_teste_nao_volta_para_o_historico(self):
        born, _ = self.game('test')
        self.login(self.ana)
        url = reverse('game_history', args=[born.id])
        response = self.client.post(url, {'action': 'restore'}, HTTP_X_REQUESTED_WITH='XMLHttpRequest')
        self.assertEqual(response.status_code, 409)
        self.assertEqual(Game.objects.get(id=born.id).kind, 'test')
        solo, _ = self.game('solo')
        self.client.post(reverse('game_history', args=[solo.id]), {'action': 'restore'})
        self.client.post(reverse('game_history', args=[solo.id]), {'action': 'remove'})
        self.assertEqual(Game.objects.get(id=solo.id).kind, 'solo')

    def test_tirar_nao_mexe_no_resto_do_estado_da_mesa(self):
        Game.objects.filter(id=self.match.id).update(table_state={'cmd_damage': {'0': {'x': 5}}, 'titles': {'monarch': 1}})
        self.remove(self.ana)
        table = Game.objects.get(id=self.match.id).table_state
        self.assertEqual(table['cmd_damage'], {'0': {'x': 5}})
        self.assertEqual(table['titles'], {'monarch': 1})
        self.restore(self.ana)
        self.assertEqual(Game.objects.get(id=self.match.id).table_state,
                         {'cmd_damage': {'0': {'x': 5}}, 'titles': {'monarch': 1}})


class PurgeTests(Base):
    """Faxina: partida de teste encerrada ha mais de um dia e apagada de verdade."""

    def stuff(self, game, players):
        """Tudo o que uma partida deixa no banco alem dela mesma."""
        GameObject.objects.create(game=game, card=self.deck_a.commander, owner=players[0], controller=players[0],
                                  zone='command', is_commander=True)
        GameReplayFrame.objects.create(game=game, turn=1, data=b'x')
        GameUndoEntry.objects.create(game=game, seat=0, action='draw', label='comprar', snap=b'x')

    def test_teste_encerrada_ha_mais_de_um_dia_some_com_tudo(self):
        old, players = self.game('test', name='Ensaio velho')
        self.stuff(old, players)
        age(old, history.KEEP_HOURS + 1)
        fresh, fresh_players = self.game('test', name='Ensaio de hoje')
        self.stuff(fresh, fresh_players)
        age(fresh, 2)

        self.assertEqual(history.purge_finished_tests(), 1)
        self.assertFalse(Game.objects.filter(id=old.id).exists())
        self.assertFalse(Lobby.objects.filter(name='Ensaio velho').exists())
        for model in (GamePlayer, GameObject, GameAction, GameReplayFrame, GameUndoEntry):
            self.assertFalse(model.objects.filter(game_id=old.id).exists(), model.__name__)
            self.assertTrue(model.objects.filter(game_id=fresh.id).exists(), model.__name__)
        self.assertTrue(Game.objects.filter(id=fresh.id).exists())
        self.assertEqual(history.purge_finished_tests(), 0)

    def test_nao_apaga_normal_nem_teste_em_andamento_e_a_solo_tem_o_prazo_dela(self):
        kept = [self.game('normal')[0], self.game('test', live=True)[0]]
        for game in kept:
            age(game, 24 * 30)
        # Contra a maquina: 7 dias depois de encerrada (game/tests_paginas_solo.py confere o resto)
        solo = self.game('solo')[0]
        age(solo, 24 * (history.SOLO_KEEP_DAYS - 1))
        kept.append(solo)
        self.assertEqual(history.purge_finished_tests(), 0)
        self.assertEqual(Game.objects.filter(id__in=[game.id for game in kept]).count(), 3)
        age(solo, 24 * (history.SOLO_KEEP_DAYS + 1))
        self.assertEqual(history.purge_finished_tests(), 1)
        self.assertFalse(Game.objects.filter(id=solo.id).exists())

    def test_prazo_da_partida_tirada_do_historico_conta_de_quando_foi_tirada(self):
        match, _ = self.game('normal', name='Mesa antiga')
        age(match, 24 * 10)
        ok, error = history.remove_from_history(match, self.ana)
        self.assertTrue(ok, error)
        # Acabou de sair: fica guardada, da para desfazer
        self.assertEqual(history.purge_finished_tests(), 0)
        self.assertTrue(Game.objects.filter(id=match.id).exists())
        # Um dia depois de tirada, some
        later = timezone.now() + timedelta(hours=history.KEEP_HOURS, minutes=1)
        self.assertEqual(history.purge_finished_tests(now=later), 1)
        self.assertFalse(Game.objects.filter(id=match.id).exists())

    def test_devolvida_ao_historico_nao_e_apagada(self):
        match, _ = self.game('normal')
        age(match, 24 * 10)
        history.remove_from_history(match, self.ana)
        history.restore_to_history(match, self.bia)
        later = timezone.now() + timedelta(hours=history.KEEP_HOURS * 3)
        self.assertEqual(history.purge_finished_tests(now=later), 0)
        self.assertEqual(Game.objects.get(id=match.id).kind, 'normal')

    def test_terminada_com_vencedor_sem_horario_de_fim_usa_a_ultima_jogada(self):
        match, players = self.game('test')
        Game.objects.filter(id=match.id).update(
            finished_at=None, created_at=timezone.now() - timedelta(hours=history.KEEP_HOURS + 30))
        GameAction.objects.filter(game=match).update(timestamp=timezone.now() - timedelta(hours=2))
        self.assertEqual(history.purge_finished_tests(), 0)     # a ultima jogada foi ha 2 h
        GameAction.objects.filter(game=match).update(timestamp=timezone.now() - timedelta(hours=history.KEEP_HOURS + 1))
        self.assertEqual(history.purge_finished_tests(), 1)

    def test_abrir_o_inicio_faz_a_faxina_e_o_deck_fica_livre(self):
        old, _ = self.game('test', name='Ensaio velho')
        age(old, history.KEEP_HOURS + 5)
        self.login(self.ana)
        # Logo depois do fim (menos de um dia), o resumo abre; passado o prazo, a home apaga
        self.assertEqual(self.client.get(reverse('game_summary', args=[old.id])).status_code, 200)
        self.assertEqual(self.client.get(reverse('lobby_list')).status_code, 200)
        self.assertFalse(Game.objects.filter(id=old.id).exists())
        self.assertEqual(self.client.get(reverse('game_summary', args=[old.id])).status_code, 404)
        # Sem partida nenhuma guardando o deck, excluir apaga de verdade (nao arquiva)
        self.assertEqual(self.deck_a.remove(), 'deleted')

    def test_partida_recem_encerrada_continua_abrindo_resumo_e_replay(self):
        match, _ = self.game('test')
        self.login(self.ana)
        self.client.get(reverse('lobby_list'))
        self.assertEqual(self.client.get(reverse('game_summary', args=[match.id])).status_code, 200)
        self.assertEqual(self.client.get(reverse('game_replay', args=[match.id])).status_code, 200)
