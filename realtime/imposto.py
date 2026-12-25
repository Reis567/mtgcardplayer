"""PEDIDOS, imposto da mesa: o "a menos que aquele jogador pague" (Rhystic Study, Smothering Tithe, Mystic Remora...).

Quem jogou ve uma pergunta discreta: paguei ou pode. "Pode" ja faz o efeito para o dono da carta (compra,
Tesouro, perda de vida). A pergunta nao segura nada: a mesa segue, perguntas iguais se juntam numa so e
somem sozinhas depois de uma volta da mesa. Quem nao quer ver as de uma carta silencia; ai quem resolve e o
dono, que tambem responde por quem saiu da mesa.

    tax    [{id, payer, owner, src, cost, n, effect, k, said, what, turn}]
    quiet  {assento: [nome da carta]}
    firsts {turn, keys}: "a primeira magica de cada turno" (Esper Sentinel) so pergunta uma vez

O gancho e `watch`, em GameConsumer._execute_game_action: pega a jogada de gente, do Auto-Pay e do bot.
Uma falha aqui nunca derruba a jogada: fica no registro do servidor.
"""
import logging
import threading
from functools import wraps

from . import pedidos as A
from . import pedidos_texto as P

log = logging.getLogger('realtime')

ACTIONS = {'tax_go', 'tax_paid', 'tax_quiet'}
UNDO = {'tax_go': 'deixar o efeito acontecer'}
WATCHED = frozenset(['move_card', 'draw_card', 'next_turn', 'next_phase'])
TAX_KEPT = 24
MOST = 40
P_fees = A._cached(P.fees)
_local = threading.local()


# ---------------------------------------------------------------- a jogada que dispara
def watch(run):
    """Decorador de _execute_game_action: depois da jogada, anota as perguntas que ela gerou."""
    @wraps(run)
    def play(self, action, data):
        held = before(self, action, data) if action in WATCHED else None
        result = run(self, action, data)
        if held is not None:
            after(held, action, data, result)
        return result
    return play


def sources(game_id):
    """[(objeto, assento de quem controla, Fee)] das permanentes do campo que cobram dos outros."""
    from django.db.models import Q
    from game.models import GameObject
    out = []
    found = GameObject.objects.select_related('card', 'controller').filter(
        Q(card__oracle_text__icontains='unless') | Q(card__oracle_text__icontains='may pay {'),
        game_id=game_id, zone='battlefield', is_face_down=False, controller__is_alive=True)
    for obj in found.order_by('id'):
        for fee in P_fees(*A.read_face(obj)):
            out.append((obj, obj.controller.seat_position, fee))
    return out


def before(consumer, action, data):
    if not consumer.player_id or not isinstance(data, dict):
        return None
    if action == 'move_card' and (data.get('zone') != 'battlefield' or data.get('put') or data.get('face_down')):
        return None
    from django.db import transaction
    try:
        with transaction.atomic():
            fees = sources(consumer.game_id)
            if not fees:
                return None
            from engine.assist import board
            from game.models import Game, GamePlayer
            game = Game.objects.get(id=consumer.game_id)
            gp = GamePlayer.objects.select_related('player').get(game=game, player_id=consumer.player_id)
            return {'fees': fees, 'game': game, 'gp': gp, 'ctx': board.before(action, data, game, gp)}
    except Exception:
        log.exception('imposto: falha antes de "%s" na partida %s', action, consumer.game_id)
        return None


def after(held, action, data, result):
    if not (isinstance(result, dict) and result.get('success')):
        return
    from django.db import transaction
    try:
        with transaction.atomic():
            from engine.assist import board
            game, events, _ = board.after(action, data, result, held['ctx'], held['game'], held['gp'])
            note(game, held['fees'], [event for event in events if event.get('kind') in ('cast', 'draw')])
    except Exception:
        log.exception('imposto: falha depois de "%s" na partida %s', action, held['game'].id)


