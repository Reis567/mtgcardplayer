"""LABORATORIO: em que turno sai, a prova contra os de loja e a comparacao com uma versao guardada."""
from django.urls import reverse

from decks.models import Deck, DeckCard, DeckVersion, ReadyDeck
from decks import versions
from decks.service import store_deck
from laboratorio import juntas
from laboratorio.models import Experiment

from .test_fila import make_card
from .test_laboratorio import LabBase


class JuntasTests(LabBase):
    def setUp(self):
        super().setUp()
        self.deck = self.decks[0]
        self.rows = list(self.deck.cards.select_related('card'))
        self.login(self.ana)

    def login(self, player):
        session = self.client.session
        session.update({'table_access': True, 'player_id': str(player.pk), 'pin_ok': str(player.pk)})
        session.save()

    def put(self, card):
        row = max(self.deck.cards.all(), key=lambda row: row.quantity)
        row.quantity -= 1
        row.save()
        DeckCard.objects.create(deck=self.deck, card=card, quantity=1)
        return card

    def test_uma_carta_bate_com_a_conta_exata(self):
        only = self.put(make_card('Unica', 'Artifact'))
        size = sum(row.quantity for row in self.deck.cards.all())
        made = juntas.study(self.deck, [only.pk])
        for turn in (0, 5, 10):
            self.assertAlmostEqual(made['line'][turn], 100 * (7 + turn) / size, delta=4)
        self.assertEqual(made['tutors'], [])
        self.assertEqual(made['line'], sorted(made['line']))

    def test_tutor_ajuda_so_o_que_alcanca(self):
        ring, beast = self.put(make_card('Anel', 'Artifact', cmc=1)), self.put(make_card('Fera', 'Creature — Beast', cmc=6))
        tutor = self.put(make_card('Busca', 'Sorcery', cmc=2, text='Search your library for an artifact card, reveal it, put it into your hand, then shuffle.'))
        self.assertTrue(juntas.finds(tutor, ring))
        self.assertFalse(juntas.finds(tutor, beast))
        self.assertGreater(juntas.study(self.deck, [ring.pk])['line'][8], juntas.study(self.deck, [ring.pk])['alone'][8] + 5)
        self.assertEqual(juntas.study(self.deck, [beast.pk])['tutors'], [])
        both = juntas.study(self.deck, [ring.pk, beast.pk])
        self.assertLess(both['line'][8], juntas.study(self.deck, [beast.pk])['line'][8])

    def test_textos_de_tutor(self):
        land, fetch = make_card('Forest', 'Basic Land — Forest', cmc=0), make_card('Rampa', 'Sorcery', text='Search your library for a basic land card, put that card onto the battlefield tapped, then shuffle.')
        big, x = make_card('Grande', 'Creature — Beast', cmc=7), make_card('Zenite', 'Sorcery', cmc=1, text='Search your library for a green creature card with mana value X or less, put it onto the battlefield, then shuffle.')
        grave = make_card('Cova', 'Instant', text='Search your library for a card, put that card into your graveyard, then shuffle.')
        self.assertEqual([juntas.finds(fetch, card) for card in (land, big)], [True, False])
        self.assertEqual([juntas.finds(x, card) for card in (land, big)], [False, True])
        self.assertEqual(juntas.price(x, [big]), 8)
        self.assertFalse(juntas.finds(grave, big))

    def test_pagina_e_api(self):
        self.assertContains(self.client.get(reverse('lab_when') + '?deck=%s' % self.deck.pk), self.deck.name)
        url = reverse('lab_together') + '?deck=%s&cards=' % self.deck.pk
        self.assertEqual(len(self.client.get(url + str(self.rows[0].card_id)).json()['line']), juntas.TURNS + 1)
        self.assertEqual(self.client.get(url + 'x,999999').status_code, 404)

    def test_prova_contra_os_de_loja(self):
        for deck in self.decks[1:3]:
            ReadyDeck.objects.create(slug=deck.name, deck=deck, kind='precon', title=deck.name, face=deck.commander, released='2020-01-01', set_code='c20', set_name='Commander 2020')
        page = self.client.get(reverse('lab_new', args=['prova']) + '?deck=%s' % self.deck.pk)
        self.assertContains(page, 'Commander 2020')
        self.assertEqual({deck.pk for deck in page.context['foes']}, {deck.pk for deck in self.decks[1:3]})
        asked = {'deck': self.deck.pk, 'foes': [deck.pk for deck in self.decks[1:4]], 'mode': 'duel', 'level': 'bom', 'first': 'any', 'games': 20}
        self.assertEqual(self.client.post(reverse('lab_new', args=['prova']), asked).status_code, 302)
        made = Experiment.objects.get()
        self.assertEqual((made.kind, len(made.lists['opponents'])), ('match', 2))      # o do grupo nao entra na prova
        self.assertEqual(self.client.get(reverse('lab_experiment', args=[made.pk])).status_code, 200)


