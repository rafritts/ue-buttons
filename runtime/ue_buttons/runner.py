"""Phased Python/`unreal` execution engine (`exec`) + `ueb` helper namespace.

Mirrors blender-buttons' `extension/runner.py` adapted to UE 5.8 conventions (cm,
+X forward/north, +Y right/east, +Z up, [yaw, pitch, roll] degrees) and ue-buttons'
Prime Directive (honest rollback disclosure, SPEC-16 whole-outliner diff, scoped
validate/render, and 1:1 editor transaction accounting).
"""
import contextlib
import io
import math
import os
import random
import sys
import time
import traceback

import unreal

from . import _state
from . import _ue
from . import asset as assetmod
from . import deixis
from . import leveldiff
from . import material as materialmod
from . import relational
from . import render as rendermod
from . import rules as rulesmod
from . import validate as validatemod

# Engine scaffolding classes that auto-tagging must never stamp as `ueb`.
_SCAFFOLD_PREFIXES = ("WorldPartition", "HLOD", "Landscape")
_SCAFFOLD_EXACT = frozenset({"WorldSettings", "Brush", "LevelBounds"})

_CARDINAL_DIRS = {
    "+X": (1.0, 0.0, 0.0),
    "-X": (-1.0, 0.0, 0.0),
    "+Y": (0.0, 1.0, 0.0),
    "-Y": (0.0, -1.0, 0.0),
    "+Z": (0.0, 0.0, 1.0),
    "-Z": (0.0, 0.0, -1.0),
}

_LIGHT_CLASSES = {
    "point": "PointLight",
    "spot": "SpotLight",
    "rect": "RectLight",
    "directional": "DirectionalLight",
}

_STDOUT_LIMIT = 4000


def _trim(text, limit=_STDOUT_LIMIT):
    if not text:
        return ""
    if len(text) <= limit:
        return text
    return text[:limit] + f"\n... (truncated, {len(text)} total chars)"


def _as_actor(actor_or_label):
    if isinstance(actor_or_label, str):
        a = _ue.find_by_label(actor_or_label)
        if a is None:
            raise ValueError(f"Actor '{actor_or_label}' not found")
        return a
    if actor_or_label is None:
        raise ValueError("Actor cannot be None")
    return actor_or_label


def _ensure_tags(actor, extra_tags=None):
    """Stamp `ueb` plus any extra tags on actor without duplicates; return newly added names."""
    have = {str(t) for t in actor.tags}
    cur = list(actor.tags)
    added = []
    want = [_ue.UEB_TAG]
    if extra_tags:
        want.extend(str(t).strip() for t in extra_tags if str(t).strip())
    for s in want:
        if s not in have:
            cur.append(unreal.Name(s))
            have.add(s)
            added.append(s)
    if added:
        actor.tags = cur
    return added


def _resolve_material(query):
    """Resolve a material short name or /Game path to a loaded MaterialInterface asset."""
    if not query:
        raise ValueError("Material query cannot be empty")
    if isinstance(query, str) and query.startswith(("/Game/", "/Engine/")):
        mat = _ue.load_asset(query)
        if mat is not None:
            return mat, query
    mpath, cands = assetmod._resolve_asset_path(
        query, classes=["Material", "MaterialInstanceConstant", "MaterialInterface"]
    )
    if mpath is None:
        if not cands:
            raise ValueError(f"No material matches '{query}'")
        raise ValueError(f"Material '{query}' is ambiguous: {cands[:10]}")
    mat = _ue.load_asset(mpath)
    if mat is None:
        raise ValueError(f"Could not load material '{mpath}'")
    return mat, mpath


def _norm_dir(direction):
    if isinstance(direction, str):
        key = direction.strip().upper()
        if key not in _CARDINAL_DIRS:
            raise ValueError(
                f"Unknown direction {direction!r}; use one of {sorted(_CARDINAL_DIRS)} or [dx,dy,dz]"
            )
        return _CARDINAL_DIRS[key]
    dx, dy, dz = float(direction[0]), float(direction[1]), float(direction[2])
    mag = math.sqrt(dx * dx + dy * dy + dz * dz)
    if mag < 1e-8:
        raise ValueError("Direction vector cannot be zero")
    return (dx / mag, dy / mag, dz / mag)


