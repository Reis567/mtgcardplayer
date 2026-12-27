"""BOT: o que a carta traz impresso para o combate, alem das palavras-chave mais comuns.

    passar        medo, intimidar, sombra, montaria, esquivar-se, travessia de terreno, "can't be blocked by ...", "except by ..."
    bater         definhar, infectar, bushido, flanquear, furia, afligir, "whenever ~ blocks or becomes blocked, it gets ..."
    sobreviver    protecao de uma cor, regenerar, armadura de umbra

Cada uma vira uma marca em CardInfo.keywords ("walk:Island", "bushido:2", "dodge:power<=2") e anda junto com as outras palavras-chave
(anexo, hino, ficha). view.Perm.unit() separa essas marcas em Unit.marks, e so quem tem marca passa pelas contas daqui: o combate
comum continua como era.
"""
import re
from dataclasses import replace

WORDS = ('fear', 'intimidate', 'shadow', 'horsemanship', 'skulk', 'wither', 'infect', 'flanking')
NAMES = {'fear': 'medo', 'intimidate': 'intimidar', 'shadow': 'sombra', 'horsemanship': 'montaria', 'skulk': 'esquivar-se',
         'wither': 'definhar', 'infect': 'infectar', 'flanking': 'flanquear'}
_COLORS = {'white': 'W', 'blue': 'U', 'black': 'B', 'red': 'R', 'green': 'G'}
_COLOR = r'(?:white|blue|black|red|green)'
_N = r'(one|two|three|four|five|six|\d+)'
_NUMBERS = {'one': 1, 'two': 2, 'three': 3, 'four': 4, 'five': 5, 'six': 6}
_EOT = r' until end of turn$'
# Nao mudam nada na mesa: montagem do deck, ou direito que o bot pode deixar de usar sem perder nada
_NOTHING = re.compile(r"^(?:Partner(?: with .+|\u2014.+)?|Choose a Background|Doctor's companion|~ can be your commander|Friends forever|Banding|Split second"
                      r"|You may choose not to untap ~ during your untap step|A deck can have (?:any number of|up to [a-z]+) cards named .+"
                      r"|Companion \u2014 .+|Draft ~ face up|Compleated|~ is all colors|~ can be a commander)$", re.I)


def _int(text):
    return _NUMBERS[text] if text in _NUMBERS else int(text)


def _kind(text):
    """"black creatures", "Walls", "creatures with flying or reach", "artifact creatures" -> o que se confere no bloqueador, ou ''."""
    text = text.strip().lower()
    match = re.match(r'^creatures with power (\d+) or (less|greater)$', text)
    if match:
        return 'power%s%s' % ('<=' if match.group(2) == 'less' else '>=', match.group(1))
    match = re.match(r'^creatures with toughness (\d+) or (less|greater)$', text)
    if match:
        return 'tough%s%s' % ('<=' if match.group(2) == 'less' else '>=', match.group(1))
    match = re.match(r'^creatures with (flying|defender|haste|first strike|horsemanship|shadow)$', text)
    if match:
        return 'kw=' + match.group(1)
    found = re.match(r'^(artifact|legendary|%s|multicolored|monocolored|colorless) creatures$' % _COLOR, text)
    if found:
        return 'color=' + _COLORS[found.group(1)] if found.group(1) in _COLORS else 'is=' + found.group(1)
    if text == 'creature tokens':
        return 'is=token'
    match = re.match(r'^(walls|humans|vampires|werewolves|zombies|eldrazi scions|dragons|spirits|clerics|knights|saprolings)$', text)
    return 'sub=' + {'werewolves': 'Werewolf', 'eldrazi scions': 'Scion'}.get(text, text[:-1].capitalize()) if match else ''


def _kinds(text):
    parts = [part for part in re.split(r',? and/or |, | or (?=creatures|artifact|white|blue|black|red|green|walls)', text, flags=re.I) if part]
    if text.lower() == 'creatures with flying or reach':
        return ['kw=flying', 'kw=reach']
    parts = [part if 'creature' in part or part.lower().endswith('s') else part + ' creatures' for part in parts]
    kinds = [_kind(part) for part in parts]
    return kinds if kinds and all(kinds) else None


