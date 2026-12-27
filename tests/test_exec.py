"""Unit tests for ue-buttons' guarded `exec` verb (`runtime/ue_buttons/runner.py`).

Uses an in-memory fake `unreal` + `editor_toolset` environment so every real runtime
module (`_state`, `_ue`, `leveldiff`, `validate`, `render`, `runner`, `verbs`) runs
directly without needing a live UE 5.8 editor.
"""
import copy
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "runtime"))


def _make_fake_unreal():
    u = types.ModuleType("unreal")

    class Name(str):
        pass

    class Text(str):
        pass

    class Vector:
        def __init__(self, x=0.0, y=0.0, z=0.0):
            self.x, self.y, self.z = float(x), float(y), float(z)

    class Rotator:
        def __init__(self, roll=0.0, pitch=0.0, yaw=0.0):
            self.roll, self.pitch, self.yaw = float(roll), float(pitch), float(yaw)

    class LinearColor:
        def __init__(self, r=1.0, g=1.0, b=1.0, a=1.0):
            self.r, self.g, self.b, self.a = float(r), float(g), float(b), float(a)

    class Color:
        def __init__(self, r=255, g=255, b=255, a=255):
            self.r, self.g, self.b, self.a = r, g, b, a

    class Guid:
        def __init__(self, s):
            self._s = s

        def to_string(self):
            return self._s

    class Array(list):
        def __init__(self, _typ=None):
            super().__init__()

    class Set(set):
        pass

    class Map(dict):
        pass

    class StructBase:
        pass

    class AttachmentRule:
        KEEP_WORLD = "KEEP_WORLD"
        SNAP_TO_TARGET = "SNAP_TO_TARGET"

    class TraceTypeQuery:
        ECC_VISIBILITY = "ECC_VISIBILITY"

    class DrawDebugTrace:
        NONE = "NONE"

    class Object:
        def __init__(self, name="Obj", path=None):
            self._name = name
            self._path = path or f"/Game/Test/{name}.{name}"

        def get_name(self):
            return self._name

        def get_path_name(self):
            return self._path

    class StaticMesh(Object):
        pass

    class MaterialInterface(Object):
        pass

    class Material(MaterialInterface):
        pass

    class MaterialInstanceConstant(MaterialInterface):
        pass

    class FakeClass:
        def __init__(self, name):
            self._name = name

        def get_name(self):
            return self._name

    class ActorComponent:
        def __init__(self, name):
            self._name = name

        def get_name(self):
            return self._name

        def get_editor_property(self, name):
            raise AttributeError(name)

    class LightComponent(ActorComponent):
        def __init__(self, name="LightComponent0"):
            super().__init__(name)
            self.intensity = 1000.0
            self.light_color = LinearColor()
            self.attenuation_radius = None
            self.use_temperature = False
            self.temperature = 6500.0

        def set_intensity(self, v):
            self.intensity = float(v)

        def set_light_color(self, c):
            self.light_color = c

        def set_attenuation_radius(self, r):
            self.attenuation_radius = float(r)

        def set_editor_property(self, k, v):
            setattr(self, k, v)

        def get_editor_property(self, k):
            if hasattr(self, k):
                return getattr(self, k)
            raise AttributeError(k)

    class DecalComponent(ActorComponent):
        def __init__(self, name="NewDecalComponent"):
            super().__init__(name)
            self.material = None
            self.decal_size = Vector(200, 200, 100)
            self.sort_order = 0

        def set_decal_material(self, mat):
            self.material = mat

        def set_editor_property(self, k, v):
            setattr(self, k, v)

        def get_editor_property(self, k):
            if hasattr(self, k):
                return getattr(self, k)
            raise AttributeError(k)

    class StaticMeshComponent(ActorComponent):
        def __init__(self, name="StaticMeshComponent0"):
            super().__init__(name)
            self.materials = {}

        def set_material(self, slot, mat):
            self.materials[slot] = mat

        def get_material(self, slot):
            return self.materials.get(slot)

        def is_visible(self):
            return True

    class CapsuleComponent(ActorComponent):
        pass

    class Actor:
        _cls_name = "Actor"

        def __init__(self, label, location=(0, 0, 0), extent=(50, 50, 50), guid=None,
                     tags=None, pivot_offset=(0, 0, 0), non_transactional=False):
            self._label = label
            self._loc = Vector(*location)
            self._rot = Rotator(0, 0, 0)
            self._scale = Vector(1, 1, 1)
            self._extent = Vector(*extent)
            self._pivot_offset = Vector(*pivot_offset)  # bounds_center - loc
            self._guid = Guid(guid or f"guid-{label}-{state['next_id']}")
            self.tags = list(tags or [])
            self.hidden = False
            self.non_transactional = non_transactional
            self.attached = None
            self._components = [StaticMeshComponent()]

        def get_actor_label(self):
            return self._label

        def set_actor_label(self, label):
            self._label = label

        def get_actor_location(self):
            return Vector(self._loc.x, self._loc.y, self._loc.z)

        def set_actor_location(self, v, _sweep=False, _teleport=False):
            self._loc = Vector(v.x, v.y, v.z)

        def get_actor_rotation(self):
            return Rotator(self._rot.roll, self._rot.pitch, self._rot.yaw)

        def set_actor_rotation(self, r, _teleport=False):
            self._rot = Rotator(r.roll, r.pitch, r.yaw)

        def get_actor_scale3d(self):
            return Vector(self._scale.x, self._scale.y, self._scale.z)

        def set_actor_scale3d(self, s):
            self._scale = Vector(s.x, s.y, s.z)

        def get_actor_bounds(self, _only_colliding=False):
            cx = self._loc.x + self._pivot_offset.x
            cy = self._loc.y + self._pivot_offset.y
            cz = self._loc.z + self._pivot_offset.z
            return (
                Vector(cx, cy, cz),
                Vector(self._extent.x * self._scale.x, self._extent.y * self._scale.y, self._extent.z * self._scale.z),
            )

        def get_class(self):
            return FakeClass(self._cls_name)

        def get_path_name(self):
            return f"/Game/Maps/Test.{self._label}"

        def get_editor_property(self, name):
            if name == "actor_guid":
                return self._guid
            if name == "hidden":
                return self.hidden
            if name == "light_component":
                for c in self._components:
                    if isinstance(c, LightComponent):
                        return c
                return None
            if name == "decal":
                for c in self._components:
                    if isinstance(c, DecalComponent):
                        return c
                return None
            raise AttributeError(name)

        def get_components_by_class(self, cls):
            return [c for c in self._components if isinstance(c, cls)]

        def get_component_by_class(self, cls):
            for c in self._components:
                if isinstance(c, cls):
                    return c
            return None

        def attach_to_actor(self, parent, socket_name, loc_rule, rot_rule, scale_rule, weld):
            self.attached = (parent.get_actor_label(), str(socket_name), loc_rule, rot_rule, scale_rule, weld)

    class DynamicMeshActor(Actor):
        _cls_name = "DynamicMeshActor"

    class PCGVolume(Actor):
        _cls_name = "PCGVolume"

    class LightActor(Actor):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self._components = [LightComponent()]

    class PointLight(LightActor):
        _cls_name = "PointLight"

    class SpotLight(LightActor):
        _cls_name = "SpotLight"

    class RectLight(LightActor):
        _cls_name = "RectLight"

    class DirectionalLight(LightActor):
        _cls_name = "DirectionalLight"

    class DecalActor(Actor):
        _cls_name = "DecalActor"

        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self._components = [DecalComponent()]

    class HitResult:
        def __init__(self, loc, actor):
            self._loc = loc
            self._actor = actor

        def to_dict(self):
            return {"location": self._loc, "hit_actor": self._actor}

    state = {
        "actors": [],
        "selected": [],
        "undo_stack": [],
        "transactions": [],
        "in_pie": False,
        "next_id": 1,
        "trace_fn": None,
        "assets": {
            "/Game/Mats/M_Grime": Material("M_Grime", "/Game/Mats/M_Grime"),
            "/Game/Props/SM_Crate": StaticMesh("SM_Crate", "/Game/Props/SM_Crate"),
        },
        "asset_paths": {
            "M_Grime": ("/Game/Mats/M_Grime", []),
            "SM_Crate": ("/Game/Props/SM_Crate", []),
        },
    }

    def snapshot_actors():
        return [copy.deepcopy(a) for a in state["actors"]]

    class FakeWorld:
        def get_name(self):
            return "TestLevel"

        def get_package(self):
            return Object("TestLevel", "/Game/Maps/TestLevel")

    class EditorActorSubsystem:
        def get_all_level_actors(self):
            return list(state["actors"])

        def get_selected_level_actors(self):
            return list(state["selected"])

        def set_selected_level_actors(self, actors):
            state["selected"] = list(actors)

        def spawn_actor_from_object(self, obj, loc, rot=None):
            state["next_id"] += 1
            a = Actor(f"Actor_{state['next_id']}", location=(loc.x, loc.y, loc.z))
            state["actors"].append(a)
            return a

        def spawn_actor_from_class(self, cls, loc, rot=None):
            state["next_id"] += 1
            a = cls(f"{cls._cls_name}_{state['next_id']}", location=(loc.x, loc.y, loc.z), extent=(10, 10, 10))
            state["actors"].append(a)
            return a

        def destroy_actor(self, actor):
            state["actors"] = [a for a in state["actors"] if a is not actor]

    class UnrealEditorSubsystem:
        def get_editor_world(self):
            return FakeWorld()

        def set_level_viewport_camera_info(self, loc, rot):
            pass

    class LevelEditorSubsystem:
        def is_in_play_in_editor(self):
            return state["in_pie"]

    class EditorAssetLibrary:
        @staticmethod
        def load_asset(path):
            return state["assets"].get(path)

        @staticmethod
        def load_blueprint_class(path):
            return None

    class EditorLoadingAndSavingUtils:
        @staticmethod
        def get_dirty_map_packages():
            return []

    class WorldPartitionBlueprintLibrary:
        @staticmethod
        def get_data_layer_manager(_w):
            return None

    class SystemLibrary:
        @staticmethod
        def begin_transaction(ctx, text, _obj):
            state["transactions"].append(str(text))
            state["undo_stack"].append(snapshot_actors())

        @staticmethod
        def end_transaction():
            pass

        @staticmethod
        def get_engine_version():
            return "5.8.0-test"

        @staticmethod
        def line_trace_single(_world, start, end, _chan, _complex, ignore, _dbg, _self):
            if state["trace_fn"] is not None:
                res = state["trace_fn"](start, end, list(ignore))
                if res is not None:
                    loc, hit_actor = res
                    return HitResult(Vector(*loc), hit_actor)
                return None
            # Default: flat ground at z=0 for downward rays
            if end.z < start.z and start.z >= 0.0 >= end.z:
                return HitResult(Vector(start.x, start.y, 0.0), Actor("Floor", (0, 0, -5), (5000, 5000, 5)))
            return None

        @staticmethod
        def execute_console_command(_world, cmd):
            if cmd == "TRANSACTION UNDO" and state["undo_stack"]:
                prev = state["undo_stack"].pop()
                # Preserve non_transactional actors to test honest survivor disclosure
                kept = [a for a in state["actors"] if getattr(a, "non_transactional", False)]
                prev_keys = {a._guid.to_string() for a in prev}
                state["actors"] = prev + [a for a in kept if a._guid.to_string() not in prev_keys]

    _subsystems = {
        EditorActorSubsystem: EditorActorSubsystem(),
        UnrealEditorSubsystem: UnrealEditorSubsystem(),
        LevelEditorSubsystem: LevelEditorSubsystem(),
    }

    u.Name = Name
    u.Text = Text
    u.Vector = Vector
    u.Rotator = Rotator
    u.LinearColor = LinearColor
    u.Color = Color
    u.Array = Array
    u.Set = Set
    u.Map = Map
    u.StructBase = StructBase
    u.AttachmentRule = AttachmentRule
    u.TraceTypeQuery = TraceTypeQuery
    u.DrawDebugTrace = DrawDebugTrace
    u.Object = Object
    u.StaticMesh = StaticMesh
    u.MaterialInterface = MaterialInterface
    u.Material = Material
    u.MaterialInstanceConstant = MaterialInstanceConstant
    u.ActorComponent = ActorComponent
    u.LightComponent = LightComponent
    u.DecalComponent = DecalComponent
    u.StaticMeshComponent = StaticMeshComponent
    u.CapsuleComponent = CapsuleComponent
    u.Actor = Actor
    u.DynamicMeshActor = DynamicMeshActor
    u.PCGVolume = PCGVolume
    u.PointLight = PointLight
    u.SpotLight = SpotLight
    u.RectLight = RectLight
    u.DirectionalLight = DirectionalLight
    for _env_cls in (
        "SkyLight", "SkyAtmosphere", "VolumetricCloud", "ExponentialHeightFog",
        "PlayerStart", "StaticMeshActor", "InstancedFoliageActor",
        "MaterialEditingLibrary", "AssetToolsHelpers",
    ):
        setattr(u, _env_cls, type(_env_cls, (Actor,), {"_cls_name": _env_cls}))
    u.DecalActor = DecalActor
    u.EditorActorSubsystem = EditorActorSubsystem
    u.UnrealEditorSubsystem = UnrealEditorSubsystem
    u.LevelEditorSubsystem = LevelEditorSubsystem
    u.EditorAssetLibrary = EditorAssetLibrary
    u.EditorLoadingAndSavingUtils = EditorLoadingAndSavingUtils
    u.WorldPartitionBlueprintLibrary = WorldPartitionBlueprintLibrary
    u.SystemLibrary = SystemLibrary
    u.get_editor_subsystem = lambda cls: _subsystems[cls]
    u.load_asset = EditorAssetLibrary.load_asset
    u._state = state
    return u


