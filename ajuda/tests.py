"""PAGINAS: o Guia do app nao pode ficar velho em relacao ao codigo da mesa.

Estes testes leem os arquivos de verdade (game.html, os .js da mesa, os modelos das outras
paginas) e conferem que cada rotulo citado no guia existe la e que as teclas do guia sao
as do `switch` de teclado da mesa. Se alguem trocar um rotulo ou uma tecla na mesa, o
teste falha aqui e diz o que corrigir em ajuda/guide.py.
"""
import re
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase
from django.urls import reverse

from engine import assist
from engine.bot import LEVEL_NAMES, LEVEL_NOTES, LEVELS, LIMITS
from game.history import KEEP_HOURS, SOLO_KEEP_DAYS
from game.tests import TableTestCase, make_profile
from realtime.consumers import UNDOABLE

from . import guide
from .templatetags.ajuda_tags import plain, rich

ROOT = Path(settings.BASE_DIR)
# Onde os rotulos da tela estao escritos
SOURCES = (
    'game/templates/game/*.html', 'static/js/*.js', 'lobby/templates/lobby/*.html', 'decks/templates/decks/*.html',
    'accounts/templates/accounts/*.html', 'engine/assist/__init__.py', 'engine/bot/__init__.py', 'lobby/solo.py',
    'realtime/consumers.py', 'game/history.py', 'draft/templates/draft/*.html', 'templates/includes/navbar.html', 'treino/templates/treino/*.html',
    'medico/templates/medico/*.html', 'laboratorio/templates/laboratorio/*.html',
)
LETTER = 'A-Za-zÀ-ÿ0-9'


def corpus():
    return '\n'.join(path.read_text(encoding='utf-8') for pattern in SOURCES for path in sorted(ROOT.glob(pattern)))


def table_page():
    return (ROOT / 'game/templates/game/game.html').read_text(encoding='utf-8')


class GuideMatchesCodeTests(SimpleTestCase):
    def test_todo_rotulo_citado_existe_escrito_assim_no_codigo(self):
        text = corpus()
        labels = sorted({label for chunk in guide.all_text() for label in re.findall(r'\[\[(.+?)\]\]', str(chunk))})
        self.assertGreater(len(labels), 100)
        missing = [label for label in labels
                   if not re.search('(?<![%s])%s(?![%s])' % (LETTER, re.escape(label), LETTER), text)]
        self.assertEqual(missing, [], 'rotulos do guia que nao existem mais na tela')

    def test_as_teclas_do_guia_sao_as_do_teclado_da_mesa(self):
        page = table_page()
        start = page.index('switch(e.key.toLowerCase()) {')
        handler = page[start:page.index('// Flip all selected double-faced cards', start)]
        in_code = set(re.findall(r"case '([a-z]+)':", handler))
        in_guide = {key for key, _, _ in guide.TABLE_KEYS}
        self.assertEqual(in_guide, in_code)
        self.assertEqual(len(guide.TABLE_KEYS), len(in_guide))          # nenhuma tecla repetida

    def test_cada_tecla_faz_o_que_o_guia_diz(self):
        page = table_page()
        calls = {'d': 'drawCard()', 'n': 'nextPhase()', 'p': 'nextTurn()', 'u': 'untapAll()', 's': 'shuffleLibrary()',
                 'l': 'showLibraryMenu()', 'g': "showZoneViewer('graveyard')", 'e': "showZoneViewer('exile')",
                 'f': 'flipSelectedCards()', 'c': 'toggleSidebar()', 'q': 'toggleEmoteBar()', 'r': 'openDiceModal()',
                 'x': 'clearAllArrows()', 'h': 'openGuideModal()', 'k': 'openKeywordsModal()'}
        for key, call in calls.items():
            line = next(line for line in page.splitlines() if line.strip().startswith("case '%s':" % key))
            self.assertIn(call, line, key)
        # Desfazer e Ctrl+Z (ou Cmd+Z), fora do switch
        self.assertRegex(page, r"\(e\.ctrlKey \|\| e\.metaKey\).*e\.key\.toLowerCase\(\) === 'z'")

    def test_teclas_de_quem_assiste(self):
        found = re.search(r"if \(!\[([^\]]+)\]\.includes\(e\.key\.toLowerCase\(\)\)\) e\.stopImmediatePropagation", table_page())
        self.assertEqual(tuple(re.findall(r"'([a-z]+)'", found.group(1))), guide.SPECTATOR_KEYS)

    def test_teclas_do_replay(self):
        script = (ROOT / 'static/js/replay.js').read_text(encoding='utf-8')
        for key in ("'ArrowLeft'", "'ArrowRight'", "'Home'", "'End'", "','", "'.'", "' '", "'f'"):
            self.assertIn('event.key === ' + key, script, key)

    def test_numeros_citados_no_guia_vem_do_codigo(self):
        text = ' '.join(str(chunk) for chunk in guide.all_text())
        self.assertIn('é apagada %d horas depois de encerrada' % KEEP_HOURS, text)
        self.assertIn('fica guardada por %d dias' % SOLO_KEEP_DAYS, text)
        from lobby.models import Lobby
        from lobby.views import WATCH_HOURS
        from realtime.consumers import ABSENT_PASS_SECONDS, UNDO_DEPTH, mulligan_free
        self.assertIn('as últimas %d jogadas' % UNDO_DEPTH, text)
        self.assertEqual((WATCH_HOURS, ABSENT_PASS_SECONDS), (12, 60))       # "ultimas 12 horas", "mais de um minuto"
        self.assertEqual((mulligan_free(3), mulligan_free(2)), (1, 0))       # "com 3 ou mais o primeiro e gratis"
        self.assertEqual(Lobby._meta.get_field('min_players').default, 2)    # "pelo menos 2 jogadores"


