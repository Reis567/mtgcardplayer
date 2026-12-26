"""LABORATORIO: a fila, o banco a parte e o trabalhador."""
from datetime import timedelta
from unittest import mock
import itertools
import uuid

from django.db import connections
from django.test import TestCase
from django.utils import timezone

from accounts.models import PlayerProfile
from cards.models import Card
from decks.models import Deck, DeckCard
from laboratorio import jobs, worker as W
from laboratorio.models import Job, WorkerStatus


def make_card(name, type_line='Creature — Bear', cost='{1}{G}', cmc=2, power='2', toughness='2', text='', identity='G'):
    return Card.objects.create(scryfall_id=uuid.uuid4(), oracle_id=uuid.uuid4(), name=name, type_line=type_line, mana_cost=cost, cmc=cmc,
                               power=power, toughness=toughness, oracle_text=text, colors=identity, color_identity=identity,
                               set_code='tst', set_name='Teste', rarity='common', is_primary=True)


class FilaBase(TestCase):
    def setUp(self):
        self.saved = dict(jobs._handlers)
        self.ana = PlayerProfile.objects.create(nickname='Ana')
        self.beto = PlayerProfile.objects.create(nickname='Beto')

    def tearDown(self):
        jobs._handlers.clear()
        jobs._handlers.update(self.saved)

    def drain(self, limit=50):
        worker = W.Worker()
        for _ in range(limit):
            if not worker.run_one():
                return worker
        self.fail('a fila nao esvaziou')


class FilaTests(FilaBase):
    def test_enqueue_com_a_mesma_chave_devolve_o_mesmo(self):
        one = jobs.enqueue('x', {'a': 1}, key='match:1')
        two = jobs.enqueue('x', {'a': 2}, key='match:1')
        self.assertEqual(one.pk, two.pk)
        self.assertNotEqual(jobs.enqueue('x').pk, jobs.enqueue('x').pk)

    def test_resultado_e_andamento(self):
        @jobs.handler('conta')
        def run(job, lab):
            done = job.state.get('n', 0) + 1
            return {'n': done} if done == 3 else lab.again({'n': done}, progress=done, total=3)
        job = jobs.enqueue('conta')
        worker = W.Worker()
        worker.run_one()
        job.refresh_from_db()
        self.assertEqual((job.status, job.progress, job.total, job.attempts), ('queued', 1, 3, 0))
        self.drain()
        job.refresh_from_db()
        self.assertEqual((job.status, job.result, job.progress), ('done', {'n': 3}, 3))

    def test_prioridade_e_revezamento_entre_pessoas(self):
        order = []

        @jobs.handler('p')
        def run(job, lab):
            order.append(job.payload['who'])
            n = job.state.get('n', 0) + 1
            return {} if n == 3 else lab.again({'n': n})
        jobs.enqueue('p', {'who': 'ana1'}, owner=self.ana)
        jobs.enqueue('p', {'who': 'ana2'}, owner=self.ana)
        jobs.enqueue('p', {'who': 'beto'}, owner=self.beto)
        # o relogio do Windows repete o mesmo horario em partes instantaneas: aqui ele anda um segundo por consulta
        start, tick = W.timezone.now(), itertools.count(1)
        with mock.patch.object(W.timezone, 'now', side_effect=lambda: start + timedelta(seconds=next(tick))):
            W.Worker().run_one()
            jobs.enqueue('p', {'who': 'torneio'}, priority=10)
            self.drain()
        self.assertEqual(order[0], 'ana1')
        self.assertEqual(order[1:4], ['torneio'] * 3)
        self.assertEqual(order[4:9], ['beto', 'ana1', 'beto', 'ana1', 'beto'])     # reveza, e o ana2 espera o ana1
        self.assertEqual(order[9:], ['ana2'] * 3)

    def test_erro_tenta_de_novo_e_depois_falha_avisando(self):
        told = []

        @jobs.handler('ruim', on_fail=lambda job: told.append(job.status))
        def run(job, lab):
            raise ValueError('quebrou')
        job = jobs.enqueue('ruim')
        worker = W.Worker()
        with self.assertLogs('laboratorio'):
            for _ in range(W.MAX_ATTEMPTS):
                Job.objects.update(not_before=None)
                self.assertTrue(worker.run_one())
        job.refresh_from_db()
        self.assertEqual((job.status, told), ('failed', ['failed']))
        self.assertIn('quebrou', job.error)
        self.assertFalse(worker.run_one())
        self.assertTrue(jobs.retry(job))
        job.refresh_from_db()
        self.assertEqual((job.status, job.attempts, job.error), ('queued', 0, ''))

    def test_erro_espera_antes_de_repetir(self):
        @jobs.handler('ruim')
        def run(job, lab):
            raise ValueError('quebrou')
        jobs.enqueue('ruim')
        worker = W.Worker()
        with self.assertLogs('laboratorio'):
            self.assertTrue(worker.run_one())
        self.assertFalse(worker.run_one())

    def test_queda_no_meio_volta_para_a_fila_e_nao_repete_para_sempre(self):
        @jobs.handler('mata')
        def run(job, lab):
            raise AssertionError('nao devia rodar de novo')
        job = jobs.enqueue('mata')
        for turn in range(W.MAX_ATTEMPTS):
            self.assertEqual(W.Worker().pick().pk, job.pk)      # comecou e o processo morreu
            self.assertEqual(W.Worker().start(), 1)
        with self.assertLogs('laboratorio'):
            W.Worker().run_one()
        job.refresh_from_db()
        self.assertEqual(job.status, 'failed')

    def test_desligar_no_meio_nao_gasta_tentativa(self):
        worker = W.Worker()

        @jobs.handler('longo')
        def run(job, lab):
            worker.stopping = True
            lab.beat()
        job = jobs.enqueue('longo')
        worker.run_one()
        job.refresh_from_db()
        self.assertEqual((job.status, job.attempts), ('queued', 0))

    def test_cancelar_na_fila_e_rodando(self):
        waiting = jobs.enqueue('y')
        self.assertTrue(jobs.cancel(waiting))
        waiting.refresh_from_db()
        self.assertEqual(waiting.status, 'cancelled')
        self.assertFalse(jobs.cancel(waiting))

        @jobs.handler('longo')
        def run(job, lab):
            jobs.cancel(job)
            lab.looked = -100
            try:
                lab.beat()
            except Exception:
                self.fail('except Exception nao pode engolir o cancelamento')
        job = jobs.enqueue('longo')
        W.Worker().run_one()
        job.refresh_from_db()
        self.assertEqual(job.status, 'cancelled')

    def test_cancelar_no_fim_da_parte_nao_volta_para_a_fila(self):
        @jobs.handler('longo')
        def run(job, lab):
            jobs.cancel(job)
            return lab.again({'n': 1})
        job = jobs.enqueue('longo')
        self.drain()
        job.refresh_from_db()
        self.assertEqual(job.status, 'cancelled')

    def test_limite_de_tempo(self):
        @jobs.handler('lento', seconds=0)
        def run(job, lab):
            lab.started -= 1
            lab.beat()
        job = jobs.enqueue('lento')
        with self.assertLogs('laboratorio'):
            W.Worker().run_one()
        job.refresh_from_db()
        self.assertEqual((job.status, job.attempts), ('queued', 1))
        self.assertIn('TimeLimit', job.error)

    def test_tipo_desconhecido_falha_sem_derrubar(self):
        job = jobs.enqueue('ninguem')
        with self.assertLogs('laboratorio'):
            W.Worker().run_one()
        job.refresh_from_db()
        self.assertEqual(job.status, 'failed')

    def test_sinal_de_vida_e_faxina(self):
        self.assertFalse(jobs.worker_alive())
        worker = W.Worker()
        worker.start()
        self.assertTrue(jobs.worker_alive())
        WorkerStatus.objects.update(beat_at=timezone.now() - timedelta(minutes=5))
        self.assertFalse(jobs.worker_alive())
        old = jobs.enqueue('z')
        Job.objects.filter(pk=old.pk).update(status='done', finished_at=timezone.now() - timedelta(days=30))
        fresh = jobs.enqueue('z')
        worker.sweep()
        self.assertEqual(list(Job.objects.values_list('pk', flat=True)), [fresh.pk])

    def test_banco_ocupado_espera_e_tenta_de_novo(self):
        from django.db import OperationalError
        calls = []

        def busy():
            calls.append(1)
            if len(calls) < 3:
                raise OperationalError('database is locked')
            return 'ok'
        with mock.patch.object(W.time, 'sleep'):
            self.assertEqual(W.patient(busy), 'ok')


