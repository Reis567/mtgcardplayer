"""MESA: fase, turnos, exilio com prazo, devolucoes, topo da biblioteca, emblemas, masmorra, anel, fichas, taxa e votacao."""
import json

from engine.bot.tests import BotTableBase, make_card
from game.models import Game, GameAction, GameObject, GamePlayer
from game.replay import build_frame

from . import consumers, masmorras as M
from .tests_autopay import card
from .tests_bonus import BonusBase


class MesaBase(BonusBase):
    players = 3

    def setUp(self):
        super().setUp()
        self.c = self.seats[2]

    def do(self, gp, action, **data):
        result = self.act(gp, action, data)
        self.assertTrue(result['success'], result)
        return result

    def no(self, gp, action, **data):
        result = self.act(gp, action, data)
        self.assertFalse(result['success'], result)
        return result

    def seen(self, gp=None):
        """O estado como chega na tela daquele assento."""
        return consumers.state_for_seat(self.state(), gp.seat_position if gp else None)

    def mesa(self):
        return self.state()['mesa']

    def at(self, obj):
        found = GameObject.objects.filter(id=obj.id).first()
        return found.zone if found else None

    def fresh(self, obj=None):
        return GameObject.objects.get(id=obj.id) if obj is not None else super().fresh()

    def turn(self):
        game = Game.objects.get(id=self.game.id)
        return game.active_player_seat, game.turn_number

    def pass_turn(self, times=1):
        for _ in range(times):
            seat = self.turn()[0]
            self.do(self.seats[seat], 'next_turn')
        return self.turn()[0]

    def library(self, gp, *rows):
        """Troca a biblioteca por estas: (nome, tipo, valor de mana)."""
        GameObject.objects.filter(game=self.game, owner=gp, zone='library').delete()
        made = []
        for place, (name, kind, cmc) in enumerate(rows):
            made.append(GameObject.objects.create(game=self.game, card=card(name, kind, cmc=cmc), owner=gp, controller=gp,
                                                  zone='library', zone_position=place))
        return made

    def order(self, gp):
        return list(GameObject.objects.filter(game=self.game, owner=gp, zone='library').order_by('zone_position').values_list('card__name', flat=True))


