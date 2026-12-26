"""HIDEAWAY: esconder, ver e jogar a carta escondida (game/hideaway.py), sem que mais ninguem saiba qual e."""
import json
import random

from django.test import SimpleTestCase

from accounts.models import PlayerProfile
from realtime import consumers
from realtime.tests_autopay import AutopayBase, card

from . import hideaway, replay
from .models import Game, GameAction, GameObject, GamePlayer
from .tests_replay2 import Table, rebuild

REMINDER = ' (When this enters, look at the top cards of your library, exile one face down, then put the rest on the bottom in a random order.)'
PLAY = 'you may play the exiled card without paying its mana cost'
# As 15 cartas: (tipo, N, texto da condicao)
CARDS = {
    'Cemetery Tampering': ('Enchantment', 'Hideaway 5', f'At the beginning of your upkeep, you may mill three cards. Then if there are twenty or more cards in your graveyard, {PLAY}.'),
    "Clive's Hideaway": ('Land \u2014 Town', 'Hideaway 4', '{T}: Add {C}.\n{2}, {T}: You may play the exiled card without paying its mana cost if you control four or more legendary creatures.'),
    "Collector's Cage": ('Artifact', 'Hideaway 5', f'{{1}}, {{T}}: Put a +1/+1 counter on target creature you control. Then if you control three or more creatures with different powers, {PLAY}.'),
    'Evercoat Ursine': ('Creature \u2014 Elemental Bear', 'Trample\nHideaway 3, hideaway 3', 'Whenever this creature deals combat damage to a player, if there are cards exiled with it, you may play one of them without paying its mana cost.'),
    'Fight Rigging': ('Enchantment', 'Hideaway 5', f'At the beginning of combat on your turn, put a +1/+1 counter on target creature you control. Then if you control a creature with power 7 or greater, {PLAY}.'),
    'Howltooth Hollow': ('Land', 'Hideaway 4', '{B}, {T}: You may play the exiled card without paying its mana cost if each player has no cards in hand.'),
    'Mosswort Bridge': ('Land', 'Hideaway 4', 'This land enters tapped.\n{T}: Add {G}.\n{G}, {T}: You may play the exiled card without paying its mana cost if creatures you control have total power 10 or greater.'),
    'Rabble Rousing': ('Enchantment', 'Hideaway 5', f'Whenever you attack with one or more creatures, create that many 1/1 green and white Citizen creature tokens. Then if you control ten or more creatures, {PLAY}.'),
    'Shelldock Isle': ('Land', 'Hideaway 4', '{U}, {T}: You may play the exiled card without paying its mana cost if a library has twenty or fewer cards in it.'),
    "Smuggler's Buggy": ('Artifact \u2014 Vehicle', 'Hideaway 4', "Whenever this Vehicle deals combat damage to a player, you may cast the exiled card without paying its mana cost. If you do, return this Vehicle to its owner's hand.\nCrew 2"),
    'Spinerock Knoll': ('Land', 'Hideaway 4', '{R}, {T}: You may play the exiled card without paying its mana cost if an opponent was dealt 7 or more damage this turn.'),
    'Watcher for Tomorrow': ('Creature \u2014 Human Wizard', 'Hideaway 4', "This creature enters tapped.\nWhen this creature leaves the battlefield, put the exiled card into its owner's hand."),
    'Widespread Thieving': ('Enchantment', 'Hideaway 5', f'Whenever you cast a multicolored spell, create a Treasure token. Then you may pay {{W}}{{U}}{{B}}{{R}}{{G}}. If you do, {PLAY}.'),
    'Windbrisk Heights': ('Land', 'Hideaway 4', '{W}, {T}: You may play the exiled card without paying its mana cost if you attacked with three or more creatures this turn.'),
    'Wiretapping': ('Enchantment', 'Hideaway 5', f'Whenever you draw your first card during each of your draw steps, draw a card. Then if you have nine or more cards in hand, {PLAY}.'),
}


def text(name):
    return '%s%s\n%s' % (CARDS[name][1], REMINDER, CARDS[name][2])