def protections(text):
    """"protection from red and from white" -> ('protection', 'pro:R', 'pro:W'); de outra coisa que nao cor, None."""
    match = re.match(r'^protection from (.+)$', text.strip(), re.I)
    if not match:
        return None
    out = ['protection']
    for part in re.split(r',? and (?:from )?|, (?:and )?(?:from )?', match.group(1).lower()):
        if part in _COLORS:
            out.append('pro:' + _COLORS[part])
        elif part in ('all colors', 'each color', 'colored spells'):
            out.extend('pro:' + color for color in 'WUBRG')
        elif part in ('artifacts', 'creatures', 'multicolored', 'monocolored', 'colorless'):
            out.append('pro:' + part)
        elif part == 'everything':
            out.append('pro:creatures')
        elif re.match(r'^[a-z]+s$', part) and part not in ('instants', 'sorceries', 'enchantments', 'planeswalkers', 'spells', 'lands'):
            out.append('pro:' + part[:-1].capitalize())
        elif part not in ('instants', 'sorceries', 'enchantments', 'planeswalkers', 'instant spells', 'sorcery spells', 'spells', 'lands'):
            return None
    return tuple(out)


_BY = re.compile(r"^~ can't be blocked by (.+)$", re.I)
_EXCEPT = re.compile(r"^~ can't be blocked except by (.+)$", re.I)
_GROWS = re.compile(r"^Whenever ~ (?P<when>blocks or becomes blocked|becomes blocked|blocks)(?P<by> by a creature| a creature)?, (?:it|~) gets \+(?P<p>\d+)/\+(?P<t>\d+)" + _EOT, re.I)
_PER_BLOCKER = re.compile(r'^Whenever ~ becomes blocked, (?:it|~) gets \+(\d+)/\+(\d+) until end of turn for each creature blocking it$', re.I)
_FIRST = re.compile(r"^(?:~ has first strike as long as it's attacking|During your turn, ~ has first strike|As long as it's your turn, ~ has first strike|~ has first strike during your turn)$", re.I)
_STONE = re.compile(r'^Whenever ~ (?P<when>blocks or becomes blocked by|becomes blocked by|blocks) a (?P<what>non-Wall |nonblack |nonartifact )?creature, destroy that creature(?: at end of combat)?(?:\. It can\'t be regenerated)?$', re.I)
_TOUCH = re.compile(r"^Whenever ~ deals (?:combat )?damage to a creature, destroy (?:that creature|it)(?: at end of combat)?(?:\. It can't be regenerated)?$", re.I)
_LINK = re.compile(r'^Whenever ~ deals (?:combat )?damage, you gain that much life$', re.I)
_WALK = re.compile(r'^(plains|island|swamp|mountain|forest|desert|nonbasic land|legendary land|artifact land)walk$', re.I)
_COUNTED = re.compile(r'^(bushido|rampage|afflict) (\d+)$', re.I)
_IF_HOME = re.compile(r"^~ can't be blocked as long as defending player controls an? (artifact|enchantment|Island|Swamp|Forest|Mountain|Plains|artifact creature|snow land)$", re.I)


def tags(line):
    """As marcas de uma linha impressa (sem ponto final), () quando ela nao muda nada na mesa, ou None quando nao e daqui."""
    if _NOTHING.match(line):
        return ()
    if re.match(r'^[a-z ]+(?:, [a-z ]+)*$', line, re.I) and ('walk' in line.lower() or line.lower() in WORDS):
        out = []
        for part in line.split(','):
            word = part.strip().lower()
            walk = _WALK.match(word)
            if walk:
                out.append('walk:' + (walk.group(1).capitalize() if ' ' not in walk.group(1) else walk.group(1).split(' ')[0].lower()))
            elif word in WORDS or word in _PLAIN:
                out.append(word)
            else:
                return None
        return tuple(out)
    match = _COUNTED.match(line)
    if match:
        word, n = match.group(1).lower(), int(match.group(2))
        return ('onatk:%d:%d' % (n, n), 'onblk:%d:%d' % (n, n)) if word == 'bushido' else ('%s:%d' % (word, n),)
    if re.match(r'^protection from .+$', line, re.I):
        return protections(line)
    match = _BY.match(line)
    if match:
        if match.group(1).lower() == 'more than one creature':
            return ('most:1',)
        kinds = _kinds(match.group(1))
        return tuple('dodge:' + kind for kind in kinds) if kinds else None
    match = _EXCEPT.match(line)
    if match:
        many = re.match('^' + _N + r' or more creatures$', match.group(1), re.I)
        if many:
            return ('least:%d' % _int(many.group(1).lower()),)
        kinds = _kinds(match.group(1))
        return ('only:' + '|'.join(kinds),) if kinds else None
    if re.match(r"^Creatures with power less than ~'s power can't block it$", line, re.I):
        return ('dodge:weaker',)
    if re.match(r"^Creatures with power greater than ~'s power can't block it$", line, re.I):
        return ('skulk',)
    match = _IF_HOME.match(line)
    if match:
        return ('walk:' + match.group(1),)
    if re.match(r'^~ can block only creatures with flying$', line, re.I):
        return ('skyward',)
    if re.match(r'^~ must be blocked if able$', line, re.I):
        return ('lure:1',)
    if re.match(r'^All creatures able to block ~ do so$', line, re.I):
        return ('lure:99',)
    if re.match(r"^You may have ~ assign its combat damage as though it weren't blocked$", line, re.I):
        return ('ghost',)
    if _FIRST.match(line):
        return ('charge',)
    match = _PER_BLOCKER.match(line)
    if match:
        return ('each:%s:%s' % match.groups(),)
    match = _GROWS.match(line)
    if match:
        size = '%s:%s' % (match['p'], match['t'])
        return (() if match['when'].lower() == 'blocks' else ('onatk:' + size,)) + (() if match['when'].lower() == 'becomes blocked' else ('onblk:' + size,))
    match = _STONE.match(line)
    if match:
        return ('stone:%s:%s' % ({'blocks or becomes blocked by': 'both', 'becomes blocked by': 'atk', 'blocks': 'blk'}[match['when'].lower()],
                                 (match['what'] or '').strip().lower()),)
    if _TOUCH.match(line):
        return ('deathtouch',)
    return ('lifelink',) if _LINK.match(line) else None


