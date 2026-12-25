"""ASSISTENTES: testes das acoes da mesa dos tres modulos (habilidades, gatilhos, marcadores).

A leitura das cartas esta em engine/assist/tests_assistentes.py. Aqui fica o que depende da
partida gravada: previa que nao muda nada, confirmacao que aplica tudo de uma vez (ou nada),
recusas, mesa que mudou, duplo clique, desfazer, lembrete que so o dono recebe, modulo
desligado que nao muda nada na mesa.
"""
from accounts.models import PlayerProfile
from cards.models import Card
from engine.assist import board
from engine.assist.tests_assistentes import CARDS
from game.models import Game, GameAction, GameObject, GamePlayer

from . import consumers
from .tests_autopay import AutopayBase, LAND_TEXT, card
from engine.bot import turn as bot_turn
from engine.bot.tests import BotTableBase, make_card

ALL_ON = {'abilities': True, 'triggers': True, 'counters': True}


class AssistentesBase(AutopayBase):
    modules = ALL_ON

    def setUp(self):
        super().setUp()
        board.forget_flags()
        self.turn_on(self.a, **self.modules)

    def turn_on(self, gp, **modules):
        PlayerProfile.objects.filter(id=gp.player_id).update(assist=dict(modules))
        board.forget_flags()

    # ----- montar a mesa
    def make(self, name, **extra):
        if name in LAND_TEXT:
            return card(name, 'Basic Land \u2014 %s' % name, text='({T}: Add {%s}.)' % LAND_TEXT[name])
        type_line, text, loyalty = CARDS[name]
        return card(name, type_line, text=text, loyalty=loyalty or None, **extra)

    def permanent(self, gp, name, tapped=False, **extra):
        return GameObject.objects.create(game=self.game, card=self.make(name), owner=gp, controller=gp,
                                         zone='battlefield', is_tapped=tapped, **extra)

    def in_hand(self, gp, name, **extra):
        return GameObject.objects.create(game=self.game, card=self.make(name, **extra), owner=gp, controller=gp, zone='hand')

    def lands(self, gp, name, amount):
        return [self.permanent(gp, name) for _ in range(amount)]

    def play(self, gp, obj, zone='battlefield'):
        result = self.act(gp, 'move_card', {'object_id': str(obj.id), 'zone': zone})
        self.assertTrue(result['success'], result)
        return result

    # ----- habilidades
    def ability(self, gp, obj, index=None, **request):
        if index is None:     # a primeira do menu (a habilidade de mana simples nao entra nele)
            index = self.act(gp, 'ability_list', {'object_id': str(obj.id)})['abilities'][0]['index']
        result = self.act(gp, 'ability_preview', {'object_id': str(obj.id), 'index': index, **request})
        self.assertTrue(result['success'], result)
        self.assertTrue(result['private'])
        return result['preview']

    def activate(self, gp, obj, preview, key=None, **extra):
        data = {'object_id': str(obj.id), 'index': preview['index'], 'rev': preview['rev'], 'sig': preview['sig'],
                'key': key or self.new_key(), **preview['request'], **extra}
        return self.act(gp, 'ability_confirm', data)

    # ----- conferir
    def seat_state(self, gp):
        return consumers.state_for_seat(self.state(gp), gp.seat_position if gp is not None else None)

    def reminders(self, gp=None):
        gp = gp or self.a
        return consumers.state_for_seat(self.state(gp), gp.seat_position).get('assist_rem', [])

    def hand(self, gp=None):
        return GameObject.objects.filter(game=self.game, owner=gp or self.a, zone='hand').count()

    def log(self):
        return list(GameAction.objects.filter(game=self.game).values_list('display_text', flat=True))

    def counters(self, obj):
        return GameObject.objects.get(id=obj.id).counters or {}

    def pass_turn(self, gp):
        result = self.act(gp, 'next_turn')
        self.assertTrue(result['success'], result)

    def snapshot(self):
        game = Game.objects.get(id=self.game.id)
        objects = sorted((str(o.id), o.zone, o.is_tapped, str(o.counters), str(o.controller_id))
                         for o in GameObject.objects.filter(game=self.game))
        players = sorted((p.seat_position, p.life, p.poison_counters) for p in GamePlayer.objects.filter(game=self.game))
        table = {key: value for key, value in (game.table_state or {}).items() if key not in ('assist_done',)}
        return objects, players, table, GameAction.objects.filter(game=self.game).count()


class AbilityActionTests(AssistentesBase):
    def test_lista_e_previa_nao_mudam_nada(self):
        tome = self.permanent(self.a, 'Jayemdae Tome')
        self.lands(self.a, 'Island', 4)
        before = self.snapshot()
        listed = self.act(self.a, 'ability_list', {'object_id': str(tome.id)})
        self.assertTrue(listed['success'] and listed['private'])
        self.assertEqual([(row['cost'], row['effect']) for row in listed['abilities']], [('{4}, {T}', 'Draw a card.')])
        self.assertEqual(listed['abilities'][0]['effects'], ['comprar 1 carta'])
        preview = self.ability(self.a, tome)
        self.assertTrue(preview['payable'])
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(consumers._undo, {})

    def test_confirmar_paga_tudo_aplica_o_efeito_e_registra(self):
        tome = self.permanent(self.a, 'Jayemdae Tome')
        lands = self.lands(self.a, 'Island', 4)
        cards = self.hand()
        preview = self.ability(self.a, tome, apply=[0])
        result = self.activate(self.a, tome, preview)
        self.assertTrue(result['success'], result)
        self.assertNotIn('private', result)                       # a mesa inteira recebe o estado novo
        self.assertTrue(self.fresh(tome).is_tapped)
        self.assertTrue(all(self.fresh(land).is_tapped for land in lands))
        self.assertEqual(self.hand(), cards + 1)
        nick = self.a.player.nickname
        self.assertIn('%s ativou Jayemdae Tome ({4}, {T}): Draw a card.' % nick, self.log())
        self.assertEqual(GameAction.objects.filter(game=self.game, action_type='activate').count(), 1)

    def test_sem_marcar_o_efeito_a_mesa_so_anuncia(self):
        tome = self.permanent(self.a, 'Jayemdae Tome')
        self.lands(self.a, 'Island', 4)
        cards = self.hand()
        preview = self.ability(self.a, tome)
        self.assertEqual(preview['request']['apply'], [0])        # a sugestao e aplicar; o jogador pode desmarcar
        result = self.activate(self.a, tome, self.ability(self.a, tome, apply=[]))
        self.assertTrue(result['success'], result)
        self.assertEqual(self.hand(), cards)
        self.assertTrue(self.fresh(tome).is_tapped)

    def test_um_desfazer_devolve_a_ativacao_inteira(self):
        tome = self.permanent(self.a, 'Jayemdae Tome')
        lands = self.lands(self.a, 'Island', 4)
        before = self.snapshot()
        self.assertTrue(self.activate(self.a, tome, self.ability(self.a, tome, apply=[0]))['success'])
        self.assertEqual(len(consumers._undo[str(self.game.id)]), 1)
        self.assertEqual(consumers._undo[str(self.game.id)][-1]['label'], 'ativar habilidade')
        self.assertTrue(self.act(self.a, 'undo')['success'])
        after = self.snapshot()
        self.assertEqual(after[:3], before[:3])                   # cartas, vida e mesa como antes
        self.assertFalse(self.fresh(tome).is_tapped)
        self.assertFalse(any(self.fresh(land).is_tapped for land in lands))

    def test_duas_ativacoes_seguidas_sao_duas_entradas_do_desfazer(self):
        staff = self.permanent(self.a, 'Staff of Domination')
        self.lands(self.a, 'Island', 4)
        self.assertTrue(self.activate(self.a, staff, self.ability(self.a, staff, index=1, apply=[0]))['success'])
        self.assertEqual(self.life(), 41)
        self.assertTrue(self.activate(self.a, staff, self.ability(self.a, staff, index=0))['success'])   # {1}: desvira
        self.assertEqual(len(consumers._undo[str(self.game.id)]), 2)

    def test_mesa_que_mudou_recusa_e_devolve_a_previa_nova(self):
        tome = self.permanent(self.a, 'Jayemdae Tome')
        lands = self.lands(self.a, 'Island', 4)
        preview = self.ability(self.a, tome, apply=[0])
        self.act(self.a, 'tap_card', {'object_id': str(lands[0].id)})     # uma fonte virou depois da previa
        before = self.snapshot()
        result = self.activate(self.a, tome, preview)
        self.assertFalse(result['success'])
        self.assertEqual((result['code'], result['private']), ('stale', True))
        self.assertFalse(result['preview']['payable'])
        self.assertEqual(self.snapshot(), before)

    def test_duplo_clique_nao_ativa_duas_vezes(self):
        staff = self.permanent(self.a, 'Staff of Domination')
        self.lands(self.a, 'Island', 6)
        preview = self.ability(self.a, staff, index=0)            # {1}: Untap this artifact
        self.assertTrue(self.activate(self.a, staff, preview, key='mesma-chave-1')['success'])
        again = self.activate(self.a, staff, preview, key='mesma-chave-1')
        self.assertEqual((again['success'], again['code']), (False, 'duplicate'))
        self.assertEqual(GameAction.objects.filter(game=self.game, action_type='activate').count(), 1)
        self.assertEqual(self.activate(self.a, staff, preview, key='x')['code'], 'bad_key')

    def test_custo_manual_pede_a_confirmacao_do_jogador(self):
        good = self.permanent(self.a, 'Greater Good')
        preview = self.ability(self.a, good)
        self.assertEqual(preview['manual'], ['Sacrifice a creature'])
        refused = self.activate(self.a, good, preview)
        self.assertEqual((refused['success'], refused['code']), (False, 'manual_ok'))
        self.assertEqual(GameAction.objects.filter(game=self.game, action_type='activate').count(), 0)
        self.assertTrue(self.activate(self.a, good, preview, manual_ok=True)['success'])
        self.assertTrue(any('ativou Greater Good (Sacrifice a creature)' in line for line in self.log()))

    def test_lealdade_parte_da_impressa_e_aplica_compra_e_vida(self):
        walker = self.permanent(self.a, 'Ob Nixilis Reignited')
        cards = self.hand()
        preview = self.ability(self.a, walker, index=0, apply=[0, 1])
        self.assertEqual(preview['steps'][0]['text'], 'lealdade 5 \u2192 6')
        self.assertTrue(self.activate(self.a, walker, preview)['success'])
        self.assertEqual(self.counters(walker), {'loyalty': 6})
        self.assertTrue(any('de lealdade em Ob Nixilis' in text for text in self.log()), self.log())   # ASSIST-2
        self.assertEqual((self.hand(), self.life()), (cards + 1, 39))
        self.assertTrue(self.act(self.a, 'undo')['success'])
        self.assertEqual(self.counters(walker), {})
        self.assertEqual((self.hand(), self.life()), (cards, 40))

    def test_lealdade_insuficiente_e_recusada(self):
        jace = self.permanent(self.a, 'Jace Beleren')
        preview = self.ability(self.a, jace, index=2)             # -10 com lealdade 3
        self.assertFalse(preview['payable'])
        result = self.activate(self.a, jace, preview)
        self.assertEqual((result['success'], result['code']), (False, 'problem'))
        self.assertEqual(self.counters(jace), {})

    def test_lealdade_x(self):
        ugin = self.permanent(self.a, 'Ugin, the Spirit Dragon', counters={'loyalty': 7})
        preview = self.ability(self.a, ugin, index=1, x=3)
        self.assertTrue(self.activate(self.a, ugin, preview)['success'])
        self.assertEqual(self.counters(ugin), {'loyalty': 4})
        self.assertTrue(any('X = 3' in line for line in self.log()))

    def test_sacrificar_a_propria_carta(self):
        stone = self.permanent(self.a, 'Mind Stone')
        self.lands(self.a, 'Island', 1)
        cards = self.hand()
        preview = self.ability(self.a, stone, apply=[0])
        self.assertEqual([step['kind'] for step in preview['steps']], ['tap', 'sac_self'])
        self.assertTrue(self.activate(self.a, stone, preview)['success'])
        self.assertEqual(self.fresh(stone).zone, 'graveyard')
        self.assertEqual(self.hand(), cards + 1)

    def test_marcador_como_custo_e_como_efeito(self):
        ballista = self.permanent(self.a, 'Walking Ballista', counters={'+1/+1': 2})
        self.lands(self.a, 'Island', 4)
        self.assertTrue(self.activate(self.a, ballista, self.ability(self.a, ballista, index=0, apply=[0]))['success'])
        self.assertEqual(self.counters(ballista), {'+1/+1': 3})
        self.assertTrue(self.activate(self.a, ballista, self.ability(self.a, ballista, index=1, apply=[]))['success'])
        self.assertEqual(self.counters(ballista), {'+1/+1': 2})

    def test_mana_como_efeito_vai_para_a_reserva(self):
        chandra = self.permanent(self.a, 'Chandra, Torch of Defiance')
        self.assertTrue(self.activate(self.a, chandra, self.ability(self.a, chandra, index=1, apply=[0]))['success'])
        self.assertEqual(self.pool(), {'R': 2})
        self.assertEqual(self.counters(chandra), {'loyalty': 5})
        self.assertTrue(self.act(self.a, 'undo')['success'])
        self.assertEqual(self.pool(), {})

    def test_pagar_vida_que_mata_pede_confirmacao(self):
        greed = self.permanent(self.a, 'Greed')
        self.lands(self.a, 'Swamp', 1)
        GamePlayer.objects.filter(id=self.a.id).update(life=2)
        preview = self.ability(self.a, greed)
        self.assertTrue(preview['lethal'])
        refused = self.activate(self.a, greed, preview)
        self.assertEqual((refused['success'], refused['code']), (False, 'lethal'))
        self.assertEqual(self.life(), 2)
        self.assertTrue(self.activate(self.a, greed, preview, lethal_ok=True)['success'])
        self.assertEqual(self.life(), 0)

    def test_null_rod_bloqueia_habilidade_de_artefato(self):
        tome = self.permanent(self.a, 'Jayemdae Tome')
        self.lands(self.a, 'Island', 4)
        Card.objects.create(scryfall_id=__import__('uuid').uuid4(), name='Null Rod', type_line='Artifact',
                            oracle_text="Activated abilities of artifacts can't be activated.", set_code='tst',
                            set_name='Teste', rarity='rare')
        GameObject.objects.create(game=self.game, card=Card.objects.get(name='Null Rod'), owner=self.b,
                                  controller=self.b, zone='battlefield')
        preview = self.ability(self.a, tome)
        self.assertFalse(preview['payable'])
        self.assertIn('Null Rod', preview['problems'][0])
        self.assertEqual(self.activate(self.a, tome, preview)['code'], 'problem')
        self.assertFalse(self.fresh(tome).is_tapped)

    def test_carta_de_outro_jogador_virada_para_baixo_ou_fora_do_campo(self):
        theirs = self.permanent(self.b, 'Jayemdae Tome')
        self.assertEqual(self.act(self.a, 'ability_list', {'object_id': str(theirs.id)})['code'], 'gone')
        self.assertEqual(self.act(self.a, 'ability_preview', {'object_id': str(theirs.id), 'index': 0})['code'], 'gone')
        hidden = self.permanent(self.a, 'Jayemdae Tome', is_face_down=True)
        self.assertEqual(self.act(self.a, 'ability_list', {'object_id': str(hidden.id)})['code'], 'gone')
        mine = self.permanent(self.a, 'Jayemdae Tome')
        self.assertEqual(self.act(self.a, 'ability_preview', {'object_id': str(mine.id), 'index': 7})['code'], 'gone')
        self.assertEqual(self.act(self.a, 'ability_list', {'object_id': 'nao-e-id'})['code'], 'gone')

    def test_falha_no_meio_nao_deixa_nada_pela_metade(self):
        # Comprar com a biblioteca vazia falha: a mana e a carta virada voltam junto
        tome = self.permanent(self.a, 'Jayemdae Tome')
        lands = self.lands(self.a, 'Island', 4)
        GameObject.objects.filter(game=self.game, owner=self.a, zone='library').delete()
        preview = self.ability(self.a, tome, apply=[0])
        before = self.snapshot()
        result = self.activate(self.a, tome, preview)
        self.assertEqual((result['success'], result['code']), (False, 'failed'))
        self.assertEqual(self.snapshot(), before)
        self.assertFalse(any(self.fresh(land).is_tapped for land in lands))

    def test_ficha_descrita_pela_tela_so_quando_o_texto_cria_ficha(self):
        outpost = self.permanent(self.a, 'Kjeldoran Outpost')
        self.lands(self.a, 'Plains', 2)
        token = {'token_name': 'Soldier', 'token_type': 'Creature \u2014 Soldier', 'token_power': '1',
                 'token_toughness': '1', 'token_colors': 'W', 'count': 1}
        self.assertTrue(self.activate(self.a, outpost, self.ability(self.a, outpost), token=token)['success'])
        self.assertEqual(GameObject.objects.filter(game=self.game, is_token=True, token_name='Soldier').count(), 1)
        self.assertTrue(self.act(self.a, 'undo')['success'])       # a ficha sai junto: uma entrada so
        self.assertEqual(GameObject.objects.filter(game=self.game, is_token=True).count(), 0)
        tome = self.permanent(self.a, 'Jayemdae Tome')
        self.lands(self.a, 'Island', 4)
        self.assertTrue(self.activate(self.a, tome, self.ability(self.a, tome), token=token)['success'])
        self.assertEqual(GameObject.objects.filter(game=self.game, is_token=True).count(), 0)

    def test_dicas_do_estado(self):
        tome = self.permanent(self.a, 'Jayemdae Tome')
        ring = self.permanent(self.a, 'Sol Ring')
        theirs = self.permanent(self.b, 'Jayemdae Tome')          # B nao ligou nada
        ballista = self.permanent(self.a, 'Walking Ballista')
        hints = self.state()['assist_hints']
        self.assertEqual(hints[str(tome.id)], {'a': 1})
        self.assertNotIn(str(ring.id), hints)
        self.assertNotIn(str(theirs.id), hints)
        self.assertEqual(hints[str(ballista.id)]['a'], 2)


