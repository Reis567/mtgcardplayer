"""MEDICO: as contas contra forca bruta, a simulacao contra a conta fechada, as respostas, o prontuario e as trocas juntas."""
import json
import shutil
import subprocess
from collections import Counter
from datetime import timedelta
from itertools import combinations, permutations
from math import comb
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from django.conf import settings
from django.test import SimpleTestCase
from django.urls import reverse
from django.utils import timezone

from cards.models import Card

from cards import leitura

from . import contas, exames, modelo, numeros, partidas, plano, prontuario, service, views
from .lista import Lista, changed, tapped
from .models import Consulta
from .tests import DoctorCase

NODE = shutil.which('node')
SCRIPT = Path(settings.BASE_DIR) / 'static' / 'js' / 'medico-sim.js'


def fake(text='', kind='Instant', cost='{1}{R}', name='Carta', **extra):
    data = dict(id=0, name=name, mana_cost=cost, oracle_text=text, type_line=kind, back_face_oracle_text='', back_face_type_line='',
                back_face_mana_cost='', cmc=2, keywords=[], power='', toughness='', rarity='common', color_identity='R')
    return SimpleNamespace(**dict(data, **extra))


# ------------------------------------------------------------------ contas
class OddsTests(SimpleTestCase):
    def test_cores_contra_todas_as_maos_possiveis(self):
        """Baralho pequeno: a formula tem de dar o mesmo que contar mao por mao, terreno por terreno."""
        cases = [({1: 3, 2: 3, 3: 2}, 6, {1: 1, 2: 1}, 3), ({1: 2, 2: 4, 0: 2}, 6, {1: 2}, 3),
                 ({3: 3, 1: 2, 4: 3}, 6, {1: 1, 2: 1, 4: 1}, 4), ({1: 4, 2: 3}, 7, {3: 1, 1: 1}, 2)]
        for classes, spells, slots, need in cases:
            deck = [mask for mask, count in classes.items() for _copy in range(count)] + [None] * spells
            asked = [mask for mask, count in slots.items() for _copy in range(count)]
            enough = good = 0
            for hand in combinations(range(len(deck)), 8):
                lands = [deck[index] for index in hand if deck[index] is not None]
                if len(lands) < need:
                    continue
                enough += 1
                good += any(all(land & slot for land, slot in zip(order, asked)) for order in permutations(lands, len(asked)))
            self.assertAlmostEqual(contas.color_odds(classes, spells, slots, need, 1), good / enough, places=9, msg=str(classes))

    def test_faixa_e_teste_exato(self):
        low, high = contas.wilson(3, 10)
        self.assertAlmostEqual(low, 0.1078, places=3)
        self.assertAlmostEqual(high, 0.6032, places=3)
        self.assertAlmostEqual(contas.fisher(8, 2, 1, 5), 0.0350, places=3)     # valor de tabela
        self.assertEqual(contas.fisher(0, 0, 0, 0), 1.0)

    def test_fontes_pedidas_fecham_a_meta(self):
        needed = contas.sources_needed(36, 63, 2, 4, 4)
        self.assertGreaterEqual(contas.color_odds({1: needed, 0: 36 - needed}, 63, {1: 2}, 4, 4), 0.9)
        self.assertLess(contas.color_odds({1: needed - 1, 0: 37 - needed}, 63, {1: 2}, 4, 4), 0.9)


