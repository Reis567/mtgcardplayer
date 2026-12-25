"""NOITE: o arquivo de calendario (.ics, RFC 5545). A hora vai em UTC: cada aparelho mostra no proprio fuso."""
from datetime import timedelta, timezone as dt_timezone

LASTS = timedelta(hours=3)      # duracao do compromisso no calendario: palpite, nao promessa


def _stamp(moment):
    return moment.astimezone(dt_timezone.utc).strftime('%Y%m%dT%H%M%SZ')


def _escape(text):
    return str(text).replace('\\', '\\\\').replace(';', '\\;').replace(',', '\\,').replace('\r', '').replace('\n', '\\n')


def _fold(line):
    """Linha de no maximo 75 bytes, sem cortar uma letra acentuada ao meio."""
    parts, size, piece = [], 0, ''
    for char in line:
        width = len(char.encode('utf-8'))
        if size + width > 74:
            parts.append(piece)
            piece, size = '', 0
        piece, size = piece + char, size + width
    return '\r\n '.join(parts + [piece])


def arquivo(night, link, now):
    details = [text for text in (night.draft_setup.get('label'), night.note, link) if text]
    lines = [
        'BEGIN:VCALENDAR', 'VERSION:2.0', 'PRODID:-//New XMage//Noite//PT-BR', 'CALSCALE:GREGORIAN',
        'BEGIN:VEVENT', 'UID:noite-%s@newxmage' % night.pk, 'SEQUENCE:%d' % night.revision,
        'DTSTAMP:' + _stamp(now), 'DTSTART:' + _stamp(night.starts_at), 'DTEND:' + _stamp(night.starts_at + LASTS),
        'SUMMARY:' + _escape(night.title), 'DESCRIPTION:' + _escape('\n'.join(details)), 'URL:' + link,
        'STATUS:' + ('CANCELLED' if night.cancelled_at else 'CONFIRMED'),
    ]
    if not night.cancelled_at:
        lines += ['BEGIN:VALARM', 'ACTION:DISPLAY', 'DESCRIPTION:' + _escape(night.title), 'TRIGGER:-PT1H', 'END:VALARM']
    lines += ['END:VEVENT', 'END:VCALENDAR']
    return '\r\n'.join(_fold(line) for line in lines) + '\r\n'
