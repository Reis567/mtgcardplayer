"""BOT: testes da partida contra a maquina.

Em ordem: leitura de cartas (cards.py), conta de combate (combat.py), decisoes dos niveis
(brains.py), e o que depende da partida gravada: criacao da partida solo, perfis escondidos,
turno do bot, pagamento, efeitos, protocolo de combate nos dois sentidos, pausa, forcar
passar, retomada depois de reinicio e a simulacao bot contra bot.
"""
import random
import uuid
from unittest import mock

from django.test import SimpleTestCase, TransactionTestCase

from accounts.models import PlayerProfile
from cards.models import Card
from decks.models import Deck, DeckCard
from game.models import Game, GameAction, GameObject, GamePlayer
from lobby.models import Lobby
from realtime import consumers

from . import LEVELS, actions, brains, fight, runner, seats, setup, sim, turn
from . import cards as C
from .combat import Unit, block_problem, can_block, resolve
from .view import bot_state, read_table


# ================================================================ leitura de cartas
def read(name, type_line, text='', cost='', cmc=0, power=None, toughness=None):
    return C.read(name, type_line, text, cost, cmc, power, toughness)


class CardReadingTests(SimpleTestCase):
    def test_terreno_e_pedra_de_mana(self):
        forest = read('Forest', 'Basic Land — Forest', '({T}: Add {G}.)')
        self.assertTrue(forest.is_land)
        self.assertIn('land', forest.roles)
        self.assertTrue(forest.is_mana_source)
        ring = read('Sol Ring', 'Artifact', '{T}: Add {C}{C}.', '{1}', 1)
        self.assertIn('ramp', ring.roles)
        self.assertEqual(ring.mana_amount, 2)
        self.assertTrue(ring.playable)
        self.assertEqual(ring.unread, [])

    def test_terreno_que_entra_virado(self):
        temple = read('Temple of Plenty', 'Land', 'Temple of Plenty enters tapped.\nWhen Temple of Plenty enters, '
                      'scry 1.\n{T}: Add {G} or {W}.')
        self.assertTrue(temple.enters_tapped)
        self.assertEqual(temple.unread, [])                 # bot-cartas: scry ao entrar agora e lido e aplicado
        self.assertEqual([(effect.kind, effect.amount) for effect in temple.etb], [('scry', 1)])

    def test_terreno_que_se_sacrifica_para_buscar_basico(self):
        wilds = read('Evolving Wilds', 'Land', '{T}, Sacrifice this land: Search your library for a basic land card, '
                     'put it onto the battlefield tapped, then shuffle.')
        self.assertEqual((wilds.sac_fetch.kind, wilds.sac_fetch.to, wilds.sac_fetch.tapped), ('fetch', 'battlefield', True))
        self.assertEqual(wilds.unread, [])
        self.assertFalse(wilds.is_mana_source)

    def test_terrenos_cuja_mana_o_bot_ativa_sozinho(self):
        orchard = read('Exotic Orchard', 'Land', '{T}: Add one mana of any color that a land an opponent controls could produce.')
        self.assertEqual([(e.cost, e.kind) for e in orchard.extra_mana], [('', 'opponents')])
        self.assertTrue(orchard.is_mana_source and orchard.land_any)
        mire = read('Desolate Mire', 'Land', '{1}, {T}: Add {W}{B}.')
        self.assertEqual(mire.extra_mana, (C.ExtraMana('{1}', 'fixed', (('W', 'B'),)),))
        self.assertEqual(mire.land_colors, frozenset('WB'))
        heath = read('Fetid Heath', 'Land', '{T}: Add {C}.\n{W/B}, {T}: Add {W}{W}, {W}{B}, or {B}{B}.')
        self.assertEqual(heath.extra_mana, (C.ExtraMana('{W/B}', 'fixed', (('W', 'W'), ('W', 'B'), ('B', 'B'))),))
        self.assertEqual(heath.unread, [])
        cave = read('Captivating Cave', 'Land', '{T}: Add {C}.\n{1}, {T}: Add one mana of any color.\n'
                    '{4}, {T}: Put two +1/+1 counters on target creature. Activate only as a sorcery.')
        self.assertEqual([(e.cost, e.kind) for e in cave.extra_mana], [('{1}', 'any')])
        palace = read('Opal Palace', 'Land', "{T}: Add {C}.\n{1}, {T}: Add one mana of any color in your commander's "
                      'color identity. If you spend this mana to cast your commander, it enters with a number of additional '
                      "+1/+1 counters on it equal to the number of times it's been cast from the command zone this game.")
        self.assertEqual([(e.cost, e.kind) for e in palace.extra_mana], [('{1}', 'identity')])
        self.assertEqual(palace.unread, [])
        grove = read('Thriving Grove', 'Land', 'Thriving Grove enters tapped. As it enters, choose a color other than green.\n'
                     '{T}: Add {G} or one mana of the chosen color.')
        self.assertTrue(grove.enters_tapped and grove.chooses_color)
        self.assertEqual(grove.not_color, 'G')
        self.assertEqual([(e.cost, e.kind) for e in grove.extra_mana], [('', 'chosen')])
        self.assertEqual(grove.unread, [])

    def test_terrenos_de_busca_com_vida_e_com_tipo(self):
        passage = read('Fabled Passage', 'Land', '{T}, Sacrifice this land: Search your library for a basic land card, put it '
                       'onto the battlefield tapped, then shuffle. Then if you control four or more lands, untap that land.')
        self.assertEqual((passage.sac_fetch.kind, passage.sac_fetch.tapped, passage.sac_fetch_life), ('fetch', True, 0))
        catacombs = read('Verdant Catacombs', 'Land', '{T}, Pay 1 life, Sacrifice this land: Search your library for a Swamp '
                         'or Forest card, put it onto the battlefield, then shuffle.')
        self.assertEqual(catacombs.sac_fetch_life, 1)
        self.assertEqual(catacombs.sac_fetch.land_types, ('Swamp', 'Forest'))
        self.assertEqual(catacombs.sac_fetch.how, 'typed')
        self.assertEqual(catacombs.unread, [])

    def test_custo_com_x_vira_marca_e_depois_o_x_escolhido(self):
        hydra = read('Wildwood Scourge', 'Creature — Hydra', 'This creature enters with X +1/+1 counters on it.\n'
                     'Whenever one or more +1/+1 counters are put on another non-Hydra creature you control, put a +1/+1 '
                     'counter on this creature.', '{X}{G}', 1, '0', '0')
        self.assertTrue(hydra.playable)
        self.assertEqual((hydra.x_count, hydra.etb_counters), (1, C.X_MARK))
        three = C.with_x(hydra, 3)
        self.assertEqual((three.etb_counters, three.cmc, three.x_value), (3, 4, 3))
        massacre = read('The Meathook Massacre', 'Legendary Enchantment', 'When The Meathook Massacre enters, each creature '
                        'gets -X/-X until end of turn.', '{X}{B}{B}', 2)
        self.assertTrue(massacre.playable)
        effect = C.with_x(massacre, 2).etb[0]
        self.assertEqual((effect.kind, effect.to, effect.amount, effect.how), ('damage', 'each_creature', 2, 'shrink'))
        blast = read('Fireball', 'Sorcery', 'Fireball deals X damage to any target.', '{X}{R}', 1)
        self.assertTrue(blast.playable)
        self.assertEqual(C.with_x(blast, 5).effects[0].amount, 5)
        # X que o bot nao sabe para que serve: nao joga. X so na metade de aventura: a frente joga normal.
        odd = read('Estranha', 'Instant', 'Exchange control of X target artifacts and X target creatures.', '{X}{W}{W}', 2)
        self.assertFalse(odd.playable)
        horn = read('Horn of Valhalla // Ysgard\'s Call', 'Artifact — Equipment // Sorcery — Adventure',
                    'Equipped creature gets +1/+1 for each creature you control.\nEquip {3}', '{1}{W} // {X}{W}{W}', 2)
        self.assertTrue(horn.playable and not horn.has_x)
        self.assertEqual(horn.attach_each, (1, 1, 'creature'))

    def test_planeswalker_e_habilidades_que_o_bot_usa(self):
        liliana = C.read('Liliana, Dreadhorde General', 'Legendary Planeswalker — Liliana',
                         'Whenever a creature you control dies, draw a card.\n+1: Create a 2/2 black Zombie creature token.\n'
                         '\u22124: Each player sacrifices two creatures of their choice.', '{4}{B}{B}', 6, loyalty='6')
        self.assertTrue(liliana.playable)
        self.assertEqual(liliana.loyalty, 6)
        self.assertEqual([(a.kind, a.loyalty, a.effects[0].kind) for a in liliana.abilities],
                         [('loyalty', 1, 'tokens'), ('loyalty', -4, 'edict')])     # bot-cartas: o -4 agora e lido
        castle = read('Castle Ardenvale', 'Land', '{T}: Add {W}.\n{2}{W}{W}, {T}: Create a 1/1 white Human creature token.')
        self.assertEqual([(a.kind, a.mana, a.tap, a.sac) for a in castle.abilities], [('activated', '{2}{W}{W}', True, False)])
        self.assertEqual(castle.unread, [])
        sphere = read("Commander's Sphere", 'Artifact', "{T}: Add one mana of any color in your commander's color identity.\n"
                      "Sacrifice Commander's Sphere: Draw a card.", '{3}', 3)
        self.assertEqual([(a.sac, a.effects[0].kind) for a in sphere.abilities], [(True, 'draw')])
        wilds = read('Evolving Wilds', 'Land', '{T}, Sacrifice this land: Search your library for a basic land card, '
                     'put it onto the battlefield tapped, then shuffle.')
        self.assertEqual(wilds.abilities, ())             # continua sendo o terreno que busca, nao uma habilidade a mais
        seer = read('Viscera Seer', 'Creature — Vampire Wizard', 'Sacrifice a creature: Scry 1.', '{B}', 1, '1', '1')
        self.assertEqual([cost.kind for cost in seer.abilities[0].costs], ['sacrifice'])      # bot-cartas: custo que agora ele paga
        odd = read('Estranha', 'Creature — Elf', 'Return a land you control to its owner\'s hand: Scry 1.', '{G}', 1, '1', '1')
        self.assertEqual(odd.abilities, ())               # custo que o bot nao sabe pagar

    def test_auras_que_antes_ficavam_na_mao(self):
        armor = read('Blanchwood Armor', 'Enchantment — Aura', 'Enchant creature\nEnchanted creature gets +1/+1 for each '
                     'Forest you control.', '{2}{G}', 3)
        self.assertTrue(armor.playable)
        self.assertEqual(armor.attach_each, (1, 1, 'Forest'))
        pact = read('Unhallowed Pact', 'Enchantment — Aura', 'Enchant creature\nWhen enchanted creature dies, return that '
                    'card to the battlefield under your control.', '{2}{B}', 3)
        self.assertTrue(pact.playable)
        self.assertEqual(pact.attach_return, 'creature')
        gift = read('Gift of Immortality', 'Enchantment — Aura', 'Enchant creature\nWhen enchanted creature dies, return '
                    "that card to the battlefield under its owner's control. Return this card to the battlefield attached "
                    'to that creature at the beginning of the next end step.', '{2}{W}', 3)
        self.assertEqual(gift.attach_return, 'both')

    def test_rampa_que_busca_terreno(self):
        growth = read('Rampant Growth', 'Sorcery', 'Search your library for a basic land card, put that card onto the '
                      'battlefield tapped, then shuffle.', '{1}{G}', 2)
        self.assertTrue(growth.playable)
        self.assertEqual([(e.kind, e.amount, e.to, e.tapped) for e in growth.effects], [('fetch', 1, 'battlefield', True)])
        cultivate = read('Cultivate', 'Sorcery', 'Search your library for up to two basic land cards, reveal those cards, '
                         'put one onto the battlefield tapped and the other into your hand, then shuffle.', '{2}{G}', 3)
        self.assertEqual([(e.kind, e.amount, e.to) for e in cultivate.effects], [('fetch', 2, 'split')])
        self.assertIn('ramp', cultivate.roles)

    def test_compra_e_vida(self):
        harmonize = read('Harmonize', 'Sorcery', 'Draw three cards.', '{2}{G}{G}', 4)
        self.assertEqual([(e.kind, e.amount) for e in harmonize.effects], [('draw', 3)])
        self.assertIn('draw', harmonize.roles)
        salve = read('Healing Salve', 'Instant', 'You gain 3 life.', '{W}', 1)
        self.assertEqual([(e.kind, e.amount) for e in salve.effects], [('gain', 3)])

    def test_remocao_pontual_com_complemento(self):
        swords = read('Swords to Plowshares', 'Instant', 'Exile target creature. Its controller gains life equal to its '
                      'power.', '{W}', 1)
        effect = swords.effects[0]
        self.assertEqual((effect.kind, effect.how), ('remove', 'exile'))
        self.assertEqual([(rider.kind, rider.how) for rider in effect.riders], [('gain', 'power')])
        self.assertIn('removal', swords.roles)
        naturalize = read('Naturalize', 'Instant', 'Destroy target artifact or enchantment.', '{1}{G}', 2)
        self.assertTrue(naturalize.playable)
        self.assertEqual(naturalize.effects[0].how, 'destroy')

    def test_limpa_mesa_e_dano(self):
        wrath = read('Wrath of God', 'Sorcery', "Destroy all creatures. They can't be regenerated.", '{2}{W}{W}', 4)
        self.assertEqual([(e.kind, e.how) for e in wrath.effects], [('wipe', 'destroy')])
        self.assertIn('wipe', wrath.roles)
        bolt = read('Lightning Bolt', 'Instant', 'Lightning Bolt deals 3 damage to any target.', '{R}', 1)
        self.assertEqual([(e.kind, e.amount, e.to) for e in bolt.effects], [('damage', 3, 'any')])
        self.assertIn('burn', bolt.roles)

    def test_fichas_descritas(self):
        alarm = read('Raise the Alarm', 'Instant', 'Create two 1/1 white Soldier creature tokens.', '{1}{W}', 2)
        self.assertTrue(alarm.playable)
        token = alarm.effects[0].token
        self.assertEqual((token['count'], token['name'], token['power'], token['toughness'], token['colors']),
                         (2, 'Soldier', '1', '1', 'W'))

    def test_criaturas_e_palavras_chave(self):
        bears = read('Grizzly Bears', 'Creature — Bear', '', '{1}{G}', 2, '2', '2')
        self.assertTrue(bears.vanilla)
        self.assertEqual((bears.power, bears.toughness), (2, 2))
        angel = read('Serra Angel', 'Creature — Angel', 'Flying, vigilance', '{3}{W}{W}', 5, '4', '4')
        self.assertEqual(angel.keywords, frozenset({'flying', 'vigilance'}))
        self.assertTrue(angel.vanilla)
        visionary = read('Elvish Visionary', 'Creature — Elf Shaman', 'When Elvish Visionary enters, draw a card.',
                         '{1}{G}', 2, '1', '1')
        self.assertEqual([(e.kind, e.amount) for e in visionary.etb], [('draw', 1)])
        chupacabra = read('Ravenous Chupacabra', 'Creature — Beast Horror', 'When Ravenous Chupacabra enters, destroy '
                          'target creature an opponent controls.', '{2}{B}{B}', 4, '2', '2')
        self.assertEqual([(e.kind, e.how) for e in chupacabra.etb], [('remove', 'destroy')])

    def test_equipamento_aura_e_hino(self):
        splitter = read('Bonesplitter', 'Artifact — Equipment', 'Equipped creature gets +2/+0.\nEquip {1}', '{1}', 1)
        self.assertEqual((splitter.equip_cost, splitter.attach_power, splitter.attach_toughness), ('{1}', 2, 0))
        self.assertIn('equipment', splitter.roles)
        pacifism = read('Pacifism', 'Enchantment — Aura', "Enchant creature\nEnchanted creature can't attack or block.",
                        '{1}{W}', 2)
        self.assertTrue(pacifism.aura and pacifism.attach_lock and pacifism.playable)
        anthem = read('Glorious Anthem', 'Enchantment', 'Creatures you control get +1/+1.', '{1}{W}{W}', 3)
        self.assertEqual((anthem.anthem_power, anthem.anthem_toughness), (1, 1))

    def test_poder_e_resistencia_com_asterisco(self):
        def star(name, text, power, toughness, cost='{2}{G}', kind='Creature — Teste'):
            info = C.read(name, kind, text, cost, 3, power, toughness)
            self.assertTrue(info.variable_pt, name)
            return info.star, info.star_unknown, info.star_fixed
        # O que o bot conta com certeza
        self.assertEqual(star('Daxos, Blessed by the Sun', "Daxos's toughness is equal to your devotion to white.", '2', '*',
                              '{W}{W}', 'Legendary Enchantment Creature — Demigod'),
                         ((('toughness', 'devotion', 'W', 0),), (), (0, 0)))
        self.assertEqual(star('Maro', "Maro's power and toughness are each equal to the number of cards in your hand.", '*', '*'),
                         ((('power', 'hand', '', 0), ('toughness', 'hand', '', 0)), (), (0, 0)))
        self.assertEqual(star('Dungrove Elder', "Hexproof\nDungrove Elder's power and toughness are each equal to the number "
                              "of Forests you control.", '*', '*')[0],
                         (('power', 'control', 'Forest', 0), ('toughness', 'control', 'Forest', 0)))
        self.assertEqual(star('Crusader of Odric', "Crusader of Odric's power and toughness are each equal to the number of "
                              "creatures you control.", '*', '*')[0][0], ('power', 'control', 'creature', 0))
        self.assertEqual(star('Boneyard Wurm', "Boneyard Wurm's power and toughness are each equal to the number of creature "
                              "cards in your graveyard.", '*', '*')[0][1], ('toughness', 'grave', 'creature', 0))
        self.assertEqual(star('Contador', "Contador's power is equal to the number of lands you control and its toughness is "
                              "equal to that number plus 1.", '*', '1+*')[0],
                         (('power', 'control', 'land', 0), ('toughness', 'control', 'land', 1)))
        # O que ele NAO sabe calcular fica marcado (nunca vira zero calado)
        self.assertEqual(star('Tarmogoyf', "Tarmogoyf's power is equal to the number of card types among cards in all "
                              "graveyards and its toughness is equal to that number plus 1.", '*', '1+*'),
                         ((), ('power', 'toughness'), (0, 1)))
        # lote 49: "1 plus the number of ... your opponents control" passou a ser contado
        avenger = star("Gaea's Avenger", "Gaea's Avenger's power and toughness are each equal to 1 plus the number of "
                       "artifacts your opponents control.", '1+*', '1+*')
        self.assertEqual(([(row[0], row[1], row[2].types, row[2].controller, row[3]) for row in avenger[0]], avenger[1:]),
                         ([('power', 'perms', ('artifact',), 'opp', 1), ('toughness', 'perms', ('artifact',), 'opp', 1)], ((), (1, 1))))
        self.assertEqual(star('Ficha X', '', 'X', 'X'), ((), ('power', 'toughness'), (0, 0)))
        # Criatura de numeros fixos nao entra nisso, e a linha lida sai do "texto nao lido"
        self.assertFalse(C.read('Urso', 'Creature — Bear', '', '{1}{G}', 2, '2', '2').variable_pt)
        maro = C.read('Maro', 'Creature — Elemental', "Maro's power and toughness are each equal to the number of cards in "
                      "your hand.", '{2}{G}{G}', 4, '*', '*')
        self.assertEqual(maro.unread, [])

    def test_o_que_o_bot_nao_joga(self):
        counter = read('Counterspell', 'Instant', 'Counter target spell.', '{U}{U}', 2)
        self.assertIn('counter', counter.roles)
        self.assertFalse(counter.playable)
        tutor = read('Demonic Tutor', 'Sorcery', 'Search your library for a card, put that card into your hand, then '
                     'shuffle.', '{1}{B}', 2)
        self.assertIn('tutor', tutor.roles)
        self.assertTrue(tutor.playable)                     # bot-cartas: tutor agora e lido (tests_cartas.py)
        fireball = read('Fireball', 'Sorcery', 'Fireball deals X damage divided evenly, rounded down, among any number '
                        'of targets.', '{X}{R}', 1)
        self.assertFalse(fireball.playable)
        walker = read('Jace Beleren', 'Legendary Planeswalker — Jace', '+2: Each player draws a card for each opponent they have.', '{1}{U}{U}', 3)
        self.assertFalse(walker.playable)                 # nenhuma habilidade de lealdade que ele entenda
        growth = read('Giant Growth', 'Instant', 'Target creature gets +3/+3 until end of turn.', '{G}', 1)
        self.assertTrue(growth.playable)                  # truque de combate: agora ele joga
        self.assertEqual([(e.kind, e.on, e.power, e.toughness) for e in growth.effects], [('pump', 'target', 3, 3)])
        overrun = read('Overrun', 'Sorcery', 'Creatures you control get +3/+3 and gain trample until end of turn.',
                       '{2}{G}{G}{G}', 5)
        self.assertEqual([(e.kind, e.on, e.keywords) for e in overrun.effects], [('pump', 'team', ('trample',))])
        shrink = read('Disfigure', 'Instant', 'Target creature gets -2/-2 until end of turn.', '{B}', 1)
        self.assertEqual([(e.kind, e.to, e.amount, e.how) for e in shrink.effects], [('damage', 'creature', 2, 'shrink')])
        self.assertTrue(all(reason for reason in (counter.why_not, fireball.why_not, walker.why_not)))     # bot-cartas: tutor saiu

    def test_permanente_com_texto_nao_lido_e_jogada_e_o_texto_fica_guardado(self):
        sage = read('Primordial Sage', 'Creature — Spirit', 'Whenever you cast a creature spell, you may draw a card.',
                    '{4}{G}{G}', 6, '4', '5')
        self.assertTrue(sage.playable)
        self.assertEqual(sage.unread, ['Whenever you cast a creature spell, you may draw a card.'])
        self.assertFalse(sage.vanilla)


