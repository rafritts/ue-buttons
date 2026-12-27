"""ue-buttons 2.0 MCP server entrypoint (7 focused tools).

Run:  uv run ue-buttons        (or: uv run python server/main.py)
"""
import sys
from pathlib import Path

_ROOT = str(Path(__file__).resolve().parent.parent)
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from server._core import mcp  # noqa: E402

# Import tool modules so all @mcp.tool decorators register.
from server.tools import (  # noqa: F401, E402
    exec_tool,
    feel_tool,
    history_tool,
    level_tool,
    play_tool,
    scene_tool,
    validate_tool,
)


@mcp.resource("guidance://llms")
def guidance_for_llms() -> str:
    """GUIDANCE_FOR_LLMS.md — phased authoring loop and UE 5.8 gotchas."""
    return (Path(_ROOT) / "GUIDANCE_FOR_LLMS.md").read_text(encoding="utf-8")


def main():
    mcp.run()


if __name__ == "__main__":
    main()
