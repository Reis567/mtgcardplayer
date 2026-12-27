"""BOT: aplica na mesa os efeitos que phrases.py monta (rodada 6). E a segunda metade de effects.Applier.

As regras sao as de effects.py: so mexe no que a frase manda, pelas acoes de mesa, e escreve em `parts` o que fez.
O que so a pessoa pode escolher (a mao dela, o que ela sacrifica) vai para `todo`, em uma frase.
"""
from dataclasses import replace

from . import families as F
from . import seats as S
from .actor import BotActionFailed, actor_for_seat
from .brains import HOLD, NEG, creature_value, creature_value_of_card, legal_targets, life_weight, perm_value, stats_value
from .cards import X_MARK, _swap_x, card_matches
from .phrases import COUNT_MARK
from .view import count_value, filter_match, library_cards, zone_cards

MOST = 200                    # teto de qualquer contagem (fichas, marcadores, vida nao tem teto)
COUNTER_NAMES = {'charge': 'de carga', 'quest': 'de missão', 'time': 'de tempo', 'oil': 'de óleo', 'shield': 'de escudo',
                 'indestructible': 'de indestrutível', 'stun': 'de atordoamento'}


def plural(amount, one, many=None):
    return '%d %s' % (amount, one if amount == 1 else many or one + 's')


def times(effect, n):
    """O efeito feito `n` vezes de uma vez ("draw a card for each ...")."""
    changes = {key: getattr(effect, key) * n for key in ('amount', 'power', 'toughness') if getattr(effect, key)}
    if effect.token:
        changes['token'] = {**effect.token, 'count': min(MOST, effect.token['count'] * n)}
    if effect.kind == 'mana' and effect.how != 'any':
        changes = {'amount': effect.amount * n}
    return replace(effect, **changes)


def solved(effect, n):
    """Os efeitos de um 'counted' com a contagem no lugar."""
    if effect.how == 'each':
        return [times(part, n) for part in effect.riders]
    return [_swap_x(part, n, COUNT_MARK) for part in effect.riders]


def bind(effect, self_id):
    """"another creature": o filtro passa a dizer qual permanente fica de fora."""
    if not self_id:
        return effect
    target = effect.target
    if target is not None and target.others:
        target = replace(target, not_id=str(self_id))
    riders = [bind(rider, self_id) for rider in effect.riders] if effect.riders else effect.riders
    if target is effect.target and riders is effect.riders:
        return effect
    return replace(effect, target=target, riders=riders)


def players(view, who, event=None):
    """Assentos que uma palavra de jogador pega. 'target' e escolhido por quem aplica."""
    if who == 'you':
        return [view.me]
    if who == 'that':
        return []
    if who == 'event':
        seat = (event or {}).get('player')
        return [seat] if seat in view.seats and view.seats[seat].alive else []
    return [other.seat for other in view.seats.values() if other.alive and (who == 'each_player' or other.seat != view.me)]


def host_of(view, self_id):
    me = view.perm(self_id) if self_id else None
    return view.perm(me.attached_to) if me is not None and getattr(me, 'attached_to', None) else None


def reached(brain, view, effect, self_id=''):
    """As permanentes em que o efeito cai (na ordem de preferencia do bot, quando ele escolhe)."""
    if effect.on in ('self', ''):
        perm = view.perm(self_id) if self_id else None
        return [perm] if perm is not None else []
    if effect.on == 'host':
        perm = host_of(view, self_id)
        return [perm] if perm is not None else []
    if effect.on == 'group':
        return [perm for perm in view.field if filter_match(effect.target, perm, view.me)
                and not (effect.how == 'other' and perm.id == str(self_id))]
    options = legal_targets(view, effect.target, view.me)
    if harmful(effect):
        options = [perm for perm in options if perm.seat != view.me]
        need = effect.amount if effect.kind == 'mark' else 0
        options.sort(key=lambda perm: (bool(need) and perm.is_creature and perm.dies_to(need), brain.target_value(view, perm)), reverse=True)
    else:
        options = [perm for perm in options if perm.seat == view.me]
        options.sort(key=lambda perm: (perm.is_creature, creature_value(perm) if perm.is_creature else 0.0), reverse=True)
    return options[:max(1, effect.take)]


def harmful(effect):
    return effect.kind in ('nofight', 'steal') or effect.kind == 'mark' and effect.how in ('-1/-1', 'stun')


def etb_worth(brain, view, card):
    """Quanto vale a carta entrar em campo de novo."""
    from .effects import value_of
    total = 0.0
    for effect in card.info.etb:
        value = value_of(brain, view, effect, False)
        total += value if NEG / 2 < value != HOLD else 0.0
    return total


def blink_choice(brain, view, effect):
    options = [(etb_worth(brain, view, perm), perm) for perm in legal_targets(view, effect.target, view.me)
               if perm.seat == view.me and not perm.is_token and not perm.face_down and perm.info.etb]
    options = [item for item in options if item[0] > 0.5]
    return max(options, key=lambda item: item[0]) if options else (0.0, None)


def steal_choice(brain, view, effect):
    options = [perm for perm in legal_targets(view, effect.target, view.me) if perm.seat != view.me]
    return max(options, key=lambda perm: brain.target_value(view, perm)) if options else None


