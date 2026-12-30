"""ALTERAR: o que cada um muda a mao nas permanentes dele, com prazo e com volta.

    card_effect        +X/+Y, base X/X, trocar, habilidades, tipo, cor, "nao desvira", uma marca; em uma ou varias cartas
    card_effect_drop   tira um efeito (ou todos) de uma carta
    card_damage        dano marcado, ate o fim do turno
    card_counters      N marcadores de qualquer nome de uma vez (somar, por o numero, dobrar)
    counter_move       passa marcadores de uma carta para outra
    card_copy          a permanente vira copia de outra (e volta a ser o que era ao sair do campo ou no prazo)
    card_doors         portas de uma Room e "caso resolvido"
    saga_seen          fecha o aviso do capitulo

A leitura (quem vale agora, quanto soma) mora em engine/efeitos.py e engine/stats.py. Aqui so se grava.
Tambem daqui: o que acontece sozinho ao entrar no campo (lealdade, defesa, capitulo I) e ao virar o turno
(marcador de atordoamento, "nao desvira", proximo capitulo, prazos), para quem nao usa o assistente de marcadores.

table_state: 'efeitos' (engine/efeitos.py), 'copias' {id: {'card', 'tf', 'token', 'name', 'u', 'n', 's'}},
'marcas' {id: {'d': [0, 1], 's': 1}}, 'capitulos' {'turn', 'by': {assento: [ids]}}.
"""
import logging
import re
import uuid

from engine import efeitos as F

log = logging.getLogger('realtime')

ACTIONS = {'card_effect', 'card_effect_drop', 'card_damage', 'card_counters', 'counter_move', 'card_copy', 'card_doors', 'saga_seen'}
UNDO = {'card_effect': 'alterar carta', 'card_effect_drop': 'tirar efeito', 'card_damage': 'marcar dano', 'card_counters': 'marcadores',
        'counter_move': 'mover marcadores', 'card_copy': 'virar cópia', 'card_doors': 'mudar a carta'}
KEYS = (F.KEY, 'copias', 'marcas')      # o que se perde quando a carta sai do campo
MOST_CARDS = 100
_HEX = re.compile(r'[0-9a-fA-F-]{32,36}')
_TOKEN_FIELDS = ('token_name', 'token_type', 'token_power', 'token_toughness', 'token_colors', 'token_abilities')
WORD_NAMES = {
    'flying': 'voar', 'first strike': 'iniciativa', 'double strike': 'golpe duplo', 'deathtouch': 'toque mortífero', 'haste': 'ímpeto',
    'hexproof': 'resistência a magia', 'indestructible': 'indestrutível', 'lifelink': 'vínculo com a vida', 'menace': 'ameaçar',
    'reach': 'alcance', 'shroud': 'manto', 'trample': 'atropelar', 'vigilance': 'vigilância', 'defender': 'defensor',
    'unblockable': 'não pode ser bloqueada', 'cant_block': 'não pode bloquear', 'locked': 'não ataca nem bloqueia', 'infect': 'infectar'}
TYPE_SAID = {'creature': 'criatura', 'artifact': 'artefato', 'enchantment': 'encantamento', 'land': 'terreno'}
COLOR_SAID = {'W': 'branca', 'U': 'azul', 'B': 'preta', 'R': 'vermelha', 'G': 'verde'}


def _c():
    from . import consumers
    return consumers


def _dict(value):
    return value if isinstance(value, dict) else {}


def _no(text):
    return {'success': False, 'error': text}


def ids_on_field(game, phased=False):
    from game.models import GameObject
    return {str(key): seat for key, seat in GameObject.objects.filter(
        game=game, zone__in=('battlefield', 'phased') if phased else ('battlefield',)).values_list('id', 'controller__seat_position')}


