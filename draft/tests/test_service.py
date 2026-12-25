import json
import random
from datetime import timedelta
from unittest import mock

from django.test import TestCase
from django.utils import timezone

from accounts.models import PlayerProfile
from cards.models import Card
from draft import bridge, service
from draft.models import DraftEvent, DraftPack, DraftPick, DraftSeat

from .base import everything, make_catalog, player, table

DraftError = service.DraftError


class Base(TestCase):
    @classmethod
    def setUpTestData(cls):
        make_catalog()

    def seat(self, event, person):
        return DraftSeat.objects.get(event=event, player=person)

    def state(self, event, person):
        return service.state_for(event, person)

    def refused(self, code, call, *args, **extra):
        with self.assertRaises(DraftError) as caught:
            call(*args, **extra)
        self.assertEqual(caught.exception.code, code, str(caught.exception))

    def pick_first(self, event, person):
        return service.pick(self.seat(event, person), self.state(event, person)['pack']['cards'][0]['token'])

    def run_draft(self, event, people, rng=None):
        rng = rng or random.Random(4)
        for _ in range(400):
            event.refresh_from_db()
            if event.status != 'drafting':
                return
            for person in people:
                pack = self.state(event, person)['pack']
                if pack:
                    service.pick(self.seat(event, person), rng.choice(pack['cards'])['token'])
        self.fail('o draft nao terminou')


class WaitingTests(Base):
    def test_criar_senta_quem_criou(self):
        event, (ana,) = table(('Ana',), start=False)
        state = self.state(event, ana)
        self.assertEqual((state['me'], state['event']['status'])[1], 'waiting')
        self.assertTrue(state['me']['is_host'])
        self.assertEqual(state['event']['label'], 'Colecao de Teste')

    def test_opcoes_invalidas(self):
        ana = player('Ana')
        good = {'kind': 'set', 'config': {'sets': ['tst']}}
        for bad in ({'seats': 1}, {'seats': 9}, {'packs': 0}, {'packs': 9}, {'pick_seconds': 5}, {'pick_seconds': -1}, {'best_of': 2},
                    {'best_of': 5}, {'kind': 'nada'}, {'config': {'sets': ['nada']}}, {'config': []}, {'seats': 'x'}, {'bot_level': 'deus'}):
            with self.assertRaises(ValueError, msg=str(bad)):
                service.create_event(ana, **{**good, **bad})
        bot = player('Robo', is_bot=True, active=False)
        with self.assertRaises(ValueError):
            service.create_event(bot, **good)

    def test_entrar_duas_vezes_e_mesa_cheia(self):
        event, (ana,) = table(('Ana',), seats=2, start=False)
        beto = player('Beto')
        self.assertEqual(service.join(event, beto).pk, service.join(event, beto).pk)
        self.refused('full', service.join, event, player('Caio'))

    def test_sair_passa_o_comando_e_o_ultimo_cancela(self):
        event, (ana, beto) = table(start=False)
        service.leave(event, ana)
        event.refresh_from_db()
        self.assertEqual((event.host, event.places.count()), (beto, 1))
        service.leave(event, beto)
        event.refresh_from_db()
        self.assertEqual(event.status, 'cancelled')
        self.refused('started', service.join, event, ana)

    def test_comecar(self):
        event, (ana, beto) = table(start=False)
        self.refused('forbidden', service.start, event, beto)
        service.start(event, ana)
        first = set(DraftPack.objects.filter(event=event).values_list('pk', flat=True))
        service.start(event, ana)          # clique duplo: nada muda
        self.refused('forbidden', service.cancel, event, beto)
        self.assertEqual(first, set(DraftPack.objects.filter(event=event).values_list('pk', flat=True)))
        event.refresh_from_db()
        self.assertEqual((event.status, event.places.count(), DraftPack.objects.filter(event=event).count()), ('drafting', 8, 24))
        self.assertEqual(sorted(event.places.values_list('position', flat=True)), list(range(8)))
        self.refused('started', service.join, event, player('Tarde'))

    def test_sem_bots_joga_quem_veio(self):
        event, (ana,) = table(('Ana',), start=False, fill_bots=False)
        with self.assertRaises(DraftError):
            service.start(event, ana)
        for name in ('Beto', 'Caio'):
            service.join(event, player(name))
        service.start(event, ana)
        event.refresh_from_db()
        self.assertEqual((event.seats, event.places.count(), event.places.filter(player__is_bot=True).count()), (3, 3, 0))

    def test_bots_nao_aparecem_na_turma(self):
        table()
        self.assertFalse(PlayerProfile.people().filter(is_bot=True).exists())
        self.assertEqual(PlayerProfile.objects.filter(is_bot=True).count(), 6)
        table(('Caio', 'Dani'))
        self.assertEqual(PlayerProfile.objects.filter(is_bot=True).count(), 6)

    def test_anfitriao_que_some_e_mesa_esquecida(self):
        event, (ana, beto) = table(start=False)
        away = {str(ana.pk): 30}
        tick = dict(online=[beto.pk], away=lambda pk: away.get(str(pk), 0))
        self.assertFalse(service.tick(event, **tick))
        away[str(ana.pk)] = 500
        self.assertTrue(service.tick(event, **tick))
        event.refresh_from_db()
        self.assertEqual(event.host, beto)
        self.assertEqual(service.sweep(), 0)
        self.assertEqual(service.sweep(timezone.now() + timedelta(days=2)), 1)
        going, _ = table(('Caio', 'Dani'))
        self.assertEqual(service.sweep(timezone.now() + timedelta(days=2)), 0)
        self.assertEqual(service.sweep(timezone.now() + timedelta(days=20)), 1)

    def test_cancelar_so_o_anfitriao(self):
        event, (ana, beto) = table()
        self.refused('forbidden', service.cancel, event, beto)
        service.cancel(event, ana)
        service.cancel(event, ana)
        self.assertEqual(self.state(event, beto)['event']['status'], 'cancelled')
        self.assertIsNone(self.state(event, beto)['pack'])
        self.refused('phase', service.pick, self.seat(event, beto), 'x')


