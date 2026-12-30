"""O mini torneio: rodadas, partidas, prazos e as acoes de quem joga e de quem comanda.

Tudo o que muda passa por aqui, dentro de uma transacao que ja comeca com a vez de gravar
(o banco usa BEGIN IMMEDIATE): dois cliques, dois fins de partida ou o clique e o relogio ao
mesmo tempo entram um de cada vez, e o segundo ja encontra o que o primeiro gravou.

    create_from_draft(event)            cria (ou devolve) o torneio do draft e abre a rodada 1
    sync(id)                            olha o torneio e faz andar o que estiver pronto; repetir nao muda nada
    act(id, perfil, acao, dados)        as acoes da tela
    standings(tournament)               classificacao com os desempates oficiais
    pairings(players, history, rng)     emparelhamento (funcao pura, em torneio/suico.py)

Um confronto anda assim: 'playing' (jogo na mesa) -> 'between' (troca com o sideboard) -> 'playing'
... -> 'done'. Entre dois bots: 'sim' -> 'done'. Quando todos terminam, corre um intervalo curto
(correcoes do anfitriao) e a rodada seguinte abre sozinha.
"""
import logging
import random
from datetime import datetime, timedelta

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from . import bridge, live, presence, suico
from .models import Entrant, LogEntry, Match, MatchGame, Round, Tournament
from .suico import pairings  # noqa: F401  (contrato)

log = logging.getLogger('torneio')

ROUND_PAUSE = 45           # intervalo entre rodadas, e antes da classificacao final
BETWEEN_SECONDS = 300      # troca com o sideboard
AWAY_SECONDS = 60          # sem conexao por esse tempo: o adversario ja pode avisar que ele sumiu
ABSENCE_SECONDS = 300      # prazo para voltar depois do aviso
AUTO_ABSENCE = 900         # quem segura a rodada e nao aparece recebe o aviso sozinho
HOST_AWAY = 300            # anfitriao sumido: outro participante pode assumir
SIM_PATIENCE = 240         # sem trabalhador de pe: espera isto antes de sortear a partida entre bots
SIM_AFTER_HUMANS = 45      # nunca antes disso depois de a ultima mesa com gente terminar
IDLE_DAYS = 7              # sem ninguem por aqui esse tempo: encerra com a classificacao do momento
OTHER = {'a': 'b', 'b': 'a'}
SEATS = ('a', 'b')


class TournamentError(ValueError):
    """A acao nao vale; a mensagem e para quem clicou."""


# --------------------------------------------------------------------------------------
# Criar
# --------------------------------------------------------------------------------------

def create_from_draft(event):
    """Cria o torneio dos jogadores do draft (bots inclusive) e abre a primeira rodada.

    Chamar de novo para o mesmo draft devolve o torneio que ja existe."""
    with transaction.atomic():
        old = Tournament.objects.filter(draft_id=event.id).first()
        if old is not None:
            return old
        from draft.models import DraftSeat
        from draft import surprises
        seats = list(DraftSeat.objects.filter(event=event).select_related('player', 'deck').order_by('position'))
        t = create(event.name, event.host, surprises.decks_for(event, seats),
                      best_of=event.best_of, draft_id=event.id, rounds=event.config.get('rounds'), swap_decider=surprises.drawn(event, surprises.REMATCH))
        for told in surprises.story(event, seats):
            if told['key'] == surprises.SWAP:
                _note(t, 'surprise', '%s: %s' % (told['label'], told['text']))
        return t


def create(name, host, entries, *, best_of=3, draft_id=None, seed=None, rounds=None, swap_decider=False):
    """entries: [(PlayerProfile, Deck)] na ordem dos lugares. rounds: 'one' (uma so), 'all' (todos contra todos) ou o suico."""
    entries = list(entries)
    if not 2 <= len(entries) <= 8:
        raise TournamentError('O torneio é para 2 a 8 jogadores.')
    if best_of not in (1, 3):
        raise TournamentError('O confronto é em melhor de 1 ou melhor de 3.')
    for player, deck in entries:
        if deck is None or not deck.is_valid:
            raise TournamentError('O deck de %s ainda não está pronto.' % player.nickname)
    people = [player.pk for player, _ in entries if not player.is_bot]
    if len(set(people)) != len(people):
        raise TournamentError('A mesma pessoa está duas vezes no torneio.')
    with transaction.atomic():
        t = Tournament.objects.create(
            name=(name or 'Torneio')[:100], host=host, draft_id=draft_id, best_of=best_of, swap_decider=swap_decider and best_of == 3,
            rounds_total={'one': 1, 'all': suico.full_rounds(len(entries))}.get(rounds, suico.rounds_for(len(entries))),
            seed=seed if seed is not None else random.SystemRandom().randrange(1, 2 ** 31))
        total, used = {}, {}
        for player, _ in entries:
            total[player.nickname] = total.get(player.nickname, 0) + 1
        now = timezone.now()
        for position, (player, deck) in enumerate(entries):
            label = player.nickname
            if total[label] > 1:      # o mesmo bot em dois lugares: "Bot Bom (1)", "Bot Bom (2)"
                used[label] = used.get(label, 0) + 1
                label = '%s (%d)' % (label, used[label])
            Entrant.objects.create(tournament=t, player=player, name=label[:40], deck=deck,
                                   position=position, last_seen=now)
        _note(t, 'start', 'Torneio começou com %d jogadores: %s, %s.' % (
            len(entries), '1 rodada' if t.rounds_total == 1 else '%d rodadas' % t.rounds_total,
            'melhor de 3' if best_of == 3 else 'melhor de 1'))
        _open_round(t, now)
        _bump(t)
    from . import clock
    transaction.on_commit(clock.poke)
    return t


