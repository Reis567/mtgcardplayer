"""PEDIDOS: o que um jogador pede sobre a carta do outro. So quem controla a carta aplica.

A mesa nao tem juiz: ninguem mexe na carta alheia. Quem joga uma remocao escolhe o alvo e o que
quer que aconteca; o dono da carta recebe o pedido e responde: aplicar, tenho resposta ou recusar.
Os pedidos moram em Game.table_state['pedidos'] (sem migracao) e a mesa inteira os ve, como veria
alguem apontando para uma carta. Nada aqui le mao ou grimorio de ninguem.

    asks    [{id, from, src, card, op, n, counter, text, riders, notes, status, turn}]
            status: open | hold (o dono tem resposta) | done | refused | cancelled
    closed  ids fechados sem mexer na mesa: o desfazer de outra jogada nao os reabre

O limpa-mesa fica em limpa_mesa.py e o imposto em imposto.py; os dois usam as pecas daqui.
"""
import logging
import re
import uuid

from . import pedidos_texto as P

log = logging.getLogger('realtime')

KEY = 'pedidos'
ACTIONS = {'ask_options', 'ask_send', 'ask_reply', 'ask_apply'}
UNDO = {'ask_send': 'pedir na carta do outro', 'ask_apply': 'aplicar um pedido'}
WAITING = ('open', 'hold')
ASKS_KEPT = 40
MAX_TARGETS = 10
MAX_N = 99
MAX_COUNTERS = 20
_ID = re.compile(r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}')
_SHORT = re.compile(r'[0-9a-f]{12}')
SHOWN_ZONES = ('battlefield', 'graveyard', 'exile', 'command', 'stack')
NEEDS_N = ('damage', 'shrink', 'counter')
OFF_FIELD = {'exile': 'exile', 'destroy': 'graveyard', 'sacrifice': 'graveyard', 'bounce': 'hand',
             'shuffle': 'library', 'top': 'library', 'bottom': 'library'}
# "Ana pediu para Bia <verbo> <carta>"
VERB = {'exile': 'exilar', 'destroy': 'destruir', 'sacrifice': 'sacrificar', 'bounce': 'devolver para a mão',
        'shuffle': 'embaralhar na biblioteca', 'top': 'pôr no topo da biblioteca', 'bottom': 'pôr no fundo da biblioteca',
        'control': 'passar o controle de', 'tap': 'virar', 'untap': 'desvirar'}
SHIELDS = (('hexproof', 'tem resistência a magia'), ('shroud', 'tem manto'), ('ward', 'tem ward'),
           ('protection', 'tem proteção'))


class Refused(Exception):
    """Um passo do pedido foi recusado: nada do que ele fez vale."""


def _c():
    from . import consumers
    return consumers


def bucket(table):
    saved = (table or {}).get(KEY)
    return dict(saved) if isinstance(saved, dict) else {}


def rows(table, name):
    found = bucket(table).get(name)
    return [dict(item) for item in found if isinstance(item, dict)] if isinstance(found, list) else []


def change(game_id, fn):
    """fn(bucket) muda a parte dos pedidos do table_state; devolve o que fn devolver."""
    def apply(table):
        mine = bucket(table)
        out = fn(mine)
        table[KEY] = mine
        return out
    return _c().update_table(game_id, apply)


def close_id(mine, ident):
    mine['closed'] = ([item for item in mine.get('closed') or [] if isinstance(item, str)] + [ident])[-120:]


def new_id():
    return uuid.uuid4().hex[:12]


def refuse(code, error, **extra):
    # 'private': a tela trata a recusa no proprio painel
    return {'success': False, 'private': True, 'code': code, 'error': error, **extra}


def valid(value):
    return value if isinstance(value, str) and _ID.fullmatch(value) else None


def permanent(game, object_id):
    from game.models import GameObject
    if not valid(object_id):
        return None
    return GameObject.objects.select_related('card', 'owner__player', 'controller__player').filter(
        id=object_id, game=game, zone='battlefield').first()


def read_face(obj):
    from engine.assist import board
    info = board.face(obj)
    return info['name'], info['type_line'] or '', info['text'] or ''


