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
from . import prints
from .cards import COLOR_NAMES, KEYWORD_NAMES, Filter, card_matches
from . import deeds as D
from .view import count_value, filter_match, library_cards, read_table

ZONE_AFTER = {'destroy': 'graveyard', 'exile': 'exile', 'bounce': 'hand', 'damage': 'graveyard',
              'top': 'library', 'bottom': 'library', 'shuffle': 'library'}
VERB = {'destroy': 'destruiu', 'exile': 'exilou', 'bounce': 'devolveu para a mão', 'damage': 'matou',
        'top': 'pôs no topo da biblioteca do dono', 'bottom': 'pôs no fundo da biblioteca do dono', 'shuffle': 'embaralhou na biblioteca do dono'}
# Acompanhamentos de uma remocao que tem aplicador proprio (families.py); os outros sao tratados em Applier.rider
RIDERS = frozenset(['extra', 'warp', 'manifest', 'owner_draws', 'dues', 'namesakes'])
TO_LIBRARY = {'top': 'put_top', 'bottom': 'put_bottom', 'shuffle': 'shuffle_into'}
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
    if how in ('destroy', 'damage') and perm.is_creature and prints.survives(actor, perm, inner):
        return 'battlefield'
    if perm.is_commander and zone in ('graveyard', 'exile', 'library'):
        zone = 'command'
    if zone == 'library' and not perm.is_token:
        actor.ok(TO_LIBRARY[how], {'object_id': perm.id}, inner=inner)
        return zone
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
    if delta > 0:
        from . import wider
        delta = wider.life_gained(actor.game_id, seat, int(delta))       # "you gain twice that much life instead"
    if delta:
        actor.ok('change_life', {'target_seat': seat, 'delta': int(delta)}, inner=inner)


