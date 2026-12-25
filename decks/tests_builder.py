"""Testes do construtor de deck com os dados de uso (telas e respostas JSON).

Nada aqui usa rede: a fonte e o catalogo sao os gravados de cards/tests_usage.py
(respostas enxutas em cards/tests_data/usage/).
"""
import threading
from unittest import mock

from django.test import SimpleTestCase
from django.urls import reverse

from cards import deckplan
from cards import tests_usage as recorded  # so o modulo: assim os testes de la nao rodam duas vezes

from . import builder
from .models import Deck, DeckCard

ATRAXA = "Atraxa, Praetors' Voice"
PIR = 'Pir, Imaginative Rascal'
TOOTHY = 'Toothy, Imaginary Friend'
TYMNA = 'Tymna the Weaver'
KRAUM = "Kraum, Ludevic's Opus"
THRASIOS = 'Thrasios, Triton Hero'


class LandColorTests(SimpleTestCase):
    """Cores que um terreno fornece, para o resumo do deck conferir a base de mana."""

    def colors(self, type_line, text, identity='WUBRG'):
        return builder.land_colors(type_line, text, identity)

    def test_basico_e_terreno_com_tipo_basico(self):
        self.assertEqual(self.colors('Basic Land — Forest', '({T}: Add {G}.)'), 'G')
        self.assertEqual(self.colors('Land — Island Swamp', '({T}: Add {U} or {B}.)'), 'UB')

    def test_terreno_de_duas_cores_pelo_texto(self):
        self.assertEqual(self.colors('Land', '{T}: Add {G} or {W}.'), 'WG')

    def test_qualquer_cor_vale_so_as_do_deck(self):
        text = '{T}: Add one mana of any color in your commander\'s color identity.'
        self.assertEqual(self.colors('Land', text, 'WUBG'), 'WUBG')
        self.assertEqual(self.colors('Land', '{T}: Add one mana of any color.', 'UR'), 'UR')

    def test_cor_fora_do_deck_nao_conta(self):
        self.assertEqual(self.colors('Land — Mountain Forest', '({T}: Add {R} or {G}.)', 'G'), 'G')

    def test_so_incolor(self):
        self.assertEqual(self.colors('Land', '{T}: Add {C}{C}. Ancient Tomb deals 2 damage to you.'), '')
        self.assertEqual(self.colors('Land', '{T}: Add {C}.\n{4}, {T}: Target creature can\'t be blocked this turn.'), '')

    def test_terreno_que_busca(self):
        fetch = '{T}, Pay 1 life, Sacrifice this land: Search your library for an Island or Swamp card, put it onto the battlefield, then shuffle.'
        self.assertEqual(self.colors('Land', fetch), 'UB')
        wilds = '{T}, Sacrifice this land: Search your library for a basic land card, put it onto the battlefield tapped, then shuffle.'
        self.assertEqual(self.colors('Land', wilds, 'WB'), 'WB')

    def test_custo_de_habilidade_nao_e_cor(self):
        text = '{T}: Add {C}.\n{1}{R}, {T}: This land deals 1 damage to any target.'
        self.assertEqual(self.colors('Land', text), '')


class BuilderCase(recorded.CatalogCase):
    def setUp(self):
        super().setUp()
        self.login(self.profile)

    def params(self, name, partner=None, **extra):
        params = {'commander': self.card(name).id}
        if partner:
            params['partner'] = self.card(partner).id
        params.update(extra)
        return params

    def page(self, name, partner=None, **extra):
        response = self.client.get(reverse('deck_builder'), self.params(name, partner, **extra))
        self.assertEqual(response.status_code, 200)
        return response

    def api(self, route, name, partner=None, **extra):
        response = self.client.get(reverse(route), self.params(name, partner, **extra))
        self.assertEqual(response.status_code, 200, response.content[:300])
        return response.json()

    def source_never_answers(self):
        """A busca na fonte fica em andamento para sempre (como numa internet lenta)."""
        for patch in (mock.patch('cards.usage._submit', lambda *args: threading.Event()),
                      mock.patch.object(builder.BuilderApiView, 'wait', 0.0)):
            patch.start()
            self.addCleanup(patch.stop)


