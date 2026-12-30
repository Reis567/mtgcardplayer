"""DRAFT: as regras do draft. Unico lugar que muda o estado de um DraftEvent.

Como anda
- Cada lugar tem a sua fila de pacotes. O pacote da frente e o que esta na mao; escolher passa o pacote
  para a fila do vizinho na mesma hora, sem esperar a mesa. Passa para a esquerda (posicao + 1) nas
  rodadas impares e para a direita nas pares. A ultima carta do pacote vai sozinha.
- Bots e quem saiu escolhem na mesma transacao da jogada que lhes entregou o pacote.
- O prazo de cada escolha fica gravado no lugar (pick_deadline). `tick` aplica os prazos vencidos;
  `resume` devolve o tempo em que o servidor ficou parado ou sem ninguem conectado.

Quem some
- Prazo vencido: vai a carta marcada na tela ou, sem marca, a que os bots escolheriam com aquela pilha.
- Tres prazos perdidos seguidos: entra no automatico (escolhe em AUTO_SECONDS, para nao segurar a mesa)
  ate mexer em algo ou reconectar.
- Sair no meio: o lugar continua sendo dele, no automatico, e ele pode voltar. Nao vira bot: a pilha e o
  deck sao dele, e o torneio sabe quem e quem. Se todas as pessoas sairem, o draft e cancelado.
- Anfitriao fora do ar por HOST_GRACE: outra pessoa conectada vira anfitria.
"""
import copy
import logging
import random
import re
import secrets
from collections import defaultdict
from datetime import timedelta

from django.db import transaction
from django.db.models import Count
from django.utils import timezone

from accounts.models import PlayerProfile
from cards.models import Card

from . import boosters, bots, bridge, commander, cubes, halves, live, piles, pod, ratings, surprises, tribes
from .models import DraftEvent, DraftPack, DraftPick, DraftSeat

log = logging.getLogger('draft')

MIN_SEATS, MAX_SEATS = 2, 8
MIN_PACKS, MAX_PACKS = 3, 5
PICK_SECONDS = {'relaxed': 120, 'normal': 60, 'fast': 30, 'none': 0}
MODES = ('draft', 'sealed', *piles.WAYS)
WIDE_PACKS = 10          # carta queimada e grade gastam mais pacotes para a mesma pilha
LEAGUE_PACK = 100        # numero do pacote ganho em cada derrota do selado em liga: 101, 102...
LEAST_CARDS = 36         # pilha menor que isto nao da um deck
SEALED_PACKS = 6
SEALED_CHOICES = (5, 6, 7, 8)
SEALED_BUILD = (900, 1500, 2400, 0)
GRACE = 1.5              # folga da rede: o clique no ultimo segundo ainda vale
AUTO_SECONDS = 4         # quem esta no automatico
MISSES_TO_AUTO = 3
AWAY_TO_AUTO = 300       # sem limite de tempo: fora do ar por isso, o servidor passa a escolher
HOST_GRACE = 120
CLOCK_EVERY = 4          # de quanto em quanto o relogio e gravado
WAITING_HOURS = 24       # mesa que nunca comecou some da lista
STUCK_DAYS = 14
TEST_HOURS = 24          # draft de teste terminado fica esse tempo antes de ser apagado
MIN_DECK = 40
MIN_PACK = 12
LEVELS = ('noob', 'medio', 'bom', 'hard')
BOT_NAMES = ('Lobo', 'Coruja', 'Raposa', 'Urso', 'Falcão', 'Lince', 'Tigre', 'Corvo')
BOT_COLORS = ('#9aa3ad', '#b9a98a', '#8d9c8f')


class DraftError(ValueError):
    """Pedido que nao vale. `code` e para a tela; o texto e para o jogador."""

    def __init__(self, message, code='invalid'):
        super().__init__(message)
        self.code = code


# ---------------------------------------------------------------- criar, entrar, sair
def _int_between(value, low, high, name):
    try:
        value = int(value)
    except (TypeError, ValueError):
        raise DraftError(f'{name}: número inválido.') from None
    if not low <= value <= high:
        raise DraftError(f'{name}: escolha de {low} a {high}.')
    return value


def _one_way(mode, config):
    """As regras que nao combinam entre si: fica a mais forte, e o que nao cabe no jeito escolhido sai."""
    off = {'draft': ('same', 'league', 'halves'), 'sealed': ('double', 'burn', 'size')}.get(
        mode, ('same', 'league', 'halves', 'double', 'burn', 'commander') + (() if mode == 'open' else ('size',)))
    order = ('commander', 'burn', 'double') if mode == 'draft' else ('halves', 'commander', 'league', 'same')
    won = next((key for key in order if config.get(key) is True and key not in off), None)
    drop = set(off) | {key for key in order if key != won} | ({'size'} if won == 'commander' else set())
    return {key: value for key, value in config.items() if key not in drop}


def _time_to_build(mode, pick_seconds, bigger=False, made=False):
    if not pick_seconds:
        return 0
    if made:                     # as metades ja vem montadas
        return 900
    return 1500 if mode == 'sealed' or bigger else 1200 if pick_seconds >= 100 else 900 if pick_seconds >= 45 else 480


def create_event(host, *, name='', kind='set', config=None, seats=8, packs=3, pick_seconds=60, best_of=3, fill_bots=True,
                 bot_level='bom', build_seconds=None, mode='draft', test=False, before=None):
    """Cria o draft e senta quem criou. DraftError (ValueError) com texto em portugues se algo nao valer."""
    if host is None or not host.listed:
        raise DraftError('Entre com o seu perfil para criar um draft.')
    seats = _int_between(seats, MIN_SEATS, MAX_SEATS, 'Lugares')
    if mode not in MODES:
        raise DraftError('Jeito de jogar desconhecido.')
    config = _one_way(mode, dict(config or {}))
    if mode in piles.WAYS:              # mesa aberta: um por vez, e pilha nao e pacote
        low, high = piles.WAYS[mode].seats_range
        seats = max(low, min(high, seats))
    if config.get('commander') is True:
        seats, best_of = min(seats, commander.MAX_SEATS), 1
        config.update(double=True, same=False, rounds='')
    if config.get('halves') is True:
        kind, packs = DraftEvent.GENERAL, halves.OFFER
    elif mode == 'sealed':
        packs = packs if packs in SEALED_CHOICES else SEALED_PACKS
    else:
        packs = _int_between(packs, MIN_PACKS, WIDE_PACKS if mode == 'grid' or config.get('burn') is True else MAX_PACKS, 'Pacotes')
    pick_seconds = _int_between(pick_seconds, 0, 600, 'Tempo por escolha')
    if 0 < pick_seconds < 10:
        raise DraftError('Tempo por escolha: o mínimo é 10 segundos.')
    best_of = _int_between(best_of, 1, 3, 'Melhor de')
    if best_of == 2:
        raise DraftError('Melhor de: escolha 1 ou 3.')
    if bot_level not in LEVELS:
        raise DraftError('Nível de bot desconhecido.')
    if build_seconds is None:
        build_seconds = _time_to_build(mode, pick_seconds, config.get('commander') is True, config.get('halves') is True)
    build_seconds = _int_between(build_seconds, 0, 3600, 'Tempo de montagem')
    try:
        config = boosters.check_config(kind, config, seats=seats, packs=packs, event=before)
    except ValueError as problem:
        raise DraftError(str(problem)) from None
    if mode != 'sealed' and boosters.kept(config, packs) < LEAST_CARDS:
        raise DraftError('Com pacotes desse tamanho cada um fica com poucas cartas. Aumente os pacotes por jogador.')
    name = ' '.join(str(name or '').split())[:80] or f'Draft de {host.nickname}'
    sweep()
    with transaction.atomic():
        event = DraftEvent.objects.create(
            name=name, host=host, kind=kind, config=config, seats=seats, packs=packs, pick_seconds=pick_seconds,
            build_seconds=build_seconds, best_of=best_of, fill_bots=bool(fill_bots), bot_level=bot_level, mode=mode, test=bool(test))
        DraftSeat.objects.create(event=event, player=host, position=0)
        if kind == DraftEvent.CUBE:             # a lista fica com o draft: mexer no cubo depois nao muda este
            cubes.freeze(event, config['cube'], before)
    return event


def _locked(event):
    """O evento relido dentro da transacao (que ja tem a vez de gravar)."""
    found = DraftEvent.objects.filter(pk=getattr(event, 'pk', event)).first()
    if found is None:
        raise DraftError('Este draft não existe mais.', 'gone')
    return found


def _still(event):
    if event.paused_at:
        raise DraftError('O draft está em pausa.', 'paused')


def _touch(event, *fields):
    event.version += 1
    event.save(update_fields=['version', *fields])
    event_id = event.pk
    transaction.on_commit(lambda: live.notify(event_id))


def seat_of(event, player):
    return DraftSeat.objects.filter(event=event, player=player).select_related('player').first() if player else None


def join(event, player):
    """Senta o jogador (ou devolve o lugar que ja e dele, inclusive para quem tinha saido)."""
    if player is None or not player.listed:
        raise DraftError('Entre com o seu perfil para participar.')
    with transaction.atomic():
        event = _locked(event)
        seat = seat_of(event, player)
        if seat:
            if (seat.left or seat.auto) and event.status in (event.DRAFTING, event.BUILDING):
                _back(event, seat)
            return seat
        if event.status != event.WAITING:
            raise DraftError('Este draft foi cancelado.' if event.status == event.CANCELLED else 'Este draft já começou.', 'started')
        taken = set(event.places.values_list('position', flat=True))
        free = [position for position in range(event.seats) if position not in taken]
        if not free:
            raise DraftError('Todos os lugares estão ocupados.', 'full')
        seat = DraftSeat.objects.create(event=event, player=player, position=free[0])
        _touch(event)
        return seat


def _back(event, seat):
    """Voltou: o relogio dele recomeca inteiro."""
    seat.left = seat.auto = False
    seat.missed = 0
    seat.pick_deadline = None
    seat.save(update_fields=['left', 'auto', 'missed', 'pick_deadline'])
    if event.status == event.DRAFTING:
        table = table_of(event)
        table.settle(timezone.now())
        table.save()
    _touch(event)


def pause(event, player, on=True):
    """Alguem da mesa para (ou solta) o relogio. Parado, ninguem escolhe e nenhum prazo corre."""
    with transaction.atomic():
        event = _locked(event)
        seat = seat_of(event, player)
        if seat is None or seat.left:
            raise DraftError('Só quem está na mesa pode pausar.', 'forbidden')
        if event.status not in (event.DRAFTING, event.BUILDING):
            raise DraftError('Não há o que pausar agora.', 'phase')
        if bool(event.paused_at) == bool(on):
            return
        now = timezone.now()
        if on:
            event.paused_at, event.paused_by = now, player.nickname
        else:
            _shift(event, now - event.paused_at)
            event.paused_at, event.paused_by, event.clock_at = None, '', now
        _touch(event, 'paused_at', 'paused_by', 'clock_at', 'build_deadline')


