"""`play op=lint` — SPEC-09 runtime lint: PIE-based checks for defects that are invisible
statically and only exist while the game runs (ensures on BeginPlay, over-budget frames,
ground that doesn't hold under the pawn).

TWO-CALL, exactly like `play op=census` — and for two compounding reasons:
  1. PIE spin-up is asynchronous (the game world does not exist in the dispatch that
     requests Play), and
  2. per-frame sampling REQUIRES the game thread to tick freely between start and read,
     which a single blocking dispatch cannot allow (Python holds the game thread).
So call 1 (editor) runs the STATIC pre-scan, starts Play, and arms the sampler; call 2
(in PIE — `play` is B8-exempt) reads the samplers, ends Play, and returns findings.

The pre-scan is not optional politeness: requesting Play with a compile-broken Blueprint
throws a BLOCKING modal ("Blueprint Asset Compilation Error") that hangs the RC bridge on
the game thread until a human clicks it — the two-call pattern would deadlock on call 2.
So a defect that can be seen statically is caught statically here, before Play is ever
requested; PIE is the last resort, never the first reach (SPEC-09 design refresh).

Findings mirror SPEC-08: each carries severity + provenance + a ready-to-fire `next`
(HATEOAS). Build order: logs (this file) → budget (this file) → traverse (next increment).
"""
import os
import time

import unreal

from . import _state
from . import _ue

_KNOWN_CHECKS = ("logs", "budget", "physics", "traverse")
_DEFAULT_CHECKS = ["logs"]
_SECONDS_DEFAULT = 10.0
_SECONDS_CAP = 15.0            # G30: v1 keeps every run inside one HTTP dispatch's budget

# We drive UE from Python and do NOT author Blueprints, so the only Blueprints under our
# own content roots are throwaway/WIP spikes — exactly the ones that break and deadlock
# PIE. Marketplace/engine packs ship pre-compiled and are assumed clean; scanning all ~333
# project Blueprints would be slow and would surface their pre-existing warnings as noise.
_AUTHORED_ROOTS = ("UEB", "Maps")

# Log lines the runtime tail treats as findings, most severe first. UE writes
# "LogFoo: Error: msg" / "LogFoo: Warning: msg"; ensures surface as an explicit phrase.
_LOG_ERROR_MARKERS = (": Error:", "Ensure condition failed", "Fatal error", "LogBlueprintUserMessages: Error")
_LOG_WARN_MARKERS = (": Warning:",)
_LOG_TAIL_SAMPLE = 12          # cap sampled lines per severity so a finding stays legible


# ── entry (routed from verbs._v_play when op=lint) ────────────────────────────────────
def run(p):
    les = unreal.get_editor_subsystem(unreal.LevelEditorSubsystem)
    if les.is_in_play_in_editor():
        return _collect(p, les)
    return _start(p, les)


# ── call 1 (editor): pre-scan, arm samplers, begin Play ───────────────────────────────
def _start(p, les):
    checks, unknown = _resolve_checks(p)
    if unknown:
        return {"error": f"unknown lint check(s) {unknown}. known: {list(_KNOWN_CHECKS)}"}

    # STATIC pre-scan — always, regardless of requested checks: it guards the bridge from
    # the compile-error modal deadlock, so it must run before begin_play unconditionally.
    broken = _scan_broken_blueprints()
    if broken:
        return {"lint": "blocked",
                "verdict": "COMPILE ERRORS would block Play with a modal — refusing to "
                           "start PIE (it would hang the bridge until a human clicks it)",
                "findings": broken,
                "next": "fix or delete the compile-broken Blueprint(s) above, then re-run "
                        "play op=lint"}

    if "traverse" in checks:
        # traverse needs a route= spline and the game-world trace-walk (next increment).
        return {"error": "the 'traverse' check is not built yet (SPEC-09 in build: "
                         "logs + budget are live, traverse is the next increment). "
                         "Run play op=lint checks=[logs,budget] for now."}

    seconds = min(float(p.get("seconds") or _SECONDS_DEFAULT), _SECONDS_CAP)
    log_path, log_offset = _log_cursor()
    run_rec = {"checks": checks, "seconds": seconds,
               "budget_ms": p.get("budget_ms"),
               "log_path": log_path, "log_offset": log_offset,
               "started": time.time()}

    if "budget" in checks:
        _arm_sampler()
    if "physics" in checks:
        run_rec["physics_snap"] = _snapshot_physics_actors()

    _state.lint_run = run_rec
    les.editor_request_begin_play()
    return {"lint": "sampling", "checks": checks,
            "note": f"PIE is running the lint window — call play op=lint AGAIN in ~{int(seconds)}s; "
                    "that call reads the samplers, ends Play, and returns findings",
            "pre_scan": "clean (no compile-broken authored Blueprints)"}


