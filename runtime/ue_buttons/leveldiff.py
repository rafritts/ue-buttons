"""SPEC-16 — whole-outliner blast-radius diff. Maximally truthful, verb-blind.

Snapshots every loaded actor (+ components in `full` mode) keyed by stable actor GUID,
diffs before/after states at field resolution, raises the OPPENHEIMER question when
removals / big ΔZ / broad blast radii appear, and backs the SPEC-15 external-mutation
interlock.
"""
import unreal

SPATIAL = "spatial"   # location + world bounds only (fast path)
FULL = "full"         # complete UPROPERTY walk incl. components (default)
DEFAULT_MODE = FULL

_TRANSIENT_DENYLIST = frozenset()
_SKIP_FIELDS = frozenset({"actor_guid", "actor_instance_guid"})
_MAX_FIELDS_REPORTED = 25
_EMPTY_GUID = "00000000000000000000000000000000"


def _key(actor):
    """Stable identity: actor GUID string, or object path name if empty/unreadable."""
    try:
        g = actor.get_editor_property("actor_guid")
        s = g.to_string()
        if s and s != _EMPTY_GUID:
            return s
    except Exception:
        pass
    return actor.get_path_name()


def _canon(v, depth=0):
    if v is None or isinstance(v, (bool, int, str)):
        return v
    if isinstance(v, float):
        return round(v, 3)
    if isinstance(v, unreal.Name):
        return str(v)
    if isinstance(v, unreal.Vector):
        return [round(v.x, 2), round(v.y, 2), round(v.z, 2)]
    if isinstance(v, unreal.Rotator):
        return [round(v.roll, 2), round(v.pitch, 2), round(v.yaw, 2)]
    if isinstance(v, unreal.LinearColor):
        return [round(v.r, 3), round(v.g, 3), round(v.b, 3), round(v.a, 3)]
    if isinstance(v, unreal.Color):
        return [v.r, v.g, v.b, v.a]
    if isinstance(v, unreal.Object):
        p = v.get_path_name()
        if p.startswith(("/Game", "/Engine", "/Script")) and ":" not in p.rsplit(".", 1)[-1]:
            return "asset:" + p
        return "obj:" + v.get_name()
    if isinstance(v, (list, tuple, unreal.Array, unreal.Set)):
        if depth >= 2:
            return "<%s:%d>" % (type(v).__name__, len(v))
        return [_canon(x, depth + 1) for x in list(v)[:64]]
    if isinstance(v, unreal.Map):
        try:
            return sorted((str(k), _canon(val, depth + 1)) for k, val in v.items())
        except Exception:
            return "<map:%d>" % len(v)
    if isinstance(v, unreal.StructBase):
        try:
            et = v.export_text()
            if isinstance(et, str) and et:
                return et
        except Exception:
            pass
        try:
            t = v.to_tuple()
            if t:
                return _canon(list(t), depth + 1)
        except Exception:
            pass
        try:
            s = v.to_string()
            if s:
                return s
        except Exception:
            pass
        return "<struct:%s>" % type(v).__name__
    if hasattr(unreal, "EnumBase") and isinstance(v, unreal.EnumBase):
        return "%s.%s" % (type(v).__name__, getattr(v, "name", str(v)))
    return "<%s>" % type(v).__name__


def _prop_names(obj):
    pc = type(obj)
    out = []
    for n in dir(pc):
        if n.startswith("_") or n in _SKIP_FIELDS:
            continue
        try:
            if type(getattr(pc, n)).__name__ == "getset_descriptor":
                out.append(n)
        except Exception:
            pass
    return out


def _walk(obj, prefix, into, denylist):
    for n in _prop_names(obj):
        key = prefix + n
        if key in denylist:
            continue
        try:
            into[key] = _canon(obj.get_editor_property(n))
        except Exception:
            continue


_SKIP_COMPONENT_CLASSES = ("BillboardComponent", "MaterialBillboardComponent", "ArrowComponent")


def _skip_component(comp):
    cname = type(comp).__name__
    if cname in _SKIP_COMPONENT_CLASSES:
        return True
    try:
        if comp.get_class().get_name() in _SKIP_COMPONENT_CLASSES:
            return True
    except Exception:
        pass
    return False


def _actor_state(actor, mode):
    state = {}
    loc = actor.get_actor_location()
    state["location"] = [round(loc.x, 2), round(loc.y, 2), round(loc.z, 2)]
    try:
        o, e = actor.get_actor_bounds(False)
        state["bounds"] = [round(o.x, 1), round(o.y, 1), round(o.z, 1),
                           round(e.x, 1), round(e.y, 1), round(e.z, 1)]
    except Exception:
        pass
    if mode == SPATIAL:
        return state
    _walk(actor, "", state, _TRANSIENT_DENYLIST)
    try:
        comps = actor.get_components_by_class(unreal.ActorComponent)
    except Exception:
        comps = []
    for c in comps:
        if _skip_component(c):
            continue
        try:
            _walk(c, "comp:" + c.get_name() + "/", state, _TRANSIENT_DENYLIST)
        except Exception:
            continue
    return state


