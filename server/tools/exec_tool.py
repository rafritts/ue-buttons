"""exec — primary phased Python/`unreal` authoring tool for ue-buttons 2.0."""
from pathlib import Path
from typing import Literal

from server._core import call_ue, mcp
from ._common import fmt_notes, tag


def _format_receipt(res: dict) -> str:
    if not isinstance(res, dict):
        return str(res)
    if res.get("error") or res.get("success") is False:
        err = res.get("error", "unknown error")
        dur = res.get("duration_s")
        dstr = f" ({dur}s)" if dur is not None else ""
        lines = [f"✗ exec FAILED{dstr}: {err}"]
        if res.get("rolled_back") is not None:
            lines.append(
                f"  rolled_back: {res['rolled_back']} ({res.get('rollback_reason', '?')})"
            )
        if res.get("rollback_survivors"):
            lines.append(
                f"  ⚠ non-transactional survivors: {', '.join(res['rollback_survivors'][:10])}"
            )
        if res.get("warning"):
            lines.append(f"  ⚠ {res['warning']}")
        v = res.get("validate")
        if isinstance(v, dict) and v.get("line"):
            lines.append("  " + v["line"])
        if res.get("render"):
            lines.append("  " + res["render"])
        if res.get("traceback"):
            lines.append(
                "  traceback:\n"
                + "\n".join("    " + ln for ln in res["traceback"].splitlines())
            )
        if res.get("stdout"):
            lines.append(
                "  stdout:\n"
                + "\n".join("    " + ln for ln in res["stdout"].splitlines())
            )
        return "\n".join(lines)

    head = "✓ exec (dry_run, rolled back)" if res.get("dry_run") else "✓ exec"
    op_tag = f" [{res['op']}]" if res.get("op") else ""
    dur = res.get("duration_s", "?")
    lines = [f"{head}{op_tag} {res.get('executed', '')} ({dur}s)  Δ {res.get('summary', '+0 −0 ~0')} ({res.get('mode', 'full')})"]

    if res.get("flag"):
        lines.append(f"  ⚠ {res['flag']}")
    if res.get("removed_note"):
        lines.append(f"  ⓘ {res['removed_note']}")
    if res.get("rollback_survivors"):
        lines.append(f"  ⚠ dry_run survivors: {', '.join(res['rollback_survivors'][:10])}")

    added = res.get("added") or []
    removed = res.get("removed") or []
    changed = res.get("changed") or []
    if added:
        more = f" (+{len(added) - 10})" if len(added) > 10 else ""
        lines.append(f"  + added:   {', '.join(added[:10])}{more}")
    if removed:
        more = f" (+{len(removed) - 10})" if len(removed) > 10 else ""
        lines.append(f"  − removed: {', '.join(removed[:10])}{more}")
    if changed:
        more = f" (+{len(changed) - 10})" if len(changed) > 10 else ""
        lines.append(f"  ~ changed: {', '.join(changed[:10])}{more}")

    for cw in res.get("census_warnings") or []:
        lines.append(f"  ⚠ {cw}")

    v = res.get("validate")
    if isinstance(v, dict) and v.get("line"):
        mark = "  " if v.get("passed") else "  ⚠ "
        lines.append(mark + v["line"])
    if res.get("render"):
        lines.append("  " + res["render"])

    if res.get("stdout"):
        lines.append(
            "  stdout:\n"
            + "\n".join("    " + ln for ln in res["stdout"].splitlines())
        )
    lines.extend(fmt_notes(res))
    return "\n".join(lines)


@mcp.tool(name="exec")
def exec_tool(
    code: tag(str, "Inline Python/`unreal` script to execute with __name__ == '__main__'.") = "",
    path: tag(str, "Path to a .py script file to execute with __name__ == '__main__' and __file__ set.") = "",
    label: tag(str, "Short label for this phase (recorded in history and editor undo stack).") = "",
    dry_run: tag(bool, "Execute, diff, and validate, then roll back cleanly.") = False,
    strict: tag(bool, "Roll back automatically if scoped spatial validation fails.") = False,
    validate: tag(bool, "Run scoped validate + render check on mutated actors.") = True,
    auto_tag: tag(bool, "Stamp `ueb` tag on newly spawned non-scaffolding actors.") = True,
    diff_mode: tag(Literal["full", "spatial"] | None, "SPEC-16 diff fidelity ('full' property walk or 'spatial' transform+bounds).") = None,
    verbose: tag(bool, "Uncapped field diff in payload.") = False,
    timeout: tag(float, "HTTP timeout in seconds for long scripts.") = 120.0,
) -> str:
    """
    Execute a guarded Python/`unreal` build phase inside UE 5.8.

    Runs with `__name__ == "__main__"`, injects `unreal`, `math`, `random`, and `ueb`
    helpers (`actor`, `actors`, `tag`, `inspect`, `selection`, `looking_at`, `bounds`,
    `trace`, `trace_ground`, `rest_on`, `snap_flush`, `attach_socket`, `spawn_asset`,
    `spawn_light`, `spawn_decal`, `material_instance`, `set_material`, `set_physics`, `import_usd`, `modify`, `compile_bp`,
    `read_bp_dsl`, `write_bp_dsl`, `feel`, `validate`, `expect`, `assets`).

    Wrapped in ONE editor transaction with SPEC-16 whole-outliner diff, external-mutation
    interlock, scoped `validate`/`render`, and rollback on error / `dry_run` / `strict`.
    """
    p = {
        "label": label,
        "dry_run": dry_run,
        "strict": strict,
        "validate": validate,
        "auto_tag": auto_tag,
        "verbose": verbose,
    }
    if code and path:
        return "✗ exec FAILED: Pass exactly one of `code` or `path`."
    if code:
        p["code"] = code
    elif path:
        # In WSL→Windows setups the MCP server sees Linux paths (/home/...) that Windows
        # UE Python cannot open. Read local files server-side and pass source + filename.
        local = Path(path).expanduser()
        if local.is_file():
            try:
                p["code"] = local.read_text(encoding="utf-8")
            except OSError as exc:
                return f"✗ exec FAILED: could not read script '{local}': {exc}"
            p["source_path"] = str(local.resolve())
            if not p["label"]:
                p["label"] = local.name
        else:
            p["path"] = path
    if diff_mode is not None:
        p["diff_mode"] = diff_mode
    return _format_receipt(call_ue("exec", p, timeout=timeout))
