"""LABORATORIO: pedir, jogar de verdade (bots, no banco a parte), parar, continuar, comparar e as paginas."""
from collections import Counter
from unittest import mock

from django.urls import reverse
from django.utils import timezone

from accounts.models import PlayerProfile
from decks.models import Deck, DeckCard
from game.models import Game
from laboratorio import jobs, lists, report, service, trabalhos, worker as W
from laboratorio.models import Experiment, ExperimentGame, Job
from lobby.models import Lobby

from .test_fila import FilaBase, make_card


class LabBase(FilaBase):
    def setUp(self):
        super().setUp()
        self.forest = make_card('Forest', 'Basic Land — Forest', '', 0, None, None, '({T}: Add {G}.)', '')
        self.bears = [make_card('Urso %02d' % n, cmc=2, cost='{1}{G}', power='3', toughness='2') for n in range(24)]
        self.odd = make_card('Carta Estranha', 'Sorcery', '{G}', 1, None, None, 'Do something nobody has ever read before.')
        self.decks = [self.make_deck(owner, 'Deck %d' % n) for n, owner in enumerate(
            (self.ana, self.beto, self.beto, self.beto, self.ana))]

    def make_deck(self, owner, name, extra=()):
        boss = make_card('Chefe de %s' % name, 'Legendary Creature — Bear', '{2}{G}', 3, '4', '4')
        deck = Deck.objects.create(owner=owner, name=name, commander=boss, color_identity='G', is_valid=True)
        DeckCard.objects.create(deck=deck, card=self.forest, quantity=16)
        for bear in self.bears:
            DeckCard.objects.create(deck=deck, card=bear)
        for card in extra:
            DeckCard.objects.create(deck=deck, card=card)
        return deck

    def ask(self, games=20, mode='duel', foes=None, player=None, deck=None, level='medio'):
        return service.create(player or self.ana, deck or self.decks[0], foes or self.decks[1:4], mode, level, games)

    def fake(self, experiment, results, start=0, **data):
        """Grava partidas ja prontas, sem simular."""
        base = {'turn': 8, 'began': True, 'mull': 0, 'hand': 3, 'hand_size': 7, 'lands': [1, 2, 3, 4], 'seen': [8, 9, 10, 11],
                'seen_lands': [3, 3, 4, 4], 'cards': {str(self.bears[0].pk): [1, 1, 0]}, 'cmd': 4, 'end': 'vitoria', 'fell': {}}
        ExperimentGame.objects.bulk_create([ExperimentGame(
            experiment=experiment, number=start + n, result=result, seconds=5,
            data={**base, 'foes': lists.seating(experiment, start + n)[1], **data}) for n, result in enumerate(results)])

    def finished(self, results, **kwargs):
        made = self.ask()
        self.fake(made, results, **kwargs)
        Experiment.objects.filter(pk=made.pk).update(status='done')
        made.refresh_from_db()
        return made


