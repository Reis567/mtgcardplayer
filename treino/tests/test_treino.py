import json

from django.test import TransactionTestCase

from accounts.models import PlayerProfile
from cards.models import Card
from decks.models import Deck, DeckCard
from engine.bot.turn import step
from game.models import Game, GameObject
from realtime import consumers
from realtime.consumers import GameConsumer
from treino import build, tables
from treino.models import Situation, Training

_n = [0]


def card(name, type_line='Creature — Bear', **more):
    _n[0] += 1
    return Card.objects.create(name=name, scryfall_id='00000000-0000-4000-8000-%012d' % _n[0], oracle_id='00000000-0000-4000-9000-%012d' % _n[0],
                               type_line=type_line, cmc=more.pop('cmc', 2), **more)


class Base(TransactionTestCase):
    def setUp(self):
        from engine.bot import cards, seats
        for kept in (cards._cache, seats._bot_gp, consumers._card_cache):      # ids se repetem entre os testes
            kept.clear()
        self.me = PlayerProfile.objects.create(nickname='Ana', slug='ana')
        self.other = PlayerProfile.objects.create(nickname='Bia', slug='bia')
        self.head = card('Chefe', 'Legendary Creature — Bear', power='3', toughness='3')
        self.bear = card('Urso', power='2', toughness='2', mana_cost='{1}{G}')
        self.land = card('Forest', 'Basic Land — Forest', cmc=0)
        self.far = card('Carta de Fora', 'Artifact')
        self.deck = Deck.objects.create(owner=self.me, name='Ursos', commander=self.head, is_valid=False)
        DeckCard.objects.create(deck=self.deck, card=self.bear, quantity=20)
        DeckCard.objects.create(deck=self.deck, card=self.land, quantity=20)

    def setup_of(self, **more):
        return {'deck': str(self.deck.id), 'foe': 'dummy', 'custom': True, **more}

    def names(self, game, seat, zone):
        return sorted(GameObject.objects.filter(game=game, owner__seat_position=seat, zone=zone).values_list('card__name', flat=True))

    def act(self, game, action, data=None):
        made = GameConsumer()
        made.game_id, made.player_id, made.seat = str(game.id), str(self.me.id), 0
        return GameConsumer.__dict__['execute_game_action'].func(made, action, data or {}, None)


class TrainingTests(Base):
    def test_do_comeco_contra_o_boneco(self):
        game = build.create(self.me, self.setup_of(custom=False))
        self.assertEqual((game.kind, game.status, game.active_player_seat), ('solo', 'active', 0))
        self.assertEqual(len(self.names(game, 0, 'hand')), 7)
        self.assertEqual(self.names(game, 0, 'command'), ['Chefe'])
        self.assertEqual(GameObject.objects.filter(game=game).count(), 41)   # o boneco nao tem carta nenhuma

    def test_situacao_tira_do_deck_e_aceita_carta_de_fora(self):
        game = build.create(self.me, self.setup_of(lands=4, me={
            'life': 11, 'hand': [self.bear.id, self.far.id], 'field': [self.head.id, self.bear.id], 'grave': [self.bear.id], 'top': [self.bear.id]},
            them={'life': 5, 'field': [self.bear.id]}))
        self.assertEqual(self.names(game, 0, 'battlefield'), ['Chefe', 'Forest', 'Forest', 'Forest', 'Forest', 'Urso'])
        self.assertEqual(self.names(game, 0, 'command'), [])
        self.assertEqual(len(self.names(game, 0, 'hand')), 7)
        self.assertIn('Carta de Fora', self.names(game, 0, 'hand'))
        mine = GameObject.objects.filter(game=game, owner__seat_position=0)
        self.assertEqual(mine.filter(card=self.bear).count() + mine.filter(card=self.land).count(), 40)
        self.assertEqual(mine.filter(zone='library').order_by('zone_position').first().card, self.bear)
        self.assertEqual(self.names(game, 1, 'battlefield'), ['Urso'])
        self.assertEqual(sorted(game.players.values_list('life', flat=True)), [5, 11])
        self.assertTrue(game.table_state['bot']['started'])
        self.assertEqual(len(game.table_state['steady']['ids']), 6)   # nada chega com enjoo

    def test_boneco_so_passa_a_vez(self):
        game = build.create(self.me, self.setup_of(them={'field': [self.bear.id]}))
        self.assertTrue(self.act(game, 'next_turn')['success'])
        self.assertEqual(step(game.id), 'acted')
        game.refresh_from_db()
        self.assertEqual((game.turn_number, game.active_player_seat), (3, 0))
        self.assertEqual(step(game.id), 'idle')

    def test_boneco_nao_bloqueia(self):
        game = build.create(self.me, self.setup_of(me={'field': [self.bear.id]}, them={'field': [self.bear.id]}))
        bear = GameObject.objects.get(game=game, owner__seat_position=0, zone='battlefield')
        made = self.act(game, 'bot_attack', {'target_seat': 1, 'attackers': [str(bear.id)]})
        self.assertTrue(made.get('success'), made)
        self.assertEqual(game.players.get(seat_position=1).life, 38)

    def test_voltar_a_um_turno_abre_uma_copia(self):
        game = build.create(self.me, self.setup_of(me={'field': [self.bear.id]}))
        self.act(game, 'next_turn'), step(game.id)
        hand = self.names(game, 0, 'hand')
        self.act(game, 'draw_card')
        self.act(game, 'next_turn'), step(game.id)
        self.assertEqual(list(game.treino_marks.values_list('turn', flat=True)), [1, 3, 5])
        again = tables.back_to(game.treino, game.treino_marks.get(turn=3))
        self.assertNotEqual(again.id, game.id)
        self.assertEqual((again.turn_number, again.active_player_seat, again.status), (3, 0, 'active'))
        self.assertEqual(self.names(again, 0, 'hand'), hand)
        game.refresh_from_db()
        self.assertEqual(game.status, 'finished')
        self.assertIsNone(game.winner)
        old, new = [set(map(str, GameObject.objects.filter(game=item).values_list('id', flat=True))) for item in (game, again)]
        self.assertFalse(old & new)
        self.assertTrue(set(again.table_state['steady']['ids']) <= new)
        self.assertEqual(list(again.treino_marks.values_list('turn', flat=True)), [1, 3])
        first = tables.back_to(again.treino, again.treino_marks.get(turn=1))   # e de novo, a partir da copia
        self.assertEqual(first.turn_number, 1)
        self.assertTrue(self.act(first, 'next_turn')['success'])

    def test_contra_bot_de_verdade(self):
        rival = Deck.objects.create(owner=self.other, name='Outro', commander=self.head, is_valid=True)
        DeckCard.objects.create(deck=rival, card=self.bear, quantity=50)
        DeckCard.objects.create(deck=rival, card=self.land, quantity=49)
        game = build.create(self.me, self.setup_of(foe='bot', level='medio', foe_deck=str(rival.id), first='foe', me={'hand': [self.bear.id]}))
        self.assertEqual(game.active_player_seat, 1)
        self.assertEqual(len(self.names(game, 1, 'hand')) + len(self.names(game, 1, 'library')), 99)
        self.assertEqual(step(game.id), 'acted')

    def test_montagem_estranha_nao_quebra(self):
        made = build.clean({'deck': 5, 'lands': 'x', 'me': {'hand': ['a', True, -3, 10 ** 12, self.bear.id], 'life': 'oi'}, 'them': [], 'level': 'zzz'})
        self.assertEqual(made['me'], {'life': 40, 'hand': [self.bear.id], 'field': [], 'grave': [], 'exile': [], 'top': [], 'mix': []})
        self.assertEqual((made['lands'], made['level'], made['foe']), (0, 'bom', 'dummy'))
        with self.assertRaises(tables.TrainingError):
            build.create(self.me, {'deck': 'nada'})


