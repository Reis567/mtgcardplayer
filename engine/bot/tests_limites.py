"""BOT: quem pode, quem tem de atacar e quanto custa (limits.py), com textos reais de cartas."""
import random

from django.test import SimpleTestCase

from game.models import Game, GameObject

from . import cards as C
from . import limits
from .actor import Actor
from .brains import brain_for
from .effects import Applier, fresh
from .tests import BotTableBase, make_card
from .view import read_table

PRISON = "Creatures can't attack you unless their controller pays {2} for each creature they control that's attacking you."
TEXTS = {
    'Ghostly Prison': ('Enchantment', PRISON),
    'Sphere of Safety': ('Enchantment', "Creatures can't attack you or planeswalkers you control unless their controller pays {X} for each of those creatures, where X is the number of enchantments you control."),
    'Crawlspace': ('Artifact', 'No more than two creatures can attack you each combat.'),
    'Silent Arbiter': ('Artifact Creature — Construct', 'No more than one creature can attack each combat.\nNo more than one creature can block each combat.'),
    'Moat': ('Enchantment', "Creatures without flying can't attack."),
    'Ensnaring Bridge': ('Artifact', "Creatures with power greater than the number of cards in your hand can't attack."),
    'Vow of Duty': ('Enchantment — Aura', "Enchant creature\nEnchanted creature gets +2/+2, has vigilance, and can't attack you or planeswalkers you control."),
    'Shiny Impetus': ('Enchantment — Aura', 'Enchant creature\nEnchanted creature gets +2/+2 and is goaded. (It attacks each combat if able and attacks a player other than you if able.)\nWhenever enchanted creature attacks, you create a Treasure token.'),
    'Archangel of Tithes': ('Creature — Angel', "Flying\nAs long as this creature is untapped, creatures can't attack you or planeswalkers you control unless their controller pays {1} for each of those creatures."),
    'Disrupt Decorum': ('Sorcery', "Goad all creatures you don't control. (Until your next turn, those creatures attack each combat if able and attack a player other than you if able.)"),
}


class RuleTests(SimpleTestCase):
    def kinds(self, name):
        return [(rule.kind, rule.cost or rule.word or rule.way or rule.n) for rule in limits.rules_of(name, TEXTS[name][1])]

    def test_le_as_cartas(self):
        self.assertEqual(self.kinds('Ghostly Prison'), [('tax', '{2}')])
        self.assertEqual(self.kinds('Sphere of Safety'), [('tax', '{X}')])
        self.assertEqual(self.kinds('Crawlspace'), [('cap', 2)])
        self.assertEqual(self.kinds('Moat'), [('ban', 'flying')])
        self.assertEqual(self.kinds('Ensnaring Bridge'), [('ban', 'hand')])
        self.assertEqual(self.kinds('Vow of Duty'), [('host_ban', 0)])
        self.assertEqual(self.kinds('Shiny Impetus'), [('host_goad', 0)])
        self.assertTrue(limits.rules_of('Archangel of Tithes', TEXTS['Archangel of Tithes'][1])[0].untapped)

    def test_o_que_nao_e_regra_de_ataque_fica_de_fora(self):
        for text in ('Whenever this creature attacks, draw a card.',
                     'At the beginning of each opponent\'s end step, that player creates a 1/1 red Goblin creature token with "Creatures you control attack each combat if able."',
                     '{T}: Target creature can\'t attack or block this turn.',
                     "Creatures can't attack planeswalkers you control unless their controller pays {1} for each creature they control that's attacking a planeswalker you control."):
            self.assertEqual(limits.rules_of('Carta', text), (), text)

    def test_incitar_e_lido(self):
        for text, on in (('Goad target creature', 'target'), ("Goad all creatures you don't control", 'all'), ('Goad each creature target player controls', 'all')):
            effects, left = C.parse_sentences([text])
            self.assertEqual(([effect.kind for effect in effects], left, effects[0].on), (['goad'], [], on))
        self.assertEqual(C.parse_sentences(['Goad target creature that player controls'])[0], [])      # nao se sabe quem

    def test_custo_escrito(self):
        self.assertEqual((limits.mana_of('{2}'), limits.mana_of('{W/P}'), limits.mana_of('{1}{G}')), (2, 1, 2))


