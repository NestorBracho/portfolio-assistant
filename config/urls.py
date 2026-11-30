from django.conf import settings
from django.contrib import admin
from django.urls import path

# The API's routes arrive with the endpoints, from story 1.7 on
urlpatterns = []

# The admin is for browsing messages locally; how production reaches it is decided with stories 2.4 and 4.2
if settings.DEBUG:
    urlpatterns.append(path('admin/', admin.site.urls))