def aims_of(obj):
    return () if obj is None or obj.is_face_down else P_aims(*read_face(obj))


def sweeps_of(obj, x=None):
    return () if obj is None or obj.is_face_down else P_sweeps(*read_face(obj), x)


def _cached(fn):
    from functools import lru_cache
    return lru_cache(maxsize=4096)(fn)


P_aims = _cached(P.aims)
P_sweeps = _cached(P.sweeps)


def source_of(game, gp, object_id):
    """A carta que faz o pedido: publica (nunca da mao) e de quem pede."""
    from game.models import GameObject
    if not valid(object_id):
        return None
    obj = GameObject.objects.select_related('card').filter(id=object_id, game=game, zone__in=SHOWN_ZONES).first()
    if obj is None or gp.id not in (obj.owner_id, obj.controller_id):
        return None
    return obj


def shown_source(obj, text=''):
    if obj is None:
        return {'name': text or 'um efeito'}
    from engine.assist import board
    if obj.is_face_down:
        return {'id': str(obj.id), 'name': _c().public_name(obj)}
    info = board.face(obj)
    return {'id': str(obj.id), 'name': info['name'], 'img': info.get('image') or ''}


def view_of(game, me=None):
    """A mesa como o motor a le (so o publico: `me` fica sem mao)."""
    from engine.bot.view import read_table
    return read_table(game, me=me)


def op_words(op, name, n=None, counter='', text='', to=''):
    """'exilar Sun Titan', 'levar 3 de dano em Sun Titan'."""
    if op == 'damage':
        return 'marcar %s de dano em %s' % (n, name)
    if op == 'shrink':
        return 'dar -%s/-%s a %s' % (n, n, name)
    if op == 'counter':
        return 'pôr %s marcador%s %s em %s' % (n, '' if n == 1 else 'es', counter, name)
    if op == 'control':
        return 'passar o controle de %s%s' % (name, ' para %s' % to if to else '')
    if op == 'other':
        return '%s (%s)' % (text or 'aplicar o efeito', name)
    if op == 'bounce':
        return 'devolver %s para a mão' % name
    if op in ('shuffle', 'top', 'bottom'):
        return {'shuffle': 'embaralhar %s na biblioteca', 'top': 'pôr %s no topo da biblioteca',
                'bottom': 'pôr %s no fundo da biblioteca'}[op] % name
    return '%s %s' % (VERB[op], name)


# ---------------------------------------------------------------- avisos e o que vem junto
def notes_of(perm, op, group=None, me=None, n=None):
    """O que o dono pode querer lembrar antes de aplicar. Avisa, nunca decide."""
    if perm is None or perm.face_down:
        return []
    out = []
    if op != 'sacrifice':
        out.extend(said for word, said in SHIELDS if perm.has(word))
    if op == 'destroy' and perm.has('indestructible') or op == 'damage' and perm.is_creature and perm.has('indestructible'):
        out.append('é indestrutível')
    if op == 'damage' and perm.is_creature and n:
        if 'toughness' in perm.unknown:
            out.append('confira a resistência')
        elif perm.toughness > n:
            out.append('sobrevive (resistência %d)' % perm.toughness)
    if group is not None and not group.loose and me is not None and not P.fits(group, perm, me):
        out.append('não parece caber no texto da carta')
    return out


def riders_for(riders, perm):
    """Os brindes do texto com os numeros desta carta: [{'k', 'n' ou 'token' ou 'text', 'say'}]."""
    out = []
    for rider in riders or ():
        kind, value = rider[0], rider[1]
        if kind == 'life_by':
            if perm is None or perm.face_down and value != 'power':
                continue
            if value == 'mana value':
                value, count = 0, perm.info.cmc
            elif value in perm.unknown:
                out.append({'k': 'note', 'say': 'ganha vida igual ao poder' if value == 'power' else 'ganha vida igual à resistência'})
                continue
            else:
                count = perm.power if value == 'power' else perm.toughness
            kind, value = 'life', max(0, int(count or 0))
        if kind == 'life' and value:
            out.append({'k': 'life', 'n': value, 'say': '+%d de vida' % value})
        elif kind == 'draw':
            out.append({'k': 'draw', 'n': value, 'say': 'compra %d' % value})
        elif kind == 'token':
            token = {key: value.get(key) for key in ('count', 'name', 'power', 'toughness', 'colors', 'type', 'abilities',
                                                      'keywords', 'tapped')}
            out.append({'k': 'token', 'token': token, 'say': 'cria %d %s %s/%s' % (
                token['count'] or 1, token['name'], token['power'], token['toughness']) if token.get('power') else
                'cria %d %s' % (token['count'] or 1, token['name'])})
        elif kind == 'note':
            out.append({'k': 'note', 'say': value})
    return out