class Applier(D.Deeds):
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
        self.last = []        # o que o efeito anterior mexeu: o "it" da frase seguinte
        self.sent = []        # cartas exiladas que voltam depois ("return that card ...")
        self.event = {}       # gatilho: {'player': assento, 'amount': quanto}
        self.paid = None      # a permanente sacrificada para pagar
        self.hit_seat = None  # o jogador que levou o dano do efeito anterior
        self.that = None      # a permanente que o efeito anterior tirou do campo, como estava
        self.focus = ''       # copia de magica (repeats.apply_spell): a unica criatura propria que pode ser alvo
        self.that_how = ''    # e como: 'destroy', 'exile', 'bounce'...

    def view(self):
        view = fresh(self.game_id, self.seat)
        view.own_id, view.event, view.paid, view.that = str(self.self_id or ''), self.event, self.paid, self.that
        view.hit = self.hit
        if self.focus:          # copia de magica com alvo marcado (Zada): das minhas criaturas, so esta existe
            view.field = [perm for perm in view.field if perm.seat != self.seat or perm.id == self.focus or not perm.is_creature]
        return view

    def life(self, seat, delta):
        change_life(self.actor, seat, delta, self.inner)

    def show(self, card):
        mark(self.marks, card)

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
            self.one(effect, spell)
        return self

    def one(self, effect, spell):
        if effect.need and not need_met(self.view(), effect.need):
            return                    # "if you control ..., ": a condicao nao vale agora
        handler = getattr(self, 'do_' + effect.kind, None)
        if handler is None:
            self.skipped.append(effect)
        elif effect.about == 'last' and effect.kind not in ('later', 'attach'):
            mine = self.self_id
            for item in list(self.last)[:20]:
                self.self_id = item
                handler(replace(effect, about=''), spell)
            self.self_id = mine
        else:
            handler(D.bind(effect, self.self_id), spell)

    def pay(self, effect, spell):
        """Paga um custo adicional. False se nao deu (nada foi mexido)."""
        if effect.kind == 'choice':
            options = sorted(effect.riders, key=lambda option: value_of(self.brain, self.view(), option, spell), reverse=True)
            return any(self.pay(option, spell) for option in options)
        view = self.view()
        effect = D.bind(effect, self.self_id)
        if effect.kind == 'sacrifice':
            return self.do_sacrifice(effect, spell)
        if effect.kind == 'sac_self':
            return self.view().perm(self.self_id) is not None and bool(self.do_sac_self(effect, spell))
        if effect.kind == 'pay':
            from .mana import pay_cost
            if not pay_cost(self.actor, view.game, effect.how, self.source, inner=self.inner):
                return False
            self.parts.append('pagou %s' % effect.how)
            return True
        if effect.kind == 'tap_own':
            chosen = cost_objects(self.brain, view, effect, self.self_id)
            if chosen is None:
                return False
            self.ok('bot_tap', {'object_ids': [perm.id for perm in chosen], 'tapped': True})
            self.parts.append('virou %s' % some_names(chosen))
            return True
        if effect.kind == 'discard':
            if effect.target is not None:
                chosen = cost_objects(self.brain, view, effect, self.self_id)
                if chosen is None:
                    return False
                self.drop(chosen)
                return True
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
        self.that, self.that_how = target, effect.how
        zone = remove_perm(self.actor, target, effect.how, self.inner)
        if effect.to == 'back' and zone == 'exile' and not target.is_token:
            self.sent.append(target.id)
        text = '%s %s%s' % (VERB[effect.how], target.name, whose(view, target, self.seat))
        if effect.until and zone == 'exile' and not target.is_token and self.self_id:
            jail(self.game_id, self.seat, self.self_id, target.id)
            text += ' (até %s sair do campo)' % self.source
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
            self.that = target
            zone = remove_perm(self.actor, target, effect.how, self.inner)
            self.parts.append('%s %s%s%s' % (VERB[effect.how], target.name, whose(view, target, self.seat),
                                             ' (comandante: volta para a zona de comando)' if zone == 'command' else ''))
            mark(self.marks, target)
            for rider in effect.riders:
                self.rider(view, target, rider)

    def rider(self, view, target, rider):
        owner = view.seats[target.seat]
        if rider.kind in RIDERS:
            self.one(rider, False)
            return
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
        hit = [perm for perm in legal_targets_all(view, effect.target, effect.how)
               if not (effect.on == 'others' and perm.id == str(self.self_id))]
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
        self.hit = tuple(hit)
        for rider in effect.riders:              # "draw a card for each creature destroyed this way"
            self.one(rider, False)

    # ---- dano
    def do_damage(self, effect, spell):
        view = self.view()
        amount = effect.amount
        if effect.to in ('each_creature', 'each_opp_creature', 'each_creature_player'):
            shrink = effect.how == 'shrink'       # -N/-N: indestrutivel nao salva
            dead = [perm for perm in view.field if perm.is_creature and perm.dies_to(amount)
                    and (shrink or not perm.has('indestructible'))
                    and (effect.to != 'each_opp_creature' or perm.seat != self.seat)
                    and not (effect.on == 'others' and perm.id == str(self.self_id))]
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
        if choice is None and not spell and not effect.optional and effect.to == 'creature':
            # Obrigatorio (Flametongue Kavu): sem morte do outro lado, a criatura dele; so sem nenhuma, uma minha
            foes = self.brain.creature_foes(view, effect)
            hit = min(foes, key=lambda perm: perm.toughness) if foes else self.brain.own_removal_target(view, effect)
            choice = ('creature', hit) if hit is not None else None
        if choice is None:
            if spell:
                self.parts.append('não havia alvo')
            return
        kind, target = choice
        verb = 'tirou %d de vida de' if effect.how == 'lose' else 'causou %d de dano a'
        if kind == 'player':
            self.hit_seat = target
            change_life(self.actor, target, -amount, self.inner)
            self.parts.append((verb + ' %s') % (amount, view.seats[target].nickname))
            if effect.gain:
                change_life(self.actor, self.seat, effect.gain, self.inner)
                self.parts.append('ganhou %d de vida' % effect.gain)
            return
        mark(self.marks, target)
        self.that = target
        if target.dies_to(amount) and (effect.how == 'shrink' or not target.has('indestructible')):
            zone = remove_perm(self.actor, target, 'damage', self.inner)
            self.parts.append('causou %d de dano a %s%s: morreu%s' % (
                amount, target.name, whose(view, target, self.seat), ' (volta para a zona de comando)' if zone == 'command' else ''))
        else:
            if effect.how == 'shrink':          # -N/-N que nao mata continua valendo ate o fim do turno
                pump_perm(self.game_id, target.id, view.turn, effect.power or -amount, -amount)
                self.parts.append('%s%s fica com %+d/%+d até o fim do turno' % (
                    target.name, whose(view, target, self.seat), effect.power or -amount, -amount))
                return
            self.parts.append('causou %d de dano a %s%s: sobreviveu' % (amount, target.name, whose(view, target, self.seat)))

    def do_drain(self, effect, spell):
        view = self.view()
        others = view.opponents(self.seat)
        for other in others:
            change_life(self.actor, other.seat, -effect.amount, self.inner)
        if others:
            self.parts.append('cada oponente perdeu %d de vida' % effect.amount)
        gain = effect.amount * len(others) if effect.how == 'same' else effect.gain
        if gain:
            change_life(self.actor, self.seat, gain, self.inner)
            self.parts.append('ganhou %d de vida' % gain)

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
        if effect.how == 'random':
            self.drop(self.brain.rng.sample(list(view.hand), min(effect.amount, len(view.hand))))
            return
        self.drop(self.brain.discards(view, min(effect.amount, len(view.hand))))

    def drop(self, gone):
        from . import triggers
        for card in gone:
            triggers.discarded(self.game_id, self.seat, card)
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
    def raised(self):
        """Ha em campo carta que muda a quantidade de fichas ou marcadores? (Doubling Season, Hardened Scales)"""
        found = self.__dict__.get('_raised')
        if found is None:
            from game.models import GameObject
            found = self.__dict__['_raised'] = GameObject.objects.filter(
                game_id=self.game_id, zone='battlefield', is_face_down=False, card__oracle_text__icontains='that many').exists()
        return found

    def token_times(self, token, seat):
        from . import repeats
        return repeats.token_times(self.view(), seat, token) if self.raised() else 1

    def grown(self, perm, kind, amount):
        """Quantos marcadores entram de verdade em `perm`, com o que dobra ou soma marcador em campo."""
        from . import repeats
        return min(MAX_SWARM, repeats.counter_amount(self.view(), self.seat, perm, kind, amount)) if self.raised() else amount

    def make_tokens(self, token, for_seat=None):
        if for_seat is not None and for_seat != self.seat:
            return self._raise_tokens(token, for_seat)
        from .plunder import swapped          # Xorn, Academy Manufactor: a ficha vira outra(s)
        view, ids = self.view(), []
        for item in swapped(view, token):
            ids.extend(self._raise_tokens(item))
        if ids and view.seat_state().get('made') != view.turn:
            S.change_seat(self.game_id, self.seat, lambda mine: mine.update(made=view.turn))
        return ids

    def _raise_tokens(self, token, for_seat=None):
        left = min(MAX_SWARM, token['count'] * self.token_times(token, self.seat if for_seat is None else for_seat))
        ids = []
        while left > 0:                      # a mesa cria ate 50 por vez
            ids.extend(self._make_tokens({**token, 'count': min(left, 50)}, for_seat))
            left -= 50
        return ids

    def _make_tokens(self, token, for_seat=None):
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
        ids = []
        left = min(effect.token['count'], MAX_SWARM)
        while left > 0:                      # a mesa cria ate 50 por vez
            ids.extend(self.make_tokens({**effect.token, 'count': min(left, 50)}))
            left -= 50
        S.mark_fresh(self.game_id, self.seat, ids)
        self.last = ids
        if effect.token.get('attacking'):
            from . import triggers
            # Adeline: uma ficha por oponente, cada uma atacando um deles; neste combate so entra a que ataca este
            share = len(ids) // max(1, len(self.view().opponents())) if effect.token['attacking'] == 'each' else len(ids)
            triggers.joined_attack(ids[:max(1, share)])
        self.parts.append('criou %s' % token_text({**effect.token, 'count': max(1, len(ids))}))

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
        self.last = [card.id for card in chosen]
        if chosen:
            where = 'para o campo' if effect.to == 'battlefield' else 'para a mão'
            self.parts.append('devolveu do cemitério %s: %s' % (where, ', '.join(card.name for card in chosen)))
        elif spell:
            self.parts.append('não havia criatura no cemitério')

    # ---- bonus ate o fim do turno
    def do_pump(self, effect, spell):
        view = self.view()
        turn = view.turn
        words = ', '.join(KEYWORD_NAMES.get(word, word) for word in effect.keywords)
        stats = '+%d/+%d' % (effect.power, effect.toughness) if effect.power or effect.toughness or not words else ''
        bonus = ' e '.join(part for part in (stats, words) if part)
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
        self.last = [target.id]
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
        self.last = [perm.id for perm in targets]
        for perm in targets:
            self.stack(perm, '+1/+1', min(effect.amount, MAX_SWARM))
        if targets:
            self.parts.append('pôs %d marcador%s +1/+1 em %s' % (
                effect.amount, '' if effect.amount == 1 else 'es', ', '.join(perm.name for perm in targets[:6])))

    # ================================================================ rodada 4
    def arrive(self, card, tapped=False):
        """Uma permanente entra em campo por efeito (busca, cemiterio): o mesmo que a carta manda ao entrar
        quando e conjurada (virada, marcadores, lealdade, aura, efeitos de entrada)."""
        info = card.info
        self.ok('move_card', {'object_id': card.id, 'zone': 'battlefield', **({'target_seat': self.seat} if card.seat != self.seat else {})})
        S.mark_fresh(self.game_id, self.seat, [card.id])
        if tapped or info.enters_tapped:
            self.ok('bot_tap', {'object_ids': [card.id], 'tapped': True})
        for _ in range(min(info.etb_counters if info.etb_counters != 77 else 0, 20)):
            self.ok('add_counter', {'object_id': card.id, 'counter_type': '+1/+1'})
        if 'planeswalker' in info.types and info.loyalty:
            self.ok('bot_tap', {'object_ids': [], 'counter': {'object_id': card.id, 'type': 'loyalty', 'value': info.loyalty}})
        if info.aura:
            view = self.view()
            target = (D.land_to_enchant(view, info) if info.enchants else self.brain.goad_target(view) if info.attach_goad
                      else self.brain.lock_target(view) if info.attach_lock or info.attach_steal
                      else self.brain.buff_target(view))
            if target is None:
                self.ok('move_card', {'object_id': card.id, 'zone': 'graveyard'})
                self.parts.append('%s sem criatura para encantar: foi para o cemitério' % info.name)
                return
            self.ok('attach', {'object_id': card.id, 'target_id': target.id})
            self.parts.append('%s encantou %s%s' % (info.name, target.name, whose(view, target, self.seat)))
            mark(self.marks, target)
        if info.chooses_color:
            color = land_color(self.view(), self.actor.gp, info)
            if color:
                note_choice(self.game_id, self.seat, card.id, color)
                self.parts.append('%s: cor escolhida %s' % (info.name, COLOR_NAMES[color]))
        if info.curse:
            self.parts.append('%s: %s' % (info.name, place_curse(self.view(), card.id)))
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
            for _ in range(triggers.etb_times(self.view(), self.seat, card)):
                inner.run(info.etb, spell=False)
            self.parts.extend('%s: %s' % (info.name, part) for part in inner.parts)
            self.marks.extend(inner.marks)
            self.todo.extend(inner.todo)

    def bury(self, perm):
        """Sacrificio: vai para o cemiterio do dono (comandante volta para a zona de comando)."""
        from . import triggers
        triggers.sacrificed(self.game_id, perm.id)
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
        self.paid = chosen[0] if chosen else None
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
            victims = [view.seats[seat] for seat in self.seats_for(view, effect.who)]
        what = effect.target.describe(effect.amount > 1)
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
        if effect.on == 'self':
            own = self.me_perm(view)
            mine = [own] if own is not None and own.is_creature else []
        choice = self.choices.ask('fight_choice', view, effect, mine, theirs) if mine and theirs else None
        if not choice and effect.on == 'self' and not effect.optional and mine and theirs:
            # "it fights target creature you don't control": obrigatorio, entao a luta que menos doi
            choice = (mine[0], min(theirs, key=lambda other: (kills(other, mine[0]), -self.brain.target_value(view, other) if kills(mine[0], other) else 0.0)))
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
            elif effect.to == 'top':
                self.ok('put_top', {'object_id': card.id})
            else:
                self.ok('move_card', {'object_id': card.id, 'zone': 'hand'})
            mark(self.marks, card)
        self.last = [card.id for card in chosen]
        self.parts.append('devolveu do cemitério %s: %s' % (
            {'battlefield': 'para o campo', 'top': 'para o topo da biblioteca'}.get(effect.to, 'para a mão'),
            ', '.join(card.name for card in chosen)))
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
        if effect.how == 'order':
            # "look at the top N, then put them back in any order": a melhor carta agora em cima
            for card in sorted(top, key=lambda item: card_wish(view, item)):
                self.ok('put_top', {'object_id': card.id})
            self.parts.append('olhou %s e arrumou a ordem' % ('a carta do topo' if len(top) == 1 else 'as %d cartas do topo' % len(top)))
            return
        away = pick(self.choices.ask('scry_choice', view, effect, top), top, len(top))
        for card in away:
            if effect.how == 'surveil':
                self.ok('move_card', {'object_id': card.id, 'zone': 'graveyard'})
                mark(self.marks, card)
            else:
                self.ok('put_bottom', {'object_id': card.id})
        looked = 'a carta do topo' if len(top) == 1 else 'as %d cartas do topo' % len(top)
        from . import triggers
        triggers.shout(self.game_id, 'surveil' if effect.how == 'surveil' else 'scry', self.seat)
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
            seats = self.seats_for(view, effect.who)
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
        lands = playable_lands(view, [card for card in view.hand if card.info.is_land and card_matches(effect.target, card.info)])
        land = self.brain.choose_land(view, lands) if lands else None
        if land is None:
            return
        self.arrive(land, tapped=effect.tapped)
        mark(self.marks, land)
        self.parts.append('pôs o terreno %s em campo%s' % (land.name, ' (entra virado)' if land.info.enters_tapped or effect.tapped else ''))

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
        self.last = [target.id]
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
        perm = self.me_perm(self.view())
        if perm is None or perm.seat != self.seat:
            return False              # ja saiu do campo
        self.paid = perm
        self.bury(perm)
        self.parts.append('sacrificou %s' % perm.name)
        return True

    def do_shuffle_self(self, effect, spell):
        if self.self_id:
            try:
                self.ok('shuffle_into', {'object_id': self.self_id})
            except BotActionFailed:
                pass

    # ================================================================ bloco 3: habilidades e gatilhos
    def me_perm(self, view):
        return view.perm(self.self_id) if self.self_id else None

    def do_untap(self, effect, spell):
        view = self.view()
        chosen = untap_targets(view, effect, self.self_id)
        if not chosen:
            if spell and effect.on == 'target':
                self.parts.append('não havia o que desvirar')
            return
        self.last = [perm.id for perm in chosen]
        self.ok('bot_tap', {'object_ids': [perm.id for perm in chosen], 'tapped': False})
        self.parts.append('desvirou %s' % some_names(chosen))
        if effect.on == 'target':
            for perm in chosen:
                mark(self.marks, perm)

    def do_tap(self, effect, spell):
        view = self.view()
        if effect.on == 'self' or effect.on == 'all' or effect.amount > 1:
            hit = tap_many(self.brain, view, effect, self.self_id)
            if hit:
                self.last = [perm.id for perm in hit]
                self.ok('bot_tap', {'object_ids': self.last, 'tapped': True})
                self.parts.append('virou %s' % some_names(hit))
            elif spell:
                self.parts.append('não havia o que virar')
            return
        target = tap_target(self.brain, view, effect)
        if target is None:
            if spell:
                self.parts.append('não havia alvo')
            return
        self.last = [target.id]
        self.ok('bot_tap', {'object_ids': [target.id], 'tapped': True})
        mark(self.marks, target)
        self.parts.append('virou %s%s' % (target.name, whose(view, target, self.seat)))

    def do_boost(self, effect, spell):
        view = self.view()
        targets = boost_targets(self.brain, view, effect, self.self_id)
        if not targets:
            if spell:
                self.parts.append('não havia criatura para receber o bônus')
            return
        self.last = [perm.id for perm in targets]
        times = max(0, count_value(view, self.seat, effect.count)) if effect.count else 1
        power, toughness = effect.power * times, effect.toughness * times
        pump_many(self.game_id, [perm.id for perm in targets], view.turn, power, toughness, effect.keywords)
        words = ', '.join(KEYWORD_NAMES.get(word, word) for word in effect.keywords)
        stats = '+%d/+%d' % (power, toughness) if effect.power or effect.toughness else ''
        self.parts.append('%s %s %s até o fim do turno' % (some_names(targets), 'ganha' if len(targets) == 1 else 'ganham',
                                                           ' e '.join(part for part in (stats, words) if part)))
        if effect.on == 'target':
            mark(self.marks, targets[0])

    def add_counters(self, perm, kind, amount, grown=False):
        for _ in range(amount if grown else self.grown(perm, kind, amount)):
            self.ok('add_counter', {'object_id': perm.id, 'counter_type': kind})

    def do_grow(self, effect, spell):
        view = self.view()
        targets = grow_targets(view, effect, self.self_id)
        self.last = [perm.id for perm in targets]
        for perm in targets:
            self.stack(perm, '+1/+1', min(effect.amount, MAX_SWARM))
            if effect.on == 'target':
                mark(self.marks, perm)
        if targets:
            self.parts.append('pôs %d marcador%s +1/+1 em %s' % (effect.amount, '' if effect.amount == 1 else 'es', some_names(targets)))
        elif spell:
            self.parts.append('não havia quem receber o marcador')

    def do_adapt(self, effect, spell):
        view = self.view()
        perm = self.me_perm(view)
        if perm is None:
            return
        if has_counter(perm, '+1/+1'):
            self.parts.append('%s já tem marcador +1/+1: não adapta' % perm.name)
            return
        self.add_counters(perm, '+1/+1', effect.amount)
        from . import triggers
        triggers.shout(self.game_id, 'monstrous', self.seat, perm.id)
        self.parts.append('%s adaptou %d (+%d/+%d)' % (perm.name, effect.amount, effect.amount, effect.amount))

    def do_proliferate(self, effect, spell):
        for _ in range(effect.amount):
            view = self.view()
            mine, theirs, poisoned = proliferate_choice(view)
            if not (mine or theirs or poisoned):
                self.parts.append('proliferou, sem marcador que valesse aumentar')
                return
            for perm in mine + theirs:
                for kind, value in perm.counters.items():
                    if to_count(value) > 0:
                        self.add_counters(perm, kind, 1)
            for other in poisoned:
                self.ok('poison', {'target_seat': other.seat, 'delta': 1})
            names = [perm.name + whose(view, perm, self.seat) for perm in mine + theirs] + [
                'veneno de %s' % other.nickname for other in poisoned]
            self.parts.append('proliferou: %s' % (', '.join(names[:8]) + ('...' if len(names) > 8 else '')))
            for perm in theirs:
                if perm.is_creature and has_counter(perm, '-1/-1') and perm.dies_to(1):
                    remove_perm(self.actor, perm, 'damage', self.inner)
                    self.parts.append('%s%s morreu' % (perm.name, whose(view, perm, self.seat)))

    def do_each_draw(self, effect, spell):
        view = self.view()
        if effect.who == 'each_player':
            seats = [other.seat for other in view.seats.values() if other.alive]
        elif effect.who == 'event':
            seats = self.seats_for(view, 'event')
        else:
            other = gift_seat(view)
            if other is None:
                return
            seats = [self.seat, other]
        names = []
        for seat in seats:
            actor = self.actor if seat == self.seat else actor_for_seat(view.game, seat)
            if actor is None:
                continue
            for _ in range(effect.amount):
                (actor.inner if self.inner else actor.act)('draw_card', {})
            names.append(view.seats[seat].nickname)
        many = '%d carta%s' % (effect.amount, '' if effect.amount == 1 else 's')
        self.parts.append('cada jogador comprou %s' % many if effect.who == 'each_player' else
                          '%s compraram %s cada' % (' e '.join(names), many))

    def do_strip(self, effect, spell):
        view = self.view()
        if effect.who == 'target':
            seat = strip_seat(view)
            victims = [view.seats[seat]] if seat is not None else []
        else:
            victims = [view.seats[seat] for seat in self.seats_for(view, effect.who) if view.seats[seat].hand_count]
        if not victims:
            if spell:
                self.parts.append('ninguém tinha carta na mão')
            return
        from .brains import brain_for
        for victim in victims:
            count = min(effect.amount, victim.hand_count)
            if count <= 0:
                continue
            if effect.how == 'random' and victim.seat != self.seat:
                other = actor_for_seat(view.game, victim.seat)
                (other.inner if self.inner else other.act)('discard_random', {'count': count})
                self.parts.append('%s descartou %d carta%s ao acaso' % (victim.nickname, count, '' if count == 1 else 's'))
                continue
            if not victim.is_bot:
                self.todo.append('%s descarta %d carta%s (a escolha é dele)' % (victim.nickname, count, '' if count == 1 else 's'))
                self.parts.append('%s precisa descartar %d carta%s' % (victim.nickname, count, '' if count == 1 else 's'))
                continue
            other = actor_for_seat(view.game, victim.seat)
            theirs = fresh(self.game_id, victim.seat)
            gone = brain_for(victim.level or 'medio').discards(theirs, count)
            from . import triggers
            for card in gone:
                triggers.discarded(self.game_id, victim.seat, card)
                other.ok('move_card', {'object_id': card.id, 'zone': 'graveyard'}, inner=self.inner)
            if gone:
                self.parts.append('%s descartou %s' % (victim.nickname, ', '.join(card.name for card in gone)))

    def do_exile_grave(self, effect, spell):
        view = self.view()
        if effect.who == 'card':
            card = grave_target(view, effect)
            if card is None:
                if spell:
                    self.parts.append('não havia carta para exilar')
                return
            self.ok('move_card', {'object_id': card.id, 'zone': 'exile'})
            mark(self.marks, card)
            self.parts.append('exilou %s do cemitério de %s' % (card.name, view.seats[card.seat].nickname))
            return
        piles = grave_piles(view)
        if effect.who == 'target':
            seat = max((other.seat for other in view.opponents() if piles.get(other.seat)), key=lambda item: len(piles[item]), default=None)
            seats = [seat] if seat is not None else []
        elif effect.who == 'each_opp':
            seats = [other.seat for other in view.opponents()]
        else:
            seats = list(piles)
        names = []
        for seat in seats:
            for card_id in piles.get(seat) or ():
                self.ok('move_card', {'object_id': card_id, 'zone': 'exile'})
            if piles.get(seat):
                names.append('%s (%d)' % (view.seats[seat].nickname, len(piles[seat])))
        self.parts.append('exilou o cemitério de %s' % ', '.join(names) if names else 'os cemitérios já estavam vazios')

    def do_drains(self, effect, spell):
        view = self.view()
        amount = max(0, count_value(view, self.seat, effect.count))
        self.do_drain(replace(effect, kind='drain', amount=amount, count=None), spell)

    def do_gains(self, effect, spell):
        amount = effect.amount * max(0, count_value(self.view(), self.seat, effect.count))
        change_life(self.actor, self.seat, amount, self.inner)
        self.parts.append('ganhou %d de vida' % amount)

    def do_loses(self, effect, spell):
        amount = effect.amount * max(0, count_value(self.view(), self.seat, effect.count))
        change_life(self.actor, self.seat, -amount, self.inner)
        self.parts.append('perdeu %d de vida' % amount)

    def do_swarm(self, effect, spell):
        amount = max(0, count_value(self.view(), self.seat, effect.count))
        if not amount:
            self.parts.append('não criou ficha (a contagem deu zero)')
            return
        ids, left = [], min(amount, MAX_SWARM)
        while left > 0:
            token = {**effect.token, 'count': min(left, 50)}       # a mesa cria ate 50 por vez
            ids.extend(self.make_tokens(token))
            left -= token['count']
        S.mark_fresh(self.game_id, self.seat, ids)
        self.last = ids
        self.parts.append('criou %s' % token_text({**effect.token, 'count': len(ids)}))
        if amount > MAX_SWARM:
            self.todo.append('a conta dava %d fichas; a mesa recebeu %d' % (amount, len(ids)))

    def do_dig(self, effect, spell):
        view = self.view()
        top = library_cards(view)[:effect.amount]
        if not top:
            return
        options = dig_options(top, effect)
        chosen = pick(self.choices.ask('dig_choice', view, effect, options), options, effect.take) if options else []
        if not effect.optional and len(chosen) < min(effect.take, len(options)):
            chosen = chosen + [card for card in options if not any(card is other for other in chosen)]
            chosen = chosen[:effect.take]
        rest = [card for card in top if not any(card is other for other in chosen)]
        shown = effect.optional or effect.to == 'battlefield'            # "you may reveal a creature card": o nome e publico
        for card in chosen:
            if effect.to == 'battlefield':
                self.arrive(card, tapped=effect.tapped)
            else:
                self.ok('move_card', {'object_id': card.id, 'zone': 'hand'})
            if shown:
                mark(self.marks, card)
        for card in rest:
            if effect.how == 'graveyard':
                self.ok('move_card', {'object_id': card.id, 'zone': 'graveyard'})
            else:
                self.ok('put_bottom', {'object_id': card.id})
        text = 'olhou as %d cartas do topo' % len(top)
        if chosen:
            names = ', '.join(card.name for card in chosen) if shown else (
                'uma carta' if len(chosen) == 1 else '%d cartas' % len(chosen))
            text += ' e pôs %s %s' % (names, 'em campo' if effect.to == 'battlefield' else 'na mão')
        else:
            text += ' e não pegou nada'
        if rest:
            text += ' (o resto foi para o %s)' % ('cemitério' if effect.how == 'graveyard' else 'fundo')
        self.parts.append(text)

    def do_top_land(self, effect, spell):
        view = self.view()
        top = library_cards(view)[:1]
        if not top:
            return
        card = top[0]
        mark(self.marks, card)
        if card.info.is_land:
            self.arrive(card, tapped=effect.tapped)
            self.parts.append('revelou %s e pôs em campo%s' % (card.name, ' virado' if effect.tapped else ''))
        elif effect.how == 'draw':
            (self.actor.inner if self.inner else self.actor.act)('draw_card', {})
            self.parts.append('revelou %s e comprou a carta' % card.name)
        else:
            self.ok('move_card', {'object_id': card.id, 'zone': 'hand'})
            self.parts.append('revelou %s e pôs na mão' % card.name)

    def do_cheat(self, effect, spell):
        view = self.view()
        options = cheat_options(view, effect)
        chosen = pick(self.choices.ask('cheat_choice', view, effect, options), options, 1) if options else []
        if not chosen:
            if spell:
                self.parts.append('não tinha carta na mão para pôr em campo')
            return
        self.arrive(chosen[0], tapped=effect.tapped)
        self.last = [chosen[0].id]
        mark(self.marks, chosen[0])
        self.parts.append('pôs %s da mão em campo' % chosen[0].name)

    def do_trade(self, effect, spell):
        """"[You may] sacrifice a creature. If you do, ..." """
        view = self.view()
        view.source_id = self.self_id
        cost, gains = effect.riders[0], effect.riders[1:]
        if effect.optional and trade_value(self.brain, view, effect) <= 0:
            self.parts.append('preferiu não pagar')
            return
        if not self.pay(cost, False):
            self.parts.append('não tinha como pagar')
            return
        for gain in gains:
            self.one(gain, spell)

    def do_modal(self, effect, spell):
        view = self.view()
        view.source_id = self.self_id
        if effect.take > 1:
            ranked = sorted(range(len(effect.modes)), key=lambda index: mode_value(self.brain, view, effect.modes[index]), reverse=True)
            chosen = ranked[:effect.take]
            if effect.how != 'exact':           # "um ou mais": so os que ajudam (pelo menos um)
                chosen = [index for index in chosen if mode_value(self.brain, view, effect.modes[index]) > 0] or ranked[:1]
            for index in sorted(chosen):
                for inner in effect.modes[index]:
                    self.one(inner, spell)
            return
        modes = list(enumerate(effect.modes))
        if effect.how in ('turn', 'ever'):         # "choose one that hasn't been chosen this turn"
            saved = (view.seat_state().get('modes') or {}).get(str(self.self_id)) or [0, []]
            used = saved[1] if effect.how == 'ever' or saved[0] == view.turn else []
            modes = [(index, mode) for index, mode in modes if index not in used]
            if not modes:
                return
        index, mode = max(modes, key=lambda item: mode_value(self.brain, view, item[1]))
        if effect.how in ('turn', 'ever'):
            S.change_seat(self.game_id, self.seat, lambda mine: mine.update(modes={**(mine.get('modes') or {}), str(self.self_id): [view.turn, used + [index]]}))
        for inner in mode:
            self.one(inner, spell)


