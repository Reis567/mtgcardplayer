"""AUTOPAY: testes da leitura de custo, do reconhecimento de fontes e do calculo do pagamento.

Sem banco: os textos das cartas estao aqui como vem do Scryfall. Os numeros entre colchetes
nos nomes das classes e dos testes sao os dos testes pedidos na especificacao (secao 13).
A execucao na mesa (dano, reserva, duplo clique, desfazer...) esta em realtime/tests_autopay.py.
"""
import itertools
import random
import time

from django.test import SimpleTestCase

from engine import assist
from engine.assist import costs as C
from engine.assist.plan import (
    CostRule, TableSource, alt_cost_lines, build_preview, clean_request, read_cost_rules, rule_applies,
    unread_cost_lines,
)
from engine.assist.solver import Choice, Source, solve
from engine.assist.sources import Option, effect_on_mana, flexibility, read_card, spell_allows

BASIC = {
    'Plains': ('Basic Land \u2014 Plains', '({T}: Add {W}.)'),
    'Island': ('Basic Land \u2014 Island', '({T}: Add {U}.)'),
    'Swamp': ('Basic Land \u2014 Swamp', '({T}: Add {B}.)'),
    'Mountain': ('Basic Land \u2014 Mountain', '({T}: Add {R}.)'),
    'Forest': ('Basic Land \u2014 Forest', '({T}: Add {G}.)'),
    'Wastes': ('Basic Land', '{T}: Add {C}.'),
}
CARDS = {
    **BASIC,
    'Sol Ring': ('Artifact', '{T}: Add {C}{C}.'),
    'Arcane Signet': ('Artifact', "{T}: Add one mana of any color in your commander's color identity."),
    'Command Tower': ('Land', "{T}: Add one mana of any color in your commander's color identity."),
    'Ancient Tomb': ('Land', '{T}: Add {C}{C}. This land deals 2 damage to you.'),
    'City of Brass': ('Land', 'Whenever this land becomes tapped, it deals 1 damage to you.\n'
                              '{T}: Add one mana of any color.'),
    'Mana Confluence': ('Land', '{T}, Pay 1 life: Add one mana of any color.'),
    'Temple of the False God': ('Land', '{T}: Add {C}{C}. Activate only if you control five or more lands.'),
    'Mana Vault': ('Artifact', "This artifact doesn't untap during your untap step.\n"
                               'At the beginning of your upkeep, you may pay {4}. If you do, untap this artifact.\n'
                               'At the beginning of your draw step, if this artifact is tapped, it deals 1 damage to you.\n'
                               '{T}: Add {C}{C}{C}.'),
    'Mana Crypt': ('Artifact', 'At the beginning of your upkeep, flip a coin. If you lose the flip, this artifact '
                               'deals 3 damage to you.\n{T}: Add {C}{C}.'),
    'Evolving Wilds': ('Land', '{T}, Sacrifice this land: Search your library for a basic land card, put it onto '
                               'the battlefield tapped, then shuffle.'),
    'Polluted Delta': ('Land', '{T}, Pay 1 life, Sacrifice this land: Search your library for an Island or Swamp '
                               'card, put it onto the battlefield, then shuffle.'),
    'Underground River': ('Land', '{T}: Add {C}.\n{T}: Add {U} or {B}. This land deals 1 damage to you.'),
    'Talisman of Dominance': ('Artifact', '{T}: Add {C}.\n{T}: Add {U} or {B}. This artifact deals 1 damage to you.'),
    'Dimir Signet': ('Artifact', '{1}, {T}: Add {U}{B}.'),
    'Lotus Petal': ('Artifact', '{T}, Sacrifice this artifact: Add one mana of any color.'),
    'Watery Grave': ('Land \u2014 Island Swamp', '({T}: Add {U} or {B}.)\nAs this land enters, you may pay 2 life. '
                                                 "If you don't, it enters tapped."),
    'Llanowar Elves': ('Creature \u2014 Elf Druid', '{T}: Add {G}.'),
    'Birds of Paradise': ('Creature \u2014 Bird', 'Flying\n{T}: Add one mana of any color.'),
    "Mishra's Workshop": ('Land', '{T}: Add {C}{C}{C}. Spend this mana only to cast artifact spells.'),
    'Eldrazi Temple': ('Land', '{T}: Add {C}.\n{T}: Add {C}{C}. Spend this mana only to cast colorless Eldrazi '
                               'spells or activate abilities of colorless Eldrazi.'),
    'Cavern of Souls': ('Land', 'As this land enters, choose a creature type.\n{T}: Add {C}.\n{T}: Add one mana of '
                                'any color. Spend this mana only to cast a creature spell of the chosen type, and '
                                "that spell can't be countered."),
    'Pillar of the Paruns': ('Land', '{T}: Add one mana of any color. Spend this mana only to cast a multicolored spell.'),
    'Gilded Lotus': ('Artifact', '{T}: Add three mana of any one color.'),
    'Gruul Turf': ('Land', 'This land enters tapped.\nWhen this land enters, return a land you control to its '
                           "owner's hand.\n{T}: Add {R}{G}."),
    'Exotic Orchard': ('Land', '{T}: Add one mana of any color that a land an opponent controls could produce.'),
    'Gemstone Caverns': ('Legendary Land', '{T}: Add {C}. If Gemstone Caverns has a luck counter on it, instead '
                                           'add one mana of any color.'),
    'Forbidden Orchard': ('Land', '{T}: Add one mana of any color.\nWhenever you tap this land for mana, target '
                                  'opponent creates a 1/1 colorless Spirit creature token.'),
    'Chromatic Lantern': ('Artifact', 'Lands you control have "{T}: Add one mana of any color."\n'
                                      '{T}: Add one mana of any color.'),
    'Urborg, Tomb of Yawgmoth': ('Legendary Land', 'Each land is a Swamp in addition to its other land types.'),
    'Blood Moon': ('Enchantment', 'Nonbasic lands are Mountains.'),
    'Gyre Sage': ('Creature \u2014 Elf Druid', '{T}: Add {G} for each +1/+1 counter on this creature.'),
    'Reliquary Tower': ('Land', 'You have no maximum hand size.\n{T}: Add {C}.'),
    'Bloom Tender': ('Creature \u2014 Elf Druid', '{T}: For each color among permanents you control, add one mana '
                                                  'of that color.'),
    'Mystic Gate': ('Land', '{T}: Add {C}.\n{W/U}, {T}: Add {W}{W}, {W}{U}, or {U}{U}.'),
    'Nykthos, Shrine to Nyx': ('Legendary Land', '{T}: Add {C}.\n{2}, {T}: Choose a color. Add an amount of mana of '
                                                 'that color equal to your devotion to that color.'),
    'Path of Ancestry': ('Land', "This land enters tapped.\n{T}: Add one mana of any color in your commander's "
                                 'color identity. When that mana is spent to cast a creature spell that shares a '
                                 'creature type with your commander, scry 1. (Look at the top card of your '
                                 'library. You may put that card on the bottom.)'),
    'Tropical Island': ('Land \u2014 Forest Island', '({T}: Add {G} or {U}.)'),
    'Badlands': ('Land \u2014 Swamp Mountain', '({T}: Add {B} or {R}.)'),
    'Rakdos Carnarium': ('Land', 'This land enters tapped.\nWhen this land enters, return a land you control to '
                                 "its owner's hand.\n{T}: Add {B}{R}."),
    'Joraga Treespeaker': ('Creature \u2014 Elf Druid',
                           'Level up {1}{G} ({1}{G}: Put a level counter on this. Level up only as a sorcery.)\n'
                           'LEVEL 1-4\n1/2\n{T}: Add {G}{G}.\nLEVEL 5+\n1/4\n'
                           'Elves you control have "{T}: Add {G}{G}."'),
}
IDENTITY = ('U', 'R')


def read(name, **ctx):
    type_line, text = CARDS[name]
    ctx.setdefault('identity', IDENTITY)
    return read_card(name, type_line, text, ctx)


def manas(name, **ctx):
    """As opcoes de mana de uma carta, como conjunto de textos ('CC', 'U'...)."""
    return {''.join(option.mana) for option in read(name, **ctx).options}


def source(name, number=1, tapped=False, auto=True, warn='', **ctx):
    type_line, _ = CARDS[name]
    found = read(name, **ctx)
    kind = 'land' if 'Land' in type_line else ('creature' if 'Creature' in type_line else 'artifact')
    return TableSource(id='%s#%d' % (name, number), name=name, options=found.options, kind=kind,
                       tapped=tapped, notes=found.notes, auto=auto, warn=warn)


def spell(mana_cost, type_line='Sorcery', name='Magica', colors=None, tax=0, layout='normal', **back):
    faces = C.spell_faces(name, mana_cost, type_line, layout, back.get('back_name', ''),
                          back.get('back_mana_cost', ''), back.get('back_type_line', ''))
    if colors is None:
        colors = [list(face.cost.colors) for face in faces]
    return {'object_id': 'obj', 'name': name, 'faces': faces, 'colors': colors,
            'notes': [[] for _ in faces], 'tax': tax}


def preview(mana_cost, names, pool=None, request=None, rules=(), life=40, identity=None, **spell_args):
    seen = {}
    sources = []
    for item in names:
        if isinstance(item, TableSource):
            sources.append(item)
            continue
        seen[item] = seen.get(item, 0) + 1
        sources.append(source(item, seen[item]))
    return build_preview(spell(mana_cost, **spell_args), request or {}, pool or {}, sources, rules=rules, life=life,
                         identity=identity)


def tapped_names(result, plan=None):
    return sorted(tap['name'] for tap in (plan or result['plan'])['taps'])


def produced(result, plan=None):
    return sorted(''.join(tap['mana']) for tap in (plan or result['plan'])['taps'])