class PickTests(Base):
    def test_escolher_passa_o_pacote(self):
        event, (ana, beto) = table(seats=2)
        before = everything(event)
        first = self.state(event, ana)['pack']
        self.assertEqual((first['number'], first['pick'], first['total'], len(first['cards'])), (1, 1, 14, 14))
        done = self.pick_first(event, ana)
        state = self.state(event, ana)
        self.assertIsNone(state['pack'])
        self.assertEqual([item['token'] for item in state['pool']], [done.token])
        place = next(item for item in self.state(event, beto)['seats'] if item['player_id'] == str(beto.pk))
        self.assertEqual(place['queue'], 2)
        self.pick_first(event, beto)
        self.assertEqual(self.state(event, beto)['pack']['pick'], 2)
        self.assertEqual(everything(event), before)

    def test_clique_repetido_e_reenvio(self):
        event, (ana, _) = table()
        seat, token = self.seat(event, ana), self.state(event, ana)['pack']['cards'][3]['token']
        first = service.pick(seat, token, 1, 1)
        self.assertEqual(service.pick(seat, token, 1, 1).pk, first.pk)
        self.assertEqual(seat.picks.count(), 1)

    def test_segundo_clique_noutra_carta_nao_pega_do_pacote_seguinte(self):
        event, (ana, _) = table(('Ana', 'Beto'), seats=8)
        seat = self.seat(event, ana)
        cards = self.state(event, ana)['pack']['cards']
        service.pick(seat, cards[0]['token'], 1, 1)
        self.refused('stale', service.pick, seat, cards[1]['token'], 1, 1)
        self.refused('stale', service.pick, seat, cards[1]['token'])
        pack = self.state(event, ana)['pack']
        if pack:           # token certo com o numero da escolha anterior tambem nao vale
            self.refused('stale', service.pick, seat, pack['cards'][0]['token'], 1, 1)
        self.assertEqual(seat.picks.count(), 1)

    def test_token_de_outro_lugar_ou_lixo(self):
        event, (ana, beto) = table()
        other = self.state(event, beto)['pack']['cards'][0]['token']
        for token in (other, '', None, 'x' * 500, 7, {'a': 1}):
            self.refused('stale', service.pick, self.seat(event, ana), token)

    def test_token_muda_quando_o_pacote_passa(self):
        event, (ana, beto) = table(seats=2)
        old = {item['token'] for item in self.state(event, ana)['pack']['cards']}
        self.pick_first(event, ana)
        self.pick_first(event, beto)
        self.pick_first(event, beto) if self.state(event, beto)['pack'] else None
        for person in (ana, beto):
            pack = self.state(event, person)['pack']
            self.assertFalse(old & {item['token'] for item in pack['cards']} if pack else set())

    def test_direcao_alterna(self):
        event, (ana, beto, caio) = table(('Ana', 'Beto', 'Caio'), seats=3)
        origins = {(row.pack_number, row.origin): set(pk for _, pk in row.cards) for row in DraftPack.objects.filter(event=event)}
        self.run_draft(event, (ana, beto, caio))
        for row in DraftPick.objects.filter(seat__event=event).select_related('seat'):
            step = 1 if row.pack_number % 2 else -1
            origin = (row.seat.position - step * (row.pick_number - 1)) % 3
            self.assertIn(row.card_id, origins[(row.pack_number, origin)])

    def test_todos_terminam_com_o_mesmo_numero(self):
        event, people = table()
        before = everything(event)
        self.run_draft(event, people)
        event.refresh_from_db()
        self.assertEqual(event.status, 'building')
        for seat in event.places.all():
            self.assertEqual(seat.picks.count(), 42)
            numbers = list(seat.picks.values_list('pack_number', 'pick_number'))
            self.assertEqual(numbers, [(pack, pick) for pack in (1, 2, 3) for pick in range(1, 15)])
        self.assertEqual(everything(event), before)

    def test_versao_so_cresce(self):
        event, people = table()
        versions = [self.state(event, people[0])['version']]
        for person in people * 3:
            if self.state(event, person)['pack']:
                self.pick_first(event, person)
                versions.append(self.state(event, person)['version'])
        self.assertEqual(versions, sorted(set(versions)))


