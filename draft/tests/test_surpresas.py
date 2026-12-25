"""As surpresas opcionais: sorteio, segredo, presente, troca de decks e pagina guardada."""
import json
import random
from datetime import timedelta
from unittest import mock

from django.utils import timezone

from draft import live, service, surprises
from draft.models import DraftEvent, DraftPick, DraftSeat

from .base import everything, player, table
from .test_service import Base

ALL = list(surprises.SURPRISES)


class Surpresas(Base):
    def setUp(self):
        for box in (live._rooms, live._gone, live._polling):
            box.clear()

    def open(self, names=('Ana', 'Beto'), on=(), start=True, **extra):
        extra.setdefault('seats', len(names))
        return table(names, start=start, config={'sets': ['tst'], 'surprises': list(on), 'chance': 100}, **extra)

    def finish_picks(self, event, people):
        self.run_draft(event, people)
        event.refresh_from_db()
        self.assertEqual(event.status, 'building')

    def ready(self, event, person):
        service.auto_build(self.seat(event, person))
        service.set_ready(self.seat(event, person))
        event.refresh_from_db()


class SorteioTests(Surpresas):
    def test_chance_de_25_por_cento_e_no_maximo_duas(self):
        event, _ = self.open(start=False, on=ALL)
        event.config['chance'] = 25
        turns = [surprises.draw(event, 2, random.Random(n))['drawn'] for n in range(4000)]
        self.assertLessEqual(max(map(len, turns)), 2)
        self.assertGreater(sum('swap' in turn for turn in turns), 4000 * 0.18)
        self.assertLess(sum('swap' in turn for turn in turns), 4000 * 0.27)
        self.assertTrue(any(not turn for turn in turns))

    def test_o_que_nao_cabe_nao_e_sorteado(self):
        event, _ = self.open(start=False, on=ALL, best_of=1, mode='sealed')
        self.assertEqual(surprises.possible(event), ['golden', 'gift', 'swap'])

    def test_desligadas_nao_guardam_nada(self):
        event, _ = table()
        self.assertEqual((event.config.get('surprises'), event.fate), (None, {'drawn': []}))

    def test_o_sorteio_nao_aparece_para_ninguem(self):
        event, (ana, beto) = self.open(on=ALL)
        self.assertEqual(len(event.fate['drawn']), 5)
        for person in (ana, beto):
            state = self.state(event, person)
            self.assertNotIn('fate', json.dumps(state))
            self.assertNotIn('drawn', json.dumps(state))

    def test_pedido_estranho(self):
        for value in ('swap', {'swap': 1}, ['x'], [['swap']], 3):
            self.assertEqual(surprises.clean({'surprises': value}), {})
        self.assertEqual(surprises.clean({'surprises': ['swap'], 'chance': 'x'}), {'surprises': ['swap'], 'chance': 25})


class CegasTests(Surpresas):
    def test_so_cor_e_custo_saem_do_servidor(self):
        event, (ana, _) = self.open(on=['blind'])
        event.fate['blind'] = 1
        event.save(update_fields=['fate'])
        pack = self.state(event, ana)['pack']
        self.assertTrue(pack['blind'])
        for item in pack['cards']:
            self.assertEqual((item['name'], item['image'], item['id'], item['type_line'], item['rarity']), ('', '', 0, '', ''))
        with self.assertRaises(service.DraftError):
            service.hint(self.seat(event, ana))
        self.pick_first(event, ana)
        self.assertTrue(self.state(event, ana)['pool'][0]['name'])
        record = next(seat for seat in service.record_for(event, ana)['seats'] if seat['player_id'] == str(ana.pk))
        self.assertEqual(record['picks'][0]['seen'], [])

    def test_draft_inteiro_com_bots(self):
        event, (ana,) = self.open(('Ana',), on=['blind'], seats=4)
        self.finish_picks(event, [ana])