_PLAIN = ('flying', 'reach', 'first strike', 'double strike', 'deathtouch', 'trample', 'lifelink', 'vigilance', 'haste', 'menace', 'defender',
          'indestructible', 'hexproof', 'shroud', 'flash')
FLAGS = frozenset(WORDS) | {'skyward', 'ghost', 'charge'}


def marks_of(keywords):
    """So as marcas deste modulo (o conjunto quase sempre vem vazio)."""
    return frozenset(word for word in keywords if ':' in word or word in FLAGS)


def worth(keywords, power):
    """Quanto as marcas valem a mais numa criatura deste poder."""
    total = 0.0
    for word in keywords:
        if word in ('fear', 'intimidate', 'shadow', 'horsemanship') or word[:5] in ('walk:', 'only:', 'least'):
            total += 0.2 + power * 0.3
        elif word in ('skulk', 'ghost') or word[:6] == 'dodge:':
            total += 0.1 + power * 0.15
        elif word == 'infect':
            total += power * 0.8
        elif word in ('wither', 'charge', 'flanking') or word[:5] in ('onatk', 'onblk', 'stone', 'pro:W', 'pro:U', 'pro:B', 'pro:R', 'pro:G'):
            total += 0.4
        elif word == 'skyward':
            total -= 0.5
    return total


# ==================================================================== quem pode bloquear
def _is(kind, unit):
    """O bloqueador e o que a carta descreve?"""
    if kind[:5] == 'power' or kind[:5] == 'tough':
        value = unit.power if kind[0] == 'p' else unit.toughness
        return value <= int(kind[7:]) if kind[5:7] == '<=' else value >= int(kind[7:])
    how, _, what = kind.partition('=')
    if how == 'kw':
        return unit.has(what)
    if how == 'color':
        return what in unit.colors
    if how == 'sub':
        return what in unit.sorts
    if what == 'token':
        return unit.is_token
    colors = len(set(unit.colors) & set('WUBRG'))
    return {'artifact': 'artifact' in unit.sorts, 'legendary': 'legendary' in unit.sorts, 'multicolored': colors > 1, 'monocolored': colors == 1,
            'colorless': not colors}.get(what, False)


def _shielded(unit, source):
    """`unit` tem protecao contra `source`?"""
    for mark in unit.marks:
        if mark[:4] == 'pro:':
            what = mark[4:]
            if len(what) == 1:
                if what in source.colors:
                    return True
            elif what == 'creatures' or what == 'artifacts' and 'artifact' in source.sorts or what in source.sorts:
                return True
            elif what in ('multicolored', 'monocolored', 'colorless') and _is('is=' + what, source):
                return True
    return False


