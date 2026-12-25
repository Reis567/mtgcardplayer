"""PAGINAS: combos (importacao, combos do deck, paginas)."""
import gzip
import json
import os
import tempfile
import uuid
from io import StringIO
from unittest import mock

from django.core.management import CommandError, call_command
from django.test import SimpleTestCase
from django.urls import reverse
from urllib3.exceptions import ProtocolError

from cards.models import Card
from decks.models import Deck, DeckCard
from game.tests import TableTestCase, make_card, make_profile

from . import data
from .models import Combo, ComboCard
from .templatetags import combo_tags


def variant(key, cards, popularity=100, **extra):
    """Uma linha do arquivo da fonte. `cards`: [(carta, quantidade, precisa ser comandante)]."""
    return {
        'id': key, 'status': 'OK', 'spoiler': False, 'legalities': {'commander': True}, 'popularity': popularity, 'identity': 'G',
        'uses': [{'card': {'name': card.name, 'oracleId': str(card.oracle_id)}, 'quantity': quantity, 'mustBeCommander': leader}
                 for card, quantity, leader in cards],
        'requires': [], 'manaNeeded': '{G}', 'easyPrerequisites': '', 'notablePrerequisites': 'You have <b>.', 'description': 'Tap {T}.\nRepeat.',
        'produces': [{'feature': {'name': 'Infinite green mana', 'status': 'S'}}, {'feature': {'name': 'Infinite untap', 'status': 'H'}}],
        **extra}


class TextTests(SimpleTestCase):
    def test_resultado_em_portugues_ou_como_na_fonte(self):
        self.assertEqual(data.result_text('Infinite creature tokens'), 'Fichas de criatura infinitas')
        self.assertEqual(data.result_text('Near-infinite damage'), 'Dano quase infinito')
        self.assertEqual(data.result_text('Infinite turns'), 'Turnos infinitos')
        self.assertEqual(data.result_text('Infinite card draw'), 'Compra de cartas infinita')
        self.assertEqual(data.result_text('Win the game'), 'Vence a partida')
        self.assertEqual(data.result_text('Infinite squirrels of doom'), 'Infinite squirrels of doom')
        for name in data.THINGS:
            self.assertNotIn('{', data.result_text('Infinite ' + name))


class ComboTestCase(TableTestCase):
    def setUp(self):
        super().setUp()
        data.forget()
        self.addCleanup(data.forget)
        self.ana = make_profile('Ana')
        self.login(self.ana)
        self.leader, self.a, self.b, self.c = (self.card(name) for name in ('Lider', 'Alfa', 'Beta', 'Gama'))

    def card(self, name):
        card = make_card(name)
        Card.objects.filter(pk=card.pk).update(oracle_id=uuid.uuid4(), color_identity='G', is_primary=True)
        return Card.objects.get(pk=card.pk)

    def deck(self, *cards):
        deck = Deck.objects.create(owner=self.ana, name='Verde', commander=self.leader, color_identity='G')
        for card, quantity in cards:
            DeckCard.objects.create(deck=deck, card=card, quantity=quantity)
        return deck

    def load(self, *variants, cut=0, **options):
        body = gzip.compress(json.dumps({'timestamp': 'x', 'variants': list(variants)}).encode())
        with tempfile.NamedTemporaryFile(suffix='.gz', delete=False) as target:
            target.write(body[:len(body) - cut] if cut else body)
        self.addCleanup(os.remove, target.name)
        out = StringIO()
        call_command('import_combos', file=target.name, stdout=out, **options)
        return out.getvalue()


class ImportTests(ComboTestCase):
    def test_grava_so_o_que_serve_e_atualiza_so_o_que_mudou(self):
        pair = [(self.a, 1, False), (self.b, 1, False)]
        rows = [variant('1-2', pair), variant('raro', pair, 5), variant('fora', pair, legalities={'commander': False}),
                variant('espera', pair, status='E'), variant('spoiler', pair, spoiler=True)]
        self.assertIn('1 na lista, 1 gravados', self.load(*rows))
        combo = Combo.objects.get()
        self.assertEqual((combo.spell_id, combo.size, combo.results, combo.identity), ('1-2', 2, ['Infinite green mana'], 'G'))
        self.assertIn('1 na lista, 0 gravados', self.load(*rows))
        self.assertEqual(Combo.objects.get().pk, combo.pk)
        self.assertIn('1 gravados', self.load(variant('1-2', pair, 200)))
        self.assertEqual((Combo.objects.get().popularity, ComboCard.objects.count()), (200, 2))

    def test_combo_que_saiu_da_fonte_some_mas_arquivo_incompleto_nao_apaga(self):
        rows = [variant('c%d' % n, [(self.a, 1, False), (self.b, 1, False)]) for n in range(10)]
        self.load(*rows)
        self.assertIn('1 apagados', self.load(*rows[:9]))
        self.assertIn('parece incompleto', self.load(*rows[:3]))
        self.assertEqual(Combo.objects.count(), 9)
        with self.assertRaises(CommandError):
            self.load(*rows[:9], cut=30)
        self.assertEqual(Combo.objects.count(), 9)


