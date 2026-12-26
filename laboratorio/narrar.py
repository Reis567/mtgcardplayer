"""LABORATORIO: a partida simulada contada lance a lance, para rever.

A partida so existe no banco a parte e some quando acaba. Daqui sai um resumo em texto do registro dela: o que
cada um jogou, os combates e as compras do deck testado. Comprimido fica perto de 2 KB. Nao se guarda o de todas:
prune() deixa so as que ensinam alguma coisa.

    [[turno da mesa, assento de quem jogou (None = ninguem), texto com «0» «1»... no lugar dos nomes], ...]

O marcador nao pode ser {0}: e assim que se escreve o custo de mana {1}. As guardadas ate 25/12 tem o antigo (named()).
"""
import base64
import json
import re
import zlib

KEEP_DIFFERENT = 8      # comparacao: blocos em que as listas terminaram diferente
KEEP_SIDE = 3           # confronto: de cada tipo


def tell(game_id, nicks, seat):
    from game.models import GameAction
    # "Bot Bom 2" antes de "Bot Bom"
    names = sorted(nicks.items(), key=lambda item: -len(item[1]))
    spot = re.compile('|'.join(re.escape(nick) for _, nick in names))
    place = {nick: number for number, nick in names}
    out = []
    rows = GameAction.objects.filter(game_id=game_id).order_by('timestamp').values_list(
        'action_type', 'data', 'display_text', 'turn_number', 'player__seat_position')
    for kind, data, text, turn, who in rows:
        data = data if isinstance(data, dict) else {}
        if kind == 'draw':
            if who != seat or not data.get('card'):
                continue
            text = '%s comprou %s' % (nicks[seat], data['card'])
        elif not data.get('bot') or data.get('autopay') or data.get('control'):
            continue
        first = spot.search(text or '')
        out.append([turn, place[first.group()] if first else None, spot.sub(lambda found: '«%d»' % place[found.group()], text or '')])
    return base64.b64encode(zlib.compress(json.dumps(out, ensure_ascii=False, separators=(',', ':')).encode(), 9)).decode()


OLD = re.compile(r'(?<!por )(?<![}(])\{(\d)\}(?!\{)|(?<=\()\{(\d)\}(?= [a-z])')
NEW = re.compile('«(\\d)»')


def named(text, names):
    """Os nomes de volta no lugar. names: {assento: nome}. No marcador antigo, o que esta em posicao de custo fica como custo."""
    def back(found):
        seat = next(int(part) for part in found.groups() if part)
        return names.get(seat, found.group())
    return (NEW if NEW.search(text) else OLD).sub(back, text)


def read(story):
    try:
        return json.loads(zlib.decompress(base64.b64decode(story)))
    except (ValueError, zlib.error):
        return []


def worth(row, games):
    """Numeros das partidas que valem guardar. games: [(number, arm, block, result, turno)]."""
    if row.kind == row.MATCH:
        keep = set()
        for result in ('win', 'loss'):
            mine = sorted((turn or 0, number) for number, _, _, got, turn in games if got == result)
            keep.update(number for _, number in mine[:KEEP_SIDE] + mine[-KEEP_SIDE:])
        return keep
    if row.kind == row.VERSIONS:                # cada partida e uma mesa inteira: as mais recentes com vencedor
        return {number for number, _, _, got, _ in games if got in ('win', 'loss')} & {row[0] for row in games[-KEEP_DIFFERENT:]}
    if row.kind == row.MATRIX:
        return {number for number, _, block, _, _ in games if block == 0}
    blocks = {}
    for number, arm, block, result, _ in games:
        blocks.setdefault(block, []).append((number, arm, result == 'win'))
    newest = games[-1][2] if games else None
    keep, different = set(), 0
    for block, mine in blocks.items():
        if row.kind == row.COMBO and mine[0][1] < 100:
            continue
        if block == newest:
            keep.update(number for number, _, _ in mine)      # ainda pode terminar diferente
        elif different < KEEP_DIFFERENT and len({won for _, _, won in mine}) > 1:
            different += 1
            keep.update(number for number, _, _ in mine)
    return keep


def prune(row):
    games = list(row.games.order_by('number').values_list('number', 'arm', 'block', 'result', 'data__turn'))
    row.games.exclude(story='').exclude(number__in=worth(row, games)).update(story='')
