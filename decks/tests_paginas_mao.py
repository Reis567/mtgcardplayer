"""PAGINAS: Ferramentas > Teste de mao (decks/hand.py)."""
import uuid
from math import comb

from django.urls import reverse

from game.tests import TableTestCase, make_card, make_deck, make_profile

from . import hand
from .models import Deck, DeckCard


def hyper(population, successes, draws, k):
    """Chance exata de tirar exatamente k sucessos."""
    return comb(successes, k) * comb(population - successes, draws - k) / comb(population, draws)


class HandBase(TableTestCase):
    def setUp(self):
        hand._numbers_cache.clear()
        self.ana, self.bia = make_profile('Ana'), make_profile('Bia')
        self.deck = make_deck(self.ana, 'Simic de teste', colors='GU')
        self.forest = make_card('Forest', 'Basic Land — Forest', oracle_text='({T}: Add {G}.)')
        self.island = make_card('Island', 'Basic Land — Island', oracle_text='({T}: Add {U}.)')
        self.tower = make_card('Command Tower', 'Land',
                               oracle_text="{T}: Add one mana of any color in your commander's color identity.")
        self.maze = make_card('Maze of Ith', 'Land', oracle_text='{T}: Untap target attacking creature.')
        self.bear = make_card('Grizzly Bears', 'Creature — Bear', mana_cost='{1}{G}', cmc=2,
                              image_normal='https://cards.example/bear.jpg')
        self.titan = make_card('Big Titan', 'Creature — Giant', mana_cost='{6}{G}{G}', cmc=8)
        self.signet = make_card('Simic Signet', 'Artifact', mana_cost='{2}', cmc=2,
                                oracle_text='{1}, {T}: Add {G}{U}.')

    def fill(self, deck, rows):
        for card, quantity in rows:
            DeckCard.objects.create(deck=deck, card=card, quantity=quantity, board=DeckCard.MAIN)

    def full(self):
        """99 cartas: 20 Forest, 10 Island, 5 Command Tower, 1 Maze of Ith, 40 ursos, 20 titas, 3 signets."""
        self.fill(self.deck, [(self.forest, 20), (self.island, 10), (self.tower, 5), (self.maze, 1),
                              (self.bear, 40), (self.titan, 20), (self.signet, 3)])
        return self.deck

    def page(self, deck=None, who=None):
        self.login(who or self.ana)
        return self.client.get(reverse('hand_test'), {'deck': str(deck.id)} if deck else {})


class LibraryTests(HandBase):
    def test_uma_entrada_por_copia_so_da_lista_principal(self):
        self.full()
        DeckCard.objects.create(deck=self.deck, card=make_card('Carta do banco', 'Instant'), quantity=3,
                                board='sideboard')
        library = hand.deck_library(self.deck)
        self.assertEqual(len(library), 99)
        self.assertEqual(sum(card['land'] for card in library), 36)
        self.assertNotIn('Carta do banco', {card['name'] for card in library})
        self.assertNotIn(self.deck.commander.name, {card['name'] for card in library})   # o comandante nao e comprado

    def test_cores_do_terreno_pelo_texto_dentro_da_identidade(self):
        self.assertEqual(hand.land_colors(self.forest, 'UG'), 'G')
        self.assertEqual(hand.land_colors(self.island, 'UG'), 'U')
        self.assertEqual(hand.land_colors(self.tower, 'UG'), 'UG')
        self.assertEqual(hand.land_colors(self.maze, 'UG'), '')
        orchard = make_card('Exotic Orchard', 'Land',
                            oracle_text='{T}: Add one mana of any color that a land an opponent controls could produce.')
        wilds = make_card('Evolving Wilds', 'Land', oracle_text='{T}, Sacrifice this land: Search your library for '
                          'a basic land card, put it onto the battlefield tapped, then shuffle.')
        dual = make_card('Breeding Pool', 'Land — Forest Island', oracle_text='({T}: Add {G} or {U}.)')
        self.assertEqual(hand.land_colors(orchard, 'UG'), 'UG')
        self.assertEqual(hand.land_colors(wilds, 'UG'), 'UG')
        self.assertEqual(hand.land_colors(dual, 'UG'), 'UG')
        self.assertEqual(hand.land_colors(dual, 'G'), 'G')     # fora da identidade nao conta

    def test_magica_nao_e_fonte_de_cor(self):
        self.full()
        signet = next(card for card in hand.deck_library(self.deck) if card['name'] == 'Simic Signet')
        self.assertEqual((signet['land'], signet['colors']), (False, ''))