def raise_choice(view, effect):
    """A melhor criatura de qualquer cemiterio (cemiterio e publico)."""
    from game.models import GameObject
    from .effects import card_wish, regrow_options
    found = [(card_wish(view, card, 'battlefield'), card) for card in regrow_options(view, replace(effect, to='battlefield'))]
    for other in view.opponents():
        for card in zone_cards(view, list(GameObject.objects.filter(game=view.game, owner=other.gp, zone='graveyard')), other.seat):
            info = card.info
            if card_matches(effect.target, info) and info.is_permanent and not info.chooses_color and not info.x_count:
                found.append((creature_value_of_card(card) if info.is_creature else 1.0 + 0.55 * info.cmc, card))
    return max(found, key=lambda item: item[0]) if found else (0.0, None)


def sweep_dead(view, effect):
    dead = []
    for perm in view.field:
        if perm.is_creature and filter_match(effect.target, perm, view.me) and perm.dies_to(effect.amount) \
                and (effect.how == 'shrink' or not perm.has('indestructible')):
            dead.append(perm)
    return dead


def divided(brain, view, effect):
    """[(criatura, dano)] que mata mais valor, e o dano que sobrou."""
    left, plan = effect.amount, []
    options = [perm for perm in legal_targets(view, effect.target, view.me)
               if perm.seat != view.me and perm.is_creature and not perm.has('indestructible') and 'toughness' not in perm.unknown]
    for perm in sorted(options, key=lambda item: brain.target_value(view, item) / max(1, needed(item)), reverse=True):
        if 0 < needed(perm) <= left:
            plan.append((perm, needed(perm)))
            left -= needed(perm)
    return plan, left


def needed(perm):
    """Dano que falta para matar."""
    for amount in range(1, 40):
        if perm.dies_to(amount):
            return amount
    return 99


def want_color(view, gp):
    """Cor da mana de "any color": a que mais aparece nas cartas da mao e do comando que ainda nao foram jogadas."""
    text = ''.join((card.info.mana_cost or '') for card in list(view.hand) + list(view.command))
    return max('WUBRG', key=lambda color: (text.count(color), color == 'G')) if text else 'C'


