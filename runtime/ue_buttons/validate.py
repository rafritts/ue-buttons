"""Forced correctness floor + UE quality/lint sweep + bidirectional `expect` tripwires.

Operates on ALL non-scaffolding level actors (`_ue.level_actors()`), not just `ueb`-tagged
actors, so pre-existing template/project maps (like FPS Template levels) are validated as
first-class scenes.

Three spatial floor checks:
  • ground       — intent-laden. Downward trace from the actor's center (indoor-safe: won't
                   hit ceilings above, hits StaticMesh floors/ramps/Landscape below).
  • penetration  — intent-laden. AABB interpenetration depth + separating nudge; declarable
                   via `expect` (optionally bounded by `max_depth`).
  • z_fight      — INTENT-FREE (never suppressible). Coplanar overlapping faces or duplicate
                   transforms.

`op=lint` adds the UE quality layers:
  • render gating chain (hidden/cull/empty or default materials)
  • SPEC-07 asset×usage rules (R1 pivot-WPO instanced, R2 per-instance standalone, R3 plugin)
  • Blueprint static compile-error scan (BS_ERROR)
  • Engine `EditorValidatorSubsystem`
"""
import fnmatch
import time

import unreal

from . import _state
from . import _ue
from . import render

CONTACT = 0.1        # cm
GROUND_EPS = 2.0     # cm — |base - ground| under this reads as resting
PEN_FLOOR = 1.0      # cm — interpenetration below this is contact noise
COPLANAR = 0.2       # cm — coplanar face band
GROUND_SEAT = 0.5    # cm — inside resting band, above coplanar band

_INTENT_FREE = ("z_fight",)
_LADEN = ("ground", "penetration")
GROUND = "ground"

_DEFAULT_MATERIALS = ("WorldGridMaterial", "DefaultMaterial")

if not hasattr(_state, "intents"):
    _state.intents = []
if not hasattr(_state, "drift"):
    _state.drift = [0.0]


# ── declared-intent registry (lives in never-reloaded _state.intents) ──────────

def _pair_key(check, a, b):
    return (check, frozenset((a, b)))


def _find_intent(check, a, b):
    key = _pair_key(check, a, b)
    for e in _state.intents:
        if _pair_key(e["check"], e["a"], e["b"]) == key:
            return e
    return None


def _actor_tags(label, actor_map=None):
    a = actor_map.get(label) if actor_map is not None else _ue.find_by_label(label)
    return {str(t) for t in getattr(a, "tags", [])} if a is not None else set()


def _token_matches(token, actor_label, actor_map=None, tag_cache=None):
    if token == actor_label:
        return True
    if tag_cache is not None:
        tags = tag_cache.get(actor_label)
        if tags is None:
            tags = _actor_tags(actor_label, actor_map)
            tag_cache[actor_label] = tags
        return token in tags
    return token in _actor_tags(actor_label, actor_map)


def _intent_for(check, x, y, actor_map=None, tag_cache=None):
    for e in _state.intents:
        if e["check"] != check:
            continue
        ea, eb = e["a"], e["b"]
        if check == GROUND:
            if _token_matches(ea, x, actor_map, tag_cache) and eb == GROUND:
                return e
            continue
        if (_token_matches(ea, x, actor_map, tag_cache) and _token_matches(eb, y, actor_map, tag_cache)) or \
           (_token_matches(ea, y, actor_map, tag_cache) and _token_matches(eb, x, actor_map, tag_cache)):
            return e
    return None


def _tag_exists(tok, all_tags=None):
    if all_tags is not None:
        return tok in all_tags
    return any(tok in _actor_tags(a.get_actor_label()) for a in _ue.level_actors())


def _prune_dead_intents(actor_map=None):
    if actor_map is None:
        all_lvl = _ue.level_actors()
        actor_map = {a.get_actor_label(): a for a in all_lvl}
    all_tags = set()
    for a in actor_map.values():
        for t in getattr(a, "tags", []):
            all_tags.add(str(t))
    changed = False
    for e in list(_state.intents):
        for tok in (e["a"], e["b"]):
            if tok == GROUND:
                continue
            if tok not in actor_map and not _tag_exists(tok, all_tags):
                _state.intents.remove(e)
                changed = True
                break
    return changed


