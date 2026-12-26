"""O torneio inteiro contra o banco: rodadas, trocas, prazos, ausencias, correcoes e telas."""
import json
from datetime import timedelta
from unittest import mock

from django.test import TransactionTestCase
from django.utils import timezone

from game import limited
from game.models import Game
from game.tests_limited import card, limited_deck, person

from . import bridge, clock, presence, service, state
from .models import Entrant, Match, MatchGame, Tournament


class Base(TransactionTestCase):
    def setUp(self):
        self.jobs, self.cancelled = {}, []
        presence._conns.clear()
        for patcher in (mock.patch.object(bridge, 'enqueue_sim', self.enqueue),
                        mock.patch.object(bridge, 'read_sim', lambda job: self.jobs.get(job, ('failed', None))),
                        mock.patch.object(bridge, 'cancel_sim', self.cancelled.append),
                        mock.patch.object(presence, 'BOOT', timezone.now() - timedelta(days=30))):
            patcher.start()
            self.addCleanup(patcher.stop)

    def enqueue(self, payload):
        key = 'job%d' % payload['match']
        self.jobs[key] = ('waiting', None)
        return key

    def make(self, people=2, bots=0, best_of=3, seed=1):
        self.people = [person('Gente%d' % n) for n in range(people)]
        self.bots = [person('Bot%d' % n, is_bot=True, bot_level='medio', active=False) for n in range(bots)]
        entries = [(p, limited_deck(p)) for p in self.people + self.bots]
        return service.create('Teste', self.people[0], entries, best_of=best_of, seed=seed)

    def fresh(self, t):
        return Tournament.objects.get(pk=t.pk)

    def matches(self, t):
        return list(Match.objects.filter(round__tournament=t, round__number=self.fresh(t).current_round).select_related('a__player', 'b__player'))

    def match_of(self, t, player):
        return next(m for m in self.matches(t) if player.id in (m.a.player_id, m.b and m.b.player_id))

    def side(self, match, player):
        return 'a' if match.a.player_id == player.id else 'b'

    def end_game(self, match, winner):
        """O jogo aberto termina (winner 'a', 'b' ou None), pelo mesmo caminho da mesa."""
        game = match.games.last().game
        self.assertEqual(game.status, 'active')
        limited.finish(game, winner='ab'.index(winner) if winner else None, reason='concede')

    def ready(self, t, match):
        match.refresh_from_db()
        for entrant in (match.a, match.b):
            if not entrant.player.is_bot and match.status == 'between' and not match.stage['ready'].get(self.side(match, entrant.player)):
                self.ok(service.act(t.id, entrant.player, 'ready', {'match': match.id, 'next': match.stage['next']}))
                match.refresh_from_db()

    def win(self, t, match, side, loser_games=0):
        other = 'b' if side == 'a' else 'a'
        order = [other] * loser_games + [side] * t.wins_needed
        for index, winner in enumerate(order):
            self.end_game(match, winner)
            if index < len(order) - 1:
                self.ready(t, match)
        match.refresh_from_db()

    def ok(self, result):
        self.assertTrue(result['ok'], result)

    def refuse(self, result, text):
        self.assertFalse(result['ok'])
        self.assertIn(text, result['error'])

    def later(self, seconds):
        return timezone.now() + timedelta(seconds=seconds)

    def next_round(self, t):
        t = self.fresh(t)
        self.assertIsNotNone(t.next_at)
        self.ok(service.act(t.id, t.host, 'next_round', {'round': t.current_round}))
        return self.fresh(t)


