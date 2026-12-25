"""MEDICO: leitura das partidas, exames, receita e aplicacao no deck. Sem rede."""
import json
import uuid
from datetime import datetime, timedelta, timezone as tz

from django.test import SimpleTestCase
from django.urls import reverse
from django.utils import timezone

from cards.models import Card
from cards.tests_usage import CatalogCase
from decks.models import Deck, DeckCard
from decks.service import check_cards
from game.models import Game, GameAction, GameObject, GamePlayer
from game.tests import make_card, make_deck, make_profile

from . import exames, partidas, receita, service
from .lista import Lista, fix_roles, only_mana, tapped

ATRAXA = "Atraxa, Praetors' Voice"


# ------------------------------------------------------------------ leitura do registro
class Log:
    """Monta um registro de partida, uma jogada por segundo (longe o bastante para nao se juntarem)."""

    def __init__(self):
        self.rows, self.at = [], datetime(2026, 1, 1, tzinfo=tz.utc)

    def add(self, who, kind, data=None, text=''):
        self.at += timedelta(seconds=30)
        self.rows.append((who, kind, data or {}, text, self.at))
        return self

    def turn(self, name):
        return self.add(None, 'turn_change', {}, f'Turno - {name}')

    def draw(self, name, who='a'):
        return self.add(who, 'draw', {'card': name, 'count': 1})

    def move(self, name, source, target, who='a', **extra):
        return self.add(who, 'zone_change', dict({'card': name, 'from': source, 'to': target}, **extra))

    def rounds(self, count):
        for _turn in range(count):
            self.turn('Bia').turn('Ana')
        return self


SEATS = [{'id': 'a', 'pos': 0, 'name': 'Ana'}, {'id': 'b', 'pos': 1, 'name': 'Bia'}]


def things(**zones):
    """zone='Carta A,Carta B' -> objetos no fim da partida. Terreno comeca com "Terreno"."""
    found = []
    for zone, names in zones.items():
        for name in names.split(','):
            kind = 'Basic Land' if name.startswith('Terreno') else 'Instant' if name.startswith('Raio') else \
                'Legendary Creature' if name == 'Chefe' else 'Creature'
            found.append({'name': name, 'type': kind, 'zone': zone, 'commander': name == 'Chefe'})
    return found


def read(log, objects):
    return partidas.read_seat(log.rows, SEATS[0], SEATS, objects)