# ---------------------------------------------------------------- aplicar na mesa
class Hands:
    """As jogadas que o dono da carta faria a mao: mesmas regras, mesmo registro, mesmos lembretes."""

    def __init__(self, consumer, game, gp):
        self.consumer, self.game, self.gp = consumer, game, gp

    @classmethod
    def of(cls, game, gp):
        from engine.bot.actor import Actor
        from engine.bot.seats import is_bot_gp
        actor = Actor(game.id, gp, bot=is_bot_gp(gp.id))
        return cls(actor.consumer, game, gp)

    def do(self, action, data, say=None, soft=False):
        """`say`: a linha que vai para o registro no lugar da de sempre (quando a mesa souber trocar)."""
        self.consumer._said = {'text': say} if say else None
        try:
            result = self.consumer._assistentes_run(action, data)
        finally:
            self.consumer._said = None
        if not (isinstance(result, dict) and result.get('success')):
            if soft:
                return None
            raise Refused((result or {}).get('error') if isinstance(result, dict) else 'jogada recusada')
        return result

    def take(self, obj, op, command=False, to_seat=None, say=None):
        """Tira (ou passa) a carta conforme o pedido. Ficha que sai do campo deixa de existir."""
        key = str(obj.id)
        if op == 'control':
            return self.do('move_card', {'object_id': key, 'zone': 'battlefield', 'target_seat': to_seat}, say)
        if command and obj.is_commander and not self.game.is_limited:
            return self.do('move_card', {'object_id': key, 'zone': 'command'}, say)
        if op in ('shuffle', 'top', 'bottom'):
            name = {'shuffle': 'shuffle_into', 'top': 'put_top', 'bottom': 'put_bottom'}[op]
            done = self.do(name, {'object_id': key}, say if op == 'shuffle' else None)
            _c().release_links(self.game, obj.id)
            return done
        return self.do('move_card', {'object_id': key, 'zone': OFF_FIELD[op]}, say)

    def mark(self, obj, *, damage=0, shrink=0):
        """Dano marcado ou -N/-N ate o fim do turno, no mesmo lugar em que o assistente guarda."""
        from engine.assist import board
        turn = self.game.turn_number
        _c().update_table(self.game.id, lambda table: board.add_end_of_turn(
            table, turn, obj.id, damage=damage, power=-shrink, toughness=-shrink) and None)

    def counters(self, obj, kind, n):
        for _ in range(min(MAX_COUNTERS, max(1, n))):
            self.do('add_counter', {'object_id': str(obj.id), 'counter_type': kind})

    def riders(self, riders):
        for rider in riders or ():
            if rider.get('k') == 'life':
                self.do('change_life', {'target_seat': self.gp.seat_position, 'delta': int(rider['n'])}, soft=True)
            elif rider.get('k') == 'draw':
                for _ in range(min(7, int(rider['n']))):
                    self.do('draw_card', {}, soft=True)
            elif rider.get('k') == 'token':
                token = rider['token']
                words = [word for word in token.get('keywords') or [] if isinstance(word, str)]
                self.do('create_token', {
                    'token_name': token.get('name'), 'token_type': token.get('type') or 'Creature Token',
                    'token_power': token.get('power') or '', 'token_toughness': token.get('toughness') or '',
                    'token_colors': token.get('colors') or '', 'count': token.get('count') or 1,
                    'token_abilities': token.get('abilities') or ', '.join(words).capitalize(),
                    'is_tapped': bool(token.get('tapped')),
                    'row': 'creatures' if token.get('power') else 'enchantments'}, soft=True)


