import random

from django.test import SimpleTestCase

from draft import bots, ratings

from .base import card


def sheet(name='x', pk=0, **extra):
    item = card(name, **extra)
    item.pk = pk
    return ratings.sheet_of(item)


def pool_of(spec):
    """spec: [(cor, quantas, campos)] -> [(token, Sheet)]"""
    pool = []
    for color, count, extra in spec:
        for _ in range(count):
            number = len(pool)
            pool.append((f't{number}', sheet(f'c{number}', number, color=color, **{'cmc': 1 + number % 5, **extra})))
    return pool


KILL = {'kind': 'Instant', 'text': 'Destroy target creature.', 'cmc': 2}


class ChooseTests(SimpleTestCase):
    def test_primeira_escolha_e_a_mais_forte(self):
        pack = [sheet('urso'), sheet('remocao', **KILL), sheet('nada', kind='Enchantment')]
        self.assertEqual(bots.choose([], pack), 1)

    def test_compromisso_com_as_cores(self):
        pool = [item for _, item in pool_of([('R', 12, {}), ('G', 10, {})])]
        pack = [sheet('azul', color='U', text='Flying', keywords='Flying', cmc=3), sheet('vermelha', color='R', cmc=3)]
        self.assertEqual(bots.choose([], pack), 0)
        self.assertEqual(bots.choose(pool, pack), 1)

    def test_sinal_do_vizinho_desempata(self):
        green = [sheet('forte', color='G', text='Flying\nHaste', keywords='Flying,Haste', cmc=3)] * 3
        pack = [sheet('a', color='R', cmc=2), sheet('b', color='G', cmc=2)]
        pool = [sheet('c', color='W', cmc=2)]
        self.assertEqual(bots.choose(pool, pack, seen=[(8, green), (9, green)]), 1)

    def test_bot_evita_carta_que_nao_joga(self):
        pack = [sheet('dificil', **KILL), sheet('urso')]
        pack[0].bot_ok = 0
        self.assertEqual(bots.choose([], pack, for_bot=False), 0)
        self.assertEqual(bots.choose([], pack, for_bot=True, rng=random.Random(1)), 1)

    def test_pacote_de_basicos_nao_quebra(self):
        land = sheet('Snow-Covered Forest', color='', kind='Basic Snow Land \u2014 Forest', cmc=0)
        self.assertEqual(bots.choose([], [land, land]), 0)


class BuildTests(SimpleTestCase):
    def check(self, pool, built, size=40):
        by_token = dict(pool)
        self.assertEqual(len(built['main']), len(set(built['main'])))
        self.assertTrue(set(built['main']) <= set(by_token))
        self.assertEqual(len(built['main']) + sum(built['basics'].values()), size)
        chosen = [by_token[token] for token in built['main']]
        lands = [item for item in chosen if item.land]
        return [item for item in chosen if not item.land], len(lands) + sum(built['basics'].values())

    def test_duas_cores_dezessete_terrenos(self):
        pool = pool_of([('R', 13, {}), ('G', 13, {}), ('U', 10, {}), ('R', 3, KILL), ('B', 6, {})])
        spells, lands = self.check(pool, bots.auto_build(pool))
        self.assertIn(lands, (16, 17))
        self.assertEqual({color for item in spells for color in item.colors}, {'R', 'G'})

    def test_terceira_cor_so_com_fonte(self):
        base = [('R', 12, {}), ('G', 11, {})]
        bomb = {'kind': 'Creature \u2014 Dragon', 'text': 'Flying\nHaste\nLifelink', 'keywords': 'Flying,Haste,Lifelink', 'cmc': 4, 'rarity': 'mythic'}
        without = pool_of(base + [('B', 2, bomb), ('U', 20, {'cmc': 5})])
        built = bots.auto_build(without)
        self.assertNotIn('B', built['colors'])
        with_source = without + pool_of([('', 3, {'kind': 'Land', 'text': '{T}: Add {R} or {B}.', 'mana_cost': '', 'cmc': 0})])
        with_source = [(f'n{index}', item) for index, (_, item) in enumerate(with_source)]
        built = bots.auto_build(with_source)
        spells, _ = self.check(with_source, built)
        self.assertIn('B', built['colors'])
        self.assertGreaterEqual(sum(1 for token in built['main'] if 'B' in dict(with_source)[token].makes) + built['basics']['B'], 3)

    def test_pilha_rala_ainda_da_quarenta(self):
        for spec in ([('R', 6, {}), ('G', 5, {}), ('U', 5, {}), ('W', 5, {}), ('B', 5, {})], [('R', 3, {})], []):
            pool = pool_of(spec)
            self.check(pool, bots.auto_build(pool))

    def test_minimo_de_fontes_por_cor(self):
        pool = pool_of([('R', 18, {}), ('G', 6, {'mana_cost': '{G}', 'cmc': 1, 'text': 'Flying', 'keywords': 'Flying'}), ('U', 21, {'cmc': 7})])
        built = bots.auto_build(pool)
        self.assertGreaterEqual(min(built['basics'][color] for color in built['colors']), 6)

    def test_deck_pela_metade_e_aproveitado(self):
        pool = pool_of([('R', 13, {}), ('G', 13, {}), ('U', 13, {})])
        mine = [token for token, item in pool if item.colors in ('G', 'U')][:22]
        built = bots.finish_build(mine, pool)
        self.assertEqual(set(built['main']), set(mine))
        self.check(pool, built)
        self.check(pool, bots.finish_build(mine[:5], pool))
