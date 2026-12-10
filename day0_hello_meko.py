"""Day 0 hello world for Fake Alert Shield.

Connects to the Meko MCP server with your API key, lists the tools your
account can use, and lists your datapacks. It reads and prints only. It does
not create, change or delete anything in Meko.

Run (PowerShell, inside the repo folder):
    py -m pip install -r requirements.txt
    copy .env.example .env      (then paste your Meko API key into .env)
    py day0_hello_meko.py
"""

import asyncio
import json
import os
import sys

from dotenv import load_dotenv
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

load_dotenv()

MEKO_URL = os.getenv("MEKO_MCP_URL", "https://mcp.mekodata.ai/mcp")
API_KEY = os.getenv("MEKO_API_KEY", "").strip()

# Day 0 (10 Dec) showed Meko accepts the key as a Bearer token, so that goes
# first. The "API_KEY" header from Meko's Claude Code docs stays as a fallback.
HEADER_STYLES = [
    ("Bearer token", lambda key: {"Authorization": f"Bearer {key}"}),
    ("API_KEY header", lambda key: {"API_KEY": key}),
]


def short(result) -> str:
    """Turn an MCP tool result into short printable text."""
    parts = []
    for item in getattr(result, "content", []) or []:
        text = getattr(item, "text", None)
        if text is not None:
            parts.append(text)
    joined = "\n".join(parts)
    try:
        return json.dumps(json.loads(joined), indent=2)[:3000]
    except (ValueError, TypeError):
        return joined[:3000]


def root_cause(error: BaseException) -> str:
    """Unwrap grouped async errors so the real cause (for example 401) shows."""
    while isinstance(error, BaseExceptionGroup) and error.exceptions:
        error = error.exceptions[0]
    return f"{type(error).__name__}: {error}"


async def run(headers: dict) -> None:
    async with streamablehttp_client(MEKO_URL, headers=headers) as (read, write, _):
        async with ClientSession(read, write) as session:
            await session.initialize()

            tools = (await session.list_tools()).tools
            names = sorted(tool.name for tool in tools)
            print(f"\nConnected. {len(names)} tools available:")
            for name in names:
                print(f"  - {name}")

            amp = [n for n in names if n.startswith("amp") or "database" in n]
            print(f"\nAMP / database tools visible: {amp or 'none'}")

            # Meko asks for a conversation_id on most calls (seen on Day 0),
            # so this read-only check only proves the call is reachable.
            print("\nDatapack list call (may ask for a conversation_id):")
            result = await session.call_tool("datapack_list", {})
            print(short(result))


async def main() -> int:
    if not API_KEY:
        print("No MEKO_API_KEY found. Copy .env.example to .env and paste your key.")
        return 1

    last_error = None
    for label, make_headers in HEADER_STYLES:
        try:
            print(f"Trying {label} ...")
            await run(make_headers(API_KEY))
            print(f"\nDay 0 hello world passed using the {label}.")
            print(f"Tell the Contextcon Agent: header style = {label}")
            return 0
        except Exception as error:  # report and try the next header style
            last_error = root_cause(error)
            print(f"  {label} did not work: {last_error}")

    print(f"\nBoth header styles failed. Last error: {last_error}")
    print("Check the key in .env, then send the Contextcon Agent the error text (never the key).")
    return 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
