from django.apps import AppConfig


class EvalsConfig(AppConfig):
    """Phase 3's evaluation suite (AD-21): above `config`. Nothing in `assistant` or `config` imports it; settings only
    name it in INSTALLED_APPS."""

    name = 'evals'