def add_intent(a, b, reason, check="penetration", source="agent", max_depth=None):
    if check not in _LADEN:
        return {"error": f"'{check}' is intent-free — it can never be declared intended. "
                         f"Fix it instead. Declarable: {list(_LADEN)}"}
    if check == GROUND and not b:
        b = GROUND
    if not a or not b:
        return {"error": "expect needs both parties (a, b) of the intended relationship"}
    if not (reason or "").strip():
        return {"error": "expect needs a falsifiable reason — an assertion you can't justify "
                         "is a bug you're hiding."}
    e = _find_intent(check, a, b)
    if e is None:
        e = {"check": check, "a": a, "b": b, "reason": reason.strip(),
             "status": "holding", "source": source}
        _state.intents.append(e)
    else:
        e["reason"] = reason.strip()
        e["source"] = source
    if check == "penetration":
        e["max_depth"] = max_depth
        e["depth_at_decl"] = _pen_depth(a, b)
    return {"success": True, "intent": dict(e)}


def revoke_intent(a, b, check="penetration"):
    if check == GROUND and not b:
        b = GROUND
    e = _find_intent(check, a, b)
    if e is None:
        return {"error": f"no declared {check} intent for {a}↔{b}"}
    _state.intents.remove(e)
    return {"success": True, "revoked": {"check": check, "a": a, "b": b}}


def list_intents():
    return [dict(e) for e in _state.intents]


# ── spatial pool (all non-scaffolding, non-substrate level actors with extent) ──

_NON_GROUNDED_CLASSES = frozenset({
    "PointLight", "SpotLight", "RectLight", "DirectionalLight", "SkyLight",
    "DecalActor", "CameraActor", "CineCameraActor", "AmbientSound",
})


def _is_backdrop(actor):
    """True for non-colliding sky domes / backdrop meshes (e.g. SM_SkySphere) that envelop
    the entire level and must not trigger false penetration/z-fight findings."""
    smcs = actor.get_components_by_class(unreal.StaticMeshComponent)
    if not smcs:
        return False
    all_no_col = True
    for c in smcs:
        try:
            sm = c.get_editor_property("static_mesh")
            if sm is not None and "/Engine/EngineSky/" in sm.get_path_name():
                return True
        except Exception:
            pass
        try:
            prof = str(c.get_collision_profile_name())
            if prof != "NoCollision":
                all_no_col = False
        except Exception:
            all_no_col = False
    return all_no_col


def _is_spatial_prop(actor):
    if _ue.is_scaffold(actor) or _ue.is_substrate(actor) or _is_backdrop(actor):
        return False
    return True


def _spatial_actors(labels, actor_map=None, bounds_cache=None):
    out = []
    for lbl in labels:
        a = actor_map.get(lbl) if actor_map is not None else _ue.find_by_label(lbl)
        if a is None or not _is_spatial_prop(a):
            continue
        b = bounds_cache.get(lbl) if bounds_cache is not None else None
        if b is None:
            b = _ue.solid_bounds(a)
            if bounds_cache is not None:
                bounds_cache[lbl] = b
        if b["size"] == [0, 0, 0]:
            continue
        out.append((lbl, b))
    return out


def _neighbors(level_list=None, bounds_cache=None):
    out = []
    for a in (level_list if level_list is not None else _ue.level_actors()):
        if not _is_spatial_prop(a):
            continue
        lbl = a.get_actor_label()
        b = bounds_cache.get(lbl) if bounds_cache is not None else None
        if b is None:
            b = _ue.solid_bounds(a)
            if bounds_cache is not None:
                bounds_cache[lbl] = b
        if b["size"] == [0, 0, 0]:
            continue
        out.append((lbl, b))
    return out


def _overlaps(a, b):
    return [min(a["max"][i], b["max"][i]) - max(a["min"][i], b["min"][i]) for i in range(3)]


def _pen_depth(a_label, b_label):
    a = _ue.find_by_label(a_label)
    b = _ue.find_by_label(b_label)
    if a is None or b is None:
        return 0.0
    ov = _overlaps(_ue.solid_bounds(a), _ue.solid_bounds(b))
    return round(min(ov), 2) if all(o > 0 for o in ov) else 0.0


