"""History readback, 1:1 undo/undo_to, and SPEC-15 external-mutation interlock.

Mirrors blender-buttons 2.0's `extension/history.py` + `extension/state.py` interlock,
backed by SPEC-16 `leveldiff` snapshots so human edits in the UE editor are detected
before the next mutating `exec` or `snap` call.
"""
from . import _state
from . import _ue
from . import leveldiff


def set_clean_baseline(snap=None, mode=None, ref=None):
    """Record the clean whole-outliner baseline after a commit, undo, or acknowledgement."""
    m = mode or _state.clean_mode or getattr(_state, "leveldiff_mode", None) or leveldiff.DEFAULT_MODE
    if snap is None:
        snap = leveldiff.snapshot(m)
    _state.clean_snapshot = snap
    _state.clean_mode = m
    _state.baseline_ref = ref or {"op": None, "label": "baseline", "level": _ue.level_name()}


def detect_external_mutation(current_snap=None, mode=None):
    """Compare live outliner against the last clean baseline; latch lock if diverged."""
    if _state.clean_snapshot is None:
        return False, None
    m = mode or _state.clean_mode or leveldiff.DEFAULT_MODE
    if current_snap is None or m != _state.clean_mode:
        current_snap = leveldiff.snapshot(_state.clean_mode)
    delta = leveldiff.diff(_state.clean_snapshot, current_snap)
    diverged = bool(delta["added"] or delta["removed"] or delta["changed"])
    if not diverged and not _state.world_locked:
        return False, None
    if diverged:
        _state.world_locked = True
    ref = _state.baseline_ref or {}
    _state.lock_info = {
        "since_op": ref.get("op"),
        "since_label": ref.get("label"),
        "summary": delta["summary"],
        "added": [e["label"] for e in delta["added"]],
        "removed": [e["label"] for e in delta["removed"]],
        "changed": [
            {"label": e["label"], "fields": [f["path"] for f in e["fields"][:6]]}
            for e in delta["changed"]
        ],
    }
    return True, _state.lock_info


def lock_error(tool):
    info = _state.lock_info or {}
    lines = []
    for a in info.get("added", [])[:10]:
        lines.append(f"  + {a}")
    for r in info.get("removed", [])[:10]:
        lines.append(f"  − {r}")
    for c in info.get("changed", [])[:10]:
        lines.append(f"  ~ {c['label']}: {', '.join(c['fields'])}")
    body = "\n".join(lines) or "  (scene matches baseline again — lock stays latched until acknowledged)"
    return {
        "error": (
            "WORLD STATE CHANGED EXTERNALLY — ACTION BLOCKED.\n"
            f"'{tool}' was aborted because the level changed in the editor since "
            f"[{info.get('since_op')}] ({info.get('since_label')}):\n"
            f"{body}\n"
            "Inspect with `history op=changes` (or `scene op=tree` / `scene op=selection`), "
            "then call `history op=acknowledge` to accept the editor state and resume."
        ),
        "world_locked": True,
        "mutated": info,
    }


def acknowledge_mutation():
    cleared = _state.lock_info
    was_locked = bool(_state.world_locked)
    _state.world_locked = False
    _state.lock_info = None
    set_clean_baseline(ref={"op": None, "label": "acknowledgement", "level": _ue.level_name()})
    if not was_locked:
        return {
            "success": True,
            "acknowledged": False,
            "note": "world was already clean — baseline refreshed.",
        }
    return {"success": True, "acknowledged": True, "cleared": cleared}


def inspect_changes(name_filter=""):
    if _state.clean_snapshot is None:
        return {
            "success": True,
            "locked": bool(_state.world_locked),
            "summary": "+0 −0 ~0",
            "added": [],
            "removed": [],
            "changed": [],
            "note": "no baseline yet (run an exec or history op=acknowledge first)",
        }
    cur = leveldiff.snapshot(_state.clean_mode or leveldiff.DEFAULT_MODE)
    delta = leveldiff.diff(_state.clean_snapshot, cur)
    nf = (name_filter or "").strip().lower()
    added = [e["label"] for e in delta["added"] if not nf or nf in e["label"].lower()]
    removed = [e["label"] for e in delta["removed"] if not nf or nf in e["label"].lower()]
    changed = [
        {"label": e["label"], "cls": e["cls"], "fields": [f["path"] for f in e["fields"][:8]]}
        for e in delta["changed"]
        if not nf or nf in e["label"].lower()
    ]
    return {
        "success": True,
        "locked": bool(_state.world_locked),
        "since": _state.baseline_ref or {},
        "summary": delta["summary"],
        "added": added,
        "removed": removed,
        "changed": changed,
    }


def handle(p):
    op = (p.get("op") or "list").strip().lower()
    if op == "list":
        return {
            "success": True,
            "history": list(_state.history),
            "count": len(_state.history),
            "redo_available": len(_state._undone),
            "world_locked": bool(_state.world_locked),
        }
    if op == "undo":
        n = int(p.get("steps") or p.get("n") or 1)
        if n < 1:
            return {"error": "steps must be >= 1"}
        _ue.undo(n)
        tracked = min(n, len(_state.history))
        reverted = [h["label"] for h in _state.history[-tracked:]] if tracked else []
        if tracked:
            _state.mark_undone(tracked)
        if not _state.world_locked:
            head = _state.last_op()
            set_clean_baseline(ref={
                "op": head["id"] if head else None,
                "label": f"after undo {n}",
                "level": _ue.level_name(),
            })
        return {
            "success": True,
            "steps": n,
            "reverted": list(reversed(reverted)),
            "history_remaining": len(_state.history),
            "redo_available": len(_state._undone),
        }
    if op == "undo_to":
        target_id = p.get("id")
        ids = [h["id"] for h in _state.history]
        if target_id not in ids:
            return {"error": f"op '{target_id}' not in history", "known": ids[-20:]}
        steps = len(ids) - 1 - ids.index(target_id)
        if steps == 0:
            return {"success": True, "steps": 0, "at": target_id, "note": "already at this op"}
        return handle({"op": "undo", "steps": steps})
    if op == "changes":
        return inspect_changes(p.get("name", ""))
    if op == "acknowledge":
        return acknowledge_mutation()
    return {"error": f"unknown history op '{op}'. known: list | undo | undo_to | changes | acknowledge"}
