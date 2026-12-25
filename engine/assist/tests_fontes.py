"""AUTOPAY: testes das fontes que dependem da mesa ou pedem mais do que virar (rodada 4).

Os textos vem de tests_cartas.py, copiados do banco de cartas. Sem `ctx['table']` nada disto
e reconhecido (quem nao conhece a mesa continua lendo so o basico): o primeiro teste garante.
A execucao na mesa (sacrificar, exilar da mao, cor escolhida) esta em realtime/tests_autopay_fontes.py.
"""
from django.test import SimpleTestCase

from engine.assist.costs import TYPES
from engine.assist.plan import TableSource, build_preview
from engine.assist.sources import (
    Option, count_on_table, read_activation_cost, read_card, read_hand_card, read_mana_bonus, spell_allows,
    spend_label,
)

from .tests_cartas import REAL

ANY = tuple(TYPES)


def entry(types='Creature', subtypes='', mine=True, creature=None, land_name=''):
    kinds = frozenset(types.split())
    return {'mine': mine, 'types': kinds, 'subtypes': frozenset(subtypes.split()), 'legendary': 'Legendary' in kinds,
            'creature': ('Creature' in kinds) if creature is None else creature, 'land_name': land_name,
            'changeling': False}


def read(name, **ctx):
    card = REAL[name]
    base = {'table': True, 'identity': (), 'lands': 0, 'land_types': (), 'field': [], 'me': {}}
    base.update(ctx)
    return read_card(name.split(' // ')[0], card['type_line'], card['text'], base)


def manas(name, **ctx):
    return sorted(''.join(option.mana) for option in read(name, **ctx).options)


class SemMesaNadaMudaTests(SimpleTestCase):
    def test_quem_nao_conhece_a_mesa_continua_sem_ler_estas_fontes(self):
        for name in ('Exotic Orchard', 'Reflecting Pool', 'Dimir Signet', 'Lotus Petal', 'Rugged Prairie',
                     "Gaea's Cradle", 'Cabal Coffers', 'Coldsteel Heart', 'Blood Pet', 'The Great Henge',
                     'Blazemire Verge', 'Nyx Lotus', 'Mox Opal'):
            card = REAL[name]
            found = read_card(name, card['type_line'], card['text'], {'identity': ('G',), 'lands': 9})
            for option in found.options:
                self.assertEqual((option.cost, option.after, option.no_tap, option.gain, option.unit),
                                 ((), '', False, 0, ()), name)
        # e o que ja era lido continua igual
        card = REAL['Ancient Tomb']
        option = read_card('Ancient Tomb', card['type_line'], card['text'], {}).options[0]
        self.assertEqual((option.mana, option.damage, option.pattern), (('C', 'C'), 2, 'fixo+dano'))


