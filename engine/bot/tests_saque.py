"""BOT: o saque (plunder.py): carta do topo dos outros, Tesouros trocados, vitoria por contagem e artefatos comuns."""
from django.db.models import F
from django.test import SimpleTestCase

from game.models import GameObject

from . import cards as C
from . import plunder, triggers
from . import tests_motores

RAGAVAN = ("Whenever Ragavan deals combat damage to a player, create a Treasure token and exile the top card of that player's library. "
           'Until end of turn, you may cast that card.\nDash {1}{R}')
ETALI = ("Whenever Etali attacks, exile the top card of each player's library, then you may cast any number of spells from among those cards "
         'without paying their mana costs.')
XORN = 'If you would create one or more Treasure tokens, instead create those tokens plus an additional Treasure token.'
MANUFACTOR = 'If you would create a Clue, Food, or Treasure token, instead create one of each.'
VISITOR = 'If one or more artifact tokens would be created under your control, that many 5/5 red Dragon creature tokens with flying are created instead.'
MAKER = 'At the beginning of your upkeep, create a Treasure token.'
TYRANT = ('Flying, trample\nWhenever Hellkite Tyrant deals combat damage to a player, gain control of all artifacts that player controls.\n'
          'At the beginning of your upkeep, if you control twenty or more artifacts, you win the game.')
STEEL = ('Flying\n{2}: Steel Hellkite gets +1/+0 until end of turn.\n{X}: Destroy each nonland permanent with mana value X whose controller was dealt '
         'combat damage by Steel Hellkite this turn. Activate only once each turn.')
SIEGE = ('As Outpost Siege enters, choose Khans or Dragons.\n\u2022 Khans \u2014 At the beginning of your upkeep, exile the top card of your library. Until end of turn, '
         'you may play that card.\n\u2022 Dragons \u2014 Whenever a creature you control leaves the battlefield, Outpost Siege deals 1 damage to any target.')
SPHERE = ("Whenever Myr Battlesphere attacks, you may tap X untapped Myr you control. If you do, Myr Battlesphere gets +X/+0 until end of turn and deals X damage to "
          "the player or planeswalker it's attacking.")


class LootReadingTests(SimpleTestCase):
    def test_gatilhos_lidos_inteiros(self):
        for name, text, kinds in (
            ('Ragavan', RAGAVAN, [['tokens', 'loot']]), ('Etali', ETALI, [['loot']]), ('Hellkite Tyrant', TYRANT, [['win'], ['pillage']]),
            ('Steel Hellkite', STEEL, [['hellkite']]), ('Outpost Siege', SIEGE, [['impulse']]), ('Myr Battlesphere', SPHERE, [['muster']]),
        ):
            ready = triggers.read(name, 'Legendary Creature \u2014 Monkey', text)
            self.assertEqual(sorted([effect.kind for effect in row.effects] for row in ready), sorted(kinds), name)

    def test_o_que_pede_outra_regra_continua_para_a_pessoa(self):
        read = lambda text: plunder.grouped(C._sentences(text), 0)[0]
        self.assertIsNone(read('Exile the top card of target opponent\'s library face down. You may look at it.'))
        self.assertIsNone(read('Create a 1/1 green Insect creature token. If the moon is full, create a 9/9 green Bear creature token instead.'))
        self.assertIsNone(plunder.need('you created two tokens this turn'))
        self.assertEqual(triggers.still_unread(C.read('Xorn', 'Creature \u2014 Elemental', XORN)), [])

    def test_modos_todos_lidos_contam_como_lidos(self):
        text = ("Whenever Grenzo attacks, choose one \u2014\n\u2022 Draw a card.\n\u2022 Create a Treasure token.")
        self.assertEqual(triggers.still_unread(C.read('Grenzo', 'Creature \u2014 Goblin', text)), [])
        odd = text.replace('Draw a card', 'Take the initiative and a nap')
        self.assertTrue(triggers.still_unread(C.read('Grenzo', 'Creature \u2014 Goblin', odd)))


