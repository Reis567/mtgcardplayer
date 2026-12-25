"""BOT: os gatilhos das permanentes dos bots.

O bot aplica sozinho o gatilho de uma permanente DELE quando as duas metades sao certas:

    o acontecimento   e reconhecido pela condicao inteira da linha (engine.assist.triggers.read_triggers,
                      o mesmo leitor dos lembretes da mesa) e e algo que a mesa enxerga: etapa do turno,
                      permanente que entra ou sai, criatura que morre ou ataca, magica conjurada, carta
                      comprada, vida ganha. Dano de combate a um jogador e "e causado dano a ~" a mesa nao
                      ve, mas o combate do bot ve (fight.settle): essas condicoes sao lidas aqui;
    o efeito          e lido INTEIRO pelos padroes de cards.py (parse_sentences) e aplicado pelo mesmo
                      aplicador das magicas (effects.Applier), com as escolhas vindas do cerebro do nivel.

Qualquer duvida (frase a mais, condicao que a mesa nao confere, "it" que nao se sabe quem e) e o
gatilho NAO e aplicado: sai uma linha no registro, em nome do bot, dizendo qual gatilho de qual carta
ficou para o humano aplicar. Aplicar errado e pior do que nao aplicar.

Como os acontecimentos sao percebidos: um retrato da mesa antes (Watch) comparado com a mesa depois
(quem entrou, quem saiu e para onde, quantas compras, quem ganhou vida), mais os acontecimentos que so
quem fez a jogada conhece (etapa, magica conjurada, ataque, dano de combate). Assim o gatilho vale
para qualquer jeito de a coisa acontecer (carta jogada, ficha criada, criatura reanimada, morte no
combate ou por remocao), sem um aviso em cada efeito.

Laco (gatilho que dispara gatilho): no maximo MAX_ROUNDS rodadas por acontecimento, MAX_PER_TRIGGER
vezes o mesmo gatilho da mesma permanente por turno e MAX_PER_TURN gatilhos por turno na partida.

Pausa: com os bots pausados nada e aplicado. O gatilho resolvido dentro da jogada de um humano
(`inner`) volta junto com o desfazer dele, como as outras jogadas do bot fora da vez.
"""
import logging
import re
import threading
import time
from dataclasses import dataclass, replace
from functools import lru_cache

from engine.assist import triggers as T
from engine.assist.reader import front_types, lines as oracle_lines

from . import cards as C
from . import seats as S
from .view import bot_state

log = logging.getLogger('engine.bot')

MAX_ROUNDS = 6           # rodadas de "gatilho que dispara gatilho" por acontecimento
MAX_PER_TRIGGER = 12     # vezes que o mesmo gatilho da mesma permanente resolve num turno
MAX_PER_TURN = 60        # gatilhos resolvidos num turno, na partida toda
STALE_SECONDS = 20.0     # retrato esquecido aberto (erro no meio de uma jogada): nao vale mais

# Acontecimentos que so o combate do bot enxerga (nomes proprios; o resto vem de engine.assist.triggers)
COMBAT_DAMAGE = 'combat_damage'            # a propria criatura causa dano de combate a um jogador
COMBAT_DAMAGE_ANY = 'combat_damage_any'    # uma criatura que o bot controla causa
COMBAT_DAMAGE_HOST = 'combat_damage_host'  # a criatura equipada / encantada causa
DEALT_DAMAGE = 'dealt_damage'              # e causado dano a propria criatura (so o de combate e visto)
_OWN_EVENTS = (COMBAT_DAMAGE, COMBAT_DAMAGE_ANY, COMBAT_DAMAGE_HOST, DEALT_DAMAGE)
_OWN_RULES = (
    (re.compile(r'^Whenever ~ deals (?:combat )?damage to (?:a player|an opponent), '), COMBAT_DAMAGE, False),
    (re.compile(r'^Whenever a creature you control deals combat damage to (?:a player|an opponent), '),
     COMBAT_DAMAGE_ANY, False),
    (re.compile(r'^Whenever one or more creatures you control deal combat damage to (?:a player|an opponent), '),
     COMBAT_DAMAGE_ANY, True),
    (re.compile(r'^Whenever (?:equipped|enchanted) creature deals combat damage to (?:a player|an opponent), '),
     COMBAT_DAMAGE_HOST, False),
    (re.compile(r'^Whenever ~ is dealt damage, '), DEALT_DAMAGE, False),
)
# Os acontecimentos de engine.assist.triggers que este modulo sabe perceber. Nome novo que a frente dos
# assistentes acrescentar fica de fora ate ser tratado aqui (nunca e aplicado por engano).
_KNOWN_EVENTS = frozenset([
    T.PHASE, T.ENTERS_SELF, T.ENTERS, T.CAST, T.DRAW, T.ATTACKS_SELF, T.ATTACKS, T.ATTACKED, T.ATTACHED_ATTACKS,
    T.ATTACHED_DIES, T.DIES_SELF, T.DIES, T.LEAVES_SELF, T.GRAVE_SELF, T.GAIN_LIFE])
