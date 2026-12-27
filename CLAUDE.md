# ue-buttons

An MCP server and Unreal Engine 5.8 in-editor Python runtime built around **phased Python/`unreal` authoring (`exec`)**, backed by whole-outliner SPEC-16 blast-radius diffing, transactional undo/rollback, forced spatial/render/Blueprint correctness gates (`validate`), tactile calipers (`feel`), live selection + 9-point flush snapping (`scene`), PIE runtime truth (`play`), and a shared-canvas external-mutation interlock (`history`).

Start with `README.md`; read `GUIDANCE_FOR_LLMS.md` before building. Design philosophy lives in `project-vision.md`; open worklists live in `bugs.md` and `gaps.md`.

## The Prime Directive

**Optimize for one thing: the MCP server being pragmatic, correct, useful, and trustworthy.**

- **No shortcuts, no silent workarounds.** A limitation has two honest exits: solve it correctly, or disclose it plainly in the tool output.
- **Derive, don't divine.** Never fabricate coordinates from intuition when you can measure bounds, traces, or live selection.
- **Verify against truth, not expectations.** Non-transactional operations (DynamicMesh, foliage instances, saved assets) cannot be undone by `TRANSACTION UNDO` — disclose survivors honestly. Editor state can disagree with PIE — verify with `play op=census` / `play op=lint`.

## Sister project: blender-buttons

`~/workspace/blender-buttons` (github.com/rafritts/blender-buttons) is the origin and reference implementation — same author, same 2.0 phased-Python architecture, same partnership model.

- Conventions deliberately follow each engine: Blender is meters, front = `−Y`; UE is centimeters, front = `+X`, right = `+Y`, up = `+Z`, rotation `[yaw, pitch, roll]` degrees.
- Deploy runtime edits into the live UE project via `./scripts/sync-runtime.sh` (auto-detects the open UE project over Remote Control `:30010`, or override with `UE_PROJECT_DIR`).
