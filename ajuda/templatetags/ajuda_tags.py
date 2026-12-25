import re

from django import template
from django.utils.html import escape
from django.utils.safestring import mark_safe

register = template.Library()

_LABEL = re.compile(r'\[\[(.+?)\]\]')
_KEY = re.compile(r'\(\((.+?)\)\)')


@register.filter
def rich(text):
    """Texto do guia -> HTML: escapa tudo e so entao troca [[rotulo]] por <b class="ui-label"> e ((tecla)) por <kbd>."""
    html = escape(text or '')
    html = _LABEL.sub(r'<b class="ui-label">\1</b>', html)
    html = _KEY.sub(r'<kbd class="kbd">\1</kbd>', html)
    return mark_safe(html)


@register.filter
def plain(text):
    """O mesmo texto sem as marcas, para a busca da pagina."""
    return _KEY.sub(r'\1', _LABEL.sub(r'\1', text or ''))
