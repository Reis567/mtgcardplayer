"""Validador de decks Commander/EDH"""

import re
from typing import List, Dict, Tuple, Optional, Callable
from dataclasses import dataclass


BASIC_LANDS = {
    'Plains', 'Island', 'Swamp', 'Mountain', 'Forest',
    'Snow-Covered Plains', 'Snow-Covered Island',
    'Snow-Covered Swamp', 'Snow-Covered Mountain', 'Snow-Covered Forest',
    'Wastes'
}

RELENTLESS_CARDS = {
    'Relentless Rats',
    'Rat Colony',
    'Shadowborn Apostle',
    'Persistent Petitioners',
    "Dragon's Approach",
}


@dataclass
class ValidationError:
    code: str
    message: str
    card_name: Optional[str] = None


@dataclass
class ValidationResult:
    is_valid: bool
    errors: List[ValidationError]
    warnings: List[str]
    commander_name: Optional[str] = None
    partner_name: Optional[str] = None
    color_identity: str = ""
    card_count: int = 0


def parse_decklist(raw_text: str) -> Tuple[List[Tuple[int, str]], List[str]]:
    """
    Parseia texto do deck.
    Retorna: (lista de (quantidade, nome), linhas ignoradas)
    """
    cards = []
    ignored = []

    for line in raw_text.strip().split('\n'):
        line = line.strip()
        if not line or line.startswith('#') or line.startswith('//'):
            continue

        # Formatos suportados:
        # "1 Lightning Bolt"
        # "1x Lightning Bolt"
        # "Lightning Bolt"

        parts = line.split(' ', 1)
        if len(parts) == 1:
            cards.append((1, parts[0]))
        else:
            qty_str = parts[0].rstrip('x')
            try:
                qty = int(qty_str)
                cards.append((qty, parts[1].strip()))
            except ValueError:
                # Nao eh numero, assume nome completo
                cards.append((1, line))

    return cards, ignored


def _types(card: dict) -> str:
    """Linha de tipo da face da frente, em minusculas"""
    return (card.get('type_line') or '').split(' // ')[0].lower()


def _rules_text(card: dict) -> str:
    """Texto de regras em minusculas, sem o texto de lembrete entre parenteses"""
    return re.sub(r'\([^)]*\)', '', (card.get('oracle_text') or '').lower())


def is_background(card: dict) -> bool:
    types = _types(card)
    return 'legendary' in types and 'background' in types.partition('\u2014')[2]


def is_the_doctor(card: dict) -> bool:
    """Time Lord Doctor lendario, sem outro tipo de criatura (regra 702.124m)"""
    types = _types(card)
    main, _, subtypes = types.partition('\u2014')
    return 'legendary' in main and 'creature' in main and sorted(subtypes.split()) == ['doctor', 'lord', 'time']


def is_valid_commander(card: dict) -> bool:
    """Verifica se carta pode ser comandante"""
    type_line = _types(card)
    oracle_text = (card.get('oracle_text') or '').lower()

    # Legendary Creature
    if 'legendary' in type_line and 'creature' in type_line:
        return True

    # Veiculo ou nave lendaria com poder e resistencia (regra de 2025)
    if 'legendary' in type_line and ('vehicle' in type_line or 'spacecraft' in type_line) \
            and card.get('power') not in (None, ''):
        return True

    # Planeswalker com "can be your commander"
    if 'can be your commander' in oracle_text:
        return True

    return False


def _front_name(card: dict) -> str:
    return (card.get('name') or '').split(' // ')[0].strip().lower()


