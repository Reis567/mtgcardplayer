"""BOT: o que vale mais de uma vez (repeats.py): gatilho dobrado, ficha e marcador a mais, enesima vez no turno,
combate a mais, e jogar do cemiterio e do topo da biblioteca."""
from django.test import SimpleTestCase

from game.models import GameAction, GameObject

from . import cards as C
from . import repeats, triggers
from .tests import BotTableBase, make_card

ISSHIN = 'If a creature attacking causes a triggered ability of a permanent you control to trigger, that ability triggers an additional time.'
PANHARMONICON = 'If an artifact or creature entering causes a triggered ability of a permanent you control to trigger, that ability triggers an additional time.'
AURELIA = 'Flying, vigilance, haste\nWhenever Aurelia attacks for the first time each turn, untap all creatures you control. After this phase, there is an additional combat phase.'
KARLACH = ("Whenever you attack, if it's the first combat phase of the turn, untap all attacking creatures. They gain first strike until end of turn. "
           'After this phase, there is an additional combat phase.')
OMNATH = ("Landfall \u2014 Whenever a land you control enters, you gain 4 life if this is the first time this ability has resolved this turn. If it's the second time, "
          "add {R}{G}{W}{U}. If it's the third time, Omnath deals 4 damage to each opponent and each planeswalker you don't control.")
MULDROTHA = ('During each of your turns, you may play a land and cast a permanent spell of each permanent type from your graveyard. '
             '(If a card has multiple permanent types, choose one as you play it.)')
ADELINE = ("Vigilance\nWhenever you attack, for each opponent, create a 1/1 white Human creature token that's tapped and attacking that player "
           'or a planeswalker they control.')


class RepeatReadingTests(SimpleTestCase):
    def test_quem_dobra_gatilho(self):
        self.assertEqual(repeats.echo_of(ISSHIN).kinds, ('attacks',))
        echo = repeats.echo_of(PANHARMONICON)
        self.assertEqual((echo.kinds, [flt.types for flt in echo.what]), (('enters',), [('artifact',), ('creature',)]))
        teysa = repeats.echo_of('If a creature dying causes a triggered ability of a permanent you control to trigger, that ability triggers an additional time.')
        self.assertEqual(teysa.kinds, ('dies',))
        delney = repeats.echo_of('If a triggered ability of a creature you control with power 2 or less triggers, that ability triggers an additional time.')
        self.assertEqual(delney.who[0].power_max, 2)
        self.assertIsNone(repeats.echo_of('If something odd happens, that ability triggers an additional time.'))

    def test_de_onde_da_para_jogar(self):
        read = repeats.leave_of
        self.assertEqual((read('You may play lands from your graveyard.').where, read('You may play lands from your graveyard.').spells), ('graveyard', ()))
        self.assertEqual(read(repeats.C.clean_text(MULDROTHA, 'Muldrotha')[0]).once, 'types')
        karador = read('Once during each of your turns, you may cast a creature spell from your graveyard.')
        self.assertEqual((karador.once, karador.land, karador.spells[0].types), ('turn', False, ('creature',)))
        forge = read('You may cast artifact spells and colorless spells from the top of your library.')
        self.assertEqual((forge.where, len(forge.spells)), ('library', 2))
        # custo a mais na mesma linha: nao e lida
        self.assertIsNone(read('Once during each of your turns, you may cast a permanent spell from your graveyard by sacrificing a land in addition to paying its other costs.'))
        self.assertIsNone(read('You may play lands and cast spells from the top of your library. If you cast a spell this way, pay life equal to its mana value rather than pay its mana cost.'))

    def test_a_enesima_vez(self):
        parts = repeats.resolved_times(["You gain 1 life if this is the first time this ability has resolved this turn", "If it's the second time, draw a card"])
        self.assertEqual([when for when, _ in parts], [(1,), (2,)])
        instead = repeats.resolved_times(['Scry 1', 'If this is the second time this ability has resolved this turn, draw a card instead'])
        self.assertEqual([when for when, _ in instead], [(-2,), (2,)])
        self.assertEqual([repeats.right_time((-2,), n) for n in (1, 2, 3)], [True, False, True])
        self.assertIsNone(repeats.resolved_times(['Draw a card']))

    def test_gatilhos_lidos_inteiros(self):
        for name, text in (('Aurelia, the Warleader', AURELIA), ('Karlach, Fury of Avernus', KARLACH), ('Omnath, Locus of Creation', OMNATH),
                           ('Adeline, Resplendent Cathar', ADELINE)):
            (ready,) = triggers.read(name, 'Legendary Creature \u2014 Human', text)
            self.assertTrue(ready.effects, name)
        self.assertTrue(triggers.read('Aurelia, the Warleader', 'Legendary Creature \u2014 Angel', AURELIA)[0].first)

    def test_linhas_que_nao_viram_pedido(self):
        for line in (ISSHIN, PANHARMONICON, 'You may play lands from your graveyard.', 'You may cast ~ from your graveyard as long as you control a Zombie.',
                     'If an effect would create one or more tokens under your control, it creates twice that many of those tokens instead.',
                     'If one or more +1/+1 counters would be put on a creature you control, that many plus one +1/+1 counters are put on it instead.'):
            self.assertTrue(repeats.handled(line), line)
        self.assertFalse(repeats.handled('If an opponent would mill one or more cards, they mill twice that many cards instead.'))


