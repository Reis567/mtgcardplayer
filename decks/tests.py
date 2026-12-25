import json
import uuid
from datetime import timedelta
from io import StringIO
from unittest import mock

from django.core.management import call_command
from django.db import connection
from django.test import TransactionTestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from accounts.views import ACCESS_SESSION_KEY
from cards.models import Card
from game.models import Game, GameAction, GamePlayer
from lobby.start import start_game
from game.stats import deck_history
from game.tests import TableTestCase, log, make_card, make_deck, make_game, make_profile

from . import service
from .models import Deck, DeckCard
from .service import fold, legal_status, revalidate, store_deck


def print_card(name, type_line='Legendary Creature', set_code='tst', **extra):
    """Como make_card, mas escolhendo a edição (uma impressão da carta)."""
    return Card.objects.create(
        scryfall_id=uuid.uuid4(), name=name, type_line=type_line, set_code=set_code,
        set_name='Edição %s' % set_code.upper(), rarity='rare', **extra)


def full_deck(owner, name='Completo', commander=None, extra=()):
    """Deck de 100 cartas: comandante, as cartas de `extra` e o resto em Forest."""
    deck = make_deck(owner, name, commander=commander or make_card('Chefe de %s' % name, color_identity='G'))
    for card in extra:
        DeckCard.objects.create(deck=deck, card=card, quantity=1)
    forest = make_card('Forest', 'Basic Land \u2014 Forest', color_identity='G')
    DeckCard.objects.create(deck=deck, card=forest, quantity=99 - len(extra))
    return deck


def finish(game, winner=None):
    """Termina a partida com vencedor (ou sem, como o encerramento manual)."""
    if winner:
        GamePlayer.objects.filter(id=winner.id).update(has_won=True)
        GamePlayer.objects.filter(game=game).exclude(id=winner.id).update(is_alive=False, has_lost=True)
    Game.objects.filter(id=game.id).update(status='finished', winner=winner, finished_at=timezone.now())


def age(game, days, minutes=30):
    """Joga a partida para o passado, com a ultima jogada `minutes` depois do inicio."""
    start = timezone.now() - timedelta(days=days)
    Game.objects.filter(id=game.id).update(created_at=start)
    GameAction.objects.filter(game=game).update(timestamp=start + timedelta(minutes=minutes))


class DeckPageTests(TableTestCase):
    def setUp(self):
        self.ana = make_profile('Ana')
        self.bia = make_profile('Bia')
        self.caio = make_profile('Caio')
        self.green = make_deck(self.ana, 'Verde', commander=make_card('Comandante Verde', price_usd=12.5))
        self.blue = make_deck(self.bia, 'Azul', commander=make_card('Comandante Azul'))
        self.black = make_deck(self.caio, 'Preto', commander=make_card('Comandante Preto'))
        self.url = reverse('deck_detail', args=[self.green.id])

    def seed(self):
        """Da mais antiga para a mais nova: vitoria, derrota, sem resultado, vitoria (com a Bia pilotando), em andamento."""
        two = [(self.ana, self.green), (self.bia, self.blue)]
        three = [(self.ana, self.green), (self.bia, self.blue), (self.caio, self.black)]
        game, seats = make_game(two); finish(game, seats[0]); age(game, 6, minutes=60)
        game, seats = make_game(three); finish(game, seats[2]); age(game, 5, minutes=90)
        self.none, _ = make_game(two, lobby_name='Mesa parada'); finish(self.none); age(self.none, 4, minutes=10)
        game, seats = make_game([(self.bia, self.green), (self.caio, self.black)]); finish(game, seats[0]); age(game, 3, minutes=30)
        self.live, _ = make_game(two); age(self.live, 1, minutes=5)

    def test_precisa_do_codigo_da_mesa(self):
        self.assertEqual(self.client.get(self.url).status_code, 302)

    def test_deck_sem_partidas(self):
        self.login(self.ana)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['history']['totals']['games'], 0)
        self.assertContains(response, 'Ainda sem partidas')
        self.assertNotContains(response, 'Comandantes que enfrentou')

    def test_numeros_do_deck(self):
        self.seed()
        self.login(self.ana)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        history = response.context['history']
        totals = history['totals']
        self.assertEqual((totals['games'], totals['won'], totals['lost'], totals['none'], totals['live']), (5, 2, 1, 1, 1))
        # Sem resultado e em andamento ficam fora do aproveitamento: 2 vitorias em 3 decididas
        self.assertEqual(totals['rate'], 67)
        self.assertEqual(history['form'], ['won', 'none', 'lost', 'won'])
        self.assertEqual(history['time_average'], '47 min')    # 60, 90, 10 e 30 minutos

        versus = {row['commander'].name: row for row in history['versus']}
        self.assertEqual((versus['Comandante Azul']['games'], versus['Comandante Azul']['won'], versus['Comandante Azul']['their_wins']), (4, 1, 0))
        self.assertEqual((versus['Comandante Preto']['games'], versus['Comandante Preto']['won'], versus['Comandante Preto']['their_wins']), (2, 1, 1))
        self.assertEqual(history['versus'][0]['commander'].name, 'Comandante Azul')

        pilots = {row['player'].nickname: row for row in history['pilots']}
        self.assertEqual((pilots['Ana']['games'], pilots['Ana']['won']), (4, 1))
        self.assertEqual((pilots['Bia']['games'], pilots['Bia']['won']), (1, 1))

        self.assertContains(response, 'Comandantes que enfrentou')
        self.assertContains(response, 'Quem jogou com ele')
        self.assertContains(response, reverse('game_summary', args=[self.none.id]))
        self.assertContains(response, reverse('game_summary', args=[self.live.id]))
        self.assertContains(response, 'Mesa parada')
        self.assertContains(response, reverse('deck_analyzer', args=[self.green.id]))

    def test_paginas_do_historico(self):
        other = [(self.ana, self.green), (self.bia, self.blue)]
        for day in range(15):
            game, seats = make_game(other); finish(game, seats[day % 2]); age(game, day + 1)
        self.login(self.ana)
        first = self.client.get(self.url)
        self.assertFalse(first.context['open_matches'])
        self.assertEqual(len(first.context['match_page'].object_list), 12)
        second = self.client.get(self.url, {'partidas': '2'})
        self.assertTrue(second.context['open_matches'])
        self.assertEqual(len(second.context['match_page'].object_list), 3)
        self.assertEqual(self.client.get(self.url, {'partidas': 'abc'}).status_code, 200)
        self.assertEqual(self.client.get(self.url, {'partidas': '99'}).status_code, 200)

    def test_mesmo_deck_em_dois_assentos(self):
        game, seats = make_game([(self.ana, self.green), (self.bia, self.green), (self.caio, self.black)])
        finish(game, seats[1])
        history = deck_history(self.green)
        self.assertEqual((history['totals']['games'], history['totals']['won'], history['totals']['lost']), (2, 1, 1))
        self.assertEqual([seat.table_size for seat in history['seats']], [3, 3])

    def test_poucas_consultas_com_muitas_partidas(self):
        other = [(self.ana, self.green), (self.bia, self.blue), (self.caio, self.black)]
        for day in range(30):
            game, seats = make_game(other); finish(game, seats[day % 3]); age(game, day + 1)
        with self.assertNumQueries(3):
            deck_history(self.green)

        # A pagina inteira tambem nao cresce com o numero de partidas
        self.login(self.ana)
        url = self.url + '?partidas=1'
        self.client.get(url)    # aquece o cache da ultima jogada
        with CaptureQueriesContext(connection) as few:
            self.client.get(url)
        for day in range(30, 50):
            game, seats = make_game(other); finish(game, seats[day % 3]); age(game, day + 1)
        self.client.get(url)
        with CaptureQueriesContext(connection) as many:
            self.client.get(url)
        self.assertEqual(len(many), len(few))
        self.assertLessEqual(len(many), 15)   # PASTAS: +1, as cartas marcadas para rever

    def test_preco_e_destaques(self):
        DeckCard.objects.create(deck=self.green, card=make_card('Carta cara', 'Artifact', cmc=2, price_usd=40, game_changer=True), quantity=1)
        DeckCard.objects.create(deck=self.green, card=make_card('Carta barata', 'Instant', cmc=1, price_usd=0.5), quantity=1)
        DeckCard.objects.create(deck=self.green, card=make_card('Sem preco', 'Sorcery', cmc=6), quantity=1)
        DeckCard.objects.create(deck=self.green, card=make_card('Forest', 'Basic Land - Forest', price_usd=3), quantity=30)
        self.login(self.ana)
        response = self.client.get(self.url)
        price = response.context['price']
        self.assertEqual(price['total'], 'US$ 53,00')         # 12,50 + 40 + 0,50; terreno basico nao entra
        self.assertEqual(price['unknown'], 1)
        self.assertEqual(price['top'][0]['card'].name, 'Carta cara')
        self.assertEqual(response.context['game_changers'], ['Carta cara'])
        self.assertEqual(response.context['avg_cmc'], '3,00')
        self.assertContains(response, 'Game Changers')

    def test_deck_sem_preco_conhecido(self):
        self.login(self.bia)
        response = self.client.get(reverse('deck_detail', args=[self.blue.id]))
        self.assertIsNone(response.context['price'])
        self.assertNotContains(response, 'Preço estimado')

    def test_deck_excluido_continua_abrindo(self):
        self.seed()
        self.assertEqual(self.green.remove(), 'archived')
        self.login(self.caio)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['history']['totals']['games'], 5)
        self.assertFalse(response.context['is_owner'])
        self.assertContains(response, 'Excluído pelo dono')
        self.assertNotContains(response, 'Levar para a mesa')

    def play(self, game, seats, turns, cards, cast=True):
        """Partida com vencedor em que o assento 0 comeca, conjura o comandante no seu turno `turns` e baixa `cards`."""
        seat = seats[0]
        log(game, seat, 'starting_player', 'sorteio', {'seat': 0, 'roll': 20, 'player': seat.player.nickname})
        for turn in range(2, turns * len(seats) + 1):
            log(game, seats[(turn - 1) % len(seats)], 'turn_change', f'Turno {turn} - {seats[(turn - 1) % len(seats)].player.nickname}', turn=turn)
        last = turns * len(seats)
        if cast:
            log(game, seat, 'zone_change', 'conjurou', {'card': 'Comandante Verde', 'from': 'command', 'to': 'battlefield'}, turn=last)
        for name in cards:
            log(game, seat, 'zone_change', 'baixou', {'card': name, 'from': 'hand', 'to': 'battlefield'}, turn=last)
        log(game, seat, 'draw', 'comprou', {'card': 'Carta Comprada'}, turn=last)
        Game.objects.filter(id=game.id).update(turn_number=last)
        finish(game, seat)

    def list_cards(self):
        for name, type_line in (('Elfo', 'Creature'), ('Anel', 'Artifact'), ('Carta Comprada', 'Instant'),
                                ('Carta Parada', 'Sorcery'), ('Bosque Duplo', 'Land'), ('Forest', 'Basic Land')):
            DeckCard.objects.create(deck=self.green, card=make_card(name, type_line=type_line), quantity=1)

    def test_analises_do_deck(self):
        self.list_cards()
        two = [(self.ana, self.green), (self.bia, self.blue)]
        game, seats = make_game(two); self.play(game, seats, 2, ['Elfo', 'Anel', 'Bosque Duplo', 'Carta de Outro Deck'])
        game, seats = make_game(two); self.play(game, seats, 4, ['Elfo'], cast=False)
        self.login(self.ana)
        response = self.client.get(self.url + '?partidas=1')
        self.assertEqual(response.status_code, 200)
        insights = response.context['insights']
        self.assertEqual((insights['games'], insights['solid'], insights['placed']), (2, False, 2))
        commander = insights['commander']
        # Conjurado numa das duas partidas, no 2º turno do proprio jogador
        self.assertEqual((commander['cast_total'], commander['turn_list'], commander['never'], commander['turn_solid']),
                         (1, [2], 1, False))
        # Terreno e carta que nao e da lista ficam fora; o comandante tambem
        self.assertEqual([(card['name'], card['times'], card['games']) for card in insights['cards']],
                         [('Elfo', 2, 2), ('Anel', 1, 1)])
        # Lista: 5 sem o terreno basico, mais o comandante; "Carta Parada" nunca apareceu
        self.assertEqual((insights['appeared'], insights['listed']), (5, 6))
        self.assertEqual(insights['unseen'], [])      # com 2 partidas a lista ainda nao e mostrada
        self.assertContains(response, 'no 2º turno do jogador')
        self.assertNotContains(response, 'Nunca apareceram')
        self.assertNotContains(response, '<span>colocação média</span>')
        self.assertContains(response, 'este deck ficou em 1º nas duas')

        game, seats = make_game(two); self.play(game, seats, 3, ['Anel'])
        response = self.client.get(self.url + '?partidas=1')
        insights = response.context['insights']
        self.assertEqual((insights['games'], insights['solid'], insights['unseen']), (3, True, ['Carta Parada']))
        self.assertEqual(insights['commander']['turn_list'], [2, 3])
        self.assertContains(response, 'Nunca apareceram em 3 partidas (1)')

    def test_deck_sem_partida_com_vencedor_nao_mostra_analises(self):
        game, _seats = make_game([(self.ana, self.green), (self.bia, self.blue)])
        finish(game)
        self.login(self.ana)
        response = self.client.get(self.url + '?partidas=1')
        self.assertEqual(response.context['insights'], {'games': 0})
        self.assertNotContains(response, 'id="analises"')