class PhaseTests(MesaBase):
    def setUp(self):
        super().setUp()
        self.bear = self.put(self.a, 'Urso', 'Creature — Bear', power='2', toughness='2')
        self.sword = self.put(self.a, 'Espada', 'Artifact — Equipment', 'Equipped creature gets +2/+2.\nEquip {2}')
        self.do(self.a, 'attach', object_id=str(self.sword.id), target_id=str(self.bear.id))
        self.do(self.a, 'add_counter', object_id=str(self.bear.id), counter_type='+1/+1')
        self.do(self.a, 'card_note', object_id=str(self.bear.id), text='minha nota')

    def test_sai_com_o_anexo_e_volta_igual_antes_de_desvirar(self):
        self.do(self.a, 'tap_card', object_id=str(self.bear.id))
        before = self.state()['pt'][str(self.bear.id)]
        self.do(self.a, 'fase_sair', object_id=str(self.bear.id))
        now = self.state()
        self.assertEqual((self.at(self.bear), self.at(self.sword)), ('phased', 'phased'))
        self.assertNotIn(str(self.bear.id), now['pt'])
        self.assertEqual(now['zones_data'][0]['battlefield'], [])
        shown = {row['name']: row for row in now['mesa']['fase']['0']}
        self.assertEqual(shown['Urso']['counters'], {'+1/+1': 1})
        self.assertEqual(shown['Espada']['com'], str(self.bear.id))
        self.state()
        self.assertNotEqual(self.pass_turn(2), 0)
        self.assertEqual(self.at(self.bear), 'phased')
        self.assertEqual(self.pass_turn(), 0)
        after = self.state()
        self.assertEqual((self.at(self.bear), self.at(self.sword)), ('battlefield', 'battlefield'))
        self.assertFalse(self.fresh(self.bear).is_tapped)
        self.assertEqual(after['attachments'], {str(self.sword.id): str(self.bear.id)})
        self.assertEqual(after['notes'], {str(self.bear.id): 'minha nota'})
        self.assertEqual(after['pt'][str(self.bear.id)], before)
        self.assertNotIn('fase', after['mesa'])

    def test_fica_fora_ate_mandar_voltar_e_o_anexo_chama_a_carta(self):
        self.do(self.a, 'fase_sair', object_ids=[str(self.bear.id)], fica=True)
        self.pass_turn(3)
        self.assertEqual(self.at(self.bear), 'phased')
        self.no(self.b, 'fase_voltar', object_id=str(self.bear.id))
        self.do(self.a, 'fase_voltar', object_id=str(self.sword.id))
        self.assertEqual((self.at(self.bear), self.at(self.sword)), ('battlefield', 'battlefield'))

    def test_so_o_dono_desfaz_e_a_outra_mesa_nao_mexe(self):
        self.no(self.b, 'fase_sair', object_id=str(self.bear.id))
        self.do(self.a, 'fase_sair', object_id=str(self.bear.id))
        self.do(self.a, 'undo')
        self.assertEqual(self.at(self.bear), 'battlefield')
        self.assertNotIn('fase', self.mesa())

    def test_virada_para_baixo_so_o_dono_sabe_qual_e(self):
        self.do(self.a, 'face_down', object_id=str(self.bear.id))
        self.do(self.a, 'fase_sair', object_id=str(self.bear.id))
        self.assertNotIn('Urso', json.dumps(self.seen(self.b)['mesa']) + json.dumps(self.seen(self.b)['mesa_meu']))
        self.assertEqual(self.seen(self.a)['mesa_meu']['faces'][str(self.bear.id)]['name'], 'Urso')
        self.assertEqual(self.seen(None)['mesa_meu'], {})
        last = GameAction.objects.filter(game=self.game).order_by('-timestamp').first()
        self.assertNotIn('Urso', last.display_text)

    def test_o_replay_mostra_a_carta_fora_de_fase(self):
        self.do(self.a, 'fase_sair', object_id=str(self.bear.id))
        frame = build_frame(Game.objects.get(id=self.game.id))
        self.assertEqual(len(frame['players'][0]['bf']), 2)
        self.assertIn('Fora de fase', frame['notes'].values())


class TurnTests(MesaBase):
    def test_turno_extra_e_a_ordem_continua_de_onde_estava(self):
        self.do(self.a, 'turno_extra', seat=2)      # C ganha um turno na vez de A
        self.assertEqual(self.mesa()['extra'], [2])
        self.assertEqual([self.pass_turn() for _ in range(4)], [2, 1, 2, 0])

    def test_o_ultimo_concedido_vem_primeiro_e_da_para_tirar(self):
        for seat in (0, 1, 1):
            self.do(self.a, 'turno_extra', seat=seat)
        self.do(self.a, 'turno_extra', seat=1, delta=-1)
        self.assertEqual(self.mesa()['extra'], [1, 0])
        self.assertEqual([self.pass_turn() for _ in range(3)], [1, 0, 1])
        self.no(self.a, 'turno_extra', seat=1, delta=-1)

    def test_pular_o_turno(self):
        self.do(self.a, 'turno_pular', seat=1, what='turn')
        self.assertEqual(self.pass_turn(), 2)
        self.assertEqual([self.pass_turn() for _ in range(2)], [0, 1])
        self.assertEqual(self.mesa()['pular'], {})

    def test_pular_etapas(self):
        land = self.permanent(self.b, 'Island', tapped=True)
        consumers.update_table(self.game.id, lambda table: table.update(prefs={'1': {'auto_draw': True}}))
        for what in ('untap', 'combat', 'draw'):
            self.do(self.a, 'turno_pular', seat=1, what=what)
        self.pass_turn()
        self.assertTrue(self.fresh(land).is_tapped)
        self.assertEqual(self.state()['zones_data'][1]['hand'], [])
        self.assertEqual(set(self.mesa()['agora']['pula']), {'untap', 'combat', 'draw'})
        phases = []
        for _ in range(5):
            self.do(self.b, 'next_phase')
            phases.append(Game.objects.get(id=self.game.id).current_phase)
        self.assertEqual(phases, ['upkeep', 'main1', 'main2', 'end', 'cleanup'])
        self.pass_turn(3)
        self.assertNotIn('agora', self.mesa())
        self.assertFalse(self.fresh(land).is_tapped)
        self.assertEqual(len(self.state()['zones_data'][1]['hand']), 1)

    def test_quem_saiu_da_partida_nao_ganha_turno(self):
        self.do(self.a, 'turno_extra', seat=2)
        self.do(self.c, 'concede')
        self.assertEqual(self.pass_turn(), 1)
        self.no(self.a, 'turno_extra', seat=2)


