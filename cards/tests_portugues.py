"""PORTUGUES: dados, busca e texto traduzido das cartas."""
import json
import tempfile
import uuid
from datetime import date
from io import StringIO
from pathlib import Path
from unittest import mock

from django.core.management import CommandError, call_command
from django.test import TestCase
from django.urls import reverse

from accounts.models import PlayerProfile
from accounts.views import ACCESS_SESSION_KEY, PLAYER_SESSION_KEY
from cards import portugues, printings, typo
from cards.management.commands import import_portugues as command
from cards.models import Card, CardPt
from decks import service

BOLT = 'Lightning Bolt deals 3 damage to any target.'


def make_card(name, text='', kind='Instant', oracle=None, rank=None, **extra):
    fields = dict(scryfall_id=uuid.uuid4(), name=name, type_line=kind, oracle_text=text, set_code='tst', set_name='Teste',
                  rarity='common', image_normal='https://x/normal/a.jpg', oracle_id=oracle or uuid.uuid4(),
                  edhrec_rank=rank, is_primary=True, commander_legal='legal')
    fields.update(extra)
    return Card.objects.create(**fields)


def make_pt(card, name, text='', kind='Mágica Instantânea', released=date(2022, 1, 1), back=None, others=''):
    back = back or {}
    return CardPt.objects.create(
        oracle_id=card.oracle_id, name_en=card.name, name=name, type_line=kind, text=text, set_code='tst', released_at=released,
        back_name=back.get('name', ''), back_type_line=back.get('type_line', ''), back_text=back.get('text', ''), other_names=others,
        name_key='|'.join(portugues.fold(n) for n in [name + ' ' + back.get('name', ''), *others.split('\n')] if n),
        search_text=portugues.search_key(kind, text, back.get('text', '')))


def printed(name, printed_name, text, printed_text, released='2022-01-01', oracle=None, **extra):
    return dict({
        'name': name, 'printed_name': printed_name, 'oracle_text': text, 'printed_text': printed_text,
        'printed_type_line': 'Mágica Instantânea', 'type_line': 'Instant', 'lang': 'pt', 'layout': 'normal', 'set': 'tst',
        'released_at': released, 'oracle_id': oracle or str(uuid.uuid4()), 'keywords': [],
    }, **extra)


class Base(TestCase):
    def setUp(self):
        self.forget()
        self.addCleanup(self.forget)
        self.player = PlayerProfile.objects.create(nickname='Teste')
        session = self.client.session
        session[ACCESS_SESSION_KEY] = True
        session[PLAYER_SESSION_KEY] = str(self.player.id)
        session.save()

    @staticmethod
    def forget():
        portugues.forget()
        typo.forget()
        printings.forget()
        service.forget_names()

    def seed(self):
        self.bolt = make_card('Lightning Bolt', BOLT, rank=50)
        self.helix = make_card('Lightning Helix', 'Lightning Helix deals 3 damage to any target and you gain 3 life.', rank=5)
        self.ring = make_card('Sol Ring', '{T}: Add {C}{C}.', 'Artifact', rank=1)
        self.alone = make_card('Only English', 'Draw two cards.', 'Sorcery', rank=9)
        make_pt(self.bolt, 'Raio', 'Raio causa 3 pontos de dano a qualquer alvo.')
        make_pt(self.helix, 'Hélice de Raios', 'Hélice de Raios causa 3 pontos de dano a qualquer alvo e você ganha 3 pontos de vida.')
        make_pt(self.ring, 'Anel Solar', '{T}: Adicione {C}{C}.', 'Artefato')


