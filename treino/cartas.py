"""TREINO: criar cartas. O jogador inventa uma carta (ou mexe numa que existe) e a testa na mesa de treino.

A carta vira um Card de verdade, da "colecao" cards.INVENTED, para a mesa tratar igual a qualquer outra;
`Card.objects` nao a enxerga, entao ela nunca aparece em busca, deck, draft ou laboratorio. O desenho e
feito no navegador (static/js/cartas.js) e chega pronto; aqui ele e conferido e gravado de novo.
"""
import base64
import binascii
import io
import json
import re
import time
import uuid

from django.db import transaction
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views import View

from accounts.views import get_current_player
from cards.models import INVENTED, Card

from .models import Drawing, Invention
from .tables import TrainingError
from .views import PlayerMixin, brief, fail

MOST = 60                # cartas por pessoa
BODY_LIMIT = 2_000_000
FACE, ART = (672, 936), (626, 458)
# (valor da linha de tipo, na ordem em que sai na carta; nome na pagina)
TYPES = [('Artifact', 'Artefato'), ('Enchantment', 'Encantamento'), ('Land', 'Terreno'), ('Planeswalker', 'Planeswalker'),
         ('Creature', 'Criatura'), ('Instant', 'Mágica instantânea'), ('Sorcery', 'Feitiço')]
SYMBOL = r'\d{1,2}|[WUBRGCXS]|[WUBRG]/[WUBRGP]|2/[WUBRG]'
_COST = re.compile(r'\{(%s)\}|(\d{1,2}|[WUBRGCXS])' % SYMBOL)


def cost_of(text):
    """'2gg' ou '{2}{G}{G}' -> '{2}{G}{G}'. None quando nao da para entender."""
    text = re.sub(r'\s+', '', str(text or '')).upper()
    out, at = [], 0
    while at < len(text):
        found = _COST.match(text, at)
        if not found or len(out) >= 12:
            return None
        out.append('{%s}' % (found.group(1) or found.group(2)))
        at = found.end()
    return ''.join(out)


def value_of(cost):
    total = 0
    for symbol in re.findall(r'\{([^}]+)\}', cost):
        total += int(symbol) if symbol.isdigit() else 0 if symbol == 'X' else 2 if symbol[0] == '2' else 1
    return total


def colors_of(text):
    found = set(''.join(re.findall(r'\{([^}]+)\}', (text or '').upper())))
    return ','.join(color for color in 'WUBRG' if color in found)


def line(value, size):
    return ' '.join(str(value or '').split())[:size]


def fields_of(data):
    """Os campos do Card a partir do que veio da pagina. Levanta TrainingError com a frase para o jogador."""
    name = line(data.get('name'), 60).replace('//', '/')
    if not name:
        raise TrainingError('Dê um nome para a carta.')
    given = data.get('types') if isinstance(data.get('types'), list) else []
    types = [key for key, _ in TYPES if key in given]
    if not types:
        raise TrainingError('Escolha pelo menos um tipo.')
    if len(types) > 1 and {'Instant', 'Sorcery'} & set(types):
        raise TrainingError('Mágica instantânea e feitiço não se misturam com outro tipo.')
    cost = cost_of(data.get('cost'))
    if cost is None:
        raise TrainingError('Não entendi o custo. Use números e as letras W, U, B, R, G e C, por exemplo 2GG.')
    text = '\n'.join(line(row, 400) for row in str(data.get('text') or '')[:1200].splitlines() if row.strip())
    subtypes = line(data.get('subtypes'), 60)
    numbers = {}
    for key, label, asked in (('power', 'o poder', 'Creature' in types), ('toughness', 'a resistência', 'Creature' in types),
                              ('loyalty', 'a lealdade', 'Planeswalker' in types)):
        number = line(data.get(key), 10) if asked else ''
        if asked and not re.fullmatch(r'-?\d{1,3}|\*|X|\d{1,2}\+\*', number):
            raise TrainingError('Diga %s da carta: um número ou *.' % label)
        numbers[key] = number or None
    return {'name': name, 'mana_cost': cost, 'cmc': value_of(cost), 'oracle_text': text, **numbers,
            'type_line': ('Legendary ' if data.get('legendary') is True else '') + ' '.join(types) + (' — ' + subtypes if subtypes else ''),
            'colors': colors_of(cost), 'color_identity': colors_of(cost + text)}


def picture(value, size):
    """Imagem em data: vinda da pagina -> JPEG refeito aqui, no tamanho certo."""
    from PIL import Image
    try:
        head, _, raw = str(value or '').partition(',')
        if not head.startswith('data:image/'):
            raise ValueError
        image = Image.open(io.BytesIO(base64.b64decode(raw, validate=True)), formats=('JPEG', 'PNG'))
        if image.width * image.height > 4_000_000:
            raise ValueError
        out = io.BytesIO()
        image.convert('RGB').resize(size, Image.LANCZOS).save(out, 'JPEG', quality=86, optimize=True)
        return out.getvalue()
    except (ValueError, OSError, binascii.Error, SyntaxError, Image.DecompressionBombError):
        raise TrainingError('Não consegui ler a imagem da carta. Tente outra.')


def forget(card_id):
    """A copia em memoria de uma carta que mudou."""
    from realtime.consumers import _card_cache
    _card_cache.pop(card_id, None)