def log_line(game, gp, text, data=None):
    from game.models import GameAction
    GameAction.objects.create(game=game, action_type='manual', player=gp, data={'pedido': True, **(data or {})},
                              display_text=text[:250], turn_number=game.turn_number, phase=game.current_phase)


def apply_ask(game, gp, obj, ask, asker, command=False, riders=True, dies=None):
    """O dono aplica o pedido na propria carta. Devolve a frase curta do que aconteceu."""
    hands = Hands.of(game, gp)
    op, n = ask['op'], ask.get('n') or 0
    name = _c().public_name(obj)
    why = ' (%s, de %s)' % (ask['src']['name'], asker.player.nickname)
    nick = gp.player.nickname
    perm = view_of(game).perm(obj.id)
    said = ''
    if op in OFF_FIELD:
        to_command = command and obj.is_commander and not game.is_limited
        verb = {'exile': 'exilou %s', 'destroy': 'destruiu %s', 'sacrifice': 'sacrificou %s', 'bounce': 'devolveu %s para a mão',
                'shuffle': 'embaralhou %s na biblioteca', 'top': 'pôs %s no topo da biblioteca',
                'bottom': 'pôs %s no fundo da biblioteca'}[op] % name
        if to_command:
            verb = 'devolveu %s à zona de comando' % name
        said = verb
        hands.take(obj, op, command=to_command, say='%s %s%s' % (nick, verb, why))
    elif op == 'control':
        said = 'passou %s para %s' % (name, asker.player.nickname)
        hands.take(obj, op, to_seat=asker.seat_position, say='%s %s%s' % (nick, said, why))
    elif op in ('tap', 'untap'):
        said = ('virou %s' if op == 'tap' else 'desvirou %s') % name
        if obj.is_tapped != (op == 'tap'):
            hands.do('tap_card', {'object_id': str(obj.id)})
    elif op == 'counter':
        said = 'pôs %d %s em %s' % (n, ask.get('counter'), name)
        hands.counters(obj, ask.get('counter') or '+1/+1', n)
    elif op in ('damage', 'shrink'):
        lethal = bool(dies) if dies is not None else would_die(game, perm, op, n)
        if op == 'damage' and perm is not None and 'planeswalker' in perm.types and not perm.is_creature:
            said = '%s perdeu %d de lealdade' % (name, n)
            left = max(0, perm.loyalty - n)
            from game.models import GameObject
            counters = dict(obj.counters or {}, loyalty=left)
            GameObject.objects.filter(id=obj.id).update(counters=counters)
            if left == 0:
                hands.take(obj, 'destroy', command=command)
                said = '%s perdeu a lealdade e saiu' % name
        elif lethal:
            said = '%s morreu' % name
            hands.take(obj, 'destroy', command=command, say='%s perdeu %s%s' % (nick, name, why))
        else:
            said = ('marcou %d de dano em %s' if op == 'damage' else 'deu -%d/-%%d a %%s' % n) % (n, name)
            hands.mark(obj, damage=n if op == 'damage' else 0, shrink=n if op == 'shrink' else 0)
    else:
        said = '%s: %s' % (name, ask.get('text') or 'efeito aplicado')
    if riders:
        hands.riders(ask.get('riders'))
    log_line(game, gp, '%s aplicou o pedido de %s: %s (%s)' % (nick, asker.player.nickname, said, ask['src']['name']),
             {'card': name, 'op': op})
    return said


def marked_damage(game, object_id):
    from engine.assist import board
    entry = board.end_of_turn(game.table_state or {}, game.turn_number).get(str(object_id)) or {}
    return int(entry.get('dmg') or 0)


def would_die(game, perm, op, n):
    """Pela conta da mesa, esta criatura morre? Resistencia desconhecida nunca e dada por morta."""
    if perm is None or not perm.is_creature or 'toughness' in perm.unknown:
        return False
    hurt = marked_damage(game, perm.id)
    if op == 'shrink':
        left = perm.toughness - n
        return left <= 0 or bool(hurt) and hurt >= left and not perm.has('indestructible')
    return perm.toughness <= n + hurt and not perm.has('indestructible')


