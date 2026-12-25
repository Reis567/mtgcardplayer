"""DRAFT-TELA: paginas do draft: abrir, criar e nunca mostrar no HTML o que e segredo de outro lugar."""
import json
import uuid

from django.test import TestCase

from accounts.models import PlayerProfile
from cards.models import Card
from draft import service
from draft.models import DraftEvent, DraftPack, DraftPick, DraftSeat


def make_card(name, rarity='common'):
    return Card.objects.create(
        scryfall_id=uuid.uuid4(), oracle_id=uuid.uuid4(), name=name, type_line='Creature — Bear', mana_cost='{1}{G}', cmc=2,
        colors='G', color_identity='G', set_code='tst', set_name='Teste', rarity=rarity, power='2', toughness='2')


class DraftPagesTests(TestCase):
    def setUp(self):
        self.ana = PlayerProfile.objects.create(nickname='Ana')
        self.beto = PlayerProfile.objects.create(nickname='Beto')
        self.sit(self.ana)

    def sit(self, player):
        session = self.client.session
        session['table_access'] = True
        session['player_id'] = str(player.id)
        session.save()

    def event(self, status=DraftEvent.DRAFTING):
        """Mesa de dois com um pacote na mao de cada um, montada direto no banco."""
        event = DraftEvent.objects.create(name='Mesa <b>x</b>', host=self.ana, kind='set', config={'sets': ['tst']}, seats=2,
                                          status=status, pack_number=1, pick_seconds=0)
        for position, player in enumerate((self.ana, self.beto)):
            seat = DraftSeat.objects.create(event=event, player=player, position=position)
            DraftPick.objects.create(seat=seat, card=make_card(f'Pilha de {player.nickname}'), pack_number=1, pick_number=1, token=f'pick{position}')
            card = make_card(f'Pacote de {player.nickname}')
            DraftPack.objects.create(event=event, pack_number=1, origin=position, holder=position, size=2, cards=[[f'pack{position}', card.pk]])
        return event

    def test_entrada_abre_e_lista_os_drafts(self):
        mine = self.event()
        page = self.client.get('/draft/')
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, f'/draft/{mine.id}/')
        self.assertContains(page, 'Seus drafts em andamento')
        self.assertContains(page, 'Mesa &lt;b&gt;x&lt;/b&gt;')
        self.assertContains(page, 'id="draft-options"')

    def test_draft_terminado_leva_a_pagina_guardada(self):
        event = self.event(DraftEvent.FINISHED)
        self.assertContains(self.client.get('/draft/'), f'/draft/{event.id}/historico/')

    def test_sala_nao_manda_o_segredo_dos_outros(self):
        event = self.event()
        page = self.client.get(f'/draft/{event.id}/')
        self.assertContains(page, 'Pacote de Ana')
        self.assertContains(page, 'Pilha de Ana')
        self.assertNotContains(page, 'Pacote de Beto')
        self.assertNotContains(page, 'Pilha de Beto')
        self.assertIn('no-store', page['Cache-Control'])

    def test_visitante_nao_ve_carta_nenhuma(self):
        event = self.event()
        self.sit(PlayerProfile.objects.create(nickname='Caio'))
        for path in ('', 'historico/'):
            page = self.client.get(f'/draft/{event.id}/{path}')
            self.assertEqual(page.status_code, 200)
            self.assertNotContains(page, 'Pacote de')
            self.assertNotContains(page, 'Pilha de')

    def test_pagina_guardada_so_abre_as_escolhas_no_fim(self):
        event = self.event(DraftEvent.PLAYING)
        page = self.client.get(f'/draft/{event.id}/historico/')
        self.assertContains(page, 'Pilha de Ana')
        self.assertNotContains(page, 'Pilha de Beto')
        self.assertEqual(page.context['record']['mine'], 0)
        DraftEvent.objects.filter(pk=event.pk).update(status=DraftEvent.FINISHED)
        self.assertContains(self.client.get(f'/draft/{event.id}/historico/'), 'Pilha de Beto')

    def test_guardada_de_draft_que_nao_comecou_volta_para_a_sala(self):
        event = self.event(DraftEvent.WAITING)
        self.assertRedirects(self.client.get(f'/draft/{event.id}/historico/'), f'/draft/{event.id}/')

    def test_draft_que_nao_existe(self):
        self.assertEqual(self.client.get(f'/draft/{uuid.uuid4()}/').status_code, 404)

    def post(self, data):
        body = data if isinstance(data, str) else json.dumps(data)
        return self.client.post('/draft/criar/', body, content_type='application/json')

    def test_criar_recusa_opcao_invalida_com_texto(self):
        bad = ['{', '[]', {'seats': 99}, {'seats': 'x'}, {'packs': 0}, {'best_of': 2}, {'pick_seconds': 1}, {'kind': 'nada'},
               {'kind': 'set', 'config': {'sets': ['naoexiste']}}, {'kind': 'set', 'config': 'x'}]
        for data in bad:
            answer = self.post(data)
            self.assertEqual(answer.status_code, 400, data)
            self.assertTrue(answer.json()['error'], data)
        self.assertEqual(DraftEvent.objects.count(), 0)

    def test_criar_devolve_o_endereco_e_senta_quem_criou(self):
        from unittest import mock
        event = self.event(DraftEvent.WAITING)
        with mock.patch.object(service, 'create_event', return_value=event) as create:
            answer = self.post({'name': '  Sexta   feira ', 'kind': 'general', 'seats': 6, 'fill_bots': False})
        self.assertEqual(answer.json()['url'], f'/draft/{event.id}/')
        self.assertEqual(create.call_args.kwargs['name'], 'Sexta feira')
        self.assertEqual(create.call_args.kwargs['seats'], 6)
        self.assertIs(create.call_args.kwargs['fill_bots'], False)
