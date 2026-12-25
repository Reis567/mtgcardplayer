from django.apps import AppConfig


class TorneioConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'torneio'
    verbose_name = 'Torneios'

    def ready(self):
        from . import bridge
        bridge.listen_games()
