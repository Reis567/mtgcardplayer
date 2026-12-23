from django.shortcuts import redirect
from django.http import JsonResponse
from urllib.parse import quote

from .views import get_current_player, has_table_access

# Caminhos que nao exigem perfil escolhido
_OPEN_PREFIXES = ('/login/', '/static/', '/media/', '/admin/', '/favicon')
_NO_PROFILE_PREFIXES = ('/perfis/', '/logout/', '/profile/')


class TableAccessMiddleware:
    """Toda pagina exige o codigo da mesa e um perfil escolhido."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        path = request.path
        if path.startswith(_OPEN_PREFIXES):
            return self.get_response(request)

        wants_json = '/api/' in path or request.headers.get('x-requested-with') == 'XMLHttpRequest'
        target = f'?next={quote(request.get_full_path())}' if request.method == 'GET' and path != '/' else ''

        if not has_table_access(request):
            if wants_json:
                return JsonResponse({'error': 'Sessão expirada. Recarregue a página.'}, status=401)
            return redirect(f'/login/{target}')

        if not path.startswith(_NO_PROFILE_PREFIXES) and get_current_player(request) is None:
            if wants_json:
                return JsonResponse({'error': 'Escolha um perfil para continuar.'}, status=401)
            return redirect(f'/perfis/{target}')

        return self.get_response(request)