# ==================================================================== bloco 3: quem recebe, quanto vale, como paga
MAX_SWARM = 200
# Marcadores que so fazem bem a quem controla. Saga, cumulative upkeep, "time" e afins ficam de fora: aumentar pode ser ruim
GOOD_COUNTERS = frozenset(['+1/+1', '+1/+0', '+0/+1', 'loyalty', 'charge', 'page', 'oil', 'story', 'gold', 'quest', 'study',
                           'foreshadow', 'ki', 'level', 'shield', 'brick', 'treasure', 'growth', 'spore', 'loot', 'arrow',
                           'flying', 'first strike', 'double strike', 'deathtouch', 'lifelink', 'trample', 'vigilance', 'reach',
                           'hexproof', 'indestructible', 'menace', 'haste'])
HARM_COUNTERS = frozenset(['-1/-1', 'stun'])


def to_count(value):
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def has_counter(perm, kind):
    return to_count(perm.counters.get(kind)) > 0


def some_names(perms, most=6):
    return ', '.join(perm.name for perm in perms[:most]) + (' e mais %d' % (len(perms) - most) if len(perms) > most else '')


def pump_many(game_id, ids, turn, power, toughness, keywords=()):
    """pump_perm para varias criaturas de uma vez (uma gravacao so)."""
    def apply(state):
        pumped = {key: value for key, value in (state.get('pump') or {}).items()
                  if isinstance(value, dict) and value.get('turn') == turn}
        for perm_id in ids:
            old = pumped.get(str(perm_id)) or {}
            pumped[str(perm_id)] = {'turn': turn, 'power': int(old.get('power') or 0) + power,
                                    'toughness': int(old.get('toughness') or 0) + toughness,
                                    'keywords': sorted(set(old.get('keywords') or ()) | set(keywords))}
        state['pump'] = pumped
    S.change(game_id, apply)


