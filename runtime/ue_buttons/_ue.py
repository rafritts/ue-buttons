"""Thin wrappers over the `unreal` API — cm everywhere, +X forward, +Y right, +Z up."""
import unreal

UEB_TAG = "ueb"

# Engine plumbing / volume classes excluded from default level actor listings and
# spatial validation. Gameplay actors (StaticMeshActor, Blueprints, Lights, PlayerStart,
# Decals, Pawns, Pickups) are first-class regardless of whether they carry `ueb`.
_SCAFFOLD_PREFIXES = (
    "WorldPartition",
    "HLOD",
    "Landscape",
    "AbstractNavData",
    "RecastNavMesh",
    "NavMesh",
    "GameplayDebugger",
)
_SCAFFOLD_EXACT = frozenset({
    "WorldSettings",
    "Brush",
    "LevelBounds",
    "DefaultPhysicsVolume",
    "WorldDataLayers",
    "InstancedFoliageActor",
    "GameModeBase",
    "GameStateBase",
    "PlayerState",
    "GameSession",
    "GameNetworkManager",
    "ParticleEventManager",
    "ChaosDebugDrawActor",
    "SkyAtmosphere",
    "VolumetricCloud",
    "ExponentialHeightFog",
    "PostProcessVolume",
    "LightmassImportanceVolume",
    "Note",
})

_SUBSTRATE_CLASSES = ("Landscape", "LandscapeProxy", "LandscapeStreamingProxy",
                      "InstancedFoliageActor", "PCGVolume")


def actor_subsystem():
    return unreal.get_editor_subsystem(unreal.EditorActorSubsystem)


def editor_world():
    return unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_editor_world()


def game_world():
    """Active PIE game world, or None when not in Play."""
    try:
        gw = unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_game_world()
        if gw is not None:
            return gw
    except Exception:
        pass
    try:
        return unreal.EditorLevelLibrary.get_game_world()
    except Exception:
        return None


def all_actors():
    return actor_subsystem().get_all_level_actors()


def is_scaffold(actor):
    """True for engine/world-partition plumbing that shouldn't clutter level lists or auto-tag."""
    cls = actor.get_class().get_name()
    return cls.startswith(_SCAFFOLD_PREFIXES) or cls in _SCAFFOLD_EXACT


def is_substrate(actor):
    """True for ground/population containers that are traced against rather than validated as props."""
    cls = actor.get_class().get_name()
    if cls in _SUBSTRATE_CLASSES or cls.startswith(("Landscape", "WorldPartitionHLOD")):
        return True
    tags = {str(t) for t in getattr(actor, "tags", [])}
    return "substrate" in tags


def level_actors():
    """All non-scaffolding actors in the current level (works on any UE project/template)."""
    return [a for a in all_actors() if not is_scaffold(a)]


def find_by_label(label):
    for a in all_actors():
        if a.get_actor_label() == label:
            return a
    return None


def bounds(actor):
    """World-space AABB in cm: {center, size, min, max}."""
    origin, extent = actor.get_actor_bounds(False)
    cx, cy, cz = origin.x, origin.y, origin.z
    ex, ey, ez = extent.x, extent.y, extent.z
    return {
        "center": [cx, cy, cz],
        "size": [ex * 2, ey * 2, ez * 2],
        "min": [cx - ex, cy - ey, cz - ez],
        "max": [cx + ex, cy + ey, cz + ez],
    }


