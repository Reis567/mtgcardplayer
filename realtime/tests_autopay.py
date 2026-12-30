"""AUTOPAY: testes do Assistente de Jogo na mesa (acoes do servidor).

O calculo puro (custos, fontes, combinacoes) esta em engine/assist/tests.py. Aqui fica o que
depende da partida gravada: previa que nao muda nada, confirmacao que aplica tudo de uma vez,
dano das fontes, reserva de mana, duplo clique, mesa que mudou, desfazer e Auto-Pay desligado.
Os numeros nos nomes sao os dos testes pedidos na especificacao (secao 13).
"""
import json
import uuid

from django.test import TransactionTestCase

from accounts.models import PlayerProfile
from cards.models import Card
from game.models import Game, GameAction, GameObject, GamePlayer

from . import consumers
from . import tests as base
from .tests import make_game

LAND_TEXT = {'Plains': 'W', 'Island': 'U', 'Swamp': 'B', 'Mountain': 'R', 'Forest': 'G'}
ORACLE = {
    'Sol Ring': ('Artifact', '{T}: Add {C}{C}.'),
    'Arcane Signet': ('Artifact', "{T}: Add one mana of any color in your commander's color identity."),
    'Command Tower': ('Land', "{T}: Add one mana of any color in your commander's color identity."),
    'Ancient Tomb': ('Land', '{T}: Add {C}{C}. This land deals 2 damage to you.'),
    'City of Brass': ('Land', 'Whenever this land becomes tapped, it deals 1 damage to you.\n'
                              '{T}: Add one mana of any color.'),
    'Mana Crypt': ('Artifact', 'At the beginning of your upkeep, flip a coin. If you lose the flip, this artifact '
                               'deals 3 damage to you.\n{T}: Add {C}{C}.'),
    'Dimir Signet': ('Artifact', '{1}, {T}: Add {U}{B}.'),
    'Llanowar Elves': ('Creature \u2014 Elf Druid', '{T}: Add {G}.'),
    'Chromatic Lantern': ('Artifact', 'Lands you control have "{T}: Add one mana of any color."\n'
                                      '{T}: Add one mana of any color.'),
    'Urborg, Tomb of Yawgmoth': ('Legendary Land', 'Each land is a Swamp in addition to its other land types.'),
    'Blood Moon': ('Enchantment', 'Nonbasic lands are Mountains.'),
    'Darksteel Mutation': ('Enchantment \u2014 Aura', 'Enchant creature\nEnchanted creature is an Insect artifact creature '
                           'with base power and toughness 0/1 and has indestructible, and it loses all other '
                           'abilities, card types, and creature types.'),
    'Prismatic Omen': ('Enchantment', 'Lands you control are every basic land type in addition to their other types.'),
    'Goblin Electromancer': ('Creature \u2014 Goblin Wizard', 'Instant and sorcery spells you cast cost {1} less to cast.'),
    'Thalia, Guardian of Thraben': ('Legendary Creature \u2014 Human Soldier',
                                    'First strike\nNoncreature spells cost {1} more to cast.'),
    "Bontu's Monument": ('Legendary Artifact', 'Black creature spells you cast cost {1} less to cast.'),
    'Forbidden Orchard': ('Land', '{T}: Add one mana of any color.\nWhenever you tap this land for mana, target '
                                  'opponent creates a 1/1 colorless Spirit creature token.'),
    'Evolving Wilds': ('Land', '{T}, Sacrifice this land: Search your library for a basic land card, put it onto '
                               'the battlefield tapped, then shuffle.'),
    'Trinisphere': ('Artifact', 'As long as this artifact is untapped, each spell that would cost less than three '
                                'mana to cast costs three mana to cast.'),
    'Omniscience': ('Enchantment', 'You may cast spells from your hand without paying their mana costs.'),
    'Aluren': ('Enchantment', 'Any player may cast creature spells with mana value 3 or less without paying their '
                              'mana costs and as though they had flash.'),
    'Mystic Gate': ('Land', '{T}: Add {C}.\n{W/U}, {T}: Add {W}{W}, {W}{U}, or {U}{U}.'),
    'Bloom Tender': ('Creature \u2014 Elf Druid', '{T}: For each color among permanents you control, add one mana '
                                                  'of that color.'),
    'Reliquary Tower': ('Land', 'You have no maximum hand size.\n{T}: Add {C}.'),
    'Null Rod': ('Artifact', "Activated abilities of artifacts can't be activated."),
    'Karn, the Great Creator': ('Legendary Planeswalker \u2014 Karn',
                                "Activated abilities of artifacts your opponents control can't be activated.\n"
                                '+1: Until your next turn, up to one target noncreature artifact becomes an artifact '
                                'creature with power and toughness each equal to its mana value.\n'
                                '\u22122: You may reveal an artifact card you own from outside the game or choose a '
                                'face-up artifact card you own in exile. Put that card into your hand.'),
    'Cursed Totem': ('Artifact', "Activated abilities of creatures can't be activated."),
    'Harbinger of the Seas': ('Creature \u2014 Merfolk Wizard', 'Nonbasic lands are Islands.'),
    'Celestial Dawn': ('Enchantment', 'Lands you control are Plains.\nNonland permanents you control are white. The '
                                      "same is true for spells you control and nonland cards you own that aren't on "
                                      'the battlefield.\nYou may spend white mana as though it were mana of any '
                                      'color. You may spend other mana only as though it were colorless mana.'),
    'Yasharn, Implacable Earth': ('Legendary Creature \u2014 Elemental Boar',
                                  'When Yasharn enters, search your library for a basic Forest card and a basic '
                                  'Plains card, reveal those cards, put them into your hand, then shuffle.\n'
                                  "Players can't pay life or sacrifice nonland permanents to cast spells or "
                                  'activate abilities.'),
    "Karn's Sylex": ('Legendary Artifact', "Karn's Sylex enters tapped.\nPlayers can't pay life to cast spells or to "
                                           "activate abilities that aren't mana abilities.\n{X}, {T}, Exile Karn's "
                                           'Sylex: Destroy each nonland permanent with mana value X or less. Activate '
                                           'only as a sorcery.'),
    'Mana Confluence': ('Land', '{T}, Pay 1 life: Add one mana of any color.'),
    'Contamination': ('Enchantment', 'At the beginning of your upkeep, sacrifice this enchantment unless you '
                                     'sacrifice a creature.\nIf a land is tapped for mana, it produces {B} instead of '
                                     'any other type and amount.'),
    'Manabarbs': ('Enchantment', 'Whenever a player taps a land for mana, this enchantment deals 1 damage to that player.'),
    "Mirari's Wake": ('Enchantment', 'Creatures you control get +1/+1.\nWhenever you tap a land for mana, add one '
                                     'mana of any type that land produced.'),
    'Imprisoned in the Moon': ('Enchantment \u2014 Aura', 'Enchant creature, land, or planeswalker\nEnchanted permanent '
                                                          'is a colorless land with "{T}: Add {C}" and loses all other '
                                                          'card types and abilities.'),
    'Joraga Treespeaker': ('Creature \u2014 Elf Druid',
                           'Level up {1}{G} ({1}{G}: Put a level counter on this. Level up only as a sorcery.)\n'
                           'LEVEL 1-4\n1/2\n{T}: Add {G}{G}.\nLEVEL 5+\n1/4\n'
                           'Elves you control have "{T}: Add {G}{G}."'),
}


def card(name, type_line='Sorcery', mana_cost='', text='', colors='', **extra):
    return Card.objects.create(
        scryfall_id=uuid.uuid4(), name=name, type_line=type_line, mana_cost=mana_cost, oracle_text=text,
        colors=colors, set_code='tst', set_name='Teste', rarity='common', **extra)