fake_unreal = _make_fake_unreal()
sys.modules["unreal"] = fake_unreal

# Stub editor_toolset.toolsets.scene.SceneTools._trace_world
et = types.ModuleType("editor_toolset")
et_ts = types.ModuleType("editor_toolset.toolsets")
et_sc = types.ModuleType("editor_toolset.toolsets.scene")


class _SceneTools:
    @staticmethod
    def _trace_world(world, start, end, ignore):
        hr = fake_unreal.SystemLibrary.line_trace_single(
            world, start, end, None, True, ignore, None, True
        )
        return hr.to_dict()["location"] if hr else None


et_sc.SceneTools = _SceneTools
sys.modules["editor_toolset"] = et
sys.modules["editor_toolset.toolsets"] = et_ts
sys.modules["editor_toolset.toolsets.scene"] = et_sc

import ue_buttons  # noqa: E402
from ue_buttons import _state, asset as assetmod, runner, verbs  # noqa: E402

# Disable hot-reload inside unit tests so our fake stubs remain cleanly wired.
_state.DEV_RELOAD = False
_state.follow = False

# Deterministic asset lookup stub
assetmod._resolve_asset_path = lambda q, classes=None: fake_unreal._state["asset_paths"].get(q, (None, []))


class TestExecVerb(unittest.TestCase):
    def setUp(self):
        st = fake_unreal._state
        st["actors"].clear()
        st["selected"].clear()
        st["undo_stack"].clear()
        st["transactions"].clear()
        st["in_pie"] = False
        st["trace_fn"] = None
        st["next_id"] = 1
        _state.history.clear()
        _state._undone.clear()
        _state._counter[0] = 0
        _state.intents.clear()
        _state.terrains.clear()
        _state.splines.clear()
        _state.foliage_stands.clear()
        _state.drift[0] = 0.0
        _state.last_dispatch = None

    def test_inline_exec_autotag_stdout_history(self):
        res = verbs.handle("exec", {
            "label": "spawn_box",
            "code": (
                "assert __name__ == '__main__'\n"
                "a = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)"
                ".spawn_actor_from_object(None, unreal.Vector(0, 0, 50.5))\n"
                "a.set_actor_label('TestBox')\n"
                "print('hello from exec')\n"
            ),
        })
        self.assertNotIn("error", res, res)
        self.assertEqual(res["executed"], "spawn_box")
        self.assertEqual(res["op"], "op001")
        self.assertIn("hello from exec", res["stdout"])
        self.assertIn("TestBox", res["auto_tagged"])
        self.assertIn("TestBox", res["added"])
        self.assertEqual(len(_state.history), 1)
        self.assertEqual(len(fake_unreal._state["transactions"]), 1)
        self.assertIn("level delta", res["status"])

    def test_path_exec_sets_file_and_sys_path(self):
        with tempfile.TemporaryDirectory() as td:
            helper = Path(td) / "local_mod.py"
            helper.write_text("VAL = 42\n", encoding="utf-8")
            script = Path(td) / "run_me.py"
            script.write_text(
                "import local_mod\n"
                "print(__file__, local_mod.VAL)\n",
                encoding="utf-8",
            )
            res = verbs.handle("exec", {"path": str(script)})
            self.assertNotIn("error", res, res)
            self.assertIn(str(script.resolve()), res["stdout"])
            self.assertIn("42", res["stdout"])
            self.assertIsNone(res["op"])
            self.assertEqual(len(_state.history), 0)

    def test_readonly_exec_does_not_push_history(self):
        res = verbs.handle("exec", {"code": "print(1 + 2)", "label": "calc"})
        self.assertNotIn("error", res)
        self.assertIsNone(res["op"])
        self.assertEqual(res["summary"], "+0 −0 ~0")
        self.assertEqual(len(_state.history), 0)
        self.assertEqual(res["stdout"].strip(), "3")

    def test_dry_run_rolls_back(self):
        res = verbs.handle("exec", {
            "label": "preview",
            "dry_run": True,
            "code": (
                "a = ueb.spawn_asset('SM_Crate', 'TempCrate', location=(0, 0, 50.5))\n"
            ),
        })
        self.assertNotIn("error", res, res)
        self.assertTrue(res["dry_run"])
        self.assertTrue(res["rolled_back"])
        self.assertIn("TempCrate", res["added"])
        self.assertEqual(fake_unreal._state["actors"], [])
        self.assertEqual(len(_state.history), 0)

    def test_exception_rolls_back_and_reports_traceback(self):
        res = verbs.handle("exec", {
            "label": "boom",
            "code": (
                "ueb.spawn_asset('SM_Crate', 'DoomedCrate', location=(0, 0, 50))\n"
                "raise RuntimeError('kaboom')\n"
            ),
        })
        self.assertIn("RuntimeError: kaboom", res["error"])
        self.assertTrue(res["rolled_back"])
        self.assertEqual(res["rollback_reason"], "exception")
        self.assertIn("traceback", res)
        self.assertEqual(fake_unreal._state["actors"], [])
        self.assertEqual(len(_state.history), 0)

    def test_strict_validation_rolls_back_floating_actor(self):
        res = verbs.handle("exec", {
            "label": "float_strict",
            "strict": True,
            "code": (
                "ueb.spawn_asset('SM_Crate', 'FloatingCrate', location=(0, 0, 500))\n"
            ),
        })
        self.assertIn("strict validation failed", res.get("error", ""))
        self.assertTrue(res["rolled_back"])
        self.assertEqual(res["rollback_reason"], "strict_validate")
        self.assertEqual(fake_unreal._state["actors"], [])
        self.assertEqual(len(_state.history), 0)

    def test_non_transactional_survivor_disclosed(self):
        res = verbs.handle("exec", {
            "label": "survivor_test",
            "dry_run": True,
            "code": (
                "a = ueb.spawn_asset('SM_Crate', 'StubbornMesh', location=(0, 0, 50.5))\n"
                "a.non_transactional = True\n"
            ),
        })
        self.assertTrue(res["dry_run"])
        self.assertFalse(res["rolled_back"])
        self.assertEqual(res["rollback_survivors"], ["StubbornMesh"])
        self.assertIn("StubbornMesh", res["status"])

    def test_deletion_triggers_oppenheimer_flag(self):
        sun = fake_unreal.DirectionalLight("Sun", location=(0, 0, 500))
        fake_unreal._state["actors"].append(sun)
        res = verbs.handle("exec", {
            "label": "delete_sun",
            "code": "unreal.get_editor_subsystem(unreal.EditorActorSubsystem).destroy_actor(ueb.actor('Sun'))\n",
        })
        self.assertIn("Sun", res["removed"])
        self.assertIn("OPPENHEIMER", res["status"])
        self.assertIn("Sun", res["status"])

    def test_pie_guard_refuses_exec(self):
        fake_unreal._state["in_pie"] = True
        res = verbs.handle("exec", {"code": "print('hi')"})
        self.assertIn("PIE", res.get("error", ""))

    def test_arg_validation(self):
        self.assertIn("error", verbs.handle("exec", {}))
        self.assertIn("error", verbs.handle("exec", {"code": "1", "path": "/tmp/x.py"}))
        self.assertIn("error", verbs.handle("exec", {"path": "/nonexistent_ueb_script.py"}))

    def test_helpers_rest_on_and_attach_and_material(self):
        res = verbs.handle("exec", {
            "label": "helpers_combo",
            "code": (
                "base = ueb.spawn_asset('SM_Crate', 'Base', location=(0, 0, 50.5))\n"
                "top = ueb.spawn_asset('SM_Crate', 'Top', location=(0, 0, 400.0))\n"
                "r = ueb.rest_on(top, target=base)\n"
                "assert abs(ueb.bounds(top)['min'][2] - ueb.bounds(base)['max'][2]) < 1e-4, r\n"
                "g = ueb.rest_on(base, target=None, z=None)\n"
                "assert abs(ueb.bounds(base)['min'][2] - 0.5) < 1e-4, g\n"
                "att = ueb.attach_socket(top, base, 'Hardpoint_A')\n"
                "assert att['socket'] == 'Hardpoint_A' and top.attached[0] == 'Base'\n"
                "ms = ueb.set_material(base, 'M_Grime', slot=0)\n"
                "assert ms['material'] == '/Game/Mats/M_Grime'\n"
                "tags = ueb.tag(base, 'modular', 'hull')\n"
                "assert 'modular' in tags and 'hull' in tags\n"
            ),
        })
        self.assertNotIn("error", res, res)

    def test_helper_snap_flush_stops_on_proudest_hit(self):
        sign = fake_unreal.Actor("WallSign", location=(0, 0, 100), extent=(10, 40, 20), tags=["ueb"])
        fake_unreal._state["actors"].append(sign)
        wall = fake_unreal.Actor("Wall", location=(100, 0, 100), extent=(10, 200, 200))
        trim = fake_unreal.Actor("WallTrim", location=(85, 0, 100), extent=(2, 10, 10))

        # Ray at y=0 hits the prouder trim at x=83; other rays hit recessed wall at x=90.
        def trace_fn(start, end, ignore):
            if end.x > start.x:
                hx = 83.0 if abs(start.y) < 1.0 else 90.0
                return (hx, start.y, start.z), (trim if hx == 83.0 else wall)
            return None

        fake_unreal._state["trace_fn"] = trace_fn
        res = verbs.handle("exec", {
            "label": "snap_sign",
            "validate": False,
            "code": (
                "info = ueb.snap_flush('WallSign', '+X', offset=0.2, grid=3)\n"
                "print(info['hit_actor'], info['gap_before_cm'], info['shifted_cm'])\n"
                "assert info['hit_actor'] == 'WallTrim', info\n"
                "assert abs(ueb.bounds('WallSign')['max'][0] - 82.8) < 1e-3, ueb.bounds('WallSign')\n"
            ),
        })
        self.assertNotIn("error", res, res)
        self.assertIn("WallTrim", res["stdout"])

    def test_helpers_spawn_light_and_decal(self):
        res = verbs.handle("exec", {
            "label": "lights_and_decal",
            "validate": False,
            "code": (
                "p = ueb.spawn_light('point', 'BayPoint', (0, 0, 250), intensity=1500, color=(1, 0.8, 0.6), attenuation_radius=800, temperature=4200)\n"
                "s = ueb.spawn_light('spot', 'WorkSpot', (100, 0, 200), intensity=3000, rotation=(45, -30, 0))\n"
                "r = ueb.spawn_light('rect', 'HexRect', (0, 0, 350), intensity=2000)\n"
                "d = ueb.spawn_light('directional', 'SunNew', (0, 0, 500), intensity=8.0)\n"
                "dec = ueb.spawn_decal('M_Grime', 'OilStain', (50, 50, 2), size=(120, 140, 20), sort_order=5)\n"
                "assert p.get_component_by_class(unreal.LightComponent).intensity == 1500.0\n"
                "assert p.get_component_by_class(unreal.LightComponent).use_temperature is True\n"
                "assert p.get_component_by_class(unreal.LightComponent).temperature == 4200.0\n"
                "assert dec.get_component_by_class(unreal.DecalComponent).sort_order == 5\n"
                "assert dec.get_component_by_class(unreal.DecalComponent).material.get_name() == 'M_Grime'\n"
            ),
        })
        self.assertNotIn("error", res, res)
        self.assertEqual(len(res["added"]), 5)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(TestExecVerb)
    runner_res = unittest.TextTestRunner(verbosity=2).run(suite)
    sys.exit(0 if runner_res.wasSuccessful() else 1)
