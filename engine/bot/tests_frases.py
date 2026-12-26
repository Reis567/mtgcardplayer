"""BOT (frente bot-cartas, rodada 6): frases montadas por pecas (phrases.py) e os efeitos novos (deeds.py).

Os textos em REAL sao os do banco de cartas, com o custo de verdade: aqui o efeito e aplicado direto na mesa,
sem o bot decidir se vale a pena. O que cada teste confere e o que a carta faz NA MESA.
"""
import random

from django.test import SimpleTestCase

from game.models import Game, GameObject

from engine import bonus

from . import cards as C
from . import effects as E
from . import phrases, seats, triggers
from .actor import actor_for_seat
from .brains import brain_for
from .tests import BotTableBase, make_card
from .view import read_table

REAL = {
    'Wheel of Fortune': ('Sorcery', '{2}{R}', None, None,
        'Each player discards their hand, then draws seven cards.'),
    'Thoughtseize': ('Sorcery', '{B}', None, None,
        'Target player reveals their hand. You choose a nonland card from it. That player discards that card. You lose 2 life.'),
    "Marchesa's Decree": ('Enchantment', '{3}{B}', None, None,
        "When this enchantment enters, you become the monarch.\nWhenever a creature attacks you or a planeswalker you control, that creature's controller loses 1 life."),
    'Craterhoof Behemoth': ('Creature — Beast', '{5}{G}{G}{G}', '5', '5',
        'Haste\nWhen this creature enters, creatures you control gain trample and get +X/+X until end of turn, where X is the number of creatures you control.'),
    'Shamanic Revelation': ('Sorcery', '{3}{G}{G}', None, None,
        'Draw a card for each creature you control.\nFerocious — You gain 4 life for each creature you control with power 4 or greater.'),
    'Infest': ('Sorcery', '{1}{B}{B}', None, None,
        'All creatures get -2/-2 until end of turn.'),
    'Cloudshift': ('Instant', '{W}', None, None,
        'Exile target creature you control, then return that card to the battlefield under your control.'),
    'Threaten': ('Sorcery', '{2}{R}', None, None,
        'Untap target creature and gain control of it until end of turn. That creature gains haste until end of turn. (It can attack and {T} this turn.)'),
    'Dreadhorde Invasion': ('Enchantment', '{1}{B}', None, None,
        "At the beginning of your upkeep, you lose 1 life and amass Zombies 1. (Put a +1/+1 counter on an Army you control. It's also a Zombie. If you don't control an Army, create a 0/0 black Zombie Army creature token first.)\nWhenever a Zombie token you control with power 6 or greater attacks, it gains lifelink until end of turn."),
    'Kalonian Hydra': ('Creature — Hydra', '{3}{G}{G}', '0', '0',
        'Trample\nThis creature enters with four +1/+1 counters on it.\nWhenever this creature attacks, double the number of +1/+1 counters on each creature you control.'),
    'Forked Bolt': ('Sorcery', '{R}', None, None,
        'Forked Bolt deals 2 damage divided as you choose among one or two targets.'),
    'Merfolk Branchwalker': ('Creature — Merfolk Scout', '{1}{G}', '2', '1',
        "When this creature enters, it explores. (Reveal the top card of your library. Put that card into your hand if it's a land. Otherwise, put a +1/+1 counter on this creature, then put the card back or put it into your graveyard.)"),
    'Whip of Erebos': ('Legendary Enchantment Artifact', '{2}{B}{B}', None, None,
        'Creatures you control have lifelink.\n{2}{B}{B}, {T}: Return target creature card from your graveyard to the battlefield. It gains haste. Exile it at the beginning of the next end step. If it would leave the battlefield, exile it instead of putting it anywhere else. Activate only as a sorcery.'),
    'Mayhem Devil': ('Creature — Devil', '{1}{B}{R}', '3', '3',
        'Whenever a player sacrifices a permanent, this creature deals 1 damage to any target.'),
    'Waste Not': ('Enchantment', '{1}{B}', None, None,
        'Whenever an opponent discards a creature card, create a 2/2 black Zombie creature token.\nWhenever an opponent discards a land card, add {B}{B}.\nWhenever an opponent discards a noncreature, nonland card, draw a card.'),
    'Karlov of the Ghost Council': ('Legendary Creature — Spirit Advisor', '{W}{B}', '2', '2',
        'Whenever you gain life, put two +1/+1 counters on Karlov.\n{W}{B}, Remove six +1/+1 counters from Karlov: Exile target creature.'),
    'Massacre Wurm': ('Creature — Phyrexian Wurm', '{3}{B}{B}{B}', '6', '5',
        'When this creature enters, creatures your opponents control get -2/-2 until end of turn.\nWhenever a creature an opponent controls dies, that player loses 2 life.'),
    'Sneak Attack': ('Enchantment', '{3}{R}', None, None,
        '{R}: You may put a creature card from your hand onto the battlefield. That creature gains haste. Sacrifice the creature at the beginning of the next end step.'),
    'Reveillark': ('Creature — Elemental', '{4}{W}', '4', '3',
        "Flying\nWhen this creature leaves the battlefield, return up to two target creature cards with power 2 or less from your graveyard to the battlefield.\nEvoke {5}{W} (You may cast this spell for its evoke cost. If you do, it's sacrificed when it enters.)"),
    'Fleshbag Marauder': ('Creature — Zombie Warrior', '{2}{B}', '3', '1',
        'When this creature enters, each player sacrifices a creature of their choice.'),
    'Hardened Scales': ('Enchantment', '{G}', None, None,
        'If one or more +1/+1 counters would be put on a creature you control, that many plus one +1/+1 counters are put on it instead.'),
    'Mulldrifter': ('Creature — Elemental', '{4}{U}', '2', '2',
        "Flying\nWhen this creature enters, draw two cards.\nEvoke {2}{U} (You may cast this spell for its evoke cost. If you do, it's sacrificed when it enters.)"),
    'Mutavault': ('Land', '', None, None,
        "{T}: Add {C}.\n{1}: This land becomes a 2/2 creature with all creature types until end of turn. It's still a land."),
    "Smuggler's Copter": ('Artifact — Vehicle', '{2}', '3', '3',
        'Flying\nWhenever this Vehicle attacks or blocks, you may draw a card. If you do, discard a card.\nCrew 1 (Tap any number of creatures you control with total power 1 or more: This Vehicle becomes an artifact creature until end of turn.)'),
    'Heart of Kiran': ('Legendary Artifact — Vehicle', '{2}', '4', '4',
        "Flying, vigilance\nCrew 3 (Tap any number of creatures you control with total power 3 or more: This Vehicle becomes an artifact creature until end of turn.)\nYou may remove a loyalty counter from a planeswalker you control rather than pay Heart of Kiran's crew cost."),
    'Wild Growth': ('Enchantment — Aura', '{G}', None, None,
        'Enchant land\nWhenever enchanted land is tapped for mana, its controller adds an additional {G}.'),
    'Authority of the Consuls': ('Enchantment', '{W}', None, None,
        'Creatures your opponents control enter tapped.\nWhenever a creature an opponent controls enters, you gain 1 life.'),
    'Flayer Husk': ('Artifact — Equipment', '{1}', None, None,
        'Living weapon (When this Equipment enters, create a 0/0 black Phyrexian Germ creature token, then attach this to it.)\nEquipped creature gets +1/+1.\nEquip {2}'),
    "Hero's Blade": ('Artifact — Equipment', '{2}', None, None,
        'Equipped creature gets +3/+2.\nWhenever a legendary creature you control enters, you may attach this Equipment to it.\nEquip {4} ({4}: Attach to target creature you control. Equip only as a sorcery.)'),
    'Mentor of the Meek': ('Creature — Human Soldier', '{2}{W}', '2', '2',
        'Whenever another creature you control with power 2 or less enters, you may pay {1}. If you do, draw a card.'),
    'Titan of Industry': ('Creature — Elemental', '{4}{G}{G}{G}', '7', '7',
        'Reach, trample\nWhen this creature enters, choose two —\n• Destroy target artifact or enchantment.\n• Target player gains 5 life.\n• Create a 4/4 green Rhino Warrior creature token.\n• Put a shield counter on a creature you control.'),
    'Syndic of Tithes': ('Creature — Human Cleric', '{1}{W}', '2', '2',
        'Extort (Whenever you cast a spell, you may pay {W/B}. If you do, each opponent loses 1 life and you gain that much life.)'),
    'Junji, the Midnight Sky': ('Legendary Creature — Dragon Spirit', '{3}{B}{B}', '5', '5',
        'Flying, menace\nWhen Junji dies, choose one —\n• Each opponent discards two cards and loses 2 life.\n• Put target non-Dragon creature card from a graveyard onto the battlefield under your control. You lose 2 life.'),
    'Weaponcraft Enthusiast': ('Creature — Aetherborn Artificer', '{2}{B}', '0', '1',
        'Fabricate 2 (When this creature enters, put two +1/+1 counters on it or create two 1/1 colorless Servo artifact creature tokens.)'),
    'Monastery Swiftspear': ('Creature — Human Monk', '{R}', '1', '2',
        'Haste\nProwess (Whenever you cast a noncreature spell, this creature gets +1/+1 until end of turn.)'),
}


