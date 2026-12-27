"""Unit tests for ue-buttons 2.0 runtime (`exec`, `validate`, `scene`, `history`, `feel`, `level`).

Runs the real runtime modules (`_state`, `_ue`, `leveldiff`, `history_ops`, `validate`,
`render`, `relational`, `deixis`, `scene_ops`, `level`, `runner`, `dispatch`) against
an in-memory fake `unreal` environment with zero live UE dependency.
"""
import copy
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

    class MaterialDomain:
        MD_SURFACE = "MD_SURFACE"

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
        def get_instance_count(self):
            return 0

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
                Vector(self._extent.x * self._scale.x,
                       self._extent.y * self._scale.y,
                       self._extent.z * self._scale.z),
            )

        def is_temporarily_hidden_in_editor(self):
            return False

        def get_attach_parent_actor(self):
            return None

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

    class StaticMeshActor(Actor):
        _cls_name = "StaticMeshActor"

    class DynamicMeshActor(Actor):
        _cls_name = "DynamicMeshActor"

    class PCGVolume(Actor):
        _cls_name = "PCGVolume"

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
            return []

    class WorldPartitionBlueprintLibrary:
        @staticmethod
        def get_data_layer_manager(_w):
            return None

    class Paths:
        @staticmethod
        def project_dir():
            return "C:/Users/anvil/Documents/Unreal Projects/FPSProject/"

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
            return "5.8.0-test"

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
    u.MaterialDomain = MaterialDomain
    u.CollisionTraceFlag = CollisionTraceFlag
    u.ComponentMobility = ComponentMobility
    u.StaticMeshEditorSubsystem = StaticMeshEditorSubsystem
    u.Object = Object
    u.StaticMesh = StaticMesh
    u.MaterialInterface = MaterialInterface
    u.Material = Material
    u.MaterialInstanceConstant = MaterialInstanceConstant
    u.ActorComponent = ActorComponent
    u.PrimitiveComponent = PrimitiveComponent
    u.ShapeComponent = ShapeComponent
    u.LightComponent = LightComponent
    u.DecalComponent = DecalComponent
    u.StaticMeshComponent = StaticMeshComponent
    u.DynamicMeshComponent = DynamicMeshComponent
    u.InstancedStaticMeshComponent = InstancedStaticMeshComponent
    u.CapsuleComponent = CapsuleComponent
    u.BillboardComponent = BillboardComponent
    u.Actor = Actor
    u.StaticMeshActor = StaticMeshActor
    u.DynamicMeshActor = DynamicMeshActor
    u.PCGVolume = PCGVolume
    u.WorldSettings = WorldSettings
    u.PointLight = PointLight
    u.SpotLight = SpotLight
    u.RectLight = RectLight
    u.DirectionalLight = DirectionalLight
    for _env_cls in (
        "SkyLight", "SkyAtmosphere", "VolumetricCloud", "ExponentialHeightFog",
        "PlayerStart", "InstancedFoliageActor", "MaterialEditingLibrary",
        "AssetToolsHelpers", "BlueprintEditorLibrary",
    ):
        setattr(u, _env_cls, type(_env_cls, (Actor,), {"_cls_name": _env_cls}))
    u.DecalActor = DecalActor
    u.EditorActorSubsystem = EditorActorSubsystem
    u.UnrealEditorSubsystem = UnrealEditorSubsystem
    u.LevelEditorSubsystem = LevelEditorSubsystem
    u.EditorAssetLibrary = EditorAssetLibrary
    u.EditorLoadingAndSavingUtils = EditorLoadingAndSavingUtils
    u.WorldPartitionBlueprintLibrary = WorldPartitionBlueprintLibrary
    u.Paths = Paths
    u.SystemLibrary = SystemLibrary
    u.get_editor_subsystem = lambda cls: _subsystems[cls]
    u.load_asset = EditorAssetLibrary.load_asset
    u._state = state
    return u


fake_unreal = _make_fake_unreal()
sys.modules["unreal"] = fake_unreal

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
from ue_buttons import _state, asset as assetmod, router  # noqa: E402

_state.DEV_RELOAD = False
assetmod._resolve_asset_path = lambda q, classes=None: fake_unreal._state["asset_paths"].get(q, (None, []))


