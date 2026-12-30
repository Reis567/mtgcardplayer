"""NOITE: horario do Brasil, respostas, permissoes, abertura da sala, inicio, textos e calendario."""
import time
from datetime import datetime, timedelta, timezone as dt_timezone
from unittest import mock

from django.test import SimpleTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import PlayerProfile
from draft import boosters
from engine.bot.tests import make_deck
from game.tests import TableTestCase, make_profile
from lobby.models import Lobby
from lobby.start import start_game

from . import calendario, horario, service
from .models import Answer, Night

UTC = dt_timezone.utc


def utc(*parts):
    return datetime(*parts, tzinfo=UTC)


class ClockTests(SimpleTestCase):
    """O que a pessoa digita e le e sempre Brasilia, esteja o servidor onde estiver."""

    def check(self):
        moment = horario.ler('2026-12-26', '21:00')
        self.assertEqual(moment, utc(2026, 12, 27, 0, 0))                 # Brasilia e UTC-3
        self.assertEqual(horario.quando(moment), 'Sábado, 26 de dezembro, às 21h')
        # 23h30 de sexta em Brasilia ja e sabado em UTC (e em Toquio): continua sexta para o grupo
        late = horario.ler('2026-12-25', '23:30')
        self.assertEqual(horario.quando(late, utc(2026, 12, 25, 15)), 'Hoje, às 23h30')
        self.assertEqual(horario.quando(late, utc(2026, 12, 25, 1)), 'Amanhã, às 23h30')     # ainda dia 24 no Brasil
        self.assertEqual(horario.quando(horario.ler('2026-12-26', '00:30')), 'Sábado, 26 de dezembro, à 0h30')

    def test_servidor_no_brasil(self):
        self.check()

    def test_servidor_em_outro_fuso(self):
        for zone in ('UTC', 'Asia/Tokyo', 'America/Los_Angeles'):
            with self.subTest(zone), override_settings(TIME_ZONE=zone), timezone.override(zone):
                self.check()

    def test_horario_de_verao_antigo_e_ano_na_data(self):
        self.assertEqual(horario.ler('2018-12-26', '21:00'), utc(2018, 12, 26, 23, 0))       # UTC-2 naquele verao
        self.assertEqual(horario.dia(utc(2027, 1, 2, 12), utc(2026, 12, 25, 12)), 'Sábado, 2 de janeiro de 2027')

    def test_o_que_nao_e_data_nao_passa(self):
        for day, hour in (('', ''), ('2026-02-30', '21:00'), ('26/12/2026', '21:00'), ('2026-12-26', '25:00'), (None, None), ('0001-01-01', '00:00')):
            self.assertIn(horario.ler(day, hour), (None, utc(1, 1, 1, 3, 6, 28)) if day == '0001-01-01' else (None,))


class Base(TableTestCase):
    def setUp(self):
        self.ana, self.bia, self.caio, self.duda = (make_profile(name) for name in ('Ana', 'Bia', 'Caio', 'Duda'))
        PlayerProfile.objects.update(is_preset=True)
        self.deck_a, self.deck_b = make_deck(self.ana, 'Deck da Ana'), make_deck(self.bia, 'Deck da Bia')
        self.start = timezone.now().replace(microsecond=0) + timedelta(days=2)
        self.night = service.create(self.ana, 'commander', self.start, 4)

    def say(self, player, choice='yes', deck=None, now=None):
        return service.answer(self.night.pk, player, choice, str(deck.id) if deck else None, now=now)

    def go(self, name, player, night=None, **data):
        self.login(player)
        return self.client.post(reverse(name, args=[(night or self.night).pk]), data)

    def see(self, player=None, now=None):
        return service.dress(Night.objects.get(pk=self.night.pk), player or self.ana, now)

    def arrive(self, minutes=0):
        """Chega a hora: a noite passa a comecar daqui a `minutes`, sem perguntar de novo."""
        Night.objects.filter(pk=self.night.pk).update(starts_at=timezone.now() + timedelta(minutes=minutes))