# "put a +1/+1 counter on it": nestes acontecimentos "it" e a propria permanente...
_IT_SELF = frozenset([T.ENTERS_SELF, T.ATTACKS_SELF, T.PHASE, T.GAIN_LIFE, T.DRAW, COMBAT_DAMAGE, DEALT_DAMAGE])
# ...e nestes e a carta do acontecimento (a que entrou, a que atacou, a que causou o dano)
_IT_SUBJECT = frozenset([T.ENTERS, T.ATTACKS, COMBAT_DAMAGE_ANY])
_ON_IT = re.compile(r'\bon it$', re.I)
_MAY = re.compile(r'^you may (.+)$', re.I)
_PLAIN_ETB = re.compile(r'^When ~ enters(?: the battlefield)?, ')
_ONCE_A_TURN = re.compile(r'^This ability triggers only once (?:each|per) turn$', re.I)
# A parte da condicao que read_triggers marca como "a mesa nao confere" e o bot confere pela carta do acontecimento
_QUALIFIER = re.compile(r' with (power|toughness) (\d+) or (greater|less) (?:enters|attacks)$')

PHASE_REASON = {'upkeep': 'manutenção', 'draw': 'etapa de compra', 'main1': 'fase principal',
                'combat_begin': 'início do combate', 'main2': 'segunda fase principal', 'end': 'etapa final'}


@dataclass(frozen=True)
class Ready:
    """Um gatilho de uma face, com o efeito ja lido (ou o motivo de nao ter sido)."""
    trigger: object           # engine.assist.triggers.Trigger (os proprios daqui usam a mesma classe)
    effects: tuple = ()       # cards.Effect; vazio = o bot nao aplica
    optional: bool = False    # "you may": o cerebro decide
    it: str = ''              # '' | 'self' | 'subject': em quem cai o "put a counter on it"
    plain_etb: bool = False   # "When ~ enters, ...": na carta conjurada quem aplica e turn.entered
    why: str = ''             # por que nao aplica (vazio quando aplica)
    turn_limit: int = 0       # "This ability triggers only once each turn" -> 1
    qualifier: tuple = ()     # ('power', 4, 'greater'): condicao sobre a carta que entrou / atacou


def _own_triggers(name, type_line, text, taken):
    """Gatilhos de dano de combate / dano recebido, que o leitor dos lembretes nao acompanha."""
    found = []
    if any(kind in ('Instant', 'Sorcery') for kind in front_types(type_line)):
        return found
    for line in oracle_lines(text, name):
        if line.index in taken or line.chapters or line.gated or line.level:
            continue
        body = line.body
        if '"' in body.split(', ')[0]:
            continue
        for pattern, event, once in _OWN_RULES:
            match = pattern.match(body)
            if not match:
                continue
            effect_text = body[match.end():].strip()
            found.append(T.Trigger(
                index=1000 + len(found), line=line.index, event=event, text=re.sub(r'\s*\([^()]*\)', '', line.raw).strip(),
                effect_text=effect_text[:1].upper() + effect_text[1:], scope=T.YOU, once=once, word=line.word))
            break
    return found


def _qualifier(trigger):
    """A condicao a mais da linha ("with power 4 or greater"), se for uma que o bot confere; None se nao der."""
    if trigger.event not in (T.ENTERS, T.ATTACKS) or trigger.once:
        return None
    condition = re.sub(r'\s*\([^()]*\)', '', trigger.text).split(', ')[0]
    found = _QUALIFIER.search(condition)
    if not found or condition.count(' with ') != 1:
        return None
    return (found.group(1), int(found.group(2)), found.group(3))