class LegalityTests(TableTestCase):
    def setUp(self):
        self.ana = make_profile('Ana')
        self.bia = make_profile('Bia')

    def test_carta_banida_aparece_marcada_e_tira_o_pronto_para_jogar(self):
        banned = make_card('Anel Proibido', 'Artifact', commander_legal='banned')
        deck = full_deck(self.ana, extra=[banned, make_card('Anel Comum', 'Artifact', commander_legal='legal')])
        self.assertTrue(deck.is_valid)      # salvo antes de a carta ser banida
        self.login(self.bia)
        response = self.client.get(reverse('deck_detail', args=[deck.id]))
        self.assertContains(response, '&quot;Anel Proibido&quot; está banida no Commander.')
        self.assertContains(response, 'Fora das regras do Commander')
        self.assertNotContains(response, 'Pronto para jogar')
        self.assertContains(response, 'Banida</span>', count=2)     # nas duas listas (por tipo e A-Z)
        marked = [dc.card.name for dc in response.context['deck_cards'] if dc.marks]
        self.assertEqual(marked, ['Anel Proibido'])
        deck.refresh_from_db()
        self.assertFalse(deck.is_valid)
        self.assertEqual(deck.validation_errors, ['"Anel Proibido" está banida no Commander.'])

    def test_deck_certo_continua_pronto(self):
        deck = full_deck(self.ana)
        before = deck.updated_at
        self.login(self.ana)
        response = self.client.get(reverse('deck_detail', args=[deck.id]))
        self.assertContains(response, 'Pronto para jogar')
        self.assertNotContains(response, 'id="deckProblems"')
        deck.refresh_from_db()
        self.assertTrue(deck.is_valid)
        self.assertEqual(deck.updated_at, before)

    def test_deck_incompleto_diz_quantas_faltam(self):
        deck = full_deck(self.ana)
        DeckCard.objects.filter(deck=deck).update(quantity=90)
        self.login(self.ana)
        response = self.client.get(reverse('deck_detail', args=[deck.id]))
        self.assertContains(response, 'Incompleto')
        self.assertContains(response, 'O deck tem 91 cartas contando o comandante. Faltam 9')
        self.assertNotContains(response, 'Fora das regras')

    def test_vale_a_carta_e_nao_a_impressao(self):
        oracle = uuid.uuid4()
        gold = make_card('Anel Dourado', 'Artifact', commander_legal='not_legal', oracle_id=oracle)
        make_card('Anel Dourado', 'Artifact', commander_legal='legal', oracle_id=oracle)
        digital = make_card('Carta Digital', 'Artifact', commander_legal='not_legal', oracle_id=uuid.uuid4())
        self.assertEqual(legal_status([gold, digital]), {gold.id: 'legal', digital.id: 'not_legal'})
        deck = full_deck(self.ana, extra=[gold, digital])
        check = revalidate(deck)
        self.assertEqual(check.messages, ['"Carta Digital" não vale no Commander.'])
        self.assertEqual(check.marks, {'Carta Digital': ['Não vale no Commander']})

    def test_comandante_banido(self):
        deck = full_deck(self.ana, commander=make_card('Chefe Banido', color_identity='G', commander_legal='banned'))
        self.login(self.ana)
        response = self.client.get(reverse('deck_detail', args=[deck.id]))
        self.assertContains(response, 'Chefe Banido: Banida')
        self.assertFalse(Deck.objects.get(id=deck.id).is_valid)

    def test_deck_arquivado_fica_como_estava(self):
        deck = full_deck(self.ana, extra=[make_card('Anel Proibido', 'Artifact', commander_legal='banned')])
        Deck.objects.filter(id=deck.id).update(is_archived=True)
        self.login(self.ana)
        self.assertEqual(self.client.get(reverse('deck_detail', args=[deck.id])).status_code, 200)
        self.assertTrue(Deck.objects.get(id=deck.id).is_valid)

    def test_comando_que_confere_todos_os_decks(self):
        deck = full_deck(self.ana, extra=[make_card('Anel Proibido', 'Artifact', commander_legal='banned')])
        fine = full_deck(self.bia, name='Certo')
        out = StringIO()
        call_command('revalidate_decks', '--dry-run', stdout=out)
        self.assertIn('pronto -> pendente', out.getvalue())
        self.assertIn('2 deck(s) conferido(s), 1 mudariam.', out.getvalue())
        self.assertTrue(Deck.objects.get(id=deck.id).is_valid)
        call_command('revalidate_decks', stdout=StringIO())
        self.assertFalse(Deck.objects.get(id=deck.id).is_valid)
        self.assertTrue(Deck.objects.get(id=fine.id).is_valid)


class CatalogTestCase(TableTestCase):
    """Catálogo pequeno com os casos que a importação precisa entender."""

    def setUp(self):
        service.forget_names()
        self.addCleanup(service.forget_names)
        self.ana = make_profile('Ana')
        self.bia = make_profile('Bia')
        self.chief = make_card('Chefe Verde', 'Legendary Creature \u2014 Elf', color_identity='G', commander_legal='legal')
        self.forest = print_card('Forest', 'Basic Land \u2014 Forest', color_identity='G', set_code='old', commander_legal='legal')
        self.ring = print_card('Sol Ring', 'Artifact', mana_cost='{1}', cmc=1, commander_legal='legal', set_code='cmm')
        self.vault = make_card("Lim-D\u00fbl's Vault", 'Instant', commander_legal='legal')
        self.goldbug = make_card("Goldbug, Humanity's Ally // Goldbug, Scrappy Scout", 'Legendary Artifact Creature \u2014 Robot',
                                 layout='transform', commander_legal='legal')
        self.fire = make_card('Fire // Ice', 'Instant // Instant', layout='split', color_identity='R,U', commander_legal='legal')
        self.solar = make_card('Solar Ring of Fire', 'Artifact', commander_legal='legal')
        self.banned = make_card('Anel Proibido', 'Artifact', commander_legal='banned')

    def import_post(self, decklist, commander='Chefe Verde', partner='', name='Importado'):
        return self.client.post(reverse('deck_import'), {
            'name': name, 'commander': commander, 'partner': partner, 'decklist': decklist})

    def parse(self, text):
        return self.client.post(reverse('deck_parse'), data=json.dumps({'decklist': text}), content_type='application/json')

    def contents(self, deck):
        return {dc.card.name: dc.quantity for dc in deck.cards.select_related('card')}


class NameIndexTests(CatalogTestCase):
    def test_nome_sem_acento_caixa_e_aspas(self):
        self.assertEqual(fold('Lim-D\u00fbl\u2019s  Vault'), "lim-dul's vault")
        index = service.name_index()
        self.assertEqual(index.find("lim-dul's vault"), "Lim-D\u00fbl's Vault")
        self.assertEqual(index.find('SOL RING'), 'Sol Ring')

    def test_carta_de_duas_faces_pela_frente_ou_inteira(self):
        index = service.name_index()
        full = "Goldbug, Humanity's Ally // Goldbug, Scrappy Scout"
        self.assertEqual(index.find("goldbug, humanity's ally"), full)
        self.assertEqual(index.find(full), full)
        for text in ('Fire // Ice', 'Fire/Ice', 'fire /// ice', 'Fire'):
            self.assertEqual(index.find(text), 'Fire // Ice', text)

    def test_nada_de_carta_parecida(self):
        index = service.name_index()
        for text in ('Ring', 'Sol', 'Sideboard', 'Sol Rin', 'Solar Ring'):
            self.assertIsNone(index.find(text), text)
        self.assertEqual(index.suggest('Sol Rng')[0], 'Sol Ring')
        self.assertEqual(index.suggest('Lim Duls Vault'), ["Lim-D\u00fbl's Vault"])

    def test_indice_percebe_carta_nova(self):
        self.assertIsNone(service.name_index().find('Carta Nova'))
        make_card('Carta Nova', 'Artifact')
        service._names['checked'] = 0.0     # como se o intervalo de conferência tivesse passado
        self.assertEqual(service.name_index().find('Carta Nova'), 'Carta Nova')

    def test_impressao_da_edicao_pedida(self):
        newer = print_card('Sol Ring', 'Artifact', set_code='new', released_at='2026-01-01')
        variant = print_card('Sol Ring', 'Artifact', set_code='new', released_at='2026-01-01', is_variant=True)
        service.forget_names()
        default, in_set, unknown_set, none = service.find_cards(
            [('sol ring', ''), ('Sol Ring', 'CMM'), ('Sol Ring', 'zzz'), ('Sol Rng', '')])
        self.assertEqual((default.id, in_set.id, unknown_set.id, none), (newer.id, self.ring.id, newer.id, None))
        self.assertNotEqual(default.id, variant.id)