def _shift(event, gap):
    """Empurra todos os prazos: o tempo parado nao conta contra ninguem."""
    for seat in event.places.filter(pick_deadline__isnull=False):
        seat.pick_deadline += gap
        seat.save(update_fields=['pick_deadline'])
    if event.build_deadline:
        event.build_deadline += gap
    moved = False
    for stage in ('gift', 'swap'):
        found = event.fate.get(stage)
        if found and found.get('until') and not found.get('done'):
            found['until'] += int(gap.total_seconds() * 1000)
            moved = True
    if moved:
        event.save(update_fields=['fate'])


def _other(event, player, position):
    """O lugar de outra pessoa da mesa, para quem esta sentado mexer com ela."""
    mine = seat_of(event, player)
    if mine is None or mine.left:
        raise DraftError('Você não está neste draft.', 'forbidden')
    seat = event.places.select_related('player').filter(position=position).first() if position is not None else None
    if seat is None or seat.pk == mine.pk or seat.player.is_bot:
        raise DraftError('Escolha outra pessoa da mesa.')
    return seat


NUDGE_EVERY = 15
_nudged = {}


def nudge(event, player, position):
    """Chama quem esta segurando a mesa. So um aviso na tela dela, de tempos em tempos."""
    seat = _other(event, player, position)
    key, now = (event.pk, player.pk, seat.pk), timezone.now().timestamp()
    if now - _nudged.get(key, 0) < NUDGE_EVERY:
        raise DraftError('Você já chamou agora há pouco. Espere alguns segundos.', 'wait')
    if len(_nudged) > 500:
        _nudged.clear()
    _nudged[key] = now
    if not live.whisper(event.pk, seat.player_id, {'type': 'nudge', 'from': player.nickname}):
        raise DraftError(f'{seat.player.nickname} está sem conexão agora.', 'away')
    return {'nickname': seat.player.nickname}


def push_seat(event, player, position):
    """O anfitriao faz a mesa andar por quem sumiu: escolha automatica, ou o deck fechado na montagem.

    Vale para quem esta fora do ar, ou para qualquer um quando a mesa e sem limite de tempo (com relogio, o
    prazo ja resolve). A pessoa volta sozinha: basta marcar uma carta ou tocar em "Voltar a mexer".
    """
    with transaction.atomic():
        event = _locked(event)
        if event.host_id != getattr(player, 'pk', None):
            raise DraftError('Só o anfitrião pode fazer isso.', 'forbidden')
        _still(event)
        seat = _other(event, player, position)
        timed = event.pick_seconds if event.status == event.DRAFTING else event.build_seconds
        if timed and str(seat.player_id) in live.online(event.pk):
            raise DraftError(f'{seat.player.nickname} está aqui e o relógio já está correndo.')
        if event.status == event.DRAFTING:
            table = table_of(event)
            seat = table.seats[seat.position]
            seat.auto, seat.pick_deadline = True, None
            table.dirty_seats.add(seat)
            table.settle(timezone.now())
            table.save()
        elif event.status == event.BUILDING:
            _act_for(event, seat)
        else:
            raise DraftError('Não é hora disso.', 'phase')
        _touch(event)
        _maybe_play(event)


def again(event, player):
    """Outro draft igual, com o convite na tela de quem jogou este. O segundo a pedir senta no que ja existe."""
    if not DraftSeat.objects.filter(event=event, player=player).exists():
        raise DraftError('Só quem jogou este draft pode chamar de novo.', 'forbidden')
    with transaction.atomic():
        event = _locked(event)
        if event.status not in (event.PLAYING, event.FINISHED, event.CANCELLED):
            raise DraftError('Este draft ainda não acabou.', 'phase')
        found = event.next
        if found is None or found.status != found.WAITING:
            seats = min(MAX_SEATS, max(MIN_SEATS, event.seats))
            name = re.sub(r' \(de novo\)$', '', event.name)[:70] + ' (de novo)'
            found = create_event(player, name=name, kind=event.kind, config=event.config, seats=seats, packs=event.packs,
                                 pick_seconds=event.pick_seconds, best_of=event.best_of, fill_bots=event.fill_bots,
                                 bot_level=event.bot_level, build_seconds=event.build_seconds, mode=event.mode, test=event.test, before=event)
            event.next = found
            _touch(event, 'next')
        else:
            join(found, player)
    return {'id': str(found.pk)}


def leave(event, player):
    with transaction.atomic():
        event = _locked(event)
        seat = seat_of(event, player)
        if seat is None or seat.left or event.status in (event.PLAYING, event.FINISHED, event.CANCELLED):
            return
        people = [other for other in event.places.select_related('player')
                  if not other.player.is_bot and other.pk != seat.pk and not other.left]
        if event.status == event.WAITING:
            seat.delete()
        else:
            seat.left = True
            seat.save(update_fields=['left'])
        if not people:
            _cancel(event, 'Todo mundo saiu da mesa.')
            return
        if event.host_id == player.pk:
            event.host = min(people, key=lambda other: other.position).player
            event.save(update_fields=['host'])
        if event.paused_at:           # a pausa acaba com a saida: ninguem mais pode estar esperando por ela
            _shift(event, timezone.now() - event.paused_at)
            event.paused_at, event.paused_by, event.clock_at = None, '', timezone.now()
            event.save(update_fields=['paused_at', 'paused_by', 'clock_at', 'build_deadline'])
        if event.status == event.DRAFTING:
            table = table_of(event)
            table.settle(timezone.now())
            table.save()
        elif event.status == event.BUILDING:
            _act_for(event, seat)
        _touch(event)
        _maybe_play(event)


def _cancel(event, note):
    event.status = event.CANCELLED
    event.note = note[:200]
    event.finished_at = timezone.now()
    event.build_deadline = None
    _touch(event, 'status', 'note', 'finished_at', 'build_deadline')


def cancel(event, player):
    with transaction.atomic():
        event = _locked(event)
        if event.host_id != getattr(player, 'pk', None):
            raise DraftError('Só quem comanda a mesa pode cancelar.', 'forbidden')
        if event.status == event.CANCELLED:
            return
        if event.status not in (event.WAITING, event.DRAFTING, event.BUILDING):
            raise DraftError('Já está valendo: não dá mais para cancelar o draft.')
        _cancel(event, f'Cancelado por {player.nickname}.')


def set_fill_bots(event, player, value):
    with transaction.atomic():
        event = _locked(event)
        if event.host_id != getattr(player, 'pk', None):
            raise DraftError('Só quem comanda a mesa pode mudar isso.', 'forbidden')
        if event.status != event.WAITING:
            raise DraftError('O draft já começou.', 'started')
        event.fill_bots = bool(value)
        _touch(event, 'fill_bots')


def configure(event, player, data):
    """O anfitriao acerta a mesa enquanto espera: lugares, nivel dos bots, tempo e tamanho do confronto.
    So muda o que veio no pedido."""
    with transaction.atomic():
        event = _locked(event)
        if event.host_id != getattr(player, 'pk', None):
            raise DraftError('Só quem comanda a mesa pode mudar isso.', 'forbidden')
        if event.status != event.WAITING:
            raise DraftError('O draft já começou.', 'started')
        changed = []
        if data.get('seats') is not None:
            high = piles.WAYS[event.mode].seats_range[1] if piles.on(event) else commander.MAX_SEATS if commander.on(event) else MAX_SEATS
            if high == MIN_SEATS:
                raise DraftError('Este draft é só para dois.')
            seats = _int_between(data['seats'], MIN_SEATS, high, 'Lugares')
            sitting = list(event.places.order_by('position'))
            if seats < len(sitting):
                raise DraftError('Já tem mais gente sentada do que isso.')
            try:
                boosters.check_config(event.kind, event.config, seats=seats, packs=event.packs, event=event)
            except ValueError as problem:
                raise DraftError(str(problem)) from None
            for index, seat in enumerate(sitting):      # sem buracos: quem estava num lugar que sumiu continua sentado
                if seat.position != index:
                    seat.position = index
                    seat.save(update_fields=['position'])
            event.seats = seats
            changed.append('seats')
        if data.get('bot_level') is not None:
            if data['bot_level'] not in LEVELS:
                raise DraftError('Nível de bot desconhecido.')
            event.bot_level = data['bot_level']
            changed.append('bot_level')
        if data.get('best_of') is not None and not commander.on(event):
            if data['best_of'] not in (1, 3):
                raise DraftError('Melhor de: escolha 1 ou 3.')
            event.best_of = data['best_of']
            changed.append('best_of')
        if data.get('test') is not None:
            event.test = bool(data['test'])
            changed.append('test')
        if data.get('pick_seconds') is not None and event.mode != 'sealed':
            if data['pick_seconds'] not in PICK_SECONDS.values():
                raise DraftError('Tempo por escolha desconhecido.')
            event.pick_seconds = data['pick_seconds']
            event.build_seconds = _time_to_build(event.mode, event.pick_seconds, commander.on(event))
            changed += ['pick_seconds', 'build_seconds']
        if data.get('build_seconds') is not None and event.mode == 'sealed':
            if data['build_seconds'] not in SEALED_BUILD:
                raise DraftError('Tempo de montagem desconhecido.')
            event.build_seconds = data['build_seconds']
            changed.append('build_seconds')
        if event.config.get('league') and event.seats == 2 and event.best_of == 1:
            raise DraftError('Na liga de dois, cada confronto precisa ser melhor de 3: quem perde abre um pacote para o jogo seguinte.')
        if changed:
            _touch(event, *changed)


# ---------------------------------------------------------------- comecar
def _bot(level, index):
    """Perfil de sistema do bot de draft numero `index` neste nivel (criado na primeira vez)."""
    slug = f'bot-draft-{level}-{index + 1}'
    profile = PlayerProfile.objects.filter(slug=slug, is_bot=True).first()
    if profile is None:
        profile = PlayerProfile.objects.create(
            nickname=f'Bot {BOT_NAMES[index]}', slug=PlayerProfile.unique_slug(slug), is_bot=True, bot_level=level, active=False,
            avatar_color=BOT_COLORS[index % 3], avatar_url=f'/static/img/bot/{level}.svg')
    elif profile.active or profile.bot_level != level:
        profile.active, profile.bot_level = False, level
        profile.save(update_fields=['active', 'bot_level'])
    return profile


def token():
    return secrets.token_urlsafe(9)