class PlanTests(Base):
    def test_marcar_pela_pagina_grava_a_hora_do_brasil(self):
        self.login(self.bia)
        day = horario.local(self.start).date().isoformat()
        with override_settings(TIME_ZONE='Asia/Tokyo'):
            response = self.client.post(reverse('nights'), {'kind': 'commander', 'day': day, 'hour': '21:30', 'seats': '5', 'note': ' Sem  combo '})
        night = Night.objects.get(host=self.bia)
        self.assertRedirects(response, reverse('night', args=[night.pk]), fetch_redirect_response=False)
        self.assertEqual(night.starts_at.astimezone(UTC).strftime('%H:%M'), '00:30')
        self.assertEqual((night.seats, night.note, night.kind), (5, 'Sem combo', 'commander'))
        self.assertEqual(night.answers.get().choice, 'yes')           # quem marca ja vai
        self.assertContains(self.client.get(reverse('night', args=[night.pk])), 'às 21h30')

    def test_o_que_nao_vale_volta_com_o_motivo_e_o_formulario_preenchido(self):
        self.login(self.ana)
        good = {'kind': 'commander', 'day': horario.local(self.start).date().isoformat(), 'hour': '20:00', 'seats': '4', 'note': 'x'}
        for change, text in (({'day': '2020-01-01'}, 'já passou'), ({'day': ''}, 'Escolha o dia'), ({'seats': '7'}, 'de 2 a 6'),
                             ({'seats': 'a'}, 'quantos lugares'), ({'kind': 'xadrez'}, 'Commander ou draft'), ({'day': '2100-01-01'}, 'um ano')):
            with self.subTest(change):
                response = self.client.post(reverse('nights'), {**good, **change})
                self.assertContains(response, text, status_code=400)
                self.assertContains(response, 'value="20:00"', status_code=400)
        self.assertEqual(Night.objects.count(), 1)

    def test_toque_duplo_marca_uma_noite_so(self):
        again = service.create(self.ana, 'commander', self.start, 4)
        self.assertEqual(again.pk, self.night.pk)

    def test_so_quem_marcou_muda_ou_cancela(self):
        for name, data in (('night_update', {'day': '2027-01-01', 'hour': '10:00', 'seats': '4'}), ('night_cancel', {})):
            self.go(name, self.bia, **data)
            self.assertEqual(self.see().starts_at, self.start)
            self.assertEqual(self.see().phase, 'marcada')
        self.login(self.bia)
        self.assertNotContains(self.client.get(reverse('night', args=[self.night.pk])), 'Mudar ou cancelar')
        self.go('night_cancel', self.ana)
        self.assertEqual(self.see().phase, 'cancelada')

    def test_sem_perfil_o_link_pede_o_codigo_e_volta_para_a_noite(self):
        url = reverse('night', args=[self.night.pk])
        response = self.client.get(url)
        self.assertEqual(response.status_code, 302)
        self.assertIn('next=' + url, response['Location'])
        self.client.post(reverse('night_answer', args=[self.night.pk]), {'choice': 'yes'})
        self.assertEqual(self.night.answers.count(), 1)

    def test_mudar_a_hora_pede_a_resposta_de_novo_e_mudar_os_lugares_nao(self):
        self.say(self.bia, deck=self.deck_b)
        self.say(self.caio, 'no')
        service.update(self.night.pk, self.ana, self.start, 5, 'Tragam lanche')
        self.assertEqual([row.player for row in self.see().going], [self.ana, self.bia])
        later = self.start + timedelta(days=1)
        time.sleep(0.05)          # o relogio do Windows anda de 15 em 15 ms: a resposta e a mudanca podiam sair na mesma hora
        service.update(self.night.pk, self.ana, later, 5)
        night = self.see(self.bia)
        self.assertEqual([row.player for row in night.going], [self.ana])           # quem mudou continua indo
        self.assertEqual({person.nickname for person in night.missing}, {'Bia', 'Caio', 'Duda'})
        self.assertTrue(night.must_confirm)
        self.assertEqual(night.when_before, horario.quando(self.start))
        self.assertIn('Mudou o horário. Antes era', service.invite_text(night, 'L'))
        self.say(self.bia)
        night = self.see(self.bia)
        self.assertEqual((night.my_choice, night.my_deck), ('yes', self.deck_b))    # o deck escolhido ficou

    def test_noite_de_draft_confere_o_tipo_ao_marcar(self):
        with mock.patch.object(boosters, 'check_config', side_effect=ValueError('O catálogo ainda não está pronto.')):
            with self.assertRaisesMessage(service.NightError, 'O catálogo ainda não está pronto.'):
                service.create(self.ana, 'draft', self.start, 8)
        with self.assertRaises(service.NightError):
            service.create(self.ana, 'draft', self.start, 8, draft_kind='tribal')
        with mock.patch.object(boosters, 'check_config', return_value={'sets': ['dom'], 'label': 'Dominaria'}):
            night = service.create(self.ana, 'draft', self.start, 8, draft_kind='set', draft_set='dom')
        self.assertEqual(night.draft_setup, {'kind': 'set', 'config': {'sets': ['dom']}, 'label': 'Draft: Dominaria'})