# ---------------------------------------------------------------- acoes
class Job:
    def __init__(self, consumer, data, game, gp):
        self.consumer, self.data, self.game, self.gp = consumer, data if isinstance(data, dict) else {}, game, gp
        self.nick = gp.player.nickname

    def say(self, text, **data):
        from game.models import GameAction
        GameAction.objects.create(game=self.game, action_type='manual', player=self.gp, data=data, display_text=text[:250],
                                  turn_number=self.game.turn_number, phase=self.game.current_phase)

    def one(self, key='object_id', touch=True):
        found = self.many([self.data.get(key)], touch)
        return found[0] if found else None

    def many(self, raw=None, touch=True):
        from game.models import GameObject
        raw = self.data.get('ids') if raw is None else raw
        ids = [item for item in (raw if isinstance(raw, list) else [])[:MOST_CARDS] if isinstance(item, str) and _HEX.fullmatch(item)]
        rows = {str(obj.id): obj for obj in GameObject.objects.filter(
            game=self.game, id__in=ids, zone='battlefield').select_related('card')}
        found = [rows[key] for key in dict.fromkeys(str(uuid.UUID(item)) for item in ids if _is_uuid(item)) if key in rows]
        return [obj for obj in found if not touch or _c().can_touch(obj, self.gp)]

    def named(self, objs):
        names = [_c().public_name(obj) for obj in objs]
        return names[0] if len(names) == 1 else '%s (%s)' % (_c().plural(len(names), 'carta', 'cartas'), ', '.join(
            list(dict.fromkeys(names))[:4]) + ('...' if len(set(names)) > 4 else ''))

    def number(self, key, low, high):
        raw = self.data.get(key)
        return None if raw is None or raw == '' else _c().to_int(raw, None, low, high)

    def until(self, item, hold=False):
        """Grava o prazo no efeito; devolve a frase, ou None quando falta a carta que sustenta."""
        until = self.data.get('until')
        until = until if until in F.UNTIL and (until != 'once' or hold) else 'turn'
        item.update(u=until, n=self.game.turn_number, s=self.gp.seat_position)
        if until == 'while':
            source = self.one('src', touch=False)
            if source is None:
                return None
            item['src'] = str(source.id)
            return ' enquanto %s estiver no campo' % _c().public_name(source)
        return {'turn': ' até o fim do turno', 'next': ' até o próximo turno de %s' % self.nick, 'once': ' na próxima vez',
                'always': ''}[until]


def _is_uuid(text):
    try:
        uuid.UUID(text)
        return True
    except ValueError:
        return False


def handle(consumer, action, data, game, game_player):
    return globals()['_' + action](Job(consumer, data, game, game_player))


def _signed(number):
    return '%+d' % number if number else '+0'