class FlowTests(Base):
    def test_dois_jogadores_melhor_de_tres_ate_o_fim(self):
        t = self.make(2)
        self.assertEqual((t.rounds_total, t.current_round), (1, 1))
        match, = self.matches(t)
        first = match.games.get()
        self.assertEqual(first.game.active_player_seat, 'ab'.index(first.first))
        self.assertEqual(first.game.table_state['match']['tournament'], str(t.id))
        self.end_game(match, 'a')
        match.refresh_from_db()
        self.assertEqual((match.status, match.a_wins, match.stage['chooser'], match.stage['next']), ('between', 1, 'b', 2))
        # Quem perdeu escolhe deixar o outro comecar
        loser, winner = match.b.player, match.a.player
        self.refuse(service.act(t.id, winner, 'choice', {'match': match.id, 'next': 2, 'choice': 'play'}), 'Quem escolhe')
        self.ok(service.act(t.id, loser, 'choice', {'match': match.id, 'next': 2, 'choice': 'draw'}))
        self.ready(t, match)
        match.refresh_from_db()
        second = match.games.last()
        self.assertEqual((match.status, second.number, second.first), ('playing', 2, 'a'))
        self.assertEqual(second.game.active_player_seat, 0)
        self.end_game(match, 'b')
        self.ready(t, match)
        self.end_game(match, 'b')
        match.refresh_from_db()
        self.assertEqual((match.status, match.a_wins, match.b_wins, match.winner, match.how), ('done', 1, 2, 'b', 'played'))
        t = self.fresh(t)
        self.assertEqual(t.status, 'active')
        self.assertFalse(service.sync(t.id, self.later(service.ROUND_PAUSE - 5)))
        self.assertTrue(service.sync(t.id, self.later(service.ROUND_PAUSE + 1)))
        t = self.fresh(t)
        self.assertEqual((t.status, t.ended_early), ('finished', False))
        self.assertEqual(t.entrants.get(final_rank=1).player, loser)

    def test_cinco_pessoas_tres_rodadas_com_folga_e_sem_repetir(self):
        t = self.make(5, best_of=1)
        met, byes = set(), []
        for number in (1, 2, 3):
            self.assertEqual(self.fresh(t).current_round, number)
            for match in self.matches(t):
                if match.b_id is None:
                    byes.append(match.a_id)
                    self.assertEqual((match.status, match.winner, match.how), ('done', 'a', 'bye'))
                    continue
                pair = frozenset((match.a_id, match.b_id))
                self.assertNotIn(pair, met)
                met.add(pair)
                self.win(t, match, 'a')
            t = self.next_round(t)
        self.assertEqual(len(set(byes)), 3)
        self.assertEqual(t.status, 'finished')
        self.assertEqual(sum(r['points'] for r in service.standings(t)), 27)

    def test_empate_no_jogo_quem_comecou_escolhe_e_o_limite_de_jogos(self):
        t = self.make(2)
        match, = self.matches(t)
        for number in range(1, 6):
            row = match.games.last()
            self.end_game(match, None)
            match.refresh_from_db()
            if number < 5:
                self.assertEqual(match.stage['chooser'], row.first)
                self.ready(t, match)
        self.assertEqual((match.status, match.winner, match.draws), ('done', 'draw', 5))

    def test_fim_repetido_e_clique_atrasado_nao_valem_duas_vezes(self):
        t = self.make(2)
        match, = self.matches(t)
        game = match.games.get().game
        self.end_game(match, 'a')
        for _ in range(3):
            limited._callbacks[-1](Game.objects.get(pk=game.pk))
            service.sync(t.id)
        match.refresh_from_db()
        self.assertEqual((match.a_wins, match.stage['next']), (1, 2))
        self.ready(t, match)
        self.ok_or_late = service.act(t.id, match.a.player, 'ready', {'match': match.id, 'next': 2})
        self.refuse(self.ok_or_late, 'já começou')
        self.assertEqual(match.games.count(), 2)

    def test_golpe_final_desfeito_nao_conta(self):
        t = self.make(2, best_of=1)
        match, = self.matches(t)
        game = match.games.get().game
        loser = game.players.get(seat_position=1)
        winner = game.players.get(seat_position=0)
        loser.is_alive = False
        loser.save()
        game.status, game.winner, game.finished_at = 'finished', winner, timezone.now()
        game.save()
        service.sync(t.id)
        match.refresh_from_db()
        self.assertEqual(match.status, 'playing')            # ainda pode ser desfeito
        self.assertTrue(state.state_for(self.fresh(t), self.people[0])['mine']['games'][0]['ending'])
        game.status, game.winner, game.finished_at = 'active', None, None
        game.save()
        service.sync(t.id, self.later(60))
        match.refresh_from_db()
        self.assertEqual(match.status, 'playing')

    def test_prazo_da_troca_vencido_comeca_sozinho(self):
        t = self.make(2)
        match, = self.matches(t)
        self.end_game(match, 'a')
        self.assertFalse(service.overdue(t.id))
        self.assertTrue(service.overdue(t.id, self.later(service.BETWEEN_SECONDS + 1)))
        service.sync(t.id, self.later(service.BETWEEN_SECONDS + 1))
        match.refresh_from_db()
        self.assertEqual((match.status, match.games.last().first), ('playing', 'b'))     # quem perdeu comeca

    def test_partida_apagada_abre_de_novo_o_mesmo_jogo(self):
        t = self.make(2)
        match, = self.matches(t)
        first = match.games.get()
        Game.objects.filter(pk=first.game_id).delete()
        self.assertTrue(service.sync(t.id))
        again = match.games.get()
        self.assertEqual((again.number, again.first, again.game.status), (1, first.first, 'active'))
        self.end_game(match, 'a')
        Game.objects.filter(pk=again.game_id).delete()       # depois do resultado, nada muda
        service.sync(t.id)
        match.refresh_from_db()
        self.assertEqual((match.status, match.a_wins), ('between', 1))

    def test_mesa_que_nao_abre_e_tentada_de_novo(self):
        with mock.patch.object(bridge, 'open_game', side_effect=RuntimeError('x')), self.assertLogs('torneio', 'ERROR'):
            t = self.make(2)
            service.sync(t.id)
        match, = self.matches(t)
        self.assertIsNone(match.games.get().game)
        state.state_for(t, self.people[0])
        service.sync(t.id)
        self.assertIsNotNone(match.games.get().game)

    def test_mesmo_draft_nunca_abre_dois_torneios(self):
        import uuid
        draft = uuid.uuid4()
        a, b = person('A1'), person('B1')
        t = service.create('X', a, [(a, limited_deck(a)), (b, limited_deck(b))], draft_id=draft)
        event = mock.Mock(id=draft)
        self.assertEqual(service.create_from_draft(event), t)

    def test_criacao_recusa_o_que_nao_vale(self):
        a, b = person('A1'), person('B1')
        good = limited_deck(a)
        for entries, text in (([(a, good)], '2 a 8'), ([(a, good), (b, None)], 'não está pronto'),
                              ([(a, good), (b, limited_deck(b, total=30))], 'não está pronto'), ([(a, good), (a, good)], 'duas vezes')):
            with self.assertRaisesMessage(service.TournamentError, text):
                service.create('X', a, entries)

    def test_dois_fins_seguidos_viram_uma_rodada_so(self):
        t = self.make(4, best_of=1)
        # (a corrida entre processos foi conferida a parte, com o banco em arquivo: 36 partidas, cada fim mandado 2 vezes; o
        #  banco dos testes vive na memoria e nao faz fila como o de producao)
        for match in self.matches(t):
            self.end_game(match, 'a')
        self.assertTrue(all(m.status == 'done' for m in self.matches(t)))
        self.assertIsNotNone(self.fresh(t).next_at)
        # E a virada da rodada pedida por dois lados abre uma rodada so
        now = self.later(service.ROUND_PAUSE + 1)
        service.sync(t.id, now)
        service.sync(t.id, now)
        self.assertEqual((self.fresh(t).current_round, t.rounds.count()), (2, 2))


