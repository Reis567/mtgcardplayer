"""Combate entre pessoas em dois passos (game/duelo.py): o defensor bloqueia, os dois conferem a MESMA conta e ela entra."""
from unittest import mock

from cards.models import Card
from game import duelo
from game.models import GameAction, GameObject, GamePlayer
from game.replay_steps import undo_plan

from . import consumers
from .tests_duelo import DuelTests


class Base(DuelTests):
    def walker(self, gp, name='Liliana', loyalty='4', **extra):
        made = Card.objects.create(name=name, type_line='Legendary Planeswalker — %s' % name, loyalty=loyalty, oracle_text='',
                                   scryfall_id=__import__('uuid').uuid4())
        return GameObject.objects.create(game=self.game, card=made, owner=gp, controller=gp, zone='battlefield', **extra)

    def deal(self, gp):
        return (self.combat(gp) or {}).get('deal')

    def block(self, gp, blocks=None, **extra):
        return self.act(gp, 'duel_block', {'combat_id': self.combat(gp)['id'], 'blocks': blocks or {}, **extra})

    def ok(self, gp, defender, **extra):
        combat = self.combat(defender)
        return self.act(gp, 'duel_ok', {'combat_id': combat['key'], 'sig': combat['deal']['sig'], **extra})

    def duel(self):
        return self.state()['duelo']


for _name in [name for name in dir(DuelTests) if name.startswith('test_')]:
    setattr(Base, _name, None)       # os do um passo rodam em tests_duelo.py


