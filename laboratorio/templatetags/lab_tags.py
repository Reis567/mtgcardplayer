"""LABORATORIO: o aviso 'este deck tem outras versoes', com o botao que ja leva todas marcadas para a comparacao."""
from django import template

from laboratorio import escolha

register = template.Library()


@register.inclusion_tag('laboratorio/_parentes.html')
def lab_versions(deck):
    found = escolha.versions_for(deck)
    return {'deck': deck, 'found': found, 'count': len(found) + 1}