class TextTests(SimpleTestCase):
    def test_quantas_cartas_olhar(self):
        self.assertEqual({name: hideaway.amounts(text(name)) for name in CARDS}, {
            'Cemetery Tampering': [5], "Clive's Hideaway": [4], "Collector's Cage": [5], 'Evercoat Ursine': [3, 3],
            'Fight Rigging': [5], 'Howltooth Hollow': [4], 'Mosswort Bridge': [4], 'Rabble Rousing': [5],
            'Shelldock Isle': [4], "Smuggler's Buggy": [4], 'Spinerock Knoll': [4], 'Watcher for Tomorrow': [4],
            'Widespread Thieving': [5], 'Windbrisk Heights': [4], 'Wiretapping': [5]})

    def test_quem_so_fala_em_hideaway_nao_tem(self):
        for other in ('', None, 'Trample', 'Lands with hideaway enter untapped.', "Sacrifice Clive's Hideaway: Draw a card."):
            self.assertEqual(hideaway.amounts(other), [])
        self.assertEqual(hideaway.amounts('Hideaway (This land enters tapped.)'), [4])

    def test_so_o_watcher_devolve_para_a_mao(self):
        self.assertEqual([name for name in CARDS if hideaway.goes_to_hand(text(name))], ['Watcher for Tomorrow'])
        self.assertTrue(all(hideaway.play_line(text(name)) for name in CARDS))


class HideawayBase(AutopayBase):
    def setUp(self):
        super().setUp()
        consumers._card_cache.clear()
        # Biblioteca com nomes que nao se confundem: Segredo0 no topo
        for gp, prefix in ((self.a, 'Segredo'), (self.b, 'Alheio')):
            GameObject.objects.filter(game=self.game, owner=gp, zone='library').delete()
            for index in range(8):
                GameObject.objects.create(
                    game=self.game, owner=gp, controller=gp, zone='library', zone_position=index,
                    card=card(f'{prefix}{index}', 'Creature \u2014 Bear', text=f'Texto{prefix}{index}', power='2', toughness='2',
                              image_small=f'https://img/{prefix}{index}-s.jpg', image_normal=f'https://img/{prefix}{index}.jpg'))

    def library(self, gp=None):
        return list(GameObject.objects.filter(game=self.game, owner=gp or self.a, zone='library').select_related('card').order_by('zone_position'))

    def source(self, name='Mosswort Bridge', gp=None, zone='hand'):
        gp = gp or self.a
        return GameObject.objects.create(game=self.game, card=card(name, CARDS[name][0], text=text(name), power='1', toughness='1'),
                                         owner=gp, controller=gp, zone=zone)

    def enter(self, name='Mosswort Bridge', gp=None):
        obj = self.source(name, gp)
        result = self.act(gp or self.a, 'move_card', {'object_id': str(obj.id), 'zone': 'battlefield'})
        self.assertTrue(result['success'], result)
        return obj

    def hide(self, source, index=1, gp=None):
        gp = gp or self.a
        look = self.act(gp, 'hideaway_look', {'source': str(source.id)})
        self.assertTrue(look['success'] and look['private'], look)
        chosen = look['cards'][index]
        result = self.act(gp, 'hideaway_hide', {'source': str(source.id), 'card_id': chosen['id']})
        self.assertTrue(result['success'], result)
        return GameObject.objects.select_related('card').get(id=chosen['id'])

    def seen(self, gp=None):
        """O que chega a cada um: o estado filtrado do assento (None = quem assiste)."""
        return consumers.state_for_seat(self.state(gp or self.a), gp.seat_position if gp else None)

    def table(self):
        return Game.objects.get(id=self.game.id).table_state or {}


