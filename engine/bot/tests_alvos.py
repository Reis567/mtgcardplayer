"""BOT: o que ele ataca alem do jogador (planeswalker, batalha), a anulacao do que vem do exilio ou da biblioteca e o voto."""
import random

from django.test import SimpleTestCase

from game.models import Game, GameObject

from . import ballot, seats
from .tests import BotTableBase, make_card


class AimBase(BotTableBase):
    levels = ('bom',)

    def setUp(self):
        super().setUp()
        for number in range(len(self.levels) + 1):
            self.clear(self.seat(number))
        seats.change(self.game.id, lambda state: state.update(asking='', counter=True))
        self.turn_of(self.bot)

    def walker(self, gp, loyalty=3, name='Jace de teste'):
        card = make_card(name, 'Legendary Planeswalker — Jace', '{2}{G}{G}', '+1: Draw a card.\n−2: Draw two cards.')
        type(card).objects.filter(id=card.id).update(loyalty=str(loyalty))
        card.refresh_from_db()
        return GameObject.objects.create(game=self.game, card=card, owner=gp, controller=gp, zone='battlefield',
                                         battlefield_row='others', counters={'loyalty': loyalty})

    def beast(self, gp, power=3, toughness=3, name='Fera', text=''):
        card = make_card(name, 'Creature — Beast', '{3}{G}', text, str(power), str(toughness))
        return GameObject.objects.create(game=self.game, card=card, owner=gp, controller=gp, zone='battlefield')

    def loyalty(self, obj):
        return GameObject.objects.get(id=obj.id).counters.get('loyalty')

    def reach_block(self):
        self.assertEqual(self.run_bot()[-1], 'wait')
        return self.state()['combat']


class BotAttacksWalkerTests(AimBase):
    def test_bot_ataca_o_planeswalker_da_pessoa_e_o_golpe_vai_para_ele(self):
        for level in ('medio', 'bom', 'hard'):
            with self.subTest(level):
                GameObject.objects.filter(game=self.game, zone='battlefield').delete()
                seats.change(self.game.id, lambda state: state['seats']['1'].update(level=level))
                seats.change(self.game.id, lambda state: state.pop('combat', None))
                self.turn_of(self.bot, 3 + 2 * ('medio', 'bom', 'hard').index(level))
                walker, beast = self.walker(self.me), self.beast(self.bot)
                combat = self.reach_block()
                self.assertEqual(combat['attackers'][0]['aim'], {'id': str(walker.id), 'name': 'Jace de teste', 'kind': 'loyalty'})
                table = self.fresh_game().table_state
                self.assertEqual(table['attacks']['at'], {str(beast.id): str(walker.id)})
                before = self.life(self.me)
                self.assertTrue(self.act(self.me, 'bot_block', {'combat_id': combat['id'], 'blocks': {}})['success'])
                self.assertEqual((self.life(self.me), self.loyalty(walker)), (before, 0))
                last = self.state()['last']
                self.assertEqual([row['id'] for row in last['dead_human']], [str(walker.id)])     # quem controla move
                self.assertEqual(self.zone(walker), 'battlefield')
                self.assertTrue(self.act(self.me, 'bot_bury', {'object_ids': [str(walker.id)]})['success'])
                self.assertEqual(self.zone(walker), 'graveyard')

    def test_previa_e_bloqueio_contam_o_alvo(self):
        walker, beast = self.walker(self.me), self.beast(self.bot)
        GameObject.objects.filter(id=beast.id).update(counters={'+1/+1': 1})
        combat = self.reach_block()
        wall = self.beast(self.me, 0, 5, 'Muro')
        self.assertTrue(combat['attackers'][0].get('aim'))
        shown = self.act(self.me, 'bot_preview', {'combat_id': combat['id'], 'blocks': {}})['preview']
        self.assertEqual((shown['player_damage'], shown['struck'][0]['left'], shown['rows'][0]['to_aim']), (0, 0, 4))
        self.act(self.me, 'bot_block', {'combat_id': combat['id'], 'blocks': {str(beast.id): [str(wall.id)]}})
        self.assertEqual(self.loyalty(walker), 3)

    def test_alvo_que_saiu_do_campo_nao_vira_dano_no_jogador(self):
        walker = self.walker(self.me)
        self.beast(self.bot)
        combat = self.reach_block()
        GameObject.objects.filter(id=walker.id).update(zone='graveyard')
        before = self.life(self.me)
        self.assertTrue(self.act(self.me, 'bot_block', {'combat_id': combat['id'], 'blocks': {}})['success'])
        self.assertEqual(self.life(self.me), before)

    def test_golpe_que_mata_vai_no_jogador(self):
        type(self.me).objects.filter(id=self.me.id).update(life=3)
        self.walker(self.me)
        self.beast(self.bot)
        self.assertNotIn('aim', self.reach_block()['attackers'][0])

    def test_divide_o_ataque(self):
        walker = self.walker(self.me, 2)
        small, big = self.beast(self.bot, 2, 2, 'Pequena'), self.beast(self.bot, 6, 6, 'Grande')
        aims = {row['id']: (row.get('aim') or {}).get('id') for row in self.reach_block()['attackers']}
        self.assertEqual(aims, {str(small.id): str(walker.id), str(big.id): None})

    def test_desfazer_o_bloqueio_devolve_a_lealdade(self):
        walker = self.walker(self.me)
        self.beast(self.bot)
        combat = self.reach_block()
        self.act(self.me, 'bot_block', {'combat_id': combat['id'], 'blocks': {}})
        self.assertEqual(self.loyalty(walker), 0)
        self.assertTrue(self.act(self.me, 'undo')['success'])
        self.assertEqual(self.loyalty(walker), 3)

    def test_bot_derrota_a_propria_batalha(self):
        card = make_card('Invasion of Teste', 'Battle — Siege', '{2}{G}', 'When ~ enters, draw a card.')
        type(card).objects.filter(id=card.id).update(name='Invasion of Teste // Fera do Teste', back_face_name='Fera do Teste', layout='transform',
                                                    back_face_type_line='Creature — Beast', back_face_power='4', back_face_toughness='4')
        siege = GameObject.objects.create(game=self.game, card=card, owner=self.bot, controller=self.bot, zone='battlefield',
                                          battlefield_row='others', counters={'defense': 3})
        self.beast(self.bot)
        combat = self.reach_block()
        self.assertEqual(combat['attackers'][0]['aim']['kind'], 'defense')
        self.assertEqual(self.state()['seats']['1']['guards'], {str(siege.id): 0})
        self.act(self.me, 'bot_block', {'combat_id': combat['id'], 'blocks': {}})
        siege.refresh_from_db()
        self.assertEqual((siege.zone, siege.is_transformed), ('battlefield', True))
        self.assertTrue(self.texts(display_text__contains='voltou do outro lado'))

    def test_batalha_dos_outros_ninguem_ataca(self):
        card = make_card('Invasion of Outro', 'Battle — Siege', '{2}{G}', '')
        GameObject.objects.create(game=self.game, card=card, owner=self.me, controller=self.me, zone='battlefield',
                                  battlefield_row='others', counters={'defense': 1})
        self.beast(self.bot)
        self.assertNotIn('aim', self.reach_block()['attackers'][0])