class PresenteTests(Surpresas):
    def test_as_cartas_mudam_de_dono_e_ficam_presas_no_deck(self):
        event, people = self.open(('Ana', 'Beto', 'Caio'), on=['gift'])
        self.finish_picks(event, people)
        before = everything(event)
        self.assertIsNone(event.build_deadline)
        gifts = {}
        for person in people:
            state = self.state(event, person)
            self.assertFalse(state['gift']['done'])
            with self.assertRaises(service.DraftError):
                self.ready(event, person)
            card = next(item for item in state['pool'] if 'Land' not in item['type_line'])
            gifts[state['gift']['to']] = card['token']
            service.give(self.seat(event, person), card['token'])
        event.refresh_from_db()
        self.assertIsNotNone(event.build_deadline)
        self.assertEqual(everything(event), before)
        for person in people:
            state = self.state(event, person)
            token = gifts[person.nickname]
            self.assertEqual(state['gift']['token'], token)
            self.assertIn(token, [item['token'] for item in state['pool']])
            service.save_build(self.seat(event, person), [], {})
            self.assertEqual(self.seat(event, person).build['main'], [token])
            self.ready(event, person)
            seat = self.seat(event, person)
            self.assertIn(token, seat.build['main'])
            self.assertEqual(sum(row.quantity for row in seat.deck.cards.all()), 40)
        self.assertEqual(event.status, 'playing')
        DraftEvent.objects.filter(pk=event.pk).update(status='finished')
        record = service.record_for(event, people[0])
        self.assertEqual({len(seat['picks']) for seat in record['seats']}, {len(record['seats'][0]['picks'])})
        self.assertTrue(all(card['pack_number'] <= event.packs for seat in record['seats'] for card in seat['picks']))
        self.assertTrue(any(item['key'] == 'gift' for item in record['surprises']))

    def test_quem_nao_escolhe_a_tempo_da_a_pior_e_bots_tambem_dao(self):
        event, (ana,) = self.open(('Ana',), on=['gift'], seats=3)
        self.finish_picks(event, [ana])
        self.assertEqual(self.state(event, ana)['gift']['waiting'], ['Ana'])
        event.clock_at = timezone.now()
        event.save(update_fields=['clock_at'])
        with mock.patch.dict(event.fate['gift'], {'until': 1}):
            event.save(update_fields=['fate'])
        self.assertTrue(service.tick(event, online={str(ana.pk)}))
        self.assertTrue(self.state(event, ana)['gift']['done'])

    def test_terreno_e_carta_dos_outros_nao_valem(self):
        event, (ana, beto) = self.open(on=['gift'])
        self.finish_picks(event, [ana, beto])
        with self.assertRaises(service.DraftError):
            service.give(self.seat(event, ana), self.state(event, beto)['pool'][0]['token'])

    def test_sair_no_meio_nao_trava(self):
        event, people = self.open(('Ana', 'Beto', 'Caio'), on=['gift'])
        self.finish_picks(event, people)
        service.leave(event, people[2])
        for person in people[:2]:
            card = next(item for item in self.state(event, person)['pool'] if 'Land' not in item['type_line'])
            service.give(self.seat(event, person), card['token'])
        for person in people[:2]:
            self.ready(event, person)
        self.assertEqual(event.status, 'playing')

    def test_pausa_empurra_o_prazo(self):
        event, (ana, beto) = self.open(on=['gift'])
        self.finish_picks(event, [ana, beto])
        until = event.fate['gift']['until']
        service.pause(event, ana)
        DraftEvent.objects.filter(pk=event.pk).update(paused_at=timezone.now() - timedelta(seconds=60))
        service.pause(event, ana, False)
        event.refresh_from_db()
        self.assertGreaterEqual(event.fate['gift']['until'], until + 59000)


