"""Day 0, step 2: save every Meko tool's name, description and input fields.

Read-only. It connects with your API key (Bearer token), asks Meko for its tool
list and writes it to day0_output/tool_schemas.json. It does not create,
change or delete anything in Meko and makes no other calls.

Run (PowerShell, inside the repo folder):
    python day0_dump_schemas.py
"""

import asyncio
import json
import os
import sys
from pathlib import Path

from dotenv import load_dotenv
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

load_dotenv()

MEKO_URL = os.getenv("MEKO_MCP_URL", "https://mcp.mekodata.ai/mcp")
API_KEY = os.getenv("MEKO_API_KEY", "").strip()
OUT_FILE = Path("day0_output") / "tool_schemas.json"


def root_cause(error: BaseException) -> str:
    while isinstance(error, BaseExceptionGroup) and error.exceptions:
        error = error.exceptions[0]
    return f"{type(error).__name__}: {error}"


async def main() -> int:
    if not API_KEY:
        print("No MEKO_API_KEY found in .env.")
        return 1

    headers = {"Authorization": f"Bearer {API_KEY}"}
    try:
        async with streamablehttp_client(MEKO_URL, headers=headers) as (read, write, _):
            async with ClientSession(read, write) as session:
                await session.initialize()
                tools = (await session.list_tools()).tools
    except Exception as error:
        print(f"Could not reach Meko: {root_cause(error)}")
        return 1

    data = [
        {
            "name": tool.name,
            "description": tool.description,
            "input_schema": tool.inputSchema,
        }
        for tool in sorted(tools, key=lambda t: t.name)
    ]
    OUT_FILE.parent.mkdir(exist_ok=True)
    OUT_FILE.write_text(json.dumps(data, indent=2), encoding="utf-8")
    print(f"Saved {len(data)} tool schemas to {OUT_FILE}")
    print("Tell the Contextcon Agent: schemas saved.")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