class ImportTests(CatalogTestCase):
    def test_importa_lista_com_nomes_escritos_de_varios_jeitos(self):
        self.login(self.ana)
        response = self.import_post("1 sol ring\n1x Lim-Dul's Vault\n1 Goldbug, Humanity's Ally\n96 Forest")
        deck = Deck.objects.get(name='Importado')
        self.assertRedirects(response, reverse('deck_detail', args=[deck.id]), fetch_redirect_response=False)
        self.assertEqual(self.contents(deck), {
            'Sol Ring': 1, "Lim-D\u00fbl's Vault": 1, "Goldbug, Humanity's Ally // Goldbug, Scrappy Scout": 1, 'Forest': 96})
        self.assertTrue(deck.is_valid)
        self.assertEqual((deck.owner, deck.commander, deck.color_identity), (self.ana, self.chief, 'G'))

    def test_duas_linhas_da_mesma_carta_somam(self):
        self.login(self.ana)
        self.import_post('1 Sol Ring\n30 Forest\n30 forest\n38 FOREST\n1 Chefe Verde')
        deck = Deck.objects.get(name='Importado')
        self.assertEqual(self.contents(deck), {'Sol Ring': 1, 'Forest': 98})
        self.assertEqual(deck.card_count(), 100)
        self.assertTrue(deck.is_valid)

    def test_nome_que_nao_existe_nao_vira_carta_parecida(self):
        self.login(self.ana)
        response = self.import_post('1 Ring\n1 Sideboard\n97 Forest')
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Não encontrei &quot;Ring&quot; no catálogo')
        self.assertContains(response, 'Não encontrei &quot;Sideboard&quot; no catálogo')
        self.assertFalse(Deck.objects.exists())

    def test_comandante_que_nao_existe(self):
        self.login(self.ana)
        response = self.import_post('99 Forest', commander='Chefe Inventado')
        self.assertContains(response, 'Não encontrei &quot;Chefe Inventado&quot;')
        self.assertFalse(Deck.objects.exists())

    def test_erro_no_meio_nao_deixa_deck_pela_metade(self):
        self.login(self.ana)
        with mock.patch.object(DeckCard.objects, 'bulk_create', side_effect=RuntimeError('caiu')):
            with self.assertRaises(RuntimeError):
                self.import_post('1 Sol Ring\n98 Forest')
        self.assertFalse(Deck.objects.exists())
        self.assertFalse(DeckCard.objects.exists())

    def test_deck_fora_das_regras_e_salvo_como_pendente(self):
        self.login(self.ana)
        self.import_post('1 Anel Proibido\n1 Fire // Ice\n90 Forest')
        deck = Deck.objects.get(name='Importado')
        self.assertFalse(deck.is_valid)
        self.assertEqual(deck.validation_errors, [
            '"Anel Proibido" está banida no Commander.',
            '"Fire // Ice" tem azul e vermelho, fora da identidade de cor do comandante (verde).',
            'O deck tem 93 cartas contando o comandante. Faltam 7 para fechar em 100.',
        ])

    def test_poucas_consultas_para_cem_cartas(self):
        names = ['Carta %03d' % number for number in range(98)]
        for name in names:
            make_card(name, 'Artifact', commander_legal='legal', oracle_id=uuid.uuid4())
        service.forget_names()
        self.login(self.ana)
        text = '\n'.join('1 ' + name for name in names) + '\n1 Forest'
        self.parse(text)        # monta o índice de nomes
        with CaptureQueriesContext(connection) as reading:
            cards = self.parse(text).json()['cards']
        self.assertEqual(len(cards), 99)
        self.assertLessEqual(len(reading), 8)
        with CaptureQueriesContext(connection) as saving:
            self.import_post(text)
        self.assertLessEqual(len(saving), 14)
        self.assertTrue(Deck.objects.get(name='Importado').is_valid)

    def test_troca_o_conteudo_de_um_deck_de_uma_vez(self):
        deck, check = store_deck(self.ana, 'Primeiro', self.chief, None, [(self.ring, 1), (self.forest, 98)])
        self.assertTrue(check.is_valid)
        same, check = store_deck(self.ana, 'Segundo', self.chief, None, [(self.forest, 50), (self.forest, 10), (self.chief, 1)], deck=deck)
        self.assertEqual((same.id, Deck.objects.count(), same.name), (deck.id, 1, 'Segundo'))
        self.assertEqual(self.contents(same), {'Forest': 60})
        self.assertFalse(same.is_valid)


class ParseApiTests(CatalogTestCase):
    MOXFIELD = (
        'Commander\n1 Chefe Verde (CMM) 12 *F*\n\n'
        'Deck\n1 Sol Ring (CMM) 410 *F*\n1x Lim-Dul\'s Vault (c21) 263 [Draw]\n1 Sol Rng\n2 Forest (OLD) 300\n3 forest\n'
        '1 Anel Proibido\nIsto nao e carta\n\n'
        'Sideboard\n1 Solar Ring of Fire\n1 Carta Que Nao Existe\n\nMaybeboard\n2 Fire // Ice\n')

    def test_precisa_de_perfil(self):
        self.assertEqual(self.parse('1 Sol Ring').status_code, 302)     # sem o código da mesa
        session = self.client.session
        session[ACCESS_SESSION_KEY] = True
        session.save()
        self.assertIn(self.parse('1 Sol Ring').status_code, (302, 401))     # com o código, sem perfil

    def test_lista_do_moxfield_com_secoes_e_linhas_erradas(self):
        self.login(self.ana)
        data = self.parse(self.MOXFIELD).json()
        cards = {card['name']: card for card in data['cards']}
        self.assertEqual(sorted(cards), ['Anel Proibido', 'Chefe Verde', 'Forest', "Lim-D\u00fbl's Vault", 'Sol Ring'])
        self.assertEqual((cards['Forest']['qty'], cards['Forest']['lines']), (5, 2))
        self.assertEqual((cards['Sol Ring']['id'], cards['Sol Ring']['set_code']), (self.ring.id, 'cmm'))
        self.assertEqual(cards['Anel Proibido']['legal'], 'banned')
        self.assertEqual((cards['Chefe Verde']['section'], data['commanders']), ('commander', ['Chefe Verde']))

        # O que não casou não vira carta: volta com sugestões para o jogador escolher
        missing = {item['text']: item for item in data['missing']}
        self.assertEqual(sorted(missing), ['Carta Que Nao Existe', 'Isto nao e carta', 'Sol Rng'])
        self.assertEqual([card['name'] for card in missing['Sol Rng']['suggestions']][0], 'Sol Ring')
        self.assertEqual((missing['Sol Rng']['line'], missing['Sol Rng']['qty']), (7, 1))
        self.assertFalse(missing['Isto nao e carta']['counted'])

        # Sideboard e maybeboard vêm à parte, fora das 100; o que não existe pede correção como no deck
        side = {card['name']: (card['section'], card['qty']) for card in data['side']}
        self.assertEqual(side, {'Solar Ring of Fire': ('sideboard', 1), 'Fire // Ice': ('maybeboard', 2)})
        self.assertEqual(missing['Carta Que Nao Existe']['section'], 'sideboard')
        self.assertEqual(data['outside'], [])

    def test_correcoes_do_jogador(self):
        self.login(self.ana)
        response = self.client.post(reverse('deck_parse'), content_type='application/json', data=json.dumps({
            'decklist': self.MOXFIELD, 'fixes': {'7': 'Solar Ring of Fire', '11': '', '15': 'Sol Ring'}}))
        data = response.json()
        self.assertEqual(data['missing'], [])
        self.assertIn('Solar Ring of Fire', [card['name'] for card in data['cards']])
        self.assertEqual(data['ignored'], ['Isto nao e carta'])
        # A linha corrigida do sideboard entra no sideboard, não no deck
        self.assertEqual(sorted(card['name'] for card in data['side'] if card['section'] == 'sideboard'),
                         ['Sol Ring', 'Solar Ring of Fire'])

    def test_titulo_de_categoria_nao_vira_carta(self):
        make_card('Ramp', 'Sorcery')        # existe uma carta com o nome da categoria
        service.forget_names()
        self.login(self.ana)
        data = self.parse('Commander\n1x Chefe Verde\n\nRamp\n1x Sol Ring\n\nLands\n97x Forest\n').json()
        self.assertEqual(sorted(card['name'] for card in data['cards']), ['Chefe Verde', 'Forest', 'Sol Ring'])
        self.assertEqual((data['missing'], data['ignored']), ([], ['Ramp', 'Lands']))

    def test_parenteses_no_nome_da_carta(self):
        suit = make_card('Hazmat Suit (Used)', 'Artifact')
        service.forget_names()
        self.login(self.ana)
        data = self.parse('1 Hazmat Suit (Used)\n1 Sol Ring (CMM)').json()
        self.assertEqual(sorted(card['id'] for card in data['cards']), sorted([suit.id, self.ring.id]))

    def test_lista_vazia_ou_estragada(self):
        self.login(self.ana)
        self.assertIn('error', self.parse('   ').json())
        self.assertIn('error', self.parse('// so um comentario\n\nSideboard\n').json())
        response = self.client.post(reverse('deck_parse'), data='{nada', content_type='application/json')
        self.assertIn('error', response.json())


class ReviewedImportTests(CatalogTestCase):
    """O que a tela de importar manda depois de o jogador revisar: cartas pelo id."""

    def save(self, **body):
        return self.client.post(reverse('deck_import'), data=json.dumps(body), content_type='application/json')

    def check(self, **body):
        return self.client.post(reverse('deck_check'), data=json.dumps(body), content_type='application/json')

    def test_salva_o_deck_revisado(self):
        self.login(self.ana)
        response = self.save(name='Revisado', commander=self.chief.id, partner=None, source='texto colado',
                             cards=[{'id': self.ring.id, 'qty': 1}, {'id': self.forest.id, 'qty': 98}])
        deck = Deck.objects.get(name='Revisado')
        self.assertEqual(response.json(), {'url': reverse('deck_detail', args=[deck.id]), 'valid': True})
        self.assertEqual((deck.owner, deck.raw_decklist, deck.card_count()), (self.ana, 'texto colado', 100))

    def test_deck_com_pendencia_e_salvo_e_avisa(self):
        self.login(self.ana)
        body = dict(name='Pendente', commander=self.chief.id, cards=[{'id': self.banned.id, 'qty': 1}, {'id': self.forest.id, 'qty': 98}])
        check = self.check(**body).json()
        self.assertFalse(check['valid'])
        self.assertEqual([error['code'] for error in check['errors']], ['BANNED_CARD'])
        self.assertEqual(check['marks'], {'Anel Proibido': ['Banida']})
        self.assertFalse(self.save(**body).json()['valid'])
        self.assertEqual(Deck.objects.get(name='Pendente').validation_errors, ['"Anel Proibido" está banida no Commander.'])

    def test_conferir_nao_grava(self):
        self.login(self.ana)
        data = self.check(commander=self.chief.id, cards=[{'id': self.forest.id, 'qty': 99}]).json()
        self.assertEqual((data['valid'], data['count'], data['identity']), (True, 100, 'G'))
        self.assertFalse(Deck.objects.exists())

    def test_pedido_estragado(self):
        self.login(self.ana)
        for body in ({}, {'commander': 999999, 'cards': []}, {'commander': self.chief.id, 'cards': [{'id': 'x'}]},
                     {'commander': self.chief.id, 'cards': [{'id': 999999, 'qty': 1}]},
                     {'commander': self.chief.id, 'cards': 'nada'}):
            self.assertEqual(self.save(**body).status_code, 400, body)
            self.assertEqual(self.check(**body).status_code, 400, body)
        self.assertEqual(self.client.post(reverse('deck_import'), data='[1]', content_type='application/json').status_code, 400)
        self.assertFalse(Deck.objects.exists())

    def test_formulario_usa_a_secao_commander_da_lista(self):
        self.login(self.ana)
        self.import_post('Commander\n1 Chefe Verde\n\nDeck\n1 Sol Ring\n98 Forest\n\nSideboard\n5 Solar Ring of Fire\n', commander='', name='')
        deck = Deck.objects.get()
        self.assertEqual((deck.commander, deck.name, deck.card_count(), deck.is_valid), (self.chief, 'Chefe Verde', 100, True))
        self.assertNotIn('Solar Ring of Fire', self.contents(deck))


