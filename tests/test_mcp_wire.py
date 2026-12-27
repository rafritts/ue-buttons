"""Wire-level tests for ue-buttons MCP server (`server/main.py`)."""
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from server import _core, main as server_main  # noqa: E402


class TestMCPWire(unittest.TestCase):
    def test_registers_17_tools_including_exec(self):
        tools = server_main.mcp._tool_manager.list_tools()
        names = sorted(t.name for t in tools)
        expected = sorted([
            "add", "asset", "exec", "feel", "foliage", "history", "level",
            "material", "outliner", "pcg", "play", "playtest", "select",
            "spline", "terrain", "transform", "validate",
        ])
        self.assertEqual(names, expected, f"Got {len(names)} tools: {names}")

    def test_exec_tool_schema(self):
        tool = server_main.mcp._tool_manager.get_tool("exec")
        self.assertIsNotNone(tool)
        props = set(tool.parameters.get("properties", {}).keys())
        required = {
            "code", "path", "label", "dry_run", "strict",
            "validate", "auto_tag", "diff_mode", "verbose", "timeout",
        }
        self.assertTrue(required.issubset(props), f"Missing: {required - props}")

    def test_exec_tool_dispatch_and_render_success(self):
        captured = {}

        def fake_rc(python_code, timeout=60):
            captured["code"] = python_code
            captured["timeout"] = timeout
            payload = {
                "executed": "spawn_bay",
                "op": "op001",
                "duration_s": 0.12,
                "summary": "+1 −0 ~0",
                "added": ["BayLight"],
                "removed": [],
                "changed": [],
                "stdout": "ok!",
                "status": "── level delta (SPEC-16 · full) ─────────────────\n  +1 −0 ~0",
            }
            return {"LogOutput": [{"Output": "UEB>>>" + json.dumps(payload) + "\n"}]}

        with mock.patch.object(_core, "_rc_execute", side_effect=fake_rc):
            out = server_main.exec_tool(
                code="print('ok!')",
                label="spawn_bay",
                dry_run=True,
                diff_mode="spatial",
                timeout=90.0,
            )

        self.assertIn("ue_buttons.dispatch('exec'", captured["code"])
        self.assertIn("'dry_run': True", captured["code"])
        self.assertIn("'diff_mode': 'spatial'", captured["code"])
        self.assertEqual(captured["timeout"], 90.0)
        self.assertIn("spawn_bay", out)
        self.assertIn("BayLight", out)
        self.assertIn("level delta", out)

    def test_exec_tool_render_error(self):
        payload = {
            "error": "RuntimeError: boom",
            "rolled_back": True,
            "traceback": "Traceback...\nRuntimeError: boom",
        }
        with mock.patch.object(
            _core, "_rc_execute",
            return_value={"LogOutput": [{"Output": "UEB>>>" + json.dumps(payload) + "\n"}]},
        ):
            out = server_main.exec_tool(code="raise RuntimeError('boom')")
        self.assertIn("⚠ RuntimeError: boom", out)
        self.assertIn("rolled_back", out)
        self.assertIn("Traceback...", out)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(TestMCPWire)
    res = unittest.TextTestRunner(verbosity=2).run(suite)
    sys.exit(0 if res.wasSuccessful() else 1)
