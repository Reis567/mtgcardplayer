import datetime
import random
from collections import Counter

from django.test import TestCase

from cards.models import Card
from draft import boosters, catalog, ratings
from draft.models import DraftCard, DraftEvent

from .base import card, make_catalog


def fake(kind, config, seats=8, packs=3):
    return DraftEvent(kind=kind, config=boosters.check_config(kind, config, seats=seats, packs=packs), seats=seats, packs=packs)


class SetPackTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        make_catalog()

    def open_many(self, code, count=300, seed=1):
        box = boosters.SetBox(code)
        rng = random.Random(seed)
        return box, [box.open(rng) for _ in range(count)]

    def test_so_colecao_de_draft_e_oferecida(self):
        self.assertEqual([row['code'] for row in boosters.available_sets()], ['tst', 'old'])
        row = boosters.available_sets()[0]
        self.assertEqual((row['name'], row['released']), ('Colecao de Teste', '2015-05-01'))
        self.assertIn('/art_crop/', row['art'])
        for code in ('cmdx', 'fut2', 'joke', 'nada'):
            with self.assertRaises(ValueError):
                boosters.check_config('set', {'sets': [code]})

    def test_receita_moderna(self):
        _, packs = self.open_many('tst')
        for pack in packs:
            count = Counter(row.rarity for row in pack)
            self.assertEqual((count['common'], count['uncommon'], count['rare'] + count['mythic']), (10, 3, 1))
            self.assertEqual(len({row.key for row in pack}), len(pack))
            self.assertTrue(all(any(row.bucket == color and row.rarity == 'common' for row in pack) for color in 'WUBRG'))

    def test_receita_antiga_sem_mitica(self):
        _, packs = self.open_many('old', 60)
        for pack in packs:
            self.assertEqual(Counter(row.rarity for row in pack), {'common': 11, 'uncommon': 3, 'rare': 1})

    def test_proporcao_de_miticas(self):
        box, packs = self.open_many('tst', 4000)
        rares, mythics = 36, 10
        self.assertAlmostEqual(box.mythic_odds, mythics / (2 * rares + mythics))
        found = sum(row.rarity == 'mythic' for pack in packs for row in pack) / len(packs)
        self.assertAlmostEqual(found, box.mythic_odds, delta=0.02)

    def test_cada_comum_sai_na_mesma_frequencia(self):
        _, packs = self.open_many('tst', 6000)
        count = Counter(row.id for pack in packs for row in pack if row.rarity == 'common')
        expected = 6000 * 10 / 60
        self.assertEqual(len(count), 60)
        self.assertLess(max(abs(value - expected) for value in count.values()) / expected, 0.13)

    def test_nada_que_nao_e_de_pacote(self):
        names = set()
        for code in ('tst', 'old'):
            _, packs = self.open_many(code, 1500)
            names |= set(Card.objects.filter(pk__in={row.id for pack in packs for row in pack}).values_list('name', flat=True))
        self.assertIn('Vira Lobo', names)
        for name in ('Digital', 'Contract from Below', 'Fusao Pronta', 'Moldura Especial', 'Plains', 'Forest'):
            self.assertNotIn(name, names)

    def test_campo_booster_manda_quando_preenchido(self):
        Card.objects.filter(set_code='tst').update(booster=True)
        out = Card.objects.get(name='tst R comum 0')
        Card.objects.filter(pk=out.pk).update(booster=False)
        Card.objects.filter(name='Moldura Especial').update(booster=True)
        rows = {row.id for row in boosters.read_set('tst')}
        self.assertNotIn(out.pk, rows)
        self.assertIn(Card.objects.get(name='Moldura Especial').pk, rows)

    def test_mesma_carta_em_duas_molduras_entra_uma_vez(self):
        plain = Card.objects.get(name='tst R rara 0')
        Card.objects.bulk_create([card('tst R rara 0', 'tst', 'rare', 'R', oracle_id=plain.oracle_id, is_variant=True, is_primary=False)])
        Card.objects.filter(set_code='tst').update(booster=True)
        rows = [row.id for row in boosters.read_set('tst') if row.key == str(plain.oracle_id)]
        self.assertEqual(rows, [plain.pk])

    def test_uma_colecao_por_pacote(self):
        event = fake('set', {'sets': ['tst', 'old', 'tst']})
        opener = boosters.Opener(event, random.Random(1))
        self.assertEqual([{item.set_code for item in opener.open(number)} for number in (1, 2, 3)], [{'tst'}, {'old'}, {'tst'}])
        self.assertEqual(event.config['label'], 'Colecao de Teste + Colecao Antiga')
        with self.assertRaises(ValueError):
            boosters.check_config('set', {'sets': ['tst', 'old']})

    def test_open_booster_avulso(self):
        cards = boosters.open_booster(fake('set', {'sets': ['tst']}), random.Random(1), 1)
        self.assertEqual(len(cards), 14)
        self.assertIsInstance(cards[0], Card)


class MixedPackTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        make_catalog()

    def test_ano_e_o_da_primeira_impressao(self):
        old = Card.objects.get(name='old R comum 0')
        Card.objects.bulk_create([card('old R comum 0', 'tst', 'common', 'R', oracle_id=old.oracle_id, is_primary=False)])
        catalog.build()
        row = DraftCard.objects.get(oracle_id=old.oracle_id)
        self.assertEqual((row.year, row.first_id), (1998, old.pk))

    def test_carta_que_nao_vale_fica_fora(self):
        names = set(DraftCard.objects.values_list('name', flat=True))
        self.assertFalse(names & {'Carta de Piada', 'Contract from Below', 'Digital', 'Fusao Pronta', 'Plains', 'fut2 R comum 0'})
        self.assertIn('tst R comum 0', names)

    def test_draft_de_conspiracy_e_colecao_de_piada_ficam_fora(self):
        Card.objects.bulk_create([
            card('Espiao do Draft', 'cns', text='Reveal this card as you draft it.', day=datetime.date(2014, 6, 6)),
            card('Cabine de Ingressos', 'unf', text='When this creature enters, you get {TK}{TK}.', day=datetime.date(2022, 10, 7)),
            card('Palhaco Sem Regra', 'unf', day=datetime.date(2022, 10, 7)),
            card('Cavalo de Draft', 'tst', text='Vigilance'),
        ])
        catalog.build_cards()
        usable = set(DraftCard.objects.filter(usable=True).values_list('name', flat=True))
        self.assertIn('Cavalo de Draft', usable)
        self.assertFalse(usable & {'Espiao do Draft', 'Cabine de Ingressos', 'Palhaco Sem Regra'})

    def test_pacotes_de_ano_jogaveis(self):
        event = fake('year', {'from': 2015}, seats=4)
        opener = boosters.Opener(event, random.Random(3))
        by_id = dict(DraftCard.objects.values_list('card_id', 'year'))
        for _ in range(12):
            pack = opener.open(1)
            sheets = [ratings.sheet_of(item) for item in pack]
            self.assertEqual((len(pack), len({item.pk for item in pack})), (15, 15))
            self.assertEqual({by_id[item.pk] for item in pack}, {2015})
            self.assertGreaterEqual(sum(sheet.creature for sheet in sheets), 6)
            self.assertGreaterEqual(sum(sheet.role == 'removal' for sheet in sheets), 1)
            self.assertEqual({color for sheet in sheets for color in sheet.colors}, set('WUBRG'))

    def test_faixa_curta_demais_e_recusada(self):
        for config in ({'from': 1990}, {'from': 2015, 'to': 2099}, {'from': 'x'}, {}):
            with self.assertRaises(ValueError):
                boosters.check_config('year', config)
        self.assertEqual(boosters.check_config('year', {'from': 2015, 'to': 1998}, seats=4)['label'], '1998 a 2015')

    def test_tribal(self):
        tribes = {row['key']: row for row in boosters.options()['tribes']}
        self.assertEqual(tribes['Goblin']['colors'], 'R')
        event = fake('tribal', {'tribes': ['Goblin', 'Elf']}, seats=4)
        self.assertEqual(event.config['label'], 'Goblins e Elfos')
        opener = boosters.Opener(event, random.Random(3))
        seen = Counter()
        for _ in range(12):
            pack = opener.open(1)
            self.assertEqual(len({item.pk for item in pack}), 15)
            seen.update(name for item in pack for name in ('Goblin', 'Elf') if name in item.type_line)
            self.assertTrue(set(''.join(item.colors for item in pack)) <= set('RG'))
        self.assertLess(abs(seen['Goblin'] - seen['Elf']), 15)
        self.assertGreater(min(seen.values()), 12 * 3)

    def test_tribal_nao_repete_a_mesma_ajuda_na_mesa(self):
        opener = boosters.Opener(fake('tribal', {'tribes': ['Goblin', 'Elf', 'Zombie']}, seats=8), random.Random(5))
        seen = Counter()
        for number in range(24):
            pack = opener.open(number // 8 + 1)
            self.assertEqual(len(pack), 15)
            seen.update(item.name for item in pack if 'Creature' not in item.type_line)
        self.assertLessEqual(max(seen.values()), 3, seen.most_common(3))

    def test_tribal_sorteado_e_recusas(self):
        config = boosters.check_config('tribal', {'random': 3}, seats=4)
        self.assertEqual(len(config['tribes']), 3)
        for bad in ({'tribes': ['Goblin']}, {'tribes': ['Goblin', 'Nada']}, {'random': 40}, {'random': 'x'}, {'tribes': 'Goblin'}):
            with self.assertRaises(ValueError):
                boosters.check_config('tribal', bad, seats=4)

    def test_cubo_do_grupo(self):
        from accounts.models import PlayerProfile
        from decks.models import Deck, DeckCard
        self.assertEqual(boosters.options()['cube']['max_seats'], 0)
        owner = PlayerProfile.objects.create(nickname='Dona')
        cards = list(Card.objects.filter(set_code='tst', digital=False, is_variant=False).exclude(type_line__startswith='Basic'))
        deck = Deck.objects.create(owner=owner, name='D', commander=cards[0])
        DeckCard.objects.bulk_create([DeckCard(deck=deck, card=item) for item in cards])
        size = boosters.options()['cube']
        self.assertGreaterEqual(size['max_seats'], 2)
        event = fake('cube', {}, seats=size['max_seats'])
        opener = boosters.Opener(event, random.Random(2))
        packs = [opener.open(1) for _ in range(event.seats * 3)]
        self.assertEqual({len(pack) for pack in packs}, {15})
        copies = Counter(item.oracle_id for pack in packs for item in pack)
        self.assertEqual(max(copies.values()), 1)
        with self.assertRaises(ValueError):
            boosters.check_config('cube', {}, seats=8)

    def test_geral_e_so_comuns(self):
        for kind in ('general', 'pauper'):
            opener = boosters.Opener(fake(kind, {}, seats=4), random.Random(2))
            packs = [opener.open(1) for _ in range(12)]
            self.assertEqual({len(pack) for pack in packs}, {15})
            if kind == 'pauper':
                self.assertEqual({item.rarity for pack in packs for item in pack}, {'common'})

    def test_catalogo_ausente_nao_quebra(self):
        from draft.models import DraftCatalog
        DraftCatalog.objects.all().delete()
        catalog.forget()
        self.assertFalse(boosters.options()['ready'])
        with self.assertRaisesMessage(ValueError, 'ainda está sendo montado'):
            boosters.check_config('general', {})
        catalog.forget()


class ImportTests(TestCase):
    def data(self, **extra):
        return {'id': '11111111-1111-1111-1111-111111111111', 'name': 'X', 'type_line': 'Creature', 'set': 'abc', 'rarity': 'common', **extra}

    def process(self, data):
        from cards.management.commands.import_cards import Command
        command = Command()
        command._seen, command._update_existing = set(), True
        return command._process_card(data, {})

    def test_campos_novos(self):
        found = self.process(self.data(booster=True, collector_number='12a', set_type='expansion'))
        self.assertEqual((found.booster, found.collector_number, found.set_type), (True, '12a', 'expansion'))

    def test_arquivo_sem_os_campos(self):
        found = self.process(self.data())
        self.assertEqual((found.booster, found.collector_number, found.set_type), (None, None, None))


class RatingTests(TestCase):
    def sheet(self, **extra):
        return ratings.sheet_of(card('Carta', **extra))

    def test_ordem_de_valor(self):
        removal = self.sheet(kind='Instant', text='Destroy target creature.', cmc=2)
        bear = self.sheet(cmc=2)
        flyer = self.sheet(cmc=2, text='Flying', keywords='Flying')
        hate = self.sheet(kind='Sorcery', text='Destroy all green creatures.', cmc=2)
        useless = self.sheet(kind='Enchantment', text='You gain 1 life.', cmc=2)
        self.assertEqual(removal.role, 'removal')
        self.assertGreater(removal.score, flyer.score)
        self.assertGreater(flyer.score, bear.score)
        self.assertGreater(bear.score, max(hate.score, useless.score))

    def test_carta_que_so_mexe_no_proprio_lado_nao_e_remocao(self):
        for text in ('Exile target creature you control. Return that card to the battlefield under its owner\'s control.',
                     'Exile target creature, then return it to the battlefield under its owner\'s control.',
                     'Destroy target permanent you own.'):
            found = self.sheet(kind='Instant', text=text, cmc=2)
            self.assertNotEqual(found.role, 'removal', text)
            self.assertLess(found.score, 45, text)
        for text in ('When this enchantment enters, exile target creature. When it leaves the battlefield, return the exiled card to the battlefield.',
                     'Exile target creature with mana value less than or equal to the number of Plains you control.'):
            self.assertEqual(self.sheet(kind='Enchantment', text=text, cmc=2).role, 'removal', text)

    def test_custos(self):
        hybrid = self.sheet(mana_cost='{W/U}{W/U}', color='W,U')
        self.assertTrue(hybrid.castable('W') and hybrid.castable('U') and not hybrid.castable('BR'))
        self.assertTrue(self.sheet(mana_cost='{2/W}{W/P}', color='W').castable('G'))
        self.assertFalse(self.sheet(mana_cost='{W}{U}', color='W,U').castable('W'))

    def test_mana(self):
        self.assertEqual(ratings.mana_made('Land', '{T}: Add {R} or {G}.'), 'RG')
        self.assertEqual(ratings.mana_made('Land', '{T}: Add one mana of any color.'), 'WUBRG')
        self.assertEqual(ratings.mana_made('Land \u2014 Forest Island', ''), 'UG')
        self.assertEqual(ratings.mana_made('Creature', 'Flying'), '')

    def test_dados_datas(self):
        self.assertIsInstance(catalog.release_of('nada'), (type(None), datetime.date))


class FilterTests(TestCase):
    """Epoca, raridade, forca e os tipos novos."""
    @classmethod
    def setUpTestData(cls):
        make_catalog()

    def test_tudo_nao_guarda_nada(self):
        years = [row['year'] for row in boosters.options()['years']]
        clean = boosters.check_config('general', {'from': years[0], 'to': years[-1], 'mix': 'normal', 'strong': False}, 2, 1)
        self.assertEqual(set(clean) - {'art'}, {'label'})

    def test_epoca_so_deixa_passar_os_anos_pedidos(self):
        years = sorted(set(DraftCard.objects.filter(usable=True).values_list('year', flat=True)))
        config = {'from': years[1], 'to': years[-1]}
        self.assertFalse(boosters.pool_of('general', config).filter(year__lt=years[1]).exists())
        self.assertFalse(boosters.pool_of('pauper', config).filter(year__lt=years[1]).exists())

    def test_raridades(self):
        rares = boosters.pool_of('general', {'mix': 'rares'}).values_list('rarity', flat=True)
        self.assertLessEqual(set(rares), {'rare', 'mythic'})
        self.assertLessEqual(set(boosters.pool_of('general', {'mix': 'uncommon'}).values_list('rarity', flat=True)), {'common', 'uncommon'})

    def test_so_as_cores_escolhidas(self):
        for colors in boosters.pool_of('colors', {'colors': ['R', 'G']}).values_list('colors', flat=True):
            self.assertLessEqual(set(colors), {'R', 'G'})

    def test_pedidos_errados(self):
        for kind, config in (('theme', {}), ('theme', {'theme': ['x']}), ('colors', {'colors': ['R']}), ('colors', {'colors': 'WUBR'}),
                             ('general', {'mix': 'ouro'}), ('general', {'from': 'x'})):
            with self.assertRaises(ValueError, msg=f'{kind} {config}'):
                boosters.check_config(kind, config, 2, 1)

    def test_regras_do_evento_ficam_guardadas(self):
        clean = boosters.check_config('general', {'double': True, 'same': 'sim', 'rounds': 'all'}, 2, 1)
        self.assertEqual((clean.get('double'), clean.get('same'), clean.get('rounds')), (True, None, 'all'))