class ChoiceTests(HideawayBase):
    def test_entrar_abre_a_escolha_e_so_quem_controla_ve_as_cartas(self):
        bridge = self.enter()
        pending = self.seen(self.a)['hideaway']['pending']
        self.assertEqual(pending, [{'source': str(bridge.id), 'seat': self.a.seat_position, 'count': 4, 'times': 1, 'name': 'Mosswort Bridge'}])
        for viewer in (self.a, self.b, None):
            self.assertNotIn('Segredo', json.dumps(self.seen(viewer)))
        look = self.act(self.a, 'hideaway_look', {'source': str(bridge.id)})
        self.assertEqual([one['name'] for one in look['cards']], ['Segredo0', 'Segredo1', 'Segredo2', 'Segredo3'])
        self.assertTrue(look['private'])
        for action in ('hideaway_look', 'hideaway_hide', 'hideaway_peek', 'hideaway_play', 'hideaway_ask', 'hideaway_skip'):
            refused = self.act(self.b, action, {'source': str(bridge.id), 'card_id': look['cards'][0]['id']})
            self.assertFalse(refused['success'], action)
            self.assertNotIn('Segredo', json.dumps(refused))

    def test_esconde_uma_e_o_resto_vai_para_o_fundo(self):
        bridge = self.enter()
        chosen = self.hide(bridge, 2)
        self.assertEqual((chosen.zone, chosen.is_face_down, chosen.card.name), ('exile', True, 'Segredo2'))
        names = [obj.card.name for obj in self.library()]
        self.assertEqual(names[:4], ['Segredo4', 'Segredo5', 'Segredo6', 'Segredo7'])
        self.assertEqual(set(names[4:]), {'Segredo0', 'Segredo1', 'Segredo3'})
        self.assertEqual([obj.id for obj in hideaway.hidden_by(self.game, bridge.id)], [chosen.id])
        state = self.seen(self.a)['hideaway']
        self.assertEqual(state['pending'], [])
        self.assertEqual(state['sources'][str(bridge.id)]['cards'], [str(chosen.id)])

    def test_ninguem_fica_sabendo_qual_foi(self):
        bridge = self.enter()
        chosen = self.hide(bridge, 1)
        for viewer in (self.a, self.b, None):
            shown = self.seen(viewer)
            body = json.dumps(shown)
            for secret in ('Segredo', 'https://img/'):
                self.assertNotIn(secret, body)
            back = shown['zones_data'][self.a.seat_position]['exile'][0]
            self.assertEqual((back['id'], back['name'], back['card_id'], back['is_face_down']),
                             (str(chosen.id), consumers.FACE_DOWN_NAME, None, True))
        self.assertNotIn('Segredo', json.dumps([list(GameAction.objects.filter(game=self.game).values_list('display_text', 'data'))], default=str))
        self.assertNotIn('Segredo', json.dumps(self.table()))
        peek = self.act(self.a, 'hideaway_peek', {'source': str(bridge.id)})
        self.assertEqual(([one['name'] for one in peek['cards']], peek['private']), (['Segredo1'], True))

    def test_recarregar_no_meio_nao_perde_a_escolha_e_o_desfazer_nao_revela(self):
        bridge = self.enter()
        for _ in range(2):      # duas paginas novas: a escolha continua la, com as mesmas cartas
            self.assertEqual(len(self.seen(self.a)['hideaway']['pending']), 1)
            self.assertEqual(self.act(self.a, 'hideaway_look', {'source': str(bridge.id)})['cards'][0]['name'], 'Segredo0')
        self.hide(bridge)
        self.assertFalse(self.act(self.a, 'undo')['success'])     # o fundo foi embaralhado
        self.assertFalse(self.act(self.a, 'hideaway_hide', {'source': str(bridge.id), 'card_id': str(self.library()[0].id)})['success'])

    def test_desfazer_a_entrada_tira_a_escolha(self):
        self.enter()
        self.assertTrue(self.act(self.a, 'undo')['success'])
        self.assertIsNone(self.seen(self.a)['hideaway'])

    def test_so_vale_carta_do_topo(self):
        bridge = self.enter()
        deep, other = self.library()[6], self.library(self.b)[0]
        for bad in (deep.id, other.id, 'x', None):
            self.assertFalse(self.act(self.a, 'hideaway_hide', {'source': str(bridge.id), 'card_id': str(bad)})['success'])
        self.assertEqual(len(self.library()), 8)

    def test_ursine_esconde_duas_vezes(self):
        bear = self.enter('Evercoat Ursine')
        self.assertEqual(self.seen(self.a)['hideaway']['pending'][0]['times'], 2)
        one = self.hide(bear, 0)
        self.assertEqual(self.seen(self.a)['hideaway']['pending'][0]['times'], 1)
        two = self.hide(bear, 0)
        self.assertEqual((one.card.name, two.card.name), ('Segredo0', 'Segredo3'))
        self.assertEqual([obj.id for obj in hideaway.hidden_by(self.game, bear.id)], [one.id, two.id])
        # jogar pede qual das duas; a outra continua escondida
        self.assertFalse(self.act(self.a, 'hideaway_play', {'source': str(bear.id)})['success'])
        self.assertTrue(self.act(self.a, 'hideaway_play', {'source': str(bear.id), 'card_id': str(two.id)})['success'])
        self.assertEqual([obj.id for obj in hideaway.hidden_by(self.game, bear.id)], [one.id])

    def test_biblioteca_curta_ou_vazia(self):
        GameObject.objects.filter(id__in=[obj.id for obj in self.library()[2:]]).delete()
        bridge = self.enter()
        self.assertEqual(len(self.act(self.a, 'hideaway_look', {'source': str(bridge.id)})['cards']), 2)
        self.hide(bridge, 0)
        self.library()[0].delete()
        other = self.enter('Shelldock Isle')
        self.assertEqual(self.act(self.a, 'hideaway_look', {'source': str(other.id)})['cards'], [])
        self.assertTrue(self.act(self.a, 'hideaway_skip', {'source': str(other.id)})['success'])
        self.assertEqual(self.seen(self.a)['hideaway']['pending'], [])

    def test_copia_tambem_esconde_e_carta_comum_nao(self):
        bridge = self.enter()
        self.hide(bridge)
        self.act(self.a, 'copy_object', {'object_id': str(bridge.id), 'count': 2})
        self.assertEqual(len(self.seen(self.a)['hideaway']['pending']), 2)
        plain = GameObject.objects.create(game=self.game, card=card('Urso', 'Creature'), owner=self.b, controller=self.b, zone='hand')
        self.act(self.b, 'move_card', {'object_id': str(plain.id), 'zone': 'battlefield'})
        self.assertEqual(len(self.seen(self.a)['hideaway']['pending']), 2)

    def test_virada_para_baixo_nao_pergunta_e_a_que_ja_estava_no_campo_pode_pedir(self):
        down = self.source()
        self.act(self.a, 'move_card', {'object_id': str(down.id), 'zone': 'battlefield', 'face_down': True})
        self.assertIsNone(self.seen(self.a)['hideaway'])
        self.assertFalse(self.act(self.a, 'hideaway_ask', {'source': str(down.id)})['success'])
        old = self.source(zone='battlefield')
        self.assertTrue(self.act(self.a, 'hideaway_ask', {'source': str(old.id)})['success'])
        self.hide(old)

    def test_bot_nao_recebe_a_pergunta(self):
        from engine.bot import seats
        PlayerProfile.objects.filter(id=self.b.player_id).update(is_bot=True)
        seats._bot_gp.clear()
        self.addCleanup(seats._bot_gp.clear)
        self.enter(gp=self.b)
        self.assertNotIn(hideaway.KEY, self.table())


