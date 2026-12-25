"""BONUS: leitura dos bonus com texto real das cartas e a conta de poder/resistencia (sem banco)."""
from unittest import TestCase

from engine import bonus as B, stats
from engine.bot import cards as C
from engine.bot.view import Perm, link

AURA, EQUIP, ENCH, ART = 'Enchantment — Aura', 'Artifact — Equipment', 'Enchantment', 'Artifact'
CARDS = {
    'Ethereal Armor': (AURA, 'Enchant creature\nEnchanted creature gets +1/+1 for each enchantment you control and has first strike.', '{W}'),
    'All That Glitters': (AURA, 'Enchant creature\nEnchanted creature gets +1/+1 for each artifact and/or enchantment you control.', '{1}{W}'),
    'Blackblade Reforged': ('Legendary ' + EQUIP, 'Equipped creature gets +1/+1 for each land you control.\nEquip legendary creature {3}\nEquip {7}', '{2}'),
    'Swiftfoot Boots': (EQUIP, "Equipped creature has hexproof and haste. (It can't be the target of spells or abilities your opponents control. "
                               'It can attack and {T} no matter when it came under your control.)\nEquip {1} ({1}: Attach to target creature you control.)', '{2}'),
    'Cranial Plating': (EQUIP, 'Equipped creature gets +1/+0 for each artifact you control.\n{B}{B}: Attach this Equipment to target creature you control.\nEquip {1}', '{2}'),
    'Glorious Anthem': (ENCH, 'Creatures you control get +1/+1.', '{1}{W}{W}'),
    "Vanquisher's Banner": (ART, 'As this artifact enters, choose a creature type.\nCreatures you control of the chosen type get +1/+1.\n'
                                 'Whenever you cast a creature spell of the chosen type, draw a card.', '{5}'),
    'Caged Sun': (ART, 'As this artifact enters, choose a color.\nCreatures you control of the chosen color get +1/+1.\n'
                       "Whenever a land's ability causes you to add one or more mana of the chosen color, add an additional one mana of that color.", '{6}'),
    'Heliod, God of the Sun': ('Legendary Enchantment Creature — God',
                               "Indestructible\nAs long as your devotion to white is less than five, Heliod isn't a creature. (Each {W} in the mana "
                               'costs of permanents you control counts toward your devotion to white.)\nOther creatures you control have vigilance.\n'
                               '{2}{W}{W}: Create a 2/1 white Cleric enchantment creature token.', '{3}{W}', '5', '6'),
    'Xenagos, God of Revels': ('Legendary Enchantment Creature — God',
                               "Indestructible\nAs long as your devotion to red and green is less than seven, Xenagos isn't a creature.\n"
                               'At the beginning of combat on your turn, another target creature you control gains haste and gets +X/+X until end of '
                               "turn, where X is that creature's power.", '{3}{R}{G}', '6', '5'),
    'Death Baron': ('Creature — Zombie Wizard', 'Skeletons you control and other Zombies you control get +1/+1 and have deathtouch. (Any amount of '
                                                'damage they deal to a creature is enough to destroy it.)', '{1}{B}{B}', '2', '2'),
    'Elesh Norn, Grand Cenobite': ('Legendary Creature — Phyrexian Praetor',
                                   'Vigilance\nOther creatures you control get +2/+2.\nCreatures your opponents control get -2/-2.', '{5}{W}{W}', '4', '7'),
    "Kenrith's Transformation": (AURA, 'Enchant creature\nWhen this Aura enters, draw a card.\nEnchanted creature loses all abilities and is a green Elk '
                                       'creature with base power and toughness 3/3. (It loses all other card types and creature types.)', '{1}{G}'),
    'Song of the Dryads': (AURA, 'Enchant permanent\nEnchanted permanent is a colorless Forest land.', '{2}{G}'),
    'Mantle of the Ancients': (AURA, 'Enchant creature you control\nWhen this Aura enters, return any number of target Aura and/or Equipment cards from '
                                     'your graveyard to the battlefield attached to enchanted creature.\nEnchanted creature gets +1/+1 for each Aura and '
                                     'Equipment attached to it.', '{3}{W}{W}'),
    'Jodah, the Unifier': ('Legendary Creature — Human Wizard',
                           'Legendary creatures you control get +X/+X, where X is the number of legendary creatures you control.', '{W}{U}{B}{R}{G}', '5', '5'),
    'Coat of Arms': (ART, 'Each creature gets +1/+1 for each other creature on the battlefield that shares at least one creature type with it. '
                          '(For example, if two Goblin Warriors and a Goblin Shaman are on the battlefield, each gets +2/+2.)', '{5}'),
    'Tarmogoyf': ('Creature — Lhurgoyf', "Tarmogoyf's power is equal to the number of card types among cards in all graveyards and its toughness is "
                                         'equal to that number plus 1.', '{1}{G}', '*', '1+*'),
    'Tendershoot Dryad': ('Creature — Dryad', "Ascend (If you control ten or more permanents, you get the city's blessing for the rest of the game.)\n"
                                              'At the beginning of each upkeep, create a 1/1 green Saproling creature token.\n'
                                              "Saprolings you control get +2/+2 as long as you have the city's blessing.", '{4}{G}', '2', '2'),
    'Favorable Winds': (ENCH, 'Creatures you control with flying get +1/+1.', '{1}{U}'),
    'Unwinding': (ENCH, 'Creatures you control get +1/+1 for each creature that died this turn.', '{2}'),
    'Abzan Falconer': ('Creature — Human Soldier', 'Each creature you control with a +1/+1 counter on it gets +0/+1.', '{2}{W}', '2', '3'),
    "Multani, Yavimaya's Avatar": ('Legendary Creature — Elemental Avatar',
                                   'Reach, trample\nMultani gets +1/+1 for each land you control and each land card in your graveyard.', '{4}{G}{G}', '0', '0'),
    "Caretaker's Talent": ('Enchantment — Class', '(Gain the next level as a sorcery to add its ability.)\nWhenever one or more tokens you control enter, '
                                                  'draw a card. This ability triggers only once each turn.\n{W}: Level 2\nWhen this Class becomes level 2, '
                                                  "create a token that's a copy of target token you control.\n{3}{W}: Level 3\n"
                                                  'Creature tokens you control get +2/+2.', '{2}{W}'),
    'Lion Sash': ('Artifact Creature — Equipment Cat', '{W}: Exile target card from a graveyard. If it was a permanent card, put a +1/+1 counter on this '
                                                       'permanent.\nEquipped creature gets +1/+1 for each +1/+1 counter on this Equipment.\nReconfigure {2} '
                                                       "({2}: Attach to target creature you control. While attached, this isn't a creature.)", '{1}{W}', '1', '1'),
    "Runechanter's Pike": (EQUIP, 'Equipped creature has first strike and gets +X/+0, where X is the number of instant and sorcery cards in your graveyard.\nEquip {2}', '{2}'),
    'Thunderfoot Baloth': ('Creature — Beast', 'Trample\nLieutenant — As long as you control your commander, this creature gets +2/+2 and other creatures '
                                               'you control get +2/+2 and have trample.', '{4}{G}{G}', '5', '5'),
    'Colossus Hammer': (EQUIP, 'Equipped creature gets +10/+10 and loses flying.\nEquip {8} ({8}: Attach to target creature you control. Equip only as a sorcery.)', '{1}'),
    'Combat Research': (AURA, 'Enchant creature\nEnchanted creature has "Whenever this creature deals combat damage to a player, draw a card."\n'
                              'As long as enchanted creature is legendary, it gets +1/+1 and has ward {1}.', '{U}'),
    "Commander's Insignia": (ENCH, "Creatures you control get +1/+1 for each time you've cast your commander from the command zone this game.", '{2}{W}{W}'),
    "Heroes' Podium": ('Legendary Artifact', 'Each legendary creature you control gets +1/+1 for each other legendary creature you control.', '{5}'),
    'Kaheera, the Orphanguard': ('Legendary Creature — Cat Beast', "Vigilance\nEach other creature you control that's a Cat, Elemental, Nightmare, Dinosaur, or "
                                                                  'Beast gets +1/+1 and has vigilance.', '{1}{G/W}{G/W}', '3', '2'),
    'Aettir and Priwen': ('Legendary ' + EQUIP, 'Equipped creature has base power and toughness X/X, where X is your life total.\nEquip {5}', '{6}'),
    'Serra Ascendant': ('Creature — Human Monk', 'Lifelink\nAs long as you have 30 or more life, this creature gets +5/+5 and has flying.', '{W}', '1', '1'),
    'Curse': ('Enchantment — Aura Curse', 'Enchant player\nCreatures enchanted player controls get -1/-1.', '{3}{B}{B}'),
    'Bear': ('Creature — Bear', '', '{1}{G}', '2', '2'), 'Goblin': ('Creature — Goblin Warrior', '', '{R}', '1', '1'),
    'Shaman': ('Legendary Creature — Goblin Shaman', '', '{2}{R}', '2', '2'), 'Zombie': ('Creature — Zombie', '', '{1}{B}', '2', '2'),
    'Changeling': ('Creature — Shapeshifter', 'Changeling (This card is every creature type.)', '{1}{G}', '2', '2'),
    'Bird': ('Creature — Bird', 'Flying', '{U}', '1', '1'), 'Saproling': ('Token Creature — Saproling', '', '', '1', '1'),
    'Forest': ('Basic Land — Forest', '({T}: Add {G}.)', ''), 'Rock': (ART, '', '{2}'), 'White': (ENCH, 'x', '{W}{W}{W}{W}'),
}
COLORS = {'Bear': 'G', 'Goblin': 'R', 'Shaman': 'R', 'Zombie': 'B', 'Bird': 'U', 'Changeling': 'G'}


