"""BOT (frente cerebro): gatilhos das proprias permanentes, anulacao e decisoes dos niveis.

As cartas dos testes sao reais: nome, tipo e texto Oracle copiados do banco. So o custo de mana e
trocado por um custo verde, porque a mesa de teste (tests.BotTableBase) e de Forests.
"""
import random
from unittest import mock

from django.test import SimpleTestCase

from game.models import Game, GameAction, GameObject

from . import seats, triggers, turn
from .tests import BotTableBase, make_card
from .view import read_table

T = triggers.T

# nome: (tipo, custo de teste, texto Oracle do banco, poder, resistencia)
REAL = {
    'Soul Warden': ('Creature — Human Cleric', '{G}', 'Whenever another creature enters, you gain 1 life.', '1', '1'),
    "Soul's Attendant": ('Creature — Human Cleric', '{G}', 'Whenever another creature enters, you may gain 1 life.', '1', '1'),
    'Elvish Visionary': ('Creature — Elf Shaman', '{1}{G}', 'When this creature enters, draw a card.', '1', '1'),
    'Reclamation Sage': ('Creature — Elf Shaman', '{2}{G}', 'When this creature enters, you may destroy target artifact '
                         'or enchantment.', '2', '1'),
    'Grave Titan': ('Creature — Giant', '{4}{G}{G}', 'Deathtouch\nWhenever this creature enters or attacks, create two 2/2 '
                    'black Zombie creature tokens.', '6', '6'),
    'Phyrexian Arena': ('Enchantment', '{1}{G}{G}', 'At the beginning of your upkeep, you draw a card and lose 1 life.',
                        None, None),
    "God-Pharaoh's Statue": ('Legendary Artifact', '{6}', 'Spells your opponents cast cost {2} more to cast.\n'
                             'At the beginning of your end step, each opponent loses 1 life.', None, None),
    'Tendershoot Dryad': ('Creature — Dryad', '{4}{G}', 'Ascend (If you control ten or more permanents, you get the '
                          "city's blessing for the rest of the game.)\nAt the beginning of each upkeep, create a 1/1 green "
                          "Saproling creature token.\nSaprolings you control get +2/+2 as long as you have the city's "
                          'blessing.', '2', '2'),
    'Blood Artist': ('Creature — Vampire', '{1}{G}', 'Whenever this creature or another creature dies, target player '
                     'loses 1 life and you gain 1 life.', '0', '1'),
    'Beast Whisperer': ('Creature — Elf Druid', '{2}{G}{G}', 'Whenever you cast a creature spell, draw a card.', '2', '3'),
    'Herald of War': ('Creature — Angel', '{3}{G}{G}', 'Flying\nWhenever this creature attacks, put a +1/+1 counter on it.\n'
                      'Angel spells and Human spells you cast cost {1} less to cast for each +1/+1 counter on this '
                      'creature.', '3', '3'),
    'Toski, Bearer of Secrets': ('Legendary Creature — Squirrel', '{3}{G}', "This spell can't be countered.\n"
                                 'Indestructible\nWhenever a creature you control deals combat damage to a player, draw a '
                                 'card.\nToski attacks each combat if able.', '1', '1'),
    'Rampaging Baloths': ('Creature — Beast', '{4}{G}{G}', 'Trample\nLandfall — Whenever a land you control enters, create a '
                          '4/4 green Beast creature token.', '6', '6'),
    'Rhystic Study': ('Enchantment', '{2}{G}', 'Whenever an opponent casts a spell, you may draw a card unless that player '
                      'pays {1}.', None, None),
    'Morbid Opportunist': ('Creature — Human Rogue', '{2}{G}', 'Whenever one or more other creatures die, draw a card. '
                           'This ability triggers only once each turn.', '1', '3'),
    "Garruk's Uprising": ('Enchantment', '{2}{G}', 'When this enchantment enters, if you control a creature with power 4 or '
                          'greater, draw a card.\nCreatures you control have trample.\nWhenever a creature you control with '
                          'power 4 or greater enters, draw a card.', None, None),
    'Ripjaw Raptor': ('Creature — Dinosaur', '{2}{G}{G}', 'Enrage — Whenever this creature is dealt damage, draw a card.',
                      '4', '5'),
    'Goldvein Pick': ('Artifact — Equipment', '{2}', 'Equipped creature gets +1/+1.\nWhenever equipped creature deals combat '
                      'damage to a player, create a Treasure token.\nEquip {1}', None, None),
    'Sheoldred, the Apocalypse': ('Legendary Creature — Phyrexian Praetor', '{2}{G}{G}', 'Deathtouch\nWhenever you draw a '
                                  'card, you gain 2 life.\nWhenever an opponent draws a card, they lose 2 life.', '4', '5'),
    'Smothering Tithe': ('Enchantment', '{3}{G}', "Whenever an opponent draws a card, that player may pay {2}. If the player "
                         "doesn't, you create a Treasure token. (It's an artifact with \"{T}, Sacrifice this token: Add one mana of "
                         'any color.")', None, None),
    'Carta sem leitura': ('Enchantment', '{3}{G}', 'Whenever an opponent draws a card, you venture into the unknown.', None, None),
    'Murder': ('Instant', '{1}{G}{G}', 'Destroy target creature.', None, None),
    'Dragon Fodder': ('Sorcery', '{1}{G}', 'Create two 1/1 red Goblin creature tokens.', None, None),
    'Grizzly Bears': ('Creature — Bear', '{1}{G}', '', '2', '2'),
    'Craw Wurm': ('Creature — Wurm', '{4}{G}{G}', '', '6', '4'),
}


def real(name):
    type_line, cost, text, power, toughness = REAL[name]
    return make_card(name, type_line, cost, text, power, toughness)


def ready_of(name):
    type_line, _, text, _, _ = REAL[name]
    return triggers.read(name, type_line, text)