class PlayTests(HideawayBase):
    def test_jogar_a_permanente(self):
        bridge = self.enter()
        chosen = self.hide(bridge, 1)
        result = self.act(self.a, 'hideaway_play', {'source': str(bridge.id)})
        self.assertTrue(result['success'], result)
        obj = self.fresh(chosen)
        self.assertEqual((obj.zone, obj.is_face_down, obj.controller_id), ('battlefield', False, self.a.id))
        self.assertIn(f'{self.a.player.nickname} jogou Segredo1, escondida por Mosswort Bridge', self.log_texts())
        self.assertIsNone(self.seen(self.a)['hideaway'])
        self.assertTrue(self.act(self.a, 'undo')['success'])
        self.assertEqual((self.fresh(chosen).zone, self.fresh(chosen).is_face_down), ('exile', True))
        self.assertEqual([one.id for one in hideaway.hidden_by(self.game, bridge.id)], [chosen.id])

    def test_magica_espera_o_resolver_e_terreno_entra(self):
        bridge = self.enter()
        top = self.library()
        type(top[0].card).objects.filter(id=top[0].card_id).update(type_line='Sorcery')
        spell = self.hide(bridge, 0)
        self.act(self.a, 'hideaway_play', {'source': str(bridge.id)})
        self.assertIn(str(spell.id), self.state(self.a)['resolving'])
        self.act(self.a, 'resolve_spell', {'object_id': str(spell.id)})
        self.assertEqual(self.fresh(spell).zone, 'graveyard')
        isle = self.enter('Shelldock Isle')
        top = self.library()
        type(top[0].card).objects.filter(id=top[0].card_id).update(type_line='Land')
        land = self.hide(isle, 0)
        self.act(self.a, 'hideaway_play', {'source': str(isle.id)})
        self.assertEqual((self.fresh(land).zone, self.fresh(land).battlefield_row), ('battlefield', 'lands'))

    def test_quem_controla_a_fonte_agora_e_quem_ve_e_joga(self):
        bridge = self.enter()
        chosen = self.hide(bridge)
        self.act(self.a, 'move_card', {'object_id': str(bridge.id), 'zone': 'battlefield', 'target_seat': self.b.seat_position})
        self.assertFalse(self.act(self.a, 'hideaway_peek', {'source': str(bridge.id)})['success'])
        self.assertEqual(len(self.act(self.b, 'hideaway_peek', {'source': str(bridge.id)})['cards']), 1)
        self.assertTrue(self.act(self.b, 'hideaway_play', {'source': str(bridge.id)})['success'])
        self.assertEqual((self.fresh(chosen).controller_id, self.fresh(chosen).owner_id), (self.b.id, self.a.id))

    def test_watcher_devolve_para_a_mao(self):
        watcher = self.enter('Watcher for Tomorrow')
        chosen = self.hide(watcher, 3)
        self.act(self.a, 'move_card', {'object_id': str(watcher.id), 'zone': 'graveyard'})
        self.assertEqual((self.fresh(chosen).zone, self.fresh(chosen).is_face_down), ('hand', False))
        self.assertIn(f'A carta escondida foi para a mão de {self.a.player.nickname}', self.log_texts())
        self.assertNotIn('Segredo', json.dumps(self.seen(self.b)))
        self.assertNotIn(hideaway.KEY, self.table())
        self.assertTrue(self.act(self.a, 'undo')['success'])
        self.assertEqual((self.fresh(chosen).zone, len(hideaway.hidden_by(self.game, watcher.id))), ('exile', 1))

    def test_fonte_que_sai_solta_a_carta_que_continua_escondida(self):
        bridge = self.enter()
        chosen = self.hide(bridge)
        self.act(self.a, 'put_bottom', {'object_id': str(bridge.id)})     # outro caminho, que nao e o move_card
        self.assertNotIn(hideaway.KEY, self.table())
        self.assertEqual((self.fresh(chosen).zone, self.fresh(chosen).is_face_down), ('exile', True))
        self.assertNotIn('Segredo', json.dumps(self.seen(self.a)))
        # voltou ao campo: e outra, com escolha nova
        self.act(self.a, 'move_card', {'object_id': str(bridge.id), 'zone': 'battlefield'})
        self.assertEqual(len(self.seen(self.a)['hideaway']['pending']), 1)
        self.assertEqual(self.seen(self.a)['hideaway']['sources'], {})

    def test_mexer_na_escondida_por_fora_nao_diz_o_nome(self):
        for action, extra in (('move_card', {'zone': 'hand'}), ('move_card', {'zone': 'exile'}), ('put_top', {}), ('put_bottom', {}), ('shuffle_into', {})):
            bridge = self.enter()
            chosen = self.hide(bridge, 0)
            self.assertTrue(self.act(self.a, action, {'object_id': str(chosen.id), **extra})['success'])
            self.assertNotIn('Segredo', ' '.join(self.log_texts()), action)
            self.assertNotIn('Segredo', json.dumps(self.seen(self.b)))
            self.assertEqual(self.fresh(chosen).is_face_down, extra.get('zone') == 'exile')
            self.act(self.a, 'move_card', {'object_id': str(bridge.id), 'zone': 'graveyard'})

    def test_contrato_do_bot(self):
        bridge = self.source(zone='battlefield')
        top = self.library()[:4]
        hideaway.hide(self.game, self.a, bridge, top[2], top, random.Random(1))
        self.assertEqual([obj.id for obj in hideaway.hidden_by(self.game, bridge.id)], [top[2].id])
        self.assertEqual(len(self.library()), 7)
        hideaway.release(self.game, bridge.id, top[2].id)
        self.assertEqual(hideaway.hidden_by(self.game, bridge.id), [])


