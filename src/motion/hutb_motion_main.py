"""HUTB/CARLA modular grouped motion collector. Run on simulation machine.
Action definitions live in motion_actions.py; keep both files together.
"""
import argparse
import csv
import hashlib
import json
import math
import queue
import random
import time
from collections import Counter, defaultdict
from pathlib import Path

import cv2
import numpy as np

from motion_actions import ACTIONS, RejectSample, SpawnFailure, FramingFailure, MotionFailure

WIDTH, HEIGHT, FPS, NUM_FRAMES, FOV = 640, 480, 20, 40, 90.0
DT = 1.0 / FPS
CLASSES = {name: spec.class_id for name, spec in ACTIONS.items()}
DRONE_CLASSES = {name for name, spec in ACTIONS.items() if spec.actor_kind == "air"}
GROUND_CLASSES = {name: class_id for name, class_id in CLASSES.items() if class_id < 15}
LEGACY_ALL_CLASSES = {name: class_id for name, class_id in CLASSES.items() if class_id < 21}
EXPANDED_GROUND_CLASSES = {name: idx for idx, name in enumerate(name for name in CLASSES
                                                               if name not in DRONE_CLASSES and CLASSES[name] < 26)}
EXPANDED_ALL_CLASSES = {name: idx for name, idx in CLASSES.items() if idx < 26}
EXPANDED_LAND_AIR_CLASSES = {name: idx for name, idx in CLASSES.items() if idx < 27}
EXPANDED_CLASS_SETS = {"expanded-ground": EXPANDED_GROUND_CLASSES, "expanded-all": EXPANDED_ALL_CLASSES,
                       "expanded-land-air": EXPANDED_LAND_AIR_CLASSES, "expanded-30": CLASSES}
PREVIOUS_EXPANDED_SETS = {
    name: [{key: idx for key, idx in classes.items() if key in allowed}
           for allowed in (set(LEGACY_ALL_CLASSES) | {"forward_jump"},
                           set(LEGACY_ALL_CLASSES) | {"forward_jump", "vehicle_collision", "vehicle_pedestrian_collision"})]
    for name, classes in EXPANDED_CLASS_SETS.items()
}
SPLITS = ("search", "validation", "test")
RATIOS = (0.70, 0.15, 0.15)
WEATHERS = ("ClearNoon", "CloudyNoon", "ClearSunset")
ROUTES = ("walking", "driving")
carla = None  # Loaded only for collection, not for offline validation.


def framing_recovery(base_scale, failures):
    """Increase distance after repeated clipping, alternate the viewing side,
    and sweep the camera angle through a few offsets so each retry presents a
    different view and stands a better chance of passing the framing checks."""
    steps = (1.0, 1.08, 1.15, 1.22, 1.25)
    level = min(failures // 2, len(steps) - 1)
    angle_offsets = (0.0, -12.0, 12.0, -20.0, 20.0, -28.0, 28.0)
    angle = angle_offsets[min(failures, len(angle_offsets) - 1)]
    return base_scale * steps[level], failures % 2, angle


def atomic_json(path, data):
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False), encoding="utf-8")
    temp.replace(path)


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def split_counts(count):
    if count < 3:
        raise ValueError("At least three clips per class are needed for three splits.")
    raw = [count * r for r in RATIOS]
    result = [int(math.floor(v)) for v in raw]
    # Largest remainder; ties favor validation, then test, then search.
    order = sorted(range(3), key=lambda i: (-(raw[i] - result[i]), {1: 0, 2: 1, 0: 2}[i]))
    for i in order[:count - sum(result)]:
        result[i] += 1
    for i in range(3):
        if result[i] == 0:
            donor = max(range(3), key=lambda j: result[j])
            result[donor] -= 1
            result[i] += 1
    return dict(zip(SPLITS, result))


def region_counts(total, counts):
    if not 3 <= total <= sum(counts.values()):
        raise ValueError("regions must be between 3 and count.")
    result = dict.fromkeys(SPLITS, 1)
    desired = dict(zip(SPLITS, (0.6 * total, 0.2 * total, 0.2 * total)))
    while sum(result.values()) < total:
        choices = [s for s in SPLITS if result[s] < counts[s]]
        s = max(choices, key=lambda x: desired[x] - result[x])
        result[s] += 1
    return result


def xyz(loc):
    return [float(loc.x), float(loc.y), float(loc.z)]


def loc(p):
    return carla.Location(x=float(p[0]), y=float(p[1]), z=float(p[2]))


def pose_dict(t):
    return {"location": xyz(t.location), "rotation": [float(t.rotation.pitch), float(t.rotation.yaw), float(t.rotation.roll)]}


def unit_xy(a, b):
    vector = np.asarray(b[:2], dtype=float) - np.asarray(a[:2], dtype=float)
    norm = np.linalg.norm(vector)
    if norm < 1e-6:
        raise RejectSample("Degenerate route")
    return vector / norm


def straight(points, tolerance=0.6):
    arr = np.asarray(points, dtype=float)
    u = unit_xy(arr[0], arr[-1])
    offsets = arr[:, :2] - arr[0, :2]
    return bool(np.max(np.abs(offsets[:, 0]*u[1] - offsets[:, 1]*u[0])) <= tolerance)


def segment_distance(a, b, c, d):
    """Minimum XY distance between two finite line segments."""
    a, b, c, d = [np.asarray(x, dtype=float)[:2] for x in (a, b, c, d)]
    def cross(u, v):
        return float(u[0]*v[1] - u[1]*v[0])
    u, v = b-a, d-c
    den = cross(u, v)
    if abs(den) > 1e-10:
        t, q = cross(c-a, v)/den, cross(c-a, u)/den
        if 0 <= t <= 1 and 0 <= q <= 1:
            return 0.0
    def point_dist(p, x, y):
        r = y-x
        t = np.clip(np.dot(p-x, r) / max(np.dot(r, r), 1e-10), 0, 1)
        return float(np.linalg.norm(p-x-t*r))
    return min(point_dist(a,c,d), point_dist(b,c,d), point_dist(c,a,b), point_dist(d,a,b))


def route_distance(a, b):
    return min(segment_distance(x, y, u, v) for x,y in zip(a,a[1:]) for u,v in zip(b,b[1:]))


def scene_distance(a, b):
    return min(route_distance(a[x], b[y]) for x in ROUTES for y in ROUTES)


class NoReserveRegion(RuntimeError):
    """The map scan found no additional route compatible with this plan."""


