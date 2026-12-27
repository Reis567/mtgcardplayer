"""OFICINA: rodadas de melhoria. Cada copia gerada aqui lembra de qual deck saiu, para melhorar de novo e testar todas juntas."""
from decks.models import Deck

from .models import Rodada

MOST = 4                 # listas num teste: uma mesa cheia


def front(name):
    return name.split(' // ')[0].lower()


def names_of(deck):
    return {card.name for card in (row.card for row in deck.cards.select_related('card'))}


def record(parent, copy):
    """Anota que `copy` e a rodada seguinte de `parent`."""
    before, after = names_of(parent), names_of(copy)
    last = Rodada.objects.filter(deck=parent).first()
    return Rodada.objects.create(deck=copy, parent=parent, number=last.number + 1 if last else 1,
                                 gone=sorted(before - after), came=sorted(after - before))


def unlink(sender, instance, **kwargs):
    """Antes de apagar um deck do meio do caminho: as rodadas que sairam dele passam a sair do anterior, com as trocas das duas somadas."""
    middle = Rodada.objects.filter(deck=instance).first()
    if middle is None or middle.parent_id is None:
        return
    for row in Rodada.objects.filter(parent=instance):
        gone = (set(middle.gone) | set(row.gone)) - set(middle.came) - (set(middle.gone) & set(row.came))
        came = (set(middle.came) | set(row.came)) - set(row.gone) - (set(middle.gone) & set(row.came))
        row.parent_id, row.gone, row.came = middle.parent_id, sorted(gone), sorted(came)
        row.save(update_fields=['parent', 'gone', 'came'])


def behind(deck):
    """As rodadas que levaram ate este deck, da mais nova para a primeira."""
    out, seen, at = [], set(), deck.pk
    while at and at not in seen:
        seen.add(at)
        row = Rodada.objects.filter(deck=at).first()
        if row is None:
            break
        out.append(row)
        at = row.parent_id
    return out


def settled(deck):
    """(entraram, sairam) nas rodadas anteriores: a rodada nova nao desfaz a velha."""
    rows = behind(deck)
    came, gone = set(), set()
    for row in reversed(rows):
        came = (came | set(map(front, row.came))) - set(map(front, row.gone))
        gone = (gone | set(map(front, row.gone))) - set(map(front, row.came))
    return came, gone


def root_name(deck):
    """O nome do primeiro deck da familia, sem os "(15 mudancas)" no fim."""
    rows = behind(deck)
    first = rows[-1].parent if rows else deck
    return (first or deck).name


def family(deck):
    """[{'deck', 'number', 'label', 'changes', 'here', 'picked'}]: o original e as rodadas, do mais velho para o mais novo.

    Ja vem marcado o caminho deste deck (o original, as rodadas ate ele e a continuacao mais nova), ate quatro listas."""
    rows = behind(deck)
    root = rows[-1].parent_id or rows[-1].deck_id if rows else deck.pk
    found, wave = {root: None}, [root]
    while wave:
        wave_rows = [row for row in Rodada.objects.filter(parent__in=wave) if row.deck_id not in found]
        found.update({row.deck_id: row for row in wave_rows})
        wave = [row.deck_id for row in wave_rows]
    decks = Deck.visible().filter(pk__in=found, owner=deck.owner_id).in_bulk()
    if len(decks) < 2 or deck.pk not in decks:
        return []
    line, at = {deck.pk} | {row.parent_id for row in rows}, deck.pk
    while at:
        after = [row for row in found.values() if row and row.parent_id == at and row.deck_id in decks]
        at = max(after, key=lambda row: decks[row.deck_id].created_at).deck_id if after else None
        line.add(at)
    out = []
    for key, version in sorted(decks.items(), key=lambda pair: (found[pair[0]].number if found[pair[0]] else 0, pair[1].created_at)):
        row = found[key]
        out.append({'deck': version, 'number': row.number if row else 0, 'label': '%dª rodada' % row.number if row else 'Original',
                    'changes': len(row.came) if row else 0, 'here': key == deck.pk, 'picked': key in line})
    chosen = [row for row in out if row['picked']]
    for row in chosen[1:max(1, len(chosen) - MOST + 1)]:      # caminho longo: ficam o original e as mais novas
        row['picked'] = False
    return out


def labels(rows):
    """[(deck, nome no teste)]. Duas copias na mesma rodada ganham a letra."""
    count, out = {}, []
    for row in rows:
        count[row['label']] = count.get(row['label'], 0) + 1
        out.append((row['deck'], row['label'] + (' %s' % 'ABCDEFGH'[count[row['label']] - 1] if sum(other['label'] == row['label'] for other in rows) > 1 else '')))
    return out
