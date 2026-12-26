"""Testes dos dados de uso (cards.usage) e do que e montado em cima deles.

Nada aqui usa rede: as respostas da fonte estao gravadas (enxutas) em
cards/tests_data/usage/ e entram pelo lugar de `usage.fetch_raw`. O arquivo
catalog.json traz as cartas citadas nessas respostas, para os motores terem um
catalogo de verdade (pequeno) com que trabalhar.
"""
import json
import time
import uuid
from datetime import date, timedelta
from io import StringIO
from pathlib import Path
from unittest import mock

from django.core.management import call_command
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from game.tests import TableTestCase, make_profile

from . import commanders, deckplan, pairing, played, related, similar, usage
from . import synergy as S
from .models import Card, CardUsage

DATA = Path(__file__).parent / 'tests_data' / 'usage'


def recorded(path):
    """Resposta gravada de um endereco da fonte, ou None se nao ha arquivo (pagina que nao existe)."""
    target = DATA / (path.replace('/', '__') + '.json')
    if not target.exists():
        return None
    return json.loads(target.read_text(encoding='utf-8'))


class Source:
    """Faz o papel da fonte: responde com os arquivos gravados e anota o que foi pedido."""

    def __init__(self):
        self.calls = []
        self.broken = set()      # enderecos que "caem" (rede fora)
        self.garbage = set()     # enderecos que respondem um JSON sem o formato esperado
        self.extra = {}          # respostas montadas no proprio teste
        self.down = False

    def __call__(self, path):
        self.calls.append(path)
        if self.down or path in self.broken:
            raise usage.FetchError('sem resposta: ConnectTimeout')
        if path in self.garbage:
            return 'ok', {'container': {'json_dict': {'cardlists': 'nada'}}}
        raw = self.extra[path] if path in self.extra else recorded(path)
        if raw is None:
            return 'missing', None
        return 'ok', raw


class UsageCase(TestCase):
    """Liga a "rede" de mentira e zera o que a camada guarda em memoria."""

    def setUp(self):
        super().setUp()
        self.source = Source()
        online = override_settings(CARD_USAGE_ONLINE=True)
        online.enable()
        self.addCleanup(online.disable)
        for patch in (mock.patch('cards.usage.fetch_raw', self.source),
                      mock.patch('cards.usage.pace', lambda *args, **kwargs: 0.0)):
            patch.start()
            self.addCleanup(patch.stop)
        usage._breaker.update(fails=0, until=0.0)
        self.addCleanup(usage._breaker.update, fails=0, until=0.0)

    def age(self, kind, key, days=0, seconds=0):
        """Envelhece uma pagina guardada, como se o tempo tivesse passado."""
        row = CardUsage.objects.get(kind=kind, key=key)
        delta = timedelta(days=days, seconds=seconds)
        CardUsage.objects.filter(id=row.id).update(
            fetched_at=row.fetched_at - delta if row.fetched_at else None,
            checked_at=row.checked_at - delta if row.checked_at else None)


# ---------------------------------------------------------------- enderecos

class SlugTests(SimpleTestCase):
    def test_nome_comum(self):
        self.assertEqual(usage.slug("Atraxa, Praetors' Voice"), 'atraxa-praetors-voice')
        self.assertEqual(usage.slug('Sol Ring'), 'sol-ring')
        self.assertEqual(usage.slug('Yuriko, the Tiger\u2019s Shadow'), 'yuriko-the-tigers-shadow')

    def test_acento_e_pontuacao(self):
        self.assertEqual(usage.slug("Lim-Dûl's Vault"), 'lim-duls-vault')
        self.assertEqual(usage.slug('Jötun Grunt'), 'jotun-grunt')
        self.assertEqual(usage.slug('Borrowing 100,000 Arrows'), 'borrowing-100000-arrows')
        self.assertEqual(usage.slug('Rosie Cotton of South Lane'), 'rosie-cotton-of-south-lane')
        self.assertEqual(usage.slug('+2 Mace'), 'plus-2-mace')

    def test_duas_faces_usa_a_frente(self):
        self.assertEqual(usage.slug('Fable of the Mirror-Breaker // Reflection of Kiki-Jiki', 'transform'),
                         'fable-of-the-mirror-breaker')
        self.assertEqual(usage.slug('Bonecrusher Giant // Stomp', 'adventure'), 'bonecrusher-giant')
        self.assertEqual(usage.slug('Malakir Rebirth // Malakir Mire', 'modal_dfc'), 'malakir-rebirth')

    def test_carta_dividida_junta_as_metades(self):
        self.assertEqual(usage.slug('Fire // Ice', 'split'), 'fire-ice')

    def test_dupla_tem_a_mesma_chave_nas_duas_ordens(self):
        first = usage.commander_key([('Tymna the Weaver', ''), ('Thrasios, Triton Hero', '')])
        second = usage.commander_key([('Thrasios, Triton Hero', ''), ('Tymna the Weaver', '')])
        self.assertEqual(first, second)
        self.assertEqual(first, 'pair/thrasios-triton-hero+tymna-the-weaver')

    def test_nome_sem_acento_casa_com_o_da_fonte(self):
        self.assertEqual(usage.fold("Lim-Dûl's Vault"), usage.fold("Lim-Dul's Vault"))
        self.assertEqual(usage.fold('Yuriko, the Tiger\u2019s Shadow'), usage.fold("Yuriko, the Tiger's Shadow"))


# ------------------------------------------------------------------ leitura

class ParserTests(SimpleTestCase):
    def test_pagina_de_comandante(self):
        data = usage.parse_commander(recorded('commanders/atraxa-praetors-voice'))
        self.assertEqual(data['name'], "Atraxa, Praetors' Voice")
        self.assertGreater(data['decks'], 40000)
        by_name = {name: (tag, decks, potential, synergy) for name, tag, decks, potential, synergy in data['cards']}
        self.assertIn('Sol Ring', by_name)
        tag, decks, potential, synergy = by_name['Sol Ring']
        self.assertGreater(decks / potential, 0.8)
        self.assertIsNotNone(by_name['Tekuthal, Inquiry Dominus'][3])
        self.assertEqual(len(by_name), len(data['cards']), 'carta repetida entre as listas')
        self.assertIn('infect', [slug for slug, _, _ in data['themes']])
        self.assertGreaterEqual(data['types']['land'], 30)
        self.assertTrue(data['curve'])

    def test_novidades_da_semana_ficam_de_fora(self):
        raw = recorded('commanders/atraxa-praetors-voice')
        fresh = [view['name'] for block in raw['container']['json_dict']['cardlists'] if block['tag'] == 'newcards'
                 for view in block['cardviews']]
        elsewhere = {view['name'] for block in raw['container']['json_dict']['cardlists'] if block['tag'] != 'newcards'
                     for view in block['cardviews']}
        names = {row[0] for row in usage.parse_commander(raw)['cards']}
        for name in fresh:
            if name not in elsewhere:
                self.assertNotIn(name, names)

    def test_pagina_de_carta(self):
        data = usage.parse_card(recorded('cards/doubling-season'))
        self.assertEqual(data['name'], 'Doubling Season')
        self.assertGreater(data['decks'], 100000)
        self.assertGreater(data['potential'], data['decks'])
        self.assertEqual(data['commanders'][0][0], "Atraxa, Praetors' Voice")
        lifts = {name: lift for name, _, _, _, lift in data['cards']}
        self.assertGreater(lifts['Anointed Procession'], 3)
        self.assertTrue(data['similar'])

    def test_pagina_de_duplas(self):
        data = usage.parse_partners(recorded('partners/tymna-the-weaver'))
        counts = [count for _, count, _ in data['pairs']]
        self.assertEqual(counts, sorted(counts, reverse=True))
        self.assertTrue(data['pairs'][0][2].startswith('commanders/'))

    def test_comandantes_mais_jogados(self):
        data = usage.parse_top(recorded('commanders/year'))
        self.assertGreaterEqual(len(data['commanders']), 5)
        name, decks, address = data['commanders'][0]
        self.assertTrue(name and decks > 0 and address)

    def test_resposta_torta_e_recusada(self):
        for raw in ({}, {'container': None}, {'container': {'json_dict': {'cardlists': 'x'}}},
                    {'container': {'json_dict': {'cardlists': []}}},
                    {'container': {'json_dict': {'cardlists': [{'tag': 'topcards', 'cardviews': [{'name': 7}]}]}}}):
            with self.assertRaises(usage.BadPayload):
                usage.parse_commander(raw)
            with self.assertRaises(usage.BadPayload):
                usage.parse_card(raw)
        with self.assertRaises(usage.BadPayload):
            usage.parse_partners({'partnercounts': [{'value': 'X', 'count': 'muitos'}]})

    def test_numero_estranho_nao_vira_carta(self):
        raw = {'container': {'json_dict': {'cardlists': [{'tag': 'topcards', 'cardviews': [
            {'name': 'Boa', 'num_decks': 10, 'potential_decks': 20, 'synergy': 0.1},
            {'name': 'Zero', 'num_decks': 0, 'potential_decks': 20},
            {'name': 'Texto', 'num_decks': 'dez', 'potential_decks': 20},
            {'name': 'Sem total', 'num_decks': 5},
        ]}]}}}
        self.assertEqual([row[0] for row in usage.parse_commander(raw)['cards']], ['Boa'])