class ChoosePrintTests(TestCase):
    """Escolha da impressao e limpeza do texto que vem do Scryfall."""

    def test_prefere_a_que_bate_com_o_texto_atual(self):
        old = printed('Lightning Bolt', 'Raio', BOLT, 'Raio causa 3 pontos de dano à criatura ou ao jogador alvo.', '2023-01-01')
        good = printed('Lightning Bolt', 'Raio', BOLT, 'Raio causa 3 pontos de dano a qualquer alvo.', '2020-01-01')
        found = command.choose([old, good])
        self.assertEqual(found['released_at'], date(2020, 1, 1))
        self.assertIn('qualquer alvo', found['text'])

    def test_sem_texto_impresso_guarda_so_o_nome(self):
        found = command.choose([printed('Counterspell', 'Contramágica', 'Counter target spell.', None, '1997-01-01')])
        self.assertEqual((found['name'], found['text']), ('Contramágica', ''))

    def test_texto_ainda_em_ingles_nao_vale(self):
        same = printed('Tear Asunder', 'Tear Asunder', 'Exile target artifact.', 'Exile target artifact.')
        self.assertIsNone(command.choose([same]))
        self.assertFalse(portugues.is_portuguese('Whenever this creature attacks, draw a card for each of your opponents.'))
        self.assertTrue(portugues.is_portuguese('Toda vez que esta criatura atacar, compre um card.'))

    def test_verso_modal_sai_do_rodape(self):
        faces = [
            {'name': 'Umara Wizard', 'printed_name': 'Mago de Umara', 'oracle_text': 'Flying', 'printed_type_line': 'Criatura \u2014 Tritão Mago',
             'printed_text': 'Voar\nTerreno\n{T}: Adicione {U}.'},
            {'name': 'Umara Skyfalls', 'printed_name': 'Cataratas Celestes', 'oracle_text': '{T}: Add {U}.', 'printed_type_line': 'Terreno',
             'printed_text': '{T}: Adicione {U}.\nMago\n{4}{U}'}]
        found = command.choose([{'name': 'Umara Wizard // Umara Skyfalls', 'layout': 'modal_dfc', 'set': 'znr',
                                 'released_at': '2020-09-25', 'card_faces': faces, 'oracle_id': str(uuid.uuid4())}])
        self.assertEqual((found['text'], found['back_text']), ('Voar', '{T}: Adicione {U}.'))
        self.assertEqual((found['name'], found['back_name']), ('Mago de Umara', 'Cataratas Celestes'))

    def test_dividida_sem_traducao_de_uma_metade(self):
        faces = [{'name': 'Fire', 'printed_name': 'Fogo // Gelo', 'oracle_text': 'Deal 2.', 'printed_text': 'Cause 2 pontos de dano.'},
                 {'name': 'Ice', 'printed_name': 'Fogo // Gelo', 'oracle_text': 'Tap.', 'printed_text': None}]
        found = command.choose([{'name': 'Fire // Ice', 'layout': 'split', 'set': 'apc', 'released_at': '2001-06-04', 'card_faces': faces}])
        self.assertEqual((found['name'], found['back_name'], found['text']), ('Fogo', 'Gelo', ''))

    def test_marcas_e_simbolos_antigos(self):
        self.assertEqual(command.clean_text('Voar\n//PRT-Mech//\nEquipar Pirata o1\nBis {1}2'), 'Voar\nEquipar Pirata {1}\nBis {12}')

    def test_terreno_basico_fica_sem_texto(self):
        found = command.choose([printed('Island', 'Ilha', '({T}: Add {U}.)', 'U')])
        self.assertEqual((found['name'], found['text']), ('Ilha', ''))

    def test_nome_antigo_continua_achando(self):
        found = command.choose([printed('Windswept Heath', 'Urzal Ventoso', '', '', '2014-01-01'),
                                printed('Windswept Heath', 'Charneca Ventosa', '', '', '2021-01-01')])
        self.assertEqual((found['name'], found['other_names']), ('Charneca Ventosa', 'Urzal Ventoso'))


