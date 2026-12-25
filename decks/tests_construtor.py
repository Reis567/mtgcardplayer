"""Testes das perguntas antes de montar, da lista explicada e da base de mana do construtor.

Sem rede: as paginas de tema e de nivel saem da pagina gravada da Atraxa, com os numeros mexidos no
proprio teste (cards/tests_usage.py traz a fonte de mentira e o catalogo pequeno).
"""
import copy
import types
from unittest import mock

from django.test import SimpleTestCase
from django.urls import reverse

from cards import commanders, deckbuild, deckfit, deckmana, deckplan
from cards import synergy as S
from cards import tests_usage as recorded

from . import builder
from .tests_builder import ATRAXA, PIR, TOOTHY, BuilderCase

PAGE = 'commanders/atraxa-praetors-voice'


def cards_of(*ids):
    found = recorded.Card.objects.in_bulk(ids)
    return [(found[card_id], '') for card_id in ids]


class ManaTests(SimpleTestCase):
    """A conta de cores: chance, basicos e terrenos que mudam os outros."""

    def test_chance_e_a_hipergeometrica(self):
        self.assertEqual(deckmana.chance(36, 0, 3, 1), 0)
        self.assertEqual(deckmana.chance(36, 36, 3, 2), 1)
        # 1 - C(18,3)/C(36,3)
        self.assertAlmostEqual(deckmana.chance(36, 18, 3, 1), 1 - 816 / 7140, places=6)

    def test_basicos_seguem_o_que_as_magicas_pedem(self):
        needs = deckmana.spell_needs([('{G}{G}{G}', 3, 1), ('{G}', 1, 1), ('{2}{B}', 3, 1)])
        counts = deckmana.split(needs, 'BG', 36, {'B': 6, 'G': 6}, 20)
        self.assertEqual(sum(counts.values()), 20)
        self.assertGreater(counts['G'], counts['B'])
        self.assertGreaterEqual(counts['B'], 1)

    def test_hibrido_nao_trava_cor(self):
        self.assertEqual(deckmana.pips('{1}{W/U}{B}{B}'), {'B': 2})

    def test_deck_incolor_nao_quebra(self):
        self.assertEqual(deckmana.split([], '', 36, {}, 10), {})
        self.assertEqual(deckmana.castable([], 36, {}), 1.0)

    def test_urborg_e_verso_de_terreno(self):
        self.assertEqual(builder.land_colors('Legendary Land', 'Each land is a Swamp in addition to its other land types.', 'BG'), 'B')
        self.assertEqual(builder.land_colors('Legendary Land', 'Each land is a Forest in addition to its other land types.', 'BG'), 'G')
        self.assertEqual(builder.land_colors('Land // Land', '{T}: Add {W}.', 'WB', '{T}: Add {B}.'), 'WB')
        # O verso que nao e terreno nao conta
        self.assertEqual(builder.land_colors('Land // Creature', '{T}: Add {W}.', 'WB', '{T}: Add {B}.'), 'W')


class FitTests(SimpleTestCase):
    """O que a carta pede, de que jeito ela vence e o que o jogador pode mandar evitar."""

    def test_o_que_evitar(self):
        def kinds(text, tutor=False):
            return set(deckfit.names(deckfit.avoided(text, tutor), deckfit.AVOID_BIT))
        self.assertEqual(kinds('destroy all lands.'), {'mld'})
        self.assertEqual(kinds('take an extra turn after this one.'), {'turns'})
        self.assertEqual(kinds('gain control of target creature.'), {'theft'})
        self.assertEqual(kinds('search your library for a card.', True), {'tutors'})
        self.assertEqual(kinds('destroy target creature.'), set())
        # Windfall faz todo mundo comprar: nao e descarte para atrapalhar
        self.assertNotIn('discard', kinds('each player discards their hand, then draws cards equal to the greatest number.'))

    def test_formas_de_vencer(self):
        def kinds(text, cmc=5):
            return set(deckfit.names(deckfit.wins(text, cmc), deckfit.WIN_BIT))
        self.assertIn('alt', kinds('you win the game.'))
        self.assertIn('drain', kinds('whenever a creature dies, each opponent loses 1 life.'))
        self.assertIn('team', kinds('creatures you control get +3/+3 until end of turn.'))
        self.assertNotIn('team', kinds('creatures you control get +1/+1.', 2))
        self.assertEqual(kinds('draw a card.'), set())

    def test_niveis_seguem_os_limites_oficiais(self):
        self.assertEqual([level['gc'] for level in deckfit.LEVELS][:2], [0, 3])


