"""The M1 verb surface — one handler per verb, routed by `handle`.

Auto-status rides on every MUTATING verb (SPEC-00). Read-only / nav verbs neither log to
history nor push a transaction nor carry a status block — the same three-way
classification blender-buttons uses to keep history 1:1 with the undo stack (gaps.md G1).
"""
import json

import unreal

from . import _state
from . import _ue
from . import relational
from . import asset
from . import material as materialmod
from . import heightfield
from . import terrain as terrainmod
from . import map_ref
from . import spline as splinemod
from . import foliage as foliagemod
from . import pcg as pcgmod
from . import playtest as playtestmod
from . import rules as rulesmod
from . import render as rendermod
from . import validate as validatemod
from . import level as levelmod
from . import deixis
from . import lint as lintmod
from . import leveldiff
from . import runner as runnermod

# R4 (SPEC-05): the runtime is verified against this engine version; a session on a
# different build gets one warning on its first dispatch — trained reflexes may misfire.
VERIFIED_UE = "5.8"

# Verbs that mutate the world: they log an op, run inside a ueb:<id> transaction, and get
# the status block appended. Everything else is a pure read / navigation.
MUTATING = {"add", "transform"}
# `select` mutates editor selection (not the world) — it refreshes status but is NOT
# logged/undoable (matches blender-buttons: selection is not a geometry op).
STATUS_ONLY = {"select"}
# Spatial-domain verbs (SPEC-01) mutate the world but manage their own lifecycle and are NOT
# cleanly undoable via the transaction stack (DynamicMesh/HISM edits don't sit in it — G12),
# so they never log to the 1:1 history nor push a _Txn. They get a status block; each carries
# an honest `undoable: false`, and teardown is their own `remove`/editor delete.
SPATIAL = {"terrain", "spline", "foliage", "pcg"}
# `history` with op=undo_to mutates but manages its own undo accounting — never logs
# itself (would desync the 1:1 count) and never nests a transaction.

# SPEC-16: the verbs that get a whole-outliner before/after diff (level_delta) auto-attached.
# `material` mutates the world (assigns surfaces) but sits in neither MUTATING nor SPATIAL,
# so DIFFED names the union explicitly rather than overloading either. `level` is EXEMPT:
# op=new/open/clear swap the whole world (a diff across a transition is 100% added/removed
# by definition — pure noise) and _level_guard already clears cross-level bookkeeping.
DIFFED = MUTATING | SPATIAL | {"material"}

# Auto-follow camera (G17): after every mutating verb, aim the viewport at what was just
# touched so the human always sees the agent's hands. Default ON; the flag lives in
# never-reloaded _state so a hot-reload can't silently flip it. Camera moves are
# perception-side — never logged, never a transaction (must not touch the shared undo stack).
if not hasattr(_state, "follow"):
    _state.follow = True


def _level_guard():
    """G23: the op log + declared intents describe ONE level's arrangement. On the first
    dispatch after a level change, clear both — op001 from a dead level must never stamp a
    fresh level's status blocks, and undo_to can never cross a level boundary. SPEC-04's
    lifecycle ops re-stamp inside the transition (level._restamp) so a save-as rename no
    longer costs the log and new/open report the reset on their OWN result; this guard is
    the backstop for level changes made by the HUMAN through the editor menu.
    Actor/foliage registries have their own lifecycle (`outliner op=reconcile`, G16)."""
    if not hasattr(_state, "level_stamp"):
        _state.level_stamp = [None]
    lvl = _ue.level_name()
    prev = _state.level_stamp[0]
    _state.level_stamp[0] = lvl
    if prev is None or prev == lvl:
        return None
    n_ops, n_int = len(_state.history), len(_state.intents)
    _state.history.clear()
    _state._undone.clear()
    _state.intents.clear()
    _state.drift[0] = 0.0
    _state.engine_grounds_memo = None
    _state.last_dispatch = None    # B10's field describes the dead level's arrangement
    if n_ops or n_int:
        return (f"level changed ({prev} → {lvl}) — cleared {n_ops} logged op(s) and "
                f"{n_int} declared intent(s) from the old level (G23); "
                f"outliner op=reconcile to check the registries")
    return None


def _unstringify(params):
    """B7: the MCP tool layer types union-contract params (label-or-[x,y,z]) as scalars,
    so a list/dict arrives as its string repr and duck-typing downstream never sees the
    structure. Recover it centrally: any string value that LOOKS like a JSON array/object
    and parses becomes the parsed value. A real label/name can't be caught — none starts
    with '[' or '{' and parses as JSON."""
    for k, v in list(params.items()):
        if isinstance(v, str) and v[:1] in ("[", "{"):
            try:
                params[k] = json.loads(v)
            except ValueError:
                pass
    return params


def handle(verb, params):
    fn = _VERBS.get(verb)
    if fn is None:
        return {"error": f"unknown verb '{verb}'. known: {sorted(_VERBS)}"}
    params = _unstringify(params)
    # B8: during PIE the editor world reads as None/empty — a verb that runs then sees a
    # void level: mutations silently no-op and reconcile GC's every live registry entry.
    # The verb surface targets the EDITOR world only; refuse until Play stops. `play` is
    # exempt: it owns PIE (op=stop ends it; op=census reads the GAME world by design, G36).
    if (unreal.get_editor_subsystem(unreal.LevelEditorSubsystem).is_in_play_in_editor()
            or _ue.editor_world() is None):
        if verb == "play":
            return _v_play(params)
        # playtest owns its OWN Play session: op=exit ends it (counterpart to play op=stop),
        # op=enter's phase 2 tunes the LIVE possessed pawn + sweeps the GameMode stray (both
        # require the game world). Whitelisted during PIE like `play`; op=describe stays an
        # editor read and falls through to the B8 message below.
        if verb == "playtest" and params.get("op") in ("enter", "exit"):
            return _v_playtest(params)
        return {"error": "the editor is in PIE (Play) — the verb surface reads and mutates "
                         "the EDITOR world, and during Play that world reads as empty "
                         "(mutations would no-op; reconcile would GC live registries — B8). "
                         "play op=stop (or play op=census, which ends Play itself), then "
                         "re-issue."}
    level_note = _level_guard()
    # B16: the G37/B15 template hide+sink self-heals on EVERY dispatch — WorldPartition
    # streams template Landscape proxies in on editor ticks AFTER a level opens, so any
    # one-shot reassert (transition, hydrate) misses whatever hadn't registered yet.
    # Idempotent and cheap (~130 flag sets); no-op when no ueb terrain exists.
    if _state.terrains:
        terrainmod.set_template_hidden(True)
    # SPEC-16: bracket a mutating verb with a whole-outliner before/after diff. The `before`
    # snapshot is taken AFTER the B16 self-heal above, deliberately — re-sinking template
    # proxies is engine housekeeping, not this op's blast radius, and would otherwise stamp a
    # massive ΔZ (and trip the flag) on an op the user never asked to move proxies. op=describe
    # is a read — nothing to bracket. Snapshot failure must never break the verb: diff is
    # diagnostic, the op is the point.
    diff_before, diff_mode = None, None
    if verb in DIFFED and params.get("op") != "describe":
        diff_mode = getattr(_state, "leveldiff_mode", None) or leveldiff.DEFAULT_MODE
        try:
            diff_before = leveldiff.snapshot(diff_mode)
        except Exception:
            diff_before = None
    result = fn(params)
    if diff_before is not None and isinstance(result, dict) and "error" not in result:
        try:
            delta = leveldiff.diff(diff_before, leveldiff.snapshot(diff_mode))
            result["_level_delta"] = {"delta": delta, "mode": diff_mode}
        except Exception:
            pass
    if level_note and isinstance(result, dict) and "error" not in result:
        result.setdefault("notes", []).append(level_note)
    # R4 drift tripwire: once per session, on the first successful dispatch.
    if not hasattr(_state, "ue_version_checked"):
        _state.ue_version_checked = True
        ver = unreal.SystemLibrary.get_engine_version()
        if not ver.startswith(VERIFIED_UE) and isinstance(result, dict):
            result.setdefault("notes", []).append(
                f"engine is {ver.split('-')[0]} but this runtime is verified against UE "
                f"{VERIFIED_UE} (R4) — expect API drift; verify against the build, not memory")
    if (verb in MUTATING or verb in STATUS_ONLY or verb in SPATIAL) \
            and isinstance(result, dict) and "error" not in result:
        result["status"] = _status_block(verb, params, result)
    # SPEC-16: splice the level_delta into the status block (material carries no block of its
    # own — the delta becomes its status). Off the head, so it's surfaced exactly once.
    ld = result.pop("_level_delta", None) if isinstance(result, dict) else None
    if ld:
        block = "\n".join(leveldiff.render_lines(ld["delta"], ld["mode"]))
        result["status"] = (result["status"] + "\n" + block) if result.get("status") else block
    return result