class ExileTests(MesaBase):
    def test_pode_jogar_ate_o_fim_do_turno(self):
        spell = self.in_hand(self.b, 'Raio', '{R}', 'Instant')
        self.do(self.b, 'exilio_marcar', object_id=str(spell.id), tipo='jogar', ate='turno', seat=0)
        mark = self.mesa()['marcas'][str(spell.id)]
        self.assertEqual((mark['seat'], mark['ate'], mark['dono'], mark['espera']), (0, 'turno', 1, ''))
        self.no(self.b, 'exilio_jogar', object_id=str(spell.id))
        self.do(self.a, 'exilio_jogar', object_id=str(spell.id))
        now = self.fresh(spell)
        self.assertEqual((now.zone, now.controller_id, now.owner_id), ('battlefield', self.a.id, self.b.id))
        self.assertIn(str(spell.id), self.state()['resolving'])
        self.do(self.a, 'resolve_spell', object_id=str(spell.id))
        self.assertEqual((self.fresh(spell).zone, self.fresh(spell).controller_id), ('graveyard', self.b.id))

    def test_o_prazo_acaba_e_a_carta_fica_no_exilio(self):
        first = self.in_hand(self.a, 'Um', '{1}')
        second = self.in_hand(self.a, 'Dois', '{1}')
        self.do(self.a, 'exilio_marcar', object_id=str(first.id), tipo='jogar', ate='turno')
        self.do(self.a, 'exilio_marcar', object_id=str(second.id), tipo='jogar', ate='proximo')
        self.pass_turn()
        self.assertEqual(set(self.mesa()['marcas']), {str(second.id)})
        self.pass_turn(2)
        self.assertEqual(set(self.mesa()['marcas']), {str(second.id)})      # o proximo turno de A
        self.pass_turn()
        self.assertNotIn('marcas', self.mesa())
        self.assertEqual((self.at(first), self.at(second)), ('exile', 'exile'))
        self.no(self.a, 'exilio_jogar', object_id=str(second.id))

    def test_suspender_desce_na_manutencao_e_avisa_so_o_dono(self):
        spell = self.in_hand(self.a, 'Relampago lento', '{R}')
        self.no(self.a, 'exilio_marcar', object_id=str(spell.id), tipo='suspensa')
        self.do(self.a, 'exilio_marcar', object_id=str(spell.id), tipo='suspensa', tempo=2)
        self.assertEqual(self.no(self.a, 'exilio_jogar', object_id=str(spell.id))['code'], 'cedo')
        self.pass_turn(3)
        self.assertEqual(self.mesa()['marcas'][str(spell.id)]['tempo'], 1)
        self.pass_turn(3)
        self.assertEqual(self.seen(self.a)['mesa_meu']['avisos'][0]['card'], str(spell.id))
        self.assertEqual(self.seen(self.b)['mesa_meu'], {})
        self.do(self.a, 'exilio_jogar', object_id=str(spell.id))
        self.assertEqual(self.seen(self.a)['mesa_meu'], {})
        self.assertNotIn('time', self.fresh(spell).counters)

    def test_guardada_para_baixo_so_o_dono_ve(self):
        spell = self.in_hand(self.a, 'Segredo Meu', '{U}')
        self.do(self.a, 'exilio_marcar', object_id=str(spell.id), tipo='guardada')
        self.assertEqual(self.seen(self.a)['mesa_meu']['faces'][str(spell.id)]['name'], 'Segredo Meu')
        for other in (self.b, None):
            self.assertNotIn('Segredo Meu', json.dumps(self.seen(other), default=str))
        self.assertFalse(any('Segredo' in text for text in GameAction.objects.filter(game=self.game).values_list('display_text', flat=True)))
        self.assertNotIn('Segredo', json.dumps(list(GameAction.objects.filter(game=self.game).values_list('data', flat=True))))
        self.no(self.a, 'exilio_jogar', object_id=str(spell.id))
        self.no(self.a, 'exilio_desmarcar', object_id=str(spell.id))
        self.pass_turn()
        self.do(self.a, 'exilio_jogar', object_id=str(spell.id))
        self.assertFalse(self.fresh(spell).is_face_down)

    def test_tramada_espera_outro_turno_e_mostrar(self):
        spell = self.in_hand(self.a, 'Plano', '{U}')
        self.do(self.a, 'exilio_marcar', object_id=str(spell.id), tipo='tramada')
        self.assertTrue(self.mesa()['marcas'][str(spell.id)]['gratis'])
        self.assertEqual(self.mesa()['marcas'][str(spell.id)]['espera'], 'Só a partir de outro turno.')
        self.do(self.a, 'exilio_jogar', object_id=str(spell.id), mesmo_assim=True)
        self.do(self.a, 'undo')
        self.assertEqual(self.at(spell), 'exile')
        self.do(self.a, 'exilio_desmarcar', object_id=str(spell.id))
        self.assertNotIn('marcas', self.mesa())

    def test_a_carta_do_outro_ninguem_marca(self):
        spell = self.in_hand(self.b, 'Raio', '{R}', 'Instant')
        self.no(self.a, 'exilio_marcar', object_id=str(spell.id), tipo='jogar', ate='turno')
        token = GameObject.objects.create(game=self.game, is_token=True, token_name='Goblin', token_type='Creature — Goblin', owner=self.a,
                                          controller=self.a, zone='battlefield')
        self.no(self.a, 'exilio_marcar', object_id=str(token.id), tipo='jogar', ate='turno')
        self.no(self.a, 'volta_campo', object_id=str(token.id), quando='ja')
        self.assertEqual(self.at(token), 'battlefield')