class ModulesOffTests(AssistentesBase):
    modules = {}

    def test_desligado_nada_muda_na_mesa(self):
        tome = self.permanent(self.a, 'Jayemdae Tome')
        self.permanent(self.a, 'Phyrexian Arena')
        self.permanent(self.a, 'Rhystic Study')
        state = self.state()
        self.assertNotIn('assist_hints', state)
        self.assertNotIn('assist_rem', state)
        for action in ('ability_list', 'ability_preview', 'counter_list'):
            result = self.act(self.a, action, {'object_id': str(tome.id), 'index': 0})
            self.assertEqual((result['success'], result['code']), (False, 'off'), action)
        self.assertEqual(self.act(self.a, 'proliferate', {'key': 'chave-teste-9', 'objects': []})['code'], 'off')
        self.play(self.b, self.in_hand(self.b, 'Elvish Visionary'))
        self.pass_turn(self.a)
        self.pass_turn(self.b)
        self.assertEqual((Game.objects.get(id=self.game.id).table_state or {}).get('assist_rem'), None)
        self.assertEqual(consumers.state_for_seat(self.state(), 0).get('assist_rem'), None)

    def test_so_o_modulo_ligado_vale(self):
        tome = self.permanent(self.a, 'Jayemdae Tome')
        self.turn_on(self.a, counters=True)
        self.assertEqual(self.act(self.a, 'ability_list', {'object_id': str(tome.id)})['code'], 'off')
        self.assertTrue(self.act(self.a, 'counter_list', {'object_id': str(tome.id)})['success'])
        self.assertNotIn(str(tome.id), self.state()['assist_hints'])


class TriggerReminderTests(AssistentesBase):
    def test_gatilho_de_manutencao_aparece_so_para_o_dono(self):
        arena = self.permanent(self.a, 'Phyrexian Arena')
        self.turn_on(self.b, triggers=True)
        self.pass_turn(self.a)                                    # turno de B: a Arena de A nao dispara
        self.assertEqual(self.reminders(self.a), [])
        self.pass_turn(self.b)                                    # turno de A
        (mine,) = self.reminders(self.a)
        self.assertEqual((mine['name'], mine['phase'], mine['obj']), ('Phyrexian Arena', 'upkeep', str(arena.id)))
        self.assertEqual([effect['text'] for effect in mine['fx']], ['comprar 1 carta', 'perder 1 de vida'])
        self.assertIn('At the beginning of your upkeep', mine['text'])
        self.assertEqual(self.reminders(self.b), [])              # B ligou o modulo e nao ve o lembrete de A
        self.assertEqual(consumers.state_for_seat(self.state(), None)['assist_rem'], [])   # quem assiste, nada

    def test_aplicar_o_lembrete_e_desfazer(self):
        self.permanent(self.a, 'Phyrexian Arena')
        self.pass_turn(self.a)
        self.pass_turn(self.b)
        (mine,) = self.reminders()
        cards = self.hand()
        result = self.act(self.a, 'reminder_apply', {'id': mine['id'], 'key': self.new_key()})
        self.assertTrue(result['success'], result)
        self.assertEqual((self.hand(), self.life()), (cards + 1, 39))
        self.assertEqual(self.reminders(), [])
        self.assertTrue(any('aplicou o gatilho de Phyrexian Arena' in line for line in self.log()))
        self.assertEqual(consumers._undo[str(self.game.id)][-1]['label'], 'aplicar lembrete')
        self.assertTrue(self.act(self.a, 'undo')['success'])
        self.assertEqual((self.hand(), self.life()), (cards, 40))
        self.assertEqual([item['id'] for item in self.reminders()], [mine['id']])    # volta para o jogador decidir de novo

    def test_feito_fecha_sem_mudar_a_mesa_e_nao_volta_com_o_desfazer_de_outro(self):
        self.permanent(self.a, 'Phyrexian Arena')
        land = self.permanent(self.b, 'Island')
        self.pass_turn(self.a)
        self.pass_turn(self.b)
        (mine,) = self.reminders()
        self.assertTrue(self.act(self.b, 'tap_card', {'object_id': str(land.id)})['success'])
        before = self.snapshot()
        result = self.act(self.a, 'reminder_done', {'id': mine['id']})
        self.assertTrue(result['success'] and result['private'])
        self.assertEqual(result['reminders'], [])
        after = self.snapshot()
        self.assertEqual((after[0], after[1], after[3]), (before[0], before[1], before[3]))   # sem jogada e sem registro
        self.assertTrue(self.act(self.b, 'undo')['success'])      # B desfaz a jogada dele, de antes do "Feito"
        self.assertEqual(self.reminders(), [])
        self.assertEqual(self.act(self.a, 'reminder_apply', {'id': mine['id'], 'key': self.new_key()})['code'], 'gone')

    def test_lembrete_velho_some_quando_o_turno_passa(self):
        self.permanent(self.a, 'Phyrexian Arena')
        self.pass_turn(self.a)
        self.pass_turn(self.b)
        self.assertEqual(len(self.reminders()), 1)
        self.pass_turn(self.a)
        self.assertEqual(self.reminders(), [])
        saved = (Game.objects.get(id=self.game.id).table_state or {}).get('assist_rem')
        self.assertFalse(any(saved.values()))

    def test_gatilho_que_depende_do_oponente(self):
        self.permanent(self.a, 'Rhystic Study')
        self.permanent(self.a, 'Smothering Tithe')
        mine = self.in_hand(self.a, 'Elvish Visionary')
        self.play(self.a, mine)                                   # a minha magica nao dispara o Rhystic Study
        self.assertEqual([item['name'] for item in self.reminders()], ['Elvish Visionary'])
        self.play(self.b, self.in_hand(self.b, 'Soul Warden'))
        names = sorted(item['name'] for item in self.reminders())
        self.assertEqual(names, ['Elvish Visionary', 'Rhystic Study'])
        study = next(item for item in self.reminders() if item['name'] == 'Rhystic Study')
        self.assertIn('conjurou Soul Warden', study['title'])
        self.assertEqual((study['cond'], study['notes']), (True, ['só se não for pago: \u201cunless that player pays {1}\u201d']))
        self.play(self.b, self.in_hand(self.b, 'Mind Stone'))
        study = next(item for item in self.reminders() if item['name'] == 'Rhystic Study')
        self.assertEqual(study['n'], 2)                           # dois disparos, um lembrete
        self.assertTrue(self.act(self.b, 'draw_card')['success'])
        tithe = next(item for item in self.reminders() if item['name'] == 'Smothering Tithe')
        self.assertIn('comprou carta', tithe['title'])
        self.assertTrue(self.act(self.a, 'draw_card')['success'])   # a minha compra nao
        self.assertEqual(next(item for item in self.reminders() if item['name'] == 'Smothering Tithe')['n'], 1)
        # "Feito" num lembrete de dois disparos tira um; "Ignorar" tira todos
        left = self.act(self.a, 'reminder_done', {'id': study['id'], 'n': 2})['reminders']
        self.assertEqual(next(item for item in left if item['name'] == 'Rhystic Study')['n'], 1)
        left = self.act(self.a, 'reminder_done', {'id': study['id'], 'n': 2})['reminders']     # reenvio: nao tira outro
        self.assertEqual(next(item for item in left if item['name'] == 'Rhystic Study')['n'], 1)
        left = self.act(self.a, 'reminder_done', {'id': tithe['id'], 'all': True})['reminders']
        self.assertNotIn('Smothering Tithe', [item['name'] for item in left])

    def test_terreno_e_carta_que_vai_para_o_cemiterio_nao_sao_magica_conjurada(self):
        self.permanent(self.a, 'Rhystic Study')
        self.play(self.b, GameObject.objects.create(game=self.game, card=self.make('Island'), owner=self.b,
                                                    controller=self.b, zone='hand'))
        self.play(self.b, self.in_hand(self.b, 'Mind Stone'), zone='graveyard')   # descarte
        self.assertEqual(self.reminders(), [])

    def test_magica_que_passa_pela_pilha_conta_uma_vez(self):
        self.permanent(self.a, 'Rhystic Study')
        spell = self.in_hand(self.b, 'Soul Warden')
        self.play(self.b, spell, zone='stack')
        self.play(self.b, spell, zone='battlefield')
        (study,) = self.reminders()
        self.assertEqual(study['n'], 1)

    def test_entrada_de_criatura_de_outro_jogador_e_aplicar_vida(self):
        self.permanent(self.a, 'Soul Warden')
        self.play(self.b, self.in_hand(self.b, 'Elvish Visionary'))
        (warden,) = self.reminders()
        self.assertEqual((warden['name'], warden['fx'][0]['text']), ('Soul Warden', 'ganhar 1 de vida'))
        self.assertTrue(self.act(self.a, 'reminder_apply', {'id': warden['id'], 'key': self.new_key()})['success'])
        self.assertEqual(self.life(), 41)
        self.play(self.b, self.in_hand(self.b, 'Mind Stone'))     # artefato: nao e criatura
        self.assertEqual(self.reminders(), [])

    def test_ficha_criada_tambem_entra(self):
        self.permanent(self.a, 'Soul Warden')
        made = self.act(self.b, 'create_token', {'token_name': 'Soldier', 'token_type': 'Creature \u2014 Soldier', 'count': 3})
        self.assertTrue(made['success'])
        (warden,) = self.reminders()
        self.assertEqual(warden['n'], 3)

    def test_morte_e_equipamento(self):
        artist = self.permanent(self.a, 'Blood Artist')
        clamp = self.permanent(self.a, 'Skullclamp')
        bear = self.permanent(self.a, 'Elvish Visionary')
        self.assertTrue(self.act(self.a, 'attach', {'object_id': str(clamp.id), 'target_id': str(bear.id)})['success'],
                        'anexar')
        self.play(self.a, bear, zone='graveyard')
        names = sorted(item['name'] for item in self.reminders())
        self.assertEqual(names, ['Blood Artist', 'Skullclamp'])
        clamp_reminder = next(item for item in self.reminders() if item['name'] == 'Skullclamp')
        self.assertEqual(clamp_reminder['fx'][0]['text'], 'comprar 2 cartas')
        self.play(self.a, artist, zone='exile')                   # exilar nao e morrer
        self.assertEqual(sorted(item['name'] for item in self.reminders()), ['Blood Artist', 'Skullclamp'])
        self.assertEqual(next(item for item in self.reminders() if item['name'] == 'Blood Artist')['n'], 1)

    def test_a_propria_morte(self):
        artist = self.permanent(self.a, 'Blood Artist')
        self.play(self.a, artist, zone='graveyard')
        (reminder,) = self.reminders()
        self.assertEqual((reminder['name'], reminder['title']), ('Blood Artist', 'Morreu'))

    def test_ataque(self):
        rider = self.permanent(self.a, 'Hellrider')
        other = self.permanent(self.a, 'Elvish Visionary')
        arcanist = self.permanent(self.a, 'Dreadhorde Arcanist')
        Game.objects.filter(id=self.game.id).update(current_phase='combat_attackers')
        ids = [str(rider.id), str(other.id), str(arcanist.id)]
        result = self.act(self.a, 'declare_attack', {'object_ids': ids, 'target_seat': self.b.seat_position})
        self.assertTrue(result['success'], result)
        found = {item['name']: item for item in self.reminders()}
        self.assertEqual(sorted(found), ['Dreadhorde Arcanist', 'Hellrider'])
        self.assertEqual(found['Hellrider']['n'], 3)              # uma vez por criatura atacante
        self.assertEqual(found['Dreadhorde Arcanist']['title'], 'Atacou')

    def test_carta_que_entra_no_meio_do_turno_lembra_as_etapas_que_faltam(self):
        self.play(self.a, self.in_hand(self.a, "Atraxa, Praetors' Voice"))
        (atraxa,) = self.reminders()
        self.assertEqual((atraxa['phase'], atraxa['prolif']), ('end', True))
        self.play(self.a, self.in_hand(self.a, 'Phyrexian Arena'))       # manutencao ja passou (fase principal)
        self.assertEqual(len(self.reminders()), 1)

    def test_ganhar_vida(self):
        mate = self.permanent(self.a, "Ajani's Pridemate")
        self.assertTrue(self.act(self.a, 'change_life', {'target_seat': 0, 'delta': 2})['success'])
        (reminder,) = self.reminders()
        self.assertEqual(reminder['fx'][0]['text'], 'pôr 1 marcador +1/+1 nesta permanente')
        self.assertTrue(self.act(self.a, 'reminder_apply', {'id': reminder['id'], 'key': self.new_key()})['success'])
        self.assertEqual(self.counters(mate), {'+1/+1': 1})
        self.assertTrue(self.act(self.a, 'change_life', {'target_seat': 0, 'delta': -3})['success'])   # perder nao dispara
        self.assertEqual(self.reminders(), [])
        self.assertTrue(self.act(self.b, 'change_life', {'target_seat': 1, 'delta': 3})['success'])    # vida de B nao
        self.assertEqual(self.reminders(), [])

    def test_ligar_e_desligar_no_meio_do_turno(self):
        self.turn_on(self.a)
        self.permanent(self.a, "Atraxa, Praetors' Voice")
        self.assertNotIn('assist_rem', self.state())
        self.assertTrue(self.act(self.a, 'assist_set', {'module': 'triggers', 'value': True})['success'])
        (atraxa,) = self.reminders()
        self.assertEqual(atraxa['phase'], 'end')
        self.assertTrue(self.act(self.a, 'assist_set', {'module': 'triggers', 'value': False})['success'])
        self.assertEqual((Game.objects.get(id=self.game.id).table_state or {}).get('assist_rem'), {})

    def test_carta_virada_para_baixo_nao_revela_nada(self):
        self.permanent(self.a, 'Rhystic Study')
        self.permanent(self.a, 'Soul Warden')
        hidden = self.in_hand(self.b, 'Elvish Visionary')
        result = self.act(self.b, 'move_card', {'object_id': str(hidden.id), 'zone': 'battlefield', 'face_down': True})
        self.assertTrue(result['success'], result)
        for item in self.reminders():
            self.assertNotIn('Elvish Visionary', item['title'] + item['text'] + item['name'])
        self.assertEqual(self.reminders(self.b), [])

    def test_um_erro_no_assistente_nunca_impede_a_jogada(self):
        self.permanent(self.a, 'Soul Warden')
        original = board.event_reminders
        board.event_reminders = lambda *args, **kwargs: 1 / 0
        try:
            with self.assertLogs('realtime.game', level='ERROR'):
                spell = self.in_hand(self.b, 'Elvish Visionary')
                self.play(self.b, spell)
        finally:
            board.event_reminders = original
        self.assertEqual(self.fresh(spell).zone, 'battlefield')