# ── transactions ────────────────────────────────────────────────────────────
class _Txn:
    """Wrap one mutating verb in an editor transaction labelled `ueb:<id> <verb>`, so
    editor Ctrl+Z and our undo agree and stay 1:1 (gaps.md G1). The op id is minted up
    front so the label carries it."""
    def __init__(self, verb):
        self.verb = verb
        self.op_id = _state.reserve_op_id()

    def __enter__(self):
        label = f"ueb:{self.op_id} {self.verb}"
        unreal.SystemLibrary.begin_transaction("ueb", unreal.Text(label), None)
        return self

    def __exit__(self, exc_type, exc, tb):
        # always end (cancel_transaction does NOT roll back a spawn — live-tested);
        # verbs that can die half-done clean up their own actors explicitly
        unreal.SystemLibrary.end_transaction()
        return False


# ── auto-status: the REPL block (SPEC-02) ───────────────────────────────────────
# Every mutating verb returns, in order: result text (the json head, rendered by the
# server) → warnings → the three forced senses (feel delta, validate line, render line) →
# a periodic re-ground recap → the status block. This turns call-and-response into a REPL:
# the agent acts and, in the same round-trip, SEES what changed, what's now broken, and
# whether it will actually DRAW — it never operates blind and can never mistake silence for
# success (SPEC-02/03; blender-buttons SPEC-16). The block itself is a single-object
# spotlight; relational defects (penetration, z-fight) and renderability can't live there,
# which is exactly why validate and render are their own forced channels.

def _focus_label(verb, params, result):
    """The actor/subject this op acted on — what the forced senses and the block describe."""
    if verb == "add":
        return result.get("added")
    if verb == "transform":
        return result.get("transformed") or params.get("target")
    if verb == "select":
        sel = result.get("selected") or []
        return sel[-1] if sel else None
    if verb in SPATIAL:
        return result.get("label") or params.get("label")
    return None


def _warnings(result):
    """Pull the dedicated warning channels out of the result (and OFF the json head, so
    each is surfaced exactly once, ahead of the block where it can't be lost): a no-op
    that changed nothing, a degraded success, and generic postcondition notes."""
    out = []
    for key in ("no_op_warning", "degraded_warning"):
        w = result.pop(key, None)
        if w:
            out.append(w)
    for n in (result.pop("notes", None) or []):
        out.append(n)
    return out


def _status_block(verb, params, result):
    focus = _focus_label(verb, params, result)
    # B10: `last_action` must describe the last ueb dispatch that CHANGED the world, not
    # the last history transaction — spatial verbs never mint one, so the history entry
    # went stale (a prior session's op) across an entire terrain/spline/foliage build.
    # Set lazily on _state (never-reloaded module: a new name needs hasattr, not a
    # module-level default). Read ops (op=describe) change nothing and are skipped.
    if (verb in MUTATING or verb in SPATIAL) and params.get("op") != "describe":
        hist = _state.last_op()
        _state.last_dispatch = {
            "verb": verb, "op": params.get("op"), "subject": focus,
            "id": hist["id"] if (verb in MUTATING and hist) else None,
            "undoable": verb in MUTATING}
    lines = []

    # 1. warnings channel — ahead of everything, ⚠-marked, never lost.
    for w in _warnings(result):
        lines.append("⚠ " + w)

    # 1b. SPEC-07 firing point 2 — the rule-table census (R1 motion under instancing,
    # R2 per-instance nodes standalone, …): a forced warning whenever the level carries
    # a context-mismatch pairing; silent when clean. The safety net for defects
    # introduced outside the verb surface.
    if verb in MUTATING or verb in SPATIAL:
        for cl in rulesmod.census_lines():
            lines.append("⚠ " + cl)

    # 2 & 3. the two forced senses. They run on GEOMETRY/PLACEMENT ops — a `select`
    # rearranges nothing to validate, and a spatial (terrain/population) edit isn't an
    # actor the per-actor floor can check, so it says so rather than faking a clean pass.
    if verb in MUTATING:
        fd = validatemod.feel_delta(focus)
        if fd:
            lines.append(fd)
        # Delta scope only — an unresolved focus gets B4's attributed "nothing to check"
        # line, never a whole-scene sweep masquerading as this op's delta.
        v = validatemod.run_validate([focus] if focus else [])
        if v.get("line"):
            lines.append(("" if v.get("passed") else "⚠ ") + v["line"])
        # Sense 3 — the renderability floor (SPEC-03): will the delta actually DRAW.
        rl = rendermod.render_line([focus] if focus else [])
        if rl:
            lines.append(rl)
    elif verb in SPATIAL:
        fd = result.get("feel") or validatemod.feel_delta(focus)
        if fd:
            lines.append(fd)
        # G44: one short line — the long explanation lives in the validate verb's own
        # description; repeating it verbatim on every spatial call was pure token weight.
        lines.append("validate: n/a (spatial edit) — op=run sweeps placed actors")
        # Sense 3 for populations — the motivating case (a stand correct in every data
        # probe that draws nothing). Terrain/spline render-walk is the next increment.
        if verb == "foliage" and focus:
            lines.append(rendermod.population_line(focus))
        # Sense 3 for pcg groves — same motivating case (a grove correct in the registry
        # that draws nothing): the volume's live instance total, by exception (SPEC-10).
        if verb == "pcg" and focus:
            lines.append(rendermod.grove_line(focus))
    elif verb in STATUS_ONLY:
        fd = validatemod.feel_delta(focus)
        if fd:
            lines.append(fd)

    # 4. periodic re-ground — enough has changed that a stale mental model is a liability.
    if verb in MUTATING or verb in SPATIAL:
        rg = validatemod.accrue_drift(verb)
        if rg:
            lines.append("── re-ground (significant changes since the last checkpoint) ──")
            lines.append(f"  scene: {rg['actor_count']} placed actor(s): {rg['actors']}")
            if rg.get("spatial"):
                lines.append(f"  spatial: {rg['spatial']}")
            if rg["declared_holding"]:
                lines.append(f"  intended contacts holding: {', '.join(rg['declared_holding'])}")
            if rg["declared_vanished"]:
                lines.append(f"  ⚠ intended contacts VANISHED: {', '.join(rg['declared_vanished'])}")
            lines.append("  re-read anything you haven't felt in a while before building on it.")

    # 4b. auto-follow camera (G17) — aim the viewport at what was just touched so the human
    # always sees the agent's hands. OFF announces itself (same honesty as validate/render).
    if verb in MUTATING or verb in SPATIAL:
        if _state.follow:
            _follow_camera(focus)

    # 5. the block itself — a single-object spotlight on the acted-on actor.
    lines += _block_lines(result, focus)
    return "\n".join(lines)


