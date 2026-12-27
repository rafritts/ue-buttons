"""Tactile spatial perception calipers — UE cm, +X forward, +Y right, +Z up."""
import math

from . import _ue

CONTACT = 0.1     # cm — face-contact / flush / rests-on tolerance
FINE = 0.05       # cm — gap "touching" tolerance

_BEARINGS = [("N", 0.0), ("NE", 45.0), ("E", 90.0), ("SE", 135.0),
             ("S", 180.0), ("SW", 225.0), ("W", 270.0), ("NW", 315.0)]


def _need(label):
    a = _ue.find_by_label(label)
    if a is None:
        raise ValueError(f"no actor labelled '{label}'")
    return a


def clearance(p):
    """8-bearing + floor/ceiling enclosure probe from `at=[x,y,z]` (cm)."""
    at = p.get("at")
    if not at or len(at) < 3:
        return {"error": "clearance needs at=[x,y,z] — a world point to probe from"}
    x, y, z = float(at[0]), float(at[1]), float(at[2])
    rng = float(p.get("range_cm") or 10000.0)
    origin = [x, y, z]

    def ray(dx, dy, dz):
        end = [x + dx * rng, y + dy * rng, z + dz * rng]
        hit = _ue.trace_hit(origin, end)
        if hit is None:
            return None
        return round(math.dist([hit.x, hit.y, hit.z], origin), 1)

    floor = ray(0.0, 0.0, -1.0)
    ceiling = ray(0.0, 0.0, 1.0)
    walls, open_bearings = {}, []
    for name, bearing in _BEARINGS:
        a = math.radians(bearing)
        d = ray(math.cos(a), math.sin(a), 0.0)
        walls[name] = d
        if d is None:
            open_bearings.append(name)
    hit_walls = {k: v for k, v in walls.items() if v is not None}
    nearest = min(hit_walls.items(), key=lambda kv: kv[1]) if hit_walls else None

    leaks = []
    if ceiling is None:
        leaks.append("overhead (no ceiling within range — open to sky)")
    if open_bearings:
        leaks.append(f"horizontally: {', '.join(open_bearings)}")

    enclosed = ceiling is not None and not open_bearings and floor is not None
    if enclosed:
        verdict = "ENCLOSED — floor, ceiling, and wall on every bearing within range"
    elif floor is None:
        verdict = "NO FLOOR beneath this point within range"
    else:
        verdict = "OPEN — " + "; ".join(leaks)

    out = {"at": [round(x, 1), round(y, 1), round(z, 1)], "range_cm": rng,
           "floor_cm": floor, "ceiling_cm": ceiling, "walls_cm": walls,
           "open_bearings": open_bearings, "enclosed": enclosed, "verdict": verdict}
    if nearest:
        out["nearest_wall"] = {"bearing": nearest[0], "cm": nearest[1]}
    if floor is not None and ceiling is not None:
        out["headroom_cm"] = round(floor + ceiling, 1)
    if leaks:
        out["sky_leaks"] = leaks
    return out


def feel(p):
    op = (p.get("op") or "describe").strip().lower()
    if op == "describe":
        return _describe(p.get("target"))
    if op in ("distance", "distance_between"):
        return _distance_between(p.get("a"), p.get("b"), p.get("axis", "ANY"))
    if op in ("gap", "gap_between"):
        return _gap_between(p.get("a"), p.get("b"))
    if op in ("aligned", "is_aligned"):
        return _is_aligned(p.get("a"), p.get("b"), p.get("side", "CENTER_Z"),
                           float(p.get("tolerance", CONTACT)))
    if op == "clearance":
        return clearance(p)
    return {"error": f"unknown feel op '{op}'"}


def _ov(amin, amax, bmin, bmax):
    return amin < bmax and amax > bmin


def _relations(a, b):
    out = []
    ax_ov = _ov(a["min"][0], a["max"][0], b["min"][0], b["max"][0])
    ay_ov = _ov(a["min"][1], a["max"][1], b["min"][1], b["max"][1])
    az_ov = _ov(a["min"][2], a["max"][2], b["min"][2], b["max"][2])

    if ax_ov and ay_ov:
        if abs(a["min"][2] - b["max"][2]) < CONTACT:
            out.append("rests_on")
        elif abs(a["max"][2] - b["min"][2]) < CONTACT:
            out.append("directly_under")
    if az_ov and ax_ov:
        if abs(a["max"][1] - b["min"][1]) < CONTACT:
            out.append("flush_left_of")
        elif abs(a["min"][1] - b["max"][1]) < CONTACT:
            out.append("flush_right_of")
    if az_ov and ay_ov:
        if abs(a["min"][0] - b["max"][0]) < CONTACT:
            out.append("flush_in_front_of")
        elif abs(a["max"][0] - b["min"][0]) < CONTACT:
            out.append("flush_behind")
    return out


def _describe(label):
    a = _need(label)
    b = _ue.bounds(a)
    rel = []
    on_floor = abs(b["min"][2]) < CONTACT
    for other in _ue.level_actors():
        if other == a:
            continue
        ob = _ue.bounds(other)
        if ob["size"] == [0, 0, 0]:
            continue
        rs = _relations(b, ob)
        if rs:
            rel.append({"actor": other.get_actor_label(), "relations": rs})
    sx, sy, base_z = _ue.support_point(a, b)
    gz = _ue.trace_ground(sx, sy, ignore=[a], top=b["center"][2] + 5.0, bottom=base_z - 100000.0)
    ground_gap = round(base_z - gz, 2) if gz is not None else None
    return {
        "actor": label,
        "class": a.get_class().get_name(),
        "dims_cm": [round(v, 1) for v in b["size"]],
        "bounds": {k: [round(v, 1) for v in b[k]] for k in ("min", "max", "center")},
        "on_floor": on_floor,
        "ground_gap_cm": ground_gap,
        "relations": rel,
    }