def start(event, player, rng=None):
    """Fecha a mesa, abre os pacotes e comeca. So o anfitriao."""
    rng = rng or random.SystemRandom()
    event = _locked(event)

    def check(event):
        if event.status != event.WAITING:
            raise DraftError('Este draft foi cancelado.' if event.status == event.CANCELLED else 'O draft já começou.', 'started')
        if event.host_id != getattr(player, 'pk', None):
            raise DraftError('Só quem comanda a mesa pode começar.', 'forbidden')
        people = event.places.count()
        if people < 2 and not event.fill_bots:
            raise DraftError('Falta gente: espere mais alguém ou complete a mesa com bots.')
        return event.seats if event.fill_bots else people
    started = (event.DRAFTING, event.BUILDING) if event.mode == 'sealed' else (event.DRAFTING,)
    if event.status in started and event.host_id == getattr(player, 'pk', None):
        return event            # clique duplo ou reenvio
    count = check(event)
    # Abrir pacotes le o catalogo: fora da transacao, para nao segurar a vez de gravar de quem esta jogando
    try:
        opener = boosters.Opener(event, rng)
        hands = halves.deal(event, count, rng) if halves.on(event) else None
        if hands:                                                       # cada metade entra como um pacote de quem a recebeu
            rounds = [[hand[number]['cards'] for hand in hands] for number in range(event.packs)]
        elif event.mode == 'sealed' and event.config.get('same'):         # espelho: a mesma pilha para todos
            rounds = [[[card.pk for card in opener.open(number)]] * count for number in range(1, event.packs + 1)]
        else:
            rounds = [[[card.pk for card in opener.open(number)] for _ in range(count)] for number in range(1, event.packs + 1)]
        fate = surprises.draw(event, count, rng)
        _gild(event, fate, rounds, rng)
        short = event.config.get('size')
        if short:
            rounds = [[boosters.shrink(cards, short, rng) for cards in opened] for opened in rounds]
        if commander.on(event):           # cada pacote ganha lendas e mana, depois do sorteio do dourado
            more = commander.extras(event, count * event.packs, rng)
            if not more:
                raise boosters.NotReady('Não há criaturas lendárias no catálogo para este draft.')
            rounds = [[cards + more[number * count + at] for at, cards in enumerate(opened)] for number, opened in enumerate(rounds)]
    except boosters.NotReady as problem:
        raise DraftError(str(problem), 'not_ready') from None
    if min(len(cards) for opened in rounds for cards in opened) < min(MIN_PACK, event.config.get('size') or MIN_PACK):
        log.error('draft %s: pacote curto', event.pk)
        raise DraftError('Não há cartas suficientes para esta mesa. Crie outro draft com menos lugares ou outro tema.', 'not_ready')
    with transaction.atomic():
        event = _locked(event)
        if event.status in started and event.host_id == player.pk:
            return event
        if check(event) != count:
            raise DraftError('A mesa mudou enquanto os pacotes eram abertos. Tente de novo.', 'retry')
        seats = list(event.places.select_related('player'))
        for index in range(count - len(seats)):
            seats.append(DraftSeat(event=event, player=_bot(event.bot_level, index), position=0))
        rng.shuffle(seats)            # lugares sorteados: ninguem escolhe de quem recebe
        for index, seat in enumerate(seats):       # posicoes provisorias: a restricao e conferida linha a linha
            if seat.pk:
                DraftSeat.objects.filter(pk=seat.pk).update(position=100 + index)
        for index, seat in enumerate(seats):
            seat.position = index
            seat.save()
        if event.mode == 'sealed':
            if hands:
                event.piles = {'halves': {str(at): [{key: row[key] for key in ('label', 'color', 'theme')} for row in hand] for at, hand in enumerate(hands)}}
            return _deal_sealed(event, seats, rounds, fate)
        event.fate = fate
        if piles.on(event):
            return _deal_shared(event, rounds, count, rng)
        packs = []
        for number, opened in enumerate(rounds, 1):
            size = min(len(cards) for cards in opened)
            for origin, cards in enumerate(opened):
                packs.append(DraftPack(event=event, pack_number=number, origin=origin, holder=origin, size=size,
                                       cards=[[token(), pk] for pk in cards[:size]]))
        DraftPack.objects.bulk_create(packs)
        now = timezone.now()
        event.status, event.seats, event.started_at, event.clock_at, event.pack_number = event.DRAFTING, count, now, now, 1
        event.save(update_fields=['status', 'seats', 'started_at', 'clock_at', 'pack_number', 'fate'])
        table = Table(event)
        table.settle(now)
        table.save()
        _touch(event)
    return event


def _deal_shared(event, rounds, count, rng):
    """Mesa aberta (draft/piles.py): o que foi aberto vai para o meio da mesa."""
    now = timezone.now()
    event.status, event.seats, event.started_at, event.clock_at, event.pack_number = event.DRAFTING, count, now, now, 1
    event.piles = piles.WAYS[event.mode].deal(rounds, count, token, rng)
    event.save(update_fields=['status', 'seats', 'started_at', 'clock_at', 'pack_number', 'fate', 'piles'])
    table = table_of(event)
    table.settle(now)
    table.save()
    _touch(event)
    return event


def _gild(event, fate, rounds, rng):
    """Troca um dos pacotes abertos pelo dourado, do mesmo tamanho. Sem raras suficientes, a surpresa nao acontece."""
    spot = fate.get('golden')
    if not spot:
        return
    opened = rounds[spot['pack'] - 1]
    size = min(len(cards) for cards in opened)
    gold = [card.pk for card in boosters.golden_pack(event, spot['pack'], rng)][:size]
    if len(gold) < size:
        fate.pop('golden')
        fate['drawn'].remove(surprises.GOLDEN)
        return
    if event.mode == 'sealed' and event.config.get('same'):
        rounds[spot['pack'] - 1] = [gold] * len(opened)
    else:
        opened[spot['origin']] = gold


def _deal_sealed(event, seats, rounds, fate):
    """Selado: os seis pacotes de cada um viram a pilha dele na hora, e a mesa vai direto para a montagem."""
    now = timezone.now()
    picks = []
    for number, opened in enumerate(rounds, 1):
        for seat, cards in zip(seats, opened):
            picks += [DraftPick(seat=seat, card_id=pk, pack_number=number, pick_number=spot, token=token()) for spot, pk in enumerate(cards, 1)]
    DraftPick.objects.bulk_create(picks)
    event.seats, event.started_at, event.clock_at, event.pack_number, event.fate = len(seats), now, now, event.packs, fate
    event.save(update_fields=['seats', 'started_at', 'clock_at', 'pack_number', 'fate', 'piles'])
    _begin_building(event, now)
    if event.status == event.BUILDING:
        _touch(event)
    return event


# ---------------------------------------------------------------- a mesa
def pick_limit(event, left, size):
    """Segundos para escolher com `left` cartas no pacote: o tempo cheio na primeira, um terco no fim."""
    if not event.pick_seconds:
        return 0
    share = (left - 1) / max(1, size - 1)
    return max(8, round(event.pick_seconds * (0.3 + 0.7 * share)))


def burning(event):
    """Carta queimada: leva uma e tira outra do jogo antes de passar."""
    return event.mode == 'draft' and event.config.get('burn') is True


def doubled(event):
    """O pacote para duas vezes em cada mao: duas cartas levadas, ou uma levada e uma queimada."""
    return event.mode != 'sealed' and event.config.get('double') is True or burning(event)


def table_of(event):
    return piles.table(event) if piles.on(event) else Table(event)