def _read_effect(trigger):
    """(efeitos, opcional, em quem cai o "it", motivo de nao aplicar, limite por turno, condicao a mais)."""
    from .effects import Applier
    qualifier = ()
    if trigger.check:
        qualifier = _qualifier(trigger)
        if qualifier is None:
            return (), False, '', 'a condição tem uma parte que a mesa não confere', 0, ()
    sentences = C._sentences(trigger.effect_text)
    turn_limit = 0
    if len(sentences) > 1 and _ONCE_A_TURN.match(sentences[-1]):
        sentences, turn_limit = sentences[:-1], 1
    if not sentences:
        return (), False, '', 'sem efeito lido', 0, ()
    optional = False
    tries = [sentences]
    may = _MAY.match(sentences[0])
    if may:
        optional = True
        # "you may draw a card" / "you may gain 1 life": a frase sem o "you may", com e sem o sujeito
        tries = [[may.group(1)] + sentences[1:], ['you ' + may.group(1)] + sentences[1:]]
    effects = []
    for sentences in tries:
        effects, unread = C.parse_sentences(sentences)
        if effects and not unread:
            break
        effects = []
    if not effects:
        return (), optional, '', 'efeito que o bot não lê inteiro', 0, ()
    it = ''
    for position, sentence in enumerate(sentences):
        if not _ON_IT.search(sentence):
            continue
        # "it" depois de uma frase com alvo pode ser o alvo: nao se sabe
        if any(re.search(r'\btarget\b', earlier, re.I) for earlier in sentences[:position]):
            return (), optional, '', '"it" que o bot não sabe a quem se refere', 0, ()
        if trigger.event in _IT_SELF:
            it = 'self'
        elif trigger.event in _IT_SUBJECT and not trigger.once:
            it = 'subject'
        else:
            return (), optional, '', '"it" que o bot não sabe a quem se refere', 0, ()
    if any(getattr(Applier, 'do_' + effect.kind, None) is None for effect in effects):
        return (), optional, '', 'efeito que o bot lê, mas não aplica num gatilho', 0, ()
    if it == 'subject' and any(effect.kind in ('sacrifice', 'exile_self', 'shuffle_self') for effect in effects):
        return (), optional, '', 'o efeito mexe em duas cartas diferentes', 0, ()
    if optional:
        effects = [replace(effect, optional=True) for effect in effects]
    return tuple(effects), optional, it, '', turn_limit, qualifier


@lru_cache(maxsize=4096)
def read(name, type_line, text):
    """Os gatilhos de uma face que o bot acompanha: tupla de Ready."""
    try:
        known = [trigger for trigger in T.read_triggers(name, type_line, text) if trigger.event in _KNOWN_EVENTS]
    except Exception:
        log.exception('falha ao ler os gatilhos de %s', name)
        known = []
    own = _own_triggers(name, type_line, text, {trigger.line for trigger in known})
    found = []
    for trigger in known + own:
        effects, optional, it, why, turn_limit, qualifier = _read_effect(trigger)
        cleaned = C.clean_text(trigger.text, name)
        plain = trigger.event == T.ENTERS_SELF and bool(cleaned and _PLAIN_ETB.match(cleaned[0]))
        found.append(Ready(trigger=trigger, effects=effects, optional=optional, it=it, plain_etb=plain, why=why,
                           turn_limit=turn_limit, qualifier=qualifier))
    return tuple(found)


def applied_lines(name, type_line, text):
    """Linhas (como estao na carta) cujos gatilhos o bot aplica sozinho. Para quem avalia a carta."""
    return tuple(dict.fromkeys(ready.trigger.text for ready in read(name, type_line, text) if ready.effects))


@lru_cache(maxsize=4096)
def _automatic(name, type_line, text):
    by_line = {}
    for ready in read(name, type_line, text):
        by_line.setdefault(ready.trigger.text, []).append(bool(ready.effects))
    return frozenset(line for raw, applied in by_line.items() if all(applied) for line in C.clean_text(raw, name))


def still_unread(info):
    """As linhas de info.unread que o bot NAO aplica mesmo: sem as dos gatilhos que ele resolve sozinho (senao
    a tela mandaria o humano aplicar a mao o que o bot tambem vai aplicar)."""
    if not info.unread or not info.is_permanent:
        return list(info.unread)
    done = _automatic(info.name, info.type_line, info.text)
    return [line for line in info.unread if line not in done]


# ---------------------------------------------------------------- retrato da mesa
_FIELD_COLUMNS = ('id', 'controller_id', 'owner_id', 'card_id', 'is_token', 'is_face_down', 'is_transformed',
                  'token_name', 'token_type', 'token_abilities', 'token_colors')
_local = threading.local()


def _open():
    found = getattr(_local, 'open', None)
    if found is None:
        found = _local.open = {}
    return found


