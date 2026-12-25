"""BOT (frente cerebro): a memoria do que e publico, o plano refeito e a anulacao guardada (memory.py, brains.Bom / Hard).

Cartas reais: tipo, custo e texto Oracle copiados do banco. Os terrenos sao basicos de verdade das cores que cada
carta pede.
"""
import random

from game.models import Game, GameObject

from . import brains, memory, seats, turn
from .tests import BotTableBase, make_card
from .view import read_table

CARDS = {
    'Heroic Intervention': ('Instant', '{1}{G}', 'Permanents you control gain hexproof and indestructible until end of turn.',
                            None, None),
    'Giant Growth': ('Instant', '{G}', 'Target creature gets +3/+3 until end of turn.', None, None),
    'Counterspell': ('Instant', '{U}{U}', 'Counter target spell.', None, None),
    'Wrath of God': ('Sorcery', '{2}{W}{W}', "Destroy all creatures. They can't be regenerated.", None, None),
    'Murder': ('Instant', '{1}{B}{B}', 'Destroy target creature.', None, None),
    'Unsummon': ('Instant', '{U}', "Return target creature to its owner's hand.", None, None),
    "Eladamri's Call": ('Instant', '{G}{W}', 'Search your library for a creature card, reveal that card, put it into your '
                        'hand, then shuffle.', None, None),
    'Exquisite Blood': ('Enchantment', '{4}{B}', 'Whenever an opponent loses life, you gain that much life.', None, None),
    'Sanguine Bond': ('Enchantment', '{3}{B}{B}', 'Whenever you gain life, target opponent loses that much life.', None, None),
    'Vindicate': ('Sorcery', '{1}{W}{B}', 'Destroy target permanent.', None, None),
    'Darksteel Colossus': ('Artifact Creature — Golem', '{11}', 'Trample, indestructible\nIf Darksteel Colossus would be put '
                           'into a graveyard from anywhere, reveal Darksteel Colossus and shuffle it into its owner\'s '
                           'library instead.', '11', '11'),
    'Craw Wurm': ('Creature — Wurm', '{4}{G}{G}', '', '6', '4'),
    'Colossal Dreadmaw': ('Creature — Dinosaur', '{4}{G}{G}', 'Trample', '6', '6'),
    'Grizzly Bears': ('Creature — Bear', '{1}{G}', '', '2', '2'),
    'Centaur Courser': ('Creature — Centaur Warrior', '{2}{G}', '', '3', '3'),
    'Thraben Inspector': ('Creature — Human Soldier', '{W}', '', '1', '2'),
    'Shivan Dragon': ('Creature — Dragon', '{4}{R}{R}', 'Flying\n{R}: This creature gets +1/+0 until end of turn.', '5', '5'),
    'Raging Goblin': ('Creature — Goblin Berserker', '{R}', 'Haste', '1', '1'),
    'Forest': ('Basic Land — Forest', '', '({T}: Add {G}.)', None, None),
    'Island': ('Basic Land — Island', '', '({T}: Add {U}.)', None, None),
    'Plains': ('Basic Land — Plains', '', '({T}: Add {W}.)', None, None),
    'Swamp': ('Basic Land — Swamp', '', '({T}: Add {B}.)', None, None),
    'Mountain': ('Basic Land — Mountain', '', '({T}: Add {R}.)', None, None),
}


class MemoryBase(BotTableBase):
    levels = ('hard',)

    def setUp(self):
        super().setUp()
        for gp in (self.me, self.bot):
            self.clear(gp)
        seats.change(self.game.id, lambda state: state.update(started=True))
        self.human_turn()

    def human_turn(self):
        Game.objects.filter(id=self.game.id).update(active_player_seat=0, turn_number=6, current_phase='main1')

    def give(self, gp, *names, zone='hand', **extra):
        made = []
        for name in names:
            type_line, cost, text, power, toughness = CARDS[name]
            made.append(GameObject.objects.create(game=self.game, owner=gp, controller=gp, zone=zone,
                                                  card=make_card(name, type_line, cost, text, power, toughness), **extra))
        return made[0] if len(made) == 1 else made

    def field(self, gp, *names, **extra):
        return self.give(gp, *names, zone='battlefield', **extra)

    def ok(self, action, data=None, gp=None):
        done = self.act(gp or self.me, action, data)
        self.assertTrue(done['success'], done)
        return done

    def reveal(self, *objects):
        for obj in objects:
            self.ok('reveal_card', {'object_id': str(obj.id)})

    def look(self, seat=1):
        return read_table(self.fresh_game(), me=seat)

    def known(self, seat=0, by=1):
        return sorted(card.name for card in memory.foes(self.look(by))[seat].hand)

    def brain(self, level):
        return brains.brain_for(level, random.Random(1))


