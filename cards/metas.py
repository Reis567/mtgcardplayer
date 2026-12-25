"""A ORIGEM UNICA das metas: quantas cartas de cada funcao um deck costuma levar, e de onde vem o numero.

    metas(plan) -> {'ramp': {'usual': 14, 'min': 10, 'fonte': 'comandante', 'decks': 12034}, ..., 'land': {...}}

fonte: 'comandante' (media dos decks do proprio comandante, dados de uso guardados), 'plano' (so os dele que
seguem o plano escolhido) ou 'padrao' (REFERENCIA).
min:   abaixo dele o Medico avisa. Quem monta uma lista deve chegar pelo menos ate aqui.

As funcoes sao contadas por cards.funcoes nos dois lados, no deck e nos decks do comandante: um erro de
leitura do texto pesa igual nos dois.
"""
from . import deckplan, funcoes
from . import synergy as S
from .models import Card

COMANDANTE, PADRAO, PLANO = 'comandante', 'padrao', 'plano'
CONTADAS = ('ramp', 'draw', 'removal', 'wipe', 'protection')

# Mediana das medias de 171 comandantes com 100 decks ou mais (2,9 milhoes de decks, dados do EDHREC guardados
# em 25/12/2026), contadas por cards.funcoes. Entre um quarto e tres quartos deles ficam em: aceleracao 11 a 18,
# compra 7 a 11, remocao 5 a 9, limpeza 1 a 3, protecao 4 a 8, terrenos 34 a 36.
REFERENCIA = {'ramp': 15, 'draw': 9, 'removal': 7, 'wipe': 2, 'protection': 5, 'land': 35}
REFERENCIA_COMANDANTES = 171
ESTICA_ATE = 1.5        # a pagina de uso so traz as cartas mais jogadas; a soma e esticada ate o deck inteiro


def alarme(quantas, usual):
    """'ruim', 'atencao' ou '': a media e so uma media, entao so uma distancia clara vira aviso."""
    falta = usual - quantas
    if falta >= 3 and quantas < usual * 0.5 or usual >= 2 and quantas == 0:
        return 'ruim'
    if falta >= 3 and quantas < usual * 0.7 or falta == 2 and usual <= 4:
        return 'atencao'
    return ''


def minimo(usual):
    """A menor quantidade que nao dispara aviso."""
    return next((quantas for quantas in range(usual + 1) if not alarme(quantas, usual)), usual)


def linhas(plan):
    """O que os decks do comandante jogam: [(registro, uso, ganho, etiqueta, {funcao: trecho})]."""
    if getattr(plan, '_linhas', None) is None:
        rows = plan.pool() if plan else []
        cards = Card.objects.in_bulk([row[0][S.R_ID] for row in rows])
        plan._linhas = [(record, use, gain, tag, funcoes.funcoes(cards[record[S.R_ID]]) if record[S.R_ID] in cards else {})
                        for record, use, gain, _decks, tag in rows]
    return plan._linhas


def medias(plan):
    """{funcao: quantas um deck medio do comandante leva}, ou {} sem decks o bastante."""
    if not plan or not deckplan.trusted(plan):
        return {}
    spells = [row for row in linhas(plan) if not row[0][S.R_FLAGS] & S.F_LAND]
    listed = sum(row[1] for row in spells)
    if not listed:
        return {}
    stretch = max(1.0, min((plan.size - plan.lands()) / listed, ESTICA_ATE))
    return {role: stretch * sum(row[1] for row in spells if role in row[4]) for role in funcoes.FUNCOES}


def metas(plan):
    usual = medias(plan)
    source, decks = (PLANO if plan.theme else COMANDANTE, plan.shown_decks) if usual else (PADRAO, REFERENCIA_COMANDANTES)
    found = {}
    for role in CONTADAS:
        amount = int(round(usual[role])) if usual else REFERENCIA[role]
        found[role] = {'usual': amount, 'min': minimo(amount), 'fonte': source, 'decks': decks}
    known = bool(plan and plan.data)
    lands = plan.lands() if known else REFERENCIA['land']
    found['land'] = {'usual': lands, 'min': lands - 3, 'fonte': COMANDANTE if known else PADRAO,
                     'decks': plan.shown_decks if known else REFERENCIA_COMANDANTES}
    return found