# ---------------------------------------------------------------- gatilhos dos bots
class bots_watching:
    """Partida contra a maquina: os gatilhos dos bots veem o que o pedido fez, na mesma jogada."""

    def __init__(self, game):
        self.game, self.watch = game, None

    def __enter__(self):
        from engine.bot import seats, triggers
        self.on = seats.has_bots(self.game)
        self.watch = triggers.open_watch(self.game.id) if self.on else None
        return self

    def __exit__(self, kind, value, trace):
        if not self.on:
            return False
        from engine.bot import triggers
        try:
            if kind is None and self.watch is not None:
                triggers.flush(self.game.id, inner=True)
        finally:
            triggers.close_watch(self.watch)
        return False


# ---------------------------------------------------------------- acoes
def handle(consumer, action, data, game, gp):
    from django.db import transaction
    if action in W.ACTIONS:
        return W.handle(consumer, action, data, game, gp)
    if action in X.ACTIONS:
        return X.handle(consumer, action, data, game, gp)
    handler = HANDLERS.get(action)
    if handler is None:
        return {'success': False, 'error': 'Unknown action'}
    if not gp.is_alive and action not in ('ask_reply', 'ask_apply'):
        return refuse('out', 'Você já saiu desta partida.')
    try:
        with transaction.atomic():
            return handler(consumer, data if isinstance(data, dict) else {}, game, gp)
    except Refused as error:
        return refuse('failed', str(error) or 'Não deu para aplicar.')


def number_of(data, name='n', most=MAX_N):
    value = data.get(name)
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        return None
    try:
        value = int(value)
    except ValueError:
        return None
    return value if 0 < value <= most else None


def ask_options(consumer, data, game, gp):
    """O que a carta pode pedir (lido do texto) e em quais permanentes dos outros cabe. So para quem pergunta."""
    from game.models import GameObject
    ident = valid(data.get('source_id'))
    obj = source_of(game, gp, ident) if ident else None
    if ident and obj is None:
        # a propria carta ainda na mao: a leitura volta so para o dono dela
        obj = GameObject.objects.select_related('card').filter(id=ident, game=game, zone='hand', owner=gp).first()
        if obj is None:
            return refuse('gone', 'Essa carta não está mais aí.')
    me = gp.seat_position
    view = view_of(game)
    target = view.perm(data['target_id']) if valid(data.get('target_id')) else None
    others = [perm for perm in view.field if perm.seat != me and view.seats[perm.seat].alive
              and not perm.types & {'instant', 'sorcery'}]
    aims = []
    for aim in aims_of(obj):
        fit = [perm.id for perm in others if P.fits(aim.group, perm, me)]
        aims.append({'op': aim.op, 'n': aim.n, 'counter': aim.counter, 'needs_n': aim.needs_n or aim.op in NEEDS_N and not aim.n,
                     'loose': bool(aim.group and aim.group.loose), 'fit': fit,
                     'ok': target is None or target.id in fit,
                     'riders': [item['say'] for item in riders_for(aim.riders, target)],
                     'notes': notes_of(target, aim.op, aim.group, me, aim.n) if target else []})
    aims.sort(key=lambda item: not item['ok'])
    return {'success': True, 'private': True, 'source_id': ident, 'target_id': target.id if target else None,
            'aims': aims, 'sweeps': len(sweeps_of(obj)),
            'name': read_face(obj)[0] if obj is not None and not obj.is_face_down else ''}


def matching_aim(obj, op, counter, view_perm, me):
    """O trecho do texto que corresponde ao pedido (para os avisos e o que vem junto)."""
    found = [aim for aim in aims_of(obj) if aim.op == op and (op != 'counter' or aim.counter == counter)]
    fit = [aim for aim in found if P.fits(aim.group, view_perm, me)]
    return (fit or found or [None])[0]