class BuilderPageTests(BuilderCase):
    def test_sem_comandante_mostra_a_busca(self):
        response = self.client.get(reverse('deck_builder'))
        self.assertContains(response, 'id="commanderInput"')
        self.assertNotIn('config', response.context)

    def test_sem_entrar_vai_para_o_login(self):
        self.client.logout()
        self.assertEqual(self.client.get(reverse('deck_builder')).status_code, 302)

    def test_comandante_traz_a_origem_e_o_deck_medio(self):
        config = self.page(ATRAXA).context['config']
        usage = config['usage']
        self.assertEqual((usage['source'], usage['pending']), ('usage', False))
        self.assertIn('47.765 decks de Atraxa', usage['text'])
        self.assertEqual(usage['credit']['name'], 'EDHREC')
        reference = usage['reference']
        self.assertEqual(reference['name'], 'Atraxa')
        self.assertEqual(reference['decks'], 47765)
        self.assertGreaterEqual(reference['lands'], 30)
        self.assertEqual(len(reference['curve']), 8)
        self.assertGreater(reference['avg'], 1.5)
        self.assertLess(reference['avg'], 5)
        self.assertEqual(config['size'], 99)
        self.assertEqual(config['floors'], deckplan.ROLE_FLOORS)
        # quantas cartas de cada funcao um deck medio dele tem (o aviso de "ramp demais" compara com isso)
        self.assertGreaterEqual(usage['usual']['ramp'], usage['floors']['ramp'])
        # as cotas deste comandante: nunca acima do piso padrao, nunca abaixo do piso minimo
        self.assertEqual(set(usage['floors']), set(deckplan.ROLE_FLOORS))
        for role, floor in usage['floors'].items():
            self.assertLessEqual(floor, deckplan.ROLE_FLOORS[role], role)
            self.assertGreaterEqual(floor, deckplan.ROLE_FLOORS_SOFT[role], role)
        self.assertEqual([basic['color'] for basic in config['basics']], list('WUBG'))
        self.assertIsNone(config['pairing'])

    def test_tela_tem_o_resumo_e_a_nota_de_origem(self):
        response = self.page(ATRAXA)
        for piece in ('id="deckSum"', 'Resumo do deck', 'data-usage-note', 'id="sumBody"'):
            self.assertContains(response, piece)

    def test_passos_e_resumo_contam_pela_mesma_regua(self):
        # SINERGIA-5: os passos nao tem mais meta propria (28 de sinergia, 8 de remocao...): leem a cota do
        # comandante, a mesma do resumo, e "Sinergia" nao tem cota
        response = self.page(ATRAXA)
        for piece in ('function ruler(', 'para o mínimo de ', 'Sem cota: '):
            self.assertContains(response, piece)
        for piece in ('para a meta de', 'function counts(', 'cat.target +'):
            self.assertNotContains(response, piece)

    def test_partner_with_oferece_o_par_certo_primeiro(self):
        response = self.page(PIR)
        pairing = response.context['config']['pairing']
        self.assertEqual(pairing['kind'], 'with')
        self.assertEqual(pairing['items'][0]['name'], TOOTHY)
        self.assertTrue(pairing['items'][0]['named'])
        self.assertContains(response, 'id="duo"')
        self.assertContains(response, 'id="duoOpen"')

    def test_partner_generico_oferece_os_mais_usados_juntos(self):
        pairing = self.page(TYMNA).context['config']['pairing']
        names = [item['name'] for item in pairing['items']]
        self.assertIn(KRAUM, names)
        self.assertIn(THRASIOS, names)
        self.assertEqual(pairing['source'], 'usage')
        self.assertTrue(any('decks juntos' in text for text in pairing['items'][0]['why']))

    def test_segundo_comandante_muda_cores_e_tamanho(self):
        response = self.page(PIR, TOOTHY)
        config = response.context['config']
        self.assertEqual((config['size'], config['identity']), (98, 'UG'))
        self.assertEqual(config['partner']['name'], TOOTHY)
        self.assertEqual([basic['color'] for basic in config['basics']], ['U', 'G'])
        self.assertEqual(config['usage']['source'], 'usage')
        self.assertIn('Pir + Toothy', config['usage']['text'])
        self.assertEqual(response.context['deck_size'], 98)

    def test_dupla_que_nao_pode_avisa_e_segue_com_um(self):
        response = self.page(ATRAXA, TOOTHY)
        self.assertIn('não podem comandar juntos', response.context['error'])
        self.assertIsNone(response.context['config']['partner'])
        self.assertEqual(response.context['config']['size'], 99)

    def test_fonte_fora_do_ar_a_tela_abre_e_diz_que_e_heuristica(self):
        self.source.down = True
        config = self.page(ATRAXA).context['config']
        usage = config['usage']
        self.assertEqual((usage['source'], usage['pending']), ('local', False))
        self.assertIn('Sem dados de uso', usage['text'])
        self.assertIsNone(usage['credit'])
        self.assertIsNone(usage['reference'])
        self.assertEqual(usage['floors'], deckplan.ROLE_FLOORS)

    def test_fonte_lenta_a_tela_abre_na_hora_e_avisa_que_esta_buscando(self):
        self.source_never_answers()
        usage = self.page(ATRAXA).context['config']['usage']
        self.assertEqual((usage['source'], usage['pending']), ('local', True))
        self.assertIn('Buscando os dados de uso', usage['text'])
        self.assertEqual(self.source.calls, [])

    def test_editar_deck_salvo_traz_numero_de_uso_e_cor_dos_terrenos(self):
        deck = Deck.objects.create(owner=self.profile, name='Meu Atraxa', commander=self.card(ATRAXA), color_identity='WUBG')
        for name, quantity in (('Sol Ring', 1), ('Command Tower', 1), ('Forest', 5)):
            DeckCard.objects.create(deck=deck, card=self.card(name), quantity=quantity)
        response = self.client.get(reverse('deck_builder'), {'deck': str(deck.id)})
        cards = {card['name']: card for card in response.context['config']['deck']['cards']}
        self.assertGreater(cards['Sol Ring']['use'], 80)
        self.assertIn('decks de Atraxa', cards['Sol Ring']['useTitle'])
        self.assertEqual(cards['Sol Ring']['id'], self.card('Sol Ring').id)
        self.assertEqual(cards['Command Tower']['src'], 'WUBG')
        self.assertEqual((cards['Forest']['qty'], cards['Forest']['src']), (5, 'G'))
        self.assertIsNone(response.context['config']['pairing'])

    def test_deck_de_outro_jogador_nao_abre(self):
        other = recorded.make_profile('Bia')
        deck = Deck.objects.create(owner=other, name='Da Bia', commander=self.card(ATRAXA), color_identity='WUBG')
        response = self.client.get(reverse('deck_builder'), {'deck': str(deck.id)})
        self.assertIn('não existe ou não é seu', response.context['error'])
        self.assertNotIn('config', response.context)