class Watch:
    """O que a mesa tinha num instante: quem estava no campo, a vida de cada um e quantas compras houve."""

    def __init__(self, game_id):
        self.game_id = str(game_id)
        self.handled = set()      # permanentes cujo "When ~ enters" ja foi aplicado por quem as pos em campo
        self.take()

    def take(self):
        from django.db.models import Count
        from game.models import Game, GameAction, GameObject, GamePlayer
        self.at = time.monotonic()
        self.field = {str(row['id']): row for row in GameObject.objects.filter(
            game_id=self.game_id, zone='battlefield').values(*_FIELD_COLUMNS)}
        self.seat_of, self.life = {}, {}
        for player_id, seat, life in GamePlayer.objects.filter(game_id=self.game_id).values_list(
                'id', 'seat_position', 'life'):
            self.seat_of[player_id] = seat
            self.life[seat] = life
        self.draws = {player_id: total for player_id, total in GameAction.objects.filter(
            game_id=self.game_id, action_type='draw').values_list('player_id').annotate(total=Count('id'))}
        table = Game.objects.filter(id=self.game_id).values_list('table_state', flat=True).first() or {}
        links = table.get('attach')
        self.attach = dict(links) if isinstance(links, dict) else {}

    def diff(self):
        """Os acontecimentos entre o retrato guardado e agora. O retrato passa a ser o de agora."""
        from game.models import GameAction, GameObject
        from engine.assist import board
        old_field, old_life, old_draws, old_attach = self.field, self.life, self.draws, self.attach
        self.take()
        events = []
        new_ids = [key for key in self.field if key not in old_field]
        gone_ids = [key for key in old_field if key not in self.field]
        objects = {}
        if new_ids or gone_ids:
            objects = {str(obj.id): obj for obj in GameObject.objects.filter(
                game_id=self.game_id, id__in=new_ids + gone_ids).select_related('card', 'controller')}
        for key in new_ids:
            obj = objects.get(key)
            if obj is None or obj.zone != 'battlefield':
                continue
            info = board.face(obj)
            events.append({'kind': 'enters', 'seat': self.seat_of.get(obj.controller_id), 'id': key,
                           'name': 'uma carta virada para baixo' if obj.is_face_down else info['name'],
                           'thing': board.thing(obj, info)})
        # Ficha que sai do campo deixa de existir: para onde ia (cemiterio ou mao) so o registro sabe
        vanished = [key for key in gone_ids if key not in objects]
        fates = {}
        if vanished:
            for data in GameAction.objects.filter(
                    game_id=self.game_id, action_type='zone_change', data__is_token=True).order_by(
                    '-timestamp').values_list('data', flat=True)[:len(vanished)]:
                if isinstance(data, dict):
                    fates.setdefault(data.get('card') or '', []).append(data.get('to') or '')
        for key in gone_ids:
            row = old_field[key]
            obj = objects.get(key)
            seat = self.seat_of.get(row['controller_id'])
            if obj is None:
                info = {'name': row['token_name'] or 'Ficha', 'type_line': row['token_type'] or '',
                        'text': row['token_abilities'] or '', 'image': '', 'loyalty': '',
                        'colors': row['token_colors'] or '', 'keywords': ''}
                left = fates.get(info['name']) or []
                to = left.pop() if left else ''
            else:
                obj.is_transformed = row['is_transformed']      # a face que estava para cima no campo (nao e gravado)
                info = board.face(obj)
                to = obj.zone
            if row['is_face_down']:
                what, name, gone = dict(board.FACE_DOWN_THING), 'uma carta virada para baixo', None
            else:
                what = T.describe_thing(info['type_line'], is_token=row['is_token'], colors=info['colors'])
                name, gone = info['name'], {'id': key, 'info': info, 'seat': seat}
            base = {'seat': seat, 'id': key, 'name': name, 'thing': what, 'to': to, 'gone': gone,
                    'children': [child for child, host in old_attach.items() if host == key]}
            events.append(dict(base, kind='leaves'))
            if to == 'graveyard' and 'creature' in [item.lower() for item in what['types']]:
                events.append(dict(base, kind='dies'))
        for player_id, total in self.draws.items():
            more = total - old_draws.get(player_id, 0)
            if more > 0 and player_id in self.seat_of:
                events.append({'kind': 'draw', 'seat': self.seat_of[player_id], 'count': more})
        for seat, life in self.life.items():
            if seat in old_life and life > old_life[seat]:
                events.append({'kind': 'gain_life', 'seat': seat, 'amount': life - old_life[seat]})
        return events