def evades(attacker, blocker):
    """Por que este bloqueador nao pode bloquear este atacante, ou ''. So e chamado quando um dos dois tem marca."""
    marks = attacker.marks
    if ('shadow' in marks) != ('shadow' in blocker.marks):
        return '%s tem sombra' % (attacker if 'shadow' in marks else blocker).name + (': só bloqueia e é bloqueada por quem tem' if marks else '')
    if 'skyward' in blocker.marks and not attacker.has('flying'):
        return '%s só bloqueia criatura com voar' % blocker.name
    if not marks:
        return ''
    metal = 'artifact' in blocker.sorts
    if 'fear' in marks and not metal and 'B' not in blocker.colors:
        return '%s tem medo: só bloqueia artefato ou criatura preta' % attacker.name
    if 'intimidate' in marks and not metal and not set(attacker.colors) & set(blocker.colors) & set('WUBRG'):
        return '%s intimida: só bloqueia artefato ou criatura da mesma cor' % attacker.name
    if 'horsemanship' in marks and 'horsemanship' not in blocker.marks:
        return '%s tem montaria' % attacker.name
    if 'skulk' in marks and blocker.power > attacker.power:
        return '%s não pode ser bloqueada por criatura de poder maior' % attacker.name
    for mark in marks:
        kind, _, what = mark.partition(':')
        if kind == 'walk' and what in blocker.home:
            return '%s tem travessia: o defensor controla %s' % (attacker.name, what)
        if kind == 'dodge' and (blocker.power < attacker.power if what == 'weaker' else _is(what, blocker)):
            return '%s não pode ser bloqueada por %s' % (attacker.name, blocker.name)
        if kind == 'only' and not any(_is(part, blocker) for part in what.split('|')):
            return '%s não pode ser bloqueada por %s' % (attacker.name, blocker.name)
    if 'protection' in attacker.keywords and _shielded(attacker, blocker):
        return '%s tem proteção contra %s' % (attacker.name, blocker.name)
    return ''


def limits_of(attacker):
    """(minimo, maximo) de bloqueadores."""
    least, most = 2 if attacker.has('menace') else 1, 99
    for mark in attacker.marks:
        if mark[:6] == 'least:':
            least = max(least, int(mark[6:]))
        elif mark[:5] == 'most:':
            most = min(most, int(mark[5:]))
    return least, most


def crowd(attacker, group):
    """Por que a quantidade de bloqueadores nao vale, ou ''."""
    least, most = limits_of(attacker)
    if len(group) < least:
        return '%s precisa de pelo menos %d bloqueadores' % (attacker.name, least)
    return '%s só pode ser bloqueada por uma criatura' % attacker.name if len(group) > most else ''


def lured(assign, attackers, blockers, allowed):
    """"Must be blocked if able" e "all creatures able to block ~ do so", nos bloqueios de um bot. allowed(atacante, grupo) confere a regra."""
    pulls = [(attacker, int(mark[5:])) for attacker in attackers for mark in attacker.marks if mark[:5] == 'lure:']
    if not pulls:
        return assign
    assign = {key: list(group) for key, group in assign.items()}
    for attacker, many in pulls:
        busy = {unit.id for key, group in assign.items() if key == attacker.id or many == 1 for unit in group}
        if many == 1 and assign.get(attacker.id):
            continue
        extra = sorted((unit for unit in blockers if unit.id not in busy and unit.can_block and not unit.tapped and allowed(attacker, unit)), key=lambda unit: unit.value)
        least, most = limits_of(attacker)
        extra = extra[:max(least, 1)] if many == 1 else extra[:most]
        if len(extra) + len(assign.get(attacker.id) or ()) < least:
            continue
        taken = {unit.id for unit in extra}
        for key in list(assign):
            if key != attacker.id:
                assign[key] = [unit for unit in assign[key] if unit.id not in taken]
        assign[attacker.id] = (assign.get(attacker.id) or []) + extra
    return {key: group for key, group in assign.items() if group}


# ==================================================================== a conta
def ready(attackers, blocked):
    """Poder e resistencia com o que so vale no bloqueio (bushido, flanquear, furia). -> (atacantes, bloqueios, vida perdida por afligir)."""
    out, blocks, drained = [], {}, 0
    for attacker in attackers:
        group = blocked[attacker.id]
        power = toughness = 0
        words = set()
        if group:
            for mark in attacker.marks:
                kind, _, rest = mark.partition(':')
                if kind == 'onatk':
                    p, t = rest.split(':')
                    power, toughness = power + int(p), toughness + int(t)
                elif kind == 'each':
                    p, t = rest.split(':')
                    power, toughness = power + int(p) * len(group), toughness + int(t) * len(group)
                elif kind == 'rampage':
                    power, toughness = power + int(rest) * (len(group) - 1), toughness + int(rest) * (len(group) - 1)
                elif kind == 'afflict':
                    drained += int(rest)
        if 'charge' in attacker.marks:
            words.add('first strike')
        out.append(replace(attacker, power=attacker.power + power, toughness=attacker.toughness + toughness, keywords=attacker.keywords | words)
                   if power or toughness or words else attacker)
        flank = 'flanking' in attacker.marks
        side = []
        for blocker in group:
            power = toughness = 0
            for mark in blocker.marks:
                if mark[:6] == 'onblk:':
                    p, t = mark[6:].split(':')
                    power, toughness = power + int(p), toughness + int(t)
            if flank and 'flanking' not in blocker.marks:
                power, toughness = power - 1, toughness - 1
            side.append(replace(blocker, power=blocker.power + power, toughness=blocker.toughness + toughness) if power or toughness else blocker)
        blocks[attacker.id] = side
    return out, blocks, drained


