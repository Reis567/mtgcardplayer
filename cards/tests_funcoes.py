"""A regua unica de funcoes (cards.funcoes) e a origem unica das metas (cards.metas)."""
from django.test import SimpleTestCase

from . import metas
from . import synergy as S
from .funcoes import contar, do_texto, funcoes
from .models import Card


def roles(text, kind='Sorcery', cmc=3):
    return {key for key in do_texto(text.lower(), kind, cmc) if '_' not in key and key != 'counter'}


class ReguaTests(SimpleTestCase):
    """Uma frase de cada jeito, com o que ela deve e o que ela NAO deve marcar."""

    CASES = [
        # (texto normalizado, tipo, funcoes)
        ('{T}: Add {G}.', 'Creature', {'ramp'}),
        ('{1}, {T}: Add {W}{U}.', 'Artifact', {'ramp'}),
        ('Search your library for a basic land card, put that card onto the battlefield tapped, then shuffle.', 'Sorcery', {'ramp'}),
        ('Search your library for up to three basic land cards, reveal them, put them into your hand, then shuffle.', 'Enchantment', set()),
        ('As an additional cost to cast this spell, sacrifice a land.\nSearch your library for a land card, put that card onto the battlefield, then shuffle.', 'Instant', set()),
        ('As an additional cost to cast this spell, sacrifice a land.\nSearch your library for up to two basic land cards, put them onto the battlefield, then shuffle.', 'Instant', {'ramp'}),
        ('Enchant Forest\nWhenever enchanted Forest is tapped for mana, its controller adds an additional one mana of any color.', 'Enchantment — Aura', {'ramp'}),
        ('Dragon spells you cast cost {1} less to cast.', 'Creature', {'ramp'}),
        ('This spell costs {1} less to cast for each creature on the battlefield.\n~ deals 13 damage to each creature.', 'Sorcery', {'wipe'}),
        ('Whenever an opponent draws a card, that player may pay {2}. If the player doesn\'t, you create a Treasure token.', 'Enchantment', {'ramp'}),
        ('Exile target artifact or creature. Its controller creates a Treasure token.', 'Instant', {'removal'}),
        ('Draw two cards.', 'Sorcery', {'draw'}),
        ('Draw a card.', 'Instant', set()),
        ('Draw two cards, then discard two cards.', 'Sorcery', set()),
        ('As an additional cost to cast this spell, discard a card.\nDraw two cards.', 'Instant', set()),
        ('When ~ enters, draw a card.', 'Creature', {'draw'}),
        ('Whenever you draw a card, put a +1/+1 counter on ~.', 'Creature', set()),
        ('{T}: Add {C}.\n{1}, {T}, Sacrifice ~: Draw a card.', 'Artifact', {'ramp'}),
        ('Sacrifice a creature: Draw cards equal to the sacrificed creature\'s power, then discard three cards.', 'Enchantment', {'draw'}),
        ('Exile target creature. Its controller may search their library for a basic land card, put that card onto the battlefield tapped, then shuffle.', 'Instant', {'removal'}),
        ('Exile target creature you control, then return that card to the battlefield under its owner\'s control.', 'Instant', set()),
        ('Gain control of target creature until end of turn. Untap that creature. It gains haste until end of turn.', 'Sorcery', set()),
        ('Whenever a creature you control enters, ~ deals 1 damage to each opponent.', 'Enchantment', {'win'}),
        ('When ~ enters, exile target player\'s graveyard.', 'Creature', set()),
        ('Return target nonland permanent you don\'t control to its owner\'s hand.\nOverload {6}{U}', 'Instant', {'wipe'}),
        ('Creatures your opponents control get -2/-2 until end of turn.', 'Sorcery', {'wipe'}),
        ('Destroy all artifacts and enchantments.', 'Sorcery', {'removal'}),
        ('Enchant creature\nEnchanted creature loses all abilities and is a green Elk creature with base power and toughness 3/3.', 'Enchantment — Aura', {'removal'}),
        ('Enchant creature\nEnchanted creature is an Insect with base power and toughness 0/1 and has indestructible, and it loses all other abilities.', 'Enchantment — Aura', {'removal'}),
        ('Put a +1/+1 counter on target creature you control. It gains hexproof until end of turn.', 'Instant', {'protection'}),
        ('Equipped creature has haste and shroud.\nEquip {0}', 'Artifact — Equipment', {'protection'}),
        ('Indestructible\nWhen ~ enters, you gain 1 life.', 'Creature', set()),
        ('Counter target spell.', 'Instant', {'protection'}),
        ('This spell can\'t be countered.\nTrample', 'Creature', set()),
        ('Search your library for a card, put that card into your hand, then shuffle.', 'Sorcery', {'tutor'}),
        ('Return target creature card from your graveyard to your hand.', 'Sorcery', {'recursion'}),
        ('{1}{B}: Return ~ from your graveyard to the battlefield tapped.', 'Creature', set()),
        ('You may play lands from your graveyard.', 'Artifact', {'recursion'}),
        ('At the beginning of your upkeep, if you have 40 or more life, you win the game.', 'Enchantment', {'win'}),
        ('+1: Create a 1/1 white Soldier creature token.\n\u22128: Destroy all creatures.', 'Legendary Planeswalker', set()),
    ]

    def test_each_wording(self):
        for text, kind, expected in self.CASES:
            with self.subTest(text=text):
                self.assertEqual(roles(text, kind), expected)

    def test_removal_says_what_it_hits_and_why(self):
        found = do_texto('flash\ndestroy target artifact or enchantment.', 'Creature', 3)
        self.assertEqual({key for key in found if key.startswith('removal_')}, {'removal_artifact', 'removal_enchantment'})
        self.assertEqual(found['removal'], 'destroy target artifact or enchantment.')

    def test_team_bonus_only_counts_as_win_when_it_is_big_enough_to_end_the_game(self):
        text = 'Creatures you control get +1/+1.'
        self.assertEqual(roles(text, 'Enchantment', 2), set())
        self.assertEqual(roles(text, 'Enchantment', 5), {'win'})

    def test_lands_never_count_and_quantities_do(self):
        land = Card(id=1, name='Torre', type_line='Land', oracle_text='{T}: Add {G}.', layout='normal')
        elf = Card(id=2, name='Elfo', type_line='Creature — Elf Druid', oracle_text='{T}: Add {G}.', layout='normal', cmc=1)
        self.assertEqual(dict(contar([(land, 30), (elf, 2), elf])), {'land': 30, 'ramp': 3})

    def test_only_the_front_of_a_double_faced_card_counts(self):
        card = Card(id=3, name='Ida // Volta', type_line='Creature — Elf // Land', oracle_text='Reach', layout='modal_dfc',
                    back_face_oracle_text='{T}: Add {G}.', cmc=2)
        self.assertEqual(funcoes(card), {})
        split = Card(id=4, name='Um // Dois', type_line='Instant // Instant', oracle_text='Draw a card.', layout='split',
                     back_face_oracle_text='Destroy target creature.', cmc=2)
        self.assertIn('removal', funcoes(split))

    def test_the_index_of_the_builder_uses_the_same_ruler(self):
        for text, kind, expected in self.CASES:
            with self.subTest(text=text):
                named = set(S.role_names(S.card_roles(text.lower(), kind, 3)))
                self.assertEqual(named, expected - {'win'})


class MetasTests(SimpleTestCase):
    def test_the_minimum_is_the_first_count_without_a_warning(self):
        for usual in range(0, 25):
            floor = metas.minimo(usual)
            self.assertEqual(metas.alarme(floor, usual), '')
            if floor:
                self.assertTrue(metas.alarme(floor - 1, usual))

    def test_without_data_the_reference_is_used_and_says_so(self):
        found = metas.metas(None)
        self.assertEqual(found['ramp']['fonte'], 'padrao')
        self.assertEqual(found['ramp']['usual'], metas.REFERENCIA['ramp'])
        self.assertEqual(set(found), set(metas.REFERENCIA))