class AutopayBase(TransactionTestCase):
    players = 2

    def setUp(self):
        for store in (consumers._presence, consumers._game_conns, consumers._recent_cids, consumers._undo,
                      consumers._autopay_keys):
            store.clear()
        self.game, self.seats = make_game(players=self.players, hand=0, library=6)
        self.a, self.b = self.seats[0], self.seats[1]
        # Comandante de A azul e vermelho: e o que a Command Tower e o Arcane Signet geram
        Card.objects.filter(id=self.a.deck.commander_id).update(color_identity='R,U', mana_cost='{2}{U}{R}', colors='R,U')
        self.keys = 0

    # ----- montar a mesa
    def permanent(self, gp, name, tapped=False, **extra):
        if name in LAND_TEXT:
            made = card(name, 'Basic Land \u2014 %s' % name, text='({T}: Add {%s}.)' % LAND_TEXT[name])
        else:
            type_line, text = ORACLE[name]
            made = card(name, type_line, text=text, **extra.pop('card', {}))
        return GameObject.objects.create(game=self.game, card=made, owner=gp, controller=gp, zone='battlefield',
                                         is_tapped=tapped, **extra)

    def in_hand(self, gp, name, mana_cost, type_line='Sorcery', **extra):
        made = card(name, type_line, mana_cost=mana_cost, **extra)
        return GameObject.objects.create(game=self.game, card=made, owner=gp, controller=gp, zone='hand')

    # ----- jogar
    def consumer(self, gp):
        consumer = consumers.GameConsumer()
        consumer.game_id = str(gp.game_id)
        consumer.player_id = str(gp.player_id)
        consumer.seat = gp.seat_position
        return consumer

    def act(self, gp, action, data=None, cid=None, consumer=None):
        run = consumers.GameConsumer.__dict__['execute_game_action'].func
        return run(consumer or self.consumer(gp), action, {} if data is None else data, cid)

    def preview(self, gp, obj, **request):
        result = self.act(gp, 'autopay_preview', {'object_id': str(obj.id), **request})
        self.assertTrue(result['success'], result)
        self.assertTrue(result['private'])
        return result['preview']

    def new_key(self):
        self.keys += 1
        return 'chave-teste-%d' % self.keys

    def confirm(self, gp, obj, preview, key=None, **extra):
        data = {'object_id': str(obj.id), 'rev': preview['rev'], 'sig': preview['sig'],
                'key': key or self.new_key(), **preview['request'], **extra}
        return self.act(gp, 'autopay_confirm', data)

    def pay(self, gp, obj, **request):
        preview = self.preview(gp, obj, **request)
        result = self.confirm(gp, obj, preview)
        self.assertTrue(result['success'], result)
        return preview

    # ----- conferir
    def state(self, gp=None):
        return consumers.GameConsumer.__dict__['get_game_state'].func(self.consumer(gp or self.a))

    def pool(self, gp=None):
        table = Game.objects.get(id=self.game.id).table_state or {}
        saved = (table.get('mana') or {}).get(str((gp or self.a).seat_position)) or {}
        return {mana: amount for mana, amount in saved.items() if amount}

    def life(self, gp=None):
        return GamePlayer.objects.get(id=(gp or self.a).id).life

    def fresh(self, obj):
        return GameObject.objects.get(id=obj.id)

    def log_texts(self):
        return list(GameAction.objects.filter(game=self.game).order_by('id').values_list('display_text', flat=True))

    def snapshot(self):
        """Tudo o que um pagamento pode mudar, para provar que nada mudou."""
        objects = sorted(GameObject.objects.filter(game=self.game).values_list(
            'id', 'zone', 'is_tapped', 'is_transformed', 'commander_cast_count', 'battlefield_row'))
        lives = sorted(GamePlayer.objects.filter(game=self.game).values_list('seat_position', 'life', 'is_alive'))
        return objects, lives, json.dumps(Game.objects.get(id=self.game.id).table_state, sort_keys=True)

    def tapped_ids(self, preview):
        return [tap['id'] for tap in preview['plan']['taps']]


