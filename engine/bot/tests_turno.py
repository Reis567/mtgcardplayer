"""BOT: o que ele faz com o turno (engine/bot/extras.py): habilidade repetida, emprestada, equipamento que muda de mao e Saga."""
from game.models import GameObject

from . import cards as C
from . import extras
from .tests import make_card
from .tests_cartas import AbilityTableTests as Shared
from .tests import BotTableBase


class TurnTests(BotTableBase):
    levels = ('bom',)
    turns = 1
    real, start, line, row, count, top = Shared.real, Shared.start, Shared.line, Shared.row, Shared.count, Shared.top
    play, used, perm, obj, eager = Shared.play, Shared.used, Shared.perm, Shared.obj, Shared.eager

    def card(self, name, type_line, text, cost='{2}', power=None, toughness=None, zone='battlefield', **more):
        card = make_card(name, type_line, cost, text, power=power, toughness=toughness)
        return GameObject.objects.create(game=self.game, card=card, owner=self.bot, controller=self.bot, zone=zone, **more)

    def test_repete_enquanto_paga(self):
        self.start(6)
        self.card('Fonte de Livros', 'Artifact', '{2}: Draw a card.')
        self.play()
        self.assertEqual(len(self.used('Fonte de Livros')), 3)

    def test_uma_vez_por_turno_e_virar_nao_repetem(self):
        for text, cost in (('Draw a card.', '{2}, {T}'), ('Draw a card. Activate only once each turn.', '{2}'), ('Draw a card.', '{0}')):
            info = C.read('X', 'Artifact', '%s: %s' % (cost, text), '{2}', 2)
            self.assertFalse(any(extras.repeats(ability) for ability in info.abilities), (cost, text))

    def test_emprestada_do_marvin(self):
        self.start(4)
        boss = self.card('Marvin, Murderous Mimic', 'Legendary Artifact Creature — Toy',
                         "Marvin has all activated abilities of creatures you control that don't have the same name as this creature.", power='2', toughness='2')
        self.card('Mago da Fonte', 'Creature — Wizard', '{1}, {T}: Draw a card.', power='1', toughness='1')
        self.assertEqual(len(self.perm(boss).info.abilities), 1)
        self.play()
        self.assertEqual((len(self.used('Marvin, Murderous Mimic')), len(self.used('Mago da Fonte'))), (1, 1))

    def test_equipamento_vai_para_quem_ataca(self):
        self.start(3)
        sword = self.card('Espada Boa', 'Artifact — Equipment', 'Equipped creature gets +2/+2.\nEquip {1}')
        weak = self.put(self.bot, 'Grizzly Bears', 'battlefield', tapped=False)
        self.act(self.bot, 'attach', {'object_id': str(sword.id), 'target_id': str(weak.id)})
        strong = self.put(self.bot, 'Craw Wurm', 'battlefield')
        self.play()
        self.assertEqual(self.perm(sword).attached_to, str(strong.id))

    SAGA = ('(As this Saga enters and after your draw step, add a lore counter. Sacrifice after III.)\n'
            'I — Create a 2/2 green Bear creature token.\nII — Draw a card.\nIII — You gain 5 life.')

    def test_saga_inteira(self):
        self.start(3)
        saga = self.card('Conto do Urso', 'Enchantment — Saga', self.SAGA, '{1}{G}', zone='hand')
        self.play()
        self.assertEqual((self.obj(saga).zone, self.obj(saga).counters.get('lore')), ('battlefield', 1))
        self.assertTrue(GameObject.objects.filter(game=self.game, controller=self.bot, is_token=True, zone='battlefield').exists())
        self.play()
        self.assertEqual(self.obj(saga).counters.get('lore'), 2)
        life = self.life(self.bot)
        self.play()
        self.assertEqual((self.obj(saga).zone, self.life(self.bot)), ('graveyard', life + 5))

    def test_capitulo_que_ele_nao_le_fica_de_aviso(self):
        self.start(3)
        saga = self.card('Conto Estranho', 'Enchantment — Saga', '(Sacrifice after II.)\nI — Do something nobody ever read.\nII — Draw a card.', '{1}{G}', zone='hand')
        self.play()
        self.assertEqual(self.obj(saga).counters.get('lore'), 1)

    BRIDGE = ("Hideaway 4 (When this land enters, look at the top four cards of your library, exile one face down, then put the rest on the "
              "bottom in a random order.)\n{G}, {T}: You may play the exiled card without paying its mana cost if creatures you control have total power 10 or greater.")

    def test_hideaway_esconde_e_joga_quando_cumpre(self):
        from game import hideaway
        self.start(3)
        bridge = self.card('Ponte Teste', 'Land', self.BRIDGE, '')
        big = make_card('Gigante de Oito', 'Creature — Giant', '{8}{G}{G}', '', power='8', toughness='8')
        top = GameObject.objects.create(game=self.game, card=big, owner=self.bot, controller=self.bot, zone='library')
        self.play(top)
        self.assertEqual([str(one.id) for one in hideaway.hidden_by(self.fresh_game(), bridge.id)], [str(top.id)])
        self.assertTrue(self.obj(top).is_face_down)
        self.assertFalse([text for text in self.texts() if 'Gigante de Oito' in text])
        for _ in range(2):
            self.put(self.bot, 'Craw Wurm', 'battlefield')
        self.play()
        self.assertEqual((self.obj(top).zone, self.obj(top).is_face_down, self.obj(bridge).is_tapped), ('battlefield', False, True))
        self.assertTrue([text for text in self.texts() if 'jogou de graça Gigante de Oito' in text])