class SimularTests(LabBase):
    def test_partida_de_verdade_de_ponta_a_ponta(self):
        """Duelo e mesa de quatro, jogados pelos bots: so a linha do resultado chega ao banco principal."""
        for mode, foes in (('duel', 1), ('table', 3)):
            made = self.ask(mode=mode)
            Experiment.objects.filter(pk=made.pk).update(games_total=2)
            self.drain()
            made.refresh_from_db()
            self.assertEqual((made.status, made.job.status), ('done', 'done'))
            games = list(made.games.all())
            self.assertEqual([game.number for game in games], [0, 1])
            for game in games:
                self.assertIn(game.result, ('win', 'loss'))
                self.assertEqual(len(game.data['foes']), foes)
                self.assertGreater(game.data['turn'], 1)
                self.assertTrue(game.data['cards'])
                self.assertTrue(game.data['fell'] if game.result == 'win' else game.data['how'])
        self.assertFalse(Game.objects.exists())
        self.assertFalse(Lobby.objects.exists())
        self.assertEqual(PlayerProfile.objects.count(), 2)     # nem perfis de bot, nem dono de mentira

    def test_cada_adversario_aparece_igual_e_o_assento_reveza(self):
        duel, table = self.ask(), self.ask(mode='table', foes=self.decks[1:5], games=40)
        met, seats = Counter(), Counter()
        for number in range(20):
            seat, foes = lists.seating(duel, number)
            met[foes[0]] += 1
            seats[seat] += 1
        self.assertLessEqual(max(met.values()) - min(met.values()), 1)
        self.assertLessEqual(abs(seats[0] - seats[1]), 3)
        met, seats = Counter(), Counter()
        for number in range(40):
            seat, foes = lists.seating(table, number)
            self.assertEqual(len(set(foes)), 3)
            self.assertEqual((seat, foes), lists.seating(table, number))
            met.update(foes)
            seats[seat] += 1
        self.assertLessEqual(max(met.values()) - min(met.values()), 1)
        self.assertEqual(set(seats.values()), {10})

    def test_editar_o_deck_depois_nao_muda_o_teste(self):
        made = self.ask()
        self.decks[0].all_cards.filter(card=self.bears[0]).delete()
        self.decks[1].delete()
        made.refresh_from_db()
        self.assertIn([self.bears[0].pk, 1], made.lists['deck']['cards'])
        Experiment.objects.filter(pk=made.pk).update(games_total=1)
        self.drain()
        self.assertEqual(made.games.count(), 1)

    def test_partida_que_derruba_o_trabalhador_e_pulada(self):
        made = self.ask()
        Experiment.objects.filter(pk=made.pk).update(games_total=1)
        Job.objects.filter(pk=made.job_id).update(attempts=2)
        self.drain()
        made.refresh_from_db()
        self.assertEqual((made.status, made.games.get().result, made.games.get().data['end']), ('done', 'none', 'falha'))

    def test_partida_demorada_vira_sem_vencedor(self):
        made = self.ask()
        Experiment.objects.filter(pk=made.pk).update(games_total=1)
        with mock.patch.object(W.Lab, 'beat', side_effect=jobs.TimeLimit()):
            self.drain()
        game = made.games.get()
        self.assertEqual((game.result, game.data['end']), ('none', 'tempo'))


class ConfrontoTests(LabBase):
    def match(self, results, best_of=3, first=0):
        """Roda o tratador com jogos combinados; devolve (resultado, quem comecou cada jogo)."""
        from engine.bot import sim
        left = list(results)

        def play(levels, decks, **options):
            options['on_step'](None)
            return {'winner': left.pop(0), 'turns': 9, 'ended': 'vitoria', 'error': ''}
        job = jobs.enqueue('limited_match', {'best_of': best_of, 'first': first, 'levels': ['bom', 'bom'], 'seed': 7,
                                             'decks': [str(deck.pk) for deck in self.decks[:2]]}, priority=10)
        with mock.patch.object(sim, 'play_limited', side_effect=play, create=True):
            self.drain()
        job.refresh_from_db()
        self.assertEqual(job.status, 'done', job.error)
        self.assertFalse(left)
        return [game['winner'] for game in job.result['games']], [game['first'] for game in job.result['games']]

    def test_melhor_de_tres(self):
        self.assertEqual(self.match([0, 0]), ([0, 0], [0, 1]))                  # quem perdeu comeca
        self.assertEqual(self.match([0, 1, 1]), ([0, 1, 1], [0, 1, 0]))
        self.assertEqual(self.match([None, 1, None, 1], first=1), ([None, 1, None, 1], [1, 1, 0, 0]))
        self.assertEqual(self.match([None] * 5), ([None] * 5, [0] * 5))         # nunca passa de best_of + 2

    def test_jogo_unico(self):
        self.assertEqual(self.match([1], best_of=1), ([1], [0]))

    def test_de_verdade(self):
        """So roda com a frente mesa-limitada juntada."""
        from engine.bot import sim
        if not hasattr(sim, 'play_limited'):
            self.skipTest('sem a mesa-limitada')
        from decks.limited import save_limited_deck
        cards = [(self.forest, 17)] + [(bear, 1) for bear in self.bears[:23]]
        made = [save_limited_deck(owner, 'Draft', cards, []) for owner in (self.ana, self.beto)]
        job = jobs.enqueue('limited_match', {'best_of': 3, 'first': 1, 'levels': ['medio', 'medio'], 'seed': 7,
                                             'decks': [str(deck.pk) for deck in made]})
        self.drain()
        job.refresh_from_db()
        self.assertEqual(job.status, 'done', job.error)
        won = [game['winner'] for game in job.result['games']]
        self.assertEqual(max(won.count(0), won.count(1)), 2)
        self.assertEqual(job.result['games'][0]['first'], 1)
        self.assertFalse(Game.objects.exists())


