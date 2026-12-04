"""Get the refresh token of the booking calendar's free/busy-only grant (story 12.2, docs/runbook-calendar.md).

Two steps, with the OAuth client's id, secret and the token endpoint from the settings:

    python manage.py calendar_grant --auth-url <authorization endpoint> --redirect-uri http://localhost:8765
    python manage.py calendar_grant --code <code> --redirect-uri http://localhost:8765

The first prints the consent URL, asking for one free/busy scope with offline access. Nestor opens it, signs in with
the account that owns the booking calendar and agrees; the browser is sent to the redirect URI, which nothing serves,
and its address bar holds `code=…`. The second exchanges that code and prints the refresh token, only when the grant
holds free/busy scopes alone. Nothing is stored: the token goes into the instance's .env by hand.
"""

from urllib.parse import unquote, urlencode

import httpx2
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from assistant.persistence.google_calendar_client import FREEBUSY_SCOPES, exchange

DEFAULT_SCOPE = 'https://www.googleapis.com/auth/calendar.freebusy'
TIMEOUT_SECONDS = 10


class Command(BaseCommand):
    help = "Prints the consent URL of the calendar's free/busy-only grant, or exchanges its code for a refresh token."

    def add_arguments(self, parser):
        step = parser.add_mutually_exclusive_group(required=True)
        step.add_argument('--auth-url', help="Google's OAuth 2.0 authorization endpoint: prints the consent URL")
        step.add_argument('--code', help='The code from the redirect after consent: prints the refresh token')
        parser.add_argument('--redirect-uri', required=True, help='A redirect URI registered on the OAuth client')
        parser.add_argument(
            '--scope', default=DEFAULT_SCOPE, choices=sorted(FREEBUSY_SCOPES), help='The free/busy scope to ask for'
        )

    def handle(self, *args, **options):
        if not settings.GOOGLE_OAUTH_CLIENT_ID:
            raise CommandError('Set GOOGLE_OAUTH_CLIENT_ID first')
        if options['auth_url']:
            query = urlencode(
                {
                    'client_id': settings.GOOGLE_OAUTH_CLIENT_ID,
                    'redirect_uri': options['redirect_uri'],
                    'response_type': 'code',
                    'scope': options['scope'],
                    'access_type': 'offline',
                    'prompt': 'consent',
                }
            )
            separator = '&' if '?' in options['auth_url'] else '?'
            self.stdout.write(f'{options["auth_url"]}{separator}{query}')
            return
        if not (settings.GOOGLE_OAUTH_CLIENT_SECRET and settings.GOOGLE_OAUTH_TOKEN_URL):
            raise CommandError('Set GOOGLE_OAUTH_CLIENT_SECRET and GOOGLE_OAUTH_TOKEN_URL first')
        try:
            grant = exchange(
                httpx2.post,
                settings.GOOGLE_OAUTH_TOKEN_URL,
                {
                    'grant_type': 'authorization_code',
                    # As copied from an address bar, the code may still be percent-encoded
                    'code': unquote(options['code']),
                    'redirect_uri': options['redirect_uri'],
                    'client_id': settings.GOOGLE_OAUTH_CLIENT_ID,
                    'client_secret': settings.GOOGLE_OAUTH_CLIENT_SECRET,
                },
                TIMEOUT_SECONDS,
            )
        except httpx2.HTTPStatusError as error:
            raise CommandError(f'The token endpoint refused the code: HTTP {error.response.status_code}') from None
        except Exception as error:
            raise CommandError(f'The exchange failed: {type(error).__name__}') from None
        self.stdout.write('Granted scopes: ' + (' '.join(sorted(grant.scopes)) or 'none'))
        if not grant.scopes or not grant.scopes <= FREEBUSY_SCOPES:
            raise CommandError(
                'The grant holds more than free/busy. Revoke it in the Google account (Security, third-party access) '
                'and start again, ticking only the free/busy scope'
            )
        if grant.refresh_token is None:
            raise CommandError(
                'No refresh token came back. Revoke the grant in the Google account and start again: Google sends one '
                'only on the first consent'
            )
        self.stdout.write(f'GOOGLE_CALENDAR_REFRESH_TOKEN={grant.refresh_token}')