def _strict_ov(a, b, i):
    """Overlap strictly above the coplanar band so rotated blocks touching at a shared
    edge/corner (1e-5 cm float noise) don't fire bogus coplanar z-fight findings."""
    return (min(a["max"][i], b["max"][i]) - max(a["min"][i], b["min"][i])) > COPLANAR


# ── the three spatial detectors ────────────────────────────────────────────────

def _trace_support_z(actor, b, sx, sy, base_z):
    """9-point (3×3) bottom-footprint downward trace (center + 4 edge midpoints + 4 corners
    at 0.48 half-extent) returning the highest supporting surface z beneath the actor.
    Catches thin hollow crate rims, slatted pallets, and table legs reliably."""
    top_z = max(base_z + 5.0, b["center"][2])
    bot_z = base_z - 100000.0
    hx = b["size"][0] * 0.48
    hy = b["size"][1] * 0.48
    pts = [(sx, sy)]
    if hx > 2.0 and hy > 2.0:
        for dx in (-hx, 0.0, hx):
            for dy in (-hy, 0.0, hy):
                if dx != 0.0 or dy != 0.0:
                    pts.append((sx + dx, sy + dy))
    hits = []
    for px, py in pts:
        z = _ue.trace_ground(px, py, ignore=[actor], top=top_z, bottom=bot_z)
        if z is not None:
            hits.append(z)
    if not hits:
        return None
    return max(hits)


def _ground_findings(scope, actor_map=None):
    """Indoor-safe downward ground check: casts 9-point footprint traces from actor center Z
    downward (ignoring self), hitting StaticMesh floors, slatted pallets, hollow crate rims,
    ramps, or Landscape beneath without hitting ceilings overhead."""
    out, coplanar = [], []
    for lbl, b in scope:
        a = actor_map.get(lbl) if actor_map is not None else _ue.find_by_label(lbl)
        if a is None:
            continue
        if a.get_class().get_name() in _NON_GROUNDED_CLASSES:
            continue
        sx, sy, base_z = _ue.support_point(a, b)
        gz = _trace_support_z(a, b, sx, sy, base_z)
        if gz is None:
            # A foundation floor slab sitting at/below z=0 with nothing underneath is the floor.
            if base_z <= GROUND_EPS and max(b["size"][0], b["size"][1]) >= 400.0:
                continue
            out.append({
                "check": GROUND, "a": lbl, "b": GROUND, "kind": "unverifiable",
                "message": f"{lbl}: nothing traced beneath base (z={round(base_z, 1)}cm)",
            })
            continue
        gap = base_z - gz
        if gap > GROUND_EPS:
            out.append({
                "check": GROUND, "a": lbl, "b": GROUND, "depth": round(gap, 1),
                "message": f"{lbl} floats {round(gap, 1)}cm above support "
                           f"(base z={round(base_z, 1)}, support z={round(gz, 1)}) "
                           f"→ drop base to z={round(gz + GROUND_SEAT, 1)}",
            })
        elif gap < -GROUND_EPS:
            out.append({
                "check": GROUND, "a": lbl, "b": GROUND, "depth": round(-gap, 1),
                "message": f"{lbl} buried {round(-gap, 1)}cm "
                           f"(base z={round(base_z, 1)}, support z={round(gz, 1)}) "
                           f"→ raise base to z={round(gz + GROUND_SEAT, 1)}",
            })
        elif abs(gap) <= COPLANAR and render.is_renderable(a):
            coplanar.append({
                "check": "z_fight", "a": lbl, "b": GROUND,
                "message": f"{lbl} base is COPLANAR with support surface "
                           f"(gap {round(gap, 2)}cm ≤ {COPLANAR}cm) → lift {GROUND_SEAT}cm",
            })
    return out, coplanar


