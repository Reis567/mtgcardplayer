"""OFICINA: propostas, intocaveis, foco, copia, aplicar, e os testes que ela pede ao Laboratorio."""
from decks.models import Deck, DeckVersion
from django.urls import reverse
from laboratorio import service as lab
from laboratorio.models import Experiment

from . import oficina
from .lista import Lista
from .models import locked_keys
from .tests import DoctorCase


class WorkshopTests(DoctorCase):
    def setUp(self):
        super().setUp()
        Deck.objects.filter(pk=self.deck.pk).update(is_valid=True)
        self.rival = self.make('Rival', owner=self.other)
        Deck.objects.filter(pk=self.rival.pk).update(is_valid=True)

    def propose(self, **kwargs):
        return oficina.Oficina(Lista(self.deck), **kwargs).write()

    def pairs(self, count=5):
        return [[row.out.card.id, row.card.id] for row in self.propose()[:count]]

    def workshop(self, deck=None, **query):
        return self.client.get(reverse('medico_oficina', args=[(deck or self.deck).id]), query)

    def test_propostas_tem_carta_do_deck_saindo_e_carta_nova_entrando(self):
        rows, have = self.propose(), self.names()
        self.assertGreaterEqual(len(rows), 5)
        self.assertEqual(len({row.out.name for row in rows}), len(rows))
        self.assertEqual(len({row.card.name for row in rows}), len(rows))
        for row in rows:
            self.assertIn(row.out.name, have)
            self.assertNotIn(row.card.name, have)
            self.assertFalse(set(row.card.color_identity or '') & set('R'))
            self.assertTrue(row.reason)
        self.assertEqual([(row.bet, -row.gain) for row in rows], sorted((row.bet, -row.gain) for row in rows))
        self.assertTrue(all(row.bet for row in rows if row.gain < oficina.SURE))

    def test_carta_menos_jogada_sem_motivo_e_aposta(self):
        """CASO 426: o pacote de melhorias trocava carta boa por carta menos usada so para completar 15."""
        shop = oficina.Oficina(Lista(self.deck))
        shop.write()
        worse = [row for row in shop.write() if not row.bet and shop.less_used({'record': row.record}, row.out)]
        for row in worse:
            self.assertRegex(row.reason, 'faltava|Faltava|forma de vencer|primeiros turnos|ganhou menos')
        page = self.workshop()
        self.assertEqual(page.context['sure'], sum(row['level'] != 'aposta' for row in page.context['rows']))
        self.assertNotContains(page, 'Todas as %d' % len(page.context['rows']))
        if page.context['bets']:
            self.assertContains(page, 'id="ofBets"')

    def test_troca_testada_sem_ganho_nao_volta_como_melhoria(self):
        from django.utils import timezone
        from laboratorio.evidence import tried_swaps
        from laboratorio.models import ExperimentGame
        first = next(row for row in self.propose() if not row.bet)
        test = lab.create_swap(self.deck.owner, self.deck, [self.rival], 'duel', 'bom', 'any', 60, [first.out.card.id], [[first.card.id]])
        for block in range(40):
            for arm in (0, 1):
                ExperimentGame.objects.create(experiment=test, number=block * 2 + arm, block=block, arm=arm, seconds=1, data={}, result='win' if (block + arm) % 2 else 'loss')
        self.assertEqual(tried_swaps(self.deck), [])                      # ainda jogando
        Experiment.objects.filter(pk=test.pk).update(status='done')
        tried = tried_swaps(self.deck)
        self.assertEqual([(row['tables'], row['wins'], row['wins_before'], row['better']) for row in tried], [(40, 20, 20, False)])
        again = next(row for row in self.propose(tried=tried) if row.out.name == first.out.name)
        self.assertTrue(again.bet)
        self.assertIn('Não mostrou ganho no teste', again.reason)
        self.assertContains(self.workshop(), 'Já testada, sem ganho')
        ahead = next(row for row in self.propose(tried=[{**tried[0], 'wins': 24}]) if row.out.name == first.out.name)
        self.assertEqual((ahead.bet, 'Saiu na frente' in ahead.reason), (False, True))
        good = [{**tried[0], 'better': True, 'at': timezone.now()}]
        self.assertFalse(next(row for row in self.propose(tried=good) if row.out.name == first.out.name).bet)

        # CASO 427: apagar o teste (ou o deck que o fez) nao apaga o que ele mostrou
        test.refresh_from_db()
        lab.remove(test)
        kept = tried_swaps(self.deck)
        self.assertEqual([(row['id'], row['wins'], row['wins_before'], row['out'], row['into']) for row in kept], [(None, 20, 20, tried[0]['out'], tried[0]['into'])])
        page = self.workshop()
        self.assertContains(page, 'Já testada, sem ganho')
        self.assertNotContains(page, 'Ver o teste')

    def test_deck_de_combo_nao_troca_por_forma_de_vencer(self):
        rows = oficina.Oficina(Lista(self.deck), pieces={'uma-peca'}).write()
        self.assertFalse([row for row in rows if 'forma de vencer' in row.reason])

    def test_intocavel_nao_sai_nem_da_proposta_nem_da_receita(self):
        first = self.propose()[0].out
        answer = self.post('medico_oficina_travar', {'key': first.key, 'on': True})
        self.assertEqual(answer.json(), {'on': True, 'total': 1})
        self.assertEqual(locked_keys(self.deck), {first.key})
        self.assertNotIn(first.name, [row.out.name for row in self.propose()])
        from . import receita
        made = receita.Receita(Lista(self.deck), {}, None, set(), 0, [], False, {})
        self.assertEqual(made.untouchable, {first.key})
        self.assertContains(self.workshop(), 'data-unlock="%s"' % first.key)
        self.post('medico_oficina_travar', {'key': first.key, 'on': False})
        self.assertEqual(locked_keys(self.deck), set())
        self.assertEqual(self.post('medico_oficina_travar', {'key': 'nada', 'on': True}).status_code, 400)

    def test_teto_foco_e_grupo(self):
        for row in self.propose(budget=2):
            self.assertLessEqual(row.price, 2)
        plain, focused = self.propose(), self.propose(focus='sobra')
        draws = lambda rows: sum('draw' in Lista(self.deck).plan.roles_of(row.record) for row in rows[:5])
        self.assertGreaterEqual(draws(focused), draws(plain))
        self.assertTrue(all(kind in oficina.KINDS for kind in oficina.read_group([self.rival])))

    def test_paginas_abrem(self):
        page = self.workshop()
        self.assertContains(page, 'Marcar esta troca')
        self.assertContains(page, 'id="ofApply"')
        for query in ({'ordem': 'preco', 'teto': '5'}, {'meta': '1', 'foco': 'cedo'}, {'foco': 'nada', 'teto': 'x', 'grupo': 'x'}):
            self.assertEqual(self.workshop(**query).status_code, 200)
        other = self.workshop(self.rival)
        self.assertNotContains(other, 'id="ofApply"')
        self.assertContains(self.page(), reverse('medico_oficina', args=[self.deck.id]))

    def test_aplicar_guarda_a_lista_de_antes_e_copia_nao_mexe(self):
        before, pairs = self.names(), self.pairs()
        answer = self.post('medico_oficina_copiar', {'changes': pairs}).json()
        self.assertIn('5 mudanças', answer['name'])
        self.assertEqual(self.names(), before)
        copy = Deck.objects.get(name=answer['name'])
        self.assertEqual(sum(self.names(copy).values()), sum(before.values()))
        self.assertEqual(len(set(before) - set(self.names(copy))), 5)
        done = self.post('medico_trocar', {'swaps': [{'out': out, 'in': into, 'qty': 1} for out, into in pairs]})
        self.assertEqual(done.status_code, 200)
        self.assertEqual(self.names(), self.names(copy))
        self.assertEqual(DeckVersion.objects.filter(deck=self.deck).count(), 1)

    def test_so_o_dono_mexe(self):
        pairs = self.pairs(2)
        for name in ('medico_oficina_copiar', 'medico_oficina_travar'):
            self.assertEqual(self.post(name, {'changes': pairs, 'key': 'x', 'on': True}, self.rival).status_code, 403)

    def test_os_quatro_testes_e_levar_a_lista(self):
        pairs, foes = self.pairs(5), [str(self.rival.id)]
        kinds = []
        for body in ({'what': 'mesao', 'sizes': [2, 4, 5], 'games': 40}, {'what': 'grupo', 'sizes': [2, 5], 'games': 60},
                     {'what': 'evoluir', 'games': 120}, {'what': 'caminhos', 'games': 40, 'changes': []}):
            answer = self.post('medico_oficina_testar', {'changes': pairs, 'foes': foes, 'level': 'medio', **body})
            self.assertEqual(answer.status_code, 200, answer.content)
            made = Experiment.objects.get(pk=answer.json()['url'].strip('/').split('/')[-1])
            kinds.append(made.kind)
            lab.stop(made)
        self.assertEqual(kinds, ['versions', 'swap', 'combo', 'versions'])
        self.assertEqual([entry['name'] for entry in made.lists['versions']], ['Lista de agora', 'Agressiva', 'Controle', 'Combo'])
        for entry in made.lists['versions'][1:]:
            self.assertEqual(sum(count for _, count in entry['cards']), 99)
        table = Experiment.objects.get(kind='versions', plan__title__startswith='Lista de agora')
        take = reverse('medico_oficina_levar', args=[table.pk, 3])
        send = lambda how: self.client.post(take, {'how': how}, content_type='application/json')
        copy = Deck.objects.get(pk=send('copiar').json()['url'].strip('/').split('/')[-1])
        self.assertEqual(copy.name, 'Superamigos (com 5 mudanças)')
        self.assertEqual(send('aplicar').status_code, 200)
        self.assertEqual(self.names(), self.names(copy))
        self.assertEqual(send('aplicar').status_code, 409)          # o deck ja nao e o do teste

    def test_pedido_torto(self):
        pairs = self.pairs(2)
        for body in ({}, {'what': 'mesao'}, {'what': 'mesao', 'changes': [pairs[0], pairs[0]], 'sizes': [1], 'games': 40},
                     {'what': 'grupo', 'changes': pairs, 'sizes': [1], 'games': 60, 'foes': []}, {'what': 'nada', 'changes': pairs, 'foes': [str(self.rival.id)]}):
            self.assertEqual(self.post('medico_oficina_testar', body).status_code, 400, body)

    def test_segunda_rodada_e_as_tres_no_mesmo_teste(self):
        """CASO 427: melhorar a copia ja melhorada, e por as tres listas para jogar juntas."""
        from . import rodadas
        locked = self.propose()[-1].out.key
        self.post('medico_oficina_travar', {'key': locked, 'on': True})
        first = [row for row in self.propose()][:4]
        answer = self.post('medico_oficina_copiar', {'changes': [[row.out.card.id, row.card.id] for row in first]}).json()
        self.assertIn('?nova=1', answer['url'])
        two = Deck.objects.get(name=answer['name'])
        self.assertEqual(locked_keys(two), {locked})
        page = self.client.get(answer['url'])
        self.assertContains(page, 'Cópia criada. Quer mais uma rodada?')
        more = page.context['rows']
        self.assertGreater(len(more), 5)                                     # mais uma rodada tem o que oferecer
        came, gone = {row.card.name.split(' // ')[0] for row in first}, {row.out.short for row in first}
        self.assertFalse(came & {row['out']['name'] for row in more})        # nao tira o que acabou de entrar
        self.assertFalse(gone & {row['in']['name'] for row in more})         # nem traz de volta o que saiu
        send = lambda name, body, deck: self.client.post(reverse(name, args=[deck.id]), body, content_type='application/json')
        answer = send('medico_oficina_copiar', {'changes': [[row['out']['id'], row['in']['id']] for row in more[:3]]}, two).json()
        three = Deck.objects.get(name=answer['name'])
        self.assertRegex(three.name, r'\(rodada 2, mais \d mudança')
        self.assertFalse('mudanças) (' in three.name)
        for deck in (self.deck, two, three):
            rows = rodadas.family(deck)
            self.assertEqual([(row['label'], row['deck'].pk, row['picked']) for row in rows],
                             [('Original', self.deck.pk, True), ('1ª rodada', two.pk, True), ('2ª rodada', three.pk, True)])
        Deck.objects.filter(pk__in=(two.pk, three.pk)).update(is_valid=True)
        body = {'what': 'rodadas', 'decks': [str(deck.pk) for deck in (three, self.deck, two)], 'foes': [str(self.rival.pk)], 'games': 60, 'level': 'bom'}
        url = send('medico_oficina_testar', body, three).json()['url']
        test = Experiment.objects.get(pk=url.strip('/').split('/')[-1])
        self.assertEqual(([arm['name'] for arm in test.plan['arms']], test.games_total, test.deck_id), (['Original', '1ª rodada', '2ª rodada'], 180, self.deck.pk))
        names = lambda deck: sorted(pk for pk, count in deck.cards.values_list('card_id', 'quantity') for _ in range(count))
        for number, _name, entry in lab.variants(test):                      # cada braco e exatamente a lista do deck
            self.assertEqual(sorted(pk for pk, count in entry['cards'] for _ in range(count)), names((two, three)[number - 1]))
        one, both = [arm['swap'] for arm in test.plan['arms'][1:]]
        self.assertTrue(all(both.get(place) == card for place, card in one.items() if card in both.values()))
        page = self.client.get(url)
        self.assertContains(page, three.name)
        self.assertContains(page, 'Entraram na 2ª rodada')
        together = send('medico_oficina_testar', {**body, 'table': True, 'games': 40}, two).json()['url']
        test = Experiment.objects.get(pk=together.strip('/').split('/')[-1])
        self.assertEqual((test.kind, test.mode, test.plan['names']), ('versions', 'trio', ['Original', '1ª rodada', '2ª rodada']))
        self.assertEqual(self.client.get(together).status_code, 200)
        self.assertEqual(send('medico_oficina_testar', {**body, 'decks': [str(two.pk)]}, two).status_code, 400)
        # CASO 432: apagar a rodada do meio nao solta a ultima do original, e ela passa a contar as trocas das duas
        names = lambda deck: {row.card.name for row in deck.cards.select_related('card')}
        two.remove()
        self.assertEqual([(row['label'], row['deck'].pk) for row in rodadas.family(self.deck)], [('Original', self.deck.pk), ('2ª rodada', three.pk)])
        kept = rodadas.behind(three)[0]
        self.assertEqual((set(kept.gone), set(kept.came)), (names(self.deck) - names(three), names(three) - names(self.deck)))
        self.assertEqual(self.client.get(together).status_code, 200)

    def test_direcoes_montam_pacotes_diferentes_e_o_que_perdeu_nao_volta(self):
        """CASO 428: a sugestao sai de partidas: tres versoes do deck, cada uma para um lado, nas mesmas mesas."""
        from . import oficina_views
        packs = oficina_views.packs_for(self.deck)
        self.assertTrue(1 <= len(packs) <= 3, packs)
        have = self.names()
        for _name, _about, rows in packs:
            self.assertTrue(oficina.PACK_LEAST <= len(rows) <= oficina.PACK)
            self.assertFalse({row.card.name for row in rows} & set(have))
        foes = [str(self.rival.pk)]
        answer = self.post('medico_oficina_testar', {'what': 'direcoes', 'games': 30, 'foes': foes})
        self.assertEqual(answer.status_code, 200, answer.content)
        made = Experiment.objects.get()
        self.assertEqual((made.kind, made.plan['blocks'], [arm['name'] for arm in made.plan['arms']]), ('swap', 30, ['Lista de agora'] + [row[0] for row in packs]))
        for arm, (_name, _about, rows) in zip(made.plan['arms'][1:], packs):
            self.assertEqual(set(arm['swap'].values()), {row.card.pk for row in rows})
        page = self.client.get(answer.json()['url'])
        self.assertContains(page, '%s: entra' % packs[0][0])
        self.assertEqual(self.post('medico_oficina_testar', {'what': 'direcoes', 'games': 31, 'foes': foes}).status_code, 400)
        self.assertEqual(self.post('medico_oficina_testar', {'what': 'direcoes', 'games': 30, 'foes': []}).status_code, 400)
        first = packs[0][2][0]
        lost = [{'out': [first.out.card.name], 'into': [first.card.name], 'wins': 4, 'wins_before': 9, 'tables': 30, 'better': False, 'id': None, 'at': made.created_at}]
        again = oficina.directions(Lista(self.deck), tried=lost)
        self.assertNotIn(first.card.name, [row.card.name for _name, _about, rows in again for row in rows])

    def test_receita_do_medico_respeita_o_teste(self):
        from django.utils import timezone

        from . import receita
        write = lambda tried=(): [row for group in receita.Receita(Lista(self.deck), {}, None, set(), 0, [], False, {}, tried).write()['groups'] if group['id'] == 'troca' for row in group['rows']]
        rows = write()
        self.assertTrue(rows)
        out, into = rows[0]['out'].name, rows[0]['card'].name
        test = {'out': [out], 'into': [into], 'wins': 5, 'wins_before': 8, 'tables': 40, 'better': False, 'id': None, 'at': timezone.now()}
        self.assertNotIn((out, into), [(row['out'].name, row['card'].name) for row in write([test])])
        kept = next(row for row in write([{**test, 'wins': 15, 'better': True}]) if (row['out'].name, row['card'].name) == (out, into))
        self.assertEqual(kept['test']['wins'], 15)

    def test_as_partidas_mandam_na_rodada_nova(self):
        """CASO 432: a carta que nunca sai da mao sai do deck, e a que foi tirada e ia bem pode voltar."""
        first = self.propose()
        leaves, enters = first[0].out, first[0].card
        fact = {'came': 60, 'wins': 12, 'expected': 15.0, 'played': 0.1, 'stuck': 0.6, 'edge': 0.0, 'sign': 'parada'}
        shop = oficina.Oficina(Lista(self.deck), past={'played': 0.8, 'cards': {}})
        shop.write()
        idle = next(item for item in shop.lista.spells if not shop.stays(item) and item.qty == 1 and item.name not in {row.out.name for row in first}
                    and oficina.how_bot(item.card)[0] != 'none')
        rows = self.propose(past={'played': 0.8, 'cards': {idle.name: fact}})
        row = next(row for row in rows if row.out.name == idle.name)
        self.assertIn('ficou parada: em 60 partidas em que veio, saiu da mão só 10% das vezes, e a média do deck é 80%', row.reason)
        # A que saiu numa rodada nao volta, a nao ser que o deck ganhasse mais com ela
        gone = {enters.name.split(' // ')[0].lower()}
        self.assertNotIn(enters.name, [row.card.name for row in self.propose(settled=((), gone))])
        good = {**fact, 'wins': 25, 'played': 0.9, 'stuck': 0.0, 'edge': 0.17, 'sign': 'boa'}
        back = next(row for row in self.propose(settled=((), gone), past={'played': 0.8, 'cards': {enters.name: good}}) if row.card.name == enters.name)
        self.assertIn('o deck ganhou 25 de 60, e o normal seriam 15', back.reason)
        # E a que entrou numa rodada so fica protegida enquanto as partidas nao disserem que vai mal
        came = {leaves.short.lower()}
        self.assertNotIn(leaves.name, [row.out.name for row in self.propose(settled=(came, ()))])
        self.assertIn(leaves.name, [row.out.name for row in self.propose(settled=(came, ()), past={'played': 0.8, 'cards': {leaves.name: {**fact, 'sign': 'ruim'}}})])

    def test_terreno_troca_por_terreno(self):
        from cards import synergy as S
        shop = oficina.Oficina(Lista(self.deck))
        rows = shop.write()
        lands = [row for row in rows if row.record[S.R_FLAGS] & S.F_LAND]
        self.assertLessEqual(len(lands), oficina.LAND_SWAPS)
        self.assertLessEqual(len(rows), oficina.MOST)
        for row in lands:
            self.assertTrue(row.out.land)
            self.assertIn('Terreno por terreno', row.reason)
            self.assertNotIn(row.card.name, self.names())
        self.assertFalse([row for row in rows if row.out.land and not row.record[S.R_FLAGS] & S.F_LAND])