# --------------------------------------------------------------------------------------
# Ler
# --------------------------------------------------------------------------------------

def history(tournament):
    """Confrontos encerrados, no formato de torneio/suico.py (ids dos participantes)."""
    return [{'a': m.a_id, 'b': m.b_id, 'winner': m.winner, 'a_wins': m.a_wins, 'b_wins': m.b_wins, 'draws': m.draws}
            for m in Match.objects.filter(round__tournament=tournament, status='done')]


def standings(tournament):
    """Classificacao: linhas de suico.standings com o 'entrant' junto."""
    entrants = {e.id: e for e in tournament.entrants.select_related('player')}
    rows = suico.standings(sorted(entrants, key=lambda pk: entrants[pk].position), history(tournament))
    for row in rows:
        row['entrant'] = entrants[row['id']]
        row['position'], row['place'] = row['entrant'].position, row['rank']      # nomes que a pagina do draft le
    return rows


def current_round(t):
    return t.rounds.filter(number=t.current_round).first()


def side_of(match, entrant):
    if entrant is None:
        return ''
    return 'a' if match.a_id == entrant.id else 'b' if match.b_id == entrant.id else ''


def _entrant(match, side):
    return match.a if side == 'a' else match.b


def _people(match):
    """Lados com gente (nao bot, nao folga)."""
    return [s for s in SEATS if _entrant(match, s) is not None and not _entrant(match, s).player.is_bot]


def last_game(match):
    return match.games.select_related('game').order_by('-number').first()


def is_here(entrant, online, game_id=None, side=None):
    """O participante esta com o torneio ou com a mesa dele aberta?"""
    if entrant.player.is_bot or str(entrant.player_id) in online:
        return True
    return bool(game_id) and presence.at_table(game_id, SEATS.index(side))


def away_seconds(match, side, online, now):
    """Segundos de ausencia (0 = presente)."""
    entrant = _entrant(match, side)
    last = last_game(match)
    if is_here(entrant, online, last.game_id if last else None, side):
        return 0
    return max(0.001, (now - presence.away_since(entrant)).total_seconds())


# --------------------------------------------------------------------------------------
# Andar
# --------------------------------------------------------------------------------------

def sync(tournament_id, now=None):
    """Faz andar tudo o que ja pode andar. Devolve True se algo mudou."""
    now = now or timezone.now()
    with transaction.atomic():
        t = Tournament.objects.filter(id=tournament_id, status='active').first()
        if t is None:
            return False
        changed = _advance(t, now)
        if changed:
            _bump(t)
    return changed


def fingerprint(tournament_id):
    """O que, mudando por fora do torneio, pede uma conferencia (barato: so leitura)."""
    rows = MatchGame.objects.filter(
        match__round__tournament_id=tournament_id, match__status__in=('playing', 'between'),
    ).values_list('match_id', 'number', 'game_id', 'game__status')
    jobs = [(job, bridge.read_sim(job)[0]) for job in Match.objects.filter(
        round__tournament_id=tournament_id, status='sim').values_list('job_id', flat=True)]
    return repr((sorted(map(str, rows)), sorted(jobs), sorted(presence.online(tournament_id))))


def overdue(tournament_id, now=None):
    """Algum prazo marcado ja venceu?"""
    now = now or timezone.now()
    if Tournament.objects.filter(id=tournament_id, next_at__lte=now).exists():
        return True
    for deadline, absence in Match.objects.filter(round__tournament_id=tournament_id).exclude(
            status='done').values_list('deadline', 'absence'):
        if deadline and deadline <= now:
            return True
        if absence and datetime.fromisoformat(absence['until']) <= now:
            return True
    return False


def _bump(t):
    t.version += 1
    t.save(update_fields=['version'])
    transaction.on_commit(lambda: live.changed(t.id))


def _note(t, kind, text, by=None, **data):
    LogEntry.objects.create(tournament=t, kind=kind, text=text[:300], by=by, data=data)


def _with_people(queryset):
    return queryset.select_related('round', 'a__player', 'b__player', 'a__deck', 'b__deck')


def _advance(t, now):
    if t.status != 'active':
        return False
    rnd = current_round(t)
    if rnd is None:
        _open_round(t, now)
        return True
    _keep_seen(t, now)
    matches = list(_with_people(rnd.matches))
    online = presence.online(t.id)
    changed = False
    for match in matches:
        if match.status != 'done':
            changed |= _advance_match(t, rnd, match, matches, online, now)
    if any(m.status != 'done' for m in matches):
        if t.entrants.filter(player__is_bot=False, last_seen__gte=now - timedelta(days=IDLE_DAYS)).exists():
            return changed
        _note(t, 'finish', 'Torneio encerrado: ninguém apareceu por %d dias.' % IDLE_DAYS)
        _finish(t, now, early=True)
        return True
    if rnd.finished_at is None:
        rnd.finished_at = now
        rnd.save(update_fields=['finished_at'])
        t.next_at = now + timedelta(seconds=ROUND_PAUSE)
        t.save(update_fields=['next_at'])
        return True
    if t.next_at is None or now >= t.next_at:
        _open_round(t, now)
        return True
    return changed


def _keep_seen(t, now):
    """Grava, no maximo uma vez por minuto, que quem esta aqui esta aqui. Nao conta como mudanca."""
    here = presence.online(t.id)
    if here:
        t.entrants.filter(player_id__in=here).filter(
            Q(last_seen__isnull=True) | Q(last_seen__lt=now - timedelta(seconds=60))).update(last_seen=now)


