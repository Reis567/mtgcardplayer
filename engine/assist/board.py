"""ASSISTENTES: liga os modulos de habilidades, gatilhos e marcadores a partida gravada.

Como table.py faz para o Auto-Pay, este arquivo LE a partida do banco e entrega dados prontos.
Nao grava nada: quem aplica o que o jogador confirmou, e quem guarda os lembretes, e o consumer
(bloco ASSISTENTES de realtime/consumers.py), pelas mesmas acoes que o jogador usaria a mao.

Tres partes:
    flags / hints        que modulos cada assento ligou; quantas habilidades e sugestoes cada carta tem
    ability_context      tudo o que a previa de uma habilidade precisa (fontes, reserva, vida...)
    before / after       o que uma jogada fez de interessante para os lembretes (entrou, morreu,
                         conjurou, comprou, atacou, virou o turno) e os lembretes que isso gera
"""
import hashlib
import json
import re
import time
import uuid

from . import abilities as A
from . import aims as AIM
from . import counters as K
from . import effects as E
from . import triggers as T
from .reader import front_types, lines as LINES, subtypes
from .table import SICK_WARN, TOKEN_WARN, _recent_arrivals, gather

MODULES = ('abilities', 'triggers', 'counters')
FLAGS_SECONDS = 30
REMINDERS_KEPT = 40
AIMS_KEPT = 150       # cartas na lista de alvos de um efeito
DONE_KEPT = 120
PHASES = ('upkeep', 'draw', 'main1', 'combat_begin', 'main2', 'end')
PHASE_NAMES = {
    'upkeep': 'Manutenção', 'draw': 'Etapa de compra', 'main1': 'Fase principal',
    'combat_begin': 'Início do combate', 'main2': 'Segunda fase principal', 'end': 'Etapa final',
}
FACE_DOWN_THING = {'types': ('Creature',), 'subtypes': (), 'is_token': False, 'colors': ''}

# Que modulos cada assento ligou, por partida. A preferencia mora no perfil; reler o perfil de
# todos a cada jogada seria uma consulta a mais em toda jogada da mesa, entao a resposta vale
# por alguns segundos (e e esquecida na hora quando alguem liga ou desliga um modulo).
_flags = {}


def forget_flags(game_id=None):
    if game_id is None:
        _flags.clear()
    else:
        _flags.pop(str(game_id), None)


def flags(game_id, fresh=False):
    """{assento: {'abilities': bool, 'triggers': bool, 'counters': bool, 'nick': apelido}}"""
    from game.models import GamePlayer
    from . import is_enabled
    key = str(game_id)
    saved = _flags.get(key)
    now = time.monotonic()
    if saved and not fresh and now - saved[0] < FLAGS_SECONDS:
        return saved[1]
    out = {}
    seated = list(GamePlayer.objects.filter(game_id=game_id).values_list(
        'seat_position', 'player__nickname', 'player__assist', 'player__is_bot'))
    with_bots = any(is_bot for _, _, _, is_bot in seated)      # contra a maquina, habilidades e gatilhos ja vem ligados
    for seat, nick, raw, is_bot in seated:
        # Bot nao tem tela: nunca recebe lembrete, sugestao nem previa, mesmo que o perfil dele diga outra coisa
        out[seat] = {module: (not is_bot) and is_enabled(raw, module, with_bots) for module in MODULES}
        out[seat]['nick'] = nick
        out[seat]['bot'] = bool(is_bot)
    if len(_flags) > 300:
        _flags.clear()
    _flags[key] = (now, out)
    return out


def any_on(seat_flags, *modules):
    return any(item.get(module) for item in seat_flags.values() for module in (modules or MODULES))


def carried_from(seat_flags, old_active):
    """O turno que acabou de passar era de um bot? Devolve o apelido dele (ou None).

    Na partida contra a maquina a vez do bot dura segundos: o que disparou nela para o humano
    nao pode vencer junto com o turno, senao ele nunca chega a ver. Esses lembretes seguem para
    o turno seguinte, marcados com o nome de quem estava na vez."""
    mine = seat_flags.get(old_active) if old_active is not None else None
    return (mine.get('nick') or 'bot') if mine and mine.get('bot') else None


# ---------------------------------------------------------------- a carta no campo
def face(obj, card=None):
    """A face que esta para cima: nome, tipo, texto, imagem e lealdade impressa."""
    card = card if card is not None else (obj.card if obj.card_id else None)
    if obj.is_token and card is None:
        return {'name': obj.token_name or 'Ficha', 'type_line': obj.token_type or '', 'text': obj.token_abilities or '',
                'image': '', 'loyalty': '', 'colors': obj.token_colors or '', 'keywords': ''}
    if card is None:
        return {'name': 'Carta', 'type_line': '', 'text': '', 'image': '', 'loyalty': '', 'colors': '', 'keywords': ''}
    two = card.is_double_faced()
    if obj.is_transformed and two and card.back_face_name:
        return {'name': card.back_face_name, 'type_line': card.back_face_type_line or '',
                'text': card.back_face_oracle_text or '', 'image': card.back_face_image_small or card.image_small or '',
                'loyalty': card.back_face_loyalty or '', 'colors': card.colors or '', 'keywords': ''}
    return {'name': card.name.split(' // ')[0] if two or ' // ' in card.name else card.name,
            'type_line': (card.type_line or '').split(' // ')[0], 'text': card.oracle_text or '',
            'image': card.image_small or '', 'loyalty': card.loyalty or '', 'colors': card.colors or '',
            'keywords': card.keywords or ''}


def thing(obj, info):
    if obj.is_face_down:
        return dict(FACE_DOWN_THING)
    return T.describe_thing(info['type_line'], is_token=obj.is_token, colors=info['colors'], commander=obj.is_commander)


def hints(objects, cards, seat_of, seat_flags):
    """{id da carta: {'a': habilidades ativadas no menu, 'c': sugestoes de marcador}} para o campo de
    quem ligou os modulos. O texto e publico, entao isto pode ir para a mesa inteira."""
    out = {}
    for obj in objects:
        if obj.zone != 'battlefield' or obj.is_face_down:
            continue
        mine = seat_flags.get(seat_of.get(obj.controller_id)) or {}
        if not (mine.get('abilities') or mine.get('counters')):
            continue
        info = face(obj, cards.get(obj.card_id) if obj.card_id else None)
        entry = {}
        if mine.get('abilities'):
            count = len(A.listed(A.read_abilities(info['name'], info['type_line'], info['text'])))
            if count:
                entry['a'] = count
        if mine.get('counters'):
            count = len(counter_options(obj, info))
            if count:
                entry['c'] = count
        if entry:
            out[str(obj.id)] = entry
    return out


# ---------------------------------------------------------------- habilidades
def abilities_of(obj):
    info = face(obj)
    return info, A.listed(A.read_abilities(info['name'], info['type_line'], info['text']))


def ability_rows(obj):
    """Lista para a tela: o que a carta oferece, sem calcular pagamento."""
    info, found = abilities_of(obj)
    rows = []
    for ability in found:
        rows.append({
            'index': ability.index, 'kind': ability.kind, 'word': ability.word, 'gate': ability.gate,
            'cost': shown(ability.cost_text, info['name']), 'effect': shown(ability.effect_text, info['name']),
            'manual': list(ability.manual), 'notes': list(ability.notes),
            'effects': [E.describe(effect) for effect in ability.effects],
        })
    return info, rows


def shown(text, name):
    """Texto com o nome da carta de volta no lugar do ~."""
    return (text or '').replace('~', name or 'esta permanente')


def ability_context(game, game_player, obj, ability):
    """O que a previa de uma habilidade precisa, lido do banco agora. Devolve (perm, found, blocked, rev)."""
    # paid: Signet e terreno de filtro tambem pagam habilidade (build_preview conta o custo de ativacao deles)
    found = gather(game, game_player, paid=True)
    info = face(obj)
    types = front_types(info['type_line'])
    blocked = ''
    for word, label in (('artifact', 'artefatos'), ('creature', 'criaturas')):
        if word in found['no_activate'] and word.capitalize() in types:
            blocked = '%s no campo: habilidades de %s não podem ser ativadas.' % (found['no_activate'][word], label)
            break
    warn = ''
    if 'Creature' in types and (ability.has(A.TAP) or ability.has(A.UNTAP)):
        keywords = [word.strip() for word in (info['keywords'] or '').split(',')]
        if obj.is_token:
            warn = TOKEN_WARN
        elif 'Haste' not in keywords:
            names, uncertain = _recent_arrivals(game, game_player, game.players.count())
            if uncertain or info['name'] in names:
                warn = SICK_WARN
    perm = {'id': str(obj.id), 'name': info['name'], 'image': info['image'], 'tapped': obj.is_tapped,
            'counters': dict(obj.counters or {}), 'loyalty': info['loyalty'], 'warn': warn}
    payload = [found['rev'], str(obj.id), obj.zone, obj.is_tapped, obj.is_transformed, obj.is_face_down,
               str(obj.controller_id), perm['counters'], ability.index, ability.cost_text, blocked]
    rev = hashlib.sha1(json.dumps(payload, sort_keys=True, default=str).encode('utf-8')).hexdigest()[:16]
    return perm, found, blocked, rev