# ------------------------------------------------------------- transporte

class FakeResponse:
    def __init__(self, status, body=b''):
        self.status_code = status
        self.raw = mock.Mock()
        self.raw.read = mock.Mock(return_value=body)
        self.closed = False

    def close(self):
        self.closed = True


class TransportTests(SimpleTestCase):
    """fetch_raw e o unico ponto que toca a rede: aqui `requests.get` e de mentira."""

    def call(self, response=None, error=None):
        import requests
        with mock.patch.object(requests, 'get', side_effect=error, return_value=response) as get:
            try:
                return usage.fetch_raw('commanders/atraxa-praetors-voice'), get
            except usage.FetchError as raised:
                return raised, get

    def test_so_o_nome_da_carta_sai_e_o_cliente_e_generico(self):
        result, get = self.call(FakeResponse(200, b'{"ok": 1}'))
        self.assertEqual(result, ('ok', {'ok': 1}))
        args, kwargs = get.call_args
        self.assertEqual(args[0], 'https://json.edhrec.com/pages/commanders/atraxa-praetors-voice.json')
        self.assertEqual(set(kwargs['headers']), {'User-Agent', 'Accept'})
        agent = kwargs['headers']['User-Agent'].lower()
        for word in ('xmag', 'mtg_cards', 'ceiparm', '@', 'reis', 'django'):
            self.assertNotIn(word, agent)
        self.assertNotIn('params', kwargs)
        self.assertNotIn('cookies', kwargs)
        self.assertFalse(kwargs['allow_redirects'])
        self.assertLessEqual(kwargs['timeout'][0], 5)
        self.assertLessEqual(kwargs['timeout'][1], 10)

    def test_pagina_que_nao_existe(self):
        self.assertEqual(self.call(FakeResponse(403, b'<Error>AccessDenied</Error>'))[0], ('missing', None))
        self.assertEqual(self.call(FakeResponse(404))[0], ('missing', None))

    def test_falhas_viram_fetcherror(self):
        import requests
        self.assertIsInstance(self.call(FakeResponse(500))[0], usage.FetchError)
        self.assertIsInstance(self.call(FakeResponse(429))[0], usage.FetchError)
        self.assertIsInstance(self.call(error=requests.ConnectTimeout())[0], usage.FetchError)
        self.assertIsInstance(self.call(error=requests.ConnectionError())[0], usage.FetchError)

    def test_corpo_que_nao_e_json(self):
        self.assertIsInstance(self.call(FakeResponse(200, b'<html>manutencao</html>'))[0], usage.BadPayload)
        self.assertIsInstance(self.call(FakeResponse(200, b'[1, 2]'))[0], usage.BadPayload)
        self.assertIsInstance(self.call(FakeResponse(200, b'\xff\xfe'))[0], usage.BadPayload)

    def test_resposta_grande_demais(self):
        with mock.patch.object(usage, 'MAX_BYTES', 10):
            self.assertIsInstance(self.call(FakeResponse(200, b'{"a": "' + b'x' * 40 + b'"}'))[0], usage.FetchError)

    def test_limite_de_ritmo(self):
        clock = {'now': 100.0}
        slept = []

        def sleep(seconds):
            slept.append(seconds)
            clock['now'] += seconds

        with mock.patch.dict(usage._pace_state, {'last': 0.0}):
            usage.pace(0.6, clock=lambda: clock['now'], sleep=sleep)       # primeira: passa direto
            usage.pace(0.6, clock=lambda: clock['now'], sleep=sleep)       # colada na anterior: espera
            clock['now'] += 2.0
            usage.pace(0.6, clock=lambda: clock['now'], sleep=sleep)       # ja passou o intervalo
        self.assertEqual(len(slept), 1)
        self.assertAlmostEqual(slept[0], 0.6, places=3)


# ------------------------------------------------------------------- guarda

