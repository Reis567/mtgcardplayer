"""MAGICA: instantanea e feitico esperam no campo o Resolver de quem jogou (game/magica.py)."""
from game import magica, replay_steps
from game.models import Game, GameAction, GameObject
from engine.bot.tests import BotTableBase

from . import consumers
from .tests_autopay import AutopayBase, card


class DestinationTests(AutopayBase):
    def to(self, name, text='', type_line='Sorcery', origin='hand', **extra):
        flags = {key: extra.pop(key) for key in ('is_token', 'is_commander', 'transformed') if key in extra}
        return magica.destination(card(name, type_line, text=text, **extra), origin=origin, **flags)[0]

    def test_o_texto_da_carta_decide(self):
        self.assertEqual(self.to('Raio', 'Raio deals 3 damage to any target.', 'Instant'), 'graveyard')
        self.assertEqual(self.to('Temporal Trespass', 'Delve (Each card you exile from your graveyard while casting this spell '
                                 'pays for {1}.)\nTake an extra turn after this one. Exile Temporal Trespass.'), 'exile')
        self.assertEqual(self.to('Rousing Refrain', 'Add {R}. Exile Rousing Refrain with three time counters on it.'), 'exile')
        self.assertEqual(self.to('Beacon of Life', "You gain life. Shuffle Beacon of Life into its owner's library."), 'library')
        self.assertEqual(self.to('Nexus of Fate', "Take an extra turn after this one.\nIf Nexus of Fate would be put into a graveyard "
                                 "from anywhere, reveal Nexus of Fate and shuffle it into its owner's library instead."), 'library')
        self.assertEqual(self.to('Volta', "Draw a card. Return Volta to its owner's hand."), 'hand')

    def test_o_que_e_condicional_ou_custo_nao_muda_o_destino(self):
        self.assertEqual(self.to('Swords to Plowshares', 'Exile target creature. Its controller gains life.', 'Instant'), 'graveyard')
        self.assertEqual(self.to('Ray of Revelation', 'You may exile this card from your graveyard.'), 'graveyard')
        self.assertEqual(self.to('Mind', '{2}{U}, Exile this card from your graveyard: Draw a card.', 'Instant'), 'graveyard')
        self.assertEqual(self.to('Capsize', "Buyback {3} (You may pay an additional {3}. If you do, put this card into your hand.)\n"
                                 "Return target permanent to its owner's hand.", 'Instant'), 'graveyard')
        self.assertEqual(self.to('Mortal Coil', "If a land card is revealed this way, return Mortal Coil to its owner's hand."), 'graveyard')

    def test_de_onde_veio_conta(self):
        loot = dict(name='Faithless Looting', text='Draw two cards.\nFlashback {2}{R} (Then exile it.)')
        self.assertEqual(self.to(**loot), 'graveyard')
        self.assertEqual(self.to(**loot, origin='graveyard'), 'exile')
        self.assertEqual(self.to('Raio', 'Raio deals 3 damage.', 'Instant', origin='graveyard'), 'exile')
        self.assertEqual(self.to('Cling to Dust', 'Exile target card.\nEscape\u2014{3}{B}, Exile five other cards.', origin='graveyard'), 'graveyard')
        self.assertEqual(self.to('Raven', 'Target player discards a card.\nRetrace', origin='graveyard'), 'graveyard')
        rebound = dict(name='Ephemerate', type_line='Instant', text='Exile target creature you control, then return it.\nRebound (If you cast.)')
        self.assertEqual(self.to(**rebound), 'exile')
        self.assertEqual(self.to(**rebound, origin='exile'), 'graveyard')
        self.assertEqual(self.to('Commit // Memory', 'Put target spell away.', 'Instant // Sorcery', origin='graveyard', layout='split',
                                 back_face_name='Memory', back_face_type_line='Sorcery',
                                 back_face_oracle_text='Aftermath (Then exile it.)\nEach player draws.'), 'exile')

    def test_copia_e_comandante(self):
        self.assertEqual(self.to('Raio', is_token=True), 'gone')
        self.assertEqual(self.to('Raio', is_commander=True), 'command')


