"""play — PIE runtime control, editor-vs-PIE census, and runtime lint (logs/budget/physics)."""
from typing import Literal

from server._core import call_ue, mcp
from ._common import pretty, tag, unknown

_OPS = ["start", "stop", "census", "lint"]


@mcp.tool(name="play")
def play_tool(
    op: Literal["start", "stop", "census", "lint"] = "census",
    checks: tag(list[str] | None, "[lint] runtime checks: ['logs', 'budget', 'physics'].") = None,
    seconds: tag(float | None, "[lint] sampling window in seconds (default 10, cap 15).") = None,
    budget_ms: tag(float | None, "[lint] target p95 frame time budget in ms (e.g. 16.6 for 60fps).") = None,
) -> str:
    """
    Play-In-Editor control and runtime verification.
      start / stop — begin or end PIE.
      census       — TWO-CALL editor-vs-PIE truth check (catches always-loaded/streaming issues).
      lint         — TWO-CALL runtime lint (static BP pre-scan + PIE log tail + frame budget + Chaos physics settle).
    """
    o = op.lower().strip()
    if o not in _OPS:
        return unknown("play", "op", op, _OPS)
    p = {"op": o}
    for k, v in (("checks", checks), ("seconds", seconds), ("budget_ms", budget_ms)):
        if v is not None:
            p[k] = v
    d = call_ue("play", p, timeout=90)
    if d.get("error"):
        return f"✗ play {o} failed: {d['error']}"

    if o in ("start", "stop"):
        return f"✓ play {o}: {d.get('note', '')}"
    if o == "census":
        if d.get("census") == "done":
            mark = "✓" if d.get("passed") else "⚠"
            lines = [f"{mark} play census: {d.get('verdict')}"]
            for m in d.get("missing_at_runtime") or []:
                lines.append(f"  missing: {m['label']} [{m['cls']}]")
            return "\n".join(lines)
        return f"play census ({d.get('census')}): {d.get('note', '')}"
    if o == "lint":
        if d.get("lint") == "done":
            mark = "✓" if d.get("passed") else "⚠"
            lines = [f"{mark} play lint ({d.get('window_seconds')}s): {d.get('verdict')}"]
            for f in d.get("findings") or []:
                lines.append(f"  [{f.get('severity')}] {f.get('summary')}")
                for s in (f.get("sample") or [])[:5]:
                    lines.append(f"    {s}")
            return "\n".join(lines)
        if d.get("lint") == "blocked":
            lines = [f"✗ play lint BLOCKED: {d.get('verdict')}"]
            for f in d.get("findings") or []:
                lines.append(f"  • {f.get('summary')}")
            return "\n".join(lines)
        return f"play lint ({d.get('lint')}): {d.get('note', '')}"
    return pretty(d)