class Deeds(F.Families):
    """Os aplicadores da rodada 6 (mistura de effects.Applier)."""

    def seats_for(self, view, who):
        if who == 'that':                 # "Its controller loses 2 life": de quem era o que o efeito anterior tirou
            return [self.that.seat] if self.that is not None and view.seats[self.that.seat].alive else []
        return players(view, who, self.event)

    def nick(self, view, seat):
        return view.seats[seat].nickname

    # ---- em volta de outros efeitos
    def do_counted(self, effect, spell):
        n = max(0, min(count_value(self.view(), self.seat, effect.count), 9999))
        if not n:
            if spell or len(self.parts) == 0:
                self.parts.append('a contagem deu zero')
            return
        for part in solved(effect, n):
            self.one(part, spell)

    def do_group(self, effect, spell):
        for part in effect.riders:
            self.one(part, spell)

    # ---- jogadores
    def do_hurt(self, effect, spell):
        view = self.view()
        if effect.who == 'target':
            seat = self.brain.player_target(view, effect.amount)
            seats = [seat] if seat is not None else []
        else:
            seats = self.seats_for(view, effect.who)
        for seat in seats:
            self.life(seat, -effect.amount)
        if seats:
            names = ', '.join('ele mesmo' if seat == self.seat else self.nick(view, seat) for seat in seats)
            if seats == [self.seat]:
                self.parts.append('perdeu %d de vida' % effect.amount)
            else:
                self.parts.append(('%s perdeu %d de vida' if len(seats) == 1 else '%s perderam %d de vida') % (names, effect.amount)
                                  if effect.how == 'lose' else 'causou %d de dano a %s' % (effect.amount, names))
        if effect.gain:
            self.life(self.seat, effect.gain)
            self.parts.append('ganhou %d de vida' % effect.gain)

    def do_wheel(self, effect, spell):
        view = self.view()
        from game.models import GameObject
        if effect.amount < 0:              # Windfall: tantas quanto a maior mao descartada (a propria carta nao conta)
            most = max([len([card for card in view.hand if card.id != str(self.self_id)])] + [other.hand_count for other in view.opponents()])
            effect = replace(effect, amount=most)
        for seat in self.seats_for(view, 'each_player'):
            actor = self.actor if seat == self.seat else actor_for_seat(view.game, seat)
            if actor is None:
                continue
            zones = ('hand',) if effect.how == 'discard' else ('hand', 'graveyard')
            for card_id in GameObject.objects.filter(game=view.game, owner=actor.gp, zone__in=zones).values_list('id', flat=True):
                if effect.how == 'discard':
                    actor.ok('move_card', {'object_id': str(card_id), 'zone': 'graveyard'}, inner=self.inner)
                elif str(card_id) != str(self.self_id):
                    actor.ok('move_card', {'object_id': str(card_id), 'zone': 'library'}, inner=self.inner)
            run = actor.inner if self.inner else actor.act
            if effect.how != 'discard':
                run('shuffle_library', {})
            for _ in range(effect.amount):
                if not (run('draw_card', {}) or {}).get('success'):
                    break
        self.parts.append(('cada jogador descartou a mão e comprou %s' if effect.how == 'discard' else
                           'cada jogador embaralhou a mão e o cemitério na biblioteca e comprou %s') % plural(effect.amount, 'carta'))

    def do_gift(self, effect, spell):
        view = self.view()
        if effect.who == 'target':
            seat = min((other.seat for other in view.opponents()), key=lambda item: len(view.creatures(item)), default=None)
            seats = [seat] if seat is not None else []
        else:
            seats = self.seats_for(view, effect.who)
        for seat in seats:
            ids = self.make_tokens(effect.token, for_seat=seat)
            if view.seats[seat].is_bot:
                S.mark_fresh(self.game_id, seat, ids)
        if seats:
            from .effects import token_text
            self.parts.append('%s recebeu %s' % (', '.join(self.nick(view, seat) for seat in seats), token_text(effect.token)))

    def do_pluck(self, effect, spell):
        """"Target opponent reveals their hand. You choose a card": a mao e revelada pela propria carta."""
        from game.models import GameObject
        view = self.view()
        if effect.who == 'event':
            seat = next(iter(self.seats_for(view, 'event')), None)
        else:
            seat = max((other for other in view.opponents() if other.hand_count), key=lambda other: other.hand_count, default=None)
            seat = seat.seat if seat is not None else None
        if seat is None or seat == self.seat:
            if spell:
                self.parts.append('ninguém tinha carta na mão')
            return
        shown = zone_cards(view, list(GameObject.objects.filter(game=view.game, owner=view.seats[seat].gp, zone='hand')), seat)
        options = [card for card in shown if card_matches(effect.target, card.info)]
        self.parts.append('olhou a mão de %s' % self.nick(view, seat))
        if not options:
            self.parts.append('não havia carta para escolher')
            return
        chosen = max(options, key=lambda card: creature_value_of_card(card) if card.info.is_creature else 1.0 + 0.6 * card.info.cmc)
        self.ok('move_card', {'object_id': chosen.id, 'zone': 'exile' if effect.how == 'exile' else 'graveyard'})
        self.show(chosen)
        self.parts.append('%s %s' % ('exilou' if effect.how == 'exile' else 'fez descartar', chosen.name))
        from . import memory
        memory.learn(self.game_id, seat, [card.id for card in shown if card.id != chosen.id], 'hand')

    # ---- criaturas
    def do_sweep(self, effect, spell):
        from .effects import remove_perm, pump_many, some_names
        view = self.view()
        dead = sweep_dead(view, effect)
        weak = [perm for perm in view.field if perm.is_creature and filter_match(effect.target, perm, view.me)
                and not any(perm is other for other in dead)] if effect.how == 'shrink' else []
        for perm in dead:
            remove_perm(self.actor, perm, 'damage', self.inner)
            self.show(perm)
        if weak:
            pump_many(self.game_id, [perm.id for perm in weak], view.turn, -effect.amount, -effect.amount)
        text = 'deu -%d/-%d' % (effect.amount, effect.amount) if effect.how == 'shrink' else 'causou %d de dano' % effect.amount
        self.parts.append('%s às criaturas do grupo%s' % (text, ': morreram %s' % some_names(dead, 8) if dead else ': nenhuma morreu'))
        if effect.who:
            self.do_hurt(replace(effect, kind='hurt', target=None, how='damage'), spell)

    def do_divide(self, effect, spell):
        from .effects import remove_perm
        view = self.view()
        plan, left = divided(self.brain, view, effect)
        for perm, amount in plan:
            remove_perm(self.actor, perm, 'damage', self.inner)
            self.show(perm)
        if plan:
            self.parts.append('dividiu o dano: morreu %s' % ', '.join('%s (%d)' % (perm.name, amount) for perm, amount in plan))
        if left and effect.to == 'any':
            self.do_damage(replace(effect, kind='damage', amount=left, to='player', target=None, how=''), spell)
        elif not plan:
            self.parts.append('o dano não matou nenhuma criatura')

    def do_mark(self, effect, spell):
        from .effects import remove_perm, some_names
        view = self.view()
        targets = reached(self.brain, view, effect, self.self_id)
        if not targets:
            if spell:
                self.parts.append('não havia quem receber o marcador')
            return
        if effect.amount == X_MARK:
            return                        # "enters with X counters" sem ter sido conjurada: X e 0
        kind, amount = effect.how, min(abs(effect.amount), MOST)
        if effect.amount < 0:
            perm = targets[0]
            have = _whole(perm.counters.get(kind))
            if have <= 0:
                return
            for _ in range(min(amount, have)):
                self.ok('remove_counter', {'object_id': perm.id, 'counter_type': kind})
            self.parts.append('tirou %s de %s' % (_counters(min(amount, have), kind), perm.name))
            return
        for perm in targets:
            self.stack(perm, kind, amount)
            if effect.on == 'target':
                self.show(perm)
        self.last = [perm.id for perm in targets]
        self.parts.append('pôs %s em %s' % (_counters(amount, kind), some_names(targets)))
        if kind == '-1/-1':
            for perm in targets:
                if perm.is_creature and perm.dies_to(amount) and 'toughness' not in perm.unknown:
                    remove_perm(self.actor, perm, 'damage', self.inner)
                    self.parts.append('%s morreu' % perm.name)

    def stack(self, perm, kind, amount):
        """N marcadores de uma vez: um toque por marcador ate 3, dai para cima grava o total."""
        amount = self.grown(perm, kind, amount)
        if amount <= 3:
            self.add_counters(perm, kind, amount, grown=True)
        else:
            self.ok('bot_tap', {'object_ids': [], 'counter': {'object_id': perm.id, 'type': kind,
                                                              'value': _whole(perm.counters.get(kind)) + amount}})

    def do_double(self, effect, spell):
        from .effects import some_names
        view = self.view()
        targets = [perm for perm in reached(self.brain, view, replace(effect, take=99), self.self_id) if _whole(perm.counters.get('+1/+1')) > 0]
        if effect.on == 'target':
            targets = sorted(targets, key=lambda perm: _whole(perm.counters.get('+1/+1')), reverse=True)[:max(1, effect.take)]
        for perm in targets:
            self.stack(perm, '+1/+1', min(_whole(perm.counters.get('+1/+1')), MOST))
        if targets:
            self.parts.append('dobrou os marcadores +1/+1 de %s' % some_names(targets))
        elif spell:
            self.parts.append('não havia marcador para dobrar')

    def do_bolster(self, effect, spell):
        view = self.view()
        mine = view.creatures(self.seat)
        if mine:
            perm = min(mine, key=lambda item: (item.toughness, -creature_value(item)))
            self.stack(perm, '+1/+1', effect.amount)
            self.parts.append('pôs %s em %s' % (_counters(effect.amount, '+1/+1'), perm.name))

    def do_nofight(self, effect, spell):
        from .effects import pump_many, some_names
        view = self.view()
        targets = [perm for perm in reached(self.brain, view, effect, self.self_id) if perm.is_creature]
        if not targets:
            if spell:
                self.parts.append('não havia alvo')
            return
        pump_many(self.game_id, [perm.id for perm in targets], view.turn, 0, 0, ('cant_block',))
        self.parts.append('%s não %s neste turno' % (some_names(targets), 'pode bloquear' if len(targets) == 1 else 'podem bloquear'))

    def do_explore(self, effect, spell):
        from .effects import card_wish
        view = self.view()
        for perm in reached(self.brain, view, effect, self.self_id)[:1]:
            top = library_cards(view)[:1]
            if not top:
                return
            card = top[0]
            self.show(card)
            if card.info.is_land:
                self.ok('move_card', {'object_id': card.id, 'zone': 'hand'})
                self.parts.append('%s explorou: %s para a mão' % (perm.name, card.name))
                return
            self.stack(perm, '+1/+1', 1)
            away = card_wish(view, card) < 1.0
            if away:
                self.ok('move_card', {'object_id': card.id, 'zone': 'graveyard'})
            self.parts.append('%s explorou: revelou %s (%s) e ganhou um marcador +1/+1' % (
                perm.name, card.name, 'foi para o cemitério' if away else 'ficou no topo'))

    def do_connive(self, effect, spell):
        view = self.view()
        targets = reached(self.brain, view, effect, self.self_id)[:1]
        (self.actor.inner if self.inner else self.actor.act)('draw_card', {})
        gone = self.brain.discards(self.view(), 1)
        self.drop(gone)
        if targets and gone and not gone[0].info.is_land:
            self.stack(targets[0], '+1/+1', 1)
            self.parts.append('%s ganhou um marcador +1/+1' % targets[0].name)

    def do_steal(self, effect, spell):
        view = self.view()
        target = steal_choice(self.brain, view, effect)
        if target is None:
            if spell:
                self.parts.append('não havia alvo')
            return
        self.ok('move_card', {'object_id': target.id, 'zone': 'battlefield', 'target_seat': self.seat})
        S.mark_fresh(self.game_id, self.seat, [target.id])
        self.show(target)
        self.last = [target.id]
        self.parts.append('tomou o controle de %s (de %s)%s' % (target.name, self.nick(view, target.seat),
                                                               ' até o fim do turno' if effect.until else ''))
        if effect.until:
            self.schedule({'when': 'end', 'what': 'give_back', 'ids': [target.id], 'seat': target.seat})

    def do_animate(self, effect, spell):
        """Terreno, artefato ou veiculo que vira criatura ate o fim do turno (a mesa ja sabe mostrar: assist_eot)."""
        from engine.assist.board import add_end_of_turn
        from realtime.consumers import update_table
        view = self.view()
        perm = view.perm(self.self_id) if self.self_id else None
        if perm is None or perm.is_creature:
            return
        update_table(self.game_id, lambda table: add_end_of_turn(
            table, view.turn, perm.id, power=effect.power, toughness=effect.toughness, keywords=('creature',) + tuple(effect.keywords)) and None)
        self.last = [perm.id]
        size = '%d/%d' % (effect.power, effect.toughness) if effect.power or effect.toughness else '%d/%d' % (perm.info.power or 0, perm.info.toughness or 0)
        self.parts.append('%s virou criatura %s até o fim do turno' % (perm.name, size))

    def do_attach(self, effect, spell):
        view = self.view()
        gear = view.perm(self.self_id) if self.self_id else None
        if gear is None:
            return
        if effect.about == 'last':
            who = self.last[0] if self.last else (self.event or {}).get('subject')      # "attach ~ to it": a ficha, ou a carta do gatilho
            target = view.perm(who) if who else None
        else:
            options = [perm for perm in view.creatures(view.me) if filter_match(effect.target, perm, view.me)]
            target = max(options, key=perm_value) if options else None
        if target is None or target.id == gear.id:
            return
        self.ok('attach', {'object_id': gear.id, 'target_id': target.id})
        self.show(target)
        self.last = [target.id]
        self.parts.append('prendeu %s em %s' % (gear.name, target.name))

    # ---- fichas
    def do_amass(self, effect, spell):
        view = self.view()
        army = next((perm for perm in view.creatures(self.seat) if 'Army' in perm.info.subtypes), None)
        if army is None:
            ids = self.make_tokens(effect.token)
            S.mark_fresh(self.game_id, self.seat, ids)
            army = self.view().perm(ids[0]) if ids else None
        if army is None:
            return
        self.stack(army, '+1/+1', min(effect.amount, MOST))
        self.last = [army.id]
        self.parts.append('juntou o exército: %s em %s' % (_counters(effect.amount, '+1/+1'), army.name))

    def do_clone(self, effect, spell):
        view = self.view()
        options = clone_options(view, effect, self.self_id)
        if not options:
            if spell:
                self.parts.append('não havia o que copiar')
            return
        source = options[0]
        again = self.token_times({'name': source.name, 'type': source.info.type_line}, self.seat)
        result = self.ok('copy_object', {'object_id': source.id, 'count': min(50, effect.amount * again)})
        ids = [str(item) for item in result.get('token_ids') or result.get('created') or ()]
        if ids:
            S.mark_fresh(self.game_id, self.seat, ids)
            if effect.tapped:
                self.ok('bot_tap', {'object_ids': ids, 'tapped': True})
        for source in options[1:max(1, effect.take)]:             # "up to two target creatures": copia as outras tambem
            result = self.ok('copy_object', {'object_id': source.id, 'count': effect.amount})
            more = [str(item) for item in result.get('token_ids') or result.get('created') or ()]
            S.mark_fresh(self.game_id, self.seat, more)
            ids = ids + more
            self.show(source)
            self.parts.append('criou uma ficha cópia de %s' % source.name)
        source = options[0]
        self.last = ids
        self.show(source)
        made = max(1, len(ids)) if again > 1 else effect.amount
        self.parts.append('criou %s de %s' % ('uma ficha cópia' if made == 1 else '%d fichas cópia' % made, source.name))

    # ---- mudar de zona
    def do_leave_self(self, effect, spell):
        if self.own_card(('battlefield', 'graveyard')) is not None:
            self.ok('move_card', {'object_id': self.self_id, 'zone': 'hand'})
            self.parts.append('%s voltou para a mão' % self.source)

    def own_card(self, zones):
        """A propria carta, se ainda esta numa destas zonas (comandante que voltou para o comando nao volta para o campo)."""
        from game.models import GameObject
        obj = GameObject.objects.filter(id=self.self_id, is_token=False).select_related('card').first() if self.self_id else None
        return obj if obj is not None and obj.zone in zones else None

    def do_return_self(self, effect, spell):
        obj = self.own_card(('graveyard',))
        view = self.view()
        cards = zone_cards(view, [obj], view.seat_of.get(obj.owner_id)) if obj is not None else []
        if not cards:
            return
        card = cards[0]
        if card.seat != self.seat:
            self.ok('move_card', {'object_id': card.id, 'zone': 'battlefield'})
        else:
            self.arrive(card, tapped=effect.tapped)
        if effect.how:
            for _ in range(effect.amount):
                self.ok('add_counter', {'object_id': card.id, 'counter_type': effect.how})
        self.last = [card.id]
        self.parts.append('%s voltou do cemitério para o campo' % card.name)

    def do_pick_up(self, effect, spell):
        from .effects import own_matching
        view = self.view()
        options = own_matching(view, effect.target)
        if not options:
            return
        chosen = max(options, key=lambda perm: etb_worth(self.brain, view, perm) * 1.5 - perm_value(perm))
        self.ok('move_card', {'object_id': chosen.id, 'zone': 'hand'})
        self.show(chosen)
        self.parts.append('devolveu %s para a mão' % chosen.name)

    def do_blink(self, effect, spell):
        view = self.view()
        _, target = blink_choice(self.brain, view, effect)
        if target is None:
            if spell:
                self.parts.append('não havia permanente que valesse a pena piscar')
            return
        self.ok('move_card', {'object_id': target.id, 'zone': 'exile'})
        self.parts.append('exilou e devolveu %s ao campo' % target.name)
        self.show(target)
        self.arrive(target)
        self.last = [target.id]

    def do_raise(self, effect, spell):
        view = self.view()
        _, card = raise_choice(view, effect)
        if card is None:
            if spell:
                self.parts.append('não havia carta nos cemitérios para pôr em campo')
            return
        self.show(card)
        if card.seat == self.seat:
            self.arrive(card, tapped=effect.tapped)
        else:
            self.ok('move_card', {'object_id': card.id, 'zone': 'battlefield', 'target_seat': self.seat})
            S.mark_fresh(self.game_id, self.seat, [card.id])
            if effect.tapped or card.info.enters_tapped:
                self.ok('bot_tap', {'object_ids': [card.id], 'tapped': True})
        self.last = [card.id]
        self.parts.append('pôs em campo %s do cemitério de %s' % (card.name, self.nick(view, card.seat)))

    def do_seek(self, effect, spell):
        view = self.view()
        away, found = [], None
        for card in library_cards(view):
            if card_matches(effect.target, card.info):
                found = card
                break
            away.append(card)
        if found is not None:
            self.show(found)
            if effect.to == 'battlefield':
                self.arrive(found)
            else:
                self.ok('move_card', {'object_id': found.id, 'zone': 'hand'})
        for card in away:
            self.ok('put_bottom', {'object_id': card.id})
        self.parts.append('revelou %s do topo e %s' % (plural(len(away) + (found is not None), 'carta'), 'pôs %s %s' % (
            found.name, 'em campo' if effect.to == 'battlefield' else 'na mão') if found is not None else 'não achou'))

    # ---- mesa
    def do_monarch(self, effect, spell):
        self.ok('set_title', {'title': 'monarch', 'seat': self.seat})
        self.parts.append('virou o monarca')

    def do_named(self, effect, spell):
        self.ok('named_counter', {'kind': effect.how, 'delta': min(effect.amount, MOST)})
        self.parts.append('ganhou %s' % (plural(effect.amount, 'energia') if effect.how == 'energy' else plural(effect.amount, 'marcador de experiência', 'marcadores de experiência')))

    def do_transform(self, effect, spell):
        if not self.self_id:
            return
        try:
            self.ok('flip_card', {'object_id': self.self_id})
            self.parts.append('transformou %s' % self.source)
        except BotActionFailed:
            pass

    def do_mana(self, effect, spell):
        from .mana import add_to_pool
        view = self.view()
        if self.event and (view.active_seat != self.seat or view.phase not in ('main1', 'main2')):
            return                # a etapa acaba e a mana se perde (Crime Novelist fora da fase principal)
        if effect.how == 'any':
            symbols = [want_color(self.view(), self.actor.gp)] * min(effect.amount, MOST)
        else:
            symbols = list(effect.keywords) * min(effect.amount, MOST)
        add_to_pool(self.game_id, self.seat, symbols)
        self.parts.append('gerou %s de mana' % ''.join('{%s}' % symbol for symbol in symbols[:10]) + ('...' if len(symbols) > 10 else ''))

    # ---- para depois
    def schedule(self, entry):
        turn = self.view().turn
        entry = {'turn': turn, 'name': self.source, **entry}

        def apply(mine):
            mine['later'] = (list(mine.get('later') or []) + [entry])[-40:]
        S.change_seat(self.game_id, self.seat, apply)

    def do_later(self, effect, spell):
        what = effect.riders[0]
        ids = list(self.last) if effect.about == 'last' else [str(self.self_id)]
        if what.kind == 'come_back':
            ids = list(self.sent)
        if not ids and what.kind not in ('draw', 'gain'):
            return
        self.schedule({'when': effect.to, 'what': what.kind, 'ids': ids, 'amount': what.amount,
                       **({'strict': True} if what.how == 'strict' else {})})