class FontesDaMesaTests(SimpleTestCase):
    def test_terreno_do_oponente(self):
        for name in ('Exotic Orchard', 'Fellwar Stone'):
            self.assertEqual(manas(name, opp_land_colors=('B', 'G')), ['B', 'G'], name)
            found = read(name)
            self.assertEqual((found.options, found.unknown), ([], []), name)   # lida; sem oponente com terreno, nada

    def test_reflecting_pool_gera_o_que_os_meus_terrenos_geram_inclusive_incolor(self):
        self.assertEqual(manas('Reflecting Pool', my_land_types=('U', 'C')), ['C', 'U'])
        self.assertEqual(manas('Reflecting Pool'), [])
        option = read('Horizon of Progress', my_land_types=('R',)).options[0]
        self.assertEqual((option.mana, option.life), (('R',), 1))

    def test_signet_tem_custo_de_ativacao(self):
        found = read('Dimir Signet')
        self.assertEqual(found.unknown, [])
        option, = found.options
        self.assertEqual((option.mana, option.cost, option.cost_text), (('U', 'B'), (ANY,), '{1}'))
        self.assertEqual(read('Darkwater Catacombs').options[0].cost_text, '{1}')

    def test_terreno_de_filtro(self):
        found = read('Rugged Prairie')
        self.assertEqual(found.unknown, [])
        by_mana = {''.join(option.mana): option for option in found.options}
        self.assertEqual(sorted(by_mana), ['C', 'RR', 'RW', 'WW'])
        self.assertEqual(by_mana['C'].cost, ())
        self.assertEqual((by_mana['RW'].cost, by_mana['RW'].cost_text), ((('R', 'W'),), '{R/W}'))

    def test_uma_mana_de_qualquer_cor_pagando_um(self):
        for name in ('Talon Gates of Madara', 'Prismatic Lens'):
            options = [option for option in read(name).options if option.cost]
            self.assertEqual(sorted(''.join(option.mana) for option in options), ['B', 'G', 'R', 'U', 'W'], name)
            self.assertTrue(all(option.cost_text == '{1}' for option in options))
        # com a frase a mais sobre os marcadores do comandante a linha nao casa: continua com o jogador
        self.assertTrue(read('Opal Palace', identity=('G', 'W')).unknown)

    def test_verge_so_com_um_dos_dois_tipos(self):
        self.assertEqual(manas('Blazemire Verge'), ['B'])
        self.assertEqual(manas('Blazemire Verge', land_types=('Mountain',)), ['B', 'R'])
        self.assertEqual(manas('Blazemire Verge', land_types=('Swamp',)), ['B', 'R'])
        self.assertEqual(manas('Blazemire Verge', land_types=('Forest',)), ['B'])
        self.assertEqual(read('Blazemire Verge').unknown, [])

    def test_terrenos_de_urza(self):
        alone = [entry('Land', "Urza's Tower", land_name="Urza's Tower")]
        self.assertEqual(manas("Urza's Tower", field=alone), ['C'])
        tron = alone + [entry('Land', "Urza's Mine", land_name="Urza's Mine"),
                        entry('Land', "Urza's Power-Plant", land_name="Urza's Power-Plant")]
        self.assertEqual(manas("Urza's Tower", field=tron), ['CCC'])
        self.assertEqual(manas("Urza's Mine", field=tron), ['CC'])
        self.assertEqual(manas("Urza's Power Plant", field=tron), ['CC'])
        theirs = alone + [entry('Land', "Urza's Mine", mine=False, land_name="Urza's Mine"),
                          entry('Land', "Urza's Power-Plant", mine=False, land_name="Urza's Power-Plant")]
        self.assertEqual(manas("Urza's Tower", field=theirs), ['C'])     # os do oponente nao contam

    def test_para_cada_criatura_elfo_e_pantano(self):
        field = [entry('Creature', 'Elf Druid'), entry('Creature', 'Elf Warrior'), entry('Creature', 'Human'),
                 entry('Creature', 'Elf', mine=False), entry('Artifact'), entry('Enchantment Creature', 'God', creature=False)]
        cradle = read("Gaea's Cradle", field=field).options[0]
        self.assertEqual((cradle.mana, cradle.unit, cradle.count, cradle.count_note),
                         (('G',) * 3, ('G',), 3, '3 criaturas suas'))
        self.assertEqual(manas('Circle of Dreams Druid', field=field), ['GGG'])
        self.assertEqual(manas('Elvish Archdruid', field=field), ['GG'])       # so os meus
        self.assertEqual(manas('Priest of Titania', field=field), ['GGG'])     # os da mesa inteira
        coffers = read('Cabal Coffers', basic_counts={'Swamp': 4}).options[0]
        self.assertEqual((coffers.mana, coffers.cost_text, coffers.count_note), (('B',) * 4, '{2}', '4 Swamp seus'))
        stronghold = read('Cabal Stronghold', basic_counts={'Swamp': 4}, basic_only={'Swamp': 2})
        self.assertEqual([(option.mana, option.cost_text) for option in stronghold.options if option.cost],
                         [(('B', 'B'), '{3}')])

    def test_contagem_zero_fica_a_espera_do_jogador_e_a_quantidade_pode_ser_informada(self):
        cradle = read("Gaea's Cradle").options[0]
        self.assertEqual((cradle.mana, cradle.unit, cradle.count), ((), ('G',), 0))
        told = read("Gaea's Cradle", me={'amount': 5}).options[0]
        self.assertEqual((told.mana, told.count, told.count_note), (('G',) * 5, 5, 'quantidade informada por você: 5'))

    def test_frase_de_contagem_desconhecida_nao_e_adivinhada(self):
        self.assertIsNone(count_on_table('creature you control with defender', {}))
        self.assertIsNone(count_on_table('black creature card in your graveyard', {}))
        for name in ('Overgrown Battlement', 'Howlsquad Heavy', 'Selvala, Heart of the Wilds', 'Bloom Tender'):
            found = read(name, field=[entry()])
            self.assertEqual(found.options, [], name)
            self.assertTrue(found.unknown, name)

    def test_marcadores_da_propria_carta(self):
        self.assertEqual(manas('Everflowing Chalice', me={'counters': {'charge': 3}}), ['CCC'])
        self.assertEqual(manas('Gyre Sage', me={'counters': {'+1/+1': 2}}), ['GG'])
        self.assertEqual(manas('Astral Cornucopia', me={'counters': {'charge': 2}}), ['BB', 'GG', 'RR', 'UU', 'WW'])

    def test_devocao(self):
        self.assertEqual(manas('Nyx Lotus', devotion={'G': 3, 'W': 1, 'U': 0}), ['GGG', 'W'])
        nykthos = [option for option in read('Nykthos, Shrine to Nyx', devotion={'G': 4}).options if option.cost]
        self.assertEqual([(option.mana, option.cost_text) for option in nykthos], [(('G',) * 4, '{2}')])
        self.assertEqual(read('Nykthos, Shrine to Nyx').unknown, [])

    def test_contagem_de_uma_cor_qualquer_e_poder(self):
        field = [entry('Enchantment'), entry('Enchantment Creature', 'Dryad')]
        self.assertEqual(manas('Sanctum Weaver', field=field), ['BB', 'GG', 'RR', 'UU', 'WW'])
        kami = read('Kami of Whispered Hopes', me={'power': 4}).options
        self.assertEqual(sorted(''.join(option.mana) for option in kami), ['BBBB', 'GGGG', 'RRRR', 'UUUU', 'WWWW'])
        self.assertTrue(all(option.explicit for option in kami))      # poder: a mesa so ve o impresso e os marcadores
        marwyn = read('Marwyn, the Nurturer', me={'power': 3}).options[0]
        self.assertEqual((marwyn.mana, marwyn.explicit), (('G', 'G', 'G'), True))
        self.assertEqual(read('Marwyn, the Nurturer', me={'power': None}).options, [])

    def test_cor_escolhida(self):
        for name in ('Coldsteel Heart', 'Heraldic Banner', 'Uncharted Haven'):
            found = read(name)
            self.assertEqual((found.options, found.unknown, found.needs_color), ([], [], True), name)
            found = read(name, me={'chosen': 'R'})
            self.assertEqual(([option.mana for option in found.options], found.needs_color), ([('R',)], False), name)

    def test_sacrificar_a_propria_carta(self):
        petal = read('Lotus Petal').options
        self.assertEqual(len(petal), 5)
        self.assertTrue(all(option.after == 'sacrifice' and option.explicit and not option.no_tap for option in petal))
        pet, = read('Blood Pet').options
        self.assertEqual((pet.mana, pet.after, pet.no_tap, pet.explicit), (('B',), 'sacrifice', True, True))
        vein = {''.join(option.mana): option for option in read('Crystal Vein').options}
        self.assertEqual((vein['C'].after, vein['CC'].after), ('', 'sacrifice'))
        wall = read('Tinder Wall').options
        self.assertEqual([(option.mana, option.after) for option in wall], [(('R', 'R'), 'sacrifice')])
        token = read_card('Treasure', 'Artifact Token', '{T}, Sacrifice this artifact: Add one mana of any color.',
                          {'table': True})
        self.assertEqual(len(token.options), 5)

    def test_sacrificar_OUTRA_coisa_e_custo_sem_limite_ficam_com_o_jogador(self):
        for name in ("Ashnod's Altar", 'Phyrexian Altar', 'Springleaf Drum', 'Treasonous Ogre', "Lion's Eye Diamond",
                     'Master of Dark Rites', 'Chrome Mox', 'Gemstone Caverns', 'Muraganda Raceway', 'Fanatic of Rhonas',
                     'Castle Garenbrig', 'Great Hall of the Citadel', 'Throne of Eldraine', 'Mirrex'):
            found = read(name, field=[entry(), entry('Artifact')], me={'power': 5, 'chosen': 'G'})
            self.assertTrue(found.unknown, name)
            self.assertFalse([option for option in found.options if option.cost or option.after or option.unit], name)
        self.assertIsNone(read_activation_cost('{T}, Sacrifice a creature'))
        self.assertIsNone(read_activation_cost('Pay 3 life'))
        self.assertIsNone(read_activation_cost('{X}, {T}'))
        self.assertEqual(read_activation_cost('{2}{G}{G}, {T}')['mana'], (ANY, ANY, ('G',), ('G',)))

    def test_vida_ganha_junto_com_a_mana(self):
        henge = [option for option in read('The Great Henge').options]
        self.assertEqual([(option.mana, option.gain) for option in henge], [(('G', 'G'), 2)])
        self.assertEqual(read('Pristine Talisman').options[0].gain, 1)

    def test_so_ativa_se_controlar(self):
        artifacts = [entry('Artifact'), entry('Artifact'), entry('Artifact Creature', 'Golem')]
        self.assertEqual(manas('Mox Opal', field=artifacts), ['B', 'G', 'R', 'U', 'W'])
        self.assertEqual(manas('Mox Opal', field=artifacts[:2]), [])
        self.assertEqual(read('Mox Opal', field=artifacts[:2]).unknown, [])
        spire = read('Spire of Industry', field=artifacts[:1])
        self.assertEqual(sorted((''.join(option.mana), option.life) for option in spire.options),
                         [('B', 1), ('C', 0), ('G', 1), ('R', 1), ('U', 1), ('W', 1)])
        self.assertEqual(manas('Spire of Industry'), ['C'])
        self.assertEqual(manas('Mox Jasper', field=[entry('Creature', 'Dragon')]), ['B', 'G', 'R', 'U', 'W'])
        self.assertEqual(manas('Mox Jasper', field=[entry('Creature', 'Dragon', mine=False)]), [])

    def test_restricao_de_uso_conferida_contra_a_carta(self):
        def spend(name, **ctx):
            return {option.spend for option in read(name, **ctx).options if option.spend}
        self.assertEqual(spend('Shrine of the Forsaken Gods', lands=7), {'colorless'})
        self.assertEqual(spend('Eldrazi Temple'), {'colorless+sub:Eldrazi'})
        self.assertEqual(spend('Delighted Halfling'), {'legendary'})
        self.assertEqual(spend('Haven of the Spirit Dragon'), {'creature+sub:Dragon'})
        self.assertEqual(spend('Giada, Font of Hope'), {'sub:Angel'})
        self.assertEqual(spend('Codsworth, Handy Helper'), {'sub:Aura|Equipment'})
        self.assertEqual(spend('Tablet of Discovery'), {'instant_sorcery'})
        self.assertEqual(spend('Gwenna, Eyes of Gaea'), {'creature'})
        self.assertEqual(spend('Voldaren Estate'), {'sub:Vampire'})
        self.assertEqual(len(read('Gwenna, Eyes of Gaea').options), 15)      # duas manas em qualquer combinacao
        self.assertEqual(manas('Relic of Sauron'), ['BB', 'BR', 'RR', 'UB', 'UR', 'UU'])
        # contra a carta que esta sendo paga
        self.assertTrue(spell_allows('colorless', 'Artifact Creature \u2014 Golem', ()))
        self.assertFalse(spell_allows('colorless', 'Creature \u2014 Elf', ('G',)))
        self.assertTrue(spell_allows('colorless+sub:Eldrazi', 'Creature \u2014 Eldrazi', ()))
        self.assertFalse(spell_allows('colorless+sub:Eldrazi', 'Artifact', ()))
        self.assertTrue(spell_allows('creature+sub:Dragon', 'Legendary Creature \u2014 Elder Dragon', ('R',)))
        self.assertFalse(spell_allows('creature+sub:Dragon', 'Sorcery', ('R',)))
        self.assertTrue(spell_allows('sub:Aura|Equipment', 'Artifact \u2014 Equipment', ()))
        self.assertFalse(spell_allows('sub:Aura|Equipment', 'Artifact', ()))
        # custo de habilidade nunca aceita mana restrita a magicas
        for kind in ('colorless', 'noncreature', 'creature', 'sub:Dragon'):
            self.assertFalse(spell_allows(kind, 'Ability', ()), kind)
        self.assertEqual(spend_label('colorless+sub:Eldrazi'), 'só para mágicas incolores, do tipo Eldrazi')
        self.assertEqual(spend_label('creature'), 'só para mágicas de criatura')

    def test_avisos_de_mana_que_dispara_algo(self):
        orb, = read('Carnelian Orb of Dragonkind').options
        self.assertEqual((orb.mana, orb.spend), (('R',), ''))
        self.assertTrue(any('Dragão' in note for note in orb.notes))
        boseiju = [option for option in read('Boseiju, Who Shelters All').options if option.life]
        self.assertEqual([(option.mana, option.life) for option in boseiju], [(('C',), 2)])
        goggles, = read("Pyromancer's Goggles").options
        self.assertTrue(any('copiada' in note for note in goggles.notes))

    def test_mana_que_sai_da_mao(self):
        for name, mana in (('Simian Spirit Guide', ('R',)), ('Elvish Spirit Guide', ('G',))):
            option, = read_hand_card(REAL[name]['text'])
            self.assertEqual((option.mana, option.after, option.no_tap, option.explicit), (mana, 'exile', True, True))
        self.assertEqual(read_hand_card(REAL['Llanowar Elves']['text']), [])

    def test_mana_a_mais_ao_virar(self):
        def bonus(name, line=1):
            return read_card(name, REAL[name]['type_line'], REAL[name]['text'].split('\n')[line], {}).grants[0]
        self.assertEqual(bonus("Mirari's Wake"), ('bonus_same', ('land', 'you')))
        self.assertEqual(bonus('Zendikar Resurgent', 0), ('bonus_same', ('land', 'you')))   # com texto de lembrete
        self.assertEqual(bonus('Vorinclex, Voice of Hunger'), ('bonus_same', ('land', 'you')))
        self.assertEqual(bonus('Dictate of Karametra'), ('bonus_same', ('land', 'all')))
        self.assertEqual(bonus('Kinnan, Bonder Prodigy', 0), ('bonus_same', ('nonland', 'you')))
        self.assertEqual(bonus('Mana Reflection', 0), ('multiply', 2))
        self.assertEqual(bonus('Nyxbloom Ancient'), ('multiply', 3))
        self.assertEqual(bonus('Crypt Ghast'), ('bonus_basic', ('Swamp', ('B',))))
        self.assertEqual(bonus('Badgermole Cub'), ('bonus_creature', ('G',)))
        self.assertEqual(bonus('Wild Growth'), ('aura_bonus', ('land', ('fixed', ('G',)))))
        self.assertEqual(bonus('Overgrowth'), ('aura_bonus', ('land', ('fixed', ('G', 'G')))))
        self.assertEqual(bonus('Utopia Sprawl', 2), ('aura_bonus', ('Forest', ('chosen', 1))))
        self.assertEqual(bonus('Fertile Ground'), ('aura_bonus', ('land', ('any', 1))))
        self.assertEqual(bonus("Dawn's Reflection"), ('aura_bonus', ('land', ('any', 2))))
        self.assertEqual(bonus('Cryptolith Rite', 0), ('creatures_any_color', None))
        # o que nao e essa frase exata continua so como aviso (Caged Sun: depende da cor escolhida e do tipo de mana)
        self.assertIsNone(read_mana_bonus(REAL['Caged Sun']['text'].split('\n')[2]))
        found = read_card('Caged Sun', 'Artifact', REAL['Caged Sun']['text'], {})
        self.assertIn(('unknown_effect', None), found.grants)