# ------------------------------------------------------------------ leitura das respostas
class AnswerTests(SimpleTestCase):
    def hits(self, text, kind='Instant'):
        return leitura.answers(fake(text, kind)).hits

    def test_o_que_cada_texto_resolve(self):
        full, soft = leitura.FULL, leitura.SOFT
        self.assertEqual(self.hits('Destroy target artifact or enchantment.').get('enchantment'), full)
        self.assertNotIn('creature', self.hits('Destroy target artifact or enchantment.'))
        self.assertEqual(self.hits('Exile target creature. Its controller gains life equal to its power.').get('creature'), full)
        self.assertEqual(self.hits("Return target creature to its owner's hand.").get('creature'), soft)
        self.assertEqual(self.hits('Counter target spell.').get('spell'), full)
        self.assertEqual(self.hits('Exile target player\'s graveyard.', 'Artifact').get('graveyard'), full)
        self.assertEqual(self.hits('Untap target creature.'), {})
        self.assertEqual(self.hits('Target creature gets +3/+3 until end of turn.'), {})

    def test_terreno_que_busca_um_virado(self):
        self.assertEqual(tapped(fake('{T}, Sacrifice this land: Search your library for a basic land card, put it onto the battlefield tapped, '
                                     'then shuffle.', 'Land')), 'sempre')


# ------------------------------------------------------------------ simulacao no navegador
class PaceTests(SimpleTestCase):
    def node(self, models, options):
        if not NODE:
            self.skipTest('sem node nesta maquina')
        code = ('const s=require(process.argv[1]);let t="";process.stdin.on("data",d=>t+=d).on("end",()=>{const j=JSON.parse(t);'
                'console.log(JSON.stringify(j.models.map(m=>{const r=s.run(m,j.options);const d=s.digest(r);return {leaders:r.leaders,mulligans:r.mulligans,'
                'turns:r.turns,digest:d,first:r.each.slice(0,40)}})))})')
        done = subprocess.run([NODE, '-e', code, str(SCRIPT)], input=json.dumps({'models': models, 'options': options}), capture_output=True, text=True, timeout=120)
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout)

    @staticmethod
    def deck(cost, lands, slots=(), land=None, seed=7):
        rows = [[dict({'n': 'Terreno', 'k': 'l', 'm': 1, 'a': 1, 't': 0, 'x': 0, 'u': 1}, **(land or {})), lands, 1]] if isinstance(lands, int) else lands
        total = sum(row[1] for row in rows)
        return {'seed': seed, 'commanders': [{'n': 'C', 'g': cost - len(slots), 's': list(slots)}],
                'cards': rows + [[{'n': 'Pedra no sapato', 'k': 'o', 'g': 20, 's': []}, 99 - total, 2]]}

    @staticmethod
    def exact(lands, turn, cost):
        draws = 7 + turn
        return sum(comb(lands, got) * comb(99 - lands, draws - got) for got in range(cost, draws + 1)) / comb(99, draws)

    def test_turno_do_comandante_bate_com_a_conta_fechada(self):
        games = 12000
        for found, (cost, lands) in zip(self.node([self.deck(3, 36), self.deck(5, 40)], {'games': games, 'mulligan': False}), ((3, 36), (5, 40))):
            total = 0
            for turn in range(1, 11):
                total += found['leaders'][0][turn]
                wanted = self.exact(lands, turn, cost) if turn >= cost else 0
                self.assertAlmostEqual(total / games, wanted, delta=0.018, msg=f'custo {cost}, turno {turn}')

    def test_cor_que_falta_segura_o_comandante(self):
        """Custo {W}{W}{U} com 18 e 18: no turno 3, a chance exata de fechar as cores vezes a de ter tres terrenos."""
        lands = [[{'n': 'Plains', 'k': 'l', 'm': 1, 'a': 1, 't': 0, 'x': 0, 'u': 1}, 18, 1], [{'n': 'Island', 'k': 'l', 'm': 2, 'a': 1, 't': 0, 'x': 0, 'u': 1}, 18, 3]]
        found = self.node([self.deck(3, lands, (1, 1, 2))], {'games': 12000, 'mulligan': False})[0]
        wanted = self.exact(36, 3, 3) * contas.color_odds({1: 18, 2: 18}, 63, {1: 2, 2: 1}, 3, 3)
        self.assertAlmostEqual(found['leaders'][0][3] / 12000, wanted, delta=0.02)

    def test_virado_mulligan_e_comandante_removido(self):
        games = 8000
        slow, plain, killed_model = self.deck(3, 99, land={'t': 1}), self.deck(3, 36), self.deck(3, 99)
        first = self.node([slow, plain], {'games': games})
        self.assertEqual(first[0]['leaders'][0][4], games)           # tudo virado: um turno depois
        keep = self.exact_range(36, 3, 5)
        self.assertAlmostEqual(first[1]['mulligans'][0] / games, keep, delta=0.02)
        killed = self.node([killed_model], {'games': 200, 'kill': True})[0]
        self.assertEqual((killed['digest']['leader']['mean'], killed['digest']['second']['mean']), (3, 5))   # custa 2 a mais

    @staticmethod
    def exact_range(lands, low, high):
        return sum(comb(lands, got) * comb(99 - lands, 7 - got) for got in range(low, high + 1)) / comb(99, 7)

    def test_mesma_lista_mesmas_partidas(self):
        one, two = self.node([self.deck(4, 36), self.deck(4, 36)], {'games': 60})
        self.assertEqual(one['first'], two['first'])