# ---------------------------------------------------------------- marcadores
def counter_options(obj, info=None):
    """Sugestoes de marcador que valem para esta permanente AGORA (para o menu da carta)."""
    info = info or face(obj)
    counters = obj.counters or {}
    out = []
    for item in K.read_counters(info['name'], info['type_line'], info['text'], info['loyalty']):
        have = int(counters.get(item.counter) or 0)
        if item.key == 'lore-in':
            continue   # a entrada da Saga e a mesma sugestao do "proximo capitulo"
        if item.when == K.ENTERS and have:
            continue   # ja entrou com os marcadores dela
        if item.amount < 0 and have <= 0:
            continue
        out.append(item)
    for trigger in T.read_triggers(info['name'], info['type_line'], info['text']):
        if trigger.counters_only:
            for effect in trigger.effects:
                if effect.amount < 0 and int(counters.get(effect.counter) or 0) <= 0:
                    continue
                out.append(K.Suggestion(K.ANYTIME, effect.counter, effect.amount, text=trigger.text,
                                        label=E.describe(effect), key='t%d-%s' % (trigger.index, effect.counter)))
    return out


def counter_rows(obj):
    info = face(obj)
    chapters = K.saga_chapters(info['name'], info['type_line'], info['text'])
    lore = int((obj.counters or {}).get('lore') or 0)
    rows = []
    for item in counter_options(obj, info):
        row = {'key': item.key, 'counter': item.counter, 'amount': item.amount, 'ask': item.ask,
               'label': item.label, 'text': item.text, 'check': item.check,
               'have': int((obj.counters or {}).get(item.counter) or 0),
               'name': E.counter_name(item.counter)}
        if item.saga:
            if lore >= max(chapters or {0: 0}):
                continue   # ultimo capitulo ja foi: nao ha marcador a por
            row['chapter'] = lore + 1
            row['text'] = chapters.get(lore + 1, '')
            row['label'] = 'Saga: capítulo %d' % (lore + 1)
        rows.append(row)
    return info, rows


# ---------------------------------------------------------------- alvos
def end_of_turn(table, turn):
    """{id: {'p', 't', 'kw', 'dmg'}}: o que vale so ate o fim deste turno (dano marcado, bonus). Vence sozinho."""
    saved = table.get('assist_eot') if isinstance(table.get('assist_eot'), dict) else {}
    cards = saved.get('cards')
    return cards if saved.get('turn') == turn and isinstance(cards, dict) else {}


def add_end_of_turn(table, turn, object_id, *, power=0, toughness=0, keywords=(), damage=0):
    """Soma um bonus, palavras ou dano marcado ate o fim do turno. Muda `table`."""
    cards = dict(end_of_turn(table, turn))
    old = cards.get(str(object_id)) or {}
    entry = {'p': int(old.get('p') or 0) + power, 't': int(old.get('t') or 0) + toughness,
             'dmg': min(9999, int(old.get('dmg') or 0) + damage),
             'kw': list(dict.fromkeys(list(old.get('kw') or []) + list(keywords)))[:12]}
    cards[str(object_id)] = {key: value for key, value in entry.items() if value}
    table['assist_eot'] = {'turn': turn, 'cards': cards}
    return cards[str(object_id)]


def shown_end_of_turn(table, turn, objects, cards):
    """end_of_turn das cartas que estao no campo, com `dead` quando o dano marcado ja alcanca a resistencia."""
    saved = end_of_turn(table, turn)
    if not saved:
        return {}
    out = {}
    for obj in objects:
        entry = saved.get(str(obj.id))
        if obj.zone != 'battlefield' or not isinstance(entry, dict):
            continue
        entry = dict(entry)
        if entry.get('dmg'):
            toughness = body_of(obj, entry, cards.get(obj.card_id) if obj.card_id else None)[1]
            if toughness is not None and entry['dmg'] >= toughness:
                entry['dead'] = True
        out[str(obj.id)] = entry
    return out


def body_of(obj, bonus=None, card=None):
    """(poder, resistencia) como estao agora: impressos + marcadores + ate o fim do turno. None no que nao for numero."""
    card = card if card is not None else (obj.card if obj.card_id else None)
    if obj.is_face_down:
        printed = ('2', '2')
    elif card is not None and obj.is_transformed and card.is_double_faced():
        printed = (card.back_face_power, card.back_face_toughness)
    elif card is not None:
        printed = (card.power, card.toughness)
    else:
        printed = (obj.token_power, obj.token_toughness)
    counters = obj.counters or {}
    out = []
    for position, raw in enumerate(printed):
        raw = str(raw if raw is not None else '')
        if not raw.lstrip('-').isdigit():
            out.append(None)
            continue
        total = int(raw)
        for kind, amount in counters.items():
            shape = _SIZE_COUNTER.fullmatch(str(kind))
            if shape:
                total += int(shape.group(position + 1)) * int(amount or 0)
        total += int((bonus or {}).get('pt'[position]) or 0)
        out.append(total)
    return tuple(out)


_SIZE_COUNTER = re.compile(r'([+-]\d)/([+-]\d)')


def _aim_warning(effect, obj, info, mine, unknown, given=()):
    """O que o jogador precisa saber antes de escolher esta carta. '' = nada."""
    if obj.is_face_down:
        return ''
    said = []
    first = [line.split('(')[0] for line in (info['text'] or '').split('\n')]
    words = {word.strip().lower() for word in (info['keywords'] or '').split(',')}
    for line in first:
        # so a linha que e uma lista de palavras-chave ("Flying, hexproof"), nunca texto corrido
        if re.fullmatch(r"[A-Za-z' ,\u2014{}0-9-]+", line.strip()) and len(line) < 80:
            words |= {word.strip().lower().split(' ')[0].split('\u2014')[0] for word in line.split(',')}
    counters = obj.counters or {}
    words |= set(given)       # o que outra carta deu a esta agora (hexproof de um hino, equipamento...)
    if 'shroud' in words:
        said.append('tem manto: não pode ser alvo')
    if not mine and ('hexproof' in words or counters.get('hexproof')):
        said.append('tem resistência a magia: você não pode escolhê-la')
    if not mine and 'ward' in words:
        said.append('tem ward: confira o custo')
    if not mine and 'protection' in words:
        said.append('tem proteção: confira de quê')
    if effect.kind == E.DESTROY and ('indestructible' in words or counters.get('indestructible')):
        said.append('é indestrutível: não é destruída')
    if effect.kind == E.DESTROY and counters.get('shield'):
        said.append('tem marcador de escudo: tire o escudo em vez de destruir')
    if obj.is_commander and effect.kind in (E.DESTROY, E.EXILE, E.BOUNCE):
        said.append('é comandante')
    if unknown:
        said.append('confira o valor: a mesa não sabe calcular')
    return '; '.join(said)


_AWAY = (E.DESTROY, E.EXILE, E.BOUNCE, E.TAP, E.HIT, E.PLAYER_LOSE, E.CONTROL)      # o que costuma ir na carta do outro
_SHIELDS = ('hexproof', 'shroud', 'ward', 'protection', 'indestructible')


def _shields_now(game):
    """{id: palavras} das protecoes que cada permanente tem agora, contando o que outras cartas dao."""
    from engine.bot.view import read_table
    try:
        return {str(perm.id): [word for word in _SHIELDS if perm.has(word)] for perm in read_table(game).field if not perm.face_down}
    except Exception:
        return {}      # sem a conta, vale o que esta escrito na propria carta