def _solid_pairs(scope, neighbors, actor_map=None, pad=0.0):
    """Fast X-axis sweep-and-prune over grounded solid actor pairs (avoids O(S×N²) UE scans)."""
    def _is_grounded_cls(lbl):
        a = actor_map.get(lbl) if actor_map is not None else _ue.find_by_label(lbl)
        return a is None or a.get_class().get_name() not in _NON_GROUNDED_CLASSES

    solid_scope = [(la, ba) for la, ba in scope if _is_grounded_cls(la)]
    solid_nb = [(lb, bb) for lb, bb in neighbors if _is_grounded_cls(lb)]
    solid_nb.sort(key=lambda item: item[1]["min"][0])
    scope_names = {lbl for lbl, _ in solid_scope}
    seen = set()

    for la, ba in solid_scope:
        amin_x = ba["min"][0] - pad
        amax_x = ba["max"][0] + pad
        amin_y = ba["min"][1] - pad
        amax_y = ba["max"][1] + pad
        amin_z = ba["min"][2] - pad
        amax_z = ba["max"][2] + pad
        for lb, bb in solid_nb:
            if bb["min"][0] > amax_x:
                break
            if lb == la:
                continue
            if bb["max"][0] < amin_x or bb["max"][1] < amin_y or bb["min"][1] > amax_y or bb["max"][2] < amin_z or bb["min"][2] > amax_z:
                continue
            key = frozenset((la, lb))
            if key in seen:
                continue
            if lb in scope_names:
                seen.add(key)
            yield la, ba, lb, bb


def _penetration_findings(scope, neighbors, actor_map=None):
    out = []
    for la, ba, lb, bb in _solid_pairs(scope, neighbors, actor_map=actor_map, pad=0.0):
        ov = _overlaps(ba, bb)
        if not all(o > 0 for o in ov):
            continue
        axis = min(range(3), key=lambda i: ov[i])
        depth = round(ov[axis], 1)
        if depth < PEN_FLOOR:
            continue
        sign = 1.0 if ba["center"][axis] >= bb["center"][axis] else -1.0
        nudge = [0.0, 0.0, 0.0]
        nudge[axis] = round(sign * depth, 1)
        axname = "XYZ"[axis]
        out.append({
            "check": "penetration", "a": la, "b": lb, "depth": depth,
            "message": f"{la} penetrates {lb} by {depth}cm along {axname} → nudge {nudge}",
        })
    return out


def _zfight_findings(scope, neighbors, actor_map=None, tag_cache=None):
    out = []
    for la, ba, lb, bb in _solid_pairs(scope, neighbors, actor_map=actor_map, pad=COPLANAR):
        planes = []
        coincident_axes = 0
        for i in range(3):
            other = [j for j in range(3) if j != i]
            if not all(_strict_ov(ba, bb, j) for j in other):
                continue
            if _overlaps(ba, bb)[i] <= COPLANAR:
                continue
            minc = abs(ba["min"][i] - bb["min"][i]) < COPLANAR
            maxc = abs(ba["max"][i] - bb["max"][i]) < COPLANAR
            if minc or maxc:
                planes.append("XYZ"[i])
            if minc and maxc:
                coincident_axes += 1
        if not planes:
            continue
        if coincident_axes == 3:
            out.append({
                "check": "z_fight", "a": la, "b": lb,
                "message": f"{la} is a DUPLICATE transform of {lb} (coincident) → delete one",
            })
        else:
            if _intent_for("penetration", la, lb, actor_map=actor_map, tag_cache=tag_cache) is not None:
                continue
            out.append({
                "check": "z_fight", "a": la, "b": lb,
                "message": f"{la}↔{lb} coplanar on {'/'.join(planes)} (z-fight)",
            })
    return out


# ── aggregator ─────────────────────────────────────────────────────────────────

def _empty(check):
    return {"declared": _declared_count(check), "new": [], "vanished": [],
            "deeper": [], "intended": 0, "hint": None}


def _declared_count(check):
    return len([e for e in _state.intents if e["check"] == check])


def _unresolved_reason(labels):
    if not labels:
        return "no spatial actors in scope"
    bits = []
    for lbl in labels:
        a = _ue.find_by_label(lbl)
        if a is None:
            bits.append(f"{lbl}: no such actor")
        elif _ue.is_substrate(a):
            bits.append(f"{lbl}: substrate")
        elif _ue.is_scaffold(a):
            bits.append(f"{lbl}: engine scaffolding")
        else:
            bits.append(f"{lbl}: zero-extent")
    return "; ".join(bits)


def _excluded_count(scope, neighbors, actor_map=None):
    labels = {lbl for lbl, _ in scope} | {lbl for lbl, _ in neighbors}
    n = 0
    for lbl in labels:
        a = actor_map.get(lbl) if actor_map is not None else _ue.find_by_label(lbl)
        if a is not None and not render.is_renderable(a):
            n += 1
    return n