class CostTests(SimpleTestCase):
    """Custo lido simbolo por simbolo, nunca pelo valor de mana convertido."""

    def test_simbolos(self):
        cost = C.parse_cost('{2}{U}{U}')
        self.assertEqual([s.kind for s in cost.symbols], [C.GENERIC, C.COLOR, C.COLOR])
        self.assertEqual(cost.generic, 2)
        self.assertEqual(C.parse_cost('{C}').symbols[0].kind, C.COLORLESS)
        self.assertEqual(C.parse_cost('{W/U}').symbols[0].colors, ('W', 'U'))
        self.assertEqual(C.parse_cost('{2/W}').symbols[0].kind, C.MONO_HYBRID)
        self.assertEqual(C.parse_cost('{G/P}').symbols[0].kind, C.PHYREXIAN)
        self.assertEqual(C.parse_cost('{G/U/P}').symbols[0].kind, C.HYBRID_PHYREXIAN)
        self.assertEqual(C.parse_cost('{X}{X}{R}').x_count, 2)

    def test_zero_nao_e_sem_custo(self):
        self.assertFalse(C.parse_cost('{0}').is_empty)
        self.assertTrue(C.parse_cost('').is_empty)

    def test_simbolo_desconhecido_vira_manual(self):
        for text in ('{S}', '{Y}', '{HW}', '{1}{S}{S}', '{2} ou algo'):
            self.assertTrue(C.parse_cost(text).unsupported, text)
        result = preview('{S}{S}', ['Island', 'Island'])
        self.assertEqual(result['manual']['code'], 'symbol')
        self.assertIsNone(result['plan'])

    def test_carta_sem_custo_e_terreno_viram_manual(self):
        self.assertEqual(preview('', ['Island'])['manual']['code'], 'no_cost')
        self.assertEqual(preview('', ['Island'], type_line='Land')['manual']['code'], 'land')

    def test_faces_de_carta_dividida_aventura_e_dupla_face(self):
        faces = C.spell_faces('Fire // Ice', '{1}{R} // {1}{U}', 'Instant // Instant', 'split')
        self.assertEqual([(f.name, f.mana_cost) for f in faces], [('Fire', '{1}{R}'), ('Ice', '{1}{U}')])
        faces = C.spell_faces('Bonecrusher Giant // Stomp', '{2}{R} // {1}{R}',
                              'Creature \u2014 Giant // Instant \u2014 Adventure', 'adventure')
        self.assertEqual(faces[1].type_line, 'Instant \u2014 Adventure')
        faces = C.spell_faces('Valki, God of Lies // Tibalt, Cosmic Impostor', '{1}{B}',
                              'Legendary Creature \u2014 God // Legendary Planeswalker \u2014 Tibalt', 'modal_dfc',
                              'Tibalt, Cosmic Impostor', '{5}{B}{R}', 'Legendary Planeswalker \u2014 Tibalt')
        self.assertEqual((faces[1].mana_cost, faces[1].is_back), ('{5}{B}{R}', True))
        faces = C.spell_faces('Malakir Rebirth // Malakir Mire', '{B}', 'Instant // Land', 'modal_dfc',
                              'Malakir Mire', '', 'Land')
        self.assertTrue(faces[1].is_land)

    def test_face_escolhida_muda_o_custo(self):
        card = dict(name='Fire // Ice', type_line='Instant // Instant', layout='split')
        first = preview('{1}{R} // {1}{U}', ['Island', 'Mountain', 'Mountain'], **card)
        self.assertEqual(first['cost']['final'], '{1}{R}')
        self.assertEqual(len(first['plan']['taps']), 2)
        self.assertIn('R', produced(first))
        second = preview('{1}{R} // {1}{U}', ['Island', 'Mountain', 'Mountain'], request={'face': 1}, **card)
        self.assertEqual(second['cost']['final'], '{1}{U}')
        self.assertEqual(tapped_names(second), ['Island', 'Mountain'])

    def test_avisos_de_custo_da_propria_carta(self):
        kinds = lambda text: [note['kind'] for note in C.cost_notes(text)]
        self.assertEqual(kinds('As an additional cost to cast this spell, sacrifice a creature.\nDraw two cards.'),
                         ['additional'])
        self.assertEqual(kinds('Kicker {2}{G}\nDestroy target artifact.'), ['additional'])
        self.assertEqual(kinds('Flashback {2}{R}'), ['alternative'])
        self.assertEqual(kinds('This spell costs {1} less to cast for each creature on the battlefield.'), ['modifier'])
        self.assertEqual(kinds("You may pay 1 life and exile a blue card from your hand rather than pay this "
                               "spell's mana cost.\nCounter target spell."), ['alternative'])
        self.assertEqual(kinds('Flying\nWhen this creature enters, draw a card.'), [])


