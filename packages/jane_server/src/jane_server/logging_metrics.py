"""Metrics-only structured logging (decision #19): timestamp, endpoint, result counts,
latency, status. NO raw query text. Emitted as a single structured log line per request.
"""

from __future__ import annotations

import contextlib
import logging
import os
import time
from collections.abc import Iterator
from logging.handlers import RotatingFileHandler

logger = logging.getLogger("jane.metrics")

# Rotating file defaults for the application log.
LOG_FILENAME = "jane.log"
_MAX_BYTES = 10 * 1024 * 1024
_BACKUP_COUNT = 5


def configure_logging(log_dir: str = "") -> None:
    """Log to the console and, when ``log_dir`` is set, to a rotating ``jane.log`` there.

    Feature-usage metrics (one ``endpoint=… status=… results=… latency_ms=…`` line per
    request) propagate to the root logger, so they end up in the same file.
    """
    root = logging.getLogger()
    for handler in list(root.handlers):
        root.removeHandler(handler)
    formatter = logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s")
    handlers: list[logging.Handler] = [logging.StreamHandler()]
    if log_dir:
        os.makedirs(log_dir, exist_ok=True)
        handlers.append(
            RotatingFileHandler(
                os.path.join(log_dir, LOG_FILENAME), maxBytes=_MAX_BYTES, backupCount=_BACKUP_COUNT
            )
        )
    for handler in handlers:
        handler.setFormatter(formatter)
        root.addHandler(handler)
    root.setLevel(logging.INFO)


@contextlib.contextmanager
def log_metrics(endpoint: str) -> Iterator[dict]:
    """Context manager that logs endpoint, latency, result count and status.

    Yields a mutable dict; set ``m["results"]`` to record the result count. Never log the
    query text.
    """
    data: dict = {"results": 0}
    start = time.perf_counter()
    status = "ok"
    try:
        yield data
    except Exception:
        status = "error"
        raise
    finally:
        latency_ms = (time.perf_counter() - start) * 1000.0
        logger.info(
            "endpoint=%s status=%s results=%s latency_ms=%.1f",
            endpoint,
            status,
            data.get("results", 0),
            latency_ms,
        )