def _ortho_basis(d):
    """Return orthonormal (u, v) spanning the plane perpendicular to unit vector d."""
    up = (0.0, 0.0, 1.0) if abs(d[2]) < 0.9 else (1.0, 0.0, 0.0)
    ux = up[1] * d[2] - up[2] * d[1]
    uy = up[2] * d[0] - up[0] * d[2]
    uz = up[0] * d[1] - up[1] * d[0]
    um = math.sqrt(ux * ux + uy * uy + uz * uz)
    u = (ux / um, uy / um, uz / um)
    vx = d[1] * u[2] - d[2] * u[1]
    vy = d[2] * u[0] - d[0] * u[2]
    vz = d[0] * u[1] - d[1] * u[0]
    return u, (vx, vy, vz)


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _face_ray_origins(b, d, grid=3, push=0.5, inset=0.85):
    """Generate grid×grid ray origins `push` cm inside the actor's face perpendicular to d."""
    mn, mx = b["min"], b["max"]
    corners = [
        (x, y, z)
        for x in (mn[0], mx[0])
        for y in (mn[1], mx[1])
        for z in (mn[2], mx[2])
    ]
    u, v = _ortho_basis(d)
    d_vals = [_dot(c, d) for c in corners]
    u_vals = [_dot(c, u) for c in corners]
    v_vals = [_dot(c, v) for c in corners]
    d_max = max(d_vals) - push
    u_mid = 0.5 * (min(u_vals) + max(u_vals))
    v_mid = 0.5 * (min(v_vals) + max(v_vals))
    u_half = 0.5 * (max(u_vals) - min(u_vals)) * inset
    v_half = 0.5 * (max(v_vals) - min(v_vals)) * inset
    n = max(1, int(grid))
    if n == 1:
        us, vs = [u_mid], [v_mid]
    else:
        us = [u_mid + u_half * (-1.0 + 2.0 * i / (n - 1)) for i in range(n)]
        vs = [v_mid + v_half * (-1.0 + 2.0 * i / (n - 1)) for i in range(n)]
    origins = []
    for uu in us:
        for vv in vs:
            origins.append((
                d[0] * d_max + u[0] * uu + v[0] * vv,
                d[1] * d_max + u[1] * uu + v[1] * vv,
                d[2] * d_max + u[2] * uu + v[2] * vv,
            ))
    return origins