class ReadSeatTests(SimpleTestCase):
    def start(self):
        return Log().add(None, 'starting_player', {'seat': 0}, 'Ana começa')

    def test_carta_comprada_e_presa(self):
        log = self.start().rounds(1).draw('Urso').rounds(4)
        card = read(log, things(hand='Urso'))['cards']['Urso']
        self.assertEqual(card['held'], (4, True))
        self.assertTrue(card['seen'])
        self.assertFalse(card['table'])

    def test_mao_inicial_se_deduz(self):
        exam = read(self.start().rounds(4), things(hand='Urso', library='Lobo'))
        self.assertEqual(exam['turns'], 5)
        self.assertTrue(exam['cards']['Urso']['seen'])
        self.assertTrue(exam['cards']['Urso']['held'][1])
        self.assertFalse(exam['cards']['Lobo']['seen'])

    def test_entrada_sem_nome_vira_pelo_menos(self):
        log = self.start().rounds(1).move('uma carta', 'library', 'hand').rounds(3)
        self.assertEqual(read(log, things(hand='Urso'))['cards']['Urso']['held'], (3, False))

    def test_primeiro_turno_sem_registro_do_sorteio(self):
        # Bia e a segunda a jogar: o turno que faltou no registro foi da Ana
        self.assertEqual(read(Log().turn('Bia').turn('Ana'), things(library='Urso'))['turns'], 2)
        self.assertEqual(read(Log().turn('Ana').turn('Bia').turn('Ana'), things(library='Urso'))['turns'], 2)

    def test_da_mao_para_o_cemiterio(self):
        log = self.start().move('Raio', 'hand', 'graveyard').move('Urso', 'hand', 'graveyard')
        cards = read(log, things(graveyard='Raio,Urso'))['cards']
        self.assertTrue(cards['Raio']['used'])
        self.assertTrue(cards['Urso']['dropped'])
        self.assertFalse(cards['Urso']['table'])

    def test_jogada_desfeita_nao_conta(self):
        log = self.start().rounds(1).draw('Urso').add('a', 'manual', {'undo': 'draw_card'}, 'desfez').rounds(4)
        exam = read(log, things(library='Urso'))
        self.assertFalse(exam['cards']['Urso']['seen'])
        self.assertFalse(exam['loose'])

    def test_desfazer_sem_par_nao_da_tempo(self):
        log = self.start().rounds(1).add('a', 'manual', {'undo': 'coisa_antiga'}, 'desfez').rounds(4)
        exam = read(log, things(hand='Urso'))
        self.assertTrue(exam['loose'])
        self.assertTrue(exam['cards']['Urso']['final_hand'])
        self.assertIsNone(exam['cards']['Urso']['held'])

    def test_comandante_terreno_e_adversario(self):
        log = self.start()
        for number in range(1, 5):
            log.move(f'Terreno {number}', 'hand', 'battlefield').rounds(1)
        log.move('Chefe', 'command', 'battlefield').move('Lobo', 'hand', 'battlefield', who='b')
        exam = read(log, things(battlefield='Terreno 1,Terreno 2,Terreno 3,Terreno 4,Chefe', library='Lobo'))
        self.assertEqual((exam['first_cast'], exam['casts']), (5, 1))
        self.assertEqual(max(exam['lands'].values()), 4)
        self.assertIsNone(partidas.land_trouble(exam))
        self.assertFalse(exam['cards']['Lobo']['table'])

    def test_travou_de_terreno(self):
        log = self.start().move('Terreno 1', 'hand', 'battlefield').move('Terreno 2', 'hand', 'battlefield').rounds(5)
        trouble = partidas.land_trouble(read(log, things(battlefield='Terreno 1,Terreno 2')))
        self.assertEqual((trouble['turn'], trouble['lands']), (4, 2))
        self.assertEqual(partidas.land_trouble(read(self.start().rounds(5), things(library='Urso'))), 'unknown')


# ------------------------------------------------------------------ textos das cartas
class TextTests(SimpleTestCase):
    def test_terreno_virado_e_terreno_util(self):
        def land(text):
            return Card(name='Terra', type_line='Land', oracle_text=text)
        self.assertEqual(tapped(land('This land enters tapped.\n{T}: Add {G} or {W}.')), 'sempre')
        self.assertEqual(tapped(land('This land enters tapped unless you control two or more other lands.\n{T}: Add {G}.')), 'as vezes')
        self.assertFalse(tapped(land('{T}: Add {G}.')))
        self.assertTrue(only_mana(land('This land enters tapped.\nWhen this land enters, scry 1.\n{T}: Add {G} or {W}.')))
        self.assertFalse(only_mana(land("This land enters tapped.\nWhen this land enters, exile target player's graveyard.\n{T}: Add {B}.")))

    def test_aura_que_neutraliza_e_remocao(self):
        self.assertIn('removal', fix_roles([], 'enchanted creature is an insect and loses all other abilities.', 'Enchantment — Aura'))

    def test_chance(self):
        self.assertAlmostEqual(exames.chance(99, 10), 1)
        self.assertEqual(exames.chance(0, 10), 0)
        self.assertAlmostEqual(exames.chance(36, 1), 36 / 99)


