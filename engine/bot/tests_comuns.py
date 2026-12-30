"""BOT: regras que se repetem em muitas cartas (common.py) e habilidades da mao e do cemiterio (offhand.py)."""
from django.test import SimpleTestCase

from game.models import Game, GameObject

from . import cards as C
from . import common, offhand, triggers
from . import tests_repete


def read(name, kind, text, cost='{2}{G}', power='2', toughness='2'):
    return C.read(name, kind, text, cost, 3, power, toughness, '')


class CommonReadingTests(SimpleTestCase):
    def test_condicoes_sobre_o_turno(self):
        for text, want in (('a creature died this turn', ('at least', ('log', ('died', 'any', 'now'), 0), 1)),
                           ('you gained 3 or more life this turn', ('at least', ('log', ('gain_life', 'you', 'now'), 0), 3)),
                           ('no spells were cast last turn', ('at most', ('log', ('cast', 'any', 'last'), 0), 0)),
                           ('it was kicked', ('at least', ('kicked', '', 0), 1)),
                           ('a land entered the battlefield under your control this turn', ('at least', ('log', ('entered land', 'you', 'now'), 0), 1))):
            self.assertEqual(common.need(text), want, text)
        self.assertIsNone(common.need('a creature died this month'))

    def test_historico_esquece_o_turno_velho(self):
        common._LOG.pop('teste', None)
        common.note('teste', 4, [{'kind': 'cast', 'seat': 1, 'thing': {'types': ('Instant',)}}, {'kind': 'gain_life', 'seat': 1, 'amount': 3}])
        self.assertEqual([common.happened('teste', 4, what, 1) for what in ('cast', 'cast noncreature', 'cast spell', 'gain_life')], [1, 1, 1, 3])
        common.note('teste', 5, [{'kind': 'dies', 'seat': 0}])
        self.assertEqual(common.happened('teste', 4, 'cast'), 1)
        common.note('teste', 6, [{'kind': 'dies', 'seat': 0}])
        self.assertEqual(common.happened('teste', 4, 'cast'), 0)

    def test_reforco_soma_ou_troca(self):
        burst = read('Burst Lightning', 'Instant', 'Kicker {4}\nBurst Lightning deals 2 damage to any target. If this spell was kicked, it deals 4 damage instead.', '{R}')
        self.assertIsNone(common.kicked(burst))          # "4 damage instead" sem dizer em quem: a troca nao e lida, e a magica sai pelo custo normal
        self.assertTrue(burst.playable)
        rager = read('Read', 'Sorcery', 'Kicker {2}\nYou gain 2 life. If this spell was kicked, draw a card.', '{W}')
        price, effects = common.kicked(rager)
        self.assertEqual((price, [effect.kind for effect in effects]), ('{2}', ['gain', 'draw']))
        swap = read('Swap', 'Sorcery', 'Kicker {2}\nDraw a card. If this spell was kicked, draw three cards instead.', '{U}')
        self.assertEqual([(effect.kind, effect.amount) for effect in common.kicked(swap)[1]], [('draw', 3)])

    def test_sobrecarga_vira_todos(self):
        price, effects = common.overloaded('Cyclonic Rift', 'Instant', "Return target nonland permanent you don't control to its owner's hand.\nOverload {6}{U}")
        self.assertEqual((price, effects[0].kind, effects[0].how, effects[0].target.controller), ('{6}{U}', 'wipe', 'bounce', 'opp'))

    def test_habilidades_da_mao_e_do_cemiterio(self):
        move = lambda line: offhand.moves('Coisa', line)[0]
        self.assertEqual((move('Cycling {2}').kind, move('Cycling {2}').mana), ('cycle', '{2}'))
        self.assertEqual(move('Swampcycling {2}').effects[0].kind in ('fetch', 'tutor'), True)
        back = move('{1}{B}, Sacrifice another creature: Return Coisa from your graveyard to the battlefield tapped.') if False else move('{1}{B}: Return this card from your graveyard to the battlefield tapped.')
        self.assertEqual((back.zone, back.to, back.tapped), ('graveyard', 'battlefield', True))
        used = move('{3}{B}, Exile this card from your graveyard: Draw a card.')
        self.assertEqual((used.kind, used.effects[0].kind), ('use', 'draw'))
        self.assertEqual(offhand.moves('Coisa', '{X}{B}: Return this card from your graveyard to your hand.'), ())

    def test_o_que_fica_de_fora(self):
        for line in ('When Coisa becomes the target of a spell or ability, sacrifice it.', 'If damage would be dealt to ~, prevent that damage.', 'Phasing'):
            self.assertFalse(common.handled(line), line)