def need_met(view, need):
    """A condicao lida por cards.read_need vale agora?"""
    if not need:
        return True
    if need[0] == 'turn':
        return (view.active_seat == view.me) == (need[1] == 'mine')
    if need[0] == 'main':
        return view.active_seat == view.me and view.phase in ('main1', 'main2')
    if need[0] in ('at least', 'at most'):
        have = count_value(view, view.me, need[1])
        return have >= need[2] if need[0] == 'at least' else have <= need[2]
    what, least = need
    if what == 'graveyard':
        return len(view.graveyard) >= least
    return len(own_matching(view, what)) >= least


def untap_worth(view, perm):
    """Quanto vale desvirar esta permanente propria agora."""
    if not perm.tapped:
        return 0.0
    info = perm.info
    spends = any(not card.info.is_land for card in view.hand)
    worth = 0.0
    if info.is_mana_source:
        worth = 0.5 * max(1, info.mana_amount) if spends else 0.05
    if perm.is_creature:
        worth = max(worth, 0.2 + 0.1 * max(0, perm.power))        # volta a poder bloquear
    if any(ability.tap for ability in info.abilities):
        worth = max(worth, 0.4)
    return worth


def untap_targets(view, effect, self_id=''):
    if effect.on in ('self', 'host'):
        perm = D.host_of(view, self_id) if effect.on == 'host' else view.perm(self_id) if self_id else None
        return [perm] if perm is not None and perm.tapped else []
    if effect.on == 'all':
        options = [perm for perm in own_matching(view, effect.target) if perm.tapped]
    else:
        options = [perm for perm in legal_targets(view, effect.target, view.me) if perm.seat == view.me and perm.tapped
                   and not (effect.how == 'other' and perm.id == str(self_id))]
    options.sort(key=lambda perm: untap_worth(view, perm), reverse=True)
    return options[:effect.amount]