def source(sid, *options, **extra):
    return TableSource(id=sid, name=extra.pop('name', sid), options=list(options), **extra)


def land(sid, mana):
    return source(sid, Option(mana=(mana,)), kind='land')


def signet(sid, mana=('U', 'B')):
    return source(sid, Option(mana=tuple(mana), cost=(ANY,), notes=('custa {1} para ativar',)), kind='artifact')


def spell(cost, type_line='Sorcery', colors=()):
    from engine.assist.costs import Face
    return {'object_id': 'spell', 'name': 'Magia', 'faces': [Face(0, 'Magia', cost, type_line)], 'colors': [colors],
            'notes': [[]], 'tax': 0}


def plan_of(cost, sources, request=None, pool=None, steps=True, **extra):
    return build_preview(spell(cost, **extra), request or {}, pool or {}, sources, steps=steps)


def taps(preview):
    return [(tap['id'], ''.join(tap['mana'])) for tap in preview['plan']['taps']]


class CustoDeAtivacaoTests(SimpleTestCase):
    """Fonte que cobra mana para gerar mana: o plano so vale se der para ATIVAR antes de gerar."""

    def test_signet_precisa_de_uma_mana_de_fora(self):
        alone = plan_of('{U}', [signet('s')])
        self.assertFalse(alone['plan']['payable'])        # sozinho, o Signet nao gera nada
        with_land = plan_of('{U}{B}', [signet('s'), land('f', 'G')])
        self.assertTrue(with_land['plan']['payable'])
        self.assertEqual(taps(with_land), [('s', 'UB'), ('f', 'G')])
        self.assertEqual(with_land['plan']['taps'][0]['cost'], '{1}')
        self.assertEqual(with_land['plan']['pool_after'], {mana: 0 for mana in TYPES})

    def test_dois_signets_nao_se_pagam_um_ao_outro(self):
        both = plan_of('{1}', [signet('a'), signet('b')])
        self.assertFalse(both['plan']['payable'])
        chain = plan_of('{U}{B}{1}', [land('i', 'U'), signet('a'), signet('b', ('U', 'R'))])
        self.assertTrue(chain['plan']['payable'])         # Ilha paga um, a mana dele paga o outro
        self.assertEqual(len(chain['plan']['taps']), 3)

    def test_signet_fica_em_pe_quando_os_terrenos_ja_pagam(self):
        result = plan_of('{1}{G}', [land('f1', 'G'), land('f2', 'G'), signet('s')])
        self.assertEqual(taps(result), [('f1', 'G'), ('f2', 'G')])

    def test_signet_da_a_cor_que_falta_e_a_sobra_vai_para_a_reserva(self):
        result = plan_of('{B}', [land('f', 'G'), signet('s')])
        self.assertTrue(result['plan']['payable'])
        self.assertEqual(taps(result), [('f', 'G'), ('s', 'UB')])
        self.assertEqual(result['plan']['leftover'], {'U': 1})
        self.assertEqual(result['plan']['pool_after']['U'], 1)
        self.assertIn('Sobra {U}: fica na sua reserva.', result['plan']['effects'])

    def test_reserva_paga_a_ativacao(self):
        result = plan_of('{U}{B}', [signet('s')], pool={'G': 1})
        self.assertTrue(result['plan']['payable'])
        self.assertEqual(result['plan']['pool_used'], {'G': 1})
        self.assertEqual(result['plan']['pool_after'], {mana: 0 for mana in TYPES})

    def test_mana_de_uso_restrito_nao_paga_a_ativacao(self):
        cavern = source('c', Option(mana=('G',), spend='creature'), kind='land')
        result = plan_of('{U}', [cavern, signet('s')], type_line='Creature \u2014 Elf')
        self.assertFalse(result['plan']['payable'])       # a mana so para criatura nao ativa o Signet
        fine = plan_of('{U}{1}', [cavern, land('f', 'G'), signet('s')], type_line='Creature \u2014 Elf')
        self.assertTrue(fine['plan']['payable'])

    def test_terreno_de_filtro_so_com_a_cor_certa_para_ativar(self):
        def heath(sid='h'):
            cost = (('W', 'B'),)
            return source(sid, Option(mana=('C',)), Option(mana=('W', 'W'), cost=cost), Option(mana=('W', 'B'), cost=cost),
                          Option(mana=('B', 'B'), cost=cost), kind='land')
        self.assertFalse(plan_of('{W}', [heath(), land('f', 'G')])['plan']['payable'])    # Floresta nao paga {W/B}
        paid = plan_of('{W}{W}', [heath(), land('p', 'W')])
        self.assertTrue(paid['plan']['payable'])
        self.assertEqual(taps(paid), [('h', 'WW'), ('p', 'W')])
        self.assertEqual(paid['plan']['taps'][0]['cost'], '{W/B}')
        black = plan_of('{B}{B}', [heath(), land('p', 'W')])
        self.assertEqual(taps(black), [('h', 'BB'), ('p', 'W')])
        generic = plan_of('{2}', [heath(), land('f', 'G')])
        self.assertEqual(taps(generic), [('h', 'C'), ('f', 'G')])     # sem precisar, usa o {C} sem custo

    def test_cabal_coffers_gera_mais_do_que_custa(self):
        coffers = source('c', Option(mana=('B',) * 5, cost=(ANY, ANY), unit=('B',), count=5, count_note='5 Swamp seus'),
                         kind='land')
        swamps = [land('s%d' % index, 'B') for index in range(5)]
        result = plan_of('{5}{B}{B}', swamps + [coffers])
        self.assertTrue(result['plan']['payable'])
        self.assertEqual(len(result['plan']['taps']), 5)       # 2 pantanos pagam o Coffers, 5 pretas, mais 2 pantanos
        self.assertIn('c', [tap['id'] for tap in result['plan']['taps']])
        entry_ = [item for item in result['sources'] if item['id'] == 'c'][0]
        self.assertEqual(entry_['count'], {'amount': 5, 'note': '5 Swamp seus', 'by_hand': False})

    def test_escolha_a_dedo_de_um_signet_sem_mana_para_ativar_diz_o_que_falta(self):
        result = plan_of('{U}', [signet('s')], request={'sources': ['s']})
        self.assertFalse(result['plan']['payable'])
        self.assertEqual(result['plan']['missing'], ['{1}'])

    def test_mesmo_pedido_mesma_assinatura(self):
        table = [land('f', 'G'), land('i', 'U'), signet('s'), signet('t', ('B', 'R'))]
        first = plan_of('{U}{B}{R}', table)
        again = plan_of('{U}{B}{R}', table)
        self.assertTrue(first['plan']['payable'])
        self.assertEqual(first['sig'], again['sig'])