def open_watch(game_id):
    """Abre o retrato da partida para a jogada que vai comecar. Devolve o retrato, ou None se ja havia um
    aberto (jogada por dentro de outra: quem abriu primeiro e quem fecha). Sempre com close_watch num finally."""
    key = str(game_id)
    opened = _open()
    current = opened.get(key)
    if current is not None and time.monotonic() - current.at < STALE_SECONDS:
        return None
    try:
        watch = Watch(key)
    except Exception:
        log.exception('gatilhos: falha ao tirar o retrato da partida %s', key)
        opened.pop(key, None)
        return None
    opened[key] = watch
    return watch


def etb_done(game_id, object_id):
    """Quem pos esta permanente em campo ja aplicou o "When ~ enters" dela (effects.Applier.arrive,
    turn.play_land): o gatilho nao resolve de novo."""
    watch = _open().get(str(game_id))
    if watch is not None:
        watch.handled.add(str(object_id))


def close_watch(watch):
    if watch is not None:
        opened = _open()
        if opened.get(watch.game_id) is watch:
            opened.pop(watch.game_id, None)


def flush(game_id, events=(), rng=None, inner=False, cast_ids=()):
    """Resolve os gatilhos do que aconteceu desde o ultimo retrato, mais os acontecimentos avisados.

    cast_ids: permanentes que o proprio bot acabou de conjurar (o "When ~ enters" delas e de turn.entered).
    Devolve quantos gatilhos foram aplicados. Nunca levanta erro: gatilho com problema fica no registro
    do servidor e a jogada segue."""
    try:
        return _flush(str(game_id), list(events), rng, inner, frozenset(str(item) for item in cast_ids))
    except Exception:
        log.exception('gatilhos: falha na partida %s', game_id)
        return 0


def cast_now(game_id, event):
    """Resolve so os gatilhos de uma magica que o humano acabou de conjurar, sem olhar o que mais mudou na mesa
    (a carta que "entrou" ainda pode ser anulada): o resto e do flush que vem depois."""
    try:
        return resolve(str(game_id), [event], inner=True)
    except Exception:
        log.exception('gatilhos: falha na partida %s', game_id)
        return 0


def _flush(key, pending, rng, inner, cast_ids):
    watch = _open().get(key)
    if watch is None:
        watch = Watch(key)          # ninguem abriu retrato: valem so os avisados (e o que eles encadearem)
    else:
        pending = watch.diff() + pending
    total = 0
    for round_number in range(MAX_ROUNDS):
        if not pending:
            break
        handled, watch.handled = frozenset(watch.handled), set()
        done = resolve(key, pending, rng, inner, handled | cast_ids if round_number == 0 else handled)
        total += done
        if not done:
            break
        pending = watch.diff()
    return total


# ---------------------------------------------------------------- quem dispara
def _own_match(trigger, event, perm):
    kind = event['kind']
    if trigger.event == DEALT_DAMAGE:
        return kind == DEALT_DAMAGE and str(event.get('id')) == perm['id']
    if kind != COMBAT_DAMAGE:
        return False
    if trigger.event == COMBAT_DAMAGE:
        return str(event.get('id')) == perm['id']
    if trigger.event == COMBAT_DAMAGE_ANY:
        return event.get('seat') == perm['seat']
    return perm.get('host') is not None and str(perm['host']) == str(event.get('id'))


def matches(ready, event, perm):
    trigger = ready.trigger
    if trigger.event in _OWN_EVENTS:
        return _own_match(trigger, event, perm)
    if event['kind'] in (COMBAT_DAMAGE, DEALT_DAMAGE):
        return False
    return T.match(trigger, event, perm)


def reason(trigger, event, perm, nick_of):
    """Por que o gatilho disparou, em portugues, para a linha do registro."""
    kind = event['kind']
    mine = event.get('seat') == perm['seat']
    who = '' if mine else '%s ' % nick_of(event.get('seat'))
    name = event.get('name') or ''
    is_self = str(event.get('id')) == perm['id']
    if kind == T.PHASE:
        label = PHASE_REASON.get(event.get('phase'), 'etapa')
        return label if event.get('active') == perm['seat'] else '%s de %s' % (label, nick_of(event.get('active')))
    if kind == 'enters':
        return 'entrou no campo' if is_self else 'entrou %s' % name
    if kind == 'dies':
        return 'morreu' if is_self else 'morreu %s' % name
    if kind == 'leaves':
        return 'saiu do campo' if is_self else 'saiu do campo %s' % name
    if kind == 'attacks':
        return 'atacou' if is_self else '%s atacou' % name
    if kind == 'cast':
        return '%sconjurou %s' % (who, name)
    if kind == 'draw':
        return '%scomprou carta' % who
    if kind == 'gain_life':
        return 'ganhou vida'
    if kind == COMBAT_DAMAGE:
        return 'dano de combate em %s' % nick_of(event.get('defender'))
    if kind == DEALT_DAMAGE:
        return 'recebeu dano'
    return 'gatilho'