class BuilderSuggestTests(BuilderCase):
    def test_sugestoes_com_numero_de_uso_e_motivo(self):
        data = self.api('deck_builder_suggest', ATRAXA)
        self.assertEqual(data['usage']['source'], 'usage')
        self.assertIsNotNone(data['usage']['reference'])
        sections = {section['id']: section for section in data['sections']}
        self.assertEqual(list(sections), ['synergy', 'ramp', 'draw', 'removal', 'wipe', 'protection', 'land'])
        ramp = {card['name']: card for card in sections['ramp']['cards']}
        ring = ramp['Sol Ring']
        self.assertEqual(ring['used'][0], '%d%% dos decks' % ring['use'])
        self.assertIn('47.765 decks de Atraxa', ring['useTitle'])
        for section in data['sections']:
            if section['id'] == 'land':
                continue  # terreno sem numero de uso aparece so pelas cores
            for card in section['cards']:
                self.assertTrue(card['used'] or card['why'], '%s sem motivo visivel' % card['name'])

    def test_terrenos_sugeridos_dizem_as_cores_que_dao(self):
        data = self.api('deck_builder_suggest', ATRAXA)
        lands = next(section for section in data['sections'] if section['id'] == 'land')['cards']
        self.assertTrue(lands)
        for card in lands:
            self.assertIn('src', card)
            self.assertFalse(set(card['src']) - set('WUBG'), card['name'])
        tower = next(card for card in lands if card['name'] == 'Command Tower')
        self.assertEqual(tower['src'], 'WUBG')

    def test_o_que_ja_esta_no_deck_entra_no_motivo(self):
        season = self.card('Doubling Season')
        self.api('deck_builder_suggest', ATRAXA, have=str(season.id))   # a primeira chamada pede a pagina da carta
        data = self.api('deck_builder_suggest', ATRAXA, have=str(season.id))
        texts = [text for section in data['sections'] for card in section['cards'] for text in card['used']]
        self.assertTrue(any(text.startswith('combina com Doubling Season') for text in texts))

    def test_fonte_fora_do_ar_nao_promete_numero(self):
        self.source.down = True
        data = self.api('deck_builder_suggest', ATRAXA)
        self.assertEqual((data['usage']['source'], data['usage']['pending']), ('local', False))
        self.assertIsNone(data['usage']['reference'])
        self.assertTrue(data['sections'])
        for section in data['sections']:
            for card in section['cards']:
                self.assertIsNone(card.get('use'), card['name'])
                self.assertFalse([text for text in card['used'] if '% dos decks' in text])

    def test_fonte_lenta_responde_ja_e_pede_para_tentar_de_novo(self):
        self.source_never_answers()
        data = self.api('deck_builder_suggest', ATRAXA)
        self.assertEqual((data['usage']['source'], data['usage']['pending']), ('local', True))
        self.assertTrue(data['sections'])

    def test_comandante_desconhecido(self):
        response = self.client.get(reverse('deck_builder_suggest'), {'commander': '999999999'})
        self.assertEqual(response.status_code, 404)

    def test_dupla_invalida(self):
        response = self.client.get(reverse('deck_builder_suggest'), self.params(ATRAXA, TOOTHY))
        self.assertEqual(response.status_code, 400)

    def test_indice_ainda_montando(self):
        with mock.patch('decks.builder.synergy.get_index', return_value=None):
            response = self.client.get(reverse('deck_builder_suggest'), self.params(ATRAXA))
        self.assertEqual(response.json(), {'building': True})