class Table:
    """A mesa de um draft carregada para uma transacao: lugares, pacotes da rodada e pilhas."""

    def __init__(self, event):
        self.event = event
        self.seats = {seat.position: seat for seat in event.places.select_related('player')}
        self.count = len(self.seats)
        self.packs = self._load()
        self.picks = []
        self._pools = None
        self.dirty_seats, self.dirty_packs = set(), set()
        self.clock = event.version

    def _load(self):
        return list(DraftPack.objects.filter(event=self.event, pack_number=self.event.pack_number))

    def front(self, position):
        """O pacote na mao deste lugar: o que chegou primeiro na fila dele."""
        queue = [pack for pack in self.packs if pack.holder == position and pack.cards]
        return min(queue, key=lambda pack: (pack.arrived, pack.id)) if queue else None

    @staticmethod
    def instant(seat):
        return seat.player.is_bot or seat.left

    @property
    def pools(self):
        """{lugar: [(rodada, escolha, carta, cartas vistas)]}"""
        if self._pools is None:
            self._pools = defaultdict(list)
            by_seat = {seat.pk: position for position, seat in self.seats.items()}
            for row in DraftPick.objects.filter(seat__event=self.event).order_by('pack_number', 'pick_number').values_list(
                    'seat_id', 'pack_number', 'pick_number', 'card_id', 'seen'):
                self._pools[by_seat[row[0]]].append(row[1:])
            for row in self.picks:
                self._pools[row.seat.position].append((row.pack_number, row.pick_number, row.card_id, row.seen))
        return self._pools

    def take(self, seat, pack, index, auto):
        tok, card_id = pack.cards[index]
        seen = [pk for _, pk in pack.cards]
        number = pack.size - len(pack.cards) + 1
        pick = DraftPick(seat=seat, card_id=card_id, pack_number=pack.pack_number, pick_number=number, auto=auto, token=tok, seen=seen)
        if not (burning(self.event) and number % 2 == 0):          # a queimada nao e de ninguem
            if self._pools is not None:
                self._pools[seat.position].append((pack.pack_number, number, card_id, seen))
            self.picks.append(pick)
        self.clock += 1
        # Escolha dupla: depois da primeira carta o pacote continua na mao
        if not doubled(self.event) or number % 2 == 0:
            pack.arrived = self.clock
            pack.holder = (pack.holder + (1 if self.event.pack_number % 2 else -1)) % self.count
        # token novo a cada mao: o antigo nao serve para mais nada e ninguem segue uma carta pela mesa
        pack.cards = [[token(), pk] for position, (_, pk) in enumerate(pack.cards) if position != index]
        self.dirty_packs.add(pack)
        seat.pick_deadline, seat.selected = None, ''
        self.dirty_seats.add(seat)
        return pick

    def suggest(self, seat, pack):
        """Posicao da carta que o servidor escolheria para este lugar, so com o que este lugar ja viu."""
        if len(pack.cards) == 1:
            return 0
        if surprises.blind(self.event, pack.pack_number):
            return self.grope(seat, pack)
        if burning(self.event) and (pack.size - len(pack.cards)) % 2:
            sheets = ratings.sheets({pk for _, pk in pack.cards})
            return bots.burn([sheets[pk] for _, pk in pack.cards], seat.player.bot_level if seat.player.is_bot else '')
        pool, cards, total, seen = self.view(seat, pack)
        bot = seat.player.is_bot
        return bots.choose(pool, cards, total=total, seen=seen, level=seat.player.bot_level if bot else '', for_bot=bot, commander=commander.on(self.event))

    def grope(self, seat, pack):
        """As cegas ninguem sabe que carta e, nem o bot: vai pela cor que ele mais tem, e o resto e sorte."""
        sheets = ratings.sheets({pk for _, pk in pack.cards} | {row[2] for row in self.pools[seat.position]})
        have = dict.fromkeys(ratings.COLORS, 0)
        for row in self.pools[seat.position]:
            for color in sheets[row[2]].colors:
                have[color] += 1
        mine = set(sorted(have, key=lambda color: -have[color])[:2]) if any(have.values()) else set(ratings.COLORS)
        fits = [index for index, (_, pk) in enumerate(pack.cards) if sheets[pk].colors and set(sheets[pk].colors) <= mine]
        return random.choice(fits or range(len(pack.cards)))

    def view(self, seat, pack):
        """(pilha, pacote, total de escolhas, pacotes que passaram por ele): tudo o que este lugar pode saber."""
        history = self.pools[seat.position]
        late = [row for row in history if row[1] >= 4 and row[0] % 2]       # sinais: so de quem passa nesta direcao
        sheets = ratings.sheets({pk for _, pk in pack.cards} | {row[2] for row in history} | {pk for row in late for pk in row[3]})
        return ([sheets[row[2]] for row in history], [sheets[pk] for _, pk in pack.cards], self.event.packs * max(pack.size, 1) // (2 if burning(self.event) else 1),
                [(row[1], [sheets[pk] for pk in row[3]]) for row in late])

    def expire(self, now):
        """Escolhe por quem deixou o prazo passar."""
        acted = False
        for seat in self.seats.values():
            if self.instant(seat) or not seat.pick_deadline or seat.pick_deadline + timedelta(seconds=GRACE) > now:
                continue
            pack = self.front(seat.position)
            if pack is None:
                continue
            marked = next((index for index, (tok, _) in enumerate(pack.cards) if tok == seat.selected), None)
            pick = self.take(seat, pack, marked if marked is not None else self.suggest(seat, pack), auto=True)
            seat.missed = min(99, seat.missed + 1)
            if seat.missed >= MISSES_TO_AUTO:
                seat.auto = True
            seat.notice = {'kind': 'auto_pick', 'token': pick.token, 'pack': pick.pack_number, 'pick': pick.pick_number,
                           'marked': marked is not None}
            acted = True
        return acted

    def settle(self, now):
        """Depois de uma jogada: bots e ausentes escolhem, rodadas viram, prazos comecam."""
        event = self.event
        while True:
            moved = False
            for position in sorted(self.seats):
                seat = self.seats[position]
                pack = self.front(position)
                if pack is not None and (self.instant(seat) or len(pack.cards) == 1):
                    self.take(seat, pack, self.suggest(seat, pack), auto=seat.left and len(pack.cards) > 1)
                    moved = True
            if moved:
                continue
            if any(pack.cards for pack in self.packs):
                break
            self.save()
            if event.pack_number >= event.packs:
                _begin_building(event, now)
                return
            event.pack_number += 1
            event.save(update_fields=['pack_number'])
            self.packs = self._load()
        for seat in self.seats.values():
            pack = self.front(seat.position)
            if pack is None or self.instant(seat):
                if seat.pick_deadline:
                    seat.pick_deadline = None
                    self.dirty_seats.add(seat)
            elif seat.pick_deadline is None:
                limit = pick_limit(event, len(pack.cards), pack.size)
                if seat.auto:
                    limit = min(limit or AUTO_SECONDS, AUTO_SECONDS)
                if limit:
                    seat.pick_deadline = now + timedelta(seconds=limit)
                    self.dirty_seats.add(seat)

    def save(self):
        if self.dirty_packs:
            DraftPack.objects.bulk_update(self.dirty_packs, ['holder', 'arrived', 'cards'])
        if self.picks:
            DraftPick.objects.bulk_create(self.picks)
        if self.dirty_seats:
            DraftSeat.objects.bulk_update(self.dirty_seats, ['pick_deadline', 'selected', 'missed', 'auto', 'left', 'notice'])
        self.dirty_packs, self.dirty_seats, self.picks = set(), set(), []
        self.event.version = max(self.event.version, self.clock)


def _drafting(seat, pile=False):
    """(evento, mesa, lugar) relidos dentro da transacao."""
    event = _locked(seat.event_id)
    if event.status != event.DRAFTING:
        raise DraftError('Não é hora de escolher cartas.', 'phase')
    if piles.on(event) != pile:
        raise DraftError('Este draft não se joga assim. Recarregue a página.', 'phase')
    table = table_of(event)
    mine = next((place for place in table.seats.values() if place.pk == seat.pk), None)
    if mine is None:
        raise DraftError('Você não está neste draft.', 'forbidden')
    return event, table, mine


def pick(seat, card_token, pack=None, pick=None, now=None):
    """O lugar escolhe a carta `card_token` do pacote que esta na mao dele.

    Repetir o mesmo pedido (duplo clique, reenvio depois de queda, duas abas) devolve a escolha ja feita.
    """
    card_token = str(card_token or '')
    with transaction.atomic():
        done = DraftPick.objects.filter(seat=seat, token=card_token).first() if card_token else None
        if done:
            return done
        event, table, mine = _drafting(seat)
        front = table.front(mine.position)
        index = next((spot for spot, (tok, _) in enumerate(front.cards) if tok == card_token), None) if front else None
        number = front.size - len(front.cards) + 1 if front else None
        if index is None and burning(event) and pick is not None and pick % 2 == 0 and (pack or 0) <= event.pack_number and pick != number:
            return None                      # reenvio de uma carta que ja foi queimada
        if index is None or (pack is not None and pack != front.pack_number) or (pick is not None and pick != number):
            last = DraftPick.objects.filter(seat=seat).order_by('-pack_number', '-pick_number').first()
            if last and last.auto:
                raise DraftError('O tempo acabou antes do clique e o servidor escolheu por você.', 'stale')
            raise DraftError('Esse pacote já passou para o próximo lugar.', 'stale')
        _still(event)
        now = now or timezone.now()
        done = table.take(mine, front, index, auto=False)
        mine.missed, mine.auto, mine.left, mine.notice = 0, False, False, {}
        table.settle(now)
        table.save()
        _touch(event)
        return done


def take_pile(seat, index, number=None, now=None):
    """Mesa aberta: joga a opcao `index` (pilha, linha, carta, levar ou deixar). `number` e a vez que a tela mostrava: pedido repetido ou atrasado nao leva outra."""
    with transaction.atomic():
        event, table, mine = _drafting(seat, pile=True)
        if number is not None and number != table.data['number']:
            if table.data.get('done') == {'seat': mine.position, 'number': number}:
                return                    # reenvio do mesmo clique
            if DraftPick.objects.filter(seat=mine, pack_number=number, auto=False).exists():
                return
            raise DraftError('Essa vez já passou.', 'stale')
        if table.current() is not mine:
            raise DraftError('Agora é a vez do outro jogador.', 'stale')
        if index not in table.options():
            raise DraftError('Essa pilha está vazia.' if event.mode == 'piles' else 'Essa escolha não vale agora.')
        _still(event)
        table.take(mine, index, auto=False)
        mine.missed, mine.auto, mine.left, mine.notice = 0, False, False, {}
        table.settle(now or timezone.now())
        table.save()
        _touch(event)


def wake(seat):
    """Mesa aberta: quem estava no automatico tocou na tela e volta a escolher."""
    with transaction.atomic():
        event, _, mine = _drafting(seat, pile=True)
        if mine.auto:
            _back(event, mine)


def select(seat, card_token):
    """Marca a carta que vai se o tempo acabar. Token que nao esta na mao e ignorado (o pacote ja passou)."""
    with transaction.atomic():
        event, table, mine = _drafting(seat)
        _still(event)
        front = table.front(mine.position)
        card_token = str(card_token or '')
        if card_token and not (front and any(tok == card_token for tok, _ in front.cards)):
            return False
        woke = mine.auto
        if woke:
            mine.pick_deadline = None
        mine.selected, mine.missed, mine.auto = card_token, 0, False
        table.dirty_seats.add(mine)
        table.settle(timezone.now())
        table.save()
        if woke:
            _touch(event)
        else:                     # marcar carta so interessa as telas de quem marcou
            transaction.on_commit(lambda: live.notify(event.pk, mine.player_id))
        return True


# ---------------------------------------------------------------- relogio
def resume(event, now=None):
    """O relogio volta a andar: devolve aos prazos o tempo em que ele ficou parado (reinicio, mesa vazia)."""
    now = now or timezone.now()
    with transaction.atomic():
        event = _locked(event)
        if event.status not in (event.DRAFTING, event.BUILDING):
            return False
        gap = (now - event.clock_at) if event.clock_at else timedelta(0)
        event.clock_at = now
        if event.paused_at:        # em pausa quem devolve o tempo e o fim da pausa
            event.save(update_fields=['clock_at'])
            return False
        if gap <= timedelta(seconds=CLOCK_EVERY + 2):
            event.save(update_fields=['clock_at'])
            return False
        _shift(event, gap)
        _touch(event, 'clock_at', 'build_deadline')
        return True


