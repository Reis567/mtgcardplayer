"""Cubos: ler a lista, salvar, buscar no CubeCobra (sem rede) e draftar com a lista guardada no evento."""
import json
import random
from unittest import mock

import requests
from django.test import TestCase

from accounts.models import PlayerProfile
from accounts.views import ACCESS_SESSION_KEY
from cards.models import Card
from decks import service as decks
from draft import boosters, cubes, service
from draft.models import DraftCard, DraftCube, DraftCubeCopy, DraftEvent, DraftPack, DraftPick

from .base import make_catalog


class Answer:
    def __init__(self, status=200, body=b'', kind='text/plain; charset=utf-8'):
        self.status_code, self.body, self.headers = status, body, {'Content-Type': kind}

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def iter_content(self, size):
        for start in range(0, len(self.body), size):
            yield self.body[start:start + size]


class CubeBase(TestCase):
    @classmethod
    def setUpTestData(cls):
        make_catalog()
        cls.owner = PlayerProfile.objects.create(nickname='Dona')
        cls.other = PlayerProfile.objects.create(nickname='Outro')
        cls.names = sorted(set(Card.objects.filter(set_code__in=('tst', 'old'), digital=False, is_variant=False, commander_legal='legal').exclude(
            type_line__startswith='Basic').exclude(layout='meld').values_list('name', flat=True)))

    def setUp(self):
        decks.forget_names()
        cubes._resolved.clear()
        cubes._arts.clear()
        cubes._last[0] = -100

    def cube(self, count=100, **extra):
        return cubes.save(self.owner, 'Meu cubo', '\n'.join(self.names[:count]), **extra)

    def event(self, cube, **extra):
        options = {'kind': 'cube', 'config': {'cube': str(cube.pk)}, 'seats': 2, 'packs': 3}
        return service.create_event(self.owner, **{**options, **extra})


class ReadingTests(CubeBase):
    def test_jeitos_de_escrever(self):
        one, two, three = self.names[:3]
        found = cubes.read(f'# meu cubo\n// comentario\n1 {one}\n2x {two} (TST) 12\n{three} [tst]\n{one.upper()} *F*\nNada Disso Existe\n\n# maybeboard\n{self.names[5]}')
        ids = {card.name: found['ids'].count(pk) for pk, card in found['cards'].items()}
        self.assertEqual(ids, {one: 2, two: 2, three: 1})
        self.assertEqual([row['name'] for row in found['missing']], ['Nada Disso Existe'])

    def test_csv_do_cubecobra(self):
        text = 'name,CMC,Type,Color,Set,Collector Number,maybeboard\n"%s",2,x,R,tst,1,false\n"%s",2,x,R,tst,1,true\n' % tuple(self.names[:2])
        self.assertEqual([card.name for card in cubes.read(text)['cards'].values()], [self.names[0]])

    def test_basico_e_carta_que_nao_serve_ficam_de_fora(self):
        found = cubes.read('10 Forest\nContract from Below\n' + self.names[0])
        self.assertEqual((len(found['ids']), sorted(found['left_out'])), (1, ['Contract from Below', 'Forest']))

    def test_nome_que_comeca_com_numero(self):
        Card.objects.filter(name=self.names[0]).update(name='12 Monges')
        decks.forget_names()
        found = cubes.read('12 Monges')
        self.assertEqual(len(found['ids']), 1)

    def test_lista_enorme(self):
        for text in ('x' * (cubes.MAX_TEXT + 1), 'a\n' * (cubes.MAX_LINES + 1), '\n'.join('20 ' + name for name in self.names[:120])):
            with self.assertRaises(cubes.CubeError):
                cubes.read(text)

    def test_prontos_inteiros(self):
        for name in cubes.ORDER:
            data = cubes.ready_file(name)
            self.assertGreaterEqual(len(data['cards']), 360)
            self.assertTrue(data['url'].startswith('https://cubecobra.com/') and data['by'] and data['hint'] and data['name'])
        self.assertIsNone(cubes.find('pronto:../../settings'))


class SaveTests(CubeBase):
    def test_salvar_mudar_apagar_so_o_dono(self):
        cube = self.cube()
        self.assertEqual((len(cube.cards), bool(cube.art)), (100, True))
        with self.assertRaises(cubes.CubeError):
            cubes.save(self.other, 'x', cube.text, str(cube.pk))
        with self.assertRaises(cubes.CubeError):
            cubes.remove(self.other, str(cube.pk))
        cubes.save(self.owner, 'Outro nome', '\n'.join(self.names[:95]), str(cube.pk))
        cube.refresh_from_db()
        self.assertEqual((cube.name, len(cube.cards), DraftCube.objects.count()), ('Outro nome', 95, 1))
        cubes.remove(self.owner, str(cube.pk))
        self.assertFalse(DraftCube.objects.exists())

    def test_pequeno_demais_ou_sem_nome(self):
        for name, count in (('x', 89), ('', 100)):
            with self.assertRaises(cubes.CubeError):
                cubes.save(self.owner, name, '\n'.join(self.names[:count]))


