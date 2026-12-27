"""Phased Python/`unreal` execution engine (`exec`) + `ueb` helper namespace.

Mirrors blender-buttons 2.0's `extension/runner.py`, adapted to UE 5.8 conventions
(cm, +X forward/north, +Y right/east, +Z up, [yaw, pitch, roll] degrees):
  • Executes with `__name__ == "__main__"` (+ `__file__` and script dir on `sys.path`).
  • Enforces the SPEC-15 external-mutation interlock before running (using SPEC-16
    `leveldiff` with zero extra snapshots) and auto-syncs the clean baseline on commit.
  • Wraps execution in ONE editor transaction (`ueb:<id> exec <label>`), brackets with
    whole-outliner `leveldiff` (including OPPENHEIMER flags), and runs scoped `validate`
    + `render` on ALL mutated non-scaffolding actors (including pre-existing level actors).
  • Rolls back automatically on exception, `dry_run=True`, or `strict=True`, disclosing
    any non-transactional survivors honestly.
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
from . import history_ops
from . import leveldiff
from . import relational
from . import render as rendermod
from . import rules as rulesmod
from . import scene_ops
from . import validate as validatemod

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


def _modify(actor, *extra_comps):
    """Record actor + root/extra components into UE's active undo transaction buffer.
    Without modify(), Python set_actor_location/set_material edits produce an empty
    transaction that UE drops from the undo stack (desyncing 1:1 history/rollback)."""
    if hasattr(actor, "modify"):
        try:
            actor.modify()
        except Exception:
            pass
    try:
        rc = actor.get_editor_property("root_component")
        if rc is not None and hasattr(rc, "modify"):
            rc.modify()
    except Exception:
        pass
    for c in extra_comps:
        if c is not None and hasattr(c, "modify"):
            try:
                c.modify()
            except Exception:
                pass


def _ensure_tags(actor, extra_tags=None):
    have = {str(t) for t in getattr(actor, "tags", [])}
    cur = list(getattr(actor, "tags", []))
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
        _modify(actor)
        actor.tags = cur
    return added


def _resolve_material(query):
    if not query:
        raise ValueError("Material query cannot be empty")
    if isinstance(query, str) and query.startswith("/"):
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


def _create_material_instance(parent, name, textures=None, scalars=None, vectors=None, folder="/Game/UEB_Materials"):
    """Author a MaterialInstanceConstant with upfront param validation and read-back check."""
    if not parent or not name:
        raise ValueError("material_instance requires parent and name")
    p_mat, p_path = _resolve_material(parent)
    mel = unreal.MaterialEditingLibrary
    known_tex = {str(x) for x in mel.get_texture_parameter_names(p_mat)}
    known_sca = {str(x) for x in mel.get_scalar_parameter_names(p_mat)}
    known_vec = {str(x) for x in mel.get_vector_parameter_names(p_mat)} if hasattr(mel, "get_vector_parameter_names") else set()
    textures = textures or {}
    scalars = scalars or {}
    vectors = vectors or {}
    bad_tex = [k for k in textures if k not in known_tex]
    if bad_tex:
        raise ValueError(f"Unknown texture param(s) {bad_tex} on '{p_path}'; known: {sorted(known_tex)}")
    bad_sca = [k for k in scalars if k not in known_sca]
    if bad_sca:
        raise ValueError(f"Unknown scalar param(s) {bad_sca} on '{p_path}'; known: {sorted(known_sca)}")
    if known_vec:
        bad_vec = [k for k in vectors if k not in known_vec]
        if bad_vec:
            raise ValueError(f"Unknown vector param(s) {bad_vec} on '{p_path}'; known: {sorted(known_vec)}")

    resolved_tex = {}
    for k, tq in textures.items():
        tp, tc = assetmod._resolve_asset_path(tq, classes=["Texture2D", "Texture"])
        if tp is None:
            raise ValueError(f"Texture '{tq}' for '{k}' unresolved (candidates: {tc[:6]})")
        tobj = _ue.load_asset(tp)
        if tobj is None:
            raise ValueError(f"Could not load texture '{tp}'")
        resolved_tex[k] = (tobj, tp)

    pkg_path = f"{folder.rstrip('/')}/{name}"
    if unreal.EditorAssetLibrary.does_asset_exist(pkg_path):
        mi = _ue.load_asset(pkg_path)
    else:
        at = unreal.AssetToolsHelpers.get_asset_tools()
        mi = at.create_asset(
            name, folder.rstrip("/"),
            unreal.MaterialInstanceConstant,
            unreal.MaterialInstanceConstantFactoryNew(),
        )
    if mi is None:
        raise RuntimeError(f"Failed to create MaterialInstanceConstant '{pkg_path}'")
    mel.set_material_instance_parent(mi, p_mat)
    for k, (tobj, _tp) in resolved_tex.items():
        mel.set_material_instance_texture_parameter_value(mi, unreal.Name(k), tobj)
    for k, val in scalars.items():
        mel.set_material_instance_scalar_parameter_value(mi, unreal.Name(k), float(val))
    for k, val in vectors.items():
        if isinstance(val, unreal.LinearColor):
            lc = val
        else:
            r, g, b = float(val[0]), float(val[1]), float(val[2])
            a = float(val[3]) if len(val) > 3 else 1.0
            lc = unreal.LinearColor(r, g, b, a)
        mel.set_material_instance_vector_parameter_value(mi, unreal.Name(k), lc)
    mel.update_material_instance(mi)
    unreal.EditorAssetLibrary.save_asset(pkg_path)
    return {"asset": pkg_path, "parent": p_path, "textures": list(resolved_tex), "scalars": dict(scalars)}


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


def _ensure_mesh_physics_collision(mesh_obj, collision="convex_hull", save=False):
    """Ensure a StaticMesh has cooked simple/convex collision and does not use ComplexAsSimple.

    Chaos Physics silently disables simulation (or yields 0 shapes / fallback 1 kg mass) on
    meshes whose `CollisionTraceFlag` is `CTF_USE_COMPLEX_AS_SIMPLE` (the USD import default).
    Uses `StaticMeshEditorSubsystem.set_collision_complexity` so C++ rebuilds Chaos physics
    meshes and refreshes component physics states. Returns `(shape_count, modified_bool)`.
    """
    if mesh_obj is None:
        return 0, False
    smes = unreal.get_editor_subsystem(unreal.StaticMeshEditorSubsystem)
    modified = False
    cnt = 0
    if smes is not None:
        cnt = int(smes.get_convex_collision_count(mesh_obj) + smes.get_simple_collision_count(mesh_obj))
        if cnt == 0 and str(collision).strip().lower() != "none":
            smes.set_convex_decomposition_collisions(mesh_obj, 8, 16, 100000)
            cnt = int(smes.get_convex_collision_count(mesh_obj) + smes.get_simple_collision_count(mesh_obj))
            if cnt > 0:
                modified = True
        if cnt > 0 and hasattr(smes, "set_collision_complexity"):
            cur = smes.get_collision_complexity(mesh_obj) if hasattr(smes, "get_collision_complexity") else None
            if cur == unreal.CollisionTraceFlag.CTF_USE_COMPLEX_AS_SIMPLE:
                smes.set_collision_complexity(mesh_obj, unreal.CollisionTraceFlag.CTF_USE_DEFAULT)
                modified = True
    else:
        try:
            bs = mesh_obj.get_editor_property("body_setup")
            if bs is not None and bs.get_editor_property("collision_trace_flag") == unreal.CollisionTraceFlag.CTF_USE_COMPLEX_AS_SIMPLE:
                if hasattr(bs, "modify"):
                    bs.modify()
                bs.set_editor_property("collision_trace_flag", unreal.CollisionTraceFlag.CTF_USE_DEFAULT)
                modified = True
        except Exception:
            pass
    if modified and save:
        try:
            pkg = mesh_obj.get_path_name().split(".")[0]
            if pkg:
                unreal.EditorAssetLibrary.save_asset(pkg)
        except Exception:
            pass
    return cnt, modified


class UEBHelpers:
    """Ergonomic helpers injected as `ueb` into every `exec` call (cm, +X fwd, +Y right, +Z up)."""

    # ── lookup, inspection & deixis ───────────────────────────────────────────
    def actor(self, label):
        return _as_actor(label)

    def actors(self, filter=None):
        """All non-scaffolding level actors, optionally filtered by label/class substring."""
        flt = (filter or "").strip().lower()
        out = []
        for a in _ue.level_actors():
            if not flt or flt in a.get_actor_label().lower() or flt in a.get_class().get_name().lower():
                out.append(a)
        return out

    def tag(self, actor_or_label, *tags):
        a = _as_actor(actor_or_label)
        return _ensure_tags(a, tags)

    def modify(self, actor_or_label, *extra_comps):
        """Record actor (+ root & optional components) in UE's undo buffer before raw edits."""
        a = _as_actor(actor_or_label)
        _modify(a, *extra_comps)
        return a

    def inspect(self, actor_or_label):
        a = _as_actor(actor_or_label)
        return scene_ops.inspect_actor(a.get_actor_label())

    def selection(self):
        return deixis.selection()

    def looking_at(self):
        return deixis.looking_at()

    # ── bounds, traces & placement ────────────────────────────────────────────
    def bounds(self, actor_or_label):
        return _ue.bounds(_as_actor(actor_or_label))

    def trace(self, start, end, ignore=None):
        return _ue.trace_hit(start, end, ignore=ignore)

    def trace_ground(self, x, y, ignore=None, top=200000.0, bottom=-200000.0):
        return _ue.trace_ground(x, y, ignore=ignore, top=top, bottom=bottom)

    def rest_on(self, actor_or_label, target=None, z=None, offset=None):
        """Seat actor AABB bottom onto target top, explicit world z, or indoor-safe traced ground."""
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
            gz = validatemod._trace_support_z(a, b, cx, cy, zmin)
            if gz is None:
                gz = _ue.trace_ground(cx, cy, ignore=[a])
            if gz is None:
                raise RuntimeError(f"No ground hit beneath '{a.get_actor_label()}' at ({cx:.1f}, {cy:.1f})")
            support_z = float(gz)
            off = validatemod.GROUND_SEAT if offset is None else float(offset)
        desired_center_z = support_z + off + (b["size"][2] * 0.5)
        delta = _ue.pivot_to_center_delta(a)
        loc = a.get_actor_location()
        new_z = desired_center_z - delta[2]
        dz = (support_z + off) - zmin
        _modify(a)
        a.set_actor_location(unreal.Vector(loc.x, loc.y, new_z), False, False)
        return {
            "actor": a.get_actor_label(),
            "support_z": round(support_z, 3),
            "shifted_z": round(dz, 3),
        }

    def snap_flush(self, actor_or_label, direction, max_dist=1000.0, offset=None, grid=3):
        """Cast a grid×grid ray bundle from inside the actor's face along direction; stop on proudest hit."""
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
        _modify(a)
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
        c = _as_actor(child)
        p = _as_actor(parent)
        rule = unreal.AttachmentRule.SNAP_TO_TARGET if snap else unreal.AttachmentRule.KEEP_WORLD
        _modify(c)
        c.attach_to_actor(p, unreal.Name(str(socket_name)), rule, rule, unreal.AttachmentRule.KEEP_WORLD, False)
        return {
            "child": c.get_actor_label(),
            "parent": p.get_actor_label(),
            "socket": str(socket_name),
            "snapped": bool(snap),
        }

    # ── spawning, lighting, decals & materials ────────────────────────────────
    def spawn_asset(self, asset_query, label, location=(0.0, 0.0, 0.0), yaw=0.0, ground=False, tags=None):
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

    def material_instance(self, parent, name, textures=None, scalars=None, vectors=None, folder="/Game/UEB_Materials"):
        return _create_material_instance(parent, name, textures=textures, scalars=scalars, vectors=vectors, folder=folder)

    def set_material(self, actor_or_label, material_query, slot=0):
        a = _as_actor(actor_or_label)
        mat, mpath = _resolve_material(material_query)
        smc = a.get_component_by_class(unreal.StaticMeshComponent)
        if smc is None:
            raise ValueError(f"Actor '{a.get_actor_label()}' has no StaticMeshComponent")
        _modify(a, smc)
        smc.set_material(int(slot), mat)
        return {"actor": a.get_actor_label(), "slot": int(slot), "material": mpath}

    def set_physics(self, actor_or_label, simulate=True, mass_kg=None,
                    linear_damping=None, angular_damping=None,
                    profile="PhysicsActor", ccd=None, enable_gravity=True, save_mesh=True):
        """Enable/configure rigid-body Chaos physics on an actor's mesh component.

        When `simulate=True`, ensures the underlying StaticMesh has simple/convex collision
        and uses `CTF_USE_DEFAULT` (not `CTF_USE_COMPLEX_AS_SIMPLE`, which blocks simulation),
        switches component mobility to `MOVABLE`, applies collision profile, mass override,
        damping, and optional CCD, and records `_modify()` for 1:1 undo.
        """
        a = _as_actor(actor_or_label)
        comp = a.get_component_by_class(unreal.StaticMeshComponent)
        if comp is None:
            comp = a.get_component_by_class(unreal.PrimitiveComponent)
        if comp is None:
            raise ValueError(f"Actor '{a.get_actor_label()}' has no PrimitiveComponent")

        mesh_fixed = False
        if simulate and isinstance(comp, unreal.StaticMeshComponent):
            sm = comp.get_editor_property("static_mesh")
            if sm is not None:
                _cnt, mesh_fixed = _ensure_mesh_physics_collision(sm, save=save_mesh)

        _modify(a, comp)
        if simulate:
            comp.set_mobility(unreal.ComponentMobility.MOVABLE)
        if profile is not None:
            comp.set_collision_profile_name(unreal.Name(str(profile)))
        comp.set_simulate_physics(bool(simulate))
        comp.set_enable_gravity(bool(enable_gravity))
        if mass_kg is not None:
            comp.set_mass_override_in_kg(unreal.Name(""), float(mass_kg), True)
        if linear_damping is not None:
            comp.set_linear_damping(float(linear_damping))
        if angular_damping is not None:
            comp.set_angular_damping(float(angular_damping))
        if ccd is not None:
            comp.set_use_ccd(bool(ccd))
        return {
            "actor": a.get_actor_label(),
            "simulate": bool(simulate),
            "mass_kg": float(mass_kg) if mass_kg is not None else None,
            "profile": str(profile) if profile is not None else None,
            "mesh_collision_fixed": bool(mesh_fixed),
        }

    def import_usd(self, usd_path, destination_root="/Game/SimReady", name=None,
                   collision="convex_hull", collapse_kinds=255, merge_multipart=True, replace=False):
        """Import a .usd/.usda/.usdc file as reusable StaticMesh + Material + Texture assets.

        Accepts Windows paths or WSL `/mnt/<drive>/...` paths (auto-translated). Idempotent
        when `replace=False`: reuses an existing merged `SM_<name>` or primary StaticMesh.
        When `merge_multipart=True` and a USD splits into >1 meshes (e.g. articulated SimReady
        props like forklifts, cabinets, workbenches), automatically merges all parts at their
        authored USD transforms into one reusable `SM_<name>` StaticMesh with all PBR materials
        preserved and convex-decomposition collision generated.
        """
        import re
        raw = str(usd_path).strip()
        m = re.match(r"^/mnt/([a-zA-Z])/(.*)$", raw)
        win_path = f"{m.group(1).upper()}:/{m.group(2)}" if m else raw
        if not os.path.isfile(win_path):
            raise FileNotFoundError(f"USD file not found: {win_path}")

        sub = (name or os.path.splitext(os.path.basename(win_path))[0]).strip()
        dest = f"{destination_root.rstrip('/')}/{sub}"
        merged_base = f"{dest}/{sub}"
        merged_pkg = f"{dest}/SM_{sub}"
        smes = unreal.get_editor_subsystem(unreal.StaticMeshEditorSubsystem)

        def _ensure_collision(mesh_obj, save=False):
            cnt, _fixed = _ensure_mesh_physics_collision(mesh_obj, collision=collision, save=save)
            return cnt

        def _mesh_info(ap, obj):
            bb = obj.get_bounding_box()
            sz = [round(bb.max.x - bb.min.x, 1),
                  round(bb.max.y - bb.min.y, 1),
                  round(bb.max.z - bb.min.z, 1)]
            mn = [round(bb.min.x, 1), round(bb.min.y, 1), round(bb.min.z, 1)]
            return {
                "path": ap.split(".")[0],
                "name": obj.get_name(),
                "tris": int(obj.get_num_triangles(0)),
                "size_cm": sz,
                "min_cm": mn,
                "materials": len(obj.static_materials),
            }

        def _scan_meshes(folder):
            found = []
            for ap in unreal.EditorAssetLibrary.list_assets(folder, recursive=True):
                obj = _ue.load_asset(ap)
                if isinstance(obj, unreal.StaticMesh):
                    found.append(_mesh_info(ap, obj))
            found.sort(key=lambda e: -e["tris"])
            return found

        if not replace:
            existing_merged = _ue.load_asset(merged_pkg)
            if isinstance(existing_merged, unreal.StaticMesh):
                info = _mesh_info(merged_pkg, existing_merged)
                info["collision_shapes"] = _ensure_collision(existing_merged, save=True)
                return {"reused": True, "merged": True, "destination": dest,
                        "meshes": [info], "primary": info["path"]}
            if unreal.EditorAssetLibrary.does_directory_exist(dest):
                existing = _scan_meshes(dest)
                if len(existing) == 1 or (existing and not merge_multipart):
                    obj0 = _ue.load_asset(existing[0]["path"])
                    existing[0]["collision_shapes"] = _ensure_collision(obj0, save=True)
                    return {"reused": True, "merged": False, "destination": dest,
                            "meshes": existing, "primary": existing[0]["path"]}

        col_map = {
            "none": unreal.UsdCollisionType.NONE,
            "cube": unreal.UsdCollisionType.CUBE,
            "sphere": unreal.UsdCollisionType.SPHERE,
            "capsule": unreal.UsdCollisionType.CAPSULE,
            "convex_hull": unreal.UsdCollisionType.CONVEX_HULL,
            "convex_decomposition": unreal.UsdCollisionType.CONVEX_DECOMPOSITION,
            "mesh_simplification": unreal.UsdCollisionType.MESH_SIMPLIFICATION,
        }
        col_enum = col_map.get(str(collision).strip().lower(), unreal.UsdCollisionType.CONVEX_HULL)

        def _make_opts(import_actors):
            opt = unreal.UsdStageImportOptions()
            opt.set_editor_property("import_actors", bool(import_actors))
            opt.set_editor_property("import_geometry", True)
            opt.set_editor_property("import_materials", True)
            opt.set_editor_property("import_only_used_materials", True)
            opt.set_editor_property("merge_identical_material_slots", True)
            opt.set_editor_property("use_prim_kinds_for_collapsing", True)
            opt.set_editor_property("kinds_to_collapse", int(collapse_kinds))
            opt.set_editor_property("fallback_collision_type", col_enum)
            opt.set_editor_property("render_context_to_import", unreal.Name(""))
            return opt

        def _run_task(import_actors, do_replace, do_save):
            task = unreal.AssetImportTask()
            task.set_editor_property("automated", True)
            task.set_editor_property("filename", win_path)
            task.set_editor_property("destination_path", dest)
            task.set_editor_property("replace_existing", bool(do_replace))
            task.set_editor_property("save", bool(do_save))
            task.set_editor_property("options", _make_opts(import_actors))
            task.set_editor_property("factory", unreal.UsdStageImportFactory())
            unreal.AssetToolsHelpers.get_asset_tools().import_asset_tasks([task])
            return task

        # Step 1: import assets if not already present (or replacing)
        meshes = _scan_meshes(dest) if (not replace and unreal.EditorAssetLibrary.does_directory_exist(dest)) else []
        if not meshes or replace:
            _run_task(import_actors=False, do_replace=replace, do_save=True)
            meshes = _scan_meshes(dest)
        if not meshes:
            raise RuntimeError(f"USD import produced no StaticMeshes under {dest} from {win_path}")

        # Step 2: single-mesh USD — ensure collision & save
        if len(meshes) == 1 or not merge_multipart:
            obj0 = _ue.load_asset(meshes[0]["path"])
            meshes[0]["collision_shapes"] = _ensure_collision(obj0)
            unreal.EditorAssetLibrary.save_asset(meshes[0]["path"])
            return {"reused": False, "merged": False, "destination": dest,
                    "meshes": meshes, "primary": meshes[0]["path"]}

        # Step 3: multi-part USD — spawn authored hierarchy, bake into single SM_<name>, clean up
        eas = _ue.actor_subsystem()
        before_paths = {a.get_path_name() for a in eas.get_all_level_actors()}
        spawned = []
        temp_smas = []
        try:
            _run_task(import_actors=True, do_replace=False, do_save=False)
            spawned = [a for a in eas.get_all_level_actors() if a.get_path_name() not in before_paths]
            for a in spawned:
                for smc in a.get_components_by_class(unreal.StaticMeshComponent):
                    sm = smc.get_editor_property("static_mesh")
                    if sm is None:
                        continue
                    wt = smc.get_world_transform()
                    sma = eas.spawn_actor_from_class(
                        unreal.StaticMeshActor, wt.translation, wt.rotation.rotator()
                    )
                    sma.set_actor_scale3d(wt.scale3d)
                    dst = sma.static_mesh_component
                    dst.set_static_mesh(sm)
                    for slot in range(smc.get_num_materials()):
                        mat = smc.get_material(slot)
                        if mat is not None:
                            dst.set_material(slot, mat)
                    temp_smas.append(sma)
            if not temp_smas:
                raise RuntimeError(f"Multi-part USD '{win_path}' spawned no StaticMeshComponents")
            mopts = unreal.MergeStaticMeshActorsOptions()
            mopts.set_editor_property("spawn_merged_actor", False)
            mopts.set_editor_property("destroy_source_actors", True)
            mopts.set_editor_property("base_package_name", merged_base)
            ms = mopts.get_editor_property("mesh_merging_settings")
            ms.set_editor_property("merge_materials", False)
            ms.set_editor_property("merge_physics_data", True)
            ms.set_editor_property("pivot_type", unreal.MeshMergePivotType.WORLD_ORIGIN)
            mopts.set_editor_property("mesh_merging_settings", ms)
            smes.merge_static_mesh_actors(temp_smas, mopts)
        finally:
            for s in temp_smas:
                try:
                    eas.destroy_actor(s)
                except Exception:
                    pass
            for a in spawned:
                try:
                    eas.destroy_actor(a)
                except Exception:
                    pass

        merged_obj = _ue.load_asset(merged_pkg)
        if not isinstance(merged_obj, unreal.StaticMesh):
            raise RuntimeError(f"Merged StaticMesh not found at '{merged_pkg}'")
        info = _mesh_info(merged_pkg, merged_obj)
        info["collision_shapes"] = _ensure_collision(merged_obj)
        unreal.EditorAssetLibrary.save_asset(merged_pkg)
        return {
            "reused": False,
            "merged": True,
            "part_count": len(temp_smas),
            "destination": dest,
            "meshes": [info],
            "primary": info["path"],
        }

    # ── Blueprint DSL & compile helpers (UE 5.8 EditorToolset) ────────────────
    def compile_bp(self, bp_path):
        bp = _ue.load_asset(bp_path)
        if bp is None:
            raise ValueError(f"Blueprint '{bp_path}' not found")
        unreal.BlueprintEditorLibrary.compile_blueprint(bp)
        status = str(bp.get_editor_property("status")).split(".")[-1]
        return {"blueprint": bp_path, "status": status, "ok": "ERROR" not in status.upper()}

    def read_bp_dsl(self, bp_path, graph_name="EventGraph"):
        from editor_toolset.toolsets.blueprint import BlueprintTools
        bp = _ue.load_asset(bp_path)
        if bp is None:
            raise ValueError(f"Blueprint '{bp_path}' not found")
        return BlueprintTools.read_graph_dsl(bp, graph_name)

    def write_bp_dsl(self, bp_path, dsl, graph_name="EventGraph"):
        from editor_toolset.toolsets.blueprint import BlueprintTools
        bp = _ue.load_asset(bp_path)
        if bp is None:
            raise ValueError(f"Blueprint '{bp_path}' not found")
        return BlueprintTools.write_graph_dsl(bp, graph_name, dsl)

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
        return validatemod.run_validate(targets, scene_wide=not targets, verbose=verbose)

    def expect(self, a, b, reason, check="penetration", max_depth=None):
        return validatemod.add_intent(a, b, reason, check=check, max_depth=max_depth)

    def assets(self, query, kind="any"):
        return assetmod.handle({"op": "find", "query": query, "kind": kind})