def solid_bounds(actor):
    """Solid renderable/mesh AABB in cm, ignoring non-solid trigger boxes & editor billboards.

    For Blueprint actors that combine mesh geometry with oversized proximity trigger
    BoxComponents or BillboardComponents (e.g. BP_DoorFrame), computes the tight union AABB
    of StaticMeshComponents / DynamicMeshComponents / SkeletalMeshComponents via
    SystemLibrary.get_component_bounds. Falls back to `bounds(actor)` otherwise.
    """
    if isinstance(actor, unreal.StaticMeshActor):
        return bounds(actor)
    if not hasattr(unreal.SystemLibrary, "get_component_bounds"):
        return bounds(actor)
    mesh_comps = []
    for cls_name in ("StaticMeshComponent", "DynamicMeshComponent", "SkeletalMeshComponent"):
        cls = getattr(unreal, cls_name, None)
        if cls is None:
            continue
        try:
            mesh_comps.extend(actor.get_components_by_class(cls))
        except Exception:
            continue
    if not mesh_comps:
        return bounds(actor)
    mn = [float("inf")] * 3
    mx = [float("-inf")] * 3
    found = False
    for c in mesh_comps:
        try:
            if isinstance(c, unreal.StaticMeshComponent):
                sm = c.get_editor_property("static_mesh")
                if sm is None:
                    continue
            origin, extent, _rad = unreal.SystemLibrary.get_component_bounds(c)
            ox, oy, oz = float(origin.x), float(origin.y), float(origin.z)
            ex, ey, ez = float(extent.x), float(extent.y), float(extent.z)
            if ex == 0.0 and ey == 0.0 and ez == 0.0:
                continue
            mn[0] = min(mn[0], ox - ex)
            mn[1] = min(mn[1], oy - ey)
            mn[2] = min(mn[2], oz - ez)
            mx[0] = max(mx[0], ox + ex)
            mx[1] = max(mx[1], oy + ey)
            mx[2] = max(mx[2], oz + ez)
            found = True
        except Exception:
            continue
    if not found:
        return bounds(actor)
    return {
        "center": [0.5 * (mn[0] + mx[0]), 0.5 * (mn[1] + mx[1]), 0.5 * (mn[2] + mx[2])],
        "size": [mx[0] - mn[0], mx[1] - mn[1], mx[2] - mn[2]],
        "min": mn,
        "max": mx,
    }


def support_point(actor, b=None):
    """[x, y, base_z] where actor meets support. Capsule-only markers (PlayerStart) use
    capsule bottom so editor sprite/arrow billboards don't read as buried."""
    cap = actor.get_component_by_class(unreal.CapsuleComponent)
    if cap is not None and actor.get_component_by_class(unreal.StaticMeshComponent) is None:
        loc = actor.get_actor_location()
        return [loc.x, loc.y, loc.z - cap.get_scaled_capsule_half_height()]
    b = b if b is not None else bounds(actor)
    return [b["center"][0], b["center"][1], b["min"][2]]


def load_asset(path):
    """EditorAssetLibrary.load_asset with unreal.load_asset fallback for freshly saved assets."""
    m = unreal.EditorAssetLibrary.load_asset(path)
    if m is None:
        try:
            m = unreal.load_asset(path)
        except Exception:
            m = None
    return m


# ── lightweight Asset Registry lookup (replaces legacy 671-line asset.py) ─────

def _asset_class_name(ad):
    try:
        return str(ad.get_class_path().asset_name)
    except Exception:
        return str(ad.get_editor_property("asset_class_path").asset_name)


def _registry_assets(root="/Game", class_names=None):
    ar = unreal.AssetRegistryHelpers.get_asset_registry()
    flt = unreal.ARFilter(
        package_paths=[unreal.Name(root)],
        recursive_paths=True,
        class_names=list(class_names or []),
    )
    return ar.get_assets(flt)


def resolve_asset_path(query, classes=None):
    """Resolve a full asset path or /Game short name/substring to `(path, candidates)`."""
    if not query:
        return None, []
    q = str(query).strip()
    if q.startswith("/"):
        return q, []
    exact, fuzzy = [], []
    ql = q.lower()
    for ad in _registry_assets("/Game", classes or ["StaticMesh", "Blueprint"]):
        n = str(ad.get_editor_property("asset_name"))
        pkg = str(ad.get_editor_property("package_name"))
        if n == q:
            exact.append(pkg)
        elif ql in n.lower():
            fuzzy.append(pkg)
    if len(exact) == 1:
        return exact[0], []
    if len(exact) > 1:
        return None, sorted(exact)
    if len(fuzzy) == 1:
        return fuzzy[0], []
    return None, sorted(fuzzy)


