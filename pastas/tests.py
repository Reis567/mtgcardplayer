"""PASTAS: guardar, organizar, permissoes e levar para um deck."""
import re
import uuid
from datetime import timedelta
from pathlib import Path

from django.conf import settings
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from cards.models import Card
from decks.models import DeckCard
from decks.service import forget_names
from game.models import Game, GameAction, GamePlayer
from game.tests import TableTestCase, make_card, make_deck, make_profile

from . import service
from .models import Folder


class FolderCase(TableTestCase):
    def setUp(self):
        forget_names()
        self.addCleanup(forget_names)
        self.ana, self.bia = make_profile('Ana'), make_profile('Bia')
        self.login(self.ana)
        self.bolt = make_card('Lightning Bolt', 'Instant', color_identity='R', oracle_id=uuid.uuid4())
        self.elf = make_card('Llanowar Elves', 'Creature', color_identity='G', oracle_id=uuid.uuid4())
        self.ring = make_card('Sol Ring', 'Artifact', oracle_id=uuid.uuid4())

    def post(self, path, data=None):
        return self.client.post('/pastas/api/' + path, data or {}, content_type='application/json')

    def folder(self, *cards, owner=None, name='Ideias', **fields):
        folder = Folder.objects.create(owner=owner or self.ana, name=name, **fields)
        service.put(folder, [(card, '') for card in cards])
        return folder

    def names(self, folder):
        return list(service.cards_in(folder).values_list('name', flat=True))


class SaveTests(FolderCase):
    def test_um_toque_sem_pasta_cria_a_primeira(self):
        answer = self.post('guardar/', {'card': self.bolt.id}).json()
        self.assertTrue(answer['added'])
        folder = Folder.objects.get(owner=self.ana)
        self.assertEqual(folder.name, service.FIRST_NAME)
        self.assertEqual(self.names(folder), ['Lightning Bolt'])

    def test_um_toque_vai_para_a_ultima_pasta_usada(self):
        first, second = self.folder(name='Um'), self.folder(name='Dois')
        Folder.objects.filter(id=first.id).update(created_at=second.created_at - timedelta(seconds=1))      # o relogio do Windows empata
        self.assertEqual(self.post('guardar/', {'card': self.bolt.id}).json()['folder']['name'], 'Dois')
        self.post('guardar/', {'card': self.ring.id, 'folder': str(first.id)})
        self.assertEqual(self.post('guardar/', {'card': self.elf.id}).json()['folder']['name'], 'Um')
        self.assertEqual(self.names(second), ['Lightning Bolt'])

    def test_outra_impressao_e_a_mesma_carta(self):
        other = make_card('Lightning Bolt', 'Instant', oracle_id=self.bolt.oracle_id)
        folder = self.folder(self.bolt)
        self.assertFalse(self.post('guardar/', {'card': other.id}).json()['added'])
        self.assertEqual(folder.rows.count(), 1)
        state = self.post('estado/', {'cards': [other.id, self.elf.id]}).json()
        self.assertEqual(state['saved'], {str(other.id): [str(folder.id)], str(self.elf.id): []})
        self.post('tirar/', {'card': other.id, 'folder': str(folder.id)})
        self.assertEqual(folder.rows.count(), 0)

    def test_estado_nao_conta_pasta_dos_outros(self):
        self.folder(self.bolt, owner=self.bia, shared=True)
        state = self.post('estado/', {'cards': [self.bolt.id]}).json()
        self.assertEqual((state['folders'], state['saved']), ([], {str(self.bolt.id): []}))

    def test_estado_faz_poucas_consultas(self):
        self.folder(self.bolt, self.elf)
        with self.assertNumQueries(6):      # sessao, perfil (duas), cartas, linhas, pastas
            self.post('estado/', {'cards': [self.bolt.id, self.elf.id, self.ring.id]})

    def test_pedido_torto_nao_vira_erro_500(self):
        for path, data in (('guardar/', {}), ('guardar/', {'card': 'x'}), ('guardar/', {'card': 999999}), ('estado/', {'cards': 'x'}),
                           ('estado/', {'cards': [None]}), ('tirar/', {'card': self.bolt.id, 'folder': 'x'}), ('criar/', {'name': '  '}),
                           ('criar/', {'name': 'A', 'commander': 'x'}), ('criar/', {'name': 'A', 'deck': 'x'})):
            self.assertEqual(self.post(path, data).status_code, 400, (path, data))
        self.assertEqual(self.client.get('/pastas/api/estado/').status_code, 405)

    def test_exige_csrf(self):
        client = Client(enforce_csrf_checks=True)
        client.cookies = self.client.cookies
        self.assertEqual(client.post('/pastas/api/guardar/', {'card': self.bolt.id}, content_type='application/json').status_code, 403)
        self.assertFalse(Folder.objects.exists())