def _auto_tag_new_actors(before_keys):
    tagged = []
    for a in _ue.all_actors():
        if leveldiff._key(a) in before_keys:
            continue
        if _ue.is_scaffold(a):
            continue
        if _ensure_tags(a):
            tagged.append(a.get_actor_label())
    return tagged


def _rollback(before_keys, mode, delta=None):
    """Undo the single exec transaction iff the script actually mutated the level.
    Calling TRANSACTION UNDO after an empty/read-only transaction would pop the
    PREVIOUS commit off UE's undo stack!"""
    if delta is not None and not (delta["added"] or delta["removed"] or delta["changed"]):
        return True, []
    _ue.undo(1)
    post_rb = leveldiff.snapshot(mode)
    survivors = sorted(post_rb[k]["label"] for k in post_rb if k not in before_keys)
    return (len(survivors) == 0), survivors


def _collect_mutated_actors(delta):
    """Sorted labels of all added + changed non-scaffolding, non-substrate actors."""
    names = []
    seen = set()
    candidates = [e["label"] for e in delta["added"]] + [e["label"] for e in delta["changed"]]
    for label in candidates:
        if label in seen:
            continue
        seen.add(label)
        a = _ue.find_by_label(label)
        if a is None or _ue.is_scaffold(a) or _ue.is_substrate(a):
            continue
        names.append(label)
    return sorted(names)