class TrocaTests(Surpresas):
    def setUp(self):
        super().setUp()
        self.event, self.people = self.open(('Ana', 'Beto', 'Caio'), on=['swap', 'rematch'])
        self.finish_picks(self.event, self.people)
        for person in self.people:
            self.ready(self.event, person)

    def pair(self):
        swap = self.event.fate['swap']
        return [DraftSeat.objects.get(event=self.event, position=swap[key]) for key in 'ab']

    def test_dois_sao_avisados_e_jogam_com_o_deck_do_outro(self):
        from torneio.models import Tournament
        self.assertEqual(self.event.status, 'building')
        a, b = self.pair()
        for seat in DraftSeat.objects.filter(event=self.event).select_related('player'):
            swap = self.state(self.event, seat.player)['swap']
            self.assertEqual(swap['mine'], seat.pk in (a.pk, b.pk))
            self.assertEqual(bool(swap['deck']), swap['mine'])
        with self.assertRaises(service.DraftError):
            service.set_ready(a, False)
        service.swap_seen(a)
        self.event.refresh_from_db()
        self.assertEqual(self.event.status, 'building')
        service.swap_seen(b)
        self.event.refresh_from_db()
        self.assertEqual(self.event.status, 'playing')
        t = Tournament.objects.get(draft_id=self.event.pk)
        decks = {entrant.player_id: entrant.deck_id for entrant in t.entrants.all()}
        self.assertEqual((decks[a.player_id], decks[b.player_id]), (b.deck_id, a.deck_id))
        self.assertTrue(t.swap_decider)
        self.assertTrue(t.log.filter(kind='surprise').exists())

    def test_o_tempo_acaba_e_o_torneio_abre(self):
        self.event.fate['swap']['until'] = 1
        self.event.clock_at = timezone.now()
        self.event.save(update_fields=['fate', 'clock_at'])
        service.tick(self.event, online={str(self.people[0].pk)})
        self.event.refresh_from_db()
        self.assertEqual(self.event.status, 'playing')

    def test_um_dos_sorteados_sai(self):
        a, b = self.pair()
        service.leave(self.event, a.player)
        service.swap_seen(b)
        self.event.refresh_from_db()
        self.assertEqual(self.event.status, 'playing')

    def test_revanche_abre_o_terceiro_jogo_com_os_decks_trocados(self):
        from torneio import service as cup
        from torneio.models import Match, Tournament
        for seat in self.pair():
            service.swap_seen(seat)
        t = Tournament.objects.get(draft_id=self.event.pk)
        match = Match.objects.select_related('round', 'a__player', 'b__player', 'a__deck', 'b__deck').get(round__tournament=t, status='playing')
        match.a_wins = match.b_wins = 1
        match.status, match.stage = 'between', {'next': 3, 'chooser': 'a', 'choice': 'play', 'ready': {'a': False, 'b': False}}
        match.save()
        self.assertTrue(cup.sideboard_for(t, match.a.player)['swapped'])
        self.assertFalse(cup.act(t.id, match.a.player, 'build', {'match': match.id, 'next': 3, 'main': {}, 'basics': {}})['ok'])
        for entrant in (match.a, match.b):
            self.assertTrue(cup.act(t.id, entrant.player, 'ready', {'match': match.id, 'next': 3})['ok'])
        game = match.games.get(number=3).game
        decks = {gp.player_id: gp.deck_id for gp in game.players.all()}
        self.assertEqual(decks, {match.a.player_id: match.b.deck_id, match.b.player_id: match.a.deck_id})


class UmaPessoaTests(Surpresas):
    def test_sozinho_troca_com_um_bot(self):
        event, (ana,) = self.open(('Ana',), on=['swap'], seats=3)
        self.finish_picks(event, [ana])
        self.ready(event, ana)
        self.assertTrue(self.state(event, ana)['swap']['mine'])
        service.swap_seen(self.seat(event, ana))
        event.refresh_from_db()
        self.assertEqual(event.status, 'playing')

    def test_selado_com_todas_ligadas(self):
        event, (ana, beto) = self.open(on=ALL, mode='sealed')
        self.assertEqual(event.status, 'building')
        for person in (ana, beto):
            card = next(item for item in self.state(event, person)['pool'] if 'Land' not in item['type_line'])
            service.give(self.seat(event, person), card['token'])
        for person in (ana, beto):
            self.ready(event, person)
        for person in (ana, beto):
            service.swap_seen(self.seat(event, person))
        event.refresh_from_db()
        self.assertEqual(event.status, 'playing')
        self.assertFalse(DraftPick.objects.filter(seat__event=event).exclude(pack_number__in=[*range(1, 9), surprises.GIFT_PACK]).exists())

    def test_de_novo_leva_as_surpresas(self):
        event, (ana, _) = self.open(on=['swap'], start=False)
        service.cancel(event, ana)
        found = DraftEvent.objects.get(pk=service.again(event, ana)['id'])
        self.assertEqual((found.config['surprises'], found.config['chance']), (['swap'], 100))
        self.assertTrue(player)
