"""AUTOPAY: fontes que dependem da mesa ou pedem mais do que virar, na partida gravada (rodada 4).

A leitura pura esta em engine/assist/tests_fontes.py. Aqui: o que table.gather conta na mesa
(terrenos dos oponentes, criaturas, devocao, anexos, cor escolhida) e o que a confirmacao executa
alem de virar (sacrificar a fonte, exilar a carta da mao, ganhar vida). Os textos das cartas
vem de engine/assist/tests_cartas.py, copiados do banco.
"""
import uuid

from cards.models import Card
from engine.assist.tests_cartas import REAL
from game.models import Game, GameObject

from .tests_autopay import AutopayBase

TREASURE = 'Tap, Sacrifice this artifact: Add one mana of any color.'    # o texto da ficha pronta da mesa


class FontesBase(AutopayBase):
    def real(self, gp, name, zone='battlefield', tapped=False, **extra):
        data = REAL[name]
        made = Card.objects.create(
            scryfall_id=uuid.uuid4(), name=name, type_line=data['type_line'], mana_cost=data['mana_cost'],
            oracle_text=data['text'], colors=data['colors'], keywords=data['keywords'], power=data['power'] or None,
            back_face_name=data.get('back_name', ''), back_face_type_line=data.get('back_type', ''),
            back_face_oracle_text=data.get('back_text', ''), back_face_mana_cost=data.get('back_cost', ''),
            layout=data['layout'], set_code='tst', set_name='Teste', rarity='common')
        return GameObject.objects.create(game=self.game, card=made, owner=gp, controller=gp, zone=zone,
                                         is_tapped=tapped, **extra)

    def token(self, gp, name='Treasure', type_line='Artifact Token', text=TREASURE, **extra):
        return GameObject.objects.create(game=self.game, owner=gp, controller=gp, zone='battlefield', is_token=True,
                                         token_name=name, token_type=type_line, token_abilities=text, **extra)

    def table(self, **values):
        game = Game.objects.get(id=self.game.id)
        state = dict(game.table_state or {})
        state.update(values)
        game.table_state = state
        game.save(update_fields=['table_state'])

    def source(self, preview, obj):
        return [item for item in preview['sources'] if item['id'] == str(obj.id)][0]

    def taps(self, preview):
        return [(tap['name'], ''.join(tap['mana'])) for tap in preview['plan']['taps']]

    def logged(self, piece):
        return next((text for text in self.log_texts() if piece in text), '')

    def exists(self, obj):
        return GameObject.objects.filter(id=obj.id).exists()