# ── call 2 (in PIE): read samplers, end Play, return findings ─────────────────────────
def _collect(p, les):
    run_rec = getattr(_state, "lint_run", None)
    if run_rec is None:
        # Play was started outside op=lint — end it and reset rather than read stale state.
        _disarm_sampler()
        les.editor_request_end_play()
        return {"error": "no lint run in progress — Play was started outside op=lint. "
                         "Play is being stopped; re-issue play op=lint."}

    elapsed = round(time.time() - run_rec["started"], 1)
    findings = []
    physics_checked = None
    if "logs" in run_rec["checks"]:
        findings += _log_tail_findings(run_rec)
    if "budget" in run_rec["checks"]:
        findings += _budget_findings(run_rec)
    if "physics" in run_rec["checks"]:
        phys_f, physics_checked = _physics_findings(run_rec)
        findings += phys_f

    # teardown — ALWAYS, even if a check raised (B8: every run ends with Play stopped)
    _disarm_sampler()
    les.editor_request_end_play()
    _state.lint_run = None

    for i, f in enumerate(findings, 1):
        f["n"] = i
    phys_note = f" ({physics_checked} physics bodies settled)" if physics_checked is not None and not findings else ""
    out = {"lint": "done", "checks": run_rec["checks"],
           "window_seconds": elapsed,
           "passed": not findings,
           "findings": findings,
           "verdict": (f"clean — nothing surfaced in the PIE window{phys_note}"
                       if not findings else
                       f"{len(findings)} runtime finding(s) in a {elapsed}s window")}
    if physics_checked is not None:
        out["physics_checked"] = physics_checked
    return out


# ── static pre-scan: compile-broken authored Blueprints ───────────────────────────────
def _pkg_has_file(pn):
    """True iff the package's .uasset actually exists on disk. A file-less asset is a
    session phantom (deleted on disk but still loaded/registered in memory) — it can never
    be a persistent play-blocking Blueprint, so the pre-scan must skip it or it reports a
    zombie that a restart would clear."""
    if not pn.startswith("/Game/"):
        return True   # engine/plugin content — assume real; not our authored scope anyway
    content = unreal.Paths.convert_relative_path_to_full(unreal.Paths.project_content_dir())
    return os.path.exists(os.path.join(content, pn[len("/Game/"):] + ".uasset"))


def _authored_blueprint_pkgs():
    ar = unreal.AssetRegistryHelpers.get_asset_registry()
    out = []
    for a in ar.get_assets_by_class(
            unreal.TopLevelAssetPath("/Script/Engine", "Blueprint"), True):
        pn = str(a.package_name)
        parts = pn.split("/")
        if len(parts) > 2 and any(parts[2].startswith(r) or parts[2] == r
                                  for r in _AUTHORED_ROOTS) and _pkg_has_file(pn):
            out.append(pn)
    return out