class CounterActionTests(AssistentesBase):
    def test_entra_com_marcadores_vira_sugestao_e_um_clique_confirma(self):
        trike = self.in_hand(self.a, 'Triskelion')
        self.play(self.a, trike)
        self.assertEqual(self.counters(trike), {})                # nada muda sozinho
        (suggestion,) = self.reminders()
        self.assertEqual((suggestion['m'], suggestion['ctr']['counter'], suggestion['ctr']['amount']), ('counters', '+1/+1', 3))
        result = self.act(self.a, 'reminder_apply', {'id': suggestion['id'], 'key': self.new_key()})
        self.assertTrue(result['success'], result)
        self.assertEqual(self.counters(trike), {'+1/+1': 3})
        self.assertEqual(self.reminders(), [])
        self.assertTrue(self.act(self.a, 'undo')['success'])
        self.assertEqual(self.counters(trike), {})
        self.assertEqual(len(self.reminders()), 1)

    def test_x_vem_do_autopay(self):
        self.turn_on(self.a, autopay=True, **ALL_ON)
        self.lands(self.a, 'Island', 4)
        ballista = self.in_hand(self.a, 'Walking Ballista', mana_cost='{X}{X}')
        preview = self.act(self.a, 'autopay_preview', {'object_id': str(ballista.id), 'x': 2})['preview']
        paid = self.act(self.a, 'autopay_confirm', {'object_id': str(ballista.id), 'rev': preview['rev'],
                                                    'sig': preview['sig'], 'key': self.new_key(), **preview['request']})
        self.assertTrue(paid['success'], paid)
        (suggestion,) = self.reminders()
        self.assertEqual((suggestion['ctr']['ask'], suggestion['ctr']['x']), (True, 2))
        refused = self.act(self.a, 'reminder_apply', {'id': suggestion['id'], 'key': self.new_key()})
        self.assertEqual(refused['code'], 'amount')               # quantidade que o texto nao fixa: o jogador diz
        self.assertTrue(self.act(self.a, 'reminder_apply', {'id': suggestion['id'], 'key': self.new_key(), 'amount': 2})['success'])
        self.assertEqual(self.counters(ballista), {'+1/+1': 2})

    def test_lealdade_inicial(self):
        jace = self.in_hand(self.a, 'Jace Beleren')
        self.play(self.a, jace)
        (suggestion,) = self.reminders()
        self.assertEqual((suggestion['ctr']['counter'], suggestion['ctr']['amount']), ('loyalty', 3))
        self.assertTrue(self.act(self.a, 'reminder_apply', {'id': suggestion['id'], 'key': self.new_key()})['success'])
        self.assertEqual(self.counters(jace), {'loyalty': 3})
        # ASSIST-2: a linha da sugestao aplicada tambem diz o marcador em portugues
        self.assertTrue(any('sugestão de marcador de Jace Beleren: pôr 3 marcadores de lealdade' in text
                            for text in self.log()), self.log())
        self.assertFalse(any('loyalty' in text for text in self.log()), self.log())

    def test_saga_capitulo_ao_entrar_e_na_fase_principal(self):
        saga = self.in_hand(self.a, 'History of Benalia')
        self.play(self.a, saga)
        first = next(item for item in self.reminders() if item.get('ctr'))
        self.assertEqual(sorted(first['saga']), ['1', '2', '3'])
        self.assertTrue(self.act(self.a, 'reminder_apply', {'id': first['id'], 'key': self.new_key()})['success'])
        self.assertEqual(self.counters(saga), {'lore': 1})
        self.assertTrue(any('capítulo 1' in line for line in self.log()))
        self.pass_turn(self.a)
        self.assertEqual(self.reminders(), [])                    # turno de B: a Saga nao anda
        self.pass_turn(self.b)
        (second,) = self.reminders()
        self.assertEqual((second['phase'], second['ctr']['counter'], second['ctr']['amount']), ('main1', 'lore', 1))
        # pelo menu da carta da no mesmo, e a sugestao aberta sai junto
        listed = self.act(self.a, 'counter_list', {'object_id': str(saga.id)})
        (row,) = listed['suggestions']
        self.assertEqual((row['chapter'], row['label']), (2, 'Saga: capítulo 2'))
        self.assertIn('Knight creature token', row['text'])
        applied = self.act(self.a, 'counter_apply', {'object_id': str(saga.id), 'suggestion': row['key'],
                                                     'key': self.new_key()})
        self.assertTrue(applied['success'], applied)
        self.assertEqual(self.counters(saga), {'lore': 2})
        self.assertEqual(self.reminders(), [])
        self.assertTrue(any('capítulo 2' in line for line in self.log()))

    def test_marcadores_pelo_menu_da_carta(self):
        saga = self.permanent(self.a, 'History of Benalia', counters={'lore': 2})
        listed = self.act(self.a, 'counter_list', {'object_id': str(saga.id)})
        (row,) = listed['suggestions']
        self.assertEqual(row['chapter'], 3)
        result = self.act(self.a, 'counter_apply', {'object_id': str(saga.id), 'suggestion': row['key'], 'key': self.new_key()})
        self.assertTrue(result['success'], result)
        self.assertEqual(self.counters(saga), {'lore': 3})
        self.assertEqual(self.act(self.a, 'counter_list', {'object_id': str(saga.id)})['suggestions'], [])   # acabou
        self.assertTrue(self.act(self.a, 'undo')['success'])
        self.assertEqual(self.counters(saga), {'lore': 2})

    def test_fading_e_manutencao_cumulativa(self):
        wire = self.permanent(self.a, 'Tangle Wire', counters={'fade': 1})
        remora = self.permanent(self.a, 'Mystic Remora')
        self.pass_turn(self.a)
        self.pass_turn(self.b)
        found = {item['name']: item for item in self.reminders() if item.get('ctr')}
        self.assertEqual((found['Tangle Wire']['ctr']['counter'], found['Tangle Wire']['ctr']['amount']), ('fade', -1))
        self.assertEqual((found['Mystic Remora']['ctr']['counter'], found['Mystic Remora']['ctr']['amount']), ('age', 1))
        self.assertTrue(self.act(self.a, 'reminder_apply', {'id': found['Tangle Wire']['id'], 'key': self.new_key()})['success'])
        self.assertEqual(self.counters(wire), {'fade': 0})
        self.assertTrue(self.act(self.a, 'reminder_apply', {'id': found['Mystic Remora']['id'], 'key': self.new_key()})['success'])
        self.assertEqual(self.counters(remora), {'age': 1})
        # sem marcador para tirar: a sugestao continua (e hora de sacrificar), mas aplicar e recusado
        self.pass_turn(self.a)
        self.pass_turn(self.b)
        again = next(item for item in self.reminders() if item['name'] == 'Tangle Wire' and item.get('ctr'))
        self.assertEqual(self.act(self.a, 'reminder_apply', {'id': again['id'], 'key': self.new_key()})['code'], 'empty')

    def test_sugestao_de_outro_modulo_desligado(self):
        self.turn_on(self.a, triggers=True)
        trike = self.in_hand(self.a, 'Triskelion')
        self.play(self.a, trike)
        self.assertEqual(self.reminders(), [])                    # marcadores desligado: sem sugestao
        self.assertEqual(self.act(self.a, 'counter_list', {'object_id': str(trike.id)})['code'], 'off')

    def test_proliferar(self):
        mine = self.permanent(self.a, 'Walking Ballista', counters={'+1/+1': 2, 'marker-red': 1})
        theirs = self.permanent(self.b, 'Jace Beleren', counters={'loyalty': 4})
        plain = self.permanent(self.a, 'Sol Ring')
        GamePlayer.objects.filter(id=self.b.id).update(poison_counters=3)
        Game.objects.filter(id=self.game.id).update(table_state={'named': {'0': {'energy': 2, 'storm': 5}}})
        result = self.act(self.a, 'proliferate', {
            'key': self.new_key(), 'objects': [str(mine.id), str(theirs.id), str(plain.id)], 'players': [0, 1]})
        self.assertTrue(result['success'], result)
        self.assertEqual(self.counters(mine), {'+1/+1': 3, 'marker-red': 1})     # etiqueta colorida nao e marcador
        self.assertEqual(self.counters(theirs), {'loyalty': 5})
        self.assertEqual(self.counters(plain), {})
        self.assertEqual(GamePlayer.objects.get(id=self.b.id).poison_counters, 4)
        self.assertEqual(GamePlayer.objects.get(id=self.a.id).poison_counters, 0)
        named = Game.objects.get(id=self.game.id).table_state['named']['0']
        self.assertEqual((named['energy'], named['storm']), (3, 5))             # storm nao prolifera
        line = next(text for text in self.log() if 'proliferou' in text)
        self.assertIn('Walking Ballista (+1/+1)', line)
        self.assertIn('Jace Beleren (lealdade)', line)        # o registro fala portugues (ASSIST-2)
        self.assertEqual(consumers._undo[str(self.game.id)][-1]['label'], 'proliferar')
        self.assertTrue(self.act(self.a, 'undo')['success'])
        self.assertEqual(self.counters(theirs), {'loyalty': 4})
        self.assertEqual(GamePlayer.objects.get(id=self.b.id).poison_counters, 3)
        self.assertEqual(Game.objects.get(id=self.game.id).table_state['named']['0']['energy'], 2)

    def test_proliferar_recusas(self):
        plain = self.permanent(self.a, 'Sol Ring')
        nothing = self.act(self.a, 'proliferate', {'key': self.new_key(), 'objects': [str(plain.id)], 'players': [1]})
        self.assertEqual((nothing['success'], nothing['code']), (False, 'nothing'))
        gone = self.act(self.a, 'proliferate', {'key': self.new_key(),
                                               'objects': ['00000000-0000-0000-0000-000000000000'], 'players': []})
        self.assertEqual(gone['code'], 'stale')
        self.assertEqual(self.act(self.a, 'proliferate', {'objects': [], 'players': []})['code'], 'bad_key')
        in_hand = self.in_hand(self.a, 'Triskelion')
        self.assertEqual(self.act(self.a, 'proliferate', {'key': self.new_key(), 'objects': [str(in_hand.id)]})['code'], 'stale')


# ================================================================ partida contra a maquina
class ChosenPlayerEffectTests(AssistentesBase):
    """Efeito em um jogador escolhido (rodada 4): "target player loses", "damage to any target", "that player"."""
    players = 3

    def setUp(self):
        super().setUp()
        self.c = self.seats[2]

    def one(self, name):
        found = [item for item in self.reminders() if item['name'] == name]
        self.assertEqual(len(found), 1, self.reminders())
        return found[0]

    def lives(self):
        return tuple(self.life(gp) for gp in (self.a, self.b, self.c))

    def test_habilidade_com_qualquer_alvo_pede_o_jogador(self):
        sorin = self.permanent(self.a, 'Sorin Markov', counters={'loyalty': 4})
        preview = self.ability(self.a, sorin)
        first = preview['effects'][0]
        self.assertEqual((first['kind'], first['who'], first['choices'], first['target']), ('player_lose', 'any', [0, 1, 2], None))
        self.assertNotIn('choices', preview['effects'][1])
        before = self.snapshot()
        refused = self.activate(self.a, sorin, preview)
        self.assertEqual((refused['success'], refused['code']), (False, 'target'))
        self.assertEqual(self.snapshot(), before)                  # sem alvo, nada foi pago nem aplicado
        preview = self.ability(self.a, sorin, targets={'0': 2})
        self.assertEqual(preview['effects'][0]['target'], 2)
        self.assertTrue(self.activate(self.a, sorin, preview)['success'])
        self.assertEqual(self.lives(), (42, 40, 38))
        self.assertEqual(self.counters(sorin), {'loyalty': 6})
        self.assertTrue(self.act(self.a, 'undo')['success'])       # uma entrada so
        self.assertEqual((self.lives(), self.counters(sorin)), ((40, 40, 40), {'loyalty': 4}))

    def test_alvo_que_nao_pode_ser_e_ignorado(self):
        sorin = self.permanent(self.a, 'Sorin Markov', counters={'loyalty': 4})
        for wrong in (7, -1, '1', True, None):
            preview = self.ability(self.a, sorin, targets={'0': wrong})
            self.assertIsNone(preview['effects'][0]['target'], wrong)
        GamePlayer.objects.filter(id=self.c.id).update(is_alive=False)
        preview = self.ability(self.a, sorin, targets={'0': 2})   # quem ja saiu da partida nao e alvo
        self.assertEqual((preview['effects'][0]['choices'], preview['effects'][0]['target']), ([0, 1], None))
        # desmarcado o efeito, a habilidade e paga sem pedir alvo
        preview = self.ability(self.a, sorin, apply=[1])
        self.assertTrue(self.activate(self.a, sorin, preview)['success'])
        self.assertEqual(self.lives(), (42, 40, 40))

    def test_gatilho_com_jogador_alvo(self):
        self.permanent(self.a, 'Blood Artist')
        dead = self.permanent(self.a, 'Elvish Visionary')
        self.play(self.a, dead, zone='graveyard')
        item = self.one('Blood Artist')
        self.assertEqual([(effect['kind'], effect.get('who', '')) for effect in item['fx']], [('player_lose', 'player'), ('gain', '')])
        before = self.snapshot()
        for targets in (None, {'0': 9}, {'0': '1'}, {'1': 1}):
            data = {'id': item['id'], 'key': self.new_key()}
            if targets is not None:
                data['targets'] = targets
            refused = self.act(self.a, 'reminder_apply', data)
            self.assertEqual((refused['success'], refused['code']), (False, 'target'), targets)
        self.assertEqual(self.snapshot(), before)
        result = self.act(self.a, 'reminder_apply', {'id': item['id'], 'key': self.new_key(), 'targets': {'0': 1}})
        self.assertTrue(result['success'], result)
        self.assertEqual(self.lives(), (41, 39, 40))
        self.assertTrue(self.act(self.a, 'undo')['success'])
        self.assertEqual(self.lives(), (40, 40, 40))

    def test_aquele_jogador_e_quem_comprou(self):
        self.permanent(self.a, 'Underworld Dreams')
        self.assertTrue(self.act(self.c, 'draw_card', {'count': 1})['success'])
        item = self.one('Underworld Dreams')
        self.assertEqual((item['ev'], item['fx'][0]['who'], item['fx'][0]['text']), (2, 'that', 'causar 1 de dano àquele jogador'))
        # pedir outro jogador nao muda quem leva: e sempre o do acontecimento
        result = self.act(self.a, 'reminder_apply', {'id': item['id'], 'key': self.new_key(), 'targets': {'0': 1}})
        self.assertTrue(result['success'], result)
        self.assertEqual(self.lives(), (40, 40, 39))
        # a compra de outro oponente e outro lembrete, nao soma com o primeiro
        self.assertTrue(self.act(self.b, 'draw_card', {'count': 1})['success'])
        self.assertTrue(self.act(self.c, 'draw_card', {'count': 1})['success'])
        found = sorted(entry['ev'] for entry in self.reminders() if entry['name'] == 'Underworld Dreams')
        self.assertEqual(found, [1, 2])
        # a minha compra nao dispara
        self.assertTrue(self.act(self.a, 'draw_card', {'count': 1})['success'])
        self.assertEqual(len([entry for entry in self.reminders() if entry['name'] == 'Underworld Dreams']), 2)

    def test_aquele_jogador_que_ja_saiu_nao_leva(self):
        self.permanent(self.a, 'Underworld Dreams')
        self.assertTrue(self.act(self.c, 'draw_card', {'count': 1})['success'])
        item = self.one('Underworld Dreams')
        GamePlayer.objects.filter(id=self.c.id).update(is_alive=False)
        refused = self.act(self.a, 'reminder_apply', {'id': item['id'], 'key': self.new_key()})
        self.assertEqual((refused['success'], refused['code']), (False, 'target'))
        self.assertEqual(self.lives(), (40, 40, 40))