class ClockTests(Base):
    def setUp(self):
        self.event, (self.ana, self.beto) = table()
        self.online = [self.ana.pk, self.beto.pk]
        self.now = timezone.now()

    def tick(self, seconds, online=None):
        # o relogio andou ate aqui (ao vivo ele e gravado a cada poucos segundos)
        DraftEvent.objects.filter(pk=self.event.pk).update(clock_at=self.now + timedelta(seconds=seconds - 1))
        return service.tick(self.event, now=self.now + timedelta(seconds=seconds), online=self.online if online is None else online,
                            away=lambda pk: 1000)

    def test_prazo_vencido_escolhe_e_avisa(self):
        self.assertFalse(self.tick(30))
        self.assertTrue(self.tick(70))
        for person in (self.ana, self.beto):
            state = self.state(self.event, person)
            self.assertEqual((len(state['pool']), state['pool'][0]['auto'], state['me']['notice']['kind']), (1, True, 'auto_pick'))
            self.assertEqual(state['me']['notice']['token'], state['pool'][0]['token'])

    def test_vai_a_carta_marcada(self):
        chosen = self.state(self.event, self.ana)['pack']['cards'][-1]
        self.assertTrue(service.select(self.seat(self.event, self.ana), chosen['token']))
        self.assertEqual(self.state(self.event, self.ana)['pack']['selected'], chosen['token'])
        self.assertFalse(service.select(self.seat(self.event, self.ana), 'lixo'))
        self.tick(70)
        self.assertEqual(self.state(self.event, self.ana)['pool'][0]['token'], chosen['token'])

    def test_corrida_do_prazo_com_o_clique(self):
        token = self.state(self.event, self.ana)['pack']['cards'][0]['token']
        other = self.state(self.event, self.ana)['pack']['cards'][-1]['token']
        service.select(self.seat(self.event, self.ana), other)
        self.tick(70)
        with self.assertRaisesMessage(DraftError, 'O tempo acabou antes do clique'):
            service.pick(self.seat(self.event, self.ana), token)
        # clicou justo na carta que o servidor pegou: e a escolha dele mesmo
        self.assertEqual(service.pick(self.seat(self.event, self.ana), other).token, other)
        self.assertEqual(self.seat(self.event, self.ana).picks.count(), 1)

    def test_clique_ganha_e_o_prazo_antigo_nao_escolhe_de_novo(self):
        self.pick_first(self.event, self.ana)
        self.pick_first(self.event, self.beto)
        deadlines = [seat.pick_deadline for seat in (self.seat(self.event, self.ana), self.seat(self.event, self.beto)) if seat.pick_deadline]
        picks = DraftPick.objects.count()
        self.assertFalse(self.tick(3))
        self.assertEqual(DraftPick.objects.count(), picks)
        self.assertTrue(all(deadline > self.now for deadline in deadlines))

    def test_ninguem_conectado_para_o_relogio_e_resume_devolve(self):
        self.assertFalse(service.tick(self.event, now=self.now + timedelta(seconds=500), online=[], away=lambda pk: 0))
        before = self.seat(self.event, self.ana).pick_deadline
        DraftEvent.objects.filter(pk=self.event.pk).update(clock_at=self.now)
        self.assertTrue(service.resume(self.event, self.now + timedelta(seconds=500)))
        self.assertEqual(self.seat(self.event, self.ana).pick_deadline, before + timedelta(seconds=500))
        self.assertFalse(self.tick(505))
        self.assertFalse(service.resume(self.event, self.now + timedelta(seconds=506)))

    def test_so_gente_assistindo_nao_gasta_o_tempo_de_ninguem(self):
        stranger = player('Curiosa')
        late = self.now + timedelta(seconds=900)
        self.assertFalse(service.tick(self.event, now=late, online=[stranger.pk], away=lambda pk: 0))
        self.assertTrue(service.tick(self.event, now=late, online=self.online, away=lambda pk: 0))
        self.assertEqual(self.seat(self.event, self.ana).picks.count(), 0)
        self.assertGreater(self.seat(self.event, self.ana).pick_deadline, late + timedelta(seconds=50))

    def test_tres_faltas_poem_no_automatico_e_voltar_tira(self):
        at = 0
        for _ in range(3):
            at += 70
            self.tick(at)
        seat = self.seat(self.event, self.ana)
        self.assertTrue(seat.auto)
        self.assertTrue(next(item for item in self.state(self.event, self.beto)['seats'] if item['player_id'] == str(self.ana.pk))['away'])
        at += 7
        picks = seat.picks.count()
        if self.state(self.event, self.ana)['pack']:
            self.tick(at)
            self.assertGreater(seat.picks.count(), picks)
        self.assertTrue(service.reconnected(self.event, self.ana))
        self.assertFalse(self.seat(self.event, self.ana).auto)
        self.assertFalse(service.reconnected(self.event, self.ana))

    def test_abandono_total_termina_sozinho_com_uma_pessoa_olhando(self):
        at = 0
        for _ in range(400):
            at += 70
            self.tick(at)
            self.event.refresh_from_db()
            if self.event.status != 'drafting':
                break
        self.assertEqual(self.event.status, 'building')
        self.tick(at + 2000)
        self.event.refresh_from_db()
        self.assertEqual(self.event.status, 'playing')
        self.assertFalse(self.event.places.filter(deck_ready=False).exists())
        self.assertEqual(self.state(self.event, self.ana)['me']['notice'], {'kind': 'auto_build'})

    def test_tempo_diminui_ao_longo_do_pacote(self):
        event = self.event
        limits = [service.pick_limit(event, left, 14) for left in range(14, 0, -1)]
        self.assertEqual((limits[0], limits), (60, sorted(limits, reverse=True)))
        self.assertGreaterEqual(limits[-1], 8)