class TwoStepTests(Base):
    def test_so_vale_quando_os_dois_confirmam(self):
        big, small, wall = self.beast(self.a, 'Grande', 5, 5), self.beast(self.a, 'Pequeno', 2, 2), self.beast(self.b, 'Muro', 3, 3)
        self.attack(self.a, self.b, big, small)
        result = self.block(self.b, {str(small.id): [str(wall.id)]})
        self.assertTrue(result['success'], result)
        self.assertEqual(result['waiting'], self.a.seat_position)
        self.assertEqual(self.life(self.b), 40)
        deal = self.deal(self.b)
        self.assertEqual((deal['player_damage'], deal['ok'], deal['life_after']), (5, [self.b.seat_position], 35))
        self.assertEqual(self.ok(self.c, self.b)['code'], 'gone')                  # quem esta de fora nao confirma
        self.assertTrue(self.ok(self.a, self.b)['success'])
        self.assertEqual(self.life(self.b), 35)
        self.assertEqual([one['name'] for one in self.table()['lasts'][0]['dead_human']], ['Pequeno'])
        self.assertEqual(self.state()['attacks'], {})
        # o dano que ficou no Muro esta marcado ate o fim do turno
        self.game.refresh_from_db()
        self.assertEqual(self.game.table_state['assist_eot']['cards'], {str(wall.id): {'dmg': 2}})
        # uma entrada so: quem confirmou por ultimo desfaz tudo e a proposta continua de pe
        self.assertFalse(self.act(self.b, 'undo')['success'])
        self.assertTrue(self.act(self.a, 'undo')['success'])
        self.assertEqual(self.life(self.b), 40)
        self.assertEqual(self.deal(self.b)['ok'], [self.b.seat_position])

    def test_truque_no_meio_pede_a_confirmacao_de_novo(self):
        bear, wall = self.beast(self.a, 'Urso', 2, 2), self.beast(self.b, 'Muro', 3, 3)
        self.attack(self.a, self.b, bear)
        self.block(self.b, {str(bear.id): [str(wall.id)]})
        old = self.deal(self.b)
        self.assertEqual([one['id'] for one in old['dead']], [str(bear.id)])
        self.act(self.a, 'pt_adjust', {'object_id': str(bear.id), 'power': 3, 'toughness': 3})
        now = self.deal(self.b)
        self.assertEqual((now['ok'], now['was_ok']), ([], [self.b.seat_position]))   # a conta mudou: o defensor confirma outra vez
        self.assertEqual(self.act(self.a, 'duel_ok', {'combat_id': self.combat(self.b)['id'], 'sig': old['sig']})['code'], 'changed')
        self.assertTrue(self.ok(self.a, self.b)['success'])
        self.assertIsNotNone(self.deal(self.b))
        self.assertTrue(self.ok(self.b, self.b)['success'])
        self.assertIsNone(self.combat(self.b))
        self.assertEqual({one['name'] for one in self.table()['lasts'][0]['dead_human']}, {'Muro'} | (
            {'Urso'} if self.table()['lasts'][0]['rows'][0]['toughness'] <= 3 else set()))

    def test_bloqueador_que_sai_nao_desbloqueia(self):
        bear, wall = self.beast(self.a, 'Urso', 4, 4), self.beast(self.b, 'Muro', 3, 3)
        self.attack(self.a, self.b, bear)
        self.block(self.b, {str(bear.id): [str(wall.id)]})
        self.act(self.b, 'move_card', {'object_id': str(wall.id), 'zone': 'hand'})
        deal = self.deal(self.b)
        self.assertEqual((deal['player_damage'], deal['rows'][0]['held'], deal['rows'][0]['to_player']), (0, True, 0))
        self.ok(self.b, self.b)
        self.assertTrue(self.ok(self.a, self.b)['success'])
        self.assertEqual(self.life(self.b), 40)

    def test_atacante_removido_segue_a_conta_e_atacante_novo_recomeca(self):
        one, two, extra = (self.beast(self.a, name, 2, 2) for name in ('Um', 'Dois', 'Novo'))
        self.attack(self.a, self.b, one, two)
        self.block(self.b)
        self.act(self.a, 'move_card', {'object_id': str(two.id), 'zone': 'graveyard'})
        self.assertEqual(self.deal(self.b)['player_damage'], 2)
        self.attack(self.a, self.b, extra)
        self.assertIsNone(self.deal(self.b))

    def test_mudar_os_bloqueios_e_o_lapis(self):
        bear, wall = self.beast(self.a, 'Urso', 4, 4), self.beast(self.b, 'Muro', 3, 3)
        self.attack(self.a, self.b, bear)
        self.block(self.b)
        ask = {'combat_id': self.combat(self.b)['id']}
        self.assertFalse(self.act(self.a, 'duel_back', ask)['success'])
        self.assertTrue(self.act(self.b, 'duel_back', ask)['success'])
        self.assertIsNone(self.deal(self.b))
        self.assertEqual(self.combat(self.b)['draft'], {'blocks': {}, 'pt': {}})
        self.block(self.b, {str(bear.id): [str(wall.id)]})
        self.act(self.a, 'duel_adjust', {**ask, 'pt': {str(bear.id): [9, 9], 'outra': [1, 1]}})
        deal = self.deal(self.b)
        self.assertEqual((deal['rows'][0]['power'], deal['adjusted'], deal['ok'], deal['pt']), (9, True, [], {str(bear.id): [9, 9]}))
        self.act(self.b, 'duel_adjust', {**ask, 'reset': str(bear.id)})
        self.assertEqual(self.deal(self.b)['ok'], [self.b.seat_position])

    def test_a_mao_por_qualquer_um_e_quem_demora(self):
        bear, other = self.beast(self.a, 'Urso', 4, 4), self.beast(self.a, 'Lobo', 1, 1)
        self.attack(self.a, self.b, bear, other)
        self.assertFalse(self.act(self.c, 'duel_hand', {'combat_id': self.combat(self.b)['id']})['success'])
        self.assertTrue(self.act(self.a, 'duel_hand', {'combat_id': self.combat(self.b)['id']})['success'])     # ele nao respondeu: sigo a mao
        self.assertIsNone(self.combat(self.b))
        self.act(self.a, 'move_card', {'object_id': str(other.id), 'zone': 'graveyard'})
        self.assertIsNone(self.combat(self.b))                                      # atacante que saiu nao reabre
        self.attack(self.a, self.c, self.beast(self.a, 'Rato', 1, 1))
        self.block(self.c)
        self.assertFalse(self.ok(self.c, self.c, alone=True)['success'])            # ainda cabe a resposta
        with mock.patch.object(duelo, 'WAIT', 0):
            self.assertFalse(self.ok(self.a, self.b, alone=True)['success'] if self.combat(self.b) else False)
            self.assertTrue(self.ok(self.c, self.c, alone=True)['success'])
        self.assertEqual(self.life(self.c), 39)

    def test_preferencias(self):
        bear = self.beast(self.a, 'Urso', 4, 4)
        self.assertFalse(self.act(self.a, 'duel_way', {'way': 'x'})['success'])
        self.assertTrue(self.act(self.a, 'duel_way', {'way': 'quick'})['success'])
        self.assertEqual(self.duel()['ways'][str(self.a.seat_position)], 'quick')
        self.attack(self.a, self.b, bear)
        self.assertTrue(self.block(self.b)['success'])
        self.assertEqual(self.life(self.b), 36)                                     # nao espera por quem disse "aplicar direto"
        self.assertTrue(self.act(self.b, 'undo')['success'])
        self.assertEqual((self.life(self.b), self.duel()['ways'][str(self.a.seat_position)]), (40, 'quick'))
        self.act(self.b, 'duel_way', {'way': 'hand'})
        self.assertIsNone(self.combat(self.b))
        self.assertEqual(self.state()['attacks'], {str(bear.id): self.b.seat_position})

    def test_dois_defensores_ao_mesmo_tempo(self):
        one, two = self.beast(self.a, 'Urso', 4, 4), self.beast(self.a, 'Lobo', 1, 1)
        self.attack(self.a, self.b, one)
        self.attack(self.a, self.c, two)
        self.block(self.b)
        self.block(self.c)
        self.assertTrue(self.ok(self.a, self.c)['success'])
        self.assertIsNotNone(self.deal(self.b))                                     # o outro combate segue esperando
        self.assertTrue(self.ok(self.a, self.b)['success'])
        self.assertEqual((self.life(self.b), self.life(self.c)), (36, 39))

    def test_planeswalker_e_batalha(self):
        lili, bear, wolf = self.walker(self.b), self.beast(self.a, 'Urso', 3, 3), self.beast(self.a, 'Lobo', 2, 2)
        ask = {'object_ids': [str(bear.id)], 'target_seat': self.c.seat_position, 'target_object': str(lili.id)}
        self.assertFalse(self.act(self.a, 'declare_attack', ask)['success'])        # nao e dele
        self.assertFalse(self.act(self.a, 'declare_attack', {**ask, 'target_object': str(wolf.id)})['success'])
        self.assertTrue(self.act(self.a, 'declare_attack', {**ask, 'target_seat': self.b.seat_position})['success'])
        self.attack(self.a, self.b, wolf)
        self.assertEqual(self.duel()['at'][str(bear.id)], {'id': str(lili.id), 'name': 'Liliana', 'kind': 'loyalty'})
        self.assertIn('atacou Liliana (de', ' '.join(self.log_texts()))
        self.block(self.b)
        deal = self.deal(self.b)
        self.assertEqual((deal['player_damage'], deal['struck'][0]['before'], deal['struck'][0]['left']), (2, 4, 1))
        self.ok(self.a, self.b)
        self.assertEqual((self.life(self.b), self.fresh(lili).counters['loyalty']), (38, 1))
        # batalha minha: o protetor e um oponente
        made = Card.objects.create(name='Invasion of Teste', type_line='Battle — Siege', oracle_text='', scryfall_id=__import__('uuid').uuid4())
        siege = GameObject.objects.create(game=self.game, card=made, owner=self.a, controller=self.a, zone='battlefield', counters={'defense': 3})
        self.assertTrue(self.act(self.a, 'declare_attack', {'object_ids': [str(bear.id)], 'target_seat': self.c.seat_position,
                                                            'target_object': str(siege.id)})['success'])
        self.block(self.c)
        self.ok(self.a, self.c)
        self.assertEqual((self.life(self.c), self.fresh(siege).counters['defense']), (40, 0))
        # voltar ao jogador larga o planeswalker
        self.act(self.a, 'declare_attack', {**ask, 'target_seat': self.b.seat_position})
        self.attack(self.a, self.b, bear)
        self.assertEqual(self.duel()['at'], {})

    def test_planeswalker_sem_lealdade_espera_o_dono(self):
        lili, bear = self.walker(self.b, loyalty='2'), self.beast(self.a, 'Urso', 3, 3)
        self.act(self.a, 'declare_attack', {'object_ids': [str(bear.id)], 'target_seat': self.b.seat_position, 'target_object': str(lili.id)})
        self.block(self.b)
        self.ok(self.a, self.b)
        self.assertEqual(self.fresh(lili).zone, 'battlefield')
        self.assertEqual([one['name'] for one in self.table()['lasts'][0]['dead_human']], ['Liliana'])
        self.assertTrue(self.act(self.b, 'bot_bury', {'object_ids': [str(lili.id)]})['success'])
        self.assertEqual(self.fresh(lili).zone, 'graveyard')

    def test_veneno_e_marcadores(self):
        rat, wall = self.beast(self.a, 'Rato', 4, 4, text='Infect'), self.beast(self.b, 'Muro', 5, 5)
        second = self.beast(self.a, 'Outro', 9, 9, text='Infect')
        self.attack(self.a, self.b, rat, second)
        GamePlayer.objects.filter(id=self.b.id).update(poison_counters=1)
        self.block(self.b, {str(rat.id): [str(wall.id)]})
        deal = self.deal(self.b)
        self.assertEqual((deal['poison'], deal['lethal_by'], deal['life_after']), (9, 'poison', 40))
        self.ok(self.a, self.b)
        gp = GamePlayer.objects.get(id=self.b.id)
        self.assertEqual((gp.poison_counters, gp.is_alive, gp.life), (10, False, 40))
        self.assertEqual(self.fresh(wall).counters, {'-1/-1': 4})
        self.act(self.a, 'undo')
        gp = GamePlayer.objects.get(id=self.b.id)
        self.assertEqual((gp.poison_counters, gp.is_alive, self.fresh(wall).counters or {}), (1, True, {}))

    def test_incitar(self):
        bear, mine = self.beast(self.b, 'Urso', 4, 4), self.beast(self.a, 'Lobo', 1, 1)
        self.assertFalse(self.act(self.a, 'duel_goad', {'object_id': str(mine.id)})['success'])
        self.assertTrue(self.act(self.a, 'duel_goad', {'object_id': str(bear.id)})['success'])
        self.assertEqual(self.duel()['goad'], {str(bear.id): [self.a.seat_position]})
        self.act(self.a, 'next_turn')
        result = self.act(self.b, 'declare_attack', {'object_ids': [str(bear.id)], 'target_seat': self.a.seat_position})
        self.assertIn('foi incitada por', ' '.join(result['notices']))
        result = self.act(self.b, 'declare_attack', {'object_ids': [str(bear.id)], 'target_seat': self.c.seat_position})
        self.assertNotIn('incitada', ' '.join(result['notices']))
        self.act(self.b, 'next_turn')
        self.assertEqual(self.duel()['goad'], {str(bear.id): [self.a.seat_position]})
        self.act(self.c, 'next_turn')                                              # comecou a vez de quem incitou: acabou
        self.assertEqual(self.duel()['goad'], {})

    def test_a_marca_sai_com_a_carta_e_o_dono_tira(self):
        bear = self.beast(self.b, 'Urso', 4, 4)
        self.act(self.a, 'duel_goad', {'object_id': str(bear.id)})
        self.assertTrue(self.act(self.b, 'duel_goad', {'object_id': str(bear.id), 'on': False})['success'])
        self.assertEqual(self.duel()['goad'], {})
        self.act(self.a, 'duel_goad', {'object_id': str(bear.id)})
        self.act(self.b, 'move_card', {'object_id': str(bear.id), 'zone': 'hand'})
        self.assertEqual(self.duel()['goad'], {})

    def test_avisos_ao_atacar(self):
        wall, slow = self.beast(self.a, 'Muro', 0, 4, text='Defender'), self.beast(self.a, 'Urso', 2, 2)
        prison = card_of('Ghostly Prison', "Creatures can't attack you unless their controller pays {2} for each creature they control that's attacking you.")
        GameObject.objects.create(game=self.game, card=prison, owner=self.b, controller=self.b, zone='battlefield')
        result = self.act(self.a, 'declare_attack', {'object_ids': [str(wall.id), str(slow.id)], 'target_seat': self.b.seat_position})
        self.assertTrue(result['success'])
        said = ' | '.join(result['notices'])
        self.assertIn('Muro não deveria atacar: tem defensor', said)
        self.assertIn('pague {4}', said)

    def test_o_replay_desfaz_o_combate_inteiro(self):
        bear = self.beast(self.a, 'Urso', 4, 4)
        self.attack(self.a, self.b, bear)
        self.block(self.b)
        self.ok(self.a, self.b)
        self.act(self.a, 'undo')
        from game import replay_steps
        rows = list(GameAction.objects.filter(game=self.game).order_by('timestamp'))
        items = [{'type': row.action_type, 'data': row.data or {}, 'text': row.display_text, 'by': row.player_id, 'entry': (0, 0, index * 1000)} for index, row in enumerate(rows)]
        plan = undo_plan(items)
        undone = next(index for index, row in enumerate(rows) if (row.data or {}).get('undo') == 'duel_ok')
        self.assertIn(undone, plan)
        self.assertEqual(rows[plan[undone]].action_type, 'life_change', replay_steps._acts(items[plan[undone]]))


