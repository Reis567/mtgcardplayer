from .views import get_current_player, has_table_access


def player(request):
    """Disponibiliza o perfil em uso para a barra de navegacao de todas as paginas."""
    return {
        'player': get_current_player(request),
        'has_table_access': has_table_access(request),
        'tab_id': '',
    }