class SideboardTests(Base):
    def test_troca_vale_no_jogo_seguinte_e_o_registrado_nao_muda(self):
        t = self.make(2)
        match, = self.matches(t)
        player = match.a.player
        self.assertIsNone(service.sideboard_for(t, player))
        self.end_game(match, 'a')
        lists = service.sideboard_for(t, player)
        reserve = next(c for c in lists['cards'] if c['name'] == 'Reserva')
        bear = next(c for c in lists['cards'] if c['name'] == 'Urso de Teste')
        self.assertEqual((reserve['main'], reserve['count'], bear['main'], lists['basics']['G']), (0, 3, 23, 17))
        base = {'match': match.id, 'next': 2}
        build = {**base, 'main': {str(reserve['id']): 3, str(bear['id']): 21}, 'basics': {'G': 16}}
        self.refuse(service.act(t.id, player, 'build', {**build, 'main': {str(reserve['id']): 4}}), 'inválida')
        self.refuse(service.act(t.id, player, 'build', {**build, 'main': {'999999': 1}}), 'não é do seu deck')
        self.refuse(service.act(t.id, player, 'build', {**build, 'basics': {'G': 3}}), '40 cartas')
        self.refuse(service.act(t.id, player, 'build', {**build, 'basics': {'G': True}}), 'inválida')
        self.refuse(service.act(t.id, player, 'build', {**build, 'main': [1]}), 'inválida')
        self.ok(service.act(t.id, player, 'build', build))
        # O adversario nao ve nada da troca
        other = state.state_for(self.fresh(t), match.b.player)
        self.assertNotIn('Reserva', json.dumps(other))
        self.assertNotIn('builds', json.dumps(other))
        self.ready(t, match)
        game = match.games.last().game
        names = list(game.game_objects.filter(owner__seat_position=0).values_list('card__name', flat=True))
        self.assertEqual((len(names), names.count('Reserva'), names.count('Forest')), (40, 3, 16))
        match.refresh_from_db()
        self.assertEqual(match.a.deck.board_cards('main').get(card__name='Urso de Teste').quantity, 23)
        self.assertNotEqual(game.players.get(seat_position=0).deck_id, match.a.deck_id)
        # Jogo 3: continua com a lista trocada, sem criar outra copia
        self.end_game(match, 'b')
        self.ready(t, match)
        self.assertEqual(match.games.last().game.players.get(seat_position=0).deck_id, game.players.get(seat_position=0).deck_id)

    def test_basico_de_outra_cor_vem_do_catalogo(self):
        card('Swamp', 'Basic Land — Swamp', colors='B')
        t = self.make(2)
        match, = self.matches(t)
        self.end_game(match, 'a')
        player = match.b.player
        lists = service.sideboard_for(t, player)
        main = {str(c['id']): c['main'] for c in lists['cards'] if c['main']}
        base = {'match': match.id, 'next': 2, 'main': main}
        self.refuse(service.act(t.id, player, 'build', {**base, 'basics': {'G': 16, 'U': 1}}), 'catálogo')
        self.ok(service.act(t.id, player, 'ready', {**base, 'basics': {'G': 16, 'B': 1}}))
        self.ready(t, match)
        self.assertTrue(match.games.last().game.game_objects.filter(card__name='Swamp').exists())


