"""ue_buttons 2.0 runtime — in-editor Python side of the MCP bridge.

Deployed to `<project>/Content/Python/ue_buttons/` via `scripts/sync-runtime.sh`.
The MCP server executes a snippet over Remote Control calling `ue_buttons.dispatch(tool, params)`
and parses the single `UEB>>>{json}` line from LogOutput.
"""
import importlib
import json
import sys
import traceback

sys.dont_write_bytecode = True

from . import _state          # NEVER reloaded — holds history, interlock baseline, intents, PIE handles
from . import _ue
from . import leveldiff
from . import history_ops
from . import rules
from . import asset
from . import render
from . import relational
from . import deixis
from . import lint
from . import playtest
from . import validate
from . import scene_ops
from . import level
from . import runner
from . import router

# Dependencies before dependents; _state is excluded by design.
_RELOADABLE = [
    _ue, leveldiff, history_ops, rules, asset, render, relational,
    deixis, lint, playtest, validate, scene_ops, level, runner, router,
]

SENTINEL = "UEB>>>"


def dispatch(verb, params=None):
    if _state.DEV_RELOAD:
        for m in _RELOADABLE:
            importlib.reload(m)
    try:
        result = router.handle(verb, params or {})
    except Exception as e:
        result = {"error": f"{type(e).__name__}: {e}",
                  "traceback": traceback.format_exc()}
    print(SENTINEL + json.dumps(result, default=str))
    return result