class BancoAParteTests(FilaBase):
    def test_nada_do_que_acontece_dentro_chega_ao_principal(self):
        bear = make_card('Urso')
        boss = make_card('Chefe', 'Legendary Creature — Bear')
        make_card('Fora do deck')
        deck = Deck.objects.create(owner=self.ana, name='Ursos', commander=boss, is_valid=True)
        DeckCard.objects.create(deck=deck, card=bear, quantity=3)
        DeckCard.all_boards.create(deck=deck, card=boss, quantity=1, board='sideboard')
        lab = W.Lab(W.Worker(), jobs.enqueue('t'), 60)
        main = connections['default']
        with lab.sandbox(decks=[deck]):
            self.assertIsNot(connections['default'], main)
            self.assertEqual(sorted(Card.objects.values_list('id', flat=True)), sorted([bear.id, boss.id]))
            inside = Deck.objects.get(pk=deck.pk)
            self.assertEqual((inside.name, inside.owner_id, inside.card_count()), ('Ursos', self.ana.pk, 4))
            self.assertEqual(inside.side_cards.count(), 1)
            PlayerProfile.objects.create(nickname='So dentro')
            lab.looked = -100
            lab.beat()                                   # o sinal de vida vai para o principal
            self.assertFalse(WorkerStatus.objects.exists())
        self.assertIs(connections['default'], main)
        self.assertFalse(PlayerProfile.objects.filter(nickname='So dentro').exists())
        self.assertTrue(WorkerStatus.objects.exists())

    def test_erro_dentro_devolve_o_banco_principal(self):
        lab = W.Lab(W.Worker(), jobs.enqueue('t'), 60)
        main = connections['default']
        with self.assertRaises(ZeroDivisionError):
            with lab.sandbox():
                1 / 0
        self.assertIs(connections['default'], main)
