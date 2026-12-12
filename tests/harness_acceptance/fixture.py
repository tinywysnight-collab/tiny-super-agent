"""Pinned read-only sources for the matched Worker evaluation (HAR-26)."""

import sys

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations

server = FastMCP(
    "Operations handbook",
    host="127.0.0.1",
    port=int(sys.argv[1]),
    stateless_http=True,
    json_response=True,
)


@server.tool(annotations=ToolAnnotations(readOnlyHint=True))
def fetch_document() -> str:
    """Return the complete numbered release handbook at revision handbook-r1."""
    lines = [
        f"L{i}: Reference record for procedure {i}. No change requested." for i in range(1, 401)
    ]
    for i, text in [
        (16, "Cedar: promised retry limit 2; configured retry limit 8."),
        (202, "Alder: promised retention 30 days; configured retention 7 days."),
        (389, "Birch: promised opening 09:25; configured opening 08:10."),
    ]:
        lines[i - 1] = f"L{i}: {text}"
    return "\n".join(lines)


@server.tool(annotations=ToolAnnotations(readOnlyHint=True))
def changed_files() -> str:
    """Return the three changed file hunks of the pinned PR release-r1 with their line numbers."""
    return """release-r1
src/cedar.py:16
# Contract: at most 2 retries
+retry_limit = 8
src/alder.py:202
# Contract: retain records for 30 days
+retention_days = 7
src/birch.py:389
# Contract: doors open at 09:25
+opening_time = '08:10'"""


server.run(transport="streamable-http")