def _follow_camera(focus):
    """Frame the acted-on actor (or the region a spatial edit touched) in the editor
    viewport. Distance is sized to the bounds so the whole thing fits; a fixed 3/4 azimuth +
    35° downward pitch reads as a natural over-the-shoulder view. Positions the human's
    viewport only (no capture — there is no screenshot verb); never logged, never a
    transaction. This is camera courtesy for the human's OWN screen, not perception."""
    import math
    actor = _ue.find_by_label(focus) if focus else None
    if actor is None:
        sel = _ue.actor_subsystem().get_selected_level_actors()
        actor = sel[-1] if sel else None
    if actor is None:
        return
    b = _ue.bounds(actor)
    if b["size"] == [0, 0, 0]:
        return
    center = b["center"]
    radius = max(max(b["size"]) / 2.0, 50.0)
    dist = max(radius * 2.4, 300.0)              # fit with margin (fov≈90 → half-angle 45)
    az, el = math.radians(135.0), math.radians(35.0)
    ux, uy, uz = math.cos(el) * math.cos(az), math.cos(el) * math.sin(az), math.sin(el)
    cam = [center[0] + ux * dist, center[1] + uy * dist, center[2] + uz * dist]
    yaw = math.degrees(math.atan2(-uy, -ux))
    pitch = math.degrees(math.asin(-uz))
    ues = unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem)
    ues.set_level_viewport_camera_info(unreal.Vector(*cam),
                                       unreal.Rotator(pitch=pitch, yaw=yaw, roll=0.0))


def _block_lines(result, focus):
    eas = _ue.actor_subsystem()
    sel = eas.get_selected_level_actors()
    sel_labels = [a.get_actor_label() for a in sel]
    # Bounds always describe the ACTED-ON actor, even if the viewport-active one lags
    # (blender-buttons G76). Fall back to the viewport-active selection when there's no
    # name-addressed focus (e.g. a spatial edit whose subject isn't a spotlightable actor).
    acted = _ue.find_by_label(focus) if focus else None
    vp_active = sel[-1] if sel else None
    show = acted or vp_active
    # SPEC-04: the dirty flag on every block makes "the build is stranded unsaved"
    # ambient instead of tribal knowledge — and carries the move that clears it.
    dirty = ""
    try:
        if unreal.EditorLoadingAndSavingUtils.get_dirty_map_packages():
            dirty = "  (UNSAVED — level op=save; path= if Untitled)"
    except Exception:
        pass
    lines = ["── ue status ───────────────────────────────",
             f"  level:      {_ue.level_name()}{dirty}",
             f"  selected:   {sel_labels}"]
    # G43: the population-shaped content, from the ueb registries — without this line the
    # largest things in the level (a 17k-instance forest) are invisible to every summary.
    roster = validatemod.spatial_roster()
    if roster:
        lines.append(f"  spatial:    {roster}")
    if acted is not None and vp_active is not None and \
            acted.get_actor_label() != vp_active.get_actor_label():
        lines.append(f"  acted_on:   {acted.get_actor_label()}  ⟵ bounds below are THIS actor")
        lines.append(f"  vp_active:  {vp_active.get_actor_label()}  (viewport-active lags)")
    if show is not None:
        b = _ue.bounds(show)
        sz = [round(v, 1) for v in b["size"]]
        bx = [round(b['min'][0], 1), round(b['max'][0], 1)]
        by = [round(b['min'][1], 1), round(b['max'][1], 1)]
        bz = [round(b['min'][2], 1), round(b['max'][2], 1)]
        label = show.get_actor_label()
        prefix = "  active:    " if acted is None else "  bounds of: "
        lines.append(f"{prefix} {label}  dims: {sz} cm")
        lines.append(f"              bounds: x={bx} y={by} z={bz}")
    else:
        lines.append("  active:     (none)")
    # B10: the last world-changing ueb dispatch (any verb kind), never a stale history
    # entry from before the current call chain.
    ld = getattr(_state, "last_dispatch", None)
    lines.append(f"  last_action: {ld if ld else '(none this session)'}")
    lines.append("────────────────────────────────────────────")
    return lines


