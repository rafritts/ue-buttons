# gaps.md — ue-buttons

Open friction / missing-capability worklist. Fixed and live-verified gaps are pruned;
history lives in git.

---

### G30 — no async job/progress heartbeat for slow single-dispatch asset loads
Status: OPEN

A single blocking game-thread operation (e.g., cold-loading a large Nanite mesh or heavy
level) can outrun the Remote Control HTTP timeout. `blender-buttons` 2.0 solves this with
an off-thread busy heartbeat (`[BUSY: tool 'label' Xs]`); UE Remote Control runs Python
synchronously on the game thread, so until an async job/poll path is needed, re-check
`level op=status` / `scene op=diff` after any timeout before retrying.

### G50 — no numeric luminance perception for interior lighting
Status: OPEN (authoring covered by `exec` + `ueb.spawn_light`; perception remains open)

There is no numeric probe that measures whether an interior space is lit or pitch black.
Candidate for a future `feel` or `play op=lint` probe.

### G62 — live-verify `exec` + 2.0 toolset against a live UE 5.8 project (FPS Template)
Status: PENDING LIVE VERIFICATION

The 2.0 7-tool harness (`exec`, `validate`, `feel`, `scene`, `play`, `history`, `level`)
is implemented and unit/wire-tested; prune once live-verified over Remote Control `:30010`
against the running UE 5.8 editor.

### G63 — SPEC-16 `leveldiff` does not split WorldPartition `removed` into deleted vs streamed-out
Status: OPEN

On World-Partition maps, `get_all_level_actors()` enumerates only loaded actors, so
`removed` carries an honest `removed_note` disclosing stream-out ambiguity. Splitting
via `WorldPartitionBlueprintLibrary.get_actor_descs()` into `removed` vs `unloaded` is
deferred.