class AnswerTests(Base):
    def test_responder_pela_pagina_e_ja_deixar_o_deck(self):
        self.assertRedirects(self.go('night_answer', self.bia, choice='yes', **{'from': 'home'}),
                             reverse('night', args=[self.night.pk]) + '#deck', fetch_redirect_response=False)
        self.go('night_answer', self.bia, choice='yes', deck_id=str(self.deck_b.id))
        row = Answer.objects.get(player=self.bia)
        self.assertEqual((row.choice, row.deck), ('yes', self.deck_b))
        when = row.answered_at
        self.go('night_answer', self.bia, choice='yes', deck_id=str(self.deck_a.id))
        row.refresh_from_db()
        self.assertEqual((row.deck, row.answered_at), (self.deck_a, when))       # trocar de deck nao perde a vez
        self.assertRedirects(self.go('night_answer', self.bia, choice='no', **{'from': 'home'}), reverse('lobby_list'))
        self.assertEqual(self.see().out[0].player, self.bia)

    def test_resposta_ou_deck_que_nao_vale(self):
        self.go('night_answer', self.bia, choice='quem sabe')
        self.go('night_answer', self.bia, choice='yes', deck_id='xis')
        self.deck_b.is_valid = False
        self.deck_b.save()
        self.go('night_answer', self.bia, choice='yes', deck_id=str(self.deck_b.id))
        self.assertFalse(Answer.objects.filter(player=self.bia).exists())

    def test_quem_passa_dos_lugares_fica_na_espera_na_ordem_da_resposta(self):
        service.update(self.night.pk, self.ana, self.start, 2)
        self.say(self.bia)
        self.say(self.caio)
        night = self.see(self.caio)
        self.assertEqual(([row.player for row in night.going], [row.player for row in night.queue]), ([self.ana, self.bia], [self.caio]))
        self.assertTrue(night.in_queue)
        self.say(self.bia, 'no')
        self.assertFalse(self.see(self.caio).in_queue)

    def test_noite_cancelada_ou_passada_nao_aceita_resposta(self):
        with self.assertRaises(service.NightError):
            self.say(self.bia, now=self.start + service.KEEP_AFTER + timedelta(minutes=1))
        service.cancel(self.night.pk, self.ana)
        with self.assertRaises(service.NightError):
            self.say(self.bia)

    def test_pagina_nao_mostra_o_deck_dos_outros(self):
        self.say(self.bia, deck=self.deck_b)
        PlayerProfile.objects.filter(pk=self.duda.pk).update(is_preset=False)
        self.login(self.caio)
        page = self.client.get(reverse('night', args=[self.night.pk]))
        self.assertContains(page, 'Deck escolhido', count=1)
        self.assertNotContains(page, 'Deck da Bia')
        self.assertNotContains(page, 'Duda')            # perfil que nunca jogou com o grupo nao e cobrado