class SourceTests(SimpleTestCase):
    """Fonte de mana so por padrao estrito da linha inteira."""

    def test_terrenos_basicos_e_duplos(self):
        self.assertEqual(manas('Island'), {'U'})
        self.assertEqual(manas('Wastes'), {'C'})
        self.assertEqual(manas('Watery Grave'), {'U', 'B'})
        self.assertEqual(manas('Gruul Turf'), {'RG'})

    def test_sol_ring_e_pedras(self):
        self.assertEqual(manas('Sol Ring'), {'CC'})
        self.assertEqual(manas('Gilded Lotus'), {'WWW', 'UUU', 'BBB', 'RRR', 'GGG'})

    def test_identidade_do_comandante(self):
        self.assertEqual(manas('Arcane Signet'), {'U', 'R'})
        self.assertEqual(manas('Command Tower', identity=('G',)), {'G'})
        # Comandante incolor: a Command Tower nao gera nada
        self.assertEqual(manas('Command Tower', identity=()), set())
        self.assertEqual(manas('Path of Ancestry'), {'U', 'R'})

    def test_ancient_tomb_causa_2_de_dano(self):
        options = read('Ancient Tomb').options
        self.assertEqual([(o.mana, o.damage) for o in options], [(('C', 'C'), 2)])

    def test_city_of_brass_causa_1_de_dano_em_qualquer_cor(self):
        options = read('City of Brass').options
        self.assertEqual(len(options), 5)
        self.assertTrue(all(o.damage == 1 for o in options))

    def test_mana_confluence_paga_vida(self):
        options = read('Mana Confluence').options
        self.assertTrue(all((o.life, o.damage) == (1, 0) for o in options))

    def test_painland_e_talisma_so_causam_dano_na_mana_colorida(self):
        for name in ('Underground River', 'Talisman of Dominance'):
            by_mana = {''.join(o.mana): o.damage for o in read(name).options}
            self.assertEqual(by_mana, {'C': 0, 'U': 1, 'B': 1}, name)

    def test_mana_crypt_nao_causa_dano_no_pagamento(self):
        options = read('Mana Crypt').options
        self.assertEqual([(o.mana, o.life_loss) for o in options], [(('C', 'C'), 0)])

    def test_mana_vault_gera_tres_e_avisa_que_nao_desvira(self):
        found = read('Mana Vault')
        self.assertEqual([(o.mana, o.life_loss) for o in found.options], [(('C', 'C', 'C'), 0)])
        self.assertTrue(any('não desvira' in note for note in found.notes))

    def test_fetch_e_sacrificio_nao_sao_fonte(self):
        for name in ('Evolving Wilds', 'Polluted Delta', 'Lotus Petal'):
            self.assertEqual(read(name).options, [], name)

    def test_custo_de_ativacao_em_mana_fica_de_fora(self):
        found = read('Dimir Signet')
        self.assertEqual(found.options, [])
        self.assertTrue(found.unknown)   # aparece como "nao reconhecida", para o jogador saber

    def test_texto_condicional_nao_e_adivinhado(self):
        # Bloom Tender: o "add" vem em minuscula no meio da frase, e tambem tem de ser avisado
        for name in ('Exotic Orchard', 'Gemstone Caverns', 'Gyre Sage', 'Bloom Tender'):
            found = read(name)
            self.assertEqual(found.options, [], name)
            self.assertTrue(found.unknown, name)

    def test_habilidade_parcialmente_reconhecida(self):
        # A linha de {C} vale; a outra (cor escolhida, filtro, devocao) nao e adivinhada
        for name in ('Cavern of Souls', 'Eldrazi Temple', 'Mystic Gate', 'Nykthos, Shrine to Nyx'):
            found = read(name)
            self.assertEqual({''.join(o.mana) for o in found.options}, {'C'}, name)
            self.assertTrue(found.unknown, name)

    def test_templo_do_deus_falso_so_com_cinco_terrenos(self):
        self.assertEqual(manas('Temple of the False God', lands=4), set())
        self.assertEqual(manas('Temple of the False God', lands=5), {'CC'})

    def test_restricao_de_uso(self):
        option = read("Mishra's Workshop").options[0]
        self.assertEqual((option.mana, option.spend), (('C', 'C', 'C'), 'artifact'))
        self.assertTrue(spell_allows('artifact', 'Artifact Creature \u2014 Golem', ()))
        self.assertFalse(spell_allows('artifact', 'Creature \u2014 Elf', ('G',)))
        self.assertTrue(spell_allows('multicolored', 'Instant', ('U', 'R')))
        self.assertFalse(spell_allows('multicolored', 'Instant', ('U',)))
        self.assertFalse(spell_allows('qualquer outra coisa', 'Instant', ()))

    def test_gatilho_ao_virar_que_a_mesa_nao_resolve(self):
        found = read('Forbidden Orchard')
        self.assertTrue(found.trigger)
        self.assertFalse(read('City of Brass').trigger)

    def test_efeitos_para_outras_permanentes(self):
        self.assertIn(('lands_any_color', None), read('Chromatic Lantern').grants)
        self.assertEqual(manas('Chromatic Lantern'), {'W', 'U', 'B', 'R', 'G'})
        self.assertIn(('all_lands_type', 'Swamp'), read('Urborg, Tomb of Yawgmoth').grants)
        self.assertIn(('nonbasic_type', 'Mountain'), read('Blood Moon').grants)

    def grants(self, text, type_line='Enchantment', name='Carta'):
        return read_card(name, type_line, text, {}).grants

    def test_efeitos_que_desligam_fontes_sao_lidos(self):
        # AUTOPAY-15: a familia do Null Rod, a do Blood Moon e a do Yasharn, linha inteira
        self.assertEqual(self.grants("Activated abilities of artifacts can't be activated."),
                         [('no_activate', (('artifact',), 'all'))])
        self.assertEqual(self.grants("Activated abilities of creatures can't be activated."),
                         [('no_activate', (('creature',), 'all'))])
        self.assertEqual(self.grants("Activated abilities of artifacts your opponents control can't be activated."),
                         [('no_activate', (('artifact',), 'opponents'))])
        self.assertEqual(self.grants("Activated abilities of artifacts, creatures, and planeswalkers can't be activated."),
                         [('no_activate', (('artifact', 'creature'), 'all'))])
        # AUTOPAY-26: Prismatic Omen, Dryad of the Ilysian Grove, Leyline of the Guildpact
        self.assertEqual(self.grants('Lands you control are every basic land type in addition to their other types.'),
                         [('my_lands_type', name) for name in ('Plains', 'Island', 'Swamp', 'Mountain', 'Forest')])
        self.assertEqual(self.grants('All lands are Islands in addition to their other types.'), [('all_lands_type', 'Island')])
        # "unless they're mana abilities": nao toca na mana, nao vira nada
        self.assertEqual(self.grants("Activated abilities of artifacts and creatures can't be activated unless "
                                     "they're mana abilities."), [])
        self.assertEqual(self.grants('Nonbasic lands are Islands.'), [('nonbasic_type', 'Island')])
        self.assertEqual(self.grants('All lands are Islands in addition to their other types.'), [('all_lands_type', 'Island')])
        self.assertEqual(self.grants('Lands you control are Swamps in addition to their other types.'),
                         [('my_lands_type', 'Swamp')])
        self.assertEqual(self.grants("Players can't pay life or sacrifice nonland permanents to cast spells or "
                                     'activate abilities.'), [('no_pay_life', 'all')])
        self.assertEqual(self.grants("Players can't pay life or sacrifice creatures to cast spells or activate abilities."),
                         [('no_pay_life', 'all')])
        self.assertEqual(self.grants("Players can't pay life to cast spells or to activate abilities that aren't "
                                     'mana abilities.'), [('no_pay_life', 'spells')])

    def test_efeito_que_muda_a_mana_da_mesa(self):
        # O que vale para a mesa inteira e nao e calculado BLOQUEIA o plano; o que vale para uma
        # permanente que a mesa nao sabe qual e, ou e mana a mais, so avisa.
        cases = {
            'If a land is tapped for mana, it produces {B} instead of any other type and amount.': ('block', 'all'),
            'If a land is tapped for two or more mana, it produces {C} instead of any other type and amount.': ('block', 'all'),
            'At the beginning of each player\'s upkeep, that player chooses a color. Until end of turn, lands tapped '
            'for mana produce mana of the chosen color instead of any other color.': ('block', 'all'),
            'Whenever a player taps a land for mana, this enchantment deals 1 damage to that player.': ('block', 'all'),
            'Whenever a player taps a nonbasic land for mana, this enchantment deals 1 damage to that player.': ('block', 'all'),
            'Whenever a player taps a land for mana, that player adds one mana of any type that land produced, and '
            'this enchantment deals 1 damage to the player.': ('block', 'all'),
            'Whenever a land is tapped for mana, return it to its owner\'s hand.': ('block', 'all'),
            'Whenever an opponent taps a land for mana, tap all lands that player controls.': ('block', 'opponents'),
            'Whenever you tap a nonbasic land for mana, each opponent creates a Food token.': ('block', 'you'),
            'Lands you control are Plains.': ('block', 'you'),
            'You may spend white mana as though it were mana of any color. You may spend other mana only as though '
            'it were colorless mana.': ('block', 'you'),
            'As long as ~ has a conqueror counter on him, nonbasic lands are Mountains.': ('block', 'all'),
            'All creatures lose all abilities and have base power and toughness 1/1.': ('block', 'all'),
            'Creatures lose all abilities.': ('block', 'all'),
            'Other creatures you control lose all abilities, can\'t gain abilities, and get +2/+2.': ('block', 'you'),
            'All lands lose all abilities except mana abilities.': ('block', 'all'),
            'Hypertoxic Miasma \u2014 All lands have "{T}: Add one mana of any color" and lose all other abilities.': ('block', 'all'),
            'Creatures with flying can\'t attack or block, and their activated abilities with {T} in their costs '
            'can\'t be activated.': ('block', 'all'),
            "Players can't pay life.": ('block', 'all'),
            # ---- pode estar numa fonte minha: a mesa nao sabe em quem a aura esta, nem que nome foi escolhido
            'Enchanted permanent is a colorless land with "{T}: Add {C}" and loses all other card types and abilities.': ('harm', None),
            'Enchanted creature is an Insect artifact creature with base power and toughness 0/1 and has '
            'indestructible, and it loses all other abilities, card types, and creature types.': ('harm', None),
            'Enchanted land is a Swamp.': ('harm', None),
            'Enchanted land is an Island.': ('harm', None),
            'Enchanted permanent is a colorless Forest land.': ('harm', None),
            'Enchanted creature can\'t attack or block, and its activated abilities can\'t be activated.': ('harm', None),
            'Activated abilities of sources with the chosen name can\'t be activated.': ('harm', None),
            # ---- so aviso: ja passou (habilidade ativada, gatilho)
            '+1: Target artifact or creature loses all abilities and becomes a green Elk creature with base power '
            'and toughness 3/3.': ('warn', None),
            '{T}: Target land becomes an Island until end of turn.': ('warn', None),
            # ---- mana a mais: o plano continua valendo
            'Whenever you tap a land for mana, add one mana of any type that land produced.': ('warn', None),
            'Whenever a player taps a land for mana, that player adds one mana of any type that land produced.': ('warn', None),
            'Whenever a Forest is tapped for mana, its controller adds an additional {G}.': ('warn', None),
            'Whenever enchanted land is tapped for mana, its controller adds an additional {G}.': ('warn', None),
            'If you tap a permanent for mana, it produces twice as much of that mana instead.': ('warn', None),
            'Creatures you control have "{T}: Add one mana of any color."': ('warn', None),
            'You may spend mana as though it were mana of any color.': ('warn', None),
            # ---- nao mexe na mana
            'Cards in graveyards lose all abilities.': (None, None),
            'Landfall \u2014 Whenever a land you control enters, put a +1/+1 counter on this creature. If that land '
            'is a Forest, put two +1/+1 counters on this creature instead.': (None, None),
            'Activated abilities of lands your opponents control can\'t be activated unless they\'re mana abilities.': (None, None),
            'Nonlegendary creatures enchanted player controls have base power and toughness 3/3 and lose all creature types.': (None, None),
            'Whenever an opponent taps a Mountain for mana, you may gain 1 life.': (None, None),
            "You may have this Vehicle enter as a copy of a creature an opponent controls, except it's a Vehicle "
            'artifact with crew 3 and it loses all other card types.': (None, None),
            '~ Formula \u2014 When ~ enters, up to one other target creature loses all abilities and becomes a green ~ '
            'creature with base power and toughness 4/4.': ('warn', None),
            'Flying': (None, None),
        }
        for line, expected in cases.items():
            self.assertEqual(effect_on_mana(line), expected, line)

    def test_aura_diz_em_que_tipo_de_permanente_pode_estar(self):
        def kinds(text, type_line='Enchantment \u2014 Aura'):
            return [value[0] for kind, value in read_card('Carta', type_line, text, {}).grants if kind == 'target_effect']
        everything, nonland = ('land', 'creature', 'artifact', 'other'), ('creature', 'artifact', 'other')
        self.assertEqual(kinds('Enchant land\nWhen ~ enters, draw a card.\nEnchanted land is an Island.'), [('land',)])
        self.assertEqual(kinds('Enchant nonland permanent\nEnchanted permanent loses all abilities.'), [nonland])
        self.assertEqual(kinds('Bestow {5}{G}\nEnchanted creature loses all abilities and is a green Elk creature with '
                               'base power and toughness 3/3.', 'Enchantment Creature \u2014 Elk'), [('creature',)])
        # Alpine Moon: so os terrenos dos oponentes de quem a controla
        self.assertEqual(read_card('Alpine Moon', 'Enchantment', 'As ~ enters, choose a nonbasic land card name.\nLands your '
                                   'opponents control with the chosen name lose all land types and abilities, and they '
                                   'gain "{T}: Add one mana of any color."', {}).grants,
                         [('target_effect', (('land',), 'opponents'))])
        self.assertEqual(kinds('Enchant creature\nEnchanted creature is an Insect artifact creature with base power and '
                               'toughness 0/1 and has indestructible, and it loses all other abilities, card types, '
                               'and creature types.'), [('creature',)])
        self.assertEqual(kinds('Enchant creature, land, or planeswalker\nEnchanted permanent is a colorless land with '
                               '"{T}: Add {C}" and loses all other card types and abilities.'), [('land', 'creature')])
        self.assertEqual(kinds('Enchant permanent\nEnchanted permanent is a colorless Forest land.'), [everything])
        self.assertEqual(kinds("As ~ enters, choose a nonland card name.\nActivated abilities of sources with the chosen "
                               "name can't be activated.", 'Artifact Creature \u2014 Phyrexian Horror'), [nonland])
        # mana a mais numa aura nao tira fonte de ninguem
        self.assertEqual(kinds('Enchant Forest\nWhenever enchanted Forest is tapped for mana, its controller adds an '
                               'additional one mana of the chosen color.'), [])

    def test_metade_com_aftermath_nao_e_conjurada_da_mao(self):
        faces = C.spell_faces('Dusk // Dawn', '{2}{W}{W} // {3}{W}{W}', 'Sorcery // Sorcery', 'split', 'Dawn',
                              '{3}{W}{W}', 'Sorcery', 'Aftermath (Cast this spell only from your graveyard. Then '
                              'exile it.)\nReturn all creature cards with power 2 or less from your graveyard to your hand.')
        self.assertEqual([(face.name, face.mana_cost) for face in faces], [('Dusk', '{2}{W}{W}')])

    def test_nivel_de_classe_nao_e_adivinhado(self):
        # A mesa nao sabe o nivel da Classe: a reducao do nivel 2 nao e aplicada, vira aviso
        talent = ('(Gain the next level as a sorcery to add its ability.)\n'
                  'Whenever you cast a noncreature spell, you may discard a card. If you do, draw a card.\n'
                  '{2}{R}: Level 2\nNoncreature spells you cast cost {1} less to cast.\n{2}{R}: Level 3\n'
                  'If a source you control would deal noncombat damage to an opponent or a permanent an opponent '
                  'controls, it deals that much damage plus 2 instead.')
        self.assertEqual(read_cost_rules("Artist's Talent", talent, True), [])
        self.assertEqual(unread_cost_lines(talent), ['Noncreature spells you cast cost {1} less to cast.'])
        # O que a Classe tem no nivel 1 continua valendo; habilidade de mana de nivel fica para o jogador
        klass = ('(Gain the next level as a sorcery to add its ability.)\n{T}: Add {G}.\n{1}{G}: Level 2\n'
                 '{T}: Add {G}{G}.\n{3}{G}: Level 3\nLands you control have "{T}: Add one mana of any color."')
        found = read_card('Classe de teste', 'Enchantment \u2014 Class', klass, {})
        self.assertEqual([''.join(option.mana) for option in found.options], ['G'])
        self.assertEqual(found.unknown, ['{T}: Add {G}{G}.'])
        self.assertEqual(found.grants, [('unknown_effect', None)])

    def test_carta_de_nivel_nao_vira_fonte(self):
        # AUTOPAY-16: "{T}: Add {G}{G}." so vale com marcadores de nivel, que o Auto-Pay nao le
        found = read('Joraga Treespeaker')
        self.assertEqual(found.options, [])
        self.assertEqual(found.unknown, ['{T}: Add {G}{G}.'])

    def test_habilidade_dada_a_outras_cartas_nao_vira_fonte(self):
        found = read_card('Cryptolith Rite', 'Enchantment',
                          'Creatures you control have "{T}: Add one mana of any color."', {})
        self.assertEqual(found.options, [])
        # (rodada 4) a frase exata vira um efeito que table.gather aplica as criaturas do jogador
        self.assertEqual(found.grants, [('creatures_any_color', None)])
        other = read_card('Paradise Mantle', 'Artifact \u2014 Equipment',
                          'Equipped creature has "{T}: Add one mana of any color."\nEquip {1}', {})
        self.assertEqual(other.options, [])
        self.assertIn(('unknown_effect', None), other.grants)

    def test_mana_que_vale_por_qualquer_cor_vira_aviso(self):
        # Chromatic Orrery: a mesa nao calcula; a propria pedra continua fonte de {C}
        found = read_card('Chromatic Orrery', 'Legendary Artifact',
                          'You may spend mana as though it were mana of any color.\n{T}: Add {C}{C}{C}{C}{C}.\n'
                          '{5}, {T}: Draw a card for each color among permanents you control.', {})
        self.assertEqual({''.join(o.mana) for o in found.options}, {'CCCCC'})
        self.assertIn(('unknown_effect', None), found.grants)