class LootTableTests(tests_motores.MotorTableTests):
    def top_of(self, gp, *cards):
        GameObject.objects.filter(game=self.game, owner=gp, zone='library').update(zone_position=F('zone_position') + 20)
        return [self.own(name, kind, text, cost, zone='library', gp=gp, zone_position=place) for place, (name, kind, text, cost) in enumerate(cards)]

    def test_ragavan_rouba_e_conjura_com_o_tesouro(self):
        self.own('Ragavan', 'Legendary Creature \u2014 Monkey Pirate', RAGAVAN)
        stolen, = self.top_of(self.me, ('Elvish Bear', 'Creature \u2014 Bear', '', '{G}'))
        self.finish()
        stolen.refresh_from_db()
        self.assertEqual((stolen.zone, stolen.controller_id, stolen.owner_id), ('battlefield', self.bot.id, self.me.id))
        self.assertEqual(self.tokens('Treasure'), 0)          # o Tesouro pagou a carta

    def test_ragavan_deixa_no_exilio_o_que_nao_da(self):
        self.own('Ragavan', 'Legendary Creature \u2014 Monkey Pirate', RAGAVAN)
        land, = self.top_of(self.me, ('Island', 'Basic Land \u2014 Island', '', ''))
        self.finish()
        self.assertEqual((self.zone(land), self.tokens('Treasure')), ('exile', 1))

    def test_etali_conjura_de_graca_a_dos_dois(self):
        self.own('Etali', 'Legendary Creature \u2014 Dinosaur', ETALI, power='6', toughness='6')
        theirs, = self.top_of(self.me, ('Big Bear', 'Creature \u2014 Bear', '', '{7}{G}{G}'))
        mine, = self.top_of(self.bot, ('Filler', 'Creature \u2014 Bear', '', '{8}'), )
        self.finish()
        theirs.refresh_from_db()
        self.assertEqual((theirs.zone, theirs.controller_id), ('battlefield', self.bot.id))
        self.assertIn(self.zone(mine), ('hand', 'battlefield'))         # a compra do turno pode ter levado a do topo dele

    def test_tesouros_trocados(self):
        self.own('Maker', 'Artifact', MAKER)
        self.own('Xorn', 'Creature \u2014 Elemental', XORN, is_tapped=True)
        self.own('Academy Manufactor', 'Artifact Creature \u2014 Assembly-Worker', MANUFACTOR, is_tapped=True)
        self.play()
        self.assertEqual((self.tokens('Treasure'), self.tokens('Food'), self.tokens('Clue')), (2, 1, 1))

    def test_tesouro_vira_dragao(self):
        self.own('Maker', 'Artifact', MAKER)
        self.own('Draconic Visitor', 'Creature \u2014 Dragon', VISITOR, is_tapped=True)
        self.play()
        self.assertEqual((self.tokens('Treasure'), self.tokens('Dragon')), (0, 1))

    def test_vinte_artefatos_vencem(self):
        self.own('Hellkite Tyrant', 'Creature \u2014 Dragon', TYRANT, is_tapped=True, power='6', toughness='5')
        for number in range(20):
            self.own('Relic %d' % number, 'Artifact')
        self.play()
        self.assertLessEqual(self.life(self.me), 0)

    def test_com_dezenove_nao_vence(self):
        self.own('Hellkite Tyrant', 'Creature \u2014 Dragon', TYRANT, is_tapped=True, power='6', toughness='5')
        for number in range(19):
            self.own('Relic %d' % number, 'Artifact')
        self.play()
        self.assertGreater(self.life(self.me), 0)

    def test_hellkite_leva_os_artefatos_e_o_de_aco_destroi(self):
        self.own('Hellkite Tyrant', 'Creature \u2014 Dragon', TYRANT, power='6', toughness='5')
        relic = self.own('Relic', 'Artifact', gp=self.me)
        self.finish()
        relic.refresh_from_db()
        self.assertEqual(relic.controller_id, self.bot.id)

    def test_steel_hellkite_paga_o_x(self):
        self.own('Steel Hellkite', 'Artifact Creature \u2014 Dragon', STEEL.replace('{2}: Steel Hellkite gets +1/+0 until end of turn.\n', ''), power='5', toughness='5')
        self.lands(self.bot, 3)
        gone = [self.own('Ogre %d' % number, 'Creature \u2014 Ogre', '', '{2}', '4', '4', gp=self.me, is_tapped=True) for number in range(2)]
        self.finish()
        self.assertEqual([self.zone(ogre) for ogre in gone], ['graveyard', 'graveyard'])

    def test_battlesphere_vira_os_outros_myr(self):
        self.own('Myr Battlesphere', 'Artifact Creature \u2014 Myr Construct', SPHERE, power='4', toughness='7')
        self.own('Small Myr', 'Artifact Creature \u2014 Myr', 'Defender', power='0', toughness='1')
        self.finish()
        self.assertEqual(self.life(self.me), 40 - 4 - 1 - 1)

    def test_idol_so_compra_se_criou_ficha(self):
        idol = self.own('Idol of Oblivion', 'Artifact', '{T}: Draw a card. Activate only if you created a token this turn.')
        self.play()
        idol.refresh_from_db()
        self.assertFalse(idol.is_tapped)

    def test_idol_compra_com_a_ficha(self):
        idol = self.own('Idol of Oblivion', 'Artifact', '{T}: Draw a card. Activate only if you created a token this turn.')
        self.own('Maker', 'Artifact', MAKER)
        self.play()
        idol.refresh_from_db()
        self.assertTrue(idol.is_tapped)

    def test_bot_gasta_o_tesouro_quando_o_terreno_nao_paga(self):
        treasure = lambda: self.bot and GameObject.objects.create(
            game=self.game, owner=self.bot, controller=self.bot, zone='battlefield', is_token=True, token_name='Treasure', token_type='Artifact \u2014 Treasure',
            token_abilities='{T}, Sacrifice this artifact: Add one mana of any color.')
        treasure(), treasure()
        self.lands(self.bot, 2)
        bear = self.own('Big Bear', 'Creature \u2014 Bear', '', '{3}', '4', '4', 'hand')
        self.play()
        self.assertEqual((self.zone(bear), self.tokens('Treasure')), ('battlefield', 1))         # gasta so o que faltava


