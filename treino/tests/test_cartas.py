import base64
import io
import json

from PIL import Image

from cards.models import INVENTED, Card
from game.models import GameObject
from realtime import consumers
from treino import build, cartas
from treino.models import Invention

from .test_treino import Base


def image(size=(40, 56), kind='JPEG'):
    out = io.BytesIO()
    Image.new('RGB', size, (200, 60, 40)).save(out, kind)
    return 'data:image/%s;base64,%s' % (kind.lower(), base64.b64encode(out.getvalue()).decode())


class CardsTests(Base):
    def setUp(self):
        super().setUp()
        self.login(self.me)

    def login(self, player):
        session = self.client.session
        session.update({'table_access': True, 'player_id': str(player.pk), 'pin_ok': str(player.pk)})
        session.save()

    def send(self, url='/treino/cartas/nova/', **more):
        data = {'name': 'Urso Maior', 'cost': '2gg', 'types': ['Creature'], 'legendary': True, 'subtypes': 'Bear', 'power': '5', 'toughness': '5',
                'text': 'Atropelar\n\n{T}: Add {R}.', 'face': image(), 'art': image(), 'credit': 'Forest', **more}
        return self.client.post(url, json.dumps(data), content_type='application/json')

    def make(self, **more):
        answer = self.send(**more)
        self.assertEqual(answer.status_code, 200, answer.content)
        return Invention.objects.get(pk=answer.json()['id'])

    def test_custos(self):
        for given, wanted in (('2gg', '{2}{G}{G}'), ('{x}{w/u}{2/b} r', '{X}{W/U}{2/B}{R}'), ('10', '{10}'), ('', ''), ('2z', None), ('{T}', None), ('{', None)):
            self.assertEqual(cartas.cost_of(given), wanted, given)
        self.assertEqual(cartas.value_of('{X}{2}{W/U}{2/B}'), 5)

    def test_criar(self):
        card = self.make().card
        self.assertEqual((card.type_line, card.mana_cost, card.cmc, card.colors, card.color_identity, card.power),
                         ('Legendary Creature — Bear', '{2}{G}{G}', 4, 'G', 'R,G', '5'))
        self.assertEqual(card.oracle_text, 'Atropelar\n{T}: Add {R}.')
        face = self.client.get(card.image_normal)
        self.assertEqual((face['Content-Type'], Image.open(io.BytesIO(face.content)).size), ('image/jpeg', cartas.FACE))
        self.assertEqual(self.client.get(card.image_normal.replace('/img/', '/arte/')).status_code, 200)
        self.assertContains(self.client.get('/treino/cartas/'), 'Urso Maior')
        self.assertEqual([row['by'] for row in self.client.get('/treino/cartas/lista/').json()['cards']], ['Ana'])

    def test_recusa_com_frase(self):
        for wrong in ({'name': ' '}, {'types': []}, {'types': 'Creature'}, {'types': ['Instant', 'Creature']}, {'cost': 'abc'}, {'power': 'muito'}, {'face': ''},
                      {'face': 'data:image/png;base64,AAAA'}, {'art': 'data:text/html;base64,PGI+'}):
            answer = self.send(**wrong)
            self.assertEqual(answer.status_code, 400, wrong)
            self.assertTrue(answer.json()['error'])
        self.assertEqual(self.client.post('/treino/cartas/nova/', '[1]', content_type='application/json').status_code, 400)
        self.assertFalse(Card.every.filter(set_code=INVENTED).exists())

    def test_so_a_mesa_de_treino_enxerga(self):
        card = self.make(name='Zurso Invisivel').card
        self.assertFalse(Card.objects.filter(pk=card.pk).exists())
        self.assertEqual(self.client.get('/cards/api/autocomplete/?q=Zurso').json()['results'], [])
        self.assertEqual(self.client.get('/cards/%d/' % card.pk).status_code, 404)
        Card.objects.update(is_primary=True)
        for asked in ('?rarity=special', '?set=xinv', '?q=Zurso'):
            self.assertNotContains(self.client.get('/cards/' + asked), 'Zurso Invisivel')

    def test_na_mesa(self):
        card = self.make(name='Urso').card              # mesmo nome da carta do deck: nao pode virar a do deck
        page = self.client.get('/treino/?carta=%d' % card.pk)
        self.assertEqual((page.context['data']['setup']['me']['hand'], page.context['data']['setup']['lands']), ([card.pk], 4))
        game = build.create(self.me, self.setup_of(lands=4, me={'hand': [card.pk], 'mix': [card.pk, card.pk]}))
        mine = GameObject.objects.filter(game=game, card=card)
        self.assertEqual(mine.count(), 3)
        self.assertTrue(mine.filter(zone='hand').exists())
        self.assertEqual(GameObject.objects.filter(game=game, card=self.bear).count(), 20)
        row = mine.filter(zone='hand').first()
        self.act(game, 'move_card', {'object_id': str(row.id), 'to_zone': 'battlefield'})
        self.assertEqual(consumers.cached_cards([card.pk])[card.pk].name, 'Urso')

    def test_editar(self):
        made = self.make()
        first, url = made.card, '/treino/cartas/%s/' % made.pk
        self.assertEqual(self.client.get(url).context['data']['card']['subtypes'], 'Bear')
        consumers.cached_cards([first.pk])
        self.assertEqual(self.send(url, name='Urso Novo').json()['card'], first.pk)            # ninguem usa: muda no lugar
        self.assertEqual(consumers.cached_cards([first.pk])[first.pk].name, 'Urso Novo')
        build.create(self.me, self.setup_of(me={'hand': [first.pk]}))
        second = self.send(url, name='Urso Final').json()['card']
        self.assertNotEqual(second, first.pk)                                                  # a mesa aberta fica com a de antes
        self.assertEqual(Card.every.get(pk=first.pk).name, 'Urso Novo')
        self.assertEqual(Invention.objects.get().card.name, 'Urso Final')

    def test_dos_outros(self):
        made = self.make()
        self.login(self.other)
        url = '/treino/cartas/%s/' % made.pk
        self.assertEqual([self.client.get(url).status_code, self.send(url).status_code, self.client.post(url + 'apagar/').status_code], [404] * 3)
        self.assertEqual(self.client.get('/treino/cartas/nova/?de=%s' % made.pk).context['data']['card']['name'], 'Urso Maior')
        self.login(self.me)
        self.assertEqual(self.client.post(url + 'apagar/').status_code, 200)
        self.assertNotContains(self.client.get('/treino/cartas/'), 'Urso Maior')
        self.assertEqual(self.client.get(url).status_code, 404)

    def test_partir_de_uma_carta(self):
        Card.objects.filter(pk=self.bear.pk).update(image_normal='https://cards.scryfall.io/normal/front/0/0/a.jpg?1')
        made = self.client.get('/treino/cartas/base/?card=%d' % self.bear.pk).json()
        self.assertEqual((made['card']['cost'], made['card']['types'], made['card']['subtypes'], made['art']),
                         ('{1}{G}', ['Creature'], 'Bear', 'https://cards.scryfall.io/art_crop/front/0/0/a.jpg?1'))
        self.assertEqual(self.client.get('/treino/cartas/base/?card=x').status_code, 404)
