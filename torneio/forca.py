"""Forca aproximada de um deck de draft, so para o sorteio de reserva entre bots.

Nao e uma analise: e o bastante para o deck melhor ganhar mais vezes quando o trabalhador
nao respondeu e o resultado precisa ser sorteado (e a tela diz que foi).
"""
import re

RARITY = {'common': 45, 'uncommon': 55, 'rare': 64, 'mythic': 68}
LEVEL = {'noob': -14, 'medio': -4, 'bom': 4, 'hard': 9}
_REMOVAL = re.compile(r'(destroy|exile) target (creature|permanent|nonland)|damage to (any target|target creature)', re.I)


def _own_score(card):
    score = RARITY.get(card.rarity, 45)
    text = card.oracle_text or ''
    if _REMOVAL.search(text):
        score += 14
    if 'Creature' in card.type_line:
        try:
            score += 3 * (int(card.power) + int(card.toughness) - 2 * card.cmc)
        except (TypeError, ValueError):
            pass
        if re.search(r'\bflying\b', text, re.I):
            score += 6
    return max(0, min(100, score))


def _draft_scores(cards):
    """Notas do catalogo do draft (0 a 100), quando ele existe neste servidor."""
    try:
        from draft.models import DraftCard
        return dict(DraftCard.objects.filter(oracle_id__in=[c.oracle_id for c in cards if c.oracle_id]).values_list('oracle_id', 'score'))
    except Exception:
        return {}


def strength(deck):
    rows = list(deck.cards.select_related('card'))
    known = _draft_scores([row.card for row in rows])
    total = count = creatures = lands = 0
    for row in rows:
        if 'Land' in row.card.type_line:
            lands += row.quantity
            continue
        total += row.quantity * known.get(row.card.oracle_id, _own_score(row.card))
        count += row.quantity
        creatures += row.quantity * ('Creature' in row.card.type_line)
    if not count:
        return 0
    share = lands / (lands + count)
    return total / count - 60 * max(0, abs(share - .42) - .03) - max(0, 12 - creatures)


def chance(a, b):
    """Chance de `a` (Entrant) vencer um jogo contra `b`, entre 15% e 85%."""
    gap = (strength(a.deck) + LEVEL.get(a.player.bot_level, 0)) - (strength(b.deck) + LEVEL.get(b.player.bot_level, 0))
    return min(.85, max(.15, 1 / (1 + 10 ** (-gap / 35))))