class DefendWalkerTests(AimBase):
    def test_bot_bloqueia_para_salvar_o_planeswalker(self):
        walker = self.walker(self.bot)
        wall, mine = self.beast(self.bot, 1, 4, 'Muro'), self.beast(self.me, 3, 3, 'Minha')
        Game.objects.filter(id=self.game.id).update(active_player_seat=0)
        done = self.act(self.me, 'bot_attack', {'attackers': [str(mine.id)], 'target_seat': 1, 'at': {str(mine.id): str(walker.id)}})
        self.assertTrue(done['success'], done)
        self.assertEqual(self.loyalty(walker), 3)
        self.assertEqual([one['id'] for one in self.state()['last']['rows'][0]['blockers']], [str(wall.id)])


class BotAgainstBotTests(AimBase):
    levels = ('bom', 'bom')

    def test_o_planeswalker_do_outro_bot_cai_na_hora(self):
        walker = self.walker(self.seat(2))
        self.beast(self.bot, 4, 4)
        before = self.life(self.seat(2))
        self.run_bot(12)
        self.assertEqual((self.zone(walker), self.life(self.seat(2))), ('graveyard', before))


class CounterFromElsewhereTests(AimBase):
    def setUp(self):
        super().setUp()
        Game.objects.filter(id=self.game.id).update(active_player_seat=0)
        self.lands(self.bot, 2)
        self.no = GameObject.objects.create(game=self.game, card=make_card('Counterspell', 'Instant', '{G}{G}', 'Counter target spell.'),
                                            owner=self.bot, controller=self.bot, zone='hand')
        self.big = make_card('Gigante caro', 'Creature — Giant', '{6}{G}{G}', 'Flying, trample', '9', '9')

    def spell(self, zone, card=None, **extra):
        return GameObject.objects.create(game=self.game, card=card or self.big, owner=self.me, controller=self.me, zone=zone, **extra)

    def do(self, action, **data):
        done = self.act(self.me, action, data)
        self.assertTrue(done['success'], done)
        return done

    def test_do_exilio(self):
        thing = self.spell('exile')
        self.do('exilio_marcar', object_id=str(thing.id), tipo='jogar', ate='turno')
        self.do('exilio_jogar', object_id=str(thing.id))
        self.assertEqual((self.zone(thing), self.zone(self.no)), ('graveyard', 'graveyard'))
        self.do('undo')
        self.assertEqual((self.zone(thing), self.zone(self.no)), ('exile', 'hand'))

    def test_da_biblioteca_so_o_que_foi_conjurado(self):
        for cast, ends in ((False, 'battlefield'), (True, 'graveyard')):
            with self.subTest(cast):
                GameObject.objects.filter(game=self.game, owner=self.me, zone='library').update(zone_position=50)
                thing = self.spell('library', zone_position=0)
                self.do('topo_revelar', count=1)
                self.do('revelado_fim', destinos={str(thing.id): 'battlefield'}, resto='bottom', conjurar=cast)
                self.assertEqual(self.zone(thing), ends)

    def test_arrastar_do_exilio_para_o_campo_nao_e_conjurar(self):
        thing = self.spell('exile')
        self.do('move_card', object_id=str(thing.id), zone='battlefield')
        self.assertEqual((self.zone(thing), self.zone(self.no)), ('battlefield', 'hand'))

    def test_terreno_do_exilio_nao_e_anulado(self):
        land = self.spell('exile', make_card('Forest'))
        self.do('exilio_marcar', object_id=str(land.id), tipo='jogar', ate='turno')
        self.do('exilio_jogar', object_id=str(land.id))
        self.assertEqual((self.zone(land), self.zone(self.no)), ('battlefield', 'hand'))


