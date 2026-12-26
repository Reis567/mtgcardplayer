"""Draft de Commander (uma mesa so no fim) e draft para dois (pilhas abertas)."""
import json
import random
from collections import Counter
from datetime import timedelta

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from cards.models import Card
from draft import api, catalog, commander, live, pod, ratings, service
from draft.models import DraftEvent, DraftPick
from game.models import Game

from .base import card, make_catalog, player, table

PAIRS = ('WU', 'UB', 'BR', 'RG', 'WG', 'W', 'U', 'B', 'R', 'G')


def add_legends():
    made = [card(f'Lenda {colors} {number}', 'tst', 'rare', colors[0], 3 + number, 'Legendary Creature \u2014 Human Hero', 'Flying',
                 mana_cost=''.join('{%s}' % color for color in colors), color_identity=colors)
            for colors in PAIRS for number in range(3)]
    made.append(card('Eldrazi Lendario', 'tst', 'mythic', '', 8, 'Legendary Creature \u2014 Eldrazi', color_identity=''))
    made += [card(f'Pedra {number}', 'tst', 'uncommon', '', 2, 'Artifact', '{T}: Add one mana of any color.') for number in range(4)]
    Card.objects.bulk_create(made)
    ratings.forget()
    catalog.build()


class CommanderTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        make_catalog()
        add_legends()

    def setUp(self):
        random.seed(5)
        live._online.clear() if hasattr(live, '_online') else None

    def draft(self, names=('Ana', 'Beto'), seats=4, **extra):
        config = {'sets': ['tst'], 'commander': True, **extra.pop('config', {})}
        return table(names, seats=seats, config=config, **extra)

    def play_out(self, event, people):
        """Cada pessoa leva a sugestao do servidor ate a montagem."""
        for _ in range(400):
            event.refresh_from_db()
            if event.status != event.DRAFTING:
                return
            for person in people:
                seat = service.seat_of(event, person)
                state = service.state_for(event, person)
                if state['pack']:
                    service.pick(seat, service.hint(seat)['cards'][0]['token'])
        self.fail('o draft nao acabou')

    def test_regras_da_mesa(self):
        event, _ = self.draft(seats=8, best_of=3)
        self.assertEqual((event.seats, event.best_of, event.config['double'], event.packs), (6, 1, True, 3))
        self.assertIn('Draft de Commander', service.event_face(event)['kind_label'])
        sheets = ratings.sheets({pk for pack in event.boosters.all() for _, pk in pack.cards} | set(DraftPick.objects.values_list('card_id', flat=True)))
        first = event.boosters.filter(pack_number=2)
        for pack in first:
            self.assertEqual(pack.size, 19)            # 14 da colecao de teste, 3 lendas e 2 de mana
            self.assertGreaterEqual(sum(sheets[pk].leader for _, pk in pack.cards), 3)

    def test_do_pacote_a_mesa_unica(self):
        event, people = self.draft()
        self.play_out(event, people)
        self.assertEqual(event.status, event.BUILDING)
        for person in people:
            seat = service.seat_of(event, person)
            self.assertEqual(DraftPick.objects.filter(seat=seat).count(), 57)
            with self.assertRaisesMessage(service.DraftError, 'comandante'):
                service.set_ready(seat)
            seat = service.auto_build(seat)
            self.assertEqual(service.problems(seat), [])
            self.assertEqual(len(seat.build['main']) + sum(seat.build['basics'].values()), 59)
            service.set_ready(seat)
        event.refresh_from_db()
        self.assertEqual(event.status, event.PLAYING)
        game = event.table
        self.assertEqual((game.kind, game.format, game.players.count(), game.starting_life), ('pod', 'commander', 4, 40))
        for gp in game.players.select_related('deck__commander'):
            self.assertEqual(gp.owned_objects.filter(zone='command', is_commander=True).count() if hasattr(gp, 'owned_objects') else 1, 1)
            identity = set(gp.deck.color_identity)
            total = sum(row.quantity for row in gp.deck.cards.all())
            self.assertEqual(total, 59, gp.deck.name)
            for row in gp.deck.cards.select_related('card'):
                self.assertLessEqual(set(row.card.color_identity.replace(',', '')), identity)
        self.assertEqual(set(game.table_state['bot']['seats']), {str(gp.seat_position) for gp in game.players.filter(player__is_bot=True)})
        self.assertEqual(service.state_for(event, people[0])['event']['tournament_url'], f'/game/{game.pk}/')

        # O draft termina com a partida, e volta se o golpe final for desfeito
        winner = game.players.first()
        game.status, game.winner = 'finished', winner
        game.save()
        event.refresh_from_db()
        self.assertEqual(event.status, event.FINISHED)
        record = service.record_for(event, people[0])
        self.assertEqual([seat['nickname'] for seat in record['seats'] if seat['place'] == 1], [winner.player.nickname])
        self.assertTrue(all(seat['deck']['commander'] for seat in record['seats']))
        game.status = 'active'
        game.save()
        event.refresh_from_db()
        self.assertEqual(event.status, event.PLAYING)
        Game.objects.filter(pk=game.pk).update(status='finished')
        pod.settle()
        event.refresh_from_db()
        self.assertEqual(event.status, event.FINISHED)

    def test_deck_fora_da_identidade_nao_passa(self):
        event, people = self.draft(names=('Ana',), seats=2)
        self.play_out(event, people)
        seat = service.auto_build(service.seat_of(event, people[0]))
        leader = seat.build['commander']
        sheets = dict(service._pool(seat))
        outside = next(token for token, sheet in sheets.items() if not commander.inside(sheet, sheets[leader].identity))
        seat = service.save_build(seat, [*seat.build['main'], outside], seat.build['basics'])
        self.assertEqual(seat.build['commander'], leader)         # tela antiga, que nao manda o campo, nao apaga
        with self.assertRaisesMessage(service.DraftError, 'Fora das cores'):
            service.set_ready(seat)
        with self.assertRaisesMessage(service.DraftError, 'lendária'):
            service.save_build(seat, [], {}, leader=next(token for token, sheet in sheets.items() if not sheet.leader))
        other = [token for token, sheet in sheets.items() if sheet.leader and token != leader]
        if other:
            seat = service.auto_build(seat, leader=other[0])
            self.assertEqual((seat.build['commander'], service.problems(seat)), (other[0], []))

    def test_quem_nao_pegou_lenda_ganha_uma(self):
        event, people = self.draft(names=('Ana',), seats=2, start=False)
        event.status = event.DRAFTING
        event.save()
        seat = service.seat_of(event, people[0])
        common = Card.objects.filter(rarity='common', type_line__startswith='Creature').first()
        DraftPick.objects.create(seat=seat, card=common, pack_number=1, pick_number=1, token='x')
        service._lend_leaders(event)
        given = DraftPick.objects.get(seat=seat, pack_number=commander.GIFT_PACK)
        self.assertTrue(given.card.type_line.startswith('Legendary Creature'))
        self.assertTrue(given.card.color_identity)

    def test_partida_abandonada_e_apagar(self):
        from game.history import delete_mode
        event, people = self.draft(names=('Ana',), seats=3, test=True)
        self.play_out(event, people)
        service.set_ready(service.auto_build(service.seat_of(event, people[0])))
        event.refresh_from_db()
        game = event.table
        self.assertIsNone(delete_mode(game, game.players.get(player=people[0])))
        Game.objects.filter(pk=game.pk).update(status='finished')
        service.state_for(event, people[0])           # abrir a sala ja acerta
        event.refresh_from_db()
        self.assertEqual(event.status, event.FINISHED)
        service.erase(event, people[0])
        self.assertFalse(Game.objects.filter(pk=game.pk).exists())
        self.assertFalse(DraftEvent.objects.filter(pk=event.pk).exists())

    def test_paginas_da_partida(self):
        event, people = self.draft(names=('Ana',), seats=3)
        self.play_out(event, people)
        service.set_ready(service.auto_build(service.seat_of(event, people[0])))
        event.refresh_from_db()
        session = self.client.session
        session['table_access'], session['player_id'] = True, str(people[0].pk)
        session.save()
        for name, args in (('game_play', [event.table_id]), ('game_summary', [event.table_id]), ('draft_room', [event.pk]), ('draft_record', [event.pk]),
                           ('lobby_list', []), ('draft_home', []), ('draft_decks', [])):
            answer = self.client.get(reverse(name, args=args))
            self.assertEqual(answer.status_code, 200, name)


class PilesTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        make_catalog()

    def setUp(self):
        random.seed(7)

    def sizes(self, event):
        event.refresh_from_db()
        return [len(pile) for pile in event.piles['piles']]

    def test_levar_uma_pilha_faz_as_outras_crescerem(self):
        event, people = table(('Ana', 'Beto'), seats=8, mode='piles')
        self.assertEqual((event.seats, self.sizes(event), len(event.piles['stack'])), (2, [1, 1, 1], 81))
        first = service.seat_of(event, next(p for p in people if service.seat_of(event, p).position == 0))
        other = service.seat_of(event, next(p for p in people if service.seat_of(event, p).position == 1))
        with self.assertRaisesMessage(service.DraftError, 'vez do outro'):
            service.take_pile(other, 0, 1)
        service.take_pile(first, 1, 1)
        service.take_pile(first, 1, 1)          # clique duplo: nada
        self.assertEqual(self.sizes(event), [2, 1, 2])
        self.assertEqual(DraftPick.objects.filter(seat=first).count(), 1)
        service.take_pile(other, 0, 2)
        self.assertEqual(self.sizes(event), [1, 2, 3])
        self.assertEqual(DraftPick.objects.filter(seat=other).count(), 2)
        state = service.state_for(event, first.player)
        self.assertEqual((state['piles']['turn'], state['piles']['number'], state['piles']['left'], len(state['piles']['taken'][1])), (0, 3, 75, 2))
        tokens = {tok for tok, _ in event.piles['stack']}
        text = json.dumps(state)
        self.assertFalse([tok for tok in tokens if tok in text], 'o monte vazou')

    def test_ate_o_fim_contra_bot_e_o_torneio(self):
        event, people = table(('Ana',), mode='piles')
        event.refresh_from_db()
        total = Counter(pk for pile in [event.piles['stack'], *event.piles['piles']] for _, pk in pile)
        total.update(DraftPick.objects.values_list('card_id', flat=True))
        for _ in range(200):
            event.refresh_from_db()
            if event.status != event.DRAFTING:
                break
            seat = service.seat_of(event, people[0])
            piles = event.piles['piles']
            service.take_pile(seat, max(range(3), key=lambda index: len(piles[index])), event.piles['number'])
        self.assertEqual(event.status, event.BUILDING)
        self.assertEqual(Counter(DraftPick.objects.values_list('card_id', flat=True)), total)
        self.assertEqual(sum(total.values()), 84)          # seis pacotes de 14
        service.set_ready(service.auto_build(service.seat_of(event, people[0])))
        event.refresh_from_db()
        self.assertEqual(event.status, event.PLAYING)
        self.assertIn('/torneios/', service.event_face(event)['tournament_url'])

    def test_tempo_esgotado_ausencia_e_pausa(self):
        event, people = table(('Ana', 'Beto'), mode='piles', pick_seconds=30)
        online = [str(person.pk) for person in people]
        now = timezone.now()
        for turn in range(6):                     # tres prazos perdidos de cada um: os dois entram no automatico
            event.refresh_from_db()
            seat = event.places.get(position=event.piles['turn'])
            self.assertIsNotNone(seat.pick_deadline)
            now = seat.pick_deadline + timedelta(seconds=2)
            DraftEvent.objects.update(clock_at=now)
            self.assertTrue(service.tick(event, now=now, online=online, away=lambda _: 0))
        event.refresh_from_db()
        self.assertEqual(event.piles['number'], 7)
        self.assertEqual(event.places.filter(auto=True).count(), 2)
        ana = service.seat_of(event, people[0])
        service.wake(ana)
        self.assertFalse(service.seat_of(event, people[0]).auto)
        service.pause(event, people[0])
        event.refresh_from_db()
        turn = event.places.get(position=event.piles['turn'])
        with self.assertRaisesMessage(service.DraftError, 'pausa'):
            service.take_pile(turn, next(i for i, pile in enumerate(event.piles['piles']) if pile))
        service.pause(event, people[0], False)
        service.leave(event, people[1])             # quem saiu: o servidor escolhe, a mesa anda
        event.refresh_from_db()
        self.assertEqual(event.piles['turn'], service.seat_of(event, people[0]).position)

    def test_pedido_errado_e_surpresas(self):
        event, people = table(('Ana', 'Beto'), mode='piles', config={'sets': ['tst'], 'surprises': ['golden', 'blind', 'gift'], 'chance': 100, 'commander': True})
        self.assertNotIn('commander', event.config)
        self.assertEqual(event.fate['drawn'], ['gift'])
        answer = api.act(event.pk, str(people[0].pk), {'type': 'pick', 'token': 'x'})
        self.assertFalse(answer['ok'])
        self.assertEqual(answer['code'], 'phase')
        turn = event.places.select_related('player').get(position=event.piles['turn'])
        for wrong in (None, 3, -1, 'a', True):
            self.assertFalse(api.act(event.pk, str(turn.player_id), {'type': 'take', 'pile': wrong})['ok'])

    def test_criar_pela_pagina(self):
        person = player('Ana')
        session = self.client.session
        session['table_access'], session['player_id'] = True, str(person.pk)
        session.save()
        answer = self.client.post(reverse('draft_create'), json.dumps({'mode': 'piles', 'kind': 'set', 'config': {'sets': ['tst']}, 'seats': 2, 'packs': 3}),
                                  content_type='application/json')
        self.assertEqual(answer.status_code, 200, answer.content)
        event = DraftEvent.objects.get()
        self.assertEqual((event.mode, event.seats), ('piles', 2))
        service.start(event, person)
        self.assertEqual(self.client.get(answer.json()['url']).status_code, 200)