def _scan_broken_blueprints():
    """Compile each authored Blueprint and flag BS_ERROR. Compiling is how UE decides at
    Play time, so this is the faithful check; it does not dirty the package (verified).
    Near-free in practice — we author ~zero Blueprints, so this set is tiny."""
    findings = []
    for pn in _authored_blueprint_pkgs():
        try:
            bp = unreal.load_asset(pn)
            if not isinstance(bp, unreal.Blueprint):
                continue
            unreal.BlueprintEditorLibrary.compile_blueprint(bp)
            if bp.get_editor_property("status") == unreal.BlueprintStatus.BS_ERROR:
                findings.append({
                    "check": "logs", "severity": "error",
                    "summary": f"Blueprint has unresolved compile errors: {pn}",
                    "provenance": "static compile pre-scan (BlueprintStatus.BS_ERROR)",
                    "next": f"open {pn} to fix the errors, or asset op=delete it if throwaway"})
        except Exception as e:
            findings.append({
                "check": "logs", "severity": "warning",
                "summary": f"could not compile-check Blueprint {pn}: {type(e).__name__}",
                "provenance": "static compile pre-scan (exception)",
                "next": f"open {pn} in the editor to inspect it"})
    return findings


# ── logs: runtime Output Log tail over the PIE window ─────────────────────────────────
def _active_log_path():
    """The log file the running editor is writing to = newest-mtime real .log (backups and
    the cef browser log excluded). Chosen over an in-process sink because a file read is
    certain to work with no engine-callback plumbing."""
    log_dir = unreal.Paths.convert_relative_path_to_full(unreal.Paths.project_log_dir())
    if not os.path.isdir(log_dir):
        return None
    best, best_mtime = None, -1.0
    for name in os.listdir(log_dir):
        if not name.endswith(".log") or "-backup-" in name or name.startswith("cef"):
            continue
        path = os.path.join(log_dir, name)
        try:
            m = os.path.getmtime(path)
        except OSError:
            continue
        if m > best_mtime:
            best, best_mtime = path, m
    return best


def _log_cursor():
    """Byte offset at begin_play — call 2 reads the tail from here, so only the run
    window's lines are scanned."""
    path = _active_log_path()
    if not path:
        return None, 0
    try:
        return path, os.path.getsize(path)
    except OSError:
        return path, 0


def _log_tail_findings(run_rec):
    path = run_rec.get("log_path")
    if not path or not os.path.exists(path):
        return [{"check": "logs", "severity": "warning",
                 "summary": "could not locate the active Output Log file",
                 "provenance": "log-tail (no active .log resolved)",
                 "next": "re-run; if it persists the log dir path may have changed"}]
    try:
        with open(path, "rb") as f:
            f.seek(run_rec.get("log_offset", 0))
            tail = f.read().decode("utf-8", "ignore")
    except OSError as e:
        return [{"check": "logs", "severity": "warning",
                 "summary": f"could not read the Output Log tail: {type(e).__name__}",
                 "provenance": "log-tail (read error)", "next": "re-run play op=lint"}]

    errors, warnings = [], []
    for line in tail.splitlines():
        if any(m in line for m in _LOG_ERROR_MARKERS):
            errors.append(line.strip())
        elif any(m in line for m in _LOG_WARN_MARKERS):
            warnings.append(line.strip())

    findings = []
    if errors:
        findings.append({
            "check": "logs", "severity": "error",
            "summary": f"{len(errors)} error/ensure line(s) in the PIE run window",
            "provenance": f"Output Log tail ({os.path.basename(path)}, run window)",
            "sample": errors[:_LOG_TAIL_SAMPLE],
            "next": "read the sampled lines; each names its LogCategory + message to chase"})
    if warnings:
        findings.append({
            "check": "logs", "severity": "warning",
            "summary": f"{len(warnings)} warning line(s) in the PIE run window",
            "provenance": f"Output Log tail ({os.path.basename(path)}, run window)",
            "sample": warnings[:_LOG_TAIL_SAMPLE],
            "next": "triage the sampled warnings; most are benign engine chatter"})
    return findings


# ── budget: per-frame time sampling via the slate post-tick callback ──────────────────
def _arm_sampler():
    _state.lint_frames = []

    def _tick(delta_seconds):
        try:
            _state.lint_frames.append(float(delta_seconds))
        except Exception:
            pass

    try:
        _state.lint_sampler = unreal.register_slate_post_tick_callback(_tick)
    except Exception:
        _state.lint_sampler = None


def _disarm_sampler():
    h = getattr(_state, "lint_sampler", None)
    if h is not None:
        try:
            unreal.unregister_slate_post_tick_callback(h)
        except Exception:
            pass
    _state.lint_sampler = None


