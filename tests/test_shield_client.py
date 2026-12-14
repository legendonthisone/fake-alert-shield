"""Offline checks for the shared Meko client and the database SSL settings."""

import asyncio
import json
import ssl
from types import SimpleNamespace

import pytest

from shield.db import ssl_context
from shield.meko import MekoClient, MekoError, hits, is_transient, parse, redact


def result(payload, error=False):
    return SimpleNamespace(content=[SimpleNamespace(text=json.dumps(payload))], isError=error,
                           structuredContent=None)


class FakeSession:
    def __init__(self, answers):
        self.answers = list(answers)
        self.calls = []

    async def call_tool(self, tool, args):
        self.calls.append((tool, args))
        return self.answers.pop(0)


def run(coro):
    return asyncio.run(coro)


def test_parse_and_hits():
    assert parse(result({"results": [{"a": 1}]})) == {"results": [{"a": 1}]}
    assert hits({"results": [{"a": 1}]}) == [{"a": 1}]
    assert hits({"knowledge_base": {"results": [1, 2]}}) == [1, 2]
    assert hits("nothing") == []


def test_redact_hides_secrets():
    assert redact({"password": "x", "nested": [{"api_key": "y", "ok": 1}]}) == \
        {"password": "[redacted]", "nested": [{"api_key": "[redacted]", "ok": 1}]}


def test_retries_a_short_outage_then_succeeds():
    session = FakeSession([result({"error": "Langfuse is unavailable. Please retry"}, error=True),
                           result({"id": "conv-1"})])

    async def go():
        async with MekoClient(session=session, retry_wait=0) as meko:
            return await meko.new_conversation("shield-curator", "t", "dp"), meko.log

    conv_id, log = run(go())
    assert conv_id == "conv-1"
    assert [entry["attempt"] for entry in log] == [1, 2]
    assert is_transient("Langfuse is unavailable")


def test_real_errors_are_not_retried():
    session = FakeSession([result({"error": "conversation_id_required"}, error=True)])

    async def go():
        async with MekoClient(session=session, retry_wait=0) as meko:
            await meko.call("datapack_list", {})

    with pytest.raises(MekoError):
        run(go())
    assert len(session.calls) == 1


def test_ssl_modes():
    require = ssl_context("require")
    assert require.verify_mode == ssl.CERT_NONE and not require.check_hostname
    with pytest.raises(ValueError):
        ssl_context("disable")  # never plain text
    with pytest.raises(ValueError):
        ssl_context("verify-full", ca_file="")