class FetchTests(CubeBase):
    def test_enderecos(self):
        for link in ('https://cubecobra.com/cube/overview/abc_1', 'cubecobra.com/cube/list/abc_1?view=x', 'http://www.cubecobra.com/cube/abc_1', 'abc_1'):
            self.assertEqual(cubes.cube_id(link), 'abc_1', link)
        for link in ('https://evil.com/cube/list/abc', 'https://cubecobra.com.evil.com/cube/list/abc', 'https://cubecobra.com@evil.com/cube/list/a1', '../x', 'a/b', '', None):
            self.assertEqual(cubes.cube_id(link), '', link)

    def test_so_fala_com_o_cubecobra_e_sem_desvio(self):
        with mock.patch.object(cubes.requests, 'get', return_value=Answer(body=b'Um\r\nDois\n')) as get:
            found = cubes.fetch('https://cubecobra.com/cube/list/abc')
        self.assertEqual((found['text'], get.call_args.args[0]), ('Um\nDois', 'https://cubecobra.com/cube/api/cubelist/abc'))
        self.assertIs(get.call_args.kwargs['allow_redirects'], False)
        self.assertTrue(get.call_args.kwargs['timeout'])

    def test_respostas_ruins(self):
        bad = [Answer(404), Answer(302), Answer(kind='text/html'), Answer(body=b'x' * (cubes.MAX_BYTES + 1)), Answer(body=b'')]
        for answer in bad:
            cubes._last[0] = -100
            with mock.patch.object(cubes.requests, 'get', return_value=answer), self.assertRaises(cubes.CubeError):
                cubes.fetch('abc')
        cubes._last[0] = -100
        with mock.patch.object(cubes.requests, 'get', side_effect=requests.ConnectionError), self.assertRaises(cubes.CubeError):
            cubes.fetch('abc')

    def test_um_pedido_por_vez(self):
        with mock.patch.object(cubes.requests, 'get', return_value=Answer(body=b'Um')) as get:
            cubes.fetch('abc')
            with self.assertRaises(cubes.CubeError):
                cubes.fetch('abc')
        self.assertEqual(get.call_count, 1)


class DraftTests(CubeBase):
    def opened(self, event):
        return [pk for pack in DraftPack.objects.filter(event=event) for _, pk in pack.cards] + list(
            DraftPick.objects.filter(seat__event=event).values_list('card_id', flat=True))

    def test_so_sai_carta_do_cubo_e_uma_de_cada(self):
        cube = self.cube(90)
        event = self.event(cube)
        self.assertNotIn('ids', event.config)
        service.start(event, self.owner, random.Random(1))
        self.assertEqual(sorted(self.opened(event)), sorted(cube.cards))

    def test_mudar_ou_apagar_o_cubo_nao_mexe_no_draft(self):
        cube = self.cube(90)
        before = list(cube.cards)
        event = self.event(cube)
        cubes.save(self.owner, 'Mudou', '\n'.join(self.names[100:200]), str(cube.pk))
        cubes.remove(self.owner, str(cube.pk))
        service.configure(event, self.owner, {'seats': 2, 'bot_level': 'medio'})
        service.start(event, self.owner, random.Random(1))
        self.assertEqual(sorted(self.opened(event)), sorted(before))
        self.assertIn('Meu cubo', service.event_face(event)['label'])

    def test_de_novo_usa_a_mesma_lista_mesmo_sem_o_cubo(self):
        cube = self.cube(90)
        event = self.event(cube)
        cube.delete()
        DraftEvent.objects.filter(pk=event.pk).update(status=DraftEvent.FINISHED)
        event.refresh_from_db()
        again = service.again(event, self.owner)
        self.assertEqual(DraftCubeCopy.objects.get(event_id=again['id']).cards, event.cube_copy.cards)

    def test_selado_pilhas_e_commander(self):
        cube = self.cube(200)
        for mode, packs, config in (('sealed', 6, {}), ('sealed', 6, {'same': True}), ('piles', 3, {}), ('draft', 3, {'double': True})):
            event = self.event(cube, mode=mode, packs=packs, config={'cube': str(cube.pk), **config})
            event = service.start(event, self.owner, random.Random(3))
            self.assertIn(event.status, (event.DRAFTING, event.BUILDING))
            if mode == 'sealed':
                self.assertLessEqual(set(self.opened(event)), set(cube.cards))

    def test_selado_espelho_precisa_de_menos_cartas(self):
        cube = self.cube(90)
        event = self.event(cube, mode='sealed', packs=6, seats=4, config={'cube': str(cube.pk), 'same': True})
        service.start(event, self.owner, random.Random(3))
        self.assertEqual({tuple(sorted(seat.picks.values_list('card_id', flat=True))) for seat in event.places.all()}, {tuple(sorted(cube.cards))})

    def test_carta_sem_ficha_de_draft(self):
        cube = self.cube(90)
        DraftCard.objects.all().delete()
        rows = cubes.rows(cube.cards)
        self.assertEqual(len(rows), 90)
        self.assertTrue(all(row.role and row.score for row in rows))

    def test_pacote_dourado(self):
        rares = list(Card.objects.filter(set_code='tst', rarity__in=('rare', 'mythic'), digital=False, is_variant=False, cmc__lt=7).values_list('name', flat=True))
        cube = cubes.save(self.owner, 'Raras', '\n'.join(sorted(set(rares + self.names[:110]))))
        gold = boosters.golden_pack(self.event(cube), 1, random.Random(4))
        self.assertEqual(len(gold), 15)
        self.assertLessEqual({card.pk for card in gold}, set(cube.cards))

    def test_poucas_cartas_ou_cubo_que_sumiu(self):
        cube = self.cube(100)
        with self.assertRaisesMessage(service.DraftError, 'dá para 2 lugares'):
            self.event(cube, seats=4)
        with self.assertRaisesMessage(service.DraftError, 'não existe mais'):
            service.create_event(self.owner, kind='cube', config={'cube': 'nada'}, seats=2)

    def test_mesa_inteira_ate_o_deck(self):
        """Bots escolhem e montam com um cubo sem nenhuma ficha de draft."""
        cube = self.cube(200)
        DraftCard.objects.all().delete()
        event = self.event(cube, seats=4)
        service.start(event, self.owner, random.Random(5))
        seat = event.places.get(player=self.owner)
        for _ in range(200):
            event.refresh_from_db()
            if event.status != event.DRAFTING:
                break
            seat.refresh_from_db()
            pack = service.table_of(event).front(seat.position)
            service.pick(seat, pack.cards[0][0])
        self.assertEqual(event.status, event.BUILDING)
        self.assertEqual({row.picks.count() for row in event.places.all()}, {45})
        self.assertTrue(all(row.deck_id for row in event.places.all() if row.player.is_bot))


