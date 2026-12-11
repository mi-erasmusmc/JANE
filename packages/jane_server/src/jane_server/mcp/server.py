"""MCP server (MCPServer / FastMCP, Streamable HTTP), mounted into the FastAPI app.

Tools: suggest_journals, suggest_authors, find_similar_papers (open);
find_author_emails (open, keeps disambiguation). All delegate to
the shared SearchService. See IMPLEMENTATION_NOTES.md section 8.
"""

from __future__ import annotations

import contextlib
import threading
from collections.abc import Iterator

from jane_core.filters import Filters
from jane_core.search_service import MAX_PAPER_RESULTS, SearchService
from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from ..logging_metrics import log_metrics


class ServerBusy(ToolError):
    pass


class TextTooLong(ToolError):
    pass


def build_mcp(
    search_service: SearchService,
    max_concurrency: int = 4,
    max_abstract_chars: int = 10_000,
) -> MCPServer:
    """Return the configured MCPServer bound to the shared SearchService.

    Throttling: at most ``max_concurrency`` tool calls run at once (others are rejected as
    busy) and pasted text is capped at ``max_abstract_chars``. Per-IP rate limiting is left to
    the reverse proxy.
    """
    mcp = MCPServer(
        name="JANE",
        instructions=(
            "JANE (Journal/Author Name Estimator) finds PubMed journals, authors and "
            "similar papers for a pasted title/abstract. Paste the manuscript text; JANE "
            "ranks recent PubMed journals and authors by how well their articles match."
        ),
    )
    slots = threading.BoundedSemaphore(max_concurrency)

    @contextlib.contextmanager
    def _guard(text: str | None = None) -> Iterator[None]:
        if text is not None and len(text) > max_abstract_chars:
            raise TextTooLong(f"Text too long ({len(text)} > {max_abstract_chars} characters).")
        if not slots.acquire(blocking=False):
            raise ServerBusy("Server busy; please retry shortly.")
        try:
            yield
        finally:
            slots.release()

    @mcp.tool(
        description=(
            "Suggest the PubMed journals whose recent articles are most similar to the "
            "given manuscript title/abstract. Returns journals ranked by a confidence "
            "score (summed similarity, normalized to probabilities). Each journal also has "
            "'citedness': its 2-year mean citedness from OpenAlex (average citations per recent "
            "article, similar to the Impact Factor), or null if unknown."
        )
    )
    def suggest_journals(text: str, ctx: Context) -> list[dict]:
        with _guard(text), log_metrics("mcp_suggest_journals") as m:
            results = search_service.suggest_journals(text, Filters())
            m["results"] = len(results)
            return [j.model_dump() for j in results]

    @mcp.tool(
        description=(
            "Suggest the authors whose recent PubMed articles are most similar to the "
            "given manuscript title/abstract. Returns authors ranked by confidence score."
        )
    )
    def suggest_authors(text: str, ctx: Context) -> list[dict]:
        with _guard(text), log_metrics("mcp_suggest_authors") as m:
            results = search_service.suggest_authors(text, Filters())
            m["results"] = len(results)
            return [a.model_dump() for a in results]

    @mcp.tool(
        description=(
            "Find the PubMed papers most similar to the given manuscript title/abstract. "
            "Returns up to `count` papers (pmid, title, authors, journal, year, score)."
        )
    )
    def find_similar_papers(text: str, ctx: Context, count: int = 20) -> list[dict]:
        if count < 0 or count > MAX_PAPER_RESULTS:
            raise ToolError(f"count must be between 0 and {MAX_PAPER_RESULTS}")
        with _guard(text), log_metrics("mcp_find_similar_papers") as m:
            results = search_service.find_similar_papers(text, Filters(), count=count)
            m["results"] = len(results)
            return [p.model_dump() for p in results]

    @mcp.tool(
        description=(
            "Find e-mail addresses for an author of recent PubMed papers. To disambiguate, "
            "you MUST provide `coauthors` (names of co-authors on the author's papers); "
            "without co-authors no results are returned. Returns e-mail addresses with the "
            "year and pmid where each was found."
        )
    )
    def find_author_emails(author: str, coauthors: list[str], ctx: Context) -> list[dict]:
        with _guard(), log_metrics("mcp_find_author_emails") as m:
            results = search_service.find_author_emails(author, coauthors)
            m["results"] = len(results)
            return [e.model_dump() for e in results]

    return mcp
