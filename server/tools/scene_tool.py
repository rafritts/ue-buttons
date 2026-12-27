"""scene — outliner tree, live viewport selection (6-way gaps), deep actor inspect,
9-point raycast snap, Content Browser asset lookup, and manual SPEC-16 diff."""
from typing import Literal

from server._core import call_ue, mcp
from ._common import pretty, tag, unknown

_OPS = ["tree", "selection", "inspect", "snap", "assets", "asset_info", "packs", "snapshot", "diff"]


def _fmt_tree(d: dict) -> str:
    if d.get("error"):
        return f"✗ scene tree failed: {d['error']}"
    lock = "  [WORLD LOCKED]" if d.get("world_locked") else ""
    scaf = f" (+{d['scaffold_hidden']} scaffolding hidden)" if d.get("scaffold_hidden") else ""
    lines = [f"{d.get('level', '?')} ({d.get('package', '?')}): {d.get('shown', 0)} actors{scaf}{lock}"]
    for cls, items in (d.get("by_class") or {}).items():
        labels = []
        for it in items[:20]:
            ft = f"[{' '.join(it['flags'])}]" if it.get("flags") else ""
            labels.append(f"{it['label']}{ft}")
        more = f" (+{len(items) - 20})" if len(items) > 20 else ""
        lines.append(f"  {cls} ({len(items)}): {', '.join(labels)}{more}")
    return "\n".join(lines)


def _fmt_selection(d: dict) -> str:
    if d.get("error"):
        return f"✗ scene selection failed: {d['error']}"
    entries = d.get("entries") or []
    if not entries:
        return "(nothing selected in editor viewport)"
    lines = [f"selection ({d.get('count', len(entries))} actor(s)):"]
    for it in entries:
        lines.append(f"  {it['label']} [{it.get('class', '?')}]  tags={it.get('tags', [])}")
        if it.get("dims_cm"):
            lines.append(f"    dims={it['dims_cm']}cm  loc={it.get('location')}  rot={it.get('rotation_deg')}°")
        if it.get("meshes"):
            lines.append(f"    meshes={', '.join(it['meshes'])}")
        nb = it.get("nearby_surfaces") or {}
        if nb:
            parts = [f"{k}: {v['hit']} ({v['gap_cm']}cm)" for k, v in nb.items()]
            lines.append("    nearby: " + " · ".join(parts))
        if it.get("motion"):
            lines.append(f"    motion: {it['motion']} — {it.get('motion_note', '')}")
    return "\n".join(lines)


def _fmt_inspect(d: dict) -> str:
    if d.get("error"):
        return f"✗ scene inspect failed: {d['error']}"
    tr = d.get("transform") or {}
    flags = f" [{' '.join(d['flags'])}]" if d.get("flags") else ""
    par = f"  parent={d['parent']}" if d.get("parent") else ""
    rend = "DRAWS" if d.get("draws") else f"⚠ WILL NOT DRAW ({d.get('render_break')})"
    lines = [
        f"inspect {d['label']} [{d['class']}]{flags}{par}  tags={d.get('tags', [])}",
        f"  dims:      {d.get('dims_cm')}cm  bounds={d.get('bounds')}",
        f"  transform: loc={tr.get('location')}  rot={tr.get('rotation_deg')}°  scale={tr.get('scale')}",
        f"  render:    {rend}",
    ]
    comps = d.get("components") or []
    if comps:
        lines.append(f"  components ({len(comps)}):")
        for c in comps:
            bits = [f"{c['name']} [{c['class']}]"]
            if c.get("mobility"):
                bits.append(c["mobility"])
            if c.get("static_mesh"):
                bits.append(f"mesh={c['static_mesh']}")
            if c.get("collision_profile"):
                bits.append(f"col={c['collision_profile']}")
            if "intensity" in c:
                bits.append(f"intensity={c['intensity']}")
            lines.append("    • " + "  ".join(bits))
            for m in c.get("materials") or []:
                lines.append(f"        mat[{m['slot']}]: {m['material'] or '(empty)'}")
    return "\n".join(lines)