class DifferenceTests(TestCase):
    def check(self, english, portuguese, *keywords):
        return portugues.differences(english, portuguese, keywords)

    def test_o_que_acusa(self):
        self.assertEqual(self.check('Pay {2}.', 'Pague {3}.'), {'simbolos'})
        self.assertEqual(self.check('Draw two cards.', 'Compre três cards.'), {'numeros'})
        self.assertEqual(self.check('Flying', 'Alcance', 'Flying'), {'habilidades'})
        self.assertEqual(self.check(BOLT, 'Raio causa 3 pontos de dano à criatura ou ao jogador alvo.'), {'alvo'})

    def test_o_que_nao_acusa(self):
        self.assertEqual(self.check('Draw two cards. ({T}: Add {W}.)', 'Compre 2 cards.'), set())
        self.assertEqual(self.check('Proliferate twice.', 'Prolifere duas vezes.'), set())
        self.assertEqual(self.check('Exile up to that many target cards.', 'Exile até aquela quantidade de cards alvo.'), set())


class ImportTests(Base):
    def run_file(self, rows, **options):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'pt.jsonl'
            path.write_text('\n'.join(json.dumps(row) for row in rows), encoding='utf-8')
            out = StringIO()
            call_command('import_portugues', file=str(path), stdout=out, **options)
        return out.getvalue()

    def test_pode_repetir(self):
        rows = [printed('Counterspell', 'Contramágica', 'Counter target spell.', 'Anule a mágica alvo.'),
                printed('Lightning Bolt', 'Raio', BOLT, 'Raio causa 3 pontos de dano a qualquer alvo.')]
        self.assertIn('novas: 2', self.run_file(rows))
        self.assertIn('novas: 0, mudaram: 0, iguais: 2', self.run_file(rows))
        rows[0]['printed_text'] = 'Anule a mágica-alvo.'
        self.assertIn('mudaram: 1, iguais: 1', self.run_file(rows))
        self.assertEqual(CardPt.objects.count(), 2)

    def test_resposta_incompleta_nao_apaga(self):
        rows = [printed(f'Card {n:02d}', f'Carta {n:02d}', 'Counter target spell.', 'Anule a mágica alvo.') for n in range(12)]
        self.run_file(rows)
        self.assertIn('nada foi removido', self.run_file(rows[:3]))
        self.assertEqual(CardPt.objects.count(), 12)
        self.run_file(rows[:11])
        self.assertEqual(CardPt.objects.count(), 11)

    def test_paginas_e_falha_no_meio(self):
        class Answer:
            def __init__(self, status, data=None):
                self.status_code, self.data = status, data

            def json(self):
                return self.data

        first = printed('Counterspell', 'Contramágica', 'Counter target spell.', 'Anule a mágica alvo.')
        second = printed('Lightning Bolt', 'Raio', BOLT, 'Raio causa 3 pontos de dano a qualquer alvo.')
        third = printed('Aura', 'Aura', 'Draw a card.', 'Compre um card.')
        page = Answer(200, {'data': [third, first], 'has_more': True, 'next_page': 'https://api.scryfall.com/x', 'total_cards': 2})
        last = Answer(200, {'data': [second], 'has_more': False})
        with mock.patch.object(command.time, 'sleep'), mock.patch.object(command.requests.Session, 'get', side_effect=[page, Answer(429), last]) as get:
            call_command('import_portugues', stdout=StringIO())
        self.assertEqual((get.call_count, CardPt.objects.count()), (3, 3))
        CardPt.objects.all().delete()
        broken = [page] + [Answer(500)] * command.TRIES
        with mock.patch.object(command.time, 'sleep'), mock.patch.object(command.requests.Session, 'get', side_effect=broken):
            with self.assertRaises(CommandError):
                call_command('import_portugues', stdout=StringIO())
        self.assertEqual(CardPt.objects.count(), 1)         # a carta completa ficou; a do corte volta na proxima


