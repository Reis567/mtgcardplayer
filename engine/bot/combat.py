"""BOT: conta de combate (sem Django).

Recebe criaturas ja com poder, resistencia e palavras-chave finais (quem soma marcadores,
equipamentos e ajustes do jogador e view.py / fight.py) e devolve o que aconteceria: dano
no jogador, dano de comandante, quem morre, vida ganha por vinculo com a vida.

Palavras-chave tratadas: voar, alcance, iniciativa, golpe duplo, toque mortifero, atropelar,
vinculo com a vida, ameacar, indestrutivel, defensor, imbloqueavel e "nao bloqueia".
Vigilancia e impeto sao de quem declara o ataque (virar ou nao, poder atacar ou nao).
Protecao, resguardo, regeneracao e prevencao de dano NAO sao tratados.
"""
from dataclasses import dataclass, field

from . import prints


@dataclass
class Unit:
    id: str
    name: str = ''
    power: int = 0
    toughness: int = 0
    keywords: frozenset = frozenset()
    seat: int = 0
    tapped: bool = False
    is_commander: bool = False
    is_token: bool = False
    value: float = 0.0
    can_attack: bool = True
    can_block: bool = True
    image: str = ''
    unknown: frozenset = frozenset()     # 'power' / 'toughness' que o texto da carta define e a mesa nao sabe calcular
    note: str = ''                       # BONUS: de quem e o bonus que a mesa nao calcula
    spark: float = 0.0                   # motors.sparks: quanto vale o gatilho de ele atacar
    bite: float = 0.0                    # ...e o de ele causar dano de combate ao jogador
    marks: frozenset = frozenset()       # prints.marks_of: medo, travessia, bushido, protecao de cor...
    colors: str = ''
    sorts: frozenset = frozenset()       # tipos e subtipos
    home: frozenset = frozenset()        # o que quem controla tem em campo (travessia de terreno)
    aim: str = ''                        # DUELO: id do planeswalker ou da batalha que ele ataca ('' = o jogador)
    prize: tuple = None                  # (marcadores que faltam, quanto vale tirar todos) do que ele ataca, para a nota dos bots
    hurt: int = 0                        # DUELO: dano ja marcado nela neste turno

    def has(self, keyword):
        return keyword in self.keywords


@dataclass
class Outcome:
    player_damage: int = 0                               # dano total no jogador defensor
    commander_damage: dict = field(default_factory=dict)  # atacante comandante -> dano no jogador
    unblocked: dict = field(default_factory=dict)        # atacante -> dano que passou
    dead: set = field(default_factory=set)               # ids de quem morre (dos dois lados)
    damage: dict = field(default_factory=dict)           # id -> dano marcado
    lifelink: dict = field(default_factory=dict)         # assento -> vida ganha
    killed_by: dict = field(default_factory=dict)        # id morto -> nome de quem matou
    poison: int = 0                                      # marcadores de veneno (infectar)
    drained: int = 0                                     # vida perdida, sem ser dano (afligir)
    shrunk: dict = field(default_factory=dict)           # id -> marcadores -1/-1 (definhar, infectar)
    struck: dict = field(default_factory=dict)           # DUELO: planeswalker ou batalha -> dano que levou
    aimed: dict = field(default_factory=dict)            # DUELO: atacante -> dano no planeswalker ou na batalha

    def died(self, unit):
        return unit.id in self.dead


PARTIAL = 0.6          # o planeswalker que so perde lealdade ainda vai usar a habilidade de novo


def can_block(blocker, attacker):
    """O bloqueador pode bloquear este atacante? (so o que as palavras-chave dizem)"""
    if blocker.tapped or not blocker.can_block or blocker.has('cant_block'):
        return False
    if attacker.has('unblockable'):
        return False
    if attacker.has('flying') and not (blocker.has('flying') or blocker.has('reach')):
        return False
    return not ((attacker.marks or blocker.marks) and prints.evades(attacker, blocker))


def block_problem(attacker, blockers):
    """Motivo (em portugues) de um bloqueio nao valer pelas palavras-chave, ou ''."""
    for blocker in blockers:
        if blocker.tapped:
            return '%s está virada' % blocker.name
        if not blocker.can_block or blocker.has('cant_block'):
            return '%s não pode bloquear' % blocker.name
        if attacker.has('unblockable'):
            return '%s não pode ser bloqueada' % attacker.name
        if attacker.has('flying') and not (blocker.has('flying') or blocker.has('reach')):
            return '%s voa: só bloqueia quem tem voar ou alcance' % attacker.name
        why = prints.evades(attacker, blocker) if attacker.marks or blocker.marks else ''
        if why:
            return why
    if attacker.has('menace') and len(blockers) == 1:
        return '%s tem ameaçar: precisa de dois bloqueadores ou nenhum' % attacker.name
    return prints.crowd(attacker, blockers) if attacker.marks else ''


def _lethal(unit, marked, deathtouch):
    """Dano que falta para matar a criatura."""
    if deathtouch:
        return 0 if marked.get(unit.id, 0) > 0 else 1
    return max(0, unit.toughness - marked.get(unit.id, 0))


def _strikes(unit, first_step):
    if unit.has('double strike'):
        return True
    return unit.has('first strike') == first_step


