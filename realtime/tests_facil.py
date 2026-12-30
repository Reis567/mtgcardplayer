"""FACIL: virar os terrenos que pagam um custo e a conta de terrenos baixados no turno."""
from engine import assist
from game.models import GameAction

from .tests_bonus import BonusBase


class PayTests(BonusBase):
    def lands(self, *names, gp=None):
        words = {'Forest': 'G', 'Island': 'U'}
        return [self.put(gp or self.a, name, 'Basic Land — %s' % name, text='({T}: Add {%s}.)' % words[name]) for name in names]

    def up(self, cards):
        return [obj.card.name for obj in cards if not type(obj).objects.get(id=obj.id).is_tapped]

    def test_vira_so_o_que_precisa(self):
        cards = self.lands('Forest', 'Forest', 'Forest', 'Island')
        result = self.act(self.a, 'mana_virar', {'n': 3})
        self.assertTrue(result['success'], result)
        self.assertEqual(len(self.up(cards)), 1)
        self.assertTrue(GameAction.objects.filter(display_text__contains='para pagar 3').exists())

    def test_respeita_a_cor_pedida(self):
        cards = self.lands('Forest', 'Forest', 'Island')
        self.assertTrue(self.act(self.a, 'mana_virar', {'n': 2, 'cores': 'U'})['success'])
        self.assertEqual(self.up(cards), ['Forest'])

    def test_nao_da_e_nada_muda(self):
        cards = self.lands('Forest', 'Forest')
        for ask in ({'n': 3}, {'n': 1, 'cores': 'U'}, {'n': 0}, {'n': 'x', 'cores': 7}, {}):
            self.assertFalse(self.act(self.a, 'mana_virar', ask)['success'], ask)
        self.assertEqual(len(self.up(cards)), 2)

    def test_so_os_meus(self):
        cards = self.lands('Forest', 'Forest', gp=self.b)
        self.assertFalse(self.act(self.a, 'mana_virar', {'n': 1})['success'])
        self.assertEqual(len(self.up(cards)), 2)

    def test_auto_pay_ja_vem_ligado_e_respeita_quem_desligou(self):
        self.assertTrue(assist.is_enabled({}, 'autopay'))
        self.assertFalse(assist.is_enabled({'autopay': False}, 'autopay'))
        self.assertFalse(assist.is_enabled({}, 'triggers'))

    def test_conta_o_terreno_baixado(self):
        from . import facil
        land = self.put(self.a, 'Forest', 'Basic Land — Forest', zone='hand')
        self.assertEqual(facil.state(self.fresh())['facil']['terrenos'], {})
        self.assertTrue(self.act(self.a, 'move_card', {'object_id': str(land.id), 'zone': 'battlefield'})['success'])
        self.assertEqual(facil.state(self.fresh())['facil']['terrenos'], {self.a.seat_position: 1})
