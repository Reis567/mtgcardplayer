"""PEDIDOS: pedir algo na carta do outro. So quem controla a carta aplica, e nada acontece sem o toque dele."""
from game.models import GameAction, GameObject, GamePlayer

from . import consumers, pedidos_texto as P
from .tests_bonus import BonusBase
from engine.bot.tests import BotTableBase, make_card   # noqa: E402

SWORDS = "Exile target creature. Its controller gains life equal to its power."
BEAST = "Destroy target permanent. Its controller creates a 3/3 green Beast creature token."


class ReadingTests(BonusBase):
    def ops(self, text, name='Carta', kind='Instant'):
        return [(aim.op, aim.n) for aim in P.aims(name, kind, text)]

    def test_le_o_que_a_carta_pede_de_um_alvo(self):
        self.assertEqual(self.ops(SWORDS), [('exile', None)])
        self.assertEqual(self.ops('Destroy target creature or planeswalker.'), [('destroy', None)])
        self.assertEqual(self.ops('Carta deals 3 damage to any target.'), [('damage', 3)])
        self.assertEqual(self.ops("Return target nonland permanent you don't control to its owner's hand."), [('bounce', None)])
        self.assertEqual(self.ops('Target creature gets -3/-3 until end of turn.'), [('shrink', 3)])
        self.assertEqual(self.ops('Gain control of target creature until end of turn. Untap that creature.'), [('control', None)])
        self.assertEqual(self.ops('The owner of target permanent shuffles it into their library, then reveals the top card.'),
                         [('shuffle', None)])
        self.assertEqual(self.ops('Put two -1/-1 counters on target creature.'), [('counter', 2)])
        self.assertEqual(self.ops('Target opponent sacrifices a creature.'), [('sacrifice', None)])

    def test_o_que_nao_e_alvo_na_mesa_nao_vira_sugestao(self):
        for text in ('Counter target spell.', "Exile target player's graveyard.", 'Return target creature card from your graveyard to your hand.',
                     'Target creature you control gains hexproof until end of turn.', 'Untap target creature you control.',
                     'Exile another target creature you own. Return it to the battlefield under your control.',
                     'Draw two cards.', 'Destroy all creatures.'):
            self.assertEqual(self.ops(text), [], text)