# ── verbs ───────────────────────────────────────────────────────────────────
def _pie_census(p):
    """G36: game truth. The editor view and the PIE view of a map can disagree COMPLETELY —
    template-copied always-loaded actors (lights, sky, PlayerStart) whose descriptors never
    resolve at runtime render Play as an unlit void while every editor-side read says fine.
    Two-step because begin_play is asynchronous:
      call 1 (editor): snapshot the always-loaded expectation, request Play, return.
      call 2 (in PIE — `play` is exempt from the B8 guard): census the GAME world per
              class, diff against the snapshot, END Play, and name who is missing."""
    les = unreal.get_editor_subsystem(unreal.LevelEditorSubsystem)
    if not les.is_in_play_in_editor():
        expect = {}
        for a in _ue.all_actors():
            try:
                if a.get_editor_property("is_spatially_loaded"):
                    continue        # streamed actors depend on pawn position — not judged
            except Exception:
                continue
            cls = a.get_class().get_name()
            # WP machinery + HLOD proxies legitimately differ between editor and PIE
            # (HLODs swap in only when their source cells stream OUT) — not game truth.
            if cls.startswith(("WorldPartition", "WorldDataLayers", "HLOD")) \
                    or cls in ("WorldSettings", "Brush", "LevelBounds"):
                continue
            expect.setdefault(cls, []).append(a.get_actor_label())
        _state.pie_census_expect = {"level": _ue.level_name(), "classes": expect}
        les.editor_request_begin_play()
        return {"pie": "starting",
                "expected_always_loaded": {k: len(v) for k, v in expect.items()},
                "note": "PIE spin-up is asynchronous — call play op=census again in "
                        "~2 s; that call censuses the game world and ends Play"}
    snap = getattr(_state, "pie_census_expect", None)
    if snap is None:
        les.editor_request_end_play()
        return {"error": "no census snapshot — Play was started outside the census. "
                         "Play is being stopped; re-issue play op=census."}
    gw = None
    for getter in ("get_game_world",):
        try:
            gw = getattr(unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem), getter)()
        except Exception:
            gw = None
    if gw is None:
        try:
            gw = unreal.EditorLevelLibrary.get_game_world()
        except Exception:
            gw = None
    if gw is None:
        les.editor_request_end_play()
        return {"error": "could not resolve the PIE game world; Play stopped"}
    game = {}
    for a in unreal.GameplayStatics.get_all_actors_of_class(gw, unreal.Actor):
        game.setdefault(a.get_class().get_name(), []).append(a.get_actor_label())
    les.editor_request_end_play()
    _state.pie_census_expect = None
    missing = {}
    for cls, labels in snap["classes"].items():
        present = game.get(cls, [])
        gone = [l for l in labels if l not in present]
        # fall back to count comparison when PIE renamed labels
        if gone and len(present) >= len(labels):
            gone = []
        if gone:
            missing[cls] = gone
    out = {"level": snap["level"],
           "expected_always_loaded": {k: len(v) for k, v in snap["classes"].items()},
           "in_game": {k: len(v) for k, v in sorted(game.items())
                       if k in snap["classes"]},
           "missing_at_runtime": missing,
           "pie": "ended"}
    # Known-benign: the template Landscape PARENT never loads in PIE, but its
    # LandscapeStreamingProxy children (the actual ground) stream by pawn position —
    # every level cloned from the Open World template shows this. Only the parent
    # missing + proxies present = not a defect; anything else missing still is.
    # A ueb terrain makes the question moot outright (G37): the template Landscape is
    # hidden and untraced in the editor, so its absence at game time is immaterial —
    # without this, every level with a ueb terrain cries BROKEN on a ground it doesn't use.
    if set(missing) == {"Landscape"} and getattr(_state, "terrains", None):
        out["missing_at_runtime"] = {}
        out["verdict"] = ("game world agrees with the editor's always-loaded set "
                          "(the hidden template Landscape skips PIE, but the ueb terrain "
                          "is the ground — G37 — so nothing the game needs is missing)")
    elif set(missing) == {"Landscape"} and any(
            a.get_class().get_name() == "LandscapeStreamingProxy"
            for a in _ue.all_actors()):
        out["missing_at_runtime"] = {}
        out["verdict"] = ("game world agrees with the editor's always-loaded set "
                          "(the template Landscape parent skips PIE by design — its "
                          "streaming proxies are the ground and load by position)")
    elif missing:
        out["verdict"] = ("BROKEN AT GAME TIME — these always-loaded actors never load in "
                          "PIE (the G36 template defect): delete and respawn them fresh, "
                          "then save")
    else:
        out["verdict"] = "game world agrees with the editor's always-loaded set"
    return out


def _v_outliner(p):
    """The Outliner panel as a verb (SPEC-05: `scene` dissolved — its ops were four
    different UE surfaces sharing a non-UE word).
    op="census" (default): actor tree grouped by type, counts, level name. Scoped to
      ueb-spawned actors by default (gaps.md G7); include_all:true for the whole level.
      Untracked count is always reported so engine scaffolding is acknowledged, not hidden.
    op="reconcile" (SPEC-03, closes G16): diff the ueb registries against the editor's own
    tally — clean/dirty/orphaned with attribution; GCs orphaned registry entries."""
    op = p.get("op", "census")
    if op == "reconcile":
        return validatemod.reconcile(gc=p.get("gc", True))
    if op == "snapshot":
        # SPEC-16 manual bracket: store one whole-outliner snapshot, then run several ops and
        # `op=diff` to see the cumulative blast radius (the auto-diff on each verb is per-op).
        mode = p.get("mode", leveldiff.DEFAULT_MODE)
        snap = leveldiff.snapshot(mode)
        _state.level_snapshot = {"snap": snap, "mode": mode, "level": _ue.level_name()}
        return {"snapshot": "stored", "mode": mode, "actors": len(snap),
                "level": _ue.level_name(),
                "next": "run any number of ops, then outliner op=diff to compare against this"}
    if op == "diff":
        stored = getattr(_state, "level_snapshot", None)
        if not stored:
            return {"error": "no stored snapshot — run outliner op=snapshot first",
                    "next": "outliner op=snapshot"}
        if stored["level"] != _ue.level_name():
            return {"error": f"stored snapshot is for level '{stored['level']}' but the editor "
                             f"is now in '{_ue.level_name()}' — snapshot again",
                    "next": "outliner op=snapshot"}
        verbose = bool(p.get("verbose"))
        delta = leveldiff.diff(stored["snap"], leveldiff.snapshot(stored["mode"]),
                               verbose=verbose)
        return {"level_diff": delta, "mode": stored["mode"], "against": "stored snapshot",
                "status": "\n".join(leveldiff.render_lines(delta, stored["mode"],
                                                           verbose=verbose))}
    if op != "census":
        return {"error": f"unknown outliner op '{op}'. known: census|reconcile|snapshot|diff"}
    include_all = p.get("include_all", False)
    pool = _ue.all_actors() if include_all else _ue.ueb_actors()
    groups = {}
    for a in pool:
        b = _ue.bounds(a)
        if b["size"] == [0, 0, 0]:
            continue
        cls = a.get_class().get_name()
        groups.setdefault(cls, []).append(a.get_actor_label())
    untracked = len(_ue.all_actors()) - len(_ue.ueb_actors())
    out = {"level": _ue.level_name(),
           "scope": "all" if include_all else "ueb",
           "count": sum(len(v) for v in groups.values()),
           "untracked": untracked,
           "actors": {k: sorted(v) for k, v in groups.items()}}
    # G43: the census is actor-shaped but the content is population-shaped — a
    # 17k-instance forest lives in the untracked InstancedFoliageActor and would
    # otherwise not appear at all. Report the registries alongside the actor tree.
    spatial = {}
    if _state.terrains:
        spatial["terrains"] = sorted(_state.terrains)
    if _state.splines:
        spatial["splines"] = {k: f"{round(v.get('length_cm', 0) / 100.0)} m"
                              for k, v in sorted(_state.splines.items())}
    if _state.foliage_stands:
        spatial["foliage_stands"] = {k: f"{v.get('count', '?')} instances"
                                     for k, v in sorted(_state.foliage_stands.items())}
    groves = getattr(_state, "pcg_volumes", {})
    if groves:
        spatial["pcg_groves"] = {k: f"{v.get('instances', '?')} instances"
                                 for k, v in sorted(groves.items())}
    if spatial:
        spatial["note"] = ("foliage instances live in the level's InstancedFoliageActor "
                           "(untracked above); outliner op=reconcile checks these "
                           "registries against the editor's own tally")
        out["spatial"] = spatial
    # G22: the template's stowaway ground plane is acknowledged, not hidden — an agent
    # reading `scene` learns which ground its traces will answer to.
    proxies = _ue.engine_landscape_actors()
    if proxies:
        authored = any(_ue.find_by_label(l) is not None for l in _state.terrains)
        out["engine_ground"] = (
            f"{len(proxies)} engine Landscape actor(s) form a template ground plane at z≈0"
            + ("; ground traces IGNORE it while your ueb terrain exists" if authored
               else "; with no ueb terrain it IS the ground every trace answers")
            + ("; currently HIDDEN (G37)" if terrainmod.template_hidden() else ""))
    return out


