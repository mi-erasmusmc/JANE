"""FastAPI application: mounts web UI, REST API, and the MCP endpoint.

The MCP server (Streamable HTTP) is mounted into this same app so it shares the
SearchService + Tantivy handle (no second index copy). See MODERNIZATION_PLAN.md sections 3-4,
IMPLEMENTATION_NOTES.md section 8.
"""

from __future__ import annotations

import contextlib
import logging
import os

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from .config import settings
from .index_manager import IndexManager
from .logging_metrics import configure_logging
from .mcp.server import build_mcp
from .routes import api, web

try:
    from importlib.resources import files as _files

    _STATIC_DIR = str(_files("jane_server") / "static")
except Exception:  # noqa: BLE001  # pragma: no cover
    _STATIC_DIR = os.path.join(os.path.dirname(__file__), "static")


class _ServiceProxy:
    """Delegates SearchService calls to the current IndexManager service.

    MCP tools are bound before the index is opened (in the lifespan), so resolve lazily.
    """

    def __init__(self, manager: IndexManager) -> None:
        self._manager = manager

    def __getattr__(self, name: str):
        return getattr(self._manager.service, name)


def create_app() -> FastAPI:
    logging.basicConfig(level=logging.INFO)
    configure_logging(settings.log_dir)
    manager = IndexManager(settings.index_path)

    mcp = build_mcp(
        _ServiceProxy(manager),
        max_concurrency=settings.mcp_max_concurrency,
        max_abstract_chars=settings.mcp_max_abstract_chars,
    )
    mcp_app = mcp.streamable_http_app(streamable_http_path="/")

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI):
        try:
            manager.open()
        except Exception:
            logging.getLogger(__name__).exception("Could not open index at %s", settings.index_path)
        async with mcp.session_manager.run():
            yield

    app = FastAPI(title="JANE", lifespan=lifespan)
    app.state.index_manager = manager

    app.include_router(api.router)
    app.include_router(web.router)
    app.mount("/mcp", mcp_app)
    app.mount("/static", StaticFiles(directory=_STATIC_DIR), name="static")
    return app


app = create_app()