class NewTriggerTests(AssistentesBase):
    """Gatilhos que a mesa passou a acompanhar (rodada 4), cada um com uma carta de verdade."""
    players = 3

    def setUp(self):
        super().setUp()
        self.c = self.seats[2]

    def named(self, name, gp=None):
        return [item for item in self.reminders(gp) if item['name'] == name]

    def one(self, name):
        found = self.named(name)
        self.assertEqual(len(found), 1, self.reminders())
        return found[0]

    def attack(self, gp, creatures, target):
        Game.objects.filter(id=self.game.id).update(current_phase='combat_attackers')
        result = self.act(gp, 'declare_attack', {'object_ids': [str(obj.id) for obj in creatures],
                                                 'target_seat': target.seat_position})
        self.assertTrue(result['success'], result)

    def apply(self, item, **extra):
        result = self.act(self.a, 'reminder_apply', {'id': item['id'], 'key': self.new_key(), **extra})
        self.assertTrue(result['success'], result)
        return result

    # ----- dano de combate a um jogador: entre humanos nasce no ataque, como pergunta
    def test_dano_de_combate_da_propria_criatura(self):
        thief = self.permanent(self.a, 'Scroll Thief')
        self.attack(self.a, [thief], self.b)
        item = self.one('Scroll Thief')
        self.assertEqual((item['hit'], item['ev']), (2, 1))
        self.assertIn('se o dano passar', item['title'])
        hand = self.hand()
        self.apply(item)
        self.assertEqual(self.hand(), hand + 1)
        self.assertEqual(self.named('Scroll Thief'), [])

    def test_dano_de_combate_da_criatura_equipada(self):
        sword = self.permanent(self.a, 'Sword of Fire and Ice')
        bear = self.permanent(self.a, 'Elvish Visionary')
        other = self.permanent(self.a, 'Soul Warden')
        self.assertTrue(self.act(self.a, 'attach', {'object_id': str(sword.id), 'target_id': str(bear.id)})['success'])
        self.attack(self.a, [other], self.b)
        self.assertEqual(self.named('Sword of Fire and Ice'), [])       # quem atacou nao e a equipada
        self.attack(self.a, [bear], self.c)
        item = self.one('Sword of Fire and Ice')
        self.assertEqual((item['hit'], item['ev']), (2, 2))
        self.assertEqual([effect['kind'] for effect in item['fx']], ['player_lose', 'draw'])
        hand = self.hand()
        self.apply(item, targets={'0': 1})                               # 2 de dano em qualquer alvo: escolhi B
        self.assertEqual((self.life(self.b), self.life(self.c), self.hand()), (38, 40, hand + 1))

    def test_dano_de_combate_de_uma_criatura_que_eu_controlo(self):
        self.permanent(self.a, 'Toski, Bearer of Secrets')
        self.permanent(self.a, 'Professional Face-Breaker')
        first = self.permanent(self.a, 'Elvish Visionary')
        second = self.permanent(self.a, 'Soul Warden')
        self.attack(self.a, [first, second], self.b)
        self.assertEqual(self.one('Toski, Bearer of Secrets')['n'], 2)   # um por criatura que conectar
        breaker = self.one('Professional Face-Breaker')                  # "one or more": um so
        self.assertEqual((breaker['n'], breaker['hit']), (1, 2))
        # criatura de outro jogador atacando nao e "a creature you control"
        theirs = self.permanent(self.b, 'Elvish Visionary')
        self.attack(self.b, [theirs], self.c)
        self.assertEqual(self.one('Toski, Bearer of Secrets')['n'], 2)

    def test_edric_ve_o_ataque_dos_outros_aos_meus_oponentes(self):
        self.permanent(self.a, 'Edric, Spymaster of Trest')
        theirs = self.permanent(self.b, 'Elvish Visionary')
        self.attack(self.b, [theirs], self.a)
        self.assertEqual(self.named('Edric, Spymaster of Trest'), [])     # bateram em mim
        self.attack(self.b, [theirs], self.c)
        self.assertEqual(self.one('Edric, Spymaster of Trest')['ev'], 2)

    # ----- a propria magica
    def test_quando_voce_conjura_esta_magica(self):
        kozilek = self.in_hand(self.a, 'Kozilek, Butcher of Truth')
        self.play(self.a, kozilek)
        item = self.one('Kozilek, Butcher of Truth')
        self.assertEqual((item['title'], [effect['text'] for effect in item['fx']]),
                         ('Você conjurou esta mágica', ['comprar 4 cartas']))
        # pela pilha tambem
        other = self.in_hand(self.a, 'Kozilek, Butcher of Truth')
        self.play(self.a, other, zone='stack')
        self.assertEqual(len(self.named('Kozilek, Butcher of Truth')), 2)
        # posta no campo sem conjurar (do cemiterio): nao dispara
        third = GameObject.objects.create(game=self.game, card=self.make('Kozilek, Butcher of Truth'), owner=self.a,
                                          controller=self.a, zone='graveyard')
        self.play(self.a, third)
        self.assertEqual(len(self.named('Kozilek, Butcher of Truth')), 2)

    def test_a_permanente_conjurada_nao_dispara_o_proprio_gatilho_de_conjurar(self):
        self.play(self.a, self.in_hand(self.a, 'Beast Whisperer'))
        self.assertEqual(self.named('Beast Whisperer'), [])
        self.play(self.a, self.in_hand(self.a, 'Elvish Visionary'))
        self.assertEqual(self.one('Beast Whisperer')['n'], 1)

    # ----- a segunda do turno
    def test_segunda_magica_do_turno(self):
        self.permanent(self.a, 'Lotho, Corrupt Shirriff')
        self.play(self.b, self.in_hand(self.b, 'Sol Ring'))
        self.assertEqual(self.named('Lotho, Corrupt Shirriff'), [])
        self.play(self.b, self.in_hand(self.b, 'Elvish Visionary'))
        item = self.one('Lotho, Corrupt Shirriff')
        self.assertIn('2ª mágica do turno', item['title'])
        self.play(self.b, self.in_hand(self.b, 'Soul Warden'))            # a terceira nao dispara
        self.play(self.c, self.in_hand(self.c, 'Sol Ring'))               # a primeira de outro jogador tambem nao
        self.assertEqual(self.one('Lotho, Corrupt Shirriff')['n'], 1)
        self.play(self.c, self.in_hand(self.c, 'Soul Warden'))            # a segunda de C: outro disparo
        self.assertEqual(len(self.named('Lotho, Corrupt Shirriff')), 2)
        self.apply(item)                                                  # perde 1 e cria o Tesouro
        self.assertEqual(self.life(self.a), 39)
        self.assertEqual(GameObject.objects.filter(game=self.game, controller=self.a, is_token=True).count(), 1)

    def test_segunda_compra_do_turno_do_oponente(self):
        self.permanent(self.a, 'Faerie Mastermind')
        self.assertTrue(self.act(self.b, 'draw_card', {})['success'])
        self.assertEqual(self.named('Faerie Mastermind'), [])
        self.assertTrue(self.act(self.a, 'draw_card', {})['success'])     # as minhas compras nao contam
        self.assertTrue(self.act(self.a, 'draw_card', {})['success'])
        self.assertEqual(self.named('Faerie Mastermind'), [])
        self.assertTrue(self.act(self.b, 'draw_card', {})['success'])
        self.assertEqual(self.one('Faerie Mastermind')['n'], 1)
        self.assertTrue(self.act(self.b, 'draw_card', {})['success'])     # a terceira nao
        self.assertEqual(self.one('Faerie Mastermind')['n'], 1)

    def test_desfazer_a_segunda_compra_desfaz_a_conta(self):
        self.permanent(self.a, 'Faerie Mastermind')
        self.assertTrue(self.act(self.b, 'draw_card', {})['success'])
        self.assertTrue(self.act(self.b, 'draw_card', {})['success'])
        self.assertEqual(self.one('Faerie Mastermind')['n'], 1)
        before = self.hand(self.b)
        self.assertTrue(self.act(self.b, 'undo')['success'])
        self.assertEqual(self.named('Faerie Mastermind'), [])
        undone = before - self.hand(self.b)          # compras seguidas voltam juntas num desfazer so
        seen = (Game.objects.get(id=self.game.id).table_state.get('assist_seen') or {}).get('draw') or {}
        self.assertEqual(int(seen.get('1') or 0), 2 - undone)             # a conta volta junto com a mesa
        for _ in range(undone):
            self.assertEqual(self.named('Faerie Mastermind'), [])
            self.assertTrue(self.act(self.b, 'draw_card', {})['success'])
        self.assertEqual(self.one('Faerie Mastermind')['n'], 1)           # de novo a segunda

    def test_conta_do_turno_recomeca_no_turno_seguinte(self):
        self.permanent(self.a, 'Lotho, Corrupt Shirriff')
        self.play(self.c, self.in_hand(self.c, 'Sol Ring'))
        self.pass_turn(self.game_active())
        self.play(self.c, self.in_hand(self.c, 'Soul Warden'))            # a primeira deste turno
        self.assertEqual(self.named('Lotho, Corrupt Shirriff'), [])
        self.play(self.c, self.in_hand(self.c, 'Elvish Visionary'))
        self.assertEqual(len(self.named('Lotho, Corrupt Shirriff')), 1)

    def game_active(self):
        seat = Game.objects.get(id=self.game.id).active_player_seat
        return self.seats[seat]

    # ----- vida perdida, descarte
    def test_oponente_perde_vida(self):
        self.permanent(self.a, 'Exquisite Blood')
        self.assertTrue(self.act(self.b, 'change_life', {'target_seat': 1, 'delta': -3})['success'])
        item = self.one('Exquisite Blood')
        self.assertIn('perdeu 3 de vida', item['title'])
        self.assertTrue(self.act(self.a, 'change_life', {'target_seat': 0, 'delta': -2})['success'])   # eu perder nao dispara
        self.assertTrue(self.act(self.b, 'change_life', {'target_seat': 1, 'delta': 5})['success'])    # ganhar tambem nao
        self.assertEqual(self.one('Exquisite Blood')['n'], 1)

    def test_descarte_do_oponente(self):
        self.permanent(self.a, 'Waste Not')
        self.permanent(self.a, 'Megrim')
        land = self.in_hand(self.b, 'Island')
        self.play(self.b, land, zone='graveyard')
        waste = self.one('Waste Not')
        self.assertIn('add {B}{B}', waste['text'])                        # so a linha da carta de terreno
        megrim = self.one('Megrim')
        self.assertEqual((megrim['ev'], megrim['fx'][0]['who']), (1, 'that'))
        self.apply(megrim)
        self.assertEqual(self.life(self.b), 38)
        # o meu descarte nao dispara os dois; mover do campo para o cemiterio nao e descartar
        self.play(self.a, self.in_hand(self.a, 'Island'), zone='graveyard')
        self.play(self.b, self.permanent(self.b, 'Sol Ring'), zone='graveyard')
        self.assertEqual(len(self.named('Waste Not')), 1)

    def test_meu_descarte(self):
        self.permanent(self.a, 'Necropotence')
        self.play(self.a, self.in_hand(self.a, 'Sol Ring'), zone='graveyard')
        self.assertIn('descartou Sol Ring', self.one('Necropotence')['title'])

    # ----- entra desvirada, marcadores, virar, sacrificio
    def test_entra_desvirada_avisa_a_condicao(self):
        self.play(self.a, self.in_hand(self.a, 'Mystic Sanctuary'))
        item = self.one('Mystic Sanctuary')
        self.assertTrue(item['check'])
        self.assertIn('só se entrou desvirada', item['notes'])

    def test_marcador_posto_na_permanente(self):
        mage = self.permanent(self.a, 'Fathom Mage')
        witness = self.permanent(self.a, 'Evolution Witness')
        for _ in range(2):
            self.assertTrue(self.act(self.a, 'add_counter', {'object_id': str(mage.id), 'counter_type': '+1/+1'})['success'])
            self.assertTrue(self.act(self.a, 'add_counter', {'object_id': str(witness.id), 'counter_type': '+1/+1'})['success'])
        self.assertEqual(self.one('Fathom Mage')['n'], 2)                 # "a counter": um por marcador
        self.assertEqual(self.one('Evolution Witness')['n'], 1)           # "one or more": um so enquanto aberto
        self.assertTrue(self.act(self.a, 'add_counter', {'object_id': str(mage.id), 'counter_type': 'stun'})['success'])
        self.assertEqual(self.one('Fathom Mage')['n'], 2)                 # outro marcador nao dispara

    def test_virar_a_city_of_brass(self):
        city = self.permanent(self.a, 'City of Brass')
        self.assertTrue(self.act(self.a, 'tap_card', {'object_id': str(city.id)})['success'])
        item = self.one('City of Brass')
        self.assertEqual([effect['text'] for effect in item['fx']], ['levar 1 de dano'])
        self.apply(item)
        self.assertEqual(self.life(self.a), 39)
        self.assertTrue(self.act(self.a, 'tap_card', {'object_id': str(city.id)})['success'])   # desvirar nao dispara
        self.assertEqual(self.named('City of Brass'), [])

    def test_sacrificio_e_avisado_como_condicao(self):
        korvold = self.permanent(self.a, 'Korvold, Fae-Cursed King')
        rock = self.permanent(self.a, 'Sol Ring')
        self.play(self.a, rock, zone='graveyard')
        item = self.one('Korvold, Fae-Cursed King')
        self.assertTrue(item['check'])
        self.assertIn('só se foi sacrifício', item['notes'])
        self.play(self.b, self.permanent(self.b, 'Sol Ring'), zone='graveyard')     # o de outro jogador nao e meu sacrificio
        self.play(self.a, self.permanent(self.a, 'Soul Warden'), zone='exile')       # exilar nao e sacrificar
        self.assertEqual(self.one('Korvold, Fae-Cursed King')['n'], 1)
        self.apply(item)
        self.assertEqual(self.counters(korvold), {'+1/+1': 1})


class RoundFourEffectTests(AssistentesBase):
    """Efeitos sem alvo que a mesa passou a aplicar (rodada 4), cada um com uma carta de verdade."""

    def one(self, name):
        found = [item for item in self.reminders() if item['name'] == name]
        self.assertEqual(len(found), 1, self.reminders())
        return found[0]

    def apply(self, item, **extra):
        result = self.act(self.a, 'reminder_apply', {'id': item['id'], 'key': self.new_key(), **extra})
        self.assertTrue(result['success'], result)
        return result

    def test_dano_a_cada_oponente(self):
        self.permanent(self.a, 'Impact Tremors')
        self.play(self.a, self.in_hand(self.a, 'Elvish Visionary'))
        item = self.one('Impact Tremors')
        self.assertEqual([effect['text'] for effect in item['fx']], ['causar 1 de dano a cada oponente'])
        self.apply(item)
        self.assertEqual((self.life(self.a), self.life(self.b)), (40, 39))
        self.assertTrue(self.act(self.a, 'undo')['success'])       # uma entrada so
        self.assertEqual(self.life(self.b), 40)

    def test_cada_oponente_perde_e_eu_ganho(self):
        self.permanent(self.a, 'Zulaport Cutthroat')
        dead = self.permanent(self.a, 'Elvish Visionary')
        self.play(self.a, dead, zone='graveyard')
        self.apply(self.one('Zulaport Cutthroat'))
        self.assertEqual((self.life(self.a), self.life(self.b)), (41, 39))

    def test_marcador_em_cada_criatura_que_eu_controlo(self):
        self.permanent(self.a, "Cathars' Crusade")
        mine = self.permanent(self.a, 'Soul Warden')
        theirs = self.permanent(self.b, 'Soul Warden')
        rock = self.permanent(self.a, 'Sol Ring')
        entering = self.in_hand(self.a, 'Elvish Visionary')
        self.play(self.a, entering)
        self.apply(self.one("Cathars' Crusade"))
        self.assertEqual(self.counters(mine), {'+1/+1': 1})
        self.assertEqual(self.counters(entering), {'+1/+1': 1})
        self.assertEqual((self.counters(theirs), self.counters(rock)), ({}, {}))

    def test_ficha_do_gatilho_criada_pelo_servidor(self):
        self.permanent(self.a, 'Sai, Master Thopterist')
        self.play(self.a, self.in_hand(self.a, 'Sol Ring'))
        item = self.one('Sai, Master Thopterist')
        self.assertEqual([effect['text'] for effect in item['fx']], ['criar ficha Thopter 1/1'])
        self.apply(item)
        token = GameObject.objects.get(game=self.game, is_token=True)
        self.assertEqual((token.token_name, token.token_type, token.token_power, token.token_toughness, token.token_colors,
                          token.token_abilities, token.battlefield_row, token.controller_id),
                         ('Thopter', 'Artifact Creature Token \u2014 Thopter', '1', '1', 'C', 'Flying', 'creatures', self.a.id))
        self.assertTrue(self.act(self.a, 'undo')['success'])
        self.assertFalse(GameObject.objects.filter(game=self.game, is_token=True).exists())

    def test_ficha_de_nome_conhecido_ao_entrar_e_na_habilidade(self):
        goose = self.in_hand(self.a, 'Gilded Goose')
        self.play(self.a, goose)
        self.apply(self.one('Gilded Goose'))
        self.lands(self.a, 'Forest', 2)
        preview = self.ability(self.a, goose, index=0)
        self.assertEqual([effect['text'] for effect in preview['effects']], ['criar ficha Food'])
        # a tela ainda manda a ficha que ela leu: o servidor ja sabe criar e nao cria duas
        sent = {'token_name': 'Food', 'token_type': 'Artifact Token', 'count': 1}
        self.assertTrue(self.activate(self.a, goose, preview, token=sent)['success'])
        foods = list(GameObject.objects.filter(game=self.game, is_token=True, token_name='Food'))
        self.assertEqual(len(foods), 2)
        self.assertEqual({food.battlefield_row for food in foods}, {'enchantments'})
        self.assertIn('You gain 3 life', foods[0].token_abilities)

    def test_desvirar_a_propria_permanente(self):
        monolith = self.permanent(self.a, 'Basalt Monolith', tapped=True)
        self.lands(self.a, 'Island', 3)
        preview = self.ability(self.a, monolith)
        self.assertEqual([effect['text'] for effect in preview['effects']], ['desvirar esta permanente'])
        self.assertTrue(self.activate(self.a, monolith, preview)['success'])
        self.assertFalse(self.fresh(monolith).is_tapped)
        # ja desvirada: a habilidade so e paga, nada vira de volta
        self.lands(self.a, 'Island', 3)
        self.assertTrue(self.activate(self.a, monolith, self.ability(self.a, monolith))['success'])
        self.assertFalse(self.fresh(monolith).is_tapped)

    def test_busca_na_biblioteca_fica_para_a_tela_guiar(self):
        wilds = self.permanent(self.a, 'Evolving Wilds')
        preview = self.ability(self.a, wilds)
        (effect,) = preview['effects']
        self.assertEqual((effect['kind'], effect['word'], effect['dest'], effect.get('client')), ('search', 'basic land', 'tapped', True))
        self.assertEqual(effect['text'], 'buscar uma carta de terreno básico na biblioteca e pôr no campo, virada')
        self.assertEqual(preview['request']['apply'], [])              # nada para o servidor aplicar
        library = GameObject.objects.filter(game=self.game, owner=self.a, zone='library').count()
        result = self.activate(self.a, wilds, preview)
        self.assertTrue(result['success'], result)
        self.assertEqual(self.fresh(wilds).zone, 'graveyard')          # o custo (sacrificar) foi pago
        self.assertEqual([item['kind'] for item in result['activated']['client']], ['search'])
        # a biblioteca so muda quando o jogador escolher a carta na janela da mesa
        self.assertEqual(GameObject.objects.filter(game=self.game, owner=self.a, zone='library').count(), library)

    def test_gatilho_de_busca_vira_botao_e_nao_e_aplicado_pelo_servidor(self):
        self.play(self.a, self.in_hand(self.a, 'Solemn Simulacrum'))
        item = self.one('Solemn Simulacrum')
        self.assertEqual([(effect['kind'], effect.get('client')) for effect in item['fx']], [('search', True)])
        refused = self.act(self.a, 'reminder_apply', {'id': item['id'], 'key': self.new_key()})
        self.assertFalse(refused['success'])                           # so a busca: nao ha o que o servidor aplicar

    def test_proliferar_fica_para_a_janela_da_tela(self):
        bastion = self.permanent(self.a, "Karn's Bastion")
        self.lands(self.a, 'Island', 4)
        preview = self.ability(self.a, bastion)
        self.assertEqual([(effect['kind'], effect.get('client')) for effect in preview['effects']], [('proliferate', True)])
        self.assertEqual(preview['request']['apply'], [])
        result = self.activate(self.a, bastion, preview)
        self.assertTrue(result['success'], result)
        self.assertEqual(result['activated']['client'], [{'kind': 'proliferate', 'amount': 1}])

    def test_nivel_da_classe(self):
        talent = self.permanent(self.a, "Innkeeper's Talent")
        self.lands(self.a, 'Forest', 5)
        listed = self.act(self.a, 'ability_list', {'object_id': str(talent.id)})['abilities']
        self.assertEqual([row['effects'] for row in listed], [['passar para o nível 2'], ['passar para o nível 3']])
        skipping = self.ability(self.a, talent, index=listed[1]['index'])
        self.assertTrue(any('nível 1' in warning for warning in skipping['warnings']), skipping['warnings'])
        self.assertTrue(self.activate(self.a, talent, self.ability(self.a, talent, index=listed[0]['index']))['success'])
        self.assertEqual(self.counters(talent), {'level': 2})
        third = self.ability(self.a, talent, index=listed[1]['index'])
        self.assertEqual(third['warnings'], [])
        self.assertTrue(self.activate(self.a, talent, third)['success'])
        self.assertEqual(self.counters(talent), {'level': 3})

    def test_condicao_de_ativacao_nao_e_sugerida(self):
        idol = self.permanent(self.a, 'Idol of Oblivion')
        preview = self.ability(self.a, idol, index=0)
        self.assertTrue(preview['conditional'])
        self.assertEqual(preview['request']['apply'], [])           # o jogador marca se a condicao valer
        self.assertTrue(any('Activate only if you created a token this turn' in item for item in preview['notes']))
        cards = self.hand()
        self.assertTrue(self.activate(self.a, idol, self.ability(self.a, idol, index=0, apply=[0]))['success'])
        self.assertEqual(self.hand(), cards + 1)

    def test_virar_o_monarca(self):
        self.play(self.a, self.in_hand(self.a, 'Court of Grace'))
        item = next(entry for entry in self.reminders() if entry['title'] == 'Entrou no campo')
        self.assertEqual([effect['text'] for effect in item['fx']], ['virar o monarca'])
        self.apply(item)
        self.assertEqual(Game.objects.get(id=self.game.id).table_state['titles']['monarch'], 0)
        # o gatilho de manutencao tem "instead": continua so como lembrete
        upkeep = [entry for entry in self.reminders() if entry.get('phase') == 'upkeep']
        self.assertTrue(all(not entry.get('fx') for entry in upkeep), upkeep)

    def test_comprar_e_descartar_o_descarte_fica_com_o_jogador(self):
        god = self.permanent(self.a, 'The Locust God')
        self.lands(self.a, 'Island', 4)
        Card.objects.filter(name='Island').update(oracle_text='({T}: Add {U} or {R}.)\n{T}: Add {U}.\n{T}: Add {R}.')
        preview = self.ability(self.a, god)
        self.assertEqual([(effect['kind'], effect.get('hand')) for effect in preview['effects']], [('draw', None), ('discard', True)])
        self.assertEqual(preview['request']['apply'], [0])
        cards = self.hand()
        result = self.activate(self.a, god, preview)
        self.assertTrue(result['success'], result)
        self.assertEqual(self.hand(), cards + 1)                     # comprou; ninguem descartou por ele
        self.assertEqual(result['activated']['hand'], ['descartar 1 carta (você escolhe, à mão)'])

    def test_exilar_o_topo_da_biblioteca(self):
        breaker = self.permanent(self.a, 'Professional Face-Breaker')
        top = GameObject.objects.filter(game=self.game, owner=self.a, zone='library').order_by('zone_position').first()
        preview = self.ability(self.a, breaker)
        self.assertEqual(preview['manual'], ['Sacrifice a Treasure'])
        self.assertIn('você pode jogar a carta exilada neste turno', preview['notes'])
        self.assertTrue(self.activate(self.a, breaker, preview, manual_ok=True)['success'])
        self.assertEqual(self.fresh(top).zone, 'exile')