def aim_choices(game, game_player, effect, source=None, leaves=False, limit=AIMS_KEPT, ev=None):
    """Cartas que podem ser o alvo de `effect` agora: [{id, name, image, seat, warn}].

    source: a permanente de onde vem o efeito ("another" a tira da lista); leaves: ela sai do campo
    para pagar o custo, entao nao pode ser o alvo; ev: assento de "that player" (sem ele, serve qualquer oponente)."""
    from game.models import Game, GameObject
    aim = AIM.read_aim(effect.aim, that=True)
    if aim is None:
        return []
    given = _shields_now(game) if effect.kind in _AWAY else {}
    found = GameObject.objects.filter(game_id=game.id, zone=aim.zone).select_related('card', 'controller', 'owner')
    if aim.zone == AIM.HAND:
        found = found.filter(owner=game_player)      # a mao dos outros nunca entra numa lista
    table = Game.objects.filter(id=game.id).values_list('table_state', flat=True).first() or {}
    bonus = end_of_turn(table, game.turn_number)
    out = []
    for obj in found.order_by('zone_position', 'id'):
        if source is not None and obj.id == source.id and (aim.other or leaves):
            continue
        if aim.zone != AIM.FIELD and obj.is_token:
            continue
        holder = obj.controller if aim.zone == AIM.FIELD else obj.owner
        mine = holder.id == game_player.id
        if aim.side == AIM.THAT and ev is not None and holder.seat_position != ev:
            continue
        info = face(obj)
        power, toughness = body_of(obj, bonus.get(str(obj.id)))
        # Veiculo tripulado e criatura ate o fim do turno
        crewed = 'creature' in (bonus.get(str(obj.id)) or {}).get('kw', ())
        facts = AIM.make_facts('Creature' if obj.is_face_down else ('Creature ' if crewed else '') + info['type_line'], '' if obj.is_face_down else info['colors'],
                               tapped=obj.is_tapped, token=obj.is_token, commander=obj.is_commander, mine=mine,
                               owned=obj.owner_id == game_player.id, power=power, toughness=toughness,
                               mana_value=0 if obj.is_face_down or not obj.card_id else int(obj.card.cmc or 0))
        if effect.kind == E.BLINK and not (obj.owner_id == game_player.id and not obj.is_token):
            continue     # so a minha carta volta certo para o meu campo; ficha exilada nao volta
        if not AIM.fits(aim, facts):
            continue
        unknown = bool(aim.limit) and facts[aim.limit[0]] is None
        hidden = obj.is_face_down and not mine
        out.append({'id': str(obj.id), 'name': 'Carta virada para baixo' if hidden else info['name'],
                    'image': '' if hidden else info['image'], 'seat': holder.seat_position,
                    'warn': _aim_warning(effect, obj, info, mine, unknown, given.get(str(obj.id), ()))})
    # as que o texto quer costumam ser as dos outros (destruir) ou as minhas (marcador, desvirar)
    away = effect.kind in _AWAY
    out.sort(key=lambda item: ((item['seat'] == game_player.seat_position) == away, item['seat']))
    return out[:limit]


def power_of(game, obj):
    """O poder de agora desta permanente (anexos, hinos, marcadores), ou None."""
    from engine.bot.view import read_table
    perm = read_table(game).perm(obj.id)
    if perm is not None:
        return None if 'power' in perm.unknown else max(0, perm.power)
    return body_of(obj)[0]


def aim_lists(game, game_player, effects, source=None, leaves=False):
    """{posicao do efeito: aim_choices} dos efeitos que pedem uma carta."""
    return {position: aim_choices(game, game_player, effect, source, leaves)
            for position, effect in enumerate(effects) if effect.picks}


def pump_targets(game, game_player, effect, source):
    """Quem recebe um PUMP que nao pede escolha: a propria permanente, a criatura em que ela esta, ou todas."""
    from game.models import Game, GameObject
    if effect.aim and effect.word == 'all':
        ids = [item['id'] for item in aim_choices(game, game_player, effect, source, limit=None)]
    elif source is None:
        return []
    elif effect.word == 'host':
        table = Game.objects.filter(id=game.id).values_list('table_state', flat=True).first() or {}
        links = table.get('attach') if isinstance(table.get('attach'), dict) else {}
        ids = [links.get(str(source.id))]
    else:
        ids = [str(source.id)]
    return list(GameObject.objects.select_related('card').filter(
        game_id=game.id, zone='battlefield', id__in=[item for item in ids if item]))


def measure(game, game_player, per, source=None):
    """Quantos ha agora do que um efeito conta (Effect.per). None: a mesa nao sabe."""
    from game.models import GameObject
    kind, _, what = (per or '').partition(':')
    if kind == 'field':
        return len(aim_choices(game, game_player, E.Effect('count', 1, aim=what), source, limit=None))
    if kind == 'counter':
        if source is None:
            return None
        saved = GameObject.objects.filter(id=source.id, zone='battlefield').values_list('counters', flat=True).first()
        return None if saved is None else int(saved.get(what) or 0)
    if kind == 'power':
        return None if source is None else power_of(game, source)
    if kind == 'hand':
        return GameObject.objects.filter(game_id=game.id, owner=game_player, zone='hand').count()
    if kind == 'grave':
        cards = GameObject.objects.filter(game_id=game.id, owner=game_player, zone='graveyard', is_token=False).select_related('card')
        if not what:
            return cards.count()
        aim = AIM.read_aim('target %s card from your graveyard' % what)
        return None if aim is None else sum(AIM.fits(aim, AIM.make_facts(face(obj)['type_line'])) for obj in cards)
    return None


def count_boosts(game):
    """Efeitos na mesa que mudam a quantidade de marcadores: [(assento, objeto, nome, Boost)]."""
    return [(seat, obj, info['name'], boost) for obj, info, seat in field(game)
            for boost in K.read_boosts(info['name'], info['type_line'], info['text'])]


def token_total(game, seat, amount, described):
    """Quantas fichas `seat` cria de verdade: (quantidade, [quem multiplicou], [quem muda de outro jeito]).

    described: nome e tipo da ficha, para os efeitos que so valem para um tipo dela."""
    words = set(re.findall(r'[a-z]+', described.lower()))
    total, names, others = amount, [], []
    for owner, obj, name, boost in [(owner, obj, info['name'], boost) for obj, info, owner in field(game)
                                    for boost in K.read_token_boosts(info['name'], info['type_line'], info['text'])]:
        if boost.who == 'you' and owner != seat or boost.who == 'opponents' and owner == seat:
            continue
        if boost.kinds and not words & set(boost.kinds):
            continue
        if boost.times:
            total *= boost.times
            names.append(name)
        else:
            others.append(name)
    return total, names, others


def boosted(boosts, by, counter, amount, obj=None, seat=None):
    """Quantos marcadores entram de verdade, e por causa de quem: (quantidade, [nomes], certo?).

    by: assento que poe. obj: a permanente que recebe; ou seat: o jogador que recebe. certo=False: a ordem
    dos efeitos muda a conta e quem escolhe e o jogador; a quantidade volta como estava no texto."""
    hows, names = [], []
    info = face(obj) if obj is not None else None
    for owner, source, name, boost in boosts:
        if boost.counter and boost.counter != counter:
            continue
        if boost.by and (boost.by == 'you') != (owner == by):
            continue
        if obj is not None:
            aim = AIM.read_aim(boost.aim) if boost.aim else None
            if aim is None or aim.other and obj.id == source.id:
                continue
            holder = obj.controller.seat_position
            line = 'Creature' if obj.is_face_down else info['type_line']
            if not AIM.fits(aim, AIM.make_facts(line, '' if obj.is_face_down else info['colors'], mine=holder == owner)):
                continue
        elif not (boost.players == 'any' or boost.players == 'me' and seat == owner):
            continue
        hows.append(boost.how)
        names.append(name)
    if not hows:
        return amount, [], True
    total = K.boosted(amount, hows, bad=counter.startswith('-') or counter in ('poison', 'rad', 'stun'))
    return (amount, names, False) if total is None else (total, names, True)


def ask_reminder(game, seat, asker, obj, said, effect, source_name):
    """Pedido para o dono de uma carta: outro jogador escolheu ela como alvo, e so ele mexe nela."""
    info = face(obj)
    entry = dict(effect.as_dict(), card=str(obj.id), said=said)
    return _reminder('triggers', seat, game.turn_number, obj.id, info, '%s usou %s' % (asker, source_name),
                     '%s escolheu a sua carta como alvo: %s.' % (asker, said), 'ask|%s|%s' % (effect.kind, asker), False,
                     fx=[entry], ask=asker)


def ask_player(game, seat, asker, info, object_id, effect, source_name):
    """Pedido para outro jogador fazer a parte dele de um efeito ("each player draws a card")."""
    own = E.own_part(effect)
    said = E.describe(effect)
    text = said[:1].upper() + said[1:] + '.'       # quem usou o que ja esta no titulo
    made = _reminder('triggers', seat, game.turn_number, object_id, info, '%s usou %s' % (asker, source_name), text,
                     'people|%s|%s' % (effect.word, asker), False, fx=[own.as_dict()], ask=asker)
    made['n'] = effect.amount if effect.word == 'sacrifice' else 1
    return made