class CacheTests(UsageCase):
    KEY = 'atraxa-praetors-voice'
    PATH = 'commanders/atraxa-praetors-voice'

    def atraxa(self, **kwargs):
        return usage.commander([("Atraxa, Praetors' Voice", '')], **kwargs)

    def test_busca_uma_vez_e_guarda(self):
        first = self.atraxa()
        self.assertTrue(first)
        self.assertFalse(first.pending)
        self.assertEqual(self.source.calls, [self.PATH])
        row = CardUsage.objects.get(kind=usage.COMMANDER, key=self.KEY)
        self.assertEqual(row.status, CardUsage.OK)
        self.assertEqual(row.payload['path'], self.PATH)
        self.assertNotIn('container', row.payload, 'guarda os dados enxutos, nao a resposta inteira')

        again = self.atraxa()
        self.assertTrue(again)
        self.assertEqual(self.source.calls, [self.PATH], 'pagina fresca nao e buscada de novo')

    def test_pagina_vencida_e_renovada(self):
        self.atraxa()
        self.age(usage.COMMANDER, self.KEY, days=usage.FRESH_DAYS + 1)
        self.assertTrue(self.atraxa())
        self.assertEqual(len(self.source.calls), 2)
        row = CardUsage.objects.get(kind=usage.COMMANDER, key=self.KEY)
        self.assertLess(timezone.now() - row.fetched_at, timedelta(minutes=1))

    def test_rede_fora_sem_nada_guardado(self):
        self.source.down = True
        found = self.atraxa()
        self.assertFalse(found)
        self.assertFalse(found.pending)
        row = CardUsage.objects.get(kind=usage.COMMANDER, key=self.KEY)
        self.assertEqual((row.status, row.failures), ('error', 1))
        # Nao insiste em seguida: so depois da espera
        self.atraxa()
        self.assertEqual(len(self.source.calls), 1)
        self.age(usage.COMMANDER, self.KEY, seconds=usage.RETRY_SECONDS + 5)
        self.source.down = False
        self.assertTrue(self.atraxa())
        self.assertEqual(CardUsage.objects.get(kind=usage.COMMANDER, key=self.KEY).failures, 0)

    def test_rede_fora_nao_apaga_o_que_estava_guardado(self):
        good = self.atraxa().data
        self.age(usage.COMMANDER, self.KEY, days=usage.FRESH_DAYS + 1)
        self.source.down = True
        found = self.atraxa()
        self.assertTrue(found)
        self.assertEqual(found.data, good)
        row = CardUsage.objects.get(kind=usage.COMMANDER, key=self.KEY)
        self.assertEqual((row.status, row.failures), (CardUsage.OK, 1))

    def test_resposta_torta_nao_apaga_o_que_estava_guardado(self):
        good = self.atraxa().data
        self.age(usage.COMMANDER, self.KEY, days=usage.FRESH_DAYS + 1)
        self.source.garbage.add(self.PATH)
        found = self.atraxa()
        self.assertEqual(found.data, good)
        self.assertEqual(CardUsage.objects.get(kind=usage.COMMANDER, key=self.KEY).status, CardUsage.OK)

    def test_sumico_na_fonte_nao_apaga_o_que_estava_guardado(self):
        good = self.atraxa().data
        self.age(usage.COMMANDER, self.KEY, days=usage.FRESH_DAYS + 1)
        with mock.patch('cards.usage.fetch_raw', lambda path: ('missing', None)):
            found = self.atraxa()
        self.assertEqual(found.data, good)

    def test_resposta_torta_sem_nada_guardado(self):
        self.source.garbage.add(self.PATH)
        found = self.atraxa()
        self.assertFalse(found)
        self.assertEqual(CardUsage.objects.get(kind=usage.COMMANDER, key=self.KEY).status, 'error')

    def test_carta_que_a_fonte_nao_conhece(self):
        found = usage.card('Carta Que Nao Existe')
        self.assertFalse(found)
        self.assertTrue(found.missing)
        self.assertEqual(self.source.calls, ['cards/carta-que-nao-existe'])
        usage.card('Carta Que Nao Existe')
        self.assertEqual(len(self.source.calls), 1, '"nao existe" tambem fica guardado por uns dias')
        self.age(usage.CARD, 'carta-que-nao-existe', days=usage.MISSING_DAYS + 1)
        usage.card('Carta Que Nao Existe')
        self.assertEqual(len(self.source.calls), 2)

    def test_dupla_usa_a_mesma_pagina_nas_duas_ordens(self):
        found = usage.commander([('Toothy, Imaginary Friend', ''), ('Pir, Imaginative Rascal', '')])
        self.assertTrue(found)
        self.assertEqual(found.data['path'], 'commanders/pir-imaginative-rascal-toothy-imaginary-friend')
        calls = len(self.source.calls)
        other = usage.commander([('Pir, Imaginative Rascal', ''), ('Toothy, Imaginary Friend', '')])
        self.assertEqual(other.data, found.data)
        self.assertEqual(len(self.source.calls), calls, 'a outra ordem usa a mesma pagina guardada')
        self.assertEqual(CardUsage.objects.filter(kind=usage.COMMANDER).count(), 1)

    def test_dupla_segue_o_redirecionamento_da_fonte(self):
        # A fonte guarda a dupla numa ordem so; pela outra ela manda seguir para o endereco certo
        self.source.extra['commanders/aaa-zzz'] = recorded('commanders/toothy-imaginary-friend-pir-imaginative-rascal')
        found = usage.get(usage.COMMANDER, 'pair/aaa+zzz')
        self.assertTrue(found)
        self.assertEqual(self.source.calls, ['commanders/aaa-zzz',
                                             'commanders/pir-imaginative-rascal-toothy-imaginary-friend'])
        self.assertEqual(found.data['path'], 'commanders/pir-imaginative-rascal-toothy-imaginary-friend')

    def test_dupla_tenta_a_outra_ordem_quando_a_primeira_nao_existe(self):
        self.source.extra['commanders/zzz-aaa'] = recorded('commanders/atraxa-praetors-voice')
        found = usage.get(usage.COMMANDER, 'pair/aaa+zzz')
        self.assertTrue(found)
        self.assertEqual(self.source.calls, ['commanders/aaa-zzz', 'commanders/zzz-aaa'])

    def test_redirecionamento_estranho_nao_e_seguido(self):
        self.source.extra['commanders/aaa'] = {'redirect': 'https://outro.exemplo/commanders/x'}
        self.assertFalse(usage.get(usage.COMMANDER, 'aaa'))
        self.assertEqual(self.source.calls, ['commanders/aaa'])
        self.source.extra['commanders/bbb'] = {'redirect': '/commanders/bbb'}
        self.assertFalse(usage.get(usage.COMMANDER, 'bbb'))
        self.assertEqual(self.source.calls.count('commanders/bbb'), 1, 'nao fica dando voltas')

    def test_desligado_nao_busca_nada(self):
        with override_settings(CARD_USAGE_ONLINE=False):
            found = self.atraxa(wait=2)
        self.assertFalse(found)
        self.assertFalse(found.pending)
        self.assertEqual(self.source.calls, [])
        self.assertFalse(CardUsage.objects.exists())

    def test_desligado_ainda_serve_o_que_esta_guardado(self):
        self.atraxa()
        self.age(usage.COMMANDER, self.KEY, days=400)
        with override_settings(CARD_USAGE_ONLINE=False):
            self.assertTrue(self.atraxa())
        self.assertEqual(len(self.source.calls), 1)

    def test_tres_falhas_seguidas_fazem_a_fila_descansar(self):
        self.source.down = True
        for name in ('Um', 'Dois', 'Tres'):
            usage.card(name)
        self.assertTrue(usage.breaker_open())
        usage.card('Quatro')
        self.assertEqual(len(self.source.calls), 3, 'com a fonte fora, para de tentar por alguns minutos')

    def test_erro_inesperado_nao_sobe(self):
        with mock.patch('cards.usage.fetch_raw', side_effect=RuntimeError('quebrou')):
            with self.assertLogs(usage.log, level='ERROR'):
                found = self.atraxa()
        self.assertFalse(found)
        self.assertEqual(CardUsage.objects.get(kind=usage.COMMANDER, key=self.KEY).status, 'error')

    def test_chave_estranha_nao_vira_requisicao(self):
        self.assertFalse(usage.get(usage.CARD, '../../etc/passwd'))
        self.assertFalse(usage.get(usage.CARD, 'a b?c=d'))
        self.assertEqual(self.source.calls, [])

    def test_dados_de_versao_antiga_sao_renovados(self):
        self.atraxa()
        row = CardUsage.objects.get(kind=usage.COMMANDER, key=self.KEY)
        row.payload['v'] = 0
        row.save()
        self.atraxa()
        self.assertEqual(len(self.source.calls), 2)


# ------------------------------------------------- catalogo de teste e motores

class CatalogCase(UsageCase, TableTestCase):
    """Catalogo pequeno de verdade (cartas das respostas gravadas) com os indices montados."""

    @classmethod
    def setUpTestData(cls):
        rows = json.loads((DATA / 'catalog.json').read_text(encoding='utf-8'))
        cards = []
        for row in rows:
            row = dict(row)
            row['scryfall_id'] = uuid.UUID(row['scryfall_id'])
            row['oracle_id'] = uuid.UUID(row['oracle_id']) if row['oracle_id'] else None
            row['released_at'] = date.fromisoformat(row['released_at']) if row['released_at'] else None
            row['image_normal'] = 'https://img.test/%s.jpg' % row['scryfall_id']
            cards.append(Card(**row))
        Card.objects.bulk_create(cards)
        cls.synergy_index = S.build_index()
        cls.commander_index = commanders.build_index()
        cls.profile = make_profile('Ana')

    def setUp(self):
        super().setUp()
        S.install_index(self.synergy_index)
        saved = dict(commanders._cache)
        commanders._cache.update(index=self.commander_index, checked=time.time(), signature=commanders._signature())
        self.addCleanup(commanders._cache.update, saved)
        self.addCleanup(S.install_index, None)
        for forget in (related.forget, deckplan._neighbor_cache.clear):
            forget()
            self.addCleanup(forget)
        pairing._pairables.update(index=None, items=[])
        played._names.update(built=None, map={})

    def card(self, name):
        return Card.objects.get(name=name)

    def entry(self, name):
        return self.commander_index['by_name'][name.lower()]

    def plan(self, name, partner=None, **kwargs):
        return deckplan.Plan(self.synergy_index, self.entry(name), self.entry(partner) if partner else None, **kwargs)