def _class_hint(check, new):
    if len(new) < 6:
        return None
    counts = {}
    for f in new:
        for tok in (f["a"], f["b"]):
            counts[tok] = counts.get(tok, 0) + 1
    common, c = max(counts.items(), key=lambda kv: kv[1])
    if c < 6:
        return None
    if check == GROUND:
        return (f"{c} actors flagged on ground — tag the group via ueb.tag() in exec, "
                f"then validate op=expect check=ground a=<tag> once")
    return (f"{c} findings involve '{common}' — tag the instances via ueb.tag() in exec, "
            f"then validate op=expect a=<tag> b={common}")


def _classify(check, findings, scope, actor_map=None, tag_cache=None):
    scope_names = {lbl for lbl, _ in scope}
    intended, new, deeper = 0, [], []
    live_pairs = set()
    for f in findings:
        a, b = f["a"], f["b"]
        live_pairs.add(frozenset((a, b)))
        e = _intent_for(check, a, b, actor_map=actor_map, tag_cache=tag_cache)
        if e is None:
            new.append(f)
            continue
        md = e.get("max_depth")
        d = f.get("depth")
        if check == "penetration" and md is not None and d is not None and d > md + PEN_FLOOR:
            f = dict(f)
            f["message"] = f"{a}↔{b} {d}cm EXCEEDS declared max {md}cm — fix or raise max_depth"
            new.append(f)
            continue
        e["status"] = "holding"
        intended += 1
        d0 = e.get("depth_at_decl")
        if check == "penetration" and d:
            if not d0:
                e["depth_at_decl"] = d0 = d
            elif d > 2 * d0 + PEN_FLOOR:
                deeper.append({"a": a, "b": b, "now": d, "then": d0})

    vanished = []
    for e in _state.intents:
        if e["check"] != check:
            continue
        a, b = e["a"], e["b"]
        parties = [a] if b == GROUND else [a, b]
        is_obj = all((p in actor_map if actor_map is not None else _ue.find_by_label(p) is not None) for p in parties)
        touched = any(p in scope_names for p in parties)
        if is_obj and touched and frozenset((a, b)) not in live_pairs:
            e["status"] = "vanished"
            vanished.append({"a": a, "b": b, "reason": e["reason"]})

    return {
        "declared": _declared_count(check),
        "new": new,
        "vanished": vanished,
        "deeper": deeper,
        "intended": intended,
        "hint": _class_hint(check, new),
    }


def _render_line(zfight, ground, pen, verbose=False, excluded=0):
    cap = 999 if verbose else 4
    segs = []
    if zfight:
        shown = "; ".join(f["message"] for f in zfight[:cap])
        more = "" if verbose or len(zfight) <= cap else f" …(+{len(zfight) - cap})"
        segs.append(f"z_fight {len(zfight)}: {shown}{more}")
    for name, grp in (("ground", ground), ("penetration", pen)):
        parts = []
        if grp["declared"]:
            parts.append(f"{grp['declared']} intended")
        if grp["new"]:
            shown = "; ".join(f["message"] for f in grp["new"][:cap])
            more = ("" if verbose or len(grp["new"]) <= cap
                    else f" …(+{len(grp['new']) - cap}; validate op=run verbose=true)")
            parts.append(f"{len(grp['new'])} new: {shown}{more}")
        for v in grp["vanished"][:cap]:
            parts.append(f"VANISHED {v['a']}↔{v['b']} (declared intended — confirm or forget)")
        for d in grp.get("deeper", [])[:cap]:
            parts.append(f"DEEPER {d['a']}↔{d['b']} {d['now']}cm vs {d['then']}cm")
        if parts:
            segs.append(f"{name} " + " · ".join(parts))
        if grp.get("hint"):
            segs.append("↳ " + grp["hint"])
    excl = f"  [{excluded} excluded]" if excluded else ""
    if not segs:
        return f"validate: clean{excl}"
    return "validate: " + " | ".join(segs) + excl


