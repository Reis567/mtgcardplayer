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


class OtherListsTests(TableTestCase):
    """Pesquisa rapida, autocompletar, cartas parecidas, arquetipos e carta aleatoria:
    uma linha por carta, as mais usadas primeiro, e o corte por popularidade."""

    def setUp(self):
        self.login(make_profile('Ana'))
        printings.forget()
        self.sol_old = make_print('Sol Ring', set_code='lea', released=date(1993, 8, 5), edhrec_rank=1,
                                  type_line='Artifact', oracle_text='{T}: Add {C}{C}.', rarity='uncommon')
        self.sol = make_print('Sol Ring', set_code='cmm', released=date(2023, 8, 4), edhrec_rank=1,
                              type_line='Artifact', oracle_text='{T}: Add {C}{C}.', rarity='uncommon')
        self.solemn = make_print('Solemn Simulacrum', edhrec_rank=40, type_line='Artifact Creature — Golem',
                                 oracle_text='When this creature dies, you may draw a card.',
                                 colors='', color_identity='')
        self.joke = make_print('"Sol" de Brincadeira', type_line='Creature', colors='W', color_identity='W')
        self.absolute = make_print('Rule of Law', edhrec_rank=900, type_line='Enchantment', colors='W',
                                   color_identity='W', oracle_text='All creatures have protection from red.')
        printings.recompute_primary()

    # ----- pesquisa rapida

    def test_pesquisa_rapida(self):
        url = reverse('card_list')
        response = self.client.get(url)
        self.assertEqual(names(response), ['Sol Ring', 'Solemn Simulacrum', 'Rule of Law', '"Sol" de Brincadeira'])
        self.assertEqual(response.context['total_cards'], 4)

        response = self.client.get(url, {'search': 'sol'})
        self.assertEqual(names(response), ['Sol Ring', 'Solemn Simulacrum', '"Sol" de Brincadeira'])
        self.assertEqual(response.context['page_obj'].paginator.count, 3)
        self.assertEqual(names(self.client.get(url, {'color': 'w'})), ['Rule of Law', '"Sol" de Brincadeira'])
        self.assertEqual(list(self.client.get(url, {'set': 'LEA'}).context['cards']), [self.sol_old])
        self.assertEqual(list(self.client.get(url, {'rarity': 'uncommon'}).context['cards']), [self.sol])

    # ----- autocompletar

    def autocomplete(self, text):
        response = self.client.get(reverse('card_autocomplete'), {'q': text})
        self.assertEqual(response.status_code, 200)
        return response.json()['results']

    def test_autocompletar_uma_por_carta_e_mais_usada_primeiro(self):
        results = self.autocomplete('sol')
        # Comecam com o texto, pela mais usada; depois as que so contem
        self.assertEqual([row['name'] for row in results], ['Sol Ring', 'Solemn Simulacrum', '"Sol" de Brincadeira'])
        self.assertEqual(results[0]['id'], self.sol.id)
        self.assertEqual(set(results[0]), {'id', 'name', 'name_pt', 'mana_cost', 'type_line', 'image_small'})
        self.assertEqual([row['name'] for row in self.autocomplete('OF LA')], ['Rule of Law'])
        self.assertEqual(self.autocomplete('x'), [])
        self.assertEqual(self.autocomplete('nao existe'), [])

    def test_autocompletar_junta_a_carta_reversivel(self):
        make_print('Faca // Faca', layout='reversible_card', edhrec_rank=5)
        printings.recompute_primary()
        self.assertEqual([row['name'] for row in self.autocomplete('fac')], ['Faca'])

    def test_autocompletar_sem_a_marca(self):
        Card.objects.update(is_primary=False)
        self.assertEqual([row['name'] for row in self.autocomplete('sol')],
                         ['Sol Ring', 'Solemn Simulacrum', '"Sol" de Brincadeira'])

    # ----- carta pelo nome e carta aleatoria

    def test_carta_pelo_nome_abre_a_impressao_principal(self):
        response = self.client.get(reverse('card_detail_by_name', args=['Sol Ring']))
        self.assertEqual(response.context['card'], self.sol)
        self.assertEqual(self.client.get(reverse('card_detail_by_name', args=['sol ring'])).context['card'], self.sol)
        # Um pedaco do nome: a mais usada entre as que casam
        self.assertEqual(self.client.get(reverse('card_detail_by_name', args=['sol'])).context['card'], self.sol)
        self.assertEqual(self.client.get(reverse('card_detail_by_name', args=['zzzz'])).status_code, 404)

    def test_carta_aleatoria_sorteia_cartas_e_nao_impressoes(self):
        seen = set()
        for _ in range(40):
            response = self.client.get(reverse('card_random'))
            self.assertEqual(response.status_code, 302)
            seen.add(int(response['Location'].rstrip('/').rsplit('/', 1)[1]))
        self.assertNotIn(self.sol_old.id, seen)
        self.assertTrue(seen <= {self.sol.id, self.solemn.id, self.joke.id, self.absolute.id})
        self.assertGreater(len(seen), 1)

    # ----- cartas parecidas

    def test_parecidas_nao_repete_e_usa_a_principal_de_referencia(self):
        other_old = make_print('Thran Dynamo', set_code='old', released=date(2000, 1, 1), edhrec_rank=30,
                               type_line='Artifact', oracle_text='{T}: Add {C}{C}{C}.')
        other = make_print('Thran Dynamo', set_code='new', released=date(2024, 1, 1), edhrec_rank=30,
                           type_line='Artifact', oracle_text='{T}: Add {C}{C}{C}.')
        printings.recompute_primary()

        response = self.client.get(reverse('card_assistant'), {'similar_to': 'sol ring'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['selected_card'], self.sol)
        found = [item['card'] for item in response.context['similar_cards']]
        self.assertEqual(found[0], other)
        self.assertNotIn(other_old, found)
        self.assertNotIn(self.sol_old, found)
        self.assertEqual(len(found), len({card.name for card in found}))

    def test_parecidas_olha_as_mais_usadas_e_nao_o_comeco_do_alfabeto(self):
        from .views import CardAssistantView

        for index in range(6):  # no comeco do alfabeto, sem uso nenhum
            make_print(f'Aaa Pedra {index}', type_line='Artifact', oracle_text='{T}: Add {C}.')
        best = make_print('Zzz Mana Vault', edhrec_rank=3, type_line='Artifact', oracle_text='{T}: Add {C}{C}{C}.')
        printings.recompute_primary()

        with mock.patch.object(CardAssistantView, 'CANDIDATE_LIMIT', 3):
            response = self.client.get(reverse('card_assistant'), {'similar_to': 'Sol Ring'})
        found = [item['card'].name for item in response.context['similar_cards']]
        self.assertIn(best.name, found)
        self.assertFalse([name for name in found if name.startswith('Aaa')])

    def test_parecidas_respeita_os_filtros_antes_do_corte(self):
        from .views import CardAssistantView

        make_print('Serra Angel', edhrec_rank=100, type_line='Creature — Angel', colors='W', color_identity='W',
                   oracle_text='Flying, vigilance')
        angel = make_print('Angel of Light', edhrec_rank=10, type_line='Creature — Angel', colors='W',
                           color_identity='W', oracle_text='Flying, vigilance')
        printings.recompute_primary()

        with mock.patch.object(CardAssistantView, 'CANDIDATE_LIMIT', 1):
            alone = self.client.get(reverse('card_assistant'), {'similar_to': 'Serra Angel'})
            filtered = self.client.get(reverse('card_assistant'), {'similar_to': 'Serra Angel', 'type': 'Creature'})
        # Sem filtro, a unica vaga vai para a mais usada do catalogo (Sol Ring, que nao
        # parece). Com filtro, o corte vem depois dele: a vaga e da criatura mais usada.
        self.assertEqual(alone.context['similar_cards'], [])
        self.assertEqual([item['card'] for item in filtered.context['similar_cards']], [angel])

    # ----- arquetipos

    def test_arquetipos_lista_inicial_pelas_mais_usadas(self):
        response = self.client.get(reverse('archetype_finder'))
        self.assertEqual(response.status_code, 200)
        self.assertEqual([card.name for card in response.context['cards']],
                         ['Sol Ring', 'Solemn Simulacrum', 'Rule of Law', '"Sol" de Brincadeira'])
        self.assertEqual(response.context['cards'][0], self.sol)

        by_name = self.client.get(reverse('archetype_finder'), {'order': 'name', 'dir': 'asc'})
        self.assertEqual([card.name for card in by_name.context['cards']],
                         ['"Sol" de Brincadeira', 'Rule of Law', 'Sol Ring', 'Solemn Simulacrum'])

    def test_arquetipos_pontua_as_mais_usadas_e_nao_o_comeco_do_alfabeto(self):
        from .views import ArchetypeFinderView

        text = 'Create a token. Populate. Creature tokens you control get +1/+1.'
        for index in range(6):
            make_print(f'Aaa Fichas {index}', type_line='Enchantment', oracle_text=text)
        make_print('Zzz Fichas', set_code='old', released=date(2001, 1, 1), edhrec_rank=7,
                   type_line='Enchantment', oracle_text=text)
        best = make_print('Zzz Fichas', set_code='new', edhrec_rank=7, type_line='Enchantment', oracle_text=text)
        printings.recompute_primary()

        with mock.patch.object(ArchetypeFinderView, 'CANDIDATE_LIMIT', 3):
            response = self.client.get(reverse('archetype_finder'), {'theme': 'tokens'})
        cards = list(response.context['cards'])
        self.assertEqual(cards[0], best)
        self.assertEqual(len(cards), 3)
        self.assertEqual(len({card.name for card in cards}), 3)


class NumericAndColorFilterTests(TableTestCase):
    """Poder e resistencia comparados como numero; cores resolvidas no banco."""

    def setUp(self):
        self.login(make_profile('Ana'))
        self.url = reverse('card_catalog')
        printings.forget()

    def creature(self, name, power, toughness, **extra):
        return make_print(name, power=power, toughness=toughness, type_line='Creature', **extra)

    def seed_creatures(self):
        self.creature('Dois', '2', '2')
        self.creature('Nove', '9', '9')
        self.creature('Dez', '10', '10')
        self.creature('Doze', '12', '1')
        self.creature('Estrela', '*', '*')
        self.creature('Um Mais Estrela', '1+*', '1+*')
        make_print('Magica', type_line='Instant')
        printings.recompute_primary()

    def found(self, **params):
        return sorted(names(self.client.get(self.url, params)))

    def test_poder_minimo_compara_numero_e_nao_texto(self):
        self.seed_creatures()
        # Como texto, '2' e '9' ficam acima de '10'
        self.assertEqual(self.found(power_min='10'), ['Dez', 'Doze'])
        self.assertEqual(self.found(power_min='3', power_max='10'), ['Dez', 'Nove'])
        self.assertEqual(self.found(tough_min='10'), ['Dez'])
        self.assertEqual(self.found(tough_min='2', tough_max='9'), ['Dois', 'Nove'])

    def test_estrela_vale_zero_e_quem_nao_tem_poder_fica_de_fora(self):
        self.seed_creatures()
        self.assertEqual(self.found(power_max='1'), ['Estrela', 'Um Mais Estrela'])
        self.assertEqual(self.found(power_min='0'),
                         ['Dez', 'Dois', 'Doze', 'Estrela', 'Nove', 'Um Mais Estrela'])
        self.assertEqual(self.found(tough_max='1'), ['Doze', 'Estrela', 'Um Mais Estrela'])

    def test_ordem_por_poder_e_numerica(self):
        self.seed_creatures()
        ordered = names(self.client.get(self.url, {'order': 'power', 'dir': 'desc'}))
        self.assertEqual(ordered[:4], ['Doze', 'Dez', 'Nove', 'Dois'])
        self.assertEqual(ordered[-1], 'Magica')  # sem poder, por ultimo
        ordered = names(self.client.get(self.url, {'order': 'power'}))
        self.assertEqual(ordered[-4:], ['Nove', 'Dez', 'Doze', 'Magica'])
        ordered = names(self.client.get(self.url, {'order': 'toughness', 'dir': 'desc'}))
        self.assertEqual(ordered[:3], ['Dez', 'Nove', 'Dois'])

    def test_ordem_por_raridade_segue_a_escala(self):
        for rarity in ('mythic', 'common', 'rare', 'uncommon'):
            make_print(f'Carta {rarity}', rarity=rarity)
        printings.recompute_primary()
        self.assertEqual(names(self.client.get(self.url, {'order': 'rarity'})),
                         ['Carta common', 'Carta uncommon', 'Carta rare', 'Carta mythic'])

    def test_parecidas_filtra_poder_como_numero(self):
        self.seed_creatures()
        response = self.client.get(reverse('card_assistant'), {'similar_to': 'Nove', 'power_min': '10'})
        self.assertEqual(sorted(item['card'].name for item in response.context['similar_cards']), ['Dez', 'Doze'])

    def seed_colors(self):
        for identity in ('', 'W', 'U', 'U,W', 'B,U,W', 'G', 'B,G,R,U,W'):
            make_print(identity or 'incolor', color_identity=identity)
        printings.recompute_primary()

    def test_cores_no_maximo_exatas_e_inclui(self):
        self.seed_colors()
        self.assertEqual(self.found(color=['W', 'U'], color_mode='at_most'), ['U', 'U,W', 'W', 'incolor'])
        self.assertEqual(self.found(color=['U', 'W'], color_mode='exact'), ['U,W'])
        self.assertEqual(self.found(color=['W', 'U']), ['B,G,R,U,W', 'B,U,W', 'U,W'])
        self.assertEqual(self.found(color=['G'], color_mode='at_most'), ['G', 'incolor'])
        self.assertEqual(self.found(color=['W', 'U', 'B', 'R', 'G'], color_mode='at_most'),
                         ['B,G,R,U,W', 'B,U,W', 'G', 'U', 'U,W', 'W', 'incolor'])

    def test_incolor(self):
        self.seed_colors()
        # Sozinho, so as cartas sem identidade (antes nao achava nenhuma)
        self.assertEqual(self.found(color=['C']), ['incolor'])
        self.assertEqual(self.found(color=['C'], color_mode='exact'), ['incolor'])
        self.assertEqual(self.found(color=['C'], color_mode='at_most'), ['incolor'])
        # Com outra cor, soma as incolores ao resultado
        self.assertEqual(self.found(color=['C', 'G']), ['B,G,R,U,W', 'G', 'incolor'])
        self.assertEqual(self.found(color=['C', 'G'], color_mode='exact'), ['G', 'incolor'])

    def test_no_maximo_nao_percorre_as_cartas(self):
        self.seed_colors()
        for index in range(60):
            make_print(f'Carta {index}', color_identity='B')
        printings.recompute_primary()
        params = {'color': ['W', 'U'], 'color_mode': 'at_most'}
        self.client.get(self.url, params)
        with CaptureQueriesContext(connection) as captured:
            response = self.client.get(self.url, params)
        self.assertEqual(response.context['result_count'], 4)
        self.assertLessEqual(len(captured), 7)


class JunkInTheUrlTests(TableTestCase):
    """Lixo nos parametros da URL: a pagina abre normal e o filtro invalido e ignorado."""

    JUNK = ['abc', ' ', '1e999', '-1e999', 'nan', 'inf', '-inf', '9' * 40, '-' + '9' * 40, '1,5', '0x10',
            '\u0661\u0662\u0663', '\u00b2', '%', '_', "'", '"', '\x00', 'a\x00b', '<script>', 'x' * 3000, '[]',
            'null', '1;DROP TABLE cards_card', '\n', '--']

    def setUp(self):
        self.login(make_profile('Ana'))
        printings.forget()
        for index, power in enumerate(('1', '5', '12')):
            make_print(f'Bicho {power}', power=power, toughness=power, cmc=index + 1, edhrec_rank=index + 1)
        make_print('Magica', type_line='Instant', cmc=2, edhrec_rank=9, oracle_text='Create a token.')
        printings.recompute_primary()
        self.everything = ['Bicho 1', 'Bicho 5', 'Bicho 12', 'Magica']

    def test_catalogo_ignora_numero_invalido(self):
        url = reverse('card_catalog')
        for param in ('cmc_min', 'cmc_max', 'power_min', 'power_max', 'tough_min', 'tough_max', 'page'):
            for junk in self.JUNK:
                with self.subTest(param=param, junk=junk[:20]):
                    response = self.client.get(url, {param: junk})
                    self.assertEqual(response.status_code, 200)
                    self.assertEqual(names(response), self.everything)
                    if param != 'page':
                        # Nem volta para o formulario como se fosse um filtro ligado
                        self.assertEqual(response.context[param], '')

    def test_catalogo_com_lixo_em_tudo_de_uma_vez(self):
        url = reverse('card_catalog')
        params = ['q', 'color', 'color_mode', 'colorless', 'type', 'subtype', 'cmc_min', 'cmc_max', 'power_min',
                  'power_max', 'tough_min', 'tough_max', 'rarity', 'set', 'oracle', 'order', 'dir', 'view', 'page']
        for junk in self.JUNK:
            with self.subTest(junk=junk[:20]):
                self.assertEqual(self.client.get(url, {name: junk for name in params}).status_code, 200)

    def test_o_filtro_valido_ao_lado_do_invalido_continua_valendo(self):
        response = self.client.get(reverse('card_catalog'), {'power_min': '5', 'cmc_max': 'abc', 'page': 'xyz'})
        self.assertEqual(names(response), ['Bicho 5', 'Bicho 12'])
        self.assertEqual(response.context['power_min'], '5')
        self.assertEqual(response.context['cmc_max'], '')
        # Numero com casas e com espacos em volta vale
        response = self.client.get(reverse('card_catalog'), {'cmc_min': ' 1.5 '})
        self.assertEqual(names(response), ['Bicho 5', 'Bicho 12', 'Magica'])
        self.assertEqual(response.context['cmc_min'], '1.5')

    def test_pagina_fora_do_intervalo(self):
        for index in range(60):
            make_print(f'Carta {index:02d}', edhrec_rank=100 + index)
        printings.recompute_primary()
        url = reverse('card_catalog')
        first = names(self.client.get(url))
        last = names(self.client.get(url, {'page': '2'}))
        self.assertEqual(len(last), 64 - 48)
        for junk in ('abc', '0', '-3', '1.5', '', 'nan'):
            with self.subTest(page=junk):
                self.assertEqual(names(self.client.get(url, {'page': junk})), first)
        # Alem do fim abre a ultima, em vez de "pagina nao encontrada"
        for beyond in ('3', '999', '9' * 40, 'last'):
            with self.subTest(page=beyond):
                response = self.client.get(url, {'page': beyond})
                self.assertEqual(response.status_code, 200)
                self.assertEqual(names(response), last)
        # A pesquisa rapida tambem
        self.assertEqual(self.client.get(reverse('card_list'), {'page': 'abc'}).status_code, 200)
        self.assertEqual(self.client.get(reverse('card_list'), {'page': '999'}).status_code, 200)

    def test_raridade_desconhecida_e_ignorada(self):
        response = self.client.get(reverse('card_catalog'), {'rarity': ['lendaria', 'rare']})
        self.assertEqual(names(response), self.everything)
        self.assertEqual(response.context['selected_rarities'], ['rare'])
        response = self.client.get(reverse('card_catalog'), {'rarity': 'lendaria'})
        self.assertEqual(names(response), self.everything)
        self.assertEqual(names(self.client.get(reverse('card_list'), {'rarity': 'lendaria'})), self.everything)

    def test_parecidas_e_arquetipos_ignoram_numero_invalido(self):
        cases = (
            (reverse('card_assistant'), {'similar_to': 'Bicho 5'}, ('cmc_min', 'cmc_max', 'power_min', 'power_max')),
            (reverse('archetype_finder'), {'theme': 'tokens'}, ('cmc_min', 'cmc_max')),
            (reverse('archetype_finder'), {}, ('cmc_min', 'cmc_max')),
        )
        for url, base, params in cases:
            normal = self.client.get(url, base)
            self.assertEqual(normal.status_code, 200)
            for param in params:
                for junk in self.JUNK:
                    with self.subTest(url=url, param=param, junk=junk[:20]):
                        response = self.client.get(url, {**base, param: junk})
                        self.assertEqual(response.status_code, 200)
                        self.assertEqual(response.context['filters'][param], '')
        # O filtro valido continua valendo
        response = self.client.get(reverse('card_assistant'), {'similar_to': 'Bicho 5', 'power_min': '10', 'cmc_max': 'x'})
        self.assertEqual([item['card'].name for item in response.context['similar_cards']], ['Bicho 12'])

    def test_filtros_dos_comandantes_ignoram_numero_invalido(self):
        from django.http import QueryDict

        from . import commanders
        from .views import clean_commander_params

        numbers = ('cmc_min', 'cmc_max', 'pmin', 'pmax', 'tmin', 'tmax', 'power_min', 'power_max',
                   'tough_min', 'tough_max', 'price', 'mv', 'nc', 'page')
        for param in numbers:
            for junk in self.JUNK:
                with self.subTest(param=param, junk=junk[:20]):
                    query = QueryDict(mutable=True)
                    query[param] = junk
                    commanders.parse_filters(clean_commander_params(query))  # nao levanta
        # Sem a limpeza, o leitor de filtros quebrava com estes
        with self.assertRaises((ValueError, OverflowError)):
            commanders.parse_filters(QueryDict('cmc_min=inf'))
        # E o valor valido passa inteiro
        filters = commanders.parse_filters(clean_commander_params(QueryDict('mv=3&mv=abc&cmc_min=2&pmin=4&nc=2')))
        self.assertEqual(filters['power_min'], 4)
        cleaned = clean_commander_params(QueryDict('mv=3&mv=abc&cmc_min=nan&pmin=4'))
        self.assertEqual(cleaned.getlist('mv'), ['3'])
        self.assertNotIn('cmc_min', cleaned)
        self.assertEqual(cleaned['pmin'], '4')


class CardPageLegalityTests(TableTestCase):
    """Pagina da carta: a legalidade vem do banco (Commander), sem formato inventado."""

    def setUp(self):
        self.login(make_profile('Ana'))
        printings.forget()

    def page(self, card):
        response = self.client.get(reverse('card_detail', args=[card.id]))
        self.assertEqual(response.status_code, 200)
        return response

    def test_banida_aparece_como_banida_e_em_destaque(self):
        card = make_print('Lotus Negra', commander_legal='banned', set_code='2ed')
        response = self.page(card)
        self.assertEqual(response.context['commander_status'], 'banned')
        self.assertContains(response, 'Banida no Commander', count=2)  # o aviso no alto e a etiqueta
        self.assertContains(response, 'class="cd-banned"')
        self.assertNotContains(response, 'Válida no Commander')

    def test_valida_e_fora_do_formato(self):
        response = self.page(make_print('Anel Solar', commander_legal='legal'))
        self.assertEqual(response.context['commander_status'], 'legal')
        self.assertContains(response, 'Válida no Commander')
        self.assertNotContains(response, 'Banida no Commander')
        self.assertNotContains(response, 'class="cd-banned"')

        response = self.page(make_print('Carta de Brincadeira', commander_legal='not_legal'))
        self.assertEqual(response.context['commander_status'], 'not_legal')
        self.assertContains(response, 'Não vale no Commander')
        self.assertNotContains(response, 'Válida no Commander')

    def test_sem_dado_no_banco_nao_inventa(self):
        response = self.page(make_print('Carta Antiga', commander_legal=''))
        self.assertEqual(response.context['commander_status'], '')
        self.assertContains(response, 'Sem informação de legalidade')
        self.assertNotContains(response, 'Válida no Commander')
        self.assertNotContains(response, 'Banida no Commander')

    def test_os_formatos_estimados_sairam(self):
        # Colecao antiga: antes ganhava "Modern" apagado e "Vintage"/"Legacy" acesos
        response = self.page(make_print('Carta de 93', commander_legal='legal', set_code='lea'))
        for invented in ('Vintage', 'Legacy', 'Modern', 'Standard', 'estimativa'):
            self.assertNotContains(response, invented)
        self.assertNotIn('formats_legal', response.context)

    def test_vale_a_carta_e_nao_so_a_impressao_aberta(self):
        oracle = uuid.uuid4()
        old = make_print('Cripta', oracle=oracle, set_code='old', commander_legal='')
        make_print('Cripta', oracle=oracle, set_code='new', commander_legal='banned', released=date(2024, 1, 1))
        # Outra carta com o mesmo nome nao entra na conta
        make_print('Cripta', oracle=uuid.uuid4(), set_code='jok', commander_legal='legal')
        self.assertEqual(self.page(old).context['commander_status'], 'banned')

    def test_game_changer(self):
        # (o texto "Game Changer" tambem esta no script das relacionadas: conferir a etiqueta)
        response = self.page(make_print('Torre', commander_legal='legal', game_changer=True))
        self.assertContains(response, 'class="chip chip-brass" title="Está na lista de Game Changers')
        response = self.page(make_print('Outra', commander_legal='legal'))
        self.assertNotContains(response, 'class="chip chip-brass" title="Está na lista de Game Changers')


class CardPagePrintsTests(TableTestCase):
    """Pagina da carta: as outras impressoes, com a marca da principal."""

    def setUp(self):
        self.profile = make_profile('Ana')
        self.login(self.profile)
        printings.forget()

    def seed(self, count):
        """`count` impressoes da mesma carta, da mais antiga (ano 1994) para a mais nova."""
        self.oracle = uuid.uuid4()
        self.prints = [
            make_print('Anel Solar', oracle=self.oracle, set_code=f's{index:02d}', released=date(1994 + index, 1, 1),
                       commander_legal='legal')
            for index in range(count)
        ]
        # Outra carta com o mesmo nome (acontece nas cartas de brincadeira): nao e impressao desta
        self.other = make_print('Anel Solar', oracle=uuid.uuid4(), set_code='jok')
        printings.recompute_primary()

    def test_lista_as_outras_impressoes_da_mais_recente_para_a_mais_antiga(self):
        self.seed(5)
        opened = self.prints[1]
        response = self.client.get(reverse('card_detail', args=[opened.id]))
        listed = [version.id for version in response.context['other_versions']]
        self.assertEqual(listed, [self.prints[i].id for i in (4, 3, 2, 0)])
        self.assertNotIn(self.other.id, listed)
        self.assertEqual(response.context['other_versions_total'], 4)
        self.assertEqual(response.context['other_versions_hidden'], 0)
        # Cada uma abre a propria pagina, onde a arte aparece grande
        for version in self.prints:
            link = 'href="%s"' % reverse('card_detail', args=[version.id])
            if version.id == opened.id:
                self.assertNotContains(response, link)
            else:
                self.assertContains(response, link)
                self.assertContains(self.client.get(reverse('card_detail', args=[version.id])), version.image_normal)
        self.assertNotContains(response, 'prints=all')

    def test_pelo_nome_abre_a_principal_e_as_outras_continuam_la(self):
        self.seed(4)
        response = self.client.get(reverse('card_detail_by_name', args=['Anel Solar']))
        self.assertEqual(response.context['card'].id, self.prints[3].id)
        self.assertTrue(response.context['card'].is_primary)
        self.assertEqual([v.id for v in response.context['other_versions']], [self.prints[i].id for i in (2, 1, 0)])

    def test_a_carta_reversivel_com_outro_nome_e_a_mesma_carta(self):
        self.seed(2)
        twin = make_print('Anel Solar // Anel Solar', oracle=self.oracle, set_code='rev', layout='reversible_card')
        response = self.client.get(reverse('card_detail', args=[self.prints[0].id]))
        self.assertIn(twin.id, [version.id for version in response.context['other_versions']])

    def test_carta_sem_oracle_id_junta_pelo_nome(self):
        first = make_print('Sem Oracle', oracle='', set_code='aaa')
        second = make_print('Sem Oracle', oracle='', set_code='bbb')
        response = self.client.get(reverse('card_detail', args=[first.id]))
        self.assertEqual([version.id for version in response.context['other_versions']], [second.id])

    def test_muitas_impressoes_mostra_as_recentes_e_todas_a_pedido(self):
        self.seed(40)
        url = reverse('card_detail', args=[self.prints[0].id])
        response = self.client.get(url)
        shown = response.context['other_versions']
        self.assertEqual(len(shown), 24)
        self.assertEqual(shown[0].id, self.prints[39].id)
        self.assertEqual(response.context['other_versions_total'], 39)
        self.assertEqual(response.context['other_versions_hidden'], 15)
        self.assertContains(response, 'href="?prints=all#impressoes"')
        self.assertContains(response, 'class="cd-strip"')

        response = self.client.get(url, {'prints': 'all'})
        self.assertEqual(len(response.context['other_versions']), 39)
        self.assertEqual(response.context['other_versions_hidden'], 0)
        self.assertContains(response, 'class="cd-prints"')
        for version in self.prints[1:]:
            self.assertContains(response, 'href="%s"' % reverse('card_detail', args=[version.id]))
        # Lixo no parametro e ignorado
        self.assertEqual(len(self.client.get(url, {'prints': 'abc'}).context['other_versions']), 24)

    def test_consultas_nao_crescem_com_o_numero_de_impressoes(self):
        self.seed(3)
        url = reverse('card_detail', args=[self.prints[0].id])
        self.client.get(url)
        with CaptureQueriesContext(connection) as few:
            self.client.get(url, {'prints': 'all'})
        for index in range(60):
            make_print('Anel Solar', oracle=self.oracle, set_code=f'x{index:02d}', released=date(2000, 1, 1 + index % 28))
        with CaptureQueriesContext(connection) as many:
            response = self.client.get(url, {'prints': 'all'})
        self.assertEqual(len(response.context['other_versions']), 62)
        self.assertEqual(len(many), len(few))
        # sessao, perfil (2), a carta, as impressoes dela e os decks
        self.assertLessEqual(len(many), 7)         # a setima e o texto em portugues

    def test_quem_usa_conta_qualquer_impressao_e_cada_deck_uma_vez(self):
        from decks.models import Deck, DeckCard

        self.seed(3)
        commander = make_print('Comandante', type_line='Legendary Creature')
        deck = Deck.objects.create(owner=self.profile, name='Deck da Ana', commander=commander)
        # O deck tem duas impressoes da carta, nenhuma delas a principal
        DeckCard.objects.create(deck=deck, card=self.prints[0])
        DeckCard.objects.create(deck=deck, card=self.prints[1])
        # A carta de mesmo nome e outra carta
        other_deck = Deck.objects.create(owner=self.profile, name='Deck de brincadeira', commander=commander)
        DeckCard.objects.create(deck=other_deck, card=self.other)
        archived = Deck.objects.create(owner=self.profile, name='Arquivado', commander=commander, is_archived=True)
        DeckCard.objects.create(deck=archived, card=self.prints[2])

        response = self.client.get(reverse('card_detail_by_name', args=['Anel Solar']))
        self.assertEqual(response.context['card'].id, self.prints[2].id)
        self.assertEqual([row.deck.name for row in response.context['decks_using']], ['Deck da Ana'])
        self.assertContains(response, 'Deck da Ana', count=1)