class AskTests(BonusBase):
    def setUp(self):
        super().setUp()
        self.bear = self.put(self.b, 'Urso', 'Creature — Bear', power='4', toughness='4')
        self.swords = self.put(self.a, 'Swords', 'Instant', SWORDS)

    def ask(self, gp=None, target=None, op='exile', source='swords', **extra):
        data = {'op': op, 'target_ids': [str((target or self.bear).id)], **extra}
        if source:
            data['source_id'] = str(getattr(self, source).id if isinstance(source, str) else source.id)
        return self.act(gp or self.a, 'ask_send', data)

    def sent(self, **how):
        result = self.ask(**how)
        self.assertTrue(result['success'], result)
        return result['asks'][0]

    def zone(self, obj):
        found = GameObject.objects.filter(id=obj.id).first()
        return found.zone if found else None

    def asks(self):
        return self.state().get('asks') or []

    def test_nada_acontece_sem_o_toque_do_dono(self):
        ident = self.sent()
        self.assertEqual(self.zone(self.bear), 'battlefield')
        row = self.asks()[0]
        self.assertEqual((row['id'], row['from'], row['to'], row['op'], row['status']),
                         (ident, self.a.seat_position, self.b.seat_position, 'exile', 'open'))
        self.assertEqual(row['riders'][0]['n'], 4)
        before = GamePlayer.objects.get(id=self.b.id).life
        self.assertTrue(self.act(self.b, 'ask_apply', {'id': ident})['success'])
        self.assertEqual(self.zone(self.bear), 'exile')
        self.assertEqual(GamePlayer.objects.get(id=self.b.id).life, before + 4)
        self.assertEqual(self.asks()[0]['status'], 'done')

    def test_so_o_dono_responde_e_so_quem_pediu_retira(self):
        ident = self.sent()
        self.assertEqual(self.act(self.a, 'ask_apply', {'id': ident})['code'], 'not_yours')
        self.assertEqual(self.act(self.a, 'ask_reply', {'id': ident, 'say': 'refuse'})['code'], 'not_yours')
        self.assertEqual(self.act(self.b, 'ask_reply', {'id': ident, 'say': 'cancel'})['code'], 'not_yours')
        self.assertEqual(self.zone(self.bear), 'battlefield')
        self.assertTrue(self.act(self.b, 'ask_reply', {'id': ident, 'say': 'hold'})['success'])
        self.assertEqual(self.asks()[0]['status'], 'hold')
        self.assertTrue(self.act(self.b, 'ask_reply', {'id': ident, 'say': 'refuse'})['success'])
        self.assertEqual(self.act(self.b, 'ask_apply', {'id': ident})['code'], 'gone')
        self.assertEqual(self.zone(self.bear), 'battlefield')

    def test_a_origem_nunca_e_carta_da_mao_nem_dos_outros(self):
        hidden = self.put(self.a, 'Path', 'Instant', SWORDS, zone='hand')
        theirs = self.put(self.b, 'Path B', 'Instant', SWORDS)
        for source in (hidden, theirs):
            self.assertEqual(self.ask(source=source)['code'], 'source')
        self.assertEqual(self.asks(), [])
        # mas a leitura da propria mao volta, so para o dono dela
        own = self.act(self.a, 'ask_options', {'source_id': str(hidden.id), 'target_id': str(self.bear.id)})
        self.assertTrue(own['private'])
        self.assertEqual([aim['op'] for aim in own['aims']], ['exile'])
        self.assertFalse(self.act(self.b, 'ask_options', {'source_id': str(hidden.id)})['success'])

    def test_carta_na_mao_ou_na_propria_mesa_nao_e_alvo(self):
        hand = self.put(self.b, 'Segredo', 'Creature — Elf', zone='hand', power='1', toughness='1')
        mine = self.put(self.a, 'Meu', 'Creature — Elf', power='1', toughness='1')
        self.assertEqual(self.ask(target=hand)['code'], 'gone')
        self.assertEqual(self.ask(target=mine)['code'], 'own')

    def test_carta_virada_para_baixo_nao_tem_o_nome_revelado(self):
        GameObject.objects.filter(id=self.bear.id).update(is_face_down=True)
        self.sent(op='destroy')
        self.assertNotIn('Urso', repr(self.asks()))
        self.assertNotIn('Urso', ' '.join(GameAction.objects.filter(game=self.game).values_list('display_text', flat=True)))

    def test_carta_que_saiu_antes_da_resposta(self):
        ident = self.sent()
        self.act(self.b, 'move_card', {'object_id': str(self.bear.id), 'zone': 'hand'})
        self.assertEqual(self.asks(), [])
        self.assertEqual(self.act(self.b, 'ask_apply', {'id': ident})['code'], 'gone')
        self.assertEqual(self.zone(self.bear), 'hand')

    def test_carta_que_trocou_de_controle_leva_o_pedido_junto(self):
        ident = self.sent()
        self.act(self.b, 'move_card', {'object_id': str(self.bear.id), 'zone': 'battlefield', 'target_seat': self.a.seat_position})
        self.assertEqual(self.asks(), [])
        self.assertEqual(self.act(self.b, 'ask_apply', {'id': ident})['code'], 'not_yours')

    def test_dois_pedidos_ao_mesmo_tempo_e_o_repetido(self):
        elf = self.put(self.b, 'Elfo', 'Creature — Elf', power='1', toughness='1')
        first = self.sent()
        self.assertEqual(self.ask()['code'], 'same')
        second = self.sent(target=elf)
        self.assertEqual(len(self.asks()), 2)
        self.act(self.b, 'ask_apply', {'id': second})
        self.assertEqual((self.zone(self.bear), self.zone(elf)), ('battlefield', 'exile'))
        self.act(self.b, 'ask_apply', {'id': first})
        self.assertEqual(self.zone(self.bear), 'exile')

    def test_desfazer_o_aplicar_devolve_a_carta_e_o_pedido(self):
        ident = self.sent()
        life = GamePlayer.objects.get(id=self.b.id).life
        self.act(self.b, 'ask_apply', {'id': ident})
        self.assertTrue(self.act(self.b, 'undo')['success'])
        self.assertEqual((self.zone(self.bear), GamePlayer.objects.get(id=self.b.id).life), ('battlefield', life))
        self.assertEqual(self.asks()[0]['status'], 'open')
        self.assertTrue(self.act(self.a, 'undo')['success'])
        self.assertEqual(self.asks(), [])

    def test_desfazer_outra_jogada_nao_reabre_o_recusado(self):
        ident = self.sent()
        self.act(self.a, 'change_life', {'target_seat': self.a.seat_position, 'delta': -1})
        self.act(self.b, 'ask_reply', {'id': ident, 'say': 'refuse'})
        self.assertTrue(self.act(self.a, 'undo')['success'])
        self.assertEqual([ask['status'] for ask in self.asks()], ['refused'])

    def test_cada_acao_faz_o_que_diz(self):
        cases = {'destroy': 'graveyard', 'sacrifice': 'graveyard', 'bounce': 'hand', 'top': 'library', 'bottom': 'library',
                 'shuffle': 'library'}
        for op, zone in cases.items():
            with self.subTest(op):
                victim = self.put(self.b, 'Alvo ' + op, 'Creature — Elf', power='1', toughness='1')
                self.assertTrue(self.act(self.b, 'ask_apply', {'id': self.sent(target=victim, op=op)})['success'])
                self.assertEqual(self.zone(victim), zone)
        self.act(self.b, 'ask_apply', {'id': self.sent(op='tap')})
        self.assertTrue(GameObject.objects.get(id=self.bear.id).is_tapped)
        self.act(self.b, 'ask_apply', {'id': self.sent(op='counter', n=2, counter='-1/-1')})
        self.assertEqual(GameObject.objects.get(id=self.bear.id).counters, {'-1/-1': 2})
        self.act(self.b, 'ask_apply', {'id': self.sent(op='control')})
        self.assertEqual(GameObject.objects.get(id=self.bear.id).controller_id, self.a.id)

    def test_embaralhar_na_biblioteca_nao_se_desfaz(self):
        self.act(self.b, 'ask_apply', {'id': self.sent(op='shuffle')})
        self.assertFalse(self.act(self.b, 'undo')['success'])

    def test_dano_marca_ou_mata_pela_conta(self):
        self.act(self.b, 'ask_apply', {'id': self.sent(op='damage', n=3)})
        self.assertEqual(self.zone(self.bear), 'battlefield')
        self.assertEqual(self.fresh().table_state['assist_eot']['cards'][str(self.bear.id)]['dmg'], 3)
        self.act(self.b, 'ask_apply', {'id': self.sent(op='damage', n=1)})
        self.assertEqual(self.zone(self.bear), 'graveyard')

    def test_comandante_pode_voltar_para_a_zona_de_comando(self):
        GameObject.objects.filter(id=self.bear.id).update(is_commander=True)
        ident = self.sent()
        self.assertTrue(self.asks()[0]['commander'])
        self.act(self.b, 'ask_apply', {'id': ident, 'command': True})
        self.assertEqual(self.zone(self.bear), 'command')

    def test_ficha_do_beast_within_e_ficha_que_some(self):
        beast = self.put(self.a, 'Beast Within', 'Instant', BEAST)
        token = GameObject.objects.create(game=self.game, owner=self.b, controller=self.b, zone='battlefield', is_token=True,
                                          token_name='Soldado', token_type='Creature Token', battlefield_row='creatures')
        self.assertTrue(self.act(self.b, 'ask_apply', {'id': self.sent(source=beast, target=token, op='destroy')})['success'])
        self.assertIsNone(self.zone(token))
        made = GameObject.objects.get(game=self.game, is_token=True)
        self.assertEqual((made.token_name, made.token_power, made.controller_id), ('Beast', '3', self.b.id))

    def test_avisos_de_indestrutivel_e_resistencia(self):
        god = self.put(self.b, 'Deus', 'Creature — God', 'Hexproof, indestructible', power='5', toughness='5')
        self.sent(target=god, op='destroy')
        notes = ' '.join(self.asks()[-1]['notes'])
        self.assertIn('indestrutível', notes)
        self.assertIn('resistência a magia', notes)

    def test_pedidos_malformados(self):
        for data in ({}, {'op': 'explodir', 'target_ids': [str(self.bear.id)]}, {'op': 'exile'}, {'op': 'exile', 'target_ids': 'x'},
                     {'op': 'exile', 'target_ids': [1, None, {}]}, {'op': 'damage', 'target_ids': [str(self.bear.id)]},
                     {'op': 'damage', 'n': True, 'target_ids': [str(self.bear.id)]}, {'op': 'other', 'target_ids': [str(self.bear.id)]},
                     {'op': 'exile', 'target_ids': [str(self.bear.id)], 'source_id': ['x']}):
            self.assertFalse(self.act(self.a, 'ask_send', data)['success'], data)
        for data in ({}, {'id': 3}, {'id': 'zz'}, {'id': '0' * 12}):
            self.assertFalse(self.act(self.b, 'ask_apply', data)['success'])
            self.assertFalse(self.act(self.b, 'ask_reply', data)['success'])

    def test_replay_acompanha_o_que_foi_aplicado(self):
        self.act(self.b, 'ask_apply', {'id': self.sent()})
        row = GameAction.objects.filter(game=self.game, action_type='zone_change').latest('timestamp')
        self.assertEqual((row.data['from'], row.data['to'], row.player_id), ('battlefield', 'exile', self.b.id))