def _card_effect(job):
    objs = job.many()
    if not objs:
        return _no('Escolha uma carta sua que esteja no campo')
    data, clean = job.data, _c().clean_text
    item, said = {}, []
    power, toughness = job.number('p', -999, 999) or 0, job.number('t', -999, 999) or 0
    if power or toughness:
        item.update(p=power, t=toughness)
        said.append('%s/%s' % (_signed(power), _signed(toughness) if toughness or power >= 0 else '-0'))
    base = [job.number('bp', 0, 999), job.number('bt', 0, 999)]
    if base != [None, None]:
        item['b'] = base
        said.append('base %s/%s' % tuple('-' if part is None else part for part in base))
    for key, verb in (('kw', 'ganha'), ('no', 'perde')):
        words = [word for word in (data.get(key) if isinstance(data.get(key), list) else []) if word in F.WORDS]
        if words:
            item[key] = list(dict.fromkeys(words))
            said.append('%s %s' % (verb, ', '.join(WORD_NAMES.get(word, word) for word in item[key])))
    if data.get('mute'):
        item['mute'] = 1
        said.append('perde todas as habilidades')
    if data.get('sw'):
        item['sw'] = 1
        said.append('troca poder e resistência')
    added = [name for name in (data.get('add') if isinstance(data.get('add'), list) else []) if name in F.TYPES]
    if added:
        item['add'] = list(dict.fromkeys(added))
        said.append('vira também %s' % ' e '.join(TYPE_SAID[name] for name in item['add']))
    sub = ' '.join(re.findall(r"[A-Za-z][A-Za-z'-]*", clean(data.get('sub') or '', 60)))
    if sub:
        item['sub'] = ' '.join(word[:1].upper() + word[1:] for word in sub.split())
        said.append('é também %s' % item['sub'])
    if data.get('off') and 'creature' not in added:
        item['off'] = 1
        said.append('deixa de ser criatura')
    if isinstance(data.get('col'), str):
        item['col'] = ''.join(letter for letter in 'WUBRG' if letter in data['col'])
        said.append('fica %s' % (' e '.join(COLOR_SAID[letter] for letter in item['col']) or 'incolor'))
    if data.get('hold'):
        item['hold'] = 1
        said.append('não desvira')
    double = data.get('dbl') if data.get('dbl') in ('p', 't', 'pt') else ''
    label = clean(data.get('label') or '', 40).strip()
    if label:
        item['l'] = label
    if not said and not double:
        if not data.get('lab') or not label:
            return _no('Escolha o que muda na carta')
        item['lab'] = 1
        said.append('agora é %s' % label.lower())
    when = job.until(item, hold=bool(item.get('hold')))
    if when is None:
        return _no('Escolha a carta que sustenta o efeito')
    sizes = {}
    if double:
        from engine.bot.view import read_table
        view = read_table(job.game)
        for obj in objs:
            perm = view.perm(obj.id)
            if perm is not None and perm.is_creature:
                sizes[str(obj.id)] = {'p': perm.power if 'p' in double else 0, 't': max(0, perm.toughness) if 't' in double else 0}
        objs = [obj for obj in objs if str(obj.id) in sizes]
        if not objs:
            return _no('Só dá para dobrar o poder de uma criatura')
        said.append({'p': 'dobra o poder', 't': 'dobra a resistência', 'pt': 'dobra poder e resistência'}[double])
    full = []

    def change(table):
        saved = dict(_dict(table.get(F.KEY)))
        for obj in objs:
            key = str(obj.id)
            now = F.rows(table, key)
            if len(now) >= F.MOST:
                full.append(key)
                continue
            entry = {**item, 'i': uuid.uuid4().hex[:8]}
            grown = sizes.get(key)
            if grown:
                entry.update(p=_int(item.get('p')) + grown['p'], t=_int(item.get('t')) + grown['t'])
            saved[key] = now + [entry]
        table[F.KEY] = saved
    _c().update_table(job.game.id, change)
    if len(full) == len(objs):
        return _no('Essa carta já tem efeitos demais: tire algum antes')
    source = ' (%s)' % label if label and not item.get('lab') else ''
    job.say('%s: %s %s%s%s' % (job.nick, job.named(objs), ', '.join(said), when, source), card=job.named(objs))
    return {'success': True, 'count': len(objs) - len(full)}


def _int(value):
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _card_effect_drop(job):
    obj = job.one()
    if obj is None:
        return _no('A carta não está no campo')
    key, wanted = str(obj.id), job.data.get('effect')

    def change(table):
        now = F.rows(table, key)
        kept = [] if wanted == 'all' else [item for item in now if item.get('i') != wanted]
        if len(kept) == len(now):
            return False
        saved = {card: found for card, found in _dict(table.get(F.KEY)).items() if card != key}
        if kept:
            saved[key] = kept
        table[F.KEY] = saved
        return True
    if _c().update_table(job.game.id, change):
        job.say('%s tirou %s de %s' % (job.nick, 'os efeitos' if wanted == 'all' else 'um efeito', _c().public_name(obj)))
    return {'success': True}


def _card_damage(job):
    from engine.assist import board
    objs = job.many()
    if not objs:
        return _no('Escolha uma carta sua que esteja no campo')
    value, delta = job.number('value', 0, 999), job.number('delta', -999, 999)
    if value is None and not delta:
        return _no('Quanto de dano?')
    turn, told = job.game.turn_number, []

    def change(table):
        for obj in objs:
            had = _int(_dict(board.end_of_turn(table, turn).get(str(obj.id))).get('dmg'))
            now = value if value is not None else max(0, had + delta)
            if now != had:
                board.add_end_of_turn(table, turn, obj.id, damage=now - had)
            told.append(now)
    _c().update_table(job.game.id, change)
    amount = told[0] if len(set(told)) == 1 else None
    job.say('%s: %s com %s' % (job.nick, job.named(objs), 'o dano marcado mudado' if amount is None else
                               'nenhum dano marcado' if not amount else '%d de dano marcado' % amount))
    return {'success': True}


def counter_kind(raw):
    """O nome do marcador: letras, numeros e +N/+N; sempre o mesmo para o mesmo marcador."""
    text = _c().clean_text(raw or '', 30).strip()
    return text if re.fullmatch(r"[+-]\d+/[+-]\d+|marker-[a-z]+", text) else text.lower()


