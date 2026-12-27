"""BOT (frente bot-cartas, rodada 4): leitura e aplicacao das cartas novas, com texto Oracle de carta real.

O texto de cada carta em REAL veio do banco de cartas (o custo foi passado para verde, como nos outros
testes do bot, para o deck de teste conseguir pagar). O que cada teste confere e o que a carta faz NA MESA.
"""
import random
from unittest import mock

from django.test import SimpleTestCase

from game.models import GameAction, GameObject

from . import brains, triggers, turn
from . import cards as C
from . import effects as E
from .tests import BotTableBase, make_card
from .view import read_table

REAL = {
    'Counterspell': ('Instant', '{G}{G}',
        'Counter target spell.',
        None, None, ''),
    'Negate': ('Instant', '{1}{G}',
        'Counter target noncreature spell.',
        None, None, ''),
    'Swan Song': ('Instant', '{G}',
        'Counter target enchantment, instant, or sorcery spell. Its controller creates a 2/2 blue Bird creature token with flying.',
        None, None, ''),
    "An Offer You Can't Refuse": ('Instant', '{G}',
        'Counter target noncreature spell. Its controller creates two Treasure tokens. (They\'re artifacts with "{T}, Sacrifice this token: Add one mana of any color.")',
        None, None, ''),
    'Mana Leak': ('Instant', '{1}{G}',
        'Counter target spell unless its controller pays {3}.',
        None, None, ''),
    'Spell Pierce': ('Instant', '{G}',
        'Counter target noncreature spell unless its controller pays {2}.',
        None, None, ''),
    'Force of Negation': ('Instant', '{1}{G}{G}',
        "If it's not your turn, you may exile a blue card from your hand rather than pay this spell's mana cost.\nCounter target noncreature spell. If that spell is countered this way, exile it instead of putting it into its owner's graveyard.",
        None, None, ''),
    'Fierce Guardianship': ('Instant', '{2}{G}',
        'If you control a commander, you may cast this spell without paying its mana cost.\nCounter target noncreature spell.',
        None, None, ''),
    'Mental Misstep': ('Instant', '{G}',
        '({U/P} can be paid with either {U} or 2 life.)\nCounter target spell with mana value 1.',
        None, None, ''),
    'Pyroblast': ('Instant', '{G}',
        "Choose one —\n• Counter target spell if it's blue.\n• Destroy target permanent if it's blue.",
        None, None, ''),
    'Red Elemental Blast': ('Instant', '{G}',
        'Choose one —\n• Counter target blue spell.\n• Destroy target blue permanent.',
        None, None, ''),
    'Arcane Denial': ('Instant', '{1}{G}',
        "Counter target spell. Its controller may draw up to two cards at the beginning of the next turn's upkeep.\nYou draw a card at the beginning of the next turn's upkeep.",
        None, None, ''),
    'Mana Drain': ('Instant', '{G}{G}',
        "Counter target spell. At the beginning of your next main phase, add an amount of {C} equal to that spell's mana value.",
        None, None, ''),
    'Farseek': ('Sorcery', '{1}{G}',
        'Search your library for a Plains, Island, Swamp, or Mountain card, put it onto the battlefield tapped, then shuffle.',
        None, None, ''),
    'Demonic Tutor': ('Sorcery', '{1}{G}',
        'Search your library for a card, put that card into your hand, then shuffle.',
        None, None, ''),
    'Vampiric Tutor': ('Instant', '{G}',
        'Search your library for a card, then shuffle and put that card on top. You lose 2 life.',
        None, None, ''),
    'Enlightened Tutor': ('Instant', '{G}',
        'Search your library for an artifact or enchantment card, reveal it, then shuffle and put that card on top.',
        None, None, ''),
    'Worldly Tutor': ('Instant', '{G}',
        'Search your library for a creature card, reveal it, then shuffle and put the card on top.',
        None, None, ''),
    'Fabricate': ('Sorcery', '{2}{G}',
        'Search your library for an artifact card, reveal it, put it into your hand, then shuffle.',
        None, None, ''),
    'Open the Armory': ('Sorcery', '{1}{G}',
        'Search your library for an Aura or Equipment card, reveal it, put it into your hand, then shuffle.',
        None, None, ''),
    'Crop Rotation': ('Instant', '{G}',
        'As an additional cost to cast this spell, sacrifice a land.\nSearch your library for a land card, put that card onto the battlefield, then shuffle.',
        None, None, ''),
    'Entomb': ('Instant', '{G}',
        'Search your library for a card, put that card into your graveyard, then shuffle.',
        None, None, ''),
    'Chord of Calling': ('Instant', '{X}{G}{G}{G}',
        "Convoke (Your creatures can help cast this spell. Each creature you tap while casting this spell pays for {1} or one mana of that creature's color.)\nSearch your library for a creature card with mana value X or less, put it onto the battlefield, then shuffle.",
        None, None, ''),
    "Green Sun's Zenith": ('Sorcery', '{X}{G}',
        "Search your library for a green creature card with mana value X or less, put it onto the battlefield, then shuffle. Shuffle Green Sun's Zenith into its owner's library.",
        None, None, ''),
    'Gamble': ('Sorcery', '{G}',
        'Search your library for a card, put that card into your hand, discard a card at random, then shuffle.',
        None, None, ''),
    'Village Rites': ('Instant', '{G}',
        'As an additional cost to cast this spell, sacrifice a creature.\nDraw two cards.',
        None, None, ''),
    'Deadly Dispute': ('Instant', '{1}{G}',
        'As an additional cost to cast this spell, sacrifice an artifact or creature.\nDraw two cards and create a Treasure token. (It\'s an artifact with "{T}, Sacrifice this token: Add one mana of any color.")',
        None, None, ''),
    'Big Score': ('Instant', '{3}{G}',
        'As an additional cost to cast this spell, discard a card.\nDraw two cards and create two Treasure tokens. (They\'re artifacts with "{T}, Sacrifice this token: Add one mana of any color.")',
        None, None, ''),
    'Demand Answers': ('Instant', '{1}{G}',
        'As an additional cost to cast this spell, sacrifice an artifact or discard a card.\nDraw two cards.',
        None, None, ''),
    'Bitter Triumph': ('Instant', '{1}{G}',
        'As an additional cost to cast this spell, discard a card or pay 3 life.\nDestroy target creature or planeswalker.',
        None, None, ''),
    'Harrow': ('Instant', '{2}{G}',
        'As an additional cost to cast this spell, sacrifice a land.\nSearch your library for up to two basic land cards, put them onto the battlefield, then shuffle.',
        None, None, ''),
    'Diabolic Intent': ('Sorcery', '{1}{G}',
        'As an additional cost to cast this spell, sacrifice a creature.\nSearch your library for a card, put that card into your hand, then shuffle.',
        None, None, ''),
    'Preordain': ('Sorcery', '{G}',
        'Scry 2, then draw a card. (To scry 2, look at the top two cards of your library, then put any number of them on the bottom and the rest on top in any order.)',
        None, None, ''),
    'Opt': ('Instant', '{G}',
        'Scry 1. (Look at the top card of your library. You may put that card on the bottom.)\nDraw a card.',
        None, None, ''),
    'Consider': ('Instant', '{G}',
        'Surveil 1. (Look at the top card of your library. You may put it into your graveyard.)\nDraw a card.',
        None, None, ''),
    'Brainstorm': ('Instant', '{G}',
        'Draw three cards, then put two cards from your hand on top of your library in any order.',
        None, None, ''),
    'Explore': ('Sorcery', '{1}{G}',
        'You may play an additional land this turn.\nDraw a card.',
        None, None, ''),
    'Growth Spiral': ('Instant', '{G}{G}',
        'Draw a card. You may put a land card from your hand onto the battlefield.',
        None, None, ''),
    'Reanimate': ('Sorcery', '{G}',
        "Put target creature card from a graveyard onto the battlefield under your control. You lose life equal to that card's mana value.",
        None, None, ''),
    'Unearth': ('Sorcery', '{G}',
        'Return target creature card with mana value 3 or less from your graveyard to the battlefield.\nCycling {2} ({2}, Discard this card: Draw a card.)',
        None, None, ''),
    'Regrowth': ('Sorcery', '{1}{G}',
        'Return target card from your graveyard to your hand.',
        None, None, ''),
    'Feed the Swarm': ('Sorcery', '{1}{G}',
        "Destroy target creature or enchantment an opponent controls. You lose life equal to that permanent's mana value.",
        None, None, ''),
    'Rapid Hybridization': ('Instant', '{G}',
        "Destroy target creature. It can't be regenerated. That creature's controller creates a 3/3 green Frog Lizard creature token.",
        None, None, ''),
    "Assassin's Trophy": ('Instant', '{G}{G}',
        'Destroy target permanent an opponent controls. Its controller may search their library for a basic land card, put it onto the battlefield, then shuffle.',
        None, None, ''),
    'Deadly Rollick': ('Instant', '{3}{G}',
        'If you control a commander, you may cast this spell without paying its mana cost.\nExile target creature.',
        None, None, ''),
    'Snuff Out': ('Instant', '{3}{G}',
        "If you control a Swamp, you may pay 4 life rather than pay this spell's mana cost.\nDestroy target nonblack creature. It can't be regenerated.",
        None, None, ''),
    "Akroma's Will": ('Instant', '{3}{G}',
        'Choose one. If you control a commander as you cast this spell, you may choose both instead.\n• Creatures you control gain flying, vigilance, and double strike until end of turn.\n• Creatures you control gain lifelink, indestructible, and protection from each color until end of turn.',
        None, None, ''),
    'Austere Command': ('Sorcery', '{4}{G}{G}',
        'Choose two —\n• Destroy all artifacts.\n• Destroy all enchantments.\n• Destroy all creatures with mana value 3 or less.\n• Destroy all creatures with mana value 4 or greater.',
        None, None, ''),
    'Heroic Intervention': ('Instant', '{1}{G}',
        'Permanents you control gain hexproof and indestructible until end of turn.',
        None, None, ''),
    'Flawless Maneuver': ('Instant', '{2}{G}',
        'If you control a commander, you may cast this spell without paying its mana cost.\nCreatures you control gain indestructible until end of turn.',
        None, None, ''),
    'Force of Vigor': ('Instant', '{2}{G}{G}',
        "If it's not your turn, you may exile a green card from your hand rather than pay this spell's mana cost.\nDestroy up to two target artifacts and/or enchantments.",
        None, None, ''),
    'Ruinous Ultimatum': ('Sorcery', '{G}{G}{G}{G}{G}{G}{G}',
        'Destroy all nonland permanents your opponents control.',
        None, None, ''),
    'Evacuation': ('Instant', '{3}{G}{G}',
        "Return all creatures to their owners' hands.",
        None, None, ''),
    'Prey Upon': ('Sorcery', '{G}',
        "Target creature you control fights target creature you don't control. (Each deals damage equal to its power to the other.)",
        None, None, ''),
    'Rabid Bite': ('Sorcery', '{1}{G}',
        "Target creature you control deals damage equal to its power to target creature you don't control.",
        None, None, ''),
    'Shamanic Revelation': ('Sorcery', '{3}{G}{G}',
        'Draw a card for each creature you control.\nFerocious — You gain 4 life for each creature you control with power 4 or greater.',
        None, None, ''),
    'Tear Asunder': ('Instant', '{1}{G}',
        'Kicker {1}{B} (You may pay an additional {1}{B} as you cast this spell.)\nExile target artifact or enchantment. If this spell was kicked, exile target nonland permanent instead.',
        None, None, ''),
    'Into the Flood Maw': ('Instant', '{G}',
        "Gift a tapped Fish (You may promise an opponent a gift as you cast this spell. If you do, they create a tapped 1/1 blue Fish creature token before its other effects.)\nReturn target creature an opponent controls to its owner's hand. If the gift was promised, instead return target nonland permanent an opponent controls to its owner's hand.",
        None, None, ''),
    'Splendid Reclamation': ('Sorcery', '{3}{G}',
        'Return all land cards from your graveyard to the battlefield tapped.',
        None, None, ''),
    'Read the Bones': ('Sorcery', '{2}{G}',
        'Scry 2, then draw two cards. You lose 2 life. (To scry 2, look at the top two cards of your library, then put any number of them on the bottom and the rest on top in any order.)',
        None, None, ''),
    "Sevinne's Reclamation": ('Sorcery', '{2}{G}',
        'Return target permanent card with mana value 3 or less from your graveyard to the battlefield. If this spell was cast from a graveyard, you may copy this spell and may choose a new target for the copy.\nFlashback {4}{W} (You may cast this card from your graveyard for its flashback cost. Then exile it.)',
        None, None, ''),
    'Krosan Grip': ('Instant', '{2}{G}',
        "Split second (As long as this spell is on the stack, players can't cast spells or activate abilities that aren't mana abilities.)\nDestroy target artifact or enchantment.",
        None, None, ''),
    'Fleshbag Marauder': ('Creature — Zombie Warrior', '{2}{G}',
        'When this creature enters, each player sacrifices a creature of their choice.',
        '3', '1', ''),
    'Plaguecrafter': ('Creature — Human Shaman', '{2}{G}',
        "When this creature enters, each player sacrifices a creature or planeswalker of their choice. Each player who can't discards a card.",
        '3', '2', ''),
    "Liliana's Triumph": ('Instant', '{1}{G}',
        'Each opponent sacrifices a creature of their choice. If you control a Liliana planeswalker, each opponent also discards a card.',
        None, None, ''),
    'Diabolic Edict': ('Instant', '{1}{G}',
        'Target player sacrifices a creature of their choice.',
        None, None, ''),
    'Innocent Blood': ('Sorcery', '{G}',
        'Each player sacrifices a creature of their choice.',
        None, None, ''),
    'Retribution of the Meek': ('Sorcery', '{2}{G}',
        "Destroy all creatures with power 4 or greater. They can't be regenerated.",
        None, None, ''),
    'Temple of Plenty': ('Land', '',
        'This land enters tapped.\nWhen this land enters, scry 1. (Look at the top card of your library. You may put that card on the bottom.)\n{T}: Add {G} or {W}.',
        None, None, ''),
    'Chaos Warp': ('Instant', '{2}{G}',
        "The owner of target permanent shuffles it into their library, then reveals the top card of their library. If it's a permanent card, they put it onto the battlefield.",
        None, None, ''),
    "Tamiyo's Safekeeping": ('Instant', '{G}',
        'Target permanent you control gains hexproof and indestructible until end of turn. You gain 2 life. (A permanent with hexproof and indestructible can\'t be the target of spells or abilities your opponents control. Damage and effects that say "destroy" don\'t destroy it.)',
        None, None, ''),
    'Expedite': ('Instant', '{G}',
        'Target creature gains haste until end of turn.\nDraw a card.',
        None, None, ''),
    'Elvish Visionary': ('Creature — Elf Shaman', '{1}{G}',
        'When this creature enters, draw a card.',
        '1', '1', ''),
    'Thoughtcast': ('Sorcery', '{4}{G}',
        'Affinity for artifacts (This spell costs {1} less to cast for each artifact you control.)\nDraw two cards.',
        None, None, ''),
    'Treasure Cruise': ('Sorcery', '{7}{G}',
        'Delve (Each card you exile from your graveyard while casting this spell pays for {1}.)\nDraw three cards.',
        None, None, ''),
    'Sol Ring': ('Artifact', '{1}',
        '{T}: Add {C}{C}.',
        None, None, ''),
    'Bonesplitter': ('Artifact — Equipment', '{1}',
        'Equipped creature gets +2/+0.\nEquip {1}',
        None, None, ''),
    'Grizzly Bears': ('Creature — Bear', '{1}{G}',
        '',
        '2', '2', ''),
    'Craw Wurm': ('Creature — Wurm', '{4}{G}{G}',
        '',
        '6', '4', ''),
    'Hill Giant': ('Creature — Giant', '{3}{G}',
        '',
        '3', '3', ''),
    'Pacifism': ('Enchantment — Aura', '{1}{G}',
        "Enchant creature\nEnchanted creature can't attack or block.",
        None, None, ''),
    'Eternal Witness': ('Creature — Human Shaman', '{1}{G}{G}',
        'When this creature enters, you may return target card from your graveyard to your hand.',
        '2', '1', ''),
    'Sakura-Tribe Elder': ('Creature — Snake Shaman', '{1}{G}',
        'Sacrifice this creature: Search your library for a basic land card, put that card onto the battlefield tapped, then shuffle.',
        '1', '1', ''),
    'Wood Elves': ('Creature — Elf Scout', '{2}{G}',
        'When this creature enters, search your library for a Forest card, put that card onto the battlefield, then shuffle.',
        '1', '1', ''),
    'Llanowar Elves': ('Creature — Elf Druid', '{G}',
        '{T}: Add {G}.',
        '1', '1', ''),
    "Night's Whisper": ('Sorcery', '{1}{G}',
        'You draw two cards and lose 2 life.',
        None, None, ''),
    'Sign in Blood': ('Sorcery', '{G}{G}',
        'Target player draws two cards and loses 2 life.',
        None, None, ''),
    'Cultivate': ('Sorcery', '{2}{G}',
        'Search your library for up to two basic land cards, reveal those cards, put one onto the battlefield tapped and the other into your hand, then shuffle.',
        None, None, ''),
    "Kodama's Reach": ('Sorcery — Arcane', '{2}{G}',
        'Search your library for up to two basic land cards, reveal those cards, put one onto the battlefield tapped and the other into your hand, then shuffle.',
        None, None, ''),
    "Altar's Reap": ('Instant', '{1}{G}',
        'As an additional cost to cast this spell, sacrifice a creature.\nDraw two cards.',
        None, None, ''),
    'Thrill of Possibility': ('Instant', '{1}{G}',
        'As an additional cost to cast this spell, discard a card.\nDraw two cards.',
        None, None, ''),
    'Collective Resistance': ('Instant', '{1}{G}',
        'Escalate {G} (Pay this cost for each mode chosen beyond the first.)\nChoose one or more —\n• Destroy target artifact.\n• Destroy target enchantment.\n• Target creature gains hexproof and indestructible until end of turn.',
        None, None, ''),
    'Life from the Loam': ('Sorcery', '{1}{G}',
        'Return up to three target land cards from your graveyard to your hand.\nDredge 3 (If you would draw a card, you may mill three cards instead. If you do, return this card from your graveyard to your hand.)',
        None, None, ''),
    'Mystical Tutor': ('Instant', '{G}',
        'Search your library for an instant or sorcery card, reveal it, then shuffle and put that card on top.',
        None, None, ''),
    'Cyclonic Rift': ('Instant', '{1}{G}',
        'Return target nonland permanent you don\'t control to its owner\'s hand.\nOverload {6}{U} (You may cast this spell for its overload cost. If you do, change "target" in its text to "each.")',
        None, None, ''),
    'Return to Nature': ('Instant', '{1}{G}',
        'Choose one —\n• Destroy target artifact.\n• Destroy target enchantment.\n• Exile target card from a graveyard.',
        None, None, ''),
    'Disenchant': ('Instant', '{1}{G}',
        'Destroy target artifact or enchantment.',
        None, None, ''),
    'Beast Within': ('Instant', '{2}{G}',
        'Destroy target permanent. Its controller creates a 3/3 green Beast creature token.',
        None, None, ''),
    'Toxic Deluge': ('Sorcery', '{2}{G}',
        'As an additional cost to cast this spell, pay X life.\nAll creatures get -X/-X until end of turn.',
        None, None, ''),
    'Windfall': ('Sorcery', '{2}{G}',
        'Each player discards their hand, then draws cards equal to the greatest number of cards a player discarded this way.',
        None, None, ''),
    'Wheel of Fortune': ('Sorcery', '{2}{G}',
        'Each player discards their hand, then draws seven cards.',
        None, None, ''),
}