def tick(event, now=None, online=None, away=None):
    """Uma batida do relogio (a cada segundo, enquanto houver alguem conectado). True se algo mudou.

    online: ids de quem esta conectado; away(player_id): segundos fora do ar.
    """
    now = now or timezone.now()
    pk = getattr(event, 'pk', event)
    online = {str(item) for item in online} if online is not None else live.online(pk)
    away = away or (lambda player_id: live.away_seconds(pk, player_id))
    event = DraftEvent.objects.filter(pk=pk).first()
    if event is None or event.status not in (event.WAITING, event.DRAFTING, event.BUILDING):
        return False
    # Olhada barata, sem pegar a vez de gravar, para nao pesar na mesa de quem esta jogando
    limit = now - timedelta(seconds=GRACE)
    seats = list(event.places.select_related('player'))
    people = [seat for seat in seats if not seat.player.is_bot and not seat.left]
    if not any(str(seat.player_id) in online for seat in people):
        return False
    # O relogio parou (reinicio, ou so havia gente assistindo): o tempo parado nao conta contra ninguem
    if event.status != event.WAITING and event.clock_at and (now - event.clock_at).total_seconds() > CLOCK_EVERY + 2:
        return resume(pk, now)
    still = event.paused_at is not None
    expired = not still and event.status == event.DRAFTING and any(seat.pick_deadline and seat.pick_deadline <= limit for seat in people)
    build_over = not still and event.status == event.BUILDING and event.build_deadline and event.build_deadline <= limit
    all_ready = event.status == event.BUILDING and all(seat.deck_ready for seat in seats) and not surprises.swap_open(event)
    stage_over = not still and event.status == event.BUILDING and any(_stage_over(event, stage, now) for stage in ('gift', 'swap'))
    gone_host = str(event.host_id) not in online and away(event.host_id) >= HOST_GRACE

    def vanished(seat):
        return not seat.auto and str(seat.player_id) not in online and away(seat.player_id) >= AWAY_TO_AUTO
    drop = not still and event.status == event.DRAFTING and not event.pick_seconds and any(vanished(seat) for seat in people)
    slack = not still and event.status == event.BUILDING and not event.build_deadline and any(
        not seat.deck_ready and vanished(seat) for seat in people)
    if not (expired or build_over or all_ready or gone_host or drop or slack or stage_over):
        if event.status != event.WAITING and (not event.clock_at or (now - event.clock_at).total_seconds() >= CLOCK_EVERY):
            DraftEvent.objects.filter(pk=pk).update(clock_at=now)
        return False
    with transaction.atomic():
        event = _locked(pk)
        changed = False
        if gone_host:
            heir = next((seat for seat in people if str(seat.player_id) in online), None)
            if heir and str(event.host_id) not in online:
                event.host = heir.player
                event.save(update_fields=['host'])
                changed = True
        if event.paused_at:
            pass
        elif event.status == event.DRAFTING:
            table = table_of(event)
            for seat in table.seats.values():
                if drop and not table.instant(seat) and vanished(seat):
                    seat.auto, seat.pick_deadline = True, None
                    table.dirty_seats.add(seat)
                    changed = True
            changed = table.expire(now) or changed
            if changed:
                table.settle(now)
                table.save()
        elif event.status == event.BUILDING:
            if surprises.gift_open(event) and _stage_over(event, 'gift', now):
                for seat in event.places.select_related('player'):
                    _auto_gift(event, seat)
                changed = _exchange(event, now) or changed
            over = event.build_deadline and event.build_deadline <= limit
            for seat in event.places.select_related('player').filter(deck_ready=False):
                if over or (not event.build_deadline and vanished(seat)):
                    _act_for(event, seat)
                    changed = True
            changed = _maybe_play(event) or changed
        event.clock_at = now
        if changed:
            _touch(event, 'clock_at')
        else:
            event.save(update_fields=['clock_at'])
        return changed


def reconnected(event, player):
    """Chamado quando a tela abre: quem estava no automatico por ausencia volta a escolher."""
    seat = seat_of(event, player)
    if seat is None or not seat.auto:        # o caso comum nao pega a vez de gravar
        return False
    with transaction.atomic():
        event = _locked(event)
        seat = seat_of(event, player)
        if seat and seat.auto and not seat.left and event.status == event.DRAFTING:
            _back(event, seat)
            return True
    return False


# ---------------------------------------------------------------- montagem
def _pool(seat):
    """[(token, Sheet)] na ordem das escolhas."""
    rows = list(DraftPick.objects.filter(seat=seat).order_by('pack_number', 'pick_number').values_list('token', 'card_id'))
    sheets = ratings.sheets({pk for _, pk in rows})
    return [(tok, sheets[pk]) for tok, pk in rows]


def _begin_building(event, now):
    event.status = event.BUILDING
    event.build_started_at = now
    if commander.on(event):
        _lend_leaders(event)
    if surprises.drawn(event, surprises.GIFT) and 'gift' not in event.fate:
        # Presente de grego: primeiro as trocas, depois o relogio da montagem. Mesa sem limite de tempo espera todos
        event.fate['gift'] = {'given': {}, 'until': _millis(now + timedelta(seconds=surprises.GIFT_SECONDS)) if event.build_seconds else 0}
        event.save(update_fields=['status', 'build_started_at', 'fate'])
        for seat in event.places.select_related('player'):
            if seat.player.is_bot or seat.left:
                _auto_gift(event, seat)
        _exchange(event, now)
        return
    _open_workshop(event, now)


def _lend_leaders(event):
    """Ninguem fica sem comandante: quem nao pegou nenhuma lenda que sirva ganha uma sorteada."""
    for seat in event.places.all():
        if not commander.leaders(_pool(seat)):
            card_id = commander.one_legend(event, random.SystemRandom())
            if card_id:
                DraftPick.objects.create(seat=seat, card_id=card_id, pack_number=commander.GIFT_PACK, pick_number=1, token=token())


def _open_workshop(event, now):
    """O relogio da montagem comeca; bots e quem saiu ja fecham o deck."""
    event.build_deadline = now + timedelta(seconds=event.build_seconds) if event.build_seconds else None
    event.save(update_fields=['status', 'build_started_at', 'build_deadline', 'fate'])
    for seat in event.places.select_related('player'):
        if seat.player.is_bot or seat.left:
            _finish_seat(event, seat)
    _maybe_play(event)


def _stage_over(event, stage, now):
    found = event.fate.get(stage)
    return bool(found and not found.get('done') and found.get('until') and found['until'] <= _millis(now))


def _act_for(event, seat):
    """O servidor resolve o que falta a este lugar na montagem: o presente, o deck ou o "ja vi" da troca."""
    if surprises.gift_open(event):
        _auto_gift(event, seat)
        _exchange(event, timezone.now())
    elif surprises.swap_open(event):
        _seen_swap(event, seat.position)
    else:
        _finish_seat(event, seat)


# ---------- Presente de grego ----------
def _givable(seat):
    """[(token, Sheet)]: terreno nao vale de presente."""
    return [item for item in _pool(seat) if not item[1].land]


def _auto_gift(event, seat):
    """Quem nao escolheu (ou e bot) da a pior carta que tem."""
    given = event.fate['gift']['given']
    if str(seat.position) in given:
        return
    options = _givable(seat)
    if options:
        given[str(seat.position)] = min(options, key=lambda item: item[1].score)[0]
        event.save(update_fields=['fate'])


def give(seat, card_token):
    """A pessoa escolhe a carta que o vizinho vai ter de usar. Nao volta atras."""
    with transaction.atomic():
        event, mine = _building(seat)
        _still(event)
        given = (event.fate.get('gift') or {}).get('given', {})
        if not surprises.gift_open(event):
            raise DraftError('Os presentes já foram trocados.', 'phase')
        if str(mine.position) in given:
            return mine
        if card_token not in [token_ for token_, _ in _givable(mine)]:
            raise DraftError('Escolha uma carta da sua pilha que não seja terreno.')
        given[str(mine.position)] = card_token
        event.save(update_fields=['fate'])
        _exchange(event, timezone.now())
        _touch(event)
        return mine


def _exchange(event, now):
    """Com todos os presentes escolhidos, as cartas mudam de dono ao mesmo tempo e a montagem comeca."""
    gift = event.fate['gift']
    seats = {seat.position: seat for seat in event.places.select_related('player')}
    if gift.get('done') or any(str(position) not in gift['given'] for position in seats):
        return False
    order = sorted(seats)
    rows = {position: DraftPick.objects.select_related('card').get(seat=seats[position], token=gift['given'][str(position)]) for position in order}
    gift['list'] = []
    for index, position in enumerate(order):
        target, row = order[(index + 1) % len(order)], rows[position]
        gift['list'].append({'from': position, 'to': target, 'token': row.token, 'name': row.card.name, 'pack': row.pack_number, 'pick': row.pick_number})
        row.seat, row.pack_number, row.pick_number = seats[target], surprises.GIFT_PACK, 1
        row.save(update_fields=['seat', 'pack_number', 'pick_number'])
    gift['done'] = True
    for seat in seats.values():           # a que saiu sai do que ja estava separado, a que chegou entra
        own = set(DraftPick.objects.filter(seat=seat).values_list('token', flat=True))
        build = seat.build or {}
        seat.build = {'basics': {}, **build, 'main': _with_gift(event, seat, [item for item in build.get('main', []) if item in own])}
        seat.save(update_fields=['build'])
    _open_workshop(event, now)
    return True


def _with_gift(event, seat, main):
    token_ = surprises.gift_for(event, seat.position)
    return main if not token_ or token_ in main else [*main, token_]


def _fit_gift(event, seat, built, pool):
    """Deck montado pelo servidor: o presente entra no lugar da carta mais fraca, e o deck continua do mesmo tamanho."""
    token_ = surprises.gift_for(event, seat.position)
    if not token_ or token_ in built['main']:
        return built
    sheets = dict(pool)
    spells = [item for item in built['main'] if not sheets[item].land]
    out = min(spells, key=lambda item: sheets[item].score) if spells else None
    return {**built, 'main': [item for item in built['main'] if item != out] + [token_]}


# ---------- Troca surpresa ----------
def _seen_swap(event, position):
    ok = event.fate['swap']['ok']
    if position not in ok:
        ok.append(position)
        event.save(update_fields=['fate'])


def swap_seen(seat):
    """Um dos sorteados ja olhou o deck novo e quer jogar."""
    with transaction.atomic():
        event = _locked(seat.event_id)
        if event.status != event.BUILDING or not surprises.swap_open(event):
            return
        _seen_swap(event, seat.position)
        _touch(event)
        _maybe_play(event)


def _swapping(event):
    """True enquanto a mesa olha quem trocou de deck. Sorteia na primeira vez."""
    if not surprises.drawn(event, surprises.SWAP):
        return False
    swap = event.fate.get('swap')
    if swap is None:
        seats = list(event.places.select_related('player'))
        pair = surprises.pick_pair(seats)
        if pair is None:
            event.fate['drawn'].remove(surprises.SWAP)
            event.save(update_fields=['fate'])
            return False
        alone = [seat.position for seat in seats if seat.position in pair and (seat.player.is_bot or seat.left)]
        event.fate['swap'] = {'a': pair[0], 'b': pair[1], 'ok': alone,
                              'until': _millis(timezone.now() + timedelta(seconds=surprises.SWAP_SECONDS))}
        event.build_deadline = None
        event.save(update_fields=['fate', 'build_deadline'])
        _touch(event)
        return True
    if not swap.get('done'):
        if {swap['a'], swap['b']} <= set(swap['ok']) or _stage_over(event, 'swap', timezone.now()):
            swap['done'] = True
            event.save(update_fields=['fate'])
        else:
            return True
    return False


def check_leader(seat, card_token):
    """Token do comandante escolhido, conferido ('' se nenhum)."""
    card_token = str(card_token or '')
    if card_token and card_token not in [tok for tok, _ in commander.leaders(_pool(seat))]:
        raise DraftError('O comandante precisa ser uma criatura lendária da sua pilha.')
    return card_token


def check_build(seat, main, basics):
    """(tokens, basicos) conferidos: so cartas da propria pilha, sem repetir copia. DraftError se nao valer."""
    if not isinstance(main, (list, tuple)) or not isinstance(basics, dict):
        raise DraftError('Deck em formato inválido.')
    main = [str(item) for item in main]
    if len(main) != len(set(main)):
        raise DraftError('A mesma carta apareceu duas vezes no deck.')
    own = set(DraftPick.objects.filter(seat=seat).values_list('token', flat=True))
    if not set(main) <= own:
        raise DraftError('O deck tem carta que não está na sua pilha.', 'forbidden')
    for color, amount in basics.items():
        if color not in BASIC_COLORS:
            raise DraftError('Terreno básico desconhecido.')
        if isinstance(amount, bool) or not isinstance(amount, int) or not 0 <= amount <= 60:
            raise DraftError('Quantidade de terrenos inválida.')
    return main, {color: basics.get(color, 0) for color in BASIC_COLORS}


