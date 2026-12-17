"""List the tools Meko offers today (read only, changes nothing).

Why: Meko renamed or removed its database tools after the 10 Dec tool dump
(amp_compute_list now answers "Unknown tool"). Before any database fix we
need the real names. This asks Meko for its current tool list and saves it.

Run (PowerShell, inside the repo folder):
    python meko_tools.py

Prints every tool name, then the full details of anything about databases,
Postgres, computes, branches, clusters, SQL or allow-lists. Saves everything
to day0_output/tool_schemas_17dec.json. Free; no secrets are printed.
"""

import asyncio
import json
import sys
from pathlib import Path

from shield.meko import MekoClient, root_cause

OUT_FILE = Path("day0_output") / "tool_schemas_17dec.json"
WORDS = ("amp", "compute", "branch", "cluster", "postgres", "database", "sql", "query",
         "allow", "cidr", "endpoint", "ingress")


async def main() -> int:
    async with MekoClient() as meko:
        listing = await meko.session.list_tools()
    tools = [{"name": t.name, "description": t.description or "",
              "input_schema": getattr(t, "inputSchema", None) or {}} for t in listing.tools]
    OUT_FILE.parent.mkdir(exist_ok=True)
    OUT_FILE.write_text(json.dumps(tools, indent=2), encoding="utf-8")

    print(f"Meko offers {len(tools)} tools today:")
    print(", ".join(sorted(t["name"] for t in tools)))
    print("\nDatabase-related tools in detail:")
    for t in sorted(tools, key=lambda x: x["name"]):
        text = (t["name"] + " " + t["description"]).lower()
        if any(word in text for word in WORDS):
            schema = t["input_schema"]
            print(f"\n== {t['name']}")
            print("   " + t["description"].strip().replace("\n", "\n   ")[:900])
            print(f"   arguments: {list((schema.get('properties') or {}).keys())}")
            print(f"   required: {schema.get('required')}")
    print(f"\nSaved to {OUT_FILE}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(asyncio.run(main()))
    except Exception as error:
        print(f"Stopped: {root_cause(error)}")
        sys.exit(1)