def read(name):
    type_line, cost, text, power, toughness, loyalty = REAL[name]
    cmc = sum(int(symbol) if symbol.isdigit() else 0 if symbol == 'X' else 1 for symbol in C.re.findall(r'\{([^}]+)\}', cost))
    return C.read(name, type_line, text, cost, cmc, power, toughness, 'G', loyalty=loyalty)


def kinds(effects):
    return [effect.kind for effect in effects]


class NewReadingTests(SimpleTestCase):
    def test_anulacao_e_lida_com_o_filtro_e_fica_para_o_cerebro(self):
        plain = read('Counterspell')
        self.assertEqual(kinds(plain.effects), ['counter'])
        self.assertEqual(plain.effects[0].role, 'counter')
        self.assertEqual(plain.reactive, 'counter')
        self.assertFalse(plain.playable)
        self.assertEqual(plain.why_not, 'anulação: só sai em resposta')
        self.assertEqual(plain.unread, [])
        negate = read('Negate').effects[0]
        self.assertEqual(negate.target.exclude, ('creature',))
        swan = read('Swan Song').effects[0]
        self.assertEqual(swan.target.types, ('enchantment', 'instant', 'sorcery'))
        self.assertEqual([(rider.kind, rider.on, rider.token['name']) for rider in swan.riders], [('tokens', 'controller', 'Bird')])
        offer = read("An Offer You Can't Refuse").effects[0]
        self.assertEqual((offer.riders[0].token['name'], offer.riders[0].token['count']), ('Treasure', 2))
        leak = read('Mana Leak').effects[0]
        self.assertEqual((leak.how, leak.amount), ('unless', 3))
        pierce = read('Spell Pierce').effects[0]
        self.assertEqual((pierce.how, pierce.amount, pierce.target.exclude), ('unless', 2, ('creature',)))
        force = read('Force of Negation')
        self.assertEqual(force.unread, [])                  # o custo alternativo o bot nunca usa: paga o impresso
        self.assertEqual(force.effects[0].to, 'exile')
        self.assertEqual(read('Fierce Guardianship').unread, [])
        misstep = read('Mental Misstep').effects[0]
        self.assertEqual((misstep.target.mv_min, misstep.target.mv_max), (1, 1))
        blast = read('Red Elemental Blast')
        self.assertEqual([kinds(mode) for mode in blast.modes], [['counter'], ['remove']])
        self.assertEqual(blast.modes[0][0].target.colors, ('U',))
        self.assertEqual(blast.modes[1][0].target.colors, ('U',))
        self.assertTrue(blast.playable)                     # o modo de destruir serve na fase principal
        pyro = read('Pyroblast')
        self.assertEqual(pyro.modes[0][0].target.colors, ('U',))
        self.assertEqual(pyro.modes[1][0].target.colors, ('U',))

    def test_anulacao_com_frase_que_o_bot_nao_sabe_continua_de_fora(self):
        for name in ('Arcane Denial', 'Mana Drain'):
            info = read(name)
            self.assertFalse(info.playable, name)
            self.assertTrue(info.unread, name)
            self.assertEqual(info.why_not, 'anulação: só sai em resposta')

    def test_o_filtro_da_anulacao_confere_a_magica(self):
        bears, bolt = read('Grizzly Bears'), read('Thrill of Possibility')
        self.assertTrue(C.spell_matches(read('Counterspell').effects[0].target, bears))
        self.assertFalse(C.spell_matches(read('Negate').effects[0].target, bears))
        self.assertTrue(C.spell_matches(read('Negate').effects[0].target, bolt))
        self.assertFalse(C.spell_matches(read('Swan Song').effects[0].target, bears))
        self.assertFalse(C.spell_matches(read('Mental Misstep').effects[0].target, bears))       # valor de mana 2
        self.assertTrue(C.spell_matches(read('Mental Misstep').effects[0].target, read('Sol Ring')))
        self.assertFalse(C.spell_matches(read('Red Elemental Blast').modes[0][0].target, bears))  # verde, nao azul

    def test_cerebro_liga_a_anulacao_por_uma_linha(self):
        C._cache.clear()
        with mock.patch.object(C, 'REACTIVE_READY', frozenset(['counter'])):
            self.assertTrue(read('Counterspell').playable)
            self.assertFalse(read('Mana Drain').playable)
        C._cache.clear()
        self.assertFalse(read('Counterspell').playable)

    def test_tutores(self):
        expected = {
            'Demonic Tutor': ('hand', '', (), ()),
            'Vampiric Tutor': ('top', '', (), ()),
            'Enlightened Tutor': ('top', 'reveal', ('artifact', 'enchantment'), ()),
            'Worldly Tutor': ('top', 'reveal', ('creature',), ()),
            'Mystical Tutor': ('top', 'reveal', ('instant', 'sorcery'), ()),
            'Fabricate': ('hand', 'reveal', ('artifact',), ()),
            'Open the Armory': ('hand', 'reveal', (), ('Aura', 'Equipment')),
            'Entomb': ('graveyard', '', (), ()),
        }
        for name, (to, how, types, subtypes) in expected.items():
            info = read(name)
            self.assertTrue(info.playable, name)
            effect = info.effects[0]
            self.assertEqual((effect.kind, effect.role, effect.amount, effect.to, effect.how, effect.target.types,
                              effect.target.subtypes), ('tutor', 'tutor', 1, to, how, types, subtypes), name)
        self.assertEqual(kinds(read('Vampiric Tutor').effects), ['tutor', 'lose'])
        chord = read('Chord of Calling')
        self.assertTrue(chord.playable and chord.x_count == 1)
        self.assertEqual(chord.effects[0].target.mv_max, C.X_MARK)
        self.assertEqual(C.with_x(chord, 3).effects[0].target.mv_max, 3)
        zenith = read("Green Sun's Zenith")
        self.assertEqual(kinds(zenith.effects), ['tutor', 'shuffle_self'])
        self.assertEqual(zenith.effects[0].target.colors, ('G',))
        self.assertFalse(read('Gamble').playable)           # "discard a card at random": o bot nao le

    def test_rampa(self):
        farseek = read('Farseek').effects[0]
        self.assertEqual((farseek.kind, farseek.how, farseek.to, farseek.tapped, farseek.land_types),
                         ('fetch', 'typed', 'battlefield', True, ('Plains', 'Island', 'Swamp', 'Mountain')))
        self.assertEqual([(e.kind, e.how) for e in read('Explore').effects], [('extra_land', 'drop'), ('draw', '')])
        self.assertEqual([(e.kind, e.how) for e in read('Growth Spiral').effects], [('draw', ''), ('extra_land', 'put')])
        harrow = read('Harrow')
        self.assertEqual(kinds(harrow.effects), ['sacrifice', 'fetch'])
        self.assertTrue(harrow.effects[0].cost)
        self.assertEqual(harrow.effects[0].target.types, ('land',))
        rotation = read('Crop Rotation')
        self.assertEqual([(e.kind, e.to) for e in rotation.effects], [('sacrifice', ''), ('tutor', 'battlefield')])

    def test_custo_adicional(self):
        rites = read('Village Rites')
        self.assertEqual([(e.kind, e.cost, e.amount) for e in rites.effects], [('sacrifice', True, 1), ('draw', False, 2)])
        self.assertEqual(rites.effects[0].target.controller, 'you')
        dispute = read('Deadly Dispute')
        self.assertEqual(dispute.effects[0].target.types, ('artifact', 'creature'))
        self.assertEqual(kinds(dispute.effects), ['sacrifice', 'draw', 'tokens'])
        score = read('Big Score')
        self.assertEqual([(e.kind, e.cost) for e in score.effects], [('discard', True), ('draw', False), ('tokens', False)])
        answers = read('Demand Answers').effects[0]
        self.assertEqual((answers.kind, answers.cost, kinds(answers.riders)), ('choice', True, ['sacrifice', 'discard']))
        triumph = read('Bitter Triumph')
        self.assertEqual(kinds(triumph.effects[0].riders), ['discard', 'lose'])
        self.assertEqual(triumph.effects[0].riders[1].amount, 3)
        self.assertEqual(triumph.effects[1].kind, 'remove')
        self.assertEqual(kinds(read('Diabolic Intent').effects), ['sacrifice', 'tutor'])
        self.assertEqual(kinds(read('Toxic Deluge').effects), ['deluge'])     # "pay X life": ele escolhe quanta vida (families.py)

    def test_topo_da_biblioteca_e_compra(self):
        self.assertEqual([(e.kind, e.how, e.amount) for e in read('Preordain').effects], [('scry', 'scry', 2), ('draw', '', 1)])
        self.assertEqual([(e.kind, e.how, e.amount) for e in read('Opt').effects], [('scry', 'scry', 1), ('draw', '', 1)])
        self.assertEqual([(e.kind, e.how, e.amount) for e in read('Consider').effects], [('scry', 'surveil', 1), ('draw', '', 1)])
        self.assertEqual([(e.kind, e.amount) for e in read('Read the Bones').effects], [('scry', 2), ('draw', 2), ('lose', 2)])
        self.assertEqual([(e.kind, e.amount) for e in read('Brainstorm').effects], [('draw', 3), ('topdeck', 2)])
        self.assertEqual(read('Preordain').effects[0].role, 'filter')
        self.assertEqual(read('Thoughtcast').unread, [])    # afinidade: o bot paga o custo impresso inteiro
        self.assertEqual(read('Treasure Cruise').unread, [])
        revelation = read('Shamanic Revelation')
        self.assertEqual(revelation.effects[0].count, ('control', 'creature', 0))
        self.assertEqual(kinds(revelation.effects), ['draws', 'counted'])    # Ferocious: 4 de vida por criatura forte

    def test_cemiterio(self):
        reanimate = read('Reanimate').effects[0]
        self.assertEqual((reanimate.kind, reanimate.role, reanimate.to, kinds(reanimate.riders), reanimate.riders[0].how),
                         ('regrow', 'recursion', 'battlefield', ['lose'], 'mv'))
        unearth = read('Unearth').effects[0]
        self.assertEqual((unearth.target.types, unearth.target.mv_max, unearth.to), (('creature',), 3, 'battlefield'))
        regrowth = read('Regrowth').effects[0]
        self.assertEqual((regrowth.kind, regrowth.to, regrowth.target.types), ('regrow', 'hand', ()))
        sevinne = read("Sevinne's Reclamation")
        self.assertTrue(sevinne.playable)
        self.assertEqual(sevinne.effects[0].target.exclude, ('instant', 'sorcery'))
        lands = read('Splendid Reclamation').effects[0]
        self.assertEqual((lands.amount, lands.to, lands.tapped, lands.target.types), (99, 'battlefield', True, ('land',)))
        self.assertEqual(kinds(read('Life from the Loam').effects), ['regrow'])   # Dredge e escolha: ele nunca usa
        witness = read('Eternal Witness')
        self.assertEqual([(e.kind, e.optional) for e in witness.etb], [('regrow', True)])
        self.assertEqual(witness.unread, [])

    def test_remocao_em_mais_formas(self):
        swarm = read('Feed the Swarm').effects[0]
        self.assertEqual((swarm.kind, swarm.target.types, swarm.target.controller, swarm.riders[0].kind, swarm.riders[0].how),
                         ('remove', ('creature', 'enchantment'), 'opp', 'lose', 'mv'))
        frog = read('Rapid Hybridization').effects[0]
        self.assertEqual((frog.riders[0].kind, frog.riders[0].token['name'], frog.riders[0].token['power']),
                         ('tokens', 'Frog Lizard', '3'))
        trophy = read("Assassin's Trophy").effects[0]
        self.assertEqual((trophy.riders[0].kind, trophy.riders[0].tapped), ('fetch', False))
        for name in ('Deadly Rollick', 'Snuff Out', 'Tear Asunder', 'Into the Flood Maw', 'Krosan Grip'):
            info = read(name)
            self.assertTrue(info.playable and not info.unread, name)
            self.assertEqual(kinds(info.effects), ['remove'], name)
        vigor = read('Force of Vigor').effects[0]
        self.assertEqual((vigor.kind, vigor.amount, vigor.target.types), ('remove', 2, ('artifact', 'enchantment')))
        edict = read('Diabolic Edict').effects[0]
        self.assertEqual((edict.kind, edict.role, edict.who, edict.amount, edict.target.types),
                         ('edict', 'removal', 'target', 1, ('creature',)))
        self.assertEqual(read('Innocent Blood').effects[0].who, 'each_player')
        self.assertEqual([(e.kind, e.who) for e in read('Fleshbag Marauder').etb], [('edict', 'each_player')])
        self.assertTrue(read('Plaguecrafter').unread)       # "Each player who can't discards a card": nao le
        self.assertFalse(read("Liliana's Triumph").playable)
        self.assertEqual(kinds(read('Chaos Warp').effects[0].riders), ['warp'])
        self.assertEqual([(e.kind, e.how) for e in read('Prey Upon').effects], [('fight', 'fight')])
        self.assertEqual([(e.kind, e.how) for e in read('Rabid Bite').effects], [('fight', 'bite')])

    def test_limpezas_com_condicao_e_modais(self):
        meek = read('Retribution of the Meek').effects[0]
        self.assertEqual((meek.kind, meek.how, meek.target.types, meek.target.power_min), ('wipe', 'destroy', ('creature',), 4))
        ruin = read('Ruinous Ultimatum').effects[0]
        self.assertEqual((ruin.target.exclude, ruin.target.controller), (('land',), 'opp'))
        self.assertEqual((read('Evacuation').effects[0].kind, read('Evacuation').effects[0].how), ('wipe', 'bounce'))
        austere = read('Austere Command')
        self.assertEqual(len(austere.modes), 6)             # "Choose two": um modo por par
        self.assertTrue(all(kinds(mode) == ['wipe', 'wipe'] for mode in austere.modes))
        self.assertEqual((austere.modes[5][0].target.mv_max, austere.modes[5][1].target.mv_min), (3, 4))
        will = read("Akroma's Will")
        self.assertTrue(will.playable)
        self.assertEqual([(e.kind, e.on, e.keywords) for e in will.modes[0]],
                         [('pump', 'team', ('flying', 'vigilance', 'double strike'))])
        self.assertEqual(len(will.modes), 1)                # "protection from each color": esse modo o bot nao le
        resistance = read('Collective Resistance')
        self.assertEqual([kinds(mode) for mode in resistance.modes], [['remove'], ['remove'], ['protect']])

    def test_protecao_ate_o_fim_do_turno(self):
        heroic = read('Heroic Intervention').effects[0]
        self.assertEqual((heroic.kind, heroic.role, heroic.on, heroic.how, heroic.keywords),
                         ('protect', 'protection', 'team', 'permanents', ('hexproof', 'indestructible')))
        self.assertEqual(read('Flawless Maneuver').unread, [])
        self.assertEqual([(e.kind, e.on) for e in read("Tamiyo's Safekeeping").effects], [('protect', 'target'), ('gain', '')])
        self.assertEqual([(e.kind, e.keywords) for e in read('Expedite').effects], [('pump', ('haste',)), ('draw', ())])

    def test_texto_solto_de_gatilho(self):
        lido = C.read_text('you gain 1 life and draw a card.')
        self.assertTrue(lido.ok)
        self.assertEqual(kinds(lido.effects), ['gain', 'draw'])
        lido = C.read_text('you may draw a card. If you do, discard a card.', name='Teste')
        self.assertFalse(lido.ok)                           # "If you do": nada e aplicado pela metade
        self.assertEqual(lido.unread, ['If you do, discard a card'])
        lido = C.read_text('you may destroy target artifact or enchantment')
        self.assertTrue(lido.ok and lido.effects[0].optional)
        lido = C.read_text('Sol Ring deals 2 damage to any target. (Um lembrete.)', name='Sol Ring')
        self.assertEqual([(e.kind, e.amount, e.to) for e in lido.effects], [('damage', 2, 'any')])
        self.assertFalse(C.read_text('').ok)
        self.assertFalse(C.read_text(None).ok)
        self.assertTrue(C.read_text('Venture into the dungeon.').ok)

    def test_frase_composta_so_vale_se_cada_pedaco_e_lido(self):
        self.assertEqual(kinds(C.parse_sentences(['Draw two cards and create a Treasure token'])[0]), ['draw', 'tokens'])
        self.assertEqual(kinds(C.parse_sentences(['Scry 1, then draw a card'])[0]), ['scry', 'draw'])
        pair, left = C.parse_sentences(['Destroy target artifact and target enchantment'])
        self.assertEqual(([(effect.kind, effect.target.types) for effect in pair], left),
                         ([('remove', ('artifact',)), ('remove', ('enchantment',))], []))
        self.assertEqual(C.parse_sentences(['Draw a card and detain target creature'])[1], ['Draw a card and detain target creature'])
        self.assertEqual(kinds(C.parse_sentences(['Each player discards their hand, then draws seven cards'])[0]), ['wheel'])