class AimedEffectTests(AssistentesBase):
    """Efeito em uma carta escolhida: so vale o que o texto deixa, e carta de outro jogador vira pedido."""

    def zone_of(self, obj):
        found = GameObject.objects.filter(id=obj.id).first()
        return found.zone if found else None

    def table(self):
        return Game.objects.get(id=self.game.id).table_state or {}

    def aims(self, reminder, gp=None):
        result = self.act(gp or self.a, 'reminder_targets', {'id': reminder['id']})
        self.assertTrue(result['success'] and result['private'], result)
        return result['cards']

    def apply(self, reminder, gp=None, **extra):
        return self.act(gp or self.a, 'reminder_apply', {'id': reminder['id'], 'key': self.new_key(), **extra})

    def test_habilidade_so_oferece_o_que_o_texto_deixa_e_nunca_escolhe_sozinha(self):
        key = self.permanent(self.a, 'Voltaic Key')
        ring = self.permanent(self.a, 'Sol Ring', tapped=True)
        self.permanent(self.a, 'Reclamation Sage')
        self.lands(self.a, 'Island', 1)
        preview = self.ability(self.a, key)
        effect = preview['effects'][0]
        self.assertEqual({card['name'] for card in effect['cards']}, {'Voltaic Key', 'Sol Ring'})
        self.assertIsNone(effect['target'])
        refused = self.activate(self.a, key, preview)
        self.assertEqual(refused['code'], 'target')
        self.assertFalse(self.fresh(key).is_tapped)
        preview = self.ability(self.a, key, targets={'0': str(ring.id)})
        self.assertEqual(preview['effects'][0]['text'], 'desvirar Sol Ring')
        result = self.activate(self.a, key, preview)
        self.assertTrue(result['success'], result)
        self.assertEqual((self.fresh(key).is_tapped, self.fresh(ring).is_tapped), (True, False))

    def test_alvo_fora_da_lista_e_ignorado(self):
        assassin = self.permanent(self.a, 'Royal Assassin')
        up = self.permanent(self.b, 'Reclamation Sage')
        preview = self.ability(self.a, assassin, targets={'0': str(up.id)})       # desvirada: nao serve
        self.assertIsNone(preview['effects'][0]['target'])
        self.assertEqual(preview['effects'][0]['cards'], [])
        self.assertEqual(preview['request']['apply'], [])                           # sem alvo, nada a aplicar

    def test_a_carta_que_sai_para_pagar_nao_e_alvo_e_um_desfazer_volta_tudo(self):
        bomb = self.permanent(self.a, 'Aether Spellbomb')
        sage = self.permanent(self.a, 'Reclamation Sage')
        self.lands(self.a, 'Island', 1)
        preview = self.ability(self.a, bomb, targets={'0': str(sage.id)})
        self.assertTrue(self.activate(self.a, bomb, preview)['success'])
        self.assertEqual((self.zone_of(bomb), self.zone_of(sage)), ('graveyard', 'hand'))
        self.assertTrue(self.act(self.a, 'undo')['success'])
        self.assertEqual((self.zone_of(bomb), self.zone_of(sage)), ('battlefield', 'battlefield'))

    def test_carta_de_outro_humano_vira_pedido_para_ele(self):
        self.turn_on(self.b, triggers=True)
        ring = self.permanent(self.b, 'Sol Ring')
        sage = self.in_hand(self.a, 'Reclamation Sage')
        self.play(self.a, sage)
        (mine,) = self.reminders(self.a)
        self.assertEqual([card['name'] for card in self.aims(mine)['0']], ['Sol Ring'])
        self.assertEqual(self.apply(mine)['code'], 'target')
        result = self.apply(mine, targets={'0': str(ring.id)})
        self.assertTrue(result['success'], result)
        self.assertEqual(result['told'], ['pedido enviado a %s: destruir Sol Ring' % self.b.player.nickname])
        self.assertEqual(self.zone_of(ring), 'battlefield')              # so o dono mexe
        self.assertEqual(self.reminders(self.a), [])
        (ask,) = self.reminders(self.b)
        self.assertEqual((ask['ask'], ask['fx'][0]['text']), (self.a.player.nickname, 'destruir Sol Ring'))
        self.assertTrue(self.apply(ask, self.b)['success'])
        self.assertEqual(self.zone_of(ring), 'graveyard')

    def test_outro_humano_sem_o_modulo_so_ve_no_registro(self):
        ring = self.permanent(self.b, 'Sol Ring')
        self.play(self.a, self.in_hand(self.a, 'Reclamation Sage'))
        (mine,) = self.reminders(self.a)
        result = self.apply(mine, targets={'0': str(ring.id)})
        self.assertIn('precisa resolver à mão: destruir Sol Ring', result['told'][0])
        self.assertEqual((self.zone_of(ring), self.reminders(self.b)), ('battlefield', []))
        self.assertTrue(any('escolheu Sol Ring' in line for line in self.log()))

    def test_voltar_do_cemiterio_e_exilar_de_la(self):
        old = GameObject.objects.create(game=self.game, card=self.make('Sol Ring'), owner=self.a, controller=self.a, zone='graveyard')
        theirs = GameObject.objects.create(game=self.game, card=self.make('Voltaic Key'), owner=self.b, controller=self.b, zone='graveyard')
        self.play(self.a, self.in_hand(self.a, 'Eternal Witness'))
        (mine,) = self.reminders(self.a)
        self.assertEqual([card['id'] for card in self.aims(mine)['0']], [str(old.id)])       # so do meu cemiterio
        self.assertEqual(self.apply(mine, targets={'0': str(theirs.id)})['code'], 'target')
        self.assertTrue(self.apply(mine, targets={'0': str(old.id)})['success'])
        self.assertEqual(self.zone_of(old), 'hand')

    def test_ate_um_alvo_deixa_aplicar_o_resto_sem_alvo(self):
        self.play(self.a, self.in_hand(self.a, "Hazel's Brewmaster"))
        (mine,) = self.reminders(self.a)
        self.assertTrue(self.apply(mine)['success'])
        self.assertTrue(GameObject.objects.filter(game=self.game, token_name='Food').exists())

    def test_exilar_e_devolver_dispara_a_entrada_de_novo(self):
        sage = self.permanent(self.a, 'Reclamation Sage')
        self.play(self.a, self.in_hand(self.a, 'Restoration Angel'))
        (mine,) = self.reminders(self.a)
        self.assertTrue(self.apply(mine, targets={'0': str(sage.id)})['success'])
        self.assertEqual(self.zone_of(sage), 'battlefield')
        self.assertEqual([item['name'] for item in self.reminders(self.a)], ['Reclamation Sage'])

    def test_marcador_no_alvo_e_aviso_de_indestrutivel(self):
        big = self.permanent(self.b, 'Darksteel Colossus')
        self.play(self.a, self.in_hand(self.a, 'Contagion Clasp'))
        (clasp,) = self.reminders(self.a)
        self.assertTrue(self.apply(clasp, targets={'0': str(big.id)})['success'])
        self.assertEqual(self.counters(big), {'-1/-1': 1})
        self.play(self.a, self.in_hand(self.a, 'Reclamation Sage'))
        (sage,) = self.reminders(self.a)
        warned = {card['name']: card['warn'] for card in self.aims(sage)['0']}
        self.assertIn('indestrutível', warned['Darksteel Colossus'])

    def test_dano_em_criatura_fica_marcado_ate_o_fim_do_turno_e_em_planeswalker_tira_lealdade(self):
        ballista = self.permanent(self.a, 'Walking Ballista', counters={'+1/+1': 4})
        sage = GameObject.objects.create(game=self.game, card=self.make('Reclamation Sage', power='2', toughness='1'),
                                         owner=self.b, controller=self.b, zone='battlefield')
        chandra = self.permanent(self.b, 'Chandra, Torch of Defiance')
        index = self.act(self.a, 'ability_list', {'object_id': str(ballista.id)})['abilities'][1]['index']

        def shoot(target):
            preview = self.ability(self.a, ballista, index, targets={'0': target})
            result = self.activate(self.a, ballista, preview)
            self.assertTrue(result['success'], result)
            return result['activated']['told']
        self.assertEqual(shoot(str(sage.id)), ['Reclamation Sage levou dano letal (1 de 1)'])
        self.assertEqual(self.zone_of(sage), 'battlefield')                # a mesa marca; quem enterra e o dono
        self.assertEqual(self.state(self.a)['assist_eot'][str(sage.id)], {'dmg': 1, 'dead': True})
        shoot(str(chandra.id))
        self.assertEqual(self.counters(chandra), {'loyalty': 3})
        shoot(self.b.seat_position)
        self.assertEqual(GamePlayer.objects.get(id=self.b.id).life, 39)
        self.pass_turn(self.a)
        self.assertEqual(self.state(self.a).get('assist_eot'), {})


class ChoiceTests(AssistentesBase):
    """"Choose one \u2014", X e o que se sacrifica para buscar."""

    def test_modo_de_habilidade_e_uma_linha_do_menu(self):
        jitte = self.permanent(self.a, "Umezawa's Jitte", counters={'charge': 2})
        rows = self.act(self.a, 'ability_list', {'object_id': str(jitte.id)})['abilities']
        self.assertEqual([row['effect'] for row in rows][2], 'You gain 2 life.')
        preview = self.ability(self.a, jitte, rows[2]['index'])
        self.assertTrue(self.activate(self.a, jitte, preview)['success'])
        self.assertEqual(self.counters(jitte)['charge'], 1)
        self.assertEqual(GamePlayer.objects.get(id=self.a.id).life, 42)

    def test_modo_de_gatilho_precisa_ser_escolhido(self):
        self.play(self.a, self.in_hand(self.a, 'Charming Prince'))
        (prince,) = self.reminders()
        self.assertEqual([mode['text'] for mode in prince['modes']][:2], ['Scry 2.', 'You gain 3 life.'])
        ask = {'id': prince['id'], 'key': self.new_key()}
        self.assertEqual(self.act(self.a, 'reminder_apply', ask)['code'], 'mode')
        self.assertEqual(self.act(self.a, 'reminder_apply', dict(ask, mode=2))['code'], 'nothing')
        self.assertTrue(self.act(self.a, 'reminder_apply', dict(ask, mode=1))['success'])
        self.assertEqual(GamePlayer.objects.get(id=self.a.id).life, 43)
        self.assertEqual(self.reminders(), [])

    def test_x_pago_vale_no_efeito(self):
        run = self.permanent(self.a, 'Kessig Wolf Run')
        sage = self.permanent(self.a, 'Reclamation Sage')
        self.lands(self.a, 'Mountain', 2)
        self.lands(self.a, 'Forest', 2)
        self.assertEqual(self.ability(self.a, run)['effects'], [])
        preview = self.ability(self.a, run, x=2, targets={'0': str(sage.id)})
        self.assertIn('+2/+0', preview['effects'][0]['text'])
        self.assertTrue(self.activate(self.a, run, preview)['success'])
        self.assertEqual(self.state(self.a)['assist_eot'][str(sage.id)], {'p': 2, 'kw': ['trample']})

    def test_terreno_que_se_sacrifica_para_buscar(self):
        land = self.in_hand(self.a, 'Riveteers Overlook')
        self.play(self.a, land)
        (item,) = self.reminders()
        result = self.act(self.a, 'reminder_apply', {'id': item['id'], 'key': self.new_key()})
        self.assertTrue(result['success'], result)
        self.assertEqual(GameObject.objects.get(id=land.id).zone, 'graveyard')
        self.assertEqual((GamePlayer.objects.get(id=self.a.id).life, result['id']), (41, item['id']))


