"""A pergunta "resolve?": o bot conjura, a mesa responde, e so entao a jogada vale (windows.py)."""
import random

from game.models import Game, GameObject, GamePlayer
from realtime import consumers

from . import seats, turn, windows
from .tests import BotTableBase, make_card


class WindowBase(BotTableBase):
    levels = ('bom',)

    def setUp(self):
        super().setUp()
        for gp in (self.me, self.bot):
            self.clear(gp)
        seats.change(self.game.id, lambda state: state.update(asking='always'))
        self.turn_of(self.bot)

    def give(self, gp, card, zone='hand', **extra):
        return GameObject.objects.create(game=self.game, card=card, owner=gp, controller=gp, zone=zone, **extra)

    def ask(self):
        return windows.current(self.state())

    def reply(self, value, gp=None, **extra):
        ask = self.ask() or {}
        result = self.act(gp or self.me, 'bot_control', {'op': 'answer', 'id': ask.get('id'), 'value': value, **extra})
        self.assertTrue(result.get('success'), result)
        return result

    def until_ask(self):
        self.assertEqual(self.run_bot()[-1], 'wait')
        return self.ask()

    def bolt(self):
        return make_card('Raio de teste', 'Instant', '{G}', 'Destroy target creature.')

    def negation(self, text='Counter target spell.', name='Nega'):
        return make_card(name, 'Instant', '{G}', text)


