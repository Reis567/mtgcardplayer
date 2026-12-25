"""PAGINAS: Ajuda > Regras rapidas."""
from datetime import date

from django.test import SimpleTestCase
from django.urls import reverse

from cards import printings
from cards.models import Card
from game.tests import TableTestCase, make_card, make_profile

from . import rules
from .templatetags.ajuda_tags import rich


class RulesContentTests(SimpleTestCase):
    def test_glossario_sem_repeticao_e_com_regra_em_todas(self):
        words = [row for _, rows in rules.KEYWORDS for row in rows]
        names = [row[0].lower() for row in words]
        self.assertEqual(len(names), len(set(names)))
        self.assertGreater(len(words), 80)
        for word, _, rule, text in words:
            self.assertRegex(rule, r'^\d{3}\.\d+[a-z]?$', word)
            self.assertTrue(text.endswith('.'), word)

    def test_simbolos_de_mana_no_texto(self):
        html = rich('Pague {2} ou {W/B}: {T}. <b>{x}</b>')
        self.assertEqual(html.count('<img class="mana'), 3)
        self.assertIn('card-symbols/WB.svg', html)
        self.assertIn('&lt;b&gt;', html)


class RulesPageTests(TableTestCase):
    def setUp(self):
        super().setUp()
        for clear in (printings.forget, rules._catalog.clear):
            clear()
            self.addCleanup(clear)
        self.login(make_profile('Ana'))

    def card(self, name, rank=None, **extra):
        card = make_card(name)
        Card.objects.filter(pk=card.pk).update(edhrec_rank=rank, released_at=date(2020, 1, 1), **{'commander_legal': 'legal', **extra})
        return card

    def section(self, key):
        return next((s for s in rules.build_rules() if s['id'] == key), None)

    def test_pagina_com_secoes_menu_e_sem_lista_vazia(self):
        response = self.client.get(reverse('help_rules'))
        self.assertEqual(response.status_code, 200)
        for key in ('commander', 'deck', 'comeco-e-fim', 'palavras', 'marcadores'):
            self.assertContains(response, 'id="%s"' % key)
        self.assertNotContains(response, 'id="banidas"')          # catalogo sem o dado: a secao nao aparece
        self.assertNotContains(response, 'id="game-changers"')
        self.assertContains(response, 'href="/ajuda/regras/" class="menu-item is-active"')
        self.assertContains(response, 'id="guideSearch"')

    def test_exemplos_sao_as_legais_mais_usadas_com_a_palavra(self):
        self.card('Terceira', 30, keywords='Flying')
        self.card('Primeira', 10, keywords='Flying,Haste')
        self.card('Banida', 1, keywords='Flying', commander_legal='banned')
        self.card('Digital', 2, keywords='Flying', digital=True)
        self.card('Segunda', 20, keywords='Double strike,Flying')
        self.card('Quarta', 40, keywords='Flying')
        examples = rules.read_catalog()['examples']
        self.assertEqual([row['name'] for row in examples['Flying']], ['Primeira', 'Segunda', 'Terceira'])
        self.assertEqual([row['name'] for row in examples['Double strike']], ['Segunda'])
        self.assertEqual(examples['First strike'], [])             # "strike" nao casa pela metade

    def test_banidas_e_game_changers_vem_do_catalogo(self):
        lotus = self.card('Lotus <b>', commander_legal='banned')
        self.card('Trama', commander_legal='banned', type_line='Conspiracy')
        self.card('Anel', 5, game_changer=True)
        response = self.client.get(reverse('help_rules'))
        self.assertContains(response, '<a href="%s">Lotus &lt;b&gt;</a>' % reverse('card_detail', args=[lotus.pk]))
        self.assertNotContains(response, '>Trama<')
        self.assertContains(response, 'as 1 cartas do tipo Conspiracy')
        self.assertEqual([r['name'] for r in self.section('game-changers')['blocks'][1]['parts'][0]['rows']], ['Anel'])

    def test_lista_guardada_ate_o_catalogo_mudar(self):
        first = rules.catalog()
        with self.assertNumQueries(2):                              # so a conferencia barata de printings.facts
            self.assertIs(rules.catalog(), first)
        self.card('Nova', commander_legal='banned')
        self.assertEqual([row['name'] for row in rules.catalog()['banned']], ['Nova'])

    def test_sem_perfil_vai_para_a_entrada(self):
        self.client.logout()
        self.client.session.flush()
        self.client.cookies.clear()
        self.assertEqual(self.client.get(reverse('help_rules')).status_code, 302)