# ================================================================ na mesa
class NewEffectTests(BotTableBase):
    """Cada carta e conjurada pelo bot numa partida de verdade; o teste olha a mesa depois."""

    def real(self, gp, name, zone='hand', **extra):
        type_line, cost, text, power, toughness, _ = REAL[name]
        card = make_card(name, type_line, cost, text, power, toughness)
        return GameObject.objects.create(game=self.game, card=card, owner=gp, controller=gp, zone=zone, **extra)

    def start(self, lands=4):
        self.clear(self.bot)
        self.clear(self.me)
        self.lands(self.bot, lands)

    def line(self, name):
        row = GameAction.objects.filter(game=self.game, data__bot=True, data__card=name).order_by('timestamp').first()
        return row.display_text if row else ''

    def row(self, name):
        return GameAction.objects.filter(game=self.game, data__bot=True, data__card=name).order_by('timestamp').first()

    def count(self, gp, zone, **where):
        return GameObject.objects.filter(game=self.game, owner=gp, zone=zone, **where).count()

    def top(self, gp, *objects):
        """Poe estes objetos no topo da biblioteca, nesta ordem, DEPOIS da carta que o bot compra no turno."""
        from django.db.models import F
        blank = GameObject.objects.filter(game=self.game, owner=gp, zone='library').order_by('zone_position').first()
        GameObject.objects.filter(game=self.game, owner=gp, zone='library').update(zone_position=F('zone_position') + 100)
        GameObject.objects.filter(id=blank.id).update(zone_position=0)
        for index, obj in enumerate(objects):
            GameObject.objects.filter(id=obj.id).update(zone='library', zone_position=1 + index)

    # ---- buscar
    def test_tutor_para_a_mao_nao_mostra_a_carta(self):
        self.start(2)
        spell = self.real(self.bot, 'Demonic Tutor')
        before = self.count(self.bot, 'library')
        self.turn_of(self.bot)
        self.run_bot()
        self.assertEqual(self.zone(spell), 'graveyard')
        self.assertIn('buscou uma carta (para a mão)', self.line('Demonic Tutor'))
        self.assertEqual(self.row('Demonic Tutor').data['marks'], [])
        # saiu da biblioteca a carta comprada no turno (posta por turn_of) e a buscada
        self.assertEqual(self.count(self.bot, 'library'), before - 1)

    def test_tutor_para_o_topo_revela_e_fica_no_topo(self):
        self.start(1)
        spell = self.real(self.bot, 'Enlightened Tutor')
        ring = self.real(self.bot, 'Sol Ring', 'library')
        self.turn_of(self.bot)
        self.run_bot()
        self.assertEqual(self.zone(spell), 'graveyard')
        self.assertIn('buscou Sol Ring e pôs no topo da biblioteca', self.line('Enlightened Tutor'))
        first = GameObject.objects.filter(game=self.game, owner=self.bot, zone='library').order_by('zone_position').first()
        self.assertEqual(first.id, ring.id)

    def test_tutor_sem_carta_que_sirva_nao_e_conjurado(self):
        self.start(1)
        spell = self.real(self.bot, 'Enlightened Tutor')       # nao ha artefato nem encantamento na biblioteca
        self.turn_of(self.bot)
        self.run_bot()
        self.assertEqual(self.zone(spell), 'hand')

    def test_tutor_com_x_poe_a_criatura_em_campo(self):
        self.start(7)
        spell = self.real(self.bot, 'Chord of Calling')
        self.turn_of(self.bot)
        self.run_bot()
        self.assertEqual(self.zone(spell), 'graveyard')
        text = self.line('Chord of Calling')
        self.assertIn('com X = 4', text)
        self.assertIn('buscou Hill Giant (para o campo)', text)
        self.assertEqual(self.count(self.bot, 'battlefield', card__name='Hill Giant'), 1)

    def test_zenite_volta_para_a_biblioteca(self):
        self.start(5)
        spell = self.real(self.bot, "Green Sun's Zenith")
        self.turn_of(self.bot)
        self.run_bot()
        self.assertEqual(self.zone(spell), 'library')
        self.assertIn('(para o campo)', self.line("Green Sun's Zenith"))

    def test_farseek_busca_terreno_com_tipo_que_nao_e_basico(self):
        self.start(2)
        self.real(self.bot, 'Farseek')
        ground = GameObject.objects.create(
            game=self.game, owner=self.bot, controller=self.bot, zone='library',
            card=make_card('Stomping Ground', 'Land — Mountain Forest', '', '({T}: Add {R} or {G}.)'))
        self.turn_of(self.bot)
        self.run_bot()
        self.assertEqual(self.zone(ground), 'battlefield')
        self.assertTrue(GameObject.objects.get(id=ground.id).is_tapped)

    # ---- custo adicional
    def test_custo_de_sacrificar_criatura(self):
        self.start(1)
        spell = self.real(self.bot, 'Village Rites')
        self.turn_of(self.bot)
        self.run_bot()
        self.assertEqual(self.zone(spell), 'hand')              # sem criatura para sacrificar a magica nao sai

    def test_custo_de_sacrificar_criatura_pago(self):
        self.start(1)
        spell = self.real(self.bot, 'Village Rites')
        bears = self.put(self.bot, 'Grizzly Bears', 'battlefield', tapped=True)
        self.turn_of(self.bot)
        self.run_bot()
        self.assertEqual(self.zone(spell), 'graveyard')
        self.assertEqual(self.zone(bears), 'graveyard')
        self.assertIn('sacrificou Grizzly Bears; comprou 2 cartas', self.line('Village Rites'))

    def test_custo_com_escolha_paga_o_que_da(self):
        self.start(2)
        spell = self.real(self.bot, 'Bitter Triumph')
        wurm = self.put(self.me, 'Craw Wurm', 'battlefield')
        self.turn_of(self.bot)
        self.run_bot()
        # a mao fica vazia depois de conjurar: nao ha o que descartar, entao paga 3 de vida
        self.assertEqual(self.zone(spell), 'graveyard')
        self.assertEqual(self.zone(wurm), 'graveyard')
        self.assertEqual(self.life(self.bot), 37)
        self.assertIn('pagou 3 de vida; destruiu Craw Wurm', self.line('Bitter Triumph'))

    def test_harrow_troca_um_terreno_por_dois(self):
        self.start(3)
        self.real(self.bot, 'Harrow')
        self.turn_of(self.bot)
        self.run_bot()
        self.assertIn('sacrificou Forest; buscou Forest, Forest', self.line('Harrow'))
        self.assertEqual(self.count(self.bot, 'battlefield', card__name='Forest'), 4)

    def test_crop_rotation_nao_e_jogada_a_toa(self):
        self.start(3)
        spell = self.real(self.bot, 'Crop Rotation')
        self.turn_of(self.bot)
        self.run_bot()
        self.assertEqual(self.zone(spell), 'hand')              # trocar terreno por terreno nao vale a carta

    # ---- topo da biblioteca
    def test_scry_manda_para_o_fundo_o_que_nao_serve(self):
        self.start(1)
        self.real(self.bot, 'Preordain')
        self.turn_of(self.bot)
        denial = self.real(self.bot, 'Arcane Denial', 'library')    # o bot nao joga esta carta
        bears = self.put(self.bot, 'Grizzly Bears', 'library')
        self.top(self.bot, denial, bears)
        self.run_bot()
        self.assertIn('olhou as 2 cartas do topo: 1 para o fundo; comprou 1 carta', self.line('Preordain'))
        self.assertEqual(self.zone(bears), 'hand')
        last = GameObject.objects.filter(game=self.game, owner=self.bot, zone='library').order_by('-zone_position').first()
        self.assertEqual(last.id, denial.id)

    def test_surveil_manda_para_o_cemiterio(self):
        self.start(1)
        self.real(self.bot, 'Consider')
        self.turn_of(self.bot)
        denial = self.real(self.bot, 'Arcane Denial', 'library')
        self.top(self.bot, denial)
        self.run_bot()
        self.assertEqual(self.zone(denial), 'graveyard')
        self.assertIn('olhou a carta do topo: Arcane Denial para o cemitério; comprou 1 carta', self.line('Consider'))

    def test_brainstorm_compra_tres_e_devolve_duas(self):
        self.start(1)
        self.real(self.bot, 'Brainstorm')
        before = self.count(self.bot, 'library')
        self.turn_of(self.bot)
        self.run_bot()
        self.assertIn('comprou 3 cartas; pôs 2 cartas da mão no topo da biblioteca', self.line('Brainstorm'))
        # biblioteca: -1 da compra do turno (carta posta por turn_of, que nao conta no `before`), -3, +2
        self.assertEqual(self.count(self.bot, 'library'), before - 1)

    def test_terreno_com_scry_ao_entrar(self):
        self.start(0)
        temple = self.real(self.bot, 'Temple of Plenty')
        self.turn_of(self.bot)
        denial = self.real(self.bot, 'Arcane Denial', 'library')
        self.top(self.bot, denial)
        self.run_bot()
        self.assertEqual(self.zone(temple), 'battlefield')
        row = GameAction.objects.filter(game=self.game, data__bot=True, data__land=True).first()
        self.assertIn('jogou o terreno Temple of Plenty (entra virado): olhou a carta do topo: 1 para o fundo', row.display_text)
        # e so uma vez: o gatilho nao e aplicado de novo por triggers.py
        self.assertEqual(sum('olhou a carta do topo' in text for text in self.texts(data__bot=True)), 1)

    # ---- terreno a mais
    def test_explore_deixa_jogar_dois_terrenos(self):
        self.start(2)
        self.real(self.bot, 'Explore')
        self.put(self.bot, 'Forest', 'hand')
        self.put(self.bot, 'Forest', 'hand')
        self.turn_of(self.bot)
        self.run_bot()
        self.assertIn('pode jogar mais um terreno neste turno; comprou 1 carta', self.line('Explore'))
        self.assertEqual(self.count(self.bot, 'battlefield', card__name='Forest'), 4)
        self.assertEqual(self.state()['seats']['1'].get('extra_land'), 0)

    def test_growth_spiral_poe_terreno_da_mao(self):
        self.start(2)
        self.real(self.bot, 'Growth Spiral')
        self.put(self.bot, 'Forest', 'hand')
        self.put(self.bot, 'Forest', 'hand')
        self.turn_of(self.bot)
        self.run_bot()
        self.assertIn('pôs o terreno Forest em campo', self.line('Growth Spiral'))
        self.assertEqual(self.count(self.bot, 'battlefield', card__name='Forest'), 4)

    # ---- cemiterio
    def test_reanimar_paga_a_vida_e_nunca_se_mata(self):
        self.start(1)
        spell = self.real(self.bot, 'Reanimate')
        wurm = self.put(self.bot, 'Craw Wurm', 'graveyard')
        type(self.bot).objects.filter(id=self.bot.id).update(life=6)
        self.turn_of(self.bot)
        self.run_bot()
        self.assertEqual(self.zone(spell), 'hand')              # Craw Wurm custa 6: com 6 de vida seria a derrota
        type(self.bot).objects.filter(id=self.bot.id).update(life=40)
        self.turn_of(self.bot, 5)
        self.run_bot()
        self.assertEqual(self.zone(wurm), 'battlefield')
        self.assertEqual(self.life(self.bot), 34)
        self.assertIn('devolveu do cemitério para o campo: Craw Wurm; perdeu 6 de vida', self.line('Reanimate'))

    def test_regrowth_devolve_qualquer_carta(self):
        self.start(2)
        self.real(self.bot, 'Regrowth')
        murder = self.put(self.bot, 'Murder', 'graveyard')
        self.turn_of(self.bot)
        self.run_bot()
        self.assertEqual(self.zone(murder), 'hand')
        self.assertIn('devolveu do cemitério para a mão: Murder', self.line('Regrowth'))

    def test_permanente_que_volta_ao_campo_faz_o_que_manda_ao_entrar(self):
        self.start(0)
        visionary = self.put(self.bot, 'Elvish Visionary', 'graveyard')
        self.turn_of(self.bot)
        hand = self.count(self.bot, 'hand')
        effect = C.Effect('regrow', amount=1, target=C.Filter(types=('creature',)), to='battlefield')
        done = E.apply(self.game.id, self.bot.seat_position, [effect], source='Teste', inner=False)
        self.assertEqual(self.zone(visionary), 'battlefield')
        self.assertEqual(self.count(self.bot, 'hand'), hand + 1)
        self.assertEqual(done.parts, ['Elvish Visionary: comprou 1 carta', 'devolveu do cemitério para o campo: Elvish Visionary'])

    # ---- remocao
    def test_edito_no_humano_com_uma_criatura_so(self):
        self.start(2)
        self.real(self.bot, 'Diabolic Edict')
        bears = self.put(self.me, 'Grizzly Bears', 'battlefield')
        self.turn_of(self.bot)
        self.run_bot()
        self.assertEqual(self.zone(bears), 'graveyard')
        self.assertIn('%s sacrificou Grizzly Bears' % self.human.nickname, self.line('Diabolic Edict'))

    def test_edito_no_humano_com_escolha_fica_para_ele(self):
        self.start(2)
        self.real(self.bot, 'Diabolic Edict')
        bears = self.put(self.me, 'Grizzly Bears', 'battlefield')
        wurm = self.put(self.me, 'Craw Wurm', 'battlefield')
        self.turn_of(self.bot)
        self.run_bot()
        self.assertEqual((self.zone(bears), self.zone(wurm)), ('battlefield', 'battlefield'))
        row = self.row('Diabolic Edict')
        self.assertIn('%s precisa sacrificar 1 criatura' % self.human.nickname, row.display_text)
        self.assertEqual(row.data['todo'], ['%s sacrifica 1 criatura (a escolha é dele)' % self.human.nickname])

    def test_fleshbag_marauder_faz_cada_jogador_sacrificar(self):
        self.start(3)
        marauder = self.real(self.bot, 'Fleshbag Marauder')
        bears = self.put(self.me, 'Grizzly Bears', 'battlefield')
        self.turn_of(self.bot)
        self.run_bot()
        self.assertEqual(self.zone(bears), 'graveyard')
        self.assertEqual(self.zone(marauder), 'graveyard')      # a unica criatura do bot e ele mesmo

    def test_luta_mata_sem_perder_a_criatura(self):
        self.start(1)
        self.real(self.bot, 'Prey Upon')
        wurm = self.put(self.bot, 'Craw Wurm', 'battlefield', tapped=True)
        bears = self.put(self.me, 'Grizzly Bears', 'battlefield')
        self.turn_of(self.bot)
        self.run_bot()
        self.assertEqual((self.zone(wurm), self.zone(bears)), ('battlefield', 'graveyard'))
        self.assertIn('Craw Wurm lutou com Grizzly Bears (de %s): morreu Grizzly Bears' % self.human.nickname,
                      self.line('Prey Upon'))

    def test_luta_que_nao_mata_ninguem_fica_na_mao(self):
        self.start(1)
        spell = self.real(self.bot, 'Prey Upon')
        self.put(self.bot, 'Grizzly Bears', 'battlefield', tapped=True)
        self.put(self.me, 'Craw Wurm', 'battlefield')
        self.turn_of(self.bot)
        self.run_bot()
        self.assertEqual(self.zone(spell), 'hand')

    def test_mordida_so_a_minha_da_dano(self):
        self.start(2)
        self.real(self.bot, 'Rabid Bite')
        bears = self.put(self.bot, 'Grizzly Bears', 'battlefield', tapped=True)
        other = self.put(self.me, 'Grizzly Bears', 'battlefield')
        self.turn_of(self.bot)
        self.run_bot()
        self.assertEqual((self.zone(bears), self.zone(other)), ('battlefield', 'graveyard'))

    def test_limpeza_com_condicao_so_pega_quem_passa(self):
        self.start(3)
        self.real(self.bot, 'Retribution of the Meek')
        mine = self.put(self.bot, 'Grizzly Bears', 'battlefield', tapped=True)
        wurms = [self.put(self.me, 'Craw Wurm', 'battlefield') for _ in range(2)]
        bears = self.put(self.me, 'Grizzly Bears', 'battlefield')
        self.turn_of(self.bot)
        self.run_bot()
        self.assertEqual({self.zone(obj) for obj in wurms}, {'graveyard'})
        self.assertEqual((self.zone(mine), self.zone(bears)), ('battlefield', 'battlefield'))

    def test_escolha_dois_usa_o_par_que_rende(self):
        self.start(6)
        self.real(self.bot, 'Austere Command')
        mine = self.put(self.bot, 'Grizzly Bears', 'battlefield', tapped=True)
        wurms = [self.put(self.me, 'Craw Wurm', 'battlefield') for _ in range(2)]
        ring = self.real(self.me, 'Sol Ring', 'battlefield')
        self.turn_of(self.bot)
        self.run_bot()
        self.assertEqual({self.zone(obj) for obj in wurms}, {'graveyard'})
        self.assertEqual(self.zone(ring), 'graveyard')
        self.assertEqual(self.zone(mine), 'battlefield')        # valor de mana 2: fora do modo "4 ou mais"

    def test_ate_dois_alvos(self):
        self.start(4)
        self.real(self.bot, 'Force of Vigor')
        ring = self.real(self.me, 'Sol Ring', 'battlefield')
        axe = self.put(self.me, 'Bonesplitter', 'battlefield')
        self.turn_of(self.bot)
        self.run_bot()
        self.assertEqual((self.zone(ring), self.zone(axe)), ('graveyard', 'graveyard'))

    def test_perde_vida_igual_ao_valor_de_mana_do_alvo(self):
        self.start(2)
        self.real(self.bot, 'Feed the Swarm')
        wurm = self.put(self.me, 'Craw Wurm', 'battlefield')
        self.turn_of(self.bot)
        self.run_bot()
        self.assertEqual(self.zone(wurm), 'graveyard')
        self.assertEqual(self.life(self.bot), 34)

    def test_protecao_sem_ataque_fica_na_mao(self):
        self.start(2)
        spell = self.real(self.bot, 'Heroic Intervention')
        self.put(self.me, 'Craw Wurm', 'battlefield')
        self.turn_of(self.bot)
        self.run_bot()
        self.assertEqual(self.zone(spell), 'hand')

    # ---- texto solto aplicado em nome de um assento (a interface da bot-cerebro)
    def test_aplicar_texto_de_gatilho(self):
        self.start(0)
        self.turn_of(self.bot)
        hand = self.count(self.bot, 'hand')
        lido = C.read_text('you gain 1 life and draw a card.')
        done = E.apply(self.game.id, self.bot.seat_position, lido.effects, source='Gatilho de teste', inner=False)
        self.assertEqual(done.parts, ['ganhou 1 de vida', 'comprou 1 carta'])
        self.assertEqual((self.life(self.bot), self.count(self.bot, 'hand')), (41, hand + 1))
        self.assertEqual((done.todo, done.skipped), ([], []))
        self.assertEqual(GameAction.objects.filter(game=self.game, data__bot=True).count(), 0)   # quem chama escreve a linha
        odd = C.Effect('coisa que nao existe')
        self.assertEqual(E.apply(self.game.id, self.bot.seat_position, [odd], inner=False).skipped, [odd])

    def test_gancho_do_cerebro_escolhe_o_que_buscar(self):
        self.start(0)
        self.turn_of(self.bot)

        class Picky(brains.Medio):
            def tutor_choice(self, view, effect, options):
                return [card for card in options if card.name == 'Craw Wurm'][:1]

        effect = C.read_text('Search your library for a creature card, reveal it, put it into your hand, then shuffle.').effects[0]
        done = E.apply(self.game.id, self.bot.seat_position, [effect], brain=Picky(random.Random(1)), inner=False)
        self.assertEqual(done.parts, ['buscou Craw Wurm (para a mão)'])
        self.assertEqual(self.count(self.bot, 'hand', card__name='Craw Wurm'), 1)


