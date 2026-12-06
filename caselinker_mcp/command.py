"""caselinker-mcp. Talks to the local API unless CASELINKER_API_URL is set."""

from __future__ import annotations

import os
import sys

LOCAL_API = "http://127.0.0.1:8000"


def apply_local_default() -> str:
    """Point this process at the local API. An explicit URL is left alone.

    client.BASE_URL is read when the module is first imported, so set it again
    here before any request.
    """
    os.environ.setdefault("CASELINKER_API_URL", LOCAL_API)
    url = os.environ["CASELINKER_API_URL"].rstrip("/")
    import caselinker_mcp.client as client

    client.BASE_URL = url
    return url


def main() -> int:
    apply_local_default()
    try:
        from caselinker_mcp.server import mcp
    except ImportError:
        print("caselinker-mcp needs the mcp extra: pip install 'caselinker[mcp]'", file=sys.stderr)
        return 1
    mcp.run(transport="stdio")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
