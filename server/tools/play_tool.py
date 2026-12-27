"""play — PIE runtime control, editor-vs-PIE census, runtime lint, mid-Play deixis, and debug playtest drop-in."""
from typing import Literal

from server._core import call_ue, mcp
from ._common import pretty, tag, unknown

_OPS = [
    "start", "stop", "census", "lint", "where",
    "playtest_enter", "playtest_exit", "playtest_status",
]


@mcp.tool(name="play")
def play_tool(
    op: Literal[
        "start", "stop", "census", "lint", "where",
        "playtest_enter", "playtest_exit", "playtest_status",
    ] = "census",
    checks: tag(list[str] | None, "[lint] runtime checks: ['logs', 'budget', 'physics'].") = None,
    seconds: tag(float | None, "[lint] sampling window in seconds (default 10, cap 15).") = None,
    budget_ms: tag(float | None, "[lint] target p95 frame time budget in ms (e.g. 16.6 for 60fps).") = None,
    view: tag(Literal["first", "third"], "[playtest_enter] camera view.") = "first",
    location: tag(list[float] | None, "[playtest_enter] optional [x, y, z] cm drop-in point.") = None,
    yaw: tag(float | None, "[playtest_enter] drop-in yaw degrees.") = None,
    arm: tag(float | None, "[playtest_enter] third-person SpringArm length in cm.") = None,
    force: tag(bool, "[playtest_enter] replace any existing playtest avatar.") = False,
) -> str:
    """
    Play-In-Editor control, runtime truth verification, and human walkaround drop-in.
      start / stop     — begin or end PIE.
      census           — TWO-CALL editor-vs-PIE truth check (catches always-loaded/streaming lies).
      lint             — TWO-CALL runtime lint (static BP compile pre-scan + PIE log tail + frame budget).
      where            — mid-Play pawn location + player camera raycast.
      playtest_enter / playtest_exit / playtest_status — spawn/remove throwaway drop-in avatar for human review.
    """
    o = op.lower().strip()
    if o not in _OPS:
        return unknown("play", "op", op, _OPS)
    p = {"op": o, "view": view}
    for k, v in (("checks", checks), ("seconds", seconds), ("budget_ms", budget_ms),
                 ("location", location), ("yaw", yaw), ("arm", arm)):
        if v is not None:
            p[k] = v
    if force:
        p["force"] = True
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
    if o == "where":
        return f"PIE pawn [{d.get('pawn')}] @ {d.get('standing')}cm — {d.get('verdict', '')}"
    return pretty(d)