def resolve(attackers, blocks, defender_seat=None, held=()):
    """attackers: lista de Unit. blocks: {id do atacante: [Unit bloqueadores]}.

    Devolve Outcome. A ordem em que o atacante distribui o dano entre varios bloqueadores e
    escolhida para matar o maximo (o que pede menos dano primeiro).
    held: atacantes que foram bloqueados e ficaram sem bloqueador (ele saiu do campo): seguem bloqueados."""
    out = Outcome()
    marked, shrunk = out.damage, out.shrunk
    touched = set()          # quem recebeu dano de toque mortifero
    blocked = {attacker.id: list(blocks.get(attacker.id) or []) for attacker in attackers}
    special = any(unit.marks for unit in attackers) or any(unit.marks for group in blocked.values() for unit in group)
    if special:
        attackers, blocked, out.drained = prints.ready(attackers, blocked)
    alive = {unit.id: unit for unit in attackers}
    for group in blocked.values():
        for blocker in group:
            alive[blocker.id] = blocker
    before = {unit.id: unit.hurt for unit in alive.values() if unit.hurt > 0}
    marked.update(before)

    def deal(source, target, amount):
        if amount <= 0 or special and prints.safe(source, target):
            return
        if special and ('wither' in source.marks or 'infect' in source.marks):
            shrunk[target.id] = shrunk.get(target.id, 0) + amount
        marked[target.id] = marked.get(target.id, 0) + amount
        if source.has('deathtouch'):
            touched.add(target.id)
        if source.has('lifelink'):
            out.lifelink[source.seat] = out.lifelink.get(source.seat, 0) + amount
        if target.id not in out.killed_by:
            out.killed_by[target.id] = source.name

    def hit_player(source, amount):
        if amount <= 0:
            return
        if source.aim:
            out.struck[source.aim] = out.struck.get(source.aim, 0) + amount
            out.aimed[source.id] = out.aimed.get(source.id, 0) + amount
            if source.has('lifelink'):
                out.lifelink[source.seat] = out.lifelink.get(source.seat, 0) + amount
            return
        if 'infect' in source.marks:
            out.poison += amount
        else:
            out.player_damage += amount
        out.unblocked[source.id] = out.unblocked.get(source.id, 0) + amount
        if source.is_commander and 'infect' not in source.marks:      # 10 de veneno chega sempre antes de 21
            out.commander_damage[source.id] = out.commander_damage.get(source.id, 0) + amount
        if source.has('lifelink'):
            out.lifelink[source.seat] = out.lifelink.get(source.seat, 0) + amount

    def sweep():
        for unit in list(alive.values()):
            # Resistencia que so o texto da carta define: a conta nao da a criatura por morta (so toque mortifero)
            guess = 'toughness' in unit.unknown
            dead = unit.toughness - shrunk.get(unit.id, 0) <= 0 and not guess
            if not dead and not unit.has('indestructible'):
                dead = (marked.get(unit.id, 0) >= unit.toughness and not guess) or unit.id in touched
            if dead:
                out.dead.add(unit.id)
                del alive[unit.id]

    needs_first = any(
        unit.has('first strike') or unit.has('double strike')
        for unit in list(attackers) + [b for group in blocked.values() for b in group])
    for first_step in ((True, False) if needs_first else (False,)):
        pending = []
        for attacker in attackers:
            if attacker.id not in alive:
                continue
            group = blocked[attacker.id]
            was_blocked = bool(group) or attacker.id in held
            living = [blocker for blocker in group if blocker.id in alive]
            if _strikes(attacker, first_step) and attacker.power > 0:
                if not was_blocked or 'ghost' in attacker.marks:
                    pending.append(('player', attacker, None, attacker.power))
                else:
                    left = attacker.power
                    touch = attacker.has('deathtouch')
                    order = sorted(living, key=lambda unit: (_lethal(unit, marked, touch), -unit.value))
                    for index, blocker in enumerate(order):
                        need = _lethal(blocker, marked, touch)
                        last = index == len(order) - 1
                        give = min(left, need) if (attacker.has('trample') or not last) else left
                        if give > 0:
                            pending.append(('unit', attacker, blocker, give))
                            left -= give
                    if left > 0 and attacker.has('trample'):
                        pending.append(('player', attacker, None, left))
            for blocker in living:
                if _strikes(blocker, first_step) and blocker.power > 0:
                    pending.append(('unit', blocker, attacker, blocker.power))
        for kind, source, target, amount in pending:
            if kind == 'player':
                hit_player(source, amount)
            else:
                deal(source, target, amount)
        sweep()
    if special:
        for unit_id, name in prints.stoned(attackers, blocked).items():
            unit = alive.get(unit_id)
            if unit is not None and not unit.has('indestructible'):
                out.dead.add(unit_id)
                out.killed_by[unit_id] = name
    for unit_id, amount in before.items():     # so o dano deste combate
        marked[unit_id] -= amount
        if not marked[unit_id]:
            del marked[unit_id]
    out.killed_by = {unit_id: name for unit_id, name in out.killed_by.items() if unit_id in out.dead}
    return out


def spoils(outcome, attackers):
    """Quanto vale o dano que foi para planeswalkers e batalhas: derrubar vale tudo, tirar uma parte vale menos."""
    if not outcome.struck:
        return 0.0
    prizes = {unit.aim: unit.prize for unit in attackers if unit.aim and unit.prize}
    total = 0.0
    for target, amount in outcome.struck.items():
        left, worth = prizes.get(target) or (0, 0.0)
        if left > 0:
            total += worth if amount >= left else PARTIAL * worth * amount / left
    return total


def swing_value(outcome, attackers, blocks, life_weight=1.0):
    """Saldo do combate do ponto de vista de quem ATACA: o que matou menos o que perdeu, mais o dano."""
    total = (outcome.player_damage + outcome.drained + 3 * outcome.poison) * life_weight
    for attacker in attackers:
        if attacker.id in outcome.dead:
            total -= attacker.value
    for group in blocks.values():
        for blocker in group:
            if blocker.id in outcome.dead:
                total += blocker.value
    return total