def note(game, fees, events):
    from engine.assist import triggers as T
    from game.models import GamePlayer
    if not events:
        return
    alive = set(GamePlayer.objects.filter(game=game, is_alive=True).values_list('seat_position', flat=True))
    fresh = []
    for event in events:
        payer = event.get('seat')
        if payer not in alive:
            continue
        for obj, owner, fee in fees:
            if owner == payer or not T.match(fee.trigger, event, {'id': str(obj.id), 'seat': owner, 'host': None}):
                continue
            cost = fee.cost
            if cost == 'X':
                perm = A.view_of(game).perm(obj.id)
                cost = str(max(0, perm.power)) if perm is not None and 'power' not in perm.unknown else 'X'
            if cost == '0':
                continue
            what = event.get('name') if event['kind'] == 'cast' else 'compra'
            fresh.append({'payer': payer, 'owner': owner, 'src': A.shown_source(obj), 'cost': cost,
                          'n': max(1, int(event.get('count') or 1)), 'effect': fee.effect, 'k': fee.n, 'said': fee.said,
                          'what': [what] if what else [], 'turn': game.turn_number, 'first': fee.first})
    if not fresh:
        return

    def save(mine):
        rows = [item for item in mine.get('tax') or [] if isinstance(item, dict) and not old(item, game)]
        firsts = mine.get('firsts') if isinstance(mine.get('firsts'), dict) else {}
        keys = list(firsts.get('keys') or []) if firsts.get('turn') == game.turn_number else []
        for item in fresh:
            if item.pop('first'):
                key = '%s|%s' % (item['src']['id'], item['payer'])
                if key in keys:
                    continue
                keys.append(key)
            same = next((row for row in rows if all(row.get(name) == item[name] for name in ('payer', 'owner', 'cost', 'effect', 'k'))
                         and row['src'].get('id') == item['src']['id']), None)
            if same is not None:
                same['n'] = min(MOST, same['n'] + item['n'])
                same['what'] = (same['what'] + item['what'])[-3:]
                same['turn'] = item['turn']
            else:
                rows.append({'id': A.new_id(), **item})
        mine['tax'] = rows[-TAX_KEPT:]
        mine['firsts'] = {'turn': game.turn_number, 'keys': keys[-60:]}
    A.change(game.id, save)
    bots_pay(game)


def old(item, game):
    """Uma volta da mesa depois, a pergunta que ninguem respondeu sai sozinha."""
    from game.models import GamePlayer
    key = (str(game.id), game.turn_number)
    if getattr(_local, 'round', (None,))[0] != key:
        _local.round = (key, max(2, GamePlayer.objects.filter(game=game, is_alive=True).count()))
    return int(item.get('turn') or 0) + _local.round[1] <= game.turn_number


# ---------------------------------------------------------------- bots
def bots_pay(game):
    """O bot decide na hora: paga (virando os terrenos dele) se a mana sobra e nao ha o que jogar com ela."""
    from engine.bot.seats import is_bot_gp
    from game.models import Game, GamePlayer
    fresh = Game.objects.get(id=game.id)
    if ((fresh.table_state or {}).get('bot') or {}).get('paused'):
        return
    bots = {gp.seat_position: gp for gp in GamePlayer.objects.select_related('player').filter(game=game) if is_bot_gp(gp.id)}
    for item in A.rows(fresh.table_state, 'tax'):
        gp = bots.get(item['payer'])
        if gp is None:
            continue
        paid = 0
        while paid < item['n'] and bot_can_pay(fresh, gp, item['cost']):
            paid += 1
        settle(fresh, gp, item, paid)
        settled = _local.__dict__.setdefault('settled', {})
        settled[(str(game.id), item['owner'], item['src'].get('id'))] = item['n']


def bot_can_pay(game, gp, cost):
    from engine.bot import mana
    from engine.bot.actor import Actor
    from engine.bot.view import read_table
    if not str(cost).isdigit():
        return False
    try:
        spare = mana.Wallet(game, gp).capacity - int(cost)
        if spare < 0:
            return False
        costs = [card.info.cmc for card in read_table(game, me=gp.seat_position).hand if not card.info.is_land]
        if any(spare < cmc <= spare + int(cost) for cmc in costs):
            return False               # pagar tiraria uma jogada que a mao dele ainda tem
        return mana.pay_cost(Actor(game.id, gp), game, '{%s}' % cost, 'Imposto')
    except Exception:
        log.exception('imposto: o bot nao conseguiu pagar na partida %s', game.id)
        return False


# ---------------------------------------------------------------- resposta
def handle(consumer, action, data, game, gp):
    from django.db import transaction
    data = data if isinstance(data, dict) else {}
    if action == 'tax_quiet':
        return quiet(data, game, gp)
    ident = data.get('id')
    item = next((row for row in A.rows(game.table_state, 'tax') if row.get('id') == ident), None) if isinstance(ident, str) else None
    if item is None or old(item, game):
        return A.refuse('gone', 'Essa pergunta já foi respondida.')
    if gp.seat_position not in (item['payer'], item['owner']):
        return A.refuse('not_yours', 'Só quem jogou ou o dono da carta responde.')
    seen = data.get('n')
    if isinstance(seen, int) and not isinstance(seen, bool) and seen != item['n']:
        return A.refuse('changed', 'Chegou mais uma. Confira o número.')
    paid = item['n']
    if action == 'tax_go':
        paid = A.number_of(data, 'paid') or 0
        if paid >= item['n']:
            return A.refuse('bad', 'Isso é tudo: use Paguei.')
    try:
        with transaction.atomic(), A.bots_watching(game):
            said = settle(game, gp, item, paid)
    except A.Refused as error:
        return A.refuse('failed', str(error) or 'Não deu para aplicar.')
    return {'success': True, 'paid': paid, 'said': said}