class CountedEffectTests(AssistentesBase):
    """Quantidade contada na mesa, a carta do acontecimento, copia e emblema."""

    def life(self, gp):
        return GamePlayer.objects.get(id=gp.id).life

    def apply(self, item, **extra):
        return self.act(self.a, 'reminder_apply', {'id': item['id'], 'key': self.new_key(), **extra})

    def tokens(self, name):
        return GameObject.objects.filter(game=self.game, zone='battlefield', is_token=True, token_name=name)

    def test_krenko_conta_os_goblins(self):
        krenko = self.permanent(self.a, 'Krenko, Mob Boss')
        self.assertTrue(self.activate(self.a, krenko, self.ability(self.a, krenko))['success'])
        self.assertEqual(self.tokens('Goblin').count(), 1)
        self.act(self.a, 'tap_card', {'object_id': str(krenko.id)})
        result = self.activate(self.a, krenko, self.ability(self.a, krenko))
        self.assertTrue(result['success'], result)
        self.assertEqual(self.tokens('Goblin').count(), 3)                    # 1 + 2
        self.assertIn('contou 2', result['activated']['told'][0])

    def test_one_ring_conta_depois_de_por_o_marcador(self):
        ring = self.permanent(self.a, 'The One Ring', counters={'burden': 1})
        cards = self.hand()
        self.assertTrue(self.activate(self.a, ring, self.ability(self.a, ring))['success'])
        self.assertEqual((self.counters(ring)['burden'], self.hand()), (2, cards + 2))

    def test_exquisite_blood_ganha_o_que_o_oponente_perdeu(self):
        self.permanent(self.a, 'Exquisite Blood')
        self.act(self.b, 'change_life', {'target_seat': self.b.seat_position, 'delta': -3})
        self.act(self.b, 'change_life', {'target_seat': self.b.seat_position, 'delta': -2})
        items = self.reminders()
        self.assertEqual(sorted(item['fx'][0]['text'] for item in items), ['ganhar 2 de vida', 'ganhar 3 de vida'])   # nao se juntam
        for item in items:
            self.assertTrue(self.apply(item)['success'])
        self.assertEqual(self.life(self.a), 45)

    def test_great_henge_poe_o_marcador_na_que_entrou(self):
        self.permanent(self.a, 'The Great Henge')
        first, second = self.in_hand(self.a, 'Reclamation Sage'), self.in_hand(self.a, 'Hellrider')
        self.play(self.a, first)
        self.play(self.a, second)
        henge = [item for item in self.reminders() if item['name'] == 'The Great Henge']
        self.assertEqual(len(henge), 2)
        self.assertEqual(henge[0]['fx'][0]['text'], 'pôr 1 marcador +1/+1 em Reclamation Sage')
        self.assertTrue(self.apply(henge[1])['success'])
        self.assertEqual((self.counters(first), self.counters(second)), ({}, {'+1/+1': 1}))
        # a criatura saiu antes de aplicar: nada muda
        self.play(self.a, first, 'graveyard')
        self.assertEqual(self.apply(henge[0])['code'], 'target')

    def test_craterhoof_conta_as_criaturas(self):
        sage = self.permanent(self.a, 'Reclamation Sage')
        self.play(self.a, self.in_hand(self.a, 'Craterhoof Behemoth'))
        (item,) = self.reminders()
        self.assertTrue(self.apply(item)['success'])
        self.assertEqual(self.state(self.a)['assist_eot'][str(sage.id)], {'p': 2, 't': 2, 'kw': ['trample']})

    def test_kiki_jiki_copia_a_criatura_escolhida(self):
        kiki = self.permanent(self.a, 'Kiki-Jiki, Mirror Breaker')
        sage = self.permanent(self.a, 'Reclamation Sage')
        theirs = self.permanent(self.b, 'Hellrider')
        preview = self.ability(self.a, kiki, targets={'0': str(sage.id)})
        choices = [card['id'] for card in preview['effects'][0]['cards']]
        self.assertIn(str(sage.id), choices)
        self.assertNotIn(str(kiki.id), choices)       # e lendaria
        self.assertNotIn(str(theirs.id), choices)
        self.assertTrue(self.activate(self.a, kiki, preview)['success'])
        self.assertEqual(self.tokens('Reclamation Sage').count(), 1)

    def test_emblema_vira_anotacao_e_nao_entra_no_campo_como_permanente(self):
        elspeth = self.permanent(self.a, "Elspeth, Sun's Champion", counters={'loyalty': 7})
        rows = self.act(self.a, 'ability_list', {'object_id': str(elspeth.id)})['abilities']
        self.assertTrue(self.activate(self.a, elspeth, self.ability(self.a, elspeth, rows[-1]['index']))['success'])
        emblem = self.tokens('Emblema').get()
        self.assertIn('+2/+2', emblem.token_abilities)
        self.assertEqual(self.reminders(), [])

    def test_perda_contada_que_mata_pede_confirmacao(self):
        self.permanent(self.a, 'The One Ring', counters={'burden': 5})
        GamePlayer.objects.filter(id=self.a.id).update(life=5)
        self.pass_turn(self.a)
        self.pass_turn(self.b)
        while Game.objects.get(id=self.game.id).active_player_seat != self.a.seat_position:
            self.pass_turn([gp for gp in GamePlayer.objects.filter(game=self.game)
                            if gp.seat_position == Game.objects.get(id=self.game.id).active_player_seat][0])
        (item,) = [entry for entry in self.reminders() if entry['name'] == 'The One Ring' and entry['fx']]
        self.assertEqual(self.apply(item)['code'], 'lethal')
        self.assertEqual(self.life(self.a), 5)


class OwnCardEffectTests(AssistentesBase):
    """Efeitos nas proprias cartas: devolver, sacrificar, por no campo, anexar, voltar do cemiterio."""

    def apply(self, item, **extra):
        return self.act(self.a, 'reminder_apply', {'id': item['id'], 'key': self.new_key(), **extra})

    def targets(self, item):
        return [card['id'] for card in self.act(self.a, 'reminder_targets', {'id': item['id']})['cards']['0']]

    def zone(self, obj):
        return GameObject.objects.get(id=obj.id).zone

    def test_bounceland_devolve_o_terreno_escolhido(self):
        island = self.permanent(self.a, 'Island')
        theirs = self.permanent(self.b, 'Forest')
        chamber = self.in_hand(self.a, 'Simic Growth Chamber')
        self.play(self.a, chamber)
        (item,) = self.reminders()
        found = self.targets(item)
        self.assertEqual(sorted(found), sorted([str(island.id), str(chamber.id)]))
        self.assertNotIn(str(theirs.id), found)
        self.assertTrue(self.apply(item, targets={'0': str(island.id)})['success'])
        self.assertEqual((self.zone(island), self.zone(chamber)), ('hand', 'battlefield'))

    def test_por_terreno_da_mao_sem_contar_como_conjurar(self):
        self.permanent(self.a, 'Glaring Fleshraker')
        mine, theirs = self.in_hand(self.a, 'Forest'), self.in_hand(self.b, 'Forest')
        self.play(self.a, self.in_hand(self.a, 'Arboreal Grazer'))
        item = [entry for entry in self.reminders() if entry['name'] == 'Arboreal Grazer'][0]
        self.assertIn(str(mine.id), self.targets(item))
        self.assertNotIn(str(theirs.id), self.targets(item))
        self.assertEqual(self.apply(item, targets={'0': str(theirs.id)})['code'], 'target')
        self.assertTrue(self.apply(item, targets={'0': str(mine.id)})['success'])
        self.assertEqual((self.zone(mine), GameObject.objects.get(id=mine.id).is_tapped), ('battlefield', True))

    def test_se_fizer_sem_sacrificar_nao_compra(self):
        self.permanent(self.a, 'Wilhelt, the Rotcleaver')
        while not [entry for entry in self.reminders() if entry['name'].startswith('Wilhelt')]:
            seat = Game.objects.get(id=self.game.id).active_player_seat
            self.pass_turn(GamePlayer.objects.get(game=self.game, seat_position=seat))
        (item,) = [entry for entry in self.reminders() if entry['name'].startswith('Wilhelt')]
        cards = self.hand()
        self.assertEqual(self.apply(item)['code'], 'target')
        self.assertEqual(self.hand(), cards)
        zombie = GameObject.objects.create(game=self.game, is_token=True, token_name='Zombie', token_power='2', token_toughness='2',
                                           token_type='Creature Token \u2014 Zombie', owner=self.a, controller=self.a, zone='battlefield')
        self.assertTrue(self.apply(item, targets={'0': str(zombie.id)})['success'])
        self.assertFalse(GameObject.objects.filter(id=zombie.id).exists())
        self.assertEqual(self.hand(), cards + 1)

    def test_se_fizer_na_habilidade_acompanha_o_efeito_de_antes(self):
        cat = self.permanent(self.a, 'Temur Sabertooth')
        sage = self.permanent(self.a, 'Reclamation Sage')
        self.lands(self.a, 'Forest', 2)
        preview = self.ability(self.a, cat)
        self.assertEqual(preview['request']['apply'], [])
        preview = self.ability(self.a, cat, apply=[0], targets={'0': str(sage.id)})
        self.assertEqual(preview['request']['apply'], [0, 1])
        self.assertTrue(self.activate(self.a, cat, preview)['success'])
        self.assertEqual(self.zone(sage), 'hand')
        self.assertEqual(self.state(self.a)['assist_eot'][str(cat.id)]['kw'], ['indestructible'])

    def test_embercleave_anexa_na_criatura_escolhida(self):
        sage = self.permanent(self.a, 'Reclamation Sage')
        cleave = self.in_hand(self.a, 'Embercleave')
        self.play(self.a, cleave)
        item = [entry for entry in self.reminders() if entry['name'] == 'Embercleave'][0]
        self.assertTrue(self.apply(item, targets={'0': str(sage.id)})['success'])
        self.assertEqual(Game.objects.get(id=self.game.id).table_state['attach'], {str(cleave.id): str(sage.id)})

    def test_rancor_volta_para_a_mao(self):
        rancor = self.permanent(self.a, 'Rancor')
        self.play(self.a, rancor, 'graveyard')
        (item,) = self.reminders()
        self.assertEqual(item['fx'][0]['text'], 'voltar Rancor para a mão')
        self.assertTrue(self.apply(item)['success'])
        self.assertEqual(self.zone(rancor), 'hand')

    def test_adapt_so_sem_marcador(self):
        druid = self.permanent(self.a, 'Incubation Druid', counters={'+1/+1': 1})
        self.lands(self.a, 'Forest', 5)
        index = self.act(self.a, 'ability_list', {'object_id': str(druid.id)})['abilities'][-1]['index']
        result = self.activate(self.a, druid, self.ability(self.a, druid, index))
        self.assertTrue(result['success'], result)
        self.assertEqual(self.counters(druid)['+1/+1'], 1)
        self.assertIn('já tem marcador', result['activated']['told'][0])

    def test_desvirar_todos_os_terrenos_so_os_meus(self):
        self.permanent(self.a, 'Wilderness Reclamation')
        mine, theirs = self.permanent(self.a, 'Forest'), self.permanent(self.b, 'Forest')
        while not self.reminders():
            seat = Game.objects.get(id=self.game.id).active_player_seat
            self.pass_turn(GamePlayer.objects.get(game=self.game, seat_position=seat))
        GameObject.objects.filter(id__in=[mine.id, theirs.id]).update(is_tapped=True)
        (item,) = self.reminders()
        self.assertTrue(self.apply(item)['success'])
        self.assertEqual((self.fresh(mine).is_tapped, self.fresh(theirs).is_tapped), (False, True))


class EachPlayerTests(AssistentesBase):
    """"Each player ...": eu faco a minha parte, o outro humano recebe um pedido e faz a dele."""

    def apply(self, gp, item, **extra):
        return self.act(gp, 'reminder_apply', {'id': item['id'], 'key': self.new_key(), **extra})

    def test_temple_bell_eu_compro_e_o_outro_recebe_o_pedido(self):
        self.turn_on(self.b, **ALL_ON)
        bell = self.permanent(self.a, 'Temple Bell')
        mine, theirs = self.hand(self.a), self.hand(self.b)
        self.assertTrue(self.activate(self.a, bell, self.ability(self.a, bell))['success'])
        self.assertEqual((self.hand(self.a), self.hand(self.b)), (mine + 1, theirs))
        (asked,) = self.reminders(self.b)
        self.assertEqual((asked['name'], asked['ask'], asked['fx'][0]['text']), ('Temple Bell', self.a.player.nickname, 'comprar 1 carta'))
        self.assertTrue(self.apply(self.b, asked)['success'])
        self.assertEqual((self.hand(self.a), self.hand(self.b)), (mine + 1, theirs + 1))

    def test_sem_o_modulo_o_outro_faz_a_mao(self):
        self.turn_on(self.b)
        bell = self.permanent(self.a, 'Temple Bell')
        theirs = self.hand(self.b)
        result = self.activate(self.a, bell, self.ability(self.a, bell))
        self.assertIn('resolve à mão', ' '.join(result['activated']['told']))
        self.assertEqual((self.hand(self.b), self.reminders(self.b)), (theirs, []))

    def test_fleshbag_cada_um_escolhe_o_que_sacrifica(self):
        self.turn_on(self.b, **ALL_ON)
        sage = self.permanent(self.b, 'Reclamation Sage')
        rider = self.permanent(self.b, 'Hellrider')
        flesh = self.in_hand(self.a, 'Fleshbag Marauder')
        self.play(self.a, flesh)
        (item,) = self.reminders(self.a)
        self.assertTrue(self.apply(self.a, item)['success'])
        (own,) = self.reminders(self.a)
        (asked,) = self.reminders(self.b)
        cards = self.act(self.b, 'reminder_targets', {'id': asked['id']})['cards']['0']
        self.assertEqual(sorted(card['id'] for card in cards), sorted([str(sage.id), str(rider.id)]))
        self.assertTrue(self.apply(self.b, asked, targets={'0': str(sage.id)})['success'])
        self.assertEqual((self.fresh(sage).zone, self.fresh(rider).zone), ('graveyard', 'battlefield'))
        self.assertTrue(self.apply(self.a, own, targets={'0': str(flesh.id)})['success'])
        self.assertEqual(self.fresh(flesh).zone, 'graveyard')

    def test_bojuka_bog_no_meu_cemiterio_e_no_do_outro(self):
        self.turn_on(self.b, **ALL_ON)
        cards = [GameObject.objects.create(game=self.game, card=self.make('Hellrider'), owner=gp, controller=gp, zone='graveyard')
                 for gp in (self.a, self.b)]
        self.play(self.a, self.in_hand(self.a, 'Bojuka Bog'))
        (item,) = self.reminders(self.a)
        self.assertEqual(self.apply(self.a, item)['code'], 'target')
        self.assertTrue(self.apply(self.a, item, targets={'0': self.b.seat_position})['success'])
        self.assertEqual([self.fresh(card).zone for card in cards], ['graveyard', 'graveyard'])
        (asked,) = self.reminders(self.b)
        self.assertTrue(self.apply(self.b, asked)['success'])
        self.assertEqual([self.fresh(card).zone for card in cards], ['graveyard', 'exile'])


class ManaEffectTests(AssistentesBase):
    """Mana gerada por habilidade e gatilho: contada na mesa, ou da cor que o jogador aponta."""

    def pool(self, gp=None):
        saved = (Game.objects.get(id=self.game.id).table_state or {}).get('mana') or {}
        return {mana: amount for mana, amount in (saved.get(str((gp or self.a).seat_position)) or {}).items() if amount}

    def test_gaeas_cradle_conta_as_criaturas(self):
        cradle = self.permanent(self.a, "Gaea's Cradle")
        for _ in range(3):
            self.permanent(self.a, 'Reclamation Sage')
        self.permanent(self.b, 'Reclamation Sage')
        self.assertTrue(self.activate(self.a, cradle, self.ability(self.a, cradle))['success'])
        self.assertEqual((self.pool(), self.fresh(cradle).is_tapped), ({'G': 3}, True))
        self.assertTrue(self.act(self.a, 'undo')['success'])
        self.assertEqual((self.pool(), self.fresh(cradle).is_tapped), ({}, False))

    def test_sem_nada_para_contar_nao_gera_mana(self):
        cradle = self.permanent(self.a, "Gaea's Cradle")
        self.assertTrue(self.activate(self.a, cradle, self.ability(self.a, cradle))['success'])
        self.assertEqual(self.pool(), {})

    def test_cor_escolhida_a_mesa_nao_escolhe_sozinha(self):
        heart = self.permanent(self.a, 'Coldsteel Heart')
        preview = self.ability(self.a, heart)
        self.assertIsNone(preview['effects'][0]['pick'])
        refused = self.activate(self.a, heart, preview)
        self.assertEqual((refused['code'], self.fresh(heart).is_tapped), ('mana_pick', False))
        preview = self.ability(self.a, heart, mana_pick={'0': 3})
        self.assertTrue(self.activate(self.a, heart, preview)['success'])
        self.assertEqual(self.pool(), {'R': 1})

    def test_x_mana_de_uma_cor(self):
        weaver = self.permanent(self.a, 'Sanctum Weaver')
        self.permanent(self.a, 'Black Market')
        preview = self.ability(self.a, weaver, mana_pick={'0': 4})
        self.assertTrue(self.activate(self.a, weaver, preview)['success'])
        self.assertEqual(self.pool(), {'G': 2})

    def test_gatilho_de_qualquer_cor_pede_a_cor(self):
        self.permanent(self.a, 'Lotus Cobra')
        self.play(self.a, self.in_hand(self.a, 'Forest'))
        (item,) = self.reminders()
        refused = self.act(self.a, 'reminder_apply', {'id': item['id'], 'key': self.new_key()})
        self.assertEqual((refused['code'], self.pool()), ('mana_pick', {}))
        self.assertTrue(self.act(self.a, 'reminder_apply', {'id': item['id'], 'key': self.new_key(), 'pick': 1})['success'])
        self.assertEqual(self.pool(), {'U': 1})


class PaidSourceTests(AssistentesBase):
    """Fonte com custo de ativacao (Signet, terreno de filtro) paga habilidade: a mesa vira as duas."""

    def pay(self, source):
        witness = self.permanent(self.a, 'Evolution Witness')          # {1}{G}: Adapt 2
        extra = self.permanent(self.a, source)
        (land,) = self.lands(self.a, 'Mountain', 1)
        before = self.snapshot()
        preview = self.ability(self.a, witness)
        self.assertTrue(preview['payable'], preview)
        result = self.activate(self.a, witness, preview)
        self.assertTrue(result['success'], result)
        self.assertEqual((self.fresh(extra).is_tapped, self.fresh(land).is_tapped), (True, True))
        self.assertEqual(self.counters(witness), {'+1/+1': 2})
        pool = ((Game.objects.get(id=self.game.id).table_state or {}).get('mana') or {}).get(str(self.a.seat_position)) or {}
        self.assertEqual(sum(pool.values()), 0)                       # {1} entrou, {R}{G} pagou tudo
        self.assertTrue(self.act(self.a, 'undo')['success'])
        self.assertEqual(self.snapshot()[0], before[0])

    def test_gruul_signet(self):
        self.pay('Gruul Signet')

    def test_terreno_de_filtro(self):
        self.pay('Fire-Lit Thicket')

    def test_signet_sem_o_um_nao_paga(self):
        witness = self.permanent(self.a, 'Evolution Witness')
        self.permanent(self.a, 'Gruul Signet')
        self.assertFalse(self.ability(self.a, witness)['payable'])