class PermissionTests(FolderCase):
    ACTIONS = ('editar', 'apagar', 'tirar', 'devolver', 'mover', 'anotar', 'ordenar', 'colar')

    def test_pasta_privada_dos_outros_responde_404_em_tudo(self):
        folder, deck = self.folder(self.bolt, owner=self.bia), make_deck(self.ana, 'Meu')
        for url in (reverse('pasta', args=[folder.id]), reverse('pasta_exportar', args=[folder.id])):
            self.assertEqual(self.client.get(url).status_code, 404)
        for action in self.ACTIONS + ('copiar', f'deck/{deck.id}'):
            self.assertEqual(self.post(f'{folder.id}/{action}/', {'action': 'conferir'}).status_code, 404, action)
        for path, data in (('guardar/', {'card': self.elf.id, 'folder': str(folder.id)}), ('tirar/', {'card': self.bolt.id, 'folder': str(folder.id)}),
                           (f'{folder.id}/restaurar/', {})):
            self.assertEqual(self.post(path, data).status_code, 400)
        self.assertEqual(self.names(folder), ['Lightning Bolt'])
        self.assertNotContains(self.client.get('/pastas/'), str(folder.id))

    def test_pasta_do_grupo_se_ve_e_copia_mas_nao_se_muda(self):
        folder, mine = self.folder(self.bolt, owner=self.bia, shared=True), self.folder(name='Minha')
        self.assertContains(self.client.get('/pastas/'), str(folder.id))
        page = self.client.get(reverse('pasta', args=[folder.id]))
        self.assertContains(page, 'Lightning Bolt')
        self.assertNotContains(page, 'data-do="edit"')
        for action in self.ACTIONS:
            self.assertEqual(self.post(f'{folder.id}/{action}/').status_code, 404, action)
        self.assertEqual(self.post(f'{folder.id}/copiar/', {'cards': [self.bolt.id], 'to': str(mine.id)}).status_code, 200)
        self.assertEqual((self.names(mine), self.names(folder)), (['Lightning Bolt'],) * 2)

    def test_perfil_oculto_nao_mostra_pasta(self):
        folder = self.folder(owner=self.bia, shared=True)
        type(self.bia).objects.filter(id=self.bia.id).update(active=False)
        self.assertEqual(self.client.get(reverse('pasta', args=[folder.id])).status_code, 404)

    def test_sem_perfil_nao_entra(self):
        self.assertEqual(Client().post('/pastas/api/estado/', {}, content_type='application/json').status_code, 401)