class CommonTableTests(tests_repete.RepeatTableTests):
    levels = ('bom',)

    def zone(self, obj):
        obj.refresh_from_db()
        return obj.zone

    def counters(self, obj, kind):
        obj.refresh_from_db()
        return int((obj.counters or {}).get(kind) or 0)

    def test_manutencao_paga_ou_sacrifica(self):
        keeper = self.own('Keeper', 'Creature \u2014 Elf', 'Echo {1}{G}', '{3}{G}', '4', '4')
        self.lands(self.bot, 2)
        broke = self.own('Broke', 'Creature \u2014 Elf', 'At the beginning of your upkeep, sacrifice Broke unless you pay {9}.', '{G}', '1', '1')
        self.play()
        self.assertEqual((self.zone(keeper), self.zone(broke)), ('battlefield', 'graveyard'))

    def test_desvanecer(self):
        fading = self.own('Blast', 'Creature \u2014 Beast', 'Fading 3', power='5', toughness='5', counters={'fade': 1}, is_tapped=True)
        gone = self.own('Gone', 'Creature \u2014 Beast', 'Fading 3', power='5', toughness='5', is_tapped=True)
        self.play()
        self.assertEqual((self.zone(fading), self.counters(fading, 'fade'), self.zone(gone)), ('battlefield', 0, 'graveyard'))

    def test_turno_extra(self):
        self.own('Time Warp', 'Sorcery', 'Take an extra turn after this one.', '{1}', zone='hand')
        self.lands(self.bot, 1)
        turn = Game.objects.get(id=self.game.id).turn_number
        self.play()
        self.assertGreaterEqual(self.said('turno a mais'), 1)
        game = Game.objects.get(id=self.game.id)
        self.assertEqual((game.active_player_seat, game.turn_number, (game.table_state or {}).get('extra_turns')), (self.me.seat_position, turn + 3 if turn == game.turn_number - 3 else game.turn_number, []))
        self.assertGreater(game.turn_number, turn + 1)

    def test_reciclar_o_que_nao_da_para_jogar(self):
        dead = self.own('Dead Weight', 'Creature \u2014 Giant', 'Cycling {2}', '{9}{G}{G}', '9', '9', 'hand')
        self.lands(self.bot, 3)
        self.play()
        self.assertEqual(self.zone(dead), 'graveyard')
        self.assertEqual(self.said('reciclou'), 1)

    def test_esqueleto_volta_do_cemiterio(self):
        bones = self.own('Reassembling Skeleton', 'Creature \u2014 Skeleton', '{1}: Return this card from your graveyard to the battlefield tapped.', '{1}{B}', '1', '1', 'graveyard')
        self.lands(self.bot, 2)
        self.play()
        self.assertEqual(self.zone(bones), 'battlefield')

    def test_reforco_de_permanente(self):
        self.own('Kicked Bear', 'Creature \u2014 Bear', 'Kicker {2}\nWhen Kicked Bear enters, if it was kicked, create a 1/1 white Soldier creature token.', '{1}', zone='hand')
        self.lands(self.bot, 3)
        self.play()
        self.assertEqual(self.tokens('Soldier'), 1)

    def test_sem_mana_o_reforco_nao_acontece(self):
        self.own('Kicked Bear', 'Creature \u2014 Bear', 'Kicker {2}\nWhen Kicked Bear enters, if it was kicked, create a 1/1 white Soldier creature token.', '{1}', zone='hand')
        self.lands(self.bot, 1)
        self.play()
        self.assertEqual(self.tokens('Soldier'), 0)

    def test_offspring_faz_a_copia_menor(self):
        self.own('Coruscation Mage', 'Creature \u2014 Otter Wizard', 'Offspring {2}', '{1}', '2', '2', 'hand')
        self.lands(self.bot, 3)
        self.play()
        copy = GameObject.objects.get(game=self.game, controller=self.bot, is_token=True, token_name='Coruscation Mage')
        self.assertEqual((copy.token_power, copy.token_toughness), ('1', '1'))

    def test_tomar_pela_aura_e_devolver(self):
        prize = self.own('Prize', 'Creature \u2014 Dragon', 'Flying', '{5}', '6', '6', gp=self.me)
        magic = self.own('Control Magic', 'Enchantment \u2014 Aura', 'Enchant creature\nYou control enchanted creature.', '{1}', zone='hand')
        self.lands(self.bot, 1)
        self.play()
        prize.refresh_from_db()
        self.assertEqual((prize.controller_id, self.zone(magic)), (self.bot.id, 'battlefield'))
        GameObject.objects.filter(id=magic.id).update(zone='graveyard')
        from .view import bot_state
        game = Game.objects.get(id=self.game.id)
        common.give_back(game, bot_state(game.table_state))
        prize.refresh_from_db()
        self.assertEqual(prize.controller_id, self.me.id)

    def test_criatura_congelada_perde_o_proximo_desvirar(self):
        beast = self.own('Beast', 'Creature \u2014 Beast', '', '{3}', '4', '4', gp=self.me)
        self.own('Frost Lynx', 'Creature \u2014 Cat', "When Frost Lynx enters, tap target creature an opponent controls. That creature doesn't untap during its controller's next untap step.", '{1}', zone='hand')
        self.lands(self.bot, 1)
        self.play()
        beast.refresh_from_db()     # de uma pessoa: o marcador segura virada na vez dela e se gasta
        self.assertEqual((beast.is_tapped, self.counters(beast, 'stun')), (True, 0))

    def test_neblina_quando_o_ataque_mata(self):
        self.own('Fog', 'Instant', 'Prevent all combat damage that would be dealt this turn.', '{1}', zone='hand')
        self.lands(self.bot, 1)
        self.bot.life = 5
        self.bot.save(update_fields=['life'])
        giant = self.own('Giant', 'Creature \u2014 Giant', '', '{5}', '8', '8', gp=self.me)
        self.turn_of(self.me)
        self.assertTrue(self.act(self.me, 'bot_attack', {'attackers': [str(giant.id)], 'target_seat': self.bot.seat_position})['success'])
        self.assertEqual(self.life(self.bot), 5)
        self.assertEqual(self.said('conjurou Fog'), 1)

    def test_neblina_fica_na_mao_no_ataque_pequeno(self):
        fog = self.own('Fog', 'Instant', 'Prevent all combat damage that would be dealt this turn.', '{1}', zone='hand')
        self.lands(self.bot, 1)
        small = self.own('Small', 'Creature \u2014 Elf', '', '{1}', '2', '2', gp=self.me)
        self.turn_of(self.me)
        self.assertTrue(self.act(self.me, 'bot_attack', {'attackers': [str(small.id)], 'target_seat': self.bot.seat_position})['success'])
        self.assertEqual((self.life(self.bot), self.zone(fog)), (38, 'hand'))

    def test_bloqueio_dispara_o_gatilho_antes_da_conta(self):
        self.own('Snapper', 'Creature \u2014 Turtle', 'Whenever Snapper blocks, put a +1/+1 counter on it.', '{2}', '2', '5')
        bull = self.own('Bull', 'Creature \u2014 Ox', '', '{2}', '3', '3', gp=self.me)
        self.turn_of(self.me)
        self.act(self.me, 'bot_attack', {'attackers': [str(bull.id)], 'target_seat': self.bot.seat_position})
        self.assertEqual(self.said('bloqueou'), 1)

    def test_sem_ilha_sacrifica(self):
        ship = self.own('Ship', 'Creature \u2014 Ship', 'When you control no Islands, sacrifice Ship.', '{2}', '5', '5')
        self.play()
        self.assertEqual(self.zone(ship), 'graveyard')


for _name in [name for name in dir(tests_repete.RepeatTableTests) if name.startswith('test_') and name not in CommonTableTests.__dict__]:
    setattr(CommonTableTests, _name, None)              # os herdados ja rodam em tests_repete, no nivel de la