class NameMatchTests(CatalogCase):
    def test_nome_da_fonte_casa_com_o_catalogo(self):
        index = self.synergy_index
        self.assertEqual(played.find(index, 'Sol Ring')[S.R_NAME], 'Sol Ring')
        self.assertEqual(played.find(index, 'SOL RING')[S.R_NAME], 'Sol Ring')
        self.assertEqual(played.find(index, "Lim-Dul's Vault")[S.R_NAME], "Lim-Dûl's Vault")
        self.assertIsNone(played.find(index, 'Carta Que Nao Existe'))

    def test_carta_de_duas_faces_casa_pela_frente(self):
        double = next((record for record in self.synergy_index['cards'] if ' // ' in record[S.R_NAME]), None)
        self.assertIsNotNone(double, 'o catalogo de teste precisa de uma carta de duas faces')
        front = double[S.R_NAME].split(' // ')[0]
        self.assertEqual(played.find(self.synergy_index, front)[S.R_ID], double[S.R_ID])

    def test_carta_banida_nao_casa(self):
        self.assertTrue(Card.objects.filter(name='Black Lotus').exists())
        self.assertIsNone(played.find(self.synergy_index, 'Black Lotus'))

    def test_poucos_decks_puxam_a_porcentagem_para_o_normal(self):
        self.assertAlmostEqual(played.steady_share(5000, 10000, 0.1), 0.5, delta=0.01)
        self.assertLess(played.steady_share(3, 6, 0.05), 0.15)
        self.assertEqual(played.percent(0.004), 1)
        self.assertEqual(played.thousands(47765), '47.765')