class WipeTests(BonusBase):
    players = 4

    def setUp(self):
        super().setUp()
        self.c, self.d = self.seats[2], self.seats[3]
        self.wrath = self.put(self.a, 'Wrath', 'Sorcery', "Destroy all creatures. They can't be regenerated.")
        self.mine = self.put(self.a, 'Elfo A', 'Creature — Elf', power='1', toughness='1')
        self.bear = self.put(self.b, 'Urso', 'Creature — Bear', power='2', toughness='2')
        self.god = self.put(self.b, 'Deus', 'Creature — God', 'Indestructible', power='6', toughness='6')
        self.rock = self.put(self.b, 'Pedra', 'Artifact', '{T}: Add {C}.')
        self.elf = self.put(self.c, 'Elfo C', 'Creature — Elf', power='1', toughness='1')

    def zone(self, obj):
        found = GameObject.objects.filter(id=obj.id).first()
        return found.zone if found else None

    def start(self, source=None, gp=None, **data):
        data = data or {'picks': [0]}
        return self.act(gp or self.a, 'wipe_start', {'source_id': str((source or self.wrath).id), **data})

    def wipe(self):
        found = self.state().get('wipes') or []
        return found[0] if found else None

    def marked(self, seat):
        return {item['id'] for item in self.wipe()['seats'][str(seat)]['items'] if item['on']}

    def test_resolver_manda_ao_cemiterio_e_a_limpeza_ainda_abre(self):
        done = self.act(self.a, 'resolve_spell', {'object_id': str(self.wrath.id)})
        self.assertEqual((done['resolved']['id'], done['resolved']['to']), (str(self.wrath.id), 'graveyard'))
        read = self.act(self.a, 'wipe_options', {'source_id': str(self.wrath.id)})
        self.assertEqual(len(read['modes']), 1, read)
        self.assertTrue(self.start()['success'])
        self.assertEqual(self.marked(1), {str(self.bear.id)})
        self.assertEqual(self.zone(self.bear), 'battlefield')

    def test_cada_um_recebe_as_suas_marcadas_e_nada_sai_antes(self):
        self.assertTrue(self.start()['success'])
        wipe = self.wipe()
        self.assertEqual(set(wipe['seats']), {'0', '1', '2'})           # Duda nao tem criatura
        self.assertEqual(self.marked(1), {str(self.bear.id)})            # o indestrutivel vem desmarcado
        self.assertNotIn(str(self.rock.id), [item['id'] for item in wipe['seats']['1']['items']])
        self.assertEqual(self.zone(self.bear), 'battlefield')

    def test_cada_um_confirma_so_as_proprias(self):
        ident = self.start()['wipe']
        self.act(self.c, 'wipe_confirm', {'id': ident, 'ids': [str(self.bear.id), str(self.elf.id)]})
        self.assertEqual((self.zone(self.bear), self.zone(self.elf)), ('battlefield', 'graveyard'))
        self.assertTrue(self.wipe()['seats']['2']['done'])
        self.assertEqual(self.act(self.c, 'wipe_confirm', {'id': ident, 'ids': []})['code'], 'done')
        self.assertEqual(self.act(self.d, 'wipe_confirm', {'id': ident, 'ids': []})['code'], 'gone')
        self.act(self.b, 'wipe_confirm', {'id': ident, 'ids': [str(self.bear.id)]})
        self.act(self.a, 'wipe_confirm', {'id': ident, 'ids': []})       # salvou o elfo com uma resposta
        self.assertIsNone(self.wipe())
        self.assertEqual((self.zone(self.mine), self.zone(self.god)), ('battlefield', 'battlefield'))

    def test_quem_abriu_encerra_o_ausente_e_nada_sai_dele(self):
        ident = self.start()['wipe']
        consumers._presence.setdefault(str(self.game.id), {})
        consumers._presence_seat(str(self.game.id), 0)['conns'] = 1
        self.assertEqual(self.act(self.b, 'wipe_end', {'id': ident})['code'], 'not_yours')
        self.assertTrue(self.act(self.a, 'wipe_end', {'id': ident})['success'])
        self.assertIsNone(self.wipe())
        self.assertEqual(self.zone(self.bear), 'battlefield')
        self.assertEqual(self.act(self.b, 'wipe_confirm', {'id': ident, 'ids': [str(self.bear.id)]})['code'], 'gone')

    def test_desfazer_a_confirmacao_e_a_abertura(self):
        ident = self.start()['wipe']
        self.act(self.b, 'wipe_confirm', {'id': ident, 'ids': [str(self.bear.id)]})
        self.assertTrue(self.act(self.b, 'undo')['success'])
        self.assertEqual(self.zone(self.bear), 'battlefield')
        self.assertFalse(self.wipe()['seats']['1']['done'])
        self.assertTrue(self.act(self.a, 'undo')['success'])
        self.assertIsNone(self.wipe())

    def test_carta_que_saiu_antes_de_confirmar(self):
        ident = self.start()['wipe']
        self.act(self.c, 'move_card', {'object_id': str(self.elf.id), 'zone': 'hand'})
        self.assertTrue(self.wipe()['seats']['2']['done'])
        self.assertTrue(self.act(self.c, 'wipe_confirm', {'id': ident, 'ids': [str(self.elf.id)]})['success'])
        self.assertEqual(self.zone(self.elf), 'hand')

    def test_dano_em_todas_marca_quem_sobrevive(self):
        fire = self.put(self.a, 'Fogo', 'Sorcery', 'Fogo deals 3 damage to each creature.')
        big = self.put(self.b, 'Gigante', 'Creature — Giant', power='5', toughness='5')
        ident = self.start(fire)['wipe']
        self.assertEqual(self.marked(1), {str(self.bear.id)})
        self.act(self.b, 'wipe_confirm', {'id': ident, 'ids': [str(self.bear.id)]})
        self.assertEqual(self.fresh().table_state['assist_eot']['cards'][str(big.id)]['dmg'], 3)
        self.assertEqual((self.zone(big), self.zone(self.bear)), ('battlefield', 'graveyard'))

    def test_x_modal_e_so_dos_oponentes(self):
        toxic = self.put(self.a, 'Toxico', 'Sorcery', 'All creatures get -X/-X until end of turn.')
        self.assertEqual(self.start(toxic)['code'], 'number')
        self.assertTrue(self.start(toxic, picks=[0], x=1)['success'])
        self.assertEqual(self.marked(0) | self.marked(2), {str(self.mine.id), str(self.elf.id)})
        self.act(self.a, 'wipe_end', {'id': self.wipe()['id']})
        farewell = self.put(self.a, 'Adeus', 'Sorcery', 'Choose one or more \u2014\n\u2022 Exile all artifacts.\n\u2022 Exile all creatures.')
        modes = self.act(self.a, 'wipe_options', {'source_id': str(farewell.id)})['modes']
        self.assertEqual([mode['say'] for mode in modes], ['Exilar: artefatos', 'Exilar: criaturas'])
        self.assertTrue(self.start(farewell, picks=[0, 1])['success'])
        self.assertEqual(self.marked(1), {str(self.bear.id), str(self.god.id), str(self.rock.id)})
        self.act(self.a, 'wipe_end', {'id': self.wipe()['id']})
        rift = self.put(self.a, 'Fenda', 'Instant', "Return target nonland permanent you don't control to its owner's hand.\nOverload {6}{U}")
        self.assertTrue(self.start(rift)['success'])
        self.assertNotIn('0', self.wipe()['seats'])

    def test_sacrifique_uma_cada_um_escolhe(self):
        blood = self.put(self.a, 'Sangue', 'Sorcery', 'Each player sacrifices a creature of their choice.')
        self.start(blood)
        self.assertEqual((self.wipe()['seats']['1']['pick'], self.marked(1)), (1, set()))

    DUEL = 'Each player chooses any number of creatures they control with total power 4 or less, then sacrifices all other creatures they control.'

    def test_fica_com_quatro_de_poder_e_sacrifica_o_resto(self):
        """Partida de 25/12: Destined Confrontation resolveu e ninguem perdeu nada."""
        big = self.put(self.b, 'Zuko', 'Creature — Human', power='4', toughness='3')
        duel = self.put(self.a, 'Destined Confrontation', 'Sorcery', self.DUEL)
        done = self.act(self.a, 'resolve_spell', {'object_id': str(duel.id)})
        self.assertEqual(done['resolved']['to'], 'graveyard')
        mode = self.act(self.a, 'wipe_options', {'source_id': str(duel.id)})['modes'][0]
        self.assertEqual((mode['say'], mode['loose'], mode['x']),
                         ('Cada um fica com criaturas somando até 4 de poder e sacrifica o resto', False, False))
        ident = self.start(duel)['wipe']
        wipe = self.wipe()
        self.assertEqual(set(wipe['seats']), {'1'})                    # so Bia passa de 4 de poder (2 + 6 + 4)
        self.assertEqual(wipe['seats']['1']['keep'], ['power', 4])
        items = {item['id']: item for item in wipe['seats']['1']['items']}
        self.assertEqual(items[str(self.god.id)]['p'], 6)
        self.assertTrue(items[str(self.god.id)]['on'])                 # sacrificio leva ate o indestrutivel
        self.assertLessEqual(sum(item['p'] for item in items.values() if not item['on']), 4)
        self.act(self.b, 'wipe_confirm', {'id': ident, 'ids': [str(self.god.id), str(big.id)]})   # a escolha e dela
        self.assertEqual((self.zone(self.bear), self.zone(big), self.zone(self.god)), ('battlefield', 'graveyard', 'graveyard'))

    def test_as_outras_cartas_que_guardam_e_sacrificam_o_resto(self):
        def keep(text):
            return [(item.op, item.keep, item.who) for item in P.sweeps('Carta', 'Sorcery', text)]
        for text, wanted in (
                ('Each player chooses up to two creatures they control, then sacrifices the rest. Then you create a tapped Treasure token for each creature your opponents control.', ('sacrifice', ('n', 2), 'each')),
                ('Each player chooses a creature they control. Destroy the rest.', ('destroy', ('n', 1), 'each')),
                ('Each player chooses a creature or planeswalker they control, then sacrifices the rest.', ('sacrifice', ('n', 1), 'each')),
                ('When you set this scheme in motion, each opponent chooses a creature they control, then sacrifices the rest.', ('sacrifice', ('n', 1), 'opp')),
                ('When this enchantment enters, each player chooses five lands they control and sacrifices the rest.', ('sacrifice', ('n', 5), 'each')),
                ('Each player chooses from among the permanents they control an artifact, a creature, an enchantment, and a land, then sacrifices the rest.',
                 ('sacrifice', ('kinds', ('artifact', 'creature', 'enchantment', 'land')), 'each')),
                ('When this creature enters, each player chooses an artifact, a creature, an enchantment, and a planeswalker from among the nonland permanents they control, then sacrifices the rest.',
                 ('sacrifice', ('kinds', ('artifact', 'creature', 'enchantment', 'planeswalker')), 'each'))):
            self.assertEqual(keep(text), [wanted], text)
        for text in ('Each player chooses a number of lands they control equal to the number of lands controlled by the player who controls the fewest, then sacrifices the rest.',
                     'Each player chooses from the lands they control a land of each basic land type, then sacrifices the rest.',
                     'Each player chooses a party from among creatures they control, then sacrifices the rest.'):
            self.assertEqual(keep(text), [], text)                       # nao deu para ler inteira: a tela pergunta

    def test_um_de_cada_tipo(self):
        storm = self.put(self.a, 'Cataclismo', 'Sorcery', 'Each player chooses from among the permanents they control an artifact, a creature, an enchantment, and a land, then sacrifices the rest.')
        self.assertTrue(self.start(storm)['success'])
        self.assertEqual(self.marked(1), {str(self.bear.id)})           # fica o deus e a pedra
        self.assertIn('um artefato, uma criatura, um encantamento e um terreno', self.wipe()['say'])

    def test_texto_que_o_app_nao_le_pergunta_o_que_sai(self):
        odd = self.put(self.a, 'Estranha', 'Sorcery', 'Something odd happens to the board.')
        self.assertEqual(self.act(self.a, 'wipe_options', {'source_id': str(odd.id)})['modes'], [])
        self.assertEqual(self.start(odd)['code'], 'bad')
        self.assertTrue(self.start(odd, custom={'op': 'exile', 'kinds': ['creature', 'artifact'], 'who': 'others'})['success'])
        self.assertEqual(self.marked(1), {str(self.bear.id), str(self.god.id), str(self.rock.id)})
        self.assertNotIn('0', self.wipe()['seats'])

    def test_comandante_vai_para_a_zona_de_comando(self):
        GameObject.objects.filter(id=self.bear.id).update(is_commander=True)
        self.act(self.b, 'wipe_confirm', {'id': self.start()['wipe'], 'ids': [str(self.bear.id)]})
        self.assertEqual(self.zone(self.bear), 'command')

    def test_a_mesma_magica_nao_abre_duas_vezes_e_malformados(self):
        self.start()
        self.assertEqual(self.start()['code'], 'same')
        for data in ({}, {'picks': 'x'}, {'picks': [True, 99, -1, None]}, {'custom': 3}, {'custom': {'op': 'exile', 'kinds': 'creature'}},
                     {'custom': {'op': 'explodir', 'kinds': ['creature']}}):
            self.assertFalse(self.act(self.a, 'wipe_start', data)['success'], data)
        for data in ({}, {'id': self.wipe()['id']}, {'id': self.wipe()['id'], 'ids': 'x'}, {'id': 5, 'ids': []}):
            self.assertFalse(self.act(self.b, 'wipe_confirm', data)['success'], data)
        self.assertEqual(self.start(self.bear, gp=self.a)['code'], 'source')