class ResolveTests(AutopayBase):
    def cast(self, gp, name='Raio', text='', type_line='Instant', zone='hand', **extra):
        obj = GameObject.objects.create(game=self.game, card=card(name, type_line, text=text, **extra), owner=gp, controller=gp, zone=zone)
        result = self.act(gp, 'move_card', {'object_id': str(obj.id), 'zone': 'battlefield'})
        self.assertTrue(result['success'], result)
        return obj

    def resolving(self, gp=None):
        return self.state(gp)['resolving']

    def test_marca_todos_veem_e_so_quem_jogou_resolve(self):
        obj = self.cast(self.a)
        seen = consumers.state_for_seat(self.state(self.b), self.b.seat_position)['resolving']
        self.assertEqual(seen[str(obj.id)]['seat'], self.a.seat_position)
        self.assertEqual(seen[str(obj.id)]['to'], 'graveyard')
        self.assertFalse(self.act(self.b, 'resolve_spell', {'object_id': str(obj.id)})['success'])
        self.assertEqual(self.fresh(obj).zone, 'battlefield')
        result = self.act(self.a, 'resolve_spell', {'object_id': str(obj.id)})
        self.assertEqual(result['resolved'], {'id': str(obj.id), 'name': 'Raio', 'to': 'graveyard', 'seat': self.a.seat_position})
        self.assertEqual(self.fresh(obj).zone, 'graveyard')
        self.assertIn(f'{self.a.player.nickname} resolveu Raio: foi para o cemitério', self.log_texts())
        self.assertEqual(self.resolving(), {})
        self.assertNotIn(str(obj.id), Game.objects.get(id=self.game.id).table_state['magias'])
        self.assertFalse(self.act(self.a, 'resolve_spell', {'object_id': str(obj.id)})['success'])

    def test_nada_sai_sozinho(self):
        obj = self.cast(self.a)
        for _ in range(3):
            self.act(self.a, 'next_turn')
        self.assertEqual(self.fresh(obj).zone, 'battlefield')
        self.assertIn(str(obj.id), self.resolving())

    def test_outro_destino_e_deixar_no_campo(self):
        one, two = self.cast(self.a), self.cast(self.a, 'Capsize')
        self.assertTrue(self.act(self.a, 'resolve_spell', {'object_id': str(two.id), 'zone': 'hand'})['success'])
        self.assertEqual(self.fresh(two).zone, 'hand')
        self.assertTrue(self.act(self.a, 'resolve_spell', {'object_id': str(one.id), 'zone': 'stay'})['success'])
        self.assertEqual(self.fresh(one).zone, 'battlefield')
        self.assertEqual(self.resolving(), {})
        self.act(self.a, 'undo')
        self.assertIn(str(one.id), self.resolving())
        # comando so para comandante: pedido torto cai no destino do texto
        self.assertTrue(self.act(self.a, 'resolve_spell', {'object_id': str(one.id), 'zone': 'command'})['success'])
        self.assertEqual(self.fresh(one).zone, 'graveyard')

    def test_do_cemiterio_vai_para_o_exilio_e_desfazer_volta_uma_por_vez(self):
        one = self.cast(self.a, 'Looting', 'Draw.\nFlashback {2}{R}', 'Sorcery', zone='graveyard')
        two = self.cast(self.a, 'Raio')
        self.act(self.a, 'resolve_spell', {'object_id': str(one.id)})
        self.act(self.a, 'resolve_spell', {'object_id': str(two.id)})
        self.assertEqual((self.fresh(one).zone, self.fresh(two).zone), ('exile', 'graveyard'))
        self.assertTrue(self.act(self.a, 'undo')['success'])
        self.assertEqual((self.fresh(one).zone, self.fresh(two).zone), ('exile', 'battlefield'))
        self.assertTrue(self.act(self.a, 'undo')['success'])
        self.assertEqual(self.fresh(one).zone, 'battlefield')
        self.assertEqual(self.resolving()[str(one.id)]['to'], 'exile')

    def test_embaralhar_na_biblioteca_nao_se_desfaz(self):
        obj = self.cast(self.a, 'Beacon', "Shuffle Beacon into its owner's library.", 'Sorcery')
        self.assertEqual(self.act(self.a, 'resolve_spell', {'object_id': str(obj.id)})['resolved']['to'], 'library')
        self.assertEqual(self.fresh(obj).zone, 'library')
        self.assertFalse(self.act(self.a, 'undo')['success'])

    def test_copia_some_e_virada_para_baixo_nao_se_revela(self):
        token = GameObject.objects.create(game=self.game, card=card('Raio', 'Instant'), owner=self.a, controller=self.a,
                                          zone='battlefield', is_token=True, token_name='Raio')
        self.assertEqual(self.resolving()[str(token.id)]['to'], 'gone')
        self.assertEqual(self.act(self.a, 'resolve_spell', {'object_id': str(token.id)})['resolved']['to'], 'gone')
        self.assertFalse(GameObject.objects.filter(id=token.id).exists())
        hidden = GameObject.objects.create(game=self.game, card=card('Raio', 'Instant'), owner=self.a, controller=self.a, zone='hand')
        self.act(self.a, 'move_card', {'object_id': str(hidden.id), 'zone': 'battlefield', 'face_down': True})
        self.assertEqual(self.resolving(), {})
        self.assertNotIn(str(hidden.id), (Game.objects.get(id=self.game.id).table_state or {}).get('magias') or {})
        self.assertFalse(self.act(self.a, 'resolve_spell', {'object_id': str(hidden.id)})['success'])

    def test_permanente_nao_e_marcada_e_aventura_tem_o_exilio(self):
        bear = self.cast(self.a, 'Urso', type_line='Creature')
        giant = self.cast(self.a, 'Giant // Stomp', type_line='Creature \u2014 Giant // Instant \u2014 Adventure', layout='adventure',
                          back_face_name='Stomp', back_face_type_line='Instant \u2014 Adventure')
        self.assertEqual(self.resolving(), {})
        self.assertFalse(self.act(self.a, 'resolve_spell', {'object_id': str(bear.id)})['success'])
        self.assertEqual(self.act(self.a, 'resolve_spell', {'object_id': str(giant.id)})['resolved'],
                         {'id': str(giant.id), 'name': 'Stomp', 'to': 'exile', 'seat': self.a.seat_position})
        self.assertEqual(self.fresh(giant).zone, 'exile')

    def test_auto_pay_deixa_a_magica_esperando(self):
        self.turn_on()
        for name in ('Forest', 'Forest', 'Forest'):
            self.permanent(self.a, name)
        obj = self.in_hand(self.a, 'Cultivate', '{2}{G}')
        self.pay(self.a, obj)
        self.assertEqual(self.resolving()[str(obj.id)]['to'], 'graveyard')

    def turn_on(self):
        from accounts.models import PlayerProfile
        PlayerProfile.objects.filter(id=self.a.player_id).update(assist={'autopay': True})

    def test_o_registro_guarda_a_mudanca_de_zona_e_o_replay_entende(self):
        obj = self.cast(self.a)
        self.act(self.a, 'resolve_spell', {'object_id': str(obj.id)})
        row = GameAction.objects.filter(game=self.game, action_type='zone_change').order_by('-timestamp').first()
        self.assertEqual((row.data['card'], row.data['from'], row.data['to']), ('Raio', 'battlefield', 'graveyard'))
        self.assertEqual(replay_steps._acts({'type': 'zone_change', 'data': row.data, 'text': row.display_text}), ('resolve_spell',))


class SoloResolveTests(BotTableBase):
    def test_magica_do_bot_nao_pede_resolver(self):
        GameObject.objects.create(game=self.game, card=card('Raio', 'Instant'), owner=self.bot, controller=self.bot, zone='battlefield')
        mine = GameObject.objects.create(game=self.game, card=card('Raio', 'Instant'), owner=self.me, controller=self.me, zone='battlefield')
        state = consumers.GameConsumer.__dict__['get_game_state'].func(self.consumer(self.me)) if hasattr(self, 'consumer') else None
        if state is None:
            self.skipTest('base sem consumer')
        self.assertEqual(list(state['resolving']), [str(mine.id)])