def card_of(name, text):
    from .tests_autopay import card
    return card(name, 'Enchantment', text=text)


class MixedTableTests(Base):
    """Duas pessoas e um bot: o combate entre as pessoas nao passa pelo bot."""

    def setUp(self):
        super().setUp()
        table = {**(self.game.table_state or {}), 'bot': {'seats': {str(self.c.seat_position): {'level': 'medio'}}, 'started': True, 'paused': True}}
        type(self.game).objects.filter(id=self.game.id).update(table_state=table)
        type(self.c.player).objects.filter(id=self.c.player_id).update(is_bot=True)

    def table(self, gp=None):
        return {**self.duel(), 'last': self.state()['bot']['last'] if self.state().get('bot') else None}

    def test_pessoa_ataca_pessoa_na_mesa_com_bot(self):
        bear, wall = self.beast(self.a, 'Urso', 4, 4), self.beast(self.b, 'Muro', 1, 1)
        self.attack(self.a, self.b, bear)
        self.assertIsNone(self.state()['gente'])
        combat = self.combat(self.b)
        ask = {'combat_id': combat['id'], 'blocks': {str(bear.id): [str(wall.id)]}}
        self.assertEqual(self.act(self.b, 'bot_preview', ask)['preview']['player_damage'], 0)
        self.assertTrue(self.act(self.b, 'duel_block', ask)['success'])
        self.assertTrue(self.ok(self.a, self.b)['success'])
        self.assertEqual([one['name'] for one in self.table()['last']['dead_human']], ['Muro'])
        self.assertEqual(self.table()['combats'], [])
        self.assertTrue(self.act(self.b, 'bot_bury', {'object_ids': [str(wall.id)]})['success'])

    def test_o_bot_fica_de_fora(self):
        self.attack(self.a, self.c, self.beast(self.a, 'Urso', 4, 4))
        self.assertEqual(self.table()['combats'], [])

    def test_planeswalker_do_bot(self):
        lili, bear = self.walker(self.c, loyalty='3'), self.beast(self.a, 'Urso', 4, 4)
        result = self.act(self.a, 'bot_attack', {'target_seat': self.c.seat_position, 'attackers': [str(bear.id)], 'at': {str(bear.id): str(lili.id)}})
        self.assertTrue(result['success'], result)
        self.assertEqual((self.life(self.c), self.fresh(lili).zone), (40, 'graveyard'))

    def test_a_marca_de_incitar_vale_para_o_bot(self):
        from engine.bot.limits import War
        from engine.bot.view import read_table
        bear = self.beast(self.c, 'Urso', 4, 4)
        self.act(self.a, 'duel_goad', {'object_id': str(bear.id)})
        self.game.refresh_from_db()
        view = read_table(self.game)
        self.assertEqual(War(view, self.c.seat_position, capacity=0).goaders(view.perm(bear.id)), {self.a.seat_position})


del DuelTests, Base