def _card_counters(job):
    from engine.assist.effects import counter_name
    objs, kind = job.many(), counter_kind(job.data.get('counter'))
    if not objs:
        return _no('Escolha uma carta sua que esteja no campo')
    if not kind:
        return _no('Que marcador?')
    value, delta, double = job.number('value', 0, 9999), job.number('delta', -9999, 9999), bool(job.data.get('double'))
    used = _c().clean_text(job.data.get('say') or '', 90).strip()
    if value is None and not delta and not double:
        if used:      # habilidade de lealdade 0
            job.say('%s usou %s (%s)' % (job.nick, job.named(objs), used))
            return {'success': True, 'count': 0}
        return _no('Quantos marcadores?')
    changed, last = [], (0, 0)
    for obj in objs:
        counters = dict(obj.counters or {})
        old = _int(counters.get(kind))
        new = min(9999, max(0, value if value is not None else old * 2 if double else old + delta))
        if new == old:
            continue
        counters[kind] = new
        if not new:
            counters.pop(kind)
        obj.counters = counters
        obj.save(update_fields=['counters'])
        changed.append(obj)
        last = (old, new)
    if changed:
        size = 'marcador %s' % (kind if kind[0] in '+-' else counter_name(kind))
        text = '%s: %d -> %d' % (size, *last) if len(changed) == 1 else '%s em %s' % (
            'dobrou os marcadores' if double else 'pôs %d %s' % (value, size) if value is not None else '%+d %s' % (delta, size),
            job.named(changed))
        job.say('%s: %s %s' % (job.nick, _c().public_name(changed[0]) + ',' if len(changed) == 1 else '', text) + (' (%s)' % used if used else ''),
                counter=kind)
    return {'success': True, 'count': len(changed)}


def _counter_move(job):
    from engine.assist.effects import counter_name
    source, target, kind = job.one('from'), job.one('to'), counter_kind(job.data.get('counter'))
    if source is None or target is None or source.id == target.id:
        return _no('Escolha duas cartas suas que estejam no campo')
    have = _int((source.counters or {}).get(kind))
    amount = min(have, job.number('n', 1, 9999) or have)
    if not amount:
        return _no('Essa carta não tem esse marcador')
    left = dict(source.counters or {})
    left[kind] = have - amount
    if not left[kind]:
        left.pop(kind)
    source.counters = left
    target.counters = {**(target.counters or {}), kind: _int((target.counters or {}).get(kind)) + amount}
    source.save(update_fields=['counters'])
    target.save(update_fields=['counters'])
    job.say('%s passou %d %s de %s para %s' % (
        job.nick, amount, kind if kind[0] in '+-' else 'de marcador %s' % counter_name(kind), _c().public_name(source), _c().public_name(target)))
    return {'success': True, 'moved': amount}


# ---------------------------------------------------------------- copia
def _card_copy(job):
    obj = job.one()
    if obj is None:
        return _no('A carta não está no campo')
    key = str(obj.id)
    if job.data.get('undo'):
        if uncopy(job.game, obj):
            job.say('%s: %s deixou de ser cópia' % (job.nick, _c().public_name(obj)))
        return {'success': True}
    source = job.one('source', touch=False)
    if source is None or source.id == obj.id:
        return _no('Escolha a carta copiada no campo')
    if source.is_face_down or obj.is_face_down:
        return _no('Carta virada para baixo não entra em cópia')
    if source.card_id is None and not obj.is_token:
        return _no('Para copiar esta ficha, use "Criar ficha de cópia" nela')
    was = _c().public_name(obj)
    entry = {'card': str(obj.card_id) if obj.card_id else None, 'tf': bool(obj.is_transformed), 'name': was,
             'token': {name: getattr(obj, name) for name in _TOKEN_FIELDS}}
    when = job.until(entry)
    if when is None:
        return _no('Escolha a carta que sustenta o efeito')

    def change(table):
        saved = dict(_dict(table.get('copias')))
        old = _dict(saved.get(key))
        if old:       # copia de copia: o que ela era de verdade nao se perde
            entry.update({name: old[name] for name in ('card', 'tf', 'token', 'name') if name in old})
        saved[key] = entry
        table['copias'] = saved
    _c().update_table(job.game.id, change)
    obj.card = source.card
    obj.is_transformed = bool(source.card_id and source.is_transformed)
    if obj.is_token:
        shown = _face(source)
        for name in _TOKEN_FIELDS:
            setattr(obj, name, shown[name])
    obj.battlefield_row = _c().row_for(obj)
    obj.save()
    job.say('%s: %s virou cópia de %s%s' % (job.nick, was, _c().public_name(source), when))
    return {'success': True}