class TestUEButtons2Runtime(unittest.TestCase):
    def setUp(self):
        st = fake_unreal._state
        st["actors"].clear()
        st["selected"].clear()
        st["undo_stack"].clear()
        st["transactions"].clear()
        st["in_pie"] = False
        st["trace_fn"] = None
        st["next_id"] = 1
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
        # Exception with zero mutations must NOT pop keep_me!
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

        # Simulate a human moving CrateA in the UE viewport outside the MCP server.
        fake_unreal._state["actors"][0].set_actor_location(fake_unreal.Vector(250, 0, 50.5))

        # Next exec must be blocked by the interlock.
        r2 = router.handle("exec", {
            "label": "second_phase",
            "code": "ueb.spawn_asset('SM_Crate', 'CrateB', location=(200, 0, 50.5))\n",
        })
        self.assertFalse(r2["success"])
        self.assertTrue(r2["world_locked"])
        self.assertIn("WORLD STATE CHANGED EXTERNALLY", r2["error"])

        # Inspect changes & acknowledge.
        ch = router.handle("history", {"op": "changes"})
        self.assertTrue(ch["locked"])
        self.assertEqual(ch["changed"][0]["label"], "CrateA")

        ack = router.handle("history", {"op": "acknowledge"})
        self.assertTrue(ack["acknowledged"])

        # Now exec succeeds cleanly.
        r3 = router.handle("exec", {
            "label": "second_phase",
            "code": "ueb.spawn_asset('SM_Crate', 'CrateB', location=(500, 0, 50.5))\n",
        })
        self.assertTrue(r3["success"], r3)
        self.assertIn("CrateB", r3["added"])

    def test_non_ueb_fps_template_actors_validated_and_listed(self):
        # Pre-existing untagged FPS Template actors + engine scaffolding.
        ws = fake_unreal.WorldSettings("WorldSettings", location=(0, 0, 0), extent=(0, 0, 0))
        wall = fake_unreal.StaticMeshActor("ArenaWall", location=(0, 0, 50.5), extent=(50, 50, 50))
        floating_pickup = fake_unreal.StaticMeshActor("RiflePickup", location=(300, 0, 250), extent=(20, 20, 20))
        fake_unreal._state["actors"].extend([ws, wall, floating_pickup])

        # scene tree hides WorldSettings scaffolding but lists both untagged level actors.
        tr = router.handle("scene", {"op": "tree"})
        self.assertEqual(tr["shown"], 2)
        self.assertEqual(tr["scaffold_hidden"], 1)

        # validate op=run catches the untagged floating pickup!
        vr = router.handle("validate", {"op": "run"})
        self.assertFalse(vr["validate"]["passed"])
        self.assertIn("RiflePickup", vr["validate"]["line"])

        # Expect intent silences it cleanly; z_fight stays rejected.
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
        # Touches BlockA along X=-0.00001 (float noise) with same Z=[0.5, 200.5] — NOT a z-fight!
        b = fake_unreal.StaticMeshActor("BlockB", location=(149.99999, 0, 100.5), extent=(150, 100, 100))
        fake_unreal._state["actors"].extend([sky, a, b])

        vr = router.handle("validate", {"op": "run"})
        self.assertTrue(vr["validate"]["passed"], vr["validate"]["line"])

    def test_ground_check_handles_hollow_rim_or_slatted_support(self):
        top_crate = fake_unreal.StaticMeshActor("TopCrate", location=(0, 0, 75.5), extent=(30, 20, 12))
        floor = fake_unreal.StaticMeshActor("Floor", location=(0, 0, -5), extent=(500, 500, 5))
        rim = fake_unreal.StaticMeshActor("BottomCrateRim", location=(0, 0, 51), extent=(30, 20, 12))
        fake_unreal._state["actors"].extend([top_crate, floor, rim])

        # Center ray drops through open crate cavity to z=0; inset corners hit crate rim at z=63!
        def trace_fn(start, end, ignore):
            if end.z < start.z:
                if abs(start.x) < 1.0 and abs(start.y) < 1.0:
                    return (start.x, start.y, 0.0), floor
                return (start.x, start.y, 63.0), rim
            return None

        fake_unreal._state["trace_fn"] = trace_fn
        vr = router.handle("validate", {"op": "run", "targets": "TopCrate"})
        self.assertTrue(vr["validate"]["passed"], vr["validate"]["line"])

    def test_indoor_ground_check_ignores_ceiling_overhead(self):
        crate = fake_unreal.StaticMeshActor("IndoorCrate", location=(0, 0, 50.5), extent=(50, 50, 50))
        ceiling = fake_unreal.StaticMeshActor("Ceiling", location=(0, 0, 350), extent=(500, 500, 10))
        floor = fake_unreal.StaticMeshActor("Floor", location=(0, 0, -5), extent=(500, 500, 5))
        fake_unreal._state["actors"].extend([crate, ceiling, floor])

        def trace_fn(start, end, ignore):
            # If ray starts above ceiling (z > 350), hits ceiling! If below ceiling, hits floor at z=0.
            if end.z < start.z:
                if start.z >= 360.0:
                    return (start.x, start.y, 360.0), ceiling
                if start.z >= 0.0 >= end.z:
                    return (start.x, start.y, 0.0), floor
            return None

        fake_unreal._state["trace_fn"] = trace_fn
        vr = router.handle("validate", {"op": "run", "targets": "IndoorCrate"})
        self.assertTrue(vr["validate"]["passed"], vr["validate"]["line"])

    def test_selection_6way_nearby_gaps_and_scene_snap(self):
        sign = fake_unreal.StaticMeshActor("WallSign", location=(0, 0, 100), extent=(10, 40, 20))
        wall = fake_unreal.StaticMeshActor("Wall", location=(100, 0, 100), extent=(10, 200, 200))
        trim = fake_unreal.StaticMeshActor("WallTrim", location=(85, 0, 100), extent=(2, 10, 10))
        fake_unreal._state["actors"].extend([sign, wall, trim])
        fake_unreal._state["selected"] = [sign]

        def trace_fn(start, end, ignore):
            if end.x > start.x:
                hx = 83.0 if abs(start.y) < 1.0 else 90.0
                return (hx, start.y, start.z), (trim if hx == 83.0 else wall)
            return None

        fake_unreal._state["trace_fn"] = trace_fn

        sel = router.handle("scene", {"op": "selection"})
        self.assertEqual(sel["selected"], ["WallSign"])
        nb = sel["entries"][0]["nearby_surfaces"]
        self.assertEqual(nb["+X"]["hit"], "WallTrim")
        self.assertAlmostEqual(nb["+X"]["gap_cm"], 73.0, places=1)

        sn = router.handle("scene", {"op": "snap", "direction": "auto", "offset": 0.2})
        self.assertTrue(sn["success"], sn)
        self.assertEqual(sn["snapped"][0]["hit_actor"], "WallTrim")
        self.assertAlmostEqual(sign.get_actor_bounds()[0].x + 10.0, 82.8, places=1)

    def test_pie_guard_and_level_status(self):
        fake_unreal._state["in_pie"] = True
        self.assertIn("PIE", router.handle("exec", {"code": "print(1)"}).get("error", ""))
        st = router.handle("level", {"op": "status"})
        self.assertTrue(st["success"])
        self.assertTrue(st["in_pie"])

    def test_helpers_spawn_light_decal_rest_on_attach_inspect(self):
        res = router.handle("exec", {
            "label": "helpers_combo",
            "validate": False,
            "code": (
                "base = ueb.spawn_asset('SM_Crate', 'Base', location=(0, 0, 50.5))\n"
                "top = ueb.spawn_asset('SM_Crate', 'Top', location=(0, 0, 400.0))\n"
                "ueb.rest_on(top, target=base)\n"
                "assert abs(ueb.bounds(top)['min'][2] - ueb.bounds(base)['max'][2]) < 1e-4\n"
                "ueb.attach_socket(top, base, 'Hardpoint_A')\n"
                "assert top.attached[0] == 'Base'\n"
                "ueb.set_material(base, 'M_Grime', slot=0)\n"
                "ueb.spawn_light('point', 'BayPoint', (0, 0, 250), intensity=1500, temperature=4200)\n"
                "ueb.spawn_decal('M_Grime', 'OilStain', (50, 50, 2), sort_order=5)\n"
                "info = ueb.inspect('Base')\n"
                "assert info['success'] and info['label'] == 'Base'\n"
                "assert len(ueb.actors('Bay')) == 1\n"
            ),
        })
        self.assertTrue(res["success"], res)
        self.assertEqual(len(res["added"]), 4)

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
        self.assertEqual(
            smc.static_mesh.body_setup.collision_trace_flag,
            fake_unreal.CollisionTraceFlag.CTF_USE_DEFAULT,
        )
        self.assertEqual(smc.mobility, fake_unreal.ComponentMobility.MOVABLE)
        self.assertEqual(smc.collision_profile, "PhysicsActor")
        self.assertTrue(smc.simulate_physics)
        self.assertEqual(smc.mass_kg, 8.0)
        self.assertEqual(smc.linear_damping, 0.2)
        self.assertEqual(smc.angular_damping, 0.3)
        self.assertTrue(smc.use_ccd)
        self.assertIn("/Game/SimReady/SM_USD_Crate", fake_unreal._state.get("saved_assets", []))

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

    def test_level_status_includes_runtime_hash_and_budget_detects_bg_throttle(self):
        st = router.handle("level", {"op": "status"})
        self.assertTrue(st["success"])
        self.assertTrue(isinstance(st.get("runtime_hash"), str) and len(st["runtime_hash"]) == 12)

        from ue_buttons import lint as runtimelint
        from ue_buttons import _state as ueb_state
        ueb_state.lint_frames = [0.125] * 20
        findings = runtimelint._budget_findings({"budget_ms": 16.6})
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0]["severity"], "warning")
        self.assertTrue(findings[0]["stats"]["background_throttled"])

    def test_validate_large_map_sweep_prune_and_plugin_material_resolve(self):
        import time
        from ue_buttons import runner as ueb_runner

        # 600 spaced props + 1 overlapping pair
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

        # Plugin path material resolution (/USDCore/...)
        fake_unreal._state["assets"]["/USDCore/Materials/UsdPreviewSurface"] = fake_unreal.Material(
            "UsdPreviewSurface", "/USDCore/Materials/UsdPreviewSurface"
        )
        mat, mpath = ueb_runner._resolve_material("/USDCore/Materials/UsdPreviewSurface")
        self.assertIsNotNone(mat)
        self.assertEqual(mpath, "/USDCore/Materials/UsdPreviewSurface")

    def test_solid_bounds_ignores_trigger_box_and_leveldiff_skips_billboard(self):
        from ue_buttons import leveldiff

        door = fake_unreal.Actor("BP_Door", location=(0, 0, 150), extent=(500, 500, 250))
        door._cls_name = "BP_DoorFrame_C"
        bb = fake_unreal.BillboardComponent("BillboardComponent_1")
        door._components.append(bb)
        nearby = fake_unreal.StaticMeshActor("NearbyCrate", location=(260, 0, 50.5), extent=(40, 40, 50))
        fake_unreal._state["actors"].extend([door, nearby])

        # Tight solid bounds on the door's StaticMeshComponent: only [-50..+50] in X, Z=[0.5..300.5]
        fake_unreal.SystemLibrary.get_component_bounds = staticmethod(
            lambda _c: (fake_unreal.Vector(0, 0, 150.5), fake_unreal.Vector(50, 100, 150), 180.0)
        )
        try:
            vr = router.handle("validate", {"op": "run", "targets": "BP_Door,NearbyCrate"})
            self.assertTrue(vr["validate"]["passed"], vr["validate"]["line"])
        finally:
            delattr(fake_unreal.SystemLibrary, "get_component_bounds")

        # Mutating BillboardComponent property should not show up in leveldiff
        s0 = leveldiff.snapshot()
        bb.sprite_scale = 2.5
        s1 = leveldiff.snapshot()
        d = leveldiff.diff(s0, s1)
        self.assertEqual(d["changed"], [])


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(TestUEButtons2Runtime)
    res = unittest.TextTestRunner(verbosity=2).run(suite)
    sys.exit(0 if res.wasSuccessful() else 1)
