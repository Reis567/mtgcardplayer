"""ALTERAR: poder, habilidades, tipo, marcadores, copia, Saga e portas mudados a mao, com prazo."""
from engine import efeitos as F
from engine.bot.view import read_table
from game.models import GameObject

from .consumers import take_snapshot  # noqa: F401  (o desfazer real passa por act('undo'))
from .tests_bonus import BonusBase

SAGA = ('(As this Saga enters and after your draw step, add a lore counter. Sacrifice after III.)\n'
        'I — Draw a card.\nII, III — Create a 1/1 white Soldier creature token.')


class AlterarBase(BonusBase):
    def setUp(self):
        super().setUp()
        self.bear = self.put(self.a, 'Urso', 'Creature — Bear', power='2', toughness='2')
        self.elf = self.put(self.a, 'Elfo', 'Creature — Elf', power='1', toughness='1')
        self.foe = self.put(self.b, 'Gigante', 'Creature — Giant', power='3', toughness='3')

    def do(self, action, *objs, gp=None, **data):
        if action in ('card_effect', 'card_damage', 'card_counters'):
            data['ids'] = [str(obj.id) for obj in objs]
        elif objs:
            data['object_id'] = str(objs[0].id)
        return self.act(gp or self.a, action, data)

    def good(self, *args, **data):
        result = self.do(*args, **data)
        self.assertTrue(result.get('success'), result)
        return result

    def perm(self, obj):
        return read_table(self.fresh()).perm(obj.id)

    def size(self, obj):
        perm = self.perm(obj)
        return perm.power, perm.toughness

    def turn(self):
        self.assertTrue(self.act(self.a if self.fresh().active_player_seat == self.a.seat_position else self.b, 'next_turn', {})['success'])

    def again(self, obj):
        return GameObject.objects.get(id=obj.id)

    def last(self):
        return '\n'.join(self.log_texts())