def info_of(name):
    type_line, cost, power, toughness, text = REAL[name]
    return C.read(name, type_line, text, cost, 0, power, toughness, '', 'normal', '')


def ready_of(name, event):
    return [ready for ready in triggers.read(name, REAL[name][0], REAL[name][4]) if ready.trigger.event == event]


def kinds(effects):
    return [effect.kind for effect in effects]


class PhraseTests(SimpleTestCase):
    """Peca por peca: o que e lido, e o que continua recusado."""

    def one(self, text):
        info = C.read_text(text)
        self.assertTrue(info.ok, text)
        return info.effects[0]

    def test_conta_dentro_do_efeito(self):
        draw = self.one('Draw a card for each creature you control with power 4 or greater.')
        self.assertIn(draw.kind, ('draw', 'draws', 'counted'))
        lose = self.one('Each opponent loses X life, where X is the number of artifacts you control.')
        self.assertIn(lose.kind, ('counted', 'drains'))
        self.assertTrue(lose.count)

    def test_grupo_com_other_nao_atinge_a_propria_carta(self):
        self.assertEqual(self.one('Destroy all other creatures.').on, 'others')
        self.assertEqual(self.one('Destroy all creatures.').on, '')
        for text in ('Each other creature you control gets +1/+1 until end of turn.', 'Put a +1/+1 counter on each other creature you control.'):
            effect = self.one(text)
            self.assertTrue(effect.on == 'others' or effect.how == 'other' or effect.target.others, text)

    def test_recusa_o_que_nao_e_uma_frase_fechada(self):
        for text in ('Draw a card for each creature that died this way.',
                     'Destroy all creatures except for the one with the greatest power.',
                     'Each player chooses a creature. Destroy the rest.',
                     'Exile target creature an opponent chooses.',
                     'Creatures you control get +1/+1 until end of turn for each colour of mana spent to cast this spell.',
                     'Destroy target creature unless its controller pays 3 life.',
                     'Put a +1/+1 counter on each creature that attacked this turn.',
                     'Target player draws a card for each card in their hand and each card in yours.',
                     'Return all cards exiled with ~ to the battlefield.',
                     'Exactly two target creatures get -1/-1 until end of turn.'):
            with self.subTest(text=text):
                self.assertFalse(C.read_text(text).ok)

    def test_that_player_e_quem_causou_o_gatilho(self):
        (drop,) = ready_of('Massacre Wurm', triggers.T.DIES)
        self.assertEqual([(effect.kind, effect.amount, effect.who) for effect in drop.effects], [('hurt', 2, 'event')])
        # fora de um gatilho com jogador, "that player" nao quer dizer nada
        self.assertFalse(C.read_text('That player loses 2 life.').ok)

    def test_linha_que_a_mesa_soma_e_a_que_ela_nao_soma(self):
        for line, sums in (('Commander creatures you control get +2/+2.', True), ('Equipped creatures you control get +1/+1.', False),
                           ('Nonblack creatures get -1/-1.', False), ('Creatures you control have trample.', True),
                           ('Creatures you control have "{T}: Add {G}."', False),
                           ("Creatures you control get +1/+1 and can't be blocked by Walls.", False)):
            with self.subTest(line=line):
                self.assertEqual(bonus.applied_line('Teste', 'Enchantment', line), sums)

    def test_o_que_sobra_para_a_pessoa_e_so_o_obrigatorio(self):
        self.assertEqual(triggers.for_person(info_of('Hardened Scales')), [])            # repeats.py soma o marcador
        whole = C.read('Teste', 'Enchantment', 'If an opponent would mill one or more cards, they mill twice that many cards instead.', '{1}', 1, None, None)
        self.assertEqual(triggers.for_person(whole), whole.unread)
        # evocar, exercer, ativar: o bot nao faz, e nao ha nada para ninguem aplicar
        odd = C.read('Teste', 'Creature — Elf', 'You may exert ~ as it attacks.\n{2}, {T}: Choose a color at random.\n'
                     'Whenever ~ attacks, exchange control of two target lands.', '{2}', 2, '2', '2')
        self.assertEqual(triggers.for_person(odd), ['Whenever ~ attacks, exchange control of two target lands.'])


    def test_palavra_chave_vale_pelo_texto_inteiro(self):
        self.assertEqual(phrases.spell_out('Flying, prowess'), 'Flying\nWhenever you cast a noncreature spell, ~ gets +1/+1 until end of turn.')
        self.assertEqual(phrases.spell_out('Artifacts and creatures your opponents control enter tapped.'),
                         'Whenever an artifact or creature an opponent controls enters, tap it.')
        self.assertEqual(phrases.spell_out('Flying, vigilance'), 'Flying, vigilance')
        for name, event, kind in (('Monastery Swiftspear', triggers.T.CAST, 'boost'), ('Syndic of Tithes', triggers.T.CAST, 'trade'),
                                  ('Authority of the Consuls', triggers.T.ENTERS, 'tap')):
            with self.subTest(name=name):
                self.assertIn(kind, [effect.kind for ready in ready_of(name, event) for effect in ready.effects])
                self.assertEqual(triggers.for_person(info_of(name)), [])
        self.assertEqual(kinds(info_of('Weaponcraft Enthusiast').etb), ['modal'])
        self.assertEqual(kinds(info_of('Flayer Husk').etb), ['tokens', 'attach'])

    def test_modos_num_gatilho(self):
        modal = info_of('Titan of Industry').etb[0]
        self.assertEqual((modal.kind, modal.take, modal.how), ('modal', 2, 'exact'))
        (junji,) = ready_of('Junji, the Midnight Sky', triggers.T.DIES_SELF)[:1] or [None]
        self.assertIsNotNone(junji)

    def test_o_mesmo_jogador_nas_duas_metades(self):
        self.assertEqual(kinds(C.read_text('Each opponent discards two cards and loses 2 life.').effects), ['strip', 'drain'])
        self.assertEqual(kinds(C.read_text('Any number of target players each lose 2 life and sacrifice a creature of their choice.').effects),
                         ['drain', 'edict'])
        # um alvo so: as duas metades teriam de cair no mesmo jogador, e isso o bot nao garante
        self.assertFalse(C.read_text('Target player discards two cards and gains 2 life.').ok)

    def test_vira_criatura_so_quando_o_texto_e_simples(self):
        (vault,) = [ability for ability in info_of('Mutavault').abilities if kinds(ability.effects) == ['animate']]
        self.assertTrue(vault.early)
        for text in ('{2}{R}{G}: Until end of turn, this land becomes a 3/3 red and green Elemental creature with "Whenever this creature '
                     'attacks, put a +1/+1 counter on it." It\'s still a land.',
                     '{3}: This land becomes a 3/3 Elemental creature. It\'s still a land.'):
            self.assertEqual(C.read('Teste', 'Land', text, '', 0).abilities, ())
        self.assertEqual(C.read('Teste', 'Creature — Elf', '{3}: This creature becomes a 5/5 Beast creature until end of turn.', '{1}', 1, '1', '1').abilities, ())


