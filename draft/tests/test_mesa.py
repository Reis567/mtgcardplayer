"""O que faltava na mesa: pausa, saida e volta, comando, gente parada, dica e "de novo" (rodada 6)."""
import time
from datetime import timedelta
from unittest import mock

from django.test import SimpleTestCase
from django.utils import timezone

from draft import bots, live, ratings, service
from draft.models import DraftEvent, DraftPack, DraftPick

from .base import card, table
from .test_bots import KILL, pool_of, sheet
from .test_service import Base


class PresenceTests(SimpleTestCase):
    def setUp(self):
        for box in (live._rooms, live._gone, live._polling):
            box.clear()

    def test_quem_nunca_apareceu_conta_da_primeira_pergunta(self):
        """O servidor no ar ha dias dizia que quem ainda nao abriu a tela estava fora ha dias."""
        with mock.patch('draft.live.time.time', return_value=1_000_000):
            self.assertEqual(live.away_seconds('mesa', 'ana'), 0)
        with mock.patch('draft.live.time.time', return_value=1_000_130):
            self.assertEqual(live.away_seconds('mesa', 'ana'), 130)

    def test_tela_sem_canal_ao_vivo_conta_como_presente(self):
        live.seen('mesa', 'ana')
        self.assertEqual(live.online('mesa'), {'ana'})
        self.assertEqual(live.away_seconds('mesa', 'ana'), 0)
        self.assertEqual(live.online('outra'), set())
        with mock.patch('draft.live.time.time', return_value=time.time() + live.POLL_ALIVE + 1):
            self.assertEqual(live.online('mesa'), set())


class Mesa(Base):
    def setUp(self):
        for box in (live._rooms, live._gone, live._polling, service._nudged):
            box.clear()


class PauseTests(Mesa):
    def test_pausa_para_tudo_e_devolve_o_tempo(self):
        event, (ana, beto) = table()
        before = self.seat(event, ana).pick_deadline
        service.pause(event, beto)
        state = self.state(event, ana)
        self.assertEqual(state['event']['paused_by'], 'Beto')
        self.refused('paused', self.pick_first, event, ana)
        self.refused('paused', service.select, self.seat(event, ana), state['pack']['cards'][0]['token'])
        later = timezone.now() + timedelta(minutes=5)
        service.tick(event, later, online=[ana.pk], away=lambda _: 0)
        self.assertFalse(DraftPick.objects.filter(seat__player=ana).exists())
        DraftEvent.objects.filter(pk=event.pk).update(paused_at=timezone.now() - timedelta(minutes=5))
        service.pause(event, ana, False)
        gained = (self.seat(event, ana).pick_deadline - before).total_seconds()
        self.assertAlmostEqual(gained, 300, delta=5)
        self.pick_first(event, ana)

    def test_pausar_duas_vezes_e_quem_nao_esta_na_mesa(self):
        event, (ana, beto) = table()
        service.pause(event, ana)
        service.pause(event, beto)
        event.refresh_from_db()
        self.assertEqual(event.paused_by, 'Ana')
        self.refused('forbidden', service.pause, event, None)

    def test_sair_na_pausa_solta_a_mesa(self):
        event, (ana, beto) = table()
        service.pause(event, ana)
        service.leave(event, ana)
        event.refresh_from_db()
        self.assertIsNone(event.paused_at)
        self.pick_first(event, beto)


class PushTests(Mesa):
    def test_anfitriao_faz_a_mesa_sem_limite_andar(self):
        event, (ana, beto) = table(pick_seconds=0)
        place = self.seat(event, beto).position
        self.refused('forbidden', service.push_seat, event, beto, self.seat(event, ana).position)
        service.push_seat(event, ana, place)
        seat = self.seat(event, beto)
        self.assertTrue(seat.auto)
        self.assertIsNotNone(seat.pick_deadline)
        service.select(seat, self.state(event, beto)['pack']['cards'][0]['token'])      # mexeu: voltou
        seat.refresh_from_db()
        self.assertFalse(seat.auto)
        self.assertIsNone(seat.pick_deadline)

    def test_com_relogio_nao_empurra_quem_esta_aqui(self):
        event, (ana, beto) = table()
        live.seen(event.pk, beto.pk)
        self.refused('invalid', service.push_seat, event, ana, self.seat(event, beto).position)

    def test_montagem_sem_limite_fecha_o_deck_de_quem_parou(self):
        event, (ana, beto) = table(seats=2, pick_seconds=0)
        self.run_draft(event, [ana, beto])
        service.push_seat(event, ana, self.seat(event, beto).position)
        self.assertTrue(self.seat(event, beto).deck_ready)
        service.set_ready(self.seat(event, beto), False)            # a pessoa voltou e quer mexer

    def test_chamar_nao_vira_enchente(self):
        event, (ana, beto) = table()
        place = self.seat(event, beto).position
        self.refused('away', service.nudge, event, ana, place)
        self.refused('wait', service.nudge, event, ana, place)
        self.refused('invalid', service.nudge, event, beto, place)


class LeftTests(Mesa):
    def test_quem_saiu_vira_bot_no_torneio(self):
        event, (ana, beto) = table(seats=4)
        service.leave(event, beto)
        self.run_draft(event, [ana])
        self.assertEqual(self.seat(event, beto).deck_ready, True)
        service.auto_build(self.seat(event, ana))
        service.set_ready(self.seat(event, ana))
        event.refresh_from_db()
        self.assertEqual(event.status, 'playing')
        self.assertFalse(event.places.filter(player=beto).exists())
        seats = list(event.places.select_related('player', 'deck'))
        self.assertEqual(len({seat.player_id for seat in seats}), 4)
        taken = next(seat for seat in seats if seat.notice.get('kind') == 'replaced')
        self.assertTrue(taken.player.is_bot)
        self.assertEqual((taken.notice['name'], taken.deck.owner_id), ('Beto', taken.player_id))

    def test_quem_voltou_joga_o_proprio_torneio(self):
        event, (ana, beto) = table(seats=2)
        service.leave(event, beto)
        service.join(event, beto)
        self.assertFalse(self.seat(event, beto).left)