STUDY = 'Whenever an opponent casts a spell, you may draw a card unless that player pays {1}.'
TITHE = ('Whenever an opponent draws a card, that player may pay {2}. If the player doesn\'t, you create a Treasure token. '
         '(It\'s an artifact with "{T}, Sacrifice this artifact: Add one mana of any color.")')
SENTINEL = ('Whenever an opponent casts their first noncreature spell each turn, draw a card unless that player pays {X}, '
            "where X is Sentinel's power.")


class TaxTests(BonusBase):
    def taxes(self):
        return self.state().get('taxes') or []

    def cast(self, gp, name='Magia', kind='Sorcery'):
        spell = self.put(gp, name, kind, 'Draw a card.', zone='hand')
        self.assertTrue(self.act(gp, 'move_card', {'object_id': str(spell.id), 'zone': 'battlefield'})['success'])
        return spell

    def hand(self, gp):
        return GameObject.objects.filter(game=self.game, owner=gp, zone='hand').count()

    def test_a_pergunta_nasce_junta_as_repetidas_e_pode_compra(self):
        self.put(self.a, 'Study', 'Enchantment', STUDY)
        self.cast(self.b, 'Um')
        self.cast(self.b, 'Dois')
        self.cast(self.a, 'Minha')                       # a do proprio dono nao pergunta
        (tax,) = self.taxes()
        self.assertEqual((tax['payer'], tax['owner'], tax['cost'], tax['n'], tax['what']), (1, 0, '1', 2, ['Um', 'Dois']))
        self.assertEqual(self.hand(self.a), 0)
        result = self.act(self.b, 'tax_go', {'id': tax['id'], 'n': 2})
        self.assertTrue(result['success'], result)
        self.assertEqual((self.hand(self.a), self.taxes()), (2, []))
        self.assertNotIn('card_id', result)
        self.assertTrue(self.act(self.b, 'undo')['success'])
        self.assertEqual((self.hand(self.a), self.taxes()[0]['n']), (0, 2))

    def test_paguei_fecha_sem_efeito_e_nao_volta_com_o_desfazer(self):
        self.put(self.a, 'Study', 'Enchantment', STUDY)
        self.cast(self.b)
        self.act(self.a, 'change_life', {'target_seat': 0, 'delta': -1})
        self.act(self.b, 'tax_paid', {'id': self.taxes()[0]['id']})
        self.assertEqual((self.hand(self.a), self.taxes()), (0, []))
        self.assertTrue(self.act(self.a, 'undo')['success'])
        self.assertEqual(self.taxes(), [])

    def test_paguei_so_algumas(self):
        self.put(self.a, 'Study', 'Enchantment', STUDY)
        for name in ('Um', 'Dois', 'Tres'):
            self.cast(self.b, name)
        ident = self.taxes()[0]['id']
        self.assertEqual(self.act(self.b, 'tax_go', {'id': ident, 'n': 2})['code'], 'changed')
        self.assertTrue(self.act(self.b, 'tax_go', {'id': ident, 'n': 3, 'paid': 1})['success'])
        self.assertEqual(self.hand(self.a), 2)

    def test_desfazer_a_jogada_leva_a_pergunta(self):
        self.put(self.a, 'Study', 'Enchantment', STUDY)
        self.cast(self.b)
        self.assertTrue(self.act(self.b, 'undo')['success'])
        self.assertEqual(self.taxes(), [])

    def test_terreno_carta_posta_e_virada_nao_sao_magica(self):
        self.put(self.a, 'Study', 'Enchantment', STUDY)
        self.cast(self.b, 'Floresta', 'Land')
        for extra in ({'put': True}, {'face_down': True}):
            spell = self.put(self.b, 'Escondida', 'Creature \u2014 Elf', zone='hand', power='1', toughness='1')
            self.act(self.b, 'move_card', {'object_id': str(spell.id), 'zone': 'battlefield', **extra})
        self.assertEqual(self.taxes(), [])

    def test_tithe_na_compra_cria_tesouro_e_o_dono_resolve_pelo_ausente(self):
        self.put(self.a, 'Tithe', 'Enchantment', TITHE)
        self.act(self.b, 'draw_card')
        self.act(self.b, 'draw_card')
        (tax,) = self.taxes()
        self.assertEqual((tax['cost'], tax['n'], tax['effect']), ('2', 2, 'treasure'))
        self.assertNotIn('Carta', repr(tax))             # o nome da carta comprada nao vai na pergunta
        self.assertTrue(self.act(self.a, 'tax_go', {'id': tax['id']})['success'])
        self.assertEqual(GameObject.objects.filter(game=self.game, controller=self.a, token_name='Treasure').count(), 2)

    def test_sentinela_cobra_o_poder_e_so_a_primeira_do_turno(self):
        self.put(self.a, 'Sentinel', 'Artifact Creature \u2014 Human', SENTINEL, power='3', toughness='1')
        self.cast(self.b, 'Bicho', 'Creature \u2014 Elf')
        self.assertEqual(self.taxes(), [])
        self.cast(self.b, 'Um')
        self.cast(self.b, 'Dois')
        self.assertEqual([(tax['cost'], tax['n']) for tax in self.taxes()], [('3', 1)])

    def test_so_quem_jogou_ou_o_dono_responde(self):
        game3 = self.put(self.a, 'Study', 'Enchantment', STUDY)
        self.assertIsNotNone(game3)
        self.cast(self.b)
        ident = self.taxes()[0]['id']
        for data in ({}, {'id': 3}, {'id': 'x'}):
            self.assertEqual(self.act(self.b, 'tax_go', data)['code'], 'gone')
        self.assertTrue(self.act(self.b, 'tax_paid', {'id': ident})['success'])
        self.assertEqual(self.act(self.b, 'tax_go', {'id': ident})['code'], 'gone')
        self.assertEqual(self.hand(self.a), 0)

    def test_silenciar_fica_e_sobrevive_ao_desfazer(self):
        self.put(self.a, 'Study', 'Enchantment', STUDY)
        self.act(self.b, 'change_life', {'target_seat': 1, 'delta': -1})
        self.act(self.b, 'tax_quiet', {'name': 'Study'})
        self.act(self.b, 'undo')
        self.assertEqual(self.state()['tax_quiet'], {'1': ['Study']})
        self.cast(self.b)
        self.assertEqual(len(self.taxes()), 1)           # o dono continua podendo resolver
        self.act(self.b, 'tax_quiet', {'name': 'Study', 'on': False})
        self.assertNotIn('tax_quiet', self.state())

    def test_some_depois_de_uma_volta_da_mesa(self):
        self.put(self.a, 'Study', 'Enchantment', STUDY)
        self.cast(self.b)
        type(self.game).objects.filter(id=self.game.id).update(turn_number=3)
        self.assertEqual(self.taxes(), [])

    def test_mesa_sem_imposto_nao_faz_conta_e_falha_nao_derruba_a_jogada(self):
        from unittest import mock
        self.put(self.a, 'Study', 'Enchantment', STUDY)
        with mock.patch('realtime.imposto.note', side_effect=RuntimeError('quebrou')), self.assertLogs('realtime', 'ERROR'):
            self.cast(self.b)
        self.assertEqual(self.taxes(), [])


