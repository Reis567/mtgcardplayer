"""GENTE: a jogada do outro na mesa de pessoas (game/gente.py): frase, alvo, resumo e o que nunca vaza."""
import json

from engine.bot.tests import BotTableBase
from game.models import GameAction, GameObject

from . import consumers
from .tests_autopay import AutopayBase, card


class PeopleTests(AutopayBase):
    def put(self, gp, name, zone='hand', type_line='Creature — Bear', **extra):
        return GameObject.objects.create(game=self.game, card=card(name, type_line), owner=gp, controller=gp, zone=zone, **extra)

    def move(self, gp, obj, zone='battlefield', **extra):
        result = self.act(gp, 'move_card', {'object_id': str(getattr(obj, 'id', obj)), 'zone': zone, **extra})
        self.assertTrue(result['success'], result)

    def feed(self, gp=None):
        gp = gp or self.b
        return consumers.state_for_seat(self.state(gp), gp.seat_position)['gente']['feed']

    def arrows(self, gp, rows):
        run = consumers.GameConsumer.__dict__['save_arrows'].func
        clean = [consumers.clean_arrow(row, gp.seat_position) for row in rows]
        return run(self.consumer(gp), 'add', [row for row in clean if row])

    def test_magica_terreno_e_saida_do_campo(self):
        nick = self.a.player.nickname
        bear, land = self.put(self.a, 'Urso'), self.put(self.a, 'Clareira', type_line='Land')
        self.move(self.a, bear)
        self.move(self.a, land)
        self.move(self.a, bear, 'graveyard')
        rows = self.feed()
        self.assertEqual([(row['kind'], row['text']) for row in rows], [
            ('left', f'{nick} moveu Urso do campo para o cemitério'),
            ('land', f'{nick} jogou o terreno Clareira'), ('cast', f'{nick} conjurou Urso')])
        self.assertEqual((rows[2]['card'], rows[2]['card_id'], rows[2]['seat']), ('Urso', str(bear.id), self.a.seat_position))
        for text in self.log_texts():
            self.assertNotRegex(text, r'\b(hand|battlefield|graveyard|library)\b')

    def test_mao_e_grimorio_nunca_aparecem(self):
        secret, kept, down = self.put(self.a, 'Segredo', 'library'), self.put(self.a, 'Guardada'), self.put(self.a, 'Disfarce')
        self.move(self.a, 'library_top', 'hand')
        self.move(self.a, secret, 'hand')                          # tutor
        self.move(self.a, kept, 'library')
        self.move(self.a, down, face_down=True)
        said = json.dumps([self.feed(), consumers.state_for_seat(self.state(self.b), self.b.seat_position)['recent_actions']], ensure_ascii=False, default=str)
        for name in ('Segredo', 'Guardada', 'Disfarce'):
            self.assertNotIn(name, said)
        for obj in (secret, kept, down):
            self.assertNotIn(str(obj.id), json.dumps(self.feed()))
        nick = self.a.player.nickname
        texts = self.log_texts()
        self.assertIn(f'{nick} comprou uma carta', texts)
        self.assertIn(f'{nick} pôs na mão uma carta da biblioteca', texts)
        self.assertIn(f'{nick} colocou no campo uma carta virada para baixo da mão', texts)
        self.assertEqual([row['kind'] for row in self.feed()], ['down'])

    def test_a_seta_vira_alvo_da_jogada(self):
        bolt, bear = self.put(self.a, 'Raio', type_line='Instant'), self.put(self.b, 'Urso', 'battlefield')
        hidden, hand = self.put(self.b, 'Mistério', 'battlefield', is_face_down=True), self.put(self.b, 'Mão')
        self.move(self.a, bolt)
        rows = [{'sourceCardId': str(bolt.id), 'targetType': 'card', 'targetId': str(one.id)} for one in (bear, hidden, hand)]
        rows.append({'sourceCardId': str(bolt.id), 'targetType': 'player', 'targetId': self.b.seat_position})
        self.assertTrue(self.arrows(self.a, rows))
        marks = self.feed(self.a)[0]['marks']
        self.assertEqual([mark['name'] for mark in marks], ['Urso', 'carta virada para baixo', self.b.player.nickname])
        self.assertFalse(self.arrows(self.a, rows))                # de novo: nada muda
        self.assertFalse(self.arrows(self.b, rows[:1]))            # carta que nao foi ele que jogou

    def test_desfazer_tira_a_jogada(self):
        self.move(self.a, self.put(self.a, 'Urso'))
        self.assertEqual(len(self.feed()), 1)
        self.assertTrue(self.act(self.a, 'undo')['success'])
        self.assertEqual(self.feed(), [])

    def test_ataque_e_ficha(self):
        bear = self.put(self.a, 'Urso', 'battlefield')
        self.act(self.a, 'create_token', {'token_name': 'Soldado', 'count': 2, 'power': 1, 'toughness': 1})
        attacked = self.act(self.a, 'declare_attack', {'object_ids': [str(bear.id)], 'target_seat': self.b.seat_position})
        self.assertTrue(attacked['success'], attacked)
        rows = self.feed()
        self.assertEqual([row['kind'] for row in rows], ['attack', 'token'])
        self.assertEqual([mark['name'] for mark in rows[0]['marks']], ['Urso'])


class SoloTests(BotTableBase):
    def test_contra_a_maquina_nao_muda(self):
        run = consumers.GameConsumer.__dict__['get_game_state'].func
        consumer = consumers.GameConsumer()
        consumer.game_id, consumer.player_id, consumer.seat = str(self.game.id), str(self.me.player_id), self.me.seat_position
        state = run(consumer)
        self.assertIsNone(state['gente'])
        self.assertTrue(state['bot'])
        self.assertFalse(GameAction.objects.filter(game=self.game, data__has_key='play').exists())