class NoLimitTests(Base):
    def test_sem_limite_espera_quem_esta_e_dispensa_quem_sumiu(self):
        event, (ana, beto) = table(pick_seconds=0)
        self.assertEqual(self.state(event, ana)['pack']['deadline'], 0)
        far = timezone.now() + timedelta(hours=5)
        DraftEvent.objects.filter(pk=event.pk).update(clock_at=far)
        self.assertFalse(service.tick(event, now=far, online=[ana.pk, beto.pk], away=lambda pk: 0))
        self.assertTrue(service.tick(event, now=far, online=[ana.pk], away=lambda pk: 900 if str(pk) == str(beto.pk) else 0))
        self.assertTrue(self.seat(event, beto).auto)
        self.assertFalse(self.seat(event, ana).auto)
        self.assertTrue(service.tick(event, now=far + timedelta(seconds=6), online=[ana.pk], away=lambda pk: 0))
        self.assertEqual(self.seat(event, beto).picks.count(), 1)


class LeaveTests(Base):
    def test_quem_sai_segue_no_automatico_e_pode_voltar(self):
        event, (ana, beto) = table()
        service.leave(event, ana)
        event.refresh_from_db()
        self.assertEqual(event.host, beto)
        state = self.state(event, ana)
        self.assertTrue(state['me']['left'])
        self.assertIsNone(state['pack'])
        self.assertGreaterEqual(self.seat(event, ana).picks.count(), 1)
        service.leave(event, ana)
        service.join(event, ana)
        self.assertFalse(self.seat(event, ana).left)
        self.run_draft(event, (ana, beto))
        self.assertEqual(self.seat(event, ana).picks.count(), 42)

    def test_um_sai_o_outro_termina_sozinho(self):
        event, (ana, beto) = table()
        service.leave(event, ana)
        self.run_draft(event, (beto,))
        event.refresh_from_db()
        self.assertEqual(event.status, 'building')
        self.assertTrue(self.seat(event, ana).deck_ready)
        self.assertFalse(self.seat(event, beto).deck_ready)

    def test_todos_saem_cancela(self):
        event, (ana, beto) = table()
        service.leave(event, ana)
        service.leave(event, beto)
        event.refresh_from_db()
        self.assertEqual(event.status, 'cancelled')

    def test_sair_na_montagem_libera_a_mesa(self):
        event, (ana, beto) = table()
        self.run_draft(event, (ana, beto))
        service.auto_build(self.seat(event, beto))
        service.set_ready(self.seat(event, beto))
        service.leave(event, ana)
        event.refresh_from_db()
        self.assertEqual(event.status, 'playing')