def tap_target(brain, view, effect):
    """O que virar do oponente: a criatura que poderia bloquear e mais atrapalha."""
    options = [perm for perm in legal_targets(view, effect.target, view.me) if perm.seat != view.me and not perm.tapped]
    return max(options, key=lambda perm: (perm.is_creature and perm.can_block, brain.target_value(view, perm))) if options else None


def tap_many(brain, view, effect, self_id=''):
    if effect.on == 'self':
        perm = view.perm(self_id) if self_id else None
        return [perm] if perm is not None and not perm.tapped else []
    if effect.on == 'all':
        return [perm for perm in view.field if perm.seat != view.me and not perm.tapped and filter_match(effect.target, perm, view.me)]
    options = [perm for perm in legal_targets(view, effect.target, view.me) if perm.seat != view.me and not perm.tapped]
    options.sort(key=lambda perm: (perm.is_creature and perm.can_block, brain.target_value(view, perm)), reverse=True)
    return options[:effect.amount]


def boost_targets(brain, view, effect, self_id=''):
    if effect.on in ('self', 'host'):
        perm = D.host_of(view, self_id) if effect.on == 'host' else view.perm(self_id) if self_id else None
        return [perm] if perm is not None and perm.is_creature else []
    if effect.on == 'group':
        return [perm for perm in own_matching(view, effect.target) if perm.is_creature
                and not (effect.how == 'other' and perm.id == str(self_id))]
    options = [perm for perm in legal_targets(view, effect.target, view.me) if perm.seat == view.me and perm.is_creature]
    ready = [perm for perm in options if perm.can_attack and not perm.has('unblockable')]
    if effect.take > 1:
        return sorted(ready or options, key=lambda perm: (perm.power, creature_value(perm)), reverse=True)[:effect.take]
    return [max(ready or options, key=lambda perm: (perm.power, creature_value(perm)))] if options else []


