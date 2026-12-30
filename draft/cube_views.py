"""DRAFT-TELA: os cubos na tela de criar draft: ver as cartas, conferir uma lista, buscar no CubeCobra, salvar e apagar."""
import json

from django.http import JsonResponse
from django.views import View

from accounts.views import get_current_player

from . import cubes


class CubeCall(View):
    """Uma chamada JSON. `run` devolve o dict da resposta; CubeError vira aviso."""

    def answer(self, request, data, **where):
        player = get_current_player(request)
        if player is None:
            return JsonResponse({'error': 'Entre com o seu perfil.'}, status=401)
        try:
            return JsonResponse(self.run(player, data, **where))
        except cubes.CubeError as problem:
            return JsonResponse({'error': str(problem)}, status=400)

    def get(self, request, **where):
        return self.http_method_not_allowed(request)

    def post(self, request, **where):
        try:
            data = json.loads(request.body or b'{}')
        except ValueError:
            data = None
        if not isinstance(data, dict):
            return JsonResponse({'error': 'Pedido inválido. Recarregue a página.'}, status=400)
        return self.answer(request, data, **where)


class CubeDetailView(CubeCall):
    def get(self, request, **where):
        return self.answer(request, {}, **where)

    def post(self, request, **where):
        return self.http_method_not_allowed(request)

    def run(self, player, data, key):
        return cubes.details(key, player)


class CubeCheckView(CubeCall):
    def run(self, player, data):
        return cubes.check(str(data.get('text') or ''))


class CubeFetchView(CubeCall):
    def run(self, player, data):
        found = cubes.fetch(data.get('link'))
        return {**found, **cubes.check(found['text'])}


class CubeSaveView(CubeCall):
    def run(self, player, data):
        cube = cubes.save(player, data.get('name'), data.get('text') or '', data.get('key') or None, data.get('link') or '')
        return {'cube': cubes.saved_dict(cube, player)}


class CubeRemoveView(CubeCall):
    def run(self, player, data, key):
        cubes.remove(player, key)
        return {'ok': True}