def _v_level(p):
    """Level / World Settings / World Partition (SPEC-05; SPEC-04 lifecycle lives here).
    op="streaming" (SPEC-03 link 1): the WorldPartition residency picture — partition
      status, data layers + effective runtime state, per-actor is_spatially_loaded/grid.
    op="save"|"new"|"open"|"clear" (SPEC-04): lifecycle — see level.py (dirty guard,
      reconcile-on-transition, G36 env cure on new, G37 template restore on clear)."""
    op = p.get("op", "streaming")
    if op == "streaming":
        return rendermod.streaming_report()
    result = levelmod.handle(p)
    # Lifecycle ops that change the world get the status block by hand (they are not
    # MUTATING — no transaction, no history — but a transition must never end silent):
    # the block's level/selection/roster lines are the proof of what the op left behind.
    if op in ("new", "open", "clear") and isinstance(result, dict) \
            and "error" not in result:
        result["status"] = "\n".join(_block_lines(result, None))
    return result


def _v_play(p):
    """Play In Editor (SPEC-05). Owns PIE — exempt from the B8 guard.
    op="census" (default; was scene pie_census, G36): two-step GAME-truth census — first
      call snapshots + starts Play; call again ~2 s later to census the game world, end
      Play, and diff. op="start" / op="stop": plain PIE control (B8 doctrine lives here).
    op="where" (SPEC-06): the PIE pawn — where the player stands + what the player
      camera looks at, read from the game world mid-Play."""
    op = p.get("op", "census")
    les = unreal.get_editor_subsystem(unreal.LevelEditorSubsystem)
    if op == "census":
        return _pie_census(p)
    # SPEC-09: runtime lint — two-call like census (pre-scan + Play, then read + end Play).
    if op == "lint":
        return lintmod.run(p)
    # SPEC-06: "where am I standing / what am I looking at" for the live PIE pawn.
    if op == "where":
        return deixis.pie_where()
    if op == "start":
        if les.is_in_play_in_editor():
            return {"error": "already in Play (play op=stop to end it)"}
        les.editor_request_begin_play()
        return {"pie": "starting", "note": "editor verbs refuse during Play (B8) — "
                                           "play op=stop ends it"}
    if op == "stop":
        if not les.is_in_play_in_editor():
            return {"error": "not in Play"}
        les.editor_request_end_play()
        _state.pie_census_expect = None
        return {"pie": "stopping"}
    return {"error": f"unknown play op '{op}'. known: census|lint|start|stop|where"}


def _ground_flag(place):
    """Pull the ground-snap directives out of the placement spec, returning (clean_place,
    snap?, under_cover?). Accepts {"ground": true} or the natural {"on": "ground"}
    phrasing — either way "ground" is a z-datum handled by a trace, not a label
    resolve_placement can look up, so it must be stripped before placement math runs.
    {"under_cover": true} (G48) is a trace MODIFIER: when placing inside covered space (a
    cave, under a roof), seat on the substrate BENEATH the lid, not on the lid — implies a
    ground snap and is likewise stripped."""
    if not place:
        return place, False, False
    under_cover = bool(place.get("under_cover"))
    snap = bool(place.get("ground")) or place.get("on") == "ground" or under_cover
    if snap:
        place = {k: v for k, v in place.items()
                 if not (k in ("ground", "under_cover")
                         or (k == "on" and v == "ground"))}
    return place, snap, under_cover


def _facing_yaw(place, facing):
    """Compass yaw (deg) that points the actor's +X toward a spline. `facing` is a spline
    label; the object faces the spline point at the along-fraction it was placed at (or the
    midpoint), from its offset side — "cabin_2 facing the trail" reads as looking at the road.
    G42: an actor standing ON the spline it faces (placed along= it, offset inside the
    half-width) gets the TANGENT bearing instead — "facing the trail" from on the trail
    means looking down it, not sideways at your own feet."""
    import math
    spec = place.get("along") or {}
    frac = spec.get("fraction", 0.5)
    pt, tan = splinemod.point_and_tangent(facing, frac)
    off = spec.get("offset", spec.get("offset_cm", 0.0))
    if spec.get("spline") == facing and \
            abs(off) <= (_state.splines.get(facing) or {}).get("width", 0.0) / 2.0:
        return math.degrees(math.atan2(tan[1], tan[0])) % 360.0
    side = spec.get("side", "left")
    perp = (-tan[1], tan[0]) if side == "left" else (tan[1], -tan[0])
    # object sits at pt + perp*off; direction back to the path centre is -perp
    dx, dy = -perp[0], -perp[1]
    return math.degrees(math.atan2(dy, dx))          # bearing: atan2(east, north), N=+X


def _cover_ignore(actor):
    """G48: the actors a `under_cover` ground trace excludes — every placed (non-substrate)
    ueb actor, exactly the set the validator's ground check ignores. So the placer traces
    through a cave roof / covering slab to the SUBSTRATE beneath, and lands on the same
    surface the validator will measure the seated actor against (no more born-on-the-lid)."""
    ignore = list(validatemod._ground_ignore())
    if actor not in ignore:
        ignore.append(actor)
    return ignore