class StatsBase(TestCase):
    def setUp(self):
        self.perms, self.links, self.ctx = [], {}, {}

    def put(self, name, seat=0, on=None, **extra):
        type_line, text, cost, power, toughness = (CARDS[name] + (None, None))[:5]
        info = C.read(name, type_line, text, cost, 3, power, toughness, COLORS.get(name, ''))
        perm = Perm(id='%d' % len(self.perms), name=name, info=info, seat=seat, owner_seat=seat, power=info.power, toughness=info.toughness,
                    keywords=info.keywords, colors=info.colors, is_token=name == 'Saproling', **extra)
        self.perms.append(perm)
        if on is not None:
            self.links[perm.id] = on.id
        return perm

    def run_stats(self, table=None, active=0, **ctx):
        """Refaz a conta do zero, como a mesa faz a cada estado."""
        for perm in self.perms:
            perm.power, perm.toughness, perm.keywords = perm.info.power, perm.info.toughness, perm.info.keywords
            perm.attachments, perm.notes, perm.parts, perm.attached_to = [], [], [], ''
            perm.not_creature = perm.adjusted = False
            perm.unknown = frozenset()
        link(self.perms, self.links)
        base = {'life': {0: 40, 1: 40}, 'hands': {0: 3, 1: 7}, 'alive': (0, 1), 'graves': lambda: [], 'casts': lambda: {0: 2}}
        stats.apply(self.perms, stats.context(table or {}, 4, active, **{**base, **ctx}))

    def size(self, perm):
        return perm.power, perm.toughness