def _whole(value):
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _counters(amount, kind):
    name = COUNTER_NAMES.get(kind) or (kind if kind[:1] in '+-' else 'de %s' % kind)
    return '%d marcador%s %s' % (amount, '' if amount == 1 else 'es', name)


def land_to_enchant(view, info):
    """Em que terreno meu vai a aura de mana: basico sem aura, desvirado primeiro; ou None."""
    options = [perm for perm in view.lands(view.me) if info.enchants == 'land' or info.enchants in perm.info.subtypes]
    return min(options, key=lambda perm: (bool(perm.attachments), 'basic' not in perm.types, perm.tapped), default=None)


def clone_options(view, effect, self_id=''):
    if effect.on == 'self':
        perm = view.perm(self_id) if self_id else None
        return [perm] if perm is not None else []
    if effect.on == 'host':
        perm = host_of(view, self_id)
        return [perm] if perm is not None else []
    options = [perm for perm in legal_targets(view, effect.target, view.me) if not perm.face_down]
    # A copia de uma lendaria minha morre pela regra das lendarias; e a ficha nao pode ser aura sem ter onde encantar
    options = [perm for perm in options if not perm.info.aura and not ('legendary' in perm.types and perm.seat == view.me)]
    return sorted(options, key=perm_value, reverse=True)