class CardSearchTests(CatalogTestCase):
    def search(self, text, **extra):
        return [card['name'] for card in self.client.get(reverse('deck_card_search'), dict(extra, q=text)).json()['results']]

    def test_busca_pelo_nome(self):
        self.login(self.ana)
        self.assertEqual(self.search('sol'), ['Sol Ring', 'Solar Ring of Fire'])
        self.assertEqual(self.search('ring'), ['Sol Ring', 'Solar Ring of Fire'])     # começo de palavra
        self.assertEqual(self.search('lim-dul'), ["Lim-D\u00fbl's Vault"])
        self.assertEqual(self.search('s'), [])
        self.assertEqual(self.search('zzz'), [])

    def test_so_quem_pode_comandar(self):
        self.login(self.ana)
        self.assertEqual(self.search('o', commander='1'), [])
        self.assertEqual(self.search('ch', commander='1'), ['Chefe Verde'])

    def test_resultado_traz_legalidade_e_limite_de_copias(self):
        self.login(self.ana)
        banned = self.client.get(reverse('deck_card_search'), {'q': 'anel proibido'}).json()['results'][0]
        forest = self.client.get(reverse('deck_card_search'), {'q': 'forest'}).json()['results'][0]
        self.assertEqual((banned['legal'], banned['max'], banned['group']), ('banned', 1, 'artifact'))
        self.assertEqual((forest['max'], forest['group'], forest['color_identity']), (0, 'land', 'G'))


class EditTests(CatalogTestCase):
    def setUp(self):
        super().setUp()
        self.deck, _check = store_deck(self.ana, 'Elfos', self.chief, None, [(self.ring, 1), (self.forest, 98)])
        self.url = reverse('deck_edit', args=[self.deck.id])

    def save(self, **body):
        return self.client.post(self.url, data=json.dumps(body), content_type='application/json')

    def test_pagina_de_edicao_traz_o_deck(self):
        self.login(self.ana)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        config = response.context['config']
        self.assertEqual((config['deck']['name'], config['commander']['name'], config['partner']), ('Elfos', 'Chefe Verde', None))
        cards = {card['name']: card for card in config['cards']}
        self.assertEqual((cards['Forest']['qty'], cards['Forest']['max'], cards['Sol Ring']['max']), (98, 0, 1))

    def test_so_o_dono_edita(self):
        self.login(self.bia)
        self.assertRedirects(self.client.get(self.url), reverse('deck_detail', args=[self.deck.id]), fetch_redirect_response=False)
        response = self.save(name='Roubado', commander=self.chief.id, cards=[{'id': self.forest.id, 'qty': 99}])
        self.assertEqual(response.status_code, 404)
        self.deck.refresh_from_db()
        self.assertEqual((self.deck.name, self.contents(self.deck)), ('Elfos', {'Sol Ring': 1, 'Forest': 98}))
        # Quem não é dono não vê o botão; o dono vê
        self.assertNotContains(self.client.get(reverse('deck_detail', args=[self.deck.id])), 'id="editButton"')
        self.login(self.ana)
        self.assertContains(self.client.get(reverse('deck_detail', args=[self.deck.id])), 'id="editButton"')

    def test_deck_arquivado_nao_edita(self):
        Deck.objects.filter(id=self.deck.id).update(is_archived=True)
        self.login(self.ana)
        self.assertEqual(self.client.get(self.url).status_code, 302)
        self.assertEqual(self.save(name='X', commander=self.chief.id, cards=[]).status_code, 404)

    def test_troca_carta_quantidade_e_nome(self):
        self.login(self.ana)
        response = self.save(name='Elfos 2', commander=self.chief.id, partner=None, cards=[
            {'id': self.vault.id, 'qty': 1}, {'id': self.forest.id, 'qty': 97}, {'id': self.forest.id, 'qty': 1}])
        self.assertEqual(response.json(), {'url': reverse('deck_detail', args=[self.deck.id]), 'valid': True})
        self.deck.refresh_from_db()
        self.assertEqual((self.deck.name, Deck.objects.count()), ('Elfos 2', 1))
        self.assertEqual(self.contents(self.deck), {"Lim-D\u00fbl's Vault": 1, 'Forest': 98})
        self.assertIn('98 Forest', self.deck.raw_decklist)

    def test_troca_o_comandante_e_tira_ele_das_99(self):
        other = make_card('Chefe Azul', 'Legendary Creature \u2014 Merfolk', color_identity='U', commander_legal='legal')
        island = make_card('Island', 'Basic Land \u2014 Island', color_identity='U', commander_legal='legal')
        self.login(self.ana)
        response = self.save(name='Elfos', commander=other.id, cards=[
            {'id': other.id, 'qty': 1}, {'id': self.ring.id, 'qty': 1}, {'id': island.id, 'qty': 98}])
        self.assertTrue(response.json()['valid'])
        self.deck.refresh_from_db()
        self.assertEqual((self.deck.commander, self.deck.color_identity), (other, 'U'))
        self.assertEqual(self.contents(self.deck), {'Sol Ring': 1, 'Island': 98})

    def test_dupla_de_comandantes(self):
        text = 'Partner (You can have two commanders if both have partner.)'
        first = make_card('Parceiro Um', 'Legendary Creature \u2014 Human', oracle_text=text, color_identity='G')
        second = make_card('Parceiro Dois', 'Legendary Creature \u2014 Elf', oracle_text=text, color_identity='U')
        self.login(self.ana)
        body = dict(name='Dupla', commander=first.id, partner=second.id, cards=[{'id': self.forest.id, 'qty': 98}])
        self.assertTrue(self.save(**body).json()['valid'])
        self.deck.refresh_from_db()
        self.assertEqual((self.deck.commander, self.deck.partner_commander, self.deck.color_identity), (first, second, 'UG'))
        # Dupla que não pode: salva, mas fica pendente e diz por quê
        body['partner'] = self.chief.id
        self.assertFalse(self.save(**body).json()['valid'])
        self.deck.refresh_from_db()
        self.assertIn('Esses dois não podem comandar juntos', self.deck.validation_errors[0])
        # E dá para voltar a um comandante só
        body.update(partner=None, cards=[{'id': self.forest.id, 'qty': 99}])
        self.assertTrue(self.save(**body).json()['valid'])
        self.assertIsNone(Deck.objects.get(id=self.deck.id).partner_commander)

    def test_validacao_diz_o_que_esta_errado(self):
        self.login(self.ana)
        response = self.client.post(reverse('deck_check'), content_type='application/json', data=json.dumps({
            'commander': self.chief.id, 'cards': [
                {'id': self.banned.id, 'qty': 1}, {'id': self.fire.id, 'qty': 1}, {'id': self.ring.id, 'qty': 2},
                {'id': self.forest.id, 'qty': 90}]}))
        data = response.json()
        self.assertEqual([error['code'] for error in data['errors']],
                         ['BANNED_CARD', 'COLOR_IDENTITY_VIOLATION', 'INVALID_CARD_COUNT', 'SINGLETON_VIOLATION'])
        self.assertEqual(data['marks'], {'Anel Proibido': ['Banida'], 'Fire // Ice': ['Fora da cor'], 'Sol Ring': ['Cópias demais']})
        self.assertEqual((data['valid'], data['count'], data['only_count']), (False, 95, False))

    def test_deck_pendente_sai_da_sala_de_espera(self):
        from lobby.models import Lobby, LobbyPlayer
        lobby = Lobby.objects.create(name='Sala', status='waiting')
        seat = LobbyPlayer.objects.create(lobby=lobby, player=self.ana, deck=self.deck, is_ready=True, seat_position=0)
        self.login(self.ana)
        self.save(name='Elfos', commander=self.chief.id, cards=[{'id': self.forest.id, 'qty': 99}])
        seat.refresh_from_db()
        self.assertEqual((seat.deck, seat.is_ready), (self.deck, True))      # continua válido: nada muda na sala
        self.save(name='Elfos', commander=self.chief.id, cards=[{'id': self.forest.id, 'qty': 50}])
        seat.refresh_from_db()
        self.assertEqual((seat.deck, seat.is_ready), (None, False))

    def test_partida_em_andamento_nao_muda_quando_o_deck_e_editado(self):
        from game.models import GameObject
        from lobby.models import Lobby, LobbyPlayer
        other, _check = store_deck(self.bia, 'Outro', make_card('Chefe da Bia', color_identity='G'), None, [(self.forest, 99)])
        lobby = Lobby.objects.create(name='Mesa', status='waiting')
        LobbyPlayer.objects.create(lobby=lobby, player=self.ana, deck=self.deck, is_ready=True, seat_position=0)
        LobbyPlayer.objects.create(lobby=lobby, player=self.bia, deck=other, is_ready=True, seat_position=1)
        started = start_game(lobby.id)
        self.assertTrue(started['success'], started)
        mine = GameObject.objects.filter(game_id=started['game_id'], owner__player=self.ana)
        before = sorted(mine.values_list('card__name', flat=True))
        self.assertEqual((len(before), before.count('Sol Ring')), (100, 1))
        self.login(self.ana)
        self.save(name='Elfos', commander=self.chief.id, cards=[{'id': self.vault.id, 'qty': 1}, {'id': self.forest.id, 'qty': 98}])
        self.assertEqual(sorted(mine.values_list('card__name', flat=True)), before)


