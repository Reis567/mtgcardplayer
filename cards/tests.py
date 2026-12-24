import json
import os
import tempfile
import uuid
from datetime import date
from io import StringIO
from unittest import mock

from django.core.management import call_command
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from game.tests import TableTestCase, make_profile

from . import printings
from .models import Card


def make_print(name, oracle=None, set_code='tst', released=date(2020, 1, 1), **extra):
    """Uma impressao. `oracle` junta as impressoes da mesma carta (padrao: uma carta por nome)."""
    if oracle is None:
        oracle = uuid.uuid5(uuid.NAMESPACE_DNS, name)
    fields = dict(
        scryfall_id=uuid.uuid4(), name=name, oracle_id=oracle or None, type_line='Creature',
        set_code=set_code, set_name=f'Colecao {set_code.upper()}', rarity='rare', released_at=released,
        image_normal=f'https://img.test/{set_code}/{name}.jpg',
    )
    fields.update(extra)
    return Card.objects.create(**fields)


def names(response):
    return [card.name for card in response.context['cards']]


class PrimaryMarkTests(TestCase):
    """printings.recompute_primary e o comando mark_primary_cards."""

    def primary(self, name):
        return Card.objects.get(name=name, is_primary=True)

    def test_escolhe_papel_sem_variante_e_mais_recente(self):
        make_print('Sol Ring', set_code='old', released=date(1993, 8, 5))
        best = make_print('Sol Ring', set_code='new', released=date(2024, 3, 1))
        make_print('Sol Ring', set_code='prm', released=date(2026, 1, 1), is_variant=True)
        make_print('Sol Ring', set_code='dig', released=date(2026, 6, 1), digital=True)
        make_print('Sol Ring', set_code='nop', released=date(2026, 9, 1), image_normal='')

        stats = printings.recompute_primary()

        self.assertEqual(self.primary('Sol Ring'), best)
        self.assertEqual(Card.objects.filter(is_primary=True).count(), 1)
        self.assertEqual(stats, {'prints': 5, 'cards': 1, 'marked': 1, 'cleared': 0})

    def test_carta_so_com_variante_ou_digital_tambem_ganha_principal(self):
        make_print('Promo Unica', set_code='p1', released=date(2020, 1, 1), is_variant=True)
        newer = make_print('Promo Unica', set_code='p2', released=date(2022, 1, 1), is_variant=True)
        digital = make_print('So Digital', digital=True)

        printings.recompute_primary()

        self.assertEqual(self.primary('Promo Unica'), newer)
        self.assertEqual(self.primary('So Digital'), digital)

    def test_carta_e_o_oracle_id_e_nao_o_nome(self):
        tower = uuid.uuid4()
        normal = make_print('Command Tower', oracle=tower, released=date(2020, 1, 1))
        make_print('Command Tower // Command Tower', oracle=tower, released=date(2025, 1, 1),
                   layout='reversible_card')
        # Duas cartas diferentes com o mesmo nome continuam duas
        make_print('Blink', oracle=uuid.uuid4())
        make_print('Blink', oracle=uuid.uuid4())

        printings.recompute_primary()

        self.assertEqual(list(Card.objects.filter(oracle_id=tower, is_primary=True)), [normal])
        self.assertEqual(Card.objects.filter(name='Blink', is_primary=True).count(), 2)

    def test_sem_oracle_id_junta_pelo_nome(self):
        make_print('Antiga', oracle='', released=date(2001, 1, 1))
        newest = make_print('Antiga', oracle='', released=date(2011, 1, 1))
        make_print('Outra', oracle='')

        printings.recompute_primary()

        self.assertEqual(self.primary('Antiga'), newest)
        self.assertEqual(Card.objects.filter(is_primary=True).count(), 2)

    def test_rodar_de_novo_nao_muda_nada_e_acompanha_o_catalogo(self):
        old = make_print('Sol Ring', set_code='old', released=date(1993, 8, 5))
        new = make_print('Sol Ring', set_code='new', released=date(2024, 3, 1))
        printings.recompute_primary()

        again = printings.recompute_primary(batch_size=1)
        self.assertEqual((again['marked'], again['cleared']), (0, 0))

        # Chega uma impressao mais nova: a marca muda de linha, sem apagar nenhuma
        newest = make_print('Sol Ring', set_code='nwr', released=date(2026, 3, 1))
        moved = printings.recompute_primary(batch_size=1)
        self.assertEqual((moved['marked'], moved['cleared']), (1, 1))
        self.assertEqual(self.primary('Sol Ring'), newest)

        # A principal some do Scryfall: a seguinte assume
        newest.delete()
        printings.recompute_primary()
        self.assertEqual(self.primary('Sol Ring'), new)
        self.assertEqual(Card.objects.filter(name='Sol Ring').count(), 2)
        self.assertTrue(Card.objects.filter(id=old.id).exists())

    def test_comando_de_gerencia(self):
        for index in range(7):
            make_print(f'Carta {index}')
            make_print(f'Carta {index}', set_code='alt', released=date(2010, 1, 1))
        out = StringIO()

        call_command('mark_primary_cards', '--batch-size', '3', stdout=out)

        self.assertEqual(Card.objects.filter(is_primary=True).count(), 7)
        self.assertFalse(Card.objects.filter(is_primary=True, set_code='alt').exists())
        self.assertIn('Cartas: 7', out.getvalue())