class PassosAlemDeVirarTests(SimpleTestCase):
    def treasure(self, sid='t', explicit=False):
        return source(sid, *[Option(mana=(color,), after='sacrifice', penalty=3, explicit=explicit,
                                    notes=('a própria carta é sacrificada',)) for color in 'WUBRG'], kind='artifact',
                      name='Treasure')

    def test_quem_nao_executa_os_passos_nao_recebe_a_fonte(self):
        result = plan_of('{1}', [self.treasure()], steps=False)
        self.assertFalse(result['plan']['payable'])
        self.assertEqual(result['sources'][0]['options'], [])
        self.assertIn('à mão', result['sources'][0]['blocked'])

    def test_tesouro_so_entra_quando_os_terrenos_nao_pagam(self):
        lands = [land('f1', 'G'), land('f2', 'G')]
        self.assertEqual(taps(plan_of('{1}{G}', lands + [self.treasure()])), [('f1', 'G'), ('f2', 'G')])
        short = plan_of('{2}{G}', lands + [self.treasure()])
        self.assertTrue(short['plan']['payable'])
        tap = [item for item in short['plan']['taps'] if item['id'] == 't'][0]
        self.assertEqual((tap['after'], tap['no_tap']), ('sacrifice', False))
        blue = plan_of('{U}', lands + [self.treasure()])
        self.assertEqual(taps(blue), [('t', 'U')])

    def test_o_que_tem_valor_so_por_escolha_e_a_tela_oferece(self):
        pet = source('pet', Option(mana=('B',), after='sacrifice', no_tap=True, explicit=True, penalty=3), kind='creature',
                     name='Blood Pet')
        guide = source('guide', Option(mana=('R',), after='exile', no_tap=True, explicit=True, penalty=3), kind='hand',
                       zone='hand', auto=False, name='Simian Spirit Guide')
        result = plan_of('{1}{G}', [land('f', 'G'), pet, guide])
        self.assertFalse(result['plan']['payable'])
        self.assertEqual(taps(result), [('f', 'G')])
        offer = result['offer']
        self.assertEqual(len(offer['extra']), 1)
        chosen = plan_of('{1}{G}', [land('f', 'G'), pet, guide],
                         request={'sources': offer['sources'], 'choices': offer['choices']})
        self.assertTrue(chosen['plan']['payable'])
        self.assertEqual(len(chosen['plan']['taps']), 2)
        both = plan_of('{B}{R}', [pet, guide], request={'sources': ['pet', 'guide']})
        self.assertTrue(both['plan']['payable'])
        self.assertEqual([(tap['id'], tap['after'], tap['zone']) for tap in both['plan']['taps']],
                         [('pet', 'sacrifice', 'battlefield'), ('guide', 'exile', 'hand')])

    def test_sem_oferta_quando_nem_com_tudo_fecha(self):
        result = plan_of('{5}', [land('f', 'G'), self.treasure(explicit=True)])
        self.assertFalse(result['plan']['payable'])
        self.assertNotIn('offer', result)

    def test_vida_ganha_aparece_no_plano(self):
        henge = source('h', Option(mana=('G', 'G'), gain=2), kind='artifact', name='The Great Henge')
        result = plan_of('{G}{G}', [henge])
        self.assertEqual((result['plan']['life_gain'], result['plan']['life_loss']), (2, 0))
        self.assertIn('Você ganha 2 de vida.', result['plan']['effects'])

    def test_fonte_com_contagem_zero_nao_entra_e_diz_por_que(self):
        cradle = source('c', Option(mana=(), unit=('G',), count=0, count_note='0 criaturas suas'), kind='land')
        result = plan_of('{G}', [cradle])
        self.assertFalse(result['plan']['payable'])
        self.assertIn('0 criaturas suas', result['sources'][0]['blocked'])
        self.assertEqual(result['sources'][0]['count']['amount'], 0)

    def test_fonte_esperando_a_cor_escolhida(self):
        heart = source('h', kind='artifact', needs_color=True, auto=False)
        result = plan_of('{1}', [heart])
        self.assertEqual((result['sources'][0]['needs_color'], result['sources'][0]['blocked']),
                         (True, 'diga a cor escolhida para esta carta'))
