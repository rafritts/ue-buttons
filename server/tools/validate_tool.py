"""validate — forced spatial correctness floor, UE multi-layer lint, and bidirectional expect tripwires."""
from typing import Literal

from server._core import call_ue, mcp
from ._common import fmt_notes, tag, unknown

_OPS = ["run", "lint", "expect", "forget", "intended"]


def _fmt_lint(res: dict) -> str:
    if res.get("error"):
        return f"✗ validate lint failed: {res['error']}"
    lt = res.get("lint") or {}
    cov = lt.get("coverage") or {}
    lines = [
        f"lint ({lt.get('scope', 'all')}): {lt.get('summary', '?')}  "
        f"[subjects={cov.get('subjects', '?')}, assets={cov.get('engine_assets', '?')}, {cov.get('seconds', '?')}s]"
    ]
    for f in lt.get("findings") or []:
        lines.append(f"  [{f.get('n', '?')} {f.get('severity', '?')} · {f.get('source', '?')}] {f.get('message', '')}")
        nxt = f.get("next")
        if isinstance(nxt, dict):
            parts = [f"{k}: {v}" for k, v in nxt.items()]
            lines.append("    → " + " | ".join(parts))
        elif nxt:
            lines.append(f"    → {nxt}")
    for n in lt.get("notes") or []:
        lines.append(f"  note: {n}")
    return "\n".join(lines)


@mcp.tool(name="validate")
def validate_tool(
    op: Literal["run", "lint", "expect", "forget", "intended"] = "run",
    targets: tag(str, "[run] comma-separated actor labels, globs (`SR_*`), or `tag:<name>` (empty = all non-scaffolding actors).") = "",
    scope: tag(str, "[lint] 'all' | 'selection' | actor label / glob (`SR_*`) / `tag:<name>`.") = "all",
    seconds: tag(float, "[lint] wall-clock budget in seconds.") = 20.0,
    a: tag(str, "[expect/forget] actor label or actor tag.") = "",
    b: tag(str, "[expect/forget] counterpart actor label/tag (or 'ground' for check=ground).") = "",
    check: tag(Literal["penetration", "ground"], "[expect/forget] declarable check (z_fight is intent-free).") = "penetration",
    reason: tag(str, "[expect] falsifiable design justification (required).") = "",
    max_depth: tag(float | None, "[expect] optional max penetration depth in cm.") = None,
    verbose: tag(bool, "[run] list every finding without truncation.") = False,
) -> str:
    """
    Forced spatial correctness floor + UE quality/lint gate + persistent `expect` tripwires.
      run      — spatial floor (`ground`, `penetration`, intent-free `z_fight`) across level actors or `targets`.
      lint     — multi-layer sweep: spatial floor + render/default materials + SPEC-07 rules + Blueprint compile scan + engine validators.
      expect   — declare an intentional `penetration` or `ground` relationship with a required reason.
      forget   — revoke a declared intent.
      intended — list live declared intents.
    """
    o = op.lower().strip()
    if o == "run":
        p = {"op": "run", "verbose": verbose}
        if targets:
            p["targets"] = targets
        res = call_ue("validate", p)
        if res.get("error"):
            return f"✗ validate failed: {res['error']}"
        v = res.get("validate") or {}
        lines = [v.get("line", "validate: ?")]
        if res.get("render"):
            lines.append(res["render"])
        lines.extend(fmt_notes(res))
        return "\n".join(lines)
    if o == "lint":
        timeout = max(60, int((seconds or 20) + 45))
        res = call_ue("validate", {"op": "lint", "scope": scope, "seconds": seconds}, timeout=timeout)
        return _fmt_lint(res)
    if o == "expect":
        p = {"op": "expect", "a": a, "b": b, "check": check, "reason": reason}
        if max_depth is not None:
            p["max_depth"] = max_depth
        res = call_ue("validate", p)
        if res.get("error"):
            return f"✗ expect failed: {res['error']}"
        it = res["intent"]
        md = f" max={it['max_depth']}cm" if it.get("max_depth") is not None else ""
        return f"✓ expect {it['check']}: {it['a']}↔{it['b']}{md} ({it['reason']})"
    if o == "forget":
        res = call_ue("validate", {"op": "forget", "a": a, "b": b, "check": check})
        if res.get("error"):
            return f"✗ forget failed: {res['error']}"
        rv = res["revoked"]
        return f"✓ forgot {rv['check']}: {rv['a']}↔{rv['b']}"
    if o == "intended":
        res = call_ue("validate", {"op": "intended"})
        if res.get("error"):
            return f"✗ intended failed: {res['error']}"
        intents = res.get("intents") or []
        if not intents:
            return "intended: (none)"
        lines = [f"intended ({len(intents)}):"]
        for it in intents:
            md = f" max={it['max_depth']}cm" if it.get("max_depth") is not None else ""
            lines.append(
                f"  [{it.get('status', '?')}] {it['check']}: {it['a']}↔{it['b']}{md} — {it.get('reason', '')}"
            )
        return "\n".join(lines)
    return unknown("validate", "op", op, _OPS)
