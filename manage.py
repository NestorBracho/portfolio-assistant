#!/usr/bin/env python
"""Django's command-line utility for administrative tasks."""

import os
import sys


def main():
    # One of the two exceptions to AD-11, with config/wsgi.py: Django needs the settings module named before
    # settings load
    os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')  # noqa: TID251
    from django.core.management import execute_from_command_line

    execute_from_command_line(sys.argv)


if __name__ == '__main__':
    main()
