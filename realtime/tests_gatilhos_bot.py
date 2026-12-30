"""CONTRA: os gatilhos e efeitos das cartas de quem joga, aplicados no que e do bot.

Textos reais de cartas (Oracle). O acontecimento gera o lembrete sozinho, o menu abre qualquer linha mesmo sem ele, e o que
a mesa nao le inteiro cai no conjunto pronto (contra_options / contra_apply). Entre pessoas nada disso muda.
"""
from accounts.models import PlayerProfile
from engine.assist import board, clean_assist, triggers as T
from engine.bot.tests import BotTableBase, make_card
from game.models import GameAction, GameObject, GamePlayer

from . import consumers, contra
from .tests_autopay import AutopayBase

CARDS = {
    'Old Gnawbone': ('Legendary Creature \u2014 Dragon', 'Flying\nWhenever a creature you control deals combat damage to a player, create that many Treasure tokens.', '7', '7'),
    'Hellkite Tyrant': ('Creature \u2014 Dragon', 'Flying, trample\nWhenever this creature deals combat damage to a player, gain control of all artifacts that player controls.\nAt the beginning of your upkeep, if you control twenty or more artifacts, you win the game.', '6', '5'),
    'Balefire Dragon': ('Creature \u2014 Dragon', 'Flying\nWhenever this creature deals combat damage to a player, it deals that much damage to each creature that player controls.', '6', '6'),
    'O-Kagachi, Vengeful Kami': ('Legendary Creature \u2014 Dragon Spirit', 'Flying, trample\nWhenever O-Kagachi deals combat damage to a player, if that player attacked you during their last turn, exile target nonland permanent that player controls.', '6', '6'),
    'Mordant Dragon': ('Creature \u2014 Dragon', 'Flying\n{1}{R}: This creature gets +1/+0 until end of turn.\nWhenever this creature deals combat damage to a player, you may have it deal that much damage to target creature that player controls.', '5', '5'),
    'Dragonlord Silumgar': ('Legendary Creature \u2014 Elder Dragon', 'Flying, deathtouch\nWhen Dragonlord Silumgar enters, gain control of target creature or planeswalker for as long as you control Dragonlord Silumgar.', '3', '5'),
    'Silumgar, the Drifting Death': ('Legendary Creature \u2014 Dragon', 'Flying, hexproof\nWhenever a Dragon you control attacks, creatures defending player controls get -1/-1 until end of turn.', '3', '7'),
    'Zealous Conscripts': ('Creature \u2014 Human Warrior', 'Haste\nWhen this creature enters, gain control of target permanent until end of turn. Untap that permanent. It gains haste until end of turn.', '3', '3'),
    'Banishing Light': ('Enchantment', 'When this enchantment enters, exile target nonland permanent an opponent controls until this enchantment leaves the battlefield.', None, None),
    'Ravenous Chupacabra': ('Creature \u2014 Beast Horror', 'When this creature enters, destroy target creature an opponent controls.', '2', '2'),
    'Hypnotic Specter': ('Creature \u2014 Specter', 'Flying\nWhenever this creature deals damage to an opponent, that player discards a card at random.', '2', '2'),
    'Quietus Spike': ('Artifact \u2014 Equipment', 'Equipped creature has deathtouch.\nWhenever equipped creature deals combat damage to a player, that player loses half their life, rounded up.\nEquip {3}', None, None),
    'Scroll Thief': ('Creature \u2014 Merfolk Rogue', 'Whenever this creature deals combat damage to a player, draw a card.', '1', '3'),
    'Gonti Imitador': ('Creature \u2014 Rogue', 'Whenever this creature deals combat damage to a player, exile the top card of that player\u2019s library. Until end of turn, you may play that card.'.replace('\u2019', "'"), '2', '3'),
    'Sol Ring': ('Artifact', '{T}: Add {C}{C}.', None, None),
    'Darksteel Colossus': ('Artifact Creature \u2014 Golem', 'Trample, indestructible', '11', '11'),
    'Gladecover Scout': ('Creature \u2014 Elf Scout', 'Hexproof (This creature can\'t be the target of spells or abilities your opponents control.)', '1', '1'),
    'Grizzly Bears': ('Creature \u2014 Bear', '', '2', '2'),
    'Bear Cub': ('Creature \u2014 Bear', '', '2', '2'),
}