class DeedTests(BotTableBase):
    levels = ('hard', 'medio')

    def setUp(self):
        super().setUp()
        self.third = self.seat(2)
        for gp in (self.me, self.bot, self.third):
            self.clear(gp)
        Game.objects.filter(id=self.game.id).update(active_player_seat=1, current_phase='main1', turn_number=4)

    def real(self, gp, name, zone='battlefield', **extra):
        type_line, cost, power, toughness, text = REAL[name]
        return GameObject.objects.create(game=self.game, card=make_card(name, type_line, cost, text, power, toughness), owner=gp,
                                         controller=gp, zone=zone, **extra)

    def apply(self, effects, own=None, event=None, spell=True):
        """Aplica os efeitos como o bot do assento 1. Devolve as frases do registro."""
        game = self.fresh_game()
        applier = E.Applier(game.id, actor_for_seat(game, 1), brain_for('hard', random.Random(1)), 'Teste', inner=True)
        applier.self_id, applier.event = str(own.id) if own else '', event or {}
        applier.run(list(effects), spell=spell)
        self.assertEqual(applier.skipped, [])
        self.todo = applier.todo
        return applier.parts

    def fire(self, name, event, own, **data):
        (ready,) = ready_of(name, event)
        return self.apply(ready.effects, own, data, spell=False)

    def count(self, gp, zone, **where):
        return GameObject.objects.filter(game=self.game, owner=gp, zone=zone, **where).count()

    def counters(self, obj):
        return GameObject.objects.get(id=obj.id).counters or {}

    def temp(self, obj):
        found = next(perm for perm in read_table(self.fresh_game(), me=1).field if perm.id == str(obj.id))
        return found.power, found.toughness, set(found.keywords)

    def test_roda_de_descarte(self):
        for gp in (self.me, self.bot, self.third):
            self.put(gp, 'Forest', 'hand')
        self.assertEqual(self.apply(info_of('Wheel of Fortune').effects), ['cada jogador descartou a mão e comprou 7 cartas'])
        for gp in (self.me, self.bot, self.third):
            self.assertEqual((self.count(gp, 'hand'), self.count(gp, 'graveyard')), (7, 1))

    def test_olha_a_mao_e_escolhe_o_descarte(self):
        self.put(self.me, 'Forest', 'hand')
        wurm = self.put(self.me, 'Craw Wurm', 'hand')
        said = self.apply(info_of('Thoughtseize').effects)
        self.assertEqual((self.zone(wurm), self.count(self.me, 'hand')), ('graveyard', 1))
        self.assertIn('fez descartar Craw Wurm', said)
        self.assertEqual(self.life(self.bot), 38)

    def test_monarca_compra_no_fim_do_turno_e_passa_com_dano_de_combate(self):
        decree = self.real(self.bot, "Marchesa's Decree")
        self.assertEqual(self.apply(info_of("Marchesa's Decree").etb, decree, spell=False), ['virou o monarca'])
        hand = self.count(self.bot, 'hand')
        triggers.phase_duties(str(self.game.id), {'kind': 'phase', 'phase': 'end', 'active': 1}, inner=True)
        self.assertEqual(self.count(self.bot, 'hand'), hand + 1)
        # no fim do turno de outro jogador o monarca nao compra
        triggers.phase_duties(str(self.game.id), {'kind': 'phase', 'phase': 'end', 'active': 0}, inner=True)
        self.assertEqual(self.count(self.bot, 'hand'), hand + 1)

    def test_bonus_pelo_numero_de_criaturas_conta_a_propria(self):
        hoof = self.real(self.bot, 'Craterhoof Behemoth')
        bears = self.put(self.bot, 'Grizzly Bears', 'battlefield')
        theirs = self.put(self.me, 'Grizzly Bears', 'battlefield')
        self.apply(info_of('Craterhoof Behemoth').etb, hoof, spell=False)
        self.assertEqual(self.temp(bears)[:2], (4, 4))
        self.assertIn('trample', self.temp(bears)[2])
        self.assertEqual(self.temp(theirs)[:2], (2, 2))

    def test_vida_por_criatura_forte(self):
        for name in ('Craw Wurm', 'Grizzly Bears'):
            self.put(self.bot, name, 'battlefield')
        self.apply(info_of('Shamanic Revelation').effects)
        self.assertEqual((self.count(self.bot, 'hand'), self.life(self.bot)), (2, 44))

    def test_menos_dois_em_todos_mata_quem_tem_dois(self):
        bears = self.put(self.me, 'Grizzly Bears', 'battlefield')
        wurm = self.put(self.me, 'Craw Wurm', 'battlefield')
        self.apply(info_of('Infest').effects)
        self.assertEqual((self.zone(bears), self.zone(wurm)), ('graveyard', 'battlefield'))
        self.assertEqual(self.temp(wurm)[:2], (4, 2))

    def test_entrar_encolhe_so_os_dos_oponentes_e_quem_perde_criatura_perde_vida(self):
        wurm = self.real(self.bot, 'Massacre Wurm')
        mine = self.put(self.bot, 'Grizzly Bears', 'battlefield')
        theirs = self.put(self.me, 'Grizzly Bears', 'battlefield')
        self.apply(info_of('Massacre Wurm').etb, wurm, spell=False)
        self.assertEqual((self.zone(mine), self.zone(theirs)), ('battlefield', 'graveyard'))
        self.fire('Massacre Wurm', triggers.T.DIES, wurm, player=0)
        self.assertEqual((self.life(self.me), self.life(self.third)), (38, 40))

    def test_piscar_usa_de_novo_o_entrar_em_campo(self):
        drifter = self.real(self.bot, 'Mulldrifter', is_tapped=True)
        self.apply(info_of('Cloudshift').effects)
        self.assertEqual((self.zone(drifter), self.count(self.bot, 'hand')), ('battlefield', 2))
        self.assertFalse(GameObject.objects.get(id=drifter.id).is_tapped)

    def test_toma_emprestado_e_devolve_no_fim_do_turno(self):
        wurm = self.put(self.me, 'Craw Wurm', 'battlefield', True)
        self.apply(info_of('Threaten').effects)
        taken = GameObject.objects.get(id=wurm.id)
        self.assertEqual((taken.controller_id, taken.is_tapped), (self.bot.id, False))
        self.assertIn('haste', self.temp(wurm)[2])
        triggers.phase_duties(str(self.game.id), {'kind': 'phase', 'phase': 'end', 'active': 1}, inner=True)
        self.assertEqual(GameObject.objects.get(id=wurm.id).controller_id, self.me.id)

    def test_exercito_e_um_so_e_cresce(self):
        invasion = self.real(self.bot, 'Dreadhorde Invasion')
        for _ in range(2):
            self.fire('Dreadhorde Invasion', triggers.T.PHASE, invasion)
        army = GameObject.objects.get(game=self.game, controller=self.bot, is_token=True)
        self.assertEqual((army.token_name, army.counters.get('+1/+1'), self.life(self.bot)), ('Zombie Army', 2, 38))

    def test_dobra_so_os_marcadores_das_proprias(self):
        hydra = self.real(self.bot, 'Kalonian Hydra', counters={'+1/+1': 4})
        theirs = self.put(self.me, 'Grizzly Bears', 'battlefield', counters={'+1/+1': 1})
        self.fire('Kalonian Hydra', triggers.T.ATTACKS_SELF, hydra)
        self.assertEqual((self.counters(hydra).get('+1/+1'), self.counters(theirs).get('+1/+1')), (8, 1))

    def test_dano_dividido_mata_o_que_da(self):
        bears = self.put(self.me, 'Grizzly Bears', 'battlefield')
        self.apply(info_of('Forked Bolt').effects)
        self.assertEqual(self.zone(bears), 'graveyard')

    def test_explorar_terreno_vai_para_a_mao(self):
        scout = self.real(self.bot, 'Merfolk Branchwalker')
        GameObject.objects.filter(game=self.game, owner=self.bot, zone='library').update(zone_position=50)
        land = self.put(self.bot, 'Forest', 'library', zone_position=0)
        self.apply(info_of('Merfolk Branchwalker').etb, scout, spell=False)
        self.assertEqual((self.zone(land), self.counters(scout)), ('hand', {}))

    def test_volta_do_cemiterio_e_sai_no_fim_do_turno(self):
        whip = self.real(self.bot, 'Whip of Erebos')
        wurm = self.put(self.bot, 'Craw Wurm', 'graveyard')
        (ability,) = [found for found in info_of('Whip of Erebos').abilities if any(e.kind == 'recur' for e in found.effects)]
        self.apply(ability.effects, whip, spell=False)
        self.assertEqual(self.zone(wurm), 'battlefield')
        self.assertIn('haste', self.temp(wurm)[2])
        triggers.phase_duties(str(self.game.id), {'kind': 'phase', 'phase': 'end', 'active': 1}, inner=True)
        self.assertEqual(self.zone(wurm), 'exile')

    def test_da_mao_para_o_campo_e_sacrificada_no_fim(self):
        attack = self.real(self.bot, 'Sneak Attack')
        wurm = self.put(self.bot, 'Craw Wurm', 'hand')
        self.apply(info_of('Sneak Attack').abilities[0].effects, attack, spell=False)
        self.assertEqual(self.zone(wurm), 'battlefield')
        triggers.phase_duties(str(self.game.id), {'kind': 'phase', 'phase': 'end', 'active': 1}, inner=True)
        self.assertEqual(self.zone(wurm), 'graveyard')

    def test_cada_um_sacrifica_o_humano_escolhe(self):
        zombie = self.real(self.bot, 'Fleshbag Marauder')
        for gp in (self.me, self.third):
            self.put(gp, 'Craw Wurm', 'battlefield')
            self.put(gp, 'Grizzly Bears', 'battlefield')
        self.apply(info_of('Fleshbag Marauder').etb, zombie, spell=False)
        self.assertEqual(self.count(self.me, 'battlefield', card__name='Craw Wurm'), 1)
        self.assertEqual(self.count(self.me, 'battlefield', card__name='Grizzly Bears'), 1)     # a escolha e da pessoa
        self.assertEqual(self.todo, ['%s sacrifica 1 criatura (a escolha é dele)' % self.human.nickname])
        self.assertEqual(self.count(self.third, 'battlefield', card__name='Grizzly Bears'), 0)

    def test_sacrificio_e_descarte_disparam_gatilho(self):
        self.real(self.bot, 'Mayhem Devil')
        self.real(self.bot, 'Waste Not')
        self.put(self.bot, 'Grizzly Bears', 'battlefield')
        self.put(self.third, 'Craw Wurm', 'hand')
        seats.change(self.game.id, lambda state: state.update(started=True))
        watch = triggers.open_watch(self.game.id)
        try:
            self.apply(C.read_text('Each opponent discards a card.').effects)
            triggers.flush(self.game.id, rng=random.Random(1))
        finally:
            triggers.close_watch(watch)
        zombies = GameObject.objects.filter(game=self.game, controller=self.bot, is_token=True, token_name='Zombie')
        self.assertEqual(zombies.count(), 1)

    def test_marcador_ao_ganhar_vida_vale_na_propria(self):
        karlov = self.real(self.bot, 'Karlov of the Ghost Council')
        self.fire('Karlov of the Ghost Council', 'gain_life', karlov, amount=1)
        self.assertEqual(self.counters(karlov), {'+1/+1': 2})
        # tirar seis e o custo: com dois, o bot nao ativa
        (exile,) = info_of('Karlov of the Ghost Council').abilities
        self.assertEqual(kinds(exile.effects), ['remove'])

    # ---- vira criatura, prende-se, entra virada
    def test_terreno_vira_criatura_e_so_ate_o_fim_do_turno(self):
        land = self.real(self.bot, 'Mutavault')
        self.apply(info_of('Mutavault').abilities[-1].effects, land, spell=False)
        perm = next(perm for perm in read_table(self.fresh_game(), me=1).field if perm.id == str(land.id))
        self.assertEqual((perm.is_creature, perm.is_land, perm.power, perm.toughness), (True, True, 2, 2))
        Game.objects.filter(id=self.game.id).update(turn_number=5)
        perm = next(perm for perm in read_table(self.fresh_game(), me=1).field if perm.id == str(land.id))
        self.assertFalse(perm.is_creature)

    def test_tripular_vira_quem_nao_ataca_e_o_veiculo_ataca(self):
        copter = self.real(self.bot, "Smuggler's Copter")
        self.put(self.bot, 'Grizzly Bears', 'battlefield')
        fresh = self.put(self.bot, 'Grizzly Bears', 'battlefield')
        self.turn_of(self.bot)
        seats.mark_fresh(self.game.id, 1, [str(fresh.id)])
        self.run_bot()
        combat = self.state().get('combat') or {}
        self.assertIn("Smuggler's Copter", [unit['name'] for unit in combat.get('attackers', ())])
        self.assertTrue(GameObject.objects.get(id=fresh.id).is_tapped)

    def test_aura_de_terreno_vai_para_um_terreno(self):
        aura = self.real(self.bot, 'Wild Growth', 'hand')
        self.lands(self.bot, 2)
        self.turn_of(self.bot)
        self.run_bot()
        self.assertEqual(self.zone(aura), 'battlefield')
        perm = next(perm for perm in read_table(self.fresh_game(), me=1).field if perm.id == str(aura.id))
        self.assertTrue(perm.attached_to)

    def test_criatura_do_oponente_entra_virada_e_o_bot_ganha_vida(self):
        self.real(self.bot, 'Authority of the Consuls')
        self.turn_of(self.me)
        watch = triggers.open_watch(self.game.id)
        try:
            bears = self.put(self.me, 'Grizzly Bears', 'battlefield')
            triggers.flush(self.game.id, rng=random.Random(1))
        finally:
            triggers.close_watch(watch)
        self.assertEqual((GameObject.objects.get(id=bears.id).is_tapped, self.life(self.bot)), (True, 41))

    def test_equipamento_vai_para_a_ficha_que_ele_cria(self):
        husk = self.real(self.bot, 'Flayer Husk')
        self.put(self.bot, 'Craw Wurm', 'battlefield')
        self.apply(info_of('Flayer Husk').etb, husk, spell=False)
        germ = next(perm for perm in read_table(self.fresh_game(), me=1).field if perm.is_token)
        self.assertEqual([extra.name for extra in germ.attachments], ['Flayer Husk'])
        self.assertEqual((germ.power, germ.toughness), (1, 1))

    def test_equipamento_vai_para_a_lendaria_que_entrou(self):
        blade = self.real(self.bot, "Hero's Blade")
        self.turn_of(self.bot)
        watch = triggers.open_watch(self.game.id)
        try:
            GameObject.objects.create(game=self.game, card=make_card('Heroi', 'Legendary Creature — Human', '{1}', '', '2', '2'), owner=self.bot,
                                      controller=self.bot, zone='battlefield')
            triggers.flush(self.game.id, rng=random.Random(1))
        finally:
            triggers.close_watch(watch)
        perm = next(perm for perm in read_table(self.fresh_game(), me=1).field if perm.id == str(blade.id))
        self.assertTrue(perm.attached_to)