class VersoesTests(JuntasTests):
    test_uma_carta_bate_com_a_conta_exata = test_tutor_ajuda_so_o_que_alcanca = test_textos_de_tutor = test_pagina_e_api = test_prova_contra_os_de_loja = None

    def edit(self, card):
        rows = [(row.card, row.quantity) for row in self.deck.cards.select_related('card')]
        rows[0] = (rows[0][0], rows[0][1] - 1) if rows[0][1] > 1 else rows.pop() and rows[0]
        store_deck(self.ana, self.deck.name, self.deck.commander, None, rows + [(card, 1)], deck=self.deck)
        Deck.objects.filter(pk=self.deck.pk).update(is_valid=True)      # o deck de teste tem so 40 cartas

    def test_editar_guarda_restaurar_volta(self):
        before = versions.main_part(versions.entry_of(self.deck))
        self.edit(make_card('Nova A'))
        kept = DeckVersion.objects.get()
        self.assertTrue(kept.auto)
        self.assertEqual(versions.main_part(kept.entry), before)
        self.edit(make_card('Nova B'))                         # mesma sentada: vale a primeira
        self.assertEqual(DeckVersion.objects.count(), 1)
        url = reverse('deck_versions', args=[self.deck.pk])
        self.assertContains(self.client.get(url), 'Nova B')
        self.assertContains(self.client.get(reverse('deck_detail', args=[self.deck.pk])), url)
        self.client.post(url, {'action': 'restore', 'version': kept.pk})
        self.assertEqual(versions.main_part(versions.entry_of(Deck.objects.get(pk=self.deck.pk))), before)
        self.assertEqual(DeckVersion.objects.count(), 2)       # a de agora tambem ficou
        self.client.post(url, {'action': 'save', 'name': 'Base'})
        self.assertTrue(DeckVersion.objects.filter(name='Base', auto=False).exists())
        self.client.post(url, {'action': 'delete', 'version': kept.pk})
        self.assertFalse(DeckVersion.objects.filter(pk=kept.pk).exists())

    def test_so_o_dono_mexe(self):
        self.edit(make_card('Nova A'))
        self.login(self.decks[1].owner if self.decks[1].owner != self.ana else self.decks[2].owner)
        url, kept = reverse('deck_versions', args=[self.deck.pk]), DeckVersion.objects.get()
        self.assertNotContains(self.client.get(url), 'Voltar a esta')
        self.assertEqual(self.client.post(url, {'action': 'delete', 'version': kept.pk}).status_code, 404)

    def test_comparar_no_laboratorio(self):
        self.edit(make_card('Nova A', 'Creature — Bear', cmc=2, power='2', toughness='2'))
        kept = DeckVersion.objects.get()
        self.assertContains(self.client.get(reverse('lab_new', args=['versao']) + '?deck=%s&before=v%d' % (self.deck.pk, kept.pk)), 'value="v%d" data-deck="%s" selected' % (kept.pk, self.deck.pk))
        asked = {'deck': self.deck.pk, 'before': 'v%d' % kept.pk, 'foes': [deck.pk for deck in self.decks[1:3]], 'mode': 'duel', 'level': 'bom', 'first': 'any', 'games': 60}
        self.assertEqual(self.client.post(reverse('lab_new', args=['versao']), asked).status_code, 302)
        self.assertEqual(Experiment.objects.get().kind, 'swap')
