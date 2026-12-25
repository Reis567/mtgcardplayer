"""Oito lugares (duas pessoas, seis bots), tres pacotes, pelo WebSocket de verdade, com quedas e reinicio no meio."""
import asyncio
import json
import random
from collections import Counter

from asgiref.sync import async_to_sync
from channels.auth import AuthMiddlewareStack
from channels.db import database_sync_to_async
from channels.routing import URLRouter
from channels.sessions import SessionMiddlewareStack
from channels.testing import WebsocketCommunicator
from django.contrib.sessions.backends.db import SessionStore
from django.test import TransactionTestCase
from django.urls import reverse

from draft import clock, live, ratings, service
from draft.models import DraftPick
from draft.routing import websocket_urlpatterns

from .base import everything, make_catalog, player, table

application = SessionMiddlewareStack(AuthMiddlewareStack(URLRouter(websocket_urlpatterns)))


def cookie(person, access=True):
    session = SessionStore()
    if access:
        session['table_access'] = True
    if person:
        session['player_id'] = str(person.pk)
    session.create()
    return session.session_key


class Screen:
    """Uma aba aberta na mesa."""

    def __init__(self, event, key):
        self.comm = WebsocketCommunicator(application, f'/ws/draft/{event.pk}/',
                                          headers=[(b'host', b'testserver'), (b'cookie', b'sessionid=' + key.encode())])
        self.state = None

    async def open(self):
        connected, _ = await self.comm.connect(timeout=5)
        assert connected
        return self

    async def send(self, **data):
        await self.comm.send_to(text_data=json.dumps(data))

    async def read(self, kind, where=None, limit=80):
        for _ in range(limit):
            message = json.loads(await self.comm.receive_from(timeout=8))
            if message['type'] == 'state':
                if self.state and message['state']['version'] < self.state['version']:
                    raise AssertionError('estado andou para tras')
                self.state = message['state']
            if message['type'] == kind and (where is None or where(message)):
                return message
        raise AssertionError(f'{kind} nao chegou')

    async def fresh(self, where):
        """Espera um estado que cumpra `where` (o ultimo recebido ja serve)."""
        if not self.state or not where(self.state):
            await self.read('state', lambda message: where(message['state']))
        return self.state

    async def pump(self):
        """Le o que ja chegou, sem esperar."""
        while not await self.comm.receive_nothing(timeout=0.03, interval=0.01):
            message = json.loads(await self.comm.receive_from())
            if message['type'] == 'state':
                self.state = message['state']

    async def drop(self):
        await self.comm.disconnect()


def forget_everything():
    """Reinicio do servidor: tudo o que vive na memoria some."""
    live._rooms.clear()
    live._gone.clear()
    ratings.forget()
    for task in clock._tasks.values():
        task.cancel()
    clock._tasks.clear()