class MoreTriggerTests(AssistentesBase):
    """Os gatilhos novos da rodada 4 nascendo de jogadas de verdade."""

    def names(self, gp=None):
        return sorted(item['name'] for item in self.reminders(gp))

    def apply_all(self):
        for item in self.reminders():
            result = self.act(self.a, 'reminder_apply', {'id': item['id'], 'key': self.new_key()})
            self.assertTrue(result['success'], result)

    def token(self, gp, **extra):
        made = self.act(gp, 'create_token', dict({'token_name': 'Soldier', 'token_type': 'Creature \u2014 Soldier'}, **extra))
        self.assertTrue(made['success'], made)
        return GameObject.objects.get(id=made['token_ids'][0])

    def test_ficha_criada_e_que_sai(self):
        self.permanent(self.a, 'Mirkwood Bats')
        self.permanent(self.a, "Nadier's Nightblade")
        self.token(self.b)
        self.assertEqual(self.names(), [])
        mine = self.token(self.a)
        self.assertEqual(self.names(), ['Mirkwood Bats'])
        self.assertEqual(self.reminders()[0]['title'], 'Você criou Soldier')
        self.apply_all()
        self.assertEqual(self.life(self.b), 39)
        self.play(self.a, mine, zone='exile')                      # exilar: saiu do campo, nao foi sacrificio
        self.assertEqual(self.names(), ["Nadier's Nightblade"])
        self.apply_all()
        self.assertEqual((self.life(), self.life(self.b)), (41, 38))

    def test_terreno_para_o_cemiterio_e_carta_que_sai_dele(self):
        self.permanent(self.a, 'Titania, Protector of Argoth')
        self.permanent(self.a, 'Teval, the Balanced Scale')
        (land,) = self.lands(self.a, 'Forest', 1)
        self.play(self.a, land, zone='graveyard')
        self.assertEqual(self.names(), ['Titania, Protector of Argoth'])
        self.play(self.a, land, zone='hand')
        self.assertEqual(self.names(), ['Teval, the Balanced Scale', 'Titania, Protector of Argoth'])

    def test_bowmasters_nao_conta_a_compra_da_etapa_de_compra(self):
        self.permanent(self.a, 'Orcish Bowmasters')
        self.pass_turn(self.a)
        self.assertTrue(self.act(self.b, 'draw_card')['success'])  # a carta do turno de B
        self.assertEqual(self.names(), [])
        self.assertTrue(self.act(self.b, 'draw_card')['success'])
        self.assertTrue(self.act(self.b, 'draw_card')['success'])
        self.assertEqual([(item['name'], item['n']) for item in self.reminders()], [('Orcish Bowmasters', 2)])

    def test_primeira_magica_do_turno_lembra_uma_vez(self):
        self.permanent(self.a, 'Esper Sentinel')
        self.play(self.b, self.in_hand(self.b, 'Soul Warden'))     # de criatura: nao conta
        self.assertEqual(self.names(), [])
        self.play(self.b, self.in_hand(self.b, 'Mind Stone'))
        self.play(self.b, self.in_hand(self.b, 'Skullclamp'))
        (sentinel,) = self.reminders()
        self.assertEqual((sentinel['name'], sentinel['n']), ('Esper Sentinel', 1))

    def test_oponente_joga_terreno_e_procura(self):
        self.permanent(self.a, 'Burgeoning')
        self.permanent(self.a, 'Archivist of Oghma')
        self.permanent(self.b, 'Forest')
        self.assertEqual(self.names(), [])
        self.play(self.b, self.in_hand(self.b, 'Island'))
        self.assertEqual(self.names(), ['Burgeoning'])
        self.act(self.b, 'view_library')
        self.act(self.b, 'view_library')                            # abriu de novo na mesma busca
        self.assertEqual([(item['name'], item['n']) for item in self.reminders()], [('Burgeoning', 1), ('Archivist of Oghma', 1)])
        self.act(self.a, 'view_library')
        self.assertEqual(len(self.reminders()), 2)

    def test_classe_so_dispara_no_nivel(self):
        wizard = self.permanent(self.a, 'Wizard Class')
        self.lands(self.a, 'Island', 8)
        self.assertTrue(self.act(self.a, 'draw_card')['success'])
        self.assertEqual(self.names(), [])
        result = self.activate(self.a, wizard, self.ability(self.a, wizard, 0))
        self.assertTrue(result['success'], result)
        self.assertEqual(self.counters(wizard), {'level': 2})
        (leveled,) = self.reminders()
        self.assertEqual((leveled['title'], leveled['fx'][0]['text']), ('Chegou ao nível 2', 'comprar 2 cartas'))
        cards = self.hand()
        self.apply_all()
        self.assertEqual(self.hand(), cards + 2)


class BoostedTokenTests(AssistentesBase):
    """Parallel Lives, Primal Vigor, Ojer Taq: a mesa cria a quantidade certa de fichas e avisa."""

    def enter(self, name='Regisaur Alpha'):
        """Regisaur Alpha entra e o gatilho dele cria um Dinosaur 3/3."""
        self.play(self.a, self.in_hand(self.a, name))
        item = next(row for row in self.reminders() if row['name'] == name)
        result = self.act(self.a, 'reminder_apply', {'id': item['id'], 'key': self.new_key()})
        self.assertTrue(result['success'], result)
        return self.tokens(), result.get('told') or []

    def tokens(self):
        return GameObject.objects.filter(game=self.game, controller=self.a, is_token=True, zone='battlefield').count()

    def test_parallel_lives_dobra_e_o_do_oponente_nao(self):
        self.permanent(self.b, 'Parallel Lives')
        self.assertEqual(self.enter(), (1, []))
        self.permanent(self.a, 'Parallel Lives')
        self.assertEqual(self.enter(), (3, ['Parallel Lives: 1 ficha virou 2']))
        self.assertTrue(self.act(self.a, 'undo')['success'])
        self.assertEqual(self.tokens(), 1)

    def test_primal_vigor_do_oponente_vale_e_multiplica_com_ojer_taq(self):
        self.permanent(self.b, 'Primal Vigor')
        self.permanent(self.a, 'Ojer Taq, Deepest Foundation')
        count, told = self.enter()
        self.assertEqual(count, 6)
        self.assertTrue(told[0].endswith('1 ficha virou 6'), told)

    def test_ficha_a_mais_so_avisa(self):
        self.permanent(self.a, 'Chatterfang, Squirrel General')
        self.permanent(self.a, 'Academy Manufactor')                # so de Clue, Food e Treasure: nem avisa
        self.assertEqual(self.enter(), (1, ['Chatterfang, Squirrel General muda as fichas criadas: faça essa parte à mão']))

    def test_habilidade_e_copia(self):
        krenko = self.permanent(self.a, 'Krenko, Mob Boss')
        self.permanent(self.a, 'Mondrak, Glory Dominus')
        result = self.activate(self.a, krenko, self.ability(self.a, krenko))
        self.assertTrue(result['success'], result)
        self.assertEqual(self.tokens(), 2)
        self.permanent(self.a, 'Molten Echoes')
        self.play(self.a, self.in_hand(self.a, 'Elvish Visionary'))
        item = next(row for row in self.reminders() if row['name'] == 'Molten Echoes')
        result = self.act(self.a, 'reminder_apply', {'id': item['id'], 'key': self.new_key()})
        self.assertTrue(result['success'], result)
        self.assertEqual(self.tokens(), 4)


class ManyTimesTests(AssistentesBase):
    """Disparos iguais aplicados num toque so, com um desfazer."""

    def apply(self, item, **extra):
        return self.act(self.a, 'reminder_apply', {'id': item['id'], 'key': self.new_key(), **extra})

    def soldiers(self, count):
        self.act(self.b, 'create_token', {'token_name': 'Soldier', 'token_type': 'Creature \u2014 Soldier', 'count': count})
        return next(item for item in self.reminders())

    def test_soul_warden_cinco_vezes_e_um_desfazer(self):
        self.permanent(self.a, 'Soul Warden')
        item = self.soldiers(5)
        self.assertEqual(item['n'], 5)
        self.assertEqual(self.apply(item, times=6)['code'], 'gone')          # a tela mostrava mais do que ha
        self.assertTrue(self.apply(item, times=5)['success'])
        self.assertEqual((self.life(), self.reminders()), (45, []))
        self.assertTrue(any('Soul Warden 5 vezes' in line for line in self.log()))
        self.assertTrue(self.act(self.a, 'undo')['success'])
        self.assertEqual((self.life(), self.reminders()[0]['n']), (40, 5))

    def test_tres_de_cinco(self):
        self.permanent(self.a, 'Soul Warden')
        self.assertTrue(self.apply(self.soldiers(5), times=3)['success'])
        self.assertEqual((self.life(), self.reminders()[0]['n']), (43, 2))

    def test_com_alvo_de_carta_e_um_de_cada_vez(self):
        self.permanent(self.a, 'Ivy Lane Denizen')
        for _ in range(2):
            self.play(self.a, self.in_hand(self.a, 'Elvish Visionary', colors='G'))      # verde
        item = next(row for row in self.reminders() if row['name'] == 'Ivy Lane Denizen')
        target = GameObject.objects.filter(game=self.game, card__name='Elvish Visionary', zone='battlefield').first()
        self.assertEqual(item['n'], 2)
        self.assertEqual(self.apply(item, times=2, targets={'0': str(target.id)})['code'], 'times')
        self.assertTrue(self.apply(item, targets={'0': str(target.id)})['success'])

    def test_vida_que_acaba_conta_todos(self):
        reaper = self.permanent(self.a, 'Midnight Reaper')
        GamePlayer.objects.filter(id=self.a.id).update(life=2)
        for _ in range(3):
            bear = self.permanent(self.a, 'Elvish Visionary')
            self.play(self.a, bear, zone='graveyard')
        item = next(row for row in self.reminders() if row['obj'] == str(reaper.id))
        self.assertEqual(item['n'], 3)
        self.assertEqual(self.apply(item, times=3)['code'], 'lethal')
        self.assertTrue(self.apply(item)['success'])
        self.assertEqual(self.life(), 1)


class UnpaidTests(AssistentesBase):
    def test_smothering_tithe_nao_pagou(self):
        self.permanent(self.a, 'Smothering Tithe')
        for _ in range(3):
            self.assertTrue(self.act(self.b, 'draw_card')['success'])
        (tithe,) = self.reminders()
        self.assertEqual((tithe['unpaid'], tithe['n']), (True, 3))
        self.act(self.a, 'reminder_done', {'id': tithe['id'], 'n': 3})                    # um deles foi pago
        result = self.act(self.a, 'reminder_apply', {'id': tithe['id'], 'key': self.new_key(), 'times': 2})
        self.assertTrue(result['success'], result)
        self.assertEqual(GameObject.objects.filter(game=self.game, controller=self.a, token_name='Treasure').count(), 2)
        self.assertEqual(self.reminders(), [])


class LooseEquipmentTests(AssistentesBase):
    """Equipamento solto nao pede o que nao tem em quem fazer; preso, um toque resolve."""

    def test_soulcleaver_so_lembra_equipada(self):
        blade = self.permanent(self.a, "Tarrian's Soulcleaver")
        bear = self.permanent(self.a, 'Elvish Visionary')
        self.play(self.a, self.permanent(self.a, 'Mind Stone'), zone='graveyard')
        self.assertEqual(self.reminders(), [])
        self.assertTrue(self.act(self.a, 'attach', {'object_id': str(blade.id), 'target_id': str(bear.id)})['success'])
        self.play(self.a, self.permanent(self.a, 'Mind Stone'), zone='graveyard')
        (item,) = self.reminders()
        self.assertTrue(self.act(self.a, 'reminder_apply', {'id': item['id'], 'key': self.new_key()})['success'])
        self.assertEqual(self.counters(bear), {'+1/+1': 1})

    def test_helm_of_the_host_copia_a_equipada(self):
        helm = self.permanent(self.a, 'Helm of the Host')
        bear = self.permanent(self.a, 'Elvish Visionary')
        self.pass_turn(self.a)
        self.pass_turn(self.b)
        item = next(row for row in self.reminders() if row['name'] == 'Helm of the Host')
        self.assertTrue(item['host'])                               # a tela so mostra com ela equipada
        refused = self.act(self.a, 'reminder_apply', {'id': item['id'], 'key': self.new_key()})
        self.assertEqual(refused['code'], 'host')
        self.assertTrue(self.act(self.a, 'attach', {'object_id': str(helm.id), 'target_id': str(bear.id)})['success'])
        result = self.act(self.a, 'reminder_apply', {'id': item['id'], 'key': self.new_key()})
        self.assertTrue(result['success'], result)
        self.assertEqual(GameObject.objects.filter(game=self.game, controller=self.a, is_token=True, token_name='Elvish Visionary').count(), 1)


class NothingToSacrificeTests(AssistentesBase):
    def test_grave_pact_nao_pede_a_quem_nao_tem_criatura(self):
        self.turn_on(self.b, triggers=True)
        self.permanent(self.a, 'Grave Pact')
        self.play(self.a, self.permanent(self.a, 'Elvish Visionary'), zone='graveyard')
        (pact,) = self.reminders()
        result = self.act(self.a, 'reminder_apply', {'id': pact['id'], 'key': self.new_key()})
        self.assertEqual(result['told'], [f'{self.b.player.nickname} não tem o que sacrificar'])
        self.assertEqual(self.reminders(self.b), [])


class BoostedCounterTests(AssistentesBase):
    """Hardened Scales, Doubling Season e parecidas: a mesa conta antes de por."""

    def apply(self, item, gp=None, **extra):
        return self.act(gp or self.a, 'reminder_apply', {'id': item['id'], 'key': self.new_key(), **extra})

    def grow(self, target, *others):
        for name in others:
            self.permanent(self.a, name)
        self.act(self.a, 'change_life', {'target_seat': self.a.seat_position, 'delta': 1})
        item = next(row for row in self.reminders() if row['name'] == "Ajani's Pridemate")
        result = self.apply(item)
        self.assertTrue(result['success'], result)
        return self.counters(target).get('+1/+1', 0), result['told']

    def test_hardened_scales_poe_dois_e_avisa(self):
        cat = self.permanent(self.a, "Ajani's Pridemate")
        self.permanent(self.b, 'Hardened Scales')        # a do outro nao conta para a minha
        self.assertEqual(self.grow(cat, 'Hardened Scales'), (2, ['Hardened Scales: 1 marcador virou 2']))

    def test_soma_antes_de_dobrar(self):
        cat = self.permanent(self.a, "Ajani's Pridemate")
        self.assertEqual(self.grow(cat, 'Hardened Scales', 'Doubling Season')[0], 4)

    def test_metade_de_um_oponente_sozinha_e_misturada(self):
        cat = self.permanent(self.a, "Ajani's Pridemate")
        self.permanent(self.b, 'Vorinclex, Monstrous Raider')
        self.assertEqual(self.grow(cat)[0], 0)
        count, told = self.grow(cat, 'Hardened Scales')
        self.assertEqual(count, 1)
        self.assertIn('confira', told[0])

    def test_steel_overseer_e_um_desfazer(self):
        boss = self.permanent(self.a, 'Steel Overseer')
        walker = self.permanent(self.a, 'Hangarback Walker')
        cat = self.permanent(self.a, "Ajani's Pridemate")
        self.assertTrue(self.activate(self.a, boss, self.ability(self.a, boss))['success'])
        self.assertEqual([self.counters(item).get('+1/+1', 0) for item in (boss, walker, cat)], [1, 1, 0])
        self.assertTrue(self.act(self.a, 'undo')['success'])
        self.assertEqual([self.counters(item).get('+1/+1', 0) for item in (boss, walker, cat)], [0, 0, 0])

    def test_marcador_posto_pelo_assistente_dispara_gatilho_de_marcador(self):
        witness = self.permanent(self.a, 'Evolution Witness')
        self.lands(self.a, 'Forest', 2)
        self.assertTrue(self.activate(self.a, witness, self.ability(self.a, witness))['success'])
        self.assertEqual(self.counters(witness)['+1/+1'], 2)
        self.assertEqual([item['name'] for item in self.reminders()], ['Evolution Witness'])

    def test_hangarback_morre_com_tres(self):
        walker = self.permanent(self.a, 'Hangarback Walker', counters={'+1/+1': 3})
        self.act(self.a, 'move_card', {'object_id': str(walker.id), 'zone': 'graveyard'})
        (item,) = self.reminders()
        self.assertTrue(self.apply(item)['success'])
        self.assertEqual(GameObject.objects.filter(game=self.game, token_name='Thopter', zone='battlefield').count(), 3)

    def test_proliferar_conta_os_efeitos_da_mesa(self):
        cat = self.permanent(self.a, "Ajani's Pridemate", counters={'+1/+1': 1})
        self.permanent(self.a, 'Doubling Season')
        self.assertTrue(self.act(self.a, 'proliferate', {'key': self.new_key(), 'objects': [str(cat.id)]})['success'])
        self.assertEqual(self.counters(cat)['+1/+1'], 3)


