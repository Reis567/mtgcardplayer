from django import template

from combos import data

register = template.Library()


@register.filter
def thousands(number):
    """386879 -> 386.879"""
    return f'{number:,}'.replace(',', '.')


@register.simple_tag
def has_combos():
    return data.has_combos()


@register.simple_tag
def combo_count(card):
    """Quantos combos importados usam esta carta."""
    return data.count_with(card.oracle_id)
