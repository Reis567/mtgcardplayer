"""PAGINAS: Descobrir > Colecoes."""
from datetime import date, timedelta

from django.urls import reverse
from django.utils import timezone

from game.tests import TableTestCase, make_card, make_profile

from . import printings, sets
from .models import Card


class SetPagesTests(TableTestCase):
    def setUp(self):
        super().setUp()
        for clear in (printings.forget, sets.forget):
            clear()
            self.addCleanup(clear)
        Card.objects.all().delete()
        self.login(make_profile('Ana'))

    def card(self, name, code, day, like=None, **extra):
        card = make_card(name)
        fields = {'set_code': code, 'set_name': extra.pop('set_name', code.title()), 'released_at': day, 'oracle_id': like.oracle_id if like else card.scryfall_id,
                  'is_primary': True, **extra}
        Card.objects.filter(pk=card.pk).update(**fields)
        return Card.objects.get(pk=card.pk)

    def fill(self, code, day, count=sets.MIN_MAIN, **extra):
        return [self.card('%s %d' % (code, n), code, day, edhrec_rank=100 + n, **extra) for n in range(count)]

    def test_grupos_datas_e_cartas_novas(self):
        old = self.fill('velha', date(2001, 5, 1))
        self.fill('nova', date(2020, 5, 1))
        self.card('velha 0', 'nova', date(2020, 5, 1), like=old[0], edhrec_rank=1)
        self.fill('deck', date(2021, 1, 1), set_name='Nova Commander')
        self.fill('promo', date(2022, 1, 1), is_variant=True)
        self.fill('arena', date(2023, 1, 1), digital=True)
        self.fill('previa', timezone.localdate() + timedelta(days=30), 2)
        found = {row['code']: row for row in sets.all_sets()}
        self.assertEqual({code: row['kind'] for code, row in found.items()}, {
            'velha': sets.MAIN, 'nova': sets.MAIN, 'deck': sets.COMMANDER, 'promo': sets.SPECIAL, 'arena': sets.DIGITAL, 'previa': sets.MAIN})
        self.assertEqual((found['nova']['cards'], found['nova']['new']), (sets.MIN_MAIN + 1, sets.MIN_MAIN))
        self.assertEqual(found['nova']['cover_name'], 'nova 0')      # a mais usada entre as novas, nao a reimpressao
        self.assertTrue(found['previa']['soon'])
        self.assertEqual([row['code'] for row in sets.all_sets()][:2], ['previa', 'arena'])

    def test_lista_por_grupo_e_busca_em_todos(self):
        self.fill('velha', date(2001, 5, 1))
        self.fill('promo', date(2022, 1, 1), is_variant=True)
        page = self.client.get(reverse('set_list'))
        self.assertContains(page, '/cards/colecoes/velha/')
        self.assertNotContains(page, '/cards/colecoes/promo/')
        self.assertContains(page, '<h2 class="st-year">2001</h2>')
        self.assertContains(page, 'href="/cards/colecoes/" class="menu-item is-active"')
        self.assertContains(self.client.get(reverse('set_list'), {'q': 'PROMO'}), '/cards/colecoes/promo/')
        self.assertContains(self.client.get(reverse('set_list'), {'q': '<b>x'}), 'Nenhuma coleção encontrada')
        self.assertEqual(self.client.get(reverse('set_list'), {'grupo': 'zzz'}).context['kind'], sets.MAIN)

    def test_colecao_por_uso_uma_impressao_por_carta_e_so_novas(self):
        old = self.card('Antiga', 'velha', date(2001, 5, 1), edhrec_rank=1)
        self.card('Antiga', 'nova', date(2020, 5, 1), like=old, edhrec_rank=1)
        beta = self.card('Beta', 'nova', date(2020, 5, 1), edhrec_rank=5, cmc=1)
        self.card('Beta', 'nova', date(2020, 5, 1), like=beta, edhrec_rank=5, is_variant=True)
        self.card('Alfa', 'nova', date(2020, 5, 1), edhrec_rank=9, cmc=3)
        names = lambda **params: [card.name for card in self.client.get(reverse('set_detail', args=['nova']), params).context['cards']]
        self.assertEqual(names(), ['Antiga', 'Beta', 'Alfa'])
        self.assertEqual(names(novas='1'), ['Beta', 'Alfa'])
        self.assertEqual(names(ordem='nome', novas='1'), ['Alfa', 'Beta'])
        self.assertEqual(names(ordem='zzz', page='999'), ['Antiga', 'Beta', 'Alfa'])
        self.assertContains(self.client.get('/cards/colecoes/NOVA/'), '5ª mais usada')

    def test_colecao_que_nao_existe_e_404(self):
        self.assertEqual(self.client.get('/cards/colecoes/zzz/').status_code, 404)

    def test_pagina_da_carta_leva_a_colecao(self):
        card = self.card('Alfa', 'nova', date(2020, 5, 1))
        self.assertContains(self.client.get(reverse('card_detail', args=[card.pk])), 'href="/cards/colecoes/nova/"')
