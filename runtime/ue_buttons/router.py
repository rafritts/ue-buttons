"""Central router for ue-buttons 2.0 (7 focused tools: exec, validate, feel, scene,
play, history, level)."""
import json

import unreal

from . import _state
from . import _ue
from . import deixis
from . import history_ops
from . import level as levelmod
from . import lint as lintmod
from . import playtest as playtestmod
from . import relational
from . import render as rendermod
from . import runner as runnermod
from . import scene_ops
from . import validate as validatemod

VERIFIED_UE = ("5.8", "5.9")


def _unstringify(params):
    for k, v in list(params.items()):
        if isinstance(v, str) and v[:1] in ("[", "{"):
            try:
                params[k] = json.loads(v)
            except ValueError:
                pass
    return params


def _level_guard():
    lvl = _ue.level_name()
    prev = _state.level_stamp[0]
    _state.level_stamp[0] = lvl
    if prev is None or prev == lvl:
        return None
    n_ops, n_int = _state.reset_level_state()
    if n_ops or n_int:
        return f"level changed ({prev} → {lvl}) — cleared {n_ops} op(s) and {n_int} intent(s)"
    return None


def _in_pie():
    try:
        if unreal.get_editor_subsystem(unreal.LevelEditorSubsystem).is_in_play_in_editor():
            return True
    except Exception:
        pass
    return _ue.editor_world() is None


def _play_census():
    """Two-call editor-vs-PIE game-truth census (G36)."""
    les = unreal.get_editor_subsystem(unreal.LevelEditorSubsystem)
    if not les.is_in_play_in_editor():
        snap = []
        for a in _ue.level_actors():
            try:
                if not getattr(a, "is_spatially_loaded", True):
                    snap.append({"label": a.get_actor_label(), "cls": a.get_class().get_name()})
            except Exception:
                pass
        _state.pie_census_snap = {"level": _ue.level_name(), "always_loaded": snap}
        les.editor_request_begin_play()
        return {
            "success": True,
            "census": "started_pie",
            "always_loaded_count": len(snap),
            "note": "PIE starting — call play op=census again in ~2s to diff game world and stop Play.",
        }

    snap = _state.pie_census_snap or {"always_loaded": []}
    gw = deixis._game_world()
    if gw is None:
        return {"success": True, "census": "waiting", "note": "PIE game world not live yet — retry in ~1s"}
    game_actors = list(unreal.GameplayStatics.get_all_actors_of_class(gw, unreal.Actor))
    game_classes = {}
    for a in game_actors:
        cn = a.get_class().get_name()
        game_classes[cn] = game_classes.get(cn, 0) + 1
    missing = [e for e in snap["always_loaded"] if game_classes.get(e["cls"], 0) == 0]
    les.editor_request_end_play()
    _state.pie_census_snap = None
    return {
        "success": True,
        "census": "done",
        "game_actor_count": len(game_actors),
        "missing_at_runtime": missing,
        "passed": not missing,
        "verdict": (
            f"clean ({len(game_actors)} runtime actors, all always-loaded classes present)"
            if not missing
            else f"{len(missing)} always-loaded actor class(es) missing in PIE!"
        ),
    }


def _v_play(p):
    op = (p.get("op") or "census").strip().lower()
    les = unreal.get_editor_subsystem(unreal.LevelEditorSubsystem)
    if op == "start":
        if les.is_in_play_in_editor():
            return {"success": True, "in_pie": True, "note": "already in Play"}
        les.editor_request_begin_play()
        return {"success": True, "in_pie": True, "note": "PIE start requested"}
    if op == "stop":
        if not les.is_in_play_in_editor():
            return {"success": True, "in_pie": False, "note": "not in Play"}
        les.editor_request_end_play()
        return {"success": True, "in_pie": False, "note": "PIE stop requested"}
    if op == "census":
        return _play_census()
    if op == "lint":
        return lintmod.run(p)
    if op == "where":
        return deixis.pie_where()
    if op == "playtest_enter":
        return playtestmod.enter(p)
    if op == "playtest_exit":
        return playtestmod.exit_playtest(p)
    if op == "playtest_status":
        return playtestmod.status(p)
    return {
        "error": f"unknown play op '{op}'. known: start | stop | census | lint | where | "
                 "playtest_enter | playtest_exit | playtest_status"
    }


def _v_feel(p):
    op = (p.get("op") or "describe").strip().lower()
    if op == "looking_at":
        return {"success": True, **deixis.looking_at()}
    if op == "render_state":
        r = rendermod.render_state(p.get("target"))
        return r if "error" in r else {"success": True, **r}
    if op == "framing":
        r = rendermod.framing(p.get("target"), float(p.get("fov") or rendermod.EDITOR_FOV_DEG))
        return r if "error" in r else {"success": True, **r}
    if op == "visible":
        r = rendermod.visible(p.get("target"), float(p.get("fov") or rendermod.EDITOR_FOV_DEG))
        return r if "error" in r else {"success": True, **r}
    r = relational.feel(p)
    return r if "error" in r else {"success": True, **r}


_VERBS = {
    "exec": runnermod.exec_script,
    "validate": validatemod.handle,
    "feel": _v_feel,
    "scene": scene_ops.handle,
    "play": _v_play,
    "history": history_ops.handle,
    "level": levelmod.handle,
}


def handle(verb, params):
    fn = _VERBS.get(verb)
    if fn is None:
        return {"error": f"unknown tool '{verb}'. known: {sorted(_VERBS)}"}
    params = _unstringify(dict(params or {}))

    if _in_pie():
        if verb == "play":
            return _v_play(params)
        if verb == "level" and (params.get("op") or "status") == "status":
            return levelmod.handle(params)
        return {
            "error": "Editor is in PIE (Play) — editor tools are blocked during Play. "
                     "Call `play op=stop` (or `play op=playtest_exit`) first."
        }

    level_note = _level_guard()
    result = fn(params)

    if isinstance(result, dict) and "error" not in result:
        if level_note:
            result.setdefault("notes", []).append(level_note)
        if not getattr(_state, "ue_version_checked", False):
            _state.ue_version_checked = True
            try:
                ver = unreal.SystemLibrary.get_engine_version()
                if not ver.startswith(VERIFIED_UE):
                    result.setdefault("notes", []).append(
                        f"Engine is {ver.split('-')[0]} (runtime verified against UE {'/'.join(VERIFIED_UE)})"
                    )
            except Exception:
                pass
    return result