class PaymentTests(SimpleTestCase):
    """Os testes pedidos na secao 13 que sao so calculo."""

    def test_01_pagamento_simples_com_terrenos(self):
        result = preview('{G}{G}', ['Forest', 'Forest', 'Forest'])
        self.assertTrue(result['plan']['payable'])
        self.assertEqual(tapped_names(result), ['Forest', 'Forest'])
        self.assertEqual(result['plan']['life_loss'], 0)
        self.assertEqual(result['plan']['pool_after'], {m: 0 for m in C.TYPES})

    def test_02_pagamento_com_varias_cores(self):
        result = preview('{W}{U}{B}{R}{G}', ['Forest', 'Mountain', 'Swamp', 'Island', 'Plains', 'Wastes'])
        self.assertTrue(result['plan']['payable'])
        self.assertEqual(produced(result), ['B', 'G', 'R', 'U', 'W'])

    def test_02_cor_que_falta_nao_e_trocada_por_outra(self):
        result = preview('{W}{U}', ['Island', 'Island', 'Mountain'])
        self.assertFalse(result['plan']['payable'])
        self.assertEqual(result['plan']['missing'], ['{W}'])

    def test_03_mana_generica_aceita_qualquer_tipo(self):
        result = preview('{3}', ['Forest', 'Wastes', 'Island', 'Mountain'])
        self.assertTrue(result['plan']['payable'])
        self.assertEqual(len(result['plan']['taps']), 3)

    def test_03_generico_nao_gasta_a_cor_de_que_a_carta_precisa(self):
        result = preview('{2}{U}{U}', ['Island', 'Island', 'Mountain', 'Mountain'])
        self.assertTrue(result['plan']['payable'])
        self.assertEqual(produced(result), ['R', 'R', 'U', 'U'])

    def test_03_incolor_especifico_so_com_mana_incolor(self):
        self.assertFalse(preview('{C}', ['Island', 'Mountain'])['plan']['payable'])
        result = preview('{C}{U}', ['Island', 'Mountain', 'Wastes'])
        self.assertEqual(tapped_names(result), ['Island', 'Wastes'])

    def test_04_sol_ring(self):
        result = preview('{2}{U}', ['Island', 'Mountain', 'Sol Ring'])
        self.assertEqual(tapped_names(result), ['Island', 'Sol Ring'])
        # Sol Ring nao paga cor
        self.assertFalse(preview('{U}{U}', ['Island', 'Sol Ring'])['plan']['payable'])

    def test_04_sobra_do_sol_ring_fica_na_reserva(self):
        result = preview('{1}', ['Sol Ring'])
        self.assertTrue(result['plan']['payable'])
        self.assertEqual(result['plan']['pool_after']['C'], 1)
        self.assertTrue(any('reserva' in text for text in result['plan']['effects']))

    def test_05_arcane_signet_gera_cor_da_identidade(self):
        result = preview('{U}{R}', ['Arcane Signet', 'Mountain'])
        self.assertTrue(result['plan']['payable'])
        self.assertEqual(produced(result), ['R', 'U'])
        # Fora da identidade (U, R) o Signet nao ajuda
        self.assertFalse(preview('{G}', ['Arcane Signet'])['plan']['payable'])

    def test_06_ancient_tomb_avisa_o_dano(self):
        result = preview('{2}', ['Ancient Tomb'], life=40)
        plan = result['plan']
        self.assertTrue(plan['payable'])
        self.assertEqual((plan['life_loss'], plan['life_after']), (2, 38))
        self.assertEqual(plan['life_parts'], [{'name': 'Ancient Tomb', 'amount': 2, 'kind': 'damage'}])
        self.assertEqual(plan['taps'][0]['damage'], 2)

    def test_06_ancient_tomb_fica_guardada_quando_ha_terreno_sem_dano(self):
        result = preview('{2}', ['Ancient Tomb', 'Island', 'Mountain'])
        self.assertEqual(tapped_names(result), ['Island', 'Mountain'])
        self.assertEqual(result['plan']['life_loss'], 0)
        # ... e a outra combinacao (menos permanentes, com dano) e oferecida para o jogador escolher
        self.assertEqual(len(result['alternatives']), 1)
        alternative = result['alternatives'][0]
        self.assertEqual(alternative['prefer'], 'few')
        self.assertEqual(tapped_names(result, alternative['plan']), ['Ancient Tomb'])
        self.assertEqual(alternative['plan']['life_loss'], 2)
        chosen = preview('{2}', ['Ancient Tomb', 'Island', 'Mountain'], request={'prefer': 'few'})
        self.assertEqual(tapped_names(chosen), ['Ancient Tomb'])

    def test_07_city_of_brass_avisa_o_dano(self):
        result = preview('{B}', ['City of Brass'], life=40)
        plan = result['plan']
        self.assertTrue(plan['payable'])
        self.assertEqual(plan['taps'][0]['mana'], ['B'])
        self.assertEqual((plan['life_loss'], plan['life_after']), (1, 39))

    def test_07_city_of_brass_so_e_usada_se_precisar(self):
        result = preview('{1}{B}', ['City of Brass', 'Swamp', 'Island'])
        self.assertEqual(tapped_names(result), ['Island', 'Swamp'])
        needed = preview('{B}{B}', ['City of Brass', 'Swamp', 'Island'])
        self.assertEqual(tapped_names(needed), ['City of Brass', 'Swamp'])
        self.assertEqual(needed['plan']['life_loss'], 1)

    def test_07_pagamento_que_mata_e_marcado(self):
        result = preview('{B}', ['City of Brass'], life=1)
        self.assertTrue(result['plan']['lethal'])
        self.assertEqual(result['plan']['life_after'], 0)

    def test_08_mana_da_reserva_e_usada_primeiro(self):
        result = preview('{1}{G}', ['Forest', 'Forest'], pool={'G': 1, 'C': 1})
        plan = result['plan']
        self.assertTrue(plan['payable'])
        self.assertEqual(plan['taps'], [])
        self.assertEqual(plan['pool_used'], {'G': 1, 'C': 1})
        self.assertEqual(plan['pool_after'], {m: 0 for m in C.TYPES})

    def test_08_reserva_parcial_completa_com_fontes(self):
        result = preview('{2}{G}', ['Forest', 'Island'], pool={'R': 1})
        plan = result['plan']
        self.assertEqual(plan['pool_used'], {'R': 1})
        self.assertEqual(tapped_names(result), ['Forest', 'Island'])

    def test_08_reserva_nao_gasta_cor_que_nao_serve(self):
        result = preview('{G}', ['Forest'], pool={'R': 2})
        plan = result['plan']
        self.assertEqual(plan['pool_used'], {})
        self.assertEqual(plan['pool_after']['R'], 2)
        self.assertEqual(tapped_names(result), ['Forest'])

    def test_09_combinacao_de_fontes_diferentes(self):
        names = ['Island', 'Command Tower', 'Sol Ring', 'Mountain', 'Llanowar Elves']
        result = preview('{2}{U}{U}', names)
        self.assertTrue(result['plan']['payable'])
        # Command Tower e a unica outra fonte de azul; o Sol Ring paga o generico e sobra o resto
        self.assertEqual(tapped_names(result), ['Command Tower', 'Island', 'Sol Ring'])
        self.assertEqual(result['plan']['life_loss'], 0)

    def test_09_guarda_a_fonte_mais_versatil(self):
        result = preview('{R}', ['Command Tower', 'Mountain', 'City of Brass'])
        self.assertEqual(tapped_names(result), ['Mountain'])

    def test_10_impossibilidade_de_pagamento(self):
        result = preview('{3}{G}{G}', ['Forest', 'Island'])
        plan = result['plan']
        self.assertFalse(plan['payable'])
        self.assertEqual(sorted(plan['missing']), ['{2}', '{G}'])
        self.assertIsNone(result['manual'])   # nao e "manual": so nao ha mana; o painel explica o que falta

    def test_10_sem_fonte_nenhuma(self):
        result = preview('{1}{G}', [])
        self.assertFalse(result['plan']['payable'])
        self.assertEqual(result['plan']['taps'], [])

    def test_11_fonte_virada_nao_entra(self):
        names = [source('Forest', 1, tapped=True), source('Forest', 2), source('Forest', 3, tapped=True)]
        result = preview('{G}{G}', names)
        self.assertFalse(result['plan']['payable'])
        self.assertEqual([tap['id'] for tap in result['plan']['taps']], ['Forest#2'])
        self.assertEqual(result['tapped_sources'], 2)

    def test_11_fonte_virada_pedida_a_mao_e_recusada(self):
        names = [source('Forest', 1, tapped=True), source('Forest', 2)]
        result = preview('{G}', names, request={'sources': ['Forest#1']})
        self.assertEqual(result['invalid_sources'], ['Forest#1'])
        self.assertFalse(result['plan']['payable'])

    def test_12_restricao_mana_so_para_artefato(self):
        golem = dict(type_line='Artifact Creature \u2014 Golem')
        result = preview('{3}', ["Mishra's Workshop", 'Island'], **golem)
        self.assertEqual(tapped_names(result), ["Mishra's Workshop"])
        # A mesma mana nao paga uma magica que nao e artefato
        other = preview('{3}', ["Mishra's Workshop", 'Island'], type_line='Sorcery')
        self.assertFalse(other['plan']['payable'])
        self.assertEqual(tapped_names(other), ['Island'])
        blocked = [entry for entry in other['sources'] if entry['name'] == "Mishra's Workshop"][0]
        self.assertTrue(blocked['blocked'])
        self.assertFalse(blocked['auto'])

    def test_12_sobra_de_mana_restrita_nao_vai_para_a_reserva(self):
        result = preview('{2}', ["Mishra's Workshop"], type_line='Artifact')
        plan = result['plan']
        self.assertTrue(plan['payable'])
        self.assertEqual(plan['pool_after'], {m: 0 for m in C.TYPES})
        self.assertTrue(any('se perde' in text for text in plan['effects']))

    def test_12_restricao_de_ativacao(self):
        names = ['Temple of the False God', 'Island']
        sources = [source(name, 1, lands=2) for name in names]
        self.assertFalse(preview('{2}', sources)['plan']['payable'])
        sources = [source(name, 1, lands=5) for name in names]
        self.assertEqual(tapped_names(preview('{2}', sources)), ['Temple of the False God'])

    def test_12_pilar_dos_paruns_so_paga_multicolorida(self):
        self.assertTrue(preview('{U}{R}', ['Pillar of the Paruns', 'Island'])['plan']['payable'])
        self.assertFalse(preview('{R}', ['Pillar of the Paruns'])['plan']['payable'])

    def test_13_hibrido_aceita_qualquer_das_duas_cores(self):
        self.assertTrue(preview('{G/W}{G/W}', ['Forest', 'Plains'])['plan']['payable'])
        self.assertTrue(preview('{G/W}{G/W}', ['Forest', 'Forest'])['plan']['payable'])
        result = preview('{G/W}{G/W}', ['Forest', 'Island'])
        self.assertFalse(result['plan']['payable'])
        self.assertEqual(result['plan']['missing'], ['{G/W}'])     # como esta na carta: e o simbolo que tem desenho

    def test_13_hibrido_deixa_a_cor_certa_para_o_resto_do_custo(self):
        # {G/W}{W}: a Plains tem de ir para o {W}, e o hibrido fica com a Forest
        result = preview('{G/W}{W}', ['Plains', 'Forest'])
        self.assertTrue(result['plan']['payable'])
        self.assertEqual(tapped_names(result), ['Forest', 'Plains'])

    def test_13_hibrido_monocolor_escolhe_o_jeito_mais_barato(self):
        # {2/W}: uma branca ou duas de qualquer tipo
        self.assertEqual(tapped_names(preview('{2/W}', ['Plains', 'Island', 'Island'])), ['Plains'])
        self.assertEqual(tapped_names(preview('{2/W}', ['Island', 'Island'])), ['Island', 'Island'])
        self.assertFalse(preview('{2/W}', ['Island'])['plan']['payable'])
        mixed = preview('{2/W}{2/W}{2/W}', ['Plains', 'Plains', 'Island', 'Island'])
        self.assertTrue(mixed['plan']['payable'])
        self.assertEqual(len(mixed['plan']['taps']), 4)

    def test_13_dois_hibridos_iguais_pagos_pela_mesma_fonte(self):
        # Achado do auditor: a mana que sobra da fonte virada para um hibrido nao pagava o hibrido gemeo
        turf = preview('{1}{R/G}{R/G}', ['Gruul Turf', 'Sol Ring'])
        self.assertTrue(turf['plan']['payable'], turf['plan']['missing'])
        self.assertEqual(tapped_names(turf), ['Gruul Turf', 'Sol Ring'])
        lotus = preview('{R/W}{R/W}{R/W}', ['Gilded Lotus'])
        self.assertTrue(lotus['plan']['payable'], lotus['plan']['missing'])
        self.assertEqual(lotus['plan']['leftover'], {})
        # Com plano sem dano na mesa, nada de cobrar vida (e muito menos de marcar como letal)
        redcap = preview('{2}{B/R}{B/R}', ['Gilded Lotus', 'Sol Ring', 'City of Brass'], life=1)
        self.assertEqual(tapped_names(redcap), ['Gilded Lotus', 'Sol Ring'])
        self.assertEqual((redcap['plan']['life_loss'], redcap['plan']['lethal']), (0, False))
        # O terreno de duas manas sozinho paga os dois hibridos; o resto fica em pe
        two = preview('{R/G}{R/G}', ['Gruul Turf', 'Forest', 'Mountain'])
        self.assertEqual(tapped_names(two), ['Gruul Turf'])
        # Hibrido e hibrido-phyrexiano das mesmas cores
        self.assertTrue(preview('{R/G}{R/G/P}', ['Gruul Turf'])['plan']['payable'])
        # Controle: uma mana por fonte continua pagando igual
        self.assertEqual(tapped_names(preview('{1}{R/G}{R/G}', ['Forest', 'Mountain', 'Sol Ring'])),
                         ['Forest', 'Mountain', 'Sol Ring'])

    def test_13_hibrido_com_incolor(self):
        self.assertTrue(preview('{C/W}', ['Wastes'])['plan']['payable'])
        self.assertTrue(preview('{C/W}', ['Plains'])['plan']['payable'])
        self.assertFalse(preview('{C/W}', ['Island'])['plan']['payable'])

    def test_14_phyrexiano_paga_com_mana_enquanto_o_jogador_nao_escolher_vida(self):
        result = preview('{U/P}', ['Island'])
        self.assertEqual(tapped_names(result), ['Island'])
        self.assertEqual(result['plan']['life_loss'], 0)
        self.assertEqual(result['cost']['phyrexian'], [{'index': 0, 'symbol': '{U/P}', 'life': False, 'can_life': True}])
        # Sem mana azul o Auto-Pay NAO decide pagar vida sozinho: diz o que falta
        missing = preview('{U/P}', ['Mountain'])
        self.assertFalse(missing['plan']['payable'])
        self.assertEqual(missing['plan']['life_loss'], 0)

    def test_14_phyrexiano_com_vida_escolhida(self):
        result = preview('{1}{B/P}{B/P}', ['Swamp', 'Island'], request={'phyrexian': [0]}, life=40)
        plan = result['plan']
        self.assertTrue(plan['payable'])
        self.assertEqual((plan['life_loss'], plan['life_after']), (2, 38))
        self.assertEqual(result['cost']['final'], '{1}{B/P}')
        self.assertEqual(plan['life_parts'], [{'name': 'mana phyrexiana', 'amount': 2, 'kind': 'phyrexian'}])
        both = preview('{1}{B/P}{B/P}', ['Island'], request={'phyrexian': [0, 1]})
        self.assertEqual((both['plan']['payable'], both['plan']['life_loss']), (True, 4))
        self.assertEqual(tapped_names(both), ['Island'])

    def test_14_vida_paga_so_com_a_vida_que_se_tem(self):
        # AUTOPAY-17: pagar 2 de vida tendo 1 nao e um pagamento possivel (dano e outra coisa)
        short = preview('{U/P}', [], request={'phyrexian': [0]}, life=1)
        self.assertEqual(short['cost']['phyrexian'], [{'index': 0, 'symbol': '{U/P}', 'life': False, 'can_life': False}])
        self.assertEqual(short['request']['phyrexian'], [])
        self.assertEqual((short['plan']['payable'], short['plan']['life_loss']), (False, 0))
        exact = preview('{U/P}', [], request={'phyrexian': [0]}, life=2)
        self.assertEqual((exact['plan']['payable'], exact['plan']['life_after'], exact['plan']['lethal']), (True, 0, True))
        # Dismember com 3 de vida: so um dos dois simbolos pode ser pago com vida
        one = preview('{1}{B/P}{B/P}', ['Island', 'Swamp'], request={'phyrexian': [0, 1]}, life=3)
        self.assertEqual([item['life'] for item in one['cost']['phyrexian']], [True, False])
        self.assertEqual([item['can_life'] for item in one['cost']['phyrexian']], [True, False])
        self.assertEqual((one['plan']['payable'], one['plan']['life_loss']), (True, 2))
        # "{T}, Pay 1 life": com vida 0 a Mana Confluence nao pode ser virada
        none = preview('{U}', ['Mana Confluence'], life=0)
        self.assertFalse(none['plan']['payable'])
        self.assertEqual(none['sources'][0]['blocked'], 'você não tem vida para pagar o custo desta fonte')
        self.assertEqual(none['sources'][0]['options'], [])
        last = preview('{U}', ['Mana Confluence'], life=1)
        self.assertEqual((last['plan']['payable'], last['plan']['lethal']), (True, True))
        # Duas Confluence com 1 de vida: a segunda nao tem como ser paga
        two = preview('{U}{U}', ['Mana Confluence', 'Mana Confluence'], life=1)
        self.assertEqual((two['plan']['payable'], two['plan']['life_short']), (False, True))
        # Dano continua podendo matar: Ancient Tomb com 2 de vida e pagavel (e letal)
        tomb = preview('{2}', ['Ancient Tomb'], life=2)
        self.assertEqual((tomb['plan']['payable'], tomb['plan']['lethal'], tomb['plan']['life_short']), (True, True, False))

    def test_14_dano_da_fonte_vem_antes_da_vida_phyrexiana(self):
        # Com 3 de vida, a Ancient Tomb tira 2 antes de a mana phyrexiana pedir 2: nao ha como pagar
        request = {'phyrexian': [0], 'sources': ['Ancient Tomb#1']}
        short = preview('{2}{U/P}', ['Ancient Tomb'], request=request, life=3)
        self.assertEqual((short['plan']['payable'], short['plan']['life_short'], short['plan']['missing']), (False, True, []))
        enough = preview('{2}{U/P}', ['Ancient Tomb'], request=request, life=4)
        self.assertEqual((enough['plan']['payable'], enough['plan']['life_after'], enough['plan']['lethal']), (True, 0, True))
        # "Menos permanentes" nao escolhe um plano que a vida nao paga: fica o que perde menos vida
        few = preview('{2}{U/P}', ['Ancient Tomb', 'Island', 'Island'], request={'phyrexian': [0], 'prefer': 'few'}, life=3)
        self.assertEqual((few['plan']['payable'], tapped_names(few), few['plan']['life_loss']), (True, ['Island', 'Island'], 2))

    def test_ninguem_pode_pagar_vida(self):
        # Yasharn, Angel of Jubilation, Karn's Sylex: a phyrexiana so com mana
        result = build_preview(spell('{1}{B/P}{B/P}', 'Instant'), {'phyrexian': [0, 1]}, {}, [source('Island')],
                               no_life='Yasharn, Implacable Earth')
        self.assertEqual(result['request']['phyrexian'], [])
        self.assertEqual([item['can_life'] for item in result['cost']['phyrexian']], [False, False])
        self.assertEqual(result['cost']['no_life'], 'Yasharn, Implacable Earth')
        self.assertEqual((result['plan']['payable'], result['plan']['life_loss']), (False, 0))

    def test_efeito_nao_calculado_na_mesa_deixa_o_pagamento_manual(self):
        # AUTOPAY-15/18: com Contamination ou Manabarbs na mesa o Auto-Pay nao afirma cor nem vida
        result = build_preview(spell('{U}{U}', 'Instant'), {}, {}, [source('Island', 1), source('Island', 2)],
                               blockers=['Contamination'])
        self.assertEqual(result['manual']['code'], 'effect')
        self.assertIn('Contamination', result['manual']['text'])
        self.assertIsNone(result['plan'])

    def test_fonte_bloqueada_por_efeito_da_mesa(self):
        ring = source('Sol Ring')
        ring.blocked = 'Null Rod no campo: habilidades de artefatos não podem ser ativadas'
        result = preview('{2}', [ring, 'Island', 'Mountain'])
        self.assertEqual(tapped_names(result), ['Island', 'Mountain'])
        entry = result['sources'][0]
        self.assertEqual((entry['options'], entry['auto'], entry['blocked']), ([], False, ring.blocked))
        forced = preview('{2}', [ring], request={'sources': [ring.id]})
        self.assertEqual(forced['invalid_sources'], [ring.id])
        self.assertFalse(forced['plan']['payable'])

    def test_empate_gera_o_minimo_de_mana(self):
        # AUTOPAY-19: com as mesmas viradas e a mesma vida, fica em pe a fonte que gera mais
        result = preview('{2/U}{B}', ['Tropical Island', 'Rakdos Carnarium', 'Badlands'], identity=('W', 'U'))
        self.assertEqual(tapped_names(result), ['Badlands', 'Tropical Island'])
        # ... e a reserva e gasta antes ("utilizar primeiro a mana ja disponivel")
        pooled = preview('{B/R}{B/G}{W}', ['Rakdos Carnarium', 'Swamp'], pool={'W': 1, 'R': 1})
        self.assertEqual(tapped_names(pooled), ['Swamp'])
        self.assertEqual(pooled['plan']['pool_used'], {'W': 1, 'R': 1})
        self.assertEqual(pooled['plan']['pool_after'], {'W': 0, 'U': 0, 'B': 0, 'R': 0, 'G': 0, 'C': 0})

    def test_14_phyrexiano_hibrido(self):
        self.assertTrue(preview('{G/U/P}', ['Island'])['plan']['payable'])
        self.assertTrue(preview('{G/U/P}', ['Forest'])['plan']['payable'])
        self.assertFalse(preview('{G/U/P}', ['Swamp'])['plan']['payable'])
        paid = preview('{G/U/P}', ['Swamp'], request={'phyrexian': [0]})
        self.assertEqual((paid['plan']['payable'], paid['plan']['life_loss'], paid['plan']['taps']), (True, 2, []))

    def test_15_custo_variavel_x_e_escolhido_pelo_jogador(self):
        names = ['Mountain', 'Mountain', 'Mountain', 'Sol Ring']
        zero = preview('{X}{R}', names)
        self.assertEqual((zero['cost']['x'], zero['cost']['final']), (0, '{R}'))
        self.assertEqual(zero['cost']['x_max'], 4)
        three = preview('{X}{R}', names, request={'x': 3})
        self.assertTrue(three['plan']['payable'])
        self.assertEqual(three['cost']['final'], '{3}{R}')
        over = preview('{X}{R}', names, request={'x': 5})
        self.assertFalse(over['plan']['payable'])

    def test_15_dois_x_custam_o_dobro(self):
        result = preview('{X}{X}', ['Island', 'Island', 'Island', 'Island', 'Island'], request={'x': 2})
        self.assertEqual(result['cost']['final'], '{4}')
        self.assertEqual(len(result['plan']['taps']), 4)
        self.assertEqual(result['cost']['x_max'], 2)

    def test_16_reducao_conhecida_no_campo(self):
        rules = read_cost_rules('Goblin Electromancer', 'Instant and sorcery spells you cast cost {1} less to cast.', True)
        result = preview('{2}{U}', ['Island', 'Mountain', 'Mountain'], rules=rules, type_line='Instant')
        self.assertEqual(result['cost']['final'], '{1}{U}')
        self.assertEqual(result['cost']['rules'], [{'name': 'Goblin Electromancer', 'amount': -1}])
        self.assertEqual(len(result['plan']['taps']), 2)
        # Nao vale para criatura
        creature = preview('{2}{U}', ['Island', 'Mountain', 'Mountain'], rules=rules, type_line='Creature \u2014 Elf')
        self.assertEqual(creature['cost']['final'], '{2}{U}')

    def test_16_reducao_nao_tira_mana_colorida(self):
        rules = read_cost_rules('Helm of Awakening', 'Spells cost {1} less to cast.', False) * 3
        result = preview('{1}{U}', ['Island', 'Island'], rules=rules)
        self.assertEqual(result['cost']['final'], '{U}')
        self.assertTrue(result['cost']['floor'])
        self.assertEqual(len(result['plan']['taps']), 1)

    def test_16_reducao_de_quem_e_e_para_quem(self):
        mine = read_cost_rules('Emerald Medallion', 'Green spells you cast cost {1} less to cast.', True)[0]
        theirs = read_cost_rules('Emerald Medallion', 'Green spells you cast cost {1} less to cast.', False)[0]
        self.assertTrue(rule_applies(mine, 'Creature \u2014 Elf', ('G',)))
        self.assertFalse(rule_applies(mine, 'Creature \u2014 Elf', ('U',)))
        self.assertFalse(rule_applies(theirs, 'Creature \u2014 Elf', ('G',)))
        tax = read_cost_rules('Grand Arbiter Augustin IV', 'Spells your opponents cast cost {1} more to cast.', False)[0]
        self.assertEqual(tax.amount, 1)
        self.assertTrue(rule_applies(tax, 'Instant', ()))
        own = read_cost_rules('Grand Arbiter Augustin IV', 'Spells your opponents cast cost {1} more to cast.', True)[0]
        self.assertFalse(rule_applies(own, 'Instant', ()))
        thalia = read_cost_rules('Thalia, Guardian of Thraben', 'First strike\nNoncreature spells cost {1} more to cast.', False)
        self.assertEqual(len(thalia), 1)
        self.assertTrue(rule_applies(thalia[0], 'Sorcery', ('R',)))
        self.assertFalse(rule_applies(thalia[0], 'Artifact Creature \u2014 Golem', ()))
        dragon = CostRule(source='Dragonspeaker Shaman', amount=-2, what='Dragon', who='you')
        self.assertTrue(rule_applies(dragon, 'Creature \u2014 Dragon', ('R',)))
        self.assertFalse(rule_applies(dragon, 'Creature \u2014 Elf', ('G',)))

    def test_16_reducao_que_o_auto_pay_nao_calcula_vira_aviso(self):
        for text in (
            'Black creature spells you cast cost {1} less to cast.',
            'Creature spells you cast cost {1} less to cast for each +1/+1 counter on this creature.',
            'Spells you cast of the chosen type cost {1} less to cast.',
            'The first creature spell you cast each turn costs {2} less to cast.',
            'Commander spells you cast cost {1} less to cast.',
            'Black spells you cast cost {B} more to cast.',
        ):
            self.assertEqual(read_cost_rules('Carta', text, True), [], text)
            self.assertTrue(unread_cost_lines(text), text)
        self.assertEqual(unread_cost_lines('Green spells you cast cost {1} less to cast.'), [])
        self.assertEqual(unread_cost_lines('This spell costs {1} less to cast for each artifact you control.'), [])

    def test_16_custo_que_nao_e_mais_nem_menos_tambem_vira_aviso(self):
        # Achado do testador: a Trinisphere passava calada
        for text in (
            'As long as this artifact is untapped, each spell that would cost less than three mana to cast costs '
            'three mana to cast.',
            'Spells your opponents cast that target this creature cost an additional 3 life to cast.',
            'Spells cost an additional "Sacrifice a Swamp" to cast for each black mana symbol in their mana costs.',
        ):
            self.assertEqual(read_cost_rules('Carta', text, True), [], text)
            self.assertTrue(unread_cost_lines(text), text)
        # O custo da propria carta nao e aviso da mesa
        self.assertEqual(unread_cost_lines('As an additional cost to cast this spell, sacrifice a creature.'), [])
        self.assertEqual(unread_cost_lines('Flying\n{T}: Add {G}.'), [])
        # Texto de lembrete entre parenteses nao e regra da mesa
        self.assertEqual(unread_cost_lines("All morph costs cost {2} more. (This doesn't affect the cost to cast "
                                           'creature spells face down.)'), [])
        self.assertTrue(unread_cost_lines('As long as this artifact is untapped, each spell that would cost less '
                                          'than three mana to cast costs three mana to cast. (Additional mana in '
                                          'the cost may be paid with any color of mana or colorless mana.)'))

    def test_16_outro_jeito_de_pagar_no_campo_vira_aviso(self):
        mine = (
            'You may cast spells from your hand without paying their mana costs.',                      # Omniscience
            'You may pay {W}{U}{B}{R}{G} rather than pay the mana cost for spells you cast.',           # Fist of Suns
            'You may pay {W}{U}{B}{R}{G} rather than pay the mana cost for spells that you cast.',      # Jodah
            'For each {B} in a cost, you may pay 2 life rather than pay that mana.',                    # K'rrik
            'Once each turn, you may pay {0} rather than pay the mana cost for a spell you cast with mana value X '
            'or less, where X is the number of time counters on this enchantment.',                     # As Foretold
            'Once during each of your turns, you may cast a spell from your hand or the top of your library '
            'without paying its mana cost.',                                                            # One with the Multiverse
            'Artifact spells you cast have convoke.',                                                   # Chief Engineer
            'Spells you cast have affinity for artifacts.',
            'Nonartifact spells you cast have improvise.',
        )
        for text in mine:
            self.assertTrue(alt_cost_lines(text, True), text)
            self.assertEqual(alt_cost_lines(text, False), [], text)    # "you": o do oponente nao vale para mim
        everyone = (
            'Any player may cast creature spells with mana value 3 or less without paying their mana costs and as '
            'though they had flash.',                                                                   # Aluren
            'Rather than pay the mana cost for a spell, its controller may discard a card that shares a color '
            'with that spell.',                                                                         # Dream Halls
            'The first spell each player casts during each of their turns may be cast without paying its mana cost.',
        )
        for text in everyone:
            self.assertTrue(alt_cost_lines(text, False), text)
        for text in (
            "You may pay {W}{U}{B}{R}{G} rather than pay this spell's mana cost.",       # custo da propria carta
            'Whenever you cast a spell that has convoke, scry 2, then draw a card.',
            'Whenever this creature attacks, the next spell you cast this turn has convoke.',
            'When this creature enters, you may cast a spell from your hand without paying its mana cost.',
            'You may pay {0} rather than pay the equip cost of the first equip ability you activate each turn.',
            "{4}, {T}: Draw a card. For each mana in this ability's activation cost, you may tap an untapped "
            'creature you control rather than pay that mana. Activate only as a sorcery.',     # Heirloom Epic
            'Flying',
            'Green spells you cast cost {1} less to cast.',
        ):
            self.assertEqual(alt_cost_lines(text, True), [], text)

    def test_16_imposto_do_comandante(self):
        result = preview('{2}{U}', ['Island', 'Island', 'Island', 'Mountain', 'Mountain'], tax=2)
        self.assertEqual((result['cost']['tax'], result['cost']['final']), (2, '{4}{U}'))
        self.assertEqual(len(result['plan']['taps']), 5)

    def test_ajuste_manual_do_generico(self):
        names = ['Island', 'Island', 'Island', 'Island']
        self.assertEqual(preview('{2}{U}', names, request={'adjust': -1})['cost']['final'], '{1}{U}')
        self.assertEqual(preview('{2}{U}', names, request={'adjust': 1})['cost']['final'], '{3}{U}')
        self.assertEqual(preview('{2}{U}', names, request={'adjust': -9})['cost']['final'], '{U}')
        self.assertEqual(preview('{0}', [], request={'adjust': 0})['cost']['final'], '{0}')
        self.assertTrue(preview('{0}', [])['plan']['payable'])

    def test_fontes_escolhidas_a_mao(self):
        names = ['Island', 'Mountain', 'Ancient Tomb']
        result = preview('{2}', names, request={'sources': ['Ancient Tomb#1']})
        self.assertEqual(result['mode'], 'custom')
        self.assertEqual(tapped_names(result), ['Ancient Tomb'])
        self.assertEqual(result['plan']['life_loss'], 2)
        self.assertEqual(result['alternatives'], [])
        short = preview('{2}', names, request={'sources': ['Island#1']})
        self.assertFalse(short['plan']['payable'])
        self.assertEqual(short['plan']['missing'], ['{1}'])

    def test_opcao_escolhida_a_mao(self):
        river = source('Underground River')
        black = [i for i, option in enumerate(river.options) if option.mana == ('B',)][0]
        result = preview('{1}', [river], request={'sources': [river.id], 'choices': {river.id: black}})
        self.assertEqual(result['plan']['taps'][0]['mana'], ['B'])
        self.assertEqual(result['plan']['life_loss'], 1)
        # Sem pedir, o generico sai pela opcao sem dano
        self.assertEqual(preview('{1}', [river])['plan']['life_loss'], 0)

    def test_fonte_que_nao_entra_sozinha(self):
        elves = source('Llanowar Elves', auto=False, warn='entrou há pouco')
        result = preview('{G}', [elves])
        self.assertFalse(result['plan']['payable'])
        self.assertFalse(result['sources'][0]['auto'])
        chosen = preview('{G}', [elves], request={'sources': [elves.id]})
        self.assertTrue(chosen['plan']['payable'])
        self.assertEqual(chosen['plan']['taps'][0]['warn'], 'entrou há pouco')

    def test_generico_gasta_primeiro_o_que_serve_menos(self):
        # Achado do testador: no deck azul e branco, a Island fica; o Swamp e a torre de {C} pagam o generico
        names = ['Reliquary Tower', 'Island', 'Island', 'Swamp']
        result = preview('{2}', names, identity=('W', 'U'))
        self.assertEqual(tapped_names(result), ['Reliquary Tower', 'Swamp'])
        one = preview('{1}', names, identity=('W', 'U'))
        self.assertEqual(tapped_names(one), ['Swamp'])       # a torre ainda paga {C} de verdade
        # Quando a cor faz falta, ela sai da Island do mesmo jeito
        self.assertEqual(tapped_names(preview('{1}{U}', names, identity=('W', 'U'))), ['Island', 'Swamp'])
        # Sem identidade conhecida, toda cor conta igual (nenhuma e "de fora")
        swamp, island = source('Swamp'), source('Island')
        self.assertEqual(flexibility(swamp.options), flexibility(island.options))
        self.assertLess(flexibility(swamp.options, ('W', 'U')), flexibility(island.options, ('W', 'U')))
        self.assertEqual(flexibility(swamp.options, ()), flexibility(swamp.options))

    def test_mana_vault_fica_por_ultimo_e_avisa(self):
        result = preview('{3}', ['Mana Vault', 'Island', 'Island', 'Island'])
        self.assertEqual(tapped_names(result), ['Island', 'Island', 'Island'])
        self.assertEqual(tapped_names(result, result['alternatives'][0]['plan']), ['Mana Vault'])
        only = preview('{3}', ['Mana Vault'])
        self.assertTrue(only['plan']['payable'])
        self.assertTrue(any('não desvira' in text for text in only['plan']['effects']))
        self.assertEqual(only['plan']['life_loss'], 0)

    def test_mesmo_pedido_mesmo_plano(self):
        names = ['Island', 'Mountain', 'Command Tower', 'Sol Ring', 'City of Brass', 'Ancient Tomb']
        first = preview('{3}{U}{R}', names)
        second = preview('{3}{U}{R}', names)
        self.assertEqual(first['sig'], second['sig'])
        self.assertEqual(first['plan'], second['plan'])
        other = preview('{3}{U}{R}', names, request={'prefer': 'few'})
        if tapped_names(other) != tapped_names(first):
            self.assertNotEqual(first['sig'], other['sig'])

    def test_pedido_estranho_nao_derruba(self):
        junk = {'face': 'x', 'x': -5, 'adjust': 10 ** 9, 'phyrexian': ['a', 99, True], 'sources': [1, None, 'a', 'a'],
                'choices': {'a': 'b', 3: 1}, 'prefer': 7}
        cleaned = clean_request(junk)
        self.assertEqual(cleaned, {'face': 0, 'x': 0, 'adjust': 30, 'phyrexian': [], 'sources': ['a'],
                                   'choices': {}, 'prefer': 'safe', 'amounts': {}, 'extras': {}, 'delve': 0})
        self.assertEqual(clean_request(None)['sources'], None)
        result = preview('{1}', ['Island'], request=junk)
        self.assertEqual(result['invalid_sources'], ['a'])