def resolve(game_id, events, rng=None, inner=False, cast_ids=frozenset()):
    """Aplica os gatilhos que estes acontecimentos disparam nas permanentes dos bots. Devolve quantos aplicou."""
    from game.models import Game
    from engine.assist import board
    from .actor import Actor
    from .brains import brain_for
    from .effects import Applier, fresh
    from realtime.imposto import is_tax   # PEDIDOS

    game = Game.objects.filter(id=game_id).first()
    if game is None or game.status == 'finished' or not events:
        return 0
    state = bot_state(game.table_state)
    seat_states = state.get('seats') or {}
    if not seat_states or state.get('paused'):
        return 0
    players = {gp.seat_position: gp for gp in game.players.select_related('player').all()}
    bots = {seat for seat, gp in players.items() if str(seat) in seat_states and gp.is_alive}
    if not bots:
        return 0
    humans = any(str(seat) not in seat_states and gp.is_alive for seat, gp in players.items())

    def nick_of(seat):
        gp = players.get(seat)
        return gp.player.nickname if gp is not None else 'outro jogador'

    links = (game.table_state or {}).get('attach')
    links = links if isinstance(links, dict) else {}
    candidates = []
    for obj, info, seat in board.field(game, bots):
        candidates.append(({'id': str(obj.id), 'seat': seat, 'host': links.get(str(obj.id))}, info, False))
    hosted = {}
    seen_gone = set()
    for event in events:
        for child in event.get('children') or ():
            hosted[str(child)] = event.get('id')
        gone = event.get('gone')
        if gone and gone['seat'] in bots and gone['id'] not in seen_gone:
            seen_gone.add(gone['id'])
            candidates.append(({'id': str(gone['id']), 'seat': gone['seat'], 'host': None}, gone['info'], True))
    for perm, _, _ in candidates:
        if perm['host'] is None and perm['id'] in hosted:
            perm['host'] = hosted[perm['id']]       # o anexo se solta quando a criatura sai: vale o de antes

    table_now = []

    def qualifies(qualifier, event):
        """A carta do acontecimento cumpre "with power N or greater"? (lida da mesa agora)"""
        if not table_now:
            from .view import read_table
            table_now.append(read_table(game))
        subject = table_now[0].perm(event.get('id'))
        if subject is None or not subject.is_creature or qualifier[0] in subject.unknown:
            return False
        value = subject.power if qualifier[0] == 'power' else subject.toughness
        return value >= qualifier[1] if qualifier[2] == 'greater' else value <= qualifier[1]

    # ---- o que dispara, na ordem dos acontecimentos
    plan = []
    arrived = {str(event.get('id')) for event in events if event['kind'] == 'enters'}
    for perm, info, is_gone in candidates:
        readies = read(info['name'], info['type_line'], info['text'])
        if not readies:
            continue
        for ready in readies:
            hits = []
            for event in events:
                kind = event['kind']
                is_self = str(event.get('id')) == perm['id']
                if is_gone and not is_self and kind not in ('dies', COMBAT_DAMAGE, DEALT_DAMAGE):
                    continue      # quem ja saiu so ve a propria saida, as mortes da mesma leva e o combate em que estava
                if kind == 'cast' and (is_self or perm['id'] in arrived):
                    continue      # "whenever you cast" so vale de quem ja estava no campo quando a magica foi conjurada
                if ready.plain_etb and kind == 'enters' and is_self and perm['id'] in cast_ids:
                    continue      # carta que o bot conjurou: o "When ~ enters" ja foi aplicado (ou avisado) por turn.entered
                if matches(ready, event, perm) and (not ready.qualifier or qualifies(ready.qualifier, event)):
                    hits.append(event)
            if not hits:
                continue
            if ready.trigger.once:
                plan.append((perm, info, ready, hits[0], 1))
            else:
                for event in hits:
                    plan.append((perm, info, ready, event, max(1, int(event.get('count') or 1))))
    if not plan:
        return 0

    saved = state.get('trig') if isinstance(state.get('trig'), dict) and state['trig'].get('turn') == game.turn_number else {}
    counts = dict(saved.get('by') or {})
    total = int(saved.get('total') or 0)
    told = list(saved.get('told') or [])
    capped = bool(saved.get('capped'))
    applied = 0
    left = {}          # (assento, motivo) -> gatilhos que ficaram para o humano
    for perm, info, ready, event, times in plan:
        key = '%s:%d' % (perm['id'], ready.trigger.index)
        if not ready.effects:
            if humans and is_tax(ready.trigger):
                continue          # PEDIDOS: "a menos que pague": a propria mesa pergunta a quem jogou (realtime/imposto.py)
            if humans and key not in told:
                told.append(key)
                left.setdefault((perm['seat'], reason(ready.trigger, event, perm, nick_of)), []).append((perm, info, ready))
            continue
        gp = players[perm['seat']]
        level = (seat_states.get(str(perm['seat'])) or {}).get('level') or gp.player.bot_level or 'medio'
        for _ in range(times):
            if ready.turn_limit and counts.get(key, 0) >= ready.turn_limit:
                break             # "this ability triggers only once each turn"
            if total >= MAX_PER_TURN or counts.get(key, 0) >= MAX_PER_TRIGGER:
                if not capped:
                    capped = True
                    Actor(game_id, gp).say(
                        '%s: gatilhos demais neste turno (%s). O bot parou de aplicar: confira o que faltou.' % (
                            gp.player.nickname, info['name']), 'manual',
                        {'bot': True, 'seat': perm['seat'], 'card': info['name'], 'image': info['image'],
                         'card_id': perm['id'], 'marks': [],
                         'todo': [('%s: %s — %s' % (gp.player.nickname, info['name'], ready.trigger.text))[:400]],
                         'trigger': {'applied': False, 'capped': True}}, inner=inner)
                break
            if Game.objects.filter(id=game_id, status='finished').exists():
                break
            actor = Actor(game_id, gp)
            brain = brain_for(level, rng)
            if ready.optional and not brain.wants_may(fresh(game_id, perm['seat']), ready.effects):
                break
            applier = Applier(game_id, actor, brain, info['name'], inner=inner)
            applier.self_id = str(event.get('id')) if ready.it == 'subject' else perm['id']
            applier.run(ready.effects, spell=False)
            counts[key] = counts.get(key, 0) + 1
            total += 1
            if not applier.parts:
                continue          # nada a fazer (sem alvo): nao vira linha
            applied += 1
            actor.say('%s: gatilho de %s (%s): %s' % (
                actor.nick, info['name'], reason(ready.trigger, event, perm, nick_of), '; '.join(applier.parts)),
                'manual', {'bot': True, 'seat': perm['seat'], 'card': info['name'], 'image': info['image'],
                           'card_id': perm['id'], 'marks': applier.marks, 'todo': applier.todo,
                           'trigger': {'applied': True, 'event': event['kind'], 'text': ready.trigger.text}},
                inner=inner)
    for (seat, why), items in left.items():
        gp = players[seat]
        names = list(dict.fromkeys(info['name'] for _, info, _ in items))
        first = items[0][1]
        text = '%s: %s para você aplicar (%s): %s' % (
            gp.player.nickname, 'gatilho' if len(items) == 1 else '%d gatilhos' % len(items), why,
            ', '.join(names[:6]) + ('...' if len(names) > 6 else ''))
        Actor(game_id, gp).say(text, 'manual', {
            'bot': True, 'seat': seat, 'card': first['name'], 'image': first['image'],
            'card_id': items[0][0]['id'], 'marks': [],
            # uma frase por coisa a fazer, comecando por quem faz (o bot dono do gatilho): a tela poe em "A fazer"
            'todo': [('%s: %s — %s' % (gp.player.nickname, info['name'], ready.trigger.text))[:400]
                     for _, info, ready in items[:8]],
            'trigger': {'applied': False}}, inner=inner)

    def remember(saved_state):
        saved_state['trig'] = {'turn': game.turn_number, 'by': counts, 'total': total, 'told': told[-200:],
                               'capped': capped}
    S.change(game_id, remember)
    return applied


