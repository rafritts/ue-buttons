# ue-buttons

A lean **5-tool** MCP server and Unreal Engine 5.8/5.9 in-editor Python runtime built around **guarded Python/`unreal` authoring (`exec`)**, backed by whole-outliner blast-radius diffing, transactional undo/rollback, spatial/render correctness gates (`validate`), PIE runtime truth (`play`), a shared-canvas external-mutation interlock (`history`), and dirty-guarded level management (`level`).

Start with `README.md`; read `GUIDANCE_FOR_LLMS.md` before building. Design philosophy lives in `project-vision.md`; open worklists live in `bugs.md` and `gaps.md`.

## The Prime Directive

**Optimize for one thing: the MCP server being pragmatic, correct, useful, and trustworthy.**

- **No shortcuts, no silent workarounds.** A limitation has two honest exits: solve it correctly, or disclose it plainly in the tool output.
- **Derive, don't divine.** Never fabricate coordinates from intuition when you can measure bounds, traces, or live selection.
- **Verify against truth, not expectations.** Non-transactional operations (DynamicMesh, HISM/foliage instances, saved assets) cannot be undone by `TRANSACTION UNDO` — disclose survivors honestly. Editor state can disagree with PIE — verify with `play op=census` and `play op=lint`.

## Sister project: blender-buttons

`~/workspace/blender-buttons` (github.com/rafritts/blender-buttons) is the origin and reference implementation — same author, same phased-Python architecture, same partnership model.

- Conventions follow each engine: Blender is meters, front = `−Y`; UE is centimeters, front = `+X`, right = `+Y`, up = `+Z`, rotation `[yaw, pitch, roll]` degrees.
- Deploy runtime edits into the live UE project via `./scripts/sync-runtime.sh` (auto-detects the open UE project over Remote Control `:30010`, or override with `UE_PROJECT_DIR`).