def controlled(game, game_player, word, skip=None):
    """Permanentes de face para cima que `game_player` controla e que casam com `word`:
    'creature', 'other creature' (todas menos `skip`) ou um subtipo ('Vampire', 'other Elf')."""
    from game.models import GameObject
    other = word.startswith('other ')
    what = word[6:] if other else word
    out = []
    found = GameObject.objects.filter(game_id=game.id, zone='battlefield', controller=game_player,
                                      is_face_down=False).select_related('card')
    for obj in found.order_by('zone_position', 'id'):
        if other and skip is not None and obj.id == skip.id:
            continue
        info = face(obj)
        if what == 'creature':
            if 'Creature' in front_types(info['type_line']):
                out.append(obj)
        elif what in subtypes(info['type_line']) and 'Creature' in front_types(info['type_line']):
            out.append(obj)
    return out


# ---------------------------------------------------------------- lembretes
def _reminder(module, seat, turn, obj_id, info, title, text, key, stable, **extra):
    """Um lembrete (ou sugestao de marcador) para um assento. Privado de quem recebe."""
    base = '%s|%s|%s' % (module, obj_id, key)
    if stable:
        ident = hashlib.sha1(('%s|%s|%s' % (base, turn, seat)).encode('utf-8')).hexdigest()[:12]
    else:
        ident = uuid.uuid4().hex[:12]
    out = {'id': ident, 'm': module, 'seat': seat, 'turn': turn, 'key': base, 'stable': bool(stable),
           'obj': str(obj_id), 'name': info['name'], 'img': info['image'], 'title': title, 'text': text, 'n': 1}
    out.update({name: value for name, value in extra.items() if value not in (None, '', False, [], {})})
    return out


def _whose(seat, active, seat_flags):
    if seat == active:
        return 'seu turno'
    return 'turno de %s' % (seat_flags.get(active) or {}).get('nick', 'outro jogador')


def _nick(seat, seat_flags, viewer):
    return 'Você' if seat == viewer else (seat_flags.get(seat) or {}).get('nick', 'Outro jogador')


def _trigger_reminder(trigger, seat, turn, obj, info, title, tag, seat_flags, stable=False, **extra):
    mine = seat_flags.get(seat) or {}
    module = 'triggers' if mine.get('triggers') else ('counters' if mine.get('counters') and trigger.counters_only else '')
    if not module:
        return None
    amount = extra.pop('amount', None)
    subject = extra.pop('subject', None)       # (id, nome) da carta do acontecimento

    def had(effect):
        """Marcadores que a propria carta tinha quando saiu do campo ("for each +1/+1 counter on it")."""
        return int((obj.counters or {}).get(effect.per.partition(':')[2]) or 0)

    def entry(effect):
        """O efeito como o lembrete guarda: com a quantidade e a carta do acontecimento ja no lugar."""
        out = effect.as_dict()
        if effect.per == 'event' and amount:
            out['amount'] = min(999, effect.amount * int(amount))
            out.pop('per')
        if effect.per.startswith('had:') and had(effect):
            out['amount'] = min(999, effect.amount * had(effect))
            out.pop('per')
        if effect.aim == E.THIS_IN_GRAVE:
            out.update(card=str(obj.id), said=E.describe_on(effect, info['name']) + (', transformada' if 'transformed' in effect.words else ''))
        if effect.aim == E.THAT_CARD and subject:
            out.update(card=str(subject[0]), said=E.describe_on(effect, subject[1]))
        return out

    def entries(effects):
        found = [entry(effect) for effect in effects]
        lost = any(item.get('per') == 'event' or str(item.get('per') or '').startswith('had:') or item.get('aim') == E.THAT_CARD and not item.get('card') for item in found)
        return [] if lost else found
    fixed = [effect for effects in (trigger.effects, *(read['effects'] for _, read in trigger.modes)) for effect in effects]
    if any(effect.per == 'event' for effect in fixed):
        tag = '%s|%s' % (tag, amount)
    for effect in fixed:
        if effect.per.startswith('had:'):
            tag = '%s|%d' % (tag, had(effect))
    if subject and any(effect.aim == E.THAT_CARD for effect in fixed):
        tag = '%s|%s' % (tag, subject[0])      # um lembrete por carta: "it" nao se junta com a de outra
    names_player = any(effect.who == E.THAT_PLAYER for effect in trigger.effects) or any(
        effect.who == E.THAT_PLAYER for _, read in trigger.modes for effect in read['effects']) or any(
        'that player' in effect.aim for effect in fixed)
    modes = [{'text': said, 'fx': entries(read['effects']), 'cond': read['conditional'],
              'notes': list(read['notes'])} for said, read in trigger.modes]
    ev = extra.pop('ev', None)
    if (names_player or extra.get('hit') is not None) and ev is not None:
        # "that player": o lembrete guarda de quem foi o acontecimento, e nao junta os de jogadores diferentes
        tag = '%s|%s' % (tag, ev)
        extra['ev'] = int(ev)
    extra['amt'] = int(amount or 0)
    extra['line'] = trigger.line + 1          # a linha do texto (a partir de 1: zero nao seria guardado)
    return _reminder(
        module, seat, turn, obj.id, info, title, trigger.text, 't%d|%s' % (trigger.index, tag), stable,
        fx=entries(trigger.effects), cond=trigger.conditional, unpaid=trigger.unpaid and not trigger.check, check=trigger.check, host=trigger.needs_host,
        notes=list(trigger.notes), modes=modes,
        prolif='proliferate' in trigger.effect_text.lower(), **extra)


MANUAL_TITLE = 'Aberto pelo menu da carta'


def manual_reminder(game, obj, line, seat, seat_flags):
    """O lembrete de uma linha da carta, aberto pelo jogador mesmo que a mesa nao tenha visto o acontecimento.

    "That player" sem acontecimento e um oponente a escolher; o que depende da carta ou da quantidade do acontecimento
    fica sem efeito pronto (a tela oferece aplicar a mao no que e do bot). None: a linha nao existe."""
    info = face(obj)
    row = next((item for item in LINES(info['text'], info['name']) if item.index == line), None)
    if row is None:
        return None
    found = [item for item in T.every_trigger(info['name'], info['type_line'], info['text']) if item.line == line]
    if not found:
        _, comma, rest = row.body.partition(', ')
        said = row.body if row.chapters or not comma else rest
        got = E.read(said[:1].upper() + said[1:], that_player=2)
        found = [T.Trigger(index=900 + line, line=line, event=T.ENTERS_SELF, text=row.raw, effect_text=said, effects=tuple(got['effects']),
                           conditional=got['conditional'], notes=tuple(got['notes']))]
    trigger = next((item for item in found if item.effects or item.modes), found[0])

    def loose(effects):
        return tuple(E.replace(effect, who=E.OPPONENT) if effect.who == E.THAT_PLAYER else effect for effect in effects)
    trigger = T.replace(trigger, effects=loose(trigger.effects),
                        modes=tuple((said, dict(read, effects=loose(read['effects']))) for said, read in trigger.modes))
    if any(effect.aim == E.THIS_IN_GRAVE for effect in trigger.effects):
        trigger = T.replace(trigger, effects=())         # so vale com ela no cemiterio
    return _trigger_reminder(trigger, seat, game.turn_number, obj, info, MANUAL_TITLE, 'manual', seat_flags)


def field(game, seats=None):
    """Permanentes de face para cima no campo, com quem controla: [(obj, info, assento)]."""
    from game.models import GameObject
    found = GameObject.objects.filter(game_id=game.id, zone='battlefield').select_related('card', 'controller')
    out = []
    for obj in found.order_by('id'):
        seat = obj.controller.seat_position
        if obj.is_face_down or (seats is not None and seat not in seats):
            continue
        out.append((obj, face(obj), seat))
    return out