class ReaderTests(BotTableBase):
    def setUp(self):       # so leitura: nao monta a partida
        pass

    def effects(self, name, wide=True):
        type_line, text = CARDS[name][:2]
        read = T.every_trigger if wide else T.read_triggers
        return [[(effect.kind, effect.word) for effect in trigger.effects] for trigger in read(name, type_line, text)]

    def test_formatos_novos_so_para_quem_joga(self):
        self.assertEqual(self.effects('Zealous Conscripts'), [[('control', 'eot'), ('untap_it', ''), ('pump', '')]])
        self.assertEqual(self.effects('Dragonlord Silumgar'), [[('control', 'while')]])
        self.assertEqual(self.effects('Hypnotic Specter'), [[('people', 'discard_random')]])
        self.assertEqual(self.effects('Quietus Spike'), [[('player_lose', 'half_up')]])
        self.assertEqual(self.effects('Old Gnawbone'), [[('token', '')]])
        # o leitor que o bot usa continua como era: nada novo aparece para ele
        for name in ('Zealous Conscripts', 'Dragonlord Silumgar', 'Hypnotic Specter', 'Quietus Spike', 'Old Gnawbone'):
            self.assertEqual(self.effects(name, wide=False), [[]], name)

    def test_nenhuma_linha_de_gatilho_fica_sem_opcao(self):
        for name, (type_line, text, *_) in CARDS.items():
            offered = {line for line, _, _ in contra.lines_of(name, type_line, text)}
            wanted = {index for index, line in enumerate(text.split('\n')) if line.startswith(('When', 'At the'))}
            self.assertEqual(offered, wanted, name)

    def test_operacao_sugerida_quando_o_efeito_nao_e_lido_inteiro(self):
        def ops(name, line):
            type_line, text = CARDS[name][:2]
            return [(item[0], item[4]) for item in contra.guess(name, type_line, text.split('\n')[line])]
        self.assertEqual(ops('Hellkite Tyrant', 1), [('control', True)])
        self.assertEqual(ops('Balefire Dragon', 1), [('damage', True)])
        self.assertEqual(contra.guess('X', 'Creature', 'When this creature enters, destroy up to two target artifacts.')[0][0], 'destroy')
        self.assertEqual(contra.guess('X', 'Creature', 'Whenever this creature attacks, each opponent mills three cards.')[0][:2], ('mill', 3))
        self.assertEqual(contra.guess('X', 'Creature', 'Whenever you gain life, draw a card.'), ())

    def test_modulos_ligados_so_contra_bot_e_so_se_ninguem_desligou(self):
        self.assertEqual({key for key, on in clean_assist({}).items() if on}, {'autopay'})
        self.assertEqual({key for key, on in clean_assist({}, True).items() if on}, {'autopay', 'abilities', 'triggers'})
        self.assertFalse(clean_assist({'triggers': False}, True)['triggers'])


class ContraBase(BotTableBase):
    levels = ('medio',)

    def setUp(self):
        super().setUp()
        board.forget_flags()
        self.clear(self.me)
        self.clear(self.bot)
        self.turn_of(self.me)

    def card(self, gp, name, zone='battlefield', **extra):
        type_line, text, power, toughness = CARDS[name]
        return GameObject.objects.create(game=self.game, card=make_card(name, type_line, '', text, power, toughness), owner=gp,
                                         controller=gp, zone=zone, **extra)

    def fresh(self, obj):
        return GameObject.objects.filter(id=obj.id).first()

    def seen(self, gp=None):
        gp = gp or self.me
        return consumers.state_for_seat(self.public(gp), gp.seat_position)

    def reminders(self, gp=None):
        return self.seen(gp).get('assist_rem', [])

    def ok(self, action, data):
        self.keys += 1
        result = self.act(self.me, action, dict(data, key='chave%06d' % self.keys))
        self.assertTrue(result.get('success'), result)
        return result

    def play(self, name):
        obj = self.card(self.me, name, 'hand')
        self.ok('move_card', {'object_id': str(obj.id), 'zone': 'battlefield'})
        return obj

    def targets(self, item):
        return [card['id'] for card in self.ok('reminder_targets', {'id': item['id']})['cards']['0']]

    def attack(self, *cards):
        self.ok('bot_attack', {'attackers': [str(card.id) for card in cards], 'target_seat': self.bot.seat_position})

    def life(self, gp=None):
        return GamePlayer.objects.get(id=(gp or self.bot).id).life

    def options(self, obj, **data):
        return self.ok('contra_options', {'source_id': str(obj.id), **data})


