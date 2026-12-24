import json
import uuid
from datetime import timedelta
from io import StringIO
from unittest import mock

from django.core.management import call_command
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from accounts.views import ACCESS_SESSION_KEY
from cards.models import Card
from game.models import Game, GameAction, GamePlayer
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
        self.assertLessEqual(len(many), 14)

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
    def test_precisa_de_perfil(self):
        self.assertEqual(self.parse('1 Sol Ring').status_code, 302)     # sem o código da mesa
        session = self.client.session
        session[ACCESS_SESSION_KEY] = True
        session.save()
        self.assertIn(self.parse('1 Sol Ring').status_code, (302, 401))     # com o código, sem perfil

    def test_devolve_achadas_e_nao_achadas(self):
        self.login(self.ana)
        data = self.parse('1 sol ring\n2 Forest\n3 forest\n1 Ring\n1 Anel Proibido').json()
        cards = {card['name']: card for card in data['cards']}
        self.assertEqual(cards['Forest']['qty'], 5)
        self.assertEqual((cards['Sol Ring']['found'], cards['Sol Ring']['id']), (True, self.ring.id))
        self.assertFalse(cards['Ring']['found'])
        self.assertEqual(cards['Anel Proibido']['legal'], 'banned')
        self.assertEqual(len(data['cards']), 4)

    def test_lista_vazia_ou_estragada(self):
        self.login(self.ana)
        self.assertIn('error', self.parse('   ').json())
        response = self.client.post(reverse('deck_parse'), data='{nada', content_type='application/json')
        self.assertIn('error', response.json())