# ================================================================ leitura
class TriggerReadingTests(SimpleTestCase):
    def test_outra_criatura_entra(self):
        (ready,) = ready_of('Soul Warden')
        self.assertEqual(ready.trigger.event, T.ENTERS)
        self.assertEqual([(effect.kind, effect.amount) for effect in ready.effects], [('gain', 1)])
        self.assertFalse(ready.optional)

    def test_you_may_com_e_sem_sujeito(self):
        (ready,) = ready_of("Soul's Attendant")
        self.assertTrue(ready.optional)
        self.assertEqual([(effect.kind, effect.amount, effect.optional) for effect in ready.effects], [('gain', 1, True)])
        (sage,) = ready_of('Reclamation Sage')
        self.assertTrue(sage.optional and sage.plain_etb)
        self.assertEqual(sage.effects[0].kind, 'remove')

    def test_entra_ou_ataca_sao_dois_gatilhos_e_nenhum_e_o_etb_simples(self):
        found = ready_of('Grave Titan')
        self.assertEqual(sorted(ready.trigger.event for ready in found), [T.ATTACKS_SELF, T.ENTERS_SELF])
        self.assertTrue(all(ready.effects and not ready.plain_etb for ready in found))

    def test_dano_de_combate_e_dano_recebido_sao_lidos_aqui(self):
        toski = [ready for ready in ready_of('Toski, Bearer of Secrets') if ready.effects]
        self.assertEqual([ready.trigger.event for ready in toski], [triggers.COMBAT_DAMAGE_ANY])
        (raptor,) = ready_of('Ripjaw Raptor')
        self.assertEqual((raptor.trigger.event, raptor.effects[0].kind), (triggers.DEALT_DAMAGE, 'draw'))
        pick = [ready for ready in ready_of('Goldvein Pick')]
        self.assertEqual([(ready.trigger.event, ready.effects[0].kind) for ready in pick],
                         [(triggers.COMBAT_DAMAGE_HOST, 'tokens')])

    def test_uma_vez_por_turno_e_condicao_de_poder(self):
        (opportunist,) = ready_of('Morbid Opportunist')
        self.assertEqual((opportunist.turn_limit, opportunist.trigger.once, opportunist.effects[0].kind), (1, True, 'draw'))
        uprising = {ready.trigger.event: ready for ready in ready_of("Garruk's Uprising")}
        self.assertEqual(uprising[T.ENTERS].qualifier, ('power', 4, 'greater'))
        self.assertTrue(uprising[T.ENTERS].effects)
        # "if you control a creature with power 4 or greater": a condicao vai junto do efeito
        draw = uprising[T.ENTERS_SELF].effects[0]
        self.assertEqual((draw.kind, draw.need[0].power_min), ('draw', 4))

    def test_it_e_a_propria_criatura_so_onde_e_certo(self):
        herald = [ready for ready in ready_of('Herald of War') if ready.trigger.event == T.ATTACKS_SELF]
        self.assertEqual([(ready.it, ready.effects[0].kind, ready.effects[0].on) for ready in herald],
                         [('self', 'counters', 'self')])
        odd = triggers.read('Carta de teste', 'Enchantment', 'Whenever a creature dies, put a +1/+1 counter on it.')
        self.assertEqual(odd[0].effects, ())                # "it" e a criatura que morreu: nada a fazer com ela
        other = triggers.read('Carta de teste', 'Enchantment', 'Whenever a creature you control enters, put a +1/+1 counter on it.')
        self.assertEqual((other[0].it, other[0].effects[0].on), ('subject', 'self'))    # a que entrou, nao a carta de teste
        aimed = triggers.read('Carta de teste', 'Creature — Elf', 'When this creature enters, destroy target artifact. '
                              'Put a +1/+1 counter on it.')
        # faz a parte principal; o marcador no alvo destruido fica de fora, e escrito
        self.assertEqual(([effect.kind for effect in aimed[0].effects], aimed[0].part), (['remove'], 'Put a +1/+1 counter on it'))

    def test_efeito_nao_lido_inteiro_nao_e_aplicado(self):
        (study,) = ready_of('Rhystic Study')
        self.assertEqual(study.effects, ())
        self.assertTrue(study.why)
        sheoldred = {ready.trigger.scope: ready for ready in ready_of('Sheoldred, the Apocalypse')}
        self.assertEqual(sheoldred[T.YOU].effects[0].kind, 'gain')
        self.assertEqual([(effect.kind, effect.amount, effect.who) for effect in sheoldred[T.OPPONENTS].effects],
                         [('hurt', 2, 'event')])                    # "they": quem comprou

    def test_magica_nao_tem_gatilho_de_campo(self):
        self.assertEqual(triggers.read('Murder', 'Instant', 'Destroy target creature.'), ())


