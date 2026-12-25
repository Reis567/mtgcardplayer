"""BOT: aplica na mesa os efeitos que cards.py reconheceu, pelas acoes de mesa do bot.

Cada funcao devolve um pedaco de frase para o registro ("destruiu Sol Ring (de Reis)") e
acrescenta em `marks` as cartas envolvidas, para a tela mostrar com imagem. Quando o efeito
mexe em carta de um humano, a carta e movida pelo bot (o registro diz quem moveu) e o humano
pode ajustar a mao depois: a mesa continua manual.
"""
from . import seats as S
from .actor import BotActionFailed, actor_for_seat
from .brains import legal_targets_all
from .cards import KEYWORD_NAMES
from .view import read_table

ZONE_AFTER = {'destroy': 'graveyard', 'exile': 'exile', 'bounce': 'hand', 'damage': 'graveyard'}
VERB = {'destroy': 'destruiu', 'exile': 'exilou', 'bounce': 'devolveu para a mão', 'damage': 'matou'}
BASIC_NAMES = ('Plains', 'Island', 'Swamp', 'Mountain', 'Forest', 'Wastes')


def fresh(game_id, seat):
    from game.models import Game
    return read_table(Game.objects.get(id=game_id), me=seat)


def whose(view, perm, me):
    return '' if perm.seat == me else ' (de %s)' % view.seats[perm.seat].nickname


def mark(marks, perm, view=None):
    if marks is not None and perm is not None:
        marks.append({'id': perm.id, 'name': perm.name, 'image': perm.image, 'seat': perm.seat})


def remove_perm(actor, perm, how, inner=False):
    """Tira a permanente do campo. Comandante que morreria ou seria exilado volta para a zona de comando.

    Criatura que morre com uma aura do tipo Unhallowed Pact volta ao campo na hora (a aura vai para o
    cemiterio, ou volta presa nela no caso de Gift of Immortality)."""
    zone = ZONE_AFTER[how]
    if perm.is_commander and zone in ('graveyard', 'exile'):
        zone = 'command'
    guard = None
    if zone == 'graveyard' and how in ('destroy', 'damage') and not perm.is_token:
        guard = next((extra for extra in perm.attachments if extra.info.attach_return), None)
    actor.ok('move_card', {'object_id': perm.id, 'zone': zone}, inner=inner)
    if guard is not None:
        try:
            actor.ok('move_card', {'object_id': perm.id, 'zone': 'battlefield'}, inner=inner)
        except BotActionFailed:
            return zone
        try:
            if guard.info.attach_return == 'both':
                from game.models import Game
                owner = actor_for_seat(Game.objects.get(id=actor.game_id), guard.seat) or actor
                owner.ok('attach', {'object_id': guard.id, 'target_id': perm.id}, inner=inner)
            else:
                actor.ok('move_card', {'object_id': guard.id, 'zone': 'graveyard'}, inner=inner)
        except BotActionFailed:
            pass
        S.mark_fresh(actor.game_id, perm.seat, [perm.id])
        actor.say('%s morreu e voltou ao campo (%s)' % (perm.name, guard.name), 'manual',
                  {'bot': True, 'seat': actor.seat, 'card': perm.name, 'image': perm.image}, inner=inner)
    return zone


def pump_perm(game_id, perm_id, turn, power, toughness, keywords=()):
    """Anota o bonus de uma criatura ate o fim do turno (a leitura da mesa soma enquanto o turno for o mesmo)."""
    def apply(state):
        pumped = {key: value for key, value in (state.get('pump') or {}).items()
                  if isinstance(value, dict) and value.get('turn') == turn}
        old = pumped.get(str(perm_id)) or {}
        pumped[str(perm_id)] = {'turn': turn, 'power': int(old.get('power') or 0) + power,
                                'toughness': int(old.get('toughness') or 0) + toughness,
                                'keywords': sorted(set(old.get('keywords') or ()) | set(keywords))}
        state['pump'] = pumped
    S.change(game_id, apply)


def change_life(actor, seat, delta, inner=False):
    if delta:
        actor.ok('change_life', {'target_seat': seat, 'delta': int(delta)}, inner=inner)


