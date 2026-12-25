"""BOT: aplica na mesa os efeitos que cards.py reconheceu, pelas acoes de mesa do bot.

Cada funcao devolve um pedaco de frase para o registro ("destruiu Sol Ring (de Reis)") e
acrescenta em `marks` as cartas envolvidas, para a tela mostrar com imagem. Quando o efeito
mexe em carta de um humano, a carta e movida pelo bot (o registro diz quem moveu) e o humano
pode ajustar a mao depois: a mesa continua manual.
"""
from dataclasses import replace

from . import seats as S
from .actor import BotActionFailed, actor_for_seat
from .brains import (HOLD, NEG, creature_value, creature_value_of_card, legal_targets, legal_targets_all, life_weight,
                     perm_value)
from .cards import KEYWORD_NAMES, Filter, card_matches
from .view import count_value, filter_match, library_cards, read_table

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
        self.skipped = []     # efeitos sem aplicador (nao deveria acontecer): quem chama manda para o registro
        self.failed = False   # um custo adicional nao pode ser pago: nada mais foi aplicado
        self.choices = Choices(brain)
        self.self_id = ''     # a carta ou permanente dona dos efeitos (quem chama preenche)

    def view(self):
        return fresh(self.game_id, self.seat)

    def ok(self, action, data=None):
        return self.actor.ok(action, data, inner=self.inner)

    def run(self, effects, spell=True):
        effects = list(effects)
        # Custo adicional primeiro: se nao der para pagar, a magica nao faz nada
        for effect in [effect for effect in effects if effect.cost]:
            if not self.pay(effect, spell):
                self.failed = True
                self.parts.append('não conseguiu pagar o custo adicional')
                return self
        for effect in effects:
            if effect.cost:
                continue
            handler = getattr(self, 'do_' + effect.kind, None)
            if handler is None:
                self.skipped.append(effect)
                continue
            handler(effect, spell)
        return self

    def pay(self, effect, spell):
        """Paga um custo adicional. False se nao deu (nada foi mexido)."""
        if effect.kind == 'choice':
            options = sorted(effect.riders, key=lambda option: value_of(self.brain, self.view(), option, spell), reverse=True)
            return any(self.pay(option, spell) for option in options)
        view = self.view()
        if effect.kind == 'sacrifice':
            return self.do_sacrifice(effect, spell)
        if effect.kind == 'discard':
            if len(view.hand) < effect.amount:
                return False
            self.do_discard(effect, spell)
            return True
        if effect.kind == 'lose':
            if view.my.life <= effect.amount:
                return False
            change_life(self.actor, self.seat, -effect.amount, self.inner)
            self.parts.append('pagou %d de vida' % effect.amount)
            return True
        return False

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
        # "ate N alvos": os outros so se forem do oponente (nunca e obrigado a mirar o proprio lado)
        for _ in range(max(0, effect.amount - 1)):
            view = self.view()
            target = self.brain.removal_target(view, effect)
            if target is None:
                break
            zone = remove_perm(self.actor, target, effect.how, self.inner)
            self.parts.append('%s %s%s%s' % (VERB[effect.how], target.name, whose(view, target, self.seat),
                                             ' (comandante: volta para a zona de comando)' if zone == 'command' else ''))
            mark(self.marks, target)

    def rider(self, view, target, rider):
        owner = view.seats[target.seat]
        if rider.kind == 'lose':
            amount = rider.amount or (0 if target.is_token else int(target.info.cmc or 0))
            if amount > 0:
                change_life(self.actor, self.seat, -amount, self.inner)
                self.parts.append('perdeu %d de vida' % amount)
        elif rider.kind == 'gain':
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
            dead = [perm for perm in view.field if perm.is_creature and perm.dies_to(amount)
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
        if target.dies_to(amount) and not target.has('indestructible'):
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
            if effect.to == 'battlefield':
                self.arrive(card)
            else:
                self.ok('move_card', {'object_id': card.id, 'zone': effect.to})
            mark(self.marks, card)
        if chosen:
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

    # ================================================================ rodada 4
    def arrive(self, card, tapped=False):
        """Uma permanente entra em campo por efeito (busca, cemiterio): o mesmo que a carta manda ao entrar
        quando e conjurada (virada, marcadores, lealdade, aura, efeitos de entrada)."""
        info = card.info
        self.ok('move_card', {'object_id': card.id, 'zone': 'battlefield'})
        S.mark_fresh(self.game_id, self.seat, [card.id])
        if tapped or info.enters_tapped:
            self.ok('bot_tap', {'object_ids': [card.id], 'tapped': True})
        for _ in range(min(info.etb_counters if info.etb_counters != 77 else 0, 20)):
            self.ok('add_counter', {'object_id': card.id, 'counter_type': '+1/+1'})
        if 'planeswalker' in info.types and info.loyalty:
            self.ok('bot_tap', {'object_ids': [], 'counter': {'object_id': card.id, 'type': 'loyalty', 'value': info.loyalty}})
        if info.aura:
            view = self.view()
            target = self.brain.lock_target(view) if info.attach_lock else self.brain.buff_target(view)
            if target is None:
                self.ok('move_card', {'object_id': card.id, 'zone': 'graveyard'})
                self.parts.append('%s sem criatura para encantar: foi para o cemitério' % info.name)
                return
            self.ok('attach', {'object_id': card.id, 'target_id': target.id})
            self.parts.append('%s encantou %s%s' % (info.name, target.name, whose(view, target, self.seat)))
            mark(self.marks, target)
        if info.chooses_type:
            tribe = creature_type_choice(self.view())
            if tribe:
                note_choice(self.game_id, self.seat, card.id, tribe)
                self.parts.append('%s: tipo escolhido %s' % (info.name, tribe))
        if info.land_drops:
            def more(mine):
                mine['extra_land'] = int(mine.get('extra_land') or 0) + info.land_drops
            S.change_seat(self.game_id, self.seat, more)
        if info.etb:
            from . import triggers
            triggers.etb_done(self.game_id, card.id)      # CEREBRO: aplicado aqui, o gatilho nao repete
            inner = Applier(self.game_id, self.actor, self.brain, info.name, inner=self.inner)
            inner.self_id = card.id
            inner.run(info.etb, spell=False)
            self.parts.extend('%s: %s' % (info.name, part) for part in inner.parts)
            self.marks.extend(inner.marks)
            self.todo.extend(inner.todo)

    def bury(self, perm):
        """Sacrificio: vai para o cemiterio do dono (comandante volta para a zona de comando)."""
        self.ok('move_card', {'object_id': perm.id, 'zone': 'command' if perm.is_commander else 'graveyard'})
        mark(self.marks, perm)

    # ---- sacrificio proprio (custo ou efeito) e sacrificio forcado
    def do_sacrifice(self, effect, spell):
        view = self.view()
        options = own_matching(view, effect.target, exclude=self.self_id)
        if len(options) < effect.amount:
            return False
        chosen = pick(self.choices.ask('sacrifice_choice', view, effect, options), options, effect.amount)
        if len(chosen) < effect.amount:
            chosen = sorted(options, key=perm_value)[:effect.amount]
        for perm in chosen:
            self.bury(perm)
        self.parts.append('sacrificou %s' % ', '.join(perm.name for perm in chosen))
        return True

    def do_choice(self, effect, spell):
        view = self.view()
        best = max(effect.riders, key=lambda option: value_of(self.brain, view, option, spell))
        handler = getattr(self, 'do_' + best.kind, None)
        if handler is None:
            self.skipped.append(best)
        else:
            handler(best, spell)

    def do_edict(self, effect, spell):
        view = self.view()
        if effect.who == 'target':
            seat = self.choices.ask('edict_seat', view, effect)
            victims = [view.seats[seat]] if seat in view.seats else []
            if not victims:
                if spell:
                    self.parts.append('não havia alvo')
                return
        else:
            victims = [other for other in view.seats.values() if other.alive
                       and (effect.who == 'each_player' or other.seat != self.seat)]
        what = effect.target.describe()
        for victim in victims:
            options = [perm for perm in view.of(victim.seat) if filter_match(effect.target, perm, None)]
            if not options:
                self.parts.append('%s não tinha o que sacrificar' % victim.nickname)
                continue
            if victim.is_bot or len(options) <= effect.amount:
                # Bot escolhe o que menos vale para ele; humano sem escolha (tem so isso) sacrifica o que tem
                if victim.seat == self.seat:
                    chosen = pick(self.choices.ask('sacrifice_choice', view, effect, options), options, effect.amount)
                else:
                    chosen = []
                if len(chosen) < min(effect.amount, len(options)):
                    chosen = sorted(options, key=perm_value)[:effect.amount]
                for perm in chosen:
                    self.bury(perm)
                self.parts.append('%s sacrificou %s' % (victim.nickname, ', '.join(perm.name for perm in chosen)))
            else:
                self.todo.append('%s sacrifica %d %s (a escolha é dele)' % (victim.nickname, effect.amount, what))
                self.parts.append('%s precisa sacrificar %d %s' % (victim.nickname, effect.amount, what))

    def do_fight(self, effect, spell):
        view = self.view()
        mine, theirs = fighters(view)
        choice = self.choices.ask('fight_choice', view, effect, mine, theirs) if mine and theirs else None
        if not choice or choice[0] not in mine or choice[1] not in theirs:
            if spell:
                self.parts.append('não havia alvo')
            return
        own, other = choice
        mark(self.marks, own)
        mark(self.marks, other)
        text = '%s %s %s%s' % (own.name, 'lutou com' if effect.how == 'fight' else 'causou %d de dano a' % own.power,
                               other.name, whose(view, other, self.seat))
        dead = []
        if kills(own, other):
            zone = remove_perm(self.actor, other, 'damage', self.inner)
            dead.append(other.name + (' (volta para a zona de comando)' if zone == 'command' else ''))
        if effect.how == 'fight' and kills(other, own):
            zone = remove_perm(self.actor, own, 'damage', self.inner)
            dead.append(own.name + (' (volta para a zona de comando)' if zone == 'command' else ''))
        self.parts.append(text + (': morreu ' + ', '.join(dead) if dead else ': ninguém morreu'))

    # ---- biblioteca: buscar, olhar o topo, triturar
    def shuffle(self):
        (self.actor.inner if self.inner else self.actor.act)('shuffle_library', {})

    def do_tutor(self, effect, spell):
        view = self.view()
        options = tutor_options(view, effect)
        chosen = pick(self.choices.ask('tutor_choice', view, effect, options), options, effect.amount) if options else []
        if not chosen:
            self.shuffle()
            self.parts.append('procurou na biblioteca e não achou')
            return
        shown = effect.how == 'reveal' or effect.to in ('battlefield', 'graveyard')
        names = ', '.join(card.name for card in chosen) if shown else (
            'uma carta' if len(chosen) == 1 else '%d cartas' % len(chosen))
        if effect.to == 'top':
            self.shuffle()
            self.ok('put_top', {'object_id': chosen[0].id})
            self.parts.append('buscou %s e pôs no topo da biblioteca' % names)
        else:
            for card in chosen:
                if effect.to == 'battlefield':
                    self.arrive(card, tapped=effect.tapped)
                else:
                    self.ok('move_card', {'object_id': card.id, 'zone': effect.to})
            self.shuffle()
            self.parts.append('buscou %s (%s)' % (names, {'hand': 'para a mão', 'battlefield': 'para o campo',
                                                          'graveyard': 'para o cemitério'}[effect.to]))
        if shown:
            for card in chosen:
                mark(self.marks, card)
            if effect.to in ('hand', 'top'):
                from . import memory
                memory.learn(self.game_id, self.seat, [card.id for card in chosen], effect.to)     # CEREBRO: todos viram

    def do_regrow(self, effect, spell):
        view = self.view()
        options = regrow_options(view, effect)
        if effect.amount >= 99:
            chosen = options
        else:
            chosen = pick(self.choices.ask('grave_choice', view, effect, options), options, effect.amount) if options else []
        if not chosen:
            if spell:
                self.parts.append('não havia carta no cemitério para devolver')
            return
        for card in chosen:
            if effect.to == 'battlefield':
                self.arrive(card, tapped=effect.tapped)
            else:
                self.ok('move_card', {'object_id': card.id, 'zone': 'hand'})
            mark(self.marks, card)
        self.parts.append('devolveu do cemitério %s: %s' % (
            'para o campo' if effect.to == 'battlefield' else 'para a mão', ', '.join(card.name for card in chosen)))
        for rider in effect.riders:
            if rider.kind == 'lose':
                amount = rider.amount or sum(int(card.info.cmc or 0) for card in chosen)
                if amount > 0:
                    change_life(self.actor, self.seat, -amount, self.inner)
                    self.parts.append('perdeu %d de vida' % amount)

    def do_scry(self, effect, spell):
        view = self.view()
        top = library_cards(view)[:effect.amount]
        if not top:
            return
        away = pick(self.choices.ask('scry_choice', view, effect, top), top, len(top))
        for card in away:
            if effect.how == 'surveil':
                self.ok('move_card', {'object_id': card.id, 'zone': 'graveyard'})
                mark(self.marks, card)
            else:
                self.ok('put_bottom', {'object_id': card.id})
        looked = 'a carta do topo' if len(top) == 1 else 'as %d cartas do topo' % len(top)
        if effect.how == 'surveil':
            self.parts.append('olhou %s%s' % (looked, ': %s para o cemitério' % ', '.join(card.name for card in away)
                                              if away else ' e deixou no topo'))
        else:
            self.parts.append('olhou %s%s' % (looked, ': %d para o fundo' % len(away) if away else ' e deixou no topo'))

    def do_topdeck(self, effect, spell):
        view = self.view()
        count = min(effect.amount, len(view.hand))
        chosen = pick(self.choices.ask('topdeck_choice', view, replace(effect, amount=count), view.hand), view.hand, count)
        if len(chosen) < count:
            chosen = list(view.hand)[:count]
        for card in chosen:
            self.ok('put_top', {'object_id': card.id})
        if chosen:
            self.parts.append('pôs %d carta%s da mão no topo da biblioteca' % (len(chosen), '' if len(chosen) == 1 else 's'))

    def do_mill(self, effect, spell):
        view = self.view()
        if effect.who == 'you':
            seats = [self.seat]
        elif effect.who == 'target':
            seat = self.brain.player_target(view, 0)
            seats = [seat] if seat is not None else []
        else:
            seats = [other.seat for other in view.seats.values() if other.alive
                     and (effect.who == 'each_player' or other.seat != self.seat)]
        names = []
        for seat in seats:
            actor = self.actor if seat == self.seat else actor_for_seat(view.game, seat)
            if actor is None:
                continue
            result = (actor.inner if self.inner else actor.act)('mill', {'count': effect.amount})
            if isinstance(result, dict) and result.get('success'):
                names.append(view.seats[seat].nickname)
        if names:
            self.parts.append('%s triturou %d carta%s' % (', '.join(names), effect.amount, '' if effect.amount == 1 else 's')
                              if seats != [self.seat] else
                              'triturou %d carta%s' % (effect.amount, '' if effect.amount == 1 else 's'))
        elif spell:
            self.parts.append('não havia o que triturar')

    # ---- terreno a mais, compra pela contagem, protecao
    def do_extra_land(self, effect, spell):
        if effect.how == 'drop':
            def more(mine):
                mine['extra_land'] = int(mine.get('extra_land') or 0) + 1
            S.change_seat(self.game_id, self.seat, more)
            self.parts.append('pode jogar mais um terreno neste turno')
            return
        view = self.view()
        lands = [card for card in view.hand if card.info.is_land and not card.info.chooses_color]
        land = self.brain.choose_land(view, lands) if lands else None
        if land is None:
            return
        self.ok('move_card', {'object_id': land.id, 'zone': 'battlefield'})
        if land.info.enters_tapped:
            self.ok('bot_tap', {'object_ids': [land.id], 'tapped': True})
        mark(self.marks, land)
        self.parts.append('pôs o terreno %s em campo%s' % (land.name, ' (entra virado)' if land.info.enters_tapped else ''))

    def do_draws(self, effect, spell):
        amount = count_value(self.view(), self.seat, effect.count)
        if amount <= 0:
            self.parts.append('não comprou nada (a contagem deu zero)')
            return
        self.do_draw(replace(effect, kind='draw', amount=amount, count=None), spell)

    def do_protect(self, effect, spell):
        view = self.view()
        words = ' e '.join(KEYWORD_NAMES.get(word, word) for word in effect.keywords)
        if effect.on == 'team':
            turn = view.turn

            def apply(mine):
                old = mine.get('temp') if isinstance(mine.get('temp'), dict) and mine['temp'].get('turn') == turn else {}
                mine['temp'] = {'turn': turn, 'power': int(old.get('power') or 0), 'toughness': int(old.get('toughness') or 0),
                                'keywords': sorted(set(old.get('keywords') or ()) | set(effect.keywords))}
            S.change_seat(self.game_id, self.seat, apply)
            self.parts.append('%s dele ganham %s até o fim do turno' % (
                'as permanentes' if effect.how == 'permanents' else 'as criaturas', words))
            return
        target = self.brain.buff_target(view)
        if target is None:
            if spell:
                self.parts.append('não havia alvo')
            return
        pump_perm(self.game_id, target.id, view.turn, 0, 0, effect.keywords)
        mark(self.marks, target)
        self.parts.append('%s ganha %s até o fim do turno' % (target.name, words))

    # ---- a propria carta depois de resolver
    def do_exile_self(self, effect, spell):
        if self.self_id:
            try:
                self.ok('move_card', {'object_id': self.self_id, 'zone': 'exile'})
            except BotActionFailed:
                pass

    # ---- terreno que devolve terreno, carta que se sacrifica ao entrar
    def do_bounce_land(self, effect, spell):
        view = self.view()
        lands = [perm for perm in view.lands(self.seat) if not perm.face_down]
        if not lands:
            return

        def loss(perm):
            info = perm.info
            return (perm.id == self.self_id,                    # ela mesma so se nao houver outro terreno
                    not perm.tapped,                            # virado: a mana dele ja foi usada neste turno
                    bool(perm.attachments) or bool(perm.counters),
                    info.mana_amount > 1 or bool(info.etb),     # nao devolve outro terreno de duas manas
                    info.enters_tapped, 'basic' not in info.types, perm.name)
        chosen = min(lands, key=loss)
        self.ok('move_card', {'object_id': chosen.id, 'zone': 'hand'})
        mark(self.marks, chosen)
        self.parts.append('devolveu o terreno %s para a mão' % chosen.name)

    def do_sac_self(self, effect, spell):
        if not self.self_id:
            return False
        self.ok('move_card', {'object_id': self.self_id, 'zone': 'graveyard'})
        self.parts.append('sacrificou %s' % self.source)
        return True

    def do_shuffle_self(self, effect, spell):
        if self.self_id:
            try:
                self.ok('shuffle_into', {'object_id': self.self_id})
            except BotActionFailed:
                pass


# ==================================================================== permanentes: escolhas ao entrar, terrenos
def creature_type_choice(view):
    """Tipo de criatura para "As ~ enters, choose a creature type": o que mais aparece nas criaturas do deck do bot
    (campo, mao, zona de comando e biblioteca dele; o comandante pesa mais). '' se o deck nao tem criatura."""
    tally = {}
    pool = list(view.creatures(view.me)) + list(view.hand) + list(view.command) + list(library_cards(view))
    for card in pool:
        info = card.info
        if not info.is_creature or info.every_type:
            continue
        for word in info.subtypes:
            tally[word] = tally.get(word, 0) + (3 if card.is_commander else 1)
    if not tally:
        return ''
    return min(tally, key=lambda word: (-tally[word], word))


def note_choice(game_id, seat, card_id, value):
    """Guarda a escolha feita quando a permanente entrou (cor ou tipo): {id: escolha} no estado do assento."""
    def apply(mine):
        chosen = dict(mine.get('chosen') or {})
        chosen[str(card_id)] = value
        mine['chosen'] = chosen
    S.change_seat(game_id, seat, apply)


def static_land_drops(view, seat):
    """Terrenos a mais por turno que as permanentes do assento dao (Exploration, Azusa)."""
    return sum(perm.info.land_drops for perm in view.of(seat) if not perm.face_down)


def no_hand_limit(view, seat):
    return any(perm.info.no_hand_limit and not perm.face_down for perm in view.of(seat))


def playable_lands(view, lands):
    """Terrenos da mao que vale jogar agora: o que devolve terreno ao entrar (Simic Growth Chamber) so com
    outro terreno em campo, senao ele devolveria a si mesmo."""
    if view.lands(view.me):
        return list(lands)
    return [card for card in lands if not any(effect.kind == 'bounce_land' for effect in card.info.etb)]


# ==================================================================== escolhas e valores padrao (rodada 4)
def pick(chosen, options, most):
    """So o que esta entre as opcoes, sem repetir, ate `most`."""
    found = []
    for item in (chosen or ()):
        if any(item is option for option in options) and not any(item is other for other in found):
            found.append(item)
    return found[:most]


def own_matching(view, flt, exclude=''):
    return [perm for perm in view.of(view.me)
            if filter_match(replace(flt, controller='any') if flt is not None else None, perm, view.me)
            and perm.id != str(exclude or '-')]


def kills(source, victim):
    """O dano de `source` (o poder dele) mata `victim` pela conta?"""
    if source.power <= 0 or 'power' in source.unknown:
        return False
    if source.has('deathtouch'):
        return True
    return victim.dies_to(source.power) and not victim.has('indestructible')


def fighters(view):
    """(minhas criaturas que posso mirar, criaturas dos oponentes que posso mirar)"""
    creature = Filter(types=('creature',))
    targets = legal_targets(view, creature, view.me)
    return ([perm for perm in targets if perm.seat == view.me], [perm for perm in targets if perm.seat != view.me])


def card_wish(view, card, to='hand'):
    """Quanto o bot quer esta carta agora (o que buscar, o que devolver do cemiterio)."""
    info = card.info
    lands = len(view.lands(view.me))
    if info.is_land:
        if to == 'battlefield':
            return 3.0 - (0.5 if info.enters_tapped else 0.0) + (0.3 if info.land_any else 0.0)
        if to == 'graveyard':
            return 0.0
        in_hand = sum(1 for other in view.hand if other.info.is_land)
        return 6.0 if lands + in_hand < 4 else 0.2
    if to == 'graveyard':
        return creature_value_of_card(card) if info.is_creature else 0.0
    if to == 'battlefield':
        if info.is_creature:
            return creature_value_of_card(card)
        return 1.0 + 0.55 * info.cmc + (1.0 + info.mana_amount if info.is_mana_source else 0.0)
    if not info.playable:
        return 0.1
    if info.is_creature:
        value = creature_value_of_card(card)
    else:
        value = 1.0 + 0.55 * info.cmc
        if info.roles & {'removal', 'wipe'}:
            value += 1.5
        if 'draw' in info.roles:
            value += 1.0
    over = info.cmc - (lands + 1)
    if over > 0:
        value -= 1.2 * over           # cara demais para os proximos turnos
    return value


def tutor_options(view, effect):
    found = []
    for card in library_cards(view):
        info = card.info
        if not card_matches(effect.target, info):
            continue
        if effect.to == 'battlefield' and (not info.is_permanent or info.chooses_color or info.x_count):
            continue
        found.append(card)
    return found


def regrow_options(view, effect):
    life = view.my.life
    pays_life = any(rider.kind == 'lose' and not rider.amount for rider in effect.riders)
    found = []
    for card in view.graveyard:
        info = card.info
        if not card_matches(effect.target, info):
            continue
        if effect.to == 'battlefield' and (not info.is_permanent or info.chooses_color or info.x_count):
            continue
        if pays_life and int(info.cmc or 0) >= life:
            continue                  # "voce perde vida igual ao valor de mana": nunca se mata com isso
        found.append(card)
    return found


class Choices:
    """As escolhas do aplicador. Para cada gancho vale o metodo do cerebro, se ele tiver; senao o padrao daqui."""

    def __init__(self, brain):
        self.brain = brain

    def ask(self, name, *args):
        hook = getattr(self.brain, name, None)
        if callable(hook):
            return hook(*args)
        return getattr(self, name)(*args)

    def tutor_choice(self, view, effect, options):
        ranked = sorted(options, key=lambda card: card_wish(view, card, effect.to), reverse=True)
        return [card for card in ranked if card_wish(view, card, effect.to) > 0][:effect.amount]

    def grave_choice(self, view, effect, options):
        cost = 0.6 * life_weight(view.my.life) if any(rider.kind == 'lose' and not rider.amount for rider in effect.riders) else 0.0
        ranked = sorted(options, key=lambda card: card_wish(view, card, effect.to) - cost * int(card.info.cmc or 0), reverse=True)
        return ranked[:effect.amount]

    def sacrifice_choice(self, view, effect, options):
        return sorted(options, key=perm_value)[:effect.amount]

    def scry_choice(self, view, effect, cards):
        lands = len(view.lands(view.me)) + sum(1 for card in view.hand if card.info.is_land)
        away = []
        for card in cards:
            info = card.info
            if info.is_land:
                if lands >= 6:
                    away.append(card)          # terreno de sobra
            elif not info.playable:
                away.append(card)              # carta que o bot nem joga
            elif lands <= 2 and info.cmc >= 5:
                away.append(card)              # faltando terreno, carta cara nao ajuda
        return away

    def fight_choice(self, view, effect, mine, theirs):
        best, best_score = None, 0.0
        for own in mine:
            for other in theirs:
                if not kills(own, other):
                    continue
                score = self.brain.target_value(view, other) + 0.5
                if effect.how == 'fight' and kills(other, own):
                    score -= creature_value(own)
                if score > best_score:
                    best, best_score = (own, other), score
        return best

    def topdeck_choice(self, view, effect, hand):
        return self.brain.discards(view, effect.amount)

    def edict_seat(self, view, effect):
        best, best_value = None, -1.0
        for other in view.opponents():
            options = [perm for perm in view.of(other.seat) if filter_match(effect.target, perm, None)]
            if not options:
                continue
            value = sum(sorted(perm_value(perm) for perm in options)[:effect.amount])
            if value > best_value:
                best, best_value = other.seat, value
        return best


def value_of(brain, view, effect, spell=True):
    try:
        return brain.effect_value(view, effect, spell)
    except Exception:
        return base_value(brain, view, effect, spell)


def base_value(brain, view, effect, spell=True):
    """Valor padrao de um efeito da rodada 4, na escala de Brain.effect_value (NEG = impossivel, HOLD = guardar).

    O cerebro cai aqui para o tipo que ele nao trata; se quiser avaliar melhor, trata o tipo antes."""
    kind = effect.kind
    me = view.me
    choices = Choices(brain)
    if kind == 'counter':
        return NEG                        # so em resposta: nunca na fase principal
    if kind == 'discard':
        need = effect.amount + (1 if effect.cost and spell else 0)       # a propria magica ainda esta na mao
        if effect.cost and len(view.hand) < need:
            return NEG
        return -0.9 * effect.amount
    if kind == 'sacrifice':
        options = own_matching(view, effect.target)
        if len(options) < effect.amount:
            return NEG if (effect.cost or spell) else 0.0
        ramp = brain.ramp_value(view) + 0.5
        return -sum(sorted(max(perm_value(perm), ramp) if perm.is_land else perm_value(perm) for perm in options)[:effect.amount])
    if kind == 'choice':
        values = [value_of(brain, view, option, spell) for option in effect.riders]
        return max(values) if values else NEG
    if kind == 'tutor':
        options = tutor_options(view, effect)
        if not options:
            return NEG if spell else 0.0
        wishes = sorted((card_wish(view, card, effect.to) for card in options), reverse=True)[:effect.amount]
        if effect.to == 'hand':
            return sum(min(2.6, 1.0 + 0.4 * wish) for wish in wishes if wish > 0) or (NEG if spell else 0.0)
        if effect.to == 'top':
            return 1.1 if wishes[0] > 0 else (NEG if spell else 0.0)
        if effect.to == 'graveyard':
            back = any(other.kind in ('recur', 'regrow') and other.to == 'battlefield'
                       for card in view.hand for other in card.info.effects)
            return 0.3 * sum(wishes) if back and sum(wishes) > 0 else (HOLD if spell else 0.0)
        total = sum(wish for wish in wishes if wish > 0)
        return total if total > 0 else (NEG if spell else 0.0)
    if kind == 'regrow':
        options = regrow_options(view, effect)
        if not options:
            return NEG if spell else 0.0
        chosen = options if effect.amount >= 99 else pick(choices.ask('grave_choice', view, effect, options), options, effect.amount)
        value = sum(card_wish(view, card, effect.to) for card in chosen) * (1.0 if effect.to == 'battlefield' else 0.6)
        for rider in effect.riders:
            if rider.kind == 'lose':
                amount = rider.amount or sum(int(card.info.cmc or 0) for card in chosen)
                if amount >= view.my.life:
                    return NEG
                value -= amount * life_weight(view.my.life) * 0.6
        return value if value > 0 else (HOLD if spell else 0.0)
    if kind == 'edict':
        if effect.who == 'target':
            seat = choices.ask('edict_seat', view, effect)
            if seat is None:
                return NEG if spell else 0.0
            victims = [view.seats[seat]]
        else:
            victims = [other for other in view.seats.values() if other.alive and (effect.who == 'each_player' or other.seat != me)]
        total, hit = 0.0, False
        for victim in victims:
            options = sorted(perm_value(perm) for perm in view.of(victim.seat) if filter_match(effect.target, perm, None))
            lost = sum(options[:effect.amount])
            if victim.seat == me:
                total -= lost
            elif options:
                total += lost
                hit = True
        if not hit:
            return NEG if spell else 0.0
        return total + 0.3 if total > 0 else HOLD
    if kind == 'fight':
        mine, theirs = fighters(view)
        choice = choices.ask('fight_choice', view, effect, mine, theirs) if mine and theirs else None
        if not choice:
            return (NEG if not (mine and theirs) else HOLD) if spell else 0.0
        own, other = choice
        value = brain.target_value(view, other) + 0.5
        if effect.how == 'fight' and kills(other, own):
            value -= creature_value(own)
        return value if value > 0 else HOLD
    if kind == 'scry':
        if view.my.library_count < 1:
            return 0.0
        return (0.4 if effect.how == 'surveil' else 0.35) * effect.amount
    if kind == 'topdeck':
        return -1.3 * effect.amount
    if kind == 'mill':
        if effect.who in ('you', 'each_player') and view.my.library_count <= effect.amount + 3:
            return NEG
        return 0.0 if effect.who == 'you' else 0.1
    if kind == 'extra_land':
        in_hand = sum(1 for card in view.hand if card.info.is_land)
        if effect.how == 'put':
            return brain.ramp_value(view) * 0.9 if in_hand >= 1 else 0.0
        spare = in_hand - (0 if view.seat_state().get('land') else 1)
        return brain.ramp_value(view) * 0.9 if spare >= 1 else 0.0
    if kind == 'draws':
        amount = count_value(view, me, effect.count)
        if amount <= 0:
            return NEG if spell else 0.0
        if view.my.library_count <= amount + 1:
            return NEG
        return 1.6 * amount + (1.5 if len(view.hand) <= 2 else 0)
    if kind == 'protect':
        ready = [perm for perm in view.creatures(me) if perm.can_attack]
        if view.active_seat != me or view.phase != 'main1' or 'indestructible' not in effect.keywords:
            return HOLD if spell else 0.0      # fora do combate proprio so serve em resposta
        walls = any(perm.can_block for other in view.opponents() for perm in view.creatures(other.seat))
        if not walls or not ready:
            return HOLD if spell else 0.0
        if effect.on == 'team':
            return 0.3 * len(ready) if len(ready) >= 3 else (HOLD if spell else 0.0)
        return 0.5
    return 0.0


def apply(game_id, seat, effects, source='', brain=None, inner=True, spell=False, self_id=''):
    """Aplica uma lista de efeitos em nome de um assento (gatilho, habilidade, magica). Devolve o Applier:
    .parts (frases), .marks (cartas), .todo (o que ficou para o humano), .skipped (efeitos sem aplicador).

    Nao escreve linha no registro: quem chama junta as partes na frase dele."""
    from game.models import Game
    from .brains import brain_for
    game = Game.objects.get(id=game_id)
    actor = actor_for_seat(game, seat)
    if brain is None:
        from .view import bot_state
        saved = ((bot_state(game.table_state).get('seats') or {}).get(str(seat))) or {}
        brain = brain_for(saved.get('level') or getattr(actor.gp.player, 'bot_level', '') or 'medio')
    applier = Applier(game_id, actor, brain, source, inner=inner)
    applier.self_id = str(self_id or '')
    return applier.run(effects, spell=spell)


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


__all__ = ['Applier', 'Choices', 'apply', 'base_value', 'remove_perm', 'change_life', 'fetch_lands', 'fresh',
           'creature_type_choice', 'note_choice', 'static_land_drops', 'no_hand_limit', 'playable_lands',
           'BotActionFailed']