class BuildTests(Base):
    def setUp(self):
        self.event, (self.ana, self.beto) = table()
        self.run_draft(self.event, (self.ana, self.beto))
        self.event.refresh_from_db()

    def tokens(self, person):
        return [item['token'] for item in self.state(self.event, person)['pool']]

    def test_so_carta_propria(self):
        seat, own = self.seat(self.event, self.ana), self.tokens(self.ana)
        self.refused('forbidden', service.save_build, seat, own[:5] + self.tokens(self.beto)[:1], {})
        self.refused('invalid', service.save_build, seat, own[:5] + own[:1], {})
        for basics in ({'X': 1}, {'R': -1}, {'R': 1.5}, {'R': True}, {'R': '3'}, {'R': 1000}, []):
            self.refused('invalid', service.save_build, seat, own[:5], basics)
        self.refused('invalid', service.save_build, seat, 'abc', {})
        self.assertEqual(self.seat(self.event, self.ana).build, {})

    def test_salvar_incompleto_e_pronto_so_com_quarenta(self):
        seat, own = self.seat(self.event, self.ana), self.tokens(self.ana)
        service.save_build(seat, own[:23], {'R': 8, 'G': 8}, rev=4)
        state = self.state(self.event, self.ana)
        self.assertEqual((state['build']['main'], state['build']['basics']['R'], state['build']['rev']), (own[:23], 8, 4))
        self.assertEqual(state['me']['problems'], ['Falta 1 carta: o deck precisa de pelo menos 40.'])
        self.refused('deck', service.set_ready, seat)
        service.save_build(seat, own[:23], {'R': 9, 'G': 8})
        service.set_ready(seat)
        self.assertTrue(self.seat(self.event, self.ana).deck_ready)
        service.save_build(seat, own[:23], {'R': 9, 'G': 8})
        self.assertTrue(self.seat(self.event, self.ana).deck_ready)
        service.save_build(seat, own[:22], {'R': 9, 'G': 9})
        self.assertFalse(self.seat(self.event, self.ana).deck_ready)

    def test_montar_para_mim_nao_marca_pronto(self):
        seat = self.seat(self.event, self.ana)
        service.auto_build(seat)
        state = self.state(self.event, self.ana)
        self.assertEqual(len(state['build']['main']) + sum(state['build']['basics'].values()), 40)
        self.assertTrue(state['build']['auto'])
        self.assertFalse(self.seat(self.event, self.ana).deck_ready)

    def ready_all(self):
        for person in (self.ana, self.beto):
            service.auto_build(self.seat(self.event, person))
            service.set_ready(self.seat(self.event, person))
        self.event.refresh_from_db()

    def test_todos_prontos_comecam_o_torneio_uma_vez(self):
        with mock.patch.object(bridge, 'start_tournament') as start:
            self.ready_all()
            service.set_ready(self.seat(self.event, self.ana))
        self.assertEqual((self.event.status, start.call_count), ('playing', 1))
        self.refused('phase', service.save_build, self.seat(self.event, self.ana), [], {})
        self.refused('phase', service.set_ready, self.seat(self.event, self.ana), False)

    def test_torneio_que_falha_e_tentado_de_novo(self):
        with mock.patch.object(bridge, 'start_tournament', side_effect=ValueError('x')), self.assertLogs('draft', 'ERROR'):
            self.ready_all()
        self.assertEqual((self.event.status, self.event.note), ('building', service.TOURNAMENT_NOTE))
        # maquina lenta: sem isto, o relogio acha que ficou parado e so devolve o tempo
        DraftEvent.objects.filter(pk=self.event.pk).update(clock_at=timezone.now())
        with mock.patch.object(bridge, 'start_tournament') as start:
            self.assertTrue(service.tick(self.event, online=[self.ana.pk]))
        self.event.refresh_from_db()
        self.assertEqual((self.event.status, self.event.note, start.call_count), ('playing', '', 1))

    def test_tempo_esgotado_aproveita_o_que_ha(self):
        own = [item for item in self.state(self.event, self.ana)['pool'] if 'Land' not in item['type_line']]
        main = [item['token'] for item in own[:22]]
        service.save_build(self.seat(self.event, self.ana), main, {})
        DraftEvent.objects.filter(pk=self.event.pk).update(build_deadline=timezone.now() - timedelta(seconds=5), clock_at=timezone.now())
        service.tick(self.event, online=[self.beto.pk], away=lambda pk: 0)
        seat = self.seat(self.event, self.ana)
        self.assertEqual(set(seat.build['main']), set(main))
        self.assertEqual(len(main) + sum(seat.build['basics'].values()), 40)
        self.assertTrue(seat.deck_ready)

    def test_deck_gravado_tem_a_pilha_inteira(self):
        saved = {}
        with mock.patch.object(bridge, 'save_deck', side_effect=lambda event, seat, main, side: saved.update({seat.player_id: (main, side)})), \
                mock.patch.object(bridge, 'start_tournament'):
            self.ready_all()
        for person in (self.ana, self.beto):
            main, side = saved[person.pk]
            basics = sum(count for item, count in main if item.type_line.startswith('Basic'))
            self.assertEqual(sum(count for _, count in main), 40)
            self.assertEqual(40 - basics + sum(count for _, count in side), 42)

    def test_fim_do_torneio_abre_as_escolhas(self):
        with mock.patch.object(bridge, 'start_tournament'):
            self.ready_all()
        record = service.record_for(self.event, self.ana)
        self.assertFalse(record['open'])
        for seat in record['seats']:
            self.assertEqual(bool(seat['picks']), seat['player_id'] == str(self.ana.pk))
            self.assertEqual(seat['deck'] is not None, seat['player_id'] == str(self.ana.pk))
        service.tournament_finished(self.event)
        service.tournament_finished(self.event)
        record = service.record_for(self.event, None)
        self.assertTrue(record['open'])
        for seat in record['seats']:
            self.assertEqual(len(seat['picks']), 42)
            self.assertEqual(seat['picks'][0]['from'], seat['nickname'])
            self.assertEqual(len(seat['picks'][0]['seen']), 14)
            self.assertEqual(len(seat['deck']['main']) + len(seat['deck']['side']), 42)