def run_later(game_id, phase_name, inner=False, rng=None):
    """O que os bots guardaram para "the next end step" / "the next turn's upkeep". Devolve quantas coisas fez."""
    from game.models import Game, GameObject
    from .effects import Applier, remove_perm
    from .brains import brain_for
    from .view import bot_state
    game = Game.objects.filter(id=game_id).first()
    if game is None or game.status == 'finished':
        return 0
    done = 0
    for seat, saved in list((bot_state(game.table_state).get('seats') or {}).items()):
        entries = saved.get('later') if isinstance(saved, dict) else None
        if not entries:
            continue
        due = [entry for entry in entries if entry.get('when') == phase_name
               and (phase_name != 'upkeep' or int(entry.get('turn') or 0) < game.turn_number)]
        if not due:
            continue

        def apply(mine):
            mine['later'] = [entry for entry in (mine.get('later') or []) if entry not in due]
        S.change_seat(game_id, int(seat), apply)
        actor = actor_for_seat(game, int(seat))
        if actor is None or not actor.gp.is_alive:
            continue
        applier = Applier(game_id, actor, brain_for(saved.get('level') or 'medio', rng), due[0].get('name') or '', inner=inner)
        for entry in due:
            try:
                _do_later(applier, entry, game, GameObject, remove_perm)
            except BotActionFailed:
                continue
            done += 1
        if applier.parts:
            names = ', '.join(dict.fromkeys(entry.get('name') or '' for entry in due))
            actor.say('%s: %s (%s): %s' % (actor.nick, 'etapa final' if phase_name == 'end' else 'manutenção', names, '; '.join(applier.parts)),
                      'manual', {'bot': True, 'seat': int(seat), 'marks': applier.marks, 'todo': applier.todo}, inner=inner)
    return done