class SimulationTests(HandBase):
    def numbers(self):
        self.full()
        return hand.hand_numbers(self.deck, hand.deck_library(self.deck))

    def test_terrenos_na_mao_inicial_batem_com_a_conta_exata(self):
        numbers = self.numbers()
        self.assertEqual(numbers['hands'], hand.HANDS)
        self.assertAlmostEqual(sum(row['pct'] for row in numbers['opening']), 100.0, delta=0.5)
        for row in numbers['opening']:
            exact = 100 * hyper(99, 36, 7, row['lands'])
            self.assertAlmostEqual(row['pct'], exact, delta=1.5, msg='%d terrenos' % row['lands'])
            self.assertEqual(row['keep'], 2 <= row['lands'] <= 5)
        self.assertAlmostEqual(numbers['average_lands'], 7 * 36 / 99, delta=0.06)
        keep = 100 * sum(hyper(99, 36, 7, k) for k in range(2, 6))
        self.assertAlmostEqual(numbers['keepable'], keep, delta=1.5)
        # mulligan gratis: quem nao ficou tenta outra mao de 7
        self.assertAlmostEqual(numbers['keep_after_free'], keep + (100 - keep) * keep / 100, delta=1.5)

    def test_terreno_em_dia_e_a_chance_de_n_terrenos_em_7_mais_n_cartas(self):
        numbers = self.numbers()
        self.assertEqual([row['turn'] for row in numbers['on_curve']], list(range(1, hand.TURNS + 1)))
        for row in numbers['on_curve']:
            turn = row['turn']
            exact = 100 * sum(hyper(99, 36, 7 + turn, k) for k in range(turn, 7 + turn + 1))
            self.assertAlmostEqual(row['pct'], exact, delta=1.5, msg='turno %d' % turn)
        values = [row['pct'] for row in numbers['on_curve']]
        self.assertEqual(values, sorted(values, reverse=True))

    def test_cores_contam_so_terrenos_que_geram_a_cor(self):
        numbers = self.numbers()
        by_color = {row['color']: row for row in numbers['colors']}
        self.assertEqual(list(by_color), ['U', 'G'])                 # ordem WUBRG
        self.assertEqual(by_color['G']['sources'], 25)               # 20 Forest + 5 Command Tower
        self.assertEqual(by_color['U']['sources'], 15)               # 10 Island + 5 Command Tower
        for color, sources in (('G', 25), ('U', 15)):
            self.assertAlmostEqual(by_color[color]['opening'], 100 * (1 - hyper(99, sources, 7, 0)), delta=1.5)
            self.assertAlmostEqual(by_color[color]['turn3'], 100 * (1 - hyper(99, sources, 10, 0)), delta=1.5)
        self.assertEqual([row['turn'] for row in numbers['all_colors']], [2, 3, 4, 5])
        both = [row['pct'] for row in numbers['all_colors']]
        self.assertEqual(both, sorted(both))
        self.assertLessEqual(both[1], by_color['U']['turn3'])        # ter as duas e mais dificil que ter uma

    def test_curva_vem_da_lista_sem_os_terrenos(self):
        curve = self.numbers()['curve']
        self.assertEqual((curve['spells'], curve['lands']), (63, 36))
        self.assertEqual({row['cmc']: row['count'] for row in curve['bars'] if row['count']}, {'2': 43, '7+': 20})
        self.assertAlmostEqual(curve['average'], (43 * 2 + 20 * 8) / 63, places=2)
        self.assertEqual(max(row['bar'] for row in curve['bars']), 100.0)

    def test_mesma_lista_da_os_mesmos_numeros_e_lista_mudada_refaz(self):
        first = self.numbers()
        hand._numbers_cache.clear()
        again = hand.hand_numbers(self.deck, hand.deck_library(self.deck))
        self.assertEqual(first, again)                               # semente fixa por deck
        DeckCard.objects.filter(deck=self.deck, card=self.forest).update(quantity=5)
        DeckCard.objects.filter(deck=self.deck, card=self.bear).update(quantity=55)
        self.deck.save()                                             # updated_at novo
        changed = hand.hand_numbers(self.deck, hand.deck_library(self.deck))
        self.assertEqual(changed['curve']['lands'], 21)
        self.assertLess(changed['average_lands'], first['average_lands'])

    def test_deck_incolor_nao_tem_bloco_de_cores(self):
        deck = make_deck(self.ana, 'Incolor', colors='')
        self.fill(deck, [(self.maze, 30), (self.signet, 69)])
        numbers = hand.hand_numbers(deck, hand.deck_library(deck))
        self.assertEqual((numbers['colors'], numbers['all_colors']), ([], []))