class SolverLimitTests(SimpleTestCase):
    """Com dezenas de fontes a busca tem de terminar rapido (teto de nos)."""

    def many_sources(self):
        names = (['Forest'] * 6 + ['Island'] * 6 + ['Mountain'] * 5 + ['Swamp'] * 5 + ['Plains'] * 4
                 + ['Command Tower', 'City of Brass', 'Mana Confluence', 'Ancient Tomb', 'Sol Ring', 'Arcane Signet',
                    'Underground River', 'Talisman of Dominance', 'Gilded Lotus', 'Mana Vault', 'Watery Grave',
                    'Birds of Paradise', 'Llanowar Elves', 'Wastes'])
        self.assertEqual(len(names), 40)
        return names

    def test_quarenta_fontes_nao_travam(self):
        names = self.many_sources()
        for cost, request in (
            ('{X}{W}{U}{B}{R}{G}', {'x': 12}),
            ('{2/W}{2/U}{2/B}{2/R}{2/G}', {}),
            ('{W/U}{U/B}{B/R}{R/G}{G/W}{5}', {}),
            ('{15}', {}),
            ('{X}{X}{C}', {'x': 9}),
        ):
            # Tempo de processador deste processo: a maquina ocupada com outra coisa nao derruba o teste
            started = time.process_time()
            result = preview(cost, names, request=request)
            elapsed = time.process_time() - started
            self.assertTrue(result['plan']['payable'], cost)
            self.assertLess(elapsed, 3.0, '%s levou %.2fs' % (cost, elapsed))

    def test_teto_de_nos_e_respeitado(self):
        sources = [Source(id=str(n), choices=tuple(Choice(mana=(color,)) for color in C.COLORS), flex=50)
                   for n in range(40)]
        slots = [frozenset(color) for color in 'WUBRG' * 4] + [None] * 10
        solution = solve(slots, {}, sources, node_limit=200)
        self.assertTrue(solution.payable)
        self.assertLessEqual(solution.nodes, 200 + 50)
        self.assertEqual(len(solution.taps), 30)

    @staticmethod
    def distinct_sources(colors_list):
        # fontes todas diferentes (o dano muda de uma para a outra): o agrupamento nao ajuda a busca
        return [TableSource(id=str(n), name='T%d' % n, options=[Option(mana=(c,), damage=n % 3) for c in colors],
                            kind='land') for n, colors in enumerate(colors_list)]

    def assert_valid_payment(self, result, sources, cost):
        # cada simbolo do custo pago por uma fonte diferente, com uma mana que ela gera
        plan = result['plan']
        self.assertTrue(plan['payable'], cost)
        by_id = {item.id: item for item in sources}
        taps = [(tap['id'], tap['mana'][0]) for tap in plan['taps']]
        self.assertEqual(len({sid for sid, _ in taps}), len(taps))
        for sid, mana in taps:
            self.assertIn(mana, [option.mana[0] for option in by_id[sid].options])
        self.assertEqual(sorted(mana for _, mana in taps), sorted(cost.replace('{', '').replace('}', '')))

    def test_22_cor_escassa_e_resolvida_antes(self):
        # AUTOPAY-22: doze fontes diferentes e doze simbolos com cor. Na ordem W, U, B, R, G a busca
        # gastava as fontes de {G} com as outras cores e parava no teto dizendo "falta {G}".
        colors_list = ['GU', 'BRU', 'RW', 'UW', 'UW', 'G', 'GR', 'R', 'RUW', 'GRW', 'BG', 'U']
        cost = '{G}{W}{R}{G}{W}{G}{R}{R}{G}{G}{U}{R}'
        sources = self.distinct_sources(colors_list)
        self.assert_valid_payment(build_preview(spell(cost), {}, {}, sources), sources, cost)

    def test_22_busca_cortada_fecha_o_pagamento_por_emparelhamento(self):
        # Quinze fontes diferentes, quinze simbolos: a busca para no teto, mas o pagamento existe e sai
        # (valido; `exhaustive` falso avisa que pode nao ser o mais barato)
        colors_list = ['U', 'GR', 'BG', 'BG', 'G', 'RU', 'BG', 'RW', 'U', 'W', 'BGU', 'GR', 'GW', 'W', 'RU']
        cost = '{R}{R}{U}{U}{W}{G}{B}{B}{G}{G}{B}{W}{G}{G}{W}'
        sources = self.distinct_sources(colors_list)
        result = build_preview(spell(cost), {}, {}, sources, node_limit=300)
        self.assert_valid_payment(result, sources, cost)
        self.assertFalse(result['plan']['exhaustive'])
        for seed in range(60):
            rng = random.Random(seed)
            amount = rng.randint(12, 20)
            colors_list = [''.join(sorted(set(rng.choices('WUBRG', k=rng.choice([1, 2, 2, 3]))))) for _ in range(amount)]
            wanted = [rng.choice('WUBRG') for _ in range(rng.randint(amount - 4, amount))]
            cost = ''.join('{%s}' % color for color in wanted)
            sources = self.distinct_sources(colors_list)
            result = build_preview(spell(cost), {}, {}, sources, node_limit=300)
            # verdade: emparelhamento simbolo x fonte feito aqui, sem o motor
            owner = {}

            def place(index, seen):
                for number, colors in enumerate(colors_list):
                    if number in seen or wanted[index] not in colors:
                        continue
                    seen.add(number)
                    if number not in owner or place(owner[number], seen):
                        owner[number] = index
                        return True
                return False
            payable = all(place(index, set()) for index in range(len(wanted)))
            self.assertEqual(result['plan']['payable'], payable, (seed, cost, colors_list))
            if payable:
                self.assert_valid_payment(result, sources, cost)

    def test_22_busca_cortada_sem_plano_nao_e_exaustiva(self):
        # O teto corta antes de qualquer plano e o emparelhamento nao fecha (a fonte de duas manas so
        # conta uma vez nele): a resposta vem sem plano e com `exhaustive` falso, que e o que faz a
        # tela dizer "nao consegui calcular" em vez de "falta mana".
        sources = [Source(id='a', choices=(Choice(mana=('G', 'G')),), flex=1)]
        solution = solve([frozenset('G'), frozenset('G')], {}, sources, node_limit=1)
        self.assertFalse(solution.payable)
        self.assertFalse(solution.exhaustive)
        self.assertTrue(solve([frozenset('G'), frozenset('G')], {}, sources).payable)

    def test_quarenta_fontes_plano_sem_dano_quando_da(self):
        result = preview('{4}{U}{B}', self.many_sources())
        self.assertEqual(result['plan']['life_loss'], 0)
        # Gilded Lotus (tres de uma cor) + Sol Ring + um terreno; a Mana Vault fica guardada
        self.assertEqual(len(result['plan']['taps']), 3)
        self.assertNotIn('Mana Vault', tapped_names(result))