class EffectTests(AlterarBase):
    def test_soma_em_varias_e_vence_no_fim_do_turno(self):
        self.assertEqual(self.good('card_effect', self.bear, self.elf, p=1, t=0, label='Grito')['count'], 2)
        self.assertEqual((self.size(self.bear), self.size(self.elf)), ((3, 2), (2, 1)))
        self.good('card_effect', self.bear, p=-1, t=-1)
        self.assertEqual(self.size(self.bear), (2, 1))
        self.turn()
        self.assertEqual((self.size(self.bear), self.size(self.elf)), ((2, 2), (1, 1)))
        self.assertEqual(self.fresh().table_state.get(F.KEY), {})

    def test_cada_efeito_sai_sozinho(self):
        self.good('card_effect', self.bear, p=2, t=2, until='always')
        self.good('card_effect', self.bear, kw=['flying'], until='always')
        first = F.rows(self.fresh().table_state, self.bear.id)[0]
        self.good('card_effect_drop', self.bear, effect=first['i'])
        self.assertEqual(self.size(self.bear), (2, 2))
        self.assertTrue(self.perm(self.bear).has('flying'))
        self.good('card_effect_drop', self.bear, effect='all')
        self.assertFalse(self.perm(self.bear).has('flying'))

    def test_ate_o_meu_proximo_turno(self):
        self.good('card_effect', self.bear, p=1, t=1, until='next')
        self.turn()
        self.assertEqual(self.size(self.bear), (3, 3))
        self.turn()
        self.assertEqual(self.size(self.bear), (2, 2))

    def test_enquanto_outra_carta_estiver_no_campo(self):
        self.assertFalse(self.do('card_effect', self.bear, p=1, t=1, until='while')['success'])
        self.good('card_effect', self.bear, p=1, t=1, until='while', src=str(self.foe.id))
        self.turn()
        self.assertEqual(self.size(self.bear), (3, 3))
        self.act(self.b, 'move_card', {'object_id': str(self.foe.id), 'zone': 'graveyard'})
        self.assertEqual(self.size(self.bear), (2, 2))
        self.act(self.b, 'move_card', {'object_id': str(self.foe.id), 'zone': 'battlefield'})
        self.assertEqual(self.size(self.bear), (2, 2))

    def test_perder_tudo_base_trocar_e_dobrar(self):
        bird = self.put(self.a, 'Passaro', 'Creature — Bird', 'Flying', power='1', toughness='4', keywords='Flying')
        self.assertTrue(self.perm(bird).has('flying'))
        self.good('card_effect', bird, mute=True)
        self.assertFalse(self.perm(bird).has('flying'))
        self.good('card_effect', bird, sw=True)
        self.assertEqual(self.size(bird), (4, 1))
        self.good('card_effect', bird, dbl='p')
        self.good('card_effect', self.bear, bp=0, bt=1, until='always')
        self.good('card_counters', self.bear, counter='+1/+1', delta=2)
        self.assertEqual(self.size(self.bear), (2, 3))
        self.good('card_effect', self.elf, dbl='pt')
        self.assertEqual(self.size(self.elf), (2, 2))

    def test_terreno_vira_criatura_e_hino_alcanca(self):
        land = self.put(self.a, 'Forest', 'Basic Land — Forest')
        self.put(self.a, 'Hino', 'Enchantment', 'Elementals you control get +1/+1.')
        self.good('card_effect', land, bp=3, bt=3, add=['creature'], sub='elemental', col='G', kw=['haste'])
        perm = self.perm(land)
        self.assertTrue(perm.is_creature and perm.is_land)
        self.assertEqual((perm.power, perm.toughness, perm.has('haste')), (4, 4, True))
        shown = next(card for card in self.state(self.a)['zones_data'][self.a.seat_position]['battlefield'] if card['id'] == str(land.id))
        self.assertEqual(shown['type_line'], 'Basic Land Creature — Forest Elemental')
        self.turn()
        self.assertFalse(self.perm(land).is_creature)

    def test_deixa_de_ser_criatura_e_trava(self):
        self.good('card_effect', self.bear, off=True)
        self.assertFalse(self.perm(self.bear).is_creature)
        self.good('card_effect', self.elf, kw=['locked'])
        self.assertFalse(self.perm(self.elf).can_block)

    def test_so_mexe_no_que_e_seu(self):
        self.assertFalse(self.do('card_effect', self.foe, p=-3, t=-3)['success'])
        self.assertEqual(self.good('card_effect', self.foe, self.bear, p=1, t=1)['count'], 1)
        self.assertEqual(self.size(self.foe), (3, 3))
        for bad in ({}, {'p': 'x'}, {'kw': ['voar']}, {'kw': 'flying'}):
            self.assertFalse(self.do('card_effect', self.bear, **bad)['success'], bad)
        self.assertFalse(self.act(self.a, 'card_effect', {'ids': ['x', 3, None], 'p': 1})['success'])

    def test_desfazer_e_sair_do_campo(self):
        self.good('card_effect', self.bear, p=5, t=5, until='always')
        self.assertTrue(self.act(self.a, 'undo', {})['success'])
        self.assertEqual(self.size(self.bear), (2, 2))
        self.good('card_effect', self.bear, p=5, t=5, until='always')
        self.good('card_counters', self.bear, counter='+1/+1', value=3)
        for zone in ('hand', 'battlefield'):
            self.act(self.a, 'move_card', {'object_id': str(self.bear.id), 'zone': zone})
        self.assertEqual(self.size(self.bear), (2, 2))

    def test_registro_em_portugues(self):
        self.good('card_effect', self.bear, p=1, t=0, kw=['trample'], label='Colisão')
        self.assertIn('Urso: +1/+0, ganha atropelar até o fim do turno (Colisão)'.replace('Urso: ', 'Urso '), self.last())


