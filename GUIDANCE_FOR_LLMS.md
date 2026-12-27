# Guidance for LLMs — ue-buttons 2.0

Battle-tested workflow and UE 5.8 gotchas for driving Unreal Engine via `ue-buttons` 2.0.

## Core Loop: Phased Python Authoring (`exec`) + Forced Verification (`validate`)

1. **Orient first (`level op=status`, `scene op=tree`, `scene op=assets`):**
   - Check the open project, map, and existing actors before touching anything.
   - `validate`, `feel`, and `scene` see **all non-scaffolding level actors** (including template maps like the FPS Template — not just `ueb`-tagged actors).
2. **Author in focused, transactional phases via `exec`:**
   - Pass `code=` (inline) or `path=` (a `.py` phase script) plus a short `label=`.
   - Every `exec` runs inside **one editor transaction** (`ueb:<id> exec <label>`), brackets with a **SPEC-16 whole-outliner diff**, and runs scoped `validate` + `render` on every added/changed actor.
   - Use `dry_run=True` to preview the diff and validation before committing.
   - Use `strict=True` to auto-rollback if scoped spatial validation fails.
   - Pure read-only scripts produce `+0 −0 ~0` and do not push to `history`.
3. **Respect the external-mutation interlock (`history`):**
   - If the human moves, deletes, or edits actors in the UE editor between calls, `exec` and `scene op=snap` refuse with the exact diff.
   - Inspect with `history op=changes` (or `scene op=selection` — always lock-exempt), then call `history op=acknowledge` to resume.
4. **Verify statically and at runtime (`validate` + `play`):**
   - `validate op=run` checks spatial floor (`ground`, `penetration`, intent-free `z_fight`).
   - `validate op=expect` declares intentional `penetration` or `ground` contacts with a falsifiable `reason` (bidirectional tripwires; `z_fight` is never suppressible).
   - `validate op=lint` runs the full sweep: spatial floor + render gating/default materials + SPEC-07 WPO/per-instance rules + static Blueprint compile-error pre-scan + `EditorValidatorSubsystem`.
   - Before handing a playable level to the human, run `play op=census` (two-call editor-vs-PIE truth check) and `play op=lint` (logs + frame budget), or drop the human in with `play op=playtest_enter`.

## `ueb` Helper Namespace Inside `exec`

All coordinates and dimensions are **centimeters** (`+X` forward/north, `+Y` right/east, `+Z` up, rotations `[yaw, pitch, roll]` degrees):

- **Lookup & deixis:** `ueb.actor(label)`, `ueb.actors(filter=None)`, `ueb.tag(actor, *tags)`, `ueb.inspect(actor)`, `ueb.selection()` (includes 6-way cardinal surface gaps), `ueb.looking_at()`
- **Bounds & placement:** `ueb.bounds(actor)` (`{center, size, min, max}`), `ueb.trace(start, end, ignore)`, `ueb.trace_ground(x, y, ignore)`, `ueb.rest_on(actor, target=None, z=None, offset=None)` (indoor-safe, base-pivot-safe), `ueb.snap_flush(actor, direction, max_dist=1000, offset=None, grid=3)` (9-point proud-trim raycast), `ueb.attach_socket(child, parent, socket_name, snap=True)`
- **Spawning & materials:** `ueb.spawn_asset(query, label, location=(0,0,0), yaw=0, ground=False, tags=None)`, `ueb.spawn_light(kind, label, location, intensity=1000, color=(1,1,1), rotation=(0,0,0), attenuation_radius=None, temperature=None, tags=None)`, `ueb.spawn_decal(material_query, label, location, size=(200,200,100), rotation=(0,-90,0), sort_order=0, tags=None)`, `ueb.material_instance(parent, name, textures=None, scalars=None, folder="/Game/UEB_Materials")`, `ueb.set_material(actor, material_query, slot=0)`
- **Blueprints (UE 5.8 EditorToolset):** `ueb.compile_bp(bp_path)`, `ueb.read_bp_dsl(bp_path, graph_name="EventGraph")`, `ueb.write_bp_dsl(bp_path, dsl, graph_name="EventGraph")`
- **Senses & verification:** `ueb.feel(op, **kwargs)`, `ueb.validate(targets, verbose)`, `ueb.expect(a, b, reason, check="penetration", max_depth=None)`, `ueb.assets(query, kind="any")`

## Hard-Won UE 5.8 Gotchas

- **No `numpy` in UE's embedded Python** — use stdlib `math` / pure Python.
- **Never run console `MAP CHECK` over Remote Control** — hard crashes the editor.
- **Non-transactional undo limits & `ueb.modify(actor)`:** `TRANSACTION UNDO` cleanly reverts normal actor spawns, deletes, and edits made through `ueb.*` helpers (`rest_on`, `snap_flush`, `set_material`, `attach_socket`, `tag`). When making **raw** `unreal` transform/property mutations on existing actors inside `exec`, call `ueb.modify(actor)` first so UE records the pre-edit state in its undo buffer. DynamicMesh geometry edits, foliage instances, and saved disk assets cannot be undone — always check `rollback_survivors`.
- **PIE is asynchronous & blocks editor writes:** `play op=census`, `play op=lint`, and `play op=playtest_enter`/`playtest_exit` are two-call (call 1 starts/stops Play; call 2 ~2 s later collects/finishes). Editor tools refuse during PIE; call `play op=stop` first.
- **Real Landscape sculpting hazard:** raw heightmap import with a degenerate all-floor RenderTarget causes a GPU TDR crash, and `get_actor_bounds` is an AABB (cannot verify interior terrain shape — use ground traces). Let the human hand-sculpt real Landscapes when visual fidelity matters.
- **No vision:** do not look for or request screenshots. Measure numerically with `feel` and `validate`, and let the human judge visuals from the viewport or `play op=playtest_enter`.
