import re

from django import template
from django.utils.html import escape
from django.utils.safestring import mark_safe

from accounts.templatetags.ui import mana

register = template.Library()

_LABEL = re.compile(r'\[\[(.+?)\]\]')
_SYMBOL = re.compile(r'\{[0-9A-Z]+(?:/[0-9A-Z]+)?\}')
_KEY = re.compile(r'\(\((.+?)\)\)')


@register.filter
def rich(text):
    """Texto do guia -> HTML: escapa tudo e so entao troca [[rotulo]] por <b class="ui-label">, ((tecla)) por <kbd>
    e {T}, {2}, {W/B} pelo simbolo de mana."""
    html = escape(text or '')
    html = _LABEL.sub(r'<b class="ui-label">\1</b>', html)
    html = _KEY.sub(r'<kbd class="kbd">\1</kbd>', html)
    html = _SYMBOL.sub(lambda match: mana(match.group(0)), html)
    return mark_safe(html)


@register.filter
def plain(text):
    """O mesmo texto sem as marcas, para a busca da pagina."""
    return _KEY.sub(r'\1', _LABEL.sub(r'\1', text or ''))
