"""PRONTOS: decks de loja, decks dos mundiais e o duelo entre eles."""
import uuid

from django.test import TransactionTestCase
from django.urls import reverse

from cards.models import Card
from decks import ready
from decks.models import Deck, ReadyDeck
from engine.bot.setup import valid_decks
from game.models import Game
from game.tests import make_deck, make_profile
from lobby.models import Lobby
from torneio import service
from torneio.models import ChampionDuel, Tournament


def card(name, type_line='Creature', **extra):
    return Card.objects.create(scryfall_id=uuid.uuid4(), oracle_id=uuid.uuid4(), name=name, type_line=type_line, set_code='tst',
                               set_name='Teste', rarity='common', **extra)


class ReadyTests(TransactionTestCase):
    def setUp(self):
        self.ana, self.beto = make_profile('Ana'), make_profile('Beto')
        self.boss = card('Chefe', 'Legendary Creature', color_identity='G')
        self.bear, self.wolf = card('Urso', color_identity='G', cmc=2), card('Lobo', color_identity='G', cmc=1)
        self.forest = card('Forest', 'Basic Land')
        S = lambda c: str(c.scryfall_id)
        base = {'set': 'tst', 'date': '2020-01-01', 'pilot': '', 'style': '', 'note': '', 'winner': False}
        self.rows = [
            {**base, 'slug': 'loja', 'kind': 'precon', 'name': 'Loja', 'commanders': [S(self.boss)], 'main': [[S(self.bear), 59], [S(self.forest), 40]], 'side': []},
            {**base, 'slug': 'mundial', 'kind': 'champion', 'name': 'Verde', 'pilot': 'Fulano', 'style': 'Agressivo', 'note': 'Ataca com Lobo.', 'winner': True,
             'commanders': [], 'main': [[S(self.bear), 20], [S(self.wolf), 20], [S(self.forest), 20]], 'side': [[S(self.boss), 15]]},
            {**base, 'slug': 'falta', 'kind': 'precon', 'name': 'Falta', 'commanders': [S(self.boss)], 'main': [[str(uuid.uuid4()), 99]], 'side': []},
        ]
        self.done = ready.sync(self.rows)
        self.store = ReadyDeck.objects.get(slug='loja')
        self.champ = ReadyDeck.objects.get(slug='mundial')

    def login(self, who):
        session = self.client.session
        session['table_access'], session['player_id'] = True, str(who.id)
        session.save()

    def test_carga_repetida_nao_duplica_e_deck_sem_carta_fica_de_fora(self):
        self.assertEqual((self.done['made'], self.done['missing']), (2, ['falta']))
        self.assertEqual(ready.sync(self.rows)['made'], 0)
        self.rows[0]['name'] = 'Loja nova'
        self.assertEqual(ready.sync(self.rows)['made'], 1)
        self.store.refresh_from_db()
        self.assertEqual((self.store.title, Deck.objects.count(), self.store.deck.card_count()), ('Loja nova', 2, 100))

    def test_arquivo_que_viaja_com_o_app_esta_inteiro(self):
        rows = ready.entries()
        self.assertEqual(len({row['slug'] for row in rows}), len(rows))
        for row in rows:
            total = len(row['commanders']) + sum(n for _, n in row['main'])
            self.assertTrue(total == 100 if row['kind'] == 'precon' else total >= 60 and row['note'] and row['pilot'], row['slug'])

    def test_fica_fora_dos_decks_do_grupo_mas_vai_para_a_mesa(self):
        mine = make_deck(self.ana, 'Meu')
        Deck.objects.filter(pk=mine.pk).update(is_valid=True)
        self.assertEqual(list(Deck.visible()), [mine])
        self.assertEqual(list(valid_decks()), [mine])
        self.assertEqual({deck.pk for deck in Deck.playable()}, {mine.pk, self.store.deck_id})
        mine.delete()
        self.assertEqual([deck.pk for deck in valid_decks()], [self.store.deck_id])       # grupo sem deck: vale o de loja

    def test_pagina_abre_mesa_copia_e_joga_contra_bot(self):
        self.login(self.ana)
        self.assertContains(self.client.get(reverse('ready_decks')), 'Loja')
        self.assertContains(self.client.get(reverse('deck_detail', args=[self.store.deck_id])), 'Copiar para os meus decks')
        self.assertTrue(Deck.objects.get(pk=self.store.deck_id).is_valid)      # a conferencia nao derruba o de loja
        self.assertEqual([d['name'] for d in self.client.get(reverse('ready_json')).json()['decks']], ['Loja'])
        self.client.post(reverse('lobby_create'), {'deck_id': self.store.deck_id})
        self.assertEqual(Lobby.objects.get().players.get().deck_id, self.store.deck_id)
        self.client.post(reverse('solo_new'), {'deck': self.store.deck_id, 'bot_level': 'medio', 'bot_deck': self.store.deck_id})
        self.assertEqual(Game.objects.get().kind, 'solo')
        self.client.post(reverse('ready_copy', args=[self.store.deck_id]))
        self.assertEqual(Deck.visible().get().owner, self.ana)

    def test_deck_de_mundial_nao_senta_na_mesa_de_commander(self):
        self.login(self.ana)
        self.client.post(reverse('lobby_create'), {'deck_id': self.champ.deck_id})
        self.assertFalse(Lobby.objects.exists())

    def test_duelo_contra_bot_comeca_na_hora(self):
        self.login(self.ana)
        for _ in range(2):      # toque duplo cai na mesma partida
            answer = self.client.post(reverse('champions'), {'deck': self.champ.deck_id, 'against': 'bot', 'level': 'medio', 'best_of': '1'})
        game = Game.objects.get()
        self.assertRedirects(answer, '/game/%s/' % game.id, fetch_redirect_response=False)
        self.assertEqual([gp.life for gp in game.players.all()], [20, 20])
        self.assertNotContains(self.client.get(reverse('torneio_list')), 'Verde x Verde')
        listed = self.client.get(reverse('champion_list', args=[self.champ.deck_id])).json()
        self.assertEqual((listed['main'], listed['side'][0]['qty']), (60, 15))

    def test_convite_espera_e_so_outra_pessoa_aceita(self):
        self.login(self.ana)
        self.client.post(reverse('champions'), {'deck': self.champ.deck_id, 'against': 'friend', 'best_of': '3'})
        duel = ChampionDuel.objects.get()
        url = reverse('champion_duel', args=[duel.id])
        self.assertContains(self.client.get(url), 'Esperando')
        self.client.post(url, {'deck': self.champ.deck_id})
        self.assertFalse(Tournament.objects.exists())
        self.login(self.beto)
        self.assertContains(self.client.get(reverse('lobby_list')), 'Duelo com deck de mundial')
        self.client.post(url, {'action': 'cancel'})
        self.assertTrue(ChampionDuel.objects.exists())          # so quem abriu cancela
        self.client.post(url, {'deck': self.champ.deck_id})
        self.assertEqual({e.player for e in Tournament.objects.get().entrants.all()}, {self.ana, self.beto})
        self.assertIn('/game/', self.client.get(url + '?estado').json()['url'])

    def test_troca_com_a_reserva_exige_60_e_nao_inventa_terreno(self):
        deck = self.champ.deck
        pool = {str(self.bear.pk): 20, str(self.wolf.pk): 20}
        self.assertEqual(service._clean_build(deck, {'main': pool, 'basics': {'G': 20}})['basics']['G'], 20)
        with self.assertRaisesMessage(service.TournamentError, 'pelo menos 60'):
            service._clean_build(deck, {'main': pool, 'basics': {'G': 19}})
        with self.assertRaises(service.TournamentError):
            service._clean_build(deck, {'main': pool, 'basics': {'G': 21}})