# ================================================================ combate
def unit(uid, power, toughness, *keywords, seat=0, commander=False, value=None):
    return Unit(id=uid, name=uid, power=power, toughness=toughness, keywords=frozenset(keywords), seat=seat,
                is_commander=commander, value=float(power + toughness) if value is None else value)


class CombatTests(SimpleTestCase):
    def test_sem_bloqueio_o_dano_vai_para_o_jogador(self):
        outcome = resolve([unit('a', 3, 3), unit('b', 2, 2)], {})
        self.assertEqual(outcome.player_damage, 5)
        self.assertEqual(outcome.dead, set())

    def test_troca_simples(self):
        attacker, blocker = unit('a', 3, 3), unit('x', 3, 3, seat=1)
        outcome = resolve([attacker], {'a': [blocker]})
        self.assertEqual(outcome.player_damage, 0)
        self.assertEqual(outcome.dead, {'a', 'x'})

    def test_voar_e_alcance(self):
        flyer = unit('a', 2, 2, 'flying')
        self.assertFalse(can_block(unit('x', 5, 5, seat=1), flyer))
        self.assertTrue(can_block(unit('y', 1, 3, 'reach', seat=1), flyer))
        self.assertTrue(can_block(unit('z', 1, 1, 'flying', seat=1), flyer))
        self.assertIn('voar', block_problem(flyer, [unit('x', 5, 5, seat=1)]))

    def test_iniciativa_mata_antes(self):
        striker, blocker = unit('a', 2, 1, 'first strike'), unit('x', 2, 2, seat=1)
        outcome = resolve([striker], {'a': [blocker]})
        self.assertEqual(outcome.dead, {'x'})

    def test_golpe_duplo_bate_duas_vezes(self):
        outcome = resolve([unit('a', 2, 2, 'double strike')], {})
        self.assertEqual(outcome.player_damage, 4)

    def test_toque_mortifero(self):
        outcome = resolve([unit('a', 6, 6)], {'a': [unit('x', 1, 1, 'deathtouch', seat=1)]})
        self.assertEqual(outcome.dead, {'a', 'x'})

    def test_atropelar_passa_o_excesso(self):
        outcome = resolve([unit('a', 6, 6, 'trample')], {'a': [unit('x', 2, 2, seat=1)]})
        self.assertEqual(outcome.player_damage, 4)
        self.assertEqual(outcome.dead, {'x'})
        # com toque mortifero basta 1 de dano no bloqueador
        outcome = resolve([unit('a', 6, 6, 'trample', 'deathtouch')], {'a': [unit('x', 5, 5, seat=1)]})
        self.assertEqual(outcome.player_damage, 5)

    def test_vinculo_com_a_vida(self):
        outcome = resolve([unit('a', 3, 3, 'lifelink', seat=0)], {})
        self.assertEqual(outcome.lifelink, {0: 3})
        blocker = unit('x', 2, 4, 'lifelink', seat=1)
        outcome = resolve([unit('a', 3, 3, seat=0)], {'a': [blocker]})
        self.assertEqual(outcome.lifelink.get(1), 2)

    def test_ameacar_pede_dois_bloqueadores(self):
        menace = unit('a', 3, 3, 'menace')
        self.assertTrue(block_problem(menace, [unit('x', 2, 2, seat=1)]))
        self.assertFalse(block_problem(menace, [unit('x', 2, 2, seat=1), unit('y', 2, 2, seat=1)]))

    def test_indestrutivel_nao_morre_de_dano(self):
        outcome = resolve([unit('a', 2, 2, 'indestructible')], {'a': [unit('x', 5, 5, seat=1)]})
        self.assertEqual(outcome.dead, set())

    def test_dano_de_comandante_e_contado_a_parte(self):
        outcome = resolve([unit('c', 4, 4, commander=True), unit('b', 2, 2)], {})
        self.assertEqual(outcome.player_damage, 6)
        self.assertEqual(outcome.commander_damage, {'c': 4})

    def test_resistencia_desconhecida_nao_morre_por_dano_na_conta(self):
        unsure = unit('a', 2, 1, seat=0)
        unsure.unknown = frozenset(['toughness'])
        # Bloqueada por uma 5/5: a conta nao da por morta uma resistencia que ela nao sabe
        outcome = resolve([unsure], {'a': [unit('x', 5, 5, seat=1)]})
        self.assertEqual(outcome.dead, set())
        self.assertEqual(outcome.damage.get('a'), 5)
        # Sem bloqueio, nem dano: viva (o achado BOT-17 era a criatura 2/0 "morrer" assim)
        zero = unit('z', 2, 0, seat=0)
        zero.unknown = frozenset(['toughness'])
        self.assertEqual(resolve([zero], {}).dead, set())
        # Toque mortifero mata qualquer resistencia
        outcome = resolve([unsure], {'a': [unit('x', 1, 1, 'deathtouch', seat=1)]})
        self.assertIn('a', outcome.dead)
        # Resistencia conhecida e zero continua morrendo
        self.assertEqual(resolve([unit('k', 2, 0)], {}).dead, {'k'})

    def test_dois_bloqueadores_no_mesmo_atacante(self):
        outcome = resolve([unit('a', 4, 4)], {'a': [unit('x', 2, 2, seat=1), unit('y', 2, 2, seat=1)]})
        self.assertIn('a', outcome.dead)
        self.assertEqual(len(outcome.dead & {'x', 'y'}), 2)
        self.assertEqual(outcome.player_damage, 0)


# ================================================================ niveis (decisoes puras)
class LevelDecisionTests(SimpleTestCase):
    def test_medio_so_mata_de_graca_e_bom_troca_quando_compensa(self):
        # Troca um por um: a criatura que ataca vale o dobro da que bloquearia
        attackers = [unit('a', 3, 3, value=6.0)]
        blockers = [unit('x', 3, 3, seat=1, value=3.0)]
        medio = brains.brain_for('medio', random.Random(1)).choose_blocks(attackers, blockers, 40, {})
        bom = brains.brain_for('bom', random.Random(1)).choose_blocks(attackers, blockers, 40, {})
        self.assertEqual(medio, {})
        self.assertEqual([b.id for b in bom['a']], ['x'])
        # Matar sem perder nada os dois fazem
        attackers = [unit('a', 2, 2, value=2.0)]
        blockers = [unit('x', 3, 3, seat=1, value=5.0)]
        for level in ('medio', 'bom', 'hard'):
            chosen = brains.brain_for(level, random.Random(1)).choose_blocks(attackers, blockers, 40, {})
            self.assertEqual([b.id for b in chosen.get('a', [])], ['x'], level)

    def test_todos_menos_o_noob_bloqueiam_o_golpe_fatal(self):
        attackers = [unit('a', 5, 5, value=9.0)]
        blockers = [unit('x', 1, 1, seat=1, value=1.0)]
        for level in ('medio', 'bom', 'hard'):
            chosen = brains.brain_for(level, random.Random(1)).choose_blocks(attackers, blockers, 4, {})
            self.assertEqual([b.id for b in chosen.get('a', [])], ['x'], level)

    def test_dano_de_comandante_fatal_tambem_e_bloqueado(self):
        attackers = [unit('c', 3, 3, commander=True, value=8.0)]
        blockers = [unit('x', 1, 1, seat=1, value=1.0)]
        chosen = brains.brain_for('bom', random.Random(1)).choose_blocks(attackers, blockers, 30, {'c': 19})
        self.assertEqual([b.id for b in chosen.get('c', [])], ['x'])

    def test_hard_acha_o_bloqueio_que_o_guloso_perde(self):
        # Dois atacantes e dois bloqueadores: o guloso resolve o mais perigoso primeiro; a busca
        # do Hard compara todas as distribuicoes e nunca fica com saldo pior que o do Bom
        attackers = [unit('a', 4, 4, value=6.0), unit('b', 3, 1, 'first strike', value=4.0)]
        blockers = [unit('x', 4, 5, seat=1, value=7.0), unit('y', 1, 4, seat=1, value=3.0)]
        bom = brains.brain_for('bom', random.Random(1)).choose_blocks(attackers, blockers, 12, {})
        hard = brains.brain_for('hard', random.Random(1)).choose_blocks(attackers, blockers, 12, {})
        self.assertGreaterEqual(brains.block_score(attackers, hard, 12)[0], brains.block_score(attackers, bom, 12)[0])

    def hand(self, *cards):
        from types import SimpleNamespace
        return [SimpleNamespace(info=info, name=info.name) for info in cards]

    def test_mulligan_olha_cores_e_curva_conforme_o_nivel(self):
        forest = read('Forest', 'Basic Land — Forest')
        plains = read('Plains', 'Basic Land — Plains')
        bears = read('Grizzly Bears', 'Creature — Bear', '', '{1}{G}', 2, '2', '2')
        knight = read('White Knight', 'Creature — Human Knight', '', '{W}{W}', 2, '2', '2')
        angel = read('Serra Angel', 'Creature — Angel', 'Flying, vigilance', '{3}{W}{W}', 5, '4', '4')
        wurm = read('Craw Wurm', 'Creature — Wurm', '', '{4}{G}{G}', 6, '6', '4')
        levels = {name: brains.brain_for(name, random.Random(1)) for name in ('medio', 'bom', 'hard')}
        # Tres terrenos que pagam as cores das magicas baratas: todo mundo fica
        good = self.hand(forest, forest, plains, bears, knight, angel, wurm)
        for name, brain in levels.items():
            self.assertFalse(brain.wants_mulligan(good, 0), name)
        # Dois terrenos verdes e a mao toda branca: o Medio so conta terrenos e fica; Bom e Hard trocam
        off = self.hand(forest, forest, knight, knight, angel, angel, angel)
        self.assertFalse(levels['medio'].wants_mulligan(off, 0))
        self.assertTrue(levels['bom'].wants_mulligan(off, 0))
        self.assertTrue(levels['hard'].wants_mulligan(off, 0))
        # Mao mediana (dois terrenos, uma jogada barata, resto caro): o Hard so troca se for de graca
        fair = self.hand(forest, forest, bears, wurm, wurm, wurm, wurm)
        self.assertGreater(brains.hand_score(good), brains.hand_score(fair))
        self.assertFalse(levels['hard'].wants_mulligan(fair, 0, free=False))
        self.assertTrue(levels['hard'].wants_mulligan(fair, 0, free=True))
        # Com cinco cartas ninguem troca uma mao que tem terreno e magica
        five = self.hand(forest, wurm, wurm, wurm, wurm)
        for name, brain in levels.items():
            self.assertFalse(brain.wants_mulligan(five, 2), name)

    def race_view(self, my_life, their_life):
        from .view import Perm, Seat, Table

        def creature(uid, seat, power, toughness, *keywords):
            info = C.read(uid, 'Creature - Teste', '', '{2}', 2, power, toughness)
            return Perm(id=uid, name=uid, info=info, seat=seat, owner_seat=seat, power=power, toughness=toughness,
                        keywords=frozenset(keywords))
        seats_now = {0: Seat(0, None, 'eu', my_life, True, True, 'hard'), 1: Seat(1, None, 'outro', their_life, True, False)}
        # Eu: um 4/4. Ele: um 3/3, que nao bloqueia o 4/4 (morreria) mas me ataca se o 4/4 estiver virado
        return Table(game=None, turn=9, phase='main1', active_seat=0, seats=seats_now, me=0,
                     field=[creature('meu44', 0, 4, 4), creature('dele33', 1, 3, 3)])

    def test_hard_so_abre_a_guarda_se_ganha_a_corrida(self):
        hard = brains.brain_for('hard', random.Random(1))
        bom = brains.brain_for('bom', random.Random(1))
        # Ele com 6 de vida e eu com 30: dois ataques matam, muito antes dos dez golpes de 3 dele
        seat, chosen = hard.choose_attacks(self.race_view(30, 6))
        self.assertEqual((seat, [perm.id for perm in chosen]), (1, ['meu44']))
        # Eu com 10 e ele com 40: ele chega antes (4 golpes contra 10). O 4/4 fica em casa, onde para o 3/3
        self.assertIsNone(hard.choose_attacks(self.race_view(10, 40)))
        # O Bom nao tem o relogio: ataca do mesmo jeito (o contra-ataque ainda nao mata)
        seat, chosen = bom.choose_attacks(self.race_view(10, 40))
        self.assertEqual([perm.id for perm in chosen], ['meu44'])

    def test_medio_faz_a_conta_simples_e_bom_poe_as_palavras_chave(self):
        # Um 1/1 com toque mortifero ataca; em casa ha um 2/2. Pela conta simples o 2/2 mata e sobrevive;
        # de verdade o toque mortifero leva o 2/2 junto, e a troca nao compensa
        attackers = [unit('a', 1, 1, 'deathtouch', value=2.0)]
        blockers = [unit('x', 2, 2, seat=1, value=3.0)]
        medio = brains.brain_for('medio', random.Random(1)).choose_blocks(attackers, blockers, 40, {})
        bom = brains.brain_for('bom', random.Random(1)).choose_blocks(attackers, blockers, 40, {})
        self.assertEqual([b.id for b in medio.get('a', [])], ['x'])
        self.assertEqual(bom, {})
        # O bloqueador devolvido e a criatura de verdade, com as palavras-chave dela
        deathtouch = [unit('y', 1, 1, 'deathtouch', seat=1, value=2.0)]
        chosen = brains.brain_for('medio', random.Random(1)).choose_blocks([unit('b', 1, 1, value=2.0)], deathtouch, 1, {})
        self.assertEqual(chosen['b'][0].keywords, frozenset(['deathtouch']))

    def test_noob_bloqueia_ao_acaso(self):
        attackers = [unit('a', 5, 5, value=9.0)]
        blockers = [unit('x', 1, 1, seat=1, value=1.0)]
        seen = set()
        for seed in range(30):
            chosen = brains.brain_for('noob', random.Random(seed)).choose_blocks(attackers, blockers, 4, {})
            seen.add(bool(chosen.get('a')))
        self.assertEqual(seen, {True, False})   # as vezes bloqueia, as vezes morre sem bloquear

    def test_noob_erra_mas_nao_deixa_o_turno_em_branco(self):
        from .view import Perm, Seat, Table

        def view(did, phase):
            info = C.read('urso', 'Creature - Teste', '', '{1}{G}', 2, 2, 2)
            bear = Perm(id='urso', name='urso', info=info, seat=0, owner_seat=0, power=2, toughness=2)
            card = Perm(id='carta', name='urso', info=info, seat=0, owner_seat=0, zone='hand')
            seats_now = {0: Seat(0, None, 'noob', 40, True, True, 'noob'), 1: Seat(1, None, 'outro', 40, True, False)}
            state = {'seats': {'0': {'did': did}}}
            return Table(game=None, turn=5, phase=phase, active_seat=0, seats=seats_now, me=0, field=[bear],
                         hand=[card], state=state), card

        def tries(did, phase):
            plays, attacks = set(), set()
            for seed in range(60):
                noob = brains.brain_for('noob', random.Random(seed))
                table, card = view(did, phase)
                ctx = brains.Context(view=table, plays=[brains.Play('cast', card, cost=2)], capacity=2)
                plays.add(noob.pick_play(ctx) is not None)
                attacks.add(noob.choose_attacks(table) is not None)
            return plays, attacks
        # Ja fez alguma coisa no turno: continua esquecendo de jogar e de atacar de vez em quando
        self.assertEqual(tries(True, 'main2'), ({True, False}, {True, False}))
        # Turno em branco: na primeira fase ainda pode deixar a carta para depois, mas o ataque sai...
        plays, attacks = tries(False, 'main1')
        self.assertEqual((plays, attacks), ({True, False}, {True}))
        # ...e na segunda fase principal, sem ter feito nada, ele joga
        self.assertEqual(tries(False, 'main2')[0], {True})

    def test_bom_nao_entrega_criatura_sem_matar_nada_com_a_vida_alta(self):
        attackers = [unit('a', 5, 5, value=8.0)]
        blockers = [unit('x', 1, 1, seat=1, value=1.4)]
        bom = brains.brain_for('bom', random.Random(1))
        self.assertEqual(bom.choose_blocks(attackers, blockers, 40, {}), {})
        self.assertEqual([b.id for b in bom.choose_blocks(attackers, blockers, 12, {}).get('a', [])], ['x'])

    def test_quatro_niveis_sao_classes_diferentes(self):
        kinds = {type(brains.brain_for(level)) for level in LEVELS}
        self.assertEqual(len(kinds), 4)