class ReadTests(TestCase):
    def grants(self, name):
        return B.read(name, *CARDS[name][:2]).grants

    def test_todas_as_cartas_do_quadro_tem_a_leitura_esperada(self):
        unread = {name for name in CARDS if any(grant.unread for grant in self.grants(name))}
        self.assertEqual(unread, {'Unwinding', "Caretaker's Talent", 'Curse'})

    def test_gatilho_ativada_e_ate_o_fim_do_turno_nao_sao_bonus_fixo(self):
        for text in ('Whenever this creature attacks, it gets +2/+0 until end of turn.', '{1}{R}: This creature gets +1/+0 until end of turn.',
                     '{2}, {T}: Copy target spell. Activate only if Kitsa\'s power is 3 or greater.',
                     '+1: Target creature becomes a 3/3 Elk until your next turn.',
                     '\u22127: You get an emblem with "Creatures you control get +2/+2 and have flying."',
                     'When this creature dies, create a 1/1 black Rat creature token with "This creature gets +1/+1 for each card."'):
            self.assertEqual(B.read('Kitsa', 'Creature — Otter', text).grants, (), text)

    def test_frase_que_nao_casa_inteira_fica_marcada(self):
        for text in ('Creatures you control get +1/+1 for each creature that died this turn.', 'Equipped creature gets +2/+2 as long as it attacked alone.',
                     'Attacking creatures you control get +1/+0.', 'Enchanted creature gets +X/+X, where X is the sum of their powers.',
                     'Creatures you control get +1/+1 as long as an opponent is winning.'):
            grants = B.read('Teste', 'Enchantment', text).grants
            self.assertEqual([grant.unread for grant in grants], [True], text)


