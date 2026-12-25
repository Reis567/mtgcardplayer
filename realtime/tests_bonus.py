"""BONUS: anexos (auras e equipamentos) e poder/resistencia de agora, na partida gravada."""
from game.models import GameObject

from .tests_autopay import AutopayBase, card


class BonusBase(AutopayBase):
    def put(self, gp, name, type_line, text='', power=None, toughness=None, zone='battlefield', **extra):
        row = consumers_row(type_line)
        return GameObject.objects.create(
            game=self.game, card=card(name, type_line, text=text, power=power, toughness=toughness, **extra),
            owner=gp, controller=gp, zone=zone, battlefield_row=row)

    def attach(self, gp, child, host, **extra):
        return self.act(gp, 'attach', {'object_id': str(child.id), 'target_id': str(host.id) if host else None, **extra})

    def links(self):
        return self.fresh().table_state.get('attach') or {}

    def fresh(self):
        return type(self.game).objects.get(id=self.game.id)

    def row(self, obj):
        return GameObject.objects.get(id=obj.id).battlefield_row


def consumers_row(type_line):
    low = type_line.lower()
    return 'creatures' if 'creature' in low else 'lands' if 'land' in low else 'enchantments'


class AttachTests(BonusBase):
    def setUp(self):
        super().setUp()
        self.bear = self.put(self.a, 'Urso', 'Creature — Bear', power='2', toughness='2')
        self.aura = self.put(self.a, 'Aura', 'Enchantment — Aura', 'Enchant creature\nEnchanted creature gets +1/+1.')

    def test_anexo_acompanha_a_fileira_de_quem_o_recebe(self):
        self.assertTrue(self.attach(self.a, self.aura, self.bear, tuck=True)['success'])
        self.assertEqual(self.row(self.aura), 'creatures')
        self.assertTrue(self.attach(self.a, self.aura, None)['success'])
        self.assertEqual(self.row(self.aura), 'enchantments')
        self.assertEqual(self.links(), {})

    def test_sem_tuck_ou_na_carta_do_outro_a_fileira_fica(self):
        other = self.put(self.b, 'Gigante', 'Creature — Giant', power='3', toughness='3')
        self.attach(self.a, self.aura, self.bear)
        self.assertEqual(self.row(self.aura), 'enchantments')
        self.attach(self.a, self.aura, other, tuck=True)
        self.assertEqual(self.row(self.aura), 'enchantments')
        self.assertEqual(self.links(), {str(self.aura.id): str(other.id)})

    def test_hospedeiro_que_sai_solta_os_anexos_na_hora(self):
        for zone in ('hand', 'graveyard', 'exile'):
            self.attach(self.a, self.aura, self.bear, tuck=True)
            self.assertTrue(self.act(self.a, 'move_card', {'object_id': str(self.bear.id), 'zone': zone})['success'])
            self.assertEqual(self.links(), {}, zone)
            self.assertEqual(self.row(self.aura), 'enchantments')
            self.act(self.a, 'move_card', {'object_id': str(self.bear.id), 'zone': 'battlefield'})
            self.assertEqual(self.links(), {})

    def test_ficha_destruida_e_anexo_que_sai(self):
        token = GameObject.objects.create(game=self.game, owner=self.a, controller=self.a, zone='battlefield', is_token=True,
                                          token_name='Soldado', token_type='Creature Token', battlefield_row='creatures')
        self.attach(self.a, self.aura, token, tuck=True)
        self.act(self.a, 'move_card', {'object_id': str(token.id), 'zone': 'graveyard'})
        self.assertEqual((self.links(), self.row(self.aura)), ({}, 'enchantments'))
        self.attach(self.a, self.aura, self.bear)
        self.act(self.a, 'move_card', {'object_id': str(self.aura.id), 'zone': 'graveyard'})
        self.assertEqual(self.links(), {})

    def test_desfazer_devolve_o_vinculo(self):
        self.attach(self.a, self.aura, self.bear, tuck=True)
        self.act(self.a, 'move_card', {'object_id': str(self.bear.id), 'zone': 'graveyard'})
        self.assertTrue(self.act(self.a, 'undo', {})['success'])
        self.assertEqual(self.links(), {str(self.aura.id): str(self.bear.id)})
        self.assertEqual(self.row(self.aura), 'creatures')