class UEBHelpers:
    """Ergonomic helpers injected as `ueb` into every `exec` call (cm, +X fwd, +Y right, +Z up)."""

    # ── lookup & tagging ──────────────────────────────────────────────────────
    def actor(self, label):
        return _as_actor(label)

    def tag(self, actor_or_label, *tags):
        a = _as_actor(actor_or_label)
        return _ensure_tags(a, tags)

    def selection(self):
        return deixis.selection()

    def looking_at(self):
        return deixis.looking_at()

    # ── bounds, traces & placement ────────────────────────────────────────────
    def bounds(self, actor_or_label):
        return _ue.bounds(_as_actor(actor_or_label))

    def trace(self, start, end, ignore=None):
        return _ue.trace_hit(start, end, ignore=ignore)

    def trace_ground(self, x, y, ignore=None):
        return _ue.trace_ground(x, y, ignore=ignore)

    def rest_on(self, actor_or_label, target=None, z=None, offset=None):
        """Seat actor AABB bottom onto target top, explicit world z, or traced ground."""
        a = _as_actor(actor_or_label)
        b = _ue.bounds(a)
        zmin = b["min"][2]
        if target is not None:
            tgt = _as_actor(target)
            support_z = _ue.bounds(tgt)["max"][2]
            off = 0.0 if offset is None else float(offset)
        elif z is not None:
            support_z = float(z)
            off = 0.0 if offset is None else float(offset)
        else:
            cx, cy = b["center"][0], b["center"][1]
            gz = _ue.trace_ground(cx, cy, ignore=a)
            if gz is None:
                raise RuntimeError(f"No ground hit beneath '{a.get_actor_label()}' at ({cx:.1f}, {cy:.1f})")
            support_z = float(gz)
            off = validatemod.GROUND_SEAT if offset is None else float(offset)
        desired_center_z = support_z + off + (b["size"][2] * 0.5)
        delta = _ue.pivot_to_center_delta(a)
        loc = a.get_actor_location()
        new_z = desired_center_z - delta[2]
        dz = (support_z + off) - zmin
        a.set_actor_location(unreal.Vector(loc.x, loc.y, new_z), False, False)
        return {
            "actor": a.get_actor_label(),
            "support_z": round(support_z, 3),
            "shifted_z": round(dz, 3),
        }

    def snap_flush(self, actor_or_label, direction, max_dist=1000.0, offset=None, grid=3):
        """Cast a grid×grid ray bundle from inside the actor's face along direction and stop on the proudest hit."""
        a = _as_actor(actor_or_label)
        d = _norm_dir(direction)
        b = _ue.bounds(a)
        push = 0.5
        if offset is None:
            off = validatemod.GROUND_SEAT if d[2] < -0.95 else 0.2
        else:
            off = float(offset)
        origins = _face_ray_origins(b, d, grid=grid, push=push)
        best_dist = None
        best_pt = None
        best_actor = None
        ray_len = float(max_dist) + push
        for o in origins:
            end = (o[0] + d[0] * ray_len, o[1] + d[1] * ray_len, o[2] + d[2] * ray_len)
            hit_loc, hit_actor = _ue._trace_with_actor(o, end, [a])
            if hit_loc is None:
                continue
            dist = _dot((hit_loc.x - o[0], hit_loc.y - o[1], hit_loc.z - o[2]), d)
            if dist < 0.0:
                continue
            if best_dist is None or dist < best_dist:
                best_dist = dist
                best_pt = [round(hit_loc.x, 3), round(hit_loc.y, 3), round(hit_loc.z, 3)]
                best_actor = hit_actor.get_actor_label() if hit_actor is not None else None
        if best_dist is None:
            raise RuntimeError(
                f"snap_flush found no surface within {max_dist} cm of '{a.get_actor_label()}' along {d}"
            )
        gap_before = best_dist - push
        shift = gap_before - off
        loc = a.get_actor_location()
        a.set_actor_location(
            unreal.Vector(loc.x + d[0] * shift, loc.y + d[1] * shift, loc.z + d[2] * shift),
            False,
            False,
        )
        return {
            "actor": a.get_actor_label(),
            "direction": [round(x, 4) for x in d],
            "hit_actor": best_actor,
            "hit_point": best_pt,
            "gap_before_cm": round(gap_before, 3),
            "shifted_cm": round(shift, 3),
        }

    def attach_socket(self, child, parent, socket_name, snap=True):
        """Attach child actor to parent actor's socket (for modular ship/mech/base hardpoints)."""
        c = _as_actor(child)
        p = _as_actor(parent)
        rule = unreal.AttachmentRule.SNAP_TO_TARGET if snap else unreal.AttachmentRule.KEEP_WORLD
        c.attach_to_actor(p, unreal.Name(str(socket_name)), rule, rule, unreal.AttachmentRule.KEEP_WORLD, False)
        return {
            "child": c.get_actor_label(),
            "parent": p.get_actor_label(),
            "socket": str(socket_name),
            "snapped": bool(snap),
        }

    # ── spawning, lighting, decals & materials ────────────────────────────────
    def spawn_asset(self, asset_query, label, location=(0.0, 0.0, 0.0), yaw=0.0, ground=False, tags=None):
        """Resolve a StaticMesh or Blueprint by name or /Game path, spawn tagged `ueb`, optionally ground-snap."""
        path, cands = assetmod._resolve_asset_path(asset_query)
        if path is None:
            if not cands:
                raise ValueError(f"No asset matches '{asset_query}'")
            raise ValueError(f"Asset '{asset_query}' is ambiguous: {cands[:10]}")
        is_bp = unreal.EditorAssetLibrary.load_blueprint_class(path) is not None
        if is_bp:
            a = _ue.spawn_blueprint(path, location)
        else:
            a = _ue.spawn_static_mesh(path, location)
        a.set_actor_label(label)
        if yaw:
            a.set_actor_rotation(unreal.Rotator(yaw=float(yaw), pitch=0.0, roll=0.0), False)
        _ensure_tags(a, tags)
        if ground:
            self.rest_on(a, target=None, z=None)
        return a

    def spawn_light(self, kind, label, location, intensity=1000.0, color=(1.0, 1.0, 1.0),
                    rotation=(0.0, 0.0, 0.0), attenuation_radius=None, temperature=None, tags=None):
        """Spawn a PointLight / SpotLight / RectLight / DirectionalLight tagged `ueb`."""
        k = str(kind).strip().lower()
        cls_name = _LIGHT_CLASSES.get(k)
        if cls_name is None:
            raise ValueError(f"Unknown light kind {kind!r}; known: {sorted(_LIGHT_CLASSES)}")
        cls = getattr(unreal, cls_name)
        a = _ue.actor_subsystem().spawn_actor_from_class(
            cls, unreal.Vector(float(location[0]), float(location[1]), float(location[2]))
        )
        a.set_actor_label(label)
        a.set_actor_rotation(
            unreal.Rotator(yaw=float(rotation[0]), pitch=float(rotation[1]), roll=float(rotation[2])),
            False,
        )
        _ensure_tags(a, tags)
        lc = a.get_editor_property("light_component") if hasattr(a, "get_editor_property") else None
        if lc is None:
            lc = a.get_component_by_class(unreal.LightComponent)
        if lc is not None:
            lc.set_intensity(float(intensity))
            lin = unreal.LinearColor(float(color[0]), float(color[1]), float(color[2]), 1.0)
            if hasattr(lc, "set_light_color"):
                lc.set_light_color(lin)
            else:
                lc.set_editor_property("light_color", lin)
            if attenuation_radius is not None:
                if hasattr(lc, "set_attenuation_radius"):
                    lc.set_attenuation_radius(float(attenuation_radius))
                else:
                    lc.set_editor_property("attenuation_radius", float(attenuation_radius))
            if temperature is not None:
                lc.set_editor_property("use_temperature", True)
                if hasattr(lc, "set_temperature"):
                    lc.set_temperature(float(temperature))
                else:
                    lc.set_editor_property("temperature", float(temperature))
        return a

    def spawn_decal(self, material_query, label, location, size=(200.0, 200.0, 100.0),
                    rotation=(0.0, -90.0, 0.0), sort_order=0, tags=None):
        """Spawn a Deferred DecalActor with resolved material, size (cm), rotation [yaw, pitch, roll]."""
        mat, _mpath = _resolve_material(material_query)
        a = _ue.actor_subsystem().spawn_actor_from_class(
            unreal.DecalActor,
            unreal.Vector(float(location[0]), float(location[1]), float(location[2])),
        )
        a.set_actor_label(label)
        a.set_actor_rotation(
            unreal.Rotator(yaw=float(rotation[0]), pitch=float(rotation[1]), roll=float(rotation[2])),
            False,
        )
        _ensure_tags(a, tags)
        dc = a.get_component_by_class(unreal.DecalComponent)
        if dc is None:
            dc = a.get_editor_property("decal")
        if dc is not None:
            dc.set_decal_material(mat)
            dc.set_editor_property(
                "decal_size", unreal.Vector(float(size[0]), float(size[1]), float(size[2]))
            )
            dc.set_editor_property("sort_order", int(sort_order))
        return a

    def material_instance(self, parent, name, textures=None, scalars=None, folder="/Game/UEB_Materials"):
        """Author a MaterialInstanceConstant via the `material` verb."""
        return materialmod.handle({
            "op": "instance",
            "parent": parent,
            "name": name,
            "textures": textures or {},
            "scalars": scalars or {},
            "folder": folder,
        })

    def set_material(self, actor_or_label, material_query, slot=0):
        """Assign a material (by short name or /Game path) to slot of actor's StaticMeshComponent."""
        a = _as_actor(actor_or_label)
        mat, mpath = _resolve_material(material_query)
        smc = a.get_component_by_class(unreal.StaticMeshComponent)
        if smc is None:
            raise ValueError(f"Actor '{a.get_actor_label()}' has no StaticMeshComponent")
        smc.set_material(int(slot), mat)
        return {"actor": a.get_actor_label(), "slot": int(slot), "material": mpath}

    # ── senses & verification ─────────────────────────────────────────────────
    def feel(self, op, **kwargs):
        if op == "looking_at":
            return deixis.looking_at()
        if op == "render_state":
            return rendermod.render_state(kwargs.get("target"))
        if op == "framing":
            return rendermod.framing(kwargs.get("target"), kwargs.get("fov", rendermod.EDITOR_FOV_DEG))
        if op == "visible":
            return rendermod.visible(kwargs.get("target"), kwargs.get("fov", rendermod.EDITOR_FOV_DEG))
        return relational.feel({"op": op, **kwargs})

    def validate(self, targets=None, verbose=False):
        return validatemod.run_validate(targets, verbose=verbose)

    def expect(self, a, b, reason, check="penetration", max_depth=None):
        return validatemod.add_intent(a, b, reason, check=check, max_depth=max_depth)

    def assets(self, query, kind="mesh"):
        return assetmod.handle({"op": "find", "query": query, "kind": kind})


