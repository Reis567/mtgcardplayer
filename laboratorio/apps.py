from django.apps import AppConfig


class LaboratorioConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'laboratorio'
    verbose_name = 'Laboratório de decks'

    def ready(self):
        from django.db.models.signals import pre_delete
        from .evidence import remember
        pre_delete.connect(remember, sender='laboratorio.Experiment', dispatch_uid='laboratorio.remember')