# ================================================================ Hard: o que ele faz e o Bom nao
class HardPlanTests(SimpleTestCase):
    """Decisoes puras do Hard: ameaca em mesa cheia, remocao guardada, limpa-mesa, dois turnos."""

    def setUp(self):
        self.hard = brains.brain_for('hard', random.Random(1))
        self.bom = brains.brain_for('bom', random.Random(1))

    @staticmethod
    def creature(uid, seat, power, toughness, *keywords, commander=False, fresh=False, cost=3):
        from .view import Perm
        info = C.read(uid, 'Creature - Teste', '', '{%d}' % cost, cost, power, toughness)
        return Perm(id=uid, name=uid, info=info, seat=seat, owner_seat=seat, power=power, toughness=toughness,
                    keywords=frozenset(keywords), is_commander=commander, fresh=fresh)

    @staticmethod
    def land(uid, seat):
        from .view import Perm
        info = C.read('Forest', 'Basic Land - Forest', '({T}: Add {G}.)', '', 0)
        return Perm(id=uid, name='Forest', info=info, seat=seat, owner_seat=seat)

    @staticmethod
    def card(uid, name, type_line, text, cost, cmc, power=None, toughness=None):
        from .view import Perm
        info = C.read(name, type_line, text, cost, cmc, power, toughness)
        return Perm(id=uid, name=name, info=info, seat=0, owner_seat=0, zone='hand')

    @staticmethod
    def table(field, lives, hand=(), me=0, turn=13):
        from .view import Seat, Table
        seats_now = {seat: Seat(seat, None, 'j%d' % seat, life, True, seat != 3, hand_count=3)
                     for seat, life in lives.items()}
        return Table(game=None, turn=turn, phase='main1', active_seat=me, seats=seats_now, me=me, field=list(field),
                     hand=list(hand))

    def test_em_mesa_cheia_ataca_quem_pode_mata_lo_e_nao_quem_esta_so_na_frente(self):
        # Assento 1: mais terrenos e mais cartas (esta na frente), sem ataque. Assento 2: duas 5/5 que levam
        # metade da minha vida por turno. O meu voador nao tem quem o bloqueie em nenhum dos dois.
        field = [self.creature('voador', 0, 3, 3, 'flying')]
        field += [self.land('t1-%d' % index, 1) for index in range(9)]
        field += [self.land('t2-%d' % index, 2) for index in range(4)]
        field += [self.creature('g1', 2, 5, 5), self.creature('g2', 2, 5, 5)]
        view = self.table(field, {0: 20, 1: 40, 2: 40})
        self.assertGreater(brains.seat_threat(view, 1, 0), 0)
        self.assertEqual(self.hard.reach(view, 2), 10)
        self.assertEqual(self.hard.top_threat(view), 2)
        seat, chosen = self.hard.choose_attacks(view)
        self.assertEqual((seat, [perm.id for perm in chosen]), (2, ['voador']))
        # Sem as duas 5/5 o alvo volta a ser quem esta na frente
        calm = self.table([perm for perm in field if perm.id not in ('g1', 'g2')], {0: 20, 1: 40, 2: 40})
        self.assertEqual(self.hard.choose_attacks(calm)[0], 1)

    def test_dano_direto_em_mesa_cheia_vai_em_quem_ameaca_e_nao_no_de_menos_vida(self):
        field = [self.creature('g1', 2, 5, 5), self.creature('g2', 2, 5, 5)]
        view = self.table(field, {0: 20, 1: 12, 2: 40})
        self.assertEqual(self.bom.player_target(view, 3), 1)        # o Bom vai no de menos vida
        self.assertEqual(self.hard.player_target(view, 3), 2)
        self.assertEqual(self.hard.player_target(view, 12), 1)      # mas quem morre com o dano vem primeiro

    def removal_scene(self, target, commander_out, extra_hand=()):
        murder = self.card('murder', 'Murder', 'Instant', 'Destroy target creature.', '{1}{B}{B}', 3)
        field = [target] + [self.land('t1-%d' % index, 1) for index in range(5)]
        if not commander_out:
            field.append(self.creature('chefe', 1, 1, 1, commander=True, cost=2))
        view = self.table(field, {0: 40, 1: 40}, hand=[murder] + list(extra_hand))
        return view, murder.info.effects[0]

    def test_remocao_unica_espera_o_comandante_que_ainda_vai_voltar(self):
        strong = self.creature('forte', 1, 3, 3)
        value = brains.perm_value(strong)
        self.assertGreaterEqual(value, self.hard.hold_value)        # o Bom ja atiraria neste alvo
        self.assertLess(value, self.hard.hold_value + 1.2)
        # O comandante do oponente esta fora da mesa e ele tem mana para trazer: a resposta unica espera
        view, effect = self.removal_scene(strong, commander_out=True)
        self.assertEqual(self.hard.effect_value(view, effect), brains.HOLD)
        self.assertGreater(self.bom.effect_value(view, effect), 0)
        # Com o comandante ja na mesa nao ha o que esperar
        view, effect = self.removal_scene(strong, commander_out=False)
        self.assertGreater(self.hard.effect_value(view, effect), 0)
        # Com duas respostas na mao tambem nao
        other = self.card('murder2', 'Murder', 'Instant', 'Destroy target creature.', '{1}{B}{B}', 3)
        view, effect = self.removal_scene(strong, commander_out=True, extra_hand=[other])
        self.assertGreater(self.hard.effect_value(view, effect), 0)

    def test_remocao_sai_em_alvo_menor_quando_ele_mata_em_dois_ataques(self):
        small = self.creature('rapida', 1, 2, 1, cost=2)
        murder = self.card('murder', 'Murder', 'Instant', 'Destroy target creature.', '{1}{B}{B}', 3)
        safe = self.table([small], {0: 40, 1: 40}, hand=[murder])
        self.assertLess(self.hard.target_value(safe, small), self.hard.hold_value)
        self.assertEqual(self.hard.effect_value(safe, murder.info.effects[0]), brains.HOLD)
        hurt = self.table([small], {0: 4, 1: 40}, hand=[murder])
        self.assertGreater(self.hard.effect_value(hurt, murder.info.effects[0]), 0)

    def wipe_scene(self, mine, theirs, lives):
        wrath = self.card('wrath', 'Day of Judgment', 'Sorcery', 'Destroy all creatures.', '{2}{W}{W}', 4)
        field = [self.creature('m%d' % index, 0, power, toughness) for index, (power, toughness) in enumerate(mine)]
        for seat, creatures in theirs.items():
            field += [self.creature('o%d-%d' % (seat, index), seat, power, toughness)
                      for index, (power, toughness) in enumerate(creatures)]
        return self.table(field, lives, hand=[wrath]), wrath.info.effects[0]

    def test_limpa_mesa_fica_na_mao_na_frente_e_sai_quando_esta_atras(self):
        # Mesa de 4, eu com a melhor mesa: a soma dos tres oponentes passa a minha, e o Bom limpa; o Hard segura
        view, effect = self.wipe_scene([(4, 4), (4, 4), (3, 3)], {1: [(3, 3), (2, 2)], 2: [(3, 3), (2, 2)], 3: [(3, 3), (2, 2)]},
                                       {0: 40, 1: 40, 2: 40, 3: 40})
        self.assertGreater(self.bom.effect_value(view, effect), 0)
        self.assertEqual(self.hard.effect_value(view, effect), brains.HOLD)
        # Atras (um oponente com a mesa bem maior): o Hard solta mesmo perdendo as dele
        view, effect = self.wipe_scene([(2, 2)], {1: [(5, 5), (4, 4), (3, 3)]}, {0: 40, 1: 40})
        self.assertGreater(self.hard.effect_value(view, effect), 0)
        # Na frente, mas o proximo ataque mata: solta
        view, effect = self.wipe_scene([(6, 6), (6, 6), (6, 6)], {1: [(4, 4), (4, 4), (4, 4), (4, 4), (4, 4)]}, {0: 6, 1: 40})
        self.assertEqual(self.hard.pressure(view), 1.0)
        self.assertGreater(self.hard.effect_value(view, effect), 0)

    def test_planeja_dois_turnos_a_pedra_de_mana_que_destrava_a_carta_cara(self):
        rock = self.card('pedra', 'Mind Stone', 'Artifact', '{T}: Add {C}.', '{2}', 2)
        body = self.card('corpo', 'Hill Giant', 'Creature - Giant', '', '{3}{R}', 4, 3, 3)
        bomb = self.card('bomba', 'Colossus', 'Creature - Giant', 'Trample', '{5}{R}{R}', 7, 8, 8)
        field = [self.land('t0-%d' % index, 0) for index in range(6)]
        view = self.table(field, {0: 40, 1: 40}, hand=[rock, body, bomb])

        def context(land_next):
            plays = [brains.Play('cast', rock, cost=2), brains.Play('cast', body, cost=4)]
            return brains.Context(view=view, plays=plays, capacity=4,
                                  notes={'later': [brains.Play('cast', bomb, cost=7)], 'land_next': land_next})
        # Sem terreno para o turno seguinte: 6 de mana nao pagam a carta de 7; a pedra agora paga
        self.assertEqual(self.hard.pick_play(context(False)).perm.id, 'pedra')
        # Com terreno na mao a carta de 7 ja sai no turno seguinte: melhor o corpo agora
        self.assertEqual(self.hard.pick_play(context(True)).perm.id, 'corpo')
        # O Bom joga a de maior valor agora, nos dois casos
        self.assertEqual({self.bom.pick_play(context(flag)).perm.id for flag in (False, True)}, {'corpo'})

    def test_ataque_que_prepara_o_letal_do_turno_seguinte(self):
        from .combat import resolve as fight
        # Eu: 4/4 pronta e uma 5/5 que acabou de entrar. Ele: 8 de vida e um bloqueador 3/3.
        field = [self.creature('pronta', 0, 4, 4), self.creature('nova', 0, 5, 5, fresh=True), self.creature('muro', 1, 3, 3)]
        view = self.table(field, {0: 40, 1: 8})
        attackers = self.hard.units([view.perm('pronta')])
        outcome = fight(attackers, {})
        self.assertEqual(outcome.player_damage, 4)
        # Com 4 de vida, o ataque seguinte (4/4 + 5/5 contra um bloqueador) mata; sem este ataque nao mataria
        self.assertTrue(self.hard.sets_up_lethal(view, 1, outcome))
        self.assertFalse(self.hard.sets_up_lethal(view, 1, fight([], {})))
        # Se o proximo ataque ja mata de qualquer jeito, este nao "prepara" nada
        view = self.table(field, {0: 40, 1: 4})
        self.assertFalse(self.hard.sets_up_lethal(view, 1, outcome))


# ================================================================ partida gravada
GREEN = {
    'Forest': ('Basic Land — Forest', '', '({T}: Add {G}.)', None, None),
    'Grizzly Bears': ('Creature — Bear', '{1}{G}', '', '2', '2'),
    'Hill Giant': ('Creature — Giant', '{3}{G}', '', '3', '3'),
    'Craw Wurm': ('Creature — Wurm', '{4}{G}{G}', '', '6', '4'),
    'Giant Spider': ('Creature — Spider', '{3}{G}', 'Reach', '2', '4'),
    'Wind Drake': ('Creature — Drake', '{2}{G}', 'Flying', '2', '2'),
    'Elvish Visionary': ('Creature — Elf Shaman', '{1}{G}', 'When Elvish Visionary enters, draw a card.', '1', '1'),
    'Rampant Growth': ('Sorcery', '{1}{G}', 'Search your library for a basic land card, put that card onto the '
                       'battlefield tapped, then shuffle.', None, None),
    'Harmonize': ('Sorcery', '{2}{G}{G}', 'Draw three cards.', None, None),
    'Murder': ('Instant', '{1}{G}{G}', 'Destroy target creature.', None, None),
    'Swords to Plowshares': ('Instant', '{G}', 'Exile target creature. Its controller gains life equal to its power.',
                             None, None),
    'Day of Judgment': ('Sorcery', '{2}{G}{G}', 'Destroy all creatures.', None, None),
    'Lightning Bolt': ('Instant', '{G}', 'Lightning Bolt deals 3 damage to any target.', None, None),
    'Raise the Alarm': ('Instant', '{1}{G}', 'Create two 1/1 green Soldier creature tokens.', None, None),
    'Bonesplitter': ('Artifact — Equipment', '{1}', 'Equipped creature gets +2/+0.\nEquip {1}', None, None),
    'Counterspell': ('Instant', '{G}{G}', 'Counter target spell.', None, None),
    'Primordial Sage': ('Creature — Spirit', '{4}{G}{G}', 'Whenever you cast a creature spell, you may draw a card.',
                        '4', '5'),
}
_SYMBOLS = __import__('re').compile(r'\{([^}]+)\}')


def cmc_of(cost):
    return sum(int(symbol) if symbol.isdigit() else 1 for symbol in _SYMBOLS.findall(cost or ''))


def make_card(name, type_line=None, cost='', text='', power=None, toughness=None, identity='G'):
    if type_line is None:
        type_line, cost, text, power, toughness = GREEN[name]
    return Card.objects.create(
        scryfall_id=uuid.uuid4(), name=name, type_line=type_line, mana_cost=cost, cmc=cmc_of(cost), oracle_text=text,
        power=power, toughness=toughness, colors='' if 'Land' in type_line else 'G', color_identity=identity,
        set_code='tst', set_name='Teste', rarity='common', image_small='https://cards.example/%s.jpg' % uuid.uuid4().hex)


def make_deck(owner, name='Deck verde', lands=24, spells=('Grizzly Bears', 'Hill Giant', 'Craw Wurm'), copies=6):
    commander = make_card('Chefe de %s' % name, 'Legendary Creature — Elf', '{2}{G}', '', '3', '3')
    deck = Deck.objects.create(owner=owner, name=name, commander=commander, is_valid=True, color_identity='G')
    DeckCard.objects.create(deck=deck, card=make_card('Forest'), quantity=lands)
    for spell in spells:
        DeckCard.objects.create(deck=deck, card=make_card(spell), quantity=copies)
    return deck


class BotTableBase(TransactionTestCase):
    """Uma partida solo de verdade (criada por setup.create_solo_game) com a mesa montada a mao."""
    levels = ('medio',)

    def setUp(self):
        for store in (consumers._presence, consumers._game_conns, consumers._recent_cids, consumers._undo,
                      consumers._autopay_keys, consumers._card_cache, seats._bot_gp, runner._tasks, runner._no_bots, runner._poked):
            store.clear()
        self.human = PlayerProfile.objects.create(nickname='Humano-%s' % uuid.uuid4().hex[:6])
        self.deck = make_deck(self.human, 'Deck do humano')
        self.bot_deck = make_deck(self.human, 'Deck do bot')
        self.game = setup.create_solo_game(
            self.human, self.deck, [{'level': level, 'deck': self.bot_deck} for level in self.levels],
            rng=random.Random(7))
        self.me = self.seat(0)
        self.bot = self.seat(1)
        self.keys = 0

    # ----- acesso
    def seat(self, number):
        return GamePlayer.objects.select_related('player').get(game=self.game, seat_position=number)

    def fresh_game(self):
        return Game.objects.get(id=self.game.id)

    def state(self):
        return bot_state(self.fresh_game().table_state)

    def consumer(self, gp):
        made = consumers.GameConsumer()
        made.game_id = str(gp.game_id)
        made.player_id = str(gp.player_id)
        made.seat = gp.seat_position
        return made

    def act(self, gp, action, data=None):
        run = consumers.GameConsumer.__dict__['execute_game_action'].func
        return run(self.consumer(gp), action, {} if data is None else data, None)

    def public(self, gp=None):
        return consumers.GameConsumer.__dict__['get_game_state'].func(self.consumer(gp or self.me))

    def texts(self, **where):
        return list(GameAction.objects.filter(game=self.game, **where).order_by('timestamp').values_list(
            'display_text', flat=True))

    # ----- montar a mesa
    def clear(self, gp, zones=('hand', 'battlefield'), commander=False):
        """Devolve mao e campo do assento para a biblioteca: o teste poe so o que quer.

        O comandante sai da zona de comando (vai para o exilio), a nao ser que o teste seja sobre ele:
        senao o bot o conjuraria antes da carta que o teste quer ver."""
        GameObject.objects.filter(game=self.game, owner=gp, zone__in=zones, is_commander=False).update(zone='library')
        if not commander:
            GameObject.objects.filter(game=self.game, owner=gp, is_commander=True, zone='command').update(zone='exile')

    def put(self, gp, name, zone='hand', tapped=False, **extra):
        """Poe em `zone` uma carta com esse nome tirada da biblioteca do assento (ou criada)."""
        obj = GameObject.objects.filter(game=self.game, owner=gp, zone='library', card__name=name).first()
        if obj is None:
            obj = GameObject.objects.create(game=self.game, card=make_card(name), owner=gp, controller=gp, zone='library')
        obj.zone, obj.is_tapped = zone, tapped
        for key, value in extra.items():
            setattr(obj, key, value)
        obj.save()
        return obj

    def lands(self, gp, amount, tapped=False):
        return [self.put(gp, 'Forest', 'battlefield', tapped) for _ in range(amount)]

    def turn_of(self, gp, number=3):
        """E a vez de `gp`. A carta que ele compra no turno e uma que o bot nao joga: o teste nao depende do sorteio."""
        from django.db.models import F
        Game.objects.filter(id=self.game.id).update(active_player_seat=gp.seat_position, turn_number=number,
                                                    current_phase='main1')
        seats.change(self.game.id, lambda state: state.update(started=True))
        GameObject.objects.filter(game=self.game, owner=gp, zone='library').update(zone_position=F('zone_position') + 1)
        blank = make_card('Carta em branco', 'Instant', '{G}{G}', 'Counter target spell.')
        GameObject.objects.create(game=self.game, card=blank, owner=gp, controller=gp, zone='library', zone_position=0)

    def run_bot(self, limit=80):
        """Roda os passos do bot ate ele parar. Devolve a lista de respostas de step."""
        statuses = []
        for _ in range(limit):
            status = turn.step(self.game.id, random.Random(3))
            statuses.append(status)
            if status != 'acted':
                break
        return statuses

    def zone(self, obj):
        return GameObject.objects.get(id=obj.id).zone

    def life(self, gp):
        return GamePlayer.objects.get(id=gp.id).life


class SoloCreationTests(BotTableBase):
    levels = ('noob', 'hard')

    def test_partida_nasce_solo_com_o_humano_no_assento_zero(self):
        game = self.fresh_game()
        self.assertEqual(game.kind, 'solo')
        self.assertEqual(game.status, 'active')
        self.assertEqual(Lobby.objects.get(game=game).kind, 'solo')
        players = list(game.players.select_related('player').order_by('seat_position'))
        self.assertEqual(players[0].player_id, self.human.id)
        self.assertEqual([gp.player.bot_level for gp in players[1:]], ['noob', 'hard'])
        self.assertTrue(all(gp.player.is_bot and not gp.player.active for gp in players[1:]))
        state = self.state()
        self.assertEqual(state['seats'], {'1': {'level': 'noob'}, '2': {'level': 'hard'}})
        self.assertFalse(state['started'])
        # cada assento com 7 na mao, o comandante na zona de comando e o resto na biblioteca
        for gp in players:
            self.assertEqual(GameObject.objects.filter(game=game, owner=gp, zone='hand').count(), 7)
            self.assertEqual(GameObject.objects.filter(game=game, owner=gp, zone='command').count(), 1)

    def test_estado_da_mesa_diz_quem_e_bot_e_o_nivel(self):
        public = self.public()['bot']
        self.assertEqual(public['seats']['1']['level_name'], 'Noob')
        self.assertEqual(public['seats']['2']['level_name'], 'Hard')
        self.assertFalse(public['paused'])
        self.assertIsNone(public['combat'])
        self.assertTrue(public['limits'])

    def test_partida_sem_bot_nao_ganha_nada_no_estado(self):
        from realtime.tests import make_game
        game, players = make_game()
        made = consumers.GameConsumer()
        made.game_id, made.player_id, made.seat = str(game.id), str(players[0].player_id), 0
        state = consumers.GameConsumer.__dict__['get_game_state'].func(made)
        self.assertIsNone(state['bot'])
        self.assertEqual(turn.step(game.id), 'idle')

    def test_deck_sorteado_e_niveis_invalidos(self):
        game = setup.create_solo_game(self.human, self.deck, [{'level': 'bom', 'deck': None}], rng=random.Random(1))
        self.assertTrue(game.players.get(seat_position=1).deck.is_valid)
        with self.assertRaises(setup.SoloError):
            setup.create_solo_game(self.human, self.deck, [{'level': 'deus', 'deck': None}])
        with self.assertRaises(setup.SoloError):
            setup.create_solo_game(self.human, self.deck, [])
        with self.assertRaises(setup.SoloError):
            setup.create_solo_game(self.human, self.deck, [{'level': 'bom', 'deck': None}] * 4)

    def test_tres_bots_do_mesmo_nivel_tem_nomes_diferentes(self):
        game = setup.create_solo_game(self.human, self.deck, [{'level': 'medio', 'deck': None}] * 3, rng=random.Random(1))
        names = [gp.player.nickname for gp in game.players.select_related('player').order_by('seat_position')][1:]
        self.assertEqual(names, ['Bot Médio', 'Bot Médio 2', 'Bot Médio 3'])

    def test_perfil_de_bot_nao_aparece_para_ninguem(self):
        from django.test import Client
        client = Client()
        session = client.session
        session['table_access'] = True
        session.save()
        page = client.get('/perfis/')
        self.assertEqual(page.status_code, 200)
        self.assertNotContains(page, 'Bot Noob')
        self.assertNotContains(page, 'Bot Hard')
        # nem com o endereco do perfil na mao, nem tentando entrar nele
        bot = PlayerProfile.objects.filter(is_bot=True).first()
        session = client.session
        session['player_id'] = str(bot.id)
        session.save()
        from accounts.views import get_current_player
        request = mock.Mock(session=client.session)
        self.assertIsNone(get_current_player(request))
        self.assertFalse(PlayerProfile.objects.filter(is_bot=True, active=True).exists())