BASIC_COLORS = tuple(ratings.COLORS)


def _building(seat):
    event = _locked(seat.event_id)
    if event.status != event.BUILDING:
        raise DraftError('Não é hora de montar o deck.', 'phase')
    mine = DraftSeat.objects.select_related('player').filter(pk=seat.pk, event=event).first()
    if mine is None:
        raise DraftError('Você não está neste draft.', 'forbidden')
    return event, mine


def _editing(seat):
    """Para mexer no deck: depois da troca surpresa ele ja esta fechado."""
    event, mine = _building(seat)
    if surprises.swap_open(event):
        raise DraftError('A troca de decks já foi sorteada: os decks estão fechados.', 'phase')
    return event, mine


def save_build(seat, main, basics, rev=None, leader=None):
    """Guarda o deck em montagem (pode estar incompleto). Mexer no deck tira o "pronto"."""
    with transaction.atomic():
        event, mine = _editing(seat)
        main, basics = check_build(mine, main, basics)
        main = _with_gift(event, mine, main)
        extra = {}
        if commander.on(event):
            extra = {'commander': check_leader(mine, mine.build.get('commander') if leader is None else leader)}
            main = [item for item in main if item != extra['commander']]
        same = mine.build.get('main') == main and mine.build.get('basics') == basics and mine.build.get('commander', '') == extra.get('commander', '')
        rev = rev if isinstance(rev, int) and not isinstance(rev, bool) else None
        if halves.on(event) and mine.build.get('halves'):
            extra['halves'] = mine.build['halves']
        mine.build = {'main': main, 'basics': basics, 'auto': bool(same and mine.build.get('auto')), 'rev': rev, **extra}
        if not same:
            mine.deck_ready = False
        mine.save(update_fields=['build', 'deck_ready'])
        _touch(event)
        return mine


def choose_halves(seat, chosen):
    """Selado de duas metades: junta as duas escolhidas num deck pronto. Pode trocar ate ficar pronto."""
    with transaction.atomic():
        event, mine = _editing(seat)
        if not halves.on(event):
            raise DraftError('Este selado não é de metades.', 'phase')
        if not isinstance(chosen, (list, tuple)) or len(chosen) != 2 or any(type(item) is not int or not 1 <= item <= halves.OFFER for item in chosen) \
                or chosen[0] == chosen[1]:
            raise DraftError('Escolha duas metades.')
        mine.build = {**_built(_halved(event, mine, sorted(chosen))), 'halves': sorted(chosen)}
        mine.deck_ready = False
        mine.save(update_fields=['build', 'deck_ready'])
        _touch(event)
        return mine


def _halved(event, seat, chosen=None):
    rows = list(DraftPick.objects.filter(seat=seat, pack_number__lte=halves.OFFER).values_list('token', 'pack_number', 'card_id'))
    chosen = chosen or halves.best(rows, ratings.sheets({pk for _, _, pk in rows}))
    return _fit_gift(event, seat, halves.join(event, seat.position, [row[:2] for row in rows], chosen), _pool(seat))


def hint(seat):
    """As tres cartas que o servidor pegaria, com o motivo. So sai para quem pediu, e so do pacote dele."""
    event, table, mine = _drafting(seat)
    front = table.front(mine.position)
    if front is None:
        raise DraftError('Espere o próximo pacote.', 'phase')
    if surprises.blind(event, front.pack_number):
        raise DraftError('Às cegas não tem dica.', 'phase')
    if burning(event) and (front.size - len(front.cards)) % 2:
        index = table.suggest(mine, front)
        return {'pack': front.pack_number, 'pick': front.size - len(front.cards) + 1,
                'cards': [{'token': front.cards[index][0], 'why': 'é a mais forte que sobrou para o vizinho'}]}
    pool, pack, total, seen = table.view(mine, front)
    return {'pack': front.pack_number, 'pick': front.size - len(front.cards) + 1,
            'cards': [{'token': front.cards[index][0], 'why': why} for index, why in bots.explain(pool, pack, total=total, seen=seen, commander=commander.on(event))]}


def advice(seat):
    """Os melhores pares de cores com esta pilha, para comparar na montagem."""
    event, mine = _building(seat)
    if commander.on(event):
        return {'pairs': []}
    return {'pairs': bots.best_colors(_pool(mine))}


def auto_build(seat, colors=None, leader=''):
    """"Montar para mim": guarda um deck jogavel de 40 (nas cores pedidas, se houver). Nao marca pronto."""
    colors = ratings.ordered(colors) if isinstance(colors, str) else ''
    with transaction.atomic():
        event, mine = _editing(seat)
        pool = _pool(mine)
        if commander.on(event):
            built = commander.build(pool, leader=check_leader(mine, leader))
        elif halves.on(event) and not colors:
            built = _halved(event, mine)
        else:
            built = _fit_gift(event, mine, bots.auto_build(pool, for_bot=mine.player.is_bot, colors=colors[:3]), pool)
        mine.build = _built(built)
        mine.deck_ready = False
        mine.save(update_fields=['build', 'deck_ready'])
        _touch(event)
        return mine


def complete_build(seat):
    """"Completar para mim": o que a pessoa separou fica, e o servidor fecha as 40 cartas. Nao marca pronto."""
    with transaction.atomic():
        event, mine = _editing(seat)
        built = commander.finish(mine.build, _pool(mine)) if commander.on(event) else \
            bots.complete_build(_with_gift(event, mine, mine.build.get('main', [])), _pool(mine))
        mine.build = _built(built)
        mine.deck_ready = False
        mine.save(update_fields=['build', 'deck_ready'])
        _touch(event)
        return mine


def _built(built):
    return {'main': built['main'], 'basics': built['basics'], 'auto': True, 'rev': None, **({'commander': built['commander']} if 'commander' in built else {})}


def problems(seat):
    if commander.on(seat.event):
        return commander.problems(seat.build, _pool(seat))
    total = len(seat.build.get('main', [])) + sum(seat.build.get('basics', {}).values())
    if total >= MIN_DECK:
        return []
    missing = MIN_DECK - total
    return [f'{"Falta 1 carta" if missing == 1 else f"Faltam {missing} cartas"}: o deck precisa de pelo menos {MIN_DECK}.']


def _write_deck(event, seat):
    """Grava o deck do lugar pela frente de `decks`: principal = escolhidas + basicos, sideboard = o resto."""
    chosen, leader = set(seat.build.get('main', [])), None
    main, side = defaultdict(int), defaultdict(int)
    cards = {}
    for row in DraftPick.objects.filter(seat=seat).select_related('card').order_by('pack_number', 'pick_number'):
        if commander.on(event) and row.token == seat.build.get('commander'):
            leader = row.card
            continue
        cards[row.card_id] = row.card
        (main if row.token in chosen else side)[row.card_id] += 1
    set_code = (event.config.get('sets') or [''])[0] if event.kind == event.SET else ''
    for color, amount in seat.build.get('basics', {}).items():
        if amount:
            card = bridge.basic_card(color, set_code)
            if card is None:
                raise DraftError('O catálogo está sem terrenos básicos.')
            cards[card.pk] = card
            main[card.pk] += amount
    deck = bridge.save_deck(event, seat, [(cards[pk], count) for pk, count in main.items()],
                            [(cards[pk], count) for pk, count in side.items()], **({'leader': leader} if leader else {}))
    if deck is not None:
        seat.deck = deck


def _finish_seat(event, seat):
    """Tempo esgotado, bot ou quem saiu: fecha o deck (aproveitando o que a pessoa ja separou)."""
    if seat.deck_ready:
        return
    main = seat.build.get('main', [])
    if not main or problems(seat):
        pool = _pool(seat)
        built = commander.finish(seat.build, pool, seat.player.is_bot) if commander.on(event) else \
            _halved(event, seat) if halves.on(event) and not main else \
            _fit_gift(event, seat, bots.finish_build(main, pool, for_bot=seat.player.is_bot), pool)
        seat.build = _built(built)
        if not seat.player.is_bot:
            seat.notice = {'kind': 'auto_build'}
    _write_deck(event, seat)
    seat.deck_ready = True
    seat.save(update_fields=['build', 'deck', 'deck_ready', 'notice'])


def set_ready(seat, ready=True):
    """Marca (ou desmarca) o deck como pronto. Com todos prontos, o torneio comeca na mesma transacao."""
    with transaction.atomic():
        event = _locked(seat.event_id)
        if ready and event.status == event.PLAYING:       # reenvio do ultimo "pronto"
            return DraftSeat.objects.get(pk=seat.pk)
        event, mine = _editing(seat)
        if bool(ready) == mine.deck_ready:
            return mine
        if ready and surprises.gift_open(event):
            raise DraftError('Primeiro o presente: escolha a carta do seu vizinho.', 'phase')
        if ready:
            mine.build = {**mine.build, 'main': _with_gift(event, mine, mine.build.get('main', []))}
            wrong = problems(mine)
            if wrong:
                raise DraftError(' '.join(wrong), 'deck')
            _write_deck(event, mine)
        mine.deck_ready = bool(ready)
        mine.save(update_fields=['build', 'deck', 'deck_ready'])
        _touch(event)
        _maybe_play(event)
        return mine


TOURNAMENT_NOTE = 'A partida não abriu. O servidor vai tentar de novo em instantes.'


def _maybe_play(event):
    """Todos prontos: cria o torneio. Se o torneio falhar, o draft fica como esta e o relogio tenta de novo."""
    if event.status != event.BUILDING or event.places.filter(deck_ready=False).exists():
        return False
    if _swapping(event):
        return False
    deadline, note = event.build_deadline, event.note
    try:
        with transaction.atomic():
            event.status, event.note, event.build_deadline = event.PLAYING, '', None
            event.save(update_fields=['status', 'note', 'build_deadline'])
            _replace_left(event)
            if commander.on(event):
                pod.start(event)
            else:
                bridge.start_tournament(event)
    except Exception:   # noqa: BLE001
        log.exception('torneio do draft %s', event.pk)
        event.status, event.note, event.build_deadline = event.BUILDING, TOURNAMENT_NOTE, deadline
        if note != TOURNAMENT_NOTE:
            _touch(event, 'note')
        return False
    _touch(event)
    return True