CURIOUS = 'Enchant creature\nEnchanted creature has menace and "Whenever this creature deals combat damage to a player, create a Treasure token." (It is an artifact.)'
MASK = 'Whenever equipped creature deals combat damage to a player, you may draw two cards. If you do, discard a card.\nEquip {1}'
SURGE = ('Destroy target permanent an opponent controls. Its controller reveals cards from the top of their library until they reveal a permanent card that shares '
         'a card type with that permanent. They put that card onto the battlefield and the rest on the bottom of their library in a random order.')


class OddSpellTests(tests_motores.MotorTableTests):
    top_of = LootTableTests.top_of

    def mountains(self, amount):
        for _ in range(amount):
            self.own('Mountain', 'Basic Land \u2014 Mountain', '{T}: Add {R}.')

    def test_magicas_lidas_inteiras(self):
        for text, kinds in (
            ('Lava Coil deals 4 damage to target creature. If that creature would die this turn, exile it instead.', ['damage', 'burn_exile']),
            ("Ozai's Cruelty deals 2 damage to target player. That player discards two cards.", ['damage', 'empty_hit']),
            (SURGE, ['remove', 'redig']), ('Lands you control gain all basic land types until end of turn.\nDraw a card.', ['draw']),
            ('As an additional cost to cast this spell, you may waterbend {4}. (Tap.)\nAll creatures get -2/-2 until end of turn. If this spell\'s additional cost was paid, whenever a creature dies this turn, you gain 1 life.', ['sweep']),
        ):
            info = C.read('Lava Coil' if 'Lava' in text else "Ozai's Cruelty" if 'Ozai' in text else 'Oddity', 'Sorcery', text)
            self.assertEqual(([effect.kind for effect in info.effects], info.unread, info.playable), (kinds, [], True), text)
        blast = C.read('Null Elemental Blast', 'Instant', 'Choose one \u2014\n\u2022 Counter target multicolored spell.\n\u2022 Destroy target multicolored permanent.')
        self.assertTrue(blast.playable)
        self.assertEqual([mode[0].kind for mode in blast.modes], ['counter', 'remove'])
        self.assertTrue(blast.modes[1][0].target.many_colors)

    def test_gatilho_de_quem_veste_vale_a_carta(self):
        self.assertTrue(C.read('Sticky Fingers', 'Enchantment \u2014 Aura', CURIOUS, '{R}').playable)
        self.assertGreater(C.gifts(C.read('Mask', 'Artifact \u2014 Equipment', MASK)), 1)
        self.assertEqual(C.gifts(C.read('Plain', 'Artifact \u2014 Equipment', 'Equipped creature gets +1/+1.\nEquip {1}')), 0)

    def test_equipa_a_mascara_e_compra(self):
        self.lands(self.bot, 1)
        self.own('Bear', 'Creature \u2014 Bear', power='2', toughness='2')
        mask = self.own('Mask', 'Artifact \u2014 Equipment', MASK)
        self.finish()
        from game.models import GameAction
        said = ' '.join(GameAction.objects.filter(game=self.game).values_list('display_text', flat=True))
        self.assertRegex(said, 'gatilho de Mask .*comprou 2 cartas')

    def test_queimadura_exila_e_a_troca_devolve_outra(self):
        self.mountains(2)
        ogre = self.own('Ogre', 'Creature \u2014 Ogre', '', '{3}', '3', '3', gp=self.me, is_tapped=True)
        self.own('Lava Coil', 'Sorcery', 'Lava Coil deals 4 damage to target creature. If that creature would die this turn, exile it instead.', '{1}{R}', zone='hand')
        self.play()
        self.assertEqual(self.zone(ogre), 'exile')

    def test_wild_magic_surge(self):
        self.mountains(2)
        ogre = self.own('Ogre', 'Creature \u2014 Ogre', '', '{6}', '7', '7', gp=self.me, is_tapped=True)
        spell, small = self.top_of(self.me, ('Trick', 'Instant', 'Draw a card.', '{U}'), ('Squirrel', 'Creature \u2014 Squirrel', '', '{G}'))
        self.own('Wild Magic Surge', 'Sorcery', SURGE, '{R}{R}', zone='hand')
        self.play()
        small.refresh_from_db()
        self.assertEqual((self.zone(ogre), small.zone, small.controller_id, self.zone(spell)), ('graveyard', 'battlefield', self.me.id, 'library'))


