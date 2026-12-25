"""PAGINAS: paginas de ajuda. So leitura; o conteudo mora em guide.py, rules.py e news.py."""
from django.shortcuts import redirect, render
from django.views import View

from accounts.views import get_current_player

from .guide import build_guide
from .news import build_news
from .rules import RULES_DATE, build_rules


class GuideView(View):
    """Ajuda > Guia do app: como usar a mesa, com busca na pagina e ancoras."""

    def get(self, request):
        player = get_current_player(request)
        if not player:
            return redirect('login')
        return render(request, 'ajuda/guide.html', {'player': player, 'sections': build_guide()})


class RulesView(View):
    """Ajuda > Regras rapidas: Commander em uma tela, glossario, marcadores, banidas e Game Changers."""

    def get(self, request):
        player = get_current_player(request)
        if not player:
            return redirect('login')
        return render(request, 'ajuda/rules.html', {'player': player, 'sections': build_rules(), 'rules_date': RULES_DATE})


class NewsView(View):
    """Ajuda > Novidades: o que mudou no app, por dia."""

    def get(self, request):
        player = get_current_player(request)
        if not player:
            return redirect('login')
        return render(request, 'ajuda/news.html', {'player': player, 'news': build_news()})
