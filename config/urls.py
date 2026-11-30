from django.conf import settings
from django.contrib import admin
from django.contrib.staticfiles.urls import staticfiles_urlpatterns
from django.urls import path

from assistant.api.views import ChatView, HealthView
from config import wiring

urlpatterns = [
    # A lambda, so the runner is looked up per request and built only when first needed
    path('api/chat/', ChatView.as_view(get_runner=lambda: wiring.get_runner()), name='chat'),
    path('healthz', HealthView.as_view(), name='healthz'),
]

# The admin is for browsing messages locally; how production reaches it is decided with stories 2.4 and 4.2
# gunicorn serves no static files, so the admin's own are served by Django, also only under DEBUG
if settings.DEBUG:
    urlpatterns.append(path('admin/', admin.site.urls))
    urlpatterns += staticfiles_urlpatterns()
