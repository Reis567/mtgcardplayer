"""LABORATORIO: a pagina de comparar decks inteiros, ja escolhidos (escolha.py, views.CompareView)."""
import uuid

from django.template import Context, Template
from django.urls import reverse

from decks.models import Deck, DeckCard
from laboratorio import escolha, service
from laboratorio.lists import usable_decks
from laboratorio.models import Experiment

from .test_fila import make_card
from .test_laboratorio import LabBase


class CompararDecksTests(LabBase):
    def setUp(self):
        super().setUp()
        self.others = [make_card('Lobo %02d' % n, cmc=2, cost='{1}{G}', power='2', toughness='3') for n in range(24)]
        self.url = reverse('lab_compare')
        session = self.client.session
        session.update({'table_access': True, 'player_id': str(self.ana.pk), 'pin_ok': str(self.ana.pk)})
        session.save()

    def copy_of(self, deck, name, changed, owner=None):
        made = Deck.objects.create(owner=owner or deck.owner, name=name, commander=deck.commander, color_identity='G', is_valid=True)
        DeckCard.objects.create(deck=made, card=self.forest, quantity=16)
        for card in self.others[:changed] + self.bears[changed:]:
            DeckCard.objects.create(deck=made, card=card)
        return made

    def ask_for(self, deck, others, **form):
        return self.client.post(self.url, {'deck': deck.pk, 'com': [other.pk for other in others], 'how': 'iguais', 'against': 'grupo', 'level': 'medio', 'size': '0', **form},
                                HTTP_X_REQUESTED_WITH='XMLHttpRequest')

    def test_grupos_e_atalhos(self):
        near, far = self.copy_of(self.decks[0], 'Copia', 5), self.copy_of(self.decks[0], 'Outra ideia', 24, self.beto)
        groups = {row['key']: row for row in escolha.groups(self.decks[0], list(usable_decks()), self.ana)}
        self.assertEqual([row[0].pk for row in groups['base']['rows']], [near.pk])
        self.assertEqual(groups['base']['rows'][0][1], 'muda 5 cartas')
        self.assertEqual([row[0].pk for row in groups['comandante']['rows']], [far.pk])
        self.assertEqual(groups['base']['pick'], [self.decks[0].pk, near.pk])
        self.assertEqual(groups['comandante']['pick'], [self.decks[0].pk, near.pk, far.pk])
        self.assertEqual(len(groups['grupo']['pick']), 4)
        self.assertNotIn(near.pk, [row[0].pk for row in groups['grupo']['rows']])

    def test_pagina_chega_com_a_copia_marcada(self):
        near = self.copy_of(self.decks[0], 'Copia', 5)
        page = self.client.get(self.url, {'deck': self.decks[0].pk})
        self.assertContains(page, 'value="%s" checked' % near.pk)
        self.assertNotContains(page, 'value="%s" checked' % self.decks[1].pk)
        alone = self.client.get(self.url, {'deck': self.decks[2].pk})          # sem parente: tres do grupo
        self.assertEqual(alone.content.decode().count('name="com"') - alone.content.decode().count('" checked><span class="lb-deck-art"'),
                         alone.content.decode().count('name="com"') - 3)
        picked = self.client.get(self.url, {'deck': self.decks[0].pk, 'com': self.decks[3].pk})
        self.assertContains(picked, 'value="%s" checked' % self.decks[3].pk)
        self.assertNotContains(picked, 'value="%s" checked' % near.pk)
        self.assertEqual(self.client.get(self.url, {'deck': 'nada'}).status_code, 200)

    def test_versoes_jogam_as_mesmas_mesas(self):
        near = self.copy_of(self.decks[0], 'Copia', 5)
        far = self.copy_of(self.decks[0], 'Copia', 9)
        answer = self.ask_for(self.decks[0], [near, far])
        self.assertEqual(answer.status_code, 200, answer.content)
        made = Experiment.objects.get()
        self.assertEqual((made.kind, made.mode, made.plan['blocks']), ('swap', 'table', 30))
        self.assertEqual([arm['name'] for arm in made.plan['arms']], ['Deck 0', 'Copia', 'Copia (%s)' % self.ana.nickname])
        self.assertEqual({foe['name'] for foe in made.lists['opponents']}, {'Deck 1', 'Deck 2', 'Deck 3', 'Deck 4'})
        self.assertEqual(self.client.get(answer.json()['url']).status_code, 200)

    def test_comandantes_diferentes(self):
        self.assertIn('comandantes diferentes', self.ask_for(self.decks[0], [self.decks[1]]).json()['error'])
        self.assertEqual(self.ask_for(self.decks[0], self.decks[1:3], how='mesa').status_code, 200)
        self.assertEqual(self.ask_for(self.decks[0], self.decks[1:4], how='duplas').status_code, 200)
        self.assertEqual({(row.kind, row.mode, row.games_total) for row in Experiment.objects.all()}, {('versions', 'trio', 40), ('matrix', 'duel', 24)})
        made = Experiment.objects.get(kind='versions')
        Experiment.objects.filter(pk=made.pk).update(games_total=2)
        Experiment.objects.filter(kind='matrix').update(status='cancelled')
        self.drain()
        page = self.client.get(reverse('lab_experiment', args=[made.pk]))
        self.assertContains(page, reverse('deck_detail', args=[self.decks[2].pk]))
        # CASO 432: rever uma partida do mesao dava erro 500. Todas as voltas da mesa, com os nomes das versoes
        self.assertTrue(made.games.exclude(story='').exists())
        for game in made.games.exclude(story=''):
            seen = self.client.get(reverse('lab_review', args=[made.pk, game.number]))
            self.assertEqual(seen.status_code, 200)
            self.assertEqual(sorted(seen.context['v']['names']), sorted(made.plan['names']))
            self.assertRegex(seen.context['v']['columns'][0]['result'], 'venceu|Sem vencedor')
        self.assertEqual(self.ask_for(self.decks[0], [self.decks[1]], how='duplas').status_code, 200)

    def test_pedidos_errados(self):
        for others, form in (([], {}), (self.decks[1:5], {'how': 'mesa'}), (self.decks[1:3], {'how': 'x'}), (self.decks[1:3], {'how': 'mesa', 'size': '7'})):
            self.assertEqual(self.ask_for(self.decks[0], others, **form).status_code, 400)
        self.assertFalse(Experiment.objects.exists())

    def test_aviso_na_pagina_do_deck(self):
        self.assertNotContains(self.client.get(reverse('deck_detail', args=[self.decks[0].pk])), 'labParents')
        self.copy_of(self.decks[0], 'Copia', 5)
        self.copy_of(self.decks[0], 'De outra pessoa', 6, self.beto)
        page = Template('{% load lab_tags %}{% lab_versions deck %}').render(Context({'deck': self.decks[0]}))      # a pagina refaz as regras: 40 cartas nao valem
        self.assertIn('Comparar as duas', page)
        self.assertIn('%s?deck=%s' % (self.url, self.decks[0].pk), page)
        self.assertNotIn('De outra pessoa', page)

    def test_outra_impressao_do_comandante_serve(self):
        near = self.copy_of(self.decks[0], 'Copia', 5)
        boss = self.decks[0].commander
        boss.pk, boss.scryfall_id, boss.is_primary = None, uuid.uuid4(), False
        boss.save()
        Deck.objects.filter(pk=near.pk).update(commander=boss)
        made = escolha.create(self.ana, [self.decks[0], usable_decks().get(pk=near.pk)], 'iguais', 'grupo', 'medio', 0, list(usable_decks()))
        self.assertEqual(made.kind, 'swap')
        with self.assertRaises(service.LabError):
            escolha.create(self.ana, [self.decks[0], self.copy_of(self.decks[0], 'Igual', 0)], 'iguais', 'grupo', 'medio', 0, list(usable_decks()))
