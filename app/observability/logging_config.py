"""
Structured (JSON-lines) logging, configured once at process startup for
both the FastAPI app (app/main.py) and the ARQ worker
(app/queue/worker_settings.py). Deliberately plain stdlib
`logging.Formatter`, not a dependency like structlog -- one small
formatter class is enough to make every log line machine-parseable
(correlation_id-searchable in whatever the deployment's log sink is),
which is the actual requirement in Phase 6, not a particular library.
"""

from __future__ import annotations

import json
import logging
import sys
from datetime import UTC, datetime

_RESERVED = set(logging.LogRecord("", 0, "", 0, "", (), None).__dict__.keys())


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict = {
            "timestamp": datetime.fromtimestamp(record.created, tz=UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        # Any `extra={...}` fields passed to the log call ride along
        # verbatim -- this is how correlation_id/action_id get attached
        # to individual log lines without a special-purpose logging API.
        for key, value in record.__dict__.items():
            if key not in _RESERVED and key not in payload:
                payload[key] = value
        if record.exc_info:
            payload["exc_info"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str)


def configure_logging(level: int = logging.INFO) -> None:
    root = logging.getLogger()
    root.setLevel(level)
    root.handlers.clear()
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    root.addHandler(handler)