# ================================================================ na mesa
class TriggerTableTests(BotTableBase):
    levels = ('medio',)

    def setUp(self):
        super().setUp()
        self.clear(self.bot)
        self.clear(self.me)

    def own(self, gp, name, zone='battlefield', **extra):
        return GameObject.objects.create(game=self.game, owner=gp, controller=gp, zone=zone, card=real(name), **extra)

    def hand(self, gp=None):
        return GameObject.objects.filter(game=self.game, owner=gp or self.bot, zone='hand').count()

    def said(self):
        return self.texts(data__bot=True)

    def triggered(self, applied=True):
        return list(GameAction.objects.filter(game=self.game, data__trigger__applied=applied).order_by(
            'timestamp').values_list('display_text', flat=True))

    def test_criatura_que_entra_dispara_a_permanente_do_bot(self):
        self.own(self.bot, 'Soul Warden')
        self.lands(self.bot, 2)
        self.own(self.bot, 'Grizzly Bears', 'hand')
        self.turn_of(self.bot)
        self.run_bot()
        self.assertEqual(self.life(self.bot), 41)
        self.assertEqual(self.triggered(), ['Bot Médio: gatilho de Soul Warden (entrou Grizzly Bears): ganhou 1 de vida'])
        row = GameAction.objects.get(game=self.game, data__trigger__applied=True)
        self.assertEqual((row.data['card'], row.data['seat'], row.data['trigger']['event']), ('Soul Warden', 1, 'enters'))

    def test_etb_da_carta_conjurada_nao_e_aplicado_duas_vezes(self):
        self.lands(self.bot, 2)
        self.own(self.bot, 'Elvish Visionary', 'hand')
        self.turn_of(self.bot)
        before = GameObject.objects.filter(game=self.game, owner=self.bot, zone='library').count()
        self.run_bot()
        # a compra do turno + a do Elvish Visionary, e so
        self.assertEqual(GameObject.objects.filter(game=self.game, owner=self.bot, zone='library').count(), before - 2)
        self.assertEqual(self.triggered(), [])

    def test_manutencao_uma_vez_por_turno(self):
        self.own(self.bot, 'Phyrexian Arena')
        self.turn_of(self.bot)
        before = GameObject.objects.filter(game=self.game, owner=self.bot, zone='library').count()
        self.run_bot()
        self.assertEqual(self.life(self.bot), 39)
        self.assertEqual(GameObject.objects.filter(game=self.game, owner=self.bot, zone='library').count(), before - 2)
        self.assertEqual(self.triggered(), ['Bot Médio: gatilho de Phyrexian Arena (manutenção): comprou 1 carta; '
                                            'perdeu 1 de vida'])

    def test_etapa_final_e_manutencao_de_cada_jogador(self):
        self.own(self.bot, "God-Pharaoh's Statue")
        self.own(self.bot, 'Tendershoot Dryad', is_tapped=True)
        self.turn_of(self.bot)
        self.run_bot()
        self.assertEqual(self.life(self.me), 39)
        tokens = GameObject.objects.filter(game=self.game, controller=self.bot, is_token=True, token_name='Saproling')
        # um na manutencao do bot, outro quando a vez chegou ao humano ("each upkeep")
        self.assertEqual(tokens.count(), 2)
        said = self.triggered()
        self.assertIn("Bot Médio: gatilho de God-Pharaoh's Statue (etapa final): cada oponente perdeu 1 de vida", said)
        self.assertIn('Bot Médio: gatilho de Tendershoot Dryad (manutenção de %s): criou 1/1 Saproling' % self.human.nickname,
                      said)

    def test_morte_por_remocao_dispara_e_o_alvo_e_do_cerebro(self):
        self.own(self.bot, 'Blood Artist')
        self.lands(self.bot, 3)
        self.own(self.bot, 'Murder', 'hand')
        wurm = self.own(self.me, 'Craw Wurm')
        self.turn_of(self.bot)
        self.run_bot()
        self.assertEqual(self.zone(wurm), 'graveyard')
        self.assertEqual((self.life(self.me), self.life(self.bot)), (39, 41))
        self.assertTrue(any('gatilho de Blood Artist (morreu Craw Wurm): tirou 1 de vida de %s; ganhou 1 de vida'
                            % self.human.nickname in text for text in self.triggered()), self.said())

    def test_conjurar_criatura_compra_carta(self):
        self.own(self.bot, 'Beast Whisperer', is_tapped=True)
        self.lands(self.bot, 2)
        self.own(self.bot, 'Grizzly Bears', 'hand')
        self.turn_of(self.bot)
        before = GameObject.objects.filter(game=self.game, owner=self.bot, zone='library').count()
        self.run_bot()
        self.assertEqual(GameObject.objects.filter(game=self.game, owner=self.bot, zone='library').count(), before - 2)
        self.assertEqual(self.triggered(), ['Bot Médio: gatilho de Beast Whisperer (conjurou Grizzly Bears): comprou 1 carta'])

    def test_a_propria_conjuracao_nao_dispara_quem_ainda_nao_estava_no_campo(self):
        self.lands(self.bot, 4)
        self.own(self.bot, 'Beast Whisperer', 'hand')
        self.turn_of(self.bot)
        self.run_bot()
        self.assertTrue(any('conjurou Beast Whisperer' in text for text in self.said()), self.said())
        self.assertEqual(self.triggered(), [])

    def test_terreno_que_entra_dispara_landfall(self):
        self.own(self.bot, 'Rampaging Baloths', is_tapped=True)
        self.put(self.bot, 'Forest', 'hand')
        self.turn_of(self.bot)
        self.run_bot()
        beasts = GameObject.objects.filter(game=self.game, controller=self.bot, is_token=True, token_name='Beast')
        self.assertEqual([(token.token_power, token.token_toughness) for token in beasts], [('4', '4')])

    def test_ataque_poe_o_marcador_antes_da_conta(self):
        herald = self.own(self.bot, 'Herald of War')
        self.turn_of(self.bot)
        self.assertEqual(self.run_bot()[-1], 'wait')
        combat = self.state()['combat']
        self.assertEqual([(unit['name'], unit['power']) for unit in combat['attackers']], [('Herald of War', 4)])
        self.assertEqual(GameObject.objects.get(id=herald.id).counters.get('+1/+1'), 1)

    def test_dano_de_combate_no_humano_compra_e_volta_com_o_desfazer(self):
        self.own(self.bot, 'Toski, Bearer of Secrets', is_tapped=True)
        bears = self.own(self.bot, 'Grizzly Bears')
        self.turn_of(self.bot)
        self.assertEqual(self.run_bot()[-1], 'wait')
        hand = self.hand()
        combat = self.state()['combat']
        self.assertEqual([unit['id'] for unit in combat['attackers']], [str(bears.id)])
        done = self.act(self.me, 'bot_block', {'combat_id': combat['id'], 'blocks': {}})
        self.assertTrue(done['success'], done)
        self.assertEqual(self.life(self.me), 38)
        self.assertEqual(self.hand(), hand + 1)
        self.assertEqual(self.triggered(), ['Bot Médio: gatilho de Toski, Bearer of Secrets (dano de combate em %s): '
                                            'comprou 1 carta' % self.human.nickname])
        self.assertTrue(self.act(self.me, 'undo')['success'])
        self.assertEqual((self.life(self.me), self.hand()), (40, hand))

    def test_gatilho_que_o_bot_nao_le_fica_para_o_humano_uma_vez_por_turno(self):
        self.own(self.bot, 'Rhystic Study')
        self.own(self.bot, 'Sheoldred, the Apocalypse', is_tapped=True)
        self.own(self.bot, 'Smothering Tithe')
        self.own(self.bot, 'Carta sem leitura')
        self.turn_of(self.bot)
        self.run_bot()
        # a compra do proprio bot: Sheoldred aplica (ganha 2); nada da Rhystic Study (ninguem conjurou)
        self.assertEqual(self.life(self.bot), 42)
        self.assertEqual(self.triggered(False), [])
        # o humano compra duas cartas: Sheoldred tira 2 de vida por carta; o "pode pagar {2}" do Tithe
        # vira a pergunta da mesa (PEDIDOS) e a frase que o bot nao le fica para ele, numa linha so
        Game.objects.filter(id=self.game.id).update(active_player_seat=0)
        for _ in range(2):
            self.assertTrue(self.act(self.me, 'draw_card')['success'])
        left = GameAction.objects.filter(game=self.game, data__trigger__applied=False)
        self.assertEqual([row.display_text for row in left],
                         ['Bot Médio: gatilho para você aplicar (%s comprou carta): Carta sem leitura'
                          % self.human.nickname])
        self.assertEqual(left[0].data['todo'],
                         ['Bot Médio: Carta sem leitura — Whenever an opponent draws a card, you venture into the unknown.'])
        taxes = Game.objects.get(id=self.game.id).table_state['pedidos']['tax']
        self.assertEqual([(item['src']['name'], item['n']) for item in taxes], [('Smothering Tithe', 2)])
        self.assertEqual(self.life(self.me), 36)

    def test_condicao_de_poder_e_conferida_na_carta_que_entrou(self):
        self.own(self.bot, "Garruk's Uprising")
        self.lands(self.bot, 8)
        self.own(self.bot, 'Grizzly Bears', 'hand')
        self.own(self.bot, 'Craw Wurm', 'hand')
        self.turn_of(self.bot)
        self.run_bot()
        self.assertEqual(self.triggered(), ["Bot Médio: gatilho de Garruk's Uprising (entrou Craw Wurm): comprou 1 carta"])

    def test_limite_por_turno_para_o_laco(self):
        self.own(self.bot, 'Soul Warden')
        self.lands(self.bot, 2)
        self.own(self.bot, 'Dragon Fodder', 'hand')
        self.turn_of(self.bot)
        with mock.patch.object(triggers, 'MAX_PER_TRIGGER', 1):
            self.run_bot()
        self.assertEqual(self.life(self.bot), 41)        # duas fichas, um gatilho so
        self.assertTrue(any('gatilhos demais neste turno (Soul Warden)' in text for text in self.said()), self.said())

    def test_bots_pausados_nao_aplicam_gatilho(self):
        self.own(self.bot, 'Soul Warden')
        seats.change(self.game.id, lambda state: state.update(started=True, paused=True))
        watch = triggers.open_watch(self.game.id)
        try:
            self.own(self.me, 'Grizzly Bears')
            self.assertEqual(triggers.flush(self.game.id), 0)
        finally:
            triggers.close_watch(watch)
        self.assertEqual(self.life(self.bot), 40)

    def test_ficha_do_humano_que_morre_dispara_e_a_que_volta_para_a_mao_nao(self):
        self.own(self.bot, 'Blood Artist')
        Game.objects.filter(id=self.game.id).update(active_player_seat=0)
        seats.change(self.game.id, lambda state: state.update(started=True))
        made = self.act(self.me, 'create_token', {'token_name': 'Goblin', 'token_type': 'Creature — Goblin',
                                                  'token_power': '1', 'token_toughness': '1', 'count': 2})
        first, second = made['token_ids']
        self.assertTrue(self.act(self.me, 'move_card', {'object_id': first, 'zone': 'graveyard'})['success'])
        self.assertEqual((self.life(self.me), self.life(self.bot)), (39, 41))
        self.assertTrue(self.act(self.me, 'move_card', {'object_id': second, 'zone': 'hand'})['success'])
        self.assertEqual((self.life(self.me), self.life(self.bot)), (39, 41))
        self.assertEqual(len(self.triggered()), 1)
        # o desfazer do humano volta a ficha e o que o gatilho fez
        self.assertTrue(self.act(self.me, 'undo')['success'])
        self.assertTrue(self.act(self.me, 'undo')['success'])
        self.assertEqual((self.life(self.me), self.life(self.bot)), (40, 40))

    def test_carta_do_humano_que_entra_dispara_a_permanente_do_bot(self):
        self.own(self.bot, 'Soul Warden')
        Game.objects.filter(id=self.game.id).update(active_player_seat=0)
        seats.change(self.game.id, lambda state: state.update(started=True))
        bears = self.own(self.me, 'Grizzly Bears', 'hand')
        self.assertTrue(self.act(self.me, 'move_card', {'object_id': str(bears.id), 'zone': 'battlefield'})['success'])
        self.assertEqual(self.life(self.bot), 41)
        self.assertEqual(self.triggered(), ['Bot Médio: gatilho de Soul Warden (entrou Grizzly Bears): ganhou 1 de vida'])
        self.assertTrue(self.act(self.me, 'undo')['success'])
        self.assertEqual((self.life(self.bot), self.zone(bears)), (40, 'hand'))

    def test_partida_sem_bot_nao_passa_pelo_desvio(self):
        from realtime import consumers
        table = dict(self.fresh_game().table_state or {})
        table.pop('bot', None)
        Game.objects.filter(id=self.game.id).update(table_state=table)
        bears = self.own(self.me, 'Grizzly Bears', 'hand')
        held = consumers.bot_before_action(self.consumer(self.me), 'move_card',
                                           {'object_id': str(bears.id), 'zone': 'battlefield'})
        self.assertIsNone(held)