class RoomTests(Base):
    def setUp(self):
        super().setUp()
        self.say(self.ana, deck=self.deck_a)
        self.say(self.bia, deck=self.deck_b)
        self.say(self.caio)
        self.say(self.duda, 'maybe')

    def open(self, player=None):
        self.arrive()
        response = self.go('night_enter', player or self.ana)
        self.lobby = Night.objects.get(pk=self.night.pk).lobby
        return response

    def test_so_abre_perto_da_hora_e_por_quem_vai(self):
        self.go('night_enter', self.ana)
        self.assertFalse(Lobby.objects.exists())
        self.arrive(61)
        self.go('night_enter', self.ana)
        self.assertFalse(Lobby.objects.exists())
        self.arrive(59)
        self.go('night_enter', self.duda)           # talvez
        self.assertFalse(Lobby.objects.exists())
        self.go('night_enter', self.bia)            # nao precisa ser quem marcou
        self.assertEqual(Lobby.objects.count(), 1)

    def test_abre_com_quem_confirmou_sentado_e_com_deck(self):
        response = self.open()
        self.assertRedirects(response, reverse('lobby_detail', args=[self.lobby.pk]), fetch_redirect_response=False)
        seats = [(seat.player.nickname, seat.deck, seat.reserved, seat.is_ready) for seat in self.lobby.players.order_by('seat_position')]
        self.assertEqual(seats, [('Ana', self.deck_a, False, False), ('Bia', self.deck_b, True, False), ('Caio', None, True, False)])
        self.assertEqual((self.lobby.max_players, self.lobby.kind), (4, 'normal'))
        self.go('night_enter', self.bia)             # segundo toque: a mesma sala
        self.assertEqual(Lobby.objects.count(), 1)

    def test_quem_faltou_nao_trava_e_fica_fora_da_partida(self):
        self.open()
        self.login(self.bia)
        self.client.get(reverse('lobby_detail', args=[self.lobby.pk]))       # Bia chegou
        self.assertFalse(self.lobby.players.get(player=self.bia).reserved)
        self.lobby.players.filter(player__in=[self.ana, self.bia]).update(is_ready=True)
        self.assertTrue(self.lobby.can_start())
        result = start_game(self.lobby.pk)
        self.assertTrue(result['success'], result)
        self.lobby.refresh_from_db()
        self.assertEqual({seat.player for seat in self.lobby.game.players.all()}, {self.ana, self.bia})
        self.assertEqual(self.see().phase, 'comecou')

    def test_sozinho_nao_comeca_so_com_lugares_guardados(self):
        self.open()
        self.lobby.players.filter(player=self.ana).update(is_ready=True)
        self.assertFalse(self.lobby.can_start())

    def test_lugar_guardado_acompanha_a_resposta_e_quem_responde_depois_vem_com_o_deck(self):
        self.open()
        self.say(self.caio, 'yes', self.deck_a)
        self.assertEqual(self.lobby.players.get(player=self.caio).deck, self.deck_a)
        self.say(self.caio, 'no')
        self.assertFalse(self.lobby.players.filter(player=self.caio).exists())
        self.say(self.duda, 'yes', self.deck_b)
        self.login(self.duda)
        self.client.get(reverse('lobby_detail', args=[self.lobby.pk]))
        self.assertEqual(self.lobby.players.get(player=self.duda).deck, self.deck_b)

    def test_liberar_lugar_so_de_quem_nao_chegou_e_so_por_quem_esta_na_sala(self):
        self.open()
        url = reverse('lobby_detail', args=[self.lobby.pk])
        self.login(self.duda)
        self.client.post(url, {'action': 'free_seat', 'player_id': str(self.bia.pk)})
        self.assertTrue(self.lobby.players.filter(player=self.bia).exists())
        self.login(self.ana)
        data = self.client.post(url, {'action': 'free_seat', 'player_id': str(self.bia.pk)}, HTTP_X_REQUESTED_WITH='XMLHttpRequest').json()
        self.assertTrue(data['ok'])
        self.assertFalse(self.lobby.players.filter(player=self.bia).exists())
        data = self.client.post(url, {'action': 'free_seat', 'player_id': str(self.ana.pk)}, HTTP_X_REQUESTED_WITH='XMLHttpRequest').json()
        self.assertFalse(data['ok'])

    def test_deck_que_deixou_de_valer_vem_vazio(self):
        self.deck_b.is_valid = False
        self.deck_b.save()
        self.open()
        self.assertIsNone(self.lobby.players.get(player=self.bia).deck)

    def test_mesa_cheia_de_lugar_guardado_continua_com_entrada_para_o_dono_do_lugar(self):
        Night.objects.filter(pk=self.night.pk).update(seats=2)
        self.open()
        self.login(self.bia)
        self.assertContains(self.client.get(reverse('lobby_list')), 'href="/lobby/%s/"' % self.lobby.pk)
        self.login(self.duda)
        self.assertNotContains(self.client.get(reverse('lobby_list')), 'href="/lobby/%s/"' % self.lobby.pk)

    def test_mudar_ou_cancelar_com_gente_na_sala_nao_deixa(self):
        self.open()
        with self.assertRaisesMessage(service.NightError, 'Já tem gente na sala'):
            service.cancel(self.night.pk, self.ana)
        self.lobby.players.filter(player=self.ana).delete()
        service.cancel(self.night.pk, self.ana)
        self.assertFalse(Lobby.objects.exists())

    def test_sala_apagada_pode_ser_aberta_de_novo(self):
        self.open()
        self.lobby.delete()
        self.assertEqual(self.see().phase, 'hora')

    def test_varredura_dos_ausentes_nao_leva_o_lugar_guardado(self):
        from asgiref.sync import async_to_sync
        from realtime.consumers import LobbyConsumer
        self.open()
        # Ninguem conectado ha muito tempo: sai quem tinha chegado, fica o lugar guardado
        async_to_sync(LobbyConsumer().remove_absent)(str(self.lobby.pk), 0)
        self.assertEqual({seat.player for seat in self.lobby.players.all()}, {self.bia, self.caio})