def _do_later(applier, entry, game, GameObject, remove_perm):
    from .cards import Effect
    what, view = entry.get('what'), applier.view()
    if what in ('draw', 'gain'):
        applier.one(Effect(what, amount=int(entry.get('amount') or 1)), False)
        return
    if what == 'come_back':
        for obj in GameObject.objects.filter(game=game, id__in=entry['ids'], zone='exile'):
            seat = view.seat_of.get(obj.owner_id)
            cards = zone_cards(view, [obj], seat)
            if seat == applier.seat and cards:
                applier.arrive(cards[0])
            else:
                applier.ok('move_card', {'object_id': str(obj.id), 'zone': 'battlefield'})
                if view.seats[seat].is_bot:
                    S.mark_fresh(applier.game_id, seat, [str(obj.id)])
            applier.parts.append('%s voltou ao campo' % (cards[0].name if cards else 'a carta exilada'))
        return
    if entry.get('strict'):          # "se fosse sair do campo, exile em vez disso": a que morreu antes nao fica no cemiterio
        for obj in GameObject.objects.filter(game=game, id__in=entry['ids'], zone='graveyard').select_related('card'):
            applier.ok('move_card', {'object_id': str(obj.id), 'zone': 'exile'})
            applier.parts.append('exilou %s do cemitério' % obj.card.name)
    for perm in [view.perm(item) for item in entry.get('ids') or ()]:
        if perm is None:
            continue
        if what == 'give_back':
            if perm.seat != applier.seat:
                continue
            applier.ok('move_card', {'object_id': perm.id, 'zone': 'battlefield', 'target_seat': int(entry['seat'])})
            applier.parts.append('%s voltou para %s' % (perm.name, view.seats[int(entry['seat'])].nickname))
        elif what == 'sac_self':
            if perm.seat == applier.seat:
                applier.bury(perm)
                applier.parts.append('sacrificou %s' % perm.name)
        elif what == 'exile_self':
            remove_perm(applier.actor, perm, 'exile', applier.inner)
            applier.parts.append('exilou %s' % perm.name)
        elif what == 'leave_self':
            applier.ok('move_card', {'object_id': perm.id, 'zone': 'hand'})
            applier.parts.append('%s voltou para a mão do dono' % perm.name)