def _open_round(t, now):
    """Abre a rodada seguinte, ou encerra o torneio se nao ha mais o que jogar."""
    active = list(t.entrants.filter(dropped=False).select_related('player', 'deck'))
    t.next_at = None
    if t.current_round >= t.rounds_total or len(active) < 2:
        _finish(t, now, early=t.current_round < t.rounds_total)
        return
    t.current_round += 1
    t.save(update_fields=['current_round', 'next_at'])
    rnd = Round.objects.create(tournament=t, number=t.current_round, started_at=now)
    rng = random.Random('%s:%s' % (t.seed, rnd.number))
    by_id = {e.id: e for e in active}
    everyone = list(t.entrants.order_by('position').values_list('id', flat=True))
    if t.rounds_total > suico.rounds_for(len(everyone)):          # todos contra todos: a tabela ja nasce pronta
        pairs = suico.circle(everyone, rnd.number, random.Random(t.seed), playing=set(by_id))
    else:
        pairs = pairings([e.id for e in active], history(t), rng)
    for table, (a, b) in enumerate(pairs, 1):
        a, b = by_id[a], by_id.get(b)
        match = Match(round=rnd, table=table, a=a, b=b, started_at=now)
        if b is None:
            match.a_wins = t.wins_needed
            match.status, match.winner, match.how, match.finished_at = 'done', 'a', 'bye', now
            match.save()
        elif a.player.is_bot and b.player.is_bot:
            match.status = 'sim'
            match.save()
            _ask_sim(t, match, rng)
        else:
            league = rnd.number > 1 and bridge.league_event(t.draft_id) is not None
            if league:
                _keep_builds(t, match, now, rng)
            match.save()
            if not league:
                _open_game(t, rnd, match, 1, rng.choice(SEATS))
    _note(t, 'round', 'Rodada %d de %d começou.' % (rnd.number, t.rounds_total))


def _keep_builds(t, match, now, rng):
    """Liga: o deck do ultimo confronto continua valendo, e da para mexer nele antes do primeiro jogo."""
    for side in SEATS:
        entrant = _entrant(match, side)
        before = Match.objects.filter(round__tournament=t).filter(Q(a=entrant) | Q(b=entrant)).exclude(b=None).order_by('-round__number').first()
        saved = before and before.builds.get(side_of(before, entrant))
        if saved:
            match.builds = {**match.builds, side: saved}
    chooser = rng.choice(SEATS)
    match.status, match.deadline = 'between', now + timedelta(seconds=BETWEEN_SECONDS)
    bots = {side: _entrant(match, side).player.is_bot for side in SEATS}
    match.stage = {'next': 1, 'chooser': chooser, 'choice': 'play' if bots[chooser] else '', 'ready': bots}


def _league_pack(t, match, winner):
    """Liga: quem perdeu a partida abre mais um pacote; as cartas vao para a reserva do deck. O bot remonta o dele."""
    event = bridge.league_event(t.draft_id) if winner in SEATS else None
    if event is None:
        return
    from decks.models import DeckCard
    side = OTHER[winner]
    entrant = _entrant(match, side)
    try:
        with transaction.atomic():
            cards = bridge.league_pack(event, entrant)
            if not cards:
                return
            for card in dict.fromkeys(cards):
                row, made = DeckCard.all_boards.get_or_create(deck=entrant.deck, card=card, board=DeckCard.SIDEBOARD, defaults={'quantity': cards.count(card)})
                if not made:
                    row.quantity += cards.count(card)
                    row.save(update_fields=['quantity'])
            if entrant.player.is_bot:
                main, basics = bridge.league_build(event, entrant)
                match.builds = {**match.builds, side: _clean_build(entrant.deck, {'main': main, 'basics': basics})}
    except Exception:                 # sem pacote o torneio segue
        log.exception('o pacote da derrota nao abriu no confronto %s', match.id)
        return
    _note(t, 'pack', '%s perdeu o jogo e abriu mais um pacote.' % entrant.name)


def _finish(t, now, early=False):
    for match in _with_people(Match.objects.filter(round__tournament=t).exclude(status='done')):
        match.a_wins = match.b_wins = match.draws = 0
        _end_match(t, match, 'void', 'void', now, 'Torneio encerrado')
    for row in standings(t):
        Entrant.objects.filter(pk=row['id']).update(final_rank=row['rank'])
    t.rounds.filter(finished_at__isnull=True).update(finished_at=now)
    t.status, t.next_at, t.finished_at, t.ended_early = 'finished', None, now, early
    t.draft_told = t.draft_id is None
    t.save()
    champions = [e.name for e in t.entrants.filter(final_rank=1)]
    _note(t, 'finish', 'Torneio encerrado. %s: %s.' % (
        'Campeão' if len(champions) == 1 else 'Empatados em primeiro', ', '.join(champions)))
    transaction.on_commit(lambda: tell_draft(t.id))


def tell_draft(tournament_id):
    """O draft fica sabendo do fim uma vez; se o aviso falhar, o relogio repete."""
    t = Tournament.objects.filter(id=tournament_id, status='finished', draft_told=False).first()
    if t is not None and bridge.tell_draft(t.draft_id):
        Tournament.objects.filter(id=t.id).update(draft_told=True)


# ---------- Um confronto ----------