class BallotTests(AimBase):
    levels = ('bom', 'medio')

    def pick(self, *options, opener=0, seat=1):
        return options[ballot.choose(self.fresh_game(), seat, list(options), opener=opener, rng=random.Random(1))]

    def test_criterios(self):
        big = self.beast(self.me, 9, 9, 'Colosso')
        self.beast(self.me, 1, 1, 'Rato')
        self.beast(self.bot, 12, 12, 'Do bot')
        me, other = self.me.player.nickname, self.seat(2).player.nickname
        self.assertEqual(self.pick(other, me, self.bot.player.nickname), me)          # quem mais ameaca
        self.assertEqual(self.pick('Rato', 'Do bot', 'colosso'), 'colosso')           # a melhor que nao e dele
        self.assertEqual(self.pick('Tempo', 'Dinheiro'), 'Dinheiro')
        self.assertEqual(self.pick('time', 'knowledge'), 'knowledge')
        self.assertEqual((self.pick('Sim', 'Não'), self.pick('Sim', 'Não', opener=2)), ('Não', 'Sim'))
        self.assertIn(self.pick('Azul', 'Verde'), ('Azul', 'Verde'))
        self.assertTrue(big)

    def test_na_mesa(self):
        done = self.act(self.me, 'voto', {'op': 'abrir', 'title': 'Expropriate', 'options': ['Tempo', 'Dinheiro']})
        self.assertTrue(done['success'], done)
        self.assertEqual(self.fresh_game().table_state['mesa']['voto']['votos'], {'1': 1, '2': 1})


class LateImportTests(SimpleTestCase):
    def test_todo_import_de_dentro_de_funcao_existe(self):
        """Um nome errado num import tardio so aparece quando a carta certa sai, e custa o turno do bot."""
        import ast
        import importlib
        from pathlib import Path
        here = Path(__file__).parent
        for path in here.glob('*.py'):
            for node in ast.walk(ast.parse(path.read_text(encoding='utf8'))):
                if isinstance(node, ast.ImportFrom) and node.level == 1:
                    module = importlib.import_module('engine.bot' + ('.' + node.module if node.module else ''))
                    for name in node.names:
                        if name.name != '*' and not hasattr(module, name.name):
                            importlib.import_module('%s.%s' % (module.__name__, name.name))

    def test_moeda_tem_valor(self):
        from types import SimpleNamespace
        from .brains import brain_for
        from .cards import Effect
        from .wider import value
        view = SimpleNamespace(me=0, my=SimpleNamespace(library_count=30), hand=[], field=[])
        self.assertEqual(value(brain_for('bom'), view, Effect('coin', modes=[[], []])), 0)