def ask_send(consumer, data, game, gp):
    clean = _c().clean_text
    op = data.get('op')
    if op not in P.OPS:
        return refuse('bad', 'Escolha o que pedir.')
    n = number_of(data)
    if op in NEEDS_N and n is None:
        return refuse('number', 'Diga o número.')
    counter = clean(data.get('counter'), 30) if op == 'counter' else ''
    if op == 'counter' and not counter:
        counter = '+1/+1'
    if op == 'counter':
        n = min(n, MAX_COUNTERS)
    text = clean(data.get('text'), 80) if op == 'other' else ''
    if op == 'other' and not text:
        return refuse('text', 'Escreva o que a carta faz.')
    wanted = data.get('target_ids')
    wanted = [item for item in wanted if valid(item)] if isinstance(wanted, list) else []
    wanted = list(dict.fromkeys(wanted))
    if not wanted or len(wanted) > MAX_TARGETS:
        return refuse('target', 'Escolha até %d cartas.' % MAX_TARGETS if wanted else 'Escolha a carta.')
    source = None
    if data.get('source_id'):
        source = source_of(game, gp, data.get('source_id'))
        if source is None:
            return refuse('source', 'Essa carta não está mais na mesa.')
    me = gp.seat_position
    view = view_of(game)
    made, skipped = [], []
    waiting = [ask for ask in rows(game.table_state, 'asks') if ask.get('status') in WAITING]
    if len(waiting) + len(wanted) > ASKS_KEPT:
        return refuse('many', 'Há pedidos demais esperando resposta na mesa.')
    for ident in wanted:
        obj = permanent(game, ident)
        if obj is None:
            skipped.append('gone')
            continue
        if obj.controller_id == gp.id:
            skipped.append('own')
            continue
        if not obj.controller.is_alive:
            skipped.append('out')
            continue
        src_id = str(source.id) if source is not None else None
        if any(ask['card'].get('id') == ident and ask['from'] == me and ask['op'] == op and ask['src'].get('id') == src_id
               and ask.get('n') == n and ask.get('text') == text for ask in waiting):
            skipped.append('same')
            continue
        perm = view.perm(ident)
        aim = matching_aim(source, op, counter, perm, me) if source is not None else None
        made.append((obj, {
            'id': new_id(), 'from': me, 'src': shown_source(source), 'card': {'id': ident, 'name': _c().public_name(obj)},
            'op': op, 'n': n if op in NEEDS_N else None, 'counter': counter, 'text': text, 'status': 'open',
            'turn': game.turn_number, 'riders': riders_for(aim.riders, perm) if aim else [],
            'notes': notes_of(perm, op, aim.group if aim else None, me, n)}))
    if not made:
        code = skipped[0] if skipped else 'gone'
        return refuse(code, {'gone': 'Essa carta já saiu do campo.', 'own': 'Essa carta é sua: é só mexer nela.',
                             'out': 'Esse jogador já saiu da partida.', 'same': 'Você já pediu isso. Falta a resposta.'}[code])
    from engine.bot.seats import is_bot_gp
    answers = []
    with bots_watching(game):
        for obj, ask in made:
            owner = obj.controller
            log_line(game, gp, '%s pediu para %s %s (%s)' % (
                gp.player.nickname, owner.player.nickname,
                op_words(op, ask['card']['name'], ask['n'], counter, text, gp.player.nickname), ask['src']['name']),
                {'card': ask['card']['name'], 'op': op})
            if is_bot_gp(owner.id):
                ask['status'], ask['said'] = bot_answer(game, owner, obj, ask, gp)
                answers.append({'seat': owner.seat_position, 'status': ask['status'], 'said': ask['said']})

            def save(mine, ask=ask):
                kept = [item for item in mine.get('asks') or [] if isinstance(item, dict)]
                turn = game.turn_number
                kept = [item for item in kept if item.get('status') in WAITING or item.get('turn') == turn]
                mine['asks'] = (kept + [ask])[-(ASKS_KEPT + 12):]
            change(game.id, save)
    result = {'success': True, 'asks': [ask['id'] for _, ask in made], 'answers': answers}
    if op == 'shuffle' and any(item['status'] == 'done' for item in answers):
        result['barrier'] = True
    return result


