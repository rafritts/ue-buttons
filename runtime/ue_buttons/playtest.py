"""Debug drop-in walkaround (`play op=playtest_enter|playtest_exit|playtest_status`).

Spawns a throwaway auto-possessed Character BP at the level's PlayerStart (or explicit
location=[x,y,z]) and starts Play so the human can walk the level. Removed cleanly on exit.
"""
import unreal

from . import _state
from . import _ue

_AVATAR_LABEL = "playtest_avatar"
_DEFAULT_ARM = 500.0
_GROUND_SEAT = 0.5

_CANON_CANDIDATES = (
    "/Game/FirstPerson/Blueprints/BP_FirstPersonCharacter",
    "/Game/ThirdPerson/Blueprints/BP_ThirdPersonCharacter",
    "/Game/GV_FreeShrubsPack/Demo/ThirdPersonCharacter",
)


def _rec():
    return getattr(_state, "playtest", None)


def _set_rec(v):
    _state.playtest = v


def _les():
    return unreal.get_editor_subsystem(unreal.LevelEditorSubsystem)


def _find_character_bp():
    cached = getattr(_state, "playtest_source", None)
    if cached and unreal.EditorAssetLibrary.does_asset_exist(cached):
        return cached, None
    for path in _CANON_CANDIDATES:
        if unreal.EditorAssetLibrary.does_asset_exist(path):
            _state.playtest_source = path
            return path, None
    ar = unreal.AssetRegistryHelpers.get_asset_registry()
    assets = ar.get_assets_by_class(
        unreal.TopLevelAssetPath("/Script/Engine", "Blueprint"), True
    )
    matches = []
    for a in assets:
        if "Character" not in str(a.get_tag_value("ParentClass") or ""):
            continue
        pkg = str(a.package_name)
        if pkg.startswith("/Engine/"):
            continue
        name = str(a.asset_name)
        hinted = ("FirstPerson" in name or "ThirdPerson" in name or "Character" in name)
        matches.append((not hinted, pkg))
    matches.sort()
    if matches:
        _state.playtest_source = matches[0][1]
        return matches[0][1], None
    return None, {
        "error": "No Character-derived Blueprint found under /Game for playtest drop-in.",
        "next": "Add First Person or Third Person feature content, or use `play op=start` "
                "to play with the project's default GameMode.",
    }


def _classify_cams(pawn):
    cams = list(pawn.get_components_by_class(unreal.CameraComponent))
    arms = list(pawn.get_components_by_class(unreal.SpringArmComponent))
    arm_names = {a.get_name() for a in arms}
    fp = tp = None
    for c in cams:
        parent = c.get_attach_parent()
        if parent is not None and parent.get_name() in arm_names:
            tp = tp or c
        else:
            fp = fp or c
    return fp, tp, (arms[0] if arms else None)


def _level_player_start():
    w = _ue.editor_world()
    starts = list(unreal.GameplayStatics.get_all_actors_of_class(w, unreal.PlayerStart))
    return starts[0] if starts else None


def _drop_in(p, actor, cap):
    yaw = p.get("yaw")
    if yaw is not None:
        actor.set_actor_rotation(unreal.Rotator(yaw=float(yaw), pitch=0.0, roll=0.0), False)

    loc_arg = p.get("location")
    if loc_arg and len(loc_arg) >= 2:
        tx, ty = float(loc_arg[0]), float(loc_arg[1])
        tz_hint = float(loc_arg[2]) if len(loc_arg) >= 3 else 500.0
    else:
        ps = _level_player_start()
        if ps is not None:
            pl = ps.get_actor_location()
            tx, ty, tz_hint = pl.x, pl.y, pl.z + 50.0
        else:
            tx, ty, tz_hint = 0.0, 0.0, 500.0

    gz = _ue.trace_ground(tx, ty, ignore=[actor], top=tz_hint + 200.0, bottom=tz_hint - 10000.0)
    half = cap.get_scaled_capsule_half_height()
    z = (gz + half + _GROUND_SEAT) if gz is not None else tz_hint
    actor.set_actor_location(unreal.Vector(tx, ty, z), False, False)
    return [tx, ty, z]