class Lazy(random.Random):
    """Sorteio que sempre cai no "esqueceu": random() devolve 0."""

    def random(self):
        return 0.0


class NoobTurnTests(BotTableBase):
    levels = ('noob',)

    def lazy_turn(self):
        statuses = []
        for _ in range(40):
            statuses.append(turn.step(self.game.id, Lazy(1)))
            if statuses[-1] != 'acted':
                break
        return statuses

    def test_noob_com_carta_que_a_mana_paga_nao_passa_o_turno_em_branco(self):
        # O sorteio manda "parar antes de gastar a mana" todas as vezes: mesmo assim a criatura sai na
        # segunda fase principal, porque o turno ainda estava em branco
        self.clear(self.bot)
        self.lands(self.bot, 4)
        bears = self.put(self.bot, 'Grizzly Bears', 'hand')
        self.turn_of(self.bot)
        self.lazy_turn()
        self.assertEqual(self.zone(bears), 'battlefield')
        self.assertEqual(self.fresh_game().active_player_seat, self.me.seat_position)
        cast = [text for text in self.texts(data__bot=True) if 'Grizzly Bears' in text]
        self.assertTrue(cast, self.texts())

    def test_noob_sem_nada_na_mao_ataca_em_vez_de_passar_em_branco(self):
        # O sorteio manda "esquecer de atacar": sem mais nada para fazer no turno, a criatura ataca
        self.clear(self.bot)
        self.clear(self.me)
        self.put(self.bot, 'Hill Giant', 'battlefield')
        self.turn_of(self.bot)
        self.lazy_turn()
        combat = self.state().get('combat')
        self.assertTrue(combat and combat.get('attackers'), self.texts())
        self.assertTrue(self.state()['seats']['1'].get('did'))

    def test_noob_que_ja_jogou_terreno_ainda_pode_esquecer_o_resto(self):
        self.clear(self.bot)
        self.clear(self.me)
        self.lands(self.bot, 3)
        self.put(self.bot, 'Forest', 'hand')
        bears = self.put(self.bot, 'Grizzly Bears', 'hand')
        giant = self.put(self.bot, 'Hill Giant', 'battlefield')
        self.turn_of(self.bot)
        self.lazy_turn()
        # Jogou o terreno (o turno nao ficou em branco) e, com o sorteio do esquecimento, nao conjurou nem atacou
        self.assertEqual(GameObject.objects.filter(game=self.game, owner=self.bot, zone='battlefield',
                                                   card__name='Forest').count(), 4)
        self.assertEqual(self.zone(bears), 'hand')
        self.assertFalse(GameObject.objects.get(id=giant.id).is_tapped)
        self.assertEqual(self.fresh_game().active_player_seat, self.me.seat_position)


class BotTurnTests(BotTableBase):
    def test_bot_espera_o_humano_mandar_comecar(self):
        Game.objects.filter(id=self.game.id).update(active_player_seat=1)
        self.assertEqual(turn.step(self.game.id), 'idle')
        result = self.act(self.me, 'bot_control', {'op': 'start'})
        self.assertTrue(result['success'], result)
        self.assertTrue(self.state()['started'])
        self.assertEqual(turn.step(self.game.id), 'acted')

    def test_compra_joga_terreno_e_passa(self):
        self.clear(self.bot)
        forest = self.put(self.bot, 'Forest', 'hand')
        self.turn_of(self.bot, number=3)
        library = GameObject.objects.filter(game=self.game, owner=self.bot, zone='library').count()
        statuses = self.run_bot()
        self.assertEqual(statuses[-1], 'idle')
        game = self.fresh_game()
        self.assertEqual(game.active_player_seat, 0)       # passou para o humano
        self.assertEqual(game.turn_number, 4)
        self.assertEqual(self.zone(forest), 'battlefield')
        self.assertEqual(GameObject.objects.filter(game=self.game, owner=self.bot, zone='library').count(), library - 1)
        said = self.texts(data__bot=True)
        self.assertTrue(any('jogou o terreno Forest' in text for text in said), said)

    def test_em_mesa_de_dois_quem_comeca_nao_compra(self):
        self.clear(self.bot)
        self.turn_of(self.bot, number=1)
        hand = GameObject.objects.filter(game=self.game, owner=self.bot, zone='hand').count()
        self.run_bot()
        self.assertEqual(GameObject.objects.filter(game=self.game, owner=self.bot, zone='hand').count(), hand)

    def test_evolving_wilds_e_sacrificado_para_buscar_um_basico(self):
        self.clear(self.bot)
        wilds = GameObject.objects.create(
            game=self.game, owner=self.bot, controller=self.bot, zone='hand',
            card=make_card('Evolving Wilds', 'Land', '', '{T}, Sacrifice this land: Search your library for a basic land '
                           'card, put it onto the battlefield tapped, then shuffle.'))
        self.turn_of(self.bot)
        self.run_bot()
        self.assertEqual(self.zone(wilds), 'graveyard')
        forests = GameObject.objects.filter(game=self.game, controller=self.bot, zone='battlefield', card__name='Forest')
        self.assertEqual(forests.count(), 1)
        self.assertTrue(forests.first().is_tapped or self.fresh_game().active_player_seat == 0)
        self.assertTrue(any('sacrificou Evolving Wilds e buscou Forest' in text for text in self.texts(data__bot=True)))

    # ----- mana que o Auto-Pay nao usa e o bot ativa sozinho
    def new_card(self, gp, name, type_line, cost, text='', zone='hand', power=None, toughness=None, **extra):
        return GameObject.objects.create(game=self.game, owner=gp, controller=gp, zone=zone,
                                         card=make_card(name, type_line, cost, text, power, toughness), **extra)

    def test_terreno_de_filtro_paga_duas_brancas(self):
        self.clear(self.bot)
        plains = self.new_card(self.bot, 'Plains', 'Basic Land — Plains', '', zone='battlefield')
        heath = self.new_card(self.bot, 'Fetid Heath', 'Land', '', '{T}: Add {C}.\n{W/B}, {T}: Add {W}{W}, {W}{B}, or {B}{B}.',
                              zone='battlefield')
        knight = self.new_card(self.bot, 'White Knight', 'Creature — Human Knight', '{W}{W}', '', power='2', toughness='2')
        self.turn_of(self.bot)
        self.run_bot()
        self.assertEqual(self.zone(knight), 'battlefield')
        line = GameAction.objects.filter(game=self.game, data__bot=True, data__card='White Knight').first()
        self.assertEqual(line.data['sources'][0], 'Fetid Heath')
        self.assertEqual(line.data['paid'], '{W}{W}')
        # A reserva do bot nao fica com sobra depois do turno
        pool = (self.fresh_game().table_state.get('mana') or {}).get('1') or {}
        self.assertFalse(any(pool.values()), pool)
        for land in (plains, heath):
            self.assertEqual(self.zone(land), 'battlefield')

    def test_exotic_orchard_gera_a_cor_do_terreno_do_oponente(self):
        self.clear(self.bot)
        self.clear(self.me)
        self.new_card(self.bot, 'Exotic Orchard', 'Land', '',
                      '{T}: Add one mana of any color that a land an opponent controls could produce.', zone='battlefield')
        knight = self.new_card(self.bot, 'Soldado', 'Creature — Human Soldier', '{W}', '', power='1', toughness='1')
        self.turn_of(self.bot)
        self.run_bot()
        self.assertEqual(self.zone(knight), 'hand')          # nenhum oponente tem terreno branco
        self.new_card(self.me, 'Plains', 'Basic Land — Plains', '', zone='battlefield')
        GameObject.objects.filter(game=self.game, controller=self.bot, zone='battlefield').update(is_tapped=False)
        self.turn_of(self.bot, number=5)
        self.run_bot()
        self.assertEqual(self.zone(knight), 'battlefield')

    def test_captivating_cave_troca_uma_mana_por_qualquer_cor(self):
        self.clear(self.bot)
        self.lands(self.bot, 1)
        self.new_card(self.bot, 'Captivating Cave', 'Land', '', '{T}: Add {C}.\n{1}, {T}: Add one mana of any color.',
                      zone='battlefield')
        knight = self.new_card(self.bot, 'Soldado', 'Creature — Human Soldier', '{W}', '', power='1', toughness='1')
        self.turn_of(self.bot)
        self.run_bot()
        self.assertEqual(self.zone(knight), 'battlefield')

    def test_terreno_de_cor_escolhida_o_bot_escolhe_e_usa(self):
        Card.objects.filter(id=self.bot_deck.commander_id).update(color_identity='GW')
        self.clear(self.bot)
        grove = self.new_card(self.bot, 'Thriving Grove', 'Land', '', 'Thriving Grove enters tapped. As it enters, choose a '
                              'color other than green.\n{T}: Add {G} or one mana of the chosen color.')
        knight = self.new_card(self.bot, 'Soldado', 'Creature — Human Soldier', '{W}', '', power='1', toughness='1')
        self.turn_of(self.bot)
        self.run_bot()
        self.assertEqual(self.zone(grove), 'battlefield')
        self.assertEqual(self.state()['seats']['1']['chosen'], {str(grove.id): 'W'})
        self.assertTrue(any('cor escolhida: branco' in text for text in self.texts(data__bot=True)))
        self.assertEqual(self.zone(knight), 'hand')          # entrou virado
        GameObject.objects.filter(id=grove.id).update(is_tapped=False)
        self.turn_of(self.bot, number=5)
        self.run_bot()
        self.assertEqual(self.zone(knight), 'battlefield')

    # ----- custo com X, planeswalker, habilidades ativadas, auras
    def test_criatura_de_custo_x_entra_com_x_marcadores(self):
        self.clear(self.bot)
        self.lands(self.bot, 5)
        hydra = self.new_card(self.bot, 'Hidra', 'Creature — Hydra', '{X}{G}', 'This creature enters with X +1/+1 counters on it.',
                              power='0', toughness='0')
        self.turn_of(self.bot)
        self.run_bot()
        self.assertEqual(self.zone(hydra), 'battlefield')
        self.assertEqual(GameObject.objects.get(id=hydra.id).counters.get('+1/+1'), 4)
        self.assertEqual(GameObject.objects.filter(game=self.game, controller=self.bot, zone='battlefield',
                                                   card__name='Forest', is_tapped=True).count(), 5)
        self.assertTrue(any('conjurou Hidra por {4}{G} com X = 4: entrou com 4 marcadores +1/+1' in text
                            for text in self.texts(data__bot=True)), self.texts(data__bot=True))

    def test_um_marcador_sai_no_singular(self):
        # BOT-14: "entrou com 1 marcadores"
        self.clear(self.bot)
        self.lands(self.bot, 2)
        self.new_card(self.bot, 'Hidra', 'Creature — Hydra', '{X}{G}', 'This creature enters with X +1/+1 counters on it.',
                      power='0', toughness='0')
        self.turn_of(self.bot)
        self.run_bot()
        texts = self.texts(data__bot=True)
        self.assertTrue(any('com X = 1: entrou com 1 marcador +1/+1' in text for text in texts), texts)
        self.assertFalse(any('1 marcadores' in text for text in texts), texts)

    def test_magica_de_dano_x_mata_a_criatura_sem_pagar_a_mais(self):
        self.clear(self.bot)
        self.clear(self.me)
        self.lands(self.bot, 6)
        giant = self.put(self.me, 'Hill Giant', 'battlefield')
        bolt = self.new_card(self.bot, 'Raio medido', 'Sorcery', '{X}{G}', 'Raio medido deals X damage to target creature.')
        self.turn_of(self.bot)
        self.run_bot()
        self.assertEqual(self.zone(bolt), 'graveyard')
        self.assertEqual(self.zone(giant), 'graveyard')
        self.assertTrue(any('com X = 3' in text for text in self.texts(data__bot=True)), self.texts(data__bot=True))

    def test_planeswalker_entra_com_lealdade_e_usa_uma_habilidade_por_turno(self):
        self.clear(self.bot)
        self.clear(self.me)
        self.lands(self.bot, 3)
        walker = self.new_card(self.bot, 'Andarilha', 'Legendary Planeswalker — Teste', '{2}{G}',
                               '+1: Create a 2/2 black Zombie creature token.\n\u22123: Destroy target creature.')
        Card.objects.filter(id=walker.card_id).update(loyalty='4')
        self.turn_of(self.bot)
        self.run_bot()
        self.assertEqual(self.zone(walker), 'battlefield')
        self.assertEqual(GameObject.objects.get(id=walker.id).counters.get('loyalty'), 5)
        tokens = GameObject.objects.filter(game=self.game, controller=self.bot, zone='battlefield', is_token=True)
        self.assertEqual(tokens.count(), 1)
        used = [text for text in self.texts(data__bot=True) if 'ativou Andarilha' in text]
        self.assertEqual(len(used), 1, used)
        # No turno seguinte ha uma criatura que vale a pena destruir: usa o -3, uma vez so
        wurm = self.put(self.me, 'Craw Wurm', 'battlefield')
        self.turn_of(self.bot, number=5)
        self.run_bot()
        self.assertEqual(self.zone(wurm), 'graveyard')
        self.assertEqual(GameObject.objects.get(id=walker.id).counters.get('loyalty'), 2)
        used = [text for text in self.texts(data__bot=True) if 'ativou Andarilha' in text]
        self.assertEqual(len(used), 2, used)

    def test_habilidade_ativada_de_terreno_na_segunda_fase(self):
        self.clear(self.bot)
        self.lands(self.bot, 4)
        castle = self.new_card(self.bot, 'Castelo', 'Land', '', '{T}: Add {G}.\n{2}{G}{G}, {T}: Create a 1/1 green Human '
                               'creature token.', zone='battlefield')
        self.turn_of(self.bot)
        self.run_bot()
        tokens = GameObject.objects.filter(game=self.game, controller=self.bot, zone='battlefield', is_token=True)
        self.assertEqual(tokens.count(), 1)
        self.assertTrue(GameObject.objects.get(id=castle.id).is_tapped)
        self.assertTrue(any('ativou Castelo ({2}{G}{G}, {T})' in text for text in self.texts(data__bot=True)),
                        self.texts(data__bot=True))

    def test_aura_que_conta_florestas_e_aura_que_devolve_a_criatura(self):
        from .effects import remove_perm
        from .actor import Actor
        self.clear(self.bot)
        self.lands(self.bot, 3)
        bears = self.put(self.bot, 'Grizzly Bears', 'battlefield')
        armor = self.new_card(self.bot, 'Blanchwood Armor', 'Enchantment — Aura', '{2}{G}',
                              'Enchant creature\nEnchanted creature gets +1/+1 for each Forest you control.')
        self.turn_of(self.bot)
        self.run_bot()
        self.assertEqual(self.zone(armor), 'battlefield')
        view = read_table(self.fresh_game(), me=1)
        self.assertEqual((view.perm(str(bears.id)).power, view.perm(str(bears.id)).toughness), (5, 5))
        pact = self.new_card(self.bot, 'Unhallowed Pact', 'Enchantment — Aura', '{2}{G}', 'Enchant creature\nWhen enchanted '
                             'creature dies, return that card to the battlefield under your control.', zone='battlefield')
        self.assertTrue(self.act(self.bot, 'attach', {'object_id': str(pact.id), 'target_id': str(bears.id)})['success'])
        view = read_table(self.fresh_game(), me=1)
        remove_perm(Actor(self.game.id, self.bot), view.perm(str(bears.id)), 'destroy')
        self.assertEqual(self.zone(bears), 'battlefield')
        self.assertEqual(self.zone(pact), 'graveyard')
        self.assertTrue(any('Grizzly Bears morreu e voltou ao campo (Unhallowed Pact)' in text
                            for text in self.texts(data__bot=True)))

    def test_bonus_para_todas_as_criaturas_antes_do_combate(self):
        self.clear(self.bot)
        self.clear(self.me)
        self.lands(self.bot, 5)
        first = self.put(self.bot, 'Grizzly Bears', 'battlefield')
        self.put(self.bot, 'Grizzly Bears', 'battlefield')
        overrun = self.new_card(self.bot, 'Atropelo', 'Sorcery', '{2}{G}{G}{G}',
                                'Creatures you control get +3/+3 and gain trample until end of turn.')
        self.turn_of(self.bot)
        self.assertEqual(self.run_bot()[-1], 'wait')
        self.assertEqual(self.zone(overrun), 'graveyard')
        combat = self.state()['combat']
        self.assertEqual(len(combat['attackers']), 2)
        self.assertEqual((combat['attackers'][0]['power'], combat['attackers'][0]['toughness']), (5, 5))
        self.assertEqual(combat['attackers'][0]['kw'], ['trample'])
        # No turno seguinte o bonus acabou
        self.act(self.me, 'bot_block', {'combat_id': combat['id'], 'blocks': {}})
        Game.objects.filter(id=self.game.id).update(turn_number=9)
        self.assertEqual(read_table(self.fresh_game(), me=1).perm(str(first.id)).power, 2)

    def test_so_joga_um_terreno_por_turno(self):
        self.clear(self.bot)
        for _ in range(3):
            self.put(self.bot, 'Forest', 'hand')
        self.turn_of(self.bot)
        self.run_bot()
        self.assertEqual(GameObject.objects.filter(game=self.game, controller=self.bot, zone='battlefield').count(), 1)

    def test_conjura_pagando_o_custo_com_as_proprias_fontes(self):
        self.clear(self.bot)
        lands = self.lands(self.bot, 2)
        bears = self.put(self.bot, 'Grizzly Bears', 'hand')
        self.turn_of(self.bot)
        self.run_bot()
        self.assertEqual(self.zone(bears), 'battlefield')
        paid = GameAction.objects.filter(game=self.game, data__autopay=True).first()
        self.assertIsNotNone(paid)
        self.assertEqual(len(paid.data['sources']), 2)
        self.assertTrue(any('conjurou Grizzly Bears' in text for text in self.texts(data__bot=True)))
        # as duas florestas foram viradas no turno dele (desviram so no proximo turno dele)
        self.assertEqual(GameObject.objects.filter(id__in=[land.id for land in lands], is_tapped=True).count(), 2)

    def test_registro_da_tela_tem_uma_linha_por_jogada_do_bot(self):
        self.clear(self.bot)
        self.lands(self.bot, 1)
        self.put(self.bot, 'Forest', 'hand')
        self.put(self.bot, 'Grizzly Bears', 'hand')
        mine = self.put(self.me, 'Grizzly Bears', 'hand')
        self.assertTrue(self.act(self.me, 'move_card', {'object_id': str(mine.id), 'zone': 'battlefield'})['success'])
        self.turn_of(self.bot)
        self.run_bot()
        everything = self.texts()
        shown = [row['display_text'] for row in self.public()['recent_actions']]
        nick = self.bot.player.nickname
        # No banco continua tudo (desfazer, replay e historico usam): virou, pagou, moveu
        self.assertTrue(any(text.startswith(nick + ' virou') for text in everything), everything)
        self.assertTrue(any('de hand para battlefield' in text and text.startswith(nick) for text in everything))
        # Na tela, do bot ficam a compra, o terreno, a magica com o custo e a passagem do turno
        from_bot = [text for text in shown if text.startswith(nick)]
        self.assertIn('%s jogou o terreno Forest' % nick, from_bot)
        self.assertIn('%s conjurou Grizzly Bears por {1}{G}' % nick, from_bot)
        self.assertFalse([text for text in from_bot if ' virou ' in text or ' moveu ' in text or ' pagou ' in text], from_bot)
        self.assertFalse([text for text in shown if text.startswith('Fase:')], shown)
        # A jogada do humano continua la, do jeito que a mesa escreve
        self.assertTrue(any(text.startswith(self.me.player.nickname + ' conjurou Grizzly Bears') for text in shown), shown)

    def test_nao_conjura_o_que_nao_consegue_pagar(self):
        self.clear(self.bot)
        self.lands(self.bot, 1)
        wurm = self.put(self.bot, 'Craw Wurm', 'hand')
        self.turn_of(self.bot)
        self.run_bot()
        self.assertEqual(self.zone(wurm), 'hand')
        self.assertFalse(GameAction.objects.filter(game=self.game, data__autopay=True).exists())

    def test_comandante_com_imposto(self):
        self.clear(self.bot, commander=True)
        commander = GameObject.objects.get(game=self.game, owner=self.bot, is_commander=True)
        commander.commander_cast_count = 1
        commander.save()
        self.lands(self.bot, 3)                 # {2}{G} + 2 de imposto = 5: com 3 (ou 4, se comprar terreno) nao sai
        self.turn_of(self.bot, number=3)
        self.run_bot()
        self.assertEqual(self.zone(commander), 'command')
        self.clear(self.bot, commander=True)
        self.lands(self.bot, 5)
        self.turn_of(self.bot, number=5)
        self.run_bot()
        self.assertEqual(self.zone(commander), 'battlefield')
        self.assertEqual(GameObject.objects.get(id=commander.id).commander_cast_count, 2)
        self.assertTrue(any('conjurou o comandante' in text for text in self.texts(data__bot=True)))

    def test_permanente_com_texto_que_o_bot_nao_aplica_vai_para_o_registro(self):
        self.clear(self.bot)
        self.lands(self.bot, 6)
        # era a Rhystic Study: agora a propria mesa cobra quem jogou (repeats.handled)
        text = 'If an opponent would mill one or more cards, they mill twice that many cards instead.'
        GameObject.objects.create(game=self.game, owner=self.bot, controller=self.bot, zone='hand',
                                  card=make_card('Moinho', 'Enchantment', '{2}{G}', text))
        self.turn_of(self.bot)
        self.run_bot()
        row = GameAction.objects.filter(game=self.game, data__bot=True, data__card='Moinho').first()
        self.assertIsNotNone(row)
        self.assertEqual(row.data['unread'], [text])
        feed = self.public()['bot']['feed']
        self.assertTrue(any(item['unread'] for item in feed))

    def test_nao_joga_anulacao(self):
        self.clear(self.bot)
        self.lands(self.bot, 4)
        counter = self.put(self.bot, 'Counterspell', 'hand')
        self.turn_of(self.bot)
        self.run_bot()
        self.assertEqual(self.zone(counter), 'hand')

    def test_descarta_ate_sete_no_fim_do_turno(self):
        self.clear(self.bot)
        for _ in range(10):
            self.put(self.bot, 'Craw Wurm', 'hand')
        self.turn_of(self.bot)
        self.run_bot()
        self.assertEqual(GameObject.objects.filter(game=self.game, owner=self.bot, zone='hand').count(), 7)

    def test_mulligan_do_bot_usa_as_acoes_da_mesa(self):
        self.clear(self.bot, zones=('hand',))
        for _ in range(7):
            self.put(self.bot, 'Craw Wurm', 'hand')       # mao sem terreno: os niveis com criterio trocam
        done = turn.mulligans(self.game.id, 1, random.Random(5))
        self.assertGreaterEqual(done, 1)
        hand = GameObject.objects.filter(game=self.game, owner=self.bot, zone='hand').count()
        self.assertEqual(hand, 7 - done)                  # em mesa de dois nenhum mulligan e gratis
        self.assertTrue(self.fresh_game().table_state['mull']['1']['kept'])
        self.assertEqual(GameObject.objects.filter(game=self.game, owner=self.bot, is_token=False).count(),
                         sim.census(self.game.id)[self.bot.id])


