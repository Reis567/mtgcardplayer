"""BOT: testes da frente de leitura (families.py e o que mudou em cards, phrases, effects, deeds e triggers).

Primeiro a leitura (o que cada carta vira, e o que continua recusado), depois a mesa: a carta e jogada pelo bot, ou o
gatilho dispara, numa partida de verdade. Os textos de REAL vieram do banco de cartas.
"""
import random

from django.test import SimpleTestCase

from game.models import GameAction, GameObject

from . import cards as C
from . import phrases, triggers
from .actor import Actor
from .brains import HOLD, NEG, brain_for
from .effects import Applier, fresh, open_jails, value_of
from .tests import BotTableBase, make_card

REAL = {
    'Toxic Deluge': ('Sorcery', '{2}{B}',
        'As an additional cost to cast this spell, pay X life.\nAll creatures get -X/-X until end of turn.',
        None, None),
    'Chaos Warp': ('Instant', '{2}{R}',
        "The owner of target permanent shuffles it into their library, then reveals the top card of their library. If it's a permanent card, they put it onto the battlefield.",
        None, None),
    'Chain of Vapor': ('Instant', '{U}',
        "Return target nonland permanent to its owner's hand. Then that permanent's controller may sacrifice a land of their choice. If the player does, they may copy this spell and may choose a new target for that copy.",
        None, None),
    'Maelstrom Pulse': ('Sorcery', '{1}{B}{G}',
        'Destroy target nonland permanent and all other permanents with the same name as that permanent.',
        None, None),
    "Kaya's Wrath": ('Sorcery', '{W}{W}{B}{B}',
        'Destroy all creatures. You gain life equal to the number of creatures you controlled that were destroyed this way.',
        None, None),
    'Living Death': ('Sorcery', '{3}{B}{B}',
        'Each player exiles all creature cards from their graveyard, then sacrifices all creatures they control, then puts all cards they exiled this way onto the battlefield.',
        None, None),
    'Windfall': ('Sorcery', '{2}{U}',
        'Each player discards their hand, then draws cards equal to the greatest number of cards a player discarded this way.',
        None, None),
    'Damning Verdict': ('Sorcery', '{3}{W}{W}',
        'Destroy all creatures with no counters on them.',
        None, None),
    'Kindred Dominance': ('Sorcery', '{5}{B}{B}',
        "Choose a creature type. Destroy all creatures that aren't of the chosen type.",
        None, None),
    'Victimize': ('Sorcery', '{2}{B}',
        'Choose two target creature cards in your graveyard. Sacrifice a creature. If you do, return the chosen cards to the battlefield tapped.',
        None, None),
    "Vraska's Fall": ('Instant', '{2}{B}',
        'Each opponent sacrifices a creature or planeswalker of their choice and gets a poison counter.',
        None, None),
    'Extinction Event': ('Sorcery', '{3}{B}',
        'Choose odd or even. Exile each creature with mana value of the chosen quality. (Zero is even.)',
        None, None),
    'Tempt with Discovery': ('Sorcery', '{3}{G}',
        'Tempting offer — Search your library for a land card and put it onto the battlefield. Each opponent may search their library for a land card and put it onto the battlefield. For each opponent who searches a library this way, search your library for a land card and put it onto the battlefield. Then each player who searched a library this way shuffles.',
        None, None),
    'Genesis Wave': ('Sorcery', '{X}{G}{G}{G}',
        "Reveal the top X cards of your library. You may put any number of permanent cards with mana value X or less from among them onto the battlefield. Then put all cards revealed this way that weren't put onto the battlefield into your graveyard.",
        None, None),
    "Rishkar's Expertise": ('Sorcery', '{4}{G}{G}',
        'Draw cards equal to the greatest power among creatures you control.\nYou may cast a spell with mana value 5 or less from your hand without paying its mana cost.',
        None, None),
    'Syphon Mind': ('Sorcery', '{3}{B}',
        'Each other player discards a card. You draw a card for each card discarded this way.',
        None, None),
    'Dusk // Dawn': ('Sorcery // Sorcery', '{2}{W}{W} // {3}{W}{W}',
        'Destroy all creatures with power 3 or greater.',
        None, None),
    'Wear // Tear': ('Instant // Instant', '{1}{R} // {W}',
        'Destroy target artifact.\nFuse (You may cast one or both halves of this card from your hand.)',
        None, None),
    'Ponder': ('Sorcery', '{U}',
        'Look at the top three cards of your library, then put them back in any order. You may shuffle.\nDraw a card.',
        None, None),
    'Feed the Swarm': ('Sorcery', '{1}{B}',
        "Destroy target creature or enchantment an opponent controls. You lose life equal to that permanent's mana value.",
        None, None),
    'Clone Legion': ('Sorcery', '{7}{U}{U}',
        "For each creature target player controls, create a token that's a copy of that creature.",
        None, None),
    'Fact or Fiction': ('Instant', '{3}{U}',
        'Reveal the top five cards of your library. An opponent separates those cards into two piles. Put one pile into your hand and the other into your graveyard.',
        None, None),
    'Life from the Loam': ('Sorcery', '{1}{G}',
        'Return up to three target land cards from your graveyard to your hand.\nDredge 3 (If you would draw a card, you may mill three cards instead. If you do, return this card from your graveyard to your hand.)',
        None, None),
    "Curtains' Call": ('Instant', '{5}{B}',
        'Undaunted (This spell costs {1} less to cast for each opponent.)\nDestroy two target creatures.',
        None, None),
    'Fated Return': ('Instant', '{4}{B}{B}{B}',
        "Put target creature card from a graveyard onto the battlefield under your control. It gains indestructible. If it's your turn, scry 2.",
        None, None),
    'Hex': ('Sorcery', '{4}{B}{B}',
        'Destroy six target creatures.',
        None, None),
    'Shamanic Revelation': ('Sorcery', '{3}{G}{G}',
        'Draw a card for each creature you control.\nFerocious — You gain 4 life for each creature you control with power 4 or greater.',
        None, None),
    'Fiend Hunter': ('Creature — Human Cleric', '{1}{W}{W}',
        "When this creature enters, you may exile another target creature.\nWhen this creature leaves the battlefield, return the exiled card to the battlefield under its owner's control.",
        '1', '3'),
    'Watchful Radstag': ('Creature — Elk Mutant', '{2}{G}',
        "Evolve (Whenever a creature you control enters, if that creature has greater power or toughness than this creature, put a +1/+1 counter on this creature.)\nWhenever this creature evolves, create a token that's a copy of it.",
        '2', '2'),
    'River Kelpie': ('Creature — Beast', '{3}{U}{U}',
        "Whenever this creature or another permanent enters from a graveyard, draw a card.\nWhenever a player casts a spell from a graveyard, draw a card.\nPersist (When this creature dies, if it had no -1/-1 counters on it, return it to the battlefield under its owner's control with a -1/-1 counter on it.)",
        '3', '3'),
    'Bloated Contaminator': ('Creature — Phyrexian Beast', '{2}{G}',
        'Trample\nToxic 1 (Players dealt combat damage by this creature also get a poison counter.)\nWhenever this creature deals combat damage to a player, proliferate. (Choose any number of permanents and/or players, then give each another counter of each kind already there.)',
        '4', '4'),
    'Jacked Rabbit': ('Creature — Rabbit Warrior', '{X}{1}{W}',
        "Ravenous (This creature enters with X +1/+1 counters on it. If X is 5 or more, draw a card when it enters.)\nWhenever this creature attacks, create a number of 1/1 white Rabbit creature tokens equal to this creature's power.",
        '1', '2'),
    'Tome of Legends': ('Artifact — Book', '{2}',
        'This artifact enters with a page counter on it.\nWhenever your commander enters or attacks, put a page counter on this artifact.\n{1}, {T}, Remove a page counter from this artifact: Draw a card.',
        None, None),
    'Hangarback Walker': ('Artifact Creature — Construct', '{X}{X}',
        'This creature enters with X +1/+1 counters on it.\nWhen this creature dies, create a 1/1 colorless Thopter artifact creature token with flying for each +1/+1 counter on this creature.\n{1}, {T}: Put a +1/+1 counter on this creature.',
        '0', '0'),
    'Hero of Bladehold': ('Creature — Human Knight', '{2}{W}{W}',
        'Battle cry (Whenever this creature attacks, each other attacking creature gets +1/+0 until end of turn.)\nWhenever this creature attacks, create two 1/1 white Soldier creature tokens that are tapped and attacking.',
        '3', '4'),
    "Vanquisher's Banner": ('Artifact', '{5}',
        'As this artifact enters, choose a creature type.\nCreatures you control of the chosen type get +1/+1.\nWhenever you cast a creature spell of the chosen type, draw a card.',
        None, None),
    'Warstorm Surge': ('Enchantment', '{5}{R}',
        'Whenever a creature you control enters, it deals damage equal to its power to any target.',
        None, None),
    'Shark Typhoon': ('Enchantment', '{5}{U}',
        "Whenever you cast a noncreature spell, create an X/X blue Shark creature token with flying, where X is that spell's mana value.\nCycling {X}{1}{U} ({X}{1}{U}, Discard this card: Draw a card.)\nWhen you cycle this card, create an X/X blue Shark creature token with flying.",
        None, None),
    'Crack in Time': ('Enchantment', '{3}{W}',
        'Vanishing 3 (This enchantment enters with three time counters on it. At the beginning of your upkeep, remove a time counter from it. When the last is removed, sacrifice it.)\nWhen this enchantment enters and at the beginning of your first main phase, exile target creature an opponent controls until this enchantment leaves the battlefield.',
        None, None),
    'Loyal Apprentice': ('Creature — Human Artificer', '{1}{R}',
        'Haste\nLieutenant — At the beginning of combat on your turn, if you control your commander, create a 1/1 colorless Thopter artifact creature token with flying. That token gains haste until end of turn.',
        '2', '1'),
    'Vow of Duty': ('Enchantment — Aura', '{2}{W}',
        "Enchant creature\nEnchanted creature gets +2/+2, has vigilance, and can't attack you or planeswalkers you control.",
        None, None),
    'Whispersilk Cloak': ('Artifact — Equipment', '{3}',
        "Equipped creature can't be blocked and has shroud. (It can't be the target of spells or abilities.)\nEquip {2}",
        None, None),
    'Myr Retriever': ('Artifact Creature — Myr', '{2}',
        'When this creature dies, return another target artifact card from your graveyard to your hand.',
        '1', '1'),
    'Shriekmaw': ('Creature — Elemental', '{4}{B}',
        "Fear (This creature can't be blocked except by artifact creatures and/or black creatures.)\nWhen this creature enters, destroy target nonartifact, nonblack creature.\nEvoke {1}{B} (You may cast this spell for its evoke cost. If you do, it's sacrificed when it enters.)",
        '3', '2'),
    'Firemane Commando': ('Creature — Angel Soldier', '{3}{W}',
        'Flying\nWhenever you attack with two or more creatures, draw a card.\nWhenever another player attacks with two or more creatures, they draw a card if none of those creatures attacked you.',
        '4', '3'),
    'Welcoming Vampire': ('Creature — Vampire', '{2}{W}',
        'Flying\nWhenever one or more other creatures you control with power 2 or less enter, draw a card. This ability triggers only once each turn.',
        '2', '3'),
    'Tireless Tracker': ('Creature — Human Scout', '{2}{G}',
        'Landfall — Whenever a land you control enters, investigate. (Create a Clue token. It\'s an artifact with "{2}, Sacrifice this token: Draw a card.")\nWhenever you sacrifice a Clue, put a +1/+1 counter on this creature.',
        '3', '2'),
    'Charmbreaker Devils': ('Creature — Devil', '{5}{R}',
        'At the beginning of your upkeep, return an instant or sorcery card at random from your graveyard to your hand.\nWhenever you cast an instant or sorcery spell, this creature gets +4/+0 until end of turn.',
        '4', '4'),
    'Beledros Witherbloom': ('Legendary Creature — Elder Dragon', '{5}{B}{G}',
        'Flying\nAt the beginning of each upkeep, create a 1/1 black and green Pest creature token with "When this token dies, you gain 1 life."\nPay 10 life: Untap all lands you control. Activate only once each turn.',
        '4', '4'),
    'Phyrexian Delver': ('Creature — Phyrexian Zombie', '{3}{B}{B}',
        "When this creature enters, return target creature card from your graveyard to the battlefield. You lose life equal to that card's mana value.",
        '3', '2'),
    'Enigma Sphinx': ('Artifact Creature — Sphinx', '{4}{W}{U}{B}',
        'Flying\nWhen this creature is put into your graveyard from the battlefield, put it into your library third from the top.\nCascade (When you cast this spell, exile cards from the top of your library until you exile a nonland card that costs less. You may cast it without paying its mana cost. Put the exiled cards on the bottom in a random order.)',
        '5', '4'),
    'Legion Warboss': ('Creature — Goblin Soldier', '{2}{R}',
        'Mentor (Whenever this creature attacks, put a +1/+1 counter on target attacking creature with lesser power.)\nAt the beginning of combat on your turn, create a 1/1 red Goblin creature token. That token gains haste until end of turn and attacks this combat if able.',
        '2', '2'),
    'Order of Sacred Dusk': ('Creature — Vampire Knight', '{6}{W}{B}',
        "Convoke (Your creatures can help cast this spell. Each creature you tap while casting this spell pays for {1} or one mana of that creature's color.)\nFlying, lifelink, haste\nExalted (Whenever a creature you control attacks alone, that creature gets +1/+1 until end of turn.)\nOther Vampires you control have exalted.",
        '5', '5'),
    "Chandra's Ignition": ('Sorcery', '{3}{R}{R}',
        'Target creature you control deals damage equal to its power to each other creature and each opponent.',
        None, None),
    'Winds of Rath': ('Sorcery', '{3}{W}{W}',
        "Destroy all creatures that aren't enchanted. They can't be regenerated.",
        None, None),
    'Kindred Summons': ('Instant', '{5}{G}{G}',
        'Choose a creature type. Reveal cards from the top of your library until you reveal X creature cards of the chosen type, where X is the number of creatures you control of that type. Put those cards onto the battlefield, then shuffle the rest of the revealed cards into your library.',
        None, None),
}