class TriggerTests(ContraBase):
    def test_o_lembrete_aparece_sem_ligar_nada(self):
        self.assertEqual(PlayerProfile.objects.get(id=self.human.id).assist, {})
        self.card(self.bot, 'Grizzly Bears')
        self.play('Ravenous Chupacabra')
        item, = self.reminders()
        self.assertEqual(item['fx'][0]['kind'], 'destroy')
        self.assertEqual(self.reminders(self.bot), [])

    def test_quem_desligou_continua_desligado(self):
        PlayerProfile.objects.filter(id=self.human.id).update(assist={'triggers': False, 'abilities': False})
        board.forget_flags()
        self.play('Ravenous Chupacabra')
        self.assertEqual(self.reminders(), [])

    def test_dragao_conecta_e_exila_permanente_do_bot(self):
        dragon = self.card(self.me, 'O-Kagachi, Vengeful Kami')
        ring = self.card(self.bot, 'Sol Ring')
        mine = self.card(self.me, 'Sol Ring')
        self.attack(dragon)
        item, = self.reminders()
        self.assertIn('causou dano de combate', item['title'])
        self.assertIn(str(ring.id), self.targets(item))
        self.assertNotIn(str(mine.id), self.targets(item))
        refused = self.act(self.me, 'reminder_apply', {'id': item['id'], 'key': 'chavesemalvo'})
        self.assertEqual(refused['code'], 'target')          # nunca escolhe pela pessoa
        self.ok('reminder_apply', {'id': item['id'], 'targets': {'0': str(ring.id)}})
        self.assertEqual(self.fresh(ring).zone, 'exile')
        self.assertEqual(self.reminders(), [])
        self.ok('undo', {})
        self.assertEqual(self.fresh(ring).zone, 'battlefield')

    def test_dragao_faz_um_tesouro_por_dano(self):
        self.card(self.me, 'Old Gnawbone')
        thief = self.card(self.me, 'Mordant Dragon')
        self.attack(thief)
        treasure = next(item for item in self.reminders() if item['name'] == 'Old Gnawbone')
        self.assertEqual(treasure['fx'][0]['amount'], 5)
        self.ok('reminder_apply', {'id': treasure['id']})
        self.assertEqual(GameObject.objects.filter(game=self.game, is_token=True, token_name='Treasure', controller=self.me).count(), 5)

    def test_descarte_ao_acaso_e_metade_da_vida(self):
        self.card(self.bot, 'Bear Cub', 'hand')
        self.card(self.bot, 'Grizzly Bears', 'hand')
        specter = self.card(self.me, 'Hypnotic Specter')
        self.attack(specter)
        item, = self.reminders()
        self.assertNotIn('Bear Cub', str(self.seen()['zones_data'][self.bot.seat_position]['hand']))
        self.ok('reminder_apply', {'id': item['id']})
        self.assertEqual(GameObject.objects.filter(game=self.game, owner=self.bot, zone='hand').count(), 1)
        self.assertEqual(GameObject.objects.filter(game=self.game, owner=self.bot, zone='graveyard').count(), 1)
        spike = self.card(self.me, 'Quietus Spike')
        opened = self.ok('effect_open', {'object_id': str(spike.id), 'line': 1})
        GamePlayer.objects.filter(id=self.bot.id).update(life=35)
        self.ok('reminder_apply', {'id': opened['id'], 'targets': {'0': self.bot.seat_position}})
        self.assertEqual(self.life(), 17)

    def test_banishing_light_devolve_quando_sai(self):
        bears = self.card(self.bot, 'Grizzly Bears')
        light = self.play('Banishing Light')
        item, = self.reminders()
        self.ok('reminder_apply', {'id': item['id'], 'targets': {'0': str(bears.id)}})
        self.assertEqual(self.fresh(bears).zone, 'exile')
        self.ok('move_card', {'object_id': str(light.id), 'zone': 'graveyard'})
        back = self.fresh(bears)
        self.assertEqual((back.zone, back.controller_id), ('battlefield', self.bot.id))
        self.assertEqual(contra.held(self.fresh_game().table_state), {})
        self.ok('undo', {})
        self.assertEqual((self.fresh(bears).zone, self.fresh(light).zone), ('exile', 'battlefield'))
        self.assertIn(str(light.id), contra.held(self.fresh_game().table_state))

    def test_tomar_ate_o_fim_do_turno_volta_sozinho(self):
        bears = self.card(self.bot, 'Grizzly Bears', is_tapped=True)
        self.play('Zealous Conscripts')
        item, = self.reminders()
        self.ok('reminder_apply', {'id': item['id'], 'targets': {'0': str(bears.id)}})
        mine = self.fresh(bears)
        self.assertEqual((mine.controller_id, mine.is_tapped), (self.me.id, False))
        self.ok('next_turn', {})
        self.assertEqual(self.fresh(bears).controller_id, self.bot.id)

    def test_tomar_enquanto_o_dragao_ficar(self):
        bears = self.card(self.bot, 'Grizzly Bears')
        dragon = self.play('Dragonlord Silumgar')
        item, = self.reminders()
        self.ok('reminder_apply', {'id': item['id'], 'targets': {'0': str(bears.id)}})
        self.ok('next_turn', {})
        self.assertEqual(self.fresh(bears).controller_id, self.me.id)
        self.ok('move_card', {'object_id': str(dragon.id), 'zone': 'graveyard'})
        self.assertEqual(self.fresh(bears).controller_id, self.bot.id)

    def test_exilar_do_topo_e_jogar_a_carta(self):
        thief = self.card(self.me, 'Gonti Imitador')
        GameObject.objects.filter(game=self.game, owner=self.bot, zone='library').delete()
        top = self.card(self.bot, 'Sol Ring', 'library')
        self.assertNotIn('Sol Ring', str(self.seen()['zones_data']))
        self.attack(thief)
        item, = self.reminders()
        self.assertNotIn('Sol Ring', str(item))            # nada do topo aparece antes de resolver
        self.ok('reminder_apply', {'id': item['id']})
        self.assertEqual(self.fresh(top).zone, 'exile')
        play, = self.reminders()
        self.assertEqual((play['name'], play['fx'][0]['kind']), ('Sol Ring', 'play_exiled'))
        self.ok('reminder_apply', {'id': play['id']})
        now = self.fresh(top)
        self.assertEqual((now.zone, now.controller_id, now.owner_id), ('battlefield', self.me.id, self.bot.id))

    def test_avisos_de_alvo_nao_escondem_a_carta(self):
        scout = self.card(self.bot, 'Gladecover Scout')
        colossus = self.card(self.bot, 'Darksteel Colossus')
        self.play('Ravenous Chupacabra')
        item, = self.reminders()
        cards = {card['id']: card['warn'] for card in self.ok('reminder_targets', {'id': item['id']})['cards']['0']}
        self.assertIn('resistência a magia', cards[str(scout.id)])
        self.assertIn('indestrutível', cards[str(colossus.id)])