def _is_scaffold_actor(actor):
    cls = actor.get_class().get_name()
    return cls.startswith(_SCAFFOLD_PREFIXES) or cls in _SCAFFOLD_EXACT


def _auto_tag_new_actors(before_keys):
    """Stamp `ueb` on newly spawned non-scaffolding actors inside the active transaction."""
    tagged = []
    for a in _ue.all_actors():
        if leveldiff._key(a) in before_keys:
            continue
        if _is_scaffold_actor(a):
            continue
        if _ensure_tags(a):
            tagged.append(a.get_actor_label())
    return tagged


def _rollback(before_keys, mode):
    """Undo the single exec transaction and verify whether any newly created actors survived."""
    _ue.undo(1)
    post_rb = leveldiff.snapshot(mode)
    survivors = sorted(post_rb[k]["label"] for k in post_rb if k not in before_keys)
    return (len(survivors) == 0), survivors


def _collect_mutated_ueb(delta):
    """Sorted labels of added + changed (non-housekeeping) ueb-tagged non-substrate actors."""
    subs = _ue.substrate_labels()
    names = []
    seen = set()
    candidates = [e["label"] for e in delta["added"]] + [
        e["label"] for e in delta["changed"] if not e.get("housekeeping")
    ]
    for label in candidates:
        if label in seen or label in subs:
            continue
        seen.add(label)
        a = _ue.find_by_label(label)
        if a is None:
            continue
        if _ue.UEB_TAG in [str(t) for t in a.tags]:
            names.append(label)
    return sorted(names)