# ================================================================ anulacao
COUNTERS = {
    'Counterspell': ('Instant', '{G}{G}', 'Counter target spell.'),
    'Negate': ('Instant', '{1}{G}', 'Counter target noncreature spell.'),
    'Swan Song': ('Instant', '{G}', 'Counter target enchantment, instant, or sorcery spell. Its controller creates a 2/2 '
                  'blue Bird creature token with flying.'),
    'Remand': ('Instant', '{1}{G}', "Counter target spell. If that spell is countered this way, put it into its owner's "
               "hand instead of into that player's graveyard.\nDraw a card."),
    'Mana Tithe': ('Instant', '{G}', 'Counter target spell unless its controller pays {1}.'),
    'Wash Away': ('Instant', '{G}', 'Cleave {1}{U}{U} (You may cast this spell for its cleave cost. If you do, remove the '
                  "words in square brackets.)\nCounter target spell [that wasn't cast from its owner's hand]."),
    'Force of Negation': ('Instant', '{1}{G}{G}', "If it's not your turn, you may exile a blue card from your hand rather "
                          "than pay this spell's mana cost.\nCounter target noncreature spell. If that spell is "
                          "countered this way, exile it instead of putting it into its owner's graveyard."),
    "Dovin's Veto": ('Instant', '{G}{G}', "This spell can't be countered.\nCounter target noncreature spell."),
    'Disdainful Stroke': ('Instant', '{1}{G}', 'Counter target spell with mana value 4 or greater.'),
    'Mana Drain': ('Instant', '{G}{G}', 'Counter target spell. At the beginning of your next main phase, add an amount of '
                   "{C} equal to that spell's mana value."),
    'Arcane Denial': ('Instant', '{1}{G}', "Counter target spell. Its controller may draw up to two cards at the beginning "
                      "of the next turn's upkeep.\nYou draw a card at the beginning of the next turn's upkeep."),
    'Cryptic Command': ('Instant', '{1}{G}{G}{G}', "Choose two —\n• Counter target spell.\n• Return target permanent to "
                        "its owner's hand.\n• Tap all creatures your opponents control.\n• Draw a card."),
    'Flusterstorm': ('Instant', '{G}', 'Counter target instant or sorcery spell unless its controller pays {1}.\nStorm '
                     '(When you cast this spell, copy it for each spell cast before it this turn. You may choose new '
                     'targets for the copies.)'),
    'Stifle': ('Instant', '{G}', 'Counter target activated or triggered ability. (Mana abilities can\'t be targeted.)'),
}
OTHERS = {
    "Gaea's Herald": ('Creature — Elf', '{1}{G}', "Creature spells can't be countered.", '1', '1'),
    'Carnage Tyrant': ('Creature — Dinosaur', '{4}{G}{G}', "This spell can't be countered.\nTrample, hexproof", '7', '6'),
    'Rhystic Study': REAL['Rhystic Study'],
    'Day of Judgment': ('Sorcery', '{2}{G}{G}', 'Destroy all creatures.', None, None),
}


