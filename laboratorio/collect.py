"""LABORATORIO: mede uma partida simulada por fora, sem mexer no bot.

Um Collector acompanha o deck testado a cada passo (sim.play_game, on_step) e no fim devolve so
numeros. "Turno" aqui e sempre o turno DO deck testado (1, 2, 3...), nao o contador da mesa.

    turn       turnos que o deck teve ate o fim
    began      o deck comecou a partida
    mull       mulligans; hand: terrenos na mao mantida; hand_size
    lands      terrenos em campo no fim de cada turno (ate 12); seen / seen_lands: cartas e terrenos vistos ate ali
    cards      {id da carta: [vezes que veio, vezes jogada, vezes presa]}
    cmd        turno em que o comandante entrou (None se nunca)
    how        como acabou: 'combate', 'comandante', 'dano', 'veneno', 'biblioteca'
    end        como a simulacao parou: 'vitoria', 'limite de turnos', 'tempo', 'falha'...
"""
import re

TURNS_KEPT = 12
_LIFE = re.compile(r'vida -?\d+ -> (-?\d+)')
HELD_TURNS = 3       # presa = terminou na mao depois de pelo menos estes turnos dela


class Collector:
    def __init__(self, seat, land_ids, beat=None):
        self.seat, self.land_ids, self.beat = seat, land_ids, beat
        self.gp_id = None
        self.turn = 0
        self.last_turn = None
        self.began = False
        self.hand = None
        self.objects = {}        # id -> [carta, turno em que chegou a mao, foi para o campo?, zona, turno em que saiu da mao]
        self.lands, self.seen, self.seen_lands = [], [], []
        self.commander = None

    def __call__(self, game):
        from game.models import GameObject
        if self.beat is not None:
            self.beat()
        if self.gp_id is None:
            self.gp_id = game.players.get(seat_position=self.seat).pk
        rows = list(GameObject.objects.filter(owner_id=self.gp_id, is_token=False).order_by().values_list(
            'id', 'card_id', 'zone', 'is_commander'))
        if self.hand is None:
            self.hand = [card for _, card, zone, _ in rows if zone == 'hand']
            self.began = game.active_player_seat == self.seat
        if game.turn_number != self.last_turn:
            self.last_turn = game.turn_number
            if game.active_player_seat == self.seat:
                self.turn += 1
        in_play = 0
        for pk, card, zone, is_commander in rows:
            if zone == 'battlefield' and card in self.land_ids:
                in_play += 1
            if is_commander:
                if zone == 'battlefield' and self.commander is None:
                    self.commander = max(1, self.turn)
                continue
            known = self.objects.get(pk)
            if known is None:
                # Veio para a mao ou direto para o campo; o que foi da biblioteca ao cemiterio nao conta
                if zone in ('hand', 'battlefield', 'stack'):
                    self.objects[pk] = [card, self.turn, zone != 'hand', zone, None]
                continue
            if zone in ('battlefield', 'stack'):
                known[2] = True
            elif zone == 'hand' and known[3] != 'hand':
                known[1] = self.turn
            elif known[3] == 'hand' and zone != 'hand':
                known[4] = self.turn         # saiu da mao sem passar pelo campo: magica resolvida ou descarte
            known[3] = zone
        if self.turn:
            place = min(self.turn, TURNS_KEPT) - 1
            if self.turn <= TURNS_KEPT:
                for series, value in ((self.lands, in_play), (self.seen, len(self.objects)),
                                      (self.seen_lands, sum(1 for item in self.objects.values() if item[0] in self.land_ids))):
                    while len(series) <= place:
                        series.append(value)
                    series[place] = value

    def data(self, game_id, result):
        from game.models import GameAction
        cast = {(data or {}).get('card_id') for data in GameAction.objects.filter(
            game_id=game_id, action_type='cast_spell').order_by().values_list('data', flat=True)}
        cards = {}
        for pk, (card, arrived, played, zone, left) in self.objects.items():
            played = played or str(pk) in cast
            row = cards.setdefault(str(card), [0, 0, 0])
            row[0] += 1
            row[1] += played
            row[2] += not played and (self.turn if zone == 'hand' or left is None else left) - arrived >= HELD_TURNS
        mulligans = result.get('mulligans') or {}
        return {'turn': self.turn, 'began': self.began, 'mull': int(mulligans.get(self.seat) or 0),
                'hand': sum(1 for card in self.hand or () if card in self.land_ids), 'hand_size': len(self.hand or ()),
                'lands': self.lands, 'seen': self.seen, 'seen_lands': self.seen_lands, 'cards': cards,
                'cmd': self.commander, 'end': result.get('ended') or '', 'problems': int(result.get('bot_errors') or 0)}


def causes(game_id):
    """{apelido ou assento: como caiu}, lendo o registro da partida em ordem. Assento (int) = derrota por regra."""
    from game.models import GameAction
    out, fighting = {}, False
    for kind, data, text in GameAction.objects.filter(game_id=game_id, action_type__in=(
            'attack', 'damage', 'life_change', 'manual')).order_by('timestamp').values_list('action_type', 'data', 'display_text'):
        data = data or {}
        if kind == 'attack':
            fighting = True
        elif kind == 'damage' and data.get('combat'):
            fighting = False
        elif kind == 'life_change' and data.get('target'):
            life, hit = data.get('new'), fighting
            if data.get('commander'):        # aqui `new` e o dano de comandante; a vida esta no texto
                found = _LIFE.search(text or '')
                life, hit = int(found.group(1)) if found else None, True
            if isinstance(life, int) and life <= 0:
                out.setdefault(data['target'], 'combate' if hit else 'dano')
            elif isinstance(life, int):
                out.pop(data['target'], None)
        elif data.get('rule_loss'):
            out[data.get('loser')] = {'commander': 'comandante', 'poison': 'veneno', 'library': 'biblioteca'}.get(data['rule_loss'], 'dano')
    return out
