"""Winston, grade, mesa aberta, carta queimada, tamanho do pacote, liga, duas metades, selado de Commander e duas colecoes."""
import json
import random
from collections import Counter
from datetime import timedelta

from django.test import TestCase, TransactionTestCase
from django.urls import reverse
from django.utils import timezone

from cards.models import Card
from draft import api, piles, ratings, service, surprises
from draft.models import DraftEvent, DraftPack, DraftPick
from torneio import service as cup
from torneio.models import Match

from .base import make_catalog, player, table
from .test_formatos import add_legends


class Base(TestCase):
    @classmethod
    def setUpTestData(cls):
        make_catalog()
        add_legends()

    def setUp(self):
        random.seed(7)

    def play(self, event, people, limit=600):
        """Cada pessoa joga o que o servidor jogaria, ate a montagem."""
        for _ in range(limit):
            event.refresh_from_db()
            if event.status != event.DRAFTING:
                return
            turn = service.table_of(event).current().player
            person = next(p for p in people if p.pk == turn.pk)
            board = service.table_of(event)
            service.take_pile(service.seat_of(event, person), board.suggest(board.current()), event.piles['number'])
        self.fail('o draft nao acabou')

    def to_the_end(self, event, people):
        event.refresh_from_db()
        self.assertEqual(event.status, event.BUILDING)
        for person in people:
            seat = service.auto_build(service.seat_of(event, person))
            self.assertEqual(service.problems(seat), [])
            service.set_ready(service.seat_of(event, person))
        event.refresh_from_db()
        self.assertIn(event.status, (event.PLAYING, event.BUILDING))

    def owned(self, event):
        return Counter(DraftPick.objects.filter(seat__event=event).values_list('seat__position', flat=True))


