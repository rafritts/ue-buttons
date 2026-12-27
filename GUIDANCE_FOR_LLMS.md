# Guidance for LLMs — ue-buttons

Battle-tested workflow and UE 5.8/5.9 gotchas for driving Unreal Engine via `ue-buttons` (5 focused tools: `exec`, `validate`, `play`, `history`, `level`).

## Core Loop: Guarded Python Authoring (`exec`) + Verification (`validate` & `play`)

1. **Orient first (`level op=status`, read-only `exec`):**
   - Check the open project, map, PIE state, and `runtime=synced` hash with `level op=status`.
   - Use a quick read-only `exec` with `ueb.actors()`, `ueb.bounds()`, and `ueb.assets()` to inspect existing actors/content (`+0 −0 ~0`, zero history noise).
2. **Author in focused, transactional phases via `exec`:**
   - Pass `code=` (inline) or `path=` (a `.py` phase script) plus a short `label=`.
   - Every `exec` runs inside **one editor transaction** (`ueb:<id> exec <label>`), brackets with a whole-outliner diff, and runs scoped `validate` + `render` on mutated actors.
   - Use `dry_run=True` to preview diffs and validation before committing; `strict=True` to auto-rollback on spatial failures.
3. **Respect the external-mutation interlock (`history`):**
   - If the human edits actors in UE between calls, `exec` refuses with the exact diff.
   - Inspect with `history op=changes`, then call `history op=acknowledge` to resume.
4. **Verify statically and in PIE (`validate` + `play`):**
   - `validate op=run` checks hard-surface spatial floor (`ground`, `solid_bounds` `penetration`, intent-free `z_fight`; supports globs `WH_*` and `tag:<name>`). Tag organic terrain/foliage containers `substrate` so AABB overlap checks don't false-flag slopes/trees.
   - `validate op=expect` declares intentional `penetration` or `ground` contacts with a falsifiable `reason` (`z_fight` is never suppressible).
   - `validate op=lint` runs spatial floor + render/material health + static Blueprint compile scan.
   - Run `play op=census` (editor-vs-PIE check) and `play op=lint checks=["logs", "physics", "budget"]` (Output Log tail, Chaos rigid-body settle/mass/fall-through audit, frame budget with bg-throttle detection).

## `ueb` Helper Namespace Inside `exec`

All coordinates and dimensions are **centimeters** (`+X` forward/north, `+Y` right/east, `+Z` up, rotations `[yaw, pitch, roll]` degrees):

- **Lookup & state:** `ueb.actor(label)`, `ueb.actors(filter=None)`, `ueb.selection()`, `ueb.tag(actor, *tags)`, `ueb.modify(actor, *comps)`, `ueb.assets(query="", kind="any", root="/Game")`
- **Bounds & placement:** `ueb.bounds(actor)`, `ueb.solid_bounds(actor)`, `ueb.trace(start, end, ignore)`, `ueb.trace_ground(x, y, ignore)`, `ueb.rest_on(actor, target=None, z=None, offset=None)`, `ueb.snap_flush(actor, direction, max_dist=1000, offset=None, grid=3)`
- **Spawning, materials, physics & USD:** `ueb.spawn_asset(query, label, location=(0,0,0), yaw=0, ground=False, tags=None)`, `ueb.spawn_light(kind, label, location, intensity=None, units="candelas", ...)`, `ueb.material_instance(parent, name, textures=None, scalars=None, vectors=None, folder="/Game/UEB_Materials")`, `ueb.set_material(actor, material_query, slot=0)`, `ueb.set_physics(actor, simulate=True, mass_kg=None, ...)`, `ueb.import_usd(usd_path, destination_root="/Game/SimReady", ...)`
- **Blueprints (UE 5.9 `BlueprintDslToolset`):** `ueb.compile_bp(bp_path)`, `ueb.read_bp_dsl(bp_path, graph="EventGraph")`, `ueb.write_bp_dsl(bp_path, dsl, graph="EventGraph")`, `ueb.edit_bp_dsl(bp_path, edits, revision, graph="EventGraph")`, `ueb.find_bp_nodes(bp_path, query)`
- **Verification:** `ueb.validate(targets=None, verbose=False)`, `ueb.expect(a, b, reason, check="penetration", max_depth=None)`

## Hard-Won UE 5.8/5.9 Gotchas

- **No `numpy` in UE's embedded Python** — use stdlib `math` / pure Python.
- **Never run console `MAP CHECK` over Remote Control** — hard crashes the editor.
- **Light units (`LightUnits.CANDELAS`):** Local lights default to candelas in UE 5.9 (not lumens). Against a ~6 lux sun, indoor fixtures belong around **15–65 cd** (`ueb.spawn_light` defaults to `40.0` cd for local lights and `6.0` lux for directional lights).
- **Chaos physics cooking on USD meshes:** Direct `body_setup.collision_trace_flag` writes skip C++ physics cooking (leaving 1 kg fallback bodies that fall through floors). Always use `ueb.set_physics()` or `StaticMeshEditorSubsystem.set_collision_complexity(sm, CTF_USE_DEFAULT)`.
- **Undo limits & `ueb.modify(actor)`:** Call `ueb.modify(actor)` before raw `unreal` transform/property mutations on existing actors so UE records undo state. DynamicMesh geometry, HISM/foliage instances, and saved disk assets cannot be undone — inspect `rollback_survivors`.
- **PIE is asynchronous & blocks editor writes:** `play op=census` and `play op=lint` are two-call (call 1 starts Play; call 2 collects and stops Play). Editor tools refuse during PIE; call `play op=stop` first.
- **No vision:** do not look for or request screenshots. Verify numerically with `validate` and `play`, and let the human judge visuals in the viewport or Play.