class DownloadTests(ComboTestCase):
    def test_queda_no_meio_do_download_avisa_e_nao_muda_nada(self):
        def broken(*args, **kwargs):
            yield b'\x1f\x8b'
            raise ProtocolError('caiu')
        before = Combo.objects.count()
        with mock.patch('combos.management.commands.import_combos.requests.get') as get:
            get.return_value.__enter__.return_value.raw.stream = broken
            with self.assertRaisesMessage(CommandError, 'nada mudou'):
                call_command('import_combos', stdout=StringIO())
        self.assertEqual(Combo.objects.count(), before)


class DeckCombosTests(ComboTestCase):
    def names(self, deck):
        whole, single = data.deck_combos(deck)
        keys = dict(Combo.objects.values_list('id', 'spell_id'))
        return sorted(keys[pk] for pk in whole), {keys[pk]: card.name for pk, card in single.items()}

    def test_completos_e_falta_uma(self):
        self.load(
            variant('tem', [(self.a, 1, False), (self.b, 1, False)]),
            variant('falta', [(self.a, 1, False), (self.b, 1, False), (self.c, 1, False)]),
            variant('longe', [(self.a, 1, False), (self.c, 1, False), (self.card('Delta'), 1, False)]),
            variant('outra-cor', [(self.a, 1, False), (self.c, 1, False)], identity='GU'),
            variant('lider', [(self.a, 1, False), (self.leader, 1, True)]),
            variant('lider-errado', [(self.a, 1, False), (self.b, 1, True)]),
            variant('duas-copias', [(self.a, 2, False), (self.b, 1, False)]),
        )
        self.assertEqual(self.names(self.deck((self.a, 1), (self.b, 1))), (['lider', 'tem'], {'falta': 'Gama'}))

    def test_sideboard_nao_conta_e_outra_impressao_conta(self):
        self.load(variant('tem', [(self.a, 1, False), (self.b, 1, False)]))
        other = self.card('Alfa')
        Card.objects.filter(pk=other.pk).update(oracle_id=self.a.oracle_id, is_primary=False)
        deck = self.deck((other, 1))
        DeckCard.objects.create(deck=deck, card=self.b, quantity=1, board=DeckCard.SIDEBOARD)
        self.assertEqual(self.names(deck), ([], {'tem': 'Beta'}))

    def test_carta_sem_oracle_id_nao_quebra(self):
        self.load(variant('tem', [(self.a, 1, False), (self.b, 1, False)]))
        Card.objects.filter(pk=self.c.pk).update(oracle_id=None)
        self.assertEqual(self.names(self.deck((self.c, 1))), ([], {}))


class PagesTests(ComboTestCase):
    def test_menu_so_mostra_combos_depois_da_importacao(self):
        self.assertNotContains(self.client.get(reverse('help_guide')), 'href="/combos/"')
        self.load(variant('1-2', [(self.a, 1, False), (self.b, 1, False)]))
        self.assertContains(self.client.get(reverse('help_guide')), 'href="/combos/"')
        self.assertContains(self.client.get(reverse('card_detail', args=[self.a.pk])), 'id="cardCombos"')
        self.assertNotContains(self.client.get(reverse('card_detail', args=[self.c.pk])), 'id="cardCombos"')

    def test_lista_busca_e_filtros(self):
        self.load(variant('um', [(self.a, 1, False), (self.b, 1, False)]), variant('dois', [(self.a, 1, False), (self.b, 1, False), (self.c, 1, False)], 500))
        found = lambda **params: [combo.spell_id for combo in self.client.get(reverse('combo_list'), params).context['combos']]
        self.assertEqual(found(), ['dois', 'um'])
        self.assertEqual(found(q='alfa + gama'), ['dois'])
        self.assertEqual(found(cartas='2'), ['um'])
        self.assertEqual(found(cor='U'), [])
        self.assertEqual(found(cor=['U', 'G'], page='999', cartas='x'), ['dois', 'um'])
        page = self.client.get(reverse('combo_list'))
        self.assertContains(page, 'Mana verde infinito')
        self.assertEqual(combo_tags.thousands(386879), '386.879')
        self.assertContains(page, 'You have &lt;b&gt;.')
        self.assertContains(page, 'https://commanderspellbook.com/combo/um/')

    def test_pagina_do_deck(self):
        self.load(variant('tem', [(self.a, 1, False), (self.b, 1, False)]), variant('falta', [(self.a, 1, False), (self.c, 1, False)]))
        deck = self.deck((self.a, 1), (self.b, 1))
        page = self.client.get(reverse('combo_deck'), {'deck': deck.id})
        self.assertEqual((page.context['whole_total'], page.context['missing_total']), (1, 1))
        self.assertContains(page, 'Falta no deck', count=1)
        for wanted in ('nada', str(uuid.uuid4())):
            self.assertContains(self.client.get(reverse('combo_deck'), {'deck': wanted}), 'não existe mais')

    def test_sem_perfil_vai_para_a_entrada(self):
        self.client.session.flush()
        self.client.cookies.clear()
        for name in ('combo_list', 'combo_deck'):
            self.assertEqual(self.client.get(reverse(name)).status_code, 302)
