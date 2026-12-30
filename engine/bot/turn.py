"""BOT: o turno do bot, um passo por vez.

`step(game_id)` faz UMA coisa visivel pelo bot que esta na vez e devolve:
    'acted'  fez algo; chame de novo (ao vivo, depois de uma pausa de ritmo de gente)
    'wait'   fez algo e agora espera o humano (bloqueios)
    'asking' a pergunta "resolve?" ainda espera alguem (windows.py)
    'idle'   nada a fazer agora (vez de humano, bots pausados, partida sem bot, espera em curso)
    'over'   a partida acabou

Em que ponto do turno o bot esta fica gravado na partida (table_state['bot']['seats']), por
isso um reinicio do servico no meio do turno retoma de onde parou. Qualquer erro numa decisao
vira "passou o turno", com registro: o bot nunca trava a mesa.

Ordem do turno: comprar -> fase principal (terreno, jogadas) -> combate -> segunda fase
principal -> descartar ate 7 -> passar.
"""
import logging
import random
import re
from dataclasses import replace

from . import seats as S
from . import fight
from . import extras        # habilidades repetidas, emprestadas e sagas
from . import common        # custos a mais, manutencao, turno extra, historico do turno
from . import offhand       # reciclar e habilidades do cemiterio
from . import gadgets       # Rings of Brighthearth, Converge
from . import motors        # ninjutsu e outros motores de comandante
from . import loops         # combos conhecidos
from . import limits        # quem pode, quem tem de atacar e quanto custa
from . import repeats       # o que vale mais de uma vez, e jogar do cemiterio ou do topo
from . import memory        # CEREBRO: o que e publico sobre os outros
from . import instant       # CEREBRO: anulacao (reserve_counter, respond_to_cast)
from . import triggers      # CEREBRO: gatilhos das permanentes dos bots
from . import windows       # a pergunta "resolve?" antes de a jogada do bot valer
from .actor import Actor, BotActionFailed
from .brains import Context, Play, brain_for, creature_value
from .effects import Applier, fresh
from .deeds import land_to_enchant
from .effects import place_curse
from .effects import (ability_cost_value, ability_kills_itself, cost_objects, creature_type_choice, land_color, need_met, no_hand_limit,
                      open_jails, playable_lands, static_land_drops)      # bot-cartas
from .cards import COLOR_NAMES, X_MARK, Effect, with_x
from .mana import CHEAPER, Wallet, cast, empty_pool, pay_cost, plan_taps
from .view import bot_state, zone_cards

log = logging.getLogger('engine.bot')

MAX_ACTS = 70          # passos por turno; passou disso o bot passa a vez (trava de seguranca)
HAND_LIMIT = 7
COMMANDER_LETHAL = 21
POISON_LETHAL = 10


def x_text(x):
    return ' com X = %d' % x if x else ''


def paid_text(paid):
    """' por {2}{W}' depois de "conjurou X": o custo que o Auto-Pay cobrou (nada se foi zero)."""
    cost = str((paid or {}).get('cost') or '').strip()
    return ' por %s' % cost if cost and cost != '{0}' else ''


def humans_alive(game, seat_states):
    """(ha humano sentado, algum humano vivo)"""
    seated = alive = False
    for gp in game.players.all():
        if str(gp.seat_position) in seat_states:
            continue
        seated = True
        alive = alive or gp.is_alive
    return seated, alive


def step(game_id, rng=None):
    from game.models import Game
    game = Game.objects.filter(id=game_id).first()
    if game is None or game.status == 'finished':
        return 'over'
    state = bot_state(game.table_state)
    seat_states = state.get('seats') or {}
    if not seat_states:
        return 'idle'
    ask = windows.current(state)
    if ask is not None:
        answer = windows.verdict(game, state, ask)
        if answer == 'wait':
            return 'asking'
        if answer == 'stale':
            windows.drop(game_id)
            return 'acted'
    elif state.get('paused'):
        return 'idle'
    if (state.get('skip') or {}).get(str(game.active_player_seat)):      # chegou a vez de quem deixou passar ate aqui
        S.change(game_id, lambda saved: saved.update(skip={key: on for key, on in saved['skip'].items() if key != str(game.active_player_seat)}))
    seated, alive = humans_alive(game, seat_states)
    if seated and not alive:
        return 'idle'            # o humano saiu da partida: os bots param
    try:
        if settle_losses(game, seat_states):
            return 'acted'
    except Exception:
        log.exception('falha ao conferir derrotas na partida %s', game_id)
    seat = game.active_player_seat
    if str(seat) not in seat_states:
        return 'idle'
    if seated and not state.get('started') and game.turn_number <= 1:
        return 'idle'            # espera o humano terminar o mulligan e mandar comecar
    pending = state.get('combat')
    if pending and pending.get('turn') == game.turn_number and not any(
            gp.seat_position == pending.get('defender_seat') and gp.is_alive for gp in game.players.all()):
        S.change(game_id, lambda saved: saved.pop('combat', None))        # SALA: o atacado saiu da partida antes de bloquear
        S.change_seat(game_id, seat, lambda mine: mine.update(stage='main2'))
        return 'acted'
    if pending and pending.get('turn') == game.turn_number:
        return 'idle'            # ataque esperando os bloqueios do humano
    gp = game.players.select_related('player', 'deck__commander', 'deck__partner_commander').filter(
        seat_position=seat).first()
    if gp is None:
        return 'idle'
    actor = Actor(game.id, gp)
    if not gp.is_alive:
        # Saiu da partida na propria vez: a vez segue para o proximo
        result = actor.act('next_turn', {})
        return 'acted' if isinstance(result, dict) and result.get('success') else 'idle'
    if seat_states[str(seat)].get('dummy'):      # TREINO: o boneco so passa a vez
        result = actor.act('next_turn', {})
        return 'acted' if isinstance(result, dict) and result.get('success') else 'idle'
    try:
        return Turn(game, gp, actor, state, rng).step(ask)
    except Exception as error:
        log.exception('bot da partida %s, assento %s: erro numa decisao', game_id, seat)
        return safe_pass(game_id, actor, 'teve um problema numa jogada (%s)' % type(error).__name__)


def safe_pass(game_id, actor, reason):
    """O bot desiste do que estava fazendo e passa o turno. Nunca levanta erro."""
    try:
        S.change(game_id, lambda state: state.pop('combat', None))
        windows.drop(game_id)
        actor.say('%s %s e passou o turno' % (actor.nick, reason), data={'bot': True, 'seat': actor.seat, 'problem': True})
    except Exception:
        log.exception('bot da partida %s: nem o aviso de problema saiu', game_id)
    try:
        result = actor.act('next_turn', {})
        if isinstance(result, dict) and result.get('success'):
            return 'acted'
    except Exception:
        log.exception('bot da partida %s: falhou ao passar o turno', game_id)
    return 'idle'