# ------------------------------------------------------------------ deck de verdade (catalogo pequeno)
class DoctorCase(CatalogCase):
    def setUp(self):
        super().setUp()
        partidas._seat_cache.clear()
        self.other = make_profile('Bia')
        self.deck = self.make('Superamigos')
        self.login(self.profile)

    def make(self, name, spells=62, lands=37, owner=None):
        """Deck da Atraxa: cartas legais e na cor, das menos jogadas para as mais jogadas, e basicos."""
        leader = self.card(ATRAXA)
        deck = Deck.objects.create(owner=owner or self.profile, name=name, commander=leader, color_identity='WUBG')
        allowed = set('WUBG')
        rows = []
        for card in Card.objects.filter(commander_legal='legal').exclude(type_line__contains='Land').order_by('-edhrec_rank', 'name'):
            if card.id != leader.id and not {c for c in card.color_identity if c in 'WUBRG'} - allowed:
                rows.append(card)
        DeckCard.objects.bulk_create([DeckCard(deck=deck, card=card) for card in rows[:spells]])
        basics = [Card.objects.filter(name=basic).first() or make_card(
            basic, 'Basic Land — ' + basic, oracle_text='({T}: Add {%s}.)' % color, color_identity=color, commander_legal='legal',
            oracle_id=uuid.uuid4()) for basic, color in (('Forest', 'G'), ('Island', 'U'), ('Plains', 'W'), ('Swamp', 'B'))]
        for index, card in enumerate(basics):
            quantity = lands // 4 + (index < lands % 4)
            if quantity:
                DeckCard.objects.create(deck=deck, card=card, quantity=quantity)
        return deck

    def page(self, deck=None, **query):
        return self.client.get(reverse('medico_deck', args=[(deck or self.deck).id]), query)

    def post(self, name, body, deck=None):
        return self.client.post(reverse(name, args=[(deck or self.deck).id]), json.dumps(body), content_type='application/json')

    def names(self, deck=None):
        return {row.card.name: row.quantity for row in (deck or self.deck).cards.select_related('card')}


class RecipeTests(DoctorCase):
    def recipe(self, deck=None, budget=0, **kwargs):
        lista = Lista(deck or self.deck)
        check = check_cards(lista.deck.commander, None, [(item.card, item.qty) for item in lista.items])
        exams = exames.all_exams(lista, check)
        return lista, receita.Receita(lista, {}, check, budget=budget, exams=exams, **kwargs).write()

    def test_troca_legal_na_cor_e_sem_repetir(self):
        lista, recipe = self.recipe()
        rows = [row for group in recipe['groups'] for row in group['rows']]
        self.assertTrue(rows)
        ins = [row['card'].id for row in rows if row['card']]
        self.assertEqual(len(ins), len(set(ins)))
        for row in rows:
            self.assertTrue(row['reason'].endswith('.'))
            self.assertNotIn('None', row['reason'])
            if row['card']:
                self.assertEqual(row['card'].commander_legal, 'legal')
                self.assertFalse({c for c in row['card'].color_identity if c in 'WUBRG'} - set('WUBG'))
                self.assertNotIn(row['card'].name, self.names())
            if row['kind'] == 'troca' and row['out'].roles:
                self.assertTrue(set(row['out'].roles) & set(row['in'].roles), row['token'])

    def test_teto_de_preco(self):
        _lista, recipe = self.recipe(budget=2)
        for group in recipe['groups']:
            for row in group['rows']:
                self.assertLessEqual(row['price_value'], 2)

    def test_carta_protegida_nao_sai(self):
        lista, recipe = self.recipe()
        outs = {row['out'].key for group in recipe['groups'] for row in group['rows'] if row['kind'] == 'troca'}
        self.assertTrue(outs)
        check = check_cards(lista.deck.commander, None, [(item.card, item.qty) for item in lista.items])
        again = receita.Receita(lista, {}, check, combos=outs, budget=0, exams=exames.all_exams(lista, check)).write()
        self.assertFalse(outs & {row['out'].key for group in again['groups'] for row in group['rows'] if row['kind'] == 'troca'})

    def test_uma_partida_so_nao_condena(self):
        lista = Lista(self.deck)
        doctor = receita.Receita(lista, {}, None)
        item = next(item for item in lista.spells if not doctor.is_reply(item))
        base = doctor.item_value(item)
        fact = {'stuck': 1, 'seen': 1, 'table': 0, 'games': 1}
        doctor.facts = {item.name: fact}
        self.assertEqual(doctor.item_value(item), base)
        self.assertNotIn('presa', doctor.out_words(item))
        fact.update(stuck=2, seen=3, games=3)
        self.assertLess(doctor.item_value(item), base)
        self.assertIn('2 de 3 partidas', doctor.out_words(item))

    def test_banida_sai_primeiro(self):
        card = make_card('Lótus Proibida', 'Artifact', commander_legal='banned', color_identity='', oracle_id=uuid.uuid4())
        DeckCard.objects.create(deck=self.deck, card=card)
        _lista, recipe = self.recipe()
        self.assertEqual(recipe['groups'][0]['id'], 'regra')
        self.assertEqual(recipe['groups'][0]['rows'][0]['out'].name, 'Lótus Proibida')

    def test_incompleto_recebe_cartas_e_terrenos(self):
        deck = self.make('Meio deck', spells=25, lands=10)
        _lista, recipe = self.recipe(deck)
        self.assertEqual([group['id'] for group in recipe['groups']], ['entra'])
        rows = recipe['groups'][0]['rows']
        self.assertTrue(any('Land' in row['card'].type_line for row in rows))
        self.assertTrue(any('Land' not in row['card'].type_line for row in rows))