class AutopayPaymentTests(AutopayBase):
    def test_01_previa_nao_muda_nada_e_a_confirmacao_aplica_tudo(self):
        lands = [self.permanent(self.a, 'Forest') for _ in range(3)]
        spell = self.in_hand(self.a, 'Cultivate', '{2}{G}', colors='G')
        before = self.snapshot()
        actions = GameAction.objects.filter(game=self.game).count()
        preview = self.preview(self.a, spell)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(GameAction.objects.filter(game=self.game).count(), actions)
        self.assertFalse(consumers._undo.get(str(self.game.id)))
        self.assertEqual(preview['cost']['final'], '{2}{G}')
        self.assertEqual(sorted(self.tapped_ids(preview)), sorted(str(land.id) for land in lands))

        result = self.confirm(self.a, spell, preview)
        self.assertTrue(result['success'], result)
        self.assertNotIn('private', result)       # a mesa inteira recebe o estado novo
        self.assertTrue(all(self.fresh(land).is_tapped for land in lands))
        self.assertEqual(self.fresh(spell).zone, 'battlefield')
        self.assertEqual(self.life(), 40)
        self.assertEqual(self.pool(), {})
        texts = self.log_texts()
        nick = self.a.player.nickname
        self.assertEqual(sum(1 for text in texts if text == f'{nick} virou Forest'), 3)
        self.assertIn(f'{nick} conjurou Cultivate', texts)
        summary = [text for text in texts if 'com o Auto-Pay' in text]
        self.assertEqual(len(summary), 1)
        self.assertIn('pagou {2}{G} por Cultivate', summary[0])
        self.assertTrue(summary[0].endswith(': virou 3 Forest'), summary[0])    # fontes iguais juntas, sem cortar
        entry = GameAction.objects.get(game=self.game, action_type='cast_spell')
        self.assertEqual(entry.data['sources'], ['Forest', 'Forest', 'Forest'])

    def test_04_05_sol_ring_e_arcane_signet(self):
        ring = self.permanent(self.a, 'Sol Ring')
        signet = self.permanent(self.a, 'Arcane Signet')
        island = self.permanent(self.a, 'Island')
        spell = self.in_hand(self.a, 'Magica vermelha', '{2}{R}', colors='R')
        preview = self.pay(self.a, spell)
        # O vermelho so sai do Signet (identidade U/R do comandante); o Sol Ring paga o generico
        by_id = {tap['id']: tap['mana'] for tap in preview['plan']['taps']}
        self.assertEqual(by_id, {str(ring.id): ['C', 'C'], str(signet.id): ['R']})
        self.assertFalse(self.fresh(island).is_tapped)
        self.assertTrue(self.fresh(ring).is_tapped)
        self.assertTrue(self.fresh(signet).is_tapped)

    def test_06_ancient_tomb_causa_o_dano_na_confirmacao(self):
        tomb = self.permanent(self.a, 'Ancient Tomb')
        spell = self.in_hand(self.a, 'Mind Stone', '{2}', 'Artifact')
        preview = self.preview(self.a, spell)
        plan = preview['plan']
        self.assertEqual((plan['life_loss'], plan['life_after']), (2, 38))
        self.assertEqual(self.life(), 40)                     # so avisou; nada aconteceu ainda
        self.assertTrue(self.confirm(self.a, spell, preview)['success'])
        self.assertEqual(self.life(), 38)
        self.assertTrue(self.fresh(tomb).is_tapped)
        self.assertIn(f'{self.a.player.nickname}: 40 -> 38', self.log_texts())
        self.assertIn('perdeu 2 de vida', [t for t in self.log_texts() if 'Auto-Pay' in t][0])

    def test_07_city_of_brass_causa_o_dano_na_confirmacao(self):
        city = self.permanent(self.a, 'City of Brass')
        self.permanent(self.a, 'Island')
        spell = self.in_hand(self.a, 'Magica verde', '{1}{G}', colors='G')
        preview = self.pay(self.a, spell)
        self.assertEqual(preview['plan']['life_loss'], 1)
        self.assertEqual(self.life(), 39)
        self.assertTrue(self.fresh(city).is_tapped)
        self.assertEqual(self.life(self.b), 40)

    def test_mana_crypt_nao_causa_dano_no_pagamento(self):
        self.permanent(self.a, 'Mana Crypt')
        spell = self.in_hand(self.a, 'Mind Stone', '{2}', 'Artifact')
        self.pay(self.a, spell)
        self.assertEqual(self.life(), 40)

    def test_08_usa_a_reserva_e_guarda_a_sobra(self):
        ring = self.permanent(self.a, 'Sol Ring')
        self.assertTrue(self.act(self.a, 'mana_pool', {'mana': 'G', 'delta': 2})['success'])
        self.assertEqual(self.pool(), {'G': 2})
        spell = self.in_hand(self.a, 'Magica verde', '{1}{G}{G}', colors='G')
        preview = self.pay(self.a, spell)
        self.assertEqual(preview['plan']['pool_used'], {'G': 2})
        # O Sol Ring gera {C}{C}: um paga o generico, o outro fica na reserva
        self.assertTrue(self.fresh(ring).is_tapped)
        self.assertEqual(self.pool(), {'C': 1})
        self.assertEqual(self.state(self.b)['mana_pool']['0']['C'], 1)   # a reserva e publica
        self.assertIn('{G}{G} da reserva', [t for t in self.log_texts() if 'Auto-Pay' in t][0])

    def test_09_combinacao_de_fontes(self):
        island = self.permanent(self.a, 'Island')
        tower = self.permanent(self.a, 'Command Tower')
        ring = self.permanent(self.a, 'Sol Ring')
        mountain = self.permanent(self.a, 'Mountain')
        spell = self.in_hand(self.a, 'Magica azul', '{2}{U}{U}', colors='U')
        self.pay(self.a, spell)
        self.assertTrue(all(self.fresh(obj).is_tapped for obj in (island, tower, ring)))
        self.assertFalse(self.fresh(mountain).is_tapped)

    def test_10_sem_mana_a_confirmacao_e_recusada(self):
        self.permanent(self.a, 'Island')
        spell = self.in_hand(self.a, 'Magica cara', '{3}{G}', colors='G')
        preview = self.preview(self.a, spell)
        self.assertFalse(preview['plan']['payable'])
        self.assertEqual(sorted(preview['plan']['missing']), ['{2}', '{G}'])
        before = self.snapshot()
        result = self.confirm(self.a, spell, preview)
        self.assertEqual((result['success'], result['code']), (False, 'unpayable'))
        self.assertEqual(self.snapshot(), before)

    def test_11_fonte_virada_nao_e_usada(self):
        tapped = self.permanent(self.a, 'Island', tapped=True)
        free = self.permanent(self.a, 'Island')
        spell = self.in_hand(self.a, 'Opt', '{U}', 'Instant', colors='U')
        preview = self.preview(self.a, spell)
        self.assertEqual(self.tapped_ids(preview), [str(free.id)])
        self.assertEqual(preview['tapped_sources'], 1)
        forced = self.preview(self.a, spell, sources=[str(tapped.id)])
        self.assertEqual(forced['invalid_sources'], [str(tapped.id)])
        result = self.confirm(self.a, spell, forced)
        self.assertEqual((result['success'], result['code']), (False, 'invalid'))
        self.assertTrue(self.fresh(tapped).is_tapped)       # nao foi "desvirada" pelo pagamento
        self.assertEqual(self.fresh(spell).zone, 'hand')

    def test_12_fetch_nao_e_fonte_e_pedra_com_custo_nao_se_paga_sozinha(self):
        self.permanent(self.a, 'Evolving Wilds')
        signet = self.permanent(self.a, 'Dimir Signet')
        spell = self.in_hand(self.a, 'Opt', '{U}', 'Instant', colors='U')
        preview = self.preview(self.a, spell)
        # (rodada 4) o Signet e lido, com o custo de ativacao; sem outra mana para ativa-lo, nao ha plano
        self.assertEqual([(source['id'], [option['cost'] for option in source['options']]) for source in preview['sources']],
                         [(str(signet.id), ['{1}'])])
        self.assertFalse(preview['plan']['payable'])
        self.assertEqual(preview['plan']['taps'], [])
        self.assertEqual(preview['unrecognized'], [])

    def test_12_fonte_lida_pela_metade_e_fonte_nao_lida_sao_avisadas(self):
        # Achados do testador: a Bloom Tender sumia; o terreno de filtro virava {C} sem aviso nenhum
        self.permanent(self.a, 'Bloom Tender')
        gate = self.permanent(self.a, 'Mystic Gate')
        self.permanent(self.a, 'Island')
        spell = self.in_hand(self.a, 'Counterspell', '{U}{U}', 'Instant', colors='U')
        preview = self.preview(self.a, spell)
        self.assertEqual(preview['unrecognized'], ['Bloom Tender'])
        # (rodada 4) o terreno de filtro e lido por inteiro: a Ilha paga {W/U} e ele gera {U}{U}
        self.assertEqual(preview['partial'], [])
        self.assertTrue(preview['plan']['payable'])
        entry = [source for source in preview['sources'] if source['id'] == str(gate.id)][0]
        self.assertFalse(entry['partial'])
        self.assertEqual([(option['mana'], option['cost']) for option in entry['options']],
                         [(['C'], ''), (['W', 'W'], '{W/U}'), (['W', 'U'], '{W/U}'), (['U', 'U'], '{W/U}')])
        self.assertEqual([(tap['name'], tap['mana']) for tap in preview['plan']['taps']],
                         [('Island', ['U']), ('Mystic Gate', ['U', 'U'])])

    def test_genericos_gastam_primeiro_a_cor_de_fora_do_deck(self):
        # Comandante azul e vermelho: a Forest so paga generico, entao sai antes das Island
        self.permanent(self.a, 'Island')
        self.permanent(self.a, 'Island')
        self.permanent(self.a, 'Reliquary Tower')
        self.permanent(self.a, 'Forest')
        spell = self.in_hand(self.a, 'Mind Stone', '{2}', 'Artifact')
        preview = self.preview(self.a, spell)
        self.assertEqual(sorted(tap['name'] for tap in preview['plan']['taps']), ['Forest', 'Reliquary Tower'])

    def test_12_efeitos_de_terreno_conhecidos(self):
        forest = self.permanent(self.a, 'Forest')
        spell = self.in_hand(self.a, 'Magica preta', '{B}', colors='B')
        self.assertFalse(self.preview(self.a, spell)['plan']['payable'])
        # Urborg (de qualquer jogador): todo terreno tambem e Pantano
        urborg = self.permanent(self.b, 'Urborg, Tomb of Yawgmoth')
        preview = self.preview(self.a, spell)
        self.assertEqual(self.tapped_ids(preview), [str(forest.id)])
        self.assertEqual(preview['plan']['taps'][0]['mana'], ['B'])
        urborg.delete()
        # Chromatic Lantern so vale para os terrenos de quem a controla
        lantern = self.permanent(self.b, 'Chromatic Lantern')
        self.assertFalse(self.preview(self.a, spell)['plan']['payable'])
        lantern.delete()
        self.permanent(self.a, 'Chromatic Lantern', tapped=True)
        self.assertEqual(self.tapped_ids(self.preview(self.a, spell)), [str(forest.id)])

    def test_12_blood_moon_transforma_terreno_nao_basico_em_montanha(self):
        tomb = self.permanent(self.a, 'Ancient Tomb')
        self.permanent(self.b, 'Blood Moon')
        red = self.in_hand(self.a, 'Shock', '{R}', 'Instant', colors='R')
        preview = self.preview(self.a, red)
        self.assertEqual(self.tapped_ids(preview), [str(tomb.id)])
        self.assertEqual((preview['plan']['taps'][0]['mana'], preview['plan']['life_loss']), (['R'], 0))
        colorless = self.in_hand(self.a, 'Mind Stone', '{2}', 'Artifact')
        self.assertFalse(self.preview(self.a, colorless)['plan']['payable'])

    def test_12_gatilho_ao_virar_fica_por_conta_do_jogador(self):
        orchard = self.permanent(self.a, 'Forbidden Orchard')
        spell = self.in_hand(self.a, 'Opt', '{U}', 'Instant', colors='U')
        preview = self.preview(self.a, spell)
        self.assertFalse(preview['plan']['payable'])                 # nao entra sozinha
        entry = preview['sources'][0]
        self.assertEqual((entry['auto'], bool(entry['warn'])), (False, True))
        chosen = self.preview(self.a, spell, sources=[str(orchard.id)])
        self.assertTrue(chosen['plan']['payable'])
        self.assertTrue(self.confirm(self.a, spell, chosen)['success'])

    def test_14_phyrexiano_com_vida_escolhida(self):
        self.permanent(self.a, 'Island')
        spell = self.in_hand(self.a, 'Dismember', '{1}{B/P}{B/P}', 'Instant', colors='B')
        self.assertFalse(self.preview(self.a, spell)['plan']['payable'])
        preview = self.pay(self.a, spell, phyrexian=[0, 1])
        self.assertEqual(preview['plan']['life_loss'], 4)
        self.assertEqual(self.life(), 36)
        self.assertEqual(self.fresh(spell).zone, 'battlefield')

    def test_15_custo_variavel(self):
        lands = [self.permanent(self.a, 'Mountain') for _ in range(4)]
        spell = self.in_hand(self.a, 'Fireball', '{X}{R}', colors='R')
        zero = self.preview(self.a, spell)
        self.assertEqual((zero['cost']['x'], zero['cost']['x_max']), (0, 3))
        self.pay(self.a, spell, x=2)
        self.assertEqual(sum(1 for land in lands if self.fresh(land).is_tapped), 3)

    def test_16_reducoes_e_aumentos_conhecidos_do_campo(self):
        self.permanent(self.a, 'Goblin Electromancer')
        for _ in range(3):
            self.permanent(self.a, 'Island')
        spell = self.in_hand(self.a, 'Divination', '{2}{U}', colors='U')
        preview = self.preview(self.a, spell)
        self.assertEqual(preview['cost']['final'], '{1}{U}')
        self.assertEqual(preview['cost']['rules'], [{'name': 'Goblin Electromancer', 'amount': -1}])
        # A Thalia do oponente encarece; o Electromancer do oponente nao barateia
        self.permanent(self.b, 'Thalia, Guardian of Thraben')
        self.permanent(self.b, 'Goblin Electromancer')
        preview = self.preview(self.a, spell)
        self.assertEqual(preview['cost']['final'], '{2}{U}')
        self.assertEqual(len(preview['cost']['rules']), 2)
        # Efeito de custo que o Auto-Pay nao calcula: so o aviso, para o jogador ajustar a mao
        self.permanent(self.a, "Bontu's Monument")
        preview = self.preview(self.a, spell)
        self.assertEqual(preview['cost']['final'], '{2}{U}')
        self.assertEqual(preview['cost_warnings'], ["Bontu's Monument"])
        adjusted = self.pay(self.a, spell, adjust=-1)
        self.assertEqual(adjusted['cost']['final'], '{1}{U}')
        self.assertEqual(len(adjusted['plan']['taps']), 2)

    def test_16_trinisphere_e_avisada(self):
        # Achado do testador: propunha pagar {R} por uma magica que custa tres, sem aviso
        self.permanent(self.a, 'Mountain')
        spell = self.in_hand(self.a, 'Lightning Bolt', '{R}', 'Instant', colors='R')
        self.assertEqual(self.preview(self.a, spell)['cost_warnings'], [])
        self.permanent(self.b, 'Trinisphere')      # a do oponente tambem vale
        self.assertEqual(self.preview(self.a, spell)['cost_warnings'], ['Trinisphere'])

    def test_16_outro_jeito_de_pagar_na_mesa_e_avisado(self):
        self.permanent(self.a, 'Island')
        spell = self.in_hand(self.a, 'Opt', '{U}', 'Instant', colors='U')
        self.assertEqual(self.preview(self.a, spell)['alt_costs'], [])
        self.permanent(self.b, 'Omniscience')      # a do oponente e so dele
        self.assertEqual(self.preview(self.a, spell)['alt_costs'], [])
        self.permanent(self.b, 'Aluren')           # "any player": vale para todos
        self.permanent(self.a, 'Omniscience')
        preview = self.preview(self.a, spell)
        self.assertEqual(sorted(preview['alt_costs']), ['Aluren', 'Omniscience'])
        # O Auto-Pay continua cobrando o custo normal: quem decide usar o outro jeito e o jogador
        self.assertEqual(preview['cost']['final'], '{U}')

    def test_16_imposto_do_comandante(self):
        commander = GameObject.objects.get(game=self.game, owner=self.a, is_commander=True)
        GameObject.objects.filter(id=commander.id).update(commander_cast_count=1)
        for name in ('Island', 'Mountain', 'Island', 'Mountain', 'Island', 'Mountain'):
            self.permanent(self.a, name)
        preview = self.preview(self.a, commander)
        self.assertEqual((preview['cost']['tax'], preview['cost']['final']), (2, '{4}{U}{R}'))
        self.assertEqual(preview['zone'], 'command')
        self.assertTrue(self.confirm(self.a, commander, preview)['success'])
        commander = self.fresh(commander)
        self.assertEqual((commander.zone, commander.commander_cast_count), ('battlefield', 2))

    def test_criatura_que_acabou_de_entrar_nao_e_usada_sozinha(self):
        elves_card = card('Llanowar Elves', 'Creature \u2014 Elf Druid', mana_cost='{G}', text='{T}: Add {G}.', colors='G')
        elves = GameObject.objects.create(game=self.game, card=elves_card, owner=self.a, controller=self.a, zone='hand')
        self.assertTrue(self.act(self.a, 'move_card', {'object_id': str(elves.id), 'zone': 'battlefield'})['success'])
        spell = self.in_hand(self.a, 'Magica verde', '{G}', colors='G')
        preview = self.preview(self.a, spell)
        self.assertFalse(preview['plan']['payable'])
        entry = preview['sources'][0]
        self.assertEqual((entry['kind'], entry['auto']), ('creature', False))
        self.assertIn('enjoo', entry['warn'])
        self.assertNotIn('offer', preview)      # fonte em duvida nao e oferecida: so o jogador sabe se ela pode virar
        # O jogador pode escolher usar assim mesmo (pressa dada por outra carta, por exemplo)
        chosen = self.preview(self.a, spell, sources=[str(elves.id)])
        self.assertTrue(chosen['plan']['payable'])
        # Uma volta inteira da mesa depois, ja nao ha duvida
        Game.objects.filter(id=self.game.id).update(turn_number=1 + self.players)
        later = self.preview(self.a, spell)
        self.assertTrue(later['plan']['payable'])
        self.assertTrue(later['sources'][0]['auto'])

    def test_carta_de_duas_faces_entra_com_a_face_escolhida(self):
        for name in ('Swamp', 'Mountain', 'Swamp', 'Mountain', 'Swamp', 'Mountain', 'Swamp'):
            self.permanent(self.a, name)
        valki = self.in_hand(
            self.a, 'Valki, God of Lies // Tibalt, Cosmic Impostor', '{1}{B}',
            'Legendary Creature \u2014 God // Legendary Planeswalker \u2014 Tibalt', layout='modal_dfc',
            back_face_name='Tibalt, Cosmic Impostor', back_face_mana_cost='{5}{B}{R}',
            back_face_type_line='Legendary Planeswalker \u2014 Tibalt')
        front = self.preview(self.a, valki)
        self.assertEqual([face['name'] for face in front['faces']], ['Valki, God of Lies', 'Tibalt, Cosmic Impostor'])
        self.assertEqual(front['cost']['final'], '{1}{B}')
        back = self.pay(self.a, valki, face=1)
        self.assertEqual(back['cost']['final'], '{5}{B}{R}')
        valki = self.fresh(valki)
        self.assertEqual((valki.zone, valki.is_transformed), ('battlefield', True))

    def test_terreno_e_carta_sem_custo_ficam_para_o_jogador(self):
        land = self.in_hand(self.a, 'Forest', '', 'Basic Land \u2014 Forest')
        preview = self.preview(self.a, land)
        self.assertEqual(preview['manual']['code'], 'land')
        result = self.confirm(self.a, land, preview)
        self.assertEqual((result['success'], result['code']), (False, 'manual'))
        self.assertEqual(self.fresh(land).zone, 'hand')
        snow = self.in_hand(self.a, 'Carta de neve', '{S}{S}', 'Creature')
        self.assertEqual(self.preview(self.a, snow)['manual']['code'], 'symbol')

    def test_pagamento_que_mata_pede_confirmacao_a_parte(self):
        GamePlayer.objects.filter(id=self.a.id).update(life=2)
        self.permanent(self.a, 'Ancient Tomb')
        spell = self.in_hand(self.a, 'Mind Stone', '{2}', 'Artifact')
        preview = self.preview(self.a, spell)
        self.assertTrue(preview['plan']['lethal'])
        result = self.confirm(self.a, spell, preview)
        self.assertEqual((result['success'], result['code']), (False, 'lethal'))
        self.assertEqual(self.life(), 2)
        self.assertTrue(self.confirm(self.a, spell, preview, lethal_ok=True)['success'])
        self.assertEqual(self.life(), 0)

    def test_fileira_escolhida_ao_soltar_a_carta(self):
        self.permanent(self.a, 'Island')
        spell = self.in_hand(self.a, 'Opt', '{U}', 'Instant', colors='U')
        preview = self.preview(self.a, spell)
        self.assertTrue(self.confirm(self.a, spell, preview, row='lands')['success'])
        self.assertEqual(self.fresh(spell).battlefield_row, 'lands')


