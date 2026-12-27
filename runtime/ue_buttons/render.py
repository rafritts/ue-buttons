"""Renderability gating chain — numeric draw-readiness check (no vision/screenshots).

Answers "will this actor actually draw?" from live UE component/material/mesh state:
  shown → bounded → in_range → materialised → render_data.
Consumed by `exec` (scoped `render:` receipt line) and `validate` (`is_renderable` + `lint`).
"""
import unreal

from . import _ue

_DEFAULT_MATERIALS = {
    "/Engine/EngineMaterials/DefaultMaterial.DefaultMaterial",
    "/Engine/EngineMaterials/WorldGridMaterial.WorldGridMaterial",
}

RENDER_FLOOR = True
_HARD_LINKS = ("shown", "bounded", "in_range", "materialised", "render_data")


def _prop(obj, name, default=None):
    try:
        return obj.get_editor_property(name)
    except Exception:
        return default


def _prim_components(actor):
    """Renderable primitives only (skip editor-only sprites/arrows and collision shapes)."""
    return [c for c in actor.get_components_by_class(unreal.PrimitiveComponent)
            if not bool(_prop(c, "is_editor_only", False))
            and not isinstance(c, unreal.ShapeComponent)]


def _link_shown(c, actor):
    editor_hidden = actor.is_temporarily_hidden_in_editor()
    comp_visible = bool(c.is_visible())
    game_hidden = bool(_prop(c, "hidden_in_game", False)) or bool(_prop(actor, "hidden", False))
    if editor_hidden and not comp_visible:
        return False, "hidden in editor AND not render-visible → unhide (both channels)"
    if editor_hidden:
        return False, "hidden in the editor viewport → unhide (Show/H); draws at runtime"
    if not comp_visible:
        return False, "component visibility off → set visible=true"
    if game_hidden:
        return False, "hidden_in_game → visible in editor but WON'T render at runtime → unset hidden_in_game"
    return True, None


def _link_bounded(c, actor):
    b = _ue.bounds(actor)
    if b["size"] == [0, 0, 0] or all(s == 0 for s in b["size"]):
        return False, "zero-extent world bounds (no footprint to draw) → check mesh/scale"
    return True, None


def _link_in_range(c, actor):
    min_d = _prop(c, "min_draw_distance", 0.0) or 0.0
    ld_max = _prop(c, "ld_max_draw_distance", 0.0) or 0.0
    if min_d and min_d > 0:
        return False, f"min_draw_distance={round(min_d, 1)}cm — culls when camera is close → set 0"
    if ld_max and ld_max > 0:
        span = max(_ue.bounds(actor)["size"] or [0])
        if ld_max < span:
            return False, (f"max_draw_distance={round(ld_max, 1)}cm < actor's own "
                           f"{round(span, 1)}cm span → raise/clear it")
    return True, None


def _check_mat_compile(base, cache=None):
    """Return compile-error summary if a Material fails to compile, else None."""
    if base is None or not hasattr(unreal, "MaterialEditingLibrary"):
        return None
    if hasattr(unreal, "Material") and not isinstance(base, unreal.Material):
        return None
    key = base.get_path_name()
    if cache is not None and key in cache:
        return cache[key]
    err = None
    try:
        unreal.MaterialEditingLibrary.get_statistics(base)
    except Exception as e:
        msg = str(e).strip().splitlines()
        detail = next((ln.strip() for ln in msg[1:] if ln.strip()), msg[0] if msg else "compile failed")
        err = detail[:140]
    if cache is not None:
        cache[key] = err
    return err


def _link_materialised(c, mat_cache=None):
    if not hasattr(c, "get_num_materials"):
        return True, None
    try:
        n = c.get_num_materials()
    except Exception:
        return True, None
    for i in range(n):
        m = c.get_material(i)
        if m is None:
            return False, f"material slot {i} is empty → assign a material"
        if m.get_path_name() in _DEFAULT_MATERIALS:
            return False, f"slot {i} is the engine DEFAULT material (unassigned flat grey) → assign material"
        try:
            base = m.get_base_material()
            dom = base.get_editor_property("material_domain") if base else None
        except Exception:
            base, dom = None, None
        if dom is not None and dom != unreal.MaterialDomain.MD_SURFACE:
            return False, (f"slot {i} material domain is {str(dom).split('.')[-1]} — not a "
                           "surface material → assign a surface-domain material")
        comp_err = _check_mat_compile(base, mat_cache)
        if comp_err:
            return False, f"slot {i} material failed to compile (renders default grid): {comp_err}"
    return True, None


def _link_render_data(c):
    if not isinstance(c, unreal.StaticMeshComponent):
        return True, None
    sm = _prop(c, "static_mesh", None)
    if sm is None:
        return False, "no static mesh assigned → set a mesh"
    try:
        tris = sm.get_num_triangles(0)
    except Exception:
        tris = None
    if tris == 0:
        return False, "mesh LOD0 has 0 triangles (empty render data) → reimport/repair mesh"
    return True, None


def _walk_component(c, actor, mat_cache=None):
    checks = {
        "shown": _link_shown(c, actor),
        "bounded": _link_bounded(c, actor),
        "in_range": _link_in_range(c, actor),
        "materialised": _link_materialised(c, mat_cache),
        "render_data": _link_render_data(c),
    }
    links = {k: {"ok": ok, "detail": d} for k, (ok, d) in checks.items()}
    breaks = [(k, checks[k][1]) for k in _HARD_LINKS if not checks[k][0]]
    return {"links": links, "draws": not breaks, "breaks": breaks}


def walk_actor(actor, mat_cache=None):
    """Walk the gating chain for an actor. Draws iff ≥1 renderable primitive passes all hard links."""
    comps = _prim_components(actor)
    if not comps:
        if list(actor.get_components_by_class(unreal.PrimitiveComponent)):
            return {"label": actor.get_actor_label(), "draws": True, "comps": 0,
                    "first_break": None, "marker": True, "components": []}
        return {"label": actor.get_actor_label(), "draws": False, "comps": 0,
                "first_break": ("bounded", "no primitive component to draw"),
                "components": []}
    walked = [(c, _walk_component(c, actor, mat_cache)) for c in comps]
    drawing = [w for _, w in walked if w["draws"]]
    best = min(walked, key=lambda cw: len(cw[1]["breaks"]))
    first_break = None if drawing else best[1]["breaks"][0]
    return {
        "label": actor.get_actor_label(),
        "draws": bool(drawing),
        "comps": len(comps),
        "first_break": first_break,
        "components": [{"name": c.get_name(), **w} for c, w in walked],
    }


def is_renderable(actor):
    """True iff the actor draws by all reliably computable hard links."""
    try:
        return walk_actor(actor)["draws"]
    except Exception:
        return True


def render_line(labels):
    """Compact `render:` receipt line scoped to `labels`."""
    if not RENDER_FLOOR:
        return "render: OFF — floor is down"
    actors = [_ue.find_by_label(l) for l in labels if l]
    actors = [a for a in actors if a is not None]
    if not actors:
        return None
    mat_cache = {}
    findings = []
    for a in actors:
        w = walk_actor(a, mat_cache=mat_cache)
        if not w["draws"]:
            link, detail = w["first_break"]
            findings.append(f"{w['label']}: {link} — {detail}")
    if not findings:
        return "render: DRAWS"
    shown = "; ".join(findings[:4])
    more = "" if len(findings) <= 4 else f" …(+{len(findings) - 4})"
    return "⚠ render: " + shown + more