def settle_losses(game, seat_states):
    """Quem ja perdeu pela regra (21 de dano de um mesmo comandante, 10 de veneno) sai da partida.

    Vale igual para bot e para humano, pelo mesmo caminho (fight.rule_out): a mesma linha no registro e a
    saida como eliminado, nunca como quem concedeu. Isso e feito sem entrada propria no desfazer e sem
    limpar a pilha, para o "desfazer" do humano voltar a jogada que levou ali (e nao so a derrota).
    """
    damage = (game.table_state or {}).get('cmd_damage') or {}
    players = list(game.players.select_related('player').all())
    for gp in players:
        if not gp.is_alive:
            continue
        taken = damage.get(str(gp.seat_position)) or {}
        kind = commander = ''
        if any(int(value or 0) >= COMMANDER_LETHAL for value in taken.values()):
            kind = 'commander'
            commander = (fight.commander_loss(game.id, gp.seat_position) or ('',))[0]
        elif gp.poison_counters >= POISON_LETHAL:
            kind = 'poison'
        if not kind:
            continue
        # Quem escreve a linha: o proprio bot que perdeu; para o humano, um dos bots da mesa
        judge = gp if str(gp.seat_position) in seat_states else next(
            (other for other in players if str(other.seat_position) in seat_states), None)
        if judge is None:
            continue
        if fight.rule_out(Actor(game.id, judge), game.id, gp.seat_position, gp.player.nickname, kind, inner=True,
                          commander=commander):
            return True
    return False