class SizeTests(BonusBase):
    """O numero que vai para a tela (estado da partida) e o mesmo da conta do combate."""

    def setUp(self):
        super().setUp()
        self.bear = self.put(self.a, 'Urso', 'Creature — Bear', power='2', toughness='2')

    def pt(self, obj, gp=None):
        return self.state(gp or self.a)['pt'].get(str(obj.id))

    def size(self, obj):
        now = self.pt(obj)
        return now and (now['p'], now['t'])

    def armor(self):
        armor = self.put(self.a, 'Ethereal Armor', 'Enchantment — Aura',
                         'Enchant creature\nEnchanted creature gets +1/+1 for each enchantment you control and has first strike.')
        self.attach(self.a, armor, self.bear)
        return armor

    def test_carta_sem_bonus_nao_leva_numero(self):
        self.assertIsNone(self.pt(self.bear))

    def test_todos_os_jogadores_recebem_o_mesmo_numero(self):
        self.armor()
        for n in range(4):
            self.put(self.a, 'Encantamento %d' % n, 'Enchantment')
        self.assertEqual(self.size(self.bear), (7, 7))
        self.assertEqual(self.pt(self.bear, self.b), self.pt(self.bear))

    def test_mesmo_numero_na_conta_do_combate(self):
        from engine.bot.view import read_table
        self.armor()
        self.put(self.a, 'Hino', 'Enchantment', 'Creatures you control get +1/+1.')
        self.act(self.a, 'add_counter', {'object_id': str(self.bear.id), 'counter_type': '+1/+1'})
        unit = read_table(self.fresh()).perm(str(self.bear.id)).unit()
        self.assertEqual((unit.power, unit.toughness), self.size(self.bear))
        self.assertEqual(self.size(self.bear), (6, 6))

    def test_ajuste_a_mao_soma_com_o_que_vier_e_se_desfaz(self):
        from engine.bot.view import read_table
        self.put(self.a, 'Ventos', 'Enchantment', 'Creatures you control get +1/+1 for each creature that died this turn.')
        self.assertEqual(self.pt(self.bear)['un'][0][0], 'Ventos')
        key = {'object_id': str(self.bear.id)}
        self.assertTrue(self.act(self.a, 'pt_adjust', {**key, 'power': 3, 'toughness': 3})['success'])
        now = self.pt(self.bear)
        self.assertEqual((now['p'], now['t'], now.get('un'), now['adj']), (3, 3, None, True))
        unit = read_table(self.fresh()).perm(str(self.bear.id)).unit()
        self.assertEqual((unit.power, unit.toughness), (3, 3))
        self.armor()
        self.assertEqual(self.size(self.bear), (5, 5))
        self.assertTrue(self.act(self.a, 'pt_adjust', {**key, 'clear': True})['success'])
        self.assertEqual(self.size(self.bear), (4, 4))

    def test_ajuste_so_neste_turno_e_validacao(self):
        key = {'object_id': str(self.bear.id)}
        self.assertFalse(self.act(self.b, 'pt_adjust', {**key, 'power': 9, 'toughness': 9})['success'])
        self.assertFalse(self.act(self.a, 'pt_adjust', {**key, 'power': 'x', 'toughness': 9})['success'])
        self.assertFalse(self.act(self.a, 'pt_adjust', {'object_id': 'nada', 'power': 1, 'toughness': 1})['success'])
        self.act(self.a, 'pt_adjust', {**key, 'power': 5, 'toughness': 4, 'turn': True})
        self.assertEqual(self.size(self.bear), (5, 4))
        type(self.game).objects.filter(id=self.game.id).update(turn_number=self.fresh().turn_number + 1)
        self.assertIsNone(self.pt(self.bear))

    def test_desfazer_o_ajuste(self):
        self.act(self.a, 'pt_adjust', {'object_id': str(self.bear.id), 'power': 5, 'toughness': 5})
        self.assertTrue(self.act(self.a, 'undo', {})['success'])
        self.assertIsNone(self.pt(self.bear))

    def test_ajuste_some_quando_a_carta_sai(self):
        self.act(self.a, 'pt_adjust', {'object_id': str(self.bear.id), 'power': 5, 'toughness': 5})
        self.act(self.a, 'move_card', {'object_id': str(self.bear.id), 'zone': 'graveyard'})
        self.act(self.a, 'move_card', {'object_id': str(self.bear.id), 'zone': 'battlefield'})
        self.assertEqual(self.fresh().table_state.get('pt_manual'), {})
        self.assertIsNone(self.pt(self.bear))

    def test_tipo_escolhido(self):
        banner = self.put(self.a, 'Estandarte', 'Artifact',
                          'As this artifact enters, choose a creature type.\nCreatures you control of the chosen type get +1/+1.')
        self.assertEqual((self.pt(banner)['ask'], self.pt(banner)['pick']), ('type', ''))
        self.assertTrue(self.pt(self.bear)['un'])
        self.assertFalse(self.act(self.a, 'pt_choice', {'object_id': str(banner.id), 'value': '123'})['success'])
        self.assertTrue(self.act(self.a, 'pt_choice', {'object_id': str(banner.id), 'value': 'bear'})['success'])
        self.assertEqual((self.size(self.bear), self.pt(banner)['pick']), ((3, 3), 'Bear'))

    def test_o_numero_nao_custa_consulta_nenhuma(self):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext
        from realtime import consumers

        def queries():
            self.state(self.a)
            with CaptureQueriesContext(connection, ) as seen:
                self.state(self.a)
            return len(seen)
        for n in range(20):
            self.put(self.a, 'Criatura %d' % n, 'Creature — Elf', power='1', toughness='1')
        base = queries()
        kept, consumers.bonus_state = consumers.bonus_state, lambda *args: {}
        try:
            self.assertEqual(queries(), base)
        finally:
            consumers.bonus_state = kept
        self.armor()
        self.put(self.a, 'Hino', 'Enchantment', 'Creatures you control get +1/+1.')
        self.assertLessEqual(queries(), base)

    def test_dano_letal_do_assistente_usa_a_resistencia_de_agora(self):
        from realtime.consumers import bonus_deaths
        assist = {'assist_eot': {'x': {'dmg': 3, 'dead': True}, 'y': {'dmg': 3}, 'z': {'dmg': 3}}}
        bonus_deaths(assist, {'x': {'p': 5, 't': 5}, 'y': {'p': 1, 't': 3}, 'z': {'p': 1, 't': 1, 'un': [['a', 'b']]}})
        self.assertEqual(assist['assist_eot'], {'x': {'dmg': 3}, 'y': {'dmg': 3, 'dead': True}, 'z': {'dmg': 3}})
