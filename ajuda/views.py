"""PAGINAS: paginas de ajuda. So leitura; o conteudo mora em guide.py."""
from django.shortcuts import redirect, render
from django.views import View

from accounts.views import get_current_player

from .guide import build_guide


class GuideView(View):
    """Ajuda > Guia do app: como usar a mesa, com busca na pagina e ancoras."""

    def get(self, request):
        player = get_current_player(request)
        if not player:
            return redirect('login')
        return render(request, 'ajuda/guide.html', {'player': player, 'sections': build_guide()})
