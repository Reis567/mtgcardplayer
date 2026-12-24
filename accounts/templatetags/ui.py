"""Tags de interface disponiveis em todos os templates (registradas como builtins)."""
from django import template
from django.conf import settings
from django.templatetags.static import static
from django.utils.html import format_html

register = template.Library()


@register.simple_tag
def asset(path):
    """URL de arquivo estatico com versao, para o navegador nao segurar CSS antigo."""
    return f'{static(path)}?v={settings.ASSET_VERSION}'


@register.simple_tag
def icon(name, extra_class=''):
    """Icone solido do sprite: {% icon 'sword' %}"""
    return format_html(
        '<svg class="icon {}" aria-hidden="true" focusable="false"><use href="{}?v={}#i-{}"></use></svg>',
        extra_class, static('img/icons.svg'), settings.ASSET_VERSION, name,
    )


@register.inclusion_tag('includes/avatar.html')
def avatar(profile, size='md', extra_class=''):
    """Foto do jogador com o anel da cor dele; sem foto, as iniciais."""
    return {'profile': profile, 'size': size, 'extra_class': extra_class}


_MANA_SYMBOL = __import__('re').compile(r'\{([^}]+)\}')


@register.filter
def mana(cost, extra_class=''):
    """Custo de mana "{2}{W}{U}" como simbolos (SVG oficial da Scryfall)."""
    from django.utils.html import escape
    from django.utils.safestring import mark_safe

    def symbol(match):
        code = match.group(1).replace('/', '').upper()
        if not code.isalnum():
            return ''
        return (f'<img class="mana {escape(extra_class)}" src="https://svgs.scryfall.io/card-symbols/{code}.svg" '
                f'alt="{{{escape(match.group(1))}}}" loading="lazy">')

    return mark_safe(''.join(symbol(m) for m in _MANA_SYMBOL.finditer(str(cost or ''))))


_ART_SIZE = __import__('re').compile(r'/(small|normal|large|png|border_crop)/')


@register.filter
def art(image_url):
    """Troca a imagem da carta inteira pelo recorte so da ilustracao (Scryfall)."""
    if not image_url:
        return ''
    return _ART_SIZE.sub('/art_crop/', str(image_url), count=1).replace('.png', '.jpg')


@register.simple_tag
def kind_chip(kind, extra_class=''):
    """Etiqueta da partida que nao conta para historico ("Teste", "Contra a maquina").
    Partida normal nao leva etiqueta: sai vazio."""
    from game.history import kind_tag
    tag = kind_tag(kind)
    if not tag:
        return ''
    return format_html('<span class="chip chip-kind {}" title="{}">{} {}</span>',
                       extra_class, tag['hint'], icon(tag['icon']), tag['label'])


@register.filter
def pips(color_identity, extra_class=''):
    """Identidade de cor ("WUB", "W,U,B" ou lista) como simbolos de mana."""
    letters = [c for c in 'WUBRG' if c in str(color_identity or '').upper()] or ['C']
    return mana(''.join('{%s}' % c for c in letters), extra_class)