class SharedTests(Base):
    def test_winston_ate_o_fim(self):
        event, people = table(seats=2, mode='winston')
        self.assertEqual((event.seats, len(event.piles['stack'])), (2, 14 * 6 - 3))
        self.play(event, people)
        self.assertEqual(sum(self.owned(event).values()), 84)
        self.to_the_end(event, people)

    def test_winston_so_quem_tem_a_vez_ve_a_pilha(self):
        event, people = table(seats=2, mode='winston')
        states = {seat.position: service.state_for(event, seat.player) for seat in event.places.all()}
        turn = event.piles['turn']
        self.assertEqual(len(states[turn]['piles']['cards']), 1)
        self.assertEqual(states[1 - turn]['piles']['cards'], [])
        secret = [tok for pile in event.piles['piles'][1:] for tok, _ in pile] + [tok for tok, _ in event.piles['stack']]
        for state in states.values():
            text = json.dumps(state, default=str)
            self.assertFalse([tok for tok in secret if tok in text])
        self.assertNotIn(event.piles['piles'][0][0][0], json.dumps(states[1 - turn], default=str))

    def test_winston_deixar_cresce_e_a_terceira_vira_carta_do_monte(self):
        event, _ = table(seats=2, mode='winston')
        mine = event.places.get(position=event.piles['turn'])
        top = event.piles['stack'][-4]
        for look in range(3):
            event.refresh_from_db()
            self.assertEqual(event.piles['look'], look)
            service.take_pile(mine, piles.PASS, event.piles['number'])
        event.refresh_from_db()
        self.assertEqual([len(pile) for pile in event.piles['piles']], [2, 2, 2])
        self.assertEqual(list(DraftPick.objects.filter(seat=mine).values_list('token', 'card_id')), [tuple(top)])
        self.assertNotEqual(event.piles['turn'], mine.position)
        other = event.places.exclude(pk=mine.pk).get()
        self.assertNotIn(top[0], json.dumps(service.state_for(event, other.player), default=str))

    def test_grade_tres_pessoas(self):
        event, people = table(('Ana', 'Beto', 'Caio'), seats=3, mode='grid', packs=5)
        state = service.state_for(event, people[0])['piles']
        self.assertEqual((len(state['cells']), state['options'], state['grids']), (9, list(range(6)), 14 * 15 // 9 // 3 * 3))
        first = event.places.get(position=event.piles['turn'])
        service.take_pile(first, 1, 1)
        event.refresh_from_db()
        self.assertEqual([bool(cell) for cell in event.piles['grid']], [True] * 3 + [False] * 3 + [True] * 3)
        with self.assertRaises(service.DraftError):
            service.take_pile(event.places.get(position=event.piles['turn']), 1, 2)
        self.play(event, people)
        self.to_the_end(event, people)
        self.assertGreaterEqual(min(self.owned(event).values()), 36)

    def test_grade_coluna_pela_metade_e_grade_nova(self):
        event, _ = table(seats=2, mode='grid', packs=5)
        service.take_pile(event.places.get(position=event.piles['turn']), 0, 1)
        event.refresh_from_db()
        old = {cell[0] for cell in event.piles['grid'] if cell}
        seat = event.places.get(position=event.piles['turn'])
        service.take_pile(seat, 3, 2)
        event.refresh_from_db()
        self.assertEqual(DraftPick.objects.filter(seat=seat).count(), 2)
        self.assertEqual(len([cell for cell in event.piles['grid'] if cell and cell[0] not in old]), 9)
        self.assertEqual(event.piles['turn'], seat.position)          # quem foi segundo abre a grade seguinte

    def test_mesa_aberta_vai_e_volta(self):
        event, people = table(('Ana', 'Beto', 'Caio'), seats=3, mode='open')
        turns = []
        for _ in range(7):
            event.refresh_from_db()
            turns.append(event.piles['turn'])
            service.take_pile(event.places.get(position=turns[-1]), 0, event.piles['number'])
        self.assertEqual(turns, [0, 1, 2, 2, 1, 0, 0])
        self.play(event, people)
        self.assertEqual(sum(self.owned(event).values()), 14 * 9)
        self.to_the_end(event, people)

    def test_mesa_aberta_nao_mostra_o_proximo_pacote(self):
        event, people = table(seats=2, mode='open')
        text = json.dumps(service.state_for(event, people[0]), default=str)
        self.assertFalse([tok for pack in event.piles['packs'] for tok, _ in pack if tok in text])

    def test_bots_jogam_sozinhos(self):
        for mode, seats in (('winston', 2), ('grid', 4), ('open', 4)):
            with self.subTest(mode):
                event, people = table(('Dono %s' % mode,), seats=seats, mode=mode, packs=5 if mode == 'grid' else 3)
                self.play(event, people)
                self.to_the_end(event, people)

    def test_relogio_pedido_repetido_e_vez_errada(self):
        for mode in ('winston', 'grid', 'open'):
            with self.subTest(mode):
                event, _ = table(('A' + mode, 'B' + mode), seats=2, mode=mode, packs=5 if mode == 'grid' else 3)
                mine = event.places.get(position=event.piles['turn'])
                other = event.places.exclude(pk=mine.pk).get()
                with self.assertRaisesMessage(service.DraftError, 'vez do outro'):
                    service.take_pile(other, 0, 1)
                service.take_pile(mine, 0, 1)
                before = DraftPick.objects.filter(seat__event=event).count()
                service.take_pile(mine, 0, 1)                       # o mesmo clique de novo
                self.assertEqual(DraftPick.objects.filter(seat__event=event).count(), before)
                online = {str(seat.player_id) for seat in event.places.all()}
                event.refresh_from_db()
                for second in range(0, 75, 2):                   # o relogio bate sempre: parado, ele nao castiga ninguem
                    service.tick(event, now=timezone.now() + timedelta(seconds=second), online=online, away=lambda _: 0)
                event.refresh_from_db()
                self.assertGreater(event.piles['number'], 2)

    def test_quem_sai_nao_trava_e_pode_voltar(self):
        event, people = table(seats=2, mode='grid', packs=5)
        service.leave(event, people[1])
        event.refresh_from_db()
        self.assertEqual(event.piles['turn'], service.seat_of(event, people[0]).position)
        service.join(event, people[1])
        self.assertFalse(service.seat_of(event, people[1]).left)

    def test_lugares_no_limite_do_jeito(self):
        self.assertEqual(table(('L1',), seats=8, mode='winston', start=False)[0].seats, 2)
        event, people = table(('L2',), seats=8, mode='grid', packs=5, start=False)
        self.assertEqual(event.seats, 4)
        with self.assertRaises(service.DraftError):
            service.configure(event, people[0], {'seats': 5})


class BurnTests(Base):
    def burn(self, **extra):
        return table(seats=2, packs=6, config={'sets': ['tst'], 'burn': True}, **extra)

    def test_leva_uma_e_queima_outra(self):
        event, people = self.burn()
        seat = service.seat_of(event, people[0])
        pack = service.state_for(event, people[0])['pack']
        self.assertFalse(pack['burn'])
        service.pick(seat, pack['cards'][0]['token'], pack['number'], pack['pick'])
        again = service.state_for(event, people[0])['pack']
        self.assertEqual((again['burn'], again['pick'], len(again['cards'])), (True, 2, 13))
        gone = again['cards'][3]['token']
        service.pick(seat, gone, again['number'], again['pick'])
        service.pick(seat, gone, again['number'], again['pick'])          # reenvio: nada muda
        self.assertEqual(DraftPick.objects.filter(seat=seat).count(), 1)
        self.assertFalse(DraftPick.objects.filter(token=gone).exists())
        self.assertFalse(any(tok == gone for row in DraftPack.objects.filter(event=event) for tok, _ in row.cards))

    def test_ate_o_fim_com_bots(self):
        event, people = table(('Ana',), seats=3, packs=6, config={'sets': ['tst'], 'burn': True})
        for _ in range(200):
            event.refresh_from_db()
            state = service.state_for(event, people[0])
            if event.status != event.DRAFTING:
                break
            service.pick(service.seat_of(event, people[0]), service.hint(service.seat_of(event, people[0]))['cards'][0]['token'], state['pack']['number'], state['pack']['pick'])
        self.assertEqual(set(self.owned(event).values()), {42})
        self.assertEqual(state['picks_total'] if state['picks_total'] else 42, 42)
        self.to_the_end(event, people)

    def test_tamanho_do_pacote(self):
        event, _ = table(seats=2, packs=5, config={'sets': ['tst'], 'size': 9})
        sheets = ratings.sheets({pk for pack in event.boosters.all() for _, pk in pack.cards})
        rarity = dict(Card.objects.filter(pk__in=sheets).values_list('pk', 'rarity'))
        for pack in event.boosters.filter(pack_number=2):
            self.assertEqual(pack.size, 9)
            self.assertTrue(any(rarity[pk] in ('rare', 'mythic') for _, pk in pack.cards))
        with self.assertRaisesMessage(service.DraftError, 'Aumente os pacotes'):
            table(('X',), seats=2, packs=3, config={'sets': ['tst'], 'size': 9})

    def test_regras_que_nao_combinam(self):
        event, _ = table(('Y',), seats=2, packs=6, start=False, config={'sets': ['tst'], 'burn': True, 'double': True, 'league': True, 'halves': True})
        self.assertTrue(event.config['burn'])
        self.assertFalse([key for key in ('double', 'league', 'halves') if event.config.get(key)])


class SealedWaysTests(Base):
    def test_duas_metades(self):
        event, people = table(('Ana', 'Beto'), seats=3, mode='sealed', kind='general', config={'halves': True})
        self.assertEqual(event.status, event.BUILDING)
        state = service.state_for(event, people[0])
        self.assertEqual((len(state['halves']['offers']), len(state['pool']), state['halves']['chosen']), (4, 48, []))
        self.assertEqual(len({half['color'] for half in state['halves']['offers']}), 4)
        seat = service.seat_of(event, people[0])
        with self.assertRaises(service.DraftError):
            service.set_ready(seat)
        for wrong in ([1], [1, 1], [0, 2], [1, 5], None, ['1', 2]):
            with self.assertRaises(service.DraftError):
                service.choose_halves(seat, wrong)
        service.choose_halves(seat, [3, 1])
        built = service.state_for(event, people[0])
        self.assertEqual((built['halves']['chosen'], len(built['build']['main']), sum(built['build']['basics'].values())), ([1, 3], 24, 16))
        self.assertEqual(service.problems(service.seat_of(event, people[0])), [])
        service.save_build(service.seat_of(event, people[0]), built['build']['main'][1:], {**built['build']['basics']})
        self.assertEqual(service.state_for(event, people[0])['halves']['chosen'], [1, 3])
        service.choose_halves(service.seat_of(event, people[0]), [2, 4])
        service.set_ready(service.seat_of(event, people[0]))
        bot = event.places.get(player__is_bot=True)
        self.assertTrue(bot.deck_ready and bot.deck.is_valid)
        other = json.dumps(service.state_for(event, people[1])['halves'])
        self.assertEqual(json.loads(other)['offers'][0]['label'], event.piles['halves'][str(service.seat_of(event, people[1]).position)][0]['label'])

    def test_metades_pela_api(self):
        event, people = table(('Ana',), seats=2, mode='sealed', kind='general', config={'halves': True})
        self.assertIn('halves', api.ACTIONS)
        api.ACTIONS['halves'](event, people[0], {'chosen': [1, 2]})
        self.assertEqual(service.seat_of(event, people[0]).build['halves'], [1, 2])

    def test_selado_de_commander(self):
        event, people = table(('Ana', 'Beto'), seats=8, mode='sealed', packs=6, best_of=3, config={'sets': ['tst'], 'commander': True})
        self.assertEqual((event.best_of, event.places.count(), event.status), (1, 6, event.BUILDING))
        for person in people:
            seat = service.auto_build(service.seat_of(event, person))
            self.assertEqual(service.problems(seat), [])
            self.assertEqual(len(seat.build['main']) + sum(seat.build['basics'].values()), 59)

    def test_duas_colecoes(self):
        event, _ = table(('Ana',), seats=2, mode='sealed', packs=6, config={'sets': ['tst', 'old'] * 3})
        codes = {}
        for number, code in DraftPick.objects.filter(seat__position=0).values_list('pack_number', 'card__set_code'):
            codes.setdefault(number, set()).add(code)
        self.assertEqual([codes[number] for number in range(1, 7)], [{'tst'}, {'old'}] * 3)
        self.assertEqual(event.config['label'].count('+') if 'label' in event.config else service.event_face(event)['label'].count('+'), 1)

    def test_surpresas_que_nao_cabem(self):
        every = [surprises.GOLDEN, surprises.BLIND, surprises.GIFT, surprises.SWAP, surprises.REMATCH]
        league = table(('S1',), seats=2, mode='sealed', packs=6, start=False, config={'sets': ['tst'], 'league': True, 'surprises': every})[0]
        self.assertFalse({surprises.SWAP, surprises.REMATCH, surprises.BLIND} & set(surprises.possible(league)))
        with self.assertRaises(service.DraftError):       # so dois e uma partida: ninguem chegaria a abrir pacote
            service.configure(league, league.host, {'best_of': 1})
        league.refresh_from_db()
        self.assertEqual(league.best_of, 3)
        grid = table(('S2',), seats=2, mode='grid', packs=5, start=False, config={'sets': ['tst'], 'surprises': every})[0]
        self.assertFalse({surprises.GOLDEN, surprises.BLIND} & set(surprises.possible(grid)))


class LeagueTests(TransactionTestCase):
    def setUp(self):
        random.seed(9)
        make_catalog()

    def start(self, names, seats, **extra):
        event, people = table(names, seats=seats, mode='sealed', packs=6, config={'sets': ['tst'], 'league': True}, **extra)
        for person in people:
            service.auto_build(service.seat_of(event, person))
            service.set_ready(service.seat_of(event, person))
        event.refresh_from_db()
        t = cup.create_from_draft(event)
        return event, people, t

    def lose(self, t, match, side):
        """A pessoa do lado `side` perde a partida que esta na mesa."""
        from game.limited import finish
        last = cup.last_game(match)
        finish(last.game, winner=1 - cup.SEATS.index(side), reason='played', text='fim')
        cup.sync(t.id, timezone.now() + timedelta(seconds=30))
        match.refresh_from_db()
        return match

    def test_derrota_abre_pacote_e_a_troca_segue_na_rodada_seguinte(self):
        event, people, t = self.start(('Ana', 'Beto', 'Caio', 'Duda'), 4)
        match = Match.objects.filter(round__tournament=t).order_by('table').first()
        loser = match.b
        self.lose(t, match, 'b')
        self.assertEqual(match.status, 'between')
        self.assertEqual(DraftPick.objects.filter(seat__event=event, seat__player=loser.player, pack_number=101).count(), 14)
        board = cup.sideboard_for(t, loser.player)
        self.assertTrue(board['league'])
        fresh = [card for card in board['cards'] if card['fresh']]
        self.assertGreaterEqual(sum(card['count'] for card in fresh), 14)
        self.assertFalse([card for card in cup.sideboard_for(t, match.a.player)['cards'] if card['fresh']])
        # poe uma carta nova no deck e joga com ela
        main = {str(card['id']): card['main'] for card in board['cards'] if card['main']}
        new = next(card for card in fresh if not card['main'])
        main[str(new['id'])] = 1
        self.assertTrue(cup.act(t.id, loser.player, 'ready', {'match': match.id, 'next': 2, 'main': main, 'basics': board['basics']})['ok'])
        self.assertTrue(cup.act(t.id, match.a.player, 'ready', {'match': match.id, 'next': 2})['ok'])
        match.refresh_from_db()
        self.lose(t, match, 'b')
        self.assertEqual(match.status, 'done')
        self.assertEqual(DraftPick.objects.filter(seat__event=event, seat__player=loser.player, pack_number=102).count(), 14)
        other = Match.objects.filter(round__tournament=t).order_by('table').last()
        self.lose(t, other, 'a')
        cup.act(t.id, other.a.player, 'ready', {'match': other.id, 'next': 2})
        cup.act(t.id, other.b.player, 'ready', {'match': other.id, 'next': 2})
        other.refresh_from_db()
        self.lose(t, other, 'a')
        cup.sync(t.id, timezone.now() + timedelta(seconds=120))
        t.refresh_from_db()
        self.assertEqual(t.current_round, 2)
        for row in Match.objects.filter(round__tournament=t, round__number=2):
            self.assertEqual((row.status, row.stage['next']), ('between', 1))
        again = cup.sideboard_for(t, loser.player)
        self.assertEqual({str(card['id']): card['main'] for card in again['cards'] if card['main']}, main)
        row = Match.objects.filter(round__tournament=t, round__number=2, a=loser).first() or Match.objects.get(round__tournament=t, round__number=2, b=loser)
        for entrant in (row.a, row.b):
            self.assertTrue(cup.act(t.id, entrant.player, 'ready', {'match': row.id, 'next': 1})['ok'])
        row.refresh_from_db()
        self.assertEqual((row.status, cup.last_game(row).number), ('playing', 1))

    def test_bot_que_perde_remonta(self):
        event, people, t = self.start(('Ana',), 2)
        match = Match.objects.get(round__tournament=t)
        side = 'a' if match.a.player.is_bot else 'b'
        self.lose(t, match, side)
        self.assertIn(side, match.builds)
        self.assertEqual(DraftPick.objects.filter(seat__event=event, pack_number=101).count(), 14)
        from torneio import state
        shown = state.state_for(t, people[0])
        self.assertTrue(shown['league'])
        self.assertEqual(shown['mine']['league'], {'packs': 0, 'fresh': False})

    def test_ultima_partida_nao_abre_pacote(self):
        event, people, t = self.start(('Ana', 'Beto'), 2, best_of=3)
        match = Match.objects.get(round__tournament=t)
        self.lose(t, match, 'a')
        for person in people:
            cup.act(t.id, person, 'ready', {'match': match.id, 'next': 2})
        match.refresh_from_db()
        self.lose(t, match, 'a')
        self.assertEqual(match.status, 'done')
        self.assertEqual(set(DraftPick.objects.filter(seat__event=event, pack_number__gt=100).values_list('pack_number', flat=True)), {101})


class CreationPageTests(Base):
    def test_cria_cada_jeito_pela_pagina(self):
        ana = player('Dona')
        session = self.client.session
        session.update({'table_access': True, 'player_id': str(ana.pk), 'pin_ok': [str(ana.pk)]})
        session.save()
        ways = [('winston', 2, 3, {}), ('grid', 4, 5, {}), ('grid', 3, 9, {}), ('open', 4, 3, {'size': 12}), ('draft', 3, 10, {'burn': True}),
                ('sealed', 4, 6, {'league': True}), ('sealed', 4, 4, {'halves': True}), ('sealed', 4, 6, {'commander': True})]
        for mode, seats, packs, config in ways:
            with self.subTest(mode=mode, config=config):
                answer = self.client.post(reverse('draft_create'), json.dumps({
                    'kind': 'general', 'config': config, 'seats': seats, 'packs': packs, 'pick_seconds': 60, 'best_of': 3, 'mode': mode}), content_type='application/json')
                self.assertIn('url', answer.json(), answer.content)
                event = DraftEvent.objects.get(pk=answer.json()['url'].rstrip('/').split('/')[-1])
                self.assertEqual((event.mode, event.seats), (mode, seats))
