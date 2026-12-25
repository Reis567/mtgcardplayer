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
