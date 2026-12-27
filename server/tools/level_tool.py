"""level — bridge/project status, dirty-guarded save/open/new, and World Partition streaming."""
import hashlib
from pathlib import Path
from typing import Literal

from server._core import call_ue, mcp
from ._common import tag, unknown

_OPS = ["status", "save", "open", "new", "streaming"]
_REPO_RUNTIME_DIR = Path(__file__).resolve().parents[2] / "runtime" / "ue_buttons"


def _repo_runtime_hash() -> str | None:
    if not _REPO_RUNTIME_DIR.is_dir():
        return None
    h = hashlib.sha256()
    try:
        for p in sorted(_REPO_RUNTIME_DIR.glob("*.py")):
            h.update(p.name.encode("utf-8") + b"\0")
            h.update(p.read_bytes().replace(b"\r\n", b"\n"))
            h.update(b"\0")
        return h.hexdigest()[:12]
    except OSError:
        return None


@mcp.tool(name="level")
def level_tool(
    op: Literal["status", "save", "open", "new", "streaming"] = "status",
    path: tag(str, "[save/open/new] level asset path, e.g. '/Game/Maps/MyMap'.") = "",
    template: tag(str, "[new] optional template map path (default OpenWorld).") = "",
    save: tag(bool, "[open/new] save current dirty level before transitioning.") = False,
    save_path: tag(str, "[open/new] save-as path if current level is Untitled.") = "",
    force: tag(bool, "[open/new] discard unsaved changes explicitly.") = False,
) -> str:
    """
    Level lifecycle, bridge/project status, and World Partition streaming residency.
      status    — UE version, active project dir, current level, dirty state, PIE, lock status.
      save      — save current level and dirty packages (pass path= if Untitled).
      open / new — load or create a level (refuses if unsaved unless save=True or force=True).
      streaming — World Partition data layers and per-actor residency.
    """
    o = op.lower().strip()
    if o not in _OPS:
        return unknown("level", "op", op, _OPS)
    p = {"op": o}
    if path:
        p["path"] = path
    if template:
        p["template"] = template
    if save:
        p["save"] = True
    if save_path:
        p["save_path"] = save_path
    if force:
        p["force"] = True
    d = call_ue("level", p, timeout=120)
    if d.get("error"):
        extra = f"\n  dirty_maps: {d['dirty_maps']}" if d.get("dirty_maps") else ""
        nxt = f"\n  next: {d['next']}" if d.get("next") else ""
        return f"✗ level {o} failed: {d['error']}{extra}{nxt}"

    if o == "status":
        lock = "  [WORLD LOCKED]" if d.get("world_locked") else ""
        pie = "  [IN PIE]" if d.get("in_pie") else ""
        dirty = len(d.get("dirty_maps") or []) + len(d.get("dirty_content") or [])
        ue_h = d.get("runtime_hash")
        repo_h = _repo_runtime_hash()
        if ue_h and repo_h and ue_h == repo_h:
            rt_line = f"  runtime=synced ({ue_h})"
        elif repo_h:
            rt_line = f"  ⚠ STALE RUNTIME (ue={ue_h or 'none'} vs repo={repo_h}) — run ./scripts/sync-runtime.sh"
        else:
            rt_line = ""
        return (
            f"UE {d.get('engine_version')}  project={d.get('project_dir')}\n"
            f"  level: {d.get('level')} ({d.get('package')}){pie}{lock}\n"
            f"  dirty_pkgs={dirty}  history={d.get('history_depth', 0)}  intents={d.get('intents', 0)}"
            + (f"\n{rt_line}" if rt_line else "")
        )
    if o == "save":
        still = f"  ⚠ still_dirty={d['still_dirty']}" if d.get("still_dirty") else ""
        return f"✓ saved {d.get('level')} (maps={len(d.get('saved_maps') or [])}, content={len(d.get('saved_content') or [])}){still}"
    if o in ("open", "new"):
        rst = f"\n  {d['state_reset']}" if d.get("state_reset") else ""
        return f"✓ level {o}: {d.get('level')} (was {d.get('was')}){rst}"
    if o == "streaming":
        lines = [
            f"streaming: partitioned={d.get('partitioned')}  layers={d.get('data_layer_count', 0)}  "
            f"actors={len(d.get('actors') or [])}",
            f"  note: {d.get('note', '')}",
        ]
        for lyr in d.get("data_layers") or []:
            lines.append(f"  layer {lyr['layer']}: {lyr['effective_state']}")
        return "\n".join(lines)
    return str(d)
