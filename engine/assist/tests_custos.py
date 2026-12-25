"""AUTOPAY: testes dos custos que o jogador escolhe e dos que a mesa desconta (rodada 4).

Textos Oracle em tests_cartas.py, copiados do banco. A parte que depende da partida gravada esta
em realtime/tests_autopay_custos.py.
"""
from django.test import SimpleTestCase

from . import costs as C
from .plan import build_preview
from .sources import Option
from .table import cost_reducers
from .tests_cartas import REAL
from .tests_fontes import land, source


def options(name):
    return {o.key: (o.kind, o.cost, o.repeat, o.zone) for o in C.cost_options(REAL[name]['text'], REAL[name]['mana_cost'])}


def preview(name, sources=(), zone='hand', request=None, **extra):
    data = REAL[name]
    faces = C.spell_faces(name, data['mana_cost'], data['type_line'])
    spell = {'object_id': 'obj', 'name': name, 'faces': faces, 'colors': [data['colors'].split(',')], 'notes': [[]],
             'tax': 0, 'zone': zone, 'options': [C.cost_options(data['text'], data['mana_cost'])]}
    spell.update(extra)
    return build_preview(spell, request or {}, {}, list(sources), steps=True)


class OpcoesDeCustoTests(SimpleTestCase):
    def test_o_que_cada_carta_oferece(self):
        self.assertEqual(options('Cyclonic Rift'), {'overload': ('alt', '{6}{U}', False, '')})
        self.assertEqual(options('Tear Asunder'), {'kicker': ('add', '{1}{B}', False, '')})
        self.assertEqual(options('Archangel of Wrath'), {'kicker': ('add', '{B}', False, ''), 'kicker2': ('add', '{R}', False, '')})
        self.assertEqual(options('Everflowing Chalice'), {'multikicker': ('add', '{2}', True, '')})
        self.assertEqual(options('Faithless Looting'), {'flashback': ('alt', '{2}{R}', False, 'graveyard')})
        self.assertEqual(options("Uro, Titan of Nature's Wrath"), {'escape': ('alt', '{G}{G}{U}{U}', False, 'graveyard')})
        self.assertEqual(options('Quasiduplicate'), {'jump-start': ('alt', '{1}{U}{U}', False, 'graveyard')})
        self.assertEqual(options('Fierce Guardianship'), {'free': ('alt', '', False, '')})
        self.assertEqual(options('Force of Will'), {'rather': ('alt', '', False, '')})
        self.assertEqual(options('Steel Seraph'), {'prototype': ('alt', '{1}{W}{W}', False, '')})
        self.assertEqual({key: value[1] for key, value in options('Three Steps Ahead').items()},
                         {'spree1': '{1}{U}', 'spree2': '{3}', 'spree3': '{2}'})
        for name in ('Grizzly Bears', "Rishkar's Expertise", 'Blasphemous Act', 'Treasure Cruise'):
            self.assertEqual(options(name), {}, name)

    def test_o_que_nao_e_mana_fica_dito(self):
        def note(name):
            return C.cost_options(REAL[name]['text'], REAL[name]['mana_cost'])[0].note
        self.assertIn('exile a blue card from your hand', note('Force of Will'))
        self.assertEqual(note('Snuff Out'), 'à mão: pay 4 life; só se: you control a Swamp')
        self.assertIn('Sacrifice three creatures', note('Dread Return'))

    def test_frase_sobre_outras_magicas_nao_e_custo_alternativo_desta(self):
        self.assertEqual(C.cost_notes(REAL["Rishkar's Expertise"]['text']), [])
        self.assertEqual([item['kind'] for item in C.cost_notes(REAL['Force of Will']['text'])], ['alternative'])