class BotKnowsTests(TestCase):
    """O bot joga a aura que cresce e equipa o que cresce; a que atrapalha ou que ele nao le, nao."""

    def info(self, name):
        type_line, text, cost = CARDS[name][:3]
        return C.read(name, type_line, text, cost, 2, None, None, '')

    def test_aura_contada_e_jogavel(self):
        from engine.bot.brains import Medio
        for name in ('All That Glitters', 'Ethereal Armor', 'Mantle of the Ancients'):
            self.assertTrue(self.info(name).playable, name)
        for name in ('All That Glitters', 'Blackblade Reforged', 'Cranial Plating'):
            # a contagem que o bot le (attach_each) entra no valor da jogada, nao aqui: as duas juntas contariam em dobro
            self.assertTrue(Medio.attach_bonus(self.info(name)) > 0 or self.info(name).attach_each, name)


class AttachStatsTests(StatsBase):
    def test_ethereal_armor_com_cinco_encantamentos(self):
        bear = self.put('Bear')
        self.put('Ethereal Armor', on=bear)
        for _ in range(4):
            self.put('White')
        self.put('White', seat=1)        # o do oponente nao conta
        self.run_stats()
        self.assertEqual(self.size(bear), (7, 7))
        self.assertIn('first strike', bear.keywords)
        self.assertEqual(bear.parts, [('Ethereal Armor', 5, 5, '5 x +1/+1')])

    def test_sem_anexar_nao_soma(self):
        bear = self.put('Bear')
        self.put('Ethereal Armor')
        self.run_stats()
        self.assertEqual((self.size(bear), bear.parts), ((2, 2), []))

    def test_equipamentos_somam_juntos(self):
        bear = self.put('Bear')
        self.put('All That Glitters', on=bear)       # 4 artefatos + 1 encantamento
        self.put('Blackblade Reforged', on=bear)     # 3 terrenos
        self.put('Swiftfoot Boots', on=bear)
        self.put('Cranial Plating', on=bear)         # 4 artefatos
        self.put('Rock')
        for _ in range(3):
            self.put('Forest')
        self.run_stats()
        self.assertEqual(self.size(bear), (2 + 5 + 3 + 4, 2 + 5 + 3))
        self.assertTrue({'haste', 'hexproof'} <= bear.keywords)

    def test_mantle_conta_o_que_esta_preso_e_a_propria_aura(self):
        bear = self.put('Bear')
        self.put('Mantle of the Ancients', on=bear)
        self.put('Swiftfoot Boots', on=bear)
        self.put('Swiftfoot Boots')
        self.run_stats()
        self.assertEqual(self.size(bear), (4, 4))

    def test_perde_voar_com_colossus_hammer(self):
        bird = self.put('Bird')
        self.put('Colossus Hammer', on=bird)
        self.run_stats()
        self.assertEqual((self.size(bird), 'flying' in bird.keywords), ((11, 11), False))

    def test_valor_de_base_trocado_e_depois_as_somas(self):
        baron = self.put('Death Baron')
        zombie = self.put('Zombie', counters={'+1/+1': 2})
        self.put("Kenrith's Transformation", on=zombie)
        self.run_stats()
        self.assertEqual(self.size(zombie), (5, 5))      # 3/3 + dois marcadores; ja nao e Zombie
        self.links.clear()
        self.run_stats()
        self.assertEqual(self.size(zombie), (5, 5))      # 2/2 + dois marcadores + Death Baron
        self.assertIn('deathtouch', zombie.keywords)
        self.put("Kenrith's Transformation", on=baron)   # o Baron perde o texto
        self.run_stats()
        self.assertEqual((self.size(zombie), self.size(baron)), ((4, 4), (3, 3)))

    def test_song_of_the_dryads_e_reconfigurar(self):
        bear, sash = self.put('Bear'), self.put('Lion Sash', counters={'+1/+1': 3})
        self.run_stats()
        self.assertEqual((self.size(sash), sash.is_creature), ((4, 4), True))
        self.links[sash.id] = bear.id
        self.run_stats()
        self.assertEqual((self.size(bear), sash.is_creature), ((5, 5), False))
        self.put('Song of the Dryads', on=bear)
        self.run_stats()
        self.assertFalse(bear.is_creature)

    def test_base_igual_a_vida_e_condicao_da_criatura(self):
        shaman, bear = self.put('Shaman'), self.put('Bear')
        self.put('Aettir and Priwen', on=bear)
        self.put('Combat Research', on=shaman)
        self.run_stats(life={0: 23, 1: 40})
        self.assertEqual((self.size(bear), self.size(shaman)), ((23, 23), (3, 3)))
        self.links = {'3': bear.id}
        self.run_stats()
        self.assertEqual(self.size(bear), (2, 2))        # nao e lendaria

    def test_mana_magicas_no_cemiterio(self):
        bear = self.put('Bear')
        self.put("Runechanter's Pike", on=bear)
        self.run_stats(graves=lambda: [(0, 'instant'), (0, 'sorcery'), (0, 'creature — bear'), (1, 'instant')])
        self.assertEqual((self.size(bear), 'first strike' in bear.keywords), ((4, 2), True))