# ==================================================================== bloco 2: permanentes
REAL.update({
    'Simic Growth Chamber': ('Land', '',
        "This land enters tapped.\nWhen this land enters, return a land you control to its owner's hand.\n{T}: Add {G}{U}.",
        None, None, ''),
    'Riveteers Overlook': ('Land', '',
        'When this land enters, sacrifice it. When you do, search your library for a basic Swamp, Mountain, or Forest card, put it onto the battlefield tapped, then shuffle and you gain 1 life.',
        None, None, ''),
    'Foreboding Landscape': ('Land', '',
        '{T}: Add {C}.\n{T}, Sacrifice this land: Search your library for a basic Swamp, Forest, or Island card, put it onto the battlefield tapped, then shuffle.\nCycling {B}{G}{U} ({B}{G}{U}, Discard this card: Draw a card.)',
        None, None, ''),
    'Foreboding Ruins': ('Land', '',
        "As this land enters, you may reveal a Swamp or Mountain card from your hand. If you don't, this land enters tapped.\n{T}: Add {B} or {R}.",
        None, None, ''),
    'Reliquary Tower': ('Land', '',
        'You have no maximum hand size.\n{T}: Add {C}.',
        None, None, ''),
    'Exploration': ('Enchantment', '{G}',
        'You may play an additional land on each of your turns.',
        None, None, ''),
    'Azusa, Lost but Seeking': ('Legendary Creature — Human Monk', '{2}{G}',
        'You may play two additional lands on each of your turns.',
        '1', '2', ''),
    'Cavern of Souls': ('Land', '',
        "As this land enters, choose a creature type.\n{T}: Add {C}.\n{T}: Add one mana of any color. Spend this mana only to cast a creature spell of the chosen type, and that spell can't be countered.",
        None, None, ''),
    'Unclaimed Territory': ('Land', '',
        'As this land enters, choose a creature type.\n{T}: Add {C}.\n{T}: Add one mana of any color. Spend this mana only to cast a creature spell of the chosen type.',
        None, None, ''),
    'Secluded Courtyard': ('Land', '',
        'As this land enters, choose a creature type.\n{T}: Add {C}.\n{T}: Add one mana of any color. Spend this mana only to cast a creature spell of the chosen type or activate an ability of a creature source of the chosen type.',
        None, None, ''),
    'Patchwork Banner': ('Artifact', '{3}',
        'As this artifact enters, choose a creature type.\nCreatures you control of the chosen type get +1/+1.\n{T}: Add one mana of any color.',
        None, None, ''),
    'Adaptive Automaton': ('Artifact Creature — Construct', '{3}',
        'As this creature enters, choose a creature type.\nThis creature is the chosen type in addition to its other types.\nOther creatures you control of the chosen type get +1/+1.',
        '2', '2', ''),
    'Chronicle of Victory': ('Legendary Artifact', '{6}',
        'As Chronicle of Victory enters, choose a creature type.\nCreatures you control of the chosen type get +2/+2 and have first strike and trample.\nWhenever you cast a spell of the chosen type, draw a card.',
        None, None, ''),
    'Sword of Fire and Ice': ('Artifact — Equipment', '{3}',
        'Equipped creature gets +2/+2 and has protection from red and from blue.\nWhenever equipped creature deals combat damage to a player, this Equipment deals 2 damage to any target and you draw a card.\nEquip {2}',
        None, None, ''),
    'All That Glitters': ('Enchantment — Aura', '{1}{G}',
        'Enchant creature\nEnchanted creature gets +1/+1 for each artifact and/or enchantment you control.',
        None, None, ''),
    'Ethereal Armor': ('Enchantment — Aura', '{G}',
        'Enchant creature\nEnchanted creature gets +1/+1 for each enchantment you control and has first strike.',
        None, None, ''),
    'Aqueous Form': ('Enchantment — Aura', '{G}',
        "Enchant creature\nEnchanted creature can't be blocked.\nWhenever enchanted creature attacks, scry 1. (Look at the top card of your library. You may put that card on the bottom.)",
        None, None, ''),
    'Angelic Destiny': ('Enchantment — Aura', '{2}{G}{G}',
        "Enchant creature\nEnchanted creature gets +4/+4, has flying and first strike, and is an Angel in addition to its other types.\nWhen enchanted creature dies, return this card to its owner's hand.",
        None, None, ''),
    'Darksteel Mutation': ('Enchantment — Aura', '{1}{G}',
        'Enchant creature\nEnchanted creature is an Insect artifact creature with base power and toughness 0/1 and has indestructible, and it loses all other abilities, card types, and creature types.',
        None, None, ''),
    "Kenrith's Transformation": ('Enchantment — Aura', '{1}{G}',
        'Enchant creature\nWhen this Aura enters, draw a card.\nEnchanted creature loses all abilities and is a green Elk creature with base power and toughness 3/3. (It loses all other card types and creature types.)',
        None, None, ''),
    'Lignify': ('Kindred Enchantment — Treefolk Aura', '{1}{G}',
        'Enchant creature\nEnchanted creature is a Treefolk with base power and toughness 0/4 and loses all abilities.',
        None, None, ''),
    'Super State': ('Legendary Enchantment — Aura', '{7}',
        'Enchant creature you control\nEnchanted creature has base power and toughness 9/9 and has flying, first strike, trample, and haste.\nWhenever enchanted creature deals combat damage to an opponent, it deals that much damage to each other opponent.',
        None, None, ''),
    'Elvish Mystic': ('Creature — Elf Druid', '{G}',
        '{T}: Add {G}.',
        '1', '1', ''),
    'Llanowar Elves': ('Creature — Elf Druid', '{G}',
        '{T}: Add {G}.',
        '1', '1', ''),
})


