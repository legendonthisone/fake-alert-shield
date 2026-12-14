"""Shared Meko client: the one way every Shield agent talks to Meko.

Why one module: every agent needs the same login (Bearer token), the same
timing log, the same "one conversation per job" habit and the same retry
for Meko's short outages. Writing that once means a fix lands everywhere.

Usage:
    async with MekoClient() as meko:
        conv = await meko.new_conversation(AGENTS["curator"], "title", DATAPACKS["patterns"])
        data = await meko.call("knowledgebase_search", {...})

Design rules from Day 0 (claude/contextcon-agent.md):
- Every Meko call takes 1.1 s or more, so the lookup endpoint never calls
  Meko. This client is for background work only.
- Pattern search uses knowledgebase_search, because context_search does not
  see promoted memories yet (known Meko bug, confirmed 13 Dec 2026).
"""

import asyncio
import json
import os
import time
from typing import Any

from dotenv import load_dotenv
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

DATAPACKS = {
    "signals": "e748b51e-3e55-4d0b-8763-4c46c5a3667d",   # fake-alert-shield-signals
    "patterns": "84ba6708-4547-47cd-8d6a-3ea73fe93b5a",  # fake-alert-shield-patterns
    "test": "ced1d568-62fc-4983-9cc3-c9399b009a54",      # fake-alert-shield-day0-test (throwaway)
}
AGENTS = {
    "intake": "shield-intake",
    "matcher": "shield-pattern-matcher",
    "verdict": "shield-verdict",
    "curator": "shield-curator",
}
DEFAULT_URL = "https://mcp.mekodata.ai/mcp"

# Meko answers like these mean "try again in a moment", not "you did it wrong".
TRANSIENT_HINTS = ("langfuse is unavailable", "please retry", "temporarily unavailable",
                   "timeout", "timed out", "502", "503", "504")
SECRET_WORDS = ("password", "secret", "token", "credential", "dsn", "connection_string", "api_key")


class MekoError(RuntimeError):
    """A Meko tool call failed after its retries."""


def parse(result: Any) -> Any:
    """Turn an MCP tool result into plain Python (JSON if it is JSON, else text)."""
    structured = getattr(result, "structuredContent", None)
    if structured:
        return structured.get("result", structured) if isinstance(structured, dict) and len(structured) == 1 else structured
    texts = [getattr(part, "text", "") for part in getattr(result, "content", []) or []]
    joined = "\n".join(t for t in texts if t)
    try:
        return json.loads(joined)
    except (json.JSONDecodeError, TypeError):
        return joined


def redact(value: Any) -> Any:
    """Copy of value with anything that looks like a secret replaced."""
    if isinstance(value, dict):
        return {k: ("[redacted]" if any(w in k.lower() for w in SECRET_WORDS) else redact(v))
                for k, v in value.items()}
    if isinstance(value, list):
        return [redact(v) for v in value]
    return value


def root_cause(error: BaseException) -> str:
    """Unwrap ExceptionGroups (from the MCP client) to the real message."""
    while isinstance(error, BaseExceptionGroup) and error.exceptions:
        error = error.exceptions[0]
    return f"{type(error).__name__}: {error}"


def is_transient(data: Any) -> bool:
    text = json.dumps(data, default=str).lower() if not isinstance(data, str) else data.lower()
    return any(hint in text for hint in TRANSIENT_HINTS)


class MekoClient:
    def __init__(self, api_key: str | None = None, url: str | None = None,
                 retries: int = 2, retry_wait: float = 3.0, session: Any = None):
        load_dotenv()
        self.api_key = (api_key or os.getenv("MEKO_API_KEY", "")).strip()
        self.url = url or os.getenv("MEKO_MCP_URL", DEFAULT_URL)
        self.retries = retries
        self.retry_wait = retry_wait
        self.session = session  # tests pass a fake session
        self.log: list[dict] = []
        self._stack: list[Any] = []

    async def __aenter__(self) -> "MekoClient":
        if self.session is None:
            if not self.api_key:
                raise MekoError("No MEKO_API_KEY in .env")
            transport = streamablehttp_client(
                self.url, headers={"Authorization": f"Bearer {self.api_key}"}, timeout=60)
            read, write, _ = await transport.__aenter__()
            self._stack.append(transport)
            session = ClientSession(read, write)
            await session.__aenter__()
            self._stack.append(session)
            await session.initialize()
            self.session = session
        return self

    async def __aexit__(self, *exc) -> None:
        while self._stack:
            await self._stack.pop().__aexit__(*exc)

    async def call(self, tool: str, args: dict, step: str = "", raise_on_error: bool = True) -> Any:
        """Call a Meko tool, retrying short outages. Logs time and a redacted copy."""
        attempt = 0
        while True:
            attempt += 1
            start = time.perf_counter()
            try:
                result = await self.session.call_tool(tool, args)
                data, failed = parse(result), bool(getattr(result, "isError", False))
            except Exception as error:  # network trouble counts as transient
                data, failed = {"exception": root_cause(error)}, True
            ms = round((time.perf_counter() - start) * 1000)
            self.log.append({"step": step, "tool": tool, "attempt": attempt, "ms": ms,
                             "error": failed, "args": redact(args), "response": redact(data)})
            if not failed:
                return data
            if attempt <= self.retries and is_transient(data):
                await asyncio.sleep(self.retry_wait * attempt)
                continue
            if raise_on_error:
                raise MekoError(f"{tool} failed: {json.dumps(redact(data), default=str)[:300]}")
            return data

    async def new_conversation(self, agent_id: str, title: str, datapack_id: str) -> str:
        """Open a conversation (one per job; it becomes the decision trace)."""
        data = await self.call("conversation_create",
                               {"agent_id": agent_id, "title": title, "datapack_id": datapack_id},
                               step="conversation_create")
        conv_id = data.get("id") if isinstance(data, dict) else None
        if not conv_id:
            raise MekoError(f"conversation_create gave no id: {str(data)[:200]}")
        return conv_id

    def last_ms(self) -> int:
        return self.log[-1]["ms"] if self.log else 0


def hits(data: Any, *keys: str) -> list:
    """Find the first list of results in a Meko answer, under any of keys."""
    keys = keys or ("results", "knowledge_base", "hits", "items", "documents", "chunks")
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        for key in keys:
            value = data.get(key)
            if isinstance(value, list):
                return value
            if isinstance(value, dict):
                inner = hits(value, *keys)
                if inner:
                    return inner
    return []