class MenuTests(ContraBase):
    def test_toda_carta_com_gatilho_tem_a_opcao(self):
        dragon = self.card(self.me, 'Hellkite Tyrant')
        bears = self.card(self.me, 'Grizzly Bears')
        theirs = self.card(self.bot, 'Hellkite Tyrant')
        hints = self.public()['assist_hints']
        self.assertEqual([line for line, _ in hints[str(dragon.id)]['e']], [1, 2])
        self.assertIn('dano de combate', hints[str(dragon.id)]['e'][0][1])
        self.assertEqual(hints[str(dragon.id)]['g'], 1)
        self.assertNotIn(str(bears.id), hints)
        self.assertNotIn(str(theirs.id), hints)

    def test_resolver_sem_a_mesa_ter_visto(self):
        dragon = self.card(self.me, 'O-Kagachi, Vengeful Kami')
        ring = self.card(self.bot, 'Sol Ring')
        first = self.ok('effect_open', {'object_id': str(dragon.id), 'line': 1})
        again = self.ok('effect_open', {'object_id': str(dragon.id), 'line': 1})
        self.assertEqual(first['id'], again['id'])                # abrir de novo nao empilha
        item, = again['reminders']
        self.assertEqual(item['n'], 1)
        self.assertEqual(self.targets(item), [str(ring.id)])
        self.ok('reminder_apply', {'id': item['id'], 'targets': {'0': str(ring.id)}})
        self.assertEqual(self.fresh(ring).zone, 'exile')

    def test_nao_abre_carta_do_bot_nem_linha_que_nao_existe(self):
        theirs = self.card(self.bot, 'Old Gnawbone')
        mine = self.card(self.me, 'Old Gnawbone')
        self.assertFalse(self.act(self.me, 'effect_open', {'object_id': str(theirs.id), 'line': 1})['success'])
        self.assertFalse(self.act(self.me, 'effect_open', {'object_id': str(mine.id), 'line': 9})['success'])