def read(name):
    type_line, cost, text, power, toughness = REAL[name]
    return C.read(name, type_line, text, cost, 3, power, toughness, layout='split' if ' // ' in name else '')


def spell(text, cost='{2}{B}', type_line='Sorcery'):
    return C.read('Inventada', type_line, text, cost, 3)


def kinds(effects):
    return [effect.kind for effect in effects]


def fired(name):
    """{acontecimento: [tipos]} dos gatilhos que o bot aplica."""
    info = read(name)
    return {ready.trigger.event: kinds(ready.effects) for ready in triggers.read(info.name, info.type_line, info.text) if ready.effects}


# ================================================================ leitura
class FamilyReadingTests(SimpleTestCase):
    def test_magicas_que_antes_ficavam_na_mao(self):
        for name, expected in (
                ('Toxic Deluge', ['deluge']), ('Living Death', ['living_death']), ('Windfall', ['wheel']), ('Damning Verdict', ['cull']),
                ('Victimize', ['victimize']), ("Vraska's Fall", ['edict', 'poison']), ('Genesis Wave', ['dig']),
                ("Rishkar's Expertise", ['draws', 'freebie']), ('Syphon Mind', ['syphon']), ('Clone Legion', ['legion']),
                ('Fact or Fiction', ['piles']), ('Ponder', ['scry', 'draw']), ("Chandra's Ignition", ['ignition']), ('Winds of Rath', ['cull'])):
            info = read(name)
            self.assertTrue(info.playable, name)
            self.assertEqual(kinds(info.effects), expected, name)
            self.assertEqual(info.unread, [], name)

    def test_remocao_com_acompanhamento(self):
        self.assertEqual(kinds(read('Chaos Warp').effects[0].riders), ['warp'])
        self.assertEqual(kinds(read('Maelstrom Pulse').effects[0].riders), ['namesakes'])
        self.assertEqual([(rider.kind, rider.how) for rider in read('Feed the Swarm').effects[0].riders], [('lose', 'mv')])
        self.assertEqual(len(read('Hex').effects[0].riders), 6)
        self.assertEqual(len(read("Curtains' Call").effects[0].riders), 2)

    def test_tipo_de_criatura_escolhido(self):
        self.assertEqual(kinds(read('Kindred Dominance').effects), ['tribal'])
        self.assertEqual(kinds(read('Kindred Summons').effects[0].riders), ['summon'])

    def test_o_que_sobra_vai_para_a_pessoa(self):
        tempt = read('Tempt with Discovery')
        self.assertEqual(tempt.effects[0].kind, 'tutor')
        self.assertTrue(all(effect.kind == 'left' for effect in tempt.effects[1:]))
        self.assertIn('Each opponent may search their library', tempt.pending[0])
        self.assertEqual(read('Ponder').pending, ())

    def test_carta_de_duas_metades_joga_a_da_frente(self):
        dusk = read('Dusk // Dawn')
        self.assertTrue(dusk.playable)
        self.assertEqual((dusk.mana_cost, dusk.cmc, kinds(dusk.effects)), ('{2}{W}{W}', 4, ['wipe']))

    def test_nunca_ignora_custo_desvantagem_nem_alvo(self):
        for text in (
                'As an additional cost to cast this spell, exile the top nine cards of your library.\nDraw two cards.',
                'Draw three cards. You lose the game at the beginning of your next end step.',
                'Draw three cards. You skip your next turn.',
                'Draw two cards. Target opponent gains control of target permanent you control.',
                'Draw two cards unless target opponent pays {3}.',
                'Draw three cards. You can\'t cast spells this turn.'):
            self.assertFalse(spell(text).playable, text)

    def test_escolha_que_ele_recusa_nao_impede(self):
        info = spell('Draw two cards. You may exchange control of two target creatures.')
        self.assertTrue(info.playable)
        self.assertEqual(kinds(info.effects)[0], 'draw')