class AutopayTableEffectTests(AutopayBase):
    """AUTOPAY-15 a 18: efeitos do campo que desligam ou trocam a mana das fontes."""

    def entry(self, preview, obj):
        return [source for source in preview['sources'] if source['id'] == str(obj.id)][0]

    def test_null_rod_desliga_os_artefatos(self):
        ring = self.permanent(self.a, 'Sol Ring')
        stone = self.in_hand(self.a, 'Mind Stone', '{2}', 'Artifact')
        self.assertTrue(self.preview(self.a, stone)['plan']['payable'])
        self.permanent(self.b, 'Null Rod')
        preview = self.preview(self.a, stone)
        self.assertEqual((preview['plan']['payable'], preview['plan']['taps']), (False, []))
        entry = self.entry(preview, ring)
        self.assertEqual((entry['options'], entry['auto']), ([], False))
        self.assertEqual(entry['blocked'], 'Null Rod no campo: habilidades de artefatos não podem ser ativadas')
        # Nem escolhendo a dedo: a fonte e recusada e nada e pago
        forced = self.preview(self.a, stone, sources=[str(ring.id)])
        self.assertEqual(forced['invalid_sources'], [str(ring.id)])
        before = self.snapshot()
        self.assertEqual(self.confirm(self.a, stone, forced)['code'], 'invalid')
        self.assertEqual(self.snapshot(), before)
        # Com terrenos o pagamento continua, sem o Sol Ring
        self.permanent(self.a, 'Island')
        self.permanent(self.a, 'Island')
        preview = self.pay(self.a, stone)
        self.assertEqual(sorted(tap['name'] for tap in preview['plan']['taps']), ['Island', 'Island'])
        self.assertFalse(self.fresh(ring).is_tapped)

    def test_karn_so_desliga_os_artefatos_dos_oponentes(self):
        ring = self.permanent(self.a, 'Sol Ring')
        stone = self.in_hand(self.a, 'Mind Stone', '{2}', 'Artifact')
        mine = self.permanent(self.a, 'Karn, the Great Creator')
        self.assertEqual(self.tapped_ids(self.preview(self.a, stone)), [str(ring.id)])
        mine.delete()
        self.permanent(self.b, 'Karn, the Great Creator')
        preview = self.preview(self.a, stone)
        self.assertFalse(preview['plan']['payable'])
        self.assertIn('Karn, the Great Creator', self.entry(preview, ring)['blocked'])

    def test_cursed_totem_desliga_as_criaturas(self):
        elf = self.permanent(self.a, 'Llanowar Elves')
        spell = self.in_hand(self.a, 'Rancor', '{G}', 'Enchantment \u2014 Aura', colors='G')
        self.assertEqual(self.tapped_ids(self.preview(self.a, spell)), [str(elf.id)])
        self.permanent(self.b, 'Cursed Totem')
        preview = self.preview(self.a, spell)
        self.assertFalse(preview['plan']['payable'])
        self.assertEqual(self.entry(preview, elf)['blocked'], 'Cursed Totem no campo: habilidades de criaturas não podem ser ativadas')

    def test_harbinger_of_the_seas_transforma_terreno_nao_basico_em_ilha(self):
        tower = self.permanent(self.a, 'Command Tower')
        tomb = self.permanent(self.a, 'Ancient Tomb')
        self.permanent(self.b, 'Harbinger of the Seas')
        bolt = self.in_hand(self.a, 'Lightning Bolt', '{R}', 'Instant', colors='R')
        self.assertFalse(self.preview(self.a, bolt)['plan']['payable'])       # a Command Tower so da {U}
        self.assertEqual([option['mana'] for option in self.entry(self.preview(self.a, bolt), tower)['options']], [['U']])
        # A Ancient Tomb e uma Ilha: uma mana azul, sem dano
        stone = self.in_hand(self.a, 'Mind Stone', '{2}', 'Artifact')
        preview = self.pay(self.a, stone)
        self.assertEqual(sorted(tap['mana'][0] for tap in preview['plan']['taps']), ['U', 'U'])
        self.assertEqual((preview['plan']['life_loss'], self.life()), (0, 40))
        self.assertIn('Harbinger of the Seas', self.entry(preview, tomb)['notes'][0])

    def test_prismatic_omen_da_todas_as_cores_so_aos_terrenos_de_quem_a_controla(self):
        # AUTOPAY-26: "Lands you control are every basic land type": a Forest tambem e Ilha
        forest = self.permanent(self.a, 'Forest')
        omen = self.permanent(self.b, 'Prismatic Omen')
        spell = self.in_hand(self.a, 'Magica azul', '{U}', colors='U')
        self.assertFalse(self.preview(self.a, spell)['plan']['payable'])      # a do oponente nao vale para mim
        omen.delete()
        self.permanent(self.a, 'Prismatic Omen')
        preview = self.preview(self.a, spell)
        self.assertEqual((self.tapped_ids(preview), preview['plan']['taps'][0]['mana']), ([str(forest.id)], ['U']))
        # com Blood Moon o resultado depende da ordem de entrada: manual
        self.permanent(self.a, 'Command Tower')
        self.permanent(self.b, 'Blood Moon')
        self.assertEqual(self.preview(self.a, spell)['manual']['code'], 'effect')

    def test_efeitos_de_terreno_que_se_misturam_deixam_o_pagamento_manual(self):
        self.permanent(self.a, 'Command Tower')
        self.permanent(self.b, 'Blood Moon')
        bolt = self.in_hand(self.a, 'Lightning Bolt', '{R}', 'Instant', colors='R')
        self.assertTrue(self.preview(self.a, bolt)['plan']['payable'])
        harbinger = self.permanent(self.b, 'Harbinger of the Seas')
        preview = self.preview(self.a, bolt)
        self.assertEqual(preview['manual']['code'], 'effect')
        self.assertIn('Blood Moon', preview['manual']['text'])
        self.assertIn('Harbinger of the Seas', preview['manual']['text'])
        harbinger.delete()
        # Blood Moon com a minha Chromatic Lantern nao tem duvida: Montanha que tambem gera qualquer cor
        self.permanent(self.a, 'Chromatic Lantern', tapped=True)
        blue = self.in_hand(self.a, 'Opt', '{U}', 'Instant', colors='U')
        preview = self.preview(self.a, blue)
        self.assertIsNone(preview['manual'])
        self.assertEqual((preview['plan']['payable'], preview['plan']['taps'][0]['name'], preview['plan']['taps'][0]['mana']),
                         (True, 'Command Tower', ['U']))
        # ... mas com Urborg (outro efeito de tipo de terreno) depende da ordem de entrada: manual
        self.permanent(self.b, 'Urborg, Tomb of Yawgmoth')
        self.assertEqual(self.preview(self.a, blue)['manual']['code'], 'effect')

    def test_celestial_dawn_so_muda_a_mesa_de_quem_a_controla(self):
        self.permanent(self.a, 'Mountain')
        bolt = self.in_hand(self.a, 'Lightning Bolt', '{R}', 'Instant', colors='R')
        theirs = self.permanent(self.b, 'Celestial Dawn')
        self.assertTrue(self.preview(self.a, bolt)['plan']['payable'])
        theirs.delete()
        self.permanent(self.a, 'Celestial Dawn')
        preview = self.preview(self.a, bolt)
        self.assertEqual(preview['manual']['code'], 'effect')
        self.assertIsNone(preview['plan'])

    def test_contamination_e_manabarbs_deixam_o_pagamento_manual(self):
        # AUTOPAY-18: o servidor sabe que os numeros estariam errados, entao nao sugere plano
        for name in ('Contamination', 'Manabarbs'):
            self.permanent(self.a, 'Island')
            self.permanent(self.a, 'Island')
            spell = self.in_hand(self.a, 'Counterspell', '{U}{U}', 'Instant', colors='U')
            ready = self.preview(self.a, spell)
            self.assertTrue(ready['plan']['payable'])
            effect = self.permanent(self.b, name)
            before = self.snapshot()
            # A previa de antes ficou velha: nada e pago
            self.assertEqual(self.confirm(self.a, spell, ready)['code'], 'stale')
            preview = self.preview(self.a, spell)
            self.assertEqual(preview['manual']['code'], 'effect')
            self.assertIn(name, preview['manual']['text'])
            self.assertIsNone(preview['plan'])
            self.assertEqual(preview['warnings'], [])
            self.assertEqual(self.confirm(self.a, spell, preview)['code'], 'manual')
            self.assertEqual(self.snapshot(), before)
            effect.delete()

    def test_mana_a_mais_entra_na_conta_e_o_que_nao_e_lido_so_avisa(self):
        self.permanent(self.a, 'Island')
        spell = self.in_hand(self.a, 'Opt', '{U}', 'Instant', colors='U')
        self.permanent(self.a, "Mirari's Wake")
        preview = self.preview(self.a, spell)
        self.assertIsNone(preview['manual'])
        self.assertTrue(preview['plan']['payable'])
        # (rodada 4) a frase exata do Mirari's Wake e somada: a Ilha gera {U}{U} e a sobra vai para a reserva
        self.assertEqual((preview['warnings'], preview['held'], preview['boosters']), ([], [], ["Mirari's Wake"]))
        self.assertEqual(preview['plan']['taps'][0]['mana'], ['U', 'U'])
        self.assertEqual(preview['plan']['leftover'], {'U': 1})
        other = GameObject.objects.create(
            game=self.game, owner=self.a, controller=self.a, zone='battlefield',
            card=card('Caged Sun', 'Artifact', text='As this artifact enters, choose a color.\nCreatures you control of the '
                      'chosen color get +1/+1.\nWhenever a land\'s ability causes you to add one or more mana of the '
                      'chosen color, add an additional one mana of that color.'))
        self.assertEqual(self.preview(self.a, spell)['warnings'], ['Caged Sun'])
        other.delete()

    def test_aura_que_pode_estar_numa_fonte_minha_a_tira_da_sugestao(self):
        # AUTOPAY-15: a mesa nao guarda em que permanente a aura esta. O que ela pode ter atingido fica
        # fora da sugestao (o jogador marca, se nao foi); o resto continua automatico.
        island = self.permanent(self.a, 'Island')
        ring = self.permanent(self.a, 'Sol Ring')
        stone = self.in_hand(self.a, 'Mind Stone', '{2}', 'Artifact')
        opt = self.in_hand(self.a, 'Opt', '{U}', 'Instant', colors='U')
        ready = self.preview(self.a, opt)
        self.assertEqual((ready['plan']['payable'], ready['held']), (True, []))
        moon = self.permanent(self.b, 'Imprisoned in the Moon')     # encanta criatura, terreno ou planeswalker
        self.assertEqual(self.confirm(self.a, opt, ready)['code'], 'stale')
        preview = self.preview(self.a, stone)
        self.assertEqual(preview['held'], ['Imprisoned in the Moon'])
        self.assertEqual(self.tapped_ids(preview), [str(ring.id)])            # artefato: a aura nao encanta
        self.assertEqual((self.entry(preview, island)['auto'], self.entry(preview, ring)['auto']), (False, True))
        self.assertIn('Imprisoned in the Moon está no campo e pode estar nesta permanente', self.entry(preview, island)['warn'])
        preview = self.preview(self.a, opt)
        self.assertEqual((preview['plan']['payable'], preview['plan']['taps'], preview['manual']), (False, [], None))
        # o jogador sabe que a aura nao esta na Island dele: marca e paga
        chosen = self.preview(self.a, opt, sources=[str(island.id)])
        self.assertTrue(chosen['plan']['payable'])
        self.assertTrue(self.confirm(self.a, opt, chosen)['success'])
        self.assertTrue(self.fresh(island).is_tapped)
        moon.delete()
        # aura que so encanta criatura nao mexe com terreno nem artefato
        self.permanent(self.b, 'Darksteel Mutation')
        forest = self.permanent(self.a, 'Forest')
        preview = self.preview(self.a, stone)
        self.assertEqual((preview['held'], self.entry(preview, forest)['auto']), ([], True))
        self.assertEqual(sorted(self.tapped_ids(preview)), [str(ring.id)])

    def test_yasharn_ninguem_paga_vida(self):
        confluence = self.permanent(self.a, 'Mana Confluence')
        self.permanent(self.a, 'Island')
        self.permanent(self.b, 'Yasharn, Implacable Earth')
        dismember = self.in_hand(self.a, 'Dismember', '{1}{B/P}{B/P}', 'Instant', colors='B')
        preview = self.preview(self.a, dismember, phyrexian=[0, 1])
        self.assertEqual(preview['request']['phyrexian'], [])
        self.assertEqual(preview['cost']['no_life'], 'Yasharn, Implacable Earth')
        self.assertEqual((preview['plan']['payable'], preview['plan']['life_loss']), (False, 0))
        self.assertEqual(self.entry(preview, confluence)['blocked'], 'Yasharn, Implacable Earth no campo: ninguém pode pagar vida')
        self.assertEqual(self.entry(preview, confluence)['options'], [])

    def test_karns_sylex_so_proibe_a_vida_para_conjurar(self):
        confluence = self.permanent(self.a, 'Mana Confluence')
        self.permanent(self.b, "Karn's Sylex")
        probe = self.in_hand(self.a, 'Gitaxian Probe', '{U/P}', 'Sorcery', colors='U')
        preview = self.preview(self.a, probe, phyrexian=[0])
        self.assertEqual(preview['request']['phyrexian'], [])
        # ... mas a habilidade de mana da Mana Confluence continua podendo pedir vida
        self.assertEqual(self.tapped_ids(preview), [str(confluence.id)])
        self.assertEqual(preview['plan']['life_loss'], 1)

    def test_carta_de_nivel_fica_para_o_jogador(self):
        # AUTOPAY-16
        self.permanent(self.a, 'Joraga Treespeaker')
        self.permanent(self.a, 'Forest')
        spell = self.in_hand(self.a, 'Cultivate', '{2}{G}', colors='G')
        preview = self.preview(self.a, spell)
        self.assertFalse(preview['plan']['payable'])
        self.assertEqual([source['name'] for source in preview['sources']], ['Forest'])
        self.assertEqual(preview['unrecognized'], ['Joraga Treespeaker'])

    def test_nivel_de_classe_e_aftermath(self):
        # Classe no nivel 1 (a mesa nao sabe o nivel): a reducao do nivel 2 nao e cobrada a menos
        talent = card("Artist's Talent", 'Enchantment \u2014 Class', text=(
            '(Gain the next level as a sorcery to add its ability.)\n'
            'Whenever you cast a noncreature spell, you may discard a card. If you do, draw a card.\n'
            '{2}{R}: Level 2\nNoncreature spells you cast cost {1} less to cast.\n{2}{R}: Level 3\n'
            'If a source you control would deal noncombat damage to an opponent or a permanent an opponent '
            'controls, it deals that much damage plus 2 instead.'))
        GameObject.objects.create(game=self.game, card=talent, owner=self.a, controller=self.a, zone='battlefield')
        for _ in range(5):
            self.permanent(self.a, 'Plains')
        spell = self.in_hand(self.a, 'Cultivate', '{2}{G}', colors='G')
        preview = self.preview(self.a, spell)
        self.assertEqual((preview['cost']['final'], preview['cost']['rules']), ('{2}{G}', []))
        self.assertEqual(preview['cost_warnings'], ["Artist's Talent"])
        # Aftermath: Dawn so se conjura do cemiterio; da mao o Auto-Pay so oferece (e so paga) Dusk
        dusk = self.in_hand(self.a, 'Dusk // Dawn', '{2}{W}{W} // {3}{W}{W}', 'Sorcery // Sorcery', colors='W',
                            layout='split', back_face_name='Dawn', back_face_mana_cost='{3}{W}{W}',
                            back_face_type_line='Sorcery',
                            back_face_oracle_text='Aftermath (Cast this spell only from your graveyard. Then exile '
                                                  'it.)\nReturn all creature cards with power 2 or less from your '
                                                  'graveyard to your hand.')
        preview = self.preview(self.a, dusk, face=1)
        self.assertEqual([face['name'] for face in preview['faces']], ['Dusk'])
        self.assertEqual((preview['face'], preview['cost']['final']), (0, '{2}{W}{W}'))

    def test_17_vida_paga_nao_passa_da_vida_que_se_tem(self):
        # AUTOPAY-17: Gitaxian Probe com 1 de vida nao e paga com vida, nem com lethal_ok
        GamePlayer.objects.filter(id=self.a.id).update(life=1)
        probe = self.in_hand(self.a, 'Gitaxian Probe', '{U/P}', 'Sorcery', colors='U')
        preview = self.preview(self.a, probe, phyrexian=[0])
        self.assertEqual((preview['plan']['payable'], preview['plan']['life_loss']), (False, 0))
        self.assertEqual(preview['cost']['phyrexian'][0]['can_life'], False)
        before = self.snapshot()
        result = self.confirm(self.a, probe, preview, lethal_ok=True)
        self.assertEqual((result['success'], result['code']), (False, 'unpayable'))
        self.assertEqual(self.snapshot(), before)
        # Mana Confluence com vida 0: nao pode ser virada
        GamePlayer.objects.filter(id=self.a.id).update(life=0)
        self.permanent(self.a, 'Mana Confluence')
        self.assertFalse(self.preview(self.a, probe)['plan']['payable'])