class UntilEndOfTurnTests(AssistentesBase):
    """Bonus e palavras-chave ate o fim do turno: etiqueta que vence sozinha."""

    def tags(self):
        return self.state(self.a).get('assist_eot') or {}

    def creature(self, gp, name, power='2', toughness='2'):
        return GameObject.objects.create(game=self.game, card=self.make(name, power=power, toughness=toughness),
                                         owner=gp, controller=gp, zone='battlefield')

    def test_bonus_no_alvo_soma_e_some_na_virada(self):
        hold = self.permanent(self.a, "Slayers' Stronghold")
        sage = self.creature(self.a, 'Reclamation Sage')
        self.lands(self.a, 'Mountain', 1)
        self.lands(self.a, 'Plains', 1)
        preview = self.ability(self.a, hold, targets={'0': str(sage.id)})
        self.assertEqual(preview['effects'][0]['text'], 'Reclamation Sage recebe +2/+0 e ganha vigilância e ímpeto até o fim do turno')
        self.assertTrue(self.activate(self.a, hold, preview)['success'])
        self.assertEqual(self.tags(), {str(sage.id): {'p': 2, 'kw': ['vigilance', 'haste']}})
        self.assertTrue(self.act(self.a, 'undo')['success'])
        self.assertEqual(self.tags(), {})
        self.assertTrue(self.activate(self.a, hold, self.ability(self.a, hold, targets={'0': str(sage.id)}))['success'])
        self.pass_turn(self.a)
        self.assertEqual(self.tags(), {})

    def test_todas_as_de_um_tipo_sem_escolher(self):
        war = self.creature(self.a, 'Elvish Warmaster')
        sage = self.creature(self.a, 'Reclamation Sage')
        human = self.creature(self.a, 'Eternal Witness')
        elf = self.creature(self.b, 'Royal Assassin')
        self.lands(self.a, 'Forest', 7)
        preview = self.ability(self.a, war)
        self.assertNotIn('cards', preview['effects'][0])
        self.assertTrue(self.activate(self.a, war, preview)['success'])
        self.assertEqual(set(self.tags()), {str(war.id), str(sage.id)})
        self.assertNotIn(str(human.id), self.tags())
        self.assertNotIn(str(elf.id), self.tags())

    def test_menos_dois_nas_dos_oponentes_avisa_quem_ficou_sem_resistencia(self):
        mine = self.creature(self.a, 'Reclamation Sage')
        small, big = self.creature(self.b, 'Royal Assassin', '1', '1'), self.creature(self.b, 'Darksteel Colossus', '11', '11')
        self.play(self.a, self.in_hand(self.a, 'Massacre Wurm'))
        (wurm,) = self.reminders(self.a)
        result = self.act(self.a, 'reminder_apply', {'id': wurm['id'], 'key': self.new_key()})
        self.assertEqual(result['told'], ['Royal Assassin ficou sem resistência'])
        self.assertEqual(set(self.tags()), {str(small.id), str(big.id)})
        self.assertNotIn(str(mine.id), self.tags())


class BotReminderTests(BotTableBase):
    """ASSISTENTES na partida contra a maquina: as jogadas do bot disparam os lembretes do humano,
    eles chegam vivos a vez do humano, e o bot nunca recebe lembrete nem previa."""
    levels = ('medio',)

    def setUp(self):
        super().setUp()
        board.forget_flags()
        PlayerProfile.objects.filter(id=self.human.id).update(assist={'triggers': True, 'counters': True})
        self.clear(self.me)
        self.clear(self.bot)

    def mine(self, gp, name, zone='battlefield'):
        type_line, text, _ = CARDS[name]
        made = make_card(name, type_line, '', text, '1' if 'Creature' in type_line else None,
                         '1' if 'Creature' in type_line else None)
        return GameObject.objects.create(game=self.game, card=made, owner=gp, controller=gp, zone=zone)

    def reminders(self, gp=None):
        gp = gp or self.me
        return consumers.state_for_seat(self.public(gp), gp.seat_position).get('assist_rem', [])

    def saved(self):
        return Game.objects.get(id=self.game.id).table_state.get('assist_rem') or {}

    def bot_until(self, done, limit=40):
        """Passos do bot ate `done()` valer (ou ele parar)."""
        for _ in range(limit):
            if done():
                return True
            if bot_turn.step(self.game.id) != 'acted':
                break
        return done()

    def test_criatura_do_bot_dispara_o_soul_warden_do_humano(self):
        self.mine(self.me, 'Soul Warden')
        bears = self.put(self.bot, 'Grizzly Bears', 'hand')
        self.lands(self.bot, 2)
        self.turn_of(self.bot)
        self.assertTrue(self.bot_until(lambda: self.zone(bears) == 'battlefield'))
        self.assertEqual(self.fresh_game().active_player_seat, 1)          # ainda na vez do bot
        found = [item for item in self.reminders() if item['name'] == 'Soul Warden']
        self.assertEqual(len(found), 1, self.reminders())
        self.assertEqual(found[0]['title'], 'Entrou: Grizzly Bears')
        self.assertEqual([effect['kind'] for effect in found[0]['fx']], ['gain'])

    def test_magica_do_bot_dispara_o_rhystic_study_do_humano(self):
        self.mine(self.me, 'Rhystic Study')
        spell = self.put(self.bot, 'Harmonize', 'hand')
        self.lands(self.bot, 4)
        self.turn_of(self.bot)
        hand = GameObject.objects.filter(game=self.game, owner=self.me, zone='hand').count()
        self.assertTrue(self.bot_until(lambda: self.zone(spell) == 'graveyard'))
        self.assertEqual(self.fresh_game().active_player_seat, 1)
        # PEDIDOS: o bot responde o imposto sozinho. Sem mana sobrando, o humano ja compra e nao fica lembrete repetido
        self.assertEqual(GameObject.objects.filter(game=self.game, owner=self.me, zone='hand').count(), hand + 1)
        self.assertEqual([item for item in self.reminders() if item['name'] == 'Rhystic Study'], [])

    def test_comeco_do_turno_do_humano_depois_da_vez_do_bot(self):
        self.mine(self.me, 'Phyrexian Arena')
        self.turn_of(self.bot)
        self.run_bot()
        game = self.fresh_game()
        self.assertEqual((game.active_player_seat, game.turn_number), (0, 4))
        arena = [item for item in self.reminders() if item['name'] == 'Phyrexian Arena']
        self.assertEqual(len(arena), 1, self.reminders())
        self.assertEqual(arena[0]['phase'], 'upkeep')
        self.assertEqual([effect['kind'] for effect in arena[0]['fx']], ['draw', 'lose'])

    def test_lembrete_da_vez_do_bot_chega_vivo_ao_turno_do_humano(self):
        # A vez do bot dura segundos: o que disparou nela nao pode vencer quando ele passa o turno
        self.mine(self.me, 'Soul Warden')
        bears = self.put(self.bot, 'Grizzly Bears', 'hand')
        self.lands(self.bot, 2)
        self.turn_of(self.bot)
        self.run_bot()
        game = self.fresh_game()
        self.assertEqual((game.active_player_seat, game.turn_number), (0, 4))
        self.assertEqual(self.zone(bears), 'battlefield')
        found = [item for item in self.reminders() if item['name'] == 'Soul Warden']
        self.assertEqual(len(found), 1, self.reminders())
        self.assertEqual((found[0]['title'], found[0]['late'], found[0]['turn']),
                         ('Entrou: Grizzly Bears', self.bot.player.nickname, 4))
        # aplicar continua valendo no turno do humano
        result = self.act(self.me, 'reminder_apply', {'id': found[0]['id'], 'key': 'k%020d' % 1})
        self.assertTrue(result['success'], result)
        self.assertEqual(self.life(self.me), 41)
        self.assertEqual([item for item in self.reminders() if item['name'] == 'Soul Warden'], [])

    def test_lembrete_trazido_vence_quando_o_humano_passa_o_turno(self):
        self.mine(self.me, 'Soul Warden')
        self.put(self.bot, 'Grizzly Bears', 'hand')
        self.lands(self.bot, 2)
        self.turn_of(self.bot)
        self.run_bot()
        self.assertTrue(any(item.get('late') for item in self.reminders()))
        seats_state = consumers.state_for_seat(self.public(self.me), 0)
        self.assertNotIn('1', {key for key, items in self.saved().items() if items})       # o bot nao guarda lembrete
        self.assertTrue(seats_state['assist_rem'])
        self.assertTrue(self.act(self.me, 'next_turn', {})['success'])
        self.assertEqual(self.saved().get('0', []), [])
        # e o que nasce no turno do humano nao e trazido para a vez do bot nem volta depois
        self.run_bot()
        self.assertFalse(any(item['name'] == 'Soul Warden' and item.get('late') == self.human.nickname
                             for item in self.reminders()))

    def test_forcar_o_bot_a_passar_tambem_abre_o_turno_do_humano(self):
        self.mine(self.me, 'Phyrexian Arena')
        self.turn_of(self.bot)
        result = self.act(self.me, 'bot_control', {'op': 'pass'})
        self.assertTrue(result['success'], result)
        self.assertEqual(self.fresh_game().active_player_seat, 0)
        self.assertEqual([item['name'] for item in self.reminders()], ['Phyrexian Arena'])

    def test_bot_nunca_recebe_lembrete_nem_previa(self):
        # mesmo que o perfil do bot diga que os modulos estao ligados
        PlayerProfile.objects.filter(id=self.bot.player_id).update(assist=dict(ALL_ON))
        board.forget_flags()
        warden = self.mine(self.bot, 'Soul Warden')
        self.mine(self.bot, 'Phyrexian Arena')
        tome = self.mine(self.bot, 'Jayemdae Tome')
        self.turn_of(self.me)
        bears = self.put(self.me, 'Grizzly Bears', 'hand')
        self.assertTrue(self.act(self.me, 'move_card', {'object_id': str(bears.id), 'zone': 'battlefield'})['success'])
        self.assertTrue(self.act(self.me, 'next_turn', {})['success'])       # comeco do turno do bot
        self.assertEqual(self.saved().get('1', []), [])
        state = self.public(self.bot)
        self.assertNotIn('1', state.get('assist_rem', {}))
        self.assertEqual(state.get('assist_hints', {}).get(str(tome.id)), None)
        self.assertEqual(state.get('assist_hints', {}).get(str(warden.id)), None)
        for action, data in (('ability_list', {'object_id': str(tome.id)}),
                             ('ability_preview', {'object_id': str(tome.id), 'index': 0}),
                             ('counter_list', {'object_id': str(tome.id)}),
                             ('proliferate', {'key': 'k%020d' % 2, 'objects': [], 'players': [1]})):
            result = self.act(self.bot, action, data)
            self.assertEqual((result['success'], result.get('code')), (False, 'off'), (action, result))
        # e o bot segue jogando normalmente com essas cartas no campo
        self.assertEqual(self.run_bot()[-1], 'idle')
        self.assertEqual(self.fresh_game().active_player_seat, 0)

    def test_ataque_do_humano_ao_bot_dispara_ataque_e_vida_ganha(self):
        self.mine(self.me, 'Hellrider')
        self.mine(self.me, "Ajani's Pridemate")
        vampire = GameObject.objects.create(
            game=self.game, owner=self.me, controller=self.me, zone='battlefield',
            card=make_card('Vampiro de teste', 'Creature \u2014 Vampire', '{1}{G}', 'Lifelink', '2', '2'))
        self.turn_of(self.me)
        result = self.act(self.me, 'bot_attack', {'target_seat': 1, 'attackers': [str(vampire.id)]})
        self.assertTrue(result['success'], result)
        self.assertEqual((self.life(self.bot), self.life(self.me)), (38, 42))
        titles = {item['name']: item['title'] for item in self.reminders()}
        self.assertEqual(titles.get('Hellrider'), 'Atacou: Vampiro de teste', self.reminders())
        self.assertEqual(titles.get("Ajani's Pridemate"), 'Você ganhou vida', self.reminders())

    def test_dano_de_combate_no_bot_e_certo_so_para_quem_conectou(self):
        thief = self.mine(self.me, 'Scroll Thief')
        self.mine(self.me, 'Toski, Bearer of Secrets')
        self.turn_of(self.me)
        result = self.act(self.me, 'bot_attack', {'target_seat': 1, 'attackers': [str(thief.id)]})
        self.assertTrue(result['success'], result)
        self.assertEqual(self.life(self.bot), 39)                  # sem bloqueador: o 1/1 conectou
        found = {item['name']: item for item in self.reminders()}
        self.assertEqual((found['Scroll Thief']['hit'], found['Scroll Thief']['ev']), (1, 1), self.reminders())
        self.assertIn('causou dano de combate', found['Scroll Thief']['title'])
        self.assertEqual(found['Toski, Bearer of Secrets']['hit'], 1)

    def test_atacante_bloqueado_pelo_bot_nao_conectou(self):
        thief = self.mine(self.me, 'Scroll Thief')
        self.put(self.bot, 'Hill Giant', 'battlefield')
        self.turn_of(self.me)
        result = self.act(self.me, 'bot_attack', {'target_seat': 1, 'attackers': [str(thief.id)]})
        self.assertTrue(result['success'], result)
        hit = [item for item in self.reminders() if item['name'] == 'Scroll Thief']
        # o lembrete so existe se o dano passou (o bot escolhe se bloqueia)
        self.assertEqual(bool(hit), self.life(self.bot) < 40, (self.life(self.bot), self.reminders()))

    def test_mortes_do_combate_com_o_bot_disparam_o_blood_artist(self):
        giant = self.put(self.bot, 'Hill Giant', 'battlefield')
        self.turn_of(self.bot)
        self.assertEqual(self.run_bot()[-1], 'wait')
        self.mine(self.me, 'Blood Artist')
        mine = self.put(self.me, 'Hill Giant', 'battlefield')
        combat = self.state()['combat']
        result = self.act(self.me, 'bot_block', {'combat_id': combat['id'], 'blocks': {str(giant.id): [str(mine.id)]}})
        self.assertTrue(result['success'], result)
        self.assertEqual(self.zone(giant), 'graveyard')                # a do bot, o bot moveu
        artist = [item for item in self.reminders() if item['name'] == 'Blood Artist']
        self.assertEqual([(item['title'], item['n']) for item in artist], [('Morreu: Hill Giant', 1)], self.reminders())
        # a do humano so morre quando ele a move (a mesa e manual): ai o gatilho dispara de novo
        self.assertTrue(self.act(self.me, 'bot_bury', {'object_ids': [str(mine.id)]})['success'])
        artist = [item for item in self.reminders() if item['name'] == 'Blood Artist']
        self.assertEqual([(item['title'], item['n']) for item in artist], [('Morreu: Hill Giant', 2)], self.reminders())

    def test_each_player_o_bot_faz_a_parte_dele_na_hora(self):
        PlayerProfile.objects.filter(id=self.human.id).update(assist=ALL_ON)
        board.forget_flags()
        pact = self.mine(self.me, 'Fleshbag Marauder', 'hand')
        small = self.put(self.bot, 'Grizzly Bears', 'battlefield')
        big = self.put(self.bot, 'Hill Giant', 'battlefield')
        self.assertTrue(self.act(self.me, 'move_card', {'object_id': str(pact.id), 'zone': 'battlefield'})['success'])
        (item,) = self.reminders()
        result = self.act(self.me, 'reminder_apply', {'id': item['id'], 'key': 'k%020d' % 7})
        self.assertTrue(result['success'], result)
        self.assertEqual((self.zone(small), self.zone(big)), ('graveyard', 'battlefield'))     # a que vale menos
        self.assertEqual(self.saved().get('1', []), [])
        # comprar e descartar: a mao do bot muda na mesma confirmacao, e um desfazer devolve tudo
        bell = self.mine(self.me, 'Temple Bell')
        hand = GameObject.objects.filter(game=self.game, owner=self.bot, zone='hand')
        before = hand.count()
        preview = self.act(self.me, 'ability_preview', {'object_id': str(bell.id), 'index': 0})['preview']
        done = self.act(self.me, 'ability_confirm', {
            'object_id': str(bell.id), 'index': 0, 'rev': preview['rev'], 'sig': preview['sig'], 'key': 'k%020d' % 8, **preview['request']})
        self.assertTrue(done['success'], done)
        self.assertEqual(hand.count(), before + 1)
        self.assertTrue(self.act(self.me, 'undo', {})['success'])
        self.assertEqual(hand.count(), before)
        rat = self.mine(self.me, 'Burglar Rat', 'hand')
        self.put(self.bot, 'Hill Giant', 'hand')
        self.assertTrue(self.act(self.me, 'move_card', {'object_id': str(rat.id), 'zone': 'battlefield'})['success'])
        item = [entry for entry in self.reminders() if entry['name'] == 'Burglar Rat'][0]
        self.assertTrue(self.act(self.me, 'reminder_apply', {'id': item['id'], 'key': 'k%020d' % 9})['success'])
        self.assertEqual(hand.count(), before)
