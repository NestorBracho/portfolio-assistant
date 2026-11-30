"""The WSGI entry point gunicorn serves (deploy/Dockerfile)."""

import os

from django.core.wsgi import get_wsgi_application

# One of the two exceptions to AD-11, with manage.py: Django needs the settings module named before settings load
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')  # noqa: TID251

application = get_wsgi_application()