class Base(BotTableBase):
    def setUp(self):
        super().setUp()
        for number in range(len(self.levels) + 1):
            self.clear(self.seat(number))
        # quem comeca e sorteado: fora da vez do bot, a criatura posta a mao nao conta como recem-chegada
        Game.objects.filter(id=self.game.id).update(active_player_seat=0)

    def card(self, gp, name, zone='battlefield', host=None, power='1', toughness='1'):
        type_line, text = TEXTS[name]
        body = (power, toughness) if 'Creature' in type_line else (None, None)
        obj = GameObject.objects.create(game=self.game, card=make_card(name, type_line, '{9}{G}', text, *body), owner=gp, controller=gp, zone=zone)
        if host is not None:
            done = self.act(gp, 'attach', {'object_id': str(obj.id), 'target_id': str(host.id)})
            self.assertTrue(done['success'], done)
        return obj

    def beast(self, gp, name, power=4, toughness=4, text=''):
        return GameObject.objects.create(game=self.game, card=make_card(name, 'Creature — Beast', '{9}{G}', text, str(power), str(toughness)),
                                         owner=gp, controller=gp, zone='battlefield')

    def attack(self, gp=None):
        """O bot joga o turno ate parar; devolve (quem foi atacado, nomes dos atacantes), ou None."""
        self.turn_of(gp or self.bot, 9)
        self.run_bot()
        combat = self.state().get('combat')
        return (combat['defender_seat'], sorted(row['name'] for row in combat['attackers'])) if combat else None

    def choose(self, level, gp=None):
        view = fresh(self.game.id, (gp or self.bot).seat_position)
        found = brain_for(level, random.Random(3)).choose_attacks(view)
        return (found[0], sorted(perm.name for perm in found[1])) if found else None


