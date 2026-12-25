"""AUTOPAY: custos da carta que dependem da mesa, na partida gravada (rodada 4): redutores, Convoke,
Improvise, Delve, Flashback do cemiterio, Kicker e custos alternativos."""
from game.models import GameObject

from .tests_autopay_fontes import FontesBase


class CustosNaMesaTests(FontesBase):
    def lands(self, name, amount, gp=None):
        return [self.permanent(gp or self.a, name) for _ in range(amount)]

    def reducers(self, preview):
        return [(item['name'], item['amount']) for item in preview['cost']['reducers']]

    def test_blasphemous_act_conta_as_criaturas_de_todos(self):
        self.real(self.a, 'Grizzly Bears')
        self.real(self.b, 'Grizzly Bears')
        self.token(self.b, name='Soldier', type_line='Creature Token \u2014 Soldier', text='')
        preview = self.preview(self.a, self.real(self.a, 'Blasphemous Act', zone='hand'))
        self.assertEqual((self.reducers(preview), preview['cost']['final']), ([('Texto da carta: 3 criaturas no campo', -3)], '{5}{R}'))
        self.assertEqual(preview['notes'], [])

    def test_affinity_undaunted_devocao_e_cemiterio(self):
        self.real(self.a, 'Sol Ring')
        self.real(self.a, 'Arcane Signet')
        self.real(self.b, 'Sol Ring')
        self.assertEqual(self.preview(self.a, self.real(self.a, 'Thoughtcast', zone='hand'))['cost']['final'], '{2}{U}')
        rivals = self.game.players.count() - 1
        self.assertEqual(self.preview(self.a, self.real(self.a, "Curtains' Call", zone='hand'))['cost']['final'], '{%d}{B}' % (5 - rivals))
        self.assertEqual(self.preview(self.a, self.real(self.a, 'Drag to the Underworld', zone='hand'))['cost']['final'], '{2}{B}{B}')
        self.real(self.a, 'Crypt Ghast')     # {3}{B}: devocao 1
        self.assertEqual(self.preview(self.a, self.real(self.a, 'Drag to the Underworld', zone='hand'))['cost']['final'], '{1}{B}{B}')
        self.real(self.a, 'Raise the Alarm', zone='graveyard')
        self.real(self.a, 'Grizzly Bears', zone='graveyard')
        self.real(self.b, 'Raise the Alarm', zone='graveyard')
        self.assertEqual(self.preview(self.a, self.real(self.a, 'The Magic Mirror', zone='hand'))['cost']['final'], '{5}{U}{U}{U}')

    def test_the_great_henge_pelo_maior_poder_com_marcadores(self):
        bear = self.real(self.a, 'Grizzly Bears', counters={'+1/+1': 3})
        henge = self.real(self.a, 'The Great Henge', zone='hand')
        self.assertEqual(self.preview(self.a, henge)['cost']['final'], '{2}{G}{G}')
        bear.delete()
        self.assertEqual(self.preview(self.a, henge)['cost']['final'], '{7}{G}{G}')

    def test_convoke_vira_a_criatura_e_o_registro_diz(self):
        self.lands('Mountain', 3)
        bear = self.real(self.a, 'Grizzly Bears')
        spell = self.real(self.a, 'Stoke the Flames', zone='hand')
        preview = self.preview(self.a, spell)
        self.assertTrue(preview['plan']['payable'])
        helped = [tap for tap in preview['plan']['taps'] if tap['helper']]
        self.assertEqual([(tap['name'], tap['helper'], tap['mana']) for tap in helped], [('Grizzly Bears', 'convoke', ['G'])])
        self.assertTrue(self.confirm(self.a, spell, preview)['success'])
        self.assertTrue(self.fresh(bear).is_tapped)
        self.assertTrue(self.logged('convocou com Grizzly Bears'))
        self.assertEqual(self.pool(), {})

    def test_convoke_nao_e_usado_quando_os_terrenos_pagam_e_a_cor_da_criatura_vale(self):
        self.real(self.a, 'Grizzly Bears')
        self.lands('Mountain', 4)
        self.assertFalse(any(tap['helper'] for tap in self.preview(self.a, self.real(self.a, 'Stoke the Flames', zone='hand'))['plan']['taps']))
        GameObject.objects.filter(game=self.game, card__name='Mountain').delete()
        self.lands('Forest', 3)
        # {2}{R}{R}: urso verde e Forest nao pagam {R}
        self.assertFalse(self.preview(self.a, self.real(self.a, 'Stoke the Flames', zone='hand'))['plan']['payable'])

    def test_criatura_de_mana_nao_vira_duas_vezes_e_o_enjoo_nao_impede_convocar(self):
        elf = self.real(self.a, 'Llanowar Elves', zone='hand')
        self.assertTrue(self.act(self.a, 'move_card', {'object_id': str(elf.id), 'zone': 'battlefield'})['success'])
        self.lands('Forest', 2)
        chord = self.real(self.a, 'Chord of Calling', zone='hand')
        preview = self.preview(self.a, chord)
        self.assertTrue(preview['plan']['payable'])
        self.assertEqual([(tap['id'], tap['helper']) for tap in preview['plan']['taps'] if tap['name'] == 'Llanowar Elves'],
                         [(str(elf.id), 'convoke')])
        self.assertEqual(preview['cost']['x_max'], 0)
        other = self.preview(self.a, self.real(self.a, 'Grizzly Bears', zone='hand'))
        self.assertFalse(self.source(other, elf)['auto'])          # sem Convoke, a duvida continua

    def test_improvise_so_paga_generico(self):
        self.real(self.a, 'Steel Seraph')
        self.lands('Island', 2)
        whir = self.real(self.a, 'Whir of Invention', zone='hand')
        self.assertFalse(self.preview(self.a, whir)['plan']['payable'])     # falta {U}: artefato nao paga cor
        self.lands('Island', 1)
        preview = self.preview(self.a, whir, x=1)
        self.assertTrue(preview['plan']['payable'])
        self.assertEqual([tap['helper'] for tap in preview['plan']['taps'] if tap['helper']], ['improvise'])

    def test_generico_deixa_em_pe_a_cor_que_a_mao_ainda_pede(self):
        self.a.deck.commander.color_identity = 'U,B,R'     # as tres cores sao do deck: so a mao desempata
        self.a.deck.commander.save()
        self.lands('Mountain', 1)
        self.lands('Swamp', 1)
        self.lands('Island', 1)
        ring = self.in_hand(self.a, 'Pedra', '{1}', 'Artifact')
        for color, kept in (('R', 'Mountain'), ('B', 'Swamp'), ('U', 'Island')):
            other = self.in_hand(self.a, 'Outra ' + color, '{%s}{%s}' % (color, color), 'Sorcery', colors=color)
            self.assertNotIn(kept, [tap['name'] for tap in self.preview(self.a, ring)['plan']['taps']])
            other.delete()

    def test_kicker_pago_e_registrado(self):
        self.lands('Forest', 3)
        self.lands('Swamp', 1)
        spell = self.real(self.a, 'Tear Asunder', zone='hand')
        preview = self.preview(self.a, spell, extras={'kicker': 1})
        self.assertEqual(len(preview['plan']['taps']), 4)
        self.assertTrue(self.confirm(self.a, spell, preview)['success'])
        self.assertTrue(self.logged('Tear Asunder com o Auto-Pay (Kicker)'))

    def test_flashback_do_meu_cemiterio(self):
        self.lands('Mountain', 3)
        spell = self.real(self.a, 'Faithless Looting', zone='graveyard')
        preview = self.preview(self.a, spell)
        self.assertEqual((preview['zone'], preview['cost']['alt'], len(preview['plan']['taps'])), ('graveyard', 'flashback', 3))
        self.assertTrue(self.confirm(self.a, spell, preview)['success'])
        self.assertEqual(self.fresh(spell).zone, 'battlefield')
        self.assertTrue(self.logged('(do cemitério, Flashback)'))
        for refused in (self.real(self.a, 'Grizzly Bears', zone='graveyard'), self.real(self.b, 'Faithless Looting', zone='graveyard')):
            self.assertEqual(self.act(self.a, 'autopay_preview', {'object_id': str(refused.id)})['code'], 'gone')

    def test_disturb_entra_com_o_verso(self):
        self.lands('Plains', 2)
        spell = self.real(self.a, 'Lunarch Veteran // Luminous Phantom', zone='graveyard')
        self.assertTrue(self.confirm(self.a, spell, self.preview(self.a, spell))['success'])
        self.assertTrue(self.fresh(spell).is_transformed)

    def test_delve_e_cemiterio_que_muda_deixa_a_previa_velha(self):
        self.lands('Island', 3)
        cards = [self.real(self.a, 'Grizzly Bears', zone='graveyard') for _ in range(5)]
        spell = self.real(self.a, 'Treasure Cruise', zone='hand')
        preview = self.preview(self.a, spell, delve=5)
        self.assertEqual((preview['cost']['final'], preview['plan']['payable']), ('{2}{U}', True))
        cards[0].zone = 'exile'
        cards[0].save()
        self.assertEqual(self.confirm(self.a, spell, preview)['code'], 'stale')

    def test_de_graca_com_o_comandante_no_campo(self):
        spell = self.real(self.a, 'Fierce Guardianship', zone='hand')
        self.assertFalse(self.preview(self.a, spell, extras={'free': 1})['plan']['payable'])
        self.real(self.a, 'Grizzly Bears', is_commander=True)
        preview = self.preview(self.a, spell, extras={'free': 1})
        self.assertEqual((preview['plan']['payable'], preview['plan']['taps']), (True, []))
        self.assertTrue(self.confirm(self.a, spell, preview)['success'])