# ------------------------------------------------------------------ laudo
class ReportTests(DoctorCase):
    def test_todo_problema_tem_conta_consequencia_e_cartas_do_deck(self):
        lista = Lista(self.deck)
        check = SimpleNamespace(is_valid=True, only_count=False, messages=[], marks={})
        exams = exames.all_exams(lista, check)
        top, rest = exames.worst_first(exams)
        self.assertTrue(top)
        self.assertEqual([row['weight'] for row in top + rest], sorted((row['weight'] for row in top + rest), reverse=True))
        for row in top + rest:
            self.assertRegex(row['math'], r'\d', row['title'])
            self.assertTrue(row['means'].endswith('.'), row['title'])
            self.assertNotIn('None', row['math'] + row['means'])
            self.assertTrue(all(item in lista.items for item in row['cards']))

    def test_pagina_traz_resumo_exames_e_modelo(self):
        page = self.page()
        for piece in ('id="mdTop"', 'id="mdTiles"', 'data-exam="ritmo"', 'data-exam="funcoes"', 'data-exam="respostas"', 'data-exam="plano"',
                      'data-exam="comandante"', 'data-exam="vitoria"', 'data-exam="forca"', 'id="mdModel"', 'id="mdNoLab"'):
            self.assertContains(page, piece)
        self.assertNotContains(page, 'data-pasta-card')
        self.assertEqual(sum(row[1] for row in page.context['model']['cards']), 99)

    def test_dois_comandantes_entram_no_modelo(self):
        partner = Card.objects.filter(type_line__contains='Creature').exclude(id=self.deck.commander_id).first()
        self.deck.partner_commander = partner
        self.assertEqual(len(modelo.build(Lista(self.deck))['commanders']), 2)

    def test_bracket_pelas_regras(self):
        self.assertEqual(plano.bracket(['Forest'], [], [], [])[0], 2)
        self.assertEqual(plano.bracket(['Rhystic Study'], [], [], [])[0], 3)
        self.assertEqual(plano.bracket(['Mana Vault'], [], [], [])[0], 4)
        self.assertEqual(plano.bracket(['Rhystic Study', 'Farewell', 'Force of Will', 'Gamble'], [], [], [])[0], 4)
        self.assertEqual(plano.bracket(['Forest'], ['Armageddon'], [], [])[0], 5)
        self.assertEqual(plano.bracket(['Forest'], [], [], ['A + B'])[0], 4)

    def test_vitorias_com_pouca_partida_nao_concluem(self):
        seat = mock.Mock(game_id='g', has_won=True)
        with mock.patch.object(partidas.GamePlayer, 'objects') as rows:
            rows.filter.return_value.values_list.return_value = [('g', True), ('g', False), ('g', False), ('g', False)]
            found = partidas.victories([(seat, {'cards': {'Sol Ring': {'table': 1}}})], {'Sol Ring': 'Artifact', 'Forest': 'Basic Land'})
        self.assertEqual((found['won'], found['games'], found['fair'], found['verdict'], found['sure']), (1, 1, 25, '', []))

    def test_laboratorio_entra_quando_existe(self):
        name = Lista(self.deck).spells[0].name
        fact = {'seen': 40, 'wins': 20, 'missed': 60, 'wins_missed': 10, 'played': 10, 'stuck': 30, 'bot': 'full', 'verdict': 'above', 'p': 0.001}
        facts = {'games': 100, 'decided': 100, 'wins': 30, 'expected': 25.0, 'low': 0.22, 'high': 0.4, 'tests': 1, 'last_at': timezone.now(),
                 'enough': True, 'trust': 'ok', 'cards': {name: fact, 'Carta que saiu': fact}}
        with mock.patch.object(views, 'lab_facts', return_value=facts):
            page = self.page()
        self.assertContains(page, 'id="mdLab"')
        self.assertEqual([row['name'] for row in page.context['lab']['above']], [name])
        self.assertEqual(page.context['lab']['stuck'][0]['share'], 75)