class PagesTests(Base):
    def setUp(self):
        super().setUp()
        session = self.client.session
        session.update({'table_access': True, 'player_id': str(self.me.id), 'profile_id': str(self.me.id)})
        session.save()

    def send(self, url, data):
        return self.client.post(url, json.dumps(data), content_type='application/json')

    def test_pagina_guardar_e_jogar(self):
        page = self.client.get('/treino/?deck=%s' % self.deck.id)
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, 'Ursos (incompleto)')
        self.assertEqual(self.client.get('/treino/api/deck/?deck=%s' % self.deck.id).json()['cards'][0]['name'], 'Chefe')
        saved = self.send('/treino/situacoes/', {'name': 'Teste', 'setup': self.setup_of(me={'hand': [self.bear.id]})}).json()
        url = self.send('/treino/situacoes/%s/jogar/' % saved['id'], {}).json()['url']
        self.assertContains(self.client.get(url), 'treino-mesa.js')
        game = Game.objects.get(id=url.split('/')[2])
        self.assertEqual(game.table_title, 'Mesa de treino')
        table = '/treino/mesa/%s/' % game.id
        self.assertEqual(self.client.get(table).json(), {'turns': [1]})
        self.assertEqual(self.send(table, {'do': 'keep', 'name': 'Agora'}).json(), {'ok': True})
        kept = Situation.objects.get(name='Agora')
        copy = self.send('/treino/situacoes/%s/jogar/' % kept.id, {}).json()['url'].split('/')[2]
        self.assertEqual(Game.objects.get(id=copy).status, 'active')
        again = self.send(table, {'do': 'again'}).json()['url'].split('/')[2]
        self.assertTrue(Training.objects.filter(game_id=again).exists())
        game.refresh_from_db()
        self.assertEqual(game.status, 'finished')
        self.assertContains(self.client.get('/game/%s/resumo/' % game.id), 'Mudar a montagem')
        self.assertContains(self.client.get('/treino/?mesa=%s' % game.id), 'Agora')

    def test_so_o_dono(self):
        game = build.create(self.other, self.setup_of())
        self.assertEqual(self.client.get('/treino/mesa/%s/' % game.id).status_code, 404)
        self.assertEqual(self.send('/treino/mesa/%s/' % game.id, {'do': 'again'}).status_code, 404)
        kept = Situation.objects.create(owner=self.other, name='Dela', setup={})
        self.assertEqual(self.send('/treino/situacoes/%s/apagar/' % kept.id, {}).status_code, 404)
