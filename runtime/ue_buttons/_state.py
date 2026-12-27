"""Module-wide mutable state — the ONE module hot-reload must never touch.

`dispatch` reloads handler modules on every call when `DEV_RELOAD` is True so runtime
edits land without an editor restart. This module holds session-lifetime state that must
survive reloads: history, undo counters, SPEC-15 external-mutation interlock baseline,
declared-intent tripwires, asset measurement cache, and async PIE handles.
"""

DEV_RELOAD = True

# ── history / undo (kept 1:1 with the editor transaction stack) ────────────────
history = []          # [{"id", "verb", "summary", "label"}]
_undone = []          # ops undone (cleared on any new mutating op)
_counter = [0]


def reserve_op_id():
    _counter[0] += 1
    return f"op{_counter[0]:03d}"


def log_op(op_id, verb, summary, label):
    history.append({"id": op_id, "verb": verb, "summary": summary, "label": label})
    _undone.clear()
    return op_id


def mark_undone(n):
    if n <= 0:
        return
    moved = history[-n:]
    del history[-n:]
    _undone.extend(reversed(moved))


def last_op():
    return history[-1] if history else None


# ── external-mutation interlock (SPEC-15, powered by SPEC-16 leveldiff) ────────
# Stores the last committed whole-outliner snapshot so manual UE editor edits between
# agent calls are detected before the next mutation and surfaced via history op=changes.
clean_snapshot = None     # {guid_key -> {label, cls, state}}
clean_mode = None         # "full" | "spatial"
baseline_ref = None       # {"op": op_id|None, "label": str, "level": str}
world_locked = False
lock_info = None          # {"since_op", "since_label", "added", "removed", "changed", "summary"}

# Manual diff bracket (`scene op=snapshot` → `scene op=diff`)
level_snapshot = None     # {"snap": ..., "mode": ..., "level": ...}
leveldiff_mode = None     # None → leveldiff.DEFAULT_MODE

# ── validate floor (SPEC-02) ───────────────────────────────────────────────────
intents = []              # [{check, a, b, reason, status, source, max_depth?, depth_at_decl?}]
drift = [0.0]

# ── asset measurement cache ────────────────────────────────────────────────────
dims_cache = {}
dims_cache_loaded = [False]


def cache_dims(path, measured):
    dims_cache[path] = measured
    return measured


def cached_dims(path):
    return dims_cache.get(path)


def invalidate_dims(paths=None):
    if paths is None:
        dims_cache.clear()
    else:
        for p in paths:
            dims_cache.pop(p, None)


# ── PIE / playtest / runtime lint / guards ─────────────────────────────────────
playtest = None
playtest_source = None
lint_run = None
lint_frames = []
lint_sampler = None
pie_census_snap = None
level_stamp = [None]
ue_version_checked = False


def reset_level_state():
    """Clear level-scoped history, intents, and interlock baseline on level transition."""
    global clean_snapshot, clean_mode, baseline_ref, world_locked, lock_info
    global level_snapshot, pie_census_snap
    n_ops, n_int = len(history), len(intents)
    history.clear()
    _undone.clear()
    intents.clear()
    drift[0] = 0.0
    clean_snapshot = None
    clean_mode = None
    baseline_ref = None
    world_locked = False
    lock_info = None
    level_snapshot = None
    pie_census_snap = None
    return n_ops, n_int