class BotEffectTests(BotTableBase):
    def cast(self, name, lands=4):
        self.clear(self.bot)
        self.clear(self.me)
        self.lands(self.bot, lands)
        return self.put(self.bot, name, 'hand')

    def test_remocao_no_alvo_do_humano_com_o_complemento(self):
        spell = self.cast('Swords to Plowshares')
        wurm = self.put(self.me, 'Craw Wurm', 'battlefield')
        self.turn_of(self.bot)
        self.run_bot()
        self.assertEqual(self.zone(wurm), 'exile')
        self.assertEqual(self.zone(spell), 'graveyard')
        self.assertEqual(self.life(self.me), 46)
        row = GameAction.objects.filter(game=self.game, data__bot=True, data__card='Swords to Plowshares').first()
        self.assertIn('exilou Craw Wurm (de %s)' % self.human.nickname, row.display_text)
        self.assertEqual(row.data['marks'][0]['name'], 'Craw Wurm')
        self.assertEqual(row.data['marks'][0]['seat'], 0)

    def test_remocao_sem_alvo_fica_na_mao(self):
        spell = self.cast('Murder')
        self.turn_of(self.bot)
        self.run_bot()
        self.assertEqual(self.zone(spell), 'hand')

    def test_limpa_mesa_quando_esta_atras(self):
        spell = self.cast('Day of Judgment')
        mine = [self.put(self.me, 'Craw Wurm', 'battlefield') for _ in range(3)]
        self.turn_of(self.bot)
        self.run_bot()
        self.assertEqual(self.zone(spell), 'graveyard')
        self.assertEqual({self.zone(obj) for obj in mine}, {'graveyard'})

    def test_dano_direto(self):
        self.cast('Lightning Bolt')
        bears = self.put(self.me, 'Hill Giant', 'battlefield')
        self.turn_of(self.bot)
        self.run_bot()
        self.act(self.me, 'next_turn', {})        # sem alvo urgente ele espera o fim do turno do oponente
        # o alvo e do nivel: ou a criatura morre ou o humano leva 3
        self.assertTrue(self.zone(bears) == 'graveyard' or self.life(self.me) == 37)

    def test_compra_e_busca_de_terreno(self):
        self.cast('Harmonize')
        self.turn_of(self.bot)
        before = GameObject.objects.filter(game=self.game, owner=self.bot, zone='library').count()
        self.run_bot()
        self.assertTrue(any('comprou 3 cartas' in text for text in self.texts(data__bot=True)))
        self.assertLessEqual(GameObject.objects.filter(game=self.game, owner=self.bot, zone='library').count(), before - 4)

        self.cast('Rampant Growth', lands=2)
        self.turn_of(self.bot, number=5)
        self.run_bot()
        fetched = GameObject.objects.filter(game=self.game, controller=self.bot, zone='battlefield', card__name='Forest')
        self.assertEqual(fetched.count(), 3)
        self.assertTrue(any('buscou Forest' in text for text in self.texts(data__bot=True)))

    def test_fichas(self):
        self.cast('Raise the Alarm')
        self.turn_of(self.bot)
        self.run_bot()
        self.act(self.me, 'next_turn', {})        # as fichas entram no fim do turno do oponente
        tokens = GameObject.objects.filter(game=self.game, controller=self.bot, is_token=True)
        self.assertEqual(tokens.count(), 2)
        self.assertEqual({(token.token_power, token.token_toughness) for token in tokens}, {('1', '1')})

    def test_equipa_a_criatura(self):
        self.clear(self.bot)
        self.lands(self.bot, 2)
        bears = self.put(self.bot, 'Grizzly Bears', 'battlefield')
        splitter = self.put(self.bot, 'Bonesplitter', 'battlefield')
        self.turn_of(self.bot)
        self.run_bot()
        links = self.fresh_game().table_state.get('attach') or {}
        self.assertEqual(links.get(str(splitter.id)), str(bears.id))
        view = read_table(self.fresh_game(), me=1)
        self.assertEqual(view.perm(bears.id).power, 4)


