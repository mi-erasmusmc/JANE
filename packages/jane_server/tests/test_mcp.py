import asyncio

import pytest
from jane_server.mcp.server import build_mcp
from mcp.server.mcpserver.exceptions import ToolError


class _StubService:
    def suggest_journals(self, text, filters):
        return []

    def suggest_authors(self, text, filters):
        return []

    def find_similar_papers(self, text, filters, count=20):
        return []

    def find_author_emails(self, author, coauthors):
        return []


def test_mcp_registers_expected_tools():
    mcp = build_mcp(_StubService())
    tools = asyncio.run(mcp.list_tools())
    names = {t.name for t in tools}
    assert names == {
        "suggest_journals",
        "suggest_authors",
        "find_similar_papers",
        "find_author_emails",
    }


def _call(mcp, name, **args):
    return asyncio.run(mcp.call_tool(name, args))


def test_mcp_rejects_overlong_text():
    mcp = build_mcp(_StubService(), max_abstract_chars=10)
    with pytest.raises(ToolError, match="Text too long"):
        _call(mcp, "suggest_journals", text="x" * 11)
    _call(mcp, "suggest_journals", text="x" * 10)


def test_mcp_concurrency_cap_rejects_when_busy():
    import threading

    started, release = threading.Event(), threading.Event()

    class _Blocking(_StubService):
        def suggest_journals(self, text, filters):
            started.set()
            release.wait(5)
            return []

    mcp = build_mcp(_Blocking(), max_concurrency=1)

    async def scenario():
        first = asyncio.ensure_future(mcp.call_tool("suggest_journals", {"text": "a"}))
        while not started.is_set():
            await asyncio.sleep(0.01)
        with pytest.raises(ToolError, match="Server busy"):
            await mcp.call_tool("suggest_journals", {"text": "b"})
        release.set()
        await first

    asyncio.run(scenario())