class FontesQueOlhamAMesaTests(FontesBase):
    def test_exotic_orchard_gera_a_cor_dos_terrenos_dos_oponentes(self):
        orchard = self.real(self.a, 'Exotic Orchard')
        spell = self.in_hand(self.a, 'Duress', '{B}', colors='B')
        preview = self.preview(self.a, spell)
        self.assertFalse(preview['plan']['payable'])                     # nenhum oponente com terreno
        self.assertEqual(preview['unrecognized'], [])
        entry = self.source(preview, orchard)
        self.assertEqual((entry['options'], entry['blocked']), ([], 'nenhum terreno de oponente gera uma cor agora'))
        self.permanent(self.b, 'Swamp')
        self.permanent(self.b, 'Forest')
        self.permanent(self.a, 'Island')                                 # terreno MEU nao conta
        preview = self.preview(self.a, spell)
        self.assertEqual(sorted(''.join(option['mana']) for option in self.source(preview, orchard)['options']), ['B', 'G'])
        self.assertEqual(self.taps(preview), [('Exotic Orchard', 'B')])
        self.assertTrue(self.confirm(self.a, spell, preview)['success'])
        self.assertTrue(self.fresh(orchard).is_tapped)

    def test_fellwar_stone_ve_a_command_tower_e_a_blood_moon_do_oponente(self):
        stone = self.real(self.a, 'Fellwar Stone')
        tower = self.real(self.b, 'Command Tower')
        Card.objects.filter(id=self.b.deck.commander_id).update(color_identity='G,W')
        spell = self.in_hand(self.a, 'Carta', '{W}', colors='W')
        preview = self.preview(self.a, spell)
        self.assertEqual(sorted(''.join(option['mana']) for option in self.source(preview, stone)['options']), ['G', 'W'])
        moon = self.real(self.b, 'Blood Moon')
        preview = self.preview(self.a, spell)
        self.assertEqual([option['mana'] for option in self.source(preview, stone)['options']], [['R']])
        moon.delete()
        tower.delete()

    def test_reflecting_pool_gera_o_que_os_meus_outros_terrenos_geram(self):
        pool = self.real(self.a, 'Reflecting Pool')
        other = self.real(self.a, 'Reflecting Pool')
        spell = self.in_hand(self.a, 'Opt', '{U}', 'Instant', colors='U')
        self.assertFalse(self.preview(self.a, spell)['plan']['payable'])       # duas sozinhas nao geram nada
        self.permanent(self.a, 'Island', tapped=True)                          # virada tambem conta: "poderia gerar"
        self.real(self.a, 'Ancient Tomb', tapped=True)
        preview = self.preview(self.a, spell)
        self.assertEqual(sorted(''.join(option['mana']) for option in self.source(preview, pool)['options']), ['C', 'U'])
        self.assertTrue(preview['plan']['payable'])
        self.assertEqual(self.taps(preview)[0][1], 'U')
        other.delete()

    def test_gaeas_cradle_conta_as_minhas_criaturas_e_a_quantidade_pode_ser_corrigida(self):
        cradle = self.real(self.a, "Gaea's Cradle")
        for _ in range(3):
            self.real(self.a, 'Llanowar Elves', tapped=True)
        self.real(self.b, 'Llanowar Elves')
        self.real(self.a, 'Karametra, God of Harvests')        # sem devocao nao e criatura: fica fora da conta
        self.token(self.a, 'Soldier', 'Creature Token \u2014 Soldier', '', is_tapped=True)
        GameObject.objects.create(game=self.game, card=self.a.deck.commander, owner=self.a, controller=self.a,
                                  zone='battlefield', is_face_down=True, is_tapped=True)     # virada para baixo: 2/2
        spell = self.in_hand(self.a, 'Carta', '{3}{G}{G}', colors='G')
        preview = self.preview(self.a, spell)
        entry = self.source(preview, cradle)
        self.assertEqual(entry['count'], {'amount': 5, 'note': '5 criaturas suas', 'by_hand': False})
        self.assertEqual(self.taps(preview), [("Gaea's Cradle", 'GGGGG')])
        told = self.preview(self.a, spell, amounts={str(cradle.id): 6})
        self.assertEqual(self.source(told, cradle)['count'], {'amount': 6, 'note': 'quantidade informada por você: 6',
                                                              'by_hand': True})
        self.assertEqual(told['plan']['leftover'], {'G': 1})
        self.assertNotEqual(told['rev'], preview['rev'])
        result = self.confirm(self.a, spell, told)
        self.assertTrue(result['success'], result)
        self.assertEqual(self.pool(), {'G': 1})

    def test_cabal_coffers_com_urborg_conta_todos_os_meus_terrenos(self):
        coffers = self.real(self.a, 'Cabal Coffers')
        self.real(self.a, 'Urborg, Tomb of Yawgmoth')
        for _ in range(3):
            self.permanent(self.a, 'Island')
        spell = self.in_hand(self.a, 'Carta', '{4}{B}{B}', colors='B')
        preview = self.preview(self.a, spell)
        entry = self.source(preview, coffers)
        self.assertEqual(entry['count']['amount'], 5)          # Coffers, Urborg e as tres ilhas sao Pantanos
        self.assertTrue(preview['plan']['payable'])
        coffers_tap = [tap for tap in preview['plan']['taps'] if tap['id'] == str(coffers.id)][0]
        self.assertEqual((''.join(coffers_tap['mana']), coffers_tap['cost']), ('BBBBB', '{2}'))
        self.assertEqual(len(preview['plan']['taps']), 4)      # dois terrenos pagam o Coffers; as cinco pretas dele e mais um terreno pagam {4}{B}{B}
        self.assertEqual(preview['plan']['pool_after'], {mana: 0 for mana in 'WUBRGC'})
        self.assertTrue(self.confirm(self.a, spell, preview)['success'])
        self.assertEqual(self.pool(), {})

    def test_nykthos_pela_devocao(self):
        nykthos = self.real(self.a, 'Nykthos, Shrine to Nyx')
        self.real(self.a, 'Priest of Titania', tapped=True)      # {1}{G}
        self.real(self.a, 'Elvish Archdruid', tapped=True)       # {1}{G}{G}
        self.real(self.b, 'Elvish Archdruid')                    # do oponente: nao conta
        for _ in range(2):
            self.permanent(self.a, 'Forest')
        spell = self.in_hand(self.a, 'Carta', '{G}{G}{G}', colors='G')
        preview = self.preview(self.a, spell)
        costly = [option for option in self.source(preview, nykthos)['options'] if option['cost']]
        self.assertEqual([(''.join(option['mana']), option['cost']) for option in costly], [('GGG', '{2}')])
        self.assertTrue(preview['plan']['payable'])
        self.assertEqual(sorted(self.taps(preview)), [('Forest', 'G'), ('Forest', 'G'), ('Nykthos, Shrine to Nyx', 'GGG')])

    def test_terrenos_de_urza_juntos(self):
        tower = self.real(self.a, "Urza's Tower")
        spell = self.in_hand(self.a, 'Carta', '{3}')
        self.assertFalse(self.preview(self.a, spell)['plan']['payable'])
        self.real(self.a, "Urza's Mine", tapped=True)
        self.real(self.a, "Urza's Power Plant", tapped=True)
        preview = self.preview(self.a, spell)
        self.assertEqual(self.taps(preview), [("Urza's Tower", 'CCC')])
        tower.delete()

    def test_verge_so_gera_a_segunda_cor_com_o_terreno_certo(self):
        self.real(self.a, 'Blazemire Verge')
        spell = self.in_hand(self.a, 'Shock', '{R}', 'Instant', colors='R')
        self.assertFalse(self.preview(self.a, spell)['plan']['payable'])
        self.permanent(self.a, 'Swamp', tapped=True)
        self.assertEqual(self.taps(self.preview(self.a, spell)), [('Blazemire Verge', 'R')])

    def test_mana_dada_por_outra_carta_nao_apaga_o_dano_de_virar(self):
        self.real(self.a, 'Chromatic Lantern', tapped=True)
        self.real(self.a, 'Urborg, Tomb of Yawgmoth', tapped=True)
        self.real(self.a, 'City of Brass')
        preview = self.preview(self.a, self.in_hand(self.a, 'Shock', '{R}', 'Instant', colors='R'))
        self.assertEqual((self.taps(preview), preview['plan']['life_loss']), ([('City of Brass', 'R')], 1))
        # a Ancient Tomb so machuca pela habilidade dela: com a lanterna, a mana colorida sai sem dano
        self.real(self.a, 'Ancient Tomb')
        preview = self.preview(self.a, self.in_hand(self.a, 'Shock', '{R}', 'Instant', colors='R'))
        self.assertEqual((self.taps(preview), preview['plan']['life_loss']), ([('Ancient Tomb', 'R')], 0))

    def test_criaturas_ganham_mana_com_cryptolith_rite(self):
        self.real(self.a, 'Cryptolith Rite')
        elf = self.real(self.a, 'Elvish Archdruid')
        spell = self.in_hand(self.a, 'Opt', '{U}', 'Instant', colors='U')
        preview = self.preview(self.a, spell)
        self.assertEqual((preview['warnings'], self.taps(preview)), ([], [('Elvish Archdruid', 'U')]))
        self.assertEqual(self.source(preview, elf)['kind'], 'creature')