class ImportKeepsMarkTests(TestCase):
    """O import_cards recalcula a marca ao final."""

    def scryfall(self, card_id, name, oracle, set_code, released, **extra):
        data = {
            'id': str(card_id), 'name': name, 'oracle_id': str(oracle), 'layout': 'normal', 'lang': 'en',
            'set': set_code, 'set_name': set_code.upper(), 'rarity': 'rare', 'released_at': released,
            'type_line': 'Artifact', 'cmc': 1, 'image_uris': {'normal': f'https://img.test/{set_code}.jpg'},
            'legalities': {'commander': 'legal'},
        }
        data.update(extra)
        return data

    def test_import_marca_as_novas_e_troca_a_principal(self):
        sol = uuid.uuid4()
        old = make_print('Sol Ring', oracle=sol, set_code='old', released=date(2001, 1, 1))
        lonely = make_print('Carta Sozinha')
        printings.recompute_primary()
        self.assertTrue(Card.objects.get(id=old.id).is_primary)

        lines = [
            self.scryfall(old.scryfall_id, 'Sol Ring', sol, 'old', '2001-01-01'),
            self.scryfall(uuid.uuid4(), 'Sol Ring', sol, 'new', '2025-05-05'),
            self.scryfall(uuid.uuid4(), 'Sol Ring', sol, 'prm', '2026-01-01', promo=True),
            self.scryfall(lonely.scryfall_id, 'Carta Sozinha', lonely.oracle_id, 'tst', '2020-01-01'),
            self.scryfall(uuid.uuid4(), 'Carta Nova', uuid.uuid4(), 'new', '2025-05-05'),
        ]
        handle, path = tempfile.mkstemp(suffix='.jsonl')
        try:
            with os.fdopen(handle, 'w', encoding='utf-8') as file:
                file.write('\n'.join(json.dumps(line) for line in lines))
            # Os indices de comandantes e sinergia nao fazem parte deste teste
            with mock.patch('cards.management.commands.build_card_index.Command.handle', return_value=None):
                out = StringIO()
                call_command('import_cards', file=path, stdout=out)
        finally:
            os.remove(path)

        self.assertIn('Impressoes principais: 3 cartas', out.getvalue())
        self.assertEqual(Card.objects.count(), 5)
        # A linha antiga continua la, com o mesmo id; so a marca mudou de impressao
        self.assertFalse(Card.objects.get(id=old.id).is_primary)
        self.assertEqual(Card.objects.get(name='Sol Ring', is_primary=True).set_code, 'new')
        self.assertTrue(Card.objects.get(id=lonely.id).is_primary)
        self.assertTrue(Card.objects.get(name='Carta Nova').is_primary)
        self.assertEqual(Card.objects.filter(is_primary=True).count(), 3)