class LifeTests(Base):
    def test_desistir_do_torneio(self):
        t = self.make(4)
        leaver = self.people[1]
        match = self.match_of(t, leaver)
        self.end_game(match, self.side(match, leaver))
        self.ok(service.act(t.id, leaver, 'drop'))
        self.ok(service.act(t.id, leaver, 'drop'))         # clique duplo
        match.refresh_from_db()
        self.assertEqual((match.status, match.how), ('done', 'drop'))
        self.assertEqual({match.a_wins, match.b_wins}, {1, 2})
        other = next(m for m in self.matches(t) if m.id != match.id)
        self.win(t, other, 'a')
        t = self.next_round(t)
        self.assertNotIn(leaver.id, [p for m in self.matches(t) for p in (m.a.player_id, m.b and m.b.player_id)])
        self.assertEqual(len(service.standings(t)), 4)

    def test_desistencia_fecha_a_mesa_com_vitoria_do_outro(self):
        t = self.make(3)
        match = next(m for m in self.matches(t) if m.b_id)
        self.ok(service.act(t.id, match.b.player, 'drop'))
        game = match.games.get().game
        self.assertEqual((game.status, game.winner.seat_position), ('finished', 0))

    def test_sobrou_um_so_acaba(self):
        t = self.make(2)
        self.ok(service.act(t.id, self.people[1], 'drop'))
        t = self.fresh(t)
        self.assertEqual(t.status, 'active')      # o intervalo final ainda corre
        service.sync(t.id, self.later(service.ROUND_PAUSE + 1))
        self.assertEqual(self.fresh(t).entrants.get(final_rank=1).player, self.people[0])

    def test_so_bots_acaba_na_hora(self):
        t = self.make(1, bots=3)
        self.ok(service.act(t.id, self.people[0], 'drop'))
        t = self.fresh(t)
        self.assertEqual((t.status, t.ended_early), ('finished', True))
        self.assertTrue(Match.objects.filter(round__tournament=t, winner='void').exists())

    def test_ausencia_avisada_pelo_adversario(self):
        t = self.make(2)
        match, = self.matches(t)
        here, gone = match.a.player, match.b.player
        presence.join('c1', t.id, here.id)
        data = {'match': match.id}
        self.refuse(service.act(t.id, here, 'absent', data), 'Espere um minuto')
        Entrant.objects.filter(player=gone).update(last_seen=self.later(-120))
        self.ok(service.act(t.id, here, 'absent', data))
        match.refresh_from_db()
        until = match.absence['until']
        self.ok(service.act(t.id, here, 'absent', data))       # repetir nao encurta nem alonga
        match.refresh_from_db()
        self.assertEqual(match.absence['until'], until)
        # Voltou a tempo: a contagem cai
        presence.join('c2', t.id, gone.id)
        service.sync(t.id)
        match.refresh_from_db()
        self.assertEqual((match.absence, match.status), ({}, 'playing'))
        self.refuse(service.act(t.id, here, 'absent', data), 'está com o torneio aberto')
        presence.leave('c2')
        Entrant.objects.filter(player=gone).update(last_seen=self.later(-120))
        self.ok(service.act(t.id, here, 'absent', data))
        service.sync(t.id, self.later(service.ABSENCE_SECONDS - 10))
        match.refresh_from_db()
        self.assertEqual(match.status, 'playing')
        service.sync(t.id, self.later(service.ABSENCE_SECONDS + 5))
        match.refresh_from_db()
        self.assertEqual((match.status, match.winner, match.how, match.a_wins), ('done', 'a', 'absence', 2))

    def test_quem_esta_na_mesa_nao_e_ausente(self):
        t = self.make(2)
        match, = self.matches(t)
        Entrant.objects.update(last_seen=self.later(-3000))
        with mock.patch.object(presence, 'at_table', return_value=True):
            self.refuse(service.act(t.id, match.a.player, 'absent', {'match': match.id}), 'aberto')

    def test_reinicio_do_servidor_nao_castiga_ninguem(self):
        t = self.make(2)
        match, = self.matches(t)
        Entrant.objects.update(last_seen=self.later(-3000))
        with mock.patch.object(presence, 'BOOT', timezone.now()):
            self.refuse(service.act(t.id, match.a.player, 'absent', {'match': match.id}), 'Espere um minuto')
            match.absence = {'seats': ['b'], 'by': '', 'until': self.later(-1).isoformat()}
            match.save()
            service.sync(t.id)
            match.refresh_from_db()
            self.assertEqual(match.status, 'playing')
            service.sync(t.id, self.later(200))
            match.refresh_from_db()
            self.assertEqual(match.status, 'done')

    def test_aviso_automatico_so_com_gente_esperando(self):
        t = self.make(4, best_of=1)
        first, second = self.matches(t)
        self.win(t, first, 'a')
        Entrant.objects.update(last_seen=self.later(-3000))
        Match.objects.update(started_at=self.later(-3000))
        service.sync(t.id)
        second.refresh_from_db()
        self.assertEqual(second.absence, {})            # ninguem esta esperando
        presence.join('c1', t.id, first.a.player_id)
        service.sync(t.id)
        second.refresh_from_db()
        self.assertEqual(second.absence['seats'], ['a', 'b'])
        service.sync(t.id, self.later(service.ABSENCE_SECONDS + 5))
        second.refresh_from_db()
        self.assertEqual((second.status, second.winner), ('done', 'none'))
        # Faltou de novo: sai do torneio
        t = self.next_round(t)
        match = self.match_of(t, second.a.player)
        self.ok(service.act(t.id, t.host, 'forfeit', {'match': match.id, 'side': self.side(match, second.a.player)}))
        second.a.refresh_from_db()
        self.assertTrue(second.a.dropped)

    def test_anfitriao_corrige_ate_a_rodada_virar(self):
        t = self.make(4, best_of=3)
        host = self.people[0]
        one, two = self.matches(t)
        wrong = {'match': one.id, 'a_wins': 2, 'b_wins': 2, 'draws': 0}
        self.refuse(service.act(t.id, self.people[1], 'set_result', wrong), 'anfitrião')
        self.refuse(service.act(t.id, host, 'set_result', wrong), 'não existe')
        self.refuse(service.act(t.id, host, 'set_result', {**wrong, 'b_wins': '1'}), 'inválido')
        good = {**wrong, 'b_wins': 0}
        self.ok(service.act(t.id, host, 'set_result', good))     # em jogo: fecha a mesa
        self.assertEqual(one.games.get().game.status, 'finished')
        self.win(t, two, 'b')
        lines = t.log.count()
        self.ok(service.act(t.id, host, 'set_result', good))     # igual: nem registra
        self.assertEqual(t.log.count(), lines)
        self.ok(service.act(t.id, host, 'set_result', {**good, 'a_wins': 1, 'b_wins': 2}))
        one.refresh_from_db()
        self.assertEqual((one.winner, one.how), ('b', 'corrected'))
        entry = t.log.filter(kind='corrected').first()
        self.assertEqual((entry.by, entry.data['old']['a_wins']), (host, 2))
        t = self.next_round(t)
        self.refuse(service.act(t.id, host, 'set_result', good), 'seguinte já começou')

    def test_resultado_atrasado_da_mesa_nao_passa_por_cima_da_correcao(self):
        t = self.make(2)
        match, = self.matches(t)
        self.ok(service.act(t.id, self.people[0], 'set_result', {'match': match.id, 'a_wins': 0, 'b_wins': 2, 'draws': 0}))
        limited.finish(match.games.get().game, winner=0)
        service.sync(t.id)
        match.refresh_from_db()
        self.assertEqual((match.winner, match.b_wins, match.a_wins), ('b', 2, 0))

    def test_anfitriao_sumiu(self):
        t = self.make(3)
        other = self.people[1]
        self.refuse(service.act(t.id, other, 'take_host'), 'por aqui')
        Entrant.objects.filter(player=self.people[0]).update(last_seen=self.later(-400))
        self.assertTrue(state.state_for(self.fresh(t), other)['can_take_host'])
        self.refuse(service.act(t.id, person('Estranho'), 'take_host'), 'Só quem joga')
        self.ok(service.act(t.id, other, 'take_host'))
        self.assertEqual(self.fresh(t).host, other)

    def test_empate_combinado_precisa_dos_dois(self):
        t = self.make(2)
        match, = self.matches(t)
        data = {'match': match.id}
        self.ok(service.act(t.id, match.a.player, 'offer_draw', data))
        self.ok(service.act(t.id, match.a.player, 'offer_draw', data))
        match.refresh_from_db()
        self.assertEqual((match.status, match.draw_offer), ('playing', 'a'))
        self.ok(service.act(t.id, match.b.player, 'offer_draw', data))
        match.refresh_from_db()
        self.assertEqual((match.winner, match.how), ('draw', 'agreed'))

    def test_encerrar_antes_da_hora_anula_o_que_estava_aberto(self):
        t = self.make(4)
        one, two = self.matches(t)
        self.win(t, one, 'a')
        self.refuse(service.act(t.id, self.people[2], 'finish'), 'anfitrião')
        self.ok(service.act(t.id, self.people[0], 'finish'))
        two.refresh_from_db()
        self.assertEqual((two.winner, two.games.get().game.status), ('void', 'finished'))
        self.assertEqual(self.fresh(t).entrants.get(final_rank=1).id, one.a_id)
        self.refuse(service.act(t.id, self.people[0], 'finish'), 'já acabou')

    def test_abandonado_por_dias_encerra(self):
        t = self.make(2)
        Entrant.objects.update(last_seen=self.later(-86400 * 8))
        service.sync(t.id)
        self.assertEqual(self.fresh(t).status, 'finished')

    def test_draft_avisado_uma_vez_e_de_novo_se_falhar(self):
        import uuid
        t = self.make(2)
        Tournament.objects.filter(pk=t.pk).update(draft_id=uuid.uuid4())
        told = []
        with mock.patch.object(bridge, 'tell_draft', lambda pk: told.append(pk) or len(told) > 1):
            self.ok(service.act(t.id, self.people[0], 'finish'))
            self.assertFalse(self.fresh(t).draft_told)
            clock.look({})
            clock.look({})
        self.assertEqual(len(told), 2)
        self.assertTrue(self.fresh(t).draft_told)

    def test_acoes_estranhas(self):
        t = self.make(2)
        stranger = person('Estranho')
        for action, data in (('ready', {}), ('drop', {}), ('forfeit', {}), ('next_round', {}), ('xyz', {}), (None, None), (['a'], 3),
                             ('set_result', {'match': 'x'}), ('sort_bots', {})):
            self.assertFalse(service.act(t.id, stranger, action, data)['ok'])
        self.assertFalse(service.act('00000000-0000-0000-0000-000000000000', stranger, 'drop')['ok'])