class GuideContentTests(SimpleTestCase):
    def setUp(self):
        self.sections = guide.build_guide()

    def test_secoes_na_ordem_com_ancoras_unicas(self):
        ids = [section['id'] for section in self.sections]
        self.assertEqual(ids, list(guide.ORDER))
        self.assertEqual(len(ids), len(set(ids)))
        for section in self.sections:
            self.assertTrue(section['title'] and section['icon'] and section['blocks'], section['id'])

    def test_assistentes_niveis_e_limites_vem_do_codigo_das_outras_frentes(self):
        by_id = {section['id']: section for section in self.sections}
        text = ' '.join(str(chunk) for chunk in guide.all_text([by_id['assistentes']]))
        titles = [block['title'] for block in by_id['assistentes']['blocks']]
        for module in assist.MODULES:
            self.assertIn('%s · %s' % (module['name'], module['title']), titles)
            self.assertIn(module['description'], text)
        solo = ' '.join(str(chunk) for chunk in guide.all_text([by_id['contra-a-maquina']]))
        for level in LEVELS:
            self.assertIn(LEVEL_NAMES[level], solo)
            self.assertIn(LEVEL_NOTES[level], solo)
        for limit in LIMITS:
            self.assertIn(limit, solo)
        undo = ' '.join(str(chunk) for chunk in guide.all_text([by_id['desfazer']]))
        for label in UNDOABLE.values():
            self.assertIn(label, undo)

    def test_marcas_viram_html_sem_deixar_passar_html_do_texto(self):
        html = rich('Use [[Abrir <b>mesa</b>]] e ((Ctrl+Z)) <script>x</script>')
        self.assertEqual(html, 'Use <b class="ui-label">Abrir &lt;b&gt;mesa&lt;/b&gt;</b> e <kbd class="kbd">Ctrl+Z</kbd> '
                               '&lt;script&gt;x&lt;/script&gt;')
        self.assertEqual(plain('Use [[Abrir mesa]] e ((Ctrl+Z))'), 'Use Abrir mesa e Ctrl+Z')


class GuidePageTests(TableTestCase):
    def test_sem_perfil_vai_para_a_entrada(self):
        response = self.client.get(reverse('help_guide'))
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response['Location'].startswith(reverse('login')))

    def test_pagina_com_todas_as_secoes_busca_e_indice(self):
        self.login(make_profile('Ana'))
        response = self.client.get(reverse('help_guide'))
        self.assertEqual(response.status_code, 200)
        for section in guide.build_guide():
            self.assertContains(response, 'id="%s"' % section['id'])
            self.assertContains(response, 'href="#%s"' % section['id'])
        self.assertContains(response, 'id="guideSearch"')
        self.assertContains(response, '<kbd class="kbd">Ctrl+Z</kbd>')
        self.assertContains(response, '<b class="ui-label">Abrir mesa</b>')
        self.assertNotContains(response, '[[')
        self.assertNotContains(response, '((')

    def test_menu_e_configuracoes_da_mesa_levam_ao_guia(self):
        self.login(make_profile('Ana'))
        response = self.client.get(reverse('help_guide'))
        self.assertContains(response, 'href="/ajuda/" class="menu-item is-active"')
        self.assertRegex(table_page(), r'id="settingsHelp">\s*<a href="/ajuda/" target="_blank" rel="noopener"')
