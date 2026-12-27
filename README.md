# ue-buttons

A lean **5-tool** MCP server and Unreal Engine 5.8/5.9 in-editor Python runtime built around **guarded Python/`unreal` execution (`exec`)**, backed by transactional undo/rollback, whole-outliner blast-radius diffing, an external-mutation interlock (`history`), spatial & render correctness gates (`validate`), PIE runtime verification (`play`), and dirty-guarded level management (`level`).

## 5 MCP Tools

| Tool | Purpose |
|---|---|
| `exec` | Guarded Python/`unreal` runner (`__name__ == "__main__"`, tight `ueb.*` helpers incl. UE 5.9 `BlueprintDslToolset`, USD import/merge, Chaos physics cooking, stdout capture, whole-outliner diff + OPPENHEIMER flags, single editor transaction, rollback on error / `dry_run` / `strict` with honest `rollback_survivors`, scoped `validate` + `render`, auto external-mutation baseline sync). |
| `validate` | Spatial correctness floor (`ground`, `solid_bounds` `penetration`, intent-free `z_fight` with globs & `tag:` selectors), persistent bidirectional `expect`/`forget`/`intended` tripwires, and lightweight `lint` (spatial floor + render/material health + static Blueprint compile scan). |
| `play` | PIE control (`start`/`stop`), two-call editor-vs-PIE `census`, and two-call runtime `lint` (`logs`, `budget` with unfocused bg-throttle detection, `physics` Chaos settle/mass/fall-through audit, and pre-PIE Blueprint compile guard). |
| `history` | `list`, 1:1 `undo` / `undo_to`, external human-edit `changes`, and `acknowledge` (clears external-mutation lock). |
| `level` | Bridge/project/runtime-sync `status` (with deterministic runtime SHA-256 check) and dirty-guarded `save` / `open` / `new`. |

## Quick Start

1. **Enable Remote Control + Python in your UE 5.8/5.9 project:**
   - Enable `PythonScriptPlugin` and `RemoteControl` in `<Project>.uproject` (and `BlueprintToolsets` for Graph DSL helpers).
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

See [GUIDANCE_FOR_LLMS.md](GUIDANCE_FOR_LLMS.md) for the phased authoring loop and UE 5.8/5.9 gotchas, and [project-vision.md](project-vision.md) for the design philosophy.