class NameTests(Base):
    def test_exato_primeiro_e_sem_acento(self):
        self.seed()
        self.assertEqual(portugues.match_names('raio'), [self.bolt.oracle_id, self.helix.oracle_id])
        self.assertEqual(portugues.match_names('HELICE'), [self.helix.oracle_id])
        self.assertEqual(portugues.match_names('r'), [])
        self.assertEqual(portugues.name_pt(self.bolt), 'Raio')
        self.assertEqual(portugues.name_pt(self.alone), '')

    def test_texto(self):
        self.seed()
        self.assertEqual(portugues.text_pt(self.bolt)['text'], 'Raio causa 3 pontos de dano a qualquer alvo.')
        self.assertNotIn('back', portugues.text_pt(self.bolt))
        self.assertIsNone(portugues.text_pt(self.alone))

    def test_card_e_carta_sao_a_mesma_palavra(self):
        card = make_card('Divination', 'Draw two cards.', 'Sorcery')
        make_pt(card, 'Adivinhação', 'Compre dois cards.', 'Feitiço')
        for term in ('compre duas cartas', 'compre dois cards', 'comprar cartas', 'feitiço'):
            self.assertEqual([row.name for row in portugues.text_rows(term)], ['Adivinhação'], term)
        self.assertFalse(portugues.text_rows('ompre').exists())     # so comeco de palavra
        self.assertFalse(portugues.text_rows('de').exists())

    def test_avisos(self):
        self.seed()
        old = make_card('Shock', 'Shock deals 2 damage to any target.')
        row = make_pt(old, 'Choque', 'Choque causa 2 pontos de dano à criatura ou ao jogador alvo.', released=date(2003, 1, 1))
        self.assertEqual(portugues.notice(old, row)[0], 'changed')
        self.assertIn('2003', portugues.notice(old, row)[1])
        fine = make_card('Naturalize', 'Destroy target artifact or enchantment.')
        row = make_pt(fine, 'Naturalizar', 'Destrua o artefato ou encantamento alvo.', released=date(2003, 1, 1))
        self.assertEqual(portugues.notice(fine, row)[0], 'old')
        only = make_card('Counterspell', 'Counter target spell.')
        self.assertIn('Só o nome', portugues.notice(only, make_pt(only, 'Contramágica'))[1])


class SearchTests(Base):
    def names(self, url, **params):
        return [card['name'] for card in self.client.get(url, params).json()['results']]

    def test_catalogo_por_nome_e_por_efeito(self):
        self.seed()
        url = reverse('card_catalog')
        found = self.client.get(url, {'q': 'Raio'})
        self.assertEqual([card.name for card in found.context['cards']], ['Lightning Bolt', 'Lightning Helix'])
        self.assertContains(found, 'Hélice de Raios')
        self.assertEqual([card.name for card in self.client.get(url, {'oracle': 'ganhar vida'}).context['cards']], ['Lightning Helix'])
        self.assertEqual([card.name for card in self.client.get(url, {'q': 'draw two'}).context['cards']], ['Only English'])

    def test_autocompletar_editor_e_nome_na_url(self):
        self.seed()
        for url in (reverse('card_autocomplete'), reverse('deck_card_search')):
            self.assertEqual(self.names(url, q='raio'), ['Lightning Bolt', 'Lightning Helix'], url)
            self.assertEqual(self.names(url, q='anel'), ['Sol Ring'], url)
            self.assertEqual(self.names(url, q='lightning b'), ['Lightning Bolt'], url)
        self.assertEqual(self.client.get(reverse('card_autocomplete'), {'q': 'raio'}).json()['results'][0]['name_pt'], 'Raio')
        self.assertEqual(printings.find_by_name('raio'), self.bolt)
        self.assertEqual(printings.find_by_name('helice'), self.helix)

    def test_lista_colada_e_comparador(self):
        self.seed()
        reading = service.read_list('1 Raio\n1 Lightning Bolt\n1 anel solar\n1 Raoi')
        self.assertEqual([(entry['card'].name, entry['qty']) for entry in reading.entries], [('Lightning Bolt', 2), ('Sol Ring', 1)])
        self.assertEqual([line.name for line in reading.missing], ['Raoi'])
        self.assertEqual(service.suggest_names('Anel Sollar'), ['Sol Ring'])
        page = self.client.get('/decks/compare/', {'card': ['Raio', 'Sol Ring']})
        self.assertEqual([card.name for card in page.context['cards']], ['Lightning Bolt', 'Sol Ring'])

    def test_nome_repetido_em_portugues_nao_e_escolhido_sozinho(self):
        one, two = make_card('Mourning', 'x', rank=1), make_card('Grief', 'y', rank=2)
        make_pt(one, 'Luto')
        make_pt(two, 'Luto')
        reading = service.read_list('1 Luto')
        self.assertFalse(reading.entries)
        self.assertEqual(set(service.suggest_names('Luto')), {'Mourning', 'Grief'})

    def test_ingles_vence_o_portugues(self):
        english, other = make_card('Impulso', 'x'), make_card('Impulse', 'y')
        make_pt(other, 'Impulso')
        self.assertEqual(service.find_cards([('Impulso', '')]), [english])
        self.assertEqual(printings.find_by_name('Impulso'), english)

    def test_combos(self):
        from combos import data
        from combos.models import Combo, ComboCard
        self.seed()
        combo = Combo.objects.create(spell_id='1', size=2, digest='x')
        ComboCard.objects.create(combo=combo, oracle_id=self.ring.oracle_id, name='Sol Ring')
        self.assertEqual(list(data.search('anel solar')), [combo])
        self.assertFalse(data.search('raio').exists())

    def test_ficha(self):
        ask = lambda q: self.client.get(reverse('token_word'), {'q': q}).json()['word']     # noqa: E731
        self.assertEqual((ask('Tesouro'), ask('dragões'), ask('dragão'), ask('xyz')), ('treasure', 'dragon', 'dragon', ''))