def phase_reminders(game, seat_flags, only_seat=None, only_obj=None, after_phase=None):
    """Lembretes das etapas do turno atual: gatilhos de "At the beginning of ..." e marcadores de
    manutencao e de Saga. after_phase: so as etapas que ainda vem (carta que entrou no meio do turno)."""
    watching = {seat for seat, item in seat_flags.items()
                if (item.get('triggers') or item.get('counters')) and (only_seat is None or seat == only_seat)}
    if not watching:
        return []
    active = game.active_player_seat
    turn = game.turn_number
    floor = T.PHASE_ORDER.index(after_phase) if after_phase in T.PHASE_ORDER else -1
    phases = [phase for phase in PHASES if T.PHASE_ORDER.index(phase) > floor]
    out = []
    for obj, info, seat in field(game, watching):
        if only_obj is not None and str(obj.id) != str(only_obj):
            continue
        perm = {'id': str(obj.id), 'seat': seat, 'host': None}
        mine = seat_flags[seat]
        for trigger in T.every_trigger(info['name'], info['type_line'], info['text']):
            if trigger.event != T.PHASE or trigger.phase not in phases:
                continue
            if trigger.level > max(1, int((obj.counters or {}).get('level') or 1)):
                continue
            if not T.match(trigger, {'kind': T.PHASE, 'phase': trigger.phase, 'active': active}, perm):
                continue
            title = '%s · %s' % (PHASE_NAMES[trigger.phase], _whose(seat, active, seat_flags))
            made = _trigger_reminder(trigger, seat, turn, obj, info, title, trigger.phase, seat_flags, stable=True,
                                     phase=trigger.phase, ev=active)
            if made:
                out.append(made)
        if mine.get('counters') and seat == active:
            counters = obj.counters or {}
            chapters = K.saga_chapters(info['name'], info['type_line'], info['text'])
            for item in K.read_counters(info['name'], info['type_line'], info['text'], info['loyalty']):
                if item.when not in (K.UPKEEP, K.MAIN) or item.when not in phases:
                    continue
                if item.amount < 0 and int(counters.get(item.counter) or 0) <= 0 and item.key not in ('vanishing', 'fading'):
                    continue
                title = '%s · seu turno' % PHASE_NAMES[item.when]
                out.append(_reminder(
                    'counters', seat, turn, obj.id, info, title, item.text or item.label, 'c|%s|%s' % (item.key, item.when),
                    True, phase=item.when, label=item.label,
                    ctr={'counter': item.counter, 'amount': item.amount, 'ask': item.ask, 'name': E.counter_name(item.counter)},
                    saga={str(number): text for number, text in chapters.items()} if item.saga else None))
    return out


def current_reminders(game, seat_flags, seat):
    """Lembretes de etapa de um assento, da etapa atual em diante (modulo ligado no meio do turno)."""
    index = T.PHASE_ORDER.index(game.current_phase) if game.current_phase in T.PHASE_ORDER else 0
    return phase_reminders(game, seat_flags, only_seat=seat, after_phase=T.PHASE_ORDER[index - 1] if index else None)


def close_for_object(table, seat, object_id, counter):
    """O jogador pos o marcador pelo menu da carta: a sugestao aberta para o mesmo marcador sai."""
    saved = table.get('assist_rem') if isinstance(table.get('assist_rem'), dict) else {}
    mine = [item for item in (saved.get(str(seat)) or []) if isinstance(item, dict)]
    found = next((item for item in mine if item.get('obj') == str(object_id)
                  and isinstance(item.get('ctr'), dict) and item['ctr'].get('counter') == counter), None)
    if found is None:
        return False
    saved = dict(saved)
    saved[str(seat)] = [item for item in mine if item is not found]
    table['assist_rem'] = saved
    return True


def enter_reminders(game, obj, info, seat, seat_flags, x=0):
    """Sugestoes de marcador de uma permanente que acabou de entrar no campo de `seat`."""
    mine = seat_flags.get(seat) or {}
    if not mine.get('counters') or obj.is_face_down:
        return []
    out = []
    counters = obj.counters or {}
    chapters = K.saga_chapters(info['name'], info['type_line'], info['text'])
    for item in K.read_counters(info['name'], info['type_line'], info['text'], info['loyalty']):
        if item.when != K.ENTERS or int(counters.get(item.counter) or 0):
            continue
        ctr = {'counter': item.counter, 'amount': item.amount, 'ask': item.ask, 'name': E.counter_name(item.counter)}
        if item.ask and x:
            ctr['x'] = int(x)
        out.append(_reminder(
            'counters', seat, game.turn_number, obj.id, info, 'Entrou no campo', item.text or item.label,
            'c|%s|in' % item.key, False, label=item.label, check=item.check, ctr=ctr,
            saga={str(number): text for number, text in chapters.items()} if item.saga else None))
    return out


_BURST = (T.ENTERS, T.DIES, T.LEAVES, T.GRAVE, T.CREATED, T.GRAVE_OUT, T.SEARCH)


def event_reminders(game, events, seat_flags):
    """Lembretes que os acontecimentos de UMA jogada geram, para todos os assentos que ligaram."""
    from game.models import Game
    watching = {seat for seat, item in seat_flags.items() if item.get('triggers') or item.get('counters')}
    if not watching or not events:
        return []
    table = Game.objects.filter(id=game.id).values_list('table_state', flat=True).first() or {}
    links = table.get('attach') if isinstance(table.get('attach'), dict) else {}
    on_field = field(game, watching)
    turn = game.turn_number
    out = []
    for event in events:
        kind = event['kind']
        who = event.get('seat')
        name = event.get('name', '')
        # a propria carta que saiu do campo ja nao esta em `perms`: os gatilhos dela vem do que foi lido antes
        gone = event.get('gone')
        # o anexo se solta quando a criatura sai: quem estava nela vem do que foi lido antes da jogada
        hosted = {child: event.get('id') for child in event.get('children') or []}
        candidates = [(obj, info, seat, {'id': str(obj.id), 'seat': seat,
                                         'host': links.get(str(obj.id)) or hosted.get(str(obj.id))})
                      for obj, info, seat in on_field]
        if gone and gone['seat'] in watching:
            candidates.append((gone['obj'], gone['info'], gone['seat'],
                               {'id': str(gone['obj'].id), 'seat': gone['seat'], 'host': None}))
        # a magica conjurada que foi para a pilha: so o "When you cast this spell" dela
        spell = event.get('spell') if kind == 'cast' else None
        if spell and spell['seat'] in watching and not any(perm['id'] == str(spell['obj'].id) for _, _, _, perm in candidates):
            candidates.append((spell['obj'], spell['info'], spell['seat'],
                               {'id': str(spell['obj'].id), 'seat': spell['seat'], 'host': None, 'spell': True}))
        defender = event.get('defender')
        for obj, info, seat, perm in candidates:
            is_self = str(event.get('id')) == perm['id']
            for trigger in T.every_trigger(info['name'], info['type_line'], info['text']):
                if trigger.event == T.PHASE or not T.match(trigger, event, perm):
                    continue
                if trigger.level > max(1, int((obj.counters or {}).get('level') or 1)):
                    continue      # a Classe ainda nao chegou neste nivel
                if perm.get('spell') and trigger.event != T.CAST_SELF:
                    continue
                if trigger.needs_host and not perm.get('host'):
                    continue      # equipamento solto: o gatilho nao tem em quem agir
                stable = trigger.once
                tag = kind
                extra = {'amount': event.get('amount'), 'subject': (event['id'], name or 'essa carta') if event.get('id') else None}
                happened = who
                if defender is not None and T.names_defender(trigger):
                    happened = defender       # "defending player loses 1 life"
                if trigger.event in T.HIT_EVENTS:
                    # dano de combate a um jogador. Contra o bot o servidor sabe quem conectou (sure);
                    # entre humanos o lembrete nasce no ataque e pergunta se o dano passou
                    tag = 'hit|%s' % defender
                    happened = defender
                    extra['hit'] = 1 if event.get('sure') else 2
                    whom = _nick(defender, seat_flags, seat)
                    if trigger.event == T.HIT_ME:
                        happened = who        # "that player" e quem atacou
                    if trigger.once:
                        title = ('Dano de combate em %s' if event.get('sure') else 'Atacou %s: se o dano passar') % whom
                    elif event.get('sure'):
                        title = '%s causou dano de combate a %s' % (name, whom)
                    else:
                        title = '%s atacou %s: se o dano passar' % (name, whom)
                elif trigger.event == T.CAST_SELF:
                    title = 'Você conjurou esta mágica'
                elif trigger.event == T.LOSE_LIFE:
                    title = '%s perdeu %d de vida' % (_nick(who, seat_flags, seat), int(event.get('amount') or 0))
                elif trigger.event == T.DISCARD:
                    title = '%s descartou %s' % (_nick(who, seat_flags, seat), name or 'uma carta')
                elif trigger.event == T.COUNTERS_SELF:
                    title = 'Recebeu marcador %s' % E.counter_name(event.get('counter') or '')
                    extra['burst'] = trigger.once      # "one or more": varios de uma vez sao um disparo so
                elif trigger.event == T.COUNTERS:
                    title = 'Marcador %s em %s' % (E.counter_name(event.get('counter') or ''), name)
                    extra['burst'] = True
                    stable = False
                    tag = 'counter|%s' % event.get('id')
                elif trigger.event == T.TAPPED_SELF:
                    title = 'Foi virada'
                elif trigger.event == T.UNTAPPED_SELF:
                    title = 'Foi desvirada'
                elif trigger.event == T.SACRIFICE:
                    title = '%s: %s foi para o cemitério' % (_nick(who, seat_flags, seat), name)
                    tag = 'sacrifice'
                if trigger.event == T.COUNTERS_SELF:
                    stable = False
                if trigger.nth and trigger.event != T.LEVELED:
                    stable = True
                    tag = '%s|%s|%d' % (kind, who, trigger.nth)
                if trigger.first:
                    stable = True         # um por jogador por turno: o primeiro que a mesa viu
                    tag = 'first|%s' % who
                if trigger.event == T.SEARCH:
                    tag = 'search|%s' % who
                if trigger.event in _BURST and trigger.once:
                    # "one or more creatures die": enquanto o lembrete esta aberto nao soma; fechado, um novo pode nascer
                    stable = False
                    extra['burst'] = True
                if trigger.event in T.HIT_EVENTS + (T.CAST_SELF, T.LOSE_LIFE, T.DISCARD, T.COUNTERS_SELF, T.COUNTERS,
                                                    T.TAPPED_SELF, T.UNTAPPED_SELF, T.SACRIFICE):
                    pass
                elif trigger.event in (T.ENTERS_SELF,):
                    title = 'Entrou no campo'
                elif trigger.event == T.ATTACKS_SELF:
                    title = 'Atacou'
                elif trigger.event == T.DIES_SELF:
                    title = 'Morreu'
                elif trigger.event in (T.LEAVES_SELF, T.GRAVE_SELF):
                    title = 'Saiu do campo'
                elif trigger.event == T.ENTERS:
                    title = 'Entrou: %s' % name
                elif trigger.event == T.CREATED:
                    title = 'Você criou %s' % (name or 'uma ficha')
                elif trigger.event == T.LEAVES:
                    title = 'Saiu do campo: %s' % name
                elif trigger.event == T.GRAVE:
                    title = 'Foi para o cemitério: %s' % name
                elif trigger.event == T.GRAVE_OUT:
                    title = 'Saiu do seu cemitério: %s' % name
                elif trigger.event == T.SEARCH:
                    title = '%s procurou na biblioteca' % _nick(who, seat_flags, seat)
                elif trigger.event == T.LEVELED:
                    title = 'Chegou ao nível %d' % trigger.nth
                elif trigger.event == T.DIES:
                    title = 'Morreu: %s' % name
                elif trigger.event == T.CAST:
                    title = '%s conjurou %s' % (_nick(who, seat_flags, seat), name)
                    if trigger.nth:
                        title += ' (a %dª mágica do turno)' % trigger.nth
                elif trigger.event == T.DRAW:
                    title = '%s comprou carta' % _nick(who, seat_flags, seat)
                    if trigger.nth:
                        title += ' (a %dª do turno)' % trigger.nth
                elif trigger.event == T.ATTACKS:
                    title = ('%s atacou' % _nick(who, seat_flags, seat)) if trigger.once else 'Atacou: %s' % name
                elif trigger.event == T.ATTACKED:
                    title = '%s atacou você' % _nick(who, seat_flags, seat)
                elif trigger.event == T.ATTACHED_ATTACKS:
                    title = 'Atacou: %s' % name
                elif trigger.event == T.ATTACHED_DIES:
                    title = 'Morreu: %s' % name
                elif trigger.event == T.GAIN_LIFE:
                    title = 'Você ganhou vida'
                else:
                    title = ''
                made = _trigger_reminder(trigger, seat, turn, obj, info, title, tag, seat_flags, stable=stable,
                                         ev=happened, **extra)
                if made:
                    made['n'] = max(1, int(event.get('count') or 1)) if not (stable or trigger.nth or extra.get('burst')) else 1
                    out.append(made)
            if kind == 'enters' and is_self:
                out.extend(enter_reminders(game, obj, info, seat, seat_flags, event.get('x') or 0))
                # gatilhos de etapa desta carta para o resto do turno ("At the beginning of your end step")
                out.extend(phase_reminders(game, seat_flags, only_seat=seat, only_obj=obj.id, after_phase=game.current_phase))
    return out


