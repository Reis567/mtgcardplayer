"""BOT: o motor de alguns comandantes (motors.py): da mao atacando, ninjutsu, revelar e bater, virar, buscar aura, sacrificar outra."""
from django.db.models import F
from django.test import SimpleTestCase

from game.models import GameObject

from . import cards as C
from . import motors, triggers
from . import tests_repete

KAALIA = ('Flying\nWhenever Kaalia of the Vast attacks an opponent, you may put an Angel, Demon, or Dragon creature card from your hand onto '
          'the battlefield tapped and attacking that opponent.')
ILHARG = ('Trample\nWhenever Ilharg attacks, you may put a creature card from your hand onto the battlefield tapped and attacking. '
          'Return that creature to your hand at the beginning of the next end step.')
MAGDA = 'Other Dwarves you control get +1/+0.\nWhenever a Dwarf you control becomes tapped, create a Treasure token.'
YURIKO = ('Commander ninjutsu {U}{B}\nWhenever a Ninja you control deals combat damage to a player, reveal the top card of your library and put that '
          "card into your hand. Each opponent loses life equal to that card's mana value.")
LIGHTPAWS = ('Whenever an Aura you control enters, if you cast it, you may search your library for an Aura card with mana value less than or equal to '
             'that Aura and with a different name than each Aura you control, put that card onto the battlefield attached to Light-Paws, then shuffle.')
KORVOLD = 'Flying\nWhenever Korvold enters or attacks, sacrifice another permanent.\nWhenever you sacrifice a permanent, put a +1/+1 counter on Korvold and draw a card.'


class MotorReadingTests(SimpleTestCase):
    def kinds(self, name, text, kind='Legendary Creature \u2014 Fox'):
        return [[effect.kind for effect in ready.effects] for ready in triggers.read(name, kind, text)]

    def test_gatilhos_lidos_inteiros(self):
        self.assertEqual(self.kinds('Kaalia of the Vast', KAALIA), [['charge']])
        flt = triggers.read('Kaalia of the Vast', 'Creature \u2014 Human', KAALIA)[0].effects[0].target
        read = lambda kind: C.card_matches(flt, C.read('X', kind, ''))
        self.assertEqual([read('Creature \u2014 ' + tribe) for tribe in ('Angel', 'Demon', 'Dragon', 'Elf')], [True, True, True, False])
        self.assertEqual(self.kinds('Ilharg, the Raze-Boar', ILHARG), [['charge', 'later']])
        self.assertEqual(self.kinds('Magda, Brazen Outlaw', MAGDA), [['tokens']])
        self.assertEqual(self.kinds("Yuriko, the Tiger's Shadow", YURIKO), [['expose']])
        self.assertEqual(self.kinds("Light-Paws, Emperor's Voice", LIGHTPAWS), [['dress']])
        self.assertEqual(sorted(self.kinds('Korvold, Fae-Cursed King', KORVOLD)), [['counters', 'draw'], ['sacrifice'], ['sacrifice']])

    def test_o_que_continua_para_a_pessoa(self):
        self.assertEqual(self.kinds('City of Brass', 'Whenever City of Brass becomes tapped, it deals 1 damage to you.', 'Land'), [])
        self.assertIsNone(motors.parse('put two creature cards from your hand onto the battlefield tapped and attacking'))
        self.assertEqual(motors.grouped(['Reveal the top card of your library and put it into your hand', 'You gain 1 life'], 0), (None, 0))