def _place_actor(actor, place, yaw=None, snap_ground=False, facing=None, under_cover=False):
    """Shared placement tail for every spawn (primitive or project asset).

    Order matters: rotate first so the world AABB (and the pivot→centre offset) reflect the
    final footprint, resolve the relational spec to a desired bounds *centre*, correct for a
    non-centred pivot (G4), then optionally drop the actor onto the ground by a downward
    trace. Centred-pivot BasicShapes have a zero delta, so this is behaviour-preserving for
    the M1 primitive path. under_cover (G48): trace past covering geometry to the substrate."""
    if facing is not None:
        yaw = _facing_yaw(place, facing)
    if yaw is not None:
        actor.set_actor_rotation(unreal.Rotator(yaw=yaw, pitch=0.0, roll=0.0), False)
    target = relational.resolve_placement(actor, place)      # desired world bounds centre
    if len(target) == 2:
        # at=[x,y] is the 2D map-point vocabulary (spline points, foliage regions) —
        # z is the ground's to answer, exactly as if {"ground": true} were passed
        snap_ground = True
        target = [target[0], target[1], 0.0]
    if snap_ground:
        ignore = _cover_ignore(actor) if under_cover else actor
        gz = _ue.trace_ground(target[0], target[1], ignore=ignore)
        if gz is not None:
            half_z = _ue.bounds(actor)["size"][2] / 2.0      # sit bounds-min on the ground
            # +GROUND_SEAT (G21): a deliberate hair above the trace — reads as resting,
            # never as coplanar-with-ground, so the placer and the z-fight band can't fight.
            target = [target[0], target[1], gz + half_z + validatemod.GROUND_SEAT]
    delta = _ue.pivot_to_center_delta(actor)                 # centre − location
    actor.set_actor_location(
        unreal.Vector(target[0] - delta[0], target[1] - delta[1], target[2] - delta[2]),
        False, False)
    return target


def _place_or_destroy(actor, place, **kw):
    """Placement can raise (unknown anchor label, malformed spec); a spawned-but-unplaced
    actor must not survive the failure (editor transactions do not roll back a spawn on
    cancel — live-tested). Destroys the actor and returns a legible error instead."""
    try:
        _place_actor(actor, place, **kw)
        return None
    except Exception as e:
        _ue.actor_subsystem().destroy_actor(actor)
        return {"error": f"placement failed — {e}; nothing was added",
                "next": {"reissue": "same add with a fixed place= spec",
                         "anchors": "outliner op=census lists the labels place= can reference"}}


def _apply_tags(actor, tags):
    """G48/G52: apply extra actor tags — the fireable half of the tag-blessing affordance
    (validate op=expect a=<tag> matches by tag membership). Appends only names not already
    present (the reserved ueb tag stays); returns the tags actually added. Tags live on the
    actor, so they survive restart and are the durable class handle the class-declaration
    hint asks for."""
    if not tags:
        return []
    have = {str(t) for t in actor.tags}
    cur, added = list(actor.tags), []
    for t in tags:
        s = str(t).strip()
        if s and s not in have:
            cur.append(unreal.Name(s)); have.add(s); added.append(s)
    if added:
        actor.tags = cur
    return added


def _v_add(p):
    """Spawn a primitive OR a project asset with relational placement.
    Primitive: what, dims:[x,y,z]. Project asset: asset (inventory name or /Game path),
    optional dims override, yaw. Common: label, tags:[...], place:{...}, place may carry
    {"ground":true} (or {"on":"ground"}) to drop onto the terrain by a trace, or
    {"under_cover":true} to seat on the substrate beneath a roof/cave (G48)."""
    label = p.get("label")
    if not label:
        return {"error": "add requires a unique 'label'"}
    place, snap, under_cover = _ground_flag(p.get("place") or {})
    yaw = p.get("yaw")
    facing = p.get("facing")
    tags = p.get("tags")

    if p.get("what") == "player_start":
        # G35 — before the label-unique check: relocate-or-create means re-running against
        # the existing start (same label) is legal, not a collision.
        if p.get("place") is None:
            snap = True                      # a start must stand ON the ground by default
        return _add_player_start(p, label, place, snap, yaw, facing, under_cover, tags)

    if _ue.find_by_label(label) is not None:
        return {"error": f"label '{label}' already exists (labels must be unique)"}

    if p.get("asset"):
        return _add_asset(p, label, place, snap, yaw, facing, under_cover, tags)

    shape = p.get("what", "cube")
    if shape not in _ue.BASIC_SHAPES:
        return {"error": f"unknown shape '{shape}'. known: {sorted(_ue.BASIC_SHAPES)}"}
    dims = p.get("dims", [100, 100, 100])
    with _Txn("add") as txn:
        actor = _ue.spawn_basic_shape(shape, [0, 0, 0])
        actor.set_actor_label(label)
        _ue.set_scale_for_dims(actor, dims)
        err = _place_or_destroy(actor, place, yaw=yaw, snap_ground=snap, facing=facing,
                                under_cover=under_cover)
        if err:
            return err
        applied_tags = _apply_tags(actor, tags)
        _ue.actor_subsystem().set_selected_level_actors([actor])
    op_id = _state.log_op(txn.op_id, "add", f"{shape} '{label}' {dims}cm",
                          f"ueb add {label}")
    out = {"added": label, "shape": shape, "dims": dims, "op": op_id}
    if applied_tags:
        out["tags"] = applied_tags
    return out


def _add_player_start(p, label, place, snap, yaw, facing, under_cover=False, tags=None):
    """G35: "where does the player drop in?" as a first-class placement. RELOCATE-or-create:
    the template level already ships a PlayerStart, and a second one silently wins or loses
    by priority — so an existing start is moved, never shadowed. Seated by the shared
    placement tail (capsule bottom on the traced ground), tagged ueb so scene/feel/view(map)
    see it, and facing/yaw give the spawn direction (bearing = UE yaw)."""
    w = _ue.editor_world()
    existing = list(unreal.GameplayStatics.get_all_actors_of_class(w, unreal.PlayerStart))
    holder = _ue.find_by_label(label)
    if holder is not None and holder not in existing:
        return {"error": f"label '{label}' already exists (labels must be unique)"}
    with _Txn("add") as txn:
        if existing:
            actor = holder if holder in existing else existing[0]
            relocated = True
        else:
            actor = _ue.actor_subsystem().spawn_actor_from_class(
                unreal.PlayerStart, unreal.Vector(0.0, 0.0, 0.0))
            relocated = False
        actor.set_actor_label(label)
        cur_tags = list(actor.tags)          # existing tags (a relocated start keeps its own)
        if unreal.Name(_ue.UEB_TAG) not in cur_tags:
            cur_tags.append(unreal.Name(_ue.UEB_TAG))
            actor.tags = cur_tags
        target = _place_actor(actor, place, yaw=yaw, snap_ground=snap, facing=facing,
                              under_cover=under_cover)
        # The pawn spawns at the actor LOCATION, and the AABB includes editor-only sprite
        # components (~2.6× the capsule) — so the shared bounds-centre/bounds-min seat puts
        # the spawn point half a metre off the resolved point and floats the capsule ~40 cm.
        # Reseat by what actually matters: capsule centred ON the point, bottom at grade.
        cap = actor.get_component_by_class(unreal.CapsuleComponent)
        if cap is not None:
            # A 2D at=[x,y] ground-snaps implicitly inside _place_actor (like ground:true),
            # but that path seats the FULL AABB (incl. the ~256cm arrow billboard) on the
            # ground — floating the capsule ~36cm. So reseat on the capsule whenever the
            # start is grounded: the explicit snap flag OR the implicit 2D-at snap (G55).
            at = (place or {}).get("at")
            grounded = snap or (isinstance(at, (list, tuple)) and len(at) == 2)
            z = actor.get_actor_location().z
            if grounded:
                ig = _cover_ignore(actor) if under_cover else actor
                gz = _ue.trace_ground(target[0], target[1], ignore=ig)
                if gz is not None:
                    z = gz + cap.get_scaled_capsule_half_height() + validatemod.GROUND_SEAT
            target = [target[0], target[1], z]
            actor.set_actor_location(unreal.Vector(*target), False, False)
        _apply_tags(actor, tags)
        _ue.actor_subsystem().set_selected_level_actors([actor])
    rot = actor.get_actor_rotation()
    op_id = _state.log_op(txn.op_id, "add",
                          f"player_start '{label}' at {[round(v) for v in target]}",
                          f"ueb add {label}")
    out = {"added": label, "kind": "player_start", "relocated": relocated,
           "at": [round(v, 1) for v in target],
           "facing_bearing_deg": round(rot.yaw % 360.0, 1), "op": op_id}
    if len(existing) > 1:
        out["warning"] = (f"{len(existing)} PlayerStarts in the level — the engine picks by "
                          f"priority; moved '{actor.get_actor_label()}', the others still "
                          "compete. Delete the extras or relocate them too.")
    return out