def _expand_selectors(tokens, level_list=None):
    """Expand actor selectors: exact labels, glob patterns (`SR_*`, `WH_*`), and `tag:<name>`.

    Exact labels that don't exist are preserved as-is so callers still report `<label>: no such actor`.
    Returns `(expanded_labels, unmatched_selectors)`.
    """
    if not tokens:
        return [], []
    all_actors = list(level_list) if level_list is not None else list(_ue.level_actors())
    out = []
    seen = set()
    unmatched = []
    for raw in tokens:
        tok = str(raw).strip()
        if not tok:
            continue
        if tok.lower().startswith("tag:"):
            tag_val = tok[4:].strip()
            hits = [a.get_actor_label() for a in all_actors
                    if tag_val in {str(t) for t in getattr(a, "tags", [])}]
            if not hits:
                unmatched.append(tok)
            for lbl in sorted(hits):
                if lbl not in seen:
                    seen.add(lbl)
                    out.append(lbl)
        elif any(ch in tok for ch in ("*", "?", "[")):
            hits = [a.get_actor_label() for a in all_actors
                    if fnmatch.fnmatchcase(a.get_actor_label(), tok)]
            if not hits:
                unmatched.append(tok)
            for lbl in sorted(hits):
                if lbl not in seen:
                    seen.add(lbl)
                    out.append(lbl)
        else:
            if tok not in seen:
                seen.add(tok)
                out.append(tok)
    return out, unmatched


def run_validate(touched_labels=None, scene_wide=False, verbose=False):
    level_list = _ue.level_actors()
    actor_map = {a.get_actor_label(): a for a in level_list}
    bounds_cache = {}
    tag_cache = {}
    _prune_dead_intents(actor_map=actor_map)
    if scene_wide:
        scope = _neighbors(level_list=level_list, bounds_cache=bounds_cache)
        if not scope:
            return {
                "passed": True,
                "checked": 0,
                "intent_free": [],
                "ground": _empty(GROUND),
                "penetration": _empty("penetration"),
                "line": "validate: clean — no spatial actors in level",
            }
        neighbors = scope
    else:
        raw_list = [touched_labels] if isinstance(touched_labels, str) else list(touched_labels or [])
        expanded, unmatched = _expand_selectors(raw_list, level_list=level_list)
        scope = _spatial_actors(expanded, actor_map=actor_map, bounds_cache=bounds_cache)
        if not scope:
            reason = (
                ", ".join(f"{u}: matched 0 actors" for u in unmatched)
                if unmatched and not expanded
                else _unresolved_reason(expanded or raw_list)
            )
            return {
                "passed": None,
                "checked": 0,
                "intent_free": [],
                "ground": _empty(GROUND),
                "penetration": _empty("penetration"),
                "line": f"validate: nothing to check — {reason}",
            }
        neighbors = _neighbors(level_list=level_list, bounds_cache=bounds_cache)
    ground_raw, ground_coplanar = _ground_findings(scope, actor_map=actor_map)
    zfight = _zfight_findings(scope, neighbors, actor_map=actor_map, tag_cache=tag_cache) + ground_coplanar
    ground = _classify(GROUND, ground_raw, scope, actor_map=actor_map, tag_cache=tag_cache)
    pen = _classify("penetration", _penetration_findings(scope, neighbors, actor_map=actor_map), scope, actor_map=actor_map, tag_cache=tag_cache)
    excluded = _excluded_count(scope, neighbors, actor_map=actor_map)
    passed = (
        not zfight
        and not ground["new"] and not ground["vanished"]
        and not pen["new"] and not pen["vanished"] and not pen.get("deeper")
    )
    line = _render_line(zfight, ground, pen, verbose=verbose, excluded=excluded)
    return {
        "passed": passed,
        "checked": len(scope),
        "intent_free": zfight,
        "ground": ground,
        "penetration": pen,
        "line": line,
    }


# ── UE quality & multi-layer lint sweep (`validate op=lint`) ───────────────────

