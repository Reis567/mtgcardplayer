"""NOITE: o horario e sempre o do Brasil (Brasilia).

O servidor, o navegador e o TIME_ZONE do Django podem estar em outro fuso: aqui nada depende deles.
No banco fica UTC; ler o que a pessoa digitou e escrever na tela passam por estas funcoes.
"""
from datetime import datetime, timedelta, timezone as dt_timezone
from zoneinfo import ZoneInfo

BRASIL = ZoneInfo('America/Sao_Paulo')
DIAS = ('segunda', 'terça', 'quarta', 'quinta', 'sexta', 'sábado', 'domingo')
MESES = ('janeiro', 'fevereiro', 'março', 'abril', 'maio', 'junho', 'julho', 'agosto', 'setembro', 'outubro', 'novembro', 'dezembro')


def ler(dia, hora):
    """'2026-12-26' e '21:00' digitados no Brasil -> o instante, em UTC. None se nao for data e hora."""
    try:
        typed = datetime.strptime('%s %s' % (str(dia).strip(), str(hora).strip()[:5]), '%Y-%m-%d %H:%M')
        return typed.replace(tzinfo=BRASIL).astimezone(dt_timezone.utc)
    except (ValueError, OverflowError):
        return None


def local(moment):
    return moment.astimezone(BRASIL)


def hora(moment):
    here = local(moment)
    return '%dh%s' % (here.hour, '%02d' % here.minute if here.minute else '')


def _artigo(moment):
    return 'à' if local(moment).hour in (0, 1) else 'às'


def dia(moment, now=None):
    """'Hoje', 'Amanhã' ou 'Sexta, 26 de dezembro' (com o ano, se for outro). `now=None`: sempre a data inteira."""
    here = local(moment).date()
    if now is not None:
        today = local(now).date()
        if here == today:
            return 'Hoje'
        if here == today + timedelta(days=1):
            return 'Amanhã'
    text = '%s, %d de %s' % (DIAS[here.weekday()].capitalize(), here.day, MESES[here.month - 1])
    if now is not None and here.year != local(now).year:
        text += ' de %d' % here.year
    return text


def quando(moment, now=None):
    """'Hoje, às 21h' ou 'Sexta, 26 de dezembro, às 21h30'."""
    return '%s, %s %s' % (dia(moment, now), _artigo(moment), hora(moment))
