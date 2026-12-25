"""MESA-LIMITADA: bots na partida de draft (1x1, 20 de vida, 40 cartas, sem comandante)."""
from unittest import mock

from accounts.models import PlayerProfile
from game import limited
from game.models import Game, GameFinish
from game.tests_limited import LimitedBase, card, limited_deck, person

from . import runner, sim, turn


class LimitedSimTests(LimitedBase):
    def decks(self):
        spell = card('Raio de Teste', 'Instant', '{G}', 1, 'G', None, None, 'Raio de Teste deals 3 damage to any target.')
        return [limited_deck(self.ana, extra=[(spell, 4)]), limited_deck(self.bia)]

    def test_partida_inteira_termina_sem_problema(self):
        result = sim.play_limited(['medio', 'bom'], self.decks(), first=1, seed=7)
        self.assertEqual((result['error'], result['problems'], result['ended']), ('', [], 'vitoria'), result.get('trace'))
        self.assertIn(result['winner'], (0, 1))
        self.assertTrue(all(life <= 40 for life in result['life']))
        self.assertGreater(result['attacks'], 0)
        # nada fica para tras, e o torneio nao e avisado de simulacao
        self.assertFalse(Game.objects.exists() or GameFinish.objects.exists())
        self.assertEqual(self.calls, [])

    def test_mesmo_nivel_usa_dois_perfis(self):
        result = sim.play_limited(['noob', 'noob'], self.decks(), first=0, seed=3)
        self.assertEqual((result['error'], result['ended']), ('', 'vitoria'))
        self.assertGreaterEqual(PlayerProfile.objects.filter(is_bot=True, bot_level='noob').count(), 2)

    def test_melhor_de_tres_quem_perdeu_comeca(self):
        wins = iter([0, None, 1, 1])
        firsts = []

        def fake(levels, decks, *, first, **options):
            firsts.append(first)
            return {'error': '', 'winner': next(wins), 'turns': 9}
        with mock.patch.object(sim, 'play_limited', fake):
            result = sim.play_match([None, None], ['medio', 'bom'], best_of=3, first=0, seed=1)
        self.assertEqual([game['winner'] for game in result['games']], [0, None, 1, 1])
        self.assertEqual(firsts, [0, 1, 1, 0])

    def test_so_empates_para_no_limite(self):
        with mock.patch.object(sim, 'play_limited', lambda *a, **k: {'error': '', 'winner': None, 'turns': 60}):
            self.assertEqual(len(sim.play_match([None, None], ['medio', 'bom'], best_of=3)['games']), 5)

    def test_jogo_quebrado_levanta(self):
        with mock.patch.object(sim, 'play_limited', lambda *a, **k: {'error': 'x', 'winner': None, 'turns': 1}):
            with self.assertRaises(RuntimeError):
                sim.play_match([None, None], ['medio', 'bom'], best_of=1)


class LimitedLiveBotTests(LimitedBase):
    """Contra gente, pelo mesmo passo que o servidor da mesa roda."""
    def setUp(self):
        super().setUp()
        self.bot = person('Bot do draft', is_bot=True, bot_level='hard', active=False)

    def table(self, first):
        return self.game(first_seat=first, entries=[(self.ana, self.deck_a), (self.bot, limited_deck(self.bot))])

    def test_nivel_vem_do_perfil_e_espera_a_pessoa(self):
        state = self.table(1).table_state['bot']
        self.assertEqual((state['seats'], state['started']), ({'1': {'level': 'hard'}}, False))

    def test_bot_que_comeca_nao_compra_e_devolve_a_vez(self):
        game = self.table(1)
        table = {**game.table_state, 'bot': {**game.table_state['bot'], 'started': True}}
        Game.objects.filter(id=game.id).update(table_state=table)
        runner.forget(game.id)
        bot = game.players.get(seat_position=1)
        from game.models import GameObject
        library = GameObject.objects.filter(owner=bot, zone='library').count()
        for _ in range(60):
            turn.step(game.id)
            game.refresh_from_db()
            if game.active_player_seat == 0:
                break
        self.assertEqual(game.active_player_seat, 0)
        self.assertEqual(GameObject.objects.filter(owner=bot, zone='library').count(), library)

    def test_bot_sem_grimorio_perde_e_o_torneio_sabe(self):
        from game.models import GameObject
        game = self.table(0)
        table = {**game.table_state, 'bot': {**game.table_state['bot'], 'started': True}}
        Game.objects.filter(id=game.id).update(table_state=table, turn_number=8, active_player_seat=1, current_phase='untap')
        GameObject.objects.filter(owner__player=self.bot, zone='library').delete()
        for _ in range(60):
            turn.step(game.id)
            game.refresh_from_db()
            if game.status == 'finished':
                break
        self.assertEqual((game.status, game.winner and game.winner.seat_position), ('finished', 0))
        GameFinish.objects.update(due_at=game.finished_at)
        limited.settle_due()
        self.assertEqual(self.calls, [(game.id, 0)])