def _replace_left(event):
    """Quem saiu e nao voltou nao deixa ninguem esperando no torneio: um bot joga com o deck que ele deixou."""
    seats = list(event.places.select_related('player'))
    used = {seat.player_id for seat in seats}
    for seat in seats:
        if not seat.left or seat.player.is_bot:
            continue
        bot = next(profile for profile in (_bot(event.bot_level, index) for index in range(len(BOT_NAMES))) if profile.pk not in used)
        used.add(bot.pk)
        seat.notice = {'kind': 'replaced', 'name': seat.player.nickname}
        seat.player, seat.deck, seat.left = bot, None, False
        _write_deck(event, seat)
        seat.save(update_fields=['player', 'deck', 'left', 'notice'])


def league_pack(event, position, rng=None):
    """Selado em liga: quem perdeu uma partida abre mais um pacote. Devolve as cartas; elas ficam na pilha do lugar."""
    seat = DraftSeat.objects.filter(event=event, position=position).first()        # o mesmo bot pode ocupar dois lugares
    if seat is None:
        return []
    rng = rng or random.SystemRandom()
    cards = boosters.open_booster(event, rng, rng.randint(1, event.packs))
    last = DraftPick.objects.filter(seat=seat, pack_number__gt=LEAGUE_PACK).order_by('-pack_number').values_list('pack_number', flat=True).first()
    DraftPick.objects.bulk_create([DraftPick(seat=seat, card_id=card.pk, pack_number=(last or LEAGUE_PACK) + 1, pick_number=spot, token=token())
                                   for spot, card in enumerate(cards, 1)])
    return cards


def league_build(event, position):
    """O melhor deck com a pilha de agora, para o bot que abriu pacote: ({id: copias}, basicos)."""
    seat = DraftSeat.objects.filter(event=event, position=position).first()
    pool = _pool(seat)
    built = bots.auto_build(pool, for_bot=True)
    ids = dict(DraftPick.objects.filter(seat=seat).values_list('token', 'card_id'))
    main = defaultdict(int)
    for item in built['main']:
        main[str(ids[item])] += 1
    return dict(main), built['basics']


def tournament_finished(event):
    """Chamado pelo torneio quando a ultima rodada acaba: abre as escolhas de todos na pagina guardada."""
    with transaction.atomic():
        event = _locked(event)
        if event.status == event.PLAYING:
            event.status = event.FINISHED
            event.finished_at = timezone.now()
            _touch(event, 'status', 'finished_at')


def sweep(now=None):
    """Drafts esquecidos saem da lista: mesa que nunca comecou e draft que ninguem abre ha duas semanas."""
    now = now or timezone.now()
    waiting = DraftEvent.objects.filter(status=DraftEvent.WAITING, created_at__lt=now - timedelta(hours=WAITING_HOURS))
    stuck = DraftEvent.objects.filter(status__in=(DraftEvent.DRAFTING, DraftEvent.BUILDING), clock_at__lt=now - timedelta(days=STUCK_DAYS))
    total = 0
    for found, note in ((waiting, 'Ninguém começou este draft a tempo.'), (stuck, 'Ninguém voltou para terminar este draft.')):
        if found.exists():
            total += found.update(status=DraftEvent.CANCELLED, note=note, finished_at=now)
    purge_tests(now)
    return total


# ---------------------------------------------------------------- apagar
def can_erase(event, player):
    """Apaga quem comanda um draft de teste, ou quem jogou sozinho contra bots. So depois de terminado."""
    if player is None or event.status not in (DraftEvent.FINISHED, DraftEvent.CANCELLED):
        return False
    people = {seat.player_id for seat in event.places.select_related('player') if not seat.player.is_bot}
    return people == {player.pk} or event.test and event.host_id == player.pk


def erase(event, player):
    with transaction.atomic():
        event = _locked(event)
        if not can_erase(event, player):
            raise DraftError('Este draft não pode ser apagado por você.', 'forbidden')
        _erase(event)


def _erase(event):
    """Some de vez: escolhas, torneio, partidas (e amistosos) e os decks que nasceram dele."""
    from decks.models import Deck
    from game.limited import DRAFT_KIND
    from game.models import Game
    decks = [pk for pk in event.places.values_list('deck_id', flat=True) if pk]
    tournament = bridge.tournament_of(event)
    if tournament is not None:
        tournament.delete()          # antes das partidas: torneio que perde a mesa abre outra
    if event.table_id:
        Game.objects.filter(pk=event.table_id).delete()
    Game.objects.filter(pk__in=list(Game.objects.filter(kind=DRAFT_KIND, players__deck__in=decks).values_list('pk', flat=True))).delete()
    event.delete()
    Deck.objects.filter(pk__in=decks, format=Deck.LIMITED).delete()


def purge_tests(now=None):
    """Drafts de teste que acabaram ha mais de TEST_HOURS. Um que nao der para apagar nao segura os outros."""
    old = DraftEvent.objects.filter(test=True, status__in=(DraftEvent.FINISHED, DraftEvent.CANCELLED),
                                    finished_at__lt=(now or timezone.now()) - timedelta(hours=TEST_HOURS))
    total = 0
    for event in list(old[:20]):
        try:
            with transaction.atomic():
                _erase(event)
            total += 1
        except Exception:   # noqa: BLE001
            log.exception('apagar o draft de teste %s', event.pk)
    return total


# ---------------------------------------------------------------- o que cada um ve
def card_dict(card, tok):
    kind = card.type_line or ''
    return {
        'token': tok, 'id': card.pk, 'name': card.name, 'mana_cost': card.mana_cost or '', 'cmc': card.cmc or 0, 'type_line': kind,
        'colors': ratings.ordered((card.colors or '').replace(',', '')) or ('' if 'Land' in kind else ratings.cost_colors(card.mana_cost)),
        'rarity': card.rarity, 'power': card.power or '', 'toughness': card.toughness or '',
        'image': card.image_normal or card.image_small or '', 'image_large': card.image_large or card.image_normal or '',
        'back_image': card.back_face_image_normal or '', 'back_name': card.back_face_name or '', 'set_code': card.set_code, 'keywords': card.keywords or '',
    }


def blind_dict(card, tok):
    """As cegas: so a cor e o custo saem do servidor. Nome, imagem e ate o id ficam."""
    full = card_dict(card, tok)
    return {**dict.fromkeys(('name', 'type_line', 'rarity', 'power', 'toughness', 'image', 'image_large', 'back_image', 'back_name', 'set_code', 'keywords'), ''),
            'id': 0, 'token': tok, 'mana_cost': full['mana_cost'], 'cmc': full['cmc'], 'colors': full['colors'], 'blind': True}


def _millis(moment):
    return int(moment.timestamp() * 1000) if moment else 0


def event_face(event):
    """O rosto do draft para listas: tipo, nome da colecao ou das tribos, arte e o torneio."""
    config = event.config
    if event.mode == 'sealed':
        way = 'Selado de Commander' if commander.on(event) else 'Duas metades' if halves.on(event) else 'Selado em liga' if config.get('league') else 'Selado espelho' if config.get('same') else 'Selado'
    else:
        way = piles.LABELS.get(event.mode) or ('Draft de Commander' if commander.on(event) else 'Carta queimada' if burning(event) else 'Escolha dupla' if doubled(event) else '')
    kind = event.get_kind_display()
    return {'kind_label': f'{way}, {kind.lower()}' if way else kind, 'extras': boosters.config_extras(event.kind, event.config), 'label': boosters.config_label(event.kind, event.config),
            'art': boosters.config_art(event.kind, event.config), 'tournament_url': bridge.tournament_url(event)}


def event_dict(event):
    return {
        'id': str(event.pk), 'name': event.name, 'kind': event.kind, **event_face(event), 'config': event.config,
        'status': event.status, 'status_label': event.get_status_display(), 'seats': event.seats, 'packs': event.packs,
        'pick_seconds': event.pick_seconds, 'build_seconds': event.build_seconds, 'best_of': event.best_of,
        'fill_bots': event.fill_bots, 'bot_level': event.bot_level, 'surprises': surprises.shown(event), 'note': event.note, 'host_id': str(event.host_id),
        'mode': event.mode, 'test': event.test, 'paused_by': event.paused_by if event.paused_at else '', 'paused_at': _millis(event.paused_at),
    }


def seat_dict(event, seat, online=(), picks=0, queue=0):
    player = seat.player
    return {
        'position': seat.position, 'player_id': str(player.pk), 'nickname': player.nickname, 'slug': player.slug,
        'photo_url': player.photo_url, 'avatar_color': player.avatar_color, 'initials': player.initials, 'is_bot': player.is_bot,
        'is_host': event.host_id == player.pk, 'online': player.is_bot or str(player.pk) in online, 'queue': queue, 'picks': picks,
        'deck_ready': seat.deck_ready, 'away': seat.auto or seat.left, 'left': seat.left, 'deadline': _millis(seat.pick_deadline),
        'instead_of': seat.notice.get('name', '') if player.is_bot and seat.notice else '',
    }


def _current(event):
    """O evento de agora; se a mesa de Commander ja acabou por fora, o draft termina antes de alguem ler."""
    event = DraftEvent.objects.get(pk=getattr(event, 'pk', event))
    if event.status == event.PLAYING and commander.on(event):
        pod.follow(event.pk)
        event.refresh_from_db()
    return event


def _shared_state(event, seats, mine):
    """A mesa aberta como ESTE lugar a ve. O monte e os pacotes por abrir nunca saem; no Winston, nem as pilhas viradas."""
    data, seen = event.piles, piles.table(event).view(mine.position if mine and not mine.left else None)
    last = data['last']
    pairs = [card for pile in seen.get('piles', []) for card in pile] + seen.get('cards', []) + [cell for cell in seen.get('cells', []) if cell]
    cards = Card.objects.in_bulk({pk for _, pk in pairs} | set((last or {}).get('ids', [])))

    def face(pair):
        return card_dict(cards[pair[1]], pair[0]) if pair else None
    turn = next((seat for seat in seats if seat.position == data['turn']), None)
    taken = {seat.position: [] for seat in seats}
    if event.mode in piles.OPEN_HANDS:
        where = {seat.pk: seat.position for seat in seats}
        for row in DraftPick.objects.filter(seat__event=event).select_related('card').order_by('pack_number', 'pick_number'):
            taken[where[row.seat_id]].append(card_dict(row.card, row.token))
    out = {**seen, 'kind': event.mode, 'turn': data['turn'], 'number': data['number'], 'deadline': _millis(turn.pick_deadline) if turn else 0,
           'seconds': event.pick_seconds, 'taken': taken,
           'last': {**{key: value for key, value in last.items() if key != 'ids'}, 'names': [cards[pk].name for pk in last.get('ids', []) if pk in cards]} if last else None}
    for key in ('cards', 'cells'):
        if key in seen:
            out[key] = [face(pair) for pair in seen[key]]
    if 'piles' in seen:
        out['piles'] = [[face(pair) for pair in pile] for pile in seen['piles']]
    return out


