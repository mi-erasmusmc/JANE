"""Run the server using host/port from settings: ``python -m jane_server``."""

import uvicorn

from .config import settings

if __name__ == "__main__":
    # log_config=None leaves logging to jane_server.logging_metrics.configure_logging.
    uvicorn.run("jane_server.app:app", host=settings.host, port=settings.port, log_config=None)