class PedirTests(LabBase):
    def test_dois_cliques_fazem_um_teste_so(self):
        self.assertEqual(self.ask().pk, self.ask().pk)
        self.assertEqual(Job.objects.count(), 1)

    def test_limites(self):
        with self.assertRaisesMessage(service.LabError, 'pelo menos um'):
            self.ask(foes=[self.decks[0]])
        with self.assertRaisesMessage(service.LabError, 'três adversários'):
            self.ask(mode='table', foes=self.decks[1:3])
        for wrong in ({'games': 7}, {'level': 'mestre'}, {'mode': 'x'}):
            with self.assertRaises(service.LabError):
                self.ask(**wrong)
        for games in (20, 40, 80):
            self.ask(games=games)
        with self.assertRaisesMessage(service.LabError, 'em andamento'):
            self.ask(games=160)
        self.ask(player=self.beto, games=160)      # o limite e por pessoa

    def test_deck_arquivado_invalido_ou_de_bot_fica_de_fora(self):
        Deck.objects.filter(pk=self.decks[1].pk).update(is_archived=True)
        Deck.objects.filter(pk=self.decks[2].pk).update(is_valid=False)
        PlayerProfile.objects.filter(pk=self.beto.pk).update(is_bot=True)
        self.assertEqual(set(lists.usable_decks()), {self.decks[0], self.decks[4]})

    def test_parar_e_continuar_de_onde_estava(self):
        made = self.ask()
        self.fake(made, ['win'] * 5)
        old = made.job
        self.assertTrue(service.stop(made))
        self.assertFalse(service.stop(made))
        old.refresh_from_db()
        self.assertEqual(old.status, 'cancelled')
        self.assertFalse(W.Worker().run_one())
        made.refresh_from_db()
        self.assertTrue(service.resume(made))
        made.refresh_from_db()
        self.assertFalse(service.resume(made))
        played = []

        def play(row, number, lab):
            played.append(number)
            return {'result': 'loss', 'data': {'foes': [0]}, 'seconds': 1}
        with mock.patch.object(trabalhos, 'play_experiment_game', side_effect=play):
            self.drain()
        made.refresh_from_db()
        self.assertEqual((made.status, played), ('done', list(range(5, 20))))

    def test_trabalho_antigo_nao_joga_depois_de_continuar(self):
        made = self.ask()
        old = made.job
        service.stop(made)
        made.refresh_from_db()
        service.resume(made)
        Job.objects.exclude(pk=old.pk).update(status='done')
        Job.objects.filter(pk=old.pk).update(status='queued', cancel_requested=False)
        self.drain()
        old.refresh_from_db()
        self.assertEqual((old.status, made.games.count()), ('cancelled', 0))

    def test_apagar_no_meio_da_partida(self):
        self.ask()

        def play(row, number, lab):
            Experiment.objects.filter(pk=row.pk).delete()
            return {'result': 'win', 'data': {}, 'seconds': 1}
        with mock.patch.object(trabalhos, 'play_experiment_game', side_effect=play):
            self.drain()
        self.assertFalse(ExperimentGame.objects.exists())

    def test_guarda_so_os_ultimos(self):
        with mock.patch.object(service, 'KEEP', 2):
            for _ in range(4):
                Experiment.objects.filter(pk=self.ask().pk).update(status='done')
            self.ask(games=40)
        self.assertEqual(Experiment.objects.filter(status='done').count(), 2)