# ---------------------------------------------------------------- avisos de quem faz a jogada
def thing_of(perm):
    """Uma carta lida por view.py, no formato que os filtros dos gatilhos entendem."""
    if perm.face_down:
        return {'types': ('Creature',), 'subtypes': (), 'is_token': False, 'colors': ''}
    return T.describe_thing(perm.info.type_line, is_token=perm.is_token, colors=perm.colors)


def _notes(turn):
    return turn.__dict__.setdefault('_trigger_notes', {'events': [], 'cast': []})


def note_cast(turn, card):
    """O bot da vez conjurou esta carta (turn.execute): vale para "whenever you cast" e "an opponent casts"."""
    notes = _notes(turn)
    notes['events'].append({'kind': 'cast', 'seat': turn.seat, 'id': card.id, 'name': card.name, 'thing': thing_of(card)})
    notes['cast'].append(card.id)


def phase(turn, name):
    """Comeco de uma etapa do turno do bot da vez. Cada etapa dispara uma vez por turno."""
    saved = turn.me.get('phases')
    done = list(saved.get('done') or []) if isinstance(saved, dict) and saved.get('turn') == turn.game.turn_number else []
    if name in done:
        return 0
    turn.save(phases={'turn': turn.game.turn_number, 'done': done + [name]})
    turn.flush()
    return flush(turn.game.id, [{'kind': T.PHASE, 'phase': name, 'active': turn.seat}], rng=turn.rng)


