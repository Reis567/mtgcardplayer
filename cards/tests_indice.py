"""Indice de comandantes: arquivo vazio no disco nao vale, e a tela diz que esta preparando."""
import pickle
import tempfile
from pathlib import Path
from unittest import mock

from django.urls import reverse

from cards import commanders
from game.tests import TableTestCase, make_card, make_profile

FULL = {'entries': [{'id': 1, 'name': 'Lider'}]}


class SavedIndexTests(TableTestCase):
    def setUp(self):
        super().setUp()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.file = Path(folder.name) / 'commander-index.pickle'
        for patch in (mock.patch.object(commanders, '_cache_file', lambda: self.file),
                      mock.patch.object(commanders, '_TESTING', False)):
            patch.start()
            self.addCleanup(patch.stop)

    def write(self, index):
        self.file.write_bytes(pickle.dumps({'signature': (0, None, 0), 'code': commanders._code_version(), 'index': index}))

    def test_indice_vazio_no_disco_e_ignorado(self):
        self.write({'entries': []})
        self.assertIsNone(commanders._load_saved())
        self.write(FULL)
        self.assertEqual(commanders._load_saved()[1], FULL)

    def test_indice_vazio_nao_e_gravado(self):
        commanders._save((0, None, 0), {'entries': []})
        self.assertFalse(self.file.exists())
        commanders._save((1, 1, 1), FULL)
        self.assertTrue(self.file.exists())

    def test_testes_nao_mexem_no_disco(self):
        with mock.patch.object(commanders, '_TESTING', True):
            commanders._save((1, 1, 1), FULL)
            self.assertFalse(self.file.exists())
            self.write(FULL)
            self.assertIsNone(commanders._load_saved())

    def test_sem_indice_comeca_a_montar_e_responde_ja(self):
        with mock.patch.dict(commanders._cache, {'index': None, 'building': False}), \
                mock.patch.object(commanders, '_refresh_in_background') as start:
            self.assertFalse(commanders.ready())
            start.assert_called_once()


class PreparingPageTests(TableTestCase):
    def setUp(self):
        super().setUp()
        self.login(make_profile('Ana'))
        make_card('Lider de Teste', 'Legendary Creature — Bear', color_identity='G')

    def test_tela_diz_que_esta_preparando(self):
        with mock.patch.object(commanders, 'ready', return_value=False):
            for name in ('commander_ideas', 'deck_builder'):
                page = self.client.get(reverse(name))
                self.assertContains(page, 'Preparando a lista de comandantes')
                self.assertNotContains(page, 'Nenhum comandante')
            self.assertEqual(self.client.get(reverse('commander_ideas'), {'partial': 1}).json(), {'building': True})