class RelatorioTests(LabBase):
    def test_poucas_partidas_nunca_concluem(self):
        out = report.build(self.finished(['win'] * 14))
        self.assertTrue(out['early'])
        self.assertEqual(out['overall']['verdict'], '')

    def test_parcial_nao_conclui_nem_com_goleada(self):
        made = self.ask()
        self.fake(made, ['win'] * 20)
        out = report.build(made)
        self.assertEqual((out['overall']['verdict'], [foe['verdict'] for foe in out['foes']]), ('', [''] * 3))
        self.assertEqual(out['cards']['helped'], [])

    def test_goleada_conclui_e_equilibrio_nao(self):
        self.assertEqual(report.build(self.finished(['win'] * 19 + ['loss']))['overall']['verdict'], 'above')
        self.assertEqual(report.build(self.finished(['win', 'loss'] * 10))['overall']['verdict'], '')

    def test_sem_vencedor_fica_fora_da_taxa(self):
        out = report.build(self.finished(['win'] * 6 + ['none'] * 14))
        self.assertEqual((out['decided'], out['undecided'], out['many_undecided'], out['overall']['games']), (6, 14, True, 6))

    def test_terrenos(self):
        made = self.ask()
        self.fake(made, ['win'] * 3, lands=[1, 2, 2, 2])
        self.fake(made, ['win'] * 7, start=3, lands=[1, 2, 3, 4], seen=[8] * 7 + [15], seen_lands=[3] * 7 + [9])
        mana = report.build(made)['mana']
        self.assertEqual((mana['screw']['wins'], mana['screw']['games'], mana['flood']['wins'], mana['flood']['games']), (3, 10, 7, 7))

    def test_o_que_o_bot_nao_joga_aparece_e_sai_da_conta(self):
        deck = self.make_deck(self.ana, 'Com estranha', extra=[self.odd])
        made = self.ask(deck=deck)
        bot = made.lists['deck']['bot']
        self.assertEqual((bot['total'], bot['none'], bot['cannot'][0][0]), (26, 1, 'Carta Estranha'))
        self.fake(made, ['loss'] * 10, cards={str(self.odd.pk): [1, 0, 1]})
        self.fake(made, ['win'] * 10, start=10, cards={str(self.bears[1].pk): [1, 1, 0]})
        Experiment.objects.filter(pk=made.pk).update(status='done')
        made.refresh_from_db()
        out = report.build(made)
        self.assertNotIn('Carta Estranha', [row['name'] for row in out['cards']['rows'] + out['stuck']['rows']])
        self.assertIn('Urso 01', [row['name'] for row in out['cards']['rows']])

    def test_confianca(self):
        self.assertEqual(lists.trust({'total': 60, 'full': 58, 'part': 2, 'none': 0}), 'ok')
        self.assertEqual(lists.trust({'total': 60, 'full': 34, 'part': 22, 'none': 4}), 'fair')
        self.assertEqual(lists.trust({'total': 60, 'full': 10, 'part': 40, 'none': 10}), 'low')

    def test_comparar_versoes(self):
        first = self.finished(['win'] * 4 + ['loss'] * 16)
        self.decks[0].all_cards.filter(card=self.bears[0]).delete()
        DeckCard.objects.create(deck=self.decks[0], card=self.odd)
        second = service.retest(self.beto, first, self.decks[0])
        self.assertEqual((second.owner, second.seed, second.lists['opponents']), (self.beto, first.seed, first.lists['opponents']))
        self.fake(second, ['win'] * 18 + ['loss'] * 2)
        self.assertEqual(report.compare(first, second)['verdict'], '')       # ainda nao terminou
        Experiment.objects.filter(pk=second.pk).update(status='done')
        second.refresh_from_db()
        out = report.compare(first, second)
        self.assertEqual((out['verdict'], out['came'], out['left']), ('above', [['Carta Estranha', 1]], [['Urso 00', 1]]))
        running = self.ask()
        with self.assertRaises(service.LabError):
            service.retest(self.ana, running, self.decks[0])