class SwapRulesTests(DoctorCase):
    def test_troca_nao_leva_embora_o_que_ja_falta(self):
        lista = Lista(self.deck)
        check = SimpleNamespace(is_valid=True, only_count=False, messages=[], marks={})
        doctor = views.receita.Receita(lista, {}, check, budget=0, exams=exames.all_exams(lista, check))
        thin, short = doctor.needs()
        for group in doctor.write()['groups']:
            for row in group['rows']:
                if row['kind'] == 'troca':
                    self.assertFalse(doctor.harms(row['out'], row['in']), row['token'])
                    self.assertTrue(row['effects'], row['token'])
        self.assertIsInstance(thin | short, set)

    def test_a_que_entra_ocupa_o_lugar_da_que_sai(self):
        one, two, three = (fake(name=name, id=index) for index, name in enumerate('ABC', 1))
        self.assertEqual([(card.name, count) for card, count in changed([(one, 1), (two, 5)], [(two, three, 2)])], [('A', 1), ('B', 3), ('C', 2)])
        self.assertEqual([(card.name, count) for card, count in changed([(one, 1), (two, 5)], [(one, two, 1)])], [('B', 6)])
        self.assertEqual(changed([(one, 1)], [(three, two, 1)]), [(one, 1)])            # a que sai nao esta no deck


# ------------------------------------------------------------------ trocas juntas
class TogetherTests(DoctorCase):
    def rows(self, count=3):
        page = self.page(teto=0)
        found = [row for group in page.context['recipe']['groups'] for row in group['rows'] if row['out'] and row['card']][:count]
        return [{'out': str(row['out'].card.id), 'in': str(row['card'].id), 'qty': 1} for row in found]

    def test_simular_nao_grava(self):
        before, swaps = self.names(), self.rows()
        answer = self.post('medico_simular', {'swaps': swaps})
        self.assertEqual(answer.status_code, 200)
        data = answer.json()
        self.assertEqual((data['count'], sum(row[1] for row in data['model']['cards'])), (99, 99))
        self.assertEqual(self.names(), before)
        # O que a previsao diz e o que o deck vira depois de aplicar
        old = numeros.measure(Lista(self.deck))
        self.post('medico_trocar', {'swaps': swaps, 'count': 99})
        self.assertEqual(data['changes'], numeros.compare(old, numeros.measure(Lista(self.deck))))

    def test_aplicar_juntas_e_desfazer_todas(self):
        before, swaps = self.names(), self.rows()
        answer = self.post('medico_trocar', {'swaps': swaps, 'count': 99})
        self.assertEqual((answer.status_code, len(answer.json()['all'])), (200, len(swaps)))
        self.assertNotEqual(self.names(), before)
        undone = self.post('medico_desfazer', {'all': True})
        self.assertEqual((undone.status_code, len(undone.json()['ids'])), (200, len(swaps)))
        self.assertEqual(self.names(), before)
        self.assertEqual(self.post('medico_desfazer', {'all': True}).status_code, 409)

    def test_tudo_ou_nada(self):
        before, swaps = self.names(), self.rows()
        swaps.append({'out': swaps[0]['out'], 'in': swaps[0]['in']})
        self.assertEqual(self.post('medico_trocar', {'swaps': swaps, 'count': 99}).status_code, 409)
        self.assertEqual(self.names(), before)
        for body in ({'swaps': []}, {'swaps': 'x'}, {'swaps': [1]}, {'swaps': [{'out': '1'}] * (service.MOST + 1)}, [1]):
            self.assertEqual(self.post('medico_trocar', body).status_code, 400, body)
            self.assertEqual(self.post('medico_simular', body).status_code, 400, body)

    def test_quem_so_ve_simula_mas_nao_aplica(self):
        swaps = self.rows()
        self.login(self.other)
        self.assertEqual(self.post('medico_simular', {'swaps': swaps}).status_code, 200)
        self.assertEqual(self.post('medico_trocar', {'swaps': swaps}).status_code, 403)