class QuestionCase(BuilderCase):
    """Atraxa com uma pagina de tema em que so algumas cartas sao muito jogadas."""

    THEME = 'infect'

    def theme_page(self, keep=lambda view: True):
        raw = copy.deepcopy(recorded.recorded(PAGE))
        for block in raw['container']['json_dict']['cardlists']:
            block['cardviews'] = [view for view in block['cardviews'] if keep(view)]
        return raw

    def auto(self, **extra):
        return self.api('deck_builder_auto', ATRAXA, **extra)

    def total(self, data):
        return sum(card['qty'] for card in data['cards'])

    def names(self, data):
        return {card['name'] for card in data['cards']}

    def ids(self, data):
        return ','.join('%dx%d' % (card['id'], card['qty']) for card in data['cards'])


class PlansTests(QuestionCase):
    def test_planos_vem_com_nome_em_portugues_e_cartas(self):
        self.source.extra[PAGE + '/infect'] = self.theme_page()
        data = self.api('deck_builder_plans', ATRAXA)
        self.assertEqual(data['source'], 'usage')
        self.assertTrue(data['plans'])
        infect = next(plan for plan in data['plans'] if plan['slug'] == 'infect')
        self.assertTrue(infect['sample'])
        self.assertLessEqual(len(infect['sample']), 4)
        self.assertNotIn(ATRAXA, [card['name'] for card in infect['sample']])
        for plan in data['plans']:
            self.assertTrue(plan['name'] and plan['icon'], plan['slug'])

    def test_sem_dados_do_comandante_os_planos_saem_do_texto(self):
        self.source.broken.add(PAGE)
        self.assertEqual(self.api('deck_builder_plans', ATRAXA)['source'], 'text')

    def test_comandante_que_nao_existe(self):
        self.assertEqual(self.client.get(reverse('deck_builder_plans'), {'commander': 0}).status_code, 404)

    def test_tema_inventado_no_endereco_nao_quebra(self):
        data = self.auto(theme='../../coisa', level='99', avoid='nada,combo', ban='x,1', total='abc', keep='a,0', part='zzz')
        self.assertEqual(self.total(data), 99)


class AnswersTests(QuestionCase):
    """As respostas mudam a lista de verdade."""

    def test_mesa_tranquila_nao_tem_game_changer(self):
        data = self.auto(level=2)
        self.assertEqual(self.total(data), 99)
        self.assertEqual((data['check']['gc']['have'], data['check']['gc']['limit']), (0, 0))

    def test_mesa_forte_tem_no_maximo_tres(self):
        data = self.auto(level=3)
        self.assertEqual(self.total(data), 99)
        self.assertLessEqual(data['check']['gc']['have'], 3)

    def test_proibida_nao_entra_e_obrigatoria_entra(self):
        first = self.auto()
        spell = next(card for card in first['cards'] if card['g'] != 'land')
        out = next(card for card in self.synergy_index['cards']
                   if card[S.R_NAME] not in self.names(first) and not card[S.R_FLAGS] & S.F_LAND
                   and not card[S.R_MASK] & S.COLOR_BITS['R'] and card[S.R_NAME] != ATRAXA)
        data = self.auto(ban=spell['id'], keep=out[S.R_ID])
        self.assertNotIn(spell['name'], self.names(data))
        self.assertIn(out[S.R_NAME], self.names(data))
        self.assertEqual(self.total(data), 99)

    def test_evitar_tutor(self):
        data = self.auto(avoid='tutors')
        bit = deckfit.AVOID_BIT['tutors']
        fit = self.synergy_index['fit']
        self.assertFalse([card['name'] for card in data['cards'] if fit.get(card['id'], deckplan.NOTHING)[2] & bit])
        self.assertEqual(self.total(data), 99)

    def test_gasto_total(self):
        free = self.auto()['check']['cost']
        target = max(round(free / 2), 20)
        data = self.auto(total=target)
        self.assertEqual(self.total(data), 99)
        self.assertLess(data['check']['cost'], free)

    def test_dupla_com_nivel_e_plano_sai_com_98(self):
        data = self.api('deck_builder_auto', PIR, TOOTHY, level=3, theme='counters')
        self.assertEqual(self.total(data), 98)

    def test_tema_muda_a_ordem_das_cartas(self):
        base = self.auto()
        rare = [card['name'] for card in base['cards'] if card['g'] != 'land'][-12:]
        raw = self.theme_page()
        for block in raw['container']['json_dict']['cardlists']:
            for view in block['cardviews']:
                view['num_decks'] = int(view['potential_decks'] * (.95 if view['name'] in rare else .02)) or 1
        self.source.extra[PAGE + '/infect'] = raw
        themed = self.auto(theme='infect')
        use = {card['name']: card.get('use') or 0 for card in themed['cards']}
        kept = [name for name in rare if name in use]
        self.assertGreaterEqual(len(kept), 10)
        self.assertGreater(min(use[name] for name in kept), 80)


