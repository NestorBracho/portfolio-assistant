from django.apps import AppConfig


class PersistenceConfig(AppConfig):
    """The Django app that holds the ORM models, migrations, admin and management commands."""

    name = 'assistant.persistence'
    label = 'persistence'