def snapshot(mode=DEFAULT_MODE):
    eas = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
    out = {}
    for a in eas.get_all_level_actors():
        try:
            out[_key(a)] = {
                "label": a.get_actor_label(),
                "cls": a.get_class().get_name(),
                "state": _actor_state(a, mode),
            }
        except Exception:
            continue
    return out


def _field_diff(before, after, verbose=False):
    fields = []
    for path in sorted(set(before) | set(after)):
        b, a = before.get(path), after.get(path)
        if b != a:
            fields.append({"path": path, "before": b, "after": a})
    if not verbose and len(fields) > _MAX_FIELDS_REPORTED:
        extra = len(fields) - _MAX_FIELDS_REPORTED
        fields = fields[:_MAX_FIELDS_REPORTED]
        fields.append({
            "path": "…",
            "before": None,
            "after": "+%d more field(s) changed (use verbose=true for full dump)" % extra,
        })
    return fields


def _partitioned():
    try:
        w = unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_editor_world()
        return unreal.WorldPartitionBlueprintLibrary.get_data_layer_manager(w) is not None
    except Exception:
        return False


_FLAG_DELETE = True
_FLAG_MAX_DZ_CM = 10000.0
_FLAG_CHANGED_COUNT = 20


def _max_dz(changed):
    best = 0.0
    for c in changed:
        for f in c["fields"]:
            b, a = f["before"], f["after"]
            if isinstance(b, list) and isinstance(a, list) and len(b) == len(a):
                if f["path"] in ("location", "bounds") or f["path"].endswith("/relative_location"):
                    try:
                        best = max(best, abs(float(a[2]) - float(b[2])))
                    except (TypeError, ValueError):
                        pass
    return best


def _flag(delta, changed):
    reasons = []
    if _FLAG_DELETE and delta["removed"]:
        labels = ", ".join(r["label"] for r in delta["removed"][:5])
        reasons.append("%d actor(s) REMOVED (%s)" % (len(delta["removed"]), labels))
    dz = _max_dz(changed)
    if dz >= _FLAG_MAX_DZ_CM:
        reasons.append("max ΔZ %.1f m" % (dz / 100.0))
    n = len(changed) + len(delta["removed"])
    if n >= _FLAG_CHANGED_COUNT:
        reasons.append("%d actors changed/removed" % n)
    if not reasons:
        return None
    return "OPPENHEIMER: " + "; ".join(reasons) + " — intended?"


def diff(before, after, verbose=False):
    added = [{"key": k, "label": after[k]["label"], "cls": after[k]["cls"]}
             for k in after if k not in before]
    removed = [{"key": k, "label": before[k]["label"], "cls": before[k]["cls"]}
               for k in before if k not in after]
    changed = []
    for k in before:
        if k not in after:
            continue
        fd = _field_diff(before[k]["state"], after[k]["state"], verbose=verbose)
        if fd:
            changed.append({
                "key": k,
                "label": after[k]["label"],
                "cls": after[k]["cls"],
                "fields": fd,
            })
    delta = {
        "added": added,
        "removed": removed,
        "changed": changed,
        "summary": "+%d −%d ~%d" % (len(added), len(removed), len(changed)),
    }
    delta["flag"] = _flag(delta, changed)
    if removed and _partitioned():
        delta["removed_note"] = (
            "world-partitioned map: a `removed` actor MAY have streamed out rather than "
            "been deleted (only loaded actors enumerate)."
        )
    return delta


def render_lines(delta, mode, verbose=False):
    a, r, c = len(delta["added"]), len(delta["removed"]), len(delta["changed"])
    head = "  level Δ:    %s  (%s)" % (delta["summary"], mode)
    if not (a or r or c):
        return [head]
    cap = 10 ** 9 if verbose else 8
    lines = ["── level delta (%s) ─────────────────────" % mode, "  " + delta["summary"]]
    if delta.get("flag"):
        lines.append("  ⚠ " + delta["flag"])
    if delta.get("removed_note"):
        lines.append("  ⓘ " + delta["removed_note"])
    for r_ in delta["removed"][:cap]:
        lines.append("  − %s [%s]" % (r_["label"], r_["cls"]))
    for a_ in delta["added"][:cap]:
        lines.append("  + %s [%s]" % (a_["label"], a_["cls"]))
    fcap = (10 ** 9 if verbose else 4)
    for c_ in delta["changed"][:cap]:
        paths = ", ".join(f["path"] for f in c_["fields"][:fcap])
        more = "" if len(c_["fields"]) <= fcap else " +%d" % (len(c_["fields"]) - fcap)
        lines.append("  ~ %s [%s]: %s%s" % (c_["label"], c_["cls"], paths, more))
    dropped = max(0, r - cap) + max(0, a - cap) + max(0, c - cap)
    if dropped:
        lines.append("  … +%d more (scene op=diff verbose=true for full list)" % dropped)
    lines.append("────────────────────────────────────────")
    return lines