class PermanentReadingTests(SimpleTestCase):
    def test_terrenos(self):
        chamber = read('Simic Growth Chamber')
        self.assertEqual((kinds(chamber.etb), chamber.enters_tapped, chamber.mana_amount, chamber.unread),
                         (['bounce_land'], True, 2, []))
        overlook = read('Riveteers Overlook')
        self.assertEqual((kinds(overlook.etb), overlook.unread), (['sac_self', 'fetch', 'gain'], []))
        self.assertEqual((overlook.etb[1].land_types, overlook.etb[1].how, overlook.etb[1].tapped),
                         (('Swamp', 'Mountain', 'Forest'), 'basic', True))
        landscape = read('Foreboding Landscape')
        self.assertEqual((landscape.sac_fetch.land_types, landscape.sac_fetch.how), (('Island', 'Swamp', 'Forest'), 'basic'))
        ruins = read('Foreboding Ruins')
        self.assertEqual((ruins.enters_tapped, ruins.unread), (True, []))     # o bot nunca revela: entra virado

    def test_linhas_fixas(self):
        self.assertTrue(read('Reliquary Tower').no_hand_limit)
        self.assertEqual((read('Exploration').land_drops, read('Exploration').unread), (1, []))
        self.assertEqual(read('Azusa, Lost but Seeking').land_drops, 2)
        odd = C.read('Teste', 'Enchantment', 'You have no maximum hand size as long as you control a Wizard.', '{1}{G}', 2)
        self.assertEqual((odd.no_hand_limit, len(odd.unread)), (False, 1))
        odd = C.read('Teste', 'Enchantment', 'You may play an additional land on each of your turns if you control a Forest.', '{G}', 1)
        self.assertEqual((odd.land_drops, len(odd.unread)), (0, 1))

    def test_tipo_escolhido(self):
        for name in ('Cavern of Souls', 'Unclaimed Territory', 'Secluded Courtyard'):
            land = read(name)
            self.assertEqual((land.chooses_type, [extra.kind for extra in land.extra_mana], land.unread, land.mana_amount),
                             (True, ['tribe'], [], 1), name)
        banner = read('Patchwork Banner')
        self.assertEqual((banner.chooses_type, banner.tribe_power, banner.tribe_toughness, banner.tribe_others, banner.unread),
                         (True, 1, 1, False, []))
        robot = read('Adaptive Automaton')
        self.assertEqual((robot.chooses_type, robot.joins_type, robot.tribe_others, robot.tribe_power, robot.unread),
                         (True, True, True, 1, []))
        chronicle = read('Chronicle of Victory')
        self.assertEqual((chronicle.tribe_power, chronicle.tribe_keywords), (2, ('first strike', 'trample')))
        self.assertEqual(chronicle.unread, ['Whenever you cast a spell of the chosen type, draw a card.'])

    def test_equipamento_com_protecao_conta_o_bonus_e_a_protecao(self):
        sword = read('Sword of Fire and Ice')
        self.assertEqual((sword.attach_power, sword.attach_toughness, sword.equip_cost), (2, 2, '{2}'))
        self.assertNotIn('Equipped creature gets +2/+2 and has protection from red and from blue.', sword.unread)
        self.assertLessEqual({'pro:R', 'pro:U'}, set(sword.attach_keywords))

    def test_auras(self):
        glitter = read('All That Glitters')
        self.assertEqual((glitter.attach_each, glitter.playable), ((1, 1, 'artifact|enchantment'), True))
        armor = read('Ethereal Armor')
        self.assertEqual((armor.attach_each, armor.attach_keywords), ((1, 1, 'enchantment'), ('first strike',)))
        self.assertEqual((read('Aqueous Form').attach_keywords, read('Aqueous Form').playable), (('unblockable',), True))
        destiny = read('Angelic Destiny')
        self.assertEqual((destiny.attach_power, destiny.attach_toughness, destiny.attach_keywords),
                         (4, 4, ('flying', 'first strike')))
        mutation = read('Darksteel Mutation')
        self.assertEqual((mutation.attach_base, mutation.attach_strip, mutation.attach_lock, mutation.attach_pacify,
                          mutation.attach_keywords, mutation.playable, mutation.unread),
                         ((0, 1), True, True, False, ('indestructible',), True, []))
        self.assertEqual((read("Kenrith's Transformation").attach_base, kinds(read("Kenrith's Transformation").etb)),
                         ((3, 3), ['draw']))
        self.assertEqual((read('Lignify').attach_base, read('Lignify').attach_lock), ((0, 4), True))
        state = read('Super State')
        self.assertEqual((state.attach_base, state.attach_strip, state.attach_lock,
                          state.attach_keywords), ((9, 9), False, False, ('flying', 'first strike', 'trample', 'haste')))
        odd = C.read('Teste', 'Enchantment — Aura',
                     'Enchant creature\nEnchanted creature gets +1/+1 for each spell cast this turn.', '{G}', 1)
        self.assertEqual((odd.playable, len(odd.unread)), (False, 1))
        pacifism = C.read('Pacifism', 'Enchantment — Aura', "Enchant creature\nEnchanted creature can't attack or block.", '{1}{G}', 2)
        self.assertEqual((pacifism.attach_lock, pacifism.attach_pacify), (True, True))


class PermanentTableTests(BotTableBase):
    real = NewEffectTests.real
    start = NewEffectTests.start
    line = NewEffectTests.line
    count = NewEffectTests.count

    def land_line(self):
        row = GameAction.objects.filter(game=self.game, data__bot=True, data__land=True).first()
        return row.display_text if row else ''

    def seat_state(self):
        return self.state()['seats'][str(self.bot.seat_position)]

    def elves(self, amount=8):
        card = make_card('Elfo de teste', 'Creature — Elf', '{G}{G}{G}{G}{G}{G}{G}', '', '1', '1')
        for _ in range(amount):
            GameObject.objects.create(game=self.game, card=card, owner=self.bot, controller=self.bot, zone='library',
                                      zone_position=50)

    # ---- terrenos
    def test_terreno_que_devolve_terreno(self):
        self.start(1)
        chamber = self.real(self.bot, 'Simic Growth Chamber')
        self.turn_of(self.bot)
        self.run_bot()
        self.assertEqual(self.zone(chamber), 'battlefield')
        self.assertTrue(GameObject.objects.get(id=chamber.id).is_tapped)
        self.assertIn('jogou o terreno Simic Growth Chamber (entra virado): devolveu o terreno Forest para a mão', self.land_line())
        self.assertEqual(self.count(self.bot, 'battlefield', card__name='Forest'), 0)
        self.assertEqual(self.count(self.bot, 'hand', card__name='Forest'), 1)

    def test_terreno_que_devolve_terreno_nao_e_o_primeiro(self):
        self.start(0)
        chamber = self.real(self.bot, 'Simic Growth Chamber')
        self.turn_of(self.bot)
        self.run_bot()
        self.assertEqual(self.zone(chamber), 'hand')        # sozinho ele devolveria a si mesmo

    def test_terreno_que_se_sacrifica_ao_entrar(self):
        self.start(0)
        overlook = self.real(self.bot, 'Riveteers Overlook')
        self.turn_of(self.bot)
        self.run_bot()
        self.assertEqual(self.zone(overlook), 'graveyard')
        self.assertIn('sacrificou Riveteers Overlook; buscou Forest (para o campo); ganhou 1 de vida', self.land_line())
        forest = GameObject.objects.get(game=self.game, owner=self.bot, zone='battlefield', card__name='Forest')
        self.assertTrue(forest.is_tapped)
        self.assertEqual(self.life(self.bot), 41)

    def test_terreno_que_busca_basico_de_tres_tipos(self):
        self.start(0)
        landscape = self.real(self.bot, 'Foreboding Landscape')
        self.turn_of(self.bot)
        self.run_bot()
        self.assertEqual(self.zone(landscape), 'graveyard')
        self.assertTrue(any('sacrificou Foreboding Landscape e buscou Forest' in text for text in self.texts(data__bot=True)))

    # ---- linhas fixas
    def test_sem_limite_de_mao(self):
        self.start(0)
        self.real(self.bot, 'Reliquary Tower', 'battlefield')
        blank = make_card('Outra em branco', 'Instant', '{G}{G}', 'Counter target spell.')
        for _ in range(9):
            GameObject.objects.create(game=self.game, card=blank, owner=self.bot, controller=self.bot, zone='hand')
        self.turn_of(self.bot)
        self.run_bot()
        self.assertEqual(self.count(self.bot, 'hand'), 10)      # as nove e a comprada: nada descartado
        self.assertFalse(any('descartou' in text for text in self.texts(data__bot=True)))

    def test_terreno_a_mais_todo_turno(self):
        self.start(1)
        self.real(self.bot, 'Exploration', 'battlefield')
        self.put(self.bot, 'Forest', 'hand')
        self.put(self.bot, 'Forest', 'hand')
        self.turn_of(self.bot)
        self.run_bot()
        self.assertEqual(self.count(self.bot, 'battlefield', card__name='Forest'), 3)

    def test_terreno_a_mais_vale_no_turno_em_que_entra(self):
        self.start(1)
        self.real(self.bot, 'Exploration')
        self.put(self.bot, 'Forest', 'hand')
        self.put(self.bot, 'Forest', 'hand')
        self.turn_of(self.bot)
        self.run_bot()
        self.assertEqual(self.count(self.bot, 'battlefield', card__name='Forest'), 3)

    # ---- tipo de criatura escolhido
    def test_cavern_escolhe_o_tipo_mais_comum_do_deck(self):
        self.start(0)
        self.elves()
        cavern = self.real(self.bot, 'Cavern of Souls')
        self.turn_of(self.bot)
        self.run_bot()
        self.assertIn('jogou o terreno Cavern of Souls (tipo escolhido: Elf)', self.land_line())
        self.assertEqual(self.seat_state()['chosen'][str(cavern.id)], 'Elf')

    def test_mana_colorida_da_cavern_so_paga_o_tipo_escolhido(self):
        for tribe, zone in (('Elf', 'battlefield'), ('Goblin', 'hand')):
            with self.subTest(tribe=tribe):
                self.start(0)
                GameObject.objects.filter(game=self.game, owner=self.bot, card__name__in=('Cavern of Souls', 'Llanowar Elves')).delete()
                cavern = self.real(self.bot, 'Cavern of Souls', 'battlefield')
                E.note_choice(self.game.id, self.bot.seat_position, cavern.id, tribe)
                elf = self.real(self.bot, 'Llanowar Elves')
                self.turn_of(self.bot)
                self.run_bot()
                self.assertEqual(self.zone(elf), zone)

    def test_hino_do_tipo_escolhido(self):
        self.start(0)
        banner = self.real(self.bot, 'Patchwork Banner', 'battlefield')
        elf = self.real(self.bot, 'Llanowar Elves', 'battlefield')
        bear = self.put(self.bot, 'Grizzly Bears', 'battlefield')
        view = read_table(self.fresh_game(), me=self.bot.seat_position)
        self.assertEqual((view.perm(str(elf.id)).power, view.perm(str(elf.id)).toughness), (1, 1))     # sem tipo anotado
        E.note_choice(self.game.id, self.bot.seat_position, banner.id, 'Elf')
        view = read_table(self.fresh_game(), me=self.bot.seat_position)
        self.assertEqual((view.perm(str(elf.id)).power, view.perm(str(elf.id)).toughness), (2, 2))
        self.assertEqual((view.perm(str(bear.id)).power, view.perm(str(bear.id)).toughness), (2, 2))

    # ---- auras
    def test_aura_que_tira_as_habilidades_vai_na_criatura_do_oponente(self):
        self.start(2)
        wurm = self.put(self.me, 'Craw Wurm', 'battlefield')
        aura = self.real(self.bot, 'Darksteel Mutation')
        self.turn_of(self.bot)
        self.run_bot()
        self.assertEqual(self.zone(aura), 'battlefield')
        self.assertIn('encantou Craw Wurm', self.line('Darksteel Mutation'))
        perm = read_table(self.fresh_game(), me=self.bot.seat_position).perm(str(wurm.id))
        self.assertEqual((perm.power, perm.toughness, perm.has('indestructible'), perm.locked), (0, 1, True, False))

    def test_aura_que_conta_artefatos_e_encantamentos(self):
        self.start(2)
        elf = self.real(self.bot, 'Llanowar Elves', 'battlefield')
        self.real(self.bot, 'Sol Ring', 'battlefield', is_tapped=True)
        aura = self.real(self.bot, 'All That Glitters')
        self.turn_of(self.bot)
        self.run_bot()
        self.assertEqual(self.zone(aura), 'battlefield')
        perm = read_table(self.fresh_game(), me=self.bot.seat_position).perm(str(elf.id))
        self.assertEqual((perm.power, perm.toughness), (3, 3))      # a propria aura e o Sol Ring

    # ---- a conta e uma so (engine/stats.py): o numero da carta na mesa e o que o bot usa, e nada soma duas vezes
    def shown(self):
        from .view import field_stats
        game = self.fresh_game()
        objects = list(GameObject.objects.filter(game=game).exclude(zone='library').select_related('card'))
        players = [{'seat_position': gp.seat_position, 'life': gp.life, 'is_alive': gp.is_alive} for gp in game.players.all()]
        return field_stats(game, game.table_state, objects, {obj.card_id: obj.card for obj in objects if obj.card_id},
                           {gp.id: gp.seat_position for gp in game.players.all()}, players)

    def size(self, obj):
        perm = read_table(self.fresh_game(), me=self.bot.seat_position).perm(str(obj.id))
        shown = self.shown().get(str(obj.id)) or {}
        if 'p' in shown:
            self.assertEqual((shown['p'], shown['t']), (perm.power, perm.toughness))
        return perm.power, perm.toughness

    def test_escolha_do_bot_aparece_na_mesa_e_a_da_mesa_manda(self):
        self.start(0)
        banner = self.real(self.bot, 'Patchwork Banner', 'battlefield')
        elf = self.real(self.bot, 'Llanowar Elves', 'battlefield')
        bear = self.put(self.bot, 'Grizzly Bears', 'battlefield')
        E.note_choice(self.game.id, self.bot.seat_position, banner.id, 'Elf')
        self.assertEqual(self.shown()[str(banner.id)]['pick'], 'Elf')
        self.assertEqual((self.size(elf), self.size(bear)), ((2, 2), (2, 2)))
        game = self.fresh_game()
        game.table_state = {**game.table_state, 'pt_choice': {str(banner.id): 'Bear'}}
        game.save()
        self.assertEqual((self.size(elf), self.size(bear)), ((1, 1), (3, 3)))

    def test_tipo_escolhido_com_palavras_e_com_quem_vira_do_tipo(self):
        self.start(0)
        elf = self.real(self.bot, 'Llanowar Elves', 'battlefield')
        robots = [self.real(self.bot, 'Adaptive Automaton', 'battlefield') for _ in range(2)]
        for robot in robots:
            E.note_choice(self.game.id, self.bot.seat_position, robot.id, 'Elf')
        self.assertEqual([self.size(obj) for obj in (elf, *robots)], [(3, 3), (3, 3), (3, 3)])   # cada um da +1 aos outros
        chronicle = self.real(self.bot, 'Chronicle of Victory', 'battlefield')
        E.note_choice(self.game.id, self.bot.seat_position, chronicle.id, 'Elf')
        perm = read_table(self.fresh_game(), me=self.bot.seat_position).perm(str(elf.id))
        self.assertEqual((perm.power, perm.toughness, perm.has('first strike'), perm.has('trample')), (5, 5, True, True))

    def test_hino_de_um_tipo_soma_uma_vez_e_da_as_palavras(self):
        self.start(0)
        goblin = GameObject.objects.create(game=self.game, card=make_card('Mons\'s Goblin Raiders', 'Creature — Goblin', '{R}', '', '1', '1'),
                                           owner=self.bot, controller=self.bot, zone='battlefield')
        bear = self.put(self.bot, 'Grizzly Bears', 'battlefield')
        for name, text in (('Goblin Chieftain', 'Haste\nOther Goblin creatures you control get +1/+1 and have haste.'),
                           ('Goblin Warchief', 'Goblin spells you cast cost {1} less to cast.\nGoblins you control have haste.')):
            with self.subTest(name=name):
                lord = GameObject.objects.create(game=self.game, card=make_card(name, 'Creature — Goblin', '{1}{R}{R}', text, '2', '2'),
                                                 owner=self.bot, controller=self.bot, zone='battlefield')
                view = read_table(self.fresh_game(), me=self.bot.seat_position)
                self.assertEqual((self.size(goblin), view.perm(str(goblin.id)).has('haste'), view.perm(str(bear.id)).has('haste')),
                                 ((2, 2) if name == 'Goblin Chieftain' else (1, 1), True, False))
                lord.delete()

    def test_classe_nao_da_palavra_de_um_nivel_que_talvez_nao_valha(self):
        self.start(0)
        bear = self.put(self.bot, 'Grizzly Bears', 'battlefield')
        GameObject.objects.create(
            game=self.game, owner=self.bot, controller=self.bot, zone='battlefield',
            card=make_card('Ninja Teen', 'Enchantment — Class', '{1}{B}', '(Gain the next level as a sorcery to add its ability.)\n'
                           '{1}{B}: Level 2\nCreatures you control get +1/+0 and have menace.'))
        perm = read_table(self.fresh_game(), me=self.bot.seat_position).perm(str(bear.id))
        self.assertEqual((perm.power, perm.has('menace')), (2, False))

    def test_aura_que_muda_a_base_deixa_marcador_e_outra_aura_somarem(self):
        from game.models import Game
        self.start(0)
        wurm = self.put(self.me, 'Craw Wurm', 'battlefield', counters={'+1/+1': 2})
        mutation = self.real(self.bot, 'Darksteel Mutation', 'battlefield')
        glitters = self.real(self.me, 'All That Glitters', 'battlefield')
        game = Game.objects.get(id=self.game.id)
        game.table_state = {**game.table_state, 'attach': {str(mutation.id): str(wurm.id)}}
        game.save()
        self.assertEqual(self.size(wurm), (2, 3))                   # base 0/1 e dois marcadores
        game.table_state = {**game.table_state, 'attach': {str(mutation.id): str(wurm.id), str(glitters.id): str(wurm.id)}}
        game.save()
        # Mais a propria All That Glitters e o Craw Wurm, que a Darksteel Mutation transformou em artefato
        self.assertEqual(self.size(wurm), (4, 5))