def pairing(card: dict) -> dict:
    """
    Habilidades que deixam a carta dividir o comando com outra.
    Uma carta pode ter mais de uma (Amy Pond: Partner with + Doctor's companion).
    """
    text = _rules_text(card)
    groups = set()
    for match in re.finditer(r'(?m)^\s*partner\s*[\u2014\u2013-]\s*([^\n]+?)\s*$', text):
        groups.add(re.sub(r'\s+', ' ', match.group(1)))
    if re.search(r'(?m)^\s*friends forever\s*$', text):
        groups.add('friends forever')
    return {
        'partner': bool(re.search(r'(?m)^\s*partner\s*$', text)),
        'groups': groups,
        'with': {re.sub(r'\s+', ' ', m.group(1)).strip()
                 for m in re.finditer(r'(?m)^\s*partner with ([^\n]+?)\s*$', text)},
        'background': bool(re.search(r'(?m)^\s*choose a background\s*$', text)),
        'companion': bool(re.search(r"(?m)^\s*doctor['\u2019]s companion\s*$", text)),
        'is_background': is_background(card),
        'is_doctor': is_the_doctor(card),
    }


def can_pair(first: dict, second: dict) -> bool:
    """Diz se duas cartas podem comandar o mesmo deck"""
    a, b = pairing(first), pairing(second)
    if _front_name(first) == _front_name(second):
        return False
    if a['partner'] and b['partner']:
        return True
    if a['groups'] & b['groups']:
        return True
    if _front_name(second) in a['with'] and _front_name(first) in b['with']:
        return True
    if (a['background'] and b['is_background']) or (b['background'] and a['is_background']):
        return True
    if (a['companion'] and b['is_doctor']) or (b['companion'] and a['is_doctor']):
        return True
    return False


def pair_needs(card: dict) -> List[str]:
    """Com quem a carta pode dividir o comando, em frases curtas"""
    info = pairing(card)
    needs = []
    if info['partner']:
        needs.append('outro comandante com Partner')
    for group in sorted(info['groups']):
        needs.append('outro comandante com Partner\u2014%s' % group.capitalize())
    for name in sorted(info['with']):
        needs.append(name.title())
    if info['background']:
        needs.append('um Background')
    if info['companion']:
        needs.append('um Doctor (Time Lord Doctor)')
    if info['is_background']:
        needs.append('um comandante com Choose a Background')
    if info['is_doctor']:
        needs.append("uma carta com Doctor's companion")
    return needs


def pair_error(first: dict, second: dict) -> Optional[str]:
    """Explica por que as duas cartas nao podem comandar juntas (None se podem)"""
    if can_pair(first, second):
        return None
    parts = []
    for card in (first, second):
        name = (card.get('name') or '').split(' // ')[0]
        needs = pair_needs(card)
        if needs:
            parts.append('%s aceita como par %s.' % (name, ' ou '.join(needs)))
        else:
            parts.append('%s n\u00e3o tem habilidade de dupla (Partner, Background, Doctor\'s companion).' % name)
    return ' '.join(parts)


def has_partner(card: dict) -> bool:
    """Verifica se carta tem Partner (generico)"""
    return pairing(card)['partner']


def calculate_color_identity(commander: dict, partner: Optional[dict] = None) -> str:
    """Calcula identidade de cor combinada"""
    colors = set()

    for card in [commander, partner]:
        if card:
            identity = card.get('color_identity', '')
            if identity:
                colors.update(c.strip() for c in identity.split(',') if c.strip())

    # Ordenar WUBRG
    order = ['W', 'U', 'B', 'R', 'G']
    return ''.join(c for c in order if c in colors)