class SecretTests(Base):
    """Varre o JSON inteiro que cada um recebe: nada de outro lugar pode estar la."""

    def words(self, value):
        """Todo texto e numero que aparece no estado, com chaves e valores."""
        if isinstance(value, dict):
            for key, item in value.items():
                yield str(key)
                yield from self.words(item)
        elif isinstance(value, (list, tuple)):
            for item in value:
                yield from self.words(item)
        else:
            yield str(value)

    def assert_sealed(self, event, people):
        """O que cada um pode ver: o pacote na mao e a propria pilha. Todo o resto e segredo."""
        packs = list(DraftPack.objects.filter(event=event))
        picks = list(DraftPick.objects.filter(seat__event=event).select_related('seat'))
        seats = list(event.places.all())
        names = dict(Card.objects.values_list('pk', 'name'))
        images = dict(Card.objects.values_list('pk', 'image_normal'))
        for person in list(people) + [None]:
            mine = next((seat for seat in seats if person and seat.player_id == person.pk), None)
            for data in (service.state_for(event, person), service.record_for(event, person)):
                text = json.dumps(data)
                found = set(self.words(data))
                own = [row for row in picks if mine and row.seat_id == mine.pk]
                queue = [pack for pack in packs if mine and pack.holder == mine.position and pack.cards and pack.pack_number == event.pack_number]
                front = min(queue, key=lambda pack: (pack.arrived, pack.pk)) if queue and event.status == 'drafting' else None
                may_tokens = {row.token for row in own} | {tok for tok, _ in (front.cards if front else [])}
                may_cards = {row.card_id for row in own} | {pk for _, pk in (front.cards if front else [])} | {pk for row in own for pk in row.seen}
                for tok, pk in [(tok, pk) for pack in packs for tok, pk in pack.cards] + [(row.token, row.card_id) for row in picks]:
                    if tok not in may_tokens:
                        self.assertNotIn(tok, text)
                    if pk not in may_cards:
                        self.assertNotIn(names[pk], found)
                        self.assertNotIn(images[pk], found)
                for pack in packs:            # nem ids internos por onde desse para perguntar ou adivinhar
                    self.assertNotIn(f'"pack_id": {pack.pk}', text)
                for word in ('seen_ids', 'arrived', 'holder', 'origin', 'oracle_id', 'scryfall'):
                    self.assertNotIn(word, text)
        # e o que se ve dos outros lugares e so isto
        allowed = {'position', 'player_id', 'nickname', 'slug', 'photo_url', 'avatar_color', 'initials', 'is_bot', 'is_host', 'online', 'queue',
                   'picks', 'deck_ready', 'away', 'left', 'deadline', 'instead_of'}
        for row in service.state_for(event, people[0])['seats']:
            self.assertEqual(set(row), allowed)
            self.assertIsInstance(row['picks'], int)

    def test_draft_inteiro(self):
        event, people = table(('Ana', 'Beto', 'Caio'), seats=5)
        rng = random.Random(9)
        for turn in range(400):
            event.refresh_from_db()
            if turn % 6 == 0:
                self.assert_sealed(event, people)
            if event.status != 'drafting':
                break
            person = rng.choice(people)
            pack = self.state(event, person)['pack']
            if pack:
                service.pick(self.seat(event, person), rng.choice(pack['cards'])['token'])
        self.assertEqual(event.status, 'building')
        for person in people:
            service.auto_build(self.seat(event, person))
            self.assert_sealed(event, people)
            service.set_ready(self.seat(event, person))
        event.refresh_from_db()
        self.assertEqual(event.status, 'playing')
        self.assert_sealed(event, people)

    def test_tokens_nao_se_repetem_nem_seguem_ordem(self):
        event, _ = table()
        tokens = [tok for pack in DraftPack.objects.filter(event=event) for tok, _ in pack.cards] + list(DraftPick.objects.values_list('token', flat=True))
        self.assertEqual(len(tokens), len(set(tokens)))
        self.assertTrue(all(len(tok) >= 12 for tok in tokens))
        self.assertNotEqual(tokens, sorted(tokens))