class BotTests(Base):
    def test_bot_contra_bot_pelo_trabalhador(self):
        t = self.make(2, bots=4, best_of=3)
        sims = [m for m in self.matches(t) if m.status == 'sim']
        if not sims:
            self.skipTest('sorteio sem bots juntos')
        match = sims[0]
        self.jobs[match.job_id] = ('done', {'games': [{'winner': 1, 'turns': 9}, {'winner': None, 'turns': 30}, {'winner': 1, 'turns': 8}]})
        service.sync(t.id)
        match.refresh_from_db()
        self.assertEqual((match.status, match.how, match.b_wins, match.draws), ('done', 'sim', 2, 1))
        self.assertEqual(match.games.first().turns, 9)

    def only_bots_left(self):
        t = self.make(1, bots=3, best_of=1)
        human = self.match_of(t, self.people[0])
        self.win(t, human, self.side(human, self.people[0]))
        return t, next(m for m in self.matches(t) if m.id != human.id)

    def test_trabalhador_mudo_vira_sorteio_marcado(self):
        t, match = self.only_bots_left()
        service.sync(t.id, self.later(service.SIM_PATIENCE - 5))
        match.refresh_from_db()
        self.assertEqual(match.status, 'sim')
        service.sync(t.id, self.later(service.SIM_PATIENCE + 5))
        match.refresh_from_db()
        self.assertEqual((match.status, match.how, max(match.a_wins, match.b_wins)), ('done', 'random', 1))
        self.assertEqual(self.cancelled, [match.job_id])     # ninguem joga a toa
        # Resposta atrasada nao troca o que ja foi mostrado
        winner = match.winner
        self.jobs[match.job_id] = ('done', {'games': [{'winner': 'ba'.index(winner), 'turns': 9}]})
        service.sync(t.id)
        match.refresh_from_db()
        self.assertEqual((match.winner, match.how), (winner, 'random'))

    def test_trabalhador_jogando_ganha_mais_prazo(self):
        t, match = self.only_bots_left()
        for status in ('running', 'busy'):
            self.jobs[match.job_id] = (status, None)
            service.sync(t.id, self.later(3 * 3600))       # a fila anda: nunca sorteia, por mais lento que seja
            match.refresh_from_db()
            self.assertEqual(match.status, 'sim')

    def test_enquanto_ha_gente_jogando_nao_sorteia(self):
        t = self.make(1, bots=3)
        self.jobs = {key: ('failed', None) for key in self.jobs}
        service.sync(t.id, self.later(9000))
        self.assertTrue(any(m.status == 'sim' for m in self.matches(t)))
        self.refuse(service.act(t.id, self.people[0], 'sort_bots', {'round': 1}), 'gente jogando')

    def test_anfitriao_sorteia_sem_esperar(self):
        t, match = self.only_bots_left()
        self.ok(service.act(t.id, self.people[0], 'sort_bots', {'round': 1}))
        match.refresh_from_db()
        self.assertEqual(match.how, 'random')

    def test_resposta_estragada_nao_derruba(self):
        t, match = self.only_bots_left()
        for bad in (None, {}, {'games': []}, {'games': [{'winner': 5}]}, {'games': 3}, {'games': [{'winner': True}]}, [1]):
            self.assertIsNone(service._read_games(t, bad))
        self.jobs[match.job_id] = ('done', {'games': 'x'})
        with self.assertLogs('torneio', 'ERROR'):
            service.sync(t.id)
        match.refresh_from_db()
        self.assertEqual(match.how, 'random')

    def test_gente_contra_bot_o_bot_ja_esta_pronto(self):
        t = self.make(1, bots=1)
        match, = self.matches(t)
        self.end_game(match, self.side(match, self.people[0]))
        match.refresh_from_db()
        self.assertEqual(match.stage['choice'], 'play')         # o bot perdeu e escolhe comecar
        self.ready(t, match)
        match.refresh_from_db()
        self.assertEqual((match.status, match.games.count()), ('playing', 2))
        self.refuse(service.act(t.id, self.people[0], 'offer_draw', {'match': match.id}), 'bot')

    def test_deck_mais_forte_ganha_mais_vezes_no_sorteio(self):
        from .forca import chance
        t = self.make(1, bots=2)
        strong, weak = t.entrants.filter(player__is_bot=True)
        self.assertAlmostEqual(chance(strong, weak), .5)
        strong.player.bot_level = 'hard'
        self.assertGreater(chance(strong, weak), .6)