# ------------------------------------------------------------------ prontuario
class HistoryTests(DoctorCase):
    def swap(self):
        page = self.page(teto=0)
        row = next(row for group in page.context['recipe']['groups'] for row in group['rows'] if row['out'] and row['card'])
        self.post('medico_trocar', {'out': str(row['out'].card.id), 'in': str(row['card'].id)})
        return row

    def test_grava_so_quando_a_lista_muda(self):
        self.page()
        self.page()
        self.assertEqual(Consulta.objects.count(), 1)
        row = self.swap()
        page = self.page()
        self.assertEqual(Consulta.objects.count(), 2)
        self.assertContains(page, 'id="mdPast"')
        self.assertEqual(([item['name'] for item in page.context['past']['came']], [item['name'] for item in page.context['past']['left']]),
                         ([row['card'].name.split(' // ')[0]], [row['out'].short]))
        # A segunda troca da mesma tarde continua comparando com a lista de antes das duas
        self.swap()
        page = self.page()
        self.assertEqual(Consulta.objects.count(), 2)
        self.assertEqual(len(page.context['past']['came']), 2)

    def test_visita_de_outro_nao_grava_mas_compara(self):
        self.login(self.other)
        self.page()
        self.assertEqual(Consulta.objects.count(), 0)

    def test_guarda_poucas_e_escolhe_com_qual_comparar(self):
        self.page()
        first = Consulta.objects.get()
        for number in range(prontuario.KEEP + 3):
            Consulta.objects.create(deck=self.deck, digest=f'x{number}', rows=first.rows, numbers=first.numbers)
        Consulta.objects.update(created_at=timezone.now() - timedelta(days=2))
        self.swap()
        page = self.page()
        self.assertEqual(Consulta.objects.count(), prontuario.KEEP)
        wanted = page.context['past']['others'][3]['id']
        self.assertEqual(self.page(consulta=wanted).context['past']['id'], wanted)
        self.assertEqual(self.page(consulta='lixo').status_code, 200)

    def test_modelo_da_consulta_antiga(self):
        self.page()
        old = modelo.build(Lista(self.deck))
        self.swap()
        past = self.page().context['past']['id']
        answer = self.post('medico_simular', {'consulta': past})
        self.assertEqual(Counter({row[2]: row[1] for row in answer.json()['model']['cards']}), Counter({row[2]: row[1] for row in old['cards']}))
        self.assertEqual(self.post('medico_simular', {'consulta': 'lixo'}).status_code, 404)
        other = self.make('Outro deck')
        self.assertEqual(self.post('medico_simular', {'consulta': past}, other).status_code, 404)