def state_for(event, player):
    """Tudo o que ESTE jogador pode ver. De outro lugar so vai o que se veria na mesa: quantas cartas ja pegou,
    quantos pacotes esperam por ele e se o deck esta pronto."""
    event = _current(event)
    seats = list(event.places.select_related('player'))
    mine = next((seat for seat in seats if player is not None and seat.player_id == player.pk), None)
    online = live.online(event.pk)
    picks = dict(DraftPick.objects.filter(seat__event=event).order_by().values_list('seat_id').annotate(total=Count('id')))
    packs = list(DraftPack.objects.filter(event=event, pack_number=event.pack_number)) if event.status == event.DRAFTING else []
    packs = [pack for pack in packs if pack.cards]
    queues = defaultdict(int)
    for pack in packs:
        queues[pack.holder] += 1
    if piles.on(event) and event.status == event.DRAFTING:
        queues[event.piles['turn']] = 1
    state = {
        'now': _millis(timezone.now()), 'version': event.version, 'event': event_dict(event),
        'seats': [seat_dict(event, seat, online, picks.get(seat.pk, 0), queues[seat.position]) for seat in seats],
        'me': None, 'direction': 'left' if event.pack_number % 2 else 'right', 'round': event.pack_number, 'pack': None, 'pool': [],
        'picks_total': sum((size + 1) // 2 if burning(event) else size for size in DraftPack.objects.filter(event=event, origin=0).values_list('size', flat=True)),
        'build': None, 'build_deadline': _millis(event.build_deadline), 'next': None,
    }
    if piles.on(event) and event.status == event.DRAFTING:
        state['piles'] = _shared_state(event, seats, mine)
    if event.next_id and event.next.status == event.WAITING:
        state['next'] = {'id': str(event.next_id), 'host': event.next.host.nickname}
    if mine is None:
        return state
    state['me'] = {'position': mine.position, 'is_host': event.host_id == mine.player_id, 'auto': mine.auto, 'left': mine.left,
                   'notice': mine.notice or None, 'problems': []}
    rows = DraftPick.objects.filter(seat=mine).select_related('card').order_by('pack_number', 'pick_number')
    state['pool'] = [{**card_dict(row.card, row.token), 'pack_number': row.pack_number, 'pick_number': row.pick_number, 'auto': row.auto}
                     for row in rows]
    front = next((pack for pack in packs if pack.holder == mine.position), None)
    if front and not mine.left:
        cards = Card.objects.in_bulk([pk for _, pk in front.cards])
        state['pack'] = {
            'number': front.pack_number, 'pick': front.size - len(front.cards) + 1, 'total': front.size,
            'cards': [(blind_dict if surprises.blind(event, front.pack_number) else card_dict)(cards[pk], tok) for tok, pk in (sorted(front.cards) if surprises.blind(event, front.pack_number) else front.cards) if pk in cards],
            'blind': surprises.blind(event, front.pack_number), 'golden': surprises.golden(event, front),
            'selected': mine.selected or None, 'deadline': _millis(mine.pick_deadline),
            'seconds': pick_limit(event, len(front.cards), front.size),
        }
        state['pack']['back'], state['pack']['gone'] = _wheel(rows, front, len(seats), doubled(event))
        if state['pack']['blind'] or burning(event):          # a queimada tambem sumiu, e ninguem a levou
            state['pack']['gone'] = []
        state['pack']['burn'] = burning(event) and state['pack']['pick'] % 2 == 0
    if event.status in (event.DRAFTING, event.BUILDING):          # nomes das tribos em portugues, para os filtros
        found = {word for card in state['pool'] + (state['pack'] or {}).get('cards', []) for word in _subtypes(card['type_line'])}
        state['tribes'] = {word: tribes.label(word) for word in found}
    state.update(_surprise_state(event, mine, seats))
    if event.status in (event.BUILDING, event.PLAYING, event.FINISHED):
        build = mine.build or {}
        state['build'] = {'main': build.get('main', []), 'basics': build.get('basics') or dict.fromkeys(ratings.COLORS, 0),
                          'saved': bool(build), 'auto': bool(build.get('auto')), 'rev': build.get('rev'), 'commander': build.get('commander', '')}
        if halves.on(event):
            state['halves'] = {'offers': halves.offers(event, mine.position), 'chosen': build.get('halves') or []}
        state['me']['problems'] = problems(mine)
        if event.status == event.BUILDING:      # para agrupar por funcao e marcar as mais fortes na montagem
            sheets = ratings.sheets({card['id'] for card in state['pool']})
            for card in state['pool']:
                sheet = sheets.get(card['id'])
                if sheet:
                    card['role'], card['score'] = 'creature' if sheet.creature else sheet.role, round(sheet.score)
                    if commander.on(event):
                        card['identity'], card['leader'] = sheet.identity, sheet.leader
                    if sheet.land:
                        card['makes'] = sheet.makes
    return state


def _surprise_state(event, mine, seats):
    """As surpresas que ESTE lugar ja pode ver."""
    names = {seat.position: seat.player.nickname for seat in seats}
    out, fate = {'gift': None, 'swap': None, 'golden_pack': 0}, event.fate or {}
    spot = fate.get('golden') or {}
    if event.mode == 'sealed' and event.status == event.BUILDING and (spot.get('origin') == mine.position or spot and event.config.get('same')):
        out['golden_pack'] = spot['pack']
    gift = fate.get('gift')
    if gift and event.status == event.BUILDING:
        order = sorted(names)
        at = order.index(mine.position)
        got = next((row for row in gift.get('list') or [] if row['to'] == mine.position), None)
        out['gift'] = {
            'done': bool(gift.get('done')), 'to': names[order[(at + 1) % len(order)]], 'from': names[order[at - 1]], 'until': gift.get('until') or 0,
            'given': gift['given'].get(str(mine.position), ''), 'token': got['token'] if got else '',
            'waiting': [] if gift.get('done') else [names[position] for position in order if str(position) not in gift['given']]}
    swap = fate.get('swap')
    if swap and event.status == event.BUILDING:
        other = surprises.partner(event, mine.position)
        out['swap'] = {'a': swap['a'], 'b': swap['b'], 'until': swap['until'], 'mine': other is not None, 'ok': mine.position in swap['ok'], 'deck': None}
        if other is not None:
            theirs = next(seat for seat in seats if seat.position == other)
            chosen = {*theirs.build.get('main', []), theirs.build.get('commander', '')}
            out['swap']['deck'] = {
                'cards': [card_dict(row.card, row.token) for row in DraftPick.objects.filter(seat=theirs).select_related('card') if row.token in chosen],
                'basics': theirs.build.get('basics') or {}}
    return out


def _subtypes(type_line):
    front = type_line.split(' // ')[0]
    return front.split('\u2014')[1].split() if 'Creature' in front and '\u2014' in front else []


def _wheel(rows, pack, seats, double=False):
    """(quantas cartas o pacote tera quando voltar, nomes do que levaram desde que ele passou por aqui).

    So usa o que o jogador ja viu com os proprios olhos: a foto do mesmo pacote uma volta atras.
    """
    left = len(pack.cards)
    number = pack.size - left + 1
    if double and number % 2 == 0:         # segunda carta da vez: nada mudou desde a primeira
        return max(0, left + 1 - 2 * seats), []
    seats = seats * 2 if double else seats
    mine = [row for row in rows if row.pack_number == pack.pack_number and number - seats <= row.pick_number <= number - seats + double]
    before = mine[0] if mine and mine[0].pick_number == number - seats else None
    gone = []
    if before is not None:
        missing = list(before.seen)
        for pk in [*(row.card_id for row in mine), *(pk for _, pk in pack.cards)]:
            if pk in missing:
                missing.remove(pk)
        names = dict(Card.objects.filter(pk__in=missing).values_list('id', 'name'))
        gone = [names[pk] for pk in missing if pk in names]
    return max(0, left - seats), gone


def record_for(event, player):
    """Pagina guardada do draft. Antes do fim do torneio, so as escolhas e o deck de quem pede."""
    event = _current(event)
    open_all = event.status == event.FINISHED
    places = bridge.standings(event) if event.status in (event.PLAYING, event.FINISHED) else {}
    seats = list(event.places.select_related('player'))
    names = {seat.position: seat.player.nickname for seat in seats}
    rows = defaultdict(list)
    allowed = [seat.pk for seat in seats if open_all or (player is not None and seat.player_id == player.pk)]
    for row in DraftPick.objects.filter(seat_id__in=allowed).select_related('card').order_by('pack_number', 'pick_number'):
        rows[row.seat_id].append(row)
    seen = Card.objects.only('id', 'name', 'image_normal', 'image_small').in_bulk({pk for group in rows.values() for row in group for pk in row.seen})
    online = live.online(event.pk)
    gifts = ((event.fate or {}).get('gift') or {}).get('list') or [] if open_all else []
    tokens = {row.token: row for group in rows.values() for row in group}
    result = {'surprises': surprises.story(event, seats, open_all), 'event': event_dict(event), 'open': open_all, 'seats': [], 'faces': {
        pk: [card.name, card.image_normal or card.image_small or ''] for pk, card in seen.items()}}
    for seat in seats:
        entry = seat_dict(event, seat, online, len(rows[seat.pk]))
        entry.update(picks=[], deck=None, place=None, wins=None, losses=None)
        entry.update(places.get(seat.position, {}))
        if seat.pk in allowed:
            chosen = set(seat.build.get('main', []))
            picks = []
            own = rows[seat.pk]
            for item in gifts:          # a carta dada volta para o pacote de quem a escolheu
                if item['from'] == seat.position and item['token'] in tokens:
                    row = copy.copy(tokens[item['token']])
                    row.pack_number, row.pick_number = item['pack'], item['pick']
                    own = [*own, row]
            for row in own:
                step = 1 if row.pack_number % 2 else -1
                picks.append({
                    **card_dict(row.card, row.token), 'pack_number': row.pack_number, 'pick_number': row.pick_number, 'auto': row.auto,
                    'from': '' if event.mode != 'draft' or row.pack_number >= surprises.GIFT_PACK else names.get((seat.position - step * ((row.pick_number - 1) // (2 if doubled(event) else 1))) % len(seats), ''),
                    'seen': [] if event.status == event.DRAFTING and surprises.blind(event, row.pack_number) else [pk for pk in row.seen if pk in seen]})
            given = {item['token'] for item in gifts if item['from'] == seat.position}
            entry['picks'] = [card for card in picks if card['pack_number'] != surprises.GIFT_PACK]
            picks = [card for card in picks if card['token'] not in given]
            if seat.build:
                entry['deck'] = {'commander': next((card for card in picks if card['token'] == seat.build.get('commander')), None), 'main': [card for card in picks if card['token'] in chosen],
                                 'side': [card for card in picks if card['token'] not in chosen and card['token'] != seat.build.get('commander')], 'basics': seat.build.get('basics', {})}
        result['seats'].append(entry)
    return result
