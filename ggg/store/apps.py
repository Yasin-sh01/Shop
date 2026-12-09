from django.apps import AppConfig

from .admin_i18n import admin_label


class StoreConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "store"
    verbose_name = admin_label("Marketplace")
