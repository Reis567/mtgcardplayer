from django import template

register = template.Library()


@register.filter
def get_item(dictionary, key):
    """Acessa um item de dicionario pelo nome da chave no template"""
    if dictionary is None:
        return None
    return dictionary.get(key)


@register.filter
def make_list(value):
    """Converte uma string em lista de caracteres"""
    if value is None:
        return []
    return list(str(value))


# ---- PAGINAS: lista de cartas (catalogo em modo lista) ----

_REMINDER = __import__('re').compile(r'\s*\([^()]*\)')
_SYMBOL = __import__('re').compile(r'\{([^}]+)\}')


@register.filter
def rules_line(card, limit=320):
    """Texto de regras resumido para uma linha de lista: sem o texto de lembrete (entre
    parenteses), uma habilidade depois da outra separadas por ponto, simbolos de mana desenhados.
    Carta de duas faces sem texto na frente usa o do verso."""
    from django.utils.html import escape
    from django.utils.safestring import mark_safe

    text = (getattr(card, 'oracle_text', None) or getattr(card, 'back_face_oracle_text', None) or '').strip()
    if not text:
        return ''
    short = _REMINDER.sub('', text).strip()
    if not short:                       # so lembrete (terreno basico): fica o que esta dentro
        short = text.replace('(', '').replace(')', '')
    lines = [line.strip() for line in short.splitlines() if line.strip()]
    out, used = [], 0
    for line in lines:
        if used >= limit:
            break
        if used + len(line) > limit:
            line = line[:max(limit - used, 40)].rsplit(' ', 1)[0] + '…'
        used += len(line)
        out.append(line)

    def symbol(match):
        code = match.group(1).replace('/', '').upper()
        if not code.isalnum():
            return ''
        return (f'<img class="mana" src="https://svgs.scryfall.io/card-symbols/{code}.svg" '
                f'alt="{{{match.group(1)}}}" loading="lazy">')

    html = '<i class="cl-dot"></i>'.join(_SYMBOL.sub(symbol, str(escape(line))) for line in out)
    return mark_safe(html)


@register.filter
def cost_faces(cost):
    """Custo de mana com as duas metades separadas ("{1}{G} // {1}{W}" de carta dividida ou de
    aventura): os simbolos de cada lado, com uma barra entre eles."""
    from django.utils.safestring import mark_safe
    from accounts.templatetags.ui import mana

    sides = [mana(side) for side in str(cost or '').split('//')]
    return mark_safe('<span class="cl-slash">//</span>'.join(side for side in sides if side))


@register.filter
def name_faces(name):
    """Nome da carta em partes: [frente, verso] ("A // B"); carta comum devolve so [nome]."""
    return [part.strip() for part in str(name or '').split(' // ') if part.strip()] or ['']