class PageTests(Base):
    def login(self, player):
        session = self.client.session
        session['table_access'] = True
        session['player_id'] = str(player.id)
        session.save()

    def test_paginas_e_api(self):
        t = self.make(3)
        self.login(self.people[0])
        self.assertContains(self.client.get('/torneios/'), 'Teste')
        self.assertContains(self.client.get(t.get_absolute_url()), 'torneio.js')
        self.assertEqual(self.client.get('/torneios/00000000-0000-0000-0000-000000000000/').status_code, 404)
        data = self.client.get('/torneios/api/%s/state/' % t.id).json()['state']
        self.assertTrue(data['is_host'])
        self.assertEqual(self.client.get('/torneios/api/%s/sideboard/' % t.id).status_code, 404)
        url = '/torneios/api/%s/act/' % t.id
        self.assertEqual(self.client.post(url, 'x', content_type='application/json').status_code, 400)
        self.assertFalse(self.client.post(url, {'action': 'xyz'}, content_type='application/json').json()['ok'])
        self.assertTrue(self.client.post(url, {'action': 'drop'}, content_type='application/json').json()['ok'])

    def test_estado_sem_lista_de_deck(self):
        t = self.make(3)
        text = json.dumps(state.state_for(t, self.people[0]))
        for secret in ('Urso', 'Forest', 'deck_id', 'library'):
            self.assertNotIn(secret, text)

    def test_relogio_confere_so_quando_precisa(self):
        t = self.make(2)
        memory = {}
        with mock.patch.object(service, 'sync', wraps=service.sync) as sync:
            clock.look(memory)
            clock.look(memory)
            self.assertEqual(sync.call_count, 1)
            presence.join('c9', t.id, self.people[0].id)
            clock.look(memory)
            self.assertEqual(sync.call_count, 2)