def scene_candidates(world, seed):
    town = world.get_map()
    rng = random.Random(seed)
    waypoints = sorted(town.generate_waypoints(3.0), key=lambda w:(w.road_id,w.section_id,w.lane_id,w.s))
    rng.shuffle(waypoints)
    for wp in waypoints:
        if wp.is_junction or wp.lane_type != carla.LaneType.Driving:
            continue
        road_wp = [wp]
        for step in (6.,12.,18.,24.):
            candidates = [p for p in wp.next(step) if p.road_id == wp.road_id and p.lane_id == wp.lane_id and not p.is_junction]
            if not candidates:
                break
            road_wp.append(candidates[0])
        if len(road_wp) != 5:
            continue
        road = [xyz(p.transform.location) for p in road_wp]
        try:
            if not straight(road) or abs(road[-1][2] - road[0][2]) > 1.2:
                continue
        except RejectSample:
            continue
        sidewalks = []
        for p in road[:3]:
            sw = town.get_waypoint(loc(p), project_to_road=True, lane_type=carla.LaneType.Sidewalk)
            if sw is None or sw.road_id != wp.road_id or np.linalg.norm(np.array(p)-np.array(xyz(sw.transform.location))) > 12:
                break
            sidewalks.append(sw)
        if len(sidewalks) != 3 or len({(s.road_id,s.lane_id) for s in sidewalks}) != 1:
            continue
        walking = [xyz(s.transform.location) for s in sidewalks]
        try:
            if np.linalg.norm(np.array(walking[-1][:2])-np.array(walking[0][:2])) < 8 or not straight(walking) or abs(walking[-1][2]-walking[0][2]) > 0.8:
                continue
        except RejectSample:
            continue
        road_id = int(wp.road_id)
        key = json.dumps([town.name, road_id, [[round(x, 2) for x in p] for p in road]], separators=(",", ":"))
        yield {"road_id": road_id, "driving": road, "walking": walking,
               "group_id": "hutb_" + hashlib.sha256(key.encode()).hexdigest()[:20]}


def build_scenes(world, total, seed, spacing, existing=None):
    scenes = list(existing or [])
    print("Finding spatially separated road and sidewalk regions...", flush=True)
    for scene in scene_candidates(world, seed):
        if any(scene_distance(scene, old) < spacing for old in scenes):
            continue
        scenes.append({"scene_id": len(scenes), **scene})
        print(f"Region {len(scenes)}/{total}: road {scene['road_id']}", flush=True)
        if len(scenes) == total:
            return scenes
    message = f"Found only {len(scenes)}/{total} regions with {spacing} m spacing."
    if existing is not None:
        raise NoReserveRegion(message)
    raise RuntimeError(message + " Try another map or fewer regions in a NEW output directory.")