def settle(game, by, item, paid):
    """Fecha a pergunta: `paid` pagas, o resto faz o efeito para o dono da carta."""
    from game.models import GamePlayer

    def close(mine):
        mine['tax'] = [row for row in mine.get('tax') or [] if row.get('id') != item['id']]
        if paid >= item['n']:
            A.close_id(mine, item['id'])      # sem efeito na mesa: o desfazer de outra jogada nao a traz de volta
    A.change(game.id, close)
    close_reminders(game, item)
    owner = GamePlayer.objects.select_related('player').get(game=game, seat_position=item['owner'])
    payer = GamePlayer.objects.select_related('player').get(game=game, seat_position=item['payer'])
    left = item['n'] - paid
    name, said = item['src']['name'], []
    if paid:
        said.append('%s pagou %s%s' % (payer.player.nickname, item['cost'], ' (%d vezes)' % paid if paid > 1 else ''))
    if left:
        total = min(MOST, left * item['k'])
        hands = A.Hands.of(game, owner)
        done = 0
        if item['effect'] == 'draw':
            while done < total and hands.do('draw_card', {}, soft=True):
                done += 1
            said.append('%s comprou %d' % (owner.player.nickname, done))
        elif item['effect'] == 'treasure':
            from engine.bot.cards import _NAMED_TOKENS
            hands.do('create_token', {'token_name': 'Treasure', 'token_type': 'Token ' + _NAMED_TOKENS['Treasure'][0],
                                      'token_colors': 'C', 'token_abilities': _NAMED_TOKENS['Treasure'][1], 'count': total,
                                      'row': 'enchantments'})
            said.append('%s criou %d Tesouro%s' % (owner.player.nickname, total, '' if total == 1 else 's'))
        elif item['effect'] == 'lose':
            hands.do('change_life', {'target_seat': item['payer'], 'delta': -total})
            said.append('%s perdeu %d de vida' % (payer.player.nickname, total))
        else:
            said.append('%s não pagou%s: aplique o efeito à mão' % (payer.player.nickname, ' (%d vezes)' % left if left > 1 else ''))
    text = '%s: %s' % (name, ', '.join(said))
    A.log_line(game, by, text, {'tax': True, 'card': name})
    return text


def close_reminders(game, item):
    """O lembrete do assistente sobre o mesmo gatilho sai junto: e a mesma pergunta, do lado do dono."""
    def close(table):
        saved = table.get('assist_rem')
        mine = saved.get(str(item['owner'])) if isinstance(saved, dict) else None
        if not isinstance(mine, list):
            return
        left, kept = item['n'], []
        for row in mine:
            if left and isinstance(row, dict) and row.get('obj') == item['src'].get('id') and is_tax_text(row.get('text')):
                have = int(row.get('n') or 1)
                gone = min(have, left)
                left -= gone
                if have <= gone:
                    continue
                row = dict(row, n=have - gone)
            kept.append(row)
        table['assist_rem'] = {**saved, str(item['owner']): kept}
    A._c().update_table(game.id, close)


def without_settled(game_id, reminders):
    """Lembretes novos sem os que a resposta de um bot, nesta mesma jogada, ja resolveu."""
    settled = _local.__dict__.get('settled') or {}
    _local.settled = {}
    if not settled:
        return reminders
    return [row for row in reminders if not (settled.get((str(game_id), row.get('seat'), row.get('obj'))) and is_tax_text(row.get('text')))]


def is_tax(trigger):
    """Este gatilho (engine/assist/triggers.Trigger) vira pergunta na mesa?"""
    return trigger.event in ('cast', 'draw') and trigger.scope != 'you' and is_tax_text(trigger.text)


def is_tax_text(text):
    return isinstance(text, str) and bool(P._PAYS.search(text) or P._PAYS_FIRST.search(text))


def quiet(data, game, gp):
    """Silenciar (ou voltar a ouvir) as perguntas de uma carta. Vale so para quem pediu, nesta partida."""
    name = A._c().clean_text(data.get('name'), 150)
    if not name:
        return A.refuse('bad', 'Diga a carta.')
    on = data.get('on') is not False
    seat = str(gp.seat_position)

    def save(mine):
        everyone = dict(mine.get('quiet') or {}) if isinstance(mine.get('quiet'), dict) else {}
        names = [item for item in everyone.get(seat) or [] if item != name]
        everyone[seat] = (names + [name])[-20:] if on else names
        mine['quiet'] = everyone
    A.change(game.id, save)
    return {'success': True, 'name': name, 'on': on}


HANDLERS = {'tax_go': handle, 'tax_paid': handle, 'tax_quiet': handle}


def shown(game, table, alive):
    """(perguntas em aberto, silenciadas por assento): so cartas e jogadas que a mesa inteira viu."""
    rows = [item for item in A.rows(table, 'tax')
            if item.get('payer') in alive and item.get('owner') in alive and not old(item, game)]
    saved = A.bucket(table).get('quiet')
    return rows, {seat: names for seat, names in saved.items() if names} if isinstance(saved, dict) else {}


def after_undo(old_bucket, now, closed):
    """Pergunta ja respondida nao volta com o desfazer de outra jogada, e o silencio fica como esta."""
    old_bucket['tax'] = [item for item in old_bucket.get('tax') or [] if isinstance(item, dict) and item.get('id') not in closed]
    old_bucket['quiet'] = now.get('quiet') or {}
