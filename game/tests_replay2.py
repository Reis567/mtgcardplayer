"""REPLAY: testes da reconstrucao jogada a jogada (game/replay_steps.py).

A regra que nao pode quebrar: partindo da mesa do comeco do turno e aplicando as ops de cada
jogada, mais o acerto do turno, a mesa fica IGUAL ao retrato gravado no fim dele. Nas partidas
em que o registro basta para saber o que aconteceu, o acerto tem de ser vazio.
"""
import copy
import json
import random
import time

from django.test import TransactionTestCase
from django.urls import reverse

from accounts.views import ACCESS_SESSION_KEY, PLAYER_SESSION_KEY
from realtime import consumers, undo_store
from realtime.tests import make_card, make_game

from . import replay
from . import replay_steps as steps
from .models import Game, GameAction, GameObject, GamePlayer, GameReplayFrame
from .stats import action_rows


class Table:
    """Joga pela mesa de verdade (as mesmas acoes do WebSocket) e devolve os dados do replay."""

    def __init__(self, test, players=4, hand=7, library=30, seed=1):
        self.test = test
        self.rng = random.Random(seed)
        self.game, self.seats = make_game(players=players, hand=hand, library=library)
        self.log = []

    def act(self, gp, action, data=None, must=True):
        consumer = consumers.GameConsumer()
        consumer.game_id = str(self.game.id)
        consumer.player_id = str(gp.player_id)
        consumer.seat = gp.seat_position
        run = consumers.GameConsumer.__dict__['execute_game_action'].func
        result = run(consumer, action, {} if data is None else data)
        self.log.append((gp.seat_position, action, data, bool(result.get('success'))))
        if must:
            self.test.assertTrue(result.get('success'), (action, data, result))
        # A mesa de verdade manda o estado a todos depois de cada jogada, e e ai que anexo e
        # anotacao de carta que saiu do campo sao apagados
        consumers.GameConsumer.__dict__['get_game_state'].func(consumer)
        return result

    def cards(self, gp, zone, **filters):
        return list(GameObject.objects.filter(game=self.game, zone=zone, **filters).filter(
            **({'controller': gp} if zone == 'battlefield' else {'owner': gp})).select_related('card').order_by('zone_position', 'id'))

    def fresh(self):
        self.game = Game.objects.get(id=self.game.id)
        self.seats = list(GamePlayer.objects.filter(game=self.game).select_related('player', 'deck__commander').order_by('seat_position'))
        return self.game

    def active(self):
        game = self.fresh()
        return next(seat for seat in self.seats if seat.seat_position == game.active_player_seat)

    def data(self):
        game = self.fresh()
        return replay.replay_data(game, self.seats, action_rows(game))

    def raw_frames(self):
        return {row.turn: replay.unpack(row.data) for row in GameReplayFrame.objects.filter(game=self.game)}


def rebuild(test, data, raw=None):
    """Aplica as ops turno a turno e confere cada fim de turno com o retrato. Devolve
    [(turno, jogadas com ops, tamanho do acerto)]."""
    state, report = None, []
    for turn in data['turns']:
        if not turn['frame']:
            state = None
            continue
        if turn.get('start'):
            state = copy.deepcopy(turn['start'])
        test.assertIsNotNone(state, 'turno %s com retrato e sem mesa de partida' % turn['n'])
        moved = 0
        for play in turn['plays']:
            for op in play[5]:
                steps.apply_op(state, op)
            moved += 1 if play[5] else 0
        for op in turn['fix']:
            steps.apply_op(state, op)
        wanted = steps.state_of(turn['frame'])
        test.assertEqual(steps.public_view(state), steps.public_view(wanted), 'turno %s' % turn['n'])
        if raw is not None:
            # e o retrato como foi gravado (sem os ids que a reconstrucao deu as cartas fora do campo)
            test.assertEqual(steps.public_view(state, ids=False),
                             steps.public_view(steps.state_of(raw[turn['n']]), ids=False), 'turno %s' % turn['n'])
        json.dumps(turn)   # tudo o que vai para a pagina vira JSON
        report.append((turn['n'], moved, len(turn['fix'])))
        state = steps.state_of(turn['frame'])
    return report


class Replay2Base(TransactionTestCase):
    def setUp(self):
        for store in (consumers._presence, consumers._game_conns, consumers._recent_cids):
            store.clear()
        undo_store.forget_memory(consumers._undo)
        replay._purged_at[0] = time.monotonic()

    def separate(self):
        """Cada jogada com o seu desfazer (sem juntar as iguais em sequencia)."""
        merge, consumers.UNDO_MERGE_SECONDS = consumers.UNDO_MERGE_SECONDS, 0
        self.addCleanup(setattr, consumers, 'UNDO_MERGE_SECONDS', merge)
        gap, steps.MERGE_MS = steps.MERGE_MS, 0
        self.addCleanup(setattr, steps, 'MERGE_MS', gap)

    def merge_always(self):
        """Jogadas iguais em sequencia sempre no mesmo desfazer, demore o quanto demorar entre uma e outra."""
        merge, consumers.UNDO_MERGE_SECONDS = consumers.UNDO_MERGE_SECONDS, 3600
        self.addCleanup(setattr, consumers, 'UNDO_MERGE_SECONDS', merge)
        gap, steps.MERGE_MS = steps.MERGE_MS, 3600000
        self.addCleanup(setattr, steps, 'MERGE_MS', gap)

    def exact(self, table):
        """A partida inteira reconstruida sem acerto e sem jogada na duvida."""
        data = table.data()
        report = rebuild(self, data, table.raw_frames())
        self.assertTrue(report)
        bad = {item[0] for item in data['checked'] if item[1] or item[2]}
        lines = []
        for turn in data['turns']:
            if turn['n'] in bad:
                lines.append('turno %s, acerto %s' % (turn['n'], turn['fix']))
                lines.extend('   %s  %s' % (play[1], play[5]) for play in turn['plays'])
        self.assertEqual(sorted(bad), [], '\n'.join(lines))
        return data


