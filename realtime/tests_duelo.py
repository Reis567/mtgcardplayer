"""Ataque entre pessoas (game/duelo.py): quem perde confirma, e ninguem mexe na carta do outro."""
from game.models import GameAction, GameObject, GamePlayer
from game.replay_steps import _acts

from . import consumers
from .tests_autopay import AutopayBase, card


class DuelTests(AutopayBase):
    players = 3

    def setUp(self):
        super().setUp()
        self.c = self.seats[2]
        self.game.active_player_seat = self.a.seat_position
        self.game.save()

    def beast(self, gp, name, power, toughness, text='', **extra):
        made = card(name, 'Creature — Beast', text=text, power=str(power), toughness=str(toughness))
        return GameObject.objects.create(game=self.game, card=made, owner=gp, controller=gp, zone='battlefield', **extra)

    def attack(self, gp, target, *objs):
        result = self.act(gp, 'declare_attack', {'object_ids': [str(one.id) for one in objs], 'target_seat': target.seat_position})
        self.assertTrue(result['success'], result)

    def table(self, gp=None):
        gp = gp or self.b
        return consumers.state_for_seat(self.state(gp), gp.seat_position)['gente']

    def combat(self, gp):
        return next((one for one in self.table()['combats'] if one['defender_seat'] == gp.seat_position), None)

    def test_bloqueio_confirmado_por_quem_defende(self):
        big, small, wall = self.beast(self.a, 'Grande', 5, 5), self.beast(self.a, 'Pequeno', 2, 2), self.beast(self.b, 'Muro', 3, 3)
        self.attack(self.a, self.b, big, small)
        combat = self.combat(self.b)
        self.assertEqual({unit['name']: (unit['power'], unit['toughness']) for unit in combat['attackers']}, {'Grande': (5, 5), 'Pequeno': (2, 2)})
        self.assertIn(str(wall.id), self.table()['units'])
        self.assertEqual(self.life(self.b), 40)                                    # nada sozinho
        ask = {'combat_id': combat['id'], 'blocks': {str(small.id): [str(wall.id)]}}
        for other in (self.a, self.c):
            self.assertEqual(self.act(other, 'bot_block', ask)['code'], 'gone')    # so quem foi atacado
        preview = self.act(self.b, 'bot_preview', ask)
        self.assertTrue(preview['private'])
        self.assertEqual((preview['preview']['player_damage'], self.life(self.b)), (5, 40))
        result = self.act(self.b, 'bot_block', ask)
        self.assertTrue(result['success'], result)
        self.assertEqual(self.life(self.b), 35)
        self.assertEqual(self.fresh(small).zone, 'battlefield')                    # a carta e do dono: ele manda embora
        now = self.table()
        self.assertEqual((now['combats'], now['units'], len(now['lasts'])), ([], None, 1))
        self.assertEqual([one['name'] for one in now['lasts'][0]['dead_human']], ['Pequeno'])
        self.assertEqual(self.state()['attacks'], {})
        self.assertEqual(self.act(self.b, 'bot_block', ask)['code'], 'gone')       # segundo toque nao cobra de novo
        self.assertFalse(self.act(self.b, 'bot_bury', {'object_ids': [str(small.id)]})['success'])
        self.assertTrue(self.act(self.a, 'bot_bury', {'object_ids': [str(small.id)]})['success'])
        self.assertEqual(self.fresh(small).zone, 'graveyard')
        row = GameAction.objects.get(game=self.game, action_type='damage')
        self.assertIn(f'Combate: {self.a.player.nickname} atacou {self.b.player.nickname}.', row.display_text)
        self.assertEqual(row.data['attacker'], self.a.seat_position)

    def test_desfazer_devolve_o_ataque_a_espera(self):
        bear = self.beast(self.a, 'Urso', 4, 4)
        self.attack(self.a, self.b, bear)
        combat = self.combat(self.b)
        self.assertTrue(self.act(self.b, 'bot_block', {'combat_id': combat['id']})['success'])
        self.assertEqual(self.life(self.b), 36)
        self.assertTrue(self.act(self.b, 'undo')['success'])
        self.assertEqual((self.life(self.b), self.combat(self.b)['id'], self.table()['lasts']), (40, combat['id'], []))
        self.assertEqual([row['kind'] for row in self.table()['feed']], ['attack'])

    def test_a_mao_nao_muda_nada_e_nao_volta_a_perguntar(self):
        bear, other = self.beast(self.a, 'Urso', 4, 4), self.beast(self.a, 'Lobo', 1, 1)
        self.attack(self.a, self.b, bear)
        self.assertTrue(self.act(self.b, 'bot_block', {'combat_id': self.combat(self.b)['id'], 'manual': True})['success'])
        self.assertIsNone(self.combat(self.b))
        self.assertEqual(self.life(self.b), 40)
        self.assertEqual(self.state()['attacks'], {str(bear.id): self.b.seat_position})
        self.attack(self.a, self.b, other)                                          # atacante novo: pergunta outra vez
        self.assertEqual(len(self.combat(self.b)['attackers']), 2)

    def test_dois_defensores_e_o_turno_que_passa(self):
        one, two = self.beast(self.a, 'Urso', 4, 4), self.beast(self.a, 'Lobo', 1, 1)
        self.attack(self.a, self.b, one)
        self.attack(self.a, self.c, two)
        self.act(self.a, 'go_to_phase', {'phase': 'main2'})
        self.assertEqual(len(self.table()['combats']), 2)                           # passar de fase nao rouba a resposta
        self.assertTrue(self.act(self.c, 'bot_block', {'combat_id': self.combat(self.c)['id']})['success'])
        self.assertEqual((self.life(self.c), self.life(self.b)), (39, 40))
        self.assertIsNotNone(self.combat(self.b))
        self.act(self.a, 'next_turn')
        self.assertEqual((self.table()['combats'], self.table()['lasts']), ([], []))

    def test_virada_para_baixo_nao_revela(self):
        secret = self.beast(self.a, 'Segredo', 9, 9, is_face_down=True)
        self.attack(self.a, self.b, secret)
        unit = self.combat(self.b)['attackers'][0]
        self.assertEqual((unit['name'], unit['power'], unit['toughness'], unit['image']), ('Carta virada para baixo', 2, 2, ''))
        self.assertNotIn('Segredo', str(self.table()))
        self.act(self.b, 'bot_block', {'combat_id': self.combat(self.b)['id']})
        self.assertNotIn('Segredo', str(self.table()) + ' '.join(self.log_texts()))

    def test_dano_de_comandante_e_vinculo(self):
        boss = self.beast(self.a, 'Chefe', 6, 6, text='Lifelink', is_commander=True)
        table = {**(self.game.table_state or {}), 'cmd_damage': {str(self.b.seat_position): {str(boss.id): 15}}}
        type(self.game).objects.filter(id=self.game.id).update(table_state=table)
        self.attack(self.a, self.b, boss)
        result = self.act(self.b, 'bot_block', {'combat_id': self.combat(self.b)['id']})
        self.assertTrue(result['success'], result)
        self.assertEqual((self.life(self.a), self.life(self.b)), (46, 34))
        self.assertFalse(GamePlayer.objects.get(id=self.b.id).is_alive)             # 21 do mesmo comandante, confirmado por ele
        self.assertTrue(any('21 de dano de um comandante e perdeu' in text for text in self.log_texts()))