class DeckPlanTests(CatalogCase):
    def check_list(self, plan, items):
        total = sum(item['qty'] for item in items)
        self.assertEqual(total, plan.size)
        names = [item['record'][S.R_NAME] for item in items]
        self.assertEqual(len(names), len(set(names)), 'carta repetida')
        for item in items:
            record = item['record']
            self.assertFalse(record[S.R_MASK] & ~plan.mask, '%s esta fora da identidade' % record[S.R_NAME])
            if item['qty'] > 1:
                self.assertTrue(record[S.R_FLAGS] & S.F_BASIC, '%s repetida sem ser terreno basico' % record[S.R_NAME])
            self.assertNotIn(played.front(record[S.R_NAME]).lower(), plan.skip, 'o comandante entrou na lista')
        lands = sum(item['qty'] for item in items if item['record'][S.R_FLAGS] & S.F_LAND)
        self.assertGreaterEqual(lands, deckplan.LANDS_RANGE[0])
        self.assertLessEqual(lands, deckplan.LANDS_RANGE[1])
        return lands

    def test_lista_pronta_com_os_decks_do_comandante(self):
        plan = self.plan("Atraxa, Praetors' Voice")
        self.assertEqual(plan.source, 'usage')
        self.assertGreater(plan.shown_decks, 40000)
        items = deckplan.autobuild(plan)
        self.check_list(plan, items)
        names = {item['record'][S.R_NAME] for item in items}
        for staple in ('Sol Ring', 'Arcane Signet', 'Tekuthal, Inquiry Dominus', 'Evolution Sage', 'Command Tower'):
            self.assertIn(staple, names)
        known = [item for item in items if item['use'] is not None]
        self.assertGreater(len(known), 60, 'a maior parte da lista tem numero de uso')
        roles = {role: 0 for role in S.ROLE_ORDER}
        for item in items:
            for role in plan.roles_of(item['record'], item['tag']):
                roles[role] += 1
        for role in ('ramp', 'draw', 'removal'):
            self.assertGreaterEqual(roles[role], deckplan.ROLE_FLOORS_SOFT[role], role)

    def spells(self, plan):
        return [deckplan._item(plan, *row) for row in plan.pool() if not row[0][S.R_FLAGS] & S.F_LAND]

    def test_piso_de_funcao_acompanha_os_decks_do_comandante(self):
        plan = self.plan("Atraxa, Praetors' Voice")
        spells = self.spells(plan)
        floors = deckplan.role_floors(plan, spells, 63)
        for role, default in deckplan.ROLE_FLOORS.items():
            self.assertLessEqual(floors[role], default, role)
            self.assertGreaterEqual(floors[role], deckplan.ROLE_FLOORS_SOFT[role], role)
        # Decks que nao jogam limpeza de mesa: o piso cai para uma so, em vez de duas
        no_wipes = [item for item in spells if 'wipe' not in plan.roles_of(item['record'], item['tag'])]
        self.assertLess(len(no_wipes), len(spells), 'as respostas gravadas precisam de alguma limpeza')
        self.assertEqual(deckplan.role_floors(plan, no_wipes, 63)['wipe'], 1)
        self.assertGreaterEqual(deckplan.role_floors(plan, no_wipes, 63)['ramp'], deckplan.ROLE_FLOORS_SOFT['ramp'])

    def test_sem_limpeza_nos_decks_nem_nas_cores_o_piso_e_zero_e_a_lista_sai_sem(self):
        # Verde puro (Wilson + Raised by Giants): os decks nao jogam limpeza e nao ha uma das de sempre nas cores
        plan = self.plan("Atraxa, Praetors' Voice")
        plan._pool = [row for row in plan.pool() if 'wipe' not in plan.roles_of(row[0], row[4])]
        spells = self.spells(plan)
        with mock.patch('cards.deckplan.role_fill', return_value=[]):
            self.assertEqual(deckplan.role_floors(plan, spells, 63)['wipe'], 0)
            self.assertEqual(plan.summary()['floors']['wipe'], 0)
            items = deckplan.autobuild(plan)
        self.check_list(plan, items)
        self.assertFalse([item for item in items if 'wipe' in plan.roles_of(item['record'], item['tag'])])

    def test_deck_que_nao_usa_limpeza_ganha_no_maximo_uma_das_que_todo_mundo_joga(self):
        plan = self.plan("Atraxa, Praetors' Voice")
        plan._pool = [row for row in plan.pool() if 'wipe' not in plan.roles_of(row[0], row[4])]
        wipes = [item for item in deckplan.autobuild(plan)
                 if 'wipe' in plan.roles_of(item['record'], item['tag'])]
        self.assertLessEqual(len(wipes), 1)
        for item in wipes:
            self.assertIsNone(item['use'])
            self.assertLessEqual(item['record'][S.R_RANK], deckplan.WIPE_STAPLE_RANK)
            self.assertFalse(self.synergy_index['traits'].get(item['record'][S.R_ID], 0) & S.T_TRIBAL_WIPE)

    def test_piso_de_funcao_cheio_quando_ha_pouco_dado(self):
        plan = self.plan("Atraxa, Praetors' Voice")
        spells = [item for item in self.spells(plan) if 'wipe' not in plan.roles_of(item['record'], item['tag'])]
        plan.shown_decks = deckplan.FLOOR_TRUST_DECKS - 1
        self.assertEqual(deckplan.role_floors(plan, spells, 63), deckplan.ROLE_FLOORS)
        plan.shown_decks = 5000
        plan.source = 'neighbors'
        self.assertEqual(deckplan.role_floors(plan, spells, 63), deckplan.ROLE_FLOORS)

    def test_terrenos_seguem_a_media_dos_decks_do_comandante(self):
        low, high = deckplan.LANDS_RANGE_TRUSTED
        for decks, average, expected in ((47765, 31, 33), (47765, 36, 37), (47765, 39, 39), (47765, 12, low), (47765, 60, high),
                                         (300, 28, deckplan.LANDS_RANGE[0]), (300, 60, deckplan.LANDS_RANGE[1])):
            plan = self.plan("Atraxa, Praetors' Voice")
            plan.shown_decks = decks
            plan.data = dict(plan.data, types=dict(plan.data['types'], land=average))
            items = deckplan.autobuild(plan)
            lands = sum(item['qty'] for item in items if item['record'][S.R_FLAGS] & S.F_LAND)
            self.assertEqual(lands, expected, (decks, average))
            self.assertEqual(sum(item['qty'] for item in items), 99)

    def test_limpeza_sem_numero_so_entra_se_for_das_que_todo_mundo_joga(self):
        plan = self.plan("Atraxa, Praetors' Voice")
        every = deckplan.role_fill(plan, 'wipe')
        staples = deckplan.role_fill(plan, 'wipe', staples_only=True)
        self.assertTrue(every)
        self.assertTrue(all(item[0][S.R_RANK] <= deckplan.WIPE_STAPLE_RANK for item in staples))
        self.assertTrue(all(item[0][S.R_RANK] <= deckplan.WIPE_SHELF_RANK for item in every))
        traits = self.synergy_index['traits']
        self.assertFalse(any(traits.get(item[0][S.R_ID], 0) & S.T_TRIBAL_WIPE for item in every))
        ranks = [item[0][S.R_RANK] for item in every]
        self.assertEqual(ranks, sorted(ranks), 'limpeza vai pela mais usada no formato, nao pelo estilo')

    def test_terreno_nao_leva_etiqueta_de_estilo_de_mana(self):
        plan = self.plan("Atraxa, Praetors' Voice")
        for card in deckplan.present(plan, deckplan.autobuild(plan)):
            if card['g'] == 'land':
                self.assertFalse(set(card['why']) & deckplan.MANA_STYLE_LABELS, card['name'])
            elif 'ramp' not in card['roles']:
                self.assertNotIn('Ramp', card['why'], card['name'])

    def test_lista_nao_fica_mais_pesada_que_a_curva_dos_decks(self):
        plan = self.plan("Atraxa, Praetors' Voice")
        items = [item for item in deckplan.autobuild(plan) if not item['record'][S.R_FLAGS] & S.F_LAND]
        caps = deckplan._curve_caps(plan.data, len(items))
        heavy = sum(1 for item in items if item['record'][S.R_CMC] >= 6)
        self.assertLessEqual(heavy, caps[6] + caps[7])

    def test_terrenos_basicos_so_das_cores_do_deck(self):
        plan = self.plan("Atraxa, Praetors' Voice")
        basics = {item['record'][S.R_NAME]: item['qty'] for item in deckplan.autobuild(plan)
                  if item['record'][S.R_FLAGS] & S.F_BASIC}
        self.assertNotIn('Mountain', basics)
        self.assertTrue(basics)

    def test_numero_e_motivo_no_que_vai_para_a_tela(self):
        plan = self.plan("Atraxa, Praetors' Voice")
        cards = {card['name']: card for card in deckplan.present(plan, deckplan.autobuild(plan))}
        ring = cards['Sol Ring']
        self.assertGreater(ring['use'], 80)
        self.assertEqual(ring['used'][0], '%d%% dos decks' % ring['use'])
        self.assertIn('47.765 decks de Atraxa', ring['useTitle'])
        tekuthal = cards['Tekuthal, Inquiry Dominus']
        self.assertTrue(any('sinergia' in text for text in tekuthal['used']))
        self.assertEqual(sum(card['qty'] for card in cards.values()), 99)

    def test_dupla_tem_98_cartas_e_so_as_cores_dos_dois(self):
        plan = self.plan('Pir, Imaginative Rascal', 'Toothy, Imaginary Friend')
        self.assertEqual((plan.size, plan.source, plan.merged['identity']), (98, 'usage', 'UG'))
        items = deckplan.autobuild(plan)
        self.check_list(plan, items)
        names = {item['record'][S.R_NAME] for item in items}
        self.assertNotIn('Pir, Imaginative Rascal', names)
        self.assertNotIn('Toothy, Imaginary Friend', names)
        self.assertIn('Hardened Scales', names)

    def test_sem_rede_e_sem_nada_guardado_cai_para_a_heuristica_local(self):
        self.source.down = True
        plan = self.plan("Atraxa, Praetors' Voice")
        self.assertEqual(plan.source, 'local')
        items = deckplan.autobuild(plan)
        self.check_list(plan, items)
        self.assertTrue(all(item['use'] is None for item in items))
        summary = plan.summary()
        self.assertIsNone(summary['credit'])
        self.assertIn('Sem dados de uso', summary['text'])
        cards = deckplan.present(plan, items)
        self.assertTrue(all(card['used'] == [] for card in cards))

    def test_comandante_sem_pagina_usa_os_parecidos_quando_ha(self):
        # A fonte nao conhece a Alesha nova; so ha um comandante guardado, de outras cores: fica a heuristica local
        usage.commander([("Atraxa, Praetors' Voice", '')])
        plan = self.plan('Alesha, Who Makes History')
        self.assertEqual(plan.source, 'local')
        self.check_list(plan, deckplan.autobuild(plan))

    def test_sugestoes_na_ordem_do_uso(self):
        plan = self.plan("Atraxa, Praetors' Voice")
        sections = {section['id']: section for section in deckplan.suggestions(plan)}
        self.assertEqual(list(sections), [category['id'] for category in S.CATEGORIES])
        ramp = sections['ramp']['cards']
        self.assertEqual(ramp[0]['name'], 'Sol Ring')
        uses = [card['use'] for card in ramp if card.get('use') is not None]
        self.assertEqual(uses, sorted(uses, reverse=True))
        self.assertGreater(sections['ramp']['known'], 3)
        for section in sections.values():
            for card in section['cards']:
                record = played.find(self.synergy_index, card['name'])
                self.assertFalse(record[S.R_MASK] & ~plan.mask, card['name'])
        lands = sections['land']['cards']
        self.assertEqual(lands[0]['name'], 'Command Tower')
        self.assertFalse(any(card['basic'] for card in lands))

    def test_combina_com_o_que_ja_esta_no_deck(self):
        usage.card('Doubling Season')     # a pagina da carta ja guardada
        plan = self.plan("Atraxa, Praetors' Voice")
        have = [self.card('Doubling Season').id]
        found = {}
        for section in deckplan.suggestions(plan, have):
            for card in section['cards']:
                for text in card['used']:
                    if text.startswith('combina com'):
                        found[card['name']] = text
        self.assertTrue(found, 'nenhuma carta com "combina com"')
        self.assertTrue(all(text == 'combina com Doubling Season que você já tem' for text in found.values()))
        self.assertNotIn('Doubling Season', found)

    def test_resumo_diz_de_onde_vem(self):
        plan = self.plan("Atraxa, Praetors' Voice")
        summary = plan.summary()
        self.assertEqual(summary['source'], 'usage')
        self.assertEqual(summary['credit']['name'], 'EDHREC')
        self.assertIn('47.765', summary['text'])
        self.assertIn('infect', [theme['slug'] for theme in summary['themes']])

    def test_rampa_nao_passa_muito_do_que_os_decks_do_comandante_usam(self):
        plan = self.plan("Atraxa, Praetors' Voice")
        usual = plan.summary()['usual']['ramp']
        ramp = sum(1 for item in deckplan.autobuild(plan) if not item['record'][S.R_FLAGS] & S.F_LAND
                   and 'ramp' in plan.roles_of(item['record'], item['tag']))
        self.assertLessEqual(ramp, max(deckplan.RAMP_CEILING_MIN, usual + deckplan.RAMP_OVER_USUAL))

    def test_resumo_diz_quanto_de_cada_funcao_um_deck_medio_tem(self):
        usual = self.plan("Atraxa, Praetors' Voice").summary()['usual']
        self.assertEqual(set(usual), set(S.ROLE_ORDER))
        self.assertGreater(usual['ramp'], 3)
        self.assertTrue(all(isinstance(amount, int) for amount in usual.values()))
        summary = self.plan("Atraxa, Praetors' Voice").summary()
        self.assertEqual(summary['lands'], deckplan.LANDS_GOOD)
        for role, default in deckplan.ROLE_FLOORS.items():
            self.assertLessEqual(summary['floors'][role], default)
            self.assertGreaterEqual(summary['floors'][role], deckplan.ROLE_FLOORS_SOFT[role])
        self.source.down = True
        related.forget()
        CardUsage.objects.all().delete()
        local = self.plan("Atraxa, Praetors' Voice").summary()
        self.assertEqual(local['usual'], {})
        self.assertEqual(local['floors'], deckplan.ROLE_FLOORS)
        self.assertEqual(local['lands'], deckplan.LANDS_DEFAULT)

    def test_tema_que_a_fonte_nao_tem_volta_para_todos_os_decks(self):
        plan = self.plan("Atraxa, Praetors' Voice", theme='tema-inventado')
        self.assertEqual((plan.source, plan.theme), ('usage', ''))