class TriggerReadingTests(SimpleTestCase):
    def test_palavras_chave_que_sao_gatilhos(self):
        self.assertEqual(fired('Watchful Radstag'), {'enters': ['evolve']})
        self.assertEqual(fired('River Kelpie'), {'dies_self': ['revive']})
        self.assertEqual(fired('Order of Sacred Dusk'), {'attacks_alone': ['boost']})
        self.assertEqual(fired('Legion Warboss')['attacks_self'], ['mentor'])
        self.assertEqual(fired('Crack in Time'), {'phase': ['vanish']})
        info = read('Bloated Contaminator')
        self.assertEqual([kinds(ready.effects) for ready in triggers.read(info.name, info.type_line, info.text)], [['poison'], ['proliferate']])
        self.assertIn('trample', info.keywords)

    def test_ravenous_guarda_o_x(self):
        rabbit = C.with_x(read('Jacked Rabbit'), 5)
        self.assertEqual((rabbit.etb_counters, kinds(rabbit.etb), rabbit.etb[0].need[1][1]), (5, ['draw'], 5))
        self.assertTrue(read('Jacked Rabbit').playable)

    def test_condicoes_sobre_a_carta_do_acontecimento(self):
        def qualifier(name, event):
            info = read(name)
            return [ready.qualifier for ready in triggers.read(info.name, info.type_line, info.text) if ready.trigger.event == event][0]
        self.assertEqual(qualifier("Vanquisher's Banner", 'cast'), ('type',))
        self.assertEqual(qualifier('Welcoming Vampire', 'enters'), ('power', 2, 'less'))
        self.assertEqual(qualifier('Tireless Tracker', 'sacrifice'), ('sacrificed',))
        self.assertEqual(fired('Firemane Commando'), {'attacks_many': ['draw']})

    def test_sacrificio_de_qualquer_um_conta(self):
        # O sacrificio que um bot faz e avisado (Watch.sacked); o de uma pessoa a mesa nao tem como distinguir, e ai nao dispara
        info = C.read('Inventada', 'Enchantment', 'Whenever an opponent sacrifices a creature, draw a card.', '{2}', 2)
        self.assertEqual([ready.effects for ready in triggers.read(info.name, info.type_line, info.text)][0][0].kind, 'draw')

    def test_prisao_em_duas_linhas(self):
        hunter = read('Fiend Hunter')
        self.assertEqual([(effect.kind, effect.until, effect.target.others) for effect in hunter.etb], [('remove', True, True)])
        self.assertEqual(triggers.for_person(hunter), [])

    def test_entra_com_marcadores(self):
        tome = read('Tome of Legends').etb[0]
        self.assertEqual((tome.kind, tome.how, tome.amount, tome.on), ('mark', 'page', 1, 'self'))
        titan = C.read('Inventada', 'Creature — Giant', 'This creature enters with X +1/+1 counters on it, where X is the number of other creatures you control.',
                       '{4}{G}', 5, '0', '1')
        self.assertEqual(kinds(titan.etb), ['counted'])

    def test_ficha_com_texto_entre_aspas(self):
        pest = triggers.read(*[getattr(read('Beledros Witherbloom'), key) for key in ('name', 'type_line', 'text')])[0].effects[0]
        self.assertEqual(pest.token['abilities'], 'When this creature dies, you gain 1 life.')

    def test_auras_e_equipamentos(self):
        vow = read('Vow of Duty')
        self.assertEqual((vow.attach_power, vow.attach_keywords, vow.attach_lock, vow.unread), (2, ('vigilance',), False, []))
        self.assertEqual(set(read('Whispersilk Cloak').attach_keywords), {'unblockable', 'shroud'})

    def test_dois_adjetivos_negados(self):
        target = read('Shriekmaw').etb[0].target
        self.assertEqual((target.exclude, target.not_colors), (('artifact',), ('B',)))

    def test_cascata_so_ao_conjurar(self):
        sphinx = read('Enigma Sphinx')
        self.assertEqual((kinds(sphinx.cast_effects), kinds(sphinx.etb)), (['cascade'], []))

    def test_sobra_de_gatilho_so_quando_a_parte_principal_foi_lida(self):
        self.assertEqual(phrases.tell('Exchange life totals with target player. Draw a card.', subject='self').effects, [])
        left = phrases.tell('Each opponent loses 2 life. Then for each opponent who has less life than you, create a 1/3 black Demon creature token.', subject='self')
        self.assertEqual(kinds(left.effects), ['drain', 'left'])


