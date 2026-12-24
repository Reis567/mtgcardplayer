"""AUTOPAY + REPLAY: o pagamento do Auto-Pay e o desfazer que sobrevive ao reinicio do servico.

As duas frentes nasceram separadas; aqui fica o que so existe com as duas juntas.
"""
from django.test import TransactionTestCase

from game.models import GameObject, GameUndoEntry

from . import consumers, undo_store
from .tests_autopay import AutopayBase


class AutopayDepoisDoReinicioTests(AutopayBase):
    def restart(self):
        """O que sobra depois de o servico reiniciar: so o que esta no banco."""
        undo_store.forget_memory(consumers._undo)
        consumers._autopay_keys.clear()

    def test_pagamento_feito_servico_reiniciado_um_desfazer_devolve_tudo(self):
        tomb = self.permanent(self.a, 'Ancient Tomb')
        city = self.permanent(self.a, 'City of Brass')
        commander = GameObject.objects.get(game=self.game, owner=self.a, is_commander=True)
        self.assertTrue(self.act(self.a, 'mana_pool', {'mana': 'U', 'delta': 1})['success'])
        undo_store.forget_memory(consumers._undo)
        GameUndoEntry.objects.filter(game=self.game).delete()
        before = self.snapshot()

        preview = self.preview(self.a, commander)        # {2}{U}{R}: U da reserva, R da City, {C}{C} da Tomb
        self.assertTrue(self.confirm(self.a, commander, preview)['success'])
        self.assertEqual((self.life(), self.pool()), (37, {}))
        self.assertEqual(GameUndoEntry.objects.filter(game=self.game).count(), 1)     # UMA entrada gravada

        self.restart()
        self.assertTrue(self.act(self.a, 'undo')['success'])
        self.assertEqual(self.snapshot(), before)
        self.assertEqual((self.life(), self.pool()), (40, {'U': 1}))
        self.assertFalse(self.fresh(tomb).is_tapped)
        self.assertFalse(self.fresh(city).is_tapped)
        commander = self.fresh(commander)
        self.assertEqual((commander.zone, commander.commander_cast_count), ('command', 0))
        self.assertEqual(GameUndoEntry.objects.filter(game=self.game).count(), 0)

    def test_confirmacao_reenviada_depois_do_reinicio_nao_paga_duas_vezes(self):
        self.permanent(self.a, 'Island')
        self.permanent(self.a, 'Island')
        spell = self.in_hand(self.a, 'Opt', '{U}')
        preview = self.preview(self.a, spell)
        key = self.new_key()
        self.assertTrue(self.confirm(self.a, spell, preview, key=key)['success'])
        tapped = GameObject.objects.filter(game=self.game, zone='battlefield', is_tapped=True).count()
        self.assertEqual(tapped, 1)

        self.restart()                                    # a memoria das chaves se foi
        again = self.confirm(self.a, spell, preview, key=key)
        self.assertFalse(again.get('success') and not again.get('duplicate'), again)
        self.assertEqual(GameObject.objects.filter(game=self.game, zone='battlefield', is_tapped=True).count(), tapped)

    def test_outro_jogador_nao_desfaz_o_pagamento_depois_do_reinicio(self):
        self.permanent(self.a, 'Island')
        spell = self.in_hand(self.a, 'Opt', '{U}')
        self.pay(self.a, spell)
        self.restart()
        self.assertFalse(self.act(self.b, 'undo')['success'])
        self.assertEqual(self.fresh(spell).zone != 'hand', True)
