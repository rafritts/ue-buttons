"""Deixis: live editor selection (with 6-way cardinal surface gaps), viewport crosshair
ray (`looking_at`), and mid-Play PIE pawn/camera readout (`pie_where`)."""
import math

import unreal

from . import _ue
from . import asset as assetmod
from . import render as rendermod

_CARDINAL_DIRS = {
    "+X": (1.0, 0.0, 0.0),
    "-X": (-1.0, 0.0, 0.0),
    "+Y": (0.0, 1.0, 0.0),
    "-Y": (0.0, -1.0, 0.0),
    "+Z": (0.0, 0.0, 1.0),
    "-Z": (0.0, 0.0, -1.0),
}

_RAY_CM = 1_000_000.0


def _mesh_of(component):
    try:
        sm = component.get_editor_property("static_mesh")
        return sm.get_name() if sm else None
    except Exception:
        return None


def _nearby_surfaces(actor, b, max_dist=500.0):
    """6-way cardinal raycast surface gaps from outside each bbox face (blender-buttons e538cbb)."""
    if b["size"] == [0, 0, 0]:
        return {}
    mn, mx, ctr = b["min"], b["max"], b["center"]
    push = 0.5
    nearby = {}
    for dname, d in _CARDINAL_DIRS.items():
        if d[0] > 0.5:
            orig = (mx[0] + push, ctr[1], ctr[2])
        elif d[0] < -0.5:
            orig = (mn[0] - push, ctr[1], ctr[2])
        elif d[1] > 0.5:
            orig = (ctr[0], mx[1] + push, ctr[2])
        elif d[1] < -0.5:
            orig = (ctr[0], mn[1] - push, ctr[2])
        elif d[2] > 0.5:
            orig = (ctr[0], ctr[1], mx[2] + push)
        else:
            orig = (ctr[0], ctr[1], mn[2] - push)
        end = (orig[0] + d[0] * max_dist, orig[1] + d[1] * max_dist, orig[2] + d[2] * max_dist)
        hit_loc, hit_actor = _ue._trace_with_actor(orig, end, [actor])
        if hit_loc is not None:
            dist = math.dist(orig, (hit_loc.x, hit_loc.y, hit_loc.z)) + push
            nearby[dname] = {
                "hit": hit_actor.get_actor_label() if hit_actor is not None else None,
                "gap_cm": round(dist, 1),
                "hit_point": [round(hit_loc.x, 1), round(hit_loc.y, 1), round(hit_loc.z, 1)],
            }
    return nearby


def attribute(actor, component=None, item=None):
    if actor is None:
        return {"what": "nothing"}
    label = actor.get_actor_label()
    cls = actor.get_class().get_name()
    out = {"label": label, "class": cls}
    if isinstance(actor, unreal.InstancedFoliageActor):
        out["what"] = "foliage instance"
        if item is not None and item >= 0:
            out["instance_index"] = item
        mesh = _mesh_of(component) if component is not None else None
        if mesh:
            out["mesh"] = mesh
        return out
    if _ue.is_scaffold(actor):
        out["what"] = f"engine scaffolding ({cls})"
        return out
    out["what"] = f"{cls} actor"
    return out


def _ifa_entry(a):
    comps = []
    for c in a.get_components_by_class(unreal.InstancedStaticMeshComponent):
        n = c.get_instance_count()
        if n == 0:
            continue
        mesh = _mesh_of(c)
        entry = {"mesh": mesh, "instances": n}
        try:
            sm = c.get_editor_property("static_mesh")
        except Exception:
            sm = None
        if sm is not None:
            kind, note = assetmod._mesh_motion(sm)
            if kind is not None:
                entry["motion"] = kind
                entry["motion_note"] = note
        comps.append(entry)
    comps.sort(key=lambda e: -e["instances"])
    return {
        "label": a.get_actor_label(),
        "class": "InstancedFoliageActor",
        "what": "foliage container (resolved per component)",
        "components": comps,
    }