class FolderTests(FolderCase):
    def test_criar_editar_e_nome_repetido(self):
        deck = make_deck(self.ana, 'Doctor')
        answer = self.post('criar/', {'name': '  Ideias   pro Doctor ', 'deck': str(deck.id), 'commander': deck.commander_id, 'shared': True}).json()
        folder = Folder.objects.get(id=answer['id'])
        self.assertEqual((folder.name, folder.deck, folder.shared), ('Ideias pro Doctor', deck, True))
        self.assertEqual(self.post('criar/', {'name': 'idéias PRO doctor'}).status_code, 400)
        self.assertEqual(self.post(f'{folder.id}/editar/', {'name': 'Ideias pro Doctor', 'note': 'x'}).status_code, 200)
        folder.refresh_from_db()
        self.assertEqual((folder.note, folder.deck, folder.shared), ('x', None, False))
        page = self.client.get(answer['url'])
        self.assertContains(page, f'?pasta={folder.id}')

    def test_deck_dos_outros_nao_liga(self):
        self.assertEqual(self.post('criar/', {'name': 'A', 'deck': str(make_deck(self.bia, 'Dela').id)}).status_code, 400)

    def test_apagar_e_desfazer(self):
        folder = self.folder(self.bolt)
        self.post(f'{folder.id}/apagar/')
        self.assertEqual(self.client.get(reverse('pasta', args=[folder.id])).status_code, 404)
        self.assertEqual(self.post('estado/', {'cards': [self.bolt.id]}).json()['saved'], {str(self.bolt.id): []})
        self.assertEqual(self.post(f'{folder.id}/restaurar/').status_code, 200)
        self.assertEqual(self.names(folder), ['Lightning Bolt'])

    def test_apagada_ha_dias_sai_do_banco(self):
        old, new = self.folder(name='Velha', removed_at=timezone.now() - timedelta(days=8)), self.folder(name='Nova')
        self.post(f'{new.id}/apagar/')
        self.assertEqual(list(Folder.objects.all()), [new])
        self.assertFalse(Folder.objects.filter(id=old.id).exists())

    def test_tirar_e_devolver_no_mesmo_lugar(self):
        folder = self.folder(self.bolt, self.elf, self.ring)
        self.post(f'{folder.id}/anotar/', {'card': self.elf.id, 'note': ' boa  cedo '})
        taken = self.post(f'{folder.id}/tirar/', {'cards': [self.elf.id]}).json()['taken']
        self.assertEqual(self.names(folder), ['Lightning Bolt', 'Sol Ring'])
        self.post(f'{folder.id}/devolver/', {'items': taken})
        self.assertEqual(self.names(folder), ['Lightning Bolt', 'Llanowar Elves', 'Sol Ring'])
        self.assertEqual(folder.rows.get(card=self.elf).note, 'boa cedo')

    def test_mover_copiar_e_ordenar(self):
        one, two = self.folder(self.bolt, self.elf, name='Um'), self.folder(self.bolt, name='Dois')
        answer = self.post(f'{one.id}/mover/', {'cards': [self.bolt.id, self.elf.id], 'to': str(two.id)}).json()
        self.assertEqual(answer['added'], [self.elf.id])
        self.assertIn('já estava lá', answer['message'])
        self.assertEqual((self.names(one), self.names(two)), ([], ['Lightning Bolt', 'Llanowar Elves']))
        self.post(f'{two.id}/copiar/', {'cards': [self.elf.id], 'to': str(one.id)})
        self.assertEqual((self.names(one), len(self.names(two))), (['Llanowar Elves'], 2))
        self.post(f'{two.id}/ordenar/', {'cards': [self.elf.id, self.bolt.id]})
        self.assertEqual(self.names(two), ['Llanowar Elves', 'Lightning Bolt'])
        other = self.folder(owner=self.bia, shared=True)
        self.assertEqual(self.post(f'{two.id}/copiar/', {'cards': [self.elf.id], 'to': str(other.id)}).status_code, 400)

    def test_colar_e_exportar_se_entendem(self):
        folder = self.folder(self.bolt)
        answer = self.post(f'{folder.id}/colar/', {'text': '1 Lightning Bolt\n4x Sol Ring\nLlanowar Elvez\n'}).json()
        self.assertEqual((answer['added'], answer['repeated']), (1, ['Lightning Bolt']))
        self.assertEqual(answer['missing'], [{'line': 'Llanowar Elvez', 'near': ['Llanowar Elves']}])
        text = self.client.get(reverse('pasta_exportar', args=[folder.id])).content.decode()
        self.assertEqual(text, '1 Lightning Bolt\n1 Sol Ring\n')
        again = self.folder(name='Outra')
        self.assertEqual(self.post(f'{again.id}/colar/', {'text': text}).json()['added'], 2)

    def test_limite_de_cartas(self):
        old, service.MAX_CARDS = service.MAX_CARDS, 2
        self.addCleanup(setattr, service, 'MAX_CARDS', old)
        folder = self.folder(self.bolt, self.elf)
        self.assertEqual(self.post('guardar/', {'card': self.ring.id}).status_code, 400)
        self.assertEqual(folder.rows.count(), 2)

    def test_estante_nao_consulta_por_pasta(self):
        self.folder(self.bolt, name='Um')
        self.client.get('/pastas/')
        with self.assertNumQueries(8):
            self.client.get('/pastas/')
        for number in range(6):
            self.folder(self.bolt, self.elf, name=f'P{number}')
        with self.assertNumQueries(8):
            self.client.get('/pastas/')