class ReturnTests(MesaBase):
    def setUp(self):
        super().setUp()
        self.bear = self.put(self.a, 'Urso', 'Creature — Bear', power='2', toughness='2')
        self.ring = self.put(self.a, 'Anel de Oblivion', 'Enchantment', 'When ~ enters, exile another target nonland permanent.')

    def test_exilar_e_voltar_ja_volta_limpa(self):
        self.do(self.a, 'add_counter', object_id=str(self.bear.id), counter_type='+1/+1')
        self.do(self.a, 'volta_campo', object_id=str(self.bear.id), quando='ja')
        self.assertEqual((self.at(self.bear), self.fresh(self.bear).counters), ('battlefield', {}))
        self.do(self.a, 'undo')
        self.assertEqual((self.at(self.bear), self.fresh(self.bear).counters), ('battlefield', {'+1/+1': 1}))

    def test_ate_a_proxima_etapa_final(self):
        self.do(self.a, 'volta_campo', object_id=str(self.bear.id), quando='fim')
        self.assertEqual(self.mesa()['voltas'][str(self.bear.id)], {'quando': 'fim'})
        self.do(self.a, 'go_to_phase', phase='end')
        self.assertEqual(self.at(self.bear), 'battlefield')
        # ja na etapa final: so na do outro turno
        self.do(self.a, 'volta_campo', object_id=str(self.bear.id), quando='fim')
        self.do(self.a, 'next_phase')
        self.pass_turn()
        self.assertEqual(self.at(self.bear), 'exile')
        self.pass_turn()      # quem passa sem abrir a etapa final tambem devolve
        self.assertEqual(self.at(self.bear), 'battlefield')

    def test_ate_a_outra_carta_sair_do_campo(self):
        self.do(self.a, 'volta_campo', object_id=str(self.bear.id), quando='fonte', source_id=str(self.ring.id))
        self.assertEqual(self.mesa()['voltas'][str(self.bear.id)]['nome'], 'Anel de Oblivion')
        self.do(self.a, 'fase_sair', object_id=str(self.ring.id))
        self.assertEqual(self.at(self.bear), 'exile')      # sair de fase nao e sair do campo
        self.do(self.a, 'fase_voltar', object_id=str(self.ring.id))
        self.do(self.a, 'move_card', object_id=str(self.ring.id), zone='graveyard')
        self.assertEqual(self.at(self.bear), 'battlefield')
        self.do(self.a, 'undo')
        self.assertEqual((self.at(self.bear), self.at(self.ring)), ('exile', 'battlefield'))
        self.do(self.a, 'volta_cancelar', object_id=str(self.bear.id))
        self.do(self.a, 'move_card', object_id=str(self.ring.id), zone='graveyard')
        self.assertEqual(self.at(self.bear), 'exile')

    def test_emprestar_ate_o_fim_do_turno(self):
        self.do(self.a, 'volta_dono', object_id=str(self.bear.id), seat=1, quando='fim')
        self.assertEqual(self.fresh(self.bear).controller_id, self.b.id)
        self.assertEqual(self.mesa()['voltas'][str(self.bear.id)]['dono'], 0)
        self.pass_turn()
        self.assertEqual(self.fresh(self.bear).controller_id, self.a.id)

    def test_pedido_aceito_marca_a_volta_sozinho(self):
        jail = self.put(self.b, 'Banisher', 'Creature — Human', 'When ~ enters, exile target nonland permanent an opponent controls until Banisher leaves the battlefield.')
        steal = self.put(self.b, 'Ato', 'Sorcery', 'Gain control of target creature until end of turn. Untap that creature. It gains haste until end of turn.')
        ask = self.do(self.b, 'ask_send', op='exile', target_ids=[str(self.ring.id)], source_id=str(jail.id))['asks'][0]
        self.do(self.a, 'ask_apply', id=ask)
        self.assertEqual(self.mesa()['voltas'][str(self.ring.id)]['fonte'], str(jail.id))
        ask = self.do(self.b, 'ask_send', op='control', target_ids=[str(self.bear.id)], source_id=str(steal.id))['asks'][0]
        self.do(self.a, 'ask_apply', id=ask)
        self.assertEqual(self.fresh(self.bear).controller_id, self.b.id)
        self.do(self.b, 'move_card', object_id=str(jail.id), zone='graveyard')
        self.assertEqual(self.at(self.ring), 'battlefield')
        self.pass_turn()
        self.assertEqual(self.fresh(self.bear).controller_id, self.a.id)