class ApplyTests(ContraBase):
    def apply(self, obj, op, **data):
        return self.act(self.me, 'contra_apply', {'source_id': str(obj.id), 'line': 1, 'op': op, **data})

    def test_hellkite_tyrant_toma_todos_os_artefatos(self):
        dragon = self.card(self.me, 'Hellkite Tyrant')
        rings = [self.card(self.bot, 'Sol Ring') for _ in range(2)]
        bears = self.card(self.bot, 'Grizzly Bears')
        self.attack(dragon)
        item, = self.reminders()
        self.assertIn('tomar o controle', item['vs'])
        found = self.options(dragon, line=1, rem=item['id'])
        self.assertEqual((found['ops'][0]['op'], found['ops'][0]['all']), ('control', True))
        fit = {card['id'] for card in found['cards'] if 0 in card['fit']}
        self.assertEqual(fit, {str(ring.id) for ring in rings})
        done = self.apply(dragon, 'control', targets=sorted(fit), rem=item['id'])
        self.assertTrue(done['success'], done)
        self.assertTrue(all(self.fresh(ring).controller_id == self.me.id for ring in rings))
        self.assertEqual(self.fresh(bears).controller_id, self.bot.id)
        self.assertEqual(self.reminders(), [])
        self.ok('undo', {})
        self.assertTrue(all(self.fresh(ring).controller_id == self.bot.id for ring in rings))

    def test_balefire_dragon_ja_vem_com_o_dano_que_passou(self):
        dragon = self.card(self.me, 'Balefire Dragon')
        bears = self.card(self.bot, 'Grizzly Bears', is_tapped=True)
        colossus = self.card(self.bot, 'Darksteel Colossus', is_tapped=True)
        self.attack(dragon)
        item, = self.reminders()
        found = self.options(dragon, line=1, rem=item['id'])
        self.assertEqual((found['ops'][0]['op'], found['ops'][0]['n'], found['ev']), ('damage', 6, self.bot.seat_position))
        done = self.apply(dragon, 'damage', n=6, targets=[str(bears.id), str(colossus.id)], ok=True)
        self.assertTrue(done['success'], done)
        self.assertEqual((self.fresh(bears).zone, self.fresh(colossus).zone), ('graveyard', 'battlefield'))

    def test_avisa_antes_de_passar_por_cima_da_protecao(self):
        dragon = self.card(self.me, 'Old Gnawbone')
        scout = self.card(self.bot, 'Gladecover Scout')
        first = self.apply(dragon, 'exile', targets=[str(scout.id)])
        self.assertEqual(first['code'], 'warn')
        self.assertEqual(self.fresh(scout).zone, 'battlefield')
        self.assertTrue(self.apply(dragon, 'exile', targets=[str(scout.id)], ok=True)['success'])
        self.assertEqual(self.fresh(scout).zone, 'exile')
        colossus = self.card(self.bot, 'Darksteel Colossus')
        self.assertIn('indestrutível', self.apply(dragon, 'destroy', targets=[str(colossus.id)])['error'])
        self.assertTrue(self.apply(dragon, 'sacrifice', targets=[str(colossus.id)])['success'])
        self.assertEqual(self.fresh(colossus).zone, 'graveyard')

    def test_comandante_vai_para_a_zona_de_comando_e_ficha_some(self):
        dragon = self.card(self.me, 'Old Gnawbone')
        chief = self.card(self.bot, 'Grizzly Bears', is_commander=True)
        token = GameObject.objects.create(game=self.game, owner=self.bot, controller=self.bot, zone='battlefield', is_token=True,
                                          token_name='Goblin', token_type='Creature Token', token_power='1', token_toughness='1')
        self.assertTrue(self.apply(dragon, 'exile', targets=[str(chief.id)], ok=True)['success'])
        self.assertEqual(self.fresh(chief).zone, 'command')
        self.assertTrue(self.apply(dragon, 'bounce', targets=[str(token.id)])['success'])
        self.assertIsNone(self.fresh(token))

    def test_exilar_enquanto_a_carta_ficar(self):
        source = self.card(self.me, 'Old Gnawbone')
        bears = self.card(self.bot, 'Grizzly Bears')
        self.assertTrue(self.apply(source, 'exile', targets=[str(bears.id)], until='leaves')['success'])
        self.ok('move_card', {'object_id': str(source.id), 'zone': 'hand'})
        self.assertEqual(self.fresh(bears).zone, 'battlefield')
        self.ok('move_card', {'object_id': str(source.id), 'zone': 'graveyard'})
        late = self.apply(source, 'exile', targets=[str(bears.id)], until='leaves')
        self.assertEqual(late['code'], 'source')             # a fonte ja saiu: pela regra, nada e exilado

    def test_jogador_bot(self):
        source = self.card(self.me, 'Old Gnawbone')
        for _ in range(3):
            self.card(self.bot, 'Bear Cub', 'hand')
        self.card(self.bot, 'Grizzly Bears')
        seats = [self.bot.seat_position]
        life = self.life()
        library = GameObject.objects.filter(game=self.game, owner=self.bot, zone='library').count()
        for op, n in (('hurt', 3), ('lose', 2), ('discard', 1), ('random', 1), ('mill', 4), ('exile_top', 2), ('edict', 1)):
            done = self.apply(source, op, n=n, seats=seats, play='turn' if op == 'exile_top' else '')
            self.assertTrue(done['success'], (op, done))
        count = lambda zone: GameObject.objects.filter(game=self.game, owner=self.bot, zone=zone, is_commander=False).count()   # noqa: E731
        self.assertEqual(self.life(), life - 5)
        self.assertEqual((count('hand'), count('library'), count('battlefield')), (1, library - 6, 0))
        self.assertEqual(count('graveyard'), 7)             # 2 descartes, 4 trituradas, 1 sacrificio
        self.assertEqual(len(self.reminders()), 2)          # as duas exiladas do topo, para jogar
        self.assertFalse(self.apply(source, 'mill', seats=seats)['success'])                          # sem quantidade
        self.assertFalse(self.apply(source, 'mill', n=1, seats=[self.me.seat_position])['success'])   # so em bot

    def test_cemiterio_do_bot(self):
        source = self.card(self.me, 'Old Gnawbone')
        gone, back = self.card(self.bot, 'Bear Cub', 'graveyard'), self.card(self.bot, 'Grizzly Bears', 'graveyard')
        self.assertEqual(len(self.options(source, line=1)['grave']), 2)
        self.assertTrue(self.apply(source, 'grave', targets=[str(gone.id)])['success'])
        self.assertTrue(self.apply(source, 'raise', targets=[str(back.id)])['success'])
        self.assertEqual((self.fresh(gone).zone, self.fresh(back).zone, self.fresh(back).controller_id), ('exile', 'battlefield', self.me.id))

    def test_nada_da_mao_nem_da_biblioteca_do_bot_vai_para_a_tela(self):
        source = self.card(self.me, 'Old Gnawbone')
        self.card(self.bot, 'Bear Cub', 'hand')
        self.card(self.bot, 'Sol Ring', 'library')
        told = str(self.options(source, line=1))
        self.assertNotIn('Bear Cub', told)
        self.assertNotIn('Sol Ring', told)

    def test_so_carta_de_bot(self):
        source = self.card(self.me, 'Old Gnawbone')
        mine = self.card(self.me, 'Grizzly Bears')
        self.assertEqual(self.apply(source, 'destroy', targets=[str(mine.id)])['code'], 'not_bot')
        theirs = self.card(self.bot, 'Old Gnawbone')
        self.assertFalse(self.act(self.me, 'contra_options', {'source_id': str(theirs.id), 'line': 1})['success'])


    def test_dado_torto_e_recusado_sem_erro(self):
        source = self.card(self.me, 'Old Gnawbone')
        for action, data in (('contra_options', {'source_id': 'x', 'line': 'y'}), ('contra_apply', {'source_id': 'x', 'op': 'exile'}),
                             ('contra_apply', {'source_id': str(source.id), 'line': 1, 'op': 'exile', 'targets': ['x', None, {}]}),
                             ('contra_apply', {'source_id': str(source.id), 'line': 1, 'op': 'mill', 'n': 'muito', 'seats': ['a']}),
                             ('contra_apply', {'source_id': str(source.id), 'line': 1, 'op': [], 'targets': 5}),
                             ('effect_open', {'object_id': 'x', 'line': None})):
            with self.assertNoLogs(level='ERROR'):
                self.assertFalse(self.act(self.me, action, data).get('success'), (action, data))