class FieldStatsTests(StatsBase):
    def test_hino_e_marcadores(self):
        mine, other = self.put('Bear', counters={'+1/+1': 2, '-1/-1': 1, 'marker-red': 4}), self.put('Bear', seat=1)
        self.put('Glorious Anthem')
        self.run_stats()
        self.assertEqual((self.size(mine), self.size(other)), ((4, 4), (2, 2)))
        self.assertEqual([part[0] for part in mine.parts], ['2 marcadores +1/+1', '1 marcador -1/-1', 'Glorious Anthem'])

    def test_elesh_norn_dos_dois_lados(self):
        norn, mine, other = self.put('Elesh Norn, Grand Cenobite'), self.put('Bear'), self.put('Bear', seat=1)
        self.run_stats()
        self.assertEqual([self.size(perm) for perm in (norn, mine, other)], [(4, 7), (4, 4), (0, 0)])

    def test_tipo_escolhido(self):
        goblin, bear, shifter = self.put('Goblin'), self.put('Bear'), self.put('Changeling')
        banner = self.put("Vanquisher's Banner")
        self.run_stats()
        self.assertEqual(goblin.unknown, frozenset(['power', 'toughness']))
        self.assertEqual(goblin.notes, [("Vanquisher's Banner", 'falta escolher o tipo ou a cor')])
        self.assertEqual(stats.asks(banner), 'type')
        self.run_stats({'pt_choice': {banner.id: 'Goblin'}})
        self.assertEqual([self.size(perm) for perm in (goblin, bear, shifter)], [(2, 2), (2, 2), (3, 3)])
        self.assertEqual(goblin.unknown, frozenset())

    def test_cor_escolhida(self):
        goblin, bear = self.put('Goblin'), self.put('Bear')
        sun = self.put('Caged Sun')
        self.run_stats({'pt_choice': {sun.id: 'R'}})
        self.assertEqual((self.size(goblin), self.size(bear)), ((2, 2), (2, 2)))
        self.assertEqual(stats.asks(sun), 'color')

    def test_lendarias(self):
        jodah, shaman, bear = self.put('Jodah, the Unifier'), self.put('Shaman'), self.put('Bear')
        self.run_stats()
        self.assertEqual([self.size(perm) for perm in (jodah, shaman, bear)], [(7, 7), (4, 4), (2, 2)])
        self.put("Heroes' Podium")
        self.run_stats()
        self.assertEqual([self.size(perm) for perm in (jodah, shaman, bear)], [(8, 8), (5, 5), (2, 2)])

    def test_coat_of_arms(self):
        goblin, shaman, shifter, bear = self.put('Goblin'), self.put('Shaman', seat=1), self.put('Changeling'), self.put('Zombie')
        self.put('Coat of Arms')
        self.run_stats()
        self.assertEqual([self.size(perm) for perm in (goblin, shaman, shifter, bear)], [(3, 3), (4, 4), (5, 5), (3, 3)])

    def test_kaheera_e_baloth(self):
        self.put('Kaheera, the Orphanguard')
        baloth, bear = self.put('Thunderfoot Baloth'), self.put('Bear')
        self.run_stats()
        self.assertEqual((self.size(baloth), self.size(bear)), ((6, 6), (2, 2)))
        self.put('Shaman', is_commander=True)
        self.run_stats()
        self.assertEqual((self.size(baloth), self.size(bear), 'trample' in bear.keywords), ((8, 8), (4, 4), True))

    def test_bencao_da_cidade_so_e_certa_com_dez_permanentes(self):
        self.put('Tendershoot Dryad')
        token = self.put('Saproling')
        self.run_stats()
        self.assertTrue(token.unknown)
        for _ in range(8):
            self.put('Forest')
        self.run_stats()
        self.assertEqual((self.size(token), token.unknown), ((3, 3), frozenset()))

    def test_proprias_condicoes_e_contagens(self):
        monk, multani, goyf = self.put('Serra Ascendant'), self.put("Multani, Yavimaya's Avatar"), self.put('Tarmogoyf')
        for _ in range(3):
            self.put('Forest')
        graves = [(0, 'basic land — forest'), (0, 'artifact creature — golem'), (1, 'instant')]
        self.run_stats(graves=lambda: graves)
        self.assertEqual([self.size(perm) for perm in (monk, multani, goyf)], [(6, 6), (4, 4), (4, 5)])
        self.assertTrue('flying' in monk.keywords and not goyf.unknown)
        self.run_stats(life={0: 29, 1: 40}, graves=lambda: graves)
        self.assertEqual(self.size(monk), (1, 1))

    def test_vezes_que_conjurou_o_comandante(self):
        bear = self.put('Bear')
        self.put("Commander's Insignia")
        self.run_stats()
        self.assertEqual(self.size(bear), (4, 4))

    def test_nao_lido_marca_so_quem_pode_ser_alcancado(self):
        mine, other, bird = self.put('Bear'), self.put('Bear', seat=1), self.put('Bird')
        self.put('Unwinding')
        self.run_stats()
        self.assertTrue(mine.unknown and bird.unknown)
        self.assertFalse(other.unknown)
        self.assertEqual(mine.notes, [('Unwinding', 'bônus que a mesa não calcula')])
        self.assertIn('Unwinding', mine.unit().note)

    def test_criaturas_com_voar_e_com_marcador(self):
        bear, bird = self.put('Bear'), self.put('Bird')
        self.put('Favorable Winds')
        self.put('Abzan Falconer')
        self.run_stats({'assist_eot': {'turn': 4, 'cards': {}}})
        self.assertEqual((self.size(bear), self.size(bird)), ((2, 2), (2, 2)))
        bear.counters = {'+1/+1': 1}
        hammer = self.put('Colossus Hammer')
        self.links[hammer.id] = bird.id      # perde voar: o hino dos voadores deixa de valer
        self.run_stats({'assist_eot': {'turn': 4, 'cards': {bear.id: {'kw': ['flying']}}}})
        self.assertEqual((self.size(bear), self.size(bird)), ((4, 5), (11, 11)))

    def test_deus_sem_devocao_nao_e_criatura(self):
        heliod, bear = self.put('Heliod, God of the Sun'), self.put('Bear')
        self.put('Glorious Anthem')      # W de Heliod + WW do hino = 3
        self.run_stats()
        self.assertFalse(heliod.is_creature)
        self.assertNotIn('creature', heliod.types)
        self.assertEqual(stats.shown(heliod, ('5', '6')), {'nc': True})
        self.assertIn('vigilance', bear.keywords)
        self.put('White')
        self.run_stats()
        self.assertEqual((heliod.is_creature, self.size(heliod)), (True, (6, 7)))

    def test_deus_de_duas_cores(self):
        xenagos = self.put('Xenagos, God of Revels')
        self.run_stats()
        self.assertFalse(xenagos.is_creature)
        for _ in range(5):
            self.put('Goblin')
        self.run_stats()
        self.assertTrue(xenagos.is_creature)