class DuelTests(Base):
    def test_sem_prisao_o_bot_ataca(self):
        self.beast(self.bot, 'Fera')
        self.assertEqual(self.attack(), (0, ['Fera']))

    def test_prisao_sem_mana_ninguem_ataca(self):
        self.beast(self.bot, 'Fera')
        self.card(self.me, 'Ghostly Prison')
        self.lands(self.bot, 1)
        self.assertIsNone(self.attack())

    def test_prisao_paga_por_quem_ataca_e_vira_os_terrenos(self):
        self.beast(self.bot, 'Fera')
        self.beast(self.bot, 'Bicho', 3, 3)
        self.card(self.me, 'Ghostly Prison')
        lands = self.lands(self.bot, 3)
        self.assertEqual(self.attack(), (0, ['Fera']))             # tres manas pagam uma so: vai a maior
        self.assertEqual(sum(GameObject.objects.get(id=land.id).is_tapped for land in lands), 2)
        self.assertTrue(any('pagou {2} para atacar' in text and 'Ghostly Prison' in text for text in self.texts()))

    def test_taxa_de_duas_cartas_soma(self):
        self.beast(self.bot, 'Fera')
        self.card(self.me, 'Ghostly Prison')
        self.card(self.me, 'Sphere of Safety')                      # dois encantamentos: {2} + {2}
        self.lands(self.bot, 3)
        self.assertIsNone(self.attack())

    def test_taxa_do_proprio_bot_nao_vale_contra_ele(self):
        self.beast(self.bot, 'Fera')
        self.card(self.bot, 'Ghostly Prison')
        self.assertEqual(self.attack(), (0, ['Fera']))

    def test_arcanjo_virado_nao_cobra(self):
        self.beast(self.bot, 'Fera', 9, 9)
        angel = self.card(self.me, 'Archangel of Tithes')
        self.assertIsNone(self.choose('medio'))
        GameObject.objects.filter(id=angel.id).update(is_tapped=True)
        self.assertEqual(self.choose('medio'), (0, ['Fera']))

    def test_limites_nos_quatro_niveis(self):
        for number in range(4):
            self.beast(self.bot, 'Fera %d' % number, 5, 5)
        for level in ('noob', 'medio', 'bom', 'hard'):
            with self.subTest(level):
                self.assertTrue(self.choose(level) is None or len(self.choose(level)[1]) <= 4)
        space = self.card(self.me, 'Crawlspace')
        for level in ('noob', 'medio', 'bom', 'hard'):
            self.assertLessEqual(len((self.choose(level) or (0, []))[1]), 2, level)
        self.assertEqual(len(self.choose('hard')[1]), 2)
        GameObject.objects.filter(id=space.id).update(zone='graveyard')
        self.card(self.bot, 'Silent Arbiter')                       # este vale para a mesa toda, o dono tambem
        self.assertEqual(len(self.choose('hard')[1]), 1)

    def test_moat_e_ponte(self):
        self.beast(self.bot, 'Terrestre', 5, 5)
        self.beast(self.bot, 'Ave', 2, 2, 'Flying')
        moat = self.card(self.me, 'Moat')
        for level in ('medio', 'bom', 'hard'):
            self.assertEqual(self.choose(level), (0, ['Ave']), level)
        GameObject.objects.filter(id=moat.id).update(zone='graveyard')
        self.card(self.me, 'Ensnaring Bridge')
        self.put(self.me, 'Grizzly Bears', 'hand')
        self.put(self.me, 'Grizzly Bears', 'hand')
        self.assertEqual(self.choose('medio'), (0, ['Ave']))       # duas cartas na minha mao: poder ate 2

    def test_vow_na_criatura_do_bot(self):
        beast = self.beast(self.bot, 'Fera')
        self.beast(self.bot, 'Bicho', 3, 3)
        self.card(self.me, 'Vow of Duty', host=beast)
        for level in ('medio', 'bom', 'hard'):
            self.assertEqual(self.choose(level), (0, ['Bicho']), level)

    def test_obrigada_ataca_mesmo_perdendo_mas_nao_paga_taxa(self):
        self.beast(self.bot, 'Doida', 1, 1, 'This creature attacks each combat if able.')
        self.beast(self.me, 'Muralha', 9, 9)
        for level in ('noob', 'medio', 'bom', 'hard'):
            self.assertEqual(self.choose(level), (0, ['Doida']), level)
        self.card(self.me, 'Ghostly Prison')
        self.lands(self.bot, 2)
        for level in ('medio', 'bom', 'hard'):
            self.assertIsNone(self.choose(level), level)

    def test_condicao_para_atacar(self):
        self.beast(self.bot, 'Exigente', 6, 6, "This creature can't attack unless you control another artifact.")
        self.assertIsNone(self.choose('medio'))

    def test_quem_joga_e_avisado_da_taxa_do_bot(self):
        bear = self.put(self.me, 'Grizzly Bears', 'battlefield')
        self.card(self.bot, 'Ghostly Prison')
        self.turn_of(self.me, 9)
        done = self.act(self.me, 'bot_preview', {'target_seat': 1, 'attackers': [str(bear.id)]})
        self.assertEqual(done['preview']['notices'], ['Ghostly Prison: pague {2} para este ataque'])

    def test_incitada_ataca_quem_incitou_quando_so_ha_ele(self):
        beast = self.beast(self.bot, 'Fraca', 1, 1)
        self.beast(self.me, 'Muralha', 9, 9)
        self.assertIsNone(self.choose('bom'))
        limits.goad(self.game.id, [str(beast.id)], 0, 8)
        self.assertEqual(self.choose('bom'), (0, ['Fraca']))

    def test_o_bot_nao_incita_em_mesa_de_dois(self):
        self.beast(self.me, 'Fera')
        view = fresh(self.game.id, 1)
        self.assertIsNone(brain_for('bom', random.Random(3)).goad_target(view))