_RAIN = 'that mana from a Treasure was spent to cast has cascade'
class Turn:
    away = False      # jogando na vez de outro (instant.off_turn): nada de perguntar a mesa no meio da jogada alheia
    lead = ''         # 'No fim do turno de Ana, ': vai na frente da linha do registro
    def __init__(self, game, gp, actor, state, rng=None):
        self.game = game
        self.gp = gp
        self.actor = actor
        self.seat = gp.seat_position
        self.state = state
        self.me = dict((state.get('seats') or {}).get(str(self.seat)) or {})
        self.level = self.me.get('level') or gp.player.bot_level or 'medio'
        self.rng = rng or random.Random()
        self.brain = brain_for(self.level, self.rng)
        # Vida que o bot aceita gastar em fontes que doem: o Noob nao faz conta
        self.keep_life = 1 if self.level == 'noob' else 8
        self.pending = {}

    # ---- estado gravado do assento
    def save(self, **changes):
        """Anota o que mudou no estado do assento; `flush` grava tudo de uma vez no fim do passo."""
        self.me.update(changes)
        self.pending.update(changes)

    def flush(self):
        if self.pending:
            changes, self.pending = self.pending, {}
            S.change_seat(self.game.id, self.seat, lambda mine: mine.update(changes))

    def skip(self, key):
        skipped = list(self.me.get('skip') or []) + [key]
        self.save(skip=skipped[-60:])

    def view(self):
        view = fresh(self.game.id, self.seat)
        self.game = view.game
        return view

    def say(self, text, kind='manual', **data):
        self.actor.say(self.lead + text, kind, {'bot': True, 'seat': self.seat, **data})

    # ---- um passo
    def step(self, ask=None):
        watch = triggers.open_watch(self.game.id)       # CEREBRO: retrato da mesa antes do passo
        try:
            if ask is not None:         # so depois do retrato: a carta que esperava resposta entra em campo agora
                S.change(self.game.id, lambda saved: saved.pop('ask', None))
            common.give_back(self.game, self.state)     # Control Magic saiu do campo: a criatura volta
            open_jails(self.game, self.state)           # bot-cartas: Banishing Light saiu do campo, o exilado volta
            status = self.run() if ask is None else self.resume(ask)
            self.flush()
            triggers.after_step(self)                   # CEREBRO: gatilhos do que o passo fez acontecer
            return status
        finally:
            triggers.close_watch(watch)
            self.flush()

    def resume(self, ask):
        """A mesa respondeu: o que estava anunciado acontece agora."""
        if ask['kind'] == 'end':
            self.save(asked=self.game.turn_number, stage='end')
            return self.run()
        self.save(did=True)
        if ask['kind'] == 'ability':
            found = windows.parked(ask['id'])
            if found is None:                    # o servico reiniciou no meio da pergunta: o custo ja foi pago
                self.say('%s: a habilidade de %s se perdeu e não fez nada' % (self.actor.nick, ask['name']), card=ask['name'], image=ask.get('image') or '')
                return 'acted'
            return self.finish_ability(*found, targets=ask.get('targets') or [])
        return self.resolve_saved(ask)

    def resolve_saved(self, ask):
        from game.models import GameObject
        saved = ask['spell']
        view = self.view()
        obj = GameObject.objects.filter(game=self.game, id=ask['card_id'], zone='battlefield').select_related('card').first()
        found = zone_cards(view, [obj], self.seat) if obj is not None else []
        if not found:
            self.say('%s saiu do campo antes de resolver' % ask['name'], card=ask['name'], image=ask.get('image') or '')
            return 'acted'
        card = replace(found[0], zone=saved['zone'])
        info = card.info
        if saved.get('way'):
            wide = common.overloaded(info.name, info.type_line, info.text)
            if wide is not None:
                info = replace(info, effects=list(wide[1]), modes=[], playable=True)
        if saved.get('x'):
            info = with_x(info, saved['x'])
        if saved.get('converge') is not None:
            info = replace(info, etb_counters=saved['converge'])
        card = replace(card, info=info)
        play = Play('cast', card, mode=saved.get('mode'), x=saved.get('x') or 0, way=saved.get('way'))
        triggers._notes(self)['cast'].append(card.id)          # o "ao entrar" desta e de entered, nao dos gatilhos
        return self.resolve(view, card, info, play, dict(saved['data']), saved.get('place') or '', saved.get('note') or '', bool(saved.get('flash')),
                            targets=ask.get('targets') or [])

    def ask_cast(self, view, card, info, play, data, place, cast_note, flash):
        """A magica esta paga e ninguem dos bots anulou: pergunta a mesa. False: ninguem a perguntar."""
        if self.away:
            return False
        effects = [] if info.is_permanent else info.modes[play.mode] if info.modes and play.mode is not None else info.effects
        targets = windows.aims(self.brain, view, effects)
        if info.aura and not info.enchants:
            target = self.aura_target(view, info)
            targets = [{'how': 'aura', 'id': target.id, 'name': target.name, 'image': target.image, 'seat': target.seat}] if target is not None else []
        return bool(windows.open_window(
            self, 'cast', card_id=card.id, name=info.name, image=card.image, cost=(data.get('paid') or '') + x_text(play.x), text=(info.text or '')[:600], targets=targets,
            spell={'zone': card.zone, 'x': play.x, 'mode': play.mode, 'way': play.way, 'flash': flash, 'place': place, 'note': cast_note, 'data': data,
                   'converge': info.etb_counters if info.converge else None}))

    def aura_target(self, view, info):
        return (land_to_enchant(view, info) if info.enchants else self.brain.goad_target(view) if info.attach_goad
                else self.brain.lock_target(view) if info.attach_lock or info.attach_steal else self.brain.buff_target(view))

    def run(self):
        if self.me.get('turn') != self.game.turn_number:
            self.save(turn=self.game.turn_number, stage='start', fresh=[], skip=[], acts=0, land=False, temp=None, uses={},
                      held=[], reserved=[], did=False, extra_land=0, more_combat=0, combats=0, fought=[], raided={}, rained=False, wake_all=False, copied=[])     # bot-cartas: extra_land (Explore)
            self.flush()      # ja: o que entrar em campo neste passo e anotado por cima disto
        acts = int(self.me.get('acts') or 0) + 1
        self.save(acts=acts)
        if acts > MAX_ACTS:
            return safe_pass(self.game.id, self.actor, 'fez jogadas demais neste turno')
        for _ in range(10):
            handler = getattr(self, 'stage_' + str(self.me.get('stage') or 'start'), None)
            if handler is None:
                self.save(stage='end')
                continue
            status = handler()
            if status:
                return status
        return safe_pass(self.game.id, self.actor, 'não conseguiu terminar o turno')

    def stage_start(self):
        triggers.phase(self, 'upkeep')                  # CEREBRO: "at the beginning of your upkeep"
        players = self.game.players.count()
        first_turn_of_game = self.game.turn_number == 1
        acted = False
        self.keep_tapped()                              # bot-cartas: Mana Vault nao desvira
        if not (first_turn_of_game and players == 2) and not common.skips_draw(self.view(), self.seat) and 'draw' not in self.lost_steps():       # em mesa de dois, quem comeca nao compra
            result = self.actor.act('draw_card', {})
            if not (isinstance(result, dict) and result.get('success')):
                # Comprar com a biblioteca vazia: eliminado pela regra (nao "concedeu")
                fight.rule_out(self.actor, self.game.id, self.seat, self.actor.nick, 'library', inner=True)
                return 'acted'
            acted = True
        if self.game.current_phase != 'main1':
            self.actor.act('go_to_phase', {'phase': 'main1'})
            acted = True
        self.save(stage='main1')
        extras.step_sagas(self)
        drops = static_land_drops(self.view(), self.seat)      # bot-cartas: Exploration, Azusa
        if drops:
            self.save(extra_land=drops)
        return 'acted' if acted else None

    def lost_steps(self):
        """MESA: etapas que alguem mandou este bot pular neste turno."""
        from realtime import mesa
        return mesa.skipped_now(self.game.table_state, self.game.turn_number)

    def keep_tapped(self):
        """bot-cartas: "~ doesn't untap during your untap step": a mesa desvirou tudo, estas voltam a ficar viradas."""
        stuck, worn = set(self.me.get('stuck') or ()), set(self.me.get('worn') or ())      # worn: exerted
        if not stuck and not worn:
            return
        ids = [perm.id for perm in self.view().of(self.seat) if perm.id in stuck and perm.info.stays_tapped or perm.id in worn]
        if ids:
            self.actor.ok('bot_tap', {'object_ids': ids, 'tapped': True})
        self.save(stuck=[], worn=[])

    def stage_main1(self):
        return self.main('combat')

    def stage_main2(self):
        if repeats.next_combat(self):        # Aurelia, Aggravated Assault: outra fase de combate antes de seguir
            return None
        if self.game.current_phase != 'main2':
            self.actor.act('go_to_phase', {'phase': 'main2'})
            self.game.current_phase = 'main2'
        return self.main('end')

    def main(self, next_stage):
        view = self.view()
        if common.dawn(self, view):
            return 'acted'
        self.sweep_auras(view)
        if loops.step(self, first_main=next_stage == 'combat'):
            self.save(did=True)
            return 'acted'
        if extras.step_hideaway(self):
            self.save(did=True)
            return 'acted'
        if self.crack_land(view):
            return 'acted'
        if not self.me.get('land') or int(self.me.get('extra_land') or 0) > 0:     # bot-cartas: terreno a mais (Explore)
            lands = playable_lands(view, [card for card in view.hand if card.info.is_land])     # bot-cartas
            reached = {found.card.id: found for found in repeats.elsewhere(self, view, lands=True)}
            if reached:                      # do cemiterio ou do topo antes: nao gasta carta da mao
                lands = playable_lands(view, [found.card for found in reached.values()]) or lands
            if lands:
                mana_now = len(view.lands(self.seat)) + 1
                view.hand_has_play = any(not card.info.is_land and card.info.playable and card.info.cmc <= mana_now
                                         for card in view.hand)
                land = self.brain.choose_land(view, lands)
                if land is not None:
                    self.play_land(land, reached.get(land.id))
                    self.save(did=True)
                    return 'acted'
        play = self.pick(view)
        if next_stage == 'combat' and self.toll_first(view, play):
            self.save(stage=next_stage)
            return None
        if play is not None:
            status = self.execute(view, play)
            if status:
                self.save(did=True)      # `did`: ja fez algo que a mesa ve neste turno (o Noob nao passa em branco)
                return status
            return None          # nao deu: a carta entrou na lista do que pular e a fase e tentada de novo
        play = self.pick_ability(view, after_combat=next_stage == 'end')
        if play is not None:
            status = self.activate(view, play)     # None: nao deu, a habilidade ja esta na lista do que pular
            if status:
                self.save(did=True)
            return status
        if offhand.step(self, late=next_stage == 'end'):
            self.save(did=True)
            return 'acted'
        self.save(stage=next_stage)
        return None

    # ---- terreno
    def play_land(self, card, reached=None):
        if reached is not None:
            repeats.spend(self, reached)
        self.actor.ok('move_card', {'object_id': card.id, 'zone': 'battlefield'})
        if card.info.enters_tapped:
            self.actor.ok('bot_tap', {'object_ids': [card.id], 'tapped': True})
        if self.me.get('land'):
            self.save(extra_land=max(0, int(self.me.get('extra_land') or 0) - 1))     # bot-cartas: gastou o terreno a mais
        self.save(land=True)
        note = (reached.note if reached is not None else '') + (' (entra virado)' if card.info.enters_tapped else '')
        if card.info.chooses_color:
            color = self.choose_color(card)
            if color:
                chosen = dict(self.me.get('chosen') or {})
                chosen[card.id] = color
                self.save(chosen=chosen)
                note += ' (cor escolhida: %s)' % COLOR_NAMES[color]
        if card.info.chooses_type:
            note += self.choose_type(card)      # bot-cartas: "As ~ enters, choose a creature type"
        extra = {}
        if card.info.etb:
            # bot-cartas: terreno com efeito ao entrar ("When ~ enters, scry 1")
            triggers.etb_done(self.game.id, card.id)       # CEREBRO: aplicado aqui, o gatilho nao repete
            applier = Applier(self.game.id, self.actor, self.brain, card.name)
            applier.self_id = card.id
            for _ in range(triggers.etb_times(self.view(), self.seat, card)):
                applier.run(card.info.etb, spell=False)
            if applier.parts:
                note += ': ' + '; '.join(applier.parts)
            extra = {'marks': applier.marks, 'todo': applier.todo}
        self.say('%s jogou o terreno %s%s' % (self.actor.nick, card.name, note),
                 card=card.name, image=card.image, card_id=card.id, land=True, **extra)

    def choose_type(self, card):
        """bot-cartas: anota o tipo de criatura escolhido ao entrar (o mais comum no deck do bot)."""
        tribe = creature_type_choice(self.view())
        if not tribe:
            return ''
        chosen = dict(self.me.get('chosen') or {})
        chosen[card.id] = tribe
        self.save(chosen=chosen)
        return ' (tipo escolhido: %s)' % tribe

    def choose_color(self, card):
        """Cor para "escolha uma cor ao entrar": a que mais falta para as cartas da mao e o comandante."""
        return land_color(self.view(), self.gp, card.info)       # bot-cartas: a mesma conta serve ao aplicador (effects.py)

    def crack_land(self, view):
        """Terreno do tipo Evolving Wilds: sacrifica e busca o basico (o unico jeito de ele dar mana)."""
        from .effects import fetch_lands
        for perm in view.of(self.seat):
            effect = perm.info.sac_fetch
            if effect is None or perm.tapped or perm.face_down:
                continue
            if perm.info.sac_fetch_life:
                if view.seats[self.seat].life - perm.info.sac_fetch_life < self.keep_life:
                    continue
                self.actor.ok('change_life', {'target_seat': self.seat, 'delta': -perm.info.sac_fetch_life})
            self.actor.ok('move_card', {'object_id': perm.id, 'zone': 'graveyard'})
            names = fetch_lands(self.game.id, self.actor, effect)
            self.say('%s sacrificou %s e %s' % (self.actor.nick, perm.name,
                                                'buscou ' + ', '.join(names) if names else 'não achou terreno básico'),
                     card=perm.name, image=perm.image)
            return True
        return False

    # ---- jogadas
    def replan(self, view):
        """CEREBRO: cada passo ja le a mesa de novo; o que atravessa o turno e o que ficou guardado (instantaneas e a
        mana delas). Se a mesa mudou por fora do plano (carta mostrada, conjurada ou anulada, vida, mana aberta de
        alguem, permanente que saiu), isso e largado e decidido outra vez."""
        if not getattr(self.brain, 'reads', False):
            return
        now = memory.signature(view)
        if self.me.get('held') or self.me.get('reserved') or self.me.get('guard') == self.game.turn_number:
            if memory.changed(self.me.get('sig'), now):
                self.save(held=[], reserved=[], guard=None)
        self.save(sig=now)

    def leave_open(self, view):
        """CEREBRO: o que qualquer um ve quando ele passa a vez com mana de pe. Sai sempre que sobra (com ou sem
        resposta na mao), para nao entregar nada."""
        if self.level not in instant.LEVELS:
            return
        amount = Wallet(self.game, self.gp).capacity
        if amount >= 2:
            self.say('%s deixou %d de mana aberta' % (self.actor.nick, amount), open=amount)

    def pick(self, view):
        from game.models import GameObject
        # Instantanea que o nivel deixou para fora da vez: fica na mao e as fontes dela ficam guardadas
        self.replan(view)
        held = set(self.me.get('held') or ())
        reserved = frozenset(self.me.get('reserved') or ())
        reserved = instant.reserve_counter(self, view, reserved)     # CEREBRO: mana de pe para a anulacao da mao
        wallet = Wallet(self.game, self.gp, used=reserved)
        capacity = wallet.capacity
        skipped = set(self.me.get('skip') or ()) | held
        plays = []
        later = []          # cartas que a mana de agora nao paga, mas a do proximo turno pode pagar (Hard planeja com elas)
        if capacity > 0:
            objects = {str(obj.id): obj for obj in GameObject.objects.filter(
                game=self.game, owner=self.gp, zone__in=('hand', 'command')).select_related('card')}
            reached = {found.card.id: found for found in repeats.elsewhere(self, view, lands=False)}
            if reached:                      # contam como na mao so para a conta do pagamento (repeats.take faz a passagem ao jogar)
                for obj in GameObject.objects.filter(id__in=list(reached)).select_related('card'):
                    if not reached[str(obj.id)].cost:
                        obj.zone = 'hand'
                    objects[str(obj.id)] = obj
            waiting = {card.id for card in view.hand + view.command if motors.saves_for_combat(view, card)}
            for card in view.hand + view.command + [found.card for found in reached.values()]:
                info = card.info
                found = reached.get(card.id)
                wide = common.overloaded(info.name, info.type_line, info.text) if found is None and card.id not in skipped and card.id in objects and 'Overload' in (info.text or '') else None
                if wide is not None and limits.mana_of(wide[0]) <= capacity:
                    preview = wallet.payable(objects[card.id], self.keep_life, extras={'overload': 1})
                    if preview is not None:
                        plays.append(Play('cast', replace(card, info=replace(info, effects=list(wide[1]), modes=[], playable=True)), cost=limits.mana_of(wide[0]),
                                          taps=plan_taps(preview), way={'overload': 1}))
                if info.is_land or not info.playable or card.id in skipped or card.id not in objects:
                    continue
                if self.me.get('stage') == 'main1' and card.id in waiting:
                    continue                  # ninjutsu: entra no combate, no lugar de quem passar sem bloqueio
                if info.multikick and capacity < info.cmc + max(2, limits.mana_of(info.multikick[0])):
                    continue                  # sem pagar nem uma vez entraria sem nada
                if card.zone == 'command' and not card.is_commander:
                    continue
                tax = card.tax if card.zone == 'command' else 0
                if found is not None and found.cost:           # Flashback: outro custo, e a carta vai para o exilio
                    price = limits.mana_of(found.cost)
                    preview = wallet.payable(objects[card.id], self.keep_life, extras={'flashback': 1}) if price <= capacity else None
                    if preview is not None and not info.x_count:
                        plays.append(Play('cast', card, cost=price, taps=plan_taps(preview), reached=found))
                    continue
                if info.cmc + tax > capacity and not (CHEAPER.search(info.text or '') and wallet.payable(objects[card.id], self.keep_life) is not None):
                    if found is None and not info.x_count and info.cmc + tax <= capacity + 4:
                        later.append(Play('cast', card, cost=info.cmc + tax))
                    continue
                x = 0
                if info.x_count:
                    # Custo com X: o maior X que a mana paga e que o nivel acha que vale
                    x = self.brain.choose_x(view, card, (capacity - info.cmc - tax) // info.x_count)
                    preview = None
                    for _ in range(3):
                        if x < 1:
                            break
                        preview = wallet.payable(objects[card.id], self.keep_life, x=x)
                        if preview is not None:
                            break
                        x -= 1
                    if preview is None or x < 1:
                        continue
                    card = replace(card, info=with_x(info, x))
                    info = card.info
                else:
                    preview = wallet.payable(objects[card.id], self.keep_life)
                    if preview is None:
                        continue
                taps = plan_taps(preview)
                price = info.cmc + tax
                if price > capacity:              # o texto da carta a deixou mais barata
                    price = min(capacity, instant.plan_cost(preview))
                plays.append(Play('cast', card, cost=price, taps=taps, x=x, reached=found,
                                  prep=tuple(preview.get('bot_prep') or ())))
            if view.creatures(self.seat):
                for perm in view.of(self.seat):
                    info = perm.info
                    if not info.equip_cost or perm.is_creature or ('equip:' + perm.id) in skipped:
                        continue
                    preview = wallet.payable_cost(info.equip_cost, 'Equipar', keep_life=self.keep_life)
                    if preview is not None:
                        plays.append(Play('equip', perm, cost=len(plan_taps(preview)), taps=plan_taps(preview)))
        if not plays:
            return None
        closing = loops.finisher(view, plays)      # a ultima peca de um combo passa na frente de tudo
        if closing is not None:
            return closing
        lands_in_hand = sum(1 for card in view.hand if card.info.is_land)
        notes = {'later': later, 'land_next': lands_in_hand - (0 if self.me.get('land') else 1) >= 1}
        play = self.brain.pick_play(Context(view=view, plays=plays, capacity=capacity, notes=notes))
        if play is not None and play.kind == 'cast' and play.reached is None and len(held) < 3 and self.brain.defers(view, play.perm):
            self.save(held=sorted(held | {play.perm.id}), reserved=sorted(reserved | set(play.taps)))
            return self.pick(view)
        return play

    def execute(self, view, play):
        if play.kind == 'equip':
            return self.equip(view, play)
        card = play.perm
        info = card.info
        found = play.reached
        flash = found is not None and bool(found.cost)
        undo = repeats.take(self, found) if found is not None and not flash else None
        paid = cast(self.actor, card.id, self.keep_life, prep=play.prep, x=play.x, extras={'flashback': 1} if flash else play.way)
        if paid is None:
            if undo is not None:
                undo()
            self.skip(card.id)
            return None
        data = {'card': info.name, 'image': card.image, 'card_id': card.id, 'paid': paid['cost'], 'sources': paid['taps']}
        if play.x:
            data['x'] = play.x
        place = ''
        if found is not None:
            repeats.spend(self, found)
            place = found.note
        if info.converge:
            info = replace(info, etb_counters=paid.get('colors') or 0)
            card = replace(card, info=info)
        triggers.note_cast(self, card)                  # CEREBRO: "whenever you cast" / "an opponent casts"
        cast_note = ''
        if 'Treasure' in paid['taps'] and not self.me.get('rained') and any(_RAIN in (perm.info.text or '') for perm in view.of(self.seat)):
            self.save(rained=True)          # Rain of Riches: a primeira magica do turno paga com Tesouro tem cascata
            info = replace(info, cast_effects=[*info.cast_effects, Effect('cascade', amount=info.cmc)])
        if info.cast_effects:
            # bot-cartas: "When you cast this spell, ...": acontece mesmo que a magica seja anulada
            first = Applier(self.game.id, self.actor, self.brain, info.name).run(info.cast_effects, spell=False)
            if first.parts:
                cast_note = ' (ao conjurar: %s)' % '; '.join(first.parts)
            data['cast_note'] = cast_note
            data['cast_marks'], data['cast_todo'] = first.marks, first.todo
        # CEREBRO: outro bot (Bom ou Hard) pode anular: a carta sai do campo e o efeito nao acontece
        stopped = instant.respond_to_cast(self.game.id, self.seat, card.id, card.zone, x=play.x or None, inner=self.away, rng=self.rng)
        if stopped:
            data.pop('cast_note', None)
            data = {'marks': data.pop('cast_marks', []), 'todo': data.pop('cast_todo', []), **data}
            self.say('%s conjurou %s%s%s%s: anulada por %s com %s' % (
                self.actor.nick, 'o comandante ' if card.zone == 'command' else '', info.name, place, paid_text(paid) + cast_note,
                stopped['nick'], stopped['with']), 'cast_spell', countered=True, **data)
            return 'acted'
        if self.ask_cast(view, card, info, play, data, place, cast_note, flash):
            return 'wait'
        return self.resolve(view, card, info, play, data, place, cast_note, flash)

    def resolve(self, view, card, info, play, data, place, cast_note, flash, targets=()):
        """A magica paga vale agora. targets: os alvos anunciados na pergunta (o bot nao pode trocar)."""
        if not info.is_permanent:
            # A magica resolve e vai para o cemiterio; o efeito e aplicado em seguida
            effects = info.modes[play.mode] if info.modes and play.mode is not None else info.effects
            more = ''
            if not flash and not play.way:
                effects, more = common.boost_spell(self, view, card, effects)
            bought = not flash and common.buy_back(self, card)
            self.actor.ok('move_card', {'object_id': card.id, 'zone': 'exile' if flash else 'hand' if bought else 'graveyard'})
            more += ' com sobrecarga' if play.way else ''
            more += ' com recompra (volta para a mão)' if bought else ''
            if targets and windows.lost_aim(self.view(), self.brain, effects, targets):
                self.say('%s conjurou %s%s%s: perdeu o alvo (%s) e não fez nada' % (self.actor.nick, info.name, place, paid_text({'cost': data.get('paid')}), targets[0]['name']), 'cast_spell', **data)
                return 'acted'
            brain = self.brain
            if len(targets) == 1:
                self.brain = windows.Locked(brain, targets[0])
            try:
                done = repeats.apply_spell(self, view, card, effects)
            finally:
                self.brain = brain
            triggers.aimed(self.game.id, self.seat, effects, done.marks)
            text = '%s conjurou %s%s%s%s%s' % (self.actor.nick, info.name, place, paid_text({'cost': data.get('paid')}), x_text(play.x), more)
            if done.parts:
                text += ': ' + '; '.join(done.parts)
            self.say(text, 'cast_spell', marks=done.marks, todo=done.todo, **data)
            return 'acted'
        return self.entered(view, card, data, from_command=card.zone == 'command', place=place, targets=targets)

    def entered(self, view, card, data, from_command=False, place='', targets=()):
        """Uma permanente do bot acabou de entrar no campo: o que a carta manda fazer ao entrar."""
        info = card.info
        S.mark_fresh(self.game.id, self.seat, [card.id])
        if info.enters_tapped:
            self.actor.ok('bot_tap', {'object_ids': [card.id], 'tapped': True})
        if info.x_value is not None and info.etb_counters:
            self.actor.ok('bot_tap', {'object_ids': [], 'counter': {
                'object_id': card.id, 'type': '+1/+1', 'value': info.etb_counters}})
        else:
            for _ in range(min(info.etb_counters, 20)):
                self.actor.ok('add_counter', {'object_id': card.id, 'counter_type': '+1/+1'})
        parts, todo, marks = [], list(data.pop('cast_todo', ())), list(data.pop('cast_marks', ()))      # bot-cartas
        if info.multikick:
            self.kick(card, parts)
        common.kick_permanent(self, card, parts)
        cast_note = data.pop('cast_note', '')
        if info.x_value is not None and info.etb_counters:
            parts.append('entrou com %d marcador%s +1/+1' % (info.etb_counters, '' if info.etb_counters == 1 else 'es'))
        if 'planeswalker' in info.types and info.loyalty:
            self.actor.ok('bot_tap', {'object_ids': [], 'counter': {
                'object_id': card.id, 'type': 'loyalty', 'value': info.loyalty}})
            parts.append('lealdade %d' % info.loyalty)
        if info.curse:
            parts.append(place_curse(self.view(), card.id))
        if info.chooses_type:           # bot-cartas
            picked = self.choose_type(card)
            if picked:
                parts.append(picked.strip(' ()'))
        if info.land_drops:             # bot-cartas: o terreno a mais vale ja neste turno
            self.save(extra_land=int(self.me.get('extra_land') or 0) + info.land_drops)
        if info.aura:
            target = self.view().perm(targets[0]['id']) if targets else self.aura_target(view, info)
            if target is None:
                self.actor.ok('move_card', {'object_id': card.id, 'zone': 'graveyard'})
                parts.append('sem %s para encantar: foi para o cemitério' % ('terreno' if info.enchants else 'criatura'))
            else:
                self.actor.ok('attach', {'object_id': card.id, 'target_id': target.id})
                triggers.shout(self.game.id, triggers.TARGETED, self.seat, target.id)
                if info.attach_steal:
                    common.take_by_aura(self, card.id, target)
                owner = '' if target.seat == self.seat else ' (de %s)' % view.seats[target.seat].nickname
                parts.append('encantou %s%s' % (target.name, owner))
                marks.append({'id': target.id, 'name': target.name, 'image': target.image, 'seat': target.seat})
        if info.etb:
            applier = Applier(self.game.id, self.actor, self.brain, info.name)
            applier.self_id = card.id
            for _ in range(triggers.etb_times(self.view(), self.seat, card)):      # Panharmonicon, Elesh Norn
                applier.run(info.etb, spell=False)
            parts.extend(applier.parts)
            todo.extend(applier.todo)
            marks.extend(applier.marks)
        common.breed(self, card, parts)
        text = '%s conjurou %s%s%s%s%s' % (self.actor.nick, 'o comandante ' if from_command else '', info.name, place,
                                         paid_text({'cost': data.get('paid')}), x_text(data.get('x')) + cast_note)
        if parts:
            text += ': ' + '; '.join(parts)
        unread = [line.replace(str(X_MARK), 'X') if info.x_count else line
                  for line in triggers.for_person(info) if line]      # so o que alguem precisa aplicar a mao
        saga = extras.is_saga(card)
        if unread and not info.is_land and not saga:
            data = {**data, 'unread': unread[:8]}
        self.say(text, 'cast_spell', marks=marks, todo=todo, **data)
        saga = self.view().perm(card.id) if saga else None
        if saga is not None:
            extras.advance_saga(self, saga)
        return 'acted'

    def equip(self, view, play):
        equipment = play.perm
        target = play.target or self.brain.equip_target(view, equipment)
        self.skip('equip:' + equipment.id)
        if target is None:
            return None
        if not pay_cost(self.actor, self.game, equipment.info.equip_cost, 'Equipar', self.keep_life):
            return None
        self.actor.ok('attach', {'object_id': equipment.id, 'target_id': target.id})
        self.say('%s pagou %s e equipou %s em %s' % (self.actor.nick, equipment.info.equip_cost, equipment.name, target.name),
                 card=equipment.name, image=equipment.image,
                 marks=[{'id': target.id, 'name': target.name, 'image': target.image, 'seat': target.seat}])
        return 'acted'

    # ---- habilidades ativadas e de lealdade
    def pick_ability(self, view, after_combat):
        """Uma habilidade de permanente do bot que vale usar agora (ActivatePlay), ou None."""
        skipped = set(self.me.get('skip') or ())
        wallet = None
        life = view.seats[self.seat].life
        options = []
        for perm in view.of(self.seat):
            if perm.face_down or not perm.info.abilities:
                continue
            walker = 'planeswalker' in perm.info.types
            for ability in perm.info.abilities:
                key = ('pw:%s' % perm.id) if ability.kind == 'loyalty' else 'ab:%s:%d' % (perm.id, ability.index)
                if key in skipped:
                    continue
                if ability.kind == 'loyalty':
                    if not walker or perm.loyalty + ability.loyalty < 0:
                        continue
                else:
                    if after_combat == ability.early and not (not after_combat and extras.instead_of_attack(self.brain, view, perm, ability)):
                        continue          # a mana e as criaturas do turno primeiro: habilidade so na segunda fase;
                        # bot-cartas: a que so vale ate o fim do turno (bonus, imbloqueavel), so antes do combate
                    if ability.tap and (perm.tapped or (perm.is_creature and perm.fresh and not perm.quick and not perm.has('haste'))):
                        continue
                    if ability.life and life - ability.life < self.keep_life:
                        continue
                    # bot-cartas: condicao, marcadores e outras permanentes ou cartas que o custo pede
                    if not need_met(view, ability.need) or ability_cost_value(self.brain, view, ability, perm) is None:
                        continue
                    if ability.mana:
                        if wallet is None:
                            wallet = Wallet(self.game, self.gp, used=frozenset(self.me.get('reserved') or ()))
                        busy = [item.id for cost in ability.costs for item in cost_objects(self.brain, view, cost, perm.id)]
                        if ability.tap or ability.sac or ability.exile or any(effect.kind == 'animate' for effect in ability.effects):
                            busy.append(perm.id)      # bot-cartas: o terreno que vai virar criatura nao paga a propria mana
                        purse = wallet.spend(busy) if busy else wallet
                        if purse.payable_cost(ability.mana, perm.name, keep_life=self.keep_life) is None:
                            continue
                options.append(Play('ability', perm, ability=ability, mark=key))
        if not options:
            return None
        return self.brain.pick_ability(view, options)

    def activate(self, view, play):
        perm, ability = play.perm, play.ability
        uses = dict(self.me.get('uses') or {})
        uses[play.mark] = int(uses.get(play.mark) or 0) + 1
        self.save(uses=uses)
        again = extras.repeats(ability) and uses[play.mark] < extras.MOST_USES
        if not again:
            self.skip(play.mark)
        gone = False
        spent = []             # bot-cartas: o que foi entregue como custo
        if ability.kind == 'loyalty':
            after = perm.loyalty + ability.loyalty
            self.actor.ok('bot_tap', {'object_ids': [], 'counter': {'object_id': perm.id, 'type': 'loyalty', 'value': after}})
            cost = '%s, lealdade %d' % (ability.cost_text, after)
        else:
            # bot-cartas: o que o custo pede alem da mana e escolhido antes e fica fora das fontes de mana
            given = [(cost, cost_objects(self.brain, view, cost, perm.id)) for cost in ability.costs]
            if any(items is None for _, items in given):
                self.skip(play.mark)
                return None
            busy = [item.id for _, items in given for item in items]
            if ability.tap or ability.sac or ability.exile or any(effect.kind == 'animate' for effect in ability.effects):
                busy.append(perm.id)
            if ability.mana and not pay_cost(self.actor, self.game, ability.mana, perm.name, self.keep_life, exclude=busy):
                self.skip(play.mark)
                return None
            if ability.tap:
                self.actor.ok('bot_tap', {'object_ids': [perm.id], 'tapped': True})
            if ability.life:
                self.actor.ok('change_life', {'target_seat': self.seat, 'delta': -ability.life})
            if ability.sac:
                triggers.sacrificed(self.game.id, perm.id)       # bot-cartas
                self.actor.ok('move_card', {'object_id': perm.id, 'zone': 'command' if perm.is_commander else 'graveyard'})
                gone = True
            if ability.exile:            # bot-cartas
                self.actor.ok('move_card', {'object_id': perm.id, 'zone': 'command' if perm.is_commander else 'exile'})
                gone = True
            if ability.remove:           # bot-cartas
                kind, amount = ability.remove
                self.actor.ok('bot_tap', {'object_ids': [], 'counter': {
                    'object_id': perm.id, 'type': kind, 'value': int(perm.counters.get(kind) or 0) - amount}})
                if ability_kills_itself(ability, perm):
                    self.actor.ok('move_card', {'object_id': perm.id, 'zone': 'command' if perm.is_commander else 'graveyard'})
                    gone = True
            for part, items in given:    # bot-cartas: sacrificar outra, descartar, virar outra
                if part.kind == 'tap_own':
                    self.actor.ok('bot_tap', {'object_ids': [item.id for item in items], 'tapped': True})
                else:
                    for item in items:
                        if part.kind == 'sacrifice':
                            triggers.sacrificed(self.game.id, item.id)
                        else:
                            triggers.discarded(self.game.id, self.seat, item)
                        back = 'command' if part.kind == 'sacrifice' and item.is_commander else 'graveyard'
                        self.actor.ok('move_card', {'object_id': item.id, 'zone': back})
                spent.extend(items)
            cost = ability.cost_text.replace('~', perm.name)
            if spent:
                cost += ': ' + ', '.join(item.name for item in spent)
        if windows.loud(ability):
            targets = windows.aims(self.brain, self.view(), ability.effects)
            asked = windows.open_window(self, 'ability', card_id=perm.id, name=perm.name, image=perm.image, cost=cost,
                                        text=ability.text.replace('~', perm.name)[:600], targets=targets)
            if asked:
                windows.park(asked, (perm, ability, gone, spent, cost))
                return 'wait'
        return self.finish_ability(perm, ability, gone, spent, cost)

    def finish_ability(self, perm, ability, gone, spent, cost, targets=()):
        """O custo ja foi pago: a habilidade vale agora."""
        brain = self.brain
        if targets and windows.lost_aim(self.view(), brain, ability.effects, targets):
            self.say('%s ativou %s (%s): perdeu o alvo (%s) e não fez nada' % (self.actor.nick, perm.name, cost, targets[0]['name']), 'cast_spell',
                     card=perm.name, image=perm.image, card_id=perm.id, ability=ability.cost_text)
            return 'acted'
        applier = Applier(self.game.id, self.actor, windows.Locked(brain, targets[0]) if len(targets) == 1 else brain, perm.name)
        applier.self_id = '' if gone else perm.id
        applier.paid = next((item for item in spent if item.zone == 'battlefield'), perm if ability.sac else None)      # bot-cartas
        applier.run(ability.effects)
        gadgets.copy_ability(self, ability, applier)
        text = '%s ativou %s (%s)' % (self.actor.nick, perm.name, cost)
        text += ': ' + ('; '.join(applier.parts) if applier.parts else ability.text.replace('~', perm.name))
        self.say(text, 'cast_spell', card=perm.name, image=perm.image, card_id=perm.id, ability=ability.cost_text,
                 marks=[{'id': item.id, 'name': item.name, 'image': item.image, 'seat': item.seat} for item in spent] + applier.marks,
                 todo=applier.todo)
        if ability.kind == 'loyalty' and perm.loyalty + ability.loyalty <= 0:
            self.actor.ok('move_card', {'object_id': perm.id, 'zone': 'graveyard'})
        return 'acted'

    def sweep_auras(self, view):
        """Aura do bot que ficou sem a criatura vai para o cemiterio (a mesa nao faz isso sozinha)."""
        for perm in view.of(self.seat):
            if perm.info.aura and not perm.attached_to and not perm.is_creature and perm.owner_seat == self.seat \
                    and perm.id not in (self.me.get('fresh') or ()):
                try:
                    self.actor.ok('move_card', {'object_id': perm.id, 'zone': 'graveyard'})
                except BotActionFailed:
                    pass

    # ---- combate
    def stage_combat(self):
        if 'combat' in self.lost_steps():
            self.save(stage='main2')
            return None
        triggers.phase(self, 'combat_begin')            # CEREBRO: "at the beginning of combat on your turn"
        view = self.view()
        choice = self.brain.choose_attacks(self.spare_pieces(view))
        if not choice or not choice[1]:
            self.save(stage='main2')
            return None
        target_seat, attackers = choice
        target = view.seats.get(target_seat)
        attackers = [perm for perm in attackers if perm.can_attack]
        raided = dict(self.me.get('raided') or {})
        attackers = [perm for perm in attackers if target_seat not in raided.get(perm.id, ()) or "can't attack a player it has already attacked this turn" not in (perm.info.text or '')]
        if target is not None and target.alive and attackers:
            attackers = self.pay_to_attack(view, target, attackers)
        if target is None or not target.alive or not attackers:
            self.save(stage='main2')
            return None
        self.save(did=True, raided={**raided, **{perm.id: list(raided.get(perm.id, ())) + [target_seat] for perm in attackers}})
        return fight.bot_attacks(self, view, target, attackers)

    def kick(self, card, parts):
        """Multikicker: paga o maximo que a mana deixa, um marcador por vez."""
        price, kind = card.info.multikick
        times = 0
        while times < 10 and pay_cost(self.actor, self.game, price, card.name, self.keep_life, exclude=[card.id, *(self.me.get('reserved') or ())]):
            times += 1
        if times:
            self.actor.ok('bot_tap', {'object_ids': [], 'counter': {'object_id': card.id, 'type': kind, 'value': times}})
            parts.append('pagou o reforço %d vez%s: %d marcador%s' % (times, '' if times == 1 else 'es', times, '' if times == 1 else 'es'))

    def spare_pieces(self, view):
        """As pecas de um combo quase pronto nao vao para o ataque (a nao ser que ataquem sem virar ou que sejam obrigadas)."""
        kept = loops.pieces(view)
        rules = limits.war(view) if kept else None
        for perm in view.creatures(self.seat) if kept else ():
            if perm.id in kept and not perm.has('vigilance') and not rules.must(perm):
                perm.stays = True
        return view

    def toll_first(self, view, play):
        """Ghostly Prison na mesa inteira: a mana da taxa sai antes da jogada? True: ataca primeiro e conjura depois.

        Sem isto ele gastava tudo na primeira fase principal e nunca atacava quem tem a taxa. Cabe a jogada e a taxa:
        ataca com quantos a sobra paga. Nao cabe: o que valer mais."""
        plan = getattr(self.brain, 'plan_against', None)
        ready = [perm for perm in view.creatures(self.seat) if perm.can_attack]
        rules = limits.war(view)
        others = rules.prey(ready, view.opponents()) if plan and ready and play is not None else []
        if not others or not all(rules.price(other.seat) for other in others):
            return False
        worth, seat = max((plan(view, other, ready)[1], other.seat) for other in others)
        if worth <= 0:
            return False
        room = (rules.capacity if worth > play.value else rules.capacity - play.cost) // rules.price(seat)
        if room < 1:
            return False
        self.save(toll=[view.turn, room])
        return True

    def pay_to_attack(self, view, target, attackers):
        """Ghostly Prison e afins: paga a taxa por atacante. Sem mana para todos, ataca com menos."""
        rules = limits.war(view)
        attackers = rules.trim(target.seat, attackers, creature_value)
        if not rules.price(target.seat):
            return attackers
        attackers = sorted(attackers, key=lambda perm: (rules.must(perm), creature_value(perm)), reverse=True)
        while attackers:
            cost = rules.bill(target.seat, len(attackers))
            if pay_cost(self.actor, self.game, cost, rules.names(target.seat)[0], exclude=[perm.id for perm in attackers], once=True):
                self.say('%s pagou %s para atacar %s (%s)' % (self.actor.nick, cost, target.nickname, ', '.join(rules.names(target.seat))))
                return attackers
            attackers.pop()
        return []

    def stage_blocks(self):
        # O ataque ja foi resolvido (ou cancelado): segue o turno
        self.save(stage='main2')
        return None

    # ---- fim do turno
    def stage_end(self):
        if self.me.get('asked') != self.game.turn_number and windows.open_window(self, 'end', name=''):
            return 'wait'
        triggers.phase(self, 'end')                     # CEREBRO: "at the beginning of your end step"
        view = self.view()
        extra = len(view.hand) - HAND_LIMIT
        if extra > 0 and not no_hand_limit(view, self.seat):      # bot-cartas: Reliquary Tower
            gone = self.brain.discards(view, extra)
            for card in gone:
                self.actor.ok('move_card', {'object_id': card.id, 'zone': 'graveyard'})
            if gone:
                self.say('%s descartou %d carta%s (limite de 7 na mão): %s' % (
                    self.actor.nick, len(gone), '' if len(gone) == 1 else 's', ', '.join(card.name for card in gone)))
        self.save(stuck=[perm.id for perm in self.view().of(self.seat) if perm.tapped and perm.info.stays_tapped])     # bot-cartas
        gadgets.untap_for_others(self)
        self.leave_open(view)                           # CEREBRO
        empty_pool(self.game.id, self.seat)
        self.actor.ok('next_turn', {})
        return 'acted'


# ---------------------------------------------------------------- mulligan (no comeco da partida)
def mulligans(game_id, seat, rng=None):
    """O bot decide a mao inicial: mulligan London pelas acoes da mesa, com o criterio do nivel dele."""
    from game.models import Game
    game = Game.objects.get(id=game_id)
    gp = game.players.select_related('player').filter(seat_position=seat).first()
    if gp is None:
        return 0
    actor = Actor(game_id, gp)
    brain = brain_for(gp.player.bot_level or 'medio', rng or random.Random())
    done = 0
    try:
        from realtime.consumers import mulligan_free
        free = int(mulligan_free(game.players.count()) or 0)
    except Exception:
        free = 0
    for _ in range(3):
        view = fresh(game_id, seat)
        if not brain.wants_mulligan(view.hand, done, free=done < free):
            break
        result = actor.act('mulligan', {})
        if not (isinstance(result, dict) and result.get('success')):
            break
        done += 1
    if done:
        game = Game.objects.get(id=game_id)
        saved = ((game.table_state or {}).get('mull') or {}).get(str(seat)) or {}
        if not saved.get('kept'):
            from realtime.consumers import mulligan_owed
            view = fresh(game_id, seat)
            owed = mulligan_owed(saved, game.players.count(), len(view.hand))
            gone = brain.bottom(view.hand, owed)
            actor.act('mulligan_keep', {'object_ids': [card.id for card in gone]})
    return done