class TypoTests(Base):
    """"Voce quis dizer": so quando a busca normal nao acha nada."""

    def setUp(self):
        super().setUp()
        self.seed()

    def test_distancia(self):
        for a, b, cost in (('rign', 'ring', 1), ('raoi', 'raio', 1), ('bolt', 'bolt', 0), ('blt', 'bolt', 1), ('ab', 'xyzw', 2)):
            self.assertEqual(typo.distance(a, b, 1), cost, (a, b))

    def test_nomes_parecidos(self):
        for term, name in (('sol rign', 'Sol Ring'), ('raoi', 'Lightning Bolt'), ('solring', 'Sol Ring'), ('anel solra', 'Sol Ring'),
                           ('lighning blot', 'Lightning Bolt'), ('helice de raois', 'Lightning Helix'), ('bolt lightning', 'Lightning Bolt'),
                           ('lightnign', 'Lightning Helix')):
            self.assertEqual(typo.closest(term)[:1], [name], term)

    def test_termo_certo_curto_ou_sem_nada_parecido(self):
        for term in ('sol ring', 'raio', 'light', 'xqzwk', 'ri', '', 'a' * 300, "'; --", 'draw a card'):
            self.assertEqual(typo.closest(term), [], term)

    def test_so_o_que_cabe(self):
        self.assertEqual(typo.closest('lightnign', allow={'Lightning Bolt'}), ['Lightning Bolt'])
        self.assertEqual(typo.closest('sol rign', allow={'Lightning Bolt'}), [])

    def test_paginas_oferecem_o_nome_e_mantem_os_filtros(self):
        page = self.client.get(reverse('card_catalog'), {'q': 'sol rign', 'color_mode': 'exact', 'page': '3'})
        self.assertContains(page, 'Você quis dizer')
        self.assertContains(page, 'q=Sol+Ring')
        self.assertContains(page, 'color_mode=exact')
        self.assertNotContains(page, 'page=3')
        self.assertContains(self.client.get('/cards/list/', {'search': 'raoi'}), 'search=Lightning+Bolt')
        self.assertContains(self.client.get('/cards/archetypes/', {'q': 'sol rign'}), 'Você quis dizer')
        self.assertContains(self.client.get('/cards/assistant/', {'similar_to': 'sol rign'}), 'similar_to=Sol+Ring')
        self.assertContains(self.client.get('/combos/', {'q': 'sol rign'}), 'q=Sol+Ring')
        self.assertContains(self.client.get('/decks/mana-base/', {'commander': 'sol rign'}), 'commander=Sol+Ring')
        self.assertContains(self.client.get('/decks/compare/', {'card': ['Raio', 'sol rign']}), 'card=Raio&amp;card=Sol+Ring')

    def test_busca_que_acha_nao_leva_sugestao(self):
        self.assertNotContains(self.client.get(reverse('card_catalog'), {'q': 'raio'}), 'Você quis dizer')
        for url in ('/cards/api/autocomplete/', '/decks/api/cards/'):
            found = self.client.get(url, {'q': 'raio'}).json()['results']
            self.assertTrue(found and not any(card.get('maybe') for card in found), url)

    def test_listas_marcam_as_parecidas(self):
        for url in ('/cards/api/autocomplete/', '/decks/api/cards/'):
            for term, name in (('sol rign', 'Sol Ring'), ('raoi', 'Lightning Bolt')):
                found = self.client.get(url, {'q': term}).json()['results']
                self.assertEqual((found[0]['name'], found[0]['maybe']), (name, True), url)
            self.assertEqual(self.client.get(url, {'q': 'xqzwk'}).json()['results'], [])

    def test_ficha_de_nome_parecido(self):
        for term, word in (('tesoro', 'treasure'), ('golbin', 'goblin'), ('dragoa', 'dragon'), ('treasure', ''), ('xqzwk', '')):
            self.assertEqual(self.client.get('/cards/api/ficha/', {'q': term, 'perto': '1'}).json()['word'], word, term)