class BotAnswerTests(BotTableBase):
    """O bot responde na mesma jogada, com a regra que ja usa e sem olhar o que nao pode."""
    levels = ('medio',)

    def setUp(self):
        super().setUp()
        self.clear(self.me)
        self.clear(self.bot)

    def make(self, gp, name, kind, text='', zone='battlefield', power=None, toughness=None, mana=''):
        made = make_card(name, kind, mana, text)
        type(made).objects.filter(id=made.id).update(power=power, toughness=toughness)
        return GameObject.objects.create(game=self.game, card=type(made).objects.get(id=made.id), owner=gp, controller=gp, zone=zone,
                                         battlefield_row='creatures' if 'Creature' in kind else 'enchantments')

    def zone(self, obj):
        found = GameObject.objects.filter(id=obj.id).first()
        return found.zone if found else None

    def test_aplica_na_hora_e_volta_inteiro_no_desfazer(self):
        bear = self.make(self.bot, 'Urso do bot', 'Creature \u2014 Bear', power='3', toughness='3')
        swords = self.make(self.me, 'Espadas', 'Instant', SWORDS)
        life = self.life(self.bot)
        result = self.act(self.me, 'ask_send', {'op': 'exile', 'target_ids': [str(bear.id)], 'source_id': str(swords.id)})
        self.assertEqual([item['status'] for item in result['answers']], ['done'])
        self.assertEqual((self.zone(bear), self.life(self.bot)), ('exile', life + 3))
        self.assertTrue(self.act(self.me, 'undo')['success'])
        self.assertEqual((self.zone(bear), self.life(self.bot)), ('battlefield', life))

    def test_recusa_alvo_ilegal_e_indestrutivel(self):
        shy = self.make(self.bot, 'Arisco', 'Creature \u2014 Elf', 'Hexproof', power='1', toughness='1')
        god = self.make(self.bot, 'Eterno', 'Creature \u2014 God', 'Indestructible', power='5', toughness='5')
        for victim, op in ((shy, 'exile'), (god, 'destroy')):
            result = self.act(self.me, 'ask_send', {'op': op, 'target_ids': [str(victim.id)]})
            self.assertEqual([item['status'] for item in result['answers']], ['refused'])
            self.assertEqual(self.zone(victim), 'battlefield')

    def test_limpa_mesa_o_bot_confirma_sozinho(self):
        bear = self.make(self.bot, 'Urso do bot', 'Creature \u2014 Bear', power='3', toughness='3')
        mine = self.make(self.me, 'Meu elfo', 'Creature \u2014 Elf', power='1', toughness='1')
        wrath = self.make(self.me, 'Ira', 'Sorcery', 'Destroy all creatures.')
        self.assertTrue(self.act(self.me, 'wipe_start', {'source_id': str(wrath.id), 'picks': [0]})['success'])
        self.assertEqual((self.zone(bear), self.zone(mine)), ('graveyard', 'battlefield'))
        wipe = self.public()['wipes'][0]
        self.assertEqual((wipe['seats']['0']['done'], wipe['seats']['1']['done']), (False, True))

    def test_o_bot_guarda_ate_quatro_de_poder_e_perde_o_resto_na_hora(self):
        zuko = self.make(self.bot, 'Zuko', 'Creature \u2014 Human', power='4', toughness='3')
        lee = self.make(self.bot, 'Ty Lee', 'Creature \u2014 Human', power='3', toughness='2')
        duel = self.make(self.me, 'Destined Confrontation', 'Sorcery', WipeTests.DUEL)
        self.assertTrue(self.act(self.me, 'wipe_start', {'source_id': str(duel.id), 'picks': [0]})['success'])
        self.assertEqual(sorted((self.zone(zuko), self.zone(lee))), ['battlefield', 'graveyard'])
        self.assertEqual(self.zone(zuko), 'battlefield')

    def test_o_bot_paga_quando_a_mana_sobra_e_senao_deixa_comprar(self):
        self.make(self.me, 'Rhystic Study', 'Enchantment', STUDY)
        hand = lambda: GameObject.objects.filter(game=self.game, owner=self.me, zone='hand').count()   # noqa: E731
        from engine.bot.actor import Actor
        spell = self.make(self.bot, 'Magia do bot', 'Artifact', '', zone='hand', mana='{1}')
        self.assertTrue(Actor(self.game.id, self.bot).act('move_card', {'object_id': str(spell.id), 'zone': 'battlefield'})['success'])
        self.assertEqual(hand(), 1)                      # sem terreno: nao paga, o humano compra
        lands = self.lands(self.bot, 2)
        again = self.make(self.bot, 'Outra do bot', 'Artifact', '', zone='hand', mana='{1}')
        Actor(self.game.id, self.bot).act('move_card', {'object_id': str(again.id), 'zone': 'battlefield'})
        self.assertEqual(hand(), 1)
        self.assertEqual(sum(GameObject.objects.get(id=land.id).is_tapped for land in lands), 1)
        self.assertNotIn('taxes', self.public())

    def test_study_do_bot_pergunta_ao_humano_e_o_bot_compra(self):
        self.make(self.bot, 'Rhystic Study', 'Enchantment', STUDY)
        spell = self.make(self.me, 'Minha magia', 'Artifact', '', zone='hand', mana='{1}')
        self.act(self.me, 'move_card', {'object_id': str(spell.id), 'zone': 'battlefield'})
        (tax,) = self.public()['taxes']
        self.assertEqual((tax['payer'], tax['owner']), (0, 1))
        self.assertFalse([text for text in self.texts() if 'para você aplicar' in text])   # uma pergunta so
        before = GameObject.objects.filter(game=self.game, owner=self.bot, zone='hand').count()
        self.assertTrue(self.act(self.me, 'tax_go', {'id': tax['id']})['success'])
        self.assertEqual(GameObject.objects.filter(game=self.game, owner=self.bot, zone='hand').count(), before + 1)