class PublicMemoryTests(MemoryBase):
    def test_mao_mostrada_e_o_que_sai_dela(self):
        growth, bears, wurm = self.give(self.me, 'Giant Growth', 'Grizzly Bears', 'Craw Wurm')
        self.assertEqual(self.known(), [])                          # ninguem mostrou nada: o bot nao sabe
        self.ok('reveal_hand')
        later = self.give(self.me, 'Murder')
        foe = memory.foes(self.look())[0]
        self.assertEqual((self.known(), foe.unknown), (['Craw Wurm', 'Giant Growth', 'Grizzly Bears'], 1))
        self.ok('move_card', {'object_id': str(bears.id), 'zone': 'battlefield'})
        self.ok('move_card', {'object_id': str(growth.id), 'zone': 'graveyard'})
        self.assertEqual(self.known(), ['Craw Wurm'])
        # Embaralhada na biblioteca e comprada de novo as escondidas: ninguem viu
        self.ok('shuffle_into', {'object_id': str(wurm.id)})
        GameObject.objects.filter(id=wurm.id).update(zone='hand')
        self.assertEqual(self.known(), [])
        self.assertEqual(self.zone(later), 'hand')

    def test_topo_mostrado_e_comprado_e_depois_embaralhado(self):
        GameObject.objects.filter(game=self.game, owner=self.me, zone='library').delete()
        first, second = self.give(self.me, 'Craw Wurm', 'Shivan Dragon', zone='library')
        GameObject.objects.filter(id=first.id).update(zone_position=0)
        GameObject.objects.filter(id=second.id).update(zone_position=1)
        self.ok('reveal_card', {'object_id': 'library_top'})
        foe = memory.foes(self.look())[0]
        self.assertEqual(([card.name for card in foe.top], foe.hand), (['Craw Wurm'], []))
        self.ok('draw_card')
        self.assertEqual(self.known(), ['Craw Wurm'])
        self.ok('reveal_card', {'object_id': 'library_top'})
        self.ok('shuffle_library')
        self.assertEqual(memory.foes(self.look())[0].top, [])

    def test_carta_que_volta_para_a_mao_e_o_desfazer(self):
        bears = self.field(self.me, 'Grizzly Bears')
        self.ok('move_card', {'object_id': str(bears.id), 'zone': 'hand'})
        self.assertEqual(self.known(), ['Grizzly Bears'])
        self.ok('undo')
        self.assertEqual((self.zone(bears), self.state().get('known')), ('battlefield', None))

    def test_a_memoria_mora_no_banco_e_a_tela_nao_a_recebe(self):
        wurm = self.give(self.me, 'Craw Wurm')
        self.reveal(wurm)
        self.assertEqual(self.state()['known'], {str(wurm.id): {'seat': 0, 'zone': 'hand', 'how': 'mostrou'}})
        self.assertNotIn('known', self.public()['bot'])

    def test_carta_que_o_bot_devolve_ou_busca_mostrando(self):
        self.field(self.bot, 'Forest', 'Plains', 'Island')
        self.give(self.bot, "Eladamri's Call")
        self.turn_of(self.bot)
        self.run_bot()
        notes = [note for note in (self.state().get('known') or {}).values() if note['seat'] == 1]
        texts = self.texts(data__bot=True)
        if any('buscou' in text and 'para a mão' in text for text in texts):
            self.assertEqual([note['how'] for note in notes], ['buscou'])
            self.assertEqual(memory.foes(self.look(0))[1].hand[0].info.is_creature, True)
        else:
            self.fail(texts)

    def test_com_os_bots_pausados_a_carta_mostrada_tambem_vale(self):
        wurm = self.give(self.me, 'Craw Wurm')
        self.ok('bot_control', {'op': 'pause'})
        self.reveal(wurm)
        self.assertEqual(self.known(), ['Craw Wurm'])

    def test_topo_mostrado_e_comprado_pela_compra_automatica(self):
        GameObject.objects.filter(game=self.game, owner=self.me, zone='library').delete()
        self.give(self.me, 'Craw Wurm', zone='library')
        self.ok('set_pref', {'pref': 'auto_draw', 'value': True})
        self.turn_of(self.bot, number=7)
        self.ok('reveal_card', {'object_id': 'library_top'})
        turn.Actor(self.game.id, self.bot).ok('next_turn')
        self.assertEqual(self.known(), ['Craw Wurm'])

    def test_ficha_nao_entra(self):
        self.ok('create_token', {'name': 'Saproling', 'power': '1', 'toughness': '1', 'type': 'Creature'})
        token = GameObject.objects.filter(game=self.game, is_token=True).first()
        self.ok('move_card', {'object_id': str(token.id), 'zone': 'hand'})
        self.assertEqual(self.known(), [])