def _face(source):
    """Nome, tipo, numeros e texto da face que esta valendo, como a ficha de copia guarda."""
    if source.card_id is None or source.is_token and source.token_type:
        return {name: getattr(source, name) for name in _TOKEN_FIELDS}
    card, clean = source.card, _c().clean_text
    back = bool(source.is_transformed and card.back_face_name)
    return {'token_name': clean(card.back_face_name if back else card.name.split(' // ')[0], 100),
            'token_type': clean(((card.back_face_type_line if back else card.type_line) or '').split(' // ')[0], 100),
            'token_power': clean((card.back_face_power if back else card.power) or '', 10),
            'token_toughness': clean((card.back_face_toughness if back else card.toughness) or '', 10),
            'token_colors': clean((card.colors or '').replace(',', ''), 50),
            'token_abilities': clean((card.back_face_oracle_text if back else card.oracle_text) or '', 500)}


def uncopy(game, obj, save=True):
    """A carta volta a ser o que era. Muda `obj` (e o banco, se `save`)."""
    from cards.models import Card
    key = str(obj.id)
    if key not in _dict((game.table_state or {}).get('copias')) and key not in _dict(
            type(game).objects.filter(id=game.id).values_list('table_state', flat=True).first()).get('copias', {}):
        return False

    def change(table):
        saved = dict(_dict(table.get('copias')))
        entry = saved.pop(key, None)
        table['copias'] = saved
        return entry
    entry = _dict(_c().update_table(game.id, change))
    if not entry:
        return False
    obj.card = Card.objects.filter(id=entry['card']).first() if entry.get('card') else None
    obj.is_transformed = bool(entry.get('tf'))
    if obj.is_token:
        for name in _TOKEN_FIELDS:
            setattr(obj, name, _dict(entry.get('token')).get(name))
    if save:
        obj.battlefield_row = _c().row_for(obj)
        obj.save()
    return True


def leaving(game, obj, new_zone='graveyard'):
    """Chamado antes de a permanente sair do campo: deixa de ser copia e perde os marcadores. Muda so `obj`."""
    if obj.zone != 'battlefield':
        return
    uncopy(game, obj, save=False)
    if obj.counters:
        obj.counters = {}


def dies_to_exile(obj, new_zone):
    """Marcador de finalidade: em vez de ir ao cemiterio, vai para o exilio."""
    return new_zone == 'graveyard' and obj.zone == 'battlefield' and not obj.is_token and _int((obj.counters or {}).get('finality')) > 0


# ---------------------------------------------------------------- portas, caso, capitulo
def _card_doors(job):
    obj = job.one()
    if obj is None:
        return _no('A carta não está no campo')
    key, type_line = str(obj.id), (obj.card.type_line if obj.card_id else obj.token_type) or ''
    if job.data.get('solved') is not None:
        if 'Case' not in type_line:
            return _no('Essa carta não é um Caso')
        entry = {'s': 1} if job.data['solved'] else {}
        text = 'resolveu %s' if entry else 'desmarcou %s como resolvido'
    else:
        if 'Room' not in type_line:
            return _no('Essa carta não tem portas')
        doors = sorted({door for door in (job.data.get('doors') if isinstance(job.data.get('doors'), list) else []) if door in (0, 1)
                        and not isinstance(door, bool)})
        names = (obj.card.name if obj.card_id else obj.token_name or '').split(' // ')
        entry = {'d': doors}
        text = 'abriu ' + ' e '.join(names[door] for door in doors if door < len(names)) + ' (%s)' if doors else 'trancou as portas de %s'

    def change(table):
        saved = dict(_dict(table.get('marcas')))
        before = saved.pop(key, None)
        if entry:
            saved[key] = entry
        table['marcas'] = saved
        return before != (entry or None)
    if _c().update_table(job.game.id, change):
        job.say('%s %s' % (job.nick, text % _c().public_name(obj)))
    return {'success': True}