class PairingTests(CatalogCase):
    def test_partner_with_poe_o_par_do_texto_primeiro(self):
        found = pairing.partners_for(self.card('Pir, Imaginative Rascal'))
        self.assertEqual(found['kind'], 'with')
        first = found['items'][0]
        self.assertEqual(first['name'], 'Toothy, Imaginary Friend')
        self.assertTrue(first['named'])
        self.assertIn('Par indicado no texto', first['why'])
        self.assertIn('partner=%d' % self.card('Toothy, Imaginary Friend').id, first['builder_url'])

    def test_partner_generico_na_ordem_dos_decks_juntos(self):
        found = pairing.partners_for(self.card('Tymna the Weaver'))
        self.assertEqual((found['kind'], found['source']), ('partner', 'usage'))
        names = [item['name'] for item in found['items']]
        self.assertEqual(names[:2], ["Kraum, Ludevic's Opus", 'Thrasios, Triton Hero'])
        self.assertIn('decks juntos', found['items'][0]['why'][0])
        self.assertNotIn('Tymna the Weaver', names)
        self.assertNotIn('Pir, Imaginative Rascal', names, '"Partner with" nao e Partner generico')

    def test_sem_rede_os_parceiros_continuam_com_o_do_texto_primeiro(self):
        self.source.down = True
        found = pairing.partners_for(self.card('Pir, Imaginative Rascal'))
        self.assertEqual(found['items'][0]['name'], 'Toothy, Imaginary Friend')
        tymna = pairing.partners_for(self.card('Tymna the Weaver'))
        self.assertEqual(tymna['source'], 'local')
        self.assertTrue(tymna['items'])

    def test_background_e_quem_escolhe(self):
        wilson = pairing.partners_for(self.card('Wilson, Refined Grizzly'))
        self.assertEqual(wilson['kind'], 'background')
        self.assertIn('Raised by Giants', [item['name'] for item in wilson['items']])
        background = pairing.partners_for(self.card('Raised by Giants'))
        self.assertEqual(background['kind'], 'chooser')
        self.assertIn('Wilson, Refined Grizzly', [item['name'] for item in background['items']])

    def test_carta_sem_dupla(self):
        self.assertIsNone(pairing.partners_for(self.card("Atraxa, Praetors' Voice")))
        self.assertIsNone(pairing.partners_for(self.card('Sol Ring')))

    def test_quem_pode_comandar_junto(self):
        self.assertTrue(pairing.can_pair(self.card('Tymna the Weaver'), self.card('Thrasios, Triton Hero')))
        self.assertTrue(pairing.can_pair(self.card('Pir, Imaginative Rascal'), self.card('Toothy, Imaginary Friend')))
        self.assertFalse(pairing.can_pair(self.card('Pir, Imaginative Rascal'), self.card('Tymna the Weaver')))
        self.assertFalse(pairing.can_pair(self.card("Atraxa, Praetors' Voice"), self.card('Tymna the Weaver')))

    def test_cartas_citadas_pelo_nome(self):
        named = pairing.named_cards(self.card('Pir, Imaginative Rascal'))
        self.assertEqual([item['name'] for item in named], ['Toothy, Imaginary Friend'])
        self.assertEqual(pairing.named_cards(self.card('Sol Ring')), [])


class RelatedTests(CatalogCase):
    def chips(self, card):
        return [chip['t'] for chip in card['why']]

    def test_comandante_mostra_o_que_os_decks_dele_jogam(self):
        data = related.related(self.card("Atraxa, Praetors' Voice"))
        self.assertEqual((data['state'], data['mode'], data['source']), ('ready', 'commander', 'usage'))
        self.assertEqual(data['credit']['name'], 'EDHREC')
        self.assertIn('47.765 decks', data['lead'])
        groups = {group['id']: group for group in data['groups']}
        top = groups['top']['cards']
        self.assertEqual(top[0]['name'], 'Sol Ring')
        self.assertRegex(self.chips(top[0])[0], r'^\d+% dos decks$')
        signature = groups['signature']['cards']
        self.assertTrue(all(any('sinergia' in text for text in self.chips(card)) for card in signature))
        self.assertIn('land', groups)
        self.assertEqual(groups['land']['cards'][0]['name'], 'Command Tower')
        self.assertIn('Infect', [theme['t'] for theme in data['themes']])
        self.assertTrue(all('theme=' in theme['href'] for theme in data['themes']))
        self.assertFalse(data['pending'])

    def test_fonte_fora_do_ar_cai_para_a_heuristica_sem_prometer_numero(self):
        self.source.down = True
        data = related.related(self.card("Atraxa, Praetors' Voice"))
        self.assertEqual((data['state'], data['source']), ('ready', 'local'))
        self.assertIn('Sem dados de uso', data['lead'])
        self.assertIsNone(data.get('credit'))
        for group in data['groups']:
            for card in group['cards']:
                for text in self.chips(card):
                    self.assertNotIn('% dos decks', text)
        self.assertTrue(data['groups'])

    def test_carta_comum_mostra_o_que_joga_junto_e_quem_usa(self):
        data = related.related(self.card('Doubling Season'))
        self.assertEqual((data['mode'], data['source']), ('card', 'usage'))
        groups = {group['id']: group for group in data['groups']}
        close = groups['top']
        self.assertEqual(close['name'], 'Jogam junto')
        names = [card['name'] for card in close['cards']]
        self.assertIn('Anointed Procession', names)
        self.assertNotIn('Sol Ring', names, 'carta que esta em todo deck nao "joga junto"')
        procession = next(card for card in close['cards'] if card['name'] == 'Anointed Procession')
        self.assertRegex(self.chips(procession)[0], r'^\d+% dos decks$')
        # A porcentagem e sobre TODOS os decks com a carta, nao so os que poderiam usar a outra pela cor
        page = usage.parse_card(recorded('cards/doubling-season'))
        row = next(item for item in page['cards'] if item[0] == 'Anointed Procession')
        self.assertLess(row[3], page['decks'], 'a resposta gravada precisa de uma carta com recorte de cor')
        self.assertEqual(self.chips(procession)[0], '%d%% dos decks' % played.percent(row[2] / page['decks']))
        self.assertIn(played.thousands(page['decks']), procession['why'][0]['h'])
        self.assertRegex(self.chips(procession)[1], r'^\d+(,\d)?x o esperado$')
        self.assertIn('Sol Ring', [card['name'] for card in groups['all']['cards']])
        self.assertEqual(data['commanders'][0]['name'], "Atraxa, Praetors' Voice")
        self.assertEqual(data['commanders_title'], 'Comandantes que mais usam')
        self.assertRegex(data['commanders'][0]['why'][0]['t'], r'^\d+% dos decks$')

    def test_carta_que_a_fonte_nao_conhece_usa_a_heuristica(self):
        data = related.related(self.card('Mind Stone'))
        self.assertEqual((data['state'], data['source']), ('ready', 'local'))
        self.assertIn('Sem dados de uso', data['lead'])

    def test_par_do_texto_vem_primeiro_e_valem_os_decks_da_dupla(self):
        data = related.related(self.card('Pir, Imaginative Rascal'))
        self.assertEqual(data['partners']['items'][0]['name'], 'Toothy, Imaginary Friend')
        self.assertEqual(data['groups'][0]['cards'][0]['name'], 'Toothy, Imaginary Friend')
        self.assertEqual(data['groups'][0]['cards'][0]['why'][0]['t'], 'Citada no texto')
        self.assertEqual(data['source'], 'usage')
        self.assertIn('Pir + Toothy', data['lead'])
        self.assertIn('partner=', data['builder_url'])

    def test_resposta_em_json_pela_pagina(self):
        self.login(self.profile)
        response = self.client.get(reverse('card_related', args=[self.card("Atraxa, Praetors' Voice").id]))
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data['source'], 'usage')
        self.assertEqual(data['groups'][0]['cards'][0]['name'], 'Sol Ring')

    def test_pagina_segue_de_pe_com_a_fonte_fora(self):
        self.source.down = True
        self.login(self.profile)
        response = self.client.get(reverse('card_related', args=[self.card('Sol Ring').id]))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['state'], 'ready')

    def test_resultado_pendente_nao_fica_guardado_em_memoria(self):
        card = self.card("Atraxa, Praetors' Voice")
        pending = deckplan.Plan(self.synergy_index, self.entry(card.name))
        pending.pending = True
        with mock.patch('cards.related.deckplan.Plan', return_value=pending):
            first = related.related(card)
        self.assertTrue(first['pending'])
        again = related.related(card)
        self.assertFalse(again['pending'])


