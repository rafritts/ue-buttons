"""Level lifecycle (`status`, `save`, `open`, `new`, `streaming`) — dirty-guarded,
project-agnostic, and free of legacy v1 shadow registries."""
import hashlib
import os

import unreal

from . import _state
from . import _ue
from . import history_ops
from . import render as rendermod

_WP_TEMPLATE = "/Engine/Maps/Templates/OpenWorld"
_ENV_CLASSES = (
    unreal.DirectionalLight, unreal.SkyLight, unreal.SkyAtmosphere,
    unreal.VolumetricCloud, unreal.ExponentialHeightFog, unreal.PlayerStart,
)


def _les():
    return unreal.get_editor_subsystem(unreal.LevelEditorSubsystem)


def _pkg_name():
    w = _ue.editor_world()
    return w.get_package().get_name() if w else "?"


def _untitled(pkg):
    return pkg.startswith("/Temp/")


def _dirty_maps():
    return [pk.get_name() for pk in unreal.EditorLoadingAndSavingUtils.get_dirty_map_packages()]


def _dirty_content():
    return [pk.get_name() for pk in unreal.EditorLoadingAndSavingUtils.get_dirty_content_packages()]


def _guard(p):
    if p.get("force"):
        return None
    maps = _dirty_maps()
    if not maps:
        return None
    if p.get("save"):
        res = _save({"path": p.get("save_path")})
        return res if "error" in res else None
    out = {
        "error": "Current level has UNSAVED changes — refusing to discard them silently.",
        "dirty_maps": maps,
        "next": "level op=save first, or pass save=true / force=true",
    }
    content = _dirty_content()
    if content:
        out["dirty_content_fyi"] = content
    return out


def _restamp(clear_log):
    _state.level_stamp[0] = _ue.level_name()
    if not clear_log:
        return None
    n_ops, n_int = _state.reset_level_state()
    return f"cleared {n_ops} logged op(s) and {n_int} declared intent(s) from previous level"


def _runtime_hash():
    """Deterministic SHA-256[:12] over deployed ue_buttons/*.py to detect stale runtime sync."""
    pkg_dir = os.path.dirname(os.path.abspath(__file__))
    h = hashlib.sha256()
    try:
        for name in sorted(os.listdir(pkg_dir)):
            if not name.endswith(".py"):
                continue
            h.update(name.encode("utf-8") + b"\0")
            with open(os.path.join(pkg_dir, name), "rb") as f:
                h.update(f.read().replace(b"\r\n", b"\n"))
            h.update(b"\0")
        return h.hexdigest()[:12]
    except OSError:
        return None


def _status():
    in_pie = False
    try:
        in_pie = bool(_les().is_in_play_in_editor())
    except Exception:
        pass
    try:
        eng_ver = unreal.SystemLibrary.get_engine_version()
    except Exception:
        eng_ver = "?"
    try:
        proj_dir = unreal.Paths.convert_relative_path_to_full(unreal.Paths.project_dir())
    except Exception:
        proj_dir = "?"
    lvl = _ue.level_name() if not in_pie else "(in PIE)"
    pkg = _pkg_name() if not in_pie else "(in PIE)"
    dirty_m = [] if in_pie else _dirty_maps()
    dirty_c = [] if in_pie else _dirty_content()
    return {
        "success": True,
        "engine_version": eng_ver,
        "project_dir": proj_dir,
        "level": lvl,
        "package": pkg,
        "in_pie": in_pie,
        "dirty_maps": dirty_m,
        "dirty_content": dirty_c,
        "history_depth": len(_state.history),
        "intents": len(_state.intents),
        "world_locked": bool(_state.world_locked),
        "runtime_hash": _runtime_hash(),
    }