class ArtTests(CatalogTestCase):
    def setUp(self):
        super().setUp()
        oracle = uuid.uuid4()
        Card.objects.filter(id=self.ring.id).update(oracle_id=oracle, released_at='2023-08-04', image_normal='https://img/cmm.jpg')
        self.ring.refresh_from_db()
        self.old = print_card('Sol Ring', 'Artifact', set_code='lea', oracle_id=oracle, released_at='1993-08-05',
                              image_normal='https://img/lea.jpg', commander_legal='legal')
        self.showcase = print_card('Sol Ring // Sol Ring', 'Artifact', set_code='sld', oracle_id=oracle, released_at='2025-01-01',
                                   image_normal='https://img/sld.jpg', is_variant=True, commander_legal='legal')
        print_card('Sol Ring', 'Artifact', set_code='noimg', oracle_id=oracle, commander_legal='legal')
        self.deck, _check = store_deck(self.ana, 'Elfos', self.chief, None, [(self.ring, 1), (self.forest, 98)])

    def test_lista_as_impressoes_da_carta(self):
        self.login(self.ana)
        data = self.client.get(reverse('deck_printings'), {'card': self.ring.id}).json()
        self.assertEqual((data['name'], data['current']), ('Sol Ring', self.ring.id))
        # Da mais nova para a mais antiga; a sem imagem fica de fora
        self.assertEqual([(row['set_code'], row['year'], row['variant']) for row in data['printings']],
                         [('sld', 2025, True), ('cmm', 2023, False), ('lea', 1993, False)])
        self.assertEqual(data['printings'][0]['name'], 'Sol Ring // Sol Ring')
        self.assertEqual(self.client.get(reverse('deck_printings'), {'card': 'x'}).status_code, 404)
        self.assertEqual(self.client.get(reverse('deck_printings'), {'card': 999999}).status_code, 404)

    def test_arte_escolhida_fica_no_deck_e_vai_para_a_mesa(self):
        from game.models import GameObject
        from lobby.models import Lobby, LobbyPlayer
        self.login(self.ana)
        response = self.client.post(reverse('deck_edit', args=[self.deck.id]), content_type='application/json', data=json.dumps({
            'name': 'Elfos', 'commander': self.chief.id, 'cards': [{'id': self.old.id, 'qty': 1}, {'id': self.forest.id, 'qty': 98}]}))
        self.assertTrue(response.json()['valid'])
        self.assertEqual(set(self.deck.cards.values_list('card_id', flat=True)), {self.old.id, self.forest.id})
        # Reabrir o editor mostra a impressão escolhida
        config = self.client.get(reverse('deck_edit', args=[self.deck.id])).context['config']
        ring = [card for card in config['cards'] if card['name'] == 'Sol Ring'][0]
        self.assertEqual((ring['id'], ring['set_code'], ring['image_normal']), (self.old.id, 'lea', 'https://img/lea.jpg'))

        other, _check = store_deck(self.bia, 'Outro', make_card('Chefe da Bia', color_identity='G'), None, [(self.forest, 99)])
        lobby = Lobby.objects.create(name='Mesa', status='waiting')
        LobbyPlayer.objects.create(lobby=lobby, player=self.ana, deck=self.deck, is_ready=True, seat_position=0)
        LobbyPlayer.objects.create(lobby=lobby, player=self.bia, deck=other, is_ready=True, seat_position=1)
        started = start_game(lobby.id)
        self.assertTrue(started['success'], started)
        on_table = GameObject.objects.filter(game_id=started['game_id'], owner__player=self.ana, card__name='Sol Ring')
        self.assertEqual(list(on_table.values_list('card_id', flat=True)), [self.old.id])

    def test_duas_artes_da_mesma_carta_contam_como_a_mesma(self):
        self.login(self.ana)
        response = self.client.post(reverse('deck_check'), content_type='application/json', data=json.dumps({
            'commander': self.chief.id,
            'cards': [{'id': self.old.id, 'qty': 1}, {'id': self.showcase.id, 'qty': 1}, {'id': self.forest.id, 'qty': 97}]}))
        self.assertEqual([error['code'] for error in response.json()['errors']], ['SINGLETON_VIOLATION'])

    def test_comandante_tambem_troca_de_arte(self):
        other_print = print_card('Chefe Verde', 'Legendary Creature \u2014 Elf', set_code='alt', color_identity='G', commander_legal='legal')
        self.login(self.ana)
        self.client.post(reverse('deck_edit', args=[self.deck.id]), content_type='application/json', data=json.dumps({
            'name': 'Elfos', 'commander': other_print.id, 'cards': [{'id': self.ring.id, 'qty': 1}, {'id': self.forest.id, 'qty': 98}]}))
        self.deck.refresh_from_db()
        self.assertEqual((self.deck.commander_id, self.deck.is_valid), (other_print.id, True))


class ManaBaseTests(CatalogTestCase):
    def setUp(self):
        super().setUp()
        self.url = reverse('mana_base_generator')
        self.boss = print_card('Chefe Bicolor', 'Legendary Creature \u2014 Elf', color_identity='G,W', mana_cost='{G}{W}',
                               commander_legal='legal')
        self.plains = print_card('Plains', 'Basic Land \u2014 Plains', color_identity='W', commander_legal='legal')
        self.bear = print_card('Urso', 'Creature \u2014 Bear', color_identity='G', mana_cost='{1}{G}{G}', commander_legal='legal')
        self.knight = print_card('Cavaleiro Hibrido', 'Creature \u2014 Knight', color_identity='G,W', mana_cost='{G/W}{W}',
                                 commander_legal='legal')
        self.tower = print_card('Command Tower', 'Land', commander_legal='legal')
        self.passage = print_card("Rogue's Passage", 'Land', commander_legal='legal')
        self.canopy = print_card('Bosque Claro', 'Land', color_identity='G,W', edhrec_rank=50, commander_legal='legal')
        self.temple = print_card('Templo Verde e Branco', 'Land', color_identity='G,W', edhrec_rank=10, commander_legal='legal')
        self.triome = print_card('Trioma de Fora', 'Land', color_identity='G,U,W', edhrec_rank=1, commander_legal='legal')
        self.banned_land = print_card('Terreno Banido', 'Land', color_identity='G,W', edhrec_rank=2, commander_legal='banned')
        self.deck, _check = store_deck(self.ana, 'Bicolor', self.boss, None, [
            (self.bear, 1), (self.knight, 1), (self.canopy, 1), (self.forest, 60), (self.plains, 36)])
        self.login(self.ana)

    def test_numero_de_terrenos_invalido_nao_derruba_a_pagina(self):
        for value, expected in [('abc', 37), ('', 37), ('37.5', 37), ('-5', 30), ('9999', 45), ('40', 40), (' 33 ', 33)]:
            with self.subTest(value=value):
                response = self.client.get(self.url, {'deck': str(self.deck.id), 'lands': value})
                self.assertEqual((response.status_code, response.context['total_lands']), (200, expected))
                response = self.client.get(self.url, {'commander': 'Chefe Bicolor', 'lands': value})
                self.assertEqual((response.status_code, response.context['total_lands']), (200, expected))
                response = self.client.post(self.url, {'decklist': '1 Urso\n10 Forest', 'lands_count': value})
                self.assertEqual((response.status_code, response.context['total_lands']), (200, expected))
                response = self.client.post(self.url, {'decklist': '', 'lands_count': value})
                self.assertEqual((response.status_code, response.context['total_lands']), (200, expected))

    def test_deck_que_nao_existe_ou_endereco_quebrado_avisa_em_vez_de_quebrar(self):
        for value in ['xyz', str(uuid.uuid4())]:
            with self.subTest(value=value):
                response = self.client.get(self.url, {'deck': value})
                self.assertEqual(response.status_code, 200)
                self.assertTrue(response.context['deck_missing'])
                self.assertContains(response, 'id="deckMissing"')

    def test_deck_salvo_pesa_as_cores_e_fica_na_identidade(self):
        response = self.client.get(self.url, {'deck': str(self.deck.id), 'lands': '36'})
        context = response.context
        self.assertEqual(context['deck'], self.deck)
        self.assertEqual(context['colors'], ['W', 'G'])
        # Comandante em dobro ({G}{W} x2), urso {G}{G}, cavaleiro {G/W}{W}: W 2+2, G 2+2+1
        self.assertEqual((context['color_pips']['W'], context['color_pips']['G']), (4, 5))
        self.assertEqual(context['deck_stats'], {'current_lands': 97, 'non_land_cards': 2})
        basics = context['suggestions']['basics']
        self.assertEqual(set(basics), {'Plains', 'Forest'})
        self.assertEqual(sum(basics.values()), 24)
        self.assertGreater(basics['Forest'], basics['Plains'])
        # Só terrenos dentro da identidade e que valem no Commander, os mais jogados primeiro
        self.assertEqual([card.name for card in context['suggestions']['duals']], ['Templo Verde e Branco', 'Bosque Claro'])
        self.assertEqual([card.name for card in context['suggestions']['utility']], ['Command Tower', "Rogue's Passage"])
        self.assertContains(response, 'id="deckLands"')

    def test_deck_de_uma_cor_nao_recebe_command_tower(self):
        response = self.client.get(self.url, {'deck': str(store_deck(self.ana, 'Mono', self.chief, None, [(self.forest, 99)])[0].id)})
        suggestions = response.context['suggestions']
        self.assertEqual(suggestions['basics'], {'Forest': 25})
        self.assertEqual(suggestions['duals'], [])
        self.assertEqual([card.name for card in suggestions['utility']], ["Rogue's Passage"])

    def test_lista_colada_aceita_os_formatos_da_importacao(self):
        text = 'Commander\n1 Chefe Bicolor (TST) 12\n\nDeck\n1x Urso\n2 Forest [TST]\n1 Carta Que Nao Existe\n\nSideboard\n5 Plains\n'
        response = self.client.post(self.url, {'decklist': text, 'lands_count': '38'})
        analysis = response.context['decklist_analysis']
        self.assertEqual((analysis['total_cards'], analysis['current_lands'], analysis['non_land_cards']), (4, 2, 2))
        self.assertEqual(analysis['missing'], ['Carta Que Nao Existe'])
        self.assertEqual(response.context['colors'], ['W', 'G'])
        self.assertContains(response, 'id="listMissing"')

    def test_comandante_pelo_nome(self):
        response = self.client.get(self.url, {'commander': 'chefe bicolor'})
        self.assertEqual(response.context['commander'], self.boss)
        self.assertEqual(response.context['suggestions']['basics'], {'Plains': 12, 'Forest': 12})
        response = self.client.get(self.url, {'commander': 'ninguem'})
        self.assertIsNone(response.context['commander'])