def make_plan(map_name, scenes, args, classes=GROUND_CLASSES):
    counts = split_counts(args.count)
    allocations = region_counts(args.regions, counts)
    order = list(range(len(scenes)))
    random.Random(f"split:{args.seed}").shuffle(order)
    tasks, offset = [], 0
    for split in SPLITS:
        ids = order[offset:offset + allocations[split]]
        offset += len(ids)
        for i in ids:
            scenes[i]["split"] = split
        for category, class_id in classes.items():
            assignments = [ids[ordinal % len(ids)] for ordinal in range(counts[split])]
            random.Random(f"scenes:{args.seed}:{split}:{category}").shuffle(assignments)
            for ordinal in range(counts[split]):
                s = scenes[assignments[ordinal]]
                tasks.append({"sample_id": f"{category}_{split}_{ordinal+1:03d}", "category": category,
                              "class_id": class_id, "split": split, "group_id": s["group_id"],
                              "scene_id": s["scene_id"], "ordinal": ordinal,
                              "variant_index": ordinal + ordinal // len(ids)})
    return {"config": plan_config(map_name, args, classes), "counts_per_class": counts, "regions_per_split": allocations, "scenes": scenes, "tasks": tasks}


def plan_config(map_name, args, classes=GROUND_CLASSES):
    return {"version": 3, "map": map_name, "count": args.count, "regions": args.regions, "spacing": args.spacing,
            "seed": args.seed, "width": WIDTH, "height": HEIGHT, "fps": FPS, "frames": NUM_FRAMES, "fov": FOV,
            "camera_scale": args.camera_scale, "camera_config": {k: ACTIONS[k].camera_config() for k in classes},
            "actions": {k: {**ACTIONS[k].config(), "class_id": idx} for k, idx in classes.items()},
            "save_mp4": not args.no_mp4, "save_frames": args.save_frames}


def planned_classes(plan):
    mapping = {}
    for task in plan["tasks"]:
        key, idx = task["category"], task["class_id"]
        if mapping.setdefault(key, idx) != idx:
            raise RuntimeError("Inconsistent class ID in plan")
    if sorted(mapping.values()) != list(range(len(mapping))):
        raise RuntimeError("Planned class IDs must be continuous and unique")
    return mapping


def check_scene_spacing(plan):
    """Original regions keep the planned --spacing separation. Replacement
    regions only need the reserve spacing recorded when they were created,
    so a smaller --reserve-spacing stays valid on later validation runs."""
    scenes=plan["scenes"]
    main=plan["config"]["spacing"]
    for j,b in enumerate(scenes):
        for i in range(j):
            a=scenes[i]
            if "replacement_for" in b:
                limit=b.get("reserve_spacing",main)
            elif "replacement_for" in a:
                limit=a.get("reserve_spacing",main)
            else:
                limit=main
            if scene_distance(a,b)<limit-1e-6:
                raise RuntimeError(f"Planned scene spacing violated between scene {a['scene_id']} and {b['scene_id']}")


def check_plan_geometry(plan):
    group_splits = {}
    for i,scene in enumerate(plan["scenes"]):
        if i != scene["scene_id"] or scene["split"] not in SPLITS:
            raise RuntimeError("Invalid scene ID or split")
        gid=scene["group_id"]
        if gid in group_splits:
            raise RuntimeError("Duplicate scene group")
        group_splits[gid]=scene["split"]
    check_scene_spacing(plan)
    seen=set()
    counts=Counter()
    for task in plan["tasks"]:
        if task["sample_id"] in seen:
            raise RuntimeError("Duplicate planned sample ID")
        seen.add(task["sample_id"])
        scene=plan["scenes"][task["scene_id"]]
        if task["group_id"]!=scene["group_id"] or task["split"]!=scene["split"]:
            raise RuntimeError("Task assigned to incorrect scene/split")
        counts[task["category"],task["split"]]+=1
    for name in planned_classes(plan):
        for split in SPLITS:
            if counts[name,split]!=plan["counts_per_class"][split]:
                raise RuntimeError("Incorrect number of planned tasks")


def extend_plan(plan, expected, args):
    """Do not change any existing tasks, IDs, group assignments or samples."""
    old=plan["config"]
    mapping=planned_classes(plan)
    if old["version"] not in (2,3):
        raise RuntimeError("Unsupported legacy collection plan")
    keys=set(expected)-{"version","camera_config","actions"}
    if any(old.get(k)!=expected[k] for k in keys):
        raise RuntimeError("Dataset settings differ; use original collection arguments or a new output directory")
    expected_classes = {name: action["class_id"] for name, action in expected["actions"].items()}
    if any(expected_classes.get(k) != v for k, v in mapping.items()):
        raise RuntimeError("Existing class IDs differ from the selected dataset class set")
    if set(old["camera_config"]) != set(mapping) or any(old["camera_config"][k]!=expected["camera_config"][k] for k in mapping):
        raise RuntimeError("Existing camera/motion config differs")
    if old["version"]==3 and (set(old["actions"])!=set(mapping) or any(old["actions"][k]!=expected["actions"][k] for k in mapping)):
        raise RuntimeError("Existing action implementation config differs; use a new dataset")
    check_plan_geometry(plan)
    if old==expected:
        return False
    if not args.extend:
        raise RuntimeError("Action registry differs. Pass --extend to append new classes without changing existing samples.")
    new_classes = {k: idx for k, idx in expected_classes.items() if k not in mapping}
    # Use existing original same-split regions; all reserve regions remain assigned.
    for split in SPLITS:
        scenes=[s for s in plan["scenes"] if s["split"]==split and "replacement_for" not in s]
        if not scenes:
            scenes=[s for s in plan["scenes"] if s["split"]==split]
        if not scenes:
            raise RuntimeError("No existing regions in split")
        random.Random(f"extension:{args.seed}:{split}").shuffle(scenes)
        for category,class_id in new_classes.items():
            for ordinal in range(plan["counts_per_class"][split]):
                scene=scenes[ordinal%len(scenes)]
                plan["tasks"].append({"sample_id":f"{category}_{split}_{ordinal+1:03d}",
                   "category":category,"class_id":class_id,"split":split,"group_id":scene["group_id"],
                   "scene_id":scene["scene_id"],"ordinal":ordinal,"variant_index":ordinal+ordinal//len(scenes)})
    plan["config"]=expected
    plan.setdefault("extensions",[]).append({"old_classes":mapping,"new_classes":new_classes,"previous_version":old["version"]})
    check_plan_geometry(plan)
    return True


def increase_plan_count(root, plan, expected):
    """Append tasks without changing any committed task or sample."""
    old = plan["config"]
    old_count, new_count = old["count"], expected["count"]
    if new_count <= old_count:
        raise RuntimeError("New count must exceed the existing count")
    original_expected = {**expected, "count": old_count}
    classes = {k: action["class_id"] for k, action in expected["actions"].items()}
    if old != original_expected or planned_classes(plan) != classes:
        raise RuntimeError("Dataset settings or class registry differ; use the original collection arguments and action definitions")
    validate_dataset(root, plan)
    counts = split_counts(new_count)
    if any(counts[s] < plan["counts_per_class"][s] for s in SPLITS):
        raise RuntimeError("New split counts cannot be smaller than existing counts")
    new_tasks = []
    existing_ids = {t["sample_id"] for t in plan["tasks"]}
    for split in SPLITS:
        scenes = [s for s in plan["scenes"] if s["split"] == split and "replacement_for" not in s]
        if not scenes:
            scenes = [s for s in plan["scenes"] if s["split"] == split]
        if not scenes:
            raise RuntimeError(f"No existing regions for {split}")
        for category, class_id in classes.items():
            ordered = list(scenes)
            random.Random(f"increase:{old['seed']}:{split}:{category}").shuffle(ordered)
            for ordinal in range(plan["counts_per_class"][split], counts[split]):
                sid = f"{category}_{split}_{ordinal + 1:03d}"
                if sid in existing_ids or any(p.exists() for p in (
                    root / "metadata" / f"{sid}.json",
                    root / "npz" / split / category / f"{sid}.npz",
                    root / "preview" / split / category / f"{sid}.mp4",
                    root / "frames" / split / category / sid,
                )):
                    raise RuntimeError(f"New sample conflicts with existing data: {sid}")
                scene = ordered[ordinal % len(ordered)]
                new_tasks.append({"sample_id": sid, "category": category, "class_id": class_id,
                    "split": split, "group_id": scene["group_id"], "scene_id": scene["scene_id"],
                    "ordinal": ordinal, "variant_index": ordinal + ordinal // len(ordered)})
    backup = root / f"collection_plan.before_count_{old_count}_to_{new_count}.json"
    if backup.exists() and read_json(backup) != plan:
        raise RuntimeError(f"Conflicting plan backup already exists: {backup}")
    if not backup.exists():
        atomic_json(backup, plan)
    plan["tasks"].extend(new_tasks)
    plan["counts_per_class"] = counts
    plan["config"] = expected
    check_plan_geometry(plan)
    atomic_json(root / "collection_plan.json", plan)
    print(f"Increased count from {old_count} to {new_count}; added {len(new_tasks)} tasks. Backup: {backup}", flush=True)


# Explicit, offline migration of one retired class. Keep the old data as an
# archive and preserve the remaining tasks, class IDs and spatial assignments.
# A journal allows resumption after interruption. Never run another collector
# against this dataset concurrently with migration.
def replacement_archive(root):
    return root / "_archive" / "reversing_to_vehicle_rollover"


def migration_pending(root):
    archive = replacement_archive(root)
    return (archive / "migration.json").exists() and not (archive / "complete.json").exists()


def replace_reversing(root):
    old_name, new_name = "reversing", "vehicle_rollover"
    path = root / "collection_plan.json"
    archive = replacement_archive(root)
    journal_path = archive / "migration.json"
    if not path.is_file():
        raise RuntimeError("No existing collection_plan.json; use ordinary collection for a new dataset")
    if (archive / "complete.json").exists():
        if old_name in planned_classes(read_json(path)):
            raise RuntimeError("Migration marker conflicts with current plan; inspect archive")
        print("Replacement already complete; no files changed.")
        return
    if journal_path.exists():
        journal = read_json(journal_path)
        old_plan = read_json(archive / "collection_plan.before.json")
        new_plan = read_json(archive / "collection_plan.after.json")
    else:
        old_plan = read_json(path)
        mapping = planned_classes(old_plan)
        if old_name not in mapping:
            if new_name in mapping:
                print("Already uses vehicle_rollover; no migration needed.")
                return
            raise RuntimeError("No reversing class in plan; use --extend to add the new registry")
        if old_plan["config"]["version"] != 3 or mapping[old_name] != 7 or new_name in mapping:
            raise RuntimeError("Unexpected legacy class or plan version")
        if any(CLASSES.get(k) != v for k,v in mapping.items() if k != old_name):
            raise RuntimeError("Other class IDs conflict with current registry")
        cfg = old_plan["config"]
        if any(cfg["actions"].get(k) != ACTIONS[k].config() or
               cfg["camera_config"].get(k) != ACTIONS[k].camera_config()
               for k in mapping if k != old_name):
            raise RuntimeError("Other action configs differ; migration stopped without changing data")
        check_plan_geometry(old_plan)
        rows = read_completed(root, old_plan)
        retired = [m for m in rows if m["category"] == old_name]
        remaining = [m for m in rows if m["category"] != old_name]
        new_plan = json.loads(json.dumps(old_plan))
        for task in new_plan["tasks"]:
            if task["category"] == old_name:
                task["category"] = new_name
                task["sample_id"] = new_name + task["sample_id"][len(old_name):]
        new_cfg = new_plan["config"]
        new_cfg["actions"].pop(old_name)
        new_cfg["actions"][new_name] = ACTIONS[new_name].config()
        new_cfg["camera_config"].pop(old_name)
        new_cfg["camera_config"][new_name] = ACTIONS[new_name].camera_config()
        new_plan.setdefault("class_replacements", []).append({
            "old":old_name,"new":new_name,"class_id":7,
            "archived_completed":len(retired),"archive":archive.relative_to(root).as_posix()})
        check_plan_geometry(new_plan)
        moves = []
        # Move entire old class folders (including orphan partial outputs),
        # not other categories or the common metadata directory.
        for folder in ("npz", "preview", "frames"):
            for split in SPLITS:
                rel = Path(folder)/split/old_name
                if (root/rel).exists(): moves.append(rel.as_posix())
        for m in retired:
            for field,folder in (("npz_path","npz"),("mp4_path","preview")):
                if m.get(field) and not (root/m[field]).resolve().is_relative_to((root/folder/m["split"]/old_name).resolve()):
                    raise RuntimeError(f"Nonstandard retired path requires manual review: {m[field]}")
            moves.append((Path("metadata")/f"{m['sample_id']}.json").as_posix())
        # Archive only matching leftover temporary metadata, if any.
        moves.extend(f.relative_to(root).as_posix() for f in (root/"metadata").glob("reversing_*.tmp"))
        if archive.exists() and any(archive.iterdir()):
            raise RuntimeError("Archive exists without journal; inspect before retrying")
        # Detect another class pointing into the retired directories.
        for m in remaining:
            for field in ("npz_path","mp4_path"):
                if m.get(field) and any((root/m[field]).resolve().is_relative_to((root/r).resolve()) for r in moves if not r.startswith("metadata/")):
                    raise RuntimeError("Non-retired sample references a retired directory")
        archive.mkdir(parents=True,exist_ok=True)
        atomic_json(archive/"collection_plan.before.json",old_plan)
        atomic_json(archive/"collection_plan.after.json",new_plan)
        if (root/"manifest.csv").exists():
            (archive/"manifest.before.csv").write_bytes((root/"manifest.csv").read_bytes())
        journal = {"moves":moves,"remaining_ids":sorted(m["sample_id"] for m in remaining),"retired_count":len(retired)}
        atomic_json(journal_path,journal)
    current = read_json(path)
    if current != old_plan and current != new_plan:
        raise RuntimeError("Dataset plan changed during migration; stop and inspect archive")
    for rel in journal["moves"]:
        src,dst = root/rel,archive/rel
        if src.exists() and dst.exists():
            raise RuntimeError(f"Archive collision: {rel}")
        if src.exists():
            dst.parent.mkdir(parents=True,exist_ok=True)
            src.rename(dst)
        elif not dst.exists():
            raise RuntimeError(f"Migration source and archive both missing: {rel}")
    rows = read_completed(root,new_plan)
    if sorted(m["sample_id"] for m in rows)!=journal["remaining_ids"]:
        raise RuntimeError("Non-retired committed sample set changed during migration")
    atomic_json(path,new_plan)
    write_manifest(root,rows)
    atomic_json(archive/"complete.json",{"archived_count":journal["retired_count"],"preserved_count":len(rows)})
    print(f"Retired {journal['retired_count']} reversing clips; preserved {len(rows)} other clips.")
    print(f"Archive: {archive}")
    print("New vehicle_rollover tasks are pending; run normal collection to fill them.")


def get_plan(world, root, args):
    if migration_pending(root):
        raise RuntimeError("Interrupted class migration; rerun --replace-reversing before collecting")
    path=root/"collection_plan.json"
    explicit = set(args.category) - {"all", "both"}
    selected_drones = DRONE_CLASSES.intersection(explicit)
    class_set = getattr(args, "class_set", None)
    map_name = world.get_map().name
    if path.exists():
        plan=read_json(path)
        mapping = planned_classes(plan)
        supported = {name: [classes, *PREVIOUS_EXPANDED_SETS[name]]
                     for name, classes in EXPANDED_CLASS_SETS.items()}
        if class_set is not None and mapping not in supported[class_set]:
            raise RuntimeError("Expanded class sets require a new output directory or a plan of the same class set")
        if any(mapping in class_versions for class_versions in supported.values()):
            classes = mapping
        else:
            if selected_drones.difference(mapping) and not args.extend:
                raise RuntimeError("Selected drone actions are absent from this plan. Pass --extend to append them.")
            classes = LEGACY_ALL_CLASSES if args.extend or DRONE_CLASSES.intersection(mapping) else GROUND_CLASSES
        if explicit - classes.keys():
            raise RuntimeError("The selected actions are absent from the collection plan")
        expected = plan_config(map_name, args, classes)
        # Verify previous committed metadata before any modification.
        read_completed(root,plan)
        if args.increase_count and args.count != plan["config"]["count"]:
            increase_plan_count(root, plan, expected)
        if extend_plan(plan,expected,args):
            # Save original plan before extension. Never modify existing NPZ/JSON.
            backup=root/f"collection_plan.before_extension_{len(plan['extensions']):03d}.json"
            if not backup.exists():
                atomic_json(backup,read_json(path))
            atomic_json(path,plan)
            print("Extended plan; existing tasks and class IDs preserved.",flush=True)
        return plan
    if args.increase_count:
        raise RuntimeError("Cannot increase count without an existing collection plan")
    if (root/"manifest.csv").exists() or any((root/"metadata").glob("*.json")):
        raise RuntimeError("Existing dataset has no collection plan. Use a new output directory.")
    if class_set is not None:
        classes = EXPANDED_CLASS_SETS[class_set]
    else:
        classes = LEGACY_ALL_CLASSES if args.extend or selected_drones else GROUND_CLASSES
    if explicit - classes.keys():
        raise RuntimeError("Selected actions are outside this class set. See --class-set in --help.")
    scenes=build_scenes(world,args.regions,args.seed,args.spacing)
    plan=make_plan(map_name,scenes,args,classes)
    check_plan_geometry(plan)
    atomic_json(path,plan)
    return plan


def camera_pose(session, rng, ordinal, scale, flip_side=False, angle_offset=0.0):
    spec=session.spec
    target,forward=session.camera_anchor()
    side=np.array([-forward[1],forward[0],0.0])
    if spec.actor_kind=="walker":
        road=np.mean(session.scene["driving"],axis=0)
        sign=1.0 if np.dot(road-target,side)>=0 else -1.0
        if flip_side:
            sign=-sign
    else:
        sign=1.0 if (ordinal+int(flip_side))%2==0 else -1.0
    sign=session.camera_side(sign)
    angle=math.radians(session.camera_angle(rng)+angle_offset)
    dist=rng.uniform(*session.camera_distance())*scale
    height=rng.uniform(*spec.height)
    p=target+forward*math.cos(angle)*dist+side*sign*math.sin(angle)*dist
    p[2]+=height
    d=target-p
    return carla.Transform(loc(p),carla.Rotation(pitch=math.degrees(math.atan2(d[2],math.hypot(d[0],d[1]))),yaw=math.degrees(math.atan2(d[1],d[0]))))


def spawn_camera(world, tf):
    bp = world.get_blueprint_library().find("sensor.camera.rgb")
    for key, value in {"image_size_x": WIDTH, "image_size_y": HEIGHT, "fov": FOV, "sensor_tick": 0.0}.items():
        bp.set_attribute(key,str(value))
    camera = world.try_spawn_actor(bp,tf)
    if camera is None:
        raise RejectSample("Camera spawn failed")
    return camera


def project_bbox(vertices, cam_tf, spec, *, min_width=18):
    inv = np.asarray(cam_tf.get_inverse_matrix())
    f = WIDTH/(2*math.tan(math.radians(FOV/2)))
    uv=[]
    for v in vertices:
        p = inv @ [v.x,v.y,v.z,1.0]
        if p[0] <= 0.1:
            raise FramingFailure("Actor behind camera")
        uv.append([WIDTH/2+f*p[1]/p[0], HEIGHT/2-f*p[2]/p[0]])
    uv=np.asarray(uv)
    x1,y1=np.floor(uv.min(axis=0)).astype(int)
    x2,y2=np.ceil(uv.max(axis=0)).astype(int)
    if x1<5 or y1<5 or x2>=WIDTH-5 or y2>=HEIGHT-5:
        raise FramingFailure(f"Actor clipped: bbox=({x1},{y1},{x2},{y2}), image={WIDTH}x{HEIGHT}")
    if y2-y1<spec.min_height or x2-x1<min_width:
        raise RejectSample(f"Actor too small: {x2-x1}x{y2-y1}px, need {min_width}x{spec.min_height}px")
    return [int(x1),int(y1),int(x2),int(y2)]


def capture(world, session, camera, cam_tf):
    q=queue.Queue()
    camera.listen(q.put)
    wanted, images = {}, {}
    def drain():
        while True:
            try:
                im=q.get_nowait()
            except queue.Empty:
                return
            if im.frame in wanted:
                images[im.frame]=im
    for _ in range(5):
        world.tick(30.0)
        drain()
    for index in range(NUM_FRAMES):
        session.before_frame(index)
        fid=world.tick(30.0)
        snapshot=world.get_snapshot()
        if snapshot.frame!=fid:
            raise RejectSample("Snapshot mismatch; another client may be ticking")
        data, vertices = session.observe(snapshot)
        extra_boxes = [project_bbox(v, cam_tf, session.spec,
                                   min_width=12 if part == 1 and getattr(session, "narrow_pedestrian_projection", False) else 18)
                       for part, v in enumerate(session.additional_target_vertices())]
        if extra_boxes:
            data["individual_bboxes"] = extra_boxes
        wanted[fid] = {**data, "bbox":project_bbox(vertices,cam_tf,session.spec)}
        drain()
    session.after_frames()
    for _ in range(8):
        if len(images)==NUM_FRAMES:
            break
        world.tick(30.0)
        drain()
    deadline=time.monotonic()+15
    while len(images)<NUM_FRAMES:
        try:
            im=q.get(timeout=max(0.0,deadline-time.monotonic()))
        except queue.Empty:
            raise RejectSample("Missing RGB frames")
        if im.frame in wanted:
            images[im.frame]=im
        if time.monotonic()>=deadline and len(images)<NUM_FRAMES:
            raise RejectSample("RGB frame timeout")
    frames, timeline=[], []
    for fid in sorted(wanted):
        im=images[fid]
        if (im.height,im.width)!=(HEIGHT,WIDTH):
            raise RejectSample("Unexpected image dimensions")
        bgra=np.frombuffer(im.raw_data,dtype=np.uint8).reshape(HEIGHT,WIDTH,4)
        frames.append(cv2.cvtColor(bgra,cv2.COLOR_BGRA2RGB))
        timeline.append({"frame":int(fid),"timestamp":float(im.timestamp),**wanted[fid]})
    return np.stack(frames),timeline


def signature(frames, timeline):
    def dhash(rgb):
        gray=cv2.cvtColor(rgb,cv2.COLOR_RGB2GRAY)
        a=cv2.resize(gray,(9,8),interpolation=cv2.INTER_AREA)
        return int.from_bytes(np.packbits(a[:,1:]>a[:,:-1]).tobytes(),"big")
    whole, cropped=[],[]
    for i in np.linspace(0,len(frames)-1,5,dtype=int):
        x1,y1,x2,y2=timeline[i]["bbox"]
        whole.append(dhash(frames[i]))
        cropped.append(dhash(frames[i,y1:y2,x1:x2]))
    return {"sha256":hashlib.sha256(frames.tobytes()).hexdigest(),"global_hashes":whole,"actor_hashes":cropped}


def is_duplicate(a,b):
    return a["sha256"] == b["sha256"]


def is_near_duplicate(a,b):
    def avg(key):
        return sum(bin(int(x)^int(y)).count("1") for x,y in zip(a[key],b[key]))/len(a[key])
    return avg("global_hashes")<=3 and avg("actor_hashes")<=5


def quality(frames,timeline,session):
    if frames.shape!=(NUM_FRAMES,HEIGHT,WIDTH,3) or frames.dtype!=np.uint8:
        raise RejectSample("Invalid RGB sequence")
    if not np.all(np.diff([r["frame"] for r in timeline])==1):
        raise RejectSample("Nonconsecutive simulation frames")
    timestamps=np.array([r["timestamp"] for r in timeline])
    if not np.allclose(np.diff(timestamps),DT,atol=.002,rtol=0):
        raise RejectSample("Invalid simulation interval")
    stats=session.motion_quality(timeline)
    stats.update(session.visual_quality(frames,timeline))
    gray0=cv2.cvtColor(frames[0],cv2.COLOR_RGB2GRAY)
    if session.spec.stationary:
        # Jump may finish in the exact initial pose. Check visible changes at
        # intermediate frames within a union of all projected target boxes.
        boxes=np.asarray([r["bbox"] for r in timeline])
        x1,y1=boxes[:,:2].min(axis=0); x2,y2=boxes[:,2:].max(axis=0)
        base=gray0[y1:y2,x1:x2]
        change=max(float(np.mean(cv2.absdiff(base,cv2.cvtColor(f[y1:y2,x1:x2],cv2.COLOR_RGB2GRAY)))) for f in frames[1:])
        threshold=1.0
    else:
        change=float(np.mean(cv2.absdiff(gray0,cv2.cvtColor(frames[-1],cv2.COLOR_RGB2GRAY))))
        threshold=.4
    heights=[r["bbox"][3]-r["bbox"][1] for r in timeline]
    return {**stats,"visual_change":change,"low_visual_change":bool(change<threshold),
            "min_bbox_height_px":min(heights),"mean_bbox_height_px":float(np.mean(heights))}


def save_sample(root,task,frames,meta,args):
    sid=task["sample_id"]
    relative=Path("npz")/task["split"]/task["category"]/f"{sid}.npz"
    path=root/relative
    path.parent.mkdir(parents=True,exist_ok=True)
    temp=path.with_suffix(".tmp.npz")
    # Raw RGB frames: no lossy MP4 round trip and no pickle objects.
    np.savez_compressed(temp,frames=frames)
    with np.load(temp,allow_pickle=False) as z:
        if not np.array_equal(z["frames"],frames):
            raise RuntimeError("NPZ round-trip verification failed")
    mp4=""
    if not args.no_mp4:
        video=Path("preview")/task["split"]/task["category"]/f"{sid}.mp4"
        vp=root/video
        vp.parent.mkdir(parents=True,exist_ok=True)
        vt=vp.with_suffix(".tmp.mp4")
        writer=cv2.VideoWriter(str(vt),cv2.VideoWriter_fourcc(*"mp4v"),FPS,(WIDTH,HEIGHT))
        if not writer.isOpened():
            writer.release()
            raise RuntimeError("Cannot open MP4 writer; use --no-mp4 in a new dataset if necessary")
        try:
            for f in frames:
                writer.write(cv2.cvtColor(f,cv2.COLOR_RGB2BGR))
        finally:
            writer.release()
        cap=cv2.VideoCapture(str(vt))
        n=0
        try:
            while cap.read()[0]:
                n+=1
        finally:
            cap.release()
        if n!=NUM_FRAMES:
            raise RuntimeError("MP4 preview frame count mismatch")
        vt.replace(vp)
        mp4=video.as_posix()
    if args.save_frames:
        folder=root/"frames"/task["split"]/task["category"]/sid
        folder.mkdir(parents=True,exist_ok=True)
        for i,f in enumerate(frames):
            if not cv2.imwrite(str(folder/f"{i:04d}.png"),cv2.cvtColor(f,cv2.COLOR_RGB2BGR)):
                raise RuntimeError("Cannot save PNG")
    temp.replace(path)
    meta.update(npz_path=relative.as_posix(),mp4_path=mp4,semantic_label=task["category"])
    atomic_json(root/"metadata"/f"{sid}.json",meta)


def generate(world,root,task,scene,attempt,args,previous,framing_failures=0):
    rng_seed=f'{args.seed}:{task["sample_id"]}:{attempt}'
    if args.collection_round > 1:
        rng_seed+=f':run:{args.collection_round}'
    if "replacement_for" in scene:
        rng_seed+=f':scene:{scene["scene_id"]}'
    rng=random.Random(rng_seed)
    spec=ACTIONS[task["category"]]
    weather=WEATHERS[task["variant_index"]%len(WEATHERS)]
    camera=None
    session=spec.create(world,scene,rng,task["variant_index"],previous,attempt>=4,DT,NUM_FRAMES,carla)
    if task["category"] in DRONE_CLASSES:
        session.airsim_host = args.host
    session.sample_ordinal=task["ordinal"]
    session.sample_split=task["split"]
    world.set_weather(getattr(carla.WeatherParameters,weather))
    try:
        session.spawn()
        for _ in range(16): world.tick(30.0)
        session.start()
        for _ in range(8): world.tick(30.0)
        effective_scale,flip_side,angle_offset=framing_recovery(args.camera_scale,framing_failures)
        cam_tf=camera_pose(session,rng,task["variant_index"],effective_scale,flip_side=bool(flip_side),angle_offset=angle_offset)
        camera=spawn_camera(world,cam_tf)
        frames,timeline=capture(world,session,camera,cam_tf)
        stats=quality(frames,timeline,session)
        sig=signature(frames,timeline)
        similar=[]
        for old in previous:
            if is_duplicate(sig,old["signature"]):
                raise RejectSample(f'Exact duplicate of {old["sample_id"]}')
            if is_near_duplicate(sig,old["signature"]):
                similar.append(old["sample_id"])
        stats["near_duplicate_samples"] = similar
        meta={**task,**session.describe(),"map":world.get_map().name,"weather":weather,"seed":rng_seed,
              "attempt":attempt,"camera_transform":pose_dict(cam_tf),"fps":FPS,"num_frames":NUM_FRAMES,
              "resolution":[WIDTH,HEIGHT],"fov":FOV,"quality":stats,"signature":sig,"timeline":timeline,
              "collector_revision":"modular_v8","quality_policy":"visual_advisory_v1","action_revision":spec.revision,
              "camera_scale_base":args.camera_scale,"camera_scale_effective":effective_scale,
              "camera_angle_offset":angle_offset,
              "prior_framing_failures":framing_failures,"camera_side_flipped":bool(flip_side)}
        save_sample(root,task,frames,meta,args)
        return meta
    finally:
        try:
            if camera is not None:
                try: camera.stop()
                finally: camera.destroy()
        finally:
            session.cleanup()


MANIFEST_FIELDS=("npz_path","class_id","semantic_label","split","group_id","sample_id","scene_id","mp4_path")


def read_completed(root,plan):
    tasks={t["sample_id"]:t for t in plan["tasks"]}
    result=[]
    for p in sorted((root/"metadata").glob("*.json")):
        m=read_json(p)
        t=tasks.get(m["sample_id"])
        if t is None or any(m[k]!=v for k,v in t.items()) or m["semantic_label"]!=t["category"]:
            raise RuntimeError(f"Metadata conflicts with collection plan: {p}")
        path=(root/m["npz_path"]).resolve()
        if root.resolve() not in path.parents or not path.is_file():
            raise RuntimeError(f"Missing or invalid NPZ: {path}")
        if m.get("mp4_path") and not (root/m["mp4_path"]).is_file():
            raise RuntimeError(f"Missing preview: {m['mp4_path']}")
        result.append(m)
    if len({m["sample_id"] for m in result})!=len(result):
        raise RuntimeError("Duplicate metadata sample ID")
    return result


def write_manifest(root,rows):
    temp=root/"manifest.tmp"
    with temp.open("w",encoding="utf-8",newline="") as f:
        w=csv.DictWriter(f,fieldnames=MANIFEST_FIELDS,extrasaction="ignore")
        w.writeheader()
        w.writerows(sorted(rows,key=lambda m:(m["class_id"],SPLITS.index(m["split"]),m["sample_id"])))
    temp.replace(root/"manifest.csv")


def audit_samples(root, plan):
    """Audit a collector's committed samples, independently of its scene geometry."""
    print("Reading committed metadata for dataset audit...", flush=True)
    rows=read_completed(root,plan)
    groups=defaultdict(set)
    paths=set()
    digests=set()
    with (root/"manifest.csv").open(encoding="utf-8-sig",newline="") as f:
        reader=csv.DictReader(f)
        if not set(MANIFEST_FIELDS).issubset(reader.fieldnames or ()):
            raise RuntimeError("Missing manifest fields")
        manifest=list(reader)
    expected={m["sample_id"]:{k:str(m[k]) for k in MANIFEST_FIELDS} for m in rows}
    if (len(manifest)!=len(expected) or {r["sample_id"] for r in manifest}!=set(expected)
            or any(expected.get(r["sample_id"])!={k:r[k] for k in MANIFEST_FIELDS} for r in manifest)):
        raise RuntimeError("Manifest does not match committed metadata")
    print(f"Auditing {len(rows)} NPZ files...", flush=True)
    for index,m in enumerate(rows,1):
        p=(root/m["npz_path"]).resolve()
        if p in paths or p.suffix.lower()!=".npz": raise RuntimeError(f"Duplicate or invalid path: {p}")
        paths.add(p)
        groups[m["group_id"]].add(m["split"])
        with np.load(p,allow_pickle=False) as z:
            a=z["frames"]
            if a.shape!=(NUM_FRAMES,HEIGHT,WIDTH,3) or a.dtype!=np.uint8:
                raise RuntimeError(f"Invalid frames: {p}")
            sig=signature(a,m["timeline"])
        if sig!=m["signature"] or sig["sha256"] in digests:
            raise RuntimeError(f"Changed or duplicate dataset content: {p}")
        digests.add(sig["sha256"])
        if index % 100 == 0 or index == len(rows):
            print(f"Dataset audit: {index}/{len(rows)} files checked", flush=True)
    if any(len(s)!=1 for s in groups.values()): raise RuntimeError("Cross-split group leakage")
    return rows


def validate_dataset(root,plan,require_complete=True):
    """Audit actual manifest and original arrays; does not connect to HUTB."""
    check_plan_geometry(plan)
    rows=audit_samples(root,plan)
    counts=Counter((m["category"],m["split"]) for m in rows)
    for category in planned_classes(plan):
        for split in SPLITS:
            actual=counts[category,split]
            target=plan["counts_per_class"][split]
            print(f"{category:16} {split:10} {actual:3}/{target:3}")
            if actual>target or (require_complete and actual!=target):
                raise RuntimeError("Dataset count mismatch or incomplete collection")
    group_splits = {}
    for i, scene in enumerate(plan["scenes"]):
        if scene["scene_id"] != i or scene["split"] not in SPLITS:
            raise RuntimeError("Invalid planned scene ID or split")
        gid = scene["group_id"]
        if gid in group_splits:
            raise RuntimeError("Duplicate planned group ID")
        group_splits[gid] = scene["split"]
    for task in plan["tasks"]:
        scene = plan["scenes"][task["scene_id"]]
        if task["group_id"] != scene["group_id"] or task["split"] != scene["split"]:
            raise RuntimeError("Task assigned to incorrect scene/split")
    # Confirm planned regional routes are separated, not just group ID strings.
    check_scene_spacing(plan)
    used_groups = {m["group_id"] for m in rows}
    print(f"Audit passed: {len(rows)} clips, {len(used_groups)} used regions. Visual occlusion still requires inspection.")



def replace_failed_region(world, root, plan, task, done, ordinal, reserve_spacing, reason="actor_spawn_failure"):
    old_scene = plan["scenes"][task["scene_id"]]
    if old_scene["split"] != task["split"]:
        raise RuntimeError("Invalid task/scene split")
    # Keep distance from every original and replacement region, even unused ones.
    new_scenes = build_scenes(
        world, len(plan["scenes"]) + 1,
        f"reserve:{plan['config']['seed']}:{task['sample_id']}:{ordinal}",
        reserve_spacing, existing=plan["scenes"])
    new_scene = new_scenes[-1]
    new_scene["split"] = task["split"]
    new_scene["replacement_for"] = old_scene["scene_id"]
    new_scene["reserve_spacing"] = reserve_spacing
    # If the old region has never produced a committed sample, replace all
    # pending tasks in that region (all classes). Otherwise, if the failing
    # category has never committed a sample there either, evacuate every
    # pending task of the split at once, so one fresh region rescues the
    # whole bad region instead of one per category. Only a category that has
    # actually succeeded in the region keeps its category-scoped replacement.
    used = any(t["sample_id"] in done and t["scene_id"] == old_scene["scene_id"]
               for t in plan["tasks"])
    failing_done = any(t["sample_id"] in done and t["scene_id"] == old_scene["scene_id"]
                       and t["category"] == task["category"] for t in plan["tasks"])
    move_all = (not used) or (not failing_done)
    changed = []
    for t in plan["tasks"]:
        if (t["sample_id"] not in done and t["scene_id"] == old_scene["scene_id"]
                and t["split"] == task["split"]
                and (move_all or t["category"] == task["category"])):
            t["scene_id"] = new_scene["scene_id"]
            t["group_id"] = new_scene["group_id"]
            changed.append(t["sample_id"])
    if task["sample_id"] not in changed:
        raise RuntimeError("Replacement did not include pending task")
    plan["scenes"] = new_scenes
    plan.setdefault("region_replacements", []).append({
        "split": task["split"], "old_scene_id": old_scene["scene_id"],
        "new_scene_id": new_scene["scene_id"], "pending_samples": changed,
        "reason": reason, "reserve_spacing": reserve_spacing})
    # Save before capturing anything with the new group ID. Existing metadata
    # continues to match the unchanged tasks. Resume reads the updated plan.
    atomic_json(root / "collection_plan.json", plan)
    print(f"Reassigned {len(changed)} pending {task['split']} tasks: "
          f"scene {old_scene['scene_id']} -> {new_scene['scene_id']}", flush=True)


def reuse_successful_region(root, plan, task, done, tried, reason="spawn_failure", allow_unproven=False,
                            distribute=False):
    """Move only this pending task to another existing same-split region."""
    candidates = [t for t in plan["tasks"] if t["sample_id"] in done
                  and t["split"] == task["split"] and t["category"] == task["category"]
                  and t["scene_id"] not in tried]
    if candidates:
        scene_ids = sorted({item["scene_id"] for item in candidates})
        if distribute:
            seed = int(hashlib.sha256(task["sample_id"].encode()).hexdigest(), 16)
            scene_id = scene_ids[seed % len(scene_ids)]
        else:
            scene_id = candidates[0]["scene_id"]
        scene = plan["scenes"][scene_id]
    elif allow_unproven:
        alternatives = [s for s in plan["scenes"] if s["split"] == task["split"]
                        and s["scene_id"] not in tried]
        if not alternatives:
            return False
        scene = alternatives[0]
    else:
        return False
    old_id = task["scene_id"]
    task["scene_id"], task["group_id"] = scene["scene_id"], scene["group_id"]
    plan.setdefault("region_reassignments", []).append({
        "sample_id": task["sample_id"], "old_scene_id": old_id,
        "new_scene_id": scene["scene_id"], "reason": reason})
    atomic_json(root / "collection_plan.json", plan)
    print(f"Reassigned {task['sample_id']} to existing {task['split']} scene {scene['scene_id']} (reason: {reason})", flush=True)
    return True


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--category", nargs="+", choices=["all", "both", *CLASSES], default=["all"],
                        help="all planned classes, both (walking/driving), or one or more motion labels")
    parser.add_argument("--class-set", choices=tuple(EXPANDED_CLASS_SETS),
                        help="new dataset: expanded-ground (20), expanded-all (26), expanded-land-air (27), or expanded-30")
    parser.add_argument("--extend", action="store_true",
                        help="include the original six drone classes in a legacy 15-class plan")
    parser.add_argument("--increase-count",action="store_true",help="increase clips per existing class, preserving committed samples")
    parser.add_argument("--replace-reversing",action="store_true",help="offline archive of reversing and replace class ID 7 with vehicle_rollover")
    parser.add_argument("--list-actions",action="store_true",help="show registered actions and exit")
    parser.add_argument("--count",type=int,default=60,help="clips per class")
    parser.add_argument("--regions",type=int,default=10)
    parser.add_argument("--spacing",type=float,default=20.0,help="minimum XY distance between candidate motion routes")
    parser.add_argument("--reserve-spacing",type=float,default=None,
                        help="minimum XY distance between replacement regions and existing regions; defaults to --spacing, then relaxes automatically toward 6 m if the map runs out of room")
    parser.add_argument("--seed",type=int,default=42)
    parser.add_argument("--camera-scale",type=float,default=1.0)
    parser.add_argument("--output",type=Path,default=Path(r"C:\bias_data_video\hutb_motion\dataset_motion15"))
    parser.add_argument("--host",default="127.0.0.1")
    parser.add_argument("--port",type=int,default=2000)
    parser.add_argument("--rpc-timeout",type=float,default=30.0,help="CARLA client network call timeout in seconds")
    parser.add_argument("--max-retries",type=int,default=30)
    parser.add_argument("--max-region-replacements",type=int,default=0,
                        help="maximum new same-split regions per failing sample in one run (default: reuse planned regions)")
    parser.add_argument("--keep-going",action="store_true",help="continue other tasks after bounded sample rejection; leave rejected tasks pending and return a nonzero exit status")
    parser.add_argument("--save-frames",action="store_true")
    parser.add_argument("--no-mp4",action="store_true")
    parser.add_argument("--validate-only",action="store_true")
    args=parser.parse_args()
    if args.list_actions:
        classes = EXPANDED_CLASS_SETS.get(args.class_set, CLASSES)
        for name, spec in ACTIONS.items():
            if name in classes:
                print(f"{classes[name]:2}  {name:20}  {spec.session.__name__}")
        return
    root=args.output.resolve()
    if args.replace_reversing:
        replace_reversing(root)
        return
    if migration_pending(root):
        raise RuntimeError("Interrupted class migration; rerun --replace-reversing first")
    if args.validate_only:
        plan=read_json(root/"collection_plan.json")
        if "reversing" in planned_classes(plan):
            raise RuntimeError("Legacy reversing dataset; run --replace-reversing before validating new registry")
        validate_dataset(root,plan)
        return
    if args.spacing<=0 or (args.reserve_spacing is not None and args.reserve_spacing<=0) or args.camera_scale<=0 or args.max_retries<1 or args.max_region_replacements<0 or not math.isfinite(args.rpc_timeout) or args.rpc_timeout<=0: parser.error("Positive spacing, camera scale, retries and RPC timeout required")
    counts=split_counts(args.count)
    region_counts(args.regions,counts)
    print("Planned counts per class:",counts,flush=True)
    if counts["validation"]<2: print("Smoke test only: OVE requires at least two validation clips/class.")
    global carla
    import carla
    root.mkdir(parents=True,exist_ok=True)
    (root/"metadata").mkdir(exist_ok=True)
    client=carla.Client(args.host,args.port)
    client.set_timeout(args.rpc_timeout)
    world=client.get_world()
    print("Connected:",world.get_map().name,flush=True)
    existing=list(world.get_actors().filter("vehicle.*"))+list(world.get_actors().filter("walker.pedestrian.*"))
    if existing: raise RuntimeError(f"Clean simulator required. Found {len(existing)} existing vehicles/walkers. Stop other scene scripts; do not destroy other users' actors.")
    original=world.get_settings()
    weather=world.get_weather()
    if original.synchronous_mode:
        raise RuntimeError("World already synchronous. Stop the previous tick owner and restart the simulator or restore asynchronous mode before collection.")
    plan=get_plan(world,root,args)
    args.collection_round = plan.get("collection_round", 0) + 1
    plan["collection_round"] = args.collection_round
    atomic_json(root / "collection_plan.json", plan)
    print(f"Collection run {args.collection_round}; reusing planned split regions", flush=True)
    if args.reserve_spacing is not None:
        reserve_spacing = args.reserve_spacing
        reserve_floor = args.reserve_spacing
    else:
        reserve_spacing = plan["config"]["spacing"]
        reserve_floor = 6.0
    if args.max_region_replacements:
        print(f"Replacement region spacing: {reserve_spacing} m (floor {reserve_floor} m)",flush=True)
    else:
        print("Using existing split regions; automatic new regions disabled.",flush=True)
    previous=read_completed(root,plan)
    write_manifest(root,previous)
    done={m["sample_id"] for m in previous}
    chosen = set(planned_classes(plan)) if "all" in args.category else set(args.category)
    if "both" in chosen:
        chosen.remove("both")
        chosen.update(("walking", "driving"))
    settings=world.get_settings()
    settings.synchronous_mode=True
    settings.fixed_delta_seconds=DT
    settings.no_rendering_mode=False
    # Default CARLA substepping is compatible with DT=.05; set explicit bounds when present.
    if hasattr(settings,"substepping"):
        settings.substepping=True
        settings.max_substep_delta_time=0.01
        settings.max_substeps=10
    exhausted = []
    reserve_available = True
    try:
        world.apply_settings(settings)
        for t in plan["tasks"]:
            sid=t["sample_id"]
            if t["category"] not in chosen or sid in done: continue
            replacements = 0
            tried_scenes = set()
            while sid not in done:
                scene=plan["scenes"][t["scene_id"]]
                tried_scenes.add(scene["scene_id"])
                failures = Counter()
                streak_kind, streak = None, 0
                for attempt in range(args.max_retries):
                    try:
                        m=generate(world,root,t,scene,attempt,args,previous,
                                   framing_failures=failures["framing"])
                    except RejectSample as exc:
                        if isinstance(exc, SpawnFailure):
                            kind = "spawn"
                        elif isinstance(exc, FramingFailure):
                            kind = "framing"
                        elif isinstance(exc, MotionFailure):
                            kind = "motion"
                        else:
                            kind = "quality"
                        failures[kind] += 1
                        streak = streak + 1 if kind == streak_kind else 1
                        streak_kind = kind
                        print(f"Rejected {sid} ({attempt+1}): {exc}",flush=True)
                        if kind == "framing":
                            next_scale, flip, next_angle = framing_recovery(args.camera_scale,failures[kind])
                            print(f"Next camera scale={next_scale:.3f}, angle offset={next_angle:+.0f} deg; same fixed-camera quality criteria",flush=True)
                        # Allow the full capped distance schedule before replacing a region.
                        limits = {"spawn":3,"framing":10,"motion":6,"quality":10}
                        running_stalled = (t["category"] == "running" and kind == "motion"
                                           and str(exc).startswith("Motion displacement or direction invalid"))
                        difficult_collision = (t["category"] == "vehicle_pedestrian_collision"
                                               and failures["motion"] >= 5)
                        difficult_turn = (t["category"] == "vehicle_u_turn"
                                          and (failures["motion"] >= 5 or failures["framing"] >= 5))
                        if ((difficult_collision or difficult_turn)
                                and reuse_successful_region(root, plan, t, done, tried_scenes,
                                                            reason="repeated_" + kind + "_failure",
                                                            distribute=True)):
                            break
                        if ((kind == "spawn" and streak >= limits["spawn"]
                             or running_stalled and streak >= limits["motion"])
                                and reuse_successful_region(root, plan, t, done, tried_scenes,
                                                            reason=kind + "_failure", allow_unproven=running_stalled)):
                            break
                        if (reserve_available and replacements < args.max_region_replacements
                                and (streak >= limits[kind] or attempt + 1 == args.max_retries)):
                            print(f"Persistent {kind}_failure in scene {scene['scene_id']}; searching a new {t['split']} region",flush=True)
                            try:
                                replace_failed_region(world, root, plan, t, done, replacements + 1, reserve_spacing,
                                                      reason=kind + "_failure")
                            except NoReserveRegion as exc:
                                # No candidate at the current reserve spacing; relax it
                                # toward the floor before giving up on replacements.
                                if reserve_spacing > reserve_floor:
                                    reserve_spacing = max(reserve_floor, reserve_spacing * 0.6)
                                    print(f"{exc} Retrying replacements with reserve spacing {reserve_spacing:.1f} m.", flush=True)
                                else:
                                    reserve_available = False
                                    print(f"{exc} Continuing retries in assigned scenes (reserve spacing floor reached).", flush=True)
                            else:
                                replacements += 1
                                break  # Retry the reassigned task with its new scene.
                        continue
                    previous.append(m)
                    done.add(sid)
                    write_manifest(root,previous)
                    print(f"Saved {sid} ({len(done)}/{len(plan['tasks'])}), bbox mean height={m['quality']['mean_bbox_height_px']:.1f}px",flush=True)
                    break
                else:  # Every capture attempt in this scene was rejected.
                    message=f"Retry limit reached for {sid}. Existing samples preserved; no cross-split fallback."
                    if args.keep_going:
                        exhausted.append(sid)
                        print(message+" Leaving task pending.",flush=True)
                        break
                    raise RuntimeError(message)

    finally:
        try: world.set_weather(weather)
        finally: world.apply_settings(original)
    validate_dataset(root,plan,require_complete=(len(done)==len(plan["tasks"])))
    if len(done)!=len(plan["tasks"]): print("Partial dataset: collect the remaining class before NAS.")
    print("Output:",root)
    if exhausted:
        print("Pending after bounded retries:", ", ".join(exhausted), flush=True)
        raise SystemExit(2)


if __name__=="__main__":
    main()