# ==================================================================== quanto vale
def value(brain, view, effect, spell=True):
    """Valor de um efeito da rodada 6 na escala de Brain.effect_value, ou None se o efeito nao e daqui."""
    from .effects import card_wish, regrow_options, value_of
    found = F.value(brain, view, effect, spell)
    if found is not None:
        return found
    kind, me = effect.kind, view.me
    nothing = NEG if spell and not effect.optional else 0.0
    mine_turn = view.active_seat == me and view.phase == 'main1'
    own = view.source_id or view.own_id
    if kind == 'counted':
        n = max(0, count_value(view, me, effect.count))
        if not n:
            return nothing
        return _sum(value_of(brain, view, part, spell) for part in solved(effect, n))
    if kind == 'group':
        return _sum(value_of(brain, view, part, spell) for part in effect.riders)
    if kind == 'hurt':
        if effect.who == 'target':
            seat = brain.player_target(view, effect.amount)
            seats = [seat] if seat is not None else []
        else:
            seats = players(view, effect.who, view.event)
            if effect.who == 'event' and not seats:
                return 0.2 * effect.amount
        total = 0.12 * effect.gain
        for seat in seats:
            if seat == me:
                if effect.amount >= view.my.life:
                    return NEG
                total -= effect.amount * life_weight(view.my.life) * 0.5
            else:
                total += brain.face_value(view, effect.amount, seat)
        return total if seats else nothing
    if kind == 'animate':
        perm = view.perm(own) if own else None
        if perm is None or perm.is_creature or perm.tapped or perm.sick or not mine_turn:
            return NEG
        power = effect.power or _whole(perm.info.power)
        tough = effect.toughness or _whole(perm.info.toughness)
        # So vale se houver um oponente que nao tenha quem bloqueie bem: virar criatura e nao atacar e mana jogada fora
        for seat in view.seats.values():
            if not seat.alive or seat.seat == view.me:
                continue
            guards = [other for other in view.creatures(seat.seat) if other.can_block and (
                'flying' not in effect.keywords and not perm.has('flying') or other.has('flying') or other.has('reach'))]
            if not any(guard.power >= tough or guard.toughness >= power for guard in guards):
                return 0.45 * power
        return NEG
    if kind == 'attach':
        return 1.0 if effect.about == 'last' or view.creatures(view.me) else 0.0
    if kind == 'sweep':
        dead = sweep_dead(view, effect)
        total = sum(perm_value(perm) if perm.seat != me else -1.2 * perm_value(perm) for perm in dead)
        if not dead:
            return HOLD if spell else 0.0
        return total if total > 0 or not spell else HOLD
    if kind == 'divide':
        plan, left = divided(brain, view, effect)
        total = sum(brain.target_value(view, perm) for perm, _ in plan)
        if effect.to == 'any' and left:
            seat = brain.player_target(view, left)
            total += brain.face_value(view, left, seat) if seat is not None else 0.0
        return total + 0.3 if total > 0 else (HOLD if spell else 0.0)
    if kind == 'mark':
        if effect.amount < 0:
            return 0.0
        targets = reached(brain, view, effect, own)
        if effect.on == 'self' and not targets:
            return 1.2 * effect.amount if effect.how == '+1/+1' else 0.3
        if not targets:
            return nothing
        if effect.how == '-1/-1':
            total = 0.0
            for perm in targets:
                if not perm.is_creature:
                    continue
                worth = perm_value(perm) if perm.dies_to(effect.amount) else 0.8 * effect.amount
                total += worth if perm.seat != me else -worth
            return total
        each = 1.2 * effect.amount if effect.how == '+1/+1' else 0.6 if effect.on == 'self' else 0.9
        return each * sum(1 for perm in targets if perm.is_creature or effect.how != '+1/+1')
    if kind == 'double':
        targets = reached(brain, view, effect, own)
        total = sum(_whole(perm.counters.get('+1/+1')) for perm in targets)
        return 1.2 * total if total else nothing
    if kind == 'bolster':
        return 1.2 * effect.amount if view.creatures(me) else 0.0
    if kind == 'nofight':
        ready = [perm for perm in view.creatures(me) if perm.can_attack]
        walls = [perm for perm in reached(brain, view, effect, own) if perm.can_block]
        return 0.3 * len(ready) * min(2, len(walls)) if mine_turn and ready and walls else (HOLD if spell else 0.0)
    if kind == 'gift':
        token = effect.token
        each = 0.6 if token.get('power') in ('', None) else stats_value(int(token['power']), int(token['toughness']), token.get('keywords') or (), token=True)
        return -0.5 * each * token['count']
    if kind == 'pluck':
        return 1.6 if any(other.hand_count for other in view.opponents()) else nothing
    if kind == 'wheel' and effect.amount < 0:            # Windfall: todos compram o tanto de quem descartou mais
        effect = replace(effect, amount=max([len(view.hand) - (1 if spell else 0)] + [other.hand_count for other in view.opponents()]))
    if kind == 'wheel':
        gain = effect.amount - len(view.hand) + (1 if spell else 0)
        if view.my.library_count <= effect.amount + 2:
            return NEG
        others = [effect.amount - other.hand_count for other in view.opponents()]
        total = 1.4 * gain - 0.5 * sum(others) / max(1, len(others))
        return total if total > 0 else (HOLD if spell else total)
    if kind in ('explore', 'connive'):
        return 1.4 if view.my.library_count > 2 else 0.0
    if kind == 'steal':
        target = steal_choice(brain, view, effect)
        if target is None:
            return nothing
        if not effect.until:
            return 1.6 * brain.target_value(view, target)
        if not mine_turn or not target.is_creature:
            return HOLD if spell else 0.0
        return 0.5 * max(0, target.power) + 0.4 * brain.target_value(view, target)
    if kind == 'amass':
        return 1.2 * effect.amount
    if kind == 'clone':
        options = clone_options(view, effect, own)
        if not options:
            return 1.0 if effect.on == 'self' and not own else nothing
        return effect.amount * 0.9 * perm_value(options[0])
    if kind == 'leave_self':
        perm = view.perm(own) if own else None
        return -0.6 * perm_value(perm) if perm is not None else 0.0
    if kind == 'pick_up':
        from .effects import own_matching
        options = own_matching(view, effect.target)
        return -min((0.5 * perm_value(perm) for perm in options), default=0.0)
    if kind == 'blink':
        worth, target = blink_choice(brain, view, effect)
        return worth if target is not None else (HOLD if spell else 0.0)
    if kind == 'raise':
        worth, card = raise_choice(view, effect)
        return worth if card is not None and worth > 0 else nothing
    if kind == 'seek':
        return 1.8 if effect.to == 'hand' else 3.0
    if kind == 'monarch':
        titles = (view.game.table_state or {}).get('titles') or {}
        return 0.0 if titles.get('monarch') == me else 2.2
    if kind == 'named':
        return 0.4 * effect.amount
    if kind == 'return_self':
        return 2.0
    if kind == 'transform':
        return 1.0
    if kind == 'mana':
        return mana_worth(view, effect, spell)
    if kind == 'later':
        inner = effect.riders[0]
        if inner.kind == 'come_back':
            return 0.0
        if effect.about == 'last':
            return -0.3
        return 0.7 * value_of(brain, view, inner, False) if inner.kind in ('draw', 'gain') else 0.0
    if kind == 'pay':
        return -0.35 * sum(int(part) if part.isdigit() else 1 for part in effect.how.strip('{}').split('}{'))
    return None