class WindowTests(WindowBase):
    def test_pergunta_antes_de_resolver_e_segue_com_o_sim(self):
        self.lands(self.bot, 2)
        bear = self.put(self.bot, 'Grizzly Bears')
        ask = self.until_ask()
        self.assertEqual((ask['kind'], ask['name'], ask['seats']), ('cast', 'Grizzly Bears', [0]))
        self.assertEqual(self.texts(display_text__contains='conjurou Grizzly Bears'), [])        # ainda nao valeu
        self.assertEqual(self.run_bot(), ['asking'])                                             # e o bot espera
        public = self.public()['bot']
        self.assertEqual((public['ask']['name'], public['ask']['left']), ('Grizzly Bears', None))
        self.assertNotIn('spell', public['ask'])
        self.reply('ok')
        self.assertEqual(self.run_bot(1), ['acted'])
        self.assertEqual(len(self.texts(display_text__contains='conjurou Grizzly Bears')), 1)
        self.assertEqual(self.zone(bear), 'battlefield')
        self.assertIsNone(self.ask())
        self.run_bot()
        self.assertEqual(self.fresh_game().active_player_seat, 0)

    def test_partida_que_nao_pergunta_segue_direto(self):
        seats.change(self.game.id, lambda state: state.update(asking=''))
        self.lands(self.bot, 2)
        self.put(self.bot, 'Grizzly Bears')
        self.assertNotIn('wait', self.run_bot())
        self.assertIsNone(self.public()['bot']['ask'])

    def test_marcar_como_anulada(self):
        self.lands(self.bot, 2)
        bear = self.put(self.bot, 'Grizzly Bears')
        self.until_ask()
        self.reply('countered')
        self.assertEqual(self.zone(bear), 'graveyard')
        self.assertTrue(self.texts(display_text__contains='anulou Grizzly Bears'))
        self.assertEqual(self.run_bot()[-1], 'idle')

    def test_a_minha_anulacao_vale_sozinha(self):
        self.lands(self.bot, 2)
        self.lands(self.me, 1)
        bear = self.put(self.bot, 'Grizzly Bears')
        mine = self.give(self.me, self.negation())
        self.until_ask()
        self.assertTrue(self.act(self.me, 'move_card', {'object_id': str(mine.id), 'zone': 'battlefield'})['success'])
        self.assertEqual(self.zone(bear), 'graveyard')
        self.assertIsNone(self.ask())
        self.assertTrue(self.texts(display_text__contains='com Nega'))

    def test_desfazer_a_anulacao_traz_a_pergunta_de_volta(self):
        self.lands(self.bot, 2)
        bear = self.put(self.bot, 'Grizzly Bears')
        mine = self.give(self.me, self.negation())
        self.until_ask()
        self.act(self.me, 'move_card', {'object_id': str(mine.id), 'zone': 'battlefield'})
        self.assertTrue(self.act(self.me, 'undo')['success'])
        self.assertEqual((self.zone(bear), self.ask()['name']), ('battlefield', 'Grizzly Bears'))

    def test_anulacao_que_nao_serve_so_segura_a_pergunta(self):
        self.lands(self.bot, 2)
        bear = self.put(self.bot, 'Grizzly Bears')
        mine = self.give(self.me, self.negation('Counter target noncreature spell.', 'Nega fraca'))
        self.until_ask()
        self.act(self.me, 'move_card', {'object_id': str(mine.id), 'zone': 'battlefield'})
        self.assertEqual((self.zone(bear), self.ask()['answers'], self.ask()['said']), ('battlefield', {'0': 'hold'}, {'0': 'Nega fraca'}))
        self.assertEqual(self.run_bot(), ['asking'])

    def test_o_bot_paga_a_taxa_se_pode(self):
        self.lands(self.bot, 3)
        bear = self.put(self.bot, 'Grizzly Bears')
        mine = self.give(self.me, self.negation('Counter target spell unless its controller pays {1}.', 'Taxa'))
        self.until_ask()
        self.act(self.me, 'move_card', {'object_id': str(mine.id), 'zone': 'battlefield'})
        self.assertEqual(self.zone(bear), 'battlefield')
        self.assertTrue(self.texts(display_text__contains='pagou {1} e Grizzly Bears'))

    def test_alvo_anunciado_que_sai_faz_a_magica_falhar(self):
        self.lands(self.bot, 1)
        big = self.put(self.me, 'Craw Wurm', 'battlefield')
        other = self.put(self.me, 'Hill Giant', 'battlefield')
        spell = self.give(self.bot, make_card('Fim de teste', 'Sorcery', '{G}', 'Destroy target creature.'))
        ask = self.until_ask()
        self.assertEqual([target['id'] for target in ask['targets']], [str(big.id)])
        self.act(self.me, 'move_card', {'object_id': str(big.id), 'zone': 'hand'})
        self.reply('ok')
        self.run_bot(1)
        self.assertEqual((self.zone(other), self.zone(spell)), ('battlefield', 'graveyard'))
        self.assertTrue(self.texts(display_text__contains='perdeu o alvo'))

    def test_deixar_passar_ate_a_minha_vez(self):
        self.lands(self.bot, 4)
        self.put(self.bot, 'Grizzly Bears')
        self.put(self.bot, 'Hill Giant')
        self.until_ask()
        self.reply('until')
        self.assertNotIn('wait', self.run_bot())
        self.assertEqual(self.fresh_game().active_player_seat, 0)
        turn.step(self.game.id)
        self.assertEqual(self.state().get('skip'), {})             # a vez chegou: volta a perguntar

    def test_modo_so_quando_posso_responder(self):
        self.reply('mode', mode='smart')
        self.lands(self.bot, 4)
        self.put(self.bot, 'Grizzly Bears')
        self.assertNotIn('wait', self.run_bot())                   # sem mana nem instantanea: nem pergunta
        self.turn_of(self.bot, 5)
        self.lands(self.bot, 3)
        self.lands(self.me, 1)
        self.give(self.me, self.bolt())
        self.put(self.bot, 'Hill Giant')
        self.assertEqual(self.until_ask()['name'], 'Hill Giant')

    def test_fim_do_turno_so_para_quem_tem_resposta(self):
        self.lands(self.me, 1)
        self.assertNotIn('wait', self.run_bot())
        self.turn_of(self.bot, 5)
        self.give(self.me, self.bolt())
        ask = self.until_ask()
        self.assertEqual(ask['kind'], 'end')
        self.reply('ok')
        self.run_bot()
        self.assertEqual(self.fresh_game().active_player_seat, 0)

    def test_forcar_a_passar_larga_a_pergunta(self):
        self.lands(self.bot, 1)
        self.put(self.me, 'Craw Wurm', 'battlefield')
        spell = self.give(self.bot, make_card('Fim de teste', 'Sorcery', '{G}', 'Destroy target creature.'))
        self.until_ask()
        self.assertTrue(self.act(self.me, 'bot_control', {'op': 'pass'})['success'])
        self.assertIsNone(self.ask())
        self.assertEqual((self.zone(spell), self.fresh_game().active_player_seat), ('graveyard', 0))

    def test_gatilho_de_entrar_espera_a_resposta(self):
        self.lands(self.bot, 2)
        self.give(self.bot, make_card('Vigia de teste', 'Enchantment', '{G}', 'Whenever another creature you control enters, you gain 3 life.'), 'battlefield')
        self.put(self.bot, 'Grizzly Bears')
        life = self.life(self.bot)
        self.until_ask()
        self.assertEqual(self.life(self.bot), life)
        self.reply('ok')
        self.run_bot(1)
        self.assertEqual(self.life(self.bot), life + 3)

    def test_ao_entrar_acontece_uma_vez_e_so_depois(self):
        self.lands(self.bot, 2)
        self.give(self.bot, make_card('Medico de teste', 'Creature — Elf', '{1}{G}', 'When Medico de teste enters, you gain 3 life.', '1', '1'))
        life = self.life(self.bot)
        self.until_ask()
        self.assertEqual(self.life(self.bot), life)
        self.reply('ok')
        self.run_bot(1)
        self.assertEqual(self.life(self.bot), life + 3)

    def test_habilidade_que_mexe_com_os_outros_tambem_pergunta(self):
        self.give(self.bot, make_card('Atirador de teste', 'Artifact', '{1}', '{T}: Destroy target creature.'), 'battlefield')
        worm = self.put(self.me, 'Craw Wurm', 'battlefield')
        ask = self.until_ask()
        self.assertEqual((ask['kind'], ask['name']), ('ability', 'Atirador de teste'))
        self.reply('ok')
        self.run_bot(1)
        self.assertEqual(self.zone(worm), 'graveyard')

    def test_resposta_atrasada_nao_mexe_em_outra_pergunta(self):
        self.lands(self.bot, 2)
        self.put(self.bot, 'Grizzly Bears')
        self.until_ask()
        result = self.act(self.me, 'bot_control', {'op': 'answer', 'id': 'velha', 'value': 'ok'})
        self.assertEqual((result['success'], result['code']), (False, 'gone'))
        self.assertIsNotNone(self.ask())