class TableTests(Base):
    levels = ('bom', 'medio')

    def goads(self):
        return self.state().get('goad') or {}

    def test_eu_incito_e_a_criatura_ataca_o_outro_ate_a_minha_vez(self):
        beast = self.beast(self.bot, 'Fera')
        spell = self.card(self.me, 'Disrupt Decorum')
        self.turn_of(self.me, 8)
        found = self.act(self.me, 'contra_options', {'source_id': str(spell.id), 'line': 0})
        self.assertEqual([item['op'] for item in found['ops']], ['goad'])
        done = self.act(self.me, 'contra_apply', {'source_id': str(spell.id), 'line': 0, 'op': 'goad', 'targets': [str(beast.id)]})
        self.assertTrue(done['success'], done)
        self.assertEqual(self.goads(), {str(beast.id): {'0': 8}})
        self.assertTrue(any('incitou Fera' in text for text in self.texts()))
        for level in ('noob', 'medio', 'bom', 'hard'):
            self.assertEqual(self.choose(level), (2, ['Fera']), level)
        for _ in range(2):                                         # passa a vez dos dois bots, sem jogar
            active = self.seat(self.fresh_game().active_player_seat)
            self.act(active, 'next_turn')
            self.assertTrue(self.goads())
        self.act(self.seat(self.fresh_game().active_player_seat), 'next_turn')
        self.assertEqual((self.fresh_game().active_player_seat, self.goads()), (0, {}))

    def test_terreno_nao_se_incita(self):
        land = self.lands(self.bot, 1)[0]
        spell = self.card(self.me, 'Disrupt Decorum')
        done = self.act(self.me, 'contra_apply', {'source_id': str(spell.id), 'op': 'goad', 'targets': [str(land.id)]})
        self.assertFalse(done['success'])

    def test_quem_sai_do_campo_deixa_de_estar_incitada(self):
        beast = self.beast(self.bot, 'Fera')
        limits.goad(self.game.id, [str(beast.id)], 0, 8)
        self.act(self.bot, 'move_card', {'object_id': str(beast.id), 'zone': 'graveyard'})
        self.assertEqual(self.goads(), {})

    def test_impetus_do_bot_vai_na_maior_criatura_dos_outros(self):
        mine = self.beast(self.me, 'Minha', 6, 6)
        self.beast(self.seat(2), 'Dele', 2, 2)
        aura = GameObject.objects.create(game=self.game, card=make_card('Shiny Impetus', 'Enchantment — Aura', '{G}', TEXTS['Shiny Impetus'][1]),
                                         owner=self.bot, controller=self.bot, zone='hand')
        self.lands(self.bot, 1)
        self.turn_of(self.bot, 9)
        self.run_bot()
        self.assertEqual(self.fresh_game().table_state['attach'], {str(aura.id): str(mine.id)})
        self.turn_of(self.me, 10)
        asked = self.act(self.me, 'bot_preview', {'target_seat': 1, 'attackers': [str(mine.id)]})
        self.assertTrue(any('foi incitada por' in text for text in asked['preview']['notices']), asked['preview'].get('notices'))

    def test_o_bot_incita_a_mesa(self):
        mine, theirs = self.beast(self.me, 'Minha'), self.beast(self.seat(2), 'Dele')
        own = self.beast(self.bot, 'Propria')
        applier = Applier(self.game.id, Actor(self.game.id, self.bot), brain_for('bom', random.Random(3)), 'Disrupt Decorum')
        applier.run(C.read('Disrupt Decorum', 'Sorcery', TEXTS['Disrupt Decorum'][1], '{2}{R}{R}', 4).effects)
        self.assertEqual((applier.skipped, set(self.goads())), ([], {str(mine.id), str(theirs.id)}))
        self.assertNotIn(str(own.id), self.goads())

    def test_a_prisao_desvia_o_ataque_para_o_outro(self):
        self.beast(self.bot, 'Fera')
        self.card(self.me, 'Ghostly Prison')
        for level in ('noob', 'medio', 'bom', 'hard'):
            self.assertEqual((self.choose(level) or (2,))[0], 2, level)

    def test_avisos_de_limite(self):
        cards = [self.beast(self.me, 'Fera %d' % number) for number in range(3)]
        self.card(self.bot, 'Crawlspace')
        view = read_table(self.fresh_game())
        said = limits.notices(view, 0, 1, [view.perm(str(card.id)) for card in cards])
        self.assertEqual(said, ['Crawlspace: no máximo 2 atacantes'])


class TollFirstTests(Base):
    levels = ('bom',)

    def play(self, lands, power='3'):
        self.card(self.me, 'Ghostly Prison')
        self.turn_of(self.bot)
        self.lands(self.bot, lands)
        card = make_card('Atacante', 'Creature — Beast', '{1}{G}', '', power, '3')
        self.beast = GameObject.objects.create(game=self.game, card=card, owner=self.bot, controller=self.bot, zone='battlefield')
        self.spell = self.put(self.bot, 'Grizzly Bears')
        self.run_bot()
        combat = self.state().get('combat')
        if combat:
            self.act(self.me, 'bot_block', {'combat_id': combat['id'], 'blocks': {}})
            self.run_bot()
        return bool(combat), self.zone(self.spell)

    def test_sobra_mana_para_a_taxa_ataca_e_depois_conjura(self):
        self.assertEqual(self.play(4), (True, 'battlefield'))

    def test_golpe_grande_vale_mais_do_que_a_jogada(self):
        self.assertEqual(self.play(2, '15'), (True, 'hand'))

    def test_golpe_pequeno_nao_vale_a_jogada(self):
        self.assertEqual(self.play(2), (False, 'battlefield'))