class DeckTests(FolderCase):
    def setUp(self):
        super().setUp()
        Card.objects.all().update(commander_legal='legal')
        self.chief = make_card('Chefe Verde', color_identity='G', oracle_id=uuid.uuid4(), oracle_text='', commander_legal='legal')
        self.forest = make_card('Forest', 'Basic Land — Forest', color_identity='G', oracle_id=uuid.uuid4(), commander_legal='legal')
        self.ban = make_card('Proibida', 'Artifact', oracle_id=uuid.uuid4(), commander_legal='banned')
        self.deck = make_deck(self.ana, 'Verde', self.chief)
        DeckCard.objects.create(deck=self.deck, card=self.ring)
        DeckCard.objects.create(deck=self.deck, card=self.forest, quantity=5)
        self.pack = self.folder(self.bolt, self.elf, self.ring, self.chief, self.forest, self.ban)

    def ask(self, deck=None, **data):
        return self.post(f'{self.pack.id}/deck/{(deck or self.deck).id}/', data)

    def test_conferir_diz_por_que_nao_entra_e_nao_grava(self):
        answer = self.ask(action='conferir').json()
        self.assertEqual(answer['count'], 7)
        found = {Card.objects.get(id=key).name: item['problem'] for key, item in answer['items'].items()}
        self.assertEqual(found, {'Lightning Bolt': 'cor', 'Llanowar Elves': '', 'Sol Ring': 'repetida', 'Chefe Verde': 'comandante', 'Forest': '', 'Proibida': 'banida'})
        self.assertEqual(self.deck.cards.count(), 2)

    def test_adicionar_e_desfazer(self):
        DeckCard.all_boards.create(deck=self.deck, card=self.bolt, board='maybeboard')
        answer = self.ask(action='adicionar', cards=[self.elf.id, self.forest.id], board='main', count=7).json()
        self.assertEqual(answer['count'], 9)
        self.assertEqual(self.deck.cards.get(card=self.forest).quantity, 6)
        self.assertEqual(self.deck.side_cards.count(), 1)
        self.assertEqual(self.ask(action='desfazer', cards=answer['cards'], board='main').status_code, 200)
        self.assertEqual(sorted(self.deck.cards.values_list('card__name', 'quantity')), [('Forest', 5), ('Sol Ring', 1)])

    def test_o_que_nao_cabe_nao_entra_nem_pela_metade(self):
        for card in (self.bolt, self.ring, self.chief, self.ban):
            self.assertEqual(self.ask(action='adicionar', cards=[self.elf.id, card.id], board='main', count=7).status_code, 400)
        self.assertEqual(self.deck.cards.count(), 2)
        self.assertEqual(self.ask(action='adicionar', cards=[self.bolt.id], board='maybeboard', count=7).status_code, 200)
        self.assertEqual(self.ask(action='adicionar', cards=[self.bolt.id], board='maybeboard', count=7).status_code, 400)

    def test_passar_de_100_pede_confirmacao(self):
        self.deck.cards.filter(card=self.forest).update(quantity=98)
        self.assertIn('101', self.ask(action='adicionar', cards=[self.elf.id], board='main', count=100).json()['error'])
        self.assertEqual(self.ask(action='adicionar', cards=[self.elf.id], board='main', count=100, over=True).status_code, 200)

    def test_deck_mudado_no_meio_ou_de_outra_pessoa(self):
        self.assertEqual(self.ask(action='adicionar', cards=[self.elf.id], board='main', count=6).status_code, 400)
        other = make_deck(self.bia, 'Dela', self.chief)
        for data in ({'action': 'conferir'}, {'action': 'adicionar', 'cards': [self.elf.id], 'board': 'main', 'count': 1},
                     {'action': 'desfazer', 'cards': [self.elf.id], 'board': 'main'}):
            self.assertEqual(self.ask(other, **data).status_code, 400)
        self.assertEqual(other.cards.count(), 0)
        self.assertEqual(self.ask(cards=[self.elf.id]).status_code, 400)