class LibraryTests(MesaBase):
    def setUp(self):
        super().setUp()
        self.cards = self.library(self.a, ('Ilha', 'Basic Land — Island', 0), ('Caro', 'Creature — Giant', 6), ('Barato', 'Sorcery', 2),
                                  ('Outro', 'Artifact', 1), ('Fim', 'Instant', 1))

    def test_exilar_do_topo_a_vista_e_virada(self):
        self.do(self.a, 'topo_exilar', count=2, ate='turno')
        self.assertEqual(set(self.mesa()['marcas']), {str(obj.id) for obj in self.cards[:2]})
        self.do(self.a, 'topo_exilar', count=1, escondida=True, ate='sempre')
        self.assertNotIn('Barato', json.dumps(self.seen(self.b), default=str))
        self.assertEqual(self.seen(self.a)['mesa_meu']['faces'][str(self.cards[2].id)]['name'], 'Barato')
        self.do(self.a, 'exilio_jogar', object_id=str(self.cards[0].id))
        self.assertEqual(self.at(self.cards[0]), 'battlefield')

    def test_cascata(self):
        result = self.do(self.a, 'topo_ate', como='cascata', valor=4)
        self.assertEqual(result['achou'], str(self.cards[2].id))
        shown = self.seen(self.b)['mesa']['revelado']      # a mesa toda ve
        self.assertEqual([row['name'] for row in shown['cartas']], ['Ilha', 'Caro', 'Barato'])
        self.assertEqual(self.order(self.a), ['Ilha', 'Caro', 'Barato', 'Outro', 'Fim'])
        self.no(self.b, 'revelado_fim', resto='random')
        self.do(self.a, 'topo_ate', como='cascata', valor=4)
        self.do(self.a, 'revelado_fim', destinos={result['achou']: 'battlefield'}, conjurar=True, resto='random')
        self.assertEqual(self.at(self.cards[2]), 'battlefield')
        self.assertEqual(self.order(self.a)[:2], ['Outro', 'Fim'])
        self.assertEqual(set(self.order(self.a)[2:]), {'Ilha', 'Caro'})
        self.assertNotIn('revelado', self.mesa())
        self.do(self.a, 'undo')
        self.assertEqual(self.order(self.a), ['Ilha', 'Caro', 'Barato', 'Outro', 'Fim'])

    def test_descobrir_e_ate_um_tipo(self):
        self.assertEqual(self.do(self.a, 'topo_ate', como='descobrir', valor=6)['achou'], str(self.cards[1].id))
        self.assertEqual(self.do(self.a, 'topo_ate', como='tipo', tipo='artifact')['count'], 4)
        self.assertEqual(self.do(self.a, 'topo_ate', como='tipo', tipo='nonland')['count'], 2)
        self.assertIsNone(self.do(self.a, 'topo_ate', como='tipo', tipo='planeswalker')['achou'])
        self.no(self.a, 'topo_ate', como='cascata')

    def test_revelar_e_escolher_a_ordem(self):
        self.do(self.a, 'topo_revelar', count=3)
        ids = [str(obj.id) for obj in self.cards[:3]]
        self.do(self.a, 'revelado_fim', destinos={ids[0]: 'hand', ids[1]: 'top', ids[2]: 'top'}, ordem=[ids[2], ids[1], ids[0]])
        self.assertEqual(self.order(self.a), ['Barato', 'Caro', 'Outro', 'Fim'])
        self.assertEqual(self.at(self.cards[0]), 'hand')
        self.no(self.a, 'revelado_fim', resto='top')

    def test_topo_mudou_a_revelacao_deixa_de_valer(self):
        self.do(self.a, 'topo_revelar', count=2)
        self.do(self.a, 'draw_card')
        self.assertNotIn('revelado', self.mesa())
        self.no(self.a, 'revelado_fim', resto='bottom')
        self.assertEqual(len(self.order(self.a)), 4)