def _fmt_snap(d: dict) -> str:
    if d.get("error"):
        return f"✗ scene snap failed: {d['error']}"
    op_tag = f" [{d['op']}]" if d.get("op") else ""
    lines = [f"✓ snapped{op_tag} {len(d.get('snapped', []))} actor(s):"]
    for s in d.get("snapped") or []:
        lines.append(
            f"  {s['actor']} ({s.get('direction_label', s.get('direction'))}): "
            f"shifted {s['shifted_cm']}cm  hit={s.get('hit_actor')}  gap_before={s['gap_before_cm']}cm"
        )
    for e in d.get("errors") or []:
        lines.append(f"  ⚠ {e}")
    return "\n".join(lines)


@mcp.tool(name="scene")
def scene_tool(
    op: Literal["tree", "selection", "inspect", "snap", "assets", "asset_info", "packs", "snapshot", "diff"] = "tree",
    filter: tag(str, "[tree] substring filter on actor label or class.") = "",
    type: tag(str, "[tree] class name substring filter.") = "",
    include_all: tag(bool, "[tree] include engine scaffolding actors.") = False,
    target: tag(str, "[inspect/asset_info] actor label or asset name/path.") = "",
    targets: tag(str, "[snap] comma-separated actor labels (empty = live editor selection).") = "",
    direction: tag(str, "[snap] auto | +X | -X | +Y | -Y | +Z | -Z.") = "auto",
    offset: tag(float | None, "[snap] gap offset in cm (default 0.2 wall / 0.5 floor).") = None,
    grid: tag(int, "[snap] raycast grid resolution (default 3 -> 3×3).") = 3,
    query: tag(str, "[assets] name substring search in Content Browser.") = "",
    kind: tag(str, "[assets] any | mesh | blueprint | material | skeletal.") = "any",
    mode: tag(Literal["full", "spatial"] | None, "[snapshot] SPEC-16 capture mode.") = None,
    verbose: tag(bool, "[diff] uncapped actor/field listing.") = False,
) -> str:
    """
    Inspect the level outliner, live selection, actors, Content Browser assets, and diffs.
      tree       — actors grouped by class with visibility flags.
      selection  — lock-exempt live editor selection with dims & 6-way cardinal surface gaps.
      inspect    — deep dossier for one actor (components, meshes, materials, collision, lights).
      snap       — 9-point raycast flush snap (defaults to live selection; avoids proud trim clipping).
      assets     — search Content Browser assets by substring & kind.
      asset_info — detailed bounds, pivot, material slots, and WPO motion verdict for one asset.
      packs      — top-level /Game asset folders and counts.
      snapshot / diff — manual SPEC-16 whole-outliner diff bracket.
    """
    o = op.lower().strip()
    if o == "tree":
        return _fmt_tree(call_ue("scene", {"op": "tree", "filter": filter, "type": type, "include_all": include_all}))
    if o == "selection":
        return _fmt_selection(call_ue("scene", {"op": "selection"}))
    if o == "inspect":
        return _fmt_inspect(call_ue("scene", {"op": "inspect", "target": target or targets}))
    if o == "snap":
        p = {"op": "snap", "direction": direction, "grid": grid}
        if targets:
            p["targets"] = targets
        if offset is not None:
            p["offset"] = offset
        return _fmt_snap(call_ue("scene", p))
    if o == "assets":
        d = call_ue("scene", {"op": "assets", "query": query or filter, "kind": kind})
        return f"✗ {d['error']}" if d.get("error") else pretty(d)
    if o == "asset_info":
        d = call_ue("scene", {"op": "asset_info", "target": target or query})
        return f"✗ {d['error']}" if d.get("error") else pretty(d)
    if o == "packs":
        d = call_ue("scene", {"op": "packs"})
        return f"✗ {d['error']}" if d.get("error") else pretty(d)
    if o == "snapshot":
        p = {"op": "snapshot"}
        if mode is not None:
            p["mode"] = mode
        d = call_ue("scene", p)
        if d.get("error"):
            return f"✗ snapshot failed: {d['error']}"
        return f"✓ snapshot captured: {d['snapshot']} actors ({d['mode']}) on {d['level']}"
    if o == "diff":
        d = call_ue("scene", {"op": "diff", "verbose": verbose})
        if d.get("error"):
            return f"✗ diff failed: {d['error']}"
        return "\n".join(d.get("lines") or [pretty(d)])
    return unknown("scene", "op", op, _OPS)
