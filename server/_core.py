"""Thin Remote Control HTTP transport core for ue-buttons 2.0 MCP server.

Holds NO scene state. Every tool call executes `ue_buttons.dispatch(tool, params)`
inside the live UE editor via Remote Control (`ExecutePythonCommandEx`) and parses
the single `UEB>>>{json}` line from LogOutput.
"""
import json
import os
import urllib.request

from mcp.server.fastmcp import FastMCP

from server._instructions import INSTRUCTIONS

mcp = FastMCP("ue-buttons", instructions=INSTRUCTIONS)

RC_HOST = os.environ.get("UE_RC_HOST", "127.0.0.1")
RC_PORT = os.environ.get("UE_RC_PORT", "30010")
RC_BASE = f"http://{RC_HOST}:{RC_PORT}"
SENTINEL = "UEB>>>"

_SNIPPET = """import sys, os
_p = os.path.normpath(os.path.join(unreal.Paths.project_content_dir(), 'Python'))
_p in sys.path or sys.path.insert(0, _p)
import ue_buttons
ue_buttons.dispatch({verb!r}, {params})
"""


def _rc_execute(python_code, timeout=60):
    body = json.dumps({
        "objectPath": "/Script/PythonScriptPlugin.Default__PythonScriptLibrary",
        "functionName": "ExecutePythonCommandEx",
        "parameters": {
            "PythonCommand": python_code,
            "PythonCommandExecutionMode": "ExecuteFile",
        },
    }).encode()
    req = urllib.request.Request(
        RC_BASE + "/remote/object/call",
        data=body,
        headers={"Content-Type": "application/json"},
        method="PUT",
    )
    return json.load(urllib.request.urlopen(req, timeout=timeout))


def call_ue(verb, params=None, timeout=60):
    """Run one tool dispatch inside the editor and return its parsed result dict."""
    params = params or {}
    code = _SNIPPET.format(verb=verb, params=repr(params))
    try:
        resp = _rc_execute(code, timeout=timeout)
    except Exception as e:
        return {
            "success": False,
            "error": (
                f"Remote Control unreachable ({e}). Is the UE editor running with "
                f"Remote Control enabled on {RC_BASE}?"
            ),
        }
    out = "".join(line.get("Output", "") for line in resp.get("LogOutput", []))
    for line in out.splitlines():
        if line.startswith(SENTINEL):
            try:
                return json.loads(line[len(SENTINEL):])
            except json.JSONDecodeError as e:
                return {"success": False, "error": f"bad UEB payload: {e}", "raw": line}
    cr = resp.get("CommandResult") or ""
    hint = ""
    if "No module named 'ue_buttons'" in cr or "No module named 'ue_buttons'" in out:
        hint = " (run `scripts/sync-runtime.sh` to deploy runtime into this UE project's Content/Python)"
    return {
        "success": False,
        "error": f"no UEB response from runtime{hint}",
        "command_result": cr[:800],
    }