class ReviewTests(FolderCase):
    """Rever depois: marca na mesa, aparece no deck, e de mais ninguem."""

    def setUp(self):
        super().setUp()
        self.deck = make_deck(self.ana, 'Verde', self.elf)
        self.theirs = make_deck(self.bia, 'Dela', self.elf)
        self.game = Game.objects.create()
        for seat, deck in enumerate((self.deck, self.theirs)):
            GamePlayer.objects.create(game=self.game, player=deck.owner, deck=deck, seat_position=seat)

    def mark(self, card, game=None):
        return self.client.post(reverse('pastas_rever'), {'card': card.id, 'game': str(game or self.game.id)}, content_type='application/json')

    def test_marca_uma_vez_e_aparece_so_no_deck_de_quem_marcou(self):
        before = GameAction.objects.count()
        self.assertTrue(self.mark(self.ring).json()['added'])
        self.assertFalse(self.mark(self.ring).json()['added'])
        self.assertTrue(self.mark(self.bolt).json()['added'])
        folder = Folder.objects.get()
        self.assertEqual((folder.name, folder.deck, folder.owner, folder.shared, folder.rows.count()), ('Rever: Verde', self.deck, self.ana, False, 2))
        self.assertEqual(GameAction.objects.count(), before)
        page = reverse('deck_detail', args=[self.deck.id])
        self.assertContains(self.client.get(page), 'id="pastaRever"')
        self.assertContains(self.client.get(reverse('game_summary', args=[self.game.id])), 'Rever 2 cartas marcadas')
        self.login(self.bia)
        self.assertNotContains(self.client.get(page), 'pastaRever')
        self.assertNotContains(self.client.get(reverse('game_summary', args=[self.game.id])), 'marcadas')
        self.assertEqual(self.client.get(reverse('pasta', args=[folder.id])).status_code, 404)

    def test_nunca_vira_do_grupo_nem_a_pasta_do_proximo_toque(self):
        self.mark(self.ring)
        folder = Folder.objects.get()
        self.client.post(reverse('pasta_acao', args=[folder.id, 'editar']), {'name': 'Pensar', 'shared': True, 'deck': ''}, content_type='application/json')
        folder.refresh_from_db()
        self.assertEqual((folder.name, folder.shared, folder.deck), ('Pensar', False, self.deck))
        self.assertEqual(service.save_card(self.ana, self.bolt.id)[0].name, service.FIRST_NAME)

    def test_fora_da_partida_nao_marca_e_apagada_nasce_outra(self):
        self.assertEqual(self.mark(self.ring, uuid.uuid4()).status_code, 400)
        self.assertEqual(self.mark(self.ring, 'x').status_code, 400)
        self.mark(self.ring)
        old = Folder.objects.get()
        service.remove(old)
        self.assertTrue(self.mark(self.ring).json()['added'])
        self.assertEqual(self.client.post(reverse('pasta_restaurar', args=[old.id]), {}, content_type='application/json').status_code, 400)
        self.assertEqual(service.owned(self.ana).count(), 1)


class ButtonTests(FolderCase):
    """O botao esta em cada tela onde aparece carta."""

    def test_telas_do_servidor(self):
        deck = make_deck(self.ana, 'Verde', self.elf)
        DeckCard.objects.create(deck=deck, card=self.ring)
        tag = f'data-pasta-card="{self.ring.id}"'
        for url in (reverse('card_detail', args=[self.ring.id]), reverse('deck_detail', args=[deck.id]), reverse('card_list'),
                    '/decks/compare/?card=Sol+Ring&card=Llanowar+Elves'):
            self.assertContains(self.client.get(url), tag, msg_prefix=url)
        self.assertContains(self.client.get('/lobby/'), 'js/pastas.js')

    def test_modelos_com_o_botao(self):
        base = Path(settings.BASE_DIR)
        for name in ('cards/templates/cards/card_catalog.html', 'cards/templates/cards/card_assistant.html', 'cards/templates/cards/set_detail.html',
                     'cards/templates/cards/archetype_finder.html', 'cards/templates/cards/includes/commander_tiles.html',
                     'cards/templates/cards/includes/related_js.html', 'combos/templates/combos/_combo.html', 'decks/templates/decks/deck_edit.html',
                     'decks/templates/decks/hand_test.html', 'decks/templates/decks/mana_base_generator.html', 'decks/templates/decks/deck_analyzer.html',
                     'game/templates/game/game_summary.html', 'accounts/templates/accounts/group.html', 'accounts/templates/accounts/profile_detail.html'):
            self.assertIn('data-pasta-card', (base / name).read_text(encoding='utf-8'), name)
        table = (base / 'game/templates/game/game.html').read_text(encoding='utf-8')
        # Junção de frentes ja perdeu bloco nesse arquivo: folha do celular, tres menus e carta ampliada
        self.assertEqual(len(re.findall(r'Pastas\.(?:button|plainButton|menuItem)\(', table)), 5)
        self.assertEqual(len(re.findall(r'Pastas\.scan\(', table)), 3)
        for name in ('replay.js', 'draft-common.js', 'torneio.js'):
            self.assertIn('Pastas.button(', (base / 'static/js' / name).read_text(encoding='utf-8'), name)