class StateTests(Mesa):
    def test_marcar_carta_so_avisa_quem_marcou(self):
        event, (ana, beto) = table()
        token = self.state(event, ana)['pack']['cards'][0]['token']
        with mock.patch('draft.service.live.notify') as notify, self.captureOnCommitCallbacks(execute=True):
            service.select(self.seat(event, ana), token)
        notify.assert_called_once_with(event.pk, ana.pk)

    def test_pacote_que_volta_conta_o_que_levaram(self):
        event, (ana, beto) = table(seats=2)
        first = self.state(event, ana)['pack']
        self.assertEqual((first['back'], first['gone']), (first['total'] - 2, []))
        self.pick_first(event, ana)
        origin = DraftPack.objects.get(event=event, pack_number=1, holder=self.seat(event, beto).position, arrived__gt=0)
        self.pick_first(event, beto)                     # o dele
        taken = self.pick_first(event, beto)             # o que Ana abriu
        self.pick_first(event, ana)
        pack = self.state(event, ana)['pack']
        self.assertEqual(pack['pick'], 3)
        self.assertEqual(pack['gone'], [taken.card.name])
        self.assertEqual(origin.size, pack['total'])

    def test_dica_so_do_proprio_pacote_e_com_motivo(self):
        event, (ana, beto) = table()
        found = service.hint(self.seat(event, ana))
        tokens = {item['token'] for item in self.state(event, ana)['pack']['cards']}
        self.assertEqual(len(found['cards']), 3)
        self.assertTrue(all(row['token'] in tokens and row['why'] for row in found['cards']))


class AgainTests(Mesa):
    def test_de_novo_com_o_mesmo_grupo(self):
        event, (ana, beto) = table(seats=4, start=False, best_of=1)
        self.refused('phase', service.again, event, ana)
        service.cancel(event, ana)
        fresh = DraftEvent.objects.get(pk=service.again(event, beto)['id'])
        self.assertEqual((fresh.host, fresh.config, fresh.seats, fresh.best_of), (beto, event.config, 4, 1))
        self.assertEqual(self.state(event, ana)['next'], {'id': str(fresh.pk), 'host': 'Beto'})
        self.assertEqual(service.again(event, ana)['id'], str(fresh.pk))       # o segundo senta no mesmo
        self.assertEqual(fresh.places.count(), 2)
        self.refused('forbidden', service.again, event, None)


class DeckForPeopleTests(SimpleTestCase):
    def test_remocao_demais_nao_vira_deck(self):
        """Era assim: dezoito remocoes e cinco criaturas no "montar para mim"."""
        pool = pool_of([('B', 18, KILL), ('B', 14, {}), ('R', 13, {})])
        sheets = dict(pool)
        main = [sheets[token] for token in bots.auto_build(pool)['main']]
        self.assertGreaterEqual(sum(item.creature for item in main), 13)
        self.assertGreaterEqual(sum(item.role == ratings.REMOVAL for item in main), 7)

    def test_cores_pedidas(self):
        pool = pool_of([('B', 15, {}), ('R', 15, {}), ('G', 15, {'cmc': 6})])
        built = bots.auto_build(pool, colors='RG')
        self.assertEqual(built['colors'], 'RG')
        self.assertEqual(len(built['main']) + sum(built['basics'].values()), 40)

    def test_escolha_para_de_juntar_remocao(self):
        pool = [item for _, item in pool_of([('B', 16, KILL), ('B', 4, {})])]
        pack = [sheet('outra remocao', color='B', **KILL), sheet('corpo', color='B', cmc=3)]
        self.assertEqual(bots.choose([], pack), 0)
        self.assertEqual(bots.choose(pool, pack), 1)

    def test_comparacao_de_cores(self):
        rows = bots.best_colors(pool_of([('B', 15, {}), ('R', 15, {}), ('G', 3, {})]))
        self.assertEqual((rows[0]['colors'], rows[0]['first'], rows[0]['missing']), ('BR', True, 0))
        self.assertGreater(rows[1]['missing'], 0)


class RatingTests(SimpleTestCase):
    def score(self, name, **extra):
        item = card(name, **extra)
        item.pk = 1
        return ratings.sheet_of(item, reads=False).score

    def test_cartas_que_a_conta_errava(self):
        bear = self.score('Urso', cmc=2)
        chief = self.score('Chefe', cmc=5, power='2', toughness='2',
                           text='When Chefe enters, create three 1/1 red Goblin creature tokens.')
        plummet = self.score('Fura Ceu', kind='Instant', cmc=1, text='Fura Ceu deals 7 damage to target creature with flying.')
        leveler = self.score('Nivelador', cmc=5, power='10', toughness='10',
                             text='When Nivelador enters, exile all cards from your library.')
        tapper = self.score('Gelo', kind='Artifact', color='', cmc=4, text='{1}, {T}: Tap target artifact, creature, or land.')
        sword = self.score('Espada', kind='Artifact \u2014 Equipment', color='', cmc=1, text='Equipped creature gets +1/+1.\nEquip {1}')
        maul = self.score('Marreta', kind='Artifact \u2014 Equipment', color='', cmc=1, text='Equipped creature gets +2/+0.\nEquip {1}')
        self.assertGreater(chief, bear + 5)
        self.assertLess(plummet, bear)
        self.assertLess(leveler, 25)
        self.assertGreater(tapper, bear + 5)
        self.assertGreater(maul, sword + 10)