class DraftNightTests(Base):
    def test_abre_o_draft_e_cada_um_senta_quando_chega(self):
        with mock.patch.object(boosters, 'check_config', return_value={'label': 'Todas as épocas'}):
            self.night = service.create(self.ana, 'draft', self.start + timedelta(hours=1), 4)
            self.say(self.bia)
            self.arrive()
            response = self.go('night_enter', self.ana)
        event = Night.objects.get(pk=self.night.pk).draft
        self.assertRedirects(response, reverse('draft_room', args=[event.pk]), fetch_redirect_response=False)
        self.assertEqual((event.seats, event.kind, event.host), (4, 'general', self.ana))
        self.assertEqual(event.places.count(), 1)              # a Bia ainda nao chegou: nao segura as escolhas
        self.go('night_enter', self.bia)
        self.assertEqual({seat.player for seat in event.places.all()}, {self.ana, self.bia})
        self.assertEqual(self.see().phase, 'aberta')


class HomeTests(Base):
    def home(self, player):
        self.login(player)
        return self.client.get(reverse('lobby_list'))

    def test_sem_noite_marcada_nao_ha_cartao(self):
        self.night.delete()
        response = self.home(self.bia)
        self.assertNotContains(response, 'night-card')
        self.assertContains(response, 'Combinar uma noite')

    def test_mostra_a_proxima_e_quantas_ha_alem_dela(self):
        service.create(self.ana, 'commander', self.start + timedelta(days=5), 4)
        first = service.create(self.bia, 'commander', self.start - timedelta(days=1), 4)
        response = self.home(self.caio)
        self.assertEqual(response.context['noite']['night'], first)
        self.assertContains(response, 'Mais 2 noites marcadas')
        self.assertContains(response, 'night-card', count=1)
        self.assertContains(response, 'Vai 1 de 4')

    def test_na_hora_o_botao_abre_e_depois_entra(self):
        self.say(self.bia)
        self.arrive(30)
        self.assertContains(self.home(self.bia), 'Abrir a sala')
        self.assertNotContains(self.home(self.caio), 'Abrir a sala')
        self.go('night_enter', self.bia)
        self.assertContains(self.home(self.caio), 'Entrar na sala')
        lobby = Night.objects.get(pk=self.night.pk).lobby
        Lobby.objects.filter(pk=lobby.pk).update(status='in_game')
        self.assertNotContains(self.home(self.caio), 'night-card')

    def test_cancelada_avisa_quem_ia_ate_ele_dizer_que_entendeu(self):
        self.say(self.bia)
        self.say(self.caio, 'no')
        service.cancel(self.night.pk, self.ana)
        self.assertContains(self.home(self.bia), 'Noite de Commander cancelada.')
        self.assertNotContains(self.home(self.caio), 'Noite de Commander cancelada.')
        self.assertNotContains(self.home(self.ana), 'Noite de Commander cancelada.')
        self.go('night_seen', self.bia, **{'from': 'home'})
        self.assertNotContains(self.home(self.bia), 'Noite de Commander cancelada.')

    def test_o_cartao_sozinho_e_o_mesmo_do_inicio(self):
        self.login(self.bia)
        response = self.client.get(reverse('night_card'))
        self.assertContains(response, 'night-card')
        self.assertEqual(response['Cache-Control'], 'no-store')