def grow_targets(view, effect, self_id=''):
    if effect.on == 'group':
        return [perm for perm in own_matching(view, effect.target) if not (effect.how == 'other' and perm.id == str(self_id))]
    options = [perm for perm in legal_targets(view, effect.target, view.me) if perm.seat == view.me
               and not (effect.how == 'other' and perm.id == str(self_id))]
    options.sort(key=lambda perm: (perm.is_creature, creature_value(perm) if perm.is_creature else 0.0), reverse=True)
    return options[:max(1, effect.take)]


def proliferate_choice(view):
    """(permanentes minhas, permanentes deles, oponentes com veneno) que ganham mais um marcador de cada tipo que tem."""
    mine, theirs = [], []
    for perm in view.field:
        kinds = {kind for kind, value in perm.counters.items() if to_count(value) > 0}
        if not kinds:
            continue
        if perm.seat == view.me and kinds <= GOOD_COUNTERS:
            mine.append(perm)
        elif perm.seat != view.me and kinds <= HARM_COUNTERS:
            theirs.append(perm)
    return mine, theirs, [other for other in view.opponents() if to_count(getattr(other.gp, 'poison_counters', 0)) > 0]


def gift_seat(view):
    """Oponente que compra junto ("you and target opponent each draw"): o que menos ameaca."""
    from .brains import seat_threat
    others = view.opponents()
    return min(others, key=lambda other: seat_threat(view, other.seat, view.me)).seat if others else None


def strip_seat(view):
    others = [other for other in view.opponents() if other.hand_count]
    return max(others, key=lambda other: other.hand_count).seat if others else None


def grave_piles(view):
    """{assento: [ids das cartas no cemiterio]} (cemiterio e publico)."""
    from game.models import GameObject
    piles = {}
    for card_id, owner in GameObject.objects.filter(game=view.game, zone='graveyard').values_list('id', 'owner_id'):
        seat = view.seat_of.get(owner)
        if seat is not None:
            piles.setdefault(seat, []).append(str(card_id))
    return piles


def grave_target(view, effect):
    """A melhor carta para exilar do cemiterio de um oponente, ou None."""
    from game.models import GameObject
    from .view import zone_cards
    best = None
    for other in view.opponents():
        for card in zone_cards(view, list(GameObject.objects.filter(game=view.game, owner=other.gp, zone='graveyard')), other.seat):
            if card_matches(effect.target, card.info):
                worth = creature_value_of_card(card) if card.info.is_creature else 0.2 * card.info.cmc
                if best is None or worth > best[0]:
                    best = (worth, card)
    return best[1] if best else None


def dig_options(cards, effect):
    return [card for card in cards if card_matches(effect.target, card.info)
            and not (effect.to == 'battlefield' and (not card.info.is_permanent or card.info.x_count))]


def cheat_options(view, effect):
    return [card for card in view.hand if card_matches(effect.target, card.info) and card.info.is_permanent and not card.info.x_count]


def trade_value(brain, view, effect):
    cost = effect.riders[0]
    paid = cost_value(brain, view, cost, view.source_id)
    if paid is None:
        return NEG
    total = -paid
    for gain in effect.riders[1:]:
        value = value_of(brain, view, gain, True)
        if value <= NEG / 2 or value == HOLD:
            return NEG
        total += value
    return total


def mode_value(brain, view, mode):
    total = 0.0
    for effect in mode:
        value = value_of(brain, view, effect, False)
        total += -1.0 if value == HOLD else value
    return total


def cost_objects(brain, view, effect, self_id=''):
    """O que o bot entrega para pagar uma parte de custo (sacrificar, descartar, virar outra): lista, ou None se nao da."""
    self_id = str(self_id or '')
    if effect.kind == 'sacrifice':
        options = own_matching(view, effect.target, exclude=self_id)
        chosen = pick(Choices(brain).ask('sacrifice_choice', view, effect, options), options, effect.amount)
        if len(chosen) < effect.amount:
            chosen = sorted(options, key=perm_value)[:effect.amount]
    elif effect.kind == 'discard':
        ranked = brain.discards(view, len(view.hand))
        chosen = [card for card in ranked if card_matches(effect.target, card.info)][:effect.amount]
    elif effect.kind == 'tap_own':
        options = [perm for perm in own_matching(view, effect.target, exclude=self_id) if not perm.tapped]
        if effect.how == 'power':              # tripular: quem nao vai atacar primeiro, ate somar o poder
            chosen, total = [], 0
            for perm in sorted((perm for perm in options if perm.power > 0), key=lambda perm: (perm.can_attack, perm_value(perm))):
                if total >= effect.amount:
                    break
                chosen.append(perm)
                total += perm.power
            return chosen if total >= effect.amount else None
        chosen = sorted(options, key=perm_value)[:effect.amount]
    else:
        return None
    return chosen if len(chosen) >= effect.amount else None


def cost_value(brain, view, effect, self_id=''):
    """Quanto custa ao bot pagar esta parte (>= 0), ou None se ele nao tem como."""
    if effect.kind == 'pay':
        from .mana import Wallet
        able = Wallet(view.game, view.seats[view.me].gp).payable_cost(effect.how, '')
        return None if able is None else -D.value(brain, view, effect)
    if effect.kind == 'sac_self':
        perm = view.perm(self_id) if self_id else None
        return perm_value(perm) if perm is not None else None
    if effect.kind == 'lose':
        return None if effect.amount >= view.my.life else effect.amount * life_weight(view.my.life) * 0.6
    chosen = cost_objects(brain, view, effect, self_id)
    if chosen is None:
        return None
    if effect.kind == 'discard':
        return sum(0.9 if card.info.playable and not card.info.is_land else 0.4 for card in chosen)
    if effect.kind == 'tap_own':
        if effect.how == 'power':
            return sum(0.35 * perm.power if perm.can_attack else 0.15 for perm in chosen)
        return 0.2 * len(chosen)
    lands = len(view.lands(view.me))
    return sum(max(perm_value(perm), 3.0 if lands <= 6 else 1.5) if perm.is_land else perm_value(perm) for perm in chosen)