def enter(p):
    rec = _rec()
    in_pie = _les().is_in_play_in_editor()

    if in_pie:
        if rec is None:
            return {"error": "Editor is already in Play outside playtest — call play op=stop first."}
        if p.get("view") in ("third", "first"):
            rec["view"] = p["view"]
        if p.get("arm") is not None:
            rec["arm"] = float(p["arm"])
        return _frame_live(rec)

    force = bool(p.get("force"))
    live = _ue.find_by_label(_AVATAR_LABEL)
    if (rec or live is not None) and not force:
        return {
            "error": "A playtest avatar is already placed.",
            "avatar": _AVATAR_LABEL,
            "next": "play op=playtest_exit, or play op=playtest_enter force=true",
        }
    if force and live is not None:
        _ue.actor_subsystem().destroy_actor(live)
        _set_rec(None)

    view = p.get("view", "first")
    if view not in ("third", "first"):
        return {"error": f"unknown view '{view}'. known: first | third"}

    src, err = _find_character_bp()
    if err:
        return err
    cls = unreal.EditorAssetLibrary.load_blueprint_class(src)
    if cls is None:
        return {"error": f"Character BP '{src}' did not load a spawnable class"}

    eas = _ue.actor_subsystem()
    actor = eas.spawn_actor_from_class(cls, unreal.Vector(0.0, 0.0, 100000.0))
    if actor is None:
        return {"error": f"Could not spawn character from '{src}'"}
    actor.set_actor_label(_AVATAR_LABEL)
    actor.tags = [unreal.Name(_ue.UEB_TAG)]

    cap = actor.get_component_by_class(unreal.CapsuleComponent)
    if cap is None:
        eas.destroy_actor(actor)
        return {"error": f"'{src}' has no CapsuleComponent"}

    drop = _drop_in(p, actor, cap)
    arm = float(p.get("arm") or _DEFAULT_ARM)
    actor.set_editor_property("auto_possess_player", unreal.AutoReceiveInput.PLAYER0)
    _set_rec({
        "avatar": _AVATAR_LABEL, "view": view, "drop_in": drop,
        "source": src, "arm": arm, "pending": True, "playing": True,
    })
    _les().editor_request_begin_play()
    return {
        "success": True,
        "playtest": "entering",
        "view": view,
        "avatar": _AVATAR_LABEL,
        "source": src,
        "drop_in": [round(v, 1) for v in drop],
        "arm": arm,
        "note": "PIE starting asynchronously — call play op=playtest_enter again in ~2s to finish framing.",
    }


def _frame_live(rec):
    gw = unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_game_world()
    if gw is None:
        return {"success": True, "playtest": "entering", "note": "PIE not live yet — retry in ~2s"}
    pc = unreal.GameplayStatics.get_player_controller(gw, 0)
    pawn = pc.get_controlled_pawn() if pc else None
    if pawn is None:
        return {"success": True, "playtest": "entering", "note": "Pawn not possessed yet — retry in ~2s"}

    view, arm = rec["view"], rec["arm"]
    fp, tp, sa = _classify_cams(pawn)
    chosen = tp if (view == "third" and tp is not None) else (fp or tp)
    for c in (fp, tp):
        if c is not None:
            try:
                c.set_active(c is chosen)
            except Exception:
                pass
    if view == "third" and sa is not None:
        sa.set_editor_property("target_arm_length", arm)

    strays = 0
    for pw in unreal.GameplayStatics.get_all_actors_of_class(gw, unreal.Pawn):
        if pw is not pawn:
            try:
                pw.destroy_actor()
                strays += 1
            except Exception:
                pass
    rec["pending"] = False
    return {
        "success": True,
        "playtest": "live",
        "view": view,
        "avatar": _AVATAR_LABEL,
        "possessed": pawn.get_actor_label(),
        "strays_removed": strays,
        "camera": chosen.get_name() if chosen else None,
        "arm": arm if view == "third" else None,
    }


def _sweep_editor_avatar():
    removed = 0
    for a in list(_ue.all_actors()):
        try:
            if a.get_actor_label() == _AVATAR_LABEL:
                _ue.actor_subsystem().destroy_actor(a)
                removed += 1
        except Exception:
            pass
    return removed


def exit_playtest(_p=None):
    rec = _rec()
    if _les().is_in_play_in_editor():
        _les().editor_request_end_play()
        if rec is not None:
            rec["playing"] = False
        return {
            "success": True,
            "playtest": "stopping",
            "stopped_play": True,
            "removed": False,
            "note": "Play ending — call play op=playtest_exit again in ~1s to remove the debug avatar.",
        }
    removed = _sweep_editor_avatar()
    had = rec is not None
    _set_rec(None)
    if not (removed or had):
        return {"success": True, "playtest": "idle", "removed": False, "note": "No playtest was active."}
    return {"success": True, "playtest": "ended", "removed": removed > 0, "note": "Debug avatar removed."}


def status(_p=None):
    rec = _rec()
    live = _ue.find_by_label(_AVATAR_LABEL)
    playing = _les().is_in_play_in_editor()
    out = {
        "success": True,
        "playtest": "live" if rec else "idle",
        "avatar_present": live is not None,
        "in_play": playing,
    }
    if rec:
        out.update({"view": rec.get("view"), "source": rec.get("source"),
                    "drop_in": rec.get("drop_in"), "arm": rec.get("arm")})
    if live is not None and rec is None:
        out["warning"] = f"Stray '{_AVATAR_LABEL}' actor placed — call play op=playtest_exit."
    return out