class PlayerTests(MesaBase):
    def test_emblema(self):
        made = self.do(self.a, 'emblema', name='Elspeth', text='Creatures you control get +2/+2 and have flying.')
        self.do(self.a, 'emblema', seat=1, name='Ob Nixilis', text='Whenever a player draws a card, you lose 2 life.')
        self.assertEqual([row['nome'] for row in self.mesa()['emblemas']['0']], ['Elspeth'])
        self.no(self.c, 'emblema', op='tirar', id=made['id'])
        self.do(self.a, 'emblema', op='tirar', id=made['id'])
        self.assertNotIn('0', self.mesa()['emblemas'])
        self.no(self.a, 'emblema', text='')

    def test_maldicao_presa_num_jogador(self):
        curse = self.put(self.a, 'Maldição', 'Enchantment — Aura Curse', 'Enchant player')
        self.do(self.a, 'prender_jogador', object_id=str(curse.id), seat=1)
        self.assertEqual(self.mesa()['presas'], {str(curse.id): 1})
        self.no(self.b, 'prender_jogador', object_id=str(curse.id), seat=0)
        self.do(self.a, 'move_card', object_id=str(curse.id), zone='graveyard')
        self.assertNotIn('presas', self.mesa())

    def test_masmorra_sala_a_sala(self):
        self.assertEqual({row['key'] for row in self.do(self.a, 'masmorra', op='lista')['masmorras']}, set(M.DUNGEONS))
        self.do(self.a, 'masmorra', op='entrar', key='mine')
        self.no(self.a, 'masmorra', op='avancar', room='Dark Pool')
        self.no(self.a, 'masmorra', op='avancar')
        for room in ('Goblin Lair', 'Dark Pool', None):
            done = self.do(self.a, 'masmorra', op='avancar', room=room)
        self.assertTrue(done['completed'])
        self.assertEqual(self.mesa()['status']['0'], {'completas': ['Lost Mine of Phandelver']})
        self.no(self.a, 'masmorra', op='avancar')

    def test_as_salas_levam_a_salas_que_existem(self):
        for key, data in M.DUNGEONS.items():
            reached, todo = set(), [M.first(key)]
            while todo:
                room = todo.pop()
                reached.add(room)
                todo += data['rooms'][room][1]
            self.assertEqual(reached, set(data['rooms']), key)

    def test_a_iniciativa_leva_a_undercity(self):
        self.do(self.a, 'set_title', title='initiative', seat=0)
        self.assertEqual(self.seen(self.a)['mesa_meu']['avisos'][0]['kind'], 'iniciativa')
        self.do(self.a, 'masmorra', op='entrar', key='undercity')
        self.assertEqual(self.seen(self.a)['mesa_meu'], {})
        self.pass_turn(3)
        note = self.seen(self.a)['mesa_meu']['avisos'][0]
        self.do(self.a, 'aviso_fechar', id=note['id'])
        self.assertEqual(self.seen(self.a)['mesa_meu'], {})

    def test_o_anel(self):
        small = self.put(self.a, 'Hobbit', 'Creature — Halfling', power='1', toughness='1')
        self.no(self.a, 'anel', op='portador', object_id=str(small.id))
        for level in (1, 2, 3, 4, 4):
            self.assertEqual(self.do(self.a, 'anel', op='tentar', object_id=str(small.id))['level'], level)
        self.assertEqual(self.mesa()['status']['0']['anel'], {'nivel': 4, 'portador': str(small.id)})
        from engine.bot.view import read_table
        self.assertIn('skulk', read_table(Game.objects.get(id=self.game.id)).perm(str(small.id)).keywords)
        self.do(self.a, 'move_card', object_id=str(small.id), zone='graveyard')
        self.assertIsNone(self.mesa()['status']['0']['anel']['portador'])

    def test_bencao_e_velocidade(self):
        self.put(self.a, 'Tilonalli', 'Creature — Human', "Tilonalli gets +1/+1 as long as you have the city's blessing.", power='1', toughness='1')
        self.do(self.a, 'bencao', on=True)
        self.do(self.a, 'velocidade', value=3)
        self.assertEqual(self.mesa()['status']['0'], {'bencao': True, 'velocidade': 3})
        self.assertEqual([(row['p'], row['t']) for row in self.state()['pt'].values()], [(2, 2)])
        self.do(self.a, 'velocidade', value=0)
        self.do(self.a, 'bencao', on=False)
        self.assertNotIn('status', self.mesa())