def _floor_findings(fl):
    out = []
    for f in fl["intent_free"]:
        out.append({"severity": "degrades", "source": "floor:z_fight", "subject": f["a"],
                    "message": f["message"],
                    "next": "z_fight is intent-free — apply the fix"})
    for check in ("ground", "penetration"):
        grp = fl[check]
        for f in grp["new"]:
            msg = f["message"]
            nxt = {"declare": f"validate op=expect a={f['a']} b={f['b']} check={check} reason=<why>"}
            if "→" in msg:
                nxt["fix"] = msg.split("→", 1)[1].strip()
            out.append({"severity": "degrades", "source": f"floor:{check}",
                        "subject": f["a"], "message": msg, "next": nxt})
        for v in grp["vanished"]:
            out.append({"severity": "degrades", "source": f"floor:{check}",
                        "subject": v["a"],
                        "message": f"declared {check} {v['a']}↔{v['b']} VANISHED (was: {v['reason']})",
                        "next": f"validate op=forget a={v['a']} b={v['b']} check={check}"})
        for d in grp.get("deeper", []):
            out.append({"severity": "degrades", "source": f"floor:{check}",
                        "subject": d["a"],
                        "message": f"{d['a']}↔{d['b']} {d['now']}cm now vs {d['then']}cm at declaration",
                        "next": "re-confirm or fix the sink"})
    return out


def _render_and_material_findings(actor_labels=None):
    """Check render gating chain and engine-default/empty materials across scoped actors."""
    out = []
    for a in _ue.level_actors():
        if _ue.is_substrate(a):
            continue
        lbl = a.get_actor_label()
        if actor_labels is not None and lbl not in actor_labels:
            continue
        w = render.walk_actor(a)
        if not w["draws"] and w["first_break"]:
            link, detail = w["first_break"]
            out.append({
                "severity": "degrades",
                "source": f"render:{link}",
                "subject": lbl,
                "message": f"{lbl}: {link} — {detail}",
                "next": f"feel op=render_state target={lbl}",
            })
    return out


def _engine_findings(asset_paths, deadline):
    findings, notes = [], []
    if not asset_paths:
        return findings, notes, 0, 0
    try:
        evs = unreal.get_editor_subsystem(unreal.EditorValidatorSubsystem)
        ar = unreal.AssetRegistryHelpers.get_asset_registry()
    except Exception:
        return findings, notes, 0, 0
    datas = []
    for pth in asset_paths:
        try:
            ad = ar.get_asset_by_object_path(pth)
        except Exception:
            ad = None
        if ad is not None and ad.is_valid():
            datas.append(ad)
    settings = unreal.ValidateAssetsSettings()
    settings.set_editor_property("collect_per_asset_details", True)
    settings.set_editor_property("show_if_no_failures", False)
    checked, chunk = 0, 25
    for i in range(0, len(datas), chunk):
        if time.monotonic() > deadline:
            notes.append(f"engine validators stopped at {checked}/{len(datas)} assets (budget)")
            break
        batch = datas[i:i + chunk]
        n_bad, res = evs.validate_assets_with_settings(batch, settings)
        checked += int(res.get_editor_property("num_checked"))
        if not n_bad:
            continue
        try:
            details = res.get_editor_property("assets_details")
            items = details.items() if hasattr(details, "items") else []
        except Exception:
            items = []
        extracted = 0
        for key, d in items:
            msgs, verdict = [], None
            for prop in ("validation_errors", "validation_warnings"):
                try:
                    msgs += [str(t) for t in d.get_editor_property(prop)]
                except Exception:
                    pass
            try:
                verdict = str(d.get_editor_property("result"))
            except Exception:
                pass
            if msgs or (verdict and "INVALID" in verdict.upper()):
                extracted += 1
                findings.append({
                    "severity": "engine", "source": "engine-validator",
                    "subject": str(key),
                    "message": f"{key}: {verdict or 'flagged'} — {'; '.join(msgs) or 'no detail'}",
                    "next": "open Message Log > Asset Check",
                })
        if extracted < n_bad:
            findings.append({
                "severity": "engine", "source": "engine-validator", "subject": "(batch)",
                "message": f"{n_bad - extracted} asset(s) failed engine validation with no readable details",
                "next": "open Message Log > Asset Check",
            })
    return findings, notes, checked, len(datas)