def _advance_match(t, rnd, match, matches, online, now):
    if match.status == 'sim':
        return _advance_sim(t, match, matches, now)
    changed = False
    if match.status == 'playing':
        last = last_game(match)
        if last is None or (last.game_id is None and not last.winner):
            # A mesa foi apagada (ou nao chegou a abrir): abre outra para o mesmo jogo
            number, first = (last.number, last.first) if last else (1, 'a')
            changed = _open_game(t, rnd, match, number, first)
            if changed:
                _note(t, 'reopen', 'A mesa %d tinha sumido no jogo %d: abrimos outra.' % (match.table, number))
        elif not last.winner:
            result = _result_of(last.game)
            if result:
                last.winner, last.turns = result, last.game.turn_number
                last.save(update_fields=['winner', 'turns'])
                _count(match)
                _after_game(t, match, last, now)
                return True
    elif match.status == 'between':
        ready = match.stage.get('ready', {})
        if all(ready.get(s) for s in SEATS) or (match.deadline and now >= match.deadline):
            _next_game(t, rnd, match)
            return True
    return _advance_absence(t, match, matches, online, now) or changed


def _result_of(game):
    """'a', 'b' ou 'draw' quando o resultado ja vale de vez; '' enquanto ele ainda pode ser desfeito."""
    from game.limited import sealed
    if game is None or game.status != 'finished' or not sealed(game):
        return ''
    return SEATS[game.winner.seat_position] if game.winner_id else 'draw'


def _count(match):
    results = list(match.games.exclude(winner='').values_list('winner', flat=True))
    match.a_wins, match.b_wins, match.draws = results.count('a'), results.count('b'), results.count('draw')


def _leader(match):
    return 'a' if match.a_wins > match.b_wins else 'b' if match.b_wins > match.a_wins else 'draw'


def _after_game(t, match, last, now):
    played = match.a_wins + match.b_wins + match.draws
    over = max(match.a_wins, match.b_wins) >= t.wins_needed or played >= t.best_of + 2
    if not over or t.current_round < t.rounds_total:          # so vale abrir se ainda ha jogo pela frente
        _league_pack(t, match, last.winner)
    if over:
        _end_match(t, match, _leader(match), 'played', now)
        return
    # Quem perdeu escolhe; no empate, escolhe quem comecou o jogo empatado
    chooser = OTHER.get(last.winner) or last.first
    bots = {s: _entrant(match, s).player.is_bot for s in SEATS}
    match.status = 'between'
    match.stage = {'next': last.number + 1, 'chooser': chooser, 'choice': 'play' if bots[chooser] else '',
                   'ready': bots}
    match.deadline = now + timedelta(seconds=BETWEEN_SECONDS)
    match.draw_offer = ''
    match.save()
    if decks_swapped(t, match):
        _note(t, 'surprise', 'Revanche trocada: %s e %s empataram em 1 a 1 e decidem com o deck do outro.' % (match.a.name, match.b.name))


def _next_game(t, rnd, match):
    stage = match.stage
    chooser = stage['chooser']
    first = OTHER[chooser] if stage.get('choice') == 'draw' else chooser
    match.status, match.stage, match.deadline = 'playing', {}, None
    match.save()
    _open_game(t, rnd, match, stage['next'], first)


def _open_game(t, rnd, match, number, first):
    """Abre a mesa do jogo. Se nao der (erro nosso), o confronto fica esperando e o relogio tenta de novo."""
    row, _ = MatchGame.objects.get_or_create(match=match, number=number, defaults={'first': first})
    swapped = decks_swapped(t, match)
    try:
        with transaction.atomic():
            row.game = bridge.open_game(
                [(match.a.player, _deck_for(match, OTHER['a'] if swapped else 'a')), (match.b.player, _deck_for(match, OTHER['b'] if swapped else 'b'))],
                best_of=t.best_of, number=number, first=SEATS.index(first),
                source={'tournament': str(t.id), 'match': match.id, 'round': rnd.number, 'table': match.table,
                        'title': t.name, 'score': [match.a_wins, match.b_wins], 'url': t.get_absolute_url()})
            row.first = first
            row.save()
        return True
    except Exception:
        log.exception('nao consegui abrir o jogo %s do confronto %s', number, match.id)
        return False


def _end_match(t, match, winner, how, now, text=''):
    """Fecha o confronto e, se havia jogo na mesa, a mesa tambem."""
    match.status, match.winner, match.how, match.finished_at = 'done', winner, how, now
    match.stage, match.deadline, match.absence, match.draw_offer = {}, None, {}, ''
    match.save()
    if match.job_id and how != 'sim':
        bridge.cancel_sim(match.job_id)
    last = last_game(match)
    if last and last.game and not last.winner and last.game.status != 'finished':
        seat = SEATS.index(winner) if winner in SEATS else None
        bridge.close_game(last.game, seat, how, text or 'O torneio encerrou este confronto')


# ---------- Ausencia ----------

def _advance_absence(t, match, matches, online, now):
    if match.absence:
        gone = [s for s in match.absence['seats'] if away_seconds(match, s, online, now)]
        if gone != match.absence['seats']:
            for side in match.absence['seats']:
                if side not in gone:
                    _note(t, 'back', '%s voltou a tempo.' % _entrant(match, side).name)
            match.absence = {**match.absence, 'seats': gone} if gone else {}
            match.save(update_fields=['absence'])
            return True
        if now >= datetime.fromisoformat(match.absence['until']) and _settled_boot(now):
            _lose_by_absence(t, match, gone, now)
            return True
        return False
    if any(m.status != 'done' for m in matches if m.pk != match.pk):
        return False
    # So avisa sozinho quem segura a rodada enquanto ha gente de verdade esperando
    gone = [s for s in _people(match) if away_seconds(match, s, online, now) >= AUTO_ABSENCE]
    if gone and now >= match.started_at + timedelta(seconds=AUTO_ABSENCE) and t.entrants.filter(
            dropped=False, player_id__in=online).exclude(id__in=[_entrant(match, s).id for s in gone]).exists():
        _start_absence(t, match, gone, now, None)
        return True
    return False