def store(player, data, found=None):
    """Cria ou atualiza. Carta que ja esta em alguma mesa fica como estava la: a edicao vira outra linha."""
    from game.models import GameObject
    fields = fields_of(data)
    face, art = picture(data.get('face'), FACE), picture(data['art'], ART) if data.get('art') else None
    if found is None and Invention.objects.filter(owner=player, removed_at=None).count() >= MOST:
        raise TrainingError('Você já tem %d cartas criadas. Apague alguma antes.' % MOST)
    with transaction.atomic():
        card = found.card if found and not GameObject.objects.filter(card=found.card).exists() else Card(
            scryfall_id=uuid.uuid4(), oracle_id=uuid.uuid4(), set_code=INVENTED, set_name='Cartas criadas pelo grupo',
            rarity='special', commander_legal='not_legal', digital=True)
        for key, value in fields.items():
            setattr(card, key, value)
        card.save()
        address = '/treino/cartas/img/%d-%d.jpg' % (card.id, int(time.time() * 1000))
        Card.every.filter(pk=card.pk).update(image_small=address, image_normal=address, image_large=address)
        Drawing.objects.update_or_create(card=card, defaults={'face': face, 'art': art})
        made = found or Invention(owner=player)
        made.card, made.art_credit = card, line(data.get('credit'), 120) if art else ''
        made.save()
    forget(card.id)
    return made


def standing():
    return Invention.objects.filter(removed_at=None).select_related('card', 'owner')


def form_of(card):
    """O que a pagina de edicao precisa saber de uma carta (inventada ou de verdade)."""
    front = lambda text: (text or '').split(' // ')[0]
    kind, _, subtypes = front(card.type_line).partition(' — ')
    return {'name': front(card.name), 'cost': front(card.mana_cost), 'types': [key for key, _ in TYPES if key in kind.split()],
            'legendary': 'Legendary' in kind, 'subtypes': subtypes, 'text': (card.oracle_text or '').split('\n//\n')[0],
            'power': card.power or '', 'toughness': card.toughness or '', 'loyalty': card.loyalty or ''}


def art_of(card):
    """A arte de uma carta de verdade, sem a moldura."""
    url = card.image_normal or ''
    return re.sub(r'/(normal|small|large)/', '/art_crop/', url, count=1) if 'scryfall' in url else ''


class CardsView(View):
    def get(self, request):
        player = get_current_player(request)
        if not player:
            return redirect('login')
        return render(request, 'treino/cartas.html', {'player': player, 'made': list(standing())})


class EditorView(View):
    """Pagina de criar (nova, ou ?de= uma carta criada pelo grupo) e de editar."""
    def get(self, request, invention_id=None):
        player = get_current_player(request)
        if not player:
            return redirect('login')
        data, found = {'save': request.path}, None
        if invention_id:
            found = get_object_or_404(standing(), pk=invention_id, owner=player)
        elif request.GET.get('de'):
            try:
                found = standing().filter(pk=uuid.UUID(request.GET['de'])).first()
            except ValueError:
                found = None
        if found:
            data['card'] = form_of(found.card)
            data['credit'] = found.art_credit
            if Drawing.objects.filter(card=found.card).exclude(art=None).exists():
                data['art'] = found.card.image_normal.replace('/img/', '/arte/')
        return render(request, 'treino/carta.html', {'player': player, 'data': data, 'types': TYPES, 'editing': bool(invention_id)})

    def post(self, request, invention_id=None):
        player = get_current_player(request)
        if not player:
            return fail('Entre com o seu perfil.', 403)
        try:
            if int(request.META.get('CONTENT_LENGTH') or 0) > BODY_LIMIT:
                return fail('A imagem ficou grande demais. Tente outra.')
            data = json.loads(request.body or b'{}')
        except ValueError:
            return fail('Não deu certo. Tente de novo.')
        if not isinstance(data, dict):
            return fail('Não deu certo. Tente de novo.')
        found = get_object_or_404(standing(), pk=invention_id, owner=player) if invention_id else None
        try:
            made = store(player, data, found)
        except TrainingError as error:
            return fail(str(error))
        return JsonResponse({'id': str(made.id), 'card': made.card_id})


class DropView(PlayerMixin, View):
    def post(self, request, invention_id):
        found = get_object_or_404(standing(), pk=invention_id, owner=self.player)
        found.removed_at = timezone.now()       # a carta fica para as mesas e situacoes que ja a usam
        found.save(update_fields=['removed_at'])
        return JsonResponse({'ok': True})


class ListView(PlayerMixin, View):
    """As criadas, para a pagina da mesa de treino escolher."""
    def get(self, request):
        return JsonResponse({'cards': [{**brief(item.card), 'by': item.owner.nickname} for item in standing()]})


class BaseView(PlayerMixin, View):
    """Uma carta que existe, para servir de ponto de partida."""
    def get(self, request):
        asked = request.GET.get('card') or ''
        card = Card.objects.filter(pk=int(asked)).first() if re.fullmatch(r'\d{1,9}', asked) else None
        if card is None:
            return fail('Carta não encontrada.', 404)
        return JsonResponse({'card': form_of(card), 'art': art_of(card), 'credit': card.name.split(' // ')[0]})


class PictureView(View):
    part = 'face'

    def get(self, request, card_id, stamp):
        data = Drawing.objects.filter(card_id=card_id).values_list(self.part, flat=True).first()
        if not data:
            raise Http404
        answer = HttpResponse(bytes(data), content_type='image/jpeg')
        answer['Cache-Control'] = 'private, max-age=31536000, immutable'
        answer['X-Content-Type-Options'] = 'nosniff'
        return answer