class BuilderAutoTests(BuilderCase):
    def check(self, data, size, identity):
        cards = data['cards']
        self.assertEqual(sum(card['qty'] for card in cards), size)
        names = [card['name'] for card in cards]
        self.assertEqual(len(names), len(set(names)))
        lands = [card for card in cards if card['g'] == 'land']
        for card in cards:
            if card['qty'] > 1:
                self.assertTrue(card['basic'], card['name'])
        for card in lands:
            self.assertIn('src', card, card['name'])
            self.assertFalse(set(card['src']) - set(identity), card['name'])
        return lands

    def test_lista_pronta_tem_tudo_o_que_o_resumo_precisa(self):
        data = self.api('deck_builder_auto', ATRAXA)
        lands = self.check(data, 99, 'WUBG')
        amount = sum(card['qty'] for card in lands)
        self.assertGreaterEqual(amount, deckplan.LANDS_RANGE_TRUSTED[0])
        self.assertLessEqual(amount, deckplan.LANDS_RANGE_TRUSTED[1])
        # toda cor do deck tem terreno que a fornece
        for color in 'WUBG':
            self.assertGreaterEqual(sum(card['qty'] for card in lands if color in card['src']), 5, color)
        self.assertEqual(data['usage']['source'], 'usage')
        self.assertEqual(data['usage']['reference']['decks'], 47765)
        spells = [card for card in data['cards'] if card['g'] != 'land']
        self.assertGreater(len([card for card in spells if card.get('use') is not None]), 40)
        # a lista pronta cumpre as cotas que o resumo mostra
        for role, floor in data['usage']['floors'].items():
            self.assertGreaterEqual(len([card for card in spells if role in card['roles']]), floor, role)
        # e os terrenos ficam onde os passos da tela dao o passo como fechado (mesma regua do resumo)
        self.assertGreaterEqual(amount, min(33, data['usage']['reference']['lands'] - 1))
        self.assertLessEqual(amount, 41)

    def test_dupla_sai_com_98(self):
        data = self.api('deck_builder_auto', PIR, TOOTHY)
        lands = self.check(data, 98, 'UG')
        self.assertTrue(lands)
        names = {card['name'] for card in data['cards']}
        self.assertFalse(names & {PIR, TOOTHY})
        self.assertNotIn('Mountain', names)

    def test_fonte_fora_do_ar_ainda_monta_e_diz_que_e_heuristica(self):
        self.source.down = True
        data = self.api('deck_builder_auto', ATRAXA)
        self.check(data, 99, 'WUBG')
        self.assertEqual((data['usage']['source'], data['usage']['pending']), ('local', False))
        self.assertIn('Sem dados de uso', data['usage']['text'])
        self.assertIsNone(data['usage']['credit'])

    def test_fonte_lenta_monta_pela_heuristica_e_avisa_que_ainda_busca(self):
        self.source_never_answers()
        data = self.api('deck_builder_auto', ATRAXA)
        self.check(data, 99, 'WUBG')
        self.assertEqual((data['usage']['source'], data['usage']['pending']), ('local', True))