def ability_cost_value(brain, view, ability, perm):
    """O custo de uma habilidade alem de mana, vida e do proprio sacrificio, ou None se nao da para pagar."""
    total = perm_value(perm) if ability.exile else 0.0
    if ability.remove:
        kind, amount = ability.remove
        if to_count(perm.counters.get(kind)) < amount:
            return None
        if kind == '+1/+1':
            total += 1.2 * amount
            if perm.is_creature and perm.toughness - amount <= 0:
                total += perm_value(perm)                # tira o ultimo marcador: a criatura morre
        else:
            total += 0.15 * amount
    for cost in ability.costs:
        value = cost_value(brain, view, cost, perm.id)
        if value is None:
            return None
        total += value
    return total


def ability_kills_itself(ability, perm):
    return bool(ability.remove and ability.remove[0] == '+1/+1' and perm.is_creature and 'toughness' not in perm.unknown
                and perm.toughness - ability.remove[1] <= 0)


def land_color(view, gp, info):
    """Cor para "escolha uma cor ao entrar": a que mais falta para as cartas da mao e o comandante. '' se nao ha."""
    from engine.assist.table import commander_identity
    identity = [color for color in commander_identity(gp) if color != info.not_color]
    if gp.deck.commander_id is None:     # mesa-limitada: sem comandante, valem as cores do deck (ou todas)
        identity = [color for color in (gp.deck.color_identity or 'WUBRG') if color in 'WUBRG' and color != info.not_color]
    if not identity:
        return ''
    have = set()
    for perm in view.lands(view.me):
        have |= perm.info.land_colors
    want = {color: 0.0 for color in identity}
    for other in view.hand + view.command:
        for color in want:
            want[color] += (other.info.mana_cost or '').count(color)
    return max(identity, key=lambda color: (color not in have, want[color], -identity.index(color)))


def jail(game_id, seat, source_id, card_id):
    """"Exile ... until ~ leaves the battlefield": anota quem prendeu quem ({id da permanente: [ids exilados]})."""
    def apply(mine):
        held = {key: list(ids) for key, ids in (mine.get('jail') or {}).items()}
        held.setdefault(str(source_id), []).append(str(card_id))
        mine['jail'] = held
    S.change_seat(game_id, seat, apply)


def open_jails(game, state):
    """Permanente que prendia (Banishing Light) saiu do campo: o que ela exilou volta para o dono. Devolve quantas voltaram."""
    from game.models import GameObject
    back = 0
    for seat, saved in (state.get('seats') or {}).items():
        held = saved.get('jail') if isinstance(saved, dict) else None
        if not held:
            continue
        there = {str(item) for item in GameObject.objects.filter(game=game, id__in=list(held), zone='battlefield').values_list('id', flat=True)}
        gone = [key for key in held if key not in there]
        if not gone:
            continue
        actor = actor_for_seat(game, int(seat))
        names, bots = [], []
        for obj in GameObject.objects.filter(game=game, zone='exile', id__in=[item for key in gone for item in held[key]]
                                             ).select_related('card', 'owner__player'):
            try:
                actor.ok('move_card', {'object_id': str(obj.id), 'zone': 'battlefield'}, inner=True)
            except BotActionFailed:
                continue
            names.append('%s (de %s)' % (obj.card.name if obj.card else obj.token_name, obj.owner.player.nickname))
            if getattr(obj.owner.player, 'is_bot', False):
                bots.append((obj.owner.seat_position, str(obj.id)))

        def apply(mine):
            mine['jail'] = {key: ids for key, ids in (mine.get('jail') or {}).items() if key not in gone}
        S.change_seat(game.id, int(seat), apply)
        for owner_seat, card_id in bots:
            S.mark_fresh(game.id, owner_seat, [card_id])
        if names:
            actor.say('O que estava exilado voltou ao campo (a permanente que prendia saiu): %s' % ', '.join(names), 'manual',
                      {'bot': True, 'seat': int(seat)}, inner=True)
            back += len(names)
    return back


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


def place_curse(view, card_id):
    """Aura de jogador (Curse of Opulence): no oponente com menos defesa, que e quem mais vai ser atacado."""
    foes = view.opponents()
    if not foes:
        return 'sem oponente para encantar'
    foe = min(foes, key=lambda other: (len(view.creatures(other.seat)), other.life, other.seat))
    note_choice(view.game.id, view.me, card_id, str(foe.seat))
    return 'encantou %s' % foe.nickname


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
    from . import loops
    extra = loops.wishes(view).get(card.name, 0.0) if to != 'graveyard' else 0.0       # fecha um combo do deck
    return _card_wish(view, card, to) + extra