def lint(p):
    from . import lint as runtimelint
    from . import rules as rulesmod

    t0 = time.monotonic()
    deadline = t0 + float(p.get("seconds") or 20.0)
    scope = (p.get("scope") or "all").strip()
    stand_labels = actor_labels = None
    floor_targets = None
    notes = []

    if scope == "selection":
        from . import deixis
        sel = deixis.selection()
        if not sel.get("selected"):
            return {"error": "scope=selection but nothing is selected in the editor"}
        actor_labels = {
            e["label"] for e in sel.get("entries", [])
            if e.get("class") != "InstancedFoliageActor"
        }
        stand_labels = set() if actor_labels else None
        floor_targets = sorted(actor_labels)
    elif scope != "all":
        tokens = [s.strip() for s in scope.split(",") if s.strip()]
        expanded, unmatched = _expand_selectors(tokens)
        valid = [lbl for lbl in expanded if _ue.find_by_label(lbl) is not None]
        if not valid:
            return {"error": f"scope '{scope}' matched no actors in this level"}
        actor_labels = set(valid)
        stand_labels = set()
        floor_targets = sorted(valid)

    # Layer 1: spatial floor
    if floor_targets is None:
        fl = run_validate(scene_wide=True, verbose=True)
    elif floor_targets:
        fl = run_validate(floor_targets, verbose=True)
    else:
        fl = None
    floor = _floor_findings(fl) if fl else []
    if fl:
        notes.append(fl["line"])

    # Layer 2: render gating + default/empty materials
    rend_f = _render_and_material_findings(actor_labels)

    # Layer 3: SPEC-07 asset×usage rules
    rule_f, rule_notes, asset_paths, (swept, total_subj) = rulesmod.sweep(
        stand_labels, actor_labels, deadline)
    notes += rule_notes

    # Layer 4: Blueprint compile-error pre-scan (BS_ERROR)
    bp_f = []
    if scope == "all":
        try:
            for b in runtimelint._scan_broken_blueprints():
                bp_f.append({
                    "severity": "breaks" if b.get("severity") == "error" else "degrades",
                    "source": "blueprint:compile",
                    "subject": b.get("summary", ""),
                    "message": b.get("summary", ""),
                    "next": b.get("next", ""),
                })
        except Exception:
            pass

    # Layer 5: Engine EditorValidatorSubsystem
    eng_f, eng_notes, checked, total_assets = _engine_findings(asset_paths, deadline)
    notes += eng_notes

    findings = (
        bp_f
        + [f for f in rule_f if f["severity"] == "breaks"]
        + [f for f in rule_f if f["severity"] == "degrades"]
        + rend_f
        + floor
        + eng_f
    )
    for i, f in enumerate(findings, 1):
        f["n"] = f"F{i}"
    n_breaks = sum(1 for f in findings if f["severity"] == "breaks")
    n_eng = sum(1 for f in findings if f["severity"] == "engine")
    n_degr = len(findings) - n_breaks - n_eng
    summary = (
        "clean" if not findings
        else f"{len(findings)} finding(s) — {n_breaks} breaks, {n_degr} degrades, {n_eng} engine"
    )
    return {
        "success": True,
        "lint": {
            "scope": scope,
            "summary": summary,
            "passed": not findings,
            "findings": findings,
            "notes": notes,
            "coverage": {
                "subjects": f"{swept}/{total_subj}",
                "engine_assets": f"{checked}/{total_assets}",
                "seconds": round(time.monotonic() - t0, 1),
            },
        },
    }


# ── verb handler ───────────────────────────────────────────────────────────────

def handle(p):
    op = (p.get("op") or "run").strip().lower()
    if op == "run":
        if p.get("scope"):
            return lint(p)
        targets = p.get("targets")
        if isinstance(targets, str):
            targets = [s.strip() for s in targets.split(",") if s.strip()] or None
        res = run_validate(targets, scene_wide=not targets, verbose=bool(p.get("verbose")))
        rline = None
        if targets:
            expanded, _ = _expand_selectors(targets)
            if expanded:
                rline = render.render_line(expanded)
        return {"success": True, "validate": res, "render": rline}
    if op == "lint":
        return lint(p)
    if op == "expect":
        check = (p.get("check") or "penetration").strip()
        md = p.get("max_depth")
        return add_intent(
            p.get("a", ""), p.get("b", ""), p.get("reason", ""),
            check=check,
            max_depth=(float(md) if md not in (None, "", 0) else None),
        )
    if op == "forget":
        return revoke_intent(
            p.get("a", ""), p.get("b", ""),
            check=(p.get("check") or "penetration").strip(),
        )
    if op == "intended":
        _prune_dead_intents()
        return {"success": True, "intents": list_intents()}
    return {"error": f"unknown validate op '{op}'. known: run | lint | expect | forget | intended"}
