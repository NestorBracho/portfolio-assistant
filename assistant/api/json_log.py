"""Log records as JSON lines, the one log format of the API (spine conventions: Logging).

Each line holds the record's time, level, logger and message, plus the keys passed with `extra`. Only extra values
that serialise to JSON are kept, so objects such as the `request` that Django attaches to its own records never
reach a line. The exception text of `exc_info` is not written either: an exception message can carry visitor text.
"""

import json
import logging
from datetime import UTC, datetime

# The attributes every LogRecord has; whatever else a record holds came from `extra`
_STANDARD_ATTRIBUTES = frozenset(logging.makeLogRecord({}).__dict__) | {'message', 'asctime', 'taskName'}


def _serialisable(value):
    try:
        json.dumps(value, allow_nan=False)
    except (TypeError, ValueError):
        return False
    return True


def _utc_iso(timestamp):
    return datetime.fromtimestamp(timestamp, UTC).isoformat(timespec='milliseconds').replace('+00:00', 'Z')


class JsonFormatter(logging.Formatter):
    def format(self, record):
        line = {
            'time': _utc_iso(record.created),
            'level': record.levelname,
            'logger': record.name,
            'message': record.getMessage(),
        }
        for key, value in record.__dict__.items():
            if key not in _STANDARD_ATTRIBUTES and key not in line and _serialisable(value):
                line[key] = value
        return json.dumps(line, ensure_ascii=False, allow_nan=False)
