"""PAGINAS: Ajuda > Novidades."""
from datetime import date

from django.test import SimpleTestCase
from django.urls import reverse

from game.tests import TableTestCase, make_profile

from . import guide, news


class NewsTests(SimpleTestCase):
    def test_dias_em_ordem_sem_repeticao_e_linhas_completas(self):
        days = [date.fromisoformat(day) for day, _, _ in news.NEWS]
        self.assertEqual(days, sorted(set(days), reverse=True))
        for day, title, rows in news.NEWS:
            self.assertTrue(title and rows, day)
            for kind, text, _ in rows:
                self.assertIn(kind, news.ICONS)
                self.assertTrue(text.endswith('.'), text)


class NewsPageTests(TableTestCase):
    def test_pagina_menu_e_todos_os_enderecos_abrem(self):
        self.login(make_profile('Ana'))
        response = self.client.get(reverse('help_news'))
        self.assertContains(response, 'href="/ajuda/novidades/" class="menu-item is-active"')
        self.assertContains(response, news.NEWS[0][1])
        sections = {'#' + key for key in guide.ORDER}
        for url in sorted({url for _, _, rows in news.NEWS for _, _, url in rows if url}):
            path, _, anchor = url.partition('#')
            self.assertIn(self.client.get(path).status_code, (200, 302), url)
            if anchor:
                self.assertIn('#' + anchor, sections, url)

    def test_sem_perfil_vai_para_a_entrada(self):
        self.assertEqual(self.client.get(reverse('help_news')).status_code, 302)