class ManaAMaisTests(FontesBase):
    def test_dobrador_e_gatilho_somam_do_jeito_certo(self):
        island = self.permanent(self.a, 'Island')
        ring = self.real(self.a, 'Sol Ring')
        spell = self.in_hand(self.a, 'Carta', '{2}{U}{U}', colors='U')
        self.real(self.a, 'Mana Reflection')
        preview = self.preview(self.a, spell)
        self.assertEqual(sorted(self.taps(preview)), [('Island', 'UU'), ('Sol Ring', 'CCCC')])   # dobra qualquer permanente
        self.assertEqual(preview['plan']['leftover'], {'C': 2})
        self.assertIn('Mana Reflection', preview['boosters'])
        self.real(self.a, "Mirari's Wake")
        preview = self.preview(self.a, spell)
        # o terreno gera o dobro e o gatilho soma UMA; a pedra nao e terreno
        self.assertEqual([option['mana'] for option in self.source(preview, island)['options']], [['U', 'U', 'U']])
        self.assertEqual([option['mana'] for option in self.source(preview, ring)['options']], [['C'] * 4])

    def test_mana_a_mais_de_um_oponente_so_vale_se_for_para_todos(self):
        island = self.permanent(self.a, 'Island')
        spell = self.in_hand(self.a, 'Carta', '{U}{U}', colors='U')
        wake = self.real(self.b, "Mirari's Wake")
        self.assertFalse(self.preview(self.a, spell)['plan']['payable'])
        wake.delete()
        self.real(self.b, 'Dictate of Karametra')
        preview = self.preview(self.a, spell)
        self.assertEqual(self.taps(preview), [('Island', 'UU')])
        self.assertEqual(self.source(preview, island)['notes'], ['mana a mais: Dictate of Karametra'])

    def test_crypt_ghast_so_nos_pantanos(self):
        self.real(self.a, 'Crypt Ghast', tapped=True)
        self.permanent(self.a, 'Swamp')
        self.permanent(self.a, 'Island')
        spell = self.in_hand(self.a, 'Carta', '{1}{B}{B}', colors='B')
        preview = self.preview(self.a, spell)
        self.assertEqual(sorted(self.taps(preview)), [('Island', 'U'), ('Swamp', 'BB')])

    def test_aura_no_terreno_so_conta_quando_a_mesa_sabe_onde_ela_esta(self):
        forest = self.permanent(self.a, 'Forest')
        other = self.permanent(self.a, 'Forest')
        growth = self.real(self.a, 'Wild Growth')
        spell = self.in_hand(self.a, 'Carta', '{G}{G}', colors='G')
        loose = self.preview(self.a, spell)
        self.assertEqual((loose['warnings'], sorted(self.taps(loose))), (['Wild Growth'], [('Forest', 'G'), ('Forest', 'G')]))
        self.table(attach={str(growth.id): str(forest.id)})
        preview = self.preview(self.a, spell)
        self.assertEqual((preview['warnings'], self.taps(preview)), ([], [('Forest', 'GG')]))
        self.assertEqual(preview['plan']['taps'][0]['id'], str(forest.id))
        self.assertEqual([option['mana'] for option in self.source(preview, other)['options']], [['G']])

    def test_utopia_sprawl_precisa_da_cor_escolhida(self):
        forest = self.permanent(self.a, 'Forest')
        sprawl = self.real(self.a, 'Utopia Sprawl')
        self.table(attach={str(sprawl.id): str(forest.id)})
        spell = self.in_hand(self.a, 'Carta', '{G}{U}', colors='G,U')
        preview = self.preview(self.a, spell)
        self.assertEqual((preview['warnings'], preview['plan']['payable']), (['Utopia Sprawl'], False))
        result = self.act(self.a, 'mana_color', {'object_id': str(sprawl.id), 'color': 'U'})
        self.assertTrue(result['success'], result)
        preview = self.preview(self.a, spell)
        self.assertEqual((preview['warnings'], self.taps(preview)), ([], [('Forest', 'GU')]))