class SimilarTests(CatalogCase):
    def names(self, found, tier=None):
        return [item['record'][S.R_NAME] for item in found['items'] if tier is None or item['tier'] == tier]

    def test_pedra_de_mana_disputa_vaga_com_pedra_de_mana(self):
        found = similar.for_card(self.card('Sol Ring'))
        self.assertEqual(found['state'], 'ready')
        self.assertIn('Pedra de mana', found['role'])
        names = self.names(found)
        for rock in ('Arcane Signet', 'Mind Stone', 'Thought Vessel', 'Mana Vault'):
            self.assertIn(rock, names)
        for other in ('Swords to Plowshares', 'Doubling Season', 'Command Tower', 'Sol Ring'):
            self.assertNotIn(other, names)

    def test_indicadas_pela_fonte_vem_na_frente(self):
        found = similar.for_card(self.card('Sol Ring'))
        self.assertEqual(found['source'], 'usage')
        picks = [item for item in found['items'] if item['pick']]
        self.assertTrue(picks)
        first_other = next(position for position, item in enumerate(found['items']) if not item['pick'])
        self.assertEqual(first_other, len([item for item in found['items'][:first_other]]))
        self.assertTrue(all(item['pick'] for item in found['items'][:len(picks)] if item['tier'] == 'same'))

    def test_sem_rede_ainda_acha_pela_funcao_e_pelo_uso(self):
        self.source.down = True
        found = similar.for_card(self.card('Sol Ring'))
        self.assertEqual((found['state'], found['source']), ('ready', 'local'))
        self.assertIsNone(found['credit'])
        names = self.names(found)
        self.assertIn('Arcane Signet', names)
        ranks = [item['record'][S.R_RANK] for item in found['items'] if item['tier'] == 'same' and item['score'] >= 6]
        self.assertTrue(ranks)

    def test_outras_cores_ficam_separadas(self):
        found = similar.for_card(self.card('Swords to Plowshares'))
        same, other = self.names(found, 'same'), self.names(found, 'other')
        self.assertIn('Path to Exile', same)
        for name in same:
            record = played.find(self.synergy_index, name)
            self.assertFalse(record[S.R_MASK] & ~S.COLOR_BITS['W'], name)
        self.assertTrue(other)
        tiers = [item['tier'] for item in found['items']]
        self.assertEqual(tiers, sorted(tiers, key=lambda tier: tier != 'same'), 'as de outras cores vem depois')

    def test_carta_fora_do_indice(self):
        self.assertEqual(similar.for_card(self.card('Black Lotus'))['state'], 'unknown')

    def test_tela_de_parecidas_usa_o_papel(self):
        self.login(self.profile)
        response = self.client.get(reverse('card_assistant'), {'similar_to': 'Sol Ring'})
        self.assertEqual(response.status_code, 200)
        self.assertIsNotNone(response.context['by_role'])
        names = [item['card'].name for item in response.context['similar_cards']]
        self.assertIn('Arcane Signet', names)
        self.assertContains(response, 'Pedra de mana')
        self.assertContains(response, 'Dados de uso')

    def test_tela_de_parecidas_respeita_os_filtros(self):
        self.login(self.profile)
        response = self.client.get(reverse('card_assistant'), {'similar_to': 'Sol Ring', 'cmc_max': '1'})
        cards = [item['card'] for item in response.context['similar_cards']]
        self.assertTrue(cards)
        self.assertTrue(all(card.cmc <= 1 for card in cards))

    def test_tela_de_parecidas_com_a_fonte_fora(self):
        self.source.down = True
        self.login(self.profile)
        response = self.client.get(reverse('card_assistant'), {'similar_to': 'Sol Ring'})
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context['similar_cards'])
        self.assertNotContains(response, 'Dados de uso')


class WarmCommandTests(CatalogCase):
    def setUp(self):
        super().setUp()
        interval = mock.patch.object(usage, 'MIN_INTERVAL', usage.MIN_INTERVAL)
        interval.start()
        self.addCleanup(interval.stop)

    def warm(self, **options):
        out, err = StringIO(), StringIO()
        call_command('warm_usage', pause=0, stdout=out, stderr=err, **options)
        return out.getvalue(), err.getvalue()

    def test_aquece_os_escolhidos(self):
        out, err = self.warm(only="Atraxa, Praetors' Voice;Tymna the Weaver;Comandante Inventado")
        self.assertTrue(CardUsage.objects.filter(kind=usage.COMMANDER, key='atraxa-praetors-voice', status='ok').exists())
        self.assertTrue(CardUsage.objects.filter(kind=usage.PARTNERS, key='tymna-the-weaver', status='ok').exists())
        self.assertIn('Comandante Inventado', err)
        self.assertIn('paginas guardadas', out)

    def test_o_que_ainda_vale_nao_e_buscado_de_novo(self):
        self.warm(only="Atraxa, Praetors' Voice")
        calls = len(self.source.calls)
        self.warm(only="Atraxa, Praetors' Voice")
        self.assertEqual(len(self.source.calls), calls)
        self.warm(only="Atraxa, Praetors' Voice", force=True)
        self.assertEqual(len(self.source.calls), calls + 1)

    def test_lista_dos_mais_jogados(self):
        self.warm(top=3, no_decks=True)
        self.assertTrue(CardUsage.objects.filter(kind=usage.TOP, key=usage.TOP_KEY, status='ok').exists())
        self.assertEqual(self.source.calls[0], 'commanders/year')
        self.assertGreaterEqual(CardUsage.objects.filter(kind=usage.COMMANDER).count(), 3)

    def test_fonte_fora_do_ar_para_cedo_e_nao_quebra(self):
        self.source.down = True
        names = [entry['name'] for entry in self.commander_index['entries']][:12]
        self.assertGreaterEqual(len(names), 8)
        out, err = self.warm(only=';'.join(names))
        self.assertEqual(len(self.source.calls), 5)
        self.assertIn('Cinco falhas seguidas', err)
        self.assertFalse(CardUsage.objects.filter(status='ok').exists())