class SmallTests(MesaBase):
    def test_editar_ficha_sozinha_e_as_iguais(self):
        ids = self.do(self.a, 'create_token', token_name='Goblin', token_type='Creature — Goblin', token_power='1', token_toughness='1', count=3)['token_ids']
        self.do(self.a, 'ficha_editar', object_id=ids[0], power='3', toughness='3')
        self.assertEqual(self.do(self.a, 'ficha_editar', object_id=ids[1], iguais=True, name='Soldado', type='Creature — Soldier', colors='W')['count'], 2)
        names = sorted(GameObject.objects.filter(id__in=ids).values_list('token_name', 'token_power'))
        self.assertEqual(names, [('Goblin', '3'), ('Soldado', '1'), ('Soldado', '1')])
        self.do(self.a, 'ficha_editar', object_id=ids[0], type='Artifact — Treasure')
        self.assertEqual(GameObject.objects.get(id=ids[0]).battlefield_row, 'enchantments')
        self.no(self.a, 'ficha_editar', object_id=ids[0], name=' ')
        self.no(self.b, 'ficha_editar', object_id=ids[0], name='Meu')
        bear = self.put(self.a, 'Urso', 'Creature — Bear', power='2', toughness='2')
        self.no(self.a, 'ficha_editar', object_id=str(bear.id), name='X')

    def test_taxa_do_comandante(self):
        chief = GameObject.objects.filter(game=self.game, owner=self.a, is_commander=True).first() or GameObject.objects.create(
            game=self.game, card=self.a.deck.commander, owner=self.a, controller=self.a, zone='command', is_commander=True)
        self.do(self.a, 'taxa_comandante', object_id=str(chief.id), delta=2)
        self.do(self.a, 'taxa_comandante', object_id=str(chief.id), delta=-1)
        self.assertEqual(self.fresh(chief).commander_cast_count, 1)
        self.no(self.b, 'taxa_comandante', object_id=str(chief.id), delta=1)

    def test_limite_de_mao_nao_volta_no_desfazer(self):
        self.do(self.a, 'change_life', target_seat=0, delta=-1)
        self.do(self.a, 'limite_mao', value=0)
        self.do(self.a, 'undo')
        self.assertEqual(self.mesa()['limite'], {'0': 0})
        self.do(self.a, 'limite_mao', value=7)
        self.assertNotIn('limite', self.mesa())

    def test_votacao_secreta(self):
        self.no(self.a, 'voto', op='abrir', title='X', options=['um', 'um'])
        poll = self.do(self.a, 'voto', op='abrir', title='Paz ou guerra', options=['Paz', 'Guerra'], secreto=True)['id']
        self.do(self.a, 'voto', op='votar', id=poll, option=1)
        self.do(self.b, 'voto', op='votar', id=poll, option=0)
        shown = self.seen(self.c)
        self.assertEqual((shown['mesa']['voto']['votos'], sorted(shown['mesa']['voto']['votaram']), shown['mesa_meu']), ({}, [0, 1], {}))
        self.assertEqual(self.seen(self.a)['mesa_meu']['voto'], 1)
        self.do(self.b, 'voto', op='votar', id=poll, option=1)      # mudou de ideia
        self.no(self.b, 'voto', op='fechar', id=poll)
        self.do(self.c, 'voto', op='votar', id=poll, option=0)
        final = self.mesa()['voto']
        self.assertEqual((final['aberta'], final['votos']), (False, {'0': 1, '1': 1, '2': 0}))
        self.assertTrue(any('Guerra 2' in text for text in GameAction.objects.filter(game=self.game).values_list('display_text', flat=True)))
        self.do(self.b, 'voto', op='limpar', id=poll)
        self.assertNotIn('voto', self.mesa())

    def test_entrada_ruim_nunca_derruba(self):
        for action in sorted(consumers.mesa.ACTIONS):
            for data in ({}, {'object_id': 'x', 'seat': 'x', 'op': [], 'tipo': 9, 'quando': {}, 'count': 'x', 'destinos': 3, 'options': 4, 'como': 'tipo', 'tipo': []},
                         {'object_id': None, 'object_ids': [None, {}], 'seat': 99, 'value': 'nan', 'op': 'abrir', 'delta': []}):
                result = self.act(self.a, action, dict(data))
                self.assertNotEqual(result.get('error'), consumers.GENERIC_ERROR, (action, data))