class DamageAndCounterTests(AlterarBase):
    def test_dano_marcado_sem_assistente(self):
        self.good('card_damage', self.bear, delta=1)
        self.assertEqual(self.state(self.a)['assist_eot'][str(self.bear.id)], {'dmg': 1})
        self.good('card_damage', self.bear, delta=1)
        self.assertTrue(self.state(self.a)['assist_eot'][str(self.bear.id)]['dead'])
        self.good('card_effect', self.bear, p=0, t=2)
        self.assertNotIn('dead', self.state(self.a)['assist_eot'][str(self.bear.id)])
        self.good('card_damage', self.bear, value=0)
        self.assertFalse((self.state(self.a).get('assist_eot') or {}).get(str(self.bear.id), {}).get('dmg'))

    def test_marcadores_de_uma_vez(self):
        self.good('card_counters', self.bear, self.elf, counter='Charge', delta=4)
        self.assertEqual(self.again(self.elf).counters, {'charge': 4})
        self.good('card_counters', self.bear, counter='charge', double=True)
        self.assertEqual(self.again(self.bear).counters, {'charge': 8})
        self.act(self.a, 'counter_move', {'from': str(self.bear.id), 'to': str(self.elf.id), 'counter': 'charge', 'n': 3})
        self.assertEqual((self.again(self.bear).counters, self.again(self.elf).counters), ({'charge': 5}, {'charge': 7}))
        self.good('card_counters', self.bear, counter='charge', value=0)
        self.assertEqual(self.again(self.bear).counters, {})
        self.assertFalse(self.do('card_counters', self.bear, counter='', delta=1)['success'])

    def test_marcador_de_voar_da_voar(self):
        self.good('card_counters', self.bear, counter='flying', delta=1)
        self.assertTrue(self.perm(self.bear).has('flying'))
        self.good('card_effect', self.bear, no=['flying'])
        self.assertFalse(self.perm(self.bear).has('flying'))

    def test_atordoamento_gasta_no_lugar_de_desvirar(self):
        GameObject.objects.filter(id__in=[self.foe.id]).update(is_tapped=True, counters={'stun': 1})
        other = self.put(self.b, 'Ogro', 'Creature — Ogre', power='3', toughness='3')
        GameObject.objects.filter(id=other.id).update(is_tapped=True)
        self.turn()
        self.assertEqual((self.again(self.foe).is_tapped, self.again(self.foe).counters, self.again(other).is_tapped), (True, {}, False))
        self.turn()
        self.turn()
        self.assertFalse(self.again(self.foe).is_tapped)

    def test_nao_desvira_na_proxima_vez(self):
        GameObject.objects.filter(id=self.bear.id).update(is_tapped=True)
        self.good('card_effect', self.bear, hold=True, until='once')
        self.act(self.a, 'untap_all', {})
        self.assertTrue(self.again(self.bear).is_tapped)
        self.turn()
        self.assertTrue(F.rows(self.fresh().table_state, self.bear.id))
        self.turn()
        self.assertTrue(self.again(self.bear).is_tapped)
        self.assertFalse(F.rows(self.fresh().table_state, self.bear.id))

    def test_finalidade_vai_para_o_exilio(self):
        self.good('card_counters', self.bear, counter='finality', delta=1)
        self.act(self.a, 'move_card', {'object_id': str(self.bear.id), 'zone': 'graveyard'})
        self.assertEqual((self.again(self.bear).zone, self.again(self.bear).counters), ('exile', {}))