class Applier:
    """Aplica os efeitos de UMA carta do bot."""

    def __init__(self, game_id, actor, brain, source_name, inner=False):
        self.game_id = game_id
        self.actor = actor
        self.brain = brain
        self.seat = actor.seat
        self.source = source_name
        self.inner = inner
        self.parts = []       # pedacos da frase do registro
        self.marks = []       # cartas envolvidas (para a tela)
        self.todo = []        # o que ficou para o humano aplicar

    def view(self):
        return fresh(self.game_id, self.seat)

    def ok(self, action, data=None):
        return self.actor.ok(action, data, inner=self.inner)

    def run(self, effects, spell=True):
        for effect in effects:
            try:
                handler = getattr(self, 'do_' + effect.kind)
            except AttributeError:
                continue
            handler(effect, spell)
        return self

    # ---- remocao
    def do_remove(self, effect, spell):
        view = self.view()
        target = self.brain.removal_target(view, effect)
        if target is None:
            if spell or effect.optional:
                if spell:
                    self.parts.append('não havia alvo')
                return
            target = self.brain.own_removal_target(view, effect)
            if target is None:
                return
        zone = remove_perm(self.actor, target, effect.how, self.inner)
        text = '%s %s%s' % (VERB[effect.how], target.name, whose(view, target, self.seat))
        if zone == 'command':
            text += ' (comandante: volta para a zona de comando)'
        self.parts.append(text)
        mark(self.marks, target)
        for rider in effect.riders:
            self.rider(view, target, rider)

    def rider(self, view, target, rider):
        owner = view.seats[target.seat]
        if rider.kind == 'gain':
            amount = rider.amount or (target.power if rider.how == 'power' else target.toughness)
            if amount > 0:
                change_life(self.actor, owner.seat, amount, self.inner)
                self.parts.append('%s ganhou %d de vida' % (owner.nickname, amount))
        elif rider.kind == 'tokens':
            ids = self.make_tokens(rider.token, for_seat=owner.seat)
            self.parts.append('%s recebeu %s' % (owner.nickname, token_text(rider.token)))
            if owner.is_bot:
                S.mark_fresh(self.game_id, owner.seat, ids)
        elif rider.kind == 'fetch':
            if owner.is_bot:
                other = actor_for_seat(view.game, owner.seat)
                names = fetch_lands(self.game_id, other, rider, self.inner)
                if names:
                    self.parts.append('%s buscou %s' % (owner.nickname, ', '.join(names)))
            else:
                self.todo.append('%s pode buscar um terreno básico na biblioteca e pôr em campo virado' % owner.nickname)

    def do_wipe(self, effect, spell):
        view = self.view()
        hit = legal_targets_all(view, effect.target, effect.how)
        if not hit:
            self.parts.append('não havia o que destruir')
            return
        for perm in hit:
            remove_perm(self.actor, perm, effect.how, self.inner)
            mark(self.marks, perm)
        names = ', '.join(perm.name for perm in hit[:8]) + ('...' if len(hit) > 8 else '')
        self.parts.append('%s tudo: %s' % (VERB[effect.how], names))
        if effect.gain:
            change_life(self.actor, self.seat, effect.gain * len(hit), self.inner)
            self.parts.append('ganhou %d de vida' % (effect.gain * len(hit)))

    # ---- dano
    def do_damage(self, effect, spell):
        view = self.view()
        amount = effect.amount
        if effect.to in ('each_creature', 'each_opp_creature', 'each_creature_player'):
            shrink = effect.how == 'shrink'       # -N/-N: indestrutivel nao salva
            dead = [perm for perm in view.field if perm.is_creature and perm.toughness <= amount
                    and (shrink or not perm.has('indestructible'))
                    and (effect.to != 'each_opp_creature' or perm.seat != self.seat)]
            for perm in dead:
                remove_perm(self.actor, perm, 'damage', self.inner)
                mark(self.marks, perm)
            names = ', '.join(perm.name for perm in dead[:8]) + ('...' if len(dead) > 8 else '')
            self.parts.append(('deu -%d/-%d a cada criatura%s' % (amount, amount, ': morreram ' + names if dead else ''))
                              if shrink else
                              'causou %d de dano a cada criatura%s' % (amount, ': morreram ' + names if dead else ''))
            if effect.to != 'each_creature_player':
                return
        if effect.to in ('each_opp', 'each_player', 'each_creature_player'):
            hit = [other for other in view.seats.values() if other.alive and (effect.to != 'each_opp' or other.seat != self.seat)]
            for other in hit:
                change_life(self.actor, other.seat, -amount, self.inner)
            self.parts.append('causou %d de dano a %s' % (amount, ', '.join(other.nickname for other in hit)))
            return
        choice = self.brain.burn_target(view, effect)
        if choice is None:
            if spell:
                self.parts.append('não havia alvo')
            return
        kind, target = choice
        verb = 'tirou %d de vida de' if effect.how == 'lose' else 'causou %d de dano a'
        if kind == 'player':
            change_life(self.actor, target, -amount, self.inner)
            self.parts.append((verb + ' %s') % (amount, view.seats[target].nickname))
            if effect.gain:
                change_life(self.actor, self.seat, effect.gain, self.inner)
                self.parts.append('ganhou %d de vida' % effect.gain)
            return
        mark(self.marks, target)
        if target.toughness <= amount and not target.has('indestructible'):
            zone = remove_perm(self.actor, target, 'damage', self.inner)
            self.parts.append('causou %d de dano a %s%s: morreu%s' % (
                amount, target.name, whose(view, target, self.seat), ' (volta para a zona de comando)' if zone == 'command' else ''))
        else:
            self.parts.append('causou %d de dano a %s%s: sobreviveu' % (amount, target.name, whose(view, target, self.seat)))

    def do_drain(self, effect, spell):
        view = self.view()
        others = view.opponents(self.seat)
        for other in others:
            change_life(self.actor, other.seat, -effect.amount, self.inner)
        if others:
            self.parts.append('cada oponente perdeu %d de vida' % effect.amount)
        if effect.gain:
            change_life(self.actor, self.seat, effect.gain, self.inner)
            self.parts.append('ganhou %d de vida' % effect.gain)

    # ---- cartas e vida
    def do_draw(self, effect, spell):
        drawn = 0
        for _ in range(effect.amount):
            result = (self.actor.inner if self.inner else self.actor.act)('draw_card', {})
            if not (isinstance(result, dict) and result.get('success')):
                break
            drawn += 1
        self.parts.append('comprou %d carta%s' % (drawn, '' if drawn == 1 else 's'))
        for rider in effect.riders:
            if rider.kind == 'lose':
                self.do_lose(rider, spell)
            elif rider.kind == 'discard':
                self.do_discard(rider, spell)

    def do_discard(self, effect, spell):
        view = self.view()
        gone = self.brain.discards(view, min(effect.amount, len(view.hand)))
        for card in gone:
            self.ok('move_card', {'object_id': card.id, 'zone': 'graveyard'})
            mark(self.marks, card)
        if gone:
            self.parts.append('descartou %s' % ', '.join(card.name for card in gone))

    def do_gain(self, effect, spell):
        change_life(self.actor, self.seat, effect.amount, self.inner)
        self.parts.append('ganhou %d de vida' % effect.amount)

    def do_lose(self, effect, spell):
        change_life(self.actor, self.seat, -effect.amount, self.inner)
        self.parts.append('perdeu %d de vida' % effect.amount)

    # ---- fichas, terrenos, cemiterio, marcadores
    def make_tokens(self, token, for_seat=None):
        result = self.ok('create_token', {
            'token_name': token['name'], 'token_type': token['type'], 'token_power': token['power'],
            'token_toughness': token['toughness'], 'token_colors': token['colors'],
            'token_abilities': token['abilities'], 'count': token['count'], 'is_tapped': bool(token.get('tapped')),
            'row': token.get('row') or 'creatures',
        })
        ids = result.get('token_ids') or []
        if for_seat is not None and for_seat != self.seat:
            for token_id in ids:
                self.ok('move_card', {'object_id': token_id, 'zone': 'battlefield', 'target_seat': for_seat})
        return ids

    def do_tokens(self, effect, spell):
        ids = self.make_tokens(effect.token)
        S.mark_fresh(self.game_id, self.seat, ids)
        self.parts.append('criou %s' % token_text(effect.token))

    def do_fetch(self, effect, spell):
        names = fetch_lands(self.game_id, self.actor, effect, self.inner)
        if names:
            where = {'battlefield': 'para o campo', 'hand': 'para a mão', 'split': 'um para o campo e outro para a mão'}[effect.to]
            self.parts.append('buscou %s (%s)' % (', '.join(names), where))
        else:
            self.parts.append('procurou terreno na biblioteca e não achou')

    def do_recur(self, effect, spell):
        view = self.view()
        chosen = self.brain.recur_choice(view, effect.amount)
        for card in chosen:
            self.ok('move_card', {'object_id': card.id, 'zone': effect.to})
            mark(self.marks, card)
        if chosen:
            if effect.to == 'battlefield':
                S.mark_fresh(self.game_id, self.seat, [card.id for card in chosen])
            where = 'para o campo' if effect.to == 'battlefield' else 'para a mão'
            self.parts.append('devolveu do cemitério %s: %s' % (where, ', '.join(card.name for card in chosen)))
        elif spell:
            self.parts.append('não havia criatura no cemitério')

    # ---- bonus ate o fim do turno
    def do_pump(self, effect, spell):
        view = self.view()
        turn = view.turn
        bonus = '+%d/+%d' % (effect.power, effect.toughness)
        if effect.keywords:
            bonus += ' e ' + ', '.join(KEYWORD_NAMES.get(word, word) for word in effect.keywords)
        if effect.on == 'team':
            def apply(mine):
                old = mine.get('temp') if isinstance(mine.get('temp'), dict) and mine['temp'].get('turn') == turn else {}
                mine['temp'] = {'turn': turn, 'power': int(old.get('power') or 0) + effect.power,
                                'toughness': int(old.get('toughness') or 0) + effect.toughness,
                                'keywords': sorted(set(old.get('keywords') or ()) | set(effect.keywords))}
            S.change_seat(self.game_id, self.seat, apply)
            self.parts.append('as criaturas dele ganham %s até o fim do turno' % bonus)
            return
        target = self.brain.pump_target(view, effect)
        if target is None:
            if spell:
                self.parts.append('não havia criatura para receber o bônus')
            return
        pump_perm(self.game_id, target.id, turn, effect.power, effect.toughness, effect.keywords)
        mark(self.marks, target)
        self.parts.append('%s ganha %s até o fim do turno' % (target.name, bonus))

    def do_counters(self, effect, spell, own_id=None):
        view = self.view()
        if effect.on == 'each':
            targets = view.creatures(self.seat)
        elif effect.on == 'self':
            targets = [perm for perm in view.field if perm.id == str(getattr(self, 'self_id', ''))]
        else:
            best = self.brain.buff_target(view)
            targets = [best] if best is not None else []
        for perm in targets:
            for _ in range(effect.amount):
                self.ok('add_counter', {'object_id': perm.id, 'counter_type': '+1/+1'})
        if targets:
            self.parts.append('pôs %d marcador%s +1/+1 em %s' % (
                effect.amount, '' if effect.amount == 1 else 'es', ', '.join(perm.name for perm in targets[:6])))