class AutopaySafetyTests(AutopayBase):
    def test_17_duplo_clique_na_confirmacao_paga_uma_vez_so(self):
        tombs = [self.permanent(self.a, 'Ancient Tomb') for _ in range(2)]
        spell = self.in_hand(self.a, 'Mind Stone', '{2}', 'Artifact')
        preview = self.preview(self.a, spell)
        first = self.confirm(self.a, spell, preview, key='duplo-clique-1')
        self.assertTrue(first['success'])
        after = self.snapshot()
        second = self.confirm(self.a, spell, preview, key='duplo-clique-1')
        self.assertEqual((second['success'], second['code'], second['private']), (False, 'duplicate', True))
        self.assertEqual(self.snapshot(), after)
        self.assertEqual(self.life(), 38)
        self.assertEqual(sum(1 for tomb in tombs if self.fresh(tomb).is_tapped), 1)
        self.assertEqual(len(consumers._undo[str(self.game.id)]), 1)
        self.assertEqual(GameAction.objects.filter(game=self.game, action_type='cast_spell').count(), 1)
        # A chave e de quem pagou: nao trava o pagamento de outro jogador
        self.permanent(self.b, 'Island')
        other = self.in_hand(self.b, 'Opt', '{U}', 'Instant', colors='U')
        self.assertTrue(self.confirm(self.b, other, self.preview(self.b, other), key='duplo-clique-1')['success'])

    def test_17_reenvio_com_o_mesmo_id_de_jogada_tambem_vale_uma_vez(self):
        self.permanent(self.a, 'Ancient Tomb')
        spell = self.in_hand(self.a, 'Mind Stone', '{2}', 'Artifact')
        preview = self.preview(self.a, spell)
        data = {'object_id': str(spell.id), 'rev': preview['rev'], 'sig': preview['sig'], 'key': 'reenvio-12345'}
        consumer = self.consumer(self.a)
        first = self.act(self.a, 'autopay_confirm', data, cid='cid-abc-1', consumer=consumer)
        again = self.act(self.a, 'autopay_confirm', data, cid='cid-abc-1', consumer=consumer)
        self.assertTrue(first['success'])
        self.assertTrue(again['success'])
        self.assertTrue(again['duplicate'])
        self.assertEqual(self.life(), 38)

    def test_17_chave_malformada_e_recusada(self):
        self.permanent(self.a, 'Island')
        spell = self.in_hand(self.a, 'Opt', '{U}', 'Instant', colors='U')
        preview = self.preview(self.a, spell)
        for key in (None, '', 'a b', 12345, 'x' * 80):
            data = {'object_id': str(spell.id), 'rev': preview['rev'], 'sig': preview['sig'], 'key': key}
            result = self.act(self.a, 'autopay_confirm', data)
            self.assertEqual((result['success'], result['code']), (False, 'bad_key'), key)
        self.assertEqual(self.fresh(spell).zone, 'hand')

    def test_18_mesa_mudou_entre_a_previa_e_a_confirmacao(self):
        island = self.permanent(self.a, 'Island')
        other = self.permanent(self.a, 'Island')
        spell = self.in_hand(self.a, 'Opt', '{U}', 'Instant', colors='U')
        preview = self.preview(self.a, spell)
        used = self.fresh(island if self.tapped_ids(preview) == [str(island.id)] else other)
        # Em outra aba (ou no celular) o jogador virou justamente a fonte da previa
        self.assertTrue(self.act(self.a, 'tap_card', {'object_id': str(used.id)})['success'])
        before = self.snapshot()
        result = self.confirm(self.a, spell, preview)
        self.assertEqual((result['success'], result['code']), (False, 'stale'))
        self.assertEqual(self.snapshot(), before)
        # A recusa ja traz a previa nova, com a outra ilha
        fresh = result['preview']
        self.assertNotEqual(fresh['rev'], preview['rev'])
        self.assertNotIn(str(used.id), self.tapped_ids(fresh))
        self.assertTrue(self.confirm(self.a, spell, fresh)['success'])

    def test_18_efeito_de_custo_que_chegou_depois_da_previa(self):
        self.permanent(self.a, 'Mountain')
        spell = self.in_hand(self.a, 'Lightning Bolt', '{R}', 'Instant', colors='R')
        preview = self.preview(self.a, spell)
        self.permanent(self.b, 'Trinisphere')
        before = self.snapshot()
        result = self.confirm(self.a, spell, preview)
        self.assertEqual((result['success'], result['code']), (False, 'stale'))
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(result['preview']['cost_warnings'], ['Trinisphere'])   # a previa nova ja avisa

    def test_18_dois_pagamentos_com_as_mesmas_fontes(self):
        self.permanent(self.a, 'Island')
        first = self.in_hand(self.a, 'Opt', '{U}', 'Instant', colors='U')
        second = self.in_hand(self.a, 'Ponder', '{U}', colors='U')
        preview_first = self.preview(self.a, first)
        preview_second = self.preview(self.a, second)
        self.assertTrue(self.confirm(self.a, first, preview_first)['success'])
        result = self.confirm(self.a, second, preview_second)
        self.assertEqual((result['success'], result['code']), (False, 'stale'))
        self.assertFalse(result['preview']['plan']['payable'])
        self.assertEqual(self.fresh(second).zone, 'hand')

    def test_18_vida_ou_reserva_mudaram(self):
        self.permanent(self.a, 'Ancient Tomb')
        spell = self.in_hand(self.a, 'Mind Stone', '{2}', 'Artifact')
        preview = self.preview(self.a, spell)
        self.assertTrue(self.act(self.b, 'change_life', {'target_seat': 0, 'delta': -39})['success'])
        result = self.confirm(self.a, spell, preview)
        self.assertEqual((result['success'], result['code']), (False, 'stale'))
        self.assertTrue(result['preview']['plan']['lethal'])     # agora o dano da Tomb mataria
        self.assertEqual(self.life(), 1)
        preview = result['preview']
        self.assertTrue(self.act(self.a, 'mana_pool', {'mana': 'C', 'delta': 2})['success'])
        result = self.confirm(self.a, spell, preview)
        self.assertEqual(result['code'], 'stale')
        self.assertEqual(result['preview']['plan']['taps'], [])  # a reserva paga sozinha
        self.assertTrue(self.confirm(self.a, spell, result['preview'])['success'])
        self.assertEqual((self.life(), self.pool()), (1, {}))

    def test_18_plano_adulterado_nao_passa(self):
        self.permanent(self.a, 'Island')
        self.permanent(self.a, 'Island')
        tomb = self.permanent(self.a, 'Ancient Tomb')
        spell = self.in_hand(self.a, 'Mind Stone', '{2}', 'Artifact')
        preview = self.preview(self.a, spell, sources=[str(tomb.id)])
        # Mesma assinatura, pedido diferente (sem as fontes escolhidas): o servidor refaz a conta e recusa
        data = {'object_id': str(spell.id), 'rev': preview['rev'], 'sig': preview['sig'], 'key': self.new_key()}
        result = self.act(self.a, 'autopay_confirm', data)
        self.assertEqual((result['success'], result['code']), (False, 'stale'))
        self.assertEqual(self.life(), 40)

    def test_18_carta_que_saiu_da_mao(self):
        self.permanent(self.a, 'Island')
        spell = self.in_hand(self.a, 'Opt', '{U}', 'Instant', colors='U')
        preview = self.preview(self.a, spell)
        self.assertTrue(self.act(self.a, 'move_card', {'object_id': str(spell.id), 'zone': 'graveyard'})['success'])
        result = self.confirm(self.a, spell, preview)
        self.assertEqual((result['success'], result['code']), (False, 'gone'))

    def test_so_o_dono_paga_e_so_com_as_proprias_fontes(self):
        mine = self.permanent(self.a, 'Island')
        theirs = self.permanent(self.b, 'Island')
        spell = self.in_hand(self.a, 'Opt', '{U}', 'Instant', colors='U')
        # B nao ve a previa nem confirma o pagamento da carta de A
        result = self.act(self.b, 'autopay_preview', {'object_id': str(spell.id)})
        self.assertEqual((result['success'], result['code']), (False, 'gone'))
        preview = self.preview(self.a, spell)
        self.assertEqual((self.confirm(self.b, spell, preview))['code'], 'gone')
        # A nao paga com o terreno de B
        self.assertEqual([entry['id'] for entry in preview['sources']], [str(mine.id)])
        forced = self.preview(self.a, spell, sources=[str(theirs.id)])
        self.assertEqual(forced['invalid_sources'], [str(theirs.id)])
        self.assertEqual(self.confirm(self.a, spell, forced)['code'], 'invalid')
        self.assertFalse(self.fresh(theirs).is_tapped)
        self.assertEqual(self.fresh(spell).zone, 'hand')
        # Carta no campo, no cemiterio ou ficha nao e "conjurada"
        self.assertEqual(self.act(self.a, 'autopay_preview', {'object_id': str(mine.id)})['code'], 'gone')
        for odd in (None, 7, 'abc', {'a': 1}, str(uuid.uuid4())):
            self.assertEqual(self.act(self.a, 'autopay_preview', {'object_id': odd})['code'], 'gone')

    def test_falha_no_meio_desfaz_tudo(self):
        tomb = self.permanent(self.a, 'Ancient Tomb')
        self.assertTrue(self.act(self.a, 'mana_pool', {'mana': 'R', 'delta': 1})['success'])
        spell = self.in_hand(self.a, 'Magica', '{2}{R}', colors='R')
        preview = self.preview(self.a, spell)
        before = self.snapshot()
        actions = GameAction.objects.filter(game=self.game).count()
        undo_before = len(consumers._undo.get(str(self.game.id)) or [])
        consumer = self.consumer(self.a)
        real = consumer._execute_game_action

        def broken(action, data):
            # A ultima jogada do pagamento (por a carta no campo) falha
            return {'success': False, 'error': 'x'} if action == 'move_card' else real(action, data)
        consumer._execute_game_action = broken
        data = {'object_id': str(spell.id), 'rev': preview['rev'], 'sig': preview['sig'], 'key': 'falha-no-meio-1'}
        with self.assertLogs('realtime.game', level='WARNING'):
            result = self.act(self.a, 'autopay_confirm', data, consumer=consumer)
        self.assertEqual((result['success'], result['code']), (False, 'failed'))
        self.assertEqual(self.snapshot(), before)                 # nem virou, nem perdeu vida, nem gastou a reserva
        self.assertFalse(self.fresh(tomb).is_tapped)
        self.assertEqual(GameAction.objects.filter(game=self.game).count(), actions)
        self.assertEqual(len(consumers._undo.get(str(self.game.id)) or []), undo_before)
        # A chave nao foi gasta: a mesma tentativa pode ser refeita
        self.assertTrue(self.act(self.a, 'autopay_confirm', data)['success'])
        self.assertEqual((self.life(), self.pool()), (38, {}))

    def test_19_desfazer_devolve_o_pagamento_inteiro(self):
        tomb = self.permanent(self.a, 'Ancient Tomb')
        city = self.permanent(self.a, 'City of Brass')
        commander = GameObject.objects.get(game=self.game, owner=self.a, is_commander=True)
        self.assertTrue(self.act(self.a, 'mana_pool', {'mana': 'U', 'delta': 1})['success'])
        consumers._undo.clear()
        before = self.snapshot()
        preview = self.preview(self.a, commander)        # {2}{U}{R}: U da reserva, R da City, {C}{C} da Tomb
        self.assertEqual(preview['plan']['life_loss'], 3)
        self.assertTrue(self.confirm(self.a, commander, preview)['success'])
        self.assertEqual((self.life(), self.pool()), (37, {}))
        self.assertEqual(self.fresh(commander).commander_cast_count, 1)
        stack = consumers._undo[str(self.game.id)]
        self.assertEqual([(entry['action'], entry['label']) for entry in stack],
                         [('autopay_confirm', 'pagamento (Auto-Pay)')])      # UMA entrada para tudo

        self.assertTrue(self.act(self.a, 'undo')['success'])
        self.assertEqual(self.snapshot(), before)
        self.assertEqual((self.life(), self.pool()), (40, {'U': 1}))
        self.assertFalse(self.fresh(tomb).is_tapped)
        self.assertFalse(self.fresh(city).is_tapped)
        commander = self.fresh(commander)
        self.assertEqual((commander.zone, commander.commander_cast_count), ('command', 0))
        self.assertFalse(consumers._undo.get(str(self.game.id)))
        self.assertIn(f'{self.a.player.nickname} desfez a última jogada (pagamento (Auto-Pay))', self.log_texts())
        # Depois de desfazer, o jogador paga de novo normalmente
        again = self.preview(self.a, commander)
        self.assertTrue(self.confirm(self.a, commander, again)['success'])
        self.assertEqual(self.life(), 37)

    def test_19_dois_pagamentos_seguidos_sao_duas_entradas_no_desfazer(self):
        # A mesa junta jogadas iguais feitas em sequencia (virar dez cartas); pagamento, nunca
        islands = [self.permanent(self.a, 'Island') for _ in range(2)]
        first = self.in_hand(self.a, 'Opt', '{U}', 'Instant', colors='U')
        second = self.in_hand(self.a, 'Ponder', '{U}', colors='U')
        self.pay(self.a, first)
        self.pay(self.a, second)
        stack = consumers._undo[str(self.game.id)]
        self.assertEqual([entry['label'] for entry in stack], ['pagamento (Auto-Pay)'] * 2)
        self.assertTrue(self.act(self.a, 'undo')['success'])
        self.assertEqual((self.fresh(first).zone, self.fresh(second).zone), ('battlefield', 'hand'))
        self.assertEqual(sum(1 for land in islands if self.fresh(land).is_tapped), 1)
        self.assertTrue(self.act(self.a, 'undo')['success'])
        self.assertEqual((self.fresh(first).zone, self.fresh(second).zone), ('hand', 'hand'))
        self.assertEqual(sum(1 for land in islands if self.fresh(land).is_tapped), 0)
        # A regra geral continua valendo para o resto (ajustes da reserva em sequencia: uma entrada)
        entries = len(consumers._undo.get(str(self.game.id), ()))
        for _ in range(3):
            self.assertTrue(self.act(self.a, 'mana_pool', {'mana': 'G', 'delta': 1})['success'])
        self.assertEqual(len(consumers._undo[str(self.game.id)]), entries + 1)

    def test_19_outro_jogador_nao_desfaz_o_pagamento(self):
        self.permanent(self.a, 'Island')
        spell = self.in_hand(self.a, 'Opt', '{U}', 'Instant', colors='U')
        self.pay(self.a, spell)
        self.assertFalse(self.act(self.b, 'undo')['success'])
        self.assertEqual(self.fresh(spell).zone, 'battlefield')

    def test_20_auto_pay_desligado_nada_muda(self):
        state = self.state()
        self.assertEqual(state['assist']['seats'], {'0': {'autopay': True, 'abilities': False, 'triggers': False,
                                                          'counters': False},
                                                    '1': {'autopay': True, 'abilities': False, 'triggers': False,
                                                          'counters': False}})
        self.assertEqual([m['key'] for m in state['assist']['modules'] if m['available']],
                         ['autopay', 'abilities', 'triggers', 'counters'])   # ASSISTENTES: os tres novos existem
        island = self.permanent(self.a, 'Island')
        spell = self.in_hand(self.a, 'Opt', '{U}', 'Instant', colors='U')
        # Jogar a carta como sempre: vai para o campo, nada e virado, nada e cobrado
        self.assertTrue(self.act(self.a, 'move_card', {'object_id': str(spell.id), 'zone': 'battlefield'})['success'])
        self.assertEqual(self.fresh(spell).zone, 'battlefield')
        self.assertFalse(self.fresh(island).is_tapped)
        self.assertEqual((self.life(), self.pool()), (40, {}))
        self.assertFalse(GameAction.objects.filter(game=self.game, action_type='cast_spell').exists())
        self.assertNotIn('mana', Game.objects.get(id=self.game.id).table_state or {})

    def test_20_ligar_e_desligar_fica_no_perfil_e_e_de_cada_jogador(self):
        self.act(self.a, 'assist_set', {'module': 'autopay', 'value': False})
        self.assertFalse(self.state(self.b)['assist']['seats']['0']['autopay'])
        result = self.act(self.a, 'assist_set', {'module': 'autopay', 'value': True})
        self.assertTrue(result['success'])
        self.assertEqual(PlayerProfile.objects.get(id=self.a.player_id).assist, {'autopay': True})
        self.assertEqual(PlayerProfile.objects.get(id=self.b.player_id).assist, {})
        seats = self.state(self.b)['assist']['seats']
        self.assertEqual((seats['0']['autopay'], seats['1']['autopay']), (True, True))   # FACIL: ja vem ligado
        self.assertIn(f'{self.a.player.nickname} ligou o Auto-Pay (Assistente de Jogo)', self.log_texts())
        # Vale em outra partida (outro aparelho, outra mesa): esta no perfil, nao na partida
        other_game, other_seats = make_game(players=2, hand=0, library=1)
        GamePlayer.objects.filter(id=other_seats[0].id).update(player=self.a.player)
        other = GamePlayer.objects.get(id=other_seats[0].id)
        self.assertTrue(self.state(other)['assist']['seats']['0']['autopay'])
        # Nao entra na pilha de desfazer
        self.assertFalse(consumers._undo.get(str(self.game.id)))
        self.assertTrue(self.act(self.a, 'assist_set', {'module': 'autopay', 'value': False})['success'])
        self.assertEqual(PlayerProfile.objects.get(id=self.a.player_id).assist, {'autopay': False})
        self.assertFalse(self.state()['assist']['seats']['0']['autopay'])
        # Modulo inventado nao liga (ASSISTENTES: os outros tres agora existem e tem testes proprios)
        for module in ('x', None, 5):
            self.assertFalse(self.act(self.a, 'assist_set', {'module': module, 'value': True})['success'], module)
        self.assertEqual(PlayerProfile.objects.get(id=self.a.player_id).assist, {'autopay': False})


