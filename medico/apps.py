from django.apps import AppConfig


class MedicoConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'medico'
    verbose_name = 'Médico do deck'

    def ready(self):
        from django.db.models.signals import pre_delete
        from .rodadas import unlink
        pre_delete.connect(unlink, sender='decks.Deck', dispatch_uid='medico.rodadas')