def _save(p):
    world = _ue.editor_world()
    pkg = _pkg_name()
    path = p.get("path")
    before = {"maps": _dirty_maps(), "content": _dirty_content()}
    if _untitled(pkg) and not path:
        return {"error": f"Level '{_ue.level_name()}' is unsaved — pass path='/Game/Maps/<Name>'"}
    if path:
        if not unreal.EditorLoadingAndSavingUtils.save_map(world, path):
            return {"error": f"Editor refused to save map as '{path}'"}
    unreal.EditorLoadingAndSavingUtils.save_dirty_packages(True, bool(p.get("content", True)))
    _restamp(clear_log=False)
    out = {
        "success": True,
        "level": _pkg_name(),
        "saved_maps": before["maps"] or ([path] if path else []),
        "saved_content": before["content"] if p.get("content", True) else [],
    }
    if path and path != pkg:
        out["was"] = pkg
    left = _dirty_maps() + (_dirty_content() if p.get("content", True) else [])
    if left:
        out["still_dirty"] = left
    return out


def _rebuild_env():
    eas = _ue.actor_subsystem()
    removed = []
    for a in list(_ue.all_actors()):
        if isinstance(a, _ENV_CLASSES):
            removed.append(a.get_actor_label())
            eas.destroy_actor(a)

    spawned = []

    def sp(cls, label, z=0.0):
        a = eas.spawn_actor_from_class(cls, unreal.Vector(0.0, 0.0, z))
        a.set_actor_label(label)
        spawned.append(label)
        return a

    sun = sp(unreal.DirectionalLight, "sun", z=5000.0)
    sun.set_actor_rotation(unreal.Rotator(roll=0.0, pitch=-45.0, yaw=45.0), False)
    sc = sun.get_component_by_class(unreal.DirectionalLightComponent)
    sc.set_editor_property("mobility", unreal.ComponentMobility.MOVABLE)
    sc.set_editor_property("atmosphere_sun_light", True)

    sky = sp(unreal.SkyLight, "sky_light", z=5000.0)
    kc = sky.get_component_by_class(unreal.SkyLightComponent)
    kc.set_editor_property("mobility", unreal.ComponentMobility.MOVABLE)
    kc.set_editor_property("real_time_capture", True)

    sp(unreal.SkyAtmosphere, "sky_atmosphere")
    sp(unreal.VolumetricCloud, "clouds")
    fog = sp(unreal.ExponentialHeightFog, "height_fog")
    fog.get_component_by_class(unreal.ExponentialHeightFogComponent) \
       .set_editor_property("fog_density", 0.02)
    sp(unreal.PlayerStart, "player_start", z=100.0)
    return {"removed": removed, "spawned": spawned}


def _new(p):
    path = p.get("path")
    if not path:
        return {"error": "op=new needs path='/Game/Maps/<Name>'"}
    g = _guard(p)
    if g:
        return g
    old = _pkg_name()
    template = p.get("template") or _WP_TEMPLATE
    if not _les().new_level_from_template(path, template):
        return {"error": f"Editor refused new_level_from_template('{path}', '{template}')"}
    env = _rebuild_env()
    unreal.EditorLoadingAndSavingUtils.save_dirty_packages(True, False)
    reset = _restamp(clear_log=True)
    history_ops.set_clean_baseline(ref={"op": None, "label": "level new", "level": _ue.level_name()})
    return {
        "success": True,
        "level": _pkg_name(),
        "was": old,
        "template": template,
        "environment": env,
        "state_reset": reset,
        "saved": True,
    }


def _open(p):
    path = p.get("path")
    if not path:
        return {"error": "op=open needs path='/Game/Maps/<Name>'"}
    if not unreal.EditorAssetLibrary.does_asset_exist(path):
        return {"error": f"No level asset at '{path}'"}
    g = _guard(p)
    if g:
        return g
    old = _pkg_name()
    if not _les().load_level(path):
        return {"error": f"Editor refused to load '{path}'"}
    reset = _restamp(clear_log=True)
    history_ops.set_clean_baseline(ref={"op": None, "label": "level open", "level": _ue.level_name()})
    return {"success": True, "level": _pkg_name(), "was": old, "state_reset": reset}


def handle(p):
    op = (p.get("op") or "status").strip().lower()
    if op == "status":
        return _status()
    if op == "save":
        return _save(p)
    if op == "new":
        return _new(p)
    if op == "open":
        return _open(p)
    if op == "streaming":
        return {"success": True, **rendermod.streaming_report()}
    return {"error": f"unknown level op '{op}'. known: status | save | open | new | streaming"}