class StepsTests(Replay2Base):
    """Jogada por jogada: o que cada linha do registro faz na mesa."""

    def setUp(self):
        super().setUp()
        self.table = Table(self, players=2, hand=4, library=8)
        self.a, self.b = self.table.seats
        self.act = self.table.act

    def ops(self, data, turn, text):
        return next(play[5] for play in data['turns'][turn - 1]['plays'] if text in play[1])

    def test_carta_jogada_virada_e_com_marcador_sai_da_mao_para_o_campo(self):
        card = self.table.cards(self.a, 'hand')[0]
        self.act(self.a, 'move_card', {'object_id': str(card.id), 'zone': 'battlefield'})
        self.act(self.a, 'tap_card', {'object_id': str(card.id)})
        self.act(self.a, 'add_counter', {'object_id': str(card.id), 'counter_type': '+1/+1'})
        self.act(self.a, 'next_turn')
        data = self.exact(self.table)
        key = replay.short_id(card.id)
        start = data['turns'][0]['start']
        self.assertEqual((start['players'][0]['hand'], start['players'][0]['lib'], start['players'][0]['bf']), (4, 8, []))
        self.assertEqual(self.ops(data, 1, 'da mão para o campo'), [
            ['pl', 0, 'hand', 3], ['add', 0, 'bf', {'i': key, 'r': 'c', 'c': card.card_id}, 0, ['hand', 0]]])
        self.assertEqual(self.ops(data, 1, ' virou '), [['card', 0, 'bf', {'i': key, 'r': 'c', 'c': card.card_id, 't': 1}]])
        self.assertEqual(self.ops(data, 1, 'adicionou'), [
            ['card', 0, 'bf', {'i': key, 'r': 'c', 'c': card.card_id, 't': 1, 'n': {'+1/+1': 1}}]])
        self.assertEqual([play[6] for play in data['turns'][0]['plays']], ['start', 'play', 'tap', 'counter'])

    def test_ataque_declarado_diz_quem_atacou_quem_sem_mexer_na_mesa(self):
        one, two = self.table.cards(self.a, 'hand')[:2]
        for card in (one, two):
            self.act(self.a, 'move_card', {'object_id': str(card.id), 'zone': 'battlefield'})
        self.act(self.a, 'declare_attack', {'object_ids': [str(one.id), str(two.id)], 'target_seat': 1})
        self.act(self.a, 'next_turn')
        data = self.exact(self.table)
        marks = [op for op in self.ops(data, 1, ' atacou ') if op[0] == 'fx']
        self.assertEqual(len(marks), 1)
        self.assertEqual(marks[0][:4], ['fx', 'attack', 0, 1])
        self.assertEqual(sorted(marks[0][4]), sorted([replay.short_id(one.id), replay.short_id(two.id)]))
        # a marca e so desenho: aplicar a op nao muda a mesa
        before = copy.deepcopy(data['turns'][0]['start'])
        self.assertEqual(steps.apply_op(copy.deepcopy(before), marks[0]), before)

    def test_passar_o_turno_desvira_as_cartas_de_quem_vai_jogar_e_a_compra_mexe_nas_contagens(self):
        mine = self.table.cards(self.b, 'hand')[0]
        self.act(self.b, 'move_card', {'object_id': str(mine.id), 'zone': 'battlefield'})
        self.act(self.b, 'tap_card', {'object_id': str(mine.id)})
        self.act(self.a, 'next_turn')
        self.act(self.b, 'draw_card')
        self.act(self.b, 'next_turn')
        data = self.exact(self.table)
        key = replay.short_id(mine.id)
        self.assertEqual(self.ops(data, 2, 'Turno 2'), [
            ['tbl', 'active', 1], ['tbl', 'phase', 'untap'], ['card', 1, 'bf', {'i': key, 'r': 'c', 'c': mine.card_id}]])
        self.assertEqual(self.ops(data, 2, 'comprou uma carta'), [['pl', 1, 'lib', 7], ['pl', 1, 'hand', 4]])
        self.assertNotIn('start', data['turns'][1])     # o turno 2 parte do retrato do turno 1

    def test_sorteio_de_quem_comeca_refeito_vale_o_ultimo(self):
        """O dono da mesa refaz o sorteio no turno 1: o registro fica com os dois, e quem comeca e o do ultimo."""
        game = self.table.game
        first, last = (self.a, self.b) if game.active_player_seat == self.b.seat_position else (self.b, self.a)
        for chosen, text in ((first, 'sorteou quem começa'), (last, '(dono da mesa) refez o sorteio')):
            GameAction.objects.create(
                game=game, action_type='starting_player', player=self.a, turn_number=1, phase=game.current_phase,
                data={'seat': chosen.seat_position, 'roll': 17, 'player': chosen.player.nickname},
                display_text=f'{self.a.player.nickname} {text}: {chosen.player.nickname}, com 17')
        Game.objects.filter(id=game.id).update(active_player_seat=last.seat_position)
        self.act(last, 'draw_card')
        self.act(last, 'next_turn')
        data = self.exact(self.table)
        self.assertEqual(data['turns'][0]['active'], last.seat_position)
        self.assertEqual(self.ops(data, 1, 'refez o sorteio'), [['tbl', 'active', last.seat_position]])
        self.assertEqual(data['turns'][1]['active'], first.seat_position)

    def test_carta_comprada_nunca_e_identificada(self):
        top = self.table.cards(self.a, 'library')[0]
        self.act(self.a, 'draw_card')
        self.act(self.a, 'next_turn')
        data = self.exact(self.table)
        self.assertNotIn(top.card.name, json.dumps(data, ensure_ascii=False))
        self.assertNotIn(top.card_id, data['cards'])

    def test_vida_dano_de_comandante_veneno_e_eliminacao(self):
        commander = self.table.cards(self.a, 'command')[0]
        self.act(self.a, 'change_life', {'target_seat': 1, 'delta': -7})
        self.act(self.a, 'commander_damage', {'target_seat': 1, 'commander_id': str(commander.id), 'delta': 5})
        self.act(self.a, 'poison', {'target_seat': 1, 'delta': 3})
        self.act(self.a, 'next_turn')
        self.act(self.b, 'change_life', {'target_seat': 0, 'delta': -40})
        data = self.exact(self.table)
        self.assertEqual(self.ops(data, 1, '40 -> 33'), [['life', 1, 33]])
        self.assertEqual(self.ops(data, 1, 'dano de comandante'), [
            ['tbl', 'cmd', [[1, 0, commander.card_id, 5]]], ['life', 1, 28]])
        self.assertEqual(self.ops(data, 1, 'veneno'), [['pl', 1, 'poison', 3]])
        self.assertEqual(self.ops(data, 2, '40 -> 0'), [['life', 0, 0], ['pl', 0, 'alive', False]])
        kinds = [(moment[2], moment[3]) for moment in data['moments']]
        self.assertEqual(kinds, [('hit', 1), ('out', 0), ('hit', 0), ('win', 1)])
        self.assertEqual(data['life'], {'start': {0: 40, 1: 40}, 'turns': {0: [40, 0], 1: [28, 28]}})
        summary = data['summary']
        self.assertEqual((summary['hit']['by'], summary['hit']['to'], summary['hit']['amount']), (1, 0, 40))
        self.assertEqual([(out['seat'], out['by'], out['how']) for out in summary['outs']], [(0, 1, 'life')])
        self.assertEqual([(p['dealt'], p['taken']) for p in summary['players']], [(12, 40), (40, 12)])

    def test_cliques_seguidos_na_vida_contam_como_um_golpe(self):
        for _ in range(12):
            self.act(self.a, 'change_life', {'target_seat': 1, 'delta': -1})
        self.act(self.a, 'next_turn')
        data = self.exact(self.table)
        self.assertEqual([(m[2], m[3], m[4]) for m in data['moments']], [('hit', 1, '12')])
        self.assertEqual(data['summary']['hit']['amount'], 12)

    def test_comandante_conjurado_e_devolvido_guarda_quantas_vezes_saiu(self):
        commander = self.table.cards(self.a, 'command')[0]
        self.act(self.a, 'move_card', {'object_id': str(commander.id), 'zone': 'battlefield'})
        self.act(self.a, 'move_card', {'object_id': str(commander.id), 'zone': 'command'})
        self.act(self.a, 'next_turn')
        data = self.exact(self.table)
        cast = self.ops(data, 1, 'da zona de comando para o campo')
        self.assertEqual([op[0] for op in cast], ['del', 'add'])
        self.assertEqual((cast[1][2], cast[1][3]['m'], cast[1][3]['i']), ('bf', 1, cast[0][3]))
        back = self.ops(data, 1, 'do campo para a zona de comando')
        self.assertEqual(back[1][3], {'i': cast[0][3], 'c': commander.card_id, 'cc': 1})
        self.assertEqual([m[2] for m in data['moments']], ['cast'])

    def test_carta_que_entra_e_sai_no_mesmo_turno_aparece_com_a_imagem_dela(self):
        card = self.table.cards(self.a, 'hand')[0]
        self.act(self.a, 'move_card', {'object_id': str(card.id), 'zone': 'battlefield'})
        self.act(self.a, 'move_card', {'object_id': str(card.id), 'zone': 'hand'})
        self.act(self.a, 'next_turn')
        data = self.exact(self.table)
        played = self.ops(data, 1, 'da mão para o campo')
        self.assertEqual(played[1][3]['c'], card.card_id)
        self.assertIn(card.card_id, data['cards'])
        self.assertEqual(self.ops(data, 1, 'do campo para a mão'), [
            ['del', 0, 'bf', played[1][3]['i'], ['hand', 0]], ['pl', 0, 'hand', 4]])

    def test_carta_virada_para_baixo_entra_sem_nome_e_so_ganha_face_quando_e_mostrada(self):
        card = self.table.cards(self.a, 'hand')[0]
        self.act(self.a, 'move_card', {'object_id': str(card.id), 'zone': 'battlefield', 'face_down': True})
        self.act(self.a, 'next_turn')
        self.act(self.b, 'next_turn')
        self.act(self.a, 'face_down', {'object_id': str(card.id)})
        self.act(self.a, 'next_turn')
        data = self.exact(self.table)
        entered = self.ops(data, 1, 'virada para baixo')
        self.assertEqual(entered[1][3], {'i': replay.short_id(card.id), 'r': 'c', 'fd': 1})
        first = json.dumps(data['turns'][:2], ensure_ascii=False)
        self.assertNotIn(card.card.name, first)
        shown = self.ops(data, 3, 'mostrou a face')
        self.assertEqual(shown, [['card', 0, 'bf', {'i': replay.short_id(card.id), 'r': 'c', 'c': card.card_id}]])

    def test_ficha_criada_copiada_e_destruida(self):
        self.act(self.a, 'create_token', {'token_name': 'Soldado', 'token_type': 'Creature Token', 'token_power': '1',
                                          'token_toughness': '1', 'count': 3})
        tokens = self.table.cards(self.a, 'battlefield')
        self.act(self.a, 'tap_card', {'object_id': str(tokens[1].id)})
        self.act(self.a, 'move_card', {'object_id': str(tokens[0].id), 'zone': 'graveyard'})
        self.act(self.a, 'copy_object', {'object_id': str(tokens[2].id), 'count': 2})
        self.act(self.a, 'next_turn')
        data = self.exact(self.table)
        made = self.ops(data, 1, 'criou 3x Soldado')
        self.assertEqual([(op[0], op[2], op[5]) for op in made], [('add', 'bf', ['new', 0])] * 3)
        self.assertEqual(made[0][3]['tk'], ['Soldado', 'Creature Token', '1', '1', ''])
        gone = self.ops(data, 1, 'destruiu token')
        # fichas iguais nao se distinguem: sai uma das tres que foram criadas
        self.assertEqual((gone[0][:3], gone[0][4]), (['del', 0, 'bf'], ['gone', 0]))
        self.assertIn(gone[0][3], [op[3]['i'] for op in made])
        self.assertEqual(len(self.ops(data, 1, 'copiou 2x Soldado')), 2)
        self.assertEqual(len(data['turns'][0]['frame']['players'][0]['bf']), 4)

    def test_copia_de_uma_copia_feita_no_mesmo_turno(self):
        """Duas copias iguais entram juntas e uma delas e copiada de novo. O registro nao diz qual das
        duas ficou com qual id, e mesmo assim a terceira copia entra na jogada dela, sem acerto."""
        for which in (0, 1):
            with self.subTest(which=which):
                table = Table(self, players=2, hand=4, library=8)
                seat = table.seats[0]
                card = table.cards(seat, 'hand')[0]
                table.act(seat, 'move_card', {'object_id': str(card.id), 'zone': 'battlefield'})
                table.act(seat, 'copy_object', {'object_id': str(card.id), 'count': 2})
                copies = sorted((c for c in table.cards(seat, 'battlefield') if c.is_token), key=lambda c: str(c.id))
                self.assertEqual(len(copies), 2)
                table.act(seat, 'roll_dice', {'sides': 20})
                table.act(seat, 'copy_object', {'object_id': str(copies[which].id), 'count': 1})
                table.act(seat, 'next_turn')
                data = self.exact(table)
                made = [play[5] for play in data['turns'][0]['plays'] if 'pia de ' in play[1]]
                self.assertEqual([len(ops) for ops in made], [2, 1])
                self.assertEqual(len(data['turns'][0]['frame']['players'][0]['bf']), 4)

    def test_triturar_descartar_e_devolver_o_cemiterio_a_biblioteca(self):
        self.act(self.a, 'mill', {'count': 3})
        self.act(self.a, 'discard_random', {'count': 2})
        self.act(self.a, 'next_turn')
        self.act(self.b, 'next_turn')
        self.act(self.a, 'zone_to_library', {'zone': 'graveyard'})
        self.act(self.a, 'next_turn')
        data = self.exact(self.table)
        mill = self.ops(data, 1, 'triturou')
        self.assertEqual(mill[0], ['pl', 0, 'lib', 5])
        self.assertEqual([(op[0], op[2], op[5]) for op in mill[1:]], [('add', 'gy', ['lib', 0])] * 3)
        self.assertEqual([op[5] for op in self.ops(data, 1, 'descartou')[1:]], [['hand', 0]] * 2)
        back = self.ops(data, 3, 'embaralhou o cemitério')
        self.assertEqual([op[0] for op in back], ['del'] * 5 + ['pl'])
        self.assertEqual(back[-1], ['pl', 0, 'lib', 10])

    def test_anexo_anotacao_titulo_e_dia_e_noite(self):
        one, two = self.table.cards(self.a, 'hand')[:2]
        for card in (one, two):
            self.act(self.a, 'move_card', {'object_id': str(card.id), 'zone': 'battlefield'})
        self.act(self.a, 'attach', {'object_id': str(two.id), 'target_id': str(one.id)})
        self.act(self.a, 'card_note', {'object_id': str(one.id), 'text': 'bate: forte'})
        self.act(self.a, 'set_title', {'title': 'monarch', 'seat': 1})
        self.act(self.a, 'set_daynight', {'value': 'night'})
        self.act(self.a, 'next_turn')
        self.act(self.b, 'next_turn')
        self.act(self.a, 'move_card', {'object_id': str(one.id), 'zone': 'graveyard'})
        self.act(self.a, 'next_turn')
        data = self.exact(self.table)
        a, b = replay.short_id(one.id), replay.short_id(two.id)
        self.assertEqual(self.ops(data, 1, 'anexou'), [['tbl', 'attach', {b: a}]])
        self.assertEqual(self.ops(data, 1, 'anotou'), [['tbl', 'notes', {a: 'bate: forte'}]])
        self.assertEqual(self.ops(data, 1, 'monarca'), [['tbl', 'titles', {'monarch': 1}]])
        self.assertEqual(self.ops(data, 1, 'ficou noite'), [['tbl', 'daynight', 'night']])
        died = self.ops(data, 3, 'do campo para o cemitério')
        self.assertIn(['tbl', 'attach', {}], died)
        self.assertIn(['tbl', 'notes', {}], died)

    def test_carta_que_muda_de_dono_do_campo_e_volta_para_o_dono_ao_morrer(self):
        card = self.table.cards(self.a, 'hand')[0]
        self.act(self.a, 'move_card', {'object_id': str(card.id), 'zone': 'battlefield'})
        self.act(self.a, 'move_card', {'object_id': str(card.id), 'zone': 'battlefield', 'target_seat': 1})
        self.act(self.a, 'next_turn')
        self.act(self.b, 'move_card', {'object_id': str(card.id), 'zone': 'graveyard'})
        self.act(self.b, 'next_turn')
        data = self.exact(self.table)
        key = replay.short_id(card.id)
        given = self.ops(data, 1, 'para o campo de')
        self.assertEqual(given, [['del', 0, 'bf', key, None],
                                 ['add', 1, 'bf', {'i': key, 'r': 'c', 'c': card.card_id, 'o': 0}, 0, None]])
        died = self.ops(data, 2, 'do campo para o cemitério')
        self.assertEqual(died, [['del', 1, 'bf', key, None], ['add', 0, 'gy', {'i': key, 'c': card.card_id}, 0, None]])

    def test_jogada_desfeita_volta_a_mesa_ao_que_era(self):
        self.separate()
        card, other = self.table.cards(self.a, 'hand')[:2]
        self.act(self.a, 'move_card', {'object_id': str(card.id), 'zone': 'battlefield'})
        self.act(self.a, 'change_life', {'target_seat': 1, 'delta': -9})
        self.act(self.a, 'undo')
        self.act(self.a, 'undo')
        self.act(self.a, 'move_card', {'object_id': str(other.id), 'zone': 'graveyard'})
        self.act(self.a, 'next_turn')
        data = self.exact(self.table)
        undone = [play[5] for play in data['turns'][0]['plays'] if 'desfez' in play[1]]
        self.assertEqual(undone[0], [['life', 1, 40]])
        played = self.ops(data, 1, 'da mão para o campo')[1][3]
        self.assertEqual(played['c'], card.card_id)     # nao chega ao fim do turno no campo, mas tem a imagem
        self.assertEqual(undone[1], [['pl', 0, 'hand', 4], ['del', 0, 'bf', played['i'], ['hand', 0]]])
        self.assertEqual(data['moments'], [])     # o golpe desfeito nao e momento da partida

    def test_passar_de_turno_desfeito_volta_as_cartas_viradas(self):
        mine = self.table.cards(self.b, 'hand')[0]
        self.act(self.b, 'move_card', {'object_id': str(mine.id), 'zone': 'battlefield'})
        self.act(self.b, 'tap_card', {'object_id': str(mine.id)})
        self.act(self.a, 'next_turn')
        self.act(self.a, 'undo')
        self.act(self.a, 'change_life', {'target_seat': 1, 'delta': -2})
        self.act(self.a, 'next_turn')
        data = self.exact(self.table)
        key = replay.short_id(mine.id)
        plays = data['turns'][0]['plays']
        passed = next(play for play in plays if play[1].startswith('Turno 2'))
        self.assertIn(['card', 1, 'bf', {'i': key, 'r': 'c', 'c': mine.card_id}], passed[5])
        undone = next(play for play in plays if 'desfez' in play[1])
        self.assertIn(['card', 1, 'bf', {'i': key, 'r': 'c', 'c': mine.card_id, 't': 1}], undone[5])
        self.assertIn(['tbl', 'active', 0], undone[5])

    def test_mulligan_e_mao_devolvida_fecham_as_contagens(self):
        self.act(self.a, 'mulligan')
        self.act(self.a, 'mulligan')
        hand = self.table.cards(self.a, 'hand')
        self.act(self.a, 'mulligan_keep', {'object_ids': [str(hand[0].id), str(hand[1].id)]})
        self.act(self.a, 'next_turn')
        data = self.exact(self.table)
        end = data['turns'][0]['frame']['players'][0]
        self.assertEqual((end['hand'], end['lib']), (5, 7))

    def test_o_que_o_registro_nao_explica_ja_estava_na_mesa_e_o_resto_e_acerto(self):
        """Carta posta no campo por fora do registro: entra na mesa de partida, sem inventar jogada."""
        card = self.table.cards(self.a, 'hand')[0]
        GameObject.objects.filter(id=card.id).update(zone='battlefield', battlefield_row='creatures', is_tapped=True)
        self.act(self.a, 'change_life', {'target_seat': 1, 'delta': -1})
        self.act(self.a, 'next_turn')
        other = self.table.cards(self.b, 'hand')[0]
        GameObject.objects.filter(id=other.id).update(zone='exile')
        self.act(self.b, 'next_turn')
        data = self.table.data()
        rebuild(self, data, self.table.raw_frames())
        key = replay.short_id(card.id)
        self.assertEqual(data['turns'][0]['start']['players'][0]['bf'], [{'i': key, 'r': 'c', 'c': card.card_id}])
        self.assertEqual(data['turns'][0]['fix'], [['card', 0, 'bf', {'i': key, 'r': 'c', 't': 1, 'c': card.card_id}]])
        fix = data['turns'][1]['fix']
        self.assertEqual([(op[0], op[1], op[2]) for op in fix], [('pl', 1, 'hand'), ('add', 1, 'ex')])
        self.assertIsNone(fix[1][5])     # o acerto nao diz de onde a carta veio: nao ha movimento inventado

    def test_turno_sem_retrato_no_meio_da_partida(self):
        card = self.table.cards(self.a, 'hand')[0]
        self.act(self.a, 'move_card', {'object_id': str(card.id), 'zone': 'battlefield'})
        self.act(self.a, 'next_turn')
        other = self.table.cards(self.b, 'hand')[0]
        self.act(self.b, 'move_card', {'object_id': str(other.id), 'zone': 'battlefield'})
        self.act(self.b, 'next_turn')
        self.act(self.a, 'tap_card', {'object_id': str(card.id)})
        self.act(self.a, 'next_turn')
        GameReplayFrame.objects.filter(game=self.table.game, turn=2).delete()
        data = self.table.data()
        rebuild(self, data)
        second, third = data['turns'][1], data['turns'][2]
        self.assertIsNone(second['frame'])
        self.assertEqual([play[5] for play in second['plays']], [[], []])
        self.assertEqual(third['fix'], [])
        self.assertEqual([c['i'] for c in third['start']['players'][1]['bf']], [replay.short_id(other.id)])

    def test_pagina_abre_com_os_dados_dos_passos(self):
        card = self.table.cards(self.a, 'hand')[0]
        self.act(self.a, 'move_card', {'object_id': str(card.id), 'zone': 'battlefield'})
        self.act(self.a, 'next_turn')
        session = self.client.session
        session[ACCESS_SESSION_KEY] = True
        session[PLAYER_SESSION_KEY] = str(self.a.player_id)
        session.save()
        response = self.client.get(reverse('game_replay', args=[self.table.game.id]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'id="rpStage"')
        self.assertContains(response, 'js/replay.js')
        data = response.context['page_data']
        self.assertEqual(data['checked'], [(1, 0, 0)])


class RandomGamesTests(Replay2Base):
    """Partidas geradas, com muitas jogadas diferentes."""

    def play(self, table, turns, wild=False, end=True):
        rng = table.rng
        named = 0
        for number in range(turns):
            me = table.active()
            others = [seat for seat in table.seats if seat.id != me.id and seat.is_alive]
            if not others:
                break
            for _ in range(rng.randint(4, 12)):
                move = rng.choice(self.MOVES + (self.WILD if wild else ()))
                getattr(self, 'do_' + move)(table, me, rng.choice(others), rng)
                if rng.random() < 0.07:
                    table.act(me, 'undo', must=False)
            if number == turns - 1 and end:
                for seat in others[1:]:
                    table.act(me, 'change_life', {'target_seat': seat.seat_position, 'delta': -200})
                table.act(me, 'change_life', {'target_seat': others[0].seat_position, 'delta': -200})
            else:
                table.act(me, 'next_turn', must=False)
            named += 1
        return table

    MOVES = ('draw', 'play', 'play', 'play', 'tap', 'tap', 'untap_all', 'counter', 'uncounter', 'die', 'exile', 'bounce',
             'raise', 'life', 'life', 'cmd_damage', 'poison', 'marks', 'named', 'token', 'copy', 'kill_token', 'attach',
             'note', 'title', 'daynight', 'mill', 'discard', 'cast', 'uncast', 'give', 'tuck', 'phase', 'attack', 'dice',
             'scry', 'reveal', 'instant', 'gy_to_lib', 'shuffle')
    WILD = ('face_down', 'face_flip', 'row', 'tapped_token', 'twin', 'twin', 'steal_back', 'mulligan')

    @staticmethod
    def pick(rng, cards):
        return rng.choice(cards) if cards else None

    def move(self, table, me, card, zone, **extra):
        if card is not None:
            table.act(me, 'move_card', dict({'object_id': str(card.id), 'zone': zone}, **extra), must=False)

    def do_draw(self, table, me, other, rng):
        table.act(me, 'draw_card', must=False)

    def do_play(self, table, me, other, rng):
        self.move(table, me, self.pick(rng, table.cards(me, 'hand')), 'battlefield')

    def do_instant(self, table, me, other, rng):
        self.move(table, me, self.pick(rng, table.cards(me, 'hand')), 'graveyard')

    def do_tap(self, table, me, other, rng):
        card = self.pick(rng, table.cards(me, 'battlefield'))
        if card:
            table.act(me, 'tap_card', {'object_id': str(card.id)})

    def do_untap_all(self, table, me, other, rng):
        table.act(me, 'untap_all')

    def do_counter(self, table, me, other, rng):
        card = self.pick(rng, table.cards(me, 'battlefield'))
        if card:
            table.act(me, 'add_counter', {'object_id': str(card.id), 'counter_type': rng.choice(['+1/+1', 'carga'])})

    def do_uncounter(self, table, me, other, rng):
        card = self.pick(rng, [c for c in table.cards(me, 'battlefield') if any((c.counters or {}).values())])
        if card:
            kind = next(key for key, value in card.counters.items() if value)
            table.act(me, 'remove_counter', {'object_id': str(card.id), 'counter_type': kind})

    def do_die(self, table, me, other, rng):
        self.move(table, me, self.pick(rng, table.cards(me, 'battlefield')), 'graveyard')

    def do_exile(self, table, me, other, rng):
        self.move(table, me, self.pick(rng, table.cards(me, 'battlefield') + table.cards(me, 'graveyard')), 'exile')

    def do_bounce(self, table, me, other, rng):
        self.move(table, me, self.pick(rng, table.cards(me, 'battlefield')), 'hand')

    def do_raise(self, table, me, other, rng):
        card = self.pick(rng, [c for c in table.cards(me, 'graveyard') + table.cards(me, 'exile') if not c.is_token])
        self.move(table, me, card, rng.choice(['battlefield', 'battlefield', 'hand']))

    def do_life(self, table, me, other, rng):
        target = rng.choice([me, other, other])
        table.act(me, 'change_life', {'target_seat': target.seat_position, 'delta': rng.choice([-1, -1, -3, -6, -11, 2, 5])})

    def do_cmd_damage(self, table, me, other, rng):
        commander = GameObject.objects.filter(game=table.game, owner=me, is_commander=True).first()
        table.act(me, 'commander_damage', {'target_seat': other.seat_position, 'commander_id': str(commander.id),
                                           'delta': rng.choice([1, 2, 4, -1])}, must=False)

    def do_poison(self, table, me, other, rng):
        table.act(me, 'poison', {'target_seat': other.seat_position, 'delta': rng.choice([1, 2, -1])})

    def do_marks(self, table, me, other, rng):
        table.act(me, 'player_counter', {'target_seat': rng.choice([me, other]).seat_position,
                                         'color': rng.choice(['red', 'blue', 'green']), 'delta': rng.choice([1, 2, -1])})

    def do_named(self, table, me, other, rng):
        kind = rng.choice(['energy', 'experience', 'other'])
        data = {'kind': kind, 'delta': rng.choice([1, 3, -1])}
        if kind == 'other' and rng.random() < 0.5:
            data['name'] = rng.choice(['pistas', 'fichas de ouro'])
        table.act(me, 'named_counter', data)

    def do_token(self, table, me, other, rng):
        name = rng.choice(['Soldado', 'Tesouro', 'Zumbi'])
        table.act(me, 'create_token', {
            'token_name': name, 'token_type': 'Artifact Token' if name == 'Tesouro' else 'Creature Token',
            'token_power': '' if name == 'Tesouro' else '2', 'token_toughness': '' if name == 'Tesouro' else '2',
            'count': rng.randint(1, 3), 'row': 'enchantments' if name == 'Tesouro' else 'creatures'})

    def do_copy(self, table, me, other, rng):
        card = self.pick(rng, [c for c in table.cards(me, 'battlefield') + table.cards(other, 'battlefield') if not c.is_face_down])
        if card:
            table.act(me, 'copy_object', {'object_id': str(card.id), 'count': rng.randint(1, 2)})

    def do_kill_token(self, table, me, other, rng):
        self.move(table, me, self.pick(rng, [c for c in table.cards(me, 'battlefield') if c.is_token]),
                  rng.choice(['graveyard', 'exile', 'hand']))

    def do_attach(self, table, me, other, rng):
        field = table.cards(me, 'battlefield')
        if len(field) >= 2:
            one, two = rng.sample(field, 2)
            table.act(me, 'attach', {'object_id': str(one.id), 'target_id': str(two.id) if rng.random() < 0.8 else ''}, must=False)

    def do_note(self, table, me, other, rng):
        card = self.pick(rng, table.cards(me, 'battlefield'))
        if card:
            table.act(me, 'card_note', {'object_id': str(card.id), 'text': rng.choice(['ataca', 'enjoo: sim', ''])})

    def do_title(self, table, me, other, rng):
        table.act(me, 'set_title', {'title': rng.choice(['monarch', 'initiative']),
                                    'seat': rng.choice([me.seat_position, other.seat_position, None])})

    def do_daynight(self, table, me, other, rng):
        table.act(me, 'set_daynight', {'value': rng.choice(['day', 'night', None])})

    def do_mill(self, table, me, other, rng):
        table.act(me, 'mill', {'count': rng.randint(1, 3)}, must=False)

    def do_discard(self, table, me, other, rng):
        table.act(me, 'discard_random', {'count': 1}, must=False)

    def do_cast(self, table, me, other, rng):
        self.move(table, me, self.pick(rng, table.cards(me, 'command')), 'battlefield')

    def do_uncast(self, table, me, other, rng):
        card = GameObject.objects.filter(game=table.game, owner=me, is_commander=True).exclude(zone='command').first()
        if card and card.zone in ('battlefield', 'graveyard', 'exile'):
            self.move(table, me, card, 'command')

    def do_give(self, table, me, other, rng):
        self.move(table, me, self.pick(rng, table.cards(me, 'battlefield')), 'battlefield', target_seat=other.seat_position)

    def do_tuck(self, table, me, other, rng):
        card = self.pick(rng, [c for c in table.cards(me, 'battlefield') + table.cards(me, 'graveyard') + table.cards(me, 'hand')
                               if not c.is_token and not c.is_face_down])
        if card:
            table.act(me, rng.choice(['put_top', 'put_bottom', 'shuffle_into']), {'object_id': str(card.id)})

    def do_phase(self, table, me, other, rng):
        if rng.random() < 0.5 and table.fresh().current_phase != 'cleanup':
            table.act(me, 'next_phase')
        else:
            table.act(me, 'go_to_phase', {'phase': rng.choice(['main1', 'combat_begin', 'main2', 'end'])})

    def do_attack(self, table, me, other, rng):
        field = table.cards(me, 'battlefield')
        if field:
            table.act(me, 'declare_attack', {'object_ids': [str(c.id) for c in rng.sample(field, min(2, len(field)))],
                                             'target_seat': other.seat_position}, must=False)

    def do_dice(self, table, me, other, rng):
        table.act(me, 'roll_dice', {'sides': 20})

    def do_scry(self, table, me, other, rng):
        table.act(me, 'scry', {'count': 2})

    def do_reveal(self, table, me, other, rng):
        table.act(me, 'reveal_hand', must=False)

    def do_gy_to_lib(self, table, me, other, rng):
        if rng.random() < 0.3:
            table.act(me, 'zone_to_library', {'zone': rng.choice(['graveyard', 'exile'])})

    def do_shuffle(self, table, me, other, rng):
        table.act(me, 'shuffle_library')

    # ---- o que o registro nao diz por inteiro: a mesa confere do mesmo jeito, com acerto
    def do_face_down(self, table, me, other, rng):
        self.move(table, me, self.pick(rng, table.cards(me, 'hand')), 'battlefield', face_down=True)

    def do_face_flip(self, table, me, other, rng):
        card = self.pick(rng, [c for c in table.cards(me, 'battlefield') if not c.is_token])
        if card:
            table.act(me, 'face_down', {'object_id': str(card.id)})

    def do_row(self, table, me, other, rng):
        card = self.pick(rng, table.cards(me, 'battlefield'))
        if card:
            table.act(me, 'set_battlefield_row', {'object_id': str(card.id), 'row': rng.choice(['creatures', 'lands'])})

    def do_tapped_token(self, table, me, other, rng):
        table.act(me, 'create_token', {'token_name': 'Tesouro', 'token_type': 'Artifact Token', 'count': 2, 'is_tapped': True})

    def do_twin(self, table, me, other, rng):
        """Outra copia de uma carta que o jogador ja tem a vista: o nome deixa de dizer qual e."""
        seen = self.pick(rng, [c for c in table.cards(me, 'battlefield') + table.cards(me, 'graveyard') if c.card_id and not c.is_token])
        hand = self.pick(rng, table.cards(me, 'hand'))
        if seen and hand:
            GameObject.objects.filter(id=hand.id).update(card=seen.card)
            self.move(table, me, hand, rng.choice(['battlefield', 'graveyard']))

    def do_steal_back(self, table, me, other, rng):
        card = self.pick(rng, [c for c in table.cards(other, 'battlefield') if c.owner_id == me.id])
        self.move(table, me, card, rng.choice(['battlefield', 'graveyard', 'hand']), target_seat=me.seat_position)

    def do_mulligan(self, table, me, other, rng):
        if rng.random() < 0.2:
            table.act(me, 'mulligan', must=False)

    def test_partidas_de_quatro_jogadores_sao_reconstruidas_sem_acerto(self):
        """Cartas de nomes diferentes: o registro basta, e cada fim de turno confere sem acerto nenhum."""
        self.separate()
        for seed in (11, 23, 37, 58):
            with self.subTest(seed=seed):
                table = self.play(Table(self, players=4, hand=7, library=40, seed=seed), turns=14)
                data = self.exact(table)
                self.assertGreaterEqual(len(data['turns']), 12)
                self.assertTrue(data['finished'])
                moved = sum(1 for turn in data['turns'] for play in turn['plays'] if play[5])
                self.assertGreater(moved, 60)

    def test_jogadas_iguais_juntadas_no_desfazer(self):
        """Sem separar as jogadas: o desfazer da mesa junta as iguais feitas em seguida."""
        # A mesa mede o intervalo no relogio dela e o replay pelo horario do registro: com a maquina lenta os dois
        # podem cair de lados diferentes do 1,5 s. Aqui o teste e do ajuntamento, entao o intervalo nao conta.
        self.merge_always()
        for seed in (5, 91):
            with self.subTest(seed=seed):
                table = self.play(Table(self, players=3, hand=7, library=30, seed=seed), turns=8)
                self.exact(table)

    def test_partida_em_andamento_e_partida_de_dois(self):
        self.merge_always()   # sem depender do relogio: ver o teste de cima
        table = self.play(Table(self, players=2, hand=7, library=30, seed=3), turns=7, end=False)
        data = self.exact(table)
        self.assertTrue(data['turns'][-1]['live'])
        self.assertIsNone(data['turns'][-1]['frame'])

    def test_com_cartas_repetidas_viradas_para_baixo_e_mudanca_de_fileira_a_mesa_confere_com_acerto(self):
        """O que o registro nao diz (qual das copias, qual carta foi virada, a fileira) fica para o acerto."""
        self.separate()
        total = fixes = unsure = 0
        for seed in (2, 19, 44, 73, 88):
            with self.subTest(seed=seed):
                table = self.play(Table(self, players=4, hand=7, library=40, seed=seed), turns=12, wild=True)
                data = table.data()
                rebuild(self, data, table.raw_frames())
                total += sum(len(turn['plays']) for turn in data['turns'])
                fixes += sum(item[2] for item in data['checked'])
                unsure += sum(item[1] for item in data['checked'])
        # a reconstrucao continua sendo quase toda feita pelas jogadas, e nao pelo acerto
        self.assertLess(fixes, total * 0.12, (total, fixes, unsure))

    def test_quarenta_turnos_com_a_mesa_cheia_nao_demoram(self):
        self.separate()
        table = Table(self, players=4, hand=7, library=92, seed=7)
        rng = table.rng
        for number in range(40):
            me = table.active()
            other = rng.choice([seat for seat in table.seats if seat.id != me.id])
            table.act(me, 'draw_card', must=False)
            for card in table.cards(me, 'hand')[:2]:
                self.move(table, me, card, 'battlefield')
            for card in table.cards(me, 'battlefield')[:6]:
                table.act(me, 'tap_card', {'object_id': str(card.id)})
            table.act(me, 'create_token', {'token_name': 'Soldado', 'token_type': 'Creature Token', 'count': 1})
            table.act(me, 'change_life', {'target_seat': other.seat_position, 'delta': -1})
            table.act(me, 'next_turn')
        began = time.perf_counter()
        data = self.exact(table)
        spent = time.perf_counter() - began
        self.assertEqual(len(data['turns']), 41)
        self.assertGreater(sum(len(p['bf']) for p in data['turns'][39]['frame']['players']), 90)
        self.assertLess(spent, 6, 'a pagina do replay demorou %.1f s para montar os dados' % spent)
        self.assertLess(len(json.dumps(data, separators=(',', ':'))), 1500000)