def _budget_findings(run_rec):
    frames = list(getattr(_state, "lint_frames", []))
    if len(frames) < 5:
        return [{"check": "budget", "severity": "warning",
                 "summary": f"too few frames sampled ({len(frames)}) to judge frame time",
                 "provenance": "slate post-tick sampler",
                 "next": "re-run with a longer seconds= so the sampler collects more frames"}]
    ms = sorted(f * 1000.0 for f in frames)
    mean = sum(ms) / len(ms)
    p10 = ms[min(len(ms) - 1, int(round(0.10 * (len(ms) - 1))))]
    median = ms[len(ms) // 2]
    p95 = ms[min(len(ms) - 1, int(round(0.95 * (len(ms) - 1))))]
    budget = run_rec.get("budget_ms")
    stats = {"frames": len(ms), "mean_ms": round(mean, 2),
             "p95_ms": round(p95, 2), "max_ms": round(ms[-1], 2)}
    # Detect UE's unfocused background viewport throttle (flat ~8 fps = 125ms or ~3 fps = 333ms).
    spread = p95 - p10
    bg_throttled = (
        spread <= 12.0
        and ((118.0 <= median <= 135.0 and 118.0 <= p95 <= 135.0)
             or (315.0 <= median <= 350.0 and 315.0 <= p95 <= 350.0))
    )
    if bg_throttled:
        fps = round(1000.0 / max(median, 1.0), 1)
        stats["background_throttled"] = True
        return [{"check": "budget", "severity": "warning",
                 "summary": f"UE editor appears unfocused (flat {stats['p95_ms']}ms ≈ {fps} fps "
                            "background throttle, UseLessCPUInBackground) — frame budget inconclusive",
                 "provenance": "slate post-tick sampler (PIE window)",
                 "stats": stats,
                 "next": "focus the UE viewport (or disable UseLessCPUInBackground) and re-run budget check"}]
    if budget is None:
        # No declared budget → report the distribution, don't judge (not a finding).
        return [{"check": "budget", "severity": "info",
                 "summary": f"frame time over {len(ms)} frames: mean {stats['mean_ms']}ms, "
                            f"p95 {stats['p95_ms']}ms, max {stats['max_ms']}ms",
                 "provenance": "slate post-tick sampler (PIE window)",
                 "stats": stats,
                 "next": "pass budget_ms= (e.g. 16.6 for 60fps) to turn this into a pass/fail check"}]
    if p95 > float(budget):
        return [{"check": "budget", "severity": "error",
                 "summary": f"over budget: p95 frame time {stats['p95_ms']}ms exceeds "
                            f"the {budget}ms budget (mean {stats['mean_ms']}ms, max {stats['max_ms']}ms)",
                 "provenance": "slate post-tick sampler (PIE window)",
                 "stats": stats,
                 "next": "profile the level near the pawn; reduce instance density or draw calls"}]
    return []


# ── physics: Chaos rigid-body settle, fall-through, and uncooked-collision audit ──────
def _snapshot_physics_actors():
    """Capture editor transforms + expected mass overrides for all physics-simulating actors."""
    snap = {}
    for a in _ue.all_actors():
        try:
            comp = a.get_component_by_class(unreal.StaticMeshComponent)
            if comp is None:
                comp = a.get_component_by_class(unreal.PrimitiveComponent)
            if comp is None or not comp.is_simulating_physics():
                continue
            loc = a.get_actor_location()
            rot = a.get_actor_rotation()
            ov_mass = None
            try:
                bi = comp.get_editor_property("body_instance")
                if bi is not None and bi.get_editor_property("override_mass"):
                    ov_mass = float(bi.get_editor_property("mass_in_kg_override"))
            except Exception:
                pass
            snap[a.get_actor_label()] = {
                "loc": [float(loc.x), float(loc.y), float(loc.z)],
                "rot": [float(rot.pitch), float(rot.roll), float(rot.yaw)],
                "override_mass": ov_mass,
            }
        except Exception:
            continue
    return snap


def _physics_findings(run_rec):
    """Compare PIE physics actors against pre-PIE editor transforms after the settle window."""
    snap = run_rec.get("physics_snap") or {}
    if not snap:
        return [], 0
    try:
        ues = unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem)
        gw = ues.get_game_world()
    except Exception:
        gw = None
    if gw is None:
        return [{"check": "physics", "severity": "warning",
                 "summary": "could not resolve PIE game world for physics check",
                 "provenance": "PIE Chaos settle audit",
                 "next": "re-run play op=lint checks=['physics']"}], 0

    uncooked, fell, unsettled = [], [], []
    checked = 0
    for pa in unreal.GameplayStatics.get_all_actors_of_class(gw, unreal.Actor):
        lbl = pa.get_actor_label()
        ref = snap.get(lbl)
        if ref is None:
            continue
        comp = pa.get_component_by_class(unreal.StaticMeshComponent)
        if comp is None:
            comp = pa.get_component_by_class(unreal.PrimitiveComponent)
        if comp is None:
            continue
        checked += 1
        sim = bool(comp.is_simulating_physics())
        pl = pa.get_actor_location()
        pr = pa.get_actor_rotation()
        ex, ey, ez = ref["loc"]
        ep, er, _eyaw = ref["rot"]
        dxy = ((pl.x - ex) ** 2 + (pl.y - ey) ** 2) ** 0.5
        dz = pl.z - ez
        dtilt = max(abs(pr.pitch - ep), abs(pr.roll - er))
        mass = float(comp.get_mass()) if sim else 0.0
        vel = float(comp.get_physics_linear_velocity().length()) if sim else 0.0
        ov = ref.get("override_mass")

        desc = f"{lbl}: mass={mass:.1f}kg dxy={dxy:.1f}cm dz={dz:+.1f}cm tilt={dtilt:.1f}deg vel={vel:.1f}"
        if (not sim) or (ov is not None and abs(ov - 1.0) > 0.25 and abs(mass - 1.0) < 0.05):
            uncooked.append(desc + (f" (expected {ov:.1f}kg)" if ov is not None else " (not simulating)"))
        elif dz < -5.0 or dxy > 5.0:
            fell.append(desc)
        elif dtilt > 5.0 or abs(dz) > 2.5 or dxy > 2.5 or vel > 5.0:
            unsettled.append(desc)

    findings = []
    if uncooked:
        findings.append({
            "check": "physics", "severity": "error",
            "summary": f"{len(uncooked)}/{checked} physics body(ies) have uncooked collision or disabled simulation (fallback 1 kg mass)",
            "provenance": "PIE Chaos settle audit",
            "sample": uncooked[:_LOG_TAIL_SAMPLE],
            "next": "rebuild mesh collision via StaticMeshEditorSubsystem.set_collision_complexity(sm, CTF_USE_DEFAULT) or ueb.set_physics()",
        })
    if fell:
        findings.append({
            "check": "physics", "severity": "error",
            "summary": f"{len(fell)}/{checked} physics body(ies) fell through support or shifted >5cm on spawn",
            "provenance": "PIE Chaos settle audit",
            "sample": fell[:_LOG_TAIL_SAMPLE],
            "next": "check mesh simple/convex collision bounds and initial clearance above support",
        })
    if unsettled:
        findings.append({
            "check": "physics", "severity": "warning",
            "summary": f"{len(unsettled)}/{checked} physics body(ies) tilted (>5deg) or remained unsettled after spawn",
            "provenance": "PIE Chaos settle audit",
            "sample": unsettled[:_LOG_TAIL_SAMPLE],
            "next": "use flat BOX simple collision or lower body_instance.com_nudge for tall/narrow props",
        })
    return findings, checked


# ── shared ────────────────────────────────────────────────────────────────────────────
def _resolve_checks(p):
    raw = p.get("checks")
    if not raw:
        return list(_DEFAULT_CHECKS), []
    if isinstance(raw, str):
        raw = [raw]
    unknown = [c for c in raw if c not in _KNOWN_CHECKS]
    return [c for c in raw if c in _KNOWN_CHECKS], unknown