class CombatProtocolTests(BotTableBase):
    levels = ('bom',)

    def bot_swings(self, *names):
        """O bot ja tem criaturas prontas e ataca. Devolve (objetos, combate pendente)."""
        self.clear(self.bot)
        self.clear(self.me)
        made = [self.put(self.bot, name, 'battlefield') for name in names]
        self.turn_of(self.bot)
        return made

    def test_bot_ataca_e_espera_os_bloqueios(self):
        wurm, = self.bot_swings('Craw Wurm')
        statuses = self.run_bot()
        self.assertEqual(statuses[-1], 'wait')
        combat = self.state()['combat']
        self.assertEqual(combat['defender_seat'], 0)
        self.assertEqual([item['name'] for item in combat['attackers']], ['Craw Wurm'])
        self.assertEqual((combat['attackers'][0]['power'], combat['attackers'][0]['toughness']), (6, 4))
        self.assertTrue(GameObject.objects.get(id=wurm.id).is_tapped)
        # parado ate a resposta: nenhum passo novo, a vez continua dele
        self.assertEqual(turn.step(self.game.id), 'idle')
        self.assertEqual(self.fresh_game().active_player_seat, 1)
        self.assertEqual(self.public()['bot']['combat']['id'], combat['id'])

    def test_sem_bloquear_o_humano_leva_o_dano(self):
        self.bot_swings('Craw Wurm')
        self.run_bot()
        combat = self.state()['combat']
        result = self.act(self.me, 'bot_block', {'combat_id': combat['id'], 'blocks': {}})
        self.assertTrue(result['success'], result)
        self.assertEqual(self.life(self.me), 34)
        self.assertIsNone(self.state().get('combat'))
        last = self.state()['last']
        self.assertEqual((last['player_damage'], last['life_before'], last['life_after']), (6, 40, 34))
        # o bot segue o turno e passa
        self.run_bot()
        self.assertEqual(self.fresh_game().active_player_seat, 0)

    def test_bloqueio_mata_a_criatura_do_bot_e_avisa_a_do_humano(self):
        attacker, = self.bot_swings('Hill Giant')
        self.run_bot()
        mine = self.put(self.me, 'Hill Giant', 'battlefield')
        combat = self.state()['combat']
        result = self.act(self.me, 'bot_block', {'combat_id': combat['id'], 'blocks': {str(attacker.id): [str(mine.id)]}})
        self.assertTrue(result['success'], result)
        self.assertEqual(self.life(self.me), 40)
        self.assertEqual(self.zone(attacker), 'graveyard')     # a do bot, o bot move
        self.assertEqual(self.zone(mine), 'battlefield')       # a do humano fica: a mesa e manual
        last = self.state()['last']
        self.assertEqual([entry['name'] for entry in last['dead_bot']], ['Hill Giant'])
        self.assertEqual([entry['id'] for entry in last['dead_human']], [str(mine.id)])
        self.assertTrue(any('não movida' in text for text in self.texts(action_type='damage')))

    def test_bloqueio_ilegal_e_recusado_e_forcado_passa(self):
        attacker, = self.bot_swings('Wind Drake')
        self.run_bot()
        mine = self.put(self.me, 'Hill Giant', 'battlefield')
        combat = self.state()['combat']
        blocks = {str(attacker.id): [str(mine.id)]}
        refused = self.act(self.me, 'bot_block', {'combat_id': combat['id'], 'blocks': blocks})
        self.assertFalse(refused['success'])
        self.assertIn('voar', refused['error'])
        self.assertIsNotNone(self.state().get('combat'))
        forced = self.act(self.me, 'bot_block', {'combat_id': combat['id'], 'blocks': blocks, 'force': True})
        self.assertTrue(forced['success'], forced)
        self.assertEqual(self.life(self.me), 40)
        # O registro diz o que o humano fez (confirmou fora da regra), nao que mexeu em poder/resistencia
        last = self.state()['last']
        self.assertTrue(last['forced'])
        self.assertFalse(last['adjusted'])
        line = self.texts(action_type='damage')[-1]
        self.assertIn('bloqueio confirmado fora da regra', line)
        self.assertNotIn('ajustados', line)

    def test_um_bloqueador_so_contra_ameacar_tem_aviso_na_previa_e_no_registro(self):
        self.clear(self.bot)
        self.clear(self.me)
        venom = GameObject.objects.create(
            game=self.game, owner=self.bot, controller=self.bot, zone='battlefield',
            card=make_card('Agente', 'Creature — Symbiote', '{2}{G}', 'Menace', '2', '3'))
        self.turn_of(self.bot)
        self.run_bot()
        mine = self.put(self.me, 'Hill Giant', 'battlefield')
        combat = self.state()['combat']
        blocks = {str(venom.id): [str(mine.id)]}
        # Sem forcar: a previa recusa o bloqueio com o motivo
        plain = self.act(self.me, 'bot_preview', {'combat_id': combat['id'], 'blocks': blocks})['preview']
        self.assertIn('ameaçar', plain['problem'])
        # Forcando: a conta vem, mas a linha avisa que um bloqueador sozinho nao vale
        seen = self.act(self.me, 'bot_preview', {'combat_id': combat['id'], 'blocks': blocks, 'force': True})['preview']
        self.assertEqual(seen['problem'], '')
        self.assertTrue(seen['forced'])
        self.assertFalse(seen['adjusted'])
        self.assertIn('ameaçar', seen['rows'][0]['warning'])
        self.assertTrue(seen['rows'][0]['died'])
        done = self.act(self.me, 'bot_block', {'combat_id': combat['id'], 'blocks': blocks, 'force': True})
        self.assertTrue(done['success'], done)
        line = self.texts(action_type='damage')[-1]
        self.assertIn('bloqueio confirmado fora da regra', line)
        self.assertIn('ameaçar', line)
        self.assertNotIn('ajustados', line)
        last = self.state()['last']
        self.assertEqual((last['forced'], last['adjusted']), (True, False))
        self.assertIn('ameaçar', last['rows'][0]['warning'])

    def test_poder_ajustado_pelo_humano_entra_na_conta(self):
        attacker, = self.bot_swings('Hill Giant')
        self.run_bot()
        mine = self.put(self.me, 'Grizzly Bears', 'battlefield')
        combat = self.state()['combat']
        result = self.act(self.me, 'bot_block', {
            'combat_id': combat['id'], 'blocks': {str(attacker.id): [str(mine.id)]}, 'pt': {str(mine.id): [5, 5]}})
        self.assertTrue(result['success'], result)
        self.assertEqual(self.zone(attacker), 'graveyard')
        self.assertTrue(self.state()['last']['adjusted'])
        self.assertEqual(self.state()['last']['dead_human'], [])

    def test_bloqueio_repetido_ou_com_carta_alheia(self):
        first, second = self.bot_swings('Hill Giant', 'Hill Giant')
        self.run_bot()
        mine = self.put(self.me, 'Craw Wurm', 'battlefield')
        combat = self.state()['combat']
        twice = self.act(self.me, 'bot_block', {'combat_id': combat['id'], 'blocks': {
            str(first.id): [str(mine.id)], str(second.id): [str(mine.id)]}})
        self.assertFalse(twice['success'])
        foreign = self.act(self.me, 'bot_block', {'combat_id': combat['id'], 'blocks': {str(first.id): [str(second.id)]}})
        self.assertFalse(foreign['success'])
        gone = self.act(self.me, 'bot_block', {'combat_id': 'c-outro', 'blocks': {}})
        self.assertEqual(gone['code'], 'gone')
        self.assertEqual(self.life(self.me), 40)

    def test_dano_de_comandante_do_bot_e_contado(self):
        self.clear(self.bot)
        self.clear(self.me)
        commander = GameObject.objects.get(game=self.game, owner=self.bot, is_commander=True)
        commander.zone = 'battlefield'
        commander.save()
        self.turn_of(self.bot)
        self.run_bot()
        combat = self.state()['combat']
        self.assertTrue(combat['attackers'][0]['is_commander'])
        self.act(self.me, 'bot_block', {'combat_id': combat['id'], 'blocks': {}})
        table = self.fresh_game().table_state
        self.assertEqual(table['cmd_damage']['0'][str(commander.id)], 3)
        self.assertEqual(self.life(self.me), 37)
        self.assertEqual(self.state()['last']['commander_damage'], 3)
        self.assertFalse(self.state()['last']['commander_loss'])

    def test_humano_com_21_de_dano_de_comandante_perde_como_o_bot(self):
        self.clear(self.bot)
        self.clear(self.me)
        commander = GameObject.objects.get(game=self.game, owner=self.bot, is_commander=True)
        commander.zone = 'battlefield'
        commander.save()
        self.act(self.me, 'commander_damage', {'target_seat': 0, 'commander_id': str(commander.id), 'delta': 18,
                                               'affect_life': False})
        self.turn_of(self.bot)
        self.run_bot()
        combat = self.state()['combat']
        seen = self.act(self.me, 'bot_preview', {'combat_id': combat['id'], 'blocks': {}})['preview']
        self.assertTrue(seen['lethal'])
        # A previa diz POR QUE mata: nao e a vida (40 -> 37), e o dano de comandante (18 -> 21)
        self.assertEqual(seen['lethal_by'], 'commander')
        self.assertEqual(seen['life_after'], 37)
        self.assertEqual((seen['lethal_commander']['id'], seen['lethal_commander']['total']), (str(commander.id), 21))
        self.act(self.me, 'bot_block', {'combat_id': combat['id'], 'blocks': {}})
        me = GamePlayer.objects.get(id=self.me.id)
        self.assertEqual(me.life, 37)
        self.assertFalse(me.is_alive)
        game = self.fresh_game()
        self.assertEqual(game.status, 'finished')
        self.assertEqual(game.winner_id, self.bot.id)
        self.assertTrue(self.state()['last']['commander_loss'])
        self.assertEqual(self.state()['last']['lethal_by'], 'commander')
        name = self.me.player.nickname
        self.assertIn('%s recebeu 21 de dano de um comandante e perdeu' % name, self.texts(data__bot=True))
        # Desfazer o bloqueio devolve o humano a partida
        self.assertTrue(self.act(self.me, 'undo')['success'])
        self.assertTrue(GamePlayer.objects.get(id=self.me.id).is_alive)
        self.assertEqual(self.fresh_game().status, 'active')

    def test_previa_diz_quando_o_letal_e_pela_vida(self):
        self.bot_swings('Craw Wurm')
        self.run_bot()
        GamePlayer.objects.filter(id=self.me.id).update(life=5)
        combat = self.state()['combat']
        seen = self.act(self.me, 'bot_preview', {'combat_id': combat['id'], 'blocks': {}})['preview']
        self.assertEqual((seen['lethal'], seen['lethal_by'], seen['lethal_commander']), (True, 'life', None))
        GamePlayer.objects.filter(id=self.me.id).update(life=40)
        seen = self.act(self.me, 'bot_preview', {'combat_id': combat['id'], 'blocks': {}})['preview']
        self.assertEqual((seen['lethal'], seen['lethal_by']), (False, ''))

    def test_humano_com_21_de_comandante_ou_10_de_veneno_posto_a_mao_tambem_perde(self):
        name = self.me.player.nickname
        commander = GameObject.objects.get(game=self.game, owner=self.bot, is_commander=True)
        seats.change(self.game.id, lambda state: state.update(started=True))
        # Veneno: o humano marca 10 em si mesmo; no passo seguinte dos bots ele sai da partida
        self.assertTrue(self.act(self.me, 'poison', {'target_seat': 0, 'delta': 10})['success'])
        self.assertEqual(turn.step(self.game.id), 'acted')
        self.assertFalse(GamePlayer.objects.get(id=self.me.id).is_alive)
        self.assertEqual(self.fresh_game().status, 'finished')
        self.assertIn('%s chegou a 10 marcadores de veneno e perdeu' % name, self.texts(data__bot=True))
        # O desfazer volta a jogada que o levou ali (o veneno), nao so a derrota
        self.assertTrue(self.act(self.me, 'undo')['success'])
        me = GamePlayer.objects.get(id=self.me.id)
        self.assertTrue(me.is_alive)
        self.assertEqual(me.poison_counters, 0)
        self.assertEqual(self.fresh_game().status, 'active')
        # Dano de comandante posto a mao (sem mexer na vida): a mesma regra e a mesma linha do bot
        self.act(self.me, 'commander_damage', {'target_seat': 0, 'commander_id': str(commander.id), 'delta': 21,
                                               'affect_life': False})
        self.assertEqual(turn.step(self.game.id), 'acted')
        self.assertFalse(GamePlayer.objects.get(id=self.me.id).is_alive)
        self.assertIn('%s recebeu 21 de dano de um comandante e perdeu' % name, self.texts(data__bot=True))
        self.assertEqual(self.fresh_game().winner_id, self.bot.id)

    def star_card(self, gp, name, type_line, cost, text, power, toughness, zone='battlefield'):
        return GameObject.objects.create(game=self.game, owner=gp, controller=gp, zone=zone,
                                         card=make_card(name, type_line, cost, text, power, toughness))

    def test_daxos_ataca_sem_bloqueio_e_continua_vivo(self):
        # BOT-17: Daxos e 2/*, resistencia igual a devocao ao branco. Era lido como 2/0 e "morria" sem bloqueio
        self.clear(self.bot)
        self.clear(self.me)
        daxos = self.star_card(self.me, 'Daxos, Blessed by the Sun', 'Legendary Enchantment Creature — Demigod', '{W}{W}', "Daxos's toughness is equal to your devotion to white.\nWhenever another creature you control enters or dies, you gain 1 life.", '2', '*')
        self.turn_of(self.me)
        units = self.public()['bot']['units']
        self.assertEqual((units[str(daxos.id)]['power'], units[str(daxos.id)]['toughness']), (2, 2))   # {W}{W} dele mesmo
        self.assertEqual(units[str(daxos.id)]['pt_unknown'], [])
        result = self.act(self.me, 'bot_attack', {'attackers': [str(daxos.id)], 'target_seat': 1})
        self.assertTrue(result['success'], result)
        last = self.state()['last']
        self.assertEqual((last['rows'][0]['toughness'], last['rows'][0]['died'], last['dead_human']), (2, False, []))
        self.assertEqual(self.life(self.bot), 38)
        self.assertEqual(self.zone(daxos), 'battlefield')
        self.assertFalse(any('Morrem' in text for text in self.texts(data__bot=True)))

    def test_valor_calculado_soma_devocao_marcador_e_equipamento(self):
        self.clear(self.bot)
        self.clear(self.me)
        daxos = self.star_card(self.me, 'Daxos, Blessed by the Sun', 'Legendary Enchantment Creature — Demigod', '{W}{W}', "Daxos's toughness is equal to your devotion to white.\nWhenever another creature you control enters or dies, you gain 1 life.", '2', '*')
        self.star_card(self.me, 'Soldado Branco', 'Creature — Soldier', '{1}{W}', '', '1', '1')
        maro = self.star_card(self.me, 'Maro', 'Creature — Elemental', '{2}{G}{G}',
                              "Maro's power and toughness are each equal to the number of cards in your hand.", '*', '*')
        for _ in range(3):
            self.put(self.me, 'Forest', 'hand')
        GameObject.objects.filter(id=maro.id).update(counters={'+1/+1': 1})
        axe = self.put(self.me, 'Bonesplitter', 'battlefield')
        self.assertTrue(self.act(self.me, 'attach', {'object_id': str(axe.id), 'target_id': str(maro.id)})['success'])
        elder = self.star_card(self.me, 'Dungrove Elder', 'Creature — Treefolk', '{2}{G}',
                               "Dungrove Elder's power and toughness are each equal to the number of Forests you control.",
                               '*', '*')
        self.lands(self.me, 4)
        wurm = self.star_card(self.me, 'Boneyard Wurm', 'Creature — Wurm', '{1}{G}',
                              "Boneyard Wurm's power and toughness are each equal to the number of creature cards in your "
                              "graveyard.", '*', '*')
        self.put(self.me, 'Grizzly Bears', 'graveyard')
        self.put(self.me, 'Hill Giant', 'graveyard')
        self.put(self.me, 'Rampant Growth', 'graveyard')
        self.turn_of(self.me)
        units = self.public()['bot']['units']

        def stats(obj):
            return units[str(obj.id)]['power'], units[str(obj.id)]['toughness'], units[str(obj.id)]['pt_unknown']
        self.assertEqual(stats(daxos), (2, 3, []))      # devocao: {W}{W} dele + {W} do soldado
        self.assertEqual(stats(maro), (6, 4, []))       # 3 cartas na mao, +1/+1 do marcador, +2/+0 do equipamento
        self.assertEqual(stats(elder), (4, 4, []))      # 4 Forests
        self.assertEqual(stats(wurm), (2, 2, []))       # 2 criaturas no cemiterio (a magica nao conta)

    def test_resistencia_que_o_bot_nao_sabe_calcular_pede_o_lapis_e_nao_morre(self):
        attacker, = self.bot_swings('Craw Wurm')
        self.run_bot()
        # (a criatura entra depois do ataque declarado: com ela na mesa o Bom nem atacaria, ver o teste seguinte)
        goyf = self.star_card(self.me, 'Tarmogoyf', 'Creature — Lhurgoyf', '{1}{G}',
                              "Tarmogoyf's power is equal to the number of colors among cards in all graveyards and "
                              "its toughness is equal to that number plus 1.", '*', '1+*')
        combat = self.state()['combat']
        blocks = {str(attacker.id): [str(goyf.id)]}
        seen = self.act(self.me, 'bot_preview', {'combat_id': combat['id'], 'blocks': blocks})['preview']
        blocker = seen['rows'][0]['blockers'][0]
        # Palpite pelo custo no lugar do zero (2 de mana: 2 / 1+2), marcado como desconhecido
        self.assertEqual((blocker['power'], blocker['toughness']), (2, 3))
        self.assertEqual(blocker['pt_unknown'], ['power', 'toughness'])
        self.assertEqual(blocker['pt_note'], 'poder e resistência dependem do texto: ajuste no lápis')
        self.assertEqual(seen['rows'][0]['blockers_died'], [])
        self.assertEqual(seen['rows'][0]['pt_note'], '')          # o atacante do bot tem numeros fixos
        # Confirmado sem lapis: 6 de dano nao matam uma resistencia que a mesa nao sabe
        self.assertTrue(self.act(self.me, 'bot_block', {'combat_id': combat['id'], 'blocks': blocks})['success'])
        last = self.state()['last']
        self.assertEqual((last['dead_human'], last['adjusted']), ([], False))
        self.assertTrue(any('Tarmogoyf: poder e resistência dependem do texto: ajuste no lápis' in text
                            for text in self.texts(data__bot=True)), self.texts(data__bot=True))
        # Com o numero posto no lapis vale o do humano: 4/5 mata nao, 6 de dano em resistencia 5 mata
        self.assertTrue(self.act(self.me, 'undo')['success'])
        fixed = {'combat_id': combat['id'], 'blocks': blocks, 'pt': {str(goyf.id): [4, 5]}}
        seen = self.act(self.me, 'bot_preview', fixed)['preview']
        blocker = seen['rows'][0]['blockers'][0]
        self.assertEqual((blocker['power'], blocker['toughness'], blocker['pt_unknown'], blocker['pt_note']), (4, 5, [], ''))
        self.assertEqual(seen['rows'][0]['blockers_died'], [str(goyf.id)])
        self.assertTrue(self.act(self.me, 'bot_block', fixed)['success'])
        last = self.state()['last']
        self.assertEqual([entry['name'] for entry in last['dead_human']], ['Tarmogoyf'])
        self.assertTrue(last['adjusted'])

    def test_bot_nao_conta_com_a_morte_de_resistencia_desconhecida(self):
        # Criatura do humano com resistencia desconhecida: a magica de dano do Bom nao a escolhe como alvo
        # que morre, o bot nao ataca em cima dela contando que ela morre, e bloqueada ela nao morre
        self.clear(self.bot)
        self.clear(self.me)
        goyf = self.star_card(self.me, 'Tarmogoyf', 'Creature — Lhurgoyf', '{1}{G}',
                              "Tarmogoyf's power is equal to the number of colors among cards in all graveyards and "
                              "its toughness is equal to that number plus 1.", '*', '1+*')
        self.put(self.bot, 'Craw Wurm', 'battlefield')
        view = read_table(self.fresh_game(), me=1)
        perm = view.perm(str(goyf.id))
        self.assertEqual((perm.power, perm.toughness, perm.unknown), (2, 3, frozenset(['power', 'toughness'])))
        self.assertFalse(perm.dies_to(99))
        bolt = C.read('Lightning Bolt', 'Instant', 'Lightning Bolt deals 3 damage to any target.', '{R}', 1)
        self.assertEqual(brains.brain_for('bom').burn_candidates(view, bolt.effects[0]), [])
        # Na vez do bot: a 6/4 dele nao ataca em cima de um bloqueador que a conta nao sabe matar
        self.turn_of(self.bot)
        self.run_bot()
        self.assertIsNone(self.state().get('combat'))
        self.assertFalse(any('atacou' in text for text in self.texts(data__bot=True)), self.texts(data__bot=True))
        # Na minha vez: ele pode bloquear para segurar o dano, mas a conta nao mata a minha criatura
        self.turn_of(self.me)
        GameObject.objects.filter(game=self.game, owner=self.bot, zone='battlefield').update(is_tapped=False)
        result = self.act(self.me, 'bot_attack', {'attackers': [str(goyf.id)], 'target_seat': 1})
        self.assertTrue(result['success'], result)
        last = self.state()['last']
        self.assertEqual((last['rows'][0]['died'], last['dead_human']), (False, []))
        self.assertEqual(last['rows'][0]['pt_unknown'], ['power', 'toughness'])
        self.assertEqual(self.zone(goyf), 'battlefield')

    # ---- BOT-19: o bot que perde pela regra sai eliminado, com o motivo; ninguem "concede"
    def exits(self):
        from game import stats
        seats_now = list(GamePlayer.objects.filter(game=self.game).select_related('player', 'deck').order_by('seat_position'))
        return {seat.seat_position: info for seat in seats_now
                for info in [stats.build_summary(self.fresh_game(), seats_now)['exits'].get(seat.id)] if info}

    def assert_ruled_out(self, line):
        bot = GamePlayer.objects.get(id=self.bot.id)
        self.assertFalse(bot.is_alive)
        self.assertTrue(bot.has_lost)
        game = self.fresh_game()
        self.assertEqual((game.status, game.winner_id), ('finished', self.me.id))
        self.assertIn('%s %s e perdeu' % (self.bot.player.nickname, line), self.texts())
        self.assertFalse(GameAction.objects.filter(game=self.game, action_type='concede').exists())
        self.assertFalse(any('concedeu' in text for text in self.texts()), self.texts())

    def assert_back_in_game(self):
        self.assertTrue(GamePlayer.objects.get(id=self.bot.id).is_alive)
        game = self.fresh_game()
        self.assertEqual((game.status, game.winner_id), ('active', None))

    def test_bot_com_21_de_dano_de_comandante_no_meu_ataque_sai_eliminado_e_o_desfazer_devolve(self):
        self.clear(self.bot)
        self.clear(self.me, commander=True)
        commander = GameObject.objects.get(game=self.game, owner=self.me, is_commander=True)
        commander.zone = 'battlefield'
        commander.save()
        self.turn_of(self.me)
        self.act(self.me, 'commander_damage', {'target_seat': 1, 'commander_id': str(commander.id), 'delta': 18,
                                               'affect_life': False})
        result = self.act(self.me, 'bot_attack', {'attackers': [str(commander.id)], 'target_seat': 1})
        self.assertTrue(result['success'], result)
        self.assertEqual(self.life(self.bot), 37)                     # a vida sobra: quem mata e o comandante
        self.assert_ruled_out('recebeu 21 de dano de um comandante')
        last = self.state()['last']
        self.assertTrue(last['commander_loss'])
        self.assertEqual(last['lethal_by'], 'commander')
        # O resumo da partida le o motivo: eliminado por dano de comandante, com o nome dele
        self.assertEqual(self.exits()[1]['cause'], 'commander')
        self.assertEqual(self.exits()[1]['commander'], commander.card.name)
        # O golpe que elimina e UMA entrada do desfazer do humano, como a vitoria por vida zerada
        self.assertEqual(consumers.undo_info(self.game.id)['seat'], 0)
        self.assertTrue(self.act(self.me, 'undo')['success'])
        self.assert_back_in_game()
        self.assertEqual(self.life(self.bot), 40)
        taken = (self.fresh_game().table_state.get('cmd_damage') or {}).get('1') or {}
        self.assertEqual(taken.get(str(commander.id)), 18)
        self.assertEqual(self.exits(), {})

    def test_bot_com_21_de_comandante_ou_10_de_veneno_postos_a_mao_sai_eliminado(self):
        commander = GameObject.objects.get(game=self.game, owner=self.me, is_commander=True)
        seats.change(self.game.id, lambda state: state.update(started=True))
        # Veneno marcado a mao no bot: no passo seguinte ele sai, sem conceder
        self.assertTrue(self.act(self.me, 'poison', {'target_seat': 1, 'delta': 10})['success'])
        self.assertEqual(turn.step(self.game.id), 'acted')
        self.assert_ruled_out('chegou a 10 marcadores de veneno')
        self.assertEqual(self.exits()[1]['cause'], 'poison')
        self.assertTrue(self.act(self.me, 'undo')['success'])          # volta o veneno, e a derrota com ele
        self.assert_back_in_game()
        self.assertEqual(GamePlayer.objects.get(id=self.bot.id).poison_counters, 0)
        # Dano de comandante posto a mao, sem mexer na vida
        self.act(self.me, 'commander_damage', {'target_seat': 1, 'commander_id': str(commander.id), 'delta': 21,
                                               'affect_life': False})
        self.assertEqual(turn.step(self.game.id), 'acted')
        self.assert_ruled_out('recebeu 21 de dano de um comandante')
        self.assertEqual(self.exits()[1], {'order': 1, 'cause': 'commander', 'commander': commander.card.name})
        self.assertTrue(self.act(self.me, 'undo')['success'])
        self.assert_back_in_game()

    def test_bot_que_compra_com_a_biblioteca_vazia_sai_eliminado(self):
        from game.views import EXIT_CAUSES
        GameObject.objects.filter(game=self.game, owner=self.bot, zone='library').delete()
        Game.objects.filter(id=self.game.id).update(active_player_seat=1, turn_number=4, current_phase='main1')
        seats.change(self.game.id, lambda state: state.update(started=True))
        self.assertEqual(turn.step(self.game.id), 'acted')
        self.assert_ruled_out('não tem mais cartas na biblioteca')
        self.assertEqual(self.exits()[1]['cause'], 'library')
        # A pagina de resumo tem rotulo para cada motivo que o registro pode trazer
        for cause in ('life', 'commander', 'poison', 'library'):
            self.assertIn(cause, EXIT_CAUSES)

    def test_desfazer_o_bloqueio_volta_o_ataque_pendente(self):
        self.bot_swings('Craw Wurm')
        self.run_bot()
        combat = self.state()['combat']
        self.act(self.me, 'bot_block', {'combat_id': combat['id'], 'blocks': {}})
        self.assertEqual(self.life(self.me), 34)
        undone = self.act(self.me, 'undo')
        self.assertTrue(undone['success'], undone)
        self.assertEqual(self.life(self.me), 40)
        self.assertEqual(self.state()['combat']['id'], combat['id'])

    def test_desfazer_o_bloqueio_vale_mesmo_depois_de_o_bot_seguir_jogando(self):
        # BOT-11: o bot termina o turno logo depois do combate; o "Desfazer" do resumo ainda volta o combate
        self.bot_swings('Craw Wurm')
        self.run_bot()
        combat = self.state()['combat']
        turn_before = self.fresh_game().turn_number
        self.act(self.me, 'bot_block', {'combat_id': combat['id'], 'blocks': {}})
        self.assertEqual(self.life(self.me), 34)
        self.run_bot()
        game = self.fresh_game()
        self.assertEqual(game.active_player_seat, self.me.seat_position)      # o bot ja passou o turno
        self.assertGreater(game.turn_number, turn_before)
        undone = self.act(self.me, 'undo')
        self.assertTrue(undone['success'], undone)
        self.assertEqual(self.life(self.me), 40)
        game = self.fresh_game()
        self.assertEqual((game.active_player_seat, game.turn_number), (self.bot.seat_position, turn_before))
        self.assertEqual(self.state()['combat']['id'], combat['id'])
        # O ataque volta a esperar o bloqueio, e a partida segue dali
        self.assertEqual(self.run_bot(), ['idle'])
        self.assertEqual(self.life(self.me), 40)
        self.assertTrue(self.act(self.me, 'bot_block', {'combat_id': combat['id'], 'blocks': {}})['success'])
        self.assertEqual(self.life(self.me), 34)

    def test_jogada_comum_do_humano_nao_se_desfaz_por_cima_das_do_bot(self):
        self.turn_of(self.me)
        self.assertTrue(self.act(self.me, 'change_life', {'target_seat': 0, 'delta': -1})['success'])
        self.assertTrue(self.act(self.me, 'next_turn')['success'])
        self.run_bot()
        self.assertEqual(self.fresh_game().active_player_seat, self.me.seat_position)
        refused = self.act(self.me, 'undo')
        self.assertFalse(refused['success'])
        self.assertIn('não foi sua', refused['error'])

    def test_humano_ataca_e_o_bot_bloqueia_conforme_o_nivel(self):
        self.clear(self.bot)
        self.clear(self.me)
        mine = self.put(self.me, 'Grizzly Bears', 'battlefield')
        wall = self.put(self.bot, 'Craw Wurm', 'battlefield')
        self.turn_of(self.me)
        result = self.act(self.me, 'bot_attack', {'attackers': [str(mine.id)], 'target_seat': 1})
        self.assertTrue(result['success'], result)
        last = self.state()['last']
        self.assertEqual(last['rows'][0]['blockers'][0]['name'], 'Craw Wurm')     # o Bom bloqueia: troca boa
        self.assertEqual(self.life(self.bot), 40)
        self.assertEqual([entry['id'] for entry in last['dead_human']], [str(mine.id)])
        self.assertEqual(self.zone(wall), 'battlefield')
        self.assertTrue(GameObject.objects.get(id=mine.id).is_tapped)
        self.assertEqual(self.fresh_game().current_phase, 'combat_attackers')

    def test_humano_ataca_sem_bloqueio_possivel(self):
        self.clear(self.bot)
        self.clear(self.me)
        drake = self.put(self.me, 'Wind Drake', 'battlefield')
        self.put(self.bot, 'Hill Giant', 'battlefield')
        self.turn_of(self.me)
        result = self.act(self.me, 'bot_attack', {'attackers': [str(drake.id)], 'target_seat': 1})
        self.assertTrue(result['success'], result)
        self.assertEqual(self.life(self.bot), 38)

    def test_humano_mata_o_bot_e_a_partida_acaba(self):
        self.clear(self.bot)
        self.clear(self.me)
        wurm = self.put(self.me, 'Craw Wurm', 'battlefield')
        GamePlayer.objects.filter(id=self.bot.id).update(life=5)
        self.turn_of(self.me)
        self.act(self.me, 'bot_attack', {'attackers': [str(wurm.id)], 'target_seat': 1})
        game = self.fresh_game()
        self.assertEqual(game.status, 'finished')
        self.assertEqual(game.winner_id, self.me.id)
        self.assertEqual(turn.step(self.game.id), 'over')

    def test_ataque_do_humano_fora_da_vez_ou_com_carta_do_bot(self):
        self.clear(self.bot)
        self.clear(self.me)
        mine = self.put(self.me, 'Grizzly Bears', 'battlefield')
        theirs = self.put(self.bot, 'Grizzly Bears', 'battlefield')
        self.turn_of(self.bot)
        seats.change(self.game.id, lambda state: state.update(paused=True))
        refused = self.act(self.me, 'bot_attack', {'attackers': [str(mine.id)], 'target_seat': 1})
        self.assertFalse(refused['success'])
        self.turn_of(self.me)
        refused = self.act(self.me, 'bot_attack', {'attackers': [str(theirs.id)], 'target_seat': 1})
        self.assertFalse(refused['success'])
        refused = self.act(self.me, 'bot_attack', {'attackers': [str(mine.id)], 'target_seat': 0})
        self.assertFalse(refused['success'])
        self.assertEqual(self.life(self.bot), 40)

    def test_previa_do_bloqueio_nao_mexe_em_nada(self):
        attacker, = self.bot_swings('Hill Giant')
        self.run_bot()
        mine = self.put(self.me, 'Hill Giant', 'battlefield')
        flyer_block = self.put(self.me, 'Grizzly Bears', 'battlefield')
        combat = self.state()['combat']
        actions_before = GameAction.objects.filter(game=self.game).count()
        result = self.act(self.me, 'bot_preview', {'combat_id': combat['id'], 'blocks': {str(attacker.id): [str(mine.id)]}})
        self.assertTrue(result['success'] and result['private'], result)
        preview = result['preview']
        self.assertEqual(preview['problem'], '')
        self.assertEqual((preview['player_damage'], preview['life_before'], preview['life_after']), (0, 40, 40))
        self.assertEqual({entry['id'] for entry in preview['dead']}, {str(attacker.id), str(mine.id)})
        self.assertEqual(preview['rows'][0]['blockers'][0]['id'], str(mine.id))
        self.assertIn('kw', preview['rows'][0])
        # sem bloqueio: 3 de dano, nao letal
        none = self.act(self.me, 'bot_preview', {'combat_id': combat['id'], 'blocks': {}})['preview']
        self.assertEqual((none['player_damage'], none['lethal']), (3, False))
        # nada mudou: mesma vida, mesmo ataque pendente, nenhuma linha no registro, nada para desfazer
        self.assertEqual(self.life(self.me), 40)
        self.assertEqual(self.state()['combat']['id'], combat['id'])
        self.assertEqual(GameAction.objects.filter(game=self.game).count(), actions_before)
        self.assertEqual(self.zone(attacker), 'battlefield')
        self.assertNotEqual((self.public()['undo'] or {}).get('action'), 'bot_preview')
        self.assertIsNotNone(flyer_block)

    def test_previa_de_bloqueio_ilegal_diz_o_motivo(self):
        attacker, = self.bot_swings('Wind Drake')
        self.run_bot()
        mine = self.put(self.me, 'Hill Giant', 'battlefield')
        combat = self.state()['combat']
        result = self.act(self.me, 'bot_preview', {'combat_id': combat['id'], 'blocks': {str(attacker.id): [str(mine.id)]}})
        self.assertTrue(result['success'])
        self.assertIn('voar', result['preview']['problem'])
        self.assertEqual(result['preview']['rows'], [])
        forced = self.act(self.me, 'bot_preview', {'combat_id': combat['id'], 'blocks': {str(attacker.id): [str(mine.id)]},
                                                   'force': True})
        self.assertEqual(forced['preview']['problem'], '')
        self.assertEqual(self.act(self.me, 'bot_preview', {'combat_id': 'c-velho', 'blocks': {}})['code'], 'gone')

    def test_previa_do_ataque_do_humano_nao_revela_o_bloqueio(self):
        self.clear(self.bot)
        self.clear(self.me)
        mine = self.put(self.me, 'Grizzly Bears', 'battlefield')
        self.put(self.bot, 'Craw Wurm', 'battlefield')
        self.turn_of(self.me)
        result = self.act(self.me, 'bot_preview', {'target_seat': 1, 'attackers': [str(mine.id)]})
        self.assertTrue(result['success'], result)
        preview = result['preview']
        self.assertEqual((preview['player_damage'], preview['life_after'], preview['lethal']), (2, 38, False))
        self.assertEqual(preview['rows'][0]['blockers'], [])
        self.assertEqual(self.life(self.bot), 40)
        self.assertFalse(GameObject.objects.get(id=mine.id).is_tapped)
        GamePlayer.objects.filter(id=self.bot.id).update(life=2)
        lethal = self.act(self.me, 'bot_preview', {'target_seat': 1, 'attackers': [str(mine.id)]})['preview']
        self.assertTrue(lethal['lethal'])

    def test_mover_de_uma_vez_as_criaturas_do_humano_que_morreram(self):
        attacker, = self.bot_swings('Craw Wurm')
        self.run_bot()
        mine = self.put(self.me, 'Grizzly Bears', 'battlefield')
        commander = GameObject.objects.get(game=self.game, owner=self.me, is_commander=True)
        GameObject.objects.filter(id=commander.id).update(zone='battlefield')
        combat = self.state()['combat']
        self.act(self.me, 'bot_block', {'combat_id': combat['id'], 'blocks': {str(attacker.id): [str(mine.id), str(commander.id)]}})
        dead = [entry['id'] for entry in self.state()['last']['dead_human']]
        self.assertEqual(set(dead), {str(mine.id), str(commander.id)})
        result = self.act(self.me, 'bot_bury', {'object_ids': dead})
        self.assertEqual(result.get('moved'), 2, result)
        self.assertEqual(self.zone(mine), 'graveyard')
        self.assertEqual(self.zone(commander), 'command')
        # uma entrada so no desfazer: volta tudo junto
        self.assertTrue(self.act(self.me, 'undo')['success'])
        self.assertEqual((self.zone(mine), self.zone(commander)), ('battlefield', 'battlefield'))
        # carta do bot nao entra
        self.assertFalse(self.act(self.me, 'bot_bury', {'object_ids': [str(attacker.id)]})['success'])

    def test_estado_traz_as_criaturas_como_o_servidor_as_ve(self):
        self.clear(self.bot)
        self.clear(self.me)
        drake = self.put(self.bot, 'Wind Drake', 'battlefield')
        mine = self.put(self.me, 'Giant Spider', 'battlefield', tapped=True)
        self.put(self.me, 'Forest', 'battlefield')
        self.turn_of(self.bot)
        seats.change(self.game.id, lambda state: state.update(paused=True))
        public = self.public()['bot']
        units = public['units']
        self.assertEqual(set(units), {str(drake.id), str(mine.id)})        # so criaturas
        self.assertEqual(units[str(drake.id)]['kw'], ['flying'])
        self.assertEqual(units[str(drake.id)]['keywords'], ['voar'])
        self.assertEqual((units[str(mine.id)]['power'], units[str(mine.id)]['toughness']), (2, 4))
        self.assertTrue(units[str(mine.id)]['tapped'])
        self.assertFalse(units[str(mine.id)]['can_block'])
        self.assertFalse(public['seats']['1']['thinking'])                 # pausado
        seats.change(self.game.id, lambda state: state.update(paused=False))
        self.assertTrue(self.public()['bot']['seats']['1']['thinking'])

    def test_ajuste_de_poder_do_atacante_do_humano(self):
        self.clear(self.bot)
        self.clear(self.me)
        mine = self.put(self.me, 'Grizzly Bears', 'battlefield')
        self.turn_of(self.me)
        self.act(self.me, 'bot_attack', {'attackers': [str(mine.id)], 'target_seat': 1, 'pt': {str(mine.id): [9, 9]}})
        self.assertEqual(self.life(self.bot), 31)