class PagarComOpcaoTests(SimpleTestCase):
    def lands(self, *colors):
        return [land('%s%d' % (color, index), color) for index, color in enumerate(colors)]

    def test_kicker_soma_e_desliga(self):
        lands = self.lands('G', 'G', 'B', 'G')
        plain = preview('Tear Asunder', lands)
        self.assertEqual((plain['cost']['final'], len(plain['plan']['taps'])), ('{1}{G}', 2))
        kicked = preview('Tear Asunder', lands, request={'extras': {'kicker': 1}})
        self.assertEqual((kicked['cost']['final'], kicked['plan']['payable']), ('{2}{G}{B}', True))
        self.assertEqual(kicked['cost']['chosen'], ['Kicker'])
        self.assertNotEqual(plain['sig'], kicked['sig'])
        self.assertFalse(preview('Tear Asunder', self.lands('G', 'G', 'G', 'G'), request={'extras': {'kicker': 1}})['plan']['payable'])

    def test_multikicker_repete_e_kicker_nao(self):
        chalice = preview('Everflowing Chalice', self.lands(*'GGGG'), request={'extras': {'multikicker': 2}})
        self.assertEqual((chalice['cost']['final'], chalice['cost']['chosen']), ('{4}', ['Multikicker ×2']))
        self.assertEqual(preview('Tear Asunder', request={'extras': {'kicker': 5}})['request']['extras'], {'kicker': 1})

    def test_spree_pede_pelo_menos_um_modo(self):
        lands = self.lands(*'UUU')
        none = preview('Three Steps Ahead', lands)
        self.assertEqual((none['plan']['payable'], none['cost']['needs_mode'], 'offer' in none), (False, True, False))
        one = preview('Three Steps Ahead', lands, request={'extras': {'spree3': 1}})
        self.assertEqual((one['plan']['payable'], one['cost']['needs_mode'], one['cost']['final']), (True, False, '{2}{U}'))

    def test_alternativo_troca_o_custo(self):
        rift = preview('Cyclonic Rift', self.lands(*'UUUUUUU'), request={'extras': {'overload': 1}})
        self.assertEqual((rift['cost']['final'], rift['plan']['payable']), ('{6}{U}', True))

    def test_de_graca_so_com_o_comandante(self):
        asked = {'extras': {'free': 1}}
        no = preview('Fierce Guardianship', request=asked)
        self.assertEqual((no['cost']['final'], no['request']['extras'], no['cost']['options'][0]['off']),
                         ('{2}{U}', {}, 'você não controla um comandante'))
        yes = preview('Fierce Guardianship', request=asked, has_commander=True)
        self.assertEqual((yes['cost']['final'], yes['plan']['payable'], yes['plan']['taps']), ('{0}', True, []))

    def test_do_cemiterio_so_pelo_custo_que_permite(self):
        looting = preview('Faithless Looting', self.lands(*'RRR'), zone='graveyard')
        self.assertEqual((looting['cost']['final'], looting['cost']['alt']), ('{2}{R}', 'flashback'))
        self.assertEqual(preview('Faithless Looting', self.lands(*'RRR'))['cost']['final'], '{R}')   # da mao, o normal
        self.assertEqual(preview('Faithless Looting', self.lands(*'RRR'), request={'extras': {'flashback': 1}})['cost']['final'], '{R}')
        self.assertEqual(preview('Grizzly Bears', zone='graveyard')['manual']['code'], 'zone')

    def test_bestow_nao_e_criatura_para_mana_restrita(self):
        only = source('cave', Option(mana=('G',), spend='creature'), kind='land')
        lands = self.lands('G') + [only]
        faces = {'bestow': ('Enchantment \u2014 Aura', ['G'])}
        self.assertTrue(preview('Springheart Nantuko', lands, alt_faces=faces)['plan']['payable'])
        self.assertFalse(preview('Springheart Nantuko', lands, request={'extras': {'bestow': 1}}, alt_faces=faces)['plan']['payable'])

    def test_delve_paga_so_o_generico(self):
        cruise = preview('Treasure Cruise', self.lands('U'), request={'delve': 30}, delve=12)
        self.assertEqual((cruise['cost']['delve'], cruise['cost']['final'], cruise['plan']['payable']),
                         ({'value': 7, 'max': 7}, '{U}', True))
        self.assertIn('exile 7 cartas', cruise['cost']['todo'][0]['text'])


class RedutoresTests(SimpleTestCase):
    def read(self, name, **counts):
        asked = []

        def count(what):
            asked.append(what)
            return (3, 'tres') if what in counts.get('known', ()) else None
        found, known = cost_reducers(REAL[name]['text'], count)
        return [item['amount'] for item in found], known, asked

    def test_frases_lidas(self):
        self.assertEqual(self.read('Thoughtcast', known=['artifacts you control'])[:2], ([3], {'Affinity'}))
        self.assertEqual(self.read('Blasphemous Act', known=['creature on the battlefield'])[:2], ([3], {'self'}))
        self.assertEqual(self.read("Curtains' Call", known=['opponents'])[:2], ([3], {'Undaunted'}))
        self.assertEqual(self.read("Wizard's Retort", known=['Wizard you control'])[:2], ([1], {'self'}))   # um ou mais: {1}, nao {3}

    def test_frase_desconhecida_continua_aviso(self):
        self.assertEqual(self.read('Coveted Prize')[:2], ([], set()))
        self.assertEqual(self.read('Fireball')[:2], ([], set()))