class CatalogTests(TableTestCase):
    """/cards/: uma carta por linha, mais usadas primeiro."""

    def setUp(self):
        self.login(make_profile('Ana'))
        self.url = reverse('card_catalog')
        printings.forget()

    def seed(self):
        """Tres cartas; Sol Ring com quatro impressoes."""
        self.sol_old = make_print('Sol Ring', set_code='lea', released=date(1993, 8, 5), edhrec_rank=1,
                                  rarity='uncommon', type_line='Artifact')
        self.sol_new = make_print('Sol Ring', set_code='cmm', released=date(2023, 8, 4), edhrec_rank=1,
                                  rarity='uncommon', type_line='Artifact')
        self.sol_promo = make_print('Sol Ring', set_code='sld', released=date(2025, 1, 1), edhrec_rank=1,
                                    rarity='mythic', type_line='Artifact', is_variant=True)
        self.sol_arena = make_print('Sol Ring', set_code='ha1', released=date(2025, 6, 1), edhrec_rank=1,
                                    rarity='rare', type_line='Artifact', digital=True)
        self.tower = make_print('Command Tower', set_code='cmm', edhrec_rank=2, rarity='common', type_line='Land')
        self.joke = make_print('"Ach! Hans, Run!"', set_code='unh', rarity='rare', type_line='Enchantment')
        printings.recompute_primary()

    def test_uma_linha_por_carta_e_mais_usadas_primeiro(self):
        self.seed()
        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(names(response), ['Sol Ring', 'Command Tower', '"Ach! Hans, Run!"'])
        self.assertEqual(list(response.context['cards'])[0], self.sol_new)
        self.assertEqual(response.context['result_count'], 3)
        self.assertEqual(response.context['total_cards'], 3)
        self.assertEqual(response.context['total_prints'], 6)
        self.assertEqual(response.context['order'], 'popular')
        self.assertContains(response, '>Mais usadas</option>')

    def test_as_outras_ordens_continuam(self):
        self.seed()
        self.assertEqual(names(self.client.get(self.url, {'order': 'name'})),
                         ['"Ach! Hans, Run!"', 'Command Tower', 'Sol Ring'])
        self.assertEqual(names(self.client.get(self.url, {'order': 'name', 'dir': 'desc'})),
                         ['Sol Ring', 'Command Tower', '"Ach! Hans, Run!"'])
        Card.objects.filter(name='Command Tower').update(cmc=9)
        self.assertEqual(names(self.client.get(self.url, {'order': 'cmc', 'dir': 'desc'}))[0], 'Command Tower')
        # Ordem desconhecida cai na padrao
        self.assertEqual(names(self.client.get(self.url, {'order': 'senha'}))[0], 'Sol Ring')

    def test_busca_e_filtros_de_carta_nao_repetem(self):
        self.seed()
        self.assertEqual(names(self.client.get(self.url, {'q': 'sol'})), ['Sol Ring'])
        self.assertEqual(names(self.client.get(self.url, {'type': 'Artifact'})), ['Sol Ring'])
        self.assertEqual(self.client.get(self.url, {'q': 'sol'}).context['result_count'], 1)

    def test_colecao_mostra_a_impressao_daquela_colecao(self):
        self.seed()
        response = self.client.get(self.url, {'set': 'lea'})
        self.assertEqual(list(response.context['cards']), [self.sol_old])

        # Na colecao da principal, a propria principal; e a ordem segue a de mais usadas
        response = self.client.get(self.url, {'set': 'cmm'})
        self.assertEqual(list(response.context['cards']), [self.sol_new, self.tower])
        self.assertEqual(response.context['result_count'], 2)

        # Junto com um filtro de carta
        response = self.client.get(self.url, {'set': 'cmm', 'type': 'Land'})
        self.assertEqual(list(response.context['cards']), [self.tower])
        self.assertEqual(list(self.client.get(self.url, {'set': 'nada'}).context['cards']), [])

    def test_raridade_acha_a_carta_por_qualquer_impressao(self):
        self.seed()
        # A principal do Sol Ring e incomum; a mitica e uma promocional
        response = self.client.get(self.url, {'rarity': 'mythic'})
        self.assertEqual(list(response.context['cards']), [self.sol_promo])

        response = self.client.get(self.url, {'rarity': 'uncommon'})
        self.assertEqual(list(response.context['cards']), [self.sol_new])

        # Duas raridades: uma linha so, pela melhor impressao entre as que passam
        response = self.client.get(self.url, {'rarity': ['mythic', 'rare']})
        self.assertEqual(list(response.context['cards']), [self.sol_promo, self.joke])
        response = self.client.get(self.url, {'rarity': ['mythic', 'uncommon', 'common']})
        self.assertEqual(list(response.context['cards']), [self.sol_new, self.tower])

        # Raridade e colecao juntas valem para a mesma impressao
        self.assertEqual(list(self.client.get(self.url, {'rarity': 'mythic', 'set': 'sld'}).context['cards']),
                         [self.sol_promo])
        self.assertEqual(list(self.client.get(self.url, {'rarity': 'mythic', 'set': 'cmm'}).context['cards']), [])

    def test_raridade_com_muitas_cartas_usa_a_ordem_do_catalogo(self):
        self.seed()
        for index in range(12):
            make_print(f'Mitica {index:02d}', set_code='big', rarity='mythic', edhrec_rank=100 - index)
        printings.recompute_primary()
        expected = ['Sol Ring'] + [f'Mitica {index:02d}' for index in range(11, -1, -1)]

        for limit in (900, 5):  # pelas escolhidas e pela varredura das principais
            with self.subTest(limit=limit), self.settings():
                original = printings._DIRECT_LIMIT
                printings._DIRECT_LIMIT = limit
                try:
                    response = self.client.get(self.url, {'rarity': 'mythic'})
                finally:
                    printings._DIRECT_LIMIT = original
                self.assertEqual(names(response), expected)
                self.assertEqual(list(response.context['cards'])[0], self.sol_promo)

    def test_sem_a_marca_o_catalogo_nao_fica_vazio(self):
        self.seed()
        Card.objects.update(is_primary=False)
        printings.forget()

        response = self.client.get(self.url)
        # Todas as impressoes, como era antes de a marca existir
        self.assertEqual(len(response.context['cards']), 6)
        self.assertEqual(names(response)[:4], ['Sol Ring'] * 4)
        self.assertEqual(list(self.client.get(self.url, {'set': 'lea'}).context['cards']), [self.sol_old])
        self.assertEqual(len(self.client.get(self.url, {'rarity': 'uncommon'}).context['cards']), 2)

    def test_paginas(self):
        for index in range(60):
            make_print(f'Carta {index:02d}', edhrec_rank=index + 1)
            make_print(f'Carta {index:02d}', set_code='alt', edhrec_rank=index + 1, released=date(2010, 1, 1))
        printings.recompute_primary()

        first = self.client.get(self.url)
        self.assertEqual(len(first.context['cards']), 48)
        self.assertEqual(first.context['result_count'], 60)
        second = self.client.get(self.url, {'page': 2})
        self.assertEqual(names(second), [f'Carta {index:02d}' for index in range(48, 60)])
        # Com filtro, a contagem e as paginas seguem as cartas, nao as impressoes
        filtered = self.client.get(self.url, {'q': 'carta', 'page': 2})
        self.assertEqual(filtered.context['result_count'], 60)
        self.assertEqual(len(filtered.context['cards']), 12)

    def test_numero_de_consultas_nao_cresce_com_o_catalogo(self):
        self.seed()

        def queries(params):
            self.client.get(self.url, params)  # aquece os numeros da base
            with CaptureQueriesContext(connection) as captured:
                self.assertEqual(self.client.get(self.url, params).status_code, 200)
            return len(captured)

        cases = [{}, {'q': 'a'}, {'set': 'cmm'}, {'rarity': 'rare'}, {'order': 'name', 'type': 'Artifact'}]
        before = [queries(params) for params in cases]
        for index in range(80):
            make_print(f'Carta {index:02d}', set_code='cmm', edhrec_rank=index + 10, type_line='Artifact')
            make_print(f'Carta {index:02d}', set_code='alt', edhrec_rank=index + 10, type_line='Artifact',
                       released=date(2010, 1, 1))
        printings.recompute_primary()
        after = [queries(params) for params in cases]

        self.assertEqual(before, after)
        # Sem filtro: sessao, perfil (2, do app accounts), total, marca, ids e linhas da
        # pagina. Com colecao ou raridade, mais as da escolha das impressoes.
        self.assertEqual(after[0], 7)
        self.assertLessEqual(max(after), 9)
