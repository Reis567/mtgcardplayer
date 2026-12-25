"""PAGINAS: catalogo de cartas em modo lista (linha feita para ler)."""
from django.urls import reverse

from game.tests import TableTestCase, make_card, make_profile

from .templatetags.card_filters import cost_faces, name_faces, rules_line


class Stub:
    def __init__(self, oracle_text=None, back_face_oracle_text=None):
        self.oracle_text = oracle_text
        self.back_face_oracle_text = back_face_oracle_text


class ListFiltersTests(TableTestCase):
    def test_texto_de_regras_sem_lembrete_e_com_simbolos(self):
        html = rules_line(Stub('Flying (This creature can\'t be blocked except by creatures with flying or reach.)\n{T}: Add {G}.'))
        self.assertNotIn('blocked', html)                         # o lembrete entre parenteses sai
        self.assertIn('Flying<i class="cl-dot"></i>', html)        # uma habilidade depois da outra
        self.assertIn('card-symbols/T.svg', html)
        self.assertIn('card-symbols/G.svg', html)
        self.assertNotIn('{', html.replace('alt="{T}"', '').replace('alt="{G}"', ''))

    def test_texto_que_e_so_lembrete_continua_aparecendo(self):
        html = rules_line(Stub('({T}: Add {G}.)'))
        self.assertIn(': Add ', html)
        self.assertNotIn('(', html)

    def test_texto_e_escapado(self):
        html = rules_line(Stub('<script>alert(1)</script> & "aspas"'))
        self.assertNotIn('<script>', html)
        self.assertIn('&lt;script&gt;', html)
        self.assertIn('&amp;', html)
        # Simbolo inventado nao vira endereco de imagem
        self.assertNotIn('<img', rules_line(Stub('{"><b>x}')))

    def test_texto_longo_e_cortado_no_servidor(self):
        html = rules_line(Stub('\n'.join(['palavra ' * 30] * 6)))
        self.assertLess(len(html), 700)
        self.assertIn('…', html)

    def test_sem_texto_na_frente_usa_o_verso_e_sem_nada_fica_vazio(self):
        self.assertIn('Verso', rules_line(Stub(None, 'Verso fala.')))
        self.assertEqual(rules_line(Stub()), '')

    def test_custo_e_nome_de_duas_metades(self):
        html = cost_faces('{1}{G} // {1}{W}')
        self.assertEqual(html.count('<img'), 4)
        self.assertEqual(html.count('cl-slash'), 1)
        self.assertEqual(cost_faces('{2}{U}').count('cl-slash'), 0)
        self.assertEqual(cost_faces(None), '')
        self.assertEqual(cost_faces(''), '')
        self.assertEqual(name_faces('Bind // Liberate'), ['Bind', 'Liberate'])
        self.assertEqual(name_faces('Sol Ring'), ['Sol Ring'])


class CatalogListTests(TableTestCase):
    def setUp(self):
        self.login(make_profile('Ana'))
        common = {'is_primary': True, 'image_normal': 'https://cards.scryfall.io/normal/front/a/b/x.jpg',
                  'image_small': 'https://cards.scryfall.io/small/front/a/b/x.jpg'}
        make_card('Urso de Teste', 'Creature — Bear', mana_cost='{1}{G}', power='2', toughness='2', color_identity='G',
                  oracle_text='Trample (Excess damage goes to the player.)\n{T}: Add {G}.', **common)
        make_card('Floresta de Teste', 'Basic Land — Forest', oracle_text='({T}: Add {G}.)', color_identity='G', **common)
        make_card('Frente <b> // Verso', 'Instant // Land', mana_cost='{1}{U}', layout='modal_dfc', color_identity='U',
                  back_face_name='Verso', back_face_image_normal='https://cards.scryfall.io/normal/back/a/b/x.jpg', **common)
        make_card('Andarilha de Teste', 'Legendary Planeswalker — Teste', mana_cost='{3}{W}', loyalty='4', color_identity='W',
                  oracle_text='+1: Draw a card.', **common)

    def test_linha_da_lista_traz_tudo_para_ler(self):
        page = self.client.get(reverse('card_catalog'), {'view': 'list'})
        self.assertContains(page, 'card-grid is-list')
        self.assertContains(page, 'class="card-tile-name truncate cl-name">Urso de Teste</span>')
        self.assertContains(page, 'Trample<i class="cl-dot"></i>')                  # regras resumidas
        self.assertNotContains(page, 'Excess damage')
        self.assertContains(page, '<b class="cl-pt" title="Poder e resistência">2/2</b>')
        self.assertContains(page, '<small>Lealdade</small>4</b>')
        self.assertContains(page, 'sizes="62px"')                                    # miniatura pequena na lista
        self.assertContains(page, 'small/front/a/b/x.jpg 146w')
        self.assertContains(page, '2 faces', count=1)                                # so a carta de duas faces
        self.assertContains(page, 'Frente &lt;b&gt;<span class="cl-back"> // Verso</span>')
        self.assertNotContains(page, 'Frente <b>')

    def test_grade_continua_com_a_imagem_normal(self):
        page = self.client.get(reverse('card_catalog'))
        self.assertNotContains(page, 'card-grid is-list')
        self.assertContains(page, 'sizes="(max-width: 720px) 46vw, 230px"')
        self.assertNotContains(page, 'sizes="62px"')
