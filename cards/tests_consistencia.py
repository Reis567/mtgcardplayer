"""O montador garante a estrutura, nao so o uso (cards.deckbuild.Builder.balance, adrift e os pisos de cards.deckplan)."""
from types import SimpleNamespace

from django.test import SimpleTestCase

from . import deckbuild, deckplan
from . import synergy as S


def item(name, cmc, use, roles=(), gain=0.3, strength=0.5):
    record = [0] * 40
    record[S.R_ID], record[S.R_NAME], record[S.R_CMC], record[S.R_FLAGS] = hash(name), name, cmc, S.F_CREATURE
    record[S.R_TYPES], record[S.R_MENTIONS] = (), ()
    for role in roles:
        record[S.R_ROLES] |= deckplan.ROLE_BITS[role]
    return {'record': record, 'use': use, 'strength': strength, 'gain': gain, 'qty': 1, 'tag': ''}


class BalanceTests(SimpleTestCase):
    def builder(self, inside, outside, floors=None):
        plan = SimpleNamespace(index={'fit': {}}, source='usage', level=None, rank_of=lambda record, use: use,
                               roles_of=lambda record, tag='': [role for role in S.ROLE_ORDER if record[S.R_ROLES] & deckplan.ROLE_BITS[role]])
        made = deckbuild.Builder(plan)
        made.floors, made.ceilings, made.pool = floors or {}, {}, outside
        made.curve_caps, made.type_caps, made.spell_total = {}, {}, len(inside)
        made.candidates = lambda role='', local=True: iter([one for one in outside if one['record'][S.R_ID] not in made.picked
                                                            and one['record'][S.R_ID] not in made.barred and (not role or role in made.roles_of(one))])
        for one in inside:
            made.take(one, force=True)
        return made

    def test_tira_o_excesso_de_carta_cara(self):
        inside = [item('caro%d' % n, 7, 0.3 + n / 100) for n in range(12)] + [item('barato%d' % n, 2, 0.4) for n in range(20)]
        made = self.builder(inside, [item('novo%d' % n, 3, 0.2) for n in range(10)])
        made.balance()
        self.assertEqual((made.top_end(), len(made.items)), (deckplan.TOP_END_MAX, 32))
        self.assertIn(hash('caro11'), made.picked)            # sai a menos jogada, fica a mais jogada
        self.assertNotIn(hash('caro0'), made.picked)

    def test_nao_fura_o_piso_de_uma_funcao(self):
        inside = [item('compra%d' % n, 7, 0.3, ['draw']) for n in range(9)] + [item('barato%d' % n, 1, 0.4) for n in range(20)]
        made = self.builder(inside, [item('novo%d' % n, 2, 0.2) for n in range(9)], {'draw': 9})
        made.balance()
        self.assertEqual(made.roles['draw'], 9)

    def top(self, level):
        inside = [item('grande%d' % n, 7, 0.3) for n in range(2)] + [item('medio%d' % n, 3, 0.2 + n / 1000) for n in range(30)]
        made = self.builder(inside, [item('decide%d' % n, 6, 0.2) for n in range(10)] + [item('rara%d' % n, 8, 0.01) for n in range(5)])
        made.plan.fast_table = lambda: level >= 4
        made.ensure_top()
        return made

    def test_garante_cartas_que_decidem(self):
        made = self.top(3)
        self.assertEqual((made.top_end(), len(made.items)), (deckplan.TOP_END_MIN, 32))
        self.assertNotIn(hash('medio0'), made.picked)         # sai a menos jogada
        self.assertNotIn(hash('rara0'), made.picked)          # carta cara que ninguem joga nao entra

    def test_mesa_rapida_continua_enxuta(self):
        self.assertEqual(self.top(4).top_end(), 2)

    def test_garante_jogada_cedo(self):
        inside = [item('medio%d' % n, 4, 0.3) for n in range(30)]
        made = self.builder(inside, [item('cedo%d' % n, 2, 0.2) for n in range(30)])
        made.balance()
        self.assertEqual(sum(1 for one in made.items if one['record'][S.R_CMC] <= 2), deckplan.EARLY_MIN)

    def test_carta_solta(self):
        made = self.builder([], [])
        self.assertTrue(made.adrift(item('Blood Moon', 3, 0.3, gain=0.1, strength=0)))
        self.assertFalse(made.adrift(item('Impulso', 3, 0.3, ['draw'], gain=0, strength=0)))
        self.assertFalse(made.adrift(item('Do comandante', 3, 0.3, gain=0.4, strength=0)))
