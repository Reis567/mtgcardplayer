"""Tratamento das fotos de perfil."""
from io import BytesIO

from django.core.files.base import ContentFile
from PIL import Image, ImageOps

MAX_UPLOAD_BYTES = 8 * 1024 * 1024
PHOTO_SIDE = 512


def process_photo(file_obj):
    """Devolve a foto como JPEG quadrado de ate 512px (corte central).

    Levanta ValueError se o arquivo nao for uma imagem valida.
    """
    try:
        image = Image.open(file_obj)
        image = ImageOps.exif_transpose(image)
        image = image.convert('RGB')
    except Exception as exc:  # Pillow levanta varios tipos para arquivo invalido
        raise ValueError('Arquivo de imagem invalido') from exc

    side = min(image.size)
    left = (image.width - side) // 2
    top = (image.height - side) // 2
    image = image.crop((left, top, left + side, top + side))
    if side > PHOTO_SIDE:
        image = image.resize((PHOTO_SIDE, PHOTO_SIDE), Image.LANCZOS)

    buffer = BytesIO()
    image.save(buffer, format='JPEG', quality=86, optimize=True)
    return ContentFile(buffer.getvalue())