class ConditionTests(HideawayBase):
    def met(self, name, gp=None):
        source = getattr(self, '_source', None) or self.source(zone='battlefield')
        self._source = source
        return hideaway.condition(self.game, gp or self.a, source, text(name))

    def creature(self, power, type_line='Creature', gp=None):
        gp = gp or self.a
        return GameObject.objects.create(game=self.game, owner=gp, controller=gp, zone='battlefield',
                                         card=card(f'Bicho{power}', type_line, power=str(power), toughness='1'))

    def fill(self, zone, count, gp=None):
        gp = gp or self.a
        made = card('Cheia', 'Sorcery')
        GameObject.objects.bulk_create([GameObject(game=self.game, card=made, owner=gp, controller=gp, zone=zone) for _ in range(count)])

    def test_poder_e_quantidade_de_criaturas(self):
        self.creature(6)
        self.creature(3, 'Legendary Creature')
        self.creature(9, gp=self.b)
        self.assertEqual((self.met('Mosswort Bridge'), self.met('Fight Rigging'), self.met("Collector's Cage")), (False, False, False))
        grown = self.creature(1, 'Legendary Creature')
        self.assertEqual((self.met('Mosswort Bridge'), self.met('Fight Rigging'), self.met("Collector's Cage")), (True, False, True))
        GameObject.objects.filter(id=grown.id).update(counters={'+1/+1': 6})
        self.assertTrue(self.met('Fight Rigging'))
        self.assertEqual((self.met('Rabble Rousing'), self.met("Clive's Hideaway")), (False, False))
        for _ in range(2):
            self.creature(1, 'Legendary Creature')
        self.assertTrue(self.met("Clive's Hideaway"))
        for _ in range(5):
            self.creature(1)
        self.assertTrue(self.met('Rabble Rousing'))

    def test_contagem_de_cartas(self):
        self.assertTrue(self.met('Howltooth Hollow'))
        self.fill('hand', 9)
        self.assertEqual((self.met('Howltooth Hollow'), self.met('Wiretapping')), (False, True))
        self.assertEqual((self.met('Wiretapping', self.b), self.met('Cemetery Tampering')), (False, False))
        self.fill('graveyard', 20)
        self.assertTrue(self.met('Cemetery Tampering'))
        self.assertTrue(self.met('Shelldock Isle'))
        for gp in (self.a, self.b):
            self.fill('library', 20, gp)
        self.assertFalse(self.met('Shelldock Isle'))

    def test_o_que_a_mesa_nao_sabe_e_none(self):
        for name in ('Evercoat Ursine', "Smuggler's Buggy", 'Spinerock Knoll', 'Widespread Thieving', 'Windbrisk Heights', 'Watcher for Tomorrow'):
            self.assertIsNone(self.met(name), name)
        ids = [str(self.creature(1).id) for _ in range(3)]
        self.assertTrue(self.act(self.a, 'declare_attack', {'object_ids': ids, 'target_seat': self.b.seat_position})['success'])
        self.assertTrue(self.met('Windbrisk Heights'))
        self.assertIsNone(self.met('Windbrisk Heights', self.b))

    def test_a_mesa_recebe_a_conta(self):
        bridge = self.enter()
        self.hide(bridge)
        entry = self.seen(self.a)['hideaway']['sources'][str(bridge.id)]
        self.assertEqual((entry['met'], entry['why']), (False, 'Poder total das suas criaturas: 0 de 10'))
        self.creature(10)
        self.assertTrue(self.seen(self.b)['hideaway']['sources'][str(bridge.id)]['met'])