class TextApiTests(Base):
    def test_por_carta_e_por_impressao(self):
        self.seed()
        url = reverse('card_text')
        data = self.client.get(url, {'ids': f'{self.bolt.id},{self.alone.scryfall_id},999999,abc,\u00b2'}).json()['cards']
        self.assertEqual(set(data), {str(self.bolt.id), str(self.alone.scryfall_id)})
        self.assertEqual(data[str(self.bolt.id)]['pt']['name'], 'Raio')
        self.assertEqual(data[str(self.bolt.id)]['en']['text'], BOLT)
        self.assertIsNone(data[str(self.alone.scryfall_id)]['pt'])
        self.assertEqual(self.client.get(url).json(), {'cards': {}})

    def test_duas_faces(self):
        card = make_card('Front // Back', 'Flying', 'Creature // Land', layout='modal_dfc', back_face_name='Back',
                         back_face_type_line='Land', back_face_oracle_text='{T}: Add {U}.')
        make_pt(card, 'Frente', 'Voar', back={'name': 'Verso', 'type_line': 'Terreno', 'text': '{T}: Adicione {U}.'})
        data = self.client.get(reverse('card_text'), {'ids': card.id}).json()['cards'][str(card.id)]
        self.assertTrue(data['flips'])
        self.assertEqual((data['en']['name'], data['en']['type_line'], data['en']['back']['name']), ('Front', 'Creature', 'Back'))
        self.assertEqual(data['pt']['back']['text'], '{T}: Adicione {U}.')
        self.assertEqual(portugues.name_pt(card), 'Frente // Verso')

    def test_pagina_da_carta(self):
        self.seed()
        page = self.client.get(reverse('card_detail', args=[self.bolt.id]))
        self.assertContains(page, 'Raio causa 3 pontos de dano a qualquer alvo.')
        self.assertContains(page, 'class="ct-switch"')
        page = self.client.get(reverse('card_detail', args=[self.alone.id]))
        self.assertContains(page, 'Esta carta não saiu em português')
        self.assertNotContains(page, 'class="ct-switch"')