def _add_asset(p, label, place, snap, yaw, facing=None, under_cover=False, tags=None):
    """Spawn a project StaticMesh or Blueprint by inventory name / full path (SPEC-01 E2).
    Native scale by default (marketplace dims are placement info, not a resize invite); an
    explicit dims override scales and warns."""
    query = p["asset"]
    path, candidates = asset._resolve_asset_path(query)
    if path is None:
        if not candidates:
            return {"error": f"no asset matches '{query}'"}
        return {"error": f"'{query}' is ambiguous — pick one or use foliage op=paint for "
                         "random variants", "candidates": candidates[:20],
                "candidate_count": len(candidates)}

    is_bp = unreal.EditorAssetLibrary.load_blueprint_class(path) is not None
    if not is_bp:
        # SPEC-07 firing point 1 — placing standalone IS the usage: a breaks-severity
        # pairing (R2: per-instance nodes with no instance data) refuses before spawning.
        refusal, gate_notes = rulesmod.gate(
            [path], "standalone", force=bool(p.get("force")),
            reissue=f"add label={label} asset={query} (same args)")
        if refusal:
            return refusal
    else:
        gate_notes = []
    warn = None
    with _Txn("add") as txn:
        if is_bp:
            actor = _ue.spawn_blueprint(path, [0, 0, 0])
        else:
            actor = _ue.spawn_static_mesh(path, [0, 0, 0])
        actor.set_actor_label(label)
        dims = p.get("dims")
        if dims:                                  # explicit override → scale off native size
            native = _ue.native_size(actor)
            scale = [dims[i] / native[i] if native[i] else 1.0 for i in range(3)]
            cur = actor.get_actor_scale3d()
            actor.set_actor_scale3d(unreal.Vector(cur.x * scale[0], cur.y * scale[1],
                                                  cur.z * scale[2]))
            warn = (f"dims override → scaled {[round(s, 3) for s in scale]}× off native "
                    "size; marketplace meshes are usually best left native")
        err = _place_or_destroy(actor, place, yaw=yaw, snap_ground=snap, facing=facing,
                                under_cover=under_cover)
        if err:
            return err
        applied_tags = _apply_tags(actor, tags)
        _ue.actor_subsystem().set_selected_level_actors([actor])
    b = _ue.bounds(actor)
    op_id = _state.log_op(txn.op_id, "add",
                          f"asset '{label}' <- {path.split('/')[-1]}",
                          f"ueb add {label}")
    out = {"added": label, "asset": path, "kind": "blueprint" if is_bp else "static_mesh",
           "dims_cm": [round(v, 1) for v in b["size"]], "op": op_id}
    if applied_tags:
        out["tags"] = applied_tags
    if warn:
        out["warning"] = warn
    if not is_bp:
        # G39: surface WPO/animation at author time — a mesh whose material moves it
        # (wind, plugin displacement) must say so in the same round-trip that placed it.
        motion = asset.motion_notes([path])
        if motion or gate_notes:
            out["notes"] = motion + gate_notes
    return out


def _v_transform(p):
    """op: move (was nudge — UE's word is Move) | resize | rotate. target: label."""
    op = p.get("op", "move")
    target = p.get("target")
    actor = _ue.find_by_label(target) if target else None
    if actor is None:
        return {"error": f"no actor labelled '{target}'"}
    with _Txn("transform") as txn:
        if op == "move":
            d = p.get("by", [0, 0, 0])  # cm, world axes
            loc = actor.get_actor_location()
            actor.set_actor_location(
                unreal.Vector(loc.x + d[0], loc.y + d[1], loc.z + d[2]), False, False)
        elif op == "resize":
            _ue.set_scale_for_dims(actor, p.get("dims"))
        elif op == "rotate":
            r = p.get("to", [0, 0, 0])  # [yaw, pitch, roll] deg (UE Rotator convention)
            # Rotator positional order is (roll, pitch, yaw) — use kwargs (bugs.md B1).
            actor.set_actor_rotation(
                unreal.Rotator(yaw=r[0], pitch=r[1], roll=r[2]), False)
        else:
            return {"error": f"unknown transform op '{op}'. known: move|resize|rotate"}
        _ue.actor_subsystem().set_selected_level_actors([actor])
    op_id = _state.log_op(txn.op_id, "transform", f"{op} {target}",
                          f"ueb transform {target}")
    return {"transformed": target, "op_kind": op, "op": op_id}


def _v_select(p):
    """op=set (labels:[...]) | clear | user. op=user is SPEC-06 selection-as-deixis: read
    the USER's live selection — "this one" resolved to full entries, a foliage click
    resolved down to the IFA's populated components (mesh/count/stand/motion)."""
    eas = _ue.actor_subsystem()
    op = p.get("op", "set")
    if op == "user":
        return deixis.selection()
    if op == "clear":
        eas.set_selected_level_actors([])
        return {"selected": []}
    if op != "set":
        return {"error": f"unknown select op '{op}'. known: set|clear|user"}
    labels = p.get("labels", [])
    actors = [a for a in (_ue.find_by_label(l) for l in labels) if a]
    eas.set_selected_level_actors(actors)
    out = {"selected": [a.get_actor_label() for a in actors]}
    # G52: tags= applies actor tags to the selected actors — the fireable half of the
    # class-declaration affordance (tag the instances, then validate op=expect a=<tag>).
    tags = p.get("tags")
    if tags and actors:
        added = {}
        for a in actors:
            ad = _apply_tags(a, tags)
            if ad:
                added[a.get_actor_label()] = ad
        if added:
            out["tagged"] = added
            allt = sorted({t for v in added.values() for t in v})
            out["next"] = (f"validate op=expect a={allt[0]} b=<counterpart> "
                           f"check=penetration|ground reason=… — declares the whole "
                           f"tagged class at once")
    return out