class OutOfTurnTests(BotTableBase):
    """Bom e Hard jogam fora da propria vez: resposta a ataque, truque de combate, fim do turno de quem joga antes."""
    levels = ('bom',)

    def card(self, gp, name, type_line, cost, text='', zone='hand', power=None, toughness=None):
        return GameObject.objects.create(game=self.game, owner=gp, controller=gp, zone=zone,
                                         card=make_card(name, type_line, cost, text, power, toughness))

    def human_turn(self, number=4):
        Game.objects.filter(id=self.game.id).update(active_player_seat=0, turn_number=number, current_phase='main1')
        seats.change(self.game.id, lambda state: state.update(started=True))

    def armed_bot(self, text='Destroy target creature.', name='Golpe'):
        self.clear(self.bot)
        self.clear(self.me)
        self.lands(self.bot, 1)
        return self.card(self.bot, name, 'Instant', '{G}', text)

    def test_responde_ao_ataque_removendo_o_atacante_antes_de_bloquear(self):
        spell = self.armed_bot()
        wurm = self.put(self.me, 'Craw Wurm', 'battlefield')
        self.human_turn()
        result = self.act(self.me, 'bot_attack', {'attackers': [str(wurm.id)], 'target_seat': 1})
        self.assertTrue(result['success'], result)
        self.assertEqual(self.zone(wurm), 'graveyard')
        self.assertEqual(self.zone(spell), 'graveyard')
        self.assertEqual(self.life(self.bot), 40)
        said = self.texts(data__bot=True)
        self.assertTrue(any(text.startswith('Em resposta ao ataque, %s conjurou Golpe por {G}: destruiu Craw Wurm' % self.bot.player.nickname)
                            for text in said), said)
        self.assertTrue(any('Nenhum atacante sobrou' in text for text in self.texts(action_type='damage')))
        # Desfazer o ataque devolve tudo: a criatura, a carta do bot e a mana dele
        self.assertTrue(self.act(self.me, 'undo')['success'])
        self.assertEqual(self.zone(wurm), 'battlefield')
        self.assertEqual(self.zone(spell), 'hand')

    def test_nao_gasta_a_remocao_num_ataque_que_nao_pesa(self):
        spell = self.armed_bot()
        self.put(self.bot, 'Craw Wurm', 'battlefield')          # o bloqueio resolve sozinho
        bears = self.put(self.me, 'Grizzly Bears', 'battlefield')
        self.human_turn()
        self.assertTrue(self.act(self.me, 'bot_attack', {'attackers': [str(bears.id)], 'target_seat': 1})['success'])
        self.assertEqual(self.zone(spell), 'hand')

    def test_truque_de_combate_vira_a_conta_depois_dos_bloqueios(self):
        self.clear(self.bot)
        self.clear(self.me)
        bears = self.put(self.bot, 'Grizzly Bears', 'battlefield')
        self.lands(self.bot, 1)
        growth = self.card(self.bot, 'Crescer', 'Instant', '{G}', 'Target creature gets +3/+3 until end of turn.')
        self.turn_of(self.bot)
        self.assertEqual(self.run_bot()[-1], 'wait')
        self.assertEqual(self.zone(growth), 'hand')              # guardou o truque para o combate
        giant = self.put(self.me, 'Hill Giant', 'battlefield')
        combat = self.state()['combat']
        done = self.act(self.me, 'bot_block', {'combat_id': combat['id'], 'blocks': {str(bears.id): [str(giant.id)]}})
        self.assertTrue(done['success'], done)
        self.assertEqual(self.zone(growth), 'graveyard')
        self.assertEqual(self.zone(bears), 'battlefield')
        last = self.state()['last']
        self.assertEqual([entry['id'] for entry in last['dead_human']], [str(giant.id)])
        self.assertEqual((last['rows'][0]['power'], last['rows'][0]['toughness']), (5, 5))
        said = self.texts(data__bot=True)
        self.assertTrue(any(text.startswith('No combate, %s conjurou Crescer por {G}: Grizzly Bears ganha +3/+3' % self.bot.player.nickname)
                            for text in said), said)

    def test_remocao_instantanea_no_fim_do_turno_de_quem_joga_antes(self):
        spell = self.armed_bot()
        wurm = self.put(self.me, 'Craw Wurm', 'battlefield')
        self.human_turn()
        passed = self.act(self.me, 'next_turn', {})
        self.assertTrue(passed['success'], passed)
        self.assertEqual(self.zone(wurm), 'graveyard')
        self.assertEqual(self.zone(spell), 'graveyard')
        game = self.fresh_game()
        self.assertEqual((game.active_player_seat, game.turn_number), (1, 5))
        said = self.texts(data__bot=True)
        self.assertTrue(any(text.startswith('No fim do turno de %s, %s conjurou Golpe' % (self.me.player.nickname, self.bot.player.nickname))
                            for text in said), said)

    def test_no_fim_do_turno_nao_gasta_em_alvo_pequeno_nem_sem_mana(self):
        spell = self.armed_bot()
        bears = self.put(self.me, 'Grizzly Bears', 'battlefield')     # nao vale a carta
        self.human_turn()
        self.assertTrue(self.act(self.me, 'next_turn', {})['success'])
        self.assertEqual((self.zone(bears), self.zone(spell)), ('battlefield', 'hand'))
        wurm = self.put(self.me, 'Craw Wurm', 'battlefield')
        GameObject.objects.filter(game=self.game, controller=self.bot, zone='battlefield').update(is_tapped=True)
        self.human_turn(number=6)
        self.assertTrue(self.act(self.me, 'next_turn', {})['success'])
        self.assertEqual((self.zone(wurm), self.zone(spell)), ('battlefield', 'hand'))

    def test_na_vez_dele_guarda_a_remocao_e_a_mana_dela_quando_nao_e_urgente(self):
        self.clear(self.bot)
        self.clear(self.me)
        self.lands(self.bot, 3)
        spell = self.card(self.bot, 'Golpe', 'Instant', '{G}', 'Destroy target creature.')
        bears = self.put(self.bot, 'Grizzly Bears', 'hand')
        giant = self.put(self.me, 'Hill Giant', 'battlefield', tapped=True)
        self.turn_of(self.bot)
        self.run_bot()
        self.assertEqual(self.zone(bears), 'battlefield')
        self.assertEqual(self.zone(spell), 'hand')                   # nao tinha atacante: guardou
        self.assertEqual(self.zone(giant), 'battlefield')
        open_lands = GameObject.objects.filter(game=self.game, controller=self.bot, zone='battlefield',
                                               card__name='Forest', is_tapped=False).count()
        self.assertEqual(open_lands, 1)                              # e deixou a mana dela aberta
        # O humano ataca com o gigante no turno dele: a resposta sai com a mana guardada
        GameObject.objects.filter(id=giant.id).update(is_tapped=False)
        result = self.act(self.me, 'bot_attack', {'attackers': [str(giant.id)], 'target_seat': 1})
        self.assertTrue(result['success'], result)
        self.assertEqual(self.zone(giant), 'graveyard')
        self.assertEqual(self.zone(spell), 'graveyard')


class OutOfTurnMedioTests(OutOfTurnTests):
    """O Medio tambem joga na vez dos outros (pedido da mesa); so nao anula."""
    levels = ('medio',)


class FlashTests(OutOfTurnTests):
    """Criatura com lampejo, magica modal e protecao, na vez dos outros."""
    levels = ('medio',)

    def flash(self, power='3', toughness='3', text='Flash', name='Emboscada'):
        self.clear(self.bot)
        self.clear(self.me)
        self.lands(self.bot, 2)
        return self.card(self.bot, name, 'Creature \u2014 Beast', '{1}{G}', text, power=power, toughness=toughness)

    def test_lampejo_espera_na_vez_dele_e_entra_no_fim_do_turno_do_oponente(self):
        beast = self.flash()
        self.turn_of(self.bot)
        self.run_bot()
        self.assertEqual(self.zone(beast), 'hand')
        self.human_turn(number=6)
        self.assertTrue(self.act(self.me, 'next_turn', {})['success'])
        self.assertEqual(self.zone(beast), 'battlefield')
        self.assertTrue(any(text.startswith('No fim do turno de %s, ' % self.me.player.nickname) and 'Emboscada' in text
                            for text in self.texts(data__bot=True)), self.texts(data__bot=True))
        self.assertTrue(self.act(self.me, 'undo')['success'])
        self.assertEqual(self.zone(beast), 'hand')

    def test_lampejo_entra_para_bloquear(self):
        beast = self.flash('7', '7')
        wurm = self.put(self.me, 'Craw Wurm', 'battlefield')
        self.human_turn()
        done = self.act(self.me, 'bot_attack', {'attackers': [str(wurm.id)], 'target_seat': 1})
        self.assertTrue(done['success'], done)
        self.assertEqual(self.zone(beast), 'battlefield')
        self.assertEqual((self.life(self.bot), [item['id'] for item in self.state()['last']['dead_human']]), (40, [str(wurm.id)]))

    def test_modal_no_fim_do_turno(self):
        self.clear(self.bot)
        self.clear(self.me)
        self.lands(self.bot, 2)
        self.put(self.me, 'Craw Wurm', 'battlefield')
        spell = self.card(self.bot, 'Feitico duplo', 'Instant', '{1}{G}',
                          'Choose one \u2014\n\u2022 Destroy target creature.\n\u2022 You gain 2 life.')
        self.human_turn()
        self.assertTrue(self.act(self.me, 'next_turn', {})['success'])
        self.assertEqual(self.zone(spell), 'graveyard')

    def test_compra_espera_o_fim_do_turno_do_oponente(self):
        self.clear(self.bot)
        self.clear(self.me)
        self.lands(self.bot, 5)
        spell = self.card(self.bot, 'Estudo', 'Instant', '{1}{G}', 'Draw two cards.')
        bears = self.put(self.bot, 'Grizzly Bears', 'hand')
        self.turn_of(self.bot)
        self.run_bot()
        self.assertEqual((self.zone(bears), self.zone(spell)), ('battlefield', 'hand'))      # joga o resto e guarda a mana dela
        self.assertTrue(self.act(self.me, 'next_turn', {})['success'])
        self.assertEqual(self.zone(spell), 'graveyard')

    def test_x_no_fim_do_turno(self):
        self.clear(self.bot)
        self.clear(self.me)
        self.lands(self.bot, 5)
        spell = self.card(self.bot, 'Exercito', 'Instant', '{X}{G}', 'Create X 1/1 green Elf Warrior creature tokens.')
        self.turn_of(self.bot)
        self.run_bot()
        self.assertEqual(self.zone(spell), 'hand')
        self.assertTrue(self.act(self.me, 'next_turn', {})['success'])
        self.assertEqual(self.zone(spell), 'graveyard')
        self.assertEqual(sum(obj.quantity if hasattr(obj, 'quantity') else 1 for obj in GameObject.objects.filter(
            game=self.game, controller=self.bot, is_token=True, zone='battlefield')), 4)

    def test_salva_a_criatura_com_protecao(self):
        self.clear(self.bot)
        self.clear(self.me)
        self.lands(self.bot, 1)
        wurm = self.put(self.bot, 'Craw Wurm', 'battlefield')
        shield = self.card(self.bot, 'Escudo', 'Instant', '{G}', 'Target creature you control gains hexproof and indestructible until end of turn.')
        self.human_turn()
        from . import instant
        self.assertEqual(instant.save_perm(self.game.id, 1, wurm.id, 'destroy'), 'Escudo')
        self.assertEqual((self.zone(shield), self.zone(wurm)), ('graveyard', 'battlefield'))
        self.assertEqual(instant.save_perm(self.game.id, 1, wurm.id, 'destroy'), '')      # sem outra na mao