def counter_card(name):
    type_line, cost, text = COUNTERS[name]
    return make_card(name, type_line, cost, text)


def other_card(name):
    type_line, cost, text, power, toughness = OTHERS[name]
    return make_card(name, type_line, cost, text, power, toughness)


class CounterReadingTests(SimpleTestCase):
    def read(self, name):
        from . import instant
        type_line, _, text = COUNTERS[name]
        return instant.read_counter(name, type_line, text)

    def test_anulacoes_lidas_por_inteiro(self):
        plain = self.read('Counterspell')
        self.assertEqual((plain.types, plain.non, plain.tax, plain.to, plain.gifts, plain.after),
                         (frozenset(), frozenset(), 0, 'graveyard', (), ()))
        self.assertEqual(self.read('Negate').non, frozenset(['creature']))
        song = self.read('Swan Song')
        self.assertEqual(song.types, frozenset(['enchantment', 'instant', 'sorcery']))
        self.assertEqual([(kind, what['name'], what['count']) for kind, what in song.gifts], [('tokens', 'Bird', 1)])
        remand = self.read('Remand')
        self.assertEqual((remand.to, [(effect.kind, effect.amount) for effect in remand.after]), ('hand', [('draw', 1)]))
        self.assertEqual(self.read('Mana Tithe').tax, 1)
        self.assertTrue(self.read('Wash Away').not_from_hand)
        force = self.read('Force of Negation')
        self.assertEqual((force.non, force.to), (frozenset(['creature']), 'exile'))
        self.assertEqual(self.read("Dovin's Veto").non, frozenset(['creature']))
        self.assertEqual(self.read('Disdainful Stroke').mv_min, 4)

    def test_o_que_nao_e_lido_inteiro_nao_e_usado(self):
        for name in ('Cryptic Command', 'Stifle'):
            self.assertIsNone(self.read(name), name)

    def test_anula_e_deixa_o_resto_a_vista(self):
        for name, rest in (('Mana Drain', 1), ('Flusterstorm', 1), ('Arcane Denial', 0)):
            self.assertEqual(len(self.read(name).left), rest, name)       # o que ele nao faz fica escrito
        self.assertEqual(self.read('Arcane Denial').gifts, (('draw', 2),))

    def test_quem_a_anulacao_pode_mirar(self):
        from . import instant
        from .cards import read
        wurm = read('Craw Wurm', 'Creature — Wurm', '', '{4}{G}{G}', 6, '6', '4', 'G')
        study = read('Rhystic Study', 'Enchantment', OTHERS['Rhystic Study'][2], '{2}{U}', 3, None, None, 'U')
        self.assertTrue(instant.fits(self.read('Counterspell'), wurm, 'G', 'hand'))
        self.assertFalse(instant.fits(self.read('Negate'), wurm, 'G', 'hand'))
        self.assertTrue(instant.fits(self.read('Negate'), study, 'U', 'hand'))
        self.assertFalse(instant.fits(self.read('Swan Song'), wurm, 'G', 'hand'))
        self.assertTrue(instant.fits(self.read('Swan Song'), study, 'U', 'hand'))
        self.assertFalse(instant.fits(self.read('Wash Away'), wurm, 'G', 'hand'))
        self.assertTrue(instant.fits(self.read('Wash Away'), wurm, 'G', 'command'))
        self.assertTrue(instant.fits(self.read('Disdainful Stroke'), wurm, 'G', 'hand'))
        self.assertFalse(instant.fits(self.read('Disdainful Stroke'), study, 'U', 'hand'))