def _settled_boot(now):
    """O servidor acabou de voltar: ninguem perde por ausencia antes de ter tempo de reconectar."""
    return (now - presence.BOOT).total_seconds() >= 2 * AWAY_SECONDS


def _start_absence(t, match, sides, now, by):
    match.absence = {'seats': sides, 'by': by.nickname if by else '',
                     'until': (now + timedelta(seconds=ABSENCE_SECONDS)).isoformat()}
    match.save(update_fields=['absence'])
    names = ' e '.join(_entrant(match, s).name for s in sides)
    _note(t, 'absence', '%s %s fora do ar: %d minutos para voltar, ou perde o confronto.' % (
        names, 'está' if len(sides) == 1 else 'estão', ABSENCE_SECONDS // 60), by=by)


def _lose_by_absence(t, match, sides, now, by=None):
    names = ' e '.join(_entrant(match, s).name for s in sides)
    if len(sides) == 2:
        winner = 'none'
        match.a_wins = match.b_wins = match.draws = 0
    else:
        winner = OTHER[sides[0]]
        _give_wins(t, match, winner)
    _note(t, 'absence', '%s %s o confronto por ausência%s.' % (
        names, 'perdeu' if len(sides) == 1 else 'perderam', ', por decisão de %s' % by.nickname if by else ''), by=by)
    _end_match(t, match, winner, 'absence', now, '%s: derrota por ausência' % names)
    for side in sides:
        entrant = _entrant(match, side)
        missed = Match.objects.filter(round__tournament=t, how='absence').filter(
            Q(a=entrant, winner__in=('b', 'none')) | Q(b=entrant, winner__in=('a', 'none'))).count()
        if missed >= 2:      # faltou duas vezes: nao faz mais ninguem esperar
            _mark_dropped(t, entrant, 'absence')
            _note(t, 'drop', '%s faltou duas vezes e saiu do torneio.' % entrant.name)


def _give_wins(t, match, side):
    """Vitoria sem jogar o resto: o vencedor completa as vitorias que faltavam."""
    if side == 'a':
        match.a_wins = t.wins_needed
    else:
        match.b_wins = t.wins_needed


def _mark_dropped(t, entrant, reason):
    Entrant.objects.filter(pk=entrant.pk).update(dropped=True, dropped_round=t.current_round, drop_reason=reason)
    entrant.dropped = True


# ---------- Bots contra bots ----------

def _ask_sim(t, match, rng):
    match.job_id = bridge.enqueue_sim({
        'tournament': str(t.id), 'match': match.id, 'best_of': t.best_of, 'first': rng.randrange(2),
        'decks': [str(match.a.deck_id), str(match.b.deck_id)],
        'levels': [match.a.player.bot_level or 'medio', match.b.player.bot_level or 'medio'],
        'seed': rng.randrange(1, 2 ** 31)})
    match.save(update_fields=['job_id'])


def _advance_sim(t, match, matches, now):
    status, result = bridge.read_sim(match.job_id)
    if status == 'done':
        games = _read_games(t, result)
        if games is not None:
            _record_bots(t, match, games, 'sim', now)
            return True
        log.error('resultado estranho da partida entre bots %s: %r', match.id, result)
        status = 'failed'
    # Enquanto ha gente jogando nao ha pressa: o sorteio so entra se a rodada estiver parada por isso
    others = [m for m in matches if m.status != 'sim']
    if any(m.status != 'done' for m in others):
        return False
    waited = (now - match.started_at).total_seconds()
    calm = min(((now - m.finished_at).total_seconds() for m in others
                if m.how not in ('bye', 'sim', 'random') and m.finished_at), default=waited)
    if status in ('running', 'busy'):      # a fila anda: por mais lento que seja, o jogo de verdade vale mais
        return False
    if waited < (0 if status == 'failed' else SIM_PATIENCE) or (status != 'failed' and calm < SIM_AFTER_HUMANS):
        return False
    _record_bots(t, match, _draw_games(t, match), 'random', now)
    return True


def _read_games(t, result):
    """Confere o que o trabalhador devolveu. None se nao der para confiar."""
    try:
        games = [(g['winner'], int(g.get('turns') or 0)) for g in result['games']]
    except (TypeError, KeyError, ValueError, AttributeError):
        return None
    if not games or len(games) > t.best_of + 2 or any(w not in (0, 1, None) or isinstance(w, bool) for w, _ in games):
        return None
    if max(sum(1 for w, _ in games if w == s) for s in (0, 1)) > t.wins_needed:
        return None
    return games


def _draw_games(t, match):
    """Reserva: jogos sorteados, com mais chance para o deck mais forte (e o bot de nivel melhor)."""
    from .forca import chance
    rng = random.Random('%s:%s:sorteio' % (t.seed, match.id))
    p, wins, games = chance(match.a, match.b), [0, 0], []
    while max(wins) < t.wins_needed:
        won = 0 if rng.random() < p else 1
        wins[won] += 1
        games.append((won, None))
    return games


def _record_bots(t, match, games, how, now):
    match.games.all().delete()
    MatchGame.objects.bulk_create([
        MatchGame(match=match, number=n, winner='draw' if w is None else SEATS[w], turns=turns or None)
        for n, (w, turns) in enumerate(games, 1)])
    _count(match)
    _end_match(t, match, _leader(match), how, now)


# --------------------------------------------------------------------------------------
# Sideboard
# --------------------------------------------------------------------------------------

BASICS = {'W': 'Plains', 'U': 'Island', 'B': 'Swamp', 'R': 'Mountain', 'G': 'Forest'}
COLOR_OF = {name: color for color, name in BASICS.items()}
MAX_BASICS = 40


def _least(deck):
    """Cartas no minimo: 40 no draft, 60 nos decks dos mundiais."""
    return 60 if getattr(deck, 'ready', None) is not None else 40


def _most_basics(deck):
    """No draft terreno basico e de graca; deck pronto so tem os que vieram nele."""
    if getattr(deck, 'ready', None) is None:
        return dict.fromkeys(BASICS, MAX_BASICS)
    have = dict.fromkeys(BASICS, 0)
    for row in deck.all_cards.select_related('card'):
        if row.card.name in COLOR_OF:
            have[COLOR_OF[row.card.name]] += row.quantity
    return have


def _pool(deck):
    """{id da carta: (Card, copias)} de tudo o que o jogador draftou, fora os terrenos basicos."""
    pool = {}
    for row in deck.all_cards.select_related('card'):
        if row.card.name not in COLOR_OF:
            card, count = pool.get(row.card_id, (row.card, 0))
            pool[row.card_id] = (card, count + row.quantity)
    return pool


def _basic_cards(deck):
    """{cor: Card}: a impressao de cada basico que o deck ja usa, senao a principal do catalogo."""
    from cards.models import Card
    found = {COLOR_OF[row.card.name]: row.card for row in deck.all_cards.select_related('card') if row.card.name in COLOR_OF}
    for color, name in BASICS.items():
        if color not in found:
            card = Card.objects.filter(name=name).order_by('-is_primary', 'is_variant', '-id').first()
            if card is not None:
                found[color] = card
    return found


def _registered(deck):
    """A lista registrada: ({id: qtd} no principal sem basicos, {cor: qtd} de basicos)."""
    main, basics = {}, dict.fromkeys(BASICS, 0)
    for row in deck.cards.select_related('card'):
        if row.card.name in COLOR_OF:
            basics[COLOR_OF[row.card.name]] += row.quantity
        else:
            main[str(row.card_id)] = row.quantity
    return main, basics


def _build_of(match, side):
    saved = match.builds.get(side)
    return (saved['main'], saved['basics']) if saved else _registered(_entrant(match, side).deck)


def decks_swapped(t, match):
    """Revanche trocada: 1 a 1 num confronto com gente. Quem abre a mesa de novo chega sempre a mesma resposta."""
    return t.swap_decider and match.a_wins == match.b_wins == t.wins_needed - 1 and bool(_people(match))


def _deck_for(match, side):
    """Deck do proximo jogo: o registrado ou, se houve troca, uma copia com a lista nova."""
    entrant = _entrant(match, side)
    saved = match.builds.get(side)
    if not saved:
        return entrant.deck
    from decks.models import Deck
    if saved.get('deck'):
        copy = Deck.objects.filter(pk=saved['deck']).first()
        if copy is not None:
            return copy
    pool, basics = _pool(entrant.deck), _basic_cards(entrant.deck)
    main = [(pool[int(pk)][0], n) for pk, n in saved['main'].items() if n]
    main += [(basics[color], n) for color, n in saved['basics'].items() if n]
    side_cards = [(card, count - saved['main'].get(str(pk), 0)) for pk, (card, count) in pool.items()
                  if count > saved['main'].get(str(pk), 0)]
    copy = bridge.save_deck_copy(entrant.player, '%s (com trocas)' % entrant.deck.name[:80], main, side_cards)
    match.builds = {**match.builds, side: {**saved, 'deck': str(copy.pk)}}
    match.save(update_fields=['builds'])
    return copy


def _whole(value, limit):
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= limit:
        raise TournamentError('Quantidade de cartas inválida.')
    return value


def _clean_build(deck, data):
    pool = _pool(deck)
    sent, lands = data.get('main'), data.get('basics')
    if not isinstance(sent, dict) or not isinstance(lands, dict) or len(sent) > 400:
        raise TournamentError('Lista inválida.')
    main = {}
    for pk, count in sent.items():
        if not str(pk).isdecimal() or int(pk) not in pool:
            raise TournamentError('Há uma carta na lista que não é do seu deck.')
        count = _whole(count, pool[int(pk)][1])
        if count:
            main[str(int(pk))] = count
    have = _basic_cards(deck)
    most = _most_basics(deck)
    basics = {color: _whole(lands.get(color, 0), most[color]) for color in BASICS}
    if any(n and color not in have for color, n in basics.items()):
        raise TournamentError('Esse terreno básico não está no catálogo.')
    total = sum(main.values()) + sum(basics.values())
    least = _least(deck)
    if total < least:
        raise TournamentError('O deck precisa de pelo menos %d cartas: agora tem %d.' % (least, total))
    return {'main': main, 'basics': basics}


def sideboard_for(t, player):
    """As duas listas de quem pede, e so dele. None se ele nao esta entre jogos."""
    entrant = t.entrants.filter(player=player, player__is_bot=False).first()
    rnd = current_round(t)
    match = _with_people(rnd.matches.filter(Q(a=entrant) | Q(b=entrant))).first() if rnd and entrant else None
    if match is None or match.status != 'between':
        return None
    side = side_of(match, entrant)
    swapped = decks_swapped(t, match)          # so para olhar: e o deck do outro, como ele deixou
    side = OTHER[side] if swapped else side
    deck = _entrant(match, side).deck
    main, basics = _build_of(match, side)
    first_main, first_basics = _registered(deck)
    cards = [{'id': pk, 'name': card.name, 'cost': card.mana_cost or '', 'cmc': card.cmc, 'type': card.type_line or '',
              'image': card.image_normal or '', 'count': count,
              'main': main.get(str(pk), 0), 'original': first_main.get(str(pk), 0)}
             for pk, (card, count) in _pool(deck).items()]
    event = bridge.league_event(t.draft_id)
    packs, fresh = bridge.league_packs(event, entrant) if event and not swapped else (0, set())
    for card in cards:
        card['fresh'] = card['id'] in fresh
    cards.sort(key=lambda c: ('Land' in c['type'], c['cmc'], c['name']))
    if swapped:
        cards = [{**card, 'count': card['main']} for card in cards if card['main']]
    return {'match': match.id, 'next': match.stage.get('next'), 'swapped': swapped, 'cards': cards, 'basics': basics,
            'original_basics': first_basics, 'least': _least(deck), 'most': _most_basics(deck),
            'league': event is not None, 'packs': packs}


# --------------------------------------------------------------------------------------
# Acoes
# --------------------------------------------------------------------------------------

def act(tournament_id, player, action, data=None):
    """Uma acao da tela. Devolve {'ok': True} ou {'ok': False, 'error': texto}."""
    data = data if isinstance(data, dict) else {}
    handler = ACTIONS.get(action) if isinstance(action, str) else None
    if handler is None:
        return {'ok': False, 'error': 'Ação desconhecida.'}
    now = timezone.now()
    try:
        with transaction.atomic():
            t = Tournament.objects.filter(id=tournament_id).first()
            if t is None:
                raise TournamentError('Este torneio não existe mais.')
            if t.status != 'active':
                raise TournamentError('Este torneio já acabou.')
            me = t.entrants.filter(player=player, player__is_bot=False).select_related('player').first()
            handler(t, player, me, data, now)
            _advance(t, now)
            _bump(t)
        return {'ok': True}
    except TournamentError as problem:
        return {'ok': False, 'error': str(problem)}


def _need_host(t, player):
    if t.host_id != player.id:
        raise TournamentError('Só o anfitrião pode fazer isso.')


def _my_match(t, me, data):
    """O confronto de quem clicou, conferido contra o que a tela dele mostrava (clique atrasado nao vale)."""
    match = me and _with_people(current_round(t).matches.filter(Q(a=me) | Q(b=me))).first()
    if not match:
        raise TournamentError('Você não tem confronto nesta rodada.')
    if data.get('match') != match.id:
        raise TournamentError('A rodada mudou enquanto você clicava. Confira a tela.')
    if match.status == 'done':
        raise TournamentError('Este confronto já terminou.')
    return match, side_of(match, me)


def _host_match(t, data):
    pk = data.get('match')
    match = _with_people(Match.objects.filter(round__tournament=t, pk=pk)).first() if type(pk) is int else None
    if match is None:
        raise TournamentError('Confronto não encontrado.')
    if match.round.number != t.current_round:
        raise TournamentError('A rodada seguinte já começou: esse resultado não pode mais mudar.')
    if match.b_id is None:
        raise TournamentError('A folga não tem resultado para mudar.')
    return match


def _between(t, me, data):
    match, side = _my_match(t, me, data)
    if match.status != 'between' or data.get('next') != match.stage.get('next'):
        raise TournamentError('O próximo jogo já começou.')
    return match, side


def _do_choice(t, player, me, data, now):
    match, side = _between(t, me, data)
    if match.stage['chooser'] != side:
        raise TournamentError('Quem escolhe é o seu adversário.')
    if data.get('choice') not in ('play', 'draw'):
        raise TournamentError('Escolha começar ou deixar o adversário começar.')
    match.stage = {**match.stage, 'choice': data['choice']}
    match.save(update_fields=['stage'])


def _store_build(match, side, data):
    build = _clean_build(_entrant(match, side).deck, data)
    if (build['main'], build['basics']) != _build_of(match, side):
        match.builds = {**match.builds, side: build}


def _do_build(t, player, me, data, now):
    match, side = _between(t, me, data)
    if decks_swapped(t, match):
        raise TournamentError('Na revanche trocada ninguém mexe nos decks.')
    _store_build(match, side, data)
    match.stage = {**match.stage, 'ready': {**match.stage['ready'], side: False}}
    match.save(update_fields=['builds', 'stage'])


def _do_ready(t, player, me, data, now):
    match, side = _between(t, me, data)
    if 'main' in data and not decks_swapped(t, match):
        _store_build(match, side, data)
    ready = data.get('ready', True) is not False
    stage = {**match.stage, 'ready': {**match.stage['ready'], side: ready}}
    if ready and stage['chooser'] == side and not stage.get('choice'):
        stage['choice'] = 'play'
    match.stage = stage
    match.save(update_fields=['builds', 'stage'])


def _do_offer_draw(t, player, me, data, now):
    match, side = _my_match(t, me, data)
    if _entrant(match, OTHER[side]).player.is_bot:
        raise TournamentError('O bot não combina empate.')
    if data.get('offer') is False:        # retira a propria oferta ou recusa a do outro
        match.draw_offer = ''
    elif match.draw_offer == OTHER[side]:
        _note(t, 'agreed', '%s e %s combinaram empate no confronto.' % (match.a.name, match.b.name), by=player)
        _end_match(t, match, 'draw', 'agreed', now, 'Empate combinado no confronto')
        return
    else:
        match.draw_offer = side
    match.save(update_fields=['draw_offer'])


def _do_absent(t, player, me, data, now):
    """O adversario avisa que o outro sumiu: comeca a contagem."""
    match, side = _my_match(t, me, data)
    other = OTHER[side]
    if other not in _people(match):
        raise TournamentError('O seu adversário é um bot: ele está sempre aqui.')
    if match.absence:
        return
    away = away_seconds(match, other, presence.online(t.id), now)
    if not away:
        raise TournamentError('%s está com o torneio aberto.' % _entrant(match, other).name)
    if away < AWAY_SECONDS:
        raise TournamentError('Espere um minuto: %s acabou de sair do ar.' % _entrant(match, other).name)
    _start_absence(t, match, [other], now, player)


def _do_drop(t, player, me, data, now):
    if me is None:
        raise TournamentError('Você não está jogando este torneio.')
    if me.dropped:
        return
    _mark_dropped(t, me, 'left')
    _note(t, 'drop', '%s desistiu do torneio.' % me.name, by=player)
    match = _with_people(current_round(t).matches.filter(Q(a=me) | Q(b=me)).exclude(status='done')).first()
    if match is not None:
        winner = OTHER[side_of(match, me)]
        _give_wins(t, match, winner)
        _end_match(t, match, winner, 'drop', now, '%s desistiu do torneio' % me.name)
    if not t.entrants.filter(dropped=False, player__is_bot=False).exists():
        _note(t, 'finish', 'Só sobraram bots: o torneio termina aqui.')
        _finish(t, now, early=True)


def _do_forfeit(t, player, me, data, now):
    """Anfitriao: derrota por ausencia na hora."""
    _need_host(t, player)
    match = _host_match(t, data)
    if match.status not in ('playing', 'between'):
        raise TournamentError('Este confronto já terminou.')
    if data.get('side') not in _people(match):
        raise TournamentError('Escolha quem está ausente.')
    _lose_by_absence(t, match, [data['side']], now, by=player)


def _do_set_result(t, player, me, data, now):
    """Anfitriao: escreve ou corrige o resultado, so enquanto a rodada seguinte nao comecou."""
    _need_host(t, player)
    match = _host_match(t, data)
    values = [data.get(key) for key in ('a_wins', 'b_wins', 'draws')]
    if any(type(v) is not int or not 0 <= v <= 5 for v in values):
        raise TournamentError('Placar inválido.')
    a_wins, b_wins, draws = values
    if max(a_wins, b_wins) > t.wins_needed or a_wins == b_wins == t.wins_needed or a_wins + b_wins + draws > t.best_of + 2:
        raise TournamentError('Esse placar não existe em melhor de %d.' % t.best_of)
    before = '%d a %d' % (match.a_wins, match.b_wins) if match.status == 'done' else 'em jogo'
    if match.status == 'done' and match.winner != 'none' and (match.a_wins, match.b_wins, match.draws) == (a_wins, b_wins, draws):
        return
    old = {'a_wins': match.a_wins, 'b_wins': match.b_wins, 'draws': match.draws, 'winner': match.winner, 'how': match.how}
    match.a_wins, match.b_wins, match.draws = a_wins, b_wins, draws
    _end_match(t, match, _leader(match), 'corrected', now, 'O anfitrião definiu o resultado')
    _note(t, 'corrected', '%s mudou o resultado de %s contra %s: de %s para %d a %d%s.' % (
        player.nickname, match.a.name, match.b.name, before, a_wins, b_wins,
        ' (%d %s)' % (draws, 'empate' if draws == 1 else 'empates') if draws else ''), by=player, match=match.id, old=old)
    if t.next_at:      # todos veem o resultado novo antes de a rodada virar
        t.next_at = now + timedelta(seconds=ROUND_PAUSE)
        t.save(update_fields=['next_at'])


def _same_round(t, data):
    if data.get('round') != t.current_round:
        raise TournamentError('A rodada já mudou.')


def _do_next(t, player, me, data, now):
    _need_host(t, player)
    _same_round(t, data)
    if not t.next_at:
        raise TournamentError('Ainda há confrontos em jogo.')
    t.next_at = now
    t.save(update_fields=['next_at'])


def _do_sort_bots(t, player, me, data, now):
    """Anfitriao: nao espera mais o trabalhador; sorteia as partidas entre bots que faltam."""
    _need_host(t, player)
    _same_round(t, data)
    matches = list(_with_people(current_round(t).matches))
    if any(m.status in ('playing', 'between') for m in matches):
        raise TournamentError('Ainda há gente jogando: não precisa sortear.')
    for match in matches:
        if match.status == 'sim':
            _record_bots(t, match, _draw_games(t, match), 'random', now)


def _do_finish(t, player, me, data, now):
    _need_host(t, player)
    _note(t, 'finish', '%s encerrou o torneio antes da hora.' % player.nickname, by=player)
    _finish(t, now, early=True)


def host_away(t, now=None):
    now = now or timezone.now()
    if t.host_id is None:
        return True
    if str(t.host_id) in presence.online(t.id):
        return False
    entrant = t.entrants.filter(player_id=t.host_id).first()
    if entrant is None:
        return True
    return (now - presence.away_since(entrant)).total_seconds() >= HOST_AWAY


def _do_take_host(t, player, me, data, now):
    if me is None:
        raise TournamentError('Só quem joga o torneio pode assumir.')
    if t.host_id == player.id:
        return
    if not host_away(t, now):
        raise TournamentError('O anfitrião está por aqui.')
    t.host = player
    t.save(update_fields=['host'])
    _note(t, 'host', '%s assumiu o torneio: o anfitrião está fora do ar.' % player.nickname, by=player)


ACTIONS = {
    'choice': _do_choice, 'build': _do_build, 'ready': _do_ready, 'offer_draw': _do_offer_draw,
    'absent': _do_absent, 'drop': _do_drop, 'forfeit': _do_forfeit, 'set_result': _do_set_result,
    'next_round': _do_next, 'sort_bots': _do_sort_bots, 'finish': _do_finish, 'take_host': _do_take_host,
}