class PeopleTableTests(AutopayBase):
    """Entre pessoas nada muda: modulo desligado, sem opcao no menu, ninguem mexe na carta do outro."""

    def test_mesa_de_pessoas_continua_igual(self):
        board.forget_flags()
        type_line, text, power, toughness = CARDS['O-Kagachi, Vengeful Kami']
        dragon = GameObject.objects.create(game=self.game, card=make_card('O-Kagachi, Vengeful Kami', type_line, '', text, power, toughness),
                                           owner=self.a, controller=self.a, zone='battlefield')
        other = GameObject.objects.create(game=self.game, card=make_card('Sol Ring', *CARDS['Sol Ring'][:1], '', CARDS['Sol Ring'][1]),
                                          owner=self.b, controller=self.b, zone='battlefield')
        state = self.state(self.a)
        self.assertNotIn('assist_hints', state)
        self.assertFalse(state['assist']['seats']['0']['triggers'])
        self.assertFalse(self.act(self.a, 'effect_open', {'object_id': str(dragon.id), 'line': 1})['success'])
        refused = self.act(self.a, 'contra_apply', {'source_id': str(dragon.id), 'line': 1, 'op': 'exile', 'targets': [str(other.id)], 'ok': True})
        self.assertEqual(refused['code'], 'not_bot')
        self.assertEqual(GameObject.objects.get(id=other.id).zone, 'battlefield')
        PlayerProfile.objects.filter(id=self.a.player_id).update(assist={'triggers': True})
        board.forget_flags()
        self.assertNotIn(str(dragon.id), self.state(self.a)['assist_hints'])
        self.assertFalse(GameAction.objects.filter(game=self.game, data__op='exile').exists())