class RoleTextTests(SimpleTestCase):
    """A funcao de uma carta pelo texto (como o indice le: minusculas, nome trocado por ~)."""

    def roles(self, text):
        found = S.card_roles(text)
        return {name for bit, name in ((S.ROLE_RAMP, 'ramp'), (S.ROLE_DRAW, 'draw'), (S.ROLE_REMOVAL, 'removal'),
                                       (S.ROLE_WIPE, 'wipe')) if found & bit}

    def traits(self, text, flags=0):
        return S.card_traits(flags, S.card_roles(text), text)

    def test_limpezas_de_mesa(self):
        for text in (
            "return target nonland permanent you don't control to its owner's hand.\noverload {6}{u}",   # Cyclonic Rift
            'choose one \u2014\n\u2022 destroy all dragon creatures.\n\u2022 destroy all non-dragon creatures.',  # Crux of Fate
            'each creature gets twice -x/-x until end of turn.',                                       # Nuclear Fallout
            "return all attacking creatures to their owner's hand.",                                   # Aetherize
            'destroy all artifacts, creatures, and enchantments.',
            '~ deals 13 damage to each creature.',
        ):
            self.assertEqual(self.roles(text), {'wipe'}, text)

    def test_o_que_nao_e_limpeza_de_mesa(self):
        hellkite = ('flying\n{2}: ~ gets +1/+0 until end of turn.\n{x}: destroy each nonland permanent with mana '
                    'value x whose controller was dealt combat damage by ~ this turn.')
        self.assertNotIn('wipe', self.roles(hellkite))
        # So artefatos e encantamentos: e resposta, nao limpeza de mesa
        self.assertEqual(self.roles('when ~ enters, destroy all artifacts and enchantments.'), {'removal'})
        self.assertEqual(self.roles('exile all creature cards from all graveyards.'), set())

    def test_limpeza_de_tribo(self):
        dominance = "choose a creature type. destroy all creatures that aren't of the chosen type."
        self.assertTrue(self.traits(dominance) & S.T_TRIBAL_WIPE)
        self.assertFalse(self.traits('destroy all creatures.') & S.T_TRIBAL_WIPE)

    def test_remocoes(self):
        for text in (
            'the owner of target permanent shuffles it into their library, then reveals the top card.',   # Chaos Warp
            'each opponent sacrifices a creature or planeswalker of their choice and gets a poison counter.',
            '~ deals damage to any target equal to the number of creatures you control.',                 # Massive Raid
            'exile target creature. its controller gains life equal to its power.',
        ):
            self.assertIn('removal', self.roles(text), text)

    def test_piscar_nao_e_remocao(self):
        self.assertNotIn('removal', self.roles(
            "exile target creature or enchantment, then return it to the battlefield under its owner's control."))
        self.assertNotIn('removal', self.roles(
            'flying\nwhen ~ enters, exile another target permanent. return that card to the battlefield under '
            "its owner's control at the beginning of the next end step."))

    def test_alvo_da_remocao(self):
        swords = self.traits('exile target creature. its controller gains life equal to its power.')
        disenchant = self.traits('destroy target artifact or enchantment.')
        beast = self.traits('destroy target permanent. its controller creates a 3/3 green beast creature token.')
        self.assertFalse(similar.same_targets(swords & similar.HITS, disenchant & similar.HITS))
        # Carta de modos (Light of Hope): o modo que poe marcador numa criatura nao faz dela remocao de criatura
        hope = self.traits('choose one \u2014\n\u2022 you gain 4 life.\n\u2022 destroy target enchantment.\n'
                           '\u2022 put a +1/+1 counter on target creature.')
        self.assertFalse(similar.same_targets(swords & similar.HITS, hope & similar.HITS))
        bolt = self.traits('~ deals 3 damage to any target.')
        self.assertTrue(similar.same_targets(swords & similar.HITS, bolt & similar.HITS))
        self.assertTrue(similar.same_targets(swords & similar.HITS, beast & similar.HITS))
        self.assertTrue(similar.same_targets(disenchant & similar.HITS, beast & similar.HITS))

    def test_rampa(self):
        ritual = S.F_INSTANT
        self.assertEqual(self.roles('add {b}{b}{b}.'), {'ramp'})                                   # Dark Ritual
        self.assertTrue(self.traits('add {b}{b}{b}.', ritual) & S.T_RITUAL)
        self.assertIn('ramp', self.roles('add {r} for each goblin on the battlefield.'))           # Brightstone Ritual
        self.assertIn('ramp', self.roles('red spells you cast cost {1} less to cast.'))            # Ruby Medallion
        self.assertIn('ramp', self.roles('sacrifice a goblin: add {r}.'))                          # Skirk Prospector
        self.assertFalse(self.traits('search your library for a basic land card, put it onto the battlefield '
                                     'tapped, then shuffle.', S.F_SORCERY) & S.T_RITUAL)
        self.assertNotIn('ramp', self.roles('spells your opponents cast cost {1} more to cast.'))

    def test_bonus_para_o_time(self):
        hoof = ('haste\nwhen ~ enters, creatures you control gain trample and get +x/+x until end of turn, where x '
                'is the number of creatures you control.')
        self.assertTrue(self.traits(hoof) & S.T_TEAM_PUMP)
        self.assertTrue(self.traits('other creatures you control get +2/+2 and gain vigilance and trample.')
                        & S.T_TEAM_PUMP)
        self.assertFalse(self.traits('other elf creatures you control get +1/+1.') & S.T_TEAM_PUMP)
        self.assertFalse(self.traits('trample\nwhen ~ enters, create three 1/1 colorless myr artifact creature '
                                     'tokens.') & S.T_TEAM_PUMP)

    def test_compra_de_uma_vez_so(self):
        archive = '{t}: add {c}{c}.\n{2}, {t}, sacrifice ~: draw two cards.'                        # Hedron Archive
        self.assertTrue(self.traits(archive) & S.T_ONESHOT_DRAW)
        self.assertTrue(self.traits('flying\nwhen ~ enters, draw two cards.') & S.T_ONESHOT_DRAW)   # Mulldrifter
        study = 'whenever an opponent casts a spell, you may draw a card unless that player pays {1}.'
        self.assertFalse(self.traits(study) & S.T_ONESHOT_DRAW)


class SimilarRoleTests(CatalogCase):
    def test_remocao_de_criatura_nao_disputa_vaga_com_remocao_de_artefato(self):
        found = similar.for_card(self.card('Swords to Plowshares'))
        traits = self.synergy_index['traits']
        for item in found['items']:
            record = item['record']
            if record[S.R_ROLES] & S.ROLE_REMOVAL and not item['pick']:
                hits = traits.get(record[S.R_ID], 0) & similar.HITS
                self.assertTrue(similar.same_targets(S.T_HITS_CREATURE, hits), record[S.R_NAME])

    def test_pedra_que_tambem_compra_continua_pedra(self):
        index = self.synergy_index
        rock = (1, 'Pedra', 4, 0, 500, None, S.F_ARTIFACT, b'', S.ROLE_RAMP | S.ROLE_DRAW, (), ())
        engine = (2, 'Motor', 3, 0, 40, None, S.F_ENCHANTMENT, b'', S.ROLE_DRAW, (), ())
        archive = similar.profile(rock, S.T_ONESHOT_DRAW)
        study = similar.profile(engine)
        self.assertEqual(archive['functions'], {'rock', 'draw-spell'})
        self.assertEqual(study['functions'], {'draw-engine'})
        self.assertLess(similar._score(study, archive)[0], 4.0, 'pedra de mana nao e parecida com compra recorrente')
        self.assertIsNotNone(index)

    def test_equipamento_ocupa_outra_vaga(self):
        rock = similar.profile((1, 'Pedra', 1, 0, 1, None, S.F_ARTIFACT, b'', S.ROLE_RAMP, (), ()))
        other = similar.profile((2, 'Outra pedra', 2, 0, 5, None, S.F_ARTIFACT, b'', S.ROLE_RAMP, (), ()))
        sword = similar.profile((3, 'Espada', 2, 0, 90, None, S.F_ARTIFACT | S.F_EQUIPMENT, b'', S.ROLE_RAMP, (), ()))
        self.assertGreaterEqual(similar._score(rock, other)[0], 4.0)
        self.assertLess(similar._score(rock, sword)[0], 4.0)

    def test_finalizador_de_time_so_e_parecido_com_bonus_para_o_time(self):
        hoof = similar.profile((1, 'Finalizador', 8, 0, 100, None, S.F_CREATURE, b'', 0, (), ()), S.T_TEAM_PUMP)
        stampede = similar.profile((2, 'Atropelo', 5, 0, 900, None, S.F_SORCERY, b'', 0, (), ()), S.T_TEAM_PUMP)
        big = similar.profile((3, 'Criatura grande', 7, 0, 300, None, S.F_CREATURE, b'', 0, (), ()))
        self.assertEqual(hoof['functions'], {'anthem'})
        self.assertGreaterEqual(similar._score(hoof, stampede)[0], 4.0)
        self.assertEqual(similar._score(hoof, big)[0], 0.0)