class SocketTests(TransactionTestCase):
    def setUp(self):
        make_catalog()
        self.addCleanup(forget_everything)

    def test_ponta_a_ponta_com_quedas_e_reinicio(self):
        event, people = table()
        keys = [cookie(person) for person in people]
        before = everything(event)
        self.assertEqual(sum(before.values()), 8 * 3 * 14)
        async_to_sync(self.play)(event, people, keys, before)
        event.refresh_from_db()
        self.assertEqual(event.status, 'playing')
        self.assertEqual(everything(event), before)
        for seat in event.places.all():
            self.assertEqual(seat.picks.count(), 42)
            tokens = set(seat.picks.values_list('token', flat=True))
            self.assertTrue(set(seat.build['main']) <= tokens)
            self.assertGreaterEqual(len(seat.build['main']) + sum(seat.build['basics'].values()), 40)

    async def play(self, event, people, keys, before):
        rng = random.Random(11)
        screens = [await Screen(event, key).open() for key in keys]
        turns = idle = 0
        while True:
            for screen in screens:
                await screen.fresh(lambda state: True)
                await screen.pump()
            if all(screen.state['event']['status'] != 'drafting' for screen in screens):
                break
            busy = [index for index, screen in enumerate(screens) if screen.state['pack']]
            if not busy:
                idle += 1
                self.assertLess(idle, 200, 'a mesa travou')
                continue
            index = rng.choice(busy)
            screen = screens[index]
            pack = screen.state['pack']
            done = len(screen.state['pool'])
            card = rng.choice(pack['cards'])
            action = {'type': 'pick', 'token': card['token'], 'pack': pack['number'], 'pick': pack['pick']}
            turns += 1
            if turns % 7 == 0:             # caiu logo depois de clicar, sem saber se valeu: reabre e reenvia
                await screen.send(**action)
                await screen.drop()
                screen = screens[index] = await Screen(event, keys[index]).open()
                await screen.send(**action)
            elif turns % 5 == 0:           # clique duplo, e o segundo em outra carta
                await screen.send(**action)
                await screen.send(**action)
                other = next((item for item in pack['cards'] if item['token'] != card['token']), card)
                await screen.send(**{**action, 'token': other['token']})
            else:
                await screen.send(**action)
            if turns in (20, 45):          # o servidor reinicia com todo mundo na mesa
                for old in screens:
                    await old.drop()
                forget_everything()
                screens = [await Screen(event, key).open() for key in keys]
                self.assertEqual(await database_sync_to_async(everything)(event), before)
                screen = screens[index]
            await screen.fresh(lambda state: len(state['pool']) > done or state['event']['status'] != 'drafting')
            self.assertEqual(screen.state['pool'][done]['name'], card['name'])
        for screen in screens:
            await screen.send(type='auto_build')
            await screen.fresh(lambda state: state['build'] and state['build']['saved'])
            await screen.send(type='ready', ready=True)
        for screen in screens:
            await screen.fresh(lambda state: state['event']['status'] == 'playing')
            await screen.drop()

    def test_duas_abas_da_mesma_pessoa(self):
        event, people = table()
        key = cookie(people[0])

        async def run():
            one, two = await Screen(event, key).open(), await Screen(event, key).open()
            for screen in (one, two):
                await screen.fresh(lambda state: state['pack'])
            first, second = one.state['pack']['cards'][0], two.state['pack']['cards'][1]
            await asyncio.gather(one.send(type='pick', token=first['token'], pack=1, pick=1), two.send(type='pick', token=second['token'], pack=1, pick=1))
            for screen in (one, two):
                await screen.fresh(lambda state: state['pool'])
            self.assertEqual([item['token'] for item in one.state['pool']], [item['token'] for item in two.state['pool']])
            self.assertIn(one.state['pool'][0]['name'], (first['name'], second['name']))
            await one.drop()
            await two.drop()
        async_to_sync(run)()
        self.assertEqual(DraftPick.objects.filter(seat__player=people[0]).count(), 1)

    def test_relogio_ao_vivo_escolhe_sozinho(self):
        event, people = table()
        for seat in event.places.filter(player__in=people):
            seat.pick_deadline -= service.timedelta(seconds=59)
            seat.save()
        key = cookie(people[0])

        async def run():
            screen = await Screen(event, key).open()
            await screen.fresh(lambda state: state['pool'])
            self.assertTrue(screen.state['pool'][0]['auto'])
            self.assertEqual(screen.state['me']['notice']['kind'], 'auto_pick')
            await screen.drop()
        async_to_sync(run)()

    def test_porta_e_mensagens_ruins(self):
        event, people = table()
        outsider = player('Curiosa')
        keys = {'none': cookie(None, access=False), 'code': cookie(None), 'out': cookie(outsider), 'ana': cookie(people[0])}

        async def run():
            for name in ('none', 'code'):
                screen = await Screen(event, keys[name]).open()
                self.assertEqual((await screen.read('error'))['code'], 'login')
                await screen.drop()
            screen = await Screen(event, keys['out']).open()
            await screen.read('state')
            self.assertEqual((screen.state['me'], screen.state['pack'], screen.state['pool']), (None, None, []))
            for kind in ('pick', 'select', 'build', 'auto_build', 'ready', 'start', 'cancel', 'fill_bots', 'join'):
                await screen.send(type=kind)
                await screen.read('error')
            await screen.drop()
            screen = await Screen(event, keys['ana']).open()
            await screen.read('state')
            for raw in ('{', '[]', '7', '{"type": ["pick"]}', '{"type": "nada"}', 'x' * 30000):
                await screen.comm.send_to(text_data=raw)
                await screen.read('error')
            await screen.send(type='build', main={'a': 1}, basics=None)
            await screen.read('error')
            await screen.send(type='ping')
            await screen.read('pong')
            await screen.drop()
        async_to_sync(run)()
        self.assertEqual(Counter(DraftPick.objects.filter(seat__player__in=people).values_list('auto', flat=True)), Counter())

    def test_http_faz_o_mesmo(self):
        event, people = table()
        self.client.cookies['sessionid'] = cookie(people[0])
        state = self.client.get(reverse('draft_api_state', args=[event.pk])).json()
        body = {'type': 'pick', 'token': state['pack']['cards'][0]['token'], 'pack': 1, 'pick': 1}
        url = reverse('draft_api_action', args=[event.pk])
        for _ in range(2):
            answer = self.client.post(url, json.dumps(body), content_type='application/json')
            self.assertEqual((answer.status_code, answer.json()['ok'], len(answer.json()['state']['pool'])), (200, True, 1))
        body['token'] = 'x'
        self.assertEqual(self.client.post(url, json.dumps(body), content_type='application/json').status_code, 409)
        self.assertEqual(self.client.post(url, 'x', content_type='application/json').status_code, 400)
        self.assertEqual(self.client.get(url).status_code, 405)
        self.assertTrue(self.client.get(reverse('draft_api_options')).json()['sets'])
        self.client.cookies.clear()
        self.assertEqual(self.client.get(reverse('draft_api_state', args=[event.pk])).status_code, 401)