def token_text(token):
    count = token['count']
    stats = '%s/%s ' % (token['power'], token['toughness']) if token.get('power') not in ('', None) else ''
    return '%s%s%s' % ('%dx ' % count if count > 1 else '', stats, token['name'])


def fetch_lands(game_id, actor, effect, inner=False):
    """Procura terrenos na biblioteca do proprio bot. Devolve os nomes dos que achou."""
    from game.models import GameObject
    library = list(GameObject.objects.filter(game_id=game_id, owner=actor.gp, zone='library').select_related('card'))
    have = {}
    for obj in GameObject.objects.filter(game_id=game_id, controller=actor.gp, zone='battlefield').select_related('card'):
        if obj.card is not None and 'Land' in (obj.card.type_line or '').split(' // ')[0]:
            for word in BASIC_NAMES:
                if word in obj.card.type_line:
                    have[word] = have.get(word, 0) + 1

    def fits(card):
        type_line = (card.type_line or '').split(' // ')[0]
        if 'Land' not in type_line.split('—')[0]:
            return False
        if effect.how != 'typed' and 'Basic' not in type_line:
            return False
        if effect.land_types:
            return any(word in type_line for word in effect.land_types)
        return True

    options = [obj for obj in library if obj.card is not None and fits(obj.card)]
    # Primeiro o tipo de terreno que o bot menos tem
    options.sort(key=lambda obj: min([have.get(word, 0) for word in BASIC_NAMES if word in obj.card.type_line] or [99]))
    chosen = []
    seen_names = {}
    for obj in options:
        if len(chosen) >= effect.amount:
            break
        # varia os tipos quando busca mais de um
        if seen_names.get(obj.card.name, 0) and len({o.card.name for o in options}) > len(seen_names):
            continue
        seen_names[obj.card.name] = seen_names.get(obj.card.name, 0) + 1
        chosen.append(obj)
    for obj in options:
        if len(chosen) >= effect.amount:
            break
        if obj not in chosen:
            chosen.append(obj)
    names = []
    for index, obj in enumerate(chosen):
        to_field = effect.to == 'battlefield' or (effect.to == 'split' and index == 0)
        actor.ok('move_card', {'object_id': str(obj.id), 'zone': 'battlefield' if to_field else 'hand'}, inner=inner)
        if to_field and effect.tapped:
            actor.ok('bot_tap', {'object_ids': [str(obj.id)], 'tapped': True}, inner=inner)
        names.append(obj.card.name)
    (actor.inner if inner else actor.act)('shuffle_library', {})
    return names


__all__ = ['Applier', 'remove_perm', 'change_life', 'fetch_lands', 'fresh', 'BotActionFailed']