# ------------------------------------------------------------------ pagina
class PageTests(DoctorCase):
    def play(self, deck=None, pilot=None, status='finished', kind='normal', rounds=5):
        """Partida em que "presa" ficou na mao ate o fim."""
        deck, pilot = deck or self.deck, pilot or self.profile
        rival = self.other if pilot != self.other else self.profile
        game = Game.objects.create(status=status, turn_number=1, kind=kind, finished_at=timezone.now() if status == 'finished' else None)
        seat = GamePlayer.objects.create(game=game, player=pilot, deck=deck, seat_position=0)
        GamePlayer.objects.create(game=game, player=rival, deck=make_deck(rival, 'Rival ' + uuid.uuid4().hex[:4]), seat_position=1)
        cards = [row.card for row in deck.cards.select_related('card').order_by('card__name') if 'Land' not in row.card.type_line
                 and 'Instant' not in row.card.type_line and 'Sorcery' not in row.card.type_line]
        for index, card in enumerate(cards):
            GameObject.objects.create(game=game, card=card, owner=seat, controller=seat, zone='hand' if index == 0 else 'library')
        base = timezone.now()

        def act(kind, text, who=None, **data):
            nonlocal base
            row = GameAction.objects.create(game=game, player=who, action_type=kind, data=data, display_text=text, turn_number=1, phase='main1')
            base += timedelta(seconds=20)
            GameAction.objects.filter(id=row.id).update(timestamp=base)
        act('starting_player', 'começa', seat=0)
        act('draw', 'comprou', seat, card=cards[0].name)
        for _round in range(rounds):
            act('turn_change', f'Turno - {rival.nickname}')
            act('turn_change', f'Turno - {pilot.nickname}')
        self.stuck = cards[0].name.split(' // ')[0]
        return game

    def test_sem_partida(self):
        page = self.page()
        self.assertContains(page, 'id="mdNoGames"')
        self.assertContains(page, 'data-exam="mana"')
        self.assertContains(page, 'class="btn btn-primary btn-sm md-do"')

    def test_partida_mostra_amostra_e_indicio(self):
        self.play()
        self.play(rounds=1)
        page = self.page()
        self.assertEqual((page.context['games']['games'], page.context['games']['total']), (1, 2))
        self.assertContains(page, 'Indício')
        self.assertContains(page, '1 de 2 partidas')
        self.assertEqual([fact['name'].split(' // ')[0] for fact in page.context['games']['stuck']], [self.stuck])
        self.assertContains(page, '<b>1 de 1</b>')

    def test_so_partidas_curtas(self):
        self.play(rounds=1)
        self.assertContains(self.page(), 'id="mdShortGames"')

    def test_partida_em_andamento_teste_e_maquina_ficam_fora(self):
        self.play(status='active')
        for kind in ('test', 'solo'):
            self.play(kind=kind)
        self.assertEqual(self.page().context['games']['total'], 0)

    def test_mao_so_para_quem_pilotou(self):
        self.play()
        self.login(self.other)
        page = self.page()
        games = page.context['games']
        self.assertEqual((games['games'], games['mine'], games['stuck']), (1, 0, []))
        self.assertTrue(all(not fact['seen'] and not fact['stuck'] and fact['wait'] is None and not fact['dropped']
                            for fact in games['evidence'].values()))
        self.assertContains(page, 'Só quem pilotou')

    def test_dono_nao_ve_a_mao_de_quem_pegou_emprestado(self):
        self.play(pilot=self.other)
        games = self.page().context['games']
        self.assertEqual((games['mine'], games['others'], games['stuck']), (0, 1, []))

    def test_deck_de_outro_e_so_leitura(self):
        self.login(self.other)
        page = self.page()
        self.assertContains(page, 'id="mdReadOnly"')
        for piece in ('md-do"', 'id="mdCopy"', 'data-copy', 'id="mdDone"'):
            self.assertNotContains(page, piece)

    def test_incompleto_vazio_e_arquivado(self):
        half = self.page(self.make('Meio', spells=20, lands=5))
        self.assertContains(half, 'Para completar o deck')
        empty = self.page(self.make('Vazio', spells=0, lands=0))
        self.assertContains(empty, 'id="mdSmall"')
        self.deck.is_archived = True
        self.deck.save()
        self.assertRedirects(self.page(), reverse('medico') + '?sumiu=1')
        self.assertContains(self.client.get(reverse('medico') + '?sumiu=1'), 'id="mdGone"')

    def test_deck_de_draft_fica_de_fora(self):
        deck = Deck.objects.create(owner=self.profile, name='Meu draft', format='limited', color_identity='G')
        self.assertRedirects(self.page(deck), reverse('medico') + '?sumiu=1')
        self.assertNotContains(self.client.get(reverse('medico')), 'Meu draft')
        self.assertEqual(self.post('medico_copiar', {}, deck).status_code, 404)
        self.assertEqual(self.post('medico_trocar', {'in': '1'}, deck).status_code, 404)

    def test_sem_indice_a_pagina_abre(self):
        from unittest import mock
        with mock.patch('medico.lista.S.get_index', return_value=None):
            page = self.page()
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, 'id="mdPending"')

    def test_nome_escapado_e_teto_invalido(self):
        Deck.objects.filter(id=self.deck.id).update(name='<script>x</script>')
        page = self.page(teto='abc')
        self.assertNotContains(page, '<script>x</script>')
        self.assertEqual(page.context['budget'], receita.BUDGET_DEFAULT)

    def test_escolha_e_entrada(self):
        self.assertContains(self.client.get(reverse('medico')), 'Superamigos')
        self.assertContains(self.client.get(reverse('deck_detail', args=[self.deck.id])), 'id="doctorButton"')
        self.client.logout()
        self.assertEqual(self.page().status_code, 302)

    def test_consultas_nao_crescem_com_as_cartas(self):
        self.play()
        self.page()
        with self.assertNumQueries(FewerThan(60)):
            self.page()