class SolverBruteForceTests(SimpleTestCase):
    """O resolvedor contra a forca bruta (todas as combinacoes de fontes) em casos pequenos sorteados.

    Sementes fixas: o teste e sempre o mesmo. Confere pagavel/impagavel e o melhor plano na ordem
    declarada ('safe': vida, consequencia, viradas, mana gerada; 'few': viradas, vida, consequencia,
    mana gerada).
    """
    KIT = (
        (('W',),), (('U',),), (('B',),), (('R',),), (('G',),), (('C',),),
        (('W',), ('U',)), (('B',), ('R',)), (('R',), ('G',)),          # terreno duplo
        (('R', 'G'),), (('W', 'U'),),                                   # terreno de retorno
        (('C', 'C'),),                                                  # Sol Ring
        tuple((color,) * 3 for color in 'WUBRG'),                       # Gilded Lotus
    )
    SLOTS = (('W',), ('U',), ('B',), ('R',), ('G',), ('C',), ('W', 'U'), ('R', 'G'), ('B', 'R'), ('R', 'W'), None, None, None)

    def case(self, seed):
        rng = random.Random(seed)
        slots = [rng.choice(self.SLOTS) for _ in range(rng.randint(1, 4))]
        if rng.random() < 0.6:      # vagas gemeas: foi onde o resolvedor errou
            twin = rng.choice([slot for slot in self.SLOTS if slot and len(slot) == 2])
            slots += [twin] * rng.randint(2, 3)
        slots = [frozenset(slot) if slot else None for slot in slots]
        sources = []
        for number in range(rng.randint(0, 5)):
            kind = rng.random()
            if kind < 0.12:       # City of Brass
                choices = tuple(Choice(mana=(color,), life=1) for color in 'WUBRG')
            elif kind < 0.2:      # Ancient Tomb
                choices = (Choice(mana=('C', 'C'), life=2),)
            elif kind < 0.26:     # Mana Vault
                choices = (Choice(mana=('C', 'C', 'C'), penalty=1),)
            else:
                choices = tuple(Choice(mana=mana) for mana in rng.choice(self.KIT))
            sources.append(Source(id=str(number), choices=choices, flex=len(choices)))
        pool = {mana: 0 for mana in C.TYPES}
        if rng.random() < 0.3:
            pool[rng.choice(C.TYPES)] += rng.randint(1, 2)
        return slots, pool, sources

    def covers(self, avail, colored, generic):
        if sum(avail.values()) < len(colored) + generic:
            return False
        if not colored:
            return True
        for mana in colored[0]:
            if avail[mana] > 0:
                avail[mana] -= 1
                found = self.covers(avail, colored[1:], generic)
                avail[mana] += 1
                if found:
                    return True
        return False

    def brute(self, slots, pool, sources):
        colored = [slot for slot in slots if slot is not None]
        generic = len(slots) - len(colored)
        safe = few = None
        for picks in itertools.product(*[(None,) + source.choices for source in sources]):
            avail = dict(pool)
            life = penalty = taps = made = 0
            for choice in picks:
                if choice is None:
                    continue
                taps += 1
                life += choice.life
                penalty += choice.penalty
                made += len(choice.mana)
                for mana in choice.mana:
                    avail[mana] += 1
            if not self.covers(avail, colored, generic):
                continue
            safe = min(safe or (life, penalty, taps, made), (life, penalty, taps, made))
            few = min(few or (taps, life, penalty, made), (taps, life, penalty, made))
        return safe, few

    def test_resolvedor_bate_com_a_forca_bruta(self):
        payable = 0
        for seed in range(1, 501):
            slots, pool, sources = self.case(seed)
            safe, few = self.brute(slots, pool, sources)
            for prefer, expected in (('safe', safe), ('few', few)):
                solution = solve(slots, pool, sources, prefer=prefer, node_limit=20000)
                label = 'semente %d (%s)' % (seed, prefer)
                self.assertTrue(solution.exhaustive, label)
                self.assertEqual(solution.payable, expected is not None, label)
                if expected is None:
                    continue
                made = sum(len(choice.mana) for _, choice in solution.taps)
                self.assertEqual(made, solution.generated, label)
                found = (solution.life, solution.penalty, len(solution.taps), made)
                if prefer == 'few':
                    found = (len(solution.taps), solution.life, solution.penalty, made)
                self.assertEqual(found, expected, label)
            payable += 1 if safe is not None else 0
        self.assertGreater(payable, 100)     # o sorteio tem de exercitar os dois lados
        self.assertLess(payable, 450)


