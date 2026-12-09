import re

from django.conf import settings
from django.contrib import admin
from django.contrib.staticfiles.views import serve
from django.urls import path, re_path

from assistant.api.mcp import McpView
from assistant.api.views import CatalogView, ChatView, HealthView
from config import wiring

urlpatterns = [
    # A lambda, so the runner is looked up per request and built only when first needed
    path('api/chat/', ChatView.as_view(get_runner=lambda: wiring.get_runner()), name='chat'),
    # The page-event catalog the widget loads (story 15.2, AD-37): public, read-only, cacheable
    path('api/catalog/', CatalogView.as_view(get_catalog=lambda: wiring.get_catalog()), name='catalog'),
    path('healthz', HealthView.as_view(), name='healthz'),
    # The public MCP server (story 12.1, AD-31), its server looked up per request like the chat's runner
    path('mcp', McpView.as_view(get_server=lambda: wiring.get_mcp_server()), name='mcp'),
]

# The admin, where Nestor labels conversations (story 4.2) and reviews leads (story 13.2): locally under DEBUG, in
# production with ADMIN_ENABLED, on from phase 4 (AD-36), through an SSM tunnel (nginx refuses /admin and /static).
# gunicorn serves no static files, so the admin's own are served by Django, from the apps' directories, with it:
# `insecure` lets them through with DEBUG off. One user through a tunnel, so no collectstatic step and no new
# dependency. With DEBUG off, LocalAdminOnlyMiddleware
# answers 404 to both unless the Host is localhost or 127.0.0.1
if settings.DEBUG or settings.ADMIN_ENABLED:
    urlpatterns += [
        path('admin/', admin.site.urls),
        re_path(rf'^{re.escape(settings.STATIC_URL.lstrip("/"))}(?P<path>.*)$', serve, {'insecure': True}),
    ]