def validate_commander_deck(
    decklist: List[Tuple[int, str]],
    commander_name: str,
    card_lookup: Callable[[str], Optional[dict]],
    partner_name: Optional[str] = None
) -> ValidationResult:
    """
    Valida um deck Commander.

    Args:
        decklist: Lista de (quantidade, nome_carta)
        commander_name: Nome do comandante
        card_lookup: Funcao que recebe nome e retorna dict com dados da carta ou None
        partner_name: Nome do partner commander (opcional)

    Returns:
        ValidationResult com resultado da validacao
    """
    errors = []
    warnings = []

    # 1. Validar comandante
    commander = card_lookup(commander_name)
    if not commander:
        errors.append(ValidationError(
            'COMMANDER_NOT_FOUND',
            f'Comandante "{commander_name}" nao encontrado no banco de dados',
            commander_name
        ))
        return ValidationResult(False, errors, warnings)

    partner = card_lookup(partner_name) if partner_name else None
    paired = bool(partner) and can_pair(commander, partner)

    # Um Background so comanda ao lado de quem tem Choose a Background
    if not is_valid_commander(commander) and not (paired and is_background(commander)):
        errors.append(ValidationError(
            'INVALID_COMMANDER',
            f'"{commander_name}" nao pode ser comandante. Precisa ser Legendary Creature ou ter "can be your commander"',
            commander_name
        ))

    # 2. Validar partner se existir
    if partner_name:
        if not partner:
            errors.append(ValidationError(
                'PARTNER_NOT_FOUND',
                f'Partner "{partner_name}" nao encontrado no banco de dados',
                partner_name
            ))
        elif not paired:
            errors.append(ValidationError(
                'INVALID_PARTNER',
                'Esses dois n\u00e3o podem comandar juntos. ' + pair_error(commander, partner)
            ))
        elif not is_valid_commander(partner) and not is_background(partner):
            errors.append(ValidationError(
                'INVALID_PARTNER_COMMANDER',
                f'"{partner_name}" nao pode ser comandante',
                partner_name
            ))

    # 3. Calcular identidade de cor
    color_identity = calculate_color_identity(commander, partner)
    color_identity_set = set(color_identity) if color_identity else set()

    # 4. Validar cada carta
    card_counts: Dict[str, int] = {}
    total_cards = 0
    cards_not_found = []

    for qty, name in decklist:
        # Pular se for o comandante (comum incluir na lista)
        if name.lower() == commander_name.lower():
            warnings.append(f'Comandante "{commander_name}" encontrado na lista principal - sera ignorado')
            continue
        if partner_name and name.lower() == partner_name.lower():
            warnings.append(f'Partner "{partner_name}" encontrado na lista principal - sera ignorado')
            continue

        card = card_lookup(name)
        if not card:
            cards_not_found.append(name)
            continue

        total_cards += qty
        card_counts[name] = card_counts.get(name, 0) + qty

        # Validar identidade de cor
        card_colors = card.get('color_identity', '')
        if card_colors:
            card_color_set = set(c.strip() for c in card_colors.split(',') if c.strip())
            if card_color_set and not card_color_set <= color_identity_set:
                invalid_colors = card_color_set - color_identity_set
                errors.append(ValidationError(
                    'COLOR_IDENTITY_VIOLATION',
                    f'"{name}" tem cores {invalid_colors} que nao estao na identidade do comandante ({color_identity or "Incolor"})',
                    name
                ))

    # Adicionar erros de cartas nao encontradas
    if cards_not_found:
        for name in cards_not_found[:5]:  # Limitar a 5
            errors.append(ValidationError(
                'CARD_NOT_FOUND',
                f'Carta "{name}" nao encontrada no banco de dados',
                name
            ))
        if len(cards_not_found) > 5:
            errors.append(ValidationError(
                'CARDS_NOT_FOUND',
                f'E mais {len(cards_not_found) - 5} cartas nao encontradas'
            ))

    # 5. Adicionar comandante(s) na contagem
    total_cards += 1
    if partner:
        total_cards += 1

    # 6. Validar total de 100 cartas
    if total_cards != 100:
        errors.append(ValidationError(
            'INVALID_CARD_COUNT',
            f'Deck tem {total_cards} cartas (precisa ter exatamente 100)'
        ))

    # 7. Validar singleton (exceto terrenos basicos e cartas especiais)
    for name, count in card_counts.items():
        if count > 1:
            if name in BASIC_LANDS:
                continue
            if name in RELENTLESS_CARDS:
                continue
            errors.append(ValidationError(
                'SINGLETON_VIOLATION',
                f'"{name}" tem {count} copias (Commander e formato singleton - maximo 1 copia)',
                name
            ))

    return ValidationResult(
        is_valid=len(errors) == 0,
        errors=errors,
        warnings=warnings,
        commander_name=commander_name,
        partner_name=partner_name,
        color_identity=color_identity,
        card_count=total_cards
    )