class ShownCardTests(MemoryBase):
    """O que muda na jogada quando o outro mostra uma carta e tem mana para ela."""

    def test_limpa_mesa_espera_quem_mostrou_protecao(self):
        self.field(self.bot, 'Plains', 'Plains', 'Plains', 'Plains')
        wrath = self.give(self.bot, 'Wrath of God')
        self.field(self.me, 'Craw Wurm', 'Colossal Dreadmaw', 'Centaur Courser')
        forests = self.field(self.me, 'Forest', 'Forest')
        shield = self.give(self.me, 'Heroic Intervention')
        effect = memory.zone_cards(self.look(), [wrath])[0].info.effects[0]
        for level in ('bom', 'hard'):
            self.assertGreater(self.brain(level).effect_value(self.look(), effect), 0, level)
        self.reveal(shield)
        for level in ('bom', 'hard'):
            self.assertLess(self.brain(level).effect_value(self.look(), effect), 0, level)
        self.assertGreater(self.brain('medio').effect_value(self.look(), effect), 0)       # o Medio ignora
        # Sem mana para a protecao, ela nao segura ninguem
        GameObject.objects.filter(id=forests[0].id).update(is_tapped=True)
        self.assertGreater(self.brain('hard').effect_value(self.look(), effect), 0)

    def test_nao_ataca_para_dentro_do_truque_mostrado(self):
        self.field(self.bot, 'Craw Wurm')
        self.field(self.me, 'Centaur Courser', 'Forest')
        growth = self.give(self.me, 'Giant Growth')
        Game.objects.filter(id=self.game.id).update(active_player_seat=1)
        for level in ('bom', 'hard'):
            self.assertIsNotNone(self.brain(level).choose_attacks(self.look()), level)
        Game.objects.filter(id=self.game.id).update(active_player_seat=0)
        self.reveal(growth)
        Game.objects.filter(id=self.game.id).update(active_player_seat=1)
        for level in ('bom', 'hard'):
            self.assertIsNone(self.brain(level).choose_attacks(self.look()), level)

    def play(self, brain, view, *cards):
        plays = [brains.Play('cast', card, cost=card.info.cmc) for card in cards]
        return brain.pick_play(brains.Context(view=view, plays=plays, capacity=10)).perm.name

    def test_isca_antes_da_carta_que_decide(self):
        self.give(self.bot, 'Colossal Dreadmaw', 'Centaur Courser')
        self.field(self.me, 'Island', 'Island')
        counter = self.give(self.me, 'Counterspell')
        view = self.look()
        for level in ('bom', 'hard'):
            self.assertEqual(self.play(self.brain(level), view, *view.hand), 'Colossal Dreadmaw', level)
        self.reveal(counter)
        view = self.look()
        for level in ('bom', 'hard'):
            self.assertEqual(self.play(self.brain(level), view, *view.hand), 'Centaur Courser', level)
        self.assertEqual(self.play(self.brain('medio'), view, *view.hand), 'Colossal Dreadmaw')

    def test_tira_antes_a_peca_do_par_que_acaba_com_a_partida(self):
        self.field(self.me, 'Exquisite Blood', 'Shivan Dragon')
        bond = self.give(self.me, 'Sanguine Bond')
        effect = memory.zone_cards(self.look(), [self.give(self.bot, 'Vindicate')])[0].info.effects[0]
        for level in ('bom', 'hard'):
            self.assertEqual(self.brain(level).removal_target(self.look(), effect).name, 'Shivan Dragon', level)
        self.reveal(bond)
        for level in ('bom', 'hard'):
            self.assertEqual(self.brain(level).removal_target(self.look(), effect).name, 'Exquisite Blood', level)

    def test_segura_criatura_diante_da_limpa_mesa_mostrada(self):
        self.field(self.bot, 'Craw Wurm', 'Colossal Dreadmaw')
        self.give(self.bot, 'Centaur Courser')
        self.field(self.me, 'Plains', 'Plains', 'Plains')
        wrath = self.give(self.me, 'Wrath of God')
        self.reveal(wrath)
        for level, held in (('medio', False), ('bom', True), ('hard', True)):
            view = self.look()
            play = brains.Play('cast', view.hand[0], cost=3)
            brain = self.brain(level)
            value = brain.play_value(brains.Context(view=view, plays=[play], capacity=5), play)
            self.assertEqual(value <= 0, held, level)


