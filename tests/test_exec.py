"""Unit tests for ue-buttons runtime (`exec`, `validate`, `play`, `history`, `level`).

Runs the real runtime modules against an in-memory fake `unreal` environment with zero live UE dependency.
"""
import copy
import sys
import tempfile
import time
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

    class TraceTypeQuery:
        ECC_VISIBILITY = "ECC_VISIBILITY"

    class DrawDebugTrace:
        NONE = "NONE"

    class MaterialDomain:
        MD_SURFACE = "MD_SURFACE"

    class LightUnits:
        CANDELAS = "CANDELAS"
        LUMENS = "LUMENS"
        UNITLESS = "UNITLESS"
        EV = "EV"
        NITS = "NITS"

    class BlueprintStatus:
        BS_UNKNOWN = "BS_UNKNOWN"
        BS_DIRTY = "BS_DIRTY"
        BS_ERROR = "BS_ERROR"
        BS_UP_TO_DATE = "BS_UP_TO_DATE"

    class CollisionTraceFlag:
        CTF_USE_DEFAULT = "CTF_USE_DEFAULT"
        CTF_USE_SIMPLE_AND_COMPLEX = "CTF_USE_SIMPLE_AND_COMPLEX"
        CTF_USE_SIMPLE_AS_COMPLEX = "CTF_USE_SIMPLE_AS_COMPLEX"
        CTF_USE_COMPLEX_AS_SIMPLE = "CTF_USE_COMPLEX_AS_SIMPLE"

    class ComponentMobility:
        STATIC = "STATIC"
        STATIONARY = "STATIONARY"
        MOVABLE = "MOVABLE"

    class BodySetup:
        def __init__(self, ctf=CollisionTraceFlag.CTF_USE_DEFAULT):
            self.collision_trace_flag = ctf

        def modify(self):
            pass

        def get_editor_property(self, name):
            return getattr(self, name)

        def set_editor_property(self, name, val):
            setattr(self, name, val)

    class Object:
        def __init__(self, name="Obj", path=None):
            self._name = name
            self._path = path or f"/Game/Test/{name}.{name}"

        def get_name(self):
            return self._name

        def get_path_name(self):
            return self._path

    class Blueprint(Object):
        def __init__(self, name="BP_Test", path=None, status=BlueprintStatus.BS_UP_TO_DATE):
            super().__init__(name, path)
            self.status = status

        def get_editor_property(self, name):
            if name == "status":
                return self.status
            raise AttributeError(name)

    class StaticMesh(Object):
        static_materials = []

        def __init__(self, name="Obj", path=None, ctf=CollisionTraceFlag.CTF_USE_DEFAULT, convex=1):
            super().__init__(name, path)
            self.body_setup = BodySetup(ctf)
            self._convex = convex

        def get_editor_property(self, name):
            if name == "body_setup":
                return self.body_setup
            raise AttributeError(name)

        def get_num_triangles(self, _lod=0):
            return 12

    class MaterialInterface(Object):
        def get_base_material(self):
            return self

        def get_editor_property(self, name):
            if name == "material_domain":
                return MaterialDomain.MD_SURFACE
            raise AttributeError(name)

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

    class PrimitiveComponent(ActorComponent):
        def is_visible(self):
            return True

    class ShapeComponent(PrimitiveComponent):
        pass

    class LightComponent(ActorComponent):
        def __init__(self, name="LightComponent0"):
            super().__init__(name)
            self.intensity = 40.0
            self.intensity_units = LightUnits.CANDELAS
            self.light_color = LinearColor()
            self.attenuation_radius = None
            self.use_temperature = False
            self.temperature = 6500.0

        def set_intensity(self, v):
            self.intensity = float(v)

        def set_intensity_units(self, u_val):
            self.intensity_units = u_val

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

    class StaticMeshComponent(PrimitiveComponent):
        def __init__(self, name="StaticMeshComponent0"):
            super().__init__(name)
            self.static_mesh = StaticMesh("SM_Box")
            self.materials = {0: Material("M_Concrete", "/Game/Mats/M_Concrete.M_Concrete")}
            self.mobility = ComponentMobility.STATIC
            self.collision_profile = "BlockAll"
            self.simulate_physics = False
            self.enable_gravity = True
            self.mass_kg = None
            self.linear_damping = 0.01
            self.angular_damping = 0.0
            self.use_ccd = False

        def set_material(self, slot, mat):
            self.materials[slot] = mat

        def get_material(self, slot):
            return self.materials.get(slot)

        def get_num_materials(self):
            return len(self.materials)

        def get_collision_profile_name(self):
            return self.collision_profile

        def set_collision_profile_name(self, name):
            self.collision_profile = str(name)

        def set_mobility(self, mob):
            self.mobility = mob

        def set_simulate_physics(self, val):
            self.simulate_physics = bool(val)

        def is_simulating_physics(self):
            return self.simulate_physics

        def set_enable_gravity(self, val):
            self.enable_gravity = bool(val)

        def set_mass_override_in_kg(self, _bone, mass, override=True):
            self.mass_kg = float(mass) if override else None

        def set_linear_damping(self, val):
            self.linear_damping = float(val)

        def set_angular_damping(self, val):
            self.angular_damping = float(val)

        def set_use_ccd(self, val):
            self.use_ccd = bool(val)

        def get_editor_property(self, name):
            if name == "static_mesh":
                return self.static_mesh
            if name in ("mobility", "simulate_physics", "enable_gravity", "mass_kg",
                        "linear_damping", "angular_damping", "use_ccd", "collision_profile"):
                return getattr(self, name)
            raise AttributeError(name)

    class DynamicMeshComponent(PrimitiveComponent):
        pass

    class InstancedStaticMeshComponent(StaticMeshComponent):
        def __init__(self, name="HISM_0"):
            super().__init__(name)
            self._instances = 0
            self.instancing_random_seed = 0

        def get_instance_count(self):
            return self._instances

        def get_editor_property(self, name):
            if name == "instancing_random_seed":
                return self.instancing_random_seed
            return super().get_editor_property(name)

    class CapsuleComponent(ShapeComponent):
        def get_scaled_capsule_half_height(self):
            return 88.0

    class BillboardComponent(PrimitiveComponent):
        def __init__(self, name="BillboardComponent_1"):
            super().__init__(name)
            self.sprite_scale = 1.0

        def get_editor_property(self, name):
            if hasattr(self, name):
                return getattr(self, name)
            raise AttributeError(name)

    class Actor:
        _cls_name = "StaticMeshActor"

        def __init__(self, label, location=(0, 0, 0), extent=(50, 50, 50), guid=None,
                     tags=None, pivot_offset=(0, 0, 0), non_transactional=False):
            self._label = label
            self._loc = Vector(*location)
            self._rot = Rotator(0, 0, 0)
            self._scale = Vector(1, 1, 1)
            self._extent = Vector(*extent)
            self._pivot_offset = Vector(*pivot_offset)
            self._guid = Guid(guid or f"guid-{label}-{state['next_id']}")
            self.tags = list(tags or [])
            self.hidden = False
            self.non_transactional = non_transactional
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
                Vector(self._extent.x * self._scale.x,
                       self._extent.y * self._scale.y,
                       self._extent.z * self._scale.z),
            )

        def is_temporarily_hidden_in_editor(self):
            return False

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
            raise AttributeError(name)

        def get_components_by_class(self, cls):
            return [c for c in self._components if isinstance(c, cls)]

        def get_component_by_class(self, cls):
            for c in self._components:
                if isinstance(c, cls):
                    return c
            return None

    class StaticMeshActor(Actor):
        _cls_name = "StaticMeshActor"

    class WorldSettings(Actor):
        _cls_name = "WorldSettings"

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

    class HitResult:
        def __init__(self, loc, actor):
            self._loc = loc
            self._actor = actor

        def to_dict(self):
            return {"location": self._loc, "hit_actor": self._actor}

    class TopLevelAssetPath:
        def __init__(self, pkg, name):
            self.pkg = pkg
            self.name = name

    class AssetData:
        def __init__(self, package_name, asset_name, cls_name="Blueprint"):
            self.package_name = package_name
            self.asset_name = asset_name
            self._cls_name = cls_name

        def get_editor_property(self, name):
            if name == "asset_name":
                return self.asset_name
            if name == "package_name":
                return self.package_name
            raise AttributeError(name)

    class DslResult:
        def __init__(self, dsl="(event)", revision="rev1", warnings=()):
            self.dsl = dsl
            self.revision = revision
            self.warnings = list(warnings)

        def get_editor_property(self, name):
            return getattr(self, name)

    class BlueprintDslToolset:
        calls = []

        def call_method(self, fn, args=(), kwargs=None):
            BlueprintDslToolset.calls.append((fn, args))
            if fn == "Read":
                return DslResult(dsl="(event `BeginPlay`)", revision="abc123")
            if fn in ("Write", "Edit"):
                return DslResult(dsl="(event `BeginPlay`)", revision="def456", warnings=[])
            if fn == "FindNodeReferences":
                return "`PhysicsHandleComponent.GrabComponentAtLocationWithRotation`"
            raise ValueError(f"Unknown method {fn}")

    state = {
        "actors": [],
        "selected": [],
        "undo_stack": [],
        "transactions": [],
        "in_pie": False,
        "next_id": 1,
        "trace_fn": None,
        "bp_registry": [],
        "loaded_objects": {},
        "dirty_content": [],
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
            return "FirstPersonMap"

        def get_package(self):
            return Object("FirstPersonMap", "/Game/FirstPerson/Maps/FirstPersonMap")

    class EditorActorSubsystem:
        def get_all_level_actors(self):
            return list(state["actors"])

        def get_selected_level_actors(self):
            return list(state["selected"])

        def set_selected_level_actors(self, actors):
            state["selected"] = list(actors)

        def spawn_actor_from_object(self, obj, loc, rot=None):
            state["next_id"] += 1
            a = StaticMeshActor(f"Actor_{state['next_id']}", location=(loc.x, loc.y, loc.z))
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

    class LevelEditorSubsystem:
        def is_in_play_in_editor(self):
            return state["in_pie"]

    class StaticMeshEditorSubsystem:
        def get_convex_collision_count(self, sm):
            return getattr(sm, "_convex", 0)

        def get_simple_collision_count(self, _sm):
            return 0

        def set_convex_decomposition_collisions(self, sm, *_args):
            sm._convex = 4
            return True

        def get_collision_complexity(self, sm):
            return sm.body_setup.collision_trace_flag

        def set_collision_complexity(self, sm, flag):
            sm.body_setup.collision_trace_flag = flag
            return True

    class AssetRegistry:
        def get_assets_by_class(self, _path, _rec=True):
            return list(state["bp_registry"])

    class AssetRegistryHelpers:
        @staticmethod
        def get_asset_registry():
            return AssetRegistry()

    class EditorAssetLibrary:
        @staticmethod
        def save_asset(path):
            state.setdefault("saved_assets", []).append(path)
            return True

        @staticmethod
        def load_asset(path):
            return state["assets"].get(path)

        @staticmethod
        def load_blueprint_class(path):
            return None

        @staticmethod
        def does_asset_exist(path):
            return path in state["assets"]

    class EditorLoadingAndSavingUtils:
        @staticmethod
        def get_dirty_map_packages():
            return []

        @staticmethod
        def get_dirty_content_packages():
            return list(state["dirty_content"])

    class BlueprintEditorLibrary:
        @staticmethod
        def compile_blueprint(bp):
            return True

    class WorldPartitionBlueprintLibrary:
        @staticmethod
        def get_data_layer_manager(_w):
            return None

    class Paths:
        @staticmethod
        def project_dir():
            return "C:/Users/anvil/Documents/Unreal Projects/FPSProject/"

        @staticmethod
        def project_content_dir():
            return "C:/Users/anvil/Documents/Unreal Projects/FPSProject/Content/"

        @staticmethod
        def convert_relative_path_to_full(p):
            return p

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
            return "5.9.0-test"

        @staticmethod
        def line_trace_single(_world, start, end, _chan, _complex, ignore, _dbg, _self):
            if state["trace_fn"] is not None:
                res = state["trace_fn"](start, end, list(ignore))
                if res is not None:
                    loc, hit_actor = res
                    return HitResult(Vector(*loc), hit_actor)
                return None
            if end.z < start.z and start.z >= 0.0 >= end.z:
                return HitResult(Vector(start.x, start.y, 0.0), Actor("Floor", (0, 0, -5), (5000, 5000, 5)))
            return None

        @staticmethod
        def execute_console_command(_world, cmd):
            if cmd == "TRANSACTION UNDO" and state["undo_stack"]:
                prev = state["undo_stack"].pop()
                kept = [a for a in state["actors"] if getattr(a, "non_transactional", False)]
                prev_keys = {a._guid.to_string() for a in prev}
                state["actors"] = prev + [a for a in kept if a._guid.to_string() not in prev_keys]

    _subsystems = {
        EditorActorSubsystem: EditorActorSubsystem(),
        UnrealEditorSubsystem: UnrealEditorSubsystem(),
        LevelEditorSubsystem: LevelEditorSubsystem(),
        StaticMeshEditorSubsystem: StaticMeshEditorSubsystem(),
    }

    _cdo_map = {BlueprintDslToolset: BlueprintDslToolset()}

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
    u.TraceTypeQuery = TraceTypeQuery
    u.DrawDebugTrace = DrawDebugTrace
    u.MaterialDomain = MaterialDomain
    u.LightUnits = LightUnits
    u.BlueprintStatus = BlueprintStatus
    u.CollisionTraceFlag = CollisionTraceFlag
    u.ComponentMobility = ComponentMobility
    u.StaticMeshEditorSubsystem = StaticMeshEditorSubsystem
    u.Object = Object
    u.Blueprint = Blueprint
    u.StaticMesh = StaticMesh
    u.MaterialInterface = MaterialInterface
    u.Material = Material
    u.MaterialInstanceConstant = MaterialInstanceConstant
    u.ActorComponent = ActorComponent
    u.PrimitiveComponent = PrimitiveComponent
    u.ShapeComponent = ShapeComponent
    u.LightComponent = LightComponent
    u.StaticMeshComponent = StaticMeshComponent
    u.DynamicMeshComponent = DynamicMeshComponent
    u.InstancedStaticMeshComponent = InstancedStaticMeshComponent
    u.CapsuleComponent = CapsuleComponent
    u.BillboardComponent = BillboardComponent
    u.Actor = Actor
    u.StaticMeshActor = StaticMeshActor
    u.WorldSettings = WorldSettings
    u.PointLight = PointLight
    u.SpotLight = SpotLight
    u.RectLight = RectLight
    u.DirectionalLight = DirectionalLight
    for _env_cls in (
        "SkyLight", "SkyAtmosphere", "VolumetricCloud", "ExponentialHeightFog",
        "PlayerStart", "InstancedFoliageActor", "MaterialEditingLibrary",
        "AssetToolsHelpers",
    ):
        setattr(u, _env_cls, type(_env_cls, (Actor,), {"_cls_name": _env_cls}))
    u.TopLevelAssetPath = TopLevelAssetPath
    u.AssetData = AssetData
    u.AssetRegistryHelpers = AssetRegistryHelpers
    u.BlueprintDslToolset = BlueprintDslToolset
    u.BlueprintEditorLibrary = BlueprintEditorLibrary
    u.EditorActorSubsystem = EditorActorSubsystem
    u.UnrealEditorSubsystem = UnrealEditorSubsystem
    u.LevelEditorSubsystem = LevelEditorSubsystem
    u.EditorAssetLibrary = EditorAssetLibrary
    u.EditorLoadingAndSavingUtils = EditorLoadingAndSavingUtils
    u.WorldPartitionBlueprintLibrary = WorldPartitionBlueprintLibrary
    u.Paths = Paths
    u.SystemLibrary = SystemLibrary
    u.get_editor_subsystem = lambda cls: _subsystems[cls]
    u.get_default_object = lambda cls: _cdo_map[cls]
    u.find_object = lambda _outer, full_path: state["loaded_objects"].get(full_path)
    u.load_asset = EditorAssetLibrary.load_asset
    u._state = state
    return u


fake_unreal = _make_fake_unreal()
sys.modules["unreal"] = fake_unreal

import ue_buttons  # noqa: E402
from ue_buttons import _state, _ue, router  # noqa: E402

_state.DEV_RELOAD = False
_ue.resolve_asset_path = lambda q, classes=None: (
    (q, []) if str(q).startswith("/") else fake_unreal._state["asset_paths"].get(q, (None, []))
)


class TestUEButtonsRuntime(unittest.TestCase):
    def setUp(self):
        st = fake_unreal._state
        st["actors"].clear()
        st["selected"].clear()
        st["undo_stack"].clear()
        st["transactions"].clear()
        st["bp_registry"].clear()
        st["loaded_objects"].clear()
        st["dirty_content"].clear()
        st["in_pie"] = False
        st["trace_fn"] = None
        st["next_id"] = 1
        fake_unreal.BlueprintDslToolset.calls.clear()
        _state.reset_level_state()
        _state._counter[0] = 0
        _state.level_stamp[0] = "FirstPersonMap"
        _state.ue_version_checked = True

    def test_inline_exec_autotag_stdout_history(self):
        res = router.handle("exec", {
            "label": "spawn_box",
            "code": (
                "assert __name__ == '__main__'\n"
                "a = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)"
                ".spawn_actor_from_object(None, unreal.Vector(0, 0, 50.5))\n"
                "a.set_actor_label('TestBox')\n"
                "print('hello from exec')\n"
            ),
        })
        self.assertTrue(res["success"], res)
        self.assertEqual(res["executed"], "spawn_box")
        self.assertEqual(res["op"], "op001")
        self.assertIn("hello from exec", res["stdout"])
        self.assertIn("TestBox", res["auto_tagged"])
        self.assertIn("TestBox", res["added"])
        self.assertEqual(len(_state.history), 1)
        self.assertEqual(res["validate"]["passed"], True)

    def test_path_exec_sets_file_and_sys_path(self):
        with tempfile.TemporaryDirectory() as td:
            (Path(td) / "local_mod.py").write_text("VAL = 42\n", encoding="utf-8")
            script = Path(td) / "run_me.py"
            script.write_text("import local_mod\nprint(__file__, local_mod.VAL)\n", encoding="utf-8")
            res = router.handle("exec", {"path": str(script)})
            self.assertTrue(res["success"], res)
            self.assertIn(str(script.resolve()), res["stdout"])
            self.assertIn("42", res["stdout"])
            self.assertIsNone(res["op"])
            self.assertEqual(len(_state.history), 0)

    def test_dry_run_and_exception_rollback(self):
        res = router.handle("exec", {
            "label": "preview",
            "dry_run": True,
            "code": "ueb.spawn_asset('SM_Crate', 'TempCrate', location=(0, 0, 50.5))\n",
        })
        self.assertTrue(res["success"])
        self.assertTrue(res["dry_run"])
        self.assertTrue(res["rolled_back"])
        self.assertEqual(fake_unreal._state["actors"], [])

        err = router.handle("exec", {
            "label": "boom",
            "code": (
                "ueb.spawn_asset('SM_Crate', 'Doomed', location=(0, 0, 50))\n"
                "raise RuntimeError('kaboom')\n"
            ),
        })
        self.assertFalse(err["success"])
        self.assertIn("RuntimeError: kaboom", err["error"])
        self.assertTrue(err["rolled_back"])
        self.assertEqual(fake_unreal._state["actors"], [])

    def test_exception_before_mutation_does_not_undo_previous_commit(self):
        r1 = router.handle("exec", {
            "label": "keep_me",
            "code": "ueb.spawn_asset('SM_Crate', 'Keeper', location=(0, 0, 50.5))\n",
        })
        self.assertTrue(r1["success"], r1)
        r2 = router.handle("exec", {
            "label": "lookup_fail",
            "code": "ueb.actor('DoesNotExist')\n",
        })
        self.assertFalse(r2["success"])
        self.assertEqual([a.get_actor_label() for a in fake_unreal._state["actors"]], ["Keeper"])

    def test_strict_validation_rolls_back_floating_actor(self):
        res = router.handle("exec", {
            "label": "float_strict",
            "strict": True,
            "code": "ueb.spawn_asset('SM_Crate', 'FloatingCrate', location=(0, 0, 500))\n",
        })
        self.assertFalse(res["success"])
        self.assertIn("strict validation failed", res["error"])
        self.assertTrue(res["rolled_back"])
        self.assertEqual(fake_unreal._state["actors"], [])

    def test_non_transactional_survivor_disclosed(self):
        res = router.handle("exec", {
            "label": "survivor",
            "dry_run": True,
            "code": (
                "a = ueb.spawn_asset('SM_Crate', 'StubbornMesh', location=(0, 0, 50.5))\n"
                "a.non_transactional = True\n"
            ),
        })
        self.assertFalse(res["rolled_back"])
        self.assertEqual(res["rollback_survivors"], ["StubbornMesh"])

    def test_deletion_triggers_oppenheimer_flag(self):
        sun = fake_unreal.DirectionalLight("Sun", location=(0, 0, 500))
        fake_unreal._state["actors"].append(sun)
        res = router.handle("exec", {
            "label": "delete_sun",
            "code": "unreal.get_editor_subsystem(unreal.EditorActorSubsystem).destroy_actor(ueb.actor('Sun'))\n",
        })
        self.assertIn("Sun", res["removed"])
        self.assertIn("OPPENHEIMER", res["flag"])

    def test_external_mutation_interlock_blocks_and_acknowledges(self):
        r1 = router.handle("exec", {
            "label": "spawn_crate",
            "code": "ueb.spawn_asset('SM_Crate', 'CrateA', location=(0, 0, 50.5))\n",
        })
        self.assertTrue(r1["success"], r1)

        fake_unreal._state["actors"][0].set_actor_location(fake_unreal.Vector(250, 0, 50.5))

        r2 = router.handle("exec", {
            "label": "second_phase",
            "code": "ueb.spawn_asset('SM_Crate', 'CrateB', location=(200, 0, 50.5))\n",
        })
        self.assertFalse(r2["success"])
        self.assertTrue(r2["world_locked"])
        self.assertIn("WORLD STATE CHANGED EXTERNALLY", r2["error"])

        ch = router.handle("history", {"op": "changes"})
        self.assertTrue(ch["locked"])
        self.assertEqual(ch["changed"][0]["label"], "CrateA")

        ack = router.handle("history", {"op": "acknowledge"})
        self.assertTrue(ack["acknowledged"])

        r3 = router.handle("exec", {
            "label": "second_phase",
            "code": "ueb.spawn_asset('SM_Crate', 'CrateB', location=(500, 0, 50.5))\n",
        })
        self.assertTrue(r3["success"], r3)
        self.assertIn("CrateB", r3["added"])

    def test_non_ueb_actors_validated_and_expect_tripwires(self):
        ws = fake_unreal.WorldSettings("WorldSettings", location=(0, 0, 0), extent=(0, 0, 0))
        wall = fake_unreal.StaticMeshActor("ArenaWall", location=(0, 0, 50.5), extent=(50, 50, 50))
        floating_pickup = fake_unreal.StaticMeshActor("RiflePickup", location=(300, 0, 250), extent=(20, 20, 20))
        fake_unreal._state["actors"].extend([ws, wall, floating_pickup])

        vr = router.handle("validate", {"op": "run"})
        self.assertFalse(vr["validate"]["passed"])
        self.assertIn("RiflePickup", vr["validate"]["line"])

        exp = router.handle("validate", {
            "op": "expect", "a": "RiflePickup", "b": "ground", "check": "ground",
            "reason": "hovering FPS weapon pickup",
        })
        self.assertTrue(exp["success"])
        vr2 = router.handle("validate", {"op": "run"})
        self.assertTrue(vr2["validate"]["passed"])

        zf = router.handle("validate", {
            "op": "expect", "a": "A", "b": "B", "check": "z_fight", "reason": "nope",
        })
        self.assertIn("error", zf)

    def test_sky_sphere_and_edge_touch_do_not_false_flag(self):
        sky = fake_unreal.StaticMeshActor("SM_SkySphere", location=(0, 0, 0), extent=(1600000, 1600000, 1600000))
        sky._components[0].static_mesh = fake_unreal.StaticMesh("SM_SkySphere", "/Engine/EngineSky/SM_SkySphere.SM_SkySphere")
        a = fake_unreal.StaticMeshActor("BlockA", location=(-150, 0, 100.5), extent=(150, 100, 100))
        b = fake_unreal.StaticMeshActor("BlockB", location=(149.99999, 0, 100.5), extent=(150, 100, 100))
        fake_unreal._state["actors"].extend([sky, a, b])

        vr = router.handle("validate", {"op": "run"})
        self.assertTrue(vr["validate"]["passed"], vr["validate"]["line"])

    def test_ground_check_handles_hollow_rim_and_indoor_ceiling(self):
        top_crate = fake_unreal.StaticMeshActor("TopCrate", location=(0, 0, 75.5), extent=(30, 20, 12))
        floor = fake_unreal.StaticMeshActor("Floor", location=(0, 0, -5), extent=(500, 500, 5))
        rim = fake_unreal.StaticMeshActor("BottomCrateRim", location=(0, 0, 51), extent=(30, 20, 12))
        ceiling = fake_unreal.StaticMeshActor("Ceiling", location=(0, 0, 350), extent=(500, 500, 10))
        fake_unreal._state["actors"].extend([top_crate, floor, rim, ceiling])

        def trace_fn(start, end, ignore):
            if end.z < start.z:
                if start.z >= 360.0:
                    return (start.x, start.y, 360.0), ceiling
                if abs(start.x) < 1.0 and abs(start.y) < 1.0:
                    return (start.x, start.y, 0.0), floor
                return (start.x, start.y, 63.0), rim
            return None

        fake_unreal._state["trace_fn"] = trace_fn
        vr = router.handle("validate", {"op": "run", "targets": "TopCrate"})
        self.assertTrue(vr["validate"]["passed"], vr["validate"]["line"])

    def test_pie_guard_and_level_status(self):
        fake_unreal._state["in_pie"] = True
        self.assertIn("PIE", router.handle("exec", {"code": "print(1)"}).get("error", ""))
        st = router.handle("level", {"op": "status"})
        self.assertTrue(st["success"])
        self.assertTrue(st["in_pie"])

    def test_helpers_spawn_light_units_rest_on_snap_flush_selection_bp_dsl(self):
        wall = fake_unreal.StaticMeshActor("Wall", location=(100, 0, 100), extent=(10, 200, 200))
        sign = fake_unreal.StaticMeshActor("WallSign", location=(0, 0, 100), extent=(10, 40, 20))
        fake_unreal._state["actors"].extend([wall, sign])
        fake_unreal._state["selected"] = [sign]

        def trace_fn(start, end, ignore):
            if end.x > start.x:
                return (90.0, start.y, start.z), wall
            if end.z < start.z and start.z >= 0.0 >= end.z:
                return (start.x, start.y, 0.0), fake_unreal.Actor("Floor", (0, 0, -5), (5000, 5000, 5))
            return None

        fake_unreal._state["trace_fn"] = trace_fn

        res = router.handle("exec", {
            "label": "helpers_combo",
            "validate": False,
            "code": (
                "assert len(ueb.selection()) == 1 and ueb.selection()[0].get_actor_label() == 'WallSign'\n"
                "sn = ueb.snap_flush('WallSign', '+X', offset=0.2)\n"
                "assert sn['hit_actor'] == 'Wall'\n"
                "base = ueb.spawn_asset('SM_Crate', 'Base', location=(0, 0, 50.5))\n"
                "top = ueb.spawn_asset('SM_Crate', 'Top', location=(0, 0, 400.0))\n"
                "ueb.rest_on(top, target=base)\n"
                "assert abs(ueb.bounds(top)['min'][2] - ueb.bounds(base)['max'][2]) < 1e-4\n"
                "ueb.set_material(base, 'M_Grime', slot=0)\n"
                "pt = ueb.spawn_light('point', 'BayPoint', (0, 0, 250), temperature=4200)\n"
                "lc = pt.get_editor_property('light_component')\n"
                "assert lc.intensity == 40.0 and lc.intensity_units == unreal.LightUnits.CANDELAS\n"
                "sun = ueb.spawn_light('directional', 'SunLight', (0, 0, 500))\n"
                "assert sun.get_editor_property('light_component').intensity == 6.0\n"
                "sp = ueb.spawn_light('spot', 'SpotL', (0, 0, 250), intensity=1200, units='lumens')\n"
                "assert sp.get_editor_property('light_component').intensity_units == unreal.LightUnits.LUMENS\n"
                "rd = ueb.read_bp_dsl('/Game/FirstPerson/Blueprints/BP_FirstPersonCharacter')\n"
                "assert rd['revision'] == 'abc123'\n"
                "wr = ueb.write_bp_dsl('/Game/FirstPerson/Blueprints/BP_FirstPersonCharacter', '(event)')\n"
                "assert wr['revision'] == 'def456'\n"
                "ed = ueb.edit_bp_dsl('/Game/FirstPerson/Blueprints/BP_FirstPersonCharacter', [], 'abc123')\n"
                "assert ed['revision'] == 'def456'\n"
                "fn = ueb.find_bp_nodes('/Game/FirstPerson/Blueprints/BP_FirstPersonCharacter', 'Grab')\n"
                "assert 'GrabComponentAtLocationWithRotation' in fn\n"
            ),
        })
        self.assertTrue(res["success"], res)
        self.assertEqual([c[0] for c in fake_unreal.BlueprintDslToolset.calls], ["Read", "Write", "Edit", "FindNodeReferences"])

    def test_set_physics_fixes_complex_as_simple_and_configures_body(self):
        crate = fake_unreal.StaticMeshActor("PhysCrate", location=(0, 0, 50.5), extent=(30, 20, 12))
        crate._components[0].static_mesh = fake_unreal.StaticMesh(
            "SM_USD_Crate",
            "/Game/SimReady/SM_USD_Crate.SM_USD_Crate",
            ctf=fake_unreal.CollisionTraceFlag.CTF_USE_COMPLEX_AS_SIMPLE,
            convex=0,
        )
        fake_unreal._state["actors"].append(crate)
        res = router.handle("exec", {
            "label": "enable_physics",
            "validate": False,
            "code": (
                "r = ueb.set_physics('PhysCrate', mass_kg=8.0, linear_damping=0.2, angular_damping=0.3, ccd=True)\n"
                "assert r['mesh_collision_fixed'] is True\n"
            ),
        })
        self.assertTrue(res["success"], res)
        smc = crate._components[0]
        self.assertEqual(smc.static_mesh._convex, 4)
        self.assertEqual(smc.static_mesh.body_setup.collision_trace_flag, fake_unreal.CollisionTraceFlag.CTF_USE_DEFAULT)
        self.assertEqual(smc.mobility, fake_unreal.ComponentMobility.MOVABLE)
        self.assertEqual(smc.collision_profile, "PhysicsActor")
        self.assertTrue(smc.simulate_physics)
        self.assertEqual(smc.mass_kg, 8.0)

    def test_validate_glob_and_tag_selectors(self):
        good = fake_unreal.StaticMeshActor("WH_Crate_1", location=(0, 0, 50.5), extent=(30, 20, 50), tags=["ueb", "wh"])
        bad = fake_unreal.StaticMeshActor("Template_Float", location=(500, 0, 300), extent=(30, 20, 50))
        fake_unreal._state["actors"].extend([good, bad])

        vr_glob = router.handle("validate", {"op": "run", "targets": "WH_*"})
        self.assertTrue(vr_glob["validate"]["passed"], vr_glob)
        self.assertEqual(vr_glob["validate"]["checked"], 1)

        vr_tag = router.handle("validate", {"op": "run", "targets": "tag:wh"})
        self.assertTrue(vr_tag["validate"]["passed"], vr_tag)
        self.assertEqual(vr_tag["validate"]["checked"], 1)

        vr_none = router.handle("validate", {"op": "run", "targets": "NOPE_*"})
        self.assertIsNone(vr_none["validate"]["passed"])
        self.assertIn("matched 0 actors", vr_none["validate"]["line"])

    def test_level_status_runtime_hash_and_budget_bg_throttle(self):
        st = router.handle("level", {"op": "status"})
        self.assertTrue(st["success"])
        self.assertTrue(isinstance(st.get("runtime_hash"), str) and len(st["runtime_hash"]) == 12)

        from ue_buttons import lint as runtimelint
        _state.lint_frames = [0.125] * 20
        findings = runtimelint._budget_findings({"budget_ms": 16.6})
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0]["severity"], "warning")
        self.assertTrue(findings[0]["stats"]["background_throttled"])

    def test_scan_broken_blueprints_checks_loaded_game_bps(self):
        from ue_buttons import lint as runtimelint
        bp_pkg = "/Game/FirstPerson/Blueprints/BP_FirstPersonCharacter"
        bp_obj = fake_unreal.Blueprint("BP_FirstPersonCharacter", f"{bp_pkg}.BP_FirstPersonCharacter",
                                       status=fake_unreal.BlueprintStatus.BS_ERROR)
        fake_unreal._state["bp_registry"].append(fake_unreal.AssetData(bp_pkg, "BP_FirstPersonCharacter"))
        fake_unreal._state["loaded_objects"][f"{bp_pkg}.BP_FirstPersonCharacter"] = bp_obj
        fake_unreal._state["dirty_content"].append(fake_unreal.Object("BP_FirstPersonCharacter", bp_pkg))
        # Override get_name on dirty pkg object to return package name
        fake_unreal._state["dirty_content"][0].get_name = lambda: bp_pkg

        broken = runtimelint._scan_broken_blueprints()
        self.assertEqual(len(broken), 1)
        self.assertIn("BP_FirstPersonCharacter", broken[0]["summary"])

    def test_validate_large_map_sweep_prune_and_plugin_material_resolve(self):
        from ue_buttons import runner as ueb_runner

        for i in range(600):
            fake_unreal._state["actors"].append(
                fake_unreal.StaticMeshActor(f"Prop_{i:03d}", location=(i * 250.0, 0.0, 50.5), extent=(40, 40, 50))
            )
        fake_unreal._state["actors"].append(
            fake_unreal.StaticMeshActor("Prop_Overlap", location=(510.0, 0.0, 50.5), extent=(40, 40, 50))
        )
        t0 = time.monotonic()
        vr = router.handle("validate", {"op": "run", "targets": "Prop_Overlap,Prop_002"})
        elapsed = time.monotonic() - t0
        self.assertLess(elapsed, 1.0, f"validate took too long on 600 actors: {elapsed:.2f}s")
        self.assertFalse(vr["validate"]["passed"])
        self.assertEqual(len(vr["validate"]["penetration"]["new"]), 1)

        fake_unreal._state["assets"]["/USDCore/Materials/UsdPreviewSurface"] = fake_unreal.Material(
            "UsdPreviewSurface", "/USDCore/Materials/UsdPreviewSurface"
        )
        mat, mpath = ueb_runner._resolve_material("/USDCore/Materials/UsdPreviewSurface")
        self.assertIsNotNone(mat)
        self.assertEqual(mpath, "/USDCore/Materials/UsdPreviewSurface")

    def test_solid_bounds_and_leveldiff_skips_billboard_and_hism_noise(self):
        from ue_buttons import leveldiff

        door = fake_unreal.Actor("BP_Door", location=(0, 0, 150), extent=(500, 500, 250))
        door._cls_name = "BP_DoorFrame_C"
        bb = fake_unreal.BillboardComponent("BillboardComponent_1")
        door._components.append(bb)
        nearby = fake_unreal.StaticMeshActor("NearbyCrate", location=(260, 0, 50.5), extent=(40, 40, 50))

        forest = fake_unreal.Actor("FR_HISM_Pines", location=(0, 0, 0), extent=(100, 100, 100), tags=["substrate"])
        hism = fake_unreal.InstancedStaticMeshComponent("HISM_Pine")
        hism._instances = 50
        hism.instancing_random_seed = 101
        forest._components = [hism]

        fake_unreal._state["actors"].extend([door, nearby, forest])

        fake_unreal.SystemLibrary.get_component_bounds = staticmethod(
            lambda _c: (fake_unreal.Vector(0, 0, 150.5), fake_unreal.Vector(50, 100, 150), 180.0)
        )
        try:
            vr = router.handle("validate", {"op": "run", "targets": "BP_Door,NearbyCrate"})
            self.assertTrue(vr["validate"]["passed"], vr["validate"]["line"])
        finally:
            delattr(fake_unreal.SystemLibrary, "get_component_bounds")

        # Mutating BillboardComponent, HISM instancing_random_seed, or async HISM bounds must NOT diff!
        s0 = leveldiff.snapshot()
        bb.sprite_scale = 2.5
        hism.instancing_random_seed = 9999
        forest._extent = fake_unreal.Vector(4200, 4200, 1200)
        s1 = leveldiff.snapshot()
        self.assertEqual(leveldiff.diff(s0, s1)["changed"], [])

        # Adding real instances synchronously MUST diff via instance_count!
        hism._instances = 55
        s2 = leveldiff.snapshot()
        ch = leveldiff.diff(s1, s2)["changed"]
        self.assertEqual(len(ch), 1)
        self.assertEqual(ch[0]["label"], "FR_HISM_Pines")
        self.assertEqual(ch[0]["fields"][0]["path"], "comp:HISM_Pine/instance_count")


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(TestUEButtonsRuntime)
    res = unittest.TextTestRunner(verbosity=2).run(suite)
    sys.exit(0 if res.wasSuccessful() else 1)