class ManaPoolTests(AutopayBase):
    players = 3

    def test_ajuste_a_mao_da_propria_reserva(self):
        self.assertEqual(self.act(self.a, 'mana_pool', {'mana': 'R', 'delta': 2})['pool']['R'], 2)
        self.assertEqual(self.act(self.a, 'mana_pool', {'mana': 'C', 'delta': 1})['pool'],
                         {'W': 0, 'U': 0, 'B': 0, 'R': 2, 'G': 0, 'C': 1})
        self.assertEqual(self.act(self.a, 'mana_pool', {'mana': 'R', 'delta': -5})['pool']['R'], 0)   # nao fica negativa
        self.assertEqual(self.pool(), {'C': 1})
        self.assertEqual(self.pool(self.b), {})
        # Todos veem a reserva de todos
        pools = self.state(self.c if hasattr(self, 'c') else self.seats[2])['mana_pool']
        self.assertEqual(pools['0']['C'], 1)
        self.assertEqual(pools['1'], {'W': 0, 'U': 0, 'B': 0, 'R': 0, 'G': 0, 'C': 0})
        self.assertIn(f'{self.a.player.nickname} ajustou a reserva de mana: {{C}}', self.log_texts())
        self.assertTrue(self.act(self.a, 'mana_pool', {'clear': True})['success'])
        self.assertEqual(self.pool(), {})

    def test_pedido_estranho_nao_mexe_na_reserva(self):
        for data in ({}, {'mana': 'X', 'delta': 1}, {'mana': 'R'}, {'mana': 'R', 'delta': 'a'}, {'mana': ['R'], 'delta': 1},
                     {'mana': 'R', 'delta': 0}, {'mana': 'R', 'delta': 1, 'seat': 1}):
            result = self.act(self.a, 'mana_pool', data)
            if data.get('seat') == 1:
                # Nao existe "reserva de outro jogador" no pedido: vale sempre a de quem mandou
                self.assertTrue(result['success'])
                self.assertEqual(self.pool(self.b), {})
            else:
                self.assertFalse(result['success'], data)
        self.assertEqual(self.act(self.a, 'mana_pool', {'mana': 'R', 'delta': 99})['pool']['R'], 99)
        self.assertEqual(self.act(self.a, 'mana_pool', {'mana': 'R', 'delta': 99})['pool']['R'], 99)

    def test_reserva_esvazia_ao_passar_o_turno(self):
        self.assertTrue(self.act(self.a, 'mana_pool', {'mana': 'G', 'delta': 2})['success'])
        self.assertTrue(self.act(self.b, 'mana_pool', {'mana': 'U', 'delta': 1})['success'])
        self.assertTrue(self.act(self.a, 'next_turn')['success'])
        self.assertEqual((self.pool(self.a), self.pool(self.b)), ({}, {}))
        texts = self.log_texts()
        self.assertIn(f'A reserva de mana de {self.a.player.nickname} esvaziou: sobrou {{G}}{{G}}', texts)
        self.assertIn(f'A reserva de mana de {self.b.player.nickname} esvaziou: sobrou {{U}}', texts)
        # Sem mana sobrando, passar o turno nao escreve nada sobre reserva
        count = len([t for t in self.log_texts() if 'reserva' in t])
        self.assertTrue(self.act(self.b, 'next_turn')['success'])
        self.assertEqual(len([t for t in self.log_texts() if 'reserva' in t]), count)

    def test_desfazer_devolve_a_reserva(self):
        self.assertTrue(self.act(self.a, 'mana_pool', {'mana': 'G', 'delta': 2})['success'])
        self.assertEqual(consumers._undo[str(self.game.id)][-1]['label'], 'reserva de mana')
        self.assertTrue(self.act(self.a, 'undo')['success'])
        self.assertEqual(self.pool(), {})

    def test_tres_jogadores_cada_um_paga_com_o_que_e_seu(self):
        c = self.seats[2]
        lands = {gp.id: self.permanent(gp, 'Island') for gp in self.seats}
        spells = {gp.id: self.in_hand(gp, 'Opt %d' % gp.seat_position, '{U}', 'Instant', colors='U') for gp in self.seats}
        previews = {gp.id: self.preview(gp, spells[gp.id]) for gp in self.seats}
        for gp in self.seats:
            self.assertEqual(self.tapped_ids(previews[gp.id]), [str(lands[gp.id].id)])
        # O pagamento de um nao torna velha a previa do outro (cada previa so olha o que e do jogador)
        for gp in (c, self.a, self.b):
            self.assertTrue(self.confirm(gp, spells[gp.id], previews[gp.id])['success'], gp.seat_position)
        self.assertTrue(all(self.fresh(land).is_tapped for land in lands.values()))