class CounterTableTests(BotTableBase):
    levels = ('hard',)

    def setUp(self):
        super().setUp()
        self.clear(self.bot)
        self.clear(self.me)
        Game.objects.filter(id=self.game.id).update(active_player_seat=0, turn_number=4, current_phase='main1')
        seats.change(self.game.id, lambda state: state.update(started=True))

    def give(self, gp, card, zone='hand', **extra):
        return GameObject.objects.create(game=self.game, owner=gp, controller=gp, zone=zone, card=card, **extra)

    def cast(self, obj):
        done = self.act(self.me, 'move_card', {'object_id': str(obj.id), 'zone': 'battlefield'})
        self.assertTrue(done['success'], done)
        return self.zone(obj)

    def countered(self):
        return list(GameAction.objects.filter(game=self.game, data__counter__isnull=False).order_by('timestamp'))

    def free_lands(self, gp):
        return GameObject.objects.filter(game=self.game, controller=gp, zone='battlefield', card__name='Forest',
                                         is_tapped=False).count()

    def test_hard_anula_a_carta_que_decide_e_o_desfazer_volta_tudo(self):
        spell = self.give(self.bot, counter_card('Counterspell'))
        self.lands(self.bot, 3)
        wurm = self.give(self.me, real('Craw Wurm'))
        self.assertEqual(self.cast(wurm), 'graveyard')
        self.assertEqual((self.zone(spell), self.free_lands(self.bot)), ('graveyard', 1))
        (row,) = self.countered()
        self.assertEqual(row.display_text, 'Bot Hard anulou Craw Wurm (de %s) com Counterspell por {G}{G}: a carta foi '
                                           'para o cemitério' % self.human.nickname)
        self.assertEqual(row.data['counter'], {
            'by': 1, 'with': 'Counterspell', 'spell': 'Craw Wurm', 'spell_id': str(wurm.id),
            'spell_image': row.data['counter']['spell_image'], 'spell_seat': 0, 'to': 'graveyard'})
        feed = self.public()['bot']['feed'][0]
        self.assertEqual((feed['counter']['spell'], feed['card']), ('Craw Wurm', 'Counterspell'))
        self.assertTrue(self.public()['bot']['counter'])
        self.assertTrue(self.act(self.me, 'undo')['success'])
        self.assertEqual((self.zone(wurm), self.zone(spell), self.free_lands(self.bot)), ('hand', 'hand', 3))

    def test_carta_pequena_passa(self):
        self.give(self.bot, counter_card('Counterspell'))
        self.lands(self.bot, 3)
        self.assertEqual(self.cast(self.give(self.me, real('Grizzly Bears'))), 'battlefield')
        self.assertEqual(self.countered(), [])

    def test_sem_mana_aberta_nao_anula(self):
        self.give(self.bot, counter_card('Counterspell'))
        self.lands(self.bot, 1)
        self.lands(self.bot, 3, tapped=True)
        self.assertEqual(self.cast(self.give(self.me, real('Craw Wurm'))), 'battlefield')

    def test_nunca_anula_o_que_nao_pode_ser_anulado(self):
        self.give(self.bot, counter_card('Counterspell'))
        self.lands(self.bot, 3)
        self.assertEqual(self.cast(self.give(self.me, other_card('Carnage Tyrant'))), 'battlefield')
        # uma permanente do humano protege as criaturas dele
        self.give(self.me, other_card("Gaea's Herald"), 'battlefield')
        self.assertEqual(self.cast(self.give(self.me, real('Craw Wurm'))), 'battlefield')
        self.assertEqual(self.countered(), [])

    def test_carnage_tyrant_ja_no_campo_nao_protege_as_outras(self):
        self.give(self.bot, counter_card('Counterspell'))
        self.lands(self.bot, 3)
        self.give(self.me, other_card('Carnage Tyrant'), 'battlefield')
        self.assertEqual(self.cast(self.give(self.me, real('Craw Wurm'))), 'graveyard')

    def test_opcao_desligada_pausa_e_partida_sem_bot(self):
        self.give(self.bot, counter_card('Counterspell'))
        self.lands(self.bot, 3)
        off = self.act(self.me, 'bot_control', {'op': 'counter', 'on': False})
        self.assertTrue(off['success'], off)
        self.assertFalse(self.public()['bot']['counter'])
        self.assertEqual(self.cast(self.give(self.me, real('Craw Wurm'))), 'battlefield')
        self.assertTrue(self.act(self.me, 'bot_control', {'op': 'counter', 'on': True})['success'])
        self.assertTrue(self.act(self.me, 'bot_control', {'op': 'pause'})['success'])
        self.assertEqual(self.cast(self.give(self.me, real('Craw Wurm'))), 'battlefield')
        self.assertEqual(self.countered(), [])

    def test_descartar_e_terreno_nao_sao_magica(self):
        self.give(self.bot, counter_card('Counterspell'))
        self.lands(self.bot, 3)
        wurm = self.give(self.me, real('Craw Wurm'))
        self.assertTrue(self.act(self.me, 'move_card', {'object_id': str(wurm.id), 'zone': 'graveyard'})['success'])
        forest = self.put(self.me, 'Forest', 'hand')
        self.assertEqual(self.cast(forest), 'battlefield')
        self.assertEqual((self.countered(), self.free_lands(self.bot)), ([], 3))

    def test_negate_so_no_que_nao_e_criatura(self):
        self.give(self.bot, counter_card('Negate'))
        self.lands(self.bot, 4)
        self.assertEqual(self.cast(self.give(self.me, real('Craw Wurm'))), 'battlefield')
        # a estatua ja esta no campo quando o bot responde: o Negate dele custa {2} a mais, e o Auto-Pay cobra
        self.assertEqual(self.cast(self.give(self.me, real("God-Pharaoh's Statue"))), 'graveyard')
        self.assertEqual(self.free_lands(self.bot), 0)

    def test_imposto_so_quando_o_dono_nao_tem_como_pagar(self):
        self.give(self.bot, counter_card('Mana Tithe'))
        self.lands(self.bot, 1)
        land = self.lands(self.me, 1)[0]
        self.assertEqual(self.cast(self.give(self.me, real('Craw Wurm'))), 'battlefield')
        GameObject.objects.filter(id=land.id).update(is_tapped=True)
        self.assertEqual(self.cast(self.give(self.me, real('Craw Wurm'))), 'graveyard')

    def test_comandante_anulado_volta_para_a_zona_de_comando(self):
        self.give(self.bot, counter_card('Wash Away'))
        self.lands(self.bot, 1)
        commander = GameObject.objects.get(game=self.game, owner=self.me, is_commander=True)
        GameObject.objects.filter(id=commander.id).update(zone='command')
        self.assertEqual(self.cast(self.give(self.me, real('Craw Wurm'))), 'battlefield')      # veio da mao
        self.assertEqual(self.cast(commander), 'command')
        self.assertIn('a carta foi para a zona de comando', self.countered()[0].display_text)

    def test_swan_song_da_o_passaro_e_remand_devolve_e_compra(self):
        self.give(self.bot, counter_card('Swan Song'))
        self.give(self.bot, counter_card('Remand'))
        self.lands(self.bot, 3)
        wipe = self.give(self.me, other_card('Day of Judgment'))
        for name in ('Craw Wurm', 'Craw Wurm'):
            self.give(self.bot, real(name), 'battlefield')
        self.assertEqual(self.cast(wipe), 'graveyard')
        birds = GameObject.objects.filter(game=self.game, controller=self.me, is_token=True, token_name='Bird')
        self.assertEqual([(bird.token_power, bird.token_toughness) for bird in birds], [('2', '2')])
        self.assertIn('%s criou' % self.human.nickname, self.countered()[0].display_text)
        hand = GameObject.objects.filter(game=self.game, owner=self.bot, zone='hand').count()
        second = self.give(self.me, other_card('Day of Judgment'))
        self.assertEqual(self.cast(second), 'hand')
        self.assertEqual(GameObject.objects.filter(game=self.game, owner=self.bot, zone='hand').count(), hand)   # -1 +1
        self.assertIn('a carta foi para a mão do dono; comprou 1 carta', self.countered()[1].display_text)

    def test_a_anulacao_e_a_ultima_linha_e_a_carta_anulada_nao_entrou(self):
        self.give(self.bot, counter_card('Counterspell'))
        self.lands(self.bot, 3)
        self.give(self.bot, real('Soul Warden'), 'battlefield')
        self.give(self.bot, real('Rhystic Study'), 'battlefield')
        wurm = self.give(self.me, real('Craw Wurm'))
        self.assertEqual(self.cast(wurm), 'graveyard')
        feed = self.public()['bot']['feed']
        self.assertTrue(feed[0]['counter'], feed[:3])
        # PEDIDOS: o Rhystic Study do bot nao vira linha "para voce aplicar"; vira a pergunta "pagou?" na mesa
        self.assertFalse([item for item in feed if item.get('card') == 'Rhystic Study'], feed[:3])
        taxes = Game.objects.get(id=self.game.id).table_state['pedidos']['tax']
        self.assertEqual([item['src']['name'] for item in taxes], ['Rhystic Study'])
        self.assertEqual(self.life(self.bot), 40)       # Soul Warden: a carta anulada nao chegou a entrar
        # desfeita a jogada, a pendencia e a anulacao saem do feed; o comando do humano fica
        self.assertTrue(self.act(self.me, 'bot_control', {'op': 'counter', 'on': False})['success'])
        self.assertTrue(self.act(self.me, 'undo')['success'])
        self.assertEqual([item['control'] for item in self.public()['bot']['feed']], ['counter'])

    def test_medio_e_noob_nao_anulam(self):
        from .brains import brain_for
        for level in ('noob', 'medio'):
            self.assertIsNone(brain_for(level).wants_counter(None, None, 0, False, [object()]))