# ==================================================================== bloco 3: habilidades ativadas e gatilhos
# (nos custos das habilidades as cores tambem viraram verde, pelo mesmo motivo do custo da carta)
REAL.update({
    'Vampiric Rites': ('Enchantment', '{G}',
        '{1}{G}, Sacrifice a creature: You gain 1 life and draw a card.',
        None, None, ''),
    'Fauna Shaman': ('Creature — Elf Shaman', '{1}{G}',
        '{G}, {T}, Discard a creature card: Search your library for a creature card, reveal it, put it into your hand, then shuffle.',
        '2', '2', ''),
    'Shimmer Dragon': ('Creature — Dragon', '{4}{G}{G}',
        "Flying\nAs long as you control four or more artifacts, this creature has hexproof. (It can't be the target of spells or abilities your opponents control.)\nTap two untapped artifacts you control: Draw a card.",
        '5', '6', ''),
    "Dragon's Hoard": ('Artifact', '{3}',
        'Whenever a Dragon you control enters, put a gold counter on this artifact.\n{T}, Remove a gold counter from this artifact: Draw a card.\n{T}: Add one mana of any color.',
        None, None, ''),
    'Walking Ballista': ('Artifact Creature — Construct', '{X}{X}',
        'This creature enters with X +1/+1 counters on it.\n{4}: Put a +1/+1 counter on this creature.\nRemove a +1/+1 counter from this creature: It deals 1 damage to any target.',
        '0', '0', ''),
    "Bonders' Enclave": ('Land', '',
        '{T}: Add {C}.\n{3}, {T}: Draw a card. Activate only if you control a creature with power 4 or greater.',
        None, None, ''),
    "Rogue's Passage": ('Land', '',
        "{T}: Add {C}.\n{4}, {T}: Target creature can't be blocked this turn.",
        None, None, ''),
    'Krenko, Mob Boss': ('Legendary Creature — Goblin Warrior', '{2}{G}{G}',
        '{T}: Create X 1/1 red Goblin creature tokens, where X is the number of Goblins you control.',
        '3', '3', ''),
    'Mana Vault': ('Artifact', '{1}',
        "This artifact doesn't untap during your untap step.\nAt the beginning of your upkeep, you may pay {4}. If you do, untap this artifact.\nAt the beginning of your draw step, if this artifact is tapped, it deals 1 damage to you.\n{T}: Add {C}{C}{C}.",
        None, None, ''),
    'Banishing Light': ('Enchantment', '{2}{G}',
        'When this enchantment enters, exile target nonland permanent an opponent controls until this enchantment leaves the battlefield.',
        None, None, ''),
    'Impulse': ('Instant', '{1}{G}',
        'Look at the top four cards of your library. Put one of them into your hand and the rest on the bottom of your library in any order.',
        None, None, ''),
    'Grisly Salvage': ('Instant', '{G}{G}',
        'Reveal the top five cards of your library. You may put a creature or land card from among them into your hand. Put the rest into your graveyard.',
        None, None, ''),
    'Craterhoof Behemoth': ('Creature — Beast', '{5}{G}{G}{G}',
        'Haste\nWhen this creature enters, creatures you control gain trample and get +X/+X until end of turn, where X is the number of creatures you control.',
        '5', '5', ''),
    'Gray Merchant of Asphodel': ('Creature — Zombie', '{3}{G}{G}',
        'When this creature enters, each opponent loses X life, where X is your devotion to black. You gain life equal to the life lost this way. (Each {G} in the mana costs of permanents you control counts toward your devotion to black.)',
        '2', '4', ''),
    'Aether Channeler': ('Creature — Human Wizard', '{2}{G}',
        "When this creature enters, choose one —\n• Create a 1/1 white Bird creature token with flying.\n• Return another target nonland permanent to its owner's hand.\n• Draw a card.",
        '2', '1', ''),
    'Contentious Plan': ('Sorcery', '{1}{G}',
        'Proliferate. (Choose any number of permanents and/or players, then give each another counter of each kind already there.)\nDraw a card.',
        None, None, ''),
    'Elvish Archdruid': ('Creature — Elf Druid', '{1}{G}{G}',
        'Other Elf creatures you control get +1/+1.\n{T}: Add {G} for each Elf you control.',
        '2', '2', ''),
    'Burglar Rat': ('Creature — Rat', '{1}{G}',
        'When this creature enters, each opponent discards a card.',
        '1', '1', ''),
    'Springbloom Druid': ('Creature — Elf Druid', '{2}{G}',
        'When this creature enters, you may sacrifice a land. If you do, search your library for up to two basic land cards, put them onto the battlefield tapped, then shuffle.',
        '1', '1', ''),
    "Garruk's Uprising": ('Enchantment', '{2}{G}',
        "When this enchantment enters, if you control a creature with power 4 or greater, draw a card.\nCreatures you control have trample. (Each of those creatures can deal excess combat damage to the player or planeswalker it's attacking.)\nWhenever a creature you control with power 4 or greater enters, draw a card.",
        None, None, ''),
    'Coiling Oracle': ('Creature — Snake Elf Druid', '{G}{G}',
        "When this creature enters, reveal the top card of your library. If it's a land card, put it onto the battlefield. Otherwise, put that card into your hand.",
        '1', '1', ''),
    'Kozilek, Butcher of Truth': ('Legendary Creature — Eldrazi', '{10}',
        'When you cast this spell, draw four cards.\nAnnihilator 4 (Whenever this creature attacks, defending player sacrifices four permanents of their choice.)\nWhen Kozilek is put into a graveyard from anywhere, its owner shuffles their graveyard into their library.',
        '12', '12', ''),
    'Myriad Landscape': ('Land', '',
        'This land enters tapped.\n{T}: Add {C}.\n{2}, {T}, Sacrifice this land: Search your library for up to two basic land cards that share a land type, put them onto the battlefield tapped, then shuffle.',
        None, None, ''),
    'Bojuka Bog': ('Land', '',
        "This land enters tapped.\nWhen this land enters, exile target player's graveyard.\n{T}: Add {G}.",
        None, None, ''),
    'Realmwalker': ('Creature — Shapeshifter', '{2}{G}',
        'Changeling (This card is every creature type.)\nAs this creature enters, choose a creature type.\nYou may look at the top card of your library any time.\nYou may cast creature spells of the chosen type from the top of your library.',
        '2', '3', ''),
    'Steel Overseer': ('Artifact Creature — Construct', '{2}',
        '{T}: Put a +1/+1 counter on each artifact creature you control.',
        '1', '1', ''),
    'Kogla, the Titan Ape': ('Legendary Creature — Ape', '{3}{G}{G}{G}',
        "When Kogla enters, it fights up to one target creature you don't control.\nWhenever Kogla attacks, destroy target artifact or enchantment defending player controls.\n{1}{G}: Return target Human you control to its owner's hand. Kogla gains indestructible until end of turn.",
        '7', '6', ''),
    'Frantic Search': ('Instant', '{2}{G}',
        'Draw two cards, then discard two cards. Untap up to three lands.',
        None, None, ''),
    'Nyx Weaver': ('Enchantment Creature — Spider', '{1}{G}{G}',
        'Reach\nAt the beginning of your upkeep, mill two cards. (Put the top two cards of your library into your graveyard.)\n{1}{G}{G}, Exile this creature: Return target card from your graveyard to your hand.',
        '2', '3', ''),
    'Isolated Watchtower': ('Land', '',
        '{T}: Add {C}.\n{2}, {T}: Scry 1, then you may reveal the top card of your library. If a basic land card is revealed this way, put it onto the battlefield tapped. Activate only if an opponent controls at least two more lands than you.',
        None, None, ''),
    'Thrasios, Triton Hero': ('Legendary Creature — Merfolk Wizard', '{G}{G}',
        "{4}: Scry 1, then reveal the top card of your library. If it's a land card, put it onto the battlefield tapped. Otherwise, draw a card.\nPartner (You can have two commanders if both have partner.)",
        '1', '3', ''),
    'Elvish Piper': ('Creature — Elf Shaman', '{3}{G}',
        '{G}, {T}: You may put a creature card from your hand onto the battlefield.',
        '1', '1', ''),
    'Voltaic Key': ('Artifact', '{1}',
        '{1}, {T}: Untap target artifact.',
        None, None, ''),
    'Incubation Druid': ('Creature — Elf Druid', '{1}{G}',
        '{T}: Add one mana of any type that a land you control could produce. If this creature has a +1/+1 counter on it, add three mana of that type instead.\n{3}{G}{G}: Adapt 3. (If this creature has no +1/+1 counters on it, put three +1/+1 counters on it.)',
        '0', '2', ''),
    'Loran of the Third Path': ('Legendary Creature — Human Artificer', '{2}{G}',
        'Vigilance\nWhen Loran enters, destroy up to one target artifact or enchantment.\n{T}: You and target opponent each draw a card.',
        '2', '1', ''),
    "Sensei's Divining Top": ('Artifact', '{1}',
        "{1}: Look at the top three cards of your library, then put them back in any order.\n{T}: Draw a card, then put this artifact on top of its owner's library.",
        None, None, ''),
    'Castle Locthwain': ('Land', '',
        'This land enters tapped unless you control a Swamp.\n{T}: Add {G}.\n{1}{G}{G}, {T}: Draw a card, then you lose life equal to the number of cards in your hand.',
        None, None, ''),
    'Reanimate': ('Sorcery', '{G}',
        "Put target creature card from a graveyard onto the battlefield under your control. You lose life equal to that card's mana value.",
        None, None, ''),
    'Yahenni, Undying Partisan': ('Legendary Creature — Aetherborn Vampire', '{2}{G}',
        'Haste\nWhenever a creature an opponent controls dies, put a +1/+1 counter on Yahenni.\nSacrifice another creature: Yahenni gains indestructible until end of turn.',
        '2', '2', ''),
    'Academy Ruins': ('Legendary Land', '',
        '{T}: Add {C}.\n{1}{G}, {T}: Put target artifact card from your graveyard on top of your library.',
        None, None, ''),
    'Etherium Sculptor': ('Artifact Creature — Vedalken Artificer', '{1}{G}',
        'Artifact spells you cast cost {1} less to cast.',
        '1', '2', ''),
    'Basalt Monolith': ('Artifact', '{3}',
        "This artifact doesn't untap during your untap step.\n{T}: Add {C}{C}{C}.\n{3}: Untap this artifact.",
        None, None, ''),
    'Lyra Dawnbringer': ('Legendary Creature — Angel', '{3}{G}{G}',
        'Flying\nFirst strike (This creature deals combat damage before creatures without first strike.)\nLifelink (Damage dealt by this creature also causes you to gain that much life.)\nOther Angels you control get +1/+1 and have lifelink.',
        '5', '5', ''),
})


