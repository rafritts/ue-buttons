"""feel — exact spatial calipers and numeric render/visibility/deixis senses."""
from typing import Literal

from server._core import call_ue, mcp
from ._common import pretty, tag, unknown

_OPS = [
    "describe", "distance", "gap", "aligned", "clearance",
    "render_state", "framing", "visible", "looking_at",
]


@mcp.tool(name="feel")
def feel_tool(
    op: Literal[
        "describe", "distance", "gap", "aligned", "clearance",
        "render_state", "framing", "visible", "looking_at",
    ] = "describe",
    target: tag(str, "[describe/render_state/framing/visible] actor label.") = "",
    a: tag(str, "[distance/gap/aligned] first actor label.") = "",
    b: tag(str, "[distance/gap/aligned] second actor label.") = "",
    axis: tag(str, "[distance] ANY | X | Y | Z.") = "ANY",
    side: tag(str, "[aligned] TOP | BOTTOM | FRONT | BACK | LEFT | RIGHT | CENTER_X | CENTER_Y | CENTER_Z.") = "CENTER_Z",
    tolerance: tag(float, "[aligned] tolerance in cm.") = 0.1,
    at: tag(list[float] | None, "[clearance] world point [x, y, z] in cm.") = None,
    range_cm: tag(float, "[clearance] max ray length in cm.") = 10000.0,
    fov: tag(float, "[framing/visible] horizontal viewport FOV in degrees.") = 90.0,
) -> str:
    """
    Exact spatial calipers and numeric visibility/deixis probes (cm, +X forward, +Y right, +Z up).
    """
    o = op.lower().strip()
    p = {"op": o, "target": target, "a": a, "b": b, "axis": axis, "side": side,
         "tolerance": tolerance, "fov": fov, "range_cm": range_cm}
    if at is not None:
        p["at"] = at
    d = call_ue("feel", p)
    if d.get("error"):
        return f"✗ feel {o} failed: {d['error']}"

    if o == "describe":
        lines = [
            f"{d['actor']} [{d.get('class', '?')}]  dims={d['dims_cm']}cm  "
            f"center={d['bounds']['center']}  min={d['bounds']['min']}  max={d['bounds']['max']}"
        ]
        gg = d.get("ground_gap_cm")
        if gg is not None:
            lines.append(f"  ground_gap: {gg}cm  on_floor={d.get('on_floor')}")
        for rel in d.get("relations") or []:
            lines.append(f"  {', '.join(rel['relations'])} {rel['actor']}")
        return "\n".join(lines)

    if o == "distance":
        extra = f" (center-to-center {d['centre_to_centre_cm']}cm)" if "centre_to_centre_cm" in d else ""
        return f"distance {a}↔{b} [{d.get('axis')} · {d.get('measured')}]: {d['distance_cm']}cm{extra}"

    if o == "gap":
        g = d.get("gap_cm") or {}
        tch = f"  touching={','.join(d['touching_on_axes'])}" if d.get("touching_on_axes") else ""
        return f"gap {a}↔{b}: x={g.get('x')}cm  y={g.get('y')}cm  z={g.get('z')}cm{tch}"

    if o == "aligned":
        ok = "YES" if d.get("aligned") else "NO"
        return f"aligned {a} vs {b} ({d.get('side')}): {ok} (Δ={d.get('difference_cm')}cm)"

    if o == "clearance":
        lines = [f"clearance @ {d['at']}cm: {d['verdict']}"]
        lines.append(f"  floor={d.get('floor_cm')}cm  ceiling={d.get('ceiling_cm')}cm  headroom={d.get('headroom_cm')}cm")
        walls = d.get("walls_cm") or {}
        lines.append("  walls: " + "  ".join(f"{k}={v if v is not None else 'open'}" for k, v in walls.items()))
        return "\n".join(lines)

    if o == "render_state":
        lines = [f"render_state {d['target']}: {d['verdict']} (comps={d.get('comps')}, resident={d.get('resident')})"]
        for ch in d.get("chain") or []:
            lines.append(f"  {ch}")
        return "\n".join(lines)

    if o == "framing":
        px = d.get("est_px")
        pxs = f"  est_px={px[0]}×{px[1]}" if px else ""
        return f"framing {d['target']}: {d['verdict']}{pxs}  frac=({d.get('frac_w')}, {d.get('frac_h')})"

    if o == "visible":
        return f"visible {d['target']}: {d['verdict']} (occluded={d.get('occluded_fraction')}, framing={d.get('framing')})"

    if o == "looking_at":
        pt = f" @ {d['hit_point']}" if d.get("hit_point") else ""
        return f"looking_at: {d.get('verdict', '?')}{pt}"

    return unknown("feel", "op", op, _OPS) if o not in _OPS else pretty(d)