class BotMesaTests(BotTableBase):
    def do(self, gp, action, **data):
        result = self.act(gp, action, data)
        self.assertTrue(result['success'], result)
        return result

    def test_o_bot_joga_com_fase_emblema_e_turno_extra(self):
        from engine.bot import turn
        self.clear(self.me), self.clear(self.bot)
        bear = GameObject.objects.create(game=self.game, card=make_card('Urso', 'Creature — Bear', power='2', toughness='2'), owner=self.bot,
                                         controller=self.bot, zone='battlefield', battlefield_row='creatures')
        self.do(self.me, 'fase_sair', object_id=str(bear.id))
        self.do(self.me, 'emblema', seat=1, name='X', text='You lose 2 life.')
        self.do(self.me, 'turno_extra', seat=1)
        self.do(self.me, 'turno_pular', seat=1, what='combat')
        game = self.fresh_game()
        table = dict(game.table_state)
        table['bot'] = {**table['bot'], 'started': True}
        Game.objects.filter(id=game.id).update(table_state=table, status='active', active_player_seat=0)
        life = GamePlayer.objects.get(id=self.me.id).life
        self.do(self.me, 'next_turn')
        self.assertEqual(self.fresh_game().active_player_seat, 1)
        self.assertEqual(GameObject.objects.get(id=bear.id).zone, 'battlefield')
        first = self.fresh_game().turn_number
        for _ in range(60):
            turn.step(self.game.id)
            if self.fresh_game().turn_number > first:
                break
        now = self.fresh_game()
        self.assertGreater(now.turn_number, first)
        self.assertEqual(now.active_player_seat, 1)      # o extra saiu primeiro; agora e o turno normal dele
        self.assertEqual(GamePlayer.objects.get(id=self.me.id).life, life)

    def test_votacao_com_bot(self):
        poll = self.do(self.me, 'voto', op='abrir', title='Vai?', options=['Sim', 'Não'])['id']
        self.do(self.me, 'voto', op='votar', id=poll, option=0)
        self.assertFalse(self.public()['mesa']['voto']['aberta'])