def bot_answer(game, owner, obj, ask, asker):
    """O bot responde na hora, pela mesma regra que usa nos proprios efeitos: alvo ilegal, recusa; indestrutivel, nada."""
    perm = view_of(game).perm(obj.id)
    if ask['op'] == 'other':
        return 'refused', 'o bot não sabe aplicar isso: ajuste à mão'
    if perm is not None and not perm.face_down and ask['op'] != 'sacrifice' and any(perm.has(word) for word, _ in SHIELDS):
        return 'refused', '%s não pode ser alvo' % ask['card']['name']
    if perm is not None and ask['op'] == 'destroy' and perm.has('indestructible'):
        return 'refused', '%s é indestrutível' % ask['card']['name']
    try:
        said = apply_ask(game, owner, obj, ask, asker, command=ask['op'] in ('exile', 'destroy', 'damage', 'shrink', 'sacrifice',
                                                                              'shuffle', 'top', 'bottom'))
        from . import exilio
        exilio.after_ask(game, ask, obj.id, owner)      # MESA
        return 'done', said
    except Refused as error:
        log.warning('pedidos: o bot nao conseguiu aplicar na partida %s: %s', game.id, error)
        return 'refused', 'não deu para aplicar'


def find_ask(game, data):
    ident = data.get('id')
    if not isinstance(ident, str) or not _SHORT.fullmatch(ident):
        return None
    return next((ask for ask in rows(game.table_state, 'asks') if ask.get('id') == ident), None)


GONE = 'Esse pedido não vale mais.'


def set_status(game_id, ident, status, **extra):
    def apply(mine):
        for ask in mine.get('asks') or []:
            if ask.get('id') == ident:
                ask.update(status=status, **extra)
        if status in ('refused', 'cancelled'):
            close_id(mine, ident)
    change(game_id, apply)


def ask_reply(consumer, data, game, gp):
    """Tenho resposta, recusar (o dono) ou retirar (quem pediu). Nao mexe em carta nenhuma."""
    ask = find_ask(game, data)
    if ask is None or ask.get('status') not in WAITING:
        return refuse('gone', GONE)
    say = data.get('say')
    obj = permanent(game, ask['card']['id'])
    if obj is None:
        return refuse('gone', 'A carta já saiu do campo.')
    nick = gp.player.nickname
    if say == 'cancel':
        if ask['from'] != gp.seat_position:
            return refuse('not_yours', 'Só quem pediu pode retirar o pedido.')
        set_status(game.id, ask['id'], 'cancelled')
        log_line(game, gp, '%s retirou o pedido sobre %s' % (nick, ask['card']['name']))
        return {'success': True, 'status': 'cancelled'}
    if obj.controller_id != gp.id:
        return refuse('not_yours', 'Só quem controla a carta responde.')
    if say == 'hold':
        if ask['status'] == 'open':
            set_status(game.id, ask['id'], 'hold')
            log_line(game, gp, '%s tem resposta para %s' % (nick, ask['src']['name']))
        return {'success': True, 'status': 'hold'}
    if say == 'refuse':
        reason = _c().clean_text(data.get('reason'), 60)
        set_status(game.id, ask['id'], 'refused', said=reason)
        log_line(game, gp, '%s não aplicou %s em %s%s' % (nick, ask['src']['name'], ask['card']['name'], ': ' + reason if reason else ''))
        return {'success': True, 'status': 'refused'}
    return refuse('bad', 'Resposta desconhecida.')


def ask_apply(consumer, data, game, gp):
    from game.models import GamePlayer
    from . import exilio
    ask = find_ask(game, data)
    if ask is None or ask.get('status') not in WAITING:
        return refuse('gone', GONE)
    obj = permanent(game, ask['card']['id'])
    if obj is None:
        return refuse('gone', 'A carta já saiu do campo.')
    if obj.controller_id != gp.id:
        return refuse('not_yours', 'Só quem controla a carta aplica.')
    asker = GamePlayer.objects.select_related('player').filter(game=game, seat_position=ask['from']).first()
    if asker is None:
        return refuse('gone', GONE)
    dies = data.get('dies') if isinstance(data.get('dies'), bool) else None
    with bots_watching(game):
        said = apply_ask(game, gp, obj, ask, asker, command=data.get('command') is True,
                         riders=data.get('riders') is not False, dies=dies)
        exilio.after_ask(game, ask, obj.id, gp)       # MESA: "ate esta carta sair do campo" volta sozinha
        set_status(game.id, ask['id'], 'done', said=said)
    result = {'success': True, 'status': 'done', 'said': said}
    if ask['op'] == 'shuffle':
        result['barrier'] = True       # biblioteca embaralhada: dali para tras nao se volta
    return result