def after_step(turn):
    """Fim de um passo do bot da vez: resolve o que o passo fez acontecer."""
    notes = turn.__dict__.pop('_trigger_notes', None) or {'events': [], 'cast': []}
    events = list(notes['events'])
    try:
        from game.models import Game
        now = Game.objects.filter(id=turn.game.id).values_list('active_player_seat', 'status', 'table_state').first()
        if now is not None and now[1] != 'finished' and now[0] != turn.seat:
            seats = bot_state(now[2]).get('seats') or {}
            if str(now[0]) not in seats:
                # A vez passou para o humano: a manutencao dele comeca agora ("at the beginning of each upkeep")
                events.append({'kind': T.PHASE, 'phase': 'upkeep', 'active': now[0]})
    except Exception:
        log.exception('gatilhos: falha ao ver de quem e a vez na partida %s', turn.game.id)
    return flush(turn.game.id, events, rng=turn.rng, cast_ids=notes['cast'])


def attack(turn, target_seat, attackers):
    """O bot declarou o ataque: resolve os gatilhos de ataque e devolve os atacantes como estao agora
    (o bonus, o marcador ou a ficha que o gatilho deu ja entram na conta do combate)."""
    events = [{'kind': 'attacks', 'seat': turn.seat, 'id': perm.id, 'name': perm.name, 'thing': thing_of(perm),
               'defender': target_seat} for perm in attackers]
    if not flush(turn.game.id, events, rng=turn.rng):
        return attackers
    from game.models import Game
    from .view import read_table
    view = read_table(Game.objects.get(id=turn.game.id), me=turn.seat)
    again = [view.perm(perm.id) for perm in attackers]
    return [perm for perm in again if perm is not None and perm.is_creature and perm.seat == turn.seat]


def combat(game_id, attacker_seat, defender_seat, attackers, outcome, rng=None, inner=False):
    """Depois de um combate resolvido: dano de combate a um jogador, dano recebido e (pelo retrato) mortes e
    vida ganha."""
    events = []
    for unit in attackers:
        amount = outcome.unblocked.get(unit.id, 0)
        if amount > 0:
            events.append({'kind': COMBAT_DAMAGE, 'seat': unit.seat, 'id': unit.id, 'name': unit.name,
                           'defender': defender_seat, 'amount': amount})
    for unit_id, amount in outcome.damage.items():
        if amount > 0:
            events.append({'kind': DEALT_DAMAGE, 'id': unit_id, 'amount': amount})
    return flush(game_id, events, rng=rng, inner=inner)


def human_phase(game_id, phase_name, seat, inner=True):
    """Etapa do turno de um humano que a mesa sabe quando acontece (a etapa final, quando ele passa a vez)."""
    return flush(game_id, [{'kind': T.PHASE, 'phase': phase_name, 'active': seat}], inner=inner)


__all__ = ['read', 'applied_lines', 'still_unread', 'etb_done', 'Watch', 'open_watch', 'close_watch', 'flush', 'resolve', 'note_cast', 'phase',
           'after_step', 'attack', 'combat', 'human_phase', 'thing_of', 'matches', 'MAX_ROUNDS', 'MAX_PER_TRIGGER',
           'MAX_PER_TURN']