def safe(source, target):
    """O dano de `source` em `target` e evitado (protecao)?"""
    return bool(target.marks) and 'protection' in target.keywords and _shielded(target, source)


def stoned(attackers, blocked):
    """Quem morre no fim do combate por ter bloqueado, ou sido bloqueado por, um basilisco."""
    found = {}
    for attacker in attackers:
        for blocker in blocked[attacker.id]:
            for one, other, when in ((attacker, blocker, 'atk'), (blocker, attacker, 'blk')):
                for mark in one.marks:
                    if mark[:6] != 'stone:':
                        continue
                    _, side, spared = mark.split(':')
                    if side in ('both', when) and not (spared == 'non-wall' and 'Wall' in other.sorts or spared == 'nonblack' and 'B' in other.colors
                                                       or spared == 'nonartifact' and 'artifact' in other.sorts):
                        found[other.id] = one.name
    return found


# ==================================================================== nao morrer
_REGEN = re.compile(r'^(?P<cost>(?:\{[^}]+\})+)(?P<tap>, \{T\})?: Regenerate (?P<what>~|target creature|enchanted creature|equipped creature|target (?:artifact|[A-Z][a-z]+))$')


def regeneration(line):
    """('self' | 'any' | 'host' | subtipo, custo, vira?) de uma linha de regenerar paga so com mana, ou None."""
    match = _REGEN.match(line)
    if not match:
        return None
    what = match['what']
    cost = match['cost']
    tap = bool(match['tap'])
    if '{T}' in cost:
        cost, tap = cost.replace('{T}', ''), True
    who = 'self' if what == '~' else 'host' if what.endswith('ed creature') else 'any' if what == 'target creature' else what[7:]
    return who, cost, tap


def survives(actor, perm, inner=False):
    """A criatura de um BOT que ia ser destruida fica: armadura de umbra (a aura morre no lugar) ou regenerar, se der para pagar."""
    from .actor import actor_for_seat
    from .mana import pay_cost
    from .view import read_table
    from game.models import Game
    if perm.toughness <= 0:
        return False
    guard = next((extra for extra in perm.attachments if extra.info.umbra), None)
    if guard is not None:
        actor.ok('move_card', {'object_id': guard.id, 'zone': 'graveyard'}, inner=inner)
        actor.say('%s foi destruída no lugar de %s' % (guard.name, perm.name), 'manual', {'bot': True, 'seat': actor.seat, 'card': guard.name}, inner=inner)
        return True
    if not perm.info.regen and not any(extra.info.regen for extra in perm.attachments) and not actor_helps(actor, perm):
        return False
    game = Game.objects.get(id=actor.game_id)
    view = read_table(game, me=perm.seat)
    if not view.seats[perm.seat].is_bot:
        return False
    owner = actor_for_seat(game, perm.seat)
    for source in view.of(perm.seat):
        for who, cost, tap in source.info.regen:
            fits = (source.id == perm.id if who == 'self' else source.attached_to == perm.id if who == 'host' else who == 'any' and perm.is_creature
                    or who.lower() in perm.types or who in perm.info.subtypes)
            if not fits or tap and (source.tapped or source.is_creature and source.sick):
                continue
            if cost and not pay_cost(owner, game, cost, 'Regenerar %s' % perm.name, inner=inner, exclude=(source.id,)):
                continue
            ids = {perm.id} | ({source.id} if tap else set())
            owner.ok('bot_tap', {'object_ids': sorted(ids), 'tapped': True}, inner=inner)
            owner.say('regenerou %s%s' % (perm.name, '' if source.id == perm.id else ' com %s' % source.name), 'manual',
                      {'bot': True, 'seat': perm.seat, 'card': source.name}, inner=inner)
            return True
    return False


def actor_helps(actor, perm):
    """Ha na mesa quem regenere os outros? (uma leitura curta, antes de montar a mesa inteira)"""
    from game.models import GameObject
    return GameObject.objects.filter(game_id=actor.game_id, zone='battlefield', controller__seat_position=perm.seat, card__oracle_text__contains='Regenerate target').exists()
