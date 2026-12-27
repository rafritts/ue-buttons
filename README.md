# ue-buttons

A focused **7-tool** MCP server and Unreal Engine 5.8 in-editor Python runtime built around **phased Python/`unreal` authoring (`exec`)**, backed by whole-outliner SPEC-16 blast-radius diffing, transactional undo/rollback, forced spatial/render/Blueprint correctness gates (`validate`), tactile calipers (`feel`), live selection + 9-point flush snapping (`scene`), PIE runtime truth (`play`), and an external-mutation interlock (`history`).

## 7 MCP Tools

| Tool | Purpose |
|---|---|
| `exec` | Phased Python/`unreal` runner (`__name__ == "__main__"`, `ueb.*` helpers, stdout capture, SPEC-16 whole-outliner diff + OPPENHEIMER flags, single editor transaction, rollback on error / `dry_run` / `strict` with honest `rollback_survivors`, scoped `validate` + `render`, auto external-mutation baseline sync). |
| `validate` | Spatial correctness floor (`ground`, `penetration`, intent-free `z_fight` over all non-scaffolding level actors), persistent bidirectional `expect`/`forget`/`intended` tripwires, and multi-layer `lint` (render gating + default/empty materials + SPEC-07 WPO/per-instance rules + static Blueprint compile scan + `EditorValidatorSubsystem`). |
| `feel` | Exact spatial calipers (`describe`, BVH-refined `distance`, `gap`, `aligned`, 8-bearing `clearance`) + numeric `render_state`, `framing`, `visible`, and viewport crosshair `looking_at`. |
| `scene` | Outliner `tree`, lock-exempt live editor `selection` (with 6-way cardinal surface gaps), deep actor `inspect` dossier, 9-point raycast flush `snap`, Content Browser `assets` / `asset_info` / `packs`, and manual SPEC-16 `snapshot` / `diff`. |
| `play` | PIE control (`start`/`stop`), two-call editor-vs-PIE `census`, runtime `lint` (static BP pre-scan + log tail + frame-time budget), mid-Play `where`, and debug drop-in `playtest_enter`/`playtest_exit`/`playtest_status`. |
| `history` | `list`, 1:1 `undo` / `undo_to`, external human-edit `changes`, and `acknowledge` (clears SPEC-15 external-mutation lock). |
| `level` | Bridge/project `status`, dirty-guarded `save` / `open` / `new`, and World Partition `streaming` residency. |

## Quick Start

1. **Enable Remote Control + Python in your UE 5.8 project:**
   - Enable `PythonScriptPlugin` and `RemoteControl` in `<Project>.uproject`.
   - Add to `Config/DefaultRemoteControl.ini` (restart editor after editing, or toggle in Project Settings → Remote Control → Security):
     ```ini
     [/Script/RemoteControlCommon.RemoteControlSettings]
     bAllowAnyRemoteFunctionCall=True
     bRestrictServerAccess=True
     bEnableRemotePythonExecution=True
     ```
2. **Deploy the runtime into the open UE project:**
   ```bash
   # Auto-detects the open project from Remote Control :30010 (or set UE_PROJECT_DIR=/mnt/c/...)
   ./scripts/sync-runtime.sh
   ```
3. **Connect your MCP client** (configured in `.mcp.json`):
   ```bash
   uv run python server/main.py
   ```
4. **Run checks & tests:**
   ```bash
   .venv/bin/python -m compileall -q server runtime
   .venv/bin/python tests/test_exec.py
   .venv/bin/python tests/test_mcp_wire.py
   ```

See [GUIDANCE_FOR_LLMS.md](GUIDANCE_FOR_LLMS.md) for the phased authoring loop and UE 5.8 gotchas, and [project-vision.md](project-vision.md) for the design philosophy.