def exec_script(params):
    """Execute a Python/`unreal` phase script inside one transaction with diff, validate & rollback."""
    code = params.get("code")
    path = params.get("path")
    label = (params.get("label") or "").strip()
    dry_run = bool(params.get("dry_run", False))
    strict = bool(params.get("strict", False))
    do_validate = bool(params.get("validate", True))
    auto_tag = bool(params.get("auto_tag", True))
    diff_mode = params.get("diff_mode")
    verbose = bool(params.get("verbose", False))

    if bool(code) == bool(path):
        return {"error": "Pass exactly one of `code` or `path`."}

    abs_path = None
    filename = "<ueb_exec>"
    if path:
        abs_path = os.path.abspath(os.path.expanduser(path))
        if not os.path.isfile(abs_path):
            return {"error": f"Script file not found: {abs_path}"}
        with open(abs_path, "r", encoding="utf-8") as fh:
            source = fh.read()
        filename = abs_path
        if not label:
            label = f"exec {os.path.basename(abs_path)}"
    else:
        source = str(code)
        if not label:
            label = "exec inline"

    mode = diff_mode or getattr(_state, "leveldiff_mode", None) or leveldiff.DEFAULT_MODE
    before_snap = leveldiff.snapshot(mode)
    before_keys = set(before_snap.keys())

    op_id = _state.reserve_op_id()
    txn_label = f"ueb:{op_id} exec {label}"

    env = {
        "__name__": "__main__",
        "__builtins__": __builtins__,
        "unreal": unreal,
        "math": math,
        "random": random,
        "ueb": UEBHelpers(),
    }
    sys_path_added = False
    if abs_path:
        env["__file__"] = abs_path
        script_dir = os.path.dirname(abs_path)
        if script_dir and script_dir not in sys.path:
            sys.path.insert(0, script_dir)
            sys_path_added = True

    buf = io.StringIO()
    err_msg = None
    tb_short = ""
    auto_tagged = []
    t0 = time.perf_counter()

    unreal.SystemLibrary.begin_transaction("ueb", unreal.Text(txn_label), None)
    try:
        compiled = compile(source, filename, "exec")
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
            exec(compiled, env, env)
        if auto_tag:
            auto_tagged = _auto_tag_new_actors(before_keys)
    except Exception as exc:
        err_msg = f"{type(exc).__name__}: {exc}"
        tb_lines = traceback.format_exc().splitlines()
        tb_short = "\n".join(tb_lines[-10:])
    finally:
        unreal.SystemLibrary.end_transaction()
        if sys_path_added:
            try:
                sys.path.remove(os.path.dirname(abs_path))
            except ValueError:
                pass
    duration = round(time.perf_counter() - t0, 3)
    stdout_text = _trim(buf.getvalue())

    after_snap = leveldiff.snapshot(mode)
    delta = leveldiff.diff(before_snap, after_snap, verbose=verbose)

    # Exception path: roll back cleanly and disclose any non-transactional survivors.
    if err_msg is not None:
        rb_ok, survivors = _rollback(before_keys, mode)
        out = {
            "error": err_msg,
            "traceback": tb_short,
            "duration_s": duration,
            "rolled_back": rb_ok,
            "rollback_reason": "exception",
            "stdout": stdout_text,
        }
        if survivors:
            out["rollback_survivors"] = survivors
            out["warning"] = (
                f"Undo did not remove {len(survivors)} non-transactional actor(s): "
                f"{survivors[:10]} — delete them explicitly if unintended."
            )
        return out

    mutated_ueb = _collect_mutated_ueb(delta)
    vres = None
    rline = None
    if do_validate and mutated_ueb:
        try:
            vres = validatemod.run_validate(mutated_ueb)
        except Exception as ve:
            vres = {"passed": None, "line": f"validate: error ({ve})"}
        try:
            rline = rendermod.render_line(mutated_ueb)
        except Exception as re_err:
            rline = f"render: error ({re_err})"

    # Dry-run path: report diff + validate, then roll back cleanly.
    if dry_run:
        rb_ok, survivors = _rollback(before_keys, mode)
        lines = []
        if survivors:
            lines.append(
                f"⚠ dry_run undo left {len(survivors)} non-transactional actor(s): {survivors[:10]}"
            )
        if isinstance(vres, dict) and vres.get("line"):
            lines.append(("" if vres.get("passed") else "⚠ ") + vres["line"])
        if rline:
            lines.append(rline)
        lines.extend(leveldiff.render_lines(delta, mode, verbose=verbose))
        out = {
            "executed": label,
            "dry_run": True,
            "rolled_back": rb_ok,
            "rollback_reason": "dry_run",
            "duration_s": duration,
            "summary": delta["summary"],
            "added": [e["label"] for e in delta["added"]],
            "removed": [e["label"] for e in delta["removed"]],
            "changed": [e["label"] for e in delta["changed"] if not e.get("housekeeping")],
            "mutated_ueb": mutated_ueb,
            "level_delta": delta,
            "stdout": stdout_text,
            "validate": vres,
            "render": rline,
            "status": "\n".join(lines),
        }
        if survivors:
            out["rollback_survivors"] = survivors
        return out

    # Strict validation rollback path.
    if strict and isinstance(vres, dict) and vres.get("passed") is False:
        rb_ok, survivors = _rollback(before_keys, mode)
        out = {
            "error": f"strict validation failed — rolled back: {vres.get('line', '')}",
            "rolled_back": rb_ok,
            "rollback_reason": "strict_validate",
            "duration_s": duration,
            "validate": vres,
            "render": rline,
            "level_delta": delta,
            "stdout": stdout_text,
        }
        if survivors:
            out["rollback_survivors"] = survivors
            out["warning"] = (
                f"Undo did not remove {len(survivors)} non-transactional actor(s): {survivors[:10]}"
            )
        return out

    # Commit path: maintain 1:1 history/undo invariant (only log when world changed).
    any_change = bool(delta["added"] or delta["removed"] or delta["changed"])
    focus = mutated_ueb[-1] if mutated_ueb else (
        delta["added"][-1]["label"] if delta["added"] else None
    )
    logged_id = None
    if any_change:
        logged_id = _state.log_op(
            op_id, "exec", f"{label} ({delta['summary']})", f"ueb exec {label}"
        )
        _state.last_dispatch = {
            "verb": "exec",
            "op": None,
            "subject": focus,
            "id": logged_id,
            "undoable": True,
        }

    # Build status block using verbs helpers (lazy import avoids circular import at reload).
    from . import verbs as verbsmod

    status_lines = []
    if any_change:
        for cl in rulesmod.census_lines():
            status_lines.append("⚠ " + cl)
    if isinstance(vres, dict) and vres.get("line"):
        status_lines.append(("" if vres.get("passed") else "⚠ ") + vres["line"])
    if rline:
        status_lines.append(rline)
    if any_change:
        rg = validatemod.accrue_drift("add")
        if rg:
            status_lines.append("── re-ground (significant changes since the last checkpoint) ──")
            status_lines.append(f"  scene: {rg['actor_count']} placed actor(s): {rg['actors']}")
            if rg.get("spatial"):
                status_lines.append(f"  spatial: {rg['spatial']}")
            if rg["declared_holding"]:
                status_lines.append(f"  intended contacts holding: {', '.join(rg['declared_holding'])}")
            if rg["declared_vanished"]:
                status_lines.append(f"  ⚠ intended contacts VANISHED: {', '.join(rg['declared_vanished'])}")
        if getattr(_state, "follow", False) and focus:
            try:
                verbsmod._follow_camera(focus)
            except Exception:
                pass
    status_lines.extend(verbsmod._block_lines({}, focus))
    status_lines.extend(leveldiff.render_lines(delta, mode, verbose=verbose))

    out = {
        "executed": label,
        "op": logged_id,
        "duration_s": duration,
        "summary": delta["summary"],
        "added": [e["label"] for e in delta["added"]],
        "removed": [e["label"] for e in delta["removed"]],
        "changed": [e["label"] for e in delta["changed"] if not e.get("housekeeping")],
        "mutated_ueb": mutated_ueb,
        "stdout": stdout_text,
        "validate": vres,
        "render": rline,
        "status": "\n".join(status_lines),
    }
    if auto_tagged:
        out["auto_tagged"] = auto_tagged
    return out
