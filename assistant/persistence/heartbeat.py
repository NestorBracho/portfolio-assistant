"""The heartbeat to the monitor (Healthchecks.io): a job pings its check only when it succeeded (AD-13).

The monitor expects one ping a night and emails Nestor when one is missing, so a job that fails, or never runs, raises
the alert by staying silent. `ping` never raises: a ping that cannot be sent leaves the job's own outcome as it was,
and the missing ping raises the alert anyway. The check URL is a capability (anyone holding it can ping the check),
so it is never logged.
"""

import logging
import urllib.request
from urllib.parse import urlsplit

TIMEOUT_SECONDS = 10

logger = logging.getLogger('assistant.persistence.heartbeat')


def ping(url):
    """One GET to `url`; nothing when `url` is empty. Logs `heartbeat not sent` with the error's class on failure."""
    if not url:
        return
    try:
        if urlsplit(url).scheme not in {'http', 'https'}:
            raise ValueError('the check URL must be http or https')
        request = urllib.request.Request(url, method='GET')
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS):
            pass
    except Exception as error:  # Never raises: the job's outcome is already decided
        logger.warning('heartbeat not sent', extra={'event': 'heartbeat_not_sent', 'error_kind': type(error).__name__})