def _sum(values):
    """Efeitos juntos: um impossivel estraga todos; "guardar" vale so se nenhum outro valer."""
    values = list(values)
    if any(item <= NEG / 2 for item in values):
        return NEG
    if values and all(item == HOLD for item in values):
        return HOLD
    return sum(0.0 if item == HOLD else item for item in values)


def mana_worth(view, effect, spell):
    """Mana solta so vale se paga alguma coisa a mais agora: uma carta da mao (ou o comandante) que os terrenos nao pagam."""
    made = effect.amount * (1 if effect.how == 'any' else len(effect.keywords))
    if view.active_seat != view.me or view.phase not in ('main1', 'main2'):
        return HOLD if spell else 0.0
    have = sum(max(1, perm.info.mana_amount) for perm in view.of(view.me)
               if perm.info.is_mana_source and not perm.tapped and not (perm.is_creature and perm.fresh and not perm.has('haste')))
    spent = view.source_cost
    symbols = set('WUBRG') if effect.how == 'any' else set(effect.keywords)
    best = 0.0
    for card in list(view.hand) + list(view.command):
        info = card.info
        if info.is_land or not info.playable or info.effects and any(part.kind == 'mana' for part in info.effects):
            continue
        cost = info.cmc
        if have - spent < cost <= have - spent + made and symbols & (set(info.mana_cost or '') | {'C'} if any(ch.isdigit() for ch in info.mana_cost or '') else set(info.mana_cost or '')):
            best = max(best, 0.5 * cost)
    return best if best else (HOLD if spell else 0.0)