class RegistryTests(SimpleTestCase):
    """Assistente de Jogo: cada modulo e ligado por conta propria; modulo inventado nao liga."""

    def test_so_o_auto_pay_pode_ser_ligado(self):
        # ASSISTENTES: habilidades, gatilhos e marcadores passaram a existir (antes, so o Auto-Pay)
        self.assertEqual(assist.AVAILABLE_KEYS, ('autopay', 'abilities', 'triggers', 'counters'))
        self.assertEqual(assist.MODULE_KEYS, ('autopay', 'abilities', 'triggers', 'counters'))
        self.assertEqual(assist.set_module({}, 'autopay', True), {'autopay': True})
        self.assertEqual(assist.set_module({'autopay': True}, 'triggers', True), {'autopay': True, 'triggers': True})
        self.assertIsNone(assist.set_module({}, 'inventado', True))

    def test_preferencia_gravada_e_limpa(self):
        self.assertEqual(assist.clean_assist({'autopay': True, 'lixo': 1, 'triggers': 'sim'}),
                         {'autopay': True, 'abilities': False, 'triggers': False, 'counters': False})
        self.assertEqual(assist.clean_assist('quebrado')['autopay'], True)       # ja vem ligado
        self.assertEqual(assist.clean_assist({'autopay': False})['autopay'], False)
        self.assertTrue(assist.is_enabled({'autopay': True}, 'autopay'))
        self.assertFalse(assist.is_enabled({'triggers': 1}, 'triggers'))
        self.assertTrue(assist.is_enabled({'triggers': True}, 'triggers'))   # ASSISTENTES
        self.assertFalse(assist.is_enabled({'triggers': True}, 'counters'))
        self.assertFalse(assist.is_enabled({'inventado': True}, 'inventado'))
        # Ligar um modulo nao apaga o que ja estava gravado dos outros
        self.assertEqual(assist.set_module({'autopay': True, 'x': 1}, 'autopay', False), {'autopay': False})