class RepeatTableTests(BotTableBase):
    levels = ('medio',)

    def setUp(self):
        super().setUp()
        self.clear(self.bot)
        self.clear(self.me)

    def own(self, name, type_line, text='', cost='{1}', power='2', toughness='2', zone='battlefield', gp=None, **extra):
        gp = gp or self.bot
        return GameObject.objects.create(game=self.game, owner=gp, controller=gp, zone=zone,
                                         card=make_card(name, type_line, cost, text, power, toughness), **extra)

    def play(self):
        self.turn_of(self.bot)
        self.run_bot()

    def tokens(self, name):
        return GameObject.objects.filter(game=self.game, controller=self.bot, is_token=True, token_name=name).count()

    def said(self, text):
        return GameAction.objects.filter(game=self.game, display_text__icontains=text).count()

    def test_panharmonicon_dobra_a_entrada_conjurada_e_o_gatilho_de_outra(self):
        self.own('Panharmonicon', 'Artifact', PANHARMONICON)
        self.own('Soul Warden', 'Creature \u2014 Human Cleric', 'Whenever another creature enters, you gain 1 life.', power='1', toughness='1', is_tapped=True)
        self.own('Elvish Visionary', 'Creature \u2014 Elf Shaman', 'When Elvish Visionary enters, draw a card.', '{1}{G}', '1', '1', 'hand')
        self.lands(self.bot, 2)
        before = GameObject.objects.filter(game=self.game, owner=self.bot, zone='library').count()
        self.play()
        self.assertEqual(self.life(self.bot), 42)
        # a compra do turno e duas do Elvish Visionary
        self.assertEqual(GameObject.objects.filter(game=self.game, owner=self.bot, zone='library').count(), before + 1 - 3)

    def test_isshin_dobra_so_o_gatilho_de_ataque_do_dono(self):
        self.own('Isshin, Two Heavens as One', 'Legendary Creature \u2014 Human Samurai', ISSHIN, power='3', toughness='4')
        self.own('Attacker', 'Creature \u2014 Human', 'Whenever Attacker attacks, create a 1/1 white Soldier creature token.', power='3', toughness='3')
        self.play()
        self.assertEqual(self.tokens('Soldier'), 2)

    def test_multiplicadores_de_ficha_e_de_marcador(self):
        self.own('Parallel Lives', 'Enchantment', 'If an effect would create one or more tokens under your control, it creates twice that many of those tokens instead.')
        self.own('Hardened Scales', 'Enchantment', 'If one or more +1/+1 counters would be put on a creature you control, that many plus one +1/+1 counters are put on it instead.')
        self.own('Maker', 'Artifact', 'At the beginning of your upkeep, create a 1/1 white Soldier creature token.')
        bear = self.own('Grower', 'Creature \u2014 Bear', 'At the beginning of your upkeep, put a +1/+1 counter on Grower.', is_tapped=True)
        self.play()
        self.assertEqual(self.tokens('Soldier'), 2)
        bear.refresh_from_db()
        self.assertEqual(int(bear.counters.get('+1/+1')), 2)

    def test_aurelia_ataca_duas_vezes_e_so_duas(self):
        self.own('Aurelia, the Warleader', 'Legendary Creature \u2014 Angel', AURELIA, power='3', toughness='4')
        self.play()
        while self.game.__class__.objects.get(id=self.game.id).active_player_seat == self.bot.seat_position and self.answer_blocks():
            self.run_bot()
        self.assertEqual(self.life(self.me), 34)
        self.assertEqual(self.said('mais uma fase de combate'), 1)

    def answer_blocks(self):
        from .view import bot_state
        game = self.game.__class__.objects.get(id=self.game.id)
        combat = bot_state(game.table_state).get('combat')
        if not combat:
            return False
        self.assertTrue(self.act(self.me, 'bot_block', {'combat_id': combat['id'], 'blocks': {}})['success'])
        return True

    def test_adeline_poe_a_ficha_no_ataque(self):
        self.own('Adeline, Resplendent Cathar', 'Legendary Creature \u2014 Human Knight', ADELINE, power='4', toughness='4')
        self.play()
        self.answer_blocks()
        self.assertEqual((self.tokens('Human'), self.life(self.me)), (1, 35))

    def test_muldrotha_joga_terreno_e_uma_de_cada_tipo_do_cemiterio(self):
        self.own('Muldrotha, the Gravetide', 'Legendary Creature \u2014 Elemental Avatar', MULDROTHA, power='6', toughness='6', is_tapped=True)
        self.lands(self.bot, 5)
        self.put(self.bot, 'Forest', 'graveyard')
        self.own('Bear One', 'Creature \u2014 Bear', '', '{G}', zone='graveyard')
        self.own('Bear Two', 'Creature \u2014 Bear', '', '{G}', zone='graveyard')
        self.own('Rock', 'Artifact', '{T}: Add {G}.', '{1}', zone='graveyard')
        self.play()
        field = set(GameObject.objects.filter(game=self.game, controller=self.bot, zone='battlefield').values_list('card__name', flat=True))
        self.assertIn('Rock', field)
        self.assertEqual(len({'Bear One', 'Bear Two'} & field), 1)        # uma criatura por turno
        self.assertEqual(GameObject.objects.filter(game=self.game, controller=self.bot, zone='battlefield', card__name='Forest').count(), 6)
        self.assertGreaterEqual(self.said('do cemitério (Muldrotha, the Gravetide)'), 3)

    def test_topo_da_biblioteca(self):
        self.own('Courser of Kruphix', 'Enchantment Creature \u2014 Centaur', 'Play with the top card of your library revealed.\nYou may play lands from the top of your library.', is_tapped=True)
        self.turn_of(self.bot)
        GameObject.objects.filter(game=self.game, owner=self.bot, zone='library').exclude(card__name='Carta em branco').update(zone_position=50)
        land = self.put(self.bot, 'Forest', 'library')
        GameObject.objects.filter(id=land.id).update(zone_position=2)
        self.run_bot()
        land.refresh_from_db()
        self.assertEqual(land.zone, 'battlefield')
        self.assertEqual(self.said('do topo da biblioteca (Courser of Kruphix)'), 1)

    def test_flashback_paga_o_outro_custo_e_exila(self):
        looting = self.own('Deep Think', 'Sorcery', 'Draw two cards.\nFlashback {2}{G} (You may cast this card from your graveyard for its flashback cost. Then exile it.)',
                           '{G}{G}{G}{G}{G}', zone='graveyard')
        self.lands(self.bot, 3)
        self.play()
        looting.refresh_from_db()
        self.assertEqual(looting.zone, 'exile')
        self.assertEqual(self.said('do cemitério (Flashback)'), 1)

    def test_gravecrawler_so_volta_com_zumbi(self):
        crawler = self.own('Gravecrawler', 'Creature \u2014 Zombie', "Gravecrawler can't block.\nYou may cast this card from your graveyard as long as you control a Zombie.",
                           '{G}', '2', '1', 'graveyard')
        self.lands(self.bot, 2)
        self.play()
        crawler.refresh_from_db()
        self.assertEqual(crawler.zone, 'graveyard')
        self.own('Walker', 'Creature \u2014 Zombie', is_tapped=True)
        self.turn_of(self.bot, 5)
        self.run_bot()
        crawler.refresh_from_db()
        self.assertEqual(crawler.zone, 'battlefield')

    def test_omnath_conta_as_vezes_no_turno(self):
        self.own('Omnath, Locus of Creation', 'Legendary Creature \u2014 Elemental', OMNATH, power='4', toughness='4', is_tapped=True)
        self.own('Azusa', 'Legendary Creature \u2014 Human Monk', 'You may play two additional lands on each of your turns.', power='1', toughness='2', is_tapped=True)
        for _ in range(3):
            self.put(self.bot, 'Forest', 'hand')
        self.play()
        self.assertEqual((self.life(self.bot), self.life(self.me)), (44, 36))

    def test_zada_copia_a_magica_para_cada_criatura(self):
        self.own('Zada, Hedron Grinder', 'Legendary Creature \u2014 Goblin Ally', 'Whenever you cast an instant or sorcery spell that targets only Zada, copy that spell for each other '
                 'creature you control that the spell could target. Each copy targets a different one of those creatures.', power='3', toughness='3')
        for name in ('Goblin A', 'Goblin B'):
            self.own(name, 'Creature \u2014 Goblin', power='1', toughness='1')
        self.own('Expedite', 'Instant', 'Target creature gains haste until end of turn.\nDraw a card.', '{G}', zone='hand')
        self.lands(self.bot, 1)
        before = GameObject.objects.filter(game=self.game, owner=self.bot, zone='library').count()
        self.play()
        self.assertEqual(self.said('copiada para mais 2 criaturas'), 1)
        self.assertEqual(GameObject.objects.filter(game=self.game, owner=self.bot, zone='library').count(), before + 1 - 4)

    def test_copia_simples_so_a_primeira_do_turno(self):
        self.own('Double Vision', 'Enchantment', 'Whenever you cast your first instant or sorcery spell each turn, copy that spell. You may choose new targets for the copy.')
        for name in ('Think A', 'Think B'):
            self.own(name, 'Sorcery', 'You gain 3 life.', '{G}', zone='hand')
        self.lands(self.bot, 2)
        self.play()
        self.assertEqual(self.life(self.bot), 49)

    def test_imposto_de_bot_nao_vira_pedido(self):
        self.assertTrue(repeats.handled('Whenever an opponent casts a spell, you may draw a card unless that player pays {1}.'))
        self.assertTrue(repeats.handled("Whenever an opponent draws a card, that player may pay {2}. If the player doesn't, you create a Treasure token."))
