"""history — 1:1 undo/undo_to and SPEC-15 external-mutation interlock."""
from typing import Literal

from server._core import call_ue, mcp
from ._common import tag, unknown

_OPS = ["list", "undo", "undo_to", "changes", "acknowledge"]


@mcp.tool(name="history")
def history_tool(
    op: Literal["list", "undo", "undo_to", "changes", "acknowledge"] = "list",
    steps: tag(int, "[undo] number of editor transactions to undo.") = 1,
    id: tag(str, "[undo_to] history op id (e.g. 'op003').") = "",
    name: tag(str, "[changes] optional actor label substring filter.") = "",
) -> str:
    """
    Transactional history and external-mutation interlock (guards shared human/agent editing).
      list        — ordered op log + world lock state.
      undo        — undo N transactions (1:1 with UE editor Ctrl+Z).
      undo_to     — rewind back to a specific op id.
      changes     — diff live level against last committed baseline (detects human UI edits).
      acknowledge — accept external human edits and clear the mutation lock.
    """
    o = op.lower().strip()
    if o == "list":
        d = call_ue("history", {"op": "list"})
        if d.get("error"):
            return f"✗ history failed: {d['error']}"
        hist = d.get("history") or []
        lock = "  [WORLD LOCKED]" if d.get("world_locked") else ""
        if not hist:
            return f"history: empty (redo={d.get('redo_available', 0)}){lock}"
        lines = [f"history ({len(hist)} steps, redo={d.get('redo_available', 0)}){lock}:"]
        for h in hist[-20:]:
            lines.append(f"  [{h['id']}] {h['verb']}: {h['summary']}")
        return "\n".join(lines)
    if o == "undo":
        d = call_ue("history", {"op": "undo", "steps": steps})
        if d.get("error"):
            return f"✗ undo failed: {d['error']}"
        rev = ", ".join(d.get("reverted") or []) or "(raw editor undo)"
        return f"✓ undo {d['steps']} ({rev})  remaining={d.get('history_remaining')}"
    if o == "undo_to":
        d = call_ue("history", {"op": "undo_to", "id": id})
        if d.get("error"):
            return f"✗ undo_to failed: {d['error']}"
        return f"✓ undo_to {id} ({d.get('steps', 0)} step(s))"
    if o == "changes":
        d = call_ue("history", {"op": "changes", "name": name})
        if d.get("error"):
            return f"✗ changes failed: {d['error']}"
        if not (d.get("added") or d.get("removed") or d.get("changed")):
            note = f" — {d['note']}" if d.get("note") else ""
            return f"changes: none (locked={d.get('locked')}){note}"
        lines = [f"changes (locked={d.get('locked')}, Δ {d.get('summary')}):"]
        for a in d.get("added") or []:
            lines.append(f"  + {a}")
        for r in d.get("removed") or []:
            lines.append(f"  − {r}")
        for c in (d.get("changed") or [])[:20]:
            lines.append(f"  ~ {c['label']} [{c['cls']}]: {', '.join(c['fields'])}")
        return "\n".join(lines)
    if o == "acknowledge":
        d = call_ue("history", {"op": "acknowledge"})
        if d.get("error"):
            return f"✗ acknowledge failed: {d['error']}"
        return (
            "✓ acknowledged external editor changes — world lock cleared"
            if d.get("acknowledged")
            else "✓ world was already clean — baseline refreshed"
        )
    return unknown("history", "op", op, _OPS)
