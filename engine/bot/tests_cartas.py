"""BOT (frente bot-cartas, rodada 4): leitura e aplicacao das cartas novas, com texto Oracle de carta real.

O texto de cada carta em REAL veio do banco de cartas (o custo foi passado para verde, como nos outros
testes do bot, para o deck de teste conseguir pagar). O que cada teste confere e o que a carta faz NA MESA.
"""
import random
from unittest import mock

from django.test import SimpleTestCase

from game.models import GameAction, GameObject

from . import brains, turn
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
        self.assertEqual(plain.why_not, 'anulação (o bot não anula)')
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
            self.assertEqual(info.why_not, 'anulação (o bot não anula)')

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
        self.assertFalse(read('Toxic Deluge').playable)     # "pay X life": o bot nao escolhe esse X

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
        self.assertFalse(revelation.playable)               # a segunda frase (Ferocious) o bot nao le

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
        self.assertFalse(read('Life from the Loam').playable)   # Dredge e obrigatorio de ler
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
        self.assertFalse(read('Chaos Warp').playable)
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
        self.assertFalse(C.read_text('Venture into the dungeon.').ok)

    def test_frase_composta_so_vale_se_cada_pedaco_e_lido(self):
        self.assertEqual(kinds(C.parse_sentences(['Draw two cards and create a Treasure token'])[0]), ['draw', 'tokens'])
        self.assertEqual(kinds(C.parse_sentences(['Scry 1, then draw a card'])[0]), ['scry', 'draw'])
        self.assertEqual(C.parse_sentences(['Destroy target artifact and target enchantment']),
                         ([], ['Destroy target artifact and target enchantment']))
        self.assertEqual(C.parse_sentences(['Draw a card and untap target land'])[1], ['Draw a card and untap target land'])
        self.assertEqual(C.parse_sentences(['Each player discards their hand, then draws seven cards'])[0], [])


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
        self.assertIn('%s precisa sacrificar 1 creature' % self.human.nickname, row.display_text)
        self.assertEqual(row.data['todo'], ['%s sacrifica 1 creature (a escolha é dele)' % self.human.nickname])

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

    def test_equipamento_com_protecao_conta_o_bonus_e_avisa_a_protecao(self):
        sword = read('Sword of Fire and Ice')
        self.assertEqual((sword.attach_power, sword.attach_toughness, sword.equip_cost), (2, 2, '{2}'))
        self.assertIn('Equipped creature gets +2/+2 and has protection from red and from blue.', sword.unread)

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
                     'Enchant creature\nEnchanted creature gets +1/+1 for each creature card in your graveyard.', '{G}', 1)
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
