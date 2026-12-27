"""Scene outliner tree, deep actor inspection, 9-point raycast flush snap, asset queries,
and manual SPEC-16 whole-outliner snapshot/diff."""
import unreal

from . import _state
from . import _ue
from . import asset as assetmod
from . import deixis
from . import history_ops
from . import leveldiff
from . import render as rendermod


def _actor_vis_flags(actor):
    flags = []
    try:
        if actor.is_temporarily_hidden_in_editor():
            flags.append("H-ed")
    except Exception:
        pass
    try:
        if actor.get_editor_property("hidden"):
            flags.append("H-game")
    except Exception:
        pass
    return flags


def tree(params=None):
    """Grouped outliner listing of non-scaffolding level actors (or all with include_all=True)."""
    params = params or {}
    include_all = bool(params.get("include_all", False))
    flt = (params.get("filter") or "").strip().lower()
    cls_filter = (params.get("type") or "").strip().lower()

    all_acts = _ue.all_actors()
    scaffold_count = 0
    by_class = {}
    shown = 0
    for a in all_acts:
        scaf = _ue.is_scaffold(a)
        if scaf:
            scaffold_count += 1
            if not include_all:
                continue
        lbl = a.get_actor_label()
        cls = a.get_class().get_name()
        if flt and flt not in lbl.lower() and flt not in cls.lower():
            continue
        if cls_filter and cls_filter not in cls.lower():
            continue
        flags = _actor_vis_flags(a)
        entry = {"label": lbl}
        if flags:
            entry["flags"] = flags
        by_class.setdefault(cls, []).append(entry)
        shown += 1

    for cls in by_class:
        by_class[cls].sort(key=lambda e: e["label"])

    return {
        "success": True,
        "level": _ue.level_name(),
        "package": _ue.package_name(),
        "shown": shown,
        "total_actors": len(all_acts),
        "scaffold_hidden": 0 if include_all else scaffold_count,
        "world_locked": bool(_state.world_locked),
        "by_class": dict(sorted(by_class.items())),
    }


def inspect_actor(target):
    """Deep dossier for one actor: transform, bounds, components, meshes, materials,
    collision, lights, visibility, tags, and Blueprint class info."""
    if not target:
        return {"error": "inspect requires target=<actor label>"}
    a = _ue.find_by_label(target)
    if a is None:
        return {"error": f"Actor '{target}' not found"}

    b = _ue.bounds(a)
    loc = a.get_actor_location()
    rot = a.get_actor_rotation()
    scl = a.get_actor_scale3d()

    comps_out = []
    for c in a.get_components_by_class(unreal.ActorComponent):
        ci = {"name": c.get_name(), "class": type(c).__name__}
        try:
            mob = c.get_editor_property("mobility")
            if mob is not None:
                ci["mobility"] = getattr(mob, "name", None) or str(mob).split(".")[-1].split(":")[0]
        except Exception:
            pass
        if isinstance(c, unreal.StaticMeshComponent):
            try:
                sm = c.get_editor_property("static_mesh")
                ci["static_mesh"] = sm.get_path_name() if sm else None
            except Exception:
                pass
            mats = []
            try:
                n = c.get_num_materials()
                for i in range(n):
                    m = c.get_material(i)
                    mats.append({"slot": i, "material": m.get_path_name() if m else None})
            except Exception:
                pass
            if mats:
                ci["materials"] = mats
            try:
                ci["collision_profile"] = str(c.get_collision_profile_name())
            except Exception:
                pass
        if isinstance(c, unreal.LightComponent):
            for prop in ("intensity", "attenuation_radius", "use_temperature", "temperature"):
                try:
                    ci[prop] = c.get_editor_property(prop)
                except Exception:
                    pass
        if isinstance(c, unreal.DecalComponent):
            try:
                ci["sort_order"] = c.get_editor_property("sort_order")
                dm = c.get_editor_property("decal_material")
                ci["material"] = dm.get_path_name() if dm else None
            except Exception:
                pass
        comps_out.append(ci)

    parent = None
    try:
        pa = a.get_attach_parent_actor()
        if pa is not None:
            parent = pa.get_actor_label()
    except Exception:
        pass

    rend = rendermod.walk_actor(a)
    return {
        "success": True,
        "label": a.get_actor_label(),
        "class": a.get_class().get_name(),
        "path": a.get_path_name(),
        "parent": parent,
        "tags": [str(t) for t in getattr(a, "tags", [])],
        "flags": _actor_vis_flags(a),
        "draws": rend["draws"],
        "render_break": rend["first_break"],
        "transform": {
            "location": [round(loc.x, 2), round(loc.y, 2), round(loc.z, 2)],
            "rotation_deg": [round(rot.yaw, 2), round(rot.pitch, 2), round(rot.roll, 2)],
            "scale": [round(scl.x, 4), round(scl.y, 4), round(scl.z, 4)],
        },
        "dims_cm": [round(v, 2) for v in b["size"]],
        "bounds": {k: [round(v, 2) for v in b[k]] for k in ("min", "max", "center")},
        "components": comps_out,
    }