class BuilderSearchAndPartnersTests(BuilderCase):
    def test_busca_so_acha_o_que_cabe_nas_cores(self):
        data = self.api('deck_builder_search', ATRAXA, q='Command Tow')
        tower = next(card for card in data['results'] if card['name'] == 'Command Tower')
        self.assertEqual(tower['src'], 'WUBG')
        data = self.api('deck_builder_search', ATRAXA, q='Krenko')
        self.assertEqual(data['results'], [])

    def test_busca_curta_nao_procura(self):
        self.assertEqual(self.api('deck_builder_search', ATRAXA, q='S'), {'results': []})

    def test_busca_mostra_o_uso_quando_a_carta_e_jogada_com_ele(self):
        data = self.api('deck_builder_search', ATRAXA, q='Sol Ring')
        ring = next(card for card in data['results'] if card['name'] == 'Sol Ring')
        self.assertGreater(ring['use'], 80)

    def test_parceiros_pela_chamada_que_espera_a_fonte(self):
        data = self.api('deck_builder_partners', PIR)
        self.assertEqual(data['pairing']['items'][0]['name'], TOOTHY)
        data = self.api('deck_builder_partners', TYMNA)
        self.assertEqual(data['pairing']['source'], 'usage')
        self.assertEqual(data['pairing']['credit']['name'], 'EDHREC')

    def test_parceiros_sem_a_fonte_continuam_com_o_par_do_texto(self):
        self.source.down = True
        data = self.api('deck_builder_partners', PIR)
        self.assertEqual(data['pairing']['items'][0]['name'], TOOTHY)
        self.assertEqual(data['pairing']['source'], 'local')
        self.assertIsNone(data['pairing']['credit'])

    def test_carta_sem_dupla_nao_tem_seletor(self):
        self.assertIsNone(self.api('deck_builder_partners', ATRAXA)['pairing'])
