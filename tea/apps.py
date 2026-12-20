from django.apps import AppConfig


class TeaConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "tea"

    def ready(self) -> None:
        from .dev_scheduler import start_dev_scheduler
        start_dev_scheduler()