class ExportTests(CatalogTestCase):
    """O texto exportado tem de voltar igual pela importação: cartas, quantidades, dupla e impressões."""

    def setUp(self):
        super().setUp()
        partner = 'Partner (You can have two commanders if both have partner.)'
        self.first = print_card('Dupla Verde', 'Legendary Creature \u2014 Elf', set_code='cmr', color_identity='G',
                                oracle_text=partner, commander_legal='legal')
        print_card('Dupla Verde', 'Legendary Creature \u2014 Elf', set_code='new', color_identity='G',
                   oracle_text=partner, commander_legal='legal', released_at='2026-01-01', image_normal='https://img/new.jpg')
        self.second = print_card('Dupla Azul', 'Legendary Creature \u2014 Merfolk', set_code='cmr', color_identity='U',
                                 oracle_text=partner, commander_legal='legal')
        oracle = uuid.uuid4()
        Card.objects.filter(id=self.ring.id).update(oracle_id=oracle)
        # Duas artes do Sol Ring na mesma edição: só o código da edição não diz qual é
        self.ring_default = print_card('Sol Ring', 'Artifact', set_code='sld', oracle_id=oracle, commander_legal='legal',
                                       released_at='2025-01-01', image_normal='https://img/sld1.jpg')
        self.ring_other = print_card('Sol Ring', 'Artifact', set_code='sld', oracle_id=oracle, commander_legal='legal',
                                     released_at='2024-01-01', image_normal='https://img/sld2.jpg', is_variant=True)
        self.island = print_card('Island', 'Basic Land \u2014 Island', set_code='old', color_identity='U', commander_legal='legal')
        self.new_forest = print_card('Forest', 'Basic Land \u2014 Forest', set_code='blb', color_identity='G', commander_legal='legal',
                                     released_at='2024-08-02', image_normal='https://img/blb.jpg')
        self.deck, check = store_deck(self.ana, 'Dupla', self.first, self.second, [
            (self.ring_other, 1), (self.vault, 1), (self.goldbug, 1), (self.forest, 50), (self.island, 45)])
        self.assertTrue(check.is_valid, check.messages)
        self.login(self.ana)

    def export(self, deck=None, **options):
        response = self.client.get(reverse('deck_export', args=[(deck or self.deck).id]), options)
        self.assertEqual((response.status_code, response['Content-Type']), (200, 'text/plain; charset=utf-8'))
        return response.content.decode('utf-8')

    def reimport(self, text, name='Volta'):
        """O caminho da tela: ler a lista, conferir e gravar com os ids que voltaram."""
        data = self.parse(text).json()
        self.assertEqual(data['missing'], [])
        ids = {card['name']: card['id'] for card in data['cards']}
        leaders = [ids[name] for name in data['commanders']]
        body = {'name': name, 'commander': leaders[0], 'partner': leaders[1] if len(leaders) > 1 else None, 'source': text,
                'cards': [{'id': card['id'], 'qty': card['qty']} for card in data['cards'] if card['section'] != 'commander']}
        saved = self.client.post(reverse('deck_import'), data=json.dumps(body), content_type='application/json').json()
        self.assertTrue(saved['valid'], saved)
        return Deck.objects.get(name=name)

    def printings(self, deck):
        return {dc.card_id: dc.quantity for dc in deck.cards.all()}

    def editions(self, deck):
        return {(dc.card.name, dc.card.set_code): dc.quantity for dc in deck.cards.select_related('card')}

    def test_texto_padrao_tem_secoes_e_edicao(self):
        self.assertEqual(self.export().split('\n')[:7], [
            'Commander', '1 Dupla Verde (CMR)', '1 Dupla Azul (CMR)', '', 'Deck', '50 Forest (OLD)',
            "1 Goldbug, Humanity's Ally // Goldbug, Scrappy Scout (TST)"])
        self.assertContains(self.client.get(reverse('deck_detail', args=[self.deck.id])), '1 Dupla Azul (CMR)')

    def test_ida_e_volta_com_dupla_de_comandantes(self):
        back = self.reimport(self.export(art='0'))
        self.assertEqual((back.commander, back.partner_commander), (self.first, self.second))
        self.assertEqual((back.color_identity, back.is_valid, back.card_count()), (self.deck.color_identity, True, 100))
        self.assertEqual(self.editions(back), self.editions(self.deck))
        # A edição desempata o comandante e o Forest, mas não as duas artes do Sol Ring na SLD
        self.assertEqual(self.printings(back).keys() ^ self.printings(self.deck).keys(), {self.ring_other.id, self.ring_default.id})

    def test_ida_e_volta_com_a_arte_exata(self):
        text = self.export()
        # O código só aparece na linha em que a edição não basta
        self.assertEqual([line for line in text.split('\n') if '^' in line],
                         ['1 Sol Ring (SLD) ^arte:%s^' % self.ring_other.scryfall_id.hex[:8]])
        back = self.reimport(text)
        self.assertEqual(self.printings(back), self.printings(self.deck))
        self.assertEqual((back.commander_id, back.partner_commander_id), (self.first.id, self.second.id))
        # Exportar de novo dá o mesmo texto
        self.assertEqual(self.export(back), text)
        self.assertEqual(self.client.get(reverse('deck_detail', args=[back.id])).context['export_text'], text)

    def test_arte_exata_sem_a_edicao(self):
        text = self.export(sets='0', art='1')
        self.assertIn('1 Dupla Verde ^arte:%s^' % self.first.scryfall_id.hex[:8], text)
        self.assertNotIn('(', text.replace('(TST)', ''))
        back = self.reimport(text)
        self.assertEqual(self.printings(back), self.printings(self.deck))
        self.assertEqual((back.commander_id, back.partner_commander_id), (self.first.id, self.second.id))

    def test_lista_simples_volta_com_as_mesmas_cartas(self):
        text = self.export(sections='0', sets='0', art='0')
        self.assertEqual(text.split('\n')[:3], ['1 Dupla Verde', '1 Dupla Azul', '50 Forest'])
        self.assertNotIn('Commander', text)
        # Sem seção, a importação pelo formulário recebe os comandantes pelo nome
        response = self.import_post(text, commander='Dupla Verde', partner='Dupla Azul', name='Simples')
        back = Deck.objects.get(name='Simples')
        self.assertRedirects(response, reverse('deck_detail', args=[back.id]))
        self.assertEqual(self.contents(back), self.contents(self.deck))
        self.assertEqual((back.commander.name, back.partner_commander.name, back.is_valid), ('Dupla Verde', 'Dupla Azul', True))

    def test_sem_comandante_nao_tem_titulo(self):
        text = self.export(commander='0')
        self.assertEqual(text.split('\n')[0], '50 Forest (OLD)')
        self.assertNotIn('Dupla', text)

    def test_formulario_le_as_secoes_do_texto_exportado(self):
        response = self.import_post(self.export(art='1'), commander='', name='Pelo formulario')
        back = Deck.objects.get(name='Pelo formulario')
        self.assertRedirects(response, reverse('deck_detail', args=[back.id]))
        self.assertEqual(self.printings(back), self.printings(self.deck))
        self.assertEqual((back.commander_id, back.partner_commander_id), (self.first.id, self.second.id))

    def test_exportar_pede_perfil(self):
        self.client.logout()
        self.assertEqual(self.client.get(reverse('deck_export', args=[self.deck.id])).status_code, 302)


class BuilderSaveTests(CatalogTestCase):
    """O construtor grava pelo mesmo critério da importação e do editor."""

    def setUp(self):
        super().setUp()
        self.login(self.ana)
        entry = {'id': self.chief.id, 'identity': 'G', 'name': self.chief.name}
        patcher = mock.patch('decks.builder.find_commander', return_value=entry)
        patcher.start()
        self.addCleanup(patcher.stop)

    def save(self, cards, **extra):
        body = dict(commander=self.chief.id, name='Do construtor', cards=[{'id': card.id, 'qty': qty} for card, qty in cards], **extra)
        return self.client.post(reverse('deck_builder_save'), data=json.dumps(body), content_type='application/json')

    def test_grava_deck_completo(self):
        response = self.save([(self.ring, 1), (self.forest, 98)])
        deck = Deck.objects.get(name='Do construtor')
        self.assertEqual(response.json(), {'url': '/decks/%s/' % deck.id, 'valid': True, 'count': 100})
        self.assertEqual((deck.owner, deck.is_valid, deck.card_count(), deck.color_identity), (self.ana, True, 100, 'G'))

    def test_carta_banida_fica_no_deck_como_pendencia(self):
        response = self.save([(self.banned, 1), (self.forest, 98)])
        self.assertEqual((response.status_code, response.json()['valid']), (200, False))
        deck = Deck.objects.get(name='Do construtor')
        self.assertEqual(deck.validation_errors, ['"Anel Proibido" está banida no Commander.'])
        page = self.client.get(reverse('deck_detail', args=[deck.id]))
        self.assertContains(page, 'id="deckProblems"')
        self.assertNotContains(page, 'id="playButton"')

    def test_fora_da_identidade_nao_grava(self):
        response = self.save([(self.fire, 1), (self.forest, 98)])
        self.assertEqual(response.status_code, 400)
        self.assertIn('Fire // Ice', response.json()['error'])
        self.assertFalse(Deck.objects.filter(name='Do construtor').exists())

    def test_grava_por_cima_do_proprio_deck_e_so_dele(self):
        deck, _check = store_deck(self.ana, 'Elfos', self.chief, None, [(self.forest, 99)])
        response = self.save([(self.ring, 1), (self.forest, 98)], deck=str(deck.id))
        self.assertEqual(response.json()['url'], '/decks/%s/' % deck.id)
        self.assertEqual(self.contents(Deck.objects.get(id=deck.id)), {'Sol Ring': 1, 'Forest': 98})
        self.login(self.bia)
        self.assertEqual(self.save([(self.forest, 99)], deck=str(deck.id)).status_code, 404)


class PlayButtonTests(CatalogTestCase):
    def test_so_deck_pronto_oferece_levar_para_a_mesa(self):
        self.login(self.ana)
        ready, _check = store_deck(self.ana, 'Pronto', self.chief, None, [(self.forest, 99)])
        short, _check = store_deck(self.ana, 'Curto', self.chief, None, [(self.forest, 50)])
        self.assertContains(self.client.get(reverse('deck_detail', args=[ready.id])), 'id="playButton"')
        self.assertNotContains(self.client.get(reverse('deck_detail', args=[short.id])), 'id="playButton"')