class AbilityReadingTests(SimpleTestCase):
    def ability(self, name, index=0):
        return read(name).abilities[index]

    def test_custos_que_ele_paga(self):
        self.assertEqual([(cost.kind, cost.target.types) for cost in self.ability('Vampiric Rites').costs], [('sacrifice', ('creature',))])
        self.assertEqual([(cost.kind, cost.target.types) for cost in self.ability('Fauna Shaman').costs], [('discard', ('creature',))])
        self.assertEqual([(cost.kind, cost.amount) for cost in self.ability('Shimmer Dragon').costs], [('tap_own', 2)])
        self.assertEqual(self.ability("Dragon's Hoard").remove, ('gold', 1))
        self.assertTrue(self.ability('Nyx Weaver').exile)

    def test_condicao_de_ativar(self):
        need = self.ability("Bonders' Enclave").need
        self.assertEqual((need[0].power_min, need[0].controller, need[1]), (4, 'you', 1))
        odd = C.read('Estranha', 'Artifact', '{T}: Draw a card. Activate only if an opponent has the initiative.', '{2}', 2)
        self.assertEqual(odd.abilities, ())           # condicao que ele nao sabe conferir: nao usa

    def test_efeito_na_propria_carta_sacrificada_nao_e_usado(self):
        odd = C.read('Estranha', 'Creature — Elf', '{1}, Sacrifice this creature: Put a +1/+1 counter on this creature.', '{2}', 2, '1', '1')
        self.assertEqual(odd.abilities, ())

    def test_hino_de_um_grupo(self):
        self.assertEqual([(others, flt.subtypes, power, toughness) for others, flt, power, toughness, _ in read('Elvish Archdruid').lords],
                         [(True, ('Elf',), 1, 1)])
        for text in ('Tapped creatures you control have hexproof.',
                     'Equipped creatures you control get +1/+1.', 'Nonblack creatures get -1/-1.',
                     'Other Elves you control get +1/+1 and have "{T}: Add {G}."'):
            with self.subTest(text=text):
                info = C.read('Estranha', 'Enchantment', text, '{2}', 2)
                self.assertEqual((info.lords, info.unread), ((), [text]))
        # Bonus de quem ataca: vira gatilho de ataque, e so ele
        raid = triggers.read('Estranha', 'Enchantment', 'Attacking creatures you control get +1/+0.')
        self.assertEqual([(ready.trigger.event, ready.effects[0].kind, ready.effects[0].power) for ready in raid], [('attacks', 'charge_up', 1)])
        # Estas a mesa ja soma sozinha (engine/bonus.py): nada sobra para a pessoa
        for text in ('Commander creatures you control get +2/+2.', 'Other Elves you control get +1/+1 as long as you have 30 life.'):
            with self.subTest(text=text):
                self.assertEqual(C.read('Estranha', 'Enchantment', text, '{2}', 2).unread, [])

    def test_entrada_com_condicao_modal_e_troca(self):
        self.assertEqual(read("Garruk's Uprising").etb[0].need[1], 1)
        modal = read('Aether Channeler').etb
        self.assertEqual([effect.kind for effect in modal], ['modal'])
        self.assertEqual([kinds(mode) for mode in modal[0].modes], [['tokens'], ['draw']])      # o modo que ele nao le fica de fora
        trade = read('Springbloom Druid').etb[0]
        self.assertEqual((trade.kind, kinds(trade.riders), trade.optional), ('trade', ['sacrifice', 'fetch'], True))

    def test_it_depois_de_mexer_em_outra_carta_nao_e_a_propria(self):
        self.assertFalse(C.read_text('Destroy target creature. It deals 3 damage to any target.').ok)
        for text in ('Untap target creature you control. Put a +1/+1 counter on it.',
                     'Create a 1/1 white Soldier creature token. Put a +1/+1 counter on it.'):
            with self.subTest(text=text):
                self.assertEqual(C.read_text(text).effects[1].about, 'last')
        self.assertTrue(C.read_text('You gain 2 life. Put a +1/+1 counter on ~.').ok)

    def test_pode_no_meio_do_texto(self):
        piper = read('Elvish Piper').abilities[0].effects[0]
        self.assertEqual((piper.kind, piper.optional), ('cheat', True))
        for text in ('Draw a card. You may discard a card.', 'Draw a card. You may lose 2 life.'):
            self.assertFalse(C.read_text(text).ok)            # "pode" que custa alguma coisa: nao decide sozinho

    def test_so_aplica_o_que_le_inteiro(self):
        for text in ('Look at the top four cards of your library. You may reveal a creature card from among them and put it into your hand.',
                     'You may sacrifice a creature. If you do, take control of the next turn of target player.',
                     'Create X 1/1 green Elf creature tokens, where X is the number of creatures that died this turn.',
                     "Exile target creature until it's your next turn."):
            with self.subTest(text=text):
                self.assertFalse(C.read_text(text).ok)