def snap_flush(params=None):
    """Multi-point raycast flush snap (defaults to live selection; transactional + baseline sync)."""
    from . import runner

    params = params or {}
    locked, _ = history_ops.detect_external_mutation()
    if locked:
        return history_ops.lock_error("scene op=snap")

    targets = params.get("targets")
    if targets:
        if isinstance(targets, str):
            names = [s.strip() for s in targets.split(",") if s.strip()]
        else:
            names = list(targets)
        actors = []
        for n in names:
            a = _ue.find_by_label(n)
            if a is None:
                return {"error": f"Actor '{n}' not found"}
            actors.append(a)
    else:
        actors = list(_ue.actor_subsystem().get_selected_level_actors())
    if not actors:
        return {"error": "No targets specified and nothing selected in editor viewport"}

    direction = (params.get("direction") or "auto").strip().upper()
    offset = params.get("offset")
    grid = max(1, min(5, int(params.get("grid") or 3)))
    max_dist = float(params.get("max_dist") or 1000.0)
    helpers = runner.UEBHelpers()

    mode = getattr(_state, "leveldiff_mode", None) or leveldiff.DEFAULT_MODE
    op_id = _state.reserve_op_id()
    snapped = []
    errors = []

    unreal.SystemLibrary.begin_transaction("ueb", unreal.Text(f"ueb:{op_id} scene snap"), None)
    try:
        for a in actors:
            lbl = a.get_actor_label()
            chosen = direction
            if direction == "AUTO":
                best = None
                for cand in ("+X", "-X", "+Y", "-Y"):
                    try:
                        b = _ue.bounds(a)
                        d = runner._CARDINAL_DIRS[cand]
                        origins = runner._face_ray_origins(b, d, grid=grid, push=0.5)
                        for o in origins:
                            end = (o[0] + d[0] * min(max_dist, 300.0),
                                   o[1] + d[1] * min(max_dist, 300.0),
                                   o[2] + d[2] * min(max_dist, 300.0))
                            hl, _ha = _ue._trace_with_actor(o, end, [a])
                            if hl is not None:
                                dist = runner._dot((hl.x - o[0], hl.y - o[1], hl.z - o[2]), d)
                                if dist >= 0 and (best is None or dist < best[0]):
                                    best = (dist, cand)
                    except Exception:
                        continue
                if best is None:
                    errors.append(f"'{lbl}': no surface within 300 cm on ±X/±Y")
                    continue
                chosen = best[1]
            try:
                res = helpers.snap_flush(a, chosen, max_dist=max_dist, offset=offset, grid=grid)
                res["direction_label"] = chosen
                snapped.append(res)
            except Exception as exc:
                errors.append(f"'{lbl}': {exc}")
    finally:
        unreal.SystemLibrary.end_transaction()

    if snapped:
        _state.log_op(op_id, "scene", f"snap {len(snapped)} actor(s)", f"ueb:{op_id} scene snap")
        history_ops.set_clean_baseline(mode=mode, ref={"op": op_id, "label": "scene snap", "level": _ue.level_name()})

    return {
        "success": bool(snapped) or not errors,
        "op": op_id if snapped else None,
        "snapped": snapped,
        "errors": errors,
    }


def handle(p):
    op = (p.get("op") or "tree").strip().lower()
    if op == "tree":
        return tree(p)
    if op == "selection":
        return {"success": True, **deixis.selection(max_dist=float(p.get("max_dist") or 500.0))}
    if op == "inspect":
        return inspect_actor(p.get("target") or p.get("targets"))
    if op == "snap":
        return snap_flush(p)
    if op == "assets":
        return assetmod.handle({
            "op": "find",
            "query": p.get("query") or p.get("filter") or "",
            "kind": p.get("kind") or "any",
        })
    if op == "asset_info":
        return assetmod.handle({"op": "describe", "asset": p.get("target") or p.get("query")})
    if op == "packs":
        return assetmod.handle({"op": "packs"})
    if op == "snapshot":
        mode = p.get("mode") or getattr(_state, "leveldiff_mode", None) or leveldiff.DEFAULT_MODE
        if mode not in (leveldiff.FULL, leveldiff.SPATIAL):
            return {"error": f"mode must be 'full' or 'spatial', got {mode!r}"}
        snap = leveldiff.snapshot(mode)
        _state.level_snapshot = {"snap": snap, "mode": mode, "level": _ue.level_name()}
        return {"success": True, "snapshot": len(snap), "mode": mode, "level": _ue.level_name()}
    if op == "diff":
        rec = _state.level_snapshot
        if rec is None:
            return {"error": "no stored snapshot — run scene op=snapshot first"}
        verbose = bool(p.get("verbose", False))
        delta = leveldiff.diff(rec["snap"], leveldiff.snapshot(rec["mode"]), verbose=verbose)
        return {
            "success": True,
            "mode": rec["mode"],
            "level": _ue.level_name(),
            "delta": delta,
            "lines": leveldiff.render_lines(delta, rec["mode"], verbose=verbose),
        }
    return {
        "error": f"unknown scene op '{op}'. known: tree | selection | inspect | snap | "
                 "assets | asset_info | packs | snapshot | diff"
    }