def _saga_seen(job):
    seat, key = str(job.gp.seat_position), str(job.data.get('object_id') or '')

    def change(table):
        saved = _dict(table.get('capitulos'))
        by = dict(_dict(saved.get('by')))
        by[seat] = [item for item in by.get(seat) or [] if item != key]
        table['capitulos'] = {**saved, 'by': by}
    _c().update_table(job.game.id, change)
    return {'success': True}


def _by_hand(game, seat):
    """Pessoa sem o assistente de marcadores: a mesa poe sozinha o que a carta manda (ele pergunta; ela nao tem quem pergunte)."""
    from engine.assist import board
    flags = board.flags(game.id).get(seat) or {}
    return not flags.get('bot') and not flags.get('counters')


def _face_of(obj):
    from engine.assist import board
    return board.face(obj)


def _new_chapter(game, seat, ids):
    def change(table):
        saved = _dict(table.get('capitulos'))
        by = dict(_dict(saved.get('by'))) if saved.get('turn') == game.turn_number else {}
        by[str(seat)] = list(dict.fromkeys([*(by.get(str(seat)) or []), *ids]))[-12:]
        table['capitulos'] = {'turn': game.turn_number, 'by': by}
    _c().update_table(game.id, change)


def entered(game, obj):
    """Lealdade, defesa e capitulo I ao entrar no campo."""
    try:
        if obj.is_face_down or not _by_hand(game, obj.controller.seat_position):
            return
        info = _face_of(obj)
        front, counters, extra = (info['type_line'] or '').split(' // ')[0], obj.counters or {}, {}
        if 'Planeswalker' in front and 'loyalty' not in counters and str(info['loyalty'] or '').isdigit():
            extra['loyalty'] = int(info['loyalty'])
        elif 'Battle' in front and 'defense' not in counters and F.defense_of(info['name']):
            extra['defense'] = F.defense_of(info['name'])
        elif 'lore' not in counters and F.chapters(front, info['text']) and 'Read ahead' not in info['text']:
            extra['lore'] = 1
            _new_chapter(game, obj.controller.seat_position, [str(obj.id)])
        if extra:
            obj.counters = {**counters, **extra}
            obj.save(update_fields=['counters'])
    except Exception:
        log.exception('alterar: falha nos marcadores de entrada de %s', obj.id)


def stay_tapped(game, seat, old_turn, old_active):
    """Na etapa de desvirar de `seat`: quem fica virado por um efeito, e o atordoamento gasto no lugar de desvirar."""
    from game.models import GameObject
    table = type(game).objects.filter(id=game.id).values_list('table_state', flat=True).first() or {}
    where = ids_on_field(game)
    held = set(F.held(table, old_turn, old_active, set(where), where, seat))
    spent = []
    for obj in GameObject.objects.filter(game=game, zone='battlefield', controller__seat_position=seat, is_tapped=True).exclude(id__in=held):
        amount = _int((obj.counters or {}).get('stun'))
        if amount > 0:
            obj.counters = {**obj.counters, 'stun': amount - 1}
            if amount == 1:
                obj.counters.pop('stun')
            obj.save(update_fields=['counters'])
            spent.append(str(obj.id))
    return sorted(held | set(spent))


def stunned(game, seat):
    """Os virados com atordoamento ou "nao desvira": "Desvirar tudo" nao os solta (um por um, a mao, solta)."""
    from game.models import GameObject
    where, table = ids_on_field(game), game.table_state or {}
    held = F.held(table, game.turn_number, game.active_player_seat, set(where), where, seat)
    return held + [str(obj.id) for obj in GameObject.objects.filter(game=game, zone='battlefield', controller__seat_position=seat, is_tapped=True)
                   if _int((obj.counters or {}).get('stun')) > 0]