# ================================================================ na mesa
class FamilyTableTests(BotTableBase):
    """As cartas de REAL entram com custo generico: o teste e do efeito, nao da cor."""

    def real(self, gp, name, zone='hand', cost=None, **extra):
        type_line, printed, text, power, toughness = REAL[name]
        card = make_card(name, type_line, printed if cost is None else cost, text, power, toughness)
        if ' // ' in name:
            card.layout = 'split'
            card.save()
        return GameObject.objects.create(game=self.game, card=card, owner=gp, controller=gp, zone=zone, **extra)

    def made(self, gp, name, power, toughness, zone='battlefield', type_line='Creature — Elf', text='', cost='{9}{G}', **extra):
        return GameObject.objects.create(game=self.game, card=make_card(name, type_line, cost, text, str(power), str(toughness)),
                                         owner=gp, controller=gp, zone=zone, **extra)

    def start(self, lands=6):
        self.clear(self.bot)
        self.clear(self.me)
        self.lands(self.bot, lands)

    def applier(self, own=None, seat=None):
        gp = seat or self.bot
        applier = Applier(self.game.id, Actor(self.game.id, gp), brain_for('bom', random.Random(3)), 'Teste')
        applier.self_id = str(own.id) if own is not None else ''
        return applier

    def cast(self, name, **known):
        """Aplica os efeitos da magica como turn.execute faz."""
        applier = self.applier()
        applier.run(C.with_x(read(name), known['x']).effects if 'x' in known else read(name).effects)
        self.assertEqual(applier.skipped, [], name)
        return applier

    def fire(self, *events, watch=None):
        return triggers.resolve(str(self.game.id), list(events), rng=random.Random(3))

    def counters(self, obj, kind='+1/+1'):
        return int((GameObject.objects.get(id=obj.id).counters or {}).get(kind) or 0)

    def tokens(self, gp, name):
        return GameObject.objects.filter(game=self.game, controller=gp, zone='battlefield', is_token=True, token_name=name)

    def worth(self, name, effect=None):
        view = fresh(self.game.id, self.bot.seat_position)
        return value_of(brain_for('bom', random.Random(3)), view, effect or read(name).effects[0], True)

    # ---- magicas
    def test_deluge_paga_a_vida_que_mata_so_o_que_vale(self):
        self.start()
        self.made(self.me, 'Grande', 5, 4)
        self.made(self.me, 'Medio', 3, 3)
        before = self.life(self.bot)
        self.cast('Toxic Deluge')
        self.assertEqual(GameObject.objects.filter(game=self.game, owner=self.me, zone='graveyard').count(), 2)
        self.assertEqual(before - self.life(self.bot), 4)

    def test_nao_varre_a_propria_mesa(self):
        self.start()
        for number in range(3):
            self.made(self.bot, 'Meu %d' % number, 4, 4)
        self.made(self.me, 'Unico', 1, 1)
        for name in ('Toxic Deluge', 'Winds of Rath', 'Damning Verdict'):
            worth = self.worth(name)
            self.assertTrue(worth <= 0 or worth == HOLD, (name, worth))

    def test_chaos_warp_troca_pelo_topo(self):
        self.start()
        prey = self.made(self.me, 'Presa', 6, 6)
        GameObject.objects.filter(game=self.game, owner=self.me, zone='library').delete()
        self.cast('Chaos Warp')
        # a biblioteca estava vazia: a propria carta embaralhada e a revelada, e volta por ser permanente
        self.assertEqual(self.zone(prey), 'battlefield')
        self.assertTrue(GameAction.objects.filter(game=self.game).exists())

    def test_maelstrom_pulse_leva_as_de_mesmo_nome(self):
        self.start()
        for _ in range(3):
            self.made(self.me, 'Gemeo', 3, 3)
        other = self.made(self.me, 'Outro', 1, 1)
        self.cast('Maelstrom Pulse')
        self.assertEqual(GameObject.objects.filter(game=self.game, owner=self.me, zone='graveyard', card__name='Gemeo').count(), 3)
        self.assertEqual(self.zone(other), 'battlefield')

    def test_windfall_compra_o_da_maior_mao(self):
        self.start()
        for _ in range(5):
            self.put(self.me, 'Forest', 'hand')
        self.put(self.bot, 'Forest', 'hand')
        self.assertGreater(self.worth('Windfall'), 0)
        self.cast('Windfall')
        self.assertEqual(GameObject.objects.filter(game=self.game, owner=self.bot, zone='hand').count(), 5)
        self.assertEqual(GameObject.objects.filter(game=self.game, owner=self.me, zone='hand').count(), 5)

    def test_syphon_mind_compra_por_descarte(self):
        self.start()
        self.put(self.me, 'Forest', 'hand')
        applier = self.cast('Syphon Mind')
        self.assertTrue(any('descart' in item for item in applier.todo + applier.parts))       # a pessoa escolhe o que descarta
        self.assertEqual(GameObject.objects.filter(game=self.game, owner=self.bot, zone='hand').count(), 1)

    def test_living_death_troca_campo_por_cemiterio(self):
        self.start()
        mine = self.made(self.bot, 'Do cemiterio', 7, 7, zone='graveyard')
        theirs = self.made(self.me, 'Do campo', 5, 5)
        self.cast('Living Death')
        self.assertEqual((self.zone(mine), self.zone(theirs)), ('battlefield', 'graveyard'))

    def test_o_que_sobrou_vira_tarefa(self):
        self.start()
        applier = self.cast('Tempt with Discovery')
        self.assertTrue(any('Each opponent may search' in item for item in applier.todo))

    def test_metade_da_frente_e_paga_e_conjurada(self):
        self.start(0)
        card = make_card('Plains', 'Basic Land — Plains', '', '({T}: Add {W}.)')
        for _ in range(4):
            GameObject.objects.create(game=self.game, card=card, owner=self.bot, controller=self.bot, zone='battlefield')
        big = self.made(self.me, 'Gigante', 6, 6)
        self.made(self.me, 'Gigante 2', 5, 5)
        dusk = self.real(self.bot, 'Dusk // Dawn')
        self.turn_of(self.bot)
        self.run_bot()
        self.assertEqual((self.zone(dusk), self.zone(big)), ('graveyard', 'graveyard'))
        self.assertEqual(GameObject.objects.filter(game=self.game, owner=self.bot, zone='battlefield', card__name='Plains', is_tapped=True).count(), 4)

    # ---- gatilhos
    def test_evolve_compara_poder_e_resistencia(self):
        self.start()
        stag = self.real(self.bot, 'Watchful Radstag', 'battlefield')
        big = self.made(self.bot, 'Grande', 5, 5)
        small = self.made(self.bot, 'Pequeno', 1, 1)
        for obj in (big, small):
            self.fire({'kind': 'enters', 'seat': 1, 'id': str(obj.id), 'name': obj.card.name, 'thing': triggers.T.describe_thing(obj.card.type_line)})
        self.assertEqual(self.counters(stag), 1)

    def test_persist_volta_uma_vez(self):
        self.start()
        kelpie = self.real(self.bot, 'River Kelpie', 'battlefield')
        for expected in ('battlefield', 'graveyard'):
            watch = triggers.open_watch(self.game.id)
            self.act(self.bot, 'move_card', {'object_id': str(kelpie.id), 'zone': 'graveyard'})
            triggers.close_watch(watch)
            triggers.flush(str(self.game.id), rng=random.Random(3))
            if watch is not None and self.zone(kelpie) == 'graveyard' and expected == 'battlefield':
                events = watch.diff()
                self.fire(*events)
            self.assertEqual(self.zone(kelpie), expected)
        self.assertEqual(GameObject.objects.get(id=kelpie.id).zone, 'graveyard')

    def test_hangarback_conta_os_marcadores_que_tinha(self):
        self.start()
        walker = self.real(self.bot, 'Hangarback Walker', 'battlefield', counters={'+1/+1': 3})
        watch = triggers.Watch(self.game.id)
        self.act(self.bot, 'move_card', {'object_id': str(walker.id), 'zone': 'graveyard'})
        self.fire(*watch.diff())
        self.assertEqual(self.tokens(self.bot, 'Thopter').count(), 3)

    def test_warstorm_surge_usa_o_poder_de_quem_entrou(self):
        self.start()
        self.real(self.bot, 'Warstorm Surge', 'battlefield')
        obj = self.made(self.bot, 'Grande', 5, 5)
        before = self.life(self.me)
        self.fire({'kind': 'enters', 'seat': 1, 'id': str(obj.id), 'name': 'Grande', 'thing': triggers.T.describe_thing('Creature — Elf')})
        self.assertEqual(before - self.life(self.me), 5)

    def test_shark_typhoon_faz_a_ficha_do_tamanho_da_magica(self):
        self.start()
        self.real(self.bot, 'Shark Typhoon', 'battlefield')
        card = GameObject.objects.create(game=self.game, card=make_card('Magica', 'Sorcery', '{3}{G}', 'Draw a card.'),
                                         owner=self.bot, controller=self.bot, zone='graveyard')
        self.fire({'kind': 'cast', 'seat': 1, 'id': str(card.id), 'name': 'Magica', 'thing': triggers.T.describe_thing('Sorcery')})
        shark = self.tokens(self.bot, 'Shark').get()
        self.assertEqual((str(shark.token_power), str(shark.token_toughness)), ('4', '4'))

    def test_vanishing_tira_marcador_e_sacrifica(self):
        self.start()
        crack = self.real(self.bot, 'Crack in Time', 'battlefield', counters={'time': 2})
        self.fire({'kind': 'phase', 'phase': 'upkeep', 'active': 1})
        self.assertEqual((self.zone(crack), self.counters(crack, 'time')), ('battlefield', 1))
        self.fire({'kind': 'phase', 'phase': 'upkeep', 'active': 1})
        self.assertEqual(self.zone(crack), 'graveyard')

    def test_tenente_so_com_o_comandante_em_campo(self):
        self.start()
        self.real(self.bot, 'Loyal Apprentice', 'battlefield')
        self.fire({'kind': 'phase', 'phase': 'combat_begin', 'active': 1})
        self.assertEqual(self.tokens(self.bot, 'Thopter').count(), 0)
        GameObject.objects.filter(game=self.game, owner=self.bot, is_commander=True).update(zone='battlefield')
        self.fire({'kind': 'phase', 'phase': 'combat_begin', 'active': 1})
        self.assertEqual(self.tokens(self.bot, 'Thopter').count(), 1)

    def test_tipo_escolhido_dispara_so_o_dele(self):
        self.start()
        banner = self.real(self.bot, "Vanquisher's Banner", 'battlefield')
        from . import seats
        seats.change_seat(self.game.id, 1, lambda mine: mine.update(chosen={str(banner.id): 'Elf'}))
        for number, type_line in enumerate(('Creature — Elf', 'Creature — Goblin')):
            card = self.made(self.bot, 'Magica %d' % number, 1, 1, type_line=type_line)
            self.fire({'kind': 'cast', 'seat': 1, 'id': str(card.id), 'name': card.card.name, 'thing': triggers.T.describe_thing(type_line)})
        self.assertEqual(GameObject.objects.filter(game=self.game, owner=self.bot, zone='hand').count(), 1)

    def test_atacantes_da_mesma_leva(self):
        self.start()
        hero = self.real(self.bot, 'Hero of Bladehold', 'battlefield')
        mate = self.made(self.bot, 'Colega', 2, 2)
        view = fresh(self.game.id, 1)
        from types import SimpleNamespace
        attackers = triggers.attack(SimpleNamespace(game=self.fresh_game(), seat=1, rng=random.Random(3)), 0,
                                    [view.perm(str(hero.id)), view.perm(str(mate.id))])
        powers = {perm.name: perm.power for perm in attackers}
        self.assertEqual(powers['Colega'], 3)                       # battle cry
        self.assertEqual(len(attackers), 4)                         # os dois soldados entram atacando
        self.assertEqual(powers['Hero of Bladehold'], 3)

    def test_exalted_so_atacando_sozinho(self):
        self.start()
        self.real(self.bot, 'Order of Sacred Dusk', 'battlefield')
        one, two = self.made(self.bot, 'Um', 2, 2), self.made(self.bot, 'Dois', 2, 2)

        def event(obj):
            return {'kind': 'attacks', 'seat': 1, 'id': str(obj.id), 'name': obj.card.name, 'defender': 0, 'thing': triggers.T.describe_thing('Creature — Elf')}
        self.fire(event(one), event(two))
        self.assertEqual(fresh(self.game.id, 1).perm(str(one.id)).power, 2)
        self.fire(event(one))
        self.assertEqual(fresh(self.game.id, 1).perm(str(one.id)).power, 3)

    def test_fiend_hunter_prende_e_devolve(self):
        self.start()
        prey = self.made(self.me, 'Presa', 6, 6)
        hunter = self.real(self.bot, 'Fiend Hunter', cost='{2}{G}')
        self.turn_of(self.bot)
        self.run_bot()
        self.assertEqual((self.zone(hunter), self.zone(prey)), ('battlefield', 'exile'))
        self.act(self.bot, 'move_card', {'object_id': str(hunter.id), 'zone': 'graveyard'})
        open_jails(self.fresh_game(), self.state())
        self.assertEqual(self.zone(prey), 'battlefield')

    def test_myr_retriever_nao_pega_a_si_mesmo(self):
        self.start()
        myr = self.real(self.bot, 'Myr Retriever', 'battlefield')
        watch = triggers.Watch(self.game.id)
        self.act(self.bot, 'move_card', {'object_id': str(myr.id), 'zone': 'graveyard'})
        self.fire(*watch.diff())
        self.assertEqual(self.zone(myr), 'graveyard')

    def test_marcadores_ao_entrar_e_reanimar_cobra_a_vida(self):
        self.start()
        self.made(self.bot, 'Morta', 6, 6, zone='graveyard')
        before = self.life(self.bot)
        delver = self.real(self.bot, 'Phyrexian Delver', cost='{3}{G}')
        self.turn_of(self.bot)
        self.run_bot()
        self.assertEqual(self.zone(delver), 'battlefield')
        self.assertEqual(GameObject.objects.filter(game=self.game, owner=self.bot, zone='battlefield', card__name='Morta').count(), 1)
        self.assertEqual(before - self.life(self.bot), 10)
        tome = self.real(self.bot, 'Tome of Legends', cost='{2}')
        applier = self.applier(tome)
        GameObject.objects.filter(id=tome.id).update(zone='battlefield')
        applier.run(read('Tome of Legends').etb, spell=False)
        self.assertEqual(self.counters(tome, 'page'), 1)
