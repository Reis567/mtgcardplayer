"""BOT: o que veio de ler a maioria das cartas que existem (wider.py), as anulacoes com complemento e as auras."""
from types import SimpleNamespace

from django.test import SimpleTestCase

from engine import bonus
from game.models import GameObject

from . import cards as C
from . import tests_repete, triggers, wider
from .instant import read_counter, respond_to_cast


def read(name, kind, text, cost='{2}{G}', power='2', toughness='2'):
    return C.read(name, kind, text, cost, 3, power, toughness, '')


class WiderReadingTests(SimpleTestCase):
    def test_enquanto(self):
        for line, sums in (("~ has hexproof as long as it's untapped", True), ('~ has lifelink as long as you have no cards in hand', True),
                           ("As long as you're the monarch, permanents you control have hexproof", True),
                           ('White creatures get an additional +1/+1 as long as there are seven or more cards in your graveyard', True),
                           ('As long as you control your commander, ~ gets +2/+2 and creatures you control have vigilance', True),
                           ("~ gets +2/+0 as long as you've drawn two or more cards this turn", False),
                           ("~ can't block as long as the moon is full", False)):
            self.assertEqual(bonus.applied_line('Teste', 'Creature', line), sums, line)

    def test_anulacao_com_complemento(self):
        look = lambda text: read_counter('Teste', 'Instant', text)
        self.assertEqual(look('Counter target spell. Its controller mills three cards.').after[0].kind, 'mill')
        self.assertEqual(look('Counter target spell, then proliferate.').after[0].kind, 'proliferate')
        self.assertEqual((look('Counter target spell with mana value 1.').mv_min, look('Counter target spell with mana value 1.').mv_max), (1, 1))
        denial = look('Counter target spell unless its controller pays {2} plus an additional {1} for each Faerie you control.')
        self.assertEqual((denial.tax, denial.step, bool(denial.each)), (2, 1, True))
        self.assertEqual(look("Counter target spell. If that spell is countered this way, put it on top of its owner's library instead of into that player's graveyard.").to, 'top')
        self.assertEqual(look('As an additional cost to cast this spell, pay 3 life.\nCounter target creature spell.').life, 3)
        self.assertEqual(len(look('Choose one \u2014\n\u2022 Counter target spell.\n\u2022 Draw a card.').left), 1)
        # o que cobra depois, ou pede uma coisa que a mesa nao sabe, continua de fora
        self.assertIsNone(look("Counter target spell.\nAt the beginning of your next upkeep, pay {3}{U}{U}. If you don't, you lose the game."))
        self.assertIsNone(look('Counter target spell that targets a permanent you control.'))
        self.assertIsNone(look('As an additional cost to cast this spell, sacrifice a blue permanent.\nCounter target spell.'))

    def test_aura_em_quem(self):
        kind = 'Enchantment \u2014 Aura'
        for text, side in (("Enchant creature\nEnchanted creature doesn't untap during its controller's untap step.", 'theirs'),
                           ('Enchant creature\nEnchanted creature has "{T}: This creature deals 1 damage to any target."', 'mine'),
                           ('Enchant creature\nEnchanted creature gets -3/-0.', 'theirs'), ('Enchant creature\nSomething odd happens.', '')):
            self.assertEqual(wider.leaning('Teste', kind, text), side, text)
        self.assertFalse(read('Nada', kind, "Enchant creature\nAt the beginning of the upkeep of enchanted creature's controller, sing a song.").playable)

    def test_so_pula_o_que_e_vantagem(self):
        for text, spare in (('If you have a full party, put two +1/+1 counters on it instead', True), ('It gains flying until end of turn', True), ('Then you lose 3 life', False),
                            ('Then sacrifice ~', False), ('Each opponent draws a card', False), ("Then if you don't control a legendary creature, put a card from your hand on the bottom of your library", False)):
            self.assertEqual(wider.bonus_only(text), spare, text)

    def test_moeda_topo_e_troca(self):
        kinds = lambda *sentences: [effect.kind for effect in C.parse_sentences(list(sentences))[0]]
        self.assertEqual(kinds('Flip a coin', 'If you win the flip, draw a card', 'If you lose the flip, you lose 1 life'), ['coin'])
        self.assertEqual(kinds('Look at the top card of your library', "If it's a creature card, you may reveal it and put it into your hand", 'Otherwise, put it into your graveyard'), ['peek'])
        self.assertEqual(kinds('~ deals 2 damage to any target', 'If you control four or more creatures, it deals 4 damage instead'), ['either'])

    def test_carta_preparada(self):
        card = SimpleNamespace(oracle_text='This creature enters prepared. (Reminder.)', back_face_mana_cost='{B}', back_face_name='Bite', back_face_type_line='Sorcery',
                               back_face_oracle_text='You gain 1 life.')
        info = read('Eater // Bite', 'Creature \u2014 Human // Sorcery', wider.with_spell(card))
        self.assertEqual((info.abilities[0].remove, info.abilities[0].mana), (('prepared', 1), '{B}'))
        self.assertEqual(triggers.still_unread(info), [])