class PassosAlemDeVirarTests(FontesBase):
    def test_tesouro_e_sacrificado_so_quando_faz_falta_e_o_desfazer_devolve(self):
        forest = self.permanent(self.a, 'Forest')
        treasure = self.token(self.a)
        cheap = self.in_hand(self.a, 'Carta', '{G}', colors='G')
        self.assertEqual(self.taps(self.preview(self.a, cheap)), [('Forest', 'G')])
        spell = self.in_hand(self.a, 'Outra', '{U}{G}', colors='G,U')
        preview = self.preview(self.a, spell)
        self.assertEqual(sorted(self.taps(preview)), [('Forest', 'G'), ('Treasure', 'U')])
        tap = [item for item in preview['plan']['taps'] if item['name'] == 'Treasure'][0]
        self.assertEqual((tap['after'], tap['no_tap']), ('sacrifice', False))
        before = self.snapshot()
        result = self.act(self.a, 'autopay_confirm', {
            'object_id': str(spell.id), 'rev': preview['rev'], 'sig': preview['sig'], 'key': self.new_key(),
            **preview['request']}, cid='c-tesouro')
        self.assertTrue(result['success'], result)
        self.assertFalse(self.exists(treasure))                    # ficha sacrificada deixa de existir
        self.assertTrue(self.fresh(forest).is_tapped)
        self.assertEqual(self.fresh(spell).zone, 'battlefield')
        line = self.logged('com o Auto-Pay')
        self.assertIn('sacrificou Treasure', line)
        self.assertIn('virou Forest', line)
        undone = self.act(self.a, 'undo', {}, cid='c-desfaz')
        self.assertTrue(undone['success'], undone)
        self.assertEqual(self.snapshot()[:2], before[:2])          # a ficha, o terreno e a carta voltam juntos

    def test_lotus_petal_vai_para_o_cemiterio(self):
        petal = self.real(self.a, 'Lotus Petal')
        spell = self.in_hand(self.a, 'Opt', '{U}', 'Instant', colors='U')
        preview = self.pay(self.a, spell)
        self.assertEqual(self.taps(preview), [('Lotus Petal', 'U')])
        self.assertEqual(self.fresh(petal).zone, 'graveyard')

    def test_criatura_que_se_sacrifica_so_por_escolha(self):
        pet = self.real(self.a, 'Blood Pet', tapped=True)          # sacrificar nao pede virar: virada tambem serve
        spell = self.in_hand(self.a, 'Duress', '{B}', colors='B')
        preview = self.preview(self.a, spell)
        self.assertFalse(preview['plan']['payable'])
        self.assertEqual(preview['plan']['taps'], [])
        self.assertEqual([(item['name'], item['after']) for item in preview['offer']['extra']], [('Blood Pet', 'sacrifice')])
        chosen = self.preview(self.a, spell, sources=preview['offer']['sources'], choices=preview['offer']['choices'])
        self.assertTrue(chosen['plan']['payable'])
        self.assertTrue(self.confirm(self.a, spell, chosen)['success'])
        self.assertEqual(self.fresh(pet).zone, 'graveyard')
        self.assertEqual(self.fresh(spell).zone, 'battlefield')

    def test_crystal_vein_nao_se_sacrifica_sozinha(self):
        vein = self.real(self.a, 'Crystal Vein')
        spell = self.in_hand(self.a, 'Carta', '{2}')
        preview = self.preview(self.a, spell)
        self.assertFalse(preview['plan']['payable'])
        self.assertEqual(self.taps(preview), [('Crystal Vein', 'C')])
        index = [option['i'] for option in self.source(preview, vein)['options'] if option['after'] == 'sacrifice'][0]
        chosen = self.preview(self.a, spell, sources=[str(vein.id)], choices={str(vein.id): index})
        self.assertTrue(chosen['plan']['payable'])
        self.assertTrue(self.confirm(self.a, spell, chosen)['success'])
        self.assertEqual(self.fresh(vein).zone, 'graveyard')

    def test_simian_spirit_guide_sai_da_mao_para_o_exilio(self):
        mountain = self.permanent(self.a, 'Mountain')
        guide = self.real(self.a, 'Simian Spirit Guide', zone='hand')
        spell = self.in_hand(self.a, 'Carta', '{R}{R}', colors='R')
        preview = self.preview(self.a, spell)
        self.assertFalse(preview['plan']['payable'])
        entry = self.source(preview, guide)
        self.assertEqual((entry['zone'], entry['kind'], entry['auto']), ('hand', 'hand', False))
        self.assertEqual([(item['name'], item['zone']) for item in preview['offer']['extra']],
                         [('Simian Spirit Guide', 'hand')])
        chosen = self.preview(self.a, spell, sources=preview['offer']['sources'], choices=preview['offer']['choices'])
        self.assertTrue(self.confirm(self.a, spell, chosen)['success'])
        self.assertEqual(self.fresh(guide).zone, 'exile')
        self.assertTrue(self.fresh(mountain).is_tapped)
        self.assertIn('exilou da mão Simian Spirit Guide', self.logged('com o Auto-Pay'))

    def test_a_propria_carta_que_esta_sendo_jogada_nao_paga_a_si_mesma(self):
        guide = self.real(self.a, 'Simian Spirit Guide', zone='hand')
        preview = self.preview(self.a, guide)
        self.assertEqual(preview['sources'], [])

    def test_carta_da_mao_do_oponente_nao_e_fonte_minha(self):
        self.real(self.b, 'Simian Spirit Guide', zone='hand')
        spell = self.in_hand(self.a, 'Carta', '{R}', colors='R')
        preview = self.preview(self.a, spell)
        self.assertEqual(preview['sources'], [])
        self.assertNotIn('offer', preview)

    def test_the_great_henge_da_a_vida(self):
        self.real(self.a, 'The Great Henge')
        spell = self.in_hand(self.a, 'Carta', '{G}{G}', colors='G')
        preview = self.pay(self.a, spell)
        self.assertEqual(preview['plan']['life_gain'], 2)
        self.assertEqual(self.life(), 42)

    def test_signet_e_terreno_viram_juntos(self):
        signet = self.real(self.a, 'Dimir Signet')
        forest = self.permanent(self.a, 'Forest')
        spell = self.in_hand(self.a, 'Carta', '{U}{B}', colors='B,U')
        preview = self.pay(self.a, spell)
        self.assertEqual(sorted(self.taps(preview)), [('Dimir Signet', 'UB'), ('Forest', 'G')])
        self.assertTrue(self.fresh(signet).is_tapped and self.fresh(forest).is_tapped)
        self.assertEqual(self.pool(), {})

    def test_mesa_que_muda_entre_a_previa_e_a_confirmacao_nao_sacrifica_nada(self):
        treasure = self.token(self.a)
        spell = self.in_hand(self.a, 'Opt', '{U}', 'Instant', colors='U')
        preview = self.preview(self.a, spell)
        self.permanent(self.a, 'Island')          # agora ha um terreno: o plano mudou
        result = self.confirm(self.a, spell, preview)
        self.assertEqual((result['success'], result['code']), (False, 'stale'))
        self.assertTrue(self.exists(treasure))
        self.assertEqual(self.taps(result['preview']), [('Island', 'U')])