_GEO_NEAR_RANGE = 500.0
_GEO_TRI_CAP = 200_000


def _geometry_nearest(actor_a, actor_b):
    import unreal
    meshes = []
    for actor in (actor_a, actor_b):
        comp = (actor.get_component_by_class(unreal.StaticMeshComponent)
                or actor.get_component_by_class(unreal.DynamicMeshComponent))
        if comp is None:
            return None
        sm = getattr(comp, "static_mesh", None)
        if sm is not None:
            try:
                if sm.get_num_triangles(0) > _GEO_TRI_CAP:
                    return None
            except Exception:
                pass
        try:
            dm = unreal.DynamicMesh()
            _, _, ok = unreal.GeometryScript_SceneUtils.copy_mesh_from_component(
                comp, dm, unreal.GeometryScriptCopyMeshFromComponentOptions(), True)
            if ok != unreal.GeometryScriptOutcomePins.SUCCESS:
                return None
            if dm.get_triangle_count() > _GEO_TRI_CAP:
                return None
            _, bvh = unreal.GeometryScript_MeshSpatial.build_bvh_for_mesh(dm)
        except Exception:
            return None
        meshes.append((dm, bvh))
    (dma, bva), (dmb, bvb) = meshes
    qo = unreal.GeometryScriptSpatialQueryOptions()

    def _nearest(dm, bvh, pt):
        _, hit, found = unreal.GeometryScript_MeshSpatial.find_nearest_point_on_mesh(
            dm, bvh, unreal.Vector(*pt), qo)
        if found != unreal.GeometryScriptSearchOutcomePins.FOUND:
            return None
        h = hit.get_editor_property("position")
        return [h.x, h.y, h.z]

    p = _nearest(dma, bva, _ue.bounds(actor_b)["center"])
    if p is None:
        return None
    q = None
    for _i in range(4):
        q = _nearest(dmb, bvb, p)
        if q is None:
            return None
        p2 = _nearest(dma, bva, q)
        if p2 is None:
            return None
        p = p2
    return {
        "distance_cm": round(math.dist(p, q), 2),
        "nearest_point_on_a": [round(v, 1) for v in p],
        "nearest_point_on_b": [round(v, 1) for v in q],
    }


def _distance_between(la, lb, axis):
    aa, ab = _need(la), _need(lb)
    a, b = _ue.bounds(aa), _ue.bounds(ab)
    axis = (axis or "ANY").upper()
    if axis in ("X", "Y", "Z"):
        i = "XYZ".index(axis)
        return {"a": la, "b": lb, "axis": axis, "measured": "centre-to-centre",
                "distance_cm": round(abs(a["center"][i] - b["center"][i]), 2)}
    gaps = [max(b["min"][i] - a["max"][i], a["min"][i] - b["max"][i], 0.0) for i in range(3)]
    surf = math.sqrt(sum(g * g for g in gaps))
    out = {"a": la, "b": lb, "axis": "ANY", "measured": "nearest-surface (AABB)",
           "distance_cm": round(surf, 2),
           "centre_to_centre_cm": round(math.dist(a["center"], b["center"]), 2)}
    if surf < _GEO_NEAR_RANGE:
        geo = _geometry_nearest(aa, ab)
        if geo is not None:
            out["aabb_distance_cm"] = out["distance_cm"]
            out["distance_cm"] = geo["distance_cm"]
            out["measured"] = "nearest-surface (mesh geometry, BVH)"
            out["nearest_point_on_a"] = geo["nearest_point_on_a"]
            out["nearest_point_on_b"] = geo["nearest_point_on_b"]
    return out


def _gap_between(la, lb):
    a, b = _ue.bounds(_need(la)), _ue.bounds(_need(lb))
    g = {}
    for i, ax in enumerate("xyz"):
        g[ax] = round(max(b["min"][i] - a["max"][i], a["min"][i] - b["max"][i]), 2)
    touching = [ax.upper() for ax in "xyz" if abs(g[ax]) < FINE]
    return {"a": la, "b": lb, "gap_cm": g, "touching_on_axes": touching}


def _side_scalars(a, b, side):
    S = side.upper()
    pick = {
        "TOP": (a["max"][2], b["max"][2]), "BOTTOM": (a["min"][2], b["min"][2]),
        "FRONT": (a["max"][0], b["max"][0]), "BACK": (a["min"][0], b["min"][0]),
        "RIGHT": (a["max"][1], b["max"][1]), "LEFT": (a["min"][1], b["min"][1]),
        "CENTER_X": (a["center"][0], b["center"][0]),
        "CENTER_Y": (a["center"][1], b["center"][1]),
        "CENTER_Z": (a["center"][2], b["center"][2]),
    }
    if S not in pick:
        raise ValueError(f"unknown side '{side}'. known: {sorted(pick)}")
    return pick[S]


def _is_aligned(la, lb, side, tol):
    a, b = _ue.bounds(_need(la)), _ue.bounds(_need(lb))
    va, vb = _side_scalars(a, b, side)
    return {"a": la, "b": lb, "side": side.upper(),
            "aligned": abs(va - vb) < tol,
            "difference_cm": round(va - vb, 2)}