class WiderTableTests(tests_repete.RepeatTableTests):
    levels = ('bom',)

    def zone(self, obj):
        obj.refresh_from_db()
        return obj.zone

    def counters(self, obj, kind):
        obj.refresh_from_db()
        return int((obj.counters or {}).get(kind) or 0)

    def islands(self, many):
        for _ in range(many):
            self.own('Island', 'Basic Land \u2014 Island', '({T}: Add {U}.)', '')

    def hand(self, gp):
        return GameObject.objects.filter(game=self.game, owner=gp, zone='hand').count()

    def answer(self, spell):
        """A pessoa conjurou `spell`; o que o bot fez?"""
        return respond_to_cast(self.game.id, self.me.seat_position, str(spell.id))

    def test_volta_do_cemiterio_na_manutencao(self):
        squee = self.own('Squee', 'Creature \u2014 Goblin', 'At the beginning of your upkeep, you may return this card from your graveyard to your hand.', '{9}{R}', zone='graveyard')
        self.play()
        self.assertEqual(self.zone(squee), 'hand')

    def test_vida_dobrada(self):
        self.own('Faithmender', 'Creature \u2014 Rhino', 'If you would gain life, you gain twice that much life instead.', is_tapped=True)
        self.own('Fount', 'Artifact', 'At the beginning of your upkeep, you gain 2 life.')
        self.play()
        self.assertEqual(self.life(self.bot), 44)

    def test_classe_sobe_de_nivel(self):
        wizard = self.own('Wizard Class', 'Enchantment \u2014 Class', '(Gain the next level as a sorcery to add its ability.)\nYou have no maximum hand size.\n{1}{U}: Level 2\n'
                          'When this Class becomes level 2, draw two cards.')
        self.islands(2)
        before = self.hand(self.bot)
        self.play()
        self.assertGreaterEqual(self.counters(wizard, 'level'), 1)
        self.assertGreaterEqual(self.hand(self.bot), before + 2)          # a compra do turno pode ter sido um terreno, ja jogado

    def test_efeito_troca_com_a_condicao(self):
        grower = self.own('Grower', 'Creature \u2014 Bear', 'At the beginning of your upkeep, put a +1/+1 counter on Grower. If you have no cards in hand, put three +1/+1 counters on it instead.', is_tapped=True)
        self.play()
        self.assertEqual(self.counters(grower, '+1/+1'), 3)

    def test_ultima_frase_nao_lida_nao_trava_a_primeira(self):
        grower = self.own('Grower', 'Creature \u2014 Bear', 'At the beginning of your upkeep, put a +1/+1 counter on Grower. If the moon is full, put two +1/+1 counters on it instead.', is_tapped=True)
        self.play()
        self.assertEqual(self.counters(grower, '+1/+1'), 1)

    def test_aura_que_segura_virado(self):
        self.own('Dragon', 'Creature \u2014 Dragon', '', '{6}', '6', '6', gp=self.me)
        sleep = self.own('Sleep', 'Enchantment \u2014 Aura', "Enchant creature\nWhen Sleep enters, tap enchanted creature.\nEnchanted creature doesn't untap during its controller's untap step.",
                         '{1}', zone='hand')
        self.lands(self.bot, 1)
        self.play()
        self.assertEqual(self.zone(sleep), 'battlefield')
        self.assertTrue(GameObject.objects.get(game=self.game, card__name='Dragon').is_tapped)

    def test_criatura_presa_do_bot_continua_virada(self):
        ours = self.own('Ours', 'Creature \u2014 Bear', '', '{2}', '3', '3')
        sleep = self.own('Sleep', 'Enchantment \u2014 Aura', "Enchant creature\nWhen Sleep enters, tap enchanted creature.\nEnchanted creature doesn't untap during its controller's untap step.",
                         '{1}', gp=self.me)
        game = self.game.__class__.objects.get(id=self.game.id)
        game.table_state = {**(game.table_state or {}), 'attach': {str(sleep.id): str(ours.id)}}
        game.save(update_fields=['table_state'])
        self.play()
        ours.refresh_from_db()
        self.assertTrue(ours.is_tapped)
        self.assertEqual(self.life(self.me), 40)

    def test_prepara_e_conjura_a_copia(self):
        eater = self.own('Eater', 'Creature \u2014 Human', 'When Eater enters, Eater becomes prepared.\n{1}, Remove a prepared counter from this creature: You gain 3 life. Activate only as a sorcery.',
                         '{1}', zone='hand')
        self.lands(self.bot, 2)
        self.play()
        self.assertEqual(self.zone(eater), 'battlefield')
        self.assertEqual(self.counters(eater, 'prepared') + (self.life(self.bot) - 40) // 3, 1)

    def counterspell(self, text, islands=2, **extra):
        found = self.own('Nope', 'Instant', text, '{1}{U}', zone='hand')
        self.islands(islands)
        self.turn_of(self.me)
        dragon = self.own('Dragon', 'Creature \u2014 Dragon', 'Flying', '{6}{R}', '7', '7', gp=self.me)
        return found, dragon

    def test_anula_e_tritura_quem_conjurou(self):
        nope, dragon = self.counterspell('Counter target spell. Its controller mills three cards.')
        before = GameObject.objects.filter(game=self.game, owner=self.me, zone='library').count()
        self.assertTrue(self.answer(dragon))
        self.assertEqual((self.zone(dragon), self.zone(nope)), ('graveyard', 'graveyard'))
        self.assertEqual(GameObject.objects.filter(game=self.game, owner=self.me, zone='library').count(), before - 3)

    def test_anula_pondo_no_topo(self):
        _, dragon = self.counterspell("Counter target spell. If that spell is countered this way, put it on top of its owner's library instead of into that player's graveyard.")
        self.assertTrue(self.answer(dragon))
        dragon.refresh_from_db()
        first = GameObject.objects.filter(game=self.game, owner=self.me, zone='library').order_by('zone_position').first()
        self.assertEqual((dragon.zone, first.id), ('library', dragon.id))

    def test_anula_pagando_vida(self):
        _, dragon = self.counterspell('As an additional cost to cast this spell, pay 3 life.\nCounter target creature spell.')
        self.assertTrue(self.answer(dragon))
        self.assertEqual(self.life(self.bot), 37)


for _name in [name for name in dir(tests_repete.RepeatTableTests) if name.startswith('test_') and name not in WiderTableTests.__dict__]:
    setattr(WiderTableTests, _name, None)              # os herdados ja rodam em tests_repete, no nivel de la