class CorEscolhidaTests(FontesBase):
    def test_a_mesa_pergunta_a_cor_guarda_e_usa(self):
        heart = self.real(self.a, 'Coldsteel Heart')
        spell = self.in_hand(self.a, 'Shock', '{R}', 'Instant', colors='R')
        preview = self.preview(self.a, spell)
        entry = self.source(preview, heart)
        self.assertEqual((entry['needs_color'], entry['options'], preview['ask_color']), (True, [], ['Coldsteel Heart']))
        self.assertFalse(preview['plan']['payable'])
        result = self.act(self.a, 'mana_color', {'object_id': str(heart.id), 'color': 'R'})
        self.assertTrue(result['success'], result)
        self.assertTrue(self.logged('cor escolhida de Coldsteel Heart: vermelho'))
        after = self.preview(self.a, spell)
        self.assertNotEqual(after['rev'], preview['rev'])
        entry = self.source(after, heart)
        self.assertEqual((entry['needs_color'], entry['chosen'], [option['mana'] for option in entry['options']]),
                         (False, 'R', [['R']]))
        self.assertEqual(self.taps(after), [('Coldsteel Heart', 'R')])

    def test_so_o_dono_marca_a_cor_e_so_cor_de_verdade(self):
        heart = self.real(self.a, 'Coldsteel Heart')
        refused = self.act(self.b, 'mana_color', {'object_id': str(heart.id), 'color': 'R'})
        self.assertFalse(refused['success'])
        self.assertTrue(self.act(self.a, 'mana_color', {'object_id': str(heart.id), 'color': 'X'})['success'])
        self.assertEqual((Game.objects.get(id=self.game.id).table_state or {}).get('mana_colors'), {})
        self.assertFalse(self.act(self.a, 'mana_color', {'object_id': 'nada', 'color': 'R'})['success'])

    def test_a_cor_e_esquecida_quando_a_carta_sai_do_campo(self):
        heart = self.real(self.a, 'Coldsteel Heart')
        self.act(self.a, 'mana_color', {'object_id': str(heart.id), 'color': 'R'})
        self.state()
        self.assertEqual(Game.objects.get(id=self.game.id).table_state['mana_colors'], {str(heart.id): 'R'})
        self.act(self.a, 'move_card', {'object_id': str(heart.id), 'zone': 'hand'})
        self.state()
        self.assertEqual(Game.objects.get(id=self.game.id).table_state['mana_colors'], {})