class ManualAndTurnTests(StatsBase):
    def test_ate_o_fim_do_turno(self):
        bear = self.put('Bear')
        table = {'assist_eot': {'turn': 4, 'cards': {bear.id: {'p': 3, 't': 3, 'kw': ['trample']}}},
                 'bot': {'pump': {bear.id: {'turn': 4, 'power': 1, 'toughness': 0}}, 'seats': {'0': {'temp': {'turn': 3, 'power': 9}}}}}
        self.run_stats(table)
        self.assertEqual((self.size(bear), 'trample' in bear.keywords), ((6, 5), True))
        table['assist_eot']['turn'] = 3
        table['bot']['pump'][bear.id]['turn'] = 3
        self.run_stats(table)
        self.assertEqual(self.size(bear), (2, 2))

    def test_ajuste_a_mao_soma_por_cima_e_tira_a_duvida(self):
        bear = self.put('Bear')
        self.put('Unwinding')
        table = {'pt_manual': {bear.id: {'p': 1, 't': 1}}}
        self.run_stats(table)
        self.assertEqual((self.size(bear), bear.unknown, bear.adjusted, bear.raw, bear.doubt), ((3, 3), frozenset(), True, (2, 2), True))
        bear.counters = {'+1/+1': 1}
        self.run_stats(table)
        self.assertEqual(self.size(bear), (4, 4))
        self.run_stats({'pt_manual': {bear.id: {'p': 5, 't': 5, 'turn': 3}}})
        self.assertEqual(self.size(bear), (3, 3))        # era do turno passado

    def test_mostrado_so_quando_difere(self):
        bear = self.put('Bear')
        self.run_stats()
        self.assertIsNone(stats.shown(bear, ('2', '2')))
        bear.counters = {'+1/+1': 1}
        self.run_stats()
        self.assertEqual(stats.shown(bear, ('2', '2')),
                         {'p': 3, 't': 3, 'b': [2, 2], 'parts': [['1 marcador +1/+1', 1, 1, 'marcador']]})