class KeepCounterTests(MemoryBase):
    """Anular a que importa, e deixar a mana de pe quando se sabe o que vem."""

    def cast(self, obj):
        self.ok('move_card', {'object_id': str(obj.id), 'zone': 'battlefield'})
        return self.zone(obj)

    def test_a_unica_anulacao_espera_a_ameaca_conhecida(self):
        self.give(self.bot, 'Counterspell')
        self.field(self.bot, 'Island', 'Island')
        self.field(self.me, *['Mountain'] * 11)
        big, dragon = self.give(self.me, 'Darksteel Colossus', 'Shivan Dragon')
        self.reveal(big)
        self.assertEqual(self.cast(dragon), 'battlefield')
        self.assertEqual(self.cast(big), 'graveyard')

    def test_sem_ameaca_conhecida_anula_a_mesma_carta(self):
        self.give(self.bot, 'Counterspell')
        self.field(self.bot, 'Island', 'Island')
        self.field(self.me, *['Mountain'] * 11)
        _, dragon = self.give(self.me, 'Darksteel Colossus', 'Shivan Dragon')
        self.assertEqual(self.cast(dragon), 'graveyard')

    def reserved(self, level='hard'):
        """Um passo da vez do bot, pela mesma porta do servidor: as fontes que ele deixou guardadas."""
        view = self.look()
        self.bot.refresh_from_db()
        now = turn.Turn(self.fresh_game(), self.seat(1), turn.Actor(self.game.id, self.seat(1)), self.state())
        now.brain, now.level = self.brain(level), level
        play = now.pick(view)
        now.flush()
        return len(now.me.get('reserved') or ()), play and play.perm.name

    def scene(self):
        self.field(self.bot, 'Island', 'Island', 'Forest')
        self.give(self.bot, 'Counterspell', 'Centaur Courser')
        self.field(self.me, *['Mountain'] * 6)
        return self.give(self.me, 'Shivan Dragon')

    def test_refaz_o_plano_no_meio_do_turno_quando_a_carta_aparece(self):
        dragon = self.scene()
        self.turn_of(self.bot, number=7)
        for level in ('bom', 'hard'):
            self.assertEqual(self.reserved(level), (0, 'Centaur Courser'), level)      # sem ameaca, desenvolve
        self.reveal(dragon)
        for level in ('bom', 'hard'):
            self.assertEqual(self.reserved(level), (2, None), level)                    # deixa a anulacao de pe

    def test_nao_guarda_para_sempre(self):
        self.reveal(self.scene())
        self.turn_of(self.bot, number=7)
        seats.change_seat(self.game.id, 1, lambda mine: mine.update(waited=6))
        self.assertEqual(self.reserved(), (0, 'Centaur Courser'))

    def test_a_linha_da_mana_aberta_nao_diz_o_que_ele_tem(self):
        self.reveal(self.scene())
        self.turn_of(self.bot, number=7)
        self.run_bot()
        texts = [text for text in self.texts(data__bot=True) if 'mana aberta' in text]
        self.assertEqual(texts, ['Bot Hard deixou 3 de mana aberta'])
        self.assertFalse(any('Counterspell' in text for text in self.texts(data__bot=True)))