class EventTypeTests(Base):
    def test_escolha_dupla_passa_o_pacote_na_segunda(self):
        event, (ana, beto) = table(seats=2, start=False)
        event.config = {**event.config, 'double': True}
        event.save(update_fields=['config'])
        service.start(event, ana)
        before = everything(event)
        self.pick_first(event, ana)
        again = self.state(event, ana)['pack']
        self.assertEqual((again['pick'], len(again['cards'])), (2, 13))
        self.pick_first(event, ana)
        self.assertIsNone(self.state(event, ana)['pack'])
        self.assertEqual(everything(event), before)
        self.run_draft(event, (ana, beto))
        self.assertEqual(event.status, 'building')
        self.assertEqual(self.seat(event, ana).picks.count(), self.seat(event, beto).picks.count())

    def test_selado_espelho_abre_o_mesmo_para_todos(self):
        host = player('Caio')
        event = service.create_event(host, kind='set', config={'sets': ['tst'], 'same': True}, seats=3, packs=5, mode='sealed')
        self.assertEqual(event.packs, 5)
        service.start(event, host)
        pools = [sorted(seat.picks.values_list('card_id', flat=True)) for seat in DraftSeat.objects.filter(event=event)]
        self.assertEqual(len(pools), 3)
        self.assertTrue(pools[0] and pools[0] == pools[1] == pools[2])
