"""O que a tela do torneio recebe. Montado para cada pessoa: nunca leva lista de deck de ninguem
(o proprio sideboard vem por outro caminho, service.sideboard_for)."""
from datetime import datetime

from django.db.models import Prefetch
from django.utils import timezone

from . import bridge, presence, service
from .models import Match, MatchGame

LOG_LINES = 40


def _ms(moment):
    return int(moment.timestamp() * 1000) if moment else 0


def _percent(value):
    return ('%.1f' % (float(value) * 100)).replace('.', ',')


def _match_row(t, match, online, now, live_round):
    games = list(match.games.all())
    open_game = next((g for g in reversed(games) if g.game_id and not g.winner), None) if match.status == 'playing' else None
    row = {
        'id': match.id, 'table': match.table, 'a': match.a_id, 'b': match.b_id, 'status': match.status,
        'a_wins': match.a_wins, 'b_wins': match.b_wins, 'draws': match.draws, 'winner': match.winner, 'how': match.how,
        'games': [{'number': g.number, 'winner': g.winner, 'turns': g.turns, 'game': str(g.game_id) if g.game_id else '',
                   'ending': bool(open_game is g and g.game.status == 'finished')} for g in games],
        'game': str(open_game.game_id) if open_game else '',
        'number': open_game.number if open_game else match.stage.get('next') or (games[-1].number if games else 1),
    }
    if live_round and open_game:
        # Vida e turno sao publicos na mesa: quem espera a rodada acompanha sem precisar entrar em cada uma
        life = {gp.player_id: gp.life for gp in open_game.game.players.all()}
        row['now'] = {'turn': open_game.game.turn_number, 'a': life.get(match.a.player_id), 'b': life.get(match.b.player_id) if match.b else None}
    if live_round and match.status != 'done':
        row['absence'] = {'seats': match.absence['seats'], 'by': match.absence.get('by', ''),
                          'until': _ms(datetime.fromisoformat(match.absence['until']))} if match.absence else None
        row['away'] = {s: int(service.away_seconds(match, s, online, now)) for s in service.SEATS} if match.status != 'sim' else {}
        if match.status == 'between':
            row['deadline'] = _ms(match.deadline)
            row['ready'] = match.stage.get('ready', {})
        if match.status == 'sim':
            row['sim'] = bridge.read_sim(match.job_id)[0]
            if row['sim'] == 'running':
                row['sim_game'] = bridge.sim_game(match.job_id)
    return row


def state_for(t, player):
    now = timezone.now()
    entrants = list(t.entrants.select_related('player'))
    by_id = {e.id: e for e in entrants}
    online = presence.online(t.id)
    me = next((e for e in entrants if e.player_id == player.id and not e.player.is_bot), None)
    rounds, mine = [], None
    matches = Match.objects.filter(round__tournament=t).select_related('a__player', 'b__player').prefetch_related(
        Prefetch('games', MatchGame.objects.select_related('game').prefetch_related('game__players')))
    grouped = {}
    for match in matches:
        grouped.setdefault(match.round_id, []).append(match)
    for rnd in t.rounds.all():
        live_round = t.status == 'active' and rnd.number == t.current_round
        rows = []
        for match in grouped.get(rnd.id, []):
            row = _match_row(t, match, online, now, live_round)
            rows.append(row)
            side = service.side_of(match, me)
            if live_round and side:
                mine = {**row, 'side': side, 'opponent': match.b_id if side == 'a' else match.a_id,
                        'offer': '' if not match.draw_offer else 'mine' if match.draw_offer == side else 'theirs'}
                if match.status == 'between':
                    mine['chooser'] = match.stage['chooser'] == side
                    mine['choice'] = match.stage.get('choice', '')
                    mine['swapped'] = side in match.builds
                if match.status in ('playing', 'between'):
                    mine['rematch'] = service.decks_swapped(t, match)
        rounds.append({'number': rnd.number, 'finished': bool(rnd.finished_at), 'matches': rows})
    table = [{
        'entrant': row['id'], 'rank': row['rank'], 'tied': row['tied'], 'points': row['points'], 'wins': row['wins'],
        'losses': row['losses'], 'draws': row['draws'], 'byes': row['byes'], 'played': row['rounds'],
        'omw': _percent(row['omw']), 'gw': _percent(row['gw']), 'ogw': _percent(row['ogw']),
    } for row in service.standings(t)]
    draft = bridge.draft_event(t.draft_id)
    league = bridge.league_event(t.draft_id)
    if league and mine and mine['status'] == 'between':
        lost = mine['games'][-1]['winner'] if mine['games'] else ''
        mine['league'] = {'packs': bridge.league_packs(league, me)[0], 'fresh': lost in ('a', 'b') and lost != mine['side']}
    return {
        'now': _ms(now), 'version': t.version, 'id': str(t.id), 'name': t.name, 'status': t.status, 'best_of': t.best_of,
        'wins_needed': t.wins_needed, 'round': t.current_round, 'rounds_total': t.rounds_total, 'next_at': _ms(t.next_at),
        'ended_early': t.ended_early, 'created': _ms(t.created_at), 'finished': _ms(t.finished_at),
        'url': t.get_absolute_url(), 'draft_url': '/draft/%s/%s' % (t.draft_id, 'historico/' if t.status == 'finished' else '') if draft else '',
        'duel': hasattr(t, 'duel'),      # PRONTOS: duelo com decks dos mundiais
        'league': bool(league), 'draft_name': draft.name if draft else '', 'draft_id': str(draft.pk) if draft else '',
        'host': t.host.nickname if t.host else '', 'is_host': t.host_id == player.id,
        'can_take_host': bool(me) and t.status == 'active' and t.host_id != player.id and service.host_away(t, now),
        'me': me.id if me else None, 'dropped': bool(me and me.dropped), 'mine': mine,
        'entrants': {e.id: {
            'name': e.name, 'nickname': e.player.nickname, 'photo_url': e.player.photo_url, 'avatar_color': e.player.avatar_color,
            'bot': e.player.is_bot, 'slug': '' if e.player.is_bot else e.player.slug, 'dropped': e.dropped,
            'online': e.player.is_bot or str(e.player_id) in online, 'colors': _colors(e)} for e in by_id.values()},
        'rounds': rounds, 'standings': table,
        'log': [{'kind': entry.kind, 'text': entry.text, 'at': _ms(entry.at)} for entry in t.log.all()[:LOG_LINES]],
    }


def _colors(entrant):
    """As cores do deck so aparecem depois que o torneio acaba: antes, seriam informacao de graca.

    Cor com menos de 3 cartas (um toque, o custo extra de uma carta) nao diz como o deck joga: fica de fora.
    """
    if entrant.tournament.status != 'finished':
        return ''
    count = dict.fromkeys('WUBRG', 0)
    for row in entrant.deck.cards.select_related('card'):
        if 'Land' not in (row.card.type_line or ''):
            for color in row.card.colors or '':
                if color in count:
                    count[color] += row.quantity
    return ''.join(color for color, total in count.items() if total >= 3) or entrant.deck.color_identity