class PermanentTests(AlterarBase):
    def test_copia_e_volta(self):
        self.good('card_copy', self.elf, source=str(self.foe.id))
        self.assertEqual((self.size(self.elf), self.again(self.elf).card.name), ((3, 3), 'Gigante'))
        self.assertEqual(self.state(self.a)['copies'], {str(self.elf.id): 'Elfo'})
        self.good('card_copy', self.elf, undo=True)
        self.assertEqual(self.size(self.elf), (1, 1))
        self.good('card_copy', self.elf, source=str(self.foe.id), until='always')
        self.good('card_copy', self.elf, source=str(self.bear.id), until='always')
        self.act(self.a, 'move_card', {'object_id': str(self.elf.id), 'zone': 'graveyard'})
        self.assertEqual((self.again(self.elf).card.name, self.fresh().table_state['copias']), ('Elfo', {}))

    def test_copia_ate_o_fim_do_turno_e_embaralhada(self):
        self.good('card_copy', self.elf, source=str(self.foe.id), until='turn')
        self.turn()
        self.assertEqual(self.again(self.elf).card.name, 'Elfo')
        self.good('card_copy', self.elf, source=str(self.foe.id), until='always')
        self.act(self.a, 'shuffle_into', {'object_id': str(self.elf.id)})
        self.assertEqual((self.again(self.elf).card.name, self.again(self.elf).zone), ('Elfo', 'library'))

    def test_saga_anda_sozinha_ate_o_fim(self):
        saga = self.put(self.a, 'Historia', 'Enchantment — Saga', SAGA, zone='hand')
        self.act(self.a, 'move_card', {'object_id': str(saga.id), 'zone': 'battlefield'})
        state = self.state(self.a)
        self.assertEqual(state['sagas'][str(saga.id)], {'c': 1, 'last': 3, 'text': 'Draw a card.'})
        self.assertEqual(state['chapters'], {str(self.a.seat_position): [str(saga.id)]})
        self.good('saga_seen', saga)
        self.assertEqual(self.state(self.a)['chapters'], {str(self.a.seat_position): []})
        for _ in range(6):
            self.turn()
        self.assertEqual(self.state(self.a)['sagas'][str(saga.id)]['c'], 3)

    def test_lealdade_e_defesa_ao_entrar(self):
        jace = self.put(self.a, 'Jace', 'Legendary Planeswalker — Jace', '+1: Draw a card.', zone='hand', loyalty='4')
        siege = self.put(self.a, 'Invasion of Alara // X', 'Battle — Siege // Sorcery', zone='hand')
        for obj in (jace, siege):
            self.act(self.a, 'move_card', {'object_id': str(obj.id), 'zone': 'battlefield'})
        self.assertEqual((self.again(jace).counters, self.again(siege).counters), ({'loyalty': 4}, {'defense': 7}))
        self.good('card_counters', jace, counter='loyalty', delta=1, say='Draw a card.')
        self.assertIn('(Draw a card.)', self.last())

    def test_portas_e_caso(self):
        room = self.put(self.a, 'Sala // Cozinha', 'Enchantment — Room // Enchantment — Room')
        case = self.put(self.a, 'Caso', 'Enchantment — Case')
        self.good('card_doors', room, doors=[0])
        self.good('card_doors', case, solved=True)
        self.assertEqual(self.state(self.b)['doors'], {str(room.id): {'d': [0]}, str(case.id): {'s': 1}})
        self.assertFalse(self.do('card_doors', self.bear, doors=[0])['success'])


class TogetherTests(AlterarBase):
    """Com as outras frentes: fora de fase a carta nao esquece o que tem, e o combate entre pessoas ve a mudanca."""

    def test_fora_de_fase_guarda_efeito_copia_e_marcador(self):
        self.good('card_copy', self.elf, source=str(self.foe.id), until='always')
        self.good('card_effect', self.elf, p=2, t=2, until='always')
        self.good('card_counters', self.elf, counter='+1/+1', delta=1)
        self.assertTrue(self.act(self.a, 'fase_sair', {'object_ids': [str(self.elf.id)]})['success'])
        self.assertEqual(self.again(self.elf).zone, 'phased')
        self.turn()
        self.assertEqual(self.state(self.a)['copies'], {str(self.elf.id): 'Elfo'})
        self.turn()
        self.assertEqual((self.again(self.elf).zone, self.size(self.elf)), ('battlefield', (6, 6)))

    def test_etapa_de_desvirar_pulada_nao_gasta_atordoamento(self):
        GameObject.objects.filter(id=self.foe.id).update(is_tapped=True, counters={'stun': 1})
        self.assertTrue(self.act(self.a, 'turno_pular', {'seat': self.b.seat_position, 'what': 'untap'})['success'])
        self.turn()
        self.assertEqual((self.again(self.foe).is_tapped, self.again(self.foe).counters), (True, {'stun': 1}))