GOLDSPAN = ('Flying, haste\nWhenever Goldspan Dragon attacks or becomes the target of a spell, create a Treasure token.\n'
            'Treasures you control have "{T}, Sacrifice this artifact: Add two mana of any one color."')
CAVERN = 'This spell costs {X} less to cast, where X is the greatest number of artifacts an opponent controls.\nFlying'
LAELIA = ('Haste\nWhenever Laelia attacks, exile the top card of your library. You may play that card this turn.\n'
          'Whenever one or more cards are put into exile from your library and/or your graveyard, put a +1/+1 counter on Laelia.')
DAREDEVIL = ("When Dire Fleet Daredevil enters, exile target instant or sorcery card from an opponent's graveyard. You may cast it this turn, and mana of any type can be "
             'spent to cast that spell. If that spell would be put into a graveyard, exile it instead.')
CURSE = 'Enchant player\nWhenever enchanted player is attacked, create a Gold token. Each opponent attacking that player does the same.'
NOVELIST = 'Whenever you sacrifice an artifact, put a +1/+1 counter on Crime Novelist and add {R}.'
RAIN = ('When Rain of Riches enters, create two Treasure tokens.\nThe first spell you cast each turn that mana from a Treasure was spent to cast has cascade.')


class PrintTests(OddSpellTests):
    """CASO 432: as cartas dos prints do Matheus."""
    def test_nenhuma_fica_pela_metade(self):
        for name, kind, text in (
            ('Goldspan Dragon', 'Creature \u2014 Dragon', GOLDSPAN), ('Cavern-Hoard Dragon', 'Creature \u2014 Dragon', CAVERN), ('Laelia, the Blade Reforged', 'Creature \u2014 Human', LAELIA),
            ('Dire Fleet Daredevil', 'Creature \u2014 Human Pirate', DAREDEVIL), ('Curse of Opulence', 'Enchantment \u2014 Aura Curse', CURSE),
            ('Crime Novelist', 'Creature \u2014 Goblin', NOVELIST), ('Rain of Riches', 'Enchantment', RAIN),
            ('Break Through the Line', 'Enchantment', "{R}: Target creature with power 2 or less gains haste until end of turn and can't be blocked this turn."),
            ('Guild Artisan', 'Legendary Enchantment \u2014 Background', 'Commander creatures you own have "Whenever this creature attacks a player, if no opponent has more life than that player, you create two Treasure tokens."'),
        ):
            info = C.read(name, kind, text, '{2}{R}')
            self.assertEqual((triggers.still_unread(info), info.playable), ([], True), name)

    def test_goldspan_dobra_o_tesouro_dele_e_so_dele(self):
        from .mana import Wallet
        token = C.parse_effect('Create a Treasure token').token
        for gp in (self.bot, self.me):
            GameObject.objects.create(game=self.game, owner=gp, controller=gp, zone='battlefield', is_token=True, token_name='Treasure', token_type=token['type'],
                                      token_abilities=token['abilities'])
        self.assertEqual(Wallet(self.game, self.bot).capacity, 1)
        self.own('Goldspan Dragon', 'Creature \u2014 Dragon', GOLDSPAN, is_tapped=True)
        self.assertEqual((Wallet(self.game, self.bot).capacity, Wallet(self.game, self.me).capacity), (2, 1))
        self.assertIsNotNone(Wallet(self.game, self.bot).payable_cost('{R}{R}', once=True))

    def test_dragao_mais_barato_com_os_artefatos_do_oponente(self):
        self.mountains(4)
        for number in range(4):
            self.own('Relic %d' % number, 'Artifact', gp=self.me)
        dragon = self.own('Cavern-Hoard Dragon', 'Creature \u2014 Dragon', CAVERN, '{6}{R}{R}', '6', '6', zone='hand')
        self.play()
        self.assertEqual(self.zone(dragon), 'battlefield')

    def test_laelia_cresce_ao_exilar_do_topo(self):
        laelia = self.own('Laelia', 'Creature \u2014 Human', LAELIA, power='2', toughness='2')
        self.finish()
        laelia.refresh_from_db()
        self.assertEqual((laelia.counters or {}).get('+1/+1'), 1)

    def test_daredevil_conjura_do_cemiterio_do_oponente(self):
        self.mountains(4)
        ogre = self.own('Ogre', 'Creature \u2014 Ogre', '', '{3}', '2', '2', gp=self.me, is_tapped=True)
        bolt = self.own('Zap', 'Instant', 'Zap deals 3 damage to target creature.', '{U}', zone='graveyard', gp=self.me)
        self.own('Dire Fleet Daredevil', 'Creature \u2014 Human Pirate', DAREDEVIL, '{1}{R}', '2', '1', zone='hand')
        self.play()
        self.assertEqual((self.zone(bolt), self.zone(ogre)), ('exile', 'graveyard'))

    def test_maldicao_da_ouro_quando_o_amaldicoado_e_atacado(self):
        self.mountains(1)
        self.own('Curse of Opulence', 'Enchantment \u2014 Aura Curse', CURSE, '{R}', zone='hand')
        self.own('Bear', 'Creature \u2014 Bear', power='3', toughness='3')
        self.finish()
        self.assertEqual(self.tokens('Gold'), 1)

    def test_emblema_da_chandra(self):
        from .actor import Actor
        from .brains import brain_for
        from .effects import Applier
        Applier(self.game.id, Actor(self.game.id, self.bot), brain_for('bom'), 'Chandra, Torch of Defiance').run(
            [plunder.E('emblem', how='Whenever you cast a spell, this emblem deals 5 damage to any target')])
        self.mountains(1)
        self.own('Elf', 'Creature \u2014 Elf', '', '{R}', '1', '1', zone='hand')
        before = self.life(self.me)
        self.play()
        self.assertEqual(self.life(self.me), before - 5)

    def test_tibalts_trickery_anula_e_da_outra(self):
        from .instant import respond_to_cast
        self.mountains(2)
        self.own("Tibalt's Trickery", 'Instant', ("Counter target spell. Choose 1, 2, or 3 at random. Its controller mills that many cards, then exiles cards from the top of their library until they "
                 'exile a nonland card with a different name than that spell. They may cast that card without paying its mana cost. Then they put the exiled cards on the bottom of '
                 'their library in a random order.'), '{1}{R}', zone='hand')
        GameObject.objects.filter(game=self.game, owner=self.me, zone='library').delete()
        pile = self.top_of(self.me, *[('Island %d' % n, 'Basic Land \u2014 Island', '', '') for n in range(4)], ('Drake', 'Creature \u2014 Drake', '', '{U}'))
        dragon = self.own('Big Dragon', 'Creature \u2014 Dragon', '', '{9}', '12', '12', gp=self.me)
        said = respond_to_cast(self.game.id, self.me.seat_position, dragon.id)
        self.assertEqual((said or {}).get('with'), "Tibalt's Trickery")
        zones = [self.zone(card) for card in pile]
        self.assertEqual((self.zone(dragon), zones[-1]), ('graveyard', 'exile'))      # pessoa: ela decide se conjura
        self.assertIn(zones.count('graveyard'), (1, 2, 3))
        self.assertEqual(zones.count('graveyard') + zones.count('library'), 4)
