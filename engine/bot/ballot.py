"""BOT: o voto. A mesa abre a votacao com opcoes escritas a mao; o bot tenta entender as opcoes, nesta ordem:

    pessoas da mesa      vota em quem mais ameaca (as cartas que pedem isso punem o mais votado)
    cartas em campo      vota na mais valiosa que nao e dele
    palavras de cartas   "Tempo ou Dinheiro": a que menos ajuda quem abriu a votacao (WORDS)
    sim ou nao           nao para a proposta de quem mais ameaca, sim para os outros

Fora disso (cores, numeros, texto livre) ele sorteia. Ele nao olha os votos dos outros nem combina voto.
"""
import logging
import random
import unicodedata

from .brains import creature_value, prize_of, seat_threat
from .view import read_table

log = logging.getLogger(__name__)

# As opcoes das cartas de votacao, em ingles e em portugues: a primeira de cada par e a que ajuda menos quem conjurou
WORDS = (
    (('money', 'dinheiro'), ('time', 'tempo')), (('knowledge', 'conhecimento'), ('time', 'tempo')),
    (('taxes', 'impostos'), ('death', 'morte')), (('torture', 'tortura'), ('death', 'morte')),
    (('homage', 'homenagem'), ('carnage', 'carnificina')), (('psychosis', 'psicose'), ('sickness', 'doenca')),
    (('free', 'livre'), ('wild', 'selvagem')), (('evidence', 'evidencia'), ('bribery', 'suborno')),
    (('security', 'seguranca'), ('profit', 'lucro')), (('strength', 'forca'), ('numbers', 'numeros')),
    (('feather', 'pluma', 'pena'), ('quill',)), (('harvest', 'colheita'), ('sprout', 'broto')),
    (('peace', 'paz'), ('war', 'guerra')), (('dominion', 'dominio'), ('guidance', 'orientacao')),
    (('innocent', 'inocente'), ('guilty', 'culpado')), (('denial', 'negacao'), ('duplication', 'duplicacao')),
)
YES, NO = ('sim', 'yes', 'yeah', 'a favor'), ('nao', 'no', 'nah', 'contra')


def plain(text):
    text = unicodedata.normalize('NFD', str(text).lower())
    return ' '.join(''.join(letter for letter in text if not unicodedata.combining(letter)).split())


def _worth(perm):
    if perm.is_creature:
        return creature_value(perm)
    prize = prize_of(perm)
    return prize[1] if prize else 1.0 + 0.6 * perm.info.cmc


def _pick(view, options, opener):
    words = [plain(option) for option in options]
    foes = {other.seat: seat_threat(view, other.seat, view.me) for other in view.opponents()}
    people = {plain(other.nickname): other.seat for other in view.seats.values()}
    seats = [people.get(word) for word in words]
    if sum(seat is not None for seat in seats) >= 2:
        found = [index for index, seat in enumerate(seats) if seat in foes]
        return max(found, key=lambda index: foes[seats[index]]) if found else None
    by_name = {}
    for perm in view.field:
        if not perm.face_down:
            by_name.setdefault(plain(perm.name), []).append(perm)
    cards = [by_name.get(word) for word in words]
    if any(cards):
        theirs = [(max(_worth(perm) for perm in perms), index) for index, perms in enumerate(cards)
                  if perms and any(perm.seat != view.me for perm in perms)]
        if theirs:
            return max(theirs)[1]
        rest = [index for index, perms in enumerate(cards) if not perms]
        return rest[0] if rest else min(range(len(words)), key=lambda index: _worth(cards[index][0]))
    for soft, hard in WORDS:
        first = next((index for index, word in enumerate(words) if word in soft), None)
        other = next((index for index, word in enumerate(words) if word in hard), None)
        if first is not None and other is not None:
            if 'torture' in soft and view.my.life <= 12:      # 4 de vida pesa mais do que uma criatura
                return other
            return first
    yes = next((index for index, word in enumerate(words) if word in YES), None)
    no = next((index for index, word in enumerate(words) if word in NO), None)
    if yes is not None and no is not None:
        return no if foes and foes.get(opener, -1.0) >= max(foes.values()) else yes
    return None


def choose(game, seat, options, opener=None, rng=None):
    """O indice da opcao em que o bot do assento `seat` vota."""
    try:
        found = _pick(read_table(game, me=seat), options, opener)
    except Exception:
        log.exception('bot da partida %s, assento %s: erro ao escolher o voto', game.id, seat)
        found = None
    return found if found is not None else (rng or random).randrange(len(options))