class CounterBetweenBotsTests(BotTableBase):
    levels = ('medio', 'hard')

    def setUp(self):
        super().setUp()
        self.hard = self.seat(2)
        for gp in (self.me, self.bot, self.hard):
            self.clear(gp)

    def test_hard_anula_a_criatura_do_outro_bot(self):
        spell = GameObject.objects.create(game=self.game, owner=self.hard, controller=self.hard, zone='hand',
                                          card=counter_card('Counterspell'))
        self.lands(self.hard, 2)
        self.lands(self.bot, 6)
        wurm = GameObject.objects.create(game=self.game, owner=self.bot, controller=self.bot, zone='hand',
                                         card=real('Craw Wurm'))
        self.turn_of(self.bot)
        self.run_bot()
        self.assertEqual((self.zone(wurm), self.zone(spell)), ('graveyard', 'graveyard'))
        texts = self.texts(data__bot=True)
        self.assertTrue(any('Bot Hard anulou Craw Wurm (de Bot Médio) com Counterspell' in text for text in texts), texts)
        self.assertTrue(any('Bot Médio conjurou Craw Wurm por {4}{G}{G}: anulada por Bot Hard com Counterspell' in text
                            for text in texts), texts)


class CounterHoldTests(BotTableBase):
    levels = ('hard',)

    def test_hard_deixa_de_pe_a_mana_da_anulacao(self):
        self.clear(self.bot)
        self.clear(self.me)
        self.lands(self.bot, 5)
        spell = GameObject.objects.create(game=self.game, owner=self.bot, controller=self.bot, zone='hand',
                                          card=counter_card('Counterspell'))
        bears = GameObject.objects.create(game=self.game, owner=self.bot, controller=self.bot, zone='hand',
                                          card=real('Grizzly Bears'))
        GameObject.objects.create(game=self.game, owner=self.me, controller=self.me, zone='battlefield',
                                  card=real('Grizzly Bears'))
        self.turn_of(self.bot)
        self.run_bot()
        self.assertEqual((self.zone(bears), self.zone(spell)), ('battlefield', 'hand'))
        free = GameObject.objects.filter(game=self.game, controller=self.bot, zone='battlefield', card__name='Forest',
                                         is_tapped=False).count()
        self.assertGreaterEqual(free, 2)


class EtbOnceTests(BotTableBase):
    """O "When ~ enters" de quem chega ao campo por efeito e aplicado uma vez so (effects.arrive ou o gatilho)."""
    levels = ('medio',)

    def test_criatura_reanimada_compra_uma_carta_so(self):
        self.clear(self.bot)
        self.lands(self.bot, 2)
        GameObject.objects.create(game=self.game, owner=self.bot, controller=self.bot, zone='graveyard',
                                  card=real('Elvish Visionary'))
        GameObject.objects.create(game=self.game, owner=self.bot, controller=self.bot, zone='hand', card=make_card(
            'Reanimate', 'Sorcery', '{G}', 'Put target creature card from a graveyard onto the battlefield under your '
            "control. You lose life equal to that card's mana value."))
        GameObject.objects.create(game=self.game, owner=self.bot, controller=self.bot, zone='hand', card=make_card(
            'Zombify', 'Sorcery', '{G}{G}', 'Return target creature card from your graveyard to the battlefield.'))
        self.turn_of(self.bot)
        before = GameObject.objects.filter(game=self.game, owner=self.bot, zone='library').count()
        self.run_bot()
        texts = self.texts(data__bot=True)
        self.assertTrue(any('Elvish Visionary: comprou 1 carta' in text for text in texts), texts)
        self.assertEqual(GameObject.objects.filter(game=self.game, owner=self.bot, zone='library').count(), before - 2, texts)
        self.assertFalse(GameAction.objects.filter(game=self.game, data__trigger__isnull=False).exists(), texts)

    def test_terreno_com_efeito_ao_entrar_uma_vez(self):
        self.clear(self.bot)
        GameObject.objects.create(game=self.game, owner=self.bot, controller=self.bot, zone='hand', card=make_card(
            'Radiant Fountain', 'Land', '', 'When this land enters, you gain 2 life.\n{T}: Add {C}.'))
        self.turn_of(self.bot)
        self.run_bot()
        self.assertEqual(self.life(self.bot), 42)

    def test_efeito_lido_mas_sem_aplicador_nao_vira_gatilho_calado(self):
        (ready,) = triggers.read('Carta de teste', 'Enchantment', 'Whenever an opponent casts a spell, counter target spell.')
        self.assertEqual(ready.effects, ())

    def test_o_que_o_bot_aplica_nao_aparece_como_texto_para_o_humano(self):
        self.clear(self.bot)
        self.lands(self.bot, 5)
        for name in ('Soul Warden', 'Sheoldred, the Apocalypse'):
            GameObject.objects.create(game=self.game, owner=self.bot, controller=self.bot, zone='hand', card=real(name))
        self.turn_of(self.bot)
        self.run_bot()
        unread = {row.data['card']: row.data.get('unread') or [] for row in GameAction.objects.filter(
            game=self.game, action_type='cast_spell', data__bot=True)}
        self.assertEqual(unread, {'Soul Warden': [],
                                  'Sheoldred, the Apocalypse': []})


class ClashTests(SimpleTestCase):
    def test_somar_duelos_da_o_mesmo_que_a_conta_inteira(self):
        from .brains import clash
        from .combat import resolve
        from .tests import unit
        words = ['flying', 'trample', 'menace', 'deathtouch', 'first strike', 'double strike', 'lifelink', 'indestructible']
        rng = random.Random(5)
        for _ in range(400):
            attackers = [unit('a%d' % index, rng.randint(0, 5), rng.randint(1, 5), *rng.sample(words, rng.randint(0, 3)),
                              commander=rng.random() < 0.2) for index in range(rng.randint(1, 4))]
            blocks = {}
            for index in range(rng.randint(0, 4)):
                blocks.setdefault(rng.choice(attackers).id, []).append(
                    unit('b%d' % index, rng.randint(0, 5), rng.randint(1, 5), *rng.sample(words, rng.randint(0, 3)), seat=1))
            memo = {}
            self.assertEqual(resolve(attackers, blocks), clash(attackers, blocks, memo))
            self.assertEqual(resolve(attackers, blocks), clash(attackers, blocks, memo))