def _card_wish(view, card, to):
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
        if not card_matches(effect.target, info) or effect.target.others and card.id == str(view.own_id):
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
        to = 'hand' if effect.to == 'top' else effect.to
        ranked = sorted(options, key=lambda card: card_wish(view, card, to) - cost * int(card.info.cmc or 0), reverse=True)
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

    def dig_choice(self, view, effect, options):
        """Quais das cartas olhadas ficam (as que passam no filtro), ate effect.take."""
        where = 'battlefield' if effect.to == 'battlefield' else 'hand'
        return sorted(options, key=lambda card: card_wish(view, card, where), reverse=True)[:effect.take]

    def cheat_choice(self, view, effect, options):
        return sorted(options, key=lambda card: card_wish(view, card, 'battlefield'), reverse=True)[:1]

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
    found = D.value(brain, view, effect, spell)
    if found is not None:
        return found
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
        value = sum(card_wish(view, card, 'hand' if effect.to == 'top' else effect.to) for card in chosen) * (
            {'battlefield': 1.0, 'top': 0.3}.get(effect.to, 0.6))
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
        if effect.on == 'self':
            own = view.perm(view.source_id) if view.source_id and effect.about != 'last' else None
            if own is None and effect.about == 'last' and spell:         # "Put a +1/+1 counter on target creature you control. Then it fights ..."
                return value_of(brain, view, replace(effect, about='', on=''), spell)
            if own is None:
                return 0.5 if theirs else 0.0       # ainda na mao: nao da para saber quem ela mata
            mine = [own]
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
            in_hand = sum(1 for card in view.hand if card.info.is_land and card_matches(effect.target, card.info))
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
    # ---------------------------------------------------------------- bloco 3
    mine_turn = view.active_seat == me and view.phase == 'main1'
    if kind == 'untap':
        if effect.on == 'all' and not any(perm.tapped for perm in own_matching(view, effect.target)):
            # Magica que desvira terrenos: os terrenos viram para paga-la, entao contam como virados
            lands = len(view.lands(me)) if spell and effect.target.types == ('land',) else 0
            return 0.4 * min(lands, effect.amount) if lands else 0.0
        targets = untap_targets(view, effect, view.source_id)
        if not targets:
            return HOLD if spell and effect.on == 'target' else 0.0
        value = sum(untap_worth(view, perm) for perm in targets)
        if view.source_id and all(perm.info.is_mana_source and not perm.is_creature for perm in targets):
            made = sum(max(1, perm.info.mana_amount) for perm in targets)
            if effect.on == 'self':
                return 0.6 if targets[0].info.stays_tapped else 0.0       # Grim Monolith: pronto para o proximo turno
            if made <= view.source_cost:
                return 0.0                                                # gasta mais mana do que desvira
        return value
    if kind == 'tap':
        if effect.on == 'self':
            return 0.0
        if effect.on == 'all' or effect.amount > 1:
            hit = [perm for perm in tap_many(brain, view, effect, view.source_id) if perm.is_creature and perm.can_block]
            able = [perm for perm in view.creatures(me) if perm.can_attack]
            return 0.25 * len(able) * min(4, len(hit)) if mine_turn and able and hit else (HOLD if spell else 0.0)
        target = tap_target(brain, view, effect)
        ready = [perm for perm in view.creatures(me) if perm.can_attack]
        if target is None:
            return NEG if spell else 0.0
        if not mine_turn or not ready or not (target.is_creature and target.can_block):
            return HOLD if spell else 0.0
        return 0.7 + 0.1 * len(ready)
    if kind == 'boost':
        if not view.source_id and effect.on == 'self':
            return 0.3
        targets = boost_targets(brain, view, effect, view.source_id)
        times = max(0, count_value(view, me, effect.count)) if effect.count else 1
        power = effect.power * times
        if not targets:
            return NEG if spell else 0.0
        if not mine_turn:
            return HOLD if spell else 0.0
        if effect.toughness < 0:              # {R}: +1/-1: so quem continua vivo
            targets = [perm for perm in targets if perm.toughness + effect.toughness * times > 0]
        ready = [perm for perm in targets if perm.can_attack
                 or ('haste' in effect.keywords and perm.fresh and not perm.tapped and not perm.locked and not perm.has('defender') and perm.power > 0)]
        if not ready:
            return HOLD if spell else 0.0
        if 'unblockable' in effect.keywords:
            walls = any(perm.can_block for other in view.opponents() for perm in view.creatures(other.seat))
            strong = max(perm.power for perm in ready)
            return brain.face_value(view, strong) if walls and strong > 0 else (HOLD if spell else 0.0)
        reach = sum(perm.power + power for perm in ready)
        for other in view.opponents():
            if reach >= other.life and not any(perm.can_block for perm in view.creatures(other.seat)):
                return 500.0
        new = [word for word in effect.keywords if any(not perm.has(word) for perm in ready)]
        if not power and not new:
            return HOLD if spell else 0.0
        return 0.35 * power * len(ready) + 0.25 * len(new) * min(3, len(ready))
    if kind == 'grow':
        if not view.source_id and not spell and effect.on == 'group':
            return 0.5 * effect.amount * len(own_matching(view, effect.target))
        targets = [perm for perm in grow_targets(view, effect, view.source_id) if perm.is_creature]
        if not targets:
            return NEG if spell else 0.0
        return 1.2 * effect.amount * len(targets)
    if kind == 'adapt':
        perm = view.perm(view.source_id) if view.source_id else None
        return 0.0 if perm is None or has_counter(perm, '+1/+1') else 1.2 * effect.amount
    if kind == 'proliferate':
        mine, theirs, poisoned = proliferate_choice(view)
        total = 0.0
        for perm in mine:
            total += 1.0 if has_counter(perm, '+1/+1') and perm.is_creature else 0.7 if has_counter(perm, 'loyalty') else 0.3
        total += sum(0.8 for _ in theirs) + sum(1.5 for _ in poisoned)
        return total * effect.amount
    if kind == 'each_draw':
        others = len(view.opponents()) if effect.who == 'each_player' else 1
        if view.my.library_count <= effect.amount + 1:
            return NEG
        return (1.6 - 0.6 * others) * effect.amount + (0.8 if len(view.hand) <= 2 else 0.0)
    if kind == 'strip':
        if effect.who == 'target':
            seat = strip_seat(view)
            hit = min(effect.amount, view.seats[seat].hand_count) if seat is not None else 0
        else:
            hit = sum(min(effect.amount, other.hand_count) for other in view.opponents())
        return 0.8 * hit if hit else (NEG if spell else 0.0)
    if kind == 'exile_grave':
        if effect.who == 'card':
            card = grave_target(view, effect)
            return (0.4 + (0.1 * card.info.cmc)) if card is not None else (NEG if spell else 0.0)
        piles = grave_piles(view)
        sizes = [len(piles.get(other.seat) or ()) for other in view.opponents()]
        worth = 0.12 * (max(sizes, default=0) if effect.who == 'target' else sum(sizes))
        if effect.who == 'all':
            worth -= 0.15 * len(piles.get(me) or ())
        return worth if worth >= 0.6 else (HOLD if spell else 0.0)
    if kind == 'drains':
        amount = count_value(view, me, effect.count)
        if amount <= 0:
            return NEG if spell else 0.0
        others = view.opponents()
        return sum(brain.face_value(view, amount, other.seat) for other in others) + (0.15 * amount * len(others) if effect.how == 'same' else 0)
    if kind == 'gains':
        return effect.amount * max(0, count_value(view, me, effect.count)) * (0.35 if view.my.life <= 10 else 0.12)
    if kind == 'loses':
        amount = effect.amount * max(0, count_value(view, me, effect.count)) + 1      # +1: a conta pode crescer (comprou antes)
        return NEG if amount >= view.my.life else -amount * life_weight(view.my.life) * 0.5
    if kind == 'swarm':
        amount = count_value(view, me, effect.count)
        if amount <= 0:
            return NEG if spell else 0.0
        from .brains import stats_value
        token = effect.token
        each = 0.6 if token.get('power') in ('', None) else stats_value(int(token['power']), int(token['toughness']), token.get('keywords') or (), token=True)
        return each * min(amount, 20)
    if kind == 'dig':
        if view.my.library_count <= effect.take + 1:
            return NEG
        sure = effect.target is None or effect.target == Filter()
        if effect.to == 'battlefield':
            return 2.0 * effect.take
        return (1.6 + 0.1 * effect.amount) * effect.take if sure else 1.2
    if kind == 'top_land':
        return 1.7 if view.my.library_count > 2 else NEG
    if kind == 'cheat':
        options = cheat_options(view, effect)
        best = max((card_wish(view, card, 'battlefield') for card in options), default=0.0)
        return 0.7 * best if best > 0 else (NEG if spell else 0.0)
    if kind == 'trade':
        value = trade_value(brain, view, effect)
        if value > 0:
            return value
        return NEG if spell else (0.0 if effect.optional or value <= NEG / 2 else value)
    if kind == 'modal':
        best = max(mode_value(brain, view, mode) for mode in effect.modes)
        return best if best > 0 or not spell else HOLD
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
    if effect.on == 'share':
        # Myriad Landscape: os dois tem de ser do mesmo tipo de terreno; o tipo que falta e que tem dois na biblioteca
        groups = {}
        for obj in options:
            for word in BASIC_NAMES[:5]:
                if word in obj.card.type_line:
                    groups.setdefault(word, []).append(obj)
        if groups:
            best = max(groups, key=lambda word: (min(len(groups[word]), effect.amount), -have.get(word, 0)))
            options = groups[best]
        else:
            options = options[:1]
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