class ListTests(QuestionCase):
    """A lista explicada: motivo, travar, trocar, refazer uma parte e raio-x."""

    def test_toda_magica_diz_por_que_entrou(self):
        for card in self.auto()['cards']:
            if card['g'] != 'land':
                self.assertGreater(len(card.get('reason') or ''), 10, card['name'])

    def test_travadas_ficam_e_o_resto_completa(self):
        first = self.auto()
        locked = [card for card in first['cards'] if card['g'] != 'land'][:20]
        data = self.auto(keep=','.join(str(card['id']) for card in locked))
        self.assertLessEqual({card['name'] for card in locked}, self.names(data))
        self.assertEqual(self.total(data), 99)

    def test_refazer_a_compra_nao_mexe_no_resto(self):
        first = self.auto()
        draws = [card for card in first['cards'] if card['g'] != 'land' and 'draw' in card['roles']]
        rest = [card for card in first['cards'] if card not in draws]
        data = self.auto(part='draw', fresh=','.join(str(card['id']) for card in draws),
                         keep=','.join('%dx%d' % (card['id'], card['qty']) for card in rest))
        self.assertEqual(self.total(data), 99)
        self.assertLessEqual({card['name'] for card in rest if not card['basic']}, self.names(data))

    def test_trocar_oferece_a_mesma_funcao_sem_repetir_a_lista(self):
        first = self.auto()
        old = next(card for card in first['cards'] if card['g'] != 'land' and 'ramp' in card['roles'])
        found = self.api('deck_builder_swap', ATRAXA, card=old['id'], have=self.ids(first))['cards']
        self.assertFalse({card['name'] for card in found} & self.names(first))
        for card in found:
            self.assertTrue(set(card['roles']) & set(old['roles']), card['name'])

    def test_trocar_sem_carta(self):
        response = self.client.get(reverse('deck_builder_swap'), self.params(ATRAXA, card='x'))
        self.assertEqual(response.status_code, 400)

    def test_raio_x_da_mesma_lista_da_o_mesmo_numero(self):
        first = self.auto()
        again = self.api('deck_builder_check', ATRAXA, have=self.ids(first))['check']
        self.assertEqual(again['mana'], first['check']['mana'])
        self.assertEqual(again['gc']['have'], first['check']['gc']['have'])
        self.assertAlmostEqual(again['cost'], first['check']['cost'], places=1)

    def test_carta_que_quase_todos_jogam_nao_e_acusada_de_sem_apoio(self):
        plan = self.plan(ATRAXA)
        with mock.patch.object(deckbuild.Builder, 'lacking', return_value=['nada']):
            built = deckbuild.build(plan)
            accused = {row['id'] for row in deckbuild.report(built)['orphans']}
        score = {item['record'][S.R_ID]: built.score(item) for item in built.items}
        self.assertTrue(any(value >= deckbuild.SURE_SCORE for value in score.values()))
        self.assertFalse([card for card in accused if score[card] >= deckbuild.SURE_SCORE])

    def test_raio_x_de_lista_vazia(self):
        check = self.api('deck_builder_check', ATRAXA)['check']
        self.assertEqual((check['mana']['lands'], check['wins'], check['orphans']), (0, [], []))

    def test_a_conta_de_funcoes_e_a_do_modulo_comum(self):
        """Com cards.funcoes no lugar, o indice do construtor le por ele (o mesmo numero do Medico)."""
        fake = types.SimpleNamespace(do_texto=lambda text, kind='', cmc=None: {'draw': 'x', 'removal_land': 'y', 'win': 'z'})
        with mock.patch.object(S, 'funcoes', fake):
            self.assertEqual(S.card_roles('destroy all creatures.', 'Sorcery', 4), S.ROLE_DRAW)