class AutopaySocketTests(TransactionTestCase):
    """Pela conexao de verdade: a previa e so de quem pediu; o pagamento chega a mesa inteira."""
    # Os apoios de conexao sao os de realtime/tests.py (sem herdar a classe, para nao repetir os testes dela)
    cookie = base.GameSocketTests.cookie
    socket = base.GameSocketTests.socket
    read_until = base.GameSocketTests.read_until
    enter = base.GameSocketTests.enter
    run_async = base.GameSocketTests.run_async

    def setUp(self):
        base.GameSocketTests.setUp(self)
        consumers._autopay_keys.clear()
        a = self.seats[0]
        land = card('Island', 'Basic Land \u2014 Island', text='({T}: Add {U}.)')
        self.land = GameObject.objects.create(game=self.game, card=land, owner=a, controller=a, zone='battlefield')
        self.spell = GameObject.objects.create(
            game=self.game, card=card('Opt', 'Instant', mana_cost='{U}', colors='U'), owner=a, controller=a, zone='hand')

    def test_previa_privada_e_pagamento_sincronizado(self):
        a_gp, b_gp = self.seats

        async def body():
            a = await self.enter(a_gp)
            b = await self.enter(b_gp)
            await a.send_json_to({'action': 'autopay_preview', 'data': {'object_id': str(self.spell.id), 'req': 7}})
            reply = await self.read_until(a, 'action_result', lambda m: m['action'] == 'autopay_preview')
            preview = reply['result']['preview']
            self.assertEqual((reply['result']['req'], preview['cost']['final']), (7, '{U}'))
            self.assertEqual([tap['id'] for tap in preview['plan']['taps']], [str(self.land.id)])
            data = {'object_id': str(self.spell.id), 'rev': preview['rev'], 'sig': preview['sig'], 'key': 'soquete-1234'}
            await a.send_json_to({'action': 'autopay_confirm', 'data': data, 'cid': 'cid-soquete-1'})
            done = await self.read_until(a, 'action_result', lambda m: m['action'] == 'autopay_confirm')
            self.assertTrue(done['result']['success'])
            # A primeira coisa que B recebe depois de entrar e o estado ja pago: a previa nao foi para ele
            seen = []

            def paid(message):
                seen.append(message)
                return True
            state = await self.read_until(b, 'game_state', paid)
            self.assertEqual(len([m for m in seen if m['type'] == 'game_state']), 1)
            field = state['state']['zones_data']['0']['battlefield']
            self.assertEqual({item['id']: item['is_tapped'] for item in field if item['id'] == str(self.land.id)},
                             {str(self.land.id): True})
            self.assertIn(str(self.spell.id), [item['id'] for item in field])
            self.assertEqual(state['state']['mana_pool']['0']['U'], 0)
            # Segundo clique, ja com a carta no campo: recusa discreta, sem mexer em nada
            await a.send_json_to({'action': 'autopay_confirm', 'data': data, 'cid': 'cid-soquete-2'})
            again = await self.read_until(a, 'action_result', lambda m: m['action'] == 'autopay_confirm')
            self.assertEqual((again['result']['success'], again['result']['code']), (False, 'duplicate'))
        self.run_async(body)