class TextTests(Base):
    def test_convite_e_lembrete(self):
        self.say(self.bia)
        self.say(self.caio, 'maybe')
        service.update(self.night.pk, self.ana, self.start, 4, 'Decks tranquilos')
        night = self.see()
        text = service.invite_text(night, 'https://x/n')
        when = horario.quando(self.start)
        self.assertEqual(text.splitlines(), [
            'Noite de Commander: %s (horário de Brasília)' % (when[:1].lower() + when[1:]), 'Decks tranquilos', 'Vão: Ana e Bia',
            'Responda se vai e já escolha o deck: https://x/n'])
        self.assertTrue(service.reminder_text(night, 'https://x/n').startswith('Duda, falta a sua resposta: '))
        self.say(self.duda, 'no')
        self.assertEqual(service.reminder_text(self.see(), 'L'), '')

    @override_settings(CSRF_TRUSTED_ORIGINS=['https://testserver:8443'])
    def test_link_do_convite_usa_o_endereco_publicado_com_a_porta(self):
        self.login(self.ana)
        page = self.client.get(reverse('night', args=[self.night.pk]))
        self.assertEqual(page.context['link'], 'https://testserver:8443/noite/%s/' % self.night.pk)

    def test_calendario(self):
        note = 'Tragam lanche; é na casa da Ana, às vezes chove; ' * 3
        service.update(self.night.pk, self.ana, utc(2027, 3, 6, 0, 0), 4, note, now=utc(2027, 3, 1))
        self.login(self.bia)
        with override_settings(TIME_ZONE='Asia/Tokyo'):
            response = self.client.get(reverse('night_calendar', args=[self.night.pk]))
        self.assertEqual(response['Content-Type'], 'text/calendar; charset=utf-8')
        self.assertIn('noite-05-03.ics', response['Content-Disposition'])         # 21h do dia 5 no Brasil
        raw = response.content
        self.assertTrue(all(len(line) <= 75 for line in raw.split(b'\r\n')))
        self.assertNotIn(b'\n', raw.replace(b'\r\n', b''))
        text = raw.decode('utf-8').replace('\r\n ', '')
        for line in ('BEGIN:VCALENDAR', 'DTSTART:20270306T000000Z', 'DTEND:20270306T030000Z', 'SEQUENCE:1', 'SUMMARY:Noite de Commander', 'STATUS:CONFIRMED'):
            self.assertIn(line + '\r\n', text)
        self.assertIn('Tragam lanche\\; é na casa da Ana\\, às vezes', text)
        night = service.cancel(self.night.pk, self.ana, now=utc(2027, 3, 2))
        self.assertIn('STATUS:CANCELLED', calendario.arquivo(night, 'L', utc(2027, 3, 2)))