class BoardsTests(CatalogTestCase):
    """Sideboard e maybeboard: guardados com o deck, fora das 100 e de tudo o que confere ou joga o deck."""

    LIST = (
        'Commander\n1 Chefe Verde\n\nDeck\n1 Sol Ring (CMM)\n98 Forest\n\n'
        'SIDEBOARD:\n1 Fire // Ice\n1 Anel Proibido\n2 Forest\n\nMaybeboard\n1 Solar Ring of Fire\n1 Sol Ring\n')
    ARCHIDEKT = (
        '1x Chefe Verde (tst) 1 [Commander{top}]\n1x Sol Ring (cmm) 410 [Ramp]\n98x Forest (old) 300 [Land]\n'
        '1x Fire // Ice (tst) 7 [Maybeboard{noDeck}{noPrice},Removal]\n1x Anel Proibido (tst) 8 [Sideboard{noDeck}]\n'
        "1x Lim-Dul's Vault (tst) 9 [Maybeboard{noDeck}{noPrice}]\n")

    def setUp(self):
        super().setUp()
        self.deck, check = store_deck(self.ana, 'Elfos', self.chief, None, [(self.ring, 1), (self.forest, 98)], side=[
            (self.fire, 1, 'sideboard'), (self.banned, 1, 'sideboard'), (self.forest, 2, 'sideboard'),
            (self.solar, 1, 'maybeboard'), (self.ring, 1, 'maybeboard')])
        self.assertTrue(check.is_valid, check.messages)

    def boards(self, deck):
        found = {}
        for dc in deck.all_cards.select_related('card'):
            found.setdefault(dc.board, {})[dc.card.name] = dc.quantity
        return found

    SIDE = {'sideboard': {'Fire // Ice': 1, 'Anel Proibido': 1, 'Forest': 2},
            'maybeboard': {'Solar Ring of Fire': 1, 'Sol Ring': 1}}

    # ------------------------------------------------------------ modelo
    def test_o_uso_padrao_so_enxerga_a_principal(self):
        self.assertEqual(self.contents(self.deck), {'Sol Ring': 1, 'Forest': 98})
        self.assertEqual(self.deck.card_count(), 100)
        self.assertEqual(DeckCard.objects.filter(deck=self.deck).count(), 2)
        self.assertEqual(DeckCard.all_boards.filter(deck=self.deck).count(), 7)
        self.assertEqual(self.deck.side_cards.count(), 5)
        self.assertEqual(sorted(self.deck.board_cards('maybeboard').values_list('card__name', flat=True)),
                         ['Sol Ring', 'Solar Ring of Fire'])
        self.assertEqual(self.boards(self.deck), dict(self.SIDE, main={'Sol Ring': 1, 'Forest': 98}))

    def test_a_mesma_carta_na_principal_e_numa_lateral_mas_uma_vez_por_lista(self):
        from django.db import IntegrityError, transaction
        self.assertEqual(DeckCard.all_boards.filter(deck=self.deck, card=self.ring).count(), 2)
        with self.assertRaises(IntegrityError), transaction.atomic():
            DeckCard.all_boards.create(deck=self.deck, card=self.ring, board='maybeboard')

    def test_carta_criada_sem_dizer_a_lista_vai_para_a_principal(self):
        row = DeckCard.objects.create(deck=self.deck, card=self.vault)
        self.assertEqual(row.board, 'main')
        self.assertIn(row, self.deck.cards.all())

    # --------------------------------------------------------- validação
    def test_laterais_nao_contam_nas_regras(self):
        # Banida, fora da cor e repetida no sideboard: o deck continua pronto, com 100
        check = revalidate(self.deck)
        self.assertEqual((check.is_valid, check.count, check.messages), (True, 100, []))
        self.assertTrue(Deck.objects.get(id=self.deck.id).is_valid)
        call_command('revalidate_decks', stdout=StringIO())
        self.assertTrue(Deck.objects.get(id=self.deck.id).is_valid)

    def test_aviso_leve_nas_laterais(self):
        marks = service.side_marks(self.chief, None, [self.fire, self.banned, self.solar])
        self.assertEqual(marks, {self.fire.id: ['Fora da cor'], self.banned.id: ['Banida']})
        self.login(self.ana)
        page = self.client.get(reverse('deck_detail', args=[self.deck.id]))
        boards = {board['key']: board for board in page.context['side_boards']}
        self.assertEqual((boards['sideboard']['count'], boards['maybeboard']['count']), (4, 2))
        self.assertEqual({dc.card.name: list(dc.marks) for dc in boards['sideboard']['cards']},
                         {'Anel Proibido': ['Banida'], 'Fire // Ice': ['Fora da cor'], 'Forest': []})
        self.assertContains(page, 'id="playButton"')
        self.assertNotContains(page, 'id="deckProblems"')
        self.assertEqual((page.context['card_count'], len(page.context['deck_cards'])), (100, 2))

    def test_trazer_carta_proibida_para_a_principal_deixa_o_deck_pendente(self):
        self.login(self.ana)
        body = {'name': 'Elfos', 'commander': self.chief.id, 'side': [],
                'cards': [{'id': self.banned.id, 'qty': 1}, {'id': self.forest.id, 'qty': 98}]}
        check = self.client.post(reverse('deck_check'), data=json.dumps(body), content_type='application/json').json()
        self.assertEqual((check['valid'], check['marks']), (False, {'Anel Proibido': ['Banida']}))
        saved = self.client.post(reverse('deck_edit', args=[self.deck.id]), data=json.dumps(body), content_type='application/json')
        self.assertFalse(saved.json()['valid'])
        self.assertEqual(self.boards(self.deck), {'main': {'Anel Proibido': 1, 'Forest': 98}})

    # ----------------------------------------------------------- partida
    def test_partida_comeca_so_com_a_lista_principal(self):
        from game.models import GameObject
        from lobby.models import Lobby, LobbyPlayer
        other, _check = store_deck(self.bia, 'Outro', make_card('Chefe da Bia', color_identity='G'), None, [(self.forest, 99)],
                                   side=[(self.fire, 4, 'sideboard')])
        lobby = Lobby.objects.create(name='Mesa', status='waiting')
        LobbyPlayer.objects.create(lobby=lobby, player=self.ana, deck=self.deck, is_ready=True, seat_position=0)
        LobbyPlayer.objects.create(lobby=lobby, player=self.bia, deck=other, is_ready=True, seat_position=1)
        started = start_game(lobby.id)
        self.assertTrue(started['success'], started)
        objects = GameObject.objects.filter(game_id=started['game_id'])
        for profile in (self.ana, self.bia):
            mine = objects.filter(owner__player=profile)
            self.assertEqual((mine.count(), mine.filter(zone='command').count()), (100, 1))
        names = set(objects.values_list('card__name', flat=True))
        self.assertEqual(names, {'Chefe Verde', 'Chefe da Bia', 'Sol Ring', 'Forest'})
        self.assertEqual(objects.filter(owner__player=self.ana, card__name='Sol Ring').count(), 1)

    def test_montagem_antiga_da_partida_tambem(self):
        from game.models import GameObject
        from game.views import setup_game
        game = Game.objects.create(status='setup')
        GamePlayer.objects.create(game=game, player=self.ana, deck=self.deck, seat_position=0)
        setup_game(game)
        self.assertEqual(GameObject.objects.filter(game=game).count(), 100)
        self.assertFalse(GameObject.objects.filter(game=game, card__in=[self.fire, self.banned, self.solar]).exists())

    # -------------------------------------------------------- importação
    def test_lista_com_secoes_sideboard_e_maybeboard(self):
        self.login(self.ana)
        data = self.parse(self.LIST).json()
        self.assertEqual({card['name']: card['qty'] for card in data['cards']}, {'Chefe Verde': 1, 'Sol Ring': 1, 'Forest': 98})
        side = {}
        for card in data['side']:
            side.setdefault(card['section'], {})[card['name']] = card['qty']
        self.assertEqual(side, self.SIDE)
        self.assertEqual((data['missing'], data['outside']), ([], []))
        legal = {card['name']: card['legal'] for card in data['side']}
        self.assertEqual(legal['Anel Proibido'], 'banned')

    def test_outros_jeitos_de_escrever_as_secoes(self):
        reading = service.read_list('1 Chefe Verde\n\nSideboard (2)\n1 Fire // Ice\nSB: 1 Sol Ring\n\nConsidering\n1 Solar Ring of Fire\n'
                                    '\n// Talvez\n1 Anel Proibido\n\nCompanion\n1 Sol Ring\n')
        self.assertEqual([entry['card'].name for entry in reading.entries], ['Chefe Verde'])
        self.assertEqual(sorted((card.name, qty, board) for card, qty, board in reading.side_rows), [
            ('Anel Proibido', 1, 'maybeboard'), ('Fire // Ice', 1, 'sideboard'), ('Sol Ring', 1, 'sideboard'),
            ('Solar Ring of Fire', 1, 'maybeboard')])
        # Companion não é guardado: continua aparecendo como "ficou de fora"
        self.assertEqual([(section, len(lines)) for section, _label, lines in reading.outside], [('companion', 1)])

    def test_lista_do_archidekt_com_a_lista_na_categoria(self):
        self.login(self.ana)
        data = self.parse(self.ARCHIDEKT).json()
        self.assertEqual((data['missing'], data['commanders']), ([], ['Chefe Verde']))
        self.assertEqual({card['name']: card['qty'] for card in data['cards']}, {'Chefe Verde': 1, 'Sol Ring': 1, 'Forest': 98})
        self.assertEqual({card['name']: card['section'] for card in data['side']},
                         {'Fire // Ice': 'maybeboard', 'Anel Proibido': 'sideboard', "Lim-D\u00fbl's Vault": 'maybeboard'})

    def test_importar_grava_as_laterais_e_o_deck_fica_pronto(self):
        self.login(self.ana)
        data = self.parse(self.LIST).json()
        ids = {card['name']: card['id'] for card in data['cards']}
        body = {'name': 'Pela tela', 'commander': ids['Chefe Verde'], 'source': self.LIST,
                'cards': [{'id': card['id'], 'qty': card['qty']} for card in data['cards'] if card['section'] != 'commander'],
                'side': [{'id': card['id'], 'qty': card['qty'], 'board': card['section']} for card in data['side']]}
        saved = self.client.post(reverse('deck_import'), data=json.dumps(body), content_type='application/json').json()
        self.assertTrue(saved['valid'], saved)
        deck = Deck.objects.get(name='Pela tela')
        self.assertEqual(self.boards(deck), dict(self.SIDE, main={'Sol Ring': 1, 'Forest': 98}))
        self.assertEqual((deck.card_count(), deck.is_valid, deck.color_identity), (100, True, 'G'))

    def test_importar_pelo_formulario_tambem_grava_as_laterais(self):
        self.login(self.ana)
        response = self.import_post(self.LIST + '1 Carta Que Nao Existe\n', commander='', name='Pelo formulario')
        deck = Deck.objects.get(name='Pelo formulario')
        self.assertRedirects(response, reverse('deck_detail', args=[deck.id]))
        # A linha do maybeboard que não existe fica de fora sem travar o deck
        self.assertEqual(self.boards(deck), dict(self.SIDE, main={'Sol Ring': 1, 'Forest': 98}))
        self.assertTrue(deck.is_valid)

    def test_lateral_estragada_nao_grava_nada(self):
        self.login(self.ana)
        for side in ([{'id': self.fire.id, 'qty': 1, 'board': 'main'}], [{'id': 999999, 'qty': 1, 'board': 'sideboard'}], 'nada'):
            body = {'name': 'Ruim', 'commander': self.chief.id, 'cards': [{'id': self.forest.id, 'qty': 99}], 'side': side}
            response = self.client.post(reverse('deck_import'), data=json.dumps(body), content_type='application/json')
            self.assertEqual(response.status_code, 400, side)
        self.assertFalse(Deck.objects.filter(name='Ruim').exists())

    # -------------------------------------------------------- exportação
    def export(self, deck=None, **options):
        return self.client.get(reverse('deck_export', args=[(deck or self.deck).id]), options).content.decode('utf-8')

    def test_exporta_as_laterais_nas_suas_secoes(self):
        self.login(self.ana)
        text = self.export(art='0')
        self.assertEqual(text.split('\n'), [
            'Commander', '1 Chefe Verde (TST)', '', 'Deck', '98 Forest (OLD)', '1 Sol Ring (CMM)', '',
            'Sideboard', '1 Anel Proibido (TST)', '1 Fire // Ice (TST)', '2 Forest (OLD)', '',
            'Maybeboard', '1 Sol Ring (CMM)', '1 Solar Ring of Fire (TST)', ''])
        self.assertNotIn('board', self.export(side='0'))
        self.assertEqual(self.export(side='0', art='0').split('\n')[-3:], ['98 Forest (OLD)', '1 Sol Ring (CMM)', ''])
        page = self.client.get(reverse('deck_detail', args=[self.deck.id]))
        self.assertIn('Maybeboard\n1 Sol Ring (CMM)', page.context['export_text'])

    def test_ida_e_volta_sem_perder_as_laterais(self):
        self.login(self.ana)
        # Outra arte do Sol Ring no talvez: a ida e volta tem de trazer a mesma impressão
        old = print_card('Sol Ring', 'Artifact', set_code='lea', commander_legal='legal')
        other = print_card('Sol Ring', 'Artifact', set_code='lea', commander_legal='legal', is_variant=True)
        DeckCard.all_boards.filter(deck=self.deck, board='maybeboard', card=self.ring).update(card=other)
        for options in ({}, {'art': '1', 'sets': '0'}, {'sections': '0'}):
            text = self.export(**options)
            reading = service.read_list(text)
            self.assertEqual(reading.missing, [], options)
            commander = reading.commanders[0] if reading.commanders else self.chief
            back, check = store_deck(self.bia, 'Volta', commander, None, reading.rows, side=reading.side_rows)
            self.assertTrue(check.is_valid, (options, check.messages))
            self.assertEqual(self.boards(back), self.boards(self.deck), options)
            ids = lambda deck: sorted(deck.all_cards.values_list('board', 'card_id', 'quantity'))
            self.assertEqual(ids(back), ids(self.deck), options)
            # Exportar de novo dá o mesmo texto
            self.assertEqual(self.export(back, **options), text)
            back.delete()
        self.assertNotEqual(old.id, other.id)

    # ------------------------------------------------------------ editor
    def test_editor_abre_e_grava_as_tres_listas(self):
        self.login(self.ana)
        url = reverse('deck_edit', args=[self.deck.id])
        config = self.client.get(url + '?lista=maybeboard').context['config']
        self.assertEqual(config['board'], 'maybeboard')
        self.assertEqual({card['name']: card['qty'] for card in config['cards']}, {'Sol Ring': 1, 'Forest': 98})
        self.assertEqual({board: {card['name']: card['qty'] for card in cards} for board, cards in config['side'].items()}, self.SIDE)
        self.assertEqual(self.client.get(url + '?lista=qualquer').context['config']['board'], 'main')

        # Sol Ring vai do talvez... fica; Fire // Ice vai do sideboard para o talvez; o Vault entra no sideboard
        body = {'name': 'Elfos', 'commander': self.chief.id, 'cards': [{'id': self.ring.id, 'qty': 1}, {'id': self.forest.id, 'qty': 98}],
                'side': [{'id': self.fire.id, 'qty': 1, 'board': 'maybeboard'}, {'id': self.vault.id, 'qty': 1, 'board': 'sideboard'},
                         {'id': self.forest.id, 'qty': 2, 'board': 'sideboard'}, {'id': self.forest.id, 'qty': 1, 'board': 'sideboard'}]}
        saved = self.client.post(url, data=json.dumps(body), content_type='application/json').json()
        self.assertTrue(saved['valid'])
        self.assertEqual(self.boards(self.deck), {
            'main': {'Sol Ring': 1, 'Forest': 98}, 'maybeboard': {'Fire // Ice': 1},
            'sideboard': {"Lim-D\u00fbl's Vault": 1, 'Forest': 3}})

    def test_quem_grava_sem_falar_das_laterais_nao_mexe_nelas(self):
        self.login(self.ana)
        body = {'name': 'Elfos', 'commander': self.chief.id, 'cards': [{'id': self.forest.id, 'qty': 99}]}
        self.client.post(reverse('deck_edit', args=[self.deck.id]), data=json.dumps(body), content_type='application/json')
        self.assertEqual(self.boards(self.deck), dict(self.SIDE, main={'Forest': 99}))
        # O construtor troca só a lista principal
        entry = {'id': self.chief.id, 'identity': 'G', 'name': self.chief.name}
        with mock.patch('decks.builder.find_commander', return_value=entry):
            response = self.client.post(reverse('deck_builder_save'), content_type='application/json', data=json.dumps({
                'commander': self.chief.id, 'name': 'Elfos', 'deck': str(self.deck.id),
                'cards': [{'id': self.vault.id, 'qty': 1}, {'id': self.forest.id, 'qty': 98}]}))
        self.assertEqual((response.status_code, response.json()['count']), (200, 100))
        self.assertEqual(self.boards(self.deck), dict(self.SIDE, main={"Lim-D\u00fbl's Vault": 1, 'Forest': 98}))

    # ------------------------------------------- mover pela página do deck
    def move(self, card, to, board, deck=None):
        deck = deck or self.deck
        row = DeckCard.all_boards.get(deck=deck, card=card, board=board)
        return self.client.post(reverse('deck_move', args=[deck.id]), data=json.dumps({'row': row.id, 'to': to}),
                                content_type='application/json')

    def test_mover_carta_pela_pagina_do_deck(self):
        self.login(self.ana)
        page = self.client.get(reverse('deck_detail', args=[self.deck.id]))
        self.assertContains(page, 'data-move=', count=2 * 2 * 2 + 5 * 2)     # 2 da principal em 2 abas + 5 laterais, 2 destinos cada
        # Entre as laterais nada é conferido
        self.assertEqual(self.move(self.fire, 'maybeboard', 'sideboard').json()['valid'], True)
        self.assertEqual(self.boards(self.deck)['maybeboard'], {'Fire // Ice': 1, 'Solar Ring of Fire': 1, 'Sol Ring': 1})
        # Banida vai para o deck: fica pendente na hora (banida e 101 cartas) e sai da sala de espera
        from lobby.models import Lobby, LobbyPlayer
        lobby = Lobby.objects.create(name='Mesa', status='waiting')
        seat = LobbyPlayer.objects.create(lobby=lobby, player=self.ana, deck=self.deck, is_ready=True, seat_position=0)
        response = self.move(self.banned, 'main', 'sideboard')
        self.assertEqual((response.status_code, response.json()['valid']), (200, False))
        self.assertIn('pendências', response.json()['message'])
        deck = Deck.objects.get(id=self.deck.id)
        self.assertEqual((deck.is_valid, len(deck.validation_errors), deck.card_count()), (False, 2, 101))
        self.assertIn('1 Anel Proibido', deck.raw_decklist)
        seat.refresh_from_db()
        self.assertEqual((seat.deck, seat.is_ready), (None, False))
        # Volta para o sideboard: pronto de novo
        response = self.move(self.banned, 'sideboard', 'main')
        self.assertEqual((response.json()['valid'], Deck.objects.get(id=self.deck.id).is_valid), (True, True))
        self.assertIn('pronto para jogar', response.json()['message'])
        # Terreno básico soma com o que já está no deck
        self.assertEqual(self.move(self.forest, 'main', 'sideboard').status_code, 400)       # 98 + 2 passa de 99: nada some
        self.assertEqual(self.boards(self.deck)['sideboard']['Forest'], 2)
        DeckCard.objects.filter(deck=self.deck, card=self.forest).update(quantity=90)
        self.move(self.forest, 'main', 'sideboard')
        self.assertEqual(self.boards(self.deck)['main'], {'Sol Ring': 1, 'Forest': 92})
        self.assertNotIn('Forest', self.boards(self.deck)['sideboard'])

    def test_mover_o_que_nao_pode(self):
        self.login(self.ana)
        before = self.boards(self.deck)
        # Já está no deck e só vale uma cópia
        response = self.move(self.ring, 'main', 'maybeboard')
        self.assertEqual((response.status_code, response.json()['error']), (400, 'Sol Ring já está no deck.'))
        # O comandante não entra nas 99
        DeckCard.all_boards.create(deck=self.deck, card=self.chief, board='maybeboard')
        response = self.move(self.chief, 'main', 'maybeboard')
        self.assertEqual((response.status_code, response.json()['error']), (400, 'Chefe Verde já é comandante deste deck.'))
        DeckCard.all_boards.filter(deck=self.deck, card=self.chief).delete()
        # Lista desconhecida, linha de outro deck, pedido estragado
        self.assertEqual(self.move(self.fire, 'cemiterio', 'sideboard').status_code, 400)
        other, _check = store_deck(self.bia, 'Outro', self.chief, None, [(self.forest, 99)], side=[(self.solar, 1, 'sideboard')])
        foreign = DeckCard.all_boards.get(deck=other, card=self.solar)
        url = reverse('deck_move', args=[self.deck.id])
        for body in ({'row': foreign.id, 'to': 'main'}, {'row': 'x', 'to': 'main'}, {'to': 'main'}):
            self.assertEqual(self.client.post(url, data=json.dumps(body), content_type='application/json').status_code, 400, body)
        self.assertEqual(self.boards(self.deck), before)
        self.assertTrue(Deck.objects.get(id=self.deck.id).is_valid)

    def test_so_o_dono_move_e_deck_excluido_nao_muda(self):
        self.login(self.bia)
        self.assertEqual(self.move(self.fire, 'maybeboard', 'sideboard').status_code, 404)
        self.assertNotContains(self.client.get(reverse('deck_detail', args=[self.deck.id])), 'data-move=')
        make_game([(self.ana, self.deck), (self.bia, full_deck(self.bia, name='Rival'))])
        self.deck.remove()
        self.login(self.ana)
        self.assertEqual(self.move(self.fire, 'maybeboard', 'sideboard').status_code, 404)
        self.assertNotContains(self.client.get(reverse('deck_detail', args=[self.deck.id])), 'data-move=')
        self.assertEqual(self.boards(Deck.objects.get(id=self.deck.id))['sideboard'], self.SIDE['sideboard'])

    # ----------------------------------------------- páginas e arquivamento
    def test_paginas_que_contam_cartas_ignoram_as_laterais(self):
        self.login(self.ana)
        analysis = self.client.get(reverse('deck_analyzer', args=[self.deck.id])).context['analysis']
        self.assertEqual((analysis['total_cards'], analysis['type_distribution']), (100, {'Artifact': 1, 'Land': 98}))
        mana = self.client.get(reverse('mana_base_generator'), {'deck': str(self.deck.id)}).context
        self.assertEqual(mana['deck_stats'], {'current_lands': 98, 'non_land_cards': 1})
        self.assertEqual(mana['color_pips'], dict.fromkeys('WUBRG', 0))        # o Fire // Ice do sideboard não pesa
        home = self.client.get(reverse('lobby_list'))
        self.assertEqual([deck.size for deck in home.context['my_decks']], [100])
        decks = self.client.get(reverse('deck_list'))
        self.assertContains(decks, '100 cartas')
        # "Decks que usam esta carta": só quem tem a carta na lista principal
        self.assertEqual(len(self.client.get('/cards/card/%d/' % self.ring.id).context['decks_using']), 1)
        self.assertEqual(len(self.client.get('/cards/card/%d/' % self.fire.id).context['decks_using']), 0)

    def test_deck_excluido_guarda_as_laterais_e_o_apagado_leva_tudo(self):
        game, _seats = make_game([(self.ana, self.deck), (self.bia, full_deck(self.bia, name='Rival'))])
        self.assertEqual(self.deck.remove(), 'archived')
        self.assertEqual(self.boards(Deck.objects.get(id=self.deck.id)), dict(self.SIDE, main={'Sol Ring': 1, 'Forest': 98}))
        self.login(self.bia)
        page = self.client.get(reverse('deck_detail', args=[self.deck.id]))
        self.assertEqual([board['count'] for board in page.context['side_boards']], [4, 2])
        self.assertNotContains(page, '?lista=sideboard')        # ninguém edita deck excluído

        unused, _check = store_deck(self.ana, 'Sem partida', self.chief, None, [(self.forest, 99)], side=[(self.fire, 1, 'maybeboard')])
        self.assertEqual(unused.remove(), 'deleted')
        self.assertFalse(DeckCard.all_boards.filter(deck_id=unused.id).exists())

    def test_carta_so_de_lateral_nao_e_apagada_do_catalogo(self):
        from cards.management.commands import import_cards
        self.assertIn('DeckCard.all_boards', open(import_cards.__file__, encoding='utf-8').read())
        # A carta lateral segura a carta do catálogo como qualquer outra do deck
        from django.db.models import ProtectedError
        with self.assertRaises(ProtectedError):
            self.solar.delete()