class PageTests(CubeBase):
    def setUp(self):
        super().setUp()
        self.enter(self.owner)

    def enter(self, player):
        session = self.client.session
        session[ACCESS_SESSION_KEY] = True
        session['player_id'] = str(player.pk)
        session.save()

    def send(self, url, data, status=200):
        answer = self.client.post('/draft/cubos/' + url, json.dumps(data), content_type='application/json')
        self.assertEqual(answer.status_code, status, answer.content[:300])
        return answer.json()

    def test_menu_abre_direto_no_cubo(self):
        page = self.client.get('/draft/?tipo=cube')
        self.assertContains(page, 'data-start="cards"')
        self.assertContains(page, 'href="/draft/?tipo=cube"')
        self.assertContains(page, 'value="cube" checked')
        self.assertNotContains(self.client.get('/draft/'), 'data-start')

    def test_caminho_inteiro(self):
        text = '\n'.join(self.names[:95])
        self.assertEqual(self.send('conferir/', {'text': text + '\nNada'})['total'], 95)
        cube = self.send('salvar/', {'name': 'Da turma', 'text': text})['cube']
        self.assertTrue(cube['mine'])
        shown = self.client.get(f"/draft/cubos/{cube['key']}/").json()
        self.assertEqual((shown['total'], shown['text'], len(shown['cards'])), (95, text, 95))
        made = self.client.post('/draft/criar/', json.dumps({'kind': 'cube', 'seats': 2, 'config': {'cube': cube['key']}}), content_type='application/json')
        self.assertEqual(made.status_code, 200, made.content[:200])
        self.enter(self.other)
        self.assertNotIn('text', self.client.get(f"/draft/cubos/{cube['key']}/").json())
        self.assertIn('Só quem criou', self.send(f"{cube['key']}/apagar/", {}, 400)['error'])
        self.assertIn(cube['key'], [row['key'] for row in boosters.options(self.other)['cubes']])

    def test_pedidos_ruins(self):
        self.assertEqual(self.client.get('/draft/cubos/nada/').status_code, 400)
        self.assertEqual(self.client.get('/draft/cubos/salvar/').status_code, 405)
        self.send('salvar/', {'name': 'x', 'text': 'y'}, 400)
        self.send('buscar/', {'link': 'https://evil.com/cube/list/abc'}, 400)
        self.assertEqual(self.client.post('/draft/cubos/salvar/', '[]', content_type='application/json').status_code, 400)