class ForcedEffectTests(BotTableBase):
    """Efeito obrigatorio sem alvo bom: a carta espera; se entrar assim mesmo, leva o que menos custa."""

    MAN = "When Man-o'-War enters, return target creature to its owner's hand."
    KAVU = 'When Flametongue Kavu enters, it deals 4 damage to target creature.'

    def value(self, text, field, name="Man-o'-War", level='hard'):
        from . import brains
        from .tests import HardPlanTests as scene
        card = scene.card('nova', name, 'Creature - Test', text, '{2}{U}', 3, 2, 2)
        self.assertEqual(card.info.unread, [])
        play = brains.Play('cast', card, cost=3)
        view = scene.table(field, {0: 20, 1: 20}, hand=[card])
        return brains.brain_for(level, random.Random(1)).play_value(brains.Context(view=view, plays=[play], capacity=9), play)

    def test_a_carta_espera_um_alvo_do_outro_lado(self):
        from .tests import HardPlanTests as scene
        destroy = 'When Slime enters, destroy target creature.'
        exile = 'When Slime enters, exile target creature.'
        each = 'When Fleshbag Marauder enters, each player sacrifices a creature of their choice.'
        for level in ('medio', 'bom', 'hard'):
            for name, text in (("Man-o'-War", self.MAN), ('Slime', destroy), ('Slime', exile), ('Flametongue Kavu', self.KAVU),
                               ('Fleshbag Marauder', each)):
                self.assertLess(self.value(text, [], name, level), 0, (level, text))
                self.assertGreater(self.value(text, [scene.creature('dele', 1, 4, 4)], name, level), 2, (level, text))

    def test_sem_obrigacao_a_carta_entra(self):
        text = 'When Slime enters, you may return target creature to its owner\'s hand.'
        self.assertGreater(self.value(text, [], 'Slime'), 2)
        self.assertGreater(self.value('When Slime enters, destroy target creature an opponent controls.', [], 'Slime'), 2)

    def test_na_mesa_segura_e_depois_devolve_a_criatura_do_outro(self):
        self.clear(self.bot)
        self.clear(self.me)
        self.lands(self.bot, 3)
        man = GameObject.objects.create(game=self.game, owner=self.bot, controller=self.bot, zone='hand', card=make_card(
            "Man-o'-War", 'Creature - Jellyfish', '{2}{G}', self.MAN, '2', '2'))
        self.turn_of(self.bot)
        self.run_bot()
        man.refresh_from_db()
        self.assertEqual(man.zone, 'hand', self.texts(data__bot=True))
        bear = GameObject.objects.create(game=self.game, owner=self.me, controller=self.me, zone='battlefield', card=make_card(
            'Urso de teste', 'Creature - Bear', '{1}{G}', '', '2', '2'))
        self.turn_of(self.bot, number=5)
        self.run_bot()
        man.refresh_from_db()
        bear.refresh_from_db()
        self.assertEqual((man.zone, bear.zone), ('battlefield', 'hand'), self.texts(data__bot=True))


class SmarterPlayTests(SimpleTestCase):
    """Bonus ate o fim do turno so com ataque que compensa."""

    def setUp(self):
        from . import brains
        from .tests import HardPlanTests
        self.B, self.scene = brains, HardPlanTests
        self.bom, self.hard = (brains.brain_for(level, random.Random(1)) for level in ('bom', 'hard'))

    def overrun(self):
        return self.scene.card('overrun', 'Overrun', 'Sorcery', 'Creatures you control get +3/+3 and gain trample until end of '
                               'turn.', '{2}{G}{G}{G}', 5)

    def value(self, brain, view, card, taps=()):
        play = self.B.Play('cast', card, cost=card.info.cmc, taps=tuple(taps))
        return brain.play_value(self.B.Context(view=view, plays=[play], capacity=9), play)

    def test_bonus_de_grupo_espera_o_ataque_que_compensa(self):
        card = self.overrun()
        mine = [self.scene.creature('m%d' % index, 0, 2, 2) for index in range(3)]
        for brain in (self.bom, self.hard):
            # Uma 1/1 minha contra tres 5/5: o bonus nao abre ataque nenhum
            weak = self.scene.table([self.scene.creature('m', 0, 1, 1)] + [self.scene.creature('o%d' % i, 1, 5, 5) for i in range(3)],
                                    {0: 40, 1: 40}, hand=[card])
            self.assertEqual(self.value(brain, weak, card), self.B.HOLD)
            # Tres 2/2 e o oponente com 12 de vida e a mesa vazia: mata
            kill = self.scene.table(mine, {0: 40, 1: 12}, hand=[card])
            self.assertGreater(self.value(brain, kill, card), 500)

    def test_bonus_pago_com_as_proprias_atacantes_nao_vale(self):
        card = self.overrun()
        mine = [self.scene.creature('m%d' % index, 0, 2, 2) for index in range(3)]
        view = self.scene.table(mine, {0: 40, 1: 12}, hand=[card])
        self.assertEqual(self.value(self.hard, view, card, taps=['m0', 'm1', 'm2']), self.B.HOLD)

    def test_habilidade_de_bonus_so_com_ataque(self):
        ripper = self.scene.card('ripper', 'Crypt Ripper', 'Creature - Shade', 'Haste\n{B}: This creature gets +1/+1 until end of turn.',
                                 '{2}{B}{B}', 4, 2, 2)
        ripper.zone, ripper.power, ripper.toughness = 'battlefield', 2, 2
        (ability,) = [item for item in ripper.info.abilities if any(effect.kind == 'boost' for effect in item.effects)]
        walls = [self.scene.creature('o%d' % i, 1, 5, 5) for i in range(3)]
        for brain in (self.bom, self.hard):
            play = self.B.Play('ability', ripper, cost=1, ability=ability)
            stuck = self.scene.table([ripper] + walls, {0: 20, 1: 20})
            self.assertLessEqual(brain.ability_value(stuck, play), 0)
            open_road = self.scene.table([ripper], {0: 40, 1: 40})
            self.assertGreater(brain.ability_value(open_road, play), 0)

    def test_terreno_da_cor_que_falta_para_a_mao(self):
        forest = self.scene.land('f', 0)
        swamp = self.scene.card('s', 'Jungle Hollow', 'Land', '{T}: Add {B} or {G}.', '', 0)
        mountain = self.scene.card('m', 'Mountain', 'Basic Land - Mountain', '({T}: Add {R}.)', '', 0)
        murder = self.scene.card('x', 'Murder', 'Instant', 'Destroy target creature.', '{1}{B}{B}', 3)
        view = self.scene.table([forest], {0: 40, 1: 40}, hand=[swamp, mountain, murder])
        self.assertEqual(self.hard.choose_land(view, [mountain, swamp]).id, 's')