def turned(game, active):
    """O turno ja e de `active`: vencem os prazos, a Saga anda um capitulo."""
    from game.models import GameObject
    try:
        table = type(game).objects.filter(id=game.id).values_list('table_state', flat=True).first() or {}
        where = ids_on_field(game, phased=True)      # fora de fase, a carta nao perde o que tem
        if table.get(F.KEY):
            mine = {key for key, seat in where.items() if seat == active.seat_position}
            _c().update_table(game.id, lambda now: F.prune(now, game.turn_number, active.seat_position, set(where), mine))
        over = [key for key, item in _dict(table.get('copias')).items()
                if not F.alive(_dict(item), game.turn_number, active.seat_position, set(where))]
        for obj in GameObject.objects.filter(game=game, id__in=over, zone__in=('battlefield', 'phased')).select_related('card'):
            uncopy(game, obj)
        if _by_hand(game, active.seat_position):
            _sagas(game, active)
    except Exception:
        log.exception('alterar: falha ao virar o turno da partida %s', game.id)


def _sagas(game, active):
    from game.models import GameAction, GameObject
    new = []
    for obj in GameObject.objects.filter(game=game, controller=active, zone='battlefield', is_face_down=False).select_related('card'):
        info = _face_of(obj)
        found = F.chapters(info['type_line'], info['text'])
        lore = _int((obj.counters or {}).get('lore'))
        if not found or lore >= max(found):
            continue
        obj.counters = {**(obj.counters or {}), 'lore': lore + 1}
        obj.save(update_fields=['counters'])
        new.append(str(obj.id))
        GameAction.objects.create(
            game=game, action_type='counter_change', player=active, data={'card': info['name'], 'counter': 'lore', 'add': True},
            display_text='%s: capítulo %s' % (info['name'], F.roman(lore + 1)), turn_number=game.turn_number, phase=game.current_phase)
    if new:
        _new_chapter(game, active.seat_position, new)


def forget(table, key):
    """A carta saiu do campo: o que era dela aqui se perde (chamado com a table_state aberta)."""
    for name in KEYS:
        if key in _dict(table.get(name)):
            table[name] = {card: value for card, value in table[name].items() if card != key}
    held_up = {card: [item for item in F.rows(table, card) if item.get('u') == 'while' and item.get('src') == key]
               for card in _dict(table.get(F.KEY))}
    if any(held_up.values()):      # "enquanto ela estiver no campo": se voltar, e outra
        table[F.KEY] = {card: kept for card, kept in (
            (card, [item for item in F.rows(table, card) if item not in held_up[card]]) for card in table[F.KEY]) if kept}


def loose_sources(game, key):
    """Copias que so valiam enquanto a carta `key` estava no campo voltam a ser o que eram."""
    from game.models import GameObject
    table = type(game).objects.filter(id=game.id).values_list('table_state', flat=True).first() or {}
    over = [card for card, item in _dict(table.get('copias')).items() if _dict(item).get('u') == 'while' and _dict(item).get('src') == key]
    for obj in GameObject.objects.filter(game=game, id__in=over, zone='battlefield').select_related('card') if over else ():
        uncopy(game, obj)


# ---------------------------------------------------------------- o que a tela recebe
def effects_now(game, table, objects):
    return F.active_rows(table, game.turn_number, game.active_player_seat, {str(obj.id) for obj in objects if obj.zone == 'battlefield'})


def dress(obj_data, effects):
    """O tipo como esta agora na carta desenhada."""
    found = effects.get(obj_data['id'])
    if found and obj_data.get('zone') == 'battlefield' and not obj_data.get('is_face_down'):
        line = F.dress(obj_data.get('type_line'), found)
        if line != obj_data.get('type_line'):
            obj_data['type_line'] = line


def state(game, table, objects, effects, zones):
    """fx {id: efeitos}, copies {id: nome de antes}, doors {id: marcas}, sagas {id: {c, last, text}}, chapters {assento: ids}."""
    sagas = {}
    for seat in zones.values():
        for card in seat['battlefield']:
            found = {} if card.get('is_face_down') else F.chapters(card.get('type_line'), card.get('oracle_text'))
            if found:
                now = _int((card.get('counters') or {}).get('lore'))
                sagas[card['id']] = {'c': now, 'last': max(found), 'text': found.get(now, '')}
    news = _dict(table.get('capitulos'))
    return {
        'fx': effects,
        'copies': {key: _dict(item).get('name') or '' for key, item in _dict(table.get('copias')).items()},
        'doors': _dict(table.get('marcas')),
        'sagas': sagas,
        'chapters': _dict(news.get('by')) if news.get('turn') == game.turn_number else {},
    }