def merge_reminders(table, fresh, turn):
    """Junta lembretes novos aos guardados em `table` (o table_state). Devolve True se mudou.

    Lembrete estavel (de etapa, "uma vez por ataque"): um so por turno, e nao volta depois de
    fechado. Os outros: o mesmo gatilho disparando de novo soma na contagem do que esta aberto.
    """
    saved = table.get('assist_rem') if isinstance(table.get('assist_rem'), dict) else {}
    done = table.get('assist_done') if isinstance(table.get('assist_done'), dict) else {}
    saved = {seat: [item for item in items if isinstance(item, dict)] for seat, items in saved.items()
             if isinstance(items, list)}
    changed = False
    for item in fresh:
        seat = str(item['seat'])
        mine = saved.setdefault(seat, [])
        closed = done.get(seat) if isinstance(done.get(seat), list) else []
        if item.get('stable'):
            if item['id'] in closed or any(old.get('id') == item['id'] for old in mine):
                continue
            mine.append(item)
        else:
            same = next((old for old in mine if old.get('key') == item['key'] and old.get('turn') == turn
                         and not old.get('stable') and not old.get('late')), None)
            if same is not None and item.get('burst'):
                continue    # "one or more counters": enquanto o lembrete esta aberto, mais marcador nao soma
            if same is not None:
                same['n'] = min(99, int(same.get('n') or 1) + int(item.get('n') or 1))
                same['title'] = item['title']
            else:
                mine.append(item)
        changed = True
    for seat in list(saved):
        if len(saved[seat]) > REMINDERS_KEPT:
            saved[seat] = saved[seat][-REMINDERS_KEPT:]
    if changed:
        table['assist_rem'] = saved
    return changed


def drop_old(table, turn, seat=None, modules=None, carry=None):
    """Tira os lembretes de turnos passados (ou, com seat e modules, os de um modulo desligado).

    carry: apelido do bot cuja vez acabou agora (ver carried_from). Com ele, o que era do turno
    que acabou de passar nao sai: segue para este turno com a marca `late` (de quem era a vez)."""
    saved = table.get('assist_rem') if isinstance(table.get('assist_rem'), dict) else {}
    kept = {}
    changed = False
    for key, items in saved.items():
        rows = []
        for item in items if isinstance(items, list) else []:
            if not isinstance(item, dict):
                changed = True
                continue
            was = int(item.get('turn') or 0)
            old = was < turn
            if old and item.get('keep') and not (seat is not None and str(seat) == str(key)):
                rows.append(dict(item, turn=turn))        # "for as long as it remains exiled": continua valendo
                changed = True
                continue
            off = seat is not None and str(seat) == str(key) and item.get('m') in (modules or ())
            if old and not off and carry and was == turn - 1:
                item = dict(item, turn=turn, late=item.get('late') or carry)
                changed = True
                rows.append(item)
                continue
            if old or off:
                changed = True
                continue
            rows.append(item)
        if rows:
            kept[key] = rows
        elif items:
            changed = True
    if changed:
        table['assist_rem'] = kept
    return changed


def close_reminder(table, seat, ident, whole, remember, expect=None, times=1):
    """Fecha um lembrete do assento (`times` disparos ou todos). Devolve o lembrete como estava, ou None.

    expect: quantos disparos a tela mostrava; se ja nao for isso, o pedido e um reenvio e nada muda.
    """
    saved = table.get('assist_rem') if isinstance(table.get('assist_rem'), dict) else {}
    mine = [item for item in (saved.get(str(seat)) or []) if isinstance(item, dict)]
    found = next((item for item in mine if item.get('id') == ident), None)
    if found is None:
        return None
    if expect is not None and not whole and int(found.get('n') or 1) != expect:
        return None
    before = dict(found)
    left = 0 if whole else int(found.get('n') or 1) - times
    if left > 0:
        found['n'] = left
    else:
        mine = [item for item in mine if item is not found]
        if remember:
            done = dict(table.get('assist_done') if isinstance(table.get('assist_done'), dict) else {})
            closed = [item for item in (done.get(str(seat)) or []) if isinstance(item, str)]
            closed.append(ident)
            done[str(seat)] = closed[-DONE_KEPT:]
            table['assist_done'] = done
    saved = dict(saved)
    saved[str(seat)] = mine
    table['assist_rem'] = saved
    return before


def keep_closed(restored, current):
    """Depois de um desfazer: o que o jogador ja tinha fechado continua fechado. Muda `restored`."""
    done = current.get('assist_done') if isinstance(current.get('assist_done'), dict) else {}
    if not done and 'assist_done' not in restored:
        return False
    saved = restored.get('assist_rem') if isinstance(restored.get('assist_rem'), dict) else {}
    kept = {}
    for seat, items in saved.items():
        closed = set(done.get(seat) or [])
        kept[seat] = [item for item in (items if isinstance(items, list) else [])
                      if isinstance(item, dict) and item.get('id') not in closed]
    changed = kept != saved or restored.get('assist_done') != done
    restored['assist_rem'] = kept
    restored['assist_done'] = done
    return changed