class PageTests(HandBase):
    def test_sem_perfil_vai_para_a_entrada(self):
        response = self.client.get(reverse('hand_test'))
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response['Location'].startswith(reverse('login')))

    def test_sem_deck_mostra_so_a_escolha_com_os_meus_e_os_do_grupo(self):
        self.full()
        other = make_deck(self.bia, 'Deck da Bia')
        archived = make_deck(self.ana, 'Deck arquivado')
        Deck.objects.filter(id=archived.id).update(is_archived=True)
        response = self.page()
        self.assertEqual(response.status_code, 200)
        self.assertEqual([deck.id for deck in response.context['my_decks']], [self.deck.id])
        self.assertEqual([deck.id for deck in response.context['group_decks']], [other.id])
        self.assertContains(response, 'Decks do grupo')
        self.assertContains(response, 'Deck da Bia (Bia)')
        self.assertNotContains(response, 'Deck arquivado')
        self.assertNotContains(response, 'id="handTable"')
        self.assertNotContains(response, 'id="handData"')

    def test_deck_escolhido_traz_a_mesa_os_numeros_e_as_cartas(self):
        self.full()
        response = self.page(self.deck)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'id="handTable"')
        self.assertContains(response, 'id="handNumbers"')
        data = response.context['hand_data']
        self.assertEqual((len(data['cards']), data['hand']), (99, 7))
        self.assertEqual(data['commanders'][0]['name'], self.deck.commander.name)
        bear = next(card for card in data['cards'] if card['name'] == 'Grizzly Bears')
        self.assertEqual((bear['img'], bear['land'], bear['cmc']), ('https://cards.example/bear.jpg', False, 2))
        self.assertContains(response, 'Simulação de')
        self.assertContains(response, 'Terrenos na mão inicial')
        self.assertContains(response, 'Terreno em dia')
        self.assertContains(response, 'Cores do comandante')
        self.assertContains(response, 'Curva de mana')

    def test_deck_de_outro_jogador_tambem_abre(self):
        self.full()
        response = self.page(self.deck, who=self.bia)
        self.assertEqual(response.context['deck'].id, self.deck.id)
        self.assertContains(response, 'id="handTable"')

    def test_nome_de_carta_e_de_deck_saem_escapados(self):
        evil = make_card('Carta </script><script>alert(1)</script>', 'Instant', mana_cost='{U}', cmc=1)
        deck = make_deck(self.ana, 'Deck <b>negrito</b>', colors='U')
        self.fill(deck, [(self.island, 30), (evil, 10)])
        response = self.page(deck)
        html = response.content.decode()
        self.assertNotIn('<script>alert(1)</script>', html)
        self.assertNotIn('<b>negrito</b>', html)
        self.assertIn('Deck &lt;b&gt;negrito&lt;/b&gt;', html)

    def test_deck_pequeno_demais_avisa_em_vez_de_quebrar(self):
        self.fill(self.deck, [(self.forest, 4)])
        response = self.page(self.deck)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'id="handTooSmall"')
        self.assertNotContains(response, 'id="handTable"')
        self.assertNotIn('numbers', response.context)

    def test_deck_que_nao_existe_arquivado_ou_endereco_quebrado_avisa(self):
        self.full()
        Deck.objects.filter(id=self.deck.id).update(is_archived=True)
        self.login(self.ana)
        for wanted in (str(uuid.uuid4()), str(self.deck.id), 'nao-e-um-id', "1' OR '1'='1"):
            response = self.client.get(reverse('hand_test'), {'deck': wanted})
            self.assertEqual(response.status_code, 200, wanted)
            self.assertContains(response, 'id="handMissing"')
            self.assertNotContains(response, 'id="handTable"')

    def test_deck_de_bot_nao_entra_na_lista_do_grupo(self):
        from accounts.models import PlayerProfile
        bot = PlayerProfile.objects.create(nickname='Bot Hard', is_bot=True)
        make_deck(bot, 'Deck do bot')
        self.assertEqual(self.page().context['group_decks'], [])

    def test_menu_e_pagina_do_deck_levam_ao_teste_de_mao(self):
        self.full()
        response = self.page(self.deck)
        self.assertContains(response, 'href="/decks/teste-de-mao/"')         # item do menu Ferramentas
        detail = self.client.get(reverse('deck_detail', args=[self.deck.id]))
        self.assertContains(detail, '%s?deck=%s' % (reverse('hand_test'), self.deck.id))
        self.assertContains(detail, 'id="handTestButton"')