class ReplayTests(HideawayBase):
    def test_o_replay_mostra_o_verso_e_so_diz_o_nome_quando_e_jogada(self):
        table = Table(self, players=2, hand=0, library=12)
        a = table.seats[0]
        self.game = table.game
        names = [obj.card.name for obj in self.library(a)]
        source = GameObject.objects.create(game=self.game, card=card('Mosswort Bridge', 'Land', text=text('Mosswort Bridge')),
                                           owner=a, controller=a, zone='hand')
        table.act(a, 'next_turn')
        table.act(table.active(), 'next_turn')
        table.act(a, 'move_card', {'object_id': str(source.id), 'zone': 'battlefield'})
        top = table.act(a, 'hideaway_look', {'source': str(source.id)})['cards']
        table.act(a, 'hideaway_hide', {'source': str(source.id), 'card_id': top[1]['id']})
        table.act(a, 'next_turn')
        frame = table.raw_frames()[max(table.raw_frames())]
        self.assertEqual(frame['players'][0]['ex'], [{'fd': 1}])
        self.assertNotIn(top[1]['name'], json.dumps(table.data(), default=str))
        self.assertIn(top[1]['name'], names)
        table.act(table.active(), 'next_turn')
        table.act(a, 'hideaway_play', {'source': str(source.id)})
        table.act(a, 'next_turn')
        report = rebuild(self, table.data(), table.raw_frames())
        self.assertEqual([fix for _, _, fix in report], [0] * len(report), report)