def shown_reminders(table, seat, turn):
    """Os lembretes de um assento que ainda valem (do turno atual), prontos para a tela."""
    saved = table.get('assist_rem') if isinstance(table.get('assist_rem'), dict) else {}
    out = []
    for item in saved.get(str(seat)) or []:
        if not isinstance(item, dict) or int(item.get('turn') or 0) != turn:
            continue
        row = {key: value for key, value in item.items() if key not in ('seat', 'key', 'stable')}
        if row.get('fx'):
            row['fx'] = _shown_effects(row['fx'])
        if isinstance(row.get('modes'), list):
            row['modes'] = [dict(mode, fx=_shown_effects(mode.get('fx') or []), text=shown(mode.get('text'), row.get('name')))
                            for mode in row['modes']]
        out.append(row)
    return out


def _shown_effects(raws):
    out = []
    for raw in raws:
        effect = E.Effect.from_dict(raw)
        if effect is None:
            continue
        entry = dict(raw, text=raw.get('said') or E.describe(effect))
        if effect.kind in E.CLIENT_KINDS:
            entry['client'] = True
        if effect.kind in E.HAND_KINDS:
            entry['hand'] = True
        out.append(entry)
    return out


# ---------------------------------------------------------------- o que a jogada fez
# Partida contra a maquina: o combate do humano com o bot e uma acao so (bot_attack, bot_block,
# bot_bury) que por dentro ataca, muda vida e tira cartas do campo sem passar pelas acoes de
# sempre; e bot_control pode forcar o bot a passar o turno. A mesa e comparada antes e depois.
COMBAT_ACTIONS = frozenset(['bot_attack', 'bot_block', 'bot_bury'])
TURN_ACTIONS = frozenset(['next_turn', 'next_phase', 'bot_control'])
WATCHED = frozenset(['view_library', 'move_card', 'autopay_confirm', 'create_token', 'copy_object', 'draw_card', 'next_turn',
                     'next_phase', 'declare_attack', 'change_life', 'add_counter', 'tap_card']) | COMBAT_ACTIONS | TURN_ACTIONS


def count_events(table, events, turn):
    """Conta as magicas e as compras de cada assento neste turno (o que a mesa viu) e anota em cada
    acontecimento qual foi: `first`..`last` (a segunda magica do turno tem first == last == 2).
    Muda `table` (o table_state). Devolve True se mudou."""
    seen = table.get('assist_seen') if isinstance(table.get('assist_seen'), dict) else {}
    if seen.get('turn') != turn:
        seen = {'turn': turn, 'cast': {}, 'draw': {}}
    changed = False
    for event in events:
        if event.get('kind') not in ('cast', 'draw') or not isinstance(event.get('seat'), int):
            continue
        counts = dict(seen.get(event['kind']) or {})
        had = int(counts.get(str(event['seat'])) or 0)
        now = min(999, had + max(1, int(event.get('count') or 1)))
        counts[str(event['seat'])] = now
        seen = dict(seen, **{event['kind']: counts})
        event['first'], event['last'] = had + 1, now
        changed = True
    if changed:
        table['assist_seen'] = seen
    return changed


def before(action, data, game, game_player):
    """Antes da jogada: guarda o que so da para saber antes (de onde a carta saiu, a vida que havia)."""
    from game.models import GameObject, GamePlayer
    if action in ('move_card', 'autopay_confirm'):
        object_id = data.get('object_id')
        if object_id == 'library_top':
            obj = GameObject.objects.filter(game_id=game.id, owner=game_player, zone='library').select_related(
                'card', 'controller').order_by('zone_position').first()
        else:
            try:
                obj = GameObject.objects.filter(game_id=game.id, id=object_id).select_related('card', 'controller').first()
            except (ValueError, TypeError, Exception):
                obj = None
        if obj is None:
            return None
        links = (game.table_state or {}).get('attach') if obj.zone == 'battlefield' else None
        children = [child for child, host in (links if isinstance(links, dict) else {}).items() if host == str(obj.id)]
        return {'obj': obj, 'zone': obj.zone, 'seat': obj.controller.seat_position, 'info': face(obj),
                'face_down': obj.is_face_down, 'thing': thing(obj, face(obj)), 'children': children}
    if action == 'change_life':
        target = GamePlayer.objects.filter(game_id=game.id, seat_position=data.get('target_seat')).first() \
            if isinstance(data.get('target_seat'), int) else None
        return {'life': target.life, 'seat': target.seat_position} if target else None
    if action in TURN_ACTIONS:
        return {'turn': game.turn_number, 'active': game.active_player_seat}
    if action in COMBAT_ACTIONS:
        on_field = {str(obj.id): obj for obj in GameObject.objects.filter(
            game_id=game.id, zone='battlefield').select_related('card', 'controller')}
        links = (game.table_state or {}).get('attach')
        return {'field': on_field, 'links': dict(links) if isinstance(links, dict) else {},
                'lives': dict(GamePlayer.objects.filter(game_id=game.id).values_list('seat_position', 'life'))}
    return {}


def _combat_events(action, data, ctx, game, game_player, result=None):
    result = result if isinstance(result, dict) else {}
    """O que um combate com o bot fez, comparando o campo e a vida de antes com os de agora."""
    from game.models import GameObject, GamePlayer
    before_field = ctx['field']
    now = {str(obj.id): obj for obj in GameObject.objects.filter(game_id=game.id, id__in=list(before_field))}
    events = []

    def left(object_id):
        current = now.get(object_id)
        return current is None or current.zone != 'battlefield'

    if action == 'bot_attack':
        wanted = data.get('attackers') if isinstance(data.get('attackers'), list) else []
        for object_id in dict.fromkeys(item for item in wanted[:60] if isinstance(item, str)):
            old = before_field.get(object_id)
            if old is None or old.controller_id != game_player.id:
                continue
            info = face(old)
            seat = old.controller.seat_position
            event = {'kind': 'attacks', 'seat': seat, 'id': object_id, 'thing': thing(old, info),
                     'name': 'carta virada para baixo' if old.is_face_down else info['name'],
                     'defender': data.get('target_seat')}
            if left(object_id) and not old.is_face_down:
                event['gone'] = {'obj': old, 'info': info, 'seat': seat}   # atacou e morreu: o gatilho dela disparou
            events.append(event)
        # quem conectou: o resumo do combate que o bot guardou na mesa (dano de cada atacante no jogador)
        state = (game.table_state or {}).get('bot') if isinstance((game.table_state or {}).get('bot'), dict) else {}
        last = state.get('last') if isinstance(state.get('last'), dict) else {}
        if result.get('combat') and last.get('id') == result.get('combat'):
            attacked = {event['id']: event for event in events}
            for row in last.get('rows') or []:
                source = attacked.get(str(row.get('id'))) if isinstance(row, dict) else None
                if source is not None and int(row.get('to_player') or 0) > 0:
                    events.append(dict(source, kind='hit', sure=True, amount=int(row['to_player'])))
    for seat, life in GamePlayer.objects.filter(game_id=game.id).values_list('seat_position', 'life'):
        if seat in ctx['lives'] and life > ctx['lives'][seat]:
            events.append({'kind': 'gain_life', 'seat': seat, 'amount': life - ctx['lives'][seat]})
        elif seat in ctx['lives'] and life < ctx['lives'][seat]:
            events.append({'kind': 'lose_life', 'seat': seat, 'amount': ctx['lives'][seat] - life})
    for object_id, old in before_field.items():
        if not left(object_id):
            continue
        current = now.get(object_id)
        if current is None and not old.is_token:
            continue
        new_zone = current.zone if current is not None else 'graveyard'    # ficha destruida deixa de existir
        info = face(old)
        what = thing(old, info)
        seat = old.controller.seat_position
        base = {'seat': seat, 'id': object_id, 'thing': what, 'to': new_zone,
                'name': 'uma carta virada para baixo' if old.is_face_down else info['name'],
                'gone': None if old.is_face_down else {'obj': old, 'info': info, 'seat': seat},
                'children': [child for child, host in ctx['links'].items() if host == object_id]}
        events.append(dict(base, kind='leaves'))
        if new_zone == 'graveyard' and 'creature' in [item.lower() for item in what['types']]:
            events.append(dict(base, kind='dies'))
    return events


