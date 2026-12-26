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

    def died(self, unit):
        return unit.id in self.dead


def can_block(blocker, attacker):
    """O bloqueador pode bloquear este atacante? (so o que as palavras-chave dizem)"""
    if blocker.tapped or not blocker.can_block or blocker.has('cant_block'):
        return False
    if attacker.has('unblockable'):
        return False
    if attacker.has('flying') and not (blocker.has('flying') or blocker.has('reach')):
        return False
    return True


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
    if attacker.has('menace') and len(blockers) == 1:
        return '%s tem ameaçar: precisa de dois bloqueadores ou nenhum' % attacker.name
    return ''


def _lethal(unit, marked, deathtouch):
    """Dano que falta para matar a criatura."""
    if deathtouch:
        return 0 if marked.get(unit.id, 0) > 0 else 1
    return max(0, unit.toughness - marked.get(unit.id, 0))


def _strikes(unit, first_step):
    if unit.has('double strike'):
        return True
    return unit.has('first strike') == first_step


def resolve(attackers, blocks, defender_seat=None):
    """attackers: lista de Unit. blocks: {id do atacante: [Unit bloqueadores]}.

    Devolve Outcome. A ordem em que o atacante distribui o dano entre varios bloqueadores e
    escolhida para matar o maximo (o que pede menos dano primeiro)."""
    out = Outcome()
    marked = out.damage
    touched = set()          # quem recebeu dano de toque mortifero
    alive = {unit.id: unit for unit in attackers}
    for group in blocks.values():
        for blocker in group:
            alive[blocker.id] = blocker
    blocked = {attacker.id: list(blocks.get(attacker.id) or []) for attacker in attackers}

    def deal(source, target, amount):
        if amount <= 0:
            return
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
        out.player_damage += amount
        out.unblocked[source.id] = out.unblocked.get(source.id, 0) + amount
        if source.is_commander:
            out.commander_damage[source.id] = out.commander_damage.get(source.id, 0) + amount
        if source.has('lifelink'):
            out.lifelink[source.seat] = out.lifelink.get(source.seat, 0) + amount

    def sweep():
        for unit in list(alive.values()):
            # Resistencia que so o texto da carta define: a conta nao da a criatura por morta (so toque mortifero)
            guess = 'toughness' in unit.unknown
            dead = unit.toughness <= 0 and not guess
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
            was_blocked = bool(group)
            living = [blocker for blocker in group if blocker.id in alive]
            if _strikes(attacker, first_step) and attacker.power > 0:
                if not was_blocked:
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
    out.killed_by = {unit_id: name for unit_id, name in out.killed_by.items() if unit_id in out.dead}
    return out


def swing_value(outcome, attackers, blocks, life_weight=1.0):
    """Saldo do combate do ponto de vista de quem ATACA: o que matou menos o que perdeu, mais o dano."""
    total = outcome.player_damage * life_weight
    for attacker in attackers:
        if attacker.id in outcome.dead:
            total -= attacker.value
    for group in blocks.values():
        for blocker in group:
            if blocker.id in outcome.dead:
                total += blocker.value
    return total
