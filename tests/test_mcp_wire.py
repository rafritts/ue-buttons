"""Wire-level tests for ue-buttons 2.0 MCP server (7 focused tools + compact receipts)."""
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from server import _core, main as server_main  # noqa: E402
from server.tools import (  # noqa: E402
    exec_tool,
    feel_tool,
    history_tool,
    level_tool,
    play_tool,
    scene_tool,
    validate_tool,
)


def _mock_rc(payload):
    return mock.patch.object(
        _core,
        "_rc_execute",
        return_value={"LogOutput": [{"Output": "UEB>>>" + json.dumps(payload) + "\n"}]},
    )


class TestMCPWire2(unittest.TestCase):
    def test_registers_exact_7_tools(self):
        tools = server_main.mcp._tool_manager.list_tools()
        names = sorted(t.name for t in tools)
        expected = ["exec", "feel", "history", "level", "play", "scene", "validate"]
        self.assertEqual(names, expected, f"Got {len(names)} tools: {names}")

    def test_exec_and_validate_schemas(self):
        ex = server_main.mcp._tool_manager.get_tool("exec")
        self.assertIsNotNone(ex)
        ex_props = set(ex.parameters.get("properties", {}).keys())
        self.assertTrue({"code", "path", "label", "dry_run", "strict", "validate", "auto_tag", "diff_mode", "verbose", "timeout"}.issubset(ex_props))

        va = server_main.mcp._tool_manager.get_tool("validate")
        self.assertIsNotNone(va)
        va_props = set(va.parameters.get("properties", {}).keys())
        self.assertTrue({"op", "targets", "scope", "seconds", "a", "b", "check", "reason", "max_depth", "verbose"}.issubset(va_props))

    def test_exec_compact_receipt_success_and_error(self):
        captured = {}

        def fake_rc(python_code, timeout=60):
            captured["code"] = python_code
            captured["timeout"] = timeout
            payload = {
                "success": True,
                "executed": "spawn_cover",
                "op": "op001",
                "duration_s": 0.14,
                "mode": "full",
                "summary": "+1 −0 ~0",
                "added": ["CoverCrate"],
                "removed": [],
                "changed": [],
                "stdout": "placed ok",
                "validate": {"passed": True, "line": "validate: clean"},
                "render": "render: DRAWS",
            }
            return {"LogOutput": [{"Output": "UEB>>>" + json.dumps(payload) + "\n"}]}

        with mock.patch.object(_core, "_rc_execute", side_effect=fake_rc):
            out = exec_tool.exec_tool(code="print('placed ok')", label="spawn_cover", timeout=90.0)

        self.assertIn("ue_buttons.dispatch('exec'", captured["code"])
        self.assertEqual(captured["timeout"], 90.0)
        self.assertIn("✓ exec [op001] spawn_cover", out)
        self.assertIn("CoverCrate", out)
        self.assertIn("validate: clean", out)
        self.assertIn("render: DRAWS", out)
        self.assertIn("placed ok", out)

        with _mock_rc({
            "success": False,
            "error": "RuntimeError: boom",
            "duration_s": 0.05,
            "rolled_back": False,
            "rollback_reason": "exception",
            "rollback_survivors": ["StubbornMesh"],
            "traceback": "Traceback...\nRuntimeError: boom",
        }):
            err_out = exec_tool.exec_tool(code="raise RuntimeError('boom')")
        self.assertIn("✗ exec FAILED", err_out)
        self.assertIn("StubbornMesh", err_out)
        self.assertIn("Traceback...", err_out)

    def test_exec_wsl_local_path_reads_server_side(self):
        import tempfile
        captured = {}

        def fake_rc(python_code, timeout=60):
            captured["code"] = python_code
            payload = {
                "success": True, "executed": "phase1.py", "op": None, "duration_s": 0.02,
                "mode": "full", "summary": "+0 −0 ~0", "added": [], "removed": [], "changed": [],
                "stdout": "hi",
            }
            return {"LogOutput": [{"Output": "UEB>>>" + json.dumps(payload) + "\n"}]}

        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "phase1.py"
            p.write_text("print('hi')\n", encoding="utf-8")
            with mock.patch.object(_core, "_rc_execute", side_effect=fake_rc):
                out = exec_tool.exec_tool(path=str(p))

        self.assertIn("'code': \"print('hi')\\n\"", captured["code"])
        self.assertIn("'source_path':", captured["code"])
        self.assertNotIn("'path':", captured["code"])
        self.assertIn("✓ exec phase1.py", out)

    def test_validate_receipts(self):
        with _mock_rc({"success": True, "validate": {"passed": True, "line": "validate: clean"}, "render": "render: DRAWS"}):
            out = validate_tool.validate_tool(op="run", targets="CrateA")
        self.assertIn("validate: clean", out)
        self.assertIn("render: DRAWS", out)

        with _mock_rc({"success": True, "intent": {"check": "ground", "a": "Pickup", "b": "ground", "reason": "hovers"}}):
            out = validate_tool.validate_tool(op="expect", a="Pickup", b="ground", check="ground", reason="hovers")
        self.assertIn("✓ expect ground: Pickup↔ground", out)

    def test_scene_history_feel_play_level_receipts(self):
        with _mock_rc({
            "success": True,
            "count": 1,
            "selected": ["WallSign"],
            "entries": [{
                "label": "WallSign", "class": "StaticMeshActor", "tags": ["ueb"],
                "dims_cm": [20, 80, 40], "location": [0, 0, 100], "rotation_deg": [0, 0, 0],
                "nearby_surfaces": {"+X": {"hit": "WallTrim", "gap_cm": 73.0}},
            }],
        }):
            sel_out = scene_tool.scene_tool(op="selection")
        self.assertIn("WallSign", sel_out)
        self.assertIn("+X: WallTrim (73.0cm)", sel_out)

        with _mock_rc({"success": True, "acknowledged": True}):
            ack_out = history_tool.history_tool(op="acknowledge")
        self.assertIn("world lock cleared", ack_out)

        with _mock_rc({"success": True, "a": "A", "b": "B", "axis": "ANY", "measured": "BVH", "distance_cm": 12.5}):
            dist_out = feel_tool.feel_tool(op="distance", a="A", b="B")
        self.assertIn("12.5cm", dist_out)

        with _mock_rc({"success": True, "census": "done", "passed": True, "verdict": "clean (42 runtime actors)"}):
            play_out = play_tool.play_tool(op="census")
        self.assertIn("✓ play census", play_out)

        with _mock_rc({
            "success": True, "engine_version": "5.8.0", "project_dir": "C:/Proj",
            "level": "FirstPersonMap", "package": "/Game/FirstPerson/Maps/FirstPersonMap",
            "in_pie": False, "dirty_maps": [], "dirty_content": [],
            "history_depth": 2, "intents": 1, "world_locked": False,
        }):
            lvl_out = level_tool.level_tool(op="status")
        self.assertIn("FirstPersonMap", lvl_out)
        self.assertIn("UE 5.8.0", lvl_out)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(TestMCPWire2)
    res = unittest.TextTestRunner(verbosity=2).run(suite)
    sys.exit(0 if res.wasSuccessful() else 1)