class BoardMigrationTests(TransactionTestCase):
    """A migração que cria as listas põe tudo o que já existia na principal."""

    def test_cartas_antigas_ficam_na_principal(self):
        from django.db.migrations.executor import MigrationExecutor
        latest = MigrationExecutor(connection).loader.graph.leaf_nodes()
        self.addCleanup(lambda: MigrationExecutor(connection).migrate(latest))

        executor = MigrationExecutor(connection)
        executor.migrate([('decks', '0002_deck_archive')])
        # Os outros apps ficam como estão hoje; só o decks volta para antes das listas
        # (quem depende das listas, como o draft e o torneio, sai junto)
        graph, boards = executor.loader.graph, ('decks', '0003_deck_boards')
        before = [('decks', '0002_deck_archive')] + [node for node in latest
                                                     if node[0] != 'decks' and boards not in graph.forwards_plan(node)]
        old = executor.loader.project_state(before).apps
        owner = old.get_model('accounts', 'PlayerProfile').objects.create(nickname='Ana')
        OldCard = old.get_model('cards', 'Card')
        chief, ring = [OldCard.objects.create(scryfall_id=uuid.uuid4(), name=name, type_line='Artifact', set_code='tst',
                                              set_name='Teste', rarity='rare') for name in ('Chefe', 'Sol Ring')]
        deck = old.get_model('decks', 'Deck').objects.create(owner=owner, name='Antigo', commander=chief)
        old.get_model('decks', 'DeckCard').objects.create(deck=deck, card=ring, quantity=3)

        MigrationExecutor(connection).migrate(latest)
        row = DeckCard.all_boards.get(deck_id=deck.id)
        self.assertEqual((row.board, row.quantity, row.card_id), ('main', 3, ring.id))
        self.assertEqual(Deck.objects.get(id=deck.id).card_count(), 4)
        # A lateral da mesma carta convive com a principal
        DeckCard.all_boards.create(deck_id=deck.id, card_id=ring.id, board='sideboard')
        self.assertEqual(DeckCard.objects.filter(deck_id=deck.id).count(), 1)