HANDLERS = {'ask_options': ask_options, 'ask_send': ask_send, 'ask_reply': ask_reply, 'ask_apply': ask_apply}


# ---------------------------------------------------------------- estado, desfazer
def state(game, table, players, objects, cards, seat_of, on_field):
    """O que a mesa inteira ve. Pedido de carta que saiu do campo some; o de carta que trocou de dono muda de mao."""
    try:
        return _state(game, table, players, objects, cards, seat_of, on_field)
    except Exception:
        log.exception('pedidos: falha ao montar o estado da partida %s', game.id)
        return {}


def _state(game, table, players, objects, cards, seat_of, on_field):
    from engine.assist import board
    out, by_id = {}, {}
    can = {}
    for obj in objects:
        if obj.zone != 'battlefield':
            continue
        by_id[str(obj.id)] = obj
        if obj.is_face_down:
            continue
        info = board.face(obj, cards.get(obj.card_id) if obj.card_id else None)
        text = info['text'] or ''
        aim = bool(P_aims(info['name'], info['type_line'] or '', text))
        wipe = bool(P_sweeps(info['name'], info['type_line'] or '', text))
        if aim or wipe:
            can[str(obj.id)] = ('a' if aim else '') + ('w' if wipe else '')
    if can:
        out['ped_can'] = can
    shown = []
    for ask in rows(table, 'asks'):
        obj = by_id.get((ask.get('card') or {}).get('id'))
        waiting = ask.get('status') in WAITING
        if waiting and obj is None or not waiting and ask.get('turn') != game.turn_number:
            continue
        row = dict(ask)
        if waiting:
            row['to'] = seat_of.get(obj.controller_id)
            row['commander'] = bool(obj.is_commander) and not game.is_limited
            if row['to'] == row['from']:
                continue          # quem pediu ja controla a carta
            if obj.is_face_down:
                row['card'] = {'id': str(obj.id), 'name': _c().public_name(obj)}
        shown.append(row)
    if shown:
        out['asks'] = shown
    alive = {player['seat_position'] for player in players if player.get('is_alive')}
    wipes = W.shown(game, table, by_id, seat_of, alive)
    if wipes:
        out['wipes'] = wipes
    taxes, quiet = X.shown(game, table, alive)
    if taxes:
        out['taxes'] = taxes
    if quiet:
        out['tax_quiet'] = quiet
    return out


def after_undo(game, current):
    """O desfazer devolve a mesa; pedido que ja tinha sido recusado ou retirado continua fechado."""
    old, now = bucket(game.table_state), bucket(current)
    closed = set(now.get('closed') or [])
    if old == now or not (closed or old.get('tax') or old.get('quiet') or now.get('quiet')):
        return
    status = {ask.get('id'): ask for ask in rows(current, 'asks')}
    asks = []
    for ask in rows(game.table_state, 'asks'):
        if ask.get('id') in closed and ask.get('status') in WAITING:
            ask = status.get(ask['id']) or dict(ask, status='cancelled')
        asks.append(ask)
    old['asks'] = asks
    W.after_undo(old, now, closed)
    X.after_undo(old, now, closed)
    old['closed'] = list(now.get('closed') or [])
    game.table_state = {**(game.table_state or {}), KEY: old}
    game.save(update_fields=['table_state'])


# O limpa-mesa e o imposto entram pela mesma porta (realtime/consumers.py so conhece este modulo)
from . import imposto as X, limpa_mesa as W   # noqa: E402

ACTIONS = ACTIONS | W.ACTIONS | X.ACTIONS
UNDO = {**UNDO, **W.UNDO, **X.UNDO}
watch = X.watch
without_settled = X.without_settled