def exec_script(params):
    """Execute a Python/`unreal` phase script inside one transaction with interlock, diff, validate & rollback."""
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
        return {"success": False, "error": "Pass exactly one of `code` or `path`."}

    source_path = (params.get("source_path") or "").strip()
    abs_path = None
    filename = source_path or "<ueb_exec>"
    if path:
        abs_path = os.path.abspath(os.path.expanduser(path))
        if not os.path.isfile(abs_path):
            return {"success": False, "error": f"Script file not found: {abs_path}"}
        with open(abs_path, "r", encoding="utf-8") as fh:
            source = fh.read()
        filename = abs_path
        if not label:
            label = os.path.basename(abs_path)
    else:
        source = str(code)
        if not label:
            label = os.path.basename(source_path) if source_path else "inline"

    mode = diff_mode or getattr(_state, "leveldiff_mode", None) or leveldiff.DEFAULT_MODE
    before_snap = leveldiff.snapshot(mode)
    before_keys = set(before_snap.keys())

    # External-mutation interlock (zero extra snapshots: reuses before_snap!).
    if not dry_run:
        locked, _info = history_ops.detect_external_mutation(before_snap, mode)
        if locked:
            err = history_ops.lock_error(f"exec ({label})")
            err["success"] = False
            return err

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
    elif source_path:
        env["__file__"] = source_path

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

    # Exception rollback path
    if err_msg is not None:
        rb_ok, survivors = _rollback(before_keys, mode, delta=delta)
        out = {
            "success": False,
            "executed": label,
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
                f"{survivors[:10]}"
            )
        return out

    mutated = _collect_mutated_actors(delta)
    vres = None
    rline = None
    if do_validate and mutated:
        try:
            vres = validatemod.run_validate(mutated)
        except Exception as ve:
            vres = {"passed": None, "line": f"validate: error ({ve})"}
        try:
            rline = rendermod.render_line(mutated)
        except Exception as re_err:
            rline = f"render: error ({re_err})"

    # Dry-run rollback path
    if dry_run:
        rb_ok, survivors = _rollback(before_keys, mode, delta=delta)
        out = {
            "success": True,
            "executed": label,
            "dry_run": True,
            "rolled_back": rb_ok,
            "rollback_reason": "dry_run",
            "duration_s": duration,
            "mode": mode,
            "summary": delta["summary"],
            "added": [e["label"] for e in delta["added"]],
            "removed": [e["label"] for e in delta["removed"]],
            "changed": [e["label"] for e in delta["changed"]],
            "flag": delta.get("flag"),
            "removed_note": delta.get("removed_note"),
            "stdout": stdout_text,
            "validate": vres,
            "render": rline,
            "level_delta": delta,
        }
        if survivors:
            out["rollback_survivors"] = survivors
        return out

    # Strict validation rollback path
    if strict and isinstance(vres, dict) and vres.get("passed") is False:
        rb_ok, survivors = _rollback(before_keys, mode, delta=delta)
        out = {
            "success": False,
            "executed": label,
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
                f"Undo did not remove {len(survivors)} non-transactional actor(s): "
                f"{survivors[:10]}"
            )
        return out

    # Commit path: log 1:1 with undo only when the world changed; auto-sync baseline
    any_change = bool(delta["added"] or delta["removed"] or delta["changed"])
    logged_id = None
    census_warnings = []
    if any_change:
        logged_id = _state.log_op(
            op_id, "exec", f"{label} ({delta['summary']})", f"ueb:{op_id} exec {label}"
        )
        history_ops.set_clean_baseline(
            after_snap, mode=mode,
            ref={"op": logged_id, "label": label, "level": _ue.level_name()},
        )
        try:
            census_warnings = rulesmod.census_lines()
        except Exception:
            census_warnings = []
    elif _state.clean_snapshot is None:
        # First read-only exec establishes the initial clean baseline so future human edits are tracked.
        history_ops.set_clean_baseline(
            after_snap, mode=mode,
            ref={"op": None, "label": "initial baseline", "level": _ue.level_name()},
        )

    out = {
        "success": True,
        "executed": label,
        "op": logged_id,
        "duration_s": duration,
        "mode": mode,
        "summary": delta["summary"],
        "added": [e["label"] for e in delta["added"]],
        "removed": [e["label"] for e in delta["removed"]],
        "changed": [e["label"] for e in delta["changed"]],
        "mutated": mutated,
        "flag": delta.get("flag"),
        "removed_note": delta.get("removed_note"),
        "stdout": stdout_text,
        "validate": vres,
        "render": rline,
        "census_warnings": census_warnings,
        "level_delta": delta,
    }
    if auto_tagged:
        out["auto_tagged"] = auto_tagged
    return out