def find_assets(query="", kind="any", root="/Game"):
    """Search Content Browser assets under `root` by substring and kind."""
    ql = (query or "").strip().lower()
    k = (kind or "any").strip().lower()
    class_map = {
        "mesh": ["StaticMesh"],
        "blueprint": ["Blueprint"],
        "skeletal": ["SkeletalMesh"],
        "material": ["Material", "MaterialInstanceConstant"],
        "texture": ["Texture2D"],
        "any": [],
    }
    class_names = class_map.get(k, [])
    hits = []
    for ad in _registry_assets(root, class_names):
        n = str(ad.get_editor_property("asset_name"))
        if not ql or ql in n.lower():
            hits.append({
                "name": n,
                "path": str(ad.get_editor_property("package_name")),
                "class": _asset_class_name(ad),
            })
    hits.sort(key=lambda h: h["name"])
    return {
        "query": query,
        "kind": k,
        "count": len(hits),
        "matches": hits[:200],
        "truncated": len(hits) > 200,
    }


def spawn_static_mesh(mesh_path, location):
    mesh = load_asset(mesh_path)
    if not isinstance(mesh, unreal.StaticMesh):
        raise ValueError(f"'{mesh_path}' is not a StaticMesh ({type(mesh).__name__})")
    actor = actor_subsystem().spawn_actor_from_object(
        mesh, unreal.Vector(float(location[0]), float(location[1]), float(location[2]))
    )
    actor.tags = [unreal.Name(UEB_TAG)]
    return actor


def spawn_blueprint(class_path, location):
    cls = unreal.EditorAssetLibrary.load_blueprint_class(class_path)
    if cls is None:
        raise ValueError(f"'{class_path}' has no Blueprint class")
    actor = actor_subsystem().spawn_actor_from_class(
        cls, unreal.Vector(float(location[0]), float(location[1]), float(location[2]))
    )
    actor.tags = [unreal.Name(UEB_TAG)]
    return actor


def pivot_to_center_delta(actor):
    """Vector (world AABB center - actor location) in cm."""
    c = bounds(actor)["center"]
    loc = actor.get_actor_location()
    return [c[0] - loc.x, c[1] - loc.y, c[2] - loc.z]


def _ignore_list(ignore):
    if ignore is None:
        return []
    if isinstance(ignore, (list, tuple, set)):
        return [a for a in ignore if a is not None]
    return [ignore]


def _trace_with_actor(start, end, ignore=None):
    """Visibility-channel single line trace returning (location_vector, hit_actor) or (None, None)."""
    arr = unreal.Array(unreal.Actor)
    arr.extend(_ignore_list(ignore))
    hr = unreal.SystemLibrary.line_trace_single(
        editor_world(),
        unreal.Vector(float(start[0]), float(start[1]), float(start[2])),
        unreal.Vector(float(end[0]), float(end[1]), float(end[2])),
        unreal.TraceTypeQuery.ECC_VISIBILITY,
        True,
        arr,
        unreal.DrawDebugTrace.NONE,
        True,
    )
    if not hr:
        return None, None
    d = hr.to_dict()
    return d.get("location") or d.get("impact_point"), (d.get("hit_actor") or d.get("actor"))


def trace_hit(start, end, ignore=None):
    """Visibility-channel world ray trace start→end ([x,y,z] cm), returning unreal.Vector or None."""
    loc, _ = _trace_with_actor(start, end, ignore=ignore)
    return loc


def trace_ground(x, y, ignore=None, top=200000.0, bottom=-200000.0):
    """World z directly under (x, y) from `top` down to `bottom`, or None."""
    loc, _ = _trace_with_actor((x, y, top), (x, y, bottom), ignore=ignore)
    return float(loc.z) if loc is not None else None


def undo(n=1):
    """Issue N editor transactions via console `TRANSACTION UNDO`."""
    world = editor_world()
    for _ in range(max(0, int(n))):
        unreal.SystemLibrary.execute_console_command(world, "TRANSACTION UNDO")


def level_name():
    world = editor_world()
    return world.get_name() if world else "?"


def package_name():
    world = editor_world()
    return world.get_package().get_name() if world else "?"