class EntryTests(QuestionCase):
    """Entrada: busca por tribo e estilo, pasta como ponto de partida e o rascunho guardado."""

    def test_busca_pelo_nome_continua(self):
        self.assertEqual(commanders.suggest('atraxa')[0]['name'], ATRAXA)
        self.assertEqual(commanders.suggest('atrxa')[0]['name'], ATRAXA)
        self.assertEqual(commanders.suggest('zzzzqqq'), [])

    def test_busca_pelo_estilo_diz_o_motivo(self):
        found = commanders.suggest_why('proliferar')
        self.assertTrue(found)
        self.assertTrue(all(why for _, why in found))

    def test_rascunho_tem_lugar_na_entrada(self):
        self.assertContains(self.client.get(reverse('deck_builder')), 'Continuar de onde parou')

    def test_pasta_que_nao_existe_abre_o_construtor_normal(self):
        for value in ('nada', '00000000-0000-0000-0000-000000000000'):
            self.assertEqual(self.client.get(reverse('deck_builder'), {'pasta': value}).status_code, 200)
            self.assertIsNone(self.page(ATRAXA, pasta=value).context['config']['folder'])

    def test_pasta_entra_so_com_o_que_cabe_e_travada(self):
        from pastas import service
        red = next(card for card in self.synergy_index['cards'] if card[S.R_MASK] & S.COLOR_BITS['R'])
        folder = service.create(self.profile, {'name': 'Ideias'})
        service.put(folder, cards_of(self.card('Sol Ring').id, self.card(ATRAXA).id, red[S.R_ID]))
        data = self.page(ATRAXA, pasta=str(folder.id)).context['config']['folder']
        self.assertEqual([card['name'] for card in data['cards']], ['Sol Ring'])
        self.assertIn('ramp', data['cards'][0]['roles'])     # conta na funcao, como as outras da lista
        self.assertEqual((data['name'], data['outside']), ('Ideias', 1))
        built = self.auto(keep=data['cards'][0]['id'])
        self.assertIn('Sol Ring', self.names(built))
        self.assertEqual(self.total(built), 99)

    def test_pasta_privada_de_outro_nao_abre(self):
        from pastas import service
        folder = service.create(recorded.make_profile('Bia'), {'name': 'Segredo'})
        service.put(folder, cards_of(self.card('Sol Ring').id))
        self.assertIsNone(self.page(ATRAXA, pasta=str(folder.id)).context['config']['folder'])
        self.assertNotContains(self.client.get(reverse('deck_builder'), {'pasta': str(folder.id)}), 'Segredo')

    def test_pasta_sem_comandante_oferece_os_que_estao_nela(self):
        from pastas import service
        folder = service.create(self.profile, {'name': 'Ideias'})
        service.put(folder, cards_of(self.card('Sol Ring').id, self.card(ATRAXA).id))
        response = self.client.get(reverse('deck_builder'), {'pasta': str(folder.id)})
        self.assertEqual([entry['name'] for entry in response.context['folder_leaders']], [ATRAXA])

    def test_pagina_da_pasta_leva_ao_construtor(self):
        from pastas import service
        folder = service.create(self.profile, {'name': 'Ideias', 'commander': self.card(ATRAXA).id})
        service.put(folder, cards_of(self.card('Sol Ring').id))
        page = self.client.get(reverse('pasta', args=[folder.id])).content.decode()
        button = page[page.index('id="ptBuilder"') - 200:page.index('id="ptBuilder"') + 40]
        self.assertIn('?pasta=%s' % folder.id, button)
        self.assertNotIn('hidden', button)
