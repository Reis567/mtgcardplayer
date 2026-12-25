"""BOT (tela): quem pode atacar agora, dito pelo servidor. Enjoo de invocacao, deus sem devocao, veiculo parado."""
from game.models import Game, GameObject
from realtime import consumers

from .tests import BotTableBase, make_card
from .view import read_table

NYLEA = ('Nylea, Keen-Eyed', 'Legendary Enchantment Creature — God', '{3}{G}',
         "Indestructible\nAs long as your devotion to green is less than five, Nylea, Keen-Eyed isn't a creature.\n"
         "Creature spells you cast cost {1} less to cast.", '5', '6')
FENRIR = ('Summon: Fenrir', 'Enchantment Creature — Saga Wolf', '{2}{G}',
          '(As this Saga enters and after your draw step, add a lore counter. Sacrifice after III.)\n'
          'I — Search your library for a basic land card, put it onto the battlefield tapped, then shuffle.', '3', '2')
SYTHIS = ('Sythis, Harvest\'s Hand', 'Legendary Enchantment Creature — Nymph', '{G}{W}',
          'Whenever you cast an enchantment spell, you gain 1 life and draw a card.', '1', '2')


class WhoCanAttackTests(BotTableBase):
    def setUp(self):
        super().setUp()
        self.clear(self.me)
        self.clear(self.bot)

    def star_card(self, gp, name, type_line, cost, text, power, toughness):
        return GameObject.objects.create(game=self.game, owner=gp, controller=gp, zone='battlefield',
                                         card=make_card(name, type_line, cost, text, power, toughness))

    def pass_to(self, gp):
        """O turno vira de verdade (next_turn), ate chegar a vez deste assento."""
        for _ in range(4):
            game = self.fresh_game()
            active = self.seat(game.active_player_seat)
            self.assertTrue(consumers.GameConsumer._execute_game_action(self.consumer(active), 'next_turn', {})['success'])
            if self.fresh_game().active_player_seat == gp.seat_position:
                return
        self.fail('a vez nao chegou')

    def why(self, obj, gp=None):
        shown = self.public(gp)['bot']
        key = str(getattr(obj, 'id', obj))
        return (shown['units'].get(key) or shown['idle'].get(key))['why']

    def test_quem_estava_pode_e_quem_chegou_neste_turno_nao(self):
        old = self.put(self.me, 'Grizzly Bears', 'battlefield')
        self.pass_to(self.bot)
        self.pass_to(self.me)
        hand = self.put(self.me, 'Hill Giant', 'hand')
        self.assertTrue(self.act(self.me, 'move_card', {'object_id': str(hand.id), 'zone': 'battlefield'})['success'])
        copy = self.act(self.me, 'copy_object', {'object_id': str(old.id)})
        self.assertTrue(copy['success'], copy)
        copy_id = str(GameObject.objects.get(game=self.game, is_token=True).id)
        self.assertEqual([self.why(old), self.why(hand), self.why(copy_id)], ['', 'entrou neste turno', 'entrou neste turno'])
        # Volta depois de uma volta da mesa: todas podem
        self.pass_to(self.bot)
        self.pass_to(self.me)
        self.assertEqual([self.why(old), self.why(hand), self.why(copy_id)], ['', '', ''])

    def test_saiu_e_voltou_desfazer_e_troca_de_dono(self):
        bear = self.put(self.me, 'Grizzly Bears', 'battlefield')
        giant = self.put(self.me, 'Hill Giant', 'battlefield')
        theirs = self.put(self.bot, 'Craw Wurm', 'battlefield')
        self.pass_to(self.bot)
        self.pass_to(self.me)
        self.act(self.me, 'move_card', {'object_id': str(bear.id), 'zone': 'exile'})
        self.act(self.me, 'move_card', {'object_id': str(bear.id), 'zone': 'battlefield'})
        self.assertEqual([self.why(bear), self.why(giant)], ['entrou neste turno', ''])
        # so mudar de fileira nao e chegar
        self.act(self.me, 'move_card', {'object_id': str(giant.id), 'zone': 'battlefield', 'target_seat': 0, 'row': 'enchantments'})
        self.assertEqual(self.why(giant), '')
        self.act(self.me, 'undo')
        self.act(self.me, 'undo')
        self.act(self.me, 'undo')
        self.assertEqual(self.why(bear), '')
        # a criatura que passou para o meu lado neste turno
        consumers.GameConsumer._execute_game_action(self.consumer(self.bot), 'move_card', {
            'object_id': str(theirs.id), 'zone': 'battlefield', 'target_seat': 0})
        self.assertEqual(self.why(theirs), 'entrou neste turno')

    def test_impeto_proprio_ou_dado_libera(self):
        self.pass_to(self.bot)
        self.pass_to(self.me)
        fast = self.star_card(self.me, 'Raging Goblin', 'Creature — Goblin', '{R}', 'Haste', '1', '1')
        slow = self.put(self.me, 'Grizzly Bears', 'battlefield')
        self.assertEqual([self.why(fast), self.why(slow)], ['', 'entrou neste turno'])
        self.star_card(self.me, 'Fervor', 'Enchantment', '{2}{R}', 'Creatures you control have haste.', None, None)
        self.assertEqual(self.why(slow), '')

    def test_primeiro_turno_e_mesa_sem_a_anotacao(self):
        # Partida que ja estava aberta na troca de versao: sem anotacao a mesa nao acusa ninguem
        bear = self.put(self.me, 'Grizzly Bears', 'battlefield')
        Game.objects.filter(id=self.game.id).update(active_player_seat=0)
        game = self.fresh_game()
        self.assertEqual(game.table_state['steady'], {'turn': 1, 'ids': []})
        self.assertEqual(self.why(bear), 'entrou neste turno')
        table = dict(game.table_state)
        table.pop('steady')
        Game.objects.filter(id=game.id).update(table_state=table)
        self.assertEqual(self.why(bear), '')

    def test_o_servidor_aceita_o_ataque_de_quem_chegou_agora(self):
        self.pass_to(self.bot)
        self.pass_to(self.me)
        bear = self.put(self.me, 'Grizzly Bears', 'battlefield')
        self.assertEqual(self.why(bear), 'entrou neste turno')
        result = self.act(self.me, 'bot_attack', {'attackers': [str(bear.id)], 'target_seat': 1})
        self.assertTrue(result['success'], result)

    def test_nylea_so_e_criatura_com_devocao_cinco(self):
        nylea = self.star_card(self.me, *NYLEA)
        fenrir = self.star_card(self.me, *FENRIR)
        sythis = self.star_card(self.me, *SYTHIS)
        self.pass_to(self.bot)
        self.pass_to(self.me)
        shown = self.public()['bot']
        self.assertNotIn(str(nylea.id), shown['units'])
        self.assertEqual(shown['idle'][str(nylea.id)]['why'], 'devoção 3 de 5: ainda não é criatura')
        self.assertEqual(shown['units'][str(fenrir.id)]['why'], '')       # saga criatura: ataca
        refused = self.act(self.me, 'bot_attack', {'attackers': [str(nylea.id)], 'target_seat': 1})
        self.assertEqual((refused['success'], refused['code']), (False, 'illegal'))
        # duas fichas de copia da Sythis: o custo copiado conta
        self.act(self.me, 'copy_object', {'object_id': str(sythis.id), 'count': 2})
        shown = self.public()['bot']
        self.assertEqual(shown['units'][str(nylea.id)]['why'], '')
        self.assertEqual(shown['units'][str(nylea.id)]['power'], 5)
        self.assertNotIn(str(nylea.id), shown['idle'])

    def test_atacar_mesmo_assim_com_quem_nao_e_criatura(self):
        nylea = self.star_card(self.me, *NYLEA)
        self.pass_to(self.bot)
        self.pass_to(self.me)
        result = self.act(self.me, 'bot_attack', {'attackers': [str(nylea.id)], 'target_seat': 1, 'force': True})
        self.assertTrue(result['success'], result)
        self.assertEqual(self.seat(1).life, 35)

    def test_deus_do_bot_abaixo_da_devocao_nao_ataca_nem_bloqueia(self):
        nylea = self.star_card(self.bot, *NYLEA)
        wolf = self.star_card(self.me, 'Lobo', 'Creature — Wolf', '{G}', '', '2', '2')
        self.pass_to(self.bot)
        self.assertNotIn(str(nylea.id), [perm.id for perm in read_table(self.fresh_game(), me=1).creatures(1)])
        self.pass_to(self.me)
        self.assertTrue(self.act(self.me, 'bot_attack', {'attackers': [str(wolf.id)], 'target_seat': 1})['success'])
        self.assertEqual(self.seat(1).life, 38)       # ninguem bloqueou

    def test_veiculo_so_com_tripulacao(self):
        cart = self.star_card(self.me, 'Carroça', 'Artifact — Vehicle', '{2}', 'Crew 1', '4', '4')
        self.pass_to(self.bot)
        self.pass_to(self.me)
        self.assertEqual(self.why(cart), 'veículo sem tripulação')
        game = self.fresh_game()
        table = {**game.table_state, 'assist_eot': {'turn': game.turn_number, 'cards': {str(cart.id): {'kw': ['creature']}}}}
        Game.objects.filter(id=game.id).update(table_state=table)
        shown = self.public()['bot']
        self.assertEqual((shown['units'][str(cart.id)]['why'], shown['units'][str(cart.id)]['power']), ('', 4))
        self.assertTrue(self.act(self.me, 'bot_attack', {'attackers': [str(cart.id)], 'target_seat': 1})['success'])

    def test_a_criatura_que_o_bot_acabou_de_receber_nao_ataca(self):
        mine = self.put(self.me, 'Craw Wurm', 'battlefield')
        self.pass_to(self.bot)
        self.act(self.me, 'move_card', {'object_id': str(mine.id), 'zone': 'battlefield', 'target_seat': 1})
        perm = read_table(self.fresh_game(), me=1).perm(mine.id)
        self.assertEqual((perm.seat, perm.fresh, perm.can_attack), (1, True, False))