def _actor_entry(a, max_dist=500.0):
    e = attribute(a)
    b = _ue.bounds(a)
    loc = a.get_actor_location()
    rot = a.get_actor_rotation()
    e["location"] = [round(loc.x, 1), round(loc.y, 1), round(loc.z, 1)]
    e["rotation_deg"] = [round(rot.yaw, 1), round(rot.pitch, 1), round(rot.roll, 1)]
    e["tags"] = [str(t) for t in getattr(a, "tags", [])]
    if b["size"] != [0, 0, 0]:
        e["dims_cm"] = [round(v, 1) for v in b["size"]]
        e["at"] = [round(v, 1) for v in b["center"]]
        e["nearby_surfaces"] = _nearby_surfaces(a, b, max_dist=max_dist)
    meshes, worst = set(), (None, None)
    for c in a.get_components_by_class(unreal.StaticMeshComponent):
        try:
            sm = c.get_editor_property("static_mesh")
        except Exception:
            sm = None
        if sm is None:
            continue
        meshes.add(sm.get_name())
        kind, note = assetmod._mesh_motion(sm)
        if assetmod._MOTION_RANK[kind] > assetmod._MOTION_RANK[worst[0]]:
            worst = (kind, note)
    if meshes:
        e["meshes"] = sorted(meshes)
    if worst[0] is not None:
        e["motion"] = worst[0]
        e["motion_note"] = worst[1]
    return e


def selection(max_dist=500.0):
    """Live editor selection with dims, meshes, motion verdict, and 6-way surface gaps."""
    sel = _ue.actor_subsystem().get_selected_level_actors()
    if not sel:
        return {
            "selected": [],
            "entries": [],
            "note": "nothing is selected in the editor viewport",
        }
    entries = [
        (_ifa_entry(a) if isinstance(a, unreal.InstancedFoliageActor)
         else _actor_entry(a, max_dist=max_dist))
        for a in sel[:20]
    ]
    return {"selected": [a.get_actor_label() for a in sel], "count": len(sel), "entries": entries}


def _trace_full(world, start, direction):
    end = (start[0] + direction[0] * _RAY_CM,
           start[1] + direction[1] * _RAY_CM,
           start[2] + direction[2] * _RAY_CM)
    hr = unreal.SystemLibrary.line_trace_single(
        world, unreal.Vector(*start), unreal.Vector(*end),
        unreal.TraceTypeQuery.ECC_VISIBILITY, True, unreal.Array(unreal.Actor),
        unreal.DrawDebugTrace.NONE, True)
    if not hr:
        return None
    d = hr.to_dict()
    loc = d.get("location") or d.get("impact_point")
    item = d.get("item", d.get("hit_item", -1))
    return {
        "location": loc,
        "actor": d.get("hit_actor") or d.get("actor"),
        "component": d.get("hit_component") or d.get("component"),
        "item": int(item) if item is not None else -1,
    }


def _ray_answer(world, start, direction):
    hit = _trace_full(world, start, direction)
    if hit is None or hit["location"] is None:
        return {"looking_at": {"what": "nothing"},
                "verdict": "nothing within 10 km along the forward ray (sky)"}
    loc = hit["location"]
    pt = [round(loc.x, 1), round(loc.y, 1), round(loc.z, 1)]
    dist_m = round(math.dist(start, (loc.x, loc.y, loc.z)) / 100.0, 1)
    at = attribute(hit["actor"], hit["component"], hit["item"])
    return {
        "looking_at": at,
        "hit_point": pt,
        "distance_m": dist_m,
        "verdict": f"looking at {at.get('what', '?')}"
                   + (f" — '{at['label']}'" if at.get("label") else "")
                   + f", {dist_m} m away",
    }


def looking_at():
    cam = rendermod._camera()
    loc, fwd = cam[0], cam[1]
    out = _ray_answer(_ue.editor_world(), (loc.x, loc.y, loc.z), (fwd.x, fwd.y, fwd.z))
    out["camera"] = {"at": [round(loc.x, 1), round(loc.y, 1), round(loc.z, 1)]}
    return out


def _game_world():
    try:
        gw = unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_game_world()
    except Exception:
        gw = None
    if gw is None:
        try:
            gw = unreal.EditorLevelLibrary.get_game_world()
        except Exception:
            gw = None
    return gw


def pie_where():
    les = unreal.get_editor_subsystem(unreal.LevelEditorSubsystem)
    if not les.is_in_play_in_editor():
        return {"error": "not in Play — op=where reads the live PIE pawn"}
    gw = _game_world()
    if gw is None:
        return {"error": "could not resolve the PIE game world"}
    pawn = unreal.GameplayStatics.get_player_pawn(gw, 0)
    if pawn is None:
        return {"error": "no player pawn in the game world"}
    ploc = pawn.get_actor_location()
    out = {
        "standing": [round(ploc.x, 1), round(ploc.y, 1), round(ploc.z, 1)],
        "pawn": pawn.get_class().get_name(),
    }
    cm = unreal.GameplayStatics.get_player_camera_manager(gw, 0)
    if cm is not None:
        cloc = cm.get_camera_location()
        fwd = cm.get_camera_rotation().get_forward_vector()
        out.update(_ray_answer(gw, (cloc.x, cloc.y, cloc.z), (fwd.x, fwd.y, fwd.z)))
    return out