class FewerThan(int):
    """assertNumQueries com teto em vez de numero exato."""

    def __eq__(self, other):
        return other < int(self)

    __hash__ = int.__hash__


# ------------------------------------------------------------------ aplicar
class ApplyTests(DoctorCase):
    def swap_row(self):
        page = self.page(teto=0)
        return next(row for group in page.context['recipe']['groups'] for row in group['rows'] if row['kind'] == 'troca')

    def body(self, row, **extra):
        return dict({'out': str(row['out'].card.id), 'in': str(row['card'].id), 'qty': 1, 'count': 99}, **extra)

    def test_trocar_e_desfazer(self):
        before, row = self.names(), self.swap_row()
        answer = self.post('medico_trocar', self.body(row))
        self.assertEqual(answer.status_code, 200, answer.content)
        after = self.names()
        self.assertNotIn(row['out'].name, after)
        self.assertEqual(after[row['card'].name], 1)
        self.assertEqual(sum(after.values()), 99)
        self.deck.refresh_from_db()
        self.assertIn(row['card'].name, self.deck.raw_decklist)
        self.assertContains(self.page(), answer.json()['done']['id'])
        undone = self.post('medico_desfazer', {'id': answer.json()['done']['id']})
        self.assertEqual(undone.status_code, 200)
        self.assertEqual(self.names(), before)
        self.assertEqual(self.post('medico_desfazer', {'id': answer.json()['done']['id']}).status_code, 409)

    def test_abrir_a_pagina_nao_muda_o_deck(self):
        before = (self.names(), Deck.objects.get(id=self.deck.id).updated_at)
        self.page()
        self.assertEqual((self.names(), Deck.objects.get(id=self.deck.id).updated_at), before)

    def test_clique_duplo_e_pagina_velha(self):
        row = self.swap_row()
        self.assertEqual(self.post('medico_trocar', self.body(row)).status_code, 200)
        again = self.post('medico_trocar', self.body(row))
        self.assertEqual((again.status_code, again.json()['reload']), (409, True))
        forest = Card.objects.get(name='Forest')
        self.assertEqual(self.post('medico_trocar', {'in': str(forest.id), 'qty': 2, 'count': 90}).status_code, 409)
        self.assertEqual(sum(self.names().values()), 99)

    def test_basico_soma_e_volta(self):
        forest, start = Card.objects.get(name='Forest'), self.names()['Forest']
        answer = self.post('medico_trocar', {'in': str(forest.id), 'qty': 3, 'count': 99})
        self.assertEqual((self.names()['Forest'], answer.json()['count'], answer.json()['valid']), (start + 3, 102, False))
        self.post('medico_desfazer', {'id': answer.json()['done']['id']})
        self.assertEqual(self.names()['Forest'], start)

    def test_so_o_dono(self):
        row, before = self.swap_row(), self.names()
        self.login(self.other)
        self.assertEqual(self.post('medico_trocar', self.body(row)).status_code, 403)
        self.assertEqual(self.post('medico_desfazer', {'id': 'x'}).status_code, 403)
        self.assertEqual(self.post('medico_copiar', {}).status_code, 403)
        self.assertEqual(self.names(), before)
        self.client.logout()
        self.assertIn(self.post('medico_trocar', self.body(row)).status_code, (302, 401, 403))

    def test_carta_que_nao_vale(self):
        red = make_card('Goblin', 'Creature', color_identity='R', commander_legal='legal', oracle_id=uuid.uuid4())
        banned = make_card('Proibida', 'Artifact', color_identity='', commander_legal='banned', oracle_id=uuid.uuid4())
        before = self.names()
        out = str(self.deck.cards.first().card_id)
        for card in (red, banned, self.deck.commander):
            self.assertEqual(self.post('medico_trocar', {'out': out, 'in': str(card.id)}).status_code, 400)
        for body in ({}, {'out': 'x'}, {'in': '999999999'}, {'out': out, 'qty': -1}, [1]):
            self.assertEqual(self.post('medico_trocar', body).status_code, 400, body)
        self.assertEqual(self.names(), before)

    def test_desfazer_depois_de_editar_por_fora(self):
        row = self.swap_row()
        answer = self.post('medico_trocar', self.body(row))
        self.deck.cards.filter(card=row['card']).delete()
        before = self.names()
        gone = self.post('medico_desfazer', {'id': answer.json()['done']['id']})
        self.assertEqual(gone.status_code, 409)
        self.assertEqual(self.names(), before)

    def test_copia(self):
        side = self.card('Sol Ring') if not self.deck.cards.filter(card__name='Sol Ring').exists() else self.deck.cards.first().card
        DeckCard.all_boards.create(deck=self.deck, card=side, board='maybeboard')
        first, second = (self.post('medico_copiar', {}).json() for _time in range(2))
        self.assertEqual((first['name'], second['name']), ('Superamigos (médico)', 'Superamigos (médico 2)'))
        copy = Deck.objects.get(name='Superamigos (médico)')
        self.assertEqual(self.names(copy), self.names())
        self.assertEqual(copy.side_cards.count(), 1)
        self.assertEqual(self.page(copy).status_code, 200)

    def test_sessao_nao_cresce(self):
        session = {}
        for number in range(12):
            service.remember(session, number, [{'id': str(index)} for index in range(50)])
        self.assertEqual(len(session[service.SESSION]), service.KEEP_DECKS)
        self.assertEqual(len(service.done(session, 11)), service.KEEP_SWAPS)
