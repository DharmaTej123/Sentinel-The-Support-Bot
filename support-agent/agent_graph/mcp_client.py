from __future__ import annotations
import asyncio
import json
import threading
from contextlib import contextmanager
from typing import Any

from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

MCP_SERVER_URL = "http://127.0.0.1:8100/mcp"


def _parse_tool_result(result: Any, tool_name: str) -> Any:
    # mcp 1.x exposes camelCase fields (isError, structuredContent); accept the
    # snake_case spelling too so the client survives SDK renames.
    is_error = getattr(result, "isError", None)
    if is_error is None:
        is_error = getattr(result, "is_error", False)
    if is_error:
        error_text = result.content[0].text if result.content else "unknown MCP tool error"
        raise RuntimeError(f"MCP tool '{tool_name}' failed: {error_text}")
    sc = getattr(result, "structuredContent", None)
    if sc is None:
        sc = getattr(result, "structured_content", None)
    if sc is not None:
        return sc["result"] if "result" in sc else sc
    # Without structured content, FastMCP 1.x serializes a list return value as one
    # text item per element, so parse every item rather than only the first.
    texts = [c.text for c in (result.content or []) if getattr(c, "text", None) is not None]
    if not texts:
        return None
    parsed = [json.loads(t) for t in texts]
    return parsed[0] if len(parsed) == 1 else parsed


# --- One-shot path (opens and tears down a connection per call) ----------------

async def _call_tool_async(tool_name: str, arguments: dict[str, Any]) -> Any:
    async with streamablehttp_client(MCP_SERVER_URL) as (read, write, _):
        async with ClientSession(read, write) as session:
            await session.initialize()
            result = await session.call_tool(tool_name, arguments)
            return _parse_tool_result(result, tool_name)


# --- Persistent session path (one connection reused for many tool calls) -------
#
# A single ticket run makes several MCP calls (retriever + post_message +
# escalation/status). Opening a fresh event loop and HTTP/MCP session per call
# is slow and fragile, so a run can open one persistent session and route all
# of its calls through it. The session lives on a dedicated background thread
# with its own event loop; call_mcp_tool transparently reuses it when the
# current thread has an active session.


_STOP = object()


class _PersistentMCPSession:
    """Owns one MCP session on a dedicated thread + event loop and runs tool
    calls on it synchronously from the caller's thread.

    The MCP client context managers use anyio cancel scopes, which must be
    entered and exited in the *same* task. So a single long-lived task (_serve)
    opens the session, processes tool calls from a queue, and closes it; callers
    only hand requests to that task.
    """

    def __init__(self) -> None:
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._loop.run_forever, daemon=True)
        self._queue: asyncio.Queue | None = None
        self._serve_future = None

    async def _serve(self, ready: asyncio.Future) -> None:
        try:
            async with streamablehttp_client(MCP_SERVER_URL) as (read, write, _):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    ready.set_result(None)
                    while True:
                        item = await self._queue.get()
                        if item is _STOP:
                            break
                        tool_name, arguments, reply = item
                        try:
                            result = await session.call_tool(tool_name, arguments)
                            reply.set_result(_parse_tool_result(result, tool_name))
                        except Exception as exc:  # surface tool errors to the caller
                            reply.set_exception(exc)
        except Exception as exc:
            if not ready.done():
                ready.set_exception(exc)
            else:
                raise

    def start(self) -> None:
        self._thread.start()

        async def _begin():
            self._queue = asyncio.Queue()
            ready = self._loop.create_future()
            self._serve_future = asyncio.ensure_future(self._serve(ready))
            await ready

        asyncio.run_coroutine_threadsafe(_begin(), self._loop).result(timeout=30)

    def call(self, tool_name: str, arguments: dict[str, Any]) -> Any:
        async def _enqueue():
            reply = self._loop.create_future()
            await self._queue.put((tool_name, arguments, reply))
            return await reply

        return asyncio.run_coroutine_threadsafe(_enqueue(), self._loop).result()

    def stop(self) -> None:
        try:
            async def _end():
                await self._queue.put(_STOP)
                await self._serve_future

            asyncio.run_coroutine_threadsafe(_end(), self._loop).result(timeout=30)
        finally:
            # Let httpx/anyio finish their background tasks and async generators
            # before the loop closes; otherwise Python warns about destroyed tasks.
            async def _drain():
                pending = [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]
                for t in pending:
                    t.cancel()
                await asyncio.gather(*pending, return_exceptions=True)
                await self._loop.shutdown_asyncgens()

            try:
                asyncio.run_coroutine_threadsafe(_drain(), self._loop).result(timeout=10)
            except Exception:
                pass
            self._loop.call_soon_threadsafe(self._loop.stop)
            self._thread.join(timeout=5)
            self._loop.close()


_active_sessions: dict[int, _PersistentMCPSession] = {}
_active_lock = threading.Lock()


@contextmanager
def mcp_session():
    """Open one persistent MCP session for the current thread. All
    call_mcp_tool invocations made on this thread while the context is active
    reuse the single underlying connection."""
    tid = threading.get_ident()
    session = _PersistentMCPSession()
    session.start()
    with _active_lock:
        _active_sessions[tid] = session
    try:
        yield
    finally:
        with _active_lock:
            _active_sessions.pop(tid, None)
        session.stop()


def call_mcp_tool(tool_name: str, arguments: dict[str, Any]) -> Any:
    """Call an MCP tool. If the current thread has an active mcp_session(),
    the call reuses that connection; otherwise a one-shot connection is used."""
    with _active_lock:
        session = _active_sessions.get(threading.get_ident())
    if session is not None:
        return session.call(tool_name, arguments)
    return asyncio.run(_call_tool_async(tool_name, arguments))