class WorkerBridgeTests(TransactionTestCase):
    """A fila de verdade do laboratorio, sem trabalhador rodando."""

    def test_como_a_fila_e_lida(self):
        from laboratorio.models import Job, WorkerStatus
        ident = bridge.enqueue_sim({'match': 1, 'best_of': 3})
        job = Job.objects.filter(pk=ident)
        self.assertEqual(bridge.read_sim(ident)[0], 'waiting')            # ninguem de pe
        now = timezone.now()
        WorkerStatus.objects.create(pk=1, beat_at=now, started_at=now)
        self.assertEqual(bridge.read_sim(ident)[0], 'busy')
        job.update(progress=1)                                            # entre um jogo e outro do confronto
        self.assertEqual(bridge.read_sim(ident)[0], 'running')
        job.update(status='running', progress=0)
        self.assertEqual(bridge.read_sim(ident)[0], 'running')
        self.assertEqual(bridge.sim_game(ident), 1)
        WorkerStatus.objects.update(beat_at=now - timedelta(minutes=2))   # reiniciando: ainda conta como de pe
        self.assertEqual(bridge.read_sim(ident)[0], 'running')
        WorkerStatus.objects.update(beat_at=now - timedelta(minutes=10))  # caiu no meio
        self.assertEqual(bridge.read_sim(ident)[0], 'waiting')
        old = now - timedelta(seconds=bridge.WORKER_STUCK + 60)
        WorkerStatus.objects.update(beat_at=now, started_at=old)          # da sinal, mas nao avanca
        job.update(created_at=old, last_run_at=old)
        self.assertEqual(bridge.read_sim(ident)[0], 'waiting')
        other = bridge.enqueue_sim({'match': 2, 'best_of': 3})
        Job.objects.filter(pk=other).update(last_run_at=now)              # avanca em outro confronto
        self.assertEqual(bridge.read_sim(ident)[0], 'running')
        job.update(status='queued')
        bridge.cancel_sim(ident)
        self.assertEqual(job.get().status, 'cancelled')
        self.assertEqual(bridge.read_sim(ident)[0], 'failed')
        bridge.cancel_sim(ident)