class MotorTableTests(tests_repete.RepeatTableTests):
    levels = ('bom',)

    def library(self, *cards):
        """Estas cartas viram o topo da biblioteca do bot."""
        GameObject.objects.filter(game=self.game, owner=self.bot, zone='library').update(zone_position=F('zone_position') + 20)
        return [self.own(name, kind, text, cost, zone='library', zone_position=place) for place, (name, kind, text, cost) in enumerate(cards)]

    def zone(self, obj):
        obj.refresh_from_db()
        return obj.zone

    def finish(self):
        self.play()
        while self.game.__class__.objects.get(id=self.game.id).active_player_seat == self.bot.seat_position and self.answer_blocks():
            self.run_bot()

    def test_kaalia_poe_o_dragao_atacando(self):
        self.own('Kaalia of the Vast', 'Legendary Creature \u2014 Human Cleric', KAALIA)
        dragon = self.own('Big Dragon', 'Creature \u2014 Dragon', 'Flying', '{6}{R}{R}', '6', '6', 'hand')
        self.finish()
        self.assertEqual(self.zone(dragon), 'battlefield')
        self.assertEqual(self.life(self.me), 40 - 2 - 6)

    def test_anao_que_vira_faz_um_tesouro(self):
        self.own('Magda, Brazen Outlaw', 'Legendary Creature \u2014 Dwarf Berserker', MAGDA)
        self.own('Miner', 'Creature \u2014 Dwarf', power='3', toughness='3')
        self.own('Bear', 'Creature \u2014 Bear', power='3', toughness='3')
        self.finish()
        self.assertEqual(self.tokens('Treasure'), 2)

    def test_ninjutsu_troca_quem_passou_e_o_golpe_revela(self):
        cheap = self.own('Scout', 'Creature \u2014 Human Rogue', "Scout can't be blocked.", '{U}', '1', '1')
        yuriko = self.own("Yuriko, the Tiger's Shadow", 'Legendary Creature \u2014 Human Ninja', YURIKO, '{1}{U}{B}', '1', '3', 'hand')
        for name in ('Island', 'Swamp'):
            self.own(name, 'Basic Land \u2014 ' + name)
        GameObject.objects.filter(game=self.game, controller=self.bot, zone='battlefield', card__name__in=('Island', 'Swamp')).update(is_tapped=False)
        self.library(('Drawn', 'Instant', 'Unknown.', '{1}'), ('Heavy', 'Instant', 'Unknown.', '{7}'))
        self.finish()
        self.assertEqual(self.zone(yuriko), 'battlefield', self.texts())
        self.assertNotEqual(self.zone(cheap), 'graveyard')
        self.assertEqual(self.said('usou ninjutsu'), 1)
        self.assertLess(self.life(self.me), 39)

    def test_aura_conjurada_busca_outra_so_uma_vez(self):
        fox = self.own("Light-Paws, Emperor's Voice", 'Legendary Creature \u2014 Fox Advisor', LIGHTPAWS, is_tapped=True)
        first = self.own('Strong Aura', 'Enchantment \u2014 Aura', 'Enchant creature\nEnchanted creature gets +2/+2.', '{2}', zone='hand')
        found = self.own('Other Aura', 'Enchantment \u2014 Aura', 'Enchant creature\nEnchanted creature gets +1/+1.', '{1}', zone='library')
        third = self.own('Third Aura', 'Enchantment \u2014 Aura', 'Enchant creature\nEnchanted creature gets +1/+1.', '{1}', zone='library')
        self.lands(self.bot, 2)
        self.finish()
        self.assertEqual(self.zone(first), 'battlefield')
        self.assertEqual(sorted([self.zone(found), self.zone(third)]), ['battlefield', 'library'])
        links = self.game.__class__.objects.get(id=self.game.id).table_state.get('attach') or {}
        self.assertEqual(sum(1 for host in links.values() if host == str(fox.id)), 2)

    def test_korvold_sacrifica_e_compra(self):
        self.own('Korvold, Fae-Cursed King', 'Legendary Creature \u2014 Dragon Noble', KORVOLD, power='4', toughness='4')
        self.own('Trinket', 'Artifact', '', '{1}')
        self.finish()
        self.assertEqual(self.life(self.me), 35)
        self.assertGreaterEqual(self.said('gatilho de Korvold'), 2)


for _name in [name for name in dir(tests_repete.RepeatTableTests) if name.startswith('test_')]:
    setattr(MotorTableTests, _name, None)          # so o apoio da mesa: os testes de la ja rodam no arquivo deles