def after(action, data, result, ctx, game, game_player):
    """Depois da jogada (que deu certo): os acontecimentos que interessam aos lembretes.

    Devolve (partida relida, lista de acontecimentos, virou o turno?).
    """
    from game.models import Game, GameAction, GameObject
    game = Game.objects.get(id=game.id)
    seat = game_player.seat_position
    events = []
    if action in COMBAT_ACTIONS:
        return game, (_combat_events(action, data, ctx, game, game_player, result) if ctx and 'field' in ctx else []), False
    if action in TURN_ACTIONS:
        turned = ctx is not None and game.turn_number != ctx.get('turn')
        if turned and GameAction.objects.filter(game_id=game.id, turn_number=game.turn_number, action_type='draw',
                                                data__auto=True).exists():
            events.append({'kind': 'draw', 'seat': game.active_player_seat, 'count': 1, 'usual': True})
        return game, events, turned
    if action == 'draw_card':
        # a compra da etapa de compra feita a mao: a primeira do turno, na vez dele, ate a primeira fase principal
        seen = (game.table_state or {}).get('assist_seen') or {}
        first = seen.get('turn') != game.turn_number or not int((seen.get('draw') or {}).get(str(seat)) or 0)
        usual = first and game.active_player_seat == seat and game.current_phase in ('untap', 'upkeep', 'draw', 'main1')
        return game, [{'kind': 'draw', 'seat': seat, 'count': 1, 'usual': usual}], False
    if action == 'view_library':
        whole = not data.get('count') and data.get('target_seat') in (None, seat)
        return game, [{'kind': 'search', 'seat': seat}] if whole else [], False
    if action == 'change_life':
        if ctx and isinstance(result.get('new_life'), int) and result['new_life'] > ctx['life']:
            events.append({'kind': 'gain_life', 'seat': ctx['seat'], 'amount': result['new_life'] - ctx['life']})
        elif ctx and isinstance(result.get('new_life'), int) and result['new_life'] < ctx['life']:
            events.append({'kind': 'lose_life', 'seat': ctx['seat'], 'amount': ctx['life'] - result['new_life']})
        return game, events, False
    if action in ('add_counter', 'tap_card'):
        try:
            obj = GameObject.objects.filter(game_id=game.id, id=data.get('object_id'), zone='battlefield').select_related(
                'card', 'controller').first()
        except (ValueError, TypeError, Exception):
            obj = None
        if obj is None or obj.is_face_down:
            return game, [], False
        info = face(obj)
        base = {'seat': obj.controller.seat_position, 'id': str(obj.id), 'name': info['name'], 'thing': thing(obj, info),
                'by': seat}
        if action == 'add_counter':
            counter = data.get('counter_type') if isinstance(data.get('counter_type'), str) else ''
            events.append(dict(base, kind='counter', counter=(counter or '+1/+1').strip()[:30], amount=1,
                               total=int((obj.counters or {}).get(counter) or 0)))
        else:
            events.append(dict(base, kind='tapped' if result.get('is_tapped') else 'untapped'))
        return game, events, False
    if action in ('create_token', 'copy_object'):
        made = list(GameObject.objects.filter(game_id=game.id, id__in=result.get('token_ids') or [],
                                              zone='battlefield').select_related('card', 'controller'))
        for obj in made:
            info = face(obj)
            if info['type_line'] == 'Emblem':
                continue      # emblema nao e permanente: nada "entrou no campo"
            events.append({'kind': 'enters', 'seat': obj.controller.seat_position, 'id': str(obj.id),
                           'name': info['name'], 'thing': thing(obj, info), 'made': True})
        return game, events, False
    if action == 'declare_attack':
        if data.get('target_seat') is None or not result.get('attacking'):
            return game, [], False
        ids = [item for item in (data.get('object_ids') or []) if isinstance(item, str)][:100]
        for obj in GameObject.objects.filter(game_id=game.id, id__in=ids, zone='battlefield').select_related('card', 'controller'):
            info = face(obj)
            events.append({'kind': 'attacks', 'seat': obj.controller.seat_position, 'id': str(obj.id),
                           'name': 'carta virada para baixo' if obj.is_face_down else info['name'],
                           'thing': thing(obj, info), 'defender': data.get('target_seat')})
        # entre humanos a mesa nao sabe se o dano passou: o "dano de combate a um jogador" nasce aqui, como pergunta
        events.extend([dict(event, kind='hit', sure=False) for event in events if isinstance(event.get('defender'), int)])
        return game, events, False
    # move_card e autopay_confirm
    if not ctx or 'obj' not in ctx:
        return game, [], False
    old_zone = ctx['zone']
    obj = GameObject.objects.filter(game_id=game.id, id=ctx['obj'].id).select_related('card', 'controller').first()
    new_zone = obj.zone if obj is not None else (data.get('zone') if action == 'move_card' else 'battlefield')
    if obj is None and not result.get('token_destroyed'):
        return game, [], False
    if old_zone == new_zone:
        return game, [], False
    if old_zone == 'graveyard' and not ctx['obj'].is_token:
        events.append({'kind': 'grave_out', 'seat': ctx['obj'].owner.seat_position, 'id': str(ctx['obj'].id),
                       'name': ctx['info']['name'], 'thing': ctx['thing']})
    if new_zone == 'battlefield':
        info = face(obj)
        what = thing(obj, info)
        name = 'uma carta virada para baixo' if obj.is_face_down else info['name']
        types = [item.lower() for item in what['types']]
        permanent = 'instant' not in types and 'sorcery' not in types
        # `put`: um efeito pos a carta no campo ("put a land card from your hand"), ninguem a conjurou
        own_cast = not data.get('put') and old_zone in ('hand', 'command') and ctx['obj'].owner_id == game_player.id and not obj.is_face_down
        if own_cast and 'land' not in types:
            events.append({'kind': 'cast', 'seat': seat, 'id': str(obj.id), 'name': name, 'thing': what, 'from': old_zone})
        if permanent:
            x = data.get('x') if action == 'autopay_confirm' and isinstance(data.get('x'), int) else 0
            events.append({'kind': 'enters', 'seat': obj.controller.seat_position, 'id': str(obj.id), 'name': name,
                           'thing': what, 'x': x, 'from': '' if data.get('put') else old_zone})
    elif old_zone == 'battlefield':
        what = ctx['thing']
        name = 'uma carta virada para baixo' if ctx['face_down'] else ctx['info']['name']
        gone = None if ctx['face_down'] else {'obj': ctx['obj'], 'info': ctx['info'], 'seat': ctx['seat']}
        base = {'seat': ctx['seat'], 'id': str(ctx['obj'].id), 'name': name, 'thing': what, 'to': new_zone, 'gone': gone,
                'children': ctx.get('children') or [], 'by': seat}
        events.append(dict(base, kind='leaves'))
        if new_zone == 'graveyard' and 'creature' in [item.lower() for item in what['types']]:
            events.append(dict(base, kind='dies'))
    elif old_zone in ('hand', 'command') and new_zone == 'stack' and ctx['obj'].owner_id == game_player.id:
        info = ctx['info']
        if 'land' not in [item.lower() for item in ctx['thing']['types']]:
            events.append({'kind': 'cast', 'seat': seat, 'id': str(ctx['obj'].id), 'name': info['name'], 'thing': ctx['thing'], 'from': old_zone,
                           'spell': {'obj': ctx['obj'], 'info': info, 'seat': seat}})
    elif old_zone == 'hand' and new_zone == 'graveyard' and ctx['obj'].owner_id == game_player.id:
        # da mao para o cemiterio: descarte (reciclar tambem e descartar)
        events.append({'kind': 'discard', 'seat': seat, 'id': str(ctx['obj'].id), 'name': ctx['info']['name'],
                       'thing': ctx['thing']})
    elif old_zone == 'library' and new_zone == 'hand' and ctx['obj'].owner_id == game_player.id:
        events.append({'kind': 'draw', 'seat': seat, 'count': 1})
    return game, events, False


__all__ = ['flags', 'forget_flags', 'any_on', 'face', 'hints', 'abilities_of', 'ability_rows', 'ability_context',
           'counter_rows', 'counter_options', 'phase_reminders', 'event_reminders', 'merge_reminders', 'drop_old',
           'close_reminder', 'close_for_object', 'current_reminders', 'keep_closed', 'shown_reminders', 'before', 'after', 'shown', 'WATCHED', 'MODULES',
           'manual_reminder', 'power_of', 'count_boosts', 'boosted', 'aim_choices', 'measure', 'pump_targets', 'aim_lists', 'ask_reminder', 'ask_player', 'end_of_turn', 'add_end_of_turn', 'body_of', 'carried_from', 'controlled', 'count_events']