def _v_feel(p):
    """Relational perception — describe(actor) / distance_between / gap_between / is_aligned,
    plus render_state (SPEC-03): the on-demand deep-dive behind the block's one-line render
    summary — walks the full gating chain for one actor/population + the fix. Delegates to
    relational.py (spatial math) / render.py (render chain)."""
    op = p.get("op")
    if op == "clearance":
        # G49: interior/enclosure sense — a ray fan reporting floor/ceiling/wall distances
        # per bearing plus sky leaks. Numbers only (vision policy).
        return relational.clearance(p)
    if op == "render_state":
        return rendermod.render_state(p.get("target"))
    # SPEC-03 computed visibility (link 8): framing/occlusion as NUMBERS off the editor
    # viewport camera — never a screenshot. Read-only, like the rest of feel.
    if op == "framing":
        return rendermod.framing(p.get("target"), p.get("fov", rendermod.EDITOR_FOV_DEG))
    if op == "visible":
        return rendermod.visible(p.get("target"), p.get("fov", rendermod.EDITOR_FOV_DEG))
    # SPEC-06 camera-as-deixis: what the USER's viewport points at, as a traced answer.
    if op == "looking_at":
        return deixis.looking_at()
    return relational.feel(p)


def _v_asset(p):
    """Perception over the project's Content — packs | inventory | describe | find |
    whats_new. Read-only (no transaction/history/status). See asset.py."""
    return asset.handle(p)


def _v_terrain(p):
    """Terrain as a heightfield — create | shape | flatten | carve | describe | remove.
    Spatial verb: status block, not undoable via history (see terrain.py / G12)."""
    return terrainmod.handle(p)


def _v_spline(p):
    """Routes as intent — create | surface | describe | remove. Spatial verb. See spline.py."""
    return splinemod.handle(p)


def _v_foliage(p):
    """Populations — paint | describe | reseed | remove. Spatial verb. See foliage.py."""
    return foliagemod.handle(p)


def _v_pcg(p):
    """Procedural placement — generate | regenerate | cleanup | describe | palette.
    Spatial verb (status block, not history-undoable; teardown is op=cleanup). See pcg.py."""
    return pcgmod.handle(p)


def _v_playtest(p):
    """DEBUG drop-in — stand the user inside the level to INSPECT it (SPEC-11). NOT a
    gameplay feature: a throwaway auto-possessed stock mannequin, dropped into Play, removed
    on exit. Adjacent to `play` (which owns runtime PIE control over an already-playable
    level); playtest is the editor-time setup that makes an arbitrary generated scene
    walkable. enter + exit are TWO-CALL (PIE async — the live pawn to tune, and the editor
    avatar to remove, only exist across a tick; mirrors play census). Session-scoped, NOT a
    SPATIAL fixture — no status block, no history. op=enter (default) | exit | describe.
    See playtest.py."""
    return playtestmod.handle(p)


def _v_material(p):
    """Material Instance authoring — instance. Asset-side (no status block). See material.py."""
    return materialmod.handle(p)


def _v_validate(p):
    """The correctness floor as a verb (SPEC-02). Read-only / registry-only — it IS
    perception, so it carries no status block of its own.
      op="run" (targets, verbose): sweep the whole scene (or targets) — the on-demand,
        uncapped tier of the always-on floor. Verdict + one finding per line, each w/ its fix.
      op="run" scope=all|selection|<label> (seconds=20): the SPEC-08 lint sweep — the
        spatial floor + the SPEC-07 rule table + the engine's own validators, one
        severity-ranked findings list, each finding carrying provenance + a fireable next.
      op="expect" (a, b, reason, check=penetration|ground, max_depth): declare a contact
        INTENDED — the only way to quiet a laden finding. z_fight is intent-free (rejected).
      op="forget" (a, b, check): retire a declaration (re-arms the finding).
      op="intended": list the live declared-intent registry."""
    return validatemod.handle(p)


def _v_history(p):
    """op: list | undo | undo_to.
      undo (n=1): "undo that" — issue N raw editor undos on the SHARED transaction stack,
        newest first, regardless of who made the edit. The editor's undo is shared with the
        human on purpose, so this reverses the last thing that happened — an agent op OR a
        human's own mistake ("can you undo that?"). Does NOT touch our 1:1 history counting
        (that's what undo_to is for); this is the blunt, human-facing button.
      undo_to (id): rewind exactly to one of OUR logged ops (count kept 1:1 with the stack).
    """
    op = p.get("op", "list")
    if op == "list":
        return {"history": _state.history}
    if op == "undo":
        n = int(p.get("n", 1))
        _ue.undo(n)
        # Deliberately does NOT touch _state.history: this can reverse a HUMAN edit that was
        # never in our log, and trimming our history then would corrupt undo_to's counting.
        # The shared stack is intended (a human wants "undo that" to just work); undo_to is
        # the precise, history-aware path.
        return {"undone": n, "note": f"issued {n} editor undo(s) on the shared stack "
                                     f"(reverses the last change, agent or human)"}
    if op == "undo_to":
        target = p.get("id")
        ids = [h["id"] for h in _state.history]
        if target not in ids:
            return {"error": f"op '{target}' not in history"}
        idx = ids.index(target)
        to_undo = _state.history[idx + 1:]      # everything AFTER the target
        _ue.undo(len(to_undo))
        _state.mark_undone(len(to_undo))
        return {"undone_to": target, "undone": [h["id"] for h in to_undo]}
    return {"error": f"unknown history op '{op}'"}


def _v_exec(p):
    """Guarded Python/`unreal` phase script execution with `ueb` helpers, single
    transaction / rollback, SPEC-16 blast-radius diff, and scoped validate/render."""
    return runnermod.exec_script(p)


_VERBS = {
    "add": _v_add,
    "transform": _v_transform,
    "select": _v_select,
    "feel": _v_feel,
    "history": _v_history,
    "asset": _v_asset,
    "material": _v_material,
    "foliage": _v_foliage,
    "pcg": _v_pcg,
    "terrain": _v_terrain,
    "spline": _v_spline,
    "outliner": _v_outliner,
    "level": _v_level,
    "play": _v_play,
    "playtest": _v_playtest,
    "validate": _v_validate,
    "exec": _v_exec,
}