class AbilityTableTests(BotTableBase):
    """Cada habilidade e usada pelo bot numa partida de verdade; o teste olha a mesa depois."""
    real = NewEffectTests.real
    start = NewEffectTests.start
    line = NewEffectTests.line
    row = NewEffectTests.row
    count = NewEffectTests.count
    top = NewEffectTests.top

    def eager(self):
        """O bot usa toda habilidade que puder pagar: aqui interessa o que ela faz, nao se vale a pena."""
        patcher = mock.patch.object(brains.Brain, 'ability_value', lambda brain, view, play: 1.0)
        patcher.start()
        self.addCleanup(patcher.stop)

    turns = 1

    def play(self, *top):
        """O turno inteiro do bot (com `top` no topo da biblioteca): quem ele atacar nao bloqueia."""
        self.turns += 2
        self.turn_of(self.bot, self.turns)
        # Depois de `top`, cartas que ele nao joga: o que ele comprar no turno nao depende do sorteio
        blank = make_card('Carta em branco', 'Instant', '{G}{G}', 'Counter target spell.')
        self.top(self.bot, *top, *[GameObject.objects.create(game=self.game, card=blank, owner=self.bot, controller=self.bot,
                                                             zone='library', zone_position=1) for _ in range(6)])
        for _ in range(3):
            self.run_bot()
            combat = self.state().get('combat')
            if not combat:
                break
            self.act(self.me, 'bot_block', {'combat_id': combat['id'], 'blocks': {}})

    def used(self, name):
        return [text for text in self.texts(data__bot=True, data__card=name) if ' ativou ' in text]

    def perm(self, obj):
        return read_table(self.fresh_game(), me=self.bot.seat_position).perm(str(obj.id))

    def obj(self, obj):
        return GameObject.objects.get(id=obj.id)

    # ---- custos
    def test_sacrifica_outra_criatura(self):
        self.eager()
        self.start(2)
        rites = self.real(self.bot, 'Vampiric Rites', 'battlefield')
        bear = self.put(self.bot, 'Grizzly Bears', 'battlefield')
        wurm = self.put(self.bot, 'Craw Wurm', 'battlefield')
        hand = self.count(self.bot, 'hand')
        self.play()
        self.assertEqual((self.zone(bear), self.zone(wurm), self.zone(rites)), ('graveyard', 'battlefield', 'battlefield'))
        self.assertEqual(self.count(self.bot, 'hand'), hand + 2)              # a do turno e a da habilidade
        self.assertEqual(self.life(self.bot), 41)
        self.assertIn('Grizzly Bears): ganhou 1 de vida; comprou 1 carta', self.used('Vampiric Rites')[0])
        self.assertEqual(len(self.used('Vampiric Rites')), 1)

    def test_sem_criatura_nao_paga(self):
        self.eager()
        self.start(2)
        self.real(self.bot, 'Vampiric Rites', 'battlefield')
        self.play()
        self.assertEqual(self.used('Vampiric Rites'), [])
        self.assertEqual(self.life(self.bot), 40)

    def test_descarta_so_o_tipo_pedido(self):
        self.eager()
        self.start(1)
        self.real(self.bot, 'Fauna Shaman', 'battlefield')
        wurm = self.put(self.bot, 'Craw Wurm', 'hand')
        murder = self.put(self.bot, 'Murder', 'hand')
        self.put(self.me, 'Craw Wurm', 'battlefield')
        self.play()
        self.assertEqual((self.zone(wurm), self.zone(murder)), ('graveyard', 'hand'))
        self.assertIn('buscou', self.used('Fauna Shaman')[0])

    def test_vira_outros_artefatos(self):
        self.eager()
        self.start(0)
        dragon = self.real(self.bot, 'Shimmer Dragon', 'battlefield')
        rings = [self.real(self.bot, 'Sol Ring', 'battlefield') for _ in range(2)]
        self.play()
        self.assertTrue(all(self.obj(ring).is_tapped for ring in rings))
        self.assertEqual(self.zone(dragon), 'battlefield')
        self.assertIn('comprou 1 carta', self.used('Shimmer Dragon')[0])

    def test_tira_marcador_e_sem_marcador_nao_usa(self):
        self.eager()
        for counters, times, left in (({'gold': 2}, 1, 1), ({}, 0, 0)):
            with self.subTest(counters=counters):
                self.start(0)
                GameAction.objects.filter(game=self.game).delete()
                hoard = self.real(self.bot, "Dragon's Hoard", 'battlefield', counters=counters)
                self.play()
                self.assertEqual(len(self.used("Dragon's Hoard")), times)
                self.assertEqual(int((self.obj(hoard).counters or {}).get('gold', 0)), left)

    def test_ballista_com_o_ultimo_marcador_morre_e_da_o_dano(self):
        self.start(0)
        ballista = self.real(self.bot, 'Walking Ballista', 'battlefield', counters={'+1/+1': 1}, is_tapped=True)
        self.play()
        self.assertEqual(self.zone(ballista), 'battlefield')          # 1 de dano nao vale a criatura
        self.me.life = 1
        self.me.save()
        self.play()
        self.assertEqual(self.zone(ballista), 'graveyard')
        self.assertLessEqual(self.life(self.me), 0)

    def test_exila_a_propria_carta(self):
        self.eager()
        self.start(3)
        weaver = self.real(self.bot, 'Nyx Weaver', 'battlefield')
        wurm = self.put(self.bot, 'Craw Wurm', 'graveyard')
        # a Weaver tritura duas na manutencao: a de turn_of e o Forest; a comprada (Harmonize) ele nao paga com tres terrenos
        self.play(self.put(self.bot, 'Forest', 'library'), self.put(self.bot, 'Harmonize', 'library'))
        self.assertEqual((self.zone(weaver), self.zone(wurm)), ('exile', 'hand'))

    def test_so_ativa_com_a_condicao(self):
        self.eager()
        for name, times in (('Grizzly Bears', 0), ('Craw Wurm', 1)):
            with self.subTest(name=name):
                self.start(3)
                GameAction.objects.filter(game=self.game).delete()
                self.real(self.bot, "Bonders' Enclave", 'battlefield')
                self.put(self.bot, name, 'battlefield')
                self.play()
                self.assertEqual(len(self.used("Bonders' Enclave")), times)

    # ---- antes do combate
    def test_imbloqueavel_antes_de_atacar(self):
        self.start(4)
        self.real(self.bot, "Rogue's Passage", 'battlefield')
        wurm = self.put(self.bot, 'Craw Wurm', 'battlefield')
        self.put(self.me, 'Craw Wurm', 'battlefield')
        self.turn_of(self.bot)
        self.run_bot()
        self.assertIn('Craw Wurm ganha imbloqueável até o fim do turno', self.used("Rogue's Passage")[0])
        self.assertTrue(self.perm(wurm).has('unblockable'))
        combat = self.state().get('combat') or {}
        self.assertTrue(combat or self.life(self.me) < 40)             # e atacou neste mesmo turno

    # ---- efeitos
    def test_krenko_dobra_os_goblins(self):
        self.start(0)
        self.real(self.bot, 'Krenko, Mob Boss', 'battlefield')
        self.put(self.me, 'Craw Wurm', 'battlefield')        # com o Wurm do outro lado ele nao ataca
        self.play()
        self.assertEqual(self.count(self.bot, 'battlefield', token_name='Goblin'), 1)
        GameObject.objects.filter(game=self.game, owner=self.bot).update(is_tapped=False)
        self.play()
        self.assertEqual(self.count(self.bot, 'battlefield', token_name='Goblin'), 3)

    def test_mana_vault_nao_desvira(self):
        self.start(0)
        vault = self.real(self.bot, 'Mana Vault', 'battlefield', is_tapped=True)
        self.real(self.bot, 'Sol Ring', 'battlefield')
        self.play()                                    # passa o turno com ela virada
        GameObject.objects.filter(game=self.game, owner=self.bot).update(is_tapped=False)      # a mesa desvira tudo
        self.turn_of(self.bot, 5)
        turn.step(self.game.id, random.Random(3))
        self.assertTrue(self.obj(vault).is_tapped)

    def test_banishing_light_prende_e_solta(self):
        self.start(3)
        wurm = self.put(self.me, 'Craw Wurm', 'battlefield')
        light = self.real(self.bot, 'Banishing Light')
        self.play()
        self.assertEqual((self.zone(light), self.zone(wurm)), ('battlefield', 'exile'))
        self.assertIn('exilou Craw Wurm (de %s) (até Banishing Light sair do campo)' % self.me.player.nickname, self.line('Banishing Light'))
        self.act(self.me, 'move_card', {'object_id': str(light.id), 'zone': 'graveyard'})
        GameObject.objects.filter(id=light.id).update(zone='graveyard')
        self.turn_of(self.bot, 5)
        turn.step(self.game.id, random.Random(3))
        self.assertEqual(self.zone(wurm), 'battlefield')
        self.assertEqual(self.obj(wurm).controller_id, self.me.id)
        self.assertTrue(any('voltou ao campo' in text and 'Craw Wurm' in text for text in self.texts(data__bot=True)))

    def test_olha_as_do_topo_e_fica_com_uma(self):
        self.start(2)
        impulse = self.real(self.bot, 'Impulse')
        looked = [self.put(self.bot, name, 'library') for name in ('Craw Wurm', 'Forest', 'Hill Giant', 'Grizzly Bears')]
        library = self.count(self.bot, 'library')
        self.play(*looked)
        self.assertEqual(self.zone(impulse), 'graveyard')
        moved = [obj for obj in looked if self.zone(obj) == 'hand' or self.obj(obj).is_tapped or self.zone(obj) == 'battlefield']
        self.assertEqual(len(moved), 1)
        self.assertEqual(self.count(self.bot, 'library'), library - 1 + 6)       # as 6 em branco de play(), menos a que ele pegou
        self.assertIn('olhou as 4 cartas do topo e pôs uma carta na mão (o resto foi para o fundo)', self.line('Impulse'))

    def test_grisly_salvage_manda_o_resto_para_o_cemiterio(self):
        self.start(2)
        self.real(self.bot, 'Grisly Salvage')
        looked = [self.put(self.bot, name, 'library') for name in ('Murder', 'Craw Wurm', 'Harmonize', 'Lightning Bolt', 'Rampant Growth')]
        self.play(*looked)
        self.assertEqual([self.zone(obj) for obj in looked], ['graveyard', 'hand', 'graveyard', 'graveyard', 'graveyard'])

    def test_craterhoof_conta_as_criaturas(self):
        self.start(8)
        bears = [self.put(self.bot, 'Grizzly Bears', 'battlefield') for _ in range(2)]
        hoof = self.real(self.bot, 'Craterhoof Behemoth')
        self.turn_of(self.bot)
        self.run_bot()              # para no ataque: o bonus so vale neste turno
        self.assertEqual(self.zone(hoof), 'battlefield')
        self.assertEqual((self.perm(bears[0]).power, self.perm(bears[0]).toughness, self.perm(bears[0]).has('trample')), (5, 5, True))

    def test_gray_merchant_drena_pela_devocao(self):
        self.start(5)
        self.real(self.bot, 'Gray Merchant of Asphodel')
        self.play()
        line = self.line('Gray Merchant of Asphodel')
        # o custo do teste e verde: devocao a preto e zero. A conta e conferida abaixo com o simbolo preto
        self.assertIn('cada oponente perdeu 0 de vida', line)
        make_card('Devoto', 'Creature — Zombie', '{B}{B}', '', '1', '1')
        from cards.models import Card
        GameObject.objects.create(game=self.game, card=Card.objects.get(name='Devoto'), owner=self.bot, controller=self.bot, zone='battlefield')
        effects = read('Gray Merchant of Asphodel').etb
        E.apply(self.game.id, self.bot.seat_position, effects, inner=False)
        self.assertEqual((self.life(self.me), self.life(self.bot)), (38, 42))

    def test_modal_ao_entrar_acontece_uma_vez(self):
        self.start(3)
        self.real(self.bot, 'Aether Channeler')
        hand = self.count(self.bot, 'hand')
        self.play()
        drawn = self.count(self.bot, 'hand') - (hand - 1) - 1
        birds = self.count(self.bot, 'battlefield', token_name='Bird')
        self.assertEqual(drawn + birds, 1)

    def test_entrada_de_carta_reanimada_acontece_uma_vez(self):
        self.start(1)
        visionary = self.put(self.bot, 'Elvish Visionary', 'graveyard')
        self.real(self.bot, 'Reanimate')
        self.play()
        self.assertEqual(self.zone(visionary), 'battlefield')
        self.assertEqual(self.count(self.bot, 'hand'), 2)          # a do turno e UMA da Visionary

    def test_proliferar(self):
        self.start(2)
        bear = self.put(self.bot, 'Grizzly Bears', 'battlefield', counters={'+1/+1': 1})
        saga = self.real(self.bot, 'Sol Ring', 'battlefield', counters={'lore': 1}, is_tapped=True)
        weak = self.put(self.me, 'Grizzly Bears', 'battlefield', counters={'-1/-1': 1})
        strong = self.put(self.me, 'Craw Wurm', 'battlefield', counters={'+1/+1': 1})
        self.me.poison_counters = 2
        self.me.save()
        self.real(self.bot, 'Contentious Plan')
        self.play()
        self.assertEqual(self.obj(bear).counters, {'+1/+1': 2})
        self.assertEqual(self.obj(saga).counters, {'lore': 1})           # marcador que pode ser ruim: nao mexe
        self.assertEqual(self.obj(strong).counters, {'+1/+1': 1})
        self.assertEqual(self.zone(weak), 'graveyard')
        self.me.refresh_from_db()
        self.assertEqual(self.me.poison_counters, 3)

    def test_hino_do_grupo_na_mesa(self):
        self.start(0)
        druid = self.real(self.bot, 'Elvish Archdruid', 'battlefield')
        elf = self.put(self.bot, 'Elvish Visionary', 'battlefield')
        walker = self.real(self.bot, 'Realmwalker', 'battlefield')          # changeling
        bear = self.put(self.bot, 'Grizzly Bears', 'battlefield')
        theirs = self.put(self.me, 'Elvish Visionary', 'battlefield')
        self.assertEqual([self.perm(item).power for item in (druid, elf, walker, bear, theirs)], [2, 2, 3, 2, 1])

    def test_descarte_do_humano_fica_para_ele(self):
        self.start(2)
        self.real(self.bot, 'Burglar Rat')
        keep = [self.put(self.me, 'Murder', 'hand') for _ in range(2)]
        self.play()
        self.assertEqual([self.zone(card) for card in keep], ['hand', 'hand'])
        self.assertIn('descarta 1 carta (a escolha é dele)', self.row('Burglar Rat').data['todo'][0])

    def test_troca_um_terreno_por_dois(self):
        self.start(3)
        self.real(self.bot, 'Springbloom Druid')
        self.play()
        self.assertEqual(self.count(self.bot, 'battlefield', card__name='Forest'), 4)
        self.assertEqual(self.count(self.bot, 'graveyard', card__name='Forest'), 1)

    def test_entrada_com_condicao(self):
        for name, extra in (('Grizzly Bears', 0), ('Craw Wurm', 1)):
            with self.subTest(name=name):
                self.start(3)
                self.put(self.bot, name, 'battlefield', is_tapped=True)
                self.real(self.bot, "Garruk's Uprising")
                self.play()
                self.assertEqual(self.count(self.bot, 'hand'), 1 + extra)

    def test_revela_o_topo_terreno_vai_para_o_campo(self):
        for name, zone in (('Forest', 'battlefield'), ('Murder', 'hand')):
            with self.subTest(name=name):
                self.start(2)
                self.real(self.bot, 'Coiling Oracle')
                card = self.put(self.bot, name, 'library')
                self.play(card)
                self.assertEqual(self.zone(card), zone)

    def test_ao_conjurar_compra(self):
        self.start(10)
        titan = self.real(self.bot, 'Kozilek, Butcher of Truth')
        self.play()
        self.assertEqual(self.zone(titan), 'battlefield')
        self.assertEqual(self.count(self.bot, 'hand'), 5)
        self.assertIn('(ao conjurar: comprou 4 cartas)', self.line('Kozilek, Butcher of Truth'))

    def test_dois_basicos_do_mesmo_tipo(self):
        self.start(2)
        landscape = self.real(self.bot, 'Myriad Landscape', 'battlefield')
        lone = make_card('Swamp', 'Basic Land — Swamp', '', '({T}: Add {B}.)')
        GameObject.objects.create(game=self.game, card=lone, owner=self.bot, controller=self.bot, zone='library', zone_position=9)
        self.eager()
        self.play()
        self.assertEqual(self.zone(landscape), 'graveyard')
        self.assertEqual(self.count(self.bot, 'battlefield', card__name='Forest'), 4)
        self.assertEqual(self.count(self.bot, 'battlefield', card__name='Swamp'), 0)

    def test_bojuka_bog_exila_o_cemiterio(self):
        self.start(0)
        grave = [self.put(self.me, 'Craw Wurm', 'graveyard') for _ in range(3)]
        mine = self.put(self.bot, 'Craw Wurm', 'graveyard')
        self.real(self.bot, 'Bojuka Bog')
        self.play()
        self.assertEqual({self.zone(card) for card in grave}, {'exile'})
        self.assertEqual(self.zone(mine), 'graveyard')

    def test_kogla_luta_ao_entrar(self):
        self.start(6)
        kogla = self.real(self.bot, 'Kogla, the Titan Ape')
        spider = self.put(self.me, 'Giant Spider', 'battlefield')
        self.play()
        self.assertEqual((self.zone(kogla), self.zone(spider)), ('battlefield', 'graveyard'))
        self.assertIn('lutou com Giant Spider', self.line('Kogla, the Titan Ape'))

    def test_poe_criatura_da_mao_em_campo(self):
        self.start(1)
        self.real(self.bot, 'Elvish Piper', 'battlefield')
        self.put(self.me, 'Craw Wurm', 'battlefield')
        wurm = self.put(self.bot, 'Craw Wurm', 'hand')
        self.play()
        self.assertEqual(self.zone(wurm), 'battlefield')
        self.assertIn('pôs Craw Wurm da mão em campo', self.used('Elvish Piper')[0])

    def test_adapta_uma_vez(self):
        self.eager()
        self.start(5)
        druid = self.real(self.bot, 'Incubation Druid', 'battlefield', counters={'+1/+1': 1})
        E.apply(self.game.id, self.bot.seat_position, [C.Effect('adapt', amount=3, on='self')], inner=False, self_id=druid.id)
        self.assertEqual(self.obj(druid).counters, {'+1/+1': 1})
        GameObject.objects.filter(id=druid.id).update(counters={})
        E.apply(self.game.id, self.bot.seat_position, [C.Effect('adapt', amount=3, on='self')], inner=False, self_id=druid.id)
        self.assertEqual(self.obj(druid).counters, {'+1/+1': 3})

    def test_thrasios(self):
        self.eager()
        self.start(4)
        self.real(self.bot, 'Thrasios, Triton Hero', 'battlefield')
        self.put(self.me, 'Craw Wurm', 'battlefield')
        forest = self.put(self.bot, 'Forest', 'library')
        self.play(forest)
        self.assertEqual((self.zone(forest), self.obj(forest).is_tapped), ('battlefield', True))

    def test_magica_desvira_terrenos(self):
        self.start(3)
        self.real(self.bot, 'Frantic Search')
        self.put(self.bot, 'Craw Wurm', 'hand')
        self.play()
        self.assertIn('desvirou Forest, Forest, Forest', self.line('Frantic Search'))

    def test_noob_nao_paga_custo_que_doi(self):
        noob = brains.brain_for('noob', random.Random(1))
        self.start(0)
        self.real(self.bot, 'Vampiric Rites', 'battlefield')
        view = read_table(self.fresh_game(), me=self.bot.seat_position)
        perm = next(perm for perm in view.field if perm.name == 'Vampiric Rites')
        play = brains.Play('ability', perm, ability=perm.info.abilities[0], mark='x')
        self.assertTrue(all(noob.pick_ability(view, [play]) is None for _ in range(20)))


class SparesItselfTests(BotTableBase):
    start = NewEffectTests.start

    def test_destruir_as_outras_poupa_a_propria_carta(self):
        for text in ('Destroy all other creatures.', '~ deals 3 damage to each other creature.', "Return all other creatures to their owners' hands."):
            with self.subTest(text=text):
                self.start(0)
                mine, bear = self.put(self.bot, 'Grizzly Bears', 'battlefield'), self.put(self.me, 'Grizzly Bears', 'battlefield')
                read_now = C.read_text(text)
                self.assertTrue(read_now.ok)
                applier = E.Applier(self.game.id, turn.Actor(self.game.id, self.bot), brains.brain_for('hard', random.Random(1)), 'Teste')
                applier.self_id = str(mine.id)
                applier.run(read_now.effects, spell=False)
                self.assertEqual(self.zone(mine), 'battlefield')
                self.assertNotEqual(self.zone(bear), 'battlefield')


class ExtraManaTests(BotTableBase):
    start = NewEffectTests.start

    def test_cor_escolhida_vale_mesmo_quando_o_autopay_so_avisa(self):
        """Fonte da cor escolhida que o Auto-Pay reconhece mas deixa de fora (nao sabe a cor): o bot anotou a cor e usa.
        E a mesma permanente nunca conta duas vezes, quando os dois a reconhecem."""
        from dataclasses import replace
        from engine.assist import table as T
        from . import mana
        self.start(1)
        heart = make_card('Coldsteel Heart', 'Snow Artifact', '{2}',
                          'This artifact enters tapped.\nAs this artifact enters, choose a color.\n{T}: Add one mana of the chosen color.')
        obj = GameObject.objects.create(game=self.game, card=heart, owner=self.bot, controller=self.bot, zone='battlefield')
        E.note_choice(self.game.id, self.bot.seat_position, obj.id, 'G')
        spell = GameObject.objects.create(game=self.game, card=make_card('Dois', 'Creature — Elf', '{G}{G}', '', '1', '1'),
                                          owner=self.bot, controller=self.bot, zone='hand')
        game = self.fresh_game()
        found = T.gather(game, self.bot, None)
        forest = next(source for source in found['sources'] if source.name == 'Forest')
        others = [source for source in found['sources'] if source.id != str(obj.id)]
        for auto, options in ((False, ()), (True, forest.options)):
            with self.subTest(auto=auto):
                known = {**found, 'sources': others + [replace(forest, id=str(obj.id), name='Coldsteel Heart', auto=auto, options=options)]}
                wallet = mana.Wallet(game, self.bot, found=known)
                self.assertEqual(wallet.capacity, 2)
                self.assertIsNotNone(wallet.payable(spell))

    def test_exotic_orchard_e_reflecting_pool_ficam_com_o_autopay(self):
        from . import mana
        for name, who in (('Exotic Orchard', 'color that a land an opponent controls'), ('Reflecting Pool', 'type that a land you control')):
            with self.subTest(name=name):
                self.start(1)
                self.lands(self.me, 1)
                GameObject.objects.create(
                    game=self.game, owner=self.bot, controller=self.bot, zone='battlefield',
                    card=make_card(name, 'Land', '', '{T}: Add one mana of any %s could produce.' % who))
                spell = GameObject.objects.create(game=self.game, card=make_card('Dois', 'Creature — Elf', '{G}{G}', '', '1', '1'),
                                                  owner=self.bot, controller=self.bot, zone='hand')
                wallet = mana.Wallet(self.fresh_game(), self.bot)
                self.assertEqual((wallet.capacity, wallet.extras), (2, []))
                plan = wallet.payable(spell)
                self.assertIsNotNone(plan)
                self.assertFalse(plan.get('bot_prep'))