class PaginasTests(LabBase):
    def setUp(self):
        super().setUp()
        self.enter(self.ana)

    def enter(self, player):
        session = self.client.session
        session.update({'table_access': True, 'player_id': str(player.pk), 'pin_ok': str(player.pk)})
        session.save()

    def form(self, **changes):
        return {'deck': str(self.decks[0].pk), 'foes': [str(deck.pk) for deck in self.decks[1:4]], 'mode': 'duel', 'level': 'bom',
                'games': '20', **changes}

    def test_pedir_pela_pagina(self):
        self.assertContains(self.client.get(reverse('lab')), 'fica na fila e começa sozinho')
        answer = self.client.post(reverse('lab'), self.form())
        made = Experiment.objects.get()
        self.assertRedirects(answer, reverse('lab_experiment', args=[made.pk]))
        page = self.client.get(reverse('lab_experiment', args=[made.pk]))
        self.assertContains(page, 'está parado agora')
        self.assertContains(page, 'Não entram no histórico')

    def test_pedido_errado_volta_com_o_motivo(self):
        for wrong, text in (({'deck': 'x'}, 'Escolha o deck'), ({'foes': []}, 'pelo menos um'), ({'games': '9' * 50}, 'opções da tela'),
                            ({'mode': 'table', 'foes': [str(self.decks[1].pk)]}, 'três adversários')):
            answer = self.client.post(reverse('lab'), self.form(**wrong))
            self.assertContains(answer, text, status_code=400)
        self.assertFalse(Experiment.objects.exists())

    def test_teste_que_terminou_com_poucas_partidas_nao_promete_mais(self):
        """Acabou com 14 vencedores: nem percentual solto, nem 'ate agora'. Com 19 (uma sem vencedor) ja conclui."""
        few = self.finished(['win'] * 14 + ['none'] * 6)
        page = self.client.get(reverse('lab_experiment', args=[few.pk]))
        self.assertContains(page, 'É pouco para concluir')
        self.assertNotContains(page, 'até agora')
        self.assertNotContains(page, 'Leva vantagem')
        self.assertContains(self.client.get(reverse('lab')), '14 de 14, pouco para concluir')
        most = self.finished(['win'] * 18 + ['loss'] + ['none'])
        self.assertContains(self.client.get(reverse('lab_experiment', args=[most.pk])), 'ganha mais do que perde')

    def test_ao_vivo_so_manda_o_que_mudou(self):
        made = self.ask()
        url = reverse('lab_live', args=[made.pk])
        first = self.client.get(url).json()
        self.assertIn('html', first)
        self.assertNotIn('html', self.client.get(url, {'rev': first['rev']}).json())
        self.fake(made, ['win'])
        second = self.client.get(url, {'rev': first['rev']}).json()
        self.assertIn('Ainda é cedo', second['html'])
        made.delete()
        self.assertEqual(self.client.get(url).status_code, 404)

    def test_so_o_dono_mexe_e_qualquer_um_ve(self):
        made = self.ask()
        self.enter(self.beto)
        self.assertEqual(self.client.get(reverse('lab_experiment', args=[made.pk])).status_code, 200)
        for action in ('parar', 'continuar', 'apagar'):
            self.client.post(reverse('lab_action', args=[made.pk, action]))
        made.refresh_from_db()
        self.assertEqual(made.status, 'queued')
        self.assertEqual(self.client.post(reverse('lab_action', args=[made.pk, 'outra'])).status_code, 404)
        self.assertEqual(self.client.get(reverse('lab_action', args=[made.pk, 'apagar'])).status_code, 405)
        self.enter(self.ana)
        self.client.post(reverse('lab_action', args=[made.pk, 'parar']))
        made.refresh_from_db()
        self.assertEqual(made.status, 'cancelled')
        self.assertRedirects(self.client.post(reverse('lab_action', args=[made.pk, 'apagar'])), reverse('lab'))
        self.assertFalse(Experiment.objects.exists())

    def test_nova_versao_pela_pagina(self):
        made = self.ask()
        self.fake(made, ['win', 'loss'] * 10, fell={'0': 'combate'}, how='combate')
        Experiment.objects.filter(pk=made.pk).update(status='done', finished_at=timezone.now())
        self.assertContains(self.client.get(reverse('lab_experiment', args=[made.pk])), 'Não dá para dizer')
        self.client.post(reverse('lab_action', args=[made.pk, 'versao']), {'deck': str(self.decks[0].pk)})
        second = Experiment.objects.exclude(pk=made.pk).get()
        self.assertEqual(second.baseline_id, made.pk)
        self.assertContains(self.client.get(reverse('lab_experiment', args=[second.pk])), 'Comparação com a versão anterior')

    def test_nome_de_deck_com_html_sai_escapado(self):
        Deck.objects.filter(pk=self.decks[1].pk).update(name='<img src=x onerror=alert(1)>')
        self.decks[1].refresh_from_db()
        made = self.ask()
        self.fake(made, ['win'] * 3)
        page = self.client.get(reverse('lab_experiment', args=[made.pk])).content.decode()
        self.assertNotIn('<img src=x', page)
        self.assertIn('&lt;img src=x', page)

    def test_sem_acesso_nao_entra(self):
        self.client.logout()
        self.assertEqual(self.client.get(reverse('lab')).status_code, 302)
