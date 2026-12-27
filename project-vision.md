# Project Vision — ue-buttons

Frontier models can author clean `unreal.*` Python, place modular assets, configure lights and decals, author Material instances, and drive UE 5.8's `EditorToolset` Blueprint DSL directly in Python. What breaks in practice is not authoring syntax — it is working **blind and unguarded**: floating or buried actors, silent side-effects across the outliner, broken materials, editor-vs-PIE divergence, uncompiled Blueprints, and undo desyncs on a shared human/agent canvas.

**ue-buttons 2.0** follows the redesign of its sister project (`blender-buttons` 2.0): it drops menu-wrapping authoring verbs and fragile shadow registries in favor of a small, high-trust **7-tool** phased Python/`unreal` harness over Remote Control.

## The Four Pillars

1. **Phased, transactional authoring (`exec`):**
   Every authoring step runs as a Python/`unreal` phase (`code=` or `path=`) with `__name__ == "__main__"`, ergonomic `ueb.*` helpers (cm, `+X` forward, `+Y` right, `+Z` up), stdout capture, exact SPEC-16 whole-outliner blast-radius diffing (`+added −removed ~changed`, OPPENHEIMER flags), one editor transaction, automatic rollback on error / `dry_run=True` / `strict=True` (with honest `rollback_survivors` disclosure for non-transactional edits), and automatic baseline sync.

2. **Forced correctness & UE quality gates (`validate`):**
   Operates across **all non-scaffolding level actors** (existing templates and project maps included, not just `ueb`-tagged props). Automatically checks indoor-safe ground support, AABB penetrations, and intent-free z-fighting on every phase. Intentional contacts use positive, falsifiable, bidirectional `expect` tripwires instead of blind ignores. `validate op=lint` sweeps spatial floor + render gating + default/empty materials + SPEC-07 asset×usage rules (WPO / per-instance nodes) + static Blueprint compile checks + UE `EditorValidatorSubsystem`.

3. **Tactile perception & live viewport deixis (`feel`, `scene`):**
   Numeric instruments replace coordinate guessing and self-confirming screenshots: exact bounds/relations, BVH mesh-surface distance, per-axis gaps, alignment, 8-bearing enclosure `clearance`, numeric `render_state`/`framing`/`visible`, viewport `looking_at`, lock-exempt live editor `selection` with 6-way cardinal surface gaps, deep actor `inspect`, 9-point raycast `snap`, Content Browser asset lookup, and manual SPEC-16 `snapshot`/`diff`.

4. **Runtime truth & shared-canvas safety (`play`, `history`, `level`):**
   Editor state and PIE runtime state can disagree completely. `play` owns PIE lifecycle, editor-vs-PIE `census`, runtime `lint` (logs + frame-time budget with static Blueprint compile pre-scan), mid-Play `where`, and debug drop-in `playtest_enter`/`playtest_exit` for human walkaround inspection. `history` pairs 1:1 undo with a SPEC-15 external-mutation interlock powered by `leveldiff`, pausing agent mutations whenever the human edits the level in the UE editor until acknowledged.

## Partnership Model

- **Human** owns taste, artistic direction, hand-sculpting, and experiential playtesting.
- **Agent** owns precision, clean phased scripts, mechanical verification, and fast iteration.
- **Server** owns ground truth, guardrails, transactional safety, and honest reporting.