class BotControlTests(BotTableBase):
    def test_pausar_para_o_bot_e_continuar_solta(self):
        self.clear(self.bot)
        self.turn_of(self.bot)
        self.assertTrue(self.act(self.me, 'bot_control', {'op': 'pause'})['success'])
        self.assertEqual(turn.step(self.game.id), 'idle')
        self.assertTrue(self.public()['bot']['paused'])
        self.assertTrue(self.act(self.me, 'bot_control', {'op': 'resume'})['success'])
        self.assertEqual(turn.step(self.game.id), 'acted')

    def test_forcar_o_bot_a_passar_larga_ate_ataque_pendente(self):
        self.clear(self.bot)
        self.clear(self.me)
        self.put(self.bot, 'Craw Wurm', 'battlefield')
        self.turn_of(self.bot)
        self.assertEqual(self.run_bot()[-1], 'wait')
        result = self.act(self.me, 'bot_control', {'op': 'pass'})
        self.assertTrue(result['success'], result)
        game = self.fresh_game()
        self.assertEqual(game.active_player_seat, 0)
        self.assertIsNone(self.state().get('combat'))
        self.assertEqual(self.life(self.me), 40)
        self.assertTrue(any('forçou' in text for text in self.texts(data__bot=True)))

    def test_forcar_passar_fora_da_vez_do_bot_e_recusado(self):
        self.turn_of(self.me)
        self.assertFalse(self.act(self.me, 'bot_control', {'op': 'pass'})['success'])

    def test_ritmo(self):
        self.assertTrue(self.act(self.me, 'bot_control', {'op': 'speed', 'speed': 'fast'})['success'])
        self.assertEqual(self.public()['bot']['speed'], 'fast')
        self.assertFalse(self.act(self.me, 'bot_control', {'op': 'speed', 'speed': 'warp'})['success'])

    def test_pausa_nao_volta_com_o_desfazer(self):
        self.turn_of(self.me)
        self.act(self.me, 'change_life', {'target_seat': 0, 'delta': -1})
        self.act(self.me, 'bot_control', {'op': 'pause'})
        self.assertTrue(self.act(self.me, 'undo')['success'])
        self.assertEqual(self.life(self.me), 40)
        self.assertTrue(self.state()['paused'])

    def test_acoes_internas_do_bot_nao_sao_do_humano(self):
        self.assertFalse(self.act(self.me, 'bot_say', {'text': 'oi'})['success'])
        self.assertFalse(self.act(self.me, 'bot_tap', {'object_ids': [], 'tapped': True})['success'])
        self.assertNotIn('bot_say', consumers.GAME_ACTIONS)
        self.assertNotIn('bot_tap', consumers.GAME_ACTIONS)

    def test_erro_numa_decisao_vira_passou_o_turno(self):
        self.clear(self.bot)
        self.lands(self.bot, 2)
        self.put(self.bot, 'Grizzly Bears', 'hand')
        self.turn_of(self.bot)
        with mock.patch.object(brains.Medio, 'pick_play', side_effect=RuntimeError('quebrou')):
            with self.assertLogs('engine.bot', level='ERROR'):
                statuses = self.run_bot()
        self.assertEqual(statuses[-1], 'idle')
        self.assertEqual(self.fresh_game().active_player_seat, 0)
        self.assertTrue(any('passou o turno' in text for text in self.texts(data__problem=True)))

    def test_reinicio_no_meio_do_turno_retoma_de_onde_parou(self):
        self.clear(self.bot)
        self.lands(self.bot, 2)
        bears = self.put(self.bot, 'Grizzly Bears', 'hand')
        self.turn_of(self.bot)
        self.assertEqual(turn.step(self.game.id), 'acted')           # comprou
        saved = self.state()['seats']['1']
        self.assertEqual((saved['turn'], saved['stage']), (3, 'main1'))
        # "reinicio": tudo o que estava na memoria do processo some
        for store in (consumers._undo, consumers._recent_cids, seats._bot_gp, runner._tasks, runner._no_bots):
            store.clear()
        draws = GameAction.objects.filter(game=self.game, action_type='draw').count()
        self.run_bot()
        self.assertEqual(self.zone(bears), 'battlefield')
        # nao comprou de novo ao retomar
        self.assertEqual(GameAction.objects.filter(game=self.game, action_type='draw').count(), draws)
        self.assertEqual(draws, 1)
        self.assertEqual(self.fresh_game().active_player_seat, 0)

    def test_bots_param_quando_o_humano_sai(self):
        self.turn_of(self.bot)
        GamePlayer.objects.filter(id=self.me.id).update(is_alive=False)
        self.assertEqual(turn.step(self.game.id), 'idle')
        self.assertTrue(self.public()['bot']['stopped'])

    def test_bot_com_21_de_dano_de_comandante_sai_da_partida(self):
        commander = GameObject.objects.get(game=self.game, owner=self.me, is_commander=True)
        self.turn_of(self.me)
        self.act(self.me, 'commander_damage', {'target_seat': 1, 'commander_id': str(commander.id), 'delta': 21})
        self.assertEqual(turn.step(self.game.id), 'acted')
        self.assertFalse(GamePlayer.objects.get(id=self.bot.id).is_alive)
        self.assertEqual(self.fresh_game().status, 'finished')

    def test_humano_mexe_nas_cartas_do_bot_e_o_contrario_nao_vale_entre_humanos(self):
        theirs = self.put(self.bot, 'Grizzly Bears', 'battlefield')
        moved = self.act(self.me, 'move_card', {'object_id': str(theirs.id), 'zone': 'graveyard'})
        self.assertTrue(moved['success'], moved)
        self.assertEqual(self.zone(theirs), 'graveyard')
        from realtime.tests import make_game
        game, players = make_game()
        other = GameObject.objects.filter(game=game, owner=players[1], zone='hand').first()
        made = consumers.GameConsumer()
        made.game_id, made.player_id, made.seat = str(game.id), str(players[0].player_id), 0
        run = consumers.GameConsumer.__dict__['execute_game_action'].func
        refused = run(made, 'move_card', {'object_id': str(other.id), 'zone': 'graveyard'}, None)
        self.assertFalse(refused['success'])


class SimulationTests(TransactionTestCase):
    def setUp(self):
        for store in (consumers._undo, consumers._recent_cids, consumers._autopay_keys, seats._bot_gp):
            store.clear()
        owner = PlayerProfile.objects.create(nickname='Dono-%s' % uuid.uuid4().hex[:6])
        self.decks = [
            make_deck(owner, 'Verde A', spells=('Grizzly Bears', 'Hill Giant', 'Craw Wurm', 'Giant Spider'), copies=5),
            make_deck(owner, 'Verde B', spells=('Wind Drake', 'Hill Giant', 'Elvish Visionary', 'Murder',
                                                'Rampant Growth'), copies=4),
        ]

    def test_partida_de_bots_termina_sem_estado_invalido(self):
        for levels in (('noob', 'hard'), ('medio', 'bom')):
            result = sim.play_game(list(levels), self.decks, max_turns=40, seed=11)
            self.assertEqual(result['error'], '', result)
            self.assertEqual(result['problems'], [], result)
            self.assertIn(result['ended'], ('vitoria', 'limite de turnos'))
            self.assertGreater(result['casts'], 0)
        self.assertFalse(Game.objects.exists())           # a simulacao apaga as partidas dela
        self.assertFalse(Lobby.objects.exists())

    def test_quatro_bots(self):
        result = sim.play_game(['noob', 'medio', 'bom', 'hard'], self.decks + self.decks, max_turns=24, seed=5)
        self.assertEqual(result['error'], '', result)
        self.assertEqual(result['problems'], [], result)

    def test_conferencia_acusa_carta_que_some_e_pagamento_a_mais(self):
        game = setup.create_solo_game(None, None, [{'level': 'medio', 'deck': self.decks[0]},
                                                   {'level': 'medio', 'deck': self.decks[1]}], rng=random.Random(1))
        checker = sim.Checker(game)
        checker.check('inicio')
        self.assertEqual(checker.problems, [])
        GameObject.objects.filter(game=game, zone='library').first().delete()
        gp = game.players.first()
        GameAction.objects.create(game=game, action_type='cast_spell', player=gp, turn_number=1, phase='main1',
                                  display_text='pagou', data={'autopay': True, 'cost': '{1}{G}', 'card': 'Urso',
                                                              'sources': ['Forest', 'Forest', 'Forest']})
        checker.check('depois')
        self.assertEqual(len(checker.problems), 2, checker.problems)
        self.assertEqual(sim.mana_value('{2}{W}{W}'), 4)
        self.assertEqual(sim.mana_value('{X}{R}'), 1)


class LiveRunnerTests(BotTableBase):
    """O bot ao vivo: conexao de verdade na mesa (WebSocket), a tarefa do bot e o estado que chega."""
    levels = ('medio',)

    def setUp(self):
        super().setUp()
        from django.contrib.sessions.backends.db import SessionStore
        for store in (consumers._game_tickers, consumers._game_seen_at, consumers._presence_sent):
            store.clear()
        session = SessionStore()
        session['table_access'] = True
        session['player_id'] = str(self.human.id)
        session.create()
        self.cookie = session.session_key
        self.comms = []
        patcher = mock.patch.dict('os.environ', {'BOT_DELAY': '0.01'})
        patcher.start()
        self.addCleanup(patcher.stop)

    def socket(self):
        from channels.testing import WebsocketCommunicator
        from realtime.tests import application
        comm = WebsocketCommunicator(application, '/ws/game/%s/' % self.game.id, headers=[
            (b'host', b'testserver'), (b'cookie', b'sessionid=' + self.cookie.encode())])
        self.comms.append(comm)
        return comm

    def run_async(self, body):
        import asyncio
        from asgiref.sync import async_to_sync

        async def wrapped():
            try:
                await body()
            finally:
                for comm in self.comms:
                    try:
                        await comm.disconnect()
                    except BaseException:
                        pass
                for task in list(consumers._game_tickers.values()) + list(runner._tasks.values()):
                    task.cancel()
                await asyncio.sleep(0)
        async_to_sync(wrapped)()

    async def state_where(self, comm, check, limit=120):
        import json
        for _ in range(limit):
            message = json.loads(await comm.receive_from(timeout=5))
            if message.get('type') == 'game_state' and check(message['state']):
                return message['state']
        raise AssertionError('o estado esperado nao chegou')

    def test_ao_conectar_na_vez_do_bot_ele_joga_e_devolve_a_vez(self):
        self.clear(self.bot)
        self.lands(self.bot, 2)
        bears = self.put(self.bot, 'Grizzly Bears', 'hand')
        self.turn_of(self.bot)

        async def body():
            comm = self.socket()
            connected, _ = await comm.connect()
            self.assertTrue(connected)
            state = await self.state_where(comm, lambda s: s['active_player_seat'] == 0)
            self.assertEqual(state['turn_number'], 4)
            self.assertTrue(any('conjurou Grizzly Bears' in item['text'] for item in state['bot']['feed']))
        self.run_async(body)
        self.assertEqual(self.zone(bears), 'battlefield')

    def test_passar_o_turno_acorda_o_bot_e_o_ataque_chega_para_bloquear(self):
        self.clear(self.bot)
        self.clear(self.me)
        self.put(self.bot, 'Craw Wurm', 'battlefield')
        self.turn_of(self.me)

        async def body():
            comm = self.socket()
            await comm.connect()
            await self.state_where(comm, lambda s: True)
            await comm.send_json_to({'action': 'next_turn', 'data': {}, 'cid': 'passa-01'})
            state = await self.state_where(comm, lambda s: (s.get('bot') or {}).get('combat'))
            combat = state['bot']['combat']
            self.assertEqual(combat['attackers'][0]['name'], 'Craw Wurm')
            self.assertEqual(state['bot']['seats']['1']['stage'], 'blocks')
            await comm.send_json_to({'action': 'bot_block', 'data': {'combat_id': combat['id'], 'blocks': {}},
                                     'cid': 'bloq-01'})
            state = await self.state_where(comm, lambda s: s['active_player_seat'] == 0 and s['turn_number'] >= 5)
            self.assertEqual(state['bot']['last']['player_damage'], 6)
            self.assertIsNone(state['bot']['combat'])
        self.run_async(body)
        self.assertEqual(self.life(self.me), 34)

    def test_pausado_o_bot_nao_anda_e_solto_ele_segue(self):
        self.clear(self.bot)
        self.turn_of(self.bot)
        seats.change(self.game.id, lambda state: state.update(paused=True))

        async def body():
            import asyncio
            comm = self.socket()
            await comm.connect()
            await self.state_where(comm, lambda s: True)
            await asyncio.sleep(0.3)
            await comm.send_json_to({'action': 'bot_control', 'data': {'op': 'resume'}, 'cid': 'solta-01'})
            await self.state_where(comm, lambda s: s['active_player_seat'] == 0)
        self.run_async(body)
        # enquanto esteve pausado nada foi feito: a unica compra do turno veio depois de soltar
        self.assertEqual(GameAction.objects.filter(game=self.game, action_type='draw').count(), 1)

    def test_passo_a_passo_solta_uma_jogada_e_o_servidor_para_o_bot(self):
        # bot-tela: quem para e o servidor, entao a demora da rede nao deixa escapar a jogada seguinte
        self.clear(self.bot)
        self.lands(self.bot, 4)
        self.put(self.bot, 'Forest', 'hand')
        self.put(self.bot, 'Grizzly Bears', 'hand')
        self.turn_of(self.bot)
        seats.change(self.game.id, lambda state: state.update(paused=True))

        def plays(state):
            return [item for item in state['bot']['feed'] if not item['control']]

        async def body():
            import asyncio
            comm = self.socket()
            await comm.connect()
            before = len(plays(await self.state_where(comm, lambda s: True)))
            for number in (1, 2):
                await comm.send_json_to({'action': 'bot_control', 'data': {'op': 'resume', 'one': 'play', 'quiet': True},
                                         'cid': 'passo-0%d' % number})
                state = await self.state_where(comm, lambda s: s['bot']['paused'] and len(plays(s)) >= before + number)
                self.assertEqual(len(plays(state)), before + number)
                await asyncio.sleep(0.3)      # ninguem mandou parar: o bot ficou parado sozinho
            await comm.send_json_to({'action': 'bot_control', 'data': {'op': 'resume', 'one': 'turn', 'quiet': True},
                                     'cid': 'turno-01'})
            state = await self.state_where(comm, lambda s: s['active_player_seat'] == 0)
            self.assertNotIn('one', state['bot'])
        self.run_async(body)
        self.assertNotIn('one', self.state())
        self.assertFalse(self.state()['paused'])      # na minha vez os bots ficam soltos (podem responder)

    def test_tempo_de_leitura_pesa_o_que_mexe_comigo(self):
        land = ('play_land', {}, 'Bot jogou o terreno Forest')
        spell = ('cast_spell', {}, 'Bot conjurou Grizzly Bears')
        aimed = ('cast_spell', {'marks': [{'id': 'x'}]}, 'Bot conjurou Murder: destruiu Grizzly Bears (de Ana)')
        drain = ('manual', {}, 'Bot: gatilho de Impact Tremors: causou 1 de dano a Ana')
        weights = [runner.weight([line], ['Ana']) for line in (land, spell, aimed, drain)]
        self.assertEqual(weights, [runner.PLAIN, runner.SPELL, runner.TARGET, runner.TARGET])


class SimCommandTests(TransactionTestCase):
    def setUp(self):
        for store in (consumers._undo, consumers._recent_cids, consumers._autopay_keys, seats._bot_gp):
            store.clear()
        owner = PlayerProfile.objects.create(nickname='Dono-%s' % uuid.uuid4().hex[:6])
        make_deck(owner, 'Verde A', spells=('Grizzly Bears', 'Hill Giant', 'Craw Wurm'), copies=6)
        make_deck(owner, 'Verde B', spells=('Wind Drake', 'Hill Giant', 'Giant Spider'), copies=6)
        make_deck(owner, 'zz de teste', spells=('Grizzly Bears',), copies=6)

    def test_comando_roda_um_confronto_e_grava_uma_linha_por_partida(self):
        import io
        import json
        import os
        import tempfile
        from django.core.management import call_command
        handle, path = tempfile.mkstemp(suffix='.jsonl')
        os.close(handle)
        try:
            out = io.StringIO()
            call_command('bot_sim', levels='hard,noob', games=2, max_turns=14, seed=3, out=path, stdout=out)
            rows = [json.loads(line) for line in open(path, encoding='utf-8') if line.strip()]
        finally:
            os.remove(path)
        self.assertEqual(len(rows), 2)
        self.assertTrue(all(row['levels'] == ['hard', 'noob'] and not row['problems'] and not row['error'] for row in rows), rows)
        self.assertIn('2 partidas', out.getvalue())
        self.assertNotIn('zz de teste', out.getvalue())       # decks de teste ficam fora do sorteio

    def test_planos(self):
        from game.management.commands.bot_sim import plan_massa, plan_ordem, real_decks
        decks = real_decks()
        self.assertEqual(sorted(deck.name for deck in decks), ['Verde A', 'Verde B'])
        massa = plan_massa(decks, 40)
        self.assertEqual(len(massa), 40)
        self.assertEqual({len(levels) for levels, _ in massa}, {2, 4})
        self.assertEqual({level for levels, _ in massa for level in levels}, set(LEVELS))
        ordem = plan_ordem(decks, 1)
        # 6 pares de niveis x (2 espelhos x 2 assentos + 1 par misto x 4) = 6 x 8
        self.assertEqual(len(ordem), 48)
        first = sum(1 for levels, _ in ordem if levels[0] == 'hard' and levels[1] == 'noob')
        second = sum(1 for levels, _ in ordem if levels[0] == 'noob' and levels[1] == 'hard')
        self.assertEqual(first, second)
        # de duas em duas: mesmos decks nos mesmos assentos, niveis trocados (o mesmo sorteio para os dois)
        for index in range(0, len(ordem), 2):
            (levels_a, decks_a), (levels_b, decks_b) = ordem[index], ordem[index + 1]
            self.assertEqual(levels_a, list(reversed(levels_b)))
            self.assertEqual([deck.id for deck in decks_a], [deck.id for deck in decks_b])
        so_um = plan_ordem(decks, 1, {('bom', 'hard')})
        self.assertEqual(len(so_um), 8)
        self.assertEqual({tuple(sorted(levels)) for levels, _ in so_um}, {('bom', 'hard')})