class OutrosModulosTests(FontesBase):
    def test_quem_so_vira_a_fonte_nao_recebe_a_que_pede_mais(self):
        # O bot e o assistente de habilidades chamam gather sem steps: a ficha viraria sem ser sacrificada
        from engine.assist import table as assist_table
        from engine.assist.plan import build_preview
        self.token(self.a)
        self.real(self.a, 'The Great Henge')
        self.real(self.a, 'Simian Spirit Guide', zone='hand')
        vein = self.real(self.a, 'Crystal Vein')
        spell = self.in_hand(self.a, 'Opt', '{U}', 'Instant', colors='U')
        found = assist_table.gather(self.game, self.a, spell)
        self.assertEqual([(source.id, [option.mana for option in source.options]) for source in found['sources']],
                         [(str(vein.id), [('C',)])])
        self.assertEqual(sorted(found['unrecognized']), ['The Great Henge', 'Treasure'])
        self.assertEqual(found['partial'], ['Crystal Vein'])
        full = assist_table.gather(self.game, self.a, spell, steps=True)
        self.assertEqual(len(full['sources']), 4)
        preview = build_preview(found['spell'], {}, found['pool'], full['sources'])
        self.assertFalse(preview['plan']['payable'])
        self.assertEqual(preview['plan']['taps'], [])

    def test_fonte_com_custo_so_para_quem_pede(self):
        from engine.assist import table as assist_table
        self.real(self.a, 'Dimir Signet')
        gate = self.real(self.a, 'Mystic Gate')
        found = assist_table.gather(self.game, self.a)
        self.assertEqual([(source.id, [option.mana for option in source.options]) for source in found['sources']],
                         [(str(gate.id), [('C',)])])
        self.assertEqual((found['unrecognized'], found['partial']), (['Dimir Signet'], ['Mystic Gate']))
        self.assertEqual(len(assist_table.gather(self.game, self.a, paid=True)['sources']), 2)

    def test_o_bot_nao_ativa_uma_pedra_com_a_outra_sem_mana(self):
        from engine.bot.mana import Wallet
        self.real(self.a, 'Dimir Signet')
        self.real(self.a, 'Dimir Signet')
        spell = self.in_hand(self.a, 'Opt', '{U}', 'Instant', colors='U')
        self.assertIsNone(Wallet(self.game, self.a).payable(spell))
